"""Unit tests for awnix-oobe (tenant skinning, adaptation profile, first-run gating)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path

OOBE_BIN = Path(__file__).resolve().parents[1] / "awnix-oobe"


def _load_oobe(name: str = "awnix_oobe_test"):
    loader = importlib.machinery.SourceFileLoader(name, str(OOBE_BIN))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_tenant_branding_garg_vs_aitherium(tmp_path: Path):
    mod = _load_oobe("oobe_brand")
    garg_cfg = tmp_path / "garg.json"
    garg_cfg.write_text(json.dumps({"tenant": "tnt_garg", "brand": "GargBot"}), encoding="utf-8")
    gb = mod.detect_tenant_brand(garg_cfg)
    assert gb["is_garg"] is True
    assert gb["accent"] == "#F4B740"
    assert "dark matter" not in json.dumps(gb).lower()

    aith_cfg = tmp_path / "aith.json"
    aith_cfg.write_text(json.dumps({"tenant": "tnt_aitherium", "brand": "AitherOS"}), encoding="utf-8")
    ab = mod.detect_tenant_brand(aith_cfg)
    assert ab["is_garg"] is False
    assert ab["brand"] == "AitherOS"


def test_apply_adaptation_profile_and_if_needed_gating(tmp_path: Path):
    mod = _load_oobe("oobe_apply")
    state_p = tmp_path / "oobe-state.json"
    assert mod.should_run_oobe(state_p) is True

    res = mod.apply_adaptation_profile(
        display_name="Jason Morse",
        role="operations",
        agent_mode="proactive",
        vision_level="screen",
        layout_mode="command",
        cfg_dir=tmp_path,
        post_live=False,
    )
    assert res["ok"] is True
    assert mod.should_run_oobe(state_p) is False

    prof = json.loads((tmp_path / "user-profile.json").read_text(encoding="utf-8"))
    assert prof["display_name"] == "Jason Morse"
    assert prof["role"] == "operations"
    assert prof["agent_mode"] == "proactive"

    vis = json.loads((tmp_path / "vision-sense.json").read_text(encoding="utf-8"))
    assert vis["enabled"] is True
    assert vis["screen_watch_enabled"] is True
    assert vis["camera_watch_enabled"] is False

    alerts = json.loads((tmp_path / "fairy-alerts.json").read_text(encoding="utf-8"))
    assert alerts["enabled"] is True
