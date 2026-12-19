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
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple, Union

DEFAULT_CACHE_TTL_S = 3.0
HTTP_PROBE_TIMEOUT_S = 0.075
TCP_PROBE_TIMEOUT_S = 0.035
PEER_LATENCY_TIMEOUT_S = 0.035
TAILSCALE_CMD_TIMEOUT_S = 0.25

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


def clear_telemetry_cache() -> None:
    """Clear the in-process TTL cache (primarily for tests or forced refresh)."""
    with _CACHE_LOCK:
        _SNAPSHOT_CACHE.clear()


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
            raw = resp.read().decode("utf-8", errors="ignore")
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
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            raw = resp.read().decode("utf-8", errors="ignore")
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
            body = exc.read().decode("utf-8", errors="ignore")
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


def _read_tailscale_status() -> Dict[str, Any]:
    if not shutil.which("tailscale"):
        return {"_available": False, "BackendState": "Unavailable"}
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
                return data
    except Exception:
        pass
    return {"_available": False, "BackendState": "Unavailable"}


def _classify_device_kind(name: str, os_name: str = "") -> str:
    low = f"{name} {os_name}".lower()
    if "dgx" in low or "spark" in low:
        return "dgx"
    if any(k in low for k in ("ipad", "tablet", "tab-")):
        return "tablet"
    if any(k in low for k in ("android", "ios", "iphone", "pixel", "phone", "mobile")):
        return "phone"
    if any(k in low for k in ("laptop", "book", "media0", "awnix0", "onyx-zero", "onyx zero")):
        return "laptop"
    if any(k in low for k in ("desktop", "wsl", "5090", "pc-win", "pc-wsl", "optiplex", "garg", "workstation")):
        return "desktop"
    return "pc"


def _classify_mesh_role(name: str, kind: str = "") -> str:
    low = name.lower()
    if kind == "dgx" or any(k in low for k in ("dgx", "spark", "model", "zeal", "gale", "apex")):
        return "models"
    if any(k in low for k in ("nas", "storage", "vault", "optiplex", "archive", "backup")):
        return "storage"
    if any(k in low for k in ("5090", "wsl", "pc-win", "compute", "gpu", "render", "worker", "5070", "awnix0")):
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

    # 2. ~/.config/awnix/fleet*.json or peers.json if present
    awnix_cfg = home / ".config" / "awnix"
    for fname in ("fleet.json", "fleet-nodes.json", "peers.json"):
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

    # 3. ~/.config/awnix/mesh.env (e.g. AWNIX_5090_HOST=100.64.0.2)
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
                pretty_map = {
                    "spark": ("dgx-spark", "DGX Spark", "dgx"),
                    "5090": ("desktop-wsl", "RTX 5090", "desktop"),
                    "optiplex": ("optiplex", "OptiPlex", "desktop"),
                    "garg": ("garg-desktop", "Garg Desktop", "desktop"),
                }
                pid, label, kind = pretty_map.get(short, (short, short.replace("_", " ").title(), ""))
                if val not in by_ip:
                    _upsert(pid, label, val, "linux", kind)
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
    dirs: List[Path] = [
        home / ".aither" / "models",
        home / ".local" / "share" / "aither" / "models",
        home / ".local" / "share" / "awnix" / "models",
    ]
    var_home = Path("/var/home")
    if var_home.is_dir():
        try:
            for child in sorted(var_home.iterdir()):
                cand = child / "models"
                if cand.is_dir():
                    dirs.append(cand)
        except OSError:
            pass
    return dirs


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
            detail = f"{svc_name} · standby"
        else:
            detail = svc_name
    return {
        "service": {
            "name": "AitherMicroScheduler",
            "port": 8150,
            "url": "http://127.0.0.1:8150",
            "up": up,
            "healthy": healthy,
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
            "latency_ms": ms_h if ms_h is not None else ms_d,
            "detail": detail,
        },
        "decisions_open": decisions_open,
        "phase": phase,
        "activity": activity,
        "on_stage": on_stage,
    }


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
    if up:
        if isinstance(data, dict):
            st = str(data.get("status") or "").lower()
            healthy = code == 200 and (st in ("ok", "healthy", "ready") or bool(data.get("ok")))
            active_model = str(data.get("model") or "").strip()
            active_gguf = str(data.get("gguf") or "").strip()
            engine = str(data.get("engine") or "awzeal").strip()
            detail = f"{engine} · {active_model}" if active_model else engine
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
            "latency_ms": ms,
            "detail": detail,
        },
        "active_model": active_model,
        "active_gguf": active_gguf,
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


def _probe_peer_latency(ip: str) -> Optional[float]:
    """Quick best-effort TCP connect timing for an already-online Tailnet peer."""
    if not ip:
        return None
    for port in (8001, 22, 8310, 8197):
        ok, ms = _probe_tcp(ip, port, timeout=PEER_LATENCY_TIMEOUT_S)
        if ok:
            return ms
    return None


