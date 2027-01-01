#!/usr/bin/env python3
"""awnix_wm — Canonical Hyprland 0.45+ Window Manager Kernel for AitherOS.

Single authority for:
  - Extension manifest role loading (`~/.local/share/awnix/extensions/*/extension.json`
    + bundled `extensions/*.extension.json` fallback)
  - Universal default-first-class window classification (`classify_window`)
  - Safe Hyprland 0.45+ minimize (`minimize_window` — NEVER dispatches `settiled` into `special:*`)
  - Two-phase Hyprland 0.45+ restore (`restore_window`)
  - Chrome/panel-protected window close (`close_window`)
  - Focus/raise (`focus_or_raise`), work area math (`work_area`), and direct socket Hyprland IPC
"""

from __future__ import annotations

import copy
import fcntl
import json
import math
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

VALID_ROLES = frozenset({"app", "utility", "hud", "panel", "chrome", "modal"})
DOCKED_SPECIAL_NAMES = frozenset({"special:hotbar", "special:minimized"})
STAGE_WS_PREFIX = "special:stage-"
MINIMIZED_HOMES_FILE = Path.home() / ".local" / "state" / "awnix" / "minimized-homes.json"
MINIMIZED_WS_CONF = Path.home() / ".config" / "hypr" / "conf.d" / "79-awnix-minimized-workspaces.conf"

