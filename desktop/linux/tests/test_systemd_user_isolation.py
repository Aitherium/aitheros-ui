"""Regression tests preventing root/cross-UID systemd user-unit collisions.

Root cause (2026-12-23 on multi-user awnix hosts such as garg-jason):
- User services installed into `/etc/systemd/user/default.target.wants/` without
  `ConditionUser=!root` start inside `user@0.service` whenever any interactive
  user runs `sudo ...` (e.g. a 60s Waybar/mesh health probe running `sudo podman`).
- `awnix-waybar-top.service` then ran unscoped `pkill -f "^/usr/bin/waybar ..."`
  as UID 0 (root), SIGTERM-killing the real desktop user's Waybar 3x per minute
  and causing continuous flashing/restarts.
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import re
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load_script_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _unit_section(text: str, section: str) -> str:
    in_sec = False
    lines = []
    header = f"[{section}]"
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("[") and line.endswith("]"):
            in_sec = line == header
            continue
        if in_sec:
            lines.append(line)
    return "\n".join(lines)


def test_all_user_service_units_guard_against_root():
    service_files = sorted(LINUX_DIR.glob("*.service"))
    assert service_files, "expected systemd user .service files in desktop/linux"
    fc = _load_script_module("awnix_fleet_checkin_unit_scope", LINUX_DIR / "awnix-fleet-checkin")
    user_units = set(getattr(fc, "SYSTEMD_USER_FILES", ()))
    missing = []
    misplaced_system = []
    for unit_path in service_files:
        text = unit_path.read_text(encoding="utf-8")
        install_sec = _unit_section(text, "Install")
        if "WantedBy=multi-user.target" in install_sec:
            # System-scope units (installed only to /etc/systemd/system/) intentionally run as root at cold boot.
            if unit_path.name in user_units:
                misplaced_system.append(unit_path.name)
            continue
        unit_sec = _unit_section(text, "Unit")
        if "ConditionUser=!root" not in unit_sec:
            missing.append(unit_path.name)
    assert not misplaced_system, (
        "System-scope multi-user.target units must NEVER be listed in SYSTEMD_USER_FILES: "
        f"{misplaced_system}"
    )
    assert not missing, (
        "All systemd user services must declare ConditionUser=!root under [Unit] "
        f"so sudo -> user@0.service never launches desktop/agent units as root: {missing}"
    )


def test_all_user_timer_units_guard_against_root():
    timer_files = sorted(LINUX_DIR.glob("*.timer"))
    assert timer_files, "expected systemd user .timer files in desktop/linux"
    missing = []
    for unit_path in timer_files:
        text = unit_path.read_text(encoding="utf-8")
        unit_sec = _unit_section(text, "Unit")
        if "ConditionUser=!root" not in unit_sec:
            missing.append(unit_path.name)
    assert not missing, (
        "All systemd user timers must declare ConditionUser=!root under [Unit] "
        f"so sudo -> user@0.service never starts timers as root: {missing}"
    )


def test_service_unit_pkill_commands_are_uid_scoped():
    service_files = sorted(LINUX_DIR.glob("*.service"))
    unscoped = []
    for unit_path in service_files:
        text = unit_path.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), 1):
            if "pkill" in line and not line.lstrip().startswith("#"):
                if not re.search(r"pkill\b[^\n]*\s-u\s+%U\b", line):
                    unscoped.append(f"{unit_path.name}:{lineno}: {line.strip()}")
    assert not unscoped, (
        "Every pkill inside a systemd user unit MUST pass `-u %U` so one user's "
        f"service restart cannot kill another user's Waybar/daemon: {unscoped}"
    )


def test_waybar_and_taskbar_services_explicitly_isolated():
    for name in ("awnix-waybar-top.service", "awnix-taskbar-top.service"):
        text = (LINUX_DIR / name).read_text(encoding="utf-8")
        assert "ConditionUser=!root" in _unit_section(text, "Unit")
        assert "/usr/bin/pkill -u %U -f" in text
        assert "/usr/bin/pkill -f" not in text


def test_fleet_checkin_heals_unguarded_global_usr_lib_units_and_ignores_os_units(tmp_path: Path):
    fc = _load_script_module("awnix_fleet_checkin_iso", LINUX_DIR / "awnix-fleet-checkin")
    usr_lib = tmp_path / "usr_lib"
    etc_dir = tmp_path / "etc_user"
    usr_lib.mkdir()
    etc_dir.mkdir()
    (etc_dir / "default.target.wants").mkdir()

    # Unguarded bootc-baked units (like pre-PR-#55 images)
    (usr_lib / "awnix-waybar-top.service").write_text(
        "[Unit]\nDescription=Waybar\n[Service]\nExecStartPre=-/usr/bin/pkill -f waybar\n",
        encoding="utf-8",
    )
    (usr_lib / "awrise.timer").write_text(
        "[Unit]\nDescription=awrise\n[Timer]\nOnUnitActiveSec=60\n",
        encoding="utf-8",
    )
    # Already-guarded unit in /usr/lib must be skipped
    (usr_lib / "awnix-already-ok.service").write_text(
        "[Unit]\nDescription=OK\nConditionUser=!root\n[Service]\nExecStart=/bin/true\n",
        encoding="utf-8",
    )
    # OS base units must NEVER be touched
    (usr_lib / "dbus.service").write_text(
        "[Unit]\nDescription=D-Bus\n[Service]\nExecStart=/usr/bin/dbus-broker\n",
        encoding="utf-8",
    )
    (etc_dir / "default.target.wants" / "awnix-waybar-top.service").symlink_to(
        usr_lib / "awnix-waybar-top.service"
    )

    # Dry run reports pending without writing
    dry = fc._ensure_global_user_units_no_root_guard(
        dry_run=True, usr_lib_user_dir=usr_lib, etc_user_dir=etc_dir
    )
    assert dry["status"] == "would_guard"
    assert dry["pending"] == ["awnix-waybar-top.service", "awrise.timer"]
    assert not (etc_dir / "awnix-waybar-top.service.d").exists()

    # Apply writes drop-ins directly in writable etc_dir
    res = fc._ensure_global_user_units_no_root_guard(
        dry_run=False, usr_lib_user_dir=usr_lib, etc_user_dir=etc_dir
    )
    assert res["ok"] is True
    assert res["status"] == "guarded_direct"
    assert res["guarded"] == ["awnix-waybar-top.service", "awrise.timer"]
    dropin = etc_dir / "awnix-waybar-top.service.d" / "10-awnix-no-root.conf"
    assert dropin.is_file()
    assert "ConditionUser=!root" in _unit_section(dropin.read_text(encoding="utf-8"), "Unit")
    assert not (etc_dir / "dbus.service.d").exists()
    assert not (etc_dir / "awnix-already-ok.service.d").exists()

    # Second run is completely idempotent
    res2 = fc._ensure_global_user_units_no_root_guard(
        dry_run=False, usr_lib_user_dir=usr_lib, etc_user_dir=etc_dir
    )
    assert res2["status"] == "already_guarded"
    assert res2["guarded"] == []
    assert res2["pending"] == []


def test_fleet_checkin_global_guard_uses_sudo_without_preserve_env_when_etc_readonly(
    tmp_path: Path, monkeypatch
):
    fc = _load_script_module("awnix_fleet_checkin_sudo", LINUX_DIR / "awnix-fleet-checkin")
    usr_lib = tmp_path / "usr_lib"
    etc_dir = tmp_path / "etc_user"
    usr_lib.mkdir()
    etc_dir.mkdir()
    (usr_lib / "awnix-waybar-top.service").write_text(
        "[Unit]\nDescription=Waybar\n[Service]\nExecStart=/usr/bin/waybar\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(fc.os, "access", lambda *_a, **_kw: False)
    monkeypatch.setattr(fc.shutil, "which", lambda cmd: "/usr/bin/sudo" if cmd == "sudo" else None)
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return 0, "", ""

    res = fc._ensure_global_user_units_no_root_guard(
        dry_run=False, usr_lib_user_dir=usr_lib, etc_user_dir=etc_dir, run_cmd=fake_run
    )
    assert res["status"] == "guarded_sudo"
    assert res["guarded"] == ["awnix-waybar-top.service"]
    assert len(calls) == 1
    cmd = calls[0]
    assert cmd[:4] == ["sudo", "-n", "/bin/sh", "-c"]
    assert "--preserve-env" not in " ".join(cmd)
    assert "awnix-waybar-top.service" in cmd

    # Fails soft if sudo -n is denied
    def denied_run(argv, **kwargs):
        return 1, "", "sudo: a password is required"

    res_denied = fc._ensure_global_user_units_no_root_guard(
        dry_run=False, usr_lib_user_dir=usr_lib, etc_user_dir=etc_dir, run_cmd=denied_run
    )
    assert res_denied["ok"] is True
    assert res_denied["status"] == "skipped_no_sudo"
    assert res_denied["pending"] == ["awnix-waybar-top.service"]


def test_awnix_doctor_detects_unguarded_global_user_units(tmp_path: Path):
    doc = _load_script_module("awnix_doctor_iso", LINUX_DIR / "awnix-doctor")
    usr_lib = tmp_path / "usr_lib"
    etc_dir = tmp_path / "etc_user"
    usr_lib.mkdir()
    etc_dir.mkdir()
    (usr_lib / "awnix-waybar-top.service").write_text(
        "[Unit]\nDescription=Waybar\n[Service]\nExecStart=/usr/bin/waybar\n",
        encoding="utf-8",
    )
    bad = doc.check_global_systemd_root_isolation(usr_lib_user_dir=usr_lib, etc_user_dir=etc_dir)
    assert bad["status"] == "fail"
    assert "awnix-waybar-top.service" in bad["unguarded_units"]

    dropin_dir = etc_dir / "awnix-waybar-top.service.d"
    dropin_dir.mkdir()
    (dropin_dir / "10-awnix-no-root.conf").write_text("[Unit]\nConditionUser=!root\n", encoding="utf-8")
    good = doc.check_global_systemd_root_isolation(usr_lib_user_dir=usr_lib, etc_user_dir=etc_dir)
    assert good["status"] == "pass"
    assert good["unguarded_units"] == []


def test_wayland_gui_user_units_guard_headless_crash_loops():
    """Headless nodes (e.g. DGX Spark) must exit 77 once instead of infinite restart loops."""
    for unit_name in (
        "awnix-waybar-top.service",
        "awnix-hearth-desktop.service",
        "awnix-stage.service",
        "awnix-gestures.service",
    ):
        text = (LINUX_DIR / unit_name).read_text(encoding="utf-8")
        assert "RestartPreventExitStatus=77" in text, f"{unit_name} missing RestartPreventExitStatus=77"
        assert "exit 77" in text, f"{unit_name} missing headless Wayland exit 77 guard"

