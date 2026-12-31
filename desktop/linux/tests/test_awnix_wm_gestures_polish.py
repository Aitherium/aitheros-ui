"""Comprehensive tests for Round 1 polish of awnix WM, window controls, gestures, desktop scrubber, and window FX."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent
AWKIT_SHARED = REPO_ROOT / "packages" / "awkit-shell" / "shared"

if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_win_controls as wc
import awnix_window_classify as wcls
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


# ── 1. Window Controls, Obsidian DarkGlass Tokens & Snap Popover ────────────


def test_obsidian_darkglass_window_controls_tokens_radii_and_zero_apple_cliches():
    shared_css = (AWKIT_SHARED / "win-controls.css").read_text(encoding="utf-8")
    for css_name, css_text in (("awnix_win_controls.py", wc.WIN_CONTROLS_CSS), ("shared/win-controls.css", shared_css)):
        low = css_text.lower()
        # Canonical Obsidian DarkGlass palette & generous click targets
        for req in ("#0c0e13", "#141824", "#38bdf8", "#f87171", "width: 32px", "height: 28px"):
            assert req in low, f"{css_name} missing canonical token {req}"
        # Focus-visible, active press, snap popover, and both reduced-motion guards
        for req in (":focus-visible", ":active", "prefers-reduced-motion: reduce", 'data-reduce-motion="true"', ".awnix-snap-popover"):
            assert req in low, f"{css_name} missing interaction/a11y selector {req}"
        # Zero Apple traffic-light colors, SF Pro font, or banned neon glows
        for banned in ("#ff5f56", "#ffbd2e", "#27c93f", "sf pro", "#00e5ff", "#8b5cf6", "radial-gradient"):
            assert banned not in low, f"{css_name} contains banned token {banned}"

    # Distinct Aitherium geometric SVG controls (keeping contract glyphs in data-glyph)
    html = wc.WIN_CONTROLS_HTML
    assert "<svg" in html and 'aria-label="Minimize window"' in html
    assert 'aria-label="Maximize or snap window"' in html
    assert 'aria-label="Close window"' in html
    assert "border-radius: 50%" not in wc.WIN_CONTROLS_CSS


def test_win_controls_snap_endpoint_and_multimonitor_drag_clamp():
    monitors = [
        {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1200, "scale": 1.0, "focused": True, "reserved": [0, 32, 0, 48]},
        {"id": 1, "name": "DP-1", "x": -1920, "y": -200, "width": 1920, "height": 1080, "scale": 1.0, "focused": False, "reserved": [0, 32, 0, 0]},
    ]
    win = {
        "address": "0xsnap1",
        "class": "chrome-127.0.0.1__strata-Default",
        "title": "AitherStrata",
        "monitor": 0,
        "at": [100, 100],
        "size": [1000, 700],
        "floating": False,
        "workspace": {"id": 1, "name": "1"},
    }
    batches: List[List[str]] = []
    dispatches: List[tuple[str, str]] = []

    class _MockWM:
        def hypr_json(self, args: List[str]) -> Any:
            if args == ["activewindow"]:
                return win
            if args == ["monitors"]:
                return monitors
            return []

        def hypr_socket(self, payload: str, timeout: float = 0.8) -> str:
            return "-1500,-300" if payload == "cursorpos" else ""

        def list_clients(self) -> List[Dict[str, Any]]:
            return [win]

        def classify_window(self, c: Dict[str, Any]) -> Dict[str, Any]:
            return wm.classify_window(c)

        def is_special_workspace(self, c: Dict[str, Any]) -> bool:
            return wm.is_special_workspace(c)

        def work_area(self, **kw: Any):
            return wm.work_area(**kw)

        def clamp_window_rect(self, *args: Any, **kw: Any):
            return wm.clamp_window_rect(*args, **kw)

        def snap_window(self, addr: str, layout: str, client: Any = None):
            return wm.snap_window(
                addr,
                layout,
                client=client,
                monitors=monitors,
                sleep_s=0.0,
                _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
            )

        def hypr_dispatch(self, cmd: str, arg: str = "") -> bool:
            dispatches.append((cmd, arg))
            return True

    mock_wm = _MockWM()
    # Direct /api/win/snap?layout=left
    code, res = wc.handle_win_control("/api/win/snap?layout=left", class_hints=("strata",), wm_module=mock_wm)
    assert code == 200 and res["ok"] is True and res["layout"] == "left"
    assert res["rect"][0] == 8 and res["rect"][1] == 40
    assert any("dispatch setfloating address:0xsnap1" in b for b in batches)

    # Compatibility /api/win/fullscreen?layout=right-narrow
    batches.clear()
    code, res = wc.handle_win_control("/api/win/fullscreen?layout=right-narrow", class_hints=("strata",), wm_module=mock_wm)
    assert code == 200 and res["ok"] is True and res["layout"] == "right-narrow"
    assert res["rect"][0] > 1000

    # Unsupported snap layout fails cleanly with 400
    code, res = wc.handle_win_control("/api/win/snap?layout=invalid-zone", class_hints=("strata",), wm_module=mock_wm)
    assert code == 400 and res["ok"] is False

    # Multi-monitor negative-origin drag_move clamps cleanly to secondary monitor's top bar (y = -200 + 40 = -160)
    with wc._WIN_DRAG_LOCK:
        wc._WIN_DRAG.update({"addr": "0xsnap1", "ox": -1500, "oy": -100, "cx": -1500, "cy": 0, "w": 1000, "h": 700})
    code, res = wc.handle_win_control("/api/win/drag_move", class_hints=("strata",), wm_module=mock_wm)
    assert code == 200 and res["dragging"] is True
    assert res["y"] == -160, f"Expected clamp to negative-y monitor top work_area -160, got {res}"


def test_shared_win_controls_and_classifier_js_behavior_in_node():
    if not shutil.which("node"):
        pytest.skip("node not installed")
    script = f"""
    const assert = require("node:assert/strict");
    const cls = require({str(AWKIT_SHARED / "window-classifier.js")!r});
    const wc = require({str(AWKIT_SHARED / "win-controls.js")!r});

    // 1. Enhanced AitherOS surface classification & modern browsers/terminals
    assert.equal(cls.isRegularBrowser({{ className: "zen-browser", title: "Docs — Zen Browser" }}), true);
    assert.equal(cls.isRegularBrowser({{ className: "chrome-localhost__hearth-Default", title: "Hearth" }}), false);
    assert.equal(cls.classifyWindow({{ className: "chrome-127.0.0.1__hearth-Default", title: "Hearth" }}).label, "Hearth");
    assert.equal(cls.classifyWindow({{ className: "chrome-127.0.0.1__fairies-Default", title: "Fairies Beadspace" }}).label, "Fairies");
    assert.equal(cls.classifyWindow({{ className: "com.mitchellh.ghostty", title: "zsh" }}).kind, "term");

    // 2. Smart default window bounds & zero off-screen clamping (tiny + multi-monitor negative-x)
    const tinyWa = {{ x: 0, y: 32, width: 800, height: 520 }};
    for (const kind of ["app", "dialog", "popover", "utility", "terminal", "pip"]) {{
      const b = cls.computeDefaultWindowBounds(kind, tinyWa);
      assert.ok(b.x >= tinyWa.x, kind + " x clipped left");
      assert.ok(b.y >= tinyWa.y, kind + " y clipped top");
      assert.ok(b.x + b.width <= tinyWa.x + tinyWa.width, kind + " overflow right");
      assert.ok(b.y + b.height <= tinyWa.y + tinyWa.height, kind + " overflow bottom");
    }}
    const leftSnap = cls.computeSnapBounds("left", {{ x: -1920, y: 40, width: 1920, height: 1000 }});
    assert.equal(leftSnap.x, -1920);
    assert.equal(leftSnap.width, 956);

    // 3. Snap layout options exported & snapAppWindow dispatches cleanly via onSnap
    assert.ok(Array.isArray(wc.SNAP_LAYOUT_OPTIONS) && wc.SNAP_LAYOUT_OPTIONS.length === 6);
    let snapped = null;
    wc.snapAppWindow("left-wide", {{ onSnap: (l) => {{ snapped = l; }} }}).then((ok) => {{
      assert.equal(ok, true);
      assert.equal(snapped, "left-wide");
    }});
    """
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"node parity check failed:\n{proc.stderr}"


# ── 2. Window Manager Sizing, Centering, Multi-Monitor & Focus Restore ──────


def test_wm_smart_default_geometry_zero_offscreen_and_dialog_centering():
    desktop_wa = (8, 40, 1904, 1092)
    app_r = wm.compute_default_geometry("app", desktop_wa)
    dlg_r = wm.compute_default_geometry("dialog", desktop_wa)
    pop_r = wm.compute_default_geometry("popover", desktop_wa)
    pip_r = wm.compute_default_geometry("pip", desktop_wa)

    # Dialogs & popovers are compact compared to main app windows
    assert dlg_r[2] < app_r[2] and dlg_r[3] < app_r[3]
    assert pop_r[2] <= dlg_r[2]
    # PiP anchors neatly top-right inside work area
    assert pip_r[0] + pip_r[2] <= desktop_wa[0] + desktop_wa[2]
    assert pip_r[0] > desktop_wa[0] + desktop_wa[2] // 2

    # Dialog centered over parent window stays clamped inside work area even if parent sits near right edge
    edge_parent = (1650, 820, 420, 380)
    centered_dlg = wm.compute_default_geometry("dialog", desktop_wa, parent_rect=edge_parent)
    assert centered_dlg[0] >= desktop_wa[0]
    assert centered_dlg[0] + centered_dlg[2] <= desktop_wa[0] + desktop_wa[2]
    assert centered_dlg[1] + centered_dlg[3] <= desktop_wa[1] + desktop_wa[3]

    # Tiny screen (1024x560) & portrait screen (1080x1920) -> ZERO off-screen spawns across all kinds
    for wa in ((0, 32, 1024, 528), (0, 32, 1080, 1840), (-1920, -100, 1920, 1040)):
        for kind in ("app", "dialog", "popover", "utility", "terminal", "media", "pip"):
            x, y, w, h = wm.compute_default_geometry(kind, wa, cascade_index=4)
            assert x >= wa[0], f"{kind} left overflow on {wa}: {(x, y, w, h)}"
            assert y >= wa[1], f"{kind} top overflow on {wa}: {(x, y, w, h)}"
            assert x + w <= wa[0] + wa[2], f"{kind} right overflow on {wa}: {(x, y, w, h)}"
            assert y + h <= wa[1] + wa[3], f"{kind} bottom overflow on {wa}: {(x, y, w, h)}"


def test_wm_multimonitor_offscreen_recovery_focus_restore_and_polkit_modal(tmp_path: Path):
    # Polkit / pinentry auth dialogs classify as modal so tiling/staging never swallows password prompts
    for auth_win in (
        {"class": "hyprpolkitagent", "title": "Authentication Required"},
        {"class": "polkit-gnome-authentication-agent-1", "title": "Authenticate"},
        {"class": "pinentry-gtk-2", "title": "Passphrase"},
    ):
        assert wm.classify_window(auth_win, home=tmp_path)["role"] == "modal"
        assert wm.infer_surface_kind(auth_win, home=tmp_path) == "dialog"

    # Synced fallback markers in awnix_window_classify match awnix_wm
    assert "aitherbrowser" in wcls.DESK_USER_APP_MARKERS
    assert "aitheros window fx" in wcls.DESK_CHROME_TITLES

    # Multi-monitor work_area resolves rotated portrait monitor & negative-origin monitor
    mons = [
        {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 1.3333, "transform": 0, "focused": True, "reserved": [0, 32, 0, 56]},
        {"id": 1, "name": "HDMI-A-1", "x": 1920, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "transform": 1, "focused": False, "reserved": [0, 32, 0, 0]},
    ]
    wa_rot = wm.work_area(mons, monitor_id=1)
    # Transform=1 swaps 1920x1080 -> 1080x1920 logical
    assert wa_rot[0] == 1928 and wa_rot[2] == 1064 and wa_rot[3] > 1800

    # Off-screen floating window (e.g. external monitor unplugged) is clamped automatically on restore & focus_or_raise
    laptop_only = [mons[0]]
    lost_win = {
        "address": "0xlost",
        "class": "antigravity",
        "title": "Project",
        "floating": True,
        "at": [2400, 200],
        "size": [1100, 700],
        "workspace": {"id": -66, "name": "special:hotbar"},
    }
    batches: List[List[str]] = []
    res = wm.restore_window(
        "0xlost",
        target_ws=1,
        home=tmp_path,
        clients=[lost_win],
        monitors=laptop_only,
        active_ws=1,
        sleep_s=0.0,
        _hypr_batch_fn=lambda cmds: batches.append(list(cmds)) or True,
        _layout_mode_fn=lambda: "cascade",
    )
    assert res["ok"] is True and "clamped_rect" in res
    cx, cy, cw, ch = res["clamped_rect"]
    assert 0 <= cx and cx + cw <= 1920 and cy >= 40
    assert any("movewindowpixel exact" in c for c in res["phase2"])

    # close_window(..., restore_focus=True) prefers same-WS modal first, then most-recent manageable app on same monitor
    close_batches: List[List[str]] = []
    clients = [
        {"address": "0xclosing", "class": "foot", "title": "Term", "monitor": 0, "workspace": {"id": 2, "name": "2"}, "focusHistoryID": 0},
        {"address": "0xchrome", "class": "awnix-osd", "title": "OSD", "monitor": 0, "workspace": {"id": 2, "name": "2"}, "focusHistoryID": 1},
        {"address": "0xnextapp", "class": "chromium-browser", "title": "Docs", "monitor": 0, "workspace": {"id": 2, "name": "2"}, "focusHistoryID": 2},
        {"address": "0xotherws", "class": "kitty", "title": "WS1", "monitor": 0, "workspace": {"id": 1, "name": "1"}, "focusHistoryID": 1},
    ]
    c_res = wm.close_window(
        "0xclosing",
        restore_focus=True,
        home=tmp_path,
        client=clients[0],
        clients=clients,
        _hypr_batch_fn=lambda cmds: close_batches.append(list(cmds)) or True,
    )
    assert c_res["closed"] is True
    assert c_res["focus_restored_to"] == "0xnextapp"
    assert any("dispatch focuswindow address:0xnextapp" in b for b in close_batches)


# ── 3. Gestures, Desktop Scrubber & Window FX Polish ────────────────────────


def test_gestures_anti_jitter_negative_cursor_multimonitor_and_reduced_motion(tmp_path: Path, monkeypatch):
    g = _load_script("awnix_gestures_polish_mod", "awnix-gestures")

    # 1. GestureStepAccumulator clamps touchpad spike bursts to 1 smooth step per frame
    acc = g.GestureStepAccumulator(step_px=38.0, max_frame_delta=72.0, max_steps_per_frame=1)
    assert acc.feed(240.0) == [1]  # spike clamped, never jumps 6 desktops at once!
    assert acc.feed(20.0) == [1]   # smooth next step once residual + 20 crosses 38
    assert acc.feed(-10.0) == []   # minor reverse jitter absorbed

    # 2. Ambiguous short 45-deg twitch is ignored on bare swipes, while clear cardinals & forgiving Super+3F Down work
    assert g.is_ambiguous_short_diagonal(30.0, 29.0) is True
    assert g.is_ambiguous_short_diagonal(42.0, 4.0) is False
    assert g.is_ambiguous_short_diagonal(45.0, 44.0) is False  # dist ~63 >= 52 -> clear deliberate swipe

    dispatches: List[tuple[str, str]] = []
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(g, "_osd", lambda *_a, **_k: None)
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    g.trigger_swipe(3, 30.0, 29.0, super_held_override=False)
    assert not dispatches, f"Short ambiguous 45-deg twitch must not fire gesture: {dispatches}"

    # 3. Negative-coordinate cursor on left secondary monitor resolves hovered window cleanly
    left_win = {
        "address": "0xleftmon",
        "class": "foot",
        "title": "Left Mon Term",
        "mapped": True,
        "pinned": False,
        "floating": True,
        "at": [-1800, -100],
        "size": [1200, 800],
        "workspace": {"id": 2, "name": "2"},
    }
    monkeypatch.setattr(g, "_cursor_pos", lambda: (-1200, -20))
    hit = g._window_under_cursor([left_win], 2)
    assert hit is not None and hit["address"] == "0xleftmon"

    # 4. Reduced motion detection via config & desktop.json skips multi-frame sleep loops in SwipeDownMinimizer
    assert g._is_reduced_motion({"reduced_motion": True}) is True
    assert g._is_reduced_motion({}, home=tmp_path, env={"AWNIX_REDUCED_MOTION": "1"}) is True
    (tmp_path / ".config" / "awnix").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"reduced_motion": True}), encoding="utf-8")
    assert g._is_reduced_motion({}, home=tmp_path, env={}) is True

    batches: List[List[str]] = []
    sleeps: List[float] = []
    monkeypatch.setattr(g, "_is_reduced_motion", lambda *_a, **_k: True)
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g.time, "sleep", lambda s: sleeps.append(s))
    sm = g.SwipeDownMinimizer()
    sm._animate_spring_back("0xapp", (120, 200, 700, 500), (100, 80, 1000, 700), 0.80, was_floating=True)
    assert sleeps == [], f"Reduced motion spring-back must not sleep: {sleeps}"
    assert len(batches) == 1
    assert "dispatch movewindowpixel exact 100 80,address:0xapp" in batches[0]


def test_desktop_scrubber_obsidian_tokens_scroll_math_and_reduced_motion(tmp_path: Path):
    sc = _load_script("awnix_scrubber_polish_mod", "awnix-desktop-scrubber")
    src = (LINUX_DIR / "awnix-desktop-scrubber").read_text(encoding="utf-8")

    # Canonical Obsidian tokens, reduced-motion class, and keyboard enhancements
    for marker in ("#0C0E13", "#38BDF8", "#F5A642", "#F87171", "border-radius: 16px", "border-radius: 12px", ".reduced-motion", "desk-badge.current", "desk-badge.minimized", "Gdk.KEY_Home", "Gdk.KEY_End"):
        assert marker in src, f"awnix-desktop-scrubber missing {marker}"

    # Pure scroll math centers cleanly and never overflows bounds
    assert sc.compute_scroll_target(0, 10, 1000.0, 2460.0) == 0.0
    mid = sc.compute_scroll_target(5, 10, 1000.0, 2460.0, card_stride=246.0)
    assert 0.0 < mid < 1460.0
    assert sc.compute_scroll_target(9, 10, 1000.0, 2460.0, card_stride=246.0) == pytest.approx(1460.0)
    assert sc.compute_scroll_target(2, 3, 1000.0, 700.0) == 0.0

    # Reduced motion & enriched AitherOS icons (specific --app classes never shadowed by generic "chrome")
    assert sc.is_reduced_motion(home=tmp_path, env={"AWNIX_REDUCED_MOTION": "1"}) is True
    assert sc.is_reduced_motion(home=tmp_path, env={}) is False
    assert sc.icon_for_class("chrome-127.0.0.1__hearth-Default") == "⌂"
    assert sc.icon_for_class("chrome-127.0.0.1__strata-Default") == "▤"
    assert sc.icon_for_class("chrome-127.0.0.1__aitherone-Default") == "❖"
    assert sc.icon_for_class("chromium-browser") == "◈"
    assert sc.icon_for_class("com.mitchellh.ghostty") == "▸"


def test_window_fx_reduced_motion_click_through_burst_cap_and_dedup(tmp_path: Path):
    fx = _load_script("awnix_window_fx_polish_mod", "awnix-window-fx")
    src = (LINUX_DIR / "awnix-window-fx").read_text(encoding="utf-8")

    # Click-through hardening & live DarkGlass accent uniform
    assert "win.set_can_target(False)" in src
    assert 'surface.connect("layout"' in src
    assert "uniform vec3 u_accent;" in fx.FRAG_SHADER_BODY

    # Reduced motion detection (env + desktop.json + gtk-enable-animations=False)
    assert fx.is_reduced_motion(home=tmp_path, env={"AWNIX_REDUCED_MOTION": "1"}) is True
    assert fx.is_reduced_motion(home=tmp_path, env={}, gtk_enable_animations=False) is True
    assert fx.is_reduced_motion(home=tmp_path, env={}) is False
    (tmp_path / ".config" / "awnix").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"window_fx": False}), encoding="utf-8")
    assert fx.is_reduced_motion(home=tmp_path, env={}) is True

    # BurstEngine under reduced motion: zero bursts, zero timer starts, zero GPU work!
    starts: List[int] = []
    rm_engine = fx.BurstEngine(on_timer_start=lambda: starts.append(1), reduced_motion_fn=lambda: True)
    assert rm_engine.spawn_in(100, 100, 800, 600, now_t=1.0) is None
    assert rm_engine.spawn_out(100, 100, 800, 600, now_t=1.1) is None
    assert rm_engine.timer_running is False and starts == [] and rm_engine.snapshot() == []

    # handle_movewindowv2 still records/releases minimized homes & updates cache even when reduced-motion suppresses FX
    cache = fx.WindowGeometryCache()
    cache.sync_clients([
        {"address": "0xaa1", "at": [40, 60], "size": [900, 600], "class": "foot", "title": "Term", "workspace": {"id": 2, "name": "2"}},
    ])
    recorded: List[tuple[str, int]] = []
    released: List[str] = []
    out_res = fx.handle_movewindowv2(
        cache,
        rm_engine,
        "0xaa1",
        "special:hotbar",
        now_t=2.0,
        on_minimize_fn=lambda a, wid, _c, _t: recorded.append((a, wid)),
    )
    assert out_res is None and rm_engine.snapshot() == []
    assert recorded == [("aa1", 2)]
    in_res = fx.handle_movewindowv2(
        cache,
        rm_engine,
        "0xaa1",
        "2",
        now_t=3.0,
        on_restore_fn=lambda a: released.append(a),
    )
    assert in_res is None and released == ["0xaa1"]

    # Normal BurstEngine: dedupes identical bursts within 45ms and caps concurrent bursts with VRAM texture recycling
    eng = fx.BurstEngine(max_concurrent=3)
    b1 = eng.spawn_in(100, 100, 500, 400, now_t=10.00)
    b1_dup = eng.spawn_in(101, 100, 500, 400, now_t=10.02)
    assert b1 is b1_dup
    assert len(eng.snapshot()) == 1

    b1.gl_tex_id = 77
    eng.spawn_in(200, 100, 500, 400, now_t=10.05)
    eng.spawn_in(300, 100, 500, 400, now_t=10.10)
    eng.spawn_in(400, 100, 500, 400, now_t=10.15)
    assert len(eng.snapshot()) == 3
    assert eng.drain_expired_textures() == [77]
