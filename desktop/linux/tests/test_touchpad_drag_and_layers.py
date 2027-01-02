"""Tests for 2-finger hold+drag window moving, deterministic window layer cycling, and Stage Manager integration."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_2f_normal_scroll_and_pinch_never_latch_window_drag(monkeypatch):
    g = _load("awnix_gestures_2f_noop_mod", "awnix-gestures")
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    keywords: list[tuple[str, str]] = []
    batches: list[list[str]] = []
    monkeypatch.setattr(g, "_hypr_keyword", lambda k, v: keywords.append((k, v)))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))

    dragger = g.TwoFingerHoldDragger()
    # 1. Normal 2F scroll moves >=55 MT units within 80ms -> permanently aborted for this contact
    assert dragger.feed([(0, (1000, 700)), (1, (1250, 700))], now=1.00) is None
    assert dragger.feed([(0, (1000, 780)), (1, (1250, 780))], now=1.08) is None
    assert dragger.aborted is True
    # Even pausing completely still for 0.8s mid-scroll must NEVER hijack into window drag!
    assert dragger.poll(now=1.90) is None
    assert dragger.is_latched() is False
    assert not keywords and not batches

    # Lift fingers resets cleanly
    assert dragger.feed([], now=2.00) is None
    assert dragger.aborted is False

    # 2. Normal 2F pinch zoom spreads >=55 MT units within 90ms -> aborts drag
    assert dragger.feed([(0, (1000, 700)), (1, (1200, 700))], now=3.00) is None
    assert dragger.feed([(0, (940, 700)), (1, (1260, 700))], now=3.09) is None
    assert dragger.aborted is True
    assert dragger.poll(now=3.60) is None
    assert dragger.is_latched() is False
    assert not keywords and not batches


def test_2f_hold_drag_latches_motionless_suppresses_scroll_floats_tiled_and_restores_scroll(monkeypatch):
    g = _load("awnix_gestures_2f_drag_mod", "awnix-gestures")
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "time", mock.Mock(monotonic=g.time.monotonic, sleep=lambda _s: None))
    g._SCROLL_SUPPRESSED = False
    g._SAVED_SCROLL_FACTOR = 1.0

    keywords: list[tuple[str, str]] = []
    batches: list[list[str]] = []
    osds: list[str] = []

    fake_win = {
        "address": "0xstrata",
        "class": "chrome-127.0.0.1__strata-Default",
        "title": "AitherStrata",
        "at": [11, 43],
        "size": [1200, 800],
        "floating": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
        "workspace": {"id": 3, "name": "3"},
    }

    monkeypatch.setattr(g, "_resolve_active_user_window", lambda prefer_cursor=True: dict(fake_win))
    monkeypatch.setattr(g, "_work_area", lambda: (8, 40, 1904, 1140))
    monkeypatch.setattr(g, "_hypr_json", lambda args: {"float": 1.0} if args == ["getoption", "input:touchpad:scroll_factor"] else [])
    monkeypatch.setattr(g, "_hypr_keyword", lambda k, v: keywords.append((k, v)))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "_osd", lambda m: osds.append(m))

    dragger = g.TwoFingerHoldDragger()
    # Put 2 fingers down and hold completely motionless
    assert dragger.feed([(0, (1000, 700)), (1, (1240, 700))], tp_max_x=2833.0, tp_max_y=1723.0, now=10.00) is None
    assert dragger.is_pending() is True
    assert dragger.poll(now=10.15) is None
    assert dragger.is_latched() is False

    # Motionless poll at 10.30 (>= 0.28s delay) latches drag & suppresses scroll_factor!
    assert dragger.poll(now=10.30) == "2f_drag_latch"
    assert dragger.is_latched() is True
    assert ("input:touchpad:scroll_factor", "0.0") in keywords
    assert any("alpha 0.94 lock" in c for b in batches for c in b)
    # Tiled window is NOT yet un-tiled until user actually moves fingers
    assert not any("setfloating" in c for b in batches for c in b)

    # Slide 2 fingers right and up -> promotes tiled window via two-phase float-in-place and moves!
    assert dragger.feed([(0, (1030, 690)), (1, (1270, 690))], tp_max_x=2833.0, tp_max_y=1723.0, now=10.33) == "2f_drag_move"
    flat = [c for b in batches for c in b]
    assert "dispatch setfloating address:0xstrata" in flat
    assert "dispatch resizewindowpixel exact 1200 800,address:0xstrata" in flat

    # Continue dragging strongly right and way up (should clamp ny >= work_y = 40!)
    batches.clear()
    assert dragger.feed([(0, (1430, 100)), (1, (1670, 100))], tp_max_x=2833.0, tp_max_y=1723.0, now=10.37) == "2f_drag_move"
    move_cmds = [c for b in batches for c in b if c.startswith("dispatch movewindowpixel exact ")]
    assert move_cmds
    coords = move_cmds[-1].split("exact ")[1].split(",")[0].split()
    mx_px, my_px = int(coords[0]), int(coords[1])
    assert mx_px > 200, f"expected window dragged right, got x={mx_px}"
    assert my_px == 40, f"expected top bar clamp y=40, got y={my_px}"

    # Brief 30ms 1-finger bounce does NOT drop drag
    assert dragger.feed([(0, (1430, 100))], now=10.40) is None
    assert dragger.is_latched() is True

    # Holding 1 finger for >=65ms ends drag cleanly via poll() and restores scroll_factor & alpha 1.00!
    batches.clear()
    assert dragger.poll(now=10.46) == "2f_drag_end"
    assert dragger.is_latched() is False
    assert keywords[-1] == ("input:touchpad:scroll_factor", "1")
    end_flat = [c for b in batches for c in b]
    assert "dispatch setprop address:0xstrata alpha 1.00 lock" in end_flat
    assert "dispatch alterzorder top,address:0xstrata" in end_flat
    assert "dispatch focuswindow address:0xstrata" in end_flat


def test_2f_hold_without_move_keeps_tiled_window_tiled_and_restores_scroll(monkeypatch):
    g = _load("awnix_gestures_2f_tap_mod", "awnix-gestures")
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    g._SCROLL_SUPPRESSED = False
    g._SAVED_SCROLL_FACTOR = 1.0

    keywords: list[tuple[str, str]] = []
    batches: list[list[str]] = []
    fake_win = {
        "address": "0xtiled",
        "class": "foot",
        "title": "Terminal",
        "at": [10, 42],
        "size": [900, 1000],
        "floating": False,
        "fullscreen": 0,
        "workspace": {"id": 1, "name": "1"},
    }
    monkeypatch.setattr(g, "_resolve_active_user_window", lambda prefer_cursor=True: dict(fake_win))
    monkeypatch.setattr(g, "_work_area", lambda: (8, 40, 1904, 1140))
    monkeypatch.setattr(g, "_hypr_json", lambda args: {"float": 1.0} if args == ["getoption", "input:touchpad:scroll_factor"] else [])
    monkeypatch.setattr(g, "_hypr_keyword", lambda k, v: keywords.append((k, v)))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "_osd", lambda _m: None)

    dragger = g.TwoFingerHoldDragger()
    dragger.feed([(0, (800, 600)), (1, (1000, 600))], now=1.00)
    assert dragger.poll(now=1.32) == "2f_drag_latch"
    assert dragger.feed([], now=1.40) == "2f_drag_end"
    flat = [c for b in batches for c in b]
    assert not any("setfloating" in c for c in flat), "Stationary 2F hold+release without moving must NOT untile window"
    assert keywords[-1] == ("input:touchpad:scroll_factor", "1")


def test_cycle_window_layer_full_ring_no_pingpong_floats_tiled_and_keeps_portal_top(monkeypatch):
    g = _load("awnix_gestures_layers_mod", "awnix-gestures")
    g._LAYER_STACKS.clear()
    g._LAYER_LAST_CYCLE_TS.clear()

    # Exact live WS 3 scene: 2 floating apps + 1 tiled app underneath + 1 open file-picker portal
    clients = [
        {"address": "0xagy", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": True, "fullscreen": 0, "pinned": False, "focusHistoryID": 0, "at": [712, 146], "size": [1164, 758], "workspace": {"id": 3, "name": "3"}},
        {"address": "0xchr", "class": "chromium-browser", "title": "Chromium", "mapped": True, "floating": True, "fullscreen": 0, "pinned": False, "focusHistoryID": 1, "at": [966, 43], "size": [943, 1146], "workspace": {"id": 3, "name": "3"}},
        {"address": "0xstr", "class": "chrome-127.0.0.1__strata-Default", "title": "AitherStrata", "mapped": True, "floating": False, "fullscreen": 0, "pinned": False, "focusHistoryID": 2, "at": [11, 43], "size": [1898, 1146], "workspace": {"id": 3, "name": "3"}},
        {"address": "0xpick", "class": "xdg-desktop-portal-gtk", "title": "Open Files", "mapped": True, "floating": True, "fullscreen": 0, "pinned": False, "focusHistoryID": 3, "at": [40, 60], "size": [800, 600], "workspace": {"id": 3, "name": "3"}},
    ]
    active = {"address": "0xagy"}
    batches: list[list[str]] = []

    def fake_hypr_json(args: list[str]) -> Any:
        if args == ["activeworkspace"]:
            return {"id": 3, "name": "3"}
        if args == ["activewindow"]:
            return dict(active)
        if args == ["clients"]:
            return clients
        return []

    def fake_batch(cmds: list[str]) -> None:
        batches.append(list(cmds))
        for c in cmds:
            if c.startswith("dispatch focuswindow address:"):
                active["address"] = c.split("address:", 1)[1].strip()
            elif c.startswith("dispatch setfloating address:"):
                fa = c.split("address:", 1)[1].strip()
                for cl in clients:
                    if cl["address"] == fa:
                        cl["floating"] = True

    monkeypatch.setattr(g, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(g, "_hypr_json", fake_hypr_json)
    monkeypatch.setattr(g, "_hypr_batch", fake_batch)
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "_osd", lambda _m: None)
    monkeypatch.setattr(g.time, "sleep", lambda _s: None)

    # 1. Forward (+1): pulls backmost tiled AitherStrata cleanly to front via two-phase float-in-place!
    r1 = g.cycle_window_layer(+1, now=100.0)
    assert r1["ok"] is True and r1["front"] == "0xstr"
    assert r1["stack"] == ["0xstr", "0xagy", "0xchr"]
    flat1 = [c for b in batches for c in b]
    assert "dispatch setfloating address:0xstr" in flat1
    assert "dispatch resizewindowpixel exact 1898 1146,address:0xstr" in flat1
    assert "dispatch focuswindow address:0xstr" in flat1
    # Open portal dialog MUST stay raised after AitherStrata!
    assert flat1[-1] == "dispatch alterzorder top,address:0xpick"

    # 2. Backward (-1) three times visits EVERY layer in order without ping-ponging!
    batches.clear()
    r2 = g.cycle_window_layer(-1, now=100.2)
    assert r2["front"] == "0xagy" and r2["stack"] == ["0xagy", "0xchr", "0xstr"]
    r3 = g.cycle_window_layer(-1, now=100.4)
    assert r3["front"] == "0xchr" and r3["stack"] == ["0xchr", "0xstr", "0xagy"]
    r4 = g.cycle_window_layer(-1, now=100.6)
    assert r4["front"] == "0xstr" and r4["stack"] == ["0xstr", "0xagy", "0xchr"]


def test_cycle_window_layer_preserves_pure_tiled_splits_and_routes_stage_manager(monkeypatch):
    g = _load("awnix_gestures_layers_mode_mod", "awnix-gestures")
    g._LAYER_STACKS.clear()
    g._LAYER_LAST_CYCLE_TS.clear()

    # 1. Pure side-by-side tiled workspace -> cycles focus without floating splits
    tiled_clients = [
        {"address": "0xleft", "class": "foot", "title": "Left", "mapped": True, "floating": False, "fullscreen": 0, "pinned": False, "focusHistoryID": 0, "at": [10, 42], "size": [940, 1080], "workspace": {"id": 2, "name": "2"}},
        {"address": "0xright", "class": "antigravity", "title": "Right", "mapped": True, "floating": False, "fullscreen": 0, "pinned": False, "focusHistoryID": 1, "at": [960, 42], "size": [940, 1080], "workspace": {"id": 2, "name": "2"}},
    ]
    batches: list[list[str]] = []
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(g, "_hypr_json", lambda a: {"id": 2} if a == ["activeworkspace"] else ({"address": "0xleft"} if a == ["activewindow"] else tiled_clients))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "_osd", lambda _m: None)

    res = g.cycle_window_layer(+1, now=10.0)
    assert res["ok"] is True and res["front"] == "0xright"
    flat = [c for b in batches for c in b]
    assert flat == ["dispatch focuswindow address:0xright"]

    # 2. Stage Manager (`cascade`) mode -> prefers unified `switch` and falls back to `next`/`prev`
    stage_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "cascade")
    monkeypatch.setattr(g, "_stage_ipc", lambda payload: (stage_calls.append(payload), {"ok": True})[1])
    res_st = g.cycle_window_layer(+1, now=20.0)
    assert res_st["mode"] == "stage-switch" and stage_calls == [{"cmd": "switch", "dir": 1}]
    res_st_prev = g.cycle_window_layer(-1, now=20.5)
    assert res_st_prev["mode"] == "stage-switch" and stage_calls[-1] == {"cmd": "switch", "dir": -1}

    # Older daemon without `switch` falls back seamlessly to next/prev
    stage_calls.clear()
    monkeypatch.setattr(
        g,
        "_stage_ipc",
        lambda payload: (stage_calls.append(payload), {"ok": False} if payload.get("cmd") == "switch" else {"ok": True})[1],
    )
    res_leg = g.cycle_window_layer(+1, now=21.0)
    assert res_leg["mode"] == "stage" and stage_calls[-1] == {"cmd": "next"}


def test_4f_left_right_3f_twist_and_3f_hold_slide_ready(monkeypatch):
    g = _load("awnix_gestures_bindings_mod", "awnix-gestures")
    layer_dirs: list[int] = []
    dispatches: list[tuple[str, str]] = []
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "cycle_window_layer", lambda d=1: (layer_dirs.append(d), {"ok": True})[1])
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(g, "_osd", lambda _m: None)

    # Default 4F L/R carries hovered/focused app across desktops (1 <-> 2 <-> 3), even when Stage Manager is ON!
    monkeypatch.setattr(
        g,
        "_resolve_active_user_window",
        lambda prefer_cursor=True: {"address": "0xweb", "class": "chromium-browser", "workspace": {"id": 2, "name": "2"}},
    )
    monkeypatch.setattr(g, "_hypr_json", lambda a: {"id": 2} if a == ["activeworkspace"] else [])
    monkeypatch.setattr(g, "_stage_ipc", lambda *_a, **_k: None)
    g.trigger_swipe(4, 160.0, 0.0)
    g.trigger_swipe(4, -160.0, 0.0)
    assert ("movetoworkspace", "3,address:0xweb") in dispatches
    assert ("movetoworkspace", "1,address:0xweb") in dispatches

    # Opt-in layers mode: 4F Right = Forward (+1), 4F Left = Backward (-1) via cycle_window_layer (never NameError!)
    monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "swipe_4f_lr_mode": "layers"})
    g.trigger_swipe(4, 150.0, 4.0)
    g.trigger_swipe(4, -150.0, 2.0)
    assert layer_dirs == [1, -1]

    # 3F Twist CW (+22) = Forward (+1), CCW (-22) = Backward (-1)
    layer_dirs.clear()
    g.trigger_pinch(3, 1.0, 22.0)
    g.trigger_pinch(3, 1.0, -22.0)
    assert layer_dirs == [1, -1]

    # _is_3f_hold_slide_ready handles long 1.8s holds (no premature 0.90s expiry!) and blocks 0ms quick swipes
    assert g._is_3f_hold_slide_ready(0.0, 0.0, 0.0, 5.0) is False
    assert g._is_3f_hold_slide_ready(5.0, 5.05, 0.05, 5.08) is False
    assert g._is_3f_hold_slide_ready(5.0, 6.80, 1.80, 6.90) is True
    assert g._is_3f_hold_slide_ready(5.0, 6.80, 1.80, 7.60) is False


def test_awnix_win_zorder_cli_cycles_without_pingpong_and_stage_pairs_cycle(tmp_path, monkeypatch):
    zw = _load("awnix_win_zorder_test_mod", "awnix-win-zorder")
    monkeypatch.setattr(zw, "STACK_STATE_FILE", tmp_path / "stack.json")
    monkeypatch.setattr(zw, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(zw, "_osd", lambda _m: None)
    monkeypatch.setattr(zw.time, "sleep", lambda _s: None)

    clients = [
        {"address": "0xa", "class": "a", "title": "A", "mapped": True, "floating": True, "fullscreen": 0, "pinned": False, "focusHistoryID": 0, "at": [10, 40], "size": [800, 600], "workspace": {"id": 1, "name": "1"}},
        {"address": "0xb", "class": "b", "title": "B", "mapped": True, "floating": True, "fullscreen": 0, "pinned": False, "focusHistoryID": 1, "at": [20, 50], "size": [800, 600], "workspace": {"id": 1, "name": "1"}},
        {"address": "0xc", "class": "c", "title": "C", "mapped": True, "floating": True, "fullscreen": 0, "pinned": False, "focusHistoryID": 2, "at": [30, 60], "size": [800, 600], "workspace": {"id": 1, "name": "1"}},
    ]
    active = {"address": "0xa"}
    monkeypatch.setattr(zw, "hypr_json", lambda a: {"id": 1} if a == ["activeworkspace"] else (dict(active) if a == ["activewindow"] else clients))
    monkeypatch.setattr(zw, "hypr_batch", lambda cmds: [active.update(address=c.split("address:", 1)[1].strip()) for c in cmds if c.startswith("dispatch focuswindow address:")])

    assert zw.cycle_layer(-1)["front"] == "0xb"
    assert zw.cycle_layer(-1)["front"] == "0xc"
    assert zw.cycle_layer(-1)["front"] == "0xa"

    # awnix-stage cycle_staged_window handles 2 paired visible windows gracefully when 0 are staged
    st = _load("awnix_stage_pair_cycle_mod", "awnix-stage")
    st._STAGE_CYCLE_RINGS.clear()
    monkeypatch.setattr(st, "STAGE_RING_FILE", tmp_path / "stage-ring-pair.json")
    st_batches: list[list[str]] = []
    pair_clients = [
        {"address": "0x1", "class": "antigravity", "title": "IDE", "mapped": True, "floating": True, "workspace": {"id": 2, "name": "2"}, "focusHistoryID": 0},
        {"address": "0x2", "class": "chromium-browser", "title": "Web", "mapped": True, "floating": True, "workspace": {"id": 2, "name": "2"}, "focusHistoryID": 1},
    ]
    monkeypatch.setattr(st, "hypr_json", lambda a: {"id": 2} if a == ["activeworkspace"] else ({"address": "0x1"} if a == ["activewindow"] else pair_clients))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: st_batches.append(list(cmds)))
    monkeypatch.setattr(st, "_osd", lambda *_a, **_k: None)
    res_p = st.cycle_staged_window(+1)
    assert res_p["ok"] is True and res_p["active"] == ["0x2"]
    assert any("dispatch alterzorder top,address:0x2" in c for b in st_batches for c in b)


def test_4f_up_down_cycles_stage_manager_forward_and_backward_without_pingpong(tmp_path, monkeypatch):
    """4F Swipe Up brings the next Stage Manager app forward (+1); 4F Swipe Down cycles backward (-1) across all apps."""
    g = _load("awnix_gestures_4f_ud_mod", "awnix-gestures")
    layer_dirs: list[int] = []
    stage_cmds: list[dict[str, Any]] = []
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "cycle_window_layer", lambda d=1: (layer_dirs.append(d), {"ok": True})[1])
    monkeypatch.setattr(g, "_stage_ipc", lambda payload: (stage_cmds.append(payload), {"ok": True})[1])
    monkeypatch.setattr(g, "hypr_dispatch", lambda *_a, **_k: None)
    monkeypatch.setattr(g, "_osd", lambda _m: None)

    assert g.DEFAULT_CONFIG["swipe_4f_ud_mode"] == "stage_layers"
    # 4F Swipe Up (negative dy) = Forward (+1); 4F Swipe Down (positive dy) = Backward (-1)
    g.trigger_swipe(4, 14.8, -87.4)
    g.trigger_swipe(4, -8.0, 96.0)
    assert layer_dirs == [1, -1]
    assert not stage_cmds, "Default 4F Up/Down must route via cycle_window_layer, never toggle Stage Manager"

    # Full 3-app Stage Manager ring in awnix-stage: A -> B -> C -> A forward, A -> C -> B -> A backward (zero ping-pong!)
    st = _load("awnix_stage_ring_3apps_mod", "awnix-stage")
    st._STAGE_CYCLE_RINGS.clear()
    monkeypatch.setattr(st, "STAGE_RING_FILE", tmp_path / "stage-ring-3apps.json")
    monkeypatch.setattr(st, "_osd", lambda *_a, **_k: None)

    state = {
        "active": "0xa",
        "clients": [
            {"address": "0xa", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": True, "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 0},
            {"address": "0xb", "class": "Desk", "title": "AitherShell — Terminal", "mapped": True, "floating": True, "workspace": {"id": -99, "name": "special:stage-1"}, "focusHistoryID": 1},
            {"address": "0xc", "class": "chromium-browser", "title": "AitherBrowser", "mapped": True, "floating": True, "workspace": {"id": -99, "name": "special:stage-1"}, "focusHistoryID": 2},
        ],
    }

    def fake_stage_workspace(ws_id=None, *, focus_addr="", **_kw):
        old_active = state["active"]
        state["active"] = focus_addr
        for c in state["clients"]:
            if c["address"] == focus_addr:
                c["workspace"] = {"id": 1, "name": "1"}
                c["focusHistoryID"] = 0
            else:
                c["workspace"] = {"id": -99, "name": "special:stage-1"}
                # Simulate Hyprland focusHistoryID putting previously active window at ID 1 (the old ping-pong trap!)
                c["focusHistoryID"] = 1 if c["address"] == old_active else 2
        return {"ok": True, "workspace": 1, "active": [focus_addr], "staged_count": 2}

    monkeypatch.setattr(
        st,
        "hypr_json",
        lambda a: {"id": 1} if a == ["activeworkspace"] else ({"address": state["active"]} if a == ["activewindow"] else state["clients"]),
    )
    monkeypatch.setattr(st, "stage_workspace", fake_stage_workspace)

    # Forward 3x (4F Up): A -> B -> C -> A (never ping-pongs A <-> B!)
    assert st.cycle_staged_window(+1)["active"] == ["0xb"]
    assert st.cycle_staged_window(+1)["active"] == ["0xc"]
    assert st.cycle_staged_window(+1)["active"] == ["0xa"]

    # Backward 3x (4F Down): A -> C -> B -> A
    assert st.cycle_staged_window(-1)["active"] == ["0xc"]
    assert st.cycle_staged_window(-1)["active"] == ["0xb"]
    assert st.cycle_staged_window(-1)["active"] == ["0xa"]

    # Vertical 4F swipe with slight natural finger splay must NOT false-latch MultiTouchPinchTracker
    g._MT_PINCH_SUPPRESS_UNTIL = 0.0
    mt = g.MultiTouchPinchTracker()
    p0 = [(900.0, 1200.0), (1100.0, 1180.0), (1300.0, 1180.0), (1500.0, 1210.0)]
    p1 = [(910.0, 820.0), (1105.0, 790.0), (1315.0, 795.0), (1525.0, 840.0)]
    mt.feed(p0, now=10.00)
    mt.feed(p0, now=10.04)
    assert mt.feed(p1, now=10.08) is None
    assert mt.latched is False
