"""Tests for aither-desktop unified-shell (@aitherium/awkit-shell) supervision & Hyprland rules."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
SCRIPT = LINUX_DIR / "aither-desktop"
CANONICAL_HYPR_CONF = LINUX_DIR.parent.parent / "packages" / "awkit-shell" / "linux" / "70-awkit-unified-shell.conf"


def _load_mod(name: str = "aither_desktop_unified_test"):
    loader = importlib.machinery.SourceFileLoader(name, str(SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_unified_shell_toggle_writes_flag_and_scoped_hypr_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_mod("ad_toggle")
    monkeypatch.delenv("AWKIT_UNIFIED_SHELL", raising=False)
    cfg_dir = tmp_path / "awnix"
    hypr_confd = tmp_path / "hypr" / "conf.d"

    assert mod.is_unified_shell_enabled(cfg_dir) is False

    res_on = mod.set_unified_shell_mode(True, cfg_dir=cfg_dir, hypr_confd=hypr_confd, live=False)
    assert res_on["ok"] is True
    assert res_on["unified_shell"] is True
    assert res_on["flag_exists"] is True
    assert res_on["hypr_conf_exists"] is True
    assert mod.is_unified_shell_enabled(cfg_dir) is True

    rules = (hypr_confd / "70-awkit-unified-shell.conf").read_text(encoding="utf-8")
    # Every rule must be scoped to specific @aitherium/awkit-shell titles (never bare class:^(desk|Desk)$)
    for line in rules.splitlines():
        if line.strip().startswith("windowrulev2"):
            assert ("title:^(" in line or "initialTitle:^(" in line), f"Unscoped Desk windowrule found: {line}"
    assert "AitherOS Top Bar" in rules
    assert "AitherOS 2D MMO Hotbar" in rules
    assert "AitherOS Window Strip" in rules
    assert "AitherOS Shell Rail" in rules
    assert CANONICAL_HYPR_CONF.is_file()

    res_off = mod.set_unified_shell_mode(False, cfg_dir=cfg_dir, hypr_confd=hypr_confd, live=False)
    assert res_off["unified_shell"] is False
    assert res_off["flag_exists"] is False
    assert res_off["hypr_conf_exists"] is False
    assert mod.is_unified_shell_enabled(cfg_dir) is False


def test_reconcile_modules_stops_legacy_bars_and_keeps_core_daemons_in_unified_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    mod = _load_mod("ad_reconcile")
    monkeypatch.delenv("AWKIT_UNIFIED_SHELL", raising=False)
    cfg_dir = tmp_path / "awnix"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "unified-shell").write_text("enabled=1\n", encoding="utf-8")

    started_units: List[str] = []
    stopped_units: List[str] = []
    spawned: List[List[str]] = []
    killed_pids: List[int] = []

    active_units = {
        "awnix-waybar-top.service": True,
        "awnix-taskbar-top.service": True,
        "awnix-right-handle.service": True,
        "awnix-desktop-canvas.service": True,
        "awnix-agent-port9001.service": True,
        "awnix-gestures.service": True,
    }

    monkeypatch.setattr(mod, "_unit_active", lambda u: active_units.get(u, False))
    monkeypatch.setattr(mod, "_proc_running", lambda pat: 4242 if "awnix-mmo-hotbar" in pat else None)
    monkeypatch.setattr(mod, "_ensure_spawn", lambda cmd, log: spawned.append(cmd))
    monkeypatch.setattr(mod, "_enforce_fairy_pins", lambda: 1)
    monkeypatch.setattr(mod.os, "kill", lambda pid, sig: killed_pids.append(pid))

    def fake_run(cmd, **kwargs):
        if len(cmd) >= 4 and cmd[0] == "systemctl":
            action, unit = cmd[2], cmd[3]
            if action == "stop":
                stopped_units.append(unit)
                active_units[unit] = False
            elif action == "start":
                started_units.append(unit)
                active_units[unit] = True
        return type("R", (), {"returncode": 0})()

    monkeypatch.setattr(mod.subprocess, "run", fake_run)
    monkeypatch.setattr(mod.shutil, "which", lambda name: f"/usr/bin/{name}")

    cfg = {
        "layout_mode": "command",
        "top_bar_mode": "single",
        "modules": {
            "canvas": True,
            "port9001": True,
            "gestures": True,
            "mmo_hotbar": True,
            "left_rail": True,
            "bottom_dock": True,
            "right_rail": True,
            "fairy_pin": True,
        },
    }

    st = mod.reconcile_modules(cfg, cfg_dir=cfg_dir)
    assert st["unified_shell"] is True
    assert st["mmo_hotbar"] is False
    assert st["left_rail"] is False
    assert st["right_rail"] is False
    assert st["canvas"] is True
    assert st["gestures"] is True
    assert st["port9001"] is True
    assert st["fairy_pin"] is True
    assert "awnix-waybar-top.service" in stopped_units
    assert "awnix-taskbar-top.service" in stopped_units
    assert "awnix-right-handle.service" in stopped_units
    assert "awnix-waybar-top.service" not in started_units
    assert 4242 in killed_pids
    assert spawned == [], f"Must not respawn legacy GTK4 daemons in unified mode: {spawned}"
