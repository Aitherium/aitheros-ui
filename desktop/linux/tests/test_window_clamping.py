"""Unit tests for Milestone M3 screen-bounds clamping, Zen work-area sync, hotbar bridge calibration, and Aither click."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
UI_ROOT = LINUX_DIR.parent.parent
AITHERVEIL_OS_DIR = Path("/var/mnt/c/AitherOS-Fresh/AitherOS/apps/AitherVeil/src/components/os")


def _load_script(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _write_fake_hyprctl(
    fake_bin: Path,
    *,
    monitors: List[Dict[str, Any]],
    clients: List[Dict[str, Any]],
    active_ws: int = 1,
) -> Path:
    fake_bin.mkdir(parents=True, exist_ok=True)
    log_file = fake_bin.parent / "hyprctl.log"
    hypr = fake_bin / "hyprctl"
    hypr.write_text(
        f"""#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
with open({str(log_file)!r}, "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
if args[:2] == ["monitors", "-j"]:
    print(json.dumps({monitors!r}))
elif args[:2] == ["clients", "-j"]:
    print(json.dumps({clients!r}))
elif args[:2] == ["activeworkspace", "-j"]:
    print(json.dumps({{"id": {active_ws}, "name": str({active_ws})}}))
""",
        encoding="utf-8",
    )
    hypr.chmod(hypr.stat().st_mode | stat.S_IXUSR)
    return log_file


@pytest.mark.parametrize(
    ("monitor", "desktop_cfg", "exp_w", "exp_h", "exp_top"),
    [
        (
            {"name": "eDP-1", "width": 2560, "height": 1600, "x": 0, "y": 0, "scale": 1.333, "transform": 0, "focused": True, "reserved": [0, 32, 0, 56]},
            {"top_bar_mode": "single", "layout_mode": "command"},
            1320,
            860,
            32,
        ),
        (
            {"name": "eDP-1", "width": 1920, "height": 1080, "x": 0, "y": 0, "scale": 1.25, "transform": 0, "focused": True, "reserved": [0, 58, 0, 56]},
            {"top_bar_mode": "dual", "layout_mode": "command"},
            1320,
            702,
            58,
        ),
        (
            {"name": "eDP-1", "width": 1366, "height": 768, "x": 0, "y": 0, "scale": 1.0, "transform": 0, "focused": True, "reserved": [0, 32, 0, 56]},
            {"top_bar_mode": "single", "layout_mode": "command"},
            1318,
            632,
            32,
        ),
    ],
)
def test_open_app_calc_geometry_clamps_scaled_monitors(
    tmp_path: Path,
    monitor: Dict[str, Any],
    desktop_cfg: Dict[str, Any],
    exp_w: int,
    exp_h: int,
    exp_top: int,
) -> None:
    fake_bin = tmp_path / "bin"
    _write_fake_hyprctl(fake_bin, monitors=[monitor], clients=[])
    home = tmp_path / "home"
    (home / ".config" / "awnix").mkdir(parents=True)
    (home / ".config" / "awnix" / "desktop.json").write_text(json.dumps(desktop_cfg), encoding="utf-8")

    env = dict(os.environ)
    env["HOME"] = str(home)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    res = subprocess.run(
        ["bash", str(LINUX_DIR / "awnix-open-app"), "--calc-geometry"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    geom = json.loads(res.stdout)
    assert geom["target_w"] == exp_w
    assert geom["target_h"] == exp_h
    assert geom["top_reserved"] == exp_top
    assert geom["target_w"] <= geom["ww"]
    assert geom["target_h"] <= geom["wh"]


def test_open_app_launches_clamped_size_and_rescues_offscreen_window(tmp_path: Path) -> None:
    # 1366x768@1.0 with 58px dual top bar & 56px bottom dock -> usable wh = 768 - 58 - 56 = 654
    mon = {"name": "eDP-1", "width": 1366, "height": 768, "x": 0, "y": 0, "scale": 1.0, "transform": 0, "focused": True, "reserved": [0, 58, 0, 56]}
    # Simulate newly spawned window placed in special:hotbar and overflowing off bottom (y=400, h=860 -> bottom=1260 > 712)
    spawned_client = {
        "address": "0xdeadbeef",
        "class": "awnix-app-127-0-0-1-9446-decisions",
        "title": "Decisions",
        "workspace": {"id": -97, "name": "special:hotbar"},
        "at": [100, 400],
        "size": [1320, 860],
    }
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    log_file = tmp_path / "hyprctl.log"
    state_file = tmp_path / "clients_calls"
    hypr = fake_bin / "hyprctl"
    hypr.write_text(
        f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
args = sys.argv[1:]
with open({str(log_file)!r}, "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
if args[:2] == ["monitors", "-j"]:
    print(json.dumps([{mon!r}]))
elif args[:2] == ["clients", "-j"]:
    sf = Path({str(state_file)!r})
    cnt = int(sf.read_text() if sf.is_file() else "0") + 1
    sf.write_text(str(cnt))
    print(json.dumps([] if cnt == 1 else [{spawned_client!r}]))
elif args[:2] == ["activeworkspace", "-j"]:
    print(json.dumps({{"id": 1, "name": "1"}}))
""",
        encoding="utf-8",
    )
    hypr.chmod(hypr.stat().st_mode | stat.S_IXUSR)

    chrome_args = tmp_path / "chrome.args"
    chrome = fake_bin / "chromium-browser"
    chrome.write_text(f"#!/usr/bin/env bash\nprintf '%s\\n' \"$@\" > {str(chrome_args)!r}\n", encoding="utf-8")
    chrome.chmod(chrome.stat().st_mode | stat.S_IXUSR)

    home = tmp_path / "home"
    (home / ".config" / "awnix").mkdir(parents=True)
    (home / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"top_bar_mode": "dual"}), encoding="utf-8")

    env = dict(os.environ)
    env["HOME"] = str(home)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    subprocess.run(
        ["bash", str(LINUX_DIR / "awnix-open-app"), "http://127.0.0.1:9446/decisions"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    for _ in range(30):
        if chrome_args.is_file() and log_file.is_file() and "--batch" in log_file.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)

    args_txt = chrome_args.read_text(encoding="utf-8")
    # 1366 - 48 = 1318; 768 - 56 - 58 - 48 = 606
    assert "--window-size=1318,606" in args_txt
    assert "--window-size=1320,860" not in args_txt

    logged = log_file.read_text(encoding="utf-8")
    assert "movetoworkspacesilent 1,address:0xdeadbeef" in logged
    assert "resizewindowpixel exact 1320 654,address:0xdeadbeef" in logged
    assert "movewindowpixel exact 46 58,address:0xdeadbeef" in logged


def test_open_app_recalls_and_clamps_existing_offscreen_window(tmp_path: Path) -> None:
    # 1920x1080@1.25 -> logical 1536x864 with 32px top bar & 56px bottom dock -> wh = 776, bottom limit = 808
    mon = {"name": "eDP-1", "width": 1920, "height": 1080, "x": 0, "y": 0, "scale": 1.25, "transform": 0, "focused": True, "reserved": [0, 32, 0, 56]}
    clients = [
        {
            "address": "0xabc1",
            "class": "chrome-127.0.0.1__brain-default",
            "title": "Six Pillars",
            "workspace": {"id": 1, "name": "1"},
            "at": [100, 12],
            "size": [1400, 900],
        }
    ]
    fake_bin = tmp_path / "bin"
    log_file = _write_fake_hyprctl(fake_bin, monitors=[mon], clients=clients, active_ws=1)
    env = dict(os.environ)
    env["HOME"] = str(tmp_path / "home")
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    subprocess.run(
        ["bash", str(LINUX_DIR / "awnix-open-app"), "http://127.0.0.1:9446/brain"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    logged = log_file.read_text(encoding="utf-8")
    assert "resizewindowpixel exact 1400 776,address:0xabc1" in logged
    assert "movewindowpixel exact 100 32,address:0xabc1" in logged
    assert "focuswindow address:0xabc1" in logged


def test_layout_mode_zen_applies_synchronous_work_area_and_never_clips_bottom(tmp_path: Path, monkeypatch) -> None:
    lm = _load_script("awnix_layout_mode_m3", "awnix-layout-mode")
    monkeypatch.setattr(lm, "STATE_FILE", tmp_path / "layout-mode.json")
    monkeypatch.setattr(lm, "_stage_ipc", lambda *_a, **_kw: None)
    monkeypatch.setattr(lm, "_osd", lambda *_a, **_kw: None)
    monkeypatch.setattr(lm.time, "sleep", lambda _s: None)

    events: List[Any] = []
    # Monitor still reports stale Command Mode reserves [8, 60, 0, 56] at the instant set_mode("zen") runs!
    stale_mon = {"name": "eDP-1", "width": 1920, "height": 1080, "x": 0, "y": 0, "scale": 1.25, "transform": 0, "focused": True, "reserved": [8, 60, 0, 56]}
    clients = [
        {"address": "0x1", "class": "foot", "mapped": True, "workspace": {"id": 1}, "focusHistoryID": 0, "at": [10, 700], "size": [420, 260]},
        {"address": "0x2", "class": "chromium-browser", "mapped": True, "workspace": {"id": 1}, "focusHistoryID": 1, "at": [10, 750], "size": [420, 260]},
    ]

    def fake_run(cmd, **_kw):
        events.append(("run", list(cmd)))
        class _R:
            returncode = 0
        return _R()

    def fake_hypr_json(cmd):
        if cmd == ["monitors"]:
            return [stale_mon]
        if cmd == ["activeworkspace"]:
            return {"id": 1}
        if cmd == ["clients"]:
            return clients
        return []

    def fake_batch(cmds):
        events.append(("batch", list(cmds)))

    def fake_popen(cmd, **_kw):
        events.append(("popen", list(cmd)))
        class _P:
            pid = 99999
        return _P()

    monkeypatch.setattr(lm.subprocess, "run", fake_run)
    monkeypatch.setattr(lm.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(lm, "hypr_json", fake_hypr_json)
    monkeypatch.setattr(lm, "hypr_batch", fake_batch)

    res = lm.set_mode("zen", announce=False)
    assert res["mode"] == "zen"
    # Logical 1920x1080 @ 1.25 = 1536x864 -> post-zen work area (0, 32, 1536, 832)
    assert res["work_area"] == [0, 32, 1536, 832]

    # Verify synchronous panel shutdown + addreserved precede cascade batch
    assert events[0][0] == "run" and "awnix-shell-mode" in events[0][1][0] and events[0][1][1] == "off"
    assert events[1] == ("batch", ["keyword monitor eDP-1,addreserved,0,0,0,0"])

    cascade_cmds = events[2][1]
    moves = [c for c in cascade_cmds if c.startswith("dispatch movewindowpixel exact ")]
    resizes = [c for c in cascade_cmds if c.startswith("dispatch resizewindowpixel exact ")]
    assert len(moves) == 2 and len(resizes) == 2
    for mv, rs in zip(moves, resizes):
        _, _, _, x_s, y_rest = mv.split(" ", 4)
        x = int(x_s)
        y = int(y_rest.split(",", 1)[0])
        _, _, _, w_s, h_rest = rs.split(" ", 4)
        w = int(w_s)
        h = int(h_rest.split(",", 1)[0])
        assert x >= 0
        assert y >= 32
        assert x + w <= 1536
        assert y + h <= 864

    # Cycle out of zen must not raise ValueError and restores shell frame via awnix-shell-mode on
    nxt = lm.cycle_mode()
    assert nxt["mode"] == "tile"
    assert any(
        ev[0] == "popen" and "awnix-shell-mode" in ev[1][0] and ev[1][1] == "on"
        for ev in events
    )


def test_layout_mode_stage_ipc_isolated_when_state_file_redirected(tmp_path: Path, monkeypatch) -> None:
    """Regression lock: redirecting STATE_FILE to tmp_path must NEVER leak `off`/`on` IPC to live host awnix-stage.sock."""
    lm = _load_script("awnix_layout_mode_ipc_iso", "awnix-layout-mode")
    monkeypatch.setattr(lm, "STATE_FILE", tmp_path / "layout-mode.json")
    connect_calls: List[str] = []

    class _BoomSock:
        def __init__(self, *_a, **_kw):
            connect_calls.append("socket_created")

    monkeypatch.setattr(lm.socket, "socket", _BoomSock)
    assert lm._stage_ipc({"cmd": "off"}) is None
    assert not connect_calls, "Redirected STATE_FILE must skip live host STAGE_SOCK IPC"


def test_layout_mode_clamp_stacked_positions_resizes_and_clamps_bottom(monkeypatch) -> None:
    lm = _load_script("awnix_layout_mode_m3_clamp", "awnix-layout-mode")
    monkeypatch.setattr(lm.time, "sleep", lambda _s: None)
    # 1366x768 work area: wx=0, wy=32, ww=1366, wh=736 -> max bottom 768
    monkeypatch.setattr(
        lm,
        "hypr_json",
        lambda _args: [{"address": "0x9", "at": [12, 600], "size": [480, 420]}],
    )
    fixups: List[str] = []
    monkeypatch.setattr(lm, "hypr_batch", lambda cmds: fixups.extend(cmds))

    lm._clamp_stacked_positions({"0x9": (14, 520)}, wx=0, wy=32, ww=1366, wh=736)
    assert fixups == ["dispatch movewindowpixel exact 14 344,address:0x9"]


def test_mmo_hotbar_bridge_calibration_and_aither_click(tmp_path: Path, monkeypatch) -> None:
    hb = _load_script("awnix_mmo_hotbar_m3", "awnix-mmo-hotbar")

    # Unified 32px bar vs Dual 56px/58px bar on 1920 and 1366 widths
    b_uni_1920 = hb.calibrate_taskbar_bridges(top_bar_h=32, bar_w=1920)
    b_dual_1920 = hb.calibrate_taskbar_bridges(top_bar_h=56, bar_w=1920)
    b_dual_58 = hb.calibrate_taskbar_bridges(top_bar_h=58, bar_w=1920)
    assert b_uni_1920[0][0:2] == (8, 32)
    assert b_dual_1920[0][0:2] == (10, 36)
    assert b_dual_1920 == b_dual_58

    for bw in (1366, 1536, 1920, 2160):
        bridges = hb.calibrate_taskbar_bridges(top_bar_h=32, bar_w=bw)
        for rx, rw, *_ in bridges:
            assert rx >= 0
            assert rx + rw <= bw

    # Verify SPIRITS F1 ("Aither") configuration
    aither_slot = hb.DEFAULT_PAGES["spirits"][0]
    assert aither_slot["label"] == "Aither"
    assert aither_slot["cmd"] == "~/.local/bin/awnix-mission-control"
    assert aither_slot["match"] == "command center"

    # Clicking "Aither" recalls root Command Center (ignoring AitherChat) & clamps without cursor warp
    clients = [
        {
            "address": "0xchat",
            "class": "chrome-127.0.0.1__chat-Default",
            "title": "Aither Command Center · AitherChat DMs",
            "workspace": {"id": 1, "name": "1"},
            "at": [100, 100],
            "size": [800, 600],
        },
        {
            "address": "0xroot",
            "class": "chrome-127.0.0.1__-Default",
            "title": "AitherOS — Command Center",
            "workspace": {"id": -97, "name": "special:hotbar"},
            "at": [50, 500],
            "size": [1300, 700],
        },
    ]
    mon = {"name": "eDP-1", "width": 1366, "height": 768, "x": 0, "y": 0, "scale": 1.0, "transform": 0, "focused": True, "reserved": [0, 32, 0, 56]}
    hypr_calls: List[tuple] = []

    def fake_hyprctl(*args: str) -> str:
        hypr_calls.append(args)
        if args == ("clients", "-j"):
            return json.dumps(clients)
        if args == ("activeworkspace", "-j"):
            return json.dumps({"id": 1, "name": "1"})
        if args == ("monitors", "-j"):
            return json.dumps([mon])
        return ""

    monkeypatch.setattr(hb, "_hyprctl", fake_hyprctl)
    monkeypatch.setattr(hb, "_is_tile_layout_mode", lambda: False)
    monkeypatch.setattr(hb, "_is_stage_manager_active", lambda: False)
    ok = hb._focus_existing_window("command center")
    assert ok is True
    batches = [c[1] for c in hypr_calls if c[0] == "--batch"]
    assert len(batches) >= 2, f"Expected two-phase special-workspace restore batches, got {batches}"
    assert "movetoworkspacesilent 1,address:0xroot" in batches[0]
    all_batch = ";".join(batches)
    assert "0xroot" in all_batch
    assert "0xchat" not in all_batch
    assert "movetoworkspacesilent 1,address:0xroot" in all_batch
    assert "resizewindowpixel exact 1300 680,address:0xroot" in all_batch
    assert "movewindowpixel exact 50 32,address:0xroot" in all_batch
    assert "focuswindow address:0xroot" in all_batch
    assert "movecursor" not in all_batch


def test_gargbot_shell_compact_height_scroll() -> None:
    tenant_src = (UI_ROOT / "packages/awkit-shell/surfaces/tenant-shell.html").read_text(encoding="utf-8")
    assert "@media (max-height: 600px)" in tenant_src
    assert "max-height: 100vh" in tenant_src
    assert "overflow-y: auto" in tenant_src


@pytest.mark.skipif(
    not AITHERVEIL_OS_DIR.is_dir(),
    reason="sibling AitherVeil monorepo checkout not present on standalone CI runner",
)
def test_aitherveil_edge_clamping() -> None:
    popup_src = (AITHERVEIL_OS_DIR / "workspace-apps-popup.tsx").read_text(encoding="utf-8")
    assert "workspaceAppsPopupLayout" in popup_src
    assert "data-dock-edge" in popup_src
    assert "top-[3.75rem]" in popup_src and "bottom-[3.75rem]" in popup_src

    embed_src = (AITHERVEIL_OS_DIR / "taskbar-embed.tsx").read_text(encoding="utf-8")
    assert "resolveEmbedEdge" in embed_src
    assert "DockEdgeOverride edge={resolvedEdge}" in embed_src

    dock_src = (AITHERVEIL_OS_DIR / "dock.tsx").read_text(encoding="utf-8")
    assert "position === 'top' ? 'top-full right-0 mt-2'" in dock_src
    assert "data-dock-edge={position}" in dock_src
