"""Tests for $0 local/mesh embedding endpoint resolution in awnix-resolve-llm-env."""

from __future__ import annotations

import http.server
import json
import os
import subprocess
import threading
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent


def _make_server(health_payload: dict, models_payload: dict | None = None):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health":
                body = json.dumps(health_payload).encode("utf-8")
            elif self.path == "/v1/models" and models_payload is not None:
                body = json.dumps(models_payload).encode("utf-8")
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            pass

    return http.server.HTTPServer(("127.0.0.1", 0), Handler)


def _prepare_script(tmp_path: Path) -> Path:
    dst = tmp_path / "awnix-resolve-llm-env"
    dst.write_bytes((LINUX_DIR / "awnix-resolve-llm-env").read_bytes().replace(b"\r\n", b"\n"))
    dst.chmod(0o755)
    return dst


def test_resolve_llm_env_emits_adk_and_aither_embed_urls_when_live(tmp_path: Path) -> None:
    srv_llm = _make_server(
        {"status": "ok", "model": "aithercore-14b-omni", "vision": True},
        {"data": [{"id": "aithercore-14b-omni"}]},
    )
    srv_emb = _make_server({"status": "healthy", "service": "AitherMicroScheduler"})
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (srv_llm, srv_emb)]
    for t in threads:
        t.start()

    try:
        script = _prepare_script(tmp_path)
        out = tmp_path / "resolved.env"
        env = dict(os.environ)
        env.update({
            "HOME": str(tmp_path),
            "AWNIX_LLM_ENV_OUT": str(out),
            "AWNIX_LOCAL_LLM_PROBE_URL": f"http://127.0.0.1:{srv_llm.server_port}",
            "AWNIX_EMBED_PROBE_URL": f"http://127.0.0.1:{srv_emb.server_port}",
            "AWNIX_SKIP_SYSTEMCTL": "1",
        })
        subprocess.run([str(script)], env=env, check=True)
        txt = out.read_text(encoding="utf-8")
        assert f"ADK_EMBED_URL=http://127.0.0.1:{srv_emb.server_port}/v1" in txt
        assert f"AITHER_EMBEDDINGS_URL=http://127.0.0.1:{srv_emb.server_port}/v1" in txt
        assert "AITHER_EMBED_PROBE_TIMEOUT=2.0" in txt
        assert "AITHER_EMBED_PROBE_CONNECT_TIMEOUT=1.5" in txt
    finally:
        for s in (srv_llm, srv_emb):
            s.shutdown()
            s.server_close()


def test_resolve_llm_env_keeps_fast_fail_budget_when_embed_unreachable(tmp_path: Path) -> None:
    srv_llm = _make_server(
        {"status": "ok", "model": "aithercore-14b-omni"},
        {"data": [{"id": "aithercore-14b-omni"}]},
    )
    t = threading.Thread(target=srv_llm.serve_forever, daemon=True)
    t.start()

    try:
        script = _prepare_script(tmp_path)
        out = tmp_path / "resolved_offline.env"
        env = dict(os.environ)
        env.update({
            "HOME": str(tmp_path),
            "AWNIX_LLM_ENV_OUT": str(out),
            "AWNIX_LOCAL_LLM_PROBE_URL": f"http://127.0.0.1:{srv_llm.server_port}",
            "AWNIX_EMBED_PROBE_URL": "http://127.0.0.1:1",
            "AWNIX_SKIP_SYSTEMCTL": "1",
        })
        subprocess.run([str(script)], env=env, check=True)
        txt = out.read_text(encoding="utf-8")
        assert "ADK_EMBED_URL=" not in txt
        assert "AITHER_EMBEDDINGS_URL=" not in txt
        assert "AITHER_EMBED_PROBE_TIMEOUT=0.6" in txt
    finally:
        srv_llm.shutdown()
        srv_llm.server_close()


def test_resolve_llm_env_local_only_lock_skips_mesh_embed_candidates(tmp_path: Path) -> None:
    src = (LINUX_DIR / "awnix-resolve-llm-env").read_text(encoding="utf-8")
    assert "if not local_only:" in src
    assert "https://aitheros-microscheduler:8150" in src
    assert "ADK_EMBED_URL=" in src
    assert "AITHER_EMBEDDINGS_URL=" in src
    assert "AITHER_MICROSCHEDULER_URL=" in src
