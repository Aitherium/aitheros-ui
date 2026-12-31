#!/usr/bin/env python3
"""awnix_xr_input — Native Wayland Virtual Pointer (zwlr_virtual_pointer_v1) & Hyprland IPC.

Zero external dependencies (no ydotool, no root, no wtype required):
  - Speaks Wayland wire protocol directly to `$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY`
    to drive `zwlr_virtual_pointer_manager_v1` (real clicks, right-clicks,
    double-clicks, drags, absolute/relative moves, and smooth scroll axes).
  - Speaks directly to Hyprland's `.socket.sock` (~0.2ms, zero fork storms)
    for monitors, active window, cursor, batch window moves/resizes, keywords,
    and headless virtual XR monitors.
  - Injects text via `wtype` when available or terminal-aware `wl-copy` +
    Hyprland `sendshortcut` fallback.
"""
from __future__ import annotations

import copy
import json
import math
import os
import select
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

os.environ.setdefault("MALLOC_ARENA_MAX", "2")

_xr_self_dir = str(Path(__file__).resolve().parent)
if _xr_self_dir in sys.path:
    sys.path.remove(_xr_self_dir)
sys.path.insert(0, _xr_self_dir)
try:
    import awnix_wm as _awnix_wm  # type: ignore
except Exception:
    _awnix_wm = None

_LOCAL_RATIONAL_SCALES: Tuple[Tuple[int, int], ...] = (
    (1, 1),
    (13, 12),
    (9, 8),
    (7, 6),
    (6, 5),
    (5, 4),
    (4, 3),
    (7, 5),
    (3, 2),
    (8, 5),
    (5, 3),
    (7, 4),
    (15, 8),
    (2, 1),
    (9, 4),
    (5, 2),
    (11, 4),
    (3, 1),
)


def _snap_scale(scale: Any) -> float:
    if _awnix_wm is not None and hasattr(_awnix_wm, "normalize_monitor_scale"):
        return float(_awnix_wm.normalize_monitor_scale(scale))
    try:
        sc = float(scale if scale is not None else 1.0)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(sc) or sc <= 0.1:
        return 1.0
    sc = max(0.5, min(4.0, sc))
    for num, den in _LOCAL_RATIONAL_SCALES:
        ratio = num / den
        if abs(sc - ratio) < 0.008:
            return ratio
    return sc

# Linux input-event-codes.h button constants
BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112
BTN_SIDE = 0x113
BTN_EXTRA = 0x114

BUTTON_MAP: Dict[str, int] = {
    "left": BTN_LEFT,
    "right": BTN_RIGHT,
    "middle": BTN_MIDDLE,
    "side": BTN_SIDE,
    "extra": BTN_EXTRA,
}

# Wayland wl_pointer::axis
AXIS_VERTICAL = 0
AXIS_HORIZONTAL = 1
AXIS_SOURCE_WHEEL = 0
AXIS_SOURCE_FINGER = 1
AXIS_SOURCE_CONTINUOUS = 2

# Terminal window classes where paste is Ctrl+Shift+V rather than Ctrl+V
_TERMINAL_CLASS_HINTS = (
    "alacritty",
    "kitty",
    "foot",
    "wezterm",
    "ghostty",
    "konsole",
    "gnome-terminal",
    "aithershell",
    "awsh",
    "xterm",
    "urxvt",
    "terminator",
)


def runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def resolve_wayland_display(rt: Optional[Path] = None) -> str:
    d = os.environ.get("WAYLAND_DISPLAY") or ""
    base = rt or runtime_dir()
    if d and (base / d).exists():
        return d
    for cand in sorted(base.glob("wayland-*")):
        if not cand.name.endswith(".lock"):
            return cand.name
    return d or "wayland-1"


