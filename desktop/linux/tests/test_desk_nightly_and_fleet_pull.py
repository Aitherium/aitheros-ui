"""Tests for Desk Nightly release workflow and ring-aware awnix-fleet-checkin Desk asset pull."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import urllib.error

import pytest
import yaml

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent
FLEET_CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"
RELEASE_DESK_YML = REPO_ROOT / ".github" / "workflows" / "release-desk.yml"
CHECK_WORKFLOWS_JS = REPO_ROOT / "apps" / "desk" / "scripts" / "check-workflows.cjs"


def _load_fc():
    loader = importlib.machinery.SourceFileLoader("awnix_fleet_checkin_desk_test", str(FLEET_CHECKIN_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _make_valid_asar(payload_text: str = '{"name":"desk","version":"0.1.51"}') -> bytes:
    payload = payload_text.encode("utf-8")
    header_json = json.dumps(
        {
            "files": {
                "package.json": {
                    "size": len(payload),
                    "offset": "0",
                }
            }
        },
        separators=(",", ":"),
    ).encode("utf-8")
    # Standard ASAR pickle header: 4-byte uint32 pickle size (4), uint32 header_object_size,
    # uint32 string_pickle_size, uint32 string_len, then UTF-8 JSON + padding + payload.
    padded_len = (len(header_json) + 3) & ~3
    header_padded = header_json + (b"\x00" * (padded_len - len(header_json)))
    prefix = struct.pack("<4I", 4, padded_len + 8, padded_len + 4, len(header_json))
    return prefix + header_padded + payload


class _FakeResp(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200):
        super().__init__(data)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def _make_opener(routes: dict[str, tuple[int, bytes]]):
    def _open(req, timeout=10.0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if url not in routes:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        status, body = routes[url]
        if status >= 400:
            raise urllib.error.HTTPError(url, status, f"HTTP {status}", {}, io.BytesIO(body))
        return _FakeResp(body, status=status)

    return _open


def _seed_awdesk_runtime(home: Path, asar_bytes: bytes) -> Path:
    cur = home / ".local" / "share" / "awdesk" / "current"
    (cur / "resources").mkdir(parents=True, exist_ok=True)
    exe = cur / "aitheros"
    exe.write_bytes(b"#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    (cur / "resources" / "app.asar").write_bytes(asar_bytes)
    return cur


# ---------------------------------------------------------------------------
# 1. Workflow contract tests (release-desk.yml)
# ---------------------------------------------------------------------------


def test_release_desk_workflow_triggers_inputs_and_static_checks():
    raw = RELEASE_DESK_YML.read_text(encoding="utf-8")
    assert "\r" not in raw, "release-desk.yml must be pure LF"

    # Pass existing repo W001/W002 validator
    proc = subprocess.run(
        ["node", str(CHECK_WORKFLOWS_JS)],
        cwd=str(REPO_ROOT / "apps" / "desk"),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"check-workflows failed: {proc.stdout}\n{proc.stderr}"

    doc = yaml.safe_load(raw)
    on_block = doc.get("on") or doc.get(True)
    assert isinstance(on_block, dict)

    # Triggers: tag push, nightly schedule (02:00 PT = 10:00 UTC), workflow_dispatch, workflow_call
    assert "desk-v*.*.*" in on_block["push"]["tags"]
    crons = [item["cron"] for item in on_block["schedule"]]
    assert "0 10 * * *" in crons

    for trig in ("workflow_dispatch", "workflow_call"):
        inputs = on_block[trig]["inputs"]
        for key in ("channel", "version", "dry_run", "promote_tag", "train_id"):
            assert key in inputs, f"{trig} missing input {key}"

    outputs = on_block["workflow_call"]["outputs"]
    for key in ("version", "release_tag", "sha256", "skipped"):
        assert key in outputs, f"workflow_call missing output {key}"

    # Jobs exist for plan, build, channel publish, zero-rebuild promote, and finalize
    jobs = doc["jobs"]
    for j in ("plan", "release-gate", "package", "publish-channel", "promote", "publish", "finalize-channel"):
        assert j in jobs, f"missing job {j}"
    assert "desk-nightly-latest" in raw
    assert "git diff --quiet" in raw
    assert "--prerelease" in raw


# ---------------------------------------------------------------------------
# 2. Ring-aware channel mapping & one-time config schema migration
# ---------------------------------------------------------------------------


def test_ring_default_desk_channel_mapping():
    fc = _load_fc()
    assert fc.resolve_desk_channel("staging", "auto") == "nightly"
    assert fc.resolve_desk_channel("anchor", "auto") == "nightly"
    assert fc.resolve_desk_channel("dev", "auto") == "stable"
    assert fc.resolve_desk_channel("prod", "auto") == "stable"
    assert fc.resolve_desk_channel("", "auto") == "stable"
    # Explicit opt-ins always override ring default
    assert fc.resolve_desk_channel("staging", "stable") == "stable"
    assert fc.resolve_desk_channel("prod", "nightly") == "nightly"


def test_config_schema_migration_one_time_and_preserves_opt_ins(tmp_path: Path):
    fc = _load_fc()
    cfg_file = tmp_path / ".config" / "awnix" / "fleet-checkin.json"
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(json.dumps({"repo_url": "https://example.invalid/repo.git"}) + "\n", encoding="utf-8")

    # Dry-run reports migration without touching disk
    dry = fc.migrate_fleet_checkin_config(tmp_path, dry_run=True)
    assert dry["status"] == "would_migrate"
    assert dry["changed"] is True
    assert "schema_version" not in json.loads(cfg_file.read_text(encoding="utf-8"))

    # First live migration seeds defaults and stamps schema_version=2
    m1 = fc.migrate_fleet_checkin_config(tmp_path, dry_run=False)
    assert m1["status"] == "migrated"
    assert m1["schema_version"] == fc.FLEET_CHECKIN_CONFIG_SCHEMA
    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert data["schema_version"] == fc.FLEET_CHECKIN_CONFIG_SCHEMA
    assert data["desk_asset_enabled"] is True
    assert data["desk_channel"] == "auto"

    # User explicitly opts out / pins stable -> next migration is a pure no-op
    data["desk_channel"] = "stable"
    data["desk_asset_enabled"] = False
    cfg_file.write_text(json.dumps(data) + "\n", encoding="utf-8")
    m2 = fc.migrate_fleet_checkin_config(tmp_path, dry_run=False)
    assert m2["status"] == "up_to_date"
    assert m2["changed"] is False
    after = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert after["desk_channel"] == "stable"
    assert after["desk_asset_enabled"] is False


def test_config_schema_migration_preserves_preexisting_explicit_opt_in(tmp_path: Path):
    fc = _load_fc()
    cfg_file = tmp_path / ".config" / "awnix" / "fleet-checkin.json"
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    # Pre-migration config where user already set desk_channel explicitly
    cfg_file.write_text(json.dumps({"desk_channel": "stable", "desk_asset_enabled": False}) + "\n", encoding="utf-8")

    res = fc.migrate_fleet_checkin_config(tmp_path, dry_run=False)
    assert res["status"] == "migrated"
    assert res["seeded_keys"] == []
    after = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert after["schema_version"] == fc.FLEET_CHECKIN_CONFIG_SCHEMA
    assert after["desk_channel"] == "stable"
    assert after["desk_asset_enabled"] is False


# ---------------------------------------------------------------------------
# 3. sync_desk_asset: happy path, idempotency, fail-closed, and auto-rollback
# ---------------------------------------------------------------------------


def test_sync_desk_asset_atomic_swap_previous_backup_and_idempotency(tmp_path: Path):
    fc = _load_fc()
    old_asar = _make_valid_asar('{"name":"desk","version":"0.1.50"}')
    new_asar = _make_valid_asar('{"name":"desk","version":"0.1.51-nightly","markers":"residentAvatarModelUrl"}')
    old_sha = hashlib.sha256(old_asar).hexdigest()
    new_sha = hashlib.sha256(new_asar).hexdigest()
    cur = _seed_awdesk_runtime(tmp_path, old_asar)

    manifest_url = fc.DEFAULT_DESK_NIGHTLY_MANIFEST_URL
    asset_url = "https://github.com/Aitherium/aitheros-ui/releases/download/desk-nightly-20261227.1/awdesk-app-linux-x64.asar"
    manifest = {
        "schema_version": 1,
        "channel": "nightly",
        "release_tag": "desk-nightly-20261227.1",
        "version": "0.1.51-nightly.20261227.1",
        "git_rev": "deadbeef1234",
        "asset_name": "awdesk-app-linux-x64.asar",
        "asset_url": asset_url,
        "sha256": new_sha,
        "size_bytes": len(new_asar),
    }
    opener = _make_opener({
        manifest_url: (200, json.dumps(manifest).encode("utf-8")),
        asset_url: (200, new_asar),
    })

    restarts: list[Path] = []
    res1 = fc.sync_desk_asset(
        tmp_path,
        ring="staging",
        http_opener=opener,
        restart_fn=lambda p: (restarts.append(p), {"restarted": True, "healthy": True, "method": "test"})[1],
    )
    assert res1["status"] == "converged"
    assert res1["channel"] == "nightly"
    assert res1["changed"] is True
    assert res1["restarted"] is True
    assert res1["rolled_back"] is False
    assert res1["sha256"] == new_sha
    assert len(restarts) == 1
    # Current has new bytes, previous has old bytes for rollback
    assert hashlib.sha256((cur / "resources" / "app.asar").read_bytes()).hexdigest() == new_sha
    prev_asar = tmp_path / ".local" / "share" / "awdesk" / "previous" / "resources" / "app.asar"
    assert prev_asar.is_file()
    assert hashlib.sha256(prev_asar.read_bytes()).hexdigest() == old_sha

    # Pass 2: idempotent — zero writes, zero restarts
    res2 = fc.sync_desk_asset(
        tmp_path,
        ring="staging",
        http_opener=opener,
        restart_fn=lambda p: (restarts.append(p), {"restarted": True, "healthy": True, "method": "test"})[1],
    )
    assert res2["status"] == "up_to_date"
    assert res2["changed"] is False
    assert res2["restarted"] is False
    assert len(restarts) == 1


def test_sync_desk_asset_fails_closed_on_sha256_mismatch_and_corrupt_asar(tmp_path: Path):
    fc = _load_fc()
    good_asar = _make_valid_asar('{"name":"desk","version":"good"}')
    good_sha = hashlib.sha256(good_asar).hexdigest()
    cur = _seed_awdesk_runtime(tmp_path, good_asar)
    manifest_url = fc.DEFAULT_DESK_NIGHTLY_MANIFEST_URL
    asset_url = "https://github.com/Aitherium/aitheros-ui/releases/download/desk-nightly-20261227.2/awdesk-app-linux-x64.asar"

    # Case A: SHA-256 mismatch
    tampered = _make_valid_asar('{"name":"desk","version":"tampered"}')
    manifest_bad_sha = {
        "channel": "nightly",
        "release_tag": "desk-nightly-20261227.2",
        "version": "0.1.51-nightly.20261227.2",
        "asset_url": asset_url,
        "sha256": "a" * 64,
        "size_bytes": len(tampered),
    }
    res_sha = fc.sync_desk_asset(
        tmp_path,
        ring="staging",
        http_opener=_make_opener({
            manifest_url: (200, json.dumps(manifest_bad_sha).encode("utf-8")),
            asset_url: (200, tampered),
        }),
        restart_fn=lambda _p: pytest.fail("must not restart on sha256 mismatch"),
    )
    assert res_sha["status"] == "error"
    assert res_sha["error"].startswith("sha256_mismatch:")
    assert hashlib.sha256((cur / "resources" / "app.asar").read_bytes()).hexdigest() == good_sha

    # Case B: Valid SHA-256 of corrupt non-ASAR payload
    corrupt_bytes = b"not-an-asar-at-all-just-garbage-bytes"
    manifest_corrupt = {
        "channel": "nightly",
        "release_tag": "desk-nightly-20261227.3",
        "version": "0.1.51-nightly.20261227.3",
        "asset_url": asset_url,
        "sha256": hashlib.sha256(corrupt_bytes).hexdigest(),
        "size_bytes": len(corrupt_bytes),
    }
    res_corrupt = fc.sync_desk_asset(
        tmp_path,
        ring="staging",
        http_opener=_make_opener({
            manifest_url: (200, json.dumps(manifest_corrupt).encode("utf-8")),
            asset_url: (200, corrupt_bytes),
        }),
        restart_fn=lambda _p: pytest.fail("must not restart on corrupt asar"),
    )
    assert res_corrupt["status"] == "error"
    assert "asar" in res_corrupt["error"]
    assert hashlib.sha256((cur / "resources" / "app.asar").read_bytes()).hexdigest() == good_sha

    # Case C: Channel mismatch (prod/stable node refuses a nightly manifest)
    manifest_wrong_ch = {
        "channel": "nightly",
        "release_tag": "desk-nightly-20261227.4",
        "asset_url": asset_url,
        "sha256": hashlib.sha256(tampered).hexdigest(),
    }
    res_ch = fc.sync_desk_asset(
        tmp_path,
        ring="prod",
        http_opener=_make_opener({
            fc.DEFAULT_DESK_STABLE_MANIFEST_URL: (200, json.dumps(manifest_wrong_ch).encode("utf-8")),
        }),
        restart_fn=lambda _p: pytest.fail("must not restart on channel mismatch"),
    )
    assert res_ch["status"] == "error"
    assert "channel_mismatch" in res_ch["error"]


def test_sync_desk_asset_auto_rollback_on_post_swap_health_failure(tmp_path: Path):
    fc = _load_fc()
    good_asar = _make_valid_asar('{"name":"desk","version":"good-v1"}')
    bad_runtime_asar = _make_valid_asar('{"name":"desk","version":"crashes-on-boot"}')
    good_sha = hashlib.sha256(good_asar).hexdigest()
    bad_sha = hashlib.sha256(bad_runtime_asar).hexdigest()
    cur = _seed_awdesk_runtime(tmp_path, good_asar)

    manifest_url = fc.DEFAULT_DESK_NIGHTLY_MANIFEST_URL
    asset_url = "https://github.com/Aitherium/aitheros-ui/releases/download/desk-nightly-20261227.9/awdesk-app-linux-x64.asar"
    manifest = {
        "channel": "nightly",
        "release_tag": "desk-nightly-20261227.9",
        "version": "0.1.51-nightly.20261227.9",
        "git_rev": "badcafe",
        "asset_url": asset_url,
        "sha256": bad_sha,
        "size_bytes": len(bad_runtime_asar),
    }

    restart_calls: list[str] = []

    def _restart(path: Path):
        sha_now = hashlib.sha256((path / "resources" / "app.asar").read_bytes()).hexdigest()
        restart_calls.append(sha_now)
        # New bad asset fails health probe; restored good asset passes!
        return {"restarted": True, "was_running": True, "healthy": sha_now == good_sha, "method": "test"}

    res = fc.sync_desk_asset(
        tmp_path,
        ring="staging",
        http_opener=_make_opener({
            manifest_url: (200, json.dumps(manifest).encode("utf-8")),
            asset_url: (200, bad_runtime_asar),
        }),
        restart_fn=_restart,
    )
    assert res["status"] == "rolled_back"
    assert res["rolled_back"] is True
    assert res["changed"] is False
    assert res["error"] == "post_swap_health_failed"
    assert res["sha256"] == good_sha
    assert res["rejected_sha256"] == bad_sha
    # First restart tried the bad asset; second restart brought back the restored good asset
    assert restart_calls == [bad_sha, good_sha]
    assert hashlib.sha256((cur / "resources" / "app.asar").read_bytes()).hexdigest() == good_sha


def test_manual_rollback_desk_asset_restores_previous(tmp_path: Path):
    fc = _load_fc()
    v1 = _make_valid_asar('{"name":"desk","version":"v1"}')
    v2 = _make_valid_asar('{"name":"desk","version":"v2"}')
    v1_sha = hashlib.sha256(v1).hexdigest()
    v2_sha = hashlib.sha256(v2).hexdigest()
    cur = _seed_awdesk_runtime(tmp_path, v1)
    manifest_url = fc.DEFAULT_DESK_NIGHTLY_MANIFEST_URL
    asset_url = "https://github.com/Aitherium/aitheros-ui/releases/download/desk-nightly-20261227.10/awdesk-app-linux-x64.asar"
    manifest = {
        "channel": "nightly",
        "release_tag": "desk-nightly-20261227.10",
        "version": "0.1.51-nightly.20261227.10",
        "asset_url": asset_url,
        "sha256": v2_sha,
        "size_bytes": len(v2),
    }
    res = fc.sync_desk_asset(
        tmp_path,
        ring="staging",
        http_opener=_make_opener({
            manifest_url: (200, json.dumps(manifest).encode("utf-8")),
            asset_url: (200, v2),
        }),
        restart_fn=lambda _p: {"restarted": True, "healthy": True, "method": "test"},
    )
    assert res["status"] == "converged"
    assert hashlib.sha256((cur / "resources" / "app.asar").read_bytes()).hexdigest() == v2_sha

    rb = fc.rollback_desk_asset(tmp_path, restart=False)
    assert rb["ok"] is True
    assert rb["status"] == "rolled_back"
    assert rb["restored_sha256"] == v1_sha
    assert hashlib.sha256((cur / "resources" / "app.asar").read_bytes()).hexdigest() == v1_sha
