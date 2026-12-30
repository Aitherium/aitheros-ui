"""Comprehensive unit & integration tests for the native UprizeOS Linux desktop shell stack."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


# ── 1. aither-desktop & uprizeos.desktop: Real UprizeOS Spatial UI + native bar/radial ─

def test_aither_desktop_set_ui_uprizeos_restores_spatial_ui_without_whiteboard_hijack():
    ad = _load("aither_desktop_native_uprize_test", "aither-desktop")

    # Verify apply_ui_shell restores the real UprizeOS Spatial Desktop UI and NEVER spawns the whiteboard canvas over the desktop
    ad_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    apply_body = ad_src.split("def apply_ui_shell(")[1].split("def main(")[0]
    assert "awnix-uprize-desktop" in apply_body
    assert "launch_uprize_native_stack" in apply_body

    # Verify build_uprize_native_stack_commands excludes awnix-desktop-canvas (never hijacks desktop with Cairo whiteboard)
    with tempfile.TemporaryDirectory(prefix="awnix-uprize-stack-") as td:
        home = Path(td)
        lbin = home / ".local" / "bin"
        lbin.mkdir(parents=True)
        cmds = ad.build_uprize_native_stack_commands(lbin, script_dir=LINUX_DIR)
        names = [n for n, _argv, _log in cmds]
        assert "awnix-desktop-canvas" not in names
        assert names == ["awnix-mmo-hotbar", "awnix-radial", "awnix-a2ui-host"]
        argv_map = {n: argv for n, argv, _log in cmds}
        assert argv_map["awnix-mmo-hotbar"][1:] == ["--adaptive"]
        assert argv_map["awnix-radial"][1:] == ["--rings"]
        assert len(argv_map["awnix-a2ui-host"]) == 1

        spawned: List[List[str]] = []
        launched = ad.launch_uprize_native_stack(
            lbin,
            script_dir=LINUX_DIR,
            env={"WAYLAND_DISPLAY": "wayland-1"},
            spawner=lambda argv, _log, _env: spawned.append(argv),
        )
        assert launched == ["awnix-mmo-hotbar", "awnix-radial", "awnix-a2ui-host"]
        assert len(spawned) == 3

        cfg_p = home / ".config/awnix/desktop.json"
        tdir = home / ".config/awnix/theme"
        wdir = home / ".config/waybar"
        cfg_p.parent.mkdir(parents=True)
        cfg_p.write_text(json.dumps({"schema": 1, "top_bar_mode": "single", "layout_mode": "command"}), encoding="utf-8")

        res = ad.apply_ui_shell(
            "uprizeos",
            open_surface=True,
            cfg_path=cfg_p,
            waybar_dir=wdir,
            theme_dir=tdir,
            src_dir=LINUX_DIR,
            home=home,
            live=False,
        )
        assert res["ok"] is True
        assert res["ui_shell"] == "uprizeos"
        assert len(res["native_stack_plan"]) == 3
        assert not any("awnix-desktop-canvas" in a[0] for a in res["native_stack_plan"])
        assert any("--adaptive" in a for a in res["native_stack_plan"])
        assert any("--rings" in a for a in res["native_stack_plan"])
        assert any("awnix-a2ui-host" in a[0] for a in res["native_stack_plan"])

        # Regression: aitheros and gargbot profiles still work cleanly
        res_ai = ad.apply_ui_shell(
            "aitheros",
            open_surface=True,
            cfg_path=cfg_p,
            waybar_dir=wdir,
            theme_dir=tdir,
            src_dir=LINUX_DIR,
            home=home,
            live=False,
        )
        assert res_ai["ui_shell"] == "aitheros"
        assert res_ai["native_stack_plan"] == []
        custom_binfo = ad.resolve_brand_info(
            {"schema": 1, "brand": "AcmeBot", "tenant": "tnt_acme", "theme": "obsidian-gold", "accent": "#f4b740"},
            home=home,
        )
        assert custom_binfo["brand"] == "AcmeBot"
        assert custom_binfo["accent"].lower() == "#f4b740"

    # uprizeos.desktop keeps canonical entrypoint and clean branding
    desk_txt = (LINUX_DIR / "uprizeos.desktop").read_text(encoding="utf-8")
    assert "set-ui uprizeos --open" in desk_txt
    assert "UprizeOS Spatial Desktop UI" in desk_txt
    assert "Aether" not in desk_txt


# ── 2. awnix-mmo-hotbar: Context-Aware Adaptive Action Bar (F1-F10) ──────────

def test_hotbar_adaptive_context_decks_and_cycling(tmp_path: Path):
    hb = _load("awnix_hotbar_uprize_ctx_test", "awnix-mmo-hotbar")

    # All 7 focused app contexts exist with 2 vertical pages x 10 F1-F10 slots each
    assert hb.CONTEXT_ORDER == ("browser", "code", "terminal", "files", "media", "chat", "desktop")
    for ctx in hb.CONTEXT_ORDER:
        for page in (0, 1):
            deck = hb.get_adaptive_context_deck(ctx, page=page)
            assert deck["context"] == ctx
            assert deck["page"] == page
            assert deck["page_count"] == 2
            assert len(deck["slots"]) == 10
            assert [s["key"] for s in deck["slots"]] == [f"F{i}" for i in range(1, 11)]
            for s in deck["slots"]:
                assert s["label"] and s["cmd"]
                assert "Aether" not in s["label"] and "Aether" not in s["desc"]

    # Focused Hyprland window class classification across all 7 categories
    assert hb.classify_focused_app_context("chromium-browser", "GitHub") == "browser"
    assert hb.classify_focused_app_context("firefox", "Docs") == "browser"
    assert hb.classify_focused_app_context("Code", "main.py — VS Code") == "code"
    assert hb.classify_focused_app_context("antigravity", "workspace") == "code"
    assert hb.classify_focused_app_context("foot", "bash") == "terminal"
    assert hb.classify_focused_app_context("kitty", "tmux") == "terminal"
    assert hb.classify_focused_app_context("awnix-strata-files", "Strata") == "files"
    assert hb.classify_focused_app_context("org.gnome.Nautilus", "Home") == "files"
    assert hb.classify_focused_app_context("mpv", "video.mkv") == "media"
    assert hb.classify_focused_app_context("discord", "#general") == "chat"
    assert hb.classify_focused_app_context("awnix-desktop-canvas", "") == "desktop"
    assert hb.classify_focused_app_context("", "") == "desktop"

    # Controller auto-switches on focus change + supports horizontal & vertical deck cycling
    ctrl = hb.AdaptiveDeckController()
    assert ctrl.active_context == "desktop"
    assert ctrl.on_focus_change("Code", "app.py") is True
    assert ctrl.active_context == "code"
    assert ctrl.current_deck()["slots"][0]["label"] == "CmdPal"

    # Vertical cycle flips page 1 -> page 2 -> page 1 within code deck
    d_v1 = ctrl.cycle_vertical(1)
    assert d_v1["context"] == "code" and d_v1["page"] == 1
    assert d_v1["slots"][0]["label"] == "Grep All"
    d_v0 = ctrl.cycle_vertical(1)
    assert d_v0["page"] == 0

    # Horizontal cycle moves across contexts: code -> terminal -> files
    assert ctrl.cycle_horizontal(1)["context"] == "terminal"
    assert ctrl.manual_override is True
    assert ctrl.cycle_horizontal(1)["context"] == "files"
    assert ctrl.cycle_horizontal(-1)["context"] == "terminal"

    # Focusing a new app overrides manual cycle back to real focused app
    assert ctrl.on_focus_change("firefox", "News") is True
    assert ctrl.active_context == "browser"
    assert ctrl.manual_override is False

    # read_active_window_context reads awnix-contextd Unix socket first, then falls back to hyprctl
    sock_path = tmp_path / "awnix-contextd.sock"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    srv.listen(2)

    def _serve_once():
        conn, _ = srv.accept()
        conn.recv(256)
        conn.sendall(json.dumps({"active_app": "Code", "active_title": "editor.py"}).encode("utf-8"))
        conn.close()

    t = threading.Thread(target=_serve_once, daemon=True)
    t.start()
    try:
        ctx_sock = hb.read_active_window_context(contextd_sock=sock_path, contextd_url="")
        assert ctx_sock["source"] == "awnix-contextd-sock"
        assert ctx_sock["context"] == "code"
    finally:
        t.join(timeout=1.0)
        srv.close()

    # Fallback to hyprctl activewindow -j when contextd is offline
    ctx_hypr = hb.read_active_window_context(
        contextd_sock=tmp_path / "missing.sock",
        contextd_url="",
        hypr_fetcher=lambda: json.dumps({"class": "foot", "title": "zsh"}),
    )
    assert ctx_hypr["source"] == "hyprctl"
    assert ctx_hypr["context"] == "terminal"

    # --adaptive CLI flag parsed cleanly
    mon, adapt, rest = hb._parse_cli_flags(["awnix-mmo-hotbar", "--monitor", "DP-1", "--adaptive"])
    assert mon == "DP-1" and adapt is True and rest == ["awnix-mmo-hotbar"]


# ── 3. awnix-radial: 3 Concentric Expanding UprizeOS Rings (--rings) ─────────

def test_radial_concentric_uprizeos_rings_and_socket_ipc(tmp_path: Path):
    rad = _load("awnix_radial_rings_test", "awnix-radial")

    # Verify exact 3 concentric ring specifications
    rings = rad.UPRIZE_CONCENTRIC_RINGS
    assert len(rings) == 3
    assert rings[0]["label"] == "OS Basics"
    assert [it["label"] for it in rings[0]["items"]] == ["Files", "Terminal", "Browser", "Settings", "Voice", "Desktop"]
    assert rings[1]["label"] == "Workspaces & Agents"
    assert [it["label"] for it in rings[1]["items"]] == ["BeadSpace", "Planet Earth", "Copilot", "Rolodex"]
    assert rings[2]["label"] == "Integrations"
    assert [it["label"] for it in rings[2]["items"]] == ["ZeroAuthy", "SalesCompel", "AwCode", "Dynamic AI Window"]

    # Zero remote app.aitherium.com wrappers or 2D Cairo whiteboard hijacks in concentric UprizeOS rings
    for r in rings:
        for it in r["items"]:
            assert "app.aitherium.com" not in it["cmd"]
            assert "awnix-desktop-canvas" not in it["cmd"]
            assert "Aether" not in it["label"]

    # Expanding-ring controller: expand / collapse / rotate / hit-test
    ctrl = rad.ConcentricRingController(initial_expanded=1)
    assert len(ctrl.visible_rings()) == 1
    # Hovering Ring 1 top item (dx=0, dy=-110) hits Ring 1 Files and auto-expands Ring 2!
    hit1 = ctrl.hit_test(0.0, -110.0)
    assert hit1 is not None and hit1[0] == 0 and hit1[2]["label"] == "Files"
    assert ctrl.expanded_rings == 2

    # Hovering Ring 2 top item (dx=0, dy=-185) hits BeadSpace and auto-expands Ring 3!
    hit2 = ctrl.hit_test(0.0, -185.0)
    assert hit2 is not None and hit2[0] == 1 and hit2[2]["label"] == "BeadSpace"
    assert ctrl.expanded_rings == 3

    # Hovering Ring 3 top item (dx=0, dy=-260) hits ZeroAuthy
    hit3 = ctrl.hit_test(0.0, -260.0)
    assert hit3 is not None and hit3[0] == 2 and hit3[2]["label"] == "ZeroAuthy"

    # Keyboard ring stepping & collapse
    ctrl.select_ring(2)
    assert ctrl.rotate(1)["label"] == "SalesCompel"
    assert ctrl.collapse() == 2
    assert ctrl.active_ring == 1

    # Socket IPC parses and dispatches --rings cleanly
    assert rad.parse_daemon_command("rings") == ("rings", None)
    assert rad.parse_daemon_command("rings 2") == ("rings", "2")
    received = []
    sock_path = tmp_path / "awnix-radial.sock"
    srv = rad.RadialSocketServer(lambda a, arg: received.append((a, arg)), sock_path=sock_path)
    srv.start()
    try:
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(tmp_path)}):
            with mock.patch.object(rad, "_run_radial", side_effect=AssertionError("must use daemon socket")):
                assert rad.main(["awnix-radial", "--rings"]) == 0
        assert received == [("rings", None)]
    finally:
        srv.stop()


# ── 4. awnix-desktop-canvas: BeadSpace (:8150/:8126/:8362) + 3D Globe (:8240) ─

def test_desktop_canvas_beadspace_and_3d_planet_earth_globe():
    cv = _load("awnix_desktop_canvas_uprize_test", "awnix-desktop-canvas")

    # CLI flags parse cleanly
    args = cv.parse_canvas_args(["--mode", "uprizeos", "--view", "both"])
    assert args.mode == "uprizeos" and args.view == "both"

    # BeadSpace poller: offline fallback is clean and non-throwing
    off_bs = cv.poll_beadspace_telemetry(fetcher=lambda _u, _t: None)
    assert off_bs["source"] == "offline_fallback"
    assert off_bs["llm_ok"] is False
    assert len(off_bs["active_agents"]) >= 4

    # BeadSpace poller: live :8150 / :8126 / :8362 responses
    def fake_bs(url: str, _t: float):
        if ":8150/" in url:
            return {"ok": True, "preset": "sovereign"}
        if ":8126/" in url:
            return {"ok": True, "gguf": "AitherZeal-35B-Q4", "active_slots": 3}
        if ":8362/" in url:
            return {"ok": True, "sessions": ["s1", "s2"]}
        return None

    live_bs = cv.poll_beadspace_telemetry(fetcher=fake_bs)
    assert live_bs["source"] == "live"
    assert live_bs["router_ok"] is True
    assert live_bs["zeal_ok"] is True
    assert live_bs["zeal_slots"] == 3
    assert live_bs["awsh_ok"] is True
    assert live_bs["awsh_sessions"] == 2
    assert "AitherZeal-35B" in live_bs["llm_model"]

    # AitherNet :8240 poller: offline fallback + live threat markers
    off_sb = cv.poll_aithernet_globe(fetcher=lambda _u, _t: None)
    assert off_sb["online"] is False
    assert off_sb["source"] == "offline_fallback"
    assert len(off_sb["markers"]) >= 5

    def fake_sb(url: str, _t: float):
        if ":8240/api/threats" in url:
            return {
                "threats": [
                    {"id": "t1", "label": "Zurich Anomaly", "lat": 47.37, "lon": 8.54, "severity": "critical", "summary": "Live OSINT alert"},
                ]
            }
        if ":8240/health" in url:
            return {"ok": True}
        return None

    live_sb = cv.poll_aithernet_globe(fetcher=fake_sb)
    assert live_sb["online"] is True
    assert live_sb["source"] == "aithernet:8240"
    assert live_sb["markers"][0]["label"] == "Zurich Anomaly"

    # 3D Planet Earth projection, rotation & clickable marker hit-testing
    globe = cv.PlanetEarthGlobe(yaw_deg=-8.54, pitch_deg=0.0)
    globe.update_feed(live_sb)
    sx, sy, z, vis = globe.project(47.37, 8.54, 500.0, 400.0, 200.0)
    assert vis is True and z > 0.5
    hit = globe.hit_test(sx + 3.0, sy - 2.0, 500.0, 400.0, 200.0, pick_radius=15.0)
    assert hit is not None and hit["id"] == "t1"
    assert globe.selected_marker()["label"] == "Zurich Anomaly"

    # Back-hemisphere marker is NOT hit-testable
    globe.rotate(180.0, 0.0)
    _bx, _by, bz, bvis = globe.project(47.37, 8.54, 500.0, 400.0, 200.0)
    assert bvis is False and bz < 0.0
    assert globe.hit_test(sx, sy, 500.0, 400.0, 200.0, pick_radius=25.0) is None


# ── 5. awnix-a2ui-host: Native Dynamic AI Window Spawner Daemon (:9452) ──────

def test_a2ui_host_loopback_daemon_and_backend_fallback_chain(tmp_path: Path):
    a2 = _load("awnix_a2ui_host_test", "awnix-a2ui-host")

    # Backend fallback chain: :10001/chat -> :8150 -> offline-fallback
    reply1, be1 = a2.query_local_ai_backend(
        "Build a checklist",
        poster=lambda url, _p, **_kw: {"reply": "- Step 1\n- Step 2"} if ":10001" in url else None,
    )
    assert be1 == "local:10001" and "Step 1" in reply1

    reply2, be2 = a2.query_local_ai_backend(
        "Build a checklist",
        poster=lambda url, _p, **_kw: {"choices": [{"message": {"content": "- Router Step"}}]} if ":8150" in url else None,
    )
    assert be2.startswith("router:8150") and "Router Step" in reply2

    reply3, be3 = a2.query_local_ai_backend("Build a checklist", poster=lambda _u, _p, **_kw: None)
    assert be3 == "offline-fallback" and "CHECKLIST" in reply3

    # Integration presets spawn cleanly and inherit active OS skin (AitherOS dev vs UprizeOS reskin)
    aither_home = tmp_path / "home-aither"
    uprize_home = tmp_path / "home-uprize"
    dg_up = uprize_home / ".config" / "awnix" / "theme" / "darkglass-live.json"
    dg_up.parent.mkdir(parents=True)
    dg_up.write_text(json.dumps({"ui_shell": "uprizeos", "kicker_brand": "UPRIZEOS", "accent": "#10b981"}), encoding="utf-8")

    spec_dev = a2.build_window_spec("Fleet health summary", home=aither_home, poster=lambda _u, _p, **_kw: None)
    assert spec_dev["skin"] == "aitheros" and spec_dev["brand"] == "AitherOS" and spec_dev["accent"] == "#6EA8FE"
    spec_up = a2.build_window_spec("Fleet health summary", home=uprize_home, poster=lambda _u, _p, **_kw: None)
    assert spec_up["skin"] == "uprizeos" and spec_up["brand"] == "UprizeOS" and spec_up["accent"] == "#10B981"
    assert "Aither" not in spec_up["title"] and "Aitherium" not in spec_up["subtitle"]

    zero_spec = a2.build_window_spec("", app="zeroauthy", home=uprize_home, poster=lambda _u, _p, **_kw: None)
    assert "ZeroAuthy" in zero_spec["title"] and zero_spec["native_window"] is True
    sales_spec = a2.build_window_spec("", app="salescompel", home=uprize_home, poster=lambda _u, _p, **_kw: None)
    assert "SalesCompel" in sales_spec["title"]

    # Live loopback HTTP daemon on ephemeral port (testing /health, /spawn, /windows, DELETE /windows/<id>)
    spawned_specs: List[Path] = []
    mgr = a2.A2UIWindowManager(
        state_dir=tmp_path / "a2ui-state",
        poster=lambda _u, _p, **_kw: None,
        window_spawner=lambda _spec, spath: (spawned_specs.append(spath), 42424)[1],
    )
    srv = a2.create_http_server(mgr, host="127.0.0.1", port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        # GET /health
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2.0) as r:
            h = json.loads(r.read().decode("utf-8"))
        assert h["ok"] is True and h["service"] == "awnix-a2ui-host" and h["native_os_windows"] is True

        # POST /spawn
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/spawn",
            data=json.dumps({"prompt": "Create a deployment checklist for awnix0", "spawn_os_window": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as r:
            sp = json.loads(r.read().decode("utf-8"))
        assert sp["ok"] is True
        win = sp["window"]
        assert win["native_window"] is True
        assert win["kind"] == "checklist"
        assert win["pid"] == 42424
        assert len(spawned_specs) == 1 and spawned_specs[0].is_file()

        # GET /windows
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/windows", timeout=2.0) as r:
            wl = json.loads(r.read().decode("utf-8"))
        assert len(wl["windows"]) == 1 and wl["windows"][0]["id"] == win["id"]

        # DELETE /windows/<id>
        del_req = urllib.request.Request(f"http://127.0.0.1:{port}/windows/{win['id']}", method="DELETE")
        with urllib.request.urlopen(del_req, timeout=2.0) as r:
            dl = json.loads(r.read().decode("utf-8"))
        assert dl["ok"] is True
        assert mgr.list_windows() == []
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=1.5)


def test_desktop_linux_new_and_edited_files_use_lf_and_clean_spelling():
    for fname in ("aither-desktop", "uprizeos.desktop", "awnix-mmo-hotbar", "awnix-radial", "awnix-desktop-canvas", "awnix-uprize-desktop", "awnix-a2ui-host"):
        p = LINUX_DIR / fname
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {p}"
        txt = raw.decode("utf-8")
        assert ("Ae" + "ther") not in txt, f"Forbidden brand spelling found in {p}"


def test_uprize_desktop_layershell_bottom_surface():
    ud = _load("awnix_uprize_desktop_test", "awnix-uprize-desktop")
    args = ud.parse_args(["--url", "https://uprize.aitherium.com/", "--top-margin", "32", "--bottom-margin", "56"])
    assert args.url == "https://uprize.aitherium.com/"
    assert args.top_margin == 32
    assert args.bottom_margin == 56
    assert args.keep_web_bars is False

    css = ud.build_embed_css(keep_web_bars=False)
    assert "header[data-os-hit]" in css
    assert "footer[data-os-hit]" in css
    assert "display: none" in css

    src = (LINUX_DIR / "awnix-uprize-desktop").read_text(encoding="utf-8")
    assert "LayerShell.Layer.BOTTOM" in src
    assert "LayerShell.set_exclusive_zone(win, -1)" in src
    assert "LayerShell.KeyboardMode.ON_DEMAND" in src
    assert 'LayerShell.set_namespace(win, "awnix-uprize-desktop")' in src

    unit = (LINUX_DIR / "awnix-uprize-desktop.service").read_text(encoding="utf-8")
    assert "ExecStart=%h/.local/bin/awnix-uprize-desktop" in unit

    checkin_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix-uprize-desktop"' in checkin_src
    assert '"awnix-uprize-desktop.service"' in checkin_src


def test_a2ui_host_uses_dedicated_port_9454_not_awdive_9452():
    a2 = _load("awnix_a2ui_port_test", "awnix-a2ui-host")
    assert a2.DEFAULT_PORT == 9454
    assert a2.DEFAULT_PORT != 9452  # 9452 is reserved for awdive daemon
    unit_p = LINUX_DIR / "awnix-a2ui-host.service"
    assert unit_p.is_file()
    unit_txt = unit_p.read_text(encoding="utf-8")
    assert "ExecStart=%h/.local/bin/awnix-a2ui-host daemon" in unit_txt


def test_a2ui_window_projects_actions_to_adaptive_hotbar_f1_f10(tmp_path: Path):
    a2 = _load("awnix_a2ui_proj_test", "awnix-a2ui-host")
    hb = _load("awnix_hotbar_a2ui_proj_test", "awnix-mmo-hotbar")

    spec = a2.build_window_spec("", app="zeroauthy", home=tmp_path, poster=lambda _u, _p, **_kw: None)
    proj_file = tmp_path / "active-actions.json"
    a2.write_active_window_projection(spec, path=proj_file)
    assert proj_file.is_file()

    assert hb.classify_focused_app_context("org.aitheros.a2ui", spec["title"]) == "a2ui"
    deck = hb.load_a2ui_projected_deck(proj_file)
    assert deck is not None
    assert deck["context"] == "a2ui"
    assert deck["slots"][0]["key"] == "F1"
    assert deck["slots"][0]["label"] == "Open Aither Settings"
    assert len(deck["slots"]) == 10

    a2.clear_active_window_projection(spec["id"], path=proj_file)
    assert not proj_file.exists()


def test_radial_daemon_toggle_follows_live_ui_shell_and_supports_silent_set_mode(tmp_path: Path):
    rad = _load("awnix_radial_shell_aware_test", "awnix-radial")
    cfg = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg.parent.mkdir(parents=True)

    cfg.write_text(json.dumps({"ui_shell": "uprizeos"}), encoding="utf-8")
    assert rad.resolve_toggle_mode(home=tmp_path) == "rings"

    cfg.write_text(json.dumps({"ui_shell": "aitheros"}), encoding="utf-8")
    assert rad.resolve_toggle_mode(home=tmp_path) == "power"

    ring2 = {it["id"]: it["cmd"] for it in rad.UPRIZE_CONCENTRIC_RINGS[1]["items"]}
    assert "awnix-uprize-desktop" in ring2["ring2-beadspace"] and "beadspace" in ring2["ring2-beadspace"]
    assert "awnix-uprize-desktop" in ring2["ring2-planet-earth"] and "globe" in ring2["ring2-planet-earth"]


def test_uprize_desktop_native_bridge_allowlist_and_scene_ipc():
    ud = _load("awnix_uprize_bridge_test", "awnix-uprize-desktop")

    assert ud.is_trusted_bridge_origin("https://uprize.aitherium.com/") is True
    assert ud.is_trusted_bridge_origin("https://aitherium.github.io/uprizeos/") is True
    assert ud.is_trusted_bridge_origin("https://aitherium.com/uprize/") is True
    assert ud.is_trusted_bridge_origin("http://127.0.0.1:47940/") is True
    assert ud.is_trusted_bridge_origin("http://127.0.0.1:3000/uprize") is True
    assert ud.is_trusted_bridge_origin("https://aitherium.github.io/unrelated/") is False
    assert ud.is_trusted_bridge_origin("https://evil.example.com/") is False

    cmd_files = ud.resolve_bridge_action("app.open", {"app": "files"})
    assert cmd_files is not None and "awnix-strata-files" in " ".join(cmd_files)
    cmd_term = ud.resolve_bridge_action("app.open", {"app": "terminal"})
    assert cmd_term is not None and "foot" in cmd_term[0]
    cmd_ws = ud.resolve_bridge_action("workspace.switch", {"id": 3})
    assert cmd_ws == ["hyprctl", "dispatch", "workspace", "3"]
    cmd_a2ui = ud.resolve_bridge_action("a2ui.spawn", {"prompt": "GPU fleet monitor"})
    assert cmd_a2ui is not None and "awnix-a2ui-host" in cmd_a2ui[0] and "spawn" in cmd_a2ui
    assert ud.resolve_bridge_action("shell.exec", {"cmd": "rm -rf /"}) is None
    assert ud.resolve_bridge_action("workspace.switch", {"id": "1; rm -rf /"}) is None

    args = ud.parse_args(["--scene", "globe"])
    assert args.scene == "globe"
    args_fb = ud.parse_args(["--native-fallback"])
    assert args_fb.native_fallback is True


def test_apply_ui_shell_uprizeos_uses_layershell_never_browser_fallback():
    ad_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    apply_body = ad_src.split("def apply_ui_shell(")[1].split("def main(")[0]
    assert "awnix-uprize-desktop.service" in apply_body
    assert "awnix-a2ui-host.service" in apply_body
    assert 'awnix-open-app"), "https://uprize.aitherium.com/"' not in apply_body
    checkin_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix-a2ui-host.service"' in checkin_src


def test_uprize_desktop_local_first_server_and_pages_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    ud = _load("awnix_uprize_local_srv_test", "awnix-uprize-desktop")
    assert ud.DEFAULT_UPRIZE_URL == "" or "uprize.aitherium.com" not in ud.DEFAULT_UPRIZE_URL
    assert ud.GITHUB_PAGES_UPRIZE_URL == "https://uprize.aitherium.com/"
    assert ud.GITHUB_PAGES_FALLBACK_URL == "https://aitherium.github.io/uprizeos/"
    assert ud.GITHUB_PAGES_MIRROR_URL == "https://aitherium.com/uprize/"
    assert ud.GITHUB_PAGES_URLS == (
        "https://uprize.aitherium.com/",
        "https://aitherium.github.io/uprizeos/",
        "https://aitherium.com/uprize/",
    )
    assert ud._is_maintenance_text("Aitherium\nthis service is restarting...") is True
    assert ud._is_maintenance_text("UprizeOS Spatial AI Desktop") is False

    web_dir = tmp_path / "uprizeos-web"
    (web_dir / "_next" / "static").mkdir(parents=True)
    (web_dir / "index.html").write_text("<html><body>UprizeOS Local Bundle</body></html>", encoding="utf-8")
    (web_dir / "_next" / "static" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    found = ud.resolve_local_web_dir(web_dir)
    assert found == web_dir.resolve()

    srv = ud.UprizeLocalWebServer(web_dir=web_dir, port=0)
    base = srv.start()
    try:
        assert base.startswith("http://127.0.0.1:")
        mode, url = ud.resolve_uprize_target("", web_dir=web_dir, local_server_url=base, remote_probe_fn=lambda _u: False)
        assert mode == "local" and url == base

        mode_p, url_p = ud.resolve_uprize_target("", web_dir=None, local_server_url="", remote_probe_fn=lambda u: "uprize.aitherium.com" in u)
        assert mode_p == "pages" and url_p == ud.GITHUB_PAGES_UPRIZE_URL

        mode_fb, url_fb = ud.resolve_uprize_target("", web_dir=None, local_server_url="", remote_probe_fn=lambda u: "github.io" in u)
        assert mode_fb == "pages" and url_fb == "https://aitherium.github.io/uprizeos/"

        mode_m, url_m = ud.resolve_uprize_target("", web_dir=None, local_server_url="", remote_probe_fn=lambda u: "aitherium.com/uprize" in u)
        assert mode_m == "pages" and url_m == ud.GITHUB_PAGES_MIRROR_URL

        mode_n, url_n = ud.resolve_uprize_target("", web_dir=None, local_server_url="", remote_probe_fn=lambda _u: False)
        assert mode_n == "native" and url_n == ""

        with urllib.request.urlopen(base, timeout=2.0) as r:
            assert r.status == 200
            assert "UprizeOS Local Bundle" in r.read().decode("utf-8")

        with urllib.request.urlopen(base + "health", timeout=2.0) as r:
            h = json.loads(r.read().decode("utf-8"))
            assert h["ok"] is True and h["web_ready"] is True

        with urllib.request.urlopen(base + "api/agents/graph", timeout=2.0) as r:
            g = json.loads(r.read().decode("utf-8"))
            assert g["live"] is True and len(g["nodes"]) >= 4

        req = urllib.request.Request(
            base + "api/uprize/generate-ui",
            data=json.dumps({"prompt": "Build a personal budget tracker"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as r:
            gen = json.loads(r.read().decode("utf-8"))
            assert gen["ok"] is True
            assert "<html" in gen["htmlSource"].lower()
            assert len(gen["actions"]) >= 1
    finally:
        srv.stop()


def _make_uprizeos_tar_gz(files: Dict[str, bytes], *, symlink_name: str = "") -> bytes:
    import io
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, content in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(content)
            tf.addfile(info, io.BytesIO(content))
        if symlink_name:
            sinfo = tarfile.TarInfo(name=symlink_name)
            sinfo.type = tarfile.SYMTYPE
            sinfo.linkname = "/etc/passwd"
            tf.addfile(sinfo)
    return buf.getvalue()


class _FakeHttpResponse:
    def __init__(self, status: int, body: bytes, headers: Dict[str, str] | None = None):
        self.status = status
        self._body = body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_fleet_checkin_syncs_uprizeos_web_from_local_out_atomically(tmp_path: Path):
    fc = _load("awnix_fc_uprize_local_test", "awnix-fleet-checkin")
    fake_home = tmp_path / "home"
    out_dir = fake_home / "dev" / "uprizeos" / "out"
    (out_dir / "_next" / "static" / "chunks").mkdir(parents=True)
    (out_dir / "index.html").write_text("<html>v1</html>", encoding="utf-8")
    (out_dir / "_next" / "static" / "chunks" / "chunk-v1.js").write_text("console.log('v1');", encoding="utf-8")
    (out_dir / ".nojekyll").write_bytes(b"")

    res1 = fc.sync_uprizeos_web(fake_home, allow_remote=False)
    dst_dir = fake_home / ".local" / "share" / "awnix" / "uprizeos-web"
    assert res1["mode"] == "local"
    assert res1["status"] == "converged"
    assert res1["changed"] is True
    assert (dst_dir / "index.html").read_text(encoding="utf-8") == "<html>v1</html>"
    assert (dst_dir / "_next" / "static" / "chunks" / "chunk-v1.js").is_file()
    assert (dst_dir / ".nojekyll").is_file()

    # Idempotent second pass makes zero changes
    res2 = fc.sync_uprizeos_web(fake_home, allow_remote=False)
    assert res2["status"] == "up_to_date"
    assert res2["changed"] is False
    assert res2["changed_files"] == []

    # Rebuilding out/ replaces chunk hash and prunes stale v1 chunk atomically
    (out_dir / "_next" / "static" / "chunks" / "chunk-v1.js").unlink()
    (out_dir / "_next" / "static" / "chunks" / "chunk-v2.js").write_text("console.log('v2');", encoding="utf-8")
    (out_dir / "index.html").write_text("<html>v2</html>", encoding="utf-8")
    res3 = fc.sync_uprizeos_web(fake_home, allow_remote=False)
    assert res3["status"] == "converged"
    assert res3["changed"] is True
    assert "index.html" in res3["changed_files"]
    assert "_next/static/chunks/chunk-v1.js" in res3["removed_files"]
    assert (dst_dir / "index.html").read_text(encoding="utf-8") == "<html>v2</html>"
    assert (dst_dir / "_next" / "static" / "chunks" / "chunk-v2.js").is_file()
    assert not (dst_dir / "_next" / "static" / "chunks" / "chunk-v1.js").exists()


def test_fleet_checkin_syncs_uprizeos_web_from_release_tarball_and_offline_resilience(tmp_path: Path):
    import hashlib
    import urllib.error

    fc = _load("awnix_fc_uprize_remote_test", "awnix-fleet-checkin")
    fake_home = tmp_path / "home"
    dst_dir = fake_home / ".local" / "share" / "awnix" / "uprizeos-web"

    tar_v1 = _make_uprizeos_tar_gz(
        {
            "uprizeos-web/index.html": b"<html>remote-v1</html>",
            "uprizeos-web/_next/static/chunks/app-v1.js": b"window.__V=1;",
        }
    )
    sha_v1 = hashlib.sha256(tar_v1).hexdigest()
    requested_urls: List[str] = []

    def opener_v1(req, _timeout):
        url = req.full_url
        requested_urls.append(url)
        if url == fc.DEFAULT_UPRIZEOS_WEB_SHA_URL:
            return _FakeHttpResponse(200, f"{sha_v1}  uprizeos-web.tar.gz\n".encode("utf-8"))
        if url == fc.DEFAULT_UPRIZEOS_WEB_TAR_URL:
            return _FakeHttpResponse(200, tar_v1)
        raise AssertionError(f"unexpected url: {url}")

    # 1. Remote tarball + .sha256 verification converges atomically (stripping top dir)
    r1 = fc.sync_uprizeos_web(fake_home, http_opener=opener_v1)
    assert r1["mode"] == "remote"
    assert r1["status"] == "converged"
    assert r1["changed"] is True
    assert r1["sha256"] == sha_v1
    assert (dst_dir / "index.html").read_bytes() == b"<html>remote-v1</html>"
    assert (dst_dir / "_next" / "static" / "chunks" / "app-v1.js").read_bytes() == b"window.__V=1;"

    # 2. Second pass sees matching .sha256 and skips tarball download completely
    requested_urls.clear()
    r2 = fc.sync_uprizeos_web(fake_home, http_opener=opener_v1)
    assert r2["status"] == "up_to_date"
    assert r2["changed"] is False
    assert requested_urls == [fc.DEFAULT_UPRIZEOS_WEB_SHA_URL]

    # 3. SHA-256 mismatch fails closed and preserves existing bundle untouched
    bad_tar = _make_uprizeos_tar_gz({"./index.html": b"<html>tampered</html>"})

    def opener_bad_sha(req, _timeout):
        if req.full_url.endswith(".sha256"):
            return _FakeHttpResponse(200, f"{'0' * 64}  uprizeos-web.tar.gz\n".encode("utf-8"))
        return _FakeHttpResponse(200, bad_tar)

    r_bad_sha = fc.sync_uprizeos_web(fake_home, http_opener=opener_bad_sha)
    assert r_bad_sha["status"] == "error"
    assert r_bad_sha["changed"] is False
    assert r_bad_sha["preserved_existing"] is True
    assert "sha256_mismatch" in r_bad_sha["error"]
    assert (dst_dir / "index.html").read_bytes() == b"<html>remote-v1</html>"

    # 4. Unsafe archive (symlink / traversal / missing index.html) fails closed & preserves existing bundle
    evil_tar = _make_uprizeos_tar_gz({"./index.html": b"<html>ok</html>"}, symlink_name="./leak")

    def opener_evil(req, _timeout):
        if req.full_url.endswith(".sha256"):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return _FakeHttpResponse(200, evil_tar)

    r_evil = fc.sync_uprizeos_web(fake_home, http_opener=opener_evil)
    assert r_evil["status"] == "error"
    assert r_evil["changed"] is False
    assert (dst_dir / "index.html").read_bytes() == b"<html>remote-v1</html>"

    # 5. Offline / network error preserves existing bundle untouched
    def opener_offline(req, _timeout):
        raise urllib.error.URLError("network unreachable")

    r_off = fc.sync_uprizeos_web(fake_home, http_opener=opener_offline)
    assert r_off["status"] == "offline"
    assert r_off["changed"] is False
    assert r_off["preserved_existing"] is True
    assert (dst_dir / "index.html").read_bytes() == b"<html>remote-v1</html>"

    # 6. Flat tarball layout without .sha256 sidecar (HTTP 404) still converges cleanly & prunes old chunks
    tar_v2 = _make_uprizeos_tar_gz(
        {
            "./index.html": b"<html>remote-v2</html>",
            "./_next/static/chunks/app-v2.js": b"window.__V=2;",
        }
    )

    def opener_v2_no_sha(req, _timeout):
        if req.full_url.endswith(".sha256"):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return _FakeHttpResponse(200, tar_v2)

    r_v2 = fc.sync_uprizeos_web(fake_home, http_opener=opener_v2_no_sha)
    assert r_v2["status"] == "converged"
    assert r_v2["changed"] is True
    assert (dst_dir / "index.html").read_bytes() == b"<html>remote-v2</html>"
    assert (dst_dir / "_next" / "static" / "chunks" / "app-v2.js").is_file()
    assert not (dst_dir / "_next" / "static" / "chunks" / "app-v1.js").exists()


def test_fleet_checkin_restarts_uprize_desktop_only_when_active_and_web_changed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import hashlib
    import urllib.error

    fc = _load("awnix_fc_uprize_restart_test", "awnix-fleet-checkin")
    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    desktop_cfg = fake_home / ".config" / "awnix" / "desktop.json"
    desktop_cfg.write_text(json.dumps({"layout_mode": "command", "top_bar_mode": "single"}), encoding="utf-8")

    src_repo = tmp_path / "src-aitheros-ui"
    (src_repo / "desktop" / "linux").mkdir(parents=True)
    (src_repo / "desktop" / "linux" / "awnix-uprize-desktop").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (src_repo / "desktop" / "linux" / "awnix-uprize-desktop.service").write_text("[Unit]\nDescription=Uprize\n", encoding="utf-8")

    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.delenv("AITHER_FLEET_RING", raising=False)
    monkeypatch.setenv("AITHER_UPRIZEOS_WEB_ENABLED", "1")
    monkeypatch.setattr(fc.shutil, "which", lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None)

    uprize_active = {"value": True}
    restarted_units: List[str] = []

    def fake_run_cmd(argv, timeout=45, env=None):
        if argv and argv[0] == "systemctl":
            if "is-active" in argv:
                unit = argv[-1]
                if unit == "awnix-uprize-desktop.service":
                    return (0, "active", "") if uprize_active["value"] else (3, "inactive", "")
                return (3, "inactive", "")
            if "restart" in argv:
                restarted_units.append(argv[-1])
            return (0, "", "")
        return fc._default_run_cmd(argv, timeout=timeout, env=env)

    tar_v1 = _make_uprizeos_tar_gz({"uprizeos-web/index.html": b"<html>v1</html>"})
    sha_v1 = hashlib.sha256(tar_v1).hexdigest()

    def opener_ok(req, _timeout):
        if req.full_url.endswith(".sha256"):
            return _FakeHttpResponse(200, f"{sha_v1}\n".encode("utf-8"))
        return _FakeHttpResponse(200, tar_v1)

    # 1. Active awnix-uprize-desktop.service + changed bundle -> restarts once, preserves layout_mode
    rc1, rec1 = fc.run_checkin(
        trigger="manual",
        source_dir=src_repo,
        home=fake_home,
        run_cmd=fake_run_cmd,
        uprizeos_web_opener=opener_ok,
        heartbeat_fn=lambda _u, _r, _t: (True, "http_200"),
    )
    assert rc1 == 0
    assert rec1["uprizeos_web"]["status"] == "converged"
    assert restarted_units.count("awnix-uprize-desktop.service") == 1
    assert "awnix-uprize-desktop.service" in rec1["reloaded_units"]
    assert json.loads(desktop_cfg.read_text(encoding="utf-8"))["layout_mode"] == "command"

    # 2. Second run with unchanged bundle -> zero restart of awnix-uprize-desktop.service
    restarted_units.clear()
    rc2, rec2 = fc.run_checkin(
        trigger="timer",
        source_dir=src_repo,
        home=fake_home,
        run_cmd=fake_run_cmd,
        uprizeos_web_opener=opener_ok,
        heartbeat_fn=lambda _u, _r, _t: (True, "http_200"),
    )
    assert rc2 == 0
    assert rec2["uprizeos_web"]["status"] == "up_to_date"
    assert "awnix-uprize-desktop.service" not in restarted_units

    # 3. Bundle changes while awnix-uprize-desktop.service is inactive -> NO restart
    uprize_active["value"] = False
    tar_v2 = _make_uprizeos_tar_gz({"uprizeos-web/index.html": b"<html>v2</html>"})
    sha_v2 = hashlib.sha256(tar_v2).hexdigest()

    def opener_v2(req, _timeout):
        if req.full_url.endswith(".sha256"):
            return _FakeHttpResponse(200, f"{sha_v2}\n".encode("utf-8"))
        return _FakeHttpResponse(200, tar_v2)

    restarted_units.clear()
    rc3, rec3 = fc.run_checkin(
        trigger="manual",
        source_dir=src_repo,
        home=fake_home,
        run_cmd=fake_run_cmd,
        uprizeos_web_opener=opener_v2,
        heartbeat_fn=lambda _u, _r, _t: (True, "http_200"),
    )
    assert rc3 == 0
    assert rec3["uprizeos_web"]["status"] == "converged"
    assert "awnix-uprize-desktop.service" not in restarted_units

    # 4. When service IS active and ONLY uprizeos-web changes, service restarts once
    uprize_active["value"] = True
    tar_v3 = _make_uprizeos_tar_gz({"uprizeos-web/index.html": b"<html>v3</html>"})
    sha_v3 = hashlib.sha256(tar_v3).hexdigest()

    def opener_v3(req, _timeout):
        if req.full_url.endswith(".sha256"):
            return _FakeHttpResponse(200, f"{sha_v3}\n".encode("utf-8"))
        return _FakeHttpResponse(200, tar_v3)

    restarted_units.clear()
    rc4, rec4 = fc.run_checkin(
        trigger="timer",
        source_dir=src_repo,
        home=fake_home,
        run_cmd=fake_run_cmd,
        uprizeos_web_opener=opener_v3,
        heartbeat_fn=lambda _u, _r, _t: (True, "http_200"),
    )
    assert rc4 == 0
    assert rec4["uprizeos_web"]["status"] == "converged"
    assert restarted_units == ["awnix-uprize-desktop.service"]

    # 5. Offline tarball failure leaves v3 bundle intact and skips restart even if service is active
    def opener_fail(req, _timeout):
        raise urllib.error.URLError("offline")

    restarted_units.clear()
    rc5, rec5 = fc.run_checkin(
        trigger="timer",
        source_dir=src_repo,
        home=fake_home,
        run_cmd=fake_run_cmd,
        uprizeos_web_opener=opener_fail,
        heartbeat_fn=lambda _u, _r, _t: (True, "http_200"),
    )
    assert rc5 == 0
    assert rec5["uprizeos_web"]["status"] == "offline"
    assert "awnix-uprize-desktop.service" not in restarted_units
    assert (fake_home / ".local" / "share" / "awnix" / "uprizeos-web" / "index.html").read_bytes() == b"<html>v3</html>"


def test_uprize_desktop_selects_chromium_webgl_when_webkit_missing_and_honors_native_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Regression: absent WebKitGTK 6.0 on bootc must select Chromium WebGL2, NEVER 2D Cairo wireframe."""
    ud = _load("awnix_uprize_no_webkit_webgl_test", "awnix-uprize-desktop")

    # 1. Pure renderer selection matrix
    assert ud.select_desktop_renderer(
        native_fallback=False,
        webkit_available=False,
        gtk_available=True,
        chromium_bin="/usr/bin/chromium-browser",
        target_mode="local",
        target_url="http://127.0.0.1:47940/",
    ) == "chromium-webgl"

    # Remote Pages fallback URL also uses Chromium WebGL when local bundle is missing
    assert ud.select_desktop_renderer(
        native_fallback=False,
        webkit_available=False,
        gtk_available=True,
        chromium_bin="/usr/bin/chromium-browser",
        target_mode="pages",
        target_url="https://uprize.aitherium.com/",
    ) == "chromium-webgl"

    # Explicit --native-fallback still selects native-cairo
    assert ud.select_desktop_renderer(
        native_fallback=True,
        webkit_available=False,
        gtk_available=True,
        chromium_bin="/usr/bin/chromium-browser",
        target_mode="local",
        target_url="http://127.0.0.1:47940/",
    ) == "native-cairo"

    # WebKit takes priority when installed
    assert ud.select_desktop_renderer(
        native_fallback=False,
        webkit_available=True,
        gtk_available=True,
        chromium_bin="/usr/bin/chromium-browser",
        target_mode="local",
        target_url="http://127.0.0.1:47940/",
    ) == "webkit"

    # Only falls back to Cairo if NEITHER WebKit nor Chromium exists
    assert ud.select_desktop_renderer(
        native_fallback=False,
        webkit_available=False,
        gtk_available=True,
        chromium_bin="",
        target_mode="local",
        target_url="http://127.0.0.1:47940/",
    ) == "native-cairo"

    # 2. Chromium WebGL2 flags & embed CSS/bridge injection contract
    argv = ud.build_chromium_webgl_argv(
        "/usr/lib64/chromium-browser/chromium-browser",
        49123,
        tmp_path / "profile",
        width=1920,
        height=1200,
    )
    assert "--headless=new" in argv
    assert "--enable-webgl" in argv
    assert "--ignore-gpu-blocklist" in argv
    assert "--use-gl=angle" in argv
    assert "--use-angle=gl-egl" in argv
    assert "--ozone-platform=headless" in argv
    assert "--remote-debugging-port=49123" in argv

    inject_js = ud.build_chromium_embed_inject_js(keep_web_bars=False)
    assert "window.uprizeNative" in inject_js
    assert "__uprizeCdpBridge" in inject_js
    assert "header[data-os-hit]" in inject_js
    assert "footer[data-os-hit]" in inject_js
    assert "display: none" in inject_js

    # 3. End-to-end main() dispatch when WebKit is None and Chromium is present
    web_dir = tmp_path / "uprizeos-web"
    web_dir.mkdir(parents=True)
    (web_dir / "index.html").write_text("<html><body>UprizeOS 3D</body></html>", encoding="utf-8")

    chosen: List[tuple] = []

    class _FakeChromiumApp:
        def __init__(self, args, *, chromium_bin, local_url="", runtime_info=None):
            self._need_native_fallback = False
            chosen.append(("chromium-webgl", chromium_bin, str(args.url), local_url))
            if runtime_info is not None:
                runtime_info.update({"renderer": "chromium-webgl-layershell", "webgl": True})

        def run(self, _argv):
            return 0

    class _FakeNativeApp:
        def __init__(self, args, *, runtime_info=None):
            chosen.append(("native-cairo", str(args.url)))
            if runtime_info is not None:
                runtime_info.update({"renderer": "native-cairo", "webgl": False})

        def run(self, _argv):
            return 0

    monkeypatch.setattr(ud, "_GTK_AVAILABLE", True)
    monkeypatch.setattr(ud, "_WEBKIT_AVAILABLE", False)
    monkeypatch.setattr(ud, "WebKit", None)
    monkeypatch.setattr(ud, "resolve_chromium_binary", lambda explicit="": "/usr/bin/chromium-browser")
    monkeypatch.setattr(ud, "UprizeChromiumWebGLApp", _FakeChromiumApp, raising=False)
    monkeypatch.setattr(ud, "UprizeNativeSpatialApp", _FakeNativeApp, raising=False)

    # Default launch with WebKit=None -> MUST pick chromium-webgl (NOT native-cairo)
    rc_webgl = ud.main(["--web-dir", str(web_dir), "--port", "0"])
    assert rc_webgl == 0
    assert len(chosen) == 1
    assert chosen[0][0] == "chromium-webgl"
    assert chosen[0][1] == "/usr/bin/chromium-browser"
    assert chosen[0][2].startswith("http://127.0.0.1:")

    # Explicit --native-fallback -> MUST still work and select native-cairo
    chosen.clear()
    rc_fb = ud.main(["--web-dir", str(web_dir), "--port", "0", "--native-fallback"])
    assert rc_fb == 0
    assert len(chosen) == 1
    assert chosen[0][0] == "native-cairo"


