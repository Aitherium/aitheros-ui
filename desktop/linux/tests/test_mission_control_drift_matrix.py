"""Unit and HTTP handler tests for Mission Control Fleet & Tenant Drift Matrix (R5)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import http.server
import json
import socket
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple


LINUX_DIR = Path(__file__).resolve().parent.parent
MC_BIN = LINUX_DIR / "awnix-mission-control-server"


def _load_mc():
    loader = importlib.machinery.SourceFileLoader("awnix_mc_drift_test", str(MC_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _write_sample_configs(root: Path, hostname: str) -> Tuple[Path, Path, Path]:
    rings_p = root / "rings.yaml"
    rings_p.write_text(
        f"""schema_version: 3
device_rings:
  lanes:
    dev:
      ui_branch: "develop"
      oci_lane: "ghcr.io/aitherium/awnix:dev"
      bootc_image: "ghcr.io/aitherium/awnix:dev"
      approval_required: false
      default_tenant: "aitherium"
      awzeal:
        model_file: "AitherZeal-35B-Engineer-v1-Mixed-body.gguf"
    staging:
      ui_branch: "main"
      oci_lane: "ghcr.io/aitherium/awnix:staging"
      bootc_image: "ghcr.io/aitherium/awnix:staging"
      approval_required: false
      default_tenant: "aitherium"
    prod:
      ui_branch: "release"
      oci_lane: "ghcr.io/aitherium/awnix:prod"
      bootc_image: "ghcr.io/aitherium/awnix:prod"
      approval_required: true
      default_tenant: "garg"
  devices:
    {hostname}:
      hostname: "{hostname}"
      ip: "100.64.0.3"
      ring: "staging"
      ui_branch: "main"
      oci_lane: "ghcr.io/aitherium/awnix:staging"
      approval_required: false
      awzeal_enabled: false
    dgx-spark:
      hostname: "dgx-spark"
      ip: "100.64.0.1"
      ring: "dev"
      ui_branch: "develop"
      oci_lane: "ghcr.io/aitherium/awnix:dev"
      approval_required: false
      awzeal_enabled: true
      awzeal_port: 8124
    garg-jason:
      hostname: "garg-jason"
      ip: "100.64.0.6"
      ring: "prod"
      tenant: "garg"
      ui_branch: "release"
      oci_lane: "ghcr.io/aitherium/awnix:prod"
      approval_required: true
      awzeal_enabled: false
""",
        encoding="utf-8",
    )

    tp_p = root / "tenant_packs.yaml"
    tp_p.write_text(
        """version: 1
tenants:
  aitherium:
    tenant_id: "tnt_aitherium"
    portal_host: "aitherium.com"
    api_host: "api.aitherium.com"
    default_ring: "dev"
    packs: ["aitherium-workspace", "awpatch"]
  garg:
    tenant_id: "tnt_garg"
    portal_host: "garg.aitherium.com"
    api_host: "garg-api.aitherium.com"
    default_ring: "prod"
    packs: ["garg.certtracker"]
  dgg:
    tenant_id: "tnt_dgg"
    portal_host: "dgg.aitherium.com"
    api_host: "dgg-api.aitherium.com"
    default_ring: "staging"
    packs: ["aitherium-workspace"]
  vibe:
    tenant_id: "tnt_vibe"
    portal_host: "vibe.aitherium.com"
    api_host: "vibe-api.aitherium.com"
    default_ring: "staging"
    packs: ["aitherium-workspace"]
