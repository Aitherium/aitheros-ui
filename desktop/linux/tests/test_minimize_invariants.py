"""Permanent regression guards for universal window minimize & special-workspace invariants.

Protects EVERY app (existing or newly created, tiled or floating, native or Chromium --app)
against Hyprland 0.45+ minimize bounce bugs:
  1. Never dispatch `settiled` on a window parked in `special:hotbar` / `special:minimized`
     (Hyprland 0.45+ immediately ejects the window back onto the active workspace).
  2. Fail-safe minimize fallback when `awnix-mmo-hotbar send-active` fails or leaves a window
     on a numbered workspace.
  3. Zero hardcoded allowlists required for brand-new/unknown window classes in gestures,
     hotbar dock, or Stage Manager.
  4. Capture Studio Chromium --app window uses dedicated `/capture-studio` route so its Wayland
     app_id (`chrome-127.0.0.1__capture-studio-Default`) never collides with Command Center.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent
GESTURES_BIN = LINUX_DIR / "awnix-gestures"
HOTBAR_BIN = LINUX_DIR / "awnix-mmo-hotbar"
STAGE_BIN = LINUX_DIR / "awnix-stage"
MEDIA_VIEWER_BIN = LINUX_DIR / "awnix-media-viewer"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_swipe_down_minimize_never_dispatches_settiled_into_special_workspace(monkeypatch):
    """Hyprland 0.45+ ejects special:hotbar windows back onto active WS if `settiled` is sent after park."""
    gest = _load("awnix_gestures_min_inv_test", GESTURES_BIN)
    batches: list[list[str]] = []
    send_calls: list[list[str]] = []

    monkeypatch.setattr(gest, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(gest, "_is_mmo_hotbar_enabled", lambda: True)
    monkeypatch.setattr(gest, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(gest, "_hypr_batch", lambda cmds: batches.append(list(cmds)) or True)
    monkeypatch.setattr(gest.time, "sleep", lambda _s: None)

    def fake_run(cmd, **_kw):
        send_calls.append(list(cmd))
        return mock.Mock(returncode=0)

    monkeypatch.setattr(gest.subprocess, "run", fake_run)
    # Simulate window successfully landed in special:hotbar
    monkeypatch.setattr(
        gest,
        "_hypr_json",
        lambda _args: [{"address": "0xdeadbeef", "workspace": {"id": -66, "name": "special:hotbar"}, "floating": True}],
    )

    ctrl = gest.SwipeDownMinimizer()
    # Test BOTH tiled (was_floating=False) AND floating (was_floating=True) windows!
    for was_floating in (False, True):
        batches.clear()
        send_calls.clear()
        ctrl._animate_glide_minimize(
            "0xdeadbeef",
            (200, 500, 600, 400),
            (19, 43, 1890, 1090),
            (8, 40, 1904, 1092),
            0.65,
            was_floating=was_floating,
        )
        assert send_calls and "send-active" in send_calls[0] and "0xdeadbeef" in send_calls[0]
        final_cmds = batches[-1]
        assert not any("settiled" in c for c in final_cmds), (
            f"settiled must NEVER be dispatched after minimizing to special:hotbar (was_floating={was_floating}): {final_cmds}"
        )
        assert any("alpha 1.00 lock" in c for c in final_cmds)
        assert any("resizewindowpixel exact 1890 1090" in c for c in final_cmds)
        assert any("movewindowpixel exact 19 43" in c for c in final_cmds)


def test_swipe_down_minimize_failsafe_forces_special_hotbar_for_unknown_new_app(monkeypatch):
    """If hotbar daemon misses a brand-new window, SwipeDownMinimizer directly moves it into special:hotbar."""
    gest = _load("awnix_gestures_failsafe_test", GESTURES_BIN)
    batches: list[list[str]] = []

    monkeypatch.setattr(gest, "_load_layout_mode", lambda: "tile")
    monkeypatch.setattr(gest, "_is_mmo_hotbar_enabled", lambda: True)
    monkeypatch.setattr(gest, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(gest, "_hypr_batch", lambda cmds: batches.append(list(cmds)) or True)
    monkeypatch.setattr(gest.time, "sleep", lambda _s: None)
    monkeypatch.setattr(gest.subprocess, "run", lambda *_a, **_kw: mock.Mock(returncode=1))
    # Simulate window still stuck on regular workspace 4 after hotbar failed
    monkeypatch.setattr(
        gest,
        "_hypr_json",
        lambda _args: [{
            "address": "0xnewapp01",
            "class": "brand-new-unknown-app",
            "title": "Brand New App",
            "workspace": {"id": 4, "name": "4"},
            "floating": False,
        }],
    )

    ctrl = gest.SwipeDownMinimizer()
    ctrl._animate_glide_minimize(
        "0xnewapp01",
        (100, 400, 640, 420),
        (19, 43, 1890, 1090),
        (8, 40, 1904, 1092),
        0.5,
        was_floating=False,
    )
    all_cmds = [cmd for batch in batches for cmd in batch]
    assert any("movetoworkspacesilent special:hotbar,address:0xnewapp01" in c for c in all_cmds)
    assert not any("settiled" in c for c in all_cmds)


def test_direct_dock_action_handles_arbitrary_new_app_without_nameerror(monkeypatch):
    """_direct_dock_action must never hit NameError (`ignored`) and must dock any new/unknown app cleanly."""
    hb = _load("awnix_hotbar_min_inv_test", HOTBAR_BIN)
    dispatched: list[tuple[str, ...]] = []

    fake_client = {
        "address": "0xnewapp99",
        "class": "totally-new-app-class",
        "title": "Totally New Window",
        "workspace": {"id": 3, "name": "3"},
        "floating": False,
        "pinned": False,
        "at": [19, 43],
        "size": [1890, 1090],
    }

    def fake_hyprctl(*args):
        dispatched.append(tuple(args))
        if args[:2] == ("activewindow", "-j"):
            return json.dumps({})
        if args[:2] == ("activeworkspace", "-j"):
            return json.dumps({"id": 3, "name": "3"})
        if args[:2] == ("clients", "-j"):
            return json.dumps([fake_client])
        if args[:2] == ("monitors", "-j"):
            return json.dumps([])
        return ""

    monkeypatch.setattr(hb, "_hyprctl", fake_hyprctl)
    monkeypatch.setattr(hb, "_record_minimized_home", lambda *_a, **_kw: None)
    monkeypatch.setattr(hb, "_fire_window_fx_direct", lambda *_a, **_kw: None)
    monkeypatch.setattr(hb, "_osd", lambda *_a, **_kw: None)

    res = hb._direct_dock_action("send-active", target_addr="")
    assert res["ok"] is True
    assert res["address"] == "0xnewapp99"
    assert ("dispatch", "movetoworkspacesilent", "special:hotbar,address:0xnewapp99") in dispatched


def test_capture_studio_app_id_does_not_collide_with_command_center():
    """Capture Studio Chromium --app URL uses /capture-studio and never matches hotbar's Command Center needle."""
    hb = _load("awnix_hotbar_cc_inv_test", HOTBAR_BIN)
    studio_client = {
        "class": "chrome-127.0.0.1__capture-studio-Default",
        "title": "awnix-20261222.png — Aither Capture Studio",
    }
    legacy_studio_client = {
        "class": "chrome-127.0.0.1__-Default",
        "title": "Aither Capture Studio",
    }
    cmd_ctr_client = {
        "class": "chrome-127.0.0.1__-Default",
        "title": "AitherOS Command Center",
    }
    assert hb._matches_window_needle(studio_client, "command center") is False
    assert hb._matches_window_needle(legacy_studio_client, "command center") is False
    assert hb._matches_window_needle(cmd_ctr_client, "command center") is True

    mv_src = MEDIA_VIEWER_BIN.read_text(encoding="utf-8")
    assert "/capture-studio" in mv_src

    gest_src = GESTURES_BIN.read_text(encoding="utf-8")
    glide_fn = gest_src.split("def _animate_glide_minimize(", 1)[1].split("def steal_engaged_state(", 1)[0]
    assert "dispatch settiled" not in glide_fn, "settiled must never reappear in _animate_glide_minimize"


