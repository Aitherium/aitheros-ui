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
                f"so Waybar reloads never SIGHUP active terminals; got {cmd!r}"
            )
        assert "awdesk terminal" in term["on-click"]
        assert "awdesk terminal --awsh" in term["on-click-middle"]
        assert "awdesk terminal --new-tab" in term["on-click-right"]
        assert "foot" not in term["on-click-right"]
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


def test_4f_horizontal_swipe_with_slight_finger_drift_never_latches_as_4f_pinch():
    """Exact field repro (2026-12-18 13:28:48): 4F horizontal swipe with drx~93, dry~2, dc~186 must NOT latch."""
    g = _load("awnix_gestures_4f_swipe_repro_test", "awnix-gestures")
    tr = g.MultiTouchPinchTracker()
    base = [(300.0, 400.0), (450.0, 402.0), (600.0, 400.0), (750.0, 402.0)]
    tr.feed(base, now=1.00)
    tr.feed(base, now=1.04)  # settle baseline
    # 4 fingers swipe right by ~186px with fingers spreading slightly horizontally (dry ~ 2px)
    swiped = [(395.0, 400.0), (610.0, 404.0), (805.0, 400.0), (1034.0, 404.0)]
    assert tr.feed(swiped, now=1.10) is None
    assert tr.latched is False

    # Genuine radial 4F outward pinch (centroid stationary, both X and Y spread > 60px) DOES latch
    tr2 = g.MultiTouchPinchTracker()
    base2 = [(420.0, 420.0), (580.0, 420.0), (420.0, 580.0), (580.0, 580.0)]
    tr2.feed(base2, now=2.00)
    tr2.feed(base2, now=2.04)
    pinched_out = [(320.0, 320.0), (680.0, 320.0), (320.0, 680.0), (680.0, 680.0)]
    tr2.feed(pinched_out, now=2.10)
    assert tr2.latched is True

