"""Unit and regression tests for awnix-desktop-canvas Note & Pinned Screenshot interactivity."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load_canvas():
    path = LINUX_DIR / "awnix-desktop-canvas"
    loader = importlib.machinery.SourceFileLoader("awnix_desktop_canvas_inter_mod", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_point_hits_body_detects_notes_and_pins_and_blocks_canvas_steal():
    cv = _load_canvas()
    assert hasattr(cv, "point_hits_body"), "point_hits_body helper required to guard canvas click/drag from card hit areas"
    bodies = {
        "note:0529dc72": {"x": 296.0, "y": 257.0, "w": 270.0, "h": 165.0},
        "pin:f29b1fa1": {"x": 728.0, "y": 323.0, "w": 280.0, "h": 210.0},
    }
    assert cv.point_hits_body(bodies, 350.0, 310.0) == "note:0529dc72"
    assert cv.point_hits_body(bodies, 820.0, 420.0) == "pin:f29b1fa1"
    assert cv.point_hits_body(bodies, 100.0, 100.0) is None
    assert cv.point_hits_body(bodies, 1400.0, 700.0) is None


def test_canvas_click_and_ink_begin_guard_cards_before_globe_and_keyboard_reset():
    src = (LINUX_DIR / "awnix-desktop-canvas").read_text(encoding="utf-8")

    # 1. _on_canvas_click must check _is_point_on_card / point_hits_body BEFORE resetting keyboard mode
    click_fn = src.split("def _on_canvas_click(")[1].split("\n    def ")[0]
    guard_pos = click_fn.find("_is_point_on_card(")
    reset_pos = click_fn.find("_set_canvas_keyboard_mode(False)")
    assert guard_pos != -1, "_on_canvas_click must guard clicks inside notes/pins before dropping keyboard focus"
    assert reset_pos != -1 and guard_pos < reset_pos, (
        "_on_canvas_click must check _is_point_on_card BEFORE calling _set_canvas_keyboard_mode(False)!"
    )

    # 2. _on_ink_begin must guard card areas BEFORE globe dragging hijacks pin/note drags
    ink_fn = src.split("def _on_ink_begin(")[1].split("\n    def ")[0]
    ink_guard_pos = ink_fn.find("_is_point_on_card(")
    globe_drag_pos = ink_fn.find("_globe_dragging = True")
    assert ink_guard_pos != -1, "_on_ink_begin must check _is_point_on_card before starting globe drag or ink stroke"
    assert globe_drag_pos != -1 and ink_guard_pos < globe_drag_pos, (
        "_on_ink_begin must check _is_point_on_card BEFORE setting _globe_dragging = True!"
    )


def test_note_prearms_wayland_keyboard_on_hover_and_claims_click():
    src = (LINUX_DIR / "awnix-desktop-canvas").read_text(encoding="utf-8")
    # Must preserve default KeyboardMode.NONE for Pillar 14 floating-window focus invariant
    assert "LayerShell.set_keyboard_mode(win, LayerShell.KeyboardMode.NONE)" in src
    # Must pre-arm ON_DEMAND on pointer hover over note card so Wayland grants wl_keyboard on first click
    note_fn = src.split("def _mount_note(")[1].split("\n    def ")[0]
    assert "EventControllerMotion" in note_fn, "_mount_note must pre-arm ON_DEMAND on pointer enter for Hyprland Wayland"
    assert "EventSequenceState.CLAIMED" in note_fn, "_mount_note click must claim sequence so fixed_click never steals focus"


def test_pin_card_supports_body_drag_zoom_and_clipboard_copy():
    cv = _load_canvas()
    assert hasattr(cv, "copy_image_to_clipboard"), "copy_image_to_clipboard helper required for pinned screenshots"
    assert hasattr(cv, "pin_card_dimensions"), "pin_card_dimensions helper required for zoom toggle"
    assert cv.pin_card_dimensions({"kind": "image", "zoomed": False}) == (280, 210)
    assert cv.pin_card_dimensions({"kind": "image", "zoomed": True}) == (620, 440)
    assert cv.pin_card_dimensions({"kind": "link"}) == (270, 105)

    src = (LINUX_DIR / "awnix-desktop-canvas").read_text(encoding="utf-8")
    pin_fn = src.split("def _mount_pin(")[1].split("\n    def ")[0]
    assert "_attach_physics_drag" in pin_fn
    assert "Copy" in pin_fn, "Pinned screenshot card must offer one-click Copy"
    assert "Zoom" in pin_fn or "toggle_zoom" in pin_fn, "Pinned screenshot card must support Zoom toggle"
    # Verify drag attaches to image/body as well as header
    assert "pic" in pin_fn and "drag" in pin_fn
    drag_fn = src.split("def _attach_physics_drag(")[1].split("\n    def ")[0]
    assert "EventSequenceState.CLAIMED" in drag_fn, "Card drag must claim gesture so globe/ink never steals it"
    assert "min_x" not in drag_fn or "240.0" not in drag_fn, "Cards should be freely draggable across the canvas"
