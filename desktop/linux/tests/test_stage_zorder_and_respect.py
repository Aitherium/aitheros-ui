"""TDD regression tests for Stage Manager enforcement, portal z-order, awbeam/tiled focus, and off-screen clamping."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any, Dict, List

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_auto_raise_never_buries_open_portal_dialog_and_raises_clicked_portal(monkeypatch):
    st = _load("awnix_stage_portal_z_mod", "awnix-stage")
    dispatched: List[str] = []
    clients = [
        {
            "address": "0xagy",
            "class": "antigravity",
            "title": "Critiquing Perplexity Hydra RL Blog",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [1050, 760],
            "size": [1020, 620],
        },
        {
            "address": "0xpicker",
            "class": "xdg-desktop-portal-gtk",
            "title": "Open Files",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [4, 24],
            "size": [920, 600],
        },
    ]

    monkeypatch.setattr(st, "load_layout_mode", lambda: "tile")
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 4} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))

    # 1. Focusing parent Antigravity while Open Files portal is open on WS 4 MUST:
    #    - clamp Antigravity inside work_area (it overflowed right x=2070 > 1912 and bottom y=1380 > 1132)
    #    - keep Open Files raised ABOVE Antigravity so Open Files never gets stuck behind it!
    st.auto_raise_window("0xagy")
    assert any("movewindowpixel exact " in c and "address:0xagy" in c for c in dispatched), (
        f"Off-screen floating Antigravity must be clamped into work_area: {dispatched}"
    )
    agy_top_idx = [i for i, c in enumerate(dispatched) if c == "dispatch alterzorder top,address:0xagy"]
    picker_top_idx = [i for i, c in enumerate(dispatched) if c == "dispatch alterzorder top,address:0xpicker"]
    assert agy_top_idx and picker_top_idx and picker_top_idx[-1] > agy_top_idx[-1], (
        f"Open portal dialog 0xpicker must stay raised ABOVE 0xagy: {dispatched}"
    )

    # 2. Clicking the portal dialog directly MUST raise & clamp it (never silently ignored!)
    dispatched.clear()
    st.auto_raise_window("0xpicker")
    assert "dispatch alterzorder top,address:0xpicker" in dispatched, (
        f"Clicking portal dialog must raise it to top: {dispatched}"
    )


def test_auto_raise_respects_awbeam_covered_by_floating_app_and_clamps_under_hotbar(monkeypatch):
    st = _load("awnix_stage_awbeam_z_mod", "awnix-stage")
    dispatched: List[str] = []
    clients = [
        {
            "address": "0xawbeam",
            "class": "com.moonlight_stream.Moonlight",
            "title": "awbeam",
            "mapped": True,
            "floating": False,
            "workspace": {"id": 4, "name": "4"},
            "at": [19, 43],
            "size": [1890, 1090],
        },
        {
            "address": "0xagy",
            "class": "antigravity",
            "title": "Antigravity",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [960, 620],
            "size": [960, 620],
        },
        {
            "address": "0xdec",
            "class": "chrome-127.0.0.1__decisions-Default",
            "title": "Decision Center",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 5, "name": "5"},
            "at": [707, 1168],
            "size": [505, 329],
        },
    ]

    monkeypatch.setattr(st, "load_layout_mode", lambda: "tile")
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 4} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))

    # Clicking tiled awbeam covered by floating Antigravity in tile mode must retile Antigravity (never ignore awbeam!)
    st.auto_raise_window("0xawbeam")
    assert "dispatch settiled address:0xagy" in dispatched, (
        f"Focusing tiled awbeam covered by floating Antigravity must retile Antigravity: {dispatched}"
    )

    # Focusing a floating window stranded at y=1168 under the bottom hotbar on WS 5 must clamp it back into work_area
    dispatched.clear()
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 5} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    st.auto_raise_window("0xdec")
    move_cmds = [c for c in dispatched if "movewindowpixel exact " in c and "address:0xdec" in c]
    assert move_cmds, f"Window stranded at y=1168 must be clamped above bottom hotbar: {dispatched}"
    # Extract y coordinate and verify y + 329 <= 40 + 1092 = 1132
    coords = move_cmds[0].split("exact ")[1].split(",")[0].split()
    assert int(coords[1]) + 329 <= 1132, f"Clamped y={coords[1]} still clips bottom hotbar!"


def test_cascade_mode_enforces_stage_manager_on_focus_when_multiple_unpaired_windows_overlap(monkeypatch):
    st = _load("awnix_stage_enforce_mod", "awnix-stage")
    assert hasattr(st, "enforce_stage_on_focus"), "awnix-stage must export enforce_stage_on_focus for cascade mode"

    staged_calls: List[Dict[str, Any]] = []
    dispatched: List[str] = []
    clients = [
        {
            "address": "0x1",
            "class": "antigravity",
            "title": "AGY",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [240, 42],
            "size": [1660, 1086],
        },
        {
            "address": "0x2",
            "class": "chromium-browser",
            "title": "Browser",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 4, "name": "4"},
            "at": [120, 80],
            "size": [1500, 960],
        },
    ]

    monkeypatch.setattr(st, "effective_stage_mode", lambda: "cascade")
    monkeypatch.setattr(st, "load_layout_mode", lambda: "cascade")
    monkeypatch.setattr(st, "load_stage_config", lambda: {"autohide": True, "auto_park_on_open": False, "strip_width": 208})
    monkeypatch.setattr(st, "work_area", lambda *a, **k: (8, 40, 1904, 1092))
    monkeypatch.setattr(st, "hypr_json", lambda cmd: {"id": 4} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    monkeypatch.setattr(st, "stage_workspace", lambda ws_id=None, focus_addr="", **kw: staged_calls.append({"ws": ws_id, "focus": focus_addr}) or {"ok": True})

    # Two overlapping visible windows on WS 4: focusing 0x2 MUST clamp/raise/focus WITHOUT silently absorbing 0x1!
    st.enforce_stage_on_focus("0x2")
    assert staged_calls == [], (
        f"Focusing a visible window must NEVER silently absorb overlapping windows into special:stage-<ws>: {staged_calls}"
    )
    assert "dispatch alterzorder top,address:0x2" in dispatched
    assert "dispatch focuswindow address:0x2" in dispatched

    # Two non-overlapping side-by-side paired windows on WS 4 -> focusing 0x2 also keeps the pair intact!
    staged_calls.clear()
    dispatched.clear()
    clients[0]["at"], clients[0]["size"] = [230, 42], [820, 1086]
    clients[1]["at"], clients[1]["size"] = [1060, 42], [820, 1086]
    st.enforce_stage_on_focus("0x2")
    assert staged_calls == [], f"Side-by-side paired windows must stay paired: {staged_calls}"
    assert "dispatch alterzorder top,address:0x2" in dispatched


def test_hotbar_and_window_strip_respect_stage_manager_and_raise_top():
    hb_src = (LINUX_DIR / "awnix-mmo-hotbar").read_text(encoding="utf-8")
    ws_src = (LINUX_DIR / "awnix-window-strip").read_text(encoding="utf-8")

    # Hotbar DOCK click & focus helper must route through awnix-stage promote when cascade/Stage Manager is active,
    # and always include alterzorder top when focusing directly.
    assert "def _focus_window_respecting_stage(" in hb_src, (
        "awnix-mmo-hotbar must use a shared _focus_window_respecting_stage helper for DOCK clicks and app focus"
    )
    assert "awnix-stage" in hb_src and "promote" in hb_src, (
        "awnix-mmo-hotbar must promote through awnix-stage when Stage Manager is active"
    )
    # Window strip must promote any stageable window when Stage Manager is active (not only special:stage-*)
    assert "if stage_on and not is_stage_exempt and stage_bin.exists():" in ws_src, (
        "awnix-window-strip must respect Stage Manager when switching between visible overlapping windows too"
    )


def test_artcraft_extension_manifest_classification_and_stage_reframe(tmp_path: Path):
    import json
    import sys

    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    import awnix_extensions as ext_reg
    import awnix_wm

    mf_path = LINUX_DIR / "extensions" / "artcraft.extension.json"
    assert mf_path.is_file(), "artcraft.extension.json must be bundled for first-class Hyprland + Stage Manager support"
    raw = mf_path.read_bytes()
    assert b"\r\n" not in raw
    ok, errs, norm = ext_reg.validate_manifest(json.loads(raw.decode("utf-8")))
    assert ok and norm is not None, f"Invalid artcraft manifest: {errs}"
    assert norm["role"] == "app" and norm["app_id"] == "artcraft"
    assert norm["window"]["floating"] is True and norm["window"]["center"] is True
    assert norm["window"]["width"] == 1400 and norm["window"]["height"] == 880

    # Compiled rules must float + center + border ArtCraft on Hyprland
    conf_path = ext_reg.compile_hypr_rules(home=tmp_path, reload=False, include_bundled=True)
    conf_txt = conf_path.read_text(encoding="utf-8")
    assert "# Extension: artcraft (ArtCraft Studio)" in conf_txt
    assert "windowrulev2 = float, class:^(artcraft|ai\\.artcraft\\.app)$" in conf_txt
    assert "windowrulev2 = size 1400 880, class:^(artcraft|ai\\.artcraft\\.app)$" in conf_txt

    # WM classification treats ArtCraft as a first-class stageable, manageable app
    info = awnix_wm.classify_window(
        {"class": "artcraft", "initialClass": "artcraft", "title": "ArtCraft", "mapped": True, "floating": True},
        home=tmp_path,
    )
    assert info["role"] == "app" and info["manageable"] is True and info["stageable"] is True

    # Stage Manager recognizes ArtCraft label/glyph and detects post-map oversized drift
    st = _load("awnix_stage_artcraft_mod", "awnix-stage")
    assert st.glyph_for_class("artcraft") == "✦"
    assert st.clean_app_label("artcraft", "ArtCraft")[0] == "ArtCraft"
    wa_strip = (234, 40, 1678, 1092)
    # Cleanly framed inside Stage Frame -> no reframe needed
    assert st.needs_post_stage_reframe(
        {"mapped": True, "floating": True, "fullscreen": 0, "fullscreenClient": 0, "at": [240, 42], "size": [1666, 1086]},
        wa_strip,
        has_strip_items=True,
    ) is False
    # Self-resized oversized 2400x1253 at (0,0) covering Stage Strip -> MUST reframe
    assert st.needs_post_stage_reframe(
        {"mapped": True, "floating": True, "fullscreen": 0, "fullscreenClient": 0, "at": [0, 0], "size": [2400, 1253]},
        wa_strip,
        has_strip_items=True,
    ) is True
    # Reverted to tiled -> MUST reframe
    assert st.needs_post_stage_reframe(
        {"mapped": True, "floating": False, "fullscreen": 0, "fullscreenClient": 0, "at": [13, 45], "size": [1894, 1142]},
        wa_strip,
        has_strip_items=True,
    ) is True


def test_gestures_fallback_auto_raise_when_stage_daemon_stopped_and_yields_when_live(monkeypatch, tmp_path: Path):
    gs = _load("awnix_gestures_fallback_z_mod", "awnix-gestures")
    dispatched: List[str] = []
    stage_sock = tmp_path / "awnix-stage.sock"
    stamp_file = tmp_path / "awnix-layout-self.ts"
    monkeypatch.setattr(gs, "STAGE_SOCK", stage_sock)
    monkeypatch.setattr(gs, "LAYOUT_SELF_STAMP", stamp_file)

    clients = [
        {
            "address": "0xdesk",
            "class": "Desk",
            "title": "Workspace — AitherBrowser",
            "initialTitle": "AitherBrowser",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 1, "name": "1"},
            "at": [166, 40],
            "size": [1599, 968],
        },
        {
            "address": "0xart",
            "class": "artcraft",
            "title": "ArtCraft",
            "initialTitle": "ArtCraft",
            "mapped": True,
            "floating": False,
            "workspace": {"id": 1, "name": "1"},
            "at": [13, 45],
            "size": [1894, 1142],
        },
        {
            "address": "0xpicker",
            "class": "xdg-desktop-portal-gtk",
            "title": "Open File",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 1, "name": "1"},
            "at": [400, 200],
            "size": [920, 600],
        },
    ]

    monkeypatch.setattr(gs, "_hypr_json", lambda cmd: {"id": 1} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(gs, "_hypr_batch", lambda cmds: dispatched.extend(cmds))

    # 1. When awnix-stage.sock exists, gestures fallback yields 100% to awnix-stage
    stage_sock.write_text("", encoding="utf-8")
    res_skip = gs.fallback_auto_raise_window("0xart", sleep_fn=lambda _s: None)
    assert res_skip["skipped"] == "stage_daemon_active"
    assert dispatched == []

    # 2. When awnix-stage.sock is absent (Hearth Command Mode), clicking tiled ArtCraft behind floating Desk
    #    floats ArtCraft in place at exact rect and raises it above Desk while keeping Open File portal on top!
    stage_sock.unlink()
    res_tiled = gs.fallback_auto_raise_window("0xart", sleep_fn=lambda _s: None)
    assert res_tiled["ok"] is True and res_tiled["action"] == "float_and_raise_tiled"
    assert "dispatch setfloating address:0xart" in dispatched
    assert "dispatch resizewindowpixel exact 1894 1142,address:0xart" in dispatched
    assert "dispatch movewindowpixel exact 13 45,address:0xart" in dispatched
    art_top = dispatched.index("dispatch alterzorder top,address:0xart")
    picker_top = dispatched.index("dispatch alterzorder top,address:0xpicker")
    assert picker_top > art_top, f"Open portal dialog must remain above raised app: {dispatched}"

    # 3. Clicking floating Desk raises Desk to top while keeping portal on top
    dispatched.clear()
    res_float = gs.fallback_auto_raise_window("0xdesk", sleep_fn=lambda _s: None)
    assert res_float["ok"] is True and res_float["action"] == "raise_float"
    assert dispatched == [
        "dispatch alterzorder top,address:0xdesk",
        "dispatch alterzorder top,address:0xpicker",
    ]


def test_win_zorder_auto_raise_preserves_open_portal(monkeypatch):
    wz = _load("awnix_win_zorder_portal_mod", "awnix-win-zorder")
    dispatched: List[str] = []
    clients = [
        {
            "address": "0xart",
            "class": "artcraft",
            "title": "ArtCraft",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 1, "name": "1"},
            "at": [260, 160],
            "size": [1400, 880],
        },
        {
            "address": "0xpicker",
            "class": "xdg-desktop-portal-gtk",
            "title": "Open Files",
            "mapped": True,
            "floating": True,
            "workspace": {"id": 1, "name": "1"},
            "at": [400, 200],
            "size": [920, 600],
        },
    ]
    monkeypatch.setattr(wz, "hypr_json", lambda cmd: {"id": 1} if cmd == ["activeworkspace"] else (clients if cmd == ["clients"] else []))
    monkeypatch.setattr(wz, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    wz.auto_raise("0xart")
    assert dispatched == [
        "dispatch alterzorder top,address:0xart",
        "dispatch alterzorder top,address:0xpicker",
    ]


def test_artcraft_first_class_os_integration(tmp_path: Path):
    import json

    launcher = LINUX_DIR / "awnix-artcraft"
    desktop_file = LINUX_DIR / "artcraft.desktop"
    assert launcher.is_file(), "awnix-artcraft launcher must exist"
    assert desktop_file.is_file(), "artcraft.desktop must exist"
    assert b"\r\n" not in launcher.read_bytes(), "awnix-artcraft must use LF"
    assert b"\r\n" not in desktop_file.read_bytes(), "artcraft.desktop must use LF"

    desk_txt = desktop_file.read_text(encoding="utf-8")
    assert "Exec=awnix-artcraft" in desk_txt
    assert "StartupWMClass=artcraft" in desk_txt

    ac = _load("awnix_artcraft_launcher_mod", "awnix-artcraft")
    cfg = ac.ensure_env_config(home=tmp_path, port=12345)
    assert json.loads(cfg.read_text(encoding="utf-8")) == {
        "version": "1",
        "storyteller_host": "localhost",
        "storyteller_port": 12345,
    }

    # Stale oversized Wayland geometry snapshot must be cleaned before launch
    state_dir = tmp_path / "Artcraft" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "window_size.json").write_text(json.dumps({"width": 4800, "height": 2506}), encoding="utf-8")
    (state_dir / "window_position.json").write_text(json.dumps({"x": 0, "y": 0}), encoding="utf-8")
    removed = ac.sanitize_wayland_window_state(home=tmp_path)
    assert "window_size.json" in removed and "window_position.json" in removed
    assert not (state_dir / "window_size.json").exists()

    # Palette Quick Controls + Rolodex Create Deck + schema migration from v31 -> v32
    pal = _load("awnix_palette_artcraft_mod", "awnix-palette")
    assert pal.ROLODEX_SCHEMA_VERSION >= 32
    hits = {r["id"]: r for r in pal.headless_search("artcraft")}
    assert "ctrl-artcraft" in hits and "awnix-artcraft" in hits["ctrl-artcraft"]["cmd"]
    by_id = {it["id"]: it for it in pal.DEFAULT_AWNIX_ROLODEX}
    assert "artcraft" in by_id and by_id["artcraft"]["deck"] == "Create"
    migrated = {it["id"]: it for it in pal.migrate_rolodex_list([], version=31, customer_tenant=False)}
    assert "artcraft" in migrated

    # Radial menu Media slice includes ArtCraft
    rad_src = (LINUX_DIR / "awnix-radial").read_text(encoding="utf-8")
    assert '"id": "media-artcraft"' in rad_src and "awnix-artcraft" in rad_src

    # Hearth Desktop native app launch map includes ArtCraft
    hd_src = (LINUX_DIR / "awnix-hearth-desktop").read_text(encoding="utf-8")
    assert '"artcraft": [str(lbin / "awnix-artcraft")]' in hd_src

    # Fleet checkin deploys both bin/awnix-artcraft and desktop/artcraft.desktop
    fc = _load("awnix_fleet_checkin_artcraft_mod", "awnix-fleet-checkin")
    assert "awnix-artcraft" in fc.BIN_FILES
    plan = fc._collect_artifact_plan(LINUX_DIR, home=tmp_path)
    labels = {item[4] for item in plan}
    assert "bin/awnix-artcraft" in labels
    assert "desktop/artcraft.desktop" in labels
