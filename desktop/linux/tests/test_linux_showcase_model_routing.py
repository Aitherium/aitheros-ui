"""Comprehensive tests for F6.1a Optimized Model Selection (aither.model_route.v1),
EMA latency tracking, 90s cooldown demotion & recovery, OS-tier gating,
awnix_backends_api integration, and awnix-fairy-voice routed fallback."""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _fake_probe_all_up(base_url: str) -> Dict[str, Any]:
    if ":8090" in base_url:
        return {"reachable": True, "latency_ms": 95.0, "discovered_models": ["bonsai2-4b"]}
    if ":10000" in base_url:
        return {"reachable": True, "latency_ms": 340.0, "discovered_models": ["aitherbits-4b-v3-omni", "aitherzeal-35b-v2-128e"]}
    if ":8150" in base_url:
        return {"reachable": True, "latency_ms": 620.0, "discovered_models": ["aither-fusion-balanced", "aitherzeal-35b-v2-128e"]}
    return {"reachable": False, "latency_ms": None, "discovered_models": []}


def test_model_route_v1_task_classes_and_tier_policies(tmp_path: Path) -> None:
    mr = _load("awnix_model_router_test", "awnix_model_router.py")
    ba = _load("awnix_backends_api_route_test", "awnix_backends_api.py")

    # Quick control & voice_turn pick lowest-latency local (:8090 bonsai-local) when all healthy
    r_qc = mr.select_model_route("quick_control", os_tier="aitheros", home=tmp_path, probe_fn=_fake_probe_all_up)
    assert r_qc["schema"] == "aither.model_route.v1"
    assert r_qc["selected_backend_id"] == "bonsai-local"
    assert r_qc["selected_model"] == "bonsai2-4b"
    assert r_qc["fallback_used"] is False

    r_vt = mr.select_model_route("voice_turn", os_tier="aitheros", home=tmp_path, probe_fn=_fake_probe_all_up)
    assert r_vt["selected_backend_id"] == "bonsai-local"

    # ui_synthesis & deep_reasoning pick :8150 aither-router (and sovereign in homeos!)
    r_ui_home = mr.select_model_route("ui_synthesis", os_tier="homeos", home=tmp_path, probe_fn=_fake_probe_all_up)
    assert r_ui_home["selected_backend_id"] == "aither-router"
    assert r_ui_home["selected_model"] == "aither-fusion-sovereign"
    assert r_ui_home["local_only_enforced"] is True

    r_deep_up = mr.select_model_route("deep_reasoning", os_tier="uprizeos", home=tmp_path, probe_fn=_fake_probe_all_up)
    assert r_deep_up["selected_backend_id"] == "aither-router"
    assert r_deep_up["selected_model"] == "aitherzeal-35b-v2-128e"
    assert r_deep_up["local_only_enforced"] is False

    r_vis = mr.select_model_route("vision_grounding", os_tier="aitheros", home=tmp_path, probe_fn=_fake_probe_all_up)
    assert r_vis["selected_backend_id"] == "awzeal-local"
    assert "4b" in r_vis["selected_model"] or "omni" in r_vis["selected_model"]

    # Re-export parity in awnix_backends_api
    r_ba = ba.select_model_route("quick_control", os_tier="fairies", home=tmp_path, probe_fn=_fake_probe_all_up)
    assert r_ba["schema"] == "aither.model_route.v1"


