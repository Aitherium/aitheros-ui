"""Comprehensive tests for OS-level Hands-Free Accessibility Mode (eyes / head / mouth)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import math
import sys
import threading
import urllib.request
from pathlib import Path
from typing import List, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_xr_accessibility as xra
import awnix_xr_gestures as xrg


def _load_awnix_xr():
    loader = importlib.machinery.SourceFileLoader("awnix_xr_a11y_test", str(LINUX_DIR / "awnix-xr"))
    spec = importlib.util.spec_from_loader("awnix_xr_a11y_test", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _make_landmarks_478(
    *,
    gaze_x: float = 0.5,
    gaze_y: float = 0.5,
    ear_l: float = 0.32,
    ear_r: float = 0.32,
    mar: float = 0.05,
    mouth_width_ratio: float = 0.54,
    corner_lift: float = 0.0,
    brow_sep_ratio: float = 0.14,
    yaw_deg: float = 0.0,
    pitch_deg: float = 0.0,
    roll_deg: float = 0.0,
) -> List[List[float]]:
    """Build a geometrically accurate synthetic 478-point MediaPipe FaceLandmarker array."""
    pts: List[List[float]] = [[0.5, 0.5, 0.0] for _ in range(478)]

    eye_span = 0.30
    eye_w = 0.08
    cx, cy = 0.50, 0.42
    rad = math.radians(roll_deg)
    c_r, s_r = math.cos(rad), math.sin(rad)

    def _rot(dx: float, dy: float) -> List[float]:
        return [cx + dx * c_r - dy * s_r, cy + dx * s_r + dy * c_r, 0.0]

    # Outer & inner eye corners (33/133 left, 362/263 right)
    pts[33] = _rot(-eye_span * 0.5, 0.0)
    pts[133] = _rot(-eye_span * 0.5 + eye_w, 0.0)
    pts[263] = _rot(eye_span * 0.5, 0.0)
    pts[362] = _rot(eye_span * 0.5 - eye_w, 0.0)

    # Eyelids (159/145 left, 386/374 right)
    lh = eye_w * ear_l
    rh = eye_w * ear_r
    l_eye_cx = -eye_span * 0.5 + eye_w * 0.5
    r_eye_cx = eye_span * 0.5 - eye_w * 0.5
    pts[159] = _rot(l_eye_cx, -lh * 0.5)
    pts[145] = _rot(l_eye_cx, lh * 0.5)
    pts[386] = _rot(r_eye_cx, -rh * 0.5)
    pts[374] = _rot(r_eye_cx, rh * 0.5)

    # Irises (468..472 left, 473..477 right) placed in image-aligned eye socket
    l_x0, l_x1 = min(pts[33][0], pts[133][0]), max(pts[33][0], pts[133][0])
    l_y0, l_y1 = min(pts[159][1], pts[145][1]), max(pts[159][1], pts[145][1])
    r_x0, r_x1 = min(pts[362][0], pts[263][0]), max(pts[362][0], pts[263][0])
    r_y0, r_y1 = min(pts[386][1], pts[374][1]), max(pts[386][1], pts[374][1])

    lx = l_x0 + gaze_x * (l_x1 - l_x0)
    ly = l_y0 + gaze_y * (l_y1 - l_y0)
    rx = r_x0 + gaze_x * (r_x1 - r_x0)
    ry = r_y0 + gaze_y * (r_y1 - r_y0)
    for i in range(468, 473):
        pts[i] = [lx, ly, 0.0]
    for i in range(473, 478):
        pts[i] = [rx, ry, 0.0]

    # Brows (105 left, 334 right)
    pts[105] = [pts[159][0], pts[159][1] - brow_sep_ratio * eye_span, 0.0]
    pts[334] = [pts[386][0], pts[386][1] - brow_sep_ratio * eye_span, 0.0]

    # Mouth corners (61, 291) & inner lips (13, 14)
    mouth_w = mouth_width_ratio * eye_span
    mouth_h = mar * mouth_w
    mouth_y = cy + 0.22
    pts[61] = [cx - mouth_w * 0.5, mouth_y - corner_lift * eye_span, 0.0]
    pts[291] = [cx + mouth_w * 0.5, mouth_y - corner_lift * eye_span, 0.0]
    pts[13] = [cx, mouth_y - mouth_h * 0.5, 0.0]
    pts[14] = [cx, mouth_y + mouth_h * 0.5, 0.0]

    # Forehead (10), chin (152), cheeks (234, 454), nose tip (1)
    face_h = 0.50
    face_half_w = 0.22
    pts[10] = [cx, cy - 0.18, 0.0]
    pts[152] = [cx, cy - 0.18 + face_h, 0.0]
    pts[234] = [cx - face_half_w, cy + 0.06, 0.0]
    pts[454] = [cx + face_half_w, cy + 0.06, 0.0]
    eye_mid_y = 0.5 * (pts[33][1] + pts[263][1])
    nose_x = cx + (yaw_deg / 65.0) * face_half_w
    nose_y = eye_mid_y + (0.16 - (pitch_deg / 120.0)) * face_h
    pts[1] = [nose_x, nose_y, -0.05]
    return pts


def test_extract_face_signals_478_geometry_and_dicts():
    # 1. Neutral 478-pt face
    neutral = xra.extract_face_signals(_make_landmarks_478())
    assert 0.45 <= neutral["gaze_nx"] <= 0.55
    assert 0.45 <= neutral["gaze_ny"] <= 0.55
    assert neutral["blink_l"] == 0.0 and neutral["blink_r"] == 0.0
    assert neutral["mouth_open"] == 0.0
    assert neutral["smile"] == 0.0
    assert neutral["pucker"] == 0.0
    assert neutral["brow_raise"] == 0.0
    assert abs(neutral["head_yaw"]) < 1.0
    assert abs(neutral["head_pitch"]) < 1.0
    assert abs(neutral["head_roll"]) < 1.0

    # 2. Iris gaze shift right + down
    looking = xra.extract_face_signals(_make_landmarks_478(gaze_x=0.82, gaze_y=0.80))
    assert looking["gaze_nx"] > 0.85
    assert looking["gaze_ny"] > 0.85

    # 3. Left wink vs open right eye
    wink = xra.extract_face_signals(_make_landmarks_478(ear_l=0.08, ear_r=0.33))
    assert wink["blink_l"] >= 0.9
    assert wink["blink_r"] == 0.0
    assert wink["ear_l"] < 0.12 and wink["ear_r"] > 0.28

    # 4. Jaw drop / mouth open (MAR)
    jaw = xra.extract_face_signals(_make_landmarks_478(mar=0.48))
    assert jaw["mar"] >= 0.45
    assert jaw["mouth_open"] >= 0.9

    # 5. Wide smile with corner lift
    smiling = xra.extract_face_signals(_make_landmarks_478(mouth_width_ratio=0.76, corner_lift=0.04))
    assert smiling["smile"] >= 0.85
    assert smiling["pucker"] == 0.0

    # 6. Lip pucker (narrow mouth)
    puckered = xra.extract_face_signals(_make_landmarks_478(mouth_width_ratio=0.32, mar=0.08))
    assert puckered["pucker"] >= 0.85
    assert puckered["smile"] == 0.0

    # 7. Brow raise
    brow = xra.extract_face_signals(_make_landmarks_478(brow_sep_ratio=0.25))
    assert brow["brow_raise"] >= 0.9

    # 8. Head yaw, pitch, roll
    pose = xra.extract_face_signals(_make_landmarks_478(yaw_deg=22.0, pitch_deg=-15.0, roll_deg=18.0))
    assert 18.0 <= pose["head_yaw"] <= 26.0
    assert -19.0 <= pose["head_pitch"] <= -11.0
    assert 15.0 <= pose["head_roll"] <= 21.0

    # 9. Pre-computed camelCase and snake_case signal dicts
    camel = xra.extract_face_signals({
        "gazeNx": 0.2,
        "gazeNy": 0.8,
        "blinkL": 0.9,
        "blinkR": 0.1,
        "mouthOpen": 0.7,
        "lipPucker": 0.6,
        "browRaise": 0.8,
        "headYaw": -12.0,
        "headPitch": 9.0,
        "headRoll": 15.0,
    })
    assert camel["gaze_nx"] == 0.2 and camel["gaze_ny"] == 0.8
    assert camel["blink_l"] == 0.9 and camel["mouth_open"] == 0.7
    assert camel["pucker"] == 0.6 and camel["brow_raise"] == 0.8
    assert camel["head_yaw"] == -12.0 and camel["head_pitch"] == 9.0 and camel["head_roll"] == 15.0


def test_eyes_only_dwell_saccade_winks_double_blink_and_edges():
    eng = xra.AccessibilityEngine({
        "enabled": True,
        "preset": "eyes-only",
        "dwell_ms": 600,
        "gaze_smoothing": 1.0,
    })

    # Dwell progresses 0..1 and cancels cleanly on saccade
    r0 = eng.process_frame({"gaze_nx": 0.50, "gaze_ny": 0.50}, now=1.00)
    assert r0["dwell_progress"] == 0.0
    r1 = eng.process_frame({"gaze_nx": 0.51, "gaze_ny": 0.50}, now=1.30)
    assert 0.45 <= r1["dwell_progress"] <= 0.55

    # Saccade outside dwell_radius resets dwell_progress to 0
    r_sac = eng.process_frame({"gaze_nx": 0.72, "gaze_ny": 0.50}, now=1.40)
    assert r_sac["dwell_progress"] == 0.0
    assert "dwell_click" not in r_sac["triggered"]

    # Hold gaze steady at new target for >= 600ms -> fires dwell_click
    eng.process_frame({"gaze_nx": 0.72, "gaze_ny": 0.50}, now=1.70)
    r_click = eng.process_frame({"gaze_nx": 0.72, "gaze_ny": 0.50}, now=2.05)
    assert "dwell_click" in r_click["triggered"]
    assert any(a["action"] == "pointer.click" for a in r_click["actions"])

    # Intentional left wink -> pointer.click; right wink -> pointer.rclick
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.0}, now=3.00)
    w_l = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=3.26)
    assert "wink_left" in w_l["triggered"]
    assert any(a["action"] == "pointer.click" for a in w_l["actions"])

    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.95}, now=4.00)
    w_r = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=4.26)
    assert "wink_right" in w_r["triggered"]
    assert any(a["action"] == "pointer.rclick" for a in w_r["actions"])

    # Deliberate double-blink -> pointer.dblclick
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=5.00)
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=5.28)
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=5.45)
    dbl = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=5.73)
    assert "double_blink" in dbl["triggered"]
    assert any(a["action"] == "pointer.dblclick" for a in dbl["actions"])

    # Remap double_blink to pointer.drag_toggle -> toggles pointer.down / pointer.up
    eng.apply_config({"bindings": {"desktop": {"double_blink": "pointer.drag_toggle"}}})
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=8.00)
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=8.26)
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=8.40)
    drag_on = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=8.66)
    assert drag_on["dragging"] is True
    assert any(a["action"] == "pointer.down" for a in drag_on["actions"])

    # Gaze screen-edge scroll (top edge) & 4-dir edge glance (left edge -> workspace.prev)
    edge_top = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.02}, now=10.00)
    assert any(a["action"] == "pointer.scroll" and a["dy"] < 0 for a in edge_top["actions"])

    eng.process_frame({"gaze_nx": 0.02, "gaze_ny": 0.5}, now=11.00)
    glance_l = eng.process_frame({"gaze_nx": 0.02, "gaze_ny": 0.5}, now=11.90)
    assert "glance_left" in glance_l["triggered"]
    assert any(a["action"] == "workspace.prev" for a in glance_l["actions"])

    # Head/mouth signals must NOT fire actions in eyes-only mode
    mouth_ignored = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "mouth_open": 0.95, "smile": 0.95}, now=13.00)
    assert "mouth_open" not in mouth_ignored["triggered"]
    assert "smile" not in mouth_ignored["triggered"]


def test_involuntary_blink_rejection_and_hands_free_pause_safety():
    eng = xra.AccessibilityEngine({
        "enabled": True,
        "preset": "eyes-only",
        "dwell_ms": 800,
        "min_intentional_blink_s": 0.22,
        "pause_eye_close_s": 1.10,
        "pause_brow_hold_s": 0.90,
        "gaze_smoothing": 1.0,
    })

    # 1. Involuntary brief bilateral blinks (< 0.22s) NEVER trigger double-blink or clicks
    for i in range(4):
        base_t = 1.0 + i * 0.35
        eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=base_t)
        res = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=base_t + 0.12)
        assert "double_blink" not in res["triggered"]
        assert res["paused"] is False

    # 2. Sustained eye-close (>= 1.1s) toggles Pause/Rest safety lock ON
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=5.00)
    p_on = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=6.20)
    assert p_on["paused"] is True
    assert "pause:eye_close" in p_on["triggered"]
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=6.35)

    # While paused: dwelling, winking, edge gazing emit ZERO clicks or scrolls
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5}, now=7.00)
    while_paused = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5}, now=8.20)
    assert while_paused["paused"] is True
    assert while_paused["dwell_progress"] == 0.0
    assert while_paused["actions"] == []

    # Same sustained eye-close (>= 1.1s) unpauses cleanly
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=9.00)
    p_off = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=10.20)
    assert p_off["paused"] is False
    assert "resume:eye_close" in p_off["triggered"]
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=10.40)

    # 3. Triple intentional blink toggles pause ON and unpauses
    for i in range(3):
        bt = 12.0 + i * 0.45
        eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.95}, now=bt)
        out = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0}, now=bt + 0.26)
    assert out["paused"] is True
    assert "pause:triple_blink" in out["triggered"]

    # 4. Brow-raise hold unpauses back to active
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "brow_raise": 0.90}, now=16.00)
    br_res = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "brow_raise": 0.90}, now=17.00)
    assert br_res["paused"] is False
    assert "resume:brow_raise" in br_res["triggered"]


def test_eyes_head_preset_cursor_assist_nod_shake_tilt_and_pitch_scroll():
    eng = xra.AccessibilityEngine({
        "enabled": True,
        "preset": "eyes-head",
        "gaze_smoothing": 1.0,
        "dwell_enabled": False,
    })

    # Calibrate head baseline at (0, 0, 0)
    c0 = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_yaw": 0.0, "head_pitch": 0.0, "head_roll": 0.0}, now=1.00)
    # Head-assisted cursor shifts right when head yaws right
    c1 = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_yaw": 10.0, "head_pitch": 0.0, "head_roll": 0.0}, now=1.10)
    assert c1["cursor"]["nx"] > c0["cursor"]["nx"] + 0.08

    # Head nod -> decision.approve
    eng.recenter_head()
    nod_triggered: List[str] = []
    for idx, pitch in enumerate((0.0, 5.0, 14.0, 12.0, 4.0, 0.5)):
        res = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_yaw": 0.0, "head_pitch": pitch, "head_roll": 0.0}, now=3.00 + idx * 0.07)
        nod_triggered.extend(res["triggered"])
    assert "head_nod" in nod_triggered

    # Head shake -> decision.dismiss
    shake_triggered: List[str] = []
    for idx, yaw in enumerate((0.0, -14.0, 14.0, -8.0, 0.5)):
        res = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_yaw": yaw, "head_pitch": 0.0, "head_roll": 0.0}, now=5.00 + idx * 0.07)
        shake_triggered.extend(res["triggered"])
    assert "head_shake" in shake_triggered

    # Head tilt left/right -> layer.prev / layer.next with hysteresis (no repeat while held)
    t_l = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_roll": -18.0}, now=7.00)
    assert "head_tilt_left" in t_l["triggered"]
    assert any(a["action"] == "layer.prev" for a in t_l["actions"])
    t_l_hold = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_roll": -18.0}, now=7.80)
    assert "head_tilt_left" not in t_l_hold["triggered"]

    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_roll": 0.0}, now=8.00)
    t_r = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_roll": 18.0}, now=8.60)
    assert "head_tilt_right" in t_r["triggered"]
    assert any(a["action"] == "layer.next" for a in t_r["actions"])

    # Sustained head pitch down -> head_pitch_scroll_down (pointer.scroll)
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_pitch": -16.0, "head_roll": 0.0}, now=10.00)
    ps = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "head_pitch": -16.0, "head_roll": 0.0}, now=10.45)
    assert "head_pitch_scroll_down" in ps["triggered"]
    assert any(a["action"] == "pointer.scroll" and a["dy"] > 0 for a in ps["actions"])


def test_eyes_mouth_preset_click_drag_smile_pucker_and_brow_pause():
    eng = xra.AccessibilityEngine({
        "enabled": True,
        "preset": "eyes-mouth",
        "dwell_enabled": False,
        "mouth_hold_drag_s": 0.50,
    })

    # Quick mouth open+close -> pointer.click
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "mouth_open": 0.85}, now=1.00)
    m_click = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "mouth_open": 0.0}, now=1.22)
    assert "mouth_open" in m_click["triggered"]
    assert any(a["action"] == "pointer.click" for a in m_click["actions"])

    # Hold mouth open >= 0.50s -> pointer.down (drag begin); close -> pointer.up (drag end)
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "mouth_open": 0.85}, now=2.00)
    d_start = eng.process_frame({"gaze_nx": 0.55, "gaze_ny": 0.52, "mouth_open": 0.85}, now=2.60)
    assert d_start["dragging"] is True
    assert "mouth_drag_begin" in d_start["triggered"]
    assert any(a["action"] == "pointer.down" for a in d_start["actions"])

    d_end = eng.process_frame({"gaze_nx": 0.65, "gaze_ny": 0.52, "mouth_open": 0.0}, now=2.85)
    assert d_end["dragging"] is False
    assert "mouth_drag_end" in d_end["triggered"]
    assert any(a["action"] == "pointer.up" for a in d_end["actions"])

    # Smile -> pointer.rclick
    sm = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "smile": 0.85}, now=4.00)
    assert "smile" in sm["triggered"]
    assert any(a["action"] == "pointer.rclick" for a in sm["actions"])

    # Lip pucker -> voice.dictate
    pk = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "pucker": 0.85}, now=5.00)
    assert "pucker" in pk["triggered"]
    assert any(a["action"] == "voice.dictate" for a in pk["actions"])

    # Brow-raise hold -> pause lock
    eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "brow_raise": 0.90}, now=6.00)
    bp = eng.process_frame({"gaze_nx": 0.5, "gaze_ny": 0.5, "brow_raise": 0.90}, now=7.00)
    assert bp["paused"] is True
    assert "pause:brow_raise" in bp["triggered"]


def test_full_face_game_mode_per_gesture_enable_and_config_persistence(tmp_path):
    cfg_file = tmp_path / "xr-glasses.json"
    bus = xrg.SpatialGestureBus(config_path=cfg_file, dry_run=True)

    # Configure full-face + game mode + custom remapping + per-gesture disable
    st = bus.set_accessibility_config({
        "enabled": True,
        "preset": "full-face",
        "output_mode": "game",
        "dwell_enabled": False,
        "gaze_smoothing": 1.0,
        "gestures_enabled": {"smile": False},
        "bindings": {
            "game": {
                "pucker": "key:q",
            }
        },
    })
    assert st["enabled"] is True
    assert st["preset"] == "full-face"
    assert st["output_mode"] == "game"
    assert cfg_file.is_file()

    # Verify config persisted cleanly to xr-glasses.json
    reloaded = xrg.load_xr_config(cfg_file)
    assert reloaded["accessibility"]["preset"] == "full-face"
    assert reloaded["accessibility"]["output_mode"] == "game"
    assert reloaded["accessibility"]["bindings"]["game"]["pucker"] == "key:q"
    assert reloaded["accessibility"]["gestures_enabled"]["smile"] is False

    # Game mode: gaze edge left -> key:a; mouth open -> key:space; pucker -> custom key:q; disabled smile -> nothing
    g1 = bus.ingest_face_accessibility({"gaze_nx": 0.02, "gaze_ny": 0.5, "mouth_open": 0.9, "smile": 0.9, "pucker": 0.9, "now": 1.0})
    assert "glance_left" in g1["triggered"]
    assert "mouth_open" in g1["triggered"]
    assert "pucker" in g1["triggered"]
    assert "smile" not in g1["triggered"]

    keys_sent = [d.get("key") for d in g1["dispatched"] if d.get("key")]
    assert "a" in keys_sent
    assert "space" in keys_sent
    assert "q" in keys_sent

    # Wink left -> fire (pointer.click)
    bus.ingest_face_accessibility({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.95, "blink_r": 0.0, "now": 2.0})
    w_fire = bus.ingest_face_accessibility({"gaze_nx": 0.5, "gaze_ny": 0.5, "blink_l": 0.0, "blink_r": 0.0, "now": 2.25})
    assert "wink_left" in w_fire["triggered"]
    assert any(d.get("button") == "left" for d in w_fire["dispatched"])


def test_xr_http_accessibility_endpoints_and_hud(tmp_path):
    xr = _load_awnix_xr()
    cfg_file = tmp_path / "xr-glasses.json"
    snap_file = tmp_path / "snap.json"
    bus = xrg.SpatialGestureBus(config_path=cfg_file, dry_run=True)
    dm = xr.XrDisplayManager(bus.hypr, snapshot_file=snap_file, config_path=cfg_file)
    token = "test-a11y-token-0123456789abcdef"
    handler = xr.create_xr_handler(bus, dm, token, 0)
    srv = xr.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        headers = {"Content-Type": "application/json", "X-Aither-XR-Token": token}

        # 1. HUD HTML contains Accessibility controls
        with urllib.request.urlopen(f"{base}/", timeout=2.0) as r:
            html = r.read().decode()
            assert "tab-a11y" in html
            assert "/api/xr/accessibility" in html
            assert "a11y-dwell-range" in html

        # 2. GET /api/xr/accessibility initial state
        with urllib.request.urlopen(f"{base}/api/xr/accessibility", timeout=2.0) as r:
            st0 = json.loads(r.read().decode())
            assert st0["ok"] is True
            assert st0["enabled"] is False
            assert st0["preset"] == "eyes-only"
            assert set(st0["presets"]) == {"eyes-only", "eyes-head", "eyes-mouth", "full-face"}

        # 3. POST /api/xr/accessibility to enable full-face desktop mode with 500ms dwell
        req_cfg = urllib.request.Request(
            f"{base}/api/xr/accessibility",
            data=json.dumps({
                "enabled": True,
                "preset": "full-face",
                "output_mode": "desktop",
                "dwell_ms": 500,
                "gaze_smoothing": 1.0,
            }).encode(),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_cfg, timeout=2.0) as r:
            st1 = json.loads(r.read().decode())
            assert st1["enabled"] is True
            assert st1["preset"] == "full-face"
            assert st1["dwell_ms"] == 500

        # 4. POST /api/xr/accessibility/face with raw 478-point FaceLandmarker mesh
        lm_smile = _make_landmarks_478(gaze_x=0.5, gaze_y=0.5, mouth_width_ratio=0.76, corner_lift=0.04)
        req_lm = urllib.request.Request(
            f"{base}/api/xr/accessibility/face",
            data=json.dumps({"landmarks_478": lm_smile, "now": 10.0}).encode(),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_lm, timeout=2.0) as r:
            f1 = json.loads(r.read().decode())
            assert f1["ok"] is True
            assert "smile" in f1["triggered"]
            assert any(d.get("button") == "right" for d in f1["dispatched"])

        # 5. Dwell click through HTTP face endpoint
        req_dw = urllib.request.Request(
            f"{base}/api/xr/accessibility/face",
            data=json.dumps({"gaze_nx": 0.5, "gaze_ny": 0.5, "now": 10.6}).encode(),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_dw, timeout=2.0) as r:
            f2 = json.loads(r.read().decode())
            assert f2["ok"] is True
            assert "dwell_click" in f2["triggered"]
            assert any(d.get("button") == "left" for d in f2["dispatched"])

        # 6. Pause / resume via POST /api/xr/accessibility
        req_p = urllib.request.Request(
            f"{base}/api/xr/accessibility",
            data=json.dumps({"paused": True}).encode(),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_p, timeout=2.0) as r:
            stp = json.loads(r.read().decode())
            assert stp["paused"] is True

        req_r = urllib.request.Request(
            f"{base}/api/xr/accessibility",
            data=json.dumps({"paused": False}).encode(),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req_r, timeout=2.0) as r:
            str_ = json.loads(r.read().decode())
            assert str_["paused"] is False
    finally:
        srv.shutdown()
        srv.server_close()
