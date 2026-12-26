"""Tests for 2-finger avatar pinch zoom, left-drawer attach/detach, and awdesk CLI."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parents[1]
GESTURES_PATH = LINUX_DIR / "awnix-gestures"
SHELL_MODE_PATH = LINUX_DIR / "awnix-shell-mode"
AWDESK_PATH = LINUX_DIR / "awdesk"


def _load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_gestures_detects_avatar_overlay_client_and_ignores_fairies_and_browser():
    g = _load_module("awnix_gestures_avatar_zoom_test", GESTURES_PATH)

    assert g._is_avatar_overlay_client({
        "address": "0xav1",
        "class": "Desk",
        "title": "AitherOS",
        "floating": True,
        "mapped": True,
        "hidden": False,
        "size": [320, 506],
    }) is True
    assert g._is_avatar_overlay_client({
        "address": "0xf1",
        "class": "Desk",
        "title": "Aither pinned fairy",
        "floating": True,
        "mapped": True,
        "hidden": False,
        "size": [140, 140],
    }) is False
    assert g._is_avatar_overlay_client({
        "address": "0xb1",
        "class": "Desk",
        "title": "Discord — AitherBrowser",
        "floating": False,
        "mapped": True,
        "hidden": False,
        "size": [1200, 900],
    }) is False


def test_gestures_find_avatar_under_cursor_returns_avatar_even_when_unfocused():
    g = _load_module("awnix_gestures_avatar_cursor_test", GESTURES_PATH)
    clients = [
        {
            "address": "0xag",
            "class": "antigravity",
            "title": "Antigravity",
            "floating": False,
            "mapped": True,
            "hidden": False,
            "at": [0, 32],
            "size": [1920, 1112],
        },
        {
            "address": "0xav1",
            "class": "Desk",
            "title": "AitherOS",
            "floating": True,
            "mapped": True,
            "hidden": False,
            "at": [1400, 500],
            "size": [320, 506],
        },
    ]
    hit = g._find_avatar_window_under_cursor(cursor=(1550, 720), clients=clients)
    assert hit is not None
    assert hit["address"] == "0xav1"
    miss = g._find_avatar_window_under_cursor(cursor=(400, 400), clients=clients)
    assert miss is None


def test_gestures_pinch_2f_zoomer_resizes_avatar_smoothly_and_syncs_bounds():
    g = _load_module("awnix_gestures_avatar_pinch_test", GESTURES_PATH)
    applied: list[tuple[str, int, int, int, int]] = []
    synced: list[tuple[int, int, int, int]] = []
    avatar = {
        "address": "0xav1",
        "class": "Desk",
        "title": "AitherOS",
        "floating": True,
        "mapped": True,
        "hidden": False,
        "at": [1300, 400],
        "size": [320, 506],
        "monitor": 0,
    }
    zoomer = g.Pinch2FZoomer(
        avatar_resolve_fn=lambda: avatar,
        avatar_apply_fn=lambda addr, x, y, w, h: applied.append((addr, x, y, w, h)),
        avatar_sync_fn=lambda x, y, w, h: synced.append((x, y, w, h)),
        cfg_fn=lambda: dict(g.DEFAULT_CONFIG),
    )
    with mock.patch.object(g, "_hypr_json", return_value=[{"id": 0, "x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 1.333333, "reserved": [0, 32, 0, 56]}]):
        assert zoomer.begin() is True
    assert zoomer.avatar_mode is True

    # Spread fingers -> avatar grows proportionally & stays centered
    assert zoomer.update(1.30, now=1.00) == 1
    assert len(applied) == 1
    _, nx, ny, nw, nh = applied[-1]
    assert nw > 320 and nh > 506
    assert abs((nx + nw / 2) - (1300 + 320 / 2)) <= 2

    # Pinch inward -> avatar shrinks cleanly down to floor while keeping portrait aspect ratio
    assert zoomer.update(0.30, now=1.05) == -1
    _, _, _, sw, sh = applied[-1]
    assert sw == g.AVATAR_ZOOM_MIN_W and sh >= g.AVATAR_ZOOM_MIN_H and sh <= 260

    # End syncs final bounds back to awdesk
    assert zoomer.end() == 2
    assert len(synced) == 1
    assert synced[0][2:] == (sw, sh)


def test_shell_mode_reads_avatar_drawer_docked_state_and_has_interactive_controls(tmp_path):
    sm = _load_module("awnix_shell_mode_drawer_test", SHELL_MODE_PATH)
    dock_file = tmp_path / "avatar-dock.json"
    with mock.patch.object(sm, "AVATAR_DOCK_FILE", dock_file):
        # Default (schema 2): attached inside left-hand side drawer only
        assert sm._read_avatar_drawer_docked() is True
        # Legacy pre-schema-2 file without drawerSchema also upgrades to attached by default
        dock_file.write_text(json.dumps({"drawerDocked": False}), encoding="utf-8")
        assert sm._read_avatar_drawer_docked() is True
        # Explicit schema-2 detached choice persists
        dock_file.write_text(json.dumps({"drawerSchema": 2, "drawerDocked": False}), encoding="utf-8")
        assert sm._read_avatar_drawer_docked() is False
        # Explicit schema-2 attached choice persists
        dock_file.write_text(json.dumps({"drawerSchema": 2, "drawerDocked": True}), encoding="utf-8")
        assert sm._read_avatar_drawer_docked() is True

    src = SHELL_MODE_PATH.read_text(encoding="utf-8")
    assert "avatar.drawer.detach" in src
    assert "avatar.drawer.attach" in src
    assert "GestureDrag" in src
    assert 'cmd_val == "expand"' in src


def test_awdesk_cli_syntax_and_drawer_zoom_subcommands():
    res = subprocess.run(["bash", "-n", str(AWDESK_PATH)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    src = AWDESK_PATH.read_text(encoding="utf-8")
    for token in ("attach", "detach", "drawer-toggle", "avatar.drawer.attach", "avatar.drawer.detach", "avatar.zoom"):
        assert token in src
