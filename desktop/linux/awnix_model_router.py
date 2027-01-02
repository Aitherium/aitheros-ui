#!/usr/bin/env python3
"""awnix_model_router — Canonical Sovereign-First Model Selection & Task-Class Router.

Single source of truth for latency-aware, VRAM-safe, sovereign-first ($0.00 local-first)
model routing across all 4 OS tiers (HomeOS / AitherOS / UprizeOS / FAIRIES), the
Action Bar, Computer-Use (`awdive`), A2UI, and Voice OS Control.

Design invariants:
  - Pure Python stdlib (zero third-party runtime dependencies).
  - Open-core clean: zero hardcoded private IPs or personal home paths; all mesh peers
    are discovered dynamically from `~/.aither/{config.json,fleet_nodes.json,mesh.json,backends.json}`
    and `~/.config/awnix/mesh.env`.
  - Canonical desktop state path: `~/.config/aither/desktop.json` (fallback `:47936/status`).
  - Cached live health + VRAM + slot + EMA latency telemetry (<5ms cached decision).
  - Permanent Anthropic/Claude blocklist enforcement across all routes & tiers.
  - Strictly fail-closed on blocked providers, missing BYOK keys, and HomeOS privacy bounds.

CLI:
  python3 awnix_model_router.py --json --task voice_turn [--os-tier hearth] [--vision] [--audio]
  python3 awnix_model_router.py --telemetry
  python3 awnix_model_router.py --list-tasks
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import json
import os
import re
import socket
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

SCHEMA_ID = "aither.model_route.v1"
USAGE_SCHEMA_ID = "aither.model_usage.v1"
LOCAL_MICROSWARM_DEFAULT_PORT = int(os.environ.get("AWZEAL_MICROSEC_PORT", "8240") or "8240")
TELEMETRY_TTL_S = 5.0
PEER_PROBE_TIMEOUT_S = 1.0
LOCAL_PROBE_TIMEOUT_S = 0.45
DESKTOP_STATUS_TIMEOUT_S = 0.20
LANE_COOLDOWN_S = 60.0
LANE_EMA_ALPHA = 0.35
DEFAULT_LOCAL_FIRST_MS = 1800.0
VRAM_FLOOR_MIB = 768.0
LOCAL_DEFAULT_PORT = int(os.environ.get("AWNIX_MODEL_PORT", "10000") or "10000")

# ── Permanent Mesh Policy Blocklist ──────────────────────────────────────────

BLOCKED_PROVIDERS: Set[str] = {"anthropic"}
_BLOCKED_TOKENS_RE = re.compile(
    r"(?:^|[/:\s._-])(?:anthropic|claude)(?:$|[/:\s._-]|-[0-9]|sonnet|opus|haiku)",
    re.I,
)
_BLOCKED_HOSTS: Set[str] = {"api.anthropic.com", "claude.ai", "console.anthropic.com"}


def is_blocked_provider(value: Optional[str]) -> bool:
    """Return True when a provider ID, model ID, or URL targets a permanently blocked provider."""
    raw = str(value or "").strip().lower()
    if not raw:
        return False
    if raw in BLOCKED_PROVIDERS:
        return True
    if raw.startswith(("http://", "https://")):
        try:
            host = (urllib.parse.urlparse(raw).hostname or "").strip().lower().rstrip(".")
            if host in _BLOCKED_HOSTS or host.endswith(".anthropic.com"):
                return True
        except Exception:
            pass
    if "api.anthropic.com" in raw or "anthropic/" in raw or raw.startswith("byok:anthropic") or raw.startswith("byok/anthropic"):
        return True
    return bool(_BLOCKED_TOKENS_RE.search(raw))


# ── Canonical Locked Task-Class Enum (Swarm #13) ─────────────────────────────

TASK_CLASS_SPECS: Dict[str, Dict[str, Any]] = {
    # Tier 0 (<50ms deterministic / zero-LLM)
    "os_control": {
        "tier": 0,
        "tier_name": "deterministic",
        "target_ttft_ms": 50,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 0,
        "description": "Deterministic OS settings & hardware control (<50ms, zero tokens).",
    },
    "voice_cmd_instant": {
        "tier": 0,
        "tier_name": "deterministic",
        "target_ttft_ms": 50,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 0,
        "description": "Instant deterministic voice command grammar / awxr spatial shortcut.",
    },
    "window_op": {
        "tier": 0,
        "tier_name": "deterministic",
        "target_ttft_ms": 50,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 0,
        "description": "Window focus, snap, close, workspace switch via compositor socket.",
    },
    "shell_switch": {
        "tier": 0,
        "tier_name": "deterministic",
        "target_ttft_ms": 50,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 0,
        "description": "Switch OS shell tier (HomeOS / AitherOS / UprizeOS / FAIRIES).",
    },
    "actionbar_exact": {
        "tier": 0,
        "tier_name": "deterministic",
        "target_ttft_ms": 50,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 0,
        "description": "Exact Action Bar / launcher command dispatch with zero LLM round-trip.",
    },
    "swarm_micro": {
        "tier": 0,
        "tier_name": "microagent_swarm",
        "target_ttft_ms": 50,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 0,
        "description": "High-fanout zero-libc/WASM microagent swarm (awzeal-microsec :8240 / Swarm10K, $0 local-first).",
    },
    # Tier 1 (<300ms local omni / small model / edge worker)
    "edge_worker": {
        "tier": 1,
        "tier_name": "edge_worker",
        "target_ttft_ms": 150,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 256,
        "description": "Stateless edge/background worker offload (Cloudflare Edge Workers / local worker; zero cloud egress on HomeOS).",
    },
    "voice_turn": {
        "tier": 1,
        "tier_name": "local_fast_omni",
        "target_ttft_ms": 300,
        "needs_vision": False,
        "needs_audio": True,
        "enable_thinking": False,
        "max_tokens": 180,
        "description": "Interactive voice conversational turn (snappy spoken reply).",
    },
    "actionbar_intent": {
        "tier": 1,
        "tier_name": "local_fast_omni",
        "target_ttft_ms": 300,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 192,
        "description": "Action Bar natural-language intent classification & quick dispatch.",
    },
    "palette_ask": {
        "tier": 1,
        "tier_name": "local_fast_omni",
        "target_ttft_ms": 300,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 256,
        "description": "Universal Palette `?` quick question with active screen context.",
    },
    "ui_grounding": {
        "tier": 1,
        "tier_name": "local_fast_omni",
        "target_ttft_ms": 300,
        "needs_vision": True,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 64,
        "description": "Fast UI coordinate grounding (deduped when local vision is single-slot).",
    },
    "hearth_card": {
        "tier": 1,
        "tier_name": "local_fast_omni",
        "target_ttft_ms": 300,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 260,
        "description": "HomeOS family seed space card synthesis (strict local-only JSON).",
    },
    "a2ui_compact": {
        "tier": 1,
        "tier_name": "local_fast_omni",
        "target_ttft_ms": 300,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 320,
        "description": "Compact dynamic A2UI window synthesis / update.",
    },
    # Tier 2 (<2.5s local vision / mesh heavy reasoning)
    "computer_use_vision": {
        "tier": 2,
        "tier_name": "vision_and_mesh_heavy",
        "target_ttft_ms": 2500,
        "needs_vision": True,
        "needs_audio": False,
        "enable_thinking": False,
        "max_tokens": 280,
        "description": "Multimodal vision-action computer-use planning (`awdive`).",
    },
    "multi_step_agent": {
        "tier": 2,
        "tier_name": "vision_and_mesh_heavy",
        "target_ttft_ms": 2500,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": True,
        "max_tokens": 768,
        "description": "Multi-step agentic tool orchestration and verification.",
    },
    "code_edit": {
        "tier": 2,
        "tier_name": "vision_and_mesh_heavy",
        "target_ttft_ms": 2500,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": True,
        "max_tokens": 1024,
        "description": "Repository code synthesis, debugging, and patch review.",
    },
    "enterprise_reasoning": {
        "tier": 2,
        "tier_name": "vision_and_mesh_heavy",
        "target_ttft_ms": 2500,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": True,
        "max_tokens": 768,
        "description": "Enterprise CRM, WorkOS audit, and tenant workflow reasoning.",
    },
    "deep_research": {
        "tier": 2,
        "tier_name": "vision_and_mesh_heavy",
        "target_ttft_ms": 2500,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": True,
        "max_tokens": 1024,
        "description": "Multi-source sovereign search synthesis and long-context research.",
    },
    "cluster_ops": {
        "tier": 2,
        "tier_name": "vision_and_mesh_heavy",
        "target_ttft_ms": 2500,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": True,
        "max_tokens": 512,
        "description": "FAIRIES Dual-Plane Server/HPC cluster diagnostics & scheduling.",
    },
    # Tier 3 (explicitly policy-gated BYOK/cloud escalation)
    "frontier_escalation": {
        "tier": 3,
        "tier_name": "policy_gated_byok",
        "target_ttft_ms": 4000,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": True,
        "max_tokens": 2048,
        "description": "Policy-gated frontier cloud escalation when local/mesh tiers cannot satisfy.",
    },
    "explicit_cloud_byok": {
        "tier": 3,
        "tier_name": "policy_gated_byok",
        "target_ttft_ms": 4000,
        "needs_vision": False,
        "needs_audio": False,
        "enable_thinking": True,
        "max_tokens": 2048,
        "description": "Explicit user-selected BYOK cloud request (gated by OS tier & keyring).",
    },
}

TASK_CLASS_ALIASES: Dict[str, str] = {
    "instant_os": "os_control",
    "voice_instant": "voice_cmd_instant",
    "ui_ground": "ui_grounding",
    "quick_qa": "palette_ask",
    "chat": "palette_ask",
    "vision": "computer_use_vision",
    "computer_use": "computer_use_vision",
    "agent": "multi_step_agent",
    "code": "code_edit",
    "research": "deep_research",
    "hpc": "cluster_ops",
    "cloud": "explicit_cloud_byok",
    "microswarm": "swarm_micro",
    "microsec": "swarm_micro",
    "swarm": "swarm_micro",
    "swarm10k": "swarm_micro",
    "worker": "edge_worker",
    "workers": "edge_worker",
    "cf_worker": "edge_worker",
}

# ── Per-OS-Tier Locked Policy Defaults (Swarm #7 + #13) ──────────────────────

DEFAULT_OS_TIER_POLICIES: Dict[str, Dict[str, Any]] = {
    "hearth": {
        "os_tier": "hearth",
        "label": "HomeOS",
        "default_lane": "local_fast_safe",
        "routing_mode": "local_only",
        "max_tier_auto": 1,
        "allow_cloud_byok": False,
        "allow_mesh_burst": False,
        "allow_edge_workers": False,
        "allow_microagent_swarms": False,
        "vram_guard": "yield_to_media_cpu_4b",
        "privacy_guard": "strict_local_redacted",
        "audit_required": False,
        "max_tokens_cap": 260,
        "preferred_local_models": (
            "aithercore-14b-omni",
            "aithercore-8b-omni",
            "aitherbits-4b-v3-omni",
            "aithercore-3b-omni",
            "bonsai2-4b",
        ),
    },
    "aitheros": {
        "os_tier": "aitheros",
        "label": "AitherOS",
        "default_lane": "sovereign_operator",
        "routing_mode": "local_first",
        "max_tier_auto": 2,
        "allow_cloud_byok": "policy_opt_in",
        "allow_mesh_burst": True,
        "allow_edge_workers": True,
        "allow_microagent_swarms": True,
        "vram_guard": "12gb_aware_drain",
        "privacy_guard": "operator_scoped",
        "audit_required": False,
        "max_tokens_cap": 2048,
        "preferred_local_models": (
            "aithercore-14b-omni",
            "aitherzeal-35b-v2-128e",
            "aitherzeal-35b-5070",
            "aithercore-8b-omni",
            "aitherbits-4b-v3-omni",
        ),
    },
    "uprizeos": {
        "os_tier": "uprizeos",
        "label": "UprizeOS",
        "default_lane": "enterprise_policy",
        "routing_mode": "local_first",
        "max_tier_auto": 3,
        "allow_cloud_byok": "tenant_policy",
        "allow_mesh_burst": True,
        "allow_edge_workers": True,
        "allow_microagent_swarms": True,
        "vram_guard": "12gb_aware_drain",
        "privacy_guard": "tenant_audit_scoped",
        "audit_required": True,
        "max_tokens_cap": 2048,
        "preferred_local_models": (
            "aithercore-14b-omni",
            "aitherzeal-35b-v2-128e",
            "aitherzeal-35b-5070",
            "aithercore-8b-omni",
            "aitherbits-4b-v3-omni",
        ),
    },
    "fairies": {
        "os_tier": "fairies",
        "label": "FAIRIES",
        "default_lane": "cluster_hpc",
        "routing_mode": "local_first",
        "max_tier_auto": 2,
        "allow_cloud_byok": False,
        "allow_mesh_burst": True,
        "allow_edge_workers": True,
        "allow_microagent_swarms": True,
        "vram_guard": "cluster_scheduler",
        "privacy_guard": "cluster_ops_no_pii",
        "audit_required": True,
        "max_tokens_cap": 1024,
        "preferred_local_models": (
            "aithercore-14b-omni",
            "aitherzeal-35b-v2-128e",
            "aitherzeal-35b-5070",
            "aithercore-8b-omni",
            "aitherbits-4b-v3-omni",
        ),
    },
}

_VISION_MODEL_PRIORITY: Tuple[str, ...] = (
    "aithercore-14b-omni",
    "aitherzeal-35b-v2-128e",
    "aitherzeal-35b-5070",
    "aitherzeal-35b",
    "aithercore-8b-omni",
    "aitherbits-4b-v3-omni",
    "aitherbits-4b",
    "aithercore-3b-omni",
    "gemma4-12b",
    "aither-vision",
    "bonsai2.5-27b",
)

_HEAVY_MESH_MODEL_PRIORITY: Tuple[str, ...] = (
    "aitherzeal-35b-engineer-mixed",
    "aitherzeal-35b-engineer",
    "aitherzeal-35b-v3",
    "aitherzeal-35b",
    "aither-awzeal-pool",
    "aitherzeal-35b-5070",
    "aitherzeal-35b-v2-128e",
    "bonsai2.5-27b",
    "aither-orchestrator",
    "gemma4-12b",
    "aithercore-14b-omni",
)

_FAST_LOCAL_MODEL_PRIORITY: Tuple[str, ...] = (
    "aithercore-14b-omni",
    "aithercore-8b-omni",
    "aitherbits-4b-v3-omni",
    "aithercore-3b-omni",
    "aitherbits-4b",
    "aitherzeal-35b-v2-128e",
    "aitherzeal-35b-5070",
    "aitherzeal-35b",
    "bonsai2-4b",
)

_NON_CHAT_MODEL_RE = re.compile(r"(?:embed|whisper|tts|chatterbox|kokoro|sana|flux|image)", re.I)

# ── Thread-Safe Runtime State (Telemetry, EMA TTFT & Cooldowns) ──────────────

_STATE_LOCK = threading.RLock()
_TELEMETRY_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_OS_TIER_CACHE: Dict[str, Tuple[float, str]] = {}
_LANE_EMA_MS: Dict[Tuple[str, str], float] = {}
_LANE_COOLDOWN_UNTIL: Dict[Tuple[str, str], float] = {}


def reset_caches() -> None:
    """Clear in-process caches and EMA/cooldown state (used by unit tests)."""
    with _STATE_LOCK:
        _TELEMETRY_CACHE.clear()
        _OS_TIER_CACHE.clear()
        _LANE_EMA_MS.clear()
        _LANE_COOLDOWN_UNTIL.clear()


def _home_path(home: Optional[Any] = None) -> Path:
    if home:
        return Path(home).expanduser().resolve()
    env_home = os.environ.get("HOME", "").strip()
    return Path(env_home).expanduser().resolve() if env_home else Path.home().resolve()


def _is_isolated_home(home_dir: Path) -> bool:
    try:
        return home_dir.resolve() != Path.home().resolve()
    except Exception:
        return False


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _read_env_map(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        if not path.is_file():
            return out
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k:
                out[k] = v
    except Exception:
        pass
    return out


def normalize_os_tier(raw: Optional[str]) -> str:
    s = str(raw or "").strip().lower()
    if s in ("hearth", "homeos", "home", "hearth-family", "aither-hearth", "family", "seed"):
        return "hearth"
    if s in ("uprizeos", "uprize", "enterprise", "smb", "activity"):
        return "uprizeos"
    if s in ("fairies", "fairy", "hpc", "cluster", "server"):
        return "fairies"
    return "aitheros"


def normalize_task_class(raw: Optional[str]) -> str:
    s = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if s in TASK_CLASS_SPECS:
        return s
    if s in TASK_CLASS_ALIASES:
        return TASK_CLASS_ALIASES[s]
    return "actionbar_intent"


def _normalize_base_url(url: str) -> str:
    u = str(url or "").strip().rstrip("/")
    if not u:
        return ""
    for suffix in ("/v1/chat/completions", "/chat/completions"):
        if u.endswith(suffix):
            u = u[: -len(suffix)]
            break
    if u.endswith("/v1"):
        return u
    return f"{u}/v1"


def _strip_v1(url: str) -> str:
    u = str(url or "").strip().rstrip("/")
    for suffix in ("/v1/chat/completions", "/chat/completions", "/v1"):
        if u.endswith(suffix):
            u = u[: -len(suffix)]
    return u.rstrip("/")


def _chat_url_for(base_url: str) -> str:
    b = _normalize_base_url(base_url)
    return f"{b}/chat/completions" if b else ""


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").strip().lower()
    except Exception:
        return False
    return host in ("127.0.0.1", "localhost", "::1")


def _ssl_noverify() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _load_tier_profiles_file(home_dir: Path) -> Dict[str, Any]:
    candidates = [
        Path(__file__).resolve().parent.parent.parent / "packages" / "shell-contract" / "tier-profiles.json",
        home_dir / ".config" / "aither" / "tier-profiles.json",
        home_dir / ".config" / "awnix" / "tier-profiles.json",
    ]
    for cand in candidates:
        doc = _read_json(cand)
        if doc:
            return doc
    return {}


def resolve_os_tier(home: Optional[Any] = None, *, force: bool = False) -> str:
    """Read active OS tier from desktop.json (`~/.config/aither/desktop.json` / `~/.config/awnix/desktop.json`, fallback `:47936/status`)."""
    home_dir = _home_path(home)
    cache_key = str(home_dir)
    now = time.monotonic()
    with _STATE_LOCK:
        hit = _OS_TIER_CACHE.get(cache_key)
        if hit and not force and (now - hit[0]) < TELEMETRY_TTL_S:
            return hit[1]

    tier = ""
    # Check both canonical `~/.config/aither/desktop.json` and live `~/.config/awnix/desktop.json`
    # (picking newest mtime if both exist).
    candidates = [
        home_dir / ".config" / "aither" / "desktop.json",
        home_dir / ".config" / "awnix" / "desktop.json",
    ]
    existing = [p for p in candidates if p.is_file()]
    existing.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for cfg_path in existing:
        doc = _read_json(cfg_path)
        raw_shell = str(doc.get("ui_shell") or doc.get("ui_mode") or "").strip()
        if raw_shell:
            tier = normalize_os_tier(raw_shell)
            break

    if not tier and not _is_isolated_home(home_dir) and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            with urllib.request.urlopen("http://127.0.0.1:47936/status", timeout=DESKTOP_STATUS_TIMEOUT_S) as r:
                sdoc = json.loads(r.read().decode("utf-8", errors="replace"))
            if isinstance(sdoc, dict):
                s_shell = str(sdoc.get("ui_shell") or sdoc.get("preset") or "").strip()
                if s_shell:
                    tier = normalize_os_tier(s_shell)
        except Exception:
            pass

    if not tier:
        tier = "aitheros"

    with _STATE_LOCK:
        _OS_TIER_CACHE[cache_key] = (now, tier)
    return tier


def get_tier_policy(os_tier: Optional[str] = None, *, home: Optional[Any] = None) -> Dict[str, Any]:
    """Return effective model policy profile for `os_tier`, merging `tier-profiles.json` when present."""
    home_dir = _home_path(home)
    tier = normalize_os_tier(os_tier or resolve_os_tier(home_dir))
    base = dict(DEFAULT_OS_TIER_POLICIES.get(tier, DEFAULT_OS_TIER_POLICIES["aitheros"]))

    tp_doc = _load_tier_profiles_file(home_dir)
    tiers_map = tp_doc.get("tiers") if isinstance(tp_doc.get("tiers"), dict) else tp_doc
    if isinstance(tiers_map, dict) and isinstance(tiers_map.get(tier), dict):
        mp = tiers_map[tier].get("model_policy_profile")
        if isinstance(mp, dict):
            for k in (
                "default_lane",
                "max_tier_auto",
                "allow_cloud_byok",
                "allow_mesh_burst",
                "allow_edge_workers",
                "allow_microagent_swarms",
                "vram_guard",
                "routing_mode",
            ):
                if k in mp and mp[k] is not None:
                    base[k] = mp[k]
    return base


# ── EMA TTFT & Circuit-Breaker Cooldown ──────────────────────────────────────

def record_lane_result(
    url: str,
    model: str,
    latency_ms: float = 0.0,
    *,
    ok: bool = True,
    cooldown_s: float = LANE_COOLDOWN_S,
    now: Optional[float] = None,
    backend_id: Optional[str] = None,
    tier: Optional[int] = None,
    task_class: str = "",
    tokens_est: int = 0,
    cost_usd: float = 0.0,
    home: Optional[Any] = None,
    persist_usage: bool = False,
) -> Dict[str, Any]:
    """Record live TTFT/latency success or failure for a `(chat_url, model)` lane."""
    key = (_chat_url_for(url) or str(url or "").strip(), str(model or "").strip())
    ts = time.monotonic() if now is None else float(now)
    with _STATE_LOCK:
        if ok:
            lat = max(0.0, float(latency_ms))
            prev = _LANE_EMA_MS.get(key)
            ema = lat if prev is None else (LANE_EMA_ALPHA * lat + (1.0 - LANE_EMA_ALPHA) * prev)
            _LANE_EMA_MS[key] = round(ema, 1)
            _LANE_COOLDOWN_UNTIL.pop(key, None)
            res = {"ok": True, "ema_ms": _LANE_EMA_MS[key], "cooled": False}
        else:
            until = ts + max(1.0, float(cooldown_s))
            _LANE_COOLDOWN_UNTIL[key] = until
            res = {"ok": False, "ema_ms": _LANE_EMA_MS.get(key), "cooled": True, "cooldown_until": until}
    if persist_usage or backend_id or task_class or tokens_est > 0 or cost_usd > 0.0:
        eff_bid = str(backend_id or ("awzeal-local" if _is_loopback_url(url) else "mesh-peer")).strip()
        eff_tier = int(tier) if tier is not None else (
            int(TASK_CLASS_SPECS.get(normalize_task_class(task_class), {}).get("tier", 1))
            if task_class
            else (1 if _is_loopback_url(url) else 2)
        )
        record_usage(
            eff_bid,
            model,
            tier=eff_tier,
            task_class=task_class,
            tokens_est=tokens_est,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            ok=ok,
            home=home,
            persist=True,
        )
    return res


# ── Rolling Usage & Quota Telemetry (0600 XDG_STATE_HOME) ────────────────────

def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _usage_file_path(home: Optional[Any] = None) -> Path:
    if home is not None:
        return _home_path(home) / ".local" / "state" / "awnix" / "model-usage.json"
    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    if xdg_state:
        return Path(xdg_state).expanduser() / "awnix" / "model-usage.json"
    return _home_path(None) / ".local" / "state" / "awnix" / "model-usage.json"


def _empty_usage_bucket() -> Dict[str, Any]:
    return {
        "requests": 0,
        "errors": 0,
        "tokens_est": 0,
        "cost_usd": 0.0,
        "total_ms": 0.0,
        "avg_ms": 0.0,
        "microswarm_runs": 0,
        "worker_offloads": 0,
        "last_model": "",
        "last_ts": "",
    }


def _empty_usage_doc() -> Dict[str, Any]:
    return {
        "schema": USAGE_SCHEMA_ID,
        "totals": {
            "requests": 0,
            "errors": 0,
            "tokens_est": 0,
            "cost_usd": 0.0,
            "total_ms": 0.0,
            "avg_ms": 0.0,
            "microswarm_runs": 0,
            "worker_offloads": 0,
            "local_requests": 0,
            "cloud_requests": 0,
            "sovereign_pct": 100.0,
        },
        "by_tier": {str(t): _empty_usage_bucket() for t in (0, 1, 2, 3)},
        "by_lane": {},
        "updated_at": "",
    }


def _atomic_write_json_0600(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(data, indent=2, sort_keys=False) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, str(path))
        try:
            os.chmod(str(path), 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _update_bucket(
    bucket: Dict[str, Any],
    *,
    model: str,
    tokens_est: int,
    cost_usd: float,
    latency_ms: float,
    ok: bool,
    is_microswarm: bool,
    is_worker: bool,
    now_iso: str,
) -> None:
    bucket["requests"] = int(bucket.get("requests") or 0) + 1
    if not ok:
        bucket["errors"] = int(bucket.get("errors") or 0) + 1
    bucket["tokens_est"] = int(bucket.get("tokens_est") or 0) + max(0, int(tokens_est or 0))
    bucket["cost_usd"] = round(float(bucket.get("cost_usd") or 0.0) + max(0.0, float(cost_usd or 0.0)), 6)
    tot_ms = float(bucket.get("total_ms") or 0.0) + max(0.0, float(latency_ms or 0.0))
    bucket["total_ms"] = round(tot_ms, 2)
    bucket["avg_ms"] = round(tot_ms / max(1, bucket["requests"]), 1)
    if is_microswarm:
        bucket["microswarm_runs"] = int(bucket.get("microswarm_runs") or 0) + 1
    if is_worker:
        bucket["worker_offloads"] = int(bucket.get("worker_offloads") or 0) + 1
    if model:
        bucket["last_model"] = str(model)[:120]
    bucket["last_ts"] = now_iso


def record_usage(
    backend_id: str,
    model: str = "",
    *,
    tier: int = 1,
    task_class: str = "",
    tokens_est: int = 0,
    cost_usd: float = 0.0,
    latency_ms: float = 0.0,
    ok: bool = True,
    cloud_egress: Optional[bool] = None,
    home: Optional[Any] = None,
    persist: bool = True,
) -> Dict[str, Any]:
    """Record a single model/worker/microswarm request into rolling usage telemetry (0600)."""
    bid = str(backend_id or "awzeal-local").strip().lower() or "awzeal-local"
    norm_tc = normalize_task_class(task_class) if task_class else ""
    tier_key = str(max(0, min(3, int(tier))))
    is_microswarm = norm_tc == "swarm_micro" or bid in ("microagent-swarm", "awzeal-microsec")
    is_worker = norm_tc == "edge_worker" or bid in ("edge-worker", "local-worker")
    is_cloud = (
        bool(cloud_egress)
        if cloud_egress is not None
        else (int(tier_key) == 3 or float(cost_usd or 0.0) > 0.0)
    )
    now_iso = _utc_now_iso()
    upath = _usage_file_path(home)

    with _STATE_LOCK:
        doc = _read_json(upath)
        if not doc or doc.get("schema") != USAGE_SCHEMA_ID:
            doc = _empty_usage_doc()
        totals = doc.setdefault("totals", _empty_usage_doc()["totals"])
        by_tier = doc.setdefault("by_tier", {str(t): _empty_usage_bucket() for t in (0, 1, 2, 3)})
        by_lane = doc.setdefault("by_lane", {})

        _update_bucket(
            totals,
            model=model,
            tokens_est=tokens_est,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            ok=ok,
            is_microswarm=is_microswarm,
            is_worker=is_worker,
            now_iso=now_iso,
        )
        if is_cloud:
            totals["cloud_requests"] = int(totals.get("cloud_requests") or 0) + 1
        else:
            totals["local_requests"] = int(totals.get("local_requests") or 0) + 1
        total_req = max(1, int(totals.get("requests") or 1))
        totals["sovereign_pct"] = round(100.0 * int(totals.get("local_requests") or 0) / total_req, 1)

        t_bucket = by_tier.setdefault(tier_key, _empty_usage_bucket())
        _update_bucket(
            t_bucket,
            model=model,
            tokens_est=tokens_est,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            ok=ok,
            is_microswarm=is_microswarm,
            is_worker=is_worker,
            now_iso=now_iso,
        )

        l_bucket = by_lane.setdefault(bid, _empty_usage_bucket())
        _update_bucket(
            l_bucket,
            model=model,
            tokens_est=tokens_est,
            cost_usd=cost_usd,
            latency_ms=latency_ms,
            ok=ok,
            is_microswarm=is_microswarm,
            is_worker=is_worker,
            now_iso=now_iso,
        )
        doc["updated_at"] = now_iso
        if persist:
            try:
                _atomic_write_json_0600(upath, doc)
            except Exception:
                pass
    return get_usage_summary(home=home)


def get_usage_summary(home: Optional[Any] = None) -> Dict[str, Any]:
    """Return rolling usage, quota, worker offload & microswarm telemetry summary."""
    upath = _usage_file_path(home)
    with _STATE_LOCK:
        doc = _read_json(upath)
    if not doc or doc.get("schema") != USAGE_SCHEMA_ID:
        doc = _empty_usage_doc()
    totals = dict(doc.get("totals") or _empty_usage_doc()["totals"])
    totals.pop("total_ms", None)
    by_tier_out: Dict[str, Any] = {}
    for tk, tb in (doc.get("by_tier") or {}).items():
        if isinstance(tb, dict):
            row = dict(tb)
            row.pop("total_ms", None)
            by_tier_out[str(tk)] = row
    by_lane_out: Dict[str, Any] = {}
    for lk, lb in (doc.get("by_lane") or {}).items():
        if isinstance(lb, dict):
            row = dict(lb)
            row.pop("total_ms", None)
            by_lane_out[str(lk)] = row
    return {
        "ok": True,
        "schema": USAGE_SCHEMA_ID,
        "usage_path": str(upath),
        "totals": totals,
        "by_tier": by_tier_out,
        "by_lane": by_lane_out,
        "updated_at": str(doc.get("updated_at") or ""),
    }


def _is_lane_cooled(url: str, model: str, *, now: Optional[float] = None) -> bool:
    key = (_chat_url_for(url) or str(url or "").strip(), str(model or "").strip())
    ts = time.monotonic() if now is None else float(now)
    with _STATE_LOCK:
        until = _LANE_COOLDOWN_UNTIL.get(key, 0.0)
        if until <= ts:
            _LANE_COOLDOWN_UNTIL.pop(key, None)
            return False
        return True


def _get_lane_ema(url: str, model: str) -> Optional[float]:
    key = (_chat_url_for(url) or str(url or "").strip(), str(model or "").strip())
    with _STATE_LOCK:
        return _LANE_EMA_MS.get(key)


# ── Live Local & Mesh Endpoint Probing (Zero Hardcoded Private IPs) ──────────

def _http_get_json(url: str, timeout_s: float) -> Tuple[Optional[Dict[str, Any]], float, Optional[str]]:
    t0 = time.monotonic()
    req = urllib.request.Request(
        url,
        method="GET",
        headers={"Accept": "application/json", "User-Agent": "awnix-model-router/1.0"},
    )
    ctx = _ssl_noverify() if url.startswith("https://") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout_s, context=ctx) as resp:
            raw = resp.read(262144)
            lat = round((time.monotonic() - t0) * 1000.0, 1)
            data = json.loads(raw.decode("utf-8", errors="replace") or "{}")
            return (data if isinstance(data, dict) else {"data": data}), lat, None
    except Exception as exc:
        lat = round((time.monotonic() - t0) * 1000.0, 1)
        return None, lat, str(exc)[:140]


def _extract_models(doc: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(doc, dict):
        return []
    rows = doc.get("data")
    if not isinstance(rows, list):
        rows = doc.get("models") if isinstance(doc.get("models"), list) else []
    out: List[str] = []
    seen: Set[str] = set()
    for row in rows:
        mid = ""
        if isinstance(row, dict):
            avail = (row.get("aither") or {}).get("available") if isinstance(row.get("aither"), dict) else None
            if avail is False:
                continue
            mid = str(row.get("id") or row.get("name") or "").strip()
        elif isinstance(row, str):
            mid = row.strip()
        if not mid or mid in seen or is_blocked_provider(mid):
            continue
        seen.add(mid)
        out.append(mid)
    return out


def _probe_single_lane(
    lane_id: str,
    base_url: str,
    *,
    kind: str = "local",
    label: str = "",
    timeout_s: float = PEER_PROBE_TIMEOUT_S,
) -> Dict[str, Any]:
    root = _strip_v1(base_url)
    norm_v1 = _normalize_base_url(base_url)
    health_doc, h_lat, h_err = _http_get_json(f"{root}/health", timeout_s=timeout_s)
    models_doc, m_lat, m_err = _http_get_json(f"{norm_v1}/models", timeout_s=timeout_s)

    models = _extract_models(models_doc)
    model_from_health = str((health_doc or {}).get("model") or "").strip()
    if model_from_health and not is_blocked_provider(model_from_health) and model_from_health not in models:
        models.insert(0, model_from_health)

    reachable = bool(health_doc is not None or models)
    gpu = (health_doc or {}).get("gpu") if isinstance((health_doc or {}).get("gpu"), dict) else {}
    vram_used = float(gpu.get("vram_used_mb") or 0.0) if gpu else 0.0
    vram_free = float(gpu.get("vram_free_mb") or 0.0) if gpu else 0.0
    vram_total = float(gpu.get("vram_total_mb") or 0.0) if gpu else 0.0

    ef = ((health_doc or {}).get("scheduler") or {}).get("engine_features") if isinstance((health_doc or {}).get("scheduler"), dict) else {}
    ef = ef if isinstance(ef, dict) else {}
    has_vision = bool(
        (health_doc or {}).get("vision")
        or (health_doc or {}).get("mmproj")
        or (health_doc or {}).get("mmproj_ready")
        or (health_doc or {}).get("mmproj_is_pixtral")
        or ef.get("vision_ready")
        or any(any(tok in m.lower() for tok in ("omni", "vision", "gemma4", "35b")) for m in models)
    )
    has_audio = bool(
        (health_doc or {}).get("audio_ready")
        or (health_doc or {}).get("audio")
        or ef.get("audio_ready")
    )

    n_slots = int((health_doc or {}).get("n_slots") or (health_doc or {}).get("vllm_slots_available") or (1 if reachable else 0))
    active_slots = int((health_doc or {}).get("active_slots") or (health_doc or {}).get("queue_depth") or 0)
    engine = str((health_doc or {}).get("engine") or (health_doc or {}).get("service") or "").strip()
    kv_backend = str(((health_doc or {}).get("aitherkvcache") or {}).get("backend") or "").strip().lower()
    is_cpu = bool(kv_backend == "cpu" or engine.lower() == "awzeal-bonsai-c")

    primary_model = ""
    for m in models:
        if m.lower() != "default" and not _NON_CHAT_MODEL_RE.search(m):
            primary_model = m
            break
    if not primary_model and models:
        primary_model = models[0]

    return {
        "id": lane_id,
        "label": label or lane_id,
        "kind": kind,
        "base_url": norm_v1,
        "chat_url": f"{norm_v1}/chat/completions",
        "reachable": reachable,
        "latency_ms": h_lat if health_doc is not None else (m_lat if models else None),
        "model": primary_model,
        "models": models,
        "vision": has_vision,
        "audio": has_audio,
        "n_slots": n_slots,
        "active_slots": active_slots,
        "slot_saturated": bool(n_slots > 0 and active_slots >= n_slots),
        "vram_used_mb": round(vram_used, 1) if vram_total > 0 else None,
        "vram_free_mb": round(vram_free, 1) if vram_total > 0 else None,
        "vram_total_mb": round(vram_total, 1) if vram_total > 0 else None,
        "vram_pressure": bool(vram_total > 0 and vram_free < VRAM_FLOOR_MIB),
        "last_single_tps": float((health_doc or {}).get("last_single_tps") or 0.0),
        "engine": engine,
        "is_cpu": is_cpu,
        "error": None if reachable else (h_err or m_err or "unreachable"),
    }


def _discover_mesh_lane_specs(home_dir: Path) -> List[Tuple[str, str, str]]:
    """Discover non-loopback AitherMesh LLM candidate `(lane_id, base_url, label)` tuples from local configs."""
    aither_dir = home_dir / ".aither"
    cfg = _read_json(aither_dir / "config.json")
    fleet = _read_json(aither_dir / "fleet_nodes.json")
    mesh_json = _read_json(aither_dir / "mesh.json")
    mesh_env = _read_env_map(home_dir / ".config" / "awnix" / "mesh.env")
    backends_cfg = _read_json(aither_dir / "backends.json")

    raw_candidates: List[Tuple[str, str]] = []

    # 1. Explicit failover URLs in ~/.aither/config.json
    for u in (cfg.get("failover_inference_urls") or []):
        if isinstance(u, str) and u.strip():
            raw_candidates.append((u.strip(), "AitherMesh Failover Peer"))

    for key in ("peer_inference_url", "mesh_inference_url"):
        u = cfg.get(key)
        if isinstance(u, str) and u.strip():
            raw_candidates.append((u.strip(), f"AitherMesh ({key})"))

    # 2. Fleet nodes (~/.aither/fleet_nodes.json) -> derive inference ports (:10000, :8001, :8150, :8124)
    for node in (fleet.get("nodes") or []):
        if not isinstance(node, dict):
            continue
        nid = str(node.get("id") or "").strip().lower()
        nlabel = str(node.get("label") or nid or "Mesh Peer").strip()
        nurl = str(node.get("url") or "").strip()
        if not nurl:
            continue
        parsed = urllib.parse.urlparse(nurl)
        host = (parsed.hostname or "").strip()
        if not host or host in ("127.0.0.1", "localhost", "::1"):
            continue
        port = parsed.port
        if port == 10000:
            raw_candidates.append((f"http://{host}:10000/v1", f"{nlabel} (:10000)"))
        elif "wsl" in nid or "5090" in nid:
            raw_candidates.append((f"https://{host}:8001/v1", f"{nlabel} Genesis/vLLM (:8001)"))
            raw_candidates.append((f"https://{host}:8150/v1", f"{nlabel} MicroScheduler (:8150)"))
        elif "spark" in nid or "dgx" in nid:
            raw_candidates.append((f"http://{host}:8124/v1", f"{nlabel} Engineer (:8124)"))

    # 3. ~/.config/awnix/mesh.env & ~/.aither/mesh.json (AWNIX_5090_HOST / AWNIX_SPARK_HOST)
    host_5090 = (
        os.environ.get("AWNIX_5090_HOST", "").strip()
        or mesh_env.get("AWNIX_5090_HOST", "").strip()
        or str(mesh_json.get("gpu_host") or "").strip()
    )
    if host_5090 and host_5090 not in ("127.0.0.1", "localhost"):
        raw_candidates.append((f"https://{host_5090}:8001/v1", f"Mesh 5090 Genesis ({host_5090}:8001)"))
        raw_candidates.append((f"https://{host_5090}:8150/v1", f"Mesh 5090 Router ({host_5090}:8150)"))

    host_spark = (
        os.environ.get("AWNIX_SPARK_HOST", "").strip()
        or mesh_env.get("AWNIX_SPARK_HOST", "").strip()
        or str(mesh_json.get("spark_host") or "").strip()
    )
    if host_spark and host_spark not in ("127.0.0.1", "localhost"):
        raw_candidates.append((f"http://{host_spark}:8124/v1", f"Mesh Spark ({host_spark}:8124)"))

    # 4. Custom mesh entries from ~/.aither/backends.json
    for cid, rec in (backends_cfg.get("custom") or {}).items():
        if isinstance(rec, dict) and str(rec.get("kind") or "").lower() == "mesh":
            u = str(rec.get("base_url") or "").strip()
            if u:
                raw_candidates.append((u, str(rec.get("label") or cid)))

    out: List[Tuple[str, str, str]] = []
    seen_urls: Set[str] = set()
    for raw_u, lbl in raw_candidates:
        norm = _normalize_base_url(raw_u)
        if not norm or _is_loopback_url(norm) or norm in seen_urls or is_blocked_provider(norm):
            continue
        seen_urls.add(norm)
        parsed = urllib.parse.urlparse(norm)
        host = (parsed.hostname or "peer").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        slug = re.sub(r"[^a-z0-9]+", "-", f"mesh-{host}-{port}").strip("-")[:60]
        out.append((slug, norm, lbl))
    return out


def _read_gpu_lease_active(home_dir: Path) -> Tuple[bool, str]:
    aither_dir = home_dir / ".aither"
    for fname in ("awzeal-gpu-lease.json", "media-hub-gpu-lease.json"):
        doc = _read_json(aither_dir / fname)
        if str(doc.get("state") or "").strip().lower() == "active":
            return True, fname
    return False, ""


def get_live_telemetry(
    home: Optional[Any] = None,
    *,
    force: bool = False,
    probe_mesh: bool = True,
    probe_fn: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Return cached (5s TTL) local GPU/VRAM/slot + mesh lane health telemetry."""
    home_dir = _home_path(home)
    cache_key = f"{home_dir}:{'mesh' if probe_mesh else 'local'}"
    now = time.monotonic()
    if probe_fn is None:
        with _STATE_LOCK:
            hit = _TELEMETRY_CACHE.get(cache_key)
            if hit and not force and (now - hit[0]) < TELEMETRY_TTL_S:
                return dict(hit[1])

    prober = probe_fn or _probe_single_lane
    local_port = int(os.environ.get("AWNIX_MODEL_PORT", str(LOCAL_DEFAULT_PORT)) or str(LOCAL_DEFAULT_PORT))
    local_url = f"http://127.0.0.1:{local_port}/v1"
    router_url = "http://127.0.0.1:8150/v1"
    gpu_leased, lease_src = _read_gpu_lease_active(home_dir)

    mesh_specs = _discover_mesh_lane_specs(home_dir) if probe_mesh else []

    lanes: Dict[str, Dict[str, Any]] = {}
    isolated = _is_isolated_home(home_dir) and probe_fn is None

    if isolated:
        # Hermetic temp-HOME tests never leak live host sockets unless probe_fn is injected.
        lanes["awzeal-local"] = {
            "id": "awzeal-local",
            "label": "AitherZeal Local (:10000)",
            "kind": "local",
            "base_url": local_url,
            "chat_url": f"{local_url}/chat/completions",
            "reachable": False,
            "latency_ms": None,
            "model": "",
            "models": [],
            "vision": False,
            "audio": False,
            "n_slots": 0,
            "active_slots": 0,
            "slot_saturated": False,
            "vram_used_mb": None,
            "vram_free_mb": None,
            "vram_total_mb": None,
            "vram_pressure": False,
            "last_single_tps": 0.0,
            "engine": "",
            "is_cpu": False,
            "error": "isolated_home_no_probe",
        }
    else:
        tasks: List[Tuple[str, str, str, str, float]] = [
            ("awzeal-local", local_url, "local", f"AitherZeal Local (:{local_port})", LOCAL_PROBE_TIMEOUT_S),
            ("aither-router", router_url, "local", "Local Standby Fusion Router (:8150)", 0.25),
        ]
        for mid, murl, mlbl in mesh_specs[:6]:
            tasks.append((mid, murl, "mesh", mlbl, PEER_PROBE_TIMEOUT_S))

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(2, len(tasks)))) as pool:
            futs = {
                pool.submit(prober, lid, url, kind=kind, label=lbl, timeout_s=tout): lid
                for lid, url, kind, lbl, tout in tasks
            }
            for fut in concurrent.futures.as_completed(futs, timeout=PEER_PROBE_TIMEOUT_S + 0.6):
                lid = futs[fut]
                try:
                    lanes[lid] = fut.result()
                except Exception as exc:
                    lanes[lid] = {
                        "id": lid,
                        "reachable": False,
                        "models": [],
                        "error": str(exc)[:120],
                    }

    local_lane = lanes.get("awzeal-local") or {}
    snap: Dict[str, Any] = {
        "ts": time.time(),
        "gpu_leased": gpu_leased,
        "gpu_lease_source": lease_src,
        "vram_used_mb": local_lane.get("vram_used_mb"),
        "vram_free_mb": local_lane.get("vram_free_mb"),
        "vram_total_mb": local_lane.get("vram_total_mb"),
        "vram_pressure": bool(local_lane.get("vram_pressure") or gpu_leased),
        "local_slots_active": int(local_lane.get("active_slots") or 0),
        "local_slots_total": int(local_lane.get("n_slots") or 0),
        "local_slot_saturated": bool(local_lane.get("slot_saturated")),
        "local_vision_ready": bool(local_lane.get("vision")),
        "local_audio_ready": bool(local_lane.get("audio")),
        "local_model": str(local_lane.get("model") or ""),
        "lanes": lanes,
    }
    if probe_fn is None:
        with _STATE_LOCK:
            _TELEMETRY_CACHE[cache_key] = (now, dict(snap))
    return snap


