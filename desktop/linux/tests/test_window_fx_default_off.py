"""Regression tests verifying window appear/dismiss particle FX (`awnix-window-fx`)
is completely disabled by default across the OS (daemon, CLI, fleet-checkin,
mmo-hotbar, and shell-mode) and only activates on explicit opt-in with reduced
motion off. Pure stdlib (no pycairo/gi required for ubuntu-latest CI).
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any, List, Tuple
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
WINDOW_FX_PATH = LINUX_DIR / "awnix-window-fx"
WINDOW_FX_SVC_PATH = LINUX_DIR / "awnix-window-fx.service"
FLEET_CHECKIN_PATH = LINUX_DIR / "awnix-fleet-checkin"
HOTBAR_PATH = LINUX_DIR / "awnix-mmo-hotbar"
SHELL_MODE_PATH = LINUX_DIR / "awnix-shell-mode"


def _load_script(mod_name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


# =============================================================================
# 1. awnix-window-fx: is_window_fx_enabled(), daemon exit 0, and --burst gate
# =============================================================================


def test_is_window_fx_enabled_default_off_opt_in_and_reduced_motion_precedence(tmp_path: Path):
    fx = _load_script("awnix_wfx_default_off_mod", WINDOW_FX_PATH)
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True, exist_ok=True)

    # Default: disabled everywhere
    assert fx.is_window_fx_enabled(home=tmp_path, env={}) is False

    # Opt-in via env var
    assert fx.is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "1"}) is True
    assert fx.is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "true"}) is True
    assert fx.is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "0"}) is False

    # Reduced motion ALWAYS wins over env opt-in
    assert fx.is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "1", "AWNIX_REDUCED_MOTION": "1"}) is False
    assert fx.is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "1"}, gtk_enable_animations=False) is False

    # Opt-in via desktop.json top-level "window_fx": true
    desk_p = cfg_dir / "desktop.json"
    desk_p.write_text(json.dumps({"window_fx": True}), encoding="utf-8")
    assert fx.is_window_fx_enabled(home=tmp_path, env={}) is True
    assert fx.is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "0"}) is False
    assert fx.is_window_fx_enabled(home=tmp_path, env={"AWNIX_REDUCED_MOTION": "1"}) is False

    # Reduced motion in desktop.json overrides window_fx=true
    desk_p.write_text(json.dumps({"window_fx": True, "reduce_motion": True}), encoding="utf-8")
    assert fx.is_window_fx_enabled(home=tmp_path, env={}) is False

    # Opt-in via desktop.json modules.window_fx: true
    desk_p.write_text(json.dumps({"modules": {"window_fx": True}}), encoding="utf-8")
    assert fx.is_window_fx_enabled(home=tmp_path, env={}) is True

    # accessibility.json reduced_motion overrides modules.window_fx: true
    acc_p = cfg_dir / "accessibility.json"
    acc_p.write_text(json.dumps({"reduced_motion": True}), encoding="utf-8")
    assert fx.is_window_fx_enabled(home=tmp_path, env={}) is False
    acc_p.unlink()

    # Opt-in via fx.json
    desk_p.unlink()
    fx_p = cfg_dir / "fx.json"
    fx_p.write_text(json.dumps({"window_fx": True}), encoding="utf-8")
    assert fx.is_window_fx_enabled(home=tmp_path, env={}) is True


def test_window_fx_daemon_and_burst_cli_exit_cleanly_when_disabled(tmp_path: Path):
    rt_dir = tmp_path / "runtime"
    rt_dir.mkdir(parents=True, exist_ok=True)
    stale_sock = rt_dir / "awnix-window-fx.sock"
    stale_sock.write_text("", encoding="utf-8")

    clean_env = {
        "HOME": str(tmp_path),
        "XDG_RUNTIME_DIR": str(rt_dir),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "AITHER_TEST_OFFLINE": "1",
    }

    # Daemon startup with default (disabled) config must exit 0 immediately without touching GTK/Wayland
    r_daemon = subprocess.run(
        [sys.executable, str(WINDOW_FX_PATH)],
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert r_daemon.returncode == 0, r_daemon.stderr
    assert "disabled by default" in r_daemon.stdout.lower()
    assert not stale_sock.exists(), "Stale awnix-window-fx.sock must be unlinked on default-off exit"

    # --burst CLI with default (disabled) config exits 0 silently without attempting socket IPC
    r_burst = subprocess.run(
        [sys.executable, str(WINDOW_FX_PATH), "--burst", "100,80,640,480,out"],
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert r_burst.returncode == 0, r_burst.stderr
    assert r_burst.stdout.strip() == ""

    # --self-test still passes cleanly under default-off environment
    r_self = subprocess.run(
        [sys.executable, str(WINDOW_FX_PATH), "--self-test"],
        env=clean_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert r_self.returncode == 0, r_self.stderr
    assert "awnix-window-fx --self-test: PASS" in r_self.stdout

    # Unit must use Restart=on-failure (never Restart=always respawn-loop on exit 0)
    svc_txt = WINDOW_FX_SVC_PATH.read_text(encoding="utf-8")
    assert "Restart=on-failure" in svc_txt
    assert "Restart=always" not in svc_txt


# =============================================================================
# 2. awnix-fleet-checkin: Rule #9 auto-disable on convergence & opt-in respect
# =============================================================================


def test_fleet_checkin_disables_window_fx_by_default_and_respects_opt_in(tmp_path: Path):
    fc = _load_script("awnix_fc_wfx_default_off_mod", FLEET_CHECKIN_PATH)
    rt_dir = tmp_path / "rt"
    rt_dir.mkdir(parents=True, exist_ok=True)
    stale_sock = rt_dir / "awnix-window-fx.sock"
    stale_sock.write_text("", encoding="utf-8")

    # 1. Default home: not opted in -> actively stops & disables running/enabled unit
    assert fc.is_window_fx_opted_in(tmp_path) is False
    calls: List[List[str]] = []

    def fake_running(cmd: List[str], **_kw: Any) -> Tuple[int, str, str]:
        calls.append(list(cmd))
        if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
            return 0, "enabled\n", ""
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return 0, "active\n", ""
        return 0, "", ""

    res = fc.ensure_window_fx_disabled_by_default(
        tmp_path,
        dry_run=False,
        manage_services=True,
        run_cmd=fake_running,
        systemd_env={"XDG_RUNTIME_DIR": str(rt_dir)},
    )
    assert res["status"] == "disabled"
    assert res["disabled"] is True
    assert res["changed"] is True
    assert ["systemctl", "--user", "disable", "--now", "awnix-window-fx.service"] in calls
    assert not stale_sock.exists()

    # 2. Dry run reports would_disable without mutating
    calls_dry: List[List[str]] = []

    def fake_enabled_dry(cmd: List[str], **_kw: Any) -> Tuple[int, str, str]:
        calls_dry.append(list(cmd))
        if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
            return 0, "enabled\n", ""
        return 3, "inactive\n", ""

    res_dry = fc.ensure_window_fx_disabled_by_default(
        tmp_path,
        dry_run=True,
        manage_services=True,
        run_cmd=fake_enabled_dry,
    )
    assert res_dry["status"] == "would_disable" and res_dry["changed"] is True
    assert not any("disable" in c for c in calls_dry)

    # 3. Already disabled/inactive is an idempotent no-op
    def fake_disabled(cmd: List[str], **_kw: Any) -> Tuple[int, str, str]:
        if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
            return 1, "disabled\n", ""
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return 3, "inactive\n", ""
        raise AssertionError(f"unexpected systemctl call: {cmd}")

    res_idle = fc.ensure_window_fx_disabled_by_default(
        tmp_path,
        dry_run=False,
        manage_services=True,
        run_cmd=fake_disabled,
    )
    assert res_idle["status"] == "already_disabled" and res_idle["changed"] is False

    # 4. Explicit opt-in (`window_fx: true`) leaves unit untouched
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "desktop.json").write_text(json.dumps({"window_fx": True}), encoding="utf-8")
    assert fc.is_window_fx_opted_in(tmp_path) is True
    res_opt = fc.ensure_window_fx_disabled_by_default(
        tmp_path,
        dry_run=False,
        manage_services=True,
        run_cmd=lambda cmd, **_kw: (_ for _ in ()).throw(AssertionError(f"should not touch opted-in unit: {cmd}")),
    )
    assert res_opt["status"] == "opted_in" and res_opt["changed"] is False

    # 5. Opt-in via fx.json also respected, unless reduce_motion=true
    (cfg_dir / "desktop.json").write_text(json.dumps({"reduce_motion": False}), encoding="utf-8")
    (cfg_dir / "fx.json").write_text(json.dumps({"window_fx": True}), encoding="utf-8")
    assert fc.is_window_fx_opted_in(tmp_path) is True
    (cfg_dir / "desktop.json").write_text(json.dumps({"reduce_motion": True}), encoding="utf-8")
    assert fc.is_window_fx_opted_in(tmp_path) is False


def test_fleet_checkin_memory_diet_disables_window_fx_on_desktop_unless_opted_in(tmp_path: Path):
    fc = _load_script("awnix_fc_mem_wfx_mod", FLEET_CHECKIN_PATH)
    etc_root = tmp_path / "etc"
    (etc_root / "awnix").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".config" / "awnix").mkdir(parents=True, exist_ok=True)

    def fake_run(cmd: List[str], **_kw: Any) -> Tuple[int, str, str]:
        if cmd[:3] == ["systemctl", "--user", "is-enabled"] and cmd[3] == "awnix-window-fx.service":
            return 0, "enabled\n", ""
        if cmd[:3] == ["systemctl", "--user", "is-active"] and cmd[3] == "awnix-window-fx.service":
            return 0, "active\n", ""
        if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
            return 1, "disabled\n", ""
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return 3, "inactive\n", ""
        return 0, "", ""

    res_off = fc.reconcile_memory_diet(
        tmp_path,
        role="desktop",
        dry_run=False,
        manage_services=True,
        manage_system=False,
        etc_root=etc_root,
        run_cmd=fake_run,
    )
    assert "awnix-window-fx.service" in res_off["disabled_units"]

    # With explicit opt-in, desktop memory diet keeps awnix-window-fx.service
    (tmp_path / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"window_fx": True}), encoding="utf-8")
    res_on = fc.reconcile_memory_diet(
        tmp_path,
        role="desktop",
        dry_run=False,
        manage_services=True,
        manage_system=False,
        etc_root=etc_root,
        run_cmd=fake_run,
    )
    assert "awnix-window-fx.service" not in res_on["disabled_units"]


# =============================================================================
# 3. awnix-mmo-hotbar & awnix-shell-mode: zero socket/grim traffic when disabled
# =============================================================================


def test_hotbar_and_shell_mode_skip_window_fx_socket_and_grim_unless_opted_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    hb = _load_script("awnix_hotbar_wfx_off_mod", HOTBAR_PATH)
    sm = _load_script("awnix_shell_mode_wfx_off_mod", SHELL_MODE_PATH)

    rt_dir = tmp_path / "rt"
    rt_dir.mkdir(parents=True, exist_ok=True)
    # Pretend socket exists so only the opt-in gate prevents IPC + grim capture
    (rt_dir / "awnix-window-fx.sock").write_text("", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    monkeypatch.delenv("AWNIX_WINDOW_FX", raising=False)
    monkeypatch.delenv("AWNIX_REDUCED_MOTION", raising=False)
    monkeypatch.delenv("PREFERS_REDUCED_MOTION", raising=False)

    assert hb._is_window_fx_enabled(home=tmp_path, env={}) is False
    assert sm._is_window_fx_enabled(home=tmp_path, env={}) is False
    assert hb._is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "1"}) is True
    assert sm._is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "1"}) is True
    assert hb._is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "1", "AWNIX_REDUCED_MOTION": "1"}) is False
    assert sm._is_window_fx_enabled(home=tmp_path, env={"AWNIX_WINDOW_FX": "1", "AWNIX_REDUCED_MOTION": "1"}) is False

    # Neither hotbar nor shell-mode may call subprocess.run (grim) or socket.socket when disabled
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("grim must not run")))
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("socket must not connect")))

    hb._fire_window_fx_direct(100, 80, 600, 400, "out", snap=True)
    sm._fire_window_fx(100, 80, 600, 400, "out")

    # Also verify desktop.json opt-in flips both helpers to True
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "desktop.json").write_text(json.dumps({"modules": {"window_fx": True}}), encoding="utf-8")
    assert hb._is_window_fx_enabled(home=tmp_path, env={}) is True
    assert sm._is_window_fx_enabled(home=tmp_path, env={}) is True


def test_window_fx_default_off_hygiene():
    owner_home = "/home/" + "wz" + "ns"
    for fp in (WINDOW_FX_PATH, WINDOW_FX_SVC_PATH, HOTBAR_PATH, SHELL_MODE_PATH, FLEET_CHECKIN_PATH, Path(__file__)):
        raw = fp.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {fp.name}"
        txt = raw.decode("utf-8")
        assert owner_home not in txt, f"Hardcoded owner path in {fp.name}"
        if fp != FLEET_CHECKIN_PATH:
            assert ("Ae" + "ther") not in txt, f"Brand typo in {fp.name}"
