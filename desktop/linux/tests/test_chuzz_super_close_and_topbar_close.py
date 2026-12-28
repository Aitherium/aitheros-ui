"""Regression tests for:
1. ydotoold/virtual uinput devices never shadowing physical keyboard Super/Shift detection or state-file fallback.
2. Empty-class native Wayland apps with real titles (e.g. Chuzz) staying stageable, minimizable, closable, and snapshotable.
3. SwipeDownMinimizer falling back to dock minimize when Stage Manager is suspended (Hearth) or rejects a park request.
4. Waybar window-strip right-click minimizing active pills and closing already-minimized pills cleanly.
5. Pre-73-seat-late udev uaccess rule (70-awnix-gestures-input.rules) for input event nodes.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


CHUZZ_LIVE_CLIENT: Dict[str, Any] = {
    "address": "0x56372f4bc880",
    "mapped": True,
    "hidden": False,
    "at": [13, 45],
    "size": [1894, 1142],
    "workspace": {"id": 4, "name": "4"},
    "floating": True,
    "pseudo": False,
    "monitor": 0,
    "class": "",
    "title": "Chuzz",
    "initialClass": "",
    "initialTitle": "Chuzz",
    "pid": 3777421,
    "xwayland": False,
    "pinned": False,
    "fullscreen": 0,
    "fullscreenClient": 0,
    "focusHistoryID": 5,
}


def test_virtual_ydotoold_keyboard_never_shadows_super_state_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    g = _load("awnix_gestures_ydotool_super_test", "awnix-gestures")
    assert g._is_virtual_keyboard_device(0x06, "ydotoold virtual device") is True
    assert g._is_virtual_keyboard_device(0x03, "ydotoold virtual device") is True
    assert g._is_virtual_keyboard_device(0x03, "Framework Laptop 16 Keyboard Module - ANSI") is False

    # Simulate Framework 16 real keyboard EACCES (event6) + readable ydotoold virtual device (event19)
    fake_fds = {"/dev/input/event19": 919}
    closed_fds: List[int] = []

    def fake_open(path: str, _flags: int) -> int:
        if path == "/dev/input/event6":
            raise PermissionError(13, "Permission denied", path)
        if path in fake_fds:
            return fake_fds[path]
        raise OSError("unexpected")

    def fake_ioctl(fd: int, req: int, buf: bytearray):
        if req == g._EVIOCGBIT(1, len(buf)):
            buf[g._KEY_LEFTMETA // 8] |= 1 << (g._KEY_LEFTMETA % 8)
            return 0
        if req == g._EVIOCGKEY(len(buf)):
            return 0
        raise OSError("unsupported")

    monkeypatch.setattr(g.glob, "glob", lambda _pat: ["/dev/input/event6", "/dev/input/event19"])
    monkeypatch.setattr(g.os, "open", fake_open)
    monkeypatch.setattr(g.os, "close", lambda fd: closed_fds.append(fd))
    monkeypatch.setattr(g.fcntl, "ioctl", fake_ioctl)
    monkeypatch.setattr(
        g,
        "_read_evdev_identity",
        lambda fd: (0x06, "ydotoold virtual device") if fd == 919 else (0x03, "Framework Keyboard"),
    )

    st_file = tmp_path / "awnix-super.state"
    st_file.write_text("1", encoding="utf-8")
    monkeypatch.setattr(g, "SUPER_STATE_FILE", st_file)
    g._KBD_PROBED = False
    g._KBD_META_FDS = []
    g._KBD_HAD_EACCES = False

    # ydotoold MUST be ignored so _evdev_keys_held returns None and _is_super_held reads SUPER_STATE_FILE!
    assert g._probe_meta_keyboards(force=True) == []
    assert 919 in closed_fds
    assert g._evdev_keys_held((g._KEY_LEFTMETA, g._KEY_RIGHTMETA)) is None
    assert g._is_super_held() is True

    st_file.write_text("0", encoding="utf-8")
    assert g._is_super_held() is False

    # Mixed visibility: one physical USB keyboard readable (unpressed) + another keyboard EACCES -> still falls back
    fake_fds["/dev/input/event10"] = 910
    monkeypatch.setattr(g.glob, "glob", lambda _pat: ["/dev/input/event6", "/dev/input/event10", "/dev/input/event19"])
    g._KBD_PROBED = False
    g._KBD_META_FDS = []
    assert g._probe_meta_keyboards(force=True) == [910]
    assert g._KBD_HAD_EACCES is True
    st_file.write_text("1", encoding="utf-8")
    assert g._evdev_keys_held((g._KEY_LEFTMETA, g._KEY_RIGHTMETA)) is None
    assert g._is_super_held() is True

    # Full physical visibility (no EACCES): hardware evdev False is authoritative even if state file is stale "1"
    monkeypatch.setattr(g.glob, "glob", lambda _pat: ["/dev/input/event10", "/dev/input/event19"])
    g._KBD_PROBED = False
    g._KBD_META_FDS = []
    assert g._probe_meta_keyboards(force=True) == [910]
    assert g._KBD_HAD_EACCES is False
    assert g._evdev_keys_held((g._KEY_LEFTMETA, g._KEY_RIGHTMETA)) is False
    assert g._is_super_held() is False


def test_evdev_reprobes_on_usb_disconnect_enodev(monkeypatch: pytest.MonkeyPatch):
    g = _load("awnix_gestures_enodev_test", "awnix-gestures")
    probed = {"n": 0}
    g._KBD_PROBED = True
    g._KBD_META_FDS = [701]
    g._KBD_HAD_EACCES = False

    def fake_probe(*, force: bool = False):
        if force:
            probed["n"] += 1
            g._KBD_META_FDS = [702]
        return g._KBD_META_FDS

    def fake_ioctl(fd: int, req: int, buf: bytearray):
        if fd == 701:
            raise OSError(19, "No such device")
        if fd == 702 and req == g._EVIOCGKEY(len(buf)):
            buf[g._KEY_LEFTMETA // 8] |= 1 << (g._KEY_LEFTMETA % 8)
            return 0
        return 0

    monkeypatch.setattr(g, "_probe_meta_keyboards", fake_probe)
    monkeypatch.setattr(g.fcntl, "ioctl", fake_ioctl)

    assert g._evdev_keys_held((g._KEY_LEFTMETA, g._KEY_RIGHTMETA)) is True
    assert probed["n"] == 1


def test_chuzz_empty_class_is_stageable_minimizable_closable_and_snapshotable(monkeypatch: pytest.MonkeyPatch):
    wm = _load("awnix_wm_chuzz_test", "awnix_wm.py")
    st = _load("awnix_stage_chuzz_test", "awnix-stage")
    snap = _load("awnix_snapshot_chuzz_test", "awnix-snapshot")

    info = wm.classify_window(CHUZZ_LIVE_CLIENT)
    assert info["role"] == "app"
    assert info["manageable"] is True
    assert info["stageable"] is True
    assert info["minimizable"] is True
    assert info["closable"] is True

    # awnix-stage MUST accept Chuzz as stageable while still rejecting empty-class+empty-title ghosts & tiny popups
    assert st.is_shell_ignored_class("") is False
    assert st.is_transient_popup(CHUZZ_LIVE_CLIENT) is False
    assert st.is_stageable_window(CHUZZ_LIVE_CLIENT) is True
    assert st.is_stageable_window({"address": "0xempty", "class": "", "title": "", "mapped": True}) is False
    assert st.is_stageable_window({"address": "0xspirit", "class": "", "title": "Aither spirit", "mapped": True}) is False
    assert st.is_stageable_window(
        {"address": "0xpop", "class": "", "title": "Menu", "floating": True, "size": [180, 120], "mapped": True}
    ) is False

    # park_active_window parks Chuzz cleanly into special:stage-4
    batches: List[List[str]] = []
    monkeypatch.setattr(st, "hypr_json", lambda args: {"id": 4} if args == ["activeworkspace"] else [dict(CHUZZ_LIVE_CLIENT)])
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: batches.append(list(cmds)) or True)
    monkeypatch.setattr(st, "_touch_self", lambda: None)
    monkeypatch.setattr(st, "_save_manifest", lambda _c: None)
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda: None)
    monkeypatch.setattr(st, "capture_window_thumbnail", lambda _c: None)
    monkeypatch.setattr(st, "_osd", lambda *_a: None)
    monkeypatch.setattr(st._awnix_wm, "record_minimized_home", lambda *_a, **_k: True)
    res = st.park_active_window(CHUZZ_LIVE_CLIENT["address"])
    assert res["ok"] is True and res["parked"] == CHUZZ_LIVE_CLIENT["address"]
    assert any("movetoworkspacesilent special:stage-4,address:0x56372f4bc880" in c for b in batches for c in b)

    # awnix-snapshot preserves Chuzz while still filtering blank-class+blank-title overlays
    assert snap.is_overlay_window(CHUZZ_LIVE_CLIENT) is False
    assert snap.is_overlay_window({"address": "0xempty", "class": "", "title": "", "mapped": True}) is True


def test_swipe_down_minimize_falls_back_to_dock_when_stage_offline_or_rejects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    g = _load("awnix_gestures_stage_fallback_test", "awnix-gestures")
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "_hypr_batch", lambda _cmds: None)
    monkeypatch.setattr(g.time, "sleep", lambda _s: None)
    monkeypatch.setattr(g, "_hypr_json", lambda args: {"id": 4} if args == ["activeworkspace"] else [dict(CHUZZ_LIVE_CLIENT)])

    # Case A: Hearth Command mode (layout-mode says cascade, but STAGE_SOCK is absent) -> dock directly, NEVER spawn stage CLI
    dock_calls: List[str] = []
    stage_cli_calls: List[List[str]] = []
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "cascade")
    monkeypatch.setattr(g, "STAGE_SOCK", tmp_path / "missing-stage.sock")
    monkeypatch.setattr(g.subprocess, "run", lambda cmd, **_kw: (stage_cli_calls.append(list(cmd)) or mock.Mock(returncode=0, stdout="{}")))
    monkeypatch.setattr(g._awnix_wm, "minimize_window", lambda addr, **_kw: dock_calls.append(addr) or {"ok": True})

    ctrl = g.SwipeDownMinimizer()
    ctrl._animate_glide_minimize(
        CHUZZ_LIVE_CLIENT["address"],
        (200, 400, 800, 500),
        (13, 45, 1894, 1142),
        (8, 40, 1904, 1140),
        0.7,
        was_floating=True,
    )
    assert dock_calls == [CHUZZ_LIVE_CLIENT["address"]]
    assert not any("awnix-stage" in " ".join(c) for c in stage_cli_calls)

    # Case B: STAGE_SOCK exists, but stage IPC & CLI both reject with {"ok": false} (exit code 0) -> MUST fall back to dock!
    dock_calls.clear()
    stage_cli_calls.clear()
    live_sock = tmp_path / "awnix-stage.sock"
    live_sock.write_text("", encoding="utf-8")
    monkeypatch.setattr(g, "STAGE_SOCK", live_sock)
    monkeypatch.setattr(g, "_stage_ipc", lambda _p: {"ok": False, "reason": "not_stageable"})
    monkeypatch.setattr(
        g.subprocess,
        "run",
        lambda cmd, **_kw: (
            stage_cli_calls.append(list(cmd))
            or mock.Mock(returncode=0, stdout='{"ok": false, "reason": "not_stageable"}\n')
        ),
    )

    ctrl._animate_glide_minimize(
        CHUZZ_LIVE_CLIENT["address"],
        (200, 400, 800, 500),
        (13, 45, 1894, 1142),
        (8, 40, 1904, 1140),
        0.7,
        was_floating=True,
    )
    assert dock_calls == [CHUZZ_LIVE_CLIENT["address"]]


def test_window_strip_right_click_minimizes_active_and_closes_already_minimized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ws = _load("awnix_window_strip_rclick_close_test", "awnix-window-strip")
    state_p = tmp_path / "window-strip-state.json"
    state_p.write_text(json.dumps({"offset": 0, "compact": False, "layer": "ws"}), encoding="utf-8")
    homes_p = tmp_path / "minimized-homes.json"
    conf_p = tmp_path / "79-min.conf"

    active_cc = {
        "address": "0x56372fe07c10",
        "class": "chrome-127.0.0.1__-Default",
        "title": "Aither Command Center",
        "mapped": True,
        "floating": False,
        "pinned": False,
        "workspace": {"id": 6, "name": "6"},
        "at": [13, 45],
        "size": [1894, 1142],
    }
    minimized_cc = {**active_cc, "workspace": {"id": -99, "name": "special:hotbar"}}

    calls: List[List[str]] = []
    released: List[List[str]] = []
    notified: List[bool] = []
    monkeypatch.setattr(ws, "STATE_FILE", state_p)
    monkeypatch.setattr(ws, "MINIMIZED_HOMES_FILE", homes_p)
    monkeypatch.setattr(ws, "MINIMIZED_WS_CONF", conf_p)
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: False)
    monkeypatch.setattr(ws, "_notify_waybar_strip", lambda: notified.append(True))
    monkeypatch.setattr(ws.subprocess, "run", lambda cmd, **_kw: (calls.append(list(cmd)) or mock.Mock(returncode=0)))
    monkeypatch.setattr(ws, "record_minimized_home", lambda *_a, **_k: {})
    monkeypatch.setattr(ws, "release_minimized_homes", lambda addrs, **_k: (released.append(list(addrs)) or {}))

    # 1. Right-click on active window -> minimizes
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: {"id": 6} if cmd == "activeworkspace" else [active_cc])
    assert ws.main(["awnix-window-strip", "minimize", "0", "--unified"]) == 0
    assert any("movetoworkspacesilent special:minimized,address:0x56372fe07c10" in " ".join(c) for c in calls)
    assert not any("closewindow" in " ".join(c) for c in calls)

    # 2. Right-click on already-minimized amber pill -> closes cleanly & releases home!
    calls.clear()
    released.clear()
    monkeypatch.setattr(ws, "load_minimized_homes", lambda *_a, **_k: {"0x56372fe07c10": {"home_ws": 6, "class": active_cc["class"], "title": active_cc["title"], "ts": 1.0}})
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: {"id": 6} if cmd == "activeworkspace" else [minimized_cc])
    assert ws.main(["awnix-window-strip", "minimize", "0", "--unified"]) == 0
    assert any("closewindow address:0x56372fe07c10" in " ".join(c) for c in calls), calls
    assert ["0x56372fe07c10"] in released

    # 3. Tooltip reflects Right/Middle: close on minimized pill
    wins = ws._sorted_windows(active_ws=6, scope_active_ws=True, clients=[minimized_cc], homes={"0x56372fe07c10": {"home_ws": 6}})
    slot = ws.format_slot_payload(wins[0], n_vis=1, compact=False, unified=True, active_addr="", active_ws=6)
    assert "Right/Middle: close" in slot["tooltip"]


def test_udev_rule_70_ordered_before_seat_late():
    rule_p = LINUX_DIR / "70-awnix-gestures-input.rules"
    assert rule_p.is_file(), "70-awnix-gestures-input.rules must exist (< 73-seat-late.rules)"
    txt = rule_p.read_text(encoding="utf-8")
    assert 'SUBSYSTEM=="input"' in txt
    assert 'KERNEL=="event*"' in txt
    assert 'TAG+="uaccess"' in txt
