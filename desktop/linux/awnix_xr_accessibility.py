#!/usr/bin/env python3
"""awnix_xr_accessibility — OS-Level Hands-Free Accessibility Engine (Eyes / Head / Mouth).

Built specifically for disabled and zero-hand computer & game control on awnix / AitherOS.
Zero heavy third-party dependencies — pure Python standard library.

Supported Presets:
  - ``eyes-only``: Gaze cursor + configurable dwell-to-click (cancel on saccade, 0..1 progress)
    + intentional left-wink (left-click) / right-wink (right-click)
    + deliberate double-blink (double-click or drag toggle)
    + gaze screen-edge scroll + 4-direction edge/glance actions.
  - ``eyes-head``: Gaze + head-assisted cursor precision, head nod (approve/click/Enter),
    head shake (dismiss/rclick/Esc), head tilt L/R (prev/next tab or strafe), head pitch scroll.
  - ``eyes-mouth``: Gaze cursor + mouth-open/jaw-drop (click / hold-to-drag),
    smile/cheek-raise (right-click), lip-pucker (double-click / toggle Whisper dictation),
    brow-raise hold (pause/resume rest lock).
  - ``full-face``: Combines eyes + head + mouth with per-gesture enable & custom action remapping.

Anti-Fatigue & Anti-Midas-Touch Safety Guarantees:
  - Involuntary blink rejection: bilateral blinks shorter than ``min_intentional_blink_s``
    (default 0.22s) never trigger clicks or reset active dwell progress.
  - Hands-free Pause / Rest safety mode: sustained bilateral eye-close (>= 1.1s),
    deliberate triple-blink, or sustained brow-raise toggles ``paused=True``
    (zero accidental clicks while reading or watching video) and the same gesture unpauses.
  - Dual output modes: ``desktop`` (Wayland pointer/click/drag/scroll/voice/window actions)
    and ``game`` (gaze-aim/camera, WASD movement, jump/confirm, fire/interact, cancel/menu).
"""
from __future__ import annotations

import collections
import copy
import math
import os
import threading
import time
from typing import Any, Deque, Dict, Iterable, List, Optional, Sequence, Tuple

os.environ.setdefault("MALLOC_ARENA_MAX", "2")

ACCESSIBILITY_PRESETS: Tuple[str, ...] = ("eyes-only", "eyes-head", "eyes-mouth", "full-face")
OUTPUT_MODES: Tuple[str, ...] = ("desktop", "game")

# Features enabled by each preset before per-gesture user toggles are applied.
PRESET_FEATURES: Dict[str, frozenset[str]] = {
    "eyes-only": frozenset({
        "gaze_cursor",
        "dwell_click",
        "wink_left",
        "wink_right",
        "double_blink",
        "edge_scroll",
        "edge_glance",
        "brow_raise_pause",
    }),
    "eyes-head": frozenset({
        "gaze_cursor",
        "head_cursor_assist",
        "dwell_click",
        "edge_scroll",
        "head_nod",
        "head_shake",
        "head_tilt_left",
        "head_tilt_right",
        "head_pitch_scroll",
        "brow_raise_pause",
    }),
    "eyes-mouth": frozenset({
        "gaze_cursor",
        "dwell_click",
        "edge_scroll",
        "mouth_open",
        "mouth_drag",
        "smile",
        "pucker",
        "brow_raise_pause",
    }),
    "full-face": frozenset({
        "gaze_cursor",
        "head_cursor_assist",
        "dwell_click",
        "wink_left",
        "wink_right",
        "double_blink",
        "edge_scroll",
        "edge_glance",
        "head_nod",
        "head_shake",
        "head_tilt_left",
        "head_tilt_right",
        "head_pitch_scroll",
        "mouth_open",
        "mouth_drag",
        "smile",
        "pucker",
        "brow_raise_pause",
    }),
}

DEFAULT_ACCESSIBILITY_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "preset": "eyes-only",
    "output_mode": "desktop",
    "paused": False,
    # Dwell-to-click
    "dwell_enabled": True,
    "dwell_ms": 750,
    "dwell_radius": 0.045,
    "dwell_cooldown_s": 0.65,
    # Gaze & head cursor smoothing/assist
    "gaze_cursor_enabled": True,
    "gaze_smoothing": 0.35,
    "head_cursor_assist": True,
    "head_cursor_gain": 0.012,
    # Screen-edge scroll & 4-direction glance actions
    "edge_scroll_enabled": True,
    "edge_margin": 0.08,
    "edge_scroll_interval_s": 0.14,
    "edge_glance_enabled": True,
    "edge_glance_hold_s": 0.80,
    "game_move_interval_s": 0.12,
    # Anti-fatigue & anti-Midas-touch safety parameters
    "min_intentional_blink_s": 0.22,
    "min_wink_s": 0.18,
    "max_wink_s": 1.00,
    "double_blink_window_s": 0.95,
    "triple_blink_window_s": 1.60,
    "pause_eye_close_s": 1.10,
    "pause_brow_hold_s": 0.90,
    "pause_cooldown_s": 1.00,
    # Facial gesture thresholds
    "blink_threshold": 0.55,
    "blink_release_threshold": 0.35,
    "mouth_open_threshold": 0.45,
    "mouth_hold_drag_s": 0.55,
    "smile_threshold": 0.55,
    "pucker_threshold": 0.55,
    "brow_raise_threshold": 0.55,
    # Head gesture thresholds
    "head_nod_deg": 10.0,
    "head_shake_deg": 12.0,
    "head_tilt_deg": 14.0,
    "head_pitch_scroll_deg": 12.0,
    "head_pitch_scroll_hold_s": 0.35,
    "gesture_cooldown_s": 0.50,
    # Per-gesture enable flags (editable in UI/config, especially useful in full-face)
    "gestures_enabled": {
        "dwell_click": True,
        "wink_left": True,
        "wink_right": True,
        "double_blink": True,
        "edge_scroll": True,
        "edge_glance": True,
        "head_nod": True,
        "head_shake": True,
        "head_tilt_left": True,
        "head_tilt_right": True,
        "head_pitch_scroll": True,
        "mouth_open": True,
        "mouth_drag": True,
        "smile": True,
        "pucker": True,
        "brow_raise_pause": True,
    },
    # Editable key/action remapping per output mode
    "bindings": {
        "desktop": {
            "dwell_click": "pointer.click",
            "wink_left": "pointer.click",
            "wink_right": "pointer.rclick",
            "double_blink": "pointer.dblclick",
            "glance_up": "pointer.scroll_up",
            "glance_down": "pointer.scroll_down",
            "glance_left": "workspace.prev",
            "glance_right": "workspace.next",
            "head_nod": "decision.approve",
            "head_shake": "decision.dismiss",
            "head_tilt_left": "layer.prev",
            "head_tilt_right": "layer.next",
            "mouth_open": "pointer.click",
            "smile": "pointer.rclick",
            "pucker": "voice.dictate",
            "brow_raise": "accessibility.toggle_pause",
        },
        "game": {
            "dwell_click": "pointer.click",
            "wink_left": "pointer.click",
            "wink_right": "pointer.rclick",
            "double_blink": "key:e",
            "glance_up": "key:w",
            "glance_down": "key:s",
            "glance_left": "key:a",
            "glance_right": "key:d",
            "head_nod": "key:space",
            "head_shake": "key:Escape",
            "head_tilt_left": "key:a",
            "head_tilt_right": "key:d",
            "mouth_open": "key:space",
            "smile": "pointer.rclick",
            "pucker": "key:r",
            "brow_raise": "accessibility.toggle_pause",
        },
    },
}


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    if not math.isfinite(val):
        return lo
    return lo if val < lo else (hi if val > hi else val)


