"""Wave 8 tests: native MicroSec inside awnix Mission Control (:9446), Control Center, Doctor & Rolodex v22/v6."""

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

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent
PALETTE_BIN = LINUX_DIR / "awnix-palette"
MC_SERVER_BIN = LINUX_DIR / "awnix-mission-control-server"
MC_LAUNCHER_BIN = LINUX_DIR / "awnix-mission-control"
CC_BIN = LINUX_DIR / "awnix-control-center"
DOCTOR_BIN = LINUX_DIR / "awnix-doctor"
CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"
AITHERONE_BIN = LINUX_DIR / "awnix-aitherone-server"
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


def test_aitherone_stays_pure_office_suite_without_microsec_tab():
    one_html = (UI_DIR / "one.html").read_text(encoding="utf-8")
    one_js = (UI_DIR / "one.js").read_text(encoding="utf-8")
    a1_srv = AITHERONE_BIN.read_text(encoding="utf-8")
    assert 'data-tab="microsec"' not in one_html
    assert 'id="panel-microsec"' not in one_html
    assert "/api/microsec/" not in one_js
    assert "/api/microsec/" not in a1_srv


def test_awnix_palette_rolodex_v22_and_doorways_point_to_mission_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    mod = _load_mod("awnix_palette_w8_test", PALETTE_BIN)
    assert mod.ROLODEX_SCHEMA_VERSION >= 22

    by_id = {it["id"]: it for it in mod.DEFAULT_AWNIX_ROLODEX}
    assert "microsec" in by_id
    card = by_id["microsec"]
    assert card["title"] == "Aither MicroSec"
    assert card["target"] == "microsec"
    assert ":9446" in card["subtitle"]
    assert ":8224" not in card["subtitle"]
    assert "dark matters" not in json.dumps(card).lower()

    # Upgrading from v21 rewrites stale :8224 subtitle to Mission Control :9446
    v21_items = [
        {"id": "microsec", "title": "Aither MicroSec", "subtitle": "Old (:8224/#microsec)", "kind": "app", "target": "microsec", "deck": "Ops"}
    ]
    migrated = mod.migrate_rolodex_list(v21_items, version=21, customer_tenant=True)
    m_by_id = {it["id"]: it for it in migrated}
    assert "microsec" in m_by_id
    assert ":9446" in m_by_id["microsec"]["subtitle"]
    assert "darkmatters" not in m_by_id
    assert "saga-studio" not in m_by_id

    # Verify portability dynamically under an isolated $HOME so running as any local user never leaks a hardcoded path
    fake_home = tmp_path / "portable-home"
    (fake_home / ".local" / "bin").mkdir(parents=True)
    (fake_home / ".local" / "bin" / "awnix-mission-control").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))

    cmd = mod.rolodex_cmd_for_item(card)
    assert ("awnix-mission-control" in cmd and "--view security" in cmd) or "127.0.0.1:9446/?view=security" in cmd
    assert "8224" not in cmd
    assert ("/home/" + "wzns") not in cmd
    assert ("/home/" + "wzns") not in PALETTE_BIN.read_text(encoding="utf-8")

    hits = {r["id"]: r for r in mod.headless_search("microsec")}
    assert "ctrl-microsec" in hits
    assert "awnix-mission-control --view security" in hits["ctrl-microsec"]["cmd"]


