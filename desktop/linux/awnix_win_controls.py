"""Shared calm window controls, modal dialogs, and Hyprland window actions for AitherOS web apps.

Stdlib-only. Delegates ALL Hyprland queries and dispatches strictly to ``awnix_wm``
(zero raw ``hyprctl`` subprocess calls) so ``test_wm_kernel_guard.py`` stays green.
"""
from __future__ import annotations

import json
import re
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple


WIN_CONTROLS_PATHS: Tuple[str, ...] = (
    "/api/win/close",
    "/api/win/minimize",
    "/api/win/fullscreen",
    "/api/win/drag_start",
    "/api/win/drag_move",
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
_WIN_DRAG: Dict[str, Any] = {"addr": "", "ox": 0, "oy": 0, "cx": 0, "cy": 0}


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


def handle_win_control(
    path: str,
    *,
    class_hints: Sequence[str] | Iterable[str] | str = (),
    title_hints: Sequence[str] | Iterable[str] | str = (),
    wm_module: Any = None,
) -> Tuple[int, Dict[str, Any]]:
    """Handle ``/api/win/{close,minimize,fullscreen,drag_start,drag_move}`` via ``awnix_wm``."""
    clean_path = str(path or "").split("?", 1)[0].rstrip("/")
    if clean_path not in WIN_CONTROLS_PATHS:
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
            ny = max(30, int(drag["oy"]) + (cy - int(drag["cy"])))
            wm.hypr_dispatch("movewindowpixel", f"exact {nx} {ny},address:{addr}")
            return 200, {"ok": True, "dragging": True, "address": addr, "x": nx, "y": ny}

        win = find_app_window(class_hints=class_hints, title_hints=title_hints, wm_module=wm)
        addr = str((win or {}).get("address") or "").strip()
        if not addr or not win:
            return 404, {"ok": False, "error": "app window not found"}

        if clean_path == "/api/win/close":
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

        if clean_path == "/api/win/fullscreen":
            wm.hypr_dispatch("focuswindow", f"address:{addr}")
            wm.hypr_dispatch("fullscreen", "1")
            return 200, {"ok": True, "address": addr}

        if clean_path == "/api/win/drag_start":
            at = win.get("at") or [0, 0]
            ox = int(at[0]) if len(at) >= 1 else 0
            oy = int(at[1]) if len(at) >= 2 else 0
            cx, cy = _cursorpos(wm)
            if not win.get("floating"):
                if not wm.is_special_workspace(win) and (wm.classify_window(win) or {}).get("manageable"):
                    wm.hypr_dispatch("setfloating", f"address:{addr}")
            with _WIN_DRAG_LOCK:
                _WIN_DRAG.update({"addr": addr, "ox": ox, "oy": oy, "cx": cx, "cy": cy})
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


# ── Calm Flat Dark-Neutral UI Primitives (matching Strata PR #68) ───────────

WIN_CONTROLS_CSS = r"""
  .win-controls {
    display: flex; align-items: center; gap: 2px; margin-left: 4px;
    padding-left: 8px; border-left: 1px solid var(--line, rgba(255, 255, 255, 0.08));
    flex-shrink: 0;
  }
  .win-controls .win-btn {
    width: 28px; height: 26px; display: inline-flex; align-items: center; justify-content: center;
    background: transparent; color: var(--muted, #9096a2);
    border: none; border-radius: 5px; font-size: 12px; line-height: 1;
    cursor: pointer; padding: 0; font-family: inherit;
    transition: background .12s ease, color .12s ease;
  }
  .win-controls .win-btn:hover { background: var(--surface-2, #1f2228); color: var(--text, #e6e8ec); }
  .win-controls .win-btn.win-close:hover { background: #c94a53; color: #fff; }

  .awnix-modal-backdrop {
    position: fixed; inset: 0; display: none; align-items: center; justify-content: center;
    background: rgba(0, 0, 0, 0.56); z-index: 300;
  }
  .awnix-modal-backdrop.open { display: flex; }
  .awnix-modal-card {
    width: min(400px, 92vw);
    background: var(--surface, #16181c);
    border: 1px solid var(--line-strong, rgba(255, 255, 255, 0.16));
    border-radius: 8px;
    padding: 16px;
    display: flex; flex-direction: column; gap: 12px;
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.55);
    color: var(--text, #e6e8ec);
    font-family: "Inter", system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }
  .awnix-modal-title { font-size: 14px; font-weight: 600; color: var(--text, #e6e8ec); }
  .awnix-modal-msg { font-size: 12.5px; color: var(--muted, #9096a2); line-height: 1.45; word-break: break-word; }
  .awnix-modal-input {
    width: 100%;
    background: var(--bg, #111214);
    color: var(--text, #e6e8ec);
    border: 1px solid var(--line-strong, rgba(255, 255, 255, 0.16));
    border-radius: 6px; padding: 8px 10px;
    font-size: 13px; outline: none;
    font-family: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  }
  .awnix-modal-input:focus { border-color: var(--accent, #6ea8fe); }
  .awnix-modal-actions { display: flex; justify-content: flex-end; gap: 8px; }
  .awnix-modal-btn {
    background: transparent; color: var(--text, #e6e8ec);
    border: 1px solid var(--line, rgba(255, 255, 255, 0.08));
    border-radius: 6px; padding: 5px 12px; font-size: 12px; font-family: inherit;
    cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
    transition: background .12s ease, border-color .12s ease, color .12s ease;
  }
  .awnix-modal-btn:hover { background: var(--surface-2, #1f2228); border-color: var(--line-strong, rgba(255, 255, 255, 0.16)); }
  .awnix-modal-btn.primary {
    background: rgba(110, 168, 254, 0.14);
    border-color: rgba(110, 168, 254, 0.32);
    color: var(--accent, #6ea8fe);
    font-weight: 500;
  }
  .awnix-modal-btn.primary:hover {
    background: rgba(110, 168, 254, 0.22);
    border-color: rgba(110, 168, 254, 0.48);
    color: #fff;
  }
  .awnix-modal-btn.danger {
    background: rgba(224, 108, 117, 0.14);
    border-color: rgba(224, 108, 117, 0.36);
    color: var(--danger, #e06c75);
    font-weight: 500;
  }
  .awnix-modal-btn.danger:hover {
    background: rgba(224, 108, 117, 0.24);
    border-color: rgba(224, 108, 117, 0.5);
    color: #fff;
  }
"""

WIN_CONTROLS_HTML = (
    '<div class="win-controls" aria-label="Window controls">\n'
    '  <button class="win-btn" id="btn-win-min" type="button" title="Minimize">─</button>\n'
    '  <button class="win-btn" id="btn-win-max" type="button" title="Maximize / Restore">□</button>\n'
    '  <button class="win-btn win-close" id="btn-win-close" type="button" title="Close (Ctrl+W)">✕</button>\n'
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

  let _activeModalClose = null;

  function _openAwnixModal(opts) {
    const o = opts || {};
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

  async function closeAppWindow() {
    try {
      const resp = await fetch("/api/win/close", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      if (resp && resp.ok) {
        const data = await resp.json().catch(() => ({}));
        if (data && data.ok) return true;
      }
    } catch (_) {}
    try { window.close(); } catch (_) {}
    return false;
  }

  function _bindWinControls(opts) {
    const o = opts || {};
    const btnMin = document.getElementById("btn-win-min");
    const btnMax = document.getElementById("btn-win-max");
    const btnClose = document.getElementById("btn-win-close");
    if (btnMin && !btnMin.dataset.awnixBound) {
      btnMin.dataset.awnixBound = "1";
      btnMin.addEventListener("click", () => {
        fetch("/api/win/minimize", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
      });
    }
    if (btnMax && !btnMax.dataset.awnixBound) {
      btnMax.dataset.awnixBound = "1";
      btnMax.addEventListener("click", () => {
        fetch("/api/win/fullscreen", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
      });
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
      const interactiveSel = o.interactiveSelector || "button,input,select,textarea,a,.win-controls,.crumb,.crumbs,.path-bar,.path-bar-wrap,[data-no-drag]";
      let pointerDown = false;
      let dragStarted = false;
      let lastSend = 0;
      let pid = null;
      let startX = 0;
      let startY = 0;

      bar.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || (e.target && e.target.closest && e.target.closest(interactiveSel))) return;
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
          fetch("/api/win/drag_start", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
          return;
        }
        const now = (typeof performance !== "undefined" && performance.now) ? performance.now() : Date.now();
        if (now - lastSend < 16) return;
        lastSend = now;
        fetch("/api/win/drag_move", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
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
      bar.addEventListener("dblclick", (e) => {
        if (e.target && e.target.closest && e.target.closest(interactiveSel)) return;
        fetch("/api/win/fullscreen", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => {});
      });
    }
  }

  document.addEventListener("keydown", (e) => {
    const key = (e.key || "").toLowerCase();
    if (e.key === "Escape" && _activeModalClose) {
      e.preventDefault();
      e.stopPropagation();
      _activeModalClose(null);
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
    "find_app_window",
    "handle_win_control",
    "send_bytes_safe",
    "send_json_safe",
]
