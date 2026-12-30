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
    gold = mod.PRESETS["obsidian-gold"]
    assert gold["accent"] == "#f4b740"
    assert gold["accent_alt"] == "#3b82f6"
    assert gold["bg_deep"] == "#0d1117"

    with tempfile.TemporaryDirectory(prefix="awnix-tenant-brand-") as td:
        home = Path(td)
        brand_dir = home / ".local/share/awnix/brand/acme"
        brand_dir.mkdir(parents=True)
        wp_src = brand_dir / "wallpaper.png"
        wp_src.write_bytes(b"\x89PNG\r\n\x1a\nTENANT_WALLPAPER_BYTES")
        (brand_dir / "logo.svg").write_text("<svg></svg>", encoding="utf-8")

        cfg = {
            "schema": 1,
            "brand": "AcmeBot",
            "tenant": "tnt_acme",
            "theme": "obsidian-gold",
            "accent": "#f4b740",
            "top_bar_mode": "single",
        }
        binfo = mod.resolve_brand_info(cfg, home=home)
        assert binfo["is_branded"] is True
        assert binfo["brand"] == "AcmeBot"
        assert binfo["slug"] == "acme"
        assert binfo["portal_url"] == "https://acme.aitherium.com"
        assert binfo["wallpaper_path"] == str(wp_src)

        tdir = home / ".config/awnix/theme"
        wdir = home / ".config/waybar"
        theme = mod.resolve_theme_dict(cfg)
        mod.apply_theme(theme, sync_live_file=True, reload_waybar=False, theme_dir=tdir, brand_info=binfo, home=home)

        assert (tdir / "current").read_text(encoding="utf-8").strip() == "obsidian-gold"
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
        assert dg_aither["preset"] == "obsidian-gold"
        assert dg_aither["accent_primary"] == "#f4b740"
        dg_desk = json.loads((home / ".config/Desk/theme.json").read_text(encoding="utf-8"))
        assert dg_desk["preset"] == "obsidian-gold"

        # Waybar config branding replaces Fedora icon with custom tenant badge
        dst = mod.sync_waybar_config("single", waybar_dir=wdir, src_dir=ROOT, brand_info=binfo)
        assert dst is not None
        wb_cfg = json.loads(dst.read_text(encoding="utf-8"))
        assert wb_cfg["custom/menu"]["format"] == "◈ AcmeBot"
        assert "AcmeBot Launcher" in wb_cfg["custom/menu"]["tooltip-format"]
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

        # Custom tenant branded
        cfg_p.write_text(
            json.dumps({"brand": "AcmeBot", "brand_subtitle": "Acme Consulting", "tenant": "tnt_acme", "theme": "obsidian-gold", "accent": "#F4B740"}),
            encoding="utf-8",
        )
        brand_dir_acme = home / ".local/share/awnix/brand/acme"
        brand_dir_acme.mkdir(parents=True)
        logo_acme = brand_dir_acme / "logo-card.png"
        logo_acme.write_bytes(b"\x89PNG\r\n\x1a\nLOGO")
        prof1 = mod.load_brand_profile(cfg_path=cfg_p, home=home)
        assert prof1["is_branded"] is True
        assert prof1["name"] == "AcmeBot"
        assert prof1["subtitle"] == "Acme Consulting"
        assert prof1["accent"] == "#F4B740"
        assert prof1["portal_url"] == "https://acme.aitherium.com"
        assert prof1["avatar_path"] == str(logo_acme)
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
        assert hb["spirits"][0]["cmd"] in ("/usr/bin/awdesk", "~/.local/bin/awdesk")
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


