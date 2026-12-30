#!/usr/bin/env python3
"""M1-Hearth Showcase & Telemetry tests (F1.1, F8.1a, F8.2a).

Exercises genuine loopback HTTP servers, isolated temp homes, and real
telemetry/API/UI contracts without touching live system configs or ports.
"""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

LINUX_DIR = Path(__file__).resolve().parent.parent
HEARTH_DESKTOP = LINUX_DIR / "awnix-hearth-desktop"
HEARTH_TELEMETRY = LINUX_DIR / "awnix_hearth_telemetry.py"
HEARTH_WEB_DIR = LINUX_DIR / "hearth-web"


def _load_mod(name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


class _ThreadedStubServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _LoopbackMock:
    """Minimal loopback HTTP stub server for testing real HTTP client/server behavior."""

    def __init__(self, router_fn: Callable[[str, str, Dict[str, Any]], Tuple[int, Dict[str, Any]]]) -> None:
        self.router_fn = router_fn
        self.calls: List[Tuple[str, str, Dict[str, Any]]] = []
        self._srv: Optional[_ThreadedStubServer] = None
        self._thread: Optional[threading.Thread] = None
        self.base_url: str = ""

    def __enter__(self) -> "_LoopbackMock":
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def _dispatch(self, method: str) -> None:
                cl = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(cl).decode("utf-8", errors="ignore") if cl > 0 else ""
                body = json.loads(raw) if raw.strip() else {}
                outer.calls.append((method, self.path, body if isinstance(body, dict) else {}))
                code, payload = outer.router_fn(method, self.path, body if isinstance(body, dict) else {})
                data = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                self._dispatch("GET")

            def do_POST(self) -> None:
                self._dispatch("POST")

        self._srv = _ThreadedStubServer(("127.0.0.1", 0), Handler)
        port = int(self._srv.server_address[1])
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"} if data is not None else {}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="ignore")
        return int(exc.code), json.loads(raw) if raw.strip().startswith("{") else {"raw": raw}


# ---------------------------------------------------------------------------
# F1.1 — SkyDive -> awdive :9452 fallback, honest unavailability & Seed-to-Card
# ---------------------------------------------------------------------------


def test_f1_skydive_fallback_to_live_awdive_and_honest_unavailability(tmp_path: Path, monkeypatch) -> None:
    hd = _load_mod("awnix_hearth_f1_skydive", HEARTH_DESKTOP)
    monkeypatch.setenv("AITHER_OBSCURA_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")

    def awdive_handler(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path in ("/status", "/health"):
            return 200, {"ok": True, "phase": "idle", "mode": "guide", "active": False}
        if method == "POST" and path in ("/guide", "/drive"):
            return 200, {
                "ok": True,
                "accepted": True,
                "grounding_plan": ["Focus window", f"Execute: {body.get('goal', '')}"],
                "text_preview": "Step 1: Open target view",
            }
        return 404, {"ok": False}

    with _LoopbackMock(awdive_handler) as awdive_mock:
        monkeypatch.setenv("AWDIVE_LOCAL_URL", awdive_mock.base_url)
        srv = hd.HearthLocalWebServer(
            web_dir=HEARTH_WEB_DIR,
            port=0,
            state_path=tmp_path / "hearth-seed.json",
            spaces_dir=tmp_path / "hearth-spaces",
            home=tmp_path,
            on_action=lambda _argv: True,
        )
        base = srv.start().rstrip("/")
        try:
            # 1. Status probe (empty task) shows awdive fallback ready
            c_st, r_st = _http_json(f"{base}/api/skydive/run", method="POST", body={"target": "skydive", "task": ""})
            assert c_st == 200
            assert r_st["ok"] is True
            assert r_st["status"] == "awdive_fallback_ready"
            assert r_st["dispatched"] is False
            assert r_st["awdive_reachable"] is True
            assert r_st["obscura_reachable"] is False
            assert set(r_st["capabilities"].keys()) >= {"obscura", "awdive", "skydive_model", "molmoweb2_lora"}

            # 2. Task execution falls back to live awdive :9452 HTTP endpoint
            c_run, r_run = _http_json(
                f"{base}/api/skydive/run",
                method="POST",
                body={"target": "skydive", "task": "open recipes", "mode": "guide"},
            )
            assert c_run == 200
            assert r_run["ok"] is True
            assert r_run["status"] == "dispatched_via_awdive"
            assert r_run["target"] == "awdive"
            assert r_run["requested_target"] == "skydive"
            assert r_run["engine"] == "awdive"
            assert r_run["dispatched"] is True
            assert r_run["fallback_used"] is True
            assert r_run["awdive_reachable"] is True
            assert r_run["result"]["grounding_plan"][0] == "Focus window"
            assert any(m == "POST" and p == "/guide" for m, p, _ in awdive_mock.calls)

            # 3. no_fallback=True when Obscura offline must NOT fall back and must return ok=False
            c_nf, r_nf = _http_json(
                f"{base}/api/skydive/run",
                method="POST",
                body={"target": "skydive", "task": "click submit", "no_fallback": True},
            )
            assert c_nf == 200
            assert r_nf["ok"] is False
            assert r_nf["dispatched"] is False
            assert r_nf["fallback_attempted"] == "none"
            assert r_nf["error"] == "skydive_and_awdive_unavailable"
        finally:
            srv.stop()

    # 4. Both Obscura (:3000) AND awdive (:9452) unreachable -> NEVER silent ok=True standby stub!
    monkeypatch.setenv("AWDIVE_LOCAL_URL", "http://127.0.0.1:1")
    srv_off = hd.HearthLocalWebServer(
        web_dir=HEARTH_WEB_DIR,
        port=0,
        state_path=tmp_path / "hearth-seed-off.json",
        spaces_dir=tmp_path / "hearth-spaces-off",
        home=tmp_path,
        on_action=lambda _argv: True,
    )
    base_off = srv_off.start().rstrip("/")
    try:
        c_off, r_off = _http_json(
            f"{base_off}/api/skydive/run",
            method="POST",
            body={"target": "skydive", "task": "Inspect page", "mode": "drive"},
        )
        assert c_off == 200
        assert r_off["ok"] is False
        assert r_off["status"] == "unavailable"
        assert r_off["dispatched"] is False
        assert r_off["reachable"] is False
        assert r_off["obscura_reachable"] is False
        assert r_off["awdive_reachable"] is False
        assert r_off["fallback_used"] is False
        assert r_off["error"] == "skydive_and_awdive_unavailable"

        # Status probe when both down reports ok=False, status=unavailable
        c_pst, r_pst = _http_json(f"{base_off}/api/skydive/run", method="POST", body={"target": "skydive", "task": ""})
        assert c_pst == 200
        assert r_pst["ok"] is False
        assert r_pst["status"] == "unavailable"
    finally:
        srv_off.stop()


def test_f1_seed_to_card_local_model_selection_usage_ledger_and_no_jargon(tmp_path: Path, monkeypatch) -> None:
    hd = _load_mod("awnix_hearth_f1_seed", HEARTH_DESKTOP)
    tel = _load_mod("awnix_hearth_telemetry", HEARTH_TELEMETRY)
    tel.clear_telemetry_cache()

    def router_handler(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path == "/v1/models":
            return 200, {
                "data": [
                    {"id": "aitherapex-552b", "aither": {"available": True}},
                    {"id": "cloud-gpt-4o", "aither": {"available": True, "billing": "Metered Cloud"}},
                    {"id": "aitherbits-4b", "aither": {"available": True}},
                ]
            }
        if method == "POST" and path == "/v1/chat/completions":
            return 200, {
                "id": "cmpl-test",
                "model": body.get("model"),
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "metrics": [{"label": "Local", "value": "2 open"}],
                            "items": [
                                {"text": "Prep raised beds", "tag": "SOIL", "done": False},
                                {"text": "Water basil seedlings", "tag": "CARE", "done": False},
                            ],
                        })
                    }
                }],
                "usage": {"prompt_tokens": 42, "completion_tokens": 28},
            }
        return 404, {"ok": False}

    with _LoopbackMock(router_handler) as r_mock:
        monkeypatch.setenv("AITHER_ROUTER_URL", r_mock.base_url)
        monkeypatch.setenv("AWZEAL_URL", "http://127.0.0.1:1")
        monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
        srv = hd.HearthLocalWebServer(
            web_dir=HEARTH_WEB_DIR,
            port=0,
            state_path=tmp_path / "hearth-seed.json",
            spaces_dir=tmp_path / "hearth-spaces",
            home=tmp_path,
            on_action=lambda _argv: True,
        )
        base = srv.start().rstrip("/")
        try:
            # 1. Local LLM synthesis selects fast local $0 aitherbits-4b and records usage ledger
            c_g, r_g = _http_json(f"{base}/api/grow", method="POST", body={"prompt": "weekend family board game checklist", "use_llm": True})
            assert c_g == 200
            assert r_g["ok"] is True
            assert r_g["billing"] == "$0 Sovereign Local"
            assert r_g["cost_usd"] == 0.0
            assert r_g["engine"] == "local-llm:aitherbits-4b"
            assert r_g["space"]["billing"] == "$0 Sovereign Local"
            assert r_g["space"]["cost_usd"] == 0.0

            chat_calls = [b for m, p, b in r_mock.calls if m == "POST" and p == "/v1/chat/completions"]
            assert len(chat_calls) == 1
            assert chat_calls[0]["model"] == "aitherbits-4b"

            usage_file = tmp_path / ".config" / "awnix" / "hearth-usage.json"
            assert usage_file.is_file()
            assert (usage_file.stat().st_mode & 0o777) == 0o600
            ledger = tel.read_hearth_local_usage(home=tmp_path)
            assert ledger["prompt_tokens"] == 42
            assert ledger["completion_tokens"] == 28
            assert ledger["tokens_total"] == 70
            assert ledger["requests_24h"] == 1

            # 2. Deterministic structured fallback has POPOUT (no A2UI developer jargon)
            c_fb, r_fb = _http_json(f"{base}/api/grow", method="POST", body={"prompt": "weekend picnic notes", "use_llm": False})
            assert c_fb == 200
            assert r_fb["billing"] == "$0 Sovereign Local"
            assert r_fb["cost_usd"] == 0.0
            tags = [str(it.get("tag") or "") for it in r_fb["space"]["items"]]
            assert "A2UI" not in tags
            assert "POPOUT" in tags

            # 3. Plant starters stamps $0 local metadata
            c_ps, r_ps = _http_json(f"{base}/api/plant-starters", method="POST", body={})
            assert c_ps == 200
            assert r_ps["ok"] is True
            assert r_ps["billing"] == "$0 Sovereign Local"
            assert r_ps["cost_usd"] == 0.0
        finally:
            srv.stop()


