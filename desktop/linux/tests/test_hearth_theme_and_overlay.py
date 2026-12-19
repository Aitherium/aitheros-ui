"""Comprehensive tests for the Aither Hearth (Family Seed) desktop theme and AitherOS Living Overlay."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent

AITHER_DESKTOP = LINUX_DIR / "aither-desktop"
HEARTH_DESKTOP = LINUX_DIR / "awnix-hearth-desktop"
HEARTH_SERVICE = LINUX_DIR / "awnix-hearth-desktop.service"
HEARTH_ENTRY = LINUX_DIR / "hearthos.desktop"
OS_OVERLAY = LINUX_DIR / "awnix-os-overlay"
OS_OVERLAY_SERVICE = LINUX_DIR / "awnix-os-overlay.service"
OS_OVERLAY_ENTRY = LINUX_DIR / "aitheros-overlay.desktop"
THEME_STUDIO = LINUX_DIR / "awnix-theme-studio"
SHELL_MODE = LINUX_DIR / "awnix-shell-mode"
CONTROL_CENTER = LINUX_DIR / "awnix-control-center"
PALETTE = LINUX_DIR / "awnix-palette"
FLEET_CHECKIN = LINUX_DIR / "awnix-fleet-checkin"
CORE_APPS_CONF = LINUX_DIR / "hypr-conf.d" / "89-awnix-core-apps.conf"
UNIFIED_SHELL_CONF = REPO_ROOT / "packages" / "awkit-shell" / "linux" / "70-awkit-unified-shell.conf"
PRESETS_JSON = REPO_ROOT / "tokens" / "presets.json"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_hearth_presets_and_theme_studio_aliases():
    presets = json.loads(PRESETS_JSON.read_text(encoding="utf-8"))
    assert "hearth" in presets["presets"]
    assert presets["presets"]["hearth"]["accent"].lower() == "#f4a261"
    assert presets["presets"]["hearth"]["accentSecondary"].lower() == "#e07a5f"
    # Distinct per-mode accents: Hearth warm amber != UprizeOS emerald != AitherOS cyan
    assert presets["presets"]["hearth"]["accent"].lower() != presets["presets"]["uprizeos"]["accent"].lower()
    assert presets["presets"]["hearth"]["accent"].lower() != presets["presets"]["obsidian"]["accent"].lower()

    studio = _load_mod("awnix_theme_studio_hearth", THEME_STUDIO)
    tmap = studio.get_theme_map()
    assert "hearth" in tmap
    assert tmap["hearth"]["name"] == "Aither Hearth (Family)"
    for alias in ("hearth", "aither-hearth", "hearth-family", "family", "seed"):
        assert studio.resolve_theme_id(alias) == "hearth"


def test_aither_desktop_hearth_side_by_side_switching(tmp_path: Path):
    ad = _load_mod("aither_desktop_hearth", AITHER_DESKTOP)
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    wb_dir = tmp_path / ".config" / "waybar"
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    (tmp_path / ".config" / "hypr" / "conf.d").mkdir(parents=True)
    (tmp_path / ".config" / "swaylock").mkdir(parents=True)
    (tmp_path / ".config" / "Desk").mkdir(parents=True)
    (tmp_path / ".aither").mkdir(parents=True)

    # 1. Switch to Hearth (Family)
    res_h = ad.apply_ui_shell(
        "hearth",
        open_surface=False,
        cfg_path=cfg_p,
        waybar_dir=wb_dir,
        theme_dir=th_dir,
        src_dir=LINUX_DIR,
        home=tmp_path,
        live=False,
    )
    assert res_h["ok"] is True
    assert res_h["ui_shell"] == "hearth"
    assert res_h["theme_preset"] == "hearth"
    assert res_h["brand"] == "Hearth"
    assert res_h["accent"].lower() == "#f4a261"

    live_dg = json.loads((th_dir / "darkglass-live.json").read_text(encoding="utf-8"))
    assert live_dg["ui_shell"] == "hearth"
    assert live_dg["kicker_brand"] == "HEARTH"
    assert live_dg["kicker_glyph"] == "✿"

    hypr_ov = (tmp_path / ".config" / "hypr" / "conf.d" / "99-awnix-theme.conf").read_text(encoding="utf-8")
    assert "rounding = 14" in hypr_ov
    assert "gaps_in = 8" in hypr_ov
    assert "border_size = 1" in hypr_ov
    assert "f4a261" in hypr_ov

    wb_cfg = json.loads((wb_dir / "config.jsonc").read_text(encoding="utf-8"))
    assert wb_cfg["custom/menu"]["format"] == "✿ Hearth"

    # Full-screen OLED Hearth chrome: transparent borderless Waybar + enterprise rails/hotbar hidden
    wb_css = (th_dir / "waybar.css").read_text(encoding="utf-8")
    assert "background: transparent;" in wb_css
    assert "border-bottom: none;" in wb_css
    d_cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    assert d_cfg["modules"]["mmo_hotbar"] is False
    assert d_cfg["modules"]["left_rail"] is False
    assert d_cfg["modules"]["right_rail"] is False
    assert d_cfg["modules"]["bottom_dock"] is False
    assert d_cfg["modules"]["canvas"] is True

    # Procedural Hearth wallpaper is a valid PNG
    png = ad.render_theme_wallpaper_png({"preset": "hearth", **ad.LEGACY_PRESETS["hearth"]}, width=160, height=100)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"

    # 2. Switch cleanly to UprizeOS and back to AitherOS Classic and Zen Mode
    res_u = ad.apply_ui_shell("uprizeos", open_surface=False, cfg_path=cfg_p, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, home=tmp_path, live=False)
    assert res_u["ui_shell"] == "uprizeos"
    res_a = ad.apply_ui_shell("aitheros", open_surface=False, cfg_path=cfg_p, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, home=tmp_path, live=False)
    assert res_a["ui_shell"] == "aitheros"
    d_cfg_a = json.loads(cfg_p.read_text(encoding="utf-8"))
    assert d_cfg_a["modules"]["mmo_hotbar"] is True
    assert d_cfg_a["modules"]["left_rail"] is True
    res_z = ad.apply_layout_command("zen", cfg_path=cfg_p, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=False)
    assert res_z["zen"] is True


def test_hearth_seed_desktop_growth_and_actions(tmp_path: Path):
    hd = _load_mod("awnix_hearth_desktop_mod", HEARTH_DESKTOP)
    st_path = tmp_path / "hearth-seed.json"

    # Pure empty seed by default ("An empty canvas. Nothing here until you ask.")
    init = hd.load_seed_state(st_path)
    assert init["cards"] == []
    assert init["scene"] == "seed"

    card, after = hd.grow_seed_card("a family meal planner for weeknights", st_path)
    assert card["kind"] == "tiles"
    assert after["scene"] == "cards"
    assert any(c["id"] == card["id"] for c in after["cards"])

    # Removing the final card returns cleanly to the empty seed state
    after_rm = hd.remove_seed_card(card["id"], st_path)
    assert after_rm["cards"] == []
    assert after_rm["scene"] == "seed"

    # Explicit starter family spaces planting works on demand
    planted = hd.plant_starter_cards(st_path)
    assert len(planted["cards"]) == 6
    assert {c["title"] for c in planted["cards"]} >= {"Recipes", "Invoices", "Study planner", "Budget", "Journal", "Workouts"}

    assert hd.resolve_hearth_action("a2ui.spawn", {"prompt": "family chores"}, home=tmp_path) is not None
    assert hd.resolve_hearth_action("shell.switch", {"target": "aitheros"}, home=tmp_path)[-2:] == ["aitheros", "--open"]
    assert hd.resolve_hearth_action("shell.switch", {"target": "zen"}, home=tmp_path)[-2:] == ["set-layout", "zen"]
    assert hd.resolve_hearth_action("overlay.toggle", {}, home=tmp_path)[-2:] == ["overlay", "toggle"]

    r = subprocess.run([sys.executable, str(HEARTH_DESKTOP), "--self-test"], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


def test_os_overlay_and_web_hologram_dnd_opt_in(tmp_path: Path):
    ov = _load_mod("awnix_os_overlay_mod", OS_OVERLAY)
    ad = _load_mod("aither_desktop_ov_test", AITHER_DESKTOP)

    # Default converge keeps doNotDisturb=True
    desk_dir = tmp_path / ".config" / "Desk"
    desk_dir.mkdir(parents=True)
    cast_p = desk_dir / "cast.json"
    cast_p.write_text(json.dumps({"overlay": {"doNotDisturb": False}}), encoding="utf-8")
    ad.converge_desk_headless_config(home=tmp_path)
    assert json.loads(cast_p.read_text(encoding="utf-8"))["overlay"]["doNotDisturb"] is True

    # Explicit user `overlay web` unlocks doNotDisturb=False and persists allow_web_overlay=True
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    res = ad.apply_overlay_command("web", cfg_path=cfg_p, home=tmp_path, live=False)
    assert res["ok"] is True and res["allow_web_overlay"] is True
    assert json.loads(cast_p.read_text(encoding="utf-8"))["overlay"]["doNotDisturb"] is False
    # Re-converging respects allow_web_overlay=True
    ad.converge_desk_headless_config(home=tmp_path)
    assert json.loads(cast_p.read_text(encoding="utf-8"))["overlay"]["doNotDisturb"] is False

    # Overlay theme loading & actions + Desk/sidepanel filtering
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    th_dir.mkdir(parents=True)
    (th_dir / "darkglass-live.json").write_text(json.dumps({"ui_shell": "hearth", "accent": "#f4a261", "kicker_brand": "HEARTH"}), encoding="utf-8")
    loaded = ov.load_active_overlay_theme(home=tmp_path)
    assert loaded["ui_shell"] == "hearth"
    assert loaded["kicker_glyph"] == "✿"
    assert ov._is_overlay_or_chrome_window({"class": "Desk", "initialTitle": "AitherOS Aitheros Online", "title": "AitherOS — AI that runs on hardware you own"}) is True
    assert ov._is_overlay_or_chrome_window({"class": "Desk", "title": "Needs you"}) is True
    assert ov._is_overlay_or_chrome_window({"class": "chrome-127.0.0.1__copilot_sidepanel.html-Default", "title": "awconnect"}) is True
    assert ov._is_overlay_or_chrome_window({"class": "antigravity", "title": "My Workspace"}) is False
    # Duplicate Electron Desk "Needs you" pill must be muted on awnix so it never overlaps Waybar top-right
    assert "title:^(Needs you)$" in (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert '"Needs you"' in AITHER_DESKTOP.read_text(encoding="utf-8")
    assert ov.resolve_overlay_action("web.overlay", home=tmp_path)[-2:] == ["overlay", "web"]
    assert ov.resolve_overlay_action("shell.switch", {"target": "hearth"}, home=tmp_path)[-2:] == ["hearth", "--open"]

    r = subprocess.run([sys.executable, str(OS_OVERLAY), "--self-test"], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


def test_theme_studio_writes_hypr_dropin_and_clears_green_lockin(tmp_path: Path):
    studio = _load_mod("awnix_theme_studio_dropin", THEME_STUDIO)
    (tmp_path / ".config" / "hypr" / "conf.d").mkdir(parents=True)
    (tmp_path / ".config" / "awnix" / "theme").mkdir(parents=True)
    (tmp_path / ".config" / "Desk").mkdir(parents=True)
    (tmp_path / ".aither").mkdir(parents=True)
    res = studio.apply_theme("tokyo-night", home=tmp_path, rt_dir=tmp_path, live_reload=False, async_bg=False)
    assert res["ok"] is True
    dropin = (tmp_path / ".config" / "hypr" / "conf.d" / "99-awnix-theme.conf").read_text(encoding="utf-8")
    assert "7aa2f7" in dropin
    assert "52e5a8" not in dropin
    assert "border_size = 1" in dropin


def test_ui_wiring_hypr_rules_fleet_checkin_and_hygiene():
    for p in (HEARTH_DESKTOP, HEARTH_SERVICE, HEARTH_ENTRY, OS_OVERLAY, OS_OVERLAY_SERVICE, OS_OVERLAY_ENTRY):
        assert p.is_file(), f"Missing {p}"
        txt = p.read_text(encoding="utf-8")
        assert "/home/wzns" not in txt
        assert "/run/user/1000" not in txt
        assert "Aether" not in txt

    for py_surface in (HEARTH_DESKTOP, OS_OVERLAY):
        src = py_surface.read_text(encoding="utf-8")
        assert "libgtk4-layer-shell" in src
        assert "EventSequenceState.CLAIMED" not in src

    assert "set-ui hearth --open" in SHELL_MODE.read_text(encoding="utf-8")
    assert "overlay toggle" in SHELL_MODE.read_text(encoding="utf-8")
    assert '"✿ Hearth"' in CONTROL_CENTER.read_text(encoding="utf-8")
    assert '"overlay", "toggle"' in CONTROL_CENTER.read_text(encoding="utf-8")
    assert "hearth-desktop" in PALETTE.read_text(encoding="utf-8")
    assert "awnix-hearth-desktop" in FLEET_CHECKIN.read_text(encoding="utf-8")
    assert "awnix-os-overlay" in FLEET_CHECKIN.read_text(encoding="utf-8")
    assert "Aitheros Online" in CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "initialTitle:^(.*Aitheros Online.*)$" in CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "move 0 0" in CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "aither-desktop overlay toggle" in CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "Aitheros Online" in UNIFIED_SHELL_CONF.read_text(encoding="utf-8")
    assert "initialTitle:^(.*Aitheros Online.*)$" in UNIFIED_SHELL_CONF.read_text(encoding="utf-8")
