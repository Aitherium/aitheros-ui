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


def _http_req(url: str, method: str = "GET", payload: Dict[str, Any] | None = None, token: str | None = None) -> Tuple[int, str, bytes]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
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
        # Calm flat dark-neutral simplified UI markers
        assert "#111214" in html_text
        assert "#16181c" in html_text
        assert 'id="tiers-bar"' in html_text
        assert 'id="storage-details"' in html_text
        assert 'id="sel-bar"' in html_text
        assert 'id="btn-inspector"' in html_text
        assert 'id="inspector"' in html_text
        assert 'id="tokengate-panel"' in html_text
        assert "/api/strata/tokengate/ask" in html_text
        # Honest client-side Type Filter (not masquerading as Tier Filter)
        assert 'id="type-pills"' in html_text
        assert "_itemMatchesType" in html_text
        assert "Tier Filter" not in html_text
        assert "_itemMatchesTier" not in html_text
        # Zero :8114 Strata fallback labels or neon gradients
        assert ":8114" not in html_text
        assert "#00E5FF" not in html_text
        assert "#8B5CF6" not in html_text
        assert "radial-gradient" not in html_text


def test_strata_probe_urls_and_no_raw_hyprctl(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AITHER_STRATA_URL", raising=False)
    monkeypatch.delenv("AITHER_STRATA_PEERS", raising=False)
    mod = _load_server_module("awnix_strata_probe_urls_test")
    monkeypatch.delenv("AITHER_STRATA_URL", raising=False)
    monkeypatch.delenv("AWNIX_5090_HOST", raising=False)
    urls_default = mod._strata_probe_urls()
    assert urls_default == ["https://127.0.0.1:8136"]
    assert all("100.64.0." not in u for u in urls_default)
    assert all(":8114" not in u for u in urls_default)
    monkeypatch.setenv("AWNIX_5090_HOST", "198.51.100.2")
    urls = mod._strata_probe_urls()
    assert "https://127.0.0.1:8136" in urls
    assert "https://198.51.100.2:8136" in urls
    assert all("100.64.0." not in u for u in urls)
    assert all(":8114" not in u for u in urls)
    monkeypatch.setenv("AITHER_STRATA_URL", "https://100.64.254.2:8136")
    urls_cfg = mod._strata_probe_urls()
    assert "https://100.64.254.2:8136" in urls_cfg
    assert not hasattr(mod, "_count_local_objects")
    src = SERVER_SCRIPT.read_text(encoding="utf-8")
    assert '"hyprctl"' not in src


def test_tiers_offline_honest_reporting(strata_server, monkeypatch):
    mod, base = strata_server
    monkeypatch.setattr(mod, "_strata_probe_urls", lambda: ["http://127.0.0.1:1"])
    monkeypatch.setenv("AWNIX_STRATA_PROBE_TIMEOUT", "0.2")

    code, _, raw = _http_req(f"{base}/api/strata/tiers?force=1", token=mod.SESSION_TOKEN)
    assert code == 200
    data = json.loads(raw.decode("utf-8"))
    assert data["ok"] is True
    assert data["strata_online"] is False
    assert data["strata_reachable"] is False
    assert data["status"] == "local-only"
    assert data["tiers"] == []
    # Local NVMe is measured separately from remote Strata with zero dotfile object_count lie
    ld = data["local_disk"]
    assert ld["label"] == "Local NVMe"
    assert ld["total_bytes"] > 0
    assert "object_count" not in ld


def test_tiers_live_real_strata_health_and_stats(strata_server, monkeypatch):
    mod, base = strata_server
    seen_paths = []

    class _MockStrata(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            seen_paths.append(self.path)
            if self.path == "/strata/platform/health":
                payload = {
                    "status": "healthy",
                    "service": "AitherStrata",
                    "artifacts": 15,
                    "tiers": {
                        "hot": {
                            "path": "/app/AitherOS/Library/Data/Strata/hot",
                            "disk_total_bytes": 1794151653376,
                            "disk_free_bytes": 66266812416,
                            "disk_used_pct": 96.3,
                            "status": "healthy",
                        },
                        "warm": {
                            "path": "/app/AitherOS/Library/Data/Strata/warm",
                            "disk_total_bytes": 1794151653376,
                            "disk_free_bytes": 66266812416,
                            "disk_used_pct": 96.3,
                            "status": "healthy",
                        },
                        "cold": {"backend": "s3", "status": "connected"},
                        "cache": {
                            "path": "/mnt/strata-bulk/cache",
                            "disk_total_bytes": 4000768323584,
                            "disk_free_bytes": 65356980224,
                            "disk_used_pct": 98.4,
                            "status": "healthy",
                        },
                    },
                }
            elif self.path == "/strata/stats":
                payload = {
                    "hot": {
                        "backend": "local",
                        "path": "/app/AitherOS/Library/Data/Strata/hot",
                        "used_bytes": 30646542607,
                        "max_bytes": 107374182400,
                        "file_count": 68673,
                        "usage_percent": 28.54,
                        "scan_status": "scanning",
                    },
                    "warm": {
                        "backend": "local",
                        "path": "/app/AitherOS/Library/Data/Strata/warm",
                        "used_bytes": 12989138567,
                        "max_bytes": 536870912000,
                        "file_count": 1993142,
                        "usage_percent": 2.42,
                        "scan_status": "scanning",
                    },
                    "cold": {
                        "backend": "s3",
                        "bucket": "aither-strata",
                        "endpoint": "https://aitheros-minio:9000",
                        "circuit_open": False,
                        "status": "active",
                    },
                    "cache": {
                        "backend": "local",
                        "path": "/mnt/strata-bulk/cache",
                        "used_bytes": 373676,
                        "max_bytes": 53687091200,
                        "file_count": 12,
                        "usage_percent": 0.0,
                        "scan_status": "cached",
                    },
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    mock_srv, mock_url = _start_mock_server(_MockStrata)
    try:
        monkeypatch.setattr(mod, "_strata_probe_urls", lambda: [mock_url])
        monkeypatch.setenv("AWNIX_STRATA_PROBE_TIMEOUT", "1.0")
        code, _, raw = _http_req(f"{base}/api/strata/tiers?force=1", token=mod.SESSION_TOKEN)
        assert code == 200
        data = json.loads(raw.decode("utf-8"))
        assert "/api/tiers" not in seen_paths
        assert "/strata/platform/health" in seen_paths
        assert "/strata/stats" in seen_paths
        assert data["ok"] is True
        assert data["strata_online"] is True
        assert data["status"] == "online"
        assert data["artifacts"] == 15
        assert data["disk_health"] == "critical"
        assert data["worst_disk_pct"] == 98.4
        assert set(data["warning_tiers"]) == {"hot", "warm", "cache"}
        assert len(data["shared_volumes"]) == 1
        assert data["shared_volumes"][0]["tiers"] == ["hot", "warm"]

        tiers = {t["tier"]: t for t in data["tiers"]}
        # No archive emitted by backend -> must NOT fabricate an archive row
        assert set(tiers.keys()) == {"hot", "warm", "cache", "cold"}
        assert tiers["hot"]["used_bytes"] == 30646542607
        assert tiers["hot"]["file_count"] == 68673
        assert tiers["hot"]["disk_used_pct"] == 96.3
        assert tiers["hot"]["disk_health"] == "critical"
        assert tiers["warm"]["file_count"] == 1993142
        assert tiers["cache"]["disk_used_pct"] == 98.4
        # Cold S3 missing used_bytes/file_count must NOT lie with 0
        assert tiers["cold"]["used_bytes"] is None
        assert tiers["cold"]["used_h"] == "—"
        assert tiers["cold"]["file_count"] is None
        assert tiers["cold"]["bucket"] == "aither-strata"
        assert tiers["cold"]["status"] == "connected"
    finally:
        mock_srv.shutdown()
        mock_srv.server_close()


def test_tiers_404_and_partial_telemetry_honest_states(strata_server, monkeypatch):
    mod, base = strata_server

    # Case 1: /health returns 200, /strata/* missing/empty -> NEVER report fake 0 B online cards
    class _EmptyStrata(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            if self.path == "/strata/platform/health":
                raw = json.dumps({"status": "healthy"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

    srv1, url1 = _start_mock_server(_EmptyStrata)
    try:
        monkeypatch.setattr(mod, "_strata_probe_urls", lambda: [url1])
        code, _, raw = _http_req(f"{base}/api/strata/tiers?force=1", token=mod.SESSION_TOKEN)
        assert code == 200
        d = json.loads(raw.decode("utf-8"))
        assert d["strata_online"] is False
        assert d["strata_reachable"] is True
        assert d["status"] == "unavailable"
        assert d["tiers"] == []
    finally:
        srv1.shutdown()
        srv1.server_close()

    # Case 2: archive emitted + disk warning (91.5%) + circuit_open degraded + missing quota
    class _ArchiveAndWarnStrata(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            if self.path == "/strata/platform/health":
                payload = {
                    "tiers": {
                        "hot": {"disk_total_bytes": 1000, "disk_free_bytes": 85, "disk_used_pct": 91.5, "status": "healthy"},
                        "archive": {"path": "/mnt/archive", "disk_total_bytes": 2000, "disk_free_bytes": 1000, "disk_used_pct": 50.0, "status": "healthy"},
                    }
                }
            elif self.path == "/strata/stats":
                payload = {
                    "cold": {"backend": "s3", "bucket": "bkt", "used_bytes": 0, "file_count": 0, "circuit_open": True, "status": "active"},
                    "archive": {"backend": "local", "used_bytes": 500, "max_bytes": 1000, "file_count": 7},
                }
            else:
                self.send_response(404)
                self.end_headers()
                return
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv2, url2 = _start_mock_server(_ArchiveAndWarnStrata)
    try:
        monkeypatch.setattr(mod, "_strata_probe_urls", lambda: [url2])
        code, _, raw = _http_req(f"{base}/api/strata/tiers?force=1", token=mod.SESSION_TOKEN)
        assert code == 200
        d = json.loads(raw.decode("utf-8"))
        assert d["strata_online"] is True
        assert d["disk_health"] == "warning"
        assert d["warning_tiers"] == ["hot"]
        tiers = {t["tier"]: t for t in d["tiers"]}
        assert "archive" in tiers
        assert tiers["archive"]["file_count"] == 7
        assert tiers["hot"]["used_bytes"] is None
        assert tiers["hot"]["disk_health"] == "warning"
        # Explicit numeric 0 preserved (not turned into None) and circuit_open -> degraded
        assert tiers["cold"]["used_bytes"] == 0
        assert tiers["cold"]["file_count"] == 0
        assert tiers["cold"]["status"] == "degraded"
        # Missing warm tier is honestly unavailable
        assert tiers["warm"]["status"] == "unavailable"
        assert tiers["warm"]["used_bytes"] is None
    finally:
        srv2.shutdown()
        srv2.server_close()


def test_tokengate_path_traversal_rejected(strata_server):
    mod, base = strata_server
    for bad_path in ("../../etc/passwd", "/etc/passwd", "../secret.txt", str(Path.home() / ".." / "etc" / "passwd")):
        code, _, raw = _http_req(
            f"{base}/api/strata/tokengate/ask",
            method="POST",
            payload={"path": bad_path, "question": "What is inside?"},
            token=mod.SESSION_TOKEN,
        )
        assert code == 403, f"Expected 403 for {bad_path}, got {code}"
        data = json.loads(raw.decode("utf-8"))
        assert data["ok"] is False


def test_tokengate_offline_fallback_and_32kb_cap(strata_server, tmp_path, monkeypatch):
    mod, base = strata_server
    monkeypatch.setenv("AWNIX_STRATA_ROOT", str(tmp_path))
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
        token=mod.SESSION_TOKEN,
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
    mod, base = strata_server
    monkeypatch.setenv("AWNIX_STRATA_ROOT", str(tmp_path))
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
            token=mod.SESSION_TOKEN,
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
            token=mod.SESSION_TOKEN,
        )
        assert code == 200
        data = json.loads(raw.decode("utf-8"))
        assert data["ok"] is True
        assert data["source"] == "fusion:8150"
        assert "Fusion confirms port 9445." in data["answer"]
    finally:
        mock_srv.shutdown()
        mock_srv.server_close()


def test_copy_full_path_discovers_wayland_socket_and_never_lies(tmp_path, monkeypatch):
    """Copy Full Path must resolve live wayland-* socket when WAYLAND_DISPLAY is unset/stale and fail honestly."""
    import os
    import socket as _sock

    if not hasattr(_sock, "AF_UNIX"):
        pytest.skip("AF_UNIX not available")

    mod = _load_server_module("awnix_strata_copy_path_test_mod")
    rt = tmp_path / "run"
    rt.mkdir()
    sock_path = rt / "wayland-1"
    srv = _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM)
    try:
        srv.bind(str(sock_path))
        srv.listen(1)

        monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt))
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        env = mod._strata_gui_env()
        assert env["WAYLAND_DISPLAY"] == "wayland-1"

        # Stale WAYLAND_DISPLAY pointing to nonexistent wayland-0 must also recover to wayland-1
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        env2 = mod._strata_gui_env()
        assert env2["WAYLAND_DISPLAY"] == "wayland-1"

        # Stub wl-copy recording WAYLAND_DISPLAY and stdin payload without blocking
        out_env = tmp_path / "got_env.txt"
        out_data = tmp_path / "got_data.txt"
        stub_dir = tmp_path / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "wl-copy"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            f"open({str(out_env)!r}, 'w').write(os.environ.get('WAYLAND_DISPLAY', ''))\n"
            f"open({str(out_data)!r}, 'wb').write(sys.stdin.buffer.read())\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        monkeypatch.setenv("PATH", f"{stub_dir}:{os.environ.get('PATH', '')}")

        sample = tmp_path / "-leading-dash file.pdf"
        sample.write_text("pdf", encoding="utf-8")
        ok, err = mod._wl_copy_text(str(sample))
        assert ok is True, err
        assert out_env.read_text(encoding="utf-8") == "wayland-1"
        assert out_data.read_text(encoding="utf-8") == str(sample)
    finally:
        srv.close()

    # Without any Wayland socket, _wl_copy_text must fail honestly rather than reporting success
    empty_rt = tmp_path / "empty_run"
    empty_rt.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(empty_rt))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    ok_bad, err_bad = mod._wl_copy_text("/tmp/anything")
    assert ok_bad is False
    assert "Wayland" in err_bad
