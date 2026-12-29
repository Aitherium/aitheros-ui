"""Regression tests for Stage Manager app preview thumbnail capture, occlusion guard, and cache hygiene."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any, Dict, List

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
STAGE_PATH = LINUX_DIR / "awnix-stage"


def _load_stage():
    loader = importlib.machinery.SourceFileLoader("awnix_stage_thumbs_test", str(STAGE_PATH))
    spec = importlib.util.spec_from_loader("awnix_stage_thumbs_test", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _mons_single() -> List[Dict[str, Any]]:
    return [{"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 1.33, "transform": 0, "focused": True}]


def test_occlusion_guard_blocks_capture_when_new_window_covers_parked_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Exact bug reproduction: Antigravity opens on top of Terminal before stage_workspace parks Terminal.

    `compute_window_capture_rect` MUST return None and `capture_window_thumbnail` MUST preserve
    Terminal's prior clean thumbnail instead of overwriting it with Antigravity's pixels.
    """
    st = _load_stage()
    monkeypatch.setattr(st, "THUMBS_DIR", tmp_path)
    monkeypatch.setattr(st, "load_stage_config", lambda: {"capture_thumbnails": True})

    terminal = {
        "address": "0x563730e2eb20",
        "pid": 4242,
        "class": "foot",
        "title": "~/dev/aitheros-ui",
        "at": [240, 42],
        "size": [1666, 1146],
        "workspace": {"id": 1, "name": "1"},
        "monitor": 0,
        "floating": True,
        "mapped": True,
        "hidden": False,
        "focusHistoryID": 1,
    }
    antigravity = {
        "address": "0x5637301d2200",
        "pid": 9001,
        "class": "antigravity",
        "title": "Antigravity IDE",
        "at": [520, 42],
        "size": [1386, 1146],
        "workspace": {"id": 1, "name": "1"},
        "monitor": 0,
        "floating": True,
        "mapped": True,
        "hidden": False,
        "focusHistoryID": 0,
    }

    # Pre-seed Terminal's clean cached thumbnail captured earlier while unoccluded
    clean_thumb = st._thumb_path_for_client(terminal)
    clean_bytes = b"\x89PNG\r\n\x1a\n" + b"CLEAN_TERMINAL_PREVIEW" * 10
    clean_thumb.write_bytes(clean_bytes)

    grim_calls: List[List[str]] = []

    def fake_run(cmd, *args, **kwargs):
        grim_calls.append(list(cmd))
        raise AssertionError("grim must NOT be called when target window is occluded by a covering app!")

    monkeypatch.setattr(st.subprocess, "run", fake_run)

    # 1. Occluded by Antigravity (focusHistoryID=0 + in higher_z_addrs) -> returns None rect, keeps clean PNG!
    rect = st.compute_window_capture_rect(
        terminal,
        clients=[terminal, antigravity],
        mons=_mons_single(),
        active_ws_id=1,
        higher_z_addrs={"0x5637301d2200"},
    )
    assert rect is None
    res = st.capture_window_thumbnail(
        terminal,
        clients=[terminal, antigravity],
        mons=_mons_single(),
        active_ws_id=1,
        higher_z_addrs={"0x5637301d2200"},
    )
    assert res == clean_thumb
    assert clean_thumb.read_bytes() == clean_bytes
    assert grim_calls == []

    # 2. When Antigravity is on special:stage-1 (not on WS 1), Terminal IS unoccluded -> capture allowed!
    antigravity_staged = dict(antigravity, workspace={"id": -98, "name": "special:stage-1"})
    rect_clean = st.compute_window_capture_rect(
        terminal,
        clients=[terminal, antigravity_staged],
        mons=_mons_single(),
        active_ws_id=1,
        higher_z_addrs={"0x5637301d2200"},
    )
    assert rect_clean == (240, 42, 1666, 1146)