def _build_devices_and_mesh(
    ts_data: Dict[str, Any],
    known_peers: List[Dict[str, Any]],
    self_tailnet_hint: str,
    self_aliases: set[str],
    services: Dict[str, Dict[str, Any]],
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
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(online_peer_objs))) as ex:
            fut_map = {ex.submit(_probe_peer_latency, p["ip"]): p for p in online_peer_objs}
            for fut, pobj in fut_map.items():
                try:
                    pobj["latency_ms"] = fut.result(timeout=PEER_LATENCY_TIMEOUT_S * 4)
                except Exception:
                    pobj["latency_ms"] = None

    peers.sort(key=lambda d: (0 if d["online"] else 1, d["name"].lower()))
    devices = [self_device, *peers]

    online_peers_count = sum(1 for p in peers if p["online"])
    connected = bool(backend_state == "Running" and (bool(ts_self_ip) or online_peers_count > 0))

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


def collect_hearth_telemetry(
    models_dir: Optional[Union[str, Path]] = None,
    *,
    force: bool = False,
    ttl: float = DEFAULT_CACHE_TTL_S,
    home: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Collect live AitherMesh, model tier, service health, and Hearth telemetry.

    Args:
        models_dir: Optional directory to scan for local `.gguf` weights (isolated
            when explicitly provided; otherwise scans standard Aither/awnix model paths).
        force: Bypass the TTL cache and probe live immediately.
        ttl: Cache lifetime in seconds (default 3.0s).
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
            if cached is not None and (now - cached[0]) < ttl:
                return copy.deepcopy(cached[1])

    t0 = time.perf_counter()
    token = _read_local_daemon_token(resolved_home)
    scan_dirs = [resolved_mdir] if resolved_mdir is not None else _default_model_dirs(resolved_home)

    with concurrent.futures.ThreadPoolExecutor(max_workers=15) as ex:
        fut_ts = ex.submit(_read_tailscale_status)
        fut_rmodels = ex.submit(_http_get_json, "http://127.0.0.1:8150/v1/models")
        fut_rhealth = ex.submit(_http_get_json, "http://127.0.0.1:8150/health")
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

        ts_data = fut_ts.result()
        router_info = _parse_router(fut_rmodels.result(), fut_rhealth.result())
        gw_svc = fut_gw.result()
        a2ui_svc = fut_a2ui.result()
        awsh_info = _parse_awsh(fut_awsh_h.result(), fut_awsh_a.result() if fut_awsh_a else None)
        awdesk_info = _parse_awdesk(fut_awdesk_h.result(), fut_awdesk_d.result())
        awzeal_info = _parse_awzeal(fut_awzeal_10k.result(), fut_awzeal_8124.result())
        awdive_info = _parse_awdive(fut_awdive_h.result(), fut_awdive_s.result())
        local_ggufs = fut_gguf.result()
        known_peers = fut_fleet.result()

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
    )

    models, active_model, active_tier, router_model_ids = _build_models_inventory(
        router_models_raw=router_info["models_raw"],
        local_ggufs=local_ggufs,
        awzeal_active_model=awzeal_info["active_model"],
        awzeal_active_gguf=awzeal_info["active_gguf"],
        mesh_connected=mesh["connected"],
    )

    active_agents, agent_summary = _compute_active_agents(awsh_info, awdesk_info)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    snapshot: Dict[str, Any] = {
        "host": socket.gethostname() or "localhost",
        "ts": round(time.time(), 2),
        "elapsed_ms": elapsed_ms,
        "devices": devices,
        "models": models,
        "active_model": active_model,
        "active_tier": active_tier,
        "router_models": router_model_ids,
        "services": services,
        "services_up": sum(1 for s in services.values() if s["up"]),
        "services_total": len(services),
        "drive": awdive_info["drive"],
        "mesh": mesh,
        "decisions_open": int(awdesk_info["decisions_open"]),
        "active_agents": active_agents,
        "agent_summary": agent_summary,
    }

    with _CACHE_LOCK:
        _SNAPSHOT_CACHE[cache_key] = (time.monotonic(), snapshot)

    return copy.deepcopy(snapshot)


def get_overlay_telemetry_summary(
    *,
    force: bool = False,
    ttl: float = DEFAULT_CACHE_TTL_S,
) -> Dict[str, Any]:
    """Compact telemetry summary tailored for the top-center Living Overlay HUD."""
    snap = collect_hearth_telemetry(force=force, ttl=ttl)
    active_tier_obj = next((m for m in snap["models"] if m["id"] == snap["active_tier"]), None)
    return {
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
        "online_peers": int(snap["mesh"]["online_peers"]),
        "total_peers": int(snap["mesh"]["total_peers"]),
        "services_up": snap["services_up"],
        "services_total": snap["services_total"],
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
