"""Regression tests for Waybar detached terminal launches, 4F pinch cooldown, and awsh_fast_runner CLI tool hints."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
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


def test_waybar_terminal_and_calendar_launchers_detached_via_hyprctl_exec():
    """Waybar SIGUSR2 reloads SIGHUP direct on-click children; terminals MUST detach via hyprctl dispatch exec."""
    for fname in ("waybar.jsonc", "waybar-unified.jsonc"):
        cfg = json.loads((LINUX_DIR / fname).read_text(encoding="utf-8"))
        term = cfg["custom/terminal"]
        for key in ("on-click", "on-click-right", "on-click-middle"):
            cmd = term[key]
            assert cmd.startswith("hyprctl dispatch exec -- "), (
                f"{fname} custom/terminal.{key} must detach via 'hyprctl dispatch exec -- ' "
                f"so Waybar reloads never SIGHUP active foot/awsh terminals; got {cmd!r}"
            )
            assert "foot" in cmd
        cal_cmd = cfg["clock"]["on-click"]
        assert cal_cmd.startswith("hyprctl dispatch exec -- "), (
            f"{fname} clock.on-click must detach via 'hyprctl dispatch exec -- '; got {cal_cmd!r}"
        )


def test_awsh_fast_runner_unknown_tool_cli_hint_for_awgit():
    fr = _load("awsh_fast_runner_cli_hint_test", "awsh_fast_runner.py")
    assert "awgit" in fr._VOICE_COMPACT_SYSTEM_PROMPT
    assert "shell_exec" in fr._VOICE_COMPACT_SYSTEM_PROMPT

    with mock.patch.object(fr.shutil, "which", side_effect=lambda n: "/usr/local/bin/awgit" if n == "awgit" else None):
        hint = fr._unknown_tool_cli_hint("awgit")
        assert hint is not None
        assert "/usr/local/bin/awgit" in hint
        assert "shell_exec" in hint
        assert fr._unknown_tool_cli_hint("definitely_not_a_real_binary_xyz") is None
        assert fr._unknown_tool_cli_hint("../bad") is None


def test_4f_pinch_cooldown_prevents_rapid_layout_toggle_spam():
    g = _load("awnix_gestures_4f_cooldown_test", "awnix-gestures")
    dispatches: list[tuple[str, str]] = []
    with (
        mock.patch.object(g, "hypr_dispatch", side_effect=lambda d, a="": dispatches.append((d, a))),
        mock.patch.object(g, "_osd"),
    ):
        tr = g.MultiTouchPinchTracker()
        tr.latched = True
        tr.fingers = 4
        tr.last_scale = 1.40
        assert tr.finish(now=100.0) == "4f_out"
        assert len(dispatches) == 1

        # Second 4F brush 0.4s later must be suppressed by the 1.5s cooldown
        tr.latched = True
        tr.fingers = 4
        tr.last_scale = 1.35
        assert tr.finish(now=100.4) is None
        assert len(dispatches) == 1

        # Deliberate 4F pinch 2.0s later still works
        tr.latched = True
        tr.fingers = 4
        tr.last_scale = 1.38
        assert tr.finish(now=102.0) == "4f_out"
        assert len(dispatches) == 2
