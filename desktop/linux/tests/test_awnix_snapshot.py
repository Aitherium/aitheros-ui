"""Unit tests for awnix-snapshot universal live workspace snapshot & autosave system."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import tempfile
from pathlib import Path


LINUX_DIR = Path(__file__).resolve().parent.parent
SNAP_BIN = LINUX_DIR / "awnix-snapshot"
SNAP_SVC = LINUX_DIR / "awnix-snapshot.service"
GUARD_SVC = LINUX_DIR / "awnix-power-guard.service"
SNAP_DESKTOP = LINUX_DIR / "awnix-snapshot.desktop"


def _load_snap():
    loader = importlib.machinery.SourceFileLoader("awnix_snapshot_mod", str(SNAP_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_save_prune_and_idempotent_restore_plan():
    mod = _load_snap()
    with tempfile.TemporaryDirectory(prefix="awnix-snap-") as td:
        sdir = Path(td)
        clients = [
            {
                "address": "0x1",
                "class": "foot",
                "initialClass": "foot",
                "title": "foot",
                "workspace": {"id": 1, "name": "1"},
                "at": [30, 80],
                "size": [900, 620],
                "floating": True,
                "mapped": True,
                "pid": 0,
            },
            {
                "address": "0x2",
                "class": "chromium-browser",
                "initialClass": "chromium-browser",
                "title": "AitherOS",
                "workspace": {"id": 2, "name": "2"},
                "at": [0, 76],
                "size": [1920, 1050],
                "floating": False,
                "mapped": True,
                "pid": 0,
            },
            {
                "address": "0x3",
                "class": "Desk",
                "title": "Aither spirit",
                "workspace": {"id": 1, "name": "1"},
                "mapped": True,
                "pid": 0,
            },
        ]
        res = mod.save_snapshot(
            reason="unit-test",
            flush=False,
            state_dir=sdir,
            clients_override=clients,
            active_ws_override={"id": 2, "name": "2"},
        )
        assert res["ok"] is True
        assert res["windows"] == 2  # Desk overlay filtered out
        assert (sdir / "latest.json").is_file()

        # Dry-run restore onto empty desktop launches both
        dry_empty = mod.restore_snapshot("latest", dry_run=True, state_dir=sdir, live_clients_override=[])
        assert dry_empty["ok"] is True
        assert dry_empty["to_launch"] == 2
        assert dry_empty["active_workspace"] == "2"

        # Idempotent restore skips already-running apps on target workspace
        dry_partial = mod.restore_snapshot("latest", dry_run=True, state_dir=sdir, live_clients_override=[clients[0]])
        assert dry_partial["to_launch"] == 1
        assert dry_partial["skipped"] == 1


def test_unclean_power_loss_boot_detection():
    mod = _load_snap()
    with tempfile.TemporaryDirectory(prefix="awnix-snap-boot-") as td:
        sdir = Path(td)
        latest = sdir / "latest.json"
        lock = sdir / "session-alive.lock"
        latest.write_text('{"id":"snap1","windows":[]}\n', encoding="utf-8")
        lock.write_text(json.dumps({"boot_id": "old-boot-uuid", "pid": 123}), encoding="utf-8")

        ok, reason = mod.should_auto_restore_on_start(
            lock_file=lock,
            latest_file=latest,
            current_boot_id="new-boot-uuid",
            uptime_s=400.0,
            user_window_count=0,
            auto_restore_enabled=True,
        )
        assert ok is True
        assert reason == "unclean_power_loss_detected"

        # If desktop already has windows, never auto-restore over active work
        ok2, reason2 = mod.should_auto_restore_on_start(
            lock_file=lock,
            latest_file=latest,
            current_boot_id="new-boot-uuid",
            uptime_s=30.0,
            user_window_count=2,
            auto_restore_enabled=True,
        )
        assert ok2 is False
        assert reason2 == "desktop_already_has_windows"


def test_chromium_session_backup_and_units_portable():
    mod = _load_snap()
    with tempfile.TemporaryDirectory(prefix="awnix-chr-") as td:
        src = Path(td) / "Sessions"
        src.mkdir()
        (src / "Session_12345").write_bytes(b"SNSS_SESSION")
        (src / "Tabs_12345").write_bytes(b"SNSS_TABS")
        dst_root = Path(td) / "backups"
        info = mod.snapshot_chromium_sessions("snap-1", src_dir=src, backup_root=dst_root)
        assert info["copied"] == 2
        assert (dst_root / "snap-1" / "Session_12345").is_file()

    assert mod._self_test() == 0
    for svc in (SNAP_SVC, GUARD_SVC):
        txt = svc.read_text(encoding="utf-8")
        assert "%h/.local/bin/" in txt
        assert "/home/wzns" not in txt
        assert "WantedBy=default.target" in txt
    assert "awnix-snapshot" in SNAP_DESKTOP.read_text(encoding="utf-8")


def test_empty_shutdown_preserves_nonempty_latest_and_fallback():
    mod = _load_snap()
    with tempfile.TemporaryDirectory(prefix="awnix-snap-preserve-") as td:
        sdir = Path(td)
        clients = [
            {
                "address": "0x1",
                "class": "foot",
                "initialClass": "foot",
                "title": "foot",
                "workspace": {"id": 1, "name": "1"},
                "at": [30, 80],
                "size": [900, 620],
                "floating": True,
                "mapped": True,
                "pid": 0,
            },
            {
                "address": "0x2",
                "class": "chromium-browser",
                "initialClass": "chromium-browser",
                "title": "AitherOS",
                "workspace": {"id": 2, "name": "2"},
                "at": [0, 76],
                "size": [1920, 1050],
                "floating": False,
                "mapped": True,
                "pid": 0,
            },
        ]
        good = mod.save_snapshot(
            reason="autosave-timer",
            flush=False,
            state_dir=sdir,
            clients_override=clients,
            active_ws_override={"id": 2, "name": "2"},
        )
        assert good["windows"] == 2
        assert good["preserved_previous_latest"] is False

        # Shutdown race where Hyprland already closed windows must NOT clobber latest.json
        shut = mod.save_snapshot(
            reason="shutdown",
            flush=True,
            state_dir=sdir,
            clients_override=[],
            active_ws_override={"id": 1, "name": "1"},
        )
        assert shut["ok"] is True
        assert shut["windows"] == 0
        assert shut["preserved_previous_latest"] is True
        assert shut["skipped_empty"] is True
        assert shut["id"] == good["id"]

        dry = mod.restore_snapshot("latest", dry_run=True, state_dir=sdir, live_clients_override=[])
        assert dry["ok"] is True
        assert dry["to_launch"] == 2
        assert dry["snapshot_id"] == good["id"]

        # Even if latest.json was manually corrupted to windows=[], load_snapshot('latest') falls back
        (sdir / "latest.json").write_text('{"id":"empty-clobber","windows":[]}\n', encoding="utf-8")
        recovered = mod.load_snapshot("latest", state_dir=sdir)
        assert recovered is not None
        assert recovered["id"] == good["id"]
        assert len(recovered["windows"]) == 2
