"""Tests for P0 UX Track 3 (#574): sharp gesture physics, 3F Up Mission Overview default +
schema v2 migration, 3F Down clean special:minimized when mmo_hotbar is disabled, instant
Overview dismiss (dist >= 16), and unified 4F Stage-aware app switching.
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
    assert g.GESTURES_CFG_SCHEMA == 2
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
    assert g.DEFAULT_CONFIG["schema"] == 2
    assert g.DEFAULT_CONFIG["swipe_3f_up"] == "overview"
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


def test_gestures_config_schema_v2_migration_one_time_and_preserves_opt_ins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    g = _load_gestures("awnix_gestures_sharp_v2_mig")

    # 1. Missing gestures.json returns schema=2 + swipe_3f_up='overview' without creating file
    missing = tmp_path / "missing" / "gestures.json"
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", missing)
    cfg0 = g.load_config()
    assert cfg0["schema"] == 2 and cfg0["swipe_3f_up"] == "overview"
    assert not missing.exists()

    # 2. Legacy file with old default 'fullscreen-isolate' (no schema) migrates once to 'overview' + schema=2
    p_legacy = tmp_path / "legacy_gestures.json"
    p_legacy.write_text(json.dumps({"swipe_3f_up": "fullscreen-isolate", "osd_enabled": False}), encoding="utf-8")
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", p_legacy)
    cfg1 = g.load_config()
    assert cfg1["schema"] == 2
    assert cfg1["swipe_3f_up"] == "overview"
    assert cfg1["osd_enabled"] is False
    persisted1 = json.loads(p_legacy.read_text(encoding="utf-8"))
    assert persisted1["schema"] == 2 and persisted1["swipe_3f_up"] == "overview" and persisted1["osd_enabled"] is False

    # 3. Legacy schema=1 with unset swipe_3f_up migrates to 'overview' while preserving custom keys
    p_unset = tmp_path / "unset_gestures.json"
    p_unset.write_text(json.dumps({"schema": 1, "swipe_min_dist": 29.0}), encoding="utf-8")
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", p_unset)
    cfg2 = g.load_config()
    assert cfg2["schema"] == 2 and cfg2["swipe_3f_up"] == "overview" and cfg2["swipe_min_dist"] == pytest.approx(29.0)

    # 4. Legacy schema=1 with explicit non-default 'maximize' preserves 'maximize' and bumps schema=2
    p_max = tmp_path / "max_gestures.json"
    p_max.write_text(json.dumps({"schema": 1, "swipe_3f_up": "maximize"}), encoding="utf-8")
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", p_max)
    cfg3 = g.load_config()
    assert cfg3["schema"] == 2 and cfg3["swipe_3f_up"] == "maximize"
    assert json.loads(p_max.read_text(encoding="utf-8"))["swipe_3f_up"] == "maximize"

    # 5. Schema >= 2 explicit user opt-in back to 'fullscreen-isolate' is NEVER overwritten
    p_optin = tmp_path / "optin_gestures.json"
    p_optin.write_text(json.dumps({"schema": 2, "swipe_3f_up": "fullscreen-isolate"}), encoding="utf-8")
    monkeypatch.setattr(g, "GESTURES_CFG_FILE", p_optin)
    cfg4 = g.load_config()
    assert cfg4["schema"] == 2 and cfg4["swipe_3f_up"] == "fullscreen-isolate"
    assert json.loads(p_optin.read_text(encoding="utf-8"))["swipe_3f_up"] == "fullscreen-isolate"


def test_3f_up_defaults_to_mission_overview_with_smart_context_and_opt_ins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    g = _load_gestures("awnix_gestures_sharp_v2_3f_up")
    active_win = {
        "address": "0xapp1",
        "class": "antigravity",
        "title": "Workspace",
        "workspace": {"id": 2, "name": "2"},
        "mapped": True,
        "floating": False,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
    }
    dispatches: list[tuple[str, str]] = []
    scrubber_calls: list[tuple[dict[str, Any], bool]] = []
    stage_calls: list[dict[str, Any]] = []
    restore_calls: list[dict[str, Any]] = []

    desk_cfg = tmp_path / "desktop.json"
    desk_cfg.write_text(json.dumps({"modules": {"mmo_hotbar": False}}), encoding="utf-8")
    monkeypatch.setattr(g, "DESKTOP_CFG_FILE", desk_cfg)
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "_cursor_pos", lambda: (700, 500))
    monkeypatch.setattr(g, "_is_cursor_on_bottom_hotbar", lambda _cy: False)
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(
        g,
        "_scrubber_ipc",
        lambda payload, *, auto_start=False: (scrubber_calls.append((payload, auto_start)), {"ok": True})[1],
    )
    monkeypatch.setattr(g, "_stage_ipc", lambda payload, **_k: (stage_calls.append(payload), {"ok": True})[1])
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            {"id": 2, "name": "2"}
            if args == ["activeworkspace"]
            else dict(active_win)
            if args == ["activewindow"]
            else [dict(active_win)]
            if args == ["clients"]
            else []
        ),
    )

    # 1. Default 3F Up (even a sharp 30px swipe!) opens Mission Overview instead of fullscreen-isolate
    g._LAST_MIN_TS = 0.0
    g.trigger_swipe(3, 0.0, -30.0)
    assert scrubber_calls == [({"cmd": "toggle"}, True)]
    assert not any("fullscreen-isolate" in arg for _, arg in dispatches)

    # 2. If Overview is already open -> 3F Up commits highlighted desktop
    scrubber_calls.clear()
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: True)
    g.trigger_swipe(3, 0.0, -32.0)
    assert scrubber_calls == [({"cmd": "commit"}, False)]

    # 3. Hovering active bottom MMO hotbar -> 3F Up summons hovered slot
    scrubber_calls.clear()
    dispatches.clear()
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(g, "_is_cursor_on_bottom_hotbar", lambda _cy: True)
    g.trigger_swipe(3, 0.0, -40.0)
    assert any(cmd == "exec" and "awnix-mmo-hotbar" in arg and "summon 700" in arg for cmd, arg in dispatches)
    assert scrubber_calls == []

    # 4. Empty active workspace with a minimized app in special:minimized (hotbar OFF) -> restores via awnix_wm
    monkeypatch.setattr(g, "_is_cursor_on_bottom_hotbar", lambda _cy: False)
    min_win = {**active_win, "address": "0xmin2", "workspace": {"id": -88, "name": "special:minimized"}}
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
    staged_win = {**active_win, "address": "0xstg2", "workspace": {"id": -77, "name": "special:stage-2"}}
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

    # 6. Explicit opt-in swipe_3f_up='fullscreen-isolate' still dispatches fullscreen-isolate
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            {"id": 2, "name": "2"}
            if args == ["activeworkspace"]
            else dict(active_win)
            if args == ["activewindow"]
            else [dict(active_win)]
            if args == ["clients"]
            else []
        ),
    )
    monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "swipe_3f_up": "fullscreen-isolate"})
    dispatches.clear()
    g.trigger_swipe(3, 0.0, -40.0)
    assert any(cmd == "exec" and "fullscreen-isolate 0xapp1" in arg for cmd, arg in dispatches)

    # 7. Explicit opt-in swipe_3f_up='maximize' still dispatches fullscreenstate 1 0
    batches: list[list[str]] = []
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "swipe_3f_up": "maximize"})
    g.trigger_swipe(3, 0.0, -40.0)
    assert any("dispatch fullscreenstate 1 0" in b for b in batches)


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
