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

import re
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parents[1]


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
    missing = []
    for unit_path in service_files:
        text = unit_path.read_text(encoding="utf-8")
        unit_sec = _unit_section(text, "Unit")
        if "ConditionUser=!root" not in unit_sec:
            missing.append(unit_path.name)
    assert not missing, (
        "All systemd user services must declare ConditionUser=!root under [Unit] "
        f"so sudo -> user@0.service never launches desktop/agent units as root: {missing}"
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
