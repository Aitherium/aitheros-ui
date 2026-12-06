"""Pytest suite for awnix-contextd (Phase 1) and awnix_habit_graph.py (Phase 2)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path


def _load_contextd():
    p = Path(__file__).resolve().parent.parent / "awnix-contextd"
    spec = importlib.util.spec_from_loader(
        "awnix_contextd_mod", importlib.machinery.SourceFileLoader("awnix_contextd_mod", str(p))
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_habit_graph():
    parent = str(Path(__file__).resolve().parent.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    import awnix_habit_graph as hg
    return hg


def test_attention_governor_rules():
    cd = _load_contextd()
    gov = cd.AttentionGovernor(max_budget=2, window_sec=60.0, cooldown_sec=3.0)
    t0 = 1000.0

    # Fullscreen blocks normal interrupts
    r1 = gov.evaluate({"fullscreen": 1, "mic_busy": False, "focus_dwell_s": 10.0, "idle_s": 10.0}, now=t0)
    assert r1["can_interrupt"] is False and r1["reason"] == "fullscreen_active"

    # Mic / call active blocks normal interrupts
    r2 = gov.evaluate({"fullscreen": 0, "mic_busy": True, "focus_dwell_s": 10.0, "idle_s": 10.0}, now=t0)
    assert r2["can_interrupt"] is False and r2["reason"] == "mic_or_call_active"

    # Recent focus switch / typing < 3s blocks normal interrupts
    r3 = gov.evaluate({"fullscreen": 0, "mic_busy": False, "focus_dwell_s": 1.2, "idle_s": 10.0}, now=t0)
    assert r3["can_interrupt"] is False and r3["reason"] == "recent_activity_cooldown"

    # Critical overrides everything
    rc = gov.evaluate({"fullscreen": 1, "mic_busy": True, "focus_dwell_s": 0.2, "idle_s": 0.2}, urgency="critical", now=t0)
    assert rc["can_interrupt"] is True and rc["reason"] == "critical_override"

    # Calm budget enforcement (max_budget=2)
    clear_ctx = {"fullscreen": 0, "mic_busy": False, "focus_dwell_s": 10.0, "idle_s": 10.0}
    assert gov.evaluate(clear_ctx, now=t0, consume=True)["budget_remaining"] == 1
    assert gov.evaluate(clear_ctx, now=t0 + 1.0, consume=True)["budget_remaining"] == 0
    r_ex = gov.evaluate(clear_ctx, now=t0 + 2.0, consume=False)
    assert r_ex["can_interrupt"] is False and r_ex["reason"] == "budget_exhausted"

    # Window slides open after 60s
    assert gov.evaluate(clear_ctx, now=t0 + 65.0)["can_interrupt"] is True


def test_habit_graph_decay_context_boost_and_json_migration(tmp_path: Path):
    hg = _load_habit_graph()
    db = tmp_path / "habit-graph.sqlite"
    legacy = tmp_path / "hotbar-usage.json"
    t0 = 1_700_000_000.0

    # Seed legacy JSON to test auto-migration on first init
    legacy.write_text(
        json.dumps({
            "slot_legacy_term": {"count": 4.0, "last_ts": t0 - 600.0, "label": "Term"},
            "slot_stale": {"count": 20.0, "last_ts": t0 - 15 * 86400.0, "label": "Stale"},
        }),
        encoding="utf-8",
    )

    # Record fresh context-aware activations
    hg.record_event("slot_codefix", kind="skill", label="CodeFix", active_app="code", weight=3.0, now=t0 - 120.0, db_path=db, legacy_json=legacy)
    hg.record_event("slot_iris", kind="radial", label="Iris", active_app="chromium", weight=3.0, now=t0 - 120.0, db_path=db, legacy_json=legacy)

    # Active app = "code" boosts CodeFix above Iris (equal counts, same timestamp)
    ranked_code = hg.top_ranked(active_app="code", limit=10, now=t0, db_path=db, legacy_json=legacy)
    ids_code = [it["slot_id"] for it in ranked_code]
    assert "slot_legacy_term" in ids_code  # migrated from legacy JSON
    assert ids_code.index("slot_codefix") < ids_code.index("slot_iris")
    # Stale 15-day entry decays below recent entries
    assert ids_code.index("slot_codefix") < ids_code.index("slot_stale")

    # Active app = "chromium" flips boost in favor of Iris
    ranked_web = hg.top_ranked(active_app="chromium", limit=10, now=t0, db_path=db, legacy_json=legacy)
    ids_web = [it["slot_id"] for it in ranked_web]
    assert ids_web.index("slot_iris") < ids_web.index("slot_codefix")

    # Pinning & reset
    hg.set_pinned("slot_iris", True, db_path=db)
    flat = hg.export_flat_usage(active_app="chromium", now=t0, db_path=db)
    assert flat["slot_iris"]["pinned"] is True
    hg.reset(db_path=db)
    assert hg.top_ranked(db_path=db) == []


def test_contextd_http_and_sse_endpoints():
    cd = _load_contextd()
    bus = cd.ContextBus()
    bus.update_window(active_app="chromium-browser", active_title="AitherOS", workspace=2, fullscreen=0)
    srv = cd.ReusableThreadingHTTPServer(("127.0.0.1", 0), cd._make_handler(bus))
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/health", timeout=2.0) as r:
            h = json.loads(r.read().decode())
            assert h["ok"] is True and h["service"] == "awnix-contextd"

        with urllib.request.urlopen(f"{base}/context", timeout=2.0) as r:
            c = json.loads(r.read().decode())
            assert c["ok"] is True and c["active_app"] == "chromium-browser" and c["workspace"] == 2
            assert "attention" in c

        with urllib.request.urlopen(f"{base}/attention?urgency=critical", timeout=2.0) as r:
            a = json.loads(r.read().decode())
            assert a["can_interrupt"] is True and a["reason"] == "critical_override"

        # POST /event and verify it appears in /context recent_events + SSE stream
        sse_lines: list[str] = []

        def _read_sse():
            with urllib.request.urlopen(f"{base}/events", timeout=3.0) as r:
                for _ in range(6):
                    line = r.readline().decode("utf-8", errors="ignore")
                    if line:
                        sse_lines.append(line)
                    if "mail.meeting_invite" in "".join(sse_lines):
                        break

        st = threading.Thread(target=_read_sse, daemon=True)
        st.start()
        time.sleep(0.15)
        req = urllib.request.Request(
            f"{base}/event",
            data=json.dumps({"type": "mail.meeting_invite", "payload": {"subject": "Q2 Review"}}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as r:
            ev_resp = json.loads(r.read().decode())
            assert ev_resp["ok"] is True and ev_resp["event"]["type"] == "mail.meeting_invite"

        st.join(timeout=2.5)
        joined = "".join(sse_lines)
        assert "event: context.snapshot" in joined
        assert "event: mail.meeting_invite" in joined
    finally:
        srv.shutdown()
        srv.server_close()
