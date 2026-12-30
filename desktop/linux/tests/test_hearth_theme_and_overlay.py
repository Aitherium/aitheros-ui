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
HEARTH_TELEMETRY = LINUX_DIR / "awnix_hearth_telemetry.py"
HEARTH_WEB_DIR = LINUX_DIR / "hearth-web"
BARS_SYNC = LINUX_DIR / "awnix-bars-sync"
UPRIZE_DESKTOP = LINUX_DIR / "awnix-uprize-desktop"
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
    assert d_cfg_a["modules"]["bottom_dock"] is False
    assert d_cfg_a["modules"]["left_rail"] is True
    assert ad._should_reserve_bottom(d_cfg_a) is False
    res_z = ad.apply_layout_command("zen", cfg_path=cfg_p, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=False)
    assert res_z["zen"] is True
    d_cfg_z = json.loads(cfg_p.read_text(encoding="utf-8"))
    assert d_cfg_z["modules"]["bottom_dock"] is False
    assert d_cfg_z["modules"]["mmo_hotbar"] is False

    # Schema 1->2->3 one-time migration clears legacy default bottom_dock and restores Action Bar (mmo_hotbar)
    # ON by default for AitherOS Command without clobbering explicit opt-outs or non-AitherOS shells.
    legacy_p = tmp_path / "legacy-desktop.json"
    legacy_p.write_text(json.dumps({"schema": 1, "modules": {"mmo_hotbar": True, "bottom_dock": True}}), encoding="utf-8")
    mig = ad.load_config(legacy_p)
    assert mig["schema"] == 3
    assert mig["modules"]["mmo_hotbar"] is True
    assert mig["modules"]["bottom_dock"] is False

    s2_cmd_p = tmp_path / "schema2-aitheros.json"
    s2_cmd_p.write_text(json.dumps({"schema": 2, "ui_shell": "aitheros", "layout_mode": "command", "modules": {"mmo_hotbar": False, "bottom_dock": False}}), encoding="utf-8")
    mig_s2 = ad.load_config(s2_cmd_p)
    assert mig_s2["schema"] == 3
    assert mig_s2["modules"]["mmo_hotbar"] is True

    s2_optout_p = tmp_path / "schema2-optout.json"
    s2_optout_p.write_text(json.dumps({"schema": 2, "ui_shell": "aitheros", "layout_mode": "command", "mmo_hotbar_user_disabled": True, "modules": {"mmo_hotbar": False}}), encoding="utf-8")
    mig_optout = ad.load_config(s2_optout_p)
    assert mig_optout["schema"] == 3
    assert mig_optout["modules"]["mmo_hotbar"] is False

    for other_sh in ("hearth", "uprizeos", "fairies"):
        sh_p = tmp_path / f"schema2-{other_sh}.json"
        sh_p.write_text(json.dumps({"schema": 2, "ui_shell": other_sh, "modules": {"mmo_hotbar": False}}), encoding="utf-8")
        mig_sh = ad.load_config(sh_p)
        assert mig_sh["schema"] == 3
        assert mig_sh["modules"]["mmo_hotbar"] is False
        assert ad._is_hotbar_wanted(mig_sh, has_hotbar_bin=True) is False

    optin_p = tmp_path / "optin-desktop.json"
    optin_p.write_text(json.dumps({"schema": 1, "mmo_hotbar_user_enabled": True, "bottom_dock_user_enabled": True, "modules": {"mmo_hotbar": True, "bottom_dock": True}}), encoding="utf-8")
    mig_opt = ad.load_config(optin_p)
    assert mig_opt["schema"] == 3
    assert mig_opt["modules"]["mmo_hotbar"] is True
    assert mig_opt["modules"]["bottom_dock"] is True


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
    audit_files = [
        HEARTH_DESKTOP,
        HEARTH_SERVICE,
        HEARTH_ENTRY,
        HEARTH_TELEMETRY,
        OS_OVERLAY,
        OS_OVERLAY_SERVICE,
        OS_OVERLAY_ENTRY,
        BARS_SYNC,
        SHELL_MODE,
        CONTROL_CENTER,
        HEARTH_WEB_DIR / "index.html",
        HEARTH_WEB_DIR / "hearth.css",
        HEARTH_WEB_DIR / "hearth.js",
    ]
    for p in audit_files:
        assert p.is_file(), f"Missing {p}"
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert ("/home/" + "wzns") not in txt, f"Hardcoded user home path in {p}"
        assert ("/run/user/" + "1000") not in txt, f"Hardcoded uid runtime path in {p}"
        assert ("Ae" + "ther") not in txt, f"Disallowed misspelled brand in {p}"

    # Hearth WebKit/GTK4 host preloads libgtk4-layer-shell before import gi
    hd_src = HEARTH_DESKTOP.read_text(encoding="utf-8")
    idx_preload = hd_src.find("libgtk4-layer-shell")
    idx_gi = hd_src.find("import gi")
    assert idx_preload != -1 and idx_gi != -1 and idx_preload < idx_gi
    assert "EventSequenceState.CLAIMED" not in hd_src
    assert "Gtk.Application.do_shutdown(self)" in hd_src
    assert "super().do_shutdown()" not in hd_src

    # Retired GTK4 top-center pill: awnix-os-overlay is a pure-stdlib thin launcher for real aitherium.com/os overlay
    ov_src = OS_OVERLAY.read_text(encoding="utf-8")
    assert "Gtk4LayerShell" not in ov_src
    assert "import gi" not in ov_src
    assert "AitherOSOverlayApp" not in ov_src
    ov_svc = OS_OVERLAY_SERVICE.read_text(encoding="utf-8")
    assert "ExecStart=/bin/true" in ov_svc
    assert "[Install]" not in ov_svc
    assert "WantedBy=" not in ov_svc

    # Hearth OLED Obsidian palette & WebKit number spin-button fix (#11)
    h_css = (HEARTH_WEB_DIR / "hearth.css").read_text(encoding="utf-8").lower()
    assert "#07080b" in h_css
    assert "#f5a642" in h_css
    assert "#e87a45" in h_css
    assert "color-scheme: dark" in h_css
    assert "-webkit-inner-spin-button" in h_css

    # Reconciled 4-mode UI everywhere (ZERO duplicate Living Overlay / Hologram buttons)
    sm_txt = SHELL_MODE.read_text(encoding="utf-8")
    cc_txt = CONTROL_CENTER.read_text(encoding="utf-8")
    hw_html = (HEARTH_WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert "set-ui hearth --open" in sm_txt
    assert "✿ HomeOS" in sm_txt and "◈ AitherOS" in sm_txt and "▲ UprizeOS" in sm_txt and "✦ FAIRIES" in sm_txt
    assert "set-layout zen" in sm_txt
    assert '"✿ HomeOS"' in cc_txt
    for surface_txt in (sm_txt, cc_txt, hw_html):
        assert "Living Overlay" not in surface_txt
        assert "Full aitherium.com/os Hologram" not in surface_txt

    assert "hearth-desktop" in PALETTE.read_text(encoding="utf-8")
    fc_txt = FLEET_CHECKIN.read_text(encoding="utf-8")
    assert "awnix-hearth-desktop" in fc_txt
    assert "awnix-os-overlay" in fc_txt
    assert "awnix_hearth_telemetry.py" in fc_txt
    assert "hearth-web" in fc_txt
    assert '("awnix-os-overlay.service"' not in fc_txt
    assert "Aitheros Online" in CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "initialTitle:^(.*Aitheros Online.*)$" in CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "move 0 0" in CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "aither-desktop overlay toggle" in CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "Aitheros Online" in UNIFIED_SHELL_CONF.read_text(encoding="utf-8")
    assert "initialTitle:^(.*Aitheros Online.*)$" in UNIFIED_SHELL_CONF.read_text(encoding="utf-8")


def test_hearth_telemetry_snapshot_schema_and_cli(tmp_path: Path):
    tel = _load_mod("awnix_hearth_telemetry_test", HEARTH_TELEMETRY)
    tel.clear_telemetry_cache()

    # Seed isolated models_dir + synthetic fleet registry to verify mapping without fabricating online state
    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "Ternary-Bonsai-2-4B-PTQ1_0.gguf").write_bytes(b"GGUF")
    (models_dir / "AitherZeal-Qwen4-35B-Q4.gguf").write_bytes(b"GGUF")

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "awnix" / "mesh.env").write_text(
        "AWNIX_SPARK_HOST=100.64.0.1\nAWNIX_5090_HOST=100.64.0.2\n",
        encoding="utf-8",
    )

    snap = tel.collect_hearth_telemetry(models_dir=models_dir, force=True, home=fake_home)
    for key in (
        "host",
        "ts",
        "elapsed_ms",
        "devices",
        "models",
        "active_model",
        "active_tier",
        "router_models",
        "services",
        "services_up",
        "services_total",
        "mesh",
        "decisions_open",
        "active_agents",
        "agent_summary",
    ):
        assert key in snap, f"Missing telemetry key {key}"

    assert len(snap["devices"]) >= 1
    assert snap["devices"][0]["name"] == "This PC"
    assert snap["devices"][0]["self"] is True
    assert snap["devices"][0]["online"] is True
    for dev in snap["devices"]:
        assert dev["kind"] in tel.VALID_DEVICE_KINDS
        assert {"id", "name", "kind", "ip", "online", "os", "latency_ms", "self"} <= set(dev.keys())

    # Canonical 4 Aither model tiers in order + local GGUF detection
    tier_ids = [m["id"] for m in snap["models"]]
    assert tier_ids == ["aitherbits", "aitherzeal", "aithergale", "aitherapex"]
    by_tier = {m["id"]: m for m in snap["models"]}
    assert by_tier["aitherbits"]["local_weights"] is True
    assert by_tier["aitherzeal"]["local_weights"] is True
    assert by_tier["aitherbits"]["available"] is True
    assert by_tier["aitherzeal"]["available"] is True

    # Services map includes all 7 canonical endpoints
    assert {"router", "gateway", "a2ui", "awsh", "awdesk", "awzeal", "awdive"} <= set(snap["services"].keys())
    assert "ports" in snap["services"]["awzeal"]

    # Mesh object schema
    mesh = snap["mesh"]
    assert {"connected", "backend_state", "tailnet", "online_peers", "total_peers", "nodes"} <= set(mesh.keys())
    assert len(mesh["nodes"]) >= 3
    for node in mesh["nodes"]:
        assert node["role"] in tel.VALID_MESH_ROLES

    # TTL cache returns an isolated deep copy
    snap2 = tel.collect_hearth_telemetry(models_dir=models_dir, force=False, home=fake_home)
    snap2["devices"].append({"id": "mutated"})
    snap3 = tel.collect_hearth_telemetry(models_dir=models_dir, force=False, home=fake_home)
    assert all(d.get("id") != "mutated" for d in snap3["devices"])

    # CLI --json & --overlay modes
    r_json = subprocess.run(
        [sys.executable, str(HEARTH_TELEMETRY), "--json", "--models-dir", str(models_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_json.returncode == 0, r_json.stderr
    cli_payload = json.loads(r_json.stdout)
    assert cli_payload["devices"][0]["self"] is True
    assert [m["id"] for m in cli_payload["models"]] == ["aitherbits", "aitherzeal", "aithergale", "aitherapex"]

    r_ov = subprocess.run(
        [sys.executable, str(HEARTH_TELEMETRY), "--overlay"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_ov.returncode == 0, r_ov.stderr
    ov_payload = json.loads(r_ov.stdout)
    assert {"active_agents", "router_ready", "awzeal_ready", "decisions_open", "mesh_connected", "services_up"} <= set(ov_payload.keys())


def test_hearth_webkit_host_assets_loopback_crud_and_security(tmp_path: Path):
    import urllib.error
    import urllib.request

    hd = _load_mod("awnix_hearth_desktop_api_test", HEARTH_DESKTOP)
    st_path = tmp_path / "hearth-seed.json"
    spaces_dir = tmp_path / "hearth-spaces"
    actions_recorded = []

    srv = hd.HearthLocalWebServer(
        web_dir=HEARTH_WEB_DIR,
        port=0,
        state_path=st_path,
        spaces_dir=spaces_dir,
        home=tmp_path,
        on_action=lambda argv: (actions_recorded.append(argv) or True),
    )
    base = srv.start().rstrip("/")
    try:
        def _req(method: str, path: str, body=None, headers=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            hdrs = {"Content-Type": "application/json"} if data is not None else {}
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    return resp.status, resp.headers.get("Content-Type", ""), resp.read().decode("utf-8")
            except urllib.error.HTTPError as exc:
                return exc.code, exc.headers.get("Content-Type", ""), exc.read().decode("utf-8")

        # 1. Health + static hearth-web assets
        code, _, raw = _req("GET", "/health")
        assert code == 200
        health = json.loads(raw)
        assert health["ok"] is True and health["web_ready"] is True

        for asset, expected_mime in (
            ("/", "text/html"),
            ("/hearth.css", "text/css"),
            ("/hearth.js", "application/javascript"),
        ):
            code, ctype, text = _req("GET", asset)
            assert code == 200, f"Failed static asset {asset}"
            assert expected_mime in ctype
            assert len(text) > 200

        # Cross-origin mutation rejected with 403
        code, _, _ = _req("POST", "/api/grow", {"prompt": "evil", "use_llm": False}, headers={"Origin": "https://evil.example"})
        assert code == 403
        code, _, _ = _req("POST", "/api/grow", {"prompt": "evil", "use_llm": False}, headers={"Sec-Fetch-Site": "cross-site"})
        assert code == 403

        # 2. Pure empty seed state initially
        code, _, raw = _req("GET", "/api/state")
        assert code == 200
        st0 = json.loads(raw)
        assert st0["ok"] is True
        assert st0["scene"] == "seed"
        assert st0["cards"] == []
        assert "telemetry" in st0

        # 3. Grow a space (POST /api/grow) without live LLM latency
        code, _, raw = _req("POST", "/api/grow", {"prompt": "family dinner recipes", "use_llm": False})
        assert code == 200
        grown = json.loads(raw)
        assert grown["ok"] is True
        cid = grown["card"]["id"]
        assert grown["state"]["scene"] == "cards"
        assert (spaces_dir / f"{cid}.json").is_file()

        # 4. Interactive space item + position update (PATCH /api/spaces/<id>)
        updated_data = dict(grown["space"])
        updated_data["items"] = [{"text": "Miso salmon bowl", "done": True}, {"text": "Roasted carrots", "done": False}]
        code, _, raw = _req(
            "PATCH",
            f"/api/spaces/{cid}",
            {"title": "Dinner Recipes", "pos": {"nx": 0.42, "ny": 0.35}, "data": updated_data},
        )
        assert code == 200
        patched = json.loads(raw)
        assert patched["ok"] is True
        assert patched["card"]["title"] == "Dinner Recipes"
        assert patched["card"]["pos"] == {"nx": 0.42, "ny": 0.35}
        assert patched["data"]["items"][0]["text"] == "Miso salmon bowl"

        # Confirm persistence via GET /api/spaces/<id>
        code, _, raw = _req("GET", f"/api/spaces/{cid}")
        assert code == 200
        fetched = json.loads(raw)
        assert fetched["data"]["items"][0]["done"] is True

        # 5. Scene switch to mesh and back
        code, _, raw = _req("POST", "/api/scene", {"scene": "mesh"})
        assert code == 200 and json.loads(raw)["state"]["scene"] == "mesh"

        # 6. Delete space -> returns cleanly to empty seed and removes persisted space file
        code, _, raw = _req("DELETE", f"/api/spaces/{cid}")
        assert code == 200
        deleted = json.loads(raw)
        assert deleted["ok"] is True
        assert deleted["state"]["cards"] == []
        assert deleted["state"]["scene"] == "seed"
        assert not (spaces_dir / f"{cid}.json").exists()

        # 7. Plant starters + reset to empty seed
        code, _, raw = _req("POST", "/api/plant-starters", {})
        assert code == 200
        assert len(json.loads(raw)["state"]["cards"]) == 6

        code, _, raw = _req("POST", "/api/reset", {})
        assert code == 200
        reset_st = json.loads(raw)["state"]
        assert reset_st["cards"] == []
        assert reset_st["scene"] == "seed"

        # 8. Safe action dispatch
        code, _, raw = _req("POST", "/api/action", {"action": "overlay.toggle", "payload": {}})
        assert code == 200 and json.loads(raw)["launched"] is True
        assert actions_recorded and actions_recorded[-1][-2:] == ["overlay", "toggle"]
    finally:
        srv.stop()

    # Runtime & self-test CLI checks
    r_rt = subprocess.run([sys.executable, str(HEARTH_DESKTOP), "--check-runtime"], capture_output=True, text=True, check=False)
    has_gi_cairo = importlib.util.find_spec("gi") is not None and importlib.util.find_spec("cairo") is not None
    has_webkit = False
    if has_gi_cairo:
        try:
            import gi  # type: ignore
            gi.require_version("WebKit", "6.0")
            from gi.repository import WebKit as _WK  # type: ignore  # noqa: F401
            has_webkit = True
        except Exception:
            has_webkit = False
    if has_webkit:
        assert r_rt.returncode == 0, r_rt.stderr
        assert "WebKit" in r_rt.stdout and "hearth-web" in r_rt.stdout
    elif has_gi_cairo:
        assert r_rt.returncode == 0, r_rt.stderr
        assert "Native GTK4 + Cairo" in r_rt.stdout
    else:
        assert r_rt.returncode == 1 and "UNAVAILABLE" in r_rt.stderr


def test_bars_sync_reboot_safe_in_hearth_mode(tmp_path: Path, monkeypatch):
    bs = _load_mod("awnix_bars_sync_hearth_test", BARS_SYNC)
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    d_cfg = cfg_dir / "desktop.json"
    # Even if stale dual bar / hotbar flags linger in desktop.json, Hearth mode must stay pure single-bar & hotbar-free
    d_cfg.write_text(
        json.dumps({
            "ui_shell": "hearth",
            "top_bar_mode": "dual",
            "layout_mode": "desktop",
            "modules": {"mmo_hotbar": True, "left_rail": True, "right_rail": True, "canvas": True},
        }),
        encoding="utf-8",
    )
    st = bs.read_desktop_state(d_cfg)
    assert st["ui_shell"] == "hearth"
    assert st["is_hearth"] is True
    assert st["is_zen"] is False
    assert bs.effective_bar_mode(st["is_zen"], st["top_bar_mode"], ui_shell=st["ui_shell"]) == "single"

    run_calls = []
    cleared = []
    killed_patterns = []

    monkeypatch.setattr(bs.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd in ("systemctl", "pkill", "hyprctl") else None)
    monkeypatch.setattr(bs.subprocess, "run", lambda argv, **kw: run_calls.append(list(argv)))
    monkeypatch.setattr(bs, "_clear_bottom_reserve", lambda monitor_name=None: cleared.append(True))
    monkeypatch.setattr(bs, "_terminate_stray_processes", lambda pats: (killed_patterns.extend(pats) or []))

    actions = bs.sync_boot_surfaces(st, home=tmp_path, script_dir=LINUX_DIR, sleep_fn=lambda _s: None)
    assert actions["ui_shell"] == "hearth"
    assert actions["effective_bar_mode"] == "single"
    assert actions["cleared_bottom_reserve"] is True
    assert cleared == [True]
    assert "awnix-mmo-hotbar.service" in actions["stopped_units"]
    assert "awnix-right-handle.service" in actions["stopped_units"]
    assert "awnix-taskbar-top.service" in actions["stopped_units"]
    assert "awnix-desktop-canvas.service" in actions["stopped_units"]
    assert "awnix-uprize-desktop.service" in actions["stopped_units"]
    assert "awnix-mmo-hotbar" in killed_patterns
    assert "awnix-shell-mode --left-rail" in killed_patterns
    assert "awnix-shell-mode --right-handle" in killed_patterns
    assert "awnix-hearth-desktop.service" in actions["started_units"]
    assert "awnix-waybar-top.service" in actions["started_units"]
    assert "awnix-taskbar-top.service" not in actions["started_units"]
    assert "awnix-mmo-hotbar.service" not in actions["started_units"]

    # Waybar config & CSS converged cleanly to ✿ Hearth transparent borderless
    wb_cfg = json.loads((tmp_path / ".config" / "waybar" / "config.jsonc").read_text(encoding="utf-8"))
    assert wb_cfg["custom/menu"]["format"] == "✿ Hearth"
    wb_css = (tmp_path / ".config" / "awnix" / "theme" / "waybar.css").read_text(encoding="utf-8")
    assert "background: transparent;" in wb_css
    assert "border-bottom: none;" in wb_css
    assert "f4a261" in wb_css.lower()


def test_reconciled_four_modes_progression_and_retired_gtk_pill(tmp_path: Path, monkeypatch):
    ad = _load_mod("aither_desktop_progression_test", AITHER_DESKTOP)
    hd = _load_mod("awnix_hearth_profile_test", HEARTH_DESKTOP)
    ov = _load_mod("awnix_os_overlay_thin_test", OS_OVERLAY)
    bs = _load_mod("awnix_bars_sync_progression_test", BARS_SYNC)

    # 1. Retired GTK4 top-center pill exits cleanly without drawing anything
    r_run = subprocess.run([sys.executable, str(OS_OVERLAY), "run", "--start-hidden"], capture_output=True, text=True, check=False)
    assert r_run.returncode == 0, r_run.stderr
    run_payload = json.loads(r_run.stdout)
    assert run_payload["ok"] is True and run_payload["retired_gtk_pill"] is True
    assert ov.build_real_overlay_command("web", home=tmp_path)[-2:] == ["overlay", "web"]
    assert ov.build_taskbar_command("on", home=tmp_path)[-1] == "--bottom-dock"

    # 2. Progression stages & adaptive Hearth -> AitherOS cyan -> UprizeOS emerald -> Zen cycle
    assert ad.normalize_progression_stage("home") == "hearth"
    assert ad.normalize_progression_stage("pro") == "aitheros"
    assert ad.normalize_progression_stage("spatial") == "uprizeos"
    assert ad.normalize_progression_stage("next", current_shell="hearth") == "aitheros"
    assert ad.normalize_progression_stage("next", current_shell="aitheros") == "uprizeos"
    assert ad.normalize_progression_stage("prev", current_shell="aitheros") == "hearth"

    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    wb_dir = tmp_path / ".config" / "waybar"
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    (tmp_path / ".config" / "hypr" / "conf.d").mkdir(parents=True)
    (tmp_path / ".config" / "swaylock").mkdir(parents=True)
    (tmp_path / ".config" / "Desk").mkdir(parents=True)
    (tmp_path / ".aither").mkdir(parents=True)

    # Stage 1: HomeOS (Hearth · Seed) — Obsidian/Hearth warm palette, bottom_pad 0
    ad.apply_ui_shell("hearth", open_surface=False, cfg_path=cfg_p, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, home=tmp_path, live=False)
    prof_h = hd.load_active_shell_profile(home=tmp_path)
    assert prof_h["stage"] == "hearth"
    assert prof_h["tier"] == "Home"
    assert prof_h["palette"]["primary"].lower() in ("#f4a261", "#e8b04a", "#f5a642")
    assert prof_h["bottom_pad"] == 0

    # Stage 2: AitherOS (Dev & Platform OS) — Electric Blue #38bdf8, bottom_pad 64px for default-ON Action Bar
    ad.apply_ui_shell("aitheros", open_surface=False, cfg_path=cfg_p, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, home=tmp_path, live=False)
    prof_a = hd.load_active_shell_profile(home=tmp_path)
    assert prof_a["stage"] == "aitheros"
    assert prof_a["tier"] == "Dev"
    assert prof_a["palette"]["primary"].lower() in ("#38bdf8", "#e8b04a")
    assert hd.load_active_shell_profile(home=tmp_path, override_scheme="aither")["palette"]["primary"].lower() == "#38bdf8"
    assert prof_a["bottom_pad"] == 64
    # When user explicitly opts out of mmo_hotbar, bottom_pad collapses back to 0px
    cfg_opt_a = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg_opt_a["mmo_hotbar_user_disabled"] = True
    cfg_opt_a["modules"]["mmo_hotbar"] = False
    cfg_p.write_text(json.dumps(cfg_opt_a), encoding="utf-8")
    assert hd.load_active_shell_profile(home=tmp_path)["bottom_pad"] == 0

    # Stage 3: UprizeOS (Business & Enterprise)
    ad.apply_ui_shell("uprizeos", open_surface=False, cfg_path=cfg_p, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, home=tmp_path, live=False)
    prof_u = hd.load_active_shell_profile(home=tmp_path)
    assert prof_u["stage"] == "uprizeos"
    assert prof_u["tier"] == "Business"
    assert prof_u["palette"]["primary"].lower() in ("#34d399", "#10b981", "#e8b04a")

    # 3. awnix-bars-sync Stage 2 (AitherOS Dev & Platform OS) runs clean on awnix-hearth-desktop (no 1M particles/Earth)
    #    while Stage 4 (FAIRIES THE Spatial OS) runs awnix-uprize-desktop (1M particles + Earth + Spatial Rings).
    (tmp_path / ".local" / "bin").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".local" / "bin" / "awnix-hearth-desktop").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / ".local" / "bin" / "awnix-uprize-desktop").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(bs.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd in ("systemctl", "pkill", "hyprctl") else None)
    monkeypatch.setattr(bs.subprocess, "run", lambda argv, **kw: None)
    monkeypatch.setattr(bs, "_clear_bottom_reserve", lambda monitor_name=None: None)
    monkeypatch.setattr(bs, "_terminate_stray_processes", lambda pats: [])
    aith_actions = bs.sync_boot_surfaces(
        {"ui_shell": "aitheros", "is_zen": False, "top_bar_mode": "single", "canvas_enabled": True, "brand": "AitherOS"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-hearth-desktop.service" in aith_actions["started_units"]
    assert "awnix-uprize-desktop.service" in aith_actions["stopped_units"]
    assert "awnix-os-overlay.service" in aith_actions["stopped_units"]

    fa_actions = bs.sync_boot_surfaces(
        {"ui_shell": "fairies", "is_zen": False, "top_bar_mode": "single", "canvas_enabled": True, "brand": "FAIRIES"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-uprize-desktop.service" in fa_actions["started_units"]
    assert "awnix-hearth-desktop.service" in fa_actions["stopped_units"]

    # Fallback: when awnix-uprize-desktop binary is absent, FAIRIES falls back cleanly to awnix-hearth-desktop
    (tmp_path / ".local" / "bin" / "awnix-uprize-desktop").unlink()
    fa_fb = bs.sync_boot_surfaces(
        {"ui_shell": "fairies", "is_zen": False, "top_bar_mode": "single", "canvas_enabled": True, "brand": "FAIRIES"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-hearth-desktop.service" in fa_fb["started_units"]
    (tmp_path / ".local" / "bin" / "awnix-uprize-desktop").write_text("#!/bin/sh\n", encoding="utf-8")

    zen_actions = bs.sync_boot_surfaces(
        {"ui_shell": "hearth", "is_zen": True, "top_bar_mode": "dual", "canvas_enabled": True, "brand": "Hearth"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-hearth-desktop.service" in zen_actions["stopped_units"]
    assert "awnix-mmo-hotbar.service" in zen_actions["stopped_units"]
    assert "awnix-hearth-desktop.service" not in zen_actions["started_units"]

    up_actions = bs.sync_boot_surfaces(
        {"ui_shell": "uprizeos", "is_zen": False, "top_bar_mode": "single", "canvas_enabled": True, "brand": "UprizeOS"},
        home=tmp_path,
        script_dir=LINUX_DIR,
        sleep_fn=lambda _s: None,
    )
    assert "awnix-hearth-desktop.service" in up_actions["stopped_units"]
    assert "awnix-uprize-desktop.service" in up_actions["started_units"]

    # 4. Theme loading in awnix-os-overlay across Hearth / AitherOS / UprizeOS
    for shell, accent, glyph in (
        ("hearth", "#f4a261", "✿"),
        ("aitheros", "#38bdf8", "◈"),
        ("uprizeos", "#10b981", "▲"),
    ):
        (th_dir / "darkglass-live.json").write_text(
            json.dumps({"ui_shell": shell, "accent": accent}),
            encoding="utf-8",
        )
        loaded = ov.load_active_overlay_theme(home=tmp_path)
        assert loaded["ui_shell"] == shell
        assert loaded["accent"].lower() == accent
        assert loaded["kicker_glyph"] == glyph


def test_fleet_checkin_manifest_includes_hearth_web_and_telemetry(tmp_path: Path):
    fc = _load_mod("awnix_fleet_checkin_hearth_test", FLEET_CHECKIN)
    assert "awnix_hearth_telemetry.py" in fc.BIN_FILES
    assert getattr(fc, "HEARTH_WEB_SUBDIR", None) == "hearth-web"

    plan = fc._collect_artifact_plan(
        source_linux_dir=LINUX_DIR,
        home=tmp_path,
        top_bar_mode="single",
    )
    rel_labels = {label for (_, _, _, _, label) in plan}
    dst_paths = {str(dst) for (_, dst, _, _, _) in plan}
    assert "hearth-web/index.html" in rel_labels
    assert "hearth-web/hearth.css" in rel_labels
    assert "hearth-web/hearth.js" in rel_labels
    assert str(tmp_path / ".local" / "bin" / "awnix_hearth_telemetry.py") in dst_paths
    assert str(tmp_path / ".local" / "share" / "awnix" / "hearth-web" / "index.html") in dst_paths

    triggers = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert "awnix_hearth_telemetry.py" in triggers["awnix-hearth-desktop.service"]
    assert "hearth-web" in triggers["awnix-hearth-desktop.service"]
    assert "awnix-os-overlay.service" not in triggers

    # sync_awdive prefers local ~/dev/awdive checkout when present (never clobbers local fixes with stale remote)
    dev_aw = tmp_path / "dev" / "awdive"
    (dev_aw / "awdive").mkdir(parents=True)
    (dev_aw / "bin").mkdir(parents=True)
    (dev_aw / "awdive" / "__init__.py").write_text("# test\n", encoding="utf-8")
    (dev_aw / "bin" / "awdive").write_text("#!/bin/sh\n", encoding="utf-8")
    res_aw = fc.sync_awdive(tmp_path, dry_run=True)
    assert res_aw.get("status") in ("converged", "up_to_date")
    assert "awdive/bin/awdive" in (res_aw.get("changed") or [])


def test_drive_telemetry_and_hearth_api_drive_crud_security(tmp_path: Path, monkeypatch):
    import http.server
    import threading
    import urllib.error
    import urllib.request

    # 1. Telemetry drive schema + overlay summary
    tel = _load_mod("awnix_hearth_telemetry_drive_test", HEARTH_TELEMETRY)
    tel.clear_telemetry_cache()
    snap = tel.collect_hearth_telemetry(models_dir=tmp_path, force=True, home=tmp_path)
    assert "drive" in snap and isinstance(snap["drive"], dict)
    for k in ("up", "state", "mode", "step", "goal", "port", "listening", "paused", "hud_visible", "ui_shell", "accent", "status_text"):
        assert k in snap["drive"], f"Missing telemetry.drive key: {k}"
    assert snap["drive"]["state"] in ("ready", "driving", "guiding", "listening", "paused", "offline")
    assert snap["drive"]["port"] == 9452
    ov_sum = tel.get_overlay_telemetry_summary(force=False)
    assert "awdive_ready" in ov_sum and "drive" in ov_sum

    # 2. Mock loopback awdive :9452 server for Hearth /api/drive tests
    received = []

    class _MockAwdiveHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, _fmt, *_args):
            return

        def _send(self, obj, code=200):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path in ("/health", "/status"):
                self._send({
                    "ok": True,
                    "service": "awdive",
                    "port": 9452,
                    "active": False,
                    "mode": "drive",
                    "step": 0,
                    "goal": "",
                    "listening": False,
                    "paused_takeover": False,
                    "hud_visible": False,
                    "ui_shell": "hearth",
                    "accent": "#f4a261",
                    "status_text": "Ready",
                })
                return
            self._send({"ok": False}, 404)

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8") or "{}") if ln else {}
            received.append((self.path, body))
            self._send({"ok": True, "endpoint": self.path, "echo": body})

    mock_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockAwdiveHandler)
    mock_port = mock_srv.server_address[1]
    t = threading.Thread(target=mock_srv.serve_forever, daemon=True)
    t.start()

    hd = _load_mod("awnix_hearth_desktop_drive_api_test", HEARTH_DESKTOP)
    monkeypatch.setenv("AWDIVE_LOCAL_URL", f"http://127.0.0.1:{mock_port}")
    srv = hd.HearthLocalWebServer(
        web_dir=HEARTH_WEB_DIR,
        port=0,
        state_path=tmp_path / "seed.json",
        spaces_dir=tmp_path / "spaces",
        home=tmp_path,
    )
    base = srv.start().rstrip("/")
    try:
        def _req(method: str, path: str, body=None, headers=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            hdrs = {"Content-Type": "application/json"} if data is not None else {}
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(f"{base}{path}", data=data, method=method, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        # GET /api/drive status
        code, st_res = _req("GET", "/api/drive")
        assert code == 200 and st_res["ok"] is True

        # POST /api/drive across drive / guide / voice / stop
        code, d_res = _req("POST", "/api/drive", {"action": "drive", "prompt": "open family calendar"})
        assert code == 200 and d_res["ok"] is True
        code, g_res = _req("POST", "/api/drive", {"action": "guide", "prompt": "show me how to add a recipe"})
        assert code == 200 and g_res["ok"] is True
        code, v_res = _req("POST", "/api/drive", {"action": "voice"})
        assert code == 200 and v_res["ok"] is True
        code, s_res = _req("POST", "/api/drive", {"action": "stop"})
        assert code == 200 and s_res["ok"] is True

        paths_hit = [p for p, _ in received]
        assert "/drive" in paths_hit and "/guide" in paths_hit and "/voice" in paths_hit and "/stop" in paths_hit

        # Invalid action -> 400; cross-origin / cross-site -> 403
        code, _ = _req("POST", "/api/drive", {"action": "rm-rf"})
        assert code == 400
        code, _ = _req("POST", "/api/drive", {"action": "drive", "prompt": "evil"}, headers={"Origin": "https://evil.example"})
        assert code == 403
        code, _ = _req("POST", "/api/drive", {"action": "drive", "prompt": "evil"}, headers={"Sec-Fetch-Site": "cross-site"})
        assert code == 403
    finally:
        srv.stop()
        mock_srv.shutdown()
        mock_srv.server_close()

    # 3. Verify Hearth web assets include integrated Grow/Drive/Guide composer + Voice + whisper + per-card action
    hw_html = (HEARTH_WEB_DIR / "index.html").read_text(encoding="utf-8")
    hw_js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")
    assert "btn-drive-voice" in hw_html
    assert "drive-whisper" in hw_html
    assert "/api/drive" in hw_js


def test_drive_four_mode_shell_parity_and_self_heal(tmp_path: Path, monkeypatch):
    import http.server
    import threading
    import urllib.error
    import urllib.request

    # 1. awnix-shell-mode awdive_pill_payload() across Hearth / AitherOS / UprizeOS / Zen + states
    sm = _load_mod("awnix_shell_mode_drive_test", SHELL_MODE)
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "desktop.json").write_text(json.dumps({"ui_shell": "hearth", "layout_mode": "desktop"}), encoding="utf-8")

    # Even if status reports stale os_brand="AitherOS", Hearth desktop.json overrides to ✿ HomeOS!
    p_hearth = sm.awdive_pill_payload(
        status_data={"ok": True, "active": False, "os_brand": "AitherOS", "ui_shell": "hearth", "mode": "drive"},
        home=tmp_path,
    )
    assert "HomeOS" in p_hearth["brand"]
    assert p_hearth["ui_shell"] == "hearth"
    assert p_hearth["class"] == "ready"

    p_drive = sm.awdive_pill_payload(
        status_data={"ok": True, "active": True, "mode": "drive", "step": 3, "goal": "book dinner", "ui_shell": "hearth"},
        home=tmp_path,
    )
    assert p_drive["class"] == "driving" and "3" in p_drive["text"]

    p_guide = sm.awdive_pill_payload(
        status_data={"ok": True, "active": True, "mode": "guide", "step": 2, "goal": "add recipe", "ui_shell": "aitheros"},
        home=tmp_path,
    )
    assert p_guide["class"] == "guiding" and "2" in p_guide["text"]

    p_listen = sm.awdive_pill_payload(
        status_data={"ok": True, "active": False, "listening": True, "mode": "drive", "ui_shell": "uprizeos"},
        home=tmp_path,
    )
    assert p_listen["class"] == "listening"

    p_paused = sm.awdive_pill_payload(
        status_data={"ok": True, "active": True, "paused_takeover": True, "mode": "drive", "ui_shell": "hearth"},
        home=tmp_path,
    )
    assert p_paused["class"] == "paused"

    p_off = sm.awdive_pill_payload(status_data={}, home=tmp_path)
    assert p_off["class"] == "offline" and "HomeOS" in p_off["brand"]

    # 2. aither-desktop build_awdive_theme_payload + _sync_awdive_theme + _check_and_heal_awdive
    ad = _load_mod("aither_desktop_drive_test", AITHER_DESKTOP)
    pl_h = ad.build_awdive_theme_payload(cfg={"ui_shell": "hearth", "layout_mode": "desktop"}, home=tmp_path)
    assert pl_h["ui_shell"] == "hearth" and pl_h["accent"].lower() == "#f4a261"
    pl_a = ad.build_awdive_theme_payload(cfg={"ui_shell": "aitheros", "layout_mode": "command"}, home=tmp_path)
    assert pl_a["ui_shell"] == "aitheros" and pl_a["accent"].lower() == "#38bdf8"
    pl_u = ad.build_awdive_theme_payload(cfg={"ui_shell": "uprizeos", "layout_mode": "command"}, home=tmp_path)
    assert pl_u["ui_shell"] == "uprizeos" and pl_u["accent"].lower() == "#10b981"
    pl_z = ad.build_awdive_theme_payload(cfg={"ui_shell": "hearth", "layout_mode": "zen"}, home=tmp_path)
    assert pl_z["layout_mode"] == "zen"

    synced_payloads = []

    class _SyncHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, _fmt, *_args):
            return

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8") or "{}") if ln else {}
            synced_payloads.append((self.path, body))
            raw = json.dumps({"ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    sync_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SyncHandler)
    sync_port = sync_srv.server_address[1]
    threading.Thread(target=sync_srv.serve_forever, daemon=True).start()
    try:
        ok_sync = ad._sync_awdive_theme(cfg={"ui_shell": "hearth", "layout_mode": "desktop"}, home=tmp_path, port=sync_port)
        assert ok_sync is True
        assert synced_payloads and synced_payloads[-1][0] == "/sync-theme"
        assert synced_payloads[-1][1]["ui_shell"] == "hearth"
        assert synced_payloads[-1][1]["accent"].lower() == "#f4a261"
    finally:
        sync_srv.shutdown()
        sync_srv.server_close()

    # Wedged-daemon self-heal: 15s grace -> restart -> 60s cooldown
    heal_state = {"first_unhealthy_ts": 0.0, "last_restart_ts": 0.0}
    restarts = []
    r1 = ad._check_and_heal_awdive(
        now=100.0, state=heal_state, unit_active_fn=lambda _u: True, wayland_ready_fn=lambda: True,
        health_fn=lambda: False, restart_fn=lambda u: restarts.append(u) or True,
    )
    assert r1["restarted"] is False and len(restarts) == 0
    r2 = ad._check_and_heal_awdive(
        now=110.0, state=heal_state, unit_active_fn=lambda _u: True, wayland_ready_fn=lambda: True,
        health_fn=lambda: False, restart_fn=lambda u: restarts.append(u) or True,
    )
    assert r2["restarted"] is False and len(restarts) == 0
    r3 = ad._check_and_heal_awdive(
        now=116.0, state=heal_state, unit_active_fn=lambda _u: True, wayland_ready_fn=lambda: True,
        health_fn=lambda: False, restart_fn=lambda u: restarts.append(u) or True,
    )
    assert r3["restarted"] is True and restarts == ["awdive.service"]
    r4 = ad._check_and_heal_awdive(
        now=140.0, state=heal_state, unit_active_fn=lambda _u: True, wayland_ready_fn=lambda: True,
        health_fn=lambda: False, restart_fn=lambda u: restarts.append(u) or True,
    )
    assert r4["restarted"] is False and len(restarts) == 1  # cooldown honored

    # 3. UprizeOS Spatial Drive/Guide/Voice/Stop bridge actions + origin-checked /api/drive
    up = _load_mod("awnix_uprize_desktop_drive_test", UPRIZE_DESKTOP)
    assert up.resolve_bridge_action("awdive.drive", {"prompt": "open music"}, home=tmp_path) is not None
    assert up.resolve_bridge_action("awdive.guide", {"prompt": "walk me through"}, home=tmp_path) is not None
    assert up.resolve_bridge_action("awdive.voice", {}, home=tmp_path) is not None
    assert up.resolve_bridge_action("awdive.stop", {}, home=tmp_path) is not None
    assert up.resolve_bridge_action("awdive.toggle", {}, home=tmp_path) is not None

    up_srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    up_base = up_srv.start().rstrip("/")
    try:
        with urllib.request.urlopen(f"{up_base}/api/drive/status", timeout=2.0) as resp:
            assert resp.status == 200
            assert "ok" in json.loads(resp.read().decode("utf-8"))
        req_bad = urllib.request.Request(
            f"{up_base}/api/drive",
            data=json.dumps({"action": "drive", "prompt": "evil"}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
        )
        try:
            urllib.request.urlopen(req_bad, timeout=2.0)
            assert False, "Expected 403 for cross-origin POST /api/drive"
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
    finally:
        up_srv.stop()

    # 4. Strict daemon matcher regression test (#26): never SIGTERM --self-test / --check-runtime / shells / pytest
    assert ad._match_daemon_argv(["/usr/bin/python3", "/usr/local/bin/awnix-hearth-desktop"], "awnix-hearth-desktop") is True
    assert ad._match_daemon_argv(["/usr/bin/python3", "/tmp/awnix-hearth-desktop", "--self-test"], "awnix-hearth-desktop") is False
    assert ad._match_daemon_argv(["/usr/bin/python3", "/tmp/awnix-hearth-desktop", "--check-runtime"], "awnix-hearth-desktop") is False
    assert ad._match_daemon_argv(["/usr/bin/python3", "/tmp/awnix-hearth-desktop", "--grow", "recipes"], "awnix-hearth-desktop") is False
    assert ad._match_daemon_argv(["bash", "-lc", "echo awnix-hearth-desktop"], "awnix-hearth-desktop") is False
    assert ad._match_daemon_argv(["/usr/bin/python3", "-m", "pytest", "test_hearth.py"], "awnix-hearth-desktop") is False


def test_p0_uprize_stage_telemetry_hearth_focus_replay_and_awdive_integrations(tmp_path: Path, monkeypatch):
    import urllib.error
    import urllib.request

    # 1. UprizeOS Spatial /api/stage + /api/telemetry + cross-origin 403 + --self-test
    up = _load_mod("awnix_uprize_p0_test", UPRIZE_DESKTOP)
    assert up.resolve_bridge_action("shell.switch", {"target": "hearth"}, home=tmp_path)[-2:] == ["stage", "hearth"]
    assert up.resolve_bridge_action("shell.switch", {"target": "aitheros"}, home=tmp_path)[-2:] == ["stage", "aitheros"]

    dispatched_stages = []
    monkeypatch.setattr(
        up,
        "dispatch_stage_switch",
        lambda body, **kw: (
            (dispatched_stages.append(body.get("stage")) or {"ok": True, "stage": body.get("stage"), "launched": True})
            if isinstance(body, dict) and body.get("stage") in ("hearth", "aitheros", "uprizeos", "zen")
            else {"ok": False, "error": f"Invalid stage: {body}"}
        ),
    )

    up_srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    up_base = up_srv.start().rstrip("/")
    try:
        def _up_req(method: str, path: str, body=None, headers=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            hdrs = {"Content-Type": "application/json"} if data is not None else {}
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(f"{up_base}{path}", data=data, method=method, headers=hdrs)
            try:
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

        code, tel_res = _up_req("GET", "/api/telemetry")
        assert code == 200 and tel_res["ok"] is True
        tel_body = tel_res.get("telemetry") or tel_res
        assert "drive" in tel_body

        code, st_res = _up_req("POST", "/api/stage", {"stage": "hearth"})
        assert code == 200 and st_res["ok"] is True
        assert dispatched_stages == ["hearth"]

        code, _ = _up_req("POST", "/api/stage", {"stage": "bogus-stage"})
        assert code == 400

        code, _ = _up_req("POST", "/api/stage", {"stage": "hearth"}, headers={"Origin": "https://evil.example"})
        assert code == 403
        code, _ = _up_req("POST", "/api/stage", {"stage": "hearth"}, headers={"Sec-Fetch-Site": "cross-site"})
        assert code == 403
    finally:
        up_srv.stop()

    r_up_st = subprocess.run([sys.executable, str(UPRIZE_DESKTOP), "--self-test"], capture_output=True, text=True, check=False)
    assert r_up_st.returncode == 0, r_up_st.stderr

    # 2. Hearth unclipped headers + Focus-Expand + Replay Seed Intro (#30 P1)
    hd = _load_mod("awnix_hearth_p1_polish_test", HEARTH_DESKTOP)
    assert hd.parse_args(["--expand", "first"]).expand == "first"
    assert hd.parse_args(["--collapse"]).collapse is True
    assert hd.parse_args(["--replay-intro"]).replay_intro is True

    hw_html = (HEARTH_WEB_DIR / "index.html").read_text(encoding="utf-8")
    hw_css = (HEARTH_WEB_DIR / "hearth.css").read_text(encoding="utf-8")
    hw_js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")
    assert "focus-backdrop" in hw_html
    assert "Replay Seed Intro" in hw_html
    assert ".card-head-top" in hw_css and ".card-head-meta" in hw_css
    assert "replaySeedIntro" in hw_js

    # 3. Live awdive :9452 5/5 integrations check (when daemon is running locally)
    try:
        with urllib.request.urlopen("http://127.0.0.1:9452/status", timeout=1.5) as resp:
            aw_st = json.loads(resp.read().decode("utf-8"))
        if aw_st.get("ok"):
            integ = aw_st.get("integrations") or {}
            assert integ.get("online_count") == 5, f"Expected 5/5 integrations, got {integ}"
            assert integ.get("total_services") == 5
            assert (integ.get("services_online") or {}).get("awsh_agent") is True
            vurl = str(aw_st.get("vision_url") or "")
            assert "127.0.0.1:10000" in vurl or "127.0.0.1:8150" in vurl
    except OSError:
        pass


def test_memory_pressure_guard_relief_and_hearth_cpu_limits(tmp_path: Path):
    ad = _load_mod("aither_desktop_memguard_test", AITHER_DESKTOP)

    # 1. get_memory_pressure_status thresholds (normal / soft / hard)
    mi_ok = tmp_path / "meminfo_ok"
    sw_ok = tmp_path / "swaps_ok"
    ps_ok = tmp_path / "psi_ok"
    mi_ok.write_text("MemTotal:       32000000 kB\nMemAvailable:   16000000 kB\nMemFree:         4000000 kB\n", encoding="utf-8")
    sw_ok.write_text("Filename\tType\tSize\tUsed\tPriority\n/dev/zram0\tpartition\t8000000\t1000000\t100\n", encoding="utf-8")
    ps_ok.write_text("some avg10=1.20 avg60=0.80 avg300=0.50 total=100\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n", encoding="utf-8")
    st_ok = ad.get_memory_pressure_status(meminfo_path=mi_ok, swaps_path=sw_ok, psi_path=ps_ok)
    assert st_ok["level"] == "normal"

    mi_soft = tmp_path / "meminfo_soft"
    mi_soft.write_text("MemTotal:       32000000 kB\nMemAvailable:    4000000 kB\n", encoding="utf-8")
    st_soft = ad.get_memory_pressure_status(meminfo_path=mi_soft, swaps_path=sw_ok, psi_path=ps_ok)
    assert st_soft["level"] == "soft"

    mi_hard = tmp_path / "meminfo_hard"
    mi_hard.write_text("MemTotal:       32000000 kB\nMemAvailable:    2000000 kB\n", encoding="utf-8")
    st_hard = ad.get_memory_pressure_status(meminfo_path=mi_hard, swaps_path=sw_ok, psi_path=ps_ok)
    assert st_hard["level"] == "hard"

    # 2. run_memory_relief(dry_run=True) soft & hard
    fake_active = {"aitheros-addon-blender-studio.service", "aither-world-model.service", "awzeal-v2-5070.service"}
    stopped = []
    drained = []
    res_soft = ad.run_memory_relief(
        "soft",
        dry_run=True,
        home=tmp_path,
        unit_active_fn=lambda u: u in fake_active,
        stop_unit_fn=lambda u: stopped.append(u) or True,
        drain_gpu_fn=lambda: drained.append(True) or True,
        mem_status_fn=lambda: st_soft,
        notify=False,
    )
    assert res_soft["ok"] is True and res_soft["dry_run"] is True
    assert stopped == [] and drained == []
    assert "aitheros-addon-blender-studio.service" in res_soft["would_stop_units"]

    res_hard = ad.run_memory_relief(
        "hard",
        dry_run=True,
        home=tmp_path,
        unit_active_fn=lambda u: u in fake_active,
        stop_unit_fn=lambda u: stopped.append(u) or True,
        drain_gpu_fn=lambda: drained.append(True) or True,
        mem_status_fn=lambda: st_hard,
        notify=False,
    )
    assert res_hard["ok"] is True and res_hard["dry_run"] is True
    assert stopped == [] and drained == []
    assert "aither-world-model.service" in res_hard["would_stop_units"]
    assert res_hard["would_drain_awzeal"] is True

    # 3. apply_user_memory_guards writes cgroup drop-ins & compositor protection
    res_g = ad.apply_user_memory_guards(home=tmp_path, reload_systemd=False)
    assert res_g["ok"] is True
    ad_drop = tmp_path / ".config" / "systemd" / "user" / "aither-desktop.service.d" / "20-awnix-memguard.conf"
    assert ad_drop.is_file()
    ad_txt = ad_drop.read_text(encoding="utf-8")
    assert "OOMScoreAdjust=-900" in ad_txt
    assert "ManagedOOMPreference=omit" in ad_txt
    addon_drop = tmp_path / ".config" / "systemd" / "user" / "aitheros-addon-blender-studio.service.d" / "20-awnix-memguard.conf"
    assert addon_drop.is_file()
    addon_txt = addon_drop.read_text(encoding="utf-8")
    assert "MemoryHigh=" in addon_txt and "MemoryMax=" in addon_txt and "ManagedOOMMemoryPressure=kill" in addon_txt

    app_slice_drop = tmp_path / ".config" / "systemd" / "user" / "app.slice.d" / "10-awnix-oomd.conf"
    assert app_slice_drop.is_file()
    app_slice_txt = app_slice_drop.read_text(encoding="utf-8")
    assert "ManagedOOMSwap=auto" in app_slice_txt
    assert "ManagedOOMMemoryPressureLimit=80%" in app_slice_txt

    bg_slice_drop = tmp_path / ".config" / "systemd" / "user" / "background.slice.d" / "10-awnix-oomd.conf"
    assert bg_slice_drop.is_file()
    assert "ManagedOOMSwap=kill" in bg_slice_drop.read_text(encoding="utf-8")

    for scope_prefix in ("app-antigravity-.scope", "app-org.chromium.Chromium-.scope"):
        sc_drop = tmp_path / ".config" / "systemd" / "user" / f"{scope_prefix}.d" / "10-awnix-protect.conf"
        assert sc_drop.is_file(), f"Missing interactive scope guard {sc_drop}"
        assert "ManagedOOMPreference=avoid" in sc_drop.read_text(encoding="utf-8")

    # 4. Emergency hotkey in awnix-user.conf + Hearth service CPU/RAM guardrails & occlusion pause
    uc_txt = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "SUPER CTRL SHIFT, BackSpace, exec, $HOME/.local/bin/aither-desktop mem-relief --hard" in uc_txt

    hs_txt = HEARTH_SERVICE.read_text(encoding="utf-8")
    assert "MemoryHigh=448M" in hs_txt
    assert "MemoryMax=640M" in hs_txt
    assert "CPUQuota=150%" in hs_txt
    assert "KillMode=control-group" in hs_txt
    assert "WAYLAND_DISPLAY" in hs_txt

    hd_txt = HEARTH_DESKTOP.read_text(encoding="utf-8")
    assert "_is_desktop_occluded" in hd_txt
    assert "_get_bg_surface" in hd_txt
    hj_txt = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")
    assert "isAnimationPaused" in hj_txt
    assert "scheduleNextFrame" in hj_txt


def test_tk_decision_card_floats_compactly_in_corner() -> None:
    """Tk AitherOS Decision Card popups must NEVER tile full-screen on Hyprland."""
    conf = CORE_APPS_CONF.read_text(encoding="utf-8")
    assert "windowrulev2 = float, class:^(Tk|tk)$, title:^(AitherOS · .*)$" in conf
    assert "windowrulev2 = size 660 640, class:^(Tk|tk)$, title:^(AitherOS · .*)$" in conf
    assert "windowrulev2 = maxsize 680 740, class:^(Tk|tk)$, title:^(AitherOS · .*)$" in conf
    assert "windowrulev2 = move 100%-w-20 56, class:^(Tk|tk)$, title:^(AitherOS · .*)$" in conf
    assert "windowrulev2 = float, class:^(Tk|tk)$, initialTitle:^(AitherOS · .*)$" in conf


def test_homeos_macos_menubar_floating_glass_dock_control_center_and_spotlight() -> None:
    """Tier 1 HomeOS macOS / Pop!_OS-grade Top Menu Bar, Floating Glass App Dock (monochrome SVGs), Control Center, Spotlight (Ctrl/Cmd+K), and zero muddy brown."""
    import re as _re

    idx = (HEARTH_WEB_DIR / "index.html").read_text(encoding="utf-8")
    css = (HEARTH_WEB_DIR / "hearth.css").read_text(encoding="utf-8")
    js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")

    # 1. macOS-style Top Menu Bar + Quick Control Center popover (hidden cleanly in body.is-embedded)
    for eid in (
        'id="macos-menubar"',
        'id="macos-active-app"',
        'id="macos-clock"',
        'id="btn-spotlight-trigger"',
        'id="btn-control-center"',
        'id="macos-control-popover"',
        'id="btn-cc-sound"',
        'id="btn-cc-calm"',
        'id="btn-cc-settings"',
    ):
        assert eid in idx, f"Missing macOS menubar / control center element {eid}"
    assert "body.is-embedded .macos-menubar-left" in css
    assert "syncMacOsMenuBar" in js and "syncMacOsClock" in js and "toggleControlCenter" in js

    # 2. Centered macOS / Pop!_OS Floating Glass App Dock (1-row nowrap, monochrome SVGs, 0 cartoon emojis)
    assert 'id="homeos-starter-bar" class="homeos-glass-dock"' in idx
    assert 'id="homeos-dock-windows"' in idx
    for dock_app in (
        "awnix-strata-files",
        "aither-browser",
        "aither-mail",
        "awnix-calendar",
        "aitherone",
        "awnix-media-viewer",
        "artcraft",
        "gobbonet",
        "awnix-theme-studio",
        "awnix-system-care",
    ):
        assert dock_app in idx, f"Missing native dock app `{dock_app}` in HomeOS Floating Glass Dock"
    dock_slice = idx.split('id="homeos-starter-bar"', 1)[1].split("</nav>", 1)[0]
    assert dock_slice.count('class="dock-svg"') >= 9
    assert dock_slice.count('class="dock-running-dot"') >= 8
    for emoji in ("📁", "🌐", "📧", "📅", "🎵", "🎨", "🏠", "⚙️", "💬", "🖼"):
        assert emoji not in dock_slice, f"Cartoon emoji {emoji!r} found inside HomeOS glass dock"
    assert ".homeos-glass-dock" in css and "body.is-embedded .homeos-glass-dock" in css
    assert "handleHomeOsDockClick" in js and "syncHomeOsDockIndicators" in js

    # 2b. Tier 2 AitherOS pure Obsidian + Electric Blue OS Desktop (zero 6-card webpage grid) + Monochrome SVG Glass App Dock
    assert 'class="op-grid"' not in idx and 'class="op-card"' not in idx
    assert 'id="aitheros-glass-dock"' in idx and 'id="aitheros-dock-windows"' in idx
    aither_dock = idx.split('id="aitheros-glass-dock"', 1)[1].split("</nav>", 1)[0]
    for dev_app in ("opencopilot", "terminal", "mcp-portal", "router", "microsec", "build-app"):
        assert f'data-op-app="{dev_app}"' in aither_dock
    assert aither_dock.count('class="dock-svg"') >= 9
    for emoji in ("📁", "🌐", "📧", "📅", "🎵", "🎨", "🏠", "⚙️", "💬", "🖼", "⚡", "🛡", "🐧"):
        assert emoji not in aither_dock, f"Cartoon emoji {emoji!r} found inside AitherOS glass dock"

    # 3. Pop!_OS Cosmic / macOS Spotlight Launcher (Ctrl/Cmd+K)
    for eid in ('id="spotlight-overlay"', 'id="spotlight-input"', 'id="spotlight-results"', 'id="btn-spotlight-close"'):
        assert eid in idx, f"Missing Spotlight element {eid}"
    assert "openSpotlight" in js and "renderSpotlightResults" in js
    assert 'String(e.key || "").toLowerCase() === "k"' in js

    # 4. Zero muddy brown tokens in HomeOS assets & valid JS syntax
    brown_re = _re.compile(r"(#140f0b|#211812|#16100c|#130b07|#0a0605|#050403|#040303|#0d0907|rgba\(\s*17,\s*13,\s*10)", _re.I)
    for name, blob in (("index.html", idx), ("hearth.css", css), ("hearth.js", js)):
        assert brown_re.search(blob) is None, f"Muddy brown token found in {name}"
    proc = subprocess.run(["node", "--check", str(HEARTH_WEB_DIR / "hearth.js")], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr
