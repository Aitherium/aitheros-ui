#!/usr/bin/env python3
"""Tests for awnix0 boot-persistence, awzeal wrapper/unit portability, and systemd drop-in convergence."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Any, List, Sequence, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
CHECKIN_SCRIPT = LINUX_DIR / "awnix-fleet-checkin"
DROPINS_DIR = LINUX_DIR / "systemd-dropins"

EXPECTED_AWZEAL_UNITS = (
    "awzeal-local-gpu.service",
    "awzeal-orchestrator.service",
    "awzeal-35b-128e-omni.service",
    "awzeal-v2-5070.service",
    "awzeal-aitherbits-4b-omni.service",
    "awzeal-aitherbits-4b.service",
    "awzeal-loyal-6gb-5070.service",
    "awzeal-sana-local.service",
)

EXPECTED_AWZEAL_DROPINS = (
    "awzeal-35b-128e-omni.service.d/30-fallback-orchestrator.conf",
    "awzeal-35b-128e-omni.service.d/99-awnix-v2-128e-256k.conf",
    "awzeal-orchestrator.service.d/30-usage-ledger-shim.conf",
    "awzeal-orchestrator.service.d/99-tq2-256k.conf",
    "awzeal-sana-local.service.d/20-awnix-memguard.conf",
    "awzeal-v2-5070.service.d/20-awnix-memguard.conf",
    "awzeal-v2-5070.service.d/30-fallback-orchestrator.conf",
)


def _load_checkin(name: str = "awnix_fleet_checkin_boot_dropins"):
    loader = importlib.machinery.SourceFileLoader(name, str(CHECKIN_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_awzeal_local_gpu_and_peer_units_have_install_target_and_portable_paths() -> None:
    for unit_name in EXPECTED_AWZEAL_UNITS:
        p = LINUX_DIR / unit_name
        assert p.is_file(), f"Missing tracked unit: {unit_name}"
        raw = p.read_bytes()
        assert b"\r" not in raw, f"CRLF in {unit_name}"
        text = raw.decode("utf-8")
        assert "/home/wzns" not in text, f"Hardcoded /home/wzns in {unit_name}"
        assert "[Install]" in text, f"Missing [Install] in {unit_name}"
        assert "WantedBy=default.target" in text, f"Missing WantedBy=default.target in {unit_name}"

    local_gpu = (LINUX_DIR / "awzeal-local-gpu.service").read_text(encoding="utf-8")
    assert "Conflicts=" in local_gpu
    assert "awzeal-orchestrator.service" in local_gpu
    assert "awzeal-35b-128e-omni.service" in local_gpu

    orch = (LINUX_DIR / "awzeal-orchestrator.service").read_text(encoding="utf-8")
    assert "awzeal-local-gpu.service" in orch
    assert "ExecStart=%h/.local/bin/awzeal-orchestrator-serve" in orch


def test_awzeal_orchestrator_serve_wrapper_is_portable_and_valid_bash() -> None:
    wrapper = LINUX_DIR / "awzeal-orchestrator-serve"
    assert wrapper.is_file()
    raw = wrapper.read_bytes()
    assert b"\r" not in raw
    text = raw.decode("utf-8")
    assert "/home/wzns" not in text, "awzeal-orchestrator-serve must use ${HOME} instead of /home/wzns"
    assert "${HOME}/dev/awzeal-core-swarm/python/awzeal_serve.py" in text
    assert (wrapper.stat().st_mode & 0o111) != 0, "awzeal-orchestrator-serve must be executable"
    chk = subprocess.run(["bash", "-n", str(wrapper)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, chk.stderr


def test_awzeal_systemd_dropins_tracked_portable_and_converged_by_fleet_checkin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_checkin("fc_awzeal_dropins")

    assert "awzeal-orchestrator-serve" in mod.BIN_FILES
    for unit_name in EXPECTED_AWZEAL_UNITS:
        assert unit_name in mod.SYSTEMD_USER_FILES, f"{unit_name} missing from SYSTEMD_USER_FILES"

    for rel in EXPECTED_AWZEAL_DROPINS:
        src = DROPINS_DIR / rel
        assert src.is_file(), f"Missing tracked drop-in: {rel}"
        raw = src.read_bytes()
        assert b"\r" not in raw, f"CRLF in {rel}"
        text = raw.decode("utf-8")
        assert "/home/wzns" not in text, f"Hardcoded /home/wzns in {rel}"

    fake_home = tmp_path / "home"
    plan = mod._collect_artifact_plan(LINUX_DIR, fake_home)
    labels = {item[4] for item in plan}
    assert "bin/awzeal-orchestrator-serve" in labels
    for unit_name in EXPECTED_AWZEAL_UNITS:
        assert f"systemd/{unit_name}" in labels
    for rel in EXPECTED_AWZEAL_DROPINS:
        assert f"systemd/{rel}" in labels

    # Full local convergence dry-run/apply installs wrapper, units, and all drop-ins and triggers daemon-reload
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None)
    systemctl_cmds: List[List[str]] = []

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            systemctl_cmds.append(list(argv))
            if "is-active" in argv:
                return (3, "inactive", "")
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    rc, rec = mod.run_checkin(
        trigger="manual",
        source_dir=LINUX_DIR.parent.parent,
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert "daemon-reload" in rec["reloaded_units"]
    assert (fake_home / ".local" / "bin" / "awzeal-orchestrator-serve").is_file()
    assert ((fake_home / ".local" / "bin" / "awzeal-orchestrator-serve").stat().st_mode & 0o111) != 0
    for unit_name in EXPECTED_AWZEAL_UNITS:
        assert (fake_home / ".config" / "systemd" / "user" / unit_name).is_file()
    for rel in EXPECTED_AWZEAL_DROPINS:
        assert (fake_home / ".config" / "systemd" / "user" / rel).is_file()


def test_fleet_checkin_never_stomps_active_awzeal_local_gpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_checkin("fc_local_gpu_guard")
    fake_home = tmp_path / "home"
    models = fake_home / ".local" / "share" / "awnix" / "models"
    models.mkdir(parents=True)
    # Present v2-5070 GGUF on disk — without guard, default fallback would try to enable --now awzeal-v2-5070.service
    (models / "AitherZeal-35B-v2-PTQ1_0-MoTE.gguf").write_bytes(b"gguf")

    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None)
    enabled_or_started: List[List[str]] = []

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            if "is-active" in argv:
                unit = argv[-1]
                if unit == "awzeal-local-gpu.service":
                    return (0, "active", "")
                return (3, "inactive", "")
            if "enable" in argv or "start" in argv or "restart" in argv:
                enabled_or_started.append(list(argv))
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    rc, _ = mod.run_checkin(
        trigger="timer",
        source_dir=LINUX_DIR.parent.parent,
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert not any("awzeal-v2-5070.service" in cmd for cmd in enabled_or_started)
