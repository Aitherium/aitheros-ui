"""Targeted pytest suite for AitherStrata Desktop (:9445) tiered storage + TokenGate Ask-a-File."""

from __future__ import annotations

import ast
import http.server
import importlib.machinery
import importlib.util
import json
import socketserver
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = LINUX_DIR / "awnix-strata-server"
LAUNCHER_SCRIPT = LINUX_DIR / "awnix-strata-files"

POSIX_ONLY_MODULES = {"fcntl", "pwd", "grp", "pty", "termios", "tty", "resource", "syslog", "posix"}


def _load_server_module(name: str = "awnix_strata_server_test_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(SERVER_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _http_req(url: str, method: str = "GET", payload: Dict[str, Any] | None = None) -> Tuple[int, str, bytes]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


@pytest.fixture()
def strata_server():
    mod = _load_server_module()
    srv = mod.ThreadingHTTPServer(("127.0.0.1", 0), mod.StrataHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield mod, f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


def _start_mock_server(handler_cls):
    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), handler_cls)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{port}"


def test_pure_cross_platform_stdlib_imports():
    tree = ast.parse(SERVER_SCRIPT.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    forbidden = imported & POSIX_ONLY_MODULES
    assert not forbidden, f"POSIX-only imports found: {forbidden}"


def test_launcher_uses_strata_path_and_hint():
    text = LAUNCHER_SCRIPT.read_text(encoding="utf-8")
    assert "http://127.0.0.1:9445/strata" in text
    assert 'awnix-open-app" "$URL" "strata"' in text


def test_health_and_strata_ui_routes(strata_server):
    _, base = strata_server

    code, ctype, raw = _http_req(f"{base}/health")
    assert code == 200
    assert "application/json" in ctype
    body = json.loads(raw.decode("utf-8"))
    assert body["ok"] is True
    assert body["service"] == "awnix-strata-server"

    for route in ("/", "/strata"):
        code, ctype, raw = _http_req(f"{base}{route}")
        assert code == 200
        assert "text/html" in ctype
        html_text = raw.decode("utf-8")
        assert "#07080B" in html_text
        assert "#0C0E13" in html_text
        assert 'id="tiers-bar"' in html_text
        assert "Hot NVMe" in html_text
        assert "Warm Mesh" in html_text
        assert "Cold MinIO" in html_text
        assert "Archive" in html_text
        assert 'id="tokengate-panel"' in html_text
        assert "/api/strata/tokengate/ask" in html_text


def test_tiers_offline_honest_reporting(strata_server, monkeypatch):
    mod, base = strata_server
    # Point probe exclusively at a closed local port so test is deterministic and fast
    monkeypatch.setattr(mod, "_strata_probe_urls", lambda: ["http://127.0.0.1:1"])
    monkeypatch.setenv("AWNIX_STRATA_PROBE_TIMEOUT", "0.2")

    code, _, raw = _http_req(f"{base}/api/strata/tiers?force=1")
    assert code == 200
    data = json.loads(raw.decode("utf-8"))
    assert data["ok"] is True
    assert data["strata_online"] is False
    assert data["status"] == "local-only"

    tiers = {t["tier"]: t for t in data["tiers"]}
    assert set(tiers.keys()) == {"hot", "warm", "cold", "archive"}

    required_fields = {"tier", "label", "status", "used_bytes", "total_bytes", "object_count", "source"}
    for card in tiers.values():
        assert required_fields.issubset(card.keys())

    assert tiers["hot"]["label"] == "Hot NVMe"
    assert tiers["hot"]["status"] == "local-only"
    assert tiers["hot"]["total_bytes"] > 0
    assert tiers["hot"]["source"] == "local-nvme"

    for remote_key in ("warm", "cold", "archive"):
        assert tiers[remote_key]["status"] == "offline"
        assert tiers[remote_key]["used_bytes"] == 0


def test_tiers_live_strata_probe(strata_server, monkeypatch):
    mod, base = strata_server

    class _MockStrata(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            payload = {
                "tiers": [
                    {"tier": "warm", "status": "online", "used_bytes": 1048576, "total_bytes": 10485760, "object_count": 42, "source": "mesh-cache"},
                    {"tier": "cold", "status": "online", "used_bytes": 52428800, "total_bytes": 524288000, "object_count": 310, "source": "minio:8114"},
                    {"tier": "archive", "status": "online", "used_bytes": 1073741824, "total_bytes": 4294967296, "object_count": 1200, "source": "glacier-vault"},
                ]
            }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    mock_srv, mock_url = _start_mock_server(_MockStrata)
    try:
        monkeypatch.setenv("AITHER_STRATA_URL", mock_url)
        monkeypatch.setenv("AWNIX_STRATA_PROBE_TIMEOUT", "1.0")
        code, _, raw = _http_req(f"{base}/api/strata/tiers?force=1")
        assert code == 200
        data = json.loads(raw.decode("utf-8"))
        assert data["ok"] is True
        assert data["strata_online"] is True
        assert data["strata_url"] == mock_url
        tiers = {t["tier"]: t for t in data["tiers"]}
        assert tiers["hot"]["status"] == "online"
        assert tiers["warm"]["status"] == "online"
        assert tiers["warm"]["object_count"] == 42
        assert tiers["cold"]["object_count"] == 310
        assert tiers["archive"]["object_count"] == 1200
    finally:
        mock_srv.shutdown()
        mock_srv.server_close()


def test_tokengate_path_traversal_rejected(strata_server):
    _, base = strata_server
    for bad_path in ("../../etc/passwd", "/etc/passwd", "../secret.txt", str(Path.home() / ".." / "etc" / "passwd")):
        code, _, raw = _http_req(
            f"{base}/api/strata/tokengate/ask",
            method="POST",
            payload={"path": bad_path, "question": "What is inside?"},
        )
        assert code == 403, f"Expected 403 for {bad_path}, got {code}"
        data = json.loads(raw.decode("utf-8"))
        assert data["ok"] is False


def test_tokengate_offline_fallback_and_32kb_cap(strata_server, tmp_path, monkeypatch):
    _, base = strata_server
    monkeypatch.setenv("AITHER_AGENT_URL", "http://127.0.0.1:1/chat")
    monkeypatch.setenv("AITHER_FUSION_URL", "http://127.0.0.1:1/v1/chat/completions")
    monkeypatch.setenv("AWNIX_TOKENGATE_TIMEOUT", "0.2")

    sample = tmp_path / "telemetry_notes.txt"
    prefix = "alpha line\nAitherStrata tiered storage budget is 32KB\nomega line\n"
    sample.write_text(prefix + ("X" * 40000), encoding="utf-8")

    code, _, raw = _http_req(
        f"{base}/api/strata/tokengate/ask",
        method="POST",
        payload={"path": str(sample), "question": "What is the tiered storage budget?"},
    )
    assert code == 200
    data = json.loads(raw.decode("utf-8"))
    assert data["ok"] is True
    assert data["source"] == "offline-fallback"
    assert data["bytes_read"] == 32768
    assert data["truncated"] is True
    assert "AitherStrata tiered storage budget is 32KB" in data["answer"]
    assert "telemetry_notes.txt" in data["answer"]


def test_tokengate_live_agent_and_fusion(strata_server, tmp_path, monkeypatch):
    _, base = strata_server
    sample = tmp_path / "config.yaml"
    sample.write_text("service: strata\nport: 9445\n", encoding="utf-8")

    class _MockAgent(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(n)
            if self.path == "/chat":
                raw = json.dumps({"reply": "Service strata runs on port 9445."}).encode("utf-8")
            else:
                raw = json.dumps({"choices": [{"message": {"content": "Fusion confirms port 9445."}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    mock_srv, mock_url = _start_mock_server(_MockAgent)
    try:
        # 1. Local :10001/chat agent path
        monkeypatch.setenv("AITHER_AGENT_URL", f"{mock_url}/chat")
        monkeypatch.setenv("AITHER_FUSION_URL", "http://127.0.0.1:1/v1/chat/completions")
        code, _, raw = _http_req(
            f"{base}/api/strata/tokengate/ask",
            method="POST",
            payload={"path": str(sample), "question": "Which port?"},
        )
        assert code == 200
        data = json.loads(raw.decode("utf-8"))
        assert data["ok"] is True
        assert data["source"] == "awsh-agent:10001"
        assert "9445" in data["answer"]

        # 2. Fallback to :8150 Fusion when :10001 is offline
        monkeypatch.setenv("AITHER_AGENT_URL", "http://127.0.0.1:1/chat")
        monkeypatch.setenv("AITHER_FUSION_URL", f"{mock_url}/v1/chat/completions")
        code, _, raw = _http_req(
            f"{base}/api/strata/tokengate/ask",
            method="POST",
            payload={"path": str(sample), "question": "Which port?"},
        )
        assert code == 200
        data = json.loads(raw.decode("utf-8"))
        assert data["ok"] is True
        assert data["source"] == "fusion:8150"
        assert "Fusion confirms port 9445." in data["answer"]
    finally:
        mock_srv.shutdown()
        mock_srv.server_close()
