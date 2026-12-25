"""Portable AitherMesh peer & host configuration loader for desktop/linux.

Resolves optional mesh peers cleanly from environment variables,
``~/.config/awnix/mesh.env``, and ``~/.aither/mesh.json``.

On a fresh external machine where none of those are configured, every getter
returns an empty string or empty list so no unsolicited probes hit hardcoded
private ``100.64.0.x`` addresses.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional


def _parse_env_file(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        if not path.is_file():
            return out
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            key = k.strip()
            val = v.strip().strip('"').strip("'")
            if key and val:
                out[key] = val
    except OSError:
        pass
    return out


def _read_mesh_json(path: Path) -> Dict[str, Any]:
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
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
    file_env = _parse_env_file(h / ".config" / "awnix" / "mesh.env")
    doc = _read_mesh_json(h / ".aither" / "mesh.json")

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

    return {
        "spark_host": spark_host,
        "gpu_host": gpu_host,
        "router_url": router_url,
        "primary_peers": primary_peers,
        "nodes": nodes,
    }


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
