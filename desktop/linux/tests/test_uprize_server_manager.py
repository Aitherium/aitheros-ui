"""Comprehensive tests for UprizeOS Business & Organization Server Manager, 4-tier alignment,
/api/server/* loopback HTTP bridge, and 1-Code Workstation Domain Join in awnix-oobe."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import stat
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent
MGR_PATH = LINUX_DIR / "awnix_server_manager.py"
UPRIZE_PATH = LINUX_DIR / "awnix-uprize-desktop"
OOBE_PATH = LINUX_DIR / "awnix-oobe"
CHECKIN_PATH = LINUX_DIR / "awnix-fleet-checkin"
TIERS_JSON = REPO_ROOT / "packages" / "shell-contract" / "tier-profiles.json"
TIERS_PY = LINUX_DIR / "awnix_tier_profiles.py"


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


# ── 1. 4-OS Tier Alignment (Decision 1) ──────────────────────────────────────

def test_four_os_tier_alignment_uprizeos_server_and_fairies_cluster(tmp_path: Path):
    doc = json.loads(TIERS_JSON.read_text(encoding="utf-8"))
    assert doc["order"] == ["hearth", "aitheros", "uprizeos", "fairies"]

    up = doc["tiers"]["uprizeos"]
    assert up["stage"] == 3
    assert "Business" in up["level"] and "Server OS" in up["level"]
    assert "Server Core" in up["tagline"] or "Server Core" in up["description"] or "Server Manager" in up["description"]
    assert "ZeroAuthy" in up["description"]
    assert "Caddy" in up["description"]
    assert {"server_manager", "zeroauthy_dc", "occupysaas_6app_suite", "caddy_split_horizon_ingress", "workstation_domain_join", "awsettings_gpo"} <= set(up["capabilities"])
    assert "server-core" in up["form_factors"] and "desktop-experience" in up["form_factors"]

    fa = doc["tiers"]["fairies"]
    assert fa["stage"] == 4
    assert "Supercomputer" in fa["level"] and "Cluster OS" in fa["level"]
    assert "awboot" in fa["domain"] and "awzeal-3fs" in fa["domain"] and "MoLoRA" in fa["domain"] and "Swarm100K" in fa["domain"]
    assert {"ai_supercomputer", "multi_node_gpu_cluster", "awboot_pxe", "awzeal_3fs", "molora", "swarm100k"} <= set(fa["capabilities"])
    assert "control_plane" in fa["planes"] and "compute_plane" in fa["planes"]

    tp = _load_mod("awnix_tier_profiles_align_test", TIERS_PY)
    assert tp._FALLBACK_TIERS["uprizeos"]["level"] == up["level"]
    assert tp._FALLBACK_TIERS["fairies"]["level"] == fa["level"]
    assert tp.normalize_tier_id("uprize-server") == "uprizeos"
    assert tp.normalize_tier_id("server-os") == "fairies"


# ── 2. Catalog, Entitlements (Fail-Open Core / Fail-Closed Addons) & Dry-Run ─

def test_catalog_embedded_and_external_plus_open_core_licensing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AWNIX_UPRIZE_SERVER_DIR", str(tmp_path / "srv"))
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AWNIX_APPLIANCE_LIC", str(tmp_path / "missing.lic"))
    monkeypatch.setenv("AWNIX_UPRIZE_CATALOG", str(tmp_path / "missing-catalog.json"))

    mgr = _load_mod("awnix_server_manager", MGR_PATH)
    cat = mgr.get_catalog(org="acme", internal_domain="acme.internal", probe_live=False)
    assert cat["ok"] is True
    assert cat["catalog_source"] == "embedded"
    assert cat["domain_controller"] == "zeroauthy-dc"
    assert len(cat["core_roles"]) == 9
    assert len(cat["solutions"]) == 15
    assert len(cat["blueprints"]) == 4
    assert len(cat["sovereign_foundation_roles"]) == 4
    assert {r["id"] for r in cat["sovereign_foundation_roles"]} == {
        "ai-governance", "secure-networking", "secure-storage", "secure-secrets",
    }
    sec_secrets = next(r for r in cat["sovereign_foundation_roles"] if r["id"] == "secure-secrets")
    assert sec_secrets["plane2_isolated"] is True
    sol_ids = {s["id"] for s in cat["solutions"]}
    assert {"hr-serenehr", "chat-whisperwell", "support-greetwell", "obs-datawell"} <= sol_ids
    role_ids = {r["id"] for r in cat["core_roles"]}
    assert "patch-awpatch" in role_ids
    patch_role = next(r for r in cat["core_roles"] if r["id"] == "patch-awpatch")
    assert patch_role["license"] == "core" and patch_role["port"] == 8240 and patch_role["subdomain"] == "patches"
    assert "awpatch" in patch_role["aw_bricks"] and "awseal" in patch_role["aw_bricks"]
    assert {b["id"] for b in cat["blueprints"]} == {
        "smb-in-a-box",
        "engineering-agency",
        "creative-studio",
        "it-compliance-core",
    }
    bp_map = {b["id"]: b for b in cat["blueprints"]}
    assert "patch-awpatch" in bp_map["smb-in-a-box"]["roles"]
    assert "patch-awpatch" in bp_map["it-compliance-core"]["roles"]

    # Unlicensed server: ALL core items fail-open (entitled=True); ALL addon:* fail-closed (entitled=False)
    assert cat["license"]["status"] == "free_core"
    for item in cat["core_roles"] + cat["solutions"]:
        if item["license"] == "core":
            assert item["entitled"] is True, f"{item['id']} core item must fail-open"
        else:
            assert item["license"].startswith("addon:")
            assert item["entitled"] is False, f"{item['id']} addon must fail-closed without license"

    # Valid flat per-server license unlocks ONLY granted packs while keeping others closed
    lic_path = tmp_path / "appliance.lic"
    lic_path.write_text(json.dumps({
        "tier": "business-pack",
        "addons": ["addon:office", "microsec"],
        "expires_at": "2099-01-01T00:00:00Z",
    }), encoding="utf-8")
    monkeypatch.setenv("AWNIX_APPLIANCE_LIC", str(lic_path))

    cat2 = mgr.get_catalog(org="acme", probe_live=False)
    assert cat2["license"]["status"] == "licensed"
    by_id = {x["id"]: x for x in cat2["core_roles"] + cat2["solutions"]}
    assert by_id["office-aitherone"]["entitled"] is True
    assert by_id["forms-formbridge"]["entitled"] is True
    assert by_id["soc-microsec"]["entitled"] is True
    assert by_id["taxdesk"]["entitled"] is False
    assert by_id["company-brain"]["entitled"] is False

    # External catalog JSON override is loaded cleanly
    ext_cat_path = tmp_path / "custom-catalog.json"
    ext_doc = json.loads(json.dumps(mgr.EMBEDDED_UPRIZE_CATALOG))
    ext_doc["version"] = "1.2.3-test"
    ext_cat_path.write_text(json.dumps(ext_doc), encoding="utf-8")
    monkeypatch.setenv("AWNIX_UPRIZE_CATALOG", str(ext_cat_path))
    cat3 = mgr.get_catalog(org="acme", probe_live=False)
    assert cat3["catalog_source"].startswith("file:")


def test_plan_deployment_transitive_closure_and_addon_nonblocking(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    srv_dir = tmp_path / "srv"
    monkeypatch.setenv("AWNIX_UPRIZE_SERVER_DIR", str(srv_dir))
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AWNIX_APPLIANCE_LIC", str(tmp_path / "no.lic"))
    monkeypatch.setenv("AWNIX_UPRIZE_CATALOG", str(tmp_path / "no-ext-catalog.json"))
    mgr = _load_mod("awnix_server_manager", MGR_PATH)

    # 1. Free-core blueprint smb-in-a-box resolves exact closure with zero disk writes
    plan = mgr.plan_deployment(org="acme", internal_domain="acme.internal", blueprint_id="smb-in-a-box")
    assert plan["ok"] is True
    assert plan["dry_run"] is True
    assert plan["blocked_addons"] == []
    assert set(plan["resolved_roles"]) == {"zeroauthy-dc", "ingress-caddy", "patch-awpatch", "backup-recover", "workstation-fleet"}
    assert set(plan["resolved_solutions"]) == {"crm-salescompel", "issues-gidora", "esign-signxline"}
    assert plan["total_ram_mb"] > 0 and plan["total_disk_gb"] > 0
    assert {8443, 8240, 8080, 8084, 8444} <= set(plan["ports"])
    assert {"awpatch", "awdit", "awseal", "awsettings", "awrun", "awrise", "awrecover", "awwall", "awiam"} <= set(plan["aw_bricks_activated"])
    assert "auth.acme.internal {" in plan["caddyfile_preview"]
    assert "crm.acme.internal {" in plan["caddyfile_preview"]
    assert "issues.acme.internal {" in plan["caddyfile_preview"]
    assert "sign.acme.internal {" in plan["caddyfile_preview"]
    assert "tls internal" in plan["caddyfile_preview"]
    assert not srv_dir.exists(), "plan_deployment must never mutate disk"

    # 2. Creative Studio without addon:office flags office-aitherone in blocked_addons WITHOUT blocking core items
    plan_cs = mgr.plan_deployment(org="acme", internal_domain="acme.internal", blueprint_id="creative-studio")
    assert plan_cs["ok"] is True
    assert [b["id"] for b in plan_cs["blocked_addons"]] == ["office-aitherone"]
    assert "crm-salescompel" in plan_cs["runnable_solutions"]
    assert "esign-signxline" in plan_cs["runnable_solutions"]
    assert "office-aitherone" not in plan_cs["runnable_solutions"]
    assert "storage-strata" in plan_cs["runnable_roles"]


# ── 3. Live Deploy, Split-Horizon Caddyfile, Exposure Modes & Secret Hygiene ─

def test_apply_deployment_caddyfile_exposure_modes_and_zero_secret_leak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    srv_dir = tmp_path / "srv"
    home_dir = tmp_path / "home"
    monkeypatch.setenv("AWNIX_UPRIZE_SERVER_DIR", str(srv_dir))
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(home_dir))
    monkeypatch.setenv("AWNIX_APPLIANCE_LIC", str(tmp_path / "no.lic"))
    monkeypatch.setenv("AWNIX_UPRIZE_CATALOG", str(tmp_path / "no-ext-catalog.json"))
    mgr = _load_mod("awnix_server_manager", MGR_PATH)

    # Dry-run apply does NOT write state or Caddyfile
    dry = mgr.apply_deployment(org="acme", internal_domain="acme.internal", blueprint_id="smb-in-a-box", engine="quadlet", dry_run=True)
    assert dry["ok"] is True and dry["applied"] is False and dry["dry_run"] is True
    assert not (srv_dir / "state.json").exists()

    # Live apply stages OccupySaaS quadlets/env, generates org CA, writes Caddyfile & mode-0600 state.json
    applied = mgr.apply_deployment(
        org="acme",
        internal_domain="acme.internal",
        blueprint_id="smb-in-a-box",
        engine="quadlet",
        dry_run=False,
        start_services=False,
    )
    assert applied["ok"] is True and applied["applied"] is True and applied["dry_run"] is False
    assert applied["audit_event_id"]
    assert set(applied["deployed_ids"]) == {
        "zeroauthy-dc", "ingress-caddy", "patch-awpatch", "backup-recover", "workstation-fleet",
        "crm-salescompel", "issues-gidora", "esign-signxline",
    }

    # Mode-0600 state.json + zero secrets in returned payload or state.json
    state_p = srv_dir / "state.json"
    assert state_p.is_file()
    assert stat.S_IMODE(state_p.stat().st_mode) == 0o600
    caddy_p = Path(applied["caddyfile_path"])
    assert caddy_p.is_file()
    caddy_txt = caddy_p.read_text(encoding="utf-8")
    assert "auth.acme.internal {" in caddy_txt
    assert "crm.acme.internal {" in caddy_txt
    assert "issues.acme.internal {" in caddy_txt
    assert "sign.acme.internal {" in caddy_txt
    assert "tls internal" in caddy_txt

    # Org CA public cert exists; private key never returned
    ca_crt = Path(applied["org_ca_path"])
    assert ca_crt.is_file()
    assert "BEGIN CERTIFICATE" in ca_crt.read_text(encoding="utf-8")
    serialized = json.dumps(applied)
    assert "PRIVATE KEY" not in serialized
    assert "OIDC_CLIENT_SECRET=" not in serialized
    assert "ZEROAUTHY_SECURITY__MASTER_KEY=" not in serialized

    # OccupySaaS env & quadlets staged via real awnix_occupysaas_suite delegation
    for app in ("zeroauthy", "salescompel", "gidora", "signxline"):
        env_f = home_dir / ".config" / "awnix" / "enterprise" / "acme" / f"{app}.env"
        assert env_f.is_file() and stat.S_IMODE(env_f.stat().st_mode) == 0o600
        q_f = home_dir / ".config" / "containers" / "systemd" / f"aither-{app}.container"
        assert q_f.is_file()

    # Exposure: public-acme requires public_domain
    no_pub = mgr.set_exposure(org="acme", item_id="crm-salescompel", mode="public-acme", dry_run=True)
    assert no_pub["ok"] is False

    # Exposure dry-run preview shows unified diff without mutating Caddyfile
    exp_dry = mgr.set_exposure(org="acme", item_id="crm-salescompel", mode="public-acme", public_domain="acme.example", dry_run=True)
    assert exp_dry["ok"] is True and exp_dry["applied"] is False
    assert "crm.acme.example {" in exp_dry["caddyfile_preview"]
    assert "+crm.acme.example {" in exp_dry["caddyfile_diff"]
    assert "crm.acme.example {" not in caddy_p.read_text(encoding="utf-8")

    # Apply public-acme -> updates Caddyfile
    exp_acme = mgr.set_exposure(org="acme", item_id="crm-salescompel", mode="public-acme", public_domain="acme.example", dry_run=False)
    assert exp_acme["ok"] is True and exp_acme["applied"] is True and exp_acme["audit_event_id"]
    assert "crm.acme.example {" in caddy_p.read_text(encoding="utf-8")

    # Switch to public-tunnel -> renders authenticated tunnel origin block
    exp_tun = mgr.set_exposure(org="acme", item_id="crm-salescompel", mode="public-tunnel", public_domain="acme.example", dry_run=False)
    assert exp_tun["ok"] is True and exp_tun["applied"] is True
    tun_txt = caddy_p.read_text(encoding="utf-8")
    assert "http://crm.acme.example:8080 {" in tun_txt
    assert "X-Aither-Tunnel-Org acme" in tun_txt

    # Rollback to private -> removes public block, keeps tls internal
    exp_priv = mgr.set_exposure(org="acme", item_id="crm-salescompel", mode="private", dry_run=False)
    assert exp_priv["ok"] is True and exp_priv["applied"] is True
    priv_txt = caddy_p.read_text(encoding="utf-8")
    assert "crm.acme.example" not in priv_txt
    assert "crm.acme.internal {" in priv_txt


# ── 4. Signed Join Codes (Create / Verify / Tamper / Expire / Revoke) & GPO ─

def test_join_codes_signing_tamper_expire_revoke_workstations_gpo_and_oobe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    srv_dir = tmp_path / "srv"
    home_dir = tmp_path / "home"
    monkeypatch.setenv("AWNIX_UPRIZE_SERVER_DIR", str(srv_dir))
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(home_dir))
    mgr = _load_mod("awnix_server_manager", MGR_PATH)

    # 1. Server 4-step OOBE
    oobe0 = mgr.get_oobe_state()
    assert oobe0["ok"] is True and oobe0["completed"] is False
    oobe1 = mgr.apply_oobe({
        "org_name": "Northwind Labs",
        "org_slug": "northwind",
        "internal_domain": "northwind.internal",
        "public_domain": "northwind.example",
        "admin_handle": "ops-admin",
        "selected_blueprint": "smb-in-a-box",
        "uplink_mode": "sovereign-offline",
        "deploy_now": False,
    })
    assert oobe1["ok"] is True and oobe1["completed"] is True
    assert mgr.get_oobe_state()["completed"] is True

    # 2. Update GPO & verify awsettings-gpo.json export
    gpo_res = mgr.update_gpo("northwind", {
        "ai_routing_mode": "local_only",
        "allow_cloud_byok": False,
        "require_awdit": True,
        "trust_org_ca": True,
        "default_shell_tier": "aitheros",
        "pinned_apps": ["crm-salescompel", "issues-gidora"],
    })
    assert gpo_res["ok"] is True and gpo_res["gpo"]["ai_routing_mode"] == "local_only"
    assert Path(gpo_res["gpo_path"]).is_file()

    # 3. Create Join Code: signing key stored mode-0600 and NEVER returned or stored in state.json
    jc_res = mgr.create_join_code(org="northwind", ttl_minutes=30, max_uses=2, gpo_profile="engineering", include_mesh=True, label="Eng Laptops")
    assert jc_res["ok"] is True
    jc = jc_res["join_code"]
    assert jc["code"].startswith("UPRIZE-NORTHWIND-")
    assert jc["signature_envelope"]["alg"] == "hmac-sha256"
    key_file = srv_dir / "join-signing.key"
    assert key_file.is_file() and stat.S_IMODE(key_file.stat().st_mode) == 0o600
    raw_key = key_file.read_text(encoding="utf-8").strip()
    assert raw_key not in json.dumps(jc_res)
    assert raw_key not in (srv_dir / "state.json").read_text(encoding="utf-8")

    # 4. Verify & Enroll workstation #1
    enr = mgr.verify_and_enroll_join_code(code=jc["code"], hostname="laptop-01", os_name="Linux (Awnix)", user="alex")
    assert enr["ok"] is True and enr["verified"] is True
    assert enr["org"] == "northwind"
    assert enr["internal_domain"] == "northwind.internal"
    assert "BEGIN CERTIFICATE" in enr["org_ca_pem"]
    assert "PRIVATE KEY" not in enr["org_ca_pem"]
    assert enr["zeroauthy_oidc_url"] == "https://auth.northwind.internal/.well-known/openid-configuration"
    assert enr["gpo"]["ai_routing_mode"] == "local_only"
    assert enr["gpo"]["pinned_apps"] == ["crm-salescompel", "issues-gidora"]
    assert raw_key not in json.dumps(enr)

    ws_list = mgr.get_workstations("northwind")
    assert ws_list["ok"] is True and ws_list["count"] == 1
    assert ws_list["workstations"][0]["hostname"] == "laptop-01"

    # 5. Tampered signature in state.json MUST be rejected
    st_path = srv_dir / "state.json"
    st_doc = json.loads(st_path.read_text(encoding="utf-8"))
    orig_sig = st_doc["orgs"]["northwind"]["join_codes"][0]["signature_envelope"]["sig"]
    st_doc["orgs"]["northwind"]["join_codes"][0]["signature_envelope"]["sig"] = "0" * 64
    st_path.write_text(json.dumps(st_doc), encoding="utf-8")
    tampered = mgr.verify_and_enroll_join_code(code=jc["code"], hostname="evil-pc", os_name="Linux", user="mallory")
    assert tampered["ok"] is False and "signature" in tampered["error"].lower()

    # Restore valid signature, then test max_uses exhaustion
    st_doc["orgs"]["northwind"]["join_codes"][0]["signature_envelope"]["sig"] = orig_sig
    st_path.write_text(json.dumps(st_doc), encoding="utf-8")
    enr2 = mgr.verify_and_enroll_join_code(code=jc["code"], hostname="laptop-02", os_name="macOS", user="sam")
    assert enr2["ok"] is True
    enr3 = mgr.verify_and_enroll_join_code(code=jc["code"], hostname="laptop-03", os_name="Windows", user="pat")
    assert enr3["ok"] is False and "max uses" in enr3["error"].lower()

    # 6. Expired join code MUST be rejected
    jc_exp = mgr.create_join_code(org="northwind", ttl_minutes=1, max_uses=5)["join_code"]
    st_doc2 = json.loads(st_path.read_text(encoding="utf-8"))
    for c in st_doc2["orgs"]["northwind"]["join_codes"]:
        if c["id"] == jc_exp["id"]:
            c["expires_at"] = "2020-01-01T00:00:00Z"
            c["signature_envelope"] = mgr._sign_join_record(c, bytes.fromhex(raw_key))
    st_path.write_text(json.dumps(st_doc2), encoding="utf-8")
    exp_res = mgr.verify_and_enroll_join_code(code=jc_exp["code"], hostname="late-pc", os_name="Linux", user="late")
    assert exp_res["ok"] is False and "expired" in exp_res["error"].lower()

    # 7. Revoked join code MUST be rejected
    jc_rev = mgr.create_join_code(org="northwind", ttl_minutes=60, max_uses=5)["join_code"]
    rev = mgr.revoke_join_code(jc_rev["id"], org="northwind")
    assert rev["ok"] is True and rev["revoked"] is True
    after_rev = mgr.verify_and_enroll_join_code(code=jc_rev["code"], hostname="rev-pc", os_name="Linux", user="bob")
    assert after_rev["ok"] is False and "revoked" in after_rev["error"].lower()


# ── 5. Live HTTP Round-Trip on awnix-uprize-desktop + End-to-End OOBE Join ───

def test_uprize_desktop_http_server_routes_and_oobe_one_code_join(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    srv_dir = tmp_path / "srv"
    home_dir = tmp_path / "home"
    oobe_cfg = tmp_path / "oobe-cfg"
    monkeypatch.setenv("AWNIX_UPRIZE_SERVER_DIR", str(srv_dir))
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(home_dir))
    monkeypatch.setenv("AWNIX_PLATFORM_LIB_DIR", str(LINUX_DIR))
    monkeypatch.setenv("AWNIX_APPLIANCE_LIC", str(tmp_path / "no.lic"))
    monkeypatch.setenv("AWNIX_UPRIZE_CATALOG", str(tmp_path / "no-ext-catalog.json"))

    up = _load_mod("uprize_server_http_test", UPRIZE_PATH)
    assert up.is_platform_api_path("/api/server/catalog") is True
    assert "server" in up._VALID_SCENES and "server-manager" in up._VALID_SCENES
    assert up.resolve_bridge_action("app.open", {"app": "server-manager"})[1:] == ["--scene", "server-manager"]

    srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start()
    try:
        def _req(method: str, rel: str, payload: Any = None, headers: Dict[str, str] | None = None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            hdrs = {"Content-Type": "application/json", **(headers or {})}
            req = urllib.request.Request(base + rel, data=data, headers=hdrs, method=method)
            try:
                with urllib.request.urlopen(req, timeout=15.0) as r:
                    return r.status, json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read().decode("utf-8") or "{}")

        # Cross-site origin MUST be rejected with 403
        assert _req("GET", "api/server/catalog", headers={"Origin": "https://evil.example"})[0] == 403

        # 1. GET /api/server/catalog
        c, cat = _req("GET", "api/server/catalog?org=acme&domain=acme.internal&probe_live=0")
        assert c == 200 and cat["ok"] is True and len(cat["core_roles"]) == 9 and len(cat["solutions"]) == 15
        assert len(cat["sovereign_foundation_roles"]) == 4

        # 2. POST /api/server/plan (dry-run)
        c, plan = _req("POST", "api/server/plan", {"org": "acme", "internal_domain": "acme.internal", "blueprint_id": "smb-in-a-box"})
        assert c == 200 and plan["ok"] is True and "crm-salescompel" in plan["resolved_solutions"]

        # 3. POST /api/server/deploy (live)
        c, dep = _req("POST", "api/server/deploy", {"org": "acme", "internal_domain": "acme.internal", "blueprint_id": "smb-in-a-box", "engine": "quadlet", "dry_run": False})
        assert c == 200 and dep["ok"] is True and dep["applied"] is True and dep["audit_event_id"]

        # 4. GET & POST /api/server/exposure
        c, exp_list = _req("GET", "api/server/exposure?org=acme")
        assert c == 200 and exp_list["ok"] is True and len(exp_list["items"]) >= 11
        c, exp_set = _req("POST", "api/server/exposure", {"org": "acme", "item_id": "crm-salescompel", "mode": "public-acme", "public_domain": "acme.example", "dry_run": False})
        assert c == 200 and exp_set["applied"] is True and "crm.acme.example" in exp_set["caddyfile_preview"]

        # 5. GET & POST /api/server/oobe
        c, o0 = _req("GET", "api/server/oobe")
        assert c == 200 and o0["ok"] is True
        c, o1 = _req("POST", "api/server/oobe", {"org_name": "Acme Corp", "org_slug": "acme", "internal_domain": "acme.internal", "admin_handle": "admin", "selected_blueprint": "smb-in-a-box"})
        assert c == 200 and o1["completed"] is True

        # 6. POST /api/server/gpo
        c, gpo = _req("POST", "api/server/gpo", {"org": "acme", "ai_routing_mode": "local_first", "require_awdit": True})
        assert c == 200 and gpo["ok"] is True and gpo["gpo"]["require_awdit"] is True

        # 7. POST & GET /api/server/join-codes
        c, jc_out = _req("POST", "api/server/join-codes", {"org": "acme", "ttl_minutes": 60, "max_uses": 3, "label": "OOBE QA"})
        assert c == 200 and jc_out["ok"] is True
        join_code = jc_out["join_code"]["code"]
        c, jcl = _req("GET", "api/server/join-codes?org=acme")
        assert c == 200 and jcl["active_count"] == 1

        # 8. End-to-end 1-Code Workstation Domain Join from Linux awnix-oobe!
        oobe = _load_mod("awnix_oobe_join_test", OOBE_PATH)
        # Reject insecure non-loopback http:// server URL
        bad_url = oobe.join_organization(join_code, "http://evil.example.com:47940", cfg_dir=oobe_cfg)
        assert bad_url["ok"] is False and "https://" in bad_url["error"]

        # Real HTTP round-trip against live UprizeLocalWebServer!
        joined = oobe.join_organization(join_code, base.rstrip("/"), cfg_dir=oobe_cfg)
        assert joined["ok"] is True and joined["enrolled"] is True
        assert joined["org"] == "acme"
        assert joined["zeroauthy_oidc_url"] == "https://auth.acme.internal/.well-known/openid-configuration"
        ca_cert = oobe_cfg / "org-trust" / "acme-ca.crt"
        gpo_file = oobe_cfg / "org-gpo.json"
        assert ca_cert.is_file() and "BEGIN CERTIFICATE" in ca_cert.read_text(encoding="utf-8")
        assert gpo_file.is_file() and stat.S_IMODE(gpo_file.stat().st_mode) == 0o600
        assert oobe.read_org_enrollment(oobe_cfg)["enrolled"] is True

        # OOBE HTTP endpoint /api/org/join round-trip
        web_dir = LINUX_DIR / "oobe-web"
        oobe_srv = oobe.OobeLocalWebServer(web_dir, cfg_dir=tmp_path / "oobe-http-cfg", auth_path=tmp_path / "auth.json", post_live=False)
        oobe_base = oobe_srv.start()
        try:
            jc2 = _req("POST", "api/server/join-codes", {"org": "acme", "ttl_minutes": 30, "max_uses": 2})[1]["join_code"]["code"]
            req_j = urllib.request.Request(
                f"{oobe_base}api/org/join",
                data=json.dumps({"code": jc2, "server_url": base.rstrip("/")}).encode("utf-8"),
                headers={"X-Oobe-Token": oobe_srv.token, "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{oobe_srv.port}"},
                method="POST",
            )
            with urllib.request.urlopen(req_j, timeout=5.0) as rj:
                jr = json.loads(rj.read().decode("utf-8"))
                assert jr["ok"] is True and jr["org"] == "acme"
            assert (tmp_path / "oobe-http-cfg" / "org-trust" / "acme-ca.crt").is_file()
        finally:
            oobe_srv.stop()

        # 9. GET /api/server/workstations reflects both enrolled workstations
        c, ws = _req("GET", "api/server/workstations?org=acme")
        assert c == 200 and ws["count"] >= 2

        # 10. POST /api/server/join-codes/revoke
        c, rv = _req("POST", "api/server/join-codes/revoke", {"org": "acme", "code_id": jc_out["join_code"]["id"]})
        assert c == 200 and rv["revoked"] is True
    finally:
        srv.stop()


def test_fleet_checkin_and_oobe_web_register_server_manager_and_join_org():
    fc = _load_mod("fc_uprize_server_test", CHECKIN_PATH)
    assert "awnix_server_manager.py" in fc.BIN_FILES
    triggers = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert "awnix_server_manager.py" in triggers["awnix-uprize-desktop.service"]

    oobe_js = (LINUX_DIR / "oobe-web" / "oobe.js").read_text(encoding="utf-8")
    assert "Join an Organization (UprizeOS Server)" in oobe_js
    assert "/api/org/join" in oobe_js
    assert "innerHTML" not in oobe_js


def test_awpatch_routes_prod_guard_bricks_and_gpo_signer_pin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    srv_dir = tmp_path / "srv"
    home_dir = tmp_path / "home"
    monkeypatch.setenv("AWNIX_UPRIZE_SERVER_DIR", str(srv_dir))
    monkeypatch.setenv("AWNIX_SUITE_HOME", str(home_dir))
    monkeypatch.setenv("AWNIX_PLATFORM_LIB_DIR", str(LINUX_DIR))
    monkeypatch.setenv("AWNIX_UPRIZE_CATALOG", str(tmp_path / "no-ext-catalog.json"))

    fake_key = "a" * 64
    call_log = tmp_path / "awpatch-calls.jsonl"
    fake_bin = tmp_path / "fake-awpatch"
    fake_bin.write_text(
        f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = sys.argv[1:]
with Path({str(call_log)!r}).open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")
sub = next((a for a in args if a in ("status", "verify", "apply", "rollback", "export-awpack")), "")
if sub == "status":
    print(json.dumps({{
        "ok": True,
        "mode": "enforce",
        "signer_public_key_hex": {fake_key!r},
        "threat_feed_url": "http://127.0.0.1:8240",
        "hosts": ["local", "dgx-spark"],
        "deployments": [{{"id": "dep-1", "mode": "enforce"}}],
        "local_policy": {{
            "awseal_present": True,
            "awseal_verified": True,
            "bundle_id": "mpb-20261229-test",
            "mode": "enforce",
            "policy_dir": "/etc/aither/microsec-rules",
            "rules_count": 30,
            "signer_public_key_hex": {fake_key!r},
            "tree_digest": "b" * 64,
            "updated_utc": "2026-12-29T18:00:00Z",
            "snapshots": [{{"snapshot_id": "snap-001", "bundle_id": "mpb-prev", "mode": "enforce", "created_utc": "2026-12-28T00:00:00Z", "reason": "pre-apply", "tree_digest": "c" * 64, "files": ["manifest.json"]}}],
        }},
        "snapshots": [{{"snapshot_id": "snap-001", "bundle_id": "mpb-prev", "mode": "enforce", "created_utc": "2026-12-28T00:00:00Z", "reason": "pre-apply", "tree_digest": "c" * 64, "files": ["manifest.json"]}}],
    }}))
elif sub == "verify":
    if "bad-bundle" in args:
        print(json.dumps({{"ok": False, "verified": False, "error": "bad_signature"}}))
        sys.exit(2)
    print(json.dumps({{"ok": True, "verified": True, "red_patch_green": True, "signer_public_key_hex": {fake_key!r}}}))
elif sub == "apply":
    print(json.dumps({{"ok": True, "applied": True, "argv": args}}))
elif sub == "rollback":
    print(json.dumps({{"ok": True, "rolled_back": True, "argv": args}}))
elif sub == "export-awpack":
    out_idx = args.index("--out") + 1
    out_p = Path(args[out_idx]) / "awpatch.rules-1.0.0.awpack"
    out_p.write_text("pack", encoding="utf-8")
    print(json.dumps({{"ok": True, "exported": True, "path": str(out_p), "argv": args}}))
""",
        encoding="utf-8",
    )
    fake_bin.chmod(0o755)

    up = _load_mod("uprize_awpatch_http_test", UPRIZE_PATH)
    srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start()
    try:
        def _req(method: str, rel: str, payload: Any = None):
            data = json.dumps(payload).encode("utf-8") if payload is not None else None
            req = urllib.request.Request(
                base + rel,
                data=data,
                headers={"Content-Type": "application/json"},
                method=method,
            )
            try:
                with urllib.request.urlopen(req, timeout=15.0) as r:
                    return r.status, json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read().decode("utf-8") or "{}")

        # 1. Missing binary reports honest available=False (never crashes or fakes success)
        monkeypatch.setenv("AWNIX_AWPATCH_BIN", "")
        c, st_miss = _req("GET", "api/server/patches/status?org=acme")
        assert c == 200 and st_miss["ok"] is True and st_miss["available"] is False
        c, v_miss = _req("POST", "api/server/patches/verify", {"org": "acme"})
        assert c == 400 and v_miss["ok"] is False and v_miss["available"] is False

        # 2. Live binary wired cleanly via AWNIX_AWPATCH_BIN
        monkeypatch.setenv("AWNIX_AWPATCH_BIN", str(fake_bin))
        c, st = _req("GET", "api/server/patches/status?org=acme")
        assert c == 200 and st["ok"] is True and st["available"] is True
        assert st["mode"] == "enforce" and st["awseal_verified"] is True
        assert st["rules_count"] == 30 and st["signer_public_key_hex"] == fake_key
        assert len(st["snapshots"]) == 1 and st["snapshots"][0]["snapshot_id"] == "snap-001"

        # 3. GET /api/server/bricks reports full aw* substrate + binary path for awpatch
        c, br = _req("GET", "api/server/bricks?org=acme")
        assert c == 200 and br["ok"] is True and br["summary"]["total"] >= 30
        bmap = {b["id"]: b for b in br["bricks"]}
        for required_brick in (
            "awiam", "awbac", "awwall", "awtunnel", "awport", "awpatch", "awrecover",
            "awstorage", "awclassify", "awmail", "awrouter", "awnode", "awgov", "awpermit",
            "awtoll", "awsettings", "awnboard", "awdesk", "awlert", "awflow", "awrun",
            "awrise", "awshare", "awpack", "awseal", "awdit", "awbrain", "awm",
            "awresearch", "awrelay", "awdiscourse", "awtax",
        ):
            assert required_brick in bmap, f"{required_brick} missing from /api/server/bricks"
        assert bmap["awpatch"]["installed"] is True and bmap["awpatch"]["binary"] == str(fake_bin)
        assert "patch-awpatch" in bmap["awpatch"]["roles"]

        # 4. POST /api/server/patches/verify (valid & fail-closed)
        c, vr_ok = _req("POST", "api/server/patches/verify", {"org": "acme", "expect_key": fake_key, "require_red_patch_green": True})
        assert c == 200 and vr_ok["ok"] is True and vr_ok["verified"] is True and vr_ok["audit_event_id"]
        c, vr_bad = _req("POST", "api/server/patches/verify", {"org": "acme", "source": "bad-bundle"})
        assert c == 400 and vr_bad["ok"] is False and vr_bad["verified"] is False

        # 5. POST /api/server/patches/apply: dry-run default does NOT execute CLI
        calls_before = len(call_log.read_text(encoding="utf-8").splitlines())
        c, ap_dry = _req("POST", "api/server/patches/apply", {"org": "acme", "mode": "audit", "targets": ["local"]})
        assert c == 200 and ap_dry["ok"] is True and ap_dry["dry_run"] is True and ap_dry["applied"] is False
        assert len(call_log.read_text(encoding="utf-8").splitlines()) == calls_before

        # 6. FAIL-CLOSED PROD GUARD: include_prod without prod_approved + approval_card_id -> HTTP 403!
        c, ap_no_card = _req("POST", "api/server/patches/apply", {"org": "acme", "mode": "enforce", "include_prod": True, "prod_approved": True, "approval_card_id": "", "dry_run": False})
        assert c == 403 and ap_no_card["ok"] is False and ap_no_card["error"] == "prod_approval_required"
        c, ap_no_flag = _req("POST", "api/server/patches/apply", {"org": "acme", "mode": "enforce", "include_prod": True, "prod_approved": False, "approval_card_id": "card-1", "dry_run": False})
        assert c == 403 and ap_no_flag["ok"] is False and ap_no_flag["error"] == "prod_approval_required"
        assert len(call_log.read_text(encoding="utf-8").splitlines()) == calls_before

        # 7. Approved prod apply succeeds live
        c, ap_live = _req("POST", "api/server/patches/apply", {
            "org": "acme", "mode": "enforce", "targets": ["local", "dgx-spark"],
            "include_prod": True, "prod_approved": True, "approval_card_id": "card-prod-007", "dry_run": False,
        })
        assert c == 200 and ap_live["ok"] is True and ap_live["applied"] is True and ap_live["audit_event_id"]

        # 8. POST /api/server/patches/rollback (dry-run default, then live)
        c, rb_dry = _req("POST", "api/server/patches/rollback", {"org": "acme", "snapshot_id": "snap-001"})
        assert c == 200 and rb_dry["dry_run"] is True and rb_dry["rolled_back"] is False
        c, rb_live = _req("POST", "api/server/patches/rollback", {"org": "acme", "snapshot_id": "snap-001", "dry_run": False})
        assert c == 200 and rb_live["ok"] is True and rb_live["rolled_back"] is True and rb_live["audit_event_id"]

        # 9. POST /api/server/patches/export-awpack (dry-run default, then live into <state_dir>/<org>/awpacks)
        c, ex_dry = _req("POST", "api/server/patches/export-awpack", {"org": "acme", "pack_id": "awpatch.rules", "version": "1.0.0"})
        assert c == 200 and ex_dry["dry_run"] is True and ex_dry["exported"] is False and ex_dry["out_dir"].endswith("/acme/awpacks")
        c, ex_live = _req("POST", "api/server/patches/export-awpack", {"org": "acme", "pack_id": "awpatch.rules", "version": "1.0.0", "dry_run": False})
        assert c == 200 and ex_live["ok"] is True and ex_live["exported"] is True
        assert (srv_dir / "acme" / "awpacks" / "awpatch.rules-1.0.0.awpack").is_file()

        # 10. GPO auto-populates awpatch_signer_pubkey + awpatch_mode + default_shell_mode across workstations, gpo & join-codes/verify
        c, ws = _req("GET", "api/server/workstations?org=acme")
        assert c == 200 and ws["gpo"]["awpatch_signer_pubkey"] == fake_key and ws["gpo"]["awpatch_mode"] == "enforce"
        assert ws["gpo"]["default_shell_mode"] == "hydra"

        c, bad_gpo = _req("POST", "api/server/gpo", {"org": "acme", "awpatch_signer_pubkey": "not-a-hex-key"})
        assert c == 400 and bad_gpo["ok"] is False

        c, bad_mode = _req("POST", "api/server/gpo", {"org": "acme", "default_shell_mode": "invalid-mode"})
        assert c == 400 and bad_mode["ok"] is False

        custom_key = "d" * 64
        # Legacy alias "workos" silently normalizes to "hydra"
        c, ok_gpo = _req("POST", "api/server/gpo", {"org": "acme", "awpatch_mode": "audit", "awpatch_signer_pubkey": custom_key, "default_shell_mode": "workos"})
        assert c == 200 and ok_gpo["gpo"]["awpatch_mode"] == "audit" and ok_gpo["gpo"]["awpatch_signer_pubkey"] == custom_key
        assert ok_gpo["gpo"]["default_shell_mode"] == "hydra"

        jc = _req("POST", "api/server/join-codes", {"org": "acme", "ttl_minutes": 30, "max_uses": 2})[1]["join_code"]["code"]
        c, enr = _req("POST", "api/server/join-codes/verify", {"code": jc, "hostname": "ws-patch-01", "os_name": "linux", "user": "alice"})
        assert c == 200 and enr["verified"] is True
        assert enr["gpo"]["awpatch_mode"] == "audit" and enr["gpo"]["awpatch_signer_pubkey"] == custom_key
        assert enr["gpo"]["default_shell_mode"] == "hydra"
    finally:
        srv.stop()
