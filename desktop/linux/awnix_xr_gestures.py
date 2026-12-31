#!/usr/bin/env python3
"""awnix_xr_gestures — Unified Spatial Gesture, Air-Rune, Stratagem, IMU & Macro Engine.

Bridges EVERY gesture & automation subsystem built into awnix / AitherOS so XREAL AR
glasses (XREAL Aura Android XR + Compute Puck, XREAL Air / One / 1S USB-C DP Alt Mode,
hand tracking, head IMU, or companion HUD) deliver full hands-free computer use:

  - Pointer & Touchpad Parity: click, rclick, dblclick, drag, smooth scroll (native Wayland)
  - Spatial Window Manipulation: 60Hz air-pinch grab-move, 2-hand pinch resize (x/y/both),
    snap L/R, maximize/fullscreen, Stage park, PIP pin, live opacity
  - Workspaces & Layers: next/prev/goto, carry window, Desktop Scrubber, Layer Stack cycling,
    Mission Control, Stage Manager, Zen Clean Desktop
  - Air-Rune Glyph Cast: $1 Unistroke Recognizer reading/teaching ~/.config/awnix/glyph-runes.json
  - Tactical Air-Stratagems: 4-bank (Command/Spirits/Tactical/Capture) 32-entry prefix-free engine
  - Multimodal Computer Use: Radial Constellation, Draw-to-Type OCR, Whisper Dictation,
    Aither Voice Talk, Read Aloud, Vision Screen Snip, and `awnix-agent-do` (2,060 MCP tools!)
  - Head-Pose IMU: opt-in gaze assist, workspace head-pan, and nod-to-approve / shake-to-dismiss
  - Custom Spatial Automation Macros: user-editable multi-step workflows in ~/.config/awnix/xr-glasses.json
"""
from __future__ import annotations

import collections
import json
import math
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple

os.environ.setdefault("MALLOC_ARENA_MAX", "2")

_wm_self_dir = str(Path(__file__).resolve().parent)
if _wm_self_dir in sys.path:
    sys.path.remove(_wm_self_dir)
sys.path.insert(0, _wm_self_dir)
_wm_local_bin = Path.home() / ".local" / "bin"
if _wm_local_bin.is_dir() and str(_wm_local_bin) not in sys.path:
    sys.path.append(str(_wm_local_bin))

from awnix_xr_accessibility import (
    ACCESSIBILITY_PRESETS,
    DEFAULT_ACCESSIBILITY_CONFIG,
    AccessibilityEngine,
    extract_face_signals,
)
from awnix_xr_input import HyprBridge, InputInjector, hypr_env, runtime_dir

try:
    import awnix_wm as _awnix_wm
except Exception:
    _awnix_wm = None


CFG_DIR = Path.home() / ".config" / "awnix"
XR_CONFIG_FILE = CFG_DIR / "xr-glasses.json"
RUNES_FILE = CFG_DIR / "glyph-runes.json"
LOCAL_BIN = Path.home() / ".local" / "bin"

# $1 Unistroke Recognizer constants (identical geometry to awnix-glyph-cast)
_R_N = 64
_R_SIZE = 250.0
_R_HALF_DIAG = 0.5 * math.hypot(_R_SIZE, _R_SIZE)
_R_PHI = 0.5 * (-1.0 + math.sqrt(5.0))
_R_ANGLE_PREC = math.radians(2.0)

ARROW_GLYPHS: Dict[str, str] = {"U": "↑", "D": "↓", "L": "←", "R": "→"}
STRATAGEM_BANKS: Tuple[str, ...] = ("command", "spirits", "tactical", "capture")


