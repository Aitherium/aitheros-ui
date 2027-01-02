"""Unit tests for Unified Single Top Bar (32px), Zen vs Command layout mode, and config preservation."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import tempfile
from pathlib import Path


LINUX_DIR = Path(__file__).resolve().parent.parent
AITHER_DESKTOP_BIN = LINUX_DIR / "aither-desktop"
BARS_SYNC_BIN = LINUX_DIR / "awnix-bars-sync"
WIN_STRIP_BIN = LINUX_DIR / "awnix-window-strip"
WAYBAR_JSONC = LINUX_DIR / "waybar.jsonc"
WAYBAR_UNIFIED_JSONC = LINUX_DIR / "waybar-unified.jsonc"
WAYBAR_UNIFIED_CSS = LINUX_DIR / "waybar-unified.css"
WAYBAR_SERVICE = LINUX_DIR / "awnix-waybar-top.service"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_aither_desktop_preserves_unknown_keys_and_string_theme():
    ad = _load("aither_desktop_mod_test", AITHER_DESKTOP_BIN)
    # 12 curated themes + legacy aliases must all be in PRESETS
    for key in (
        "aitherium-obsidian", "tokyo-night", "catppuccin-mocha", "gruvbox", "nord",
        "rose-pine", "kanagawa", "everforest", "matte-black", "ethereal",
        "solarized-dark", "daylight", "aither-dark", "obsidian-gold",
    ):
        assert key in ad.PRESETS

    with tempfile.TemporaryDirectory(prefix="awnix-ad-") as td:
        home = Path(td)
        cfg_path = home / ".config" / "awnix" / "desktop.json"
        wb_dir = home / ".config" / "waybar"
        th_dir = home / ".config" / "awnix" / "theme"
        cfg_path.parent.mkdir(parents=True)
        cfg_path.write_text(json.dumps({
            "schema": 1,
            "brand": "GargBot",
            "tenant": "tnt_garg",
            "theme": "gargbot",
            "top_bar_mode": "single",
            "left_rail_pinned": True,
            "left_rail_mode": "push",
            "left_rail_width": 248,
            "modules": {"left_rail": True, "bottom_dock": False},
        }), encoding="utf-8")

        loaded = ad.load_config(cfg_path)
        assert loaded["brand"] == "GargBot"
        assert loaded["tenant"] == "tnt_garg"
        assert loaded["theme"] == "gargbot"
        assert loaded["left_rail_width"] == 248

        # Toggling to Zen MUST preserve string "gargbot" theme, unknown keys, and keep optional bottom_dock OFF by default!
        res_zen = ad.apply_layout_command(
            "zen", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=False,
        )
        assert res_zen["zen"] is True
        saved_zen = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved_zen["schema"] == 3
        assert saved_zen["layout_mode"] == "zen"
        assert saved_zen["theme"] == "gargbot"
        assert saved_zen["brand"] == "GargBot"
        assert saved_zen["modules"]["left_rail"] is False
        assert saved_zen["modules"]["mmo_hotbar"] is False
        assert saved_zen["modules"]["bottom_dock"] is False
        assert saved_zen["modules"]["canvas"] is False

        # Toggling back to Command restores rail/canvas and default-ON Action Bar while keeping optional bottom_dock OFF!
        res_cmd = ad.apply_layout_command(
            "command", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=False,
        )
        assert res_cmd["zen"] is False
        saved_cmd = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved_cmd["layout_mode"] == "command"
        assert saved_cmd["theme"] == "gargbot"
        assert saved_cmd["modules"]["left_rail"] is True
        assert saved_cmd["modules"]["mmo_hotbar"] is True
        assert saved_cmd["modules"]["bottom_dock"] is False
        assert saved_cmd["modules"]["canvas"] is True


def test_dynamic_addreserved_and_topbar_sync():
    ad = _load("aither_desktop_tb_test", AITHER_DESKTOP_BIN)
    assert ad.build_addreserved_cmd(zen=True, monitor_name="eDP-1") == ["hyprctl", "keyword", "monitor", "eDP-1,addreserved,0,0,0,0"]
    assert ad.build_addreserved_cmd(zen=False, monitor_name="eDP-1") == ["hyprctl", "keyword", "monitor", "eDP-1,addreserved,0,56,0,0"]

    with tempfile.TemporaryDirectory(prefix="awnix-wb-sync-") as td:
        home = Path(td)
        wb_dir = home / ".config" / "waybar"
        th_dir = home / ".config" / "awnix" / "theme"
        cfg = ad.load_config(home / "missing.json")
        cfg["top_bar_mode"] = "single"
        mode = ad.apply_topbar_mode(cfg, reload_services=False, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR)
        assert mode == "single"
        synced_single = json.loads((wb_dir / "config.jsonc").read_text(encoding="utf-8"))
        assert synced_single["height"] == 32
        # Unified single bar delegates modules-left to native awnix-stage Stage Top Bar while retaining fallback module defs
        assert synced_single["modules-left"] == []
        assert "custom/win-0" in synced_single
        assert (th_dir / "waybar.css").read_text(encoding="utf-8") == (th_dir / "waybar-unified.css").read_text(encoding="utf-8")

        cfg["top_bar_mode"] = "dual"
        mode2 = ad.apply_topbar_mode(cfg, reload_services=False, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR)
        assert mode2 == "dual"
        synced_dual = json.loads((wb_dir / "config.jsonc").read_text(encoding="utf-8"))
        assert synced_dual["height"] == 30
        assert "custom/win-0" not in synced_dual["modules-left"]


def test_waybar_configs_parity_and_click_handlers():
    dual = json.loads(WAYBAR_JSONC.read_text(encoding="utf-8"))
    uni = json.loads(WAYBAR_UNIFIED_JSONC.read_text(encoding="utf-8"))

    assert dual["height"] == 30
    assert uni["height"] == 32
    assert uni["modules-left"] == [], "Unified single bar hands modules-left to native awnix-stage Stage Top Bar"
    for slot in ("custom/nav-left", "custom/win-0", "custom/win-1", "custom/win-2", "custom/win-3", "custom/nav-right"):
        assert slot in uni
    for overflow_slot in ("custom/win-4", "custom/win-5"):
        assert overflow_slot not in uni["modules-left"]
    assert "--unified" in uni["custom/nav-left"]["exec"]
    assert "--unified" in uni["custom/nav-right"]["exec"]
    for idx in range(4):
        assert "max-length" not in uni[f"custom/win-{idx}"], (
            f"custom/win-{idx} must omit Waybar max-length so GTK3 never crushes tabs to '[◧ …]'"
        )

    for cfg in (dual, uni):
        assert "awnix-control-center --tab wifi" in cfg["network"]["on-click"]
        assert "awnix-control-center --tab bluetooth" in cfg["bluetooth"]["on-click"]
        assert "awnix-control-center --tab audio" in cfg["pulseaudio"]["on-click"]
        assert "awnix-control-center --tab display" in cfg["battery"]["on-click"]
        assert "awnix-power" in cfg["battery"]["on-click-right"]
        assert "awnix-theme-studio" in cfg["custom/theme"]["on-click"]
        assert "awnix-theme next" in cfg["custom/theme"]["on-click-right"]
        assert "('minimal','zen')" in cfg["custom/layout"]["exec"]
        assert "aither-desktop toggle-layout" in cfg["custom/layout"]["on-click"]
        assert "awnix-shell-mode workspace-pill" in cfg["custom/workspace"]["exec"]
        assert "awnix-shell-mode workspace-menu" in cfg["custom/workspace"]["on-click"]

    assert "awnix-control-center" in dual["custom/workspace"]["on-click-right"]
    assert "awnix-palette" in uni["custom/workspace"]["on-click-right"]
    assert "awnix-radial" in uni["custom/workspace"]["on-click-middle"]
    assert "layer-next --unified" in uni["custom/nav-left"]["on-click"]
    assert "awnix-stage toggle" in uni["custom/nav-left"]["on-click-right"]
    uni_raw = WAYBAR_UNIFIED_JSONC.read_text(encoding="utf-8")
    assert "move-prev" not in uni_raw and "move-next" not in uni_raw

    assert "\uf30a" not in uni_raw
    assert "◈" in uni["custom/menu"]["format"]

    css_uni = WAYBAR_UNIFIED_CSS.read_text(encoding="utf-8")
    assert "#F472B6" in css_uni
    assert "#custom-win-0" in css_uni
    assert "min-height: 32px;" in css_uni


def test_awnix_bars_sync_and_window_strip_unified():
    bs = _load("awnix_bars_sync_test", BARS_SYNC_BIN)
    ws = _load("awnix_window_strip_test", WIN_STRIP_BIN)

    with tempfile.TemporaryDirectory(prefix="awnix-bs-") as td:
        home = Path(td)
        cfg_p = home / "desktop.json"
        cfg_p.write_text(json.dumps({"layout_mode": "zen", "top_bar_mode": "single"}), encoding="utf-8")
        assert bs.read_desktop_modes(cfg_p) == (True, "single")
        cfg_p.write_text(json.dumps({"layout_mode": "minimal", "top_bar_mode": "dual"}), encoding="utf-8")
        assert bs.read_desktop_modes(cfg_p) == (True, "dual")
        cfg_p.write_text(json.dumps({"layout_mode": "command", "top_bar_mode": "single"}), encoding="utf-8")
        assert bs.read_desktop_modes(cfg_p) == (False, "single")

        assert bs.sync_waybar_files("single", home=home, script_dir=LINUX_DIR) is True
        assert json.loads((home / ".config" / "waybar" / "config.jsonc").read_text(encoding="utf-8"))["height"] == 32

    payload = ws.format_slot_payload(
        {"address": "0x1", "ws_id": 1, "ws_name": "1", "x": 0, "y": 0, "class": "foot", "title": "A & B <Very Long> Terminal Title"},
        n_vis=4, compact=False, unified=True, active_addr="0x1", active_ws=1,
    )
    assert "active" in payload["class"]
    assert "unified" in payload["class"]
    assert "&amp;" in payload["text"]
    assert "&amp;" in payload["tooltip"]
    assert "&lt;" in payload["tooltip"]
    assert ws.VISIBLE_SLOTS_UNIFIED == 4

    sm_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "Mic & Aither Voice LIVE" not in sm_src
    assert "Mic & Voice Menu" not in sm_src
    assert "Webcam & Screen disabled" not in sm_src
    assert "Mic &amp; Aither Voice LIVE" in sm_src
    assert "Mic &amp; Voice Menu" in sm_src


def test_m1_all_files_portability_brand_and_lf_endings():
    m1_files = [
        LINUX_DIR / "awnix-control-center",
        LINUX_DIR / "awnix-control-center.service",
        LINUX_DIR / "awnode.service",
        LINUX_DIR / "awnix-theme-studio",
        LINUX_DIR / "awnix-theme-studio.desktop",
        LINUX_DIR / "awnix-theme",
        LINUX_DIR / "tokens" / "themes_12.json",
        AITHER_DESKTOP_BIN,
        WAYBAR_JSONC,
        WAYBAR_UNIFIED_JSONC,
        WAYBAR_UNIFIED_CSS,
        WAYBAR_SERVICE,
        BARS_SYNC_BIN,
        WIN_STRIP_BIN,
    ]
    for p in m1_files:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {p}"
        txt = raw.decode("utf-8")
        assert "/home/wzns" not in txt, f"/home/wzns found in {p}"
        assert "/run/user/1000" not in txt, f"/run/user/1000 found in {p}"
        assert "Aether" not in txt, f"Misspelled Aether found in {p}"


def test_zen_mode_stops_mmo_hotbar_and_closes_redundant_embed_taskbar():
    from unittest import mock

    ad = _load("aither_desktop_zen_stop_test", AITHER_DESKTOP_BIN)
    with tempfile.TemporaryDirectory(prefix="awnix-zen-live-") as td:
        home = Path(td)
        cfg_path = home / ".config" / "awnix" / "desktop.json"
        wb_dir = home / ".config" / "waybar"
        th_dir = home / ".config" / "awnix" / "theme"
        cfg_path.parent.mkdir(parents=True)
        cfg_path.write_text(json.dumps({"schema": 1, "layout_mode": "command", "top_bar_mode": "single"}), encoding="utf-8")

        calls = []
        wm_closed = []
        fake_clients = [
            {"address": "0xos1", "class": "chrome-aitherium.com__os-Default", "title": "AitherOS"},
            {"address": "0xuser1", "class": "foot", "title": "Terminal"},
        ]

        def fake_run(cmd, **_kwargs):
            calls.append(list(cmd))
            return mock.Mock(returncode=0, stdout="")

        def fake_close_window(addr, **kwargs):
            wm_closed.append((addr, bool(kwargs.get("force_allow_chrome"))))
            return {"closed": True}

        with mock.patch.object(ad.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}"), \
             mock.patch.object(ad.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(ad.subprocess, "check_output", return_value=""), \
             mock.patch.object(ad.subprocess, "Popen", return_value=mock.Mock()), \
             mock.patch.object(ad._awnix_wm, "list_clients", return_value=fake_clients), \
             mock.patch.object(ad._awnix_wm, "close_window", side_effect=fake_close_window), \
             mock.patch.object(ad, "focused_monitor_name", return_value="eDP-1"), \
             mock.patch.object(ad, "_api", return_value={"ok": True}):
            res = ad.apply_layout_command(
                "zen", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=True,
            )

        assert res["zen"] is True
        stop_cmds = [c for c in calls if c[:3] == ["systemctl", "--user", "stop"]]
        assert stop_cmds, f"Expected systemctl --user stop, got {calls}"
        flat_stopped = [arg for cmd in stop_cmds for arg in cmd]
        assert "awnix-mmo-hotbar.service" in flat_stopped
        assert "awnix-right-handle.service" in flat_stopped
        assert "awnix-taskbar-top.service" in flat_stopped
        # Zen Mode keeps Stage Manager alive and reclaims 100% bottom height (0px reserve) when optional taskbar is OFF.
        assert "awnix-stage.service" not in flat_stopped
        assert ["hyprctl", "keyword", "monitor", "eDP-1,addreserved,0,0,0,0"] in calls
        assert ("0xos1", True) in wm_closed, (
            f"Zen Mode with optional bottom_dock OFF must close aitherium.com/os taskbar window via awnix_wm, got {wm_closed}"
        )
        assert all(addr != "0xuser1" for addr, _ in wm_closed)

        # When the user explicitly opts into bottom_dock, Zen Mode reserves 56px bottom for the optional taskbar.
        calls.clear()
        wm_closed.clear()
        cfg_opt = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg_opt["bottom_dock_user_enabled"] = True
        cfg_opt["modules"]["bottom_dock"] = True
        cfg_path.write_text(json.dumps(cfg_opt), encoding="utf-8")
        with mock.patch.object(ad.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}"), \
             mock.patch.object(ad.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(ad.subprocess, "check_output", return_value=""), \
             mock.patch.object(ad.subprocess, "Popen", return_value=mock.Mock()), \
             mock.patch.object(ad._awnix_wm, "list_clients", return_value=fake_clients), \
             mock.patch.object(ad._awnix_wm, "close_window", side_effect=fake_close_window), \
             mock.patch.object(ad, "focused_monitor_name", return_value="eDP-1"), \
             mock.patch.object(ad, "_api", return_value={"ok": True}):
            ad.apply_layout_command(
                "zen", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=True,
            )
        assert ["hyprctl", "keyword", "monitor", "eDP-1,addreserved,0,56,0,0"] in calls

        # When the user explicitly disables bottom_dock again, Zen Mode clears bottom reserve and closes taskbar windows.
        calls.clear()
        wm_closed.clear()
        cfg_dis = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg_dis["bottom_dock_user_disabled"] = True
        cfg_path.write_text(json.dumps(cfg_dis), encoding="utf-8")
        with mock.patch.object(ad.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}"), \
             mock.patch.object(ad.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(ad.subprocess, "check_output", return_value=""), \
             mock.patch.object(ad.subprocess, "Popen", return_value=mock.Mock()), \
             mock.patch.object(ad._awnix_wm, "list_clients", return_value=fake_clients), \
             mock.patch.object(ad._awnix_wm, "close_window", side_effect=fake_close_window), \
             mock.patch.object(ad, "focused_monitor_name", return_value="eDP-1"), \
             mock.patch.object(ad, "_api", return_value={"ok": True}):
            ad.apply_layout_command(
                "zen", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=True,
            )
        assert ["hyprctl", "keyword", "monitor", "eDP-1,addreserved,0,0,0,0"] in calls
        assert ("0xos1", True) in wm_closed, (
            f"Zen Mode with bottom_dock disabled must close aitherium.com/os taskbar window via awnix_wm, got {wm_closed}"
        )


def test_waybar_unified_right_bar_matches_dual_bar_and_windows_parity():
    dual = json.loads(WAYBAR_JSONC.read_text(encoding="utf-8"))
    unified = json.loads(WAYBAR_UNIFIED_JSONC.read_text(encoding="utf-8"))
    dual_right = dual["modules-right"]
    unified_right = unified["modules-right"]
    assert unified_right == dual_right, (
        f"waybar-unified.jsonc modules-right drifted from waybar.jsonc:\n"
        f"  unified: {unified_right}\n  dual:    {dual_right}"
    )
    for mod in ("custom/layout", "custom/trio", "custom/sysops", "custom/device", "custom/inbox", "custom/mode"):
        assert mod in unified, f"Missing module definition {mod} in waybar-unified.jsonc"
    for name, cfg in (("waybar.jsonc", dual), ("waybar-unified.jsonc", unified)):
        inbox = cfg["custom/inbox"]
        assert "--waybar-inbox" in inbox["exec"], f"{name} custom/inbox must use awnix-fairy-voice --waybar-inbox"
        assert "--toggle-mute" in inbox["on-click-right"], f"{name} custom/inbox right-click must toggle Fairy DND"
        assert inbox.get("signal") == 12
        trio = cfg["custom/trio"]
        assert "trio-pill" in trio["exec"], f"{name} custom/trio must use awnix-shell-mode trio-pill"
        assert "DEFAULT_AUDIO_SOURCE" in trio["on-click-right"], f"{name} custom/trio right-click must mute mic"
    for css_name in ("waybar.css", "waybar-unified.css", "aither-desktop", "awnix-theme-studio"):
        raw = (LINUX_DIR / css_name).read_text(encoding="utf-8")
        assert "#custom-inbox.dnd" in raw and "#custom-inbox.call-dnd" in raw, f"{css_name} missing DND bell styles"
        assert "#custom-fairy.dnd" in raw and "#custom-fairy.call-dnd" in raw, f"{css_name} missing DND fairy styles"


def test_dual_topbar_zen_mode_switches_to_unified_inline_taskbar_and_restores_dual_in_command():
    """GargBot/dual-bar laptops must never lose their taskbar in Zen Mode."""
    from unittest import mock

    ad = _load("aither_desktop_dual_zen_test", AITHER_DESKTOP_BIN)
    bs = _load("awnix_bars_sync_dual_zen_test", BARS_SYNC_BIN)
    assert bs.effective_bar_mode(is_zen=True, top_bar_mode="dual") == "single"
    assert bs.effective_bar_mode(is_zen=False, top_bar_mode="dual") == "dual"
    assert bs.effective_bar_mode(is_zen=False, top_bar_mode="single") == "single"

    with tempfile.TemporaryDirectory(prefix="awnix-garg-dual-zen-") as td:
        home = Path(td)
        cfg_path = home / ".config" / "awnix" / "desktop.json"
        wb_dir = home / ".config" / "waybar"
        th_dir = home / ".config" / "awnix" / "theme"
        cfg_path.parent.mkdir(parents=True)
        cfg_path.write_text(json.dumps({
            "schema": 1,
            "layout_mode": "command",
            "top_bar_mode": "dual",
            "theme": "gargbot",
            "brand": "GargBot",
            "tenant": "tnt_garg",
        }), encoding="utf-8")

        calls = []

        def fake_run(cmd, **_kwargs):
            calls.append(list(cmd))
            return mock.Mock(returncode=0, stdout="")

        with mock.patch.object(ad.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}"), \
             mock.patch.object(ad.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(ad.subprocess, "check_output", return_value=""), \
             mock.patch.object(ad.subprocess, "Popen", return_value=mock.Mock()), \
             mock.patch.object(ad, "focused_monitor_name", return_value="eDP-1"), \
             mock.patch.object(ad, "_api", return_value={"ok": True}):
            res_zen = ad.apply_layout_command(
                "zen", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=True,
            )

        assert res_zen["zen"] is True
        assert res_zen["top_bar_mode"] == "dual"
        assert res_zen["effective_top_bar_mode"] == "single"
        wb_zen = json.loads((wb_dir / "config.jsonc").read_text(encoding="utf-8"))
        assert wb_zen["height"] == 32
        assert wb_zen["modules-left"] == []
        assert "custom/win-0" in wb_zen and "custom/ws-add" in wb_zen and "custom/minimized" in wb_zen
        assert wb_zen["custom/menu"]["format"] == "◈ GargBot"
        assert ["systemctl", "--user", "restart", "awnix-waybar-top.service"] in calls

        # Returning to Command Mode restores dual waybar.jsonc + Row 2 taskbar
        calls.clear()
        with mock.patch.object(ad.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}"), \
             mock.patch.object(ad.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(ad.subprocess, "check_output", return_value=""), \
             mock.patch.object(ad.subprocess, "Popen", return_value=mock.Mock()), \
             mock.patch.object(ad, "focused_monitor_name", return_value="eDP-1"), \
             mock.patch.object(ad, "_api", return_value={"ok": True}):
            res_cmd = ad.apply_layout_command(
                "command", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=True,
            )

        assert res_cmd["zen"] is False
        assert res_cmd["top_bar_mode"] == "dual"
        assert res_cmd["effective_top_bar_mode"] == "dual"
        wb_cmd = json.loads((wb_dir / "config.jsonc").read_text(encoding="utf-8"))
        assert wb_cmd["height"] == 30
        assert "custom/win-0" not in wb_cmd["modules-left"]
        assert ["systemctl", "--user", "restart", "awnix-waybar-top.service"] in calls
        assert ["systemctl", "--user", "start", "awnix-taskbar-top.service"] in calls


def test_workspace_pill_tooltip_escapes_pango_ampersand():
    """Waybar parses custom tooltip as Pango markup; raw '&' breaks tooltip & spams logs."""
    import xml.etree.ElementTree as ET

    sm = _load("awnix_shell_mode_pango_test", LINUX_DIR / "awnix-shell-mode")
    with tempfile.TemporaryDirectory(prefix="awnix-pango-") as td:
        home = Path(td)
        (home / ".config" / "awnix").mkdir(parents=True)
        payload = sm.workspace_pill_payload(cfg_path=home / ".config" / "awnix" / "desktop.json", home=home)
        tip = payload["tooltip"]
        assert "&amp;" in tip
        ET.fromstring(f"<markup>{tip}</markup>")


def test_tenant_taskbar_url_and_hypr_rules():
    """AitherOS uses dedicated local /embed/taskbar (no collision with :9446 MC); GargBot uses portal embed."""
    import re

    sm = _load("awnix_shell_mode_tb_url_test", LINUX_DIR / "awnix-shell-mode")
    with tempfile.TemporaryDirectory(prefix="awnix-tb-url-") as td:
        home = Path(td)
        cfg = home / ".config" / "awnix" / "desktop.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"brand": "Aitherium", "tenant": "tnt_aitherium"}), encoding="utf-8")
        assert sm.resolve_taskbar_url(cfg_path=cfg, home=home) == "https://app.aitherium.com/embed/taskbar?host=awnix"

        cfg.write_text(json.dumps({"brand": "GargBot", "tenant": "tnt_garg", "portal_url": "https://garg.aitherium.com"}), encoding="utf-8")
        assert sm.resolve_taskbar_url(cfg_path=cfg, home=home) == "https://garg.aitherium.com/embed/taskbar/?host=awnix"

    sm_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "is_os_overlay and bool(addr) and active_addr == addr" not in sm_src, (
        "Never expand bottom dock to 1920x640 on focus (causes solid white wall in Wayland Chromium)"
    )
    assert "mint_external_handoff_url" in sm_src

    assert sm._is_taskbar_class("chrome-127.0.0.1__embed_taskbar-Default") is True
    assert sm._is_taskbar_class("chrome-app.aitherium.com__embed_taskbar-Default") is True
    assert sm._is_taskbar_class("chrome-garg.aitherium.com__embed_taskbar_-Default") is True
    # Must NEVER hijack Mission Control (:9446), AitherOne (:8224), or awcopilot sidepanel as taskbar windows
    assert sm._is_taskbar_class("chrome-127.0.0.1__-Default") is False
    assert sm._is_taskbar_class("chrome-127.0.0.1__copilot_sidepanel.html-Default") is False

    # awnix-layout-mode must NEVER cascade/tile/stack local awcopilot or /embed/taskbar windows
    lm = _load("awnix_layout_mode_ignore_test", LINUX_DIR / "awnix-layout-mode")
    assert lm._is_user_win({"workspace": {"id": 1}, "class": "chrome-127.0.0.1__copilot_sidepanel.html-Default", "mapped": True}, 1) is False
    assert lm._is_user_win({"workspace": {"id": 1}, "class": "chrome-127.0.0.1__embed_taskbar-Default", "mapped": True}, 1) is False
    assert lm._is_user_win({"workspace": {"id": 1}, "class": "foot", "mapped": True}, 1) is True

    uconf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    m = re.search(r"windowrulev2 = pin, class:\^\(([^)]*embed_taskbar[^)]*)\)\$", uconf)
    assert m is not None
    pat = re.compile(f"^{m.group(1)}$")
    assert pat.match("chrome-127.0.0.1__embed_taskbar-Default")
    assert pat.match("chrome-app.aitherium.com__embed_taskbar-Default")
    assert pat.match("chrome-garg.aitherium.com__embed_taskbar_-Default")

    # Local Mission Control /embed/taskbar renders real offline-ready Aither taskbar + title handshake
    mc = _load("awnix_mc_taskbar_embed_test", LINUX_DIR / "awnix-mission-control-server")
    tb_html = mc.render_taskbar_embed_html()
    assert "<title>Aither taskbar</title>" in tb_html
    assert "Aither taskbar · open" in tb_html
    assert "127.0.0.1:47935/windows" in tb_html
    assert "/api/action" in tb_html

    # Canvas/Bead Space toolbar is anchored UP TOP (below top Waybar), never cluttering the bottom edge
    canvas_src = (LINUX_DIR / "awnix-desktop-canvas").read_text(encoding="utf-8")
    assert "dock.set_valign(Gtk.Align.START)" in canvas_src
    assert "dock.set_margin_top(40)" in canvas_src
    assert "dock.set_margin_bottom(72)" not in canvas_src

    # Device & Power pulldown locks horizontal width (no full-screen stretch), uses Dark Glass & clean theme ID parsing
    sm_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "card_scroll.set_hexpand(False)" in sm_src
    assert "card_scroll.set_max_content_width(pop_w)" in sm_src
    assert "dstack.set_hhomogeneous(False)" in sm_src
    assert "sstack.set_hhomogeneous(False)" in sm_src
    assert "stack.set_hhomogeneous(False)" in sm_src
    assert "pe.set_placeholder_text(" not in sm_src
    assert "hp_e.set_placeholder_text(" not in sm_src
    assert "border-top: 2px solid rgba(110, 168, 254" in sm_src
    assert "nmcli dev wifi connect '{_s}'" not in sm_src
    assert "if len(seen_w) >= 5:" not in sm_src
    assert "safe_kind_id = re.sub(" in sm_src, "Pulldown GApplication ID must sanitize colons (e.g. device:wifi)"
    assert "import socket\n" in sm_src, "awnix-shell-mode must import socket at module level"
    assert 'if "secured" in item else' in sm_src, "Wi-Fi row rendering must handle dicts without explicit 'secured' key"
    assert "◫" not in sm_src.split("def _run_workspace_menu_popup")[1], "Workspace menu must not render tofu glyph ◫"

    # Dict-shaped desktop.json['theme'] MUST return preset string, NEVER a 350-char Python dict repr (which blew up popup width to 1357px!)
    with tempfile.TemporaryDirectory(prefix="awnix-theme-dict-") as td_t:
        ht = Path(td_t)
        (ht / ".config" / "awnix").mkdir(parents=True)
        (ht / ".config" / "awnix" / "desktop.json").write_text(
            json.dumps({"theme": {"preset": "aitherium-obsidian", "bg_deep": "#07080b", "accent": "#00e5ff"}}),
            encoding="utf-8",
        )
        assert sm.read_active_theme_id(home=ht) == "aitherium-obsidian"

    # Top bar mode pill is compact ('TP') so nothing clips off the right edge
    for wb_path in (WAYBAR_JSONC, WAYBAR_UNIFIED_JSONC):
        wb = json.loads(wb_path.read_text(encoding="utf-8"))
        assert wb["custom/mode"]["format"] == "TP"
        assert "--tab display" in wb["custom/mode"]["on-click"]


def test_waybar_and_aither_desktop_boot_ordering_immune_to_legacy_awnix_theme_clobber():
    """Prevent post-reboot unstyled Waybar flash:
    1) aither-desktop.service must NOT block on awsh-agent.service (20s+ boot delay).
    2) awnix-waybar-top.service waits for Wayland + aither-desktop.service and loads
       ~/.config/waybar/waybar.css so legacy `awnix-theme ensure` cannot clobber its stylesheet.
    """
    ad_unit = (LINUX_DIR / "aither-desktop.service").read_text(encoding="utf-8")
    wb_unit = WAYBAR_SERVICE.read_text(encoding="utf-8")

    after_lines = [ln for ln in ad_unit.splitlines() if ln.startswith("After=")]
    assert after_lines, "aither-desktop.service must declare After="
    assert all("awsh-agent.service" not in ln for ln in after_lines), (
        f"aither-desktop.service must not wait on slow awsh-agent.service: {after_lines}"
    )

    assert "After=graphical-session.target aither-desktop.service" in wb_unit
    assert "WAYLAND_DISPLAY=wayland-1" in wb_unit
    assert "%t/wayland-1" in wb_unit
    assert "-s %h/.config/waybar/waybar.css" in wb_unit
    assert "-s %h/.config/awnix/theme/waybar.css" not in wb_unit


def test_action_bar_gui_toggles_and_zen_opt_in_persistence():
    """Action Bar / MMO Hotbar must be 1-click toggleable from GUI (no systemctl) and stay ON in Zen when opted in."""
    from unittest import mock

    ad = _load("aither_desktop_action_bar_optin_test", AITHER_DESKTOP_BIN)
    bs = _load("awnix_bars_sync_action_bar_optin_test", BARS_SYNC_BIN)

    with tempfile.TemporaryDirectory(prefix="awnix-actionbar-optin-") as td:
        home = Path(td)
        cfg_path = home / ".config" / "awnix" / "desktop.json"
        wb_dir = home / ".config" / "waybar"
        th_dir = home / ".config" / "awnix" / "theme"
        cfg_path.parent.mkdir(parents=True)
        cfg_path.write_text(
            json.dumps({"schema": 2, "layout_mode": "zen", "ui_shell": "aitheros", "top_bar_mode": "single"}),
            encoding="utf-8",
        )

        # 1. Default in Zen: Action Bar OFF, no user opt-in
        cfg0 = ad.load_config(cfg_path)
        assert cfg0["modules"]["mmo_hotbar"] is False
        assert ad._is_hotbar_wanted(cfg0, has_hotbar_bin=True) is False

        # 2. Toggling Action Bar ON via overlay hotbar-toggle persists mmo_hotbar_user_enabled and works in Zen!
        res_on = ad.apply_overlay_command("hotbar-toggle", cfg_path=cfg_path, home=home, live=False)
        assert res_on["ok"] is True and res_on["hotbar_running"] is True
        cfg_on = ad.load_config(cfg_path)
        assert cfg_on["modules"]["mmo_hotbar"] is True
        assert cfg_on["mmo_hotbar_user_enabled"] is True
        assert cfg_on["modules"]["bottom_dock"] is False
        assert ad._is_hotbar_wanted(cfg_on, has_hotbar_bin=True) is True
        # Native LayerShell exclusive zone owns bottom clearance, so addreserved stays 0px
        assert ad._should_reserve_bottom(cfg_on) is False

        # 3. Switching to Zen (live=True) preserves opted-in Action Bar and does NOT stop awnix-mmo-hotbar.service
        calls = []
        with mock.patch.object(ad.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}"), \
             mock.patch.object(ad.subprocess, "run", side_effect=lambda cmd, **_kw: (calls.append(list(cmd)), mock.Mock(returncode=0, stdout=""))[1]), \
             mock.patch.object(ad.subprocess, "check_output", return_value=""), \
             mock.patch.object(ad.subprocess, "Popen", return_value=mock.Mock()), \
             mock.patch.object(ad, "focused_monitor_name", return_value="eDP-1"), \
             mock.patch.object(ad, "_api", return_value={"ok": True}):
            res_zen = ad.apply_layout_command(
                "zen", cfg_path=cfg_path, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, home=home, live=True,
            )
        assert res_zen["zen"] is True
        saved_zen = json.loads(cfg_path.read_text(encoding="utf-8"))
        assert saved_zen["modules"]["mmo_hotbar"] is True
        assert saved_zen["mmo_hotbar_user_enabled"] is True
        stop_cmds = [c for c in calls if c[:3] == ["systemctl", "--user", "stop"]]
        flat_stopped = [arg for cmd in stop_cmds for arg in cmd]
        assert "awnix-mmo-hotbar.service" not in flat_stopped

        # 4. awnix-bars-sync also preserves opted-in Action Bar on reboot in Zen mode
        bs_state = bs.read_desktop_state(cfg_path)
        assert bs_state["is_zen"] is True
        assert bs_state["mmo_hotbar_user_enabled"] is True
        bs_calls = []
        killed_pats = []
        with mock.patch.object(bs.shutil, "which", side_effect=lambda c: f"/usr/bin/{c}"), \
             mock.patch.object(bs.subprocess, "run", side_effect=lambda cmd, **_kw: (bs_calls.append(list(cmd)), mock.Mock(returncode=0, stdout=""))[1]), \
             mock.patch.object(bs, "_terminate_stray_processes", side_effect=lambda pats: (killed_pats.extend(pats), [])[1]), \
             mock.patch.object(bs, "_clear_bottom_reserve"):
            bs.sync_boot_surfaces(bs_state, home=home, script_dir=LINUX_DIR, sleep_fn=lambda _s: None)
        bs_stop = [arg for c in bs_calls if c[:3] == ["systemctl", "--user", "stop"] for arg in c]
        assert "awnix-mmo-hotbar.service" not in bs_stop
        assert "awnix-mmo-hotbar" not in killed_pats

        # 5. Mutual exclusion: enabling Bottom Taskbar turns off Action Bar; toggling Action Bar OFF clears opt-in
        res_tb = ad.apply_overlay_command("taskbar-on", cfg_path=cfg_path, home=home, live=False)
        assert res_tb["taskbar_running"] is True
        cfg_tb = ad.load_config(cfg_path)
        assert cfg_tb["modules"]["bottom_dock"] is True
        assert cfg_tb["modules"]["mmo_hotbar"] is False
        assert not cfg_tb.get("mmo_hotbar_user_enabled")

        ad.apply_overlay_command("hotbar-on", cfg_path=cfg_path, home=home, live=False)
        res_off = ad.apply_overlay_command("hotbar-toggle", cfg_path=cfg_path, home=home, live=False)
        assert res_off["hotbar_running"] is False
        cfg_off = ad.load_config(cfg_path)
        assert cfg_off["modules"]["mmo_hotbar"] is False
        assert cfg_off.get("mmo_hotbar_user_disabled") is True

    # 6. GUI discoverability: 1-click Action Bar toggle exists in Super+Space Launcher, top-left menu, and Control Center
    pal_src = (LINUX_DIR / "awnix-palette").read_text(encoding="utf-8")
    assert '"ctrl-hotbar-toggle"' in pal_src
    assert "aither-desktop overlay hotbar-toggle" in pal_src

    sm_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "overlay hotbar-toggle" in sm_src
    assert "overlay taskbar-toggle" in sm_src

    cc_src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    assert '"hotbar-toggle"' in cc_src
    assert '"taskbar-toggle"' in cc_src
