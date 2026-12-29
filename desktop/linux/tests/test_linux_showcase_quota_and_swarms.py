"""Comprehensive tests for F8.1b Quota/Usage Telemetry and F8.3a Microagent Swarm Hooks
across awnix-control-center and awnix-mmo-hotbar."""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import os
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


def test_control_center_quota_telemetry_live_and_no_fake_zeros(tmp_path: Path) -> None:
    cc = _load("awnix_cc_quota_test", "awnix-control-center")

    # Record local $0 usage
    cc.record_local_quota_usage("bonsai2-4b", prompt_tokens=120, completion_tokens=45, requests=2, home=tmp_path)
    cc.record_local_quota_usage("aitherzeal-35b-v2-128e", prompt_tokens=300, completion_tokens=100, requests=1, home=tmp_path)

    # 1. When cloud/quota endpoints are offline, total_usd MUST be None (NEVER fake $0.00!)
    off = cc.collect_quota_telemetry(home=tmp_path, fetcher=lambda _u, _t: None)
    assert off["ok"] is True
    assert off["local"]["cost_usd"] == 0.0
    assert off["local"]["requests"] == 3
    assert off["local"]["tokens_total"] == 565
    assert off["cloud"]["ok"] is False
    assert off["cloud"]["status"] == "unavailable"
    assert off["cloud"]["total_usd"] is None

    # 2. When :8139 and :8150 respond live, unify accurately
    def _live_fetcher(url: str, _t: float):
        if ":8139/quota/usage" in url:
            return {"used_tokens": 5000, "plan": "sovereign"}
        if ":8139/quota/limits" in url:
            return {"monthly_limit_usd": 50.0}
        if ":8150/v1/fusion/usage" in url:
            return {"local_requests": 10, "cloud_usd": 1.25}
        if ":8150/cloud/spend" in url:
            return {"ok": True, "total_usd": 2.45, "hours": 24, "by_provider": {"openai": 2.45}}
        return None

    live = cc.collect_quota_telemetry(home=tmp_path, fetcher=_live_fetcher)
    assert live["cloud"]["ok"] is True and live["cloud"]["total_usd"] == pytest.approx(2.45)
    assert live["aither_quota"]["ok"] is True
    assert live["fusion"]["ok"] is True

    # 3. _default_telemetry() includes quota block without blocking
    dflt = cc._default_telemetry()
    assert "quota" in dflt and dflt["quota"]["cloud"]["total_usd"] is None

    # 4. CLI --quota works cleanly
    res = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix-control-center"), "--quota"],
        env={**dict(os.environ), "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
        check=True,
    )
    q_cli = json.loads(res.stdout)
    assert q_cli["ok"] is True and q_cli["local"]["tokens_total"] == 565


