#!/usr/bin/env python3
"""awnix_os_control — Unified <50ms OS Control Registry, Voice Dispatcher & Tier Safety Gate.

Single source of truth for deterministic OS configuration & control across:
  - Voice daemons (`awnix-fairy-voice`, `awnix-voice`, `awnix-voice-remote`)
  - Computer-use agent (`awdive` :9452 `/instant` & `instant_grammar.py`)
  - Shell supervisor & Action Bar (`aither-desktop` :47936 `/os/*`, `awnix-control-center.sock`)
  - Decision Cards (`awnix-decisions` confirmation callbacks)

Features:
  - 9-domain declarative registry (`shell`, `audio`, `display`, `connectivity`,
    `power`, `windows`, `apps`, `services`, `privacy`) matching `os-control-contract.json`
  - <5ms zero-LLM natural-language parser + structured LLM fallback validator
  - Per-OS-tier voice persona & scope/risk enforcement (`hearth`, `aitheros`,
    `uprizeos`, `fairies`) consuming `awnix_tier_profiles.py` & `~/.config/aither/desktop.json`
  - Fail-closed confirmation gate (15s TTL) + local Decision Card emission (`source: "os-control"`)
  - 10-step pre-mutation Undo Ring (`$XDG_RUNTIME_DIR/awnix-os-control-undo.json`, 0600)
  - Structured JSONL audit log (`~/.local/state/awnix/os-control-audit.jsonl`, 0600)
  - Shared mic-floor lock (`$XDG_RUNTIME_DIR/awnix-voice-mic-owner.json` + `awnix-voice-room-active.ts`)
  - Live HUD/Action Bar receipt file (`$XDG_RUNTIME_DIR/awnix-os-control-receipt.json`, 0600)
"""
from __future__ import annotations

import argparse
import copy
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

_HERE_DIR = str(Path(__file__).resolve().parent)
if _HERE_DIR not in sys.path:
    sys.path.insert(0, _HERE_DIR)
try:
    import awnix_wm as _awnix_wm  # type: ignore
except Exception:
    _awnix_wm = None

SCHEMA_ID = "aither.os_control.v1"
CONTRACT_VERSION = "1.0.0"

CONFIRM_TTL_S = 15.0
UNDO_RING_MAX = 10
LLM_MIN_CONFIDENCE = 0.72
LLM_MAX_BATCH = 3
AUDIT_MAX_BYTES = 2 * 1024 * 1024

RISK_ORDER: Dict[str, int] = {"low": 0, "medium": 1, "high": 2, "deny": 3}

TIER_ALIASES: Dict[str, str] = {
    "hearth": "hearth",
    "home": "hearth",
    "homeos": "hearth",
    "home os": "hearth",
    "family": "hearth",
    "seed": "hearth",
    "aither-hearth": "hearth",
    "aitheros": "aitheros",
    "aither os": "aitheros",
    "aither": "aitheros",
    "pro": "aitheros",
    "workstation": "aitheros",
    "classic": "aitheros",
    "power": "aitheros",
    "uprizeos": "uprizeos",
    "uprize os": "uprizeos",
    "uprize": "uprizeos",
    "uprise": "uprizeos",
    "uprise os": "uprizeos",
    "enterprise": "uprizeos",
    "spatial": "uprizeos",
    "activity": "uprizeos",
    "fairies": "fairies",
    "fairiesos": "fairies",
    "fairies os": "fairies",
    "fairies.space": "fairies",
    "hpc": "fairies",
    "cluster": "fairies",
    "supercomputer": "fairies",
}

DEFAULT_TIER_VOICE_PROFILES: Dict[str, Dict[str, Any]] = {
    "hearth": {
        "tier": "hearth",
        "display_name": "HomeOS",
        "persona": "warm_family",
        "tone": "gentle_plain_english",
        "voice_id": "chatterbox:hearth",
        "speed": 0.96,
        "exaggeration": 0.45,
        "tts_speed": 0.96,
        "tts_exaggeration": 0.45,
        "confirm_risk_min": "medium",
        "allowed_ctrl_scopes": [
            "shell", "shell_switch", "audio", "display", "connectivity",
            "power_basic", "calm", "windows", "apps", "privacy",
        ],
        "blocked_ctrl_scopes": [
            "services_stop", "firewall", "firewall_disable", "tenant", "cluster", "gpu_posture", "ops_telemetry",
        ],
        "audit_log": False,
        "local_only_default": True,
        "system_prompt_hint": (
            "You are Aither in HomeOS (warm, calm, family-friendly, zero technical jargon). "
            "Answer in 1-2 gentle plain-English sentences."
        ),
    },
    "aitheros": {
        "tier": "aitheros",
        "display_name": "AitherOS",
        "persona": "tactical_operator",
        "tone": "crisp_concise",
        "voice_id": "chatterbox:aither",
        "tts_speed": 1.08,
        "tts_exaggeration": 0.35,
        "confirm_risk_min": "high",
        "allowed_ctrl_scopes": ["all_workstation"],
        "blocked_ctrl_scopes": [],
        "audit_log": False,
        "local_only_default": False,
        "system_prompt_hint": (
            "You are Aither in AitherOS (crisp, tactical sovereign workstation operator). "
            "Answer in 1-2 tight spoken sentences with zero filler."
        ),
    },
    "uprizeos": {
        "tier": "uprizeos",
        "display_name": "UprizeOS",
        "persona": "enterprise_exec",
        "tone": "professional_clear",
        "voice_id": "chatterbox:vera",
        "tts_speed": 1.02,
        "tts_exaggeration": 0.30,
        "confirm_risk_min": "medium",
        "allowed_ctrl_scopes": [
            "shell", "shell_switch", "audio", "display", "connectivity",
            "power_basic", "calm", "xr", "windows", "apps",
            "services_read", "ops_telemetry", "privacy", "workos_read",
        ],
        "blocked_ctrl_scopes": ["firewall_disable", "firewall"],
        "audit_log": True,
        "local_only_default": False,
        "system_prompt_hint": (
            "You are Vera in UprizeOS (professional enterprise assistant; OS actions are audit-logged). "
            "Answer clearly in 1-2 concise executive sentences."
        ),
    },
    "fairies": {
        "tier": "fairies",
        "display_name": "FAIRIES",
        "persona": "cluster_commander",
        "tone": "expressive_precise",
        "voice_id": "chatterbox:lyra",
        "tts_speed": 1.04,
        "tts_exaggeration": 0.65,
        "confirm_risk_min": "high",
        "allowed_ctrl_scopes": ["all_cluster_ops", "all_workstation"],
        "blocked_ctrl_scopes": [],
        "audit_log": True,
        "local_only_default": False,
        "system_prompt_hint": (
            "You are Lyra commanding FAIRIES Dual-Plane Server & Supercomputer Cluster OS "
            "(expressive, luminous, yet technically exact). Answer in 1-2 crisp spoken sentences."
        ),
    },
}

# Allowlisted user systemd services that voice/Action Bar may inspect, restart, start, or stop.
ALLOWED_USER_SERVICES: Dict[str, str] = {
    "awdive": "awdive.service",
    "dive": "awdive.service",
    "fairy": "awnix-fairy-voice.service",
    "fairy voice": "awnix-fairy-voice.service",
    "fairy-voice": "awnix-fairy-voice.service",
    "awnix-fairy-voice": "awnix-fairy-voice.service",
    "stt": "awnix-stt.service",
    "whisper": "awnix-stt.service",
    "awnix-stt": "awnix-stt.service",
    "stt shim": "awnix-stt-shim.service",
    "control center": "awnix-control-center.service",
    "awnix-control-center": "awnix-control-center.service",
    "desktop": "aither-desktop.service",
    "aither-desktop": "aither-desktop.service",
    "calm": "awnix-calm.service",
    "awnix-calm": "awnix-calm.service",
    "gestures": "awnix-gestures.service",
    "awnix-gestures": "awnix-gestures.service",
    "xr": "awnix-xr.service",
    "awxr": "awnix-xr.service",
    "awnix-xr": "awnix-xr.service",
    "aac": "awnix-aac.service",
    "awnix-aac": "awnix-aac.service",
    "voice remote": "awnix-voice-remote.service",
    "awnix-voice-remote": "awnix-voice-remote.service",
    "a2ui": "awnix-a2ui-host.service",
    "awnix-a2ui-host": "awnix-a2ui-host.service",
    "hearth": "awnix-hearth-desktop.service",
    "homeos": "awnix-hearth-desktop.service",
    "uprize": "awnix-uprize-desktop.service",
    "uprizeos": "awnix-uprize-desktop.service",
    "aitherd": "aitherd-user.service",
    "aitherd-user": "aitherd-user.service",
    "harness": "adk-harness.service",
    "adk-harness": "adk-harness.service",
    "mission control": "awnix-mission-control.service",
    "awzeal": "awzeal-aithercore-14b-omni.service",
    "stage": "awnix-stage.service",
    "palette": "awnix-palette.service",
    "nexus": "aither-nexus.service",
    "world model": "aither-world-model.service",
}

ALLOWED_APP_LAUNCHES: Dict[str, Tuple[str, List[str]]] = {
    "control center": ("Control Center", ["awnix-control-center", "--show"]),
    "settings": ("Settings", ["awnix-control-center", "--show", "--tab", "aither"]),
    "wifi settings": ("Wi-Fi Settings", ["awnix-control-center", "--show", "--tab", "wifi"]),
    "bluetooth settings": ("Bluetooth Settings", ["awnix-control-center", "--show", "--tab", "bluetooth"]),
    "audio settings": ("Audio Settings", ["awnix-control-center", "--show", "--tab", "audio"]),
    "display settings": ("Display Settings", ["awnix-control-center", "--show", "--tab", "display"]),
    "power settings": ("Power Settings", ["awnix-power", "settings"]),
    "power menu": ("Power Menu", ["awnix-power", "menu"]),
    "browser": ("AitherBrowser", ["awnix-browser"]),
    "aitherbrowser": ("AitherBrowser", ["awnix-browser"]),
    "web": ("AitherBrowser", ["awnix-browser"]),
    "files": ("AitherStrata Files", ["awnix-strata-files"]),
    "file manager": ("AitherStrata Files", ["awnix-strata-files"]),
    "strata files": ("AitherStrata Files", ["awnix-strata-files"]),
    "terminal": ("Terminal", ["awnix-terminal-tab"]),
    "awsh": ("Aither Shell", ["awnix-terminal-tab"]),
    "decisions": ("Decisions Inbox", ["awnix-decisions"]),
    "decision center": ("Decisions Inbox", ["awnix-decisions"]),
    "mission control": ("Mission Control", ["awnix-mission-control"]),
    "theme studio": ("Theme Studio", ["awnix-theme-studio"]),
    "palette": ("Action Bar Palette", ["awnix-palette"]),
    "launcher": ("Action Bar Palette", ["awnix-palette"]),
    "clipboard": ("Clipboard History", ["awnix-palette", "--clipboard"]),
    "voice studio": ("Voice Studio", ["awnix-palette", "--voice"]),
    "aitherone": ("AitherOne Office", ["awnix-aitherone"]),
    "office": ("AitherOne Office", ["awnix-aitherone"]),
    "sheets": ("AitherOne Sheets", ["awnix-aitherone", "#sheets"]),
    "slides": ("AitherOne Slides", ["awnix-aitherone", "#slides"]),
    "artcraft": ("ArtCraft Studio", ["artcraft"]),
    "aac": ("AitherAAC Board", ["awnix-aac"]),
    "gobbonet": ("GobboNet", ["awnix-gobbonet"]),
    "stage manager": ("Stage Manager", ["awnix-stage", "toggle"]),
    "radial": ("Radial Menu", ["awnix-radial"]),
    "capture": ("Screen Capture", ["awnix-capture"]),
    "record": ("Screen Recorder", ["awnix-record"]),
    "awdive": ("awdive HUD", ["awdive", "toggle"]),
}

ALLOWED_POSTURES: Dict[str, str] = {
    "quiet": "quiet",
    "quiet mode": "quiet",
    "park": "quiet",
    "creator": "creator",
    "creator mode": "creator",
    "dual-spirit": "dual-spirit",
    "dual spirit": "dual-spirit",
    "fleet-multi": "fleet-multi",
    "fleet multi": "fleet-multi",
    "default": "fleet-multi",
    "heavy-moe": "heavy-moe",
    "heavy moe": "heavy-moe",
    "deepseek": "heavy-moe",
    "bonsai-4b": "bonsai2-4b",
    "bonsai 4b": "bonsai2-4b",
    "bonsai2-4b": "bonsai2-4b",
    "cpu": "bonsai2-4b",
    "cpu 4b": "bonsai2-4b",
    "local-14b": "aithercore-14b-omni",
    "14b": "aithercore-14b-omni",
    "aithercore-14b-omni": "aithercore-14b-omni",
}

_STATE_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Path & atomic JSON helpers
# ---------------------------------------------------------------------------


def _home_dir(home: Optional[Path] = None) -> Path:
    return Path(home) if home is not None else Path.home()


def _rt_dir(rt_dir: Optional[Path] = None) -> Path:
    if rt_dir is not None:
        return Path(rt_dir)
    raw = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return Path(raw)


def canonical_desktop_config_path(home: Optional[Path] = None) -> Path:
    """Resolve live desktop.json (~/.config/awnix/desktop.json primary, ~/.config/aither/desktop.json fallback)."""
    h = _home_dir(home)
    atp = _import_tier_profiles()
    if atp is not None and callable(getattr(atp, "resolve_desktop_config_path", None)):
        try:
            return Path(atp.resolve_desktop_config_path(home=h))
        except Exception:
            pass
    primary = h / ".config" / "awnix" / "desktop.json"
    if primary.is_file():
        return primary
    fallback = h / ".config" / "aither" / "desktop.json"
    if fallback.is_file():
        return fallback
    return primary


def receipt_path(rt_dir: Optional[Path] = None) -> Path:
    return _rt_dir(rt_dir) / "awnix-os-control-receipt.json"


def undo_ring_path(rt_dir: Optional[Path] = None) -> Path:
    return _rt_dir(rt_dir) / "awnix-os-control-undo.json"


def confirmations_path(rt_dir: Optional[Path] = None) -> Path:
    return _rt_dir(rt_dir) / "awnix-os-control-confirmations.json"


def mic_owner_path(rt_dir: Optional[Path] = None) -> Path:
    return _rt_dir(rt_dir) / "awnix-voice-mic-owner.json"


def voice_room_lock_path(rt_dir: Optional[Path] = None) -> Path:
    return _rt_dir(rt_dir) / "awnix-voice-room-active.ts"


def audit_log_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".local" / "state" / "awnix" / "os-control-audit.jsonl"


