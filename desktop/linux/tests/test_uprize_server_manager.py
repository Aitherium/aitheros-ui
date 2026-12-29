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
    assert "Server Core" in up["tagline"] or "Server Core" in up["description"]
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
    assert len(cat["core_roles"]) == 8
    assert len(cat["solutions"]) == 11
    assert len(cat["blueprints"]) == 4
    assert {b["id"] for b in cat["blueprints"]} == {
        "smb-in-a-box",
        "engineering-agency",
        "creative-studio",
        "it-compliance-core",
    }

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
    mgr = _load_mod("awnix_server_manager", MGR_PATH)

    # 1. Free-core blueprint smb-in-a-box resolves exact closure with zero disk writes
    plan = mgr.plan_deployment(org="acme", internal_domain="acme.internal", blueprint_id="smb-in-a-box")
    assert plan["ok"] is True
    assert plan["dry_run"] is True
    assert plan["blocked_addons"] == []
    assert set(plan["resolved_roles"]) == {"zeroauthy-dc", "ingress-caddy", "backup-recover", "workstation-fleet"}
    assert set(plan["resolved_solutions"]) == {"crm-salescompel", "issues-gidora", "esign-signxline"}
    assert plan["total_ram_mb"] > 0 and plan["total_disk_gb"] > 0
    assert {8443, 8080, 8084, 8444} <= set(plan["ports"])
    assert {"awdit", "awseal", "awsettings", "awrun", "awrise"} <= set(plan["aw_bricks_activated"])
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
        "zeroauthy-dc", "ingress-caddy", "backup-recover", "workstation-fleet",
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
        assert c == 200 and cat["ok"] is True and len(cat["core_roles"]) == 8 and len(cat["solutions"]) == 11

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