def test_topbar_aitherium_workspace_pill_unified_schema_and_popup_clamping():
    desktop_mod = _load("aither_desktop_ws_test", DESKTOP_BIN)
    shell_mod = _load("awnix_shell_ws_test", SHELL_BIN)
    mc_mod = _load("awnix_mc_ws_test", ROOT / "awnix-mission-control-server")

    with tempfile.TemporaryDirectory(prefix="awnix-ws-unified-") as td:
        home = Path(td)
        cfg_p = home / ".config/awnix/desktop.json"
        cfg_p.parent.mkdir(parents=True)
        cfg_p.write_text(json.dumps({
            "schema": 1,
            "layout_mode": "zen",
            "top_bar_mode": "single",
            "modules": {"left_rail": False, "mmo_hotbar": False},
        }), encoding="utf-8")

        # 1. Default unauthenticated standalone top-bar pill reflects active OS mode ("✦ Zen ▾" in Zen)
        #    with workspace="On This PC" (zero cloud/tenant leakage for strangers), while left-rail brand remains "Aither".
        pill0 = shell_mod.workspace_pill_payload(cfg_path=cfg_p, home=home)
        assert pill0["text"] == "✦ Zen ▾"
        assert pill0["workspace"] == "On This PC"
        assert pill0["oidc_issuer"] == ""
        assert pill0["standalone"] is True
        assert shell_mod.load_brand_profile(cfg_path=cfg_p, home=home)["name"] == "Aither"

        # 2. Switching workspace via aither-desktop writes unified workspace.json (w/ oidc_issuer,
        #    NO layout_mode), mirrors active-workspace.json + desk-tenant.json, and preserves Zen mode!
        ws_custom = desktop_mod.save_workspace_record(
            {"slug": "acme", "name": "AcmeBot", "brand": "AcmeBot", "tenant_id": "tnt_acme", "accent": "#f4b740", "theme": "obsidian-gold"},
            home=home,
            cfg_path=cfg_p,
        )
        assert ws_custom["slug"] == "acme"
        assert ws_custom["oidc_issuer"] == "https://idp.aitherium.com"
        ws_disk = json.loads((home / ".aither/workspace.json").read_text(encoding="utf-8"))
        assert ws_disk["oidc_issuer"] == "https://idp.aitherium.com"
        assert "layout_mode" not in ws_disk
        aw_disk = json.loads((home / ".aither/active-workspace.json").read_text(encoding="utf-8"))
        assert aw_disk["slug"] == "acme"
        assert aw_disk["oidc_issuer"] == "https://idp.aitherium.com"
        dt_disk = json.loads((home / ".aither/desk-tenant.json").read_text(encoding="utf-8"))
        assert dt_disk["tenant_id"] == "tnt_acme"
        cfg_after = json.loads(cfg_p.read_text(encoding="utf-8"))
        assert cfg_after["layout_mode"] == "zen"
        assert cfg_after["top_bar_mode"] == "single"
        assert cfg_after["brand"] == "AcmeBot"

        pill_custom = shell_mod.workspace_pill_payload(cfg_path=cfg_p, home=home)
        assert pill_custom["text"] == "✦ AcmeBot ▾"
        assert pill_custom["class"] == "branded"

        # 3. Mission Control server reads the same unified workspace + oidc_issuer and mirrors back to Aitherium
        mc_ws = mc_mod._load_workspace_record(home=home, cfg_path=cfg_p)
        assert mc_ws["tenant_id"] == "tnt_acme"
        assert mc_ws["oidc_issuer"] == "https://idp.aitherium.com"
        mc_back = mc_mod._save_workspace_record("Aitherium", home=home, cfg_path=cfg_p)
        assert mc_back["slug"] == "aitherium"
        assert not (home / ".aither/desk-tenant.json").exists()
        assert json.loads(cfg_p.read_text(encoding="utf-8"))["layout_mode"] == "zen"
        pill_back = shell_mod.workspace_pill_payload(cfg_path=cfg_p, home=home)
        assert pill_back["text"] == "✦ Zen ▾"
        assert pill_back["workspace"] == "Aitherium"

        # 3b. Notifications & Decisions dropdown source/text formatters never leak raw Python dicts or runaway floats
        src_lbl = shell_mod._format_decision_source({"source": {"agent": "copilot-fusion", "host": "awnix0", "pid": 0}})
        assert src_lbl == "copilot-fusion · awnix0"
        assert "{" not in src_lbl
        cleaned = shell_mod._clean_decision_text("Approve openai (~$10000000000000000109790636294404554174049) now")
        assert "~est. cost" in cleaned and "100000000000" not in cleaned

        # 4. auth.json profiles surface in list_available_workspaces()
        (home / ".aither/auth.json").write_text(json.dumps({
            "active_profile": "portal",
            "profiles": {
                "portal": {"endpoint": "https://idp.aitherium.com", "tenant_id": "tnt_aitherium"},
                "api.aitherium.com::garg": {"endpoint": "https://api.aitherium.com", "tenant_slug": "garg"},
            },
        }), encoding="utf-8")
        avail = shell_mod.list_available_workspaces(home=home, cfg_path=cfg_p)
        avail_slugs = {w["slug"] for w in avail}
        assert {"aitherium", "garg"}.issubset(avail_slugs)

    # 5. GTK4 popup bounds clamping keeps popouts strictly inside compact/scaled work-area height
    w_small, h_small = shell_mod.compute_popup_bounds(380, 720, mon_w=1366, mon_h=768, top_reserved=32, margin=24)
    assert w_small == 380
    assert h_small <= 768 - 32 - 24
    w_scaled, h_scaled = shell_mod.compute_popup_bounds(380, 900, mon_w=1536, mon_h=864, top_reserved=32, margin=24)
    assert w_scaled == 380
    assert h_scaled == 864 - 32 - 24

    # 6. Left-rail "Aither" title is wired to click -> awnix-mission-control (not an inert label)
    sm_src = SHELL_BIN.read_text(encoding="utf-8")
    assert 'brand_btn.connect("clicked"' in sm_src
    assert 'awnix-mission-control' in sm_src
    assert 'def _run_workspace_menu_popup' in sm_src


