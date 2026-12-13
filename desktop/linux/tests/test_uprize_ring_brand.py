"""Unit tests for the 3-Ring OS Ladder: AitherOS (dev) -> UprizeOS (upstream/staging) -> GargBot (prod)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DESKTOP_BIN = ROOT / "aither-desktop"
TUI_BIN = ROOT / "aither-tui"
RADIAL_BIN = ROOT / "awnix-radial"
RINGS_MOD = ROOT / "awnix_activity_rings.py"
PRESETS_JSON = ROOT.parent.parent / "tokens/presets.json"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_three_ring_profiles_and_uprizeos_tokens():
    mod = _load("aither_desktop_uprize_test", DESKTOP_BIN)
    assert mod.RING_PROFILES["dev"]["brand"] == "AitherOS"
    assert mod.RING_PROFILES["dev"]["default_ui_mode"] == "power"
    assert mod.RING_PROFILES["staging"]["brand"] == "UprizeOS"
    assert mod.RING_PROFILES["staging"]["default_ui_mode"] == "activity"
    assert mod.RING_PROFILES["staging"]["theme"] == "uprizeos"
    assert mod.RING_PROFILES["prod"]["brand"] == "GargBot"
    assert mod.RING_PROFILES["prod"]["default_ui_mode"] == "zen"

    up = mod.PRESETS["uprizeos"]
    assert up["accent"] == "#10b981"
    assert up["accent_alt"] == "#f97316"
    assert up["bg_deep"] == "#080a0c"

    tokens = json.loads(PRESETS_JSON.read_text(encoding="utf-8"))
    assert tokens["presets"]["uprizeos"]["accent"] == "#10b981"
    assert tokens["presets"]["gargbot"]["accent"] == "#f4b740"


def test_uprizeos_brand_resolution_waybar_and_theme_artifacts():
    mod = _load("aither_desktop_uprize_brand_test", DESKTOP_BIN)
    with tempfile.TemporaryDirectory(prefix="awnix-uprize-") as td:
        home = Path(td)
        cfg = {
            "schema": 1,
            "brand": "UprizeOS",
            "tenant": "tnt_uprize",
            "theme": "uprizeos",
            "top_bar_mode": "single",
        }
        binfo = mod.resolve_brand_info(cfg, home=home)
        assert binfo["is_branded"] is True
        assert binfo["brand"] == "UprizeOS"
        assert binfo["slug"] == "uprize"
        assert binfo["subtitle"] == "Human-First Sovereign OS"
        assert binfo["accent"] == "#10b981"
        assert binfo["portal_url"] == "https://app.aitherium.com/uprize"

        tdir = home / ".config/awnix/theme"
        wdir = home / ".config/waybar"
        theme = mod.resolve_theme_dict(cfg)
        mod.apply_theme(theme, sync_live_file=True, reload_waybar=False, theme_dir=tdir, brand_info=binfo, home=home)

        assert (tdir / "current").read_text(encoding="utf-8").strip() == "uprizeos"
        assert "ring-color=10b981" in (tdir / "swaylock.conf").read_text(encoding="utf-8")
        assert "rgb(10b981) rgb(f97316)" in (tdir / "hyprland.conf").read_text(encoding="utf-8")
        assert "#10b981" in (tdir / "waybar.css").read_text(encoding="utf-8")

        dst = mod.sync_waybar_config("single", waybar_dir=wdir, src_dir=ROOT, brand_info=binfo)
        assert dst is not None
        wb_cfg = json.loads(dst.read_text(encoding="utf-8"))
        assert wb_cfg["custom/menu"]["format"] == "▲ UprizeOS"
        assert "UprizeOS Activity Launcher" in wb_cfg["custom/menu"]["tooltip-format"]

        # save_workspace_record round-trips UprizeOS cleanly
        rec = mod.save_workspace_record("UprizeOS", home=home)
        assert rec["slug"] == "uprize"
        assert rec["tenant_id"] == "tnt_uprize"
        assert rec["theme"] == "uprizeos"
        assert rec["accent"] == "#10b981"


def test_uprizeos_defaults_to_activity_radial_and_tui_skin():
    arm = _load("awnix_activity_rings_uprize_test", RINGS_MOD)
    rad = _load("awnix_radial_uprize_test", RADIAL_BIN)
    tui = _load("aither_tui_uprize_test", TUI_BIN)

    with tempfile.TemporaryDirectory(prefix="awnix-uprize-host-") as td:
        home = Path(td)
        # Default platform host -> AitherOS dev (Power radial)
        assert arm.is_uprize_host(home) is False
        assert rad.default_radial_mode(home) == "power"

        # Switch host to UprizeOS -> Activity radial + uprize TUI skin + customer game hygiene
        cfg_p = home / ".config/awnix/desktop.json"
        cfg_p.parent.mkdir(parents=True)
        cfg_p.write_text(json.dumps({"brand": "UprizeOS", "tenant": "tnt_uprize", "theme": "uprizeos"}), encoding="utf-8")

        assert arm.is_uprize_host(home) is True
        assert arm.is_customer_tenant(home) is True
        assert rad.default_radial_mode(home) == "activity"

        prof = tui.detect_tenant(home=home)
        assert prof["brand"] == "UprizeOS"
        assert prof["skin"] == "uprize"
        assert prof["ring"] == "staging"
