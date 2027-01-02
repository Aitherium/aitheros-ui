"""Tests for Mission Control queued fix dispatch and GET /api/ops/autonomy-scoreboard."""

from __future__ import annotations

import http.client
import http.server
import importlib.machinery
import importlib.util
import json
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
MC_BIN = LINUX_DIR / "awnix-mission-control-server"


def _load_mc(name: str = "awnix_mc_scoreboard_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(MC_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _seed_awm_db(db_path: Path, now_ts: float) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    try:
        con.execute(
            "CREATE TABLE memories ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "scope TEXT NOT NULL,"
            "key TEXT NOT NULL,"
            "value TEXT NOT NULL,"
            "kind TEXT NOT NULL DEFAULT 'fact',"
            "created REAL NOT NULL,"
            "updated REAL NOT NULL,"
            "hits INTEGER NOT NULL DEFAULT 0,"
            "meta TEXT NOT NULL DEFAULT '{}',"
            "UNIQUE(scope, key))"
        )
        rows = [
            ("aitherium:*:*", "dream/incident/waybar-suspend", "v1", "fact", now_ts, now_ts),
            ("aitherium:*:*", "dream/lesson/awrun-dedupe", "v2", "fact", now_ts, now_ts + 1.0),
            ("aitherium:*:*", "desktop.manual", "v3", "fact", now_ts, now_ts),
            ("other-tenant:*:*", "dream/incident/isolated", "v4", "fact", now_ts, now_ts),
        ]
        con.executemany(
            "INSERT INTO memories (scope, key, value, kind, created, updated) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        con.commit()
    finally:
        con.close()


def test_mc_thread_dispatch_prefers_awrun_dedupes_and_falls_back(tmp_path: Path):
    mc = _load_mc("awnix_mc_dispatch_test")
    threads_dir = tmp_path / "threads"
    threads_dir.mkdir(parents=True)
    dispatch_log = tmp_path / ".aither" / "ops" / "fix-dispatches.jsonl"

    mc._threads_interact(
        "d-wd-1",
        {
            "title": "Eusyra watchdog: darkmatter unrecoverable",
            "summary": "darkmatter /healthz failed",
            "facts": ["target=darkmatter", "unit=aither-darkmatter-core.service"],
            "choice": "investigate",
            "reply_text": "Dispatch fix agent",
            "actor": "david",
        },
        threads_dir=threads_dir,
        dispatch_async=False,
    )

    state = {"runs": [], "submit_calls": 0, "sessions_calls": 0, "submit_turn_calls": 0}

    class _FakeAwrunAndSessionHandler(http.server.BaseHTTPRequestHandler):
        awrun_enabled = True

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            if self.path.startswith("/awrun/queue"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                if self.awrun_enabled:
                    body = {"runs": list(state["runs"])}
                else:
                    body = {"runs": {"error": "awrun not available"}}
                self.wfile.write(json.dumps(body).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if self.path == "/awrun/submit" and self.awrun_enabled:
                state["submit_calls"] += 1
                rid = f"r-mc{state['submit_calls']:04d}"
                item = {
                    "id": rid,
                    "kind": payload.get("kind"),
                    "status": "queued",
                    "spec": payload.get("spec") or {},
                }
                state["runs"].append(item)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(item).encode("utf-8"))
                return
            if self.path == "/sessions":
                state["sessions_calls"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"id": "sess-fallback-9"}).encode("utf-8"))
                return
            if self.path == "/sessions/sess-fallback-9/submit":
                state["submit_turn_calls"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True}).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeAwrunAndSessionHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        def wm_ok(**_kw):
            return {"reachable": True, "ok": True, "low_risk": True, "mean_surprise": 0.2}

        # 1. Fire 10 flapping alerts -> collapse to 1 queued awrun job
        results = []
        with mock.patch.object(mc, "_find_awrun_bin", return_value=""):
            for _ in range(10):
                results.append(
                    mc._dispatch_local_fusion_for_thread(
                        "d-wd-1",
                        "Heal darkmatter service",
                        threads_dir=threads_dir,
                        home=tmp_path,
                        dispatch_log=dispatch_log,
                        harness_port=port,
                        world_model_probe=wm_ok,
                    )
                )
        assert state["submit_calls"] == 1
        assert results[0]["ok"] is True
        assert results[0]["backend"] == "awrun"
        assert results[0]["deduped"] is False
        assert results[0]["dedupe_key"].endswith(":darkmatter")
        assert all(r["deduped"] is True and r["run_id"] == "r-mc0001" for r in results[1:])

        # 2. When awrun is unavailable on both HTTP and CLI, fail-open to :8362/sessions + /submit
        # and emit 1-line #decisions receipt on autonomous Tier-0 heal
        _FakeAwrunAndSessionHandler.awrun_enabled = False
        decisions_sent = []
        with mock.patch.object(mc, "_find_awrun_bin", return_value=""), \
             mock.patch.object(
                 mc,
                 "_emit_decisions_receipt",
                 side_effect=lambda line, **_kw: decisions_sent.append(line) or True,
             ):
            fb = mc._dispatch_local_fusion_for_thread(
                "d-wd-1",
                "Heal darkmatter service",
                threads_dir=threads_dir,
                autonomous=True,
                home=tmp_path,
                dispatch_log=dispatch_log,
                harness_port=port,
                world_model_probe=wm_ok,
            )
        assert fb["ok"] is True
        assert fb["backend"] == "harness"
        assert fb["session_id"] == "sess-fallback-9"
        assert state["sessions_calls"] == 1
        assert state["submit_turn_calls"] == 1
        assert len(decisions_sent) == 1
        assert "Tier0 auto-heal" in decisions_sent[0]

        # Rejects flag-injection / invalid awrun agent names
        assert mc._resolve_awrun_agent({"awrun_agent": "--evil"}, home=tmp_path) == "aither"
        assert mc._resolve_awrun_agent({"awrun_agent": "atlas_ops.1"}, home=tmp_path) == (
            "atlas_ops.1"
        )

        # 3. Autonomous Tier 2 (billing/prod) is blocked fail-closed
        mc._threads_interact(
            "d-prod-1",
            {
                "title": "Prod release billing migration",
                "summary": "Charge stripe invoice in prod",
                "actor": "watchdog",
            },
            threads_dir=threads_dir,
            dispatch_async=False,
        )
        blocked = mc._dispatch_local_fusion_for_thread(
            "d-prod-1",
            "Run prod release billing migration",
            threads_dir=threads_dir,
            autonomous=True,
            home=tmp_path,
            dispatch_log=dispatch_log,
            harness_port=port,
        )
        assert blocked["ok"] is False
        assert blocked["backend"] == "policy-gate"
        assert blocked["tier"] == 2
        assert blocked["requires_human_approval"] is True

        metrics = mc._read_fix_dispatch_metrics(home=tmp_path, log_path=dispatch_log)
        assert metrics["total"] == 12
        assert metrics["deduped"] == 9
        assert metrics["approval_required"] == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_autonomy_scoreboard_endpoint_http_auth_and_metrics(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    mc = _load_mc("awnix_mc_scoreboard_http_test")
    now_ts = 1_800_000_000.0
    now_iso = datetime.fromtimestamp(now_ts - 30.0, tz=timezone.utc).isoformat()
    dream_done_iso = datetime.fromtimestamp(now_ts - 1800.0, tz=timezone.utc).isoformat()
    old_job_iso = datetime.fromtimestamp(now_ts - 7200.0, tz=timezone.utc).isoformat()

    # Seed fix-dispatches.jsonl
    ops_dir = tmp_path / ".aither" / "ops"
    ops_dir.mkdir(parents=True)
    receipts = [
        {
            "ts": now_ts - 120,
            "dedupe_key": "fix:desktop-eg38v5f:darkmatter",
            "tier": 0,
            "mode": "auto",
            "backend": "awrun-http",
            "run_id": "r-001",
            "deduped": False,
            "status": "queued",
            "ok": True,
        },
        {
            "ts": now_ts - 115,
            "dedupe_key": "fix:desktop-eg38v5f:darkmatter",
            "tier": 0,
            "mode": "auto",
            "backend": "awrun-http",
            "run_id": "r-001",
            "deduped": True,
            "status": "deduped",
            "ok": True,
        },
        {
            "ts": now_ts - 60,
            "dedupe_key": "fix:awnix0:waybar",
            "tier": 1,
            "mode": "manual",
            "backend": "harness",
            "run_id": "sess-1",
            "deduped": False,
            "status": "dispatched",
            "ok": True,
        },
        {
            "ts": now_ts - 10,
            "dedupe_key": "fix:awnix0:prod-billing",
            "tier": 2,
            "mode": "auto",
            "backend": "policy-gate",
            "run_id": "",
            "deduped": False,
            "status": "approval_required",
            "ok": False,
        },
    ]
    (ops_dir / "fix-dispatches.jsonl").write_text(
        "\n".join(json.dumps(r) for r in receipts) + "\n",
        encoding="utf-8",
    )

    # Seed dream/last_run.json + awm/memory.db
    dream_dir = tmp_path / ".aither" / "dream"
    dream_dir.mkdir(parents=True)
    (dream_dir / "last_run.json").write_text(
        json.dumps({
            "run_id": "dream-42",
            "status": "applied",
            "mode": "auto",
            "scope": "aitherium:*:*",
            "llm_model": "aitherzeal-35b",
            "finished": dream_done_iso,
            "applied": 2,
            "proposals": 2,
            "synthesized": 2,
            "sessions_read": 7,
            "pruned": 1,
            "errors": [],
            "graduation_candidates": ["dream/incident/waybar-suspend"],
        }),
        encoding="utf-8",
    )
    _seed_awm_db(tmp_path / ".aither" / "awm" / "memory.db", now_ts - 1800.0)

    # Seed awrise jobs.json + ledger
    ledger_dir = tmp_path / ".aither" / "awrise" / "ledger"
    ledger_dir.mkdir(parents=True)
    (tmp_path / ".aither" / "awrise" / "jobs.json").write_text(
        json.dumps({
            "jobs": {
                "dream-nightly": {
                    "enabled": True,
                    "interval_s": 86400.0,
                    "last_started_at": now_iso,
                    "last_state": "success",
                    "consecutive_failures": 0,
                },
                "disk-watchdog": {
                    "enabled": True,
                    "interval_s": 1800.0,
                    "last_started_at": old_job_iso,
                    "last_state": "failure",
                    "consecutive_failures": 5,
                    "last_why": "disk check error",
                },
                "disabled-job": {
                    "enabled": False,
                    "interval_s": 60.0,
                    "last_started_at": old_job_iso,
                    "last_state": "failure",
                    "consecutive_failures": 9,
                },
            }
        }),
        encoding="utf-8",
    )
    (ledger_dir / "2027-01-02.jsonl").write_text(
        json.dumps({
            "event": "tick_end",
            "ts": now_iso,
            "jobs": 2,
            "due": 1,
            "fired": 0,
            "invoker": "aitherd-user",
        })
        + "\n",
        encoding="utf-8",
    )

    # Seed sovereign inference quota usage
    quota_dir = tmp_path / ".local" / "state" / "awnix"
    quota_dir.mkdir(parents=True)
    (quota_dir / "quota-usage.json").write_text(
        json.dumps({
            "requests": 100,
            "by_model": {
                "aithercore-14b-mixed": {
                    "requests": 95,
                    "prompt_tokens": 9000,
                    "completion_tokens": 1000,
                },
                "claude-sonnet-4-20250514": {
                    "requests": 5,
                    "prompt_tokens": 400,
                    "completion_tokens": 100,
                },
            },
        }),
        encoding="utf-8",
    )

    # Direct builder check
    sb = mc._build_autonomy_scoreboard(home=tmp_path, probe_world_model=False, now=now_ts)
    assert sb["ok"] is True
    fd = sb["fix_dispatches"]
    assert fd["total"] == 4
    assert fd["deduped"] == 1
    assert fd["unique_dispatched"] == 3
    assert fd["auto_healed"] == 2
    assert fd["manual"] == 1
    assert fd["approval_required"] == 1
    assert fd["by_tier"] == {"tier0": 2, "tier1": 1, "tier2": 1}
    assert len(fd["recent"]) == 4
    assert fd["recent"][0]["dedupe_key"] == "fix:awnix0:prod-billing"

    dr = sb["dreaming"]
    assert dr["healthy"] is True
    assert dr["run_id"] == "dream-42"
    assert dr["awm_dream_count"] == 2
    assert dr["awm_dream_all_scopes_count"] == 3
    assert dr["awm_total_memories"] == 4
    assert dr["graduation_candidates"] == ["dream/incident/waybar-suspend"]

    aw = sb["awrise"]
    assert aw["clock_healthy"] is True
    assert aw["jobs_total"] == 3
    assert aw["jobs_enabled"] == 2
    assert aw["jobs_due"] == 1
    assert aw["jobs_failing"] == 1
    assert aw["last_tick_jobs"] == 2
    assert aw["last_tick_invoker"] == "aitherd-user"

    sov = sb["sovereign_inference"]
    assert sov["total_requests"] == 100
    assert sov["sovereign_requests"] == 95
    assert sov["cloud_requests"] == 5
    assert sov["sovereign_request_share_pct"] == 95.0
    assert sov["sovereign_token_share_pct"] == pytest.approx(95.24, abs=0.01)
    assert sov["sovereign_cost_usd"] == 0.0
    assert sov["zero_dollar_label"] == "$0.00"

    # Real HTTP server test: enforces Bearer auth and serves JSON 200
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(mc, "FIX_DISPATCH_LOG", ops_dir / "fix-dispatches.jsonl")
    monkeypatch.setattr(mc, "AUTONOMY_POLICY_FILE", tmp_path / ".aither" / "autonomy-policy.json")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), mc.MCHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/ops/autonomy-scoreboard?probe_wm=0")
        resp_unauth = conn.getresponse()
        resp_unauth.read()
        assert resp_unauth.status == 401
        conn.close()

        conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn2.request(
            "GET",
            "/api/ops/autonomy-scoreboard?probe_wm=0",
            headers={"Authorization": f"Bearer {mc.SESSION_TOKEN}"},
        )
        resp_ok = conn2.getresponse()
        body = json.loads(resp_ok.read().decode("utf-8"))
        assert resp_ok.status == 200
        assert body["ok"] is True
        assert body["fix_dispatches"]["total"] == 4
        assert body["dreaming"]["awm_dream_count"] == 2
        assert body["awrise"]["jobs_failing"] == 1
        assert body["sovereign_inference"]["sovereign_request_share_pct"] == 95.0
        conn2.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_autonomy_scoreboard_empty_home_and_corrupt_policy_fail_closed(tmp_path: Path):
    mc = _load_mc("awnix_mc_scoreboard_failclosed_test")
    pol_file = tmp_path / ".aither" / "autonomy-policy.json"
    pol_file.parent.mkdir(parents=True)
    pol_file.write_text("{corrupt-json", encoding="utf-8")

    sb = mc._build_autonomy_scoreboard(home=tmp_path, probe_world_model=False, now=time.time())
    assert sb["ok"] is True
    assert sb["fix_dispatches"]["total"] == 0
    assert sb["dreaming"]["healthy"] is False
    assert sb["dreaming"]["awm_dream_count"] == 0
    assert sb["awrise"]["clock_healthy"] is False
    assert sb["sovereign_inference"]["sovereign_cost_usd"] == 0.0
    assert sb["autonomy_policy"]["valid"] is False
    assert sb["autonomy_policy"]["auto_dispatch_tier0"] is False
    assert sb["autonomy_policy"]["auto_dispatch_tier1"] is False
    assert sb["autonomy_policy"]["default_tier"] == 2


