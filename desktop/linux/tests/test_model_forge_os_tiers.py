"""Tests for Model Forge & 4-Tier OS desktop integration (launcher, Rolodex v30, Mission Control, fleet-checkin, OOBE)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_model_forge_desktop_and_launcher_hygiene() -> None:
    desk_path = LINUX_DIR / "model-forge.desktop"
    launcher_path = LINUX_DIR / "awnix-model-forge"
    assert desk_path.is_file()
    assert launcher_path.is_file()

    desk_text = desk_path.read_text(encoding="utf-8")
    assert "Exec=awnix-model-forge" in desk_text
    assert "StartupWMClass=awnix-app-model-forge" in desk_text
    assert "/home/wzns" not in desk_text
    assert "\r" not in desk_text

    launcher_text = launcher_path.read_text(encoding="utf-8")
    assert launcher_text.startswith("#!/usr/bin/env python3\n")
    assert "/home/wzns" not in launcher_text
    assert "\r" not in launcher_text

    mod = _load_script("awnix_model_forge_mod", launcher_path)
    assert mod.normalize_os_tier("UpRizeOS") == "upriseos"
    assert mod.normalize_os_tier("hearth") == "homeos"
    assert mod.normalize_os_tier("fairies") == "fairies"
    with pytest.raises(ValueError, match="Unknown OS tier"):
        mod.normalize_os_tier("bogus")


def test_launcher_writes_and_reads_os_tier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "os-tier.json"
    monkeypatch.setenv("AWSETTINGS_OS_TIER_FILE", str(cfg))
    mod = _load_script("awnix_model_forge_rw", LINUX_DIR / "awnix-model-forge")

    res = mod.write_os_tier("UpRizeOS")
    assert res["ok"] is True
    assert res["tier"] == "upriseos"
    assert cfg.is_file()
    assert json.loads(cfg.read_text(encoding="utf-8"))["tier"] == "upriseos"

    rd = mod.read_os_tier()
    assert rd["tier"] == "upriseos"


def test_rolodex_v30_registers_model_forge_and_preserves_garg_skinning() -> None:
    pal = _load_script("awnix_palette_mf", LINUX_DIR / "awnix-palette")
    assert pal.ROLODEX_SCHEMA_VERSION >= 30
    by_id = {item["id"]: item for item in pal.DEFAULT_AWNIX_ROLODEX}
    assert "model-forge" in by_id
    assert by_id["model-forge"]["target"] == "model-forge"

    # Platform tenant sees model-forge and darkmatters.
    plat = pal.migrate_rolodex_list(pal.DEFAULT_AWNIX_ROLODEX, version=29, customer_tenant=False)
    plat_ids = {item["id"] for item in plat}
    assert "model-forge" in plat_ids
    assert "darkmatters" in plat_ids

    # Customer tenant (tnt_garg) keeps model-forge while darkmatters & saga-studio stay stripped.
    cust = pal.migrate_rolodex_list(pal.DEFAULT_AWNIX_ROLODEX, version=29, customer_tenant=True)
    cust_ids = {item["id"] for item in cust}
    assert "model-forge" in cust_ids
    assert "darkmatters" not in cust_ids
    assert "saga-studio" not in cust_ids

    # Command resolution routes to awnix-model-forge or :9446/model-forge.
    cmd = pal.rolodex_cmd_for_item(by_id["model-forge"])
    assert "model-forge" in cmd


def test_mission_control_os_tier_api_and_html(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AWSETTINGS_OS_TIER_FILE", raising=False)
    mc = _load_script("awnix_mc_os_tier", LINUX_DIR / "awnix-mission-control-server")

    assert "4-Tier OS Escalation Ladder" in mc.MODEL_FORGE_HTML
    assert "/api/os-tier" in mc.MODEL_FORGE_HTML
    assert "/model-forge" in mc.HTML_PAGE

    st0 = mc._read_os_tier_state(home=tmp_path)
    assert st0["ok"] is True
    assert st0["tier"] == "aitheros"
    assert [t["id"] for t in st0["tiers"]] == ["homeos", "aitheros", "upriseos", "fairies"]

    st1 = mc._set_os_tier_state("UpRizeOS", home=tmp_path)
    assert st1["ok"] is True
    assert st1["previous_tier"] == "aitheros"
    assert st1["tier"] == "upriseos"
    assert (tmp_path / ".aither" / "os-tier.json").is_file()

    with pytest.raises(ValueError, match="Invalid OS tier"):
        mc._set_os_tier_state("invalid-tier", home=tmp_path)


def test_fleet_checkin_bin_files_and_os_tier_posture_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AWSETTINGS_OS_TIER_FILE", raising=False)
    fc = _load_script("awnix_fc_os_tier", LINUX_DIR / "awnix-fleet-checkin")
    assert "awnix-model-forge" in fc.BIN_FILES
    assert "awnix-fleet-checkin" in fc.BIN_FILES

    # Write ~/.aither/os-tier.json and ~/.config/awnix/os-tier-postures.yaml
    (tmp_path / ".aither").mkdir(parents=True)
    (tmp_path / ".aither" / "os-tier.json").write_text(
        json.dumps({"version": 1, "tier": "upriseos"}) + "\n", encoding="utf-8"
    )
    (tmp_path / ".config" / "awnix").mkdir(parents=True)
    postures = tmp_path / ".config" / "awnix" / "os-tier-postures.yaml"
    postures.write_text(
        'version: 1\n'
        'awseal_pubkey: "0805de8b51c7dc0af15c695d04076b775b4e6abe8e41e2ade4da667c0be7571c"\n'
        'tiers:\n'
        '  upriseos:\n'
        '    omni_bundle:\n'
        '      base_model_id: "AitherZeal-35B-v3-Omni"\n'
        '      base_gguf: "v3-omni/AitherZeal-35B-v3-Hadamard-Zipf.gguf"\n'
        '    default_lora_cartridges: [aithercore/uprizeos, tenant-company-brain]\n'
        '    aithermesh:\n'
        '      escalation_target: fairies\n',
        encoding="utf-8",
    )

    res = fc.check_os_tier_posture(
        tmp_path,
        {"approval_required": True, "ring": "prod"},
        postures_path=postures,
    )
    assert res["status"] == "ok"
    assert res["active_tier"] == "upriseos"
    assert res["omni_bundle"]["base_model_id"] == "AitherZeal-35B-v3-Omni"
    assert res["escalation_target"] == "fairies"
    assert res["approval_required"] is True


def test_oobe_persists_os_tier_cleanly(tmp_path: Path) -> None:
    oobe = _load_script("awnix_oobe_os_tier", LINUX_DIR / "awnix-oobe")
    oobe.apply_adaptation_profile(
        display_name="Tester",
        role="engineer",
        agent_mode="ondemand",
        vision_level="ondemand",
        layout_mode="command",
        starting_mode="uprizeos",
        cfg_dir=tmp_path,
        post_live=False,
        apply_layout=False,
    )
    tier_doc = json.loads((tmp_path / "os-tier.json").read_text(encoding="utf-8"))
    assert tier_doc["tier"] == "upriseos"
    desk_doc = json.loads((tmp_path / "desktop.json").read_text(encoding="utf-8"))
    assert desk_doc["os_tier"] == "upriseos"
