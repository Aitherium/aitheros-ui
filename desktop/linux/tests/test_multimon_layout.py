#!/usr/bin/env python3
"""Unit tests for dual-screen / multi-monitor geometry in awnix-mmo-hotbar & awnix-shell-mode."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import unittest
from pathlib import Path
from typing import Any, List, Optional
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_script_module(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


DUAL_OLED_MONITORS = [
    {
        "id": 0,
        "name": "eDP-1",
        "width": 2880,
        "height": 1800,
        "x": 0,
        "y": 0,
        "scale": 1.33,
        "transform": 0,
        "focused": True,
        "reserved": [0, 30, 0, 56],
    },
    {
        "id": 1,
        "name": "eDP-2",
        "width": 2880,
        "height": 1800,
        "x": 2160,
        "y": 0,
        "scale": 1.0,
        "transform": 0,
        "focused": False,
        "reserved": [0, 30, 0, 0],
    },
]


class _FakeGdkMonitor:
    def __init__(self, connector: str) -> None:
        self._connector = connector

    def get_connector(self) -> str:
        return self._connector


class _FakeGdkMonitorList:
    def __init__(self, items: List[_FakeGdkMonitor]) -> None:
        self._items = items

    def get_n_items(self) -> int:
        return len(self._items)

    def get_item(self, idx: int) -> Optional[_FakeGdkMonitor]:
        return self._items[idx] if 0 <= idx < len(self._items) else None


class TestMmoHotbarMultiMonitor(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.hotbar = _load_script_module("awnix_mmo_hotbar_mod", "awnix-mmo-hotbar")

    def test_parse_monitor_arg(self) -> None:
        self.assertEqual(
            self.hotbar._parse_monitor_arg(["awnix-mmo-hotbar"]),
            (None, ["awnix-mmo-hotbar"]),
        )
        self.assertEqual(
            self.hotbar._parse_monitor_arg(["awnix-mmo-hotbar", "--monitor", "eDP-2"]),
            ("eDP-2", ["awnix-mmo-hotbar"]),
        )
        self.assertEqual(
            self.hotbar._parse_monitor_arg(["awnix-mmo-hotbar", "--monitor=eDP-1"]),
            ("eDP-1", ["awnix-mmo-hotbar"]),
        )
        self.assertEqual(
            self.hotbar._parse_monitor_arg(["awnix-mmo-hotbar", "--monitor", "eDP-2", "status"]),
            ("eDP-2", ["awnix-mmo-hotbar", "status"]),
        )

    def test_resolve_target_monitor_dual_oled(self) -> None:
        # Default picks focused monitor (eDP-1: 2880 @ 4/3 -> exact 2160 logical width)
        name, bar_w, ox = self.hotbar._resolve_target_monitor(None, mons=DUAL_OLED_MONITORS)
        self.assertEqual((name, bar_w, ox), ("eDP-1", 2160, 0))

        # Explicit --monitor eDP-2 overrides focused eDP-1 (2880 @ 1.0 -> 2880, origin_x=2160)
        name, bar_w, ox = self.hotbar._resolve_target_monitor("eDP-2", mons=DUAL_OLED_MONITORS)
        self.assertEqual((name, bar_w, ox), ("eDP-2", 2880, 2160))

        # When eDP-2 is focused, default selects eDP-2
        mons_edp2_focused = [dict(m, focused=(m["name"] == "eDP-2")) for m in DUAL_OLED_MONITORS]
        name, bar_w, ox = self.hotbar._resolve_target_monitor(None, mons=mons_edp2_focused)
        self.assertEqual((name, bar_w, ox), ("eDP-2", 2880, 2160))

    def test_select_gdk_monitor_by_connector(self) -> None:
        m1 = _FakeGdkMonitor("eDP-1")
        m2 = _FakeGdkMonitor("eDP-2")
        mlist = _FakeGdkMonitorList([m1, m2])

        self.assertIs(self.hotbar._select_gdk_monitor(mlist, "eDP-2"), m2)
        self.assertIs(self.hotbar._select_gdk_monitor(mlist, "edp-2"), m2)
        self.assertIs(self.hotbar._select_gdk_monitor(mlist, "eDP-1"), m1)
        self.assertIs(self.hotbar._select_gdk_monitor(mlist, None), m1)
        self.assertIs(self.hotbar._select_gdk_monitor(mlist, "DP-99"), m1)
        self.assertIsNone(self.hotbar._select_gdk_monitor(_FakeGdkMonitorList([]), "eDP-2"))

    def test_compute_bar_layout_matches_monitor_width(self) -> None:
        for width in (2160, 2880, 1920):
            lay = self.hotbar._compute_bar_layout(width)
            self.assertEqual(lay["BAR_W"], width)
            self.assertLess(lay["LEFT_WING_X"] + lay["LEFT_WING_W"], lay["MIDDLE_X"])
            self.assertLess(lay["MIDDLE_X"] + lay["MIDDLE_W"], lay["RIGHT_WING_X"])
            self.assertEqual(lay["RIGHT_WING_X"] + lay["RIGHT_WING_W"] + 8, width)


class TestShellModeMultiMonitor(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.shell = _load_script_module("awnix_shell_mode_mod", "awnix-shell-mode")

    def test_get_monitor_rect_dual_oled(self) -> None:
        self.assertEqual(
            self.shell._get_monitor_rect("eDP-1", mons=DUAL_OLED_MONITORS),
            ("eDP-1", 0, 0, 2160, 1350),
        )
        self.assertEqual(
            self.shell._get_monitor_rect("eDP-2", mons=DUAL_OLED_MONITORS),
            ("eDP-2", 2160, 0, 2880, 1800),
        )
        # Focused monitor selected by default
        mons_edp2_focused = [dict(m, focused=(m["name"] == "eDP-2")) for m in DUAL_OLED_MONITORS]
        self.assertEqual(
            self.shell._get_monitor_rect(None, mons=mons_edp2_focused),
            ("eDP-2", 2160, 0, 2880, 1800),
        )

    def test_compute_right_panel_geometry_with_monitor_origin(self) -> None:
        # eDP-1 at (0, 0), 2160x1350, panel_w=416
        rx, ry, w, rh = self.shell._compute_right_panel_geometry(0, 0, 2160, 1350, 416, top_reserved=30, bottom_reserved=56)
        self.assertEqual((rx, ry, w, rh), (1744, 30, 416, 1264))
        self.assertEqual(rx + w, 2160)

        # eDP-2 at (2160, 0), 2880x1800, panel_w=416 -> must land at 2160 + 2880 - 416 = 4624 (NOT 2464!)
        rx, ry, w, rh = self.shell._compute_right_panel_geometry(2160, 0, 2880, 1800, 416, top_reserved=30, bottom_reserved=56)
        self.assertEqual((rx, ry, w, rh), (4624, 30, 416, 1714))
        self.assertEqual(rx + w, 2160 + 2880)

        # Vertically stacked secondary monitor at (0, 1350), 1920x1080, panel_w=480
        rx, ry, w, rh = self.shell._compute_right_panel_geometry(0, 1350, 1920, 1080, 480, top_reserved=30, bottom_reserved=56)
        self.assertEqual((rx, ry, w, rh), (1440, 1380, 480, 994))

    def test_place_awconnect_uses_secondary_monitor_origin(self) -> None:
        mons_edp2_focused = [dict(m, focused=(m["name"] == "eDP-2")) for m in DUAL_OLED_MONITORS]
        fake_client = {
            "address": "0xabc123",
            "class": self.shell.AWCONNECT_CLASS,
            "title": "awcopilot",
            "workspace": {"id": 2},
            "floating": True,
            "pinned": True,
            "size": [416, 1714],
            "at": [4624, 30],
        }
        calls: List[Any] = []

        def fake_hyprctl(*args: str) -> str:
            calls.append(args)
            if args == ("monitors", "-j"):
                return json.dumps(mons_edp2_focused)
            if args == ("clients", "-j"):
                return json.dumps([fake_client])
            return ""

        with mock.patch.object(self.shell, "_hyprctl", side_effect=fake_hyprctl), mock.patch.object(
            self.shell, "_pid_alive", return_value=None
        ):
            actual_w = self.shell._place_awconnect(416, visible=True, pinned=True, attach_mode="edge")

        self.assertEqual(actual_w, 416)
        batch_calls = [c[1] for c in calls if len(c) >= 2 and c[0] == "--batch"]
        self.assertTrue(batch_calls, "Expected a --batch hyprctl move/resize call")
        self.assertIn("dispatch movewindowpixel exact 4624 30,address:0xabc123", batch_calls[0])
        expected_h = 1800 - 30 - self.shell.BOTTOM_DOCK_H
        self.assertIn(f"dispatch resizewindowpixel exact 416 {expected_h},address:0xabc123", batch_calls[0])
        reserve_calls = [c for c in calls if c[:2] == ("keyword", "monitor")]
        self.assertTrue(reserve_calls, "Expected monitor addreserved call")
        self.assertEqual(reserve_calls[-1][2], "eDP-2,addreserved,0,0,0,416")

        # In desk-attached mode, monitor edge reserve stays 0 while placement still uses secondary monitor origin
        calls.clear()
        with mock.patch.object(self.shell, "_hyprctl", side_effect=fake_hyprctl), mock.patch.object(
            self.shell, "_pid_alive", return_value=None
        ):
            desk_w = self.shell._place_awconnect(416, visible=True, pinned=True, attach_mode="desk")
        self.assertEqual(desk_w, 416)
        reserve_desk = [c for c in calls if c[:2] == ("keyword", "monitor")]
        self.assertTrue(reserve_desk)
        self.assertEqual(reserve_desk[-1][2], "eDP-2,addreserved,0,0,0,0")


if __name__ == "__main__":
    unittest.main()