def test_awdesk_rolodex_v6_and_desktop_launcher_doorways():
    src = ENCASING_SHELL.read_text(encoding="utf-8")
    m_ver = re.search(r"const ROLODEX_SCHEMA_VERSION = (\d+);", src)
    assert m_ver is not None and int(m_ver.group(1)) >= 8, "Expected ROLODEX_SCHEMA_VERSION >= 8"
    assert 'id: "microsec"' in src
    assert 'openLocalMissionControl("/?view=security"' in src
    assert "8224/aitherone#microsec" not in src
    assert ("/home/" + "wzns") not in src

    proc = subprocess.run(["node", "--check", str(ENCASING_SHELL)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr

    txt = DESKTOP_FILE.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in txt
    assert "Name=Aither MicroSec" in txt
    assert "awnix-mission-control" in txt
    assert "--view security" in txt
    assert "awnix-aitherone" not in txt
    assert "8224" not in txt
    assert ("/home/" + "wzns") not in txt
    assert "\r\n" not in txt


def test_fleet_checkin_distributes_all_wave8_microsec_management_binaries(tmp_path: Path):
    mod = _load_mod("awnix_fleet_checkin_w8_test", CHECKIN_BIN)
    plan = mod._collect_artifact_plan(LINUX_DIR, home=tmp_path)
    labels = {item[4] for item in plan}
    for req in (
        "bin/awnix-mission-control",
        "bin/awnix-mission-control-server",
        "bin/awnix-control-center",
        "bin/awnix-doctor",
        "bin/awnix-palette",
        "bin/awnix-aitherone-server",
        "desktop/aither-microsec.desktop",
        "ui/one.html",
        "ui/one.js",
        "ui/one.css",
    ):
        assert req in labels, f"missing {req}"


def test_mission_control_microsec_routes_ops_fleet_and_409_prod_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    mc = _load_mod("awnix_mc_w8_test", MC_SERVER_BIN)
    fake_home = tmp_path / "home"
    (fake_home / ".aither").mkdir(parents=True)
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".local" / "state" / "aitheros").mkdir(parents=True)

    (fake_home / ".aither" / "desk-tenant.json").write_text(
        json.dumps({"tenant_id": "tnt_garg", "brand": "GargBot", "theme": "gargbot"}),
        encoding="utf-8",
    )
    (fake_home / ".config" / "awnix" / "fleet-checkin.json").write_text(
        json.dumps({"ring": "prod", "approval_required": True, "branch": "release"}),
        encoding="utf-8",
    )

    rules_dir = tmp_path / "microsec-rules"
    rules_dir.mkdir()
    (rules_dir / "manifest.json").write_text(
        json.dumps({"bundle_id": "mpb-20261215-w8", "rules_count": 2, "advisory_ids": ["ADV-1", "ADV-2"]}),
        encoding="utf-8",
    )
    (rules_dir / "active_rules.json").write_text(
        json.dumps([
            {"id": "R1", "advisory_id": "ADV-1", "severity": "CRITICAL", "action": "drop_and_alert", "title": "Block RCE"},
            {"id": "R2", "advisory_id": "ADV-2", "severity": "HIGH", "action": "drop_and_alert", "title": "Block Exfil"},
        ]),
        encoding="utf-8",
    )
    (rules_dir / "awseal.json").write_text(
        json.dumps({"signature": "sig1", "tree_digest": "dig1", "public_key": "pub1"}),
        encoding="utf-8",
    )
    mode_file = tmp_path / "microsec-rules.mode.json"
    mode_file.write_text(
        json.dumps({"mode": "shadow", "bundle_id": "mpb-20261215-w8", "rules_count": 2}),
        encoding="utf-8",
    )
    elf_bin = tmp_path / "awzeal-microsec"
    hdr = bytearray(64)
    hdr[0:4] = b"\x7fELF"
    hdr[4] = 2
    hdr[5] = 1
    elf_bin.write_bytes(bytes(hdr))
    elf_bin.chmod(0o755)

    monkeypatch.setattr(mc, "MICROSEC_RULES_DIR", rules_dir)
    monkeypatch.setattr(mc, "MICROSEC_MODE_FILE", mode_file)
    monkeypatch.setattr(mc, "MICROSEC_BIN_PATH", elf_bin)
    monkeypatch.setattr(mc, "THREAT_FEED_API_BASE", "http://127.0.0.1:1")
    monkeypatch.setenv("AITHER_THREAT_FEED_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("HOME", str(fake_home))

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), mc.MCHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        for route in ("/security", "/?view=security"):
            conn.request("GET", route)
            r = conn.getresponse()
            html_txt = r.read().decode("utf-8")
            assert r.status == 200
            assert 'data-awnix-native-hub="security"' in html_txt
            assert "MicroSec Shield &amp; Patches" in html_txt or "MicroSec Shield & Patches" in html_txt
            assert "btn-ms-sync" in html_txt

        conn.request("GET", "/fleet")
        rf = conn.getresponse()
        fleet_html = rf.read().decode("utf-8")
        assert rf.status == 200
        assert "<th>MicroSec</th>" in fleet_html

        auth_hdrs = {"Authorization": f"Bearer {mc.SESSION_TOKEN}"}
        conn.request("GET", "/api/microsec/status", headers=auth_hdrs)
        rs = conn.getresponse()
        st = json.loads(rs.read().decode("utf-8"))
        assert rs.status == 200
        assert st["ok"] is True
        assert st["tenant_id"] == "tnt_garg"
        assert st["rules_count"] == 2
        assert st["mode"] == "shadow"
        assert st["binary"]["static_zero_libc"] is True

        # Hard fail-closed 409 on prod ring when requesting enforce without approval
        conn.request(
            "POST",
            "/api/microsec/mode",
            body=json.dumps({"mode": "enforce"}),
            headers={"Content-Type": "application/json", **auth_hdrs},
        )
        rm = conn.getresponse()
        mb = json.loads(rm.read().decode("utf-8"))
        assert rm.status == 409
        assert mb["ok"] is False
        assert mb["error"] == "approval_required"

        # Invalid mode returns 400
        conn.request(
            "POST",
            "/api/microsec/mode",
            body=json.dumps({"mode": "bogus"}),
            headers={"Content-Type": "application/json", **auth_hdrs},
        )
        rb = conn.getresponse()
        rb.read()
        assert rb.status == 400

        # Prod sync forces dry_run
        monkeypatch.setattr(mc, "_ms_find_bin", lambda name, home=None: None)
        conn.request("POST", "/api/microsec/sync", body="{}", headers={"Content-Type": "application/json", **auth_hdrs})
        ry = conn.getresponse()
        yb = json.loads(ry.read().decode("utf-8"))
        assert ry.status == 200
        assert yb["ok"] is True
        assert yb["prod_guarded"] is True
        assert yb["dry_run"] is True
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_control_center_and_doctor_self_tests_pass():
    cc_proc = subprocess.run([sys.executable, str(CC_BIN), "--self-test"], capture_output=True, text=True, check=False)
    assert cc_proc.returncode == 0, cc_proc.stdout + cc_proc.stderr
    assert "PASS" in cc_proc.stdout

    doc_proc = subprocess.run([sys.executable, str(DOCTOR_BIN), "--self-test"], capture_output=True, text=True, check=False)
    assert doc_proc.returncode == 0, doc_proc.stdout + doc_proc.stderr
    assert "PASS" in doc_proc.stdout
