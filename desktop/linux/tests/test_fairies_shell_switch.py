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