def _deep_merge_dict(base: Dict[str, Any], patch: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge_dict(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _pt_xyz(pt: Any) -> Tuple[float, float, float]:
    if isinstance(pt, dict):
        return (
            float(pt.get("x", 0.0)),
            float(pt.get("y", 0.0)),
            float(pt.get("z", 0.0)),
        )
    if isinstance(pt, (list, tuple)):
        x = float(pt[0]) if len(pt) >= 1 else 0.0
        y = float(pt[1]) if len(pt) >= 2 else 0.0
        z = float(pt[2]) if len(pt) >= 3 else 0.0
        return (x, y, z)
    return (0.0, 0.0, 0.0)


def _dist2d(a: Tuple[float, float, float], b: Tuple[float, float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _mean_pt(pts: Sequence[Tuple[float, float, float]]) -> Tuple[float, float, float]:
    n = max(1, len(pts))
    return (
        sum(p[0] for p in pts) / n,
        sum(p[1] for p in pts) / n,
        sum(p[2] for p in pts) / n,
    )


def _first_float(d: Dict[str, Any], keys: Sequence[str], default: float = 0.0) -> float:
    for k in keys:
        if k in d and d[k] is not None:
            try:
                v = float(d[k])
                if math.isfinite(v):
                    return v
            except (TypeError, ValueError):
                pass
    return default


def extract_face_signals(landmarks_or_signals: Any) -> Dict[str, float]:
    """Extract normalized face accessibility signals from 478-pt FaceLandmarker points or a signal dict.

    Accepts:
      - A list/tuple of 478 MediaPipe FaceLandmarker points (each ``[x, y, z]`` or ``{"x", "y", "z"}``).
        (Gracefully supports 468-pt meshes without iris landmarks by falling back to eye centers.)
      - A pre-computed signal dict (snake_case or camelCase keys), or a wrapper dict containing
        ``landmarks_478`` / ``landmarks`` / ``faceLandmarks`` / ``signals`` / ``face``.

    Returns a normalized dict with keys:
      ``gaze_nx``, ``gaze_ny``, ``blink_l``, ``blink_r``, ``ear_l``, ``ear_r``,
      ``mouth_open``, ``mar``, ``smile``, ``smile_ratio``, ``pucker``, ``pucker_ratio``,
      ``brow_raise``, ``brow_ratio``, ``head_yaw``, ``head_pitch``, ``head_roll``.
    """
    if isinstance(landmarks_or_signals, dict):
        for nested_key in ("landmarks_478", "landmarks", "faceLandmarks", "face_landmarks"):
            if isinstance(landmarks_or_signals.get(nested_key), (list, tuple)) and len(landmarks_or_signals[nested_key]) >= 468:
                extracted = extract_face_signals(landmarks_or_signals[nested_key])
                # Allow explicit signal overrides alongside landmarks if present
                for k in (
                    "gaze_nx", "gaze_ny", "blink_l", "blink_r", "mouth_open",
                    "smile", "pucker", "brow_raise", "head_yaw", "head_pitch", "head_roll",
                ):
                    if k in landmarks_or_signals and landmarks_or_signals[k] is not None:
                        extracted[k] = float(landmarks_or_signals[k])
                return extracted
        src = landmarks_or_signals
        if isinstance(src.get("signals"), dict):
            src = src["signals"]
        elif isinstance(src.get("face"), dict):
            src = src["face"]

        gaze_nx = _clamp(_first_float(src, ("gaze_nx", "gazeNx", "nx", "x"), 0.5), 0.0, 1.0)
        gaze_ny = _clamp(_first_float(src, ("gaze_ny", "gazeNy", "ny", "y"), 0.5), 0.0, 1.0)
        blink_l = _clamp(_first_float(src, ("blink_l", "blinkL", "left_blink", "eyeBlinkLeft"), 0.0), 0.0, 1.0)
        blink_r = _clamp(_first_float(src, ("blink_r", "blinkR", "right_blink", "eyeBlinkRight"), 0.0), 0.0, 1.0)
        ear_l = _first_float(src, ("ear_l", "earL"), max(0.02, 0.30 - 0.22 * blink_l))
        ear_r = _first_float(src, ("ear_r", "earR"), max(0.02, 0.30 - 0.22 * blink_r))
        mouth_open = _clamp(_first_float(src, ("mouth_open", "mouthOpen", "jawOpen", "jaw_open"), 0.0), 0.0, 1.0)
        mar = _first_float(src, ("mar",), 0.06 + 0.42 * mouth_open)
        smile = _clamp(_first_float(src, ("smile", "mouthSmile", "cheek_raise"), 0.0), 0.0, 1.0)
        smile_ratio = _first_float(src, ("smile_ratio", "smileRatio"), 0.54 + 0.22 * smile)
        pucker = _clamp(_first_float(src, ("pucker", "lip_pucker", "lipPucker", "mouthPucker"), 0.0), 0.0, 1.0)
        pucker_ratio = _first_float(src, ("pucker_ratio", "puckerRatio"), 0.54 - 0.20 * pucker)
        brow_raise = _clamp(_first_float(src, ("brow_raise", "browRaise", "browInnerUp"), 0.0), 0.0, 1.0)
        brow_ratio = _first_float(src, ("brow_ratio", "browRatio"), 0.14 + 0.10 * brow_raise)
        head_yaw = _clamp(_first_float(src, ("head_yaw", "headYaw", "yaw", "yaw_deg"), 0.0), -80.0, 80.0)
        head_pitch = _clamp(_first_float(src, ("head_pitch", "headPitch", "pitch", "pitch_deg"), 0.0), -80.0, 80.0)
        head_roll = _clamp(_first_float(src, ("head_roll", "headRoll", "roll", "roll_deg"), 0.0), -80.0, 80.0)
        return {
            "gaze_nx": round(gaze_nx, 4),
            "gaze_ny": round(gaze_ny, 4),
            "blink_l": round(blink_l, 4),
            "blink_r": round(blink_r, 4),
            "ear_l": round(ear_l, 4),
            "ear_r": round(ear_r, 4),
            "mouth_open": round(mouth_open, 4),
            "mar": round(mar, 4),
            "smile": round(smile, 4),
            "smile_ratio": round(smile_ratio, 4),
            "pucker": round(pucker, 4),
            "pucker_ratio": round(pucker_ratio, 4),
            "brow_raise": round(brow_raise, 4),
            "brow_ratio": round(brow_ratio, 4),
            "head_yaw": round(head_yaw, 3),
            "head_pitch": round(head_pitch, 3),
            "head_roll": round(head_roll, 3),
        }

    if not isinstance(landmarks_or_signals, (list, tuple)) or len(landmarks_or_signals) < 468:
        raise ValueError("extract_face_signals requires a 478-point landmark sequence (min 468) or a face signal dict")

    pts = [_pt_xyz(p) for p in landmarks_or_signals]
    has_iris = len(pts) >= 478

    # Eye corners & lids (MediaPipe FaceLandmarker canonical indices)
    l_outer, l_inner = pts[33], pts[133]
    l_up, l_dn = pts[159], pts[145]
    r_inner, r_outer = pts[362], pts[263]
    r_up, r_dn = pts[386], pts[374]

    l_eye_w = max(1e-5, _dist2d(l_outer, l_inner))
    r_eye_w = max(1e-5, _dist2d(r_inner, r_outer))
    l_eye_h = _dist2d(l_up, l_dn)
    r_eye_h = _dist2d(r_up, r_dn)

    ear_l = l_eye_h / l_eye_w
    ear_r = r_eye_h / r_eye_w
    blink_l = _clamp((0.26 - ear_l) / 0.16, 0.0, 1.0)
    blink_r = _clamp((0.26 - ear_r) / 0.16, 0.0, 1.0)

    # Iris gaze (468..472 left iris, 473..477 right iris)
    if has_iris:
        l_iris = _mean_pt(pts[468:473])
        r_iris = _mean_pt(pts[473:478])
    else:
        l_iris = _mean_pt((l_outer, l_inner, l_up, l_dn))
        r_iris = _mean_pt((r_inner, r_outer, r_up, r_dn))

    def _eye_gaze_ratio(
        iris: Tuple[float, float, float],
        c0: Tuple[float, float, float],
        c1: Tuple[float, float, float],
        up: Tuple[float, float, float],
        dn: Tuple[float, float, float],
    ) -> Tuple[float, float]:
        x_lo, x_hi = min(c0[0], c1[0]), max(c0[0], c1[0])
        y_lo, y_hi = min(up[1], dn[1]), max(up[1], dn[1])
        rx = (iris[0] - x_lo) / max(1e-5, x_hi - x_lo)
        ry = (iris[1] - y_lo) / max(1e-5, y_hi - y_lo)
        # Gentle expansion from anatomical iris travel box into [0, 1] screen coords
        gx = _clamp(0.5 + (rx - 0.5) * 1.4, 0.0, 1.0)
        gy = _clamp(0.5 + (ry - 0.5) * 1.4, 0.0, 1.0)
        return gx, gy

    gx_l, gy_l = _eye_gaze_ratio(l_iris, l_outer, l_inner, l_up, l_dn)
    gx_r, gy_r = _eye_gaze_ratio(r_iris, r_inner, r_outer, r_up, r_dn)

    # Weight gaze by eyelid openness so a unilateral wink does not pull the cursor
    w_l = max(0.05, 1.0 - blink_l)
    w_r = max(0.05, 1.0 - blink_r)
    w_sum = w_l + w_r
    gaze_nx = _clamp((gx_l * w_l + gx_r * w_r) / w_sum, 0.0, 1.0)
    gaze_ny = _clamp((gy_l * w_l + gy_r * w_r) / w_sum, 0.0, 1.0)

    # Mouth geometry: inner lips (13, 14) & corners (61, 291)
    lip_top, lip_bot = pts[13], pts[14]
    mouth_l, mouth_r = pts[61], pts[291]
    mouth_w = max(1e-5, _dist2d(mouth_l, mouth_r))
    mouth_h = _dist2d(lip_top, lip_bot)
    mar = mouth_h / mouth_w
    mouth_open = _clamp((mar - 0.10) / 0.35, 0.0, 1.0)

    # Inter-ocular outer distance for scale-invariant ratios
    eye_span = max(1e-5, _dist2d(l_outer, r_outer))
    smile_ratio = mouth_w / eye_span
    lip_mid_y = 0.5 * (lip_top[1] + lip_bot[1])
    corner_mid_y = 0.5 * (mouth_l[1] + mouth_r[1])
    corner_lift = (lip_mid_y - corner_mid_y) / eye_span
    smile_w_score = _clamp((smile_ratio - 0.58) / 0.16, 0.0, 1.0)
    smile_lift_score = _clamp((corner_lift - 0.01) / 0.05, 0.0, 1.0)
    smile_raw = max(smile_w_score, 0.6 * smile_w_score + 0.5 * smile_lift_score)
    if mar > 0.45 and smile_w_score < 0.5:
        smile_raw *= 0.45
    smile = _clamp(smile_raw, 0.0, 1.0)

    # Lip pucker: narrow mouth width without wide jaw-drop
    pucker_ratio = smile_ratio
    pucker_raw = _clamp((0.48 - pucker_ratio) / 0.16, 0.0, 1.0)
    if mar > 0.45:
        pucker_raw *= 0.3
    pucker = _clamp(pucker_raw, 0.0, 1.0)

    # Brow raise: brow-to-upper-lid vertical separation normalized by eye_span
    l_brow = pts[105]
    r_brow = pts[334]
    brow_sep_l = (l_up[1] - l_brow[1]) / eye_span
    brow_sep_r = (r_up[1] - r_brow[1]) / eye_span
    brow_ratio = 0.5 * (brow_sep_l + brow_sep_r)
    brow_raise = _clamp((brow_ratio - 0.16) / 0.08, 0.0, 1.0)

    # Head pose (yaw, pitch, roll) in degrees
    nose = pts[1]
    forehead = pts[10]
    chin = pts[152]
    cheek_l = pts[234]
    cheek_r = pts[454]

    # Roll: eye-line angle (positive = right ear down / clockwise tilt)
    head_roll = _clamp(math.degrees(math.atan2(r_outer[1] - l_outer[1], r_outer[0] - l_outer[0])), -65.0, 65.0)

    # Yaw: nose horizontal offset relative to cheek/eye midpoint
    face_mid_x = 0.5 * (cheek_l[0] + cheek_r[0]) if _dist2d(cheek_l, cheek_r) > 1e-4 else 0.5 * (l_outer[0] + r_outer[0])
    face_half_w = max(1e-5, 0.5 * max(_dist2d(cheek_l, cheek_r), eye_span))
    yaw_2d = ((nose[0] - face_mid_x) / face_half_w) * 65.0
    head_yaw = _clamp(yaw_2d, -65.0, 65.0)

    # Pitch: nose vertical shift relative to eye line & forehead-chin height (positive = looking up)
    eye_mid_y = 0.5 * (l_outer[1] + r_outer[1])
    face_h = max(1e-5, abs(chin[1] - forehead[1]) if abs(chin[1] - forehead[1]) > 1e-4 else eye_span * 1.45)
    rel_nose_y = ((nose[1] - eye_mid_y) / face_h) - 0.16
    head_pitch = _clamp(-rel_nose_y * 120.0, -65.0, 65.0)

    return {
        "gaze_nx": round(gaze_nx, 4),
        "gaze_ny": round(gaze_ny, 4),
        "blink_l": round(blink_l, 4),
        "blink_r": round(blink_r, 4),
        "ear_l": round(ear_l, 4),
        "ear_r": round(ear_r, 4),
        "mouth_open": round(mouth_open, 4),
        "mar": round(mar, 4),
        "smile": round(smile, 4),
        "smile_ratio": round(smile_ratio, 4),
        "pucker": round(pucker, 4),
        "pucker_ratio": round(pucker_ratio, 4),
        "brow_raise": round(brow_raise, 4),
        "brow_ratio": round(brow_ratio, 4),
        "head_yaw": round(head_yaw, 3),
        "head_pitch": round(head_pitch, 3),
        "head_roll": round(head_roll, 3),
    }


def resolve_binding_action(binding: Any, *, dragging: bool = False) -> Tuple[Optional[Dict[str, Any]], Optional[bool]]:
    """Convert a remappable binding string/dict into a SpatialGestureBus payload.

    Returns ``(bus_payload_or_none, new_dragging_state_or_none)``.
    """
    if not binding:
        return (None, None)
    if isinstance(binding, dict):
        return (copy.deepcopy(binding), None)
    spec = str(binding).strip()
    if not spec or spec.lower() in ("none", "disabled", "noop"):
        return (None, None)

    low = spec.lower()
    if low == "pointer.drag_toggle":
        next_drag = not dragging
        return ({"action": "pointer.down" if next_drag else "pointer.up", "button": "left"}, next_drag)
    if low == "pointer.scroll_up":
        return ({"action": "pointer.scroll", "dx": 0.0, "dy": -1.5}, None)
    if low == "pointer.scroll_down":
        return ({"action": "pointer.scroll", "dx": 0.0, "dy": 1.5}, None)
    if low == "pointer.scroll_left":
        return ({"action": "pointer.scroll", "dx": -1.5, "dy": 0.0}, None)
    if low == "pointer.scroll_right":
        return ({"action": "pointer.scroll", "dx": 1.5, "dy": 0.0}, None)
    if low.startswith("key:"):
        raw_key = spec[4:].strip()
        if not raw_key:
            return (None, None)
        if "+" in raw_key:
            parts = [p.strip() for p in raw_key.split("+") if p.strip()]
            key = parts[-1]
            mods = " ".join(p.upper() for p in parts[:-1])
        else:
            mods = ""
            key = raw_key
        return ({"action": "input.shortcut", "mods": mods, "key": key}, None)
    if low.startswith("macro:"):
        return ({"action": "macro.run", "id": spec[6:].strip()}, None)
    if low.startswith("preset:"):
        return ({"action": "exec.preset", "preset": spec[7:].strip()}, None)
    if low == "accessibility.toggle_pause":
        return ({"action": "accessibility.toggle_pause"}, None)
    return ({"action": spec}, None)


class AccessibilityEngine:
    """Stateful, thread-safe OS-level Hands-Free Accessibility engine."""

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self._lock = threading.Lock()
        self._cfg: Dict[str, Any] = _deep_merge_dict(DEFAULT_ACCESSIBILITY_CONFIG, config or {})
        self._normalize_cfg_locked()

        # Cursor & dwell state
        self._cursor_initialized = False
        self._cursor_x = 0.5
        self._cursor_y = 0.5
        self._last_sent_x = -1.0
        self._last_sent_y = -1.0

        self._dwell_anchor_x = 0.5
        self._dwell_anchor_y = 0.5
        self._dwell_anchor_t: Optional[float] = None
        self._dwell_progress = 0.0
        self._last_dwell_fire_t = -1e9
        self._dwell_needs_move_or_cooldown = False

        # Eye blink / wink / pause-safety state
        self._left_closed = False
        self._right_closed = False
        self._bilateral_start_t: Optional[float] = None
        self._bilateral_pause_latched = False
        self._wink_l_start_t: Optional[float] = None
        self._wink_r_start_t: Optional[float] = None
        self._intentional_blinks: Deque[float] = collections.deque(maxlen=8)
        self._last_pause_toggle_t = -1e9
        self._last_wink_t = -1e9
        self._last_double_blink_t = -1e9

        # Edge scroll & glance state
        self._last_edge_scroll_t = -1e9
        self._glance_dir = ""
        self._glance_start_t: Optional[float] = None
        self._glance_latched = False
        self._last_game_move_t = -1e9

        # Head pose state
        self._head_calibrated = False
        self._head_origin_yaw = 0.0
        self._head_origin_pitch = 0.0
        self._head_origin_roll = 0.0
        self._head_last_yaw = 0.0
        self._head_last_pitch = 0.0
        self._head_last_roll = 0.0
        self._head_history: Deque[Tuple[float, float, float, float]] = collections.deque(maxlen=64)
        self._last_head_gesture_t = -1e9
        self._tilt_latched_side = 0
        self._pitch_scroll_start_t: Optional[float] = None
        self._last_pitch_scroll_t = -1e9

        # Mouth & brow state
        self._mouth_active = False
        self._mouth_start_t: Optional[float] = None
        self._mouth_drag_started = False
        self._smile_latched = False
        self._last_smile_t = -1e9
        self._pucker_latched = False
        self._last_pucker_t = -1e9
        self._brow_start_t: Optional[float] = None
        self._brow_pause_latched = False

        # Drag state & telemetry
        self._dragging = False
        self._last_signals: Dict[str, float] = {}
        self._last_triggered: List[str] = []
        self._recent_events: Deque[Dict[str, Any]] = collections.deque(maxlen=30)

    def _normalize_cfg_locked(self) -> None:
        if self._cfg.get("preset") not in ACCESSIBILITY_PRESETS:
            self._cfg["preset"] = "eyes-only"
        if self._cfg.get("output_mode") not in OUTPUT_MODES:
            self._cfg["output_mode"] = "desktop"
        self._cfg["enabled"] = bool(self._cfg.get("enabled", False))
        self._cfg["paused"] = bool(self._cfg.get("paused", False))
        self._cfg["dwell_ms"] = max(150, min(3000, int(self._cfg.get("dwell_ms", 750))))
        self._cfg["dwell_radius"] = max(0.01, min(0.25, float(self._cfg.get("dwell_radius", 0.045))))
        self._cfg["gaze_smoothing"] = max(0.05, min(1.0, float(self._cfg.get("gaze_smoothing", 0.35))))
        self._cfg["min_intentional_blink_s"] = max(0.08, min(0.8, float(self._cfg.get("min_intentional_blink_s", 0.22))))
        self._cfg["pause_eye_close_s"] = max(0.5, min(4.0, float(self._cfg.get("pause_eye_close_s", 1.10))))
        self._cfg["pause_brow_hold_s"] = max(0.4, min(3.0, float(self._cfg.get("pause_brow_hold_s", 0.90))))

    def config(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._cfg)

    def apply_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            p = dict(patch or {})
            if p.pop("toggle_pause", False):
                p["paused"] = not bool(self._cfg.get("paused", False))
            if p.pop("recenter", False):
                self._recenter_head_locked()
            self._cfg = _deep_merge_dict(self._cfg, p)
            self._normalize_cfg_locked()
            if self._cfg["paused"] or not self._cfg["enabled"]:
                self._dwell_anchor_t = None
                self._dwell_progress = 0.0
            return self._status_locked()

    def set_paused(self, paused: bool) -> Dict[str, Any]:
        return self.apply_config({"paused": bool(paused)})

    def recenter_head(self) -> Dict[str, float]:
        with self._lock:
            return self._recenter_head_locked()

    def _recenter_head_locked(self) -> Dict[str, float]:
        self._head_origin_yaw = self._head_last_yaw
        self._head_origin_pitch = self._head_last_pitch
        self._head_origin_roll = self._head_last_roll
        self._head_calibrated = True
        self._head_history.clear()
        self._tilt_latched_side = 0
        self._pitch_scroll_start_t = None
        return {
            "yaw": round(self._head_origin_yaw, 2),
            "pitch": round(self._head_origin_pitch, 2),
            "roll": round(self._head_origin_roll, 2),
        }

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return self._status_locked()

    def _status_locked(self) -> Dict[str, Any]:
        preset = str(self._cfg["preset"])
        output_mode = str(self._cfg["output_mode"])
        return {
            "ok": True,
            "enabled": bool(self._cfg["enabled"]),
            "paused": bool(self._cfg["paused"]),
            "preset": preset,
            "presets": list(ACCESSIBILITY_PRESETS),
            "output_mode": output_mode,
            "output_modes": list(OUTPUT_MODES),
            "dwell_enabled": bool(self._cfg["dwell_enabled"]),
            "dwell_ms": int(self._cfg["dwell_ms"]),
            "dwell_progress": round(self._dwell_progress, 4),
            "dragging": bool(self._dragging),
            "cursor": {"nx": round(self._cursor_x, 4), "ny": round(self._cursor_y, 4)},
            "active_features": sorted(self._active_features_locked()),
            "gestures_enabled": copy.deepcopy(self._cfg.get("gestures_enabled") or {}),
            "bindings": copy.deepcopy(self._cfg.get("bindings") or {}),
            "safety": {
                "min_intentional_blink_s": self._cfg["min_intentional_blink_s"],
                "pause_eye_close_s": self._cfg["pause_eye_close_s"],
                "pause_brow_hold_s": self._cfg["pause_brow_hold_s"],
            },
            "last_signals": copy.deepcopy(self._last_signals),
            "last_triggered": list(self._last_triggered),
            "recent_events": list(self._recent_events)[-10:],
            "config": copy.deepcopy(self._cfg),
        }

    def _active_features_locked(self) -> set[str]:
        preset = str(self._cfg.get("preset") or "eyes-only")
        allowed = set(PRESET_FEATURES.get(preset, PRESET_FEATURES["eyes-only"]))
        g_en = self._cfg.get("gestures_enabled") or {}
        for feat, is_on in g_en.items():
            if not bool(is_on):
                allowed.discard(feat)
        if not self._cfg.get("dwell_enabled", True):
            allowed.discard("dwell_click")
        if not self._cfg.get("gaze_cursor_enabled", True):
            allowed.discard("gaze_cursor")
        if not self._cfg.get("head_cursor_assist", True):
            allowed.discard("head_cursor_assist")
        if not self._cfg.get("edge_scroll_enabled", True):
            allowed.discard("edge_scroll")
        if not self._cfg.get("edge_glance_enabled", True):
            allowed.discard("edge_glance")
        return allowed

    def _binding_for_locked(self, trigger: str) -> Any:
        mode = str(self._cfg.get("output_mode") or "desktop")
        bmap = (self._cfg.get("bindings") or {}).get(mode) or {}
        return bmap.get(trigger)

    def _emit_binding_locked(
        self,
        trigger: str,
        triggered: List[str],
        actions: List[Dict[str, Any]],
        now: float,
    ) -> None:
        binding = self._binding_for_locked(trigger)
        payload, next_drag = resolve_binding_action(binding, dragging=self._dragging)
        if payload is None:
            return
        if payload.get("action") == "accessibility.toggle_pause":
            self._toggle_pause_locked(trigger, triggered, actions, now)
            return
        if next_drag is not None:
            self._dragging = next_drag
        triggered.append(trigger)
        actions.append(payload)
        self._recent_events.append({
            "ts": round(now, 3),
            "trigger": trigger,
            "action": payload.get("action"),
            "mode": self._cfg["output_mode"],
        })

    def _toggle_pause_locked(
        self,
        reason: str,
        triggered: List[str],
        actions: List[Dict[str, Any]],
        now: float,
    ) -> None:
        if (now - self._last_pause_toggle_t) < float(self._cfg.get("pause_cooldown_s", 1.0)):
            return
        self._last_pause_toggle_t = now
        new_paused = not bool(self._cfg.get("paused", False))
        self._cfg["paused"] = new_paused
        self._dwell_anchor_t = None
        self._dwell_progress = 0.0
        self._intentional_blinks.clear()
        self._glance_dir = ""
        self._glance_start_t = None
        self._pitch_scroll_start_t = None
        if new_paused and self._dragging:
            self._dragging = False
            self._mouth_drag_started = False
            actions.append({"action": "pointer.up", "button": "left"})
        tag = f"pause:{reason}" if new_paused else f"resume:{reason}"
        triggered.append(tag)
        self._recent_events.append({
            "ts": round(now, 3),
            "trigger": tag,
            "action": "accessibility.paused" if new_paused else "accessibility.resumed",
            "mode": self._cfg["output_mode"],
        })

    def process_frame(
        self,
        payload: Any,
        *,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Process one face-tracking frame (478-pt landmarks or signal dict) and return actions."""
        if isinstance(payload, dict) and now is None:
            if payload.get("now") is not None:
                now = float(payload["now"])
            elif payload.get("ts") is not None:
                now = float(payload["ts"])
            elif payload.get("timestamp") is not None:
                ts_val = float(payload["timestamp"])
                now = ts_val / 1000.0 if ts_val > 1e11 else ts_val
        t = time.monotonic() if now is None else float(now)

        sig = extract_face_signals(payload)
        triggered: List[str] = []
        actions: List[Dict[str, Any]] = []

        with self._lock:
            self._last_signals = sig
            if not self._cfg.get("enabled", False):
                self._dwell_progress = 0.0
                self._last_triggered = []
                return {
                    "ok": True,
                    "enabled": False,
                    "paused": bool(self._cfg["paused"]),
                    "preset": self._cfg["preset"],
                    "output_mode": self._cfg["output_mode"],
                    "dwell_progress": 0.0,
                    "dragging": self._dragging,
                    "cursor": {"nx": round(self._cursor_x, 4), "ny": round(self._cursor_y, 4)},
                    "signals": sig,
                    "triggered": [],
                    "actions": [],
                }

            feats = self._active_features_locked()

            # ------------------------------------------------------------------
            # 1. Eye state machine (runs even when paused for hands-free unpause)
            # ------------------------------------------------------------------
            b_hi = float(self._cfg.get("blink_threshold", 0.55))
            b_lo = float(self._cfg.get("blink_release_threshold", 0.35))
            prev_l, prev_r = self._left_closed, self._right_closed
            cur_l = (sig["blink_l"] >= b_hi) if not prev_l else (sig["blink_l"] > b_lo)
            cur_r = (sig["blink_r"] >= b_hi) if not prev_r else (sig["blink_r"] > b_lo)
            self._left_closed = cur_l
            self._right_closed = cur_r

            min_blink_s = float(self._cfg.get("min_intentional_blink_s", 0.22))
            pause_close_s = float(self._cfg.get("pause_eye_close_s", 1.10))
            min_wink_s = float(self._cfg.get("min_wink_s", 0.18))
            max_wink_s = float(self._cfg.get("max_wink_s", 1.00))
            dbl_win_s = float(self._cfg.get("double_blink_window_s", 0.95))
            tri_win_s = float(self._cfg.get("triple_blink_window_s", 1.60))
            cd_s = float(self._cfg.get("gesture_cooldown_s", 0.50))

            bilateral_now = cur_l and cur_r
            was_bilateral = prev_l and prev_r

            if bilateral_now:
                # Cancel any in-progress unilateral wink (both eyes closed -> bilateral blink)
                self._wink_l_start_t = None
                self._wink_r_start_t = None
                if self._bilateral_start_t is None:
                    self._bilateral_start_t = t
                    self._bilateral_pause_latched = False
                elif (not self._bilateral_pause_latched) and (t - self._bilateral_start_t) >= pause_close_s:
                    self._bilateral_pause_latched = True
                    self._toggle_pause_locked("eye_close", triggered, actions, t)
            else:
                if self._bilateral_start_t is not None:
                    dur = t - self._bilateral_start_t
                    was_pause_close = self._bilateral_pause_latched
                    self._bilateral_start_t = None
                    self._bilateral_pause_latched = False
                    # Involuntary blink rejection: ignore bilateral blinks shorter than min_intentional_blink_s
                    if (not was_pause_close) and (dur >= min_blink_s) and (dur < pause_close_s):
                        self._intentional_blinks.append(t)
                        while self._intentional_blinks and (t - self._intentional_blinks[0]) > tri_win_s:
                            self._intentional_blinks.popleft()
                        if len(self._intentional_blinks) >= 3:
                            self._toggle_pause_locked("triple_blink", triggered, actions, t)
                        elif (
                            not self._cfg["paused"]
                            and "double_blink" in feats
                            and len(self._intentional_blinks) >= 2
                            and (self._intentional_blinks[-1] - self._intentional_blinks[-2]) <= dbl_win_s
                            and (t - self._last_double_blink_t) >= cd_s
                        ):
                            self._last_double_blink_t = t
                            self._emit_binding_locked("double_blink", triggered, actions, t)

                # Unilateral winks (only when not paused and not transitioning directly out of bilateral close)
                if not was_bilateral:
                    # Left wink
                    if cur_l and not cur_r:
                        if self._wink_l_start_t is None:
                            self._wink_l_start_t = t
                        self._wink_r_start_t = None
                    elif not cur_l and self._wink_l_start_t is not None:
                        wdur = t - self._wink_l_start_t
                        self._wink_l_start_t = None
                        if (
                            not self._cfg["paused"]
                            and "wink_left" in feats
                            and min_wink_s <= wdur <= max_wink_s
                            and (t - self._last_wink_t) >= cd_s
                        ):
                            self._last_wink_t = t
                            self._emit_binding_locked("wink_left", triggered, actions, t)

                    # Right wink
                    if cur_r and not cur_l:
                        if self._wink_r_start_t is None:
                            self._wink_r_start_t = t
                        self._wink_l_start_t = None
                    elif not cur_r and self._wink_r_start_t is not None:
                        wdur = t - self._wink_r_start_t
                        self._wink_r_start_t = None
                        if (
                            not self._cfg["paused"]
                            and "wink_right" in feats
                            and min_wink_s <= wdur <= max_wink_s
                            and (t - self._last_wink_t) >= cd_s
                        ):
                            self._last_wink_t = t
                            self._emit_binding_locked("wink_right", triggered, actions, t)
                else:
                    self._wink_l_start_t = None
                    self._wink_r_start_t = None

            # ------------------------------------------------------------------
            # 2. Brow-raise hold Pause/Resume safety lock (always active if enabled)
            # ------------------------------------------------------------------
            if "brow_raise_pause" in feats:
                br_thresh = float(self._cfg.get("brow_raise_threshold", 0.55))
                br_hold_s = float(self._cfg.get("pause_brow_hold_s", 0.90))
                if sig["brow_raise"] >= br_thresh:
                    if self._brow_start_t is None:
                        self._brow_start_t = t
                        self._brow_pause_latched = False
                    elif (not self._brow_pause_latched) and (t - self._brow_start_t) >= br_hold_s:
                        self._brow_pause_latched = True
                        self._toggle_pause_locked("brow_raise", triggered, actions, t)
                elif sig["brow_raise"] < br_thresh * 0.65:
                    self._brow_start_t = None
                    self._brow_pause_latched = False

            # Update head origin even while paused so resuming doesn't jump
            if not self._head_calibrated:
                self._head_origin_yaw = sig["head_yaw"]
                self._head_origin_pitch = sig["head_pitch"]
                self._head_origin_roll = sig["head_roll"]
                self._head_calibrated = True
            self._head_last_yaw = sig["head_yaw"]
            self._head_last_pitch = sig["head_pitch"]
            self._head_last_roll = sig["head_roll"]

            # ------------------------------------------------------------------
            # 3. Hard Pause/Rest Safety Gate — ZERO OS/game clicks while paused
            # ------------------------------------------------------------------
            if self._cfg["paused"]:
                self._dwell_anchor_t = None
                self._dwell_progress = 0.0
                self._last_triggered = list(triggered)
                return {
                    "ok": True,
                    "enabled": True,
                    "paused": True,
                    "preset": self._cfg["preset"],
                    "output_mode": self._cfg["output_mode"],
                    "dwell_progress": 0.0,
                    "dragging": self._dragging,
                    "cursor": {"nx": round(self._cursor_x, 4), "ny": round(self._cursor_y, 4)},
                    "signals": sig,
                    "triggered": triggered,
                    "actions": actions,
                }

            rel_yaw = sig["head_yaw"] - self._head_origin_yaw
            rel_pitch = sig["head_pitch"] - self._head_origin_pitch
            rel_roll = sig["head_roll"] - self._head_origin_roll

            # ------------------------------------------------------------------
            # 4. Gaze Cursor (+ optional head-assisted precision)
            # ------------------------------------------------------------------
            target_x = sig["gaze_nx"]
            target_y = sig["gaze_ny"]
            if "head_cursor_assist" in feats:
                h_gain = float(self._cfg.get("head_cursor_gain", 0.012))
                target_x = _clamp(target_x + rel_yaw * h_gain, 0.0, 1.0)
                target_y = _clamp(target_y - rel_pitch * h_gain, 0.0, 1.0)

            alpha = float(self._cfg.get("gaze_smoothing", 0.35))
            if not self._cursor_initialized:
                self._cursor_x = target_x
                self._cursor_y = target_y
                self._cursor_initialized = True
            elif not (cur_l and cur_r):
                # Freeze cursor during blinks so lid closure doesn't jitter the pointer
                self._cursor_x = self._cursor_x + alpha * (target_x - self._cursor_x)
                self._cursor_y = self._cursor_y + alpha * (target_y - self._cursor_y)

            if "gaze_cursor" in feats and not (cur_l and cur_r):
                if math.hypot(self._cursor_x - self._last_sent_x, self._cursor_y - self._last_sent_y) >= 0.002:
                    self._last_sent_x = self._cursor_x
                    self._last_sent_y = self._cursor_y
                    actions.append({
                        "action": "pointer.move",
                        "nx": round(self._cursor_x, 4),
                        "ny": round(self._cursor_y, 4),
                    })

            # ------------------------------------------------------------------
            # 5. Dwell-to-Click (cancel on saccade, 0..1 progress, blink-safe)
            # ------------------------------------------------------------------
            if "dwell_click" in feats:
                dwell_s = max(0.15, float(self._cfg.get("dwell_ms", 750)) / 1000.0)
                dwell_r = float(self._cfg.get("dwell_radius", 0.045))
                dwell_cd = float(self._cfg.get("dwell_cooldown_s", 0.65))

                if self._dwell_anchor_t is None:
                    self._dwell_anchor_x = self._cursor_x
                    self._dwell_anchor_y = self._cursor_y
                    self._dwell_anchor_t = t
                    self._dwell_progress = 0.0
                else:
                    dist = math.hypot(self._cursor_x - self._dwell_anchor_x, self._cursor_y - self._dwell_anchor_y)
                    if dist > dwell_r:
                        # Saccade detected -> cancel dwell and start fresh at new gaze target
                        self._dwell_anchor_x = self._cursor_x
                        self._dwell_anchor_y = self._cursor_y
                        self._dwell_anchor_t = t
                        self._dwell_progress = 0.0
                        self._dwell_needs_move_or_cooldown = False
                    elif cur_l or cur_r:
                        # Brief blink in progress: hold progress without firing
                        pass
                    elif self._dwell_needs_move_or_cooldown:
                        if (t - self._last_dwell_fire_t) >= dwell_cd:
                            self._dwell_needs_move_or_cooldown = False
                            self._dwell_anchor_t = t
                        self._dwell_progress = 0.0
                    else:
                        elapsed = max(0.0, t - self._dwell_anchor_t)
                        self._dwell_progress = _clamp(elapsed / dwell_s, 0.0, 1.0)
                        if self._dwell_progress >= 1.0 and (t - self._last_dwell_fire_t) >= dwell_cd:
                            self._last_dwell_fire_t = t
                            self._dwell_progress = 0.0
                            self._dwell_anchor_t = t
                            self._dwell_needs_move_or_cooldown = True
                            self._emit_binding_locked("dwell_click", triggered, actions, t)
            else:
                self._dwell_progress = 0.0

            # ------------------------------------------------------------------
            # 6. Gaze Screen-Edge Scroll & 4-Direction Edge / Glance Actions
            # ------------------------------------------------------------------
            margin = float(self._cfg.get("edge_margin", 0.08))
            scroll_iv = float(self._cfg.get("edge_scroll_interval_s", 0.14))
            glance_hold = float(self._cfg.get("edge_glance_hold_s", 0.80))
            in_top = self._cursor_y <= margin
            in_bot = self._cursor_y >= (1.0 - margin)
            in_left = self._cursor_x <= margin
            in_right = self._cursor_x >= (1.0 - margin)

            if self._cfg["output_mode"] == "desktop" and "edge_scroll" in feats and not (cur_l and cur_r):
                if (in_top or in_bot) and (t - self._last_edge_scroll_t) >= scroll_iv:
                    self._last_edge_scroll_t = t
                    dy = -1.25 if in_top else 1.25
                    triggered.append("edge_scroll_up" if in_top else "edge_scroll_down")
                    actions.append({"action": "pointer.scroll", "dx": 0.0, "dy": dy})

            if "edge_glance" in feats and not (cur_l and cur_r):
                gdir = ""
                if in_left:
                    gdir = "glance_left"
                elif in_right:
                    gdir = "glance_right"
                elif in_top:
                    gdir = "glance_up"
                elif in_bot:
                    gdir = "glance_down"

                if not gdir:
                    self._glance_dir = ""
                    self._glance_start_t = None
                    self._glance_latched = False
                elif self._cfg["output_mode"] == "game":
                    # Responsive edge-gaze WASD movement in game mode
                    gm_iv = float(self._cfg.get("game_move_interval_s", 0.12))
                    if (t - self._last_game_move_t) >= gm_iv:
                        self._last_game_move_t = t
                        self._emit_binding_locked(gdir, triggered, actions, t)
                else:
                    if gdir != self._glance_dir:
                        self._glance_dir = gdir
                        self._glance_start_t = t
                        self._glance_latched = False
                    elif (not self._glance_latched) and self._glance_start_t is not None and (t - self._glance_start_t) >= glance_hold:
                        self._glance_latched = True
                        self._emit_binding_locked(gdir, triggered, actions, t)

            # ------------------------------------------------------------------
            # 7. Head Gestures (Nod / Shake / Tilt L-R / Pitch Scroll)
            # ------------------------------------------------------------------
            head_any = any(f in feats for f in ("head_nod", "head_shake", "head_tilt_left", "head_tilt_right", "head_pitch_scroll"))
            if head_any:
                self._head_history.append((t, rel_yaw, rel_pitch, rel_roll))
                while self._head_history and (t - self._head_history[0][0]) > 1.2:
                    self._head_history.popleft()

                # Nod & Shake (orthogonal oscillation check)
                if len(self._head_history) >= 5 and (t - self._last_head_gesture_t) >= max(0.6, cd_s):
                    ys = [h[1] for h in self._head_history]
                    ps = [h[2] for h in self._head_history]
                    span_y = max(ys) - min(ys)
                    span_p = max(ps) - min(ps)
                    nod_amp = max(6.0, float(self._cfg.get("head_nod_deg", 10.0)))
                    shake_amp = max(6.0, float(self._cfg.get("head_shake_deg", 12.0)))

                    if "head_nod" in feats and span_p >= nod_amp and span_p >= span_y * 1.5:
                        excursions = [abs(p - ps[0]) for p in ps]
                        mid_idx = excursions.index(max(excursions))
                        if 1 <= mid_idx <= len(ps) - 2 and abs(ps[-1] - ps[0]) < span_p * 0.55:
                            self._last_head_gesture_t = t
                            self._head_history.clear()
                            self._pitch_scroll_start_t = None
                            self._emit_binding_locked("head_nod", triggered, actions, t)
                    elif "head_shake" in feats and span_y >= shake_amp and span_y >= span_p * 1.5:
                        idx_min = ys.index(min(ys))
                        idx_max = ys.index(max(ys))
                        if abs(idx_max - idx_min) >= 1 and 0 < max(idx_min, idx_max) < len(ys):
                            self._last_head_gesture_t = t
                            self._head_history.clear()
                            self._emit_binding_locked("head_shake", triggered, actions, t)

                # Head Tilt L/R (with hysteresis latch)
                tilt_deg = max(8.0, float(self._cfg.get("head_tilt_deg", 14.0)))
                if abs(rel_roll) < tilt_deg * 0.55:
                    self._tilt_latched_side = 0
                elif (t - self._last_head_gesture_t) >= cd_s or self._cfg["output_mode"] == "game":
                    if rel_roll <= -tilt_deg and "head_tilt_left" in feats:
                        if self._cfg["output_mode"] == "game":
                            if (t - self._last_game_move_t) >= float(self._cfg.get("game_move_interval_s", 0.12)):
                                self._last_game_move_t = t
                                self._emit_binding_locked("head_tilt_left", triggered, actions, t)
                        elif self._tilt_latched_side != -1:
                            self._tilt_latched_side = -1
                            self._last_head_gesture_t = t
                            self._emit_binding_locked("head_tilt_left", triggered, actions, t)
                    elif rel_roll >= tilt_deg and "head_tilt_right" in feats:
                        if self._cfg["output_mode"] == "game":
                            if (t - self._last_game_move_t) >= float(self._cfg.get("game_move_interval_s", 0.12)):
                                self._last_game_move_t = t
                                self._emit_binding_locked("head_tilt_right", triggered, actions, t)
                        elif self._tilt_latched_side != 1:
                            self._tilt_latched_side = 1
                            self._last_head_gesture_t = t
                            self._emit_binding_locked("head_tilt_right", triggered, actions, t)

                # Head Pitch Scroll (sustained pitch up/down)
                if "head_pitch_scroll" in feats:
                    p_deg = max(8.0, float(self._cfg.get("head_pitch_scroll_deg", 12.0)))
                    p_hold = float(self._cfg.get("head_pitch_scroll_hold_s", 0.35))
                    if abs(rel_pitch) >= p_deg:
                        if self._pitch_scroll_start_t is None:
                            self._pitch_scroll_start_t = t
                        elif (t - self._pitch_scroll_start_t) >= p_hold and (t - self._last_pitch_scroll_t) >= scroll_iv:
                            self._last_pitch_scroll_t = t
                            dy = -1.3 if rel_pitch > 0 else 1.3
                            triggered.append("head_pitch_scroll_up" if dy < 0 else "head_pitch_scroll_down")
                            actions.append({"action": "pointer.scroll", "dx": 0.0, "dy": dy})
                    else:
                        self._pitch_scroll_start_t = None

            # ------------------------------------------------------------------
            # 8. Mouth Movements (Jaw-drop Click/Hold-Drag, Smile, Lip-Pucker)
            # ------------------------------------------------------------------
            if "mouth_open" in feats or "mouth_drag" in feats:
                m_hi = float(self._cfg.get("mouth_open_threshold", 0.45))
                m_lo = m_hi * 0.65
                m_hold = float(self._cfg.get("mouth_hold_drag_s", 0.55))
                drag_capable = ("mouth_drag" in feats) and (self._cfg["output_mode"] == "desktop")

                if not self._mouth_active:
                    if sig["mouth_open"] >= m_hi:
                        self._mouth_active = True
                        self._mouth_start_t = t
                        self._mouth_drag_started = False
                        if not drag_capable and "mouth_open" in feats:
                            self._emit_binding_locked("mouth_open", triggered, actions, t)
                else:
                    if sig["mouth_open"] <= m_lo:
                        self._mouth_active = False
                        self._mouth_start_t = None
                        if self._mouth_drag_started:
                            self._mouth_drag_started = False
                            if self._dragging:
                                self._dragging = False
                                triggered.append("mouth_drag_end")
                                actions.append({"action": "pointer.up", "button": "left"})
                        elif drag_capable and "mouth_open" in feats:
                            self._emit_binding_locked("mouth_open", triggered, actions, t)
                    elif (
                        drag_capable
                        and not self._mouth_drag_started
                        and self._mouth_start_t is not None
                        and (t - self._mouth_start_t) >= m_hold
                    ):
                        self._mouth_drag_started = True
                        self._dragging = True
                        triggered.append("mouth_drag_begin")
                        actions.append({"action": "pointer.down", "button": "left"})

            if "smile" in feats:
                s_hi = float(self._cfg.get("smile_threshold", 0.55))
                if not self._smile_latched and sig["smile"] >= s_hi and (t - self._last_smile_t) >= cd_s:
                    self._smile_latched = True
                    self._last_smile_t = t
                    self._emit_binding_locked("smile", triggered, actions, t)
                elif self._smile_latched and sig["smile"] < s_hi * 0.65:
                    self._smile_latched = False

            if "pucker" in feats:
                p_hi = float(self._cfg.get("pucker_threshold", 0.55))
                if not self._pucker_latched and sig["pucker"] >= p_hi and (t - self._last_pucker_t) >= cd_s:
                    self._pucker_latched = True
                    self._last_pucker_t = t
                    self._emit_binding_locked("pucker", triggered, actions, t)
                elif self._pucker_latched and sig["pucker"] < p_hi * 0.65:
                    self._pucker_latched = False

            self._last_triggered = list(triggered)
            return {
                "ok": True,
                "enabled": True,
                "paused": False,
                "preset": self._cfg["preset"],
                "output_mode": self._cfg["output_mode"],
                "dwell_progress": round(self._dwell_progress, 4),
                "dragging": bool(self._dragging),
                "cursor": {"nx": round(self._cursor_x, 4), "ny": round(self._cursor_y, 4)},
                "signals": sig,
                "triggered": triggered,
                "actions": actions,
            }
