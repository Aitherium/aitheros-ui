"""Regression tests for the awnix OS memory optimization diet.

Covers every root cause measured on live awnix nodes (dgx-spark + awnix0):
  1. awnix-strata-peer O(1) incremental budget tracking + bounded HTTP workers + glibc arena cap.
  2. awnix-voice stt-serve lazy fallback PiperVoice + idle eviction + MALLOC_ARENA_MAX=2 + bounded server.
  3. aither-desktop single active WebKit surface by default (keep_warm_standby opt-in) + Wayland exit 77 guard.
  4. awnix-palette systemd-run --user --scope cgroup isolation + MemoryHigh/MemoryMax unit caps.
  5. awnix-fleet-checkin role-aware `reconcile_memory_diet` (compute vs desktop, global MALLOC_ARENA_MAX=2
     user-service drop-in, zram/sysctl/journald caps, on-demand desktop trimming, compute unit exclusion).
"""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_strata_peer_budget_tracker_is_o1_and_incremental(tmp_path: Path):
    sp = _load("awnix_strata_peer_mem_test", "awnix-strata-peer")
    (tmp_path / "a.bin").write_bytes(b"x" * 1000)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.bin").write_bytes(b"y" * 2500)
    (tmp_path / "ignore.tmp").write_bytes(b"z" * 999)

    bt = sp._BudgetTracker(resync_interval_s=3600.0)
    used, count = bt.snapshot(tmp_path)
    assert used == 3500 and count == 2

    # Subsequent snapshot must not rescan disk
    with mock.patch.object(bt, "_scan_dir", side_effect=AssertionError("must not rescan")):
        bt.record_write(None, 500)
        assert bt.snapshot(tmp_path) == (4000, 3)
        bt.record_write(500, 1200)
        assert bt.snapshot(tmp_path) == (4700, 3)
        bt.record_delete(1200)
        assert bt.snapshot(tmp_path) == (3500, 2)

    assert sp.MAX_HTTP_WORKERS <= 8
    unit_text = (LINUX_DIR / "awnix-strata-peer.service").read_text(encoding="utf-8")
    assert "Environment=MALLOC_ARENA_MAX=2" in unit_text
    assert "MemoryHigh=96M" in unit_text
    assert "MemoryMax=192M" in unit_text


def test_stt_serve_lazy_tts_malloc_arena_and_bounded_server():
    text = (LINUX_DIR / "awnix-voice").read_text(encoding="utf-8")
    start = text.index("cmd_stt_serve() {")
    body = text[start:]
    assert 'export MALLOC_ARENA_MAX="${MALLOC_ARENA_MAX:-2}"' in body
    heredoc = body.index("<<'PY'\n") + len("<<'PY'\n")
    end = body.index("\nPY\n", heredoc)
    py_src = body[heredoc:end]
    ast.parse(py_src)
    assert "def _ensure_tts_voice():" in py_src
    assert "evicted idle fallback PiperVoice" in py_src
    assert "class _BoundedSTTServer(ThreadingHTTPServer):" in py_src
    assert "_BoundedSTTServer((\"127.0.0.1\", port), Handler, max_workers=4).serve_forever(poll_interval=1.0)" in py_src


def test_desktop_units_and_warm_standby_default_off():
    ad_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    assert 'keep_warm_standby=(bool(job_cfg.get("keep_warm_standby", False)) and (not is_zen))' in ad_src

    uprize_unit = (LINUX_DIR / "awnix-uprize-desktop.service").read_text(encoding="utf-8")
    hearth_unit = (LINUX_DIR / "awnix-hearth-desktop.service").read_text(encoding="utf-8")
    assert "Environment=MALLOC_ARENA_MAX=2" in uprize_unit
    assert "RestartPreventExitStatus=77" in uprize_unit
    assert "exit 77" in uprize_unit
    assert "Environment=MALLOC_ARENA_MAX=2" in hearth_unit


def test_palette_service_caps_and_scope_launch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pal_unit = (LINUX_DIR / "awnix-palette.service").read_text(encoding="utf-8")
    assert "Environment=MALLOC_ARENA_MAX=2" in pal_unit
    assert "MemoryHigh=160M" in pal_unit
    assert "MemoryMax=320M" in pal_unit

    pal_src = (LINUX_DIR / "awnix-palette").read_text(encoding="utf-8")
    ast.parse(pal_src)
    assert '"systemd-run",' in pal_src
    assert '"--scope",' in pal_src