def test_ema_latency_and_90s_cooldown_demotion_and_recovery(tmp_path: Path) -> None:
    mr = _load("awnix_model_router_ema_test", "awnix_model_router.py")

    clock = [1000.0]
    trk = mr.RouterHealthTracker(alpha=0.35, cooldown_s=90.0, now_fn=lambda: clock[0])

    # 1. Verify exact EMA alpha=0.35 math and budget-based latency shift
    rec1 = trk.record_outcome("bonsai-local", "bonsai2-4b", ok=True, latency_ms=100.0, tokens=12)
    assert rec1["ema_latency_ms"] == 100.0
    rec2 = trk.record_outcome("bonsai-local", "bonsai2-4b", ok=True, latency_ms=2000.0, tokens=12)
    # 0.35 * 2000 + 0.65 * 100 = 765.0
    assert rec2["ema_latency_ms"] == pytest.approx(765.0, abs=0.1)
    # Keep pushing slow observations on bonsai-local while awzeal-local is fast (80ms)
    trk.record_outcome("bonsai-local", "bonsai2-4b", ok=True, latency_ms=2000.0, tokens=10)
    trk.record_outcome("awzeal-local", "aitherbits-4b-v3-omni", ok=True, latency_ms=80.0, tokens=10)

    route_lat = mr.select_model_route(
        "quick_control",
        os_tier="aitheros",
        latency_budget_ms=600,
        home=tmp_path,
        tracker=trk,
        probe_fn=_fake_probe_all_up,
    )
    assert route_lat["selected_backend_id"] == "awzeal-local"
    assert route_lat["fallback_used"] is True

    # 2. Simulate 5xx / 0-token failure on awzeal-local -> 90s cooldown demotion -> falls back to aither-router
    trk.record_outcome("awzeal-local", "aitherbits-4b-v3-omni", ok=False, status_code=503, error="HTTP 503")
    # Reset bonsai-local fast or let router win over cooled-down awzeal
    trk.record_outcome("bonsai-local", "bonsai2-4b", ok=False, tokens=0, error="zero_tokens")

    route_cd = mr.select_model_route(
        "quick_control",
        os_tier="aitheros",
        home=tmp_path,
        tracker=trk,
        probe_fn=_fake_probe_all_up,
    )
    assert route_cd["selected_backend_id"] == "aither-router"
    assert route_cd["fallback_used"] is True

    # 3. Still in cooldown at +45s, recovers at +91s!
    clock[0] += 45.0
    assert trk.inspect("bonsai-local", "bonsai2-4b")["in_cooldown"] is True
    clock[0] += 46.0
    assert trk.inspect("bonsai-local", "bonsai2-4b")["in_cooldown"] is False


def test_local_only_and_homeos_cloud_gate_and_static_fallback(tmp_path: Path) -> None:
    mr = _load("awnix_model_router_gate_test", "awnix_model_router.py")
    ba = _load("awnix_backends_api_gate_test", "awnix_backends_api.py")

    # Configure OpenAI BYOK key in isolated mock keyring
    ba.configure_backend(
        "openai",
        model="gpt-4o-mini",
        api_key="sk-test-router-key-123456",
        home=tmp_path,
        secret_setter=lambda _k, _v: (True, "ok"),
        secret_lister=lambda: {"OPENAI_API_KEY"},
    )
    all_offline = lambda _u: {"reachable": False, "latency_ms": None, "discovered_models": []}
    backends_with_key = ba.list_backends(probe=False, home=tmp_path, secret_lister=lambda: {"OPENAI_API_KEY"})["backends"]

    # homeos MUST block cloud egress even when all local endpoints are offline -> deterministic static template
    r_home = mr.select_model_route(
        "deep_reasoning",
        os_tier="homeos",
        routing_mode="hybrid_fusion",
        home=tmp_path,
        probe_fn=all_offline,
        backends_override=backends_with_key,
    )
    assert r_home["local_only_enforced"] is True
    assert r_home["selected_backend_id"] == "static-template"
    assert r_home["fallback_used"] is True

    # local_only MUST also block cloud egress in uprizeos
    r_loc = mr.select_model_route(
        "deep_reasoning",
        os_tier="uprizeos",
        routing_mode="local_only",
        home=tmp_path,
        probe_fn=all_offline,
        backends_override=backends_with_key,
    )
    assert r_loc["local_only_enforced"] is True
    assert r_loc["selected_backend_id"] == "static-template"

    # hybrid_fusion in uprizeos with configured key CAN spill over to configured cloud/BYOK
    r_hyb = mr.select_model_route(
        "deep_reasoning",
        os_tier="uprizeos",
        routing_mode="hybrid_fusion",
        home=tmp_path,
        probe_fn=all_offline,
        backends_override=backends_with_key,
    )
    assert r_hyb["local_only_enforced"] is False
    assert r_hyb["selected_backend_id"] == "openai"
    assert r_hyb["fallback_used"] is True

    # CLI --route smoke
    cli = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix_backends_api.py"), "--route", "quick_control", "--tier", "fairies"],
        capture_output=True,
        text=True,
        check=True,
    )
    cli_doc = json.loads(cli.stdout)
    assert cli_doc["schema"] == "aither.model_route.v1" and cli_doc["os_tier"] == "fairies"