def test_dreaming_health_accepts_nothing_new_and_pending_review_statuses(tmp_path: Path):
    mc = _load_mc("awnix_mc_dream_statuses_test")
    now_ts = 1_800_000_000.0
    finished_iso = datetime.fromtimestamp(now_ts - 600.0, tz=timezone.utc).isoformat()
    dream_dir = tmp_path / ".aither" / "dream"
    dream_dir.mkdir(parents=True)
    last_run = dream_dir / "last_run.json"

    for ok_status in ("nothing_new", "pending_review", "proposed", "awaiting_answer", "applied"):
        last_run.write_text(
            json.dumps({
                "run_id": f"dream-{ok_status}",
                "status": ok_status,
                "exit_code": 0,
                "finished": finished_iso,
                "errors": [],
            }),
            encoding="utf-8",
        )
        dr = mc._read_dreaming_health(home=tmp_path, now=now_ts)
        assert dr["healthy"] is True, f"expected healthy=True for status={ok_status!r}, got {dr}"

    for bad_status, bad_rc in (
        ("error", 1),
        ("partial", 0),
        ("card_failed", 1),
        ("unjudged", 0),
        ("nothing_new", 1),
    ):
        last_run.write_text(
            json.dumps({
                "run_id": f"dream-{bad_status}",
                "status": bad_status,
                "exit_code": bad_rc,
                "finished": finished_iso,
                "errors": [],
            }),
            encoding="utf-8",
        )
        dr = mc._read_dreaming_health(home=tmp_path, now=now_ts)
        assert dr["healthy"] is False, (
            f"expected healthy=False for status={bad_status!r} rc={bad_rc}, got {dr}"
        )