def test_uprize_desktop_cairo_cpu_calm_occlusion_health_and_loopback_ws(tmp_path: Path):
    """Verify Cairo fallback CPU throttle, occlusion detection, /health renderer metadata, and stdlib WS."""
    import base64
    import hashlib
    import struct

    ud = _load("awnix_uprize_perf_ws_test", "awnix-uprize-desktop")

    # 1. Cairo fallback timer is calm (>= 200ms) and caches static background surface
    assert ud.NATIVE_CAIRO_ANIM_INTERVAL_MS >= 200
    src = (LINUX_DIR / "awnix-uprize-desktop").read_text(encoding="utf-8")
    assert "_bg_cache_surface" in src
    assert "GLib.timeout_add(45," not in src

    # 2. Occlusion detection (pauses background rendering when a large/fullscreen app covers desktop)
    assert ud.is_desktop_occluded(
        clients=[{"mapped": True, "workspace": {"id": 1}, "class": "antigravity", "title": "IDE", "size": [1890, 1090]}],
        active_ws=1,
        monitor_size=(1920, 1200),
    ) is True
    assert ud.is_desktop_occluded(
        clients=[{"mapped": True, "workspace": {"id": 1}, "class": "antigravity", "title": "IDE", "size": [1890, 1090]}],
        active_ws=2,
        monitor_size=(1920, 1200),
    ) is False
    assert ud.is_desktop_occluded(
        clients=[{"mapped": True, "workspace": {"id": 3}, "class": "Desk", "title": "AitherShell — Terminal", "size": [1200, 700]}],
        active_ws=3,
        monitor_size=(1920, 1200),
    ) is False

    # 3. /health exposes renderer & webgl status while preserving legacy keys
    runtime_info = {"renderer": "chromium-webgl-layershell", "webgl": True, "webgl_renderer": "ANGLE (AMD Radeon 890M)"}
    srv = ud.UprizeLocalWebServer(web_dir=None, port=0, runtime_info=runtime_info)
    base = srv.start()
    try:
        with urllib.request.urlopen(base + "health", timeout=2.0) as r:
            h = json.loads(r.read().decode("utf-8"))
        assert h["ok"] is True
        assert h["service"] == "awnix-uprize-desktop"
        assert h["renderer"] == "chromium-webgl-layershell"
        assert h["webgl"] is True
    finally:
        srv.stop()

    # 4. Pure-stdlib _LoopbackWebSocket rejects non-loopback hosts and exchanges large frames cleanly
    with pytest.raises(ValueError):
        ud._LoopbackWebSocket("ws://evil.example.com:9222/devtools/page/1")

    ws_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    ws_srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ws_srv.bind(("127.0.0.1", 0))
    ws_port = ws_srv.getsockname()[1]
    ws_srv.listen(1)
    big_reply = "A" * 70000  # forces 64-bit RFC 6455 extended payload length

    def _serve_ws():
        conn, _ = ws_srv.accept()
        try:
            req = b""
            while b"\r\n\r\n" not in req:
                req += conn.recv(4096)
            key = ""
            for line in req.decode("latin1").split("\r\n"):
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
            conn.sendall(
                f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode()
            )
            # Read 1 masked client frame
            h2 = conn.recv(2)
            plen = h2[1] & 0x7F
            mask = conn.recv(4)
            data = conn.recv(plen)
            decoded = bytes(b ^ mask[i & 3] for i, b in enumerate(data)).decode("utf-8")
            assert decoded == "ping-uprize"
            # Send 64-bit extended text frame back
            raw = big_reply.encode("utf-8")
            conn.sendall(bytes([0x81, 127]) + struct.pack("!Q", len(raw)) + raw)
        finally:
            conn.close()

    t = threading.Thread(target=_serve_ws, daemon=True)
    t.start()
    try:
        client = ud._LoopbackWebSocket(f"ws://127.0.0.1:{ws_port}/devtools/page/test", timeout=3.0)
        try:
            client.send_text("ping-uprize")
            got = client.recv_text(timeout=3.0)
            assert got == big_reply
        finally:
            client.close()
    finally:
        t.join(timeout=2.0)
        ws_srv.close()

    # 5. Dedicated Hyprland backdrop rule file is present and LF-clean
    backdrop_conf = LINUX_DIR / "hypr-conf.d" / "91-uprize-backdrop.conf"
    assert backdrop_conf.is_file()
    raw_conf = backdrop_conf.read_bytes()
    assert b"\r\n" not in raw_conf
    assert "layerrule = noanim, ^awnix-uprize-desktop$" in raw_conf.decode("utf-8")


