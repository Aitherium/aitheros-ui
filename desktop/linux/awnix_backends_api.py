#!/usr/bin/env python3
"""awnix_backends_api — Unified Local / Mesh / Hybrid / Cloud AI Backend Manager.

Pure-stdlib backend discovery, SSRF-guarded custom endpoint configuration,
write-only OS keyring secret handoff (`adk secret set <KEY> --stdin`), live
non-blocking endpoint probing, and atomic local <-> hybrid <-> cloud routing
state synchronization across:

  - ~/.aither/backends.json            (0600, metadata only — ZERO secrets)
  - ~/.aither/config.json              (preserves all existing keys)
  - ~/.aither/awsh-llm-resolved.env    (AITHER_LLM_URL, AITHER_OFFLINE, ...)

Shared by Hearth (:47942), UprizeOS (:47940), `aither-desktop`, `awnix-a2ui-host`,
and `awdesk` universal search. Never raises on public entry points.

CLI:
  python3 awnix_backends_api.py --json [--probe]
  python3 awnix_backends_api.py --probe <backend_id>
  python3 awnix_backends_api.py --switch <backend_id> [--mode <mode>] [--model <m>] [--fallback <id>] [--fusion <p>] [--dry-run]
  python3 awnix_backends_api.py --mode <local_only|local_first|hybrid_fusion|cloud_primary>
  python3 awnix_backends_api.py --self-test
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import ipaddress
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
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

SCHEMA_VERSION = 2
DEFAULT_PROBE_TIMEOUT_S = 1.8
LOCAL_TCP_TIMEOUT_S = 0.15
LOCAL_MODELS_TIMEOUT_S = 0.45
LOCAL_MODELS_CACHE_TTL_S = 8.0
ROSTER_CACHE_TTL_S = 15.0

BLOCKED_PROVIDERS: Set[str] = {"anthropic"}
_BLOCKED_PROVIDER_RE = re.compile(
    r"(?:^|[/:\s._-])(?:anthropic|claude)(?:$|[/:\s._-]|-[0-9]|sonnet|opus|haiku)",
    re.I,
)


def is_blocked_provider(value: Optional[str]) -> bool:
    """Enforce permanent AitherMesh policy blocking Anthropic/Claude providers & models."""
    raw = str(value or "").strip().lower()
    if not raw:
        return False
    if raw in BLOCKED_PROVIDERS:
        return True
    if "api.anthropic.com" in raw or "anthropic/" in raw:
        return True
    return bool(_BLOCKED_PROVIDER_RE.search(raw))

BACKEND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
SECRET_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,95}$")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

VALID_ROUTING_MODES = (
    "local_only",
    "local_first",
    "hybrid_fusion",
    "cloud_primary",
)
VALID_FUSION_PRESETS = ("sovereign", "balanced", "max")
VALID_KINDS = ("local", "mesh", "cloud", "byok", "custom")

ROUTING_MODES_META: List[Dict[str, Any]] = [
    {
        "id": "local_only",
        "label": "Local Only ($0)",
        "short_label": "Local $0",
        "description": "Strictly offline local/mesh inference (AITHER_OFFLINE=1). Zero cloud egress.",
        "offline": True,
    },
    {
        "id": "local_first",
        "label": "Local First",
        "short_label": "Local First",
        "description": "Prefer $0 local GPU/CPU runtime; spill over to configured fallback when needed.",
        "offline": False,
    },
    {
        "id": "hybrid_fusion",
        "label": "Hybrid Fusion",
        "short_label": "Hybrid",
        "description": "Blend fast local execution with frontier cloud/mesh reasoning.",
        "offline": False,
    },
    {
        "id": "cloud_primary",
        "label": "Cloud Primary",
        "short_label": "Cloud",
        "description": "Route primary inference to your configured Cloud or BYOK provider.",
        "offline": False,
    },
]

FUSION_PRESETS_META: List[Dict[str, str]] = [
    {
        "id": "sovereign",
        "label": "Sovereign",
        "description": "Keep private context local; escalate only anonymized heavy tasks.",
    },
    {
        "id": "balanced",
        "label": "Balanced",
        "description": "Local fast path for everyday tasks, frontier model for deep synthesis.",
    },
    {
        "id": "max",
        "label": "Max Frontier",
        "description": "Prioritize highest-capability reasoning across local + cloud endpoints.",
    },
]

# Cloud metadata & unsafe IP networks blocked for SSRF protection.
_BLOCKED_HOSTNAMES: Set[str] = {
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "instance-data",
    "metadata.azure.internal",
    "metadata.aws.internal",
    "169.254.169.254",
    "169.254.170.2",
    "100.100.100.200",
    "fd00:ec2::254",
}

_BLOCKED_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),      # IPv4 link-local / AWS, GCP, Azure IMDS
    ipaddress.ip_network("100.100.100.200/32"),  # Alibaba Cloud metadata
    ipaddress.ip_network("0.0.0.0/8"),           # Unspecified IPv4
    ipaddress.ip_network("fe80::/10"),           # IPv6 link-local
    ipaddress.ip_network("fd00:ec2::254/128"),   # AWS IMDSv2 IPv6
    ipaddress.ip_network("::/128"),              # Unspecified IPv6
)

POSTURE_TO_OPENAI_MODEL_ID: Dict[str, str] = {
    "zeal-35b-128e-omni": "aitherzeal-35b-v2-128e",
    "awzeal-35b-5070": "aitherzeal-35b-5070",
    "zeal-35b-engineer": "aitherzeal-35b-engineer",
    "aithercore-14b-omni": "aithercore-14b-omni",
    "aithercore-14b-molora": "aithercore-14b-mixed",
    "aithercore-14b-mixed": "aithercore-14b-mixed",
    "aithercore-8b-omni": "aithercore-8b-omni",
    "aithercore-8b": "aithercore-8b-mixed",
    "aithercore-8b-mixed": "aithercore-8b-mixed",
    "aithercore-3b-omni": "aithercore-3b-omni",
    "aithercore-3b": "aithercore-3b-ptq2",
    "aithercore-3b-mixed": "aithercore-3b-mixed",
    "skydive-4b-omni": "aitherbits-4b-v3-omni",
    "media-orchestrator-4b": "aitherbits-4b-v3-omni",
    "full-27b": "bonsai2.5-27b",
    "unified-192g-app": "bonsai2.5-27b",
    "aitherapex-552b": "aitherapex-552b",
    "bonsai2-4b": "aitherbits-4b-v3-omni",
}

_LOCAL_DEFAULT_MODEL_ID = "aitherzeal-35b-v2-128e"
_JUNK_DISCOVERED_MODELS: Set[str] = {
    "default",
    "bonsai-selfhost",
    "bonsai-local",
    "bonsai-2-4b-awzeal",
    "aither-small",
    "aither-orchestrator",
    "aither-vision",
    "aither-coding",
    "deepseek-v4-flash-pool",
    "deepseek-v4.1-flash-pool",
}


def normalize_local_model_id(raw_model: str, backend_id: str = "") -> str:
    """Map desktop posture slugs and legacy aliases to canonical OpenAI model IDs for :10000/:8150."""
    m = str(raw_model or "").strip()
    if not m:
        return ""
    if backend_id and backend_id not in ("awzeal-local", "aither-router"):
        return m
    mapped = POSTURE_TO_OPENAI_MODEL_ID.get(m.lower())
    return mapped if mapped else m


BUILTIN_BACKENDS: List[Dict[str, Any]] = [
    # ── Local & Mesh ($0) ────────────────────────────────────────────────────
    {
        "id": "awzeal-local",
        "label": "AitherZeal Local",
        "kind": "local",
        "group": "local_mesh",
        "provider": "awzeal",
        "base_url": "http://127.0.0.1:10000/v1",
        "model": _LOCAL_DEFAULT_MODEL_ID,
        "models": [
            "aithercore-14b-omni",
            "aitherzeal-35b-v2-128e",
            "aithercore-14b-mixed",
            "aithercore-8b-omni",
            "aithercore-8b-mixed",
            "aitherbits-4b-v3-omni",
            "aithercore-3b-omni",
            "aithercore-3b-mixed",
            "bonsai2.5-27b",
        ],
        "billing_badge": "$0 Sovereign Local",
        "cost_label": "$0 Local",
        "requires_key": False,
        "secret_key_name": "",
        "api_format": "openai",
        "tier_visibility": ["homeos", "aitheros", "uprizeos", "fairies"],
        "notes": "Native local AitherZeal OpenAI-compatible runtime on :10000.",
    },
    {
        "id": "aither-router",
        "label": "Aither Micro-Scheduler",
        "kind": "local",
        "group": "local_mesh",
        "provider": "aither",
        "base_url": "http://127.0.0.1:8150/v1",
        "model": "auto",
        "models": [
            "auto",
            "aither-fusion-sovereign",
            "aither-fusion-balanced",
            "aither-fusion-fast",
            "aither-fusion-max",
            "aither-fusion-hybrid-deepseek",
            "aither-fusion-hybrid-neon",
            "aitherzeal-35b-v2-128e",
            "aitherbits-4b-v3-omni",
        ],
        "billing_badge": "$0 Sovereign Local",
        "cost_label": "$0 Local",
        "requires_key": False,
        "secret_key_name": "",
        "api_format": "openai",
        "tier_visibility": ["homeos", "aitheros", "uprizeos", "fairies"],
        "notes": "Local AitherMicroScheduler multi-tier inference router on :8150.",
    },
    {
        "id": "bonsai-local",
        "label": "Bonsai Local Fast",
        "kind": "local",
        "group": "local_mesh",
        "provider": "bonsai",
        "base_url": "http://127.0.0.1:8090/v1",
        "model": "bonsai2-4b",
        "models": ["bonsai2-4b", "aitherbits-4b-v3-omni"],
        "billing_badge": "$0 Sovereign Local",
        "cost_label": "$0 Local",
        "requires_key": False,
        "secret_key_name": "",
        "api_format": "openai",
        "tier_visibility": ["homeos", "aitheros", "uprizeos", "fairies"],
        "notes": "Low-latency local 4B Bonsai runtime on :8090 for quick controls and voice turns.",
    },
    {
        "id": "adk-awrouter",
        "label": "ADK awrouter",
        "kind": "local",
        "group": "local_mesh",
        "provider": "aither",
        "base_url": "http://127.0.0.1:4000/v1",
        "model": "auto",
        "models": ["auto"],
        "billing_badge": "$0 Sovereign Local",
        "cost_label": "$0 Local",
        "requires_key": False,
        "secret_key_name": "",
        "notes": "Local ADK LiteLLM/awrouter gateway on :4000.",
    },
    {
        "id": "ollama",
        "label": "Ollama (Local)",
        "kind": "local",
        "group": "local_mesh",
        "provider": "ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "llama3.2",
        "models": ["llama3.2", "qwen2.5-coder:7b", "deepseek-r1:8b"],
        "billing_badge": "$0 Sovereign Local",
        "cost_label": "$0 Local",
        "requires_key": False,
        "secret_key_name": "",
        "notes": "Local Ollama OpenAI-compatible server on :11434.",
    },
    {
        "id": "lmstudio",
        "label": "LM Studio (Local)",
        "kind": "local",
        "group": "local_mesh",
        "provider": "lmstudio",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "local-model",
        "models": ["local-model"],
        "billing_badge": "$0 Sovereign Local",
        "cost_label": "$0 Local",
        "requires_key": False,
        "secret_key_name": "",
        "notes": "Local LM Studio server on :1234.",
    },
    {
        "id": "vllm",
        "label": "vLLM (Local)",
        "kind": "local",
        "group": "local_mesh",
        "provider": "vllm",
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "default",
        "models": ["default"],
        "billing_badge": "$0 Sovereign Local",
        "cost_label": "$0 Local",
        "requires_key": False,
        "secret_key_name": "",
        "notes": "Local vLLM OpenAI-compatible inference server on :8000.",
    },
    {
        "id": "llamacpp",
        "label": "llama.cpp Server (Local)",
        "kind": "local",
        "group": "local_mesh",
        "provider": "llamacpp",
        "base_url": "http://127.0.0.1:8080/v1",
        "model": "default",
        "models": ["default"],
        "billing_badge": "$0 Sovereign Local",
        "cost_label": "$0 Local",
        "requires_key": False,
        "secret_key_name": "",
        "notes": "Local llama.cpp / GGUF OpenAI-compatible server on :8080.",
    },
    # ── Cloud / BYOK ─────────────────────────────────────────────────────────
    {
        "id": "aitherium-cloud",
        "label": "Aitherium Cloud",
        "kind": "cloud",
        "group": "cloud_byok",
        "provider": "aitherium",
        "base_url": "https://mcp.aitherium.com/v1",
        "model": "aitherzeal-35b",
        "models": [
            "aitherzeal-35b",
            "aitherbits-4b-v3-omni",
            "aither-fusion-sovereign",
            "aither-fusion-balanced",
            "aither-fusion-max",
        ],
        "billing_badge": "Metered Cloud",
        "cost_label": "Metered Cloud",
        "requires_key": True,
        "secret_key_name": "AITHERIUM_API_KEY",
        "api_format": "openai",
        "tier_visibility": ["homeos", "aitheros", "uprizeos", "fairies"],
        "notes": "Managed Aitherium frontier inference gateway.",
    },
    {
        "id": "proton-lumo",
        "label": "Proton Lumo",
        "kind": "byok",
        "group": "cloud_byok",
        "provider": "proton",
        "base_url": "https://lumo-api.proton.me/v1",
        "model": "lumo-standard",
        "models": ["lumo-standard", "lumo-fast", "lumo-pro"],
        "billing_badge": "BYOK Cloud",
        "cost_label": "Sovereign Cloud",
        "requires_key": True,
        "secret_key_name": "PROTON_LUMO_API_KEY",
        "api_format": "openai",
        "tier_visibility": ["homeos", "aitheros", "uprizeos", "fairies"],
        "notes": "Privacy-first Proton Lumo inference (synced with Proton settings).",
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "kind": "byok",
        "group": "cloud_byok",
        "provider": "deepseek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "billing_badge": "BYOK Cloud",
        "cost_label": "BYOK",
        "requires_key": True,
        "secret_key_name": "DEEPSEEK_API_KEY",
        "notes": "DeepSeek V3 / R1 OpenAI-compatible API.",
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "kind": "byok",
        "group": "cloud_byok",
        "provider": "openai",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o",
        "models": ["gpt-4o", "gpt-4o-mini", "o3-mini"],
        "billing_badge": "BYOK Cloud",
        "cost_label": "BYOK",
        "requires_key": True,
        "secret_key_name": "OPENAI_API_KEY",
        "notes": "OpenAI Chat & Reasoning API (BYOK key in OS keyring).",
    },
    {
        "id": "gemini",
        "label": "Google Gemini",
        "kind": "byok",
        "group": "cloud_byok",
        "provider": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-pro",
        "models": ["gemini-2.5-pro", "gemini-2.5-flash"],
        "billing_badge": "BYOK Cloud",
        "cost_label": "BYOK",
        "requires_key": True,
        "secret_key_name": "GEMINI_API_KEY",
        "notes": "Google Gemini OpenAI-compatible endpoint (BYOK key in OS keyring).",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter",
        "kind": "byok",
        "group": "cloud_byok",
        "provider": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openrouter/auto",
        "models": [
            "openrouter/auto",
            "deepseek/deepseek-r1",
            "google/gemini-2.5-pro",
        ],
        "billing_badge": "BYOK Cloud",
        "cost_label": "BYOK",
        "requires_key": True,
        "secret_key_name": "OPENROUTER_API_KEY",
        "notes": "Multi-provider OpenRouter gateway (BYOK key in OS keyring).",
    },
    {
        "id": "moonshot",
        "label": "Moonshot (Kimi)",
        "kind": "byok",
        "group": "cloud_byok",
        "provider": "moonshot",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "kimi-k2-0711-preview",
        "models": ["kimi-k2-0711-preview", "moonshot-v1-128k"],
        "billing_badge": "BYOK Cloud",
        "cost_label": "BYOK",
        "requires_key": True,
        "secret_key_name": "MOONSHOT_API_KEY",
        "notes": "Moonshot Kimi OpenAI-compatible API (BYOK key in OS keyring).",
    },
]

BUILTIN_IDS: Set[str] = {b["id"] for b in BUILTIN_BACKENDS}

# Thread-safe short-lived caches + isolated test keyring registry (names only, NEVER values).
_CACHE_LOCK = threading.RLock()
_LOCAL_PROBE_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_ROSTER_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
_ADK_SECRETS_CACHE: Dict[str, Tuple[float, Set[str]]] = {}
_ISOLATED_KEYRING_NAMES: Dict[str, Set[str]] = {}


# ── Path & IO helpers ────────────────────────────────────────────────────────

def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _home_path(home: Optional[Any]) -> Path:
    if home:
        return Path(home).expanduser().resolve()
    return Path.home().resolve()


def _is_isolated_home(home_dir: Path) -> bool:
    if os.environ.get("AWNIX_BACKENDS_REAL_KEYRING") == "1":
        return False
    try:
        return home_dir.resolve() != Path.home().resolve()
    except Exception:
        return False


def _aither_dir(home_dir: Path) -> Path:
    return home_dir / ".aither"


def _backends_json_path(home_dir: Path) -> Path:
    return _aither_dir(home_dir) / "backends.json"


def _config_json_path(home_dir: Path) -> Path:
    return _aither_dir(home_dir) / "config.json"


def _env_file_path(home_dir: Path) -> Path:
    return _aither_dir(home_dir) / "awsh-llm-resolved.env"


def _proton_json_path(home_dir: Path) -> Path:
    return _aither_dir(home_dir) / "proton.json"


def _mesh_routes_path(home_dir: Path) -> Path:
    return _aither_dir(home_dir) / "mesh_routes.json"


def _active_posture_path(home_dir: Path) -> Path:
    return home_dir / ".config" / "aither" / "active-posture.json"


def _env_for(home_dir: Path) -> Dict[str, str]:
    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    lb = str(home_dir / ".local" / "bin")
    path_parts = env.get("PATH", "/usr/local/bin:/usr/bin:/bin").split(":")
    if lb not in path_parts:
        env["PATH"] = f"{lb}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
    env.setdefault("NO_COLOR", "1")
    return env


def _which(name: str, home_dir: Path) -> str:
    cand = home_dir / ".local" / "bin" / name
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return shutil.which(name) or ""


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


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


def _atomic_write_json(path: Path, data: Dict[str, Any], mode: int = 0o600) -> None:
    text = json.dumps(data, indent=2, sort_keys=False) + "\n"
    _atomic_write_text(path, text, mode=mode)


def _read_env_file(path: Path) -> Tuple[List[str], Dict[str, str]]:
    lines: List[str] = []
    values: Dict[str, str] = {}
    if not path.is_file():
        return lines, values
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
        for line in raw.splitlines():
            lines.append(line)
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            k, v = stripped.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k:
                values[k] = v
    except Exception:
        pass
    return lines, values


def _write_env_updates(path: Path, updates: Dict[str, str], mode: int = 0o600) -> None:
    existing_lines, _ = _read_env_file(path)
    seen: Set[str] = set()
    out_lines: List[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in updates:
                if k not in seen:
                    out_lines.append(f"{k}={updates[k]}")
                    seen.add(k)
                continue
        out_lines.append(line)
    for k, v in updates.items():
        if k not in seen:
            out_lines.append(f"{k}={v}")
            seen.add(k)
    content = "\n".join(out_lines).rstrip("\n") + "\n"
    _atomic_write_text(path, content, mode=mode)


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


# ── SSRF & URL Validation ────────────────────────────────────────────────────

def _ip_is_blocked(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # Unwrap IPv4-mapped IPv6 addresses (e.g. ::ffff:169.254.169.254)
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    for net in _BLOCKED_NETWORKS:
        if ip_obj.version == net.version and ip_obj in net:
            return True
    return False


def _parse_ip_literal(host: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    h = host.strip().strip("[]")
    if not h:
        return None
    # Strip IPv6 zone identifier if present (e.g. fe80::1%eth0)
    if "%" in h:
        h = h.split("%", 1)[0]
    try:
        return ipaddress.ip_address(h)
    except ValueError:
        pass
    # Catch integer / octal / hex IPv4 encodings (e.g. 2852039166 or 0xa9fea9fe)
    try:
        packed = socket.inet_aton(h)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def validate_backend_url(
    url: str, *, resolve_dns: bool = False
) -> Tuple[bool, str, str, str]:
    """Validate backend base_url against scheme, credentials, and SSRF blocklists.

    Returns (ok, normalized_url, error_code, error_message).
    """
    raw = (url or "").strip()
    if not raw or len(raw) > 2048:
        return False, "", "invalid_url", "base_url must be a non-empty http:// or https:// URL"

    try:
        parsed = urllib.parse.urlparse(raw)
    except Exception:
        return False, "", "invalid_url", "Malformed base_url"

    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        return False, "", "invalid_url", "Only http:// and https:// URLs are permitted"

    if parsed.username is not None or parsed.password is not None:
        return (
            False,
            "",
            "invalid_url",
            "Credentials must not be embedded in base_url; store API keys in keyring",
        )

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "", "invalid_url", "base_url must include a hostname"

    try:
        port = parsed.port
    except ValueError:
        return False, "", "invalid_url", "Invalid port in base_url"

    if host in _BLOCKED_HOSTNAMES or host.endswith(".google.internal"):
        return False, "", "ssrf_blocked", f"Blocked metadata/link-local host: {host}"

    lit_ip = _parse_ip_literal(host)
    if lit_ip is not None:
        if _ip_is_blocked(lit_ip):
            return False, "", "ssrf_blocked", f"Blocked metadata/link-local IP address: {host}"
    elif resolve_dns:
        try:
            infos = socket.getaddrinfo(host, port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
            for info in infos:
                addr = info[4][0]
                resolved = _parse_ip_literal(addr)
                if resolved is not None and _ip_is_blocked(resolved):
                    return (
                        False,
                        "",
                        "ssrf_blocked",
                        f"Host {host} resolves to blocked metadata/link-local address",
                    )
        except socket.gaierror:
            # Let the caller's probe report honest DNS/connection failure
            pass
        except Exception:
            pass

    normalized = raw.rstrip("/")
    return True, normalized, "", ""


def _is_local_or_mesh_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
    except Exception:
        return False
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    ip_obj = _parse_ip_literal(host)
    if ip_obj is None:
        return host.endswith(".local") or host.endswith(".ts.net")
    if ip_obj.is_loopback or ip_obj.is_private:
        return True
    # Tailscale CGNAT 100.64.0.0/10
    if isinstance(ip_obj, ipaddress.IPv4Address):
        if ip_obj in ipaddress.ip_network("100.64.0.0/10"):
            return True
    return False


def _is_loopback_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
    except Exception:
        return False
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    ip_obj = _parse_ip_literal(host)
    return bool(ip_obj is not None and ip_obj.is_loopback)


def _strip_v1_suffix(url: str) -> str:
    clean = (url or "").strip().rstrip("/")
    if clean.endswith("/v1"):
        return clean[:-3]
    return clean


# ── Write-Only Secret Keyring Integration (Zero Plaintext Storage) ───────────

def _list_adk_secret_names(home_dir: Path, *, refresh: bool = False) -> Set[str]:
    """List secret NAMES stored in OS keyring via `adk secret list`. Never reads values."""
    if _is_isolated_home(home_dir):
        with _CACHE_LOCK:
            return set(_ISOLATED_KEYRING_NAMES.get(str(home_dir), set()))

    cache_key = str(home_dir)
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _ADK_SECRETS_CACHE.get(cache_key)
        if hit and not refresh and (now - hit[0]) < ROSTER_CACHE_TTL_S:
            return set(hit[1])

    names: Set[str] = set()
    adk_bin = _which("adk", home_dir)
    if adk_bin:
        try:
            res = subprocess.run(
                [adk_bin, "secret", "list"],
                env=_env_for(home_dir),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if res.returncode == 0:
                for line in _strip_ansi(res.stdout).splitlines():
                    s = line.strip()
                    if (
                        not s
                        or s.startswith("Stored Secrets")
                        or s.startswith("=")
                        or s.startswith("-")
                        or " " in s
                    ):
                        continue
                    if re.match(r"^[A-Za-z0-9_.-]+$", s):
                        names.add(s)
        except Exception:
            pass

    with _CACHE_LOCK:
        _ADK_SECRETS_CACHE[cache_key] = (now, set(names))
    return names


def _store_secret_write_only(
    secret_key_name: str,
    api_key: str,
    home_dir: Path,
    secret_setter: Optional[Callable[[str, str], Tuple[bool, str]]] = None,
) -> Tuple[bool, str]:
    """Store an API key strictly via `adk secret set <KEY> --stdin` (or test hook).

    NEVER writes plaintext secrets to any JSON/config file and NEVER echoes `api_key`.
    """
    if not SECRET_KEY_RE.match(secret_key_name):
        return False, f"Invalid secret key name: {secret_key_name}"
    if not isinstance(api_key, str) or not api_key.strip():
        return False, "API key must be a non-empty string"

    if secret_setter is not None:
        try:
            ok, msg = secret_setter(secret_key_name, api_key.strip())
            if ok:
                with _CACHE_LOCK:
                    _ADK_SECRETS_CACHE.pop(str(home_dir), None)
                    if _is_isolated_home(home_dir):
                        _ISOLATED_KEYRING_NAMES.setdefault(str(home_dir), set()).add(secret_key_name)
            return bool(ok), str(msg or ("stored" if ok else "secret_setter failed"))
        except Exception:
            return False, "secret_setter raised an error"

    if _is_isolated_home(home_dir):
        # Isolated temp-HOME tests: record ONLY key name in memory (never value, never disk).
        with _CACHE_LOCK:
            _ISOLATED_KEYRING_NAMES.setdefault(str(home_dir), set()).add(secret_key_name)
        return True, "stored in isolated test keyring"

    adk_bin = _which("adk", home_dir)
    if not adk_bin:
        return False, "adk CLI not found on PATH; install adk to store secrets in OS keyring"

    try:
        res = subprocess.run(
            [adk_bin, "secret", "set", secret_key_name, "--stdin"],
            input=api_key.strip() + "\n",
            env=_env_for(home_dir),
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
        if res.returncode == 0:
            with _CACHE_LOCK:
                _ADK_SECRETS_CACHE.pop(str(home_dir), None)
            return True, "stored via adk secret set"
        err = _strip_ansi(res.stderr or res.stdout).strip()
        # Scrub any accidental echo just in case
        if api_key.strip() in err:
            err = "keyring write failed"
        return False, err[:240] or f"adk secret set exited {res.returncode}"
    except subprocess.TimeoutExpired:
        return False, "adk secret set timed out"
    except Exception:
        return False, "adk secret set failed"


def _default_secret_key_name(backend_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", backend_id.strip()).strip("_").upper()
    if not slug or not slug[0].isalpha():
        slug = f"B_{slug}"
    return f"AWNIX_BACKEND_{slug}_API_KEY"[:96]


def _key_is_configured(
    secret_key_name: str,
    stored_names: Set[str],
    backend_id: str,
    aither_cfg: Dict[str, Any],
) -> bool:
    if not secret_key_name:
        return True
    if secret_key_name in stored_names:
        return True
    if os.environ.get(secret_key_name, "").strip():
        return True
    # Aitherium Cloud may also be authenticated via platform config token
    if backend_id == "aitherium-cloud":
        tok = aither_cfg.get("token") or aither_cfg.get("access_token")
        if isinstance(tok, str) and tok.strip():
            return True
    return False


# ── `awsettings backends --json` & Mesh Peer Discovery ───────────────────────

def _read_awsettings_roster(home_dir: Path) -> List[Dict[str, Any]]:
    if _is_isolated_home(home_dir) and os.environ.get("AWNIX_BACKENDS_USE_HOST_ADK") != "1":
        return []
    cache_key = str(home_dir)
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _ROSTER_CACHE.get(cache_key)
        if hit and (now - hit[0]) < ROSTER_CACHE_TTL_S:
            return list(hit[1])

    out: List[Dict[str, Any]] = []
    bin_path = _which("awsettings", home_dir)
    if bin_path:
        try:
            res = subprocess.run(
                [bin_path, "backends", "--json"],
                env=_env_for(home_dir),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=2.5,
                check=False,
            )
            if res.returncode == 0 and res.stdout.strip():
                raw = json.loads(res.stdout)
                if isinstance(raw, list):
                    for item in raw:
                        if not isinstance(item, dict):
                            continue
                        out.append(
                            {
                                "id": str(item.get("id") or ""),
                                "launcher": str(item.get("launcher") or ""),
                                "model": str(item.get("model") or ""),
                                "base_url": str(item.get("base_url") or ""),
                                "source": str(item.get("source") or ""),
                                "launchable": bool(item.get("launchable", False)),
                                "hint": str(item.get("hint") or ""),
                            }
                        )
        except Exception:
            pass

    with _CACHE_LOCK:
        _ROSTER_CACHE[cache_key] = (now, list(out))
    return out


def _discover_mesh_peers(home_dir: Path, aither_cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Discover non-loopback AitherMesh LLM endpoints from config.json, fleet_nodes.json, mesh.json, mesh.env, and mesh_routes.json."""
    discovered: Dict[str, Dict[str, Any]] = {}
    candidate_urls: List[Tuple[str, str, str]] = []

    failover = aither_cfg.get("failover_inference_urls")
    if isinstance(failover, list):
        for u in failover:
            if isinstance(u, str) and u.strip():
                candidate_urls.append(("config.json failover", u.strip(), ""))

    for key in ("vision_inference_url", "peer_inference_url", "mesh_inference_url"):
        u = aither_cfg.get(key)
        if isinstance(u, str) and u.strip():
            candidate_urls.append((f"config.json {key}", u.strip(), ""))

    fleet_doc = _read_json(_aither_dir(home_dir) / "fleet_nodes.json")
    for node in (fleet_doc.get("nodes") or []):
        if not isinstance(node, dict):
            continue
        nid = str(node.get("id") or "").strip().lower()
        nlabel = str(node.get("label") or nid or "Mesh Peer").strip()
        nurl = str(node.get("url") or "").strip()
        if not nurl:
            continue
        p = urllib.parse.urlparse(nurl)
        host = (p.hostname or "").strip()
        if not host or host in ("127.0.0.1", "localhost", "::1"):
            continue
        if p.port == 10000:
            candidate_urls.append(("fleet_nodes.json", f"http://{host}:10000/v1", f"{nlabel} (:10000)"))
        elif "wsl" in nid or "5090" in nid:
            candidate_urls.append(("fleet_nodes.json", f"https://{host}:8001/v1", f"{nlabel} Genesis (:8001)"))
            candidate_urls.append(("fleet_nodes.json", f"https://{host}:8150/v1", f"{nlabel} Router (:8150)"))
        elif "spark" in nid or "dgx" in nid:
            candidate_urls.append(("fleet_nodes.json", f"http://{host}:8124/v1", f"{nlabel} Engineer (:8124)"))

    mesh_json = _read_json(_aither_dir(home_dir) / "mesh.json")
    _, mesh_env = _read_env_file(home_dir / ".config" / "awnix" / "mesh.env")
    host_5090 = str(mesh_env.get("AWNIX_5090_HOST") or mesh_json.get("gpu_host") or "").strip()
    if host_5090 and host_5090 not in ("127.0.0.1", "localhost"):
        candidate_urls.append(("mesh.env", f"https://{host_5090}:8001/v1", f"AitherMesh 5090 Genesis ({host_5090}:8001)"))
        candidate_urls.append(("mesh.env", f"https://{host_5090}:8150/v1", f"AitherMesh 5090 Router ({host_5090}:8150)"))
    host_spark = str(mesh_env.get("AWNIX_SPARK_HOST") or mesh_json.get("spark_host") or "").strip()
    if host_spark and host_spark not in ("127.0.0.1", "localhost"):
        candidate_urls.append(("mesh.env", f"http://{host_spark}:8124/v1", f"AitherMesh Spark ({host_spark}:8124)"))

    mesh_routes = _read_json(_mesh_routes_path(home_dir))
    routes = mesh_routes.get("routes")
    if isinstance(routes, dict):
        for svc, u in routes.items():
            if not isinstance(u, str) or not u.strip():
                continue
            low = str(svc).lower()
            if any(skip in low for skip in ("sana", "voice", "video", "blender", "media", "iris", "comfy", "dust")):
                continue
            if any(k in low for k in ("awzeal", "llm", "inference", "router", "ollama", "vllm")):
                candidate_urls.append((f"mesh_routes:{svc}", u.strip(), ""))

    for src, raw_url, custom_lbl in candidate_urls:
        ok, norm_url, _, _ = validate_backend_url(raw_url, resolve_dns=False)
        if not ok or _is_loopback_url(norm_url):
            continue
        if not _is_local_or_mesh_url(norm_url):
            continue
        parsed = urllib.parse.urlparse(norm_url)
        host = (parsed.hostname or "").lower()
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        slug = re.sub(r"[^a-z0-9]+", "-", f"mesh-{host}-{port}").strip("-")[:60]
        if slug in discovered or slug in BUILTIN_IDS:
            continue
        discovered[slug] = {
            "id": slug,
            "label": custom_lbl or f"AitherMesh Peer ({host}:{port})",
            "kind": "mesh",
            "group": "local_mesh",
            "provider": "mesh",
            "base_url": norm_url,
            "model": "auto",
            "models": ["auto"],
            "billing_badge": "$0 Sovereign Local",
            "cost_label": "$0 Mesh",
            "requires_key": False,
            "secret_key_name": "",
            "notes": f"Discovered from {src}.",
            "source": "mesh",
            "builtin": True,
        }

    return list(discovered.values())