def resolve_hypr_signature(rt: Optional[Path] = None) -> str:
    base = rt or runtime_dir()
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or ""
    if sig and (base / "hypr" / sig / ".socket.sock").exists():
        return sig
    hd = base / "hypr"
    if hd.is_dir():
        for entry in sorted(hd.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if entry.is_dir() and (entry / ".socket.sock").exists():
                return entry.name
    return sig


def hypr_env(rt: Optional[Path] = None) -> Dict[str, str]:
    base = rt or runtime_dir()
    env = dict(os.environ)
    env["XDG_RUNTIME_DIR"] = str(base)
    env["WAYLAND_DISPLAY"] = resolve_wayland_display(base)
    sig = resolve_hypr_signature(base)
    if sig:
        env["HYPRLAND_INSTANCE_SIGNATURE"] = sig
    lb = str(Path.home() / ".local" / "bin")
    if lb not in env.get("PATH", ""):
        env["PATH"] = f"{lb}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
    return env


# ---------------------------------------------------------------------------
# Pure-Python Wayland Wire Protocol Helpers (zwlr_virtual_pointer_v1)
# ---------------------------------------------------------------------------

def wl_fixed(val: float) -> int:
    """Convert float to Wayland 24.8 signed fixed-point (wl_fixed_t)."""
    return max(-0x7FFFFFFF, min(0x7FFFFFFF, int(round(float(val) * 256.0))))


def wl_pack_string(text: str) -> bytes:
    raw = text.encode("utf-8") + b"\x00"
    pad = (4 - (len(raw) % 4)) % 4
    return struct.pack("<I", len(raw)) + raw + (b"\x00" * pad)


def wl_pack_msg(obj_id: int, opcode: int, payload: bytes = b"") -> bytes:
    size = 8 + len(payload)
    return struct.pack("<II", obj_id, (size << 16) | (opcode & 0xFFFF)) + payload


def wl_bind_payload(global_name: int, interface: str, version: int, new_id: int) -> bytes:
    return struct.pack("<I", global_name) + wl_pack_string(interface) + struct.pack("<II", version, new_id)


def _now_ms() -> int:
    return int(time.monotonic() * 1000.0) & 0xFFFFFFFF


class WaylandVirtualPointer:
    """Persistent, thread-safe client for `zwlr_virtual_pointer_manager_v1`.

    Works natively on Hyprland / wlroots compositors with zero external tools
    and zero root privileges.
    """

    def __init__(self, socket_path: Optional[Path] = None) -> None:
        self._explicit_socket = socket_path
        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._mgr_id: int = 0
        self._ptr_id: int = 0
        self._next_id: int = 2
        self._protocol_version: int = 0
        self._last_error: str = ""
        self._rx_buf: bytearray = bytearray()

    @property
    def last_error(self) -> str:
        return self._last_error

    def _socket_path(self) -> Path:
        if self._explicit_socket is not None:
            return self._explicit_socket
        rt = runtime_dir()
        return rt / resolve_wayland_display(rt)

    def _alloc_id(self) -> int:
        oid = self._next_id
        self._next_id += 1
        return oid

    def close(self) -> None:
        with self._lock:
            self._close_locked()

    def _close_locked(self) -> None:
        s = self._sock
        self._sock = None
        self._mgr_id = 0
        self._ptr_id = 0
        self._protocol_version = 0
        self._rx_buf.clear()
        if s is not None:
            try:
                s.close()
            except OSError:
                pass

    def _drain_events_locked(self, wait_sync_id: int = 0, timeout: float = 0.5) -> Tuple[List[Tuple[int, str, int]], bool]:
        """Read pending Wayland events; returns (globals_discovered, sync_done)."""
        assert self._sock is not None
        globals_out: List[Tuple[int, str, int]] = []
        sync_done = wait_sync_id == 0
        deadline = time.monotonic() + timeout
        while True:
            rem = max(0.0, deadline - time.monotonic()) if not sync_done else 0.0
            r, _, _ = select.select([self._sock], [], [], rem)
            if not r:
                break
            try:
                chunk = self._sock.recv(65536)
            except OSError as exc:
                self._last_error = f"recv failed: {exc}"
                self._close_locked()
                return globals_out, False
            if not chunk:
                self._last_error = "wayland socket closed by compositor"
                self._close_locked()
                return globals_out, False
            self._rx_buf.extend(chunk)

            while len(self._rx_buf) >= 8:
                oid, sz_op = struct.unpack_from("<II", self._rx_buf, 0)
                sz = sz_op >> 16
                op = sz_op & 0xFFFF
                if sz < 8 or len(self._rx_buf) < sz:
                    break
                payload = bytes(self._rx_buf[8:sz])
                del self._rx_buf[:sz]
                if oid == 1 and op == 0 and len(payload) >= 12:
                    # wl_display::error(object_id, code, message)
                    err_obj, err_code, slen = struct.unpack_from("<III", payload, 0)
                    msg = payload[12 : 12 + max(0, slen - 1)].decode("utf-8", "replace")
                    self._last_error = f"wl_display error obj={err_obj} code={err_code}: {msg}"
                    self._close_locked()
                    return globals_out, False
                elif oid == 2 and op == 0 and len(payload) >= 12:
                    # wl_registry::global(name, interface, version)
                    gname, slen = struct.unpack_from("<II", payload, 0)
                    iface = payload[8 : 8 + max(0, slen - 1)].decode("utf-8", "ignore")
                    pad = (slen + 3) & ~3
                    ver = struct.unpack_from("<I", payload, 8 + pad)[0] if len(payload) >= 12 + pad else 1
                    globals_out.append((gname, iface, ver))
                elif wait_sync_id and oid == wait_sync_id and op == 0:
                    sync_done = True
            if sync_done:
                break
        return globals_out, sync_done

    def _ensure_connected_locked(self) -> bool:
        if self._sock is not None and self._ptr_id > 0:
            self._drain_events_locked(wait_sync_id=0, timeout=0.0)
            if self._sock is not None and self._ptr_id > 0:
                return True

        self._close_locked()
        sp = self._socket_path()
        if not sp.exists():
            self._last_error = f"wayland socket missing: {sp}"
            return False

        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(1.5)
        try:
            s.connect(str(sp))
        except OSError as exc:
            self._last_error = f"wayland connect failed: {exc}"
            try:
                s.close()
            except OSError:
                pass
            return False

        self._sock = s
        self._next_id = 2
        reg_id = self._alloc_id()   # 2
        sync_id = self._alloc_id()  # 3
        try:
            s.sendall(
                wl_pack_msg(1, 1, struct.pack("<I", reg_id))
                + wl_pack_msg(1, 0, struct.pack("<I", sync_id))
            )
        except OSError as exc:
            self._last_error = f"wayland handshake send failed: {exc}"
            self._close_locked()
            return False

        globs, ok = self._drain_events_locked(wait_sync_id=sync_id, timeout=1.2)
        if not ok or self._sock is None:
            return False

        vp_mgr = None
        for gname, iface, ver in globs:
            if iface == "zwlr_virtual_pointer_manager_v1":
                vp_mgr = (gname, min(ver, 2))
                break
        if vp_mgr is None:
            self._last_error = "compositor does not expose zwlr_virtual_pointer_manager_v1"
            self._close_locked()
            return False

        mgr_id = self._alloc_id()
        ptr_id = self._alloc_id()
        verify_sync = self._alloc_id()
        gname, ver = vp_mgr
        try:
            s.sendall(
                wl_pack_msg(reg_id, 0, wl_bind_payload(gname, "zwlr_virtual_pointer_manager_v1", ver, mgr_id))
                + wl_pack_msg(mgr_id, 0, struct.pack("<II", 0, ptr_id))  # create_virtual_pointer(seat=NULL, id)
                + wl_pack_msg(1, 0, struct.pack("<I", verify_sync))
            )
        except OSError as exc:
            self._last_error = f"virtual pointer bind failed: {exc}"
            self._close_locked()
            return False

        _, ok2 = self._drain_events_locked(wait_sync_id=verify_sync, timeout=1.0)
        if not ok2 or self._sock is None:
            return False

        self._mgr_id = mgr_id
        self._ptr_id = ptr_id
        self._protocol_version = ver
        self._last_error = ""
        return True

    def is_available(self) -> bool:
        with self._lock:
            return self._ensure_connected_locked()

    def _send_locked(self, data: bytes, *, sync: bool = False) -> bool:
        if not self._ensure_connected_locked():
            return False
        assert self._sock is not None
        try:
            if sync:
                sid = self._alloc_id()
                self._sock.sendall(data + wl_pack_msg(1, 0, struct.pack("<I", sid)))
                _, ok = self._drain_events_locked(wait_sync_id=sid, timeout=0.6)
                return ok and self._sock is not None
            self._sock.sendall(data)
            self._drain_events_locked(wait_sync_id=0, timeout=0.0)
            return self._sock is not None
        except OSError as exc:
            self._last_error = f"wayland send failed: {exc}"
            self._close_locked()
            return False

    def move_abs(self, x: int, y: int, width: int, height: int) -> bool:
        w = max(1, int(width))
        h = max(1, int(height))
        cx = max(0, min(w - 1, int(x)))
        cy = max(0, min(h - 1, int(y)))
        with self._lock:
            if not self._ensure_connected_locked():
                return False
            t = _now_ms()
            pkt = (
                wl_pack_msg(self._ptr_id, 1, struct.pack("<IIIII", t, cx, cy, w, h))
                + wl_pack_msg(self._ptr_id, 4)
            )
            return self._send_locked(pkt)

    def move_rel(self, dx: float, dy: float, *, sync: bool = False) -> bool:
        with self._lock:
            if not self._ensure_connected_locked():
                return False
            t = _now_ms()
            pkt = (
                wl_pack_msg(self._ptr_id, 0, struct.pack("<Iii", t, wl_fixed(dx), wl_fixed(dy)))
                + wl_pack_msg(self._ptr_id, 4)
            )
            return self._send_locked(pkt, sync=sync)

    def button(self, btn: str | int, pressed: bool) -> bool:
        code = btn if isinstance(btn, int) else BUTTON_MAP.get(str(btn).lower(), BTN_LEFT)
        state = 1 if pressed else 0
        with self._lock:
            if not self._ensure_connected_locked():
                return False
            t = _now_ms()
            pkt = (
                wl_pack_msg(self._ptr_id, 2, struct.pack("<III", t, code, state))
                + wl_pack_msg(self._ptr_id, 4)
            )
            return self._send_locked(pkt)

    def click(self, btn: str | int = "left", *, count: int = 1, hold_s: float = 0.015) -> bool:
        n = max(1, min(3, int(count)))
        for idx in range(n):
            if not self.button(btn, True):
                return False
            time.sleep(max(0.005, hold_s))
            if not self.button(btn, False):
                return False
            if idx + 1 < n:
                time.sleep(0.055)
        return True

    def scroll(self, dx: float = 0.0, dy: float = 0.0) -> bool:
        with self._lock:
            if not self._ensure_connected_locked():
                return False
            t = _now_ms()
            parts = [wl_pack_msg(self._ptr_id, 5, struct.pack("<I", AXIS_SOURCE_CONTINUOUS))]
            if abs(dy) > 1e-4:
                parts.append(wl_pack_msg(self._ptr_id, 3, struct.pack("<IIi", t, AXIS_VERTICAL, wl_fixed(dy))))
            if abs(dx) > 1e-4:
                parts.append(wl_pack_msg(self._ptr_id, 3, struct.pack("<IIi", t, AXIS_HORIZONTAL, wl_fixed(dx))))
            if len(parts) == 1:
                return True
            parts.append(wl_pack_msg(self._ptr_id, 4))
            return self._send_locked(b"".join(parts))

    def probe_noop(self) -> Dict[str, Any]:
        """Verify live Wayland virtual pointer round-trip with a 0-delta motion + sync."""
        ok = self.move_rel(0.0, 0.0, sync=True)
        return {
            "ok": ok,
            "backend": "zwlr_virtual_pointer_v1" if ok else "unavailable",
            "version": self._protocol_version,
            "socket": str(self._socket_path()),
            "error": "" if ok else self._last_error,
        }


# ---------------------------------------------------------------------------
# Direct Hyprland Unix Socket IPC (~0.2ms)
# ---------------------------------------------------------------------------

class HyprBridge:
    """Fast direct-socket IPC client for Hyprland with hotplug-safe monitor caching & fractional DPI math."""

    def __init__(self, rt: Optional[Path] = None, *, monitor_cache_ttl: float = 0.0) -> None:
        self._rt = rt
        self._mon_lock = threading.Lock()
        self._mon_cache: List[Dict[str, Any]] = []
        self._mon_cache_ts: float = 0.0
        self._mon_cache_gen: int = (
            _awnix_wm.monitor_cache_generation()
            if _awnix_wm is not None and hasattr(_awnix_wm, "monitor_cache_generation")
            else 0
        )
        self._mon_cache_ttl: float = max(0.0, float(monitor_cache_ttl))

    @staticmethod
    def snap_scale(scale: Any) -> float:
        return _snap_scale(scale)

    def invalidate_monitor_cache(self, reason: str = "xr_hotplug") -> None:
        with self._mon_lock:
            self._mon_cache = []
            self._mon_cache_ts = 0.0
        if _awnix_wm is not None and hasattr(_awnix_wm, "invalidate_monitor_cache"):
            gen = _awnix_wm.invalidate_monitor_cache(reason)
            with self._mon_lock:
                self._mon_cache_gen = int(gen)

    def _sock_path(self) -> Optional[Path]:
        base = self._rt or runtime_dir()
        sig = resolve_hypr_signature(base)
        if not sig:
            return None
        p = base / "hypr" / sig / ".socket.sock"
        return p if p.exists() else None

    def raw(self, payload: str, timeout: float = 0.6) -> Optional[str]:
        sp = self._sock_path()
        if sp is None:
            return None
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(str(sp))
            s.sendall(payload.encode("utf-8"))
            chunks: List[bytes] = []
            while True:
                d = s.recv(65536)
                if not d:
                    break
                chunks.append(d)
            return b"".join(chunks).decode("utf-8", errors="ignore")
        except OSError:
            return None
        finally:
            try:
                s.close()
            except OSError:
                pass

    def query_json(self, *cmd: str) -> Any:
        raw = self.raw("j/" + " ".join(cmd), timeout=0.6)
        if raw is not None:
            try:
                return json.loads(raw)
            except Exception:
                pass
        try:
            out = subprocess.check_output(
                ["hyprctl", *cmd, "-j"],
                env=hypr_env(self._rt),
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
            )
            return json.loads(out)
        except Exception:
            return None

    def dispatch(self, *args: str) -> bool:
        clean = [str(a) for a in args if a is not None and str(a) != ""]
        if not clean:
            return False
        if self.raw("dispatch " + " ".join(clean), timeout=0.6) is not None:
            return True
        try:
            r = subprocess.run(
                ["hyprctl", "dispatch", *clean],
                env=hypr_env(self._rt),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
                check=False,
            )
            return r.returncode == 0
        except Exception:
            return False

    def batch(self, cmds: Sequence[str]) -> bool:
        items = [c.strip() for c in cmds if c and c.strip()]
        if not items:
            return True
        if self.raw("[[BATCH]]" + " ; ".join(items), timeout=0.8) is not None:
            return True
        try:
            r = subprocess.run(
                ["hyprctl", "--batch", " ; ".join(items)],
                env=hypr_env(self._rt),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
                check=False,
            )
            return r.returncode == 0
        except Exception:
            return False

    def keyword(self, option: str, value: str) -> bool:
        opt = str(option or "").strip()
        if opt.lower() == "monitor":
            self.invalidate_monitor_cache("keyword_monitor")
        if self.raw(f"keyword {opt} {value}", timeout=0.6) is not None:
            return True
        try:
            r = subprocess.run(
                ["hyprctl", "keyword", opt, value],
                env=hypr_env(self._rt),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.0,
                check=False,
            )
            return r.returncode == 0
        except Exception:
            return False

    def monitors(
        self,
        *,
        use_cache: Optional[bool] = None,
        max_age_s: Optional[float] = None,
        include_disabled: bool = False,
    ) -> List[Dict[str, Any]]:
        ttl = self._mon_cache_ttl if max_age_s is None else max(0.0, float(max_age_s))
        want_cache = (ttl > 0.0) if use_cache is None else bool(use_cache and ttl > 0.0)
        wm_gen = (
            _awnix_wm.monitor_cache_generation()
            if _awnix_wm is not None and hasattr(_awnix_wm, "monitor_cache_generation")
            else 0
        )
        now = time.monotonic()
        if want_cache:
            with self._mon_lock:
                if (
                    self._mon_cache
                    and self._mon_cache_gen == wm_gen
                    and 0.0 <= (now - self._mon_cache_ts) < ttl
                ):
                    rows = [copy.deepcopy(m) for m in self._mon_cache]
                    return rows if include_disabled else self._filter_active_monitors(rows)

        data = self.query_json("monitors")
        fresh = [copy.deepcopy(m) for m in data if isinstance(m, dict)] if isinstance(data, list) else []
        with self._mon_lock:
            self._mon_cache = [copy.deepcopy(m) for m in fresh]
            self._mon_cache_ts = now
            self._mon_cache_gen = wm_gen
        return fresh if include_disabled else self._filter_active_monitors(fresh)

    def cached_monitors(self, max_age_s: float = 0.75, *, include_disabled: bool = False) -> List[Dict[str, Any]]:
        return self.monitors(use_cache=True, max_age_s=max_age_s, include_disabled=include_disabled)

    @staticmethod
    def _filter_active_monitors(mons: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
        valid = [m for m in mons if isinstance(m, dict)]
        enabled = [m for m in valid if not bool(m.get("disabled"))]
        return enabled if enabled else valid

    def focused_monitor(self, *, monitors: Optional[Sequence[Dict[str, Any]]] = None) -> Dict[str, Any]:
        mons = self._filter_active_monitors(list(monitors) if monitors is not None else self.monitors())
        for m in mons:
            if m.get("focused"):
                return m
        if mons:
            return mons[0]
        return {"name": "", "width": 1920, "height": 1080, "x": 0, "y": 0, "scale": 1.0, "reserved": [0, 0, 0, 0]}

    def monitor_logical_rect(self, mon: Optional[Dict[str, Any]] = None) -> Tuple[int, int, int, int, List[int]]:
        m = mon or self.focused_monitor()
        sc = _snap_scale(m.get("scale"))
        try:
            transform = int(m.get("transform") or 0)
        except (TypeError, ValueError):
            transform = 0
        raw_w = m.get("height") if (transform % 2 == 1) else m.get("width")
        raw_h = m.get("width") if (transform % 2 == 1) else m.get("height")
        try:
            fw = float(raw_w or 0)
        except (TypeError, ValueError):
            fw = 0.0
        try:
            fh = float(raw_h or 0)
        except (TypeError, ValueError):
            fh = 0.0
        if not math.isfinite(fw) or fw <= 0:
            fw = 1920.0
        if not math.isfinite(fh) or fh <= 0:
            fh = 1080.0
        w = max(320, int(round(fw / sc)))
        h = max(240, int(round(fh / sc)))
        x = int(m.get("x") or 0)
        y = int(m.get("y") or 0)
        res = list(m.get("reserved") or [0, 0, 0, 0])
        while len(res) < 4:
            res.append(0)
        return (x, y, w, h, [max(0, int(v or 0)) for v in res[:4]])

    def work_area(
        self,
        mon: Optional[Dict[str, Any]] = None,
        *,
        client: Optional[Dict[str, Any]] = None,
    ) -> Tuple[int, int, int, int]:
        target = mon
        if target is None and client is not None:
            mons = self.monitors()
            if _awnix_wm is not None and hasattr(_awnix_wm, "find_monitor_for_client"):
                hit = _awnix_wm.find_monitor_for_client(client, mons)
                if isinstance(hit, dict):
                    target = hit
            if target is None:
                target = self.focused_monitor(monitors=mons)
        x, y, w, h, res = self.monitor_logical_rect(target)
        return (x + res[0], y + res[1], max(320, w - res[0] - res[2]), max(240, h - res[1] - res[3]))

    def active_window(self) -> Dict[str, Any]:
        w = self.query_json("activewindow")
        return w if isinstance(w, dict) else {}

    def clients(self) -> List[Dict[str, Any]]:
        c = self.query_json("clients")
        return c if isinstance(c, list) else []

    def cursor_pos(self) -> Tuple[int, int]:
        raw = self.raw("cursorpos", timeout=0.3)
        if raw and "," in raw:
            try:
                xs, ys = raw.strip().split(",", 1)
                return int(xs.strip()), int(ys.strip())
            except ValueError:
                pass
        return (0, 0)

    def create_headless_output(self, name: str = "XREAL-V1") -> bool:
        res = self.raw(f"output create headless {name}", timeout=1.0)
        if res is not None and "ok" in res.lower():
            self.invalidate_monitor_cache("output_create")
            return True
        try:
            r = subprocess.run(
                ["hyprctl", "output", "create", "headless", name],
                env=hypr_env(self._rt),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                check=False,
            )
            if r.returncode == 0:
                self.invalidate_monitor_cache("output_create")
                return True
            return False
        except Exception:
            return False

    def remove_output(self, name: str) -> bool:
        res = self.raw(f"output remove {name}", timeout=1.0)
        if res is not None and "ok" in res.lower():
            self.invalidate_monitor_cache("output_remove")
            return True
        try:
            r = subprocess.run(
                ["hyprctl", "output", "remove", name],
                env=hypr_env(self._rt),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.5,
                check=False,
            )
            if r.returncode == 0:
                self.invalidate_monitor_cache("output_remove")
                return True
            return False
        except Exception:
            return False


# ---------------------------------------------------------------------------
# Unified Input Injector (Pointer + Click + Drag + Scroll + Keyboard/Text)
# ---------------------------------------------------------------------------

class InputInjector:
    """High-level input injector combining Wayland virtual pointer + Hyprland IPC."""

    def __init__(
        self,
        pointer: Optional[WaylandVirtualPointer] = None,
        hypr: Optional[HyprBridge] = None,
    ) -> None:
        self.pointer = pointer if pointer is not None else WaylandVirtualPointer()
        self.hypr = hypr if hypr is not None else HyprBridge()

    def move_normalized(self, nx: float, ny: float, monitor_name: str = "") -> Dict[str, Any]:
        mons = self.hypr.monitors()
        mon = None
        if monitor_name:
            for m in mons:
                if str(m.get("name") or "") == monitor_name:
                    mon = m
                    break
        if mon is None:
            mon = self.hypr.focused_monitor(monitors=mons)
        ox, oy, mw, mh, _ = self.hypr.monitor_logical_rect(mon)
        cx = max(0.0, min(1.0, float(nx)))
        cy = max(0.0, min(1.0, float(ny)))
        tx = max(ox, min(ox + max(1, mw) - 1, ox + int(round(cx * max(1, mw - 1)))))
        ty = max(oy, min(oy + max(1, mh) - 1, oy + int(round(cy * max(1, mh - 1)))))

        # Compute global virtual-desktop bounds so negative-origin & mixed-DPI layouts map cleanly.
        rects = [self.hypr.monitor_logical_rect(m) for m in mons] if mons else [(ox, oy, mw, mh, [0, 0, 0, 0])]
        min_x = min(r[0] for r in rects)
        min_y = min(r[1] for r in rects)
        max_x = max(r[0] + r[2] for r in rects)
        max_y = max(r[1] + r[3] for r in rects)
        extent_x = max(1, max_x - min_x)
        extent_y = max(1, max_y - min_y)

        # Prefer Hyprland exact multi-monitor movecursor (handles monitor offsets cleanly),
        # while WaylandVirtualPointer handles buttons, relative motion, and smooth scroll.
        moved = self.hypr.dispatch("movecursor", str(tx), str(ty))
        backend = "hyprctl" if moved else "none"
        if not moved and self.pointer.move_abs(tx - min_x, ty - min_y, extent_x, extent_y):
            moved = True
            backend = "zwlr_virtual_pointer_v1"
        return {"ok": moved, "x": tx, "y": ty, "backend": backend}

    def move_relative(self, dx: float, dy: float) -> Dict[str, Any]:
        if self.pointer.move_rel(dx, dy):
            return {"ok": True, "dx": float(dx), "dy": float(dy), "backend": "zwlr_virtual_pointer_v1"}
        cx, cy = self.hypr.cursor_pos()
        tx = int(round(cx + dx))
        ty = int(round(cy + dy))
        ok = self.hypr.dispatch("movecursor", str(tx), str(ty))
        return {"ok": ok, "x": tx, "y": ty, "backend": "hyprctl" if ok else "none"}

    def click(
        self,
        button: str = "left",
        *,
        nx: Optional[float] = None,
        ny: Optional[float] = None,
        count: int = 1,
        monitor_name: str = "",
    ) -> Dict[str, Any]:
        pos: Dict[str, Any] = {}
        if nx is not None and ny is not None:
            pos = self.move_normalized(nx, ny, monitor_name=monitor_name)
        if self.pointer.click(button, count=count):
            return {
                "ok": True,
                "button": button,
                "count": count,
                "x": pos.get("x"),
                "y": pos.get("y"),
                "click_backend": "zwlr_virtual_pointer_v1",
            }
        if shutil.which("ydotool"):
            btn_hex = "0xC1" if button == "right" else ("0xC2" if button == "middle" else "0xC0")
            for idx in range(max(1, int(count))):
                subprocess.run(["ydotool", "click", btn_hex], env=hypr_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                if idx + 1 < count:
                    time.sleep(0.055)
            return {"ok": True, "button": button, "count": count, "x": pos.get("x"), "y": pos.get("y"), "click_backend": "ydotool"}
        return {"ok": False, "button": button, "x": pos.get("x"), "y": pos.get("y"), "click_backend": "cursor_only", "error": self.pointer.last_error}

    def button_state(self, button: str, pressed: bool) -> Dict[str, Any]:
        ok = self.pointer.button(button, pressed)
        return {
            "ok": ok,
            "button": button,
            "pressed": bool(pressed),
            "backend": "zwlr_virtual_pointer_v1" if ok else "unavailable",
            "error": "" if ok else self.pointer.last_error,
        }

    def scroll(self, dx: float = 0.0, dy: float = 0.0) -> Dict[str, Any]:
        ok = self.pointer.scroll(dx=dx, dy=dy)
        return {
            "ok": ok,
            "dx": float(dx),
            "dy": float(dy),
            "backend": "zwlr_virtual_pointer_v1" if ok else "unavailable",
            "error": "" if ok else self.pointer.last_error,
        }

    def send_shortcut(self, mods: str, key: str) -> Dict[str, Any]:
        clean_key = str(key or "").strip()
        if not clean_key:
            return {"ok": False, "error": "missing key"}
        clean_mods = str(mods or "").strip().upper()
        ok = self.hypr.dispatch("sendshortcut", f"{clean_mods},{clean_key},activewindow")
        return {"ok": ok, "mods": clean_mods, "key": clean_key}

    def type_text(self, text: str) -> Dict[str, Any]:
        s = str(text or "")
        if not s:
            return {"ok": False, "error": "empty text"}
        env = hypr_env()
        if shutil.which("wtype"):
            r = subprocess.run(["wtype", s], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            if r.returncode == 0:
                return {"ok": True, "backend": "wtype", "chars": len(s)}
        if shutil.which("wl-copy"):
            subprocess.run(["wl-copy"], input=s, text=True, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            aw = self.hypr.active_window()
            cls = str(aw.get("class") or "").lower()
            is_term = any(h in cls for h in _TERMINAL_CLASS_HINTS)
            mods = "CTRL SHIFT" if is_term else "CTRL"
            self.hypr.dispatch("sendshortcut", f"{mods},V,activewindow")
            return {"ok": True, "backend": "wl-copy+paste", "terminal": is_term, "chars": len(s)}
        return {"ok": False, "error": "no wtype or wl-copy available"}


if __name__ == "__main__":
    vp = WaylandVirtualPointer()
    res = vp.probe_noop()
    vp.close()
    print(json.dumps(res, indent=2))
    raise SystemExit(0 if res.get("ok") else 1)
