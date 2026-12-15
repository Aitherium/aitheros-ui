"""Tests for native Aither MicroSec desktop surface (awnix + awdesk + AitherOne + fleet-checkin)."""

from __future__ import annotations

import http.client
import http.server
import importlib.machinery
import importlib.util
import json
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent
PALETTE_BIN = LINUX_DIR / "awnix-palette"
SERVER_BIN = LINUX_DIR / "awnix-aitherone-server"
CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"
DESKTOP_FILE = LINUX_DIR / "aither-microsec.desktop"
ENCASING_SHELL = REPO_ROOT / "apps" / "desk" / "electron" / "encasing-shell.cjs"
UI_DIR = LINUX_DIR / "aitherone-ui"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_awnix_palette_rolodex_v21_microsec_and_tenant_hygiene():
    mod = _load_mod("awnix_palette_microsec_test", PALETTE_BIN)
    assert mod.ROLODEX_SCHEMA_VERSION == 21

    by_id = {it["id"]: it for it in mod.DEFAULT_AWNIX_ROLODEX}
    assert "microsec" in by_id
    card = by_id["microsec"]
    assert card["title"] == "Aither MicroSec"
    assert card["target"] == "microsec"
    assert card["deck"] == "Ops"
    assert "dark matters" not in json.dumps(card).lower()

    # Upgrading from v20 auto-merges Aither MicroSec while preserving user entries
    v20_items = [it for it in mod.DEFAULT_AWNIX_ROLODEX if it["id"] != "microsec"]
    migrated = mod.migrate_rolodex_list(v20_items, version=20, customer_tenant=False)
    assert any(it["id"] == "microsec" for it in migrated)

    # Customer tenant (tnt_garg) keeps Aither MicroSec and strips Dark Matters / Saga
    garg_migrated = mod.migrate_rolodex_list(v20_items, version=20, customer_tenant=True)
    garg_ids = {it["id"] for it in garg_migrated}
    assert "microsec" in garg_ids
    assert "darkmatters" not in garg_ids
    assert "saga-studio" not in garg_ids

    cmd = mod.rolodex_cmd_for_item(card)
    assert "#microsec" in cmd or "app.aitherium.com/microsec" in cmd
    assert "/home/wzns" not in cmd

    hits = {r["id"] for r in mod.headless_search("microsec")}
    assert "ctrl-microsec" in hits