def test_docked_sidepanel_is_trimmed_instead_of_bleeding_into_preview():
    """An edge-docked Copilot/GobboNet side panel must be trimmed out of the capture rect."""
    st = _load_stage()
    antigravity = {
        "address": "0x5637301d2200",
        "pid": 9001,
        "class": "antigravity",
        "at": [240, 42],
        "size": [1666, 1146],
        "workspace": {"id": 1, "name": "1"},
        "monitor": 0,
        "floating": True,
        "mapped": True,
        "hidden": False,
        "focusHistoryID": 0,
    }
    sidepanel = {
        "address": "0x563730999999",
        "pid": 7777,
        "class": "chrome-127.0.0.1__copilot_sidepanel.html-Default",
        "at": [1540, 42],
        "size": [370, 1146],
        "workspace": {"id": 1, "name": "1"},
        "monitor": 0,
        "floating": True,
        "pinned": True,
        "mapped": True,
        "hidden": False,
        "focusHistoryID": 1,
    }

    rect = st.compute_window_capture_rect(
        antigravity,
        clients=[antigravity, sidepanel],
        mons=_mons_single(),
        active_ws_id=1,
    )
    # Right edge trimmed cleanly at sidepanel.x0 (1540) so width = 1540 - 240 = 1300
    assert rect == (240, 42, 1300, 1146)


def test_multi_monitor_clamps_to_windows_own_monitor():
    """A window on monitor 1 must clamp against monitor 1, never the focused monitor 0."""
    st = _load_stage()
    mons = [
        {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "transform": 0, "focused": True},
        {"id": 1, "name": "DP-1", "x": 1920, "y": 0, "width": 2560, "height": 1440, "scale": 1.0, "transform": 0, "focused": False},
    ]
    win_dp1 = {
        "address": "0xabc1",
        "pid": 111,
        "class": "foot",
        "at": [2160, 40],
        "size": [1800, 1200],
        "workspace": {"id": 2, "name": "2"},
        "monitor": 1,
        "floating": True,
        "mapped": True,
        "hidden": False,
        "focusHistoryID": 0,
    }
    rect = st.compute_window_capture_rect(win_dp1, clients=[win_dp1], mons=mons, active_ws_id=2)
    assert rect == (2160, 40, 1800, 1200)


def test_pid_keyed_thumbnails_prevent_pointer_reuse_and_gc_dead_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Hyprland reuses CWindow* heap addresses; PID-keyed paths + GC eliminate cross-app bleed."""
    st = _load_stage()
    monkeypatch.setattr(st, "THUMBS_DIR", tmp_path)

    old_win = {"address": "0x5637301d2200", "pid": 1001}
    new_win = {"address": "0x5637301d2200", "pid": 2002}
    p_old = st._thumb_path_for_client(old_win)
    p_new = st._thumb_path_for_client(new_win)
    p_legacy = st._thumb_path("0x5637301d2200")
    assert p_old != p_new
    assert p_old.name == "0x5637301d2200_p1001.png"
    assert p_new.name == "0x5637301d2200_p2002.png"

    p_old.write_bytes(b"OLD")
    p_new.write_bytes(b"NEW")
    p_legacy.write_bytes(b"LEGACY")
    (tmp_path / "0xdeadbeef_p999.png").write_bytes(b"DEAD")

    removed = st.cleanup_stale_thumbnails([new_win])
    assert removed == 3
    assert p_new.is_file()
    assert not p_old.exists()
    assert not p_legacy.exists()
    assert not (tmp_path / "0xdeadbeef_p999.png").exists()

    assert st.remove_window_thumbnails("0x5637301d2200") == 1
    assert not p_new.exists()


def test_stage_strip_uses_contain_fit_and_nanosecond_mtime():
    """Stage strip Picture widgets must use ContentFit.CONTAIN (no cropped previews) and st_mtime_ns."""
    src = STAGE_PATH.read_text(encoding="utf-8")
    assert "Gtk.ContentFit.CONTAIN" in src
    assert "Gtk.ContentFit.COVER" not in src
    assert "st_mtime_ns" in src
    assert "remove_window_thumbnails(" in src
    assert "_capture_active_stage_thumbs" in src