def test_hotbar_quota_and_microagent_swarm_hooks(tmp_path: Path) -> None:
    hb = _load("awnix_hotbar_swarm_test", "awnix-mmo-hotbar")

    # 1. Quota telemetry in hotbar honors strict no-fake-zeros
    q_off = hb.get_hotbar_quota_telemetry(home=tmp_path, fetcher=lambda _u, _t: None)
    assert q_off["ok"] is True and q_off["cloud"]["total_usd"] is None

    # 2. ADAPTIVE_SKILL_POOL includes swarm/quota hooks while preserving manifest parity
    pool_ids = {sk["id"] for sk in hb.ADAPTIVE_SKILL_POOL}
    assert {"swarm_triage", "microsec_shield", "fusion_router", "quota_hud"} <= pool_ids

    # 3. Swarm telemetry probes microsec/awsh/awdive/fusion + edge workers
    sw_off = hb.get_hotbar_swarm_telemetry(home=tmp_path, fetcher=lambda _u, _t: None)
    assert sw_off["ok"] is True and sw_off["microsec"]["available"] is False and sw_off["awsh"]["available"] is False

    # 4. Real HTTP server test for dispatch_swarm_hook across edge + local targets
    received_dispatches: List[Dict[str, Any]] = []

    class _SwarmStub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            received_dispatches.append({"path": self.path, "body": body})
            out = json.dumps({"ok": True, "dispatched": body.get("target"), "workers": 100}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _SwarmStub)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        (tmp_path / ".aither").mkdir(parents=True)
        (tmp_path / ".aither" / "edge-workers.json").write_text(
            json.dumps({
                "swarm100k_url": f"http://127.0.0.1:{port}",
                "swarm10k_url": f"http://127.0.0.1:{port}",
            }),
            encoding="utf-8",
        )
        r_100k = hb.dispatch_swarm_hook(
            "swarm100k",
            prompt="Triage fleet telemetry",
            context_envelope={"schema": "aither.context.v1", "os_tier": "fairies", "recent_steps": []},
            home=tmp_path,
        )
        assert r_100k["ok"] is True and r_100k["status"] == "dispatched"
        assert received_dispatches[-1]["path"] == "/api/triage"
        assert received_dispatches[-1]["body"]["context_envelope"]["schema"] == "aither.context.v1"

        r_10k = hb.dispatch_swarm_hook("swarm10k", prompt="Run zero-libc triage", home=tmp_path)
        assert r_10k["ok"] is True and r_10k["status"] == "dispatched"

        # Invalid target fails closed
        r_bad = hb.dispatch_swarm_hook("bogus", home=tmp_path)
        assert r_bad["ok"] is False and r_bad["status"] == "invalid_target"

        # CLI quota-status and swarm-dispatch
        cli_q = subprocess.run(
            [sys.executable, str(LINUX_DIR / "awnix-mmo-hotbar"), "quota-status"],
            env={**dict(os.environ), "HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            check=True,
        )
        assert json.loads(cli_q.stdout)["ok"] is True

        cli_s = subprocess.run(
            [sys.executable, str(LINUX_DIR / "awnix-mmo-hotbar"), "swarm-dispatch", "swarm100k", "CLI triage"],
            env={**dict(os.environ), "HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            check=True,
        )
        assert json.loads(cli_s.stdout)["ok"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_quota_timeout_graceful_concurrent_locks_and_swarm_isolation(tmp_path: Path) -> None:
    import time

    cc = _load("awnix_cc_quota_r2_test", "awnix-control-center")
    fv = _load("awnix_fv_quota_r2_test", "awnix-fairy-voice")
    hb = _load("awnix_hb_swarm_r2_test", "awnix-mmo-hotbar")
    ce = _load("awnix_ce_swarm_r2_test", "awnix_context_envelope.py")

    # 1. Stalled endpoint in collect_quota_telemetry degrades gracefully without TimeoutError
    t0 = time.monotonic()
    res_to = cc.collect_quota_telemetry(
        home=tmp_path,
        fetcher=lambda u, _t: (time.sleep(0.8) if "8139" in u else None),
        timeout=0.1,
    )
    elapsed = time.monotonic() - t0
    assert res_to["ok"] is True
    assert res_to["cloud"]["status"] == "unavailable"
    assert res_to["cloud"]["total_usd"] is None
    assert elapsed < 0.7

    # 2. Thread-safe / locked quota-usage.json updates across control-center & fairy-voice
    iso_home = tmp_path / "quota_home"
    errs: List[Exception] = []

    def _w_cc():
        try:
            for _ in range(10):
                cc.record_local_quota_usage("bonsai2-4b", prompt_tokens=10, completion_tokens=5, requests=1, home=iso_home)
        except Exception as exc:
            errs.append(exc)

    def _w_fv():
        try:
            for _ in range(10):
                fv._record_voice_quota_usage("bonsai2-4b", {"usage": {"prompt_tokens": 10, "completion_tokens": 5}}, home=iso_home)
        except Exception as exc:
            errs.append(exc)

    threads = [threading.Thread(target=_w_cc) for _ in range(2)] + [threading.Thread(target=_w_fv) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    assert not errs
    qdoc = json.loads((iso_home / ".local" / "state" / "awnix" / "quota-usage.json").read_text(encoding="utf-8"))
    assert qdoc["requests"] == 40
    assert qdoc["tokens_total"] == 600

    # 3. dispatch_swarm_hook honors xdg_runtime_dir & state_path isolation
    sw_home = tmp_path / "sw_home"
    sw_rt = tmp_path / "sw_rt"
    sw_state = sw_rt / "aither" / "context-envelope.json"
    ce.build_context_envelope(session_id="isolated-swarm", home=sw_home, xdg_runtime_dir=sw_rt, state_path=sw_state, persist=True)
    (sw_home / ".aither").mkdir(parents=True, exist_ok=True)
    (sw_home / ".aither" / "edge-workers.json").write_text(json.dumps({"swarm10k_url": "http://127.0.0.1:9"}), encoding="utf-8")

    sw_ok = hb.dispatch_swarm_hook(
        "swarm10k",
        prompt="Isolated triage",
        poster=lambda _u, _b, _t: {"ok": True},
        home=sw_home,
        xdg_runtime_dir=sw_rt,
        state_path=sw_state,
    )
    assert sw_ok["ok"] is True
    persisted = json.loads(sw_state.read_text(encoding="utf-8"))
    assert any(st["action"] == "swarm:swarm10k" for st in persisted["recent_steps"])