# ── Fast Non-Blocking Probing ────────────────────────────────────────────────

def _tcp_probe(host: str, port: int, timeout: float) -> Tuple[bool, Optional[float], Optional[str]]:
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, round((time.monotonic() - t0) * 1000.0, 1), None
    except Exception as exc:
        return False, round((time.monotonic() - t0) * 1000.0, 1), str(exc)[:140]


def _extract_model_ids(payload: Any) -> List[str]:
    models: List[str] = []
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and item.get("id"):
                    models.append(str(item["id"]))
                elif isinstance(item, str) and item:
                    models.append(item)
        elif isinstance(payload.get("models"), list):
            for item in payload["models"]:
                if isinstance(item, dict) and (item.get("name") or item.get("id")):
                    models.append(str(item.get("name") or item.get("id")))
                elif isinstance(item, str) and item:
                    models.append(item)
    elif isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and item.get("id"):
                models.append(str(item["id"]))
            elif isinstance(item, str) and item:
                models.append(item)
    # Deduplicate preserving order
    seen: Set[str] = set()
    uniq: List[str] = []
    for m in models:
        if m and m not in seen:
            seen.add(m)
            uniq.append(m)
    return uniq[:64]


def _http_probe_endpoint(
    base_url: str, *, timeout: float = DEFAULT_PROBE_TIMEOUT_S
) -> Dict[str, Any]:
    """Non-blocking HTTP probe against `<base_url>/models` (with fallback to `/health`)."""
    ok, norm_url, err_code, err_msg = validate_backend_url(base_url, resolve_dns=True)
    if not ok:
        return {
            "ok": False,
            "http_status": 400,
            "reachable": False,
            "status_code": None,
            "latency_ms": None,
            "discovered_models": [],
            "error": err_code,
            "message": err_msg,
        }

    # Build probe URL candidates (OpenAI-compatible /models first)
    probe_urls = [f"{norm_url}/models"]
    if norm_url.endswith("/v1"):
        probe_urls.append(f"{norm_url[:-3]}/health")

    last_err: Optional[str] = None
    last_status: Optional[int] = None
    last_latency: Optional[float] = None

    for candidate in probe_urls:
        t0 = time.monotonic()
        req = urllib.request.Request(
            candidate,
            method="GET",
            headers={
                "Accept": "application/json",
                "User-Agent": "awnix-backends-api/1.0",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", None) or resp.getcode()
                body = resp.read(131072)
                latency = round((time.monotonic() - t0) * 1000.0, 1)
                discovered: List[str] = []
                try:
                    discovered = _extract_model_ids(json.loads(body.decode("utf-8", errors="replace")))
                except Exception:
                    pass
                return {
                    "ok": True,
                    "http_status": 200,
                    "reachable": True,
                    "status_code": int(status) if status is not None else 200,
                    "latency_ms": latency,
                    "discovered_models": discovered,
                    "error": None,
                }
        except urllib.error.HTTPError as exc:
            latency = round((time.monotonic() - t0) * 1000.0, 1)
            status = int(exc.code)
            last_status = status
            last_latency = latency
            # 401/403 from a cloud API (e.g. OpenAI/Anthropic/DeepSeek without auth header)
            # proves the endpoint IS reachable and serving TLS/HTTP; report reachable=True honestly.
            if status in (401, 403):
                return {
                    "ok": True,
                    "http_status": 200,
                    "reachable": True,
                    "status_code": status,
                    "latency_ms": latency,
                    "discovered_models": [],
                    "error": f"HTTP {status} (authentication required)",
                }
            last_err = f"HTTP {status}"
        except urllib.error.URLError as exc:
            last_latency = round((time.monotonic() - t0) * 1000.0, 1)
            reason = getattr(exc, "reason", exc)
            last_err = str(reason)[:160]
        except socket.timeout:
            last_latency = round((time.monotonic() - t0) * 1000.0, 1)
            last_err = f"timed out after {timeout:.1f}s"
        except Exception as exc:
            last_latency = round((time.monotonic() - t0) * 1000.0, 1)
            last_err = str(exc)[:160]

    return {
        "ok": True,
        "http_status": 200,
        "reachable": False,
        "status_code": last_status,
        "latency_ms": last_latency,
        "discovered_models": [],
        "error": last_err or "unreachable",
    }


def _quick_local_probe(base_url: str) -> Dict[str, Any]:
    """Fast cached loopback TCP + optional /models check (<80ms typical)."""
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _LOCAL_PROBE_CACHE.get(base_url)
        if hit and (now - hit[0]) < LOCAL_MODELS_CACHE_TTL_S:
            return dict(hit[1])

    parsed = urllib.parse.urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    reachable, latency_ms, err = _tcp_probe(host, port, timeout=LOCAL_TCP_TIMEOUT_S)
    discovered: List[str] = []
    status_code: Optional[int] = None

    if reachable:
        res = _http_probe_endpoint(base_url, timeout=LOCAL_MODELS_TIMEOUT_S)
        discovered = list(res.get("discovered_models") or [])
        status_code = res.get("status_code")
        if res.get("latency_ms") is not None:
            latency_ms = res["latency_ms"]
        err = res.get("error")

    entry = {
        "reachable": reachable,
        "status_code": status_code,
        "latency_ms": latency_ms,
        "discovered_models": discovered,
        "error": err,
    }
    with _CACHE_LOCK:
        _LOCAL_PROBE_CACHE[base_url] = (now, dict(entry))
    return entry


# ── State Assembly ───────────────────────────────────────────────────────────

def _infer_active_backend_id(
    backends_by_id: Dict[str, Dict[str, Any]],
    backends_cfg: Dict[str, Any],
    aither_cfg: Dict[str, Any],
    env_vals: Dict[str, str],
) -> str:
    explicit = str(backends_cfg.get("active_backend_id") or "").strip()
    if explicit and explicit in backends_by_id:
        return explicit

    url = (
        str(env_vals.get("AITHER_LLM_URL") or "").strip()
        or str(aither_cfg.get("inference_url") or "").strip()
    ).rstrip("/")
    if url:
        for bid, item in backends_by_id.items():
            if item["base_url"].rstrip("/") == url:
                return bid
        # Port/host heuristics
        if ":10000" in url:
            return "awzeal-local"
        if ":8150" in url:
            return "aither-router"
        if ":4000" in url:
            return "adk-awrouter"
        if ":11434" in url:
            return "ollama"
        if ":1234" in url:
            return "lmstudio"
        if ":8000" in url:
            return "vllm"
        if "lumo" in url.lower():
            return "proton-lumo"
        if "aitherium.com" in url.lower():
            return "aitherium-cloud"
    return "awzeal-local"


def _infer_routing_mode(
    active_backend: Dict[str, Any],
    backends_cfg: Dict[str, Any],
    env_vals: Dict[str, str],
) -> str:
    raw = str(backends_cfg.get("routing_mode") or "").strip().lower()
    if raw in VALID_ROUTING_MODES:
        return raw
    env_mode = str(env_vals.get("AITHER_ROUTING_MODE") or "").strip().lower()
    if env_mode in VALID_ROUTING_MODES:
        return env_mode
    offline = str(env_vals.get("AITHER_OFFLINE") or "").strip()
    if offline == "1":
        return "local_only"
    if active_backend.get("group") == "cloud_byok":
        return "cloud_primary"
    return "local_first"


def _compute_badges(
    routing_mode: str,
    active_backend: Dict[str, Any],
    fallback_backend: Optional[Dict[str, Any]],
) -> Tuple[str, str]:
    if routing_mode == "local_only":
        return "$0 Sovereign Local", "⚡ Local $0"
    if routing_mode == "hybrid_fusion":
        return "Hybrid", "⇄ Hybrid"
    if routing_mode == "local_first":
        if active_backend.get("group") == "local_mesh":
            if (
                fallback_backend is not None
                and fallback_backend.get("group") == "cloud_byok"
                and fallback_backend.get("configured")
            ):
                return "Hybrid", "⇄ Hybrid"
            return "$0 Sovereign Local", "⚡ Local $0"
    badge = str(active_backend.get("billing_badge") or "BYOK Cloud")
    if badge == "$0 Sovereign Local":
        return badge, "⚡ Local $0"
    if badge == "Hybrid":
        return badge, "⇄ Hybrid"
    return badge, "☁ Cloud"


def _load_catalog(
    home_dir: Path,
    secret_lister: Optional[Callable[[], Set[str]]] = None,
) -> Tuple[
    List[Dict[str, Any]],
    Dict[str, Dict[str, Any]],
    Dict[str, Any],
    Dict[str, Any],
    Dict[str, str],
]:
    backends_cfg = _read_json(_backends_json_path(home_dir))
    aither_cfg = _read_json(_config_json_path(home_dir))
    proton_cfg = _read_json(_proton_json_path(home_dir))
    posture_cfg = _read_json(_active_posture_path(home_dir))
    _, env_vals = _read_env_file(_env_file_path(home_dir))

    stored_names: Set[str] = set()
    if secret_lister is not None:
        try:
            stored_names = set(secret_lister() or set())
        except Exception:
            stored_names = set()
    else:
        stored_names = _list_adk_secret_names(home_dir)

    overrides = backends_cfg.get("overrides")
    if not isinstance(overrides, dict):
        overrides = {}

    custom_map = backends_cfg.get("custom")
    if not isinstance(custom_map, dict):
        custom_map = {}

    items: List[Dict[str, Any]] = []
    by_id: Dict[str, Dict[str, Any]] = {}

    # 1. Built-in presets
    for tmpl in BUILTIN_BACKENDS:
        bid = tmpl["id"]
        entry = {
            **tmpl,
            "models": list(tmpl.get("models") or []),
            "discovered_models": [],
            "builtin": True,
            "enabled": True,
            "source": "builtin",
            "api_format": str(tmpl.get("api_format") or "openai"),
            "tier_visibility": list(tmpl.get("tier_visibility") or ["aitheros", "uprizeos", "fairies"]),
            "reachable": None,
            "status": "unknown",
            "latency_ms": None,
        }
        # Live config-informed defaults
        if bid == "awzeal-local":
            raw_live_model = (
                str(posture_cfg.get("awzeal_model_id") or "").strip()
                or str(aither_cfg.get("model") or "").strip()
                or entry["model"]
            )
            live_model = normalize_local_model_id(raw_live_model, bid) or _LOCAL_DEFAULT_MODEL_ID
            entry["model"] = live_model
            if live_model and live_model not in entry["models"]:
                entry["models"].insert(0, live_model)
            loc_url = str(aither_cfg.get("local_inference_url") or "").strip()
            if loc_url:
                ok_u, norm_u, _, _ = validate_backend_url(loc_url)
                if ok_u:
                    entry["base_url"] = norm_u
        elif bid == "aitherium-cloud":
            gw_url = str(aither_cfg.get("gateway_inference_url") or "").strip()
            if gw_url:
                ok_u, norm_u, _, _ = validate_backend_url(gw_url)
                if ok_u:
                    entry["base_url"] = norm_u
        elif bid == "proton-lumo":
            lumo_url = str(proton_cfg.get("lumo_base_url") or "").strip()
            if lumo_url:
                ok_u, norm_u, _, _ = validate_backend_url(lumo_url)
                if ok_u:
                    entry["base_url"] = norm_u
            lumo_model = str(proton_cfg.get("lumo_default_model") or "").strip()
            if lumo_model:
                entry["model"] = lumo_model
                if lumo_model not in entry["models"]:
                    entry["models"].insert(0, lumo_model)

        # Apply non-secret user overrides from backends.json
        ov = overrides.get(bid)
        if isinstance(ov, dict):
            if ov.get("base_url"):
                ok_u, norm_u, _, _ = validate_backend_url(str(ov["base_url"]))
                if ok_u:
                    entry["base_url"] = norm_u
            if ov.get("model"):
                m = normalize_local_model_id(str(ov["model"]).strip(), bid)
                if m:
                    entry["model"] = m
                    if m not in entry["models"]:
                        entry["models"].insert(0, m)
            if ov.get("label"):
                entry["label"] = str(ov["label"]).strip()[:80]
            if "enabled" in ov:
                entry["enabled"] = bool(ov["enabled"])
            if ov.get("secret_key_name") and SECRET_KEY_RE.match(str(ov["secret_key_name"])):
                entry["secret_key_name"] = str(ov["secret_key_name"])

        items.append(entry)
        by_id[bid] = entry

    # 2. Discovered mesh peers
    for peer in _discover_mesh_peers(home_dir, aither_cfg):
        pid = peer["id"]
        if pid in by_id:
            continue
        ov = overrides.get(pid)
        if isinstance(ov, dict):
            if ov.get("label"):
                peer["label"] = str(ov["label"]).strip()[:80]
            if ov.get("model"):
                peer["model"] = str(ov["model"]).strip()
            if "enabled" in ov:
                peer["enabled"] = bool(ov["enabled"])
        peer.setdefault("discovered_models", [])
        peer.setdefault("enabled", True)
        peer.setdefault("reachable", None)
        peer.setdefault("status", "unknown")
        peer.setdefault("latency_ms", None)
        items.append(peer)
        by_id[pid] = peer

    # 3. User custom OpenAI-compatible endpoints
    for cid, raw in custom_map.items():
        if not isinstance(raw, dict):
            continue
        bid = str(raw.get("id") or cid).strip().lower()
        if not BACKEND_ID_RE.match(bid) or bid in BUILTIN_IDS:
            continue
        ok_u, norm_u, _, _ = validate_backend_url(str(raw.get("base_url") or ""))
        if not ok_u:
            continue
        kind = str(raw.get("kind") or "custom").strip().lower()
        if kind not in VALID_KINDS:
            kind = "custom"
        is_local = kind in ("local", "mesh") or _is_local_or_mesh_url(norm_u)
        group = "local_mesh" if is_local else "cloud_byok"
        requires_key = bool(raw.get("requires_key", not is_local))
        secret_key_name = str(raw.get("secret_key_name") or "").strip()
        if not secret_key_name or not SECRET_KEY_RE.match(secret_key_name):
            secret_key_name = _default_secret_key_name(bid) if requires_key else ""
        model = str(raw.get("model") or "default").strip() or "default"
        models = [model]
        billing_badge = "$0 Sovereign Local" if is_local else "BYOK Cloud"
        cost_label = "$0 Local" if is_local else "Custom BYOK"
        entry = {
            "id": bid,
            "label": str(raw.get("label") or bid).strip()[:80],
            "kind": kind,
            "group": group,
            "provider": "openai-compatible",
            "base_url": norm_u,
            "model": model,
            "models": models,
            "discovered_models": [],
            "billing_badge": billing_badge,
            "cost_label": cost_label,
            "requires_key": requires_key,
            "secret_key_name": secret_key_name,
            "api_format": str(raw.get("api_format") or "openai").strip().lower(),
            "tier_visibility": list(raw.get("tier_visibility") or ["aitheros", "uprizeos", "fairies"]),
            "notes": str(raw.get("notes") or "Custom OpenAI-compatible endpoint.").strip()[:200],
            "source": "custom",
            "builtin": False,
            "enabled": bool(raw.get("enabled", True)),
            "reachable": None,
            "status": "unknown",
            "latency_ms": None,
        }
        items.append(entry)
        by_id[bid] = entry

    # Compute key_configured & configured flags (NEVER reads secret values!)
    for item in items:
        if item["requires_key"]:
            kc = _key_is_configured(item["secret_key_name"], stored_names, item["id"], aither_cfg)
        else:
            kc = True
        item["key_configured"] = kc
        item["configured"] = bool(item["base_url"]) and (not item["requires_key"] or kc)
        if item["requires_key"] and not kc:
            item["status"] = "needs_key"
        elif item["configured"]:
            item["status"] = "configured"

    return items, by_id, backends_cfg, aither_cfg, env_vals


# ── Public API ───────────────────────────────────────────────────────────────

def list_backends(
    probe: bool = False,
    home: Optional[Any] = None,
    secret_lister: Optional[Callable[[], Set[str]]] = None,
) -> Dict[str, Any]:
    """Return full live Local / Mesh / Cloud / BYOK / Custom backend inventory."""
    try:
        home_dir = _home_path(home)
        # Kick off awsettings roster fetch concurrently with keyring + catalog loading
        roster_fut: Optional[concurrent.futures.Future[List[Dict[str, Any]]]] = None
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)
        try:
            roster_fut = pool.submit(_read_awsettings_roster, home_dir)
            items, by_id, backends_cfg, aither_cfg, env_vals = _load_catalog(
                home_dir, secret_lister=secret_lister
            )

            active_id = _infer_active_backend_id(by_id, backends_cfg, aither_cfg, env_vals)
            active_item = by_id.get(active_id) or items[0]
            active_id = active_item["id"]

            fallback_id = str(backends_cfg.get("fallback_backend_id") or "").strip()
            if fallback_id and fallback_id not in by_id:
                fallback_id = ""
            if not fallback_id and "aither-router" in by_id and active_id != "aither-router":
                fallback_id = "aither-router"
            fallback_item = by_id.get(fallback_id) if fallback_id else None

            routing_mode = _infer_routing_mode(active_item, backends_cfg, env_vals)
            fusion_preset = str(backends_cfg.get("fusion_preset") or "").strip().lower()
            if fusion_preset not in VALID_FUSION_PRESETS:
                fusion_preset = "sovereign" if routing_mode == "local_only" else "balanced"

            # Probe endpoints in parallel (fast loopback check always; full probe when probe=True)
            targets: List[Dict[str, Any]] = []
            if probe:
                for item in items:
                    if not item["enabled"]:
                        continue
                    if item["group"] == "local_mesh" or item["id"] == active_id or item["configured"]:
                        targets.append(item)
            else:
                # Fast loopback-only TCP/models check (skipped for isolated tests unless probe=True)
                if not _is_isolated_home(home_dir):
                    for item in items:
                        if item["enabled"] and _is_loopback_url(item["base_url"]):
                            targets.append(item)

            if targets:
                def _do_probe(it: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
                    if probe:
                        return it["id"], _http_probe_endpoint(it["base_url"], timeout=DEFAULT_PROBE_TIMEOUT_S)
                    return it["id"], _quick_local_probe(it["base_url"])

                futs = [pool.submit(_do_probe, it) for it in targets]
                for fut in concurrent.futures.as_completed(futs, timeout=2.5):
                    try:
                        bid, pres = fut.result()
                    except Exception:
                        continue
                    target = by_id.get(bid)
                    if not target:
                        continue
                    target["reachable"] = bool(pres.get("reachable"))
                    target["latency_ms"] = pres.get("latency_ms")
                    disc = list(pres.get("discovered_models") or [])
                    target["discovered_models"] = disc
                    for m in disc:
                        if m not in target["models"]:
                            target["models"].append(m)
                    if bid == "awzeal-local" and disc:
                        canonical_disc = [
                            m for m in disc
                            if str(m).strip().lower() not in _JUNK_DISCOVERED_MODELS
                        ]
                        live_primary = canonical_disc[0] if canonical_disc else disc[0]
                        if live_primary:
                            target["model"] = live_primary
                            if live_primary not in target["models"]:
                                target["models"].insert(0, live_primary)
                    if target["reachable"]:
                        target["status"] = "online"
                    elif target["requires_key"] and not target["key_configured"]:
                        target["status"] = "needs_key"
                    else:
                        target["status"] = "offline"

            awsettings_roster: List[Dict[str, Any]] = []
            if roster_fut is not None:
                try:
                    awsettings_roster = roster_fut.result(timeout=2.6)
                except Exception:
                    awsettings_roster = []
        finally:
            pool.shutdown(wait=False)

        # Mark active & fallback flags and resolve active model
        raw_active_model = (
            str(backends_cfg.get("active_model") or "").strip()
            or (str(aither_cfg.get("model") or "").strip() if active_id == "awzeal-local" else "")
            or str(active_item.get("model") or "")
        )
        active_model = normalize_local_model_id(raw_active_model, active_id)
        if active_id == "awzeal-local" and active_item["discovered_models"]:
            canonical_disc = [
                m for m in active_item["discovered_models"]
                if str(m).strip().lower() not in _JUNK_DISCOVERED_MODELS
            ]
            live_primary = canonical_disc[0] if canonical_disc else active_item["discovered_models"][0]
            if live_primary and (not active_model or active_model not in active_item["discovered_models"]):
                active_model = live_primary
        if not active_model and active_item["discovered_models"]:
            active_model = active_item["discovered_models"][0]

        for item in items:
            item["active"] = item["id"] == active_id
            item["is_fallback"] = bool(fallback_id and item["id"] == fallback_id)

        billing_badge, dock_badge = _compute_badges(routing_mode, active_item, fallback_item)

        local_count = sum(1 for i in items if i["group"] == "local_mesh")
        cloud_count = sum(1 for i in items if i["group"] == "cloud_byok")
        custom_count = sum(1 for i in items if not i["builtin"])
        reachable_count = sum(1 for i in items if i["reachable"] is True)
        configured_count = sum(1 for i in items if i["configured"])

        # Enrich with canonical model-router telemetry, OS-tier policy & task-class preview
        router_meta: Dict[str, Any] = {}
        try:
            import importlib.util as _ilu
            _rmod_path = Path(__file__).resolve().parent / "awnix_model_router.py"
            if _rmod_path.is_file():
                _rspec = _ilu.spec_from_file_location("awnix_model_router_shared", str(_rmod_path))
                if _rspec and _rspec.loader:
                    _rmod = _ilu.module_from_spec(_rspec)
                    _rspec.loader.exec_module(_rmod)
                    _os_tier = _rmod.resolve_os_tier(home_dir)
                    _tpol = _rmod.get_tier_policy(_os_tier, home=home_dir)
                    _tele = _rmod.get_live_telemetry(home_dir, force=False, probe_mesh=bool(probe))
                    router_meta = {
                        "os_tier": _os_tier,
                        "tier_policy": {
                            "os_tier": _tpol.get("os_tier"),
                            "label": _tpol.get("label"),
                            "default_lane": _tpol.get("default_lane"),
                            "routing_mode": _tpol.get("routing_mode"),
                            "max_tier_auto": _tpol.get("max_tier_auto"),
                            "allow_cloud_byok": _tpol.get("allow_cloud_byok"),
                            "allow_mesh_burst": _tpol.get("allow_mesh_burst"),
                            "allow_edge_workers": _tpol.get("allow_edge_workers"),
                            "allow_microagent_swarms": _tpol.get("allow_microagent_swarms"),
                            "vram_guard": _tpol.get("vram_guard"),
                            "privacy_guard": _tpol.get("privacy_guard"),
                        },
                        "vram_telemetry": {
                            "vram_used_mb": _tele.get("vram_used_mb"),
                            "vram_free_mb": _tele.get("vram_free_mb"),
                            "vram_total_mb": _tele.get("vram_total_mb"),
                            "vram_pressure": bool(_tele.get("vram_pressure")),
                            "gpu_leased": bool(_tele.get("gpu_leased")),
                            "local_slots_active": _tele.get("local_slots_active", 0),
                            "local_slots_total": _tele.get("local_slots_total", 0),
                            "local_vision_ready": bool(_tele.get("local_vision_ready")),
                            "local_audio_ready": bool(_tele.get("local_audio_ready")),
                        },
                        "task_routing_preview": [
                            {
                                k: _r.get(k)
                                for k in ("task_class", "tier", "tier_name", "backend_id", "model", "cost_badge", "cloud_egress", "fallback_reason")
                            }
                            for _r in (
                                _rmod.select_route(tc, os_tier=_os_tier, home=home_dir, telemetry=_tele, secret_lister=secret_lister)
                                for tc in ("os_control", "swarm_micro", "edge_worker", "voice_turn", "computer_use_vision", "enterprise_reasoning")
                            )
                        ],
                        "usage_summary": _rmod.get_usage_summary(home_dir),
                    }
        except Exception:
            router_meta = {}

        return {
            "ok": True,
            "http_status": 200,
            "schema_version": SCHEMA_VERSION,
            "active_backend_id": active_id,
            "active_backend_label": active_item["label"],
            "active_model": active_model,
            "active_base_url": active_item["base_url"],
            "fallback_backend_id": fallback_id,
            "routing_mode": routing_mode,
            "fusion_preset": fusion_preset,
            "billing_badge": billing_badge,
            "dock_badge": dock_badge,
            "local_only_enforced": bool(routing_mode == "local_only"),
            "blocked_providers": sorted(BLOCKED_PROVIDERS),
            "routing_modes": ROUTING_MODES_META,
            "fusion_presets": FUSION_PRESETS_META,
            **router_meta,
            "counts": {
                "total": len(items),
                "local_mesh": local_count,
                "cloud_byok": cloud_count,
                "custom": custom_count,
                "reachable": reachable_count,
                "configured": configured_count,
            },
            "backends": items,
            "awsettings_roster": awsettings_roster,
            "config_paths": {
                "backends_json": str(_backends_json_path(home_dir)),
                "config_json": str(_config_json_path(home_dir)),
                "env_file": str(_env_file_path(home_dir)),
            },
            "probed": bool(probe),
            "ts": _utc_now(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "http_status": 500,
            "error": "internal_error",
            "message": str(exc)[:240],
        }


def _sync_proton_lumo(
    home_dir: Path,
    *,
    enabled: Optional[bool],
    model: Optional[str],
    base_url: Optional[str],
) -> bool:
    """Sync Proton Lumo configuration via `awsettings proton set` + ~/.aither/proton.json."""
    synced = False
    if not _is_isolated_home(home_dir):
        awsettings_bin = _which("awsettings", home_dir)
        if awsettings_bin:
            cmds: List[List[str]] = []
            if enabled is not None:
                cmds.append([awsettings_bin, "proton", "set", "lumo_enabled", "true" if enabled else "false"])
            else:
                cmds.append([awsettings_bin, "proton", "set", "lumo_enabled", "true"])
            if model:
                cmds.append([awsettings_bin, "proton", "set", "lumo_default_model", model])
            if base_url:
                cmds.append([awsettings_bin, "proton", "set", "lumo_base_url", base_url])
            for argv in cmds:
                try:
                    r = subprocess.run(
                        argv,
                        env=_env_for(home_dir),
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=4.0,
                        check=False,
                    )
                    if r.returncode == 0:
                        synced = True
                except Exception:
                    pass

    # Also keep ~/.aither/proton.json aligned (safe metadata only, zero secrets)
    try:
        p_path = _proton_json_path(home_dir)
        p_data = _read_json(p_path)
        p_data.setdefault("version", 1)
        p_data["lumo_enabled"] = True if enabled is None else bool(enabled)
        if model:
            p_data["lumo_default_model"] = model
        if base_url:
            p_data["lumo_base_url"] = base_url
        _atomic_write_json(p_path, p_data, mode=0o600)
        synced = True
    except Exception:
        pass
    return synced


def configure_backend(
    backend_id: str,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    api_key: Optional[str] = None,
    label: Optional[str] = None,
    kind: Optional[str] = None,
    enabled: Optional[bool] = None,
    home: Optional[Any] = None,
    secret_setter: Optional[Callable[[str, str], Tuple[bool, str]]] = None,
    secret_lister: Optional[Callable[[], Set[str]]] = None,
) -> Dict[str, Any]:
    """Configure a built-in backend or register/update a custom OpenAI-compatible endpoint.

    Write-only `api_key` is stored strictly via `adk secret set <KEY_NAME> --stdin`
    (or `secret_setter` hook), NEVER persisted into JSON and NEVER echoed back.
    """
    try:
        bid = (backend_id or "").strip().lower()
        if not BACKEND_ID_RE.match(bid):
            return {
                "ok": False,
                "http_status": 400,
                "error": "invalid_backend_id",
                "message": "backend_id must match ^[a-z0-9][a-z0-9._-]{0,63}$",
                "backend_id": bid,
            }
        if (
            is_blocked_provider(bid)
            or is_blocked_provider(base_url)
            or is_blocked_provider(model)
        ):
            return {
                "ok": False,
                "http_status": 403,
                "error": "provider_blocked",
                "message": "Anthropic/Claude is permanently blocked across AitherMesh policy.",
                "backend_id": bid,
            }

        home_dir = _home_path(home)
        _, by_id, backends_cfg, _, _ = _load_catalog(home_dir, secret_lister=secret_lister)
        existing = by_id.get(bid)
        is_builtin = bid in BUILTIN_IDS or (existing is not None and existing.get("builtin", False))

        # Validate URL when provided (required when creating a brand-new custom backend)
        norm_url: Optional[str] = None
        if base_url is not None and str(base_url).strip():
            ok_u, norm_u, err_code, err_msg = validate_backend_url(str(base_url), resolve_dns=False)
            if not ok_u:
                return {
                    "ok": False,
                    "http_status": 400,
                    "error": err_code,
                    "message": err_msg,
                    "backend_id": bid,
                }
            norm_url = norm_u
        elif existing is None:
            return {
                "ok": False,
                "http_status": 400,
                "error": "invalid_url",
                "message": "base_url is required when adding a custom backend",
                "backend_id": bid,
            }

        # Validate kind if provided
        clean_kind: Optional[str] = None
        if kind is not None and str(kind).strip():
            k = str(kind).strip().lower()
            if k not in VALID_KINDS:
                return {
                    "ok": False,
                    "http_status": 400,
                    "error": "invalid_kind",
                    "message": f"kind must be one of {', '.join(VALID_KINDS)}",
                    "backend_id": bid,
                }
            clean_kind = k

        # Determine secret_key_name
        if existing is not None and existing.get("secret_key_name"):
            secret_key_name = str(existing["secret_key_name"])
        elif is_builtin and existing is not None and not existing.get("requires_key"):
            secret_key_name = _default_secret_key_name(bid) if (api_key and str(api_key).strip()) else ""
        else:
            effective_url = norm_url or (existing["base_url"] if existing else "")
            is_loc = (clean_kind in ("local", "mesh")) or _is_local_or_mesh_url(effective_url)
            if api_key and str(api_key).strip():
                secret_key_name = _default_secret_key_name(bid)
            elif not is_loc:
                secret_key_name = _default_secret_key_name(bid)
            else:
                secret_key_name = ""

        # Store API key write-only BEFORE mutating metadata; never persist plaintext
        key_stored = False
        if api_key is not None and str(api_key).strip():
            if not secret_key_name:
                secret_key_name = _default_secret_key_name(bid)
            ok_s, msg_s = _store_secret_write_only(
                secret_key_name, str(api_key), home_dir, secret_setter=secret_setter
            )
            if not ok_s:
                return {
                    "ok": False,
                    "http_status": 400,
                    "error": "secret_store_failed",
                    "message": msg_s,
                    "backend_id": bid,
                    "secret_key_name": secret_key_name,
                    "key_configured": False,
                }
            key_stored = True

        # Persist non-secret metadata into ~/.aither/backends.json (0600)
        backends_cfg = dict(backends_cfg)
        backends_cfg["version"] = SCHEMA_VERSION
        backends_cfg["updated_at"] = _utc_now()

        if is_builtin:
            overrides = dict(backends_cfg.get("overrides") or {})
            ov = dict(overrides.get(bid) or {})
            if norm_url:
                ov["base_url"] = norm_url
            if model is not None and str(model).strip():
                ov["model"] = normalize_local_model_id(str(model).strip()[:120], bid)
            if label is not None and str(label).strip():
                ov["label"] = str(label).strip()[:80]
            if enabled is not None:
                ov["enabled"] = bool(enabled)
            if secret_key_name:
                ov["secret_key_name"] = secret_key_name
            # Defensive scrub: never allow secret keys in metadata
            for forbidden in ("api_key", "apikey", "secret", "token", "password"):
                ov.pop(forbidden, None)
            overrides[bid] = ov
            backends_cfg["overrides"] = overrides
        else:
            custom_map = dict(backends_cfg.get("custom") or {})
            prev = dict(custom_map.get(bid) or {})
            eff_url = norm_url or str(prev.get("base_url") or "")
            eff_kind = clean_kind or str(prev.get("kind") or "custom")
            is_loc = eff_kind in ("local", "mesh") or _is_local_or_mesh_url(eff_url)
            rec = {
                "id": bid,
                "label": (
                    str(label).strip()[:80]
                    if (label is not None and str(label).strip())
                    else str(prev.get("label") or bid)
                ),
                "kind": eff_kind,
                "base_url": eff_url,
                "model": (
                    str(model).strip()[:120]
                    if (model is not None and str(model).strip())
                    else str(prev.get("model") or "default")
                ),
                "enabled": bool(prev.get("enabled", True)) if enabled is None else bool(enabled),
                "requires_key": bool(prev.get("requires_key", (not is_loc) or key_stored)),
                "secret_key_name": secret_key_name,
            }
            for forbidden in ("api_key", "apikey", "secret", "token", "password"):
                rec.pop(forbidden, None)
            custom_map[bid] = rec
            backends_cfg["custom"] = custom_map

        _atomic_write_json(_backends_json_path(home_dir), backends_cfg, mode=0o600)

        proton_synced = False
        if bid == "proton-lumo":
            proton_synced = _sync_proton_lumo(
                home_dir,
                enabled=enabled,
                model=(str(model).strip() if model else None),
                base_url=norm_url,
            )

        # Invalidate loopback probe cache for this URL
        if norm_url:
            with _CACHE_LOCK:
                _LOCAL_PROBE_CACHE.pop(norm_url, None)

        refreshed = list_backends(probe=False, home=home_dir, secret_lister=secret_lister)
        updated_item = next(
            (b for b in refreshed.get("backends", []) if b["id"] == bid), None
        )
        return {
            "ok": True,
            "http_status": 200,
            "backend_id": bid,
            "backend": updated_item,
            "key_configured": bool(updated_item["key_configured"]) if updated_item else key_stored,
            "secret_key_name": secret_key_name,
            "key_stored": key_stored,
            "proton_synced": proton_synced,
        }
    except Exception as exc:
        return {
            "ok": False,
            "http_status": 500,
            "error": "configure_failed",
            "message": str(exc)[:240],
            "backend_id": str(backend_id or ""),
        }


def switch_backend(
    backend_id: Optional[str] = None,
    model: Optional[str] = None,
    routing_mode: Optional[str] = None,
    fallback_backend_id: Optional[str] = None,
    fusion_preset: Optional[str] = None,
    dry_run: bool = False,
    allow_unconfigured: bool = False,
    home: Optional[Any] = None,
    secret_lister: Optional[Callable[[], Set[str]]] = None,
) -> Dict[str, Any]:
    """Atomically switch active backend, model, routing mode, fallback, or fusion preset."""
    try:
        home_dir = _home_path(home)
        items, by_id, backends_cfg, aither_cfg, env_vals = _load_catalog(
            home_dir, secret_lister=secret_lister
        )

        cur_active_id = _infer_active_backend_id(by_id, backends_cfg, aither_cfg, env_vals)
        cur_active = by_id.get(cur_active_id) or items[0]
        cur_mode = _infer_routing_mode(cur_active, backends_cfg, env_vals)

        # Permanent mesh policy blocklist check
        if (
            is_blocked_provider(backend_id)
            or is_blocked_provider(model)
            or is_blocked_provider(fallback_backend_id)
        ):
            return {
                "ok": False,
                "http_status": 403,
                "error": "provider_blocked",
                "message": "Anthropic/Claude is permanently blocked across AitherMesh policy.",
                "backend_id": str(backend_id or ""),
            }

        # Validate backend_id
        if backend_id is not None and str(backend_id).strip():
            target_id = str(backend_id).strip().lower()
            if target_id not in by_id:
                return {
                    "ok": False,
                    "http_status": 404,
                    "error": "not_found",
                    "message": f"Unknown backend_id: {target_id}",
                    "backend_id": target_id,
                }
        else:
            target_id = cur_active["id"]

        target = by_id[target_id]

        # Validate routing_mode
        if routing_mode is not None and str(routing_mode).strip():
            target_mode = str(routing_mode).strip().lower()
            if target_mode not in VALID_ROUTING_MODES:
                return {
                    "ok": False,
                    "http_status": 400,
                    "error": "invalid_routing_mode",
                    "message": f"routing_mode must be one of {', '.join(VALID_ROUTING_MODES)}",
                }
        else:
            target_mode = cur_mode

        # Validate fusion_preset
        if fusion_preset is not None and str(fusion_preset).strip():
            target_fusion = str(fusion_preset).strip().lower()
            if target_fusion not in VALID_FUSION_PRESETS:
                return {
                    "ok": False,
                    "http_status": 400,
                    "error": "invalid_fusion_preset",
                    "message": f"fusion_preset must be one of {', '.join(VALID_FUSION_PRESETS)}",
                }
        else:
            existing_fusion = str(backends_cfg.get("fusion_preset") or "").strip().lower()
            target_fusion = (
                existing_fusion
                if existing_fusion in VALID_FUSION_PRESETS
                else ("sovereign" if target_mode == "local_only" else "balanced")
            )

        # Validate fallback_backend_id
        if fallback_backend_id is not None:
            fb_clean = str(fallback_backend_id).strip().lower()
            if fb_clean and fb_clean not in by_id:
                return {
                    "ok": False,
                    "http_status": 404,
                    "error": "fallback_not_found",
                    "message": f"Unknown fallback_backend_id: {fb_clean}",
                }
            target_fallback = fb_clean
        else:
            target_fallback = str(backends_cfg.get("fallback_backend_id") or "").strip()
            if target_fallback and target_fallback not in by_id:
                target_fallback = ""

        # Refuse switching to unconfigured cloud backend under cloud_primary without key
        warning: Optional[str] = None
        if target["requires_key"] and not target["key_configured"]:
            if target_mode == "cloud_primary" and not allow_unconfigured:
                return {
                    "ok": False,
                    "http_status": 400,
                    "error": "key_required",
                    "message": (
                        f"API key ({target['secret_key_name']}) must be configured in keyring "
                        f"before activating {target['label']} in Cloud Primary mode."
                    ),
                    "backend_id": target_id,
                    "secret_key_name": target["secret_key_name"],
                    "requires_key": True,
                    "key_configured": False,
                }
            warning = (
                f"{target['label']} has no API key configured yet ({target['secret_key_name']}); "
                "set one in keyring before sending cloud requests."
            )

        # Resolve model (map posture slugs -> real OpenAI model IDs for :10000/:8150)
        if model is not None and str(model).strip():
            target_model = normalize_local_model_id(str(model).strip()[:120], target_id)
        elif backend_id is not None and target_id != cur_active["id"]:
            target_model = normalize_local_model_id(str(target.get("model") or ""), target_id)
        else:
            target_model = normalize_local_model_id(
                str(backends_cfg.get("active_model") or "").strip()
                or str(target.get("model") or ""),
                target_id,
            )

        fallback_item = by_id.get(target_fallback) if target_fallback else None
        billing_badge, dock_badge = _compute_badges(target_mode, target, fallback_item)
        local_only_enforced = target_mode == "local_only"

        # Compute local LLM URL preservation
        if target["group"] == "local_mesh":
            local_llm_url = _strip_v1_suffix(target["base_url"])
        else:
            awzeal = by_id.get("awzeal-local")
            local_llm_url = (
                str(env_vals.get("AITHER_LOCAL_LLM_URL") or "").strip()
                or (_strip_v1_suffix(awzeal["base_url"]) if awzeal else "http://127.0.0.1:10000")
            )

        updated_files: List[str] = []
        if not dry_run:
            # 1. ~/.aither/backends.json (0600, metadata only)
            new_bcfg = dict(backends_cfg)
            new_bcfg["version"] = SCHEMA_VERSION
            new_bcfg["active_backend_id"] = target_id
            new_bcfg["active_model"] = target_model
            new_bcfg["fallback_backend_id"] = target_fallback
            new_bcfg["routing_mode"] = target_mode
            new_bcfg["fusion_preset"] = target_fusion
            new_bcfg["updated_at"] = _utc_now()
            b_path = _backends_json_path(home_dir)
            _atomic_write_json(b_path, new_bcfg, mode=0o600)
            updated_files.append(str(b_path))

            # 2. ~/.aither/config.json (preserve ALL existing keys!)
            new_acfg = dict(aither_cfg)
            new_acfg["inference_url"] = target["base_url"]
            if target_model:
                new_acfg["model"] = target_model
                new_acfg["inference_model"] = target_model
            if fallback_item:
                new_acfg["fallback_inference_url"] = fallback_item["base_url"]
            elif "fallback_inference_url" in new_acfg and fallback_backend_id == "":
                new_acfg.pop("fallback_inference_url", None)
            c_path = _config_json_path(home_dir)
            _atomic_write_json(c_path, new_acfg, mode=0o600)
            updated_files.append(str(c_path))

            # 3. ~/.aither/awsh-llm-resolved.env
            env_updates = {
                "AITHER_LLM_URL": target["base_url"],
                "AITHER_LLM_BASE_URL": target["base_url"],
                "AITHER_LOCAL_LLM_URL": local_llm_url,
                "AITHER_OFFLINE": "1" if local_only_enforced else "0",
                "AITHER_ROUTING_MODE": target_mode,
                "AITHER_FUSION_PRESET": target_fusion,
            }
            if target_model:
                env_updates["AITHER_LLM_MODEL"] = target_model
                env_updates["AITHER_MODEL"] = target_model
            e_path = _env_file_path(home_dir)
            _write_env_updates(e_path, env_updates, mode=0o600)
            updated_files.append(str(e_path))

        res: Dict[str, Any] = {
            "ok": True,
            "http_status": 200,
            "dry_run": bool(dry_run),
            "active_backend_id": target_id,
            "active_backend_label": target["label"],
            "active_model": target_model,
            "active_base_url": target["base_url"],
            "fallback_backend_id": target_fallback,
            "routing_mode": target_mode,
            "fusion_preset": target_fusion,
            "billing_badge": billing_badge,
            "dock_badge": dock_badge,
            "local_only_enforced": local_only_enforced,
            "updated_files": updated_files,
        }
        if warning:
            res["warning"] = warning
        return res
    except Exception as exc:
        return {
            "ok": False,
            "http_status": 500,
            "error": "switch_failed",
            "message": str(exc)[:240],
        }


def probe_backend(
    backend_id: str,
    home: Optional[Any] = None,
    timeout: float = DEFAULT_PROBE_TIMEOUT_S,
    secret_lister: Optional[Callable[[], Set[str]]] = None,
) -> Dict[str, Any]:
    """Fast non-blocking probe (<=2s timeout) for a single backend."""
    try:
        bid = (backend_id or "").strip().lower()
        if not bid:
            return {
                "ok": False,
                "http_status": 400,
                "backend_id": "",
                "reachable": False,
                "status_code": None,
                "latency_ms": None,
                "discovered_models": [],
                "error": "invalid_backend_id",
            }
        home_dir = _home_path(home)
        _, by_id, _, _, _ = _load_catalog(home_dir, secret_lister=secret_lister)
        item = by_id.get(bid)
        if not item:
            return {
                "ok": False,
                "http_status": 404,
                "backend_id": bid,
                "reachable": False,
                "status_code": None,
                "latency_ms": None,
                "discovered_models": [],
                "error": "not_found",
                "message": f"Unknown backend_id: {bid}",
            }

        eff_timeout = max(0.2, min(float(timeout), 2.0))
        pres = _http_probe_endpoint(item["base_url"], timeout=eff_timeout)
        with _CACHE_LOCK:
            if pres.get("ok"):
                _LOCAL_PROBE_CACHE[item["base_url"]] = (
                    time.monotonic(),
                    {
                        "reachable": bool(pres.get("reachable")),
                        "status_code": pres.get("status_code"),
                        "latency_ms": pres.get("latency_ms"),
                        "discovered_models": list(pres.get("discovered_models") or []),
                        "error": pres.get("error"),
                    },
                )
        return {
            **pres,
            "backend_id": bid,
            "base_url": item["base_url"],
        }
    except Exception as exc:
        return {
            "ok": False,
            "http_status": 500,
            "backend_id": str(backend_id or ""),
            "reachable": False,
            "status_code": None,
            "latency_ms": None,
            "discovered_models": [],
            "error": str(exc)[:200],
        }


def delete_custom_backend(
    backend_id: str,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Delete a user-defined custom backend. Returns 400 on built-in presets."""
    try:
        bid = (backend_id or "").strip().lower()
        if not BACKEND_ID_RE.match(bid):
            return {
                "ok": False,
                "http_status": 400,
                "deleted": False,
                "error": "invalid_backend_id",
                "message": "Invalid backend_id",
                "backend_id": bid,
            }
        if bid in BUILTIN_IDS:
            return {
                "ok": False,
                "http_status": 400,
                "deleted": False,
                "error": "builtin_protected",
                "message": f"Cannot delete built-in backend preset: {bid}",
                "backend_id": bid,
            }

        home_dir = _home_path(home)
        b_path = _backends_json_path(home_dir)
        backends_cfg = _read_json(b_path)
        custom_map = dict(backends_cfg.get("custom") or {})
        if bid not in custom_map:
            return {
                "ok": False,
                "http_status": 404,
                "deleted": False,
                "error": "not_found",
                "message": f"Custom backend not found: {bid}",
                "backend_id": bid,
            }

        custom_map.pop(bid, None)
        backends_cfg["custom"] = custom_map
        reverted_active = str(backends_cfg.get("active_backend_id") or "awzeal-local")
        if reverted_active == bid:
            reverted_active = "awzeal-local"
            backends_cfg["active_backend_id"] = reverted_active
        if backends_cfg.get("fallback_backend_id") == bid:
            backends_cfg["fallback_backend_id"] = ""
        backends_cfg["updated_at"] = _utc_now()
        _atomic_write_json(b_path, backends_cfg, mode=0o600)

        return {
            "ok": True,
            "http_status": 200,
            "deleted": True,
            "backend_id": bid,
            "active_backend_id": reverted_active,
        }
    except Exception as exc:
        return {
            "ok": False,
            "http_status": 500,
            "deleted": False,
            "error": "delete_failed",
            "message": str(exc)[:240],
            "backend_id": str(backend_id or ""),
        }


def route_task(
    task_class: str = "actionbar_intent",
    *,
    os_tier: Optional[str] = None,
    needs_vision: Optional[bool] = None,
    needs_audio: Optional[bool] = None,
    token_estimate: int = 0,
    routing_mode: Optional[str] = None,
    probe: bool = False,
    home: Optional[Any] = None,
    secret_lister: Optional[Callable[[], Set[str]]] = None,
) -> Dict[str, Any]:
    """Delegate task-class model routing to canonical `awnix_model_router.select_route()`."""
    try:
        import importlib.util as _ilu
        rmod_path = Path(__file__).resolve().parent / "awnix_model_router.py"
        if not rmod_path.is_file():
            return {"ok": False, "http_status": 503, "error": "model_router_unavailable"}
        spec = _ilu.spec_from_file_location("awnix_model_router_shared", str(rmod_path))
        if not spec or not spec.loader:
            return {"ok": False, "http_status": 503, "error": "model_router_unavailable"}
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        res = mod.select_route(
            task_class,
            os_tier=os_tier,
            needs_vision=needs_vision,
            needs_audio=needs_audio,
            token_estimate=token_estimate,
            routing_mode=routing_mode,
            probe=probe,
            home=home,
            secret_lister=secret_lister,
        )
        res.setdefault("http_status", 200 if res.get("ok") else (403 if res.get("blocked") else 400))
        return res
    except Exception as exc:
        return {"ok": False, "http_status": 500, "error": "route_failed", "message": str(exc)[:240]}


def get_usage_summary(home: Optional[Any] = None) -> Dict[str, Any]:
    """Return rolling usage, quota, worker & microswarm telemetry via awnix_model_router."""
    try:
        import importlib.util as _ilu
        rmod_path = Path(__file__).resolve().parent / "awnix_model_router.py"
        if not rmod_path.is_file():
            return {"ok": False, "http_status": 503, "error": "router_unavailable"}
        spec = _ilu.spec_from_file_location("awnix_model_router_shared", str(rmod_path))
        if not spec or not spec.loader:
            return {"ok": False, "http_status": 503, "error": "router_load_failed"}
        mod = _ilu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        res = mod.get_usage_summary(home=home)
        res.setdefault("http_status", 200 if res.get("ok") else 500)
        return res
    except Exception as exc:
        return {"ok": False, "http_status": 500, "error": "usage_failed", "message": str(exc)[:240]}

# ── Optimized Model Selection (aither.model_route.v1) ────────────────────────

_BACKENDS_SELF_DIR = str(Path(__file__).resolve().parent)
if _BACKENDS_SELF_DIR not in sys.path:
    sys.path.insert(0, _BACKENDS_SELF_DIR)

try:
    import awnix_model_router as _model_router  # type: ignore

    TASK_CLASSES = _model_router.VALID_TASK_CLASSES
    ModelRouterState = _model_router.RouterHealthTracker
except Exception:  # pragma: no cover
    _model_router = None  # type: ignore
    TASK_CLASSES = ("quick_control", "voice_turn", "ui_synthesis", "deep_reasoning", "vision_grounding")
    ModelRouterState = None  # type: ignore


def select_model_route(
    task_class: str = "quick_control",
    *,
    os_tier: Optional[str] = None,
    latency_budget_ms: Optional[int] = None,
    routing_mode: Optional[str] = None,
    allow_homeos_cloud: bool = False,
    home: Optional[Any] = None,
    tracker: Optional[Any] = None,
    state_path: Optional[Path] = None,
    probe: bool = True,
    probe_fn: Optional[Callable[[str], Dict[str, Any]]] = None,
    backends_override: Optional[List[Dict[str, Any]]] = None,
    probe_timeout: float = 0.25,
) -> Dict[str, Any]:
    """Select the optimal model/endpoint (`aither.model_route.v1`) for task_class and os_tier."""
    if _model_router is None:
        return {
            "schema": "aither.model_route.v1",
            "task_class": str(task_class or "quick_control"),
            "os_tier": str(os_tier or "aitheros"),
            "latency_budget_ms": int(latency_budget_ms or 2000),
            "selected_model": _LOCAL_DEFAULT_MODEL_ID,
            "selected_backend_id": "awzeal-local",
            "selected_endpoint": "http://127.0.0.1:10000/v1",
            "fallback_chain": [],
            "reason": "router_module_unavailable",
            "fallback_used": False,
            "local_only_enforced": False,
        }
    return _model_router.select_model_route(
        task_class,
        os_tier=os_tier,
        latency_budget_ms=latency_budget_ms,
        routing_mode=routing_mode,
        allow_homeos_cloud=allow_homeos_cloud,
        home=home,
        tracker=tracker,
        state_path=state_path,
        probe=probe,
        probe_fn=probe_fn,
        backends_override=backends_override,
        probe_timeout=probe_timeout,
    )


def record_model_outcome(
    backend_id: str,
    model: str = "",
    *,
    ok: bool,
    latency_ms: Optional[float] = None,
    status_code: Optional[int] = None,
    tokens: Optional[int] = None,
    error: str = "",
    tracker: Optional[Any] = None,
    state_path: Optional[Path] = None,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Record latency EMA (alpha=0.35) and 90s cooldown state for a routed attempt."""
    if _model_router is None:
        return {"ok": ok}
    return _model_router.record_route_outcome(
        backend_id,
        model,
        ok=ok,
        latency_ms=latency_ms,
        status_code=status_code,
        tokens=tokens,
        error=error,
        tracker=tracker,
        state_path=state_path,
        home=home,
    )


# ── Self-Test (Isolated TemporaryDirectory — Never Touches Real HOME) ────────

def _self_test() -> int:
    import http.server

    # Start a tiny ephemeral loopback mock OpenAI server to test live probe + model discovery
    class _MockHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path.endswith("/models"):
                body = json.dumps({"data": [{"id": "mock-aither-3b"}, {"id": "mock-zeal-35b"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    port = server.server_address[1]
    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    try:
        with tempfile.TemporaryDirectory(prefix="awnix-backends-selftest-") as td:
            thome = Path(td)
            # Seed existing config.json keys to prove switch_backend preserves them
            _atomic_write_json(
                _config_json_path(thome),
                {
                    "tenant_id": "test-tenant",
                    "username": "tester",
                    "inference_url": "http://127.0.0.1:10000/v1",
                    "model": "aitherzeal-35b-v2-128e",
                    "failover_inference_urls": ["http://mesh-peer.local:8124/v1"],
                },
                mode=0o600,
            )

            # 1. Discovery
            inv = list_backends(probe=False, home=thome)
            assert inv["ok"] is True and inv["http_status"] == 200
            ids = {b["id"] for b in inv["backends"]}
            for req_id in (
                "awzeal-local",
                "aither-router",
                "bonsai-local",
                "ollama",
                "aitherium-cloud",
                "proton-lumo",
                "deepseek",
                "openai",
                "gemini",
                "openrouter",
                "moonshot",
                "mesh-198-51-100-10-8124",
            ):
                assert req_id in ids, f"missing backend {req_id}"
            assert "anthropic" not in ids, "anthropic must be permanently blocked"
            r_blk = configure_backend("anthropic", api_key="sk-ant-test", home=thome)
            assert r_blk["ok"] is False and r_blk["http_status"] == 403 and r_blk["error"] == "provider_blocked"

            # 2. SSRF protection (metadata IPs, IPv6 metadata, GCP metadata, file://, userinfo@)
            for bad_url in (
                "http://169.254.169.254/latest/meta-data/",
                "http://[fd00:ec2::254]/latest/meta-data/",
                "http://[::ffff:169.254.169.254]/v1",
                "http://2852039166/v1",
                "http://metadata.google.internal/computeMetadata/v1",
                "file:///etc/passwd",
                "https://user:secret@api.example.com/v1",
            ):
                r_bad = configure_backend("evil-ssrf", base_url=bad_url, home=thome)
                assert r_bad["ok"] is False and r_bad["http_status"] == 400, f"failed to block {bad_url}: {r_bad}"

            # 3. Refuse cloud_primary without key (400 key_required)
            r_unconf = switch_backend("openai", routing_mode="cloud_primary", home=thome)
            assert r_unconf["ok"] is False and r_unconf["http_status"] == 400
            assert r_unconf["error"] == "key_required"

            # 4. Write-only API key storage via hook — ZERO plaintext in files or response
            captured_secrets: Dict[str, str] = {}

            def _mock_setter(k: str, v: str) -> Tuple[bool, str]:
                captured_secrets[k] = v
                return True, "stored in mock keyring"

            fake_key = "sk-test-NEVER-PERSIST-987654321"
            r_cfg = configure_backend(
                "openai",
                model="gpt-4o",
                api_key=fake_key,
                home=thome,
                secret_setter=_mock_setter,
            )
            assert r_cfg["ok"] is True and r_cfg["key_configured"] is True
            assert captured_secrets.get("OPENAI_API_KEY") == fake_key
            assert fake_key not in json.dumps(r_cfg), "API key leaked into response!"

            # Scan EVERY file under thome to guarantee ZERO plaintext secret persistence
            for p in thome.rglob("*"):
                if p.is_file():
                    txt = p.read_text(encoding="utf-8", errors="replace")
                    assert fake_key not in txt, f"API key leaked into {p}!"
            # Verify 0600 permissions on backends.json
            st_mode = _backends_json_path(thome).stat().st_mode & 0o777
            assert st_mode == 0o600, f"expected 0600, got {oct(st_mode)}"

            # 5. Atomic switch: local_only (AITHER_OFFLINE=1) <-> hybrid_fusion (AITHER_OFFLINE=0) <-> cloud_primary
            r_loc = switch_backend("awzeal-local", routing_mode="local_only", home=thome)
            assert r_loc["ok"] is True and r_loc["local_only_enforced"] is True
            _, env1 = _read_env_file(_env_file_path(thome))
            assert env1.get("AITHER_OFFLINE") == "1"
            assert env1.get("AITHER_LLM_URL") == "http://127.0.0.1:10000/v1"

            r_hyb = switch_backend(
                "awzeal-local",
                routing_mode="hybrid_fusion",
                fallback_backend_id="openai",
                fusion_preset="balanced",
                home=thome,
            )
            assert r_hyb["ok"] is True and r_hyb["local_only_enforced"] is False
            assert r_hyb["billing_badge"] == "Hybrid"
            _, env2 = _read_env_file(_env_file_path(thome))
            assert env2.get("AITHER_OFFLINE") == "0"
            cfg2 = _read_json(_config_json_path(thome))
            assert cfg2.get("tenant_id") == "test-tenant", "config.json lost existing key!"
            assert cfg2.get("fallback_inference_url") == "https://api.openai.com/v1"

            r_cp = switch_backend("openai", routing_mode="cloud_primary", home=thome)
            assert r_cp["ok"] is True and r_cp["active_backend_id"] == "openai"
            assert r_cp["dock_badge"] == "☁ Cloud"

            # 6. Proton Lumo sync
            r_lumo = configure_backend("proton-lumo", model="lumo-pro", enabled=True, home=thome)
            assert r_lumo["ok"] is True and r_lumo["proton_synced"] is True
            p_cfg = _read_json(_proton_json_path(thome))
            assert p_cfg.get("lumo_default_model") == "lumo-pro"

            # 7. Custom OpenAI-compatible endpoint add + live probe + delete + built-in delete 400
            r_add = configure_backend(
                "my-local-lab",
                label="My Local Lab",
                base_url=f"http://127.0.0.1:{port}/v1",
                model="mock-aither-3b",
                home=thome,
            )
            assert r_add["ok"] is True and r_add["backend"]["builtin"] is False

            r_probe = probe_backend("my-local-lab", home=thome)
            assert r_probe["ok"] is True and r_probe["reachable"] is True
            assert "mock-aither-3b" in r_probe["discovered_models"]

            r_del_builtin = delete_custom_backend("awzeal-local", home=thome)
            assert r_del_builtin["ok"] is False and r_del_builtin["http_status"] == 400
            assert r_del_builtin["error"] == "builtin_protected"

            r_del_custom = delete_custom_backend("my-local-lab", home=thome)
            assert r_del_custom["ok"] is True and r_del_custom["deleted"] is True

            print(
                json.dumps(
                    {
                        "ok": True,
                        "self_test": "passed",
                        "checks": [
                            "discovery",
                            "ssrf_block_7_vectors",
                            "cloud_primary_400_key_required",
                            "zero_plaintext_secret_and_0600",
                            "atomic_switch_offline_toggle_and_config_preserve",
                            "proton_lumo_sync",
                            "custom_add_probe_delete_and_builtin_400",
                        ],
                    }
                )
            )
            return 0
    finally:
        server.shutdown()
        server.server_close()


def _main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description="AitherOS Unified AI Backends API")
    parser.add_argument("--json", action="store_true", help="Print live backend inventory JSON")
    parser.add_argument(
        "--probe",
        nargs="?",
        const="__ALL__",
        default=None,
        help="Probe all backends (with --json) or probe a specific backend_id",
    )
    parser.add_argument("--switch", dest="switch_id", default=None, help="Switch active backend_id")
    parser.add_argument("--mode", dest="routing_mode", default=None, help="Set routing_mode")
    parser.add_argument("--model", dest="model", default=None, help="Set active model")
    parser.add_argument("--fallback", dest="fallback_id", default=None, help="Set fallback backend_id")
    parser.add_argument("--fusion", dest="fusion_preset", default=None, help="Set fusion_preset")
    parser.add_argument("--dry-run", action="store_true", help="Preview switch without writing files")
    parser.add_argument("--allow-unconfigured", action="store_true", help="Allow cloud_primary without key")
    parser.add_argument("--route", dest="route_task", default=None, help="Select optimal model route (aither.model_route.v1) for task_class")
    parser.add_argument("--tier", dest="os_tier", default=None, help="OS tier override for --route")
    parser.add_argument("--budget-ms", dest="budget_ms", type=int, default=None, help="Latency budget (ms) for --route")
    parser.add_argument("--self-test", action="store_true", help="Run isolated self-test suite")
    args = parser.parse_args(argv)

    if args.self_test:
        return _self_test()

    if args.route_task:
        res = select_model_route(
            args.route_task,
            os_tier=args.os_tier,
            latency_budget_ms=args.budget_ms,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.switch_id or args.routing_mode or args.fallback_id is not None or args.fusion_preset:
        res = switch_backend(
            backend_id=args.switch_id,
            model=args.model,
            routing_mode=args.routing_mode,
            fallback_backend_id=args.fallback_id,
            fusion_preset=args.fusion_preset,
            dry_run=args.dry_run,
            allow_unconfigured=args.allow_unconfigured,
        )
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    if args.probe and args.probe != "__ALL__":
        res = probe_backend(args.probe)
        print(json.dumps(res, indent=2))
        return 0 if res.get("ok") else 1

    res = list_backends(probe=(args.probe == "__ALL__"))
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
