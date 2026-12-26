"""Tests for GobboNet local-first + ArtCraft + AitherOne MCP & WebMCP integration."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_module(name: str, path: Path):
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_aitherone_mcp_and_webmcp_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_module("awnix_aitherone_server_test", LINUX_DIR / "awnix-aitherone-server")
    monkeypatch.setattr(mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(mod, "DB_PATH", tmp_path / "aitherone.db")
    monkeypatch.setattr(mod, "_CONN", None)

    init_res = mod._handle_aitherone_mcp_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init_res["result"]["serverInfo"]["name"] == "aitherone-local"

    list_res = mod._handle_aitherone_mcp_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tool_names = {t["name"] for t in list_res["result"]["tools"]}
    assert {"one_status", "one_create_doc", "one_get_doc", "one_propose_doc_edit", "one_import_artcraft_asset", "one_drive_artcraft"} <= tool_names

    created = mod._handle_aitherone_mcp_rpc(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "one_create_doc", "arguments": {"project": "test-proj", "title": "Spec", "content_md": "# Hello"}},
        }
    )
    doc = created["result"]["structuredContent"]["doc"]
    assert doc["title"] == "Spec"

    fetched = mod._handle_aitherone_mcp_rpc(
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "one_get_doc", "arguments": {"doc_id": doc["id"]}}}
    )
    assert fetched["result"]["structuredContent"]["doc"]["content_md"] == "# Hello"

    js = mod._render_aitherone_webmcp_js()
    assert "navigator.modelContext" in js
    assert "one_create_doc" in js
    assert "one_ui_get_active_view" in js


def test_gobbonet_local_first_order_and_mcp_routes() -> None:
    gobbo_path = LINUX_DIR / "gobbonet_desktop.py"
    assert gobbo_path.is_file()
    mod = _load_module("gobbonet_desktop_test", gobbo_path)
    backends = mod._default_backends()
    assert backends[0].id == "bonsai-2.5-27b-local"
    assert backends[0].url.startswith("http://127.0.0.1:")
    assert backends[1].id == "aither-agent-brain"
    assert backends[1].mode == "awsh_agent"

    src = gobbo_path.read_text(encoding="utf-8")
    for marker in ('@app.post("/mcp")', '@app.get("/webmcp.js")', "gobbo_drive_artcraft", "gobbo_drive_aitherone", "gobbo_create_illustrated_doc"):
        assert marker in src


def test_artcraft_bridge_mcp_and_webmcp_markers() -> None:
    ac_path = LINUX_DIR / "artcraft_bridge.py"
    assert ac_path.is_file()
    src = ac_path.read_text(encoding="utf-8")
    for marker in (
        '@app.post("/mcp")',
        '@app.get("/webmcp.js")',
        '@app.get("/studio")',
        "artcraft_generate_image",
        "artcraft_send_to_aitherone",
        "navigator.modelContext",
    ):
        assert marker in src
