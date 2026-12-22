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
