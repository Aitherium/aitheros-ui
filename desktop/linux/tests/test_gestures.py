"""Regression tests for awnix-gestures 3F Down minimize -> 3F Up restore & zero NameError."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from unittest import mock

GESTURES_PATH = Path(__file__).resolve().parent.parent / "awnix-gestures"


def _load_gestures():
    loader = importlib.machinery.SourceFileLoader("awnix_gestures_mod", str(GESTURES_PATH))
    spec = importlib.util.spec_from_loader("awnix_gestures_mod", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_3f_down_minimize_then_3f_up_restores_without_name_error():
    mod = _load_gestures()
    dispatches: list[tuple[str, str]] = []
    mod._LAST_MIN_TS = 0.0

    def fake_hypr_json(args):
        if args == ["activewindow"]:
            return {"address": "0xabc", "class": "firefox", "workspace": {"id": 1, "name": "1"}, "fullscreen": 0}
        if args == ["activeworkspace"]:
            return {"id": 1, "name": "1", "windows": 1}
        if args == ["clients"]:
            return [
                {"address": "0xabc", "class": "firefox", "workspace": {"id": -99, "name": "special:hotbar"}},
                {"address": "0xdef", "class": "kitty", "workspace": {"id": 1, "name": "1"}},
            ]
        return []

    with (
        mock.patch.object(mod, "_is_super_held", return_value=False),
        mock.patch.object(mod, "_cursor_pos", return_value=(800, 500)),
        mock.patch.object(mod, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(mod, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
        mock.patch.object(mod, "STAGE_PID", Path("/nonexistent/stage.pid")),
    ):
        # 1. 3F Swipe Down minimizes active window and records _LAST_MIN_TS (must not NameError!)
        mod.trigger_swipe(3, 0.0, 140.0)
        assert mod._LAST_MIN_TS > 0.0
        assert any("awnix-mmo-hotbar" in arg and "send-active" in arg for _, arg in dispatches)

        # 2. Immediate 3F Swipe Up restores docked window even when another window is on workspace 1!
        dispatches.clear()
        mod.trigger_swipe(3, 0.0, -140.0)
        assert mod._LAST_MIN_TS == 0.0
        assert any("awnix-mmo-hotbar" in arg and "recall" in arg for _, arg in dispatches)


def test_no_hardcoded_wzns_or_on_swipe_complete():
    src = GESTURES_PATH.read_text(encoding="utf-8")
    assert "on_swipe_complete" not in src
    assert "/home/wzns/" not in src
