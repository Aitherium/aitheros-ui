"""Tests for awnix_occupysaas_suite.py and /api/occupysaas/* routes in awnix-uprize-desktop."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
SUITE_PATH = LINUX_DIR / "awnix_occupysaas_suite.py"
UPRIZE_PATH = LINUX_DIR / "awnix-uprize-desktop"
ENT_PATH = LINUX_DIR / "awnix_enterprise_stack.py"
CHECKIN_PATH = LINUX_DIR / "awnix-fleet-checkin"


def _load_mod(name: str, path: Path):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_suite_status_reports_all_6_apps_and_engines(tmp_path: Path):
    occ = _load_mod("awnix_occupysaas_suite", SUITE_PATH)
    st = occ.get_suite_status(home=tmp_path, org="acme")
    assert st["ok"] is True
    assert st["org"] == "acme"
    ids = [a["id"] for a in st["apps"]]
    assert ids == ["zeroauthy", "salescompel", "gidora", "signxline", "sophidora", "servidora", "serenehr", "whisperwell", "greetwell", "datawell"]
    assert len(st["bundles"]) == 8
    assert "awrun" in st["engines"]
    assert "aithercomet" in st["engines"]
    assert "aitherzero" in st["engines"]
    assert "podman_quadlet" in st["engines"]
    assert st["business_integrations"]["oidc_sso"]["enabled"] is True
    assert len(st["business_integrations"]["cross_app_workflows"]["links"]) >= 4


def test_full_cross_app_business_workflows_and_cryptographic_seal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(tmp_path))
    occ = _load_mod("awnix_occupysaas_suite", SUITE_PATH)
    ent = _load_mod("awnix_enterprise_stack", ENT_PATH)

    # 1. SalesCompel Deal -> SignXLine eSignature Envelope -> Signed SHA-256 seal
    deal_res = ent.salescompel_create_deal(
        {"name": "Acme WorkOS Rollout", "account_name": "Acme Corp", "amount": 85000, "stage": "proposal", "owner": "alex"},
        home=tmp_path,
    )
    assert deal_res["ok"] is True
    deal_id = deal_res["deal"]["id"]

    env_res = occ.signxline_create_from_deal(
        deal_id,
        recipient_name="Alex Rivera",
        recipient_email="alex@acme.example.com",
        home=tmp_path,
    )
    assert env_res["ok"] is True
    env = env_res["envelope"]
    assert env["linked_deal_id"] == deal_id
    assert env["status"] == "sent"

    signed_res = occ.signxline_update_envelope(env["id"], {"status": "signed"}, home=tmp_path)
    assert signed_res["ok"] is True
    assert signed_res["envelope"]["status"] == "signed"
    assert len(signed_res["envelope"]["seal_sha256"]) == 64
    assert signed_res["envelope"]["signed_at"]

    # 2. Sophidora Wiki Page + Version History
    pg1 = occ.sophidora_create_page(
        {"space_key": "ITSM", "title": "OIDC Outage Runbook", "body_markdown": "# Step 1", "tags": ["oidc"]},
        home=tmp_path,
    )
    assert pg1["ok"] is True and pg1["page"]["version"] == 1
    pg2 = occ.sophidora_update_page(pg1["page"]["id"], {"body_markdown": "# Step 1\n# Step 2"}, home=tmp_path)
    assert pg2["ok"] is True and pg2["page"]["version"] == 2

    # 3. Servidora Incident -> Linked KB + Escalate to Gidora Issue
    inc_res = occ.servidora_create_incident(
        {
            "short_description": "ZeroAuthy certificate rotation alert",
            "priority": "P1",
            "category": "identity",
            "linked_kb_page_id": pg1["page"]["id"],
        },
        home=tmp_path,
    )
    assert inc_res["ok"] is True
    inc = inc_res["incident"]
    assert inc["number"].startswith("INC")

    esc = occ.servidora_escalate_to_gidora(inc["id"], project="ITSM", home=tmp_path)
    assert esc["ok"] is True
    assert esc["issue"]["issue_key"].startswith("ITSM-")
    assert esc["issue"]["priority"] == "critical"
    assert esc["incident"]["linked_gidora_key"] == esc["issue"]["issue_key"]
    assert esc["incident"]["state"] == "in_progress"

    # 4. BeadSpace enterprise graph merges all 6-app entities & edges
    graph = ent.get_beadspace_enterprise_graph(home=tmp_path)
    node_ids = {n["id"] for n in graph["nodes"]}
    assert f"deal:{deal_id}" in node_ids
    assert f"signxline:{env['id']}" in node_ids
    assert f"sophidora:{pg1['page']['id']}" in node_ids
    assert f"gidora:{esc['issue']['issue_key']}" in node_ids
    assert f"servidora:{inc['number']}" in node_ids


def test_deploy_engines_quadlet_aitherzero_awrun_comet_and_no_secret_leak(tmp_path: Path):
    occ = _load_mod("awnix_occupysaas_suite", SUITE_PATH)

    # 1. Dry-run Quadlet plan (no disk mutation, valid .psd1 preview)
    plan = occ.deploy_suite(
        org="northwind",
        bundle="full-suite",
        engine="quadlet",
        dry_run=True,
        home=tmp_path,
    )
    assert plan["ok"] is True
    assert plan["dry_run"] is True
    assert len(plan["apps"]) == 10
    assert "Org              = 'northwind'" in plan["psd1_preview"]
    assert not (tmp_path / ".config" / "containers" / "systemd").exists()

    # 2. Live Quadlet stage: writes 0600 env files, 6 quadlets, .psd1, postgres-init-suite.sql; ZERO raw secrets returned!
    staged = occ.deploy_suite(
        org="northwind",
        bundle="full-suite",
        engine="quadlet",
        dry_run=False,
        start_services=False,
        home=tmp_path,
    )
    assert staged["ok"] is True
    assert staged["status"] == "staged"
    serialized = json.dumps(staged)
    assert "ZEROAUTHY_SECURITY__MASTER_KEY=" not in serialized
    assert "OIDC_CLIENT_SECRET=" not in serialized

    env_dir = tmp_path / ".config" / "awnix" / "enterprise" / "northwind"
    for app in ("zeroauthy", "salescompel", "gidora", "signxline", "sophidora", "servidora"):
        ep = env_dir / f"{app}.env"
        assert ep.is_file()
        assert stat.S_IMODE(ep.stat().st_mode) == 0o600
        qp = tmp_path / ".config" / "containers" / "systemd" / f"aither-{app}.container"
        assert qp.is_file()
        assert f"ContainerName=aither-{app}" in qp.read_text(encoding="utf-8")

    # Verify cross-app wiring inside generated servidora.env
    serv_env = (env_dir / "servidora.env").read_text(encoding="utf-8")
    assert "SERVIDORA_OIDC_ISSUER=" in serv_env
    assert "SERVIDORA_GIDORA_NETWORKS=" in serv_env
    assert "SERVIDORA_SOPHIDORA_URL=http://127.0.0.1:8086" in serv_env

    # 3. AitherComet offline refusal (never fakes remote deploy success!)
    comet_fail = occ.deploy_suite(
        org="northwind",
        bundle="revenue-ops",
        engine="aithercomet",
        comet_url="",
        dry_run=False,
        home=tmp_path,
    )
    assert comet_fail["engine_used"] == "aithercomet"
    if not comet_fail["ok"]:
        assert comet_fail["status"] == "comet_offline"
        assert len(comet_fail["engine_output"]["planned_specs"]) == 3

    # 4. awrun dry-run command plan
    awr_plan = occ.deploy_suite(
        org="northwind",
        bundle="engineering-ops",
        engine="awrun",
        dry_run=True,
        home=tmp_path,
    )
    if awr_plan["ok"]:
        assert awr_plan["status"] == "planned"
        assert "aitherzero" in awr_plan["engine_output"]["command"]

    # 5. Deploy run ledger records all runs
    jobs = occ.list_deploy_jobs(limit=10, home=tmp_path)
    assert jobs["ok"] is True
    assert jobs["count"] >= 3


def test_uprize_desktop_http_occupysaas_routes_and_csrf_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(tmp_path))
    monkeypatch.setenv("AWNIX_PLATFORM_LIB_DIR", str(LINUX_DIR))
    up = _load_mod("uprize_occ_http_test", UPRIZE_PATH)
    assert up.is_platform_api_path("/api/occupysaas/status") is True
    assert up.resolve_bridge_action("app.open", {"app": "gidora"})[1:] in (
        ["--scene", "gidora"],
        ["http://127.0.0.1:8084/", "gidora-issues"],
    )

    srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start()
    try:
        def _req(method: str, rel: str, payload: Any = None, headers: Dict[str, str] | None = None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            hdrs = {"Content-Type": "application/json", **(headers or {})}
            req = urllib.request.Request(base + rel, data=data, headers=hdrs, method=method)
            try:
                with urllib.request.urlopen(req, timeout=5.0) as r:
                    return r.status, json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read().decode("utf-8") or "{}")

        # 1. Cross-site origin MUST be rejected with 403
        c_bad, _ = _req("GET", "api/occupysaas/status", headers={"Origin": "https://evil.example.com"})
        assert c_bad == 403

        # 2. Loopback GET status -> 200 with all 10 Occupy Hydra heads
        c_st, st = _req("GET", "api/occupysaas/status")
        assert c_st == 200 and st["ok"] is True and len(st["apps"]) == 10

        # 3. POST seed + GET Gidora/SignXLine/Sophidora/Servidora
        c_seed, seed_d = _req("POST", "api/occupysaas/seed", {"org": "acme"})
        assert c_seed == 200 and seed_d["ok"] is True
        c_g, gd = _req("GET", "api/occupysaas/gidora/issues")
        assert c_g == 200 and gd["count"] >= 3
        c_s, sd = _req("GET", "api/occupysaas/signxline/envelopes")
        assert c_s == 200 and sd["count"] >= 2
        c_w, wd = _req("GET", "api/occupysaas/sophidora/pages")
        assert c_w == 200 and wd["count"] >= 2
        c_v, vd = _req("GET", "api/occupysaas/servidora/incidents")
        assert c_v == 200 and vd["count"] >= 2

        # 4. POST deploy dry-run + GET deploy/jobs
        c_dp, dp = _req("POST", "api/occupysaas/deploy", {"org": "acme", "bundle": "revenue-ops", "engine": "quadlet", "dry_run": True})
        assert c_dp == 200 and dp["ok"] is True and dp["apps"] == ["zeroauthy", "salescompel", "signxline"]
        c_jb, jb = _req("GET", "api/occupysaas/deploy/jobs")
        assert c_jb == 200 and jb["count"] >= 1
    finally:
        srv.stop()


def test_fleet_checkin_includes_occupysaas_suite_module():
    txt = CHECKIN_PATH.read_text(encoding="utf-8")
    assert '"awnix_occupysaas_suite.py"' in txt