# ── Model Selection Core ─────────────────────────────────────────────────────

def _pick_model_from_list(
    models: Sequence[str],
    preferred: Sequence[str],
    *,
    require_vision: bool = False,
) -> str:
    clean = [m for m in models if m and not is_blocked_provider(m) and not _NON_CHAT_MODEL_RE.search(m)]
    if not clean:
        return ""
    by_lower = {m.lower(): m for m in clean}
    for pref in preferred:
        pl = pref.lower()
        if pl in by_lower:
            return by_lower[pl]
    if require_vision:
        for m in clean:
            ml = m.lower()
            if any(tok in ml for tok in ("omni", "vision", "gemma4", "35b", "27b")):
                return m
    for m in clean:
        if m.lower() != "default":
            return m
    return clean[0]


def _load_configured_byok(
    home_dir: Path,
    *,
    secret_lister: Optional[Callable[[], Set[str]]] = None,
) -> List[Dict[str, Any]]:
    """Inspect configured non-blocked BYOK/cloud backends from `~/.aither/backends.json` + env/keyring."""
    bcfg = _read_json(home_dir / ".aither" / "backends.json")
    acfg = _read_json(home_dir / ".aither" / "config.json")
    pk_doc = _read_json(home_dir / ".aither" / "provider_keys.json")

    stored_names: Set[str] = set()
    if secret_lister is not None:
        try:
            stored_names = set(secret_lister() or set())
        except Exception:
            stored_names = set()
    else:
        for k in ("DEEPSEEK_API_KEY", "GEMINI_API_KEY", "PROTON_LUMO_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "AITHERIUM_API_KEY"):
            if os.environ.get(k, "").strip():
                stored_names.add(k)
        if isinstance(pk_doc, dict):
            for pk in pk_doc.keys():
                if not is_blocked_provider(pk):
                    stored_names.add(f"{str(pk).upper()}_API_KEY")

    defaults = [
        ("deepseek", "DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat", "DEEPSEEK_API_KEY"),
        ("proton-lumo", "Proton Lumo", "https://lumo-api.proton.me/v1", "lumo-standard", "PROTON_LUMO_API_KEY"),
        ("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash", "GEMINI_API_KEY"),
        ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "openrouter/auto", "OPENROUTER_API_KEY"),
        ("openai", "OpenAI", "https://api.openai.com/v1", "gpt-4o-mini", "OPENAI_API_KEY"),
        ("aitherium-cloud", "Aitherium Cloud", str(acfg.get("gateway_inference_url") or "https://mcp.aitherium.com/v1"), "aitherzeal-35b", "AITHERIUM_API_KEY"),
    ]
    overrides = bcfg.get("overrides") if isinstance(bcfg.get("overrides"), dict) else {}
    out: List[Dict[str, Any]] = []
    for bid, lbl, burl, dmodel, skey in defaults:
        if is_blocked_provider(bid) or is_blocked_provider(burl):
            continue
        ov = overrides.get(bid) if isinstance(overrides.get(bid), dict) else {}
        if ov.get("enabled") is False:
            continue
        eff_url = _normalize_base_url(str(ov.get("base_url") or burl))
        eff_model = str(ov.get("model") or dmodel).strip()
        if is_blocked_provider(eff_url) or is_blocked_provider(eff_model):
            continue
        key_ready = skey in stored_names or (
            bid == "aitherium-cloud" and bool(acfg.get("token") or acfg.get("access_token"))
        )
        out.append({
            "id": bid,
            "label": lbl,
            "base_url": eff_url,
            "chat_url": f"{eff_url}/chat/completions",
            "model": eff_model,
            "secret_key_name": skey,
            "key_configured": key_ready,
        })
    return out