def test_fairy_voice_routed_llm_fallback_and_agent_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fv = _load("awnix_fairy_voice_route_test", "awnix-fairy-voice")

    # Mock primary server returning HTTP 503 and fallback server returning valid JSON
    calls: List[str] = []

    class _FailHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            calls.append("primary_503")
            self.send_response(503)
            self.end_headers()

    class _OkHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            calls.append("fallback_200")
            ln = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(ln)
            body = json.dumps({
                "choices": [{"message": {"content": '{"action":"respond","reason":"direct_question"}'}}],
                "usage": {"prompt_tokens": 22, "completion_tokens": 11},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv_fail = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FailHandler)
    srv_ok = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    p_fail = srv_fail.server_address[1]
    p_ok = srv_ok.server_address[1]
    threading.Thread(target=srv_fail.serve_forever, daemon=True).start()
    threading.Thread(target=srv_ok.serve_forever, daemon=True).start()

    try:
        fake_route = {
            "schema": "aither.model_route.v1",
            "task_class": "quick_control",
            "os_tier": "aitheros",
            "selected_backend_id": "bonsai-local",
            "selected_model": "bonsai2-4b",
            "selected_endpoint": f"http://127.0.0.1:{p_fail}/v1",
            "fallback_chain": [
                {"backend_id": "bonsai-local", "model": "bonsai2-4b", "base_url": f"http://127.0.0.1:{p_fail}/v1", "available": True},
                {"backend_id": "aither-router", "model": "aither-fusion-fast", "base_url": f"http://127.0.0.1:{p_ok}/v1", "available": True},
            ],
            "fallback_used": False,
        }
        monkeypatch.setattr(fv, "LOCAL_LLM_URL", f"http://127.0.0.1:{p_ok}/v1/chat/completions")
        res, used = fv._call_routed_chat(
            "quick_control",
            [{"role": "user", "content": "Hey Aither, check status"}],
            route_override=fake_route,
            home=tmp_path,
        )
        assert res is not None
        assert calls == ["primary_503", "fallback_200"]
        assert used["selected_backend_id"] == "aither-router"
        assert used["fallback_used"] is True
        # Local quota counter recorded
        qfile = tmp_path / ".local" / "state" / "awnix" / "quota-usage.json"
        assert qfile.is_file()
        qdoc = json.loads(qfile.read_text(encoding="utf-8"))
        assert qdoc["requests"] == 1 and qdoc["prompt_tokens"] == 22 and qdoc["completion_tokens"] == 11

        # _ask_aither_agent attaches model_route metadata to :10001/chat payload
        agent_posts: List[Dict[str, Any]] = []

        class _AgentHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_POST(self):
                ln = int(self.headers.get("Content-Length", "0"))
                agent_posts.append(json.loads(self.rfile.read(ln).decode("utf-8")))
                out = json.dumps({"response": "Fleet looks healthy.", "tool_calls": [], "model": "aitherzeal-35b-v2-128e"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        srv_ag = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _AgentHandler)
        p_ag = srv_ag.server_address[1]
        threading.Thread(target=srv_ag.serve_forever, daemon=True).start()
        try:
            tok_f = tmp_path / "daemon-token"
            tok_f.write_text("test-tok", encoding="utf-8")
            monkeypatch.setattr(fv, "DAEMON_TOKEN_FILE", tok_f)
            monkeypatch.setattr(fv, "AGENT_CHAT_URL", f"http://127.0.0.1:{p_ag}/chat")
            monkeypatch.setattr(fv, "_ENV_AGENT_CHAT_URL", f"http://127.0.0.1:{p_ag}/chat")
            ag_res = fv._ask_aither_agent("How is the fleet?")
            assert ag_res is not None and "healthy" in ag_res["reply"].lower()
            assert len(agent_posts) == 1
            assert agent_posts[0]["model_route"]["schema"] == "aither.model_route.v1"
        finally:
            srv_ag.shutdown()
            srv_ag.server_close()
    finally:
        srv_fail.shutdown()
        srv_fail.server_close()
        srv_ok.shutdown()
        srv_ok.server_close()


def test_router_home_auto_loads_persisted_cooldown_and_agent_do_skips_unavailable(tmp_path: Path) -> None:
    mr = _load("awnix_model_router_autoload_test", "awnix_model_router.py")
    ado = _load("awnix_agent_do_skip_unavail_test", "awnix-agent-do")

    # 1. record_route_outcome(..., home=tmp_path) persists cooldown; fresh RouterHealthTracker() with home=tmp_path MUST demote it
    mr.record_route_outcome("bonsai-local", "bonsai2-4b", ok=False, status_code=500, error="HTTP 500", home=tmp_path)
    fresh_tracker = mr.RouterHealthTracker()
    route = mr.select_model_route(
        "quick_control",
        os_tier="aitheros",
        home=tmp_path,
        tracker=fresh_tracker,
        probe_fn=_fake_probe_all_up,
    )
    assert route["selected_backend_id"] != "bonsai-local"
    assert route["fallback_used"] is True

    # 2. _call_routed_llm_fallback skips candidates marked available=False
    called_paths: List[str] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            called_paths.append(self.path)
            ln = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(ln)
            body = json.dumps({"choices": [{"message": {"content": "Fallback ok"}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv_bad = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv_good = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    p_bad = srv_bad.server_address[1]
    p_good = srv_good.server_address[1]
    threading.Thread(target=srv_bad.serve_forever, daemon=True).start()
    threading.Thread(target=srv_good.serve_forever, daemon=True).start()
    try:
        route_doc = {
            "fallback_chain": [
                {"backend_id": "bonsai-local", "model": "bonsai2-4b", "base_url": f"http://127.0.0.1:{p_bad}/bad", "available": False},
                {"backend_id": "awzeal-local", "model": "aitherzeal-35b-v2-128e", "base_url": f"http://127.0.0.1:{p_good}/good", "available": True},
            ]
        }
        reply = ado._call_routed_llm_fallback("check status", route_doc, home=tmp_path)
        assert reply == "Fallback ok"
        assert called_paths == ["/good/chat/completions"]
    finally:
        srv_bad.shutdown()
        srv_bad.server_close()
        srv_good.shutdown()
        srv_good.server_close()


def test_fairy_voice_anthropic_replies_and_nonlocal_extra_body_stripping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mr = _load("awnix_model_router_r4_test", "awnix_model_router.py")
    fv = _load("awnix_fairy_voice_r4_test", "awnix-fairy-voice")

    # 1. Failure C unit check: build_chat_request_for_candidate strips local-only extra_body keys when is_local=False
    built_cloud = mr.build_chat_request_for_candidate(
        {
            "backend_id": "openai",
            "model": "gpt-4o",
            "base_url": "http://127.0.0.1:9999/v1",
            "is_local": False,
            "group": "cloud_byok",
            "requires_key": True,
            "api_format": "openai",
        },
        [{"role": "user", "content": "hi"}],
        extra_body={
            "presence_penalty": 0.6,
            "chat_template_kwargs": {"enable_thinking": False},
            "reasoning_budget": 0,
            "priority": "interactive",
        },
        secret_lookup=lambda _k: "sk-test-cloud-key",
    )
    assert built_cloud is not None
    _url, _hdrs, cloud_payload, _fmt = built_cloud
    assert cloud_payload.get("presence_penalty") == 0.6
    for local_only_k in ("chat_template_kwargs", "reasoning_budget", "priority"):
        assert local_only_k not in cloud_payload

    # Local endpoint preserves extra_body keys
    built_local = mr.build_chat_request_for_candidate(
        {
            "backend_id": "awzeal-local",
            "model": "aitherzeal-35b-v2-128e",
            "base_url": "http://127.0.0.1:10000/v1",
            "is_local": True,
            "requires_key": False,
            "api_format": "openai",
        },
        [{"role": "user", "content": "hi"}],
        extra_body={"presence_penalty": 0.6, "reasoning_budget": 0, "priority": "interactive"},
    )
    assert built_local is not None
    assert built_local[2]["reasoning_budget"] == 0 and built_local[2]["priority"] == "interactive"

    # 2. Failure A & C E2E HTTP mocks: Sovereignty block on Anthropic + strict OpenAI cloud endpoint
    seen_blocked_paths: List[str] = []
    seen_oai_bodies: List[Dict[str, Any]] = []
    mode_ref = {"target": "openai"}

    class _MockHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            req_body = json.loads(self.rfile.read(ln).decode("utf-8"))
            if self.path.startswith("/anth"):
                seen_blocked_paths.append(self.path)
                self.send_response(403)
                self.end_headers()
                return

            if self.path.startswith("/cloud_oai"):
                seen_oai_bodies.append(req_body)
                for bad_k in ("chat_template_kwargs", "reasoning_budget", "priority"):
                    if bad_k in req_body:
                        err = json.dumps({"error": f"unexpected local key: {bad_k}"}).encode("utf-8")
                        self.send_response(400)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(err)))
                        self.end_headers()
                        self.wfile.write(err)
                        return
                msgs = req_body.get("messages") or []
                sys_txt = " ".join(str(m.get("content") or "") for m in msgs if m.get("role") == "system")
                if "voice-turn gate" in sys_txt:
                    reply_txt = '{"action": "ignore", "reason": "oai_gate_ok"}'
                elif "Prime Spirit of AitherOS" in sys_txt:
                    reply_txt = '{"intent": "discuss", "reply": "Cloud OpenAI card discussion works cleanly."}'
                else:
                    reply_txt = "Should I apply the staged configuration update right now?"
                out = json.dumps({
                    "choices": [{"message": {"content": reply_txt}}],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10},
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return

            self.send_response(404)
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("OPENAI_API_KEY", "sk-oai-test-r4-key")
        monkeypatch.setenv("AWNIX_FAIRY_NO_LLM", "0")
        monkeypatch.setattr(fv, "LOCAL_LLM_URL", "")

        # Verify blocked provider (anthropic/claude) is rejected cleanly by build_chat_request_for_candidate
        blocked_req = mr.build_chat_request_for_candidate(
            {
                "backend_id": "anthropic",
                "model": "claude-sonnet-4-20250514",
                "base_url": f"http://127.0.0.1:{port}/anth/v1",
                "available": True,
                "is_local": False,
                "group": "cloud_byok",
                "requires_key": True,
                "api_format": "anthropic",
            },
            [{"role": "user", "content": "hi"}],
            secret_lookup=lambda _k: "sk-ant-test-r4-key",
        )
        assert blocked_req is None

        def _fake_route(task_class: str = "voice_turn", **_kw) -> Dict[str, Any]:
            cand = {
                "backend_id": "openai",
                "model": "gpt-4o",
                "base_url": f"http://127.0.0.1:{port}/cloud_oai/v1",
                "available": True,
                "is_local": False,
                "group": "cloud_byok",
                "requires_key": True,
                "api_format": "openai",
            }
            return {
                "schema": "aither.model_route.v1",
                "task_class": task_class,
                "os_tier": "uprizeos",
                "selected_backend_id": cand["backend_id"],
                "selected_model": cand["model"],
                "selected_endpoint": cand["base_url"],
                "fallback_chain": [cand],
                "fallback_used": False,
            }

        monkeypatch.setattr(fv, "_select_voice_model_route", _fake_route)

        # (a) _judge_addressed_to_aither via strict OpenAI cloud endpoint
        act, reason = fv._judge_addressed_to_aither(
            "hmm background chatter maybe",
            is_wake=False,
            acoustic={"snr_db": 4.0, "rms_db": -34.0, "est_distance_m": 2.5},
            history=[],
            active_card=None,
        )
        assert (act, reason) == ("ignore", "oai_gate_ok")

        # (b) _summarize_card_with_llm against strict OpenAI endpoint rejecting local-only keys
        sample_card = {
            "id": "card-oai-1",
            "title": "Approve staging deploy",
            "summary": "Deploy staging build",
            "options": [{"key": "approve", "label": "Approve", "recommended": True}],
        }
        summ_oai = fv._summarize_card_with_llm(sample_card, include_options=True)
        assert summ_oai is not None and "staged configuration update" in summ_oai.lower()

        # (c) _converse_with_card via strict OpenAI cloud endpoint
        conv_oai = fv._converse_with_card("What is this card about?", sample_card, history=[])
        assert conv_oai.get("intent") == "discuss" and "openai" in str(conv_oai.get("reply") or "").lower()
        assert len(seen_blocked_paths) == 0
        assert len(seen_oai_bodies) == 3
        assert seen_oai_bodies[1].get("presence_penalty") == 0.6
        for body in seen_oai_bodies:
            for bad_k in ("chat_template_kwargs", "reasoning_budget", "priority"):
                assert bad_k not in body
    finally:
        srv.shutdown()
        srv.server_close()


