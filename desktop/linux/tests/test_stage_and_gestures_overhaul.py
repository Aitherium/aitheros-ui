"""Comprehensive tests for the Stage Manager & Gestures overhaul."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    p = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(p))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_stage_workspace_unfullscreens_and_parks_per_workspace(monkeypatch):
    st = _load("awnix_stage_test_mod", "awnix-stage")
    dispatched: list[str] = []

    def fake_hypr_json(cmd):
        if cmd == ["monitors"]:
            return [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]
        if cmd == ["activeworkspace"]:
            return {"id": 2}
        if cmd == ["activewindow"]:
            return {"address": "0x1", "class": "antigravity"}
        if cmd == ["clients"]:
            return [
                {
                    "address": "0x1",
                    "class": "antigravity",
                    "title": "Antigravity",
                    "mapped": True,
                    "floating": False,
                    "fullscreen": 1,
                    "workspace": {"id": 2, "name": "2"},
                    "focusHistoryID": 0,
                },
                {
                    "address": "0x2",
                    "class": "chromium-browser",
                    "title": "Google Antigravity - Chromium",
                    "mapped": True,
                    "floating": True,
                    "fullscreen": 0,
                    "workspace": {"id": 2, "name": "2"},
                    "focusHistoryID": 1,
                },
                {
                    "address": "0x3",
                    "class": "Desk",
                    "title": "Aither spirit",
                    "mapped": True,
                    "floating": True,
                    "fullscreen": 0,
                    "workspace": {"id": 2, "name": "2"},
                    "focusHistoryID": 2,
                },
            ]
        return []

    monkeypatch.setattr(st, "hypr_json", fake_hypr_json)
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    monkeypatch.setattr(st, "capture_window_thumbnail", lambda _w: None)
    monkeypatch.setattr(st, "load_stage_config", lambda: {"autohide": False, "strip_width": 208, "capture_thumbnails": False})

    res = st.stage_workspace(ws_id=2, focus_addr="0x1")
    assert res["ok"] is True
    assert res["active"] == ["0x1"]
    assert res["staged_count"] == 1
    # Unfocused window parked into per-workspace special:stage-2 (full resolution preserved!)
    assert "dispatch movetoworkspacesilent special:stage-2,address:0x2" in dispatched
    # Fullscreen Antigravity MUST clear fullscreenstate 0 0 before floating/moving!
    assert "dispatch fullscreenstate 0 0" in dispatched
    assert "dispatch setfloating address:0x1" in dispatched
    # Active stage window must clear left Stage Strip (>= 226px)
    move_1 = [c for c in dispatched if c.startswith("dispatch movewindowpixel exact ") and "address:0x1" in c]
    assert len(move_1) == 1
    parts = move_1[0].split()
    ax, ay = int(parts[3]), int(parts[4].split(",")[0])
    assert ax >= 226, f"active stage overlapped Stage Strip: x={ax}"
    assert ay >= 40, f"active stage overlapped top bar: y={ay}"
    # Desk orb must NEVER be touched
    assert not any("0x3" in c for c in dispatched)


def test_stage_pair_places_two_windows_side_by_side(monkeypatch):
    st = _load("awnix_stage_pair_mod", "awnix-stage")
    dispatched: list[str] = []

    def fake_hypr_json(cmd):
        if cmd == ["monitors"]:
            return [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]
        if cmd == ["activeworkspace"]:
            return {"id": 2}
        if cmd == ["activewindow"]:
            return {"address": "0x1", "class": "antigravity"}
        if cmd == ["clients"]:
            return [
                {"address": "0x1", "class": "antigravity", "mapped": True, "workspace": {"id": 2, "name": "2"}, "focusHistoryID": 0},
                {"address": "0x2", "class": "chromium-browser", "mapped": True, "workspace": {"id": -97, "name": "special:stage-2"}, "focusHistoryID": 1},
                {"address": "0x3", "class": "foot", "mapped": True, "workspace": {"id": -97, "name": "special:stage-2"}, "focusHistoryID": 2},
            ]
        return []

    monkeypatch.setattr(st, "hypr_json", fake_hypr_json)
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    monkeypatch.setattr(st, "capture_window_thumbnail", lambda _w: None)
    monkeypatch.setattr(st, "load_stage_config", lambda: {"autohide": False, "strip_width": 208, "capture_thumbnails": False})
    monkeypatch.setattr(st, "_osd", lambda *_a, **_k: None)

    res = st.pair_window_onto_stage("0x2")
    assert res["ok"] is True
    assert res["active"] == ["0x1", "0x2"]
    assert res["staged_count"] == 1
    assert "dispatch movetoworkspacesilent 2,address:0x2" in dispatched
    mv1 = [c for c in dispatched if c.startswith("dispatch movewindowpixel exact ") and "address:0x1" in c][0]
    mv2 = [c for c in dispatched if c.startswith("dispatch movewindowpixel exact ") and "address:0x2" in c][0]
    x1 = int(mv1.split()[3])
    x2 = int(mv2.split()[3])
    assert x2 > x1 + 400, f"paired windows must sit side-by-side: x1={x1}, x2={x2}"


def test_restore_all_staged_returns_every_workspace_home(monkeypatch):
    st = _load("awnix_stage_restore_mod", "awnix-stage")
    dispatched: list[str] = []

    def fake_hypr_json(cmd):
        if cmd == ["activeworkspace"]:
            return {"id": 2}
        if cmd == ["clients"]:
            return [
                {"address": "0x1", "class": "foot", "mapped": True, "workspace": {"id": -91, "name": "special:stage-1"}},
                {"address": "0x2", "class": "chromium-browser", "mapped": True, "workspace": {"id": -92, "name": "special:stage-2"}},
                {"address": "0x3", "class": "antigravity", "mapped": True, "floating": True, "workspace": {"id": 2, "name": "2"}},
            ]
        return []

    monkeypatch.setattr(st, "hypr_json", fake_hypr_json)
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))

    res = st.restore_all_staged_windows(retile=True)
    assert res["restored"] == 2
    assert "dispatch movetoworkspacesilent 1,address:0x1" in dispatched
    assert "dispatch movetoworkspacesilent 2,address:0x2" in dispatched
    assert "dispatch settiled address:0x1" in dispatched
    assert "dispatch settiled address:0x2" in dispatched
    assert "dispatch settiled address:0x3" in dispatched


def test_gestures_pinch_resizer_clears_fullscreen_and_resolves_user_window(monkeypatch):
    g = _load("awnix_gestures_pinch_mod", "awnix-gestures")
    batches: list[list[str]] = []

    def fake_hypr_json(cmd):
        if cmd == ["activewindow"]:
            # Simulate Desk orb holding brief focus when user starts 3F pinch
            return {"address": "0xdesk", "class": "Desk", "pinned": True, "size": [54, 54], "at": [1740, 404]}
        if cmd == ["activeworkspace"]:
            return {"id": 2}
        if cmd == ["monitors"]:
            return [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]
        if cmd == ["clients"]:
            return [
                {
                    "address": "0xide",
                    "class": "antigravity",
                    "mapped": True,
                    "floating": False,
                    "fullscreen": 1,
                    "pinned": False,
                    "at": [19, 43],
                    "size": [1890, 1090],
                    "workspace": {"id": 2, "name": "2"},
                    "focusHistoryID": 0,
                }
            ]
        return []

    monkeypatch.setattr(g, "_hypr_json", fake_hypr_json)
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_osd", lambda *_a: None)
    monkeypatch.setattr(g, "_stage_ipc", lambda *_a, **_k: {"ok": True})

    pr = g.PinchResizer()
    pr.begin()
    assert pr.active is True
    assert pr.addr == "0xide"
    assert pr.was_fullscreen is True

    pr.update(0.78, 0.5)
    assert pr.resized is True
    assert batches, "expected live batch resize"
    flat = [c for b in batches for c in b]
    assert "dispatch fullscreenstate 0 0" in flat
    assert "dispatch setfloating address:0xide" in flat
    assert any(c.startswith("dispatch resizewindowpixel exact ") for c in flat)
    assert pr.end(0.78, 0.5) is True


def test_gestures_cardinal_eliminates_diagonal_landmines_and_micro_swipe_override():
    g = _load("awnix_gestures_cardinal_mod", "awnix-gestures")
    dispatches: list[tuple[str, str]] = []

    # Angled 3F swipe left (dx=-349.6, dy=110.0) MUST stay L, never fire DL (MMO hotbar)!
    assert g._classify_swipe_dir(-349.6, 110.0, allow_diagonals=False) == "L"
    assert g._classify_swipe_dir(-120.0, -90.0, allow_diagonals=False) == "L"

    # Tiny cancelled 3F horizontal swipe (dx=37.1, below 115 fallback threshold) MUST NOT force workspace r+1!
    def fake_hypr_json_ws1(args):
        if args == ["monitors"]:
            return [{"name": "eDP-1", "specialWorkspace": {"id": 0, "name": ""}}]
        if args == ["activeworkspace"]:
            return {"id": 1, "name": "1"}
        return []

    with (
        mock.patch.object(g, "_is_super_held", return_value=False),
        mock.patch.object(g, "SWIPE_NATIVE_SETTLE_S", 0.0),
        mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json_ws1),
        mock.patch.object(g, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
    ):
        g.trigger_swipe(3, 37.1, 5.0, ws_before=1)
        assert not dispatches, f"short micro-swipe must not override Hyprland cancel: {dispatches}"
        # Swiping left on Desktop 1 must never dispatch r-1
        g.trigger_swipe(3, -240.0, 10.0, ws_before=1)
        assert not dispatches, f"3F left on WS 1 must be a clean noop: {dispatches}"


def test_gestures_3f_up_fullscreen_isolate_and_overview_scrub_controls():
    g = _load("awnix_gestures_overview_mod", "awnix-gestures")
    ipc_calls: list[dict] = []
    dispatches: list[tuple[str, str]] = []

    def fake_hypr_json(args):
        if args == ["monitors"]:
            return [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]
        if args == ["activeworkspace"]:
            return {"id": 2, "name": "2"}
        if args == ["activewindow"]:
            return {"address": "0x1", "class": "antigravity", "workspace": {"id": 2, "name": "2"}, "fullscreen": 0}
        if args == ["clients"]:
            return [{"address": "0x1", "class": "antigravity", "workspace": {"id": 2, "name": "2"}}]
        return []

    # 1. Default 3F Up (when Overview is NOT visible) -> fullscreens app under cursor;
    #    explicit opt-ins -> overview / fullscreen-isolate!
    batches: list[list[str]] = []
    with (
        mock.patch.object(g, "_is_super_held", return_value=False),
        mock.patch.object(g, "_cursor_pos", return_value=(600, 500)),
        mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(g, "_scrubber_is_visible", return_value=False),
        mock.patch.object(g, "load_config", return_value=dict(g.DEFAULT_CONFIG)),
        mock.patch.object(g, "_hypr_batch", side_effect=lambda cmds: batches.append(list(cmds))),
        mock.patch.object(g, "_osd", return_value=None),
        mock.patch.object(g, "_touch_layout_self", return_value=None),
        mock.patch.object(g, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
    ):
        g._LAST_MIN_TS = 0.0
        g.trigger_swipe(3, 0.0, -180.0)
        assert batches == [
            [
                "dispatch focuswindow address:0x1",
                "dispatch alterzorder top,address:0x1",
                "dispatch fullscreenstate 1 0",
            ]
        ], batches

    dispatches.clear()
    with (
        mock.patch.object(g, "_is_super_held", return_value=False),
        mock.patch.object(g, "_cursor_pos", return_value=(600, 500)),
        mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(g, "_scrubber_is_visible", return_value=False),
        mock.patch.object(g, "load_config", return_value={**g.DEFAULT_CONFIG, "swipe_3f_up": "overview"}),
        mock.patch.object(g, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
    ):
        g._LAST_MIN_TS = 0.0
        g.trigger_swipe(3, 0.0, -180.0)
        assert any("awnix-desktop-scrubber toggle" in arg for cmd, arg in dispatches if cmd == "exec"), dispatches

    dispatches.clear()
    with (
        mock.patch.object(g, "_is_super_held", return_value=False),
        mock.patch.object(g, "_cursor_pos", return_value=(600, 500)),
        mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(g, "_scrubber_is_visible", return_value=False),
        mock.patch.object(g, "load_config", return_value={**g.DEFAULT_CONFIG, "swipe_3f_up": "fullscreen-isolate"}),
        mock.patch.object(g, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
    ):
        g._LAST_MIN_TS = 0.0
        g.trigger_swipe(3, 0.0, -180.0)
        assert any("fullscreen-isolate" in arg for cmd, arg in dispatches if cmd == "exec"), dispatches

    # 2. When Overview IS visible: 3F Left/Right scrub, 3F Up commits, 3F Down cancels!
    with (
        mock.patch.object(g, "_is_super_held", return_value=False),
        mock.patch.object(g, "_cursor_pos", return_value=(600, 500)),
        mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(g, "_scrubber_ipc", side_effect=lambda p, **_k: (ipc_calls.append(p), {"ok": True})[1]),
        mock.patch.object(g, "_scrubber_is_visible", return_value=True),
    ):
        g._LAST_MIN_TS = 0.0
        g.trigger_swipe(3, 180.0, 0.0)
        assert {"cmd": "scrub", "delta": 1} in ipc_calls
        ipc_calls.clear()
        g.trigger_swipe(3, -180.0, 0.0)
        assert {"cmd": "scrub", "delta": -1} in ipc_calls
        ipc_calls.clear()
        g.trigger_swipe(3, 0.0, -180.0)
        assert {"cmd": "commit"} in ipc_calls
        ipc_calls.clear()
        g.trigger_swipe(3, 0.0, 180.0)
        assert {"cmd": "cancel"} in ipc_calls


def test_scrubber_folds_per_workspace_staged_windows_into_home_desktop():
    sc = _load("awnix_scrubber_stage_mod", "awnix-desktop-scrubber")
    wss = [{"id": 1, "windows": 1}, {"id": 2, "windows": 1}]
    clients = [
        {"address": "0x1", "class": "antigravity", "title": "Main IDE", "mapped": True, "workspace": {"id": 2, "name": "2"}},
        {"address": "0x2", "class": "chromium-browser", "title": "Staged Web", "mapped": True, "workspace": {"id": -97, "name": "special:stage-2"}},
        {"address": "0x3", "class": "foot", "title": "Shelved Term", "mapped": True, "workspace": {"id": -98, "name": "special:hotbar"}},
    ]
    cards = sc.build_desktop_cards(wss, clients, active_ws_id=2)
    ws2 = next(c for c in cards if c["kind"] == "workspace" and c["id"] == 2)
    assert ws2["count"] == 2
    assert ws2["staged_count"] == 1
    assert any(w["address"] == "0x2" and w["staged"] is True for w in ws2["windows"])
    shelved = next(c for c in cards if c["kind"] == "stage")
    assert shelved["count"] == 1 and shelved["windows"][0]["address"] == "0x3"


def test_mt_3f_pinch_handles_thumb_anchored_pinch_and_suppresses_swipe(monkeypatch):
    g = _load("awnix_gestures_mt_pinch_mod", "awnix-gestures")
    batches: list[list[str]] = []

    def fake_hypr_json(cmd):
        if cmd == ["activewindow"]:
            return {
                "address": "0xapp",
                "class": "chromium-browser",
                "mapped": True,
                "floating": False,
                "fullscreen": 0,
                "pinned": False,
                "at": [19, 43],
                "size": [1890, 1090],
                "workspace": {"id": 1, "name": "1"},
            }
        if cmd == ["monitors"]:
            return [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]
        return []

    monkeypatch.setattr(g, "_hypr_json", fake_hypr_json)
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_osd", lambda *_a: None)
    monkeypatch.setattr(g, "_stage_ipc", lambda *_a, **_k: {"ok": True})

    tracker = g.MultiTouchPinchTracker()
    # 1. Thumb-anchored 3F pinch IN (thumb fixed at bottom, index+middle pull DOWN toward thumb):
    #    libinput misclassifies this as 3F Swipe Down, but raw MT spread radius shrinks cleanly!
    p0 = [(1400.0, 1450.0), (1050.0, 520.0), (1750.0, 520.0)]
    p1 = [(1400.0, 1450.0), (1220.0, 920.0), (1580.0, 920.0)]
    p2 = [(1400.0, 1450.0), (1300.0, 1140.0), (1500.0, 1140.0)]
    tracker.feed(p0, now=10.00)
    tracker.feed(p0, now=10.04)  # settled
    ev = tracker.feed(p1, now=10.08)
    assert ev == "3f_update"
    assert tracker.latched is True
    assert g._is_mt_pinch_suppressed() is True
    ev2 = tracker.feed(p2, now=10.12)
    assert ev2 == "3f_update"
    end_ev = tracker.feed([], now=10.16)
    assert end_ev == "3f_end"
    flat = [c for b in batches for c in b]
    assert "dispatch setfloating address:0xapp" in flat
    # Final resized width MUST be noticeably smaller than original 1890
    resizes = [c for c in flat if c.startswith("dispatch resizewindowpixel exact ")]
    assert resizes
    final_w = int(resizes[-1].split()[3])
    assert final_w < 1350, f"expected window shrunk cleanly, got final_w={final_w}"

    # 2. True parallel 3F swipe DOWN (fingers move together, spread unchanged) MUST NOT latch pinch!
    batches.clear()
    g._MT_PINCH_SUPPRESS_UNTIL = 0.0
    s0 = [(1200.0, 400.0), (1400.0, 380.0), (1600.0, 400.0)]
    s1 = [(1205.0, 820.0), (1402.0, 800.0), (1598.0, 822.0)]
    tracker.feed(s0, now=20.00)
    tracker.feed(s0, now=20.04)
    assert tracker.feed(s1, now=20.08) is None
    assert tracker.latched is False
    assert not batches

    # 3. 2F pinch MUST NEVER trigger window resize
    tracker.feed([(1000.0, 800.0), (1800.0, 800.0)], now=30.00)
    assert tracker.feed([(1300.0, 800.0), (1500.0, 800.0)], now=30.06) is None
    assert not batches

    # 4. 4F pinch IN triggers Overview toggle; 4F pinch OUT triggers Clean Desktop toggle
    scrubber_calls: list[dict] = []
    dispatches: list[tuple[str, str]] = []
    monkeypatch.setattr(g, "_scrubber_ipc", lambda p, **_k: (scrubber_calls.append(p), {"ok": True})[1])
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    f0 = [(900.0, 400.0), (1300.0, 350.0), (1700.0, 400.0), (1350.0, 1400.0)]
    f1 = [(1180.0, 750.0), (1300.0, 720.0), (1420.0, 750.0), (1330.0, 1080.0)]
    tracker.feed(f0, now=40.00)
    tracker.feed(f0, now=40.04)
    tracker.feed(f1, now=40.08)
    assert tracker.latched is True
    assert tracker.feed([], now=40.12) == "4f_in"
    assert {"cmd": "toggle"} in scrubber_calls


def test_overhaul_hygiene_lf_portable_and_vulkan_guards():
    files = [
        LINUX_DIR / "awnix-stage",
        LINUX_DIR / "awnix-stage.service",
        LINUX_DIR / "awnix-layout-mode",
        LINUX_DIR / "awnix-desktop-scrubber",
        LINUX_DIR / "awnix-gestures",
        LINUX_DIR / "awnix-gestures.service",
        LINUX_DIR / "awnix-user.conf",
    ]
    for p in files:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {p}"
        txt = raw.decode("utf-8")
        assert "/home/wzns" not in txt, f"Hardcoded /home/wzns in {p}"
        assert "Aether" not in txt, f"Misspelled Aether in {p}"

    assert "KillMode=control-group" in (LINUX_DIR / "awnix-gestures.service").read_text(encoding="utf-8")
    assert "KillMode=process" in (LINUX_DIR / "awnix-stage.service").read_text(encoding="utf-8")
    stage_src = (LINUX_DIR / "awnix-stage").read_text(encoding="utf-8")
    assert 'setdefault("GDK_DISABLE", "vulkan")' in stage_src
    assert 'setdefault("GSK_RENDERER", "cairo")' in stage_src
    gest_src = (LINUX_DIR / "awnix-gestures").read_text(encoding="utf-8")
    assert "_resize_cascade_watcher" not in gest_src, "CPU-burning resize polling watcher must stay retired"
    assert "_click_raise_watcher" not in gest_src, "Duplicate socket2 watcher must stay retired"
    user_conf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "disabled useless stage manager" not in user_conf
    assert "awnix-stage toggle" in user_conf
    assert "awnix-stage" in user_conf and "layerrule = blur" in user_conf
    assert "Restart=always" in (LINUX_DIR / "awnix-stage.service").read_text(encoding="utf-8")
    assert 'os.environ.get("INVOCATION_ID")' in stage_src


def test_swipe_down_minimizer_force_directed_rubber_band_and_spring_back():
    g = _load("awnix_gestures_drag_test", "awnix-gestures")

    # 1. Accidental short 3F brush (dy=30, below 38px commit threshold) NEVER commits; mid-drag pull-back NEVER commits
    assert g.should_commit_swipe_down(30.0, 5.0, 2.0) is False
    assert g.should_commit_swipe_down(135.0, 12.0, -3.0) is False
    assert g.should_commit_swipe_down(140.0, 12.0, 4.0, cancelled=True) is False
    # Deliberate downward pull (>=38) OR crisp flick (>=28 with strong downward velocity) commits
    assert g.should_commit_swipe_down(132.0, 10.0, 4.0) is True
    assert g.should_commit_swipe_down(88.0, 22.0, 9.0) is True

    # 2. Live rubber-band frame planner monotonically drags downward, scales down, and dims opacity
    orig = (20, 42, 1880, 1080)
    wa = (8, 40, 1904, 1092)
    f1 = g.plan_swipe_down_frame(orig, wa, 30.0)
    f2 = g.plan_swipe_down_frame(orig, wa, 130.0)
    assert f1[1] > orig[1] and f2[1] > f1[1], "window must visually drag downward"
    assert f1[2] < orig[2] and f2[2] < f1[2], "window must scale down as pulled toward dock"
    assert f1[4] < 1.0 and f2[4] < f1[4], "opacity cue must dim smoothly past threshold"

    # 3. End-to-end SwipeDownMinimizer: short accidental swipe springs back and retiles tiled window
    batches = []
    dispatches = []
    with mock.patch.object(g, "_scrubber_is_visible", return_value=False), \
         mock.patch.object(g, "_has_workspace_fullscreen", return_value=False), \
         mock.patch.object(g, "_resolve_active_user_window", return_value={
             "address": "0xabc", "class": "chromium-browser", "floating": False,
             "fullscreen": 0, "fullscreenClient": 0, "at": [20, 42], "size": [1880, 1080],
             "workspace": {"id": 4, "name": "4"},
         }), \
         mock.patch.object(g, "_work_area", return_value=wa), \
         mock.patch.object(g, "_hypr_batch", side_effect=lambda cmds: batches.append(list(cmds))), \
         mock.patch.object(g, "hypr_dispatch", side_effect=lambda *a: dispatches.append(a)), \
         mock.patch.object(g.time, "sleep", lambda _s: None):
        sm = g.SwipeDownMinimizer()
        sm.begin()
        assert sm.update(2.0, 30.0, 4.0) is True
        assert sm.engaged is True
        assert sm.end(cancelled=False) is True
        # Must NOT have sent to hotbar; must have retiled back cleanly!
        assert not any("send-active" in " ".join(d) for d in dispatches)
        assert any("dispatch settiled address:0xabc" in c for b in batches for c in b)


def test_stage_manager_two_phase_batching_and_restore_retile():
    st = _load("awnix_stage_twophase_test", "awnix-stage")
    batches = []
    fake_clients = [
        {"address": "0x1", "class": "chromium-browser", "title": "Browser", "workspace": {"id": 4, "name": "4"}, "floating": False, "fullscreen": 0, "fullscreenClient": 0, "mapped": True, "at": [10, 40], "size": [940, 1080]},
        {"address": "0x2", "class": "foot", "title": "Term", "workspace": {"id": 4, "name": "4"}, "floating": False, "fullscreen": 0, "fullscreenClient": 0, "mapped": True, "at": [960, 40], "size": [940, 1080]},
    ]
    with mock.patch.object(st, "hypr_json", side_effect=lambda cmd: {"id": 4} if cmd == ["activeworkspace"] else ({"address": "0x1"} if cmd == ["activewindow"] else fake_clients)), \
         mock.patch.object(st, "work_area", return_value=(240, 40, 1660, 1090)), \
         mock.patch.object(st, "hypr_batch", side_effect=lambda cmds: batches.append(list(cmds))), \
         mock.patch.object(st, "_save_manifest", lambda _c: None), \
         mock.patch.object(st, "capture_window_thumbnail", lambda _c: None), \
         mock.patch.object(st.time, "sleep", lambda _s: None):
        res = st.stage_workspace(4, focus_addr="0x1", capture_thumbs=False)
        assert res["ok"] is True
        assert len(batches) == 2, f"expected 2-phase batch (float then resize/move), got {len(batches)}"
        assert any("setfloating address:0x1" in c for c in batches[0])
        assert any("resizewindowpixel exact" in c and "address:0x1" in c for c in batches[1])
        assert any("movewindowpixel exact" in c and "address:0x1" in c for c in batches[1])


def test_gentle_3f_drag_minimize_auto_stage_activation_and_grouped_tabs(tmp_path, monkeypatch):
    import json

    # 1. Gentle 3F downward drag (dy=54, slight early diagonal drift dx=16) commits to Stage Manager without hijack
    g = _load("awnix_gestures_gentle_min_test", "awnix-gestures")
    batches = []
    parked_ipc = []
    with mock.patch.object(g, "_scrubber_is_visible", return_value=False), \
         mock.patch.object(g, "_has_workspace_fullscreen", return_value=False), \
         mock.patch.object(g, "_load_layout_mode", return_value="cascade"), \
         mock.patch.object(g, "_stage_ipc", side_effect=lambda p: parked_ipc.append(p) or {"ok": True}), \
         mock.patch.object(g, "_resolve_active_user_window", return_value={
             "address": "0xagy", "class": "antigravity", "floating": True,
             "fullscreen": 0, "fullscreenClient": 0, "at": [240, 42], "size": [1485, 917],
             "workspace": {"id": 1, "name": "1"},
         }), \
         mock.patch.object(g, "_work_area", return_value=(8, 40, 1904, 1092)), \
         mock.patch.object(g, "_hypr_batch", side_effect=lambda cmds: batches.append(list(cmds))), \
         mock.patch.object(g.time, "sleep", lambda _s: None):
        sm = g.SwipeDownMinimizer()
        sm.begin()
        assert sm.update(16.0, 18.0, 3.0) is True, "gentle drag with slight early dx must engage"
        assert sm.update(18.0, 54.0, 3.0) is True
        # Minor finger-lift jitter at bottom (no >=10px rebound) must NOT abort commit
        assert sm.update(18.0, 52.0, -2.0) is True
        assert sm.end(cancelled=False) is True
        assert {"cmd": "park", "addr": "0xagy"} in parked_ipc

    # 2. Vertical 3F drag with slight trailing finger is NOT hijacked by MultiTouchPinchTracker
    mt = g.MultiTouchPinchTracker(g.PinchResizer())
    assert mt.feed([(500, 300), (900, 300), (1300, 300)], now=1.0) is None
    assert mt.feed([(500, 520), (900, 530), (1300, 460)], now=1.05) is None
    assert mt.latched is False

    # 3. Auto-activation of Stage Manager (unless user manually chose tile or shell is hearth)
    st = _load("awnix_stage_auto_act_test", "awnix-stage")
    state_file = tmp_path / "layout-mode.json"
    cfg_file = tmp_path / "stage-manager.json"
    staged_calls = []
    monkeypatch.setattr(st, "STATE_FILE", state_file)
    monkeypatch.setattr(st, "STAGE_CFG_FILE", cfg_file)
    monkeypatch.setattr(st, "_active_ui_shell", lambda: "aitheros")
    monkeypatch.setattr(st, "stage_workspace", lambda *a, **k: staged_calls.append(True) or {"ok": True})

    # Missing layout-mode.json defaults to cascade & auto-activates
    assert st.load_layout_mode() == "cascade"
    assert st.maybe_auto_activate_stage() is True
    assert len(staged_calls) == 1

    # Stale non-manual tile (e.g. old `awnix-stage off`) auto-activates back to cascade
    state_file.write_text(json.dumps({"mode": "tile"}), encoding="utf-8")
    assert st.maybe_auto_activate_stage() is True
    assert st.load_layout_mode() == "cascade"

    # Explicit manual tile (4F Down / Tile button) is strictly respected
    st.save_layout_mode("tile", manual=True)
    assert st.maybe_auto_activate_stage() is False
    assert st.load_layout_mode() == "tile"

    # 4. Tabbed foot terminal (`grouped`) is deduplicated to 1 logical window so Stage Manager never rips tabs apart
    grouped_clients = [
        {"address": "0xtab1", "class": "foot", "title": "tab1", "mapped": True, "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 0, "grouped": ["0xtab1", "0xtab2"]},
        {"address": "0xtab2", "class": "foot", "title": "tab2", "mapped": True, "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 1, "grouped": ["0xtab1", "0xtab2"]},
    ]
    act, stg = st.collect_workspace_stage_state(1, grouped_clients)
    assert [c["address"] for c in act] == ["0xtab1"] and stg == []

    # 5. minimized-homes race guard: fresh record-home (<3.5s) is never wiped by RTMIN+15 docked-pill,
    #    and orphaned minimized windows (home_ws=0) stay visible across desktops
    ws = _load("awnix_ws_race_test", "awnix-window-strip")
    homes_p = tmp_path / "minimized-homes.json"
    conf_p = tmp_path / "persistent-ws.conf"
    ws.record_minimized_home("0xagy", 3, "antigravity", "Aitherium", homes_path=homes_p, conf_path=conf_p, apply_hypr=False)
    live_before_move = [{"address": "0xagy", "workspace": {"id": 3, "name": "3"}, "class": "antigravity", "title": "Aitherium"}]
    after_prune = ws.release_minimized_homes(live_clients=live_before_move, homes_path=homes_p, conf_path=conf_p, apply_hypr=False)
    assert "0xagy" in after_prune, "freshly recorded home_ws must survive in-flight RTMIN+15 prune"

    orphan_clients = [{"address": "0xorphan", "class": "antigravity", "title": "Aitherium", "mapped": True, "pinned": False, "floating": True, "workspace": {"id": -97, "name": "special:hotbar"}, "at": [0, 0], "size": [1400, 900]}]
    vis = ws._sorted_windows(active_ws=1, scope_active_ws=True, clients=orphan_clients, homes={})
    assert [w["address"] for w in vis] == ["0xorphan"], "orphaned minimized window must stay visible in top strip"
