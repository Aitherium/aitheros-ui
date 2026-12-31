#!/usr/bin/env python3
"""Shared, fast, non-blocking AitherMesh & Hearth telemetry module.

Provides thread-safe TTL-cached snapshots of:
  - Local PC + live Tailscale / AitherMesh devices & known fleet peers
  - Live model inventory from AitherMicroScheduler (:8150/v1/models) + local GGUF scan
    mapped onto the 4 canonical Aither model family tiers
  - Local Aither service health (:8150, :8182, :9454, :10001, :47931, :10000/:8124, :9452)
  - AitherMesh connection state and root nodes (compute / storage / models / peer)
  - Open awdesk decisions count (:47931/decisions)
  - Active live agents / sessions count (:10001 / :47931)

Designed for <80ms cold collection, <1ms cached reads, and zero blocking on
offline services or disconnected Tailnet peers. Pure Python stdlib only.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import copy
import http.client
import json
import os
import platform
import re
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
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

DEFAULT_CACHE_TTL_S = 3.0
DEFAULT_STALE_TTL_S = 15.0
TAILSCALE_CACHE_TTL_S = 5.0
PEER_COOLDOWN_S = 15.0
HTTP_PROBE_TIMEOUT_S = 0.075
TCP_PROBE_TIMEOUT_S = 0.035
PEER_LATENCY_TIMEOUT_S = 0.035
TAILSCALE_CMD_TIMEOUT_S = 0.25

DRIVE_STATE_LABELS: Dict[str, str] = {
    "ready": "Ready",
    "driving": "Driving",
    "guiding": "Guiding",
    "listening": "Listening",
    "paused": "Paused",
    "offline": "Offline",
}

CLOUD_STATUS_LABELS: Dict[str, str] = {
    "live": "Live",
    "disabled_local_only": "Local-Only Mode ($0)",
    "offline": "Offline — Local $0 Active",
}

VALID_DEVICE_KINDS = ("pc", "laptop", "desktop", "dgx", "phone", "tablet")
VALID_MESH_ROLES = ("compute", "storage", "models", "peer")
VALID_DRIVE_STATES = ("ready", "driving", "guiding", "listening", "paused", "offline")

AITHER_MODEL_TIERS: Tuple[Dict[str, Any], ...] = (
    {
        "id": "aitherbits",
        "name": "AitherBits",
        "params": "4B",
        "tier": "phone · laptop",
        "label": "AitherBits (4B — phone · laptop)",
        "accent": "#ffcf5c",
        "router_patterns": ("aitherbits", "aither-bits", "bonsai2-4b", "bonsai-2-4b", "bonsai-4b"),
        "gguf_patterns": ("aitherbits", "aither-bits", "bonsai-2-4b", "bonsai2-4b"),
    },
    {
        "id": "aitherzeal",
        "name": "AitherZeal",
        "params": "35B",
        "tier": "your own GPU",
        "label": "AitherZeal (35B — your own GPU)",
        "accent": "#f4a261",
        "router_patterns": (
            "aitherzeal",
            "aither-zeal",
            "qwen4-35b",
            "bonsai2.5-27b",
            "bonsai-2.5-27b",
            "bonsai-selfhost",
            "aithercore-14b",
        ),
        "gguf_patterns": (
            "aitherzeal",
            "aither-zeal",
            "qwen4-35b",
            "bonsai-2.5-27b",
            "bonsai2.5-27b",
            "aithercore-14b",
        ),
    },
    {
        "id": "aithergale",
        "name": "AitherGale",
        "params": "422B",
        "tier": "on the mesh",
        "label": "AitherGale (422B — on the mesh)",
        "accent": "#e07a5f",
        "router_patterns": ("aithergale", "aither-gale", "422b"),
        "gguf_patterns": ("aithergale", "aither-gale"),
    },
    {
        "id": "aitherapex",
        "name": "AitherApex",
        "params": "552B",
        "tier": "on the mesh",
        "label": "AitherApex (552B — on the mesh)",
        "accent": "#d8a8ff",
        "router_patterns": ("aitherapex", "aither-apex", "552b"),
        "gguf_patterns": ("aitherapex", "aither-apex"),
    },
)

_AUX_GGUF_TOKENS = ("mmproj", "audioproj", "whisper", "lora", ".mtp.gguf")
_SKIP_SCAN_DIRS = {".git", "node_modules", ".venv", "__pycache__"}

_CACHE_LOCK = threading.RLock()
_SNAPSHOT_CACHE: Dict[Tuple[str, str], Tuple[float, Dict[str, Any]]] = {}
_SWR_INFLIGHT: set[Tuple[str, str]] = set()
_TAILSCALE_CACHE: Tuple[float, Optional[Dict[str, Any]]] = (0.0, None)
_PEER_LATENCY_COOLDOWN: Dict[str, float] = {}
_USAGE_LEDGER_LOCK = threading.RLock()
VALID_ROUTING_MODES = ("local_only", "local_first", "hybrid_fusion", "cloud_primary")


def clear_telemetry_cache() -> None:
    """Clear the in-process TTL cache, Tailscale cache, and peer cooldowns."""
    global _TAILSCALE_CACHE
    with _CACHE_LOCK:
        _SNAPSHOT_CACHE.clear()
        _SWR_INFLIGHT.clear()
        _TAILSCALE_CACHE = (0.0, None)
        _PEER_LATENCY_COOLDOWN.clear()


def _service_status_label(up: bool, healthy: bool) -> str:
    if up and healthy:
        return "Healthy"
    if up:
        return "Degraded"
    return "Offline"


def _slugify(text: str, fallback: str = "node") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return slug or fallback


def _get_local_ip() -> str:
    """Return the primary non-loopback local IPv4 address without sending packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.01)
            sock.connect(("192.0.2.1", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def _probe_tcp(host: str, port: int, timeout: float = TCP_PROBE_TIMEOUT_S) -> Tuple[bool, Optional[float]]:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True, round((time.perf_counter() - t0) * 1000.0, 2)
    except OSError:
        return False, None


def _http_get_json(
    url: str,
    *,
    timeout: float = HTTP_PROBE_TIMEOUT_S,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[bool, int, Any, Optional[float]]:
    t0 = time.perf_counter()
    parsed_url = urllib.parse.urlparse(url)
    if parsed_url.scheme == "http" and parsed_url.hostname:
        conn: Optional[http.client.HTTPConnection] = None
        try:
            conn = http.client.HTTPConnection(
                parsed_url.hostname,
                parsed_url.port or 80,
                timeout=timeout,
            )
            path = parsed_url.path or "/"
            if parsed_url.query:
                path = f"{path}?{parsed_url.query}"
            conn.request("GET", path, headers=headers or {})
            resp = conn.getresponse()
            status = int(resp.status)
            raw = resp.read(262144).decode("utf-8", errors="ignore")
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            if not raw.strip():
                return True, status, None, dt_ms
            try:
                return True, status, json.loads(raw), dt_ms
            except json.JSONDecodeError:
                return True, status, raw.strip()[:200], dt_ms
        except Exception:
            return False, 0, None, None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    req = urllib.request.Request(url, headers=headers or {})
    ctx = None
    if parsed_url.scheme == "https" and parsed_url.hostname and (
        parsed_url.hostname in ("127.0.0.1", "localhost", "::1")
        or parsed_url.hostname.startswith("100.64.")
    ):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            raw = resp.read(262144).decode("utf-8", errors="ignore")
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            if not raw.strip():
                return True, status, None, dt_ms
            try:
                return True, status, json.loads(raw), dt_ms
            except json.JSONDecodeError:
                return True, status, raw.strip()[:200], dt_ms
    except urllib.error.HTTPError as exc:
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        try:
            body = exc.read(65536).decode("utf-8", errors="ignore")
            parsed = json.loads(body) if body.strip().startswith("{") else body[:200]
        except Exception:
            parsed = None
        return True, int(exc.code), parsed, dt_ms
    except Exception:
        return False, 0, None, None


def _read_local_daemon_token(home: Path) -> str:
    """Read local awsh bearer token if present (never logged or returned)."""
    tok_path = home / ".aither" / "daemon-token"
    try:
        if tok_path.is_file():
            return tok_path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        pass
    return ""


def _read_tailscale_status(*, force: bool = False) -> Dict[str, Any]:
    global _TAILSCALE_CACHE
    now = time.monotonic()
    if not force:
        with _CACHE_LOCK:
            ts_time, ts_doc = _TAILSCALE_CACHE
            if ts_doc is not None and (now - ts_time) < TAILSCALE_CACHE_TTL_S:
                return copy.deepcopy(ts_doc)
    if not shutil.which("tailscale"):
        res = {"_available": False, "BackendState": "Unavailable"}
        with _CACHE_LOCK:
            _TAILSCALE_CACHE = (now, res)
        return copy.deepcopy(res)
    try:
        proc = subprocess.run(
            ["tailscale", "status", "--json"],
            capture_output=True,
            text=True,
            timeout=TAILSCALE_CMD_TIMEOUT_S,
        )
        if proc.stdout.strip():
            data = json.loads(proc.stdout)
            if isinstance(data, dict):
                data["_available"] = True
                with _CACHE_LOCK:
                    _TAILSCALE_CACHE = (now, data)
                return copy.deepcopy(data)
    except Exception:
        pass
    res = {"_available": False, "BackendState": "Unavailable"}
    with _CACHE_LOCK:
        _TAILSCALE_CACHE = (now, res)
    return copy.deepcopy(res)


def _classify_device_kind(name: str, os_name: str = "") -> str:
    low = f"{name} {os_name}".lower()
    if "dgx" in low:
        return "dgx"
    if any(k in low for k in ("ipad", "tablet", "tab-")):
        return "tablet"
    if any(k in low for k in ("android", "ios", "iphone", "pixel", "phone", "mobile")):
        return "phone"
    if any(k in low for k in ("laptop", "book", "notebook", "media0")):
        return "laptop"
    if any(k in low for k in ("desktop", "wsl", "workstation", "tower")):
        return "desktop"
    return "pc"


def _classify_mesh_role(name: str, kind: str = "") -> str:
    low = name.lower()
    if kind == "dgx" or any(k in low for k in ("dgx", "model", "zeal", "gale", "apex")):
        return "models"
    if any(k in low for k in ("nas", "storage", "vault", "archive", "backup")):
        return "storage"
    if any(k in low for k in ("wsl", "compute", "gpu", "render", "worker")):
        return "compute"
    return "peer"


def _extract_ip_from_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlparse(str(url or "").strip())
        host = parsed.hostname or ""
        return host.strip()
    except Exception:
        return ""


def _load_self_hints(home: Path) -> Tuple[str, set[str]]:
    """Read local node identity hints (tailnet IP / aliases) to prevent self duplication."""
    tailnet_ip = ""
    self_aliases: set[str] = set()
    posture_path = home / ".aither" / "infra-posture.json"
    if posture_path.is_file():
        try:
            doc = json.loads(posture_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(doc, dict):
                tip = str(doc.get("tailnet_ip") or "").strip()
                if tip:
                    tailnet_ip = tip
                for k in ("local_node", "hostname", "origin_node"):
                    val = str(doc.get(k) or "").strip().lower()
                    if val:
                        self_aliases.add(val)
        except Exception:
            pass
    return tailnet_ip, self_aliases


def _load_known_fleet_peers(home: Path) -> List[Dict[str, Any]]:
    """Load known fleet peers from ~/.config/awnix/ and ~/.aither/ registries.

    Entries are strictly marked online=False; live status is only ever promoted
    by active Tailscale/AitherMesh telemetry.
    """
    by_ip: Dict[str, Dict[str, Any]] = {}
    ordered: List[Dict[str, Any]] = []

    def _upsert(peer_id: str, name: str, ip: str, os_name: str = "", kind: str = "") -> None:
        clean_ip = str(ip or "").strip()
        clean_name = str(name or "").strip()
        if not clean_name:
            return
        if clean_ip in ("127.0.0.1", "::1", "localhost"):
            return
        resolved_kind = kind if kind in VALID_DEVICE_KINDS else _classify_device_kind(clean_name, os_name)
        if clean_ip and clean_ip in by_ip:
            existing = by_ip[clean_ip]
            # Prefer richer human label (e.g. fleet_nodes.json over env key)
            if len(clean_name) > len(existing["name"]) and existing.get("_source") == "mesh.env":
                existing["name"] = clean_name
                existing["id"] = _slugify(peer_id or clean_name)
                existing["kind"] = resolved_kind
            return
        entry = {
            "id": _slugify(peer_id or clean_name),
            "name": clean_name,
            "kind": resolved_kind,
            "ip": clean_ip,
            "online": False,
            "os": os_name.lower() if os_name else "",
            "latency_ms": None,
            "self": False,
            "detail": clean_ip or "AitherMesh peer",
            "_source": "config",
        }
        if clean_ip:
            by_ip[clean_ip] = entry
        ordered.append(entry)

    # 1. ~/.aither/fleet_nodes.json (richest labels & IDs)
    fleet_json = home / ".aither" / "fleet_nodes.json"
    if fleet_json.is_file():
        try:
            doc = json.loads(fleet_json.read_text(encoding="utf-8", errors="ignore"))
            nodes = doc.get("nodes") if isinstance(doc, dict) else doc
            if isinstance(nodes, list):
                for item in nodes:
                    if not isinstance(item, dict):
                        continue
                    nid = str(item.get("id") or "").strip()
                    label = str(item.get("label") or item.get("name") or nid).strip()
                    ip = str(item.get("ip") or _extract_ip_from_url(item.get("url", ""))).strip()
                    os_guess = "windows" if "win" in f"{nid} {label}".lower() else "linux"
                    _upsert(nid, label, ip, os_guess)
        except Exception:
            pass

    # 2. Optional user-local ~/.config/awnix/fleet-peers.json (and legacy peer registries)
    awnix_cfg = home / ".config" / "awnix"
    for fname in ("fleet-peers.json", "fleet.json", "fleet-nodes.json", "peers.json"):
        fpath = awnix_cfg / fname
        if fpath.is_file():
            try:
                doc = json.loads(fpath.read_text(encoding="utf-8", errors="ignore"))
                items = doc.get("nodes") or doc.get("peers") or doc.get("devices") if isinstance(doc, dict) else doc
                if isinstance(items, list):
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        nid = str(item.get("id") or item.get("name") or "").strip()
                        label = str(item.get("label") or item.get("name") or nid).strip()
                        ip = str(item.get("ip") or _extract_ip_from_url(item.get("url", ""))).strip()
                        _upsert(nid, label, ip, str(item.get("os") or ""), str(item.get("kind") or ""))
            except Exception:
                pass

    # 3. Optional user-local ~/.config/awnix/mesh.env (generic AWNIX_<NAME>_HOST entries only)
    mesh_env = awnix_cfg / "mesh.env"
    if mesh_env.is_file():
        try:
            for raw_line in mesh_env.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if not val or not key.endswith("_HOST"):
                    continue
                short = re.sub(r"^AWNIX_", "", key)
                short = re.sub(r"_HOST$", "", short).lower()
                if not short:
                    continue
                pid = _slugify(short, "peer")
                label = short.replace("_", " ").replace("-", " ").title()
                if val not in by_ip:
                    _upsert(pid, label, val, "linux", "")
                    if val in by_ip:
                        by_ip[val]["_source"] = "mesh.env"
        except Exception:
            pass

    # 4. ~/.aither/world-model.json peers (if any extra IPs exist)
    wm_path = home / ".aither" / "world-model.json"
    if wm_path.is_file():
        try:
            doc = json.loads(wm_path.read_text(encoding="utf-8", errors="ignore"))
            peers_map = doc.get("peers") if isinstance(doc, dict) else None
            if isinstance(peers_map, dict):
                for pname, pmeta in peers_map.items():
                    if not isinstance(pmeta, dict):
                        continue
                    ip = _extract_ip_from_url(pmeta.get("journal_url") or pmeta.get("fast_url") or "")
                    if ip and ip not in ("127.0.0.1", "::1"):
                        _upsert(str(pname), str(pname), ip, "linux")
        except Exception:
            pass

    for entry in ordered:
        entry.pop("_source", None)
    return ordered


def _is_auxiliary_gguf(filename: str) -> bool:
    low = filename.lower()
    if low.endswith(".part") or low.startswith("current"):
        return True
    return any(tok in low for tok in _AUX_GGUF_TOKENS)


def _scan_gguf_dirs(dirs: Sequence[Path], max_depth: int = 2) -> List[str]:
    """Fast bounded-depth scan for local GGUF model filenames."""
    found: List[str] = []
    seen_names: set[str] = set()
    visited_dirs: set[str] = set()

    def _walk(directory: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            real_dir = str(directory.resolve())
        except OSError:
            return
        if real_dir in visited_dirs:
            return
        visited_dirs.add(real_dir)
        try:
            with os.scandir(directory) as it:
                for entry in it:
                    name = entry.name
                    if name.startswith("."):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if depth < max_depth and name not in _SKIP_SCAN_DIRS:
                                _walk(Path(entry.path), depth + 1)
                        elif name.lower().endswith(".gguf") and not entry.is_symlink():
                            if not _is_auxiliary_gguf(name):
                                key = name.lower()
                                if key not in seen_names:
                                    seen_names.add(key)
                                    found.append(name)
                    except OSError:
                        continue
        except OSError:
            return

    for d in dirs:
        if d.is_dir():
            _walk(d, 0)
    return sorted(found, key=str.lower)


def _default_model_dirs(home: Path) -> List[Path]:
    return [
        home / ".aither" / "models",
        home / ".local" / "share" / "aither" / "models",
        home / ".local" / "share" / "awnix" / "models",
        home / "models",
    ]


def _parse_router(
    models_res: Tuple[bool, int, Any, Optional[float]],
    health_res: Tuple[bool, int, Any, Optional[float]],
) -> Dict[str, Any]:
    up_m, code_m, data_m, ms_m = models_res
    up_h, code_h, data_h, ms_h = health_res
    up = up_m or up_h
    healthy = bool(
        (up_h and code_h == 200 and isinstance(data_h, dict) and data_h.get("ok", True))
        or (up_m and code_m == 200 and isinstance(data_m, dict) and isinstance(data_m.get("data"), list))
    )
    models_raw: List[Dict[str, Any]] = []
    if isinstance(data_m, dict) and isinstance(data_m.get("data"), list):
        models_raw = [m for m in data_m["data"] if isinstance(m, dict) and m.get("id")]
    detail = "offline"
    if up:
        svc_name = str(data_h.get("service") or "router") if isinstance(data_h, dict) else "router"
        if models_raw:
            detail = f"{svc_name} · {len(models_raw)} models"
        elif isinstance(data_h, dict) and data_h.get("inference_ready") is False:
            detail = f"{svc_name} · idle — no model loaded"
        else:
            detail = svc_name
    return {
        "service": {
            "name": "AitherMicroScheduler",
            "port": 8150,
            "url": "http://127.0.0.1:8150",
            "up": up,
            "healthy": healthy,
            "status_label": _service_status_label(up, healthy),
            "latency_ms": ms_h if ms_h is not None else ms_m,
            "detail": detail,
        },
        "models_raw": models_raw,
        "health": data_h if isinstance(data_h, dict) else {},
    }


def _probe_gateway() -> Dict[str, Any]:
    up, code, data, ms = _http_get_json("http://127.0.0.1:8182/health")
    healthy = False
    detail = "offline"
    if up:
        if isinstance(data, dict):
            st = str(data.get("status") or "").lower()
            healthy = code == 200 and st in ("healthy", "ok", "ready")
            backends = data.get("backends") if isinstance(data.get("backends"), dict) else {}
            checked = backends.get("checked")
            detail = f"{checked} backends" if isinstance(checked, int) else (st or "up")
        else:
            healthy = code == 200
            detail = f"http {code}"
    return {
        "name": "AitherMCPGateway",
        "port": 8182,
        "url": "http://127.0.0.1:8182",
        "up": up,
        "healthy": healthy,
        "status_label": _service_status_label(up, healthy),
        "latency_ms": ms,
        "detail": detail,
    }


def _probe_a2ui() -> Dict[str, Any]:
    up, code, data, ms = _http_get_json("http://127.0.0.1:9454/health")
    healthy = False
    detail = "offline"
    if up:
        if isinstance(data, dict):
            healthy = code == 200 and bool(data.get("ok", True))
            wc = data.get("window_count")
            detail = f"{wc} windows" if isinstance(wc, int) else "ready"
        else:
            healthy = code == 200
            detail = f"http {code}"
    return {
        "name": "awnix-a2ui-host",
        "port": 9454,
        "url": "http://127.0.0.1:9454",
        "up": up,
        "healthy": healthy,
        "status_label": _service_status_label(up, healthy),
        "latency_ms": ms,
        "detail": detail,
    }


def _parse_awsh(
    health_res: Tuple[bool, int, Any, Optional[float]],
    agents_res: Optional[Tuple[bool, int, Any, Optional[float]]],
) -> Dict[str, Any]:
    up, code, data_h, ms = health_res
    healthy = False
    detail = "offline"
    inflight = 0
    orchestrator = ""
    registered: List[str] = []

    if up and isinstance(data_h, dict):
        st = str(data_h.get("status") or "").lower()
        healthy = code == 200 and st in ("healthy", "ok", "ready")
        orchestrator = str(data_h.get("agent") or "").strip()
        ver = str(data_h.get("version") or "").strip()
        chat_info = data_h.get("chat") if isinstance(data_h.get("chat"), dict) else {}
        try:
            inflight = int(chat_info.get("inflight") or 0)
        except (TypeError, ValueError):
            inflight = 0
        detail = f"{orchestrator or 'awsh'} v{ver}" if ver else (orchestrator or "healthy")

        if agents_res is not None:
            a_up, a_code, a_data, _ = agents_res
            if a_up and a_code == 200 and isinstance(a_data, dict):
                agents_list = a_data.get("agents")
                if isinstance(agents_list, list):
                    for ag in agents_list:
                        if isinstance(ag, dict):
                            nm = str(ag.get("name") or ag.get("identity") or "").strip()
                            if nm:
                                registered.append(nm)
                if not orchestrator:
                    orchestrator = str(a_data.get("orchestrator") or "").strip()
        if not registered and orchestrator and healthy:
            registered.append(orchestrator)
    elif up:
        healthy = code == 200
        detail = f"http {code}"

    return {
        "service": {
            "name": "awsh",
            "port": 10001,
            "url": "http://127.0.0.1:10001",
            "up": up,
            "healthy": healthy,
            "status_label": _service_status_label(up, healthy),
            "latency_ms": ms,
            "detail": detail,
        },
        "inflight": inflight,
        "registered": registered,
        "orchestrator": orchestrator,
    }


def _parse_awdesk(
    health_res: Tuple[bool, int, Any, Optional[float]],
    decisions_res: Tuple[bool, int, Any, Optional[float]],
) -> Dict[str, Any]:
    up_h, code_h, data_h, ms_h = health_res
    up_d, code_d, data_d, ms_d = decisions_res
    up = up_h or up_d
    healthy = bool(up_h and code_h == 200 and isinstance(data_h, dict) and data_h.get("ok", True))

    decisions_open = 0
    if up_d and code_d == 200:
        if isinstance(data_d, dict) and isinstance(data_d.get("decisions"), list):
            decisions_open = len(data_d["decisions"])
        elif isinstance(data_d, list):
            decisions_open = len(data_d)

    phase = ""
    activity = ""
    on_stage = 0
    if isinstance(data_h, dict):
        ls = data_h.get("lastState") if isinstance(data_h.get("lastState"), dict) else {}
        phase = str(ls.get("phase") or "").strip()
        activity = str(ls.get("activity") or "").strip()
        stg = data_h.get("stage") if isinstance(data_h.get("stage"), dict) else {}
        if isinstance(stg.get("onStage"), list):
            on_stage = len(stg["onStage"])

    detail = "offline"
    if up:
        parts = [p for p in (phase, activity) if p]
        detail = " · ".join(parts) if parts else "ready"

    return {
        "service": {
            "name": "awdesk",
            "port": 47931,
            "url": "http://127.0.0.1:47931",
            "up": up,
            "healthy": healthy,
            "status_label": _service_status_label(up, healthy),
            "latency_ms": ms_h if ms_h is not None else ms_d,
            "detail": detail,
        },
        "decisions_open": decisions_open,
        "phase": phase,
        "activity": activity,
        "on_stage": on_stage,
    }


def _opt_int(val: Any) -> Optional[int]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return None


def _opt_float(val: Any) -> Optional[float]:
    if isinstance(val, bool) or val is None:
        return None
    try:
        f = float(val)
        return round(f, 4) if (f == f and abs(f) != float("inf")) else None
    except (TypeError, ValueError):
        return None


def _parse_awzeal(
    res_10k: Tuple[bool, int, Any, Optional[float]],
    res_8124: Tuple[bool, int, Any, Optional[float]],
) -> Dict[str, Any]:
    up_10k, code_10k, data_10k, ms_10k = res_10k
    up_8124, code_8124, data_8124, ms_8124 = res_8124

    active_port = 10000 if up_10k else (8124 if up_8124 else 10000)
    up = up_10k or up_8124
    data = data_10k if up_10k else (data_8124 if up_8124 else None)
    code = code_10k if up_10k else (code_8124 if up_8124 else 0)
    ms = ms_10k if up_10k else (ms_8124 if up_8124 else None)

    healthy = False
    active_model = ""
    active_gguf = ""
    detail = "offline"
    metrics: Dict[str, Any] = {
        "requests": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "tokens_per_sec": None,
        "vram_used_mib": None,
    }
    if up:
        if isinstance(data, dict):
            st = str(data.get("status") or "").lower()
            healthy = code == 200 and (st in ("ok", "healthy", "ready") or bool(data.get("ok")))
            active_model = str(data.get("model") or "").strip()
            active_gguf = str(data.get("gguf") or "").strip()
            engine = str(data.get("engine") or "awzeal").strip()
            detail = f"{engine} · {active_model}" if active_model else engine
            req_n = _opt_int(
                data.get("requests")
                if data.get("requests") is not None
                else (data.get("requests_total") if data.get("requests_total") is not None else data.get("total_requests"))
            )
            pt_n = _opt_int(
                data.get("prompt_tokens")
                if data.get("prompt_tokens") is not None
                else data.get("tokens_prompt")
            )
            ct_n = _opt_int(
                data.get("completion_tokens")
                if data.get("completion_tokens") is not None
                else (data.get("tokens_generated") if data.get("tokens_generated") is not None else data.get("generated_tokens"))
            )
            tps_n = _opt_float(
                data.get("tokens_per_sec")
                if data.get("tokens_per_sec") is not None
                else (
                    data.get("tok_per_s")
                    if data.get("tok_per_s") is not None
                    else (data.get("batch1_tps") if data.get("batch1_tps") is not None else data.get("tps"))
                )
            )
            vram_n = _opt_float(
                data.get("vram_used_mib")
                if data.get("vram_used_mib") is not None
                else data.get("vram_mb")
            )
            metrics = {
                "requests": max(0, req_n) if req_n is not None else 0,
                "prompt_tokens": max(0, pt_n) if pt_n is not None else 0,
                "completion_tokens": max(0, ct_n) if ct_n is not None else 0,
                "tokens_per_sec": round(tps_n, 2) if tps_n is not None else None,
                "vram_used_mib": round(vram_n, 1) if vram_n is not None else None,
            }
        else:
            healthy = code == 200
            detail = f"port :{active_port}"

    return {
        "service": {
            "name": "awzeal",
            "port": active_port,
            "ports": {"10000": up_10k, "8124": up_8124},
            "url": f"http://127.0.0.1:{active_port}",
            "up": up,
            "healthy": healthy,
            "status_label": _service_status_label(up, healthy),
            "latency_ms": ms,
            "detail": detail,
        },
        "active_model": active_model,
        "active_gguf": active_gguf,
        "metrics": metrics,
    }


def _parse_awdive(
    health_res: Tuple[bool, int, Any, Optional[float]],
    status_res: Tuple[bool, int, Any, Optional[float]],
) -> Dict[str, Any]:
    up_h, code_h, data_h, ms_h = health_res
    up_s, code_s, data_s, ms_s = status_res
    up = up_h or up_s
    hd = data_h if isinstance(data_h, dict) else {}
    sd = data_s if isinstance(data_s, dict) else {}

    healthy = bool(
        (up_h and code_h == 200 and hd.get("ok", True))
        or (up_s and code_s == 200 and sd.get("ok", True))
    )

    if not up:
        drive: Dict[str, Any] = {
            "up": False,
            "state": "offline",
            "status_label": DRIVE_STATE_LABELS["offline"],
            "mode": "drive",
            "step": 0,
            "goal": "",
            "port": 9452,
            "listening": False,
            "paused": False,
            "hud_visible": False,
            "ui_shell": "",
            "accent": "",
            "status_text": "",
        }
        return {
            "service": {
                "name": "awdive",
                "port": 9452,
                "url": "http://127.0.0.1:9452",
                "up": False,
                "healthy": False,
                "status_label": _service_status_label(False, False),
                "latency_ms": None,
                "detail": "offline",
            },
            "drive": drive,
        }

    phase = str(sd.get("phase") or hd.get("phase") or "idle").strip().lower()
    mode = str(sd.get("mode") or hd.get("mode") or "drive").strip().lower()
    if mode not in ("drive", "guide", "background"):
        mode = "drive"
    try:
        step = int(sd.get("step") if sd.get("step") is not None else (hd.get("step") or 0))
    except (TypeError, ValueError):
        step = 0
    goal = str(sd.get("goal") or hd.get("goal") or "").strip()
    active = bool(sd["active"] if "active" in sd else hd.get("active", False))
    paused = bool(
        (sd["paused_takeover"] if "paused_takeover" in sd else hd.get("paused_takeover", False))
        or phase == "paused_takeover"
    )
    listening = bool(sd["listening"] if "listening" in sd else hd.get("listening", False))
    hud_visible = bool(sd["hud_visible"] if "hud_visible" in sd else hd.get("hud_visible", False))
    ui_shell = str(hd.get("ui_shell") or sd.get("ui_shell") or "").strip()
    accent = str(hd.get("accent") or sd.get("accent") or "").strip()
    status_text = str(sd.get("status_text") or hd.get("status_text") or "").strip()

    if paused:
        state = "paused"
    elif listening:
        state = "listening"
    elif active or phase in ("seeing", "acting", "awaiting_confirm"):
        state = "guiding" if mode == "guide" else "driving"
    else:
        state = "ready"

    if state in ("driving", "guiding") and step > 0:
        detail = f"{state} · step {step}"
    elif state == "ready":
        detail = f"ready · {mode}"
    else:
        detail = state

    drive = {
        "up": True,
        "state": state,
        "status_label": DRIVE_STATE_LABELS.get(state, state.title()),
        "mode": mode,
        "step": step,
        "goal": goal,
        "port": 9452,
        "listening": listening,
        "paused": paused,
        "hud_visible": hud_visible,
        "ui_shell": ui_shell,
        "accent": accent,
        "status_text": status_text,
    }
    return {
        "service": {
            "name": "awdive",
            "port": 9452,
            "url": "http://127.0.0.1:9452",
            "up": True,
            "healthy": healthy,
            "status_label": _service_status_label(True, healthy),
            "latency_ms": ms_h if ms_h is not None else ms_s,
            "detail": detail,
        },
        "drive": drive,
    }


def _match_tier_id(text: str, *, for_gguf: bool = False) -> Optional[str]:
    low = str(text or "").strip().lower()
    if not low:
        return None
    key = "gguf_patterns" if for_gguf else "router_patterns"
    for tier in AITHER_MODEL_TIERS:
        if any(pat in low for pat in tier[key]):
            return str(tier["id"])
    return None


def _build_models_inventory(
    router_models_raw: List[Dict[str, Any]],
    local_ggufs: List[str],
    awzeal_active_model: str,
    awzeal_active_gguf: str,
    mesh_connected: bool,
) -> Tuple[List[Dict[str, Any]], str, str, List[str]]:
    router_ids: List[str] = []
    tier_router_ready: Dict[str, List[str]] = {t["id"]: [] for t in AITHER_MODEL_TIERS}
    tier_local_files: Dict[str, List[str]] = {t["id"]: [] for t in AITHER_MODEL_TIERS}

    for item in router_models_raw:
        mid = str(item.get("id") or "").strip()
        if not mid:
            continue
        router_ids.append(mid)
        meta = item.get("aither") if isinstance(item.get("aither"), dict) else {}
        if meta.get("available", True) is False:
            continue
        tid = _match_tier_id(mid, for_gguf=False)
        if tid:
            tier_router_ready[tid].append(mid)

    for fname in local_ggufs:
        tid = _match_tier_id(fname, for_gguf=True)
        if tid:
            tier_local_files[tid].append(fname)

    active_tier = _match_tier_id(awzeal_active_model, for_gguf=False) or _match_tier_id(
        awzeal_active_gguf, for_gguf=True
    )
    primary_active_model = awzeal_active_model
    if not active_tier:
        for tid in ("aitherzeal", "aitherbits", "aithergale", "aitherapex"):
            if tier_router_ready[tid]:
                active_tier = tid
                primary_active_model = tier_router_ready[tid][0]
                break

    models: List[Dict[str, Any]] = []
    for tier in AITHER_MODEL_TIERS:
        tid = str(tier["id"])
        r_models = tier_router_ready[tid]
        l_files = tier_local_files[tid]
        is_active = bool(active_tier == tid and (primary_active_model or r_models))
        ready = bool(r_models) or is_active
        local_weights = bool(l_files)
        available = ready or local_weights
        tier_active_model = (
            primary_active_model if is_active and primary_active_model else (r_models[0] if r_models else "")
        )

        if is_active:
            status = "Active on this PC"
        elif ready:
            status = "Ready on router"
        elif local_weights:
            status = "Weights on disk"
        elif tier["tier"] == "on the mesh":
            status = "On AitherMesh" if mesh_connected else "Mesh offline"
        else:
            status = "Not installed"

        models.append({
            "id": tid,
            "name": tier["name"],
            "params": tier["params"],
            "tier": tier["tier"],
            "label": tier["label"],
            "accent": tier["accent"],
            "ready": ready,
            "available": available,
            "active": is_active,
            "active_model": tier_active_model,
            "local_weights": local_weights,
            "local_files": l_files[:8],
            "router_models": r_models[:8],
            "status": status,
        })

    return models, primary_active_model, active_tier or "", router_ids


def _probe_peer_latency(ip: str, *, force: bool = False) -> Optional[float]:
    """Quick best-effort concurrent TCP connect timing for an online Tailnet peer.

    Probes the 4 standard fleet ports in parallel and remembers unreachable IPs
    for PEER_COOLDOWN_S so dead peers never stall HUD refreshes.
    """
    if not ip:
        return None
    now = time.monotonic()
    if not force:
        with _CACHE_LOCK:
            cooldown_until = _PEER_LATENCY_COOLDOWN.get(ip, 0.0)
            if cooldown_until > now:
                return None

    ports = (8001, 22, 8310, 8197)
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=len(ports))
    futs = [ex.submit(_probe_tcp, ip, port, timeout=PEER_LATENCY_TIMEOUT_S) for port in ports]
    best_ms: Optional[float] = None
    try:
        done, _ = concurrent.futures.wait(futs, timeout=PEER_LATENCY_TIMEOUT_S * 2.5)
        for fut in done:
            try:
                ok, ms = fut.result()
                if ok and ms is not None:
                    if best_ms is None or ms < best_ms:
                        best_ms = ms
            except Exception:
                continue
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    with _CACHE_LOCK:
        if best_ms is not None:
            _PEER_LATENCY_COOLDOWN.pop(ip, None)
        else:
            _PEER_LATENCY_COOLDOWN[ip] = time.monotonic() + PEER_COOLDOWN_S
    return best_ms


def _build_devices_and_mesh(
    ts_data: Dict[str, Any],
    known_peers: List[Dict[str, Any]],
    self_tailnet_hint: str,
    self_aliases: set[str],
    services: Dict[str, Dict[str, Any]],
    *,
    force: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    hostname = socket.gethostname() or "localhost"
    local_ip = _get_local_ip()
    backend_state = str(ts_data.get("BackendState") or "Unavailable")
    ts_self = ts_data.get("Self") if isinstance(ts_data.get("Self"), dict) else {}
    ts_self_ips = ts_self.get("TailscaleIPs") if isinstance(ts_self.get("TailscaleIPs"), list) else []
    ts_self_ip = str(ts_self_ips[0]) if ts_self_ips else ""
    ts_self_host = str(ts_self.get("HostName") or "").strip()

    health_list = ts_data.get("Health") if isinstance(ts_data.get("Health"), list) else []
    health_note = str(health_list[0]).strip() if health_list else ""

    tailnet_info = ts_data.get("CurrentTailnet") if isinstance(ts_data.get("CurrentTailnet"), dict) else {}
    tailnet = str(tailnet_info.get("Name") or ts_data.get("MagicDNSSuffix") or "").strip()

    self_ip = ts_self_ip or local_ip
    self_device: Dict[str, Any] = {
        "id": _slugify(hostname, "this-pc"),
        "name": "This PC",
        "kind": "pc",
        "ip": self_ip,
        "online": True,
        "os": platform.system().lower() or "linux",
        "latency_ms": 0.0,
        "self": True,
        "detail": ts_self_ip or hostname,
    }

    self_names = {hostname.lower(), "this pc", "localhost"} | self_aliases
    if ts_self_host:
        self_names.add(ts_self_host.lower())
    self_ips = {ip for ip in (ts_self_ip, local_ip, self_tailnet_hint, "127.0.0.1") if ip}

    peers: List[Dict[str, Any]] = []
    seen_ips: set[str] = set(self_ips)
    seen_names: set[str] = set(self_names)

    # 1. Live Tailscale peers (authoritative online state)
    ts_peers = ts_data.get("Peer") if isinstance(ts_data.get("Peer"), dict) else {}
    for pinfo in ts_peers.values():
        if not isinstance(pinfo, dict):
            continue
        hname = str(pinfo.get("HostName") or "").strip()
        if not hname:
            dns = str(pinfo.get("DNSName") or "").strip().rstrip(".")
            hname = dns.split(".")[0] if dns else ""
        if not hname or hname.lower() in seen_names:
            continue
        p_ips = pinfo.get("TailscaleIPs") if isinstance(pinfo.get("TailscaleIPs"), list) else []
        pip = str(p_ips[0]) if p_ips else ""
        if pip and pip in seen_ips:
            continue
        os_name = str(pinfo.get("OS") or "").strip().lower()
        online = bool(pinfo.get("Online")) and backend_state == "Running"
        kind = _classify_device_kind(hname, os_name)
        peers.append({
            "id": _slugify(hname),
            "name": hname,
            "kind": kind,
            "ip": pip,
            "online": online,
            "os": os_name,
            "latency_ms": None,
            "self": False,
            "detail": pip or os_name or "AitherMesh",
        })
        seen_names.add(hname.lower())
        if pip:
            seen_ips.add(pip)

    # 2. Known fleet peers from config (never promoted to online without live proof)
    for kp in known_peers:
        kip = str(kp.get("ip") or "").strip()
        kname = str(kp.get("name") or "").strip()
        kid = str(kp.get("id") or "").strip().lower()
        if not kname:
            continue
        if kname.lower() in seen_names or kid in seen_names or (kip and kip in seen_ips):
            continue
        peers.append({
            "id": _slugify(kp.get("id") or kname),
            "name": kname,
            "kind": kp.get("kind") if kp.get("kind") in VALID_DEVICE_KINDS else _classify_device_kind(kname),
            "ip": kip,
            "online": False,
            "os": str(kp.get("os") or "").lower(),
            "latency_ms": None,
            "self": False,
            "detail": kip or "Fleet peer",
        })
        seen_names.add(kname.lower())
        if kid:
            seen_names.add(kid)
        if kip:
            seen_ips.add(kip)

    # Measure real latency in parallel ONLY for peers already confirmed online
    online_peer_objs = [p for p in peers if p["online"] and p["ip"]]
    if online_peer_objs:
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(online_peer_objs)))
        fut_map = {ex.submit(_probe_peer_latency, p["ip"], force=force): p for p in online_peer_objs}
        try:
            done, _ = concurrent.futures.wait(fut_map.keys(), timeout=max(0.12, PEER_LATENCY_TIMEOUT_S * 3.5))
            for fut in done:
                pobj = fut_map[fut]
                try:
                    pobj["latency_ms"] = fut.result()
                except Exception:
                    pobj["latency_ms"] = None
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

    peers.sort(key=lambda d: (0 if d["online"] else 1, d["name"].lower()))
    devices = [self_device, *peers]

    online_peers_count = sum(1 for p in peers if p["online"])
    connected = bool(backend_state == "Running" and (bool(ts_self_ip) or online_peers_count > 0))
    if connected and online_peers_count > 0:
        peer_word = "peer" if online_peers_count == 1 else "peers"
        mesh_status_label = f"Connected · {online_peers_count} {peer_word} online"
    elif connected:
        mesh_status_label = "Connected · Local node only"
    else:
        mesh_status_label = "Local Only (Mesh Offline)"

    # Mesh root nodes: 3 local anchor capabilities + remote fleet peers
    mesh_nodes: List[Dict[str, Any]] = [
        {
            "id": "local-compute",
            "label": f"Compute ({hostname})",
            "role": "compute",
            "online": True,
            "ip": self_ip,
        },
        {
            "id": "local-models",
            "label": "Models (Local)",
            "role": "models",
            "online": bool(services["awzeal"]["up"] or services["router"]["up"]),
            "ip": "127.0.0.1",
        },
        {
            "id": "local-storage",
            "label": "Storage (Local)",
            "role": "storage",
            "online": True,
            "ip": "127.0.0.1",
        },
    ]
    for p in peers:
        mesh_nodes.append({
            "id": p["id"],
            "label": p["name"],
            "role": _classify_mesh_role(p["name"], p["kind"]),
            "online": bool(p["online"]),
            "ip": p["ip"],
        })

    mesh = {
        "connected": connected,
        "backend_state": backend_state,
        "status_label": mesh_status_label,
        "tailnet": tailnet,
        "online_peers": online_peers_count,
        "total_peers": len(peers),
        "health_note": health_note,
        "nodes": mesh_nodes,
    }
    return devices, mesh


def _compute_active_agents(awsh_info: Dict[str, Any], awdesk_info: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    inflight = int(awsh_info.get("inflight") or 0)
    registered = list(awsh_info.get("registered") or [])
    orchestrator = str(awsh_info.get("orchestrator") or "")
    desk_phase = str(awdesk_info.get("phase") or "")
    desk_activity = str(awdesk_info.get("activity") or "")
    on_stage = int(awdesk_info.get("on_stage") or 0)

    count = 0
    source = "none"
    if awsh_info["service"]["up"]:
        count = max(inflight, len(registered))
        source = "awsh"
    if awdesk_info["service"]["up"]:
        if on_stage > count:
            count = on_stage
            source = "awdesk"
        elif count == 0 and desk_phase.lower() == "active":
            count = 1
            source = "awdesk"

    summary = {
        "count": int(count),
        "inflight": inflight,
        "registered": registered,
        "orchestrator": orchestrator,
        "desk_phase": desk_phase,
        "desk_activity": desk_activity,
        "on_stage": on_stage,
        "source": source,
    }
    return int(count), summary


def _hearth_usage_path(home: Path) -> Path:
    return home / ".config" / "awnix" / "hearth-usage.json"


def _empty_local_usage() -> Dict[str, Any]:
    return {
        "schema": 1,
        "requests_24h": 0,
        "requests_total": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "tokens_total": 0,
        "last_tokens_per_sec": None,
        "last_latency_ms": None,
        "last_model": "",
        "updated_at": None,
        "recent_events": [],
    }


def read_hearth_local_usage(home: Optional[Union[str, Path]] = None) -> Dict[str, Any]:
    """Read local Hearth $0 LLM token/rate usage ledger without failing on missing/corrupt files."""
    resolved_home = Path(home).expanduser() if home is not None else Path.home()
    fpath = _hearth_usage_path(resolved_home)
    base = _empty_local_usage()
    if not fpath.is_file():
        return base
    try:
        with _USAGE_LEDGER_LOCK:
            raw = json.loads(fpath.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return base
    if not isinstance(raw, dict):
        return base
    now_ts = time.time()
    events_raw = raw.get("recent_events") if isinstance(raw.get("recent_events"), list) else []
    recent_events: List[Dict[str, Any]] = []
    req_24h = 0
    for ev in events_raw[-200:]:
        if not isinstance(ev, dict):
            continue
        ts_val = _opt_float(ev.get("ts"))
        if ts_val is None:
            continue
        if (now_ts - ts_val) <= 86400.0:
            req_24h += 1
        norm_ev = dict(ev)
        norm_ev["ts"] = ts_val
        recent_events.append(norm_ev)
    pt = max(0, _opt_int(raw.get("prompt_tokens")) or 0)
    ct = max(0, _opt_int(raw.get("completion_tokens")) or 0)
    tt = max(pt + ct, _opt_int(raw.get("tokens_total")) or 0)
    rt = max(0, _opt_int(raw.get("requests_total")) or 0)
    r24 = req_24h if recent_events else max(0, _opt_int(raw.get("requests_24h")) or 0)
    return {
        "schema": 1,
        "requests_24h": r24,
        "requests_total": max(rt, r24),
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "tokens_total": tt,
        "last_tokens_per_sec": _opt_float(raw.get("last_tokens_per_sec")),
        "last_latency_ms": _opt_float(raw.get("last_latency_ms")),
        "last_model": str(raw.get("last_model") or "").strip(),
        "updated_at": _opt_float(raw.get("updated_at")),
        "recent_events": recent_events,
    }


def record_hearth_local_usage(
    *,
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    latency_ms: Optional[float] = None,
    tokens_per_sec: Optional[float] = None,
    home: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Atomically record a local $0 inference event to ~/.config/awnix/hearth-usage.json (mode 0600)."""
    resolved_home = Path(home).expanduser() if home is not None else Path.home()
    fpath = _hearth_usage_path(resolved_home)
    pt = max(0, int(prompt_tokens or 0))
    ct = max(0, int(completion_tokens or 0))
    lat = round(float(latency_ms), 2) if isinstance(latency_ms, (int, float)) and latency_ms >= 0 else None
    tps = round(float(tokens_per_sec), 2) if isinstance(tokens_per_sec, (int, float)) and tokens_per_sec > 0 else None
    if tps is None and ct > 0 and lat is not None and lat > 0:
        tps = round(ct / (lat / 1000.0), 2)
    clean_model = str(model or "local").strip()[:120]
    now_ts = round(time.time(), 2)

    with _USAGE_LEDGER_LOCK:
        cur = read_hearth_local_usage(resolved_home)
        events = list(cur.get("recent_events") or [])
        events.append({
            "ts": now_ts,
            "model": clean_model,
            "prompt_tokens": pt,
            "completion_tokens": ct,
            "latency_ms": lat,
            "tokens_per_sec": tps,
        })
        events = events[-200:]
        req_24h = 0
        for ev in events:
            if not isinstance(ev, dict):
                continue
            ev_ts = _opt_float(ev.get("ts"))
            if ev_ts is not None and (now_ts - ev_ts) <= 86400.0:
                req_24h += 1
        new_doc: Dict[str, Any] = {
            "schema": 1,
            "requests_24h": req_24h,
            "requests_total": int(cur.get("requests_total") or 0) + 1,
            "prompt_tokens": int(cur.get("prompt_tokens") or 0) + pt,
            "completion_tokens": int(cur.get("completion_tokens") or 0) + ct,
            "tokens_total": int(cur.get("tokens_total") or 0) + pt + ct,
            "last_tokens_per_sec": tps if tps is not None else cur.get("last_tokens_per_sec"),
            "last_latency_ms": lat if lat is not None else cur.get("last_latency_ms"),
            "last_model": clean_model or cur.get("last_model") or "",
            "updated_at": now_ts,
            "recent_events": events,
        }
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".hearth-usage.", suffix=".tmp", dir=str(fpath.parent))
        try:
            os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(new_doc, indent=2) + "\n")
            os.replace(tmp, fpath)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    return new_doc


def _read_routing_posture(home: Path) -> Dict[str, Any]:
    """Read active local-vs-cloud routing posture from ~/.aither/backends.json and awsh env."""
    routing_mode = "local_first"
    fusion_preset = "sovereign"
    active_backend_id = "awzeal-local"
    active_model = ""
    env_offline = os.environ.get("AITHER_OFFLINE", "").strip() == "1"

    env_path = home / ".aither" / "awsh-llm-resolved.env"
    if env_path.is_file():
        try:
            for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k == "AITHER_OFFLINE" and v == "1":
                    env_offline = True
                elif k == "AITHER_ROUTING_MODE" and v in VALID_ROUTING_MODES:
                    routing_mode = v
                elif k == "AITHER_FUSION_PRESET" and v:
                    fusion_preset = v
        except Exception:
            pass

    bk_path = home / ".aither" / "backends.json"
    if bk_path.is_file():
        try:
            doc = json.loads(bk_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(doc, dict):
                rm = str(doc.get("routing_mode") or "").strip().lower()
                if rm in VALID_ROUTING_MODES:
                    routing_mode = rm
                fp = str(doc.get("fusion_preset") or "").strip().lower()
                if fp:
                    fusion_preset = fp
                ab = str(doc.get("active_backend_id") or "").strip()
                if ab:
                    active_backend_id = ab
                am = str(doc.get("active_model") or "").strip()
                if am:
                    active_model = am
        except Exception:
            pass

    if env_offline:
        routing_mode = "local_only"

    return {
        "routing_mode": routing_mode,
        "fusion_preset": fusion_preset,
        "active_backend_id": active_backend_id,
        "active_model": active_model,
        "local_only_enforced": bool(routing_mode == "local_only" or env_offline),
    }


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(str(url or "").strip()).hostname or "").strip().lower()
        return host in ("127.0.0.1", "localhost", "::1")
    except Exception:
        return False


def collect_hearth_quota(
    *,
    home: Optional[Union[str, Path]] = None,
    hours: int = 24,
    tenant_id: str = "",
    router_url: Optional[str] = None,
    quota_url: Optional[str] = None,
    force: bool = False,
    awzeal_info: Optional[Dict[str, Any]] = None,
    active_model: str = "",
    prefetched_fusion: Optional[Tuple[bool, int, Any, Optional[float]]] = None,
    prefetched_spend: Optional[Tuple[bool, int, Any, Optional[float]]] = None,
    prefetched_quota: Optional[Tuple[bool, int, Any, Optional[float]]] = None,
) -> Dict[str, Any]:
    """Collect unified $0 Sovereign Local vs. Metered Cloud USD quota and usage telemetry."""
    resolved_home = Path(home).expanduser() if home is not None else Path.home()
    try:
        clamped_hours = max(1, min(720, int(hours)))
    except (TypeError, ValueError):
        clamped_hours = 24
    clean_tenant = re.sub(r"[^a-zA-Z0-9_.:@-]+", "", str(tenant_id or "").strip())[:64]

    env_router = os.environ.get("AITHER_ROUTER_URL", "").strip()
    env_quota = os.environ.get("AITHER_QUOTA_URL", "").strip()
    router_base = (router_url or env_router or "http://127.0.0.1:8150").rstrip("/")
    quota_base = (quota_url or env_quota or "http://127.0.0.1:8139").rstrip("/")

    offline_flag = os.environ.get("AITHER_TEST_OFFLINE") == "1"
    allow_router_http = not offline_flag or bool(router_url) or (bool(env_router) and _is_loopback_url(env_router))
    allow_quota_http = not offline_flag or bool(quota_url) or (bool(env_quota) and _is_loopback_url(env_quota))
    probe_timeout = 0.25 if (router_url or quota_url or env_router or env_quota) else HTTP_PROBE_TIMEOUT_S

    posture = _read_routing_posture(resolved_home)
    ledger = read_hearth_local_usage(resolved_home)

    fusion_res = prefetched_fusion
    spend_res = prefetched_spend
    quota_res = prefetched_quota

    if fusion_res is None or spend_res is None or quota_res is None:
        q_suffix = f"?tenant_id={urllib.parse.quote(clean_tenant)}" if clean_tenant else ""
        ex = concurrent.futures.ThreadPoolExecutor(max_workers=3)
        try:
            fut_f = (
                ex.submit(_http_get_json, f"{router_base}/v1/fusion/usage", timeout=probe_timeout)
                if (fusion_res is None and allow_router_http)
                else None
            )
            fut_s = (
                ex.submit(_http_get_json, f"{router_base}/cloud/spend?hours={clamped_hours}", timeout=probe_timeout)
                if (spend_res is None and allow_router_http)
                else None
            )
            fut_q = (
                ex.submit(_http_get_json, f"{quota_base}/quota/usage{q_suffix}", timeout=probe_timeout)
                if (quota_res is None and allow_quota_http)
                else None
            )
            active_futs = [f for f in (fut_f, fut_s, fut_q) if f is not None]
            if active_futs:
                concurrent.futures.wait(active_futs, timeout=max(0.15, probe_timeout * 2.5))
            if fusion_res is None:
                fusion_res = fut_f.result() if (fut_f is not None and fut_f.done()) else (False, 0, None, None)
            if spend_res is None:
                spend_res = fut_s.result() if (fut_s is not None and fut_s.done()) else (False, 0, None, None)
            if quota_res is None:
                quota_res = fut_q.result() if (fut_q is not None and fut_q.done()) else (False, 0, None, None)
        finally:
            ex.shutdown(wait=False, cancel_futures=True)

    f_up, f_code, f_data, _ = fusion_res
    s_up, s_code, s_data, _ = spend_res
    q_up, q_code, q_data, _ = quota_res

    fusion_ok = bool(f_up and f_code == 200 and isinstance(f_data, dict) and (
        "tier_tokens" in f_data or "runs_24h" in f_data or "spend_usd" in f_data or "spend_24h_usd" in f_data
    ))
    spend_ok = bool(s_up and s_code == 200 and isinstance(s_data, dict) and (
        "total_usd" in s_data or "providers" in s_data
    ))
    quota_ok = bool(q_up and q_code == 200 and isinstance(q_data, dict) and isinstance(q_data.get("resources"), dict))

    awz_metrics = (awzeal_info or {}).get("metrics") if isinstance(awzeal_info, dict) else {}
    if not isinstance(awz_metrics, dict):
        awz_metrics = {}
    awz_pt = max(0, _opt_int(awz_metrics.get("prompt_tokens")) or 0)
    awz_ct = max(0, _opt_int(awz_metrics.get("completion_tokens")) or 0)
    awz_reqs = max(0, _opt_int(awz_metrics.get("requests")) or 0)
    awz_tps = _opt_float(awz_metrics.get("tokens_per_sec"))
    awz_vram = _opt_float(awz_metrics.get("vram_used_mib"))

    f_tiers = f_data.get("tier_tokens") if (fusion_ok and isinstance(f_data.get("tier_tokens"), dict)) else {}
    f_local_tokens = max(0, _opt_int(f_tiers.get("tier0_local")) or 0)
    f_runs_24h = max(0, _opt_int(f_data.get("runs_24h") if f_data.get("runs_24h") is not None else f_data.get("runs")) or 0) if fusion_ok else 0
    f_local_share = _opt_float(f_tiers.get("local_share_pct"))

    local_prompt = int(ledger.get("prompt_tokens") or 0) + awz_pt
    local_completion = int(ledger.get("completion_tokens") or 0) + awz_ct
    local_tokens = int(ledger.get("tokens_total") or 0) + awz_pt + awz_ct + f_local_tokens
    local_reqs = int(ledger.get("requests_24h") or 0) + awz_reqs + f_runs_24h
    local_tps = awz_tps if awz_tps is not None else ledger.get("last_tokens_per_sec")
    resolved_model = str(
        active_model
        or ((awzeal_info or {}).get("active_model") if isinstance(awzeal_info, dict) else "")
        or ledger.get("last_model")
        or posture.get("active_model")
        or ""
    ).strip()

    # Cloud USD telemetry — NEVER fake $0.00 when cloud spend reporting is offline
    cloud_providers: List[Dict[str, Any]] = []
    cloud_reqs: Optional[int] = None
    cloud_tokens: Optional[int] = None
    cloud_spend_usd: Optional[float] = None
    cloud_limit_usd: Optional[float] = _opt_float(f_data.get("daily_cap_usd")) if fusion_ok else None
    cloud_remaining_usd: Optional[float] = _opt_float(f_data.get("daily_remaining_usd")) if fusion_ok else None
    cloud_balance_usd: Optional[float] = None

    if spend_ok:
        raw_provs = s_data.get("providers") if isinstance(s_data.get("providers"), list) else []
        prov_reqs = 0
        prov_toks = 0
        for p in raw_provs:
            if not isinstance(p, dict):
                continue
            p_pt = max(0, _opt_int(p.get("prompt_tokens")) or 0)
            p_ct = max(0, _opt_int(p.get("completion_tokens")) or 0)
            p_req = max(0, _opt_int(p.get("requests")) or 0)
            p_usd = _opt_float(p.get("usd"))
            prov_reqs += p_req
            prov_toks += p_pt + p_ct
            cloud_providers.append({
                "provider": str(p.get("provider") or "cloud").strip(),
                "usd": round(p_usd, 6) if p_usd is not None else 0.0,
                "prompt_tokens": p_pt,
                "completion_tokens": p_ct,
                "requests": p_req,
                "failed": max(0, _opt_int(p.get("failed")) or 0),
                "models": list(p.get("models") or []) if isinstance(p.get("models"), list) else [],
            })
        tot = _opt_float(s_data.get("total_usd"))
        cloud_spend_usd = round(tot, 6) if tot is not None else round(sum(x["usd"] for x in cloud_providers), 6)
        bal = s_data.get("balance")
        if isinstance(bal, dict):
            cloud_balance_usd = _opt_float(bal.get("remaining_usd") if bal.get("remaining_usd") is not None else bal.get("balance_usd"))
        else:
            cloud_balance_usd = _opt_float(bal)
        cloud_reqs = prov_reqs
        cloud_tokens = prov_toks

    if fusion_ok and cloud_spend_usd is None:
        f_usd = _opt_float(f_data.get("spend_24h_usd") if f_data.get("spend_24h_usd") is not None else f_data.get("spend_usd"))
        if f_usd is not None:
            cloud_spend_usd = round(f_usd, 6)
            t1 = max(0, _opt_int(f_tiers.get("tier1_flash")) or 0)
            t2 = max(0, _opt_int(f_tiers.get("tier2_frontier")) or 0)
            cloud_tokens = t1 + t2
            cloud_reqs = f_runs_24h

    if spend_ok or (fusion_ok and cloud_spend_usd is not None):
        cloud_available = True
        cloud_status = "live"
    elif posture["local_only_enforced"]:
        cloud_available = False
        cloud_status = "disabled_local_only"
        cloud_spend_usd = None
    else:
        cloud_available = False
        cloud_status = "offline"
        cloud_spend_usd = None

    if f_local_share is not None:
        local_share_pct: Optional[float] = round(f_local_share, 2)
    elif posture["local_only_enforced"] or (local_tokens > 0 and (cloud_tokens or 0) == 0):
        local_share_pct = 100.0
    else:
        local_share_pct = None

    norm_resources: Dict[str, Dict[str, Any]] = {}
    if quota_ok:
        for rname, rval in (q_data.get("resources") or {}).items():
            if not isinstance(rval, dict):
                continue
            used_v = _opt_float(rval.get("used"))
            limit_v = _opt_float(rval.get("limit"))
            rem_v = _opt_float(rval.get("remaining"))
            if rem_v is None and used_v is not None and limit_v is not None:
                rem_v = max(0.0, round(limit_v - used_v, 4))
            pct_v = _opt_float(rval.get("pct"))
            if pct_v is None and used_v is not None and limit_v and limit_v > 0:
                pct_v = round((used_v / limit_v) * 100.0, 2)
            norm_resources[str(rname)] = {
                "used": used_v,
                "limit": limit_v,
                "remaining": rem_v,
                "pct": pct_v,
            }

    return {
        "schema": "aither.quota.v1",
        "ts": round(time.time(), 2),
        "routing_mode": posture["routing_mode"],
        "fusion_preset": str(f_data.get("preset") or posture["fusion_preset"]) if fusion_ok else posture["fusion_preset"],
        "local_only_enforced": posture["local_only_enforced"],
        "local": {
            "billing": "$0 Sovereign Local",
            "available": True,
            "cost_usd": 0.0,
            "tokens_total": local_tokens,
            "prompt_tokens": local_prompt,
            "completion_tokens": local_completion,
            "requests_24h": local_reqs,
            "tokens_per_sec": local_tps,
            "active_model": resolved_model,
            "vram_used_mib": awz_vram,
            "local_share_pct": local_share_pct,
        },
        "cloud": {
            "billing": "Metered Cloud / BYOK",
            "available": cloud_available,
            "status": cloud_status,
            "status_label": CLOUD_STATUS_LABELS.get(cloud_status, cloud_status.replace("_", " ").title()),
            "window_hours": clamped_hours,
            "spend_usd": cloud_spend_usd,
            "limit_usd": cloud_limit_usd,
            "remaining_usd": cloud_remaining_usd,
            "balance_usd": cloud_balance_usd,
            "requests_24h": cloud_reqs,
            "tokens_total": cloud_tokens,
            "providers": cloud_providers,
        },
        "tenant_quota": {
            "available": quota_ok,
            "status": "live" if quota_ok else "offline",
            "status_label": "Live" if quota_ok else "Offline",
            "tenant_id": str(q_data.get("tenant_id") or clean_tenant or "default") if quota_ok else (clean_tenant or "default"),
            "resources": norm_resources,
        },
    }


_POSTURE_LABELS: Dict[str, str] = {
    "local_only": "Local-Only ($0)",
    "local_first": "Local-First ($0)",
    "hybrid_fusion": "Hybrid Fusion",
    "cloud_primary": "Cloud Primary",
}


def _collect_hearth_telemetry_live(
    resolved_mdir: Optional[Path],
    resolved_home: Path,
    cache_key: Tuple[str, str],
    *,
    force: bool = False,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    token = _read_local_daemon_token(resolved_home)
    scan_dirs = [resolved_mdir] if resolved_mdir is not None else _default_model_dirs(resolved_home)

    env_router = os.environ.get("AITHER_ROUTER_URL", "").strip()
    env_quota = os.environ.get("AITHER_QUOTA_URL", "").strip()
    router_base = (env_router or "http://127.0.0.1:8150").rstrip("/")
    quota_base = (env_quota or "http://127.0.0.1:8139").rstrip("/")
    offline_flag = os.environ.get("AITHER_TEST_OFFLINE") == "1"
    allow_router_http = not offline_flag or (bool(env_router) and _is_loopback_url(env_router))
    allow_quota_http = not offline_flag or (bool(env_quota) and _is_loopback_url(env_quota))

    def _safe_fut(fut: Optional[concurrent.futures.Future[Any]], default: Any) -> Any:
        if fut is None or not fut.done():
            return default
        try:
            return fut.result()
        except Exception:
            return default

    ex = concurrent.futures.ThreadPoolExecutor(max_workers=18)
    try:
        fut_ts = ex.submit(_read_tailscale_status, force=force)
        fut_rmodels = ex.submit(_http_get_json, f"{router_base}/v1/models") if allow_router_http else None
        fut_rhealth = ex.submit(_http_get_json, f"{router_base}/health") if allow_router_http else None
        fut_gw = ex.submit(_probe_gateway)
        fut_a2ui = ex.submit(_probe_a2ui)
        fut_awsh_h = ex.submit(_http_get_json, "http://127.0.0.1:10001/health")
        fut_awsh_a = (
            ex.submit(
                _http_get_json,
                "http://127.0.0.1:10001/agents",
                headers={"X-Aither-Local-Token": token},
            )
            if token
            else None
        )
        fut_awdesk_h = ex.submit(_http_get_json, "http://127.0.0.1:47931/health")
        fut_awdesk_d = ex.submit(_http_get_json, "http://127.0.0.1:47931/decisions")
        fut_awzeal_10k = ex.submit(_http_get_json, "http://127.0.0.1:10000/health")
        fut_awzeal_8124 = ex.submit(_http_get_json, "http://127.0.0.1:8124/health")
        fut_awdive_h = ex.submit(_http_get_json, "http://127.0.0.1:9452/health")
        fut_awdive_s = ex.submit(_http_get_json, "http://127.0.0.1:9452/status")
        fut_gguf = ex.submit(_scan_gguf_dirs, scan_dirs)
        fut_fleet = ex.submit(_load_known_fleet_peers, resolved_home)
        fut_fusion_u = ex.submit(_http_get_json, f"{router_base}/v1/fusion/usage") if allow_router_http else None
        fut_cloud_s = ex.submit(_http_get_json, f"{router_base}/cloud/spend?hours=24") if allow_router_http else None
        fut_quota_u = ex.submit(_http_get_json, f"{quota_base}/quota/usage") if allow_quota_http else None

        all_futs = [
            f
            for f in (
                fut_ts, fut_rmodels, fut_rhealth, fut_gw, fut_a2ui,
                fut_awsh_h, fut_awsh_a, fut_awdesk_h, fut_awdesk_d,
                fut_awzeal_10k, fut_awzeal_8124, fut_awdive_h, fut_awdive_s,
                fut_gguf, fut_fleet, fut_fusion_u, fut_cloud_s, fut_quota_u,
            )
            if f is not None
        ]
        concurrent.futures.wait(all_futs, timeout=max(0.4, TAILSCALE_CMD_TIMEOUT_S * 2.0))

        ts_data = _safe_fut(fut_ts, {"BackendState": "Unavailable", "Self": {}, "Peer": {}, "Health": []})
        router_info = _parse_router(
            _safe_fut(fut_rmodels, (False, 0, None, None)),
            _safe_fut(fut_rhealth, (False, 0, None, None)),
        )
        gw_svc = _safe_fut(
            fut_gw,
            {
                "name": "AitherMCPGateway",
                "port": 8182,
                "url": "http://127.0.0.1:8182",
                "up": False,
                "healthy": False,
                "status_label": "Offline",
                "latency_ms": None,
                "detail": "offline",
            },
        )
        a2ui_svc = _safe_fut(
            fut_a2ui,
            {
                "name": "awnix-a2ui-host",
                "port": 9454,
                "url": "http://127.0.0.1:9454",
                "up": False,
                "healthy": False,
                "status_label": "Offline",
                "latency_ms": None,
                "detail": "offline",
            },
        )
        awsh_info = _parse_awsh(
            _safe_fut(fut_awsh_h, (False, 0, None, None)),
            _safe_fut(fut_awsh_a, None) if fut_awsh_a else None,
        )
        awdesk_info = _parse_awdesk(
            _safe_fut(fut_awdesk_h, (False, 0, None, None)),
            _safe_fut(fut_awdesk_d, (False, 0, None, None)),
        )
        awzeal_info = _parse_awzeal(
            _safe_fut(fut_awzeal_10k, (False, 0, None, None)),
            _safe_fut(fut_awzeal_8124, (False, 0, None, None)),
        )
        awdive_info = _parse_awdive(
            _safe_fut(fut_awdive_h, (False, 0, None, None)),
            _safe_fut(fut_awdive_s, (False, 0, None, None)),
        )
        local_ggufs = _safe_fut(fut_gguf, [])
        known_peers = _safe_fut(fut_fleet, [])
        fusion_res = _safe_fut(fut_fusion_u, (False, 0, None, None))
        spend_res = _safe_fut(fut_cloud_s, (False, 0, None, None))
        quota_res = _safe_fut(fut_quota_u, (False, 0, None, None))
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    services: Dict[str, Dict[str, Any]] = {
        "router": router_info["service"],
        "gateway": gw_svc,
        "a2ui": a2ui_svc,
        "awsh": awsh_info["service"],
        "awdesk": awdesk_info["service"],
        "awzeal": awzeal_info["service"],
        "awdive": awdive_info["service"],
    }

    self_tailnet_hint, self_aliases = _load_self_hints(resolved_home)
    devices, mesh = _build_devices_and_mesh(
        ts_data=ts_data,
        known_peers=known_peers,
        self_tailnet_hint=self_tailnet_hint,
        self_aliases=self_aliases,
        services=services,
        force=force,
    )

    models, active_model, active_tier, router_model_ids = _build_models_inventory(
        router_models_raw=router_info["models_raw"],
        local_ggufs=local_ggufs,
        awzeal_active_model=awzeal_info["active_model"],
        awzeal_active_gguf=awzeal_info["active_gguf"],
        mesh_connected=mesh["connected"],
    )

    active_agents, agent_summary = _compute_active_agents(awsh_info, awdesk_info)
    quota_doc = collect_hearth_quota(
        home=resolved_home,
        hours=24,
        awzeal_info=awzeal_info,
        active_model=active_model,
        prefetched_fusion=fusion_res,
        prefetched_spend=spend_res,
        prefetched_quota=quota_res,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    services_up = sum(1 for s in services.values() if s["up"])
    services_total = len(services)
    if services_up == services_total:
        status_label = "All Systems Operational"
    elif services_up > 0:
        status_label = f"Local Stack Partial ({services_up}/{services_total} live)"
    else:
        status_label = "Local Services Offline"
    routing_mode = str(quota_doc.get("routing_mode") or "local_first")
    posture_label = _POSTURE_LABELS.get(routing_mode, routing_mode.replace("_", " ").title())

    snapshot: Dict[str, Any] = {
        "host": socket.gethostname() or "localhost",
        "ts": round(time.time(), 2),
        "elapsed_ms": elapsed_ms,
        "stale": False,
        "status_label": status_label,
        "posture_label": posture_label,
        "devices": devices,
        "models": models,
        "active_model": active_model,
        "active_tier": active_tier,
        "router_models": router_model_ids,
        "services": services,
        "services_up": services_up,
        "services_total": services_total,
        "drive": awdive_info["drive"],
        "mesh": mesh,
        "decisions_open": int(awdesk_info["decisions_open"]),
        "active_agents": active_agents,
        "agent_summary": agent_summary,
        "quota": quota_doc,
    }

    with _CACHE_LOCK:
        _SNAPSHOT_CACHE[cache_key] = (time.monotonic(), snapshot)

    return snapshot


def _spawn_swr_refresh(
    resolved_mdir: Optional[Path],
    resolved_home: Path,
    cache_key: Tuple[str, str],
) -> None:
    with _CACHE_LOCK:
        if cache_key in _SWR_INFLIGHT:
            return
        _SWR_INFLIGHT.add(cache_key)

    def _run() -> None:
        try:
            _collect_hearth_telemetry_live(resolved_mdir, resolved_home, cache_key, force=False)
        except Exception:
            pass
        finally:
            with _CACHE_LOCK:
                _SWR_INFLIGHT.discard(cache_key)

    threading.Thread(target=_run, name="awnix-hearth-telemetry-swr", daemon=True).start()


def collect_hearth_telemetry(
    models_dir: Optional[Union[str, Path]] = None,
    *,
    force: bool = False,
    ttl: float = DEFAULT_CACHE_TTL_S,
    stale_ttl: float = DEFAULT_STALE_TTL_S,
    allow_stale: bool = False,
    home: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Collect live AitherMesh, model tier, service health, and Hearth telemetry.

    Args:
        models_dir: Optional directory to scan for local `.gguf` weights (isolated
            when explicitly provided; otherwise scans standard Aither/awnix model paths).
        force: Bypass the TTL cache and probe live immediately.
        ttl: Cache lifetime in seconds (default 3.0s).
        stale_ttl: Max age in seconds for stale-while-revalidate serving when
            `allow_stale=True` (default 15.0s).
        allow_stale: When True, serves a recently-expired cached snapshot immediately
            (`stale=True`) while refreshing asynchronously in a background daemon thread.
        home: Optional user home override (defaults to `Path.home()`).

    Returns:
        A deep-copied snapshot dict safe for mutation by callers.
    """
    resolved_home = Path(home).expanduser() if home is not None else Path.home()
    resolved_mdir = Path(models_dir).expanduser() if models_dir is not None else None
    cache_key = (str(resolved_mdir) if resolved_mdir is not None else "", str(resolved_home))

    now = time.monotonic()
    if not force and ttl > 0:
        with _CACHE_LOCK:
            cached = _SNAPSHOT_CACHE.get(cache_key)
            if cached is not None:
                age = now - cached[0]
                if age < ttl:
                    return copy.deepcopy(cached[1])
                if allow_stale and stale_ttl > ttl and age < stale_ttl:
                    stale_copy = copy.deepcopy(cached[1])
                    stale_copy["stale"] = True
                    _spawn_swr_refresh(resolved_mdir, resolved_home, cache_key)
                    return stale_copy

    snapshot = _collect_hearth_telemetry_live(resolved_mdir, resolved_home, cache_key, force=force)
    return copy.deepcopy(snapshot)


def get_overlay_telemetry_summary(
    *,
    force: bool = False,
    ttl: float = DEFAULT_CACHE_TTL_S,
    allow_stale: bool = False,
    home: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Compact telemetry summary tailored for the top-center Living Overlay HUD."""
    snap = collect_hearth_telemetry(force=force, ttl=ttl, allow_stale=allow_stale, home=home)
    active_tier_obj = next((m for m in snap["models"] if m["id"] == snap["active_tier"]), None)
    quota = snap.get("quota") if isinstance(snap.get("quota"), dict) else {}
    q_local = quota.get("local") if isinstance(quota.get("local"), dict) else {}
    q_cloud = quota.get("cloud") if isinstance(quota.get("cloud"), dict) else {}
    return {
        "status_label": snap.get("status_label", "Local Services Offline"),
        "posture_label": snap.get("posture_label", "Local-First ($0)"),
        "stale": bool(snap.get("stale", False)),
        "active_agents": snap["active_agents"],
        "agent_summary": snap["agent_summary"],
        "active_model": snap["active_model"],
        "active_tier": snap["active_tier"],
        "active_tier_label": active_tier_obj["name"] if active_tier_obj else "",
        "active_tier_params": active_tier_obj["params"] if active_tier_obj else "",
        "router_ready": bool(snap["services"]["router"]["up"]),
        "awzeal_ready": bool(snap["services"]["awzeal"]["up"]),
        "awdive_ready": bool(snap["services"]["awdive"]["up"]),
        "drive": snap["drive"],
        "decisions_open": snap["decisions_open"],
        "mesh_connected": bool(snap["mesh"]["connected"]),
        "mesh_state": snap["mesh"]["backend_state"],
        "mesh_status_label": snap["mesh"].get("status_label", "Local Only (Mesh Offline)"),
        "online_peers": int(snap["mesh"]["online_peers"]),
        "total_peers": int(snap["mesh"]["total_peers"]),
        "services_up": snap["services_up"],
        "services_total": snap["services_total"],
        "routing_mode": quota.get("routing_mode", "local_first"),
        "local_only_enforced": bool(quota.get("local_only_enforced", False)),
        "local_cost_usd": float(q_local.get("cost_usd", 0.0)),
        "local_tokens": int(q_local.get("tokens_total", 0)),
        "cloud_spend_usd": q_cloud.get("spend_usd"),
        "cloud_quota_status": q_cloud.get("status", "offline"),
        "cloud_status_label": q_cloud.get("status_label", "Offline — Local $0 Active"),
        "quota": quota,
        "ts": snap["ts"],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Live AitherMesh & Hearth telemetry self-check")
    parser.add_argument("--json", action="store_true", help="Emit full JSON telemetry snapshot")
    parser.add_argument("--overlay", action="store_true", help="Emit compact overlay HUD summary JSON")
    parser.add_argument("--models-dir", default=None, help="Override local GGUF models scan directory")
    parser.add_argument("--no-cache", action="store_true", help="Bypass TTL cache")
    args = parser.parse_args(argv)

    if args.overlay:
        payload = get_overlay_telemetry_summary(force=args.no_cache)
    else:
        payload = collect_hearth_telemetry(models_dir=args.models_dir, force=args.no_cache)

    if args.json or args.overlay:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        mesh = payload["mesh"]
        print(
            f"host={payload['host']} elapsed={payload['elapsed_ms']}ms "
            f"services={payload['services_up']}/{payload['services_total']} "
            f"mesh={mesh['backend_state']}({mesh['online_peers']}/{mesh['total_peers']}) "
            f"active_model={payload['active_model'] or 'none'} "
            f"decisions={payload['decisions_open']} agents={payload['active_agents']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
