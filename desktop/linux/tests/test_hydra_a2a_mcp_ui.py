"""Comprehensive tests for awnix_hydra_a2a.py, 8-head Occupy Hydra (SereneHR & Whisperwell),
A2A/1.0 + A2UI v0.9 + MCP-to-UI Studio + Hydra Ops Autopilot, T2 fail-closed safety floors,
live HTTP routes on awnix-uprize-desktop (:47940), and awnix-fleet-checkin registration."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import stat
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
HYDRA_PATH = LINUX_DIR / "awnix_hydra_a2a.py"
SUITE_PATH = LINUX_DIR / "awnix_occupysaas_suite.py"
MGR_PATH = LINUX_DIR / "awnix_server_manager.py"
UPRIZE_PATH = LINUX_DIR / "awnix-uprize-desktop"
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


def _env_isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Tuple[Path, Path]:
    home_dir = tmp_path / "home"
    db_file = tmp_path / "hydra-a2a.db"
    srv_dir = tmp_path / "uprize-server"
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(home_dir))
    monkeypatch.setenv("AWNIX_HYDRA_A2A_DB", str(db_file))
    monkeypatch.setenv("AWNIX_UPRIZE_SERVER_DIR", str(srv_dir))
    monkeypatch.setenv("AWNIX_PLATFORM_LIB_DIR", str(LINUX_DIR))
    monkeypatch.setenv("AWNIX_HYDRA_DISABLE_LLM_PROBE", "1")
    monkeypatch.setenv("AWNIX_UPRIZE_CATALOG", str(tmp_path / "missing-catalog.json"))
    return home_dir, db_file


# ── 1. 14 A2A Agent Cards, Delegation, Validated A2UI v0.9, Handoffs & Events ─

def test_a2a_14_agents_delegate_handoff_dag_and_bidirectional_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home_dir, db_file = _env_isolate(tmp_path, monkeypatch)
    hy = _load_mod("awnix_hydra_a2a", HYDRA_PATH)

    # 1. All 16 canonical A2A/1.0 Agent Cards (5 Spirits + 10 Occupy Hydra Heads + Hydra Ops Autopilot)
    listing = hy.list_a2a_agents(org="acme", home=home_dir)
    assert listing["ok"] is True
    assert listing["protocol"] == "a2a/1.0"
    assert listing["a2ui_version"] == "v0.9"
    assert listing["catalog_id"] == "https://a2ui.org/specification/v0_9/catalogs/basic/catalog.json"
    assert len(listing["agents"]) == 16
    ids = {a["id"] for a in listing["agents"]}
    assert ids == {
        "atlas", "demi", "lyra", "iris", "hydra",
        "zeroauthy-agent", "salescompel-agent", "gidora-agent", "signxline-agent",
        "sophidora-agent", "servidora-agent", "serenehr-agent", "whisperwell-agent",
        "greetwell-agent", "datawell-agent",
        "hydra-ops-agent",
    }
    for card in listing["agents"]:
        assert card["handle"].startswith("@")
        assert card["category"] in ("spirit", "hydra_head", "autopilot")
        assert card["trust_tier_floor"] in ("T0", "T1", "T2")
        assert card["mcp_tools"] and card["handoff_targets"] and card["suggested_prompts"]

    # 2. Seed demo across all 8 heads + Morning Brief
    seeded = hy.seed_hydra_demo(org="acme", home=home_dir, db_path=db_file)
    assert seeded["ok"] is True
    assert stat.S_IMODE(db_file.stat().st_mode) == 0o600

    # 3. Delegate task with on-demand A2UI v0.9 generation + strict validation
    d1 = hy.delegate_a2a_task(
        "serenehr-agent",
        "Review engineering roster and onboard Elena Vasquez",
        org="acme",
        generate_ui=True,
        home=home_dir,
        db_path=db_file,
    )
    assert d1["ok"] is True
    assert d1["surfaceId"].startswith("a2a_serenehr_agent_")
    assert d1["audit_event_id"]
    assert d1["bead"]["source"] == "a2a"
    ok_v, errs = hy.validate_a2ui_v09(d1["a2ui_messages"])
    assert ok_v is True, f"A2UI validation failed: {errs}"
    parsed_lines = [json.loads(line) for line in d1["a2uiSource"].splitlines() if line.strip()]
    assert len(parsed_lines) == 3
    assert parsed_lines[0]["version"] == "v0.9"
    assert any(ev["type"] == "A2UI_SURFACE" for ev in d1["agui_events"])

    # 4. Multi-agent A2A handoff records DAG edge
    ho = hy.handoff_a2a_task(
        "serenehr-agent",
        "servidora-agent",
        d1["task"]["id"],
        "Provision workstation & ZeroAuthy passkey for Elena Vasquez",
        org="acme",
        home=home_dir,
        db_path=db_file,
    )
    assert ho["ok"] is True
    assert ho["task"]["parent_task_id"] == d1["task"]["id"]
    assert ho["task"]["handoff_from"] == "serenehr-agent"
    assert ho["handoff_edge"]["from_agent"] == "serenehr-agent"
    assert ho["handoff_edge"]["to_agent"] == "servidora-agent"
    assert any(ev["type"] == "A2A_HANDOFF" for ev in ho["agui_events"])

    dag = hy.list_a2a_tasks(limit=20, home=home_dir, db_path=db_file)
    assert dag["ok"] is True and dag["count"] >= 2
    assert any(e["to_task_id"] == ho["task"]["id"] for e in dag["edges"])

    # 5. Bidirectional <a2ui-event> callback: mcp_invoke creates real SereneHR employee
    ev_mcp = hy.handle_a2a_task_event(
        d1["task"]["id"],
        "mcp_invoke",
        source_component_id="btn_create_emp",
        context={"pack": "serenehr", "tool": "employees.create", "name": "Elena Vasquez", "role": "Kernel Engineer", "department": "Engineering"},
        org="acme",
        home=home_dir,
        db_path=db_file,
    )
    assert ev_mcp["ok"] is True
    assert ev_mcp["result"]["ok"] is True
    assert ev_mcp["result"]["result"]["employee"]["name"] == "Elena Vasquez"
    assert "createSurface" in ev_mcp["a2uiSource"]

    # 6. Bidirectional <a2ui-event> callback: a2a_handoff returns spawn_window!
    ev_ho = hy.handle_a2a_task_event(
        d1["task"]["id"],
        "a2a_handoff",
        source_component_id="btn_handoff",
        context={"to_agent": "whisperwell-agent", "prompt": "Welcome Elena Vasquez in #ops-events"},
        org="acme",
        home=home_dir,
        db_path=db_file,
    )
    assert ev_ho["ok"] is True
    assert ev_ho["spawn_window"] is not None
    assert ev_ho["spawn_window"]["agentId"] == "whisperwell-agent"
    assert "createSurface" in ev_ho["spawn_window"]["a2uiSource"]

    # 7. Bidirectional <a2ui-event> callback: refine_surface mutates surface in place
    ev_ref = hy.handle_a2a_task_event(
        ho["task"]["id"],
        "refine_surface",
        context={"note": "Prioritize P2 onboarding ticket"},
        org="acme",
        home=home_dir,
        db_path=db_file,
    )
    assert ev_ref["ok"] is True
    ok_r, errs_r = hy.validate_a2ui_v09(ev_ref["a2ui_messages"])
    assert ok_r is True, errs_r


# ── 2. 24+ MCP-to-UI Catalog, Schema Compiler, Live Invocation & T2 Fail-Closed ─

def test_mcp_ui_catalog_projection_real_invocation_and_t2_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home_dir, db_file = _env_isolate(tmp_path, monkeypatch)
    hy = _load_mod("awnix_hydra_a2a", HYDRA_PATH)
    hy.seed_hydra_demo(org="acme", home=home_dir, db_path=db_file)

    # 1. Catalog has 30+ (38) callable MCP tools with complete JSON schemas across all 10 Hydra heads + hydra-ops + uprize-server
    cat = hy.get_mcp_ui_catalog(org="acme", probe_live=False, home=home_dir)
    assert cat["ok"] is True
    assert cat["count"] >= 30
    assert {
        "zeroauthy", "salescompel", "gidora", "signxline", "sophidora", "servidora",
        "serenehr", "whisperwell", "greetwell", "datawell", "hydra-ops", "uprize-server",
    } <= set(cat["packs"])
    for t in cat["tools"]:
        assert t["schema"]["type"] == "object"
        assert isinstance(t["schema"]["properties"], dict)
        assert t["trust_tier"] in ("T0", "T1", "T2")

    # 2. Schema projection -> strictly valid A2UI v0.9 + T2 warning banner on T2 tool
    proj_hr = hy.project_mcp_ui("serenehr", "employees.create", org="acme", home=home_dir)
    assert proj_hr["ok"] is True
    ok_v, errs = hy.validate_a2ui_v09(proj_hr["a2ui_messages"])
    assert ok_v is True, errs
    assert proj_hr["hotbar_actions"][0]["key"] == "F1"

    proj_t2 = hy.project_mcp_ui("hydra-ops", "playbook.run", org="acme", home=home_dir)
    assert proj_t2["ok"] is True
    assert "HARD T2 SAFETY FLOOR" in proj_t2["a2uiSource"]
    assert "approval_card_id" in proj_t2["a2uiSource"]

    # Prompt auto-matching
    proj_auto = hy.project_mcp_ui(prompt="post message to whisperwell stream", org="acme", home=home_dir)
    assert proj_auto["ok"] is True and proj_auto["pack"] == "whisperwell"

    # 3. Live tool invocations across SereneHR, Whisperwell, SalesCompel, Gidora, HydraOps, uprize-server
    r_emp = hy.invoke_mcp_ui_tool("serenehr", "employees.create", {"name": "Kai Sato", "role": "SRE", "department": "Engineering"}, org="acme", home=home_dir, db_path=db_file)
    assert r_emp["ok"] is True and r_emp["result"]["employee"]["name"] == "Kai Sato"
    assert r_emp["receipt_id"] and r_emp["audit_event_id"] and "createSurface" in r_emp["result_a2uiSource"]

    r_ww = hy.invoke_mcp_ui_tool("whisperwell", "messages.post", {"stream": "ops-events", "topic": "mcp-test", "content": "Hello from MCP-to-UI"}, org="acme", home=home_dir, db_path=db_file)
    assert r_ww["ok"] is True and r_ww["result"]["message"]["stream"] == "ops-events"

    r_deal = hy.invoke_mcp_ui_tool("salescompel", "deals.create", {"name": "Helios Sovereign Deal", "account_name": "Helios", "amount": 110000}, org="acme", home=home_dir, db_path=db_file)
    assert r_deal["ok"] is True and r_deal["result"]["deal"]["name"] == "Helios Sovereign Deal"

    r_iss = hy.invoke_mcp_ui_tool("gidora", "issues.create", {"project": "WORKOS", "title": "Ship A2A Studio"}, org="acme", home=home_dir, db_path=db_file)
    assert r_iss["ok"] is True and r_iss["result"]["issue"]["issue_key"].startswith("WORKOS-")

    r_bp = hy.invoke_mcp_ui_tool("uprize-server", "blueprint.plan", {"blueprint_id": "smb-in-a-box"}, org="acme", home=home_dir, db_path=db_file)
    assert r_bp["ok"] is True and "crm-salescompel" in r_bp["result"]["resolved_solutions"]

    r_patch = hy.invoke_mcp_ui_tool("uprize-server", "awpatch.status", {}, org="acme", home=home_dir, db_path=db_file)
    assert r_patch["ok"] is True and "available" in r_patch["result"]

    r_gw_c = hy.invoke_mcp_ui_tool("greetwell", "conversations.create", {"customer_name": "Nora Vance", "subject": "Webhook retry bug", "channel": "widget"}, org="acme", home=home_dir, db_path=db_file)
    assert r_gw_c["ok"] is True and r_gw_c["result"]["conversation"]["customer_name"] == "Nora Vance"
    gw_cid = r_gw_c["result"]["conversation"]["id"]

    r_gw_ai = hy.invoke_mcp_ui_tool("greetwell", "conversations.ai_resolve", {"conversation_id": gw_cid}, org="acme", home=home_dir, db_path=db_file)
    assert r_gw_ai["ok"] is True and r_gw_ai["result"]["conversation"]["ai_resolved"] is True and r_gw_ai["result"]["resolution_cost_usd"] == 0.0

    r_gw_esc = hy.invoke_mcp_ui_tool("greetwell", "escalate_gidora", {"conversation_id": gw_cid, "note": "Repro confirmed on 40MB bundle"}, org="acme", home=home_dir, db_path=db_file)
    assert r_gw_esc["ok"] is True and r_gw_esc["result"]["gidora_issue"]["issue_type"] == "bug"

    r_dw_m = hy.invoke_mcp_ui_tool("datawell", "monitors.create", {"name": "Greetwell Latency SLO", "query": "p95:greetwell.ms > 500", "threshold": 500, "target_head": "greetwell"}, org="acme", home=home_dir, db_path=db_file)
    assert r_dw_m["ok"] is True and r_dw_m["result"]["monitor"]["target_head"] == "greetwell"

    r_dw_e = hy.invoke_mcp_ui_tool("datawell", "events.ingest", {"source_head": "greetwell", "metric_or_event": "ai.resolution", "value": "0.00"}, org="acme", home=home_dir, db_path=db_file)
    assert r_dw_e["ok"] is True and len(r_dw_e["result"]["anb_digest"]) == 64

    # 4. HARD T2 FAIL-CLOSED GUARDS (HTTP 403 approval_required without confirm_t2 + approval_card_id)
    for bad_kwargs in (
        {"confirm_t2": False, "approval_card_id": "card-1"},
        {"confirm_t2": True, "approval_card_id": ""},
        {"confirm_t2": False, "approval_card_id": ""},
    ):
        denied_ks = hy.invoke_mcp_ui_tool(
            "hydra-ops", "playbook.run",
            {"playbook_id": "terminate_kill_switch", "dry_run": False, "target_name": "Contractor X"},
            org="acme", home=home_dir, db_path=db_file, **bad_kwargs,
        )
        assert denied_ks["ok"] is False and denied_ks["http_status"] == 403 and denied_ks["error"] == "approval_required"

        denied_cve = hy.invoke_mcp_ui_tool(
            "hydra-ops", "playbook.run",
            {"playbook_id": "cve_to_patch", "dry_run": False, "target_name": "CVE-2026-9999"},
            org="acme", home=home_dir, db_path=db_file, **bad_kwargs,
        )
        assert denied_cve["ok"] is False and denied_cve["http_status"] == 403 and denied_cve["error"] == "approval_required"

        denied_exp = hy.invoke_mcp_ui_tool(
            "uprize-server", "exposure.set",
            {"item_id": "crm-salescompel", "mode": "public-acme", "public_domain": "acme.example", "dry_run": False},
            org="acme", home=home_dir, db_path=db_file, **bad_kwargs,
        )
        assert denied_exp["ok"] is False and denied_exp["http_status"] == 403 and denied_exp["error"] == "approval_required"

    # 5. Approved T2 succeeds with SHA-256 receipt + awdit event
    ok_cve = hy.invoke_mcp_ui_tool(
        "hydra-ops", "playbook.run",
        {"playbook_id": "cve_to_patch", "dry_run": False, "target_name": "CVE-2026-9999"},
        org="acme", confirm_t2=True, approval_card_id="t2_cve_patch_acme",
        home=home_dir, db_path=db_file,
    )
    assert ok_cve["ok"] is True and ok_cve["receipt_id"] and ok_cve["audit_event_id"]


# ── 3. Hydra Ops Autopilot: Morning Brief, T1 Batch, All 5 Playbooks & Rollback ─

def test_hydra_ops_morning_brief_all_5_playbooks_rollback_and_ssrf_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home_dir, db_file = _env_isolate(tmp_path, monkeypatch)
    hy = _load_mod("awnix_hydra_a2a", HYDRA_PATH)
    occ = _load_mod("awnix_occupysaas_suite", SUITE_PATH)

    hy.seed_hydra_demo(org="acme", home=home_dir, db_path=db_file)

    # 1. Brief reports T0, T1, T2, Earned Autonomy, 6 playbooks, 4 Sovereign Foundation Roles
    brief = hy.get_hydra_ops_brief(org="acme", home=home_dir, db_path=db_file)
    assert brief["ok"] is True
    assert brief["counts"]["t1_pending"] == 3
    assert brief["counts"]["t2_pending"] == 2
    assert len(brief["playbooks"]) == 6
    assert len(brief["earned_autonomy"]) >= 5
    assert len(brief["sovereign_roles"]) == 4

    # SSRF fail-closed on non-allowlisted remote_url
    bad_rem = hy.get_hydra_ops_brief(org="acme", remote_url="http://169.254.169.254/latest/meta-data", home=home_dir, db_path=db_file)
    assert bad_rem["remote_sync"]["ok"] is False and bad_rem["remote_sync"]["error"] == "remote_url_not_allowlisted"

    # 2. T1 1-Click Approve All -> updates Earned Autonomy -> 1-Click Rollback restores pending!
    ap_t1 = hy.approve_t1_batch(org="acme", home=home_dir, db_path=db_file)
    assert ap_t1["ok"] is True and ap_t1["approved_count"] == 3 and ap_t1["receipt_id"]
    after_t1 = hy.get_hydra_ops_brief(org="acme", home=home_dir, db_path=db_file)
    assert after_t1["counts"]["t1_pending"] == 0

    rb_t1 = hy.rollback_hydra_receipt(org="acme", receipt_id=ap_t1["receipt_id"], home=home_dir, db_path=db_file)
    assert rb_t1["ok"] is True and rb_t1["rolled_back"] is True and len(rb_t1["reverted"]) == 3
    restored = hy.get_hydra_ops_brief(org="acme", home=home_dir, db_path=db_file)
    assert restored["counts"]["t1_pending"] == 3

    # 3. T2 Decision Card fail-closed without approval_card_id, succeeds with one
    t2_id = brief["t2_decision_cards"][0]["id"]
    t2_deny = hy.decide_t2_card(org="acme", card_id=t2_id, decision="approve", approval_card_id="", home=home_dir, db_path=db_file)
    assert t2_deny["ok"] is False and t2_deny["http_status"] == 403 and t2_deny["error"] == "approval_required"
    t2_ok = hy.decide_t2_card(org="acme", card_id=t2_id, decision="approve", approval_card_id="DEC-2026-001", home=home_dir, db_path=db_file)
    assert t2_ok["ok"] is True and t2_ok["card"]["status"] == "approved"

    # 4. Run ALL 5 cross-app playbooks + verify real cross-head ledger writes + 1-click rollback
    emps_before = occ.list_serenehr_employees("acme", home=home_dir)["count"]
    pb_hire = hy.run_hydra_playbook("acme", "hire_to_onboard", {"target_name": "Samira Patel"}, dry_run=False, home=home_dir, db_path=db_file)
    assert pb_hire["ok"] is True and len(pb_hire["steps_executed"]) == 4
    assert occ.list_serenehr_employees("acme", home=home_dir)["count"] == emps_before + 1

    # Rollback hire_to_onboard removes created records cleanly!
    rb_hire = hy.rollback_hydra_receipt("acme", pb_hire["receipt_id"], home=home_dir, db_path=db_file)
    assert rb_hire["ok"] is True and len(rb_hire["reverted"]) >= 4
    assert occ.list_serenehr_employees("acme", home=home_dir)["count"] == emps_before

    pb_deal = hy.run_hydra_playbook("acme", "deal_to_delivery", {"target_name": "Vanguard Labs"}, dry_run=False, home=home_dir, db_path=db_file)
    assert pb_deal["ok"] is True and len(pb_deal["steps_executed"]) == 4

    pb_inc = hy.run_hydra_playbook("acme", "incident_to_kb", {"target_name": "DNS Split-Horizon Drift"}, dry_run=False, home=home_dir, db_path=db_file)
    assert pb_inc["ok"] is True and len(pb_inc["steps_executed"]) == 4

    # Hard T2 playbooks refuse live without confirm_t2 + approval_card_id, succeed when approved
    assert hy.run_hydra_playbook("acme", "terminate_kill_switch", {"target_name": "Bob"}, dry_run=False, home=home_dir, db_path=db_file)["http_status"] == 403
    pb_ks = hy.run_hydra_playbook("acme", "terminate_kill_switch", {"target_name": "Bob"}, dry_run=False, confirm_t2=True, approval_card_id="DEC-KS-9", home=home_dir, db_path=db_file)
    assert pb_ks["ok"] is True and pb_ks["applied"] is True

    assert hy.run_hydra_playbook("acme", "cve_to_patch", {"target_name": "CVE-2026-1337"}, dry_run=False, home=home_dir, db_path=db_file)["http_status"] == 403
    pb_cve = hy.run_hydra_playbook("acme", "cve_to_patch", {"target_name": "CVE-2026-1337"}, dry_run=False, confirm_t2=True, approval_card_id="DEC-CVE-7", home=home_dir, db_path=db_file)
    assert pb_cve["ok"] is True and pb_cve["applied"] is True

    # 6th playbook: ticket_to_resolution ($0.00 AI reply + DataWell .anb receipt + rollback!)
    convs_before = occ.list_greetwell_conversations("acme", home=home_dir)["count"]
    pb_tkt = hy.run_hydra_playbook("acme", "ticket_to_resolution", {"target_name": "Helios Corp", "escalate_gidora": True}, dry_run=False, home=home_dir, db_path=db_file)
    assert pb_tkt["ok"] is True and len(pb_tkt["steps_executed"]) >= 5
    assert occ.list_greetwell_conversations("acme", home=home_dir)["count"] == convs_before + 1
    rb_tkt = hy.rollback_hydra_receipt("acme", pb_tkt["receipt_id"], home=home_dir, db_path=db_file)
    assert rb_tkt["ok"] is True and occ.list_greetwell_conversations("acme", home=home_dir)["count"] == convs_before


# ── 4. Live HTTP Round-Trip on UprizeLocalWebServer (:47940) + Fleet Checkin ─

def test_uprize_desktop_http_hydra_a2a_mcp_serenehr_whisperwell_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _env_isolate(tmp_path, monkeypatch)
    up = _load_mod("uprize_hydra_http_test", UPRIZE_PATH)

    assert up.is_platform_api_path("/api/hydra/ops/brief") is True
    assert up.is_platform_api_path("/api/a2a/agents") is True
    assert up.is_platform_api_path("/api/mcp-ui/catalog") is True
    for sc in ("a2a", "mcp-ui", "hydra", "serenehr", "whisperwell", "greetwell", "datawell", "hydra-desk", "workos-mode"):
        assert sc in up._VALID_SCENES
    assert up.resolve_bridge_action("app.open", {"app": "hydra-desk"})[1:] == ["--scene", "hydra-desk"]
    assert up.resolve_bridge_action("app.open", {"app": "workos-mode"})[1:] == ["--scene", "hydra-desk"]

    srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start()
    try:
        def _req(method: str, rel: str, payload: Any = None, headers: Dict[str, str] | None = None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            hdrs = {"Content-Type": "application/json", **(headers or {})}
            req = urllib.request.Request(base + rel, data=data, headers=hdrs, method=method)
            try:
                with urllib.request.urlopen(req, timeout=10.0) as r:
                    return r.status, json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read().decode("utf-8") or "{}")

        # CSRF / Cross-origin guard on all new route families
        for ep in (
            "api/a2a/agents",
            "api/mcp-ui/catalog",
            "api/hydra/ops/brief",
            "api/occupysaas/serenehr/employees",
            "api/occupysaas/whisperwell/streams",
            "api/occupysaas/greetwell/conversations",
            "api/occupysaas/datawell/monitors",
        ):
            assert _req("GET", ep, headers={"Origin": "https://evil.example"})[0] == 403

        # 1. Seed Hydra Demo
        c, sd = _req("POST", "api/hydra/ops/seed-demo", {"org": "acme"})
        assert c == 200 and sd["ok"] is True

        # 2. A2A Agents (16), Delegate, Handoff, Event, Tasks, Events
        c, ag = _req("GET", "api/a2a/agents?org=acme")
        assert c == 200 and len(ag["agents"]) == 16

        c, dl = _req("POST", "api/a2a/delegate", {"agent": "hydra-ops-agent", "prompt": "Prepare 60s morning brief", "org": "acme", "generate_ui": True})
        assert c == 200 and dl["ok"] is True and "createSurface" in dl["a2uiSource"]
        tid = dl["task"]["id"]

        c, ho = _req("POST", "api/a2a/handoff", {"from_agent": "hydra-ops-agent", "to_agent": "serenehr-agent", "parent_task_id": tid, "prompt": "Check PTO queue", "org": "acme"})
        assert c == 200 and ho["ok"] is True and ho["handoff_edge"]["to_agent"] == "serenehr-agent"

        c, ev = _req("POST", f"api/a2a/tasks/{tid}/event", {"action_name": "approve_t1", "org": "acme"})
        assert c == 200 and ev["ok"] is True and ev["result"]["approved_count"] >= 1

        c, ts = _req("GET", "api/a2a/tasks?limit=10")
        assert c == 200 and ts["count"] >= 2 and len(ts["edges"]) >= 1

        c, ge = _req("GET", "api/a2a/events?limit=20")
        assert c == 200 and ge["count"] >= 4

        # 3. MCP-to-UI Catalog, Project, Invoke & T2 403
        c, mc = _req("GET", "api/mcp-ui/catalog?org=acme&probe_live=0")
        assert c == 200 and mc["count"] >= 24

        c, mp = _req("POST", "api/mcp-ui/project", {"pack": "serenehr", "tool": "pto.request", "org": "acme"})
        assert c == 200 and mp["ok"] is True and "createSurface" in mp["a2uiSource"]

        c, mi_ok = _req("POST", "api/mcp-ui/invoke", {"pack": "serenehr", "tool": "employees.list", "arguments": {}, "org": "acme"})
        assert c == 200 and mi_ok["ok"] is True and mi_ok["result"]["count"] >= 3

        c, mi_403 = _req("POST", "api/mcp-ui/invoke", {
            "pack": "hydra-ops", "tool": "playbook.run",
            "arguments": {"playbook_id": "terminate_kill_switch", "dry_run": False, "target_name": "Mallory"},
            "org": "acme",
        })
        assert c == 403 and mi_403["ok"] is False and mi_403["error"] == "approval_required"

        # 4. Hydra Ops Brief (6 playbooks), Playbook 403/200, Decide T2, Rollback
        c, br = _req("GET", "api/hydra/ops/brief?org=acme")
        assert c == 200 and len(br["playbooks"]) == 6 and len(br["sovereign_roles"]) == 4

        c, pb_403 = _req("POST", "api/hydra/ops/playbook", {"org": "acme", "playbook_id": "cve_to_patch", "dry_run": False})
        assert c == 403 and pb_403["error"] == "approval_required"

        c, pb_ok = _req("POST", "api/hydra/ops/playbook", {
            "org": "acme", "playbook_id": "cve_to_patch", "dry_run": False,
            "confirm_t2": True, "approval_card_id": "CARD-HTTP-42", "target_name": "CVE-2026-4242",
        })
        assert c == 200 and pb_ok["applied"] is True and pb_ok["receipt_id"]

        c, rb = _req("POST", "api/hydra/ops/rollback", {"org": "acme", "receipt_id": pb_ok["receipt_id"]})
        assert c == 200 and rb["rolled_back"] is True

        # 5. SereneHR HTTP CRUD (employees, PTO GET/POST/PATCH, onboarding)
        c, emps = _req("GET", "api/occupysaas/serenehr/employees?org=acme")
        assert c == 200 and emps["count"] >= 3
        c, emp_new = _req("POST", "api/occupysaas/serenehr/employees", {"org": "acme", "name": "Nadia Cho", "role": "Staff SRE", "department": "Engineering"})
        assert c == 200 and emp_new["employee"]["ada_vault_isolated"] is True
        emp_num = emp_new["employee"]["emp_number"]

        c, pto_new = _req("POST", "api/occupysaas/serenehr/pto", {"org": "acme", "employee_id": emp_num, "start_date": "2027-03-01", "end_date": "2027-03-03", "reason": "Spring break"})
        assert c == 200 and pto_new["request"]["status"] == "pending"
        pto_id = pto_new["request"]["id"]

        c, pto_upd = _req("PATCH", "api/occupysaas/serenehr/pto", {"org": "acme", "pto_id": pto_id, "status": "approved"})
        assert c == 200 and pto_upd["request"]["status"] == "approved"

        c, onb = _req("GET", f"api/occupysaas/serenehr/onboarding?org=acme&employee_id={emp_num}")
        assert c == 200 and onb["count"] >= 4

        # 6. Whisperwell HTTP CRUD (streams, messages)
        c, strms = _req("GET", "api/occupysaas/whisperwell/streams?org=acme")
        assert c == 200 and strms["count"] >= 3
        c, snew = _req("POST", "api/occupysaas/whisperwell/streams", {"org": "acme", "name": "security-ops", "description": "CVE & awpatch alerts"})
        assert c == 200 and snew["stream"]["name"] == "security-ops"

        c, mnew = _req("POST", "api/occupysaas/whisperwell/messages", {"org": "acme", "stream": "security-ops", "topic": "awpatch", "sender": "@hydra", "content": "Verified Ed25519 rule bundle."})
        assert c == 200 and mnew["message"]["stream"] == "security-ops"

        c, mlist = _req("GET", "api/occupysaas/whisperwell/messages?org=acme&stream=security-ops")
        assert c == 200 and mlist["count"] >= 1

        # 7. Greetwell HTTP CRUD (conversations + reply with $0.00 AI resolve + escalate to Gidora bug!)
        c, gws = _req("GET", "api/occupysaas/greetwell/conversations?org=acme")
        assert c == 200 and gws["count"] >= 2 and gws["ai_cost_per_resolution_usd"] == 0.0
        c, gwc = _req("POST", "api/occupysaas/greetwell/conversations", {
            "org": "acme", "customer_name": "Aria Kim", "customer_email": "aria@client.example.com",
            "subject": "SSO token refresh glitch", "channel": "widget", "priority": "high", "message": "Token expired early.",
        })
        assert c == 200 and gwc["conversation"]["status"] == "open"
        gwc_id = gwc["conversation"]["id"]
        c, gwr = _req("POST", "api/occupysaas/greetwell/conversations/reply", {
            "org": "acme", "conversation_id": gwc_id, "sender": "@greetwell-agent",
            "body": "Escalating token refresh bug to Gidora engineering.", "ai_resolved": False, "escalate_gidora": True,
        })
        assert c == 200 and gwr["conversation"]["status"] == "escalated" and gwr["gidora_issue"]["issue_type"] == "bug"

        # 8. DataWell HTTP CRUD (SLO monitors + events with Chronicle .anb SHA-256 digest!)
        c, dwm = _req("GET", "api/occupysaas/datawell/monitors?org=acme")
        assert c == 200 and dwm["count"] >= 3
        c, dwm_new = _req("POST", "api/occupysaas/datawell/monitors", {
            "org": "acme", "name": "DataWell Trace Drop Monitor", "query": "sum(last_5m):otlp.dropped > 0",
            "threshold": 0.0, "severity": "critical", "target_head": "datawell",
        })
        assert c == 200 and dwm_new["monitor"]["severity"] == "critical"
        c, dwe_new = _req("POST", "api/occupysaas/datawell/events", {
            "org": "acme", "source_head": "greetwell", "metric_or_event": "support.ai_resolved",
            "value": "0.00_usd", "severity": "info", "receipt_id": gwc_id,
        })
        assert c == 200 and len(dwe_new["anb_digest"]) == 64
        c, dwel = _req("GET", "api/occupysaas/datawell/events?org=acme&source_head=greetwell")
        assert c == 200 and dwel["count"] >= 1
    finally:
        srv.stop()


def test_fleet_checkin_and_hygiene_invariants():
    fc = _load_mod("fc_hydra_a2a_test", CHECKIN_PATH)
    assert "awnix_hydra_a2a.py" in fc.BIN_FILES
    triggers = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert "awnix_hydra_a2a.py" in triggers["awnix-uprize-desktop.service"]

    for p in (HYDRA_PATH, SUITE_PATH, MGR_PATH, UPRIZE_PATH, CHECKIN_PATH):
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {p}"
        txt = raw.decode("utf-8")
        assert "/home/wzns" not in txt, f"/home/wzns in {p}"
        assert "/run/user/1000" not in txt, f"/run/user/1000 in {p}"
        assert "Aether" not in txt, f"Aether in {p}"
