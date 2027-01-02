"""Unit tests for Phase 1 fleet provisioning: awrise drop-in, dream wake, sync, watchdog audit."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from typing import Any, Dict, List, Sequence, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
CHECKIN_SCRIPT = LINUX_DIR / "awnix-fleet-checkin"


def _load_checkin_module(name: str = "awnix_fleet_checkin_dream_awrise"):
    loader = importlib.machinery.SourceFileLoader(name, str(CHECKIN_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _make_executable(path: Path, content: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test Bot",
        "GIT_AUTHOR_EMAIL": "bot@aitherium.com",
        "GIT_COMMITTER_NAME": "Test Bot",
        "GIT_COMMITTER_EMAIL": "bot@aitherium.com",
    }
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return proc.stdout.strip()


def _init_minimal_ui_repo(tmp_path: Path) -> Path:
    bare = tmp_path / "aitheros-ui.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    work = tmp_path / "author"
    subprocess.run(["git", "clone", str(bare), str(work)], check=True, capture_output=True)
    _git(work, "checkout", "-B", "main")
    ld = work / "desktop" / "linux"
    ld.mkdir(parents=True)
    (ld / "awnix-fleet-checkin").write_text(
        "#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8"
    )
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "init")
    _git(work, "push", "origin", "main")
    return bare


# ---------------------------------------------------------------------------
# 1. ensure_aitherd_awrise_bin_dropin()
# ---------------------------------------------------------------------------


def test_awrise_dropin_converges_reloads_restarts_and_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_checkin_module("fc_awrise_dropin_ok")
    monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)

    fake_home = tmp_path / "home"
    local_bin = _make_executable(fake_home / ".local" / "bin" / "awrise")
    sys_bin = _make_executable(tmp_path / "usr" / "bin" / "awrise")

    calls: List[List[str]] = []

    def fake_run(argv: Sequence[str], timeout: int = 15, env: Any = None) -> Tuple[int, str, str]:
        calls.append(list(argv))
        if argv == [str(local_bin), "--version"]:
            return (0, "awrise 0.6.4\n", "")
        if argv == [str(sys_bin), "--version"]:
            return (0, "awrise 0.6.2\n", "")
        if list(argv[:3]) == ["systemctl", "--user", "daemon-reload"]:
            return (0, "", "")
        if list(argv[:4]) == ["systemctl", "--user", "is-active", "aitherd-user.service"]:
            return (0, "active\n", "")
        if list(argv[:4]) == ["systemctl", "--user", "restart", "aitherd-user.service"]:
            return (0, "", "")
        return (1, "", "unexpected")

    # Dry run first: no file written, no systemctl calls.
    res_dry = mod.ensure_aitherd_awrise_bin_dropin(
        fake_home,
        dry_run=True,
        run_cmd=fake_run,
        system_awrise_bins=(sys_bin,),
    )
    assert res_dry["ok"] is True
    assert res_dry["status"] == "would_converge"
    assert res_dry["changed"] is True
    assert res_dry["local_version"] == "0.6.4"
    assert res_dry["system_version"] == "0.6.2"
    dropin = (
        fake_home
        / ".config"
        / "systemd"
        / "user"
        / "aitherd-user.service.d"
        / "70-awrise-bin.conf"
    )
    assert not dropin.exists()
    assert not any(c[0] == "systemctl" for c in calls)

    # Real run: writes drop-in, reloads systemd, restarts active aitherd-user.
    calls.clear()
    res1 = mod.ensure_aitherd_awrise_bin_dropin(
        fake_home,
        dry_run=False,
        run_cmd=fake_run,
        system_awrise_bins=(sys_bin,),
    )
    assert res1["ok"] is True
    assert res1["status"] == "converged"
    assert res1["changed"] is True
    assert res1["reloaded"] is True
    assert res1["restarted"] is True
    assert dropin.is_file()
    content = dropin.read_text(encoding="utf-8")
    assert f"Environment=AWRISE_BIN={local_bin}" in content
    assert "[Service]" in content

    # Second run: strictly idempotent, zero systemctl calls.
    calls.clear()
    res2 = mod.ensure_aitherd_awrise_bin_dropin(
        fake_home,
        dry_run=False,
        run_cmd=fake_run,
        system_awrise_bins=(sys_bin,),
    )
    assert res2["ok"] is True
    assert res2["status"] == "up_to_date"
    assert res2["changed"] is False
    assert res2["reloaded"] is False
    assert res2["restarted"] is False
    assert not any(c[0] == "systemctl" for c in calls)


def test_awrise_dropin_skips_when_system_equal_or_newer_or_local_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_checkin_module("fc_awrise_dropin_skip")
    monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)

    fake_home = tmp_path / "home"
    res_missing = mod.ensure_aitherd_awrise_bin_dropin(fake_home, system_awrise_bins=())
    assert res_missing["status"] == "skipped_missing_local_awrise"
    assert res_missing["changed"] is False

    local_bin = _make_executable(fake_home / ".local" / "bin" / "awrise")
    sys_bin = _make_executable(tmp_path / "usr" / "bin" / "awrise")

    def fake_equal(argv: Sequence[str], timeout: int = 15, env: Any = None) -> Tuple[int, str, str]:
        if argv == [str(local_bin), "--version"]:
            return (0, "awrise 0.6.4\n", "")
        if argv == [str(sys_bin), "--version"]:
            return (0, "awrise 0.6.4\n", "")
        return (1, "", "unexpected")

    res_eq = mod.ensure_aitherd_awrise_bin_dropin(
        fake_home, run_cmd=fake_equal, system_awrise_bins=(sys_bin,)
    )
    assert res_eq["status"] == "skipped_system_newer_or_equal"
    assert res_eq["changed"] is False

    # Legacy system binary lacking --version (like dgx-spark) still loses to local 0.6.4.
    def fake_legacy(
        argv: Sequence[str], timeout: int = 15, env: Any = None
    ) -> Tuple[int, str, str]:
        if argv == [str(local_bin), "--version"]:
            return (0, "awrise 0.6.4\n", "")
        if argv == [str(sys_bin), "--version"]:
            return (2, "", "awrise: error: unrecognized arguments: --version")
        if list(argv[:3]) == ["systemctl", "--user", "daemon-reload"]:
            return (1, "", "Failed to connect to bus: No medium found")
        return (0, "", "")

    res_legacy = mod.ensure_aitherd_awrise_bin_dropin(
        fake_home, run_cmd=fake_legacy, system_awrise_bins=(sys_bin,)
    )
    assert res_legacy["ok"] is True
    assert res_legacy["status"] == "converged"
    assert res_legacy["changed"] is True
    assert res_legacy["reloaded"] is False
    assert res_legacy["system_version"] is None

    # Root skips cleanly.
    monkeypatch.setattr(mod.os, "geteuid", lambda: 0)
    res_root = mod.ensure_aitherd_awrise_bin_dropin(fake_home, run_cmd=fake_legacy)
    assert res_root["status"] == "skipped_root"
    assert res_root["changed"] is False


# ---------------------------------------------------------------------------
# 2. compute_dream_cycle_stagger_at() & ensure_dream_cycle_wake()
# ---------------------------------------------------------------------------


def test_dream_cycle_stagger_deterministic_and_bounded() -> None:
    mod = _load_checkin_module("fc_dream_stagger")
    hosts = [
        "awnix0",
        "DESKTOP-EG38V5F",
        "dgx-spark",
        "awnix-garg",
        "garg-jason",
        "garg-desktop",
        *[f"fleet-node-{i:02d}" for i in range(40)],
    ]
    seen_times = set()
    for host in hosts:
        at1 = mod.compute_dream_cycle_stagger_at(host)
        at2 = mod.compute_dream_cycle_stagger_at(host)
        assert at1 == at2
        hh, mm = (int(part) for part in at1.split(":"))
        total_min = hh * 60 + mm
        assert 150 <= total_min < 240, f"{host} -> {at1} outside 02:30-03:59 UTC"
        expected_offset = int(hashlib.sha256(host.encode("utf-8")).hexdigest(), 16) % 90
        expected_total = 150 + expected_offset
        assert total_min == expected_total
        seen_times.add(at1)
    assert len(seen_times) >= 20


def test_ensure_dream_cycle_wake_registers_and_preserves_customizations(tmp_path: Path) -> None:
    mod = _load_checkin_module("fc_dream_wake")
    fake_home = tmp_path / "home"
    aw_bin = _make_executable(fake_home / ".local" / "bin" / "awrise")
    dream_py = fake_home / "dev" / "AitherOS" / "AitherOS" / "lib" / "memory" / "dream_cycle.py"
    dream_py.parent.mkdir(parents=True, exist_ok=True)
    dream_py.write_text("# dream_cycle stub\n", encoding="utf-8")
    bearer = fake_home / ".aither" / "harness_token"
    bearer.parent.mkdir(parents=True, exist_ok=True)
    bearer.write_text("tok\n", encoding="utf-8")

    jobs_store: Dict[str, Any] = {}
    add_invocations: List[List[str]] = []

    def fake_run(argv: Sequence[str], timeout: int = 15, env: Any = None) -> Tuple[int, str, str]:
        if list(argv) == [str(aw_bin), "--version"]:
            return (0, "awrise 0.6.4\n", "")
        if list(argv) == [str(aw_bin), "list", "--json"]:
            assert env is not None
            assert env["AWRISE_HOME"] == str(fake_home / ".aither" / "awrise")
            return (0, json.dumps(jobs_store), "")
        if list(argv[:2]) == [str(aw_bin), "add"]:
            add_invocations.append(list(argv))
            name = argv[argv.index("--name") + 1]
            jobs_store[name] = {
                "at": argv[argv.index("--at") + 1],
                "every": argv[argv.index("--every") + 1],
                "missed": argv[argv.index("--missed") + 1],
                "executor": argv[argv.index("--executor") + 1],
                "run": argv[argv.index("--run") + 1],
                "enabled": True,
                "report": {
                    "relay": argv[argv.index("--report-relay") + 1],
                    "card_after": int(argv[argv.index("--card-after") + 1]),
                },
            }
            return (0, f"Added {name}\n", "")
        return (1, "", f"unexpected: {argv}")

    expected_at = mod.compute_dream_cycle_stagger_at("dgx-spark")

    # Dry run predicts registration without invoking add.
    res_dry = mod.ensure_dream_cycle_wake(
        fake_home,
        hostname="dgx-spark",
        dry_run=True,
        allow_system_paths=False,
        run_cmd=fake_run,
    )
    assert res_dry["status"] == "would_register"
    assert res_dry["changed"] is True
    assert res_dry["at"] == expected_at
    assert add_invocations == []

    # Real run registers with all required flags.
    res1 = mod.ensure_dream_cycle_wake(
        fake_home,
        hostname="dgx-spark",
        dry_run=False,
        allow_system_paths=False,
        run_cmd=fake_run,
    )
    assert res1["ok"] is True
    assert res1["status"] == "registered"
    assert res1["changed"] is True
    assert res1["at"] == expected_at
    assert len(add_invocations) == 1
    cmd = add_invocations[0]
    assert "--every" in cmd and cmd[cmd.index("--every") + 1] == "24h"
    assert "--at" in cmd and cmd[cmd.index("--at") + 1] == expected_at
    assert "--missed" in cmd and cmd[cmd.index("--missed") + 1] == "skip"
    assert "--executor" in cmd and cmd[cmd.index("--executor") + 1] == "session"
    assert "--report-relay" in cmd and cmd[cmd.index("--report-relay") + 1] == "#decisions"
    assert "--card-after" in cmd and cmd[cmd.index("--card-after") + 1] == "1"
    assert "--bearer-file" in cmd and cmd[cmd.index("--bearer-file") + 1] == str(bearer)

    # User customizes --at and --run; second checkin MUST NOT overwrite!
    jobs_store["dream-cycle-nightly"]["at"] = "03:45"
    jobs_store["dream-cycle-nightly"]["run"] = "custom user prompt"
    res2 = mod.ensure_dream_cycle_wake(
        fake_home,
        hostname="dgx-spark",
        dry_run=False,
        allow_system_paths=False,
        run_cmd=fake_run,
    )
    assert res2["status"] == "already_registered"
    assert res2["changed"] is False
    assert res2["at"] == "03:45"
    assert jobs_store["dream-cycle-nightly"]["run"] == "custom user prompt"
    assert len(add_invocations) == 1

    # User explicitly disables the job; checkin preserves disabled state.
    jobs_store["dream-cycle-nightly"]["enabled"] = False
    res3 = mod.ensure_dream_cycle_wake(
        fake_home,
        hostname="dgx-spark",
        dry_run=False,
        allow_system_paths=False,
        run_cmd=fake_run,
    )
    assert res3["status"] == "preserved_disabled"
    assert res3["changed"] is False
    assert res3["enabled"] is False


def test_ensure_dream_cycle_wake_skips_old_awrise_or_missing_script(tmp_path: Path) -> None:
    mod = _load_checkin_module("fc_dream_wake_skip")
    fake_home = tmp_path / "home"

    res_no_script = mod.ensure_dream_cycle_wake(
        fake_home, hostname="awnix0", allow_system_paths=False
    )
    assert res_no_script["status"] == "skipped_dream_cycle_missing"
    assert res_no_script["changed"] is False

    dream_py = fake_home / "dev" / "AitherOS" / "AitherOS" / "lib" / "memory" / "dream_cycle.py"
    dream_py.parent.mkdir(parents=True, exist_ok=True)
    dream_py.write_text("# stub\n", encoding="utf-8")
    old_aw = _make_executable(fake_home / ".local" / "bin" / "awrise")

    def fake_old(argv: Sequence[str], timeout: int = 10, env: Any = None) -> Tuple[int, str, str]:
        if list(argv) == [str(old_aw), "--version"]:
            return (0, "awrise 0.6.2\n", "")
        return (1, "", "unexpected")

    res_old = mod.ensure_dream_cycle_wake(
        fake_home, hostname="awnix0", allow_system_paths=False, run_cmd=fake_old
    )
    assert res_old["ok"] is True
    assert res_old["status"] == "skipped_awrise_too_old"
    assert res_old["awrise_version"] == "0.6.2"
    assert res_old["changed"] is False


# ---------------------------------------------------------------------------
# 3. sync_fleet_dream_memories()
# ---------------------------------------------------------------------------


def test_sync_fleet_dream_memories_noop_when_absent_or_legacy_cli(tmp_path: Path) -> None:
    mod = _load_checkin_module("fc_dream_sync_noop")
    fake_home = tmp_path / "home"

    res_missing = mod.sync_fleet_dream_memories(
        fake_home, hostname="awnix0", allow_system_paths=False
    )
    assert res_missing["ok"] is True
    assert res_missing["status"] == "skipped_dream_cycle_missing"
    assert res_missing["changed"] is False

    legacy_script = (
        fake_home / "dev" / "AitherOS" / "AitherOS" / "lib" / "memory" / "dream_cycle.py"
    )
    legacy_script.parent.mkdir(parents=True, exist_ok=True)
    legacy_script.write_text(
        "import argparse\n"
        "ap = argparse.ArgumentParser()\n"
        "ap.add_argument('--mode', default='auto')\n"
        "ap.parse_args()\n",
        encoding="utf-8",
    )

    res_legacy = mod.sync_fleet_dream_memories(
        fake_home,
        hostname="awnix0",
        python_bin=sys.executable,
        allow_system_paths=False,
    )
    assert res_legacy["ok"] is True
    assert res_legacy["status"] == "skipped_unsupported_cli"
    assert res_legacy["changed"] is False


def test_sync_fleet_dream_memories_roundtrip_and_fail_open(tmp_path: Path) -> None:
    mod = _load_checkin_module("fc_dream_sync_rt")
    fake_home = tmp_path / "home"
    dream_script = fake_home / "dev" / "AitherOS" / "AitherOS" / "lib" / "memory" / "dream_cycle.py"
    dream_script.parent.mkdir(parents=True, exist_ok=True)
    dream_script.write_text(
        "import argparse, json, pathlib, sys\n"
        "ap = argparse.ArgumentParser()\n"
        "ap.add_argument('--export-bundle', dest='export_bundle')\n"
        "ap.add_argument('--import-bundle', dest='import_bundle')\n"
        "args = ap.parse_args()\n"
        "if args.export_bundle:\n"
        "    p = pathlib.Path(args.export_bundle)\n"
        "    p.write_text(json.dumps({'host': 'awnix0', 'rows': [{'key': 'dream/a'}]}))\n"
        "    print(json.dumps({'action': 'export_bundle', 'path': str(p), 'exported': 1, "
        "'skipped': 0, 'exit_code': 0}))\n"
        "    sys.exit(0)\n"
        "if args.import_bundle:\n"
        "    p = pathlib.Path(args.import_bundle)\n"
        "    if 'corrupt' in p.name:\n"
        "        print('corrupt bundle', file=sys.stderr)\n"
        "        sys.exit(1)\n"
        "    doc = json.loads(p.read_text())\n"
        "    n = len(doc.get('rows') or [])\n"
        "    print(json.dumps({'action': 'import_bundle', 'path': str(p), 'imported': n, "
        "'skipped': 1, 'exit_code': 0}))\n"
        "    sys.exit(0)\n",
        encoding="utf-8",
    )

    sync_dir = fake_home / ".aither" / "dream" / "fleet-sync"
    sync_dir.mkdir(parents=True, exist_ok=True)
    (sync_dir / "dgx-spark.json").write_text(
        json.dumps({"host": "dgx-spark", "rows": [{"key": "dream/s1"}, {"key": "dream/s2"}]}),
        encoding="utf-8",
    )
    (sync_dir / ".hidden.json").write_text("{}", encoding="utf-8")

    # Dry run reads directory without writing local bundle.
    res_dry = mod.sync_fleet_dream_memories(
        fake_home,
        hostname="awnix0",
        dry_run=True,
        python_bin=sys.executable,
        allow_system_paths=False,
    )
    assert res_dry["status"] == "dry_run"
    assert res_dry["peer_bundles_found"] == 1
    assert not (sync_dir / "awnix0.json").exists()

    # Full run with peer exchange hook pulling a second peer bundle.
    def fake_peer_exchange(peer: str, local_bundle: Path, sdir: Path) -> Dict[str, Any]:
        assert local_bundle.is_file()
        (sdir / "DESKTOP-EG38V5F.json").write_text(
            json.dumps({"host": "DESKTOP-EG38V5F", "rows": [{"key": "dream/d1"}]}),
            encoding="utf-8",
        )
        return {
            "peer": peer,
            "ok": True,
            "status": "exchanged",
            "pushed": True,
            "pulled": ["DESKTOP-EG38V5F.json"],
        }

    res = mod.sync_fleet_dream_memories(
        fake_home,
        hostname="awnix0",
        python_bin=sys.executable,
        peers=["root@100.64.0.2"],
        allow_system_paths=False,
        peer_exchange_fn=fake_peer_exchange,
    )
    assert res["ok"] is True
    assert res["status"] == "synced"
    assert res["exported"] == 1
    assert res["imported"] == 3
    assert res["skipped"] == 2
    assert res["changed"] is True
    assert res["peer_bundles_processed"] == ["DESKTOP-EG38V5F.json", "dgx-spark.json"]
    assert len(res["mesh_peers"]) == 1 and res["mesh_peers"][0]["pushed"] is True
    assert (sync_dir / "awnix0.json").is_file()

    # Fail-open when a corrupt peer bundle errors during import.
    (sync_dir / "corrupt-node.json").write_text("not-json", encoding="utf-8")
    res_partial = mod.sync_fleet_dream_memories(
        fake_home,
        hostname="awnix0",
        python_bin=sys.executable,
        is_homeos_isolated=True,
        peers=["root@100.64.0.2"],
        allow_system_paths=False,
        peer_exchange_fn=fake_peer_exchange,
    )
    assert res_partial["ok"] is True
    assert res_partial["status"] == "partial"
    assert res_partial["mesh_peers"] == []  # suppressed by Pure HomeOS isolation
    assert len(res_partial["errors"]) == 1
    assert "DESKTOP-EG38V5F.json" in res_partial["peer_bundles_processed"]
    assert "dgx-spark.json" in res_partial["peer_bundles_processed"]


def test_resolve_dream_sync_peers_sanitizes_and_deduplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_checkin_module("fc_dream_peers")
    fake_home = tmp_path / "home"
    peers_file = fake_home / ".config" / "awnix" / "dream-sync-peers.json"
    peers_file.parent.mkdir(parents=True, exist_ok=True)
    peers_file.write_text(
        json.dumps({"peers": ["wzns@100.64.0.1", "-oProxyCommand=evil", "root@100.64.0.2"]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("AITHER_DREAM_SYNC_PEERS", "wzns@100.64.0.1, bad host;rm -rf /")
    peers = mod._resolve_dream_sync_peers(
        fake_home,
        {"dream_sync_peers": ["root@100.64.0.2", "wzns@100.64.0.3"]},
    )
    assert peers == ["root@100.64.0.2", "wzns@100.64.0.3", "wzns@100.64.0.1"]
    assert mod._resolve_dream_sync_peers(fake_home, {}, is_homeos_isolated=True) == []


# ---------------------------------------------------------------------------
# 4. audit_eusyra_watchdog_convergence()
# ---------------------------------------------------------------------------


def test_audit_eusyra_watchdog_convergence_states(tmp_path: Path) -> None:
    mod = _load_checkin_module("fc_watchdog_audit")

    # 1. Absent on standard laptop nodes.
    missing_unit = tmp_path / "missing" / "aither-eusyra-watchdog.service"
    res_absent = mod.audit_eusyra_watchdog_convergence(unit_path=missing_unit)
    assert res_absent["ok"] is True
    assert res_absent["status"] == "not_present"
    assert res_absent["present"] is False
    assert res_absent["canonical_repo"] == "Aitherium/AitherOS"
    assert res_absent["canonical_script"] == ".DEPLOYMENT/scripts/eusyra_watchdog.py"

    # 2. Untracked scratch drift matching DESKTOP-EG38V5F live layout.
    scratch_root = tmp_path / ".gemini" / "antigravity" / "scratch" / "nvidia-agent-gauntlet"
    wd_py = scratch_root / "gauntlet_agent" / "watchdog.py"
    wd_py.parent.mkdir(parents=True, exist_ok=True)
    wd_py.write_text("# watchdog live copy\n", encoding="utf-8")

    unit_dir = tmp_path / "etc_systemd"
    unit_dir.mkdir()
    unit_file = unit_dir / "aither-eusyra-watchdog.service"
    unit_file.write_text(
        "[Unit]\nDescription=Eusyra Watchdog\n\n"
        "[Service]\n"
        f"WorkingDirectory={scratch_root}\n"
        f"ExecStart={scratch_root}/.venv/bin/python -m gauntlet_agent.watchdog --daemon\n",
        encoding="utf-8",
    )
    dropin_dir = unit_dir / "aither-eusyra-watchdog.service.d"
    dropin_dir.mkdir()
    (dropin_dir / "30-no-microscheduler.conf").write_text(
        "[Service]\n"
        "ExecStart=\n"
        f"ExecStart={scratch_root}/.venv/bin/python -m gauntlet_agent.watchdog "
        "--daemon --targets-json /etc/aither/eusyra-watchdog-targets.json\n",
        encoding="utf-8",
    )
    targets_json = tmp_path / "eusyra-watchdog-targets.json"
    targets_json.write_text(
        json.dumps({"targets": [{"name": "stage"}, {"name": "darkmatter"}, {"name": "kimodo"}]}),
        encoding="utf-8",
    )

    systemctl_seen: List[List[str]] = []

    def fake_sys(argv: Sequence[str], timeout: int = 5, env: Any = None) -> Tuple[int, str, str]:
        systemctl_seen.append(list(argv))
        assert argv == ["systemctl", "is-active", "aither-eusyra-watchdog.service"]
        return (0, "active\n", "")

    res_drift = mod.audit_eusyra_watchdog_convergence(
        unit_path=unit_file,
        dropin_dir=dropin_dir,
        targets_json_path=targets_json,
        run_cmd=fake_sys,
    )
    assert res_drift["ok"] is True
    assert res_drift["status"] == "untracked_scratch_drift"
    assert res_drift["present"] is True
    assert res_drift["changed"] is False
    assert res_drift["active"] is True
    assert res_drift["scratch_bound"] is True
    assert res_drift["targets_json_valid"] is True
    assert res_drift["target_count"] == 3
    assert res_drift["microscheduler_guarded"] is True
    assert res_drift["watchdog_sha256"] == hashlib.sha256(wd_py.read_bytes()).hexdigest()
    assert res_drift["dropins"] == ["30-no-microscheduler.conf"]
    assert len(systemctl_seen) == 1

    # 3. MicroScheduler regression (#20142 guard).
    targets_json.write_text(
        json.dumps({"targets": [{"name": "stage"}, {"name": "microscheduler"}]}),
        encoding="utf-8",
    )
    res_ms = mod.audit_eusyra_watchdog_convergence(
        unit_path=unit_file,
        dropin_dir=dropin_dir,
        targets_json_path=targets_json,
        run_cmd=fake_sys,
    )
    assert res_ms["status"] == "degraded_microscheduler_regression"
    assert res_ms["microscheduler_guarded"] is False

    # 4. Converged canonical AitherOS path.
    targets_json.write_text(json.dumps({"targets": [{"name": "stage"}]}), encoding="utf-8")
    mono = tmp_path / "AitherOS"
    canon_py = mono / ".DEPLOYMENT" / "scripts" / "eusyra_watchdog.py"
    canon_py.parent.mkdir(parents=True, exist_ok=True)
    canon_py.write_text("# canonical watchdog\n", encoding="utf-8")
    unit_file.write_text(
        "[Service]\n"
        f"WorkingDirectory={canon_py.parent}\n"
        f"ExecStart=/usr/bin/python3 {canon_py} --daemon --targets-json {targets_json}\n",
        encoding="utf-8",
    )
    (dropin_dir / "30-no-microscheduler.conf").unlink()
    res_conv = mod.audit_eusyra_watchdog_convergence(
        monorepo_dir=mono,
        unit_path=unit_file,
        dropin_dir=dropin_dir,
        targets_json_path=targets_json,
        run_cmd=fake_sys,
    )
    assert res_conv["status"] == "converged"
    assert res_conv["scratch_bound"] is False
    assert res_conv["canonical_script_present"] is True


# ---------------------------------------------------------------------------
# 5. End-to-end run_checkin() receipt integration & idempotency
# ---------------------------------------------------------------------------


def test_run_checkin_integrates_awrise_dream_and_sync_idempotently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_checkin_module("fc_e2e_dream_awrise")
    bare = _init_minimal_ui_repo(tmp_path)
    fake_home = tmp_path / "home"
    monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)
    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.delenv("AITHER_DREAM_SYNC_PEERS", raising=False)
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))

    # Install local awrise 0.6.4 + bundle-capable dream_cycle.py inside fake_home.
    local_aw = _make_executable(fake_home / ".local" / "bin" / "awrise")
    dream_py = fake_home / "dev" / "AitherOS" / "AitherOS" / "lib" / "memory" / "dream_cycle.py"
    dream_py.parent.mkdir(parents=True, exist_ok=True)
    dream_py.write_text("# stub\n", encoding="utf-8")
    sync_dir = fake_home / ".aither" / "dream" / "fleet-sync"
    sync_dir.mkdir(parents=True, exist_ok=True)
    (sync_dir / "peer-spark.json").write_text('{"rows":[{"key":"dream/k1"}]}', encoding="utf-8")

    jobs_store: Dict[str, Any] = {}

    def fake_run(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            if "is-active" in argv and argv[-1] == "aitherd-user.service":
                return (0, "active", "")
            return (0, "", "")
        if list(argv) == [str(local_aw), "--version"]:
            return (0, "awrise 0.6.4\n", "")
        if list(argv) == [str(local_aw), "list", "--json"]:
            return (0, json.dumps(jobs_store), "")
        if list(argv[:2]) == [str(local_aw), "add"]:
            name = argv[argv.index("--name") + 1]
            jobs_store[name] = {
                "at": argv[argv.index("--at") + 1],
                "every": argv[argv.index("--every") + 1],
                "executor": argv[argv.index("--executor") + 1],
                "run": argv[argv.index("--run") + 1],
                "enabled": True,
            }
            return (0, f"Added {name}\n", "")
        if len(argv) >= 3 and argv[1] == str(dream_py):
            if argv[2] == "--help":
                help_out = "usage: dream_cycle.py [--export-bundle P] [--import-bundle P]"
                return (0, help_out, "")
            if argv[2] == "--export-bundle":
                Path(argv[3]).write_text('{"rows":[]}', encoding="utf-8")
                return (0, json.dumps({"action": "export_bundle", "exported": 2, "skipped": 0}), "")
            if argv[2] == "--import-bundle":
                return (0, json.dumps({"action": "import_bundle", "imported": 1, "skipped": 0}), "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    rc1, rec1 = mod.run_checkin(trigger="manual", home=fake_home, run_cmd=fake_run)
    assert rc1 == 0
    assert rec1["status"] == "converged"
    assert rec1["aitherd_awrise_bin"]["status"] == "converged"
    assert rec1["aitherd_awrise_bin"]["reloaded"] is True
    assert rec1["aitherd_awrise_bin"]["restarted"] is True
    assert "systemd/aitherd-user.service.d/70-awrise-bin.conf" in rec1["changed_files"]
    assert "aitherd-user.service" in rec1["reloaded_units"]
    assert rec1["dream_cycle_wake"]["status"] == "registered"
    assert rec1["dream_cycle_wake"]["changed"] is True
    assert rec1["dream_fleet_sync"]["status"] == "synced"
    assert rec1["dream_fleet_sync"]["exported"] == 2
    assert rec1["dream_fleet_sync"]["imported"] == 1
    assert rec1["eusyra_watchdog_audit"]["status"] == "skipped_non_live"

    # Second run: fully idempotent -> status up_to_date, zero file changes!
    rc2, rec2 = mod.run_checkin(trigger="timer", home=fake_home, run_cmd=fake_run)
    assert rc2 == 0
    assert rec2["status"] == "up_to_date"
    assert rec2["changed_files"] == []
    assert rec2["aitherd_awrise_bin"]["status"] == "up_to_date"
    assert rec2["aitherd_awrise_bin"]["changed"] is False
    assert rec2["dream_cycle_wake"]["status"] == "already_registered"
    assert rec2["dream_cycle_wake"]["changed"] is False
    assert rec2["dream_fleet_sync"]["ok"] is True


def test_awrise_dropin_inactive_unit_reloads_without_starting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_checkin_module("fc_awrise_dropin_inactive")
    monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)

    fake_home = tmp_path / "home"
    local_bin = _make_executable(fake_home / ".local" / "bin" / "awrise")
    seen: List[List[str]] = []

    def fake_run(argv: Sequence[str], timeout: int = 15, env: Any = None) -> Tuple[int, str, str]:
        seen.append(list(argv))
        if list(argv) == [str(local_bin), "--version"]:
            return (0, "awrise 0.6.4\n", "")
        if list(argv[:3]) == ["systemctl", "--user", "daemon-reload"]:
            return (0, "", "")
        if list(argv[:4]) == ["systemctl", "--user", "is-active", "aitherd-user.service"]:
            return (3, "inactive\n", "")
        return (1, "", "unexpected restart")

    res = mod.ensure_aitherd_awrise_bin_dropin(
        fake_home,
        run_cmd=fake_run,
        system_awrise_bins=(),
    )
    assert res["ok"] is True
    assert res["status"] == "converged"
    assert res["reloaded"] is True
    assert res["restarted"] is False
    assert not any("restart" in c for c in seen)


def test_dream_cycle_system_fallback_and_peer_ssh_exchange(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_checkin_module("fc_dream_sys_fallback")
    monkeypatch.delenv("AITHER_DREAM_CYCLE_SCRIPT", raising=False)
    fake_home = tmp_path / "home"
    mnt_root = tmp_path / "mnt_root"
    wsl_dream = (
        mnt_root / "c" / "AitherOS-Checkout" / "AitherOS" / "lib" / "memory" / "dream_cycle.py"
    )
    wsl_dream.parent.mkdir(parents=True, exist_ok=True)
    wsl_dream.write_text("# mounted dream_cycle\n", encoding="utf-8")

    assert (
        mod._find_dream_cycle_script(
            fake_home, allow_system_paths=False, system_mount_roots=(mnt_root,)
        )
        is None
    )
    assert (
        mod._find_dream_cycle_script(
            fake_home, allow_system_paths=True, system_mount_roots=(mnt_root,)
        )
        == wsl_dream
    )

    # Explicit AITHER_DREAM_CYCLE_SCRIPT env override takes precedence cleanly.
    env_dream = tmp_path / "custom" / "dream_cycle.py"
    env_dream.parent.mkdir(parents=True, exist_ok=True)
    env_dream.write_text("# env dream_cycle\n", encoding="utf-8")
    monkeypatch.setenv("AITHER_DREAM_CYCLE_SCRIPT", str(env_dream))
    assert (
        mod._find_dream_cycle_script(
            fake_home, allow_system_paths=False, system_mount_roots=(mnt_root,)
        )
        == env_dream
    )
    monkeypatch.delenv("AITHER_DREAM_CYCLE_SCRIPT", raising=False)

    sync_dir = fake_home / ".aither" / "dream" / "fleet-sync"
    sync_dir.mkdir(parents=True, exist_ok=True)
    local_bundle = sync_dir / "node-alpha.json"
    local_bundle.write_text('{"host":"node-alpha","rows":[]}', encoding="utf-8")

    ssh_calls: List[List[str]] = []

    def fake_ssh_scp(
        argv: Sequence[str], timeout: int = 10, env: Any = None
    ) -> Tuple[int, str, str]:
        ssh_calls.append(list(argv))
        if argv[0] == "ssh" and "ls -1" in argv[-1]:
            return (0, "node-alpha.json\npeer-beta.json\n../evil.json\n", "")
        if argv[0] == "scp" and str(argv[-2]) == str(local_bundle):
            assert str(argv[-1]).endswith(".aither/dream/fleet-sync/.node-alpha.json.tmp")
            return (0, "", "")
        if argv[0] == "ssh" and argv[-1].startswith("mv -f "):
            assert ".node-alpha.json.tmp" in argv[-1]
            assert "~/.aither/dream/fleet-sync/node-alpha.json" in argv[-1]
            return (0, "", "")
        if argv[0] == "scp" and str(argv[-2]).endswith("peer-beta.json"):
            Path(argv[-1]).write_text('{"host":"peer-beta","rows":[]}', encoding="utf-8")
            return (0, "", "")
        return (1, "", f"unexpected: {argv}")

    ex = mod._exchange_dream_bundles_with_peer(
        "ops@198.51.100.10",
        local_bundle,
        sync_dir,
        run_cmd=fake_ssh_scp,
    )
    assert ex["ok"] is True
    assert ex["pushed"] is True
    assert ex["pulled"] == ["peer-beta.json"]
    assert (sync_dir / "peer-beta.json").is_file()
    assert not (sync_dir / "evil.json").exists()
    assert any(c[0] == "ssh" and c[-1].startswith("mv -f ") for c in ssh_calls)

    # Invalid peer spec is rejected before invoking ssh.
    bad = mod._exchange_dream_bundles_with_peer(
        "-oProxyCommand=evil",
        local_bundle,
        sync_dir,
        run_cmd=fake_ssh_scp,
    )
    assert bad["ok"] is False
    assert bad["status"] == "invalid_peer"
