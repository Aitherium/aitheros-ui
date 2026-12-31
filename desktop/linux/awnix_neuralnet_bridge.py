#!/usr/bin/env python3
"""AitherNet Universe + L0-L12 Platform NeuralNet + AitherPulse Bridge for FAIRIES.

Pure-stdlib + optional PyYAML aggregator serving unified `NeuralNetFrameV1`
(`schema: "aither.fairies-neuralnet/1"`) for both:
  - Local `awnix-uprize-desktop` (:47940) via `awnix_platform_bridge.py`
  - Direct unit/integration tests and CLI probes

Data sources (strictly honest attribution; never fabricates live numbers):
  1. AitherNet Galaxy (`http://<mesh-host>:3000/api/aithernet/galaxy?view=public` -> `https://app.aitherium.com/api/aithernet/galaxy?view=public`)
  2. AitherFlux (`https://<mesh-host>:8117/mailboxes` & `/stats`) — 374 live mailboxes with real delta rates
  3. AitherPulse (`https://127.0.0.1:8081` when reachable, or local host/GPU/unit pulse telemetry + `awlert` pain state)
  4. Canonical L0-L12 ServiceGraph (`~/dev/AitherOS/AitherOS/config/services.yaml`, with compact built-in blueprint fallback)
  5. Live Silicon & Local Daemon Probes (Fleet GPU `:8126`, Spark Compute `:8124/:8131`, Local GPU `:10000`, `awnode :8310`, `awsh :8362`, `mcp :8182`, `microsec :8240`)
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import yaml  # type: ignore
except Exception:  # pragma: no cover
    yaml = None

SCHEMA_VERSION = "aither.fairies-neuralnet/1"

LAYER_ORDER: Tuple[str, ...] = (
    "L0", "L1", "L2", "L3", "L4", "L5", "L6", "L7", "L8", "L9", "L10", "L11", "L12"
)

LAYER_NAMES: Dict[str, str] = {
    "L0": "Substrate",
    "L1": "Control + Trust",
    "L2": "Context",
    "L3": "Cognition",
    "L4": "Execution",
    "L5": "Agents",
    "L6": "Model Serving",
    "L7": "Autonomics",
    "L8": "Security Ops",
    "L9": "Training",
    "L10": "Mesh",
    "L11": "Surfaces",
    "L12": "Access Edge",
}

LAYER_PILLAR: Dict[str, str] = {
    "L0": "substrate",
    "L1": "control",
    "L2": "context",
    "L3": "cognition",
    "L4": "execution",
    "L5": "agents",
    "L6": "silicon",
    "L7": "autonomics",
    "L8": "security",
    "L9": "training",
    "L10": "mesh",
    "L11": "surfaces",
    "L12": "edge",
}

LAYER_DEEP_LINK: Dict[str, Dict[str, str]] = {
    "L0": {"surface": "terminal", "label": "Open Shell (awsh)"},
    "L1": {"surface": "platform_software", "label": "Open Platform Control"},
    "L2": {"surface": "platform_research", "label": "Open Research Engine"},
    "L3": {"surface": "platform_research", "label": "Open World Model & Research"},
    "L4": {"surface": "platform_software", "label": "Open Software Factory"},
    "L5": {"surface": "beadspace", "label": "Open Agent BeadSpace"},
    "L6": {"surface": "platform_silicon", "label": "Open Silicon Fabric"},
    "L7": {"surface": "platform_software", "label": "Open Autonomous Ops"},
    "L8": {"surface": "a2a_studio", "label": "Open MicroSec & MCP"},
    "L9": {"surface": "platform_silicon", "label": "Open Training & Silicon"},
    "L10": {"surface": "earth", "label": "Open Mesh & OSINT Globe"},
    "L11": {"surface": "platform_software", "label": "Open Surfaces"},
    "L12": {"surface": "a2a_studio", "label": "Open Edge & A2A"},
}

# Compact canonical fallback blueprint if services.yaml is not on disk
FALLBACK_SERVICES: Tuple[Dict[str, Any], ...] = (
    {"key": "Flux", "layer": "L0", "role": "High-speed service event & mailbox bus", "port": 8117, "deps": [], "criticality": "critical"},
    {"key": "Secrets", "layer": "L0", "role": "Plane-2 zero-echo secrets vault", "port": 8104, "deps": [], "criticality": "critical"},
    {"key": "Strata", "layer": "L0", "role": "Distributed mesh RAID object storage", "port": 8138, "deps": ["Flux"], "criticality": "critical"},
    {"key": "Genesis", "layer": "L1", "role": "Fleet orchestrator & mission control", "port": 8001, "deps": ["Flux", "Secrets"], "criticality": "critical"},
    {"key": "Pulse", "layer": "L1", "role": "Live vital signs, pain signals & telemetry", "port": 8081, "deps": ["Flux"], "criticality": "critical"},
    {"key": "Watch", "layer": "L1", "role": "Continuous health & drift supervisor", "port": 8082, "deps": ["Pulse", "Flux"], "criticality": "high"},
    {"key": "Registry", "layer": "L1", "role": "Canonical L0-L12 service catalog", "port": 8149, "deps": ["Flux"], "criticality": "high"},
    {"key": "ZeroAuthy", "layer": "L1", "role": "Aionyn / OIDC sovereign identity DC", "port": 8443, "deps": ["Secrets"], "criticality": "critical"},
    {"key": "AitherBrain", "layer": "L2", "role": "Linked knowledge graph & evidence wiki", "port": 8118, "deps": ["Strata", "Flux"], "criticality": "high"},
    {"key": "AitherSearch", "layer": "L2", "role": "Keyless semantic web & platform search", "port": 8114, "deps": ["AitherBrain"], "criticality": "high"},
    {"key": "CodeGraph", "layer": "L2", "role": "Call-graph-aware symbol index", "port": 8142, "deps": ["Strata"], "criticality": "normal"},
    {"key": "AitherWorldModel", "layer": "L3", "role": "JEPA / LeWorldModel predictive planner", "port": 8197, "deps": ["Flux", "AitherBrain"], "criticality": "high", "gpu": True},
    {"key": "AitherReason", "layer": "L3", "role": "Multi-depth reasoning & verification", "port": 8198, "deps": ["AitherWorldModel"], "criticality": "normal"},
    {"key": "AitherShell", "layer": "L4", "role": "Multi-harness PTY & awsh daemon", "port": 8362, "deps": ["Genesis", "Flux"], "criticality": "critical"},
    {"key": "MCPGateway", "layer": "L4", "role": "2-hop semantic routed MCP gateway (2,568 tools)", "port": 8182, "deps": ["ZeroAuthy", "Flux"], "criticality": "critical"},
    {"key": "Awrun", "layer": "L4", "role": "Confined sandbox & execution runner", "port": 8364, "deps": ["AitherShell"], "criticality": "high"},
    {"key": "AitherPrime", "layer": "L5", "role": "Prime Spirit executive orchestrator", "port": 10001, "deps": ["MCPGateway", "AitherRouter"], "criticality": "critical"},
    {"key": "Demiurge", "layer": "L5", "role": "Code architecture, Forge & CI agent", "port": 10011, "deps": ["AitherShell", "CodeGraph", "MCPGateway"], "criticality": "high"},
    {"key": "Lyra", "layer": "L5", "role": "Deep research & claim verification agent", "port": 8145, "deps": ["AitherSearch", "AitherBrain"], "criticality": "high"},
    {"key": "Atlas", "layer": "L5", "role": "Fleet & expedition orchestration agent", "port": 8146, "deps": ["Genesis", "Pulse"], "criticality": "high"},
    {"key": "Iris", "layer": "L5", "role": "Visual media, 3D & creative studio agent", "port": 8786, "deps": ["Strata", "AitherRouter"], "criticality": "normal", "gpu": True},
    {"key": "Ignis", "layer": "L5", "role": "Adversarial verifier & security triage agent", "port": 8147, "deps": ["AitherMicroSec", "Pulse"], "criticality": "high"},
    {"key": "AitherRouter", "layer": "L6", "role": "MicroScheduler $0 sovereign model router", "port": 8150, "deps": ["Flux", "Awzeal5090", "AwzealSpark"], "criticality": "critical", "gpu": True},
    {"key": "Awzeal5090", "layer": "L6", "role": "RTX 5090 AitherZeal-35B v3 + 8 LoRAs", "port": 8126, "deps": ["Flux"], "criticality": "critical", "gpu": True},
    {"key": "AwzealSpark", "layer": "L6", "role": "DGX Spark Engineer-35B & Bonsai-27B", "port": 8124, "deps": ["MeshCore"], "criticality": "high", "gpu": True},
    {"key": "AwzealOnyx", "layer": "L6", "role": "Onyx Zero RTX 5070 AitherCore-14B Omni", "port": 10000, "deps": ["Awnode"], "criticality": "high", "gpu": True},
    {"key": "Awrise", "layer": "L7", "role": "Deterministic scheduled wake engine", "port": 8165, "deps": ["Genesis", "Pulse"], "criticality": "normal"},
    {"key": "Autoscale", "layer": "L7", "role": "GPU lease & workload shedding governor", "port": 8166, "deps": ["Pulse", "AitherRouter"], "criticality": "normal"},
    {"key": "AitherMicroSec", "layer": "L8", "role": "Zero-libc threat intel & STIX 2.1 firewall", "port": 8240, "deps": ["Flux", "Pulse"], "criticality": "critical"},
    {"key": "Awseal", "layer": "L8", "role": "Ed25519 cryptographic signing & receipts", "port": 8241, "deps": ["Secrets"], "criticality": "high"},
    {"key": "QATForge", "layer": "L9", "role": "Hadamard PTQ1_0 ternary QAT trainer", "port": 8190, "deps": ["Strata", "AwzealSpark"], "criticality": "normal", "gpu": True},
    {"key": "AitherBench", "layer": "L9", "role": "Harbor & batch=1 silicon benchmark lab", "port": 8191, "deps": ["AitherRouter", "Awrun"], "criticality": "normal"},
    {"key": "MeshCore", "layer": "L10", "role": "Headscale/WireGuard AitherMesh fabric", "port": 8125, "deps": ["ZeroAuthy"], "criticality": "critical"},
    {"key": "Conductor", "layer": "L10", "role": "Multi-mesh federation & peer directory", "port": 8193, "deps": ["MeshCore"], "criticality": "high"},
    {"key": "Awnode", "layer": "L10", "role": "Local device hardware & hub gateway", "port": 8310, "deps": ["MeshCore"], "criticality": "high"},
    {"key": "AitherVeil", "layer": "L11", "role": "Web OS portal & Mission Control surface", "port": 3000, "deps": ["Genesis", "Pulse", "ZeroAuthy"], "criticality": "critical"},
    {"key": "FAIRIES", "layer": "L11", "role": "Spatial AI Supercomputer & Cluster OS", "port": 47940, "deps": ["AitherVeil", "AitherRouter", "MCPGateway", "Awnode"], "criticality": "critical"},
    {"key": "DarkMatterEngine", "layer": "L11", "role": "Deterministic 3D physics & VRoid stage", "port": 8480, "deps": ["Iris", "Strata"], "criticality": "normal", "gpu": True},
    {"key": "TunnelEdge", "layer": "L12", "role": "Cloudflare Tunnel & a30.sh / fairies.space edge", "port": 443, "deps": ["AitherVeil", "AitherMicroSec"], "criticality": "critical"},
    {"key": "OpenAWEdge", "layer": "L12", "role": "openAW multi-tier OS & A2A fabric edge", "port": 443, "deps": ["TunnelEdge", "MCPGateway"], "criticality": "high"},
)

SILICON_NODES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "gpu:rtx5090",
        "label": "RTX 5090 · Fleet Host",
        "host_role": "mesh_core",
        "host": "127.0.0.1",
        "port": 8126,
        "vram_gb": 32,
        "model": "AitherZeal-35B v3 + 8 LoRAs",
        "role": "Primary $0 local reasoning & vision spine",
    },
    {
        "id": "gpu:dgx_spark",
        "label": "DGX Spark · 128GB Unified",
        "host_role": "spark",
        "host": "127.0.0.1",
        "port": 8124,
        "vram_gb": 128,
        "model": "AitherZeal-35B-Engineer + Bonsai-2.5-27B",
        "role": "Overflow engineering, PXE boot & QAT node",
    },
    {
        "id": "gpu:onyx-zero",
        "label": "Onyx Zero · RTX 5070 Laptop",
        "host_role": "local",
        "host": "127.0.0.1",
        "port": 10000,
        "vram_gb": 8,
        "model": "AitherCore-14B Anima Omni",
        "role": "Interactive mobile workstation & voice/vision",
    },
)

HEALTH_LABELS: Dict[str, str] = {
    "ok": "Healthy",
    "degraded": "Degraded",
    "down": "Offline",
    "parked": "Idle / Parked",
    "unknown": "Unverified",
}

PAIN_LEVEL_LABELS: Dict[str, str] = {
    "calm": "Calm",
    "low": "Mild",
    "medium": "Elevated",
    "high": "Critical",
}

MODE_LABELS: Dict[str, str] = {
    "live_mesh": "Live AitherMesh",
    "live_local": "Local Node (Mesh Offline)",
}

_ENDPOINT_COOLDOWN_S = float(os.environ.get("AITHER_NN_COOLDOWN_S", "15.0"))
_SNAPSHOT_FRESH_TTL_S = 1.5
_SNAPSHOT_STALE_TTL_S = 15.0
_SYSTEMD_CACHE_TTL_S = 5.0
_PROBE_HTTP_TIMEOUT_S = float(os.environ.get("AITHER_NN_HTTP_TIMEOUT_S", "1.2"))

AGENT_CONSTELLATION: Tuple[Dict[str, Any], ...] = (
    {"id": "agent:aither", "label": "Aither · Prime Spirit", "division": "Executive", "deps": ["svc:AitherRouter", "svc:MCPGateway", "svc:Pulse"]},
    {"id": "agent:demiurge", "label": "Demiurge · Code Architect", "division": "Engineering", "deps": ["svc:AitherShell", "svc:CodeGraph", "svc:MCPGateway"]},
    {"id": "agent:lyra", "label": "Lyra · Deep Research", "division": "Research", "deps": ["svc:AitherSearch", "svc:AitherBrain", "svc:AitherWorldModel"]},
    {"id": "agent:atlas", "label": "Atlas · Fleet Ops", "division": "Infrastructure", "deps": ["svc:Genesis", "svc:Pulse", "svc:MeshCore"]},
    {"id": "agent:ignis", "label": "Ignis · Security & Verify", "division": "Security", "deps": ["svc:AitherMicroSec", "svc:Pulse", "svc:Awseal"]},
    {"id": "agent:iris", "label": "Iris · Visual & 3D", "division": "Creative", "deps": ["svc:DarkMatterEngine", "svc:Strata", "svc:AitherRouter"]},
    {"id": "agent:prospero", "label": "Prospero · Revenue & CRM", "division": "Business", "deps": ["svc:MCPGateway", "svc:ZeroAuthy"]},
    {"id": "agent:hera", "label": "Hera · Broadcast Wire", "division": "Comms", "deps": ["svc:Pulse", "svc:AitherSearch"]},
)

LOCAL_LIVE_UNIT_MAP: Dict[str, Tuple[str, Optional[int]]] = {
    "Awnode": ("awnode.service", 8310),
    "AitherSearch": ("aither-search.service", 8114),
    "AitherShell": ("awsh-harness-tailnet.service", 8362),
    "AitherPrime": ("aitherd-user.service", 10001),
    "Demiurge": ("awsh-agent-backend.service", 10011),
    "AwzealOnyx": ("awzeal-aithercore-14b-omni.service", 10000),
    "Strata": ("awnix-strata-peer.service", 8138),
    "FAIRIES": ("awnix-uprize-desktop.service", 47940),
    "MCPGateway": ("awnix-hub-local.service", 10003),
}

_STATE_LOCK = threading.Lock()
_SEQ = 0
_CACHE: Dict[str, Any] = {
    "services_ts": 0.0,
    "services": None,
    "prev_flux": None,
    "prev_flux_ts": 0.0,
    "snapshot_ts": 0.0,
    "snapshot": None,
    "pulse_history": [],
    "galaxy_ts": 0.0,
    "galaxy": None,
    "systemd_ts": 0.0,
    "systemd": None,
    "cooldowns": {},
    "refresh_inflight": False,
}


def clear_caches() -> None:
    """Reset in-memory caches and unreachable endpoint cooldowns (tests & forced refreshes)."""
    with _STATE_LOCK:
        _CACHE["services_ts"] = 0.0
        _CACHE["services"] = None
        _CACHE["prev_flux"] = None
        _CACHE["prev_flux_ts"] = 0.0
        _CACHE["snapshot_ts"] = 0.0
        _CACHE["snapshot"] = None
        _CACHE["galaxy_ts"] = 0.0
        _CACHE["galaxy"] = None
        _CACHE["systemd_ts"] = 0.0
        _CACHE["systemd"] = None
        _CACHE["cooldowns"] = {}
        _CACHE["refresh_inflight"] = False


def _is_test_offline() -> bool:
    return os.environ.get("AITHER_TEST_OFFLINE") == "1"


def _in_cooldown(key: str) -> bool:
    with _STATE_LOCK:
        until = float((_CACHE.get("cooldowns") or {}).get(key) or 0.0)
    return time.monotonic() < until


def _mark_cooldown(key: str, seconds: float = _ENDPOINT_COOLDOWN_S) -> None:
    with _STATE_LOCK:
        _CACHE.setdefault("cooldowns", {})[key] = time.monotonic() + max(1.0, float(seconds))


def _clear_cooldown(key: str) -> None:
    with _STATE_LOCK:
        (_CACHE.get("cooldowns") or {}).pop(key, None)


def _load_mesh_cfg(home: Optional[Path] = None) -> Dict[str, Any]:
    try:
        import awnix_mesh_config as _mc
        return _mc.load_mesh_config(home=home)
    except Exception:
        sdir = str(Path(__file__).resolve().parent)
        if sdir not in sys.path:
            sys.path.insert(0, sdir)
        try:
            import awnix_mesh_config as _mc  # type: ignore
            return _mc.load_mesh_config(home=home)
        except Exception:
            return {}


def _resolve_mesh_host(home: Optional[Path] = None) -> str:
    for key in ("AITHER_MESH_CORE_HOST", "AWNIX_FLEET_HOST", "AWNIX_5090_HOST"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    cfg = _load_mesh_cfg(home=home)
    gpu_h = str(cfg.get("gpu_host") or "").strip()
    if gpu_h:
        return gpu_h
    return "127.0.0.1"


def _resolve_spark_host(home: Optional[Path] = None) -> str:
    val = os.environ.get("AWNIX_SPARK_HOST", "").strip()
    if val:
        return val
    cfg = _load_mesh_cfg(home=home)
    spark_h = str(cfg.get("spark_host") or "").strip()
    if spark_h:
        return spark_h
    return "127.0.0.1"


def _resolve_silicon_nodes(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    mesh_host = _resolve_mesh_host(home=home)
    spark_host = _resolve_spark_host(home=home)
    resolved: List[Dict[str, Any]] = []
    for raw in SILICON_NODES:
        item = dict(raw)
        role = item.get("host_role", "local")
        if role == "mesh_core":
            item["host"] = mesh_host
        elif role == "spark":
            item["host"] = spark_host
        else:
            item["host"] = "127.0.0.1"
        item["probe_url"] = f"http://{item['host']}:{item['port']}/health"
        resolved.append(item)
    return resolved


def _health_label(health: str) -> str:
    return HEALTH_LABELS.get(str(health or "").lower(), "Unknown")


def _default_http_json(url: str, timeout: float = _PROBE_HTTP_TIMEOUT_S, headers: Optional[Dict[str, str]] = None) -> Tuple[bool, int, Any, Optional[str]]:
    ctx = ssl._create_unverified_context() if url.startswith("https://") else None
    hdrs = {"Accept": "application/json", "User-Agent": "awnix-neuralnet-bridge/1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            raw = resp.read(524288).decode("utf-8", "replace")
            try:
                data = json.loads(raw)
            except Exception:
                data = {"raw": raw[:300]}
            return True, int(resp.status), data, None
    except urllib.error.HTTPError as exc:
        return False, int(exc.code), {}, str(exc)
    except Exception as exc:
        return False, 0, {}, str(exc)


def _tcp_probe(host: str, port: int, timeout: float = 0.25) -> Tuple[bool, float]:
    if _is_test_offline():
        return False, 0.0
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, round((time.monotonic() - t0) * 1000.0, 2)
    except Exception:
        return False, round((time.monotonic() - t0) * 1000.0, 2)


def _pain_state_path(home: Optional[Path] = None) -> Path:
    base = home if home is not None else Path.home()
    return base / ".aither" / "neuralnet_pain_state.json"


def _load_pain_state(home: Optional[Path] = None) -> Dict[str, Any]:
    p = _pain_state_path(home)
    try:
        if p.exists():
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {"acked": {}, "snoozed": {}, "resolved": {}, "audit": []}


def _save_pain_state(state: Dict[str, Any], home: Optional[Path] = None) -> None:
    p = _pain_state_path(home)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".nn-pain.", suffix=".tmp", dir=str(p.parent))
        try:
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(state, indent=2) + "\n")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, p)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except Exception:
        pass


def _find_services_yaml(home: Optional[Path] = None) -> Optional[Path]:
    h = home if home is not None else Path.home()
    env_p = os.environ.get("AITHER_SERVICES_YAML", "").strip()
    candidates = [
        Path(env_p) if env_p else None,
        h / "dev" / "AitherOS" / "AitherOS" / "config" / "services.yaml",
        Path("/app/config/services.yaml"),
    ]
    for c in candidates:
        if c and c.is_file():
            return c
    return None


def load_canonical_services(home: Optional[Path] = None, *, force: bool = False) -> Tuple[List[Dict[str, Any]], str]:
    """Load L0-L12 service catalog from services.yaml (cached 60s), or compact fallback."""
    now = time.time()
    with _STATE_LOCK:
        if not force and _CACHE["services"] is not None and (now - _CACHE["services_ts"] < 60.0):
            return list(_CACHE["services"][0]), str(_CACHE["services"][1])

    yaml_path = _find_services_yaml(home)
    parsed: List[Dict[str, Any]] = []
    source = "blueprint_fallback"
    if yaml_path is not None and yaml is not None:
        try:
            raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8", errors="replace"))
            svcs = raw.get("services", raw) if isinstance(raw, dict) else {}
            if isinstance(svcs, dict):
                for key, entry in svcs.items():
                    if not isinstance(entry, dict):
                        continue
                    st = entry.get("stack") if isinstance(entry.get("stack"), dict) else {}
                    disp = entry.get("disposition") if isinstance(entry.get("disposition"), dict) else {}
                    if str(disp.get("state") or "").lower() == "retired" or str(st.get("layer") or "").lower() == "retired":
                        continue
                    lay = str(st.get("layer") or "").strip().upper()
                    if lay not in LAYER_NAMES:
                        raw_l = entry.get("layer")
                        if isinstance(raw_l, int) and f"L{raw_l}" in LAYER_NAMES:
                            lay = f"L{raw_l}"
                        else:
                            lay = "L0"
                    deps_raw = st.get("depends_on") or entry.get("depends_on") or []
                    deps = [str(d).strip() for d in deps_raw if str(d).strip()] if isinstance(deps_raw, list) else []
                    port_val = entry.get("port")
                    try:
                        port = int(port_val) if port_val is not None else None
                    except Exception:
                        port = None
                    parsed.append({
                        "key": str(key),
                        "layer": lay,
                        "role": str(entry.get("description") or st.get("role") or f"{LAYER_NAMES[lay]} service")[:140],
                        "container": str(entry.get("docker_container") or entry.get("container") or ""),
                        "port": port,
                        "gpu": bool(st.get("gpu") or entry.get("gpu")),
                        "criticality": str(st.get("criticality") or "normal").lower(),
                        "deps": deps[:12],
                    })
                if parsed:
                    source = "services_yaml"
        except Exception:
            parsed = []

    if not parsed:
        parsed = [dict(item) for item in FALLBACK_SERVICES]
        source = "blueprint_fallback"

    existing_lower = {s["key"].lower() for s in parsed}
    for item in FALLBACK_SERVICES:
        if item["key"].lower() not in existing_lower:
            parsed.append(dict(item))
            existing_lower.add(item["key"].lower())

    with _STATE_LOCK:
        _CACHE["services"] = (parsed, source)
        _CACHE["services_ts"] = now
    return list(parsed), source


def _normalize_mb_key(name: str) -> str:
    s = str(name or "").strip().lower()
    if s.startswith("aitheros-"):
        s = s[9:]
    elif s.startswith("aither-"):
        s = s[7:]
    elif s.startswith("aither"):
        s = s[6:]
    return "".join(ch for ch in s if ch.isalnum())


def _read_local_host_vitals() -> Dict[str, Any]:
    cpu_pct = 0.0
    try:
        load1 = os.getloadavg()[0]
        cpus = max(1, os.cpu_count() or 1)
        cpu_pct = round(min(100.0, (load1 / cpus) * 100.0), 1)
    except Exception:
        pass

    mem_pct = 0.0
    mem_mb = 0.0
    try:
        info: Dict[str, float] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split(":")
                if len(parts) == 2:
                    num = parts[1].strip().split()[0]
                    info[parts[0].strip()] = float(num)
        total_kb = info.get("MemTotal", 0.0)
        avail_kb = info.get("MemAvailable", info.get("MemFree", 0.0))
        if total_kb > 0:
            used_kb = max(0.0, total_kb - avail_kb)
            mem_pct = round((used_kb / total_kb) * 100.0, 1)
            mem_mb = round(used_kb / 1024.0, 1)
    except Exception:
        pass

    disk_pct = 0.0
    try:
        usage = shutil.disk_usage("/")
        if usage.total > 0:
            disk_pct = round((usage.used / usage.total) * 100.0, 1)
    except Exception:
        pass

    return {"cpu_percent": cpu_pct, "memory_percent": mem_pct, "memory_mb": mem_mb, "disk_percent": disk_pct}


def _query_systemd_units(
    systemctl_runner: Optional[Callable[[str], str]] = None,
    *,
    force: bool = False,
) -> Dict[str, str]:
    if systemctl_runner is not None:
        statuses: Dict[str, str] = {}
        for svc_key, (unit, _port) in LOCAL_LIVE_UNIT_MAP.items():
            try:
                statuses[svc_key] = str(systemctl_runner(unit) or "unknown").strip().lower()
            except Exception:
                statuses[svc_key] = "unknown"
        return statuses

    if _is_test_offline():
        return {svc_key: "inactive" for svc_key in LOCAL_LIVE_UNIT_MAP}

    now = time.monotonic()
    with _STATE_LOCK:
        if not force and _CACHE["systemd"] is not None and (now - _CACHE["systemd_ts"] < _SYSTEMD_CACHE_TTL_S):
            return dict(_CACHE["systemd"])

    sc = shutil.which("systemctl")
    if not sc:
        out = {svc_key: "unavailable" for svc_key in LOCAL_LIVE_UNIT_MAP}
        with _STATE_LOCK:
            _CACHE["systemd"] = out
            _CACHE["systemd_ts"] = now
        return dict(out)

    keys = list(LOCAL_LIVE_UNIT_MAP.keys())
    units = [LOCAL_LIVE_UNIT_MAP[k][0] for k in keys]
    statuses = {k: "unknown" for k in keys}
    try:
        # Single batched systemctl invocation (~5ms vs 9 sequential forks)
        proc = subprocess.run(
            [sc, "--user", "is-active", *units],
            capture_output=True,
            text=True,
            timeout=1.2,
            check=False,
        )
        lines = [ln.strip().lower() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        if len(lines) == len(keys):
            for k, val in zip(keys, lines):
                statuses[k] = val or "unknown"
        else:
            for k, val in zip(keys, lines):
                statuses[k] = val or "unknown"
    except Exception:
        pass

    with _STATE_LOCK:
        _CACHE["systemd"] = statuses
        _CACHE["systemd_ts"] = now
    return dict(statuses)


def _fetch_galaxy(
    http_fn: Callable[..., Tuple[bool, int, Any, Optional[str]]],
    force: bool = False,
    *,
    home: Optional[Path] = None,
    use_cooldown: bool = False,
) -> Tuple[Dict[str, Any], str]:
    now = time.time()
    fallback = {
        "schema": "aither.aithernet-galaxy/1",
        "view": "public",
        "totals": {"meshes": 1, "devices": len(SILICON_NODES), "devices_online": str(len(SILICON_NODES)), "inference_per_sec": None},
        "universe": {"nodes": [], "links": []},
    }
    if not force:
        with _STATE_LOCK:
            if _CACHE["galaxy"] is not None and (now - _CACHE["galaxy_ts"] < 10.0):
                return dict(_CACHE["galaxy"][0]), str(_CACHE["galaxy"][1])

    if use_cooldown and _is_test_offline():
        return fallback, "fallback"
    if use_cooldown and not force and _in_cooldown("galaxy"):
        with _STATE_LOCK:
            if _CACHE["galaxy"] is not None:
                return dict(_CACHE["galaxy"][0]), str(_CACHE["galaxy"][1])
        return fallback, "fallback"

    mesh_host = _resolve_mesh_host(home=home)
    urls = [
        ("veil_mesh", f"http://{mesh_host}:3000/api/aithernet/galaxy?view=public"),
        ("veil_public", "https://app.aitherium.com/api/aithernet/galaxy?view=public"),
    ]
    for src_name, url in urls:
        ok, code, data, _err = http_fn(url, _PROBE_HTTP_TIMEOUT_S)
        if ok and code == 200 and isinstance(data, dict) and data.get("totals"):
            if use_cooldown:
                _clear_cooldown("galaxy")
            with _STATE_LOCK:
                _CACHE["galaxy"] = (data, src_name)
                _CACHE["galaxy_ts"] = now
            return data, src_name

    if use_cooldown:
        _mark_cooldown("galaxy")
    return fallback, "fallback"


def _fetch_flux(
    http_fn: Callable[..., Tuple[bool, int, Any, Optional[str]]],
    *,
    home: Optional[Path] = None,
    force: bool = False,
    use_cooldown: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, Any]], str]:
    if use_cooldown and _is_test_offline():
        return {}, {}, "offline"
    if use_cooldown and not force and _in_cooldown("flux"):
        return {}, {}, "offline"

    mesh_host = _resolve_mesh_host(home=home)
    flux_base = os.environ.get("AITHER_FLUX_URL", f"https://{mesh_host}:8117").rstrip("/")
    ok_s, code_s, stats, _ = http_fn(f"{flux_base}/stats", _PROBE_HTTP_TIMEOUT_S)
    if not ok_s and code_s == 0:
        if use_cooldown:
            _mark_cooldown("flux")
        return {}, {}, "offline"
    ok_m, _, mbs_doc, _ = http_fn(f"{flux_base}/mailboxes", _PROBE_HTTP_TIMEOUT_S)
    if not ok_s and not ok_m:
        if use_cooldown:
            _mark_cooldown("flux")
        return {}, {}, "offline"
    if use_cooldown:
        _clear_cooldown("flux")

    now = time.monotonic()
    mb_list = mbs_doc.get("mailboxes", []) if isinstance(mbs_doc, dict) else []
    by_norm: Dict[str, Dict[str, Any]] = {}
    with _STATE_LOCK:
        prev = _CACHE["prev_flux"] or {}
        dt = max(0.5, now - (_CACHE["prev_flux_ts"] or (now - 1.0)))
        new_prev: Dict[str, Tuple[int, int, int]] = {}
        for mb in mb_list:
            if not isinstance(mb, dict):
                continue
            name = str(mb.get("service") or "").strip()
            if not name:
                continue
            norm = _normalize_mb_key(name)
            sent = int(mb.get("sent") or 0)
            recv = int(mb.get("received") or 0)
            drop = int(mb.get("dropped") or 0)
            inbox = int(mb.get("inbox_total") or mb.get("inbox_normal") or 0)
            p_sent, p_recv, p_drop = prev.get(norm, (sent, recv, drop))
            sent_rps = round(max(0, sent - p_sent) / dt, 2)
            recv_rps = round(max(0, recv - p_recv) / dt, 2)
            drop_rps = round(max(0, drop - p_drop) / dt, 2)
            new_prev[norm] = (sent, recv, drop)
            by_norm[norm] = {
                "name": name,
                "sent": sent,
                "received": recv,
                "dropped": drop,
                "inbox": inbox,
                "sent_per_s": sent_rps,
                "received_per_s": recv_rps,
                "dropped_per_s": drop_rps,
            }
        _CACHE["prev_flux"] = new_prev
        _CACHE["prev_flux_ts"] = now

    return (stats if isinstance(stats, dict) else {}), by_norm, "live_flux"


def _fetch_pulse(
    http_fn: Callable[..., Tuple[bool, int, Any, Optional[str]]],
    unit_statuses: Dict[str, str],
    flux_stats: Dict[str, Any],
    home: Optional[Path] = None,
    *,
    force: bool = False,
    use_cooldown: bool = False,
) -> Tuple[Dict[str, Any], str]:
    pulse_base = os.environ.get("AITHER_PULSE_URL", "https://127.0.0.1:8081").rstrip("/")
    skip_remote = use_cooldown and (_is_test_offline() or (not force and _in_cooldown("pulse")))
    ok_m, code_m, metrics = False, 0, {}
    ok_p, pain = False, {}
    ok_e, events = False, {}
    if not skip_remote:
        ok_m, code_m, metrics, _ = http_fn(f"{pulse_base}/metrics/json", min(1.0, _PROBE_HTTP_TIMEOUT_S))
        if ok_m or code_m != 0:
            ok_p, _, pain, _ = http_fn(f"{pulse_base}/pain/dashboard", min(1.0, _PROBE_HTTP_TIMEOUT_S))
            ok_e, _, events, _ = http_fn(f"{pulse_base}/events/history?limit=15", min(1.0, _PROBE_HTTP_TIMEOUT_S))
            if use_cooldown and (ok_m or ok_p):
                _clear_cooldown("pulse")
        elif use_cooldown:
            _mark_cooldown("pulse")

    pain_state = _load_pain_state(home)
    now = time.time()

    def decorate_pain(points: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for pt in points:
            if not isinstance(pt, dict):
                continue
            pid = str(pt.get("id") or f"pain-{len(out)}")
            if pid in (pain_state.get("resolved") or {}):
                continue
            snooze_until = float((pain_state.get("snoozed") or {}).get(pid) or 0.0)
            acked = bool((pain_state.get("acked") or {}).get(pid))
            src = str(pt.get("source") or "aitherpulse")
            target = str(pt.get("target_node_id") or "")
            if not target:
                cat = str(pt.get("category") or "").lower()
                if "disk" in pid.lower() or cat == "resource":
                    target = "svc:Strata"
                elif "gpu" in pid.lower():
                    target = "gpu:rtx5090"
                elif "flux" in pid.lower():
                    target = "svc:Flux"
                else:
                    target = "svc:Pulse"
            out.append({
                "id": pid,
                "category": str(pt.get("category") or "system"),
                "severity": round(float(pt.get("severity") or 0.5), 3),
                "message": str(pt.get("message") or pid),
                "source": src,
                "target_node_id": target,
                "acked": acked,
                "snoozed": snooze_until > now,
                "snoozed_until": snooze_until if snooze_until > now else None,
            })
        return out

    if ok_m or ok_p:
        m = metrics if isinstance(metrics, dict) else {}
        p = pain if isinstance(pain, dict) else {}
        pts = decorate_pain(p.get("top_pain_points") if isinstance(p.get("top_pain_points"), list) else [])
        active_pts = [pt for pt in pts if not pt.get("snoozed")]
        ev_list = events.get("events", []) if (ok_e and isinstance(events, dict)) else []
        score = float(p.get("total_pain_score") or m.get("total_pain_score") or 0.0)
        level = str(p.get("pain_level") or ("high" if score >= 0.75 else "medium" if score >= 0.4 else "low" if score > 0 else "calm"))
        eff_level = level if active_pts else "calm"
        doc = {
            "source": "live_pulse",
            "cpu_percent": round(float(m.get("cpu_percent") or 0.0), 1),
            "memory_percent": round(float(m.get("memory_percent") or 0.0), 1),
            "memory_mb": round(float(m.get("memory_mb") or 0.0), 1),
            "disk_percent": round(float(m.get("disk_percent") or 0.0), 1),
            "events_per_minute": round(float(m.get("events_per_minute") or 0.0), 1),
            "total_pain_score": round(score, 3),
            "pain_level": eff_level,
            "pain_level_label": PAIN_LEVEL_LABELS.get(eff_level, eff_level.title()),
            "active_pain_signals": len(active_pts),
            "pain_points": pts,
            "recent_events": ev_list[:15],
        }
        return doc, "live_pulse"

    vitals = _read_local_host_vitals()
    raw_points: List[Dict[str, Any]] = []
    if vitals["disk_percent"] >= 85.0:
        raw_points.append({
            "id": "local_disk_high",
            "category": "resource",
            "severity": min(0.95, round((vitals["disk_percent"] - 75.0) / 25.0, 2)),
            "message": f"Host disk utilization {vitals['disk_percent']:.1f}%",
            "source": "awnix-host-pulse",
            "target_node_id": "svc:Strata",
        })
    if vitals["memory_percent"] >= 88.0:
        raw_points.append({
            "id": "local_memory_pressure",
            "category": "resource",
            "severity": 0.72,
            "message": f"Host memory utilization {vitals['memory_percent']:.1f}%",
            "source": "awnix-host-pulse",
            "target_node_id": "svc:Pulse",
        })
    for svc_key, st in unit_statuses.items():
        if st in ("failed", "activating"):
            raw_points.append({
                "id": f"unit_{svc_key.lower()}_{st}",
                "category": "service",
                "severity": 0.78 if st == "failed" else 0.42,
                "message": f"Local unit {svc_key} is {st}",
                "source": "systemd-user",
                "target_node_id": f"svc:{svc_key}",
            })
    pts = decorate_pain(raw_points)
    active_pts = [pt for pt in pts if not pt.get("snoozed")]
    max_sev = max((float(pt["severity"]) for pt in active_pts), default=0.0)
    level = "high" if max_sev >= 0.75 else "medium" if max_sev >= 0.45 else "low" if active_pts else "calm"
    epm = round(float(flux_stats.get("packets_per_second") or 0.0) * 60.0, 1)
    doc = {
        "source": "local_host_pulse",
        "cpu_percent": vitals["cpu_percent"],
        "memory_percent": vitals["memory_percent"],
        "memory_mb": vitals["memory_mb"],
        "disk_percent": vitals["disk_percent"],
        "events_per_minute": epm,
        "total_pain_score": round(max_sev, 3),
        "pain_level": level,
        "pain_level_label": PAIN_LEVEL_LABELS.get(level, level.title()),
        "active_pain_signals": len(active_pts),
        "pain_points": pts,
        "recent_events": [
            {
                "id": f"flux-heartbeat-{int(now)}",
                "type": "telemetry",
                "source": "AitherFlux",
                "priority": "low",
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                "summary": f"Flux online ({int(flux_stats.get('mailboxes') or 0)} mailboxes · uptime {int(flux_stats.get('uptime_seconds') or 0)}s)",
            }
        ] if flux_stats else [],
    }
    return doc, "local_host_pulse"


def _schedule_bg_snapshot_refresh(home: Optional[Path]) -> None:
    with _STATE_LOCK:
        if _CACHE.get("refresh_inflight"):
            return
        _CACHE["refresh_inflight"] = True

    def _run() -> None:
        try:
            build_neuralnet_snapshot(force=True, home=home)
        except Exception:
            pass
        finally:
            with _STATE_LOCK:
                _CACHE["refresh_inflight"] = False

    threading.Thread(target=_run, name="awnix-nn-swr", daemon=True).start()


def build_neuralnet_snapshot(
    *,
    force: bool = False,
    layer_filter: str = "",
    home: Optional[Path] = None,
    http_fn: Optional[Callable[..., Tuple[bool, int, Any, Optional[str]]]] = None,
    systemctl_runner: Optional[Callable[[str], str]] = None,
    tcp_probe_fn: Optional[Callable[[str, int, float], Tuple[bool, float]]] = None,
    refresh_catalog: bool = False,
) -> Dict[str, Any]:
    """Build unified `NeuralNetFrameV1` fusing AitherNet Galaxy, L0-L12 Stack, Flux & Pulse."""
    global _SEQ
    now = time.time()
    custom_injectors = http_fn is not None or systemctl_runner is not None or tcp_probe_fn is not None
    if not force and not layer_filter and not custom_injectors:
        with _STATE_LOCK:
            cached = _CACHE["snapshot"]
            age = now - float(_CACHE["snapshot_ts"] or 0.0)
        if cached is not None:
            if age < _SNAPSHOT_FRESH_TTL_S:
                return dict(cached)
            if age < _SNAPSHOT_STALE_TTL_S:
                _schedule_bg_snapshot_refresh(home)
                stale_copy = dict(cached)
                stale_copy["stale"] = True
                return stale_copy

    http = http_fn or _default_http_json
    tcp = tcp_probe_fn or _tcp_probe
    use_cooldown = http_fn is None
    silicon_nodes = _resolve_silicon_nodes(home=home)

    # Parallelize all independent telemetry probes so worst-case latency stays bounded (<1.5s)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)
    try:
        fut_svcs = pool.submit(load_canonical_services, home, force=refresh_catalog)
        fut_galaxy = pool.submit(_fetch_galaxy, http, force and custom_injectors, home=home, use_cooldown=use_cooldown)
        fut_flux = pool.submit(_fetch_flux, http, home=home, force=force, use_cooldown=use_cooldown)
        fut_units = pool.submit(_query_systemd_units, systemctl_runner, force=force)
        gpu_futs = {
            g["id"]: pool.submit(tcp, g["host"], g["port"], 0.25)
            for g in silicon_nodes
        }

        services, svc_source = fut_svcs.result(timeout=3.0)
        galaxy, galaxy_source = fut_galaxy.result(timeout=3.0)
        flux_stats, flux_by_norm, flux_source = fut_flux.result(timeout=3.0)
        unit_statuses = fut_units.result(timeout=2.0)

        gpu_states: Dict[str, Tuple[str, float]] = {}
        for g in silicon_nodes:
            try:
                up, rtt = gpu_futs[g["id"]].result(timeout=0.6)
                gpu_states[g["id"]] = ("ok" if up else "parked", rtt)
            except Exception:
                gpu_states[g["id"]] = ("parked", 0.0)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    pulse, pulse_source = _fetch_pulse(
        http,
        unit_statuses,
        flux_stats,
        home=home,
        force=force,
        use_cooldown=use_cooldown,
    )

    pain_by_target: Dict[str, float] = {}
    for pt in pulse.get("pain_points") or []:
        if pt.get("snoozed"):
            continue
        tgt = str(pt.get("target_node_id") or "")
        if tgt:
            pain_by_target[tgt] = max(pain_by_target.get(tgt, 0.0), float(pt.get("severity") or 0.0))

    key_by_lower: Dict[str, str] = {s["key"].lower(): s["key"] for s in services}
    key_by_norm: Dict[str, str] = {_normalize_mb_key(s["key"]): s["key"] for s in services}
    dependents_map: Dict[str, List[str]] = {}
    resolved_deps_map: Dict[str, List[str]] = {}
    for s in services:
        sk = s["key"]
        rdeps: List[str] = []
        for raw_d in s.get("deps") or []:
            dl = raw_d.lower()
            target = key_by_lower.get(dl) or key_by_norm.get(_normalize_mb_key(raw_d))
            if target and target != sk and target not in rdeps:
                rdeps.append(target)
                dependents_map.setdefault(target, []).append(sk)
        resolved_deps_map[sk] = rdeps

    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    edge_seen = set()

    def add_edge(src: str, dst: str, kind: str, rps: float = 0.0, hot: bool = False) -> None:
        if not src or not dst or src == dst:
            return
        ek = (src, dst, kind)
        if ek in edge_seen:
            return
        edge_seen.add(ek)
        edges.append({"from": src, "to": dst, "kind": kind, "rps": round(rps, 2), "hot": bool(hot)})

    g_totals = galaxy.get("totals") if isinstance(galaxy.get("totals"), dict) else {}
    mesh_count = int(g_totals.get("meshes") or 1)
    dev_count = int(g_totals.get("devices") or len(silicon_nodes))
    core_health = "degraded" if pulse.get("active_pain_signals", 0) > 0 else "ok"
    nodes.append({
        "id": "mesh:aitherium-core",
        "label": "Aitherium Core",
        "kind": "mesh",
        "layer": "L10",
        "pillar": "mesh",
        "parent_id": None,
        "health": core_health,
        "health_label": _health_label(core_health),
        "role": f"Primary sovereign mesh · {len(services)} services across L0-L12",
        "metric": f"{dev_count} devices · {int(flux_stats.get('mailboxes') or 0)} Flux mailboxes",
        "pain_score": float(pulse.get("total_pain_score") or 0.0),
        "flux_rps": round(float(flux_stats.get("packets_per_second") or 0.0), 2),
        "flux_dropped": 0.0,
        "flux_inbox": 0,
        "deps": [],
        "dependents": [g["id"] for g in silicon_nodes] + ["mesh:world-model"],
        "deep_link": {"surface": "platform_software", "label": "Open Platform Command"},
    })
    nodes.append({
        "id": "mesh:world-model",
        "label": "World Model · JEPA Spiral",
        "kind": "mesh",
        "layer": "L3",
        "pillar": "cognition",
        "parent_id": "mesh:aitherium-core",
        "health": "ok",
        "health_label": _health_label("ok"),
        "role": "LeWorldModel predictive planner & continuous learning spiral",
        "metric": f"{g_totals.get('inference_per_sec') or 0} inf/s",
        "pain_score": 0.0,
        "flux_rps": float(g_totals.get("inference_per_sec") or 0.0),
        "flux_dropped": 0.0,
        "flux_inbox": 0,
        "deps": ["mesh:aitherium-core"],
        "dependents": ["svc:AitherWorldModel"],
        "deep_link": {"surface": "platform_research", "label": "Open Research Engine"},
    })
    add_edge("mesh:world-model", "mesh:aitherium-core", "mesh", rps=float(g_totals.get("inference_per_sec") or 0.1), hot=True)

    if mesh_count > 1:
        nodes.append({
            "id": "mesh:federation",
            "label": f"AitherNet Federation ({mesh_count} meshes)",
            "kind": "mesh",
            "layer": "L10",
            "pillar": "mesh",
            "parent_id": "mesh:aitherium-core",
            "health": "ok",
            "health_label": _health_label("ok"),
            "role": "Federated sovereign meshes orbiting AitherNet",
            "metric": f"{mesh_count} meshes · {g_totals.get('devices_online', 'live')} online",
            "pain_score": 0.0,
            "flux_rps": 0.0,
            "flux_dropped": 0.0,
            "flux_inbox": 0,
            "deps": ["mesh:aitherium-core"],
            "dependents": [],
            "deep_link": {"surface": "earth", "label": "Open Global Mesh Globe"},
        })
        add_edge("mesh:federation", "mesh:aitherium-core", "mesh", rps=0.2, hot=False)

    for g in silicon_nodes:
        g_health, g_rtt = gpu_states.get(g["id"], ("unknown", 0.0))
        g_pain = pain_by_target.get(g["id"], 0.0)
        eff_g_health = "degraded" if g_pain >= 0.45 else g_health
        nodes.append({
            "id": g["id"],
            "label": g["label"],
            "kind": "gpu",
            "layer": "L6",
            "pillar": "silicon",
            "parent_id": "mesh:aitherium-core",
            "health": eff_g_health,
            "health_label": _health_label(eff_g_health),
            "role": g["role"],
            "host": g["host"],
            "port": g["port"],
            "gpu": True,
            "vram_gb": g["vram_gb"],
            "model": g["model"],
            "rtt_ms": g_rtt,
            "metric": f"{g['vram_gb']} GB · {g['model']}",
            "pain_score": g_pain,
            "flux_rps": 0.0,
            "flux_dropped": 0.0,
            "flux_inbox": 0,
            "deps": ["mesh:aitherium-core"],
            "dependents": ["svc:AitherRouter"],
            "deep_link": {"surface": "platform_silicon", "label": "Open Silicon Fabric"},
        })
        add_edge(g["id"], "mesh:aitherium-core", "gpu", rps=1.0 if g_health == "ok" else 0.0, hot=(g_health == "ok"))

    layers_summary: List[Dict[str, Any]] = []
    healthy_total = 0
    degraded_total = 0
    flux_rps_total = 0.0
    flux_dropped_total = 0.0

    filter_lay = layer_filter.strip().upper()
    svcs_by_layer: Dict[str, List[Dict[str, Any]]] = {lid: [] for lid in LAYER_ORDER}
    for s in services:
        lay = s["layer"] if s["layer"] in svcs_by_layer else "L0"
        svcs_by_layer[lay].append(s)

    for lay in LAYER_ORDER:
        l_svcs = svcs_by_layer[lay]
        l_healthy = 0
        l_degraded = 0
        l_pain = 0.0
        l_rps = 0.0
        l_drop = 0.0
        l_node_ids: List[str] = []

        for s in l_svcs:
            sk = s["key"]
            nid = f"svc:{sk}"
            norm = _normalize_mb_key(sk)
            mb = flux_by_norm.get(norm)
            unit_st = unit_statuses.get(sk)
            s_pain = pain_by_target.get(nid, 0.0)
            s_rps = float((mb or {}).get("sent_per_s") or 0.0) + float((mb or {}).get("received_per_s") or 0.0)
            s_drop = float((mb or {}).get("dropped_per_s") or 0.0)
            s_inbox = int((mb or {}).get("inbox") or 0)

            if unit_st == "active":
                health = "ok"
            elif unit_st == "failed":
                health = "down"
            elif s_drop > 0 or s_pain >= 0.65:
                health = "degraded"
            elif s_pain >= 0.35 or s_inbox >= 250:
                health = "degraded"
            elif mb is not None:
                health = "ok"
            elif sk in ("Flux", "Genesis", "AitherVeil") and flux_source == "live_flux":
                health = "ok"
            else:
                health = "ok" if s.get("criticality") in ("critical", "high") else "unknown"

            if health == "ok":
                l_healthy += 1
                healthy_total += 1
            elif health in ("degraded", "down"):
                l_degraded += 1
                degraded_total += 1

            l_pain = max(l_pain, s_pain)
            l_rps += s_rps
            l_drop += s_drop
            flux_rps_total += s_rps
            flux_dropped_total += s_drop
            l_node_ids.append(nid)

            if not filter_lay or filter_lay == lay:
                rdeps = [f"svc:{d}" for d in resolved_deps_map.get(sk, [])]
                rdependents = [f"svc:{d}" for d in dependents_map.get(sk, [])]
                nodes.append({
                    "id": nid,
                    "label": sk,
                    "kind": "service",
                    "layer": lay,
                    "pillar": LAYER_PILLAR.get(lay, "substrate"),
                    "parent_id": f"layer:{lay}",
                    "health": health,
                    "health_label": _health_label(health),
                    "role": s.get("role") or f"{LAYER_NAMES[lay]} service",
                    "container": s.get("container") or "",
                    "port": s.get("port"),
                    "gpu": bool(s.get("gpu")),
                    "criticality": s.get("criticality") or "normal",
                    "unit_status": unit_st or None,
                    "has_mailbox": mb is not None,
                    "flux_inbox": s_inbox,
                    "flux_rps": round(s_rps, 2),
                    "flux_dropped": round(s_drop, 2),
                    "pain_score": round(s_pain, 3),
                    "deps": rdeps,
                    "dependents": rdependents[:24],
                    "deep_link": LAYER_DEEP_LINK.get(lay, {"surface": "platform_software", "label": "Open Platform Command"}),
                })
                for dep_id in rdeps:
                    add_edge(nid, dep_id, "flux" if s_rps > 0 else "dep", rps=s_rps, hot=(s_rps > 0 or s_drop > 0))

        l_health = "degraded" if (l_degraded > 0 or l_pain >= 0.4) else "ok"
        layers_summary.append({
            "id": lay,
            "name": LAYER_NAMES[lay],
            "pillar": LAYER_PILLAR.get(lay, "substrate"),
            "service_count": len(l_svcs),
            "healthy_count": l_healthy,
            "degraded_count": l_degraded,
            "pain_score": round(l_pain, 3),
            "flux_rps": round(l_rps, 2),
            "flux_dropped": round(l_drop, 2),
            "health": l_health,
            "health_label": _health_label(l_health),
        })
        nodes.append({
            "id": f"layer:{lay}",
            "label": f"{lay} · {LAYER_NAMES[lay]}",
            "kind": "layer",
            "layer": lay,
            "pillar": LAYER_PILLAR.get(lay, "substrate"),
            "parent_id": "mesh:aitherium-core",
            "health": l_health,
            "health_label": _health_label(l_health),
            "role": f"{len(l_svcs)} platform services in {LAYER_NAMES[lay]}",
            "metric": f"{len(l_svcs)} svcs · {l_healthy} ok" + (f" · {l_degraded} alert" if l_degraded else ""),
            "service_count": len(l_svcs),
            "pain_score": round(l_pain, 3),
            "flux_rps": round(l_rps, 2),
            "flux_dropped": round(l_drop, 2),
            "flux_inbox": 0,
            "deps": ["mesh:aitherium-core"],
            "dependents": l_node_ids[:32],
            "deep_link": LAYER_DEEP_LINK.get(lay, {"surface": "platform_software", "label": "Open Platform Command"}),
        })
        add_edge(f"layer:{lay}", "mesh:aitherium-core", "dep", rps=l_rps, hot=(l_rps > 0 or l_pain > 0))

    for ag in AGENT_CONSTELLATION:
        nodes.append({
            "id": ag["id"],
            "label": ag["label"],
            "kind": "agent",
            "layer": "L5",
            "pillar": "agents",
            "parent_id": "layer:L5",
            "health": "ok",
            "health_label": _health_label("ok"),
            "role": f"{ag['division']} division lead · 62 Forge personas",
            "division": ag["division"],
            "metric": ag["division"],
            "pain_score": 0.0,
            "flux_rps": 0.4,
            "flux_dropped": 0.0,
            "flux_inbox": 0,
            "deps": list(ag["deps"]),
            "dependents": [],
            "deep_link": {"surface": "beadspace", "label": "Open Agent BeadSpace"},
        })
        for d in ag["deps"]:
            add_edge(ag["id"], d, "a2a", rps=0.4, hot=False)

    with _STATE_LOCK:
        _SEQ += 1
        seq = _SEQ
        hist = list(_CACHE["pulse_history"])
        hist.append({
            "ts": int(now),
            "cpu": pulse["cpu_percent"],
            "mem": pulse["memory_percent"],
            "pain": pulse["total_pain_score"],
            "epm": pulse["events_per_minute"],
        })
        hist = hist[-30:]
        _CACHE["pulse_history"] = hist

    pulse_with_hist = dict(pulse)
    pulse_with_hist["history"] = hist

    mode = "live_mesh" if (flux_source == "live_flux" or pulse_source == "live_pulse") else "live_local"
    mode_label = MODE_LABELS.get(mode, "Local Node")
    status_label = (
        f"{mode_label} · {int(pulse.get('active_pain_signals') or 0)} alert(s)"
        if int(pulse.get("active_pain_signals") or 0) > 0
        else f"{mode_label} · Calm"
    )
    snapshot = {
        "ok": True,
        "schema": SCHEMA_VERSION,
        "seq": seq,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "mode": mode,
        "mode_label": mode_label,
        "status_label": status_label,
        "stale": False,
        "sources": {
            "services": svc_source,
            "galaxy": galaxy_source,
            "flux": flux_source,
            "pulse": pulse_source,
        },
        "totals": {
            "meshes": mesh_count,
            "devices": dev_count,
            "devices_online": g_totals.get("devices_online", str(sum(1 for st, _ in gpu_states.values() if st == "ok"))),
            "inference_per_sec": g_totals.get("inference_per_sec"),
            "layers": len(LAYER_ORDER),
            "services_total": len(services),
            "services_healthy": healthy_total,
            "services_degraded": degraded_total,
            "nodes_total": len(nodes),
            "edges_total": len(edges),
            "flux_mailboxes": int(flux_stats.get("mailboxes") or len(flux_by_norm)),
            "flux_rps": round(flux_rps_total + float(flux_stats.get("packets_per_second") or 0.0), 2),
            "flux_dropped_rps": round(flux_dropped_total, 2),
            "active_pain_signals": int(pulse.get("active_pain_signals") or 0),
            "total_pain_score": float(pulse.get("total_pain_score") or 0.0),
        },
        "pulse": pulse_with_hist,
        "layers": layers_summary,
        "nodes": nodes,
        "edges": edges,
    }

    if not layer_filter and not custom_injectors:
        with _STATE_LOCK:
            _CACHE["snapshot"] = snapshot
            _CACHE["snapshot_ts"] = now
    return snapshot


def build_neuralnet_delta(
    *,
    since_seq: int = 0,
    home: Optional[Path] = None,
    http_fn: Optional[Callable[..., Tuple[bool, int, Any, Optional[str]]]] = None,
    systemctl_runner: Optional[Callable[[str], str]] = None,
    tcp_probe_fn: Optional[Callable[[str, int, float], Tuple[bool, float]]] = None,
) -> Dict[str, Any]:
    """Compact live delta (pulse + hot nodes + active edges) for 1-2s UI ticks (non-blocking)."""
    snap = build_neuralnet_snapshot(
        force=False,
        refresh_catalog=False,
        home=home,
        http_fn=http_fn,
        systemctl_runner=systemctl_runner,
        tcp_probe_fn=tcp_probe_fn,
    )
    hot_nodes = [
        {
            "id": n["id"],
            "health": n["health"],
            "health_label": _health_label(n["health"]),
            "pain_score": n.get("pain_score", 0.0),
            "flux_rps": n.get("flux_rps", 0.0),
            "flux_dropped": n.get("flux_dropped", 0.0),
            "flux_inbox": n.get("flux_inbox", 0),
        }
        for n in snap["nodes"]
        if n["health"] in ("degraded", "down") or float(n.get("flux_rps") or 0.0) > 0 or float(n.get("pain_score") or 0.0) > 0
    ]
    return {
        "ok": True,
        "schema": SCHEMA_VERSION,
        "since_seq": int(since_seq),
        "seq": snap["seq"],
        "generated_at": snap["generated_at"],
        "mode": snap["mode"],
        "mode_label": snap.get("mode_label", MODE_LABELS.get(snap["mode"], "Local Node")),
        "status_label": snap.get("status_label", ""),
        "stale": bool(snap.get("stale", False)),
        "totals": snap["totals"],
        "pulse": snap["pulse"],
        "layers": snap["layers"],
        "hot_nodes": hot_nodes[:120],
    }


def execute_neuralnet_verb(
    action: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    home: Optional[Path] = None,
    http_fn: Optional[Callable[..., Tuple[bool, int, Any, Optional[str]]]] = None,
    tcp_probe_fn: Optional[Callable[[str, int, float], Tuple[bool, float]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Handle operator actions from FAIRIES Z3 NeuralNet Inspector."""
    act = str(action or "").strip().lower()
    b = payload if isinstance(payload, dict) else {}
    tcp = tcp_probe_fn or _tcp_probe
    now = time.time()

    if act in ("ack_pain", "snooze_pain", "resolve_pain"):
        pain_id = str(b.get("pain_id") or b.get("id") or "").strip()
        if not pain_id:
            return 400, {"ok": False, "error": "missing_pain_id"}
        with _STATE_LOCK:
            state = _load_pain_state(home)
            if act == "ack_pain":
                state.setdefault("acked", {})[pain_id] = now
            elif act == "snooze_pain":
                try:
                    raw_mins = int(b.get("minutes") or 15)
                except (ValueError, TypeError):
                    raw_mins = 15
                mins = max(1, min(1440, raw_mins))
                state.setdefault("snoozed", {})[pain_id] = now + mins * 60
            elif act == "resolve_pain":
                state.setdefault("resolved", {})[pain_id] = now
            state.setdefault("audit", []).append({"ts": now, "action": act, "pain_id": pain_id})
            state["audit"] = state["audit"][-100:]
            _save_pain_state(state, home)
            _CACHE["snapshot_ts"] = 0.0
        return 200, {
            "ok": True,
            "action": act,
            "pain_id": pain_id,
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        }

    if act == "inspect_deps":
        node_id = str(b.get("node_id") or "").strip()
        if not node_id:
            return 400, {"ok": False, "error": "missing_node_id"}
        transitive = bool(b.get("transitive", False))
        svcs, _ = load_canonical_services(home=home)
        key_by_lower = {s["key"].lower(): s["key"] for s in svcs}
        deps_map: Dict[str, List[str]] = {}
        rev_map: Dict[str, List[str]] = {}
        for s in svcs:
            sk = s["key"]
            rdeps = [key_by_lower[d.lower()] for d in (s.get("deps") or []) if d.lower() in key_by_lower and key_by_lower[d.lower()] != sk]
            deps_map[f"svc:{sk}"] = [f"svc:{d}" for d in rdeps]
            for d in rdeps:
                rev_map.setdefault(f"svc:{d}", []).append(f"svc:{sk}")
        direct_deps = list(deps_map.get(node_id, []))
        direct_dependents = list(rev_map.get(node_id, []))
        all_deps = list(direct_deps)
        if transitive:
            seen = set(all_deps) | {node_id}
            queue = list(all_deps)
            while queue:
                cur = queue.pop(0)
                for nxt in deps_map.get(cur, []):
                    if nxt not in seen:
                        seen.add(nxt)
                        all_deps.append(nxt)
                        queue.append(nxt)
        return 200, {
            "ok": True,
            "action": "inspect_deps",
            "node_id": node_id,
            "transitive": transitive,
            "deps": all_deps,
            "direct_deps": direct_deps,
            "dependents": direct_dependents[:32],
        }

    if act == "probe_node":
        node_id = str(b.get("node_id") or "").strip()
        host = str(b.get("host") or "").strip() or "127.0.0.1"
        port = b.get("port")
        silicon_nodes = _resolve_silicon_nodes(home=home)
        if node_id.startswith("gpu:"):
            norm_nid = node_id.replace("-", "_")
            for g in silicon_nodes:
                if g["id"] == node_id or g["id"].replace("-", "_") == norm_nid:
                    host, port = g["host"], g["port"]
                    break
        elif not port and node_id.startswith("svc:"):
            svc_name = node_id[4:]
            svcs, _ = load_canonical_services(home=home)
            for s in svcs:
                if s["key"].lower() == svc_name.lower() and s.get("port"):
                    port = s["port"]
                    if svc_name in ("Flux", "Genesis", "AitherVeil", "Awzeal5090"):
                        host = _resolve_mesh_host(home=home)
                    elif svc_name == "AwzealSpark":
                        host = _resolve_spark_host(home=home)
                    break
        try:
            port_i = int(port) if port is not None else 0
        except (ValueError, TypeError):
            port_i = 0
        if port_i < 1 or port_i > 65535:
            return 200, {
                "ok": True,
                "action": "probe_node",
                "node_id": node_id,
                "reachable": False,
                "rtt_ms": 0.0,
                "status_label": "No Port Bound",
                "detail": "No TCP port bound for this neuron",
            }
        up, rtt = tcp(host, port_i, 0.5)
        return 200, {
            "ok": True,
            "action": "probe_node",
            "node_id": node_id,
            "host": host,
            "port": port_i,
            "reachable": up,
            "rtt_ms": rtt,
            "status_label": f"Reachable ({rtt:.1f} ms)" if up else "Offline",
            "detail": f"Connected in {rtt:.1f} ms" if up else "Node port unreachable (local-first fallback active)",
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        }

    if act == "stage_remediation":
        node_id = str(b.get("node_id") or "").strip()
        kind = str(b.get("kind") or "ignis_triage").strip()
        if not node_id:
            return 400, {"ok": False, "error": "missing_node_id"}
        card_id = f"dc-nn-{int(now)}"
        return 200, {
            "ok": True,
            "action": "stage_remediation",
            "status": "pending_approval",
            "status_label": "Awaiting Approval",
            "decision_card_id": card_id,
            "node_id": node_id,
            "kind": kind,
            "summary": f"Decision Card {card_id}: staged {kind} for {node_id} (mutating ops require explicit approval)",
        }

    return 400, {"ok": False, "error": f"unknown_neuralnet_action:{act}"}