def test_uprize_local_server_strips_uprizeos_basepath_for_next_chunks_and_api(tmp_path):
    """Next.js static exports built with basePath='/uprizeos' MUST serve CSS/JS chunks & APIs 200 OK."""
    import json
    import urllib.request

    ud = _load("uprize_desktop_basepath_test", "awnix-uprize-desktop")
    web_dir = tmp_path / "uprizeos-web"
    chunks = web_dir / "_next" / "static" / "chunks"
    chunks.mkdir(parents=True)
    (web_dir / "index.html").write_text(
        '<!doctype html><link rel="stylesheet" href="/uprizeos/_next/static/chunks/app.css"/>',
        encoding="utf-8",
    )
    (chunks / "app.css").write_text("body{background:#030508;color:#fff;}", encoding="utf-8")
    (chunks / "app.js").write_text("console.log('uprize');", encoding="utf-8")

    srv = ud.UprizeLocalWebServer(web_dir, port=0)
    base = srv.start()
    try:
        with urllib.request.urlopen(f"{base}uprizeos/_next/static/chunks/app.css", timeout=3.0) as r:
            assert r.status == 200
            assert "text/css" in (r.headers.get("Content-Type") or "")
            assert b"#030508" in r.read()
        with urllib.request.urlopen(f"{base}uprizeos/_next/static/chunks/app.js", timeout=3.0) as r:
            assert r.status == 200
            assert "javascript" in (r.headers.get("Content-Type") or "")
        with urllib.request.urlopen(f"{base}uprizeos/api/platform-pulse", timeout=3.0) as r:
            assert r.status == 200
            data = json.loads(r.read().decode("utf-8"))
            assert data.get("ok") is True
    finally:
        srv.stop()