def test_awdesk_encasing_shell_rolodex_v5_microsec_and_node_syntax():
    src = ENCASING_SHELL.read_text(encoding="utf-8")
    assert "const ROLODEX_SCHEMA_VERSION = 5;" in src
    assert 'id: "microsec"' in src
    assert 'title: "Aither MicroSec"' in src
    assert 'if (t === "microsec")' in src
    assert 'if (cmd === "app.microsec")' in src
    assert "https://app.aitherium.com/microsec" in src
    assert "http://127.0.0.1:8224/aitherone#microsec" in src
    assert "/home/wzns" not in src

    proc = subprocess.run(["node", "--check", str(ENCASING_SHELL)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_desktop_entry_and_ui_assets_valid_and_portable():
    assert DESKTOP_FILE.is_file()
    txt = DESKTOP_FILE.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in txt
    assert "Name=Aither MicroSec" in txt
    assert "awnix-aitherone" in txt
    assert "#microsec" in txt
    assert "https://aitherium.com/os/?app=microsec" in txt
    assert "Terminal=false" in txt
    assert "/home/wzns" not in txt
    assert "\r\n" not in txt

    one_html = (UI_DIR / "one.html").read_text(encoding="utf-8")
    one_js = (UI_DIR / "one.js").read_text(encoding="utf-8")
    assert 'data-tab="microsec"' in one_html
    assert 'id="panel-microsec"' in one_html
    assert 'id="btn-ms-sync"' in one_html
    assert "https://app.aitherium.com/microsec" in one_html
    assert "https://aitherium.com/os/?app=microsec" in one_html
    assert "/api/microsec/status" in one_js
    assert "/api/microsec/sync" in one_js

    proc = subprocess.run(["node", "--check", str(UI_DIR / "one.js")], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_fleet_checkin_distributes_microsec_desktop_palette_and_aitherone(tmp_path: Path):
    mod = _load_mod("awnix_fleet_checkin_microsec_test", CHECKIN_BIN)
    assert "awnix-palette" in mod.BIN_FILES
    assert "awnix-aitherone" in mod.BIN_FILES
    assert "awnix-aitherone-server" in mod.BIN_FILES

    plan = mod._collect_artifact_plan(LINUX_DIR, home=tmp_path)
    labels = {item[4] for item in plan}
    assert "desktop/aither-microsec.desktop" in labels
    assert "bin/awnix-palette" in labels
    assert "bin/awnix-aitherone" in labels
    assert "bin/awnix-aitherone-server" in labels
    assert "ui/one.html" in labels
    assert "ui/one.js" in labels
    assert "ui/one.css" in labels


def test_aitherone_microsec_api_local_first_fail_soft_and_prod_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    srv_mod = _load_mod("awnix_aitherone_microsec_test", SERVER_BIN)

    fake_home = tmp_path / "home"
    (fake_home / ".aither").mkdir(parents=True)
    (fake_home / ".local" / "state" / "aitheros").mkdir(parents=True)
    (fake_home / ".config" / "awnix").mkdir(parents=True)

    # Plant an auth token to verify it is NEVER leaked in API responses
    secret_tok = "tok_super_secret_do_not_leak_998877"
    (fake_home / ".aither" / "auth.json").write_text(
        json.dumps({"active_profile": "api.aitherium.com", "profiles": {"api.aitherium.com": {"access_token": secret_tok}}}),
        encoding="utf-8",
    )
    (fake_home / ".aither" / "desk-tenant.json").write_text(
        json.dumps({"tenant_id": "tnt_garg", "brand": "GargBot", "theme": "gargbot"}),
        encoding="utf-8",
    )
    (fake_home / ".config" / "awnix" / "fleet-checkin.json").write_text(
        json.dumps({"ring": "prod", "approval_required": True, "branch": "release"}),
        encoding="utf-8",
    )
    (fake_home / ".local" / "state" / "aitheros" / "ring-converge-state.json").write_text(
        json.dumps({"ring": "prod", "last_checkin_utc": "2026-12-15T18:00:00Z"}),
        encoding="utf-8",
    )

    rules_dir = tmp_path / "microsec-rules"
    mode_file = tmp_path / "microsec-rules.mode.json"

    monkeypatch.setattr(srv_mod, "DATA_DIR", tmp_path / "aitherone-data")
    monkeypatch.setattr(srv_mod, "DB_PATH", tmp_path / "aitherone-data" / "aitherone.db")
    monkeypatch.setattr(srv_mod, "UI_ASSETS_DIR", UI_DIR)
    monkeypatch.setattr(srv_mod, "MICROSEC_RULES_DIR", rules_dir)
    monkeypatch.setattr(srv_mod, "MICROSEC_MODE_FILE", mode_file)
    monkeypatch.setattr(srv_mod, "THREAT_FEED_API_BASE", "http://127.0.0.1:1")
    monkeypatch.setenv("AITHER_THREAT_FEED_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("HOME", str(fake_home))

    # 1. Fail-soft when rules directory is absent
    st_missing = srv_mod.microsec_get_status(home=fake_home)
    assert st_missing["ok"] is True
    assert st_missing["tenant_id"] == "tnt_garg"
    assert st_missing["brand"] == "GargBot"
    assert st_missing["awseal_status"] == "missing"
    assert st_missing["mode"] == "unconfigured"
    assert st_missing["has_auth_token"] is True
    assert secret_tok not in json.dumps(st_missing)

    # 2. Populate local rules + mode.json and spin up live HTTP server on ephemeral port
    rules_dir.mkdir(parents=True)
    (rules_dir / "manifest.json").write_text(
        json.dumps({
            "bundle_id": "mpb-20261215T171945Z-test1234",
            "rules_count": 2,
            "advisory_ids": ["AITH-ADV-2026-0001", "AITH-ADV-2026-0002"],
            "created_utc": "2026-12-15T17:19:45Z",
        }),
        encoding="utf-8",
    )
    (rules_dir / "active_rules.json").write_text(
        json.dumps([
            {"id": "R-1", "advisory_id": "AITH-ADV-2026-0001", "severity": "CRITICAL", "action": "block", "title": "Block RCE"},
            {"id": "R-2", "advisory_id": "AITH-ADV-2026-0002", "severity": "HIGH", "action": "block", "title": "Block Escape"},
        ]),
        encoding="utf-8",
    )
    (rules_dir / "awseal.json").write_text(
        json.dumps({"tree_digest": "abcd1234", "public_key": "3249be9b", "subject": "test-bundle", "files": {"manifest.json": "aa"}}),
        encoding="utf-8",
    )
    mode_file.write_text(
        json.dumps({"mode": "enforce", "bundle_id": "mpb-20261215T171945Z-test1234", "rules_count": 2, "updated_utc": "2026-12-15T17:19:45Z"}),
        encoding="utf-8",
    )

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), srv_mod.AitherOneHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/microsec/status")
        r = conn.getresponse()
        body = json.loads(r.read().decode("utf-8"))
        assert r.status == 200
        assert body["ok"] is True
        assert body["rules_count"] == 2
        assert body["mode"] == "enforce"
        assert body["bundle_id"] == "mpb-20261215T171945Z-test1234"
        assert len(body["rules"]) == 2
        assert body["last_pull_on_wake_sync"] == "2026-12-15T18:00:00Z"
        assert body["console_url"] == "https://app.aitherium.com/microsec"
        assert body["os_console_url"] == "https://aitherium.com/os/?app=microsec"
        assert secret_tok not in json.dumps(body)

        # POST /api/microsec/sync on prod ring must force dry_run & prod_guarded (never mutate prod!)
        monkeypatch.setattr(srv_mod, "_find_local_bin", lambda name, home=None: None)
        conn.request("POST", "/api/microsec/sync", body=json.dumps({}), headers={"Content-Type": "application/json"})
        r2 = conn.getresponse()
        sync_body = json.loads(r2.read().decode("utf-8"))
        assert r2.status == 200
        assert sync_body["ok"] is True
        assert sync_body["prod_guarded"] is True
        assert sync_body["dry_run"] is True
        assert "status" in sync_body

        # GET /aitherone serves the MicroSec UI panel
        conn.request("GET", "/aitherone")
        r3 = conn.getresponse()
        html_txt = r3.read().decode("utf-8")
        assert r3.status == 200
        assert 'id="panel-microsec"' in html_txt
        assert 'data-tab="microsec"' in html_txt
    finally:
        httpd.shutdown()
        httpd.server_close()
