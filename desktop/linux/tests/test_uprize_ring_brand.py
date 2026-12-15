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


def test_apply_ui_shell_uprizeos_transforms_entire_os_theme_without_forcing_browser_app():
    mod = _load("aither_desktop_uprize_full_os_test", DESKTOP_BIN)
    cc_mod = _load("awnix_cc_uprize_test", ROOT / "awnix-control-center")
    sm_mod = _load("awnix_sm_uprize_test", ROOT / "awnix-shell-mode")
    pal_mod = _load("awnix_pal_uprize_test", ROOT / "awnix-palette")

    with tempfile.TemporaryDirectory(prefix="awnix-uprize-full-os-") as td:
        home = Path(td)
        cfg_p = home / ".config/awnix/desktop.json"
        tdir = home / ".config/awnix/theme"
        wdir = home / ".config/waybar"
        cfg_p.parent.mkdir(parents=True)
        cfg_p.write_text(json.dumps({"schema": 1, "top_bar_mode": "single", "layout_mode": "command"}), encoding="utf-8")

        # Switch whole OS to UprizeOS
        res = mod.apply_ui_shell(
            "uprizeos",
            open_surface=False,
            cfg_path=cfg_p,
            waybar_dir=wdir,
            theme_dir=tdir,
            src_dir=ROOT,
            home=home,
            live=False,
        )
        assert res["ok"] is True
        assert res["ui_shell"] == "uprizeos"
        assert res["brand"] == "UprizeOS"
        assert res["accent"] == "#10b981"

        # Verify ALL OS theme layers transformed to UprizeOS emerald/orange Obsidian
        assert (tdir / "current").read_text(encoding="utf-8").strip() == "uprizeos"
        assert "#10b981" in (tdir / "waybar.css").read_text(encoding="utf-8")
        assert "#10b981" in (home / ".config/gtk-3.0/gtk.css").read_text(encoding="utf-8")
        assert "#10b981" in (home / ".config/gtk-4.0/gtk.css").read_text(encoding="utf-8")
        assert "10b981" in (tdir / "hyprland.conf").read_text(encoding="utf-8")
        hypr_dropin = (home / ".config/hypr/conf.d/99-awnix-theme.conf").read_text(encoding="utf-8")
        assert "rgba(10b981ee) rgba(f97316ee) 45deg" in hypr_dropin
        assert "border_size = 2" in hypr_dropin
        assert "rounding = 12" in hypr_dropin
        assert "10b981" in (tdir / "foot.ini").read_text(encoding="utf-8")
        assert "#10b981" in (tdir / "mako.conf").read_text(encoding="utf-8")
        assert "ring-color=10b981" in (tdir / "swaylock.conf").read_text(encoding="utf-8")
        wp_bytes = (tdir / "wallpaper.png").read_bytes()
        assert wp_bytes[:8] == b"\x89PNG\r\n\x1a\n" and len(wp_bytes) > 1024

        wb_cfg = json.loads((wdir / "config.jsonc").read_text(encoding="utf-8"))
        assert wb_cfg["custom/menu"]["format"] == "▲ UprizeOS"

        live_dg = json.loads((tdir / "darkglass-live.json").read_text(encoding="utf-8"))
        assert live_dg["ui_shell"] == "uprizeos"
        assert live_dg["kicker_brand"] == "UPRIZEOS"
        assert live_dg["accent"] == "#10b981"

        # Downstream GTK4 surfaces automatically inherit UprizeOS emerald & brand
        cc_th = cc_mod.resolve_theme_and_brand(home=home)
        assert cc_th["accent"].upper() == "#10B981"
        assert "UPRIZEOS" in cc_th["kicker"]

        sm_th = sm_mod._resolve_darkglass_tokens(home=home)
        assert sm_th["accent"].upper() == "#10B981"
        assert sm_th["kicker_brand"] == "UPRIZEOS"

        pal_th = pal_mod.read_theme_palette(home=home)
        assert pal_th["accent"].upper() == "#10B981"
        assert pal_th["kicker_brand"] == "UPRIZEOS"

        # Switch back to AitherOS -> restores full cyan OS theme & Waybar
        res_back = mod.apply_ui_shell(
            "aitheros",
            open_surface=False,
            cfg_path=cfg_p,
            waybar_dir=wdir,
            theme_dir=tdir,
            src_dir=ROOT,
            home=home,
            live=False,
        )
        assert res_back["ok"] is True
        assert res_back["ui_shell"] == "aitheros"
        assert (tdir / "current").read_text(encoding="utf-8").strip() == "aitherium-obsidian"
        assert "#00e5ff" in (tdir / "waybar.css").read_text(encoding="utf-8")
        assert "#00e5ff" in (home / ".config/gtk-4.0/gtk.css").read_text(encoding="utf-8")
        hypr_dropin_back = (home / ".config/hypr/conf.d/99-awnix-theme.conf").read_text(encoding="utf-8")
        assert "rgba(00e5ffee)" in hypr_dropin_back
        assert "border_size = 1" in hypr_dropin_back
        live_back = json.loads((tdir / "darkglass-live.json").read_text(encoding="utf-8"))
        assert live_back["kicker_brand"] == "AITHERIUM"
        assert (tdir / "wallpaper.png").read_bytes() != wp_bytes

        # All UprizeOS entrypoints BOTH switch the full OS theme AND open the UprizeOS Spatial Desktop UI
        assert "set-ui uprizeos --open" in (ROOT / "uprizeos.desktop").read_text(encoding="utf-8")
        assert "set-ui uprizeos --open" in (ROOT / "awnix-shell-mode").read_text(encoding="utf-8")
        assert "set-ui uprizeos --open" in (ROOT / "awnix-palette").read_text(encoding="utf-8")


