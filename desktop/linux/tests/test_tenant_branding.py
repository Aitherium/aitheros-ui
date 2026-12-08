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


def test_customer_tenant_strips_dark_matters_and_saga_across_surfaces():
    desktop_mod = _load("aither_desktop_hygiene_test", DESKTOP_BIN)
    palette_mod = _load("awnix_palette_hygiene_test", ROOT / "awnix-palette")
    radial_mod = _load("awnix_radial_hygiene_test", ROOT / "awnix-radial")
    hotbar_mod = _load("awnix_hotbar_hygiene_test", ROOT / "awnix-mmo-hotbar")

    assert palette_mod.ROLODEX_SCHEMA_VERSION >= 8

    # Palette Rolodex: customer tenant strips darkmatters/saga-studio/world-studio-web; platform keeps them
    cust_items = palette_mod.migrate_rolodex_list(palette_mod.DEFAULT_AWNIX_ROLODEX, version=7, customer_tenant=True)
    cust_ids = {it["id"] for it in cust_items}
    assert "darkmatters" not in cust_ids
    assert "saga-studio" not in cust_ids
    assert "world-studio-web" not in cust_ids
    assert "aitherone" in cust_ids

    plat_items = palette_mod.migrate_rolodex_list(palette_mod.DEFAULT_AWNIX_ROLODEX, version=7, customer_tenant=False)
    assert any(it["id"] == "darkmatters" for it in plat_items)

    # Radial: customer tenant strips app-darkmatters and saga fairy
    c_fairies, c_tiers = radial_mod.filter_radial_for_tenant(
        radial_mod.SPIRIT_FAIRIES, radial_mod.RADIAL_TIERS, customer_tenant=True
    )
    assert all(sp["id"] != "saga" for sp in c_fairies)
    apps_tier = next(t for t in c_tiers if t["id"] == "apps")
    assert all(ch["id"] != "app-darkmatters" for ch in apps_tier["children"])

    # MMO Hotbar: replaces darkmatters and saga slots for customer tenants without hardcoding garg.aitherium.com
    s_dm = {"label": "DarkMatter", "cmd": "~/.local/bin/awnix-open-app https://aitherium.com/?app=darkmatters"}
    s_saga_acme = {"label": "Saga", "cmd": "~/.local/bin/awnix-open-app 'https://saga.aitherium.com/?view=creative&embed=1&host=os'"}
    s_saga_nourl = {"label": "Saga", "cmd": "~/.local/bin/awnix-open-app 'https://saga.aitherium.com/?view=creative&embed=1&host=os'"}
    assert hotbar_mod.sanitize_slot_for_tenant(s_dm, customer_tenant=True, portal_url="https://acme.aitherium.com") is True
    assert "darkmatter" not in s_dm["cmd"].lower()
    assert hotbar_mod.sanitize_slot_for_tenant(s_saga_acme, customer_tenant=True, portal_url="https://acme.aitherium.com") is True
    assert "acme.aitherium.com" in s_saga_acme["cmd"]
    assert "garg.aitherium.com" not in s_saga_acme["cmd"]
    assert hotbar_mod.sanitize_slot_for_tenant(s_saga_nourl, customer_tenant=True, portal_url="") is True
    assert s_saga_nourl["cmd"] == "/usr/bin/awdesk"
    assert "garg.aitherium.com" not in s_saga_nourl["cmd"]

    # aither-desktop apply_customer_tenant_hygiene scrubs existing files on disk (and never hardcodes garg.aitherium.com)
    with tempfile.TemporaryDirectory(prefix="awnix-acme-hygiene-") as td:
        home = Path(td)
        apps_dir = home / ".local/share/applications"
        apps_dir.mkdir(parents=True)
        (apps_dir / "dark-matters.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Dark Matters\nExec=awnix-open-app https://aitherium.com/?app=darkmatters\n",
            encoding="utf-8",
        )
        (apps_dir / "saga-studio.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Saga + World Studio\nExec=awnix-open-app https://saga.aitherium.com/?view=creative\n",
            encoding="utf-8",
        )
        (apps_dir / "foot.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Foot Terminal\nExec=foot\n",
            encoding="utf-8",
        )
        # Palette build_catalog must filter dark-matters.desktop & saga-studio.desktop even before apply-brand runs
        orig_cust = palette_mod.is_customer_tenant
        try:
            palette_mod.is_customer_tenant = lambda home=None: True
            cat = palette_mod.build_catalog(app_dirs=[apps_dir])
            app_titles = [c["title"].lower() for c in cat if c.get("badge") == "APP"]
            assert all("dark matters" not in t and not t.startswith("saga") for t in app_titles)
            assert any("foot" in t for t in app_titles)
        finally:
            palette_mod.is_customer_tenant = orig_cust

        cfg_dir = home / ".config/awnix"
        cfg_dir.mkdir(parents=True)
        (cfg_dir / "rolodex.json").write_text(
            json.dumps({"version": 7, "items": list(palette_mod.DEFAULT_AWNIX_ROLODEX)}),
            encoding="utf-8",
        )
        (cfg_dir / "mmo-hotbar-v2.json").write_text(
            json.dumps({"spirits": [{"label": "Saga", "cmd": "https://saga.aitherium.com/?view=creative"}]}),
            encoding="utf-8",
        )
        res = desktop_mod.apply_customer_tenant_hygiene(
            {"is_branded": True, "brand": "AcmeBot", "accent": "#38bdf8", "portal_url": ""},
            home=home,
        )
        assert not (apps_dir / "dark-matters.desktop").exists()
        assert not (apps_dir / "saga-studio.desktop").exists()
        assert res["rolodex_updated"] is True
        assert res["hotbar_updated"] is True
        rol = json.loads((cfg_dir / "rolodex.json").read_text(encoding="utf-8"))
        assert rol["version"] >= 8
        assert all(it["id"] not in ("darkmatters", "saga-studio", "world-studio-web") for it in rol["items"])
        hb = json.loads((cfg_dir / "mmo-hotbar-v2.json").read_text(encoding="utf-8"))
        assert hb["spirits"][0]["cmd"] == "/usr/bin/awdesk"
        assert "garg.aitherium.com" not in hb["spirits"][0]["cmd"].lower()


def test_shell_mode_desk_overlay_never_hides_browser_or_login_window():
    shell_mod = _load("awnix_shell_desk_overlay_test", SHELL_BIN)
    # Branded customer tenant omits saga from active_spirits
    assert all(sp[0] != "saga" for sp in shell_mod.active_spirits({"is_branded": True}))
    assert any(sp[0] == "saga" for sp in shell_mod.active_spirits({"is_branded": False}))
    # Floating overlays ARE hidden from the taskbar window list
    assert shell_mod._is_desk_overlay("Desk", "Aither spirit") is True
    assert shell_mod._is_desk_overlay("Desk", "Aither spirit trail") is True
    assert shell_mod._is_desk_overlay("Desk", "Aither nudge") is True
    assert shell_mod._is_desk_overlay("Desk", "Aither swarm") is True
    assert shell_mod._is_desk_overlay("Desk", "AitherOS Top Bar") is True
    # Main Desk / Aionyn browser & login windows MUST remain visible and closable
    assert shell_mod._is_desk_overlay("Desk", "Sign in to GargBot Professional — Aionyn") is False
    assert shell_mod._is_desk_overlay("Desk", "Aither Browser") is False
    assert shell_mod._is_desk_overlay("chromium-browser", "GargBot") is False
