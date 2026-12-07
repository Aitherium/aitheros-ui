"""Regression tests verifying awnix-open-app & awnix-mission-control pull docked special:hotbar windows onto active workspace."""
from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

BIN_DIR = Path(__file__).resolve().parent.parent


def _make_fake_hyprctl(tmp_path: Path, clients: list[dict], active_ws: int = 1) -> tuple[Path, Path]:
    log_file = tmp_path / "hyprctl.log"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    hypr = fake_bin / "hyprctl"
    hypr.write_text(
        f"""#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
with open({str(log_file)!r}, "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
if args[:2] == ["clients", "-j"]:
    print(json.dumps({clients!r}))
elif args[:2] == ["activeworkspace", "-j"]:
    print(json.dumps({{"id": {active_ws}, "name": str({active_ws})}}))
""",
        encoding="utf-8",
    )
    hypr.chmod(hypr.stat().st_mode | stat.S_IXUSR)
    # Fake curl returning healthy for :9446 so mission-control doesn't try starting systemd
    curl = fake_bin / "curl"
    curl.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    curl.chmod(curl.stat().st_mode | stat.S_IXUSR)
    return fake_bin, log_file


def test_open_app_recalls_aitherchat_from_special_hotbar(tmp_path: Path):
    clients = [
        {
            "address": "0x561bfa426240",
            "class": "chrome-127.0.0.1__chat-Default",
            "title": "Aither Command Center · AitherChat DMs",
            "workspace": {"id": -97, "name": "special:hotbar"},
        }
    ]
    fake_bin, log_file = _make_fake_hyprctl(tmp_path, clients, active_ws=1)
    env = dict(os.environ)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    res = subprocess.run(
        ["bash", str(BIN_DIR / "awnix-open-app"), "http://127.0.0.1:9446/chat"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res.returncode == 0
    logged = log_file.read_text(encoding="utf-8")
    assert "movetoworkspacesilent 1,address:0x561bfa426240" in logged
    assert "focuswindow address:0x561bfa426240" in logged


def test_mission_control_recalls_root_not_chat_from_special_hotbar(tmp_path: Path):
    clients = [
        {
            "address": "0x561bfa426240",
            "class": "chrome-127.0.0.1__chat-Default",
            "title": "Aither Command Center · AitherChat DMs",
            "workspace": {"id": -97, "name": "special:hotbar"},
        },
        {
            "address": "0x561bfa429500",
            "class": "chrome-127.0.0.1__-Default",
            "title": "AitherOS — Command Center",
            "workspace": {"id": -97, "name": "special:hotbar"},
        },
    ]
    fake_bin, log_file = _make_fake_hyprctl(tmp_path, clients, active_ws=2)
    env = dict(os.environ)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    res = subprocess.run(
        ["bash", str(BIN_DIR / "awnix-mission-control")],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res.returncode == 0
    logged = log_file.read_text(encoding="utf-8")
    assert "movetoworkspacesilent 2,address:0x561bfa429500" in logged
    assert "0x561bfa426240" not in logged
