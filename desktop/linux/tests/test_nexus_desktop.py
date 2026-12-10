"""Pytest suite for Native Cross-OS AitherNexus Desktop App (:8225)."""

from __future__ import annotations

import ast
import http.server
import importlib.machinery
import importlib.util
import json
import os
import socketserver
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = LINUX_DIR / "awnix-nexus-server"
LAUNCHER_SCRIPT = LINUX_DIR / "awnix-nexus"
SERVICE_FILE = LINUX_DIR / "aither-nexus.service"
DESKTOP_FILE = LINUX_DIR / "aither-nexus.desktop"

POSIX_ONLY_MODULES = {
    "fcntl",
    "grp",
    "pwd",
    "termios",
    "tty",
    "pty",
    "resource",
    "posix",
    "syslog",
    "crypt",
    "spwd",
    "nis",
    "curses",
}


def _load_server_module(name: str = "awnix_nexus_server_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(SERVER_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _http_call(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, Any]:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{base_url}{path}", data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=5.0) as resp:
        raw = resp.read().decode("utf-8")
        ctype = resp.headers.get("Content-Type", "")
        if "application/json" in ctype:
            return resp.status, ctype, json.loads(raw)
        return resp.status, ctype, raw


@pytest.fixture()
def nexus_server(tmp_path: Path):
    mod = _load_server_module("awnix_nexus_server_local")
    db_file = tmp_path / "nexus.db"
    # Point upstreams to an unreachable list so tests deterministically exercise local SQLite FTS5
    srv = mod.create_server(
        host="127.0.0.1",
        port=0,
        db_path=db_file,
        nexus_upstreams=[],
        retrieval_upstreams=[],
    )
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}", db_file
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)


def test_health_endpoint(nexus_server):
    base, db_file = nexus_server
    status, _, body = _http_call(base, "/health")
    assert status == 200
    assert body["ok"] is True
    assert body["service"] == "AitherNexus-Local"
    assert isinstance(body["port"], int) and body["port"] > 0
    assert body["db"] == str(db_file)
    assert body["fts5"] is True


def test_obsidian_ui_routes(nexus_server):
    base, _ = nexus_server
    for route in ("/", "/nexus"):
        status, ctype, html = _http_call(base, route)
        assert status == 200
        assert "text/html" in ctype
        assert "#07080B" in html
        assert "#0C0E13" in html
        assert "Inter" in html
        assert "JetBrains Mono" in html
        assert "Tiered Memory (L1–L4)" in html
        assert "Semantic Search" in html
        assert "Knowledge Base" in html
        assert "Company Brain" in html
        for badge in ("vector", "fts", "graph", "memory", "local-fts5"):
            assert badge in html


def test_tiers_and_memories_filtering(nexus_server):
    base, _ = nexus_server

    # Initially empty
    status, _, tiers0 = _http_call(base, "/api/nexus/tiers")
    assert status == 200
    assert tiers0["ok"] is True
    assert tiers0["source"] == "local-sqlite"
    assert tiers0["counts"] == {"L1": 0, "L2": 0, "L3": 0, "L4": 0}

    # Ingest across all 4 tiers
    samples = [
        ("Working Note", "Active context scratchpad for sovereign kernel", "L1"),
        ("Episodic Run", "Completed podman quadlet rollout on awnix0", "L2"),
        ("Semantic Spec", "AitherNexus uses SQLite FTS5 with BM25 scoring", "L3"),
        ("Archival Snapshot", "Release v1.0.0 frozen manifest digest", "L4"),
    ]
    for title, content, tier in samples:
        st, _, res = _http_call(
            base,
            "/api/nexus/ingest",
            method="POST",
            payload={"title": title, "content": content, "tier": tier, "tags": [tier.lower()]},
        )
        assert st == 201
        assert res["ok"] is True
        assert res["source"] == "local-sqlite"
        assert res["memory"]["tier"] == tier

    st, _, tiers1 = _http_call(base, "/api/nexus/tiers")
    assert st == 200
    assert tiers1["counts"] == {"L1": 1, "L2": 1, "L3": 1, "L4": 1}
    assert tiers1["total"] == 4

    # Filter by tier=L3
    st, _, l3 = _http_call(base, "/api/nexus/memories?tier=L3")
    assert st == 200
    assert l3["source"] == "local-sqlite"
    assert l3["count"] == 1
    assert l3["memories"][0]["title"] == "Semantic Spec"