DEFAULT_XR_CONFIG: Dict[str, Any] = {
    "schema": 1,
    "display": {
        "auto_profile_on_plug": True,
        "oled_transparent_black": True,
        "preferred_mode": "1920x1200@120",
        "fallback_mode": "1920x1080@120",
        "scale": 1.0,
        "virtual_monitors": 0,
    },
    "gestures": {
        "pointer_gain": 1.45,
        "scroll_gain": 18.0,
        "window_grab_gain": 1.25,
        "pinch_resize_max_detent": 1.55,
        "rune_min_score": 0.68,
        "stratagem_timeout_s": 3.5,
        "osd_enabled": True,
    },
    "imu": {
        "enabled": False,
        "gaze_cursor_assist": False,
        "gaze_sensitivity": 16.0,
        "gaze_deadzone_deg": 1.2,
        "head_pan_workspace": False,
        "head_pan_yaw_deg": 28.0,
        "head_pan_cooldown_s": 1.4,
        "nod_approve_enabled": False,
        "shake_dismiss_enabled": False,
        "nod_amp_deg": 10.0,
        "shake_amp_deg": 12.0,
        "nod_cooldown_s": 1.8,
    },
    "accessibility": DEFAULT_ACCESSIBILITY_CONFIG,
    "macros": {
        "glasses-focus-code": {
            "label": "Focus Coding Space",
            "icon": "◧",
            "desc": "Snap active window left, open terminal, and arm Whisper dictation",
            "steps": [
                {"action": "window.snap_left"},
                {"action": "voice.dictate"},
            ],
        },
        "glasses-spatial-desktop": {
            "label": "UprizeOS Spatial Mode",
            "icon": "✦",
            "desc": "Switch desktop shell to UprizeOS 3D Spatial workspace",
            "steps": [
                {"action": "exec.preset", "preset": "uprize_shell"},
            ],
        },
        "glasses-agent-fix-screen": {
            "label": "Aither Fix Screen",
            "icon": "⚡",
            "desc": "Ask Aither Agent-Do to inspect active window and fix current issue",
            "steps": [
                {
                    "action": "agent.do",
                    "prompt": "Inspect the active window context and fix or advance the current task.",
                },
            ],
        },
        "glasses-triage-cards": {
            "label": "Triage Decisions",
            "icon": "◈",
            "desc": "Open Decision Cards inbox and ask Aither to summarize pending approvals",
            "steps": [
                {"action": "exec.preset", "preset": "decisions"},
            ],
        },
        "glasses-voice-dictate": {
            "label": "Hands-Free Dictate",
            "icon": "◉",
            "desc": "Toggle local Whisper voice-to-cursor dictation",
            "steps": [
                {"action": "voice.dictate"},
            ],
        },
        "glasses-privacy-zen": {
            "label": "Clean Zen Glass",
            "icon": "◎",
            "desc": "Toggle minimal Zen chrome for pure floating windows in AR",
            "steps": [
                {"action": "clean_desktop"},
            ],
        },
    },
}


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = json.loads(json.dumps(base))
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_xr_config(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or XR_CONFIG_FILE
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return _deep_merge(DEFAULT_XR_CONFIG, raw)
        except Exception:
            pass
    return json.loads(json.dumps(DEFAULT_XR_CONFIG))


def save_xr_config(cfg: Dict[str, Any], path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or XR_CONFIG_FILE
    merged = _deep_merge(DEFAULT_XR_CONFIG, cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(p)
    return merged


# ---------------------------------------------------------------------------
# $1 Unistroke Air-Rune Recognizer (shared ~/.config/awnix/glyph-runes.json)
# ---------------------------------------------------------------------------

def _path_len(pts: Sequence[Tuple[float, float]]) -> float:
    return sum(math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]) for i in range(1, len(pts)))


def _resample(pts: Sequence[Tuple[float, float]], n: int = _R_N) -> List[Tuple[float, float]]:
    if len(pts) < 2:
        return [pts[0] if pts else (0.0, 0.0)] * n
    work = list(pts)
    step = _path_len(work) / (n - 1)
    if step <= 1e-6:
        return [work[0]] * n
    accum = 0.0
    out = [work[0]]
    i = 1
    while i < len(work):
        d = math.hypot(work[i][0] - work[i - 1][0], work[i][1] - work[i - 1][1])
        if accum + d >= step and d > 1e-9:
            t = (step - accum) / d
            q = (work[i - 1][0] + t * (work[i][0] - work[i - 1][0]), work[i - 1][1] + t * (work[i][1] - work[i - 1][1]))
            out.append(q)
            work.insert(i, q)
            accum = 0.0
        else:
            accum += d
        i += 1
    while len(out) < n:
        out.append(work[-1])
    return out[:n]


def _centroid(pts: Sequence[Tuple[float, float]]) -> Tuple[float, float]:
    n = max(1, len(pts))
    return (sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n)


def _rotate_by(pts: Sequence[Tuple[float, float]], rad: float) -> List[Tuple[float, float]]:
    cx, cy = _centroid(pts)
    c, s = math.cos(rad), math.sin(rad)
    return [((p[0] - cx) * c - (p[1] - cy) * s + cx, (p[0] - cx) * s + (p[1] - cy) * c + cy) for p in pts]


def normalize_stroke(pts: Sequence[Tuple[float, float]]) -> List[Tuple[float, float]]:
    r = _resample(pts, _R_N)
    xs = [p[0] for p in r]
    ys = [p[1] for p in r]
    w = max(1e-3, max(xs) - min(xs))
    h = max(1e-3, max(ys) - min(ys))
    if min(w, h) / max(w, h) < 0.22:
        sc = _R_SIZE / max(w, h)
        r = [(p[0] * sc, p[1] * sc) for p in r]
    else:
        r = [(p[0] * _R_SIZE / w, p[1] * _R_SIZE / h) for p in r]
    cx, cy = _centroid(r)
    return [(p[0] - cx, p[1] - cy) for p in r]


def _path_dist(a: Sequence[Tuple[float, float]], b: Sequence[Tuple[float, float]]) -> float:
    return sum(math.hypot(a[i][0] - b[i][0], a[i][1] - b[i][1]) for i in range(len(a))) / max(1, len(a))


def _best_angle_dist(pts: Sequence[Tuple[float, float]], tmpl: Sequence[Tuple[float, float]]) -> float:
    a, b = -math.radians(24.0), math.radians(24.0)
    x1 = _R_PHI * a + (1.0 - _R_PHI) * b
    f1 = _path_dist(_rotate_by(pts, x1), tmpl)
    x2 = (1.0 - _R_PHI) * a + _R_PHI * b
    f2 = _path_dist(_rotate_by(pts, x2), tmpl)
    while abs(b - a) > _R_ANGLE_PREC:
        if f1 < f2:
            b = x2
            x2, f2 = x1, f1
            x1 = _R_PHI * a + (1.0 - _R_PHI) * b
            f1 = _path_dist(_rotate_by(pts, x1), tmpl)
        else:
            a = x1
            x1, f1 = x2, f2
            x2 = (1.0 - _R_PHI) * a + _R_PHI * b
            f2 = _path_dist(_rotate_by(pts, x2), tmpl)
    return min(f1, f2)


def default_starter_runes() -> List[Dict[str, Any]]:
    circle = [[round(125 + 100 * math.cos(i * 2 * math.pi / 36), 1), round(125 + 100 * math.sin(i * 2 * math.pi / 36), 1)] for i in range(37)]
    c_arc = [[round(135 + 95 * math.cos(math.radians(a)), 1), round(125 + 95 * math.sin(math.radians(a)), 1)] for a in range(45, 320, 12)]
    return [
        {"id": "circle", "name": "Circle → AitherChat", "glyph": "○", "cmd": "awnix-open-app http://127.0.0.1:9446/chat", "templates": [circle]},
        {"id": "triangle", "name": "Triangle → Stage Cascade", "glyph": "△", "cmd": "awnix-stage-cascade toggle", "templates": [[[125, 25], [225, 210], [25, 210], [125, 25]]]},
        {"id": "bolt", "name": "Bolt (Z) → Iris Director", "glyph": "⚡", "cmd": "awnix-media-director", "templates": [[[40, 40], [210, 40], [40, 210], [210, 210]]]},
        {"id": "check", "name": "Check (V) → Voice Talk", "glyph": "✓", "cmd": "awnix-voice toggle", "templates": [[[35, 130], [105, 210], [220, 40]]]},
        {"id": "square", "name": "Square → Strata Files", "glyph": "□", "cmd": "awnix-strata-files", "templates": [[[35, 35], [215, 35], [215, 215], [35, 215], [35, 35]]]},
        {"id": "scurve", "name": "S-Curve → Freeze Snip", "glyph": "S", "cmd": "awnix-screenshot region", "templates": [[[200, 50], [120, 30], [55, 65], [70, 115], [165, 135], [205, 180], [140, 220], [50, 205]]]},
        {"id": "carc", "name": "C-Arc → Control Center", "glyph": "C", "cmd": "awnix-console-app", "templates": [c_arc]},
        {"id": "caret", "name": "Caret (^) → Radial Menu", "glyph": "^", "cmd": "awnix-radial", "templates": [[[35, 200], [125, 40], [215, 200]]]},
        {"id": "m_arch", "name": "M-Arch → Mission Control", "glyph": "M", "cmd": "awnix-mission-control", "templates": [[[35, 210], [35, 45], [125, 145], [215, 45], [215, 210]]]},
        {"id": "x_cross", "name": "Alpha (α) → Agent Do", "glyph": "α", "cmd": "awnix-agent-do", "templates": [[[210, 55], [115, 195], [45, 145], [115, 65], [215, 205]]]},
    ]


class AirRuneEngine:
    """$1 Unistroke recognizer synchronized with ~/.config/awnix/glyph-runes.json."""

    def __init__(self, runes_file: Optional[Path] = None) -> None:
        self.runes_file = runes_file or RUNES_FILE

    def load_runes(self) -> List[Dict[str, Any]]:
        if self.runes_file.is_file():
            try:
                data = json.loads(self.runes_file.read_text(encoding="utf-8"))
                if isinstance(data, list) and data:
                    return data
                if isinstance(data, dict) and isinstance(data.get("runes"), list) and data["runes"]:
                    return data["runes"]
            except Exception:
                pass
        return default_starter_runes()

    def recognize(self, raw_pts: Sequence[Sequence[float]], *, min_score: float = 0.68) -> Dict[str, Any]:
        pts: List[Tuple[float, float]] = []
        for p in raw_pts or []:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                pts.append((float(p[0]), float(p[1])))
        if len(pts) < 3 or _path_len(pts) < 12.0:
            return {"ok": False, "matched": False, "score": 0.0, "reason": "stroke_too_short"}

        runes = self.load_runes()
        cand = normalize_stroke(pts)
        cand_rev = normalize_stroke(list(reversed(pts)))
        best: Optional[Dict[str, Any]] = None
        best_dist = float("inf")
        for rune in runes:
            for raw_t in rune.get("templates") or []:
                t_pts = [(float(p[0]), float(p[1])) for p in raw_t if isinstance(p, (list, tuple)) and len(p) >= 2]
                if len(t_pts) < 3:
                    continue
                nt = normalize_stroke(t_pts)
                d = min(_best_angle_dist(cand, nt), _best_angle_dist(cand_rev, nt))
                if d < best_dist:
                    best_dist = d
                    best = rune
        score = max(0.0, min(1.0, 1.0 - (best_dist / _R_HALF_DIAG)))
        if best is None or score < float(min_score):
            return {
                "ok": True,
                "matched": False,
                "score": round(score, 3),
                "closest": best.get("name") if best else "",
            }
        return {
            "ok": True,
            "matched": True,
            "score": round(score, 3),
            "id": str(best.get("id") or ""),
            "name": str(best.get("name") or ""),
            "glyph": str(best.get("glyph") or "✦"),
            "cmd": str(best.get("cmd") or ""),
        }

    def teach(self, rune_id: str, name: str, glyph: str, cmd: str, raw_pts: Sequence[Sequence[float]]) -> Dict[str, Any]:
        pts = [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in (raw_pts or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
        if len(pts) < 4:
            return {"ok": False, "error": "need at least 4 stroke points"}
        clean_id = "".join(c for c in str(rune_id or name or "custom").lower() if c.isalnum() or c in "-_")[:40] or "custom"
        clean_cmd = str(cmd or "").strip()
        if not clean_cmd:
            return {"ok": False, "error": "cmd required"}

        runes = self.load_runes()
        updated = False
        for r in runes:
            if str(r.get("id") or "") == clean_id:
                r["name"] = str(name or r.get("name") or clean_id)[:64]
                r["glyph"] = str(glyph or r.get("glyph") or "✦")[:4]
                r["cmd"] = clean_cmd
                tmpls = list(r.get("templates") or [])
                tmpls.append(pts)
                r["templates"] = tmpls[-4:]
                updated = True
                break
        if not updated:
            runes.append({
                "id": clean_id,
                "name": str(name or clean_id)[:64],
                "glyph": str(glyph or "✦")[:4],
                "cmd": clean_cmd,
                "templates": [pts],
            })
        self.runes_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.runes_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(runes, indent=2) + "\n", encoding="utf-8")
        tmp.replace(self.runes_file)
        return {"ok": True, "id": clean_id, "updated": updated, "count": len(runes)}


# ---------------------------------------------------------------------------
# Tactical Air-Stratagem Engine (loads tokens/stratagems.json)
# ---------------------------------------------------------------------------

def _stratagem_manifest_candidates() -> List[Path]:
    here = Path(__file__).resolve()
    return [
        here.parent.parent.parent / "tokens" / "stratagems.json",
        Path.home() / ".local" / "share" / "awnix" / "stratagems.json",
        Path.home() / "dev" / "aitheros-ui" / "tokens" / "stratagems.json",
        Path("/usr/share/awnix/tokens/stratagems.json"),
    ]


class AirStratagemEngine:
    """Headless stateful directional Stratagem engine for mid-air hand/puck flicks."""

    def __init__(self, manifest_path: Optional[Path] = None, timeout_s: float = 3.5) -> None:
        self._lock = threading.Lock()
        self.timeout_s = max(1.0, float(timeout_s))
        self.manifest = self._load_manifest(manifest_path)
        self.active_bank = "command"
        self.buffer: List[str] = []
        self.last_input_ts: float = 0.0

    def _load_manifest(self, explicit: Optional[Path]) -> Dict[str, Any]:
        cands = [explicit] if explicit is not None else _stratagem_manifest_candidates()
        for p in cands:
            if p and p.is_file():
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and isinstance(data.get("stratagems"), list):
                        return data
                except Exception:
                    pass
        return {
            "version": 1,
            "banks": [
                {"id": "command", "label": "COMMAND", "color": "#6EA8FE"},
                {"id": "spirits", "label": "SPIRITS", "color": "#FACC15"},
                {"id": "tactical", "label": "TACTICAL", "color": "#C084FC"},
                {"id": "capture", "label": "CAPTURE", "color": "#FB7185"},
            ],
            "stratagems": [
                {"id": "call_aitherchat", "bank": "command", "label": "Call AitherChat", "icon": "✦", "seq": ["U", "R", "D", "D", "D"], "cmd": "awnix-open-app http://127.0.0.1:9446/chat"},
                {"id": "call_dictate", "bank": "command", "label": "Voice Dictate", "icon": "🎙", "seq": ["D", "U", "L", "R"], "cmd": "awnix-dictate toggle"},
            ],
        }

    def _items_for_bank(self, bank: str) -> List[Dict[str, Any]]:
        return [s for s in (self.manifest.get("stratagems") or []) if str(s.get("bank") or "command") == bank]

    def _maybe_expire_locked(self, now: float) -> None:
        if self.buffer and self.last_input_ts > 0.0 and (now - self.last_input_ts) > self.timeout_s:
            self.buffer.clear()

    def state(self) -> Dict[str, Any]:
        with self._lock:
            self._maybe_expire_locked(time.monotonic())
            cands = self._candidates_locked()
            return {
                "bank": self.active_bank,
                "banks": self.manifest.get("banks") or [],
                "buffer": list(self.buffer),
                "buffer_glyphs": "".join(ARROW_GLYPHS.get(x, x) for x in self.buffer),
                "candidates": [
                    {
                        "id": s.get("id"),
                        "label": s.get("label"),
                        "icon": s.get("icon", "⚡"),
                        "seq": s.get("seq"),
                        "glyphs": "".join(ARROW_GLYPHS.get(str(x).upper(), str(x)) for x in (s.get("seq") or [])),
                        "desc": s.get("desc", ""),
                    }
                    for s in cands
                ],
            }

    def _candidates_locked(self) -> List[Dict[str, Any]]:
        items = self._items_for_bank(self.active_bank)
        if not self.buffer:
            return items
        n = len(self.buffer)
        return [s for s in items if [str(x).upper() for x in (s.get("seq") or [])][:n] == self.buffer]

    def set_bank(self, bank: str) -> Dict[str, Any]:
        b = str(bank or "").strip().lower()
        with self._lock:
            if b == "next":
                idx = STRATAGEM_BANKS.index(self.active_bank) if self.active_bank in STRATAGEM_BANKS else 0
                self.active_bank = STRATAGEM_BANKS[(idx + 1) % len(STRATAGEM_BANKS)]
            elif b in STRATAGEM_BANKS:
                self.active_bank = b
            self.buffer.clear()
        return self.state()

    def reset(self) -> Dict[str, Any]:
        with self._lock:
            self.buffer.clear()
        return self.state()

    def push(self, direction: str, *, bank: Optional[str] = None, now: Optional[float] = None) -> Dict[str, Any]:
        d = str(direction or "").strip().upper()
        alias = {"UP": "U", "DOWN": "D", "LEFT": "L", "RIGHT": "R", "↑": "U", "↓": "D", "←": "L", "→": "R"}
        d = alias.get(d, d)
        if d not in ARROW_GLYPHS:
            return {"ok": False, "status": "invalid", "error": f"invalid direction: {direction}"}

        t = time.monotonic() if now is None else float(now)
        with self._lock:
            self._maybe_expire_locked(t)
            if bank and bank.lower() in STRATAGEM_BANKS and bank.lower() != self.active_bank:
                self.active_bank = bank.lower()
                self.buffer.clear()
            self.last_input_ts = t
            self.buffer.append(d)
            cands = self._candidates_locked()
            if not cands:
                # Reset and retry as a fresh 1-step sequence
                self.buffer = [d]
                cands = self._candidates_locked()
                if not cands:
                    self.buffer.clear()
                    return {"ok": True, "status": "miss", "bank": self.active_bank, "buffer": [], "candidates": []}

            for item in cands:
                seq = [str(x).upper() for x in (item.get("seq") or [])]
                if seq == self.buffer:
                    self.buffer.clear()
                    return {
                        "ok": True,
                        "status": "deploy",
                        "bank": self.active_bank,
                        "deployed": {
                            "id": item.get("id"),
                            "label": item.get("label"),
                            "icon": item.get("icon", "⚡"),
                            "cmd": item.get("cmd", ""),
                            "seq": seq,
                        },
                        "buffer": [],
                        "candidates": [],
                    }
            return {
                "ok": True,
                "status": "progress",
                "bank": self.active_bank,
                "buffer": list(self.buffer),
                "buffer_glyphs": "".join(ARROW_GLYPHS[x] for x in self.buffer),
                "candidates": [
                    {"id": s.get("id"), "label": s.get("label"), "seq": s.get("seq")}
                    for s in cands
                ],
            }


# ---------------------------------------------------------------------------
# Head-Pose 3DoF/6DoF IMU Gesture Detector (Nod / Shake / Pan / Gaze Assist)
# ---------------------------------------------------------------------------

def quat_to_euler_deg(qx: float, qy: float, qz: float, qw: float) -> Tuple[float, float, float]:
    """Convert unit quaternion (x, y, z, w) to (yaw_deg, pitch_deg, roll_deg)."""
    norm = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
    if norm <= 1e-9:
        return (0.0, 0.0, 0.0)
    x, y, z, w = qx / norm, qy / norm, qz / norm, qw / norm
    # Pitch (X)
    sinp = max(-1.0, min(1.0, 2.0 * (w * x + y * z)))
    pitch = math.degrees(math.asin(sinp))
    # Yaw (Y / Z-up or Y-up standard XR convention)
    siny_cosp = 2.0 * (w * y - z * x)
    cosy_cosp = 1.0 - 2.0 * (x * x + y * y)
    yaw = math.degrees(math.atan2(siny_cosp, cosy_cosp))
    # Roll (Z)
    sinr_cosp = 2.0 * (w * z + x * y)
    cosr_cosp = 1.0 - 2.0 * (y * y + z * z)
    roll = math.degrees(math.atan2(sinr_cosp, cosr_cosp))
    return (yaw, pitch, roll)


def _wrap_deg(angle: float) -> float:
    return ((float(angle) + 180.0) % 360.0) - 180.0


class ImuGestureTracker:
    """Safe, debounced head-pose tracker for XREAL HID IMU & Android XR rotation vector.

    Every gesture (gaze cursor assist, workspace head-pan, nod-to-approve, shake-to-dismiss)
    is strictly gated by user opt-in config + hysteresis + refractory cooldown so natural
    head movement never triggers false desktop commands.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.origin_yaw = 0.0
        self.origin_pitch = 0.0
        self.origin_roll = 0.0
        self.calibrated = False
        self.last_yaw = 0.0
        self.last_pitch = 0.0
        self.last_roll = 0.0
        self._history: Deque[Tuple[float, float, float]] = collections.deque(maxlen=64)
        self._last_nod_ts = -1e9
        self._last_pan_ts = -1e9
        self._pan_latched_side = 0  # -1 left, 0 center, +1 right

    def recenter(self) -> Dict[str, float]:
        with self._lock:
            self.origin_yaw = self.last_yaw
            self.origin_pitch = self.last_pitch
            self.origin_roll = self.last_roll
            self.calibrated = True
            self._history.clear()
            self._pan_latched_side = 0
            return {"yaw": self.origin_yaw, "pitch": self.origin_pitch, "roll": self.origin_roll}

    def feed(
        self,
        *,
        yaw_deg: Optional[float] = None,
        pitch_deg: Optional[float] = None,
        roll_deg: Optional[float] = None,
        quat: Optional[Sequence[float]] = None,
        imu_cfg: Optional[Dict[str, Any]] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        if quat is not None and len(quat) >= 4:
            yaw, pitch, roll = quat_to_euler_deg(float(quat[0]), float(quat[1]), float(quat[2]), float(quat[3]))
        else:
            yaw = float(yaw_deg or 0.0)
            pitch = float(pitch_deg or 0.0)
            roll = float(roll_deg or 0.0)

        t = time.monotonic() if now is None else float(now)
        cfg = imu_cfg or DEFAULT_XR_CONFIG["imu"]
        events: List[Dict[str, Any]] = []

        with self._lock:
            if not self.calibrated:
                self.origin_yaw, self.origin_pitch, self.origin_roll = yaw, pitch, roll
                self.calibrated = True
            prev_yaw = self.last_yaw
            prev_pitch = self.last_pitch
            self.last_yaw, self.last_pitch, self.last_roll = yaw, pitch, roll

            rel_yaw = _wrap_deg(yaw - self.origin_yaw)
            rel_pitch = _wrap_deg(pitch - self.origin_pitch)
            rel_roll = _wrap_deg(roll - self.origin_roll)

            self._history.append((t, rel_yaw, rel_pitch))
            # Prune samples older than 1.2s
            while self._history and (t - self._history[0][0]) > 1.2:
                self._history.popleft()

            if not cfg.get("enabled", False):
                return {"yaw": round(rel_yaw, 2), "pitch": round(rel_pitch, 2), "roll": round(rel_roll, 2), "events": []}

            # 1. Opt-in Gaze Cursor Assist (delta motion outside deadzone)
            if cfg.get("gaze_cursor_assist", False):
                dyaw = _wrap_deg(yaw - prev_yaw)
                dpitch = _wrap_deg(pitch - prev_pitch)
                dz = float(cfg.get("gaze_deadzone_deg", 1.2))
                sens = float(cfg.get("gaze_sensitivity", 16.0))
                if abs(dyaw) >= dz or abs(dpitch) >= dz:
                    events.append({"kind": "pointer.rel", "dx": round(dyaw * sens, 2), "dy": round(-dpitch * sens, 2)})

            # 2. Opt-in Head-Pan Workspace Switching with hysteresis
            if cfg.get("head_pan_workspace", False):
                thresh = max(15.0, float(cfg.get("head_pan_yaw_deg", 28.0)))
                cd = max(0.4, float(cfg.get("head_pan_cooldown_s", 1.4)))
                if abs(rel_yaw) < thresh * 0.55:
                    self._pan_latched_side = 0
                elif (t - self._last_pan_ts) >= cd:
                    if rel_yaw >= thresh and self._pan_latched_side != 1:
                        self._pan_latched_side = 1
                        self._last_pan_ts = t
                        events.append({"kind": "workspace.next", "source": "imu.pan"})
                    elif rel_yaw <= -thresh and self._pan_latched_side != -1:
                        self._pan_latched_side = -1
                        self._last_pan_ts = t
                        events.append({"kind": "workspace.prev", "source": "imu.pan"})

            # 3. Opt-in Nod (Approve) & Shake (Dismiss) — orthogonal oscillation check
            nod_cd = max(0.6, float(cfg.get("nod_cooldown_s", 1.8)))
            if len(self._history) >= 5 and (t - self._last_nod_ts) >= nod_cd:
                ys = [h[1] for h in self._history]
                ps = [h[2] for h in self._history]
                span_y = max(ys) - min(ys)
                span_p = max(ps) - min(ps)
                nod_amp = max(6.0, float(cfg.get("nod_amp_deg", 10.0)))
                shake_amp = max(6.0, float(cfg.get("shake_amp_deg", 12.0)))

                if cfg.get("nod_approve_enabled", False) and span_p >= nod_amp and span_p >= span_y * 1.65:
                    # Require pitch excursion away from window start followed by return (works at any resting neck angle)
                    excursions = [abs(p - ps[0]) for p in ps]
                    mid_idx = excursions.index(max(excursions))
                    if 1 <= mid_idx <= len(ps) - 2 and abs(ps[-1] - ps[0]) < span_p * 0.55:
                        self._last_nod_ts = t
                        self._history.clear()
                        events.append({"kind": "decision.approve", "source": "imu.nod"})
                elif cfg.get("shake_dismiss_enabled", False) and span_y >= shake_amp and span_y >= span_p * 1.65:
                    idx_min = ys.index(min(ys))
                    idx_max = ys.index(max(ys))
                    if abs(idx_max - idx_min) >= 1 and 0 < max(idx_min, idx_max) < len(ys):
                        self._last_nod_ts = t
                        self._history.clear()
                        events.append({"kind": "decision.dismiss", "source": "imu.shake"})

        return {
            "yaw": round(rel_yaw, 2),
            "pitch": round(rel_pitch, 2),
            "roll": round(rel_roll, 2),
            "events": events,
        }


# ---------------------------------------------------------------------------
# Spatial 60Hz Window Mover & Resizer
# ---------------------------------------------------------------------------

class SpatialWindowSession:
    """Tracks live air-pinch window grabs and two-hand pinch resizes over Hyprland IPC."""

    def __init__(self, hypr: HyprBridge) -> None:
        self.hypr = hypr
        self._lock = threading.Lock()
        self.mode = ""  # "" | "grab" | "resize"
        self.addr = ""
        self.orig_x = 0
        self.orig_y = 0
        self.orig_w = 0
        self.orig_h = 0
        self.work = (0, 32, 1920, 1048)
        self.was_floating = False
        self.last_apply = 0.0

    def _begin_common(self, mode: str) -> Dict[str, Any]:
        aw = self.hypr.active_window()
        addr = str(aw.get("address") or "")
        if not addr:
            return {"ok": False, "error": "no active window"}
        if _awnix_wm is not None:
            if _awnix_wm.is_special_workspace(aw):
                return {"ok": False, "error": "window_in_special_workspace"}
            info = _awnix_wm.classify_window(aw)
            if not info.get("manageable"):
                return {"ok": False, "error": f"protected_{info['role']}"}
        at = aw.get("at") or [0, 0]
        sz = aw.get("size") or [0, 0]
        if int(sz[0]) < 80 or int(sz[1]) < 60:
            return {"ok": False, "error": "active window too small"}
        try:
            wa = self.hypr.work_area(client=aw)
        except TypeError:
            wa = self.hypr.work_area()
        with self._lock:
            self.mode = mode
            self.addr = addr
            self.orig_x, self.orig_y = int(at[0]), int(at[1])
            self.orig_w, self.orig_h = int(sz[0]), int(sz[1])
            self.was_floating = bool(aw.get("floating"))
            self.work = wa
            self.last_apply = 0.0
        if not self.was_floating:
            self.hypr.batch([
                f"dispatch setfloating address:{addr}",
                f"dispatch resizewindowpixel exact {self.orig_w} {self.orig_h},address:{addr}",
                f"dispatch movewindowpixel exact {self.orig_x} {self.orig_y},address:{addr}",
                f"dispatch alterzorder top,address:{addr}",
            ])
        return {"ok": True, "mode": mode, "address": addr, "rect": [self.orig_x, self.orig_y, self.orig_w, self.orig_h]}

    def grab_begin(self) -> Dict[str, Any]:
        return self._begin_common("grab")

    def grab_move(self, dx: float, dy: float, gain: float = 1.25) -> Dict[str, Any]:
        with self._lock:
            if self.mode != "grab" or not self.addr:
                return {"ok": False, "error": "no active grab"}
            now = time.monotonic()
            if (now - self.last_apply) < 0.014:
                return {"ok": True, "throttled": True}
            self.last_apply = now
            wx, wy, ww, wh = self.work
            nx = max(wx - int(self.orig_w * 0.35), min(wx + ww - 120, int(round(self.orig_x + dx * gain))))
            ny = max(wy, min(wy + wh - 80, int(round(self.orig_y + dy * gain))))
            addr = self.addr
        self.hypr.dispatch("movewindowpixel", f"exact {nx} {ny},address:{addr}")
        return {"ok": True, "x": nx, "y": ny}

    def resize_begin(self) -> Dict[str, Any]:
        return self._begin_common("resize")

    def resize_update(self, scale: float, *, axis: str = "both", scale_x: Optional[float] = None, scale_y: Optional[float] = None) -> Dict[str, Any]:
        with self._lock:
            if self.mode != "resize" or not self.addr:
                return {"ok": False, "error": "no active resize"}
            now = time.monotonic()
            if (now - self.last_apply) < 0.014:
                return {"ok": True, "throttled": True}
            self.last_apply = now
            wx, wy, ww, wh = self.work
            ax = axis if axis in ("x", "y", "both") else "both"
            sx = max(0.25, min(2.5, float(scale if scale_x is None else scale_x)))
            sy = max(0.25, min(2.5, float(scale if scale_y is None else scale_y)))
            nw = self.orig_w if ax == "y" else max(380, min(ww, int(round(self.orig_w * sx))))
            nh = self.orig_h if ax == "x" else max(240, min(wh, int(round(self.orig_h * sy))))
            cx = self.orig_x + self.orig_w // 2
            cy = self.orig_y + self.orig_h // 2
            nx = max(wx + 4, min(wx + ww - nw - 4, cx - nw // 2))
            ny = max(wy + 2, min(wy + wh - nh - 2, cy - nh // 2))
            addr = self.addr
        self.hypr.batch([
            f"dispatch resizewindowpixel exact {nw} {nh},address:{addr}",
            f"dispatch movewindowpixel exact {nx} {ny},address:{addr}",
        ])
        return {"ok": True, "w": nw, "h": nh, "x": nx, "y": ny, "axis": ax}

    def end(self) -> Dict[str, Any]:
        with self._lock:
            addr = self.addr
            prev = self.mode
            self.mode = ""
            self.addr = ""
        if addr:
            if _awnix_wm is not None:
                _awnix_wm.focus_or_raise(addr, clients=[], _hypr_batch_fn=self.hypr.batch)
            else:
                self.hypr.batch([
                    f"dispatch alterzorder top,address:{addr}",
                    f"dispatch focuswindow address:{addr}",
                ])
        return {"ok": True, "ended": prev or "none"}


# ---------------------------------------------------------------------------
# Unified Spatial Action Bus
# ---------------------------------------------------------------------------

def _bin_path(name: str) -> str:
    p = LOCAL_BIN / name
    return str(p) if p.is_file() else name


ALLOWED_EXEC_PRESETS: Dict[str, Callable[[], str]] = {
    "terminal": lambda: f"{_bin_path('awdesk')} terminal",
    "radial": lambda: _bin_path("awnix-radial"),
    "palette": lambda: _bin_path("awnix-palette"),
    "stratagem": lambda: _bin_path("awnix-stratagem"),
    "glyph_cast": lambda: _bin_path("awnix-glyph-cast"),
    "draw_type": lambda: _bin_path("awnix-draw-type"),
    "mission_control": lambda: _bin_path("awnix-mission-control"),
    "stage_toggle": lambda: f"{_bin_path('awnix-layout-mode')} toggle",
    "stage_cascade": lambda: f"{_bin_path('awnix-stage-cascade')} toggle",
    "clean_desktop": lambda: f"{_bin_path('aither-desktop')} toggle-layout",
    "uprize_shell": lambda: f"{_bin_path('aither-desktop')} set-shell uprizeos",
    "aither_shell": lambda: f"{_bin_path('aither-desktop')} set-shell aitheros",
    "hearth_shell": lambda: f"{_bin_path('aither-desktop')} set-shell hearth",
    "dictate": lambda: f"{_bin_path('awnix-dictate')} toggle",
    "voice_talk": lambda: f"{_bin_path('awnix-voice')} toggle",
    "read_aloud": lambda: f"{_bin_path('awnix-read-aloud')} toggle",
    "agent_do": lambda: _bin_path("awnix-agent-do"),
    "vision_snip": lambda: f"{_bin_path('awnix-screenshot')} vision",
    "decisions": lambda: f"{_bin_path('awnix-open-app')} http://127.0.0.1:9446/decisions",
    "chat": lambda: f"{_bin_path('awnix-open-app')} http://127.0.0.1:9446/chat",
    "strata_files": lambda: _bin_path("awnix-strata-files"),
    "control_center": lambda: _bin_path("awnix-console-app"),
    "sunshine_restart": lambda: "systemctl --user restart awnix-sunshine.service",
}


class SpatialGestureBus:
    """Executes hardware-agnostic XR gestures, runes, stratagems, IMU events, and macros."""

    def __init__(
        self,
        *,
        injector: Optional[InputInjector] = None,
        runes: Optional[AirRuneEngine] = None,
        stratagems: Optional[AirStratagemEngine] = None,
        imu: Optional[ImuGestureTracker] = None,
        config_path: Optional[Path] = None,
        dry_run: bool = False,
    ) -> None:
        self.injector = injector if injector is not None else InputInjector()
        self.hypr = self.injector.hypr
        self.runes = runes if runes is not None else AirRuneEngine()
        self.stratagems = stratagems if stratagems is not None else AirStratagemEngine()
        self.imu = imu if imu is not None else ImuGestureTracker()
        self.window_session = SpatialWindowSession(self.hypr)
        self.config_path = config_path or XR_CONFIG_FILE
        self.dry_run = bool(dry_run)
        self.accessibility = AccessibilityEngine(config=self.config().get("accessibility"))
        self.history: Deque[Dict[str, Any]] = collections.deque(maxlen=40)

    def config(self) -> Dict[str, Any]:
        return load_xr_config(self.config_path)

    def accessibility_status(self) -> Dict[str, Any]:
        return self.accessibility.status()

    def set_accessibility_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        st = self.accessibility.apply_config(patch or {})
        cur = self.config()
        cur["accessibility"] = self.accessibility.config()
        save_xr_config(cur, self.config_path)
        return st

    def ingest_face_accessibility(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        data = payload if isinstance(payload, dict) else {"landmarks_478": payload}
        res = self.accessibility.process_frame(data, now=data.get("now"))
        dispatched: List[Dict[str, Any]] = []
        for act in res.get("actions") or []:
            if isinstance(act, dict) and act.get("action"):
                dispatched.append(self.dispatch(act))
        for trig in res.get("triggered") or []:
            if isinstance(trig, str) and trig.startswith("pause:"):
                self._osd("⏸ Hands-Free Paused (Safe Rest)")
            elif isinstance(trig, str) and trig.startswith("resume:"):
                self._osd("▶ Hands-Free Active")
        res["dispatched"] = dispatched
        return res

    def _record(self, action: str, result: Dict[str, Any]) -> Dict[str, Any]:
        self.history.append({"ts": round(time.time(), 3), "action": action, "ok": bool(result.get("ok"))})
        return result

    def _spawn(self, cmd: str) -> Dict[str, Any]:
        if self.dry_run:
            return {"ok": True, "dry_run": True, "cmd": cmd}
        try:
            subprocess.Popen(
                ["bash", "-lc", cmd],
                env=hypr_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"ok": True, "cmd": cmd}
        except Exception as exc:
            return {"ok": False, "cmd": cmd, "error": str(exc)}

    def _osd(self, msg: str) -> None:
        if self.dry_run or not self.config().get("gestures", {}).get("osd_enabled", True):
            return
        try:
            subprocess.Popen(
                ["notify-send", "-a", "Aither XR", "-t", "1600", msg],
                env=hypr_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:
            pass

    def _stage_ipc(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if self.dry_run:
            return {"ok": True, "dry_run": True, "stage": payload}
        sp = runtime_dir() / "awnix-stage.sock"
        if not sp.exists():
            return None
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.4)
        try:
            s.connect(str(sp))
            s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            raw = s.recv(4096).decode("utf-8", "ignore").strip()
            return json.loads(raw) if raw else {"ok": True}
        except Exception:
            return None
        finally:
            try:
                s.close()
            except OSError:
                pass

    def _scrubber_ipc(self, payload: Dict[str, Any]) -> bool:
        if self.dry_run:
            return True
        sp = runtime_dir() / "awnix-desktop-scrubber.sock"
        if not sp.exists():
            return False
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.35)
        try:
            s.connect(str(sp))
            s.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            return True
        except Exception:
            return False
        finally:
            try:
                s.close()
            except OSError:
                pass

    def _ptt_room(self, verb: str) -> Dict[str, Any]:
        if self.dry_run:
            return {"ok": True, "dry_run": True, "ptt": verb}
        try:
            req = urllib.request.Request(f"http://127.0.0.1:9446/api/room/{verb}", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                return {"ok": 200 <= resp.status < 300, "status": resp.status}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def dispatch(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        action = str(payload.get("action") or payload.get("gesture") or "").strip().lower()
        if not action:
            return {"ok": False, "error": "missing action"}
        cfg = self.config()
        gcfg = cfg.get("gestures") or {}

        # --- Pointer & Click / Scroll ---
        if action == "pointer.move":
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "nx": payload.get("nx"), "ny": payload.get("ny")})
            return self._record(action, self.injector.move_normalized(float(payload.get("nx", 0.5)), float(payload.get("ny", 0.5)), str(payload.get("monitor") or "")))

        if action == "pointer.rel":
            gain = float(payload.get("gain") or gcfg.get("pointer_gain", 1.45))
            dx = float(payload.get("dx", 0.0)) * gain
            dy = float(payload.get("dy", 0.0)) * gain
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "dx": dx, "dy": dy})
            return self._record(action, self.injector.move_relative(dx, dy))

        if action in ("pointer.click", "pointer.rclick", "pointer.mclick", "pointer.dblclick"):
            btn = "right" if action == "pointer.rclick" else ("middle" if action == "pointer.mclick" else "left")
            cnt = 2 if action == "pointer.dblclick" else int(payload.get("count") or 1)
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "button": btn, "count": cnt})
            return self._record(action, self.injector.click(btn, nx=payload.get("nx"), ny=payload.get("ny"), count=cnt))

        if action in ("pointer.down", "pointer.up"):
            btn = str(payload.get("button") or "left")
            pressed = action == "pointer.down"
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "button": btn, "pressed": pressed})
            return self._record(action, self.injector.button_state(btn, pressed))

        if action == "pointer.scroll":
            sg = float(gcfg.get("scroll_gain", 18.0))
            dx = float(payload.get("dx", 0.0)) * sg
            dy = float(payload.get("dy", 0.0)) * sg
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "dx": dx, "dy": dy})
            return self._record(action, self.injector.scroll(dx=dx, dy=dy))

        # --- Spatial Window Manipulation ---
        if action == "window.grab_begin":
            return self._record(action, {"ok": True, "dry_run": True} if self.dry_run else self.window_session.grab_begin())
        if action == "window.grab_move":
            gain = float(gcfg.get("window_grab_gain", 1.25))
            return self._record(action, {"ok": True, "dry_run": True} if self.dry_run else self.window_session.grab_move(float(payload.get("dx", 0.0)), float(payload.get("dy", 0.0)), gain=gain))
        if action in ("window.grab_end", "window.resize_end"):
            return self._record(action, {"ok": True, "dry_run": True} if self.dry_run else self.window_session.end())
        if action == "window.resize_begin":
            return self._record(action, {"ok": True, "dry_run": True} if self.dry_run else self.window_session.resize_begin())
        if action == "window.resize_update":
            return self._record(
                action,
                {"ok": True, "dry_run": True}
                if self.dry_run
                else self.window_session.resize_update(
                    float(payload.get("scale", 1.0)),
                    axis=str(payload.get("axis") or "both"),
                    scale_x=payload.get("scale_x"),
                    scale_y=payload.get("scale_y"),
                ),
            )

        if action in ("window.snap_left", "window.snap_right", "window.maximize"):
            pos = "left" if action.endswith("left") else ("right" if action.endswith("right") else "max")
            resp = self._stage_ipc({"cmd": "snap", "pos": pos})
            if resp and resp.get("ok"):
                return self._record(action, {"ok": True, "pos": pos, "via": "stage_ipc"})
            return self._record(action, self._spawn(f"{_bin_path('awnix-stage')} --snap {pos}"))

        if action == "window.fullscreen":
            return self._record(action, {"ok": True, "dry_run": True} if self.dry_run else {"ok": self.hypr.dispatch("fullscreen", "1")})

        if action == "window.minimize":
            if not self.dry_run and _awnix_wm is not None:
                aw = self.hypr.active_window()
                if aw and not _awnix_wm.classify_window(aw).get("minimizable"):
                    return self._record(action, {"ok": False, "error": "not_minimizable"})
            return self._record(action, self._spawn(f"{_bin_path('awnix-mmo-hotbar')} send-active"))

        if action == "window.close":
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True})
            if _awnix_wm is not None:
                aw = self.hypr.active_window()
                addr = str(aw.get("address") or "").strip()
                if not addr:
                    return self._record(action, {"ok": False, "error": "no active window"})
                res = _awnix_wm.close_window(addr, client=aw, _hypr_batch_fn=self.hypr.batch)
                return self._record(action, res)
            return self._record(action, {"ok": self.hypr.dispatch("killactive")})

        if action == "window.pip":
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True})
            aw = self.hypr.active_window()
            addr = str(aw.get("address") or "")
            if not addr:
                return self._record(action, {"ok": False, "error": "no active window"})
            ok = self.hypr.dispatch("pin", f"address:{addr}")
            return self._record(action, {"ok": ok, "address": addr})

        if action == "window.opacity":
            alpha = max(0.35, min(1.0, float(payload.get("alpha", 1.0))))
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "alpha": alpha})
            aw = self.hypr.active_window()
            addr = str(aw.get("address") or "")
            if not addr:
                return self._record(action, {"ok": False, "error": "no active window"})
            ok = self.hypr.dispatch("setprop", f"address:{addr}", "alpha", f"{alpha:.2f}")
            return self._record(action, {"ok": ok, "alpha": alpha})

        # --- Workspaces & Window Layers ---
        if action == "workspace.next":
            self._osd("▸ Next Workspace")
            return self._record(action, {"ok": True, "dry_run": True} if self.dry_run else {"ok": self.hypr.dispatch("workspace", "e+1")})
        if action == "workspace.prev":
            self._osd("◂ Prev Workspace")
            return self._record(action, {"ok": True, "dry_run": True} if self.dry_run else {"ok": self.hypr.dispatch("workspace", "e-1")})
        if action == "workspace.goto":
            ws = str(payload.get("workspace") or "1").strip()
            if not ws.isdigit():
                return self._record(action, {"ok": False, "error": "workspace must be numeric"})
            return self._record(action, {"ok": True, "dry_run": True, "workspace": ws} if self.dry_run else {"ok": self.hypr.dispatch("workspace", ws), "workspace": ws})
        if action in ("workspace.carry_left", "workspace.carry_right"):
            target = "r-1" if action.endswith("left") else "r+1"
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True})
            if _awnix_wm is not None:
                aw = self.hypr.active_window()
                if aw and (_awnix_wm.is_special_workspace(aw) or not _awnix_wm.classify_window(aw).get("manageable")):
                    return self._record(action, {"ok": False, "error": "window_not_movable"})
            return self._record(action, {"ok": self.hypr.dispatch("movetoworkspace", target)})
        if action == "workspace.scrubber_open":
            if self._scrubber_ipc({"cmd": "open"}):
                return self._record(action, {"ok": True, "via": "scrubber_ipc"})
            return self._record(action, self._spawn(f"{_bin_path('awnix-desktop-scrubber')} toggle"))
        if action == "workspace.scrubber_step":
            delta = 1 if int(payload.get("delta", 1)) >= 0 else -1
            return self._record(action, {"ok": self._scrubber_ipc({"cmd": "scrub", "delta": delta}), "delta": delta})
        if action in ("workspace.scrubber_commit", "workspace.scrubber_cancel"):
            cmd = "commit" if action.endswith("commit") else "cancel"
            return self._record(action, {"ok": self._scrubber_ipc({"cmd": cmd})})

        if action in ("layer.next", "layer.prev"):
            arg = "prev" if action.endswith("prev") else ""
            return self._record(action, {"ok": True, "dry_run": True} if self.dry_run else {"ok": self.hypr.dispatch("cyclenext", arg)})

        # --- Shell / Stage / Radial / Palette / Voice / Agent ---
        direct_preset_map = {
            "stage.toggle": "stage_toggle",
            "stage.cascade": "stage_cascade",
            "mission_control": "mission_control",
            "clean_desktop": "clean_desktop",
            "radial.open": "radial",
            "palette.open": "palette",
            "stratagem.open": "stratagem",
            "glyph.open": "glyph_cast",
            "draw_type.open": "draw_type",
            "voice.dictate": "dictate",
            "voice.talk": "voice_talk",
            "voice.read_aloud": "read_aloud",
            "vision.ask": "vision_snip",
        }
        if action in direct_preset_map:
            preset = direct_preset_map[action]
            return self._record(action, self._spawn(ALLOWED_EXEC_PRESETS[preset]()))

        if action == "voice.ptt_start":
            self._osd("◉ PTT Listening")
            return self._record(action, self._ptt_room("ptt_start"))
        if action == "voice.ptt_stop":
            self._osd("✦ Voice Sent")
            return self._record(action, self._ptt_room("ptt_stop"))

        if action == "agent.do":
            prompt = str(payload.get("prompt") or "").strip()
            if prompt:
                self._osd("⚡ Aither Agent-Do")
                if self.dry_run:
                    return self._record(action, {"ok": True, "dry_run": True, "prompt": prompt})
                subprocess.Popen(
                    [_bin_path("awnix-agent-do"), "--prompt", prompt],
                    env=hypr_env(),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return self._record(action, {"ok": True, "dispatched": True, "prompt": prompt[:120]})
            return self._record(action, self._spawn(_bin_path("awnix-agent-do")))

        # --- Air-Rune ($1 Unistroke) ---
        if action == "rune.stroke":
            pts = payload.get("points") or []
            min_sc = float(payload.get("min_score") or gcfg.get("rune_min_score", 0.68))
            res = self.runes.recognize(pts, min_score=min_sc)
            if res.get("matched") and res.get("cmd") and payload.get("execute", True):
                self._osd(f"{res.get('glyph', '✦')} {res.get('name', 'Rune')}")
                res["exec"] = self._spawn(str(res["cmd"]))
            return self._record(action, res)

        if action == "rune.teach":
            return self._record(
                action,
                self.runes.teach(
                    str(payload.get("id") or payload.get("name") or "custom"),
                    str(payload.get("name") or "Custom Rune"),
                    str(payload.get("glyph") or "✦"),
                    str(payload.get("cmd") or ""),
                    payload.get("points") or [],
                ),
            )

        # --- Tactical Air-Stratagem ---
        if action == "stratagem.dir":
            res = self.stratagems.push(str(payload.get("dir") or payload.get("direction") or ""), bank=payload.get("bank"))
            if res.get("status") == "deploy" and isinstance(res.get("deployed"), dict):
                dep = res["deployed"]
                self._osd(f"{dep.get('icon', '⚡')} {dep.get('label', 'Stratagem')}")
                if dep.get("cmd") and payload.get("execute", True):
                    res["exec"] = self._spawn(str(dep["cmd"]))
            return self._record(action, res)

        if action == "stratagem.bank":
            return self._record(action, {"ok": True, **self.stratagems.set_bank(str(payload.get("bank") or "next"))})

        if action == "stratagem.reset":
            return self._record(action, {"ok": True, **self.stratagems.reset()})

        # --- IMU Head-Pose Intake ---
        if action == "imu.recenter":
            return self._record(action, {"ok": True, "origin": self.imu.recenter()})

        if action == "imu.pose":
            imu_res = self.imu.feed(
                yaw_deg=payload.get("yaw"),
                pitch_deg=payload.get("pitch"),
                roll_deg=payload.get("roll"),
                quat=payload.get("quat"),
                imu_cfg=cfg.get("imu"),
            )
            dispatched: List[Dict[str, Any]] = []
            for ev in imu_res.get("events") or []:
                ev_kind = str(ev.get("kind") or "")
                if ev_kind:
                    dispatched.append(self.dispatch({"action": ev_kind, **{k: v for k, v in ev.items() if k != "kind"}}))
            imu_res["ok"] = True
            imu_res["dispatched"] = dispatched
            return imu_res

        # --- Hands-Free Accessibility (Eyes / Head / Mouth) ---
        if action == "accessibility.face":
            return self.ingest_face_accessibility(payload)
        if action == "accessibility.config":
            patch = {k: v for k, v in payload.items() if k not in ("action", "gesture")}
            return self._record(action, self.set_accessibility_config(patch))
        if action == "accessibility.pause":
            return self._record(action, self.set_accessibility_config({"paused": True}))
        if action == "accessibility.resume":
            return self._record(action, self.set_accessibility_config({"paused": False}))
        if action == "accessibility.toggle_pause":
            return self._record(action, self.set_accessibility_config({"toggle_pause": True}))
        if action == "accessibility.recenter":
            return self._record(action, {"ok": True, "origin": self.accessibility.recenter_head()})

        # --- Decision Card Hands-Free Approve / Dismiss ---
        if action in ("decision.approve", "decision.dismiss"):
            verb = "approve" if action.endswith("approve") else "dismiss"
            self._osd("✓ Decision Approved" if verb == "approve" else "✕ Decision Dismissed")
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "decision": verb})
            key = "Return" if verb == "approve" else "Escape"
            return self._record(action, self.injector.send_shortcut("", key))

        # --- Media / Brightness / Volume / Text / Shortcuts ---
        if action == "media.brightness":
            delta = max(-25, min(25, int(payload.get("delta", 5))))
            sign = f"{abs(delta)}%+" if delta >= 0 else f"{abs(delta)}%-"
            return self._record(action, self._spawn(f"brightnessctl set {sign}"))

        if action == "media.volume":
            delta = max(-25, min(25, int(payload.get("delta", 5))))
            sign = f"{abs(delta)}%+" if delta >= 0 else f"{abs(delta)}%-"
            return self._record(action, self._spawn(f"wpctl set-volume -l 1.25 @DEFAULT_AUDIO_SINK@ {sign}"))

        if action == "input.type":
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "text": str(payload.get("text") or "")})
            return self._record(action, self.injector.type_text(str(payload.get("text") or "")))

        if action == "input.shortcut":
            if self.dry_run:
                return self._record(action, {"ok": True, "dry_run": True, "mods": payload.get("mods"), "key": payload.get("key")})
            return self._record(action, self.injector.send_shortcut(str(payload.get("mods") or ""), str(payload.get("key") or "")))

        if action == "exec.preset":
            preset = str(payload.get("preset") or "").strip()
            fn = ALLOWED_EXEC_PRESETS.get(preset)
            if fn is None:
                return self._record(action, {"ok": False, "error": f"unknown preset: {preset}"})
            return self._record(action, self._spawn(fn()))

        # --- Multi-Step Automation Macros ---
        if action == "macro.run":
            macro_id = str(payload.get("id") or payload.get("macro") or "").strip()
            macros = cfg.get("macros") or {}
            m = macros.get(macro_id)
            if not isinstance(m, dict):
                return self._record(action, {"ok": False, "error": f"unknown macro: {macro_id}"})
            self._osd(f"{m.get('icon', '⚡')} {m.get('label', macro_id)}")
            results = []
            for step in (m.get("steps") or [])[:10]:
                if isinstance(step, dict) and step.get("action") != "macro.run":
                    results.append(self.dispatch(step))
            return self._record(action, {"ok": True, "macro": macro_id, "steps": results})

        if action == "macro.save":
            macro_id = "".join(c for c in str(payload.get("id") or "").lower() if c.isalnum() or c in "-_")[:48]
            steps = payload.get("steps")
            if not macro_id or not isinstance(steps, list) or not steps:
                return self._record(action, {"ok": False, "error": "macro id and non-empty steps list required"})
            clean_steps = [s for s in steps[:10] if isinstance(s, dict) and s.get("action") and s.get("action") != "macro.run"]
            if not clean_steps:
                return self._record(action, {"ok": False, "error": "no valid macro steps"})
            cur = self.config()
            cur.setdefault("macros", {})[macro_id] = {
                "label": str(payload.get("label") or macro_id)[:64],
                "icon": str(payload.get("icon") or "⚡")[:4],
                "desc": str(payload.get("desc") or "")[:160],
                "steps": clean_steps,
            }
            save_xr_config(cur, self.config_path)
            return self._record(action, {"ok": True, "macro": macro_id, "saved": True})

        return self._record(action, {"ok": False, "error": f"unknown action: {action}"})
