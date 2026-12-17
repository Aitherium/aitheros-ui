"""TDD regression tests for Stage Manager enforcement, portal z-order, awbeam/tiled focus, and off-screen clamping."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any, Dict, List

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_auto_raise_never_buries_open_portal_dialog_and_raises_clicked_portal(monkeypatch):
    st = _load("awnix_stage_portal_z_mod", "awnix-stage")
    dispatched: List[str] = []
    clients = [
        {
            "address": "0xagy",
            "class": "antigravity",
            "title": "Critiquing Perplexity Hydra RL Blog",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [1050, 760],
            "size": [1020, 620],
        },
        {
            "address": "0xpicker",
            "class": "xdg-desktop-portal-gtk",
            "title": "Open Files",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [4, 24],
            "size": [920, 600],
        },
    ]

    monkeypatch.setattr(st, "load_layout_mode", lambda: "tile")
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 4} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))

    # 1. Focusing parent Antigravity while Open Files portal is open on WS 4 MUST:
    #    - clamp Antigravity inside work_area (it overflowed right x=2070 > 1912 and bottom y=1380 > 1132)
    #    - keep Open Files raised ABOVE Antigravity so Open Files never gets stuck behind it!
    st.auto_raise_window("0xagy")
    assert any("movewindowpixel exact " in c and "address:0xagy" in c for c in dispatched), (
        f"Off-screen floating Antigravity must be clamped into work_area: {dispatched}"
    )
    agy_top_idx = [i for i, c in enumerate(dispatched) if c == "dispatch alterzorder top,address:0xagy"]
    picker_top_idx = [i for i, c in enumerate(dispatched) if c == "dispatch alterzorder top,address:0xpicker"]
    assert agy_top_idx and picker_top_idx and picker_top_idx[-1] > agy_top_idx[-1], (
        f"Open portal dialog 0xpicker must stay raised ABOVE 0xagy: {dispatched}"
    )

    # 2. Clicking the portal dialog directly MUST raise & clamp it (never silently ignored!)
    dispatched.clear()
    st.auto_raise_window("0xpicker")
    assert "dispatch alterzorder top,address:0xpicker" in dispatched, (
        f"Clicking portal dialog must raise it to top: {dispatched}"
    )


def test_auto_raise_respects_awbeam_covered_by_floating_app_and_clamps_under_hotbar(monkeypatch):
    st = _load("awnix_stage_awbeam_z_mod", "awnix-stage")
    dispatched: List[str] = []
    clients = [
        {
            "address": "0xawbeam",
            "class": "com.moonlight_stream.Moonlight",
            "title": "awbeam",
            "mapped": True,
            "floating": False,
            "workspace": {"id": 4, "name": "4"},
            "at": [19, 43],
            "size": [1890, 1090],
        },
        {
            "address": "0xagy",
            "class": "antigravity",
            "title": "Antigravity",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [960, 620],
            "size": [960, 620],
        },
        {
            "address": "0xdec",
            "class": "chrome-127.0.0.1__decisions-Default",
            "title": "Decision Center",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 5, "name": "5"},
            "at": [707, 1168],
            "size": [505, 329],
        },
    ]

    monkeypatch.setattr(st, "load_layout_mode", lambda: "tile")
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 4} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))

    # Clicking tiled awbeam covered by floating Antigravity in tile mode must retile Antigravity (never ignore awbeam!)
    st.auto_raise_window("0xawbeam")
    assert "dispatch settiled address:0xagy" in dispatched, (
        f"Focusing tiled awbeam covered by floating Antigravity must retile Antigravity: {dispatched}"
    )

    # Focusing a floating window stranded at y=1168 under the bottom hotbar on WS 5 must clamp it back into work_area
    dispatched.clear()
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 5} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    st.auto_raise_window("0xdec")
    move_cmds = [c for c in dispatched if "movewindowpixel exact " in c and "address:0xdec" in c]
    assert move_cmds, f"Window stranded at y=1168 must be clamped above bottom hotbar: {dispatched}"
    # Extract y coordinate and verify y + 329 <= 40 + 1092 = 1132
    coords = move_cmds[0].split("exact ")[1].split(",")[0].split()
    assert int(coords[1]) + 329 <= 1132, f"Clamped y={coords[1]} still clips bottom hotbar!"


def test_cascade_mode_enforces_stage_manager_on_focus_when_multiple_unpaired_windows_overlap(monkeypatch):
    st = _load("awnix_stage_enforce_mod", "awnix-stage")
    assert hasattr(st, "enforce_stage_on_focus"), "awnix-stage must export enforce_stage_on_focus for cascade mode"

    staged_calls: List[Dict[str, Any]] = []
    dispatched: List[str] = []
    clients = [
        {
            "address": "0x1",
            "class": "antigravity",
            "title": "AGY",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [240, 42],
            "size": [1660, 1086],
        },
        {
            "address": "0x2",
            "class": "chromium-browser",
            "title": "Browser",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [120, 80],
            "size": [1500, 960],
        },
    ]

    monkeypatch.setattr(st, "load_layout_mode", lambda: "cascade")
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 4} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    monkeypatch.setattr(st, "stage_workspace", lambda ws_id=None, focus_addr="", **kw: staged_calls.append({"ws": ws_id, "focus": focus_addr}) or {"ok": True})

    # Two overlapping floating windows on WS 4 while Stage Manager (cascade) is ON -> focusing 0x2 MUST park 0x1 via stage_workspace!
    st.enforce_stage_on_focus("0x2")
    assert staged_calls == [{"ws": 4, "focus": "0x2"}], (
        f"Stage Manager must park overlapping background windows on focus change, got: {staged_calls}"
    )

    # Two non-overlapping side-by-side paired windows on WS 4 -> focusing 0x2 must NOT destroy the pair!
    staged_calls.clear()
    dispatched.clear()
    clients[0]["at"], clients[0]["size"] = [230, 42], [820, 1086]
    clients[1]["at"], clients[1]["size"] = [1060, 42], [820, 1086]
    st.enforce_stage_on_focus("0x2")
    assert staged_calls == [], f"Side-by-side paired windows must stay paired: {staged_calls}"
    assert "dispatch alterzorder top,address:0x2" in dispatched


def test_hotbar_and_window_strip_respect_stage_manager_and_raise_top():
    hb_src = (LINUX_DIR / "awnix-mmo-hotbar").read_text(encoding="utf-8")
    ws_src = (LINUX_DIR / "awnix-window-strip").read_text(encoding="utf-8")

    # Hotbar DOCK click & focus helper must route through awnix-stage promote when cascade/Stage Manager is active,
    # and always include alterzorder top when focusing directly.
    assert "def _focus_window_respecting_stage(" in hb_src, (
        "awnix-mmo-hotbar must use a shared _focus_window_respecting_stage helper for DOCK clicks and app focus"
    )
    assert "awnix-stage" in hb_src and "promote" in hb_src, (
        "awnix-mmo-hotbar must promote through awnix-stage when Stage Manager is active"
    )
    # Window strip must promote any stageable window when Stage Manager is active (not only special:stage-*)
    assert "if stage_on and not is_stage_exempt and stage_bin.exists():" in ws_src, (
        "awnix-window-strip must respect Stage Manager when switching between visible overlapping windows too"
    )