def test_ingest_and_search_roundtrip(nexus_server):
    base, _ = nexus_server

    st, _, ing = _http_call(
        base,
        "/api/nexus/ingest",
        method="POST",
        payload={
            "title": "Hadamard Ternary Quantization",
            "content": "AitherZeal PTQ1_0 uses Hadamard rotation and SQLite FTS5 indexing for instant recall.",
            "tier": "L3",
            "collection": "research",
            "tags": ["quantization", "hadamard", "awzeal"],
        },
    )
    assert st == 201
    assert ing["ok"] is True

    st, _, search = _http_call(
        base,
        "/api/nexus/search",
        method="POST",
        payload={"query": "Hadamard quantization"},
    )
    assert st == 200
    assert search["ok"] is True
    assert search["source"] == "local-sqlite"
    assert search["count"] >= 1
    top = search["results"][0]
    assert top["title"] == "Hadamard Ternary Quantization"
    assert top["modality"] == "local-fts5"
    assert top["source"] == "local-sqlite"
    assert isinstance(top["score"], float) and top["score"] > 0


def test_collections_create_list_and_ingest(nexus_server):
    base, _ = nexus_server

    st, _, created = _http_call(
        base,
        "/api/nexus/collections",
        method="POST",
        payload={"name": "runbooks", "description": "Sovereign ops playbooks"},
    )
    assert st == 201
    assert created["ok"] is True
    assert created["collection"]["name"] == "runbooks"

    _http_call(
        base,
        "/api/nexus/ingest",
        method="POST",
        payload={
            "title": "PXE Boot Recovery",
            "content": "Boot awnix0 from DGX Spark UEFI HTTP server.",
            "tier": "L3",
            "collection": "runbooks",
            "kind": "document",
        },
    )

    st, _, cols = _http_call(base, "/api/nexus/collections")
    assert st == 200
    assert cols["ok"] is True
    assert cols["source"] == "local-sqlite"
    by_name = {c["name"]: c for c in cols["collections"]}
    assert "runbooks" in by_name
    assert by_name["runbooks"]["item_count"] == 1


def test_company_brain_tenant_isolation(nexus_server):
    base, _ = nexus_server

    st, _, f1 = _http_call(
        base,
        "/api/nexus/brain",
        method="POST",
        headers={"X-Aither-Workspace": "tnt_alpha"},
        payload={"subject": "AitherNexus", "predicate": "listens_on", "object": "8225"},
    )
    assert st == 201
    assert f1["fact"]["workspace"] == "tnt_alpha"

    st, _, f2 = _http_call(
        base,
        "/api/nexus/brain",
        method="POST",
        headers={"X-Aither-Workspace": "tnt_beta"},
        payload={"subject": "GargBot", "predicate": "deployed_in", "object": "tnt_beta"},
    )
    assert st == 201

    st, _, brain_alpha = _http_call(base, "/api/nexus/brain", headers={"X-Aither-Workspace": "tnt_alpha"})
    assert st == 200
    assert brain_alpha["ok"] is True
    assert brain_alpha["source"] == "local-sqlite"
    assert brain_alpha["workspace"] == "tnt_alpha"
    assert len(brain_alpha["facts"]) == 1
    assert brain_alpha["facts"][0]["subject"] == "AitherNexus"
    assert len(brain_alpha["nodes"]) >= 2
    assert len(brain_alpha["edges"]) >= 1
    assert "tnt_beta" in brain_alpha["tenants"]