def test_aitheros_keeps_classic_hotbar_by_default_and_activity_verbs_are_opt_in():
    ad = _load("aither_desktop_three_ui_test", DESKTOP_BIN)
    hb = _load("awnix_hotbar_three_ui_test", ROOT / "awnix-mmo-hotbar")

    with tempfile.TemporaryDirectory(prefix="awnix-three-ui-") as td:
        home = Path(td)
        cfg_p = home / ".config/awnix/desktop.json"
        tdir = home / ".config/awnix/theme"
        wdir = home / ".config/waybar"
        cfg_p.parent.mkdir(parents=True)
        cfg_p.write_text(json.dumps({"schema": 1, "ui_shell": "aitheros", "layout_mode": "command"}), encoding="utf-8")

        # 1. Classic AitherOS defaults to classic hotbar (NOT UprizeOS Activity Verbs!)
        assert hb._activity_verbs_allowed_in_current_shell(home=home) is False

        # 2. Explicit opt-in enables Activity Verbs on AitherOS hotbar, and toggling off restores classic
        res_on = ad.apply_activity_verbs_option(True, cfg_path=cfg_p, home=home, live=False)
        assert res_on["activity_verbs_in_aitheros"] is True
        assert hb._activity_verbs_allowed_in_current_shell(home=home) is True

        res_off = ad.apply_activity_verbs_option(False, cfg_path=cfg_p, home=home, live=False)
        assert res_off["activity_verbs_in_aitheros"] is False
        assert hb._activity_verbs_allowed_in_current_shell(home=home) is False

        # 3. Switching to UprizeOS enables Activity Verbs natively by default
        ad.apply_ui_shell("uprizeos", open_surface=False, cfg_path=cfg_p, waybar_dir=wdir, theme_dir=tdir, src_dir=ROOT, home=home, live=False)
        assert hb._activity_verbs_allowed_in_current_shell(home=home) is True

        # 4. Switching back to AitherOS restores Classic AitherOS (Activity Verbs OFF unless opted in)
        ad.apply_ui_shell("aitheros", open_surface=False, cfg_path=cfg_p, waybar_dir=wdir, theme_dir=tdir, src_dir=ROOT, home=home, live=False)
        assert hb._activity_verbs_allowed_in_current_shell(home=home) is False

        # 5. Zen Mode strips all rails/hotbar/canvas cleanly without corrupting ui_shell
        z = ad.apply_layout_command("zen", cfg_path=cfg_p, waybar_dir=wdir, theme_dir=tdir, src_dir=ROOT, live=False)
        assert z["zen"] is True
        saved = json.loads(cfg_p.read_text(encoding="utf-8"))
        assert saved["ui_shell"] == "aitheros"
        assert saved["modules"]["mmo_hotbar"] is False
        assert saved["modules"]["left_rail"] is False
        assert saved["modules"]["canvas"] is False

