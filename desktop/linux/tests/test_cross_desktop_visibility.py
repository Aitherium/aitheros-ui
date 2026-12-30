"""Regression tests preventing apps/windows from ever going invisible across desktops in Stage Manager or Tile mode."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_docked_pill_surfaces_off_desktop_staged_apps_even_when_stage_manager_on(monkeypatch: pytest.MonkeyPatch):
    """While on WS 2 with Stage Manager ON, Antigravity in special:stage-3 MUST be visible in custom/minimized!"""
    ws = _load("cross_desk_ws_mod", "awnix-window-strip")
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: True)

    clients = [
        {
            "address": "0xsh2",
            "class": "Desk",
            "title": "AitherShell — awsh (Aither TUI v4)",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 2, "name": "2"},
            "at": [240, 42],
            "size": [1666, 1146],
        },
        {
            "address": "0xcap2",
            "class": "chrome-127.0.0.1__capture-studio-Default",
            "title": "awnix-20261222.png — Aither Capture Studio",
            "mapped": True,
            "floating": True,
            "workspace": {"id": -88, "name": "special:stage-2"},
            "at": [18, 42],
            "size": [1884, 1146],
        },
        {
            "address": "0xagy3",
            "class": "antigravity",
            "title": "Aitherium Onboarding and ...",
            "mapped": True,
            "floating": True,
            "workspace": {"id": -86, "name": "special:stage-3"},
            "at": [240, 42],
            "size": [1666, 1146],
        },
    ]

    # On WS 2 (has active AitherShell + local stage-2 Capture Studio), off-desktop stage-3 Antigravity MUST surface!
    pill_ws2 = ws.build_docked_pill_payload(clients, [], homes={}, active_ws=2)
    assert pill_ws2["class"] != "empty", f"Off-desktop staged Antigravity must NOT be hidden: {pill_ws2}"
    assert "D3:⚡" in pill_ws2["text"], f"Expected D3:⚡ in docked-pill on WS 2, got {pill_ws2}"
    assert "◧ 1" in pill_ws2["text"]
    assert "Desktop 3:" in pill_ws2["tooltip"]
    assert "Aitherium Onboarding" in pill_ws2["tooltip"]
    assert "has-minimized" in pill_ws2["class"]

    # On empty WS 1, BOTH D2 (Capture Studio) and D3 (Antigravity) MUST surface!
    pill_ws1 = ws.build_docked_pill_payload(clients, [], homes={}, active_ws=1)
    assert "D2:󰄀" in pill_ws1["text"] and "D3:⚡" in pill_ws1["text"], f"Expected D2 & D3 hints on WS 1, got {pill_ws1}"
    assert "◧ 2" in pill_ws1["text"]

    # On WS 3 (0 active windows, only special:stage-3 Antigravity), WS 3's parked app + WS 2's staged app BOTH surface!
    pill_ws3 = ws.build_docked_pill_payload(clients, [], homes={}, active_ws=3)
    assert "D3:⚡" in pill_ws3["text"] and "D2:󰄀" in pill_ws3["text"]
    assert "on-active-ws" in pill_ws3["class"]


def test_reconcile_orphaned_stage_workspaces_auto_promotes_stranded_app_and_respects_explicit_park(
    monkeypatch: pytest.MonkeyPatch,
):
    """When active app leaves WS 3 leaving auto-parked Antigravity alone in special:stage-3, silently restore it onto WS 3."""
    st = _load("cross_desk_stage_mod", "awnix-stage")
    batches: List[List[str]] = []
    notified: List[bool] = []
    released: List[List[str]] = []

    clients = [
        {
            "address": "0xsh2",
            "class": "Desk",
            "title": "AitherShell — awsh",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 2, "name": "2"},
            "focusHistoryID": 0,
        },
        {
            "address": "0xcap2",
            "class": "chrome-127.0.0.1__capture-studio-Default",
            "title": "Aither Capture Studio",
            "mapped": True,
            "floating": True,
            "workspace": {"id": -88, "name": "special:stage-2"},
            "focusHistoryID": 1,
        },
        {
            "address": "0xagy3",
            "class": "antigravity",
            "title": "Antigravity",
            "mapped": True,
            "floating": True,
            "workspace": {"id": -86, "name": "special:stage-3"},
            "focusHistoryID": 2,
        },
        {
            "address": "0xparked4",
            "class": "chromium-browser",
            "title": "Explicitly Parked",
            "mapped": True,
            "floating": True,
            "workspace": {"id": -85, "name": "special:stage-4"},
            "focusHistoryID": 3,
        },
    ]

    monkeypatch.setattr(st, "load_layout_mode", lambda: "cascade")
    monkeypatch.setattr(st, "hypr_json", lambda cmd: clients if cmd == ["clients"] else {"id": 2})
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(st, "_release_stage_homes", lambda addrs: released.append(list(addrs)))
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda **_kw: notified.append(True))
    monkeypatch.setattr(st, "_save_manifest", lambda _c: None)
    monkeypatch.setattr(st, "_touch_self", lambda: None)

    promoted = st.reconcile_orphaned_stage_workspaces(
        clients,
        active_ws_id=2,
        explicit_parks={"0xparked4"},
    )
    # WS 3's stranded auto-parked Antigravity is silently moved onto WS 3 (without stealing focus from WS 2!)
    assert promoted == [(3, "0xagy3")], f"Expected only WS 3 auto-parked app promoted, got {promoted}"
    flat = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent 3,address:0xagy3" in flat
    assert not any("dispatch workspace 3" in c for c in flat), "Must NOT yank user away from WS 2"
    assert not any("0xparked4" in c for c in flat), "Explicitly parked WS 4 window must stay parked"
    assert not any("0xcap2" in c for c in flat), "WS 2 already has an active window so WS 2 staged app stays staged"
    assert released == [["0xagy3"]]
    assert notified


def test_collect_other_desktop_windows_lists_active_staged_and_minimized_for_stage_strip():
    st = _load("cross_desk_other_mod", "awnix-stage")
    clients = [
        {"address": "0xsh2", "class": "Desk", "title": "AitherShell — awsh", "mapped": True, "workspace": {"id": 2, "name": "2"}},
        {"address": "0xagy3", "class": "antigravity", "title": "Antigravity", "mapped": True, "workspace": {"id": -86, "name": "special:stage-3"}},
        {"address": "0xcap4", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "Capture Studio", "mapped": True, "workspace": {"id": -97, "name": "special:minimized"}},
        {"address": "0xweb1", "class": "Desk", "title": "AitherBrowser", "mapped": True, "workspace": {"id": 1, "name": "1"}},
    ]
    homes = {"0xcap4": {"home_ws": 4, "class": "chrome-127.0.0.1__capture-studio-Default", "title": "Capture Studio"}}

    other = st.collect_other_desktop_windows(2, clients, homes=homes)
    by_ws = {wid: items for wid, items in other}
    assert sorted(by_ws.keys()) == [1, 3, 4], f"Expected desktops 1, 3, 4 in other-desktop list, got {by_ws}"
    assert by_ws[1][0]["address"] == "0xweb1" and by_ws[1][0]["staged"] is False and by_ws[1][0]["minimized"] is False
    assert by_ws[3][0]["address"] == "0xagy3" and by_ws[3][0]["staged"] is True
    assert by_ws[4][0]["address"] == "0xcap4" and by_ws[4][0]["minimized"] is True


def test_waybar_configs_rewrite_aithershell_aitherbrowser_capture_studio_and_bind_nav_left_overview():
    for fname in ("waybar-unified.jsonc", "waybar.jsonc"):
        cfg = json.loads((LINUX_DIR / fname).read_text(encoding="utf-8"))
        rw = cfg["hyprland/workspaces"]["window-rewrite"]
        keys = list(rw.keys())
        assert "class<chrome-.*capture-studio.*>" in rw
        assert "class<Desk|desk|aitheros> title<.*AitherShell.*>" in rw
        assert "class<Desk|desk|aitheros> title<.*AitherBrowser.*>" in rw
        # Specific Desk title rules MUST precede catch-all class<Desk|desk|aitheros>
        assert keys.index("class<Desk|desk|aitheros> title<.*AitherShell.*>") < keys.index("class<Desk|desk|aitheros>")
        assert keys.index("class<Desk|desk|aitheros> title<.*AitherBrowser.*>") < keys.index("class<Desk|desk|aitheros>")
        assert keys.index("class<chrome-.*capture-studio.*>") < keys.index("class<chromium-browser|chromium|google-chrome|brave-browser|firefox|chrome-.*>")

    uni = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    assert "awnix-desktop-scrubber" in uni["custom/nav-left"]["on-click-middle"]


def test_nav_left_tooltip_lists_other_desktops_map(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ws = _load("cross_desk_nav_mod", "awnix-window-strip")
    monkeypatch.setattr(ws, "STATE_FILE", tmp_path / "strip.json")
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: True)
    clients = [
        {"address": "0xsh2", "class": "Desk", "title": "AitherShell — awsh", "mapped": True, "workspace": {"id": 2, "name": "2"}},
        {"address": "0xagy3", "class": "antigravity", "title": "Antigravity", "mapped": True, "workspace": {"id": -86, "name": "special:stage-3"}},
    ]
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: {"id": 2} if cmd == "activeworkspace" else clients)
    monkeypatch.setattr(ws, "load_minimized_homes", lambda path=None: {})
    out: List[Dict[str, Any]] = []
    monkeypatch.setattr("builtins.print", lambda s: out.append(json.loads(s)))

    assert ws.main(["awnix-window-strip", "nav-left", "--unified"]) == 0
    tip = out[-1]["tooltip"]
    assert "Other desktops:" in tip
    assert "Desktop 3:" in tip and "Antigravity" in tip
    assert "Middle-click: All Desktops Overview" in tip


def test_topbar_clarity_summarizes_many_off_desktop_staged_apps_and_prevents_ellipsis_crushing(monkeypatch: pytest.MonkeyPatch):
    """Multi-desktop staged counts must summarize cleanly (`◧ N · K desks`) with zero tofu `󰖯` or Waybar `max-length` crushing."""
    ws = _load("cross_desk_clarity_mod", "awnix-window-strip")
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: True)

    clients = [
        {"address": "0x101", "class": "org.aitheros.a2ui", "title": "ZeroAuthy — Sovereign OIDC & Passkeys", "mapped": True, "workspace": {"id": -91, "name": "special:stage-1"}},
        {"address": "0x102", "class": "chrome-127.0.0.1__-Default", "title": "127.0.0.1", "mapped": True, "workspace": {"id": -91, "name": "special:stage-1"}},
        {"address": "0x401", "class": "org.aitheros.a2ui", "title": "SalesCompel — Native CRM Desk", "mapped": True, "workspace": {"id": -94, "name": "special:stage-4"}},
        {"address": "0x402", "class": "chrome-127.0.0.1__strata-Default", "title": "Strata — File Manager", "mapped": True, "workspace": {"id": -94, "name": "special:stage-4"}},
        {"address": "0x601", "class": "artcraft", "title": "ArtCraft", "mapped": True, "workspace": {"id": -96, "name": "special:stage-6"}},
        {"address": "0x602", "class": "artcraft", "title": "ArtCraft", "mapped": True, "workspace": {"id": -96, "name": "special:stage-6"}},
    ]
    pill = ws.build_docked_pill_payload(clients, [], homes={}, active_ws=2)
    assert pill["text"] == "◧ 6 · 3 desks", f"Expected clean compact multi-desktop summary, got {pill}"
    assert "\U000f05af" not in pill["text"] and "\U000f05af" not in pill["tooltip"]
    assert "other-staged" in pill["class"]
    assert ws._clean_title("chrome-127.0.0.1__-Default", "127.0.0.1", 16) == "Aither Web"
    assert ws._clean_title("org.aitheros.a2ui", "SalesCompel — Native CRM Desk", 14) == "SalesCompel"

    uni = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    for i in range(4):
        assert "max-length" not in uni[f"custom/win-{i}"], f"custom/win-{i} must not set Waybar max-length (causes GTK3 '[◧ …]' crushing)"
    assert uni["hyprland/workspaces"]["window-rewrite-default"] != " \U000f05af"
    css = (LINUX_DIR / "waybar-unified.css").read_text(encoding="utf-8")
    assert "#custom-minimized.has-minimized.other-staged" in css
    assert "#custom-win-0.staged" in css