def test_fused_search_with_live_upstreams_and_fail_soft(tmp_path: Path):
    """Verify fused search combines live-nexus, live-retrieval, and local-sqlite honestly."""

    class _MockUpstream(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            ln = int(self.headers.get("Content-Length") or "0")
            _ = self.rfile.read(ln)
            if self.path == "/api/nexus/search":
                out = {
                    "results": [
                        {
                            "id": "nx_1",
                            "title": "Live Nexus Graph Hit",
                            "content": "Sovereign mesh graph edge",
                            "score": 0.96,
                            "modality": "graph",
                            "tier": "L3",
                        }
                    ]
                }
            elif self.path == "/api/search":
                out = {
                    "results": [
                        {
                            "id": "ret_1",
                            "title": "Live Retrieval Vector Hit",
                            "content": "Dense vector semantic match",
                            "score": 0.91,
                            "modality": "vector",
                        }
                    ]
                }
            else:
                out = {"results": []}
            raw = json.dumps(out).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    mock_srv = socketserver.TCPServer(("127.0.0.1", 0), _MockUpstream)
    mock_port = mock_srv.server_address[1]
    mock_t = threading.Thread(target=mock_srv.serve_forever, daemon=True)
    mock_t.start()

    mod = _load_server_module("awnix_nexus_server_fused")
    srv = mod.create_server(
        host="127.0.0.1",
        port=0,
        db_path=tmp_path / "fused.db",
        nexus_upstreams=[f"http://127.0.0.1:{mock_port}"],
        retrieval_upstreams=[f"http://127.0.0.1:{mock_port}"],
    )
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        base = f"http://127.0.0.1:{port}"
        _http_call(
            base,
            "/api/nexus/ingest",
            method="POST",
            payload={"title": "Local Sovereign Note", "content": "Sovereign local SQLite FTS5 entry", "tier": "L2"},
        )
        st, _, res = _http_call(
            base,
            "/api/nexus/search",
            method="POST",
            payload={"query": "Sovereign"},
        )
        assert st == 200
        assert res["source"] == "live-nexus"
        assert "live-nexus" in res["sources_used"]
        assert "live-retrieval" in res["sources_used"]
        assert "local-sqlite" in res["sources_used"]
        modalities = {h["modality"] for h in res["results"]}
        assert {"graph", "vector", "local-fts5"}.issubset(modalities)
    finally:
        srv.shutdown()
        srv.server_close()
        mock_srv.shutdown()
        mock_srv.server_close()
        t.join(timeout=2.0)
        mock_t.join(timeout=2.0)


def test_cross_os_zero_posix_imports_and_artifacts():
    src = SERVER_SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(src)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(POSIX_ONLY_MODULES), f"POSIX-only imports found: {imported & POSIX_ONLY_MODULES}"

    assert SERVER_SCRIPT.is_file() and src.startswith("#!/usr/bin/env python3\n")
    assert LAUNCHER_SCRIPT.is_file()

    launcher_txt = LAUNCHER_SCRIPT.read_text(encoding="utf-8")
    assert launcher_txt.startswith("#!/usr/bin/env bash\n")
    assert "aither-nexus.service" in launcher_txt
    assert "awnix-nexus-server" in launcher_txt
    assert "/health" in launcher_txt
    assert "awnix-open-app" in launcher_txt
    assert '"nexus"' in launcher_txt

    service_txt = SERVICE_FILE.read_text(encoding="utf-8")
    assert "ExecStart=%h/.local/bin/awnix-nexus-server" in service_txt
    assert "AITHER_NEXUS_PORT=8225" in service_txt

    desktop_txt = DESKTOP_FILE.read_text(encoding="utf-8")
    assert "Name=AitherNexus" in desktop_txt
    assert "Exec=awnix-nexus" in desktop_txt