def _atomic_write_json(path: Path, data: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.chmod(tmp_name, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        os.replace(tmp_name, str(path))
        os.chmod(str(path), mode)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        pass
    return copy.deepcopy(default)


def _append_audit_log(entry: Dict[str, Any], *, home: Optional[Path] = None) -> None:
    path = audit_log_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.is_file() and path.stat().st_size > AUDIT_MAX_BYTES:
            rotated = path.with_suffix(".jsonl.1")
            os.replace(str(path), str(rotated))
    except OSError:
        pass
    line = (json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8")
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)
    try:
        os.chmod(str(path), 0o600)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Shared Mic-Floor Coordination (prevents 3-4 competing pw-record streams)
# ---------------------------------------------------------------------------


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def acquire_mic_lock(
    owner: str,
    *,
    ttl_s: float = 25.0,
    pid: Optional[int] = None,
    rt_dir: Optional[Path] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Claim exclusive foreground microphone ownership (sets both mic-owner JSON and voice-room ts)."""
    ts = time.time() if now is None else float(now)
    record = {
        "owner": str(owner or "voice").strip(),
        "pid": int(os.getpid() if pid is None else pid),
        "acquired_at": ts,
        "expires_at": ts + max(2.0, float(ttl_s)),
    }
    try:
        _atomic_write_json(mic_owner_path(rt_dir), record, mode=0o600)
    except OSError:
        pass
    try:
        vr = voice_room_lock_path(rt_dir)
        vr.parent.mkdir(parents=True, exist_ok=True)
        vr.write_text(f"{ts:.3f}\n", encoding="utf-8")
    except OSError:
        pass
    return record


def release_mic_lock(
    owner: str,
    *,
    pid: Optional[int] = None,
    rt_dir: Optional[Path] = None,
) -> bool:
    """Release foreground microphone ownership if held by `owner` (or stale PID)."""
    p = mic_owner_path(rt_dir)
    cur = _read_json(p, None)
    my_pid = int(os.getpid() if pid is None else pid)
    released = False
    if isinstance(cur, dict):
        cur_owner = str(cur.get("owner") or "")
        cur_pid = int(cur.get("pid") or 0)
        if cur_owner == str(owner) or cur_pid == my_pid or (cur_pid > 0 and not _pid_alive(cur_pid)):
            try:
                p.unlink(missing_ok=True)
                released = True
            except OSError:
                pass
    vr = voice_room_lock_path(rt_dir)
    if released and vr.is_file():
        try:
            vr.unlink(missing_ok=True)
        except OSError:
            pass
    return released


def read_mic_owner(
    *,
    rt_dir: Optional[Path] = None,
    now: Optional[float] = None,
    check_pid: bool = True,
) -> Optional[Dict[str, Any]]:
    """Return active mic owner dict if valid & unexpired, else None."""
    ts = time.time() if now is None else float(now)
    p = mic_owner_path(rt_dir)
    cur = _read_json(p, None)
    if not isinstance(cur, dict):
        return None
    exp = float(cur.get("expires_at") or 0.0)
    if exp <= ts:
        return None
    owner_pid = int(cur.get("pid") or 0)
    if check_pid and owner_pid > 0 and not _pid_alive(owner_pid):
        return None
    return cur


def is_mic_owned_by_other(
    self_owner: str,
    *,
    rt_dir: Optional[Path] = None,
    now: Optional[float] = None,
    check_pid: bool = True,
) -> Tuple[bool, str]:
    """True when another voice surface currently owns the foreground microphone."""
    cur = read_mic_owner(rt_dir=rt_dir, now=now, check_pid=check_pid)
    if not cur:
        return False, ""
    holder = str(cur.get("owner") or "").strip()
    if holder and holder != str(self_owner).strip():
        return True, holder
    return False, ""


# ---------------------------------------------------------------------------
# Tier Profile Resolution (consumes awnix_tier_profiles.py + desktop.json)
# ---------------------------------------------------------------------------


def normalize_tier(raw: Optional[str], default: str = "aitheros") -> str:
    key = re.sub(r"\s+", " ", str(raw or "").strip().lower())
    return TIER_ALIASES.get(key, default)


def _import_tier_profiles() -> Any:
    """Import sibling `awnix_tier_profiles` module when available (fail-soft)."""
    here = Path(__file__).resolve().parent
    for cand_dir in (here, Path.home() / ".local" / "bin"):
        if (cand_dir / "awnix_tier_profiles.py").is_file():
            s = str(cand_dir)
            if s not in sys.path:
                sys.path.insert(0, s)
            try:
                import awnix_tier_profiles as atp  # type: ignore

                return atp
            except Exception:
                return None
    return None


def detect_active_tier(
    *,
    home: Optional[Path] = None,
    desktop_url: str = "http://127.0.0.1:47936",
    allow_http: bool = False,
) -> str:
    """Resolve active OS tier via awnix_tier_profiles / desktop.json (fallback :47936/status)."""
    h = _home_dir(home)
    atp = _import_tier_profiles()
    if atp is not None and callable(getattr(atp, "read_active_tier", None)):
        try:
            eff_http = bool(allow_http and not os.environ.get("PYTEST_CURRENT_TEST"))
            info = atp.read_active_tier(
                home=h,
                fallback_http=eff_http,
                status_url=f"{desktop_url.rstrip('/')}/status",
            )
            if isinstance(info, dict) and info.get("tier"):
                return normalize_tier(str(info["tier"]))
        except Exception:
            pass
    cfg_p = canonical_desktop_config_path(h)
    doc = _read_json(cfg_p, None)
    if isinstance(doc, dict) and doc.get("ui_shell"):
        return normalize_tier(str(doc.get("ui_shell")))
    if allow_http and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            with urllib.request.urlopen(f"{desktop_url.rstrip('/')}/status", timeout=0.25) as r:
                st = json.loads(r.read().decode("utf-8", errors="replace"))
            if isinstance(st, dict) and st.get("ui_shell"):
                return normalize_tier(str(st.get("ui_shell")))
        except Exception:
            pass
    return "aitheros"


def _load_external_tier_profile(tier: str, *, home: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Load `voice_ctrl_profile` from sibling `awnix_tier_profiles.py` when present."""
    atp = _import_tier_profiles()
    if atp is None:
        return None
    try:
        vgetter = getattr(atp, "get_voice_ctrl_profile", None)
        if callable(vgetter):
            vcp = vgetter(tier, home=home)
            if isinstance(vcp, dict) and vcp:
                return dict(vcp)
        getter = getattr(atp, "get_tier_profile", None) or getattr(atp, "load_tier_profile", None)
        if callable(getter):
            prof = getter(tier)
            if isinstance(prof, dict):
                vcp = prof.get("voice_ctrl_profile")
                if isinstance(vcp, dict):
                    return dict(vcp)
    except Exception:
        pass
    return None


def get_tier_voice_profile(
    tier: Optional[str] = None,
    *,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Return merged voice & safety profile for the requested (or active) OS tier."""
    tid = normalize_tier(tier) if tier else detect_active_tier(home=home)
    base = copy.deepcopy(DEFAULT_TIER_VOICE_PROFILES.get(tid, DEFAULT_TIER_VOICE_PROFILES["aitheros"]))
    ext = _load_external_tier_profile(tid, home=home)
    if ext:
        # Merge external voice_ctrl_profile while keeping both speed/tts_speed aliases in sync
        for k, v in ext.items():
            if v is not None:
                if k == "allowed_ctrl_scopes" and isinstance(v, list):
                    merged_scopes = list(dict.fromkeys([*base.get("allowed_ctrl_scopes", []), *v]))
                    base[k] = merged_scopes
                elif k == "blocked_ctrl_scopes" and isinstance(v, list):
                    merged_blocked = list(dict.fromkeys([*base.get("blocked_ctrl_scopes", []), *v]))
                    base[k] = merged_blocked
                elif k == "speed":
                    base["speed"] = v
                    base["tts_speed"] = v
                elif k == "exaggeration":
                    base["exaggeration"] = v
                    base["tts_exaggeration"] = v
                else:
                    base[k] = v
    base.setdefault("speed", base.get("tts_speed", 1.0))
    base.setdefault("tts_speed", base.get("speed", 1.0))
    base.setdefault("exaggeration", base.get("tts_exaggeration", 0.35))
    base.setdefault("tts_exaggeration", base.get("exaggeration", 0.35))
    base["tier"] = tid
    return base


# ---------------------------------------------------------------------------
# Wake-word & Number Normalization Helpers
# ---------------------------------------------------------------------------

_DEFAULT_WAKE_ALIASES = (
    "aither", "aether", "ether", "ayther", "eyther", "eather", "ather", "aithor", "aithur", "ither",
    "fairy", "vera", "lyra",
)


def _load_wake_aliases() -> Tuple[str, ...]:
    here = Path(__file__).resolve()
    candidates = [
        here.parent.parent.parent / "packages" / "awkit-shell" / "shared" / "voice-wake-manifest.json",
        Path.home() / ".local" / "share" / "awnix" / "voice-wake-manifest.json",
    ]
    aliases = list(_DEFAULT_WAKE_ALIASES)
    for p in candidates:
        doc = _read_json(p, None)
        if isinstance(doc, dict):
            for a in doc.get("aliases") or []:
                s = str(a or "").strip().lower()
                if s and s not in aliases:
                    aliases.append(s)
            break
    return tuple(sorted(aliases, key=len, reverse=True))


_WAKE_ALIASES = _load_wake_aliases()
_WAKE_PREFIX_RE = re.compile(
    r"^\s*(?:(?:hey|hi|ok(?:ay)?|yo|hello|hay)\s+)?(?:"
    + "|".join(re.escape(a) for a in _WAKE_ALIASES)
    + r")\b[\s,.:;-]*",
    re.I,
)
_POLITE_PREFIX_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+(?:please\s+)?|could\s+you\s+(?:please\s+)?|"
    r"would\s+you\s+(?:please\s+)?|go\s+ahead\s+and\s+|just\s+|now\s+)+",
    re.I,
)
_POLITE_SUFFIX_RE = re.compile(r"[\s,]+please[.!?]*$", re.I)

# Multi-clause prose guard: avoid grabbing long open-ended sentences that belong to the LLM.
_MULTI_CLAUSE_RE = re.compile(r"\b(?:because|however|explain|summarize|write\s+a|tell\s+me\s+about|why\s+did)\b", re.I)

_NUMBER_WORDS: Dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "twenty five": 25, "twenty-five": 25,
    "thirty": 30, "thirty five": 35, "thirty-five": 35,
    "forty": 40, "forty five": 45, "forty-five": 45,
    "fifty": 50, "sixty": 60, "seventy": 70, "seventy five": 75, "seventy-five": 75,
    "eighty": 80, "ninety": 90, "hundred": 100, "one hundred": 100,
    "half": 50, "quarter": 25, "max": 100, "maximum": 100, "full": 100, "min": 10, "minimum": 10,
}


def parse_number_token(raw: str, *, lo: int = 0, hi: int = 100) -> Optional[int]:
    s = re.sub(r"[%]", "", str(raw or "").strip().lower())
    s = re.sub(r"\bpercent\b", "", s).strip()
    if not s:
        return None
    if re.fullmatch(r"\d{1,4}", s):
        return max(lo, min(hi, int(s)))
    if s in _NUMBER_WORDS:
        return max(lo, min(hi, _NUMBER_WORDS[s]))
    parts = s.replace("-", " ").split()
    if len(parts) == 2 and parts[0] in _NUMBER_WORDS and parts[1] in _NUMBER_WORDS:
        a, b = _NUMBER_WORDS[parts[0]], _NUMBER_WORDS[parts[1]]
        if a >= 20 and b < 10:
            return max(lo, min(hi, a + b))
    return None


def normalize_utterance(text: str) -> Tuple[str, bool]:
    """Strip wake words, polite wrappers, and trailing punctuation; return (cleaned, had_wake)."""
    s = " ".join(str(text or "").replace("’", "'").split()).strip()
    if not s:
        return "", False
    had_wake = False
    m = _WAKE_PREFIX_RE.match(s)
    if m:
        had_wake = True
        s = s[m.end():].strip()
    s = _POLITE_PREFIX_RE.sub("", s).strip()
    s = _POLITE_SUFFIX_RE.sub("", s).strip()
    s = s.rstrip(" .!?").strip()
    return s, had_wake


# ---------------------------------------------------------------------------
# Declarative Control Specification & Registry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ControlSpec:
    id: str
    domain: str
    scope: str
    risk: str  # low | medium | high | deny
    reversible: bool
    label: str
    examples: Tuple[str, ...] = ()


CONTROL_SPECS: Dict[str, ControlSpec] = {
    spec.id: spec
    for spec in (
        ControlSpec("shell.switch", "shell", "shell_switch", "low", True, "Switch OS Tier", ("switch to HomeOS", "switch to FAIRIES")),
        ControlSpec("shell.layout", "shell", "shell", "low", True, "Switch Shell Layout", ("zen mode", "command mode")),
        ControlSpec("shell.topbar", "shell", "shell", "low", True, "Switch Top Bar Mode", ("single top bar", "dual top bar")),
        ControlSpec("audio.volume.get", "audio", "audio", "low", False, "Get Volume", ("what is the volume",)),
        ControlSpec("audio.volume.set", "audio", "audio", "low", True, "Set Volume", ("set volume to 40 percent",)),
        ControlSpec("audio.volume.step", "audio", "audio", "low", True, "Adjust Volume", ("volume up", "volume down")),
        ControlSpec("audio.volume.mute", "audio", "audio", "low", True, "Mute / Unmute Speakers", ("mute", "unmute audio")),
        ControlSpec("audio.mic.mute", "audio", "privacy", "low", True, "Mute / Unmute Mic", ("mute mic", "unmute mic")),
        ControlSpec("audio.mic.fix", "audio", "audio", "low", False, "Fix Microphone", ("fix my mic",)),
        ControlSpec("audio.sink.switch", "audio", "audio", "low", True, "Switch Audio Output", ("switch speakers to headphones",)),
        ControlSpec("audio.source.switch", "audio", "audio", "low", True, "Switch Audio Input", ("switch mic to built-in",)),
        ControlSpec("display.brightness.get", "display", "display", "low", False, "Get Brightness", ("what is the brightness",)),
        ControlSpec("display.brightness.set", "display", "display", "low", True, "Set Brightness", ("set brightness to 40%",)),
        ControlSpec("display.brightness.step", "display", "display", "low", True, "Adjust Brightness", ("dim screen", "brighter")),
        ControlSpec("display.nightlight.set", "display", "display", "low", True, "Night Light", ("night light on", "night light off")),
        ControlSpec("display.theme.set", "display", "display", "low", True, "Switch Theme", ("next theme", "switch theme to obsidian")),
        ControlSpec("display.monitor.layout", "display", "display", "low", False, "Monitor Layout", ("monitor layout",)),
        ControlSpec("display.xr.toggle", "display", "xr", "low", True, "XR Glasses Mode", ("XR mode on", "glasses mode off")),
        ControlSpec("net.wifi.status", "connectivity", "connectivity", "low", False, "Wi-Fi Status", ("wifi status",)),
        ControlSpec("net.wifi.set", "connectivity", "connectivity", "high", True, "Toggle Wi-Fi Radio", ("turn wifi on", "turn wifi off")),
        ControlSpec("net.wifi.connect", "connectivity", "connectivity", "low", False, "Connect Wi-Fi", ("connect wifi HomeNet",)),
        ControlSpec("net.bluetooth.status", "connectivity", "connectivity", "low", False, "Bluetooth Status", ("bluetooth status",)),
        ControlSpec("net.bluetooth.set", "connectivity", "connectivity", "medium", True, "Toggle Bluetooth", ("turn bluetooth on", "turn bluetooth off")),
        ControlSpec("net.bluetooth.connect", "connectivity", "connectivity", "low", False, "Connect Bluetooth", ("connect bluetooth AirPods",)),
        ControlSpec("net.mesh.status", "connectivity", "connectivity", "low", False, "AitherMesh Status", ("mesh status",)),
        ControlSpec("net.mesh.set", "connectivity", "connectivity", "high", True, "AitherMesh Up/Down", ("disconnect aithermesh", "reconnect aithermesh")),
        ControlSpec("net.firewall.set", "connectivity", "firewall", "high", True, "Firewall Control", ("disable firewall", "enable firewall")),
        ControlSpec("power.calm.set", "power", "calm", "low", True, "Calm Mode", ("calm mode on", "calm mode off")),
        ControlSpec("power.dnd.set", "power", "power_basic", "low", True, "Do Not Disturb", ("do not disturb on", "do not disturb for 30 minutes")),
        ControlSpec("power.stay_awake.set", "power", "power_basic", "low", True, "Stay Awake", ("stay awake on", "stay awake off")),
        ControlSpec("power.lock", "power", "power_basic", "low", False, "Lock Screen", ("lock screen",)),
        ControlSpec("power.sleep", "power", "power_basic", "high", False, "Sleep / Suspend", ("sleep computer", "suspend")),
        ControlSpec("power.hibernate", "power", "power_basic", "high", False, "Hibernate", ("hibernate",)),
        ControlSpec("power.reboot", "power", "power_basic", "high", False, "Reboot", ("reboot", "restart computer")),
        ControlSpec("power.poweroff", "power", "power_basic", "high", False, "Power Off", ("shut down", "power off")),
        ControlSpec("gpu.posture.get", "power", "gpu_posture", "low", False, "GPU & Model Posture", ("gpu status", "vram status")),
        ControlSpec("gpu.posture.set", "power", "gpu_posture", "medium", True, "Switch GPU Posture", ("quiet posture", "creator posture")),
        ControlSpec("gpu.vram.drain", "power", "gpu_posture", "medium", False, "Drain GPU VRAM", ("drain gpu vram",)),
        ControlSpec("window.focus", "windows", "windows", "low", True, "Focus Window", ("focus browser",)),
        ControlSpec("window.close", "windows", "windows", "medium", False, "Close Active Window", ("close window",)),
        ControlSpec("window.minimize", "windows", "windows", "low", True, "Minimize Window", ("minimize window",)),
        ControlSpec("window.maximize", "windows", "windows", "low", True, "Maximize / Fullscreen", ("maximize window", "toggle fullscreen")),
        ControlSpec("window.float", "windows", "windows", "low", True, "Float / Tile Window", ("float window",)),
        ControlSpec("window.snap", "windows", "windows", "low", True, "Snap Window", ("snap left", "snap right")),
        ControlSpec("window.move_workspace", "windows", "windows", "low", True, "Move Window to Workspace", ("move window to workspace 2",)),
        ControlSpec("window.stage.toggle", "windows", "windows", "low", True, "Toggle Stage Manager", ("stage manager",)),
        ControlSpec("workspace.switch", "windows", "windows", "low", True, "Switch Workspace", ("workspace 2", "next workspace")),
        ControlSpec("app.launch", "apps", "apps", "low", False, "Launch App", ("open control center", "open browser")),
        ControlSpec("service.status", "services", "services_read", "low", False, "Service Status", ("status of awdive",)),
        ControlSpec("service.restart", "services", "services_stop", "medium", False, "Restart Service", ("restart awdive",)),
        ControlSpec("service.stop", "services", "services_stop", "high", True, "Stop Service", ("stop awdive",)),
        ControlSpec("usage.summary", "services", "ops_telemetry", "low", False, "Model Usage & Spend Summary", ("check model usage", "show token usage", "how much have I spent")),
        ControlSpec("swarm.status", "services", "ops_telemetry", "low", False, "Microagent Swarm Status", ("check microagent swarm", "swarm status", "check microsec swarm")),
        ControlSpec("workers.status", "services", "ops_telemetry", "low", False, "Edge & Local Workers Status", ("check workers", "worker status", "edge workers status")),
        ControlSpec("privacy.shield.set", "privacy", "privacy", "low", True, "Privacy Shield", ("privacy shield on", "privacy shield off")),
        ControlSpec("privacy.scope.set", "privacy", "privacy", "low", True, "Window Capture Scope", ("scope to active window", "clear scope")),
        ControlSpec("privacy.local_only.set", "privacy", "privacy", "low", True, "Local-Only AI Mode", ("local only mode on",)),
        ControlSpec("privacy.screen_context.set", "privacy", "privacy", "low", True, "Screen Context", ("screen context off",)),
        ControlSpec("voice.alerts.set", "privacy", "privacy", "low", True, "Voice Alerts & Pause", ("mute fairy alerts", "pause voice for 10 minutes")),
        ControlSpec("account.tenant.switch", "privacy", "tenant", "high", False, "Switch Tenant / Account", ("switch tenant to acme",)),
        ControlSpec("os.undo", "shell", "shell", "low", False, "Undo Last Control", ("undo that",)),
        ControlSpec("os.confirm", "shell", "shell", "low", False, "Confirm Pending Action", ("confirm",)),
        ControlSpec("os.cancel", "shell", "shell", "low", False, "Cancel Pending Action", ("cancel",)),
        ControlSpec("os.status", "shell", "shell", "low", False, "System Status", ("system status",)),
    )
}


def effective_risk_for(control_id: str, params: Optional[Dict[str, Any]] = None) -> str:
    """Compute contextual risk (e.g. turning Wi-Fi ON is low risk; turning Wi-Fi OFF is high risk!)."""
    spec = CONTROL_SPECS.get(control_id)
    if spec is None:
        return "deny"
    p = params or {}
    if control_id == "net.wifi.set":
        return "low" if p.get("enabled") is True else "high"
    if control_id == "net.bluetooth.set":
        return "low" if p.get("enabled") is True else "medium"
    if control_id == "net.mesh.set":
        return "low" if p.get("enabled") is True else "high"
    if control_id == "net.firewall.set":
        return "low" if p.get("enabled") is True else "high"
    return spec.risk


def evaluate_control_risk(
    control_id: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    tier_profile: Optional[Dict[str, Any]] = None,
    capture: str = "wake",
    speaker_verified: bool = True,
) -> Tuple[str, str, str]:
    """Return `(decision, reason, rule)` where decision is `'allow' | 'confirm' | 'deny'`."""
    spec = CONTROL_SPECS.get(control_id)
    if spec is None:
        return ("deny", f"Unknown OS control '{control_id}'.", "unknown_control")

    tp = tier_profile or get_tier_voice_profile()
    blocked = set(str(x).strip().lower() for x in (tp.get("blocked_ctrl_scopes") or []))
    allowed = set(str(x).strip().lower() for x in (tp.get("allowed_ctrl_scopes") or []))
    tier_name = str(tp.get("display_name") or tp.get("tier") or "this mode")

    # 1. Explicit tier scope blocks (including firewall_disable on UprizeOS)
    eff_scope = spec.scope.lower()
    if eff_scope in blocked:
        return ("deny", f"{spec.label} is disabled in {tier_name} for safety.", f"tier_blocked_scope:{eff_scope}")
    if control_id == "net.firewall.set" and (params or {}).get("enabled") is False and "firewall_disable" in blocked:
        return ("deny", f"Disabling the firewall is blocked in {tier_name}.", "tier_blocked_scope:firewall_disable")

    # 2. Allowlist check when tier does not grant wildcard workstation/cluster access
    if "all_workstation" not in allowed and "all_cluster_ops" not in allowed:
        if eff_scope not in allowed and spec.domain.lower() not in allowed:
            return ("deny", f"{spec.label} is restricted in {tier_name}.", f"tier_unlisted_scope:{eff_scope}")

    risk = effective_risk_for(control_id, params)
    if risk == "deny":
        return ("deny", f"{spec.label} is blocked by OS safety policy.", "hard_deny")

    # 3. Ambient unverified mic fail-closed gate for any medium/high risk mutation
    cap = str(capture or "wake").strip().lower()
    if cap == "ambient" and not speaker_verified and RISK_ORDER.get(risk, 0) >= RISK_ORDER["medium"]:
        return (
            "confirm",
            f"Unverified ambient voice cannot run {spec.label} without explicit confirmation.",
            "ambient_unverified_confirm",
        )

    # 4. Tier risk-floor confirmation gate
    min_confirm = str(tp.get("confirm_risk_min") or "high").strip().lower()
    if RISK_ORDER.get(risk, 0) >= RISK_ORDER.get(min_confirm, 2):
        return (
            "confirm",
            f"{spec.label} is a {risk}-impact change and requires confirmation.",
            f"risk_floor:{risk}>={min_confirm}",
        )

    return ("allow", "passed OS control safety gate", "allow")


# ---------------------------------------------------------------------------
# <5ms Deterministic Natural-Language Parser
# ---------------------------------------------------------------------------


def parse_os_command(
    text: str,
    *,
    has_pending_confirm: bool = False,
) -> Optional[Dict[str, Any]]:
    """Deterministically parse a natural-language OS config/control command (<2ms, zero LLM).

    Returns `{"control_id": str, "params": dict, "had_wake": bool, "normalized": str}` or `None`.
    """
    norm, had_wake = normalize_utterance(text)
    if not norm or len(norm) > 160 or "\n" in norm:
        return None
    low = norm.lower()

    if _MULTI_CLAUSE_RE.search(low):
        return None

    def _hit(cid: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return {
            "control_id": cid,
            "params": params or {},
            "had_wake": had_wake,
            "normalized": norm,
        }

    # 0. Confirmation / cancellation / undo (highest priority when pending confirmation exists)
    if has_pending_confirm:
        if re.fullmatch(
            r"(?:confirm|yes(?:\s+(?:confirm|do\s+it|proceed|go\s+ahead))?|approve(?:\s+it)?|go\s+ahead|proceed|do\s+it)",
            low,
        ):
            return _hit("os.confirm")
        if re.fullmatch(
            r"(?:cancel|no(?:\s+(?:cancel|don'?t|stop))?|never\s*mind|abort|stop|deny|reject)",
            low,
        ):
            return _hit("os.cancel")

    if re.fullmatch(
        r"(?:undo\s+(?:that|it|last(?:\s+(?:change|setting|command|action))?)|revert\s+(?:that|last(?:\s+(?:change|setting|action))?)|change\s+it\s+back)",
        low,
    ):
        return _hit("os.undo")

    # 1. Shell / OS tier switching
    m_tier = re.fullmatch(
        r"(?:switch(?:\s+(?:os|shell|tier|mode))?\s+to|enter|activate|go\s+to|use)\s+"
        r"(?:the\s+)?(home\s*os|hearth|family\s+mode|aither\s*os|pro\s+mode|uprize\s*os|uprise\s*os|enterprise\s+mode|fairies(?:\s*os)?|hpc\s+mode|cluster\s+mode)(?:\s+(?:mode|shell|tier|desktop))?",
        low,
    )
    if m_tier:
        raw_t = re.sub(r"\s+(?:mode|shell|tier|desktop)$", "", m_tier.group(1)).strip()
        return _hit("shell.switch", {"tier": normalize_tier(raw_t)})
    if re.fullmatch(r"(?:next|cycle)\s+(?:os|shell|os\s+tier|tier)", low):
        return _hit("shell.switch", {"tier": "next"})
    if re.fullmatch(r"(?:previous|prev)\s+(?:os|shell|os\s+tier|tier)", low):
        return _hit("shell.switch", {"tier": "prev"})
    if re.fullmatch(r"(?:switch\s+to\s+|enable\s+|enter\s+|turn\s+on\s+)?zen\s+mode|clean\s+desktop", low):
        return _hit("shell.layout", {"layout": "zen"})
    if re.fullmatch(r"(?:switch\s+to\s+|enable\s+|enter\s+|exit\s+zen(?:\s+mode)?|command\s+mode)", low):
        if "command" in low or "exit zen" in low:
            return _hit("shell.layout", {"layout": "command"})
    if re.fullmatch(r"(?:switch\s+to\s+|use\s+)?(single|dual)\s+(?:top\s*)?bar(?:\s+mode)?", low):
        m_tb = re.search(r"(single|dual)", low)
        return _hit("shell.topbar", {"mode": m_tb.group(1) if m_tb else "single"})

    # 2. Audio (volume, mute, mic mute, sink/source switch, mic fix)
    if re.fullmatch(r"(?:what(?:'s| is)\s+(?:the\s+)?)?volume(?:\s+(?:level|status))?", low):
        return _hit("audio.volume.get")
    m_vset = re.fullmatch(
        r"(?:set\s+|put\s+|turn\s+)?(?:the\s+)?(?:audio\s+|sound\s+|speaker\s+)?volume\s+(?:to\s+|at\s+)?([a-z0-9 -]+?)(?:\s*(?:%|percent))?",
        low,
    )
    if m_vset and not re.match(r"^(?:up|down|higher|lower|louder|quieter|mute|unmute)\b", m_vset.group(1).strip()):
        pct = parse_number_token(m_vset.group(1), lo=0, hi=150)
        if pct is not None:
            return _hit("audio.volume.set", {"percent": pct})
    m_vstep = re.fullmatch(
        r"(?:(?:turn|bump|raise|increase|lower|decrease)\s+(?:the\s+)?(?:volume|sound|audio)\s+(up|down)|"
        r"(?:turn\s+)?(up|down)\s+(?:the\s+)?(?:volume|sound|audio)|"
        r"(?:volume|sound)\s+(up|down)|"
        r"(louder|quieter|softer|turn\s+it\s+up|turn\s+it\s+down))"
        r"(?:\s+(?:by\s+)?([a-z0-9 -]+?)(?:\s*(?:%|percent))?)?",
        low,
    )
    if m_vstep:
        dir_tok = next((g for g in m_vstep.groups()[:4] if g), "")
        amt_tok = m_vstep.group(5) or ""
        is_up = dir_tok in ("up", "louder", "turn it up")
        if amt_tok in ("a little", "a bit", "slightly"):
            step = 5
        elif amt_tok in ("a lot", "way"):
            step = 20
        else:
            step = parse_number_token(amt_tok, lo=1, hi=50) if amt_tok else 10
            if step is None:
                step = 10
        return _hit("audio.volume.step", {"delta": step if is_up else -step})
    if re.fullmatch(r"(?:mute|silence)(?:\s+(?:the\s+)?(?:audio|sound|volume|speakers?))?", low):
        return _hit("audio.volume.mute", {"muted": True})
    if re.fullmatch(r"unmute(?:\s+(?:the\s+)?(?:audio|sound|volume|speakers?))?", low):
        return _hit("audio.volume.mute", {"muted": False})
    if re.fullmatch(r"toggle\s+(?:audio\s+|sound\s+|volume\s+)?mute", low):
        return _hit("audio.volume.mute", {"toggle": True})
    if re.fullmatch(r"(?:mute|silence)\s+(?:the\s+|my\s+)?(?:mic|microphone)", low):
        return _hit("audio.mic.mute", {"muted": True})
    if re.fullmatch(r"unmute\s+(?:the\s+|my\s+)?(?:mic|microphone)", low):
        return _hit("audio.mic.mute", {"muted": False})
    if re.fullmatch(r"toggle\s+(?:the\s+|my\s+)?(?:mic|microphone)(?:\s+mute)?", low):
        return _hit("audio.mic.mute", {"toggle": True})
    if re.fullmatch(r"(?:fix|repair|reset)\s+(?:the\s+|my\s+)?(?:mic|microphone|audio\s+input)", low):
        return _hit("audio.mic.fix")
    m_sink = re.fullmatch(
        r"(?:switch|change|set)\s+(?:the\s+)?(?:audio\s+output|audio|output|speakers?|sound)\s+to\s+(.+)",
        low,
    )
    if m_sink:
        return _hit("audio.sink.switch", {"query": m_sink.group(1).strip()})
    m_src = re.fullmatch(
        r"(?:switch|change|set)\s+(?:the\s+)?(?:mic|microphone|audio\s+input|input)\s+to\s+(.+)",
        low,
    )
    if m_src:
        return _hit("audio.source.switch", {"query": m_src.group(1).strip()})

    # 3. Display (brightness, night light, theme, monitor, XR)
    if re.fullmatch(r"(?:what(?:'s| is)\s+(?:the\s+)?)?(?:screen\s+|display\s+)?brightness(?:\s+(?:level|status))?", low):
        return _hit("display.brightness.get")
    m_bset = re.fullmatch(
        r"(?:set\s+|put\s+|dim\s+|turn\s+)?(?:the\s+)?(?:screen\s+|display\s+)?(?:brightness|screen)\s+(?:to\s+|at\s+)?([a-z0-9 -]+?)(?:\s*(?:%|percent))?",
        low,
    )
    if m_bset and not re.match(r"^(?:up|down|brighter|dimmer|higher|lower|off|on)\b", m_bset.group(1).strip()):
        pct = parse_number_token(m_bset.group(1), lo=5, hi=100)
        if pct is not None:
            return _hit("display.brightness.set", {"percent": pct})
    m_bstep = re.fullmatch(
        r"(?:(?:turn|raise|increase|lower|decrease)\s+(?:the\s+)?(?:screen\s+|display\s+)?brightness\s+(up|down)|"
        r"(?:turn\s+)?(up|down)\s+(?:the\s+)?(?:screen\s+|display\s+)?brightness|"
        r"(?:screen\s+|display\s+)?brightness\s+(up|down)|"
        r"(brighter|dimmer|dim\s+(?:the\s+)?screen|brighten\s+(?:the\s+)?screen|screen\s+brighter|screen\s+dimmer))"
        r"(?:\s+(?:by\s+)?([a-z0-9 -]+?)(?:\s*(?:%|percent))?)?",
        low,
    )
    if m_bstep:
        dir_tok = next((g for g in m_bstep.groups()[:4] if g), "")
        amt_tok = m_bstep.group(5) or ""
        is_up = dir_tok in ("up", "brighter", "screen brighter") or dir_tok.startswith("brighten")
        step = parse_number_token(amt_tok, lo=1, hi=50) if amt_tok else 15
        if step is None:
            step = 15
        return _hit("display.brightness.step", {"delta": step if is_up else -step})
    if re.fullmatch(r"(?:(?:turn\s+on|enable|activate)\s+(?:night\s*light|blue\s+light\s+filter)|night\s*light\s+on|warmer\s+screen)", low):
        return _hit("display.nightlight.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable|deactivate)\s+(?:night\s*light|blue\s+light\s+filter)|night\s*light\s+off|cooler\s+screen)", low):
        return _hit("display.nightlight.set", {"enabled": False})
    if re.fullmatch(r"toggle\s+night\s*light|night\s*light", low):
        return _hit("display.nightlight.set", {"toggle": True})
    if re.fullmatch(r"(?:next|cycle|change)\s+(?:desktop\s+)?theme", low):
        return _hit("display.theme.set", {"action": "next"})
    m_th = re.fullmatch(r"(?:switch|set|change|apply)\s+(?:the\s+)?(?:desktop\s+)?theme\s+to\s+([a-z0-9 _-]+)", low)
    if m_th:
        return _hit("display.theme.set", {"theme": m_th.group(1).strip()})
    if re.fullmatch(r"(?:monitor|display)\s+(?:layout|status|info)", low):
        return _hit("display.monitor.layout")
    if re.fullmatch(r"(?:(?:turn\s+on|enable|start)\s+(?:xr|glasses)(?:\s+mode)?|(?:xr|glasses)\s+mode\s+on)", low):
        return _hit("display.xr.toggle", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable|stop)\s+(?:xr|glasses)(?:\s+mode)?|(?:xr|glasses)\s+mode\s+off)", low):
        return _hit("display.xr.toggle", {"enabled": False})

    # 4. Connectivity (Wi-Fi, Bluetooth, AitherMesh, Firewall)
    if re.fullmatch(r"(?:wi-?fi|wireless)\s+status|(?:check|show)\s+wi-?fi", low):
        return _hit("net.wifi.status")
    if re.fullmatch(r"(?:(?:turn\s+on|enable)\s+wi-?fi|wi-?fi\s+on)", low):
        return _hit("net.wifi.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable|disconnect)\s+wi-?fi|wi-?fi\s+off)", low):
        return _hit("net.wifi.set", {"enabled": False})
    m_wconn = re.fullmatch(r"connect\s+(?:to\s+)?wi-?fi\s+(.+)", low)
    if m_wconn:
        return _hit("net.wifi.connect", {"ssid": m_wconn.group(1).strip()})
    if re.fullmatch(r"bluetooth\s+status|(?:check|show)\s+bluetooth", low):
        return _hit("net.bluetooth.status")
    if re.fullmatch(r"(?:(?:turn\s+on|enable)\s+bluetooth|bluetooth\s+on)", low):
        return _hit("net.bluetooth.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable)\s+bluetooth|bluetooth\s+off)", low):
        return _hit("net.bluetooth.set", {"enabled": False})
    m_btconn = re.fullmatch(r"connect\s+(?:to\s+)?bluetooth\s+(.+)", low)
    if m_btconn:
        return _hit("net.bluetooth.connect", {"device": m_btconn.group(1).strip()})
    if re.fullmatch(r"(?:aither\s*)?mesh\s+status|tailscale\s+status|(?:check|show)\s+(?:aither\s*)?mesh", low):
        return _hit("net.mesh.status")
    if re.fullmatch(r"(?:reconnect|enable|start|turn\s+on)\s+(?:aither\s*)?mesh", low):
        return _hit("net.mesh.set", {"enabled": True})
    if re.fullmatch(r"(?:disconnect|disable|stop|drop|turn\s+off)\s+(?:aither\s*)?mesh", low):
        return _hit("net.mesh.set", {"enabled": False})
    if re.fullmatch(r"(?:disable|turn\s+off|drop|stop)\s+(?:the\s+)?firewall", low):
        return _hit("net.firewall.set", {"enabled": False})
    if re.fullmatch(r"(?:enable|turn\s+on|start)\s+(?:the\s+)?firewall", low):
        return _hit("net.firewall.set", {"enabled": True})

    # 5. Power, Focus, Calm, DND, GPU Posture
    if re.fullmatch(r"(?:(?:turn\s+on|enable|start)\s+calm(?:\s+mode)?|calm\s+mode\s+on)", low):
        return _hit("power.calm.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable|stop)\s+calm(?:\s+mode)?|calm\s+mode\s+off)", low):
        return _hit("power.calm.set", {"enabled": False})
    if re.fullmatch(r"toggle\s+calm(?:\s+mode)?|calm\s+mode", low):
        return _hit("power.calm.set", {"toggle": True})
    m_dnd_min = re.fullmatch(
        r"(?:(?:turn\s+on|enable|set)\s+)?(?:do\s+not\s+disturb|dnd)\s+(?:for\s+)?(\d{1,3})\s*(?:min(?:ute)?s?|m)",
        low,
    )
    if m_dnd_min:
        return _hit("power.dnd.set", {"enabled": True, "minutes": max(1, min(480, int(m_dnd_min.group(1))))})
    if re.fullmatch(r"(?:(?:turn\s+on|enable)\s+(?:do\s+not\s+disturb|dnd)|(?:do\s+not\s+disturb|dnd)\s+on)", low):
        return _hit("power.dnd.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable)\s+(?:do\s+not\s+disturb|dnd)|(?:do\s+not\s+disturb|dnd)\s+off)", low):
        return _hit("power.dnd.set", {"enabled": False})
    if re.fullmatch(r"toggle\s+(?:do\s+not\s+disturb|dnd)|do\s+not\s+disturb", low):
        return _hit("power.dnd.set", {"toggle": True})
    if re.fullmatch(r"(?:(?:turn\s+on|enable)\s+(?:stay\s+awake|keep\s+awake)|stay\s+awake\s+on|keep\s+(?:the\s+)?(?:screen|computer)\s+awake)", low):
        return _hit("power.stay_awake.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable)\s+(?:stay\s+awake|keep\s+awake)|stay\s+awake\s+off)", low):
        return _hit("power.stay_awake.set", {"enabled": False})
    if re.fullmatch(r"lock(?:\s+(?:the\s+)?(?:screen|computer|laptop|desktop|session))?", low):
        return _hit("power.lock")
    if re.fullmatch(r"(?:put\s+(?:the\s+)?(?:computer|laptop|system)\s+to\s+sleep|sleep\s+(?:computer|laptop|system)|suspend(?:\s+system)?)", low):
        return _hit("power.sleep")
    if re.fullmatch(r"hibernate(?:\s+(?:the\s+)?(?:computer|laptop|system))?", low):
        return _hit("power.hibernate")
    if re.fullmatch(r"(?:reboot|restart)(?:\s+(?:the\s+)?(?:computer|laptop|system|machine|pc))?", low):
        return _hit("power.reboot")
    if re.fullmatch(r"(?:shut\s*down|power\s*off)(?:\s+(?:the\s+)?(?:computer|laptop|system|machine|pc))?", low):
        return _hit("power.poweroff")
    if re.fullmatch(r"(?:gpu|vram|model\s+posture)\s+status|(?:check|show)\s+(?:gpu|vram|model\s+posture)", low):
        return _hit("gpu.posture.get")
    if re.fullmatch(r"(?:drain|free|release)\s+(?:gpu\s+)?(?:vram|memory)", low):
        return _hit("gpu.vram.drain")
    m_post = re.fullmatch(
        r"(?:switch(?:\s+(?:model|gpu)\s+posture)?\s+to|set\s+(?:model|gpu)\s+posture\s+to|apply)?\s*"
        r"(quiet|creator|dual[\s-]+spirit|fleet[\s-]+multi|heavy[\s-]+moe|deepseek|bonsai2?[\s-]+4b|cpu\s+4b|local[\s-]+14b)\s*(?:posture|mode)?",
        low,
    )
    if m_post and ("posture" in low or "switch" in low or "apply" in low or "bonsai" in low or "quiet mode" in low or "creator mode" in low):
        key = re.sub(r"\s+", " ", m_post.group(1).strip().lower())
        posture = ALLOWED_POSTURES.get(key, key)
        return _hit("gpu.posture.set", {"posture": posture})

    # 6. Windows & Workspaces
    if re.fullmatch(r"(?:close|kill)\s+(?:this\s+|active\s+)?(?:window|app)", low):
        return _hit("window.close")
    if re.fullmatch(r"(?:minimize|hide)\s+(?:this\s+|active\s+)?(?:window|app)", low):
        return _hit("window.minimize")
    if re.fullmatch(r"(?:maximize|toggle\s+fullscreen|full\s*screen)(?:\s+(?:this\s+)?window)?", low):
        return _hit("window.maximize", {"fullscreen": "full" in low})
    if re.fullmatch(r"(?:toggle\s+)?(?:float|tile)\s+(?:this\s+)?window|toggle\s+floating", low):
        return _hit("window.float")
    if re.fullmatch(r"(?:snap|tile)\s+(?:(?:this|the)\s+)?(?:window\s+)?(left|right)", low):
        side = "left" if "left" in low else "right"
        return _hit("window.snap", {"side": side})
    m_mvws = re.fullmatch(r"(?:move|send)\s+(?:this\s+)?(?:window|app)\s+to\s+(?:workspace|desktop)\s+([1-9]|10)", low)
    if m_mvws:
        return _hit("window.move_workspace", {"workspace": int(m_mvws.group(1))})
    if re.fullmatch(r"(?:toggle\s+|open\s+|show\s+)?stage\s+manager|toggle\s+stage", low):
        return _hit("window.stage.toggle")
    m_ws = re.fullmatch(r"(?:(?:go|switch)\s+to\s+)?(?:workspace|desktop)\s+([1-9]|10)", low)
    if m_ws:
        return _hit("workspace.switch", {"workspace": int(m_ws.group(1))})
    if re.fullmatch(r"(?:next\s+(?:workspace|desktop)|workspace\s+right)", low):
        return _hit("workspace.switch", {"direction": "next"})
    if re.fullmatch(r"(?:(?:previous|prev|last)\s+(?:workspace|desktop)|workspace\s+left)", low):
        return _hit("workspace.switch", {"direction": "prev"})
    m_foc = re.fullmatch(r"(?:focus|bring\s+up)\s+(?:the\s+)?([a-z0-9 ._-]{2,36})", low)
    if m_foc:
        return _hit("window.focus", {"target": m_foc.group(1).strip()})

    # 7. Privacy, Voice Controls & Tenant
    if re.fullmatch(r"(?:(?:turn\s+on|enable)\s+privacy\s+shield|privacy\s+shield\s+on)", low):
        return _hit("privacy.shield.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable)\s+privacy\s+shield|privacy\s+shield\s+off)", low):
        return _hit("privacy.shield.set", {"enabled": False})
    if re.fullmatch(r"toggle\s+privacy\s+shield", low):
        return _hit("privacy.shield.set", {"toggle": True})
    if re.fullmatch(r"(?:scope\s+(?:capture\s+)?to\s+(?:this|active)\s+window|lock\s+screen\s+scope)", low):
        return _hit("privacy.scope.set", {"mode": "active"})
    if re.fullmatch(r"(?:clear|reset|remove)\s+(?:window\s+|screen\s+)?scope", low):
        return _hit("privacy.scope.set", {"mode": "clear"})
    if re.fullmatch(r"(?:(?:turn\s+on|enable)\s+local[\s-]+only(?:\s+(?:mode|ai))?|local[\s-]+only(?:\s+mode)?\s+on|offline\s+only\s+mode)", low):
        return _hit("privacy.local_only.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable)\s+local[\s-]+only(?:\s+(?:mode|ai))?|local[\s-]+only(?:\s+mode)?\s+off)", low):
        return _hit("privacy.local_only.set", {"enabled": False})
    if re.fullmatch(r"(?:(?:turn\s+on|enable)\s+screen\s+context|screen\s+context\s+on)", low):
        return _hit("privacy.screen_context.set", {"enabled": True})
    if re.fullmatch(r"(?:(?:turn\s+off|disable)\s+screen\s+context|screen\s+context\s+off)", low):
        return _hit("privacy.screen_context.set", {"enabled": False})
    if re.fullmatch(r"toggle\s+screen\s+context", low):
        return _hit("privacy.screen_context.set", {"toggle": True})
    m_vpause = re.fullmatch(r"(?:pause|mute)\s+(?:fairy\s+)?(?:voice|alerts)\s+(?:for\s+)?(\d{1,3})\s*(?:min(?:ute)?s?|m)", low)
    if m_vpause:
        return _hit("voice.alerts.set", {"enabled": False, "minutes": max(1, min(240, int(m_vpause.group(1))))})
    if re.fullmatch(r"(?:mute|disable|turn\s+off)\s+(?:fairy\s+)?(?:voice\s+)?alerts", low):
        return _hit("voice.alerts.set", {"enabled": False})
    if re.fullmatch(r"(?:unmute|enable|turn\s+on|resume)\s+(?:fairy\s+)?(?:voice\s+)?alerts", low):
        return _hit("voice.alerts.set", {"enabled": True})
    m_ten = re.fullmatch(r"switch\s+(?:tenant|account|workspace\s+tenant)\s+to\s+([a-z0-9._-]{2,48})", low)
    if m_ten:
        return _hit("account.tenant.switch", {"tenant": m_ten.group(1).strip()})

    # 7b. Usage, Microagent Swarms & Edge/Local Workers (gated off on HomeOS)
    if re.fullmatch(
        r"(?:check|show|get|what(?:'s|\s+is))?\s*(?:my\s+)?(?:model|token|ai|llm|api)\s+(?:usage|spend|spending|cost|quota)(?:\s+summary)?|"
        r"usage\s+summary|how\s+much\s+have\s+i\s+spent(?:\s+(?:today|on\s+(?:ai|models)))?|"
        r"(?:check|show)\s+(?:my\s+)?(?:usage|quota)(?:\s+status)?",
        low,
    ):
        return _hit("usage.summary")
    if re.fullmatch(
        r"(?:check|show|get|what(?:'s|\s+is))?\s*(?:the\s+)?(?:microagent|micro[- ]?sec|agent)?\s*swarm(?:\s+status)?|"
        r"swarm(?:10k)?\s+status|microsec\s+status",
        low,
    ):
        return _hit("swarm.status")
    if re.fullmatch(
        r"(?:check|show|get|what(?:'s|\s+is))?\s*(?:the\s+)?(?:edge\s+|local\s+|cloudflare\s+)?workers?(?:\s+(?:status|lending\s+status|health))?|"
        r"(?:edge\s+|local\s+)?workers?\s+status",
        low,
    ):
        return _hit("workers.status")

    # 8. Services (allowlisted) & Apps
    m_svc = re.fullmatch(r"(restart|stop|start|status(?:\s+of)?|check(?:\s+(?:the\s+)?status\s+of)?)\s+(?:the\s+)?([a-z0-9 _.-]{2,32}?)(?:\s+service|\s+daemon)?", low)
    if m_svc:
        verb = m_svc.group(1).split()[0]
        svc_key = m_svc.group(2).strip()
        unit = ALLOWED_USER_SERVICES.get(svc_key)
        if unit is None and svc_key.endswith(".service") and svc_key in ALLOWED_USER_SERVICES.values():
            unit = svc_key
        if unit:
            if verb == "restart":
                return _hit("service.restart", {"service": unit, "name": svc_key})
            if verb == "stop":
                return _hit("service.stop", {"service": unit, "name": svc_key})
            if verb in ("status", "check"):
                return _hit("service.status", {"service": unit, "name": svc_key})
    m_app = re.fullmatch(r"(?:open|launch|show)\s+(?:the\s+)?([a-z0-9 _-]{2,32})", low)
    if m_app:
        app_key = m_app.group(1).strip()
        if app_key in ALLOWED_APP_LAUNCHES:
            return _hit("app.launch", {"app": app_key})

    # 9. System status summary
    if re.fullmatch(r"(?:system|os|quick)\s+status", low):
        return _hit("os.status")

    return None


# ---------------------------------------------------------------------------
# Per-Tier Voice Persona Receipt Formatter
# ---------------------------------------------------------------------------


def format_spoken_receipt(
    control_id: str,
    summary: str,
    *,
    tier_profile: Dict[str, Any],
    status: str = "executed",
    confirm_prompt: str = "",
) -> str:
    """Format spoken feedback tailored to the active OS tier persona."""
    persona = str(tier_profile.get("persona") or "tactical_operator")
    audit = bool(tier_profile.get("audit_log", False))
    clean = " ".join(str(summary or "").split()).strip().rstrip(".")

    if status == "confirm_required":
        base_q = confirm_prompt or f"{clean}?"
        if persona == "warm_family":
            return f"Just to be safe — {base_q} Say confirm to go ahead, or cancel."
        if persona == "enterprise_exec":
            return f"Confirmation required: {base_q} Say confirm to proceed or cancel."
        if persona == "cluster_commander":
            return f"✦ Gate armed — {base_q} Say confirm or cancel."
        return f"Confirm: {base_q} Say confirm or cancel."

    if status == "denied":
        if persona == "warm_family":
            return f"{clean}."
        if persona == "enterprise_exec":
            return f"Action blocked by policy. {clean}."
        if persona == "cluster_commander":
            return f"✦ Blocked: {clean}."
        return f"Denied: {clean}."

    if status == "error":
        return f"Could not complete that: {clean}."

    # Executed cleanly
    if persona == "warm_family":
        return f"{clean}."
    if persona == "enterprise_exec":
        return f"{clean}. Logged." if audit else f"{clean}."
    if persona == "cluster_commander":
        return f"✦ {clean}."
    return f"{clean}."


# ---------------------------------------------------------------------------
# System Runtime Actuators (Dependency-Injectable for Hermetic Tests)
# ---------------------------------------------------------------------------


class SystemActuators:
    """Thin, safe wrappers around live Linux/Wayland/AitherOS actuators."""

    def __init__(
        self,
        *,
        home: Optional[Path] = None,
        rt_dir: Optional[Path] = None,
        cmd_runner: Optional[Callable[[Sequence[str], float], Tuple[int, str, str]]] = None,
        http_client: Optional[Callable[[str, str, Optional[Dict[str, Any]], float], Tuple[int, Dict[str, Any]]]] = None,
        spawn_fn: Optional[Callable[[Sequence[str]], bool]] = None,
    ) -> None:
        self.home = _home_dir(home)
        self.rt_dir = _rt_dir(rt_dir)
        self._cmd_runner = cmd_runner
        self._http_client = http_client
        self._spawn_fn = spawn_fn

    def run_cmd(self, argv: Sequence[str], timeout: float = 2.0) -> Tuple[int, str, str]:
        if self._cmd_runner is not None:
            return self._cmd_runner(argv, timeout)
        try:
            proc = subprocess.run(
                list(argv),
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
            return proc.returncode, proc.stdout, proc.stderr
        except FileNotFoundError:
            return 127, "", f"missing: {argv[0]}"
        except subprocess.TimeoutExpired:
            return 124, "", f"timeout: {argv[0]}"
        except OSError as exc:
            return 1, "", str(exc)

    def spawn(self, argv: Sequence[str]) -> bool:
        if self._spawn_fn is not None:
            return bool(self._spawn_fn(argv))
        cmd = list(argv)
        if cmd and not os.path.isabs(cmd[0]):
            cand = self.home / ".local" / "bin" / cmd[0]
            if cand.is_file():
                cmd[0] = str(cand)
        try:
            subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            return True
        except OSError:
            return False

    def http_json(
        self,
        method: str,
        url: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout: float = 1.2,
    ) -> Tuple[int, Dict[str, Any]]:
        if self._http_client is not None:
            return self._http_client(method, url, payload, timeout)
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        hdrs = {"Accept": "application/json"}
        if data is not None:
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace") or "{}"
                obj = json.loads(raw)
                return int(resp.status), obj if isinstance(obj, dict) else {"data": obj}
        except urllib.error.HTTPError as herr:
            try:
                err_obj = json.loads(herr.read().decode("utf-8", errors="replace") or "{}")
            except Exception:
                err_obj = {"error": str(herr)}
            return int(herr.code), err_obj if isinstance(err_obj, dict) else {"error": str(herr)}
        except Exception as exc:
            return 0, {"error": str(exc)}

    def signal_waybar(self, sig: int = 10) -> None:
        if self._cmd_runner is not None or self._spawn_fn is not None:
            return
        try:
            subprocess.Popen(
                ["pkill", f"-RTMIN+{sig}", "waybar"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def get_wpctl_volume(self, target: str = "@DEFAULT_AUDIO_SINK@") -> Tuple[int, bool]:
        rc, out, _ = self.run_cmd(["wpctl", "get-volume", target], 1.5)
        if rc != 0:
            return 50, False
        m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", out or "")
        pct = int(round(float(m.group(1)) * 100.0)) if m else 50
        muted = "[MUTED]" in (out or "").upper()
        return max(0, min(150, pct)), muted

    def get_brightness_pct(self) -> Optional[int]:
        rc, out, _ = self.run_cmd(["brightnessctl", "-m"], 1.5)
        if rc != 0 or not out:
            return None
        first = out.strip().splitlines()[0]
        parts = first.split(",")
        if len(parts) >= 4:
            m = re.search(r"(\d+)", parts[3])
            if m:
                return max(0, min(100, int(m.group(1))))
        return None

    def get_nightlight_enabled(self) -> bool:
        rc, out, _ = self.run_cmd(["hyprctl", "getoption", "decoration:screen_shader", "-j"], 1.0)
        if rc == 0 and "awnix-nightlight" in (out or ""):
            return True
        rc2, _, _ = self.run_cmd(["pgrep", "-x", "hyprsunset"], 0.8)
        return rc2 == 0

    def get_wifi_enabled(self) -> Optional[bool]:
        rc, out, _ = self.run_cmd(["nmcli", "radio", "wifi"], 1.5)
        if rc != 0:
            return None
        return "enabled" in (out or "").strip().lower()

    def get_bluetooth_enabled(self) -> Optional[bool]:
        rc, out, _ = self.run_cmd(["bluetoothctl", "show"], 1.5)
        if rc != 0:
            return None
        for ln in (out or "").splitlines():
            if "Powered:" in ln:
                return "yes" in ln.lower()
        return None

    def get_calm_enabled(self) -> bool:
        st = _read_json(self.rt_dir / "awnix-calm.json", {})
        if isinstance(st, dict) and "enabled" in st:
            return bool(st.get("enabled"))
        return True

    def get_dnd_enabled(self) -> bool:
        cfg = _read_json(self.home / ".config" / "awnix" / "fairy-alerts.json", {})
        if isinstance(cfg, dict) and "enabled" in cfg:
            return not bool(cfg.get("enabled", True))
        return False

    def list_pw_nodes(self, media_class: str) -> List[Dict[str, Any]]:
        rc, out, _ = self.run_cmd(["pw-dump"], 2.0)
        if rc != 0 or not out:
            return []
        try:
            objs = json.loads(out)
        except ValueError:
            return []
        nodes: List[Dict[str, Any]] = []
        for obj in objs:
            if not isinstance(obj, dict) or obj.get("type") != "PipeWire:Interface:Node":
                continue
            props = ((obj.get("info") or {}).get("props") or {})
            if props.get("media.class") != media_class:
                continue
            nodes.append({
                "id": int(obj.get("id") or 0),
                "name": str(props.get("node.name") or ""),
                "description": str(props.get("node.description") or props.get("node.nick") or props.get("node.name") or ""),
            })
        return nodes


# ---------------------------------------------------------------------------
# OS Control Engine (Registry + Dispatch + Confirmations + Undo + Audit)
# ---------------------------------------------------------------------------


class OSControlEngine:
    """Unified deterministic OS control dispatcher."""

    def __init__(
        self,
        *,
        home: Optional[Path] = None,
        rt_dir: Optional[Path] = None,
        actuators: Optional[SystemActuators] = None,
        desktop_url: str = "http://127.0.0.1:47936",
        awdive_url: str = "http://127.0.0.1:9452",
        awxr_url: str = "http://127.0.0.1:9455",
    ) -> None:
        self.home = _home_dir(home)
        self.rt_dir = _rt_dir(rt_dir)
        self.act = actuators or SystemActuators(home=self.home, rt_dir=self.rt_dir)
        self.desktop_url = desktop_url.rstrip("/")
        self.awdive_url = awdive_url.rstrip("/")
        self.awxr_url = awxr_url.rstrip("/")
        self._lock = threading.RLock()

    # -- Confirmation store (15s TTL + Decision Card sync) -------------------

    def _load_confirmations(self, now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        raw = _read_json(confirmations_path(self.rt_dir), {})
        if not isinstance(raw, dict):
            return {}
        live = {
            k: v for k, v in raw.items()
            if isinstance(v, dict) and float(v.get("expires_at") or 0.0) > ts and v.get("status") == "pending"
        }
        if len(live) != len(raw):
            try:
                _atomic_write_json(confirmations_path(self.rt_dir), live, mode=0o600)
            except OSError:
                pass
        return live

    def _save_confirmations(self, data: Dict[str, Dict[str, Any]]) -> None:
        _atomic_write_json(confirmations_path(self.rt_dir), data, mode=0o600)

    def _write_decision_card(self, rec: Dict[str, Any]) -> None:
        """Emit a local Decision Card (`source: os-control`) into ~/.aither/state/decisions.json."""
        state_file = self.home / ".aither" / "state" / "decisions.json"
        store = _read_json(state_file, {"decisions": []})
        if isinstance(store, list):
            store = {"decisions": store}
        items = store.setdefault("decisions", [])
        if not isinstance(items, list):
            items = []
            store["decisions"] = items
        cid = str(rec["confirm_id"])
        card = {
            "id": cid,
            "source": "os-control",
            "status": "open",
            "title": f"Confirm OS action: {rec['summary']}",
            "summary": rec["reason"],
            "tier": rec["tier"],
            "control_id": rec["control_id"],
            "params": rec["params"],
            "risk": rec["risk"],
            "created_at": rec["created_at"],
            "expires_at": rec["expires_at"],
            "options": [
                {"key": "confirm", "label": f"Confirm {rec['label']}", "recommended": False},
                {"key": "cancel", "label": "Cancel", "recommended": True},
            ],
        }
        items = [it for it in items if not (isinstance(it, dict) and str(it.get("id") or "") == cid)]
        items.insert(0, card)
        store["decisions"] = items[:50]
        try:
            _atomic_write_json(state_file, store, mode=0o600)
        except OSError:
            pass

    def _close_decision_card(self, confirm_id: str, choice: str) -> None:
        state_file = self.home / ".aither" / "state" / "decisions.json"
        if not state_file.is_file():
            return
        store = _read_json(state_file, None)
        if not isinstance(store, dict) or not isinstance(store.get("decisions"), list):
            return
        changed = False
        for item in store["decisions"]:
            if isinstance(item, dict) and str(item.get("id") or "") == confirm_id:
                item["status"] = "answered"
                item["answer"] = choice
                changed = True
        if changed:
            try:
                _atomic_write_json(state_file, store, mode=0o600)
            except OSError:
                pass

    def _create_confirmation(
        self,
        *,
        control_id: str,
        params: Dict[str, Any],
        reason: str,
        rule: str,
        tier_profile: Dict[str, Any],
        source: str,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        ts = time.time() if now is None else float(now)
        spec = CONTROL_SPECS[control_id]
        cid = f"osconf-{uuid.uuid4().hex[:8]}"
        summary = self._describe_action(control_id, params)
        rec = {
            "confirm_id": cid,
            "status": "pending",
            "control_id": control_id,
            "label": spec.label,
            "params": copy.deepcopy(params),
            "summary": summary,
            "risk": effective_risk_for(control_id, params),
            "reason": reason,
            "rule": rule,
            "tier": tier_profile["tier"],
            "source": source,
            "created_at": ts,
            "expires_at": ts + CONFIRM_TTL_S,
        }
        with self._lock:
            live = self._load_confirmations(now=ts)
            live[cid] = rec
            self._save_confirmations(live)
        self._write_decision_card(rec)
        return rec

    # -- Undo Ring (10-step pre-mutation snapshots) --------------------------

    def _push_undo(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            ring = _read_json(undo_ring_path(self.rt_dir), [])
            if not isinstance(ring, list):
                ring = []
            ring.append(entry)
            ring = ring[-UNDO_RING_MAX:]
            _atomic_write_json(undo_ring_path(self.rt_dir), ring, mode=0o600)

    def _pop_undo(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            ring = _read_json(undo_ring_path(self.rt_dir), [])
            if not isinstance(ring, list) or not ring:
                return None
            item = ring.pop()
            _atomic_write_json(undo_ring_path(self.rt_dir), ring, mode=0o600)
            return item if isinstance(item, dict) else None

    def _peek_undo(self) -> Optional[Dict[str, Any]]:
        ring = _read_json(undo_ring_path(self.rt_dir), [])
        if isinstance(ring, list) and ring and isinstance(ring[-1], dict):
            return ring[-1]
        return None

    def _read_usage_summary(self) -> Dict[str, Any]:
        """Read rolling usage & quota telemetry via awnix_model_router.get_usage_summary() with file fallback."""
        raw: Optional[Dict[str, Any]] = None
        try:
            import awnix_model_router as _amr  # type: ignore

            getter = getattr(_amr, "get_usage_summary", None)
            if callable(getter):
                try:
                    cand = getter(home=self.home)
                except TypeError:
                    cand = getter()
                if isinstance(cand, dict):
                    raw = cand
        except Exception:
            raw = None
        if raw is None:
            usage_p = self.home / ".local" / "state" / "awnix" / "model-usage.json"
            loaded = _read_json(usage_p, {})
            raw = loaded if isinstance(loaded, dict) else {}
        totals = raw.get("totals") if isinstance(raw.get("totals"), dict) else raw
        return {
            "requests": int(totals.get("requests") or raw.get("requests") or 0),
            "tokens_est": int(totals.get("tokens_est") or raw.get("tokens_est") or 0),
            "cost_usd": round(float(totals.get("cost_usd") or raw.get("cost_usd") or 0.0), 4),
            "avg_ms": round(float(totals.get("avg_ms") or raw.get("avg_ms") or 0.0), 2),
            "microswarm_runs": int(totals.get("microswarm_runs") or raw.get("microswarm_runs") or 0),
            "worker_offloads": int(totals.get("worker_offloads") or raw.get("worker_offloads") or 0),
            "lanes": raw.get("by_lane") if isinstance(raw.get("by_lane"), dict) else (raw.get("lanes") if isinstance(raw.get("lanes"), dict) else {}),
            "by_tier": raw.get("by_tier") if isinstance(raw.get("by_tier"), dict) else {},
        }

    # -- Public Manifest & State --------------------------------------------

    def list_controls(self, *, tier: Optional[str] = None) -> Dict[str, Any]:
        tp = get_tier_voice_profile(tier, home=self.home)
        out: List[Dict[str, Any]] = []
        for spec in CONTROL_SPECS.values():
            dec, reason, _rule = evaluate_control_risk(spec.id, {}, tier_profile=tp)
            out.append({
                "id": spec.id,
                "domain": spec.domain,
                "scope": spec.scope,
                "risk": spec.risk,
                "reversible": spec.reversible,
                "label": spec.label,
                "examples": list(spec.examples),
                "tier_policy": dec,
                "tier_reason": reason if dec != "allow" else "",
            })
        return {
            "ok": True,
            "schema": SCHEMA_ID,
            "version": CONTRACT_VERSION,
            "tier": tp["tier"],
            "voice_profile": tp,
            "controls": out,
        }

    def get_state(self, *, tier: Optional[str] = None) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tp = get_tier_voice_profile(tier, home=self.home)
        vol, muted = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SINK@")
        mic_vol, mic_muted = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SOURCE@")
        bright = self.act.get_brightness_pct()
        pending = list(self._load_confirmations().values())
        last_undo = self._peek_undo()
        latest_receipt = _read_json(receipt_path(self.rt_dir), None)
        return {
            "ok": True,
            "schema": SCHEMA_ID,
            "tier": tp["tier"],
            "voice_profile": {
                "persona": tp["persona"],
                "tone": tp["tone"],
                "voice_id": tp["voice_id"],
                "tts_speed": tp["tts_speed"],
                "confirm_risk_min": tp["confirm_risk_min"],
                "audit_log": tp["audit_log"],
            },
            "audio": {
                "volume_pct": vol,
                "muted": muted,
                "mic_volume_pct": mic_vol,
                "mic_muted": mic_muted,
            },
            "display": {
                "brightness_pct": bright,
                "nightlight": self.act.get_nightlight_enabled(),
            },
            "connectivity": {
                "wifi": self.act.get_wifi_enabled(),
                "bluetooth": self.act.get_bluetooth_enabled(),
            },
            "power": {
                "calm": self.act.get_calm_enabled(),
                "dnd": self.act.get_dnd_enabled(),
            },
            "mic_owner": read_mic_owner(rt_dir=self.rt_dir),
            "pending_confirmations": pending,
            "last_undo": last_undo,
            "latest_receipt": latest_receipt,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def get_latest_receipt(self) -> Dict[str, Any]:
        rec = _read_json(receipt_path(self.rt_dir), None)
        return {"ok": True, "receipt": rec}

    # -- Human Description & Pre-Mutation Undo Snapshot ----------------------

    def _describe_action(self, control_id: str, params: Dict[str, Any]) -> str:
        if control_id == "power.reboot":
            return "reboot this computer"
        if control_id == "power.poweroff":
            return "shut down this computer"
        if control_id == "power.sleep":
            return "put this computer to sleep"
        if control_id == "power.hibernate":
            return "hibernate this computer"
        if control_id == "net.wifi.set":
            return f"turn Wi-Fi {'on' if params.get('enabled') else 'off'}"
        if control_id == "net.bluetooth.set":
            return f"turn Bluetooth {'on' if params.get('enabled') else 'off'}"
        if control_id == "net.mesh.set":
            return f"{'reconnect' if params.get('enabled') else 'disconnect'} AitherMesh"
        if control_id == "net.firewall.set":
            return f"{'enable' if params.get('enabled') else 'disable'} the firewall"
        if control_id == "service.stop":
            return f"stop {params.get('name') or params.get('service')}"
        if control_id == "service.restart":
            return f"restart {params.get('name') or params.get('service')}"
        if control_id == "gpu.posture.set":
            return f"switch GPU posture to {params.get('posture')}"
        if control_id == "account.tenant.switch":
            return f"switch tenant to {params.get('tenant')}"
        if control_id == "window.close":
            return "close the active window"
        spec = CONTROL_SPECS.get(control_id)
        return spec.label.lower() if spec else control_id

    def _capture_inverse(self, control_id: str, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Capture inverse control action before mutating reversible OS state."""
        spec = CONTROL_SPECS.get(control_id)
        if spec is None or not spec.reversible:
            return None
        if control_id in ("audio.volume.set", "audio.volume.step"):
            cur, _ = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SINK@")
            return {"control_id": "audio.volume.set", "params": {"percent": cur}, "label": f"restore volume to {cur}%"}
        if control_id == "audio.volume.mute":
            _, cur_m = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SINK@")
            return {"control_id": "audio.volume.mute", "params": {"muted": cur_m}, "label": "restore speaker mute"}
        if control_id == "audio.mic.mute":
            _, cur_m = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SOURCE@")
            return {"control_id": "audio.mic.mute", "params": {"muted": cur_m}, "label": "restore mic mute"}
        if control_id in ("display.brightness.set", "display.brightness.step"):
            cur_b = self.act.get_brightness_pct()
            if cur_b is not None:
                return {"control_id": "display.brightness.set", "params": {"percent": cur_b}, "label": f"restore brightness to {cur_b}%"}
        if control_id == "display.nightlight.set":
            cur_nl = self.act.get_nightlight_enabled()
            return {"control_id": "display.nightlight.set", "params": {"enabled": cur_nl}, "label": "restore night light"}
        if control_id == "shell.switch":
            cur_t = detect_active_tier(home=self.home)
            return {"control_id": "shell.switch", "params": {"tier": cur_t}, "label": f"switch back to {cur_t}"}
        if control_id == "shell.layout":
            doc = _read_json(canonical_desktop_config_path(self.home), {})
            cur_l = str(doc.get("layout_mode") or "command") if isinstance(doc, dict) else "command"
            return {"control_id": "shell.layout", "params": {"layout": cur_l}, "label": f"restore {cur_l} layout"}
        if control_id == "power.calm.set":
            cur_c = self.act.get_calm_enabled()
            return {"control_id": "power.calm.set", "params": {"enabled": cur_c}, "label": "restore Calm Mode"}
        if control_id == "power.dnd.set":
            cur_d = self.act.get_dnd_enabled()
            return {"control_id": "power.dnd.set", "params": {"enabled": cur_d}, "label": "restore Do Not Disturb"}
        if control_id == "net.wifi.set":
            cur_w = self.act.get_wifi_enabled()
            if cur_w is not None:
                return {"control_id": "net.wifi.set", "params": {"enabled": cur_w}, "label": "restore Wi-Fi state"}
        if control_id == "net.bluetooth.set":
            cur_bt = self.act.get_bluetooth_enabled()
            if cur_bt is not None:
                return {"control_id": "net.bluetooth.set", "params": {"enabled": cur_bt}, "label": "restore Bluetooth state"}
        if control_id == "privacy.shield.set":
            code, res = self.act.http_json("GET", f"{self.awdive_url}/privacy", None, 0.35)
            if code == 200:
                return {"control_id": "privacy.shield.set", "params": {"enabled": bool(res.get("privacy_mask", True))}, "label": "restore Privacy Shield"}
        if control_id == "privacy.local_only.set":
            bdoc = _read_json(self.home / ".aither" / "backends.json", {})
            prev_local = str(bdoc.get("routing_mode") or "local_first") == "local_only" if isinstance(bdoc, dict) else False
            return {"control_id": "privacy.local_only.set", "params": {"enabled": prev_local}, "label": "restore AI routing mode"}
        return None

    # -- Core Execution Switch ----------------------------------------------

    def _execute_actuator(self, control_id: str, params: Dict[str, Any]) -> Tuple[bool, str, Dict[str, Any]]:
        """Execute a validated, safety-approved control deterministically."""
        # --- SHELL ---
        if control_id == "shell.switch":
            target = str(params.get("tier") or "next").strip().lower()
            code, res = self.act.http_json("POST", f"{self.desktop_url}/stage", {"stage": target}, 1.5)
            if 200 <= code < 300 and res.get("ok", True):
                stage = str(res.get("stage") or target)
                disp = DEFAULT_TIER_VOICE_PROFILES.get(normalize_tier(stage), {}).get("display_name", stage)
                self.act.signal_waybar(12)
                return True, f"Switched to {disp}", {"stage": stage, "response": res}
            # Fallback CLI
            rc, _, err = self.act.run_cmd(["aither-desktop", "set-ui", target], 3.0)
            if rc == 0:
                disp = DEFAULT_TIER_VOICE_PROFILES.get(normalize_tier(target), {}).get("display_name", target)
                return True, f"Switched to {disp}", {"stage": target}
            return False, f"Could not switch OS tier ({err or res.get('error', code)})", {"error": err or res}

        if control_id == "shell.layout":
            layout = "zen" if str(params.get("layout") or "").lower() == "zen" else "command"
            ep = f"{self.desktop_url}/stage" if layout == "zen" else f"{self.desktop_url}/config"
            body = {"stage": "zen"} if layout == "zen" else {"layout_mode": "command"}
            code, res = self.act.http_json("POST", ep, body, 1.5)
            if 200 <= code < 300:
                self.act.signal_waybar(12)
                return True, f"Switched to {layout} mode", res
            return False, f"Layout switch failed ({res.get('error', code)})", res

        if control_id == "shell.topbar":
            mode = "dual" if str(params.get("mode") or "").lower() == "dual" else "single"
            code, res = self.act.http_json("POST", f"{self.desktop_url}/config", {"top_bar_mode": mode}, 1.5)
            if 200 <= code < 300:
                return True, f"Top bar set to {mode} mode", res
            return False, f"Top bar update failed ({res.get('error', code)})", res

        # --- AUDIO ---
        if control_id == "audio.volume.get":
            pct, muted = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SINK@")
            m_txt = " and muted" if muted else ""
            return True, f"Volume is at {pct} percent{m_txt}", {"volume_pct": pct, "muted": muted}

        if control_id == "audio.volume.set":
            pct = max(0, min(150, int(params.get("percent", 50))))
            rc, _, err = self.act.run_cmd(["wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", f"{pct}%"], 1.5)
            if rc == 0:
                self.act.signal_waybar(10)
                return True, f"Volume set to {pct} percent", {"volume_pct": pct}
            return False, f"Volume change failed ({err})", {"error": err}

        if control_id == "audio.volume.step":
            delta = max(-50, min(50, int(params.get("delta", 10))))
            sign = "+" if delta >= 0 else "-"
            rc, _, err = self.act.run_cmd(["wpctl", "set-volume", "-l", "1.5", "@DEFAULT_AUDIO_SINK@", f"{abs(delta)}%{sign}"], 1.5)
            if rc == 0:
                new_pct, _ = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SINK@")
                self.act.signal_waybar(10)
                return True, f"Volume {'up' if delta >= 0 else 'down'} to {new_pct} percent", {"volume_pct": new_pct, "delta": delta}
            return False, f"Volume step failed ({err})", {"error": err}

        if control_id == "audio.volume.mute":
            arg = "toggle" if params.get("toggle") else ("1" if params.get("muted", True) else "0")
            rc, _, err = self.act.run_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", arg], 1.5)
            if rc == 0:
                _, now_muted = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SINK@")
                self.act.signal_waybar(10)
                return True, ("Audio muted" if now_muted else "Audio unmuted"), {"muted": now_muted}
            return False, f"Mute failed ({err})", {"error": err}

        if control_id == "audio.mic.mute":
            arg = "toggle" if params.get("toggle") else ("1" if params.get("muted", True) else "0")
            rc, _, err = self.act.run_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", arg], 1.5)
            if rc == 0:
                _, now_muted = self.act.get_wpctl_volume("@DEFAULT_AUDIO_SOURCE@")
                self.act.signal_waybar(10)
                return True, ("Microphone muted" if now_muted else "Microphone unmuted"), {"mic_muted": now_muted}
            return False, f"Mic mute failed ({err})", {"error": err}

        if control_id == "audio.mic.fix":
            rc, _, err = self.act.run_cmd(["awnix-voice", "ensure-mic"], 3.0)
            if rc == 0:
                self.act.signal_waybar(10)
                return True, "Microphone routing checked and restored", {"ok": True}
            return False, f"Microphone check failed ({err})", {"error": err}

        if control_id in ("audio.sink.switch", "audio.source.switch"):
            q = str(params.get("query") or "").strip().lower()
            mclass = "Audio/Sink" if control_id == "audio.sink.switch" else "Audio/Source"
            nodes = self.act.list_pw_nodes(mclass)
            match = next((n for n in nodes if q and (q in n["description"].lower() or q in n["name"].lower())), None)
            if match is None:
                return False, f"No matching audio device for {q or 'that name'}", {"available": [n["description"] for n in nodes[:6]]}
            rc, _, err = self.act.run_cmd(["wpctl", "set-default", str(match["id"])], 1.5)
            if rc == 0:
                self.act.signal_waybar(10)
                return True, f"Switched audio to {match['description']}", {"node": match}
            return False, f"Could not switch audio device ({err})", {"error": err}

        # --- DISPLAY ---
        if control_id == "display.brightness.get":
            pct = self.act.get_brightness_pct()
            if pct is not None:
                return True, f"Screen brightness is at {pct} percent", {"brightness_pct": pct}
            return False, "Brightness sensor is unavailable", {}

        if control_id == "display.brightness.set":
            pct = max(5, min(100, int(params.get("percent", 50))))
            rc, _, err = self.act.run_cmd(["brightnessctl", "set", f"{pct}%"], 1.5)
            if rc == 0:
                return True, f"Screen brightness set to {pct} percent", {"brightness_pct": pct}
            return False, f"Brightness update failed ({err})", {"error": err}

        if control_id == "display.brightness.step":
            delta = max(-50, min(50, int(params.get("delta", -15))))
            arg = f"+{delta}%" if delta >= 0 else f"{abs(delta)}%-"
            rc, _, err = self.act.run_cmd(["brightnessctl", "set", arg], 1.5)
            if rc == 0:
                new_b = self.act.get_brightness_pct()
                suffix = f" to {new_b} percent" if new_b is not None else ""
                return True, f"Screen {'brightened' if delta >= 0 else 'dimmed'}{suffix}", {"brightness_pct": new_b, "delta": delta}
            return False, f"Brightness step failed ({err})", {"error": err}

        if control_id == "display.nightlight.set":
            want = (not self.act.get_nightlight_enabled()) if params.get("toggle") else bool(params.get("enabled", True))
            if want:
                if shutil.which("hyprsunset"):
                    self.act.spawn(["hyprsunset", "-t", "3800"])
                elif shutil.which("wlsunset"):
                    self.act.spawn(["wlsunset", "-T", "3800", "-t", "3800"])
                else:
                    shader_p = self.rt_dir / "awnix-nightlight.glsl"
                    shader_p.parent.mkdir(parents=True, exist_ok=True)
                    shader_p.write_text(
                        "precision mediump float;\nvarying vec2 v_texcoord;\nuniform sampler2D tex;\n"
                        "void main() { vec4 c = texture2D(tex, v_texcoord); gl_FragColor = vec4(c.r, c.g * 0.86, c.b * 0.68, c.a); }\n",
                        encoding="utf-8",
                    )
                    self.act.run_cmd(["hyprctl", "keyword", "decoration:screen_shader", str(shader_p)], 1.5)
                return True, "Night light turned on", {"nightlight": True}
            self.act.run_cmd(["pkill", "-x", "hyprsunset"], 1.0)
            self.act.run_cmd(["pkill", "-x", "wlsunset"], 1.0)
            self.act.run_cmd(["hyprctl", "keyword", "decoration:screen_shader", "[[EMPTY]]"], 1.5)
            return True, "Night light turned off", {"nightlight": False}

        if control_id == "display.theme.set":
            if params.get("action") == "next":
                rc, out, err = self.act.run_cmd(["awnix-theme", "next"], 3.0)
                if rc == 0:
                    return True, f"Switched to next theme {out.strip()}".strip(), {"theme": out.strip()}
                return False, f"Theme switch failed ({err})", {"error": err}
            th = str(params.get("theme") or "").strip()
            rc, out, err = self.act.run_cmd(["awnix-theme", "apply", th], 3.0)
            if rc == 0:
                return True, f"Applied {th} theme", {"theme": th}
            return False, f"Theme {th} failed ({err})", {"error": err}

        if control_id == "display.monitor.layout":
            rc, out, _ = self.act.run_cmd(["hyprctl", "monitors", "-j"], 1.5)
            if rc == 0 and out:
                try:
                    mons = json.loads(out)
                    desc = ", ".join(f"{m.get('name')} {m.get('width')}x{m.get('height')}" for m in mons[:4])
                    return True, f"Active displays: {desc}", {"monitors": mons}
                except ValueError:
                    pass
            return False, "Could not query display layout", {}

        if control_id == "display.xr.toggle":
            want = bool(params.get("enabled", True))
            code, res = self.act.http_json("POST", f"{self.awxr_url}/api/xr/session", {"active": want, "reason": "os_control"}, 1.0)
            if 200 <= code < 300:
                return True, f"XR mode turned {'on' if want else 'off'}", res
            return False, "XR supervisor did not respond", res

        # --- CONNECTIVITY ---
        if control_id == "net.wifi.status":
            en = self.act.get_wifi_enabled()
            rc, out, _ = self.act.run_cmd(["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"], 1.5)
            ssid = ""
            if rc == 0:
                for ln in out.splitlines():
                    if ln.startswith("yes:"):
                        ssid = ln.split(":", 1)[1].strip()
                        break
            if en is False:
                return True, "Wi-Fi is turned off", {"enabled": False, "ssid": ""}
            return True, (f"Wi-Fi is connected to {ssid}" if ssid else "Wi-Fi is on but not connected"), {"enabled": True, "ssid": ssid}

        if control_id == "net.wifi.set":
            want = bool(params.get("enabled", True))
            rc, _, err = self.act.run_cmd(["nmcli", "radio", "wifi", "on" if want else "off"], 3.0)
            if rc == 0:
                return True, f"Wi-Fi turned {'on' if want else 'off'}", {"wifi": want}
            return False, f"Wi-Fi toggle failed ({err})", {"error": err}

        if control_id == "net.wifi.connect":
            ssid = str(params.get("ssid") or "").strip()
            rc, _, err = self.act.run_cmd(["nmcli", "dev", "wifi", "connect", ssid], 6.0)
            if rc == 0:
                return True, f"Connected Wi-Fi to {ssid}", {"ssid": ssid}
            return False, f"Could not connect to {ssid} ({err})", {"error": err}

        if control_id == "net.bluetooth.status":
            en = self.act.get_bluetooth_enabled()
            return True, f"Bluetooth is {'on' if en else 'off'}", {"bluetooth": bool(en)}

        if control_id == "net.bluetooth.set":
            want = bool(params.get("enabled", True))
            rc, _, err = self.act.run_cmd(["bluetoothctl", "power", "on" if want else "off"], 3.0)
            if rc == 0:
                return True, f"Bluetooth turned {'on' if want else 'off'}", {"bluetooth": want}
            return False, f"Bluetooth toggle failed ({err})", {"error": err}

        if control_id == "net.bluetooth.connect":
            dev = str(params.get("device") or "").strip().lower()
            rc, out, _ = self.act.run_cmd(["bluetoothctl", "devices"], 2.0)
            mac = ""
            name = dev
            if rc == 0:
                for ln in out.splitlines():
                    m = re.match(r"Device\s+([0-9A-F:]{17})\s+(.+)", ln.strip(), re.I)
                    if m and dev in m.group(2).lower():
                        mac, name = m.group(1), m.group(2).strip()
                        break
            if not mac:
                return False, f"No paired Bluetooth device matching {dev}", {}
            rc2, _, err = self.act.run_cmd(["bluetoothctl", "connect", mac], 6.0)
            if rc2 == 0:
                return True, f"Connected Bluetooth to {name}", {"mac": mac, "name": name}
            return False, f"Bluetooth connect failed ({err})", {"error": err}

        if control_id == "net.mesh.status":
            rc, out, _ = self.act.run_cmd(["tailscale", "status", "--json"], 2.5)
            if rc == 0 and out:
                try:
                    ts_doc = json.loads(out)
                    peers = ts_doc.get("Peer") or {}
                    online = sum(1 for p in peers.values() if isinstance(p, dict) and p.get("Online"))
                    total = len(peers)
                    state = str(ts_doc.get("BackendState") or "unknown")
                    return True, f"AitherMesh is {state} with {online} of {total} peers online", {"state": state, "online": online, "total": total}
                except ValueError:
                    pass
            return False, "AitherMesh status is unavailable", {}

        if control_id == "net.mesh.set":
            want = bool(params.get("enabled", True))
            rc, _, err = self.act.run_cmd(["tailscale", "up" if want else "down"], 5.0)
            if rc == 0:
                return True, f"AitherMesh {'connected' if want else 'disconnected'}", {"mesh": want}
            return False, f"AitherMesh update failed ({err})", {"error": err}

        if control_id == "net.firewall.set":
            want = bool(params.get("enabled", True))
            return False, f"Firewall {'enable' if want else 'disable'} requires elevated host policy tool", {"enabled": want}

        # --- POWER & GPU POSTURE ---
        if control_id == "power.calm.set":
            cmd_arg = "toggle" if params.get("toggle") else ("enable" if params.get("enabled", True) else "disable")
            rc, out, err = self.act.run_cmd(["awnix-calm", cmd_arg], 2.0)
            if rc == 0:
                try:
                    en = bool(json.loads(out).get("enabled", True))
                except Exception:
                    en = cmd_arg != "disable"
                return True, f"Calm mode turned {'on' if en else 'off'}", {"calm": en}
            return False, f"Calm mode failed ({err})", {"error": err}

        if control_id == "power.dnd.set":
            cfg_p = self.home / ".config" / "awnix" / "fairy-alerts.json"
            cur = _read_json(cfg_p, {"enabled": True})
            if not isinstance(cur, dict):
                cur = {"enabled": True}
            want_dnd = (bool(cur.get("enabled", True))) if params.get("toggle") else bool(params.get("enabled", True))
            cur["enabled"] = not want_dnd
            mins = params.get("minutes")
            if want_dnd and mins:
                cur["until"] = time.time() + int(mins) * 60.0
            else:
                cur.pop("until", None)
            _atomic_write_json(cfg_p, cur, mode=0o600)
            self.act.run_cmd(["makoctl", "mode", "-a" if want_dnd else "-r", "do-not-disturb"], 1.0)
            self.act.signal_waybar(10)
            if want_dnd and mins:
                return True, f"Do Not Disturb on for {int(mins)} minutes", {"dnd": True, "minutes": int(mins)}
            return True, f"Do Not Disturb turned {'on' if want_dnd else 'off'}", {"dnd": want_dnd}

        if control_id == "power.stay_awake.set":
            want = bool(params.get("enabled", True))
            cfg_p = self.home / ".config" / "aither" / "power.json"
            doc = _read_json(cfg_p, {"schema": 2})
            if not isinstance(doc, dict):
                doc = {"schema": 2}
            doc["stay_awake"] = want
            _atomic_write_json(cfg_p, doc, mode=0o600)
            return True, f"Stay awake turned {'on' if want else 'off'}", {"stay_awake": want}

        if control_id == "power.lock":
            ok = self.act.spawn(["awnix-power", "lock"])
            return (True, "Locking screen", {}) if ok else (False, "Lock screen helper unavailable", {})

        if control_id in ("power.sleep", "power.hibernate", "power.reboot", "power.poweroff"):
            sub = control_id.split(".", 1)[1]
            ok = self.act.spawn(["awnix-power", sub])
            verb = {"sleep": "Going to sleep", "hibernate": "Hibernating", "reboot": "Rebooting now", "poweroff": "Shutting down now"}[sub]
            return (True, verb, {"power_action": sub}) if ok else (False, f"Power action {sub} failed", {})

        if control_id == "gpu.posture.get":
            code, res = self.act.http_json("GET", "http://127.0.0.1:10000/health", None, 0.8)
            if code == 200 and isinstance(res.get("gpu"), dict):
                g = res["gpu"]
                free_gb = round(float(g.get("vram_free_mb") or 0) / 1024.0, 1)
                used_gb = round(float(g.get("vram_used_mb") or 0) / 1024.0, 1)
                gguf = str(res.get("gguf") or "local model").split(".gguf")[0]
                return True, f"GPU running {gguf}, {used_gb} gigabytes used and {free_gb} free", res
            return False, "Local GPU server did not respond", res

        if control_id == "gpu.posture.set":
            posture = str(params.get("posture") or "quiet").strip()
            rc, _, err = self.act.run_cmd(["awnix-posture", "apply", posture], 6.0)
            if rc == 0:
                return True, f"Switched model posture to {posture}", {"posture": posture}
            return False, f"Posture switch to {posture} failed ({err})", {"error": err}

        if control_id == "gpu.vram.drain":
            code, res = self.act.http_json("POST", "http://127.0.0.1:10000/v1/gpu/drain", {}, 3.0)
            if 200 <= code < 300:
                return True, "GPU VRAM drained cleanly", res
            return False, f"GPU drain failed ({res.get('error', code)})", res

        # --- WINDOWS & WORKSPACES (routed through awnix_wm kernel on live Hyprland) ---
        use_live_wm = (_awnix_wm is not None) and (self.act._cmd_runner is None)

        def _wm_dispatch(cmd: str, arg: str = "") -> Tuple[bool, str]:
            if use_live_wm:
                ok_d = bool(_awnix_wm.hypr_dispatch(cmd, arg))
                return ok_d, ("" if ok_d else f"hypr_dispatch {cmd} failed")
            argv = ["hyprctl", "dispatch", cmd] + ([arg] if arg else [])
            rc_d, _, err_d = self.act.run_cmd(argv, 1.5)
            return rc_d == 0, err_d

        if control_id == "window.close":
            if use_live_wm:
                aw = _awnix_wm.hypr_json(["activewindow"]) or {}
                addr = str(aw.get("address") or "").strip() if isinstance(aw, dict) else ""
                if not addr:
                    return False, "No active window to close", {}
                wres = _awnix_wm.close_window(addr, client=aw, home=self.home)
                if wres.get("closed"):
                    return True, "Closed active window", {"address": addr}
                return False, str(wres.get("reason") or "Active window is protected"), wres
            ok_w, err = _wm_dispatch("killactive")
            return (True, "Closed active window", {}) if ok_w else (False, f"Close failed ({err})", {})

        if control_id == "window.minimize":
            if use_live_wm:
                aw = _awnix_wm.hypr_json(["activewindow"]) or {}
                addr = str(aw.get("address") or "").strip() if isinstance(aw, dict) else ""
                if not addr:
                    return False, "No active window to minimize", {}
                wres = _awnix_wm.minimize_window(addr, home=self.home)
                if wres.get("minimized") or wres.get("ok"):
                    return True, "Minimized active window", {"address": addr}
                return False, str(wres.get("reason") or "Minimize refused"), wres
            ok_w, err = _wm_dispatch("movetoworkspacesilent", "special:minimized")
            return (True, "Minimized active window", {}) if ok_w else (False, f"Minimize failed ({err})", {})

        if control_id == "window.maximize":
            mode = "0" if params.get("fullscreen") else "1"
            ok_w, err = _wm_dispatch("fullscreen", mode)
            return (True, "Toggled fullscreen" if mode == "0" else "Toggled maximize", {}) if ok_w else (False, f"Maximize failed ({err})", {})

        if control_id == "window.float":
            if use_live_wm:
                aw = _awnix_wm.hypr_json(["activewindow"]) or {}
                if not isinstance(aw, dict) or not aw.get("address"):
                    return False, "No active window to toggle floating", {}
                if _awnix_wm.is_special_workspace(aw) or not _awnix_wm.classify_window(aw, home=self.home).get("manageable"):
                    return False, "Active window is protected shell chrome", {}
            ok_w, err = _wm_dispatch("togglefloating")
            return (True, "Toggled floating window", {}) if ok_w else (False, f"Float toggle failed ({err})", {})

        if control_id == "window.snap":
            side = "l" if str(params.get("side") or "left").lower() == "left" else "r"
            ok_w, err = _wm_dispatch("movewindow", side)
            lbl = "left" if side == "l" else "right"
            return (True, f"Snapped window {lbl}", {"side": lbl}) if ok_w else (False, f"Snap failed ({err})", {})

        if control_id == "window.move_workspace":
            ws = max(1, min(10, int(params.get("workspace", 1))))
            if use_live_wm:
                aw = _awnix_wm.hypr_json(["activewindow"]) or {}
                if isinstance(aw, dict) and aw.get("address"):
                    if not _awnix_wm.classify_window(aw, home=self.home).get("manageable"):
                        return False, "Active window is protected shell chrome", {}
            ok_w, err = _wm_dispatch("movetoworkspace", str(ws))
            return (True, f"Moved window to workspace {ws}", {"workspace": ws}) if ok_w else (False, f"Move failed ({err})", {})

        if control_id == "window.stage.toggle":
            ok = self.act.spawn(["awnix-stage", "toggle"])
            return (True, "Toggled Stage Manager", {}) if ok else (False, "Stage Manager unavailable", {})

        if control_id == "workspace.switch":
            if params.get("direction") == "next":
                arg, msg = "e+1", "Switched to next workspace"
            elif params.get("direction") == "prev":
                arg, msg = "e-1", "Switched to previous workspace"
            else:
                ws = max(1, min(10, int(params.get("workspace", 1))))
                arg, msg = str(ws), f"Switched to workspace {ws}"
            ok_w, err = _wm_dispatch("workspace", arg)
            return (True, msg, {"workspace": arg}) if ok_w else (False, f"Workspace switch failed ({err})", {})

        if control_id == "window.focus":
            target = str(params.get("target") or "").strip().lower()
            clients: List[Dict[str, Any]] = []
            if use_live_wm:
                raw_c = _awnix_wm.hypr_json(["clients"])
                if isinstance(raw_c, list):
                    clients = [c for c in raw_c if isinstance(c, dict)]
            else:
                rc, out, _ = self.act.run_cmd(["hyprctl", "clients", "-j"], 1.5)
                if rc == 0 and out:
                    try:
                        parsed_c = json.loads(out)
                        if isinstance(parsed_c, list):
                            clients = [c for c in parsed_c if isinstance(c, dict)]
                    except ValueError:
                        pass
            for c in clients:
                cls = str(c.get("class") or "").lower()
                title = str(c.get("title") or "").lower()
                addr = str(c.get("address") or "").strip()
                if target and (target in cls or target in title) and addr:
                    if use_live_wm:
                        _awnix_wm.focus_or_raise(addr, clients=clients, home=self.home)
                    else:
                        _wm_dispatch("focuswindow", f"address:{addr}")
                    return True, f"Focused {c.get('class') or target}", {"address": addr}
            return False, f"No open window matching {target}", {}

        # --- APPS & SERVICES ---
        if control_id == "app.launch":
            app_key = str(params.get("app") or "").strip().lower()
            entry = ALLOWED_APP_LAUNCHES.get(app_key)
            if entry is None:
                return False, f"Unknown application '{app_key}'", {}
            label, argv = entry
            ok = self.act.spawn(argv)
            return (True, f"Opened {label}", {"app": app_key}) if ok else (False, f"Could not open {label}", {})

        if control_id in ("service.status", "service.restart", "service.stop"):
            unit = str(params.get("service") or "").strip()
            if unit not in ALLOWED_USER_SERVICES.values():
                return False, f"Service '{unit}' is not on the safe allowlist", {}
            name = str(params.get("name") or unit.replace(".service", ""))
            if control_id == "service.status":
                rc, out, _ = self.act.run_cmd(["systemctl", "--user", "is-active", unit], 2.0)
                st = (out or "").strip() or ("active" if rc == 0 else "inactive")
                return True, f"{name} service is {st}", {"service": unit, "active": st}
            op = "restart" if control_id == "service.restart" else "stop"
            rc, _, err = self.act.run_cmd(["systemctl", "--user", op, unit], 5.0)
            if rc == 0:
                return True, f"{'Restarted' if op == 'restart' else 'Stopped'} {name} service", {"service": unit, "op": op}
            return False, f"Could not {op} {name} ({err})", {"error": err}

        # --- PRIVACY & VOICE ---
        if control_id == "privacy.shield.set":
            body: Dict[str, Any] = {"toggle": True} if params.get("toggle") else {"enabled": bool(params.get("enabled", True))}
            code, res = self.act.http_json("POST", f"{self.awdive_url}/privacy", body, 1.0)
            if 200 <= code < 300:
                on = bool(res.get("privacy_mask", True))
                return True, f"Privacy shield turned {'on' if on else 'off'}", res
            return False, "Privacy shield endpoint did not respond", res

        if control_id == "privacy.scope.set":
            mode = str(params.get("mode") or "active").lower()
            body = {"clear": True} if mode == "clear" else {"active": True}
            code, res = self.act.http_json("POST", f"{self.awdive_url}/scope", body, 1.0)
            if 200 <= code < 300:
                sc = str(res.get("scope_window") or "")
                return True, (f"Scoped capture to {sc}" if sc else "Cleared window capture scope"), res
            return False, "Window scope endpoint did not respond", res

        if control_id == "privacy.local_only.set":
            want = bool(params.get("enabled", True))
            bpath = self.home / ".aither" / "backends.json"
            doc = _read_json(bpath, {"schema": 2})
            if not isinstance(doc, dict):
                doc = {"schema": 2}
            doc["routing_mode"] = "local_only" if want else "local_first"
            _atomic_write_json(bpath, doc, mode=0o600)
            return True, f"Local-only AI mode turned {'on' if want else 'off'}", {"routing_mode": doc["routing_mode"]}

        if control_id == "privacy.screen_context.set":
            cfg_p = self.home / ".config" / "awnix" / "screen-context.json"
            cur = _read_json(cfg_p, {"enabled": True})
            want = (not bool(cur.get("enabled", True))) if params.get("toggle") else bool(params.get("enabled", True))
            _atomic_write_json(cfg_p, {"enabled": want, "updated_at": time.time()}, mode=0o600)
            return True, f"Screen context turned {'on' if want else 'off'}", {"screen_context": want}

        if control_id == "voice.alerts.set":
            return self._execute_actuator(
                "power.dnd.set",
                {"enabled": not bool(params.get("enabled", False)), "minutes": params.get("minutes")},
            )

        if control_id == "account.tenant.switch":
            tenant = str(params.get("tenant") or "").strip()
            return True, f"Tenant switch requested for {tenant}", {"tenant": tenant}

        if control_id == "usage.summary":
            usage = self._read_usage_summary()
            reqs = int(usage.get("requests") or 0)
            toks = int(usage.get("tokens_est") or 0)
            cost = float(usage.get("cost_usd") or 0.0)
            mswarms = int(usage.get("microswarm_runs") or 0)
            woff = int(usage.get("worker_offloads") or 0)
            tok_str = f"{toks / 1000.0:.1f}k" if toks >= 1000 else str(toks)
            extra_parts: List[str] = []
            if mswarms:
                extra_parts.append(f"{mswarms} microswarm runs")
            if woff:
                extra_parts.append(f"{woff} worker offloads")
            extra_txt = f", {', '.join(extra_parts)}" if extra_parts else ""
            if reqs == 0 and mswarms == 0 and woff == 0:
                return True, f"No model usage recorded yet, ${cost:.2f} spent", usage
            return True, f"Model usage: {reqs} requests, {tok_str} tokens, ${cost:.2f} spent{extra_txt}", usage

        if control_id == "swarm.status":
            microsec_url = os.environ.get("AWNIX_MICROSEC_URL", "http://127.0.0.1:8240").rstrip("/")
            code, res = self.act.http_json("GET", f"{microsec_url}/health", None, 0.25)
            microsec_online = 200 <= code < 300
            mode_doc = _read_json(self.home / ".local" / "state" / "awnix" / "microsec-rules.mode.json", {})
            mode_str = str(mode_doc.get("mode") or "") if isinstance(mode_doc, dict) else ""
            rules_n = int(mode_doc.get("rules_count") or 0) if isinstance(mode_doc, dict) else 0
            usage = self._read_usage_summary()
            runs = int(usage.get("microswarm_runs") or 0)
            detail = {
                "microsec_online": microsec_online,
                "microsec_url": microsec_url,
                "microsec_mode": mode_str,
                "rules_count": rules_n,
                "microswarm_runs": runs,
                "health": res if microsec_online else {},
            }
            if microsec_online:
                r_txt = f", {rules_n} rules" if rules_n else ""
                return True, f"Microagent swarm online ({runs} runs{r_txt})", detail
            return True, f"Microagent swarm standby (local microsec offline, {runs} logged runs)", detail

        if control_id == "workers.status":
            harness_url = os.environ.get("AWNIX_HARNESS_URL", "http://127.0.0.1:8362").rstrip("/")
            code, res = self.act.http_json("GET", f"{harness_url}/health", None, 0.25)
            harness_online = 200 <= code < 300
            lend_doc = _read_json(self.home / ".aither" / "worker-lending.json", {})
            lending_on = bool(lend_doc.get("worker_on")) if isinstance(lend_doc, dict) else False
            parallel = int(lend_doc.get("parallel") or 0) if isinstance(lend_doc, dict) else 0
            bcfg = _read_json(self.home / ".aither" / "backends.json", {})
            edge_cfg = bool(isinstance(bcfg, dict) and (bcfg.get("edge_workers") or bcfg.get("cloudflare_worker_url")))
            usage = self._read_usage_summary()
            offloads = int(usage.get("worker_offloads") or 0)
            detail = {
                "harness_online": harness_online,
                "harness_url": harness_url,
                "worker_lending": lending_on,
                "lending_parallel": parallel,
                "edge_workers_configured": edge_cfg,
                "worker_offloads": offloads,
                "health": res if harness_online else {},
            }
            h_txt = "local harness online" if harness_online else "local harness standby"
            l_txt = f", lending active ({parallel} slots)" if lending_on else ""
            e_txt = ", edge workers configured" if edge_cfg else ""
            return True, f"Workers ready: {h_txt}{l_txt}{e_txt}, {offloads} offloads", detail

        if control_id == "os.status":
            st = self.get_state()
            vol = st["audio"]["volume_pct"]
            br = st["display"]["brightness_pct"]
            br_txt = f", brightness {br} percent" if br is not None else ""
            return True, f"{DEFAULT_TIER_VOICE_PROFILES.get(st['tier'], {}).get('display_name', st['tier'])}, volume {vol} percent{br_txt}", st

        return False, f"No actuator registered for {control_id}", {}

    # -- Main Unified Dispatch Entrypoints -----------------------------------

    def _finalize_receipt(
        self,
        *,
        t0: float,
        tier_profile: Dict[str, Any],
        control_id: str,
        params: Dict[str, Any],
        status: str,
        summary: str,
        source: str,
        undoable: bool = False,
        confirm_id: str = "",
        confirm_prompt: str = "",
        result: Optional[Dict[str, Any]] = None,
        risk: str = "low",
        write_receipt: bool = True,
    ) -> Dict[str, Any]:
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        spoken = format_spoken_receipt(
            control_id,
            summary,
            tier_profile=tier_profile,
            status=status,
            confirm_prompt=confirm_prompt,
        )
        payload: Dict[str, Any] = {
            "ok": status in ("executed", "confirm_required", "cancelled"),
            "matched": True,
            "schema": SCHEMA_ID,
            "receipt_id": f"osr-{uuid.uuid4().hex[:8]}",
            "ts": time.time(),
            "tier": tier_profile["tier"],
            "persona": tier_profile["persona"],
            "voice_id": tier_profile["voice_id"],
            "tts_speed": tier_profile["tts_speed"],
            "tts_exaggeration": tier_profile["tts_exaggeration"],
            "source": source,
            "control_id": control_id,
            "params": copy.deepcopy(params),
            "risk": risk,
            "status": status,
            "summary": summary,
            "spoken_reply": spoken,
            "undoable": undoable,
            "latency_ms": latency_ms,
            "result": result or {},
        }
        if confirm_id:
            payload["confirm_id"] = confirm_id
            payload["needs_confirmation"] = True
        if write_receipt:
            try:
                _atomic_write_json(receipt_path(self.rt_dir), payload, mode=0o600)
            except OSError:
                pass
        if tier_profile.get("audit_log") or risk in ("high", "deny") or status in ("denied", "confirm_required"):
            try:
                _append_audit_log(
                    {
                        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        "receipt_id": payload["receipt_id"],
                        "tier": tier_profile["tier"],
                        "source": source,
                        "control_id": control_id,
                        "params": params,
                        "risk": risk,
                        "status": status,
                        "summary": summary,
                        "confirm_id": confirm_id or None,
                        "latency_ms": latency_ms,
                    },
                    home=self.home,
                )
            except OSError:
                pass
        return payload

    def dispatch_control(
        self,
        control_id: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        tier: Optional[str] = None,
        source: str = "ipc",
        capture: str = "wake",
        speaker_verified: bool = True,
        dry_run: bool = False,
        confirmed: bool = False,
        record_undo: bool = True,
    ) -> Dict[str, Any]:
        """Execute a structured control ID through Tier Scope + Risk Gate + Undo + Audit + Receipt."""
        t0 = time.perf_counter()
        p = dict(params or {})
        tp = get_tier_voice_profile(tier, home=self.home)

        if control_id == "os.undo":
            return self.undo_last(tier=tp["tier"], source=source, dry_run=dry_run)
        if control_id == "os.confirm":
            pending = list(self._load_confirmations().values())
            if not pending:
                return self._finalize_receipt(
                    t0=t0, tier_profile=tp, control_id="os.confirm", params={},
                    status="error", summary="There is no pending action to confirm", source=source,
                )
            latest = sorted(pending, key=lambda x: float(x.get("created_at") or 0.0), reverse=True)[0]
            return self.confirm(latest["confirm_id"], approved=True, tier=tp["tier"], source=source, dry_run=dry_run)
        if control_id == "os.cancel":
            pending = list(self._load_confirmations().values())
            if not pending:
                return self._finalize_receipt(
                    t0=t0, tier_profile=tp, control_id="os.cancel", params={},
                    status="cancelled", summary="Nothing pending to cancel", source=source,
                )
            latest = sorted(pending, key=lambda x: float(x.get("created_at") or 0.0), reverse=True)[0]
            return self.confirm(latest["confirm_id"], approved=False, tier=tp["tier"], source=source, dry_run=dry_run)

        risk = effective_risk_for(control_id, p)
        decision, reason, rule = evaluate_control_risk(
            control_id,
            p,
            tier_profile=tp,
            capture=capture,
            speaker_verified=speaker_verified,
        )

        if decision == "deny":
            return self._finalize_receipt(
                t0=t0, tier_profile=tp, control_id=control_id, params=p,
                status="denied", summary=reason, source=source, risk="deny",
                result={"rule": rule},
            )

        if decision == "confirm" and not confirmed:
            if dry_run:
                return self._finalize_receipt(
                    t0=t0, tier_profile=tp, control_id=control_id, params=p,
                    status="confirm_required", summary=self._describe_action(control_id, p),
                    source=source, risk=risk, confirm_prompt=f"{self._describe_action(control_id, p).capitalize()}?",
                    result={"dry_run": True, "rule": rule}, write_receipt=False,
                )
            rec = self._create_confirmation(
                control_id=control_id, params=p, reason=reason, rule=rule,
                tier_profile=tp, source=source,
            )
            return self._finalize_receipt(
                t0=t0, tier_profile=tp, control_id=control_id, params=p,
                status="confirm_required", summary=rec["summary"], source=source,
                risk=risk, confirm_id=rec["confirm_id"],
                confirm_prompt=f"{rec['summary'].capitalize()}?",
                result={"rule": rule, "expires_at": rec["expires_at"]},
            )

        if dry_run:
            return self._finalize_receipt(
                t0=t0, tier_profile=tp, control_id=control_id, params=p,
                status="executed", summary=f"Would {self._describe_action(control_id, p)}",
                source=source, risk=risk, result={"dry_run": True}, write_receipt=False,
            )

        inv = self._capture_inverse(control_id, p) if record_undo else None
        ok, summary, res = self._execute_actuator(control_id, p)
        undoable = False
        if ok and inv is not None:
            inv["ts"] = time.time()
            inv["orig_control_id"] = control_id
            self._push_undo(inv)
            undoable = True

        return self._finalize_receipt(
            t0=t0,
            tier_profile=tp,
            control_id=control_id,
            params=p,
            status="executed" if ok else "error",
            summary=summary,
            source=source,
            undoable=undoable,
            risk=risk,
            result=res,
        )

    def dispatch_utterance(
        self,
        utterance: str,
        *,
        tier: Optional[str] = None,
        source: str = "voice",
        capture: str = "wake",
        speaker_verified: bool = True,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Parse natural language (<5ms) and dispatch if matched; returns `{matched: False}` on miss."""
        t0 = time.perf_counter()
        has_pending = bool(self._load_confirmations())
        parsed = parse_os_command(utterance, has_pending_confirm=has_pending)
        if parsed is None:
            return {
                "ok": True,
                "matched": False,
                "schema": SCHEMA_ID,
                "status": "unmatched",
                "utterance": utterance,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        res = self.dispatch_control(
            parsed["control_id"],
            parsed["params"],
            tier=tier,
            source=source,
            capture=capture,
            speaker_verified=speaker_verified,
            dry_run=dry_run,
        )
        res["utterance"] = utterance
        res["had_wake"] = parsed["had_wake"]
        return res

    def confirm(
        self,
        confirm_id: str,
        *,
        approved: bool,
        tier: Optional[str] = None,
        source: str = "confirm",
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tp = get_tier_voice_profile(tier, home=self.home)
        cid = str(confirm_id or "").strip()
        with self._lock:
            live = self._load_confirmations()
            rec = live.pop(cid, None)
            if rec is not None and not dry_run:
                self._save_confirmations(live)
        if rec is None:
            return self._finalize_receipt(
                t0=t0, tier_profile=tp, control_id="os.confirm", params={"confirm_id": cid},
                status="error", summary="That confirmation expired or was already handled", source=source,
            )
        self._close_decision_card(cid, "confirm" if approved else "cancel")
        if not approved:
            return self._finalize_receipt(
                t0=t0, tier_profile=tp, control_id=rec["control_id"], params=rec["params"],
                status="cancelled", summary=f"Cancelled {rec['summary']}", source=source,
                risk=rec["risk"],
            )
        return self.dispatch_control(
            rec["control_id"],
            rec["params"],
            tier=rec.get("tier") or tp["tier"],
            source=source,
            confirmed=True,
            dry_run=dry_run,
        )

    def undo_last(
        self,
        *,
        tier: Optional[str] = None,
        source: str = "undo",
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tp = get_tier_voice_profile(tier, home=self.home)
        item = self._peek_undo() if dry_run else self._pop_undo()
        if item is None:
            return self._finalize_receipt(
                t0=t0, tier_profile=tp, control_id="os.undo", params={},
                status="error", summary="Nothing recent to undo", source=source,
            )
        inv_id = str(item.get("control_id") or "")
        inv_params = dict(item.get("params") or {})
        res = self.dispatch_control(
            inv_id,
            inv_params,
            tier=tp["tier"],
            source=source,
            confirmed=True,
            dry_run=dry_run,
            record_undo=False,
        )
        res["undid"] = item.get("orig_control_id")
        res["undo_label"] = item.get("label")
        return res

    def execute_structured_llm_intent(
        self,
        intent: Dict[str, Any],
        *,
        tier: Optional[str] = None,
        source: str = "llm_fallback",
        capture: str = "wake",
        speaker_verified: bool = True,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Validate & execute structured LLM JSON fallback (`control_id` or `controls` batch)."""
        t0 = time.perf_counter()
        tp = get_tier_voice_profile(tier, home=self.home)
        if not isinstance(intent, dict):
            return {"ok": False, "matched": False, "status": "invalid_intent", "error": "intent must be a JSON object"}

        items: List[Dict[str, Any]] = []
        if isinstance(intent.get("controls"), list):
            items = [x for x in intent["controls"][:LLM_MAX_BATCH] if isinstance(x, dict)]
        elif intent.get("control_id"):
            items = [intent]
        else:
            return {"ok": False, "matched": False, "status": "invalid_intent", "error": "missing control_id"}

        results: List[Dict[str, Any]] = []
        for item in items:
            cid = str(item.get("control_id") or "").strip()
            conf = float(item.get("confidence", 1.0))
            if conf < LLM_MIN_CONFIDENCE:
                results.append({
                    "ok": False, "matched": False, "control_id": cid,
                    "status": "low_confidence", "confidence": conf,
                })
                continue
            if cid not in CONTROL_SPECS:
                results.append(self._finalize_receipt(
                    t0=t0, tier_profile=tp, control_id=cid, params={},
                    status="denied", summary=f"Unknown OS control '{cid}'", source=source, risk="deny",
                ))
                continue
            raw_params = item.get("params")
            params = dict(raw_params) if isinstance(raw_params, dict) else {}
            results.append(self.dispatch_control(
                cid, params, tier=tp["tier"], source=source,
                capture=capture, speaker_verified=speaker_verified, dry_run=dry_run,
            ))

        if len(results) == 1:
            return results[0]
        all_ok = all(r.get("ok") for r in results)
        spoken = " ".join(str(r.get("spoken_reply") or "") for r in results if r.get("spoken_reply")).strip()
        return {
            "ok": all_ok,
            "matched": bool(results),
            "schema": SCHEMA_ID,
            "tier": tp["tier"],
            "status": "executed" if all_ok else "partial",
            "spoken_reply": spoken,
            "results": results,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }


# ---------------------------------------------------------------------------
# Singleton Convenience API & CLI
# ---------------------------------------------------------------------------

_DEFAULT_ENGINE: Optional[OSControlEngine] = None


def get_default_engine() -> OSControlEngine:
    global _DEFAULT_ENGINE
    if _DEFAULT_ENGINE is None:
        _DEFAULT_ENGINE = OSControlEngine()
    return _DEFAULT_ENGINE


def handle_http_os_request(
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
    *,
    query: Optional[Dict[str, str]] = None,
    engine: Optional[OSControlEngine] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Router helper mounted on `aither-desktop` (:47936/os/*) & `awnix-control-center.sock`."""
    eng = engine or get_default_engine()
    m = method.upper()
    p = path.split("?", 1)[0].rstrip("/")
    q = query or {}
    data = body if isinstance(body, dict) else {}

    if m == "GET" and p == "/os/controls":
        return 200, eng.list_controls(tier=q.get("tier"))
    if m == "GET" and p == "/os/state":
        return 200, eng.get_state(tier=q.get("tier"))
    if m == "GET" and p == "/os/receipts/latest":
        return 200, eng.get_latest_receipt()
    if m == "POST" and p == "/os/control":
        tier = data.get("tier")
        source = str(data.get("source") or "ipc")
        capture = str(data.get("capture") or "wake")
        verified = bool(data.get("speaker_verified", True))
        dry_run = bool(data.get("dry_run", False))
        if data.get("control_id") or data.get("controls"):
            if data.get("controls") or "confidence" in data:
                res = eng.execute_structured_llm_intent(
                    data, tier=tier, source=source, capture=capture,
                    speaker_verified=verified, dry_run=dry_run,
                )
            else:
                res = eng.dispatch_control(
                    str(data["control_id"]),
                    data.get("params") if isinstance(data.get("params"), dict) else {},
                    tier=tier, source=source, capture=capture,
                    speaker_verified=verified, dry_run=dry_run,
                    confirmed=bool(data.get("confirmed", False)),
                )
            return (200 if res.get("ok") or res.get("status") in ("confirm_required", "denied") else 400), res
        utterance = str(data.get("utterance") or data.get("text") or data.get("command") or "").strip()
        if not utterance:
            return 400, {"ok": False, "error": "control_id or utterance is required"}
        res = eng.dispatch_utterance(
            utterance, tier=tier, source=source, capture=capture,
            speaker_verified=verified, dry_run=dry_run,
        )
        return 200, res
    if m == "POST" and p == "/os/confirm":
        cid = str(data.get("confirm_id") or data.get("id") or "").strip()
        if not cid:
            return 400, {"ok": False, "error": "confirm_id is required"}
        approved = bool(data.get("approved", False))
        res = eng.confirm(cid, approved=approved, tier=data.get("tier"), source=str(data.get("source") or "confirm"), dry_run=bool(data.get("dry_run", False)))
        return (200 if res.get("ok") else 400), res
    if m == "POST" and p == "/os/undo":
        res = eng.undo_last(tier=data.get("tier"), source=str(data.get("source") or "undo"), dry_run=bool(data.get("dry_run", False)))
        return (200 if res.get("ok") else 400), res
    return 404, {"ok": False, "error": f"unknown os route: {m} {p}"}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="awnix-os-control", description="Unified <50ms OS Control Registry & Voice Dispatcher")
    sub = ap.add_subparsers(dest="cmd")

    p_disp = sub.add_parser("dispatch", help="Parse and execute a natural-language OS command")
    p_disp.add_argument("utterance", nargs="+")
    p_disp.add_argument("--tier", default=None)
    p_disp.add_argument("--source", default="cli")
    p_disp.add_argument("--capture", default="wake")
    p_disp.add_argument("--dry-run", action="store_true")

    p_exec = sub.add_parser("exec", help="Execute a structured control ID")
    p_exec.add_argument("control_id")
    p_exec.add_argument("params_json", nargs="?", default="{}")
    p_exec.add_argument("--tier", default=None)
    p_exec.add_argument("--source", default="cli")
    p_exec.add_argument("--confirmed", action="store_true")
    p_exec.add_argument("--dry-run", action="store_true")

    p_conf = sub.add_parser("confirm", help="Approve or cancel a pending confirmation")
    p_conf.add_argument("confirm_id")
    p_conf.add_argument("--cancel", action="store_true")

    p_undo = sub.add_parser("undo", help="Undo last reversible OS control")
    p_undo.add_argument("--dry-run", action="store_true")

    p_st = sub.add_parser("state", help="Print live OS control state JSON")
    p_st.add_argument("--tier", default=None)

    p_ls = sub.add_parser("controls", help="Print control registry manifest JSON")
    p_ls.add_argument("--tier", default=None)

    args = ap.parse_args(argv)
    eng = get_default_engine()

    if args.cmd == "dispatch":
        res = eng.dispatch_utterance(
            " ".join(args.utterance),
            tier=args.tier,
            source=args.source,
            capture=args.capture,
            dry_run=args.dry_run,
        )
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("matched") and res.get("ok") else (2 if not res.get("matched") else 1)

    if args.cmd == "exec":
        try:
            params = json.loads(args.params_json or "{}")
        except ValueError as exc:
            print(json.dumps({"ok": False, "error": f"invalid params JSON: {exc}"}))
            return 2
        res = eng.dispatch_control(
            args.control_id, params, tier=args.tier, source=args.source,
            confirmed=args.confirmed, dry_run=args.dry_run,
        )
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.cmd == "confirm":
        res = eng.confirm(args.confirm_id, approved=not args.cancel, source="cli")
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.cmd == "undo":
        res = eng.undo_last(source="cli", dry_run=args.dry_run)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.cmd == "state":
        print(json.dumps(eng.get_state(tier=args.tier), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "controls":
        print(json.dumps(eng.list_controls(tier=args.tier), ensure_ascii=False, indent=2))
        return 0

    ap.print_help()
    return 0



# ── M1 Showcase Additive Read-Back OS Control API (aither.os_control.v1) ───


import datetime
import fcntl
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

OS_CONTROL_SCHEMA = "aither.os_control.v1"
MAX_RECEIPTS = 100

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

VALID_SCALES = ("1.0", "1.25", "1.33", "1.5", "1.75", "2.0")
VALID_LAYOUT_MODES = ("command", "desktop", "zen", "minimal")
VALID_POWER_MODES = ("performance", "balanced", "power-saver")
VALID_DOCK_MODES = ("bottom", "auto", "top", "left", "right")
VALID_HOTBAR_CONTEXTS = ("browser", "code", "terminal", "files", "media", "chat", "desktop")

# Canonical os-tier.json uses "upriseos" (matching awnix-model-forge & test_model_forge_os_tiers.py).
_OS_TIER_MAP: Dict[str, str] = {
    "homeos": "homeos",
    "home": "homeos",
    "hearth": "homeos",
    "aitheros": "aitheros",
    "aither": "aitheros",
    "upriseos": "upriseos",
    "uprizeos": "upriseos",
    "uprize": "upriseos",
    "enterprise": "upriseos",
    "fairies": "fairies",
    "fairiesos": "fairies",
    "fairies.space": "fairies",
    "hpc": "fairies",
}

_UI_SHELL_MAP: Dict[str, str] = {
    "homeos": "hearth",
    "home": "hearth",
    "hearth": "hearth",
    "aitheros": "aitheros",
    "aither": "aitheros",
    "uprizeos": "uprizeos",
    "upriseos": "uprizeos",
    "uprize": "uprizeos",
    "enterprise": "uprizeos",
    "fairies": "fairies",
    "fairiesos": "fairies",
    "fairies.space": "fairies",
    "hpc": "fairies",
}

_THEME_ALIASES: Dict[str, str] = {
    "obsidian": "aitherium-obsidian",
    "aither": "aitherium-obsidian",
    "aitheros": "aitherium-obsidian",
    "aitherium": "aitherium-obsidian",
    "aitherium-obsidian": "aitherium-obsidian",
    "hearth": "hearth",
    "homeos": "hearth",
    "uprize": "uprizeos",
    "uprizeos": "uprizeos",
    "upriseos": "uprizeos",
    "fairies": "fairies",
    "ethereal": "ethereal",
    "obsidian-gold": "obsidian-gold",
    "dark": "aitherium-obsidian",
}

_MODEL_ROUTE_ALIASES: Dict[str, Dict[str, str]] = {
    "bonsai": {"backend_id": "bonsai-local", "model": "bonsai2-4b", "routing_mode": "local_first"},
    "bonsai-local": {"backend_id": "bonsai-local", "model": "bonsai2-4b", "routing_mode": "local_first"},
    "zeal": {"backend_id": "awzeal-local", "model": "aitherzeal-35b-v2-128e", "routing_mode": "local_first"},
    "35b": {"backend_id": "awzeal-local", "model": "aitherzeal-35b-v2-128e", "routing_mode": "local_first"},
    "awzeal": {"backend_id": "awzeal-local", "model": "aitherzeal-35b-v2-128e", "routing_mode": "local_first"},
    "14b": {"backend_id": "awzeal-local", "model": "aithercore-14b-mixed", "routing_mode": "local_first"},
    "4b": {"backend_id": "awzeal-local", "model": "aitherbits-4b-v3-omni", "routing_mode": "local_first"},
    "router": {"backend_id": "aither-router", "model": "auto", "routing_mode": "local_first"},
    "fusion": {"backend_id": "aither-router", "model": "aither-fusion-balanced", "routing_mode": "hybrid_fusion"},
    "local": {"backend_id": "awzeal-local", "routing_mode": "local_only"},
    "local_only": {"backend_id": "awzeal-local", "routing_mode": "local_only"},
    "offline": {"backend_id": "awzeal-local", "routing_mode": "local_only"},
    "local_first": {"backend_id": "awzeal-local", "routing_mode": "local_first"},
    "hybrid": {"backend_id": "aither-router", "routing_mode": "hybrid_fusion"},
    "hybrid_fusion": {"backend_id": "aither-router", "routing_mode": "hybrid_fusion"},
    "cloud": {"backend_id": "aitherium-cloud", "routing_mode": "cloud_primary"},
    "cloud_primary": {"backend_id": "aitherium-cloud", "routing_mode": "cloud_primary"},
    "ollama": {"backend_id": "ollama", "routing_mode": "local_first"},
}


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _m1_home_dir(home: Optional[Any] = None) -> Path:
    if home is not None:
        return Path(home).expanduser().resolve()
    return Path.home().resolve()


def _runtime_dir(xdg_runtime_dir: Optional[Any] = None) -> Path:
    if xdg_runtime_dir is not None:
        return Path(xdg_runtime_dir).expanduser().resolve()
    env_rt = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if env_rt:
        return Path(env_rt).expanduser().resolve()
    return Path(f"/run/user/{os.getuid()}")


def _is_isolated_home(home_dir: Path) -> bool:
    try:
        return home_dir.resolve() != Path.home().resolve()
    except Exception:
        return False


def _atomic_write_text(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, str(path))
        try:
            os.chmod(str(path), mode)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _m1_atomic_write_json(path: Path, data: Dict[str, Any], mode: int = 0o600) -> None:
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n", mode=mode)


def _m1_read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            d = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}


def _default_runtime_state_path(home_dir: Path, state_file: Optional[Path] = None) -> Path:
    if state_file is not None:
        return Path(state_file)
    env_sf = os.environ.get("AWNIX_OS_CONTROL_STATE", "").strip()
    if env_sf and not _is_isolated_home(home_dir):
        return Path(env_sf)
    return home_dir / ".local" / "state" / "awnix" / "os-control-runtime.json"


def _default_receipts_path(home_dir: Path) -> Path:
    return home_dir / ".local" / "state" / "awnix" / "os-control-receipts.jsonl"


def _default_runtime_state() -> Dict[str, Any]:
    return {
        "audio": {"sink_vol": 50, "sink_muted": False, "mic_vol": 50, "mic_muted": False},
        "display": {
            "brightness": 80,
            "nightlight": False,
            "scale": "1.0",
            "kbd_backlight": 1,
            "top_bar_mode": "single",
        },
        "connectivity": {"wifi": True, "bluetooth": False, "tailscale": False},
        "power": {"power_mode": "balanced", "last_snapshot": "", "battery_pct": 88, "charging": True},
        "hotbar": {"layer": 1, "slot": 1, "last_invoked": "", "dock": "bottom", "adaptive": True, "adaptive_deck": False, "context": "desktop"},
    }


def _load_controlled_state(path: Path) -> Dict[str, Any]:
    base = _default_runtime_state()
    disk = _m1_read_json(path)
    for k, v in disk.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k].update(v)
        else:
            base[k] = v
    return base


def _save_controlled_state(path: Path, state: Dict[str, Any]) -> None:
    _m1_atomic_write_json(path, state, mode=0o600)


def _desktop_cfg_path(home_dir: Path) -> Path:
    return home_dir / ".config" / "awnix" / "desktop.json"


def _read_desktop_cfg(home_dir: Path) -> Dict[str, Any]:
    p = _desktop_cfg_path(home_dir)
    d = _m1_read_json(p)
    if not d:
        return {
            "schema": 3,
            "ui_shell": "aitheros",
            "os_tier": "aitheros",
            "layout_mode": "command",
            "top_bar_mode": "single",
            "theme": {"preset": "aitherium-obsidian"},
        }
    return d


def _write_desktop_cfg_locked(home_dir: Path, mutator: Callable[[Dict[str, Any]], None]) -> Dict[str, Any]:
    p = _desktop_cfg_path(home_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    lock_p = p.parent / "desktop.lock"
    with open(lock_p, "w", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            cfg = _read_desktop_cfg(home_dir)
            mutator(cfg)
            _m1_atomic_write_json(p, cfg, mode=0o600)
            return cfg
        finally:
            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def _parse_wpctl_volume(raw: str) -> Tuple[int, bool]:
    s = str(raw or "")
    m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", s)
    vol = int(round(float(m.group(1)) * 100)) if m else 50
    muted = "[MUTED]" in s.upper()
    return max(0, min(150, vol)), muted


def _parse_brightness_m(raw: str) -> int:
    s = str(raw or "").strip()
    m = re.search(r"(\d{1,3})%", s)
    if m:
        return max(0, min(100, int(m.group(1))))
    parts = s.split(",")
    if len(parts) >= 5:
        try:
            cur = float(parts[2])
            mx = max(1.0, float(parts[4]))
            return max(0, min(100, int(round((cur / mx) * 100.0))))
        except Exception:
            pass
    return 80


def _default_runner(cmd: List[str], timeout: float = 2.5) -> Tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return int(r.returncode), ((r.stdout or "") + (("\n" + r.stderr) if r.stderr else "")).strip()
    except Exception as exc:
        return 1, str(exc)


def _http_json(url: str, *, payload: Optional[Dict[str, Any]] = None, timeout: float = 0.6) -> Optional[Dict[str, Any]]:
    try:
        if payload is not None:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                method="POST",
            )
        else:
            req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _hotbar_ipc(
    cmd: Dict[str, Any],
    *,
    sock_path: Path,
    timeout: float = 0.6,
) -> Optional[Dict[str, Any]]:
    if not sock_path.exists():
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(sock_path))
            s.sendall((json.dumps(cmd) + "\n").encode("utf-8"))
            raw = s.recv(16384).decode("utf-8", errors="replace").strip()
        if raw:
            d = json.loads(raw)
            return d if isinstance(d, dict) else None
    except Exception:
        pass
    return None


def _resolve_backend_mode(
    backend_mode: str,
    *,
    home_dir: Path,
    state_file: Optional[Path],
    runner: Optional[Callable[[List[str]], Tuple[int, str]]],
) -> str:
    bm = str(backend_mode or "auto").strip().lower()
    if bm in ("real", "controlled"):
        return bm
    if runner is not None:
        return "real"
    if state_file is not None or os.environ.get("AWNIX_OS_CONTROL_STATE", "").strip():
        return "controlled"
    if _is_isolated_home(home_dir):
        return "controlled"
    return "real"


def _append_receipt(receipts_path: Path, receipt: Dict[str, Any]) -> None:
    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    existing: List[str] = []
    if receipts_path.is_file():
        try:
            existing = [ln for ln in receipts_path.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
        except Exception:
            existing = []
    existing.append(json.dumps(receipt, ensure_ascii=False))
    trimmed = existing[-MAX_RECEIPTS:]
    _atomic_write_text(receipts_path, "\n".join(trimmed) + "\n", mode=0o600)


def list_receipts(*, home: Optional[Any] = None, limit: int = 20) -> List[Dict[str, Any]]:
    p = _default_receipts_path(_m1_home_dir(home))
    if not p.is_file():
        return []
    out: List[Dict[str, Any]] = []
    for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not ln.strip():
            continue
        try:
            d = json.loads(ln)
            if isinstance(d, dict):
                out.append(d)
        except Exception:
            pass
    return out[-max(1, int(limit)):]


def get_latest_receipt(*, home: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    recs = list_receipts(home=home, limit=1)
    return recs[-1] if recs else None


def normalize_os_tier_value(raw: Any) -> Tuple[str, str]:
    """Return `(os_tier_json_canon, ui_shell_canon)` handling upriseos/uprizeos parity."""
    k = str(raw or "").strip().lower()
    if k not in _OS_TIER_MAP:
        raise ValueError(f"Unknown OS tier: {raw!r}")
    return _OS_TIER_MAP[k], _UI_SHELL_MAP[k]


def _tier_equivalent(a: Any, b: Any) -> bool:
    sa = str(a or "").strip().lower()
    sb = str(b or "").strip().lower()
    if sa == sb:
        return True
    if sa in _OS_TIER_MAP and sb in _OS_TIER_MAP:
        return _OS_TIER_MAP[sa] == _OS_TIER_MAP[sb]
    return False


def _normalize_domains_filter(domains: Optional[Iterable[str]]) -> Optional[Set[str]]:
    if domains is None:
        return None
    if isinstance(domains, str):
        raw_items = [domains]
    else:
        raw_items = list(domains)
    out: Set[str] = set()
    for item in raw_items:
        d = str(item or "").strip().lower()
        if d in ("os_tier", "tier", "os.tier"):
            out.add("os.tier")
        elif d in ("layout_mode", "ui_shell"):
            out.add("layout_mode")
        elif d:
            out.add(d)
    return out


def get_os_state(
    *,
    home: Optional[Any] = None,
    xdg_runtime_dir: Optional[Any] = None,
    backend_mode: str = "auto",
    state_file: Optional[Path] = None,
    runner: Optional[Callable[[List[str]], Tuple[int, str]]] = None,
    domains: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Read current verified state across all 10 (or selected) OS control domains."""
    home_dir = _m1_home_dir(home)
    rt_dir = _runtime_dir(xdg_runtime_dir)
    mode = _resolve_backend_mode(backend_mode, home_dir=home_dir, state_file=state_file, runner=runner)
    c_path = _default_runtime_state_path(home_dir, state_file)
    c_state = _load_controlled_state(c_path)
    run = runner or _default_runner
    wanted = _normalize_domains_filter(domains)

    def _want(name: str) -> bool:
        return wanted is None or name in wanted

    desk_cfg: Dict[str, Any] = (
        _read_desktop_cfg(home_dir)
        if (wanted is None or bool(wanted & {"display", "os.tier", "layout_mode", "theme"}))
        else {}
    )

    out: Dict[str, Any] = {"backend_mode": mode}

    # 1. Audio
    if _want("audio"):
        if mode == "real" and (runner is not None or shutil.which("wpctl")):
            rc1, sv = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
            rc2, mv = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"])
            s_vol, s_mut = _parse_wpctl_volume(sv) if rc1 == 0 else (c_state["audio"]["sink_vol"], c_state["audio"]["sink_muted"])
            m_vol, m_mut = _parse_wpctl_volume(mv) if rc2 == 0 else (c_state["audio"]["mic_vol"], c_state["audio"]["mic_muted"])
            audio_st = {"sink_vol": s_vol, "sink_muted": s_mut, "mic_vol": m_vol, "mic_muted": m_mut}
        else:
            audio_st = dict(c_state["audio"])
        out["audio"] = audio_st

    # 2. Display
    if _want("display"):
        display_st = dict(c_state["display"])
        display_st["top_bar_mode"] = str(desk_cfg.get("top_bar_mode") or display_st.get("top_bar_mode") or "single")
        if mode == "real":
            if runner is not None or shutil.which("brightnessctl"):
                rc_b, b_out = run(["brightnessctl", "-m"])
                if rc_b == 0:
                    display_st["brightness"] = _parse_brightness_m(b_out)
            if runner is not None or shutil.which("pgrep"):
                rc_nl1, _ = run(["pgrep", "-x", "hyprsunset"])
                rc_nl2, _ = run(["pgrep", "-x", "wlsunset"])
                display_st["nightlight"] = (rc_nl1 == 0) or (rc_nl2 == 0)
            if runner is not None or shutil.which("hyprctl"):
                rc_mon, mon_out = run(["hyprctl", "monitors", "-j"])
                if rc_mon == 0 and mon_out.strip():
                    try:
                        mons = json.loads(mon_out)
                        if isinstance(mons, list) and mons:
                            sc = float(mons[0].get("scale") or 1.0)
                            display_st["scale"] = f"{sc:.2f}".rstrip("0").rstrip(".") if "." in f"{sc:.2f}" else str(sc)
                            if display_st["scale"] == "1":
                                display_st["scale"] = "1.0"
                    except Exception:
                        pass
        out["display"] = display_st

    # 3. Connectivity
    if _want("connectivity"):
        conn_st = dict(c_state["connectivity"])
        if mode == "real":
            if runner is not None or shutil.which("nmcli"):
                rc_w, w_out = run(["nmcli", "radio", "wifi"])
                if rc_w == 0:
                    conn_st["wifi"] = "enabled" in w_out.lower()
            if runner is not None or shutil.which("bluetoothctl"):
                rc_bt, bt_out = run(["bluetoothctl", "show"])
                if rc_bt == 0:
                    conn_st["bluetooth"] = "powered: yes" in bt_out.lower()
            if runner is not None or shutil.which("tailscale"):
                rc_ts, ts_out = run(["tailscale", "status", "--json"])
                if rc_ts == 0 and ts_out.strip():
                    try:
                        conn_st["tailscale"] = str(json.loads(ts_out).get("BackendState") or "").lower() == "running"
                    except Exception:
                        pass
        out["connectivity"] = conn_st

    # 4. Power
    if _want("power"):
        power_st = dict(c_state["power"])
        if mode == "real" and (runner is not None or shutil.which("powerprofilesctl")):
            rc_pp, pp_out = run(["powerprofilesctl", "get"])
            if rc_pp == 0 and pp_out.strip() in VALID_POWER_MODES:
                power_st["power_mode"] = pp_out.strip()
        out["power"] = power_st

    # 5. os.tier
    if _want("os.tier"):
        tier_file = home_dir / ".aither" / "os-tier.json"
        tier_doc = _m1_read_json(tier_file)
        cur_tier = str(tier_doc.get("tier") or desk_cfg.get("os_tier") or desk_cfg.get("ui_shell") or "aitheros")
        if cur_tier in _OS_TIER_MAP:
            cur_tier = _OS_TIER_MAP[cur_tier]
        out["os.tier"] = {"tier": cur_tier}

    # 6. layout_mode / ui_shell
    if _want("layout_mode"):
        layout_mode = str(desk_cfg.get("layout_mode") or "command")
        ui_shell = str(desk_cfg.get("ui_shell") or "aitheros")
        out["layout_mode"] = {"layout_mode": layout_mode, "ui_shell": ui_shell}

    # 7. theme
    if _want("theme"):
        th_obj = desk_cfg.get("theme") if isinstance(desk_cfg.get("theme"), dict) else {}
        theme_preset = str(th_obj.get("preset") or "aitherium-obsidian")
        out["theme"] = {"preset": theme_preset}

    # 8. model_route
    if _want("model_route"):
        bcfg = _m1_read_json(home_dir / ".aither" / "backends.json")
        out["model_route"] = {
            "active_backend_id": str(bcfg.get("active_backend_id") or "awzeal-local"),
            "active_model": str(bcfg.get("active_model") or "aitherzeal-35b-v2-128e"),
            "routing_mode": str(bcfg.get("routing_mode") or "local_first"),
            "fusion_preset": str(bcfg.get("fusion_preset") or "balanced"),
        }

    # 9. context
    if _want("context"):
        pinned_doc = _m1_read_json(home_dir / ".local" / "state" / "awnix" / "pinned-context.json")
        try:
            import awnix_context_envelope as _ctx_mod  # type: ignore
            env_p = _ctx_mod.default_envelope_path(xdg_runtime_dir=xdg_runtime_dir, home=home_dir)
        except Exception:
            env_p = (
                (rt_dir / "aither" / "context-envelope.json")
                if (xdg_runtime_dir is not None or not _is_isolated_home(home_dir))
                else (home_dir / ".local" / "state" / "awnix" / "context-envelope.json")
            )
        env_doc = _m1_read_json(env_p)
        out["context"] = {
            "pinned": bool(pinned_doc.get("pinned")),
            "pinned_label": str(pinned_doc.get("label") or ""),
            "recent_steps_count": len(env_doc.get("recent_steps") or []) if isinstance(env_doc.get("recent_steps"), list) else 0,
        }

    # 10. hotbar
    if _want("hotbar"):
        hotbar_st = dict(c_state["hotbar"])
        iso_rt_none = (xdg_runtime_dir is None and _is_isolated_home(home_dir))
        hb_sock = None if iso_rt_none else (rt_dir / "awnix-mmo-hotbar.sock")
        if mode == "real" and hb_sock is not None and hb_sock.exists():
            hb_live = _hotbar_ipc({"action": "status"}, sock_path=hb_sock)
            if hb_live and hb_live.get("ok"):
                hotbar_st["layer"] = int(hb_live.get("layer") or hotbar_st["layer"])
                hotbar_st["slot"] = int(hb_live.get("selected") or hotbar_st["slot"])
                hotbar_st["dock"] = str(hb_live.get("dock_mode") or hotbar_st["dock"])
                hotbar_st["adaptive"] = bool(hb_live.get("adaptive_mode", hotbar_st["adaptive"]))
                hotbar_st["adaptive_deck"] = bool(hb_live.get("adaptive_context_deck", hotbar_st["adaptive_deck"]))
        out["hotbar"] = hotbar_st

    return out


def _make_response(
    *,
    ok: bool,
    domain: str,
    action: str,
    applied: Dict[str, Any],
    previous_state: Dict[str, Any],
    verified_state: Dict[str, Any],
    read_back_match: bool,
    backend_mode: str,
    spoken: str,
    receipt_id: Optional[str] = None,
    error: str = "",
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "schema": OS_CONTROL_SCHEMA,
        "ok": bool(ok and read_back_match),
        "domain": domain,
        "action": action,
        "applied": applied,
        "previous_state": previous_state,
        "verified_state": verified_state,
        "read_back_match": bool(read_back_match),
        "receipt_id": receipt_id or f"osc-{uuid.uuid4().hex[:12]}",
        "backend_mode": backend_mode,
        "spoken": spoken,
        "ts": _utc_now(),
    }
    if error:
        out["error"] = error
    return out


def execute_os_control(
    domain: str,
    action: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    home: Optional[Any] = None,
    xdg_runtime_dir: Optional[Any] = None,
    backend_mode: str = "auto",
    state_file: Optional[Path] = None,
    runner: Optional[Callable[[List[str]], Tuple[int, str]]] = None,
    desktop_api_url: str = "http://127.0.0.1:47936",
    record_receipt: bool = True,
) -> Dict[str, Any]:
    """Execute an OS configuration/control mutation with immediate read-back verification."""
    dom = str(domain or "").strip().lower()
    act = str(action or "").strip().lower()
    prm = dict(params or {})

    home_dir = _m1_home_dir(home)
    rt_dir = _runtime_dir(xdg_runtime_dir)
    ctx_rt = None if (xdg_runtime_dir is None and _is_isolated_home(home_dir)) else rt_dir
    mode = _resolve_backend_mode(backend_mode, home_dir=home_dir, state_file=state_file, runner=runner)
    c_path = _default_runtime_state_path(home_dir, state_file)
    run = runner or _default_runner
    use_desktop_http = (mode == "real" and not _is_isolated_home(home_dir) and bool(desktop_api_url))

    def _read_before(dname: str) -> Dict[str, Any]:
        return dict(get_os_state(
            home=home_dir, xdg_runtime_dir=ctx_rt, backend_mode=mode, state_file=c_path, runner=runner, domains=(dname,)
        ).get(dname) or {})

    def _finalize(
        *,
        ok_apply: bool,
        applied: Dict[str, Any],
        prev: Dict[str, Any],
        verified: Dict[str, Any],
        match: bool,
        spoken_ok: str,
        spoken_fail: str = "",
        err: str = "",
    ) -> Dict[str, Any]:
        if not match and not err:
            err = "read_back_mismatch"
        spoken = spoken_ok if (ok_apply and match) else (spoken_fail or f"Could not verify {dom} {act} change.")
        res = _make_response(
            ok=ok_apply,
            domain=dom,
            action=act,
            applied=applied,
            previous_state=prev,
            verified_state=verified,
            read_back_match=match,
            backend_mode=mode,
            spoken=spoken,
            error=err,
        )
        if record_receipt and res["ok"]:
            _append_receipt(_default_receipts_path(home_dir), res)
        return res

    # ── 1. audio ─────────────────────────────────────────────────────────────
    if dom == "audio":
        prev = _read_before("audio")
        c_state = _load_controlled_state(c_path)
        if act in ("set_volume", "step_volume"):
            cur = int(prev.get("sink_vol", 50))
            if act == "step_volume":
                target_vol = max(0, min(120, cur + int(prm.get("sink_vol_delta", prm.get("delta", 10)))))
            else:
                target_vol = max(0, min(120, int(prm.get("sink_vol", prm.get("volume", cur)))))
            applied = {"sink_vol": target_vol}
            if mode == "real":
                rc_s, _ = run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{target_vol}%"])
                rc_r, r_out = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
                v_vol, v_mut = _parse_wpctl_volume(r_out) if rc_r == 0 else (-1, prev.get("sink_muted", False))
                verified = {"sink_vol": v_vol, "sink_muted": v_mut, "mic_vol": prev.get("mic_vol", 50), "mic_muted": prev.get("mic_muted", False)}
                match = (rc_s == 0 and rc_r == 0 and abs(v_vol - target_vol) <= 1)
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified, match=match,
                                 spoken_ok=f"Volume set to {v_vol} percent.")
            c_state["audio"]["sink_vol"] = target_vol
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["audio"])
            match = (verified.get("sink_vol") == target_vol)
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match,
                             spoken_ok=f"Volume set to {target_vol} percent.")

        if act in ("set_mute", "toggle_mute"):
            raw_m = prm.get("sink_muted", "toggle" if act == "toggle_mute" else True)
            target_muted = (not bool(prev.get("sink_muted"))) if raw_m == "toggle" else bool(raw_m)
            applied = {"sink_muted": target_muted}
            if mode == "real":
                arg = "1" if target_muted else "0"
                rc_s, _ = run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", arg])
                rc_r, r_out = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
                v_vol, v_mut = _parse_wpctl_volume(r_out) if rc_r == 0 else (prev.get("sink_vol", 50), not target_muted)
                verified = {"sink_vol": v_vol, "sink_muted": v_mut, "mic_vol": prev.get("mic_vol", 50), "mic_muted": prev.get("mic_muted", False)}
                match = (rc_s == 0 and rc_r == 0 and v_mut is target_muted)
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified, match=match,
                                 spoken_ok="Audio muted." if target_muted else "Audio unmuted.")
            c_state["audio"]["sink_muted"] = target_muted
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["audio"])
            match = (verified.get("sink_muted") is target_muted)
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match,
                             spoken_ok="Audio muted." if target_muted else "Audio unmuted.")

        if act in ("set_mic_volume", "set_mic_mute", "toggle_mic_mute"):
            if act == "set_mic_volume":
                target_mv = max(0, min(100, int(prm.get("mic_vol", prm.get("volume", 50)))))
                applied = {"mic_vol": target_mv}
                if mode == "real":
                    rc_s, _ = run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SOURCE@", f"{target_mv}%"])
                    rc_r, r_out = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"])
                    v_mv, v_mm = _parse_wpctl_volume(r_out) if rc_r == 0 else (-1, prev.get("mic_muted", False))
                    verified = {**prev, "mic_vol": v_mv, "mic_muted": v_mm}
                    match = (rc_s == 0 and rc_r == 0 and abs(v_mv - target_mv) <= 1)
                    return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified, match=match,
                                     spoken_ok=f"Microphone volume set to {v_mv} percent.")
                c_state["audio"]["mic_vol"] = target_mv
                _save_controlled_state(c_path, c_state)
                verified = dict(_load_controlled_state(c_path)["audio"])
                return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                                 match=(verified.get("mic_vol") == target_mv),
                                 spoken_ok=f"Microphone volume set to {target_mv} percent.")
            raw_mm = prm.get("mic_muted", "toggle" if act == "toggle_mic_mute" else True)
            target_mm = (not bool(prev.get("mic_muted"))) if raw_mm == "toggle" else bool(raw_mm)
            applied = {"mic_muted": target_mm}
            if mode == "real":
                arg = "1" if target_mm else "0"
                rc_s, _ = run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", arg])
                rc_r, r_out = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@"])
                v_mv, v_mm = _parse_wpctl_volume(r_out) if rc_r == 0 else (prev.get("mic_vol", 50), not target_mm)
                verified = {**prev, "mic_vol": v_mv, "mic_muted": v_mm}
                match = (rc_s == 0 and rc_r == 0 and v_mm is target_mm)
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified, match=match,
                                 spoken_ok="Microphone muted." if target_mm else "Microphone unmuted.")
            c_state["audio"]["mic_muted"] = target_mm
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["audio"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("mic_muted") is target_mm),
                             spoken_ok="Microphone muted." if target_mm else "Microphone unmuted.")

    # ── 2. display ───────────────────────────────────────────────────────────
    if dom == "display":
        prev = _read_before("display")
        c_state = _load_controlled_state(c_path)
        if act in ("set_brightness", "step_brightness"):
            cur_b = int(prev.get("brightness", 80))
            if act == "step_brightness":
                target_b = max(5, min(100, cur_b + int(prm.get("brightness_delta", prm.get("delta", 15)))))
            else:
                target_b = max(5, min(100, int(prm.get("brightness", cur_b))))
            applied = {"brightness": target_b}
            if mode == "real":
                rc_s, _ = run(["brightnessctl", "set", f"{target_b}%"])
                rc_r, r_out = run(["brightnessctl", "-m"])
                vb = _parse_brightness_m(r_out) if rc_r == 0 else -1
                verified = {**prev, "brightness": vb}
                match = (rc_s == 0 and rc_r == 0 and abs(vb - target_b) <= 2)
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified, match=match,
                                 spoken_ok=f"Brightness set to {vb} percent.")
            c_state["display"]["brightness"] = target_b
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["display"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("brightness") == target_b),
                             spoken_ok=f"Brightness set to {target_b} percent.")

        if act in ("set_nightlight", "toggle_nightlight"):
            raw_nl = prm.get("nightlight", "toggle" if act == "toggle_nightlight" else True)
            target_nl = (not bool(prev.get("nightlight"))) if raw_nl == "toggle" else bool(raw_nl)
            applied = {"nightlight": target_nl}
            if mode == "real":
                if target_nl:
                    rc_s, _ = run(["hyprctl", "keyword", "decoration:screen_shader", str(home_dir / ".config/awnix/awnix-nightlight.glsl")])
                    rc_r, sh_out = run(["hyprctl", "getoption", "decoration:screen_shader", "-j"])
                    v_nl = (rc_r == 0 and "awnix-nightlight" in sh_out)
                else:
                    rc_s, _ = run(["hyprctl", "keyword", "decoration:screen_shader", "[[EMPTY]]"])
                    rc_r, sh_out = run(["hyprctl", "getoption", "decoration:screen_shader", "-j"])
                    v_nl = not (rc_r == 0 and "awnix-nightlight" in sh_out)
                verified = {**prev, "nightlight": v_nl}
                match = (rc_s == 0 and rc_r == 0 and v_nl is target_nl)
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified, match=match,
                                 spoken_ok="Night light turned on." if target_nl else "Night light turned off.")
            c_state["display"]["nightlight"] = target_nl
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["display"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("nightlight") is target_nl),
                             spoken_ok="Night light turned on." if target_nl else "Night light turned off.")

        if act == "set_scale":
            raw_sc = str(prm.get("scale", "1.0")).strip()
            if raw_sc not in VALID_SCALES:
                return _finalize(ok_apply=False, applied={"scale": raw_sc}, prev=prev, verified=prev, match=False,
                                 spoken_ok="", spoken_fail=f"Unsupported display scale {raw_sc}.", err="invalid_scale")
            applied = {"scale": raw_sc}
            if mode == "real":
                rc_s, _ = run(["hyprctl", "keyword", "monitor", f",preferred,auto,{raw_sc}"])
                rc_r, mon_out = run(["hyprctl", "monitors", "-j"])
                v_sc = ""
                if rc_r == 0 and mon_out.strip():
                    try:
                        mons = json.loads(mon_out)
                        if isinstance(mons, list) and mons:
                            v_sc = str(mons[0].get("scale") or "")
                    except Exception:
                        pass
                match = (rc_s == 0 and rc_r == 0 and v_sc != "" and abs(float(v_sc) - float(raw_sc)) < 0.03)
                verified = {**prev, "scale": v_sc or raw_sc}
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified, match=match,
                                 spoken_ok=f"Display scale set to {raw_sc}.")
            c_state["display"]["scale"] = raw_sc
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["display"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("scale") == raw_sc),
                             spoken_ok=f"Display scale set to {raw_sc}.")

        if act == "set_kbd_backlight":
            cur_k = int(prev.get("kbd_backlight", 1))
            raw_k = str(prm.get("kbd_backlight", "toggle")).strip().lower()
            if raw_k == "up":
                target_k = min(3, cur_k + 1)
            elif raw_k == "down":
                target_k = max(0, cur_k - 1)
            elif raw_k == "off":
                target_k = 0
            elif raw_k == "toggle":
                target_k = 0 if cur_k > 0 else 2
            else:
                target_k = max(0, min(3, int(raw_k)))
            applied = {"kbd_backlight": target_k}
            if mode == "real":
                cc_path = Path(__file__).resolve().parent / "awnix-control-center"
                if runner is not None:
                    cmd_set = [str(cc_path), "--kbd-backlight", str(target_k)]
                    cmd_get = [str(cc_path), "--kbd-backlight", "status"]
                    rc_s, s_out = run(cmd_set)
                    rc_r, r_out = (run(cmd_get) if rc_s == 0 else (1, ""))
                elif cc_path.is_file():
                    cmd_set = [sys.executable, str(cc_path), "--kbd-backlight", str(target_k)]
                    cmd_get = [sys.executable, str(cc_path), "--kbd-backlight", "status"]
                    rc_s, s_out = run(cmd_set)
                    rc_r, r_out = (run(cmd_get) if rc_s == 0 else (1, ""))
                elif shutil.which("brightnessctl"):
                    rc_l, l_out = run(["brightnessctl", "-l", "-c", "leds"])
                    kbd_dev = ""
                    if rc_l == 0:
                        for ln in l_out.splitlines():
                            m_dev = re.search(r"Device '([^']*kbd_backlight[^']*)'", ln, re.I)
                            if m_dev:
                                kbd_dev = m_dev.group(1)
                                break
                    if not kbd_dev:
                        return _finalize(
                            ok_apply=False,
                            applied=applied,
                            prev=prev,
                            verified=prev,
                            match=False,
                            spoken_ok="",
                            spoken_fail="No keyboard backlight hardware backend available.",
                            err="kbd_backlight_unavailable",
                        )
                    rc_s, s_out = run(["brightnessctl", "-d", kbd_dev, "set", str(target_k)])
                    rc_r, r_out = (run(["brightnessctl", "-d", kbd_dev, "get"]) if rc_s == 0 else (1, ""))
                    if rc_s == 0 and rc_r == 0 and r_out.strip().isdigit():
                        v_k = int(r_out.strip())
                        verified = {**prev, "kbd_backlight": v_k}
                        return _finalize(
                            ok_apply=True,
                            applied=applied,
                            prev=prev,
                            verified=verified,
                            match=(v_k == target_k),
                            spoken_ok=f"Keyboard backlight set to level {target_k}.",
                        )
                    return _finalize(
                        ok_apply=False,
                        applied=applied,
                        prev=prev,
                        verified=prev,
                        match=False,
                        spoken_ok="",
                        spoken_fail="Keyboard backlight command failed.",
                        err=s_out[:120] or "kbd_backlight_failed",
                    )
                else:
                    return _finalize(
                        ok_apply=False,
                        applied=applied,
                        prev=prev,
                        verified=prev,
                        match=False,
                        spoken_ok="",
                        spoken_fail="Keyboard backlight backend unavailable.",
                        err="kbd_backlight_unavailable",
                    )

                if rc_s != 0:
                    err_msg = "kbd_backlight_unavailable"
                    if s_out.strip():
                        try:
                            err_msg = str(json.loads(s_out).get("error") or err_msg)[:120]
                        except Exception:
                            err_msg = s_out.strip()[:120]
                    return _finalize(
                        ok_apply=False,
                        applied=applied,
                        prev=prev,
                        verified=prev,
                        match=False,
                        spoken_ok="",
                        spoken_fail=f"Keyboard backlight unavailable: {err_msg}",
                        err=err_msg,
                    )

                v_k = -1
                if rc_r == 0 and r_out.strip():
                    try:
                        v_k = int(json.loads(r_out).get("level", -1))
                    except Exception:
                        v_k = -1
                verified = {**prev, "kbd_backlight": v_k}
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified,
                                 match=(rc_s == 0 and rc_r == 0 and v_k == target_k),
                                 spoken_ok=f"Keyboard backlight set to level {target_k}.")
            c_state["display"]["kbd_backlight"] = target_k
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["display"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("kbd_backlight") == target_k),
                             spoken_ok=f"Keyboard backlight set to level {target_k}.")

        if act == "set_top_bar_mode":
            tbm = str(prm.get("top_bar_mode", "single")).strip().lower()
            if tbm not in ("single", "dual"):
                return _finalize(ok_apply=False, applied={"top_bar_mode": tbm}, prev=prev, verified=prev, match=False,
                                 spoken_ok="", spoken_fail=f"Unsupported top bar mode {tbm}.", err="invalid_top_bar_mode")
            applied = {"top_bar_mode": tbm}
            _write_desktop_cfg_locked(home_dir, lambda c: c.__setitem__("top_bar_mode", tbm))
            c_state["display"]["top_bar_mode"] = tbm
            _save_controlled_state(c_path, c_state)
            re_cfg = _read_desktop_cfg(home_dir)
            verified = {**prev, "top_bar_mode": re_cfg.get("top_bar_mode")}
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(re_cfg.get("top_bar_mode") == tbm),
                             spoken_ok=f"Top bar mode set to {tbm}.")

    # ── 3. connectivity ──────────────────────────────────────────────────────
    if dom == "connectivity":
        prev = _read_before("connectivity")
        c_state = _load_controlled_state(c_path)
        if act in ("set_wifi", "toggle_wifi"):
            raw_v = prm.get("wifi", "toggle" if act == "toggle_wifi" else True)
            target_v = (not bool(prev.get("wifi"))) if raw_v == "toggle" else bool(raw_v)
            applied = {"wifi": target_v}
            if mode == "real":
                rc_s, _ = run(["nmcli", "radio", "wifi", "on" if target_v else "off"])
                rc_r, r_out = run(["nmcli", "radio", "wifi"])
                v_w = "enabled" in r_out.lower() if rc_r == 0 else (not target_v)
                verified = {**prev, "wifi": v_w}
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified,
                                 match=(rc_s == 0 and rc_r == 0 and v_w is target_v),
                                 spoken_ok="Wi-Fi turned on." if target_v else "Wi-Fi turned off.")
            c_state["connectivity"]["wifi"] = target_v
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["connectivity"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("wifi") is target_v),
                             spoken_ok="Wi-Fi turned on." if target_v else "Wi-Fi turned off.")

        if act in ("set_bluetooth", "toggle_bluetooth"):
            raw_v = prm.get("bluetooth", "toggle" if act == "toggle_bluetooth" else True)
            target_v = (not bool(prev.get("bluetooth"))) if raw_v == "toggle" else bool(raw_v)
            applied = {"bluetooth": target_v}
            if mode == "real":
                rc_s, _ = run(["bluetoothctl", "power", "on" if target_v else "off"])
                rc_r, r_out = run(["bluetoothctl", "show"])
                v_bt = ("powered: yes" in r_out.lower()) if rc_r == 0 else (not target_v)
                verified = {**prev, "bluetooth": v_bt}
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified,
                                 match=(rc_s == 0 and rc_r == 0 and v_bt is target_v),
                                 spoken_ok="Bluetooth turned on." if target_v else "Bluetooth turned off.")
            c_state["connectivity"]["bluetooth"] = target_v
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["connectivity"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("bluetooth") is target_v),
                             spoken_ok="Bluetooth turned on." if target_v else "Bluetooth turned off.")

        if act in ("set_tailscale", "toggle_tailscale"):
            raw_v = prm.get("tailscale", "toggle" if act == "toggle_tailscale" else True)
            target_v = (not bool(prev.get("tailscale"))) if raw_v == "toggle" else bool(raw_v)
            applied = {"tailscale": target_v}
            if mode == "real":
                rc_s, _ = run(["tailscale", "up" if target_v else "down"])
                rc_r, r_out = run(["tailscale", "status", "--json"])
                v_ts = not target_v
                if rc_r == 0 and r_out.strip():
                    try:
                        v_ts = str(json.loads(r_out).get("BackendState") or "").lower() == "running"
                    except Exception:
                        pass
                verified = {**prev, "tailscale": v_ts}
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified,
                                 match=(rc_s == 0 and rc_r == 0 and v_ts is target_v),
                                 spoken_ok="AitherMesh connected." if target_v else "AitherMesh disconnected.")
            c_state["connectivity"]["tailscale"] = target_v
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["connectivity"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("tailscale") is target_v),
                             spoken_ok="AitherMesh connected." if target_v else "AitherMesh disconnected.")

    # ── 4. power ─────────────────────────────────────────────────────────────
    if dom == "power":
        prev = _read_before("power")
        c_state = _load_controlled_state(c_path)
        if act == "set_power_mode":
            pm = str(prm.get("power_mode", "balanced")).strip().lower()
            if pm not in VALID_POWER_MODES:
                return _finalize(ok_apply=False, applied={"power_mode": pm}, prev=prev, verified=prev, match=False,
                                 spoken_ok="", spoken_fail=f"Unsupported power mode {pm}.", err="invalid_power_mode")
            applied = {"power_mode": pm}
            if mode == "real":
                rc_s, _ = run(["powerprofilesctl", "set", pm])
                rc_r, r_out = run(["powerprofilesctl", "get"])
                v_pm = r_out.strip() if rc_r == 0 else ""
                verified = {**prev, "power_mode": v_pm}
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified,
                                 match=(rc_s == 0 and rc_r == 0 and v_pm == pm),
                                 spoken_ok=f"Power mode set to {pm}.")
            c_state["power"]["power_mode"] = pm
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["power"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("power_mode") == pm),
                             spoken_ok=f"Power mode set to {pm}.")

        if act == "snapshot":
            reason = str(prm.get("reason") or "voice")[:40]
            applied = {"snapshot_reason": reason}
            if mode == "real" and runner is not None:
                rc_s, s_out = run(["awnix-snapshot", "save", "--reason", reason])
                rc_r, r_out = run(["awnix-snapshot", "status", "--json"])
                verified = {**prev, "last_snapshot": r_out[:120] if rc_r == 0 else ""}
                return _finalize(ok_apply=(rc_s == 0), applied=applied, prev=prev, verified=verified,
                                 match=(rc_s == 0 and rc_r == 0),
                                 spoken_ok="System snapshot saved.")
            snap_id = f"snap-{_utc_now()}"
            c_state["power"]["last_snapshot"] = snap_id
            _save_controlled_state(c_path, c_state)
            verified = dict(_load_controlled_state(c_path)["power"])
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified,
                             match=(verified.get("last_snapshot") == snap_id),
                             spoken_ok="System snapshot saved.")

        if act == "status":
            return _finalize(ok_apply=True, applied={}, prev=prev, verified=prev, match=True,
                             spoken_ok=f"Power mode is {prev.get('power_mode', 'balanced')}, battery {prev.get('battery_pct', '?')} percent.")

    # ── 5. os.tier ───────────────────────────────────────────────────────────
    if dom in ("os.tier", "os_tier", "tier"):
        dom = "os.tier"
        prev = _read_before("os.tier")
        raw_tier = prm.get("tier") or prm.get("os_tier") or "aitheros"
        try:
            canon_tier, shell_canon = normalize_os_tier_value(raw_tier)
        except ValueError as exc:
            return _finalize(ok_apply=False, applied={"tier": str(raw_tier)}, prev=prev, verified=prev, match=False,
                             spoken_ok="", spoken_fail=str(exc), err="invalid_os_tier")
        applied = {"tier": canon_tier}
        tier_path = home_dir / ".aither" / "os-tier.json"
        if mode == "real" and shutil.which("awsettings") and not _is_isolated_home(home_dir):
            run(["awsettings", "set", "os.tier", canon_tier])
        _m1_atomic_write_json(tier_path, {"version": 1, "tier": canon_tier, "updated_at": _utc_now()}, mode=0o600)
        # Keep desktop.json aligned (`ui_shell` + `os_tier`)
        _write_desktop_cfg_locked(home_dir, lambda c: c.update({"os_tier": canon_tier, "ui_shell": shell_canon}))
        if use_desktop_http:
            _http_json(f"{desktop_api_url}/stage", payload={"stage": shell_canon}, timeout=0.5)

        re_tier_doc = _m1_read_json(tier_path)
        re_tier = str(re_tier_doc.get("tier") or "")
        verified = {"tier": re_tier}
        match = _tier_equivalent(re_tier, canon_tier)
        spoken_label = {"homeos": "HomeOS", "aitheros": "AitherOS", "upriseos": "UprizeOS", "fairies": "FAIRIES"}.get(canon_tier, canon_tier)
        return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match,
                         spoken_ok=f"OS tier switched to {spoken_label}.")

    # ── 6. layout_mode / ui_shell ────────────────────────────────────────────
    if dom in ("layout_mode", "ui_shell"):
        prev = _read_before("layout_mode")
        if act == "set_ui_shell" or ("ui_shell" in prm and "layout_mode" not in prm):
            dom = "ui_shell"
            raw_sh = str(prm.get("ui_shell") or prm.get("shell") or "aitheros").strip().lower()
            if raw_sh not in _UI_SHELL_MAP:
                return _finalize(ok_apply=False, applied={"ui_shell": raw_sh}, prev=prev, verified=prev, match=False,
                                 spoken_ok="", spoken_fail=f"Unknown UI shell {raw_sh}.", err="invalid_ui_shell")
            shell_canon = _UI_SHELL_MAP[raw_sh]
            tier_canon = _OS_TIER_MAP[raw_sh]
            applied = {"ui_shell": shell_canon}
            if use_desktop_http:
                _http_json(f"{desktop_api_url}/stage", payload={"stage": shell_canon}, timeout=0.5)
            _write_desktop_cfg_locked(home_dir, lambda c: c.update({"ui_shell": shell_canon, "os_tier": tier_canon}))
            _m1_atomic_write_json(home_dir / ".aither" / "os-tier.json", {"version": 1, "tier": tier_canon, "updated_at": _utc_now()}, mode=0o600)
            re_cfg = _read_desktop_cfg(home_dir)
            verified = {"layout_mode": re_cfg.get("layout_mode", "command"), "ui_shell": re_cfg.get("ui_shell")}
            match = (re_cfg.get("ui_shell") == shell_canon)
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match,
                             spoken_ok=f"Desktop shell switched to {shell_canon}.")

        lm = str(prm.get("layout_mode") or prm.get("mode") or "command").strip().lower()
        if lm not in VALID_LAYOUT_MODES:
            return _finalize(ok_apply=False, applied={"layout_mode": lm}, prev=prev, verified=prev, match=False,
                             spoken_ok="", spoken_fail=f"Unsupported layout mode {lm}.", err="invalid_layout_mode")
        applied = {"layout_mode": lm}
        if use_desktop_http:
            _http_json(f"{desktop_api_url}/config", payload={"layout_mode": lm}, timeout=0.5)
        _write_desktop_cfg_locked(home_dir, lambda c: c.__setitem__("layout_mode", lm))
        re_cfg = _read_desktop_cfg(home_dir)
        verified = {"layout_mode": re_cfg.get("layout_mode"), "ui_shell": re_cfg.get("ui_shell", "aitheros")}
        match = (re_cfg.get("layout_mode") == lm)
        return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match,
                         spoken_ok=f"Layout mode switched to {lm}.")

    # ── 7. theme ─────────────────────────────────────────────────────────────
    if dom == "theme":
        prev = _read_before("theme")
        raw_p = str(prm.get("preset") or prm.get("theme") or "aitherium-obsidian").strip().lower()
        preset = _THEME_ALIASES.get(raw_p, raw_p)
        applied = {"preset": preset}
        if use_desktop_http:
            _http_json(f"{desktop_api_url}/theme", payload={"preset": preset}, timeout=0.5)

        def _set_th(c: Dict[str, Any]) -> None:
            th = dict(c.get("theme") or {}) if isinstance(c.get("theme"), dict) else {}
            th["preset"] = preset
            c["theme"] = th

        _write_desktop_cfg_locked(home_dir, _set_th)
        dg_p = home_dir / ".config" / "awnix" / "theme" / "darkglass-live.json"
        dg = _m1_read_json(dg_p)
        dg["preset"] = preset
        _m1_atomic_write_json(dg_p, dg, mode=0o600)

        re_cfg = _read_desktop_cfg(home_dir)
        re_preset = str((re_cfg.get("theme") or {}).get("preset") or "")
        verified = {"preset": re_preset}
        match = (re_preset == preset)
        return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match,
                         spoken_ok=f"Theme switched to {preset}.")

    # ── 8. model_route ───────────────────────────────────────────────────────
    if dom == "model_route":
        prev = _read_before("model_route")
        import awnix_backends_api as _bapi  # type: ignore

        alias = str(prm.get("alias") or "").strip().lower()
        spec = dict(_MODEL_ROUTE_ALIASES.get(alias, {})) if alias else {}
        backend_id = prm.get("backend_id") or spec.get("backend_id")
        model = prm.get("model") or spec.get("model")
        routing_mode = prm.get("routing_mode") or spec.get("routing_mode")
        fusion_preset = prm.get("fusion_preset") or spec.get("fusion_preset")
        allow_unconf = bool(prm.get("allow_unconfigured", False))

        # Allow bonsai-local even if not in BUILTIN_BACKENDS by ensuring custom preset or using router API
        if backend_id == "bonsai-local":
            inv = _bapi.list_backends(probe=False, home=home_dir)
            ids = {b["id"] for b in (inv.get("backends") or [])}
            if "bonsai-local" not in ids:
                _bapi.configure_backend(
                    "bonsai-local",
                    label="Bonsai Local",
                    kind="local",
                    base_url="http://127.0.0.1:8090/v1",
                    model=str(model or "bonsai2-4b"),
                    home=home_dir,
                )

        sw = _bapi.switch_backend(
            backend_id=backend_id,
            model=model,
            routing_mode=routing_mode,
            fusion_preset=fusion_preset,
            allow_unconfigured=allow_unconf,
            home=home_dir,
        )
        if not sw.get("ok"):
            return _finalize(
                ok_apply=False,
                applied={"backend_id": backend_id, "model": model, "routing_mode": routing_mode},
                prev=prev,
                verified=prev,
                match=False,
                spoken_ok="",
                spoken_fail=str(sw.get("message") or "Could not switch model route."),
                err=str(sw.get("error") or "switch_failed"),
            )

        bcfg = _m1_read_json(home_dir / ".aither" / "backends.json")
        verified = {
            "active_backend_id": str(bcfg.get("active_backend_id") or ""),
            "active_model": str(bcfg.get("active_model") or ""),
            "routing_mode": str(bcfg.get("routing_mode") or ""),
            "fusion_preset": str(bcfg.get("fusion_preset") or ""),
        }
        applied = {
            "active_backend_id": sw["active_backend_id"],
            "active_model": sw["active_model"],
            "routing_mode": sw["routing_mode"],
        }
        match = (
            verified["active_backend_id"] == sw["active_backend_id"]
            and verified["active_model"] == sw["active_model"]
            and verified["routing_mode"] == sw["routing_mode"]
        )
        return _finalize(
            ok_apply=True,
            applied=applied,
            prev=prev,
            verified=verified,
            match=match,
            spoken_ok=f"Switched model to {sw['active_model']} on {sw['active_backend_label']} ({sw['routing_mode'].replace('_', ' ')}).",
        )

    # ── 9. context ───────────────────────────────────────────────────────────
    if dom == "context":
        prev = _read_before("context")
        import awnix_context_envelope as _ctx_mod  # type: ignore

        if act == "pin":
            env_cur = _ctx_mod.load_context_envelope(xdg_runtime_dir=ctx_rt, home=home_dir)
            if env_cur is None:
                env_cur = _ctx_mod.build_context_envelope(home=home_dir, xdg_runtime_dir=ctx_rt, persist=True)
            label = str(prm.get("label") or prm.get("summary") or "")
            summary = str(prm.get("summary") or env_cur.get("context_summary") or "")
            pin_res = _ctx_mod.pin_context(label, envelope=env_cur, summary=summary, home=home_dir)
            re_pin = _ctx_mod.read_pinned_context(home=home_dir) or {}
            verified = {
                "pinned": bool(re_pin.get("pinned")),
                "pinned_label": str(re_pin.get("label") or ""),
                "recent_steps_count": len(env_cur.get("recent_steps") or []),
            }
            applied = {"pinned": True, "pinned_label": pin_res["pinned"]["label"]}
            match = bool(re_pin.get("pinned")) and re_pin.get("label") == pin_res["pinned"]["label"]
            if mode == "real" and ctx_rt is not None:
                _ctx_mod.emit_context_to_bus(env_cur, xdg_runtime_dir=ctx_rt)
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match,
                             spoken_ok=f"Pinned active context: {verified['pinned_label'][:48]}.")

        if act == "clear":
            _ctx_mod.clear_pinned_context(home=home_dir)
            cleared = _ctx_mod.clear_context_envelope(xdg_runtime_dir=ctx_rt, home=home_dir)
            re_env = _ctx_mod.load_context_envelope(xdg_runtime_dir=ctx_rt, home=home_dir) or {}
            re_pin = _ctx_mod.read_pinned_context(home=home_dir)
            verified = {
                "pinned": bool(re_pin and re_pin.get("pinned")),
                "pinned_label": "",
                "recent_steps_count": len(re_env.get("recent_steps") or []),
            }
            applied = {"pinned": False, "recent_steps_count": 0}
            match = (verified["pinned"] is False and verified["recent_steps_count"] == 0 and len(cleared.get("recent_steps") or []) == 0)
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match,
                             spoken_ok="Context cleared.")

        if act == "status":
            return _finalize(ok_apply=True, applied={}, prev=prev, verified=prev, match=True,
                             spoken_ok=(f"Pinned context: {prev['pinned_label']}." if prev.get("pinned") else f"Context ready with {prev.get('recent_steps_count', 0)} recent steps."))

    # ── 10. hotbar ───────────────────────────────────────────────────────────
    if dom == "hotbar":
        prev = _read_before("hotbar")
        c_state = _load_controlled_state(c_path)
        hb_sock = None if ctx_rt is None else (ctx_rt / "awnix-mmo-hotbar.sock")
        ipc_payload: Optional[Dict[str, Any]] = None
        expected_key = ""
        expected_val: Any = None
        spoken_msg = ""

        if act == "layer":
            val = prm.get("layer", 1)
            name_map = {"dock": 1, "apps": 3, "smart": 3, "input": 5, "nav": 6, "skills": 7, "pillars": 9, "brain": 9, "spirits": 10, "crew": 11}
            if isinstance(val, str) and val.strip().lower() in name_map:
                target_l = name_map[val.strip().lower()]
            else:
                target_l = max(1, min(11, int(val)))
            ipc_payload = {"action": "layer", "value": str(target_l)}
            expected_key, expected_val = "layer", target_l
            spoken_msg = f"Hotbar switched to layer {target_l}."
        elif act == "slot":
            target_s = max(1, min(10, int(prm.get("slot", 1))))
            ipc_payload = {"action": "slot", "value": str(target_s)}
            expected_key, expected_val = "slot", target_s
            spoken_msg = f"Hotbar slot F{target_s} activated."
        elif act == "invoke_slot":
            query = str(prm.get("query") or prm.get("slot") or "").strip()
            ipc_payload = {"action": "invoke-slot", "value": query}
            expected_key, expected_val = "last_invoked", query
            spoken_msg = f"Activated hotbar action {query}."
        elif act == "dock":
            dm = str(prm.get("dock") or "bottom").strip().lower()
            if dm not in VALID_DOCK_MODES:
                return _finalize(ok_apply=False, applied={"dock": dm}, prev=prev, verified=prev, match=False,
                                 spoken_ok="", spoken_fail=f"Invalid dock edge {dm}.", err="invalid_dock")
            ipc_payload = {"action": "dock", "value": dm}
            expected_key, expected_val = "dock", dm
            spoken_msg = f"Hotbar docked to {dm}."
        elif act == "adaptive":
            raw_a = prm.get("adaptive")
            if raw_a is None:
                av = "on"
            elif isinstance(raw_a, bool):
                av = "on" if raw_a else "off"
            else:
                av = str(raw_a).strip().lower() or "on"
            if av == "toggle":
                target_a = not bool(prev.get("adaptive"))
            else:
                target_a = True if av in ("on", "true", "1", "enable") else (False if av in ("off", "false", "0", "disable") else True)
            ipc_payload = {"action": "adaptive", "value": "on" if target_a else "off"}
            expected_key, expected_val = "adaptive", target_a
            spoken_msg = f"Adaptive hotbar {'enabled' if target_a else 'disabled'}."
        elif act in ("adaptive_deck", "deck"):
            raw_d = prm.get("adaptive_deck") if ("adaptive_deck" in prm and prm.get("adaptive_deck") is not None) else prm.get("deck")
            if raw_d is None:
                dv = "on"
            elif isinstance(raw_d, bool):
                dv = "on" if raw_d else "off"
            else:
                dv = str(raw_d).strip().lower() or "on"
            target_d = (not bool(prev.get("adaptive_deck"))) if dv == "toggle" else (dv in ("on", "true", "1", "enable"))
            ipc_payload = {"action": "adaptive-deck", "value": "on" if target_d else "off"}
            expected_key, expected_val = "adaptive_deck", target_d
            spoken_msg = f"Adaptive context deck {'enabled' if target_d else 'disabled'}."
        elif act == "context":
            ctx_name = str(prm.get("context") or "desktop").strip().lower()
            if ctx_name not in VALID_HOTBAR_CONTEXTS:
                ctx_name = "desktop"
            ipc_payload = {"action": "adaptive-context", "value": ctx_name}
            expected_key, expected_val = "context", ctx_name
            spoken_msg = f"Hotbar context deck set to {ctx_name}."

        if ipc_payload is not None:
            applied = {expected_key: expected_val}
            if mode == "real" and hb_sock is not None and hb_sock.exists():
                ipc_res = _hotbar_ipc(ipc_payload, sock_path=hb_sock)
                st_res = _hotbar_ipc({"action": "status"}, sock_path=hb_sock)
                if ipc_res and ipc_res.get("ok") and st_res and st_res.get("ok"):
                    verified = {
                        "layer": int(st_res.get("layer") or prev.get("layer", 1)),
                        "slot": int(st_res.get("selected") or prev.get("slot", 1)),
                        "last_invoked": expected_val if expected_key == "last_invoked" else prev.get("last_invoked", ""),
                        "dock": str(st_res.get("dock_mode") or prev.get("dock", "bottom")),
                        "adaptive": bool(st_res.get("adaptive_mode", prev.get("adaptive", True))),
                        "adaptive_deck": bool(st_res.get("adaptive_context_deck", prev.get("adaptive_deck", False))),
                        "context": str(((st_res.get("adaptive_deck") or {}).get("context")) or prev.get("context", "desktop")),
                    }
                    if expected_key == "slot":
                        # socket `slot` activates slot without changing persistent selected; trust ok response
                        verified["slot"] = expected_val
                    match = (verified.get(expected_key) == expected_val)
                    return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match, spoken_ok=spoken_msg)

            # Controlled / headless state store + config persistence
            c_state["hotbar"][expected_key] = expected_val
            if expected_key == "context":
                c_state["hotbar"]["adaptive_deck"] = True
            _save_controlled_state(c_path, c_state)
            if expected_key in ("dock", "adaptive"):
                hb_cfg_p = home_dir / ".config" / "awnix" / "mmo-hotbar-v2.json"
                hb_cfg = _m1_read_json(hb_cfg_p)
                if expected_key == "dock":
                    hb_cfg["dock_mode"] = expected_val
                else:
                    hb_cfg["adaptive_mode"] = expected_val
                _m1_atomic_write_json(hb_cfg_p, hb_cfg, mode=0o600)
            verified = dict(_load_controlled_state(c_path)["hotbar"])
            match = (verified.get(expected_key) == expected_val)
            return _finalize(ok_apply=True, applied=applied, prev=prev, verified=verified, match=match, spoken_ok=spoken_msg)

    return _finalize(
        ok_apply=False,
        applied={},
        prev={},
        verified={},
        match=False,
        spoken_ok="",
        spoken_fail=f"Unsupported OS control action {dom}.{act}.",
        err="unsupported_action",
    )


def undo_last_control(
    *,
    home: Optional[Any] = None,
    xdg_runtime_dir: Optional[Any] = None,
    backend_mode: str = "auto",
    state_file: Optional[Path] = None,
    runner: Optional[Callable[[List[str]], Tuple[int, str]]] = None,
    desktop_api_url: str = "http://127.0.0.1:47936",
) -> Dict[str, Any]:
    """Undo the most recent receipt in `os-control-receipts.jsonl` with read-back verification."""
    home_dir = _m1_home_dir(home)
    recs = list_receipts(home=home_dir, limit=20)
    target: Optional[Dict[str, Any]] = None
    for r in reversed(recs):
        if r.get("ok") and r.get("action") != "undo":
            target = r
            break
    if not target:
        return _make_response(
            ok=False,
            domain="system",
            action="undo",
            applied={},
            previous_state={},
            verified_state={},
            read_back_match=False,
            backend_mode=_resolve_backend_mode(backend_mode, home_dir=home_dir, state_file=state_file, runner=runner),
            spoken="There is no previous OS setting to undo.",
            error="no_receipt_to_undo",
        )

    dom = str(target["domain"])
    act = str(target["action"])
    prev = dict(target.get("previous_state") or {})
    undo_params: Dict[str, Any] = {}
    undo_act = act

    if dom == "audio":
        if "sink_vol" in target.get("applied", {}):
            undo_act = "set_volume"
            undo_params = {"sink_vol": prev.get("sink_vol", 50)}
        elif "sink_muted" in target.get("applied", {}):
            undo_act = "set_mute"
            undo_params = {"sink_muted": bool(prev.get("sink_muted", False))}
        elif "mic_vol" in target.get("applied", {}):
            undo_act = "set_mic_volume"
            undo_params = {"mic_vol": prev.get("mic_vol", 50)}
        elif "mic_muted" in target.get("applied", {}):
            undo_act = "set_mic_mute"
            undo_params = {"mic_muted": bool(prev.get("mic_muted", False))}
    elif dom == "display":
        if "brightness" in target.get("applied", {}):
            undo_act = "set_brightness"
            undo_params = {"brightness": prev.get("brightness", 80)}
        elif "nightlight" in target.get("applied", {}):
            undo_act = "set_nightlight"
            undo_params = {"nightlight": bool(prev.get("nightlight", False))}
        elif "scale" in target.get("applied", {}):
            undo_act = "set_scale"
            undo_params = {"scale": prev.get("scale", "1.0")}
        elif "kbd_backlight" in target.get("applied", {}):
            undo_act = "set_kbd_backlight"
            undo_params = {"kbd_backlight": prev.get("kbd_backlight", 1)}
        elif "top_bar_mode" in target.get("applied", {}):
            undo_act = "set_top_bar_mode"
            undo_params = {"top_bar_mode": prev.get("top_bar_mode", "single")}
    elif dom == "connectivity":
        for k, a_name in (("wifi", "set_wifi"), ("bluetooth", "set_bluetooth"), ("tailscale", "set_tailscale")):
            if k in target.get("applied", {}):
                undo_act = a_name
                undo_params = {k: bool(prev.get(k, False))}
                break
    elif dom == "power":
        undo_act = "set_power_mode"
        undo_params = {"power_mode": prev.get("power_mode", "balanced")}
    elif dom == "os.tier":
        undo_act = "set_tier"
        undo_params = {"tier": prev.get("tier", "aitheros")}
    elif dom in ("layout_mode", "ui_shell"):
        if "ui_shell" in target.get("applied", {}):
            undo_act = "set_ui_shell"
            undo_params = {"ui_shell": prev.get("ui_shell", "aitheros")}
        else:
            undo_act = "set_layout_mode"
            undo_params = {"layout_mode": prev.get("layout_mode", "command")}
    elif dom == "theme":
        undo_act = "set_theme"
        undo_params = {"preset": prev.get("preset", "aitherium-obsidian")}
    elif dom == "model_route":
        undo_act = "set_model_route"
        undo_params = {
            "backend_id": prev.get("active_backend_id", "awzeal-local"),
            "model": prev.get("active_model", "aitherzeal-35b-v2-128e"),
            "routing_mode": prev.get("routing_mode", "local_first"),
        }
    elif dom == "context":
        undo_act = "clear" if not prev.get("pinned") else "pin"
        undo_params = {"label": prev.get("pinned_label", "")}
    elif dom == "hotbar":
        for k in ("layer", "slot", "dock", "adaptive", "adaptive_deck", "context"):
            if k in target.get("applied", {}):
                undo_act = k
                undo_params = {k: prev.get(k)}
                break

    res = execute_os_control(
        dom,
        undo_act,
        undo_params,
        home=home_dir,
        xdg_runtime_dir=xdg_runtime_dir,
        backend_mode=backend_mode,
        state_file=state_file,
        runner=runner,
        desktop_api_url=desktop_api_url,
        record_receipt=False,
    )
    res["undid_receipt_id"] = target.get("receipt_id")
    if res.get("ok"):
        res["spoken"] = f"Reverted {dom}: {res['spoken']}"
        _append_receipt(_default_receipts_path(home_dir), {**res, "action": "undo"})
    return res



if __name__ == "__main__":
    raise SystemExit(main())
