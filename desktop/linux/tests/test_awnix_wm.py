"""Comprehensive tests for `awnix_wm` Window Manager Kernel and 5 core WM daemon integrations."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_window_classify as wc
import awnix_wm as wm


def _load_script(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _write_ext_manifest(home: Path, ext_id: str, data: Dict[str, Any]) -> Path:
    d = home / ".local" / "share" / "awnix" / "extensions" / ext_id
    d.mkdir(parents=True, exist_ok=True)
    p = d / "extension.json"
    p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return p


# ── Extension Registry Loading & Window Classification ──────────────────────


def test_load_extension_roles_maps_app_id_and_alt_classes_and_ignores_corrupt(tmp_path: Path):
    _write_ext_manifest(
        tmp_path,
        "capture-studio",
        {
            "schema": 1,
            "id": "capture-studio",
            "name": "Aither Capture Studio",
            "role": "app",
            "app_id": "chrome-127.0.0.1__capture-studio-Default",
            "alt_classes": ["com.aitherium.AwnixMediaViewer", "awnix-media-viewer"],
        },
    )
    _write_ext_manifest(
        tmp_path,
        "telemetry-hud",
        {
            "schema": 1,
            "id": "telemetry-hud",
            "name": "Telemetry HUD",
            "role": "hud",
            "app_id": "chrome-127.0.0.1__ext_telemetry-hud-Default",
        },
    )
    # Corrupt JSON manifest must be skipped without crashing
    bad_dir = tmp_path / ".local" / "share" / "awnix" / "extensions" / "broken"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "extension.json").write_text("{not valid json", encoding="utf-8")

    roles = wm.load_extension_roles(home=tmp_path)
    assert roles["chrome-127.0.0.1__capture-studio-default"]["id"] == "capture-studio"
    assert roles["com.aitherium.awnixmediaviewer"]["id"] == "capture-studio"
    assert roles["awnix-media-viewer"]["id"] == "capture-studio"
    assert roles["chrome-127.0.0.1__ext_telemetry-hud-default"]["role"] == "hud"


def test_classify_window_default_universal_unknown_app(tmp_path: Path):
    """DEFAULT-UNIVERSAL LAW: brand-new unknown apps are first-class without any allowlist."""
    for client in (
        {"address": "0x1", "class": "brand-new-unknown-2027", "title": "Untitled Project"},
        {"address": "0x2", "class": "chrome-127.0.0.1__ext_my-custom-tool-Default", "title": "My Tool"},
        {"address": "0x3", "class": "foot", "title": "Terminal"},
        {"address": "0x4", "class": "Desk", "title": "AitherShell — Terminal", "size": [1100, 720]},
    ):
        info = wm.classify_window(client, home=tmp_path)
        assert info == {
            "role": "app",
            "manageable": True,
            "stageable": True,
            "minimizable": True,
            "closable": True,
            "extension_id": None,
        }, f"Unexpected classification for {client}: {info}"


def test_classify_window_protected_chrome_panel_modal_pinned_and_stage_exempt(tmp_path: Path):
    # Panels
    for panel_client in (
        {"class": "chrome-127.0.0.1__embed_taskbar-Default", "title": "Aither Taskbar"},
        {"class": "chrome-127.0.0.1__copilot_sidepanel.html-Default", "title": "Copilot"},
        {"class": "awnix-stage", "title": "Stage Strip"},
        {"class": "chrome-127.0.0.1__custom-Default", "title": "Aither Taskbar"},
    ):
        info = wm.classify_window(panel_client, home=tmp_path)
        assert info["role"] == "panel"
        assert info["manageable"] is False
        assert info["stageable"] is False
        assert info["minimizable"] is False
        assert info["closable"] is False

    # Chrome overlays (Desk orb/fairy, OSD, radial)
    for chrome_client in (
        {"class": "Desk", "title": "Aither spirit", "floating": True, "size": [220, 260]},
        {"class": "Desk", "title": ""},
        {"class": "com.aitherium.awnix.osd.volume", "title": "OSD"},
        {"class": "awnix-radial", "title": "Radial"},
    ):
        info = wm.classify_window(chrome_client, home=tmp_path)
        assert info["role"] == "chrome"
        assert info["manageable"] is False
        assert info["minimizable"] is False
        assert info["closable"] is False

    # Modals / portals
    for modal_client in (
        {"class": "xdg-desktop-portal-gtk", "title": "Open File"},
        {"class": "chromium-browser", "title": "Save As", "modal": True},
        {"class": "zenity", "title": "Confirm"},
    ):
        info = wm.classify_window(modal_client, home=tmp_path)
        assert info["role"] == "modal"
        assert info["manageable"] is False
        assert info["stageable"] is False
        assert info["minimizable"] is False

    # Pinned window
    pinned_info = wm.classify_window({"class": "mpv", "title": "PiP", "pinned": True}, home=tmp_path)
    assert pinned_info["manageable"] is False
    assert pinned_info["stageable"] is False
    assert pinned_info["minimizable"] is False

    # Stage-exempt streaming app (manageable/minimizable/closable, just not stageable)
    stream_info = wm.classify_window({"class": "com.moonlight_stream.Moonlight", "title": "awbeam"}, home=tmp_path)
    assert stream_info == {
        "role": "app",
        "manageable": True,
        "stageable": False,
        "minimizable": True,
        "closable": True,
        "extension_id": None,
    }


def test_classify_window_extension_role_overrides(tmp_path: Path):
    _write_ext_manifest(
        tmp_path,
        "ext-app",
        {"schema": 1, "id": "ext-app", "role": "app", "app_id": "chrome-127.0.0.1__ext_app-Default"},
    )
    _write_ext_manifest(
        tmp_path,
        "ext-util",
        {"schema": 1, "id": "ext-util", "role": "utility", "app_id": "chrome-127.0.0.1__ext_util-Default"},
    )
    _write_ext_manifest(
        tmp_path,
        "ext-hud",
        {"schema": 1, "id": "ext-hud", "role": "hud", "app_id": "chrome-127.0.0.1__ext_hud-Default"},
    )
    _write_ext_manifest(
        tmp_path,
        "ext-panel",
        {"schema": 1, "id": "ext-panel", "role": "panel", "app_id": "chrome-127.0.0.1__ext_panel-Default"},
    )
    _write_ext_manifest(
        tmp_path,
        "ext-custom",
        {
            "schema": 1,
            "id": "ext-custom",
            "role": "utility",
            "app_id": "chrome-127.0.0.1__ext_custom-Default",
            "alt_classes": ["CustomAltClass"],
            "wm": {"stageable": True},
        },
    )

    assert wm.classify_window({"class": "chrome-127.0.0.1__ext_app-Default"}, home=tmp_path) == {
        "role": "app",
        "manageable": True,
        "stageable": True,
        "minimizable": True,
        "closable": True,
        "extension_id": "ext-app",
    }
    assert wm.classify_window({"class": "chrome-127.0.0.1__ext_util-Default"}, home=tmp_path) == {
        "role": "utility",
        "manageable": True,
        "stageable": False,
        "minimizable": True,
        "closable": True,
        "extension_id": "ext-util",
    }
    assert wm.classify_window({"class": "chrome-127.0.0.1__ext_hud-Default"}, home=tmp_path) == {
        "role": "hud",
        "manageable": False,
        "stageable": False,
        "minimizable": False,
        "closable": True,
        "extension_id": "ext-hud",
    }
    assert wm.classify_window({"class": "chrome-127.0.0.1__ext_panel-Default"}, home=tmp_path) == {
        "role": "panel",
        "manageable": False,
        "stageable": False,
        "minimizable": False,
        "closable": False,
        "extension_id": "ext-panel",
    }
    # alt_classes + explicit wm capability override
    assert wm.classify_window({"class": "CustomAltClass"}, home=tmp_path) == {
        "role": "utility",
        "manageable": True,
        "stageable": True,
        "minimizable": True,
        "closable": True,
        "extension_id": "ext-custom",
    }


def test_awnix_window_classify_preserves_signatures_and_interoperates():
    orb = {"class": "Desk", "title": "Aither spirit", "floating": True, "size": [200, 240]}
    term = {"class": "Desk", "title": "AitherShell — Terminal", "size": [1100, 700]}
    other = {"class": "chromium-browser", "title": "Docs"}

    assert wc.is_desk_chrome_window(orb) is True
    assert wc.is_desk_user_window(orb) is False
    assert wc.is_desk_chrome_window(term) is False
    assert wc.is_desk_user_window(term) is True
    assert wc.is_desk_chrome_window(other) is False
    assert wc.is_desk_user_window(other) is False
    assert wc.is_desk_chrome_window(cls_override="Desk", title_override="Aither spirit") is True
    assert wc.is_desk_user_window(cls_override="Desk", title_override="AitherShell — Terminal") is True
    assert wc.classify_window(other)["role"] == "app"


# ── Minimize Law (Hyprland 0.45+ No-Settiled-In-Special Invariant) ──────────


def test_minimize_window_never_dispatches_settiled_and_restores_orig_rect(tmp_path: Path):
    batches: List[List[str]] = []
    run_calls: List[List[str]] = []

    res = wm.minimize_window(
        "0xabc1",
        orig_rect=(19, 43, 1890, 1090),
        use_hotbar_ipc=True,
        home=tmp_path,
        _run_fn=lambda cmd, **_kw: (run_calls.append(list(cmd)) or mock.Mock(returncode=0)),
        _hypr_json_fn=lambda _args: [
            {"address": "0xabc1", "class": "brand-new-app", "workspace": {"id": -66, "name": "special:hotbar"}}
        ],
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert res["ok"] is True
    assert res["parked"] is True
    assert res["method"] == "hotbar"
    assert run_calls and "send-active" in run_calls[0] and "0xabc1" in run_calls[0]
    flat = [c for b in batches for c in b]
    assert not any("settiled" in c for c in flat), f"settiled must NEVER run in special:*: {flat}"
    assert "dispatch setprop address:0xabc1 alpha 1.00 lock" in flat
    assert "dispatch resizewindowpixel exact 1890 1090,address:0xabc1" in flat
    assert "dispatch movewindowpixel exact 19 43,address:0xabc1" in flat


def test_minimize_window_failsafe_moves_stuck_window_and_records_home(tmp_path: Path):
    batches: List[List[str]] = []

    res = wm.minimize_window(
        "0xstuck",
        orig_rect=(10, 40, 1280, 720),
        record_home=True,
        use_hotbar_ipc=True,
        home=tmp_path,
        _run_fn=lambda _cmd, **_kw: mock.Mock(returncode=1),
        _hypr_json_fn=lambda _args: [
            {
                "address": "0xstuck",
                "class": "unregistered-fresh-app",
                "title": "Fresh App",
                "workspace": {"id": 4, "name": "4"},
                "floating": False,
            }
        ],
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert res["ok"] is True
    assert res["failsafe_used"] is True
    flat = [c for b in batches for c in b]
    assert "dispatch movetoworkspacesilent special:hotbar,address:0xstuck" in flat
    assert not any("settiled" in c for c in flat)
    homes = wm.load_minimized_homes(home=tmp_path)
    assert homes["0xstuck"]["home_ws"] == 4


def test_minimize_window_refuses_protected_panel_or_chrome(tmp_path: Path):
    batches: List[List[str]] = []
    res = wm.minimize_window(
        "0xpanel",
        use_hotbar_ipc=False,
        home=tmp_path,
        _hypr_json_fn=lambda _args: [
            {"address": "0xpanel", "class": "chrome-127.0.0.1__embed_taskbar-Default", "workspace": {"id": 1, "name": "1"}}
        ],
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert res["ok"] is False
    assert res["parked"] is False
    assert batches == []


# ── Two-Phase Restore ───────────────────────────────────────────────────────


def test_restore_window_two_phase_in_tile_cascade_and_portal_modes(tmp_path: Path):
    wm.record_minimized_home("0xwin1", 3, "brand-new-app", "New App", home=tmp_path)

    # 1. Tile mode: Phase 1 moves + switches WS -> sleep(0.025) -> Phase 2 retiles + alpha + raise + focus
    events: List[Any] = []
    clients = [
        {
            "address": "0xwin1",
            "class": "brand-new-app",
            "title": "New App",
            "floating": True,
            "workspace": {"id": -66, "name": "special:hotbar"},
        }
    ]
    res_tile = wm.restore_window(
        "0xwin1",
        target_ws=None,
        retile_if_tile_mode=True,
        focus=True,
        home=tmp_path,
        clients=clients,
        active_ws=1,
        _hypr_batch_fn=lambda cmds: events.append(("batch", list(cmds))) or True,
        _sleep_fn=lambda s: events.append(("sleep", s)),
        _layout_mode_fn=lambda: "tile",
    )
    assert res_tile["ok"] is True
    assert res_tile["target_ws"] == 3
    assert res_tile["retiled"] is True
    assert len(events) == 3
    assert events[0] == (
        "batch",
        ["dispatch movetoworkspacesilent 3,address:0xwin1", "dispatch workspace 3"],
    )
    assert events[1] == ("sleep", 0.025)
    assert events[2] == (
        "batch",
        [
            "dispatch settiled address:0xwin1",
            "dispatch setprop address:0xwin1 alpha 1.00 lock",
            "dispatch alterzorder top,address:0xwin1",
            "dispatch focuswindow address:0xwin1",
        ],
    )
    # Minimized home entry was released
    assert "0xwin1" not in wm.load_minimized_homes(home=tmp_path)

    # 2. Cascade mode: NO settiled in Phase 2
    events.clear()
    res_casc = wm.restore_window(
        "0xwin1",
        target_ws=2,
        retile_if_tile_mode=True,
        focus=True,
        home=tmp_path,
        clients=clients,
        active_ws=2,
        _hypr_batch_fn=lambda cmds: events.append(("batch", list(cmds))) or True,
        _sleep_fn=lambda s: events.append(("sleep", s)),
        _layout_mode_fn=lambda: "cascade",
    )
    assert res_casc["retiled"] is False
    assert not any("settiled" in c for c in events[2][1])

    # 3. Portal/modal window: NEVER settiled even in tile mode
    events.clear()
    portal_clients = [
        {
            "address": "0xportal",
            "class": "xdg-desktop-portal-gtk",
            "title": "Open File",
            "floating": True,
            "workspace": {"id": -66, "name": "special:hotbar"},
        }
    ]
    res_portal = wm.restore_window(
        "0xportal",
        target_ws=2,
        retile_if_tile_mode=True,
        focus=True,
        home=tmp_path,
        clients=portal_clients,
        active_ws=2,
        _hypr_batch_fn=lambda cmds: events.append(("batch", list(cmds))) or True,
        _sleep_fn=lambda s: events.append(("sleep", s)),
        _layout_mode_fn=lambda: "tile",
    )
    assert res_portal["retiled"] is False
    assert not any("settiled" in c for c in events[2][1])


# ── Chrome-Protected Close & Focus/Raise ────────────────────────────────────


def test_close_window_protects_chrome_and_panels_and_closes_apps(tmp_path: Path):
    _write_ext_manifest(
        tmp_path,
        "dock-rail",
        {"schema": 1, "id": "dock-rail", "role": "panel", "app_id": "chrome-127.0.0.1__ext_dock-rail-Default"},
    )
    batches: List[List[str]] = []

    # Taskbar panel refused
    r_bar = wm.close_window(
        "0xbar",
        home=tmp_path,
        client={"address": "0xbar", "class": "chrome-127.0.0.1__embed_taskbar-Default", "title": "Aither Taskbar"},
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert r_bar["ok"] is False and r_bar["closed"] is False and r_bar["role"] == "panel"

    # Extension panel refused
    r_ext_panel = wm.close_window(
        "0xrail",
        home=tmp_path,
        client={"address": "0xrail", "class": "chrome-127.0.0.1__ext_dock-rail-Default", "title": "Rail"},
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert r_ext_panel["ok"] is False and r_ext_panel["closed"] is False and r_ext_panel["extension_id"] == "dock-rail"

    # Desk orb chrome refused unless force_allow_chrome=True
    r_orb = wm.close_window(
        "0xorb",
        home=tmp_path,
        client={"address": "0xorb", "class": "Desk", "title": "Aither spirit", "floating": True, "size": [200, 220]},
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert r_orb["ok"] is False and r_orb["closed"] is False
    assert batches == []

    r_orb_force = wm.close_window(
        "0xorb",
        force_allow_chrome=True,
        home=tmp_path,
        client={"address": "0xorb", "class": "Desk", "title": "Aither spirit", "floating": True, "size": [200, 220]},
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert r_orb_force["ok"] is True and r_orb_force["closed"] is True
    assert batches[-1] == ["dispatch closewindow address:0xorb"]

    # Brand-new unknown app closes cleanly
    r_app = wm.close_window(
        "0xapp",
        home=tmp_path,
        client={"address": "0xapp", "class": "brand-new-studio-app", "title": "Studio"},
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert r_app["ok"] is True and r_app["closed"] is True
    assert batches[-1] == ["dispatch closewindow address:0xapp"]


def test_focus_or_raise_restores_special_and_preserves_open_portals(tmp_path: Path):
    batches: List[List[str]] = []
    clients = [
        {"address": "0xdocked", "class": "foot", "floating": True, "workspace": {"id": -66, "name": "special:hotbar"}},
        {"address": "0xapp", "class": "antigravity", "floating": False, "workspace": {"id": 2, "name": "2"}},
        {"address": "0xmodal", "class": "xdg-desktop-portal-gtk", "floating": True, "workspace": {"id": 2, "name": "2"}},
    ]

    r_sp = wm.focus_or_raise(
        "0xdocked",
        move_to_active_ws=True,
        home=tmp_path,
        clients=clients,
        active_ws=2,
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
        _sleep_fn=lambda _s: None,
        _layout_mode_fn=lambda: "tile",
    )
    assert r_sp["ok"] is True and r_sp["restored_from_special"] is True
    assert "dispatch movetoworkspacesilent 2,address:0xdocked" in batches[0]
    assert "dispatch settiled address:0xdocked" in batches[1]

    batches.clear()
    r_reg = wm.focus_or_raise(
        "0xapp",
        home=tmp_path,
        clients=clients,
        active_ws=2,
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
    )
    assert r_reg["ok"] is True and r_reg["restored_from_special"] is False
    # Portal stays raised ABOVE focused app
    flat = batches[0]
    assert flat.index("dispatch alterzorder top,address:0xmodal") > flat.index("dispatch alterzorder top,address:0xapp")


def test_work_area_and_ipc_helpers(monkeypatch):
    mons = [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]
    assert wm.work_area(mons, include_strip=False) == (8, 40, 1904, 1092)
    wa_strip = wm.work_area(mons, include_strip=True)
    assert wa_strip[0] >= 226 and wa_strip[2] < 1904
    assert wm.work_area(mons, zen=True, top_bar_h=32) == (0, 32, 1920, 1168)

    # hypr_json + list_clients + hypr_batch fallback paths
    monkeypatch.setattr(wm, "hypr_socket", lambda payload, timeout=0.8: '[{"address":"0x9","class":"foot"}]' if payload == "j/clients" else "ok")
    assert wm.list_clients() == [{"address": "0x9", "class": "foot"}]
    assert wm.hypr_batch(["dispatch focuswindow address:0x9"]) is True
    assert isinstance(wm.hypr_env(), dict)


# ── Core 5 Daemon Integration Checks ────────────────────────────────────────


def test_five_core_daemons_use_awnix_wm_and_honor_extension_roles(tmp_path: Path, monkeypatch):
    _write_ext_manifest(
        tmp_path,
        "custom-hud",
        {"schema": 1, "id": "custom-hud", "role": "hud", "app_id": "chrome-127.0.0.1__ext_custom-hud-Default"},
    )
    _write_ext_manifest(
        tmp_path,
        "custom-app",
        {"schema": 1, "id": "custom-app", "role": "app", "app_id": "chrome-127.0.0.1__ext_custom-app-Default"},
    )
    monkeypatch.setenv("HOME", str(tmp_path))

    hud_win = {"address": "0xh1", "class": "chrome-127.0.0.1__ext_custom-hud-Default", "title": "HUD", "mapped": True, "workspace": {"id": 2, "name": "2"}}
    app_win = {"address": "0xa1", "class": "chrome-127.0.0.1__ext_custom-app-Default", "title": "App", "mapped": True, "workspace": {"id": 2, "name": "2"}}
    unknown_win = {"address": "0xu1", "class": "brand-new-2027-window", "title": "Fresh", "mapped": True, "workspace": {"id": 2, "name": "2"}}
    special_win = {"address": "0xs1", "class": "foot", "title": "Docked", "mapped": True, "floating": True, "workspace": {"id": -66, "name": "special:hotbar"}}

    # 1. awnix-stage
    stage = _load_script("awnix_stage_wm_test", "awnix-stage")
    assert stage._awnix_wm is not None
    assert stage.is_stageable_window(hud_win) is False
    assert stage.is_stageable_window(app_win) is True
    assert stage.is_stageable_window(unknown_win) is True

    # 2. awnix-gestures
    gest = _load_script("awnix_gestures_wm_test", "awnix-gestures")
    assert gest._awnix_wm is not None
    assert gest._is_pinch_ignored_client(hud_win) is True
    assert gest._is_pinch_ignored_client(app_win) is False
    assert gest._is_pinch_ignored_client(unknown_win) is False

    # 3. awnix-mmo-hotbar
    hb = _load_script("awnix_hotbar_wm_test", "awnix-mmo-hotbar")
    assert hb._awnix_wm is not None
    assert hb._is_ignored_shell_client(hud_win) is True
    assert hb._is_ignored_shell_client(app_win) is False
    assert hb._is_ignored_shell_client(unknown_win) is False

    # 4. awnix-layout-mode skips special:* windows during apply_tile & honors classify_window
    lm = _load_script("awnix_layout_wm_test", "awnix-layout-mode")
    assert lm._awnix_wm is not None
    assert lm._is_user_win(hud_win, 2) is False
    assert lm._is_user_win(app_win, 2) is True
    assert lm._is_user_win(unknown_win, 2) is True
    assert lm._is_user_win(special_win, -66) is False

    tile_batches: List[List[str]] = []
    monkeypatch.setattr(lm, "hypr_json", lambda cmd: {"id": 2} if cmd == ["activeworkspace"] else ([{**unknown_win, "floating": True}, special_win] if cmd == ["clients"] else []))
    monkeypatch.setattr(lm, "hypr_batch", lambda cmds: tile_batches.append(list(cmds)))
    monkeypatch.setattr(lm, "_stage_ipc", lambda *_a, **_kw: None)
    monkeypatch.setattr(lm, "_touch_self", lambda: None)
    lm.apply_tile()
    flat_tile = [c for b in tile_batches for c in b]
    assert "dispatch settiled address:0xu1" in flat_tile
    assert not any("0xs1" in c for c in flat_tile), f"special:hotbar window must NEVER be retiled: {flat_tile}"

    # 5. awnix-window-strip ignores extension HUDs and includes unknown/custom apps
    ws = _load_script("awnix_strip_wm_test", "awnix-window-strip")
    assert ws._awnix_wm is not None
    wins = ws._sorted_windows(active_ws=2, scope_active_ws=True, clients=[hud_win, app_win, unknown_win], homes={})
    addrs = [w["address"] for w in wins]
    assert "0xh1" not in addrs
    assert "0xa1" in addrs and "0xu1" in addrs
