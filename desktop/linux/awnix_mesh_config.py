#!/usr/bin/env python3
"""awnix_mesh_config.py — Shared zero-hardcoded-default mesh & tenant config helper.

Reads optional user configuration from:
  - Environment variables (AWNIX_SPARK_HOST, AWNIX_5090_HOST, AITHER_ROUTER_URL,
    AITHER_MESH_PRIMARY_PEERS, AITHER_MESH_PEERS, AITHER_TENANTS_CONFIG, etc.)
  - ~/.aither/mesh.json
  - ~/.aither/fleet_nodes.json
  - ~/.config/awnix/fleet-peers.json
  - ~/.config/awnix/mesh.env
  - ~/.aither/tenants.json (or $AITHER_TENANTS_CONFIG)

Defaults strictly to empty/standalone (zero hardcoded owner IPs, MACs, hostnames,
or customer tenant identifiers).
"""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

DEFAULT_MESH_TARGETS: Tuple[str, ...] = (
    "auto",
    "server",
    "pc",
    "laptop",
    "workstation",
    "phone",
)

DEFAULT_MESH_TARGET_LABELS: Dict[str, str] = {
    "auto": "Auto",
    "server": "Compute Server",
    "pc": "Desktop PC",
    "laptop": "Laptop",
    "workstation": "Workstation",
    "phone": "This Device",
}


def get_local_node_id() -> str:
    env_id = (os.environ.get("AITHER_NODE_ID") or "").strip()
    if env_id:
        return env_id
    try:
        hn = (socket.gethostname() or "").strip()
        if hn:
            return hn
    except OSError:
        pass
    return "local"


def _parse_mesh_env(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k and v:
                out[k] = v
    except OSError:
        pass
    return out


_parse_env_file = _parse_mesh_env


def _read_mesh_json(path: Path) -> Dict[str, Any]:
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _split_csv(val: str) -> List[str]:
    if not val:
        return []
    low = val.strip().lower()
    if low in ("off", "none", "0", "false"):
        return []
    return [part.strip() for part in val.split(",") if part.strip()]


def load_mesh_config(
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, Any]:
    """Return normalized mesh configuration with zero hardcoded private IPs."""
    h = Path(home) if home is not None else Path.home()
    e: Mapping[str, str] = os.environ if env is None else env
    file_env = _parse_mesh_env(h / ".config" / "awnix" / "mesh.env")
    doc = _read_mesh_json(h / ".aither" / "mesh.json")

    cfg: Dict[str, Any] = {
        "peers": [],
        "hosts": {},
        "endpoints": {},
        "env": file_env,
    }

    if isinstance(doc.get("peers"), list):
        cfg["peers"].extend(p for p in doc["peers"] if isinstance(p, dict))
    if isinstance(doc.get("hosts"), dict):
        cfg["hosts"].update(doc["hosts"])
    if isinstance(doc.get("endpoints"), dict):
        cfg["endpoints"].update(doc["endpoints"])
    if isinstance(doc.get("vision_endpoints"), list):
        cfg["vision_endpoints"] = [str(u).strip() for u in doc["vision_endpoints"] if str(u).strip()]
    if isinstance(doc.get("default_send_peer"), str) and doc["default_send_peer"].strip():
        cfg["default_send_peer"] = doc["default_send_peer"].strip()

    for extra_path in (h / ".aither" / "fleet_nodes.json", h / ".config" / "awnix" / "fleet-peers.json"):
        if not extra_path.is_file():
            continue
        try:
            extra_doc = json.loads(extra_path.read_text(encoding="utf-8", errors="replace"))
            rows = extra_doc.get("nodes") if isinstance(extra_doc, dict) else (extra_doc if isinstance(extra_doc, list) else [])
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict):
                        cfg["peers"].append(row)
        except Exception:
            pass

    def _get(env_key: str, json_key: str) -> str:
        val = str(e.get(env_key, "") or "").strip()
        if val:
            return val
        val = str(file_env.get(env_key, "") or "").strip()
        if val:
            return val
        raw = doc.get(json_key, "")
        return str(raw).strip() if raw else ""

    spark_host = _get("AWNIX_SPARK_HOST", "spark_host")
    gpu_host = _get("AWNIX_5090_HOST", "gpu_host")
    router_url = _get("AITHER_ROUTER_URL", "router_url")

    peers_raw = (
        str(e.get("AITHER_MESH_PRIMARY_PEERS", "") or "").strip()
        or str(e.get("AITHER_MESH_PEERS", "") or "").strip()
        or str(file_env.get("AITHER_MESH_PRIMARY_PEERS", "") or "").strip()
        or str(file_env.get("AITHER_MESH_PEERS", "") or "").strip()
    )
    if peers_raw:
        primary_peers = _split_csv(peers_raw)
    else:
        raw_peers = doc.get("primary_peers")
        primary_peers = (
            [str(p).strip() for p in raw_peers if str(p).strip()]
            if isinstance(raw_peers, list)
            else []
        )

    raw_nodes = doc.get("nodes")
    nodes: List[Dict[str, str]] = []
    if isinstance(raw_nodes, list):
        for idx, item in enumerate(raw_nodes):
            if isinstance(item, dict) and item.get("url"):
                nodes.append({
                    "id": str(item.get("id") or f"mesh-peer-{idx + 1}"),
                    "label": str(item.get("label") or item.get("id") or f"Mesh Peer {idx + 1}"),
                    "url": str(item["url"]).strip(),
                })
            elif isinstance(item, str) and item.strip():
                host = item.strip()
                url = host if host.startswith(("http://", "https://")) else f"http://{host}:8362"
                nodes.append({
                    "id": f"mesh-peer-{idx + 1}",
                    "label": f"Mesh Peer ({host})",
                    "url": url,
                })
    if not nodes and primary_peers:
        for idx, host in enumerate(primary_peers):
            url = host if host.startswith(("http://", "https://")) else f"http://{host}:8362"
            nodes.append({
                "id": f"mesh-peer-{idx + 1}",
                "label": f"Mesh Peer ({host})",
                "url": url,
            })

    cfg["spark_host"] = spark_host
    cfg["gpu_host"] = gpu_host
    cfg["router_url"] = router_url
    cfg["primary_peers"] = primary_peers
    cfg["nodes"] = nodes
    return cfg


