"""Targeted pytest suite for Unified AitherOne Desktop Workspace (:8224)."""

from __future__ import annotations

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
from typing import Any, Dict, List, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = LINUX_DIR / "awnix-aitherone-server"
LAUNCHER_SCRIPT = LINUX_DIR / "awnix-aitherone"
DESKTOP_FILE = LINUX_DIR / "aitherone.desktop"


def _load_server_module(name: str = "awnix_aitherone_server_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(SERVER_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class _MockUpstreamHandler(http.server.BaseHTTPRequestHandler):
    recorded: List[Tuple[str, str, Dict[str, str], Dict[str, Any]]] = []

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send_json(self, obj: Any, status: int = 200) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        self.__class__.recorded.append(("GET", self.path, dict(self.headers), {}))
        if self.path == "/v1/fusion/presets":
            self._send_json({
                "presets": [
                    {"id": "sovereign", "label": "Sovereign $0", "est_cost_per_task_usd": 0.0, "tier0_fast_model": "aitherzeal-35b"},
                    {"id": "balanced", "label": "Balanced", "est_cost_per_task_usd": 0.35, "tier0_fast_model": "aitherzeal-35b"},
                    {"id": "max", "label": "Max", "est_cost_per_task_usd": 1.5, "tier0_fast_model": "aitherzeal-35b"},
                ],
                "benchmarks": {"copilot_fusion_usd_per_task": 4.13},
            })
            return
        if self.path == "/v1/fusion/usage":
            self._send_json({
                "runs": 7,
                "spend_usd": 0.35,
                "saved_vs_copilot_usd": 28.56,
                "ignis_pass_rate": 100.0,
                "tier_tokens": {"tier0_local": 12000, "local_share_pct": 94.5},
            })
            return
        if self.path == "/api/me/workspaces":
            self._send_json({
                "workspaces": [
                    {"id": "ws_aitherium", "name": "Aitherium HQ", "slug": "aitherium"},
                ]
            })
            return
        if self.path.startswith("/api/objects"):
            self._send_json({
                "objects": [
                    {"key": "ws_aitherium/spec.md", "name": "spec.md", "size": 128},
                ]
            })
            return
        self._send_json({"ok": False}, 404)

    def do_POST(self) -> None:
        ln = int(self.headers.get("Content-Length") or "0")
        body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
        self.__class__.recorded.append(("POST", self.path, dict(self.headers), body))
        if self.path == "/v1/fusion/run":
            self._send_json({
                "ok": True,
                "preset": body.get("preset", "sovereign"),
                "neurons_fired": 6,
                "ignis_passed": True,
                "crystallized": True,
                "saved_vs_copilot_usd": 4.13,
                "summary": f"Built via mock Fusion: {body.get('prompt', '')}",
            })
            return
        if self.path == "/chat":
            self._send_json({
                "reply": f"Persistent awsh-agent reply for {body.get('session_id')}: {body.get('message')}",
                "tool_calls": ["recall"],
            })
            return
        if self.path == "/api/studio/generate":
            self._send_json({
                "ok": True,
                "asset_id": "iris_asset_42",
                "url": "https://127.0.0.1:8786/assets/iris_asset_42.png",
                "prompt": body.get("prompt", ""),
            })
            return
        self._send_json({"ok": False}, 404)


class _ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _http_json(url: str, method: str = "GET", payload: Dict[str, Any] | None = None) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


@pytest.fixture()
def aitherone_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _MockUpstreamHandler.recorded = []
    upstream = _ThreadedServer(("127.0.0.1", 0), _MockUpstreamHandler)
    up_port = upstream.server_address[1]
    up_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    up_thread.start()

    # Fake HOME with ~/.aither/daemon-token + Documents sample file
    fake_home = tmp_path / "home"
    (fake_home / ".aither").mkdir(parents=True)
    (fake_home / ".aither" / "daemon-token").write_text("tok_test_daemon_123\n", encoding="utf-8")
    (fake_home / "Documents").mkdir(parents=True)
    (fake_home / "Documents" / "notes.md").write_text("# Sample Note\nHello AitherOne\n", encoding="utf-8")

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("AITHERONE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AITHER_FUSION_BASE", f"http://127.0.0.1:{up_port}")
    monkeypatch.setenv("AWNIX_AGENT_URL", f"http://127.0.0.1:{up_port}/chat")
    monkeypatch.setenv("AITHER_VEIL_URL", f"http://127.0.0.1:{up_port}")
    monkeypatch.setenv("AITHER_STRATA_URL", f"http://127.0.0.1:{up_port}")
    monkeypatch.setenv("AITHER_IRIS_URL", f"http://127.0.0.1:{up_port}")

    mod = _load_server_module(f"aitherone_mod_{up_port}")
    mod.db()

    srv = mod.ThreadedHTTPServer(("127.0.0.1", 0), mod.AitherOneHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        yield f"http://127.0.0.1:{port}", mod, up_port, fake_home
    finally:
        srv.shutdown()
        srv.server_close()
        upstream.shutdown()
        upstream.server_close()


def test_health_and_html_markers(aitherone_env):
    base, _mod, _up_port, _home = aitherone_env
    code, health = _http_json(f"{base}/health")
    assert code == 200
    assert health["ok"] is True
    assert health["version"] == "unified-v2"
    assert ":10000" not in health["agent_url"]

    with urllib.request.urlopen(f"{base}/", timeout=5) as resp:
        assert resp.status == 200
        body = resp.read().decode("utf-8")
    assert 'data-aitherone-desktop="unified-v2"' in body
    assert "#07080B" in body and "#0C0E13" in body
    assert "Build with Fusion" in body
    assert "Company Room" in body
    assert "Aither Chat" in body
    assert "data-tab=\"brain\"" in body
    assert "data-tab=\"roadmap\"" in body
    assert "data-tab=\"canvas\"" in body
    assert "data-tab=\"docs\"" in body
    assert "data-tab=\"sheets\"" in body
    assert "data-tab=\"slides\"" in body


def test_fusion_presets_usage_and_run_proxy(aitherone_env):
    base, _mod, _up_port, _home = aitherone_env

    code, presets = _http_json(f"{base}/api/fusion/presets")
    assert code == 200
    assert presets["ok"] is True
    assert presets["source"] == "live"
    assert [p["id"] for p in presets["presets"]] == ["sovereign", "balanced", "max"]

    code, usage = _http_json(f"{base}/api/fusion/usage")
    assert code == 200
    assert usage["ok"] is True
    assert usage["source"] == "live"
    assert usage["runs"] == 7
    assert usage["saved_vs_copilot_usd"] == 28.56

    code, bad = _http_json(f"{base}/api/fusion/run", method="POST", payload={"preset": "sovereign"})
    assert code == 400
    assert bad["ok"] is False

    code, run = _http_json(
        f"{base}/api/fusion/run",
        method="POST",
        payload={"prompt": "Build unified Roadmap tab", "preset": "Sovereign $0", "roadmap_item_id": "rm_unified_desktop"},
    )
    assert code == 200
    assert run["ok"] is True
    assert run["source"] == "live"
    assert run["preset"] == "sovereign"
    assert run["neurons_fired"] == 6
    assert run["ignis_passed"] is True
    assert run["crystallized"] is True
    assert run["saved_vs_copilot_usd"] == 4.13

    code, rm = _http_json(f"{base}/api/one/roadmap?project=aitherium")
    assert code == 200
    assert len(rm["runs"]) >= 1
    assert rm["runs"][0]["neurons_fired"] == 6


def test_fusion_graceful_offline_fallback(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, _mod, _up_port, _home = aitherone_env
    # Point to an unused loopback port so Fusion proxy hits connection refused
    monkeypatch.setenv("AITHER_FUSION_BASE", "http://127.0.0.1:1")

    code, presets = _http_json(f"{base}/api/fusion/presets")
    assert code == 200
    assert presets["ok"] is True
    assert presets["offline"] is True
    assert presets["source"] == "fallback"
    assert len(presets["presets"]) == 3

    code, usage = _http_json(f"{base}/api/fusion/usage")
    assert code == 200
    assert usage["ok"] is True
    assert usage["offline"] is True

    code, run = _http_json(f"{base}/api/fusion/run", method="POST", payload={"prompt": "Offline test", "preset": "balanced"})
    assert code == 200
    assert run["ok"] is True
    assert run["offline"] is True
    assert run["preset"] == "balanced"
    assert "saved_vs_copilot_usd" in run


def test_persistent_aither_chat_and_no_10000(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, mod, _up_port, _home = aitherone_env

    code, res = _http_json(
        f"{base}/api/chat",
        method="POST",
        payload={"spirit": "aither", "message": "Check status", "session_id": "aitherone-desktop"},
    )
    assert code == 200
    assert res["ok"] is True
    assert "aitherone-desktop" in res["reply"]
    chat_reqs = [r for r in _MockUpstreamHandler.recorded if r[1] == "/chat"]
    assert len(chat_reqs) == 1
    headers_lower = {k.lower(): v for k, v in chat_reqs[0][2].items()}
    assert headers_lower.get("x-aither-local-token") == "tok_test_daemon_123"

    # Guard: even if env tries stateless :10000, resolver forces :10001/chat
    monkeypatch.setenv("AWNIX_AGENT_URL", "http://127.0.0.1:10000/v1/chat/completions")
    assert mod._resolve_agent_url() == "http://127.0.0.1:10001/chat"


def test_canvas_relay_and_office_preserved(aitherone_env):
    base, _mod, _up_port, fake_home = aitherone_env

    code, files = _http_json(f"{base}/api/canvas/files")
    assert code == 200
    assert files["ok"] is True
    assert any(e["name"] == "notes.md" for e in files["entries"])

    code, chs = _http_json(f"{base}/api/relay/channels")
    assert code == 200
    assert any(c["name"] == "#company-room" for c in chs["channels"])

    code, posted = _http_json(f"{base}/api/relay/messages", method="POST", payload={"channel": "#company-room", "body": "Ship AitherOne v2"})
    assert code == 201
    assert posted["ok"] is True

    code, sheet = _http_json(f"{base}/api/one/sheets/sheet_local_kpis")
    assert code == 200
    assert sheet["sheet"]["evaluated"]["C7"] == 12
    assert sheet["sheet"]["evaluated"]["F9"] == "On Track"


def test_portability_and_desktop_mime_types():
    for path in (SERVER_SCRIPT, LAUNCHER_SCRIPT, DESKTOP_FILE):
        text = path.read_text(encoding="utf-8")
        assert "/home/wzns/" not in text, f"Hardcoded /home/wzns/ found in {path.name}"

    desktop_txt = DESKTOP_FILE.read_text(encoding="utf-8")
    for mime in (
        "text/markdown",
        "text/csv",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ):
        assert mime in desktop_txt
    assert "Unified AitherOne Desktop Workspace" in desktop_txt


def test_agents_workspaces_strata_and_artcraft(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, mod, _up_port, fake_home = aitherone_env

    # 1. All Agents roster (9 agents strictly routed to :10001/chat)
    code, ag = _http_json(f"{base}/api/agents")
    assert code == 200
    assert ag["ok"] is True
    names = [a["name"] for a in ag["agents"]]
    for expected in ("Aither", "Demiurge", "Atlas", "Lyra", "Iris", "Vera", "Hera", "Ignis", "Athena"):
        assert expected in names

    # 2. Workspaces (Veil live + local creation + fallback)
    code, ws = _http_json(f"{base}/api/workspaces")
    assert code == 200
    assert ws["ok"] is True
    assert ws["source"] == "veil"
    assert any(w["id"] == "ws_aitherium" for w in ws["workspaces"])
    assert any(w["id"] == "ws_default" for w in ws["workspaces"])

    code, created = _http_json(f"{base}/api/workspaces", method="POST", payload={"name": "Field Ops"})
    assert code == 201
    assert created["workspace"]["id"] == "field-ops"
    assert (fake_home / "AitherOne" / "workspaces" / "field-ops").is_dir()

    # Verify X-Aither-Workspace header is forwarded to Fusion
    req = urllib.request.Request(f"{base}/api/fusion/usage", headers={"X-Aither-Workspace": "ws_aitherium"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200
    usage_reqs = [r for r in _MockUpstreamHandler.recorded if r[1] == "/v1/fusion/usage"]
    assert any({k.lower(): v for k, v in r[2].items()}.get("x-aither-workspace") == "ws_aitherium" for r in usage_reqs)

    # 3. Strata (live + offline local ~/AitherOne/strata fallback + save)
    code, st_live = _http_json(f"{base}/api/strata/objects?workspace=ws_aitherium")
    assert code == 200
    assert st_live["source"] == "live"
    assert st_live["objects"][0]["name"] == "spec.md"

    code, saved = _http_json(
        f"{base}/api/strata/objects",
        method="POST",
        payload={"name": "brief.md", "content": "# Sovereign Brief\n", "workspace": "ws_aitherium"},
    )
    assert code == 201
    assert (fake_home / "AitherOne" / "strata" / "ws-aitherium" / "brief.md").is_file()

    monkeypatch.setenv("AITHER_STRATA_URL", "http://127.0.0.1:1")
    code, st_fb = _http_json(f"{base}/api/strata/objects?workspace=ws_aitherium")
    assert code == 200
    assert st_fb["offline"] is True
    assert any(o["name"] == "brief.md" for o in st_fb["objects"])

    # 4. ArtCraft (consolidated aitheros-iris :8786/api/studio/generate + never :8200 + offline SVG fallback)
    code, art_live = _http_json(
        f"{base}/api/artcraft/generate",
        method="POST",
        payload={"prompt": "Obsidian architecture diagram", "target": "slide", "workspace_id": "ws_aitherium"},
    )
    assert code == 200
    assert art_live["ok"] is True
    assert art_live["source"] == "iris-live"
    assert art_live["asset_id"] == "iris_asset_42"

    # Guard: retired mediaforge:8200 is refused and normalized to :8786
    monkeypatch.setenv("AITHER_IRIS_URL", "http://127.0.0.1:8200")
    assert mod._resolve_iris_url() == "https://127.0.0.1:8786"

    monkeypatch.setenv("AITHER_IRIS_URL", "http://127.0.0.1:1")
    code, art_fb = _http_json(
        f"{base}/api/artcraft/generate",
        method="POST",
        payload={"prompt": "Offline slide visual", "target": "doc", "workspace_id": "ws_aitherium"},
    )
    assert code == 200
    assert art_fb["ok"] is True
    assert art_fb["offline"] is True
    assert "<svg" in art_fb["svg"]
    assert Path(art_fb["path"]).is_file()