def test_workspace_switch_resets_full_theme_dict_and_handles_negative_monitor_offsets():
    desktop_mod = _load("aither_desktop_theme_reset_test", DESKTOP_BIN)
    shell_mod = _load("awnix_shell_theme_reset_test", SHELL_BIN)
    mc_mod = _load("awnix_mc_theme_reset_test", ROOT / "awnix-mission-control-server")

    with tempfile.TemporaryDirectory(prefix="awnix-theme-reset-") as td:
        home = Path(td)
        cfg_p = home / ".config/awnix/desktop.json"
        cfg_p.parent.mkdir(parents=True)
        # Start with a full aither-desktop theme dict (all hex keys populated)
        cfg_p.write_text(json.dumps({
            "schema": 1,
            "layout_mode": "zen",
            "top_bar_mode": "single",
            "theme": {"preset": "aitherium-obsidian", **desktop_mod.PRESETS["aitherium-obsidian"]},
        }), encoding="utf-8")

        # Switching to custom tenant via shell_mod must NOT leave stale aitherium-obsidian bg_deep/accent_alt keys
        shell_mod.save_workspace_record(
            {"slug": "acme", "name": "AcmeBot", "brand": "AcmeBot", "theme": "obsidian-gold", "accent": "#f4b740"},
            home=home,
            cfg_path=cfg_p,
        )
        cfg_custom = desktop_mod.load_config(cfg_p)
        th_custom = desktop_mod.resolve_theme_dict(cfg_custom)
        assert th_custom["preset"] == "obsidian-gold"
        assert th_custom["bg_deep"] == desktop_mod.PRESETS["obsidian-gold"]["bg_deep"]
        assert th_custom["bg_surface"] == desktop_mod.PRESETS["obsidian-gold"]["bg_surface"]
        assert th_custom["accent"] == "#f4b740"
        assert th_custom["accent_alt"] == desktop_mod.PRESETS["obsidian-gold"]["accent_alt"]

        # Switching back to Aitherium via mc_mod must cleanly restore aitherium-obsidian palette
        mc_mod._save_workspace_record("Aitherium", home=home, cfg_path=cfg_p)
        cfg_plat = desktop_mod.load_config(cfg_p)
        th_plat = desktop_mod.resolve_theme_dict(cfg_plat)
        assert th_plat["preset"] == "aitherium-obsidian"
        assert th_plat["bg_deep"] == desktop_mod.PRESETS["aitherium-obsidian"]["bg_deep"]
        assert th_plat["accent"] == "#38bdf8"
        assert th_plat["accent_alt"] == desktop_mod.PRESETS["aitherium-obsidian"]["accent_alt"]

    # Negative-offset monitor (e.g. left-of primary at x=-1920, y=0, 1920x1080)
    start_m = shell_mod.compute_popup_start_margin(cursor_x=-1500, mon_x=-1920, mon_w=1920, pop_w=330)
    assert start_m == (-1500 - (-1920)) - 165  # 255px monitor-local, NOT clamped to 12
    right_m = shell_mod.compute_popup_right_margin(cursor_x=-300, mon_x=-1920, mon_w=1920, pop_w=380)
    assert right_m == 1920 - (-300 - (-1920)) - 190  # 110px from right edge of -1920 monitor

    dock_closed = shell_mod.compute_bottom_dock_rect(-1920, 0, 1920, 1080, is_open=False)
    assert dock_closed == (-1920, 1080 - shell_mod.BOTTOM_DOCK_H, 1920, shell_mod.BOTTOM_DOCK_H)
    dock_open = shell_mod.compute_bottom_dock_rect(-1920, 0, 1920, 1080, is_open=True, left_r=248, top_h=32, cursor_x=-1800)
    assert -1920 < dock_open[0] < 0
    assert dock_open[0] + dock_open[2] <= 0
    assert dock_open[2] >= 640, f"open dock width {dock_open[2]} must stay >= 640px (Tailwind sm:) to avoid mobile layout"
    assert dock_open[1] >= 32 and dock_open[1] + dock_open[3] == 1080


