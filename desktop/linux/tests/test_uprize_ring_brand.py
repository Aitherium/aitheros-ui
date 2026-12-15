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


def test_awdive_shared_across_all_three_uis_and_fleet_checkin():
    # 1. Both waybar.jsonc (AitherOS/UprizeOS Command) and waybar-unified.jsonc (Zen Mode) expose custom/awdive identically
    for fname in ("waybar.jsonc", "waybar-unified.jsonc"):
        wb = json.loads((ROOT / fname).read_text(encoding="utf-8"))
        assert "custom/awdive" in wb["modules-right"], f"{fname} missing custom/awdive"
        mod_cfg = wb["custom/awdive"]
        assert "awdive-pill" in mod_cfg["exec"]
        assert "awdive-toggle" in mod_cfg["on-click"]
        assert "awdive-guide" in mod_cfg["on-click-right"]
        assert "awdive-voice" in mod_cfg["on-click-middle"]

    # 2. awnix-shell-mode awdive_pill_payload renders all live states cleanly
    sm = _load("awnix_shell_mode_awdive_test", ROOT / "awnix-shell-mode")
    assert sm.awdive_pill_payload(status_data=None, port=1)["class"] == "offline"
    idle = sm.awdive_pill_payload(status_data={"ok": True, "active": False, "os_brand": "Zen Mode", "privacy_mask": True})
    assert idle["class"] == "ready" and "Dive" in idle["text"]
    drv = sm.awdive_pill_payload(status_data={"ok": True, "active": True, "mode": "drive", "step": 3, "os_brand": "UprizeOS"})
    assert drv["class"] == "driving" and "3" in drv["text"]
    gd = sm.awdive_pill_payload(status_data={"ok": True, "active": True, "mode": "guide", "step": 2, "os_brand": "AitherOS"})
    assert gd["class"] == "guiding" and "Guide" in gd["text"]
    psd = sm.awdive_pill_payload(status_data={"ok": True, "active": True, "paused_takeover": True})
    assert psd["class"] == "paused"

    # 3. awnix-keyhud classifies awdive bindings under AI & Voice with clean descriptions
    kh = _load("awnix_keyhud_awdive_test", ROOT / "awnix-keyhud")
    assert kh.classify_plane("exec", "$HOME/.local/bin/awdive toggle") == "AI & Voice"
    assert "awdive" in kh.smart_human_fallback("exec", "$HOME/.local/bin/awdive guide").lower()

    # 4. Workspace menu & Control Center both surface shared awdive controls
    assert "SCREEN AGENT · AWDIVE" in (ROOT / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "REAL-TIME SCREEN AGENT · AWDIVE" in (ROOT / "awnix-control-center").read_text(encoding="utf-8")

    # 5. Zen Mode in aither-desktop never stops awdive.service and syncs awdive theme
    ad_src = (ROOT / "aither-desktop").read_text(encoding="utf-8")
    assert "def _sync_awdive_theme" in ad_src
    assert '"awdive.service"' not in ad_src.split("def apply_layout_command")[1].split("def _is_customer_hidden_game_entry")[0]

    # 6. awnix-fleet-checkin sync_awdive installs package, binary, unit, Hyprland drop-in & desktop entry idempotently
    fc = _load("awnix_fleet_checkin_awdive_test", ROOT / "awnix-fleet-checkin")
    with tempfile.TemporaryDirectory(prefix="awnix-awdive-sync-") as td:
        fake_repo = Path(td) / "awdive-src"
        (fake_repo / "awdive").mkdir(parents=True)
        (fake_repo / "bin").mkdir(parents=True)
        (fake_repo / "systemd").mkdir(parents=True)
        (fake_repo / "hyprland").mkdir(parents=True)
        (fake_repo / "desktop").mkdir(parents=True)
        (fake_repo / "awdive" / "__init__.py").write_text('__version__ = "1.1.1"\n', encoding="utf-8")
        (fake_repo / "awdive" / "config.py").write_text("HTTP_PORT = 9452\n", encoding="utf-8")
        (fake_repo / "bin" / "awdive").write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
        (fake_repo / "systemd" / "awdive.service").write_text("[Unit]\nDescription=awdive\n", encoding="utf-8")
        (fake_repo / "hyprland" / "75-awdive.conf").write_text("bind = CTRL, space, exec, $HOME/.local/bin/awdive toggle\n", encoding="utf-8")
        (fake_repo / "desktop" / "awdive.desktop").write_text("[Desktop Entry]\nName=awdive\n", encoding="utf-8")

        fake_home = Path(td) / "home"
        r1 = fc.sync_awdive(fake_home, dry_run=False, repo_dir=fake_repo)
        assert r1["status"] == "converged"
        assert (fake_home / ".local/bin/awdive").is_file()
        assert (fake_home / ".local/bin/aitherdive").is_symlink()
        assert (fake_home / ".local/lib/awdive/config.py").is_file()
        assert (fake_home / ".config/systemd/user/awdive.service").is_file()
        assert (fake_home / ".config/hypr/conf.d/75-awdive.conf").is_file()
        assert (fake_home / ".local/share/applications/awdive.desktop").is_file()

        # Idempotent second run changes nothing
        r2 = fc.sync_awdive(fake_home, dry_run=False, repo_dir=fake_repo)
        assert r2["status"] == "up_to_date"
        assert r2["changed"] == []


def test_gtk3_portal_dark_glass_and_composed_aw_spine():
    ad = _load("aither_desktop_gtk_dark_test", DESKTOP_BIN)
    gtk4_css = ad.render_gtk_css(ad.PRESETS["uprizeos"])
    gtk3_css = ad.render_gtk3_portal_css(ad.PRESETS["uprizeos"])
    # CRITICAL anti-black-screen guard: GTK4 CSS must NEVER style window.background (breaks transparent LayerShell overlays)
    assert "window.background" not in gtk4_css
    assert "filechooser" not in gtk4_css
    assert "window.background" not in gtk3_css
    for sel in ("filechooser", "placessidebar", "headerbar", "treeview.view", "button.suggested-action", "#10b981"):
        assert sel in gtk3_css, f"render_gtk3_portal_css missing {sel}"

    with tempfile.TemporaryDirectory(prefix="awnix-gtk-dark-") as td:
        h = Path(td)
        ad._sync_system_gtk_css(h, gtk4_css, gtk3_css_text=gtk3_css, is_light=False, live=False)
        for sub in ("gtk-3.0", "gtk-4.0"):
            ini = (h / ".config" / sub / "settings.ini").read_text(encoding="utf-8")
            assert "gtk-application-prefer-dark-theme=1" in ini
            assert "gtk-theme-name=Adwaita-dark" in ini
        assert "filechooser" in (h / ".config/gtk-3.0/gtk.css").read_text(encoding="utf-8")
        assert "window.background" not in (h / ".config/gtk-4.0/gtk.css").read_text(encoding="utf-8")
        assert "filechooser" not in (h / ".config/gtk-4.0/gtk.css").read_text(encoding="utf-8")

    env_conf = (ROOT / "environment.d" / "60-awnix.conf").read_text(encoding="utf-8")
    assert "GTK_THEME=Adwaita:dark" in env_conf
    assert "https://uprize.aitherium.com" in env_conf

    sm_src = (ROOT / "awnix-shell-mode").read_text(encoding="utf-8")
    for token in ("AW* LIVING OS SPINE", "awdive Screen Agent (:9452)", ">_ aither-tui", "Restart aw* Spine"):
        assert token in sm_src, f"awnix-shell-mode missing {token}"

    # Verify APPS 3/3 core_files points to the real awnix-strata-files binary (never broken awnix-files)
    arm_src = (ROOT / "awnix_activity_rings.py").read_text(encoding="utf-8")
    assert "awnix-files" not in arm_src
    assert "~/.local/bin/awnix-strata-files" in arm_src
    assert "foot --app-id=aither-tui" in arm_src
    assert "awdive-toggle" in arm_src



