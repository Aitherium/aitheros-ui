"""Shared Obsidian DarkGlass window controls, snap layout picker, modal dialogs, and Hyprland window actions for AitherOS web apps.

Stdlib-only. Delegates ALL Hyprland queries and dispatches strictly to ``awnix_wm``
(zero raw ``hyprctl`` subprocess calls) so ``test_wm_kernel_guard.py`` stays green.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple


WIN_CONTROLS_PATHS: Tuple[str, ...] = (
    "/api/win/close",
    "/api/win/minimize",
    "/api/win/fullscreen",
    "/api/win/drag_start",
    "/api/win/drag_move",
)

WIN_SNAP_PATHS: Tuple[str, ...] = (
    "/api/win/snap",
)

WIN_SNAP_LAYOUTS: Tuple[str, ...] = (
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
)


def _load_awnix_wm() -> Any:
    """Import ``awnix_wm`` from sibling directory or ``~/.local/bin`` without raising."""
    here = Path(__file__).resolve().parent
    here_s = str(here)
    if here.is_dir():
        while here_s in sys.path:
            sys.path.remove(here_s)
        sys.path.insert(0, here_s)
    local_bin = Path.home() / ".local" / "bin"
    local_s = str(local_bin)
    if local_bin.is_dir() and local_s not in sys.path:
        sys.path.append(local_s)
    try:
        import awnix_wm as _wm  # type: ignore

        return _wm
    except Exception:
        return None


_awnix_wm: Any = _load_awnix_wm()
_WIN_DRAG_LOCK = threading.Lock()
_WIN_DRAG: Dict[str, Any] = {"addr": "", "ox": 0, "oy": 0, "cx": 0, "cy": 0, "w": 0, "h": 0}


def _norm_hints(hints: Sequence[str] | Iterable[str] | str | None) -> Tuple[str, ...]:
    if not hints:
        return ()
    if isinstance(hints, str):
        val = hints.strip().lower()
        return (val,) if val else ()
    out = []
    for item in hints:
        val = str(item or "").strip().lower()
        if val:
            out.append(val)
    return tuple(out)


def _window_matches(
    win: Any,
    class_hints: Tuple[str, ...],
    title_hints: Tuple[str, ...],
    wm: Any = None,
) -> bool:
    if not isinstance(win, dict):
        return False
    if not win.get("address"):
        return False
    if not class_hints and not title_hints:
        return False
    if wm is not None:
        try:
            role = str((wm.classify_window(win) or {}).get("role") or "")
            if role in ("panel", "chrome"):
                return False
        except Exception:
            pass
    cls = str(win.get("class") or "").lower()
    icls = str(win.get("initialClass") or "").lower()
    title = str(win.get("title") or "").lower()
    for hint in class_hints:
        if hint in cls or hint in icls:
            return True
    for hint in title_hints:
        if hint in title:
            return True
    return False


def _cursorpos(wm: Any) -> Tuple[int, int]:
    if wm is None:
        return 0, 0
    try:
        out = wm.hypr_socket("cursorpos", timeout=0.5) or ""
        if out.strip() and "," in out:
            a, b = out.strip().split(",", 1)
            return int(a.strip()), int(b.strip())
    except Exception:
        pass
    try:
        data = wm.hypr_json(["cursorpos"])
        if isinstance(data, dict) and "x" in data and "y" in data:
            return int(data["x"]), int(data["y"])
    except Exception:
        pass
    return 0, 0


def _extract_layout_arg(raw_path: str, layout: str = "", body: Optional[Dict[str, Any]] = None) -> str:
    if layout:
        return str(layout).strip().lower()
    if isinstance(body, dict) and body.get("layout"):
        return str(body.get("layout") or "").strip().lower()
    if "?" in str(raw_path or ""):
        qs = urllib.parse.parse_qs(str(raw_path).split("?", 1)[1], keep_blank_values=False)
        for key in ("layout", "snap", "pos"):
            vals = qs.get(key)
            if vals and str(vals[0]).strip():
                return str(vals[0]).strip().lower()
    return ""


def compute_snap_rect(layout: str, work_rect: Tuple[int, int, int, int], *, gap: int = 8) -> Tuple[int, int, int, int]:
    """Compute crisp on-screen ``(x, y, w, h)`` for any Aitherium snap/tile layout."""
    if _awnix_wm is not None and hasattr(_awnix_wm, "compute_snap_rect"):
        return tuple(_awnix_wm.compute_snap_rect(layout, work_rect, gap=gap))
    wx, wy, ww, wh = (int(work_rect[0]), int(work_rect[1]), max(320, int(work_rect[2])), max(240, int(work_rect[3])))
    g = max(0, int(gap))
    key = str(layout or "center").strip().lower()
    half_w = max(160, (ww - g) // 2)
    half_h = max(120, (wh - g) // 2)
    if key == "left":
        return (wx, wy, half_w, wh)
    if key == "right":
        return (wx + ww - half_w, wy, half_w, wh)
    if key == "left-wide":
        w_wide = max(240, int(round((ww - g) * 0.65)))
        return (wx, wy, w_wide, wh)
    if key == "right-narrow":
        w_wide = max(240, int(round((ww - g) * 0.65)))
        w_nar = max(200, ww - g - w_wide)
        return (wx + ww - w_nar, wy, w_nar, wh)
    if key == "max":
        return (wx, wy, ww, wh)
    cw = max(480, min(ww, int(round(ww * 0.80))))
    ch = max(320, min(wh, int(round(wh * 0.86))))
    return (wx + (ww - cw) // 2, wy + (wh - ch) // 2, cw, ch)


def find_app_window(
    class_hints: Sequence[str] | Iterable[str] | str = (),
    title_hints: Sequence[str] | Iterable[str] | str = (),
    *,
    wm_module: Any = None,
) -> Optional[Dict[str, Any]]:
    """Locate a running app window via ``awnix_wm`` matching ``class_hints`` or ``title_hints``.

    Prefers the currently active window if it matches, then scans ``wm.list_clients()``.
    Never matches protected ``panel`` or ``chrome`` windows.
    """
    wm = wm_module if wm_module is not None else _awnix_wm
    if wm is None:
        return None
    c_hints = _norm_hints(class_hints)
    t_hints = _norm_hints(title_hints)
    if not c_hints and not t_hints:
        return None
    try:
        aw = wm.hypr_json(["activewindow"])
        if _window_matches(aw, c_hints, t_hints, wm=wm):
            return aw
    except Exception:
        pass
    try:
        clients = wm.list_clients()
        if isinstance(clients, list):
            for client in clients:
                if _window_matches(client, c_hints, t_hints, wm=wm):
                    return client
    except Exception:
        return None
    return None


def _dispatch_snap(wm: Any, addr: str, win: Dict[str, Any], layout: str) -> Tuple[int, Dict[str, Any]]:
    key = str(layout or "").strip().lower()
    if key not in WIN_SNAP_LAYOUTS:
        return 400, {"ok": False, "error": f"unsupported snap layout: {key}"}
    if hasattr(wm, "snap_window"):
        res = wm.snap_window(addr, key, client=win)
        ok = bool(res.get("ok")) if isinstance(res, dict) else bool(res)
        if not ok:
            err = str(res.get("error") or "snap_failed") if isinstance(res, dict) else "snap_failed"
            return (403 if err.startswith("not_manageable") else 500), {"ok": False, "address": addr, "layout": key, "error": err}
        rect = res.get("rect") if isinstance(res, dict) else None
        out: Dict[str, Any] = {"ok": True, "address": addr, "layout": key}
        if rect is not None:
            out["rect"] = list(rect)
        return 200, out

    # Lightweight fallback for mocked/minimal WM modules exposing hypr_dispatch
    mons = wm.hypr_json(["monitors"]) if hasattr(wm, "hypr_json") else None
    if isinstance(mons, list) and mons and hasattr(wm, "work_area"):
        wa = wm.work_area(monitors=mons, client=win)
    else:
        wa = (8, 40, 1904, 1092)
    rx, ry, rw, rh = compute_snap_rect(key, wa)
    if not win.get("floating") and not wm.is_special_workspace(win):
        wm.hypr_dispatch("setfloating", f"address:{addr}")
    wm.hypr_dispatch("resizewindowpixel", f"exact {rw} {rh},address:{addr}")
    wm.hypr_dispatch("movewindowpixel", f"exact {rx} {ry},address:{addr}")
    wm.hypr_dispatch("focuswindow", f"address:{addr}")
    return 200, {"ok": True, "address": addr, "layout": key, "rect": [rx, ry, rw, rh]}


def handle_win_control(
    path: str,
    *,
    class_hints: Sequence[str] | Iterable[str] | str = (),
    title_hints: Sequence[str] | Iterable[str] | str = (),
    layout: str = "",
    body: Optional[Dict[str, Any]] = None,
    wm_module: Any = None,
) -> Tuple[int, Dict[str, Any]]:
    """Handle ``/api/win/{close,minimize,fullscreen,drag_start,drag_move,snap}`` via ``awnix_wm``."""
    raw_path = str(path or "")
    clean_path = raw_path.split("?", 1)[0].rstrip("/")
    if clean_path not in WIN_CONTROLS_PATHS and clean_path not in WIN_SNAP_PATHS:
        return 400, {"ok": False, "error": f"unsupported window control path: {clean_path}"}

    wm = wm_module if wm_module is not None else _awnix_wm
    if wm is None:
        return 503, {"ok": False, "error": "awnix_wm unavailable"}

    try:
        if clean_path == "/api/win/drag_move":
            with _WIN_DRAG_LOCK:
                drag = dict(_WIN_DRAG)
            addr = str(drag.get("addr") or "").strip()
            if not addr:
                return 200, {"ok": True, "dragging": False}
            cx, cy = _cursorpos(wm)
            nx = int(drag["ox"]) + (cx - int(drag["cx"]))
            ny = int(drag["oy"]) + (cy - int(drag["cy"]))
            mons = wm.hypr_json(["monitors"]) if hasattr(wm, "hypr_json") else None
            if isinstance(mons, list) and mons and hasattr(wm, "work_area") and hasattr(wm, "clamp_window_rect"):
                wa = wm.work_area(monitors=mons, point=(cx, cy))
                win_w = max(240, int(drag.get("w") or 640))
                win_h = max(160, int(drag.get("h") or 420))
                nx, ny, _, _ = wm.clamp_window_rect((nx, ny, win_w, win_h), wa, allow_partial=True)
            else:
                ny = max(30, ny)
            wm.hypr_dispatch("movewindowpixel", f"exact {nx} {ny},address:{addr}")
            return 200, {"ok": True, "dragging": True, "address": addr, "x": nx, "y": ny}

        win = find_app_window(class_hints=class_hints, title_hints=title_hints, wm_module=wm)
        addr = str((win or {}).get("address") or "").strip()
        if not addr or not win:
            return 404, {"ok": False, "error": "app window not found"}

        if clean_path == "/api/win/close":
            if wm is _awnix_wm:
                res = wm.close_window(addr, client=win, restore_focus=True)
            else:
                res = wm.close_window(addr, client=win)
            closed = bool(res.get("closed")) if isinstance(res, dict) else bool(res)
            if closed:
                with _WIN_DRAG_LOCK:
                    if _WIN_DRAG.get("addr") == addr:
                        _WIN_DRAG["addr"] = ""
                return 200, {"ok": True, "address": addr, "closed": True}
            reason = str(res.get("reason") or res.get("error") or "close_failed") if isinstance(res, dict) else "close_failed"
            status = 403 if reason.startswith("protected_") else 500
            return status, {"ok": False, "address": addr, "closed": False, "error": reason}

        if clean_path == "/api/win/minimize":
            res = wm.minimize_window(addr)
            ok = bool(res.get("ok", True)) if isinstance(res, dict) else bool(res)
            return (200 if ok else 500), {"ok": ok, "address": addr}

        if clean_path == "/api/win/snap":
            req_layout = _extract_layout_arg(raw_path, layout=layout, body=body)
            return _dispatch_snap(wm, addr, win, req_layout)

        if clean_path == "/api/win/fullscreen":
            req_layout = _extract_layout_arg(raw_path, layout=layout, body=body)
            if req_layout:
                return _dispatch_snap(wm, addr, win, req_layout)
            wm.hypr_dispatch("focuswindow", f"address:{addr}")
            wm.hypr_dispatch("fullscreen", "1")
            return 200, {"ok": True, "address": addr}

        if clean_path == "/api/win/drag_start":
            at = win.get("at") or [0, 0]
            sz = win.get("size") or [0, 0]
            ox = int(at[0]) if len(at) >= 1 else 0
            oy = int(at[1]) if len(at) >= 2 else 0
            ow = int(sz[0]) if len(sz) >= 1 else 0
            oh = int(sz[1]) if len(sz) >= 2 else 0
            cx, cy = _cursorpos(wm)
            if not win.get("floating"):
                if not wm.is_special_workspace(win) and (wm.classify_window(win) or {}).get("manageable"):
                    wm.hypr_dispatch("setfloating", f"address:{addr}")
            with _WIN_DRAG_LOCK:
                _WIN_DRAG.update({"addr": addr, "ox": ox, "oy": oy, "cx": cx, "cy": cy, "w": ow, "h": oh})
            return 200, {"ok": True, "address": addr}
    except Exception as exc:
        return 500, {"ok": False, "error": str(exc)}

    return 400, {"ok": False, "error": f"unhandled window control path: {clean_path}"}


_LOOPBACK_CORS_RE = re.compile(
    r"^(?:https?://(?:127\.0\.0\.1|localhost)(?::\d+)?|(?:chrome|moz|edge)-extension://[^/\s]+)$",
    re.IGNORECASE,
)


def loopback_cors_origin(handler: Any) -> str:
    """Return the request Origin if it is a trusted loopback or browser-extension origin."""
    try:
        headers = getattr(handler, "headers", None)
        origin = str(headers.get("Origin") or "").strip() if headers is not None else ""
    except Exception:
        origin = ""
    return origin if origin and _LOOPBACK_CORS_RE.match(origin) else ""


def emit_loopback_cors_headers(handler: Any) -> None:
    """Emit safe loopback/extension CORS headers when Origin matches."""
    origin = loopback_cors_origin(handler)
    if not origin:
        return
    handler.send_header("Access-Control-Allow-Origin", origin)
    handler.send_header("Vary", "Origin")
    handler.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
    handler.send_header(
        "Access-Control-Allow-Headers",
        "Content-Type, Authorization, X-Aither-Workspace, X-Aither-Local-Token, X-Requested-With",
    )


def handle_cors_preflight(handler: Any) -> bool:
    """Answer an HTTP OPTIONS preflight for loopback/extension origins."""
    try:
        origin = loopback_cors_origin(handler)
        handler.send_response(204 if origin else 403)
        if origin:
            emit_loopback_cors_headers(handler)
            handler.send_header("Access-Control-Max-Age", "600")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
        return True
    except (BrokenPipeError, ConnectionResetError):
        return False


def send_bytes_safe(
    handler: Any,
    code: int,
    body: bytes | str,
    ctype: str = "application/json",
    *,
    cache_control: str = "no-store",
) -> bool:
    """Send an HTTP response safely, swallowing client disconnects."""
    payload = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    try:
        handler.send_response(code)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(payload)))
        if cache_control:
            handler.send_header("Cache-Control", cache_control)
        emit_loopback_cors_headers(handler)
        handler.end_headers()
        handler.wfile.write(payload)
        return True
    except (BrokenPipeError, ConnectionResetError, OSError):
        return False


def send_json_safe(handler: Any, code: int, obj: Any) -> bool:
    """Serialize ``obj`` as UTF-8 JSON and send via ``send_bytes_safe``."""
    return send_bytes_safe(handler, code, json.dumps(obj).encode("utf-8"), "application/json")


# ── Canonical Obsidian DarkGlass UI Primitives ──────────────────────────────

WIN_CONTROLS_CSS = r"""
  .win-controls {
    display: inline-flex; align-items: center; gap: 3px; margin-left: 6px;
    padding-left: 8px; border-left: 1px solid var(--line, rgba(255, 255, 255, 0.09));
    flex-shrink: 0; position: relative; -webkit-app-region: no-drag;
  }
  .win-controls .win-btn {
    width: 32px; height: 28px; display: inline-flex; align-items: center; justify-content: center;
    background: transparent; color: var(--muted, #94a3b8);
    border: 1px solid transparent; border-radius: 6px; font-size: 12px; line-height: 1;
    cursor: pointer; padding: 0; font-family: inherit; user-select: none;
    transition:
      background-color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      border-color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      transform 140ms cubic-bezier(0.22, 1, 0.36, 1),
      box-shadow 140ms cubic-bezier(0.22, 1, 0.36, 1);
  }
  .win-controls .win-btn svg { width: 12px; height: 12px; display: block; pointer-events: none; }
  .win-controls .win-btn:hover {
    background: var(--surface-2, #141824);
    border-color: var(--line-strong, rgba(255, 255, 255, 0.18));
    color: var(--text, #f1f5f9);
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08);
  }
  .win-controls .win-btn:active { transform: scale(0.94); background: var(--surface-3, #1b2131); }
  .win-controls .win-btn:focus-visible { outline: 2px solid var(--accent, #38bdf8); outline-offset: 2px; color: var(--text, #f1f5f9); }
  .win-controls .win-btn[aria-expanded="true"] {
    background: rgba(56, 189, 248, 0.14);
    border-color: rgba(56, 189, 248, 0.42);
    color: var(--accent, #38bdf8);
  }
  .win-controls .win-btn.win-close:hover {
    background: rgba(248, 113, 113, 0.20);
    border-color: rgba(248, 113, 113, 0.52);
    color: #fff;
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.12);
  }
  .win-controls .win-btn.win-close:active { background: rgba(248, 113, 113, 0.34); transform: scale(0.94); }
  .win-controls .win-btn.win-close:focus-visible { outline: 2px solid var(--danger, #f87171); outline-offset: 2px; }

  .awnix-snap-popover {
    position: fixed; z-index: 340; width: 224px; padding: 10px;
    background: rgba(12, 14, 19, 0.96); backdrop-filter: blur(18px);
    border: 1px solid var(--line-strong, rgba(255, 255, 255, 0.18));
    border-radius: 12px;
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.60), inset 0 1px 0 rgba(255, 255, 255, 0.08);
    color: var(--text, #f1f5f9);
    font-family: "Inter", system-ui, sans-serif;
    opacity: 0; transform: translateY(-4px) scale(0.98);
    pointer-events: none; visibility: hidden;
    transition: opacity 180ms cubic-bezier(0.22, 1, 0.36, 1), transform 180ms cubic-bezier(0.22, 1, 0.36, 1), visibility 180ms step-end;
  }
  .awnix-snap-popover.open {
    opacity: 1; transform: translateY(0) scale(1); pointer-events: auto; visibility: visible;
    transition: opacity 180ms cubic-bezier(0.22, 1, 0.36, 1), transform 180ms cubic-bezier(0.22, 1, 0.36, 1), visibility 0ms;
  }
  .awnix-snap-hdr {
    display: flex; align-items: center; justify-content: space-between;
    margin-bottom: 8px; padding: 0 2px;
    font-family: "JetBrains Mono", ui-monospace, monospace;
    font-size: 10px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase;
    color: var(--muted, #94a3b8);
  }
  .awnix-snap-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
  .awnix-snap-tile {
    display: flex; flex-direction: column; align-items: center; gap: 5px;
    padding: 7px 4px 6px; background: var(--bg, #090b10);
    border: 1px solid var(--line, rgba(255, 255, 255, 0.09)); border-radius: 8px;
    color: var(--muted, #94a3b8); cursor: pointer; font-family: inherit; font-size: 10px; font-weight: 500;
    transition:
      background-color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      border-color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      transform 140ms cubic-bezier(0.22, 1, 0.36, 1);
  }
  .awnix-snap-tile:hover, .awnix-snap-tile:focus-visible {
    background: var(--surface-2, #141824); border-color: rgba(56, 189, 248, 0.55);
    color: var(--text, #f1f5f9); outline: none;
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08);
  }
  .awnix-snap-tile:focus-visible { outline: 2px solid var(--accent, #38bdf8); outline-offset: 1px; }
  .awnix-snap-tile:active { transform: scale(0.95); }
  .awnix-snap-wire {
    position: relative; width: 44px; height: 28px; border-radius: 6px;
    background: rgba(255, 255, 255, 0.03); border: 1px solid rgba(255, 255, 255, 0.12);
    overflow: hidden; pointer-events: none;
  }
  .awnix-snap-zone {
    position: absolute; border-radius: 3px;
    background: rgba(56, 189, 248, 0.24); border: 1px solid rgba(56, 189, 248, 0.62);
    transition: background-color 140ms cubic-bezier(0.22, 1, 0.36, 1);
  }
  .awnix-snap-tile:hover .awnix-snap-zone, .awnix-snap-tile:focus-visible .awnix-snap-zone {
    background: rgba(56, 189, 248, 0.42); border-color: var(--accent, #38bdf8);
  }
  .awnix-snap-zone.z-left { top: 3px; bottom: 3px; left: 3px; width: calc(50% - 4px); }
  .awnix-snap-zone.z-right { top: 3px; bottom: 3px; right: 3px; width: calc(50% - 4px); }
  .awnix-snap-zone.z-center { top: 4px; bottom: 4px; left: 7px; right: 7px; }
  .awnix-snap-zone.z-max { inset: 3px; }
  .awnix-snap-zone.z-left-wide { top: 3px; bottom: 3px; left: 3px; width: calc(64% - 4px); }
  .awnix-snap-zone.z-right-narrow { top: 3px; bottom: 3px; right: 3px; width: calc(36% - 4px); }

  .awnix-modal-backdrop {
    position: fixed; inset: 0; display: none; align-items: center; justify-content: center;
    background: rgba(7, 8, 11, 0.66); backdrop-filter: blur(8px); z-index: 360;
  }
  .awnix-modal-backdrop.open { display: flex; animation: awnixModalFade 220ms cubic-bezier(0.22, 1, 0.36, 1); }
  .awnix-modal-card {
    width: min(412px, 92vw);
    background: var(--surface, #0c0e13);
    border: 1px solid var(--line-strong, rgba(255, 255, 255, 0.18));
    border-radius: 12px; padding: 18px;
    display: flex; flex-direction: column; gap: 12px;
    box-shadow: 0 20px 52px rgba(0, 0, 0, 0.64), inset 0 1px 0 rgba(255, 255, 255, 0.08);
    color: var(--text, #f1f5f9);
    font-family: "Inter", system-ui, sans-serif;
  }
  .awnix-modal-backdrop.open .awnix-modal-card { animation: awnixModalLift 220ms cubic-bezier(0.22, 1, 0.36, 1); }
  @keyframes awnixModalFade { from { opacity: 0; } to { opacity: 1; } }
  @keyframes awnixModalLift { from { opacity: 0; transform: translateY(6px) scale(0.97); } to { opacity: 1; transform: translateY(0) scale(1); } }
  .awnix-modal-title { font-size: 14px; font-weight: 600; letter-spacing: -0.01em; color: var(--text, #f1f5f9); }
  .awnix-modal-msg { font-size: 12.5px; color: var(--muted, #94a3b8); line-height: 1.5; word-break: break-word; }
  .awnix-modal-input {
    width: 100%; box-sizing: border-box;
    background: var(--bg, #090b10); color: var(--text, #f1f5f9);
    border: 1px solid var(--line-strong, rgba(255, 255, 255, 0.18));
    border-radius: 8px; padding: 9px 11px; font-size: 13px; outline: none;
    font-family: "JetBrains Mono", ui-monospace, monospace;
    transition: border-color 140ms cubic-bezier(0.22, 1, 0.36, 1), box-shadow 140ms cubic-bezier(0.22, 1, 0.36, 1);
  }
  .awnix-modal-input:focus { border-color: var(--accent, #38bdf8); box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.22); }
  .awnix-modal-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 2px; }
  .awnix-modal-btn {
    background: transparent; color: var(--text, #f1f5f9);
    border: 1px solid var(--line, rgba(255, 255, 255, 0.09));
    border-radius: 8px; padding: 6px 13px; min-height: 30px; font-size: 12px; font-weight: 500; font-family: inherit;
    cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
    transition:
      background-color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      border-color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      color 140ms cubic-bezier(0.22, 1, 0.36, 1),
      transform 140ms cubic-bezier(0.22, 1, 0.36, 1);
  }
  .awnix-modal-btn:hover { background: var(--surface-2, #141824); border-color: var(--line-strong, rgba(255, 255, 255, 0.18)); }
  .awnix-modal-btn:active { transform: scale(0.97); }
  .awnix-modal-btn:focus-visible { outline: 2px solid var(--accent, #38bdf8); outline-offset: 2px; }
  .awnix-modal-btn.primary {
    background: rgba(56, 189, 248, 0.14); border-color: rgba(56, 189, 248, 0.38); color: var(--accent, #38bdf8);
  }
  .awnix-modal-btn.primary:hover { background: rgba(56, 189, 248, 0.24); border-color: rgba(56, 189, 248, 0.58); color: #fff; }
  .awnix-modal-btn.danger {
    background: rgba(248, 113, 113, 0.14); border-color: rgba(248, 113, 113, 0.38); color: var(--danger, #f87171);
  }
  .awnix-modal-btn.danger:hover { background: rgba(248, 113, 113, 0.26); border-color: rgba(248, 113, 113, 0.56); color: #fff; }
  @media (prefers-reduced-motion: reduce) {
    .win-controls .win-btn, .awnix-snap-popover, .awnix-snap-tile, .awnix-snap-zone,
    .awnix-modal-input, .awnix-modal-btn, .awnix-modal-backdrop.open, .awnix-modal-backdrop.open .awnix-modal-card {
      transition: none !important; animation: none !important;
    }
  }
  [data-reduce-motion="true"] .win-controls .win-btn,
  [data-reduce-motion="true"] .awnix-snap-popover,
  [data-reduce-motion="true"] .awnix-snap-tile,
  [data-reduce-motion="true"] .awnix-snap-zone,
  [data-reduce-motion="true"] .awnix-modal-input,
  [data-reduce-motion="true"] .awnix-modal-btn,
  [data-reduce-motion="true"] .awnix-modal-backdrop.open,
  [data-reduce-motion="true"] .awnix-modal-backdrop.open .awnix-modal-card {
    transition: none !important; animation: none !important;
  }
"""

WIN_CONTROLS_HTML = (
    '<div class="win-controls" aria-label="Window controls">\n'
    '  <button class="win-btn win-min" id="btn-win-min" type="button" data-glyph="─" title="Minimize" aria-label="Minimize window">'
    '<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" aria-hidden="true">'
    '<path d="M2.5 9.25H9.5"/><path d="M4.5 7H7.5" opacity="0.42"/></svg></button>\n'
    '  <button class="win-btn win-max" id="btn-win-max" type="button" data-glyph="□" title="Maximize / Hold or Right-Click for Snap Layouts" aria-label="Maximize or snap window">'
    '<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M3.5 2.25H8.5L9.75 3.5V8.5L8.5 9.75H3.5L2.25 8.5V3.5Z"/><path d="M6 2.5V4.25" opacity="0.45"/></svg></button>\n'
    '  <button class="win-btn win-close" id="btn-win-close" type="button" data-glyph="✕" title="Close (Ctrl+W)" aria-label="Close window">'
    '<svg viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.55" stroke-linecap="round" aria-hidden="true">'
    '<path d="M3 3L9 9M9 3L3 9"/></svg></button>\n'
    '</div>'
)

MODAL_HTML = (
    '<div class="awnix-modal-backdrop" id="awnix-modal" role="dialog" aria-modal="true" aria-labelledby="awnix-modal-title">\n'
    '  <div class="awnix-modal-card">\n'
    '    <div class="awnix-modal-title" id="awnix-modal-title"></div>\n'
    '    <div class="awnix-modal-msg" id="awnix-modal-msg" style="display:none"></div>\n'
    '    <input class="awnix-modal-input" id="awnix-modal-input" type="text" spellcheck="false" autocomplete="off" style="display:none" />\n'
    '    <div class="awnix-modal-actions">\n'
    '      <button class="awnix-modal-btn" id="awnix-modal-cancel" type="button">Cancel</button>\n'
    '      <button class="awnix-modal-btn primary" id="awnix-modal-ok" type="button">Confirm</button>\n'
    '    </div>\n'
    '  </div>\n'
    '</div>'
)

WIN_CONTROLS_JS = r"""
(function () {
  if (window.__awnixWinControlsInit) return;
  window.__awnixWinControlsInit = true;

  const SNAP_LAYOUT_OPTIONS = [
    { id: "left", label: "Left", zone: "z-left", hint: "Snap to left half" },
    { id: "right", label: "Right", zone: "z-right", hint: "Snap to right half" },
    { id: "center", label: "Center", zone: "z-center", hint: "Center focus stage" },
    { id: "max", label: "Full", zone: "z-max", hint: "Fill work area" },
    { id: "left-wide", label: "2/3 Left", zone: "z-left-wide", hint: "Primary two-thirds" },
    { id: "right-narrow", label: "1/3 Right", zone: "z-right-narrow", hint: "Side companion third" }
  ];

  let _activeModalClose = null;
  let _activeSnapClose = null;

  function _openAwnixModal(opts) {
    const o = opts || {};
    if (_activeSnapClose) _activeSnapClose();
    if (_activeModalClose) _activeModalClose(null);
    const backdrop = document.getElementById("awnix-modal");
    const titleEl = document.getElementById("awnix-modal-title");
    const msgEl = document.getElementById("awnix-modal-msg");
    const inpEl = document.getElementById("awnix-modal-input");
    const okBtn = document.getElementById("awnix-modal-ok");
    const cancelBtn = document.getElementById("awnix-modal-cancel");
    if (!backdrop || !titleEl || !okBtn || !cancelBtn) return Promise.resolve(null);

    const useInput = !!o.input;
    const danger = !!o.danger;
    const prevFocused = document.activeElement && typeof document.activeElement.focus === "function" ? document.activeElement : null;
    return new Promise((resolve) => {
      let settled = false;
      const finish = (val) => {
        if (settled) return;
        settled = true;
        backdrop.classList.remove("open");
        backdrop.onclick = null;
        okBtn.onclick = null;
        cancelBtn.onclick = null;
        if (inpEl) inpEl.onkeydown = null;
        _activeModalClose = null;
        if (prevFocused) { try { prevFocused.focus(); } catch (_) {} }
        resolve(val);
      };
      _activeModalClose = finish;

      titleEl.textContent = o.title || "";
      if (msgEl) {
        msgEl.textContent = o.message || "";
        msgEl.style.display = o.message ? "block" : "none";
      }
      if (inpEl) {
        inpEl.style.display = useInput ? "block" : "none";
        inpEl.placeholder = o.placeholder || "";
        inpEl.value = o.defaultValue || "";
      }
      okBtn.textContent = o.confirmLabel || "Confirm";
      okBtn.classList.toggle("danger", danger);
      okBtn.classList.toggle("primary", !danger);

      okBtn.onclick = () => finish(useInput ? (inpEl ? inpEl.value.trim() : "") : true);
      cancelBtn.onclick = () => finish(null);
      backdrop.onclick = (ev) => {
        if (ev.target === backdrop) finish(null);
      };
      if (inpEl) {
        inpEl.onkeydown = (ev) => {
          if (ev.key === "Enter") {
            ev.preventDefault();
            ev.stopPropagation();
            finish(inpEl.value.trim());
          } else if (ev.key === "Escape") {
            ev.preventDefault();
            ev.stopPropagation();
            finish(null);
          }
        };
      }

      backdrop.classList.add("open");
      if (useInput && inpEl) {
        setTimeout(() => { inpEl.focus(); inpEl.select(); }, 0);
      } else {
        setTimeout(() => okBtn.focus(), 0);
      }
    });
  }

  function showInputModal(opts) {
    return _openAwnixModal(Object.assign({ input: true, confirmLabel: "Save" }, opts || {}));
  }

  function showConfirmModal(opts) {
    return _openAwnixModal(Object.assign({ input: false, confirmLabel: "Confirm" }, opts || {})).then((v) => v === true);
  }

  async function postWinApi(action, payload, query) {
    const qs = query ? ("?" + query) : "";
    const body = payload ? JSON.stringify(payload) : "{}";
    try {
      let resp;
      if (action === "close") {
        resp = await fetch("/api/win/close" + qs, { method: "POST", headers: { "Content-Type": "application/json" }, body });
      } else if (action === "minimize") {
        resp = await fetch("/api/win/minimize" + qs, { method: "POST", headers: { "Content-Type": "application/json" }, body });
      } else if (action === "fullscreen") {
        resp = await fetch("/api/win/fullscreen" + qs, { method: "POST", headers: { "Content-Type": "application/json" }, body });
      } else if (action === "drag_start") {
        resp = await fetch("/api/win/drag_start" + qs, { method: "POST", headers: { "Content-Type": "application/json" }, body });
      } else if (action === "drag_move") {
        resp = await fetch("/api/win/drag_move" + qs, { method: "POST", headers: { "Content-Type": "application/json" }, body });
      } else {
        resp = await fetch("/api/win/" + action + qs, { method: "POST", headers: { "Content-Type": "application/json" }, body });
      }
      if (resp && resp.ok) {
        const data = await resp.json().catch(() => ({}));
        return Boolean(!data || data.ok !== false);
      }
    } catch (_) {}
    return false;
  }

  async function snapAppWindow(layout) {
    const clean = String(layout || "center").trim().toLowerCase();
    const q = "layout=" + encodeURIComponent(clean);
    if (await postWinApi("snap", { layout: clean }, q)) return true;
    if (await postWinApi("fullscreen", { layout: clean }, q)) return true;
    return false;
  }

  async function closeAppWindow() {
    if (await postWinApi("close")) return true;
    try { window.close(); } catch (_) {}
    return false;
  }

  function _ensureSnapPopover() {
    let pop = document.getElementById("awnix-snap-popover");
    if (pop || !document.body) return pop;
    pop = document.createElement("div");
    pop.className = "awnix-snap-popover";
    pop.id = "awnix-snap-popover";
    pop.setAttribute("role", "menu");
    pop.setAttribute("aria-label", "Window layout presets");

    const hdr = document.createElement("div");
    hdr.className = "awnix-snap-hdr";
    hdr.textContent = "Layout";

    const grid = document.createElement("div");
    grid.className = "awnix-snap-grid";
    for (const opt of SNAP_LAYOUT_OPTIONS) {
      const tile = document.createElement("button");
      tile.type = "button";
      tile.className = "awnix-snap-tile";
      tile.setAttribute("role", "menuitem");
      tile.dataset.snapLayout = opt.id;
      tile.title = opt.hint;
      const wire = document.createElement("span");
      wire.className = "awnix-snap-wire";
      wire.setAttribute("aria-hidden", "true");
      const zone = document.createElement("span");
      zone.className = "awnix-snap-zone " + opt.zone;
      wire.appendChild(zone);
      const lbl = document.createElement("span");
      lbl.textContent = opt.label;
      tile.appendChild(wire);
      tile.appendChild(lbl);
      tile.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (_activeSnapClose) _activeSnapClose();
        snapAppWindow(opt.id);
      });
      grid.appendChild(tile);
    }
    pop.appendChild(hdr);
    pop.appendChild(grid);
    document.body.appendChild(pop);
    return pop;
  }

  function _attachSnapPopover(btnMax) {
    if (!btnMax || btnMax.dataset.awnixSnapBound) return;
    btnMax.dataset.awnixSnapBound = "1";
    btnMax.setAttribute("aria-haspopup", "menu");
    btnMax.setAttribute("aria-expanded", "false");
    let openT = null;
    let closeT = null;

    const closePop = (restoreFocus) => {
      if (openT) { clearTimeout(openT); openT = null; }
      if (closeT) { clearTimeout(closeT); closeT = null; }
      const pop = document.getElementById("awnix-snap-popover");
      if (pop) pop.classList.remove("open");
      btnMax.setAttribute("aria-expanded", "false");
      if (_activeSnapClose === closeRef) _activeSnapClose = null;
      if (restoreFocus) { try { btnMax.focus(); } catch (_) {} }
    };
    const closeRef = () => closePop(false);

    const openPop = (focusFirst) => {
      if (openT) { clearTimeout(openT); openT = null; }
      if (closeT) { clearTimeout(closeT); closeT = null; }
      const pop = _ensureSnapPopover();
      if (!pop) return;
      const rect = btnMax.getBoundingClientRect ? btnMax.getBoundingClientRect() : { right: 240, bottom: 36 };
      const vw = window.innerWidth || 1280;
      const vh = window.innerHeight || 800;
      pop.style.left = Math.max(8, Math.min(vw - 232, Math.round(rect.right - 224))) + "px";
      pop.style.top = Math.max(8, Math.min(vh - 180, Math.round(rect.bottom + 6))) + "px";
      pop.classList.add("open");
      btnMax.setAttribute("aria-expanded", "true");
      _activeSnapClose = closeRef;
      if (!pop.dataset.awnixEventsBound) {
        pop.dataset.awnixEventsBound = "1";
        pop.addEventListener("pointerenter", () => { if (closeT) { clearTimeout(closeT); closeT = null; } });
        pop.addEventListener("pointerleave", () => { closeT = setTimeout(() => closePop(false), 180); });
        pop.addEventListener("keydown", (ev) => {
          const tiles = Array.from(pop.querySelectorAll(".awnix-snap-tile"));
          if (!tiles.length) return;
          const idx = tiles.indexOf(document.activeElement);
          let nxt = -1;
          if (ev.key === "ArrowRight") nxt = (idx + 1) % tiles.length;
          else if (ev.key === "ArrowLeft") nxt = idx <= 0 ? tiles.length - 1 : idx - 1;
          else if (ev.key === "ArrowDown") nxt = idx < 0 ? 0 : (idx + 3) % tiles.length;
          else if (ev.key === "ArrowUp") nxt = idx < 0 ? tiles.length - 1 : (idx - 3 + tiles.length) % tiles.length;
          if (nxt >= 0) { ev.preventDefault(); ev.stopPropagation(); tiles[nxt].focus(); }
        });
      }
      if (focusFirst) {
        const first = pop.querySelector(".awnix-snap-tile");
        if (first) setTimeout(() => first.focus(), 0);
      }
    };

    btnMax.addEventListener("pointerenter", () => {
      if (closeT) { clearTimeout(closeT); closeT = null; }
      if (_activeModalClose) return;
      openT = setTimeout(() => openPop(false), 320);
    });
    btnMax.addEventListener("pointerleave", () => {
      if (openT) { clearTimeout(openT); openT = null; }
      closeT = setTimeout(() => closePop(false), 200);
    });
    btnMax.addEventListener("contextmenu", (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      openPop(true);
    });
    btnMax.addEventListener("keydown", (ev) => {
      if (ev.key === "ArrowDown") {
        ev.preventDefault();
        ev.stopPropagation();
        openPop(true);
      }
    });
    document.addEventListener("pointerdown", (ev) => {
      if (_activeSnapClose !== closeRef) return;
      const pop = document.getElementById("awnix-snap-popover");
      if (pop && !pop.contains(ev.target) && !btnMax.contains(ev.target)) closePop(false);
    });
    window.addEventListener("blur", () => { if (_activeSnapClose === closeRef) closePop(false); });
  }

  function _bindWinControls(opts) {
    const o = opts || {};
    const btnMin = document.getElementById("btn-win-min");
    const btnMax = document.getElementById("btn-win-max");
    const btnClose = document.getElementById("btn-win-close");
    if (btnMin && !btnMin.dataset.awnixBound) {
      btnMin.dataset.awnixBound = "1";
      btnMin.addEventListener("click", () => {
        if (_activeSnapClose) _activeSnapClose();
        postWinApi("minimize");
      });
    }
    if (btnMax && !btnMax.dataset.awnixBound) {
      btnMax.dataset.awnixBound = "1";
      btnMax.addEventListener("click", (ev) => {
        if (ev && ev.shiftKey) {
          btnMax.dispatchEvent(new Event("contextmenu"));
          return;
        }
        if (_activeSnapClose) _activeSnapClose();
        postWinApi("fullscreen");
      });
      _attachSnapPopover(btnMax);
    }
    if (btnClose && !btnClose.dataset.awnixBound) {
      btnClose.dataset.awnixBound = "1";
      btnClose.addEventListener("click", () => { closeAppWindow(); });
    }

    const dragSel = o.dragSelector || window.AWNIX_DRAG_SELECTOR || "[data-awnix-drag], .topbar, header";
    const bar = document.querySelector(dragSel);
    if (bar && !bar.dataset.awnixDragBound) {
      bar.dataset.awnixDragBound = "1";
      bar.style.cursor = "grab";
      bar.style.userSelect = "none";
      const interactiveSel = o.interactiveSelector || "button,input,select,textarea,a,.win-controls,.awnix-snap-popover,.crumb,.crumbs,.path-bar,.path-bar-wrap,[data-no-drag]";
      let pointerDown = false;
      let dragStarted = false;
      let lastSend = 0;
      let pid = null;
      let startX = 0;
      let startY = 0;

      bar.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || (e.target && e.target.closest && e.target.closest(interactiveSel))) return;
        if (_activeSnapClose) _activeSnapClose();
        pointerDown = true;
        dragStarted = false;
        pid = e.pointerId;
        startX = e.clientX;
        startY = e.clientY;
        try { bar.setPointerCapture(pid); } catch (_) {}
      });
      bar.addEventListener("pointermove", (e) => {
        if (!pointerDown) return;
        if (!dragStarted) {
          if (Math.hypot(e.clientX - startX, e.clientY - startY) < 5) return;
          dragStarted = true;
          bar.style.cursor = "grabbing";
          postWinApi("drag_start");
          return;
        }
        const now = (typeof performance !== "undefined" && performance.now) ? performance.now() : Date.now();
        if (now - lastSend < 16) return;
        lastSend = now;
        postWinApi("drag_move");
      });
      const endDrag = () => {
        if (!pointerDown) return;
        pointerDown = false;
        dragStarted = false;
        bar.style.cursor = "grab";
        if (pid !== null) {
          try { bar.releasePointerCapture(pid); } catch (_) {}
          pid = null;
        }
      };
      bar.addEventListener("pointerup", endDrag);
      bar.addEventListener("pointercancel", endDrag);
      bar.addEventListener("lostpointercapture", endDrag);
      window.addEventListener("blur", endDrag);
      bar.addEventListener("dblclick", (e) => {
        if (e.target && e.target.closest && e.target.closest(interactiveSel)) return;
        postWinApi("fullscreen");
      });
    }
  }

  document.addEventListener("keydown", (e) => {
    const key = (e.key || "").toLowerCase();
    if (e.key === "Escape" && _activeModalClose) {
      e.preventDefault();
      if (typeof e.stopImmediatePropagation === "function") e.stopImmediatePropagation();
      else e.stopPropagation();
      _activeModalClose(null);
      return;
    }
    if (e.key === "Escape" && _activeSnapClose) {
      e.preventDefault();
      if (typeof e.stopImmediatePropagation === "function") e.stopImmediatePropagation();
      else e.stopPropagation();
      _activeSnapClose();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && key === "w") {
      if (_activeModalClose) return;
      e.preventDefault();
      closeAppWindow();
    }
  });

  window.showInputModal = showInputModal;
  window.showConfirmModal = showConfirmModal;
  window.closeAppWindow = closeAppWindow;
  window.snapAppWindow = snapAppWindow;
  window.initAwnixWinControls = _bindWinControls;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => _bindWinControls(), { once: true });
  } else {
    _bindWinControls();
  }
})();
"""


__all__ = [
    "MODAL_HTML",
    "WIN_CONTROLS_CSS",
    "WIN_CONTROLS_HTML",
    "WIN_CONTROLS_JS",
    "WIN_CONTROLS_PATHS",
    "WIN_SNAP_LAYOUTS",
    "WIN_SNAP_PATHS",
    "compute_snap_rect",
    "find_app_window",
    "handle_win_control",
    "send_bytes_safe",
    "send_json_safe",
]