def get_mesh_env_or_peer(
    env_keys: Sequence[str],
    *,
    role: str = "",
    service: str = "",
    default_port: Optional[int] = None,
    scheme: str = "http",
    path: str = "",
    home: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
) -> List[str]:
    """Return explicit env URLs plus matching user-configured peer URLs (empty by default)."""
    urls: List[str] = []
    e: Mapping[str, str] = os.environ if env is None else env

    def _add(raw_val: str) -> None:
        s = str(raw_val or "").strip()
        if not s:
            return
        if "://" not in s:
            host_part = s.rstrip("/")
            if default_port is not None and ":" not in host_part:
                s = f"{scheme}://{host_part}:{default_port}{path}"
            else:
                s = f"{scheme}://{host_part}{path}"
        else:
            s = s.rstrip("/") + (path if path and not s.rstrip("/").endswith(path) else "")
        if s not in urls:
            urls.append(s)

    cfg = load_mesh_config(home=home, env=e)
    mesh_env = cfg.get("env") or {}

    for k in env_keys:
        val = (str(e.get(k) or "") or str(mesh_env.get(k) or "")).strip()
        if not val:
            continue
        for part in val.split(","):
            _add(part)

    endpoints = cfg.get("endpoints") or {}
    for key in (service, role):
        if key and key in endpoints:
            ep = endpoints[key]
            if isinstance(ep, str):
                _add(ep)
            elif isinstance(ep, list):
                for item in ep:
                    _add(str(item))

    if role == "vision" and isinstance(cfg.get("vision_endpoints"), list):
        for item in cfg["vision_endpoints"]:
            _add(str(item))

    for peer in cfg.get("peers") or []:
        if not isinstance(peer, dict):
            continue
        p_role = str(peer.get("role") or "").strip().lower()
        p_svc = str(peer.get("service") or "").strip().lower()
        if role and p_role != role.lower() and service and p_svc != service.lower():
            continue
        if role and not service and p_role != role.lower():
            continue
        if service and not role and p_svc != service.lower():
            continue
        if peer.get("url"):
            _add(str(peer["url"]))
        elif peer.get("host") or peer.get("ip"):
            host = str(peer.get("host") or peer.get("ip")).strip()
            port = peer.get("port") or default_port
            if port:
                _add(f"{scheme}://{host}:{port}{path}")
            else:
                _add(host)

    return urls


def get_mesh_targets(home: Optional[Path] = None) -> Tuple[str, ...]:
    targets = list(DEFAULT_MESH_TARGETS)
    cfg = load_mesh_config(home=home)
    for peer in cfg.get("peers") or []:
        pid = str(peer.get("id") or peer.get("name") or peer.get("host") or "").strip().lower()
        if pid and pid not in targets:
            targets.append(pid)
    for host_key in (cfg.get("hosts") or {}).keys():
        hk = str(host_key or "").strip().lower()
        if hk and hk not in targets:
            targets.append(hk)
    return tuple(targets)


def load_tenant_profiles(home: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    h = home if home is not None else Path.home()
    env_path = (os.environ.get("AITHER_TENANTS_CONFIG") or "").strip()
    candidates = [Path(env_path).expanduser()] if env_path else []
    candidates.append(h / ".aither" / "tenants.json")
    for p in candidates:
        if not p.is_file():
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                tenants = doc.get("tenants") if isinstance(doc.get("tenants"), dict) else doc
                return {str(k): v for k, v in tenants.items() if isinstance(v, dict)}
        except Exception:
            pass
    return {}


def get_spark_host(home: Optional[Path] = None, env: Optional[Mapping[str, str]] = None) -> str:
    return str(load_mesh_config(home=home, env=env)["spark_host"])


def get_gpu_host(home: Optional[Path] = None, env: Optional[Mapping[str, str]] = None) -> str:
    return str(load_mesh_config(home=home, env=env)["gpu_host"])


def get_primary_peers(home: Optional[Path] = None, env: Optional[Mapping[str, str]] = None) -> List[str]:
    return list(load_mesh_config(home=home, env=env)["primary_peers"])


def get_mesh_nodes(home: Optional[Path] = None, env: Optional[Mapping[str, str]] = None) -> List[Dict[str, str]]:
    return list(load_mesh_config(home=home, env=env)["nodes"])


def get_router_url(home: Optional[Path] = None, env: Optional[Mapping[str, str]] = None) -> str:
    return str(load_mesh_config(home=home, env=env)["router_url"])
