"""Tests for sharp gesture physics, 3F Up cursor-targeted fullscreen default + schema v3
migration, Overview 1-click fullscreen button, 3F Down clean special:minimized when
mmo_hotbar is disabled, instant Overview dismiss (dist >= 16), and unified 4F Stage-aware
app switching.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
GESTURES_PATH = LINUX_DIR / "awnix-gestures"


def _load_gestures(name: str = "awnix_gestures_sharp_v2_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(GESTURES_PATH))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_sharp_v2_constants_thresholds_axis_lock_and_cooldowns():
    g = _load_gestures("awnix_gestures_sharp_v2_consts")
    src = GESTURES_PATH.read_text(encoding="utf-8")

    # Sharp physics constants
    assert g.GESTURES_CFG_SCHEMA == 3
    assert g.SWIPE_NATIVE_SETTLE_S == pytest.approx(0.035)
    assert g.SWIPE_FALLBACK_MIN_DIST == pytest.approx(52.0)
    assert g.SWIPE_DOWN_COMMIT_DIST == pytest.approx(38.0)
    assert g.SWIPE_DOWN_FLICK_MIN_DIST == pytest.approx(28.0)
    assert g.SWIPE_DOWN_FLICK_PEAK_VY == pytest.approx(11.0)
    assert g.SWIPE_DOWN_FLICK_END_VY == pytest.approx(4.0)
    assert g.SWIPE_OVERVIEW_DISMISS_MIN_DIST == pytest.approx(16.0)
    assert g.SWIPE_4F_VERT_LOCK_PX == pytest.approx(16.0)
    assert g.SWIPE_4F_VERT_LOCK_RATIO == pytest.approx(1.25)
    assert g.SWIPE_COOLDOWN_S == pytest.approx(0.12)
    assert g.PINCH_COOLDOWN_S == pytest.approx(0.18)

    # DEFAULT_CONFIG alignment
    assert g.DEFAULT_CONFIG["schema"] == 3
    assert g.DEFAULT_CONFIG["swipe_3f_up"] == "maximize"
    assert g.DEFAULT_CONFIG["swipe_min_dist"] == pytest.approx(26.0)
    assert g.DEFAULT_CONFIG["swipe_3f_fallback_min_dist"] == pytest.approx(52.0)
    assert g.DEFAULT_CONFIG["swipe_3f_down_commit_dist"] == pytest.approx(38.0)
    assert g.DEFAULT_CONFIG["carry_4f_engage_px"] == pytest.approx(34.0)
    assert g.DEFAULT_CONFIG["carry_4f_step_px"] == pytest.approx(65.0)
    assert g.DEFAULT_CONFIG["scrub_step_px"] == pytest.approx(28.0)
    assert g.DEFAULT_CONFIG["layer_scrub_step_px"] == pytest.approx(26.0)

    # Event loop wiring & stage IPC mutating timeout
    assert "switch" in g._STAGE_MUTATING_CMDS
    assert "SWIPE_4F_VERT_LOCK_PX" in src and "SWIPE_4F_VERT_LOCK_RATIO" in src
    assert "(now - last_fire) > SWIPE_COOLDOWN_S" in src
    assert "(now - last_fire) > PINCH_COOLDOWN_S" in src

    # Sharper flick & commit gate: crisp flicks >= 28px commit, short brushes & pull-backs do not
    assert g.should_commit_swipe_down(39.0, 6.0, 2.0) is True
    assert g.should_commit_swipe_down(30.0, 11.5, 4.2) is True
    assert g.should_commit_swipe_down(24.0, 14.0, 6.0) is False
    assert g.should_commit_swipe_down(32.0, 8.0, 2.0) is False
    assert g.should_commit_swipe_down(50.0, 15.0, -2.5) is False
    assert g.should_commit_swipe_down(55.0, 16.0, 8.0, cancelled=True) is False


def test_gestures_config_schema_v3_migration_one_time_and_preserves_opt_ins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    g = _load_gestures("awnix_gestures_sharp_v3_mig")

    # 1. Missing gestures.json returns schema=3 + swipe_3f_up='maximize' without creating file
    missing = tmp_path / "missing" / "gestures.json"
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", missing)
    cfg0 = g.load_config()
    assert cfg0["schema"] == 3 and cfg0["swipe_3f_up"] == "maximize"
    assert not missing.exists()

    # 2. Legacy file with old v1 default 'fullscreen-isolate' (no schema) migrates once to 'maximize' + schema=3
    p_legacy = tmp_path / "legacy_gestures.json"
    p_legacy.write_text(json.dumps({"swipe_3f_up": "fullscreen-isolate", "osd_enabled": False}), encoding="utf-8")
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", p_legacy)
    cfg1 = g.load_config()
    assert cfg1["schema"] == 3
    assert cfg1["swipe_3f_up"] == "maximize"
    assert cfg1["osd_enabled"] is False
    persisted1 = json.loads(p_legacy.read_text(encoding="utf-8"))
    assert persisted1["schema"] == 3 and persisted1["swipe_3f_up"] == "maximize" and persisted1["osd_enabled"] is False

    # 3. Previous schema=2 default 'overview' migrates once to 'maximize' + schema=3 while preserving custom keys
    p_v2 = tmp_path / "v2_gestures.json"
    p_v2.write_text(json.dumps({"schema": 2, "swipe_3f_up": "overview", "swipe_min_dist": 29.0}), encoding="utf-8")
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", p_v2)
    cfg2 = g.load_config()
    assert cfg2["schema"] == 3 and cfg2["swipe_3f_up"] == "maximize" and cfg2["swipe_min_dist"] == pytest.approx(29.0)
    assert json.loads(p_v2.read_text(encoding="utf-8"))["swipe_3f_up"] == "maximize"

    # 4. Schema=2 explicit opt-in to 'fullscreen-isolate' is preserved and bumped to schema=3
    p_v2_iso = tmp_path / "v2_iso_gestures.json"
    p_v2_iso.write_text(json.dumps({"schema": 2, "swipe_3f_up": "fullscreen-isolate"}), encoding="utf-8")
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", p_v2_iso)
    cfg3 = g.load_config()
    assert cfg3["schema"] == 3 and cfg3["swipe_3f_up"] == "fullscreen-isolate"
    assert json.loads(p_v2_iso.read_text(encoding="utf-8"))["swipe_3f_up"] == "fullscreen-isolate"

    # 5. Schema >= 3 explicit user opt-in back to 'overview' is NEVER overwritten
    p_optin = tmp_path / "optin_gestures.json"
    p_optin.write_text(json.dumps({"schema": 3, "swipe_3f_up": "overview"}), encoding="utf-8")
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", p_optin)
    cfg4 = g.load_config()
    assert cfg4["schema"] == 3 and cfg4["swipe_3f_up"] == "overview"
    assert json.loads(p_optin.read_text(encoding="utf-8"))["swipe_3f_up"] == "overview"


def test_3f_up_defaults_to_cursor_fullscreen_with_toggle_smart_context_and_opt_ins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    g = _load_gestures("awnix_gestures_sharp_v3_3f_up")
    focused_left = {
        "address": "0xapp1",
        "class": "antigravity",
        "title": "Workspace",
        "workspace": {"id": 2, "name": "2"},
        "at": [16, 42],
        "size": [900, 1000],
        "focusHistoryID": 0,
        "mapped": True,
        "floating": False,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
    }
    hovered_right = {
        "address": "0xhover2",
        "class": "aitherbrowser",
        "title": "AitherBrowser",
        "workspace": {"id": 2, "name": "2"},
        "at": [940, 42],
        "size": [940, 1000],
        "focusHistoryID": 1,
        "mapped": True,
        "floating": False,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
    }
    dispatches: list[tuple[str, str]] = []
    batches: list[list[str]] = []
    scrubber_calls: list[tuple[dict[str, Any], bool]] = []
    stage_calls: list[dict[str, Any]] = []
    restore_calls: list[dict[str, Any]] = []

    desk_cfg = tmp_path / "desktop.json"
    desk_cfg.write_text(json.dumps({"modules": {"mmo_hotbar": False}}), encoding="utf-8")
    monkeypatch.setattr(g, "DESKTOP_CFG_FILE", desk_cfg)
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "_cursor_pos", lambda: (1200, 500))  # cursor over hovered_right (NOT focused_left!)
    monkeypatch.setattr(g, "_is_cursor_on_bottom_hotbar", lambda _cy: False)
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(g, "_osd", lambda *_a, **_k: None)
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(
        g,
        "_scrubber_ipc",
        lambda payload, *, auto_start=False: (scrubber_calls.append((payload, auto_start)), {"ok": True})[1],
    )
    monkeypatch.setattr(g, "_stage_ipc", lambda payload, **_k: (stage_calls.append(payload), {"ok": True})[1])
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            {"id": 2, "name": "2"}
            if args == ["activeworkspace"]
            else dict(focused_left)
            if args == ["activewindow"]
            else [dict(focused_left), dict(hovered_right)]
            if args == ["clients"]
            else []
        ),
    )

    # 1. Default 3F Up fullscreens the EXACT app under the cursor (0xhover2), NOT keyboard-focused 0xapp1!
    g._LAST_MIN_TS = 0.0
    g.trigger_swipe(3, 0.0, -30.0)
    assert len(batches) == 1
    assert batches[0] == [
        "dispatch focuswindow address:0xhover2",
        "dispatch alterzorder top,address:0xhover2",
        "dispatch fullscreenstate 1 0",
    ]
    assert scrubber_calls == []
    assert not any("fullscreen-isolate" in arg for _, arg in dispatches)

    # 1b. Swiping 3F Up again when the hovered app is ALREADY fullscreen toggles it back out cleanly
    batches.clear()
    hovered_fs = {**hovered_right, "at": [0, 32], "size": [1920, 1168], "fullscreen": 1}
    bg_floating = {**focused_left, "floating": True}
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            {"id": 2, "name": "2"}
            if args == ["activeworkspace"]
            else dict(hovered_fs)
            if args == ["activewindow"]
            else [dict(bg_floating), dict(hovered_fs)]
            if args == ["clients"]
            else []
        ),
    )
    g.trigger_swipe(3, 0.0, -32.0)
    assert batches == [["dispatch focuswindow address:0xhover2", "dispatch fullscreenstate 0 0"]]

    # 2. If Overview is already open -> 3F Up commits highlighted desktop
    scrubber_calls.clear()
    batches.clear()
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: True)
    g.trigger_swipe(3, 0.0, -32.0)
    assert scrubber_calls == [({"cmd": "commit"}, False)]

    # 3. Hovering active bottom MMO hotbar -> 3F Up summons hovered slot
    scrubber_calls.clear()
    dispatches.clear()
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(g, "_cursor_pos", lambda: (700, 1185))
    monkeypatch.setattr(g, "_is_cursor_on_bottom_hotbar", lambda _cy: True)
    g.trigger_swipe(3, 0.0, -40.0)
    assert any(cmd == "exec" and "awnix-mmo-hotbar" in arg and "summon 700" in arg for cmd, arg in dispatches)
    assert scrubber_calls == []

    # 4. Empty active workspace with a minimized app in special:minimized (hotbar OFF) -> restores via awnix_wm
    monkeypatch.setattr(g, "_is_cursor_on_bottom_hotbar", lambda _cy: False)
    monkeypatch.setattr(g, "_cursor_pos", lambda: (700, 500))
    min_win = {**focused_left, "address": "0xmin2", "workspace": {"id": -88, "name": "special:minimized"}}
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            {"id": 2, "name": "2"}
            if args == ["activeworkspace"]
            else {}
            if args == ["activewindow"]
            else [dict(min_win)]
            if args == ["clients"]
            else []
        ),
    )
    monkeypatch.setattr(
        g._awnix_wm,
        "minimized_windows_for_workspace",
        lambda clients, ws_id, include_orphans=True: [dict(min_win)],
    )
    monkeypatch.setattr(
        g._awnix_wm,
        "restore_window",
        lambda addr, **kw: (restore_calls.append({"addr": addr, **kw}), {"ok": True})[1],
    )
    dispatches.clear()
    scrubber_calls.clear()
    g.trigger_swipe(3, 0.0, -36.0)
    assert len(restore_calls) == 1 and restore_calls[0]["addr"] == "0xmin2"
    assert restore_calls[0]["target_ws"] == 2
    assert not any("awnix-mmo-hotbar" in arg for _, arg in dispatches)
    assert scrubber_calls == []

    # 5. Empty active workspace with a staged app in special:stage-2 -> promotes via _stage_ipc
    staged_win = {**focused_left, "address": "0xstg2", "workspace": {"id": -77, "name": "special:stage-2"}}
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            {"id": 2, "name": "2"}
            if args == ["activeworkspace"]
            else {}
            if args == ["activewindow"]
            else [dict(staged_win)]
            if args == ["clients"]
            else []
        ),
    )
    monkeypatch.setattr(g._awnix_wm, "minimized_windows_for_workspace", lambda *_a, **_k: [])
    stage_calls.clear()
    g.trigger_swipe(3, 0.0, -36.0)
    assert stage_calls == [{"cmd": "promote", "addr": "0xstg2"}]

    # 5b. Truly empty desktop (no windows, no docked/staged, no desktop surface) -> falls back to Overview cleanly
    monkeypatch.setattr(g, "_forward_gesture_to_desktop_surface", lambda *_a, **_k: None)
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: {"id": 2, "name": "2"} if args == ["activeworkspace"] else ({} if args == ["activewindow"] else []),
    )
    scrubber_calls.clear()
    g.trigger_swipe(3, 0.0, -36.0)
    assert scrubber_calls == [({"cmd": "toggle"}, True)]

    # 6. Explicit opt-in swipe_3f_up='fullscreen-isolate' targets app under cursor
    monkeypatch.setattr(g, "_cursor_pos", lambda: (1200, 500))
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            {"id": 2, "name": "2"}
            if args == ["activeworkspace"]
            else dict(focused_left)
            if args == ["activewindow"]
            else [dict(focused_left), dict(hovered_right)]
            if args == ["clients"]
            else []
        ),
    )
    monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "swipe_3f_up": "fullscreen-isolate"})
    dispatches.clear()
    g.trigger_swipe(3, 0.0, -40.0)
    assert any(cmd == "exec" and "fullscreen-isolate 0xhover2" in arg for cmd, arg in dispatches)

    # 7. Explicit opt-in swipe_3f_up='overview' still opens Mission Overview
    scrubber_calls.clear()
    monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "swipe_3f_up": "overview"})
    g.trigger_swipe(3, 0.0, -40.0)
    assert scrubber_calls == [({"cmd": "toggle"}, True)]


def test_overview_scrubber_fullscreen_button_and_batch_commands():
    scrubber_path = LINUX_DIR / "awnix-desktop-scrubber"
    loader = importlib.machinery.SourceFileLoader("awnix_scrubber_fs_mod", str(scrubber_path))
    spec = importlib.util.spec_from_loader("awnix_scrubber_fs_mod", loader)
    assert spec is not None
    sc = importlib.util.module_from_spec(spec)
    sys.modules["awnix_scrubber_fs_mod"] = sc
    loader.exec_module(sc)

    src = scrubber_path.read_text(encoding="utf-8")
    assert 'b_fs = Gtk.Button(label="⤢")' in src
    assert 'set_tooltip_text("Fullscreen app")' in src
    assert "_fullscreen_window(item, cd)" in src

    # Active window on its own desktop: no redundant move, atomic focus + raise + fullscreenstate 1 0
    cmds_active = sc.build_fullscreen_window_cmds(
        {"address": "0xab1", "staged": False, "minimized": False, "home_ws": 2, "workspace_name": "2"},
        2,
    )
    assert cmds_active == [
        "dispatch workspace 2",
        "dispatch alterzorder top,address:0xab1",
        "dispatch focuswindow address:0xab1",
        "dispatch fullscreenstate 1 0",
    ]

    # Staged window: moves out of special:stage-2 onto Desktop 2 and fullscreens
    cmds_staged = sc.build_fullscreen_window_cmds(
        {"address": "0xstg1", "staged": True, "minimized": False, "home_ws": 2, "workspace_name": "special:stage-2"},
        2,
    )
    assert cmds_staged == [
        "dispatch movetoworkspacesilent 2,address:0xstg1",
        "dispatch workspace 2",
        "dispatch alterzorder top,address:0xstg1",
        "dispatch focuswindow address:0xstg1",
        "dispatch fullscreenstate 1 0",
    ]

    # Minimized / shelved window: restores to target desktop, resets alpha 1.00, and fullscreens
    cmds_min = sc.build_fullscreen_window_cmds(
        {"address": "0xmin1", "staged": False, "minimized": True, "home_ws": 0, "workspace_name": "special:minimized"},
        3,
    )
    assert cmds_min == [
        "dispatch movetoworkspacesilent 3,address:0xmin1",
        "dispatch setprop address:0xmin1 alpha 1.00 lock",
        "dispatch workspace 3",
        "dispatch alterzorder top,address:0xmin1",
        "dispatch focuswindow address:0xmin1",
        "dispatch fullscreenstate 1 0",
    ]


def test_3f_down_minimizes_to_special_minimized_when_hotbar_disabled_and_dismisses_overview_at_16px(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    g = _load_gestures("awnix_gestures_sharp_v2_3f_down")
    desk_cfg = tmp_path / "desktop.json"
    desk_cfg.write_text(json.dumps({"modules": {"mmo_hotbar": False}}), encoding="utf-8")
    monkeypatch.setattr(g, "DESKTOP_CFG_FILE", desk_cfg)
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(g, "_has_workspace_fullscreen", lambda: False)
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "STAGE_SOCK", tmp_path / "missing-stage.sock")
    monkeypatch.setattr(g.time, "sleep", lambda _s: None)

    # 1. Overview visible + crisp 18px 3F Down -> dismisses Overview immediately (zero 38px deadzone!)
    scrubber_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: True)
    monkeypatch.setattr(g, "_scrubber_ipc", lambda p, **_k: (scrubber_calls.append(p), {"ok": True})[1])
    g.trigger_swipe(3, 0.0, 18.0)
    assert scrubber_calls == [{"cmd": "cancel"}]

    # Below 16px micro-twitch while Overview visible is ignored
    scrubber_calls.clear()
    g.trigger_swipe(3, 0.0, 12.0)
    assert scrubber_calls == []

    # 2. Overview closed + mmo_hotbar=False: trigger_swipe(3, D) minimizes to special:minimized via awnix_wm
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    win = {
        "address": "0xclean1",
        "class": "chromium-browser",
        "title": "Docs",
        "workspace": {"id": 3, "name": "3"},
        "at": [18, 42],
        "size": [1400, 900],
        "floating": False,
        "mapped": True,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
    }
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            [{"name": "eDP-1", "specialWorkspace": {"id": 0, "name": ""}}]
            if args == ["monitors"]
            else {"id": 3, "name": "3"}
            if args == ["activeworkspace"]
            else dict(win)
            if args == ["activewindow"]
            else [dict(win)]
            if args == ["clients"]
            else []
        ),
    )
    monkeypatch.setattr(g, "_resolve_active_user_window", lambda prefer_cursor=True: dict(win))
    dispatches: list[tuple[str, str]] = []
    batches: list[list[str]] = []
    min_calls: list[dict[str, Any]] = []
    orig_min = g._awnix_wm.minimize_window

    def _spy_min(addr, **kw):
        min_calls.append({"addr": addr, **kw})
        kw["home"] = tmp_path
        return orig_min(addr, **kw)

    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)) or True)
    monkeypatch.setattr(g._awnix_wm, "minimize_window", _spy_min)

    g.trigger_swipe(3, 0.0, 42.0)
    assert len(min_calls) == 1
    assert min_calls[0]["addr"] == "0xclean1"
    assert min_calls[0]["use_hotbar_ipc"] is False
    assert min_calls[0]["target_special"] == "special:minimized"
    assert min_calls[0]["home_ws"] == 3
    flat = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent special:minimized,address:0xclean1" in flat
    assert not any("settiled" in c for c in flat)
    assert not any("send-active" in arg for _, arg in dispatches)

    # 3. SwipeDownMinimizer._animate_glide_minimize with mmo_hotbar=False ALSO routes to special:minimized
    batches.clear()
    min_calls.clear()
    subproc_calls: list[list[str]] = []
    monkeypatch.setattr(g.subprocess, "run", lambda cmd, **_k: (subproc_calls.append(list(cmd)), mock.Mock(returncode=0))[1])
    sm = g.SwipeDownMinimizer()
    sm._animate_glide_minimize(
        "0xclean1",
        cur_rect=(200, 300, 800, 600),
        orig_rect=(18, 42, 1400, 900),
        work=(8, 40, 1904, 1092),
        cur_alpha=0.80,
        was_floating=False,
    )
    assert len(min_calls) == 1
    assert min_calls[0]["use_hotbar_ipc"] is False
    assert min_calls[0]["target_special"] == "special:minimized"
    assert subproc_calls == [], f"must never shell out to awnix-mmo-hotbar when disabled: {subproc_calls}"
    flat2 = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent special:minimized,address:0xclean1" in flat2
    assert not any("settiled" in c for c in flat2)

    # 4. When mmo_hotbar is explicitly enabled in desktop.json -> hotbar IPC path is preserved
    desk_cfg.write_text(json.dumps({"modules": {"mmo_hotbar": True}}), encoding="utf-8")
    dispatches.clear()
    g.trigger_swipe(3, 0.0, 42.0)
    assert any("awnix-mmo-hotbar" in arg and "send-active 0xclean1" in arg for _, arg in dispatches)


def test_4f_up_down_unified_stage_switch_with_seamless_fallbacks(monkeypatch: pytest.MonkeyPatch):
    g = _load_gestures("awnix_gestures_sharp_v2_4f_switch")
    g._LAYER_STACKS.clear()
    g._LAYER_LAST_CYCLE_TS.clear()

    # 1. Unified `switch` succeeds in BOTH Tile and Stage modes via 4F Up (+1) and 4F Down (-1)
    stage_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "_osd", lambda *_a: None)
    monkeypatch.setattr(g, "_stage_ipc", lambda p, **_k: (stage_calls.append(p), {"ok": True, "switched": True})[1])

    for layout in ("tile", "cascade"):
        stage_calls.clear()
        monkeypatch.setattr(g, "_load_layout_mode", lambda m=layout: m)
        g.trigger_swipe(4, 2.0, -32.0)
        g.trigger_swipe(4, -2.0, 32.0)
        assert stage_calls == [{"cmd": "switch", "dir": 1}, {"cmd": "switch", "dir": -1}]

    # 2. If daemon returns ok=False for `switch` (older daemon) in cascade mode -> seamless fallback to next/prev
    stage_calls.clear()
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "cascade")

    def _legacy_stage(payload: dict[str, Any], **_k):
        stage_calls.append(payload)
        if payload.get("cmd") == "switch":
            return {"ok": False, "error": "unknown_cmd"}
        return {"ok": True}

    monkeypatch.setattr(g, "_stage_ipc", _legacy_stage)
    r_up = g.cycle_window_layer(+1, now=10.0)
    r_dn = g.cycle_window_layer(-1, now=10.5)
    assert r_up["ok"] is True and r_up["mode"] == "stage" and r_up["cmd"] == "next"
    assert r_dn["ok"] is True and r_dn["mode"] == "stage" and r_dn["cmd"] == "prev"
    assert stage_calls == [
        {"cmd": "switch", "dir": 1},
        {"cmd": "next"},
        {"cmd": "switch", "dir": -1},
        {"cmd": "prev"},
    ]

    # 3. If daemon is absent (`_stage_ipc` returns None) in Tile mode -> seamless fallback to Z-order ring
    batches: list[list[str]] = []
    wins = [
        {"address": "0xleft", "class": "foot", "title": "Term", "mapped": True, "floating": False, "fullscreen": 0, "pinned": False, "focusHistoryID": 0, "at": [10, 42], "size": [940, 1080], "workspace": {"id": 1, "name": "1"}},
        {"address": "0xright", "class": "firefox", "title": "Web", "mapped": True, "floating": False, "fullscreen": 0, "pinned": False, "focusHistoryID": 1, "at": [960, 42], "size": [940, 1080], "workspace": {"id": 1, "name": "1"}},
    ]
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(g, "_stage_ipc", lambda _p, **_k: None)
    monkeypatch.setattr(g, "_hypr_json", lambda a: {"id": 1} if a == ["activeworkspace"] else ({"address": "0xleft"} if a == ["activewindow"] else wins))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)

    r_tile = g.cycle_window_layer(+1, now=20.0)
    assert r_tile["ok"] is True and r_tile["front"] == "0xright"
    assert batches == [["dispatch focuswindow address:0xright"]]
