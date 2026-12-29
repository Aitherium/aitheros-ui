"""Regression tests for FAIRIES Tier 4 shell switching across aither-desktop, daemon IPC, UprizeOS bridge, and Control Center."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
AITHER_DESKTOP = LINUX_DIR / "aither-desktop"
UPRIZE_DESKTOP = LINUX_DIR / "awnix-uprize-desktop"
CONTROL_CENTER = LINUX_DIR / "awnix-control-center"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _post_json(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=3.0) as resp:
        assert resp.status == 200
        return json.loads(resp.read().decode("utf-8"))


# ── 1. resolve_brand_info (NameError regression + round-trip unlock) ──────────


def test_resolve_brand_info_fairies_no_nameerror_and_roundtrip(tmp_path: Path):
    ad = _load_mod("ad_fairies_brand_test", AITHER_DESKTOP)

    b_fairies = ad.resolve_brand_info(
        {"ui_shell": "fairies", "tenant": "tnt_aitherium", "brand": "AitherOS"},
        home=tmp_path,
    )
    assert b_fairies["is_branded"] is True
    assert b_fairies["brand"] == "FAIRIES"
    assert b_fairies["slug"] == "fairies"
    assert b_fairies["accent"] == "#e8b04a"
    assert "HPC" in b_fairies["subtitle"]
    assert b_fairies["portal_url"] == "https://fairies.space/"

    # Switching away from FAIRIES must NOT treat slug="fairies" as a locked custom tenant
    b_uprize = ad.resolve_brand_info(
        {"ui_shell": "uprizeos", "brand": "FAIRIES", "tenant": "tnt_aitherium"},
        home=tmp_path,
    )
    assert b_uprize["brand"] == "UprizeOS"
    assert b_uprize["slug"] == "uprize"

    b_hearth = ad.resolve_brand_info(
        {"ui_shell": "hearth", "brand": "FAIRIES", "tenant": "tnt_aitherium"},
        home=tmp_path,
    )
    assert b_hearth["brand"] == "Hearth"
    assert b_hearth["slug"] == "hearth"

    # A genuine custom customer tenant MUST remain locked even when ui_shell="fairies"
    b_custom = ad.resolve_brand_info(
        {"ui_shell": "fairies", "brand": "AcmeCorp", "tenant": "tnt_acmecorp"},
        home=tmp_path,
    )
    assert b_custom["slug"] == "acmecorp"
    assert b_custom["brand"] == "AcmeCorp"


# ── 2. apply_progression_stage & apply_ui_shell -> FAIRIES + Waybar glyph ─────


@pytest.mark.parametrize("alias", ["fairies", "fairiesos", "fairies.space", "hpc", "cluster", "supercomputer", "awnix-hpc", "4"])
def test_apply_progression_stage_fairies_persists_and_brands_waybar(tmp_path: Path, alias: str):
    ad = _load_mod("ad_fairies_stage_test", AITHER_DESKTOP)
    cfg_path = tmp_path / ".config" / "awnix" / "desktop.json"
    wb_dir = tmp_path / ".config" / "waybar"
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({"ui_shell": "uprizeos", "ui_mode": "activity", "layout_mode": "command"}), encoding="utf-8")

    res = ad.apply_progression_stage(
        alias,
        cfg_path=cfg_path,
        waybar_dir=wb_dir,
        theme_dir=th_dir,
        src_dir=LINUX_DIR,
        home=tmp_path,
        live=False,
    )
    assert res["ok"] is True
    assert res["ui_shell"] == "fairies"
    assert res["stage"] == "fairies"
    assert res["ui_mode"] == "fairies"
    assert res["brand"] == "FAIRIES"
    assert res["accent"] == "#e8b04a"

    saved = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert saved["ui_shell"] == "fairies"
    assert saved["ui_mode"] == "fairies"
    assert saved["modules"]["mmo_hotbar"] is False
    assert saved["modules"]["left_rail"] is False
    assert saved["modules"]["right_rail"] is False
    assert saved["modules"]["bottom_dock"] is False
    assert saved["modules"]["canvas"] is True

    wb_cfg = json.loads((wb_dir / "config.jsonc").read_text(encoding="utf-8"))
    assert wb_cfg["custom/menu"]["format"] == "✦ FAIRIES"
    assert "HPC Cluster OS" in wb_cfg["custom/menu"]["tooltip-format"]
    assert ad.effective_top_bar_mode(saved) == "single"


# ── 3. Daemon POST /config & POST /stage MUST persist FAIRIES (never revert) ──


def test_daemon_post_config_and_stage_persist_fairies(tmp_path: Path):
    ad = _load_mod("ad_fairies_daemon_test", AITHER_DESKTOP)
    cfg_path = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({"ui_shell": "uprizeos", "ui_mode": "activity", "layout_mode": "command"}), encoding="utf-8")

    applied_jobs: List[Dict[str, Any]] = []

    def _fake_exec(job_cfg: Dict[str, Any], flags: Dict[str, Any], job_gen: int):
        applied_jobs.append({"ui_shell": job_cfg.get("ui_shell"), "flags": dict(flags), "gen": job_gen})
        return {}

    srv = ad.create_daemon_server(
        bind_host="127.0.0.1",
        port=0,
        cfg_path=cfg_path,
        apply_executor=_fake_exec,
        start_watcher=False,
        initial_apply=False,
    )
    t_srv = threading.Thread(target=srv["server"].serve_forever, daemon=True)
    t_srv.start()
    try:
        base = f"http://127.0.0.1:{srv['port']}"

        # Regression: apply_ui_shell("fairies") POSTs /config with skip_reload=True —
        # daemon MUST store ui_shell="fairies" and ui_mode="fairies" rather than overwriting back to "uprizeos".
        r_cfg = _post_json(
            f"{base}/config",
            {
                "ui_shell": "fairies",
                "ui_mode": "fairies",
                "layout_mode": "command",
                "modules": {"left_rail": False, "right_rail": False, "mmo_hotbar": False, "bottom_dock": False, "canvas": True},
                "skip_reload": True,
            },
        )
        assert r_cfg["ok"] is True
        assert r_cfg["config"]["ui_shell"] == "fairies"
        assert r_cfg["config"]["ui_mode"] == "fairies"
        on_disk = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert on_disk["ui_shell"] == "fairies"
        assert on_disk["ui_mode"] == "fairies"

        # Switching via POST /stage {"stage": "uprizeos"} then back to {"stage": "fairies"}
        r_up = _post_json(f"{base}/stage", {"stage": "uprizeos"})
        assert r_up["ok"] is True and r_up["stage"] == "uprizeos"

        r_fa = _post_json(f"{base}/stage", {"stage": "fairies"})
        assert r_fa["ok"] is True and r_fa["stage"] == "fairies"
        on_disk2 = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert on_disk2["ui_shell"] == "fairies"
        assert on_disk2["ui_mode"] == "fairies"
    finally:
        srv["shutdown"]()


# ── 4. Layout transitions (Zen <-> Command) preserve FAIRIES clean desktop ────


def test_layout_commands_preserve_fairies_isolation(tmp_path: Path):
    ad = _load_mod("ad_fairies_layout_test", AITHER_DESKTOP)
    cfg_path = tmp_path / ".config" / "awnix" / "desktop.json"
    wb_dir = tmp_path / ".config" / "waybar"
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps({"ui_shell": "fairies", "ui_mode": "fairies", "layout_mode": "command", "mmo_hotbar_user_enabled": True}),
        encoding="utf-8",
    )

    ad.apply_layout_command("zen", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, home=tmp_path, live=False, sync_daemon=False)
    zen_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert zen_cfg["ui_shell"] == "fairies"
    assert zen_cfg["modules"]["mmo_hotbar"] is False
    assert zen_cfg["modules"]["left_rail"] is False

    ad.apply_layout_command("command", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, home=tmp_path, live=False, sync_daemon=False)
    cmd_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cmd_cfg["ui_shell"] == "fairies"
    assert cmd_cfg["modules"]["mmo_hotbar"] is False
    assert cmd_cfg["modules"]["left_rail"] is False
    assert cmd_cfg["modules"]["canvas"] is True


# ── 5. UprizeOS bridge + /api/stage + Control Center FAIRIES identity ─────────


def test_uprize_bridge_and_control_center_fairies(tmp_path: Path):
    up = _load_mod("up_fairies_bridge_test", UPRIZE_DESKTOP)
    assert up.resolve_bridge_action("shell.switch", {"target": "fairies"})[1:] == ["stage", "fairies"]
    assert up.resolve_bridge_action("shell.switch", {"target": "hpc"})[1:] == ["stage", "fairies"]

    captured: List[List[str]] = []
    res = up.dispatch_stage_switch({"target": "fairies"}, home=tmp_path, spawner=lambda a: (captured.append(a), True)[1])
    assert res["ok"] is True
    assert res["stage"] == "fairies"
    assert res["argv"][1:] == ["stage", "fairies"]
    assert len(captured) == 1

    # Verify injected UprizeOS FAIRIES stage button prefers /api/stage with native bridge fallback
    assert 'fetch("/api/stage"' in up.NATIVE_BRIDGE_INJECT_JS
    assert 'switchStage("fairies")' in up.NATIVE_BRIDGE_INJECT_JS

    # Control Center theme & brand resolution while in FAIRIES
    cc = _load_mod("cc_fairies_theme_test", CONTROL_CENTER)
    desk_p = tmp_path / ".config" / "awnix" / "desktop.json"
    desk_p.parent.mkdir(parents=True, exist_ok=True)
    desk_p.write_text(json.dumps({"ui_shell": "fairies", "theme": {"preset": "fairies"}}), encoding="utf-8")
    tb = cc.resolve_theme_and_brand(home=tmp_path)
    assert tb["brand_name"] == "FAIRIES"
    assert tb["tenant"] == "fairies"
    assert "FAIRIES" in tb["kicker"]
    assert tb["accent"].upper() == "#E8B04A"


# ── 6. Canonical 4-Tier Contract, Dual-Plane FAIRIES, HomeOS Calm & Fleet Checkin ──


def test_canonical_tier_profiles_contract_and_aither_desktop_tiers_endpoint(tmp_path: Path):
    import awnix_tier_profiles as tp

    contract_path = LINUX_DIR.parent.parent / "packages" / "shell-contract" / "tier-profiles.json"
    assert contract_path.is_file(), "packages/shell-contract/tier-profiles.json must exist"
    doc = json.loads(contract_path.read_text(encoding="utf-8"))
    assert doc["order"] == ["hearth", "aitheros", "uprizeos", "fairies"]
    assert "swarm_micro" in doc["task_classes"]["tier01_workers_microswarms"]
    assert "edge_worker" in doc["task_classes"]["tier01_workers_microswarms"]
    assert doc["tiers"]["hearth"]["model_policy_profile"]["allow_edge_workers"] is False
    assert doc["tiers"]["fairies"]["model_policy_profile"]["allow_microagent_swarms"] is True

    # Locked #13 semantics: HomeOS is strictly local_only (no mesh burst, no BYOK)
    home_p = tp.get_tier_profile("homeos", home=tmp_path)
    assert home_p["id"] == "hearth"
    assert home_p["model_policy_profile"]["routing_mode"] == "local_only"
    assert home_p["model_policy_profile"]["allow_cloud_byok"] is False
    assert home_p["model_policy_profile"]["allow_mesh_burst"] is False
    assert home_p["actionbar_profile"]["computer_use_default"] == "guide"

    # Locked #13 semantics: FAIRIES is Tier 4 Dual-Plane Server & HPC Cluster OS
    fa_p = tp.get_tier_profile("server-os", home=tmp_path)
    assert fa_p["id"] == "fairies"
    assert "control_plane" in fa_p["planes"]
    assert "compute_plane" in fa_p["planes"]
    assert fa_p["voice_ctrl_profile"]["persona"] == "cluster_commander"
    assert fa_p["voice_ctrl_profile"]["audit_log"] is True

    # Live desktop.json resolution checks ~/.config/awnix/desktop.json first, fallback ~/.config/aither/desktop.json
    awnix_cfg = tmp_path / ".config" / "awnix" / "desktop.json"
    awnix_cfg.parent.mkdir(parents=True, exist_ok=True)
    awnix_cfg.write_text(json.dumps({"ui_shell": "uprizeos", "layout_mode": "command"}), encoding="utf-8")
    act = tp.read_active_tier(home=tmp_path)
    assert act["tier"] == "uprizeos"

    # GET /tiers on aither-desktop daemon + accent sync on POST /config theme patch
    ad = _load_mod("ad_tiers_http_test", AITHER_DESKTOP)
    srv = ad.create_daemon_server(
        bind_host="127.0.0.1",
        port=0,
        cfg_path=awnix_cfg,
        apply_executor=lambda _cfg, _req: None,
        start_watcher=False,
        initial_apply=False,
    )
    t_srv = threading.Thread(target=srv["server"].serve_forever, daemon=True)
    t_srv.start()
    try:
        base = f"http://127.0.0.1:{srv['port']}"
        with urllib.request.urlopen(f"{base}/tiers", timeout=3) as resp:
            assert resp.status == 200
            tiers_doc = json.loads(resp.read().decode("utf-8"))
        assert tiers_doc["ok"] is True
        assert tiers_doc["order"] == ["hearth", "aitheros", "uprizeos", "fairies"]
        assert tiers_doc["active"] == "uprizeos"
        assert len(tiers_doc["tiers"]) == 4

        # Theme patch via POST /config must also synchronize top-level accent (no desktop.json drift)
        r_cfg = _post_json(
            f"{base}/config",
            {
                "ui_shell": "fairies",
                "ui_mode": "fairies",
                "theme": {"preset": "fairies", "accent": "#e8b04a"},
                "skip_reload": True,
            },
        )
        assert r_cfg["ok"] is True
        assert r_cfg["config"]["accent"].lower() == "#e8b04a"
    finally:
        srv["shutdown"]()


def test_hearth_dual_plane_uprize_route_and_fleet_checkin_registration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    hd = _load_mod("hd_dual_plane_test", LINUX_DIR / "awnix-hearth-desktop")
    cluster = hd.build_fairies_cluster_payload(home=tmp_path)
    assert cluster["ok"] is True
    assert "control_plane" in cluster
    assert "planes" in cluster and "control_plane" in cluster["planes"] and "compute_plane" in cluster["planes"]

    # Zero-jargon tier scoping in hearth-web/index.html + calm Operator HUD for AitherOS
    idx_html = (LINUX_DIR / "hearth-web" / "index.html").read_text(encoding="utf-8")
    assert 'id="homeos-starter-bar"' in idx_html
    assert 'id="aitheros-operator-hud"' in idx_html
    assert 'id="fairies-plane-control"' in idx_html
    assert 'data-tier-scope="pro-only"' in idx_html
    assert 'data-tier-scope="hearth-only"' in idx_html
    assert 'data-tier-scope="fairies-only"' in idx_html

    # UprizeOS /api/backends/route handler returns structured routing response
    up = _load_mod("up_route_test", UPRIZE_DESKTOP)
    code, route_doc = up.platform_route("GET", "/api/backends/route", {"task_class": ["actionbar_intent"], "os_tier": ["uprizeos"]}, {})
    assert code == 200
    assert route_doc["ok"] is True
    assert route_doc["os_tier"] == "uprizeos"

    # Fleet checkin registers all new Phase 2 modules & shell-contract JSONs
    fc = _load_mod("fc_phase2_manifest_test", LINUX_DIR / "awnix-fleet-checkin")
    for mod_name in ("awnix_tier_profiles.py", "awnix_model_router.py", "awnix_context_envelope.py", "awnix_os_control.py"):
        assert mod_name in fc.BIN_FILES, f"{mod_name} must be registered in awnix-fleet-checkin BIN_FILES"
    plan = fc._collect_artifact_plan(source_linux_dir=LINUX_DIR, home=tmp_path, top_bar_mode="single")
    rel_labels = {entry[4] for entry in plan}
    assert "shell-contract/tier-profiles.json" in rel_labels
    assert "shell-contract/shell-contract.json" in rel_labels
    unit_names = [u for (u, _) in fc.ACTIVE_UNIT_RESTART_TRIGGERS]
    assert len(unit_names) == len(set(unit_names)), "Duplicate unit key in ACTIVE_UNIT_RESTART_TRIGGERS"
    triggers = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    for unit_k in ("awnix-fairy-voice.service", "awnix-voice-remote.service"):
        assert {"awnix_os_control.py", "awnix_model_router.py", "awnix_tier_profiles.py", "shell-contract"} <= set(triggers[unit_k])
    assert "awnix_hello_sync.py" in triggers["awnix-fairy-voice.service"]
