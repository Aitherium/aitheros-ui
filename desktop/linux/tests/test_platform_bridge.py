"""Comprehensive unit & loopback HTTP integration tests for awnix_platform_bridge.py.

Covers:
  1. GET /api/apps/catalog & POST /api/apps/launch (native .desktop + 10 flagship + OccupySaaS services, allowlist security, Hyprland focus)
  2. GET /api/platform/summary (concurrent 1.5s probes, 15s TTL cache, ?force=1, secret scrubbing)
  3. 6-Layer 2,022+ MCP Architecture on GET /api/mcp/tools, POST /api/mcp/call & /api/mcp/decisions/*:
     - 2-hop --routed progressive disclosure (hard 1..8 schema cap, 3 meta-tools)
     - Per-agent capability envelopes (Prospero/Demiurge/Atlas/Athena) + A2A delegate_to handoff
     - 3-step LoRA trace (:intent-slot-router -> :tool-reach schema validation + 1 self-repair -> :ignis post-check)
     - Read-Auto (<=4 hops) vs Write-Gated Decision Card staging (202, ok:false, pending_approval) & exact-payload replay
     - Decoy tools quarantine & awtoll telemetry logging
  4. GET /api/packs-skills & POST /api/packs-skills/action (37 packs, 112 skills, 102 bricks, 62 Forge personas across 11 divisions)
  5. GET /api/platform/software-factory & POST /api/platform/dispatch ($0 Sovereign Fusion, allowlisted dispatch actions)
  6. Live loopback HTTP server integration on BOTH awnix-hearth-desktop (:47942) and awnix-uprize-desktop (:47940)
  7. Tier profiles Obsidian + Amber palette scrub, macOS/Pop!_OS hearth default_apps, fairies default_services, LF hygiene & zero banned hexes
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _http_json(url: str, *, method: str = "GET", body: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Accept": "application/json"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as he:
        raw = he.read().decode("utf-8", errors="replace")
        return he.code, json.loads(raw) if raw.strip() else {"ok": False}


# ── 1. Catalog & Strictly Allowlisted Launcher ──────────────────────────────


def test_apps_catalog_merges_desktop_flagship_and_services_and_enforces_launch_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load("awnix_platform_bridge_cat_test", "awnix_platform_bridge.py")
    br.clear_caches()

    apps_dir = tmp_path / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True)
    (apps_dir / "awnix-strata-files.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Strata Files\nComment=Sovereign file explorer\n"
        "Exec=awnix-strata-files %U\nIcon=folder\nCategories=System;FileManager;\n",
        encoding="utf-8",
    )
    (apps_dir / "hidden-tool.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Hidden\nExec=true\nNoDisplay=true\n",
        encoding="utf-8",
    )

    fake_windows = [
        {"address": "0x55aa11", "class": "awnix-strata-files", "title": "Strata Files — Home", "workspace": 1, "focused": True},
    ]

    cat = br.build_apps_catalog(
        home=tmp_path,
        script_dir=LINUX_DIR,
        desktop_dirs=[apps_dir, LINUX_DIR],
        hypr_runner=lambda: fake_windows,
        systemctl_runner=lambda u: "active" if u == "aither-salescompel.service" else "inactive",
        include_system_usr=False,
    )
    assert cat["ok"] is True
    assert cat["counts"]["flagship"] == 10
    assert cat["counts"]["total"] >= 40
    assert set(cat["taxonomy"].keys()) == {"projects", "completed_apps", "completed_solutions"}

    by_id = {a["id"]: a for a in cat["apps"]}
    assert "hidden-tool" not in by_id
    # All 10 flagship apps present
    for fid in ("atlas", "iris", "saga", "demi", "vera", "hera", "eusyra-studio", "darkmatter-engine", "dark-matters", "aithernet"):
        assert fid in by_id and by_id[fid]["kind"] == "flagship"
    # Native .desktop matched against live Hyprland window
    assert by_id["awnix-strata-files"]["running"] is True
    assert by_id["awnix-strata-files"]["windows"][0]["address"] == "0x55aa11"
    assert "hearth" in by_id["awnix-strata-files"]["tiers"]
    # OccupySaaS systemd service active status wired
    assert by_id["salescompel"]["service_unit"] == "aither-salescompel.service"
    assert by_id["salescompel"]["service_active"] is True
    assert by_id["salescompel"]["running"] is True

    # Tier filtering works cleanly
    cat_home = br.build_apps_catalog(
        tier="hearth",
        home=tmp_path,
        script_dir=LINUX_DIR,
        desktop_dirs=[apps_dir, LINUX_DIR],
        hypr_runner=lambda: [],
        systemctl_runner=lambda _u: "inactive",
        include_system_usr=False,
    )
    assert all("hearth" in a["tiers"] for a in cat_home["apps"])

    # Launch security: unknown / shell-injection IDs strictly rejected (zero arbitrary exec!)
    spawned: List[List[str]] = []

    def fake_spawn(argv: List[str]):
        spawned.append(argv)
        return True, 99123, None

    code_bad, res_bad = br.launch_catalog_app("rm -rf /", home=tmp_path, spawner=fake_spawn, include_system_usr=False)
    assert code_bad == 400 and res_bad["ok"] is False and spawned == []

    code_unk, res_unk = br.launch_catalog_app("not-in-catalog-app", home=tmp_path, spawner=fake_spawn, include_system_usr=False)
    assert code_unk == 404 and res_unk["ok"] is False and spawned == []

    # Launch running native app -> focuses existing Hyprland window
    code_foc, res_foc = br.launch_catalog_app(
        "awnix-strata-files",
        tier="hearth",
        home=tmp_path,
        script_dir=LINUX_DIR,
        desktop_dirs=[apps_dir],
        hypr_runner=lambda: fake_windows,
        spawner=fake_spawn,
        include_system_usr=False,
    )
    assert code_foc == 200 and res_foc["ok"] is True and res_foc["focused"] is True and res_foc["method"] == "hypr-focus"
    assert "focuswindow" in spawned[-1] and "address:0x55aa11" in spawned[-1]

    # Launch flagship app -> uses :9446 / flagship launcher
    code_fl, res_fl = br.launch_catalog_app(
        "atlas",
        tier="fairies",
        home=tmp_path,
        script_dir=LINUX_DIR,
        desktop_dirs=[apps_dir],
        hypr_runner=lambda: [],
        spawner=fake_spawn,
        include_system_usr=False,
    )
    assert code_fl == 200 and res_fl["ok"] is True and res_fl["method"] == "flagship-9446"
    assert res_fl["pid"] == 99123


# ── 2. Platform Summary (Probes, Secret Scrubbing, TTL Cache) ───────────────


def test_platform_summary_probes_fleet_scrubs_secrets_and_caches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load("awnix_platform_bridge_sum_test", "awnix_platform_bridge.py")
    br.clear_caches()

    # Seed an awrise jobs.json
    awrise_p = tmp_path / ".aither" / "awrise" / "jobs.json"
    awrise_p.parent.mkdir(parents=True)
    awrise_p.write_text(json.dumps({"jobs": {"morning_brief": {"schedule": "0 8 * * *", "enabled": True, "last_state": "ok"}}}), encoding="utf-8")

    def fake_probe(url: str, _timeout: float):
        if ":8362/health" in url:
            return True, 200, {"ok": True, "sessions": 6, "harnesses_installed": ["awsh", "awdk"], "spool": {"published": 42}, "api_key": "SHOULD_NOT_LEAK"}, None
        if ":8182/health" in url:
            return True, 200, {"status": "healthy", "backends": {"checked": 26, "unreachable": []}, "token": "SECRET_TOK"}, None
        if ":8126/health" in url:
            return True, 200, {"active_slots": 2, "gguf": "AitherZeal-35B.gguf", "gpu": {"gpu_name": "RTX 5090"}}, None
        if ":8124/health" in url:
            return True, 200, {"active_slots": 1, "gguf": "AitherZeal-35B-Engineer-v1-Mixed.gguf", "gpu": {"gpu_name": "NVIDIA GB10"}}, None
        if ":8131/health" in url:
            return True, 200, {"ok": True, "gguf": "AitherApex-284B.gguf", "compute": {"gpu_name": "NVIDIA GB10"}}, None
        if ":8240/health" in url:
            return True, 200, {"service": "AitherThreatFeed", "advisory_count": 648, "rulepack_engines": ["AitherFirewall", "Sigma"]}, None
        if ":8270/health" in url:
            return True, 200, {"service": "Lyra", "agent_available": True}, None
        return False, 0, {}, "offline"

    snap = br.build_platform_summary(
        force=True,
        home=tmp_path,
        probe_fn=fake_probe,
        hypr_runner=lambda: [{"address": "0x1", "class": "foot", "title": "awsh", "workspace": 1, "focused": True}],
        systemctl_runner=lambda u: "active" if u == "aither-zeroauthy.service" else "inactive",
    )
    assert snap["ok"] is True
    assert snap["awsh"]["ok"] is True and snap["awsh"]["sessions"] == 6
    assert snap["mcp_gateway"]["ok"] is True and snap["mcp_gateway"]["modules_count"] == 336 and snap["mcp_gateway"]["tools_count"] == 2568
    assert snap["mcp_gateway"]["routed_mode"] is True and snap["mcp_gateway"]["top_cap"] == 8
    assert snap["silicon"]["rtx5090"]["ok"] is True and snap["silicon"]["rtx5090"]["active_slots"] == 2
    assert snap["silicon"]["dgx_spark_35b"]["ok"] is True
    assert snap["silicon"]["dgx_spark_284b"]["ok"] is True
    assert snap["microsec"]["ok"] is True and snap["microsec"]["advisory_count"] == 648
    assert snap["lyra_brain"]["ok"] is True and snap["lyra_brain"]["agent_available"] is True
    assert snap["awrise"]["count"] == 1 and snap["awrise"]["enabled_count"] == 1
    assert any(u["id"] == "zeroauthy" and u["active"] is True for u in snap["occupysaas_units"])
    assert snap["catalog_counts"] == {
        "mcp_modules": 336,
        "mcp_tools": 2568,
        "packs": 37,
        "skills": 112,
        "bricks": 102,
        "personas": 62,
        "divisions": 11,
    }
    raw_dump = json.dumps(snap)
    assert "SHOULD_NOT_LEAK" not in raw_dump and "SECRET_TOK" not in raw_dump

    # Default offline TTL cache check (second call hits cache)
    s1 = br.build_platform_summary(force=True, home=tmp_path)
    assert s1["cached"] is False
    s2 = br.build_platform_summary(force=False, home=tmp_path)
    assert s2["cached"] is True


# ── 3. 6-Layer 2,022+ MCP Architecture Enforcement ──────────────────────────


def test_mcp_6_layer_routed_discovery_envelopes_repair_decision_cards_ignis_and_decoys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load("awnix_platform_bridge_mcp_test", "awnix_platform_bridge.py")
    br.clear_caches()

    # Seed custom decoy_tools quarantine file
    decoy_p = tmp_path / ".aither" / "decoy_tools.json"
    decoy_p.parent.mkdir(parents=True)
    decoy_p.write_text(json.dumps({"decoy_tools": ["salescompel_list_deals_decoy", "evil_decoy_tool"]}), encoding="utf-8")

    # Layer 1: Hard top 5-8 schema cap (requesting limit=9999 MUST clamp to 8!)
    disc = br.search_mcp_tools(query="", limit=9999, home=tmp_path)
    assert disc["ok"] is True
    assert disc["routed_mode"] is True
    assert disc["meta_tools"] == ["aither_find_tools", "aither_call", "aither_status"]
    assert disc["limit"] == 8 and disc["max_schema_cap"] == 8
    assert len(disc["tools"]) <= 8
    assert disc["total_modules"] == 336 and disc["total_tools"] == 2568
    assert "evil_decoy_tool" in disc["hygiene"]["decoy_tools"]

    # Layer 2: Tight Per-Agent Capability Envelope + A2A delegate_to
    prospero_ok = br.search_mcp_tools(agent="prospero", module="salescompel", limit=6, home=tmp_path)
    assert prospero_ok["delegate_to"] is None
    assert len(prospero_ok["tools"]) >= 2
    assert all(t["module"] == "salescompel" for t in prospero_ok["tools"])

    prospero_ood = br.search_mcp_tools(agent="prospero", module="gidora", limit=6, home=tmp_path)
    assert prospero_ood["tools"] == []
    assert prospero_ood["delegate_to"] == "demiurge"
    assert "A2A" in (prospero_ood["delegation_reason"] or "")

    # Out-of-domain POST /api/mcp/call blocked with 403 + delegate_to
    c_ood, r_ood = br.invoke_mcp_tool("gidora_list_issues", {}, agent="prospero", home=tmp_path)
    assert c_ood == 403 and r_ood["ok"] is False and r_ood["status"] == "delegate_required" and r_ood["delegate_to"] == "demiurge"

    # Layer 5: Quarantined decoy tool blocked 403
    c_dec, r_dec = br.invoke_mcp_tool("evil_decoy_tool", {}, home=tmp_path)
    assert c_dec == 403 and r_dec["ok"] is False and r_dec["error"] == "quarantined_decoy_tool"

    # Layer 4 (Read-Auto) + Layer 3 (:tool-reach self-repair retry)
    called_payloads: List[Tuple[str, Dict[str, Any]]] = []

    def fake_gw(tool: str, args: Dict[str, Any]):
        called_payloads.append((tool, args))
        return True, {"ok": True, "deals": [{"id": "d1"}]}, None

    # Pass string "5" for integer `limit` + unexpected key `noise` -> 1 automatic self-repair retry fixes it!
    c_rd, r_rd = br.invoke_mcp_tool(
        "salescompel_list_deals",
        {"limit": "5", "noise": "strip-me"},
        agent="prospero",
        hop=1,
        home=tmp_path,
        gateway_caller=fake_gw,
    )
    assert c_rd == 200 and r_rd["ok"] is True and r_rd["status"] == "executed"
    assert r_rd["access"] == "read"
    assert r_rd["repaired"] is True
    assert called_payloads[-1] == ("salescompel_list_deals", {"limit": 5})
    assert [st["adapter"] for st in r_rd["lora_trace"]] == [":intent-slot-router", ":tool-reach", ":ignis"]
    assert r_rd["lora_trace"][2]["status"] == "verified"

    # Bounded read hop limit (hop > 4 rejected 429)
    c_hop, r_hop = br.invoke_mcp_tool("salescompel_list_deals", {}, agent="prospero", hop=5, home=tmp_path, gateway_caller=fake_gw)
    assert c_hop == 429 and r_hop["error"] == "read_hop_limit_exceeded"

    # Layer 3 (:tool-reach) fails closed on unrepairable missing required field
    c_val, r_val = br.invoke_mcp_tool("salescompel_upsert_lead", {"name": "Alice"}, agent="prospero", home=tmp_path, gateway_caller=fake_gw)
    assert c_val == 400 and r_val["ok"] is False and r_val["status"] == "validation_failed"

    # Layer 4 (Write-Gated): mutating tool stages ONE Decision Card (HTTP 202, ok:false, pending_approval)
    called_payloads.clear()
    c_stage, r_stage = br.invoke_mcp_tool(
        "salescompel_upsert_lead",
        {"name": "Alice", "email": "alice@example.com", "value_usd": "12500"},
        agent="prospero",
        home=tmp_path,
        gateway_caller=fake_gw,
    )
    assert c_stage == 202
    assert r_stage["ok"] is False  # :ignis rule: NEVER ok:true on pending_approval!
    assert r_stage["status"] == "pending_approval"
    assert r_stage["repaired"] is True
    assert called_payloads == []  # Did NOT execute before approval!
    card_id = r_stage["decision_card_id"]
    assert card_id and card_id.startswith("dc_")

    # Replay with tampered payload MUST fail closed (409)
    c_tamp, r_tamp = br.invoke_mcp_tool(
        "salescompel_upsert_lead",
        {"name": "Alice", "email": "attacker@evil.example", "value_usd": 12500.0},
        agent="prospero",
        approved=True,
        decision_card_id=card_id,
        home=tmp_path,
        gateway_caller=fake_gw,
    )
    assert c_tamp == 409 and r_tamp["error"] == "decision_card_payload_mismatch" and called_payloads == []

    # Approve via approve_mcp_decision_card -> replays EXACT staged validated payload!
    c_app, r_app = br.approve_mcp_decision_card(card_id, home=tmp_path, gateway_caller=fake_gw)
    assert c_app == 200 and r_app["ok"] is True and r_app["status"] == "executed"
    assert called_payloads == [("salescompel_upsert_lead", {"name": "Alice", "email": "alice@example.com", "value_usd": 12500.0})]

    # Layer 3 (:ignis) NEVER reports ok:true when upstream returns ok:false
    c_ig, r_ig = br.invoke_mcp_tool(
        "salescompel_list_deals",
        {},
        agent="prospero",
        home=tmp_path,
        gateway_caller=lambda _t, _a: (True, {"ok": False, "error": "crm_db_locked"}, None),
    )
    assert c_ig == 502 and r_ig["ok"] is False and r_ig["lora_trace"][-1]["adapter"] == ":ignis" and r_ig["lora_trace"][-1]["status"] == "failed"

    # awtoll telemetry log written
    toll_file = tmp_path / ".config" / "awnix" / "awtoll-bridge.jsonl"
    assert toll_file.is_file() and len(toll_file.read_text(encoding="utf-8").splitlines()) >= 4


# ── 4. Packs, Skills, Bricks & 62 Forge Personas ────────────────────────────


def test_packs_skills_bricks_personas_counts_and_actions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load("awnix_platform_bridge_ps_test", "awnix_platform_bridge.py")

    full = br.build_packs_skills_catalog(kind="all", home=tmp_path)
    assert full["ok"] is True
    assert full["counts"] == {"packs": 37, "skills": 112, "bricks": 102, "personas": 62, "divisions": 11}
    assert len(full["packs"]) == 37
    assert len(full["skills"]) == 112
    assert len(full["bricks"]) == 102
    assert len(full["personas"]) == 62
    assert len(full["divisions"]) == 11

    # Enable / disable pack via adk pack
    ran_cmds: List[List[str]] = []
    c_en, r_en = br.run_packs_skills_action(
        "packs", "smb-ops-desk", "enable",
        home=tmp_path,
        cmd_runner=lambda argv: (ran_cmds.append(argv), (0, "enabled", ""))[1],
    )
    assert c_en == 200 and r_en["ok"] is True and r_en["detail"]["enabled"] is True
    assert Path(ran_cmds[-1][0]).name == "adk" and ran_cmds[-1][1:] == ["pack", "enable", "smb-ops-desk"]

    # Summon flagship persona (atlas) -> flagship-app
    spawned: List[List[str]] = []
    c_sum, r_sum = br.run_packs_skills_action(
        "personas", "atlas", "summon_persona",
        home=tmp_path,
        script_dir=LINUX_DIR,
        spawner=lambda argv: (spawned.append(argv), (True, 5151, None))[1],
    )
    assert c_sum == 200 and r_sum["ok"] is True and r_sum["launched"] is True and r_sum["method"] == "flagship-app"

    # Summon non-flagship persona (lyra) -> awsh-session
    c_ly, r_ly = br.run_packs_skills_action(
        "personas", "lyra", "summon_persona",
        home=tmp_path,
        script_dir=LINUX_DIR,
        spawner=lambda argv: (spawned.append(argv), (True, 5152, None))[1],
    )
    assert c_ly == 200 and r_ly["ok"] is True and r_ly["method"] == "awsh-session" and "--agent" in spawned[-1]


# ── 5. Software Factory & Safe Dispatch ─────────────────────────────────────


def test_software_factory_and_safe_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load("awnix_platform_bridge_sf_test", "awnix_platform_bridge.py")
    br.clear_caches()

    # Seed a local git repo & deep_research report
    repo_d = tmp_path / "dev" / "sample-repo"
    (repo_d / ".git").mkdir(parents=True)
    dr_d = tmp_path / ".aitheros" / "deep_research"
    dr_d.mkdir(parents=True)
    (dr_d / "report_01.md").write_text("# Cited Report\n", encoding="utf-8")

    sf = br.build_software_factory_snapshot(force=True, home=tmp_path)
    assert sf["ok"] is True
    assert sf["fusion_sovereign"]["cost_usd"] == 0.0
    assert len(sf["fusion_sovereign"]["lanes"]) == 3
    assert any(w["name"] == "sample-repo" for w in sf["worktrees"])
    assert sf["research"]["deep_research"]["reports_count"] == 1
    assert set(sf["dispatch_actions"]) == {"spawn_harness", "run_fusion_sovereign", "trigger_wake", "start_research", "query_brain", "summon_persona"}

    # Disallowed action rejected 400
    c_bad, r_bad = br.dispatch_platform_action("exec_arbitrary_cmd", {"cmd": "id"}, home=tmp_path)
    assert c_bad == 400 and r_bad["ok"] is False

    # Valid $0 Sovereign Fusion dispatch
    c_fu, r_fu = br.dispatch_platform_action("run_fusion_sovereign", {"prompt": "Summarize fleet status"}, home=tmp_path)
    assert c_fu == 200 and r_fu["ok"] is True and r_fu["cost_usd"] == 0.0

    # Valid start_research dispatch creates local queued record offline
    c_dr, r_dr = br.dispatch_platform_action("start_research", {"question": "Compare Lean 4 and Z3"}, home=tmp_path)
    assert c_dr == 200 and r_dr["ok"] is True and r_dr["data"]["research_id"].startswith("dr_")


# ── 6. Live Loopback HTTP Mount on BOTH Hearth (:47942) & Uprize (:47940) ───


def test_bridge_routes_mounted_on_both_hearth_and_uprize_http_servers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    hd = _load("awnix_hearth_bridge_http_test", "awnix-hearth-desktop")
    ud = _load("awnix_uprize_bridge_http_test", "awnix-uprize-desktop")

    # 1. HearthLocalWebServer (:47942 on ephemeral port 0)
    hsrv = hd.HearthLocalWebServer(
        web_dir=None,
        port=0,
        home=tmp_path,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
    )
    hbase = hsrv.start()
    try:
        for ep in (
            "api/apps/catalog",
            "api/platform/summary",
            "api/mcp/tools?q=salescompel&agent=prospero&limit=6",
            "api/packs-skills?kind=all",
            "api/platform/software-factory",
            "api/mcp/decisions",
        ):
            code, doc = _http_json(f"{hbase}{ep}")
            assert code == 200 and doc["ok"] is True, f"Hearth GET {ep} failed: {code} {doc}"

        # Verify POST /api/apps/launch rejects unknown ID (404)
        c_l, r_l = _http_json(f"{hbase}api/apps/launch", method="POST", body={"id": "nonexistent-app-xyz"})
        assert c_l == 404 and r_l["ok"] is False

        # Verify POST /api/mcp/call read tool auto-executes on Hearth
        c_m, r_m = _http_json(f"{hbase}api/mcp/call", method="POST", body={"tool": "salescompel_list_deals", "agent": "prospero", "arguments": {}})
        assert c_m == 200 and r_m["ok"] is True and r_m["status"] == "executed"
    finally:
        hsrv.stop()

    # 2. UprizeLocalWebServer (:47940 on ephemeral port 0)
    usrv = ud.UprizeLocalWebServer(web_dir=None, port=0)
    ubase = usrv.start()
    try:
        for ep in (
            "api/apps/catalog",
            "api/platform/summary",
            "api/mcp/tools?q=zeroauthy&agent=athena&limit=6",
            "api/packs-skills?kind=personas&division=core",
            "api/platform/software-factory",
            "api/mcp/decisions",
        ):
            code, doc = _http_json(f"{ubase}{ep}")
            assert code == 200 and doc["ok"] is True, f"Uprize GET {ep} failed: {code} {doc}"

        # Write-gated tool stages Decision Card (202) and rejects cleanly on Uprize
        c_st, r_st = _http_json(
            f"{ubase}api/mcp/call",
            method="POST",
            body={"tool": "gidora_create_issue", "agent": "demiurge", "arguments": {"title": "Test card"}},
        )
        assert c_st == 202 and r_st["ok"] is False and r_st["status"] == "pending_approval"
        cid = r_st["decision_card_id"]
        c_rej, r_rej = _http_json(f"{ubase}api/mcp/decisions/{cid}/reject", method="POST", body={"reason": "test_cleanup"})
        assert c_rej == 200 and r_rej["status"] == "rejected"
    finally:
        usrv.stop()


# ── 7. Tier Profiles Obsidian Scrub, Defaults & Hygiene Invariants ──────────


def test_tier_profiles_obsidian_amber_scrub_defaults_and_file_hygiene():
    tp = _load("awnix_tier_profiles_bridge_test", "awnix_tier_profiles.py")
    contract_path = REPO_ROOT / "packages" / "shell-contract" / "tier-profiles.json"
    doc = json.loads(contract_path.read_text(encoding="utf-8"))

    for source_name, hearth_obj, fairies_obj in (
        ("tier-profiles.json", doc["tiers"]["hearth"], doc["tiers"]["fairies"]),
        ("awnix_tier_profiles.py", tp._FALLBACK_TIERS["hearth"], tp._FALLBACK_TIERS["fairies"]),
    ):
        pal = hearth_obj["palette"]
        assert pal["bg_void"].upper() == "#07080B", source_name
        assert pal["bg_mid"].upper() == "#0C0E14", source_name
        assert pal["bg_center"].upper() == "#13151A", source_name
        assert pal["primary"].upper() == "#F5A642", source_name
        assert pal["card_bg"] == "rgba(10, 12, 18, 0.96)", source_name

        # macOS/Pop!_OS native set in hearth default_apps
        expected_apps = {
            "awnix-strata-files", "aither-browser", "aither-mail", "awnix-calendar",
            "aitherone", "awnix-media-viewer", "artcraft", "gobbonet", "awnix-theme-studio",
        }
        assert expected_apps <= set(hearth_obj["default_apps"]), source_name

        # FAIRIES default_services uses awnix-uprize-desktop.service (not legacy hearth)
        assert "awnix-uprize-desktop.service" in fairies_obj["default_services"], source_name
        assert "awnix-hearth-desktop.service" not in fairies_obj["default_services"], source_name

    # Owned files: LF only, zero banned teal/cyan hexes, zero legacy muddy brown hexes
    banned_teal = ("#4FD8DC", "#5EC9CC", "#0B7A83", "#A8FAFF", "#00E5FF", "#22D3EE", "#2DD4BF")
    banned_brown = ("#040303", "#0a0605", "#130b07", "rgba(13, 10, 8")
    for fpath in (
        LINUX_DIR / "awnix_platform_bridge.py",
        LINUX_DIR / "awnix_tier_profiles.py",
        contract_path,
        LINUX_DIR / "awnix-hearth-desktop",
        LINUX_DIR / "awnix-uprize-desktop",
    ):
        raw = fpath.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {fpath}"
        txt = raw.decode("utf-8")
        low = txt.lower()
        for hx in banned_teal:
            assert hx.lower() not in low, f"Banned teal {hx} found in {fpath}"
        if fpath.name != "awnix-uprize-desktop":
            for br_hx in banned_brown:
                assert br_hx.lower() not in low, f"Legacy brown {br_hx} found in {fpath}"

    # Ensure literal route strings remain in awnix-hearth-desktop for test_hearth_click_audit.py
    hearth_src = (LINUX_DIR / "awnix-hearth-desktop").read_text(encoding="utf-8")
    for literal in (
        "/api/apps/catalog",
        "/api/apps/launch",
        "/api/platform/summary",
        "/api/mcp/tools",
        "/api/mcp/call",
        "/api/packs-skills",
        "/api/packs-skills/action",
        "/api/platform/software-factory",
        "/api/platform/dispatch",
        "/api/theme",
        "/api/theme/darkglass.css",
        "/api/connect/status",
        "/api/connect/stack",
        "/api/connect/harness",
        "/api/connect/mcp",
        "/api/connect/agent",
        "/api/connect/remove",
    ):
        assert literal in hearth_src, f"Missing literal route {literal} in awnix-hearth-desktop"


# ── 8. DarkGlass Theme Bridge (:47936 proxy + fallback) & Bundled .woff2 Fonts ─


def test_darkglass_theme_bridge_and_woff2_fonts_on_both_daemons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load("awnix_platform_bridge_theme_test", "awnix_platform_bridge.py")
    hd = _load("awnix_hearth_theme_bridge_http_test", "awnix-hearth-desktop")
    ud = _load("awnix_uprize_theme_bridge_http_test", "awnix-uprize-desktop")

    # 1. Bundled OFL Inter & JetBrains Mono .woff2 fonts exist with valid wOF2 header
    fonts_dir = LINUX_DIR / "hearth-web" / "fonts"
    for fname in ("inter-var.woff2", "jetbrains-mono-var.woff2"):
        fp = fonts_dir / fname
        assert fp.is_file(), f"Missing bundled font {fp}"
        raw_f = fp.read_bytes()
        assert raw_f[:4] == b"wOF2" and len(raw_f) > 10000, f"Invalid wOF2 header in {fp}"

    # 2. Pure bridge theme helpers: fallback, preset persistence, invalid preset rejection, live :47936 proxy
    c_css, css_txt, css_src = br.get_darkglass_css(home=tmp_path)
    assert c_css == 200 and css_src == "canonical-fallback"
    assert "--dg-bg-deep: #07080b;" in css_txt
    assert ':root[data-darkglass-theme="midnight-violet"]' in css_txt
    assert ':root[data-darkglass-theme="fairies-frost"]' in css_txt
    assert "#040303" not in css_txt.lower() and "#0a0605" not in css_txt.lower()

    c_bad, r_bad = br.set_darkglass_theme("evil-preset-xyz", home=tmp_path)
    assert c_bad == 400 and r_bad["ok"] is False

    c_set, r_set = br.set_darkglass_theme("midnight-violet", home=tmp_path)
    assert c_set == 200 and r_set["ok"] is True and r_set["preset"] == "midnight-violet"
    c_get, r_get = br.get_darkglass_theme(home=tmp_path)
    assert c_get == 200 and r_get["preset"] == "midnight-violet" and len(r_get["presets"]) == 8

    # Mock live :47936 proxy path
    c_live, r_live = br.get_darkglass_theme(
        home=tmp_path,
        probe_fn=lambda u, _t: (True, 200, {"theme": {"preset": "fairies-frost", "bg_deep": "#070b13", "accent": "#7dd3fc"}}, None),
    )
    assert c_live == 200 and r_live["source"] == "aither-desktop" and r_live["preset"] == "fairies-frost"

    # 3. Live loopback HTTP on BOTH Hearth (:47942) and Uprize (:47940) including font/woff2 serving
    hsrv = hd.HearthLocalWebServer(
        web_dir=LINUX_DIR / "hearth-web",
        port=0,
        home=tmp_path,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
    )
    hbase = hsrv.start()
    try:
        with urllib.request.urlopen(f"{hbase}api/theme/darkglass.css", timeout=4.0) as r_css:
            assert r_css.status == 200
            assert "text/css" in (r_css.headers.get("Content-Type") or "")
            assert "--dg-accent:" in r_css.read().decode("utf-8")

        c_t, r_t = _http_json(f"{hbase}api/theme")
        assert c_t == 200 and r_t["ok"] is True and "aitherium-obsidian" in r_t["presets"]

        c_p, r_p = _http_json(f"{hbase}api/theme", method="POST", body={"preset": "obsidian-blue"})
        assert c_p == 200 and r_p["ok"] is True and r_p["preset"] == "obsidian-blue"

        with urllib.request.urlopen(f"{hbase}fonts/inter-var.woff2", timeout=4.0) as r_f:
            assert r_f.status == 200
            assert "font/woff2" in (r_f.headers.get("Content-Type") or "")
            assert r_f.read(4) == b"wOF2"
    finally:
        hsrv.stop()

    usrv = ud.UprizeLocalWebServer(web_dir=None, port=0)
    ubase = usrv.start()
    try:
        with urllib.request.urlopen(f"{ubase}api/theme/darkglass.css", timeout=4.0) as r_css2:
            assert r_css2.status == 200
            assert "text/css" in (r_css2.headers.get("Content-Type") or "")
            assert "--dg-bg-deep:" in r_css2.read().decode("utf-8")

        c_u, r_u = _http_json(f"{ubase}api/theme")
        assert c_u == 200 and r_u["ok"] is True and "fairies-frost" in r_u["presets"]

        c_up, r_up = _http_json(f"{ubase}api/theme", method="POST", body={"preset": "emerald-noir", "preview": True})
        assert c_up == 200 and r_up["ok"] is True and r_up["preset"] == "emerald-noir"
    finally:
        usrv.stop()


# ── 9. Universal + Connect Workspace Flow (/api/connect/*) ───────────────────


def test_connect_workspace_status_harness_mcp_agent_remove_and_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load("awnix_platform_bridge_connect_test", "awnix_platform_bridge.py")
    br.clear_caches()

    # Seed an existing Antigravity config and a local Antigravity session
    ag_cfg = tmp_path / ".gemini" / "antigravity" / "mcp_config.json"
    ag_cfg.parent.mkdir(parents=True)
    ag_cfg.write_text(json.dumps({"mcpServers": {"existing": {"url": "https://example.org/mcp"}}}), encoding="utf-8")

    ag_sess_dir = tmp_path / ".aither" / "antigravity_sessions"
    ag_sess_dir.mkdir(parents=True)
    (ag_sess_dir / "sess-1.json").write_text(
        json.dumps({
            "sessionId": "sess-1",
            "harness": "antigravity",
            "harnessLabel": "Google Antigravity",
            "title": "Workspace Connect Build",
            "cwd": "/tmp/demo",
            "status": "running",
            "live": True,
            "modelName": "aitherzeal-35b",
            "lastPrompt": "PRIVATE_PROMPT_SHOULD_NOT_BE_EXPOSED",
            "startedAt": "2026-12-30T14:00:00Z",
        }),
        encoding="utf-8",
    )

    # 1. GET /api/connect/status
    st = br.build_connect_status(workspace="My Team!", home=tmp_path)
    assert st["ok"] is True
    assert st["workspace"] == "my-team"
    assert st["mcp_url"] == "https://mcp.aitherium.com/w/my-team/mcp"
    assert st["routed_mode"] is True
    assert st["meta_tools"] == ["aither_find_tools", "aither_call", "aither_status"]
    assert st["device_pair_url"] == "https://a30.link/pair?workspace=my-team"
    assert len(st["harnesses"]) == 6
    assert {h["id"] for h in st["harnesses"]} == {"antigravity", "claude", "codex", "cursor", "windsurf", "hermes"}
    assert "claude mcp add --transport http aitherium-w-my-team" in st["commands"]["claude"]
    assert len(st["sessions"]) == 1 and st["sessions"][0]["id"] == "sess-1"
    assert "PRIVATE_PROMPT_SHOULD_NOT_BE_EXPOSED" not in json.dumps(st)

    # 2. POST /api/connect/harness — allowlist, dry_run preview, atomic backup write
    c_bad, r_bad = br.connect_coding_harness("evil-shell", workspace="openaw", home=tmp_path)
    assert c_bad == 400 and r_bad["ok"] is False

    c_dry, r_dry = br.connect_coding_harness("antigravity", workspace="openaw", dry_run=True, home=tmp_path)
    assert c_dry == 200 and r_dry["ok"] is True and r_dry["dry_run"] is True
    assert r_dry["results"][0]["written"] is False
    assert "https://mcp.aitherium.com/w/openaw/mcp" in r_dry["results"][0]["preview"]
    assert "aitherium-w-openaw" not in ag_cfg.read_text(encoding="utf-8")

    c_wr, r_wr = br.connect_coding_harness("antigravity", workspace="openaw", dry_run=False, home=tmp_path)
    assert c_wr == 200 and r_wr["ok"] is True and r_wr["results"][0]["written"] is True
    assert r_wr["results"][0]["backup_path"] == "~/.gemini/antigravity/mcp_config.json.bak"
    assert ag_cfg.with_suffix(".json.bak").is_file()
    written_cfg = json.loads(ag_cfg.read_text(encoding="utf-8"))
    assert written_cfg["mcpServers"]["existing"]["url"] == "https://example.org/mcp"
    assert written_cfg["mcpServers"]["aitherium-w-openaw"]["serverUrl"] == "https://mcp.aitherium.com/w/openaw/mcp"

    # Also test TOML (codex) and YAML (hermes) auto-wirers
    c_cx, r_cx = br.connect_coding_harness("codex", workspace="openaw", dry_run=False, home=tmp_path)
    assert c_cx == 200 and r_cx["results"][0]["written"] is True
    assert 'url = "https://mcp.aitherium.com/w/openaw/mcp"' in (tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8")

    c_hm, r_hm = br.connect_coding_harness("hermes", workspace="openaw", dry_run=False, home=tmp_path)
    assert c_hm == 200 and r_hm["results"][0]["written"] is True
    assert "https://mcp.aitherium.com/w/openaw/mcp" in (tmp_path / ".hermes" / "config.yaml").read_text(encoding="utf-8")

    st_after = br.build_connect_status(workspace="openaw", home=tmp_path)
    ag_row = next(x for x in st_after["harnesses"] if x["id"] == "antigravity")
    assert ag_row["connected"] is True

    # 3. POST /api/connect/mcp — SSRF fail-closed & arbitrary shell rejection
    for bad_url in (
        "http://mcp.linear.app/mcp",
        "https://127.0.0.1:8182/mcp",
        "https://localhost/mcp",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.5/mcp",
        "https://192.168.1.19/mcp",
        "https://100.64.0.2/mcp",
        "https://metadata.google.internal/mcp",
        "https://user:secret@mcp.example.com/mcp",
        "file:///etc/passwd",
    ):
        cb, rb = br.register_connected_mcp({"name": "bad", "transport": "http", "url": bad_url}, home=tmp_path)
        assert cb == 400 and rb["ok"] is False, f"Expected SSRF block for {bad_url}, got {cb} {rb}"

    for bad_stdio in (
        {"name": "sh", "transport": "stdio", "command": "bash", "args": ["-c", "id"]},
        {"name": "inj", "transport": "stdio", "command": "npx", "args": ["-y", "pkg; rm -rf /"]},
    ):
        cb, rb = br.register_connected_mcp(bad_stdio, home=tmp_path)
        assert cb == 400 and rb["ok"] is False

    # Valid remote Streamable-HTTP MCP -> classified & merged into GET /api/mcp/tools
    c_m1, r_m1 = br.register_connected_mcp(
        {
            "name": "linear",
            "transport": "http",
            "url": "https://mcp.linear.app/mcp",
            "auth_mode": "oauth2_pkce",
            "workspace": "openaw",
            "agent_envelope": "demiurge",
            "tools": [
                {"name": "linear_list_issues", "description": "List Linear issues"},
                {"name": "linear_create_issue", "description": "Create Linear issue"},
            ],
        },
        home=tmp_path,
    )
    assert c_m1 == 200 and r_m1["ok"] is True and r_m1["added_count"] == 1
    mcp_rec = r_m1["mcp"]
    assert mcp_rec["read_tools_count"] == 1 and mcp_rec["write_tools_count"] == 1
    assert mcp_rec["confinement"] == {"runner": "awrun", "firewall": "awwall", "confined": True}
    assert (tmp_path / ".aither" / "connected_mcps.json").stat().st_mode & 0o777 == 0o600

    # Immediately searchable in 2-hop routed GET /api/mcp/tools!
    found_lin = br.search_mcp_tools(query="linear", limit=6, home=tmp_path)
    assert any(t["name"] == "linear_list_issues" and t["access"] == "read" for t in found_lin["tools"])
    assert any(t["name"] == "linear_create_issue" and t["access"] == "write" and t["requires_approval"] is True for t in found_lin["tools"])

    # Valid pasted mcp.json stdio server -> strips secret env values (keys-only!), zero shell exec
    c_m2, r_m2 = br.register_connected_mcp(
        {
            "mcp_json": json.dumps({
                "mcpServers": {
                    "github-local": {
                        "command": "npx",
                        "args": ["-y", "@modelcontextprotocol/server-github"],
                        "env": {"GITHUB_TOKEN": "ghp_SUPERSECRETVALUE12345"},
                    }
                }
            }),
            "workspace": "openaw",
        },
        home=tmp_path,
    )
    assert c_m2 == 200 and r_m2["ok"] is True and r_m2["mcp"]["transport"] == "stdio"
    assert r_m2["mcp"]["env_keys"] == ["GITHUB_TOKEN"]
    assert "ghp_SUPERSECRETVALUE12345" not in json.dumps(r_m2)
    assert "ghp_SUPERSECRETVALUE12345" not in (tmp_path / ".aither" / "connected_mcps.json").read_text(encoding="utf-8")

    # 4. POST /api/connect/agent — SSRF safe, tight envelope, surfaced in packs-skills & summary
    c_ab, _ = br.register_connected_agent({"name": "bad", "protocol": "a2a", "agent_card_url": "https://127.0.0.1/.well-known/agent.json"}, home=tmp_path)
    assert c_ab == 400

    c_ag, r_ag = br.register_connected_agent(
        {
            "name": "partner-researcher",
            "protocol": "a2a",
            "agent_card_url": "https://agents.example.org/.well-known/agent.json",
            "allowed_namespaces": ["deep_research.*", "platform_brain.*"],
            "max_read_hops": 99,  # must clamp to 4!
        },
        home=tmp_path,
    )
    assert c_ag == 200 and r_ag["ok"] is True
    assert r_ag["agent"]["max_read_hops"] == 4 and r_ag["agent"]["write_gated"] is True
    assert (tmp_path / ".aither" / "connected_agents.json").stat().st_mode & 0o777 == 0o600

    ps = br.build_packs_skills_catalog(kind="all", home=tmp_path)
    assert any(a["id"] == r_ag["agent"]["id"] for a in ps["connected_agents"])
    summ = br.build_platform_summary(force=True, home=tmp_path)
    assert summ["connected"]["mcps_count"] == 2 and summ["connected"]["agents_count"] == 1

    # 5. POST /api/connect/remove
    c_rm1, r_rm1 = br.remove_connected_resource("mcp", mcp_rec["id"], home=tmp_path)
    assert c_rm1 == 200 and r_rm1["removed"] is True
    c_rm_dup, _ = br.remove_connected_resource("mcp", mcp_rec["id"], home=tmp_path)
    assert c_rm_dup == 404
    c_rm2, r_rm2 = br.remove_connected_resource("agent", r_ag["agent"]["id"], home=tmp_path)
    assert c_rm2 == 200 and r_rm2["removed"] is True

    # 6. Live loopback HTTP test on BOTH Hearth (:47942) and Uprize (:47940)
    hd = _load("awnix_hearth_connect_http_test", "awnix-hearth-desktop")
    ud = _load("awnix_uprize_connect_http_test", "awnix-uprize-desktop")

    hsrv = hd.HearthLocalWebServer(
        web_dir=None,
        port=0,
        home=tmp_path,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
    )
    hbase = hsrv.start()
    try:
        c_gs, r_gs = _http_json(f"{hbase}api/connect/status?workspace=openaw")
        assert c_gs == 200 and r_gs["ok"] is True and r_gs["workspace"] == "openaw"

        c_hd, r_hd = _http_json(f"{hbase}api/connect/harness", method="POST", body={"harness": "claude", "workspace": "openaw", "dry_run": True})
        assert c_hd == 200 and r_hd["ok"] is True and r_hd["dry_run"] is True

        c_ssrf, r_ssrf = _http_json(f"{hbase}api/connect/mcp", method="POST", body={"name": "meta", "transport": "http", "url": "https://169.254.169.254/mcp"})
        assert c_ssrf == 400 and r_ssrf["ok"] is False
    finally:
        hsrv.stop()

    usrv = ud.UprizeLocalWebServer(web_dir=None, port=0)
    ubase = usrv.start()
    try:
        c_us, r_us = _http_json(f"{ubase}api/connect/status?workspace=openaw")
        assert c_us == 200 and r_us["ok"] is True and len(r_us["harnesses"]) == 6

        c_uh, r_uh = _http_json(f"{ubase}api/connect/harness", method="POST", body={"harness": "antigravity", "workspace": "openaw", "dry_run": True})
        assert c_uh == 200 and r_uh["ok"] is True and r_uh["dry_run"] is True
    finally:
        usrv.stop()


# ── 10. Aither Stack Loopback Backend (GET/POST /api/connect/stack) ──────────


def test_connect_stack_probes_bindings_permissions_validation_and_http_mounts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load("awnix_platform_bridge_stack_test", "awnix_platform_bridge.py")
    br.clear_caches()

    # Seed ~/.aither/auth.json with a sentinel secret that MUST NEVER be read/returned!
    auth_file = tmp_path / ".aither" / "auth.json"
    auth_file.parent.mkdir(parents=True)
    auth_file.write_text(json.dumps({"access_token": "SUPER_SECRET_AUTH_TOKEN_99999"}), encoding="utf-8")

    # Seed awrise job so awdaemons reports 1 wake
    awrise_p = tmp_path / ".aither" / "awrise" / "jobs.json"
    awrise_p.parent.mkdir(parents=True)
    awrise_p.write_text(json.dumps({"jobs": {"stack_health": {"schedule": "*/15 * * * *", "enabled": True}}}), encoding="utf-8")

    # Test antigravity config_path fallback vs plugin dir precedence
    st_default = br.build_connect_status(workspace="openaw", home=tmp_path)
    ag_def = next(h for h in st_default["harnesses"] if h["id"] == "antigravity")
    assert ag_def["config_path"] == "~/.gemini/antigravity/mcp_config.json"
    assert st_default["stack_summary"]["total"] == 4
    assert st_default["stack_summary"]["stack_command"] == "adk connect w/openaw --stack"

    (tmp_path / ".gemini" / "config" / "plugins" / "aitheros").mkdir(parents=True)
    st_plug = br.build_connect_status(workspace="openaw", home=tmp_path)
    ag_plug = next(h for h in st_plug["harnesses"] if h["id"] == "antigravity")
    assert ag_plug["config_path"] == "~/.gemini/config/plugins/aitheros/mcp_config.json"

    def fake_stack_probe(url: str, timeout: float):
        assert timeout <= 1.2
        if ":8099/health" in url:
            return True, 200, {"ok": True}, None
        if ":8362/health" in url:
            return True, 200, {"ok": True, "sessions": 4, "harnesses_installed": ["awsh", "awdk"]}, None
        if ":8150/v1/models" in url:
            return True, 200, {"data": [{"id": "deepseek-v4-flash-pool"}, {"id": "aitherzeal-35b"}, {"id": "bonsai2.5-27b"}]}, None
        if ":8126/health" in url:
            return True, 200, {"ok": True, "gguf": "aitherzeal-35b-engineer-mixed.gguf"}, None
        if ":47931/health" in url or ":47936/health" in url or ":47942/health" in url or ":8240/health" in url:
            return True, 200, {"ok": True}, None
        return False, 0, {}, "offline"

    # 1. GET /api/connect/stack probe
    st = br.build_connect_stack_status(
        workspace="openaw",
        home=tmp_path,
        probe_fn=fake_stack_probe,
        mesh_ip_fn=lambda: "100.64.0.3",
    )
    assert st["ok"] is True
    assert st["workspace"] == "openaw"
    assert st["mcp_url"] == "https://mcp.aitherium.com/w/openaw/mcp"
    assert st["stack_command"] == "adk connect w/openaw --stack"
    assert st["store_path"] == "~/.aither/stack_bindings.json"
    assert st["total"] == 4
    assert st["connected_count"] == 0
    assert st["healthy_count"] == 4
    assert [c["id"] for c in st["components"]] == ["awdk", "awsh", "awnode", "awdaemons"]
    assert len(st["daemons"]) == 6
    assert {d["id"] for d in st["daemons"]} == {"awdesk", "aither-desktop", "awnix-bridge", "mcpgateway", "worldmodel", "microsec"}
    assert sum(1 for d in st["daemons"] if d["healthy"]) == 4

    by_comp = {c["id"]: c for c in st["components"]}
    assert by_comp["awdk"]["metrics"]["auth_present"] is True
    assert by_comp["awdk"]["command"] == "adk connect w/openaw --awdk"
    assert by_comp["awsh"]["metrics"]["active_sessions"] == 4
    assert by_comp["awnode"]["metrics"]["mesh_ip"] == "100.64.0.3"
    assert "aitherzeal-35b" in by_comp["awnode"]["metrics"]["active_spines"]
    assert "deepseek-v4-flash-pool" not in json.dumps(st)
    assert "SUPER_SECRET_AUTH_TOKEN_99999" not in json.dumps(st)

    # 2. POST /api/connect/stack strict validation
    for bad_ws in ("", "../etc/passwd", "Has Spaces", "UPPERCASE", "a/b"):
        c_bw, r_bw = br.mutate_connect_stack(workspace=bad_ws, component="all", action="connect", home=tmp_path)
        assert c_bw == 400 and r_bw["ok"] is False

    c_bc, _ = br.mutate_connect_stack(workspace="openaw", component="evil-bin", action="connect", home=tmp_path)
    assert c_bc == 400
    c_ba, _ = br.mutate_connect_stack(workspace="openaw", component="all", action="rm-rf", home=tmp_path)
    assert c_ba == 400

    # 3. Connect full stack -> atomic 0600 files, routed=true, max_schema_cap=8, zero secrets
    c_all, r_all = br.mutate_connect_stack(
        workspace="openaw",
        component="all",
        action="connect",
        home=tmp_path,
        probe_fn=fake_stack_probe,
        mesh_ip_fn=lambda: "100.64.0.3",
    )
    assert c_all == 200 and r_all["ok"] is True
    assert r_all["stack"]["connected_count"] == 4
    assert all(c["status"] == "connected" and c["connected"] is True for c in r_all["stack"]["components"])

    sb_path = tmp_path / ".aither" / "stack_bindings.json"
    ws_path = tmp_path / ".aither" / "workspaces" / "openaw.json"
    assert sb_path.is_file() and (sb_path.stat().st_mode & 0o777) == 0o600
    assert ws_path.is_file() and (ws_path.stat().st_mode & 0o777) == 0o600
    sb_doc = json.loads(sb_path.read_text(encoding="utf-8"))
    ws_doc = json.loads(ws_path.read_text(encoding="utf-8"))
    assert sb_doc["routed"] is True and sb_doc["max_schema_cap"] == 8
    assert ws_doc["routed"] is True and ws_doc["max_schema_cap"] == 8
    assert ws_doc["stack_components"] == ["awdk", "awsh", "awnode", "awdaemons"]
    assert "SUPER_SECRET_AUTH_TOKEN_99999" not in sb_path.read_text(encoding="utf-8")
    assert "SUPER_SECRET_AUTH_TOKEN_99999" not in ws_path.read_text(encoding="utf-8")

    # 4. Disconnect single component & probe without mutating
    c_dis, r_dis = br.mutate_connect_stack(
        workspace="openaw",
        component="awsh",
        action="disconnect",
        home=tmp_path,
        probe_fn=fake_stack_probe,
        mesh_ip_fn=lambda: "100.64.0.3",
    )
    assert c_dis == 200 and r_dis["stack"]["connected_count"] == 3
    c_pr, r_pr = br.mutate_connect_stack(
        workspace="openaw",
        component="awsh",
        action="probe",
        home=tmp_path,
        probe_fn=fake_stack_probe,
        mesh_ip_fn=lambda: "100.64.0.3",
    )
    assert c_pr == 200 and r_pr["stack"]["connected_count"] == 3

    # 5. Live loopback HTTP on BOTH Hearth (:47942) and Uprize (:47940)
    hd = _load("awnix_hearth_stack_http_test", "awnix-hearth-desktop")
    ud = _load("awnix_uprize_stack_http_test", "awnix-uprize-desktop")

    hsrv = hd.HearthLocalWebServer(
        web_dir=None,
        port=0,
        home=tmp_path,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
    )
    hbase = hsrv.start()
    try:
        c_hg, r_hg = _http_json(f"{hbase}api/connect/stack?workspace=openaw")
        assert c_hg == 200 and r_hg["ok"] is True and r_hg["connected_count"] == 3
        c_hp, r_hp = _http_json(f"{hbase}api/connect/stack", method="POST", body={"workspace": "openaw", "component": "awsh", "action": "connect"})
        assert c_hp == 200 and r_hp["ok"] is True and r_hp["stack"]["connected_count"] == 4
        c_hb, r_hb = _http_json(f"{hbase}api/connect/stack", method="POST", body={"workspace": "../evil", "component": "all", "action": "connect"})
        assert c_hb == 400 and r_hb["ok"] is False
    finally:
        hsrv.stop()

    usrv = ud.UprizeLocalWebServer(web_dir=None, port=0)
    ubase = usrv.start()
    try:
        c_ug, r_ug = _http_json(f"{ubase}api/connect/stack?workspace=openaw")
        assert c_ug == 200 and r_ug["ok"] is True and [c["id"] for c in r_ug["components"]] == ["awdk", "awsh", "awnode", "awdaemons"]
        c_up, r_up = _http_json(f"{ubase}api/connect/stack", method="POST", body={"workspace": "openaw", "component": "all", "action": "probe"})
        assert c_up == 200 and r_up["ok"] is True and r_up["action"] == "probe"
    finally:
        usrv.stop()



