"""Fast mode switching, UprizeOS isolation, Zen overlay gate, and batched systemctl tests."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import signal
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
AITHER_DESKTOP = LINUX_DIR / "aither-desktop"
BARS_SYNC = LINUX_DIR / "awnix-bars-sync"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _make_fake_proc(tmp_path: Path, pid_argvs: Dict[int, List[str]]) -> Path:
    proc = tmp_path / "proc"
    proc.mkdir(parents=True, exist_ok=True)
    for pid, argv in pid_argvs.items():
        pdir = proc / str(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "cmdline").write_bytes(b"\x00".join(a.encode("utf-8") for a in argv) + b"\x00")
    return proc


# ── 1. Process matching & multi-PID kill (awnix-mmo-hotbar --adaptive & awnix-stage) ──

def test_hotbar_adaptive_pattern_and_multi_pid_kill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ad = _load_mod("ad_fast_proc_test", AITHER_DESKTOP)

    # Regex pattern itself matches both plain and --adaptive invocations
    pat = r"awnix-mmo-hotbar(?:\s|$)"
    assert re.search(pat, "python3 /usr/local/bin/awnix-mmo-hotbar")
    assert re.search(pat, "python3 /usr/local/bin/awnix-mmo-hotbar --adaptive")
    assert ad._parse_daemon_pattern(pat) == ("awnix-mmo-hotbar", ())
    assert ad._parse_daemon_pattern(r"awnix-stage(?:\s|$)") == ("awnix-stage", ())

    fake_proc = _make_fake_proc(
        tmp_path,
        {
            21001: ["python3", "/usr/local/bin/awnix-mmo-hotbar"],
            21002: ["python3", "/usr/local/bin/awnix-mmo-hotbar", "--adaptive"],
            21003: ["python3", "/usr/local/bin/awnix-mmo-hotbar", "--status"],  # one-shot -> must ignore
            21004: ["bash", "-lc", "echo awnix-mmo-hotbar --adaptive"],         # wrapper -> must ignore
            21005: ["python3", "-m", "pytest", "test_hotbar.py"],               # pytest -> must ignore
            21006: ["python3", "/usr/local/bin/awnix-stage", "daemon"],
            21007: ["python3", "/usr/local/bin/awnix-stage", "status"],         # one-shot -> must ignore
        },
    )

    hb_pids = ad._proc_running_pids(pat, proc_root=fake_proc)
    assert hb_pids == [21001, 21002]

    stage_pids = ad._proc_running_pids(r"awnix-stage(?:\s|$)", proc_root=fake_proc)
    assert stage_pids == [21006]

    killed: List[tuple[int, int]] = []
    monkeypatch.setattr(ad.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    res = ad._kill_matching_procs(pat, proc_root=fake_proc)
    assert res == [21001, 21002]
    assert killed == [(21001, signal.SIGTERM), (21002, signal.SIGTERM)]


# ── 2. mmo_hotbar ONLY in AitherOS Pro; stopped/killed in UprizeOS, Hearth & Zen ──────

@pytest.mark.parametrize(
    "ui_shell,layout_mode,expect_hotbar,expect_rails,expect_stage",
    [
        ("aitheros", "command", True, True, True),
        ("uprizeos", "command", False, False, True),
        ("hearth", "command", False, False, False),
        ("aitheros", "zen", False, False, True),
        ("uprizeos", "zen", False, False, True),
        ("hearth", "zen", False, False, True),
    ],
)
def test_reconcile_modules_mode_matrix_and_batched_systemctl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ui_shell: str,
    layout_mode: str,
    expect_hotbar: bool,
    expect_rails: bool,
    expect_stage: bool,
):
    ad = _load_mod("ad_fast_reconcile_test", AITHER_DESKTOP)
    monkeypatch.delenv("AWKIT_UNIFIED_SHELL", raising=False)

    fake_home = tmp_path
    lbin = fake_home / ".local" / "bin"
    lbin.mkdir(parents=True)
    for b in ("awnix-mmo-hotbar", "awnix-shell-mode", "awnix-hearth-desktop", "awnix-uprize-desktop"):
        (lbin / b).write_text("#!/bin/sh\n", encoding="utf-8")
    sysd_dir = fake_home / ".config" / "systemd" / "user"
    sysd_dir.mkdir(parents=True)
    (sysd_dir / "awnix-stage.service").write_text("[Unit]\nDescription=stage\n", encoding="utf-8")

    monkeypatch.setattr(ad, "HOME", fake_home)
    monkeypatch.setattr(ad, "CFG_DIR", fake_home / ".config" / "awnix")
    monkeypatch.setattr(ad, "WAYBAR_DIR", fake_home / ".config" / "waybar")
    monkeypatch.setattr(ad, "THEME_DIR", fake_home / ".config" / "awnix" / "theme")

    # Simulate ALL units initially active so unwanted ones must be stopped in ONE batch
    initial_active = {
        "awnix-waybar-top.service": True,
        "awnix-taskbar-top.service": True,
        "awnix-desktop-canvas.service": True,
        "awnix-uprize-desktop.service": True,
        "awnix-hearth-desktop.service": True,
        "awnix-agent-port9001.service": True,
        "awnix-gestures.service": True,
        "awnix-mmo-hotbar.service": True,
        "awnix-right-handle.service": True,
        "awnix-stage.service": not expect_stage,  # active when it should stop; inactive when it should start
    }

    run_calls: List[List[str]] = []

    def fake_run(cmd, **_kwargs):
        cmd_l = list(cmd)
        run_calls.append(cmd_l)
        if len(cmd_l) >= 4 and cmd_l[:3] == ["systemctl", "--user", "is-active"]:
            units = cmd_l[3:]
            out = "\n".join("active" if initial_active.get(u, False) else "inactive" for u in units) + "\n"
            return mock.Mock(returncode=0, stdout=out)
        return mock.Mock(returncode=0, stdout="")

    killed_patterns: List[str] = []
    spawned: List[List[str]] = []

    def fake_proc_running(pat: str):
        if "awnix-mmo-hotbar" in pat:
            return 8888
        if "--left-rail" in pat and any("--left-rail" in cmd for cmd in spawned):
            return 8889
        if "--right-handle" in pat and any("--right-handle" in cmd for cmd in spawned):
            return 8890
        return None

    monkeypatch.setattr(ad.shutil, "which", lambda c: f"/usr/bin/{c}" if c in ("systemctl", "hyprctl", "pkill") else None)
    monkeypatch.setattr(ad.subprocess, "run", fake_run)
    monkeypatch.setattr(ad, "focused_monitor_name", lambda _env=None: "eDP-1")
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda pat, **_kw: (killed_patterns.append(pat) or [9999]))
    monkeypatch.setattr(ad, "_ensure_spawn", lambda cmd, _log: spawned.append(list(cmd)))
    monkeypatch.setattr(ad, "_ensure_hotbar_running_healthy", lambda _pid: 7777)
    monkeypatch.setattr(ad, "_proc_running", fake_proc_running)
    monkeypatch.setattr(ad, "_enforce_fairy_pins", lambda: 0)
    monkeypatch.setattr(ad, "_close_embed_taskbar_windows", lambda env=None: None)

    cfg = {
        "schema": 1,
        "ui_shell": ui_shell,
        "layout_mode": layout_mode,
        "top_bar_mode": "single",
        "modules": {
            "canvas": True,
            "mmo_hotbar": True,
            "left_rail": True,
            "right_rail": True,
            "bottom_dock": False,
            "gestures": True,
            "port9001": True,
            "fairy_pin": True,
        },
        "theme": {"preset": "aitherium-obsidian", **ad.PRESETS["aitherium-obsidian"]},
    }

    st = ad.reconcile_modules(cfg, cfg_dir=fake_home / ".config" / "awnix", skip_waybar_sync=True)

    assert st["mmo_hotbar"] is expect_hotbar
    assert st["left_rail"] is expect_rails
    assert st["stage"] is expect_stage

    # Verify batched systemctl: at most 1 is-active, at most 1 stop --no-block, at most 1 start --no-block
    is_active_calls = [c for c in run_calls if c[:3] == ["systemctl", "--user", "is-active"]]
    stop_calls = [c for c in run_calls if c[:3] == ["systemctl", "--user", "stop"]]
    start_calls = [c for c in run_calls if c[:3] == ["systemctl", "--user", "start"]]
    assert len(is_active_calls) == 1, f"Expected 1 batched is-active call, got {is_active_calls}"
    assert len(stop_calls) <= 1, f"Expected <=1 batched stop call, got {stop_calls}"
    assert len(start_calls) <= 1, f"Expected <=1 batched start call, got {start_calls}"

    if stop_calls:
        assert "--no-block" in stop_calls[0]
    if start_calls:
        assert "--no-block" in start_calls[0]

    stopped_units = set(stop_calls[0][4:]) if stop_calls else set()
    started_units = set(start_calls[0][4:]) if start_calls else set()

    if expect_hotbar:
        assert "awnix-mmo-hotbar.service" not in stopped_units
        assert not any("awnix-mmo-hotbar" in p for p in killed_patterns)
    else:
        assert "awnix-mmo-hotbar.service" in stopped_units
        assert any("awnix-mmo-hotbar" in p for p in killed_patterns)

    if expect_stage:
        assert "awnix-stage.service" in started_units
        assert "awnix-stage.service" not in stopped_units
    else:
        assert "awnix-stage.service" in stopped_units
        assert any("awnix-stage" in p for p in killed_patterns)


def test_awnix_bars_sync_uprizeos_stops_hotbar_and_zen_hearth_stop_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bs = _load_mod("bs_fast_test", BARS_SYNC)
    lbin = tmp_path / ".local" / "bin"
    lbin.mkdir(parents=True)
    (lbin / "awnix-hearth-desktop").write_text("#!/bin/sh\n", encoding="utf-8")
    (lbin / "awnix-uprize-desktop").write_text("#!/bin/sh\n", encoding="utf-8")

    run_calls: List[List[str]] = []
    killed_pats: List[str] = []

    monkeypatch.setattr(bs.shutil, "which", lambda c: f"/usr/bin/{c}" if c in ("systemctl", "pkill", "hyprctl") else None)
    monkeypatch.setattr(bs.subprocess, "run", lambda argv, **_kw: run_calls.append(list(argv)))
    monkeypatch.setattr(bs, "_clear_bottom_reserve", lambda monitor_name=None: None)
    monkeypatch.setattr(bs, "_terminate_stray_processes", lambda pats: (killed_pats.extend(pats) or []))

    # UprizeOS: stops mmo-hotbar + rails, clears bottom reserve, starts uprize desktop + waybar in ONE batched start
    up_actions = bs.sync_boot_surfaces(
        {"ui_shell": "uprizeos", "is_zen": False, "top_bar_mode": "single", "canvas_enabled": True, "brand": "UprizeOS"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-mmo-hotbar.service" in up_actions["stopped_units"]
    assert "awnix-right-handle.service" in up_actions["stopped_units"]
    assert "awnix-stage.service" not in up_actions["stopped_units"]
    assert "awnix-mmo-hotbar" in killed_pats
    assert "awnix-shell-mode --left-rail" in killed_pats
    assert up_actions["cleared_bottom_reserve"] is True
    assert "awnix-uprize-desktop.service" in up_actions["started_units"]

    stop_cmds = [c for c in run_calls if c[:3] == ["systemctl", "--user", "stop"]]
    start_cmds = [c for c in run_calls if c[:3] == ["systemctl", "--user", "start"]]
    assert len(stop_cmds) == 1 and "--no-block" in stop_cmds[0]
    assert len(start_cmds) == 1 and "--no-block" in start_cmds[0]
    assert "awnix-waybar-top.service" in start_cmds[0]
    assert "awnix-uprize-desktop.service" in start_cmds[0]

    # In unified single-bar mode, Hearth keeps awnix-stage.service alive to power the native
    # left Stage-Extended Top Bar (suspending Stage layout via `awnix-stage off` without killing the bar).
    killed_pats.clear()
    hearth_act = bs.sync_boot_surfaces(
        {"ui_shell": "hearth", "is_zen": False, "top_bar_mode": "single", "canvas_enabled": True, "brand": "Hearth"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-stage.service" not in hearth_act["stopped_units"]
    assert "awnix-stage.service" in hearth_act["started_units"]
    assert "awnix-mmo-hotbar.service" in hearth_act["stopped_units"]
    assert "awnix-stage" not in killed_pats
    assert "awnix-mmo-hotbar" in killed_pats

    killed_pats.clear()
    zen_act = bs.sync_boot_surfaces(
        {"ui_shell": "aitheros", "is_zen": True, "top_bar_mode": "single", "canvas_enabled": True, "brand": "AitherOS"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-stage.service" not in zen_act["stopped_units"]
    assert "awnix-stage" not in killed_pats
    assert "awnix-mmo-hotbar.service" in zen_act["stopped_units"]
    assert "awnix-mmo-hotbar" in killed_pats
    # Zen Mode on AitherOS keeps bottom AitherOS taskbar alive across reboots unless explicitly disabled!
    assert "awnix-shell-mode --bottom-dock" not in killed_pats
    assert zen_act["cleared_bottom_reserve"] is False

    killed_pats.clear()
    zen_disabled_act = bs.sync_boot_surfaces(
        {
            "ui_shell": "aitheros",
            "is_zen": True,
            "top_bar_mode": "single",
            "canvas_enabled": True,
            "brand": "AitherOS",
            "bottom_dock_user_disabled": True,
        },
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-shell-mode --bottom-dock" in killed_pats
    assert zen_disabled_act["cleared_bottom_reserve"] is True

    # Zen Mode on Hearth MUST ALSO keep awnix-stage.service alive (never murder Stage Manager on boot/reconcile!)
    killed_pats.clear()
    hearth_zen_act = bs.sync_boot_surfaces(
        {"ui_shell": "hearth", "is_zen": True, "top_bar_mode": "single", "canvas_enabled": True, "brand": "Hearth"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-stage.service" not in hearth_zen_act["stopped_units"]
    assert "awnix-stage" not in killed_pats
    assert "awnix-hearth-desktop.service" in hearth_zen_act["stopped_units"]

    # Explicit user Stage Manager opt-in inside Hearth Command Mode MUST also survive awnix-bars-sync!
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "layout-mode.json").write_text(
        json.dumps({"mode": "cascade", "manual": True, "hearth_opt_in": True}),
        encoding="utf-8",
    )
    killed_pats.clear()
    hearth_opt_act = bs.sync_boot_surfaces(
        {"ui_shell": "hearth", "is_zen": False, "top_bar_mode": "single", "canvas_enabled": True, "brand": "Hearth"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-stage.service" not in hearth_opt_act["stopped_units"]
    assert "awnix-stage" not in killed_pats


# ── 3. UprizeOS Hyprland emerald #10b981 active border & batched hyprctl ──────────────

def test_apply_theme_uprizeos_sets_emerald_hyprland_border_in_single_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ad = _load_mod("ad_fast_border_test", AITHER_DESKTOP)
    (tmp_path / ".config/hypr/conf.d").mkdir(parents=True)
    (tmp_path / ".config/swaylock").mkdir(parents=True)
    (tmp_path / ".config/Desk").mkdir(parents=True)
    (tmp_path / ".config/waybar").mkdir(parents=True)
    (tmp_path / ".config/awnix/theme").mkdir(parents=True)
    (tmp_path / ".aither").mkdir(parents=True)

    monkeypatch.setattr(ad, "HOME", tmp_path)
    monkeypatch.setattr(ad, "THEME_DIR", tmp_path / ".config/awnix/theme")
    monkeypatch.setattr(ad, "WAYBAR_DIR", tmp_path / ".config/waybar")

    hypr_calls: List[List[str]] = []

    def fake_run(cmd, **_kw):
        if cmd and cmd[0] == "hyprctl":
            hypr_calls.append(list(cmd))
        return mock.Mock(returncode=0, stdout="")

    monkeypatch.setattr(ad.shutil, "which", lambda c: "/usr/bin/hyprctl" if c == "hyprctl" else None)
    monkeypatch.setattr(ad.subprocess, "run", fake_run)
    monkeypatch.setattr(ad, "_poke_hearth_desktop", lambda *_a, **_k: None)
    monkeypatch.setattr(ad, "_sync_awdive_theme", lambda *_a, **_k: False)

    up_theme = {"preset": "uprizeos", **ad.PRESETS["uprizeos"]}
    ad.apply_theme(
        up_theme,
        sync_live_file=True,
        reload_waybar=False,
        brand_info={"brand": "UprizeOS", "slug": "uprize", "is_branded": True},
        home=tmp_path,
        extra_hypr_keywords=["keyword monitor eDP-1,addreserved,0,0,0,0"],
        ui_shell="uprizeos",
        notify_companions=False,
    )

    assert len(hypr_calls) == 1, f"Expected 1 batched hyprctl call, got {hypr_calls}"
    assert hypr_calls[0][:2] == ["hyprctl", "--batch"]
    batch_str = hypr_calls[0][2]
    assert "keyword general:col.active_border rgba(10b981ee) rgba(34d399ee) 45deg" in batch_str
    assert "f97316" not in batch_str
    assert "keyword monitor eDP-1,addreserved,0,0,0,0" in batch_str


# ── 4. Single-pass Waybar reload & SIGUSR2 CSS hot-reload ─────────────────────────────

def test_single_pass_waybar_sigusr2_vs_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ad = _load_mod("ad_fast_waybar_test", AITHER_DESKTOP)
    wb_dir = tmp_path / "waybar"
    th_dir = tmp_path / "theme"
    wb_dir.mkdir(parents=True)
    th_dir.mkdir(parents=True)

    calls: List[List[str]] = []
    monkeypatch.setattr(ad.shutil, "which", lambda c: f"/usr/bin/{c}" if c in ("systemctl", "pkill") else None)
    monkeypatch.setattr(ad.subprocess, "run", lambda cmd, **_kw: (calls.append(list(cmd)) or mock.Mock(returncode=0, stdout="active\ninactive\n")))

    cfg = {
        "schema": 1,
        "ui_shell": "aitheros",
        "layout_mode": "command",
        "top_bar_mode": "single",
        "theme": {"preset": "aitherium-obsidian", **ad.PRESETS["aitherium-obsidian"]},
        "modules": {"canvas": True},
    }
    active_states = {"awnix-waybar-top.service": True, "awnix-taskbar-top.service": False}

    # First pass: config.jsonc created -> exactly ONE restart --no-block
    res1 = ad._sync_and_reload_waybar(cfg, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, unit_states=active_states)
    assert res1["cfg_changed"] is True
    assert res1["action"] == "restart"
    restarts = [c for c in calls if "restart" in c and "awnix-waybar-top.service" in c]
    assert len(restarts) == 1 and "--no-block" in restarts[0]

    # Second pass: ONLY theme CSS changed (config.jsonc identical!) -> SIGUSR2, ZERO restart!
    calls.clear()
    cfg2 = dict(cfg, theme={"preset": "tokyo-night", **ad.PRESETS["tokyo-night"]})
    res2 = ad._sync_and_reload_waybar(cfg2, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, unit_states=active_states)
    assert res2["cfg_changed"] is False
    assert res2["css_changed"] is True
    assert res2["action"] == "sigusr2"
    assert not any("restart" in c for c in calls), f"Must not restart waybar on CSS-only change: {calls}"
    assert ["pkill", "-SIGUSR2", "-x", "waybar"] in calls

    # Third pass: neither config nor CSS changed -> noop, ZERO restart and ZERO SIGUSR2!
    calls.clear()
    res3 = ad._sync_and_reload_waybar(cfg2, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, unit_states=active_states)
    assert res3["cfg_changed"] is False
    assert res3["css_changed"] is False
    assert res3["action"] == "noop"
    assert not any("restart" in c or "-SIGUSR2" in c for c in calls)


# ── 5. Async <50ms POST /stage + coalescing worker + Zen allow_web_overlay gate ───────

def test_daemon_fast_ack_coalescing_and_zen_overlay_gate(tmp_path: Path):
    ad = _load_mod("ad_fast_daemon_test", AITHER_DESKTOP)
    cfg_p = tmp_path / "desktop.json"
    cfg_p.write_text(
        json.dumps({
            "schema": 1,
            "ui_shell": "aitheros",
            "layout_mode": "command",
            "top_bar_mode": "single",
            "allow_web_overlay": False,
            "modules": {"canvas": True, "mmo_hotbar": True, "left_rail": True, "bottom_dock": False},
            "theme": {"preset": "aitherium-obsidian", **ad.PRESETS["aitherium-obsidian"]},
        }),
        encoding="utf-8",
    )

    executed: List[Dict[str, Any]] = []
    exec_lock = threading.Lock()

    def slow_executor(job_cfg: Dict[str, Any], flags: Dict[str, Any], job_gen: int) -> Dict[str, Any]:
        # Simulate slow 180ms systemd/Waybar/Hyprland convergence
        time.sleep(0.18)
        with exec_lock:
            executed.append({
                "gen": job_gen,
                "ui_shell": job_cfg.get("ui_shell"),
                "layout_mode": job_cfg.get("layout_mode"),
                "mmo_hotbar": job_cfg.get("modules", {}).get("mmo_hotbar"),
                "left_rail": job_cfg.get("modules", {}).get("left_rail"),
                "zen_web_overlay": flags.get("zen_web_overlay"),
                "close_web_overlay": flags.get("close_web_overlay"),
            })
        return dict(job_cfg.get("modules") or {})

    ctx = ad.create_daemon_server(
        bind_host="127.0.0.1",
        port=0,
        cfg_path=cfg_p,
        apply_executor=slow_executor,
        start_watcher=False,
        initial_apply=False,
        coalesce_s=0.04,
    )
    srv = ctx["server"]
    port = ctx["port"]
    t_srv = threading.Thread(target=srv.serve_forever, daemon=True)
    t_srv.start()

    def _post(path: str, payload: Dict[str, Any]):
        t0 = time.perf_counter()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return resp.status, json.loads(resp.read().decode("utf-8")), dt_ms

    try:
        # Rapid 5-stage burst: ALL 5 HTTP calls must ack in <200ms (even though executor takes 180ms each!)
        latencies_ms: List[float] = []
        for tgt in ("zen", "hearth", "aitheros", "uprizeos", "zen"):
            code, body, dt = _post("/stage", {"stage": tgt})
            assert code == 200 and body["ok"] is True and body["queued"] is True
            latencies_ms.append(dt)

        assert all(ms < 200.0 for ms in latencies_ms), f"Expected <200ms HTTP acks, got {latencies_ms}"
        assert ctx["wait_idle"](timeout=3.0) is True

        # Burst coalesced: intermediate stale gens were skipped (<=2 executions instead of 5),
        # and the final execution converged on Zen launching the standalone OpenAW app (zen_web_overlay=True).
        assert len(executed) <= 2, f"Expected coalescing (<=2 runs), got {len(executed)}: {executed}"
        last = executed[-1]
        assert last["gen"] == 5
        assert last["layout_mode"] == "zen"
        assert last["mmo_hotbar"] is False
        assert last["zen_web_overlay"] is True

        # Switching to UprizeOS via POST /stage disables mmo_hotbar & left_rail and sets emerald theme
        executed.clear()
        code, body, dt = _post("/stage", {"stage": "uprizeos"})
        assert code == 200 and dt < 500.0
        assert ctx["wait_idle"](timeout=3.0) is True
        assert executed[-1]["ui_shell"] == "uprizeos"
        assert executed[-1]["mmo_hotbar"] is False
        assert executed[-1]["left_rail"] is False
        saved = json.loads(cfg_p.read_text(encoding="utf-8"))
        assert saved["theme"]["preset"] == "uprizeos-obsidian"
        assert saved["theme"]["accent"] == "#e8b04a"
        assert saved["modules"]["mmo_hotbar"] is False

        # Switching to AitherOS enables left_rail and default-ON Action Bar (mmo_hotbar) unless user opted out
        executed.clear()
        code, body, dt = _post("/stage", {"stage": "aitheros"})
        assert code == 200 and dt < 500.0
        assert ctx["wait_idle"](timeout=3.0) is True
        assert executed[-1]["ui_shell"] == "aitheros"
        assert executed[-1]["mmo_hotbar"] is True
        assert executed[-1]["left_rail"] is True

        # Explicit allow_web_overlay=True enables zen_web_overlay on POST /stage zen
        executed.clear()
        code, _, _ = _post("/config", {"allow_web_overlay": True})
        assert code == 200
        assert ctx["wait_idle"](timeout=3.0) is True
        executed.clear()
        code, _, dt = _post("/stage", {"stage": "zen"})
        assert code == 200 and dt < 200.0
        assert ctx["wait_idle"](timeout=3.0) is True
        assert executed[-1]["layout_mode"] == "zen"
        assert executed[-1]["zen_web_overlay"] is True

        # Abrupt client socket disconnect must NOT crash handler / spam BrokenPipeError
        s = socket.create_connection(("127.0.0.1", port), timeout=1.0)
        s.sendall(b"GET /status HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        s.close()
        time.sleep(0.05)
        # Server stays completely healthy after aborted client
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.0) as r:
            assert r.status == 200
    finally:
        ctx["shutdown"]()
        t_srv.join(timeout=2.0)


def test_reconcile_modules_batches_hearth_and_spatial_units(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ad = _load_mod("ad_fast_batch_extra_test", AITHER_DESKTOP)
    monkeypatch.delenv("AWKIT_UNIFIED_SHELL", raising=False)
    fake_home = tmp_path
    (fake_home / ".local" / "bin").mkdir(parents=True)
    sysd_dir = fake_home / ".config" / "systemd" / "user"
    sysd_dir.mkdir(parents=True)
    for u in ("awnix-gobbonet.service", "awnix-stt.service", "awnix-a2ui-host.service"):
        (sysd_dir / u).write_text("[Unit]\nDescription=test\n", encoding="utf-8")

    monkeypatch.setattr(ad, "HOME", fake_home)
    monkeypatch.setattr(ad, "CFG_DIR", fake_home / ".config" / "awnix")
    monkeypatch.setattr(ad, "WAYBAR_DIR", fake_home / ".config" / "waybar")
    monkeypatch.setattr(ad, "THEME_DIR", fake_home / ".config" / "awnix" / "theme")
    monkeypatch.setattr(ad.shutil, "which", lambda c: f"/usr/bin/{c}" if c in ("systemctl", "hyprctl", "pkill") else None)
    monkeypatch.setattr(ad, "focused_monitor_name", lambda _env=None: "eDP-1")
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda *_a, **_kw: [])
    monkeypatch.setattr(ad, "_ensure_spawn", lambda *_a, **_kw: None)
    monkeypatch.setattr(ad, "_ensure_hotbar_running_healthy", lambda _pid: 7777)
    monkeypatch.setattr(ad, "_proc_running", lambda *_a, **_kw: None)
    monkeypatch.setattr(ad, "_enforce_fairy_pins", lambda: 0)
    monkeypatch.setattr(ad, "_close_embed_taskbar_windows", lambda env=None: None)

    for shell_name in ("hearth", "uprizeos"):
        run_calls: List[List[str]] = []

        def fake_run(cmd, **_kwargs):
            cmd_l = list(cmd)
            run_calls.append(cmd_l)
            if len(cmd_l) >= 4 and cmd_l[:3] == ["systemctl", "--user", "is-active"]:
                out = "\n".join("inactive" for _ in cmd_l[3:]) + "\n"
                return mock.Mock(returncode=0, stdout=out)
            return mock.Mock(returncode=0, stdout="")

        monkeypatch.setattr(ad.subprocess, "run", fake_run)
        cfg = {
            "schema": 1,
            "ui_shell": shell_name,
            "layout_mode": "command",
            "top_bar_mode": "single",
            "modules": {
                "canvas": False,
                "mmo_hotbar": False,
                "left_rail": False,
                "right_rail": False,
                "bottom_dock": False,
                "gestures": False,
                "port9001": False,
                "fairy_pin": False,
            },
            "theme": {"preset": "aitherium-obsidian", **ad.PRESETS["aitherium-obsidian"]},
        }
        ad.reconcile_modules(cfg, cfg_dir=fake_home / ".config" / "awnix", skip_waybar_sync=True, skip_monitor_reserved=True)
        is_active_calls = [c for c in run_calls if c[:3] == ["systemctl", "--user", "is-active"]]
        assert len(is_active_calls) == 1, f"{shell_name}: expected 1 batched is-active call, got {is_active_calls}"


def test_mode_switch_files_hygiene():
    for path in (AITHER_DESKTOP, BARS_SYNC):
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {path}"
        txt = raw.decode("utf-8")
        assert "/home/" + "wzns" not in txt, f"Hardcoded home path in {path}"
        assert "/run/user/" + "1000" not in txt, f"Hardcoded runtime uid in {path}"
        assert "Ae" + "ther" not in txt, f"Misspelled brand in {path}"