# ---------------------------------------------------------------------------
# F8.1a — Unified Local $0 vs Cloud USD Quota & Usage Telemetry
# ---------------------------------------------------------------------------


def test_f8_1a_quota_local_vs_cloud_separation_and_offline_honesty(tmp_path: Path, monkeypatch) -> None:
    tel = _load_mod("awnix_hearth_telemetry_q", HEARTH_TELEMETRY)
    hd = _load_mod("awnix_hearth_desktop_q", HEARTH_DESKTOP)
    tel.clear_telemetry_cache()
    monkeypatch.delenv("AITHER_OFFLINE", raising=False)

    # Seed local usage ledger
    tel.record_hearth_local_usage(model="aitherbits-4b", prompt_tokens=100, completion_tokens=50, latency_ms=500.0, home=tmp_path)

    def router_quota_handler(method: str, path: str, _body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path == "/v1/fusion/usage":
            return 200, {
                "preset": "sovereign",
                "runs_24h": 4,
                "spend_24h_usd": 1.25,
                "daily_cap_usd": 10.0,
                "daily_remaining_usd": 8.75,
                "tier_tokens": {"tier0_local": 2500, "tier1_flash": 400, "tier2_frontier": 100, "local_share_pct": 83.33},
            }
        if method == "GET" and path.startswith("/cloud/spend"):
            return 200, {
                "window_hours": 24,
                "total_usd": 1.25,
                "balance": {"remaining_usd": 18.75},
                "providers": [
                    {"provider": "anthropic", "usd": 1.25, "prompt_tokens": 300, "completion_tokens": 200, "requests": 3, "failed": 0, "models": ["claude-sonnet"]},
                ],
            }
        return 404, {}

    def quota_svc_handler(method: str, path: str, _body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path.startswith("/quota/usage"):
            return 200, {
                "tenant_id": "family-home",
                "resources": {"cloud_requests": {"used": 3, "limit": 100}, "research_jobs": {"used": 1, "limit": 20}},
            }
        return 404, {}

    with _LoopbackMock(router_quota_handler) as r_mock, _LoopbackMock(quota_svc_handler) as q_mock:
        monkeypatch.setenv("AITHER_ROUTER_URL", r_mock.base_url)
        monkeypatch.setenv("AITHER_QUOTA_URL", q_mock.base_url)
        monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")

        srv = hd.HearthLocalWebServer(
            web_dir=HEARTH_WEB_DIR,
            port=0,
            state_path=tmp_path / "hearth-seed.json",
            spaces_dir=tmp_path / "hearth-spaces",
            home=tmp_path,
        )
        base = srv.start().rstrip("/")
        try:
            for ep in ("/api/quota?hours=24&tenant_id=family-home", "/api/usage?hours=24"):
                code, doc = _http_json(f"{base}{ep}")
                assert code == 200
                assert doc["ok"] is True
                assert doc["schema"] == "aither.quota.v1"
                assert doc["local"]["billing"] == "$0 Sovereign Local"
                assert doc["local"]["cost_usd"] == 0.0
                assert doc["local"]["tokens_total"] == 150 + 2500
                assert doc["local"]["requests_24h"] == 1 + 4
                assert doc["local"]["local_share_pct"] == 83.33
                assert doc["cloud"]["billing"] == "Metered Cloud / BYOK"
                assert doc["cloud"]["available"] is True
                assert doc["cloud"]["status"] == "live"
                assert doc["cloud"]["spend_usd"] == 1.25
                assert doc["cloud"]["limit_usd"] == 10.0
                assert doc["cloud"]["remaining_usd"] == 8.75
                assert doc["cloud"]["balance_usd"] == 18.75
                assert len(doc["cloud"]["providers"]) == 1
                assert doc["tenant_quota"]["available"] is True
                assert doc["tenant_quota"]["resources"]["cloud_requests"]["remaining"] == 97.0
                assert doc["tenant_quota"]["resources"]["cloud_requests"]["pct"] == 3.0
        finally:
            srv.stop()

    # Offline honesty: NEVER fake cloud spend as 0.0!
    monkeypatch.setenv("AITHER_ROUTER_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AITHER_QUOTA_URL", "http://127.0.0.1:1")
    off_q = tel.collect_hearth_quota(home=tmp_path, force=True)
    assert off_q["local"]["cost_usd"] == 0.0
    assert off_q["cloud"]["available"] is False
    assert off_q["cloud"]["status"] == "offline"
    assert off_q["cloud"]["spend_usd"] is None

    # Non-quota JSON on :8139 (e.g. AitherCortex) must be rejected cleanly
    with _LoopbackMock(lambda _m, _p, _b: (200, {"service": "AitherCortex", "ok": True})) as bogus_q:
        q_bad = tel.collect_hearth_quota(home=tmp_path, router_url="http://127.0.0.1:1", quota_url=bogus_q.base_url)
        assert q_bad["tenant_quota"]["available"] is False
        assert q_bad["tenant_quota"]["status"] == "offline"

    # local_only routing mode in ~/.aither/backends.json
    (tmp_path / ".aither").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".aither" / "backends.json").write_text(json.dumps({"routing_mode": "local_only"}), encoding="utf-8")
    lo_q = tel.collect_hearth_quota(home=tmp_path, router_url="http://127.0.0.1:1", quota_url="http://127.0.0.1:1")
    assert lo_q["local_only_enforced"] is True
    assert lo_q["cloud"]["status"] == "disabled_local_only"
    assert lo_q["cloud"]["spend_usd"] is None

    # _parse_awzeal extracts optional metrics without inventing zeros when absent
    parsed_empty = tel._parse_awzeal((True, 200, {"ok": True, "status": "ok", "model": "bonsai2-4b"}, 1.5), (False, 0, None, None))
    assert parsed_empty["metrics"]["requests"] == 0
    assert parsed_empty["metrics"]["tokens_per_sec"] is None
    parsed_live = tel._parse_awzeal(
        (True, 200, {"ok": True, "status": "ok", "model": "aithercore-14b", "requests": 9, "tokens_generated": 512, "tok_per_s": 44.2, "vram_used_mib": 4120}, 2.1),
        (False, 0, None, None),
    )
    assert parsed_live["metrics"] == {
        "requests": 9,
        "prompt_tokens": 0,
        "completion_tokens": 512,
        "tokens_per_sec": 44.2,
        "vram_used_mib": 4120.0,
    }

    # Overlay summary includes quota summary fields
    monkeypatch.setattr(tel, "_read_tailscale_status", lambda: {"_available": False, "BackendState": "Unavailable"})
    ov = tel.get_overlay_telemetry_summary(force=True, home=tmp_path)
    assert {"routing_mode", "local_only_enforced", "local_cost_usd", "local_tokens", "cloud_spend_usd", "cloud_quota_status"} <= set(ov.keys())
    assert ov["local_cost_usd"] == 0.0
    assert ov["cloud_spend_usd"] is None


# ---------------------------------------------------------------------------
# F8.2a — Cloudflare Edge Worker Status & Triage Hook
# ---------------------------------------------------------------------------


def test_f8_2a_edge_worker_status_triage_degraded_and_security(tmp_path: Path, monkeypatch) -> None:
    hd = _load_mod("awnix_hearth_desktop_edge", HEARTH_DESKTOP)
    monkeypatch.delenv("AITHER_OFFLINE", raising=False)
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")

    def fairies_handler(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path == "/api/health":
            return 200, {"ok": True, "service": "fairies-space-hpc-cluster", "edition": "FAIRIES-T4"}
        if method == "POST" and path == "/api/search":
            return 200, {"ok": True, "query": body.get("query"), "results": [{"title": "Cluster Spec"}]}
        if method == "POST" and path == "/api/copilot":
            return 200, {"ok": True, "reply": f"Copilot ok: {body.get('message')}"}
        return 404, {"ok": False}

    def swarm10k_handler(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path == "/health":
            return 200, {"ok": True, "service": "awzeal-swarm10k", "colo": "SJC", "wasm_bytes": 16128}
        if method == "POST" and path == "/api/triage":
            items = body.get("items") or []
            return 200, {"ok": True, "colo": "SJC", "isolated_instances": len(items), "results": [{"agent_id": "hearth-0", "decision": "ok"}]}
        return 404, {"ok": False}

    def swarm100k_degraded(_m: str, _p: str, _b: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        return 503, {"ok": False, "error": "edge_overloaded"}

    with (
        _LoopbackMock(fairies_handler) as m_fairies,
        _LoopbackMock(swarm10k_handler) as m_10k,
        _LoopbackMock(swarm100k_degraded) as m_100k,
    ):
        monkeypatch.setenv("AITHER_FAIRIES_EDGE_URL", m_fairies.base_url)
        monkeypatch.setenv("AITHER_SWARM10K_URL", m_10k.base_url)
        monkeypatch.setenv("AITHER_SWARM100K_URL", m_100k.base_url)

        srv = hd.HearthLocalWebServer(
            web_dir=HEARTH_WEB_DIR,
            port=0,
            state_path=tmp_path / "hearth-seed.json",
            spaces_dir=tmp_path / "hearth-spaces",
            home=tmp_path,
        )
        base = srv.start().rstrip("/")
        try:
            # 1. Mixed live + 503 degraded -> overall degraded (NEVER standby)
            c_st, r_st = _http_json(f"{base}/api/edge/status?probe=1")
            assert c_st == 200
            assert r_st["ok"] is True
            assert r_st["status"] == "degraded"
            assert r_st["reachable"] is True
            assert r_st["live_count"] == 2
            by_id = {w["id"]: w for w in r_st["workers"]}
            assert by_id["fairies-space"]["status"] == "live"
            assert by_id["awzeal-swarm10k"]["status"] == "live"
            assert by_id["awzeal-swarm10k"]["colo"] == "SJC"
            assert by_id["awzeal-swarm100k"]["status"] == "degraded"
            assert "standby" not in json.dumps(r_st).lower()

            # Alias /api/fairies/status
            c_fst, r_fst = _http_json(f"{base}/api/fairies/status?probe=1")
            assert c_fst == 200 and r_fst["live_count"] == 2

            # 2. Triage calls work against live swarm10k and fairies-space search/copilot
            c_tr, r_tr = _http_json(
                f"{base}/api/edge/triage",
                method="POST",
                body={"worker": "awzeal-swarm10k", "mode": "triage", "query": "check queue"},
            )
            assert c_tr == 200 and r_tr["ok"] is True and r_tr["result"]["isolated_instances"] == 1

            c_fs, r_fs = _http_json(
                f"{base}/api/fairies/triage",
                method="POST",
                body={"worker": "fairies-space", "mode": "search", "query": "cluster"},
            )
            assert c_fs == 200 and r_fs["ok"] is True and r_fs["result"]["results"][0]["title"] == "Cluster Spec"

            # 3. Degraded 503 worker returns HTTP 502 with ok=False
            c_deg, r_deg = _http_json(
                f"{base}/api/edge/triage",
                method="POST",
                body={"worker": "awzeal-swarm100k", "mode": "triage", "query": "ping"},
            )
            assert c_deg == 502 and r_deg["ok"] is False and r_deg["status"] == "degraded"

            # 4. CSRF cross-origin rejected with 403
            c_csrf, _ = _http_json(
                f"{base}/api/edge/triage",
                method="POST",
                body={"worker": "awzeal-swarm10k"},
                headers={"Origin": "https://evil.example"},
            )
            assert c_csrf == 403
            c_cs2, _ = _http_json(
                f"{base}/api/edge/triage",
                method="POST",
                body={"worker": "awzeal-swarm10k"},
                headers={"Sec-Fetch-Site": "cross-site"},
            )
            assert c_cs2 == 403
        finally:
            srv.stop()

    # 5. SSRF metadata IP blocked & local_only blocks non-loopback edge triage
    c_ssrf, r_ssrf = hd._hearth_edge_triage(
        {"worker": "fairies-space", "mode": "health"},
        home=tmp_path,
        urls={"fairies-space": "http://169.254.169.254/latest/meta-data"},
    )
    assert c_ssrf == 400 and r_ssrf["error"] == "ssrf_metadata_blocked"

    (tmp_path / ".aither").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".aither" / "backends.json").write_text(json.dumps({"routing_mode": "local_only"}), encoding="utf-8")
    c_blk, r_blk = hd._hearth_edge_triage(
        {"worker": "awzeal-swarm10k", "mode": "triage"},
        home=tmp_path,
        urls={"awzeal-swarm10k": "https://swarm10k.agentvs.ai"},
    )
    assert c_blk == 503 and r_blk["status"] == "blocked_local_only"


# ---------------------------------------------------------------------------
# Frontend Contract & Hygiene Audit
# ---------------------------------------------------------------------------


def test_hearth_web_showcase_contracts_and_clean_hygiene() -> None:
    html = (HEARTH_WEB_DIR / "index.html").read_text(encoding="utf-8")
    js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")
    css = (HEARTH_WEB_DIR / "hearth.css").read_text(encoding="utf-8")

    # Required UI elements for F1.1, F8.1a, F8.2a
    for html_id in (
        "skydive-plan-card",
        "pop-quota-summary",
        "pop-edge-badge",
        "mesh-quota-pill",
        "ext-edge-pane",
        "btn-hpc-edge",
    ):
        assert html_id in html, f"Missing #{html_id} in index.html"

    for js_tok in (
        "restorePrivacyCaption",
        "renderSkydivePlanCard",
        "buildQuotaTelemetryCard",
        "quota-telemetry-card",
        "quota-local-col",
        "quota-cloud-col",
        "renderEdgePane",
        "edge-summary-card",
        "edge-triage-result",
        "edge-workers-list",
        "btn-edge-probe",
        "btn-edge-triage",
        "Reporting offline",
    ):
        assert js_tok in js, f"Missing {js_tok!r} in hearth.js"

    for css_tok in (".quota-split-grid", ".skydive-plan-card", ".edge-dot", ".edge-triage-box"):
        assert css_tok in css, f"Missing {css_tok!r} in hearth.css"

    # Zero broken JS calls or Tier 1 jargon / standby stubs
    for bad_js in ("showToast(", "openCardWorkspace(", "removeCard(", 'openBrainDrawer("web")', ":8114", "awfind"):
        assert bad_js not in js, f"Broken/jargon token {bad_js!r} still in hearth.js"
    for bad_html in (":8114", "awfind", "Two-Tier Brain Search", "Standby"):
        assert bad_html not in html, f"Jargon/standby token {bad_html!r} still in index.html"
    assert "standby" not in js.lower(), "Found 'standby' copy in hearth.js"

    # Hygiene audit across all M1-Hearth files
    for p in (HEARTH_DESKTOP, HEARTH_TELEMETRY, HEARTH_WEB_DIR / "index.html", HEARTH_WEB_DIR / "hearth.js", HEARTH_WEB_DIR / "hearth.css", Path(__file__)):
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {p}"
        txt = raw.decode("utf-8")
        assert ("/home/" + "wzns") not in txt, f"Hardcoded home path in {p}"
        assert ("/run/user/" + "1000") not in txt, f"Hardcoded uid runtime path in {p}"
        assert ("Ae" + "ther") not in txt, f"Misspelled brand in {p}"


# ---------------------------------------------------------------------------
# Iteration 2 Regression Tests (All 6 Challenger Findings)
# ---------------------------------------------------------------------------


def test_r2_usage_ledger_malformed_recent_event_ts(tmp_path: Path) -> None:
    tel = _load_mod("awnix_hearth_telemetry_r2_ts", HEARTH_TELEMETRY)
    usage_path = tmp_path / ".config" / "awnix" / "hearth-usage.json"
    usage_path.parent.mkdir(parents=True, exist_ok=True)
    now_ts = round(time.time(), 2)
    usage_path.write_text(
        json.dumps({
            "schema": 1,
            "requests_24h": 2,
            "requests_total": 3,
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "recent_events": [
                {"ts": "not-a-float", "model": "bad-str"},
                {"ts": None, "model": "bad-none"},
                {"ts": True, "model": "bad-bool"},
                "not-a-dict",
                {"ts": now_ts, "model": "valid-prev"},
            ],
        }),
        encoding="utf-8",
    )

    read_doc = tel.read_hearth_local_usage(home=tmp_path)
    assert read_doc["requests_24h"] == 1
    assert len(read_doc["recent_events"]) == 1
    assert read_doc["recent_events"][0]["model"] == "valid-prev"

    rec_doc = tel.record_hearth_local_usage(
        model="aitherbits-4b",
        prompt_tokens=5,
        completion_tokens=7,
        latency_ms=120.0,
        home=tmp_path,
    )
    assert rec_doc["requests_24h"] == 2
    assert rec_doc["requests_total"] == 4
    assert rec_doc["prompt_tokens"] == 15
    assert rec_doc["completion_tokens"] == 12
    assert rec_doc["tokens_total"] == 27
    assert all(isinstance(ev.get("ts"), (int, float)) for ev in rec_doc["recent_events"])


def test_r2_validate_backend_base_url_ssrf_bypasses() -> None:
    hd = _load_mod("awnix_hearth_desktop_r2_ssrf", HEARTH_DESKTOP)
    blocked_urls = [
        "http://169.254.169.254/latest/meta-data",
        "http://[::ffff:169.254.169.254]/latest/meta-data",
        "http://[::ffff:a9fe:a9fe]/latest/meta-data",
        "http://2852039166/latest/meta-data",
        "http://0xa9fea9fe/latest/meta-data",
        "http://0251.0376.0251.0376/latest/meta-data",
        "http://metadata.google.internal./computeMetadata/v1/",
        "http://[fd00:ec2::254]/latest/meta-data",
        "http://[fe80::1]/",
        "http://0.0.0.0:8080/",
        "http://[::]:8080/",
    ]
    for bad_u in blocked_urls:
        ok, err = hd._validate_backend_base_url(bad_u)
        assert ok is False, f"Expected SSRF block for {bad_u!r}"
        assert err == "ssrf_metadata_blocked", f"Unexpected error {err!r} for {bad_u!r}"

    for bad_scheme in ("file:///etc/passwd", "javascript:alert(1)"):
        ok, err = hd._validate_backend_base_url(bad_scheme)
        assert ok is False and err == "invalid_url_scheme"

    for good_u in (
        "",
        "http://127.0.0.1:10000",
        "http://localhost:8150",
        "http://[::1]:80",
        "https://fairies.space",
        "http://100.64.0.1:8000",
    ):
        ok, err = hd._validate_backend_base_url(good_u)
        assert ok is True and err == "", f"Expected allowed for {good_u!r}, got {(ok, err)!r}"


def test_r2_awdive_empty_task_offline_honesty_and_obscura_fallback_consistency(tmp_path: Path, monkeypatch) -> None:
    hd = _load_mod("awnix_hearth_desktop_r2_awdive", HEARTH_DESKTOP)
    monkeypatch.delenv("AITHER_TEST_OFFLINE", raising=False)
    monkeypatch.delenv("AITHER_OFFLINE", raising=False)

    # 1. target="awdive", task="" when awdive is unreachable must report ok=False, status="unavailable"
    monkeypatch.setenv("AWDIVE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AWDIVE_LOCAL_URL", "http://127.0.0.1:1")
    c_off, r_off = hd._hearth_skydive_run({"target": "awdive", "task": ""}, home=tmp_path)
    assert c_off == 200
    assert r_off["ok"] is False
    assert r_off["status"] == "unavailable"
    assert r_off["reachable"] is False
    assert r_off["awdive_reachable"] is False
    assert r_off["dispatched"] is False

    # 2. target="awdive", task="" when awdive is live reports ok=True, status="ready"
    def awdive_handler(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path in ("/status", "/health"):
            return 200, {"ok": True, "phase": "idle"}
        if method == "POST" and path in ("/guide", "/drive"):
            return 200, {"ok": True, "accepted": True, "grounding_plan": ["Fallback step"]}
        return 404, {"ok": False}

    def obscura_nav_fail(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "POST" and path == "/mcp":
            rpc_id = body.get("id")
            if body.get("method") == "initialize":
                return 200, {"jsonrpc": "2.0", "id": rpc_id, "result": {"protocolVersion": "2024-11-05"}}
            return 200, {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": -32000, "message": "nav_failed"}}
        return 404, {"ok": False}

    with _LoopbackMock(awdive_handler) as m_awd, _LoopbackMock(obscura_nav_fail) as m_obs:
        monkeypatch.setenv("AWDIVE_LOCAL_URL", m_awd.base_url)
        monkeypatch.setenv("AWDIVE_URL", m_awd.base_url)
        monkeypatch.setenv("AITHER_OBSCURA_URL", m_obs.base_url)

        c_on, r_on = hd._hearth_skydive_run({"target": "awdive", "task": ""}, home=tmp_path)
        assert c_on == 200
        assert r_on["ok"] is True
        assert r_on["status"] == "ready"
        assert r_on["reachable"] is True
        assert r_on["awdive_reachable"] is True
        assert r_on["dispatched"] is False

        # 3. Obscura reachable (initialize ok) yet navigation fails -> fallback to awdive preserves obscura_reachable == capabilities["obscura"]
        c_fb, r_fb = hd._hearth_skydive_run(
            {"target": "skydive", "task": "open recipes", "url": "http://127.0.0.1:9999"},
            home=tmp_path,
        )
        assert c_fb == 200
        assert r_fb["ok"] is True
        assert r_fb["status"] == "dispatched_via_awdive"
        assert r_fb["fallback_used"] is True
        assert r_fb["capabilities"]["obscura"] is True
        assert r_fb["obscura_reachable"] is True


def test_r2_synthesize_custom_space_non_int_usage(tmp_path: Path, monkeypatch) -> None:
    hd = _load_mod("awnix_hearth_desktop_r2_synth", HEARTH_DESKTOP)
    tel = _load_mod("awnix_hearth_telemetry_r2_synth", HEARTH_TELEMETRY)

    def router_bad_usage(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path == "/v1/models":
            return 200, {"data": [{"id": "aitherbits-4b", "aither": {"available": True}}]}
        if method == "POST" and path == "/v1/chat/completions":
            return 200, {
                "id": "cmpl-bad-usage",
                "model": body.get("model"),
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "metrics": [{"label": "Tasks", "value": "2 open"}],
                            "items": [
                                {"text": "Check pantry stock", "tag": "PREP", "done": False},
                                {"text": "Pack thermos", "tag": "GEAR", "done": False},
                            ],
                        })
                    }
                }],
                "usage": {"prompt_tokens": "bad_int", "completion_tokens": None},
            }
        return 404, {"ok": False}

    with _LoopbackMock(router_bad_usage) as r_mock:
        monkeypatch.setenv("AITHER_ROUTER_URL", r_mock.base_url)
        monkeypatch.setenv("AWZEAL_URL", "http://127.0.0.1:1")
        monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
        res = hd.synthesize_custom_space(
            "weekend hike checklist",
            {"id": "hike", "title": "Weekend Hike", "kind": "lines"},
            allow_llm=True,
            home=tmp_path,
        )
        assert res["engine"] == "local-llm:aitherbits-4b"
        assert res["billing"] == "$0 Sovereign Local"
        assert res["cost_usd"] == 0.0
        assert len(res["items"]) == 2
        assert res["items"][0]["text"] == "Check pantry stock"
        ledger = tel.read_hearth_local_usage(home=tmp_path)
        assert ledger["requests_total"] == 1
        assert ledger["prompt_tokens"] == 0
        assert ledger["completion_tokens"] == 0


def test_r2_hearth_js_popover_drive_toggle_and_guide_readiness_probe() -> None:
    js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")
    assert 'act === "drive" || act === "guide" || act === "toggle"' in js
    assert "isReadyProbe" in js

    node_bin = shutil.which("node")
    if not node_bin:
        return

    probe_js = r"""
const fs = require("fs");
const vm = require("vm");
const jsCode = fs.readFileSync(process.env.HEARTH_JS_PATH, "utf8");

function makeEl(id = "") {
  const classes = new Set();
  const ctx2d = {
    save: () => {}, restore: () => {}, scale: () => {}, clearRect: () => {},
    translate: () => {}, rotate: () => {}, setTransform: () => {},
    beginPath: () => {}, moveTo: () => {}, lineTo: () => {}, bezierCurveTo: () => {},
    arc: () => {}, fill: () => {}, stroke: () => {}, fillRect: () => {},
    drawImage: () => {}, fillText: () => {}, strokeText: () => {},
    createRadialGradient: () => ({ addColorStop: () => {} }),
    createLinearGradient: () => ({ addColorStop: () => {} }),
  };
  return {
    id,
    value: "",
    textContent: "",
    innerHTML: "",
    hidden: false,
    disabled: false,
    style: {},
    dataset: {},
    children: [],
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    setAttribute: () => {},
    getAttribute: () => "",
    addEventListener: () => {},
    querySelector: () => null,
    querySelectorAll: () => [],
    closest: () => null,
    appendChild: (c) => c,
    prepend: (c) => c,
    focus: () => {},
    getContext: () => ctx2d,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 120, height: 40 }),
  };
}

const byId = new Map();
function getEl(id) {
  if (!byId.has(id)) byId.set(id, makeEl(id));
  return byId.get(id);
}
const listeners = {};
byId.set("hearth-canvas", makeEl("hearth-canvas"));

let fetchCalls = [];
let mockHandler = async () => ({ ok: true });

const sandbox = {
  console,
  Math,
  Date,
  Set,
  Map,
  JSON,
  Number,
  String,
  Boolean,
  Array,
  Object,
  Promise,
  setTimeout: (fn, ms) => { if (typeof fn === "function" && Number(ms) <= 200) fn(); return 0; },
  clearTimeout: () => {},
  setInterval: () => 0,
  requestAnimationFrame: () => 0,
  performance: { now: () => 1000 },
  URLSearchParams,
  location: { href: "http://127.0.0.1:47942/", hostname: "127.0.0.1", origin: "http://127.0.0.1:47942", search: "" },
  navigator: {},
  window: null,
  document: {
    hidden: false,
    documentElement: makeEl("html"),
    body: makeEl("body"),
    getElementById: getEl,
    querySelector: (sel) => (sel.startsWith("#") ? getEl(sel.slice(1)) : null),
    querySelectorAll: () => [],
    createElement: (tag) => makeEl(tag),
    addEventListener: (ev, fn) => { listeners[ev] = fn; },
  },
  fetch: async (url, opts = {}) => {
    const body = opts.body ? JSON.parse(opts.body) : null;
    if (url === "/api/drive" || url === "/api/skydive/run") {
      fetchCalls.push({ url, method: opts.method || "GET", body });
    }
    const payload = await mockHandler(url, opts.method || "GET", body);
    return {
      ok: true,
      status: 200,
      json: async () => payload,
    };
  },
};
sandbox.window = sandbox;
sandbox.window.innerWidth = 1280;
sandbox.window.innerHeight = 800;
sandbox.window.devicePixelRatio = 1;
sandbox.window.location = sandbox.location;
sandbox.window.addEventListener = () => {};

// Expose state and dispatchDriveAction for behavioral probe
const patched = jsCode.replace(
  "// Boot\n",
  "window.__test_state = state; window.__test_dispatchDriveAction = dispatchDriveAction; window.__test_setDriveTarget = setDriveTarget;\n  // Boot\n"
);
vm.runInNewContext(patched, sandbox);

(async () => {
  // 1. Popover Guide with driveTarget="skydive" and empty prompt -> readiness probe, NOT unavailable error
  fetchCalls = [];
  sandbox.__test_setDriveTarget("skydive");
  sandbox.__test_state.composerMode = "guide";
  mockHandler = async () => ({
    ok: true,
    status: "awdive_fallback_ready",
    dispatched: false,
    reachable: true,
    awdive_reachable: true,
    obscura_reachable: false,
  });
  await sandbox.__test_dispatchDriveAction("guide");
  if (fetchCalls.length !== 1 || fetchCalls[0].url !== "/api/skydive/run" || fetchCalls[0].body.mode !== "guide" || fetchCalls[0].body.task !== "") {
    throw new Error("Guide probe did not call /api/skydive/run as expected: " + JSON.stringify(fetchCalls));
  }
  if (sandbox.__test_state.driveOptimistic !== null) {
    throw new Error("driveOptimistic was not cleared on readiness probe");
  }
  const toastText1 = getEl("hearth-toast").textContent;
  if (toastText1.includes("unavailable") || !toastText1.includes("ready")) {
    throw new Error("Expected ready toast, got: " + toastText1);
  }

  // 2. Popover Drive ("toggle") with driveTarget="skydive" -> routes to /api/skydive/run (NOT /api/drive)
  fetchCalls = [];
  sandbox.__test_state.composerMode = "drive";
  mockHandler = async () => ({
    ok: true,
    status: "ready",
    dispatched: false,
    reachable: true,
    obscura_reachable: true,
  });
  await sandbox.__test_dispatchDriveAction("toggle");
  if (fetchCalls.length !== 1 || fetchCalls[0].url !== "/api/skydive/run" || fetchCalls[0].body.mode !== "drive") {
    throw new Error("Toggle with skydive target did not route to /api/skydive/run: " + JSON.stringify(fetchCalls));
  }
  if (sandbox.__test_state.driveOptimistic !== null) {
    throw new Error("driveOptimistic was not cleared on drive toggle readiness probe");
  }
  if (!getEl("hearth-toast").textContent.includes("SkyDive ready")) {
    throw new Error("Expected SkyDive ready toast, got: " + getEl("hearth-toast").textContent);
  }

  // 3. driveTarget="awdive" toggle still routes to /api/drive
  fetchCalls = [];
  sandbox.__test_setDriveTarget("awdive");
  mockHandler = async () => ({ ok: true, action: "toggle" });
  await sandbox.__test_dispatchDriveAction("toggle");
  if (fetchCalls.length !== 1 || fetchCalls[0].url !== "/api/drive") {
    throw new Error("awdive toggle did not route to /api/drive: " + JSON.stringify(fetchCalls));
  }
  console.log("JS_R2_BEHAVIOR_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    env = dict(os.environ)
    env["HEARTH_JS_PATH"] = str(HEARTH_WEB_DIR / "hearth.js")
    proc = subprocess.run([node_bin, "-e", probe_js], env=env, capture_output=True, text=True, timeout=15, check=False)
    assert proc.returncode == 0, f"Node behavioral check failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "JS_R2_BEHAVIOR_OK" in proc.stdout


# ---------------------------------------------------------------------------
# F10.1 — Clickability, Handler, Route & Tier-Label Audit Tests
# ---------------------------------------------------------------------------


def test_f10_1_hearth_clickability_routes_and_handlers(tmp_path: Path, monkeypatch) -> None:
    import html.parser
    import re

    hd = _load_mod("awnix_hearth_desktop_f10", HEARTH_DESKTOP)
    cc = _load_mod("awnix_control_center_f10", LINUX_DIR / "awnix-control-center")

    index_html = (HEARTH_WEB_DIR / "index.html").read_text(encoding="utf-8")
    hpc_html = (HEARTH_WEB_DIR / "hpc.html").read_text(encoding="utf-8")
    hearth_js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")
    hpc_js = (HEARTH_WEB_DIR / "hpc.js").read_text(encoding="utf-8")
    desktop_src = HEARTH_DESKTOP.read_text(encoding="utf-8")

    class _DomScanner(html.parser.HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.ids: set[str] = set()
            self.button_ids: set[str] = set()
            self.links: list[str] = []
            self.data_attrs: dict[str, set[str]] = {}

        def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
            amap = {k: (v or "") for k, v in attrs}
            if amap.get("id"):
                self.ids.add(amap["id"])
                if tag == "button":
                    self.button_ids.add(amap["id"])
            if tag == "a" and "href" in amap:
                self.links.append(amap["href"])
            for k, v in amap.items():
                if k.startswith("data-") and v:
                    self.data_attrs.setdefault(k, set()).add(v)

    idx_scan = _DomScanner()
    idx_scan.feed(index_html)
    hpc_scan = _DomScanner()
    hpc_scan.feed(hpc_html)

    # 1. Static HTML <-> JS ID & data-* attribute coverage
    hearth_get_ids = set(re.findall(r'document\.getElementById\(\s*["\']([A-Za-z0-9_-]+)["\']\s*\)', hearth_js))
    dyn_js_ids = set(re.findall(r'id=["\']([A-Za-z0-9_-]+)["\']', hearth_js))
    missing_idx_ids = hearth_get_ids - idx_scan.ids - dyn_js_ids
    assert not missing_idx_ids, f"hearth.js references missing index.html IDs: {sorted(missing_idx_ids)}"

    hpc_get_ids = set(re.findall(r'document\.getElementById\(\s*["\']([A-Za-z0-9_-]+)["\']\s*\)', hpc_js))
    missing_hpc_ids = hpc_get_ids - hpc_scan.ids
    assert not missing_hpc_ids, f"hpc.js references missing hpc.html IDs: {sorted(missing_hpc_ids)}"

    for bid in sorted(idx_scan.button_ids):
        assert bid in hearth_js, f"Static <button id={bid!r}> has no reference/listener in hearth.js"

    for href in idx_scan.links:
        assert href in ("/hpc", "./hpc", "/") or href.startswith("https://"), f"Unexpected index.html href: {href}"

    for href in hpc_scan.links:
        if href.startswith("#"):
            assert href[1:] in hpc_scan.ids, f"Broken hpc.html anchor {href!r}"
        else:
            assert href in ("/", "./", "/api/cluster", "/api/certifications") or href.startswith("https://"), (
                f"Unexpected hpc.html href: {href}"
            )

    for data_attr in (
        "data-cmd", "data-ext-tab", "data-brain-tab", "data-stage", "data-shell",
        "data-cmode", "data-drive", "data-drive-target", "data-a2a-agent",
        "data-research-depth", "data-brain-scope", "data-specialist",
    ):
        assert data_attr in idx_scan.data_attrs, f"Missing {data_attr} in index.html"
        assert data_attr in hearth_js, f"Missing {data_attr} handler in hearth.js"

    for data_attr in ("data-topo", "data-profile", "data-kv", "data-copy"):
        assert data_attr in hpc_scan.data_attrs, f"Missing {data_attr} in hpc.html"
        assert data_attr in hpc_js, f"Missing {data_attr} handler in hpc.js"

    # 2. Every api()/fetch() route + method in hearth.js and hpc.js maps to a real HearthLocalWebServer route
    extracted_routes: list[tuple[str, str]] = []
    combined_js = hearth_js + "\n" + hpc_js
    for m in re.finditer(r'(?:api|fetch)\(\s*([`"\'])(/api/[^`"\'\s?$]+)', combined_js):
        path = re.sub(r"\$\{[^}]+\}", "sample-id", m.group(2))
        ctx_win = combined_js[m.end(): m.end() + 140]
        mm = re.search(r'method:\s*["\'](GET|POST|PATCH|DELETE)["\']', ctx_win)
        method = mm.group(1) if mm else "GET"
        extracted_routes.append((method, path))
    # Also capture ternary api(cond ? "/api/a" : "/api/b", { method: "POST" }) calls
    for m in re.finditer(r'api\([^;\n]*\?\s*["\'](/api/[^"\']+)["\']\s*:\s*["\'](/api/[^"\']+)["\']([^)]*)\)', combined_js):
        mm = re.search(r'method:\s*["\'](GET|POST|PATCH|DELETE)["\']', m.group(3))
        method = mm.group(1) if mm else "GET"
        extracted_routes.append((method, m.group(1)))
        extracted_routes.append((method, m.group(2)))
    assert ("POST", "/api/search/web") in extracted_routes and ("POST", "/api/search/deep") in extracted_routes
    assert extracted_routes, "Failed to extract frontend API routes"

    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    # Avoid slow external CLI invocations (adk, pass-cli, proton-drive) during route-table sweep
    monkeypatch.setitem(hd._PEER_MOD_CACHE, "awnix_extensions_api_hearth", None)
    monkeypatch.setitem(hd._PEER_MOD_CACHE, "awnix_enterprise_stack_hearth", None)
    srv = hd.HearthLocalWebServer(
        web_dir=HEARTH_WEB_DIR,
        port=0,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
        home=tmp_path,
        on_action=lambda _argv: True,
    )
    base = srv.start().rstrip("/")
    try:
        for method, route in sorted(set(extracted_routes)):
            code, doc = _http_json(f"{base}{route}", method=method, body={} if method in ("POST", "PATCH") else None)
            assert not (code == 404 and doc.get("error") == "Not found"), (
                f"Unrouted frontend call {method} {route} returned 404 Not found: {doc}"
            )
        # /hpc route serves hpc.html with injected controls
        with urllib.request.urlopen(f"{base}/hpc", timeout=4.0) as resp:
            assert resp.status == 200
            hpc_served = resp.read().decode("utf-8")
            assert "FAIRIES" in hpc_served and "btn-win-close" in hpc_served

        # /api/grow accepts and records specialist
        c_g, r_g = _http_json(
            f"{base}/api/grow",
            method="POST",
            body={"prompt": "trail packing checklist", "use_llm": False, "specialist": "aithercore/ignis"},
        )
        assert c_g == 200 and r_g["ok"] is True
        assert r_g["space"]["specialist"] == "aithercore/ignis"
    finally:
        srv.stop()

    # 3. Every invokeNativeAction in hearth.js resolves via resolve_hearth_action & valid control-center tabs
    fake_lbin = tmp_path / ".local" / "bin"
    fake_lbin.mkdir(parents=True, exist_ok=True)
    (fake_lbin / "awdesk").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    app_opens = set(re.findall(r'invokeNativeAction\(\s*["\']app\.open["\']\s*,\s*\{\s*app:\s*["\']([^"\']+)["\']', hearth_js))
    assert {"terminal", "browser", "files", "palette", "screenshot", "record", "theme-studio", "stage-toggle", "system-care", "proton-mail", "mail", "fairies-veil", "veil-model-forge"} <= app_opens
    for app_name in sorted(app_opens):
        argv = hd.resolve_hearth_action("app.open", {"app": app_name}, home=tmp_path)
        assert argv, f"resolve_hearth_action returned None for app.open={app_name!r}"
        if "awnix-settings" in argv[0] and "--tab" in argv:
            tab = argv[argv.index("--tab") + 1]
            assert tab in cc.VALID_TABS, f"Invalid awnix-control-center tab {tab!r} for {app_name!r}"
            assert cc._parse_tab_cli(tab) == tab

    term_argv = hd.resolve_hearth_action("app.open", {"app": "terminal"}, home=tmp_path)
    assert term_argv == [str(fake_lbin / "awdesk"), "terminal"]
    assert hd.resolve_hearth_action("control-center", {}, home=tmp_path) is not None
    assert hd.resolve_hearth_action("a2ui.spawn", {"prompt": "Recipes"}, home=tmp_path) is not None
    for st_mode in ("hearth", "aitheros", "uprizeos", "fairies", "zen"):
        assert hd.resolve_hearth_action("shell.switch", {"target": st_mode}, home=tmp_path) is not None

    # 4. Posture alias normalization, WIN_TITLE_HINTS, WebKit create signal, Cairo fairies
    captured_postures: list[str] = []
    fake_ext_mod = type("FakeExtMod", (), {
        "apply_hardware_posture": staticmethod(lambda posture="auto", dry_run=False, home=None: (captured_postures.append(posture) or {"ok": True, "posture": posture, "dry_run": dry_run}))
    })()
    monkeypatch.setitem(hd._PEER_MOD_CACHE, "awnix_extensions_api_hearth", fake_ext_mod)
    p_res = hd._hearth_apply_posture("zeal-35b-5070", dry_run=True, home=tmp_path)
    assert p_res["ok"] is True and captured_postures == ["awzeal-35b-5070"]

    assert "FAIRIES" in hd.WIN_TITLE_HINTS
    injected = hd._inject_win_controls(index_html)
    for marker in ("btn-win-min", "btn-win-max", "btn-win-close", "awnix-modal", 'data-hearth-native="1"'):
        assert marker in injected
    assert 'webview.connect("create"' in desktop_src
    assert 'if stage == "fairies":' in desktop_src
    assert ("FAIRIES (Server & HPC Cluster)" in desktop_src or "FAIRIES (Tier 4 HPC)" in desktop_src)

    # 5. Node vm behavioral suite for all JS F10.1 fixes
    node_bin = shutil.which("node")
    assert node_bin, "node binary required for F10.1 JS DOM behavioral checks"

    behavior_js = r"""
const fs = require("fs");
const vm = require("vm");
const assert = require("assert");

const hearthCode = fs.readFileSync(process.env.HEARTH_JS_PATH, "utf8");
const hpcCode = fs.readFileSync(process.env.HPC_JS_PATH, "utf8");

function makeNode(tag = "div", id = "") {
  const classes = new Set();
  const attrs = new Map();
  const listeners = new Map();
  const ctx2d = {
    save: () => {}, restore: () => {}, scale: () => {}, clearRect: () => {},
    translate: () => {}, rotate: () => {}, setTransform: () => {},
    beginPath: () => {}, moveTo: () => {}, lineTo: () => {}, bezierCurveTo: () => {},
    ellipse: () => {}, closePath: () => {}, arc: () => {}, fill: () => {}, stroke: () => {},
    fillRect: () => {}, drawImage: () => {}, fillText: () => {}, strokeText: () => {},
    createRadialGradient: () => ({ addColorStop: () => {} }),
    createLinearGradient: () => ({ addColorStop: () => {} }),
  };

  const node = {
    tagName: String(tag).toUpperCase(),
    id,
    type: "",
    value: "",
    placeholder: "",
    title: "",
    _text: "",
    _html: "",
    hidden: false,
    disabled: false,
    style: {},
    dataset: {},
    children: [],
    parentNode: null,
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, f) => (f === undefined ? (classes.has(c) ? classes.delete(c) : classes.add(c)) : (f ? classes.add(c) : classes.delete(c))),
      contains: (c) => classes.has(c),
    },
    get className() { return Array.from(classes).join(" "); },
    set className(v) { classes.clear(); String(v || "").split(/\s+/).filter(Boolean).forEach((x) => classes.add(x)); },
    get textContent() {
      if (this.children.length) return this.children.map((c) => c.textContent).join(" ");
      return this._text || this._html.replace(/<[^>]+>/g, " ");
    },
    set textContent(v) { this.children = []; this._html = ""; this._text = String(v ?? ""); },
    get innerHTML() { return this._html; },
    set innerHTML(v) {
      const s = String(v ?? "");
      this.children = [];
      this._text = "";
      this._html = s;
      // Stack-based HTML tree builder so nested elements (e.g. .budget-step inside .budget-nums) materialize cleanly
      const stack = [this];
      const tokRe = /<\/([a-zA-Z0-9]+)\s*>|<([a-zA-Z0-9]+)\b([^>]*?)(\/?)\s*>|([^<]+)/g;
      const voidTags = new Set(["input", "br", "hr", "img", "meta", "link"]);
      let m;
      while ((m = tokRe.exec(s)) !== null) {
        if (m[1]) {
          const closeTag = m[1].toUpperCase();
          for (let i = stack.length - 1; i > 0; i--) {
            if (stack[i].tagName === closeTag) {
              stack.length = i;
              break;
            }
          }
        } else if (m[2]) {
          const t = m[2].toLowerCase();
          const rawAttrs = m[3] || "";
          const selfClose = Boolean(m[4]) || voidTags.has(t);
          const ch = makeNode(t);
          const attrRe = /([a-zA-Z0-9_-]+)(?:=(?:"([^"]*)"|'([^']*)'))?/g;
          let am;
          while ((am = attrRe.exec(rawAttrs)) !== null) {
            const k = am[1];
            const val = am[2] !== undefined ? am[2] : (am[3] !== undefined ? am[3] : "");
            if (k === "class") ch.className = val;
            else if (k === "id") ch.id = val;
            else if (k === "type") ch.type = val;
            else if (k.startsWith("data-")) {
              const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
              ch.dataset[camel] = val;
            }
            ch.setAttribute(k, val);
          }
          stack[stack.length - 1].appendChild(ch);
          if (!selfClose) stack.push(ch);
        } else if (m[5]) {
          const txt = m[5].trim();
          if (txt) {
            const cur = stack[stack.length - 1];
            cur._text = cur._text ? `${cur._text} ${txt}` : txt;
          }
        }
      }
    },
    setAttribute(k, v) { attrs.set(k, String(v)); },
    getAttribute(k) { return attrs.has(k) ? attrs.get(k) : null; },
    _listeners: listeners,
    addEventListener(ev, fn) {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    async dispatchEvent(ev) {
      ev = ev || {};
      if (!ev.target) ev.target = this;
      let stopped = false;
      if (!ev.preventDefault) ev.preventDefault = () => {};
      ev.stopPropagation = () => { stopped = true; };
      let cur = this;
      while (cur && !stopped) {
        ev.currentTarget = cur;
        const fns = (cur._listeners && cur._listeners.get(ev.type)) || [];
        for (const fn of fns) {
          await fn(ev);
        }
        cur = cur.parentNode;
      }
    },
    async click() { await this.dispatchEvent({ type: "click", target: this }); },
    appendChild(c) {
      c.parentNode = this;
      this.children.push(c);
      return c;
    },
    prepend(c) {
      c.parentNode = this;
      this.children.unshift(c);
      return c;
    },
    remove() {
      if (this.parentNode && Array.isArray(this.parentNode.children)) {
        this.parentNode.children = this.parentNode.children.filter((x) => x !== this);
      }
    },
    select() {},
    focus() {},
    closest(sel) {
      let cur = this;
      while (cur) {
        if (matchesSel(cur, sel)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) {
      const parts = sel.split(",").map((x) => x.trim()).filter(Boolean);
      const out = [];
      const walk = (n) => {
        for (const c of n.children || []) {
          if (parts.some((p) => matchesSel(c, p))) out.push(c);
          walk(c);
        }
      };
      walk(this);
      return out;
    },
    getContext: () => ctx2d,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 320, height: 240 }),
  };
  return node;
}

function matchesSel(el, sel) {
  if (!el || !sel) return false;
  if (sel.startsWith("#")) return el.id === sel.slice(1);
  if (sel.startsWith(".")) {
    const m = sel.match(/^\.([A-Za-z0-9_-]+)(?:\[([a-zA-Z0-9_-]+)(?:=["']?([^"'\]]+)["']?)?\])?$/);
    if (m) {
      if (!el.classList.contains(m[1])) return false;
      if (m[2]) {
        const av = el.getAttribute(m[2]) || el.dataset[m[2].replace(/^data-/, "").replace(/-([a-z])/g, (_, c) => c.toUpperCase())];
        if (m[3] !== undefined) return String(av || "") === m[3];
        return Boolean(av);
      }
      return true;
    }
    return el.classList.contains(sel.slice(1));
  }
  const attrM = sel.match(/^\[([a-zA-Z0-9_-]+)(?:=["']?([^"'\]]+)["']?)?\]$/);
  if (attrM) {
    const k = attrM[1];
    const camel = k.replace(/^data-/, "").replace(/-([a-z])/g, (_, c) => c.toUpperCase());
    const v = el.getAttribute(k) ?? el.dataset[camel];
    if (attrM[2] !== undefined) return String(v || "") === attrM[2];
    return v !== undefined && v !== null;
  }
  return el.tagName === sel.toUpperCase();
}

const byId = new Map();
function getEl(id) {
  if (!byId.has(id)) byId.set(id, makeNode("div", id));
  return byId.get(id);
}
byId.set("hearth-canvas", makeNode("canvas", "hearth-canvas"));
const specChips = getEl("posture-specialist-chips");
for (const sp of ["aithercore/scout", "aithercore/ignis", "aithercore/aither", "aithercore/auto"]) {
  const b = makeNode("button");
  b.className = "spec-chip" + (sp === "aithercore/auto" ? " active" : "");
  b.dataset.specialist = sp;
  b.setAttribute("data-specialist", sp);
  b.textContent = sp.split("/").pop();
  specChips.appendChild(b);
}

let apiCalls = [];
let apiResponder = async () => ({ ok: true });
const lsStore = new Map();

const sandbox = {
  console, Math, Date, Set, Map, JSON, Number, String, Boolean, Array, Object, Promise, RegExp, URLSearchParams,
  CSS: { escape: (x) => String(x) },
  setTimeout: (fn, ms) => { if (typeof fn === "function" && Number(ms) <= 200) fn(); return 0; },
  clearTimeout: () => {},
  setInterval: () => 0,
  requestAnimationFrame: () => 0,
  performance: { now: () => 1000 },
  URLSearchParams,
  location: { href: "http://127.0.0.1:47942/", hostname: "127.0.0.1", origin: "http://127.0.0.1:47942", search: "" },
  navigator: {},
  localStorage: {
    getItem: (k) => (lsStore.has(k) ? lsStore.get(k) : null),
    setItem: (k, v) => lsStore.set(k, String(v)),
  },
  window: null,
  document: {
    hidden: false,
    documentElement: makeNode("html"),
    body: makeNode("body"),
    getElementById: getEl,
    querySelector: (sel) => (sel.startsWith("#") ? getEl(sel.slice(1)) : (sel === ".hearth-win-controls" ? null : null)),
    querySelectorAll: (sel) => {
      if (sel === "[data-brain-scope]") return [];
      return [];
    },
    createElement: (tag) => makeNode(tag),
    addEventListener: () => {},
  },
  fetch: async (url, opts = {}) => {
    const method = opts.method || "GET";
    const body = opts.body ? JSON.parse(opts.body) : null;
    apiCalls.push({ url, method, body });
    const payload = await apiResponder(url, method, body);
    const ok = payload && payload.ok === false && payload._httpStatus ? false : true;
    return {
      ok,
      status: (payload && payload._httpStatus) || 200,
      json: async () => payload,
    };
  },
};
sandbox.window = sandbox;
sandbox.window.innerWidth = 1280;
sandbox.window.innerHeight = 800;
sandbox.window.devicePixelRatio = 1;
sandbox.window.location = sandbox.location;
sandbox.window.addEventListener = () => {};

const patched = hearthCode.replace(
  "// Boot\n",
  `window.__t = {
    state, dom, updateHeadline, invokeNativeAction, growFromPrompt,
    renderRecipesWidget, renderInvoicesWidget, renderStudyPlannerWidget,
    renderBudgetWidget, renderJournalWidget, renderWorkoutsWidget,
    renderCustomChecklistWidget, loadExtensions, loadProtonSuitePane,
    requestPromoteToCompany, renderLeftRail, renderDesktopContextMenu, ctxMenuEl
  };
  // Boot\n`
);
vm.runInNewContext(patched, sandbox);

(async () => {
  const T = sandbox.__t;
  const badge = makeNode("span");

  // 1. All 7 card widgets clear bodyEl on re-render (zero duplicate DOM)
  const wBody = makeNode("div");
  const wSpecs = [
    [T.renderRecipesWidget, { id: "recipes", title: "Recipes" }, { items: [{ id: "r1", title: "Pasta", done: false }] }, ".recipe-row", ".inline-add-form"],
    [T.renderInvoicesWidget, { id: "invoices", title: "Invoices" }, { bills: [{ id: "b1", label: "Fiber", amount: 60, paid: false }] }, ".invoice-row", ".inline-add-form"],
    [T.renderStudyPlannerWidget, { id: "study-planner", title: "Study" }, {}, ".study-cell", ".study-grid"],
    [T.renderBudgetWidget, { id: "budget", title: "Budget" }, { categories: [{ id: "c1", name: "Food", spent: 50, limit: 200 }] }, ".budget-step", ".inline-add-form"],
    [T.renderJournalWidget, { id: "journal", title: "Journal" }, { entries: [{ id: "j1", text: "Morning walk" }, { id: "j2", text: "Tea" }] }, ".recipe-del", ".inline-add-form"],
    [T.renderWorkoutsWidget, { id: "workouts", title: "Workouts" }, {}, ".workout-tile", ".workout-grid"],
    [T.renderCustomChecklistWidget, { id: "custom-x", title: "Trip" }, { items: [{ id: "x1", text: "Pack", done: false }] }, ".custom-check-row", ".inline-add-form"],
  ];
  for (const [fn, card, data, clickSel, uniqSel] of wSpecs) {
    wBody.innerHTML = "";
    fn(card, data, wBody, badge);
    assert.strictEqual(wBody.querySelectorAll(uniqSel).length, 1, `${card.id} initial ${uniqSel}`);
    const target = wBody.querySelectorAll(clickSel)[0];
    assert(target, `${card.id} missing ${clickSel}`);
    await target.click();
    assert.strictEqual(wBody.querySelectorAll(uniqSel).length, 1, `${card.id} duplicated ${uniqSel} after click!`);
  }

  // 2. Extensions tab smart actions + local skills actions: [] + info stdout_tail
  apiResponder = async (url, method, body) => {
    if (url.startsWith("/api/extensions?")) {
      return {
        ok: true,
        items: [
          { id: "pack-on", name: "Pack On", kind: "packs", installed: true, status: "enabled", actions: ["enable", "disable", "update", "remove", "info"] },
          { id: "pack-off", name: "Pack Off", kind: "packs", installed: true, status: "disabled", actions: ["enable", "disable", "update", "remove", "info"] },
          { id: "local-skill", name: "Local Skill", kind: "skills", source: "aither-skills-dir", installed: true, actions: [] },
          { id: "local-pack", name: "Local Pack", kind: "packs", source: "aither-packs-dir", installed: true, actions: ["info"] },
        ],
      };
    }
    if (url === "/api/extensions/action") {
      return { ok: true, stdout_tail: "pack manifest v2 ok" };
    }
    return { ok: true };
  };
  await T.loadExtensions("packs", "");
  const extBtns = getEl("ext-list").querySelectorAll(".ext-act-btn").map((b) => b.textContent);
  assert.deepStrictEqual(extBtns, ["Disable", "Enable", "Info"], "Unexpected extension button labels: " + JSON.stringify(extBtns));
  assert(getEl("ext-list").textContent.includes("Local skill"), "Missing Local skill label for actions: []");

  apiCalls = [];
  await getEl("ext-list").querySelectorAll(".ext-act-btn")[0].click();
  assert.strictEqual(apiCalls[0].body.action, "disable");
  assert(getEl("hearth-toast").textContent.includes("Disabled Pack On"), "Toast: " + getEl("hearth-toast").textContent);

  await T.loadExtensions("packs", "");
  apiCalls = [];
  await getEl("ext-list").querySelectorAll(".ext-act-btn")[2].click();
  assert.strictEqual(apiCalls[0].body.action, "info");
  assert(getEl("hearth-toast").textContent.includes("pack manifest v2 ok"), "Info toast missing stdout_tail");

  // 3. MoLoRA specialist chips work via delegation even when /api/posture fails + wired into /api/grow
  const ignisChip = specChips.querySelector('[data-specialist="aithercore/ignis"]');
  assert(ignisChip, "ignis chip missing");
  await ignisChip.click();
  assert.strictEqual(T.state.selectedSpecialist, "aithercore/ignis");
  assert.strictEqual(lsStore.get("hearth.selectedSpecialist"), "aithercore/ignis");

  apiCalls = [];
  apiResponder = async () => ({ ok: true, state: { cards: [], scene: "cards" }, card: { id: "hike", title: "Hike" }, space: {} });
  await T.growFromPrompt("plan hike");
  const growCall = apiCalls.find((c) => c.url === "/api/grow");
  assert(growCall && growCall.body.specialist === "aithercore/ignis", "POST /api/grow missing specialist");

  // 4. Proton Doctor array counts (no NaN)
  apiResponder = async (url) => {
    if (url === "/api/proton/status") {
      return { ok: true, doctor: { status: "warn", warnings: ["w1", "w2"], errors: ["e1"] }, vault_separation: { ok: true } };
    }
    if (url === "/api/proton/doctor") {
      return { ok: true, status: "warn", warnings: ["w1", "w2"], errors: ["e1"] };
    }
    return { ok: true };
  };
  await T.loadProtonSuitePane();
  const protonTxt = getEl("ext-proton-pane").textContent;
  assert(protonTxt.includes("(2w / 1e)") && !protonTxt.includes("NaN"), "Proton overview count broken: " + protonTxt);
  await getEl("ext-proton-pane").querySelector(".proton-run-doctor").click();
  const docToast = getEl("hearth-toast").textContent;
  assert(docToast.includes("(2w, 1e)") && !docToast.includes("NaN"), "Proton doctor toast broken: " + docToast);

  // 5. Tier 3 uprizeos headline copy
  T.state.headlineOverride = null;
  T.state.activeTheme = "uprizeos";
  T.state.cards = [];
  T.state.scene = "seed";
  T.updateHeadline();
  assert.strictEqual(getEl("hearth-headline").textContent, "UprizeOS · Business & Enterprise.");

  // 6. invokeNativeAction error surfaces toast
  apiResponder = async () => ({ ok: false, _httpStatus: 400, error: "Disallowed or invalid action" });
  const actRes = await T.invokeNativeAction("app.open", { app: "nonexistent" });
  assert.strictEqual(actRes.ok, false);
  assert(getEl("hearth-toast").textContent.includes("Disallowed or invalid action"));

  // 7. requestPromoteToCompany initializes Brain status & results
  apiCalls = [];
  apiResponder = async (url) => {
    if (url === "/api/brain/status") return { ok: true, nexus_up: false };
    if (url === "/api/brain/search") return { ok: true, results: [] };
    if (url === "/api/brain/promote") return { ok: false, promote_token: "tok-1" };
    return { ok: true };
  };
  await T.requestPromoteToCompany({ spaceId: "recipes", title: "Recipes", content: "Chili" });
  assert.strictEqual(getEl("brain-status-pill").textContent, "Local Personal");
  assert.strictEqual(getEl("brain-confirm-bar").hidden, false);
  assert(apiCalls.some((c) => c.url === "/api/brain/status") && apiCalls.some((c) => c.url === "/api/brain/search"));

  // 8. Left rail data-card-id + Context menu zen active + data-ctx="drive"
  T.state.cards = [{ id: "recipes", title: "Recipes" }];
  T.renderLeftRail();
  const leaf = getEl("leaf-list").children[0];
  assert.strictEqual(leaf.dataset.cardId, "recipes");

  T.state.shellProfile = { stage: "zen" };
  T.renderDesktopContextMenu({ clientX: 50, clientY: 50, target: sandbox.document.body });
  const zenCtx = T.ctxMenuEl.querySelector('[data-ctx-mode="zen"]');
  assert(zenCtx && zenCtx.classList.contains("active"), "Zen ctx button missing .active");
  const drvCtx = T.ctxMenuEl.querySelector('[data-ctx="drive"]');
  assert(drvCtx, "Missing data-ctx=drive");
  T.state.composerMode = "grow";
  T.state.driveTarget = "awdive";
  await drvCtx.click();
  assert.strictEqual(T.state.composerMode, "drive");

  // 9. hpc.js [data-copy] clipboard fallback restores original label
  let execCopyCount = 0;
  const copyBtn = makeNode("button");
  copyBtn.setAttribute("data-copy", "curl -fsSL https://a30.sh/awzeal | sh");
  copyBtn.textContent = "Copy Node Bootstrap";
  const hpcSandbox = {
    console, Math, Number, String, Boolean, Array, Object, Promise, JSON,
    setTimeout: (fn, ms) => { if (typeof fn === "function" && Number(ms) <= 200) fn(); return 0; },
    navigator: { clipboard: { writeText: async () => { throw new Error("denied"); } } },
    window: null,
    document: {
      body: makeNode("body"),
      execCommand: (cmd) => { if (cmd === "copy") { execCopyCount += 1; return true; } return false; },
      createElement: (tag) => makeNode(tag),
      getElementById: () => makeNode("div"),
      querySelector: () => null,
      querySelectorAll: (sel) => (sel === "[data-copy]" ? [copyBtn] : []),
      addEventListener: () => {},
    },
    fetch: async () => ({ ok: false, json: async () => ({}) }),
  };
  hpcSandbox.window = hpcSandbox;
  vm.runInNewContext(hpcCode, hpcSandbox);
  await copyBtn.click();
  assert.strictEqual(execCopyCount, 1, "hpc.js did not invoke execCommand('copy') fallback");
  assert(String(copyBtn.textContent || "").startsWith("Copied"), "hpc.js copy feedback missing: " + copyBtn.textContent);
  assert.strictEqual(copyBtn.dataset.origLabel, "Copy Node Bootstrap");

  console.log("JS_F10_1_BEHAVIOR_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    env = dict(os.environ)
    env["HEARTH_JS_PATH"] = str(HEARTH_WEB_DIR / "hearth.js")
    env["HPC_JS_PATH"] = str(HEARTH_WEB_DIR / "hpc.js")
    proc = subprocess.run([node_bin, "-e", behavior_js], env=env, capture_output=True, text=True, timeout=20, check=False)
    assert proc.returncode == 0, f"F10.1 Node behavioral check failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
    assert "JS_F10_1_BEHAVIOR_OK" in proc.stdout


