"""Permanent regression tests for per-desktop minimized-app visibility across Top Bar, Stage Manager, and WM consumers.

Covers:
  1. Single canonical minimized-window state in `awnix_wm.py` shared across all 6 WM/shell consumers.
  2. Uniform handling of BOTH `special:hotbar` and `special:minimized` via `awnix_wm.is_docked_minimized_workspace()`.
  3. Zero black-hole guarantee: orphaned/unhomed manageable apps in `special:*` are NEVER silently hidden.
  4. Top bar (`awnix-window-strip` + `waybar-unified.jsonc`) always surfaces active-WS minimized pills,
     unclipped desktop-grouped `custom/minimized` badge, and off-page minimized indicator (`+N⬇ ▶`).
  5. Strict per-workspace scoping: WS 1 minimized apps never leak into WS 3's tabs/Stage Strip,
     while WS 1's badge/tooltip clearly indicates them and switching to WS 1 surfaces them immediately.
  6. Stage Manager (`awnix-stage`) surfaces minimized apps for the active workspace, frames around
     the strip when minimized apps exist, restores cleanly via `awnix_wm.restore_window()`, and keeps
     4F cycling & Tile/Stage switching 100% lossless.
  7. IPC resilience: transient `hyprctl` timeouts/reloads NEVER wipe `minimized-homes.json`.
"""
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

import awnix_wm as wm


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_canonical_minimized_state_shared_across_all_consumers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    # Canonical API exported by awnix_wm
    for sym in (
        "MINIMIZED_HOMES_FILE",
        "MINIMIZED_WS_CONF",
        "is_special_workspace",
        "is_docked_minimized_workspace",
        "load_minimized_homes",
        "record_minimized_home",
        "release_minimized_home",
        "release_minimized_homes",
        "minimized_windows_for_workspace",
        "minimized_windows_by_workspace",
    ):
        assert hasattr(wm, sym), f"awnix_wm missing canonical symbol {sym}"

    # Uniform special:hotbar and special:minimized detection
    assert wm.is_docked_minimized_workspace({"workspace": {"id": -94, "name": "special:hotbar"}}) is True
    assert wm.is_docked_minimized_workspace({"workspace": {"id": -97, "name": "special:minimized"}}) is True
    assert wm.is_docked_minimized_workspace({"workspace": {"id": -92, "name": "special:stage-3"}}) is False
    assert wm.is_docked_minimized_workspace({"workspace": {"id": -96, "name": "special:desk-nudge-muted"}}) is False
    assert wm.is_docked_minimized_workspace({"workspace": {"id": 3, "name": "3"}}) is False

    # Every consumer loads the sibling awnix_wm and uses its canonical helpers
    for idx, fname in enumerate(
        (
            "awnix-window-strip",
            "awnix-stage",
            "awnix-mmo-hotbar",
            "awnix-desktop-scrubber",
            "awnix-layout-mode",
            "awnix-gestures",
        )
    ):
        mod = _load(f"canon_consumer_{idx}", fname)
        assert mod._awnix_wm is not None, f"{fname} failed to import awnix_wm"
        assert Path(mod._awnix_wm.__file__).resolve() == (LINUX_DIR / "awnix_wm.py").resolve()
        if hasattr(mod, "MINIMIZED_HOMES_FILE"):
            assert mod.MINIMIZED_HOMES_FILE == mod._awnix_wm.MINIMIZED_HOMES_FILE

    # Locked record + load + release round-trip isolated to tmp_path
    assert wm.record_minimized_home("0xagy3", 3, "antigravity", "Antigravity", home=tmp_path) is True
    homes = wm.load_minimized_homes(home=tmp_path)
    assert homes["0xagy3"]["home_ws"] == 3
    assert wm.release_minimized_home("0xagy3", home=tmp_path) is True
    assert "0xagy3" not in wm.load_minimized_homes(home=tmp_path)