def test_live_aithershell_terminal_obeys_3f_up_3f_down_minimize_and_restore(monkeypatch, tmp_path: Path):
    """Exact live AitherShell Terminal payload obeys 3F Up (fullscreen-isolate), 3F Down (minimize_window), and restore."""
    gest = _load("awnix_gestures_live_term_test", GESTURES_BIN)
    lm = _load("awnix_layout_live_term_test", LINUX_DIR / "awnix-layout-mode")

    live_term_floating = {
        "address": "0x5572dc283ea0",
        "mapped": True,
        "hidden": False,
        "at": [8, 209],
        "size": [1904, 754],
        "workspace": {"id": 3, "name": "3"},
        "floating": True,
        "pseudo": False,
        "monitor": 0,
        "class": "Desk",
        "title": "AitherShell — Terminal",
        "initialClass": "Desk",
        "initialTitle": "AitherShell",
        "pid": 5097,
        "xwayland": True,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
        "grouped": [],
        "tags": [],
        "swallowing": "0x0",
        "focusHistoryID": 1,
    }
    live_term_tiled = {**live_term_floating, "floating": False}

    assert gest._awnix_wm is not None
    orig_min = gest._awnix_wm.minimize_window
    for term_variant in (live_term_floating, live_term_tiled):
        # 1. Classification: first-class manageable app
        info = gest._awnix_wm.classify_window(term_variant)
        assert info["role"] == "app" and info["manageable"] is True and info["minimizable"] is True
        assert gest._is_pinch_ignored_client(term_variant) is False
        assert gest._is_minimizable_client(term_variant) is True

        # 2. Explicit opt-in 3F Swipe UP dispatches fullscreen-isolate with exact Terminal address (both floating & tiled!)
        dispatches: list[tuple[str, str]] = []
        monkeypatch.setattr(gest, "_is_super_held", lambda: False)
        monkeypatch.setattr(gest, "_scrubber_is_visible", lambda: False)
        monkeypatch.setattr(gest, "_cursor_pos", lambda: (500, 400))
        monkeypatch.setattr(gest, "load_config", lambda: {**gest.DEFAULT_CONFIG, "swipe_3f_up": "fullscreen-isolate"})
        monkeypatch.setattr(
            gest,
            "_hypr_json",
            lambda args, tv=term_variant: (
                [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [0, 32, 0, 0]}]
                if args == ["monitors"]
                else {"id": 3, "name": "3"}
                if args == ["activeworkspace"]
                else dict(tv)
                if args == ["activewindow"]
                else [dict(tv)]
                if args == ["clients"]
                else []
            ),
        )
        monkeypatch.setattr(gest, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
        gest._LAST_MIN_TS = 0.0
        gest.trigger_swipe(3, 6.9, -110.4)
        assert any(
            cmd == "exec" and "awnix-layout-mode" in arg and "fullscreen-isolate" in arg and "0x5572dc283ea0" in arg
            for cmd, arg in dispatches
        ), f"3F swipe up ignored Terminal (floating={term_variant['floating']}): {dispatches}"

        # And awnix-layout-mode plans real fullscreen_isolate (never noop!) on that exact client
        plan = lm.plan_fullscreen_isolate(term_variant, [term_variant], [{"id": 3, "windows": 1}])
        assert plan["action"] == "fullscreen_isolate"
        assert "dispatch fullscreen 1" in plan["cmds"]

        # 3. 3F Swipe DOWN engages SwipeDownMinimizer & dispatches awnix_wm.minimize_window without settiled
        batches: list[list[str]] = []
        min_calls: list[dict] = []
        monkeypatch.setattr(gest, "_load_layout_mode", lambda: "tile")
        monkeypatch.setattr(gest, "_has_workspace_fullscreen", lambda: False)
        monkeypatch.setattr(gest, "_touch_layout_self", lambda: None)
        monkeypatch.setattr(gest, "_hypr_batch", lambda cmds: batches.append(list(cmds)) or True)
        monkeypatch.setattr(gest.time, "sleep", lambda _s: None)

        def _spy_min(addr, **kw):
            min_calls.append({"addr": addr, **kw})
            kw["_run_fn"] = lambda *_a, **_k: mock.Mock(returncode=1)
            kw["_hypr_json_fn"] = lambda _a: [dict(term_variant)]
            kw["home"] = tmp_path
            return orig_min(addr, **kw)

        monkeypatch.setattr(gest._awnix_wm, "minimize_window", _spy_min)
        ctrl = gest.SwipeDownMinimizer()
        ctrl.begin()
        assert ctrl.update(4.0, 28.0, 14.0) is True
        assert ctrl.engaged is True and ctrl.addr == "0x5572dc283ea0"
        ctrl.update(4.0, 90.0, 18.0)
        assert ctrl.end(cancelled=False) is True
        assert len(min_calls) == 1 and min_calls[0]["addr"] == "0x5572dc283ea0"
        flat = [c for b in batches for c in b]
        assert "dispatch movetoworkspacesilent special:minimized,address:0x5572dc283ea0" in flat
        # Ensure settiled never appears after movetoworkspacesilent special:minimized
        park_idx = flat.index("dispatch movetoworkspacesilent special:minimized,address:0x5572dc283ea0")
        assert not any("settiled" in c for c in flat[park_idx:])

        # 4. Two-phase restore returns Terminal cleanly to workspace 3
        restore_batches: list[list[str]] = []
        parked_term = {**term_variant, "floating": True, "workspace": {"id": -97, "name": "special:hotbar"}}
        res_restore = gest._awnix_wm.restore_window(
            "0x5572dc283ea0",
            home=tmp_path,
            clients=[parked_term],
            active_ws=3,
            _hypr_batch_fn=lambda cmds: restore_batches.append(list(cmds)) or True,
            _sleep_fn=lambda _s: None,
            _layout_mode_fn=lambda: "tile",
        )
        assert res_restore["ok"] is True and res_restore["target_ws"] == 3
        assert restore_batches[0] == ["dispatch movetoworkspacesilent 3,address:0x5572dc283ea0"]
        assert "dispatch focuswindow address:0x5572dc283ea0" in restore_batches[1]


def test_aithershell_minimize_match_and_restore_match_stay_visible_on_home_desktop(tmp_path, monkeypatch):
    """Minimizing AitherShell (class='Desk') via minimize-match pins its home desktop,
    shows it on that desktop's Waybar slot & docked-pill, and restore-match brings it back."""
    import importlib.machinery
    import importlib.util

    strip_path = Path(__file__).resolve().parent.parent / "awnix-window-strip"
    loader = importlib.machinery.SourceFileLoader("awnix_window_strip_match_test", str(strip_path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    ws = importlib.util.module_from_spec(spec)
    loader.exec_module(ws)

    homes_file = tmp_path / "minimized-homes.json"
    conf_file = tmp_path / "79-awnix-minimized-workspaces.conf"
    term_win = {
        "address": "0x55e6d7bd93e0",
        "class": "Desk",
        "initialTitle": "AitherShell",
        "title": "AitherShell — awsh (Aither TUI v4)",
        "workspace": {"id": 1, "name": "1"},
        "at": [18, 42],
        "size": [1884, 1146],
        "floating": True,
        "mapped": True,
        "hidden": False,
        "pinned": False,
    }
    calls: list[list[str]] = []
    notified: list[int] = []
    monkeypatch.setattr(ws.subprocess, "run", lambda argv, **_kw: calls.append(list(argv)))
    monkeypatch.setattr(ws, "_notify_waybar_strip", lambda: notified.append(1))
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: False)

    # 1. minimize-match parks AitherShell in special:minimized and records home_ws=1
    ok = ws.minimize_matching_window(
        "AitherShell",
        "Desk",
        clients=[term_win],
        homes_path=homes_file,
        conf_path=conf_file,
    )
    assert ok is True
    homes = ws.load_minimized_homes(homes_file)
    assert homes["0x55e6d7bd93e0"]["home_ws"] == 1
    assert any("special:minimized,address:0x55e6d7bd93e0" in " ".join(c) for c in calls)
    assert notified

    # 2. Minimized AitherShell is immediately visible on WS 1's window strip AND docked-pill
    parked = {**term_win, "workspace": {"id": -99, "name": "special:minimized"}}
    wins_ws1 = ws._sorted_windows(active_ws=1, scope_active_ws=True, clients=[parked], homes=homes)
    assert len(wins_ws1) == 1 and wins_ws1[0]["address"] == "0x55e6d7bd93e0" and wins_ws1[0]["minimized"] is True
    slot0 = ws.format_slot_payload(wins_ws1[0], n_vis=1, compact=False, unified=True, active_addr="", active_ws=1)
    assert "AitherShell" in slot0["text"] and "⬇" in slot0["text"]
    pill = ws.build_docked_pill_payload([parked], [], homes=homes, active_ws=1)
    assert "D1:" in pill["text"] and "AitherShell" in pill["tooltip"]

    # 3. Orphaned special:stage-4 window also appears in docked-pill when Stage Manager is OFF
    staged_orphan = {
        "address": "0x55e6d80d0220",
        "class": "chrome-127.0.0.1__capture-studio-Default",
        "title": "Aither Capture Studio",
        "workspace": {"id": -95, "name": "special:stage-4"},
        "at": [100, 100],
        "size": [1320, 840],
        "floating": True,
        "mapped": True,
        "pinned": False,
    }
    pill_staged = ws.build_docked_pill_payload([staged_orphan], [], homes={}, active_ws=1)
    assert "D4:" in pill_staged["text"]

    # 4. restore-match moves AitherShell out of special:minimized onto active desktop 1 & releases home
    calls.clear()
    restored = ws.restore_matching_window(
        "AitherShell",
        "Desk",
        clients=[parked],
        active_ws=1,
        homes_path=homes_file,
        conf_path=conf_file,
    )
    assert restored is True
    assert any("movetoworkspacesilent 1,address:0x55e6d7bd93e0" in " ".join(c) for c in calls)
    assert "0x55e6d7bd93e0" not in ws.load_minimized_homes(homes_file)