""",
        encoding="utf-8",
    )

    checkin_p = root / "fleet-checkin.json"
    checkin_p.write_text(
        json.dumps(
            {
                "ok": True,
                "hostname": hostname,
                "ring": "staging",
                "branch": "main",
                "git_rev": "abc1234",
                "tenant_id": "tnt_aitherium",
                "packs": {
                    "entitled": ["aitherium-workspace", "awpatch"],
                    "synced": ["aitherium-workspace", "awpatch"],
                    "in_sync": True,
                    "status": "in_sync",
                },
                "bootc": {
                    "bootc_available": True,
                    "expected_lane": "ghcr.io/aitherium/awnix:staging",
                    "actual_lane": "ghcr.io/aitherium/awnix:staging",
                    "drifted": False,
                },
            }
        ),
        encoding="utf-8",
    )
    return rings_p, tp_p, checkin_p


def test_drift_matrix_proxies_harness_daemon_with_bearer():
    mc = _load_mc()
    seen: List[Tuple[str, str]] = []

    class StubHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            seen.append((self.path, self.headers.get("Authorization", "")))
            body = json.dumps(
                {
                    "ok": True,
                    "generated_at": "2026-12-14T03:40:00Z",
                    "devices": [{"device": "garg-jason", "ring": "prod", "tenant": "garg", "online": True}],
                    "tenants": [{"tenant": "garg", "tenant_id": "tnt_garg", "ring": "prod"}],
                    "summary": {"total_devices": 1, "in_sync": 0, "drifted": 0, "gated": 1, "offline": 0},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.HTTPServer(("127.0.0.1", 0), StubHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with tempfile.TemporaryDirectory(prefix="mc-tok-") as td:
            tok_p = Path(td) / "harness_token"
            tok_p.write_text("stub-harness-secret\n", encoding="utf-8")
            code, res = mc._fleet_drift_matrix(
                "?include_portal=false",
                harness_url=f"http://127.0.0.1:{port}",
                token_file=tok_p,
            )
        assert code == 200
        assert res["ok"] is True
        assert res["source"] == "harness_daemon"
        assert res["devices"][0]["device"] == "garg-jason"
        assert seen == [("/ops/fleet/drift-matrix?include_portal=false", "Bearer stub-harness-secret")]
    finally:
        srv.shutdown()
        srv.server_close()


def test_drift_matrix_local_fallback_when_daemon_unreachable():
    mc = _load_mc()
    with tempfile.TemporaryDirectory(prefix="mc-fallback-") as td:
        root = Path(td)
        host = socket.gethostname()
        rings_p, tp_p, checkin_p = _write_sample_configs(root, host)
        tok_p = root / "harness_token"
        tok_p.write_text("unused-tok", encoding="utf-8")

        code, res = mc._fleet_drift_matrix(
            harness_url="http://127.0.0.1:1",
            token_file=tok_p,
            rings_path=rings_p,
            tenant_packs_path=tp_p,
            checkin_path=checkin_p,
            home=root,
            timeout=0.5,
        )
        assert code == 200
        assert res["ok"] is True
        assert res["source"] == "local_fallback"

        by_dev = {d["device"]: d for d in res["devices"]}
        local_d = by_dev[host]
        assert local_d["online"] is True
        assert local_d["os"]["status"] == "in_sync"
        assert local_d["ui"]["status"] == "in_sync"
        assert local_d["packs"]["status"] == "in_sync"
        assert local_d["awzeal"]["status"] == "not_applicable"

        garg_d = by_dev["garg-jason"]
        assert garg_d["approval_required"] is True
        assert garg_d["os"]["status"] == "gated"
        assert garg_d["ui"]["status"] == "gated"
        assert garg_d["awzeal"]["status"] == "not_applicable"

        by_ten = {t["tenant"]: t for t in res["tenants"]}
        assert set(by_ten.keys()) >= {"aitherium", "garg", "dgg", "vibe"}
        assert by_ten["garg"]["portal_url"] == "https://garg.aitherium.com"
        assert res["summary"]["total_devices"] == 3
        assert res["summary"]["in_sync"] == 1
        assert res["summary"]["offline"] == 2
        assert res["summary"]["gated"] == 0
        assert (
            res["summary"]["in_sync"]
            + res["summary"]["drifted"]
            + res["summary"]["gated"]
            + res["summary"]["offline"]
            == res["summary"]["total_devices"]
        )

        # When garg-jason is online (via converge receipt), it moves from offline -> gated
        receipt_dir = root / ".aither"
        receipt_dir.mkdir(parents=True, exist_ok=True)
        (receipt_dir / "fleet_converge_receipt.json").write_text(
            json.dumps(
                {
                    "devices": [
                        {
                            "device": "garg-jason",
                            "offline": False,
                            "ok": True,
                            "skipped_reason": "approval_required",
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        code2, res2 = mc._fleet_drift_matrix(
            harness_url="http://127.0.0.1:1",
            token_file=tok_p,
            rings_path=rings_p,
            tenant_packs_path=tp_p,
            checkin_path=checkin_p,
            home=root,
            timeout=0.5,
        )
        assert code2 == 200
        assert res2["summary"]["gated"] == 1
        assert res2["summary"]["offline"] == 1
        assert res2["summary"]["in_sync"] == 1


def test_fleet_promote_validates_and_proxies_decision_card():
    mc = _load_mc()
    captured: List[Dict[str, Any]] = []

    class StubPromoteHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            raw = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
            captured.append(
                {
                    "path": self.path,
                    "auth": self.headers.get("Authorization", ""),
                    "body": raw,
                }
            )
            resp = json.dumps(
                {
                    "ok": True,
                    "status": "pending_approval",
                    "card_id": "card-prom-99",
                    "promotion_id": "prom-99",
                    "source": raw.get("source"),
                    "target": raw.get("target"),
                }
            ).encode("utf-8")
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    with tempfile.TemporaryDirectory(prefix="mc-prom-") as td:
        tok_p = Path(td) / "harness_token"
        # Missing token -> 503
        code_no_tok, res_no_tok = mc._fleet_promote(
            {"source": "staging", "target": "prod"},
            harness_url="http://127.0.0.1:1",
            token_file=tok_p,
        )
        assert code_no_tok == 503
        assert res_no_tok["error"] == "harness_token_missing"

        # Invalid transition -> 400
        tok_p.write_text("prom-secret\n", encoding="utf-8")
        code_bad, _ = mc._fleet_promote(
            {"source": "dev", "target": "prod"},
            harness_url="http://127.0.0.1:1",
            token_file=tok_p,
        )
        assert code_bad == 400

        # Valid Decision-Card gated promote -> 202
        srv = http.server.HTTPServer(("127.0.0.1", 0), StubPromoteHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            code_ok, res_ok = mc._fleet_promote(
                {"source": "staging", "target": "prod"},
                harness_url=f"http://127.0.0.1:{port}",
                token_file=tok_p,
            )
            assert code_ok == 202
            assert res_ok["card_id"] == "card-prom-99"
            assert res_ok["status"] == "pending_approval"
            assert len(captured) == 1
            assert captured[0]["path"] == "/ops/fleet/promote"
            assert captured[0]["auth"] == "Bearer prom-secret"
            assert captured[0]["body"]["require_card"] is True
        finally:
            srv.shutdown()
            srv.server_close()


def test_mission_control_http_routes_render_obsidian_drift_matrix():
    mc = _load_mc()
    srv = mc.ThreadingHTTPServer(("127.0.0.1", 0), mc.MCHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        for path in ("/fleet", "/ops"):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3.0) as r:
                assert r.status == 200
                body = r.read().decode("utf-8")
                assert "FLEET &amp; TENANT DRIFT MATRIX" in body
                assert "Promote dev → staging" in body
                assert "Promote staging → prod (Decision Card)" in body
                assert "#07080B" in body
                assert "JetBrains Mono" in body

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3.0) as r:
            root_html = r.read().decode("utf-8")
            assert 'href="/fleet"' in root_html
            assert "mcPromoteRing('staging','prod')" in root_html

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/fleet/drift-matrix",
            headers={"Authorization": f"Bearer {mc.SESSION_TOKEN}"},
        )
        with urllib.request.urlopen(req, timeout=4.0) as r:
            assert r.status == 200
            data = json.loads(r.read().decode("utf-8"))
            assert data["ok"] is True
            assert isinstance(data["devices"], list)
            assert isinstance(data["tenants"], list)
    finally:
        srv.shutdown()
        srv.server_close()


def test_mission_control_server_hygiene():
    src = MC_BIN.read_text(encoding="utf-8")
    assert "Aether" not in src
    assert "/home/wzns" not in src
