"""TDD regression tests ensuring docked/minimized apps NEVER vanish into an invisible special:hotbar ghost desktop."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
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
    loader.exec_module(mod)
    return mod


def _load_jsonc(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    raw = re.sub(r"^\s*//.*$", "", raw, flags=re.M)
    raw = re.sub(r",(\s*[}\]])", r"\1", raw)
    return json.loads(raw)


def test_window_strip_docked_pill_counts_both_hotbar_and_minimized_and_restores_to_real_ws():
    ws = _load("awnix_window_strip_docked_test", "awnix-window-strip")
    assert hasattr(ws, "build_docked_pill_payload"), "awnix-window-strip must expose build_docked_pill_payload"
    assert hasattr(ws, "restore_docked_windows"), "awnix-window-strip must expose restore_docked_windows"

    fake_clients = [
        {"address": "0x1", "class": "foot", "title": "foot", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
        {"address": "0x2", "class": "antigravity", "title": "Antigravity", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
        {"address": "0x3", "class": "chromium-browser", "title": "Docs", "mapped": True, "workspace": {"id": -97, "name": "special:minimized"}},
        {"address": "0x4", "class": "Desk", "title": "Aither spirit", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
        {"address": "0x5", "class": "foot", "title": "Active Term", "mapped": True, "workspace": {"id": 6, "name": "6"}},
    ]
    fake_mons = [{"name": "eDP-1", "focused": True, "specialWorkspace": {"id": 0, "name": ""}}]

    payload = ws.build_docked_pill_payload(fake_clients, fake_mons)
    assert "3" in payload["text"], f"Expected 3 real docked windows (hotbar+minimized, excluding Desk), got {payload}"
    assert "has-minimized" in (payload["class"] if isinstance(payload["class"], list) else [payload["class"]])
    assert "Antigravity" in payload["tooltip"]

    # If special:hotbar is currently toggled open on screen, flag it clearly so user knows!
    fake_mons_open = [{"name": "eDP-1", "focused": True, "specialWorkspace": {"id": -96, "name": "special:hotbar"}}]
    payload_open = ws.build_docked_pill_payload(fake_clients, fake_mons_open)
    assert "3" in payload_open["text"]
    assert "urgent" in (payload_open["class"] if isinstance(payload_open["class"], list) else [payload_open["class"]])

    # Restoring moves all 3 onto the active real workspace (6) and closes open special:hotbar — NEVER toggles it open!
    calls: List[List[str]] = []

    def fake_run(cmd: List[str], **_kw: Any) -> None:
        calls.append(list(cmd))

    def fake_hypr_json(cmd: str) -> Any:
        if cmd == "clients":
            return fake_clients
        if cmd == "monitors":
            return fake_mons_open
        if cmd == "activeworkspace":
            return {"id": 6, "name": "6"}
        return []

    with mock.patch.object(ws, "_hypr_json", side_effect=fake_hypr_json), \
         mock.patch.object(ws.subprocess, "run", side_effect=fake_run):
        restored = ws.restore_docked_windows(one=False)

    assert restored == 3, f"Expected 3 docked windows restored, got {restored}"
    joined = " ".join(" ".join(c) for c in calls)
    assert "movetoworkspacesilent 6,address:0x1" in joined
    assert "movetoworkspacesilent 6,address:0x2" in joined
    assert "movetoworkspacesilent 6,address:0x3" in joined
    assert "movetoworkspacesilent 6,address:0x4" not in joined, "Ignored Desk fairy must not be moved"
    assert "togglespecialworkspace hotbar" in joined, "Must close open special:hotbar overlay after restoring"


def test_waybar_minimized_uses_docked_pill_and_restore_not_special_toggle():
    for fname in ("waybar-unified.jsonc", "waybar-taskbar.jsonc"):
        cfg = _load_jsonc(LINUX_DIR / fname)
        mod = cfg["custom/minimized"]
        assert "awnix-window-strip docked-pill" in mod["exec"], (
            f"{fname} custom/minimized must use awnix-window-strip docked-pill (covers both special:hotbar & special:minimized)"
        )
        assert "awnix-window-strip restore-docked" in mod["on-click"], (
            f"{fname} custom/minimized click must restore docked apps to a real workspace, never open a ghost special workspace"
        )
        assert "togglespecialworkspace" not in mod["on-click"]


def test_desktop_scrubber_rescues_shelved_stage_cards_to_real_workspace_instead_of_opening_ghost_overlay():
    src = (LINUX_DIR / "awnix-desktop-scrubber").read_text(encoding="utf-8")
    jump_block = src.split("def _jump_to_card(")[1].split("def _close_window(")[0]
    assert 'hypr_dispatch("togglespecialworkspace"' not in jump_block, (
        "Clicking a Shelved/Docked card or window in Mission Overview must restore it onto a REAL numbered workspace, "
        "NEVER toggle special:hotbar open as a phantom ghost desktop!"
    )
    assert "movetoworkspacesilent" in jump_block, (
        "Mission Overview must move docked windows onto a real workspace via movetoworkspacesilent"
    )


def test_gesture_targets_window_under_cursor_on_follow_mouse_2_and_passes_locked_addr():
    g = _load("awnix_gestures_cursor_target_test", "awnix-gestures")
    clients = [
        {
            "address": "0x55aec14420b0", "class": "foot", "title": "foot",
            "workspace": {"id": 2, "name": "2"}, "floating": False, "mapped": True,
            "at": [11, 43], "size": [943, 1146], "focusHistoryID": 0,
        },
        {
            "address": "0x55aec1419b70", "class": "chrome-127.0.0.1__fusion-Default",
            "title": "AitherOS — Command Center",
            "workspace": {"id": 2, "name": "2"}, "floating": False, "mapped": True,
            "at": [966, 43], "size": [943, 1146], "focusHistoryID": 1,
        },
        {
            "address": "0x55aefloat", "class": "antigravity", "title": "Floating Over Left",
            "workspace": {"id": 2, "name": "2"}, "floating": True, "mapped": True,
            "at": [100, 100], "size": [600, 500], "focusHistoryID": 2,
        },
    ]

    def fake_hypr_json(args: List[str]) -> Any:
        if args == ["activewindow"]:
            return clients[0]  # foot has keyboard focus under follow_mouse=2
        if args == ["activeworkspace"]:
            return {"id": 2, "name": "2"}
        if args == ["clients"]:
            return clients
        if args == ["monitors"]:
            return [{"name": "eDP-1", "focused": True, "specialWorkspace": {"id": 0, "name": ""}}]
        return []

    # 1. Cursor hovering over Command Center (1399, 269) MUST target Command Center, NOT keyboard-focused foot!
    with mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json), \
         mock.patch.object(g, "_cursor_pos", return_value=(1399, 269)):
        win = g._resolve_active_user_window()
    assert win is not None and win["address"] == "0x55aec1419b70", (
        f"Cursor over Command Center must target Command Center, got {win}"
    )

    # 2. Cursor over floating window overlapping tiled foot (250, 250) MUST target topmost floating window!
    with mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json), \
         mock.patch.object(g, "_cursor_pos", return_value=(250, 250)):
        win2 = g._resolve_active_user_window()
    assert win2 is not None and win2["address"] == "0x55aefloat", (
        f"Floating window under cursor must beat tiled window beneath it, got {win2}"
    )

    # 3. Cursor on Waybar (500, 10) outside all windows falls back to keyboard-focused activewindow (foot)
    with mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json), \
         mock.patch.object(g, "_cursor_pos", return_value=(500, 10)):
        win3 = g._resolve_active_user_window()
    assert win3 is not None and win3["address"] == "0x55aec14420b0"

    # 4. 3F swipe down hovering over Command Center MUST pass explicit locked addr to send-active!
    dispatches: List[tuple[Any, ...]] = []
    with mock.patch.object(g, "_scrubber_is_visible", return_value=False), \
         mock.patch.object(g, "_is_super_held", return_value=False), \
         mock.patch.object(g, "_is_mmo_hotbar_enabled", return_value=True), \
         mock.patch.object(g, "_has_workspace_fullscreen", return_value=False), \
         mock.patch.object(g, "_load_layout_mode", return_value="tile"), \
         mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json), \
         mock.patch.object(g, "_cursor_pos", return_value=(1399, 269)), \
         mock.patch.object(g, "hypr_dispatch", side_effect=lambda *a: dispatches.append(a)), \
         mock.patch.object(g, "load_config", return_value={}):
        g.trigger_swipe(3, 0.0, 95.0)
    assert any("send-active 0x55aec1419b70" in " ".join(map(str, d)) for d in dispatches), (
        f"3F swipe down must pass locked Command Center address to send-active, got {dispatches}"
    )


def test_mmo_hotbar_direct_send_active_respects_explicit_target_addr():
    hb = _load("awnix_mmo_hotbar_addr_test", "awnix-mmo-hotbar")
    clients = [
        {"address": "0x55aec14420b0", "class": "foot", "title": "foot", "workspace": {"id": 2, "name": "2"}, "at": [11, 43], "size": [943, 1146]},
        {"address": "0x55aec1419b70", "class": "chrome-127.0.0.1__fusion-Default", "title": "AitherOS — Command Center", "workspace": {"id": 2, "name": "2"}, "at": [966, 43], "size": [943, 1146]},
    ]
    hypr_calls: List[tuple[Any, ...]] = []

    def fake_hyprctl(*args: str) -> str:
        hypr_calls.append(args)
        if args[:2] == ("activewindow", "-j"):
            return json.dumps(clients[0])  # foot is focused!
        if args[:2] == ("activeworkspace", "-j"):
            return json.dumps({"id": 2, "name": "2"})
        if args[:2] == ("monitors", "-j"):
            return json.dumps([{"name": "eDP-1", "specialWorkspace": {"id": 0, "name": ""}}])
        return ""

    with mock.patch.object(hb, "_hyprctl", side_effect=fake_hyprctl), \
         mock.patch.object(hb, "_list_hypr_clients", return_value=clients), \
         mock.patch.object(hb, "_fire_window_fx_direct"), \
         mock.patch.object(hb, "_osd"):
        res = hb._direct_dock_action("send-active", target_addr="0x55aec1419b70")

    assert res.get("address") == "0x55aec1419b70"
    assert ("dispatch", "movetoworkspacesilent", "special:hotbar,address:0x55aec1419b70") in hypr_calls, (
        f"send-active with explicit target_addr must dock Command Center, NOT foot! calls={hypr_calls}"
    )