def test_minimize_antigravity_on_ws3_visible_in_topbar_stage_and_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    ws = _load("stage_vis_ws_mod", "awnix-window-strip")
    st = _load("stage_vis_st_mod", "awnix-stage")

    homes_p = tmp_path / ".local" / "state" / "awnix" / "minimized-homes.json"
    conf_p = tmp_path / ".config" / "hypr" / "conf.d" / "79-awnix-minimized-workspaces.conf"
    state_p = tmp_path / "window-strip-state.json"
    monkeypatch.setattr(ws, "STATE_FILE", state_p)
    monkeypatch.setattr(ws, "_notify_waybar_strip", lambda: None)

    hypr_calls: List[List[str]] = []
    with (
        mock.patch.object(ws.shutil, "which", return_value="/usr/bin/hyprctl"),
        mock.patch.object(ws.subprocess, "run", side_effect=lambda cmd, **_kw: hypr_calls.append(list(cmd))),
    ):
        ws.record_minimized_home(
            "0xagy3", 3, "antigravity", "Antigravity — Workspace", homes_path=homes_p, conf_path=conf_p, apply_hypr=True
        )
    assert "workspace = 3, persistent:true" in conf_p.read_text(encoding="utf-8")
    assert ["hyprctl", "keyword", "workspace", "3, persistent:true"] in hypr_calls

    clients_3vis_1min = [
        {"address": "0xsh3", "class": "Desk", "title": "AitherShell — Terminal", "mapped": True, "floating": False, "workspace": {"id": 3, "name": "3"}, "at": [10, 42], "size": [944, 568]},
        {"address": "0xdis3", "class": "Desk", "title": "Discord — AitherBrowser", "mapped": True, "floating": False, "workspace": {"id": 3, "name": "3"}, "at": [10, 622], "size": [944, 568]},
        {"address": "0xcap3", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "Capture Studio", "mapped": True, "floating": False, "workspace": {"id": 3, "name": "3"}, "at": [967, 43], "size": [466, 1146]},
        {"address": "0xagy3", "class": "antigravity", "title": "Antigravity — Workspace", "mapped": True, "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}, "at": [12, 44], "size": [1896, 1144]},
    ]
    homes = wm.load_minimized_homes(path=homes_p)

    # 1. Top bar WS 3 strip shows all 3 visible apps AND minimized Antigravity
    wins_ws3 = ws._sorted_windows(active_ws=3, scope_active_ws=True, clients=clients_3vis_1min, homes=homes)
    assert [w["address"] for w in wins_ws3] == ["0xcap3", "0xdis3", "0xsh3", "0xagy3"]
    agy_slot = ws.format_slot_payload(wins_ws3[3], n_vis=4, compact=False, unified=True, active_addr="0xsh3", active_ws=3)
    assert agy_slot["text"].startswith("⬇ ⚡")
    assert "minimized" in agy_slot["class"] and "shelved" in agy_slot["class"]
    assert "Minimized on WS 3 — click to restore" in agy_slot["tooltip"]

    # 2. Stage Manager left strip state includes minimized Antigravity on WS 3
    stage_min = st.collect_workspace_minimized_state(3, clients_3vis_1min, homes=homes)
    assert [c["address"] for c in stage_min] == ["0xagy3"]
    assert stage_min[0]["minimized"] is True and stage_min[0]["orphaned"] is False

    # 3. Docked pill prioritizes active WS 3 first and marks `on-active-ws`
    pill = ws.build_docked_pill_payload(clients_3vis_1min, [], homes=homes, active_ws=3)
    assert "D3:⚡" in pill["text"]
    assert "on-active-ws" in pill["class"]
    assert "Desktop 3 (Current)" in pill["tooltip"]

    # 4. Even with 4 visible + 1 minimized on WS 3 (5 total -> Antigravity on page 2):
    #    - waybar-unified.jsonc hands modules-left to native awnix-stage Stage Top Bar (which ALWAYS
    #      includes minimized Antigravity in current_apps + desktop/stage hover pop-outs)
    #    - fallback custom/nav-right shows amber `+1⬇ ▶` badge naming Antigravity
    #    - layer=="stage" STILL retains WS 3's minimized Antigravity
    uni_cfg = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    assert uni_cfg["modules-left"] == [] and "custom/minimized" in uni_cfg
    tb_m = st.build_stage_topbar_model(clients_3vis_1min, active_ws_id=3, active_win_addr="0xsh3", stage_mode="tile", homes=homes)
    assert any(w["address"] == "0xagy3" and w["state"] == "minimized" for w in tb_m["current_apps"])

    clients_4vis_1min = clients_3vis_1min + [
        {"address": "0xcap3b", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "Capture 2", "mapped": True, "floating": False, "workspace": {"id": 3, "name": "3"}, "at": [1447, 43], "size": [462, 1146]},
    ]
    monkeypatch.setattr(ws, "load_minimized_homes", lambda path=None: homes)
    monkeypatch.setattr(
        ws,
        "_hypr_json",
        lambda cmd: {"id": 3} if cmd == "activeworkspace" else ({"address": "0xsh3"} if cmd == "activewindow" else clients_4vis_1min),
    )
    out: List[Dict[str, Any]] = []
    monkeypatch.setattr("builtins.print", lambda s: out.append(json.loads(s)))
    assert ws.main(["awnix-window-strip", "nav-right", "--unified"]) == 0
    assert "+1⬇ ▶" == out[-1]["text"]
    assert "has-minimized" in out[-1]["class"]
    assert "Antigravity" in out[-1]["tooltip"]

    # Switching strip view to `stage` must STILL include WS 3's minimized Antigravity
    state_p.write_text(json.dumps({"offset": 0, "compact": False, "layer": "stage"}), encoding="utf-8")
    out.clear()
    assert ws.main(["awnix-window-strip", "nav-left", "--unified"]) == 0
    assert "Minimized here (1)" in out[-1]["tooltip"]


def test_strict_workspace_scoping_ws1_minimized_isolated_from_ws3_and_visible_on_ws1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    ws = _load("stage_scope_ws_mod", "awnix-window-strip")
    st = _load("stage_scope_st_mod", "awnix-stage")

    # Exact live awnix0 layout: 3 minimized Capture Studio windows on WS 1, 4 visible apps on WS 3
    clients = [
        {"address": "0xc1", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "awnix-111523.png — Aither Capture Studio", "mapped": True, "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}},
        {"address": "0xc2", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "awnix-111541.png — Aither Capture Studio", "mapped": True, "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}},
        {"address": "0xc3", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "awnix-111652.png — Aither Capture Studio", "mapped": True, "floating": True, "workspace": {"id": -97, "name": "special:minimized"}},
        {"address": "0xsh", "class": "Desk", "title": "AitherShell — Terminal", "mapped": True, "floating": False, "workspace": {"id": 3, "name": "3"}},
        {"address": "0xag", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": False, "workspace": {"id": 4, "name": "4"}},
    ]
    homes = {
        "0xc1": {"home_ws": 1, "class": "chrome-127.0.0.1__capture-studio-Default", "title": "awnix-111523.png", "ts": 1.0},
        "0xc2": {"home_ws": 1, "class": "chrome-127.0.0.1__capture-studio-Default", "title": "awnix-111541.png", "ts": 2.0},
        "0xc3": {"home_ws": 1, "class": "chrome-127.0.0.1__capture-studio-Default", "title": "awnix-111652.png", "ts": 3.0},
    }

    # On WS 3: WS 1 minimized apps do NOT clutter WS 3 tabs or WS 3 Stage Strip
    wins_ws3 = ws._sorted_windows(active_ws=3, scope_active_ws=True, clients=clients, homes=homes)
    assert [w["address"] for w in wins_ws3] == ["0xsh"]
    assert st.collect_workspace_minimized_state(3, clients, homes=homes) == []

    # Yet custom/minimized clearly tells the user all 3 minimized apps live on Desktop 1!
    pill_ws3 = ws.build_docked_pill_payload(clients, [], homes=homes, active_ws=3)
    assert "3" in pill_ws3["text"] and "D1:" in pill_ws3["text"]
    assert "Desktop 1:" in pill_ws3["tooltip"]
    assert "awnix-111523" in pill_ws3["tooltip"] and "awnix-111652" in pill_ws3["tooltip"]

    # Switching to WS 1 immediately shows all 3 minimized apps ready to click in top bar AND Stage Manager!
    wins_ws1 = ws._sorted_windows(active_ws=1, scope_active_ws=True, clients=clients, homes=homes)
    assert [w["address"] for w in wins_ws1] == ["0xc1", "0xc2", "0xc3"]
    assert all(w["minimized"] and w["home_ws"] == 1 for w in wins_ws1)
    assert [c["address"] for c in st.collect_workspace_minimized_state(1, clients, homes=homes)] == ["0xc1", "0xc2", "0xc3"]


def test_clicking_minimized_pill_in_topbar_and_stage_restores_cleanly_without_bounce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    ws = _load("stage_restore_ws_mod", "awnix-window-strip")
    st = _load("stage_restore_st_mod", "awnix-stage")

    homes_p = tmp_path / ".local" / "state" / "awnix" / "minimized-homes.json"
    conf_p = tmp_path / ".config" / "hypr" / "conf.d" / "79-awnix-minimized-workspaces.conf"
    state_p = tmp_path / "window-strip-state.json"
    monkeypatch.setattr(ws, "STATE_FILE", state_p)
    monkeypatch.setattr(ws, "_notify_waybar_strip", lambda: None)

    # 1. Tile mode click on minimized pill in top bar restores via 2-phase awnix_wm.restore_window and releases home
    wm.record_minimized_home("0xagy3", 3, "antigravity", "Antigravity", homes_path=homes_p, conf_path=conf_p, apply_hypr=False)
    clients = [
        {"address": "0xagy3", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}, "at": [10, 40], "size": [1400, 900]},
    ]
    subproc_cmds: List[List[str]] = []
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: False)
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: {"id": 3} if cmd == "activeworkspace" else clients)
    monkeypatch.setattr(ws.subprocess, "run", lambda cmd, **_kw: subproc_cmds.append(list(cmd)) or mock.Mock(returncode=0))
    monkeypatch.setattr(ws.time, "sleep", lambda _s: None)

    assert ws.main(["awnix-window-strip", "focus", "0", "--unified"]) == 0
    batch_strs = [" ".join(c) for c in subproc_cmds if "--batch" in c]
    assert len(batch_strs) >= 2, f"Expected two-phase restore, got {batch_strs}"
    assert "movetoworkspacesilent 3,address:0xagy3" in batch_strs[0]
    assert "settiled" not in batch_strs[0], "Phase 1 must NEVER dispatch settiled before moving off special:*"
    assert "settiled address:0xagy3" in batch_strs[1]
    assert "focuswindow address:0xagy3" in batch_strs[1]
    assert "0xagy3" not in wm.load_minimized_homes(home=tmp_path)

    # 2. Stage Manager restore_minimized_onto_stage restores via awnix_wm.restore_window (NO settiled!) + stages onto WS 3
    wm.record_minimized_home("0xagy3", 3, "antigravity", "Antigravity", home=tmp_path, apply_hypr=False)
    batches: List[List[str]] = []
    clients_stage = [
        {"address": "0xsh3", "class": "Desk", "title": "AitherShell — Terminal", "mapped": True, "floating": True, "workspace": {"id": 3, "name": "3"}, "at": [240, 42], "size": [1660, 1140], "focusHistoryID": 0},
        {"address": "0xagy3", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": True, "workspace": {"id": -97, "name": "special:minimized"}, "at": [12, 44], "size": [1660, 1140], "focusHistoryID": 1},
    ]

    def fake_stage_hypr_json(cmd):
        if cmd == ["monitors"]:
            return [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [0, 32, 0, 0]}]
        if cmd == ["activeworkspace"]:
            return {"id": 3, "name": "3"}
        if cmd == ["clients"]:
            return clients_stage
        return []

    monkeypatch.setattr(st, "hypr_json", fake_stage_hypr_json)
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(st, "capture_window_thumbnail", lambda _w: None)
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda **_kw: None)
    monkeypatch.setattr(st, "load_stage_config", lambda: {"autohide": False, "strip_width": 208, "capture_thumbnails": False})
    monkeypatch.setattr(st.time, "sleep", lambda _s: None)

    res = st.restore_minimized_onto_stage("0xagy3")
    assert res["ok"] is True and res["restored_from_minimized"] is True
    assert res["workspace"] == 3 and res["active"] == ["0xagy3"]
    flat = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent 3,address:0xagy3" in flat
    assert "dispatch setprop address:0xagy3 alpha 1.00 lock" in flat
    assert "dispatch focuswindow address:0xagy3" in flat
    assert not any("settiled" in c for c in flat), f"Stage restore must never emit settiled: {flat}"
    assert "0xagy3" not in wm.load_minimized_homes(home=tmp_path)


