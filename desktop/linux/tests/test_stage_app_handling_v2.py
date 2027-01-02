"""Regression suite for Stage Manager non-absorption, 1-click placement, Show All, and unified app switching (#573)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str) -> Any:
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_stage_config_schema_v2_to_v3_migration_disables_auto_park_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st = _load("awnix_stage_v3_mig_mod", "awnix-stage")
    monkeypatch.delenv("AWKIT_UNIFIED_SHELL", raising=False)

    fake_home = tmp_path / "home"
    cfg_dir = fake_home / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    desk = cfg_dir / "desktop.json"
    desk.write_text(json.dumps({"top_bar_mode": "single", "layout_mode": "zen", "ui_shell": "aitheros"}), encoding="utf-8")
    stage_cfg = cfg_dir / "stage-manager.json"
    monkeypatch.setattr(st, "STAGE_CFG_FILE", stage_cfg)

    # 1. Fresh install defaults to schema=3, autohide=True, auto_park_on_open=False
    fresh = st.load_stage_config(stage_cfg, desktop_cfg=desk, home=fake_home)
    assert fresh["schema"] == 3
    assert fresh["autohide"] is True
    assert fresh["auto_park_on_open"] is False
    assert not stage_cfg.exists()

    # 2. Existing schema=2 config (with legacy auto_park_on_open=True and user-chosen autohide=False)
    #    migrates auto_park_on_open -> False ONCE while preserving user's v2 autohide=False!
    stage_cfg.write_text(
        json.dumps({"schema": 2, "autohide": False, "auto_park_on_open": True, "strip_width": 216}),
        encoding="utf-8",
    )
    st._invalidate_json_cache(stage_cfg)
    mig_v2 = st.load_stage_config(stage_cfg, desktop_cfg=desk, home=fake_home)
    assert mig_v2["schema"] == 3
    assert mig_v2["autohide"] is False, "v2 -> v3 migration must preserve explicit v2 autohide opt-in"
    assert mig_v2["auto_park_on_open"] is False
    assert mig_v2["strip_width"] == 216
    persisted = json.loads(stage_cfg.read_text(encoding="utf-8"))
    assert persisted["schema"] == 3 and persisted["auto_park_on_open"] is False and persisted["autohide"] is False

    # 3. Later explicit opt-in to auto_park_on_open=True under schema >= 3 is NEVER overwritten
    mig_v2["auto_park_on_open"] = True
    st.save_stage_config(mig_v2, cfg_path=stage_cfg)
    reloaded = st.load_stage_config(stage_cfg, desktop_cfg=desk, home=fake_home)
    assert reloaded["schema"] == 3 and reloaded["auto_park_on_open"] is True


def test_enforce_stage_on_focus_never_absorbs_overlapping_or_tiled_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st = _load("awnix_stage_no_absorb_mod", "awnix-stage")
    staged_calls: List[Dict[str, Any]] = []
    placed_calls: List[Dict[str, Any]] = []
    dispatched: List[str] = []

    clients = [
        {"address": "0x1", "class": "antigravity", "title": "AGY", "mapped": True, "floating": False, "workspace": {"id": 2, "name": "2"}, "at": [8, 40], "size": [1904, 1092]},
        {"address": "0x2", "class": "foot", "title": "Terminal", "mapped": True, "floating": True, "workspace": {"id": 2, "name": "2"}, "at": [100, 100], "size": [1200, 800]},
        {"address": "0x3", "class": "chromium-browser", "title": "Browser", "mapped": True, "floating": True, "workspace": {"id": 2, "name": "2"}, "at": [120, 120], "size": [1200, 800]},
        {"address": "0xstg", "class": "artcraft", "title": "ArtCraft", "mapped": True, "floating": True, "workspace": {"id": -82, "name": "special:stage-2"}, "at": [8, 40], "size": [1200, 800]},
    ]
    monkeypatch.setattr(st, "effective_stage_mode", lambda: "cascade")
    monkeypatch.setattr(st, "load_stage_config", lambda: {"autohide": True, "auto_park_on_open": False, "strip_width": 208})
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 2} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    monkeypatch.setattr(st, "stage_workspace", lambda *a, **k: staged_calls.append({"a": a, "k": k}) or {"ok": True})
    monkeypatch.setattr(st, "place_window_on_workspace", lambda addr, slot="here", target_ws=None: placed_calls.append({"addr": addr, "slot": slot, "ws": target_ws}) or {"ok": True})

    # Focusing any visible window (even with 3 overlapping/tiled windows) MUST NOT park others
    st.enforce_stage_on_focus("0x2")
    assert staged_calls == []
    assert "dispatch alterzorder top,address:0x2" in dispatched
    assert "dispatch focuswindow address:0x2" in dispatched

    # Focusing a parked window in special:stage-2 rescues it via place_window_on_workspace (non-absorbing!)
    st.enforce_stage_on_focus("0xstg")
    assert staged_calls == []
    assert placed_calls == [{"addr": "0xstg", "slot": "here", "ws": 2}]


def test_place_window_on_workspace_left_right_here_in_tile_and_stage_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st = _load("awnix_stage_place_mod", "awnix-stage")
    lm_file = tmp_path / "layout-mode.json"
    lm_file.write_text(json.dumps({"mode": "tile", "manual": True}), encoding="utf-8")
    monkeypatch.setattr(st, "STATE_FILE", lm_file)
    monkeypatch.setattr(st, "STAGE_MANIFEST_FILE", tmp_path / "manifest.json")
    monkeypatch.setattr(st, "EXPLICIT_PARKS_FILE", tmp_path / "explicit.json")
    monkeypatch.setattr(st, "STAMP_FILE", tmp_path / "stamp")
    monkeypatch.setattr(st, "_osd", lambda *a, **k: None)
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda: None)
    monkeypatch.setattr(st, "time", type("T", (), {"sleep": staticmethod(lambda _s: None), "time": staticmethod(lambda: 100.0), "monotonic": staticmethod(lambda: 100.0)})())
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))

    clients = [
        {"address": "0xact", "class": "antigravity", "title": "Antigravity", "mapped": True, "floating": False, "workspace": {"id": 3, "name": "3"}, "at": [8, 40], "size": [1904, 1092]},
        {"address": "0xmin", "class": "foot", "title": "AitherShell", "mapped": True, "floating": True, "workspace": {"id": -98, "name": "special:minimized"}, "at": [8, 40], "size": [900, 700]},
        {"address": "0xstg", "class": "artcraft", "title": "ArtCraft", "mapped": True, "floating": True, "workspace": {"id": -83, "name": "special:stage-3"}, "at": [8, 40], "size": [900, 700]},
    ]
    batches: List[List[str]] = []

    def fake_hypr_json(cmd: List[str]) -> Any:
        if cmd == ["activeworkspace"]:
            return {"id": 3}
        if cmd == ["activewindow"]:
            return {"address": "0xact"}
        if cmd == ["clients"]:
            return clients
        return []

    monkeypatch.setattr(st, "hypr_json", fake_hypr_json)
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(st, "effective_stage_mode", lambda: "tile")

    # 1. Place minimized window LEFT (50%) in Tile mode -> rescues from special:minimized, snaps 50/50 side-by-side, NEVER flips Tile -> cascade!
    res_l = st.place_window_on_workspace("0xmin", slot="left")
    assert res_l["ok"] is True and res_l["slot"] == "left" and res_l["workspace"] == 3
    flat_l = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent 3,address:0xmin" in flat_l
    assert "dispatch setprop address:0xmin alpha 1.00 lock" in flat_l
    assert any("movewindowpixel exact 8 40,address:0xmin" in c for c in flat_l)
    assert any("movewindowpixel exact " in c and ",address:0xact" in c for c in flat_l)
    assert not any("special:stage-" in c for c in flat_l), "Place left must NEVER absorb active window"
    assert json.loads(lm_file.read_text(encoding="utf-8"))["mode"] == "tile", "Tile mode must NEVER silently flip to cascade"

    # 2. Place staged window HERE in Tile mode -> rescues & settiled without absorption
    batches.clear()
    res_h = st.place_window_on_workspace("0xstg", slot="here")
    assert res_h["ok"] is True
    flat_h = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent 3,address:0xstg" in flat_h
    assert "dispatch settiled address:0xstg" in flat_h
    assert "dispatch focuswindow address:0xstg" in flat_h
    assert not any("special:stage-" in c for c in flat_h)

    # 3. Place staged window RIGHT in Stage (cascade) mode -> 50/50 side-by-side with 0xact, ZERO absorption
    batches.clear()
    monkeypatch.setattr(st, "effective_stage_mode", lambda: "cascade")
    res_r = st.place_window_on_workspace("0xstg", slot="right")
    assert res_r["ok"] is True and res_r["slot"] == "right"
    flat_r = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent 3,address:0xstg" in flat_r
    assert any("movewindowpixel exact 8 40,address:0xact" in c for c in flat_r)
    assert any("movewindowpixel exact " in c and ",address:0xstg" in c for c in flat_r)
    assert not any("special:stage-" in c for c in flat_r)


def test_restore_workspace_all_brings_back_staged_and_minimized_apps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st = _load("awnix_stage_restore_all_mod", "awnix-stage")
    monkeypatch.setattr(st, "STAGE_MANIFEST_FILE", tmp_path / "manifest.json")
    monkeypatch.setattr(st, "EXPLICIT_PARKS_FILE", tmp_path / "explicit.json")
    monkeypatch.setattr(st, "STAMP_FILE", tmp_path / "stamp")
    monkeypatch.setattr(st, "_osd", lambda *a, **k: None)
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda: None)
    monkeypatch.setattr(st, "effective_stage_mode", lambda: "cascade")
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "collect_workspace_minimized_state", lambda ws, cls: [c for c in cls if str(c["address"]) == "0xmin"])
    monkeypatch.setattr(st, "time", type("T", (), {"sleep": staticmethod(lambda _s: None), "time": staticmethod(lambda: 100.0), "monotonic": staticmethod(lambda: 100.0)})())

    clients = [
        {"address": "0xact", "class": "antigravity", "title": "AGY", "mapped": True, "floating": True, "workspace": {"id": 5, "name": "5"}, "at": [8, 40], "size": [1904, 1092]},
        {"address": "0xstg", "class": "foot", "title": "Shell", "mapped": True, "floating": True, "workspace": {"id": -85, "name": "special:stage-5"}, "at": [8, 40], "size": [900, 700]},
        {"address": "0xmin", "class": "artcraft", "title": "ArtCraft", "mapped": True, "floating": True, "workspace": {"id": -98, "name": "special:minimized"}, "at": [8, 40], "size": [900, 700]},
    ]
    batches: List[List[str]] = []
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 5} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: batches.append(list(cmds)))

    res = st.restore_workspace_all(ws_id=5)
    assert res["ok"] is True and res["restored"] == 2
    assert set(res["addresses"]) == {"0xstg", "0xmin"}
    flat = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent 5,address:0xstg" in flat
    assert "dispatch movetoworkspacesilent 5,address:0xmin" in flat
    assert "dispatch settiled address:0xact" in flat
    assert "dispatch settiled address:0xstg" in flat
    assert "dispatch settiled address:0xmin" in flat


def test_switch_app_cycles_across_active_staged_and_minimized_without_absorbing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    st = _load("awnix_stage_switch_mod", "awnix-stage")
    st._STAGE_CYCLE_RINGS.clear()
    monkeypatch.setattr(st, "STAGE_RING_FILE", tmp_path / "ring.json")
    monkeypatch.setattr(st, "_osd", lambda *a, **k: None)
    monkeypatch.setattr(st, "effective_stage_mode", lambda: "cascade")
    monkeypatch.setattr(st, "load_stage_config", lambda: {"autohide": True, "auto_park_on_open": False, "strip_width": 208})
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "collect_workspace_minimized_state", lambda ws, cls: [c for c in cls if str(c["address"]) == "0xmin"])

    clients = [
        {"address": "0xact", "class": "antigravity", "title": "AGY", "mapped": True, "floating": True, "workspace": {"id": 1, "name": "1"}, "at": [8, 40], "size": [900, 900]},
        {"address": "0xstg", "class": "foot", "title": "Shell", "mapped": True, "floating": True, "workspace": {"id": -81, "name": "special:stage-1"}, "at": [8, 40], "size": [900, 900]},
        {"address": "0xmin", "class": "artcraft", "title": "ArtCraft", "mapped": True, "floating": True, "workspace": {"id": -98, "name": "special:minimized"}, "at": [8, 40], "size": [900, 900]},
    ]
    cur_foc = {"addr": "0xact"}
    placed: List[Dict[str, Any]] = []
    staged: List[Any] = []
    dispatched: List[str] = []

    monkeypatch.setattr(
        st,
        "hypr_json",
        lambda cmd: {"id": 1} if cmd == ["activeworkspace"] else ({"address": cur_foc["addr"]} if cmd == ["activewindow"] else clients),
    )
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    monkeypatch.setattr(st, "stage_workspace", lambda *a, **k: staged.append((a, k)) or {"ok": True})
    monkeypatch.setattr(
        st,
        "place_window_on_workspace",
        lambda addr, slot="here", target_ws=None: placed.append({"addr": addr, "slot": slot, "ws": target_ws}) or {"ok": True},
    )

    # 1. Forward from 0xact -> rescues staged 0xstg via place_window_on_workspace (zero absorption!)
    r1 = st.switch_app(1)
    assert r1["ok"] is True and r1["address"] == "0xstg" and r1["state"] == "staged"
    assert r1["ring"] == ["0xact", "0xstg", "0xmin"]
    assert staged == []
    assert placed[-1] == {"addr": "0xstg", "slot": "here", "ws": 1}

    # 2. Forward from 0xstg -> rescues minimized 0xmin via place_window_on_workspace
    cur_foc["addr"] = "0xstg"
    r2 = st.switch_app(1)
    assert r2["ok"] is True and r2["address"] == "0xmin" and r2["state"] == "minimized"
    assert placed[-1] == {"addr": "0xmin", "slot": "here", "ws": 1}

    # 3. Forward from 0xmin -> wraps cleanly back to active 0xact via raise/focus
    cur_foc["addr"] = "0xmin"
    r3 = st.switch_app(1)
    assert r3["ok"] is True and r3["address"] == "0xact" and r3["state"] == "active"
    assert "dispatch focuswindow address:0xact" in dispatched
    assert staged == []

    # 4. Reverse (-1) from 0xact -> jumps cleanly back to 0xmin
    cur_foc["addr"] = "0xact"
    r4 = st.switch_app(-1)
    assert r4["ok"] is True and r4["address"] == "0xmin" and r4["direction"] == -1


def test_user_conf_scrubber_and_stage_ui_placement_contracts() -> None:
    conf_txt = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "bind = SUPER, Tab, exec, $HOME/.local/bin/awnix-stage switch next" in conf_txt
    assert "bind = SUPER SHIFT, Tab, exec, $HOME/.local/bin/awnix-stage switch prev" in conf_txt
    assert "bind = ALT, Tab, exec, $HOME/.local/bin/awnix-stage switch next" in conf_txt
    assert "bind = SUPER, Tab, cyclenext" not in conf_txt
    m = re.search(r"# BEGIN AWNIX GESTURES(.*?)# END AWNIX GESTURES", conf_txt, flags=re.S)
    assert m is not None
    assert "workspace_swipe_distance = 180" in m.group(1)
    assert "workspace_swipe_min_speed_to_force = 8" in m.group(1)
    assert "workspace_swipe_cancel_ratio = 0.20" in m.group(1)

    stage_src = (LINUX_DIR / "awnix-stage").read_text(encoding="utf-8")
    for token in (
        'if cmd == "place":',
        'if cmd == "restore-all":',
        'if cmd == "switch":',
        'label="◧ Left"',
        'label="◨ Right"',
        '⊞ Place',
        '⊞ Show All',
    ):
        assert token in stage_src, f"Missing {token!r} in awnix-stage"

    scrubber_src = (LINUX_DIR / "awnix-desktop-scrubber").read_text(encoding="utf-8")
    for token in (
        'label="⊞ Show All"',
        'label="⤢"',
        'label="◧"',
        'label="◨"',
        '"cmd": "place"',
        '"cmd": "restore-all", "ws": wid',
        'plan_show_all_targets(',
        'build_fullscreen_window_cmds(',
    ):
        assert token in scrubber_src, f"Missing {token!r} in awnix-desktop-scrubber"


def test_scrubber_show_all_targets_cross_desktop_and_shelved_never_noops() -> None:
    """Mission Overview `⊞ Show All` must target explicit off-desktop workspaces & Shelved
    windows when the active desktop has 0 hidden apps (never silently no-op on active ws!)."""
    sc = _load("awnix_scrubber_show_all_mod", "awnix-desktop-scrubber")

    # 1. Active desktop (D2) has 0 hidden apps; D1 has 2 staged/minimized apps -> targets ws_ids=[1] with explicit D1 label
    cards_off = [
        {"kind": "workspace", "id": 1, "active": False, "staged_count": 1, "minimized_count": 1, "count": 2},
        {"kind": "workspace", "id": 2, "active": True, "staged_count": 0, "minimized_count": 0, "count": 1},
    ]
    p_off = sc.plan_show_all_targets(cards_off, active_ws_id=2)
    assert p_off["count"] == 2
    assert p_off["ws_ids"] == [1]
    assert p_off["include_shelved"] is False
    assert "D1" in p_off["label"] and "(2)" in p_off["label"]

    # 2. Active desktop (D2) HAS hidden apps -> targets active desktop [2] cleanly
    cards_cur = [
        {"kind": "workspace", "id": 1, "active": False, "staged_count": 2, "minimized_count": 0, "count": 2},
        {"kind": "workspace", "id": 2, "active": True, "staged_count": 1, "minimized_count": 1, "count": 3},
    ]
    p_cur = sc.plan_show_all_targets(cards_cur, active_ws_id=2)
    assert p_cur["count"] == 2
    assert p_cur["ws_ids"] == [2]
    assert p_cur["include_shelved"] is False
    assert p_cur["label"] == "⊞ Show All (2)"

    # 3. Multiple off-desktop workspaces + Shelved card -> targets ALL of them + include_shelved=True
    cards_multi = [
        {"kind": "workspace", "id": 1, "active": False, "staged_count": 1, "minimized_count": 0, "count": 1},
        {"kind": "workspace", "id": 2, "active": True, "staged_count": 0, "minimized_count": 0, "count": 1},
        {"kind": "workspace", "id": 4, "active": False, "staged_count": 0, "minimized_count": 2, "count": 2},
        {"kind": "stage", "id": -99, "active": False, "staged_count": 1, "minimized_count": 1, "count": 1},
    ]
    p_multi = sc.plan_show_all_targets(cards_multi, active_ws_id=2)
    assert p_multi["count"] == 4
    assert p_multi["ws_ids"] == [1, 4]
    assert p_multi["include_shelved"] is True

    # 4. Zero hidden apps anywhere -> hidden button (count=0, empty targets)
    p_none = sc.plan_show_all_targets(
        [{"kind": "workspace", "id": 2, "active": True, "staged_count": 0, "minimized_count": 0, "count": 1}],
        active_ws_id=2,
    )
    assert p_none["count"] == 0 and p_none["ws_ids"] == [] and p_none["include_shelved"] is False
