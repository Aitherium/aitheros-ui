"""TDD tests for foot terminal readability and horizontal/vertical axis-locked pinch resize gestures."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any, List
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_foot_ini_typography_padding_leading_and_contrast_in_both_renderers():
    ad = _load("aither_desktop_foot_test", "aither-desktop")
    ts = _load("theme_studio_foot_test", "awnix-theme-studio")

    sample_theme = {
        "id": "aitherium-obsidian",
        "preset": "aitherium-obsidian",
        "bg_deep": "#07080b",
        "bg_base": "#090b10",
        "bg_surface": "#0c0e13",
        "bg_elevated": "#141824",
        "fg": "#f1f5f9",
        "fg_dim": "#cbd5e1",
        "muted": "#64748b",
        "accent": "#00e5ff",
        "accent_alt": "#8b5cf6",
        "good": "#34d399",
        "warn": "#f59e0b",
        "urgent": "#f87171",
        "opacity": 0.96,
    }

    for label, rendered in (
        ("aither-desktop", ad.render_foot_ini(sample_theme)),
        ("awnix-theme-studio", ts.render_foot_ini(sample_theme)),
    ):
        assert "font=JetBrains Mono:size=10.5" in rendered, f"{label} missing readable JetBrains Mono font"
        assert "pad=14x12" in rendered, f"{label} missing clean terminal padding"
        assert "dpi-aware=no" in rendered, f"{label} must use Wayland compositor scaling (dpi-aware=no) to avoid HiDPI double-scaling"
        assert "line-height=" not in rendered, f"{label} must NOT hardcode px line-height (clips descenders on HiDPI and Ctrl+= zoom)"
        assert "[scrollback]" in rendered and "lines=15000" in rendered, f"{label} missing scrollback config"
        assert "[cursor]" in rendered, f"{label} missing crisp cursor section"
        assert "spawn-terminal=Control+Shift+t Control+Shift+n" in rendered, (
            f"{label} must bind Ctrl+Shift+T to spawn-terminal for 1-key tabbed terminals"
        )
        assert "00e5ff" in rendered, f"{label} must preserve theme accent"
        # bright3 must be distinct yellow/warn, NOT identical to cyan accent
        assert "bright3=00e5ff" not in rendered, f"{label} must not collapse bright3 yellow onto cyan accent"
        assert "0.2px" not in rendered, f"{label} must not emit fractional px values rejected by foot --check-config"


def test_classify_pinch_axis_horizontal_vertical_and_diagonal():
    g = _load("awnix_gestures_axis_test", "awnix-gestures")
    assert hasattr(g, "classify_pinch_axis"), "awnix-gestures must export classify_pinch_axis"
    assert g.classify_pinch_axis(140.0, 22.0) == "x"
    assert g.classify_pinch_axis(20.0, 130.0) == "y"
    assert g.classify_pinch_axis(90.0, 82.0) == "both"
    assert g.classify_pinch_axis(0.0, 0.0) == "both"


def test_pinch_resizer_locks_width_only_and_height_only():
    g = _load("awnix_gestures_resizer_axis_test", "awnix-gestures")
    batches: List[List[str]] = []
    osds: List[str] = []

    fake_win = {
        "address": "0xterm",
        "class": "foot",
        "at": [100, 80],
        "size": [1400, 900],
        "floating": True,
        "fullscreen": 0,
    }

    with (
        mock.patch.object(g, "_resolve_active_user_window", return_value=fake_win),
        mock.patch.object(g, "_work_area", return_value=(8, 40, 1904, 1092)),
        mock.patch.object(g, "_hypr_batch", side_effect=lambda cmds: batches.append(list(cmds))),
        mock.patch.object(g, "_touch_layout_self"),
        mock.patch.object(g, "_osd", side_effect=lambda msg: osds.append(msg)),
    ):
        # 1. Horizontal-only shrink (axis="x"): width shrinks, height & Y remain locked at 900 / 80
        pr = g.PinchResizer()
        pr.begin()
        pr.last_apply = 0.0
        pr.update(0.75, 0.0, axis="x")
        assert pr.resized is True
        assert pr.last_w < 1400, f"Width should shrink on axis='x', got {pr.last_w}"
        assert pr.last_h == 900, f"Height MUST stay locked at 900 on axis='x', got {pr.last_h}"
        move_cmd = [c for c in batches[-1] if "movewindowpixel exact" in c][0]
        my = int(move_cmd.split("exact ")[1].split(",")[0].split()[1])
        assert my == 80, f"Y position MUST stay locked at 80 on axis='x', got {my}"
        pr.end(0.75, 0.0)
        assert osds[-1].startswith("↔ "), f"Horizontal OSD should show ↔ icon, got {osds[-1]!r}"

        # 2. Vertical-only shrink (axis="y"): height shrinks, width & X remain locked at 1400 / 100
        batches.clear()
        osds.clear()
        pr.begin()
        pr.last_apply = 0.0
        pr.update(0.70, 0.0, axis="y")
        assert pr.resized is True
        assert pr.last_h < 900, f"Height should shrink on axis='y', got {pr.last_h}"
        assert pr.last_w == 1400, f"Width MUST stay locked at 1400 on axis='y', got {pr.last_w}"
        move_cmd = [c for c in batches[-1] if "movewindowpixel exact" in c][0]
        mx = int(move_cmd.split("exact ")[1].split(",")[0].split()[0])
        assert mx == 100, f"X position MUST stay locked at 100 on axis='y', got {mx}"
        pr.end(0.70, 0.0)
        assert osds[-1].startswith("↕ "), f"Vertical OSD should show ↕ icon, got {osds[-1]!r}"


def test_awnix_terminal_tab_auto_groups_and_preserves_type():
    tt = _load("awnix_terminal_tab_test", "awnix-terminal-tab")
    assert tt._self_test() == 0

    conf = (LINUX_DIR / "hypr-conf.d" / "88-awnix-terminal-tabs.conf").read_text(encoding="utf-8")
    assert "unbind = SUPER, T" in conf, "Must unbind vendor bindings.conf SUPER+T (awnix-theme pick) collision"
    assert "bind = SUPER, T, exec, $HOME/.local/bin/awdesk terminal --new-tab" in conf
    assert "bind = SUPER, Return, exec, $HOME/.local/bin/awdesk terminal" in conf
    assert "bind = SUPER, A, exec, $HOME/.local/bin/awdesk terminal --awsh" in conf
    assert "bind = SUPER CTRL SHIFT, T, exec, $HOME/.local/bin/awdesk terminal --new-tab" in conf
    assert "bind = SUPER ALT SHIFT, Return, exec, $HOME/.local/bin/awdesk terminal --new-tab" in conf
    assert "exec, foot" not in conf
    assert "bind = SUPER ALT, Right, changegroupactive, f" in conf
    assert "bind = SUPER ALT, Left, changegroupactive, b" in conf
    assert "height = 28" in conf

    bashrc = (LINUX_DIR / "bashrc.d" / "50-awsh-native.sh").read_text(encoding="utf-8")
    assert "__awnix_term_osc" in bashrc and "\\033]7;file://" in bashrc and "\\033]0;" in bashrc

    fc = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix-terminal-tab"' in fc


def test_real_desk_apps_are_managed_not_ignored_as_fairy_overlays():
    """Real awdesk apps (AitherShell, Aither Browser, Virtual Phone) MUST tile, appear in Stage Manager,
    top bar, and z-order — never get crushed by blanket class:Desk fairy overlay rules."""
    st = _load("awnix_stage_desk_app_test", "awnix-stage")
    zo = _load("awnix_zorder_desk_app_test", "awnix-win-zorder")
    ws = _load("awnix_strip_desk_app_test", "awnix-window-strip")

    aithershell = {
        "address": "0xabc1",
        "mapped": True,
        "pinned": False,
        "floating": False,
        "workspace": {"id": 1, "name": "1"},
        "class": "Desk",
        "initialClass": "Desk",
        "title": "AitherShell — Shell",
        "initialTitle": "AitherShell",
        "size": [1280, 820],
        "xwayland": True,
    }
    fairy = {
        "address": "0xabc2",
        "mapped": True,
        "pinned": False,
        "floating": True,
        "workspace": {"id": 1, "name": "1"},
        "class": "Desk",
        "initialClass": "Desk",
        "title": "AitherOS",
        "initialTitle": "AitherOS",
        "size": [240, 360],
        "xwayland": True,
    }

    assert st.is_stageable_window(aithershell) is True
    assert st.is_stageable_window(fairy) is False
    assert zo._is_user_win(aithershell, 1) is True
    assert zo._is_user_win(fairy, 1) is False
    assert ws._is_desk_overlay(aithershell) is False
    assert ws._is_desk_overlay(fairy) is True

    core_conf = (LINUX_DIR / "hypr-conf.d" / "89-awnix-core-apps.conf").read_text(encoding="utf-8")
    assert "windowrulev2 = tile, class:^(desk|Desk)$, initialTitle:^(AitherShell.*" in core_conf
    assert "windowrulev2 = tile, class:^(desk|Desk)$, title:^(AitherShell.*" in core_conf

    # Universal rule: awnix-layout-mode must NEVER blanket-exclude class=="Desk" from fullscreen-isolate or Super+F
    lm = _load("awnix_layout_desk_app_test", "awnix-layout-mode")
    assert "Desk" not in lm.IGNORED_CLASSES and "desk" not in lm.IGNORED_CLASSES
    assert lm.plan_fullscreen_isolate(aithershell, [aithershell], [{"id": 1, "windows": 1}])["action"] == "fullscreen_isolate"
    assert lm.plan_fullscreen_isolate(fairy, [fairy], [{"id": 1, "windows": 1}])["action"] == "noop"


def test_multitouch_pinch_tracker_detects_horizontal_and_vertical_3f_pinches_and_super_2f_pinch_wired():
    g = _load("awnix_gestures_mt_axis_test", "awnix-gestures")

    class _StubResizer:
        def __init__(self) -> None:
            self.calls: List[tuple[Any, ...]] = []

        def begin(self) -> None:
            self.calls.append(("begin",))

        def update(self, scale: float, angle: float, **kwargs: Any) -> None:
            self.calls.append(("update", round(scale, 2), kwargs.get("axis", "both")))

        def end(self, scale: float, angle: float) -> bool:
            self.calls.append(("end", round(scale, 2)))
            return True

    # 1. Pure horizontal 3F pinch inward -> axis="x"
    stub_x = _StubResizer()
    tr_x = g.MultiTouchPinchTracker(resizer=stub_x)
    base_pts_x = [(300.0, 500.0), (800.0, 500.0), (1300.0, 500.0)]
    tr_x.feed(base_pts_x, now=1.00)
    tr_x.feed(base_pts_x, now=1.04)  # settle baseline
    # Pinch horizontally inward (X narrows drastically, Y stays flat)
    pinched_x = [(520.0, 500.0), (800.0, 502.0), (1080.0, 498.0)]
    ev_x = tr_x.feed(pinched_x, now=1.08)
    assert ev_x == "3f_update"
    upd_x = [c for c in stub_x.calls if c[0] == "update"]
    assert upd_x and upd_x[-1][2] == "x", f"Expected horizontal axis='x', got {stub_x.calls}"

    # 2. Pure vertical 3F pinch inward -> axis="y"
    stub_y = _StubResizer()
    tr_y = g.MultiTouchPinchTracker(resizer=stub_y)
    base_pts_y = [(800.0, 150.0), (800.0, 500.0), (800.0, 850.0)]
    tr_y.feed(base_pts_y, now=2.00)
    tr_y.feed(base_pts_y, now=2.04)  # settle baseline
    # Pinch vertically inward (Y narrows drastically, X stays flat)
    pinched_y = [(802.0, 320.0), (800.0, 500.0), (798.0, 680.0)]
    ev_y = tr_y.feed(pinched_y, now=2.08)
    assert ev_y == "3f_update"
    upd_y = [c for c in stub_y.calls if c[0] == "update"]
    assert upd_y and upd_y[-1][2] == "y", f"Expected vertical axis='y', got {stub_y.calls}"

    # 3. Super + 2F Pinch resize mode is wired in _super_touchpad_watcher
    src = (LINUX_DIR / "awnix-gestures").read_text(encoding="utf-8")
    assert 'mode_2f = "PINCH_RESIZE"' in src, "Super+2F layer must support axis-locked 2-finger pinch resize"


def test_libinput_3f_pinch_yields_when_evdev_mt_active_and_thumb_anchored_horizontal_pinch_latches():
    g = _load("awnix_gestures_no_collision_test", "awnix-gestures")
    assert hasattr(g, "_should_libinput_pinch_resize"), "Must gate libinput 3F pinch when evdev MT tracker is live"

    with mock.patch.object(g, "_EVDEV_MT_ACTIVE", True):
        assert g._should_libinput_pinch_resize(3) is False, "libinput 3F pinch must yield to evdev MultiTouchPinchTracker"
    with mock.patch.object(g, "_EVDEV_MT_ACTIVE", False):
        assert g._should_libinput_pinch_resize(3) is True, "libinput 3F pinch should still work as fallback when evdev is off"

    # Thumb-anchored horizontal 3F pinch (left finger stays anchored, right two pull inward horizontally)
    class _StubResizer:
        def __init__(self) -> None:
            self.calls: List[tuple[Any, ...]] = []
        def begin(self) -> None:
            self.calls.append(("begin",))
        def update(self, scale: float, angle: float, **kwargs: Any) -> None:
            self.calls.append(("update", round(scale, 2), kwargs.get("axis", "both")))
        def end(self, scale: float, angle: float) -> bool:
            self.calls.append(("end", round(scale, 2)))
            return True

    stub = _StubResizer()
    tr = g.MultiTouchPinchTracker(resizer=stub)
    base = [(300.0, 500.0), (850.0, 500.0), (1150.0, 500.0)]
    tr.feed(base, now=1.00)
    tr.feed(base, now=1.04)
    # Left thumb anchored at 300; fingers 2 & 3 pull left by 160px -> drx large, slight centroid shift dx_c
    pinched = [(300.0, 500.0), (700.0, 502.0), (960.0, 498.0)]
    ev = tr.feed(pinched, now=1.08)
    assert ev == "3f_update", f"Thumb-anchored horizontal 3F pinch must latch, got {ev}"
    upd = [c for c in stub.calls if c[0] == "update"]
    assert upd and upd[-1][2] == "x", f"Expected axis='x' on thumb-anchored horizontal pinch, got {stub.calls}"

    # Parallel 3F horizontal workspace swipe (all 3 fingers translate +220px together, drx=0) must NOT latch!
    stub2 = _StubResizer()
    tr2 = g.MultiTouchPinchTracker(resizer=stub2)
    tr2.feed(base, now=2.00)
    tr2.feed(base, now=2.04)
    swiped = [(520.0, 500.0), (1070.0, 500.0), (1370.0, 500.0)]
    assert tr2.feed(swiped, now=2.08) is None, "Parallel 3F workspace swipe must NEVER trigger pinch"


def test_3f_swipe_down_dismisses_open_special_overlay_and_commits_natural_swipes():
    g = _load("awnix_gestures_special_dismiss_test", "awnix-gestures")

    # Natural deliberate 66px downward swipe should commit (while tiny 45px accidental brush still returns False)
    assert g.should_commit_swipe_down(45.0, 5.0, 2.0) is False
    assert g.should_commit_swipe_down(66.0, 10.0, 4.0) is True, "Natural 66px 3F swipe down must commit"

    dispatches: List[tuple[Any, ...]] = []
    osds: List[str] = []

    def fake_hypr_json(args: List[str]) -> Any:
        if args == ["monitors"]:
            return [{"name": "eDP-1", "focused": True, "specialWorkspace": {"id": -96, "name": "special:hotbar"}}]
        if args == ["activewindow"]:
            return {"address": "0x55aebdbeb980", "class": "chrome-127.0.0.1__decisions-Default", "workspace": {"id": -96, "name": "special:hotbar"}}
        return []

    with mock.patch.object(g, "_scrubber_is_visible", return_value=False), \
         mock.patch.object(g, "_is_super_held", return_value=False), \
         mock.patch.object(g, "_has_workspace_fullscreen", return_value=False), \
         mock.patch.object(g, "_hypr_json", side_effect=fake_hypr_json), \
         mock.patch.object(g, "hypr_dispatch", side_effect=lambda *a: dispatches.append(a)), \
         mock.patch.object(g, "_osd", side_effect=lambda msg: osds.append(msg)), \
         mock.patch.object(g, "load_config", return_value={}):
        # Even a modest 52px downward 3F swipe MUST dismiss an open special:hotbar overlay immediately!
        g.trigger_swipe(3, -10.0, 52.0)

    assert ("togglespecialworkspace", "hotbar") in dispatches, (
        f"3F swipe down must dismiss open special:hotbar overlay immediately, got {dispatches}"
    )


def test_decision_center_has_close_button_escape_key_and_close_api():
    src = (LINUX_DIR / "awnix-mission-control-server").read_text(encoding="utf-8")
    dec_block = src.split("<title>AitherOS — Decision Center</title>")[1].split("</html>")[0]
    assert 'id="btnClose"' in dec_block, "Decision Center header must have an explicit ✕ Close button"
    assert "closeDecisionsWindow" in dec_block or "window.close()" in dec_block, "Decision Center must implement close action"
    assert "Escape" in dec_block, "Decision Center must close on Escape key"
    assert '"/api/decisions/close"' in src, "awnix-mission-control-server must expose POST /api/decisions/close fallback"
