"""Unit tests for tenant-aware desktop branding (GargBot / tnt_garg vs default AitherOS)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESKTOP_BIN = ROOT / "aither-desktop"
SHELL_BIN = ROOT / "awnix-shell-mode"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_gargbot_canonical_palette_and_brand_artifacts():
    mod = _load("aither_desktop_brand_test", DESKTOP_BIN)
    garg = mod.PRESETS["gargbot"]
    assert garg["accent"] == "#f4b740"
    assert garg["accent_alt"] == "#3b82f6"
    assert garg["bg_deep"] == "#0d1117"

    with tempfile.TemporaryDirectory(prefix="awnix-garg-brand-") as td:
        home = Path(td)
        brand_dir = home / ".local/share/awnix/brand/garg"
        brand_dir.mkdir(parents=True)
        wp_src = brand_dir / "wallpaper.png"
        wp_src.write_bytes(b"\x89PNG\r\n\x1a\nGARGBOT_WALLPAPER_BYTES")
        (brand_dir / "garg-logo.svg").write_text("<svg></svg>", encoding="utf-8")

        cfg = {
            "schema": 1,
            "brand": "GargBot",
            "tenant": "tnt_garg",
            "theme": "gargbot",
            "top_bar_mode": "single",
        }
        binfo = mod.resolve_brand_info(cfg, home=home)
        assert binfo["is_branded"] is True
        assert binfo["brand"] == "GargBot"
        assert binfo["slug"] == "garg"
        assert binfo["portal_url"] == "https://garg.aitherium.com"
        assert binfo["wallpaper_path"] == str(wp_src)

        tdir = home / ".config/awnix/theme"
        wdir = home / ".config/waybar"
        theme = mod.resolve_theme_dict(cfg)
        mod.apply_theme(theme, sync_live_file=True, reload_waybar=False, theme_dir=tdir, brand_info=binfo, home=home)

        assert (tdir / "current").read_text(encoding="utf-8").strip() == "gargbot"
        assert (tdir / "wallpaper.png").read_bytes() == wp_src.read_bytes()
        swaylock = (tdir / "swaylock.conf").read_text(encoding="utf-8")
        assert "ring-color=f4b740" in swaylock
        assert "key-hl-color=3b82f6" in swaylock
        assert (home / ".config/swaylock/config").read_text(encoding="utf-8") == swaylock
        hypr = (tdir / "hyprland.conf").read_text(encoding="utf-8")
        assert "rgb(f4b740) rgb(3b82f6)" in hypr
        wb_css = (tdir / "waybar.css").read_text(encoding="utf-8")
        assert "#f4b740" in wb_css
        dg_aither = json.loads((home / ".aither/darkglass-theme.json").read_text(encoding="utf-8"))
        assert dg_aither["preset"] == "gargbot"
        assert dg_aither["accent_primary"] == "#f4b740"
        dg_desk = json.loads((home / ".config/Desk/theme.json").read_text(encoding="utf-8"))
        assert dg_desk["preset"] == "gargbot"

        # Waybar config branding replaces Fedora icon with GargBot badge
        dst = mod.sync_waybar_config("single", waybar_dir=wdir, src_dir=ROOT, brand_info=binfo)
        assert dst is not None
        wb_cfg = json.loads(dst.read_text(encoding="utf-8"))
        assert wb_cfg["custom/menu"]["format"] == "◈ GargBot"
        assert "GargBot Launcher" in wb_cfg["custom/menu"]["tooltip-format"]
        assert "AitherStrata" not in wb_cfg["custom/files"]["tooltip-format"]

        # Unbranded default stays AitherOS untouched
        default_binfo = mod.resolve_brand_info({"theme": "aitherium-obsidian"}, home=home)
        assert default_binfo["is_branded"] is False


def test_shell_mode_brand_profile_and_css_override():
    mod = _load("awnix_shell_brand_test", SHELL_BIN)
    with tempfile.TemporaryDirectory(prefix="awnix-shell-brand-") as td:
        home = Path(td)
        cfg_p = home / ".config/awnix/desktop.json"
        cfg_p.parent.mkdir(parents=True)
        brand_dir = home / ".local/share/awnix/brand/garg"
        brand_dir.mkdir(parents=True)
        logo = brand_dir / "logo-card.png"
        logo.write_bytes(b"\x89PNG\r\n\x1a\nLOGO")

        # Default unbranded
        prof0 = mod.load_brand_profile(cfg_path=cfg_p, home=home)
        assert prof0["is_branded"] is False
        assert prof0["name"] == "Aither"
        assert mod.render_brand_css_override(prof0) == b""

        # GargBot branded
        cfg_p.write_text(json.dumps({"brand": "GargBot", "tenant": "tnt_garg", "theme": "gargbot"}), encoding="utf-8")
        prof1 = mod.load_brand_profile(cfg_path=cfg_p, home=home)
        assert prof1["is_branded"] is True
        assert prof1["name"] == "GargBot"
        assert prof1["subtitle"] == "Garg Consulting"
        assert prof1["accent"] == "#F4B740"
        assert prof1["portal_url"] == "https://garg.aitherium.com"
        assert prof1["avatar_path"] == str(logo)
        css = mod.render_brand_css_override(prof1).decode("utf-8")
        assert "#F4B740" in css
        assert "#0D1117" in css