def test_fleet_checkin_detect_node_role_and_memory_diet_desktop(tmp_path: Path):
    fc = _load("awnix_fc_mem_desktop", "awnix-fleet-checkin")
    etc_root = tmp_path / "etc"
    (etc_root / "awnix").mkdir(parents=True)
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "desktop.json").write_text(json.dumps({"ui_shell": "aitheros"}), encoding="utf-8")

    assert fc.detect_node_role(tmp_path, etc_awnix_dir=etc_root / "awnix", allow_live_probe=False) == "desktop"

    calls = []

    def fake_run(argv, **_kw):
        calls.append(list(argv))
        if argv[:3] == ["systemctl", "--user", "is-enabled"]:
            return (0, "enabled\n", "") if argv[3] in ("awnix-aac.service", "awnix-a2ui-host.service") else (1, "disabled\n", "")
        if argv[:3] == ["systemctl", "--user", "is-active"]:
            return (0, "active\n", "") if argv[3] in ("awnix-uprize-desktop.service", "awnix-aac.service") else (3, "inactive\n", "")
        return 0, "", ""

    res = fc.reconcile_memory_diet(
        tmp_path,
        role="desktop",
        dry_run=False,
        manage_services=True,
        manage_system=True,
        etc_root=etc_root,
        run_cmd=fake_run,
    )
    assert res["ok"] is True
    assert res["role"] == "desktop"
    assert res["malloc_arena_changed"] is True
    dropin = tmp_path / ".config" / "systemd" / "user" / "service.d" / "20-awnix-malloc-arena.conf"
    assert "Environment=MALLOC_ARENA_MAX=2" in dropin.read_text(encoding="utf-8")
    assert set(res["disabled_units"]) == {
        "awnix-aac.service",
        "awnix-uprize-desktop.service",
        "awnix-a2ui-host.service",
    }
    assert "zram-size = min(ram / 4, 8192)" in (etc_root / "systemd" / "zram-generator.conf").read_text(encoding="utf-8")
    assert "vm.swappiness = 15" in (etc_root / "sysctl.d" / "90-awnix-memory.conf").read_text(encoding="utf-8")
    assert "vm.vfs_cache_pressure = 150" in (etc_root / "sysctl.d" / "90-awnix-memory.conf").read_text(encoding="utf-8")
    assert "RuntimeMaxUse=64M" in (etc_root / "systemd" / "journald.conf.d" / "90-awnix-slim.conf").read_text(encoding="utf-8")

    # Idempotent second run
    res2 = fc.reconcile_memory_diet(
        tmp_path,
        role="desktop",
        dry_run=False,
        manage_services=False,
        manage_system=True,
        etc_root=etc_root,
        run_cmd=fake_run,
    )
    assert res2["malloc_arena_changed"] is False
    assert res2["system_configs"]["status"] == "up_to_date"


def test_fleet_checkin_memory_diet_compute_role_strips_desktop_and_audio(tmp_path: Path):
    fc = _load("awnix_fc_mem_compute", "awnix-fleet-checkin")
    etc_root = tmp_path / "etc"
    (etc_root / "awnix").mkdir(parents=True)
    (etc_root / "awnix" / "node-role").write_text("compute\n", encoding="utf-8")

    assert fc.detect_node_role(tmp_path, etc_awnix_dir=etc_root / "awnix", allow_live_probe=False) == "compute"

    active_compute_junk = {"awdive.service", "aither-hellod.service", "aither-one.service", "wireplumber.service", "pipewire.socket"}

    def fake_run(argv, **_kw):
        if argv[:3] == ["systemctl", "--user", "is-enabled"]:
            return (0, "enabled\n", "") if argv[3] in active_compute_junk else (1, "disabled\n", "")
        if argv[:3] == ["systemctl", "--user", "is-active"]:
            return (0, "active\n", "") if argv[3] in active_compute_junk else (3, "inactive\n", "")
        return 0, "", ""

    res = fc.reconcile_memory_diet(
        tmp_path,
        dry_run=False,
        manage_services=True,
        manage_system=True,
        etc_root=etc_root,
        run_cmd=fake_run,
    )
    assert res["ok"] is True
    assert res["role"] == "compute"
    assert active_compute_junk.issubset(set(res["disabled_units"]))
    assert "zram-size = min(ram / 16, 4096)" in (etc_root / "systemd" / "zram-generator.conf").read_text(encoding="utf-8")
    assert "vm.swappiness = 1" in (etc_root / "sysctl.d" / "90-awnix-memory.conf").read_text(encoding="utf-8")
    assert "vm.vfs_cache_pressure = 200" in (etc_root / "sysctl.d" / "90-awnix-memory.conf").read_text(encoding="utf-8")
