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
    audit_files = [
        HEARTH_DESKTOP,
        HEARTH_SERVICE,
        HEARTH_ENTRY,
        HEARTH_TELEMETRY,
        OS_OVERLAY,
        OS_OVERLAY_SERVICE,
        OS_OVERLAY_ENTRY,
        BARS_SYNC,
        HEARTH_WEB_DIR / "index.html",
        HEARTH_WEB_DIR / "hearth.css",
        HEARTH_WEB_DIR / "hearth.js",
    ]
    for p in audit_files:
        assert p.is_file(), f"Missing {p}"
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert "/home/wzns" not in txt, f"Hardcoded /home/wzns in {p}"
        assert "/run/user/1000" not in txt, f"Hardcoded /run/user/1000 in {p}"
        assert "Aether" not in txt, f"Disallowed 'Aether' spelling in {p}"

    for py_surface in (HEARTH_DESKTOP, OS_OVERLAY):
        src = py_surface.read_text(encoding="utf-8")
        idx_preload = src.find("libgtk4-layer-shell")
        idx_gi = src.find("import gi")
        assert idx_preload != -1 and idx_gi != -1 and idx_preload < idx_gi
        assert "EventSequenceState.CLAIMED" not in src
        assert "Gtk.Application.do_shutdown(self)" in src
        assert "super().do_shutdown()" not in src

    h_css = (HEARTH_WEB_DIR / "hearth.css").read_text(encoding="utf-8").lower()
    assert "#040303" in h_css
    assert "#f4a261" in h_css
    assert "#e07a5f" in h_css

    assert "set-ui hearth --open" in SHELL_MODE.read_text(encoding="utf-8")
    assert "overlay toggle" in SHELL_MODE.read_text(encoding="utf-8")
    assert '"✿ Hearth"' in CONTROL_CENTER.read_text(encoding="utf-8")
    assert '"overlay", "toggle"' in CONTROL_CENTER.read_text(encoding="utf-8")
    assert "hearth-desktop" in PALETTE.read_text(encoding="utf-8")
    fc_txt = FLEET_CHECKIN.read_text(encoding="utf-8")
    assert "awnix-hearth-desktop" in fc_txt
    assert "awnix-os-overlay" in fc_txt
    assert "awnix_hearth_telemetry.py" in fc_txt
    assert "hearth-web" in fc_txt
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
    assert r_rt.returncode == 0, r_rt.stderr
    assert "WebKit" in r_rt.stdout and "hearth-web" in r_rt.stdout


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


def test_os_overlay_start_hidden_socket_telemetry_and_theme_reload(tmp_path: Path):
    ov = _load_mod("awnix_os_overlay_extended_test", OS_OVERLAY)

    # 1. --start-hidden CLI flag and systemd service unit
    parsed = ov.parse_args(["run", "--start-hidden"])
    assert parsed.action == "run" and parsed.start_hidden is True
    svc_txt = OS_OVERLAY_SERVICE.read_text(encoding="utf-8")
    assert "awnix-os-overlay run --start-hidden" in svc_txt

    # 2. Control socket protocol (status/show/expand/reload/hide)
    sock_path = tmp_path / "overlay.sock"
    state = {"visible": False, "expanded": False, "reloaded": 0}

    def _handle(cmd: str) -> str:
        c = cmd.strip().lower()
        if c == "show":
            state["visible"] = True
        elif c == "hide":
            state["visible"] = False
            state["expanded"] = False
        elif c == "expand":
            state["visible"] = True
            state["expanded"] = True
        elif c == "reload":
            state["reloaded"] += 1
        return json.dumps({"ok": True, "cmd": c, **state})

    srv = ov._OverlaySocketServer(_handle, sock_path=sock_path)
    srv.start()
    try:
        r0 = json.loads(ov.send_overlay_cmd("status", sock_path=sock_path) or "{}")
        assert r0["ok"] is True and r0["visible"] is False
        r1 = json.loads(ov.send_overlay_cmd("expand", sock_path=sock_path) or "{}")
        assert r1["visible"] is True and r1["expanded"] is True
        r2 = json.loads(ov.send_overlay_cmd("reload", sock_path=sock_path) or "{}")
        assert r2["reloaded"] == 1
        r3 = json.loads(ov.send_overlay_cmd("hide", sock_path=sock_path) or "{}")
        assert r3["visible"] is False
    finally:
        srv.stop()

    # 3. Telemetry HUD badges + Hearth inline prompt submission
    badges_live = ov.format_overlay_telemetry_badges({
        "active_agents": 2,
        "agent_summary": {"inflight": 1, "registered": ["aither", "hearth"], "desk_phase": "active"},
        "active_tier_label": "AitherZeal",
        "active_tier_params": "35B",
        "router_ready": True,
        "awzeal_ready": True,
        "decisions_open": 3,
        "mesh_connected": True,
        "online_peers": 2,
        "total_peers": 4,
    })
    assert "1 active" in badges_live["agent_label"] and badges_live["agent_cls"] == "live"
    assert "35B" in badges_live["model_label"] and badges_live["model_cls"] == "tier"
    assert "3" in badges_live["dec_label"] and badges_live["dec_cls"] == "warn"

    plan_hearth = ov.plan_prompt_submission("weekly family grocery list", ui_shell="hearth", popout_app=True, home=tmp_path)
    assert len(plan_hearth) == 2
    assert "--grow" in plan_hearth[0]
    assert "spawn" in plan_hearth[1]

    # 4. Theme reload across Hearth / AitherOS / UprizeOS
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    th_dir.mkdir(parents=True)
    for shell, accent, glyph in (
        ("hearth", "#f4a261", "✿"),
        ("aitheros", "#00e5ff", "◈"),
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
    assert "awnix_hearth_telemetry.py" in triggers["awnix-os-overlay.service"]
