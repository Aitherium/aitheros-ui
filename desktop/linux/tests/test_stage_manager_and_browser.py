"""Unit tests for Stage Manager Y-bounds and layout-aware Browser focus."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path


def _load(name: str):
    p = Path(__file__).resolve().parent.parent / name
    spec = importlib.util.spec_from_loader(
        name.replace("-", "_"), importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(p))
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_open_browser_respects_stage_manager_vs_tile():
    ob = _load("awnix-open-browser")
    win = {"address": "0xabc", "class": "chromium-browser", "floating": True, "workspace": {"id": 2, "name": "2"}}

    # In cascade / stage mode, NEVER emit settiled!
    cmds_cascade = ob.build_focus_batch_cmds(win, active_ws=1, layout_mode="cascade")
    assert not any("settiled" in c for c in cmds_cascade)
    assert "dispatch workspace 2" in cmds_cascade
    assert "dispatch focuswindow address:0xabc" in cmds_cascade

    cmds_stage = ob.build_focus_batch_cmds(win, active_ws=1, layout_mode="stage")
    assert not any("settiled" in c for c in cmds_stage)

    # In tile mode, untile floating browser cleanly
    cmds_tile = ob.build_focus_batch_cmds(win, active_ws=1, layout_mode="tile")
    assert "dispatch settiled address:0xabc" in cmds_tile


def test_stage_manager_cascade_bounds_avoid_waybar_and_hotbar(monkeypatch):
    lm = _load("awnix-layout-mode")
    captured: list[str] = []

    def fake_hypr_json(cmd):
        if cmd == ["monitors"]:
            return [{"focused": True, "width": 1920, "height": 1200, "scale": 1.0, "reserved": [8, 60, 0, 56]}]
        if cmd == ["activeworkspace"]:
            return {"id": 2}
        if cmd == ["activewindow"]:
            return {"address": "0x2", "class": "chromium-browser"}
        if cmd == ["clients"]:
            return [
                {"address": "0x1", "class": "antigravity", "mapped": True, "workspace": {"id": 2}, "focusHistoryID": 1},
                {"address": "0x2", "class": "chromium-browser", "mapped": True, "workspace": {"id": 2}, "focusHistoryID": 0},
            ]
        return []

    monkeypatch.setattr(lm, "_stage_ipc", lambda *_a, **_k: None)
    monkeypatch.setattr(lm, "hypr_json", fake_hypr_json)
    monkeypatch.setattr(lm, "hypr_batch", lambda cmds: captured.extend(cmds))

    n = lm.apply_cascade(focus_addr="0x2")
    assert n == 2
    moves = [c for c in captured if c.startswith("dispatch movewindowpixel exact ")]
    resizes = [c for c in captured if c.startswith("dispatch resizewindowpixel exact ")]
    assert len(moves) == 2 and len(resizes) == 2

    for mv, rs in zip(moves, resizes):
        _, _, _, x_s, y_rest = mv.split(" ", 4)
        y = int(y_rest.split(",", 1)[0])
        _, _, _, w_s, h_rest = rs.split(" ", 4)
        h = int(h_rest.split(",", 1)[0])
        assert y >= 76, f"window clipped under top Waybars: y={y}"
        assert y + h <= 1200 - 68, f"window overlaps bottom MMO hotbar: y+h={y + h}"


def test_clamp_stacked_positions_fixes_electron_min_size_drift(monkeypatch):
    mod = _load("awnix-layout-mode")
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        mod,
        "hypr_json",
        lambda args: [
            {"address": "0x2", "at": [-14, 3], "size": [532, 442]},
        ],
    )
    fixups = []
    monkeypatch.setattr(mod, "hypr_batch", lambda cmds: fixups.extend(cmds))

    mod._clamp_stacked_positions({"0x2": (22, 76)}, wx=8, wy=76, ww=1904, wh=1056)
    assert fixups == ["dispatch movewindowpixel exact 22 76,address:0x2"]


def test_open_browser_launches_aitherbrowser_with_awcopilot_and_default_profile(tmp_path: Path):
    ob = _load("awnix-open-browser")
    ext_dir = tmp_path / ".local/share/awconnect-awnix"
    ext_dir.mkdir(parents=True)
    (ext_dir / "manifest.json").write_text('{"name":"awcopilot"}', encoding="utf-8")

    cmd = ob.build_browser_launch_cmd(["--new-window"], exe="chromium-browser", home=tmp_path, env={})
    assert cmd[0] == "chromium-browser"
    assert "--ozone-platform=wayland" in cmd
    assert "--force-dark-mode" in cmd
    assert "--profile-directory=Default" in cmd
    assert f"--load-extension={ext_dir}" in cmd
    assert "--new-window" in cmd

    # Explicit non-Chromium browser bypasses Chromium-specific flags
    custom_cmd = ob.build_browser_launch_cmd(
        ["--new-window", "https://example.com"], exe="chuzz-gui", home=tmp_path, env={}
    )
    assert custom_cmd == ["chuzz-gui", "https://example.com"]
    assert ob.build_browser_launch_cmd(
        ["--new-tab", "chrome://newtab"], exe="/home/wzns/.local/bin/chuzz-gui", home=tmp_path, env={}
    ) == ["/home/wzns/.local/bin/chuzz-gui"]


def test_find_normal_browser_window_matches_chuzz_empty_wayland_class():
    ob = _load("awnix-open-browser")
    clients = [
        {"address": "0x1", "class": "chromium-browser", "title": "Chromium", "mapped": True, "focusHistoryID": 0},
        {"address": "0x2", "class": "", "title": "Chuzz", "mapped": True, "focusHistoryID": 1},
    ]
    assert ob.find_normal_browser_window(clients, exe="chromium-browser")["address"] == "0x1"
    assert ob.find_normal_browser_window(clients, exe="/home/wzns/.local/bin/chuzz-gui")["address"] == "0x2"