def test_zero_black_hole_orphaned_special_apps_never_hidden(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    ws = _load("stage_orphan_ws_mod", "awnix-window-strip")
    st = _load("stage_orphan_st_mod", "awnix-stage")

    # Empty minimized-homes.json — yet two real apps sit in special:hotbar & special:minimized + one Desk chrome overlay
    clients = [
        {"address": "0xorph1", "class": "antigravity", "title": "Lost Antigravity", "mapped": True, "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}},
        {"address": "0xorph2", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "Lost Capture", "mapped": True, "floating": True, "workspace": {"id": -97, "name": "special:minimized"}},
        {"address": "0xchrome", "class": "Desk", "title": "Needs you", "mapped": True, "floating": True, "size": [285, 25], "workspace": {"id": -94, "name": "special:hotbar"}},
        {"address": "0xvis3", "class": "foot", "title": "Terminal", "mapped": True, "floating": False, "workspace": {"id": 3, "name": "3"}},
    ]

    # 1. Canonical awnix_wm helper surfaces BOTH orphaned apps and excludes Desk chrome
    wm_min = wm.minimized_windows_for_workspace(clients, 3, homes={}, include_orphans=True, home=tmp_path)
    assert [c["address"] for c in wm_min] == ["0xorph1", "0xorph2"]
    assert all(c["orphaned"] is True and c["home_ws"] == 0 for c in wm_min)

    # 2. Top bar shows both orphaned apps on WS 3 AND in docked-pill
    wins_ws3 = ws._sorted_windows(active_ws=3, scope_active_ws=True, clients=clients, homes={})
    assert [w["address"] for w in wins_ws3] == ["0xvis3", "0xorph1", "0xorph2"]
    slot_orph = ws.format_slot_payload(wins_ws3[1], n_vis=3, compact=False, unified=True, active_addr="0xvis3", active_ws=3)
    assert "orphaned" in slot_orph["class"] and "minimized" in slot_orph["class"]
    assert "WS 3" in slot_orph["tooltip"]
    pill = ws.build_docked_pill_payload(clients, [], homes={}, active_ws=3)
    assert "2" in pill["text"] and "Lost Antigravity" in pill["tooltip"] and "Lost Capture" in pill["tooltip"]

    # 3. Stage Manager surfaces both orphaned apps on WS 3
    st_min = st.collect_workspace_minimized_state(3, clients, homes={})
    assert [c["address"] for c in st_min] == ["0xorph1", "0xorph2"]


def test_docked_pill_never_wipes_minimized_homes_on_hypr_ipc_failure_or_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    ws = _load("stage_ipc_resilience_ws_mod", "awnix-window-strip")

    # Seed an OLD (>10s ago) minimized-homes entry so grace window doesn't mask a wipe bug
    homes_p = tmp_path / ".local" / "state" / "awnix" / "minimized-homes.json"
    homes_p.parent.mkdir(parents=True, exist_ok=True)
    homes_p.write_text(
        json.dumps({"0xagy3": {"home_ws": 3, "class": "antigravity", "title": "Antigravity", "ts": 1.0}}),
        encoding="utf-8",
    )

    out: List[str] = []
    monkeypatch.setattr("builtins.print", lambda s: out.append(s))

    # Case 1: hyprctl clients -j fails/times out (returns None) during reload
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: None)
    assert ws.main(["awnix-window-strip", "docked-pill"]) == 0
    assert "0xagy3" in wm.load_minimized_homes(home=tmp_path), "IPC timeout (None) must NEVER wipe minimized-homes.json"

    # Case 2: hyprctl clients -j returns [] while monitors also returns [] (compositor reloading)
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: [] if cmd in ("clients", "monitors") else {})
    assert ws.main(["awnix-window-strip", "docked-pill"]) == 0
    assert "0xagy3" in wm.load_minimized_homes(home=tmp_path), "Empty clients+monitors during reload must NEVER wipe minimized-homes.json"