def test_rolodex_registers_obsidian_company_brain_and_gargtracker():
    """Obsidian Company Brain and GargTracker & Resume Forge are registered in DEFAULT_AWNIX_ROLODEX (v24+)."""
    palette_mod = _load("awnix_palette_garg_apps", ROOT / "awnix-palette")
    assert palette_mod.ROLODEX_SCHEMA_VERSION >= 24

    by_id = {it["id"]: it for it in palette_mod.DEFAULT_AWNIX_ROLODEX}
    assert "obsidian-company-brain" in by_id
    assert by_id["obsidian-company-brain"]["title"] == "Obsidian Company Brain"
    assert by_id["obsidian-company-brain"]["target"] == "obsidian"

    assert "gargtracker" in by_id
    assert by_id["gargtracker"]["title"] == "GargTracker & Resume Forge"
    assert by_id["gargtracker"]["target"] == "http://127.0.0.1:8792/"

    # Both must remain visible on customer tenants (e.g. GargBot) and migrate from v14
    migrated = palette_mod.migrate_rolodex_list([], version=14, customer_tenant=True)
    mig_ids = {it["id"] for it in migrated}
    assert {"obsidian-company-brain", "gargtracker"} <= mig_ids

    # Legacy saved certtracker entry upgrades in-place to gargtracker without duplication
    upgraded = palette_mod.migrate_rolodex_list(
        [{"id": "certtracker", "title": "CertTracker & Resume Forge", "kind": "url", "target": "http://127.0.0.1:8792/", "deck": "Ops"}],
        version=23,
        customer_tenant=True,
    )
    gt_entries = [it for it in upgraded if it["id"] == "gargtracker"]
    assert len(gt_entries) == 1
    assert gt_entries[0]["title"] == "GargTracker & Resume Forge"
    assert not any(it["id"] == "certtracker" for it in upgraded)

    obs_cmd = palette_mod.rolodex_cmd_for_item(by_id["obsidian-company-brain"])
    gt_cmd = palette_mod.rolodex_cmd_for_item(by_id["gargtracker"])
    assert "obsidian" in obs_cmd
    assert "http://127.0.0.1:8792/" in gt_cmd


def test_gargbot_topbar_mode_switch_and_slate_gold_tokens():
    """Selecting custom tenant in top-bar switcher triggers tenant.show and applies Obsidian Gold (#E8B84B)."""
    win_dir = ROOT.parent / "windows"
    topbar = (win_dir / "encasing-shell-topbar.html").read_text(encoding="utf-8")
    tenant_shell = (win_dir / "tenant-shell.html").read_text(encoding="utf-8")

    assert "#E8B84B" in topbar
    assert "tenant-mode" in topbar
    assert 'api.run?.("tenant.show")' in topbar
    assert "#E8B84B" in tenant_shell
    assert "aw.settings.sync" in tenant_shell
    assert "aw.recover.list" in tenant_shell
