"""Permanent anti-regression sentinel for awnix touchpad gestures, minimize/restore, and Stage Manager in Zen Mode.

Guards against stale-worktree wipeouts (like 64185f1 deleting 774 lines of awnix-gestures + awnix-win-zorder)
and supervisor regressions (like 04b0046 killing awnix-stage.service every 10s in Zen Mode).
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_anti_wipeout_sentinel_gestures_and_zorder_primitives_present():
    """Never allow a stale worktree commit to silently strip 2F drag, 3F/4F layering, carry, or awnix-win-zorder."""
    g = _load("awnix_gestures_sentinel_mod", "awnix-gestures")
    for sym in (
        "TwoFingerHoldDragger",
        "PinchResizer",
        "SwipeDownMinimizer",
        "SwipeDownCloser",
        "plan_swipe_close_frame",
        "should_commit_swipe_close",
        "MultiTouchPinchTracker",
        "cycle_window_layer",
        "_carry_target_window_workspace",
        "_close_target_user_window",
        "_is_3f_hold_slide_ready",
        "_ensure_touchpad_scroll_unlocked",
        "trigger_swipe",
        "trigger_pinch",
    ):
        assert hasattr(g, sym), f"awnix-gestures missing required symbol {sym!r} (stale-commit wipeout!)"

    zorder_path = LINUX_DIR / "awnix-win-zorder"
    assert zorder_path.is_file(), "desktop/linux/awnix-win-zorder was deleted!"
    assert "def cycle_layer(" in zorder_path.read_text(encoding="utf-8")

    fc_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix-win-zorder"' in fc_src, "awnix-win-zorder must stay tracked in awnix-fleet-checkin MANAGED_BINS"

    # Hyprland gestures config must keep responsive 3F workspace_swipe with use_r = true
    user_conf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "workspace_swipe = true" in user_conf
    assert "workspace_swipe_fingers = 3" in user_conf
    assert "workspace_swipe_use_r = true" in user_conf


def test_3f_horizontal_catches_natural_laptop_swipes_and_4f_carry_targets_exact_window(monkeypatch: pytest.MonkeyPatch):
    g = _load("awnix_gestures_3f4f_mod", "awnix-gestures")
    dispatches: List[tuple[str, str]] = []
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(g, "SWIPE_NATIVE_SETTLE_S", 0.0)
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(g, "_osd", lambda *_a: None)
    monkeypatch.setattr(g, "_stage_ipc", lambda *_a, **_k: None)

    # 1. Natural 85px 3F swipe right when Hyprland native swipe did not change workspace MUST still switch!
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: [{"name": "eDP-1", "specialWorkspace": {"id": 0, "name": ""}}]
        if args == ["monitors"]
        else ({"id": 1, "name": "1"} if args == ["activeworkspace"] else []),
    )
    g.trigger_swipe(3, 85.0, -10.0, ws_before=1)
    assert ("workspace", "r+1") in dispatches, f"85px 3F right swipe must switch desktops, got {dispatches}"

    # 2. 4F L/R and Super+3F L/R carry the exact hovered/focused user window by address and clamp at Desktop 1
    dispatches.clear()
    monkeypatch.setattr(
        g,
        "_resolve_active_user_window",
        lambda prefer_cursor=True: {"address": "0xbrowser", "class": "chromium-browser", "workspace": {"id": 1, "name": "1"}},
    )
    g.trigger_swipe(4, -140.0, 5.0)  # already on Desktop 1 -> clamp, never wrap/error
    assert not dispatches, f"4F left on Desktop 1 should clamp cleanly, got {dispatches}"

    g.trigger_swipe(4, 140.0, -5.0)
    assert ("movetoworkspace", "2,address:0xbrowser") in dispatches

    dispatches.clear()
    g.trigger_swipe(3, 120.0, 0.0, super_held_override=True)
    assert ("movetoworkspace", "2,address:0xbrowser") in dispatches


def test_3f_down_minimize_restores_geometry_and_tiling_and_never_toggles_stage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """3F Swipe Down must never leave minimized windows stuck shrunk at 34% floating, and never toggle Stage Manager."""
    g = _load("awnix_gestures_min_restore_mod", "awnix-gestures")
    batches: List[List[str]] = []
    subproc_calls: List[List[str]] = []

    monkeypatch.setattr(g, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(g, "STAGE_SOCK", tmp_path / "missing-stage.sock")
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda _args: [{"address": "0xwin1", "workspace": {"id": -66, "name": "special:hotbar"}, "floating": True}],
    )
    monkeypatch.setattr(g.time, "sleep", lambda _s: None)
    monkeypatch.setattr(g, "_is_mmo_hotbar_enabled", lambda: True)
    monkeypatch.setattr(
        g.subprocess,
        "run",
        lambda cmd, **_kw: (subproc_calls.append(list(cmd)) or mock.Mock(returncode=0)),
    )

    sm = g.SwipeDownMinimizer()
    sm._animate_glide_minimize(
        "0xwin1",
        cur_rect=(300, 400, 700, 500),
        orig_rect=(11, 43, 1898, 1146),
        work=(8, 40, 1904, 1140),
        cur_alpha=0.80,
        was_floating=False,
    )
    assert any("awnix-mmo-hotbar" in c[0] and c[1:] == ["send-active", "0xwin1"] for c in subproc_calls)
    # Final batch after moving to special:hotbar MUST restore opacity + full orig geometry and
    # NEVER dispatch `settiled` into special:hotbar (Hyprland 0.45+ immediately ejects special
    # windows back onto the active workspace on `settiled`!).
    assert batches[-1] == [
        "dispatch setprop address:0xwin1 alpha 1.00 lock",
        "dispatch resizewindowpixel exact 1898 1146,address:0xwin1",
        "dispatch movewindowpixel exact 11 43,address:0xwin1",
    ], f"Expected full-size + alpha restore (without settiled) after minimize, got {batches[-1]}"

    # Stage Manager ON: restores orig_rect + alpha 1.00 BEFORE calling _stage_ipc(park)
    batches.clear()
    stage_calls: List[Dict[str, Any]] = []
    fake_sock = tmp_path / "awnix-stage.sock"
    fake_sock.write_text("", encoding="utf-8")
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "cascade")
    monkeypatch.setattr(g, "STAGE_SOCK", fake_sock)
    monkeypatch.setattr(g, "_stage_ipc", lambda p: (stage_calls.append(p), {"ok": True})[1])
    sm._animate_glide_minimize(
        "0xwin2",
        cur_rect=(300, 400, 700, 500),
        orig_rect=(220, 43, 1680, 1140),
        work=(8, 40, 1904, 1140),
        cur_alpha=0.80,
        was_floating=True,
    )
    assert stage_calls == [{"cmd": "park", "addr": "0xwin2"}]
    assert "dispatch resizewindowpixel exact 1680 1140,address:0xwin2" in batches[-1]
    assert "dispatch setprop address:0xwin2 alpha 1.00 lock" in batches[-1]

    # Legacy STAGE_PID file existing must NEVER hijack 3F Down into `awnix-stage toggle`!
    fake_pid = tmp_path / "awnix-stage.pid"
    fake_pid.write_text("99999\n", encoding="utf-8")
    dispatches: List[tuple[str, str]] = []
    monkeypatch.setattr(g, "STAGE_PID", fake_pid)
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(g, "_has_workspace_fullscreen", lambda: False)
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda a: [{"name": "eDP-1", "specialWorkspace": {"id": 0, "name": ""}}]
        if a == ["monitors"]
        else ({"address": "0xapp", "class": "chromium-browser", "workspace": {"id": 2, "name": "2"}} if a == ["activewindow"] else []),
    )
    monkeypatch.setattr(
        g,
        "_resolve_active_user_window",
        lambda prefer_cursor=True: {"address": "0xapp", "class": "chromium-browser", "workspace": {"id": 2, "name": "2"}},
    )
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    g.trigger_swipe(3, 0.0, 140.0)
    assert not any("awnix-stage" in arg and "toggle" in arg for _, arg in dispatches)
    assert any("send-active 0xapp" in arg for _, arg in dispatches)


def test_window_strip_restore_docked_retiles_and_resets_opacity_when_stage_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    ws = _load("awnix_window_strip_restore_mod", "awnix-window-strip")
    batches: List[str] = []
    homes_p = tmp_path / "minimized-homes.json"
    conf_p = tmp_path / "79-min.conf"
    ws.record_minimized_home("0xabc", 2, "chromium-browser", "Browser", homes_path=homes_p, conf_path=conf_p, apply_hypr=False)

    clients = [
        {
            "address": "0xabc",
            "class": "chromium-browser",
            "title": "Browser",
            "mapped": True,
            "floating": True,
            "pinned": False,
            "workspace": {"id": -85, "name": "special:hotbar"},
        }
    ]
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: False)
    monkeypatch.setattr(ws, "_hypr_json", lambda k: clients if k == "clients" else ({"id": 2} if k == "activeworkspace" else []))
    monkeypatch.setattr(ws.subprocess, "run", lambda cmd, **_kw: (batches.append(" ".join(cmd)) or mock.Mock(returncode=0)))
    monkeypatch.setattr(ws, "_notify_waybar_strip", lambda: None)

    n = ws.restore_docked_windows(homes_path=homes_p, conf_path=conf_p)
    assert n == 1
    assert any("dispatch movetoworkspacesilent 2,address:0xabc" in b for b in batches)
    assert any("dispatch setprop address:0xabc alpha 1.00 lock" in b for b in batches)
    assert any("dispatch settiled address:0xabc" in b for b in batches)


def test_hearth_calls_graceful_stage_off_before_stopping_stage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    ad = _load("aither_desktop_hearth_stage_off_mod", "aither-desktop")
    lbin = tmp_path / ".local" / "bin"
    lbin.mkdir(parents=True)
    stage_bin = lbin / "awnix-stage"
    stage_bin.write_text("#!/bin/sh\n", encoding="utf-8")

    calls: List[List[str]] = []
    monkeypatch.setattr(ad, "HOME", tmp_path)
    monkeypatch.setattr(ad.subprocess, "run", lambda cmd, **_kw: (calls.append(list(cmd)) or mock.Mock(returncode=0)))
    ad._graceful_stop_stage(home=tmp_path)
    assert calls == [[str(stage_bin), "off"]]


def test_zen_mode_reserves_bottom_for_active_bottom_dock_and_clears_when_disabled():
    ad = _load("aither_desktop_zen_reserve_mod", "aither-desktop")
    active_zen_cfg = {
        "schema": 1,
        "ui_shell": "aitheros",
        "layout_mode": "zen",
        "bottom_dock_user_enabled": True,
        "modules": {"bottom_dock": True, "mmo_hotbar": False},
    }
    assert ad._should_reserve_bottom(active_zen_cfg) is True
    assert ad.build_monitor_reserved_keyword(active_zen_cfg, monitor_name="eDP-1") == "keyword monitor eDP-1,addreserved,0,56,0,0"

    disabled_zen_cfg = {
        "schema": 1,
        "ui_shell": "aitheros",
        "layout_mode": "zen",
        "bottom_dock_user_disabled": True,
        "modules": {"bottom_dock": False, "mmo_hotbar": False},
    }
    assert ad._should_reserve_bottom(disabled_zen_cfg) is False
    assert ad.build_monitor_reserved_keyword(disabled_zen_cfg, monitor_name="eDP-1") == "keyword monitor eDP-1,addreserved,0,0,0,0"


def test_4f_vertical_swipes_cycle_stage_manager_permanently(monkeypatch: pytest.MonkeyPatch):
    """Anti-regression lock: 4F Swipe Up/Down MUST cycle Stage Manager forward/backward, never Mission Control or toggle."""
    g = _load("awnix_gestures_4f_vertical_sentinel", "awnix-gestures")
    assert g.DEFAULT_CONFIG["swipe_4f_ud_mode"] == "stage_layers"
    stage_cmds: List[Dict[str, Any]] = []
    dispatches: List[tuple[str, str]] = []
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "cascade")
    monkeypatch.setattr(g, "_stage_ipc", lambda p: (stage_cmds.append(p), {"ok": True})[1])
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(g, "_osd", lambda *_a: None)

    g.trigger_swipe(4, 6.0, -120.0)
    g.trigger_swipe(4, -6.0, 120.0)
    assert stage_cmds == [{"cmd": "switch", "dir": 1}, {"cmd": "switch", "dir": -1}]
    assert not dispatches


def test_stage_manager_never_killed_in_hearth_zen_or_manual_hearth_opt_in(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """Permanent regression lock: aither-desktop's 10s reconciler must NEVER kill/reset awnix-stage
    in Zen Mode (even when ui_shell=='hearth') OR after explicit user opt-in in Hearth Command Mode.
    """
    import json

    ad = _load("aither_desktop_stage_hearth_zen_mod", "aither-desktop")
    st = _load("awnix_stage_hearth_zen_mod", "awnix-stage")
    monkeypatch.delenv("AWKIT_UNIFIED_SHELL", raising=False)

    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    sysd_dir = tmp_path / ".config" / "systemd" / "user"
    sysd_dir.mkdir(parents=True)
    (sysd_dir / "awnix-stage.service").write_text("[Unit]\nDescription=stage\n", encoding="utf-8")

    lm_path = cfg_dir / "layout-mode.json"
    desk_path = cfg_dir / "desktop.json"
    monkeypatch.setattr(ad, "HOME", tmp_path)
    monkeypatch.setattr(ad, "CFG_DIR", cfg_dir)
    monkeypatch.setattr(ad, "WAYBAR_DIR", tmp_path / ".config" / "waybar")
    monkeypatch.setattr(ad, "THEME_DIR", cfg_dir / "theme")

    # 1. awnix-stage: manual activation in Hearth Command sets hearth_opt_in=True; tile clears it
    monkeypatch.setattr(st, "STATE_FILE", lm_path)
    monkeypatch.setattr(st, "STAGE_CFG_FILE", cfg_dir / "stage-manager.json")
    monkeypatch.setattr(st, "_active_ui_shell", lambda: "hearth")
    monkeypatch.setattr(st, "_is_zen_desktop", lambda: False)
    staged_calls: List[bool] = []
    monkeypatch.setattr(st, "stage_workspace", lambda *a, **k: staged_calls.append(True) or {"ok": True})

    # Clean Hearth Command without opt-in does NOT auto-activate
    assert st.maybe_auto_activate_stage() is False
    assert not staged_calls

    # Hearth + Zen DOES auto-activate
    monkeypatch.setattr(st, "_is_zen_desktop", lambda: True)
    assert st.maybe_auto_activate_stage() is True
    assert len(staged_calls) == 1

    # Explicit manual Stage Manager ON in Hearth Command records hearth_opt_in=True
    monkeypatch.setattr(st, "_is_zen_desktop", lambda: False)
    st.save_layout_mode("cascade", manual=True)
    saved = json.loads(lm_path.read_text(encoding="utf-8"))
    assert saved.get("mode") == "cascade" and saved.get("hearth_opt_in") is True
    assert ad._stage_hearth_opt_in(tmp_path) is True
    assert st.maybe_auto_activate_stage() is True

    # 2. aither-desktop reconcile_modules keeps awnix-stage alive in Hearth Command once opted in
    run_calls: List[List[str]] = []
    killed: List[str] = []

    def fake_run(cmd, **_kw):
        cmd_l = list(cmd)
        run_calls.append(cmd_l)
        if len(cmd_l) >= 4 and cmd_l[:3] == ["systemctl", "--user", "is-active"]:
            units = cmd_l[3:]
            out = "\n".join("active" if u == "awnix-stage.service" else "inactive" for u in units) + "\n"
            return mock.Mock(returncode=0, stdout=out)
        return mock.Mock(returncode=0, stdout="")

    monkeypatch.setattr(ad.shutil, "which", lambda c: f"/usr/bin/{c}" if c in ("systemctl", "hyprctl", "pkill") else None)
    monkeypatch.setattr(ad.subprocess, "run", fake_run)
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda pat, **_kw: (killed.append(pat) or []))
    monkeypatch.setattr(ad, "_enforce_fairy_pins", lambda: 0)
    monkeypatch.setattr(ad, "_close_embed_taskbar_windows", lambda env=None: None)
    monkeypatch.setattr(ad, "apply_monitor_reserved_for_cfg", lambda *_a, **_k: None)

    hearth_cmd_cfg = {
        "schema": 2,
        "ui_shell": "hearth",
        "layout_mode": "command",
        "top_bar_mode": "single",
        "modules": {"canvas": False, "mmo_hotbar": False, "left_rail": False, "right_rail": False, "bottom_dock": False, "gestures": True, "port9001": True, "fairy_pin": True},
        "theme": {"preset": "hearth", **ad.PRESETS["hearth"]},
    }
    res = ad.reconcile_modules(hearth_cmd_cfg, cfg_dir=cfg_dir, skip_waybar_sync=True, skip_monitor_reserved=True)
    assert res["stage"] is True
    assert not any("awnix-stage" in p for p in killed)
    stop_cmds = [c for c in run_calls if c[:3] == ["systemctl", "--user", "stop"]]
    assert not any("awnix-stage.service" in c for c in stop_cmds)

    # 3. _clear_stage_hearth_opt_in (called when deliberately switching into Hearth) restores clean Hearth default
    ad._clear_stage_hearth_opt_in(tmp_path)
    assert ad._stage_hearth_opt_in(tmp_path) is False
    st.save_layout_mode("tile", manual=True)
    assert "hearth_opt_in" not in json.loads(lm_path.read_text(encoding="utf-8"))

    # 4. _restart_live_theme_surfaces must NOT stop/kill awnix-stage in Zen Mode (even when ui_shell=='hearth')
    desk_path.write_text(json.dumps({"ui_shell": "hearth", "layout_mode": "zen"}), encoding="utf-8")
    run_calls.clear()
    killed.clear()
    monkeypatch.setattr(ad, "_reload_waybar_smooth", lambda **_kw: None)
    ad._restart_live_theme_surfaces(tmp_path / ".local" / "bin", ui_shell="hearth", is_zen=True, home=tmp_path)
    assert not any("awnix-stage" in p for p in killed)
    assert not any("awnix-stage.service" in c for c in run_calls)


def test_awnix_stage_off_never_spawns_daemon_when_offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """`awnix-stage off` (including AWNIX_STAGE_SUSPEND=1 from aither-desktop) must NEVER start awnix-stage.service just to stop it."""
    st = _load("awnix_stage_off_no_spawn_mod", "awnix-stage")
    lm_path = tmp_path / "layout-mode.json"
    lm_path.write_text('{"mode": "cascade", "manual": true}', encoding="utf-8")
    monkeypatch.setattr(st, "STATE_FILE", lm_path)
    monkeypatch.setenv("AWNIX_STAGE_SUSPEND", "1")

    spawned: List[bool] = []
    restored: List[bool] = []
    monkeypatch.setattr(st, "_ensure_daemon_running", lambda: (spawned.append(True) or True))
    monkeypatch.setattr(st, "send_ipc", lambda *_a, **_k: None)
    monkeypatch.setattr(st, "restore_all_staged_windows", lambda *, retile=True: (restored.append(retile) or {"ok": True, "restored": 0}))

    rc = st.main(["awnix-stage", "off"])
    assert rc == 0
    assert not spawned, "awnix-stage off must NEVER spawn awnix-stage.service when daemon is offline"
    assert restored == [True]
    assert '"mode": "cascade"' in lm_path.read_text(encoding="utf-8")