def test_uprize_local_server_fallback_html_and_win_invalid_route(tmp_path: Path):
    """GET / serves calm-obsidian fallback HTML when web_dir is None and /api/win/<bad> returns 400."""
    import urllib.error
    import urllib.parse
    import urllib.request

    ud = _load("uprize_desktop_fallback_and_win_test", "awnix-uprize-desktop")
    srv = ud.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start()
    try:
        with urllib.request.urlopen(base, timeout=3.0) as r:
            assert r.status == 200
            assert "text/html" in (r.headers.get("Content-Type") or "")
            html = r.read().decode("utf-8")
        low = html.lower()
        assert "#111214" in low
        assert "#16181c" in low
        assert "#6ea8fe" in low
        assert "win-controls" in html
        assert "btn-win-close" in html
        assert "awnix-modal" in html
        assert "showConfirmModal" in html or "showInputModal" in html

        with urllib.request.urlopen(f"{base}workspace", timeout=3.0) as r_spa:
            assert r_spa.status == 200
            assert "win-controls" in r_spa.read().decode("utf-8")

        with pytest.raises(urllib.error.HTTPError) as exc_404:
            urllib.request.urlopen(f"{base}missing-asset.js", timeout=3.0)
        assert exc_404.value.code == 404

        with pytest.raises(urllib.error.HTTPError) as exc_api_404:
            urllib.request.urlopen(f"{base}api/unknown", timeout=3.0)
        assert exc_api_404.value.code == 404

        # Raw TCP path traversal must return 403 even when web_dir is None
        parsed_base = urllib.parse.urlparse(base)
        for trav_path in ("/../etc/passwd", "/%2e%2e/etc/passwd", "/uprizeos/../etc/passwd", "/%2e%2e%5cetc%5cpasswd"):
            with socket.create_connection((parsed_base.hostname, parsed_base.port), timeout=3.0) as sock:
                sock.sendall(
                    f"GET {trav_path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii")
                )
                resp_head = sock.recv(512).decode("utf-8", errors="replace").splitlines()[0]
            assert " 403 " in resp_head, f"Expected 403 for {trav_path}, got {resp_head!r}"

        req_bad = urllib.request.Request(
            f"{base}api/win/invalid",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_400:
            urllib.request.urlopen(req_bad, timeout=3.0)
        assert exc_400.value.code == 400
        body_400 = json.loads(exc_400.value.read().decode("utf-8"))
        assert body_400.get("ok") is False
        assert "unsupported window control path" in str(body_400.get("error") or "").lower()
    finally:
        srv.stop()

    # Static web_dir HTML also injects win-controls when absent
    web_dir = tmp_path / "uprizeos-web"
    web_dir.mkdir(parents=True)
    (web_dir / "index.html").write_text("<html><head></head><body><h1>Uprize</h1></body></html>", encoding="utf-8")
    srv2 = ud.UprizeLocalWebServer(web_dir=web_dir, port=0)
    base2 = srv2.start()
    try:
        with urllib.request.urlopen(base2, timeout=3.0) as r2:
            assert r2.status == 200
            html2 = r2.read().decode("utf-8")
        assert "Uprize" in html2
        assert "win-controls" in html2
        assert "btn-win-close" in html2
        assert "awnix-modal" in html2

        with pytest.raises(urllib.error.HTTPError) as exc_api_404_2:
            urllib.request.urlopen(f"{base2}api/unknown", timeout=3.0)
        assert exc_api_404_2.value.code == 404
    finally:
        srv2.stop()


def test_uprize_local_server_exposes_platform_bridge_routes(monkeypatch: pytest.MonkeyPatch):
    """UprizeLocalWebServer mounts awnix_platform_bridge routes cleanly alongside existing routes."""
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    ud = _load("uprize_desktop_platform_bridge_test", "awnix-uprize-desktop")
    srv = ud.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start()
    try:
        for route in (
            "api/apps/catalog",
            "api/platform/summary",
            "api/mcp/tools?limit=6",
            "api/packs-skills?kind=all",
            "api/platform/software-factory",
            "api/theme",
            "api/connect/status?workspace=openaw",
            "api/connect/stack?workspace=openaw",
        ):
            with urllib.request.urlopen(f"{base}{route}", timeout=4.0) as r:
                assert r.status == 200
                doc = json.loads(r.read().decode("utf-8"))
                assert doc.get("ok") is True
        with urllib.request.urlopen(f"{base}api/theme/darkglass.css", timeout=4.0) as r_css:
            assert r_css.status == 200
            assert "text/css" in (r_css.headers.get("Content-Type") or "")
            assert "--dg-bg-deep:" in r_css.read().decode("utf-8")
    finally:
        srv.stop()


