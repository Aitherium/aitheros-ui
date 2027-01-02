"""Universal touchpad gesture tests across ALL surfaces:
1. Native Hyprland apps, Chrome PWAs, Electron Desk apps, and GTK4 utilities (incl. Control Center).
2. Pinned fairy (`Desk / Aither spirit`) and stale cross-workspace `activewindow` recovery.
3. LayerShell.BOTTOM desktop surfaces (`awnix-uprize-desktop` / UprizeOS+FAIRIES and `awnix-hearth-desktop` / Hearth+AitherOS)
   over real AF_UNIX control sockets with synchronous JSON acknowledgments and warm-hidden fallthrough.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import socket
import sys
import types
from pathlib import Path
from typing import Any

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_wm as wm


def _load_script(mod_name: str, filename: str) -> Any:
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _send_raw_sock(sock_path: Path, line: str) -> dict[str, Any]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        s.connect(str(sock_path))
        s.sendall((line.rstrip("\n") + "\n").encode("utf-8"))
        try:
            s.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        data = b""
        while True:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
            if b"\n" in chunk:
                break
    raw = data.decode("utf-8", errors="ignore").strip()
    return json.loads(raw) if raw else {}


class _FakeWebView:
    def __init__(self, uri: str = "http://127.0.0.1:47942/") -> None:
        self._uri = uri
        self.js_calls: list[str] = []

    def get_uri(self) -> str:
        return self._uri

    def evaluate_javascript(self, js: str, *_args: Any, **_kwargs: Any) -> None:
        self.js_calls.append(js)


class _FakeWindow:
    def __init__(self, visible: bool = True) -> None:
        self.visible = visible

    def get_visible(self) -> bool:
        return self.visible

    def is_visible(self) -> bool:
        return self.visible

    def set_visible(self, visible: bool) -> None:
        self.visible = bool(visible)


def _extract_custom_event(js: str) -> tuple[str, dict[str, Any]]:
    m = re.search(r"new CustomEvent\('([^']+)',\s*\{\s*detail:\s*(.+)\s*\}\)", js)
    assert m is not None, f"Expected CustomEvent dispatch JS, got: {js!r}"
    return m.group(1), json.loads(m.group(2))


# ── 1. Universal Window Classification Audit ────────────────────────────────


def test_universal_app_classes_are_gesture_manageable_and_minimizable():
    """Audit all real native, GTK4, Chrome web-app, Electron, and Desk windows for gesture eligibility."""
    g = _load_script("awnix_gestures_cls_audit", "awnix-gestures")

    manageable_apps = [
        # GTK4 Aither utilities & apps (including previously misclassified awnix-control-center!)
        {"address": "0x101", "class": "awnix-control-center", "title": "Control Center", "size": [960, 720]},
        {"address": "0x102", "class": "com.aitherium.awnix.ControlCenter", "title": "Control Center", "size": [960, 720]},
        {"address": "0x103", "class": "com.aitherium.AwnixStrata", "title": "Strata Files", "size": [1100, 740]},
        {"address": "0x104", "class": "awnix-strata-files", "title": "Strata Files", "size": [1100, 740]},
        {"address": "0x105", "class": "com.aitherium.awnix.ThemeStudio", "title": "Theme Studio", "size": [900, 680]},
        {"address": "0x106", "class": "com.aitherium.awnix.SystemSettings", "title": "System Settings", "size": [920, 680]},
        {"address": "0x107", "class": "org.aitheros.a2ui", "title": "AitherOne", "size": [1040, 760]},
        {"address": "0x108", "class": "com.aitherium.AwnixMediaViewer", "title": "Media Viewer", "size": [1280, 820]},
        {"address": "0x109", "class": "awnix-mission-control", "title": "Mission Control", "size": [1200, 800]},
        {"address": "0x10a", "class": "com.aitherium.awnix.doctor", "title": "Aither Doctor", "size": [860, 640]},
        {"address": "0x10b", "class": "com.aitherium.awnix.support", "title": "Aither Support", "size": [860, 640]},
        {"address": "0x10c", "class": "com.aitherium.awnix.manual", "title": "Aither Manual", "size": [960, 720]},
        {"address": "0x10d", "class": "com.aitherium.awnix.voice", "title": "Voice Studio", "size": [820, 600]},
        # Chrome web-app / PWA windows
        {"address": "0x201", "class": "chrome-app.aitherium.com__chat-Default", "title": "AitherChat", "size": [1200, 820]},
        {"address": "0x202", "class": "chrome-127.0.0.1__ext_eusyra-studio-Default", "title": "Eusyra Studio", "size": [1400, 900]},
        {"address": "0x203", "class": "chrome-127.0.0.1__ext_iris-Default", "title": "Iris Media Studio", "size": [1400, 900]},
        {"address": "0x204", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "Capture Studio", "size": [1200, 820]},
        {"address": "0x205", "class": "chrome-github.com__-Default", "title": "GitHub", "size": [1300, 880]},
        # Desk Electron real app windows (including pinched-small AitherOS-prefixed titles)
        {"address": "0x301", "class": "Desk", "title": "AitherShell — Terminal", "floating": True, "size": [480, 520]},
        {"address": "0x302", "class": "Desk", "title": "AitherBrowser", "floating": True, "size": [1280, 820]},
        {"address": "0x303", "class": "Desk", "title": "A2A · MCP-to-UI · Hydra Ops Studio", "floating": True, "size": [480, 540]},
        {"address": "0x304", "class": "Desk", "title": "AitherOS — Hydra Ops", "floating": True, "size": [460, 520]},
        {"address": "0x305", "class": "Desk", "title": "AitherOS — AwCode", "floating": True, "size": [460, 520]},
        {"address": "0x306", "class": "Desk", "title": "AitherOS — Workflows", "floating": True, "size": [460, 520]},
        {"address": "0x307", "class": "Desk", "title": "AitherOS — FAIRIES Agents", "floating": True, "size": [460, 520]},
        {"address": "0x308", "class": "Desk", "title": "AitherOS — BeadSpace", "floating": True, "size": [460, 520]},
        {"address": "0x309", "class": "Desk", "title": "Settings", "floating": True, "size": [460, 520]},
        # Creative, IDE, Electron & native Linux apps
        {"address": "0x401", "class": "artcraft", "title": "ArtCraft Studio", "size": [1500, 960]},
        {"address": "0x402", "class": "awcode", "title": "AwCode", "size": [1500, 960]},
        {"address": "0x403", "class": "electron", "title": "Custom Electron App", "size": [1200, 820]},
        {"address": "0x404", "class": "Antigravity", "title": "Antigravity", "size": [1600, 1000]},
        {"address": "0x405", "class": "foot", "title": "foot", "size": [1000, 700]},
    ]

    for client in manageable_apps:
        info = wm.classify_window(client)
        assert info["manageable"] is True, f"WM blocked real app {client!r}: {info}"
        assert info["minimizable"] is True, f"WM blocked minimize on {client!r}: {info}"
        assert info["closable"] is True, f"WM blocked close on {client!r}: {info}"
        assert g._is_pinch_ignored_client(client) is False, f"Gestures ignored {client!r}: {info}"
        assert g._is_minimizable_client(client) is True, f"Gestures non-minimizable {client!r}: {info}"
        assert g._is_closable_client(client) is True, f"Gestures non-closable {client!r}: {info}"

    # Control Center specifically resolves as utility (manageable=True, stageable=False) under BOTH classes
    for cc_cls in ("awnix-control-center", "com.aitherium.awnix.ControlCenter"):
        cc_info = wm.classify_window({"class": cc_cls, "title": "Control Center"})
        assert cc_info["role"] == "utility"
        assert cc_info["manageable"] is True
        assert cc_info["stageable"] is False
        assert cc_info["minimizable"] is True
        assert cc_info["closable"] is True

    # Protected shell chrome, panels, portals, and pinned fairies stay strictly non-manageable
    protected = [
        {"address": "0x901", "class": "Desk", "title": "Aither spirit", "pinned": True, "floating": True, "size": [220, 260]},
        {"address": "0x902", "class": "Desk", "title": "Aither swarm", "pinned": True, "floating": True, "size": [220, 260]},
        {"address": "0x903", "class": "Desk", "title": "Needs you", "floating": True, "size": [285, 25]},
        {"address": "0x904", "class": "awnix-stage", "title": "Stage Strip"},
        {"address": "0x905", "class": "awnix-mmo-hotbar", "title": "Hotbar"},
        {"address": "0x906", "class": "waybar", "title": "Waybar"},
        {"address": "0x907", "class": "chrome-127.0.0.1__embed_taskbar-Default", "title": "Aither Taskbar"},
        {"address": "0x908", "class": "chrome-aitherium.com__os-Default", "title": "AitherOS"},
        {"address": "0x909", "class": "awnix-radial", "title": "Radial"},
        {"address": "0x90a", "class": "awnix-palette", "title": "Palette"},
        {"address": "0x90b", "class": "xdg-desktop-portal-gtk", "title": "Open File"},
        {"address": "0x90c", "class": "mpv", "title": "PiP", "pinned": True},
    ]
    for client in protected:
        info = wm.classify_window(client)
        assert info["manageable"] is False, f"Protected surface became manageable: {client!r} -> {info}"
        assert g._is_pinch_ignored_client(client) is True


# ── 2. Pinned Fairy & Stale Cross-Workspace ActiveWindow Guard ──────────────


def test_pinned_fairy_activewindow_falls_back_to_real_window_and_never_hijacks_other_ws(monkeypatch):
    g = _load_script("awnix_gestures_fairy_guard", "awnix-gestures")
    fairy = {
        "address": "0xfairy",
        "class": "Desk",
        "title": "Aither spirit",
        "pinned": True,
        "floating": True,
        "mapped": True,
        "workspace": {"id": 4, "name": "4"},
        "at": [1680, 900],
        "size": [220, 260],
        "focusHistoryID": 0,
    }
    cc_win = {
        "address": "0xcc01",
        "class": "awnix-control-center",
        "title": "Control Center",
        "pinned": False,
        "floating": True,
        "mapped": True,
        "workspace": {"id": 4, "name": "4"},
        "at": [200, 120],
        "size": [960, 720],
        "focusHistoryID": 1,
    }
    ws1_fullscreen = {
        "address": "0xws1",
        "class": "Antigravity",
        "title": "Antigravity",
        "pinned": False,
        "floating": False,
        "mapped": True,
        "fullscreen": 1,
        "workspace": {"id": 1, "name": "1"},
        "at": [0, 0],
        "size": [1920, 1200],
        "focusHistoryID": 0,
    }

    monkeypatch.setattr(g, "_cursor_pos", lambda: (50, 50))
    monkeypatch.setattr(g, "_osd", lambda *_a, **_kw: None)

    # Case A: WS 4 has Control Center + Aither spirit holding activewindow -> resolves Control Center!
    def _hypr_ws4_with_cc(args: list[str]) -> Any:
        cmd = args[0] if args else ""
        if cmd == "activeworkspace":
            return {"id": 4, "name": "4"}
        if cmd == "activewindow":
            return fairy
        if cmd == "clients":
            return [fairy, cc_win]
        return {}

    monkeypatch.setattr(g, "_hypr_json", _hypr_ws4_with_cc)
    resolved = g._resolve_active_user_window(prefer_cursor=True)
    assert resolved is not None and resolved["address"] == "0xcc01"

    # Case B: WS 4 has ONLY Aither spirit (in-OS UprizeOS Hydra Studio on LayerShell.BOTTOM),
    # while stale activewindow still points to fullscreen Antigravity on WS 1!
    def _hypr_ws4_stale_ws1(args: list[str]) -> Any:
        cmd = args[0] if args else ""
        if cmd == "activeworkspace":
            return {"id": 4, "name": "4"}
        if cmd == "activewindow":
            return ws1_fullscreen
        if cmd == "clients":
            return [fairy, ws1_fullscreen]
        return {}

    monkeypatch.setattr(g, "_hypr_json", _hypr_ws4_stale_ws1)
    assert g._has_workspace_fullscreen() is False
    assert g._resolve_active_user_window(prefer_cursor=True) is None

    # Case C: When activeworkspace is unknown/empty (e.g. stub returning []), valid manageable
    # activewindow on WS 2 must NOT be rejected as stale!
    ws2_app = {
        "address": "0xws2",
        "class": "antigravity",
        "title": "Antigravity",
        "pinned": False,
        "floating": False,
        "mapped": True,
        "workspace": {"id": 2, "name": "2"},
        "at": [19, 43],
        "size": [1890, 1090],
    }
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: ws2_app if args == ["activewindow"] else [],
    )
    resolved_unknown_ws = g._resolve_active_user_window(prefer_cursor=True)
    assert resolved_unknown_ws is not None and resolved_unknown_ws["address"] == "0xws2"


# ── 3. Control Socket Protocol & End-to-End Surface Gesture Forwarding ──────


def test_parse_gesture_ctrl_payload_validation_both_desktops():
    up = _load_script("awnix_uprize_parse_test", "awnix-uprize-desktop")
    he = _load_script("awnix_hearth_parse_test", "awnix-hearth-desktop")

    for mod in (up, he):
        for action in sorted(mod.VALID_GESTURE_ACTIONS):
            payload, err = mod.parse_gesture_ctrl_payload(json.dumps({"action": action, "dir": "d"}))
            assert err is None
            assert payload == {"action": action, "dir": "D"}

        p_scale, err = mod.parse_gesture_ctrl_payload(json.dumps({"action": "pinch_scale", "scale": 0.785, "axis": "x", "final": True}))
        assert err is None
        assert p_scale == {"action": "pinch_scale", "scale": 0.785, "axis": "x", "final": True}

        # Reject invalid inputs cleanly
        for bad in ("", "{bad json", "[]", json.dumps({"action": "reboot"}), json.dumps({"action": "pinch_scale", "scale": -2})):
            p_bad, err_bad = mod.parse_gesture_ctrl_payload(bad)
            assert p_bad is None and err_bad is not None

    # Exact JS event format contracts
    up_evt, up_detail = _extract_custom_event(up.build_gesture_dispatch_js({"action": "3f_down", "dir": "D"}))
    assert up_evt == "uprize:gesture"
    assert up_detail == {"action": "3f_down", "dir": "D"}

    he_evt, he_detail = _extract_custom_event(he.build_gesture_dispatch_js({"action": "pinch_scale", "scale": 1.25}))
    assert he_evt == "hearth:cmd"
    assert he_detail == {"cmd": "gesture", "arg": "", "action": "pinch_scale", "scale": 1.25}


def _make_uprize_handler(up_mod: Any, webview: _FakeWebView, win: _FakeWindow) -> tuple[Any, Any]:
    """Bind the real UprizeDesktopApp._handle_ctrl + helper methods to a headless stub (zero Gtk.Application instantiation)."""
    if hasattr(up_mod, "UprizeDesktopApp"):
        cls = up_mod.UprizeDesktopApp

        class _HeadlessUprizeStub:
            _dispatch_scene_js = cls._dispatch_scene_js
            _dispatch_tier_js = cls._dispatch_tier_js
            _dispatch_appearance_js = cls._dispatch_appearance_js
            _dispatch_visibility_js = cls._dispatch_visibility_js
            _dispatch_gesture_js = cls._dispatch_gesture_js
            _is_gesture_surface_visible = cls._is_gesture_surface_visible
            _handle_ctrl = cls._handle_ctrl

            def __init__(self) -> None:
                self.win = win
                self.webview = webview
                self._warm_hidden = False
                self._last_vis_hidden = False
                self._last_pushed_json = ""
                self._occ_watcher = None

            def reload_page(self) -> None:
                pass

        app = _HeadlessUprizeStub()
        return app, app._handle_ctrl

    state = {"warm_hidden": False}

    def _fallback_ctrl(raw: str) -> dict[str, Any] | None:
        parts = raw.strip().split(None, 1)
        if not parts:
            return None
        cmd, arg = parts[0].lower(), (parts[1].strip() if len(parts) > 1 else "")
        if cmd == "hide":
            state["warm_hidden"] = True
            win.set_visible(False)
            return None
        if cmd == "show":
            state["warm_hidden"] = False
            win.set_visible(True)
            return None
        if cmd == "gesture":
            payload, err = up_mod.parse_gesture_ctrl_payload(arg)
            if err or payload is None:
                return {"ok": False, "handled": False, "surface": "uprize", "error": err}
            if state["warm_hidden"] or not win.is_visible():
                return {"ok": False, "handled": False, "surface": "uprize", "reason": "hidden"}
            webview.evaluate_javascript(up_mod.build_gesture_dispatch_js(payload))
            return {"ok": True, "handled": True, "surface": "uprize", "action": payload["action"]}
        return None

    return types.SimpleNamespace(win=win, webview=webview), _fallback_ctrl


def _make_hearth_handler(he_mod: Any, webview: _FakeWebView, win: _FakeWindow) -> tuple[Any, Any]:
    """Bind the real HearthWebApp._handle_ctrl + helper methods to a headless stub (zero Gtk.Application instantiation)."""
    if hasattr(he_mod, "HearthWebApp"):
        cls = he_mod.HearthWebApp

        class _HeadlessHearthStub:
            _dispatch_js_cmd = cls._dispatch_js_cmd
            _is_gesture_surface_visible = cls._is_gesture_surface_visible
            _handle_ctrl = cls._handle_ctrl

            def __init__(self) -> None:
                self.win = win
                self.webview = webview
                self._warm_hidden = False
                self._occ_watcher = None

            def quit(self) -> None:
                pass

        app = _HeadlessHearthStub()
        return app, app._handle_ctrl

    state = {"warm_hidden": False}

    def _fallback_ctrl(raw: str) -> dict[str, Any] | None:
        parts = raw.strip().split(None, 1)
        if not parts:
            return None
        cmd, arg = parts[0].lower(), (parts[1].strip() if len(parts) > 1 else "")
        if cmd == "hide":
            state["warm_hidden"] = True
            win.set_visible(False)
            return None
        if cmd == "show":
            state["warm_hidden"] = False
            win.set_visible(True)
            return None
        if cmd == "gesture":
            payload, err = he_mod.parse_gesture_ctrl_payload(arg)
            if err or payload is None:
                return {"ok": False, "handled": False, "surface": "hearth", "error": err}
            if state["warm_hidden"] or not win.is_visible():
                return {"ok": False, "handled": False, "surface": "hearth", "reason": "hidden"}
            webview.evaluate_javascript(he_mod.build_gesture_dispatch_js(payload))
            return {"ok": True, "handled": True, "surface": "hearth", "action": payload["action"]}
        return None

    return types.SimpleNamespace(win=win, webview=webview), _fallback_ctrl


def test_end_to_end_live_socket_forwarding_uprize_hydra_and_hearth_with_warm_hidden_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Exact owner repro (WS 4 A2A · MCP-to-UI · Hydra Ops Studio + Desk/Aither spirit) + Hearth + warm-hidden routing."""
    g = _load_script("awnix_gestures_e2e_surface", "awnix-gestures")
    up = _load_script("awnix_uprize_e2e_surface", "awnix-uprize-desktop")
    he = _load_script("awnix_hearth_e2e_surface", "awnix-hearth-desktop")

    # Run GLib.idle_add synchronously in headless test so evaluate_javascript executes deterministically
    fake_glib = types.SimpleNamespace(idle_add=lambda fn, *a: (fn(*a), 0)[1])
    if hasattr(up, "GLib"):
        monkeypatch.setattr(up, "GLib", fake_glib)
    if hasattr(he, "GLib"):
        monkeypatch.setattr(he, "GLib", fake_glib)

    up_wv, up_win = _FakeWebView("http://127.0.0.1:47941/?tier=uprizeos"), _FakeWindow(True)
    he_wv, he_win = _FakeWebView("http://127.0.0.1:47942/"), _FakeWindow(True)
    _up_app, up_ctrl = _make_uprize_handler(up, up_wv, up_win)
    _he_app, he_ctrl = _make_hearth_handler(he, he_wv, he_win)

    up_sock = tmp_path / "awnix-uprize-desktop.sock"
    he_sock = tmp_path / "awnix-hearth-desktop.sock"
    desk_cfg = tmp_path / "desktop.json"
    desk_cfg.write_text(json.dumps({"ui_shell": "uprizeos"}), encoding="utf-8")

    up_srv = up._ControlSocketServer(up_ctrl, sock_path=up_sock)
    he_srv = he._ControlSocketServer(he_ctrl, sock_path=he_sock)
    up_srv.start()
    he_srv.start()
    try:
        monkeypatch.setattr(g, "UPRIZE_DESKTOP_SOCK", up_sock)
        monkeypatch.setattr(g, "HEARTH_DESKTOP_SOCK", he_sock)
        monkeypatch.setattr(g, "DESKTOP_CFG_FILE", desk_cfg)
        monkeypatch.setattr(g, "STAGE_SOCK", tmp_path / "missing-stage.sock")
        monkeypatch.setattr(g, "SCRUBBER_SOCK", tmp_path / "missing-scrubber.sock")
        monkeypatch.setattr(g, "_osd", lambda *_a, **_kw: None)
        monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
        monkeypatch.setattr(g, "_is_cursor_on_bottom_hotbar", lambda _cy: False)
        monkeypatch.setattr(g, "_cursor_pos", lambda: (960, 600))
        monkeypatch.setattr(g, "_load_layout_mode", lambda: "tile")
        monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "swipe_3f_up": "maximize"})

        dispatches: list[tuple[str, ...]] = []
        monkeypatch.setattr(g, "hypr_dispatch", lambda *args: dispatches.append(tuple(args)))
        monkeypatch.setattr(g, "_stage_ipc", lambda _p: None)

        # Live WS 4 state: ONLY Desk / Aither spirit (pinned=True) in Hyprland clients;
        # UprizeOS Hydra Ops Studio is rendered inside LayerShell.BOTTOM!
        fairy = {
            "address": "0x5572deadbeef",
            "class": "Desk",
            "title": "Aither spirit",
            "pinned": True,
            "floating": True,
            "mapped": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [1680, 920],
            "size": [220, 260],
        }

        def _hypr_ws4(args: list[str]) -> Any:
            cmd = args[0] if args else ""
            if cmd == "activeworkspace":
                return {"id": 4, "name": "4"}
            if cmd == "activewindow":
                return fairy
            if cmd == "clients":
                return [fairy]
            if cmd == "monitors":
                return [{"name": "eDP-1", "specialWorkspace": {"name": ""}}]
            if cmd == "layers":
                return {}
            return {}

        monkeypatch.setattr(g, "_hypr_json", _hypr_ws4)

        # 1) All 8 gesture actions reach UprizeOS over real Unix socket with `uprize:gesture` events
        g.trigger_swipe(3, 0.0, 120.0, ws_before=4, super_held_override=False)  # 3f_down
        g.trigger_swipe(3, 0.0, -120.0, ws_before=4, super_held_override=False)  # 3f_up
        g.trigger_swipe(3, 0.0, 95.0, ws_before=4, super_held_override=True)  # close
        g._snap_active_half("left")  # snap_left
        g._snap_active_half("right")  # snap_right
        r_next = g.cycle_window_layer(+1)  # cycle_next
        r_prev = g.cycle_window_layer(-1)  # cycle_prev
        assert r_next["ok"] is True and r_next["mode"] == "desktop-surface" and r_next["action"] == "cycle_next"
        assert r_prev["ok"] is True and r_prev["mode"] == "desktop-surface" and r_prev["action"] == "cycle_prev"

        # 3F Pinch via PinchResizer (evdev MT path) AND trigger_pinch (libinput fallback path)
        pr = g.PinchResizer()
        pr.begin()
        assert pr.active is True and pr.surface_mode is True
        pr.update(0.76, 0.0, axis="both")
        assert pr.end(0.76, 0.0) is True
        g.trigger_pinch(3, 1.32, 0.0)

        assert not dispatches, f"Unexpected Hyprland dispatches while forwarding to UprizeOS: {dispatches}"
        assert len(he_wv.js_calls) == 0, "Hearth must not receive events while UprizeOS is primary & visible"

        up_events = [_extract_custom_event(js) for js in up_wv.js_calls]
        assert all(ev == "uprize:gesture" for ev, _ in up_events)
        got_actions = [det["action"] for _, det in up_events]
        assert got_actions == [
            "3f_down",
            "3f_up",
            "close",
            "snap_left",
            "snap_right",
            "cycle_next",
            "cycle_prev",
            "pinch_scale",
            "pinch_scale",
        ]
        assert up_events[0][1]["dir"] == "D"
        assert up_events[1][1]["dir"] == "U"
        assert up_events[7][1]["scale"] == pytest.approx(0.76, abs=0.01)
        assert up_events[8][1]["scale"] == pytest.approx(1.32, abs=0.01)

        # 2) Warm-hidden fallthrough: hide UprizeOS -> gestures automatically route to Hearth!
        _send_raw_sock(up_sock, "hide")
        hidden_ack = _send_raw_sock(up_sock, 'gesture {"action":"3f_down"}')
        assert hidden_ack["ok"] is False and hidden_ack["reason"] == "hidden"

        g.trigger_swipe(3, 0.0, 120.0, ws_before=4, super_held_override=False)
        g.trigger_swipe(3, 0.0, -120.0, ws_before=4, super_held_override=False)
        g.trigger_pinch(3, 0.70, 0.0)

        he_events = [_extract_custom_event(js) for js in he_wv.js_calls]
        assert [ev for ev, _ in he_events] == ["hearth:cmd", "hearth:cmd", "hearth:cmd"]
        assert [det["cmd"] for _, det in he_events] == ["gesture", "gesture", "gesture"]
        assert [det["action"] for _, det in he_events] == ["3f_down", "3f_up", "pinch_scale"]
        assert he_events[2][1]["scale"] == pytest.approx(0.70, abs=0.01)

        # 3) Switch desktop.json to hearth + show UprizeOS + hide Hearth -> falls through to UprizeOS!
        desk_cfg.write_text(json.dumps({"ui_shell": "hearth"}), encoding="utf-8")
        _send_raw_sock(up_sock, "show")
        _send_raw_sock(he_sock, "hide")
        up_before = len(up_wv.js_calls)
        g.trigger_swipe(3, 0.0, 120.0, ws_before=4, super_held_override=False)
        assert len(up_wv.js_calls) == up_before + 1
        ev_name, det = _extract_custom_event(up_wv.js_calls[-1])
        assert ev_name == "uprize:gesture" and det["action"] == "3f_down"

        # 4) Invalid gesture command returns sync error without crashing the socket server
        err_ack = _send_raw_sock(up_sock, "gesture {not-valid-json")
        assert err_ack["ok"] is False and err_ack["error"] == "invalid_json"
        ok_after = _send_raw_sock(up_sock, 'gesture {"action":"3f_up","dir":"U"}')
        assert ok_after == {"ok": True, "handled": True, "surface": "uprize", "action": "3f_up"}
    finally:
        up_srv.stop()
        he_srv.stop()
