"""Regression tests for Zen taskbar bridge/DAVID popover, top-bar WS scoping, and AitherShell recovery."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
from typing import Any, List

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
DESK_ELEC = REPO_ROOT / "apps" / "desk" / "electron"


def _load(mod_name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_taskbar_bridge_dispatches_all_hotbar_apps_and_urls(monkeypatch):
    sm = _load("awnix_shell_mode_bridge_test", LINUX_DIR / "awnix-shell-mode")
    launched: List[str] = []
    monkeypatch.setattr(sm, "_launch", lambda cmd: launched.append(cmd))
    monkeypatch.setattr(sm, "load_brand_profile", lambda: {"portal_url": "https://app.aitherium.com"})

    # dock.tsx sends {"cmd": ...} and newer builds send {"action": ..., "cmd": ...}
    for key, payload, expect_sub in [
        ("files", {"cmd": "files"}, "awnix-strata-files"),
        ("browser", {"cmd": "browser"}, "awnix-open-browser"),
        ("awsh", {"cmd": "awsh"}, "awdesk"),
        ("record", {"cmd": "record"}, "awnix-record"),
        ("capture", {"action": "capture"}, "awnix-capture"),
        ("user-hub", {"action": "user-hub"}, "user-hub"),
        ("copilot", {"action": "copilot"}, "copilot"),
        ("palette", {"action": "palette"}, "awnix-palette"),
        ("open-url-rel", {"action": "open-url", "url": "/solo?app=eusyra"}, "https://app.aitherium.com/solo?app=eusyra"),
        ("open-url-abs", {"cmd": "open-url", "url": "https://app.aitherium.com/solo?app=mediaforge"}, "https://app.aitherium.com/solo?app=mediaforge"),
    ]:
        launched.clear()
        res = sm._dispatch_taskbar_cmd(payload)
        assert res.get("ok") is True, f"{key} failed: {res}"
        assert len(launched) == 1 and isinstance(launched[0], str), f"{key} must call _launch(single_str): {launched}"
        assert expect_sub in launched[0], f"{key} expected {expect_sub!r} in {launched[0]!r}"

    # Invalid URL schemes are rejected fail-closed
    launched.clear()
    bad = sm._dispatch_taskbar_cmd({"action": "open-url", "url": "javascript:alert(1)"})
    assert bad.get("ok") is False
    assert launched == []


def test_taskbar_popover_routes_to_native_gtk_and_never_expands_opaque_chromium():
    sm = _load("awnix_shell_mode_popover_test", LINUX_DIR / "awnix-shell-mode")
    # DAVID chip sits in 74%..87.5% of the 1920px bottom bar (~1540..1635px)
    assert sm.route_taskbar_popover_action(1580, 1920) == "user-hub"
    assert sm.route_taskbar_popover_action(40, 1920) == "palette"
    assert sm.route_taskbar_popover_action(1880, 1920) == "hud"

    src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    # _run_bottom_dock must NEVER call compute_bottom_dock_rect(..., is_open=True) on the opaque Chromium window
    dock_fn = src[src.index("def _run_bottom_dock"):src.index("def _run_hud_drawer")]
    assert "is_open=True" not in dock_fn
    assert "route_taskbar_popover_action(" in dock_fn
    assert 'title.startswith("Aither taskbar")' in src


def test_window_strip_strictly_scopes_to_current_desktop_and_never_cycles_to_all(tmp_path: Path, monkeypatch):
    ws = _load("awnix_window_strip_scope_test", LINUX_DIR / "awnix-window-strip")
    state_p = tmp_path / "window-strip-state.json"
    monkeypatch.setattr(ws, "STATE_FILE", state_p)
    monkeypatch.setattr(ws, "_notify_waybar_strip", lambda: None)

    clients = [
        {"address": "0x1", "class": "antigravity", "title": "WS1 App", "mapped": True, "floating": True, "workspace": {"id": 1, "name": "1"}, "at": [0, 0], "size": [900, 700]},
        {"address": "0x2", "class": "Desk", "title": "AitherShell — Terminal", "mapped": True, "floating": True, "workspace": {"id": 2, "name": "2"}, "at": [0, 0], "size": [900, 700]},
        {"address": "0x3", "class": "discord", "title": "Discord", "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-2"}, "at": [0, 0], "size": [900, 700]},
        {"address": "0x4", "class": "chromium-browser", "title": "WS3 Browser", "mapped": True, "floating": True, "workspace": {"id": 3, "name": "3"}, "at": [0, 0], "size": [900, 700]},
    ]
    monkeypatch.setattr(
        ws,
        "_hypr_json",
        lambda cmd: {"id": 3} if cmd == "activeworkspace" else ({"address": "0x4"} if cmd == "activewindow" else clients),
    )

    # Default layer="ws" without --unified MUST still only include Desktop 3!
    out_ws = []
    monkeypatch.setattr("builtins.print", lambda s: out_ws.append(json.loads(s)))
    assert ws.main(["awnix-window-strip", "slot", "0"]) == 0
    assert "WS3 Browser" in out_ws[-1]["text"]
    out_ws.clear()
    assert ws.main(["awnix-window-strip", "slot", "1"]) == 0
    assert out_ws[-1]["text"] == ""

    # Left-click cycling (layer-next) stays strictly inside ("ws", "stage") — never dumps into "all"
    seen_layers = []
    for _ in range(4):
        assert ws.main(["awnix-window-strip", "layer-next", "--unified"]) == 0
        seen_layers.append(json.loads(state_p.read_text(encoding="utf-8"))["layer"])
    assert "all" not in seen_layers
    assert set(seen_layers) == {"ws", "stage"}

    # Even if a legacy state file had "all", clicking layer-next immediately snaps back to "ws"
    state_p.write_text(json.dumps({"offset": 0, "compact": False, "layer": "all"}), encoding="utf-8")
    assert ws.main(["awnix-window-strip", "layer-next", "--unified"]) == 0
    assert json.loads(state_p.read_text(encoding="utf-8"))["layer"] == "ws"


def test_aithershell_terminal_recovery_and_focus_invariants():
    html_src = (DESK_ELEC / "terminal.html").read_text(encoding="utf-8")
    page_src = (DESK_ELEC / "terminal-page.js").read_text(encoding="utf-8")
    win_src = (DESK_ELEC / "terminal-window.cjs").read_text(encoding="utf-8")

    # #status must sit above .pane (z-index >= 20) and #reconnect-bar must exist
    assert "z-index: 25" in html_src
    assert 'id="reconnect-bar"' in html_src
    assert 'id="reconnect-btn"' in html_src

    # Dead-session auto-recovery, click-to-focus, and periodic reconciliation must be wired
    assert "function respawnTab(" in page_src
    assert "function markTabDead(" in page_src
    assert "function reconcileLiveSessions(" in page_src
    assert 'pane.addEventListener("mousedown"' in page_src
    assert 'window.addEventListener("focus"' in page_src
    assert "cmd.ensureLive" in page_src

    # Window reuse & load must focus webContents and emit ensureLive
    assert "termWin.webContents.focus()" in win_src
    assert "ensureLive:" in win_src
