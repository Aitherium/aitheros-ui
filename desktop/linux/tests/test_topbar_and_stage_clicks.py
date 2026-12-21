"""Regression tests for top-bar cross-workspace staged clicks, stable slots, and Stage Manager window retention."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_stage_workspace_promote_cross_workspace_staged_window_switches_and_promotes(monkeypatch):
    """Promoting a window in special:stage-1 while currently on WS 4 must switch to WS 1 and promote it."""
    st = _load("awnix_stage_cross_ws_promote_mod", "awnix-stage")
    dispatched: List[str] = []
    thumbs_captured: List[str] = []
    notified: List[bool] = []

    clients = [
        {"address": "0xagy", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": True, "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 0},
        {"address": "0xgit", "class": "foot", "title": "Git Status", "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-1"}, "focusHistoryID": 1},
        {"address": "0xweb", "class": "chromium-browser", "title": "YouTube", "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-1"}, "focusHistoryID": 2},
        {"address": "0xterm4", "class": "foot", "title": "foot", "mapped": True, "floating": True, "workspace": {"id": 4, "name": "4"}, "focusHistoryID": 3},
    ]

    def fake_hypr_json(cmd):
        if cmd == ["monitors"]:
            return [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [0, 32, 0, 0]}]
        if cmd == ["activeworkspace"]:
            return {"id": 4, "name": "4"}
        if cmd == ["clients"]:
            return clients
        return []

    monkeypatch.setattr(st, "hypr_json", fake_hypr_json)
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    monkeypatch.setattr(st, "capture_window_thumbnail", lambda w: thumbs_captured.append(str(w["address"])))
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda **_kw: notified.append(True))
    monkeypatch.setattr(st, "load_stage_config", lambda: {"autohide": False, "strip_width": 208, "capture_thumbnails": True})
    monkeypatch.setattr(st.time, "sleep", lambda _s: None)

    res = st.stage_workspace(focus_addr="0xgit")
    assert res["ok"] is True
    assert res["workspace"] == 1
    assert res["active"] == ["0xgit"]
    assert res["staged_count"] == 2
    assert "dispatch workspace 1" in dispatched
    assert "dispatch movetoworkspacesilent special:stage-1,address:0xagy" in dispatched
    assert "dispatch movetoworkspacesilent 1,address:0xgit" in dispatched
    assert "dispatch focuswindow address:0xgit" in dispatched
    # Must NOT capture WS 4's pixels as a thumbnail for WS 1's window during cross-WS jump!
    assert thumbs_captured == []
    assert notified, "stage_workspace must notify Waybar via RTMIN+15"


def test_is_transient_popup_never_drops_native_wayland_windows_on_blank_title():
    """Native Wayland terminals/apps updating their title must never vanish from Stage Manager."""
    st = _load("awnix_stage_transient_popup_mod", "awnix-stage")

    assert st.is_stageable_window({"address": "0x1", "class": "foot", "title": "", "initialTitle": "", "mapped": True, "xwayland": False}) is True
    assert st.is_stageable_window({"address": "0x2", "class": "antigravity", "mapped": True}) is True
    assert st.is_stageable_window({"address": "0x3", "class": "chromium-browser", "title": "", "mapped": True}) is True

    # Real transient popups (no class, or XWayland unnamed / tiny floating menu) remain filtered
    assert st.is_stageable_window({"address": "0x4", "class": "", "title": "", "mapped": True}) is False
    assert st.is_stageable_window({"address": "0x5", "class": "Steam", "title": "", "initialTitle": "", "mapped": True, "xwayland": True}) is False
    assert st.is_stageable_window({"address": "0x6", "class": "Steam", "title": "menu", "mapped": True, "xwayland": True, "floating": True, "size": [180, 120]}) is False


def test_window_strip_groups_staged_under_home_ws_stable_slots_and_cross_ws_labels():
    """Staged windows group under their real WS, never shuffle slots on promote, and display WS prefix when cross-WS."""
    ws = _load("awnix_window_strip_grouping_mod", "awnix-window-strip")

    clients_before = [
        {"address": "0x100", "class": "foot", "title": "Git Status", "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-1"}, "at": [240, 42], "size": [1666, 1146]},
        {"address": "0x200", "class": "antigravity", "title": "Aither Expert", "mapped": True, "floating": True, "workspace": {"id": 1, "name": "1"}, "at": [240, 42], "size": [1666, 1146]},
        {"address": "0x300", "class": "chromium-browser", "title": "YouTube", "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-1"}, "at": [240, 42], "size": [1666, 1146]},
        {"address": "0x400", "class": "foot", "title": "foot", "mapped": True, "floating": True, "workspace": {"id": 4, "name": "4"}, "at": [18, 42], "size": [1884, 1146]},
    ]
    wins_before = ws._sorted_windows(active_ws=4, scope_active_ws=False, clients=clients_before, homes={})
    # All WS 1 windows (active + staged) stay grouped BEFORE WS 4!
    assert [w["address"] for w in wins_before] == ["0x100", "0x200", "0x300", "0x400"]
    assert wins_before[0]["home_ws"] == 1 and wins_before[0]["staged"] is True

    # Promoting 0x100 on WS 1 (and parking 0x200 into special:stage-1) must keep IDENTICAL slot order!
    clients_after = [
        {**clients_before[0], "workspace": {"id": 1, "name": "1"}},
        {**clients_before[1], "workspace": {"id": -92, "name": "special:stage-1"}},
        clients_before[2],
        clients_before[3],
    ]
    wins_after = ws._sorted_windows(active_ws=1, scope_active_ws=False, clients=clients_after, homes={})
    assert [w["address"] for w in wins_after] == ["0x100", "0x200", "0x300", "0x400"]

    # From WS 4, WS 1's staged pill shows explicit `1·◧` workspace prefix & accurate tooltip
    p_cross = ws.format_slot_payload(wins_before[0], n_vis=4, compact=False, unified=True, active_addr="0x400", active_ws=4)
    assert p_cross["text"].startswith("1·◧ "), f"Expected cross-WS staged prefix '1·◧ ', got {p_cross['text']!r}"
    assert "[WS 1 · Staged]" in p_cross["tooltip"]
    assert "Jump to WS 1" in p_cross["tooltip"]

    # From WS 1, WS 1's staged pill shows clean `◧` without redundant `1·`
    p_same = ws.format_slot_payload(wins_after[1], n_vis=4, compact=False, unified=True, active_addr="0x100", active_ws=1)
    assert p_same["text"].startswith("◧ "), f"Expected same-WS staged prefix '◧ ', got {p_same['text']!r}"
    assert "[WS 1 · Staged]" in p_same["tooltip"]


def test_window_strip_focus_cross_ws_staged_pill_switches_ws_and_promotes(tmp_path: Path, monkeypatch):
    """Clicking a cross-workspace `special:stage-1` pill while on WS 4 switches to WS 1, promotes, and refreshes Waybar."""
    ws = _load("awnix_window_strip_focus_mod", "awnix-window-strip")
    state_p = tmp_path / "window-strip-state.json"
    state_p.write_text(json.dumps({"offset": 0, "compact": False, "layer": "all"}), encoding="utf-8")
    fake_stage_bin = tmp_path / ".local" / "bin" / "awnix-stage"
    fake_stage_bin.parent.mkdir(parents=True)
    fake_stage_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    clients = [
        {"address": "0xgit", "class": "foot", "title": "Git Status", "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-1"}, "at": [240, 42], "size": [1666, 1146]},
        {"address": "0xterm4", "class": "foot", "title": "foot", "mapped": True, "floating": True, "workspace": {"id": 4, "name": "4"}, "at": [18, 42], "size": [1884, 1146]},
    ]
    calls: List[List[str]] = []
    notified: List[bool] = []

    monkeypatch.setattr(ws, "STATE_FILE", state_p)
    monkeypatch.setattr(ws.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: True)
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: {"id": 4} if cmd == "activeworkspace" else clients)
    monkeypatch.setattr(ws, "_notify_waybar_strip", lambda: notified.append(True))
    monkeypatch.setattr(ws.subprocess, "run", lambda cmd, **_kw: calls.append(list(cmd)))

    rc = ws.main(["awnix-window-strip", "focus", "0", "--unified"])
    assert rc == 0
    assert ["hyprctl", "dispatch", "workspace", "1"] in calls
    assert [str(fake_stage_bin), "promote", "0xgit"] in calls
    ws_idx = calls.index(["hyprctl", "dispatch", "workspace", "1"])
    pr_idx = calls.index([str(fake_stage_bin), "promote", "0xgit"])
    assert ws_idx < pr_idx, f"Must switch to WS 1 before calling promote, got {calls}"
    assert notified, "focus must notify Waybar immediately via RTMIN+15"


def test_stage_daemon_openwindow_and_shutil_and_peek_guards():
    """Verify awnix-stage imports shutil, never drops blank-title openwindow events, and peeks hidden strips."""
    src = (LINUX_DIR / "awnix-stage").read_text(encoding="utf-8")
    assert "\nimport shutil\n" in src
    assert "and otitle.strip() and not is_shell_ignored_class" not in src
    assert "stage_workspace(ws_id=cur_ws, focus_addr=a)" in src
    assert "hidden_with_staged =" in src
    assert "lone_tiled_hiding_staged =" in src
