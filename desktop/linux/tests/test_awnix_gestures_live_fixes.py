"""Headless unit tests locking all 5 live gesture, layout-mode, scrubber daemon, and mako OSD fixes."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))


def _load_script(name: str, rel: str):
    path = LINUX_DIR / rel
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. awnix-layout-mode: lone-tiled 3F Up edge-to-edge (mode 2) + desktop.json sync
# ---------------------------------------------------------------------------


def test_layout_mode_lone_tiled_fullscreen_uses_mode_2_while_floating_and_multi_keep_mode_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lm = _load_script("awnix_layout_mode_live_fixes", "awnix-layout-mode")

    lone_tiled = {
        "address": "0xtiled1",
        "class": "foot",
        "title": "Shell",
        "floating": False,
        "mapped": True,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
        "workspace": {"id": 2, "name": "2"},
    }
    floating_win = {**lone_tiled, "address": "0xfloat1", "floating": True}
    second_win = {**lone_tiled, "address": "0xother2", "class": "chromium-browser"}

    # 1a. Pure planner invariants:
    plan_lone = lm.plan_fullscreen_isolate(lone_tiled, [lone_tiled], [{"id": 2, "windows": 1}])
    assert plan_lone["action"] == "fullscreen_isolate"
    assert "dispatch fullscreen 1" in plan_lone["cmds"]
    assert plan_lone["fullscreen_mode"] == 2
    assert plan_lone["moved"] == []

    plan_float = lm.plan_fullscreen_isolate(floating_win, [floating_win], [{"id": 2, "windows": 1}])
    assert plan_float["action"] == "fullscreen_isolate"
    assert "dispatch fullscreen 1" in plan_float["cmds"]
    assert plan_float["fullscreen_mode"] == 1

    plan_multi = lm.plan_fullscreen_isolate(lone_tiled, [lone_tiled, second_win], [{"id": 2, "windows": 2}])
    assert plan_multi["action"] == "fullscreen_isolate"
    assert plan_multi["moved"] == ["0xother2"]
    assert plan_multi["fullscreen_mode"] == 1

    # 1b. apply_fullscreen_isolate on lone tiled window dispatches fullscreenstate 2 0 (both initial & 60ms retry) + Edge-to-Edge OSD
    batches: List[List[str]] = []
    osds: List[Tuple[str, ...]] = []
    monkeypatch.setattr(
        lm,
        "hypr_json",
        lambda cmd: (
            dict(lone_tiled)
            if cmd == ["activewindow"]
            else {"id": 2, "name": "2"}
            if cmd == ["activeworkspace"]
            else [{"id": 2, "windows": 1}]
            if cmd == ["workspaces"]
            else [dict(lone_tiled)]
            if cmd == ["clients"]
            else []
        ),
    )
    monkeypatch.setattr(lm, "hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(lm, "_touch_self", lambda: None)
    monkeypatch.setattr(lm, "_osd", lambda *a: osds.append(a))
    monkeypatch.setattr(lm.time, "sleep", lambda _s: None)

    res = lm.apply_fullscreen_isolate(target_addr="0xtiled1")
    assert res["fullscreen_mode"] == 2
    assert len(batches) == 2  # initial dispatch + 60ms dropped-fullscreen retry
    assert "dispatch fullscreenstate 2 0" in batches[0]
    assert "dispatch fullscreenstate 2 0" in batches[1]
    assert any("Edge-to-Edge" in str(o[0]) for o in osds), f"Expected Edge-to-Edge OSD, got {osds}"

    # 1c. Multi-window tiled isolation still dispatches fullscreenstate 1 0
    batches.clear()
    osds.clear()
    monkeypatch.setattr(
        lm,
        "hypr_json",
        lambda cmd: (
            dict(lone_tiled)
            if cmd == ["activewindow"]
            else {"id": 2, "name": "2"}
            if cmd == ["activeworkspace"]
            else [{"id": 2, "windows": 2}]
            if cmd == ["workspaces"]
            else [dict(lone_tiled), dict(second_win)]
            if cmd == ["clients"]
            else []
        ),
    )
    res_m = lm.apply_fullscreen_isolate(target_addr="0xtiled1")
    assert res_m["fullscreen_mode"] == 1
    assert "dispatch fullscreenstate 1 0" in batches[0]
    assert "dispatch fullscreenstate 1 0" in batches[1]
    assert any("Isolated" in str(o[0]) for o in osds)


def test_layout_mode_save_mode_syncs_desktop_json_and_preserves_tmp_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lm = _load_script("awnix_layout_mode_sync_test", "awnix-layout-mode")

    # Case A: When STATE_FILE == _DEFAULT_STATE_FILE, desktop.json is atomically updated preserving all other keys
    cfg_dir = tmp_path / "live_cfg"
    cfg_dir.mkdir(parents=True)
    state_p = cfg_dir / "layout-mode.json"
    desktop_p = cfg_dir / "desktop.json"
    desktop_p.write_text(
        json.dumps({"preset": "aitherium-obsidian", "layout_mode": "cascade", "top_bar_mode": "single"}) + "\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(lm, "STATE_FILE", state_p)
    monkeypatch.setattr(lm, "_DEFAULT_STATE_FILE", state_p)
    lm._save_mode("tile")

    assert json.loads(state_p.read_text(encoding="utf-8"))["mode"] == "tile"
    d_after = json.loads(desktop_p.read_text(encoding="utf-8"))
    assert d_after["layout_mode"] == "tile"
    assert d_after["preset"] == "aitherium-obsidian"
    assert d_after["top_bar_mode"] == "single"

    # Case B: When STATE_FILE != _DEFAULT_STATE_FILE (standard test isolation), desktop.json is NOT touched
    iso_dir = tmp_path / "iso_cfg"
    iso_dir.mkdir(parents=True)
    iso_state = iso_dir / "layout-mode.json"
    iso_desktop = iso_dir / "desktop.json"
    iso_desktop.write_text(json.dumps({"layout_mode": "cascade"}), encoding="utf-8")
    monkeypatch.setattr(lm, "STATE_FILE", iso_state)
    # _DEFAULT_STATE_FILE still points to state_p != iso_state
    lm._save_mode("zen")
    assert json.loads(iso_state.read_text(encoding="utf-8"))["mode"] == "zen"
    assert json.loads(iso_desktop.read_text(encoding="utf-8"))["layout_mode"] == "cascade"
    assert json.loads(desktop_p.read_text(encoding="utf-8"))["layout_mode"] == "tile"


# ---------------------------------------------------------------------------
# 2. awnix-desktop-scrubber.service + awnix-fleet-checkin wiring & live gesture keywords
# ---------------------------------------------------------------------------


def test_desktop_scrubber_unit_and_fleet_checkin_wiring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    unit_path = LINUX_DIR / "awnix-desktop-scrubber.service"
    assert unit_path.is_file(), "Missing desktop/linux/awnix-desktop-scrubber.service"
    raw_bytes = unit_path.read_bytes()
    assert b"\r\n" not in raw_bytes, "CRLF in awnix-desktop-scrubber.service"
    txt = raw_bytes.decode("utf-8")
    for expected in (
        "ConditionUser=!root",
        "After=graphical-session.target",
        "exit 77",
        "ExecStart=%h/.local/bin/awnix-desktop-scrubber daemon",
        "Restart=always",
        "RestartPreventExitStatus=77",
        "RestartSec=2",
        "Environment=MALLOC_ARENA_MAX=2",
        "Environment=PYTHONUNBUFFERED=1",
        "Environment=GDK_DISABLE=vulkan",
        "Environment=GSK_RENDERER=cairo",
        "WantedBy=default.target",
    ):
        assert expected in txt, f"Missing {expected!r} in awnix-desktop-scrubber.service"

    fc = _load_script("awnix_fleet_checkin_live_fixes", "awnix-fleet-checkin")
    assert "awnix-desktop-scrubber.service" in fc.SYSTEMD_USER_FILES
    assert "awnix-desktop-scrubber.service" in fc.COMPUTE_EXCLUDED_USER_UNITS

    trig_map = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert "awnix-desktop-scrubber.service" in trig_map
    assert trig_map["awnix-desktop-scrubber.service"] == frozenset({
        "awnix-desktop-scrubber",
        "awnix-desktop-scrubber.service",
        "awnix_wm.py",
        "awnix_app_icons.py",
        "awnix_theme_loader.py",
        "shell-contract",
    })

    # Desktop host with Wayland socket enables & starts awnix-desktop-scrubber.service
    unit_dir = tmp_path / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "awnix-desktop-scrubber.service").write_text(txt, encoding="utf-8")
    rt_dir = tmp_path / "rt"
    rt_dir.mkdir(parents=True)
    (rt_dir / "wayland-1").write_text("", encoding="utf-8")

    calls: List[List[str]] = []

    def _fake_run(argv: List[str], timeout: int = 10, env: Any = None) -> Tuple[int, str, str]:
        calls.append(list(argv))
        if argv[:3] == ["systemctl", "--user", "is-enabled"]:
            return (1, "disabled\n", "")
        if argv[:3] == ["systemctl", "--user", "is-active"]:
            return (3, "inactive\n", "")
        return (0, "", "")

    monkeypatch.setattr(fc, "_is_wsl_kernel", lambda: False)
    res_desk = fc.ensure_desktop_scrubber_service(
        tmp_path,
        dry_run=False,
        manage_services=True,
        role="desktop",
        run_cmd=_fake_run,
        systemd_env={"XDG_RUNTIME_DIR": str(rt_dir), "WAYLAND_DISPLAY": "wayland-1"},
    )
    assert res_desk["ok"] is True and res_desk["changed"] is True and res_desk["status"] == "started"
    assert ["systemctl", "--user", "enable", "--now", "awnix-desktop-scrubber.service"] in calls

    # Compute & WSL hosts skip cleanly without failing
    res_comp = fc.ensure_desktop_scrubber_service(
        tmp_path, dry_run=False, manage_services=True, role="compute", run_cmd=_fake_run
    )
    assert res_comp["ok"] is True and res_comp["changed"] is False and res_comp["status"] == "skipped_compute_role"

    monkeypatch.setattr(fc, "_is_wsl_kernel", lambda: True)
    res_wsl = fc.ensure_desktop_scrubber_service(
        tmp_path, dry_run=False, manage_services=True, role="desktop", run_cmd=_fake_run
    )
    assert res_wsl["ok"] is True and res_wsl["changed"] is False and res_wsl["status"] == "skipped_non_desktop_host"

    # apply_hypr_gesture_keywords live-applies tuned values when Hyprland signature is present
    hy_calls: List[List[str]] = []
    ok_hy = fc.apply_hypr_gesture_keywords(
        {"HYPRLAND_INSTANCE_SIGNATURE": "fake-sig"},
        run_cmd=lambda argv, timeout=8, env=None: hy_calls.append(list(argv)) or (0, "ok", ""),
        dry_run=False,
    )
    assert ok_hy is True
    assert len(hy_calls) == 1 and hy_calls[0][0:2] == ["hyprctl", "--batch"]
    batch_str = hy_calls[0][2]
    for tok in (
        "workspace_swipe_distance 240",
        "workspace_swipe_min_speed_to_force 12",
        "workspace_swipe_cancel_ratio 0.25",
        "workspace_swipe_forever true",
    ):
        assert tok in batch_str
    # Without signature or in dry_run -> safe no-op
    assert fc.apply_hypr_gesture_keywords({}, run_cmd=lambda *a, **k: (0, "", ""), dry_run=False) is False
    assert fc.apply_hypr_gesture_keywords({"HYPRLAND_INSTANCE_SIGNATURE": "s"}, run_cmd=lambda *a, **k: (0, "", ""), dry_run=True) is False


# ---------------------------------------------------------------------------
# 3. awnix-user.conf smooth responsive 3F horizontal workspace swipe tuning
# ---------------------------------------------------------------------------


def test_awnix_user_conf_smooth_3f_gesture_tuning() -> None:
    conf_p = LINUX_DIR / "awnix-user.conf"
    raw = conf_p.read_bytes()
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    m = re.search(r"# BEGIN AWNIX GESTURES(.*?)# END AWNIX GESTURES", text, flags=re.S)
    assert m is not None, "Missing AWNIX GESTURES block in awnix-user.conf"
    block = m.group(1)
    for line in (
        "workspace_swipe = true",
        "workspace_swipe_fingers = 3",
        "workspace_swipe_distance = 240",
        "workspace_swipe_invert = false",
        "workspace_swipe_min_speed_to_force = 12",
        "workspace_swipe_cancel_ratio = 0.25",
        "workspace_swipe_create_new = true",
        "workspace_swipe_forever = true",
        "workspace_swipe_use_r = true",
    ):
        assert line in block, f"Expected {line!r} in awnix-user.conf gestures block"


# ---------------------------------------------------------------------------
# 4. awnix-gestures: tightened diagonal filter, systemd-first scrubber auto-start, stale mod self-heal
# ---------------------------------------------------------------------------


def test_gestures_diagonal_defaults_scrubber_systemd_start_and_stale_mod_self_heal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    g = _load_script("awnix_gestures_live_fixes", "awnix-gestures")

    # 4a. Tightened diagonal guard: (30, 29) still True; crisp 48px diagonal (36, 32) is now False!
    assert g.is_ambiguous_short_diagonal(30.0, 29.0) is True
    assert g.is_ambiguous_short_diagonal(36.0, 32.0) is False  # dist=48.17 >= 46.0
    assert g.is_ambiguous_short_diagonal(35.0, 30.0) is False  # ratio=1.167 >= 1.14
    assert g.is_ambiguous_short_diagonal(42.0, 4.0) is False

    # 4b. _scrubber_ipc(..., auto_start=True) prefers systemctl --user start when unit exists and polls 30x 0.03s
    fake_home = tmp_path / "home"
    unit_dir = fake_home / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "awnix-desktop-scrubber.service").write_text("[Unit]\n", encoding="utf-8")
    monkeypatch.setattr(g.Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(g, "SCRUBBER_SOCK", tmp_path / "missing-scrubber.sock")

    run_calls: List[List[str]] = []
    popen_calls: List[List[str]] = []
    sleeps: List[float] = []

    class _FakeCompleted:
        def __init__(self, rc: int) -> None:
            self.returncode = rc

    monkeypatch.setattr(
        g.subprocess,
        "run",
        lambda argv, **kw: run_calls.append(list(argv)) or _FakeCompleted(0),
    )
    monkeypatch.setattr(
        g.subprocess,
        "Popen",
        lambda argv, **kw: popen_calls.append(list(argv)) or object(),
    )
    monkeypatch.setattr(g.time, "sleep", lambda s: sleeps.append(float(s)))

    res = g._scrubber_ipc({"cmd": "open"}, auto_start=True)
    assert res is None
    assert run_calls == [["systemctl", "--user", "start", "awnix-desktop-scrubber.service"]]
    assert not popen_calls, "Should not Popen when systemd start succeeded"
    assert len(sleeps) == 30 and all(abs(s - 0.03) < 1e-6 for s in sleeps)

    # Fallback to Popen when systemctl start fails
    run_calls.clear()
    sleeps.clear()
    monkeypatch.setattr(
        g.subprocess,
        "run",
        lambda argv, **kw: run_calls.append(list(argv)) or _FakeCompleted(1),
    )
    g._scrubber_ipc({"cmd": "open"}, auto_start=True)
    assert len(popen_calls) == 1 and popen_calls[0][-1] == "daemon"
    assert len(sleeps) == 30

    # 4c. Self-heal stale (>3.0s) awnix-super.state & awnix-shift.state when kernel evdev reports False
    sup_p = tmp_path / "awnix-super.state"
    shf_p = tmp_path / "awnix-shift.state"
    sup_p.write_text("1", encoding="utf-8")
    shf_p.write_text("1", encoding="utf-8")
    old_ts = time.time() - 10.0
    os.utime(sup_p, (old_ts, old_ts))
    os.utime(shf_p, (old_ts, old_ts))

    monkeypatch.setattr(g, "SUPER_STATE_FILE", sup_p)
    monkeypatch.setattr(g, "SHIFT_STATE_FILE", shf_p)
    monkeypatch.setattr(g, "_evdev_keys_held", lambda _codes: False)

    assert g._is_super_held() is False
    assert sup_p.read_text(encoding="utf-8").strip() == "0"
    assert g._is_shift_held() is False
    assert shf_p.read_text(encoding="utf-8").strip() == "0"

    # Fresh (<3.0s) state file is NOT prematurely overwritten
    sup_p.write_text("1", encoding="utf-8")
    assert g._is_super_held() is False
    assert sup_p.read_text(encoding="utf-8").strip() == "1"


# ---------------------------------------------------------------------------
# 5. aither-desktop: mako fairy-active allows awnix-gesture & AitherLayout OSDs
# ---------------------------------------------------------------------------


def test_aither_desktop_mako_conf_shows_gesture_and_layout_osds_in_fairy_mode() -> None:
    ad = _load_script("aither_desktop_mako_live_fixes", "aither-desktop")
    conf = ad.render_mako_conf({
        "preset": "aitherium-obsidian",
        "bg_surface": "#0c0e13",
        "fg": "#f1f5f9",
        "accent": "#38bdf8",
    })
    assert "\r\n" not in conf
    idx_fairy = conf.find("[mode=fairy-active]\ninvisible=1")
    idx_rec = conf.find("[mode=fairy-active app-name=awnix-record]\ninvisible=0")
    idx_gest = conf.find("[mode=fairy-active app-name=awnix-gesture]\ninvisible=0")
    idx_lay = conf.find("[mode=fairy-active app-name=AitherLayout]\ninvisible=0")
    assert idx_fairy != -1
    assert idx_rec > idx_fairy
    assert idx_gest > idx_rec
    assert idx_lay > idx_gest