_RATIONAL_SCALES: Tuple[Tuple[int, int], ...] = (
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

DEFAULT_MONITOR_CACHE_TTL_S = 0.75
_MONITOR_CACHE_LOCK = threading.Lock()
_MONITOR_CACHE: Dict[str, Any] = {
    "ts": 0.0,
    "generation": 0,
    "signature": "",
    "monitors": [],
    "last_reason": "",
}
_MONITOR_HOTPLUG_EVENTS = frozenset({
    "monitoradded",
    "monitoraddedv2",
    "monitorremoved",
    "monitorremovedv2",
    "configreloaded",
})

ROLE_DEFAULTS: Dict[str, Dict[str, bool]] = {
    "app": {"manageable": True, "stageable": True, "minimizable": True, "closable": True},
    "utility": {"manageable": True, "stageable": False, "minimizable": True, "closable": True},
    "hud": {"manageable": False, "stageable": False, "minimizable": False, "closable": True},
    "panel": {"manageable": False, "stageable": False, "minimizable": False, "closable": False},
    "chrome": {"manageable": False, "stageable": False, "minimizable": False, "closable": False},
    "modal": {"manageable": False, "stageable": False, "minimizable": False, "closable": True},
}

MODAL_CLASSES = frozenset({
    "zenity",
    "kdialog",
    "hyprpolkitagent",
    "polkit-gnome-authentication-agent-1",
    "polkit-kde-authentication-agent-1",
    "gcr-prompter",
    "lxqt-policykit-agent",
})
MODAL_CLASS_PREFIXES = (
    "xdg-desktop-portal",
    "org.freedesktop.impl.portal.",
    "pinentry",
    "polkit-",
)

PANEL_CLASSES = frozenset({
    "chrome-127.0.0.1__embed_taskbar-default",
    "chrome-app.aitherium.com__embed_taskbar-default",
    "chrome-127.0.0.1__copilot_sidepanel.html-default",
    "chrome-hlmfknhcfhjjngckfpacgleffckpmphe__sidepanel.html-default",
    "awnix-stage",
    "awnix-mmo-hotbar",
    "awnix-window-strip",
    # Note: awnix-control-center is a full GTK4 utility app (control-center.extension.json role="utility")
    # and must remain gesture-manageable/minimizable/closable, NOT blocked as a fixed panel.
    "waybar",
})

PANEL_CLASS_SUBSTRINGS = (
    "__embed_taskbar",
    "__copilot_sidepanel",
    "__sidepanel.html",
    "aitherium.com__os",
)

CHROME_CLASSES = frozenset({
    "awnix-radial",
    "awnix-draw-type",
    "awnix-desktop-scrubber",
    "awnix-palette",
    "awnix-keyhud",
    "awnix-osd",
    "awnix-window-fx",
    "awnix-right-handle",
    "awconnect",
})

STAGE_EXEMPT_APP_CLASSES = frozenset({
    "com.moonlight_stream.moonlight",
    "moonlight",
    "awbeam",
})

DESK_CHROME_TITLES = frozenset({
    "",
    "aither",
    "aitheros",
    "aitheros overlay",
    "aitheros orb",
    "aitheros fairy",
    "aitheros toast",
    "aitheros osd",
    "aitheros window fx",
    "aitheros stratagem caller",
    "aither radial constellation",
    "aither launcher",
    "aither desk",
    "aither spirit",
    "aither spirit trail",
    "aither nudge",
    "aither swarm",
    "needs you",
    "ask aither",
    "aither quick menu",
    "aither command",
    "aither pinned fairy",
    "aither taskbar",
    "aither taskbar · open",
    "desk",
})

DESK_USER_APP_MARKERS = (
    "aithershell",
    "terminal",
    "aitherbrowser",
    "aither browser",
    "aitherdesk",
    "settings",
    "explore",
    "decisions",
    "inbox",
    "stage &",
    "cast &",
    "fleet",
    "phone",
    "console",
    "strata",
    "mission control",
    "notebooks",
    "boards",
    "localai",
    "darkmatter",
    "hearth",
    "canvas",
    "browser",
    "business",
    "studio",
    "capture",
    "mail",
    "calendar",
    "chat",
    "voice",
    "search",
    "aithernet",
    "eusyra",
    "iris",
    "saga",
    "vera",
    "demi",
    "hera",
    "atlas",
    "awcode",
    "hydra",
    "uprize",
    "fairies",
    "beadspace",
    "a2a",
    "mcp",
    "agents",
    "workflows",
    "skills",
    "models",
    "forge",
    "files",
    "documents",
    "notes",
    "tasks",
    "editor",
    "media",
    "viewer",
    "support",
    "doctor",
    "theme",
    "manual",
    "vault",
    "memory",
    "docs",
    "workspace",
    "graph",
    "popped out",
    "assistant panel",
)

TASKBAR_TITLES = frozenset({"aither taskbar", "aither taskbar · open"})


def _home_path(home: Optional[Path | str] = None) -> Path:
    return Path(home) if home is not None else Path.home()


def runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def _norm_addr(addr: Any) -> str:
    s = str(addr or "").strip().lower()
    if not s:
        return ""
    return s if s.startswith("0x") else f"0x{s}"


def _workspace_name_of(client_or_ws: Any) -> str:
    if isinstance(client_or_ws, str):
        return client_or_ws.strip()
    if isinstance(client_or_ws, Mapping):
        ws = client_or_ws.get("workspace") if "workspace" in client_or_ws else client_or_ws
        if isinstance(ws, Mapping):
            return str(ws.get("name") or "").strip()
    return ""


def is_special_workspace(client_or_ws: Any) -> bool:
    """Return True if a client dict, workspace dict, or workspace name is in `special:*`."""
    if isinstance(client_or_ws, str):
        return client_or_ws.strip().startswith("special:")
    if isinstance(client_or_ws, Mapping):
        ws = client_or_ws.get("workspace") if "workspace" in client_or_ws else client_or_ws
        if isinstance(ws, Mapping):
            name = str(ws.get("name") or "").strip()
            if name.startswith("special:"):
                return True
            try:
                if int(ws.get("id") or 0) < 0:
                    return True
            except (TypeError, ValueError):
                pass
    return False


def is_docked_minimized_workspace(client_or_ws: Any) -> bool:
    """Return True iff `client_or_ws` is in `special:hotbar` or `special:minimized`."""
    if not is_special_workspace(client_or_ws):
        return False
    name = _workspace_name_of(client_or_ws)
    return (
        name in DOCKED_SPECIAL_NAMES
        or name.startswith("special:hotbar")
        or name.startswith("special:minimized")
    )


def parse_stage_ws_id(ws_name: Any) -> int:
    """Return home workspace ID (>0) for `special:stage-<N>`, else 0."""
    s = _workspace_name_of(ws_name) if isinstance(ws_name, Mapping) else str(ws_name or "").strip()
    if not s.startswith(STAGE_WS_PREFIX):
        return 0
    try:
        wid = int(s[len(STAGE_WS_PREFIX):].strip())
        return wid if wid > 0 else 0
    except ValueError:
        return 0


# ── Direct Hyprland Socket & CLI IPC ────────────────────────────────────────


def hypr_signature() -> str:
    rt = runtime_dir()
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") or ""
    if sig and (rt / "hypr" / sig / ".socket.sock").exists():
        return sig
    hypr_rt = rt / "hypr"
    if hypr_rt.is_dir():
        try:
            cands = sorted(hypr_rt.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            cands = []
        for cand in cands:
            if (cand / ".socket.sock").exists():
                return cand.name
    return sig


def wayland_display() -> str:
    rt = runtime_dir()
    wd = os.environ.get("WAYLAND_DISPLAY") or ""
    if wd and (rt / wd).exists():
        return wd
    if rt.is_dir():
        try:
            cands = sorted(
                (p for p in rt.glob("wayland-*") if not p.name.endswith(".lock") and p.is_socket()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            cands = []
        if cands:
            return cands[0].name
    return wd


def x11_display() -> str:
    disp = os.environ.get("DISPLAY") or ""
    if disp:
        return disp
    xdir = Path("/tmp/.X11-unix")
    if xdir.is_dir():
        try:
            cands = sorted(
                (p for p in xdir.glob("X*") if p.name[1:].isdigit()),
                key=lambda p: int(p.name[1:]),
            )
        except OSError:
            cands = []
        if cands:
            return f":{cands[0].name[1:]}"
    return disp


def hypr_env() -> Dict[str, str]:
    env = dict(os.environ)
    sig = hypr_signature()
    if sig:
        env["HYPRLAND_INSTANCE_SIGNATURE"] = sig
    wd = wayland_display()
    if wd:
        env["WAYLAND_DISPLAY"] = wd
    disp = x11_display()
    if disp:
        env["DISPLAY"] = disp
    return env


def hypr_socket(payload: str, timeout: float = 0.8) -> Optional[str]:
    sig = hypr_signature()
    if not sig:
        return None
    sock_p = runtime_dir() / "hypr" / sig / ".socket.sock"
    if not sock_p.exists():
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(sock_p))
        s.sendall(payload.encode("utf-8"))
        chunks: List[bytes] = []
        while True:
            data = s.recv(65536)
            if not data:
                break
            chunks.append(data)
        return b"".join(chunks).decode("utf-8", errors="ignore")
    except OSError:
        return None
    finally:
        try:
            s.close()
        except OSError:
            pass


def hypr_json(args: Sequence[str] | str) -> Any:
    parts = [args] if isinstance(args, str) else [str(a) for a in args if str(a)]
    if not parts:
        return None
    raw = hypr_socket("j/" + " ".join(parts))
    if raw is not None:
        try:
            return json.loads(raw)
        except Exception:
            pass
    try:
        out = subprocess.check_output(
            ["hyprctl", *parts, "-j"],
            env=hypr_env(),
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
        )
        return json.loads(out)
    except Exception:
        return None


def hypr_batch(cmds: Sequence[str]) -> bool:
    clean = [str(c).strip() for c in cmds if str(c or "").strip()]
    if not clean:
        return True
    joined = " ; ".join(clean)
    low = joined.lower()
    if "keyword monitor" in low or "output create" in low or "output remove" in low:
        invalidate_monitor_cache("hypr_batch_monitor")
    if hypr_socket("[[BATCH]]" + joined, timeout=1.2) is not None:
        return True
    try:
        res = subprocess.run(
            ["hyprctl", "--batch", joined],
            env=hypr_env(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=2.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def hypr_dispatch(cmd: str, arg: str = "") -> bool:
    line = f"dispatch {cmd} {arg}".strip() if arg else f"dispatch {cmd}".strip()
    return hypr_batch([line])


def list_clients() -> List[Dict[str, Any]]:
    raw = hypr_json(["clients"])
    if isinstance(raw, list):
        return [c for c in raw if isinstance(c, dict)]
    return []


# ── Geometry, Fractional DPI & Multi-Monitor Hotplug Cache ──────────────────


def normalize_monitor_scale(scale: Any) -> float:
    """Snap Hyprland fractional DPI scales (e.g. 1.33 -> 4/3, 1.66 -> 5/3) safely into [0.5, 4.0]."""
    try:
        sc = float(scale if scale is not None else 1.0)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(sc) or sc <= 0.1:
        return 1.0
    sc = max(0.5, min(4.0, sc))
    for num, den in _RATIONAL_SCALES:
        ratio = num / den
        if abs(sc - ratio) < 0.008:
            return ratio
    return sc


def _snap_scale(scale: float) -> float:
    return normalize_monitor_scale(scale)


def effective_monitor_dpi(mon: Optional[Mapping[str, Any]], *, base_dpi: float = 96.0) -> float:
    """Return effective logical DPI for `mon` from its normalized scale factor."""
    sc = normalize_monitor_scale(mon.get("scale") if isinstance(mon, Mapping) else 1.0)
    return round(float(base_dpi) * sc, 2)


def active_monitors(monitors: Optional[Sequence[Mapping[str, Any]]]) -> List[Mapping[str, Any]]:
    """Return valid non-disabled monitors (falling back to all valid mappings if all report disabled)."""
    valid = [m for m in (monitors or ()) if isinstance(m, Mapping)]
    if not valid:
        return []
    enabled = [m for m in valid if not bool(m.get("disabled"))]
    return enabled if enabled else valid


def is_mixed_dpi_layout(
    monitors: Optional[Sequence[Mapping[str, Any]]],
    *,
    tolerance: float = 0.05,
) -> bool:
    """Return True when >=2 active monitors run at meaningfully different fractional DPI scales."""
    mons = active_monitors(monitors)
    if len(mons) < 2:
        return False
    scales = [normalize_monitor_scale(m.get("scale")) for m in mons]
    return (max(scales) - min(scales)) >= max(0.01, float(tolerance))


def monitor_logical_rect(mon: Optional[Mapping[str, Any]]) -> Tuple[int, int, int, int, List[int]]:
    """Return `(x, y, logical_w, logical_h, [left, top, right, bottom])` with rotation & fractional-DPI snapping."""
    if not isinstance(mon, Mapping):
        return (0, 0, 1920, 1080, [8, 32, 0, 56])
    sc = normalize_monitor_scale(mon.get("scale"))
    try:
        transform = int(mon.get("transform") or 0)
    except (TypeError, ValueError):
        transform = 0
    raw_w = mon.get("height") if (transform % 2 == 1) else mon.get("width")
    raw_h = mon.get("width") if (transform % 2 == 1) else mon.get("height")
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
    mw = max(320, int(round(fw / sc)))
    mh = max(240, int(round(fh / sc)))
    res_raw = mon.get("reserved")
    if not isinstance(res_raw, (list, tuple)) or len(res_raw) == 0:
        res_raw = [8, 32, 0, 56]
    res: List[int] = []
    for i in range(4):
        try:
            v = int(res_raw[i]) if i < len(res_raw) else 0
        except (TypeError, ValueError):
            v = 0
        res.append(max(0, v))
    try:
        mx = int(mon.get("x") or 0)
    except (TypeError, ValueError):
        mx = 0
    try:
        my = int(mon.get("y") or 0)
    except (TypeError, ValueError):
        my = 0
    return (mx, my, mw, mh, res)


def _monitor_logical_rect(mon: Optional[Mapping[str, Any]]) -> Tuple[int, int, int, int, List[int]]:
    return monitor_logical_rect(mon)


def monitor_topology_signature(monitors: Optional[Sequence[Mapping[str, Any]]]) -> str:
    """Deterministic topology hash over active monitors for hotplug/DPI change detection."""
    parts: List[str] = []
    for m in active_monitors(monitors):
        mx, my, mw, mh, res = monitor_logical_rect(m)
        sc = normalize_monitor_scale(m.get("scale"))
        try:
            tr = int(m.get("transform") or 0)
        except (TypeError, ValueError):
            tr = 0
        name = str(m.get("name") or "")
        mid = str(m.get("id") if m.get("id") is not None else "")
        parts.append(f"{name}|{mid}|{mx},{my},{mw}x{mh}|s={sc:.4f}|t={tr}|r={res[0]},{res[1]},{res[2]},{res[3]}")
    parts.sort()
    return ";".join(parts)


def monitor_cache_generation() -> int:
    """Return monotonically increasing generation bumped on every hotplug cache invalidation."""
    with _MONITOR_CACHE_LOCK:
        return int(_MONITOR_CACHE["generation"])


def invalidate_monitor_cache(reason: str = "") -> int:
    """Invalidate cached Hyprland monitors immediately (e.g. on monitoradded/monitorremoved hotplug)."""
    with _MONITOR_CACHE_LOCK:
        _MONITOR_CACHE["ts"] = 0.0
        _MONITOR_CACHE["signature"] = ""
        _MONITOR_CACHE["monitors"] = []
        _MONITOR_CACHE["generation"] = int(_MONITOR_CACHE["generation"]) + 1
        _MONITOR_CACHE["last_reason"] = str(reason or "manual")
        return int(_MONITOR_CACHE["generation"])


def handle_hypr_monitor_event(event_line: str) -> bool:
    """Invalidate monitor cache when a Hyprland IPC2 event signals display hotplug or reload."""
    raw = str(event_line or "").strip()
    if not raw:
        return False
    ev = raw.split(">>", 1)[0].strip().lower()
    if ev in _MONITOR_HOTPLUG_EVENTS:
        invalidate_monitor_cache(ev)
        return True
    return False


def get_monitors_cached(
    *,
    max_age_s: float = DEFAULT_MONITOR_CACHE_TTL_S,
    force_refresh: bool = False,
    include_disabled: bool = False,
    _hypr_json_fn: Optional[Callable[[List[str]], Any]] = None,
    _now_fn: Optional[Callable[[], float]] = None,
) -> List[Dict[str, Any]]:
    """Return Hyprland monitors with TTL caching that auto-invalidates on hotplug or topology change."""
    now_fn = _now_fn or time.monotonic
    now = float(now_fn())
    ttl = max(0.0, float(max_age_s))

    with _MONITOR_CACHE_LOCK:
        cached = _MONITOR_CACHE["monitors"]
        age = now - float(_MONITOR_CACHE["ts"] or 0.0)
        if not force_refresh and ttl > 0.0 and cached and 0.0 <= age < ttl:
            rows = [copy.deepcopy(m) for m in cached]
            return rows if include_disabled else [dict(m) for m in active_monitors(rows)]

    h_json = _hypr_json_fn or hypr_json
    raw = h_json(["monitors"]) or []
    fresh = [copy.deepcopy(m) for m in raw if isinstance(m, Mapping)]
    sig = monitor_topology_signature(fresh)

    with _MONITOR_CACHE_LOCK:
        prev_sig = str(_MONITOR_CACHE.get("signature") or "")
        if prev_sig and sig != prev_sig:
            _MONITOR_CACHE["generation"] = int(_MONITOR_CACHE["generation"]) + 1
            _MONITOR_CACHE["last_reason"] = "topology_changed"
        _MONITOR_CACHE["monitors"] = [copy.deepcopy(m) for m in fresh]
        _MONITOR_CACHE["signature"] = sig
        _MONITOR_CACHE["ts"] = now

    return fresh if include_disabled else [dict(m) for m in active_monitors(fresh)]


def xwayland_zero_scaling_configured(
    conf_dirs: Optional[Sequence[Path | str]] = None,
    *,
    home: Optional[Path | str] = None,
) -> bool:
    """Return True if Hyprland config enables `xwayland { force_zero_scaling = true }`."""
    paths: List[Path] = []
    if conf_dirs is not None:
        for item in conf_dirs:
            p = Path(item)
            if p.is_file():
                paths.append(p)
            elif p.is_dir():
                paths.extend(sorted(p.glob("*.conf")))
    else:
        h = _home_path(home)
        for cand in (
            h / ".config" / "hypr" / "hyprland.conf",
            h / ".config" / "hypr" / "conf.d",
            Path(__file__).resolve().parent / "hypr-conf.d",
        ):
            if cand.is_file():
                paths.append(cand)
            elif cand.is_dir():
                paths.extend(sorted(cand.glob("*.conf")))

    for path in paths:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        in_xwayland = False
        depth = 0
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue
            low = line.lower()
            if re.match(r"^xwayland\s*\{", low):
                in_xwayland = True
                depth = line.count("{") - line.count("}")
                if re.search(r"force_zero_scaling\s*=\s*(?:true|1|yes)\b", low):
                    return True
                if depth <= 0:
                    in_xwayland = False
                continue
            if in_xwayland:
                if re.search(r"\bforce_zero_scaling\s*=\s*(?:true|1|yes)\b", low):
                    return True
                depth += line.count("{") - line.count("}")
                if depth <= 0:
                    in_xwayland = False
            elif re.match(r"^xwayland:force_zero_scaling\s*=\s*(?:true|1|yes)\b", low):
                return True
    return False


def find_monitor_for_point(
    x: int,
    y: int,
    monitors: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Optional[Mapping[str, Any]]:
    """Return the active monitor containing logical point `(x, y)` or nearest active monitor if none contains it."""
    mons = active_monitors(monitors)
    if not mons:
        return None
    px, py = int(x), int(y)
    for m in mons:
        mx, my, mw, mh, _res = monitor_logical_rect(m)
        if mx <= px < (mx + mw) and my <= py < (my + mh):
            return m
    # Nearest monitor center fallback when point is outside all monitor bounds (e.g. unplugged display)
    def _dist_sq(m: Mapping[str, Any]) -> float:
        mx, my, mw, mh, _ = monitor_logical_rect(m)
        cx = mx + mw * 0.5
        cy = my + mh * 0.5
        return (px - cx) ** 2 + (py - cy) ** 2

    return min(mons, key=_dist_sq)


def find_monitor_for_client(
    client: Optional[Mapping[str, Any]],
    monitors: Optional[Sequence[Mapping[str, Any]]] = None,
) -> Optional[Mapping[str, Any]]:
    """Resolve the best active monitor for a Hyprland `client` (by monitor id, active rect center, or focused)."""
    mons = active_monitors(monitors)
    if not mons:
        return None
    if isinstance(client, Mapping):
        mon_val = client.get("monitor")
        if mon_val is not None and not isinstance(mon_val, bool):
            for m in mons:
                if isinstance(mon_val, int) and m.get("id") == mon_val:
                    return m
                if isinstance(mon_val, str) and (
                    str(m.get("name") or "") == mon_val or str(m.get("id") or "") == mon_val
                ):
                    return m
        at = client.get("at")
        sz = client.get("size")
        if isinstance(at, (list, tuple)) and len(at) >= 2:
            try:
                cx = int(at[0] or 0) + (int(sz[0] or 0) // 2 if isinstance(sz, (list, tuple)) and len(sz) >= 1 else 0)
                cy = int(at[1] or 0) + (int(sz[1] or 0) // 2 if isinstance(sz, (list, tuple)) and len(sz) >= 2 else 0)
                hit = find_monitor_for_point(cx, cy, mons)
                if hit is not None:
                    return hit
            except (TypeError, ValueError):
                pass
    return next((m for m in mons if m.get("focused")), mons[0])


def work_area(
    monitors: Optional[List[Dict[str, Any]]] = None,
    *,
    include_strip: bool = False,
    strip_width: int = 226,
    zen: bool = False,
    top_bar_h: int = 32,
    monitor_id: Optional[int] = None,
    monitor_name: Optional[str] = None,
    point: Optional[Tuple[int, int]] = None,
    client: Optional[Mapping[str, Any]] = None,
) -> Tuple[int, int, int, int]:
    """Compute logical `(wx, wy, ww, wh)` usable work area on the target or focused active monitor."""
    mons = monitors if monitors is not None else (hypr_json(["monitors"]) or [])
    valid_mons = active_monitors(mons)
    mon: Optional[Mapping[str, Any]] = None
    if monitor_id is not None:
        mon = next((m for m in valid_mons if m.get("id") == monitor_id), None)
    if mon is None and monitor_name:
        mon = next((m for m in valid_mons if str(m.get("name") or "") == monitor_name), None)
    if mon is None and point is not None:
        mon = find_monitor_for_point(point[0], point[1], valid_mons)
    if mon is None and client is not None:
        mon = find_monitor_for_client(client, valid_mons)
    if mon is None:
        mon = next((m for m in valid_mons if m.get("focused")), None)
    if mon is None and valid_mons:
        mon = valid_mons[0]
    if mon is None:
        return (8, 40, 1904, 1092)
    mx, my, mw, mh, res = monitor_logical_rect(mon)
    if zen:
        th = max(0, int(top_bar_h))
        return (mx, my + th, max(320, mw), max(240, mh - th))
    top_res = res[1]
    bot_res = res[3]
    rx0 = max(8, res[0])
    if include_strip:
        rx0 = max(rx0, int(strip_width))
    ry0 = max(76, top_res + 16) if top_res >= 56 else max(40, top_res + 8)
    rx1 = max(8, res[2])
    ry1 = max(68, bot_res + 12) if bot_res >= 48 else max(8, bot_res + 8)
    return (mx + rx0, my + ry0, max(320, mw - rx0 - rx1), max(240, mh - ry0 - ry1))


def clamp_window_rect(
    rect: Tuple[int, int, int, int],
    work_rect: Tuple[int, int, int, int],
    *,
    min_w: int = 240,
    min_h: int = 160,
    margin: int = 0,
    allow_partial: bool = False,
) -> Tuple[int, int, int, int]:
    """Clamp `(x, y, w, h)` cleanly into `work_rect` so zero windows ever spawn or drift off-screen."""
    rx, ry, rw, rh = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
    wx, wy, ww, wh = (int(work_rect[0]), int(work_rect[1]), max(160, int(work_rect[2])), max(120, int(work_rect[3])))
    pad = max(0, int(margin))
    avail_w = max(160, ww - pad * 2)
    avail_h = max(120, wh - pad * 2)
    eff_min_w = min(max(120, int(min_w)), avail_w)
    eff_min_h = min(max(96, int(min_h)), avail_h)

    cw = max(eff_min_w, min(avail_w, rw))
    ch = max(eff_min_h, min(avail_h, rh))

    if allow_partial:
        min_vis_x = min(160, max(80, cw // 2))
        min_vis_y = min(100, max(64, ch // 2))
        min_x = wx - max(0, int(cw * 0.40))
        max_x = wx + ww - min_vis_x
        if max_x < min_x:
            min_x = max_x = wx + pad
        min_y = wy
        max_y = max(wy, wy + wh - min_vis_y)
    else:
        min_x = wx + pad
        max_x = max(min_x, wx + ww - pad - cw)
        min_y = wy + pad
        max_y = max(min_y, wy + wh - pad - ch)

    cx = max(min_x, min(max_x, rx))
    cy = max(min_y, min(max_y, ry))
    return (cx, cy, cw, ch)


def is_rect_offscreen(
    rect: Tuple[int, int, int, int],
    monitors: Sequence[Mapping[str, Any]],
    *,
    min_visible_px: int = 64,
) -> bool:
    """Return True if `(x, y, w, h)` lacks at least `min_visible_px` visible intersection on any active monitor."""
    valid_mons = active_monitors(monitors)
    if not valid_mons:
        return False
    rx, ry, rw, rh = (int(rect[0]), int(rect[1]), max(1, int(rect[2])), max(1, int(rect[3])))
    need_w = min(max(24, int(min_visible_px)), rw)
    need_h = min(max(24, int(min_visible_px)), rh)
    for m in valid_mons:
        mx, my, mw, mh, res = monitor_logical_rect(m)
        top_bar = res[1] if len(res) > 1 else 0
        vis_x = min(rx + rw, mx + mw) - max(rx, mx)
        vis_y = min(ry + rh, my + mh) - max(ry, my + top_bar)
        # Also ensure top grab-strip isn't trapped above the monitor's top bar
        title_ok = ry >= (my + top_bar - 4) and ry <= (my + mh - 36)
        if vis_x >= need_w and vis_y >= need_h and title_ok:
            return False
    return True


def scale_rect_for_dpi_transfer(
    rect: Tuple[int, int, int, int],
    src_mon: Optional[Mapping[str, Any]],
    dst_mon: Optional[Mapping[str, Any]],
    dst_work_rect: Tuple[int, int, int, int],
    *,
    xwayland_zero_scaling: bool = False,
    is_xwayland: bool = False,
    margin: int = 8,
) -> Tuple[int, int, int, int]:
    """Compute safe mixed-DPI fallback geometry when moving/rescuing a window onto `dst_mon`."""
    rx, ry, rw, rh = (int(rect[0]), int(rect[1]), max(120, int(rect[2])), max(96, int(rect[3])))
    dwx, dwy, dww, dwh = (
        int(dst_work_rect[0]),
        int(dst_work_rect[1]),
        max(160, int(dst_work_rect[2])),
        max(120, int(dst_work_rect[3])),
    )
    src_scale = normalize_monitor_scale(src_mon.get("scale") if isinstance(src_mon, Mapping) else 1.0)
    dst_scale = normalize_monitor_scale(dst_mon.get("scale") if isinstance(dst_mon, Mapping) else 1.0)

    tw, th = rw, rh
    if is_xwayland and xwayland_zero_scaling and abs(src_scale - dst_scale) >= 0.05:
        # With xwayland force_zero_scaling=true, XWayland surfaces render at 1:1 physical pixels;
        # rescale logical geometry proportionally when jumping across mixed-DPI monitors.
        ratio = max(0.5, min(2.0, dst_scale / src_scale))
        tw = max(240, int(round(rw * ratio)))
        th = max(160, int(round(rh * ratio)))

    # Keep relative origin anchored cleanly when transferring from a known source monitor
    if isinstance(src_mon, Mapping):
        sx, sy, sw, sh, _ = monitor_logical_rect(src_mon)
        rel_x = max(0.0, min(1.0, (rx - sx) / max(1.0, float(sw))))
        rel_y = max(0.0, min(1.0, (ry - sy) / max(1.0, float(sh))))
        tx = dwx + int(round(rel_x * max(0, dww - min(tw, dww))))
        ty = dwy + int(round(rel_y * max(0, dwh - min(th, dwh))))
    else:
        tx, ty = rx, ry

    return clamp_window_rect((tx, ty, tw, th), (dwx, dwy, dww, dwh), margin=margin)


def infer_surface_kind(client_or_kind: Any, *, home: Optional[Path | str] = None) -> str:
    """Infer semantic geometry profile (`app`, `dialog`, `popover`, `utility`, `terminal`, `pip`, `media`)."""
    if isinstance(client_or_kind, str):
        k = client_or_kind.strip().lower()
        if k in ("app", "dialog", "modal", "popover", "utility", "terminal", "pip", "media"):
            return "dialog" if k == "modal" else k
        return "app"
    if not isinstance(client_or_kind, Mapping):
        return "app"
    info = classify_window(client_or_kind, home=home)
    role = str(info.get("role") or "app")
    if role == "modal":
        return "dialog"
    if client_or_kind.get("pinned"):
        return "pip"
    cls = str(client_or_kind.get("class") or client_or_kind.get("initialClass") or "").strip().lower()
    title = str(client_or_kind.get("title") or client_or_kind.get("initialTitle") or "").strip().lower()
    hay = f"{cls} {title}"
    if any(tok in hay for tok in ("popover", "quick menu", "picker", "tooltip", "drawer")):
        return "popover"
    if role == "utility" or any(tok in hay for tok in ("pavucontrol", "volume", "calculator", "assistant panel", "inspector")):
        return "utility"
    if any(tok in hay for tok in ("aithershell", "terminal", "foot", "kitty", "ghostty", "alacritty", "wezterm", "awsh")):
        return "terminal"
    if any(tok in hay for tok in ("capture", "iris", "media", "mpv", "vlc", "loupe")):
        return "media"
    if any(tok in hay for tok in ("settings", "preferences", "confirm", "dialog", "open file", "save as")):
        return "dialog"
    return "app"


def compute_default_geometry(
    kind_or_client: Any = "app",
    work_rect: Optional[Tuple[int, int, int, int]] = None,
    *,
    monitors: Optional[List[Dict[str, Any]]] = None,
    existing_clients: Optional[Sequence[Mapping[str, Any]]] = None,
    cascade_index: int = 0,
    preferred_size: Optional[Tuple[int, int]] = None,
    parent_rect: Optional[Tuple[int, int, int, int]] = None,
    home: Optional[Path | str] = None,
) -> Tuple[int, int, int, int]:
    """Compute smart, optically centered, strictly on-screen `(x, y, w, h)` for any surface kind."""
    client_arg = kind_or_client if isinstance(kind_or_client, Mapping) else None
    wa = (
        tuple(int(v) for v in work_rect[:4])
        if work_rect is not None
        else work_area(monitors=monitors, client=client_arg)
    )
    wx, wy, ww, wh = wa[0], wa[1], max(320, wa[2]), max(240, wa[3])
    kind = infer_surface_kind(kind_or_client, home=home)

    profiles: Dict[str, Tuple[float, float, int, int, int, int, float]] = {
        # kind: (w_ratio, h_ratio, min_w, max_w, min_h, max_h, y_optical_bias)
        "app": (0.78, 0.82, 720, 1440, 480, 920, 0.0),
        "dialog": (0.42, 0.50, 420, 680, 280, 560, -0.03),
        "popover": (0.28, 0.44, 340, 460, 260, 520, -0.02),
        "utility": (0.36, 0.72, 420, 640, 440, 840, 0.0),
        "terminal": (0.64, 0.68, 640, 1120, 400, 720, 0.0),
        "media": (0.74, 0.78, 680, 1360, 460, 880, 0.0),
        "pip": (0.34, 0.36, 360, 640, 220, 400, 0.0),
    }
    wr, hr, min_w, max_w, min_h, max_h, y_bias = profiles.get(kind, profiles["app"])
    margin = 12 if kind in ("popover", "dialog", "pip") else 8

    if preferred_size is not None and len(preferred_size) >= 2:
        tw = int(preferred_size[0] or 0)
        th = int(preferred_size[1] or 0)
    else:
        tw = max(min_w, min(max_w, int(round(ww * wr))))
        th = max(min_h, min(max_h, int(round(wh * hr))))

    tw = min(tw, max(160, ww - margin * 2))
    th = min(th, max(120, wh - margin * 2))

    if kind == "pip":
        tx = wx + ww - tw - 16
        ty = wy + 12
    elif parent_rect is not None and len(parent_rect) >= 4 and kind in ("dialog", "popover"):
        px, py, pw, ph = (int(parent_rect[0]), int(parent_rect[1]), int(parent_rect[2]), int(parent_rect[3]))
        tx = px + (pw - tw) // 2
        ty = py + (ph - th) // 2 + int(round(ph * y_bias))
    else:
        tx = wx + (ww - tw) // 2
        ty = wy + (wh - th) // 2 + int(round(wh * y_bias))

    # Gentle anti-stack cascade offset when multiple main/terminal windows share the exact origin
    step = max(0, int(cascade_index))
    if step == 0 and existing_clients and kind in ("app", "terminal", "media"):
        origins = set()
        for c in existing_clients:
            if not isinstance(c, Mapping):
                continue
            at = c.get("at")
            if isinstance(at, (list, tuple)) and len(at) >= 2:
                try:
                    origins.add((int(at[0] or 0), int(at[1] or 0)))
                except (TypeError, ValueError):
                    pass
        while step < 6 and any(abs(tx + step * 28 - ox) <= 18 and abs(ty + step * 24 - oy) <= 18 for ox, oy in origins):
            step += 1
    if step > 0 and kind not in ("dialog", "popover", "pip"):
        tx += (step % 6) * 28
        ty += (step % 6) * 24

    return clamp_window_rect((tx, ty, tw, th), (wx, wy, ww, wh), min_w=min(min_w, tw), min_h=min(min_h, th), margin=margin)


SNAP_LAYOUTS = frozenset({
    "left",
    "right",
    "top",
    "bottom",
    "center",
    "max",
    "left-wide",
    "right-narrow",
    "top-left",
    "top-right",
    "bottom-left",
    "bottom-right",
})


def compute_snap_rect(
    layout: str,
    work_rect: Tuple[int, int, int, int],
    *,
    gap: int = 8,
) -> Tuple[int, int, int, int]:
    """Compute crisp, strictly on-screen `(x, y, w, h)` for any Aitherium snap/tile layout."""
    wx, wy, ww, wh = (int(work_rect[0]), int(work_rect[1]), max(320, int(work_rect[2])), max(240, int(work_rect[3])))
    g = max(0, int(gap))
    key = str(layout or "center").strip().lower()
    half_w = max(160, (ww - g) // 2)
    half_h = max(120, (wh - g) // 2)

    if key == "left":
        rect = (wx, wy, half_w, wh)
    elif key == "right":
        rect = (wx + ww - half_w, wy, half_w, wh)
    elif key == "top":
        rect = (wx, wy, ww, half_h)
    elif key == "bottom":
        rect = (wx, wy + wh - half_h, ww, half_h)
    elif key == "left-wide":
        w_wide = max(240, int(round((ww - g) * 0.65)))
        rect = (wx, wy, w_wide, wh)
    elif key == "right-narrow":
        w_wide = max(240, int(round((ww - g) * 0.65)))
        w_nar = max(200, ww - g - w_wide)
        rect = (wx + ww - w_nar, wy, w_nar, wh)
    elif key == "top-left":
        rect = (wx, wy, half_w, half_h)
    elif key == "top-right":
        rect = (wx + ww - half_w, wy, half_w, half_h)
    elif key == "bottom-left":
        rect = (wx, wy + wh - half_h, half_w, half_h)
    elif key == "bottom-right":
        rect = (wx + ww - half_w, wy + wh - half_h, half_w, half_h)
    elif key == "max":
        rect = (wx, wy, ww, wh)
    else:
        # "center": calm obsidian stage focus (~80% x 86%, strictly centered)
        cw = max(480, min(ww, int(round(ww * 0.80))))
        ch = max(320, min(wh, int(round(wh * 0.86))))
        rect = (wx + (ww - cw) // 2, wy + (wh - ch) // 2, cw, ch)
    return clamp_window_rect(rect, (wx, wy, ww, wh), min_w=160, min_h=120, margin=0)


def snap_window(
    addr: str,
    layout: str,
    *,
    client: Optional[Mapping[str, Any]] = None,
    monitors: Optional[List[Dict[str, Any]]] = None,
    sleep_s: float = 0.02,
    _hypr_json_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_batch_fn: Optional[Callable[[List[str]], Any]] = None,
    _sleep_fn: Optional[Callable[[float], Any]] = None,
) -> Dict[str, Any]:
    """Snap a manageable window cleanly to an Aitherium tile layout on its active monitor."""
    clean_addr = str(addr or "").strip()
    key = str(layout or "").strip().lower()
    if not clean_addr:
        return {"ok": False, "address": "", "error": "empty_address"}
    if key not in SNAP_LAYOUTS:
        return {"ok": False, "address": clean_addr, "error": f"unsupported_layout:{key}"}

    h_json = _hypr_json_fn or hypr_json
    h_batch = _hypr_batch_fn or hypr_batch
    sleep_fn = _sleep_fn or time.sleep

    cur_win: Optional[Mapping[str, Any]] = client
    if cur_win is None:
        raw_clients = h_json(["clients"]) or []
        if isinstance(raw_clients, list):
            cur_win = next(
                (c for c in raw_clients if isinstance(c, Mapping) and str(c.get("address") or "").strip() == clean_addr),
                None,
            )
    if cur_win is not None:
        info = classify_window(cur_win)
        if not info.get("manageable"):
            return {"ok": False, "address": clean_addr, "error": f"not_manageable:{info['role']}"}
        if is_special_workspace(cur_win):
            return {"ok": False, "address": clean_addr, "error": "special_workspace"}

    mons = monitors if monitors is not None else (h_json(["monitors"]) or [])
    wa = work_area(monitors=mons if isinstance(mons, list) else None, client=cur_win)
    rx, ry, rw, rh = compute_snap_rect(key, wa)

    phase1: List[str] = []
    was_fullscreen = bool(
        cur_win is not None
        and (int(cur_win.get("fullscreen") or 0) > 0 or int(cur_win.get("fullscreenClient") or 0) > 0)
    )
    was_floating = bool(cur_win.get("floating")) if cur_win is not None else False
    if was_fullscreen:
        phase1.append(f"dispatch focuswindow address:{clean_addr}")
        phase1.append("dispatch fullscreenstate 0 0")
    if not was_floating:
        phase1.append(f"dispatch setfloating address:{clean_addr}")
    if phase1:
        h_batch(phase1)
        if sleep_s > 0:
            sleep_fn(sleep_s)

    phase2: List[str] = [
        f"dispatch resizewindowpixel exact {rw} {rh},address:{clean_addr}",
        f"dispatch movewindowpixel exact {rx} {ry},address:{clean_addr}",
        f"dispatch alterzorder top,address:{clean_addr}",
        f"dispatch focuswindow address:{clean_addr}",
    ]
    h_batch(phase2)
    return {
        "ok": True,
        "address": clean_addr,
        "layout": key,
        "rect": (rx, ry, rw, rh),
        "phase1": phase1,
        "phase2": phase2,
    }


def ensure_on_screen(
    addr: str,
    *,
    client: Optional[Mapping[str, Any]] = None,
    monitors: Optional[List[Dict[str, Any]]] = None,
    _hypr_json_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_batch_fn: Optional[Callable[[List[str]], Any]] = None,
) -> Dict[str, Any]:
    """Clamp an off-screen floating window safely back onto its nearest connected monitor."""
    clean_addr = str(addr or "").strip()
    if not clean_addr:
        return {"ok": False, "address": "", "moved": False, "error": "empty_address"}
    h_json = _hypr_json_fn or hypr_json
    h_batch = _hypr_batch_fn or hypr_batch

    cur_win: Optional[Mapping[str, Any]] = client
    if cur_win is None:
        raw_clients = h_json(["clients"]) or []
        if isinstance(raw_clients, list):
            cur_win = next(
                (c for c in raw_clients if isinstance(c, Mapping) and str(c.get("address") or "").strip() == clean_addr),
                None,
            )
    if cur_win is None:
        return {"ok": False, "address": clean_addr, "moved": False, "error": "not_found"}

    at = cur_win.get("at") or [0, 0]
    sz = cur_win.get("size") or [0, 0]
    if len(at) < 2 or len(sz) < 2:
        return {"ok": True, "address": clean_addr, "moved": False}
    rect = (int(at[0] or 0), int(at[1] or 0), int(sz[0] or 0), int(sz[1] or 0))
    if rect[2] <= 0 or rect[3] <= 0:
        return {"ok": True, "address": clean_addr, "moved": False}

    mons = monitors if monitors is not None else (h_json(["monitors"]) or [])
    valid_mons = active_monitors(mons)
    if not valid_mons:
        return {"ok": True, "address": clean_addr, "moved": False, "rect": rect}

    mon_ids = {m.get("id") for m in valid_mons if m.get("id") is not None}
    mon_names = {str(m.get("name") or "") for m in valid_mons if m.get("name")}
    win_mon = cur_win.get("monitor")
    stale_monitor = (
        win_mon is not None
        and not isinstance(win_mon, bool)
        and (
            (isinstance(win_mon, int) and mon_ids and win_mon not in mon_ids)
            or (isinstance(win_mon, str) and mon_names and win_mon not in mon_names and win_mon not in {str(i) for i in mon_ids})
        )
    )
    wa = work_area(monitors=[dict(m) for m in valid_mons], client=cur_win)
    overflows_target = rect[2] > wa[2] or rect[3] > wa[3]
    if not is_rect_offscreen(rect, valid_mons) and not stale_monitor and not overflows_target:
        return {"ok": True, "address": clean_addr, "moved": False, "rect": rect}

    nx, ny, nw, nh = clamp_window_rect(rect, wa, margin=8)
    cmds = [
        f"dispatch resizewindowpixel exact {nw} {nh},address:{clean_addr}",
        f"dispatch movewindowpixel exact {nx} {ny},address:{clean_addr}",
    ]
    h_batch(cmds)
    return {"ok": True, "address": clean_addr, "moved": True, "rect": (nx, ny, nw, nh), "cmds": cmds}


def reconcile_windows_after_hotplug(
    clients: Optional[Sequence[Mapping[str, Any]]] = None,
    monitors: Optional[Sequence[Mapping[str, Any]]] = None,
    *,
    invalidate_cache: bool = True,
    dry_run: bool = False,
    xwayland_zero_scaling: Optional[bool] = None,
    home: Optional[Path | str] = None,
    _hypr_json_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_batch_fn: Optional[Callable[[List[str]], Any]] = None,
) -> Dict[str, Any]:
    """Rescue off-screen, disconnected-monitor, or oversized floating windows after display hotplug/DPI change."""
    if invalidate_cache:
        invalidate_monitor_cache("hotplug_reconcile")

    h_json = _hypr_json_fn or hypr_json
    h_batch = _hypr_batch_fn or hypr_batch

    raw_mons = list(monitors) if monitors is not None else (h_json(["monitors"]) or [])
    valid_mons = [dict(m) for m in active_monitors(raw_mons)]
    sig = monitor_topology_signature(valid_mons)
    mixed_dpi = is_mixed_dpi_layout(valid_mons)
    if not valid_mons:
        return {
            "ok": True,
            "monitors_count": 0,
            "mixed_dpi": False,
            "topology_signature": sig,
            "rescued": [],
            "skipped": 0,
            "cmds": [],
        }

    raw_clients = list(clients) if clients is not None else (h_json(["clients"]) or [])
    all_clients = [c for c in raw_clients if isinstance(c, Mapping)]
    xw_zero = (
        bool(xwayland_zero_scaling)
        if xwayland_zero_scaling is not None
        else xwayland_zero_scaling_configured(home=home)
    )

    mon_ids = {m.get("id") for m in valid_mons if m.get("id") is not None}
    mon_names = {str(m.get("name") or "") for m in valid_mons if m.get("name")}
    rescued: List[Dict[str, Any]] = []
    cmds: List[str] = []
    skipped = 0

    for c in all_clients:
        if c.get("mapped") is False or c.get("hidden") is True:
            skipped += 1
            continue
        if is_special_workspace(c):
            skipped += 1
            continue
        if not c.get("floating"):
            skipped += 1
            continue
        addr = str(c.get("address") or "").strip()
        if not addr:
            skipped += 1
            continue
        info = classify_window(c, home=home)
        if info["role"] in ("panel", "chrome"):
            skipped += 1
            continue
        at = c.get("at") or [0, 0]
        sz = c.get("size") or [0, 0]
        if len(at) < 2 or len(sz) < 2:
            skipped += 1
            continue
        rect = (int(at[0] or 0), int(at[1] or 0), int(sz[0] or 0), int(sz[1] or 0))
        if rect[2] <= 0 or rect[3] <= 0:
            skipped += 1
            continue

        win_mon = c.get("monitor")
        stale_monitor = (
            win_mon is not None
            and not isinstance(win_mon, bool)
            and (
                (isinstance(win_mon, int) and mon_ids and win_mon not in mon_ids)
                or (isinstance(win_mon, str) and mon_names and win_mon not in mon_names and win_mon not in {str(i) for i in mon_ids})
            )
        )
        dst_mon = find_monitor_for_client(c, valid_mons)
        wa = work_area(monitors=valid_mons, client=c)
        offscreen = is_rect_offscreen(rect, valid_mons)
        oversized = rect[2] > wa[2] or rect[3] > wa[3]
        if not offscreen and not stale_monitor and not oversized:
            continue

        nx, ny, nw, nh = scale_rect_for_dpi_transfer(
            rect,
            None,
            dst_mon,
            wa,
            xwayland_zero_scaling=xw_zero,
            is_xwayland=bool(c.get("xwayland")),
            margin=8,
        )
        if (nx, ny, nw, nh) == rect:
            continue
        cmds.append(f"dispatch resizewindowpixel exact {nw} {nh},address:{addr}")
        cmds.append(f"dispatch movewindowpixel exact {nx} {ny},address:{addr}")
        rescued.append({
            "address": addr,
            "from": rect,
            "to": (nx, ny, nw, nh),
            "target_monitor": str(dst_mon.get("name") or "") if isinstance(dst_mon, Mapping) else "",
            "reason": "offscreen" if offscreen else ("disconnected_monitor" if stale_monitor else "oversized_dpi"),
        })

    if cmds and not dry_run:
        h_batch(cmds)

    return {
        "ok": True,
        "monitors_count": len(valid_mons),
        "mixed_dpi": mixed_dpi,
        "xwayland_zero_scaling": xw_zero,
        "topology_signature": sig,
        "rescued": rescued,
        "skipped": skipped,
        "cmds": cmds,
        "dry_run": bool(dry_run),
    }


def pick_focus_fallback(
    clients: Sequence[Mapping[str, Any]],
    *,
    exclude_addr: str = "",
    workspace_id: Optional[int] = None,
    monitor_id: Optional[int] = None,
    home: Optional[Path | str] = None,
) -> Optional[Dict[str, Any]]:
    """Choose the cleanest next window to focus after closing/minimizing a window.

    Prefers open modal/portal dialogs on the same workspace first, then the most recently
    focused manageable user window on the same workspace (favoring the same monitor).
    Never picks unmapped, hidden, special-workspace, or protected chrome/panel windows.
    """
    ex = _norm_addr(exclude_addr)
    modals: List[Dict[str, Any]] = []
    apps: List[Dict[str, Any]] = []
    for c in clients or ():
        if not isinstance(c, Mapping):
            continue
        if c.get("mapped") is False or c.get("hidden") is True:
            continue
        if is_special_workspace(c):
            continue
        addr = str(c.get("address") or "").strip()
        if not addr or _norm_addr(addr) == ex:
            continue
        ws_id = int((c.get("workspace") or {}).get("id") or 0)
        if workspace_id is not None and ws_id != int(workspace_id):
            continue
        info = classify_window(c, home=home)
        if info["role"] == "modal":
            modals.append(dict(c))
        elif info.get("manageable"):
            apps.append(dict(c))

    def _sort_key(w: Mapping[str, Any]) -> Tuple[int, int, int, str]:
        same_mon = 0 if (monitor_id is not None and w.get("monitor") == monitor_id) else 1
        fhid = int(w.get("focusHistoryID") if w.get("focusHistoryID") is not None else 9999)
        is_float = 0 if w.get("floating") else 1
        return (same_mon, fhid, is_float, _norm_addr(w.get("address")))

    if modals:
        modals.sort(key=_sort_key)
        return modals[0]
    if apps:
        apps.sort(key=_sort_key)
        return apps[0]
    return None


# ── Extension Manifest Registry Reader & Window Classification ──────────────


def _is_desk_chrome_heuristic(
    client: Optional[Mapping[str, Any]] = None,
    *,
    cls_override: str = "",
    title_override: str = "",
) -> bool:
    raw_cls = str(
        cls_override or (client.get("class") if isinstance(client, Mapping) else "") or ""
    ).strip().lower()
    if raw_cls != "desk":
        return False

    title = str(
        title_override
        or (client.get("title") if isinstance(client, Mapping) else "")
        or ""
    ).strip().lower()
    init_title = str(
        (client.get("initialTitle") if isinstance(client, Mapping) else "") or ""
    ).strip().lower()
    hay = f"{title} {init_title}"

    w, h = 0, 0
    if isinstance(client, Mapping):
        sz = client.get("size") or [0, 0]
        try:
            w = int(sz[0] or 0) if len(sz) >= 1 else 0
            h = int(sz[1] or 0) if len(sz) >= 2 else 0
        except (TypeError, ValueError):
            w, h = 0, 0

    is_full_app_size = w > 560 or h > 640

    if any(marker in hay for marker in DESK_USER_APP_MARKERS):
        return False

    if not is_full_app_size:
        for t in (title, init_title):
            if t and ("aitheros online" in t or t.startswith("aitheros — ")):
                return True

    if title in DESK_CHROME_TITLES and (init_title in DESK_CHROME_TITLES or not init_title):
        return True

    return False


def _read_manifest_file(path: Path) -> Optional[Dict[str, Any]]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None
    if not isinstance(raw, dict):
        return None
    entry = dict(raw)
    if not entry.get("id"):
        stem = path.stem
        if stem.endswith(".extension"):
            stem = stem[: -len(".extension")]
        entry["id"] = path.parent.name if path.name == "extension.json" else stem
    entry["source"] = str(path)
    return entry


def load_extension_roles(home: Optional[Path | str] = None) -> Dict[str, Dict[str, Any]]:
    """Load installed + bundled extension manifests keyed by lowercased `app_id` and `alt_classes`.

    User-installed manifests under `~/.local/share/awnix/extensions/*/extension.json`
    take precedence over bundled `extensions/*.extension.json` defaults.
    """
    roles: Dict[str, Dict[str, Any]] = {}
    candidate_paths: List[Path] = []

    bundled_dir = Path(__file__).resolve().parent / "extensions"
    if bundled_dir.is_dir():
        candidate_paths.extend(sorted(bundled_dir.glob("*.extension.json")))
        candidate_paths.extend(sorted(bundled_dir.glob("*/extension.json")))

    user_dir = _home_path(home) / ".local" / "share" / "awnix" / "extensions"
    if user_dir.is_dir():
        candidate_paths.extend(sorted(user_dir.glob("*/extension.json")))

    for path in candidate_paths:
        entry = _read_manifest_file(path)
        if not entry:
            continue
        keys: List[str] = []
        app_id = str(entry.get("app_id") or "").strip().lower()
        if app_id:
            keys.append(app_id)
        alt_classes = entry.get("alt_classes")
        if isinstance(alt_classes, list):
            for ac in alt_classes:
                acl = str(ac or "").strip().lower()
                if acl:
                    keys.append(acl)
        for key in keys:
            roles[key] = entry
    return roles


def _result(role: str, extension_id: Optional[str] = None, **overrides: bool) -> Dict[str, Any]:
    norm_role = role if role in VALID_ROLES else "app"
    flags = dict(ROLE_DEFAULTS[norm_role])
    for k, v in overrides.items():
        if k in flags and isinstance(v, bool):
            flags[k] = v
    return {
        "role": norm_role,
        "manageable": flags["manageable"],
        "stageable": flags["stageable"],
        "minimizable": flags["minimizable"],
        "closable": flags["closable"],
        "extension_id": extension_id,
    }


def classify_window(
    client: Optional[Mapping[str, Any]],
    *,
    home: Optional[Path | str] = None,
    ext_roles: Optional[Mapping[str, Mapping[str, Any]]] = None,
    cls_override: str = "",
    title_override: str = "",
) -> Dict[str, Any]:
    """Classify any Hyprland client window into a canonical WM kernel role & capability set.

    DEFAULT-UNIVERSAL LAW:
    Every unknown or brand-new window is classified as:
      `role="app", manageable=True, stageable=True, minimizable=True, closable=True`
    unless explicitly chrome/panel/modal/pinned-shell or declared otherwise in an extension manifest.
    """
    is_map = isinstance(client, Mapping)
    if not is_map and not cls_override and not title_override:
        return _result("chrome")

    raw_cls = str(cls_override or (client.get("class") if is_map else "") or "").strip()
    cls_low = raw_cls.lower()
    init_cls_low = str((client.get("initialClass") if is_map else "") or "").strip().lower()
    title = str(title_override or (client.get("title") if is_map else "") or "").strip()
    title_low = title.lower()
    init_title = str((client.get("initialTitle") if is_map else "") or "").strip()
    init_title_low = init_title.lower()
    pinned = bool(client.get("pinned")) if is_map else False
    modal = bool(client.get("modal")) if is_map else False
    xwayland = bool(client.get("xwayland")) if is_map else False
    floating = bool(client.get("floating")) if is_map else False

    w, h = 0, 0
    if is_map:
        sz = client.get("size") or [0, 0]
        try:
            w = int(sz[0] or 0) if len(sz) >= 1 else 0
            h = int(sz[1] or 0) if len(sz) >= 2 else 0
        except (TypeError, ValueError):
            w, h = 0, 0

    # 1. Modal / portal dialogs
    if (
        modal
        or cls_low in MODAL_CLASSES
        or any(cls_low.startswith(pref) for pref in MODAL_CLASS_PREFIXES)
    ):
        return _result("modal")

    # 2. Protected OS panels / taskbars / rails / sidepanels
    if (
        cls_low in PANEL_CLASSES
        or any(sub in cls_low for sub in PANEL_CLASS_SUBSTRINGS)
        or (
            cls_low.startswith("chrome-")
            and (
                title_low in TASKBAR_TITLES
                or init_title_low in TASKBAR_TITLES
                or title_low.startswith("aither taskbar")
                or init_title_low.startswith("aither taskbar")
            )
        )
    ):
        return _result("panel")

    # 3. Protected OS chrome overlays (Desk orb/fairy, radial, palette, scrubber, OSD)
    if (
        cls_low in CHROME_CLASSES
        or cls_low.startswith("com.aitherium.awnix.osd")
        or (cls_low == "desk" and _is_desk_chrome_heuristic(client, cls_override=raw_cls, title_override=title))
        or (not cls_low and (not title_low or title_low in DESK_CHROME_TITLES))
    ):
        return _result("chrome")

    # 3b. Detached AitherBrowser assistant/awcopilot panel (`Assistant panel — Aither`):
    # stays floating/draggable without Stage Manager swallowing or tile-retile hijacking it.
    if cls_low == "desk" and (
        title_low == "assistant panel — aither"
        or title_low.startswith("assistant panel —")
        or init_title_low == "assistant panel — aither"
        or init_title_low.startswith("assistant panel —")
        or title_low == "awcopilot — aither"
    ):
        return _result("hud") if pinned else _result("utility")

    # 4. Extension manifest overrides
    roles_map = ext_roles if ext_roles is not None else load_extension_roles(home=home)
    meta = roles_map.get(cls_low) or (roles_map.get(init_cls_low) if init_cls_low else None)
    if isinstance(meta, Mapping):
        ext_id = str(meta.get("id") or "").strip() or None
        raw_role = str(meta.get("role") or "app").strip().lower()
        if raw_role == "service":
            role = "chrome"
        elif raw_role in VALID_ROLES:
            role = raw_role
        else:
            role = "app"
        overrides: Dict[str, bool] = {}
        wm_block = meta.get("wm") if isinstance(meta.get("wm"), Mapping) else {}
        for cap_key in ("manageable", "stageable", "minimizable", "closable"):
            if isinstance(wm_block.get(cap_key), bool):
                overrides[cap_key] = wm_block[cap_key]
            elif isinstance(meta.get(cap_key), bool):
                overrides[cap_key] = meta[cap_key]
        if cls_low in STAGE_EXEMPT_APP_CLASSES and "stageable" not in overrides:
            overrides["stageable"] = False
        res = _result(role, extension_id=ext_id, **overrides)
        if pinned:
            if "manageable" not in overrides:
                res["manageable"] = False
            if "stageable" not in overrides:
                res["stageable"] = False
            if "minimizable" not in overrides:
                res["minimizable"] = False
        return res

    # 5. Pinned shell / picture-in-picture windows stay exempt from tiling/staging/minimize
    if pinned:
        return _result("hud")

    # 6. Transient XWayland menus / tooltips
    if xwayland and ((not title and not init_title) or (floating and 0 < w < 260 and 0 < h < 220)):
        return _result("hud")

    # 7. Real user apps exempt from Stage Manager (e.g. Moonlight / awbeam streaming canvas)
    if cls_low in STAGE_EXEMPT_APP_CLASSES:
        return _result("app", stageable=False)

    # 8. DEFAULT-UNIVERSAL LAW: every unknown / brand-new window is a first-class app
    return _result("app")


def is_manageable_app(
    client: Optional[Mapping[str, Any]],
    *,
    home: Optional[Path | str] = None,
    ext_roles: Optional[Mapping[str, Mapping[str, Any]]] = None,
    cls_override: str = "",
    title_override: str = "",
) -> bool:
    """Return True iff `client` is a manageable user app window under the universal WM rule."""
    info = classify_window(
        client,
        home=home,
        ext_roles=ext_roles,
        cls_override=cls_override,
        title_override=title_override,
    )
    return bool(info.get("manageable"))


# ── Minimized Home & Layout Mode Persistence ────────────────────────────────


def load_layout_mode(home: Optional[Path | str] = None) -> str:
    p = _home_path(home) / ".config" / "awnix" / "layout-mode.json"
    try:
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(raw, dict):
                m = str(raw.get("mode") or "cascade").strip().lower()
                if m == "stage":
                    return "cascade"
                if m in ("tile", "cascade", "zen", "activity"):
                    return m
    except Exception:
        pass
    return "cascade"


def minimized_homes_path(home: Optional[Path | str] = None) -> Path:
    return _home_path(home) / ".local" / "state" / "awnix" / "minimized-homes.json"


def _minimized_homes_path(home: Optional[Path | str] = None) -> Path:
    return minimized_homes_path(home)


def minimized_ws_conf_path(home: Optional[Path | str] = None) -> Path:
    return _home_path(home) / ".config" / "hypr" / "conf.d" / "79-awnix-minimized-workspaces.conf"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}.{time.monotonic_ns()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _atomic_write_json(path: Path, data: Any) -> None:
    _atomic_write_text(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


def _with_homes_lock(path: Path, fn: Callable[[], Any]) -> Any:
    """Serialize read-modify-write mutations of `minimized-homes.json` across daemons."""
    lock_p = path.with_name(f".{path.name}.lock")
    try:
        lock_p.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_p, "a+", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                return fn()
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        return fn()


def notify_waybar_strip() -> None:
    """Trigger immediate (<20ms) Waybar refresh on custom/minimized & custom/win-* via RTMIN+15."""
    if shutil.which("pkill"):
        try:
            subprocess.Popen(
                ["pkill", "-RTMIN+15", "-x", "waybar"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def _parse_minimized_homes_dict(raw: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(raw, Mapping):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for k, v in raw.items():
        nk = _norm_addr(k)
        if not nk or not isinstance(v, Mapping):
            continue
        try:
            hws = int(v.get("home_ws") or 0)
        except (TypeError, ValueError):
            hws = 0
        if hws > 0:
            out[nk] = {
                "home_ws": hws,
                "class": str(v.get("class") or ""),
                "title": str(v.get("title") or ""),
                "ts": float(v.get("ts") or 0.0),
            }
    return out


def load_minimized_homes(
    home: Optional[Path | str] = None,
    *,
    path: Optional[Path | str] = None,
) -> Dict[str, Dict[str, Any]]:
    p = Path(path) if path is not None else minimized_homes_path(home)
    try:
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
            return _parse_minimized_homes_dict(raw)
    except Exception:
        pass
    return {}


def save_minimized_homes(
    homes: Mapping[str, Mapping[str, Any]],
    *,
    home: Optional[Path | str] = None,
    path: Optional[Path | str] = None,
) -> bool:
    p = Path(path) if path is not None else minimized_homes_path(home)
    try:
        _atomic_write_json(p, _parse_minimized_homes_dict(homes))
        return True
    except Exception:
        return False


def sync_persistent_minimized_workspaces(
    homes: Mapping[str, Mapping[str, Any]],
    *,
    conf_path: Optional[Path | str] = None,
    home: Optional[Path | str] = None,
    apply_hypr: bool = True,
    _which_fn: Optional[Callable[[str], Optional[str]]] = None,
    _run_fn: Optional[Callable[..., Any]] = None,
) -> Set[int]:
    """Keep every desktop (>1) owning >=1 minimized/staged window persistent in Hyprland, and release once empty."""
    cp = Path(conf_path) if conf_path is not None else minimized_ws_conf_path(home)
    want_ws: Set[int] = set()
    for info in (homes or {}).values():
        if not isinstance(info, Mapping):
            continue
        try:
            wid = int(info.get("home_ws") or 0)
        except (TypeError, ValueError):
            wid = 0
        if wid > 1:
            want_ws.add(wid)

    prev_ws: Set[int] = set()
    try:
        if cp.is_file():
            for m in re.finditer(
                r"^\s*workspace\s*=\s*(\d+)\s*,\s*persistent\s*:\s*true",
                cp.read_text(encoding="utf-8", errors="ignore"),
                re.M,
            ):
                wid = int(m.group(1))
                if wid > 1:
                    prev_ws.add(wid)
    except Exception:
        pass

    lines = [
        "# Managed dynamically by awnix_wm — keeps desktops persistent while they own minimized apps.",
    ]
    for wid in sorted(want_ws):
        lines.append(f"workspace = {wid}, persistent:true")
    content = "\n".join(lines) + "\n"
    try:
        if not cp.is_file() or cp.read_text(encoding="utf-8", errors="ignore") != content:
            _atomic_write_text(cp, content)
    except Exception:
        pass

    which_fn = _which_fn or shutil.which
    run_fn = _run_fn or subprocess.run
    if apply_hypr and which_fn("hyprctl"):
        added = want_ws - prev_ws
        removed = prev_ws - want_ws
        for wid in sorted(added):
            run_fn(
                ["hyprctl", "keyword", "workspace", f"{wid}, persistent:true"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        if removed:
            # Hyprland 0.45.x only drops removed workspace rules on reload; only reload when unpinning.
            run_fn(
                ["hyprctl", "reload"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
    return want_ws


def _find_helper_bin(name: str, home: Optional[Path | str] = None) -> Optional[str]:
    if home is not None:
        cand = Path(home) / ".local" / "bin" / name
        return str(cand) if cand.is_file() else None
    local_bin = Path.home() / ".local" / "bin" / name
    if local_bin.is_file():
        return str(local_bin)
    sib = Path(__file__).resolve().parent / name
    if sib.is_file():
        return str(sib)
    return shutil.which(name)


def record_minimized_home(
    addr: str,
    home_ws: int,
    cls: str = "",
    title: str = "",
    *,
    home: Optional[Path | str] = None,
    homes_path: Optional[Path | str] = None,
    conf_path: Optional[Path | str] = None,
    apply_hypr: Optional[bool] = None,
    _which_fn: Optional[Callable[[str], Optional[str]]] = None,
    _run_fn: Optional[Callable[..., Any]] = None,
) -> bool:
    na = _norm_addr(addr)
    try:
        ws_id = int(home_ws or 0)
    except (TypeError, ValueError):
        ws_id = 0
    if not na or ws_id <= 0:
        return False
    hp = Path(homes_path) if homes_path is not None else minimized_homes_path(home)
    do_hypr = (home is None and homes_path is None and conf_path is None) if apply_hypr is None else bool(apply_hypr)

    def _mutate() -> bool:
        homes = load_minimized_homes(path=hp)
        homes[na] = {
            "home_ws": ws_id,
            "class": str(cls or ""),
            "title": str(title or ""),
            "ts": time.time(),
        }
        if not save_minimized_homes(homes, path=hp):
            return False
        if do_hypr or conf_path is not None:
            sync_persistent_minimized_workspaces(
                homes,
                conf_path=conf_path,
                home=home,
                apply_hypr=do_hypr,
                _which_fn=_which_fn,
                _run_fn=_run_fn,
            )
        if do_hypr:
            notify_waybar_strip()
        return True

    return bool(_with_homes_lock(hp, _mutate))


def release_minimized_homes(
    addrs: Sequence[str] = (),
    *,
    live_clients: Optional[List[Dict[str, Any]]] = None,
    home: Optional[Path | str] = None,
    homes_path: Optional[Path | str] = None,
    conf_path: Optional[Path | str] = None,
    apply_hypr: Optional[bool] = None,
    grace_s: float = 3.5,
    _which_fn: Optional[Callable[[str], Optional[str]]] = None,
    _run_fn: Optional[Callable[..., Any]] = None,
) -> Dict[str, Dict[str, Any]]:
    """Atomically remove restored/closed addresses (and stale non-docked/non-staged entries) under file lock."""
    hp = Path(homes_path) if homes_path is not None else minimized_homes_path(home)
    do_hypr = (home is None and homes_path is None and conf_path is None) if apply_hypr is None else bool(apply_hypr)

    def _mutate() -> Dict[str, Dict[str, Any]]:
        homes = load_minimized_homes(path=hp)
        changed = False
        for a in addrs:
            na = _norm_addr(a)
            if na and na in homes:
                del homes[na]
                changed = True
        if live_clients is not None:
            now = time.time()
            tracked_addrs: Set[str] = set()
            for c in live_clients:
                if not isinstance(c, Mapping):
                    continue
                if is_docked_minimized_workspace(c):
                    if classify_window(c, home=home).get("manageable", True):
                        tracked_addrs.add(_norm_addr(c.get("address")))
                elif parse_stage_ws_id(c) > 0:
                    tracked_addrs.add(_norm_addr(c.get("address")))
            for k in list(homes.keys()):
                if k not in tracked_addrs:
                    rec_ts = float((homes.get(k) or {}).get("ts") or 0.0)
                    if rec_ts > 0.0 and (now - rec_ts) < grace_s:
                        continue
                    del homes[k]
                    changed = True
        if changed:
            save_minimized_homes(homes, path=hp)
        if do_hypr or conf_path is not None:
            cp = Path(conf_path) if conf_path is not None else minimized_ws_conf_path(home)
            if changed or cp.is_file():
                sync_persistent_minimized_workspaces(
                    homes,
                    conf_path=conf_path,
                    home=home,
                    apply_hypr=do_hypr,
                    _which_fn=_which_fn,
                    _run_fn=_run_fn,
                )
        if changed and do_hypr:
            notify_waybar_strip()
        return homes

    return _with_homes_lock(hp, _mutate)


def release_minimized_home(
    addr: str,
    *,
    home: Optional[Path | str] = None,
    homes_path: Optional[Path | str] = None,
    conf_path: Optional[Path | str] = None,
    apply_hypr: Optional[bool] = None,
) -> bool:
    na = _norm_addr(addr)
    if not na:
        return False
    hp = Path(homes_path) if homes_path is not None else minimized_homes_path(home)
    existed = na in load_minimized_homes(path=hp)
    release_minimized_homes(
        [na],
        home=home,
        homes_path=hp,
        conf_path=conf_path,
        apply_hypr=apply_hypr,
    )
    return existed


def minimized_windows_by_workspace(
    clients: Sequence[Mapping[str, Any]],
    homes: Optional[Mapping[str, Mapping[str, Any]]] = None,
    *,
    home: Optional[Path | str] = None,
) -> Dict[int, List[Dict[str, Any]]]:
    """Group ALL manageable minimized apps (`special:hotbar` & `special:minimized`) by `home_ws` (`0` = orphaned)."""
    home_map = load_minimized_homes(home=home) if homes is None else _parse_minimized_homes_dict(homes)
    by_ws: Dict[int, List[Dict[str, Any]]] = {}
    for c in clients or ():
        if not isinstance(c, Mapping):
            continue
        if c.get("mapped") is False:
            continue
        if not is_docked_minimized_workspace(c):
            continue
        info = classify_window(c, home=home)
        if not info.get("manageable"):
            continue
        addr = str(c.get("address") or "").strip()
        if not addr:
            continue
        na = _norm_addr(addr)
        hws = int((home_map.get(na) or {}).get("home_ws") or 0)
        rec = dict(c)
        rec["home_ws"] = hws
        rec["orphaned"] = hws <= 0
        rec["minimized"] = True
        by_ws.setdefault(hws, []).append(rec)
    for wid in by_ws:
        by_ws[wid].sort(key=lambda w: _norm_addr(w.get("address")))
    return by_ws


def minimized_windows_for_workspace(
    clients: Sequence[Mapping[str, Any]],
    ws_id: int,
    homes: Optional[Mapping[str, Mapping[str, Any]]] = None,
    *,
    include_orphans: bool = True,
    home: Optional[Path | str] = None,
) -> List[Dict[str, Any]]:
    """Return all manageable minimized windows belonging to `ws_id` (plus unhomed orphans if `include_orphans=True`).

    ZERO BLACK-HOLE GUARANTEE:
    Any real manageable app parked in `special:hotbar` / `special:minimized` without a recorded
    `home_ws` entry is NEVER silently dropped — it surfaces with `orphaned=True` so the user
    can always see and restore it with a single click.
    """
    by_ws = minimized_windows_by_workspace(clients, homes=homes, home=home)
    target_ws = int(ws_id or 0)
    if target_ws <= 0:
        out: List[Dict[str, Any]] = []
        for wid in sorted(k for k in by_ws.keys() if k > 0):
            out.extend(by_ws[wid])
        if include_orphans and 0 in by_ws:
            out.extend(by_ws[0])
        return out
    out = list(by_ws.get(target_ws, ()))
    if include_orphans and 0 in by_ws:
        out.extend(by_ws[0])
    return out


# ── Core Window Operations (Hyprland 0.45+ Safe) ────────────────────────────


def minimize_window(
    addr: str,
    *,
    orig_rect: Optional[Tuple[int, int, int, int]] = None,
    record_home: bool = True,
    home_ws: Optional[int] = None,
    use_hotbar_ipc: bool = True,
    target_special: str = "special:hotbar",
    home: Optional[Path | str] = None,
    _hypr_json_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_batch_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_dispatch_fn: Optional[Callable[[str, str], Any]] = None,
    _run_fn: Optional[Callable[..., Any]] = None,
    _touch_layout_fn: Optional[Callable[[], Any]] = None,
    _record_home_fn: Optional[Callable[[str, int, str, str], Any]] = None,
    _hotbar_bin: Optional[str] = None,
    _env_fn: Optional[Callable[[], Dict[str, str]]] = None,
) -> Dict[str, Any]:
    """Park a window into `special:hotbar` (or `target_special`) safely on Hyprland 0.45+.

    CRITICAL HYPRLAND 0.45+ INVARIANT:
    NEVER dispatches `settiled` on a window parked in `special:*` — doing so causes
    Hyprland 0.45+ to immediately eject the window back onto the active desktop.
    """
    clean_addr = str(addr or "").strip()
    if not clean_addr:
        return {"ok": False, "address": "", "parked": False, "error": "empty_address"}

    special = str(target_special or "special:hotbar").strip()
    if not special.startswith("special:"):
        special = f"special:{special}"

    h_json = _hypr_json_fn or hypr_json
    h_batch = _hypr_batch_fn or hypr_batch
    h_dispatch = _hypr_dispatch_fn or hypr_dispatch
    run_fn = _run_fn or subprocess.run
    env_fn = _env_fn or hypr_env
    rec_fn = _record_home_fn or (lambda a, w, c, t: record_minimized_home(a, w, c, t, home=home))

    pre_ws_id = int(home_ws or 0)
    pre_cls = ""
    pre_title = ""
    if record_home and pre_ws_id <= 0 and use_hotbar_ipc and _hypr_json_fn is None:
        try:
            pre_clients = h_json(["clients"]) or []
            if isinstance(pre_clients, list):
                pre_win = next(
                    (
                        c for c in pre_clients
                        if isinstance(c, dict) and str(c.get("address") or "").strip() == clean_addr
                    ),
                    None,
                )
                if pre_win is not None:
                    pre_ws_id = int((pre_win.get("workspace") or {}).get("id") or 0)
                    pre_cls = str(pre_win.get("class") or "")
                    pre_title = str(pre_win.get("title") or "")
        except Exception:
            pass

    hotbar_ok = False
    method = "direct"

    if use_hotbar_ipc:
        hb_bin = _hotbar_bin or _find_helper_bin("awnix-mmo-hotbar", home=home) or "awnix-mmo-hotbar"
        try:
            proc = run_fn(
                [hb_bin, "send-active", clean_addr],
                env=env_fn(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=2.0,
            )
            hotbar_ok = bool(proc is not None and getattr(proc, "returncode", 1) == 0)
            if hotbar_ok:
                method = "hotbar"
        except Exception:
            try:
                h_dispatch("exec", f"{hb_bin} send-active {clean_addr}")
            except Exception:
                pass

    # Fail-safe verification: confirm `clean_addr` actually landed in `special:*`
    cur_win: Optional[Dict[str, Any]] = None
    try:
        clients_after = h_json(["clients"]) or []
        if isinstance(clients_after, list):
            cur_win = next(
                (
                    c for c in clients_after
                    if isinstance(c, dict) and str(c.get("address") or "").strip() == clean_addr
                ),
                None,
            )
    except Exception:
        cur_win = None

    failsafe_used = False
    home_recorded = False
    if cur_win is not None:
        # Respect non-minimizable chrome/panel/modal windows when full metadata is present
        has_meta = bool(cur_win.get("class") or cur_win.get("title") or cur_win.get("pinned") or cur_win.get("modal"))
        if has_meta:
            info = classify_window(cur_win, home=home)
            if not info["minimizable"]:
                return {
                    "ok": False,
                    "address": clean_addr,
                    "parked": False,
                    "error": f"not_minimizable:{info['role']}",
                    "role": info["role"],
                    "extension_id": info["extension_id"],
                }

        cur_ws_name = str((cur_win.get("workspace") or {}).get("name") or "")
        if not cur_ws_name.startswith("special:"):
            home_ws_id = int((cur_win.get("workspace") or {}).get("id") or 0) or pre_ws_id
            if record_home and home_ws_id > 0:
                try:
                    rec_fn(
                        clean_addr,
                        home_ws_id,
                        str(cur_win.get("class") or pre_cls or ""),
                        str(cur_win.get("title") or pre_title or ""),
                    )
                    home_recorded = True
                except Exception:
                    pass
            h_batch([f"dispatch movetoworkspacesilent {special},address:{clean_addr}"])
            failsafe_used = True
            method = "failsafe_direct" if use_hotbar_ipc else "direct"
        elif record_home and pre_ws_id > 0:
            # Guarantee canonical home_ws is recorded even if hotbar IPC skipped or raced recording.
            try:
                if _norm_addr(clean_addr) not in load_minimized_homes(home=home):
                    rec_fn(
                        clean_addr,
                        pre_ws_id,
                        str(cur_win.get("class") or pre_cls or ""),
                        str(cur_win.get("title") or pre_title or ""),
                    )
                    home_recorded = True
            except Exception:
                pass
    elif not use_hotbar_ipc or not hotbar_ok:
        if record_home and pre_ws_id > 0:
            try:
                rec_fn(clean_addr, pre_ws_id, pre_cls, pre_title)
                home_recorded = True
            except Exception:
                pass
        h_batch([f"dispatch movetoworkspacesilent {special},address:{clean_addr}"])
        failsafe_used = True
        method = "failsafe_direct" if use_hotbar_ipc else "direct"

    # Restore full alpha + original geometry while parked in `special:*`.
    # NEVER dispatch `settiled` here!
    restore_cmds: List[str] = [f"dispatch setprop address:{clean_addr} alpha 1.00 lock"]
    if orig_rect is not None and len(orig_rect) >= 4:
        ox, oy, ow, oh = (int(orig_rect[0]), int(orig_rect[1]), int(orig_rect[2]), int(orig_rect[3]))
        if ow > 0 and oh > 0:
            restore_cmds.append(f"dispatch resizewindowpixel exact {ow} {oh},address:{clean_addr}")
            restore_cmds.append(f"dispatch movewindowpixel exact {ox} {oy},address:{clean_addr}")

    if _touch_layout_fn is not None:
        try:
            _touch_layout_fn()
        except Exception:
            pass
    h_batch(restore_cmds)
    if home is None and _hypr_batch_fn is None:
        notify_waybar_strip()

    return {
        "ok": True,
        "address": clean_addr,
        "parked": True,
        "target_special": special,
        "method": method,
        "failsafe_used": failsafe_used,
        "home_recorded": home_recorded,
        "restore_cmds": restore_cmds,
    }


def restore_window(
    addr: str,
    *,
    target_ws: Optional[int] = None,
    retile_if_tile_mode: bool = True,
    focus: bool = True,
    switch_ws: bool = True,
    ensure_onscreen: bool = True,
    home: Optional[Path | str] = None,
    clients: Optional[List[Dict[str, Any]]] = None,
    monitors: Optional[List[Dict[str, Any]]] = None,
    active_ws: Optional[int] = None,
    sleep_s: float = 0.025,
    extra_phase2_cmds: Optional[Sequence[str]] = None,
    _hypr_json_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_batch_fn: Optional[Callable[[List[str]], Any]] = None,
    _sleep_fn: Optional[Callable[[float], Any]] = None,
    _load_homes_fn: Optional[Callable[[], Dict[str, Dict[str, Any]]]] = None,
    _release_home_fn: Optional[Callable[[str], Any]] = None,
    _layout_mode_fn: Optional[Callable[[], str]] = None,
) -> Dict[str, Any]:
    """Two-phase restore out of `special:hotbar` / `special:minimized` onto a real workspace.

    Phase 1: `movetoworkspacesilent <dest_ws>` (+ `workspace <dest_ws>` if needed), then sleep 25ms.
    Phase 2: `settiled` ONLY when in tile mode and non-portal/modal, off-screen floating clamp if
             the previous monitor disappeared, `alpha 1.00 lock`, and `alterzorder top` + `focuswindow`
             when `focus=True`.
    """
    clean_addr = str(addr or "").strip()
    if not clean_addr:
        return {"ok": False, "address": "", "error": "empty_address"}

    h_json = _hypr_json_fn or hypr_json
    h_batch = _hypr_batch_fn or hypr_batch
    sleep_fn = _sleep_fn or time.sleep
    homes_fn = _load_homes_fn or (lambda: load_minimized_homes(home=home))
    release_fn = _release_home_fn or (lambda a: release_minimized_home(a, home=home))
    mode_fn = _layout_mode_fn or (lambda: load_layout_mode(home=home))

    if clients is None:
        raw_clients = h_json(["clients"]) or []
        all_clients = [c for c in raw_clients if isinstance(c, dict)] if isinstance(raw_clients, list) else []
    else:
        all_clients = [c for c in clients if isinstance(c, dict)]

    cur_win = next(
        (c for c in all_clients if str(c.get("address") or "").strip() == clean_addr),
        None,
    )

    if active_ws is None:
        aw = h_json(["activeworkspace"]) or {}
        cur_active_ws = int(aw.get("id") or 1) if isinstance(aw, Mapping) else 1
    else:
        cur_active_ws = int(active_ws or 1)
    if cur_active_ws <= 0:
        cur_active_ws = 1

    if target_ws is not None and int(target_ws) > 0:
        dest_ws = int(target_ws)
    else:
        stage_ws = parse_stage_ws_id(cur_win) if cur_win is not None else 0
        if stage_ws > 0:
            dest_ws = stage_ws
        else:
            homes = homes_fn() or {}
            hws = int((homes.get(_norm_addr(clean_addr)) or {}).get("home_ws") or 0)
            dest_ws = hws if hws > 0 else cur_active_ws

    # Phase 1: move window off special workspace onto real destination workspace first
    phase1: List[str] = [f"dispatch movetoworkspacesilent {dest_ws},address:{clean_addr}"]
    switched_ws = False
    if switch_ws and dest_ws != cur_active_ws:
        phase1.append(f"dispatch workspace {dest_ws}")
        switched_ws = True
    h_batch(phase1)
    if sleep_s > 0:
        sleep_fn(sleep_s)

    try:
        release_fn(clean_addr)
    except Exception:
        pass

    # Phase 2: retile ONLY in tile mode for non-portal/modal windows, clamp off-screen floats, restore alpha, raise & focus
    mode = str(mode_fn() or "cascade").strip().lower()
    is_tile = mode == "tile"
    info = classify_window(cur_win, home=home) if cur_win is not None else _result("app")
    is_modal = info["role"] == "modal"
    should_retile = bool(
        retile_if_tile_mode
        and is_tile
        and not is_modal
        and (cur_win is None or cur_win.get("floating", True))
    )

    phase2: List[str] = []
    clamped_rect: Optional[Tuple[int, int, int, int]] = None
    if should_retile:
        phase2.append(f"dispatch settiled address:{clean_addr}")
        # Hyprland 0.45+ `settiled` pulls an inactive-WS floating window onto the currently active WS;
        # when restoring silently onto an inactive workspace (`switch_ws=False`), immediately re-anchor
        # the now-tiled window onto `dest_ws` in the same batch!
        if not switched_ws and dest_ws != cur_active_ws:
            phase2.append(f"dispatch movetoworkspacesilent {dest_ws},address:{clean_addr}")
    elif ensure_onscreen and cur_win is not None and cur_win.get("at") and cur_win.get("size"):
        at = cur_win.get("at") or [0, 0]
        sz = cur_win.get("size") or [0, 0]
        if len(at) >= 2 and len(sz) >= 2:
            rect = (int(at[0] or 0), int(at[1] or 0), int(sz[0] or 0), int(sz[1] or 0))
            if rect[2] > 0 and rect[3] > 0:
                mons = monitors if monitors is not None else (h_json(["monitors"]) or [])
                valid_mons = [m for m in (mons or []) if isinstance(m, Mapping)]
                if valid_mons and is_rect_offscreen(rect, valid_mons):
                    wa = work_area(monitors=valid_mons, client=cur_win)
                    nx, ny, nw, nh = clamp_window_rect(rect, wa, margin=8)
                    clamped_rect = (nx, ny, nw, nh)
                    phase2.append(f"dispatch resizewindowpixel exact {nw} {nh},address:{clean_addr}")
                    phase2.append(f"dispatch movewindowpixel exact {nx} {ny},address:{clean_addr}")
    if extra_phase2_cmds:
        phase2.extend(str(c).strip() for c in extra_phase2_cmds if str(c or "").strip())
    phase2.append(f"dispatch setprop address:{clean_addr} alpha 1.00 lock")
    if focus:
        phase2.append(f"dispatch alterzorder top,address:{clean_addr}")
        phase2.append(f"dispatch focuswindow address:{clean_addr}")
    h_batch(phase2)
    if home is None and _hypr_batch_fn is None:
        notify_waybar_strip()

    res: Dict[str, Any] = {
        "ok": True,
        "address": clean_addr,
        "target_ws": dest_ws,
        "retiled": should_retile,
        "focused": bool(focus),
        "phase1": phase1,
        "phase2": phase2,
    }
    if clamped_rect is not None:
        res["clamped_rect"] = clamped_rect
    return res


def close_window(
    addr: str,
    *,
    force_allow_chrome: bool = False,
    restore_focus: bool = False,
    home: Optional[Path | str] = None,
    client: Optional[Mapping[str, Any]] = None,
    clients: Optional[List[Dict[str, Any]]] = None,
    _hypr_json_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_batch_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_dispatch_fn: Optional[Callable[[str, str], Any]] = None,
    _release_home_fn: Optional[Callable[[str], Any]] = None,
) -> Dict[str, Any]:
    """Close a window cleanly while refusing to close protected OS chrome or panels.

    When `restore_focus=True`, cleanly raises and focuses the next manageable window
    (or active modal) on the same workspace so focus is never stranded on empty wallpaper.
    """
    clean_addr = str(addr or "").strip()
    if not clean_addr:
        return {"ok": False, "address": "", "closed": False, "error": "empty_address"}

    h_json = _hypr_json_fn or hypr_json
    h_batch = _hypr_batch_fn or hypr_batch
    release_fn = _release_home_fn or (lambda a: release_minimized_home(a, home=home))

    all_clients: List[Dict[str, Any]] = []
    if clients is not None:
        all_clients = [c for c in clients if isinstance(c, dict)]

    cur_win: Optional[Mapping[str, Any]] = client
    if cur_win is None or (restore_focus and not all_clients):
        try:
            raw_clients = all_clients if all_clients else (h_json(["clients"]) or [])
            if isinstance(raw_clients, list):
                all_clients = [c for c in raw_clients if isinstance(c, dict)]
                if cur_win is None:
                    cur_win = next(
                        (
                            c for c in all_clients
                            if str(c.get("address") or "").strip() == clean_addr
                        ),
                        None,
                    )
        except Exception:
            if cur_win is None:
                cur_win = None

    info = classify_window(cur_win, home=home) if cur_win is not None else _result("app")
    if not force_allow_chrome and cur_win is not None:
        if info["role"] in ("chrome", "panel") or not info["closable"]:
            return {
                "ok": False,
                "address": clean_addr,
                "closed": False,
                "reason": f"protected_{info['role']}",
                "role": info["role"],
                "extension_id": info["extension_id"],
            }

    if _hypr_dispatch_fn is not None:
        _hypr_dispatch_fn("closewindow", f"address:{clean_addr}")
    else:
        h_batch([f"dispatch closewindow address:{clean_addr}"])

    if cur_win is not None and is_special_workspace(cur_win):
        try:
            release_fn(clean_addr)
        except Exception:
            pass

    next_focus_addr: Optional[str] = None
    if restore_focus and all_clients:
        ws_id = int((cur_win.get("workspace") or {}).get("id") or 0) if isinstance(cur_win, Mapping) else 0
        mon_id = cur_win.get("monitor") if isinstance(cur_win, Mapping) and isinstance(cur_win.get("monitor"), int) else None
        nxt = pick_focus_fallback(
            all_clients,
            exclude_addr=clean_addr,
            workspace_id=(ws_id if ws_id > 0 else None),
            monitor_id=mon_id,
            home=home,
        )
        if nxt and nxt.get("address"):
            next_focus_addr = str(nxt["address"])
            focus_cmds = [
                f"dispatch alterzorder top,address:{next_focus_addr}",
                f"dispatch focuswindow address:{next_focus_addr}",
            ]
            if _hypr_dispatch_fn is not None:
                _hypr_dispatch_fn("alterzorder", f"top,address:{next_focus_addr}")
                _hypr_dispatch_fn("focuswindow", f"address:{next_focus_addr}")
            else:
                h_batch(focus_cmds)

    res: Dict[str, Any] = {
        "ok": True,
        "address": clean_addr,
        "closed": True,
        "role": info["role"],
        "extension_id": info["extension_id"],
    }
    if next_focus_addr:
        res["focus_restored_to"] = next_focus_addr
    return res


def focus_or_raise(
    addr: str,
    *,
    move_to_active_ws: bool = False,
    switch_to_window_ws: bool = False,
    retile_if_tile_mode: bool = True,
    ensure_onscreen: bool = True,
    home: Optional[Path | str] = None,
    clients: Optional[List[Dict[str, Any]]] = None,
    monitors: Optional[List[Dict[str, Any]]] = None,
    active_ws: Optional[int] = None,
    _hypr_json_fn: Optional[Callable[[List[str]], Any]] = None,
    _hypr_batch_fn: Optional[Callable[[List[str]], Any]] = None,
    _sleep_fn: Optional[Callable[[float], Any]] = None,
    _load_homes_fn: Optional[Callable[[], Dict[str, Dict[str, Any]]]] = None,
    _release_home_fn: Optional[Callable[[str], Any]] = None,
    _layout_mode_fn: Optional[Callable[[], str]] = None,
) -> Dict[str, Any]:
    """Focus/raise any window, automatically performing 2-phase restore if parked in `special:*`."""
    clean_addr = str(addr or "").strip()
    if not clean_addr:
        return {"ok": False, "address": "", "error": "empty_address"}

    h_json = _hypr_json_fn or hypr_json
    h_batch = _hypr_batch_fn or hypr_batch

    if clients is None:
        raw_clients = h_json(["clients"]) or []
        all_clients = [c for c in raw_clients if isinstance(c, dict)] if isinstance(raw_clients, list) else []
    else:
        all_clients = [c for c in clients if isinstance(c, dict)]

    cur_win = next(
        (c for c in all_clients if str(c.get("address") or "").strip() == clean_addr),
        None,
    )
    if cur_win is None:
        cmds = [
            f"dispatch focuswindow address:{clean_addr}",
            f"dispatch alterzorder top,address:{clean_addr}",
        ]
        h_batch(cmds)
        return {"ok": True, "address": clean_addr, "restored_from_special": False, "cmds": cmds}

    if active_ws is None:
        aw = h_json(["activeworkspace"]) or {}
        cur_active_ws = int(aw.get("id") or 1) if isinstance(aw, Mapping) else 1
    else:
        cur_active_ws = int(active_ws or 1)
    if cur_active_ws <= 0:
        cur_active_ws = 1

    if is_special_workspace(cur_win):
        res = restore_window(
            clean_addr,
            target_ws=(cur_active_ws if move_to_active_ws else None),
            retile_if_tile_mode=retile_if_tile_mode,
            focus=True,
            ensure_onscreen=ensure_onscreen,
            home=home,
            clients=all_clients,
            monitors=monitors,
            active_ws=cur_active_ws,
            _hypr_json_fn=h_json,
            _hypr_batch_fn=h_batch,
            _sleep_fn=_sleep_fn,
            _load_homes_fn=_load_homes_fn,
            _release_home_fn=_release_home_fn,
            _layout_mode_fn=_layout_mode_fn,
        )
        res["restored_from_special"] = True
        return res

    ws_id = int((cur_win.get("workspace") or {}).get("id") or cur_active_ws)
    target_ws = cur_active_ws
    cmds: List[str] = []
    clamped_rect: Optional[Tuple[int, int, int, int]] = None
    if move_to_active_ws and ws_id != cur_active_ws:
        cmds.append(f"dispatch movetoworkspacesilent {cur_active_ws},address:{clean_addr}")
        target_ws = cur_active_ws
    elif switch_to_window_ws and ws_id > 0 and ws_id != cur_active_ws:
        cmds.append(f"dispatch workspace {ws_id}")
        target_ws = ws_id
    elif ws_id > 0:
        target_ws = ws_id

    if ensure_onscreen and cur_win.get("floating") and cur_win.get("at") and cur_win.get("size"):
        at = cur_win.get("at") or [0, 0]
        sz = cur_win.get("size") or [0, 0]
        if len(at) >= 2 and len(sz) >= 2:
            rect = (int(at[0] or 0), int(at[1] or 0), int(sz[0] or 0), int(sz[1] or 0))
            if rect[2] > 0 and rect[3] > 0:
                mons = monitors if monitors is not None else (h_json(["monitors"]) or [])
                valid_mons = [m for m in (mons or []) if isinstance(m, Mapping)]
                if valid_mons and is_rect_offscreen(rect, valid_mons):
                    wa = work_area(monitors=valid_mons, client=cur_win)
                    nx, ny, nw, nh = clamp_window_rect(rect, wa, margin=8)
                    clamped_rect = (nx, ny, nw, nh)
                    cmds.append(f"dispatch resizewindowpixel exact {nw} {nh},address:{clean_addr}")
                    cmds.append(f"dispatch movewindowpixel exact {nx} {ny},address:{clean_addr}")

    cmds.append(f"dispatch alterzorder top,address:{clean_addr}")
    cmds.append(f"dispatch focuswindow address:{clean_addr}")

    # Keep any open modal/portal dialogs on the destination workspace raised above normal apps
    info = classify_window(cur_win, home=home)
    if info["role"] != "modal":
        for other in all_clients:
            oaddr = str(other.get("address") or "").strip()
            if not oaddr or oaddr == clean_addr:
                continue
            if int((other.get("workspace") or {}).get("id") or 0) != target_ws:
                continue
            if classify_window(other, home=home)["role"] == "modal":
                cmds.append(f"dispatch alterzorder top,address:{oaddr}")

    h_batch(cmds)
    out: Dict[str, Any] = {
        "ok": True,
        "address": clean_addr,
        "target_ws": target_ws,
        "restored_from_special": False,
        "cmds": cmds,
    }
    if clamped_rect is not None:
        out["clamped_rect"] = clamped_rect
    return out