def select_route(
    task_class: str = "actionbar_intent",
    *,
    os_tier: Optional[str] = None,
    needs_vision: Optional[bool] = None,
    needs_audio: Optional[bool] = None,
    token_estimate: int = 0,
    routing_mode: Optional[str] = None,
    allow_cloud_override: bool = False,
    explicit_backend_id: Optional[str] = None,
    explicit_model: Optional[str] = None,
    home: Optional[Any] = None,
    probe: bool = False,
    telemetry: Optional[Dict[str, Any]] = None,
    secret_lister: Optional[Callable[[], Set[str]]] = None,
) -> Dict[str, Any]:
    """Select the optimal sovereign-first route for `task_class` under active OS-tier & VRAM policy."""
    t_start = time.monotonic()
    home_dir = _home_path(home)
    norm_task = normalize_task_class(task_class)
    spec = TASK_CLASS_SPECS[norm_task]
    tier_id = normalize_os_tier(os_tier or resolve_os_tier(home_dir))
    tier_policy = get_tier_policy(tier_id, home=home_dir)

    bcfg = _read_json(home_dir / ".aither" / "backends.json")
    env_vals = _read_env_map(home_dir / ".aither" / "awsh-llm-resolved.env")
    posture_doc = _read_json(home_dir / ".aither" / "model-posture.json")

    # Permanent blocklist gate (Anthropic / Claude)
    for check_val in (explicit_backend_id, explicit_model):
        if check_val and is_blocked_provider(check_val):
            return {
                "ok": False,
                "blocked": True,
                "error": "provider_permanently_blocked_by_mesh_policy",
                "message": f"Provider/model '{check_val}' is permanently blocked by AitherMesh policy (Anthropic/Claude prohibited).",
                "schema": SCHEMA_ID,
                "task_class": norm_task,
                "tier": spec["tier"],
                "tier_name": spec["tier_name"],
                "os_tier": tier_id,
                "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
            }

    # Resolve effective routing mode: explicit arg > backends.json > env > OS-tier default
    eff_mode = (
        str(routing_mode or "").strip().lower()
        or str(bcfg.get("routing_mode") or "").strip().lower()
        or str(env_vals.get("AITHER_ROUTING_MODE") or "").strip().lower()
        or ("local_only" if str(env_vals.get("AITHER_OFFLINE") or "").strip() == "1" else "")
        or str(tier_policy.get("routing_mode") or "local_first")
    )
    if eff_mode not in ("local_only", "local_first", "hybrid_fusion", "cloud_primary"):
        eff_mode = str(tier_policy.get("routing_mode") or "local_first")

    # HomeOS enforces local_only unless user explicitly opted into another mode in backends.json/arg
    if tier_id == "hearth" and not routing_mode and not bcfg.get("routing_mode"):
        eff_mode = "local_only"

    req_vision = spec["needs_vision"] if needs_vision is None else bool(needs_vision)
    req_audio = spec["needs_audio"] if needs_audio is None else bool(needs_audio)

    # ── Tier 0: Microagent Swarm (`swarm_micro`, $0 local zero-libc/WASM) ────
    if norm_task == "swarm_micro" and not explicit_backend_id and not explicit_model:
        swarm_url = str(
            os.environ.get("AWZEAL_MICROSEC_URL")
            or bcfg.get("microswarm_url")
            or f"http://127.0.0.1:{LOCAL_MICROSWARM_DEFAULT_PORT}"
        ).strip().rstrip("/")
        if is_blocked_provider(swarm_url):
            swarm_url = f"http://127.0.0.1:{LOCAL_MICROSWARM_DEFAULT_PORT}"
        if (tier_id == "hearth" or eff_mode == "local_only") and not _is_loopback_url(swarm_url):
            swarm_url = f"http://127.0.0.1:{LOCAL_MICROSWARM_DEFAULT_PORT}"
        return {
            "ok": True,
            "blocked": False,
            "schema": SCHEMA_ID,
            "task_class": norm_task,
            "tier": 0,
            "tier_name": "microagent_swarm",
            "target_ttft_ms": 50,
            "os_tier": tier_id,
            "routing_mode": eff_mode,
            "backend_id": "microagent-swarm",
            "base_url": swarm_url,
            "chat_url": f"{swarm_url}/v1/swarm/run",
            "model": "awzeal-microsec-swarm10k",
            "fallback_chain": [
                {"backend_id": "awzeal-local", "tier": 1, "reason": "escalate_on_microswarm_miss"}
            ],
            "cost_badge": "$0 MicroSwarm",
            "cloud_egress": False,
            "privacy_guard": tier_policy["privacy_guard"],
            "audit_required": bool(tier_policy.get("audit_required")),
            "max_tokens": 0,
            "enable_thinking": False,
            "cache_prompt": False,
            "skip_redundant_grounder": True,
            "vram": {"used_mb": None, "free_mb": None, "total_mb": None, "pressure": False, "gpu_leased": False},
            "slots": {"active": 0, "total": 0, "saturated": False},
            "capabilities": {"vision": False, "audio": False, "wasm_microswarm": True},
            "ema_ms": _get_lane_ema(f"{swarm_url}/v1/swarm/run", "awzeal-microsec-swarm10k") or 12.0,
            "fallback_reason": "",
            "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
        }

    # ── Tier 1: Edge / Background Worker (`edge_worker`, zero cloud egress on HomeOS)
    if norm_task == "edge_worker" and not explicit_backend_id and not explicit_model:
        raw_worker = str(
            os.environ.get("AITHER_EDGE_WORKER_URL")
            or os.environ.get("CLOUDFLARE_WORKER_URL")
            or bcfg.get("edge_worker_url")
            or ""
        ).strip().rstrip("/")
        if raw_worker and is_blocked_provider(raw_worker):
            return {
                "ok": False,
                "blocked": True,
                "error": "provider_permanently_blocked_by_mesh_policy",
                "message": "Configured edge_worker_url targets a permanently blocked provider (Anthropic/Claude).",
                "schema": SCHEMA_ID,
                "task_class": norm_task,
                "tier": 1,
                "tier_name": "edge_worker",
                "os_tier": tier_id,
                "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
            }
        worker_is_remote = bool(raw_worker and not _is_loopback_url(raw_worker))
        allow_remote_worker = (
            worker_is_remote
            and tier_id != "hearth"
            and eff_mode != "local_only"
        )
        local_worker_url = f"http://127.0.0.1:{LOCAL_DEFAULT_PORT}/v1"
        if allow_remote_worker:
            return {
                "ok": True,
                "blocked": False,
                "schema": SCHEMA_ID,
                "task_class": norm_task,
                "tier": 1,
                "tier_name": "edge_worker",
                "target_ttft_ms": 150,
                "os_tier": tier_id,
                "routing_mode": eff_mode,
                "backend_id": "edge-worker",
                "base_url": raw_worker,
                "chat_url": raw_worker,
                "model": "cloudflare-edge-worker",
                "fallback_chain": [
                    {"backend_id": "awzeal-local", "base_url": local_worker_url, "tier": 1, "reason": "local_worker_fallback"}
                ],
                "cost_badge": "$0 Edge Worker",
                "cloud_egress": True,
                "privacy_guard": tier_policy["privacy_guard"],
                "audit_required": bool(tier_policy.get("audit_required")),
                "max_tokens": min(256, int(tier_policy.get("max_tokens_cap") or 256)),
                "enable_thinking": False,
                "cache_prompt": False,
                "skip_redundant_grounder": True,
                "vram": {"used_mb": None, "free_mb": None, "total_mb": None, "pressure": False, "gpu_leased": False},
                "slots": {"active": 0, "total": 0, "saturated": False},
                "capabilities": {"vision": False, "audio": False, "edge_worker": True},
                "ema_ms": _get_lane_ema(raw_worker, "cloudflare-edge-worker") or 65.0,
                "fallback_reason": "",
                "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
            }
        fb_why = "homeos_no_cloud_worker_egress" if (worker_is_remote and tier_id == "hearth") else (
            "local_only_worker_lock" if worker_is_remote else ""
        )
        eff_local_url = raw_worker if (raw_worker and _is_loopback_url(raw_worker)) else local_worker_url
        return {
            "ok": True,
            "blocked": False,
            "schema": SCHEMA_ID,
            "task_class": norm_task,
            "tier": 1,
            "tier_name": "edge_worker",
            "target_ttft_ms": 150,
            "os_tier": tier_id,
            "routing_mode": eff_mode,
            "backend_id": "local-worker",
            "base_url": eff_local_url,
            "chat_url": _chat_url_for(eff_local_url),
            "model": str(posture_doc.get("model_id") or env_vals.get("AITHER_LLM_MODEL") or "aithercore-14b-omni"),
            "fallback_chain": [
                {"backend_id": "microagent-swarm", "base_url": f"http://127.0.0.1:{LOCAL_MICROSWARM_DEFAULT_PORT}", "tier": 0, "reason": "local_microswarm_fallback"}
            ],
            "cost_badge": "$0 Local Worker",
            "cloud_egress": False,
            "privacy_guard": tier_policy["privacy_guard"],
            "audit_required": bool(tier_policy.get("audit_required")),
            "max_tokens": min(256, int(tier_policy.get("max_tokens_cap") or 256)),
            "enable_thinking": False,
            "cache_prompt": False,
            "skip_redundant_grounder": True,
            "vram": {"used_mb": None, "free_mb": None, "total_mb": None, "pressure": False, "gpu_leased": False},
            "slots": {"active": 0, "total": 0, "saturated": False},
            "capabilities": {"vision": False, "audio": False, "edge_worker": False},
            "ema_ms": 45.0,
            "fallback_reason": fb_why,
            "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
        }

    # ── Tier 0: Deterministic Zero-LLM Fast-Path (<50ms) ─────────────────────
    if spec["tier"] == 0 and not explicit_backend_id and not explicit_model:
        return {
            "ok": True,
            "blocked": False,
            "schema": SCHEMA_ID,
            "task_class": norm_task,
            "tier": 0,
            "tier_name": "deterministic",
            "target_ttft_ms": 50,
            "os_tier": tier_id,
            "routing_mode": eff_mode,
            "backend_id": "deterministic",
            "base_url": "",
            "chat_url": "",
            "model": "",
            "fallback_chain": [
                {"backend_id": "awzeal-local", "tier": 1, "reason": "escalate_on_grammar_miss"}
            ],
            "cost_badge": "Deterministic ($0)",
            "cloud_egress": False,
            "privacy_guard": tier_policy["privacy_guard"],
            "max_tokens": 0,
            "enable_thinking": False,
            "cache_prompt": False,
            "skip_redundant_grounder": True,
            "vram": {"used_mb": None, "free_mb": None, "total_mb": None, "pressure": False, "gpu_leased": False},
            "slots": {"active": 0, "total": 0, "saturated": False},
            "capabilities": {"vision": False, "audio": False},
            "ema_ms": 1.0,
            "fallback_reason": "",
            "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
        }

    # ── Gather Live Telemetry (Local + Mesh) ─────────────────────────────────
    allow_mesh = bool(tier_policy.get("allow_mesh_burst", True))
    if tier_id == "hearth" and not bcfg.get("allow_mesh_burst"):
        allow_mesh = False

    snap = telemetry if telemetry is not None else get_live_telemetry(
        home_dir, force=probe, probe_mesh=allow_mesh
    )
    lanes: Dict[str, Dict[str, Any]] = snap.get("lanes") if isinstance(snap.get("lanes"), dict) else {}
    local_lane = lanes.get("awzeal-local") or {}
    router_lane = lanes.get("aither-router") or {}
    mesh_lanes = [
        ln for ln in lanes.values()
        if isinstance(ln, dict) and ln.get("kind") == "mesh" and ln.get("reachable")
    ]

    vram_info = {
        "used_mb": snap.get("vram_used_mb"),
        "free_mb": snap.get("vram_free_mb"),
        "total_mb": snap.get("vram_total_mb"),
        "pressure": bool(snap.get("vram_pressure")),
        "gpu_leased": bool(snap.get("gpu_leased")),
    }
    slots_info = {
        "active": int(snap.get("local_slots_active") or 0),
        "total": int(snap.get("local_slots_total") or 0),
        "saturated": bool(snap.get("local_slot_saturated")),
    }

    # Determine local model candidates
    local_models: List[str] = list(local_lane.get("models") or [])
    fallback_local_model = (
        str(local_lane.get("model") or "").strip()
        or str(posture_doc.get("model_id") or "").strip()
        or str(env_vals.get("AITHER_LLM_MODEL") or "").strip()
        or "aithercore-14b-omni"
    )
    if is_blocked_provider(fallback_local_model):
        fallback_local_model = "aithercore-14b-omni"

    local_v1 = str(local_lane.get("base_url") or f"http://127.0.0.1:{LOCAL_DEFAULT_PORT}/v1")
    local_chat = str(local_lane.get("chat_url") or _chat_url_for(local_v1))
    local_reachable = bool(local_lane.get("reachable"))
    local_vision_ok = bool(local_lane.get("vision"))
    local_audio_ok = bool(local_lane.get("audio"))

    local_chosen_model = _pick_model_from_list(
        local_models or [fallback_local_model],
        _VISION_MODEL_PRIORITY if req_vision else _FAST_LOCAL_MODEL_PRIORITY,
        require_vision=req_vision,
    ) or fallback_local_model

    local_ema = _get_lane_ema(local_chat, local_chosen_model)
    local_cooled = _is_lane_cooled(local_chat, local_chosen_model)
    local_healthy_fast = (
        local_reachable
        and not local_cooled
        and not slots_info["saturated"]
        and (local_ema is None or local_ema < DEFAULT_LOCAL_FIRST_MS)
        and (not req_vision or local_vision_ok)
    )

    # Single-slot grounder dedup: skip 2nd grounder round-trip when local :10000 is n_slots<=1
    skip_redundant_grounder = bool(
        local_reachable and int(local_lane.get("n_slots") or 1) <= 1
    )

    # Rank reachable mesh lanes for Tier 2 / overflow
    def _build_mesh_candidates(*, vision_only: bool = False) -> List[Dict[str, Any]]:
        if not allow_mesh:
            return []
        cands: List[Dict[str, Any]] = []
        pref = _VISION_MODEL_PRIORITY if vision_only else _HEAVY_MESH_MODEL_PRIORITY
        for ml in mesh_lanes:
            if vision_only and not ml.get("vision"):
                continue
            m_list = list(ml.get("models") or [])
            chosen_m = _pick_model_from_list(m_list, pref, require_vision=vision_only)
            if not chosen_m:
                continue
            c_url = str(ml.get("chat_url") or _chat_url_for(str(ml.get("base_url") or "")))
            if _is_lane_cooled(c_url, chosen_m):
                continue
            ema = _get_lane_ema(c_url, chosen_m)
            lat = ema if ema is not None else float(ml.get("latency_ms") or 1200.0)
            cands.append({
                "backend_id": str(ml.get("id") or "mesh-peer"),
                "base_url": str(ml.get("base_url") or ""),
                "chat_url": c_url,
                "model": chosen_m,
                "tier": 2,
                "cost_badge": "$0 Mesh",
                "cloud_egress": False,
                "latency_ms": lat,
                "vision": bool(ml.get("vision")),
                "audio": bool(ml.get("audio")),
                "n_slots": int(ml.get("n_slots") or 1),
                "reason": f"mesh_peer ({ml.get('label') or ml.get('id')})",
            })
        cands.sort(key=lambda item: (0 if item["n_slots"] > 1 else 1, item["latency_ms"]))
        return cands

    # Check BYOK / cloud policy allowance
    cloud_policy = tier_policy.get("allow_cloud_byok", False)
    cloud_allowed = (
        eff_mode != "local_only"
        and (
            cloud_policy is True
            or cloud_policy in ("policy_opt_in", "tenant_policy")
            or allow_cloud_override
        )
    )
    if tier_id in ("hearth", "fairies") and not allow_cloud_override:
        cloud_allowed = False

    byok_list = _load_configured_byok(home_dir, secret_lister=secret_lister) if cloud_allowed else []
    ready_byok = [b for b in byok_list if b.get("key_configured")]

    # Build ordered candidate chain according to task tier + OS tier + health/VRAM
    chain: List[Dict[str, Any]] = []
    fallback_reason = ""

    def _local_entry(reason: str = "local_resident") -> Dict[str, Any]:
        return {
            "backend_id": "awzeal-local",
            "base_url": local_v1,
            "chat_url": local_chat,
            "model": local_chosen_model,
            "tier": 1 if spec["tier"] <= 1 else 2,
            "cost_badge": "$0 Local (CPU 4B)" if local_lane.get("is_cpu") else "$0 Local",
            "cloud_egress": False,
            "latency_ms": local_ema if local_ema is not None else (local_lane.get("latency_ms") or 120.0),
            "vision": local_vision_ok,
            "audio": local_audio_ok,
            "reason": reason,
        }

    def _router_entry() -> Optional[Dict[str, Any]]:
        if not router_lane.get("reachable"):
            return None
        r_models = list(router_lane.get("models") or [])
        rm = _pick_model_from_list(r_models, _VISION_MODEL_PRIORITY if req_vision else _FAST_LOCAL_MODEL_PRIORITY) or "auto"
        return {
            "backend_id": "aither-router",
            "base_url": str(router_lane.get("base_url") or "http://127.0.0.1:8150/v1"),
            "chat_url": str(router_lane.get("chat_url") or "http://127.0.0.1:8150/v1/chat/completions"),
            "model": rm,
            "tier": 2,
            "cost_badge": "$0 Local Router",
            "cloud_egress": False,
            "latency_ms": router_lane.get("latency_ms") or 200.0,
            "vision": bool(router_lane.get("vision")),
            "audio": False,
            "reason": "local_standby_router",
        }

    mesh_cands = _build_mesh_candidates(vision_only=req_vision)

    # Explicit cloud/BYOK request (Tier 3 or cloud_primary)
    wants_tier3 = spec["tier"] == 3 or eff_mode == "cloud_primary" or bool(explicit_backend_id and any(b["id"] == explicit_backend_id for b in byok_list))
    if wants_tier3:
        if not cloud_allowed:
            return {
                "ok": False,
                "blocked": True,
                "error": "cloud_egress_blocked_by_os_tier_policy",
                "message": f"Cloud/BYOK routing is disabled under {tier_policy['label']} ({eff_mode}). Switch routing mode or use sovereign local/mesh lanes.",
                "schema": SCHEMA_ID,
                "task_class": norm_task,
                "tier": 3,
                "tier_name": "policy_gated_byok",
                "os_tier": tier_id,
                "routing_mode": eff_mode,
                "vram": vram_info,
                "slots": slots_info,
                "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
            }
        chosen_byok = None
        if explicit_backend_id:
            chosen_byok = next((b for b in ready_byok if b["id"] == explicit_backend_id), None)
        if chosen_byok is None and ready_byok:
            chosen_byok = ready_byok[0]
        if chosen_byok is not None:
            chain.append({
                "backend_id": chosen_byok["id"],
                "base_url": chosen_byok["base_url"],
                "chat_url": chosen_byok["chat_url"],
                "model": explicit_model or chosen_byok["model"],
                "tier": 3,
                "cost_badge": "BYOK Cloud",
                "cloud_egress": True,
                "latency_ms": _get_lane_ema(chosen_byok["chat_url"], explicit_model or chosen_byok["model"]),
                "vision": True,
                "audio": False,
                "reason": "policy_gated_byok",
            })
        elif spec["tier"] == 3:
            # Fail closed for explicit Tier 3 when no BYOK key exists, while offering local fallback metadata
            return {
                "ok": False,
                "blocked": True,
                "error": "byok_key_not_configured",
                "message": "No non-blocked BYOK provider API key is configured in OS keyring. Add DeepSeek/Gemini/OpenRouter key or use sovereign local/mesh Tier 2.",
                "schema": SCHEMA_ID,
                "task_class": norm_task,
                "tier": 3,
                "tier_name": "policy_gated_byok",
                "os_tier": tier_id,
                "routing_mode": eff_mode,
                "fallback_chain": ([_local_entry("sovereign_local_alternative")] if local_reachable else []) + mesh_cands[:2],
                "vram": vram_info,
                "slots": slots_info,
                "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
            }

    # Tier 1: Local Fast Omni FIRST (<300ms TTFT, $0)
    if spec["tier"] == 1:
        if local_healthy_fast:
            chain.append(_local_entry("local_fast_omni"))
        else:
            if slots_info["saturated"]:
                fallback_reason = "local_slot_saturated"
            elif vram_info["gpu_leased"]:
                fallback_reason = f"gpu_leased:{snap.get('gpu_lease_source') or 'media'}"
            elif vram_info["pressure"]:
                fallback_reason = "local_vram_pressure"
            elif req_vision and not local_vision_ok and local_reachable:
                fallback_reason = "local_missing_vision_mmproj"
            elif not local_reachable:
                fallback_reason = "local_unreachable"
            else:
                fallback_reason = "local_latency_budget_exceeded"
            chain.extend(mesh_cands)
            if local_reachable:
                chain.append(_local_entry("local_degraded_fallback"))
            r_ent = _router_entry()
            if r_ent:
                chain.append(r_ent)
    # Tier 2: Vision prefers local omni when healthy & has mmproj; heavy reasoning offloads to mesh when available or under VRAM/slot pressure
    elif spec["tier"] == 2:
        heavy_offload = norm_task in ("multi_step_agent", "code_edit", "enterprise_reasoning", "deep_research", "cluster_ops")
        prefer_mesh_first = (
            allow_mesh
            and bool(mesh_cands)
            and (
                (heavy_offload and (tier_id == "fairies" or token_estimate >= 4000 or vram_info["pressure"] or slots_info["saturated"] or vram_info["gpu_leased"]))
                or (not local_healthy_fast)
            )
        )
        if prefer_mesh_first:
            fallback_reason = (
                "fairies_cluster_offload" if tier_id == "fairies" and heavy_offload
                else ("local_vram_or_slot_pressure" if (vram_info["pressure"] or slots_info["saturated"] or vram_info["gpu_leased"]) else "mesh_heavy_tier2")
            )
            chain.extend(mesh_cands)
            if local_reachable and (not req_vision or local_vision_ok):
                chain.append(_local_entry("local_tier2_fallback"))
        else:
            if local_reachable and (not req_vision or local_vision_ok):
                chain.append(_local_entry("local_omni_vision" if req_vision else "local_sovereign"))
            chain.extend(mesh_cands)
            r_ent = _router_entry()
            if r_ent:
                chain.append(r_ent)
        if cloud_allowed and eff_mode == "hybrid_fusion" and ready_byok:
            b = ready_byok[0]
            chain.append({
                "backend_id": b["id"],
                "base_url": b["base_url"],
                "chat_url": b["chat_url"],
                "model": b["model"],
                "tier": 3,
                "cost_badge": "BYOK Hybrid",
                "cloud_egress": True,
                "latency_ms": _get_lane_ema(b["chat_url"], b["model"]),
                "vision": True,
                "audio": False,
                "reason": "hybrid_fusion_spillover",
            })

    # Always guarantee at least the configured local lane entry as last-resort metadata if everything probed offline
    if not chain:
        fallback_reason = fallback_reason or "all_lanes_unprobed_default_local"
        chain.append(_local_entry("configured_local_default"))

    # Deduplicate chain by (chat_url, model)
    dedup_chain: List[Dict[str, Any]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for item in chain:
        pair = (str(item.get("chat_url") or ""), str(item.get("model") or ""))
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        dedup_chain.append(item)

    primary = dedup_chain[0]
    max_tok_cap = int(tier_policy.get("max_tokens_cap") or 2048)
    eff_max_tokens = min(int(spec["max_tokens"] or 256), max_tok_cap)

    return {
        "ok": True,
        "blocked": False,
        "schema": SCHEMA_ID,
        "task_class": norm_task,
        "tier": int(primary.get("tier") or spec["tier"]),
        "tier_name": spec["tier_name"],
        "target_ttft_ms": int(spec["target_ttft_ms"]),
        "os_tier": tier_id,
        "routing_mode": eff_mode,
        "backend_id": primary["backend_id"],
        "base_url": primary["base_url"],
        "chat_url": primary["chat_url"],
        "model": explicit_model or primary["model"],
        "fallback_chain": dedup_chain[1:5],
        "cost_badge": primary["cost_badge"],
        "cloud_egress": bool(primary.get("cloud_egress")),
        "privacy_guard": tier_policy["privacy_guard"],
        "audit_required": bool(tier_policy.get("audit_required")),
        "max_tokens": eff_max_tokens,
        "enable_thinking": bool(spec["enable_thinking"]),
        "cache_prompt": True,
        "skip_redundant_grounder": skip_redundant_grounder,
        "vram": vram_info,
        "slots": slots_info,
        "capabilities": {
            "vision": bool(primary.get("vision")),
            "audio": bool(primary.get("audio")),
        },
        "ema_ms": primary.get("latency_ms"),
        "fallback_reason": fallback_reason,
        "decision_ms": round((time.monotonic() - t_start) * 1000.0, 2),
    }


def list_task_classes() -> List[Dict[str, Any]]:
    return [{"task_class": k, **v} for k, v in TASK_CLASS_SPECS.items()]


def _cli(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="AitherOS Sovereign Model Selection & Task-Class Router")
    ap.add_argument("--task", default="actionbar_intent", help="Canonical task_class (e.g. voice_turn, computer_use_vision)")
    ap.add_argument("--os-tier", default=None, help="Override OS tier (hearth|aitheros|uprizeos|fairies)")
    ap.add_argument("--mode", default=None, help="Override routing_mode (local_only|local_first|hybrid_fusion|cloud_primary)")
    ap.add_argument("--vision", action="store_true", help="Require multimodal vision")
    ap.add_argument("--audio", action="store_true", help="Require native audio")
    ap.add_argument("--tokens", type=int, default=0, help="Estimated input tokens")
    ap.add_argument("--probe", action="store_true", help="Force fresh live health/VRAM probe")
    ap.add_argument("--telemetry", action="store_true", help="Print live VRAM/slot/mesh telemetry JSON")
    ap.add_argument("--usage", action="store_true", help="Print rolling model/worker/microswarm usage telemetry JSON")
    ap.add_argument("--list-tasks", action="store_true", help="List canonical task_class enum")
    ap.add_argument("--json", action="store_true", help="Emit JSON output (default)")
    args = ap.parse_args(argv)

    if args.list_tasks:
        print(json.dumps({"ok": True, "tasks": list_task_classes()}, indent=2))
        return 0
    if args.usage:
        print(json.dumps(get_usage_summary(), indent=2))
        return 0
    if args.telemetry:
        print(json.dumps({"ok": True, "telemetry": get_live_telemetry(force=True)}, indent=2))
        return 0

    res = select_route(
        args.task,
        os_tier=args.os_tier,
        needs_vision=True if args.vision else None,
        needs_audio=True if args.audio else None,
        token_estimate=args.tokens,
        routing_mode=args.mode,
        probe=args.probe,
    )
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1



# ── M1 Showcase Additive EMA/Cooldown Model Router API (aither.model_route.v1) ──


import datetime
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

MODEL_ROUTE_SCHEMA = "aither.model_route.v1"
EMA_ALPHA = 0.35
COOLDOWN_SECONDS = 90.0

VALID_TASK_CLASSES = (
    "quick_control",
    "voice_turn",
    "ui_synthesis",
    "deep_reasoning",
    "vision_grounding",
)

DEFAULT_LATENCY_BUDGET_MS: Dict[str, int] = {
    "quick_control": 600,
    "voice_turn": 800,
    "vision_grounding": 2500,
    "ui_synthesis": 4000,
    "deep_reasoning": 12000,
}

_TIER_ALIASES: Dict[str, str] = {
    "homeos": "homeos",
    "home": "homeos",
    "hearth": "homeos",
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

_VISION_CLOUD_BACKENDS = {"aitherium-cloud", "openai", "anthropic", "gemini", "openrouter"}

_DEFAULT_SECRET_KEYS: Dict[str, str] = {
    "aitherium-cloud": "AITHERIUM_API_KEY",
    "proton-lumo": "PROTON_LUMO_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "moonshot": "MOONSHOT_API_KEY",
}

LOCAL_LANE_SPECS: Dict[str, Dict[str, Any]] = {
    "bonsai-local": {
        "backend_id": "bonsai-local",
        "base_url": "http://127.0.0.1:8090/v1",
        "default_models": {
            "quick_control": "bonsai2-4b",
            "voice_turn": "bonsai2-4b",
            "vision_grounding": "aitherbits-4b-v3-omni",
            "ui_synthesis": "bonsai2-4b",
            "deep_reasoning": "bonsai2-4b",
        },
        "default_latency_ms": 140.0,
    },
    "awzeal-local": {
        "backend_id": "awzeal-local",
        "base_url": "http://127.0.0.1:10000/v1",
        "default_models": {
            "quick_control": "aitherbits-4b-v3-omni",
            "voice_turn": "aithercore-14b-mixed",
            "vision_grounding": "aitherbits-4b-v3-omni",
            "ui_synthesis": "aitherzeal-35b-v2-128e",
            "deep_reasoning": "aitherzeal-35b-v2-128e",
        },
        "default_latency_ms": 380.0,
    },
    "aither-router": {
        "backend_id": "aither-router",
        "base_url": "http://127.0.0.1:8150/v1",
        "default_models": {
            "quick_control": "aither-fusion-fast",
            "voice_turn": "aither-fusion-fast",
            "vision_grounding": "aither-fusion-balanced",
            "ui_synthesis": "aither-fusion-balanced",
            "deep_reasoning": "aitherzeal-35b-v2-128e",
        },
        "default_latency_ms": 650.0,
    },
}

_TASK_LANE_ORDER: Dict[str, List[str]] = {
    "quick_control": ["bonsai-local", "awzeal-local", "aither-router"],
    "voice_turn": ["bonsai-local", "awzeal-local", "aither-router"],
    "vision_grounding": ["awzeal-local", "aither-router", "bonsai-local"],
    "ui_synthesis": ["aither-router", "awzeal-local", "bonsai-local"],
    "deep_reasoning": ["aither-router", "awzeal-local", "bonsai-local"],
}


def _m1_normalize_os_tier(raw: Any) -> str:
    return _TIER_ALIASES.get(str(raw or "").strip().lower(), "aitheros")


def _m1_normalize_task_class(raw: Any) -> str:
    t = str(raw or "quick_control").strip().lower()
    if t in VALID_TASK_CLASSES:
        return t
    aliases = {
        "chat": "voice_turn",
        "voice": "voice_turn",
        "control": "quick_control",
        "fast": "quick_control",
        "ui": "ui_synthesis",
        "reasoning": "deep_reasoning",
        "deep": "deep_reasoning",
        "vision": "vision_grounding",
    }
    return aliases.get(t, "quick_control")


def _home_dir(home: Optional[Any] = None) -> Path:
    if home is not None:
        return Path(home).expanduser().resolve()
    return Path.home().resolve()


def default_router_state_path(home: Optional[Any] = None) -> Path:
    return _home_dir(home) / ".aither" / "model-router-state.json"


def _atomic_write_json(path: Path, data: Dict[str, Any], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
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


class RouterHealthTracker:
    """Thread-safe EMA latency (alpha=0.35) and 90s cooldown tracker."""

    def __init__(
        self,
        *,
        alpha: float = EMA_ALPHA,
        cooldown_s: float = COOLDOWN_SECONDS,
        now_fn: Optional[Callable[[], float]] = None,
    ) -> None:
        self.alpha = float(alpha)
        self.cooldown_s = float(cooldown_s)
        self._now_fn = now_fn or time.time
        self._lock = threading.RLock()
        self._entries: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _key(backend_id: str, model: str = "") -> str:
        bid = str(backend_id or "").strip().lower()
        mod = str(model or "").strip().lower()
        return f"{bid}::{mod}" if mod else bid

    def load_from_disk(self, state_path: Path) -> None:
        if not state_path.is_file():
            return
        try:
            doc = json.loads(state_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(doc, dict) and isinstance(doc.get("entries"), dict):
                with self._lock:
                    for k, v in doc["entries"].items():
                        if isinstance(v, dict):
                            self._entries[str(k)] = dict(v)
        except Exception:
            pass

    def save_to_disk(self, state_path: Path) -> None:
        with self._lock:
            payload = {
                "version": 1,
                "alpha": self.alpha,
                "cooldown_s": self.cooldown_s,
                "updated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "entries": {k: dict(v) for k, v in self._entries.items()},
            }
        _atomic_write_json(state_path, payload, mode=0o600)

    def record_outcome(
        self,
        backend_id: str,
        model: str = "",
        *,
        ok: bool,
        latency_ms: Optional[float] = None,
        status_code: Optional[int] = None,
        tokens: Optional[int] = None,
        error: str = "",
    ) -> Dict[str, Any]:
        now = float(self._now_fn())
        k_exact = self._key(backend_id, model)
        k_base = self._key(backend_id, "")
        failed = (not ok) or (status_code is not None and int(status_code) >= 500) or (tokens is not None and int(tokens) <= 0)
        with self._lock:
            rec = dict(self._entries.get(k_exact) or {})
            prev_ema = rec.get("ema_latency_ms")
            if latency_ms is not None and latency_ms >= 0:
                obs = float(latency_ms)
                if prev_ema is None:
                    ema = obs
                else:
                    ema = (self.alpha * obs) + ((1.0 - self.alpha) * float(prev_ema))
                rec["ema_latency_ms"] = round(ema, 2)
                rec["last_latency_ms"] = round(obs, 2)

            if failed:
                rec["cooldown_until"] = now + self.cooldown_s
                rec["error_count"] = int(rec.get("error_count") or 0) + 1
                rec["last_error"] = str(error or f"status={status_code} tokens={tokens}")[:160]
                rec["last_ok"] = False
            else:
                rec["cooldown_until"] = 0.0
                rec["success_count"] = int(rec.get("success_count") or 0) + 1
                rec["last_error"] = ""
                rec["last_ok"] = True

            rec["updated_ts"] = now
            self._entries[k_exact] = rec

            # Update backend-level aggregate EMA / cooldown summary when model-specific fails/succeeds
            brec = dict(self._entries.get(k_base) or {})
            if "ema_latency_ms" in rec and not failed:
                b_prev = brec.get("ema_latency_ms")
                obs_b = float(rec["last_latency_ms"])
                brec["ema_latency_ms"] = round(
                    obs_b if b_prev is None else (self.alpha * obs_b + (1.0 - self.alpha) * float(b_prev)),
                    2,
                )
            if failed and not model:
                brec["cooldown_until"] = now + self.cooldown_s
                brec["last_error"] = rec["last_error"]
            elif not failed:
                brec["cooldown_until"] = 0.0
            self._entries[k_base] = brec
            return dict(rec)

    def inspect(self, backend_id: str, model: str = "") -> Dict[str, Any]:
        now = float(self._now_fn())
        with self._lock:
            rec = self._entries.get(self._key(backend_id, model))
            if rec is None:
                rec = self._entries.get(self._key(backend_id, "")) or {}
            cd_until = float(rec.get("cooldown_until") or 0.0)
            rem = max(0.0, cd_until - now)
            return {
                "ema_latency_ms": rec.get("ema_latency_ms"),
                "cooldown_remaining_s": round(rem, 2),
                "in_cooldown": rem > 0.0,
                "last_error": str(rec.get("last_error") or ""),
            }

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_DEFAULT_TRACKER = RouterHealthTracker()


def get_default_tracker() -> RouterHealthTracker:
    return _DEFAULT_TRACKER


def _resolve_os_tier_and_backends(
    *,
    home: Optional[Any] = None,
    os_tier_override: Optional[str] = None,
) -> Tuple[str, str, List[Dict[str, Any]]]:
    h = _home_dir(home)
    tier = ""
    if os_tier_override:
        tier = _m1_normalize_os_tier(os_tier_override)
    else:
        for p in (h / ".aither" / "os-tier.json",):
            if p.is_file():
                try:
                    d = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(d, dict) and d.get("tier"):
                        tier = _m1_normalize_os_tier(d["tier"])
                        break
                except Exception:
                    pass
        if not tier:
            dp = h / ".config" / "awnix" / "desktop.json"
            if dp.is_file():
                try:
                    d = json.loads(dp.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(d, dict) and (d.get("os_tier") or d.get("ui_shell")):
                        tier = _m1_normalize_os_tier(d.get("os_tier") or d.get("ui_shell"))
                except Exception:
                    pass
    tier = tier or "aitheros"

    routing_mode = "local_first"
    backends: List[Dict[str, Any]] = []
    try:
        import awnix_backends_api as _bapi  # type: ignore

        inv = _bapi.list_backends(probe=False, home=h)
        if inv.get("ok"):
            routing_mode = str(inv.get("routing_mode") or "local_first").strip().lower()
            backends = list(inv.get("backends") or [])
    except Exception:
        bcfg_p = h / ".aither" / "backends.json"
        if bcfg_p.is_file():
            try:
                bcfg = json.loads(bcfg_p.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(bcfg, dict) and bcfg.get("routing_mode"):
                    routing_mode = str(bcfg["routing_mode"]).strip().lower()
            except Exception:
                pass
    return tier, routing_mode, backends


def _default_probe_url(base_url: str, timeout: float = 0.25) -> Dict[str, Any]:
    if not base_url:
        return {"reachable": False, "latency_ms": None, "discovered_models": []}
    clean = base_url.rstrip("/")
    models_url = clean if clean.endswith("/models") else f"{clean}/models"
    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(models_url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            dt = (time.perf_counter() - t0) * 1000.0
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        disc: List[str] = []
        for item in (body.get("data") or []):
            if isinstance(item, dict) and item.get("id"):
                disc.append(str(item["id"]))
        return {"reachable": 200 <= resp.status < 300, "latency_ms": round(dt, 2), "discovered_models": disc}
    except Exception:
        pass
    # Secondary /health probe for servers that only expose /health
    try:
        parsed = urllib.parse.urlparse(clean)
        health_url = f"{parsed.scheme}://{parsed.netloc}/health"
        t1 = time.perf_counter()
        req_h = urllib.request.Request(health_url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req_h, timeout=timeout) as resp:
            dt = (time.perf_counter() - t1) * 1000.0
            data = json.loads(resp.read().decode("utf-8", errors="replace") or "{}")
        disc_h = [str(data["model"])] if isinstance(data, dict) and data.get("model") else []
        return {"reachable": 200 <= resp.status < 300, "latency_ms": round(dt, 2), "discovered_models": disc_h}
    except Exception:
        return {"reachable": False, "latency_ms": None, "discovered_models": []}


def _pick_model_for_lane(
    lane_id: str,
    task_class: str,
    os_tier: str,
    local_only_enforced: bool,
    discovered: List[str],
    backend_entry: Optional[Dict[str, Any]],
) -> str:
    spec = LOCAL_LANE_SPECS.get(lane_id)
    if spec:
        preferred = str(spec["default_models"].get(task_class) or "")
        if lane_id == "aither-router" and os_tier == "homeos" and task_class in ("ui_synthesis", "deep_reasoning"):
            preferred = "aither-fusion-sovereign"
        elif lane_id == "aither-router" and local_only_enforced and task_class in ("ui_synthesis", "deep_reasoning"):
            preferred = "aither-fusion-sovereign"
        if discovered:
            if preferred and preferred in discovered:
                return preferred
            # For vision or quick_control prefer 4b if discovered
            if task_class in ("quick_control", "voice_turn", "vision_grounding"):
                for m in discovered:
                    if any(tag in m.lower() for tag in ("4b", "bonsai", "omni", "fast", "vision")):
                        return m
            if task_class == "deep_reasoning":
                for m in discovered:
                    if any(tag in m.lower() for tag in ("35b", "27b", "sovereign", "balanced", "max")):
                        return m
            # Keep deterministic default model ID unless a real matching discovered model is clearly appropriate
        return preferred or str((backend_entry or {}).get("model") or "default")
    if backend_entry:
        return str(backend_entry.get("model") or "default")
    return "default"


def select_model_route(
    task_class: str = "quick_control",
    *,
    os_tier: Optional[str] = None,
    latency_budget_ms: Optional[int] = None,
    routing_mode: Optional[str] = None,
    allow_homeos_cloud: bool = False,
    home: Optional[Any] = None,
    tracker: Optional[RouterHealthTracker] = None,
    state_path: Optional[Path] = None,
    probe: bool = True,
    probe_fn: Optional[Callable[[str], Dict[str, Any]]] = None,
    backends_override: Optional[List[Dict[str, Any]]] = None,
    probe_timeout: float = 0.25,
) -> Dict[str, Any]:
    """Select the optimal model/endpoint for `(task_class, os_tier, latency_budget_ms)`."""
    t_cls = _m1_normalize_task_class(task_class)
    budget = int(latency_budget_ms or DEFAULT_LATENCY_BUDGET_MS.get(t_cls, 2000))
    resolved_tier, resolved_mode, catalog = _resolve_os_tier_and_backends(
        home=home, os_tier_override=os_tier
    )
    eff_mode = str(routing_mode or resolved_mode or "local_first").strip().lower()
    if backends_override is not None:
        catalog = list(backends_override)
    by_id: Dict[str, Dict[str, Any]] = {str(b.get("id") or ""): b for b in catalog if isinstance(b, dict) and b.get("id")}

    # Cloud egress is strictly blocked in `local_only` or `homeos` (unless explicitly unlocked).
    local_only_enforced = (eff_mode == "local_only") or (resolved_tier == "homeos" and not allow_homeos_cloud)

    trk = tracker or _DEFAULT_TRACKER
    eff_state_path = (
        Path(state_path)
        if state_path is not None
        else (default_router_state_path(home=home) if home is not None else None)
    )
    if eff_state_path is not None and eff_state_path.is_file():
        trk.load_from_disk(eff_state_path)

    lane_order = list(_TASK_LANE_ORDER.get(t_cls, ["awzeal-local", "aither-router", "bonsai-local"]))
    if resolved_tier == "fairies" and "aither-router" in lane_order:
        # Cluster OS prioritizes :8150 Fusion / cluster router first.
        lane_order = ["aither-router"] + [x for x in lane_order if x != "aither-router"]

    raw_candidates: List[Dict[str, Any]] = []
    for lid in lane_order:
        spec = LOCAL_LANE_SPECS[lid]
        b_entry = by_id.get(lid)
        base_url = str((b_entry or {}).get("base_url") or spec["base_url"])
        raw_candidates.append({
            "backend_id": lid,
            "base_url": base_url,
            "group": "local_mesh",
            "entry": b_entry,
            "default_latency_ms": spec["default_latency_ms"],
        })

    # Additional configured local/mesh backends from catalog (e.g. mesh-* or custom local)
    for b in catalog:
        bid = str(b.get("id") or "")
        if not bid or bid in LOCAL_LANE_SPECS or b.get("enabled") is False:
            continue
        if b.get("group") == "local_mesh" and b.get("base_url"):
            raw_candidates.append({
                "backend_id": bid,
                "base_url": str(b["base_url"]),
                "group": "local_mesh",
                "entry": b,
                "default_latency_ms": 500.0,
            })

    # Gated Cloud / BYOK candidates
    if not local_only_enforced:
        cloud_cands: List[Dict[str, Any]] = []
        for b in catalog:
            bid = str(b.get("id") or "")
            if not bid or b.get("enabled") is False:
                continue
            if b.get("group") == "cloud_byok" and b.get("key_configured") is True:
                if t_cls == "vision_grounding" and bid not in _VISION_CLOUD_BACKENDS:
                    continue
                cloud_cands.append({
                    "backend_id": bid,
                    "base_url": str(b.get("base_url") or ""),
                    "group": "cloud_byok",
                    "entry": b,
                    "default_latency_ms": 1800.0,
                })
        # If cloud_primary mode is explicitly selected, promote configured cloud ahead of local fallbacks
        if eff_mode == "cloud_primary" and cloud_cands:
            raw_candidates = cloud_cands + raw_candidates
        else:
            raw_candidates.extend(cloud_cands)

    # Probe and score candidates
    evaluated: List[Dict[str, Any]] = []
    for pos, cand in enumerate(raw_candidates):
        bid = cand["backend_id"]
        base_url = cand["base_url"]
        entry = cand["entry"]
        probe_res: Dict[str, Any] = {"reachable": True, "latency_ms": None, "discovered_models": []}
        if cand["group"] == "local_mesh" and (probe or probe_fn is not None):
            if probe_fn is not None:
                try:
                    probe_res = dict(probe_fn(base_url) or {})
                except Exception:
                    probe_res = {"reachable": False, "latency_ms": None, "discovered_models": []}
            else:
                probe_res = _default_probe_url(base_url, timeout=probe_timeout)
        elif cand["group"] == "cloud_byok":
            # Configured cloud/BYOK with key_configured=True is eligible without hammering remote DNS/TLS on every turn
            probe_res = {"reachable": True, "latency_ms": cand["default_latency_ms"], "discovered_models": []}

        reachable = bool(probe_res.get("reachable", False))
        disc = list(probe_res.get("discovered_models") or [])
        model_id = _pick_model_for_lane(bid, t_cls, resolved_tier, local_only_enforced, disc, entry)
        h_info = trk.inspect(bid, model_id)
        in_cooldown = bool(h_info["in_cooldown"])
        available = reachable and (not in_cooldown)

        obs_lat = probe_res.get("latency_ms")
        ema_lat = h_info.get("ema_latency_ms")
        eff_lat = float(ema_lat if ema_lat is not None else (obs_lat if obs_lat is not None else cand["default_latency_ms"]))

        # Base priority score descends with planned order `pos`
        score = 100.0 - (pos * 12.0)
        # Latency budget optimization: fast local lanes gain bonus; lanes exceeding budget are penalized
        if eff_lat <= budget:
            score += max(0.0, (budget - eff_lat) / max(100.0, float(budget))) * 15.0
        else:
            over_ratio = min(5.0, (eff_lat - budget) / max(100.0, float(budget)))
            score -= over_ratio * 28.0
        if not available:
            score -= 500.0

        req_key = bool(entry.get("requires_key")) if isinstance(entry, dict) and "requires_key" in entry else (cand["group"] == "cloud_byok")
        sec_name = str((entry or {}).get("secret_key_name") or (_DEFAULT_SECRET_KEYS.get(bid, "") if req_key else "")).strip()
        api_fmt = str((entry or {}).get("api_format") or ("anthropic" if bid == "anthropic" else "openai")).strip().lower()
        is_local = (cand["group"] == "local_mesh")

        evaluated.append({
            "backend_id": bid,
            "model": model_id,
            "base_url": base_url,
            "group": cand["group"],
            "is_local": is_local,
            "requires_key": req_key,
            "secret_key_name": sec_name,
            "api_format": api_fmt,
            "score": round(score, 2),
            "available": available,
            "reachable": reachable,
            "in_cooldown": in_cooldown,
            "cooldown_remaining_s": float(h_info["cooldown_remaining_s"]),
            "ema_latency_ms": round(eff_lat, 2),
            "planned_rank": pos,
        })

    # Always append deterministic static template as terminal fallback
    evaluated.append({
        "backend_id": "static-template",
        "model": "deterministic-template",
        "base_url": "",
        "group": "static",
        "is_local": True,
        "requires_key": False,
        "secret_key_name": "",
        "api_format": "static",
        "score": -999.0,
        "available": True,
        "reachable": True,
        "in_cooldown": False,
        "cooldown_remaining_s": 0.0,
        "ema_latency_ms": 0.0,
        "planned_rank": len(evaluated),
    })

    healthy = [c for c in evaluated if c["available"] and c["group"] != "static"]
    if healthy:
        healthy_sorted = sorted(healthy, key=lambda c: (-c["score"], c["ema_latency_ms"], c["planned_rank"]))
        chosen = healthy_sorted[0]
        fallback_used = chosen["planned_rank"] > 0
        ordered_chain = healthy_sorted + [
            c for c in evaluated if not c["available"] and c["group"] != "static"
        ] + [evaluated[-1]]
        if chosen["planned_rank"] == 0:
            reason = f"primary {chosen['backend_id']} ({chosen['model']}) healthy within {budget}ms budget for {t_cls}/{resolved_tier}"
        else:
            skipped = [c for c in evaluated if c["planned_rank"] < chosen["planned_rank"]]
            why_skip = ", ".join(
                f"{c['backend_id']}:{'cooldown' if c['in_cooldown'] else ('slow' if c['available'] else 'offline')}"
                for c in skipped
            )
            reason = f"fallback to {chosen['backend_id']} ({chosen['model']}) after [{why_skip}]"
    else:
        chosen = evaluated[-1]
        fallback_used = True
        ordered_chain = evaluated
        reason = f"all inference lanes unavailable/in-cooldown for {t_cls}/{resolved_tier}; using deterministic static template"

    return {
        "schema": MODEL_ROUTE_SCHEMA,
        "task_class": t_cls,
        "os_tier": resolved_tier,
        "latency_budget_ms": budget,
        "selected_model": chosen["model"],
        "selected_backend_id": chosen["backend_id"],
        "selected_endpoint": chosen["base_url"],
        "fallback_chain": [
            {
                "backend_id": c["backend_id"],
                "model": c["model"],
                "base_url": c["base_url"],
                "group": c["group"],
                "is_local": bool(c.get("is_local", False)),
                "requires_key": bool(c.get("requires_key", False)),
                "secret_key_name": str(c.get("secret_key_name") or ""),
                "api_format": str(c.get("api_format") or "openai"),
                "score": c["score"],
                "available": c["available"],
                "cooldown_remaining_s": c["cooldown_remaining_s"],
                "ema_latency_ms": c["ema_latency_ms"],
            }
            for c in ordered_chain
        ],
        "reason": reason,
        "fallback_used": fallback_used,
        "local_only_enforced": local_only_enforced,
    }


def record_route_outcome(
    backend_id: str,
    model: str = "",
    *,
    ok: bool,
    latency_ms: Optional[float] = None,
    status_code: Optional[int] = None,
    tokens: Optional[int] = None,
    error: str = "",
    tracker: Optional[RouterHealthTracker] = None,
    state_path: Optional[Path] = None,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    trk = tracker or _DEFAULT_TRACKER
    rec = trk.record_outcome(
        backend_id,
        model,
        ok=ok,
        latency_ms=latency_ms,
        status_code=status_code,
        tokens=tokens,
        error=error,
    )
    if state_path is not None or home is not None:
        p = state_path if state_path is not None else default_router_state_path(home=home)
        trk.save_to_disk(p)
    return rec


def _is_local_endpoint(base_url: str, cand: Optional[Dict[str, Any]] = None) -> bool:
    if cand:
        if "is_local" in cand:
            return bool(cand["is_local"])
        if cand.get("group") == "local_mesh":
            return True
        if cand.get("group") == "cloud_byok":
            return False
    try:
        host = (urllib.parse.urlparse(base_url).hostname or "").lower()
    except Exception:
        host = ""
    if host in ("127.0.0.1", "localhost", "::1"):
        return True
    parts = host.split(".")
    return len(parts) == 4 and parts[0] == "100" and parts[1].isdigit() and 64 <= int(parts[1]) <= 127


def resolve_candidate_api_key(
    cand: Dict[str, Any],
    *,
    home: Optional[Any] = None,
    secret_lookup: Optional[Callable[[str], str]] = None,
) -> str:
    """Resolve an API key/token for a routed candidate from env, ~/.aither/, or OS keyring."""
    bid = str(cand.get("backend_id") or "").strip().lower()
    sec_name = str(cand.get("secret_key_name") or _DEFAULT_SECRET_KEYS.get(bid, "")).strip()
    if sec_name:
        env_v = os.environ.get(sec_name, "").strip()
        if env_v:
            return env_v
        if secret_lookup is not None:
            try:
                v = str(secret_lookup(sec_name) or "").strip()
                if v:
                    return v
            except Exception:
                pass
    h = _home_dir(home)
    if bid == "aitherium-cloud" or sec_name == "AITHERIUM_API_KEY":
        for p in (h / ".aither" / "session-bearer",):
            try:
                if p.is_file():
                    v = p.read_text(encoding="utf-8", errors="ignore").strip()
                    if v:
                        return v
            except Exception:
                pass
        for jp, keys in (
            (h / ".aither" / "config.json", ("token", "access_token")),
            (h / ".aither" / "auth.json", ("access_token", "token", "bearer")),
        ):
            try:
                if jp.is_file():
                    d = json.loads(jp.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(d, dict):
                        for k in keys:
                            v = str(d.get(k) or "").strip()
                            if v:
                                return v
            except Exception:
                pass
    is_real_home = (home is None) or (h == Path.home().resolve())
    if is_real_home and sec_name and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{1,95}", sec_name):
        adk_bin = shutil.which("adk") or (str(h / ".local/bin/adk") if (h / ".local/bin/adk").is_file() else "")
        if adk_bin:
            try:
                res = subprocess.run([adk_bin, "secret", "get", sec_name], capture_output=True, text=True, timeout=1.5, check=False)
                if res.returncode == 0 and res.stdout.strip():
                    return res.stdout.strip().splitlines()[-1].strip()
            except Exception:
                pass
        st_bin = shutil.which("secret-tool")
        if st_bin:
            try:
                res = subprocess.run([st_bin, "lookup", "key", sec_name], capture_output=True, text=True, timeout=1.5, check=False)
                if res.returncode == 0 and res.stdout.strip():
                    return res.stdout.strip()
            except Exception:
                pass
    return ""


_LOCAL_ONLY_EXTRA_BODY_KEYS = frozenset({"chat_template_kwargs", "reasoning_budget", "priority"})


def build_chat_request_for_candidate(
    cand: Dict[str, Any],
    messages: List[Dict[str, Any]],
    *,
    max_tokens: int = 350,
    temperature: float = 0.2,
    extra_body: Optional[Dict[str, Any]] = None,
    extra_headers: Optional[Dict[str, str]] = None,
    home: Optional[Any] = None,
    secret_lookup: Optional[Callable[[str], str]] = None,
) -> Optional[Tuple[str, Dict[str, str], Dict[str, Any], str]]:
    """Build `(url, headers, payload, api_format)` or return None if required auth is missing."""
    base_url = str(cand.get("base_url") or "").rstrip("/")
    bid = str(cand.get("backend_id") or "").strip().lower()
    if not base_url or bid == "static-template":
        return None
    if is_blocked_provider(bid) or is_blocked_provider(str(cand.get("model") or "")) or is_blocked_provider(base_url):
        return None
    is_local = _is_local_endpoint(base_url, cand)
    requires_key = bool(cand.get("requires_key", (not is_local) or cand.get("group") == "cloud_byok"))
    api_format = str(cand.get("api_format") or ("anthropic" if bid == "anthropic" else "openai")).strip().lower()
    if api_format not in ("openai", "anthropic"):
        return None

    api_key = resolve_candidate_api_key(cand, home=home, secret_lookup=secret_lookup)
    if requires_key and not api_key:
        return None

    model = str(cand.get("model") or "default")
    headers: Dict[str, str] = {"Content-Type": "application/json"}
    if api_format == "anthropic":
        url = base_url if base_url.endswith("/messages") else f"{base_url}/messages"
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
        sys_parts: List[str] = []
        non_sys: List[Dict[str, Any]] = []
        for m in messages:
            role = str(m.get("role") or "user")
            content = m.get("content")
            if role == "system":
                if content:
                    sys_parts.append(str(content))
            else:
                non_sys.append({"role": "assistant" if role == "assistant" else "user", "content": str(content or "")})
        if not non_sys:
            non_sys = [{"role": "user", "content": ""}]
        payload: Dict[str, Any] = {
            "model": model,
            "messages": non_sys,
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
        }
        if sys_parts:
            payload["system"] = "\n\n".join(sys_parts)
    else:
        url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "messages": list(messages),
            "max_tokens": int(max_tokens),
            "temperature": float(temperature),
            "stream": False,
        }
        if is_local:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if extra_body:
            if is_local:
                payload.update(extra_body)
            else:
                filtered_extra = {k: v for k, v in extra_body.items() if k not in _LOCAL_ONLY_EXTRA_BODY_KEYS}
                if filtered_extra:
                    payload.update(filtered_extra)
    if extra_headers:
        headers.update(extra_headers)
    return url, headers, payload, api_format


def extract_chat_response_text(resp_doc: Dict[str, Any], api_format: str = "openai") -> str:
    if not isinstance(resp_doc, dict):
        return ""
    if str(api_format).lower() == "anthropic":
        parts = [
            str(b.get("text") or "")
            for b in (resp_doc.get("content") or [])
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        txt = "".join(parts).strip()
        return txt or str(resp_doc.get("completion") or "").strip()
    return str((((resp_doc.get("choices") or [{}])[0].get("message") or {}).get("content") or "")).strip()



if __name__ == "__main__":
    raise SystemExit(_cli())
