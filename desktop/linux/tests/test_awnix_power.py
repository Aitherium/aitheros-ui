"""Unit tests for awnix-power config, logind/sleep/swayidle renderers, Magic Packet & hibernate readiness."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import tempfile
from pathlib import Path

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
POWER_BIN = LINUX_DIR / "awnix-power"
IDLE_SVC = LINUX_DIR / "awnix-idle.service"
LOGIND_CONF = LINUX_DIR / "60-awnix-power.conf"
SLEEP_CONF = LINUX_DIR / "60-awnix-sleep.conf"
WOL_LINK = LINUX_DIR / "50-awnix-wol.link"


def _load_power_module():
    loader = importlib.machinery.SourceFileLoader("awnix_power_mod", str(POWER_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_config_load_save_roundtrip():
    mod = _load_power_module()
    with tempfile.TemporaryDirectory(prefix="awnix-pwr-") as td:
        p = Path(td) / "power.json"
        cfg = mod.load_config(p)
        assert cfg["schema"] == mod.SCHEMA_VERSION
        assert cfg["power_button"] == "menu"
        assert cfg["lid_battery"] == "screen-off"
        assert cfg["lid_ac"] == "screen-off"
        assert cfg["ac_timers"]["sleep_s"] == 0
        assert cfg["battery_timers"]["sleep_s"] == 900
        assert cfg["fleet_wol_hosts"] == []

        cfg["power_button"] = "suspend-then-hibernate"
        cfg["ac_timers"]["lock_s"] = 1200
        cfg["wol_wifi"] = True
        mod.save_config(cfg, p)

        reloaded = mod.load_config(p)
        assert reloaded["schema"] == mod.SCHEMA_VERSION
        assert reloaded["power_button"] == "suspend-then-hibernate"
        assert reloaded["ac_timers"]["lock_s"] == 1200
        assert reloaded["wol_wifi"] is True


def test_logind_sleep_and_wol_renderers():
    mod = _load_power_module()
    cfg = mod.load_config(Path("/nonexistent/power.json"))
    logind = mod.render_logind_conf(cfg, hibernate_ready=False)
    assert "HandlePowerKey=ignore" in logind
    assert "HandlePowerKeyLongPress=suspend" in logind
    assert "HandleLidSwitch=ignore" in logind
    assert "HandleLidSwitchExternalPower=ignore" in logind
    assert "HandleLidSwitchDocked=ignore" in logind
    assert "IdleAction=ignore" in logind

    cfg_explicit = dict(cfg, lid_battery="suspend", lid_ac="lock")
    logind_explicit = mod.render_logind_conf(cfg_explicit, hibernate_ready=False)
    assert "HandleLidSwitch=suspend" in logind_explicit
    assert "HandleLidSwitchExternalPower=lock" in logind_explicit

    logind_hib = mod.render_logind_conf(cfg, hibernate_ready=True)
    assert "HandlePowerKeyLongPress=hibernate" in logind_hib

    up_no = mod.render_upower_conf(cfg, hibernate_ready=False)
    assert "UsePercentageForPolicy=true" in up_no
    assert "PercentageLow=20" in up_no
    assert "PercentageCritical=10" in up_no
    assert "PercentageAction=5" in up_no
    assert "CriticalPowerAction=HybridSleep" in up_no
    assert "CriticalPowerAction=Hibernate" in mod.render_upower_conf(cfg, hibernate_ready=True)

    sleep_c = mod.render_sleep_conf(cfg)
    assert "[Sleep]" in sleep_c
    assert "HibernateDelaySec=60min" in sleep_c

    assert "WakeOnLanPolicy=magic" in mod.render_wol_link(cfg)
    cfg["wol_wired"] = False
    assert "WakeOnLanPolicy=off" in mod.render_wol_link(cfg)


def test_progressive_battery_guard_state_machine():
    mod = _load_power_module()
    cfg = mod.load_config(Path("/nonexistent/power.json"))
    state = {}

    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 25, "status": "Discharging"}, cfg, state, False, 10.0) == []
    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 20, "status": "Discharging"}, cfg, state, False, 20.0) == ["warn_toast_20"]
    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 19, "status": "Discharging"}, cfg, state, False, 30.0) == []
    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 15, "status": "Discharging"}, cfg, state, False, 40.0) == ["urgent_voice_and_snapshot_15"]
    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 10, "status": "Discharging"}, cfg, state, False, 50.0) == ["critical_banner_10"]
    # Snooze re-triggers after 2m
    state["snooze_until"] = 170.0
    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 9, "status": "Discharging"}, cfg, state, False, 100.0) == []
    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 9, "status": "Discharging"}, cfg, state, False, 171.0) == ["critical_banner_10"]
    # Emergency action at 5%: suspend when hibernate not armed, hibernate when armed
    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 5, "status": "Discharging"}, cfg, state, False, 180.0) == ["emergency_suspend"]
    # Plugging into AC resets all warning latches
    assert mod.evaluate_battery_guard_step({"on_ac": True, "percent": 6, "status": "Charging"}, cfg, state, False, 190.0) == ["reset_on_ac"]
    assert mod.evaluate_battery_guard_step({"on_ac": False, "percent": 5, "status": "Discharging"}, cfg, state, True, 200.0) == ["emergency_hibernate"]


def test_swayidle_argv_ac_vs_battery():
    mod = _load_power_module()
    cfg = mod.load_config(Path("/nonexistent/power.json"), home=Path("/nonexistent"))

    ac_argv = mod.build_swayidle_argv(cfg, on_ac=True)
    assert ac_argv[:2] == ["swayidle", "-w"]
    assert "300" in ac_argv  # dim_s
    assert "600" in ac_argv  # lock_s
    assert "900" in ac_argv  # dpms_s
    assert "systemctl suspend" not in ac_argv  # sleep_s == 0 on AC
    assert "before-sleep" in ac_argv
    assert any("swaylock" in a and "07080b" in a for a in ac_argv)

    batt_argv = mod.build_swayidle_argv(cfg, on_ac=False)
    assert "120" in batt_argv  # dim_s
    assert "300" in batt_argv  # lock_s
    assert "420" in batt_argv  # dpms_s
    assert "900" in batt_argv  # sleep_s
    assert "systemctl suspend" in batt_argv
    assert "before-sleep" in batt_argv
    assert "after-resume" in batt_argv
    assert any("screen-off" in a for a in batt_argv)
    assert any("screen-wake" in a for a in batt_argv)
    assert "hyprctl dispatch dpms off" not in batt_argv


def test_screen_off_and_wake_ignores_asus_screenpad_and_restores_all_backlights(monkeypatch):
    mod = _load_power_module()
    with tempfile.TemporaryDirectory(prefix="awnix-screen-wake-") as td:
        root = Path(td)
        bl = root / "backlight"
        for name, cur, mx in (
            ("intel_backlight", 320, 400),
            ("card1-eDP-2-backlight", 280, 400),
            ("asus_screenpad", 130796, 235),
        ):
            d = bl / name
            d.mkdir(parents=True)
            (d / "brightness").write_text(f"{cur}\n", encoding="utf-8")
            (d / "max_brightness").write_text(f"{mx}\n", encoding="utf-8")

        devs = mod.list_display_backlights(bl)
        assert devs == ["card1-eDP-2-backlight", "intel_backlight"]

        calls = []
        monkeypatch.setattr(mod, "_set_backlight_pct", lambda dev, pct: (calls.append((dev, pct)), True)[1])
        monkeypatch.setattr(mod.shutil, "which", lambda _name: None)

        st_file = root / "screen-brightness.json"
        r_off = mod.run_screen_off(backlight_dir=bl, state_file=st_file)
        assert r_off["ok"] is True and r_off["mode"] == "backlight"
        assert ("card1-eDP-2-backlight", 0) in calls
        assert ("intel_backlight", 0) in calls

        calls.clear()
        r_wake = mod.run_screen_wake(backlight_dir=bl, state_file=st_file)
        assert r_wake["ok"] is True
        assert r_wake["restored"]["intel_backlight"] == 80
        assert r_wake["restored"]["card1-eDP-2-backlight"] == 70
        assert not st_file.exists()


def test_magic_packet_102_bytes_and_fleet_resolution():
    mod = _load_power_module()
    pkt = mod.build_magic_packet("a0-ad-9f-87-32-e9")
    assert len(pkt) == 102
    assert pkt[:6] == b"\xff" * 6
    expected_mac = bytes.fromhex("A0AD9F8732E9")
    assert pkt[6:] == expected_mac * 16

    cfg = mod.load_config(Path("/nonexistent/power.json"))
    cfg["fleet_wol_hosts"] = [{"name": "peer-lab", "mac": "02:00:00:11:22:33", "broadcast": "198.51.100.255"}]
    name, mac, bcast = mod.resolve_wol_target("peer-lab", cfg)
    assert name == "peer-lab"
    assert mac == "02:00:00:11:22:33"
    assert bcast == "198.51.100.255"

    with pytest.raises(ValueError):
        mod.build_magic_packet("not-a-mac")


def test_hibernate_readiness_and_dry_run():
    mod = _load_power_module()
    zram_only = "Filename\t\t\tType\t\tSize\tUsed\tPriority\n/dev/zram0                      partition\t8388604\t0\t100\n"
    r1 = mod.check_hibernate_readiness(zram_only, "BOOT_IMAGE=/vmlinuz quiet rhgb")
    assert r1["ready"] is False
    assert r1["has_disk_swap"] is False
    assert r1["has_resume_karg"] is False
    assert "Needs swapfile" in r1["badge"]

    disk_swap = zram_only + "/var/swap/swapfile              file\t\t16777212\t0\t-2\n"
    r2 = mod.check_hibernate_readiness(
        disk_swap,
        "BOOT_IMAGE=/vmlinuz resume=UUID=abcd-1234 resume_offset=98765 quiet",
    )
    assert r2["ready"] is True
    assert r2["has_disk_swap"] is True
    assert r2["has_resume_karg"] is True
    assert r2["badge"] == "Ready"

    dry = mod.arm_hibernate(size_gb=16, dry_run=True)
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert any("mkswapfile --size 16g" in c for c in dry["commands"])
    assert any("rpm-ostree kargs" in c for c in dry["commands"])


def test_self_test_and_portable_dropins():
    mod = _load_power_module()
    assert mod._self_test() == 0

    svc = IDLE_SVC.read_text(encoding="utf-8")
    assert "%h/.local/bin/awnix-power idle-daemon" in svc
    assert "/home/wzns" not in svc
    assert "WantedBy=default.target" in svc

    logind_text = LOGIND_CONF.read_text(encoding="utf-8")
    assert "HandlePowerKey=ignore" in logind_text
    assert "HandleLidSwitch=ignore" in logind_text
    assert "HandleLidSwitchExternalPower=ignore" in logind_text
    assert "HandleLidSwitchDocked=ignore" in logind_text
    assert "HibernateDelaySec=60min" in SLEEP_CONF.read_text(encoding="utf-8")
    assert "WakeOnLanPolicy=magic" in WOL_LINK.read_text(encoding="utf-8")

    hypr_user = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert 'switch:on:Lid Switch, exec, "$HOME/.local/bin/awnix-power" lid-close' in hypr_user
    assert 'switch:off:Lid Switch, exec, "$HOME/.local/bin/awnix-power" lid-open' in hypr_user


def test_stay_awake_suppresses_auto_sleep_and_roundtrips(monkeypatch):
    mod = _load_power_module()
    monkeypatch.setattr(mod, "_notify_power", lambda *_a, **_kw: None)
    monkeypatch.setattr(mod.shutil, "which", lambda _n: None)
    with tempfile.TemporaryDirectory(prefix="awnix-awake-") as td:
        p = Path(td) / "power.json"
        r1 = mod.set_stay_awake("on", path=p)
        assert r1["ok"] is True and r1["stay_awake"] is True
        cfg = mod.load_config(p)
        batt_argv = mod.build_swayidle_argv(cfg, on_ac=False)
        assert "systemctl suspend" not in batt_argv

        r2 = mod.set_stay_awake("off", path=p)
        assert r2["ok"] is True and r2["stay_awake"] is False
        cfg2 = mod.load_config(p)
        batt_argv2 = mod.build_swayidle_argv(cfg2, on_ac=False)
        assert "systemctl suspend" in batt_argv2


def test_privileged_script_falls_back_to_pkexec_and_menu_uses_detached_exec(monkeypatch):
    mod = _load_power_module()
    calls = []

    class _Res:
        def __init__(self, rc, out="", err=""):
            self.returncode = rc
            self.stdout = out
            self.stderr = err

    def _fake_run(cmd, **_kw):
        calls.append(cmd)
        if cmd[0] == "sudo":
            return _Res(1, "", "sudo: a terminal is required to read the password")
        return _Res(0, "UUID=1111 OFFSET=2222", "")

    if hasattr(mod.os, "geteuid"):
        monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(mod.shutil, "which", lambda n: f"/usr/bin/{n}" if n in ("sudo", "pkexec") else None)
    monkeypatch.setattr(mod.subprocess, "run", _fake_run)
    ok, out, err = mod._run_privileged_script("echo hi")
    assert ok is True and "UUID=1111" in out and err == ""
    assert [c[0] for c in calls] == ["sudo", "pkexec"]

    src = POWER_BIN.read_text(encoding="utf-8")
    assert "// POWER & ENERGY" in src
    assert "Sleep for Travel" in src
    assert "_launch_power_detached" in src
    assert "threading.Thread(target=run_power_action" not in src


def test_gargbot_tenant_auto_defaults_stay_awake(monkeypatch):
    mod = _load_power_module()
    with tempfile.TemporaryDirectory(prefix="awnix-garg-") as td:
        root = Path(td)
        non_garg_home = root / "home-aither"
        (non_garg_home / ".aither").mkdir(parents=True)
        (non_garg_home / ".aither" / "workspace.json").write_text(
            '{"slug": "aitherium", "portal_url": "https://app.aitherium.com"}\n',
            encoding="utf-8",
        )
        cfg_non_garg = mod.load_config(non_garg_home / "power.json", home=non_garg_home)
        assert cfg_non_garg["stay_awake"] is False

        # Declarative stay_awake enabled via workspace.json
        custom_ws_home = root / "home-custom-ws"
        (custom_ws_home / ".aither").mkdir(parents=True)
        (custom_ws_home / ".aither" / "workspace.json").write_text(
            '{"slug": "acme", "stay_awake": true, "portal_url": "https://acme.aitherium.com"}\n',
            encoding="utf-8",
        )
        cfg_custom_ws = mod.load_config(custom_ws_home / "power.json", home=custom_ws_home)
        assert cfg_custom_ws["stay_awake"] is True

        # Declarative stay_awake enabled via tenant.json
        custom_tenant_home = root / "home-custom-tenant"
        (custom_tenant_home / ".aither").mkdir(parents=True)
        (custom_tenant_home / ".aither" / "tenant.json").write_text(
            '{"host": "acme.aitherium.com", "stay_awake": true}\n',
            encoding="utf-8",
        )
        cfg_custom_tenant = mod.load_config(custom_tenant_home / "power.json", home=custom_tenant_home)
        assert cfg_custom_tenant["stay_awake"] is True

        # Explicit stay_awake=false in power.json overrides workspace auto-default
        explicit_cfg = custom_ws_home / "power.json"
        explicit_cfg.write_text('{"stay_awake": false}\n', encoding="utf-8")
        cfg_explicit_off = mod.load_config(explicit_cfg, home=custom_ws_home)
        assert cfg_explicit_off["stay_awake"] is False

        # Also verify Path.home() integration without explicit home= kwarg
        garg_ws_home = custom_ws_home
        monkeypatch.setattr(mod.Path, "home", classmethod(lambda cls: garg_ws_home))
        assert mod.load_config(root / "missing-power.json")["stay_awake"] is True
        monkeypatch.setattr(mod.Path, "home", classmethod(lambda cls: non_garg_home))
        assert mod.load_config(root / "missing-power.json")["stay_awake"] is False


def test_lid_schema_v2_migration_and_preserves_explicit_opt_ins():
    import json

    mod = _load_power_module()
    with tempfile.TemporaryDirectory(prefix="awnix-lid-mig-") as td:
        root = Path(td)
        # Legacy schema=1 (unversioned) with old suspend/lock defaults migrates once to screen-off
        legacy = root / "power-legacy.json"
        legacy.write_text(json.dumps({"lid_battery": "suspend", "lid_ac": "lock"}), encoding="utf-8")
        cfg = mod.load_config(legacy, home=root)
        assert cfg["schema"] == 2
        assert cfg["lid_battery"] == "screen-off"
        assert cfg["lid_ac"] == "screen-off"
        persisted = json.loads(legacy.read_text(encoding="utf-8"))
        assert persisted["schema"] == 2
        assert persisted["lid_battery"] == "screen-off"
        assert persisted["lid_ac"] == "screen-off"

        # Later explicit opt-in back to suspend on schema=2 is NEVER overwritten
        cfg["lid_battery"] = "suspend"
        mod.save_config(cfg, legacy)
        reloaded = mod.load_config(legacy, home=root)
        assert reloaded["schema"] == 2
        assert reloaded["lid_battery"] == "suspend"
        assert reloaded["lid_ac"] == "screen-off"

        # Legacy non-default choice (hibernate) is preserved during v1 -> v2 migration
        custom_legacy = root / "power-custom.json"
        custom_legacy.write_text(json.dumps({"lid_battery": "hibernate", "lid_ac": "ignore"}), encoding="utf-8")
        cfg_c = mod.load_config(custom_legacy, home=root)
        assert cfg_c["schema"] == 2
        assert cfg_c["lid_battery"] == "hibernate"
        assert cfg_c["lid_ac"] == "ignore"


def test_lid_close_open_screen_off_inhibitor_and_closed_lid_guards(monkeypatch):
    mod = _load_power_module()
    with tempfile.TemporaryDirectory(prefix="awnix-lid-evt-") as td:
        root = Path(td)
        bl = root / "backlight"
        d = bl / "nvidia_wmi_ec_backlight"
        d.mkdir(parents=True)
        (d / "brightness").write_text("65\n", encoding="utf-8")
        (d / "max_brightness").write_text("100\n", encoding="utf-8")

        lid_dir = root / "lid"
        (lid_dir / "LID0").mkdir(parents=True)
        lid_state = lid_dir / "LID0" / "state"
        lid_state.write_text("state:      open\n", encoding="utf-8")
        assert mod.read_lid_closed(lid_dir) is False

        calls = []

        def _fake_set(dev, pct):
            calls.append((dev, pct))
            (bl / dev / "brightness").write_text(f"{pct}\n", encoding="utf-8")
            return True

        monkeypatch.setattr(mod, "_set_backlight_pct", _fake_set)
        monkeypatch.setattr(mod.shutil, "which", lambda _name: None)

        cfg = mod.load_config(root / "missing.json", home=root)
        assert mod.should_inhibit_lid_switch(cfg, on_ac=False) is True
        assert mod.should_inhibit_lid_switch(cfg, on_ac=True) is True
        assert mod.should_inhibit_lid_switch(dict(cfg, lid_battery="suspend", stay_awake=False), on_ac=False) is False

        st_file = root / "screen-brightness.json"
        # Lid closes -> screen turns off without sleeping
        lid_state.write_text("state:      closed\n", encoding="utf-8")
        assert mod.read_lid_closed(lid_dir) is True
        r_close = mod.handle_lid_close(cfg, on_ac=False, backlight_dir=bl, state_file=st_file)
        assert r_close["ok"] is True
        assert r_close["action"] == "screen-off"
        assert calls == [("nvidia_wmi_ec_backlight", 0)]

        # While lid is closed, swayidle screen-dim & stray screen-wake must NOT turn backlight back on
        calls.clear()
        r_dim = mod.run_screen_dim(backlight_dir=bl, state_file=st_file, lid_dir=lid_dir)
        assert r_dim["ok"] is True and r_dim.get("skipped") == "lid_closed"
        assert calls == []

        r_wake_closed = mod.run_screen_wake(backlight_dir=bl, state_file=st_file, lid_dir=lid_dir)
        assert r_wake_closed["ok"] is True and r_wake_closed.get("skipped_backlight") == "lid_closed"
        assert calls == []

        # Lid opens -> restores exact saved 65%, and a duplicate wake call does NOT clobber 65% to 80%
        lid_state.write_text("state:      open\n", encoding="utf-8")
        r_open = mod.handle_lid_open(cfg, on_ac=False, backlight_dir=bl, state_file=st_file, lid_dir=lid_dir)
        assert r_open["ok"] is True
        assert r_open["screen"]["restored"]["nvidia_wmi_ec_backlight"] == 65
        assert calls == [("nvidia_wmi_ec_backlight", 65)]

        calls.clear()
        r_open_dup = mod.handle_lid_open(cfg, on_ac=False, backlight_dir=bl, state_file=st_file, lid_dir=lid_dir)
        assert r_open_dup["ok"] is True
        assert r_open_dup["screen"]["restored"]["nvidia_wmi_ec_backlight"] == 65
        assert calls == []