def test_stage_strip_reserves_space_4f_cycle_and_fullscreen_isolate_and_3f_up_respect_minimized_homes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    st = _load("stage_4f_preserve_st_mod", "awnix-stage")
    lm = _load("stage_4f_preserve_lm_mod", "awnix-layout-mode")
    gest = _load("stage_4f_preserve_gest_mod", "awnix-gestures")

    wm.record_minimized_home("0xmin3", 3, "antigravity", "Antigravity", home=tmp_path, apply_hypr=False)
    wm.record_minimized_home("0xmin1", 1, "chrome-127.0.0.1__capture-studio-Default", "Capture", home=tmp_path, apply_hypr=False)

    # 1. Stage Manager with 1 active + 0 staged + 1 minimized on WS 3 reserves strip clearance (x >= 226)
    batches: List[List[str]] = []
    clients_ws3 = [
        {"address": "0xact3", "class": "foot", "title": "Terminal", "mapped": True, "floating": False, "workspace": {"id": 3, "name": "3"}, "at": [10, 42], "size": [1900, 1146], "focusHistoryID": 0},
        {"address": "0xmin3", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}, "at": [10, 42], "size": [1900, 1146], "focusHistoryID": 1},
    ]
    monkeypatch.setattr(
        st,
        "hypr_json",
        lambda cmd: (
            [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [0, 32, 0, 0]}]
            if cmd == ["monitors"]
            else {"id": 3, "name": "3"}
            if cmd == ["activeworkspace"]
            else {"address": "0xact3"}
            if cmd == ["activewindow"]
            else clients_ws3
        ),
    )
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(st, "capture_window_thumbnail", lambda _w: None)
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda **_kw: None)
    monkeypatch.setattr(st, "load_stage_config", lambda: {"autohide": False, "strip_width": 208, "capture_thumbnails": False})
    monkeypatch.setattr(st.time, "sleep", lambda _s: None)

    res = st.stage_workspace(3)
    assert res["ok"] is True and res["minimized_count"] == 1
    flat = [c for b in batches for c in b]
    move_cmds = [c for c in flat if c.startswith("dispatch movewindowpixel exact ")]
    assert move_cmds, f"Expected active window framed beside Stage Strip: {flat}"
    placed_x = int(move_cmds[0].split(" ")[3])
    assert placed_x >= 226, f"Active window covered minimized Stage Strip at x={placed_x}"
    assert "0xmin3" in wm.load_minimized_homes(home=tmp_path)

    # 2. 4F Swipe Up/Down cycling (`cycle_staged_window`) cycles active+staged cleanly without losing minimized apps
    st._STAGE_CYCLE_RINGS.clear()
    monkeypatch.setattr(st, "STAGE_RING_FILE", tmp_path / "ring.json")
    clients_ws3_cycle = [
        {"address": "0xact3", "class": "foot", "title": "Terminal", "mapped": True, "floating": True, "workspace": {"id": 3, "name": "3"}, "at": [240, 42], "size": [1660, 1140], "focusHistoryID": 0},
        {"address": "0xstg3", "class": "chromium-browser", "title": "Browser", "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-3"}, "at": [240, 42], "size": [1660, 1140], "focusHistoryID": 1},
        {"address": "0xmin3", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}, "at": [10, 42], "size": [1660, 1140], "focusHistoryID": 2},
    ]
    monkeypatch.setattr(
        st,
        "hypr_json",
        lambda cmd: (
            [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [0, 32, 0, 0]}]
            if cmd == ["monitors"]
            else {"id": 3, "name": "3"}
            if cmd == ["activeworkspace"]
            else {"address": "0xact3"}
            if cmd == ["activewindow"]
            else clients_ws3_cycle
        ),
    )
    monkeypatch.setattr(st, "_osd", lambda *_a: None)
    cyc_fwd = st.cycle_staged_window(1)
    assert cyc_fwd["ok"] is True and cyc_fwd["active"] == ["0xstg3"] and cyc_fwd["minimized_count"] == 1
    assert "0xmin3" in wm.load_minimized_homes(home=tmp_path)

    # 3. fullscreen-isolate on WS 2 respects WS 3 owning a minimized app -> skips WS 3 and isolates to WS 4!
    win_a = {"address": "0xa", "class": "foot", "title": "Term", "mapped": True, "floating": False, "workspace": {"id": 2, "name": "2"}, "fullscreen": 0, "fullscreenClient": 0}
    win_b = {"address": "0xb", "class": "chromium-browser", "title": "Docs", "mapped": True, "floating": False, "workspace": {"id": 2, "name": "2"}, "fullscreen": 0, "fullscreenClient": 0}
    plan = lm.plan_fullscreen_isolate(
        win_a,
        [win_a, win_b],
        [{"id": 2, "windows": 2}],
        minimized_homes=wm.load_minimized_homes(home=tmp_path),
    )
    assert plan["action"] == "fullscreen_isolate"
    assert plan["target_ws"] == 4, f"WS 3 owns minimized Antigravity and must not be overwritten: {plan}"

    # 4. 3F Swipe Up on empty WS 2 must NOT steal WS 1's minimized Capture Studio onto WS 2!
    dispatches: List[tuple[str, str]] = []
    clients_ws1_min = [
        {"address": "0xmin1", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "Capture", "mapped": True, "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}},
    ]
    monkeypatch.setattr(gest, "_is_super_held", lambda: False)
    monkeypatch.setattr(gest, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(gest, "_cursor_pos", lambda: (500, 400))
    monkeypatch.setattr(gest, "load_config", lambda: dict(gest.DEFAULT_CONFIG))
    monkeypatch.setattr(
        gest,
        "_hypr_json",
        lambda args: (
            [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [0, 32, 0, 0]}]
            if args == ["monitors"]
            else {"id": 2, "name": "2"}
            if args == ["activeworkspace"]
            else clients_ws1_min
            if args == ["clients"]
            else {}
        ),
    )
    monkeypatch.setattr(gest, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    gest._LAST_MIN_TS = 0.0
    gest.trigger_swipe(3, 0.0, -140.0)
    assert not any("recall" in arg for _, arg in dispatches), (
        f"3F Up on empty WS 2 must not steal WS 1's minimized app via recall: {dispatches}"
    )


def test_hyprland_045_cross_ws_settiled_reanchors_windows_to_home_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Hyprland 0.45+ `settiled` pulls inactive-WS floating windows onto the active WS unless re-anchored."""
    monkeypatch.setenv("HOME", str(tmp_path))
    st = _load("stage_reanchor_st_mod", "awnix-stage")

    # 1. restore_window(..., switch_ws=False) re-anchors onto dest_ws after settiled
    batches: List[List[str]] = []
    parked = [
        {"address": "0xbg9", "class": "antigravity", "title": "BG", "floating": True, "workspace": {"id": -94, "name": "special:hotbar"}}
    ]
    res = wm.restore_window(
        "0xbg9",
        target_ws=9,
        retile_if_tile_mode=True,
        focus=False,
        switch_ws=False,
        home=tmp_path,
        clients=parked,
        active_ws=2,
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
        _sleep_fn=lambda _s: None,
        _layout_mode_fn=lambda: "tile",
    )
    assert res["ok"] is True and res["target_ws"] == 9
    assert batches[0] == ["dispatch movetoworkspacesilent 9,address:0xbg9"]
    assert "dispatch settiled address:0xbg9" in batches[1]
    assert "dispatch movetoworkspacesilent 9,address:0xbg9" in batches[1]
    assert batches[1].index("dispatch settiled address:0xbg9") < batches[1].index(
        "dispatch movetoworkspacesilent 9,address:0xbg9"
    )

    # 2. awnix-stage restore_all_staged_windows(retile=True) re-anchors non-active-WS windows onto their own home_ws!
    stage_batches: List[List[str]] = []
    clients = [
        {"address": "0xw1", "class": "antigravity", "title": "WS1", "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-1"}},
        {"address": "0xw2", "class": "foot", "title": "WS2", "mapped": True, "floating": True, "workspace": {"id": 2, "name": "2"}},
    ]
    monkeypatch.setattr(
        st,
        "hypr_json",
        lambda cmd: {"id": 2, "name": "2"} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []),
    )
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: stage_batches.append(list(cmds)))
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda **_kw: None)
    monkeypatch.setattr(st.time, "sleep", lambda _s: None)

    st.restore_all_staged_windows(retile=True)
    assert len(stage_batches) == 2
    p2 = stage_batches[1]
    assert "dispatch settiled address:0xw1" in p2
    assert "dispatch movetoworkspacesilent 1,address:0xw1" in p2
    assert p2.index("dispatch settiled address:0xw1") < p2.index("dispatch movetoworkspacesilent 1,address:0xw1")
    assert "dispatch movetoworkspacesilent 2,address:0xw2" not in p2

