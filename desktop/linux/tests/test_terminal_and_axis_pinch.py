"""TDD tests for foot terminal readability and horizontal/vertical axis-locked pinch resize gestures."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any, List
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


def test_foot_ini_typography_padding_leading_and_contrast_in_both_renderers():
    ad = _load("aither_desktop_foot_test", "aither-desktop")
    ts = _load("theme_studio_foot_test", "awnix-theme-studio")

    sample_theme = {
        "id": "aitherium-obsidian",
        "preset": "aitherium-obsidian",
        "bg_deep": "#07080b",
        "bg_base": "#090b10",
        "bg_surface": "#0c0e13",
        "bg_elevated": "#141824",
        "fg": "#f1f5f9",
        "fg_dim": "#cbd5e1",
        "muted": "#64748b",
        "accent": "#00e5ff",
        "accent_alt": "#8b5cf6",
        "good": "#34d399",
        "warn": "#f59e0b",
        "urgent": "#f87171",
        "opacity": 0.96,
    }

    for label, rendered in (
        ("aither-desktop", ad.render_foot_ini(sample_theme)),
        ("awnix-theme-studio", ts.render_foot_ini(sample_theme)),
    ):
        assert "font=JetBrains Mono:size=10.5" in rendered, f"{label} missing readable JetBrains Mono font"
        assert "pad=14x12" in rendered, f"{label} missing clean terminal padding"
        assert "dpi-aware=no" in rendered, f"{label} must use Wayland compositor scaling (dpi-aware=no) to avoid HiDPI double-scaling"
        assert "line-height=" not in rendered, f"{label} must NOT hardcode px line-height (clips descenders on HiDPI and Ctrl+= zoom)"
        assert "[scrollback]" in rendered and "lines=15000" in rendered, f"{label} missing scrollback config"
        assert "[cursor]" in rendered, f"{label} missing crisp cursor section"
        assert "00e5ff" in rendered, f"{label} must preserve theme accent"
        # bright3 must be distinct yellow/warn, NOT identical to cyan accent
        assert "bright3=00e5ff" not in rendered, f"{label} must not collapse bright3 yellow onto cyan accent"
        assert "0.2px" not in rendered, f"{label} must not emit fractional px values rejected by foot --check-config"


def test_classify_pinch_axis_horizontal_vertical_and_diagonal():
    g = _load("awnix_gestures_axis_test", "awnix-gestures")
    assert hasattr(g, "classify_pinch_axis"), "awnix-gestures must export classify_pinch_axis"
    assert g.classify_pinch_axis(140.0, 22.0) == "x"
    assert g.classify_pinch_axis(20.0, 130.0) == "y"
    assert g.classify_pinch_axis(90.0, 82.0) == "both"
    assert g.classify_pinch_axis(0.0, 0.0) == "both"


def test_pinch_resizer_locks_width_only_and_height_only():
    g = _load("awnix_gestures_resizer_axis_test", "awnix-gestures")
    batches: List[List[str]] = []
    osds: List[str] = []

    fake_win = {
        "address": "0xterm",
        "class": "foot",
        "at": [100, 80],
        "size": [1400, 900],
        "floating": True,
        "fullscreen": 0,
    }

    with (
        mock.patch.object(g, "_resolve_active_user_window", return_value=fake_win),
        mock.patch.object(g, "_work_area", return_value=(8, 40, 1904, 1092)),
        mock.patch.object(g, "_hypr_batch", side_effect=lambda cmds: batches.append(list(cmds))),
        mock.patch.object(g, "_touch_layout_self"),
        mock.patch.object(g, "_osd", side_effect=lambda msg: osds.append(msg)),
    ):
        # 1. Horizontal-only shrink (axis="x"): width shrinks, height & Y remain locked at 900 / 80
        pr = g.PinchResizer()
        pr.begin()
        pr.last_apply = 0.0
        pr.update(0.75, 0.0, axis="x")
        assert pr.resized is True
        assert pr.last_w < 1400, f"Width should shrink on axis='x', got {pr.last_w}"
        assert pr.last_h == 900, f"Height MUST stay locked at 900 on axis='x', got {pr.last_h}"
        move_cmd = [c for c in batches[-1] if "movewindowpixel exact" in c][0]
        my = int(move_cmd.split("exact ")[1].split(",")[0].split()[1])
        assert my == 80, f"Y position MUST stay locked at 80 on axis='x', got {my}"
        pr.end(0.75, 0.0)
        assert osds[-1].startswith("↔ "), f"Horizontal OSD should show ↔ icon, got {osds[-1]!r}"

        # 2. Vertical-only shrink (axis="y"): height shrinks, width & X remain locked at 1400 / 100
        batches.clear()
        osds.clear()
        pr.begin()
        pr.last_apply = 0.0
        pr.update(0.70, 0.0, axis="y")
        assert pr.resized is True
        assert pr.last_h < 900, f"Height should shrink on axis='y', got {pr.last_h}"
        assert pr.last_w == 1400, f"Width MUST stay locked at 1400 on axis='y', got {pr.last_w}"
        move_cmd = [c for c in batches[-1] if "movewindowpixel exact" in c][0]
        mx = int(move_cmd.split("exact ")[1].split(",")[0].split()[0])
        assert mx == 100, f"X position MUST stay locked at 100 on axis='y', got {mx}"
        pr.end(0.70, 0.0)
        assert osds[-1].startswith("↕ "), f"Vertical OSD should show ↕ icon, got {osds[-1]!r}"


def test_multitouch_pinch_tracker_detects_horizontal_and_vertical_3f_pinches_and_super_2f_pinch_wired():
    g = _load("awnix_gestures_mt_axis_test", "awnix-gestures")

    class _StubResizer:
        def __init__(self) -> None:
            self.calls: List[tuple[Any, ...]] = []

        def begin(self) -> None:
            self.calls.append(("begin",))

        def update(self, scale: float, angle: float, **kwargs: Any) -> None:
            self.calls.append(("update", round(scale, 2), kwargs.get("axis", "both")))

        def end(self, scale: float, angle: float) -> bool:
            self.calls.append(("end", round(scale, 2)))
            return True

    # 1. Pure horizontal 3F pinch inward -> axis="x"
    stub_x = _StubResizer()
    tr_x = g.MultiTouchPinchTracker(resizer=stub_x)
    base_pts_x = [(300.0, 500.0), (800.0, 500.0), (1300.0, 500.0)]
    tr_x.feed(base_pts_x, now=1.00)
    tr_x.feed(base_pts_x, now=1.04)  # settle baseline
    # Pinch horizontally inward (X narrows drastically, Y stays flat)
    pinched_x = [(520.0, 500.0), (800.0, 502.0), (1080.0, 498.0)]
    ev_x = tr_x.feed(pinched_x, now=1.08)
    assert ev_x == "3f_update"
    upd_x = [c for c in stub_x.calls if c[0] == "update"]
    assert upd_x and upd_x[-1][2] == "x", f"Expected horizontal axis='x', got {stub_x.calls}"

    # 2. Pure vertical 3F pinch inward -> axis="y"
    stub_y = _StubResizer()
    tr_y = g.MultiTouchPinchTracker(resizer=stub_y)
    base_pts_y = [(800.0, 150.0), (800.0, 500.0), (800.0, 850.0)]
    tr_y.feed(base_pts_y, now=2.00)
    tr_y.feed(base_pts_y, now=2.04)  # settle baseline
    # Pinch vertically inward (Y narrows drastically, X stays flat)
    pinched_y = [(802.0, 320.0), (800.0, 500.0), (798.0, 680.0)]
    ev_y = tr_y.feed(pinched_y, now=2.08)
    assert ev_y == "3f_update"
    upd_y = [c for c in stub_y.calls if c[0] == "update"]
    assert upd_y and upd_y[-1][2] == "y", f"Expected vertical axis='y', got {stub_y.calls}"

    # 3. Super + 2F Pinch resize mode is wired in _super_touchpad_watcher
    src = (LINUX_DIR / "awnix-gestures").read_text(encoding="utf-8")
    assert 'mode_2f = "PINCH_RESIZE"' in src, "Super+2F layer must support axis-locked 2-finger pinch resize"
