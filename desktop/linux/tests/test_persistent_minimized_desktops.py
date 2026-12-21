"""TDD regression tests for persistent minimized desktops and per-desktop app hints across Waybar, Window Strip, Scrubber, and Window FX."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, List
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_minimized_desktop_persistence_pins_and_releases_cleanly(tmp_path: Path):
    ws = _load("awnix_window_strip_persist_test", "awnix-window-strip")
    homes_p = tmp_path / "minimized-homes.json"
    conf_p = tmp_path / "79-awnix-minimized-workspaces.conf"
    calls: List[List[str]] = []

    with (
        mock.patch.object(ws.shutil, "which", return_value="/usr/bin/hyprctl"),
        mock.patch.object(ws.subprocess, "run", side_effect=lambda cmd, **_kw: calls.append(list(cmd))),
    ):
        # Minimizing two apps on Desktop 3 pins Desktop 3 immediately via hyprctl keyword + conf.d
        ws.record_minimized_home("0xabc1", 3, "chrome-127.0.0.1__aitherone-Default", "AitherOne", homes_path=homes_p, conf_path=conf_p)
        ws.record_minimized_home("0xabc2", 3, "chrome-app.aitherium.com__workspace", "Aitherium", homes_path=homes_p, conf_path=conf_p)
        assert "workspace = 3, persistent:true" in conf_p.read_text(encoding="utf-8")
        assert ["hyprctl", "keyword", "workspace", "3, persistent:true"] in calls
        assert ["hyprctl", "reload"] not in calls, "Pinning must NOT trigger hyprctl reload"

        # Releasing only 1 of 2 apps on Desktop 3 keeps Desktop 3 pinned (still 1 minimized app left!)
        calls.clear()
        ws.release_minimized_homes(["0xabc1"], homes_path=homes_p, conf_path=conf_p)
        assert "workspace = 3, persistent:true" in conf_p.read_text(encoding="utf-8")
        assert ["hyprctl", "reload"] not in calls

        # Releasing the last app on Desktop 3 removes Desktop 3 from conf.d and reloads Hyprland cleanly
        ws.release_minimized_homes(["0xabc2"], homes_path=homes_p, conf_path=conf_p)
        assert "workspace = 3, persistent:true" not in conf_p.read_text(encoding="utf-8")
        assert ["hyprctl", "reload"] in calls


def test_window_strip_shows_minimized_apps_on_home_desktop_and_desktop_grouped_pill():
    ws = _load("awnix_window_strip_hints_test", "awnix-window-strip")
    fake_clients = [
        {"address": "0x1", "class": "chrome-127.0.0.1__aitherone-Default", "title": "AitherOne", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}, "at": [0, 0], "size": [1200, 800]},
        {"address": "0x2", "class": "chrome-app.aitherium.com__workspace_agents_hera-Default", "title": "Aitherium", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}, "at": [0, 0], "size": [1200, 800]},
        {"address": "0x3", "class": "foot", "title": "foot", "mapped": True, "workspace": {"id": 4, "name": "4"}, "at": [0, 0], "size": [900, 800]},
    ]
    homes = {
        "0x1": {"home_ws": 3, "class": "chrome-127.0.0.1__aitherone-Default", "title": "AitherOne", "ts": 1.0},
        "0x2": {"home_ws": 3, "class": "chrome-app.aitherium.com__workspace_agents_hera-Default", "title": "Aitherium", "ts": 2.0},
    }

    # 1. Docked pill shows compact desktop-grouped hint (D3:...) AND per-desktop tooltip!
    pill = ws.build_docked_pill_payload(fake_clients, [], homes=homes)
    assert "2" in pill["text"]
    assert "D3:" in pill["text"], f"Expected D3 desktop hint in minimized pill, got {pill}"
    assert "Desktop 3:" in pill["tooltip"]
    assert "AitherOne" in pill["tooltip"] and "Aitherium" in pill["tooltip"]

    # 2. On Desktop 3 (even with 0 active visible windows), unified top-bar window strip STILL shows Desktop 3's 2 minimized apps!
    wins_d3 = ws._sorted_windows(active_ws=3, scope_active_ws=True, clients=fake_clients, homes=homes)
    assert len(wins_d3) == 2, f"Expected Desktop 3's 2 minimized apps visible in Desktop 3 strip, got {wins_d3}"
    assert all(w["minimized"] and w["home_ws"] == 3 for w in wins_d3)

    slot0 = ws.format_slot_payload(wins_d3[0], n_vis=2, compact=False, unified=True, active_addr="", active_ws=3)
    assert slot0["text"].startswith("⬇ "), f"Minimized slot should show ⬇ indicator, got {slot0}"
    assert "shelved" in slot0["class"] and "minimized" in slot0["class"]
    assert "Desktop 3 · Minimized" in slot0["tooltip"]

    # 3. On Desktop 4, Desktop 3's minimized apps do NOT clutter Desktop 4's strip
    wins_d4 = ws._sorted_windows(active_ws=4, scope_active_ws=True, clients=fake_clients, homes=homes)
    assert [w["address"] for w in wins_d4] == ["0x3"]


def test_desktop_scrubber_folds_minimized_apps_into_their_home_desktop_card():
    sc = _load("awnix_scrubber_min_home_test", "awnix-desktop-scrubber")
    # Hyprland no longer even has Desktop 3 in workspaces, yet minimized_homes remembers Desktop 3!
    workspaces = [{"id": 1, "name": "1"}, {"id": 2, "name": "2"}, {"id": 4, "name": "4"}]
    clients = [
        {"address": "0xa1", "class": "chrome-127.0.0.1__aitherone-Default", "title": "AitherOne", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
        {"address": "0xa2", "class": "foot", "title": "Terminal", "mapped": True, "workspace": {"id": 4, "name": "4"}},
        {"address": "0xa3", "class": "chromium-browser", "title": "Mystery", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
    ]
    homes = {"0xa1": {"home_ws": 3, "class": "chrome-127.0.0.1__aitherone-Default", "title": "AitherOne"}}
    cards = sc.build_desktop_cards(workspaces, clients, active_ws_id=2, minimized_homes=homes)

    d3 = next((c for c in cards if c["kind"] == "workspace" and c["id"] == 3), None)
    assert d3 is not None, f"Desktop 3 must appear in Mission Overview for its minimized app, got {cards}"
    assert d3["minimized_count"] == 1
    assert d3["windows"][0]["address"] == "0xa1"
    assert d3["windows"][0]["minimized"] is True

    # Unknown-home minimized app still falls back cleanly to SHELVED / DOCK
    shelved = next((c for c in cards if c["kind"] == "stage"), None)
    assert shelved is not None and [w["address"] for w in shelved["windows"]] == ["0xa3"]


def test_waybar_workspaces_show_app_icon_hints_and_minimized_middle_click_overview():
    for fname in ("waybar-unified.jsonc", "waybar.jsonc"):
        cfg = json.loads((LINUX_DIR / fname).read_text(encoding="utf-8"))
        ws_mod = cfg["hyprland/workspaces"]
        assert "{windows}" in ws_mod["format"], f"{fname} hyprland/workspaces must show {{windows}} app hints"
        assert isinstance(ws_mod.get("window-rewrite"), dict) and len(ws_mod["window-rewrite"]) >= 5
    uni = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    assert "awnix-desktop-scrubber" in uni["custom/minimized"]["on-click-middle"]


def test_window_fx_socket2_hook_calls_minimize_and_restore_home_callbacks():
    fx = _load("awnix_window_fx_min_hook_test", "awnix-window-fx")
    cache = fx.WindowGeometryCache()
    cache.upsert(fx.WindowBox("0xdead", 100, 100, 800, 600, "foot", "Terminal", 3, "3"))
    engine = fx.BurstEngine()
    recorded: list[tuple[str, int, str, str]] = []
    released: list[str] = []

    fx.handle_movewindowv2(
        cache, engine, "0xdead", "special:hotbar",
        on_minimize_fn=lambda a, w, c, t: recorded.append((a, w, c, t)),
        on_restore_fn=lambda a: released.append(a),
    )
    assert recorded == [("0xdead", 3, "foot", "Terminal")]
    assert released == []

    fx.handle_movewindowv2(
        cache, engine, "0xdead", "3",
        on_minimize_fn=lambda a, w, c, t: recorded.append((a, w, c, t)),
        on_restore_fn=lambda a: released.append(a),
    )
    assert released == ["0xdead"]


def test_stage_manager_tracks_and_preserves_persistent_home_desktop(tmp_path: Path):
    fx = _load("awnix_window_fx_stage_test", "awnix-window-fx")
    ws = _load("awnix_window_strip_stage_test", "awnix-window-strip")
    cache = fx.WindowGeometryCache()
    cache.upsert(fx.WindowBox("0xbeef", 10, 10, 800, 600, "foot", "StageTerm", 4, "4"))
    engine = fx.BurstEngine()
    recorded: list[tuple[str, int, str, str]] = []
    released: list[str] = []

    fx.handle_movewindowv2(
        cache, engine, "0xbeef", "special:stage-4",
        on_minimize_fn=lambda a, w, c, t: recorded.append((a, w, c, t)),
        on_restore_fn=lambda a: released.append(a),
    )
    assert recorded == [("0xbeef", 4, "foot", "StageTerm")]
    assert released == []

    homes_p = tmp_path / "minimized-homes.json"
    conf_p = tmp_path / "79-awnix-minimized-workspaces.conf"
    with (
        mock.patch.object(ws.shutil, "which", return_value="/usr/bin/hyprctl"),
        mock.patch.object(ws.subprocess, "run"),
    ):
        ws.record_minimized_home("0xbeef", 4, "foot", "StageTerm", homes_path=homes_p, conf_path=conf_p, apply_hypr=False)
        live_clients = [
            {"address": "0xbeef", "class": "foot", "title": "StageTerm", "mapped": True, "workspace": {"id": -95, "name": "special:stage-4"}},
        ]
        # Staged window on special:stage-4 must NOT be pruned as stale by release_minimized_homes
        after = ws.release_minimized_homes([], live_clients=live_clients, homes_path=homes_p, conf_path=conf_p, apply_hypr=False)
        assert "0xbeef" in after and after["0xbeef"]["home_ws"] == 4


def test_desktop1_false_amber_scoped_to_not_first_child_in_desktop_and_theme_studio():
    desktop_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    theme_src = (LINUX_DIR / "awnix-theme-studio").read_text(encoding="utf-8")
    assert "#workspaces button.persistent.empty:not(:first-child)" in desktop_src
    assert "#workspaces button.persistent.empty {" not in desktop_src
    assert "#workspaces button.persistent.empty:not(:first-child)" in theme_src


def test_docked_pill_tooltip_lists_active_desktops_map():
    ws = _load("awnix_window_strip_active_map_test", "awnix-window-strip")
    clients = [
        {"address": "0x1", "class": "chrome-127.0.0.1__aitherone-Default", "title": "AitherOne", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
        {"address": "0x2", "class": "foot", "title": "Terminal", "mapped": True, "workspace": {"id": 2, "name": "2"}},
        {"address": "0x3", "class": "antigravity", "title": "Antigravity", "mapped": True, "workspace": {"id": 4, "name": "4"}},
    ]
    homes = {"0x1": {"home_ws": 3, "class": "chrome-127.0.0.1__aitherone-Default", "title": "AitherOne", "ts": 1.0}}
    pill = ws.build_docked_pill_payload(clients, [], homes=homes)
    assert "Desktop 3:" in pill["tooltip"]
    assert "Active desktops:" in pill["tooltip"]
    assert "• Desktop 2:" in pill["tooltip"]
    assert "• Desktop 4:" in pill["tooltip"]


def test_waybar_signal_15_and_relative_workspace_scroll_and_rich_window_rewrite():
    uni = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    top = json.loads((LINUX_DIR / "waybar.jsonc").read_text(encoding="utf-8"))
    bar = json.loads((LINUX_DIR / "waybar-taskbar.jsonc").read_text(encoding="utf-8"))

    for cfg in (uni, top):
        ws_mod = cfg["hyprland/workspaces"]
        assert "cycle-up" in ws_mod["on-scroll-up"]
        assert "cycle-down" in ws_mod["on-scroll-down"]
        assert ws_mod.get("on-scroll-left") and ws_mod.get("on-scroll-right")
        rw_joined = " ".join(ws_mod["window-rewrite"].keys()).lower()
        for token in ("aithermail", "salescompel", "ghostty", "obsidian", "zeroauthy", "eusyra", "uprize"):
            assert token in rw_joined, f"Missing flagship window-rewrite token {token}"
    assert "ws-prev --unified" in uni["hyprland/workspaces"]["on-scroll-left"]
    assert "ws-next --unified" in uni["hyprland/workspaces"]["on-scroll-right"]
    assert top["hyprland/workspaces"]["on-scroll-left"] == "hyprctl dispatch workspace r-1"
    assert top["hyprland/workspaces"]["on-scroll-right"] == "hyprctl dispatch workspace r+1"

    assert uni["custom/minimized"]["signal"] == 15
    assert uni["custom/win-0"]["signal"] == 15
    assert bar["custom/minimized"]["signal"] == 15
    assert bar["custom/win-0"]["signal"] == 15


def test_snapshot_maps_minimized_and_staged_windows_back_to_real_home_desktop(tmp_path: Path, monkeypatch):
    snap = _load("awnix_snapshot_min_home_test", "awnix-snapshot")
    monkeypatch.setenv("HOME", str(tmp_path))
    mh_dir = tmp_path / ".local" / "state" / "awnix"
    mh_dir.mkdir(parents=True, exist_ok=True)
    (mh_dir / "minimized-homes.json").write_text(
        json.dumps({"0xabc1": {"home_ws": 3, "class": "foot", "title": "AitherTerm", "ts": 1.0}}),
        encoding="utf-8",
    )
    fake_clients = [
        {
            "address": "0xabc1",
            "class": "foot",
            "initialClass": "foot",
            "title": "AitherTerm",
            "mapped": True,
            "workspace": {"id": -96, "name": "special:hotbar"},
            "at": [0, 0],
            "size": [1000, 700],
            "floating": False,
            "pinned": False,
            "fullscreen": False,
            "pid": 0,
        },
        {
            "address": "0xabc2",
            "class": "ghostty",
            "initialClass": "ghostty",
            "title": "StagedShell",
            "mapped": True,
            "workspace": {"id": -95, "name": "special:stage-5"},
            "at": [0, 0],
            "size": [1000, 700],
            "floating": False,
            "pinned": False,
            "fullscreen": False,
            "pid": 0,
        },
    ]
    res = snap.save_snapshot(
        reason="test-min-home",
        flush=False,
        state_dir=tmp_path / "snaps",
        clients_override=fake_clients,
        active_ws_override={"id": 1, "name": "1"},
    )
    saved = snap.load_snapshot("latest", state_dir=tmp_path / "snaps")
    assert saved is not None
    by_addr = {w["address"]: w for w in saved["windows"]}
    assert by_addr["0xabc1"]["workspace_id"] == 3
    assert by_addr["0xabc1"]["workspace_name"] == "3"
    assert by_addr["0xabc1"]["minimized"] is True
    assert by_addr["0xabc2"]["workspace_id"] == 5
    assert by_addr["0xabc2"]["workspace_name"] == "5"
    assert by_addr["0xabc2"]["minimized"] is True

    # Legacy snapshots still referencing special:hotbar/special:stage-4 restore onto real desktops
    legacy_snap = {
        "windows": [
            {"class": "foot", "workspace_name": "special:stage-4", "launch_cmd": "foot"},
            {"class": "ghostty", "workspace_name": "special:hotbar", "launch_cmd": "ghostty"},
        ]
    }
    plan = snap.build_restore_plan(legacy_snap, live_clients=[])
    assert [p["workspace"] for p in plan] == ["4", "1"]
