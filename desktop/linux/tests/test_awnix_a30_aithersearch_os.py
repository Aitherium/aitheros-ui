"""Wave 3 Pillar 1 headless tests: Native AitherSearch (:8114) + a30.sh 5-Specialist A2A Engine.

Strictly headless (zero live GUI windows spawned) covering:
  1. awnix_a30_search_bridge.py: local-first (/v1/unified, /search/quick, /search/deep,
     /search/recall), 5-specialist a30.sh A2A escalation (Plutus/Themis/Lyra/Hera/Vera),
     TTL caching, negative cooldowns, auth_required graceful handling, MALLOC_ARENA_MAX=2.
  2. awnix-aithersearch: standalone /search/recall & /a30/specialists HTTP contract,
     --ask / --specialist CLI modes, and --self-test.
  3. awnix-palette: inline ask_aither_inline local-first + a30 specialist escalation +
     local model fallback, zero raw :port spam, and live GTK4 CSS validation (0 errors,
     canonical {0, 6, 8, 12, 16, 999}px radii).
  4. awnix-uprize-desktop: live ephemeral loopback HTTP integration for
     GET /api/aithersearch/health, POST /api/aithersearch/ask, POST /api/a30/ask, and
     Trinity bridge delegation prefixes.
  5. Cross-file hygiene: zero owner tailnet IPs, zero hardcoded owner home paths, zero CRLF, strict Aither spelling.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import re
import sys
import threading
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_a30_search_bridge as ab  # noqa: E402


def _load_script(mod_name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _http_json(url: str, *, method: str = "GET", body: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Accept": "application/json"}
    if data is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, json.loads(raw) if raw.strip() else {"ok": False}


# ── 1. awnix_a30_search_bridge.py ───────────────────────────────────────────


def test_bridge_specialists_routing_and_prefix_parsing():
    ab.clear_caches()
    ids = [s["id"] for s in ab.A30_CORE_SPECIALISTS]
    assert ids == ["plutus", "themis", "lyra", "hera", "vera"]
    assert ab.os.environ.get("MALLOC_ARENA_MAX") == "2"

    assert ab.recommend_specialist("NVDA 10-K revenue margin filing") == "plutus"
    assert ab.recommend_specialist("GDPR Article 6 compliance statute") == "themis"
    assert ab.recommend_specialist("arXiv paper on sparse attention proof") == "lyra"
    assert ab.recommend_specialist("latest breaking tech headline today") == "hera"
    assert ab.recommend_specialist("Hyprland Wayland systemd kernel benchmark") == "vera"

    spec, clean = ab.parse_specialist_prefix("plutus: NVIDIA Q4 earnings")
    assert spec == "plutus" and clean == "NVIDIA Q4 earnings"
    spec2, clean2 = ab.parse_specialist_prefix("@themis EU AI Act obligations")
    assert spec2 == "themis" and clean2 == "EU AI Act obligations"
    spec3, clean3 = ab.parse_specialist_prefix("ordinary search query")
    assert spec3 is None and clean3 == "ordinary search query"


def test_bridge_local_modes_cache_cooldown_and_a30_escalation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ab.clear_caches()
    monkeypatch.delenv("AITHER_TEST_OFFLINE", raising=False)
    calls: List[Tuple[str, str]] = []

    def mock_http(url: str, *, method: str = "GET", body=None, timeout: float = 3.0, headers=None):
        calls.append((method, url))
        if url.endswith("/health") and "127.0.0.1" in url:
            return True, 200, {"status": "healthy", "mode": "standalone", "providers": ["duckduckgo", "nexus"]}, None
        if url.endswith("/api/health") and "a30.sh" in url:
            return True, 200, {"ok": True, "specialists": ["plutus", "themis", "lyra", "hera", "vera"]}, None
        if url.endswith("/search/recall"):
            # Simulate standalone server without /search/recall -> verify fallback to /v1/unified
            return False, 404, {"detail": "not found"}, "HTTP 404"
        if any(url.endswith(ep) for ep in ("/v1/unified", "/search/quick", "/search/deep")):
            q = str((body or {}).get("query") or "")
            return True, 200, {
                "ok": True,
                "query": q,
                "provider": (body or {}).get("provider") or "duckduckgo",
                "answer": f"Grounded local summary for {q} on :8114",
                "results": [
                    {
                        "title": "AitherOS Docs",
                        "url": "https://aitherium.com/docs",
                        "snippet": "Sovereign AI OS architecture",
                        "source": "duckduckgo",
                    }
                ],
            }, None
        if "a30.sh/api/ask" in url:
            spec = str((body or {}).get("specialist") or "lyra")
            q = str((body or {}).get("query") or "")
            if "auth-gated" in q:
                return False, 401, {
                    "error": "auth_required",
                    "signin_url": "/auth/aionyn/start",
                    "message": "Sign in with Aionyn for deep synthesis.",
                }, "HTTP 401"
            return True, 200, {
                "ok": True,
                "specialist": spec,
                "answer": f"{spec.title()} synthesis for {q}",
                "sources": [
                    {"title": "SEC Filing 10-K", "url": "https://www.sec.gov/edgar", "snippet": "Annual report"}
                ],
            }, None
        return False, 404, {}, "not found"

    # 1. Combined health runs cleanly and exposes local_online & a30_ready for sovereign-trinity.ts
    h = ab.get_search_bridge_health(home=tmp_path, http_fn=mock_http, force=True)
    assert h["ok"] is True
    assert h["local_online"] is True
    assert h["a30_ready"] is True
    assert len(h["specialists"]) == 5

    # 2. All 4 local modes work (including /search/recall 404 -> /v1/unified fallback) & TTL cache works
    for mode in ("unified", "quick", "deep", "recall"):
        r = ab.query_local_aithersearch(f"Aither {mode}", mode=mode, home=tmp_path, http_fn=mock_http)
        assert r["ok"] is True and r["engine"] == "aithersearch_local"
        assert len(r["citations"]) == 1

    calls_before = len(calls)
    r_cached = ab.query_local_aithersearch("Aither unified", mode="unified", home=tmp_path, http_fn=mock_http)
    assert r_cached["cached"] is True
    assert len(calls) == calls_before

    # 3. Card formatting strips raw :port tokens (:8114)
    card = ab.format_cited_answer_card(r_cached)
    assert ":8114" not in card["body"]
    assert ":8114" not in card["header"]
    assert card["badge"] == "LOCAL · $0"
    assert card["citations"][0]["domain"] == "aitherium.com"

    # 4. Explicit specialist escalation hits a30.sh directly
    r_a30 = ab.ask_unified("plutus: NVIDIA 10-K margins", home=tmp_path, http_fn=mock_http)
    assert r_a30["ok"] is True
    assert r_a30["engine"] == "a30_specialist"
    assert r_a30["specialist"] == "plutus"
    assert "Plutus" in r_a30["answer"]

    # 5. Auth-gated 401 on a30.sh gracefully falls back to local AitherSearch while preserving signin_url
    r_401 = ab.ask_unified(
        "auth-gated compliance query",
        specialist="themis",
        escalate_to_a30=True,
        home=tmp_path,
        http_fn=mock_http,
    )
    assert r_401["ok"] is True
    assert r_401["auth_required"] is True
    assert "a30.sh/auth/aionyn/start" in r_401["signin_url"]
    assert r_401["citations"]

    # 6. Negative cooldown suppresses repeated dead-endpoint probes until force=True
    ab.clear_caches()
    dead_calls = 0

    def dead_http(url: str, **_kw):
        nonlocal dead_calls
        dead_calls += 1
        return False, 0, {}, "connection refused"

    monkeypatch.setattr(ab, "_default_http_json", dead_http)
    h1 = ab.probe_aithersearch_health(home=tmp_path, force=False)
    assert h1["online"] is False and dead_calls == 1
    with ab._LOCK:
        ab._HEALTH_CACHE.clear()
    h2 = ab.probe_aithersearch_health(home=tmp_path, force=False)
    assert h2["online"] is False and h2["error"] == "cooldown" and dead_calls == 1
    h3 = ab.probe_aithersearch_health(home=tmp_path, force=True)
    assert h3["online"] is False and dead_calls == 2


# ── 2. awnix-aithersearch ───────────────────────────────────────────────────


def test_awnix_aithersearch_recall_cli_and_self_test():
    ab.clear_caches()
    srch = _load_script("awnix_aithersearch_w3_test", "awnix-aithersearch")
    assert srch.run_self_test() == 0

    engine = srch.LocalSearchEngine(offline_mode=True)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), srch._make_handler(engine))
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        code, rec = _http_json(f"http://127.0.0.1:{port}/search/recall", method="POST", body={"query": "Sovereign"})
        assert code == 200 and rec["ok"] is True and rec["mode"] == "recall" and rec["results"]

        code_s, specs = _http_json(f"http://127.0.0.1:{port}/a30/specialists")
        assert code_s == 200 and len(specs["specialists"]) == 5

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = srch.main(["--host", "127.0.0.1", "--port", str(port), "--ask", "AitherOS kernel", "--json"])
        assert rc == 0
        payload = json.loads(buf.getvalue())
        assert payload["ok"] is True
        assert payload["engine"] == "aithersearch_local"
        assert payload["card"]["badge"] == "LOCAL · $0"
        assert payload["card"]["citations"]
    finally:
        srv.shutdown()
        srv.server_close()


# ── 3. awnix-palette inline Ask + GTK4 CSS validation ───────────────────────


def test_awnix_palette_inline_ask_and_gtk4_css(tmp_path: Path):
    ab.clear_caches()
    pal = _load_script("awnix_palette_w3_test", "awnix-palette")

    # 1. Local-first AitherSearch inline card with zero raw :port tokens
    srch = _load_script("awnix_aithersearch_pal_test", "awnix-aithersearch")
    engine = srch.LocalSearchEngine(offline_mode=True)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), srch._make_handler(engine))
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # Point local config to ephemeral loopback server
        (tmp_path / ".aither").mkdir(parents=True, exist_ok=True)
        (tmp_path / ".aither" / "awfind.json").write_text(
            json.dumps({"url": f"http://127.0.0.1:{port}"}),
            encoding="utf-8",
        )
        # Tier 1 HomeOS: local-first AitherSearch ($0), zero a30 business specialist clutter
        card_home = pal.ask_aither_inline("AitherMesh routing", os_tier="hearth", home=tmp_path, bridge_mod=ab)
        assert card_home["ok"] is True
        assert card_home["engine"] == "aithersearch_local"
        assert card_home["tier"] == "hearth"
        assert card_home["show_a30_specialists"] is False
        assert card_home["escalate_url"] == ""
        assert card_home["citations"]
        assert not re.search(r":\d{3,5}\b", card_home["header"])
        assert not re.search(r":\d{3,5}\b", card_home["footer"])

        # Tier 3 UprizeOS & Tier 4 Fairies: unlock 1-click a30.sh 5-specialist escalation bar
        card_upz = pal.ask_aither_inline("AitherMesh routing", os_tier="uprizeos", home=tmp_path, bridge_mod=ab)
        assert card_upz["ok"] is True
        assert card_upz["show_a30_specialists"] is True
        assert card_upz["escalate_url"].startswith("https://a30.sh/")
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Fallback to local model when local AitherSearch is offline (tier-aware!)
    ab.clear_caches()
    empty_home = tmp_path / "offline_home"
    empty_home.mkdir()
    fb_home = pal.ask_aither_inline(
        "dinner ideas for tonight",
        os_tier="hearth",
        home=empty_home,
        bridge_mod=ab,
        local_model_fn=lambda q, **_kw: f"Warm HomeOS answer for {q}",
    )
    assert fb_home["ok"] is True and fb_home["header"] == "HomeOS Assistant"
    assert fb_home["show_a30_specialists"] is False and fb_home["recommended_specialist"] is None

    # Tier 1/2 strict guard: even explicit escalate_to_a30=True or specialist="plutus" MUST NOT bypass tier gate
    blocked_home = pal.ask_aither_inline(
        "NVIDIA 10-K",
        specialist="plutus",
        escalate_to_a30=True,
        os_tier="hearth",
        home=empty_home,
        bridge_mod=ab,
        local_model_fn=lambda q, **_kw: f"Local-only answer for {q}",
    )
    assert blocked_home["show_a30_specialists"] is False
    assert blocked_home["specialist"] is None
    assert blocked_home["escalate_url"] == ""
    assert blocked_home["engine"] == "local_model"

    fb_card = pal.ask_aither_inline(
        "explain wayland layer shell",
        os_tier="fairies",
        home=empty_home,
        bridge_mod=ab,
        local_model_fn=lambda q, **_kw: f"Local model answer for {q}",
    )
    assert fb_card["ok"] is True
    assert fb_card["engine"] == "local_model"
    assert fb_card["show_a30_specialists"] is True
    assert fb_card["recommended_specialist"] == "vera"
    assert "Local model answer" in fb_card["body"]

    # 3. Empty-state actions are tier-aware & strictly free of raw :port strings
    home_fb = pal.build_empty_state_actions("GPU telemetry", os_tier="hearth")
    assert [a["id"] for a in home_fb] == ["fallback:ask", "fallback:files"]  # No shell cmd clutter on HomeOS
    aither_fb = pal.build_empty_state_actions("GPU telemetry", os_tier="aitheros")
    assert [a["id"] for a in aither_fb] == ["fallback:ask", "fallback:files", "fallback:cmd"]
    assert "openCopilot" in aither_fb[0]["subtitle"]
    for act in (*home_fb, *aither_fb, *pal.build_empty_state_actions("GPU telemetry", os_tier="uprizeos")):
        assert not re.search(r":\d{3,5}\b", act["title"])
        assert not re.search(r":\d{3,5}\b", act["subtitle"])

    # 4. Live GTK4 CSS parse check (0 errors, canonical {0, 6, 8, 12, 16, 999}px radii)
    canonical_radii = {0, 6, 8, 12, 16, 999}
    for rm in (False, True):
        css = pal.build_palette_css(reduce_motion=rm)
        assert ".obsidian-answer-card" in css
        assert "button.answer-spec-pill" in css
        for m in re.finditer(r"border-(?:[a-z-]+-)?radius\s*:\s*(\d+)px", css):
            assert int(m.group(1)) in canonical_radii, f"Non-canonical radius {m.group(0)}"
        try:
            import gi  # type: ignore

            gi.require_version("Gtk", "4.0")
            from gi.repository import Gtk  # type: ignore

            errs: List[str] = []
            prov = Gtk.CssProvider()
            prov.connect("parsing-error", lambda _p, _sec, err: errs.append(str(err)))
            prov.load_from_data(css.encode("utf-8"))
            assert errs == [], f"GTK4 CSS parse errors (reduce_motion={rm}): {errs}"
        except ImportError:
            pass


# ── 4. awnix-uprize-desktop HTTP endpoints ──────────────────────────────────


def test_uprize_desktop_aithersearch_and_a30_http_endpoints(monkeypatch: pytest.MonkeyPatch):
    ab.clear_caches()
    srch = _load_script("awnix_aithersearch_upz_test", "awnix-aithersearch")
    upz = _load_script("awnix_uprize_desktop_w3_test", "awnix-uprize-desktop")

    # Verify required Wave 3 route prefixes are registered on :47940
    for pre in ("/api/aithersearch/", "/api/a30/", "/api/tier/", "/api/trinity/", "/api/opencopilot/"):
        assert pre in upz.PLATFORM_API_PREFIXES

    # Boot ephemeral offline AitherSearch server and point awnix-uprize-desktop to it
    engine = srch.LocalSearchEngine(offline_mode=True)
    s_srv = ThreadingHTTPServer(("127.0.0.1", 0), srch._make_handler(engine))
    s_port = s_srv.server_address[1]
    threading.Thread(target=s_srv.serve_forever, daemon=True).start()

    monkeypatch.setattr(upz, "AITHERSEARCH_URL", f"http://127.0.0.1:{s_port}")
    monkeypatch.setattr(upz, "_A30_SEARCH_BRIDGE_MOD", ab)

    local_srv = upz.UprizeLocalWebServer(web_dir=None, port=0)
    local_srv.start()
    base = f"http://127.0.0.1:{local_srv.port}"
    try:
        # 1. GET /api/aithersearch/health
        st_h, health = _http_json(f"{base}/api/aithersearch/health?force=1")
        assert st_h == 200
        assert health["ok"] is True
        assert health["local_online"] is True
        assert len(health["specialists"]) == 5
        assert not re.search(r"100\.64\.0\.\d+", json.dumps(health))

        # 2. POST /api/aithersearch/ask -> 400 on empty query, 200 local-first with citations on real query
        st_bad, bad = _http_json(f"{base}/api/aithersearch/ask", method="POST", body={"query": "  "})
        assert st_bad == 400 and bad["error"] == "query_required"

        st_q, ans = _http_json(
            f"{base}/api/aithersearch/ask",
            method="POST",
            body={"query": "Sovereign AI", "mode": "unified", "specialist": "lyra", "tier": "hearth", "escalate_to_a30": True},
        )
        assert st_q == 200
        assert ans["ok"] is True
        assert ans["tier"] == "hearth"
        assert ans["engine"] == "aithersearch_local"
        assert ans["citations"]
        assert ans["card"]["badge"] == "LOCAL · $0"
        assert ans["card"]["show_a30_specialists"] is False
        assert ans["card"]["escalate_url"] == ""

        st_q_upz, ans_upz = _http_json(
            f"{base}/api/aithersearch/ask",
            method="POST",
            body={"query": "Sovereign AI", "mode": "unified", "specialist": "lyra", "tier": "uprizeos"},
        )
        assert st_q_upz == 200 and ans_upz["ok"] is True and ans_upz["tier"] == "uprizeos"
        assert ans_upz["card"]["show_a30_specialists"] is True
        assert ans_upz["card"]["escalate_url"].startswith("https://a30.sh/")

        # 3. POST /api/a30/ask -> 400 on empty query; 403 tier_locked on Tier 1/2; 200 on Tier 3/4
        st_a_bad, _ = _http_json(f"{base}/api/a30/ask", method="POST", body={})
        assert st_a_bad == 400

        for locked_tier, expected_tid in (("hearth", "hearth"), ("homeos", "hearth"), ("aitheros", "aitheros")):
            st_lk, lk_res = _http_json(
                f"{base}/api/a30/ask",
                method="POST",
                body={"query": "SEC 10-K filings", "specialist": "plutus", "tier": locked_tier},
            )
            assert st_lk == 403, f"Expected 403 tier_locked for {locked_tier}, got {st_lk}"
            assert lk_res["ok"] is False
            assert lk_res["error"] == "tier_locked"
            assert lk_res["required_tier"] == "uprizeos"
            assert lk_res["tier"] == expected_tid
            assert lk_res["capabilities"]["a30_specialists"] is False

        for unlocked_tier, expected_tid in (("uprizeos", "uprizeos"), ("fairies", "fairies")):
            st_a, a_res = _http_json(
                f"{base}/api/a30/ask",
                method="POST",
                body={"query": "SEC 10-K filings", "specialist": "plutus", "tier": unlocked_tier, "fallback_local": True},
            )
            assert st_a == 200
            assert a_res["ok"] is True
            assert a_res["tier"] == expected_tid
            assert a_res["specialist"] == "plutus"
            assert a_res["escalate_url"].startswith("https://a30.sh/")
            assert a_res["card"]["show_a30_specialists"] is True
            assert a_res["card"]["citations"]

        # 4. GET /api/tier/capabilities enforces exact 4-tier progressive ladder
        for alias, exp_tier, exp_oc, exp_hydra, exp_a30, exp_fairies, exp_all in (
            ("homeos", "hearth", False, False, False, False, False),
            ("aitheros", "aitheros", True, False, False, False, False),
            ("uprize", "uprizeos", True, True, True, False, False),
            ("fairies", "fairies", True, True, True, True, True),
        ):
            st_t, td = _http_json(f"{base}/api/tier/capabilities?tier={alias}")
            assert st_t == 200 and td["ok"] is True and td["tier"] == exp_tier
            caps = td["capabilities"]
            assert caps["hearth_openaw"] is True
            assert caps["aithersearch_local"] is True
            assert caps["opencopilot"] is exp_oc
            assert caps["hydra_business"] is exp_hydra
            assert caps["a30_specialists"] is exp_a30
            assert caps["fairies_cluster"] is exp_fairies
            assert caps["all_unlocked"] is exp_all
            assert td["order"] == ["hearth", "aitheros", "uprizeos", "fairies"]
    finally:
        local_srv.stop()
        s_srv.shutdown()
        s_srv.server_close()


# ── 5. Canonical 4-Tier Capability Ladder Parity ────────────────────────────


def test_canonical_4_tier_capability_ladder_parity():
    import awnix_tier_profiles as atp  # noqa: PLC0415

    assert atp.TIER_CAPABILITIES == ab.TIER_CAPABILITIES
    for tid in ("hearth", "aitheros", "uprizeos", "fairies"):
        c_atp = atp.get_tier_capabilities(tid)
        c_ab = ab.get_tier_capabilities(tid)
        assert c_atp == c_ab

    # Verify strict progressive unlock invariants
    t1 = atp.get_tier_capabilities("homeos")
    assert t1["tier"] == "hearth" and t1["hearth_openaw"] and t1["aithersearch_local"]
    assert not t1["opencopilot"] and not t1["hydra_business"] and not t1["a30_specialists"] and not t1["fairies_cluster"]

    t2 = atp.get_tier_capabilities("aitheros")
    assert t2["opencopilot"] and not t2["hydra_business"] and not t2["a30_specialists"] and not t2["fairies_cluster"]

    t3 = atp.get_tier_capabilities("uprizeos")
    assert t3["opencopilot"] and t3["hydra_business"] and t3["a30_specialists"]
    assert t3["allowed_specialists"] == ["plutus", "themis", "lyra", "hera", "vera"]
    assert not t3["fairies_cluster"] and not t3["all_unlocked"]

    t4 = atp.get_tier_capabilities("fairies")
    assert all(
        t4[k] is True
        for k in (
            "hearth_openaw",
            "aithersearch_local",
            "opencopilot",
            "hydra_business",
            "a30_specialists",
            "fairies_cluster",
            "neuralnet_universe",
            "all_unlocked",
        )
    )

    payload = atp.build_tiers_payload(cfg={"ui_shell": "hearth"})
    assert payload["capabilities"]["tier"] == "hearth"
    assert payload["capabilities"]["opencopilot"] is False


# ── 6. Cross-File Hygiene & Zero Owner Leaks ────────────────────────────────


def test_wave3_pillar1_files_hygiene_and_malloc_arena():
    owner_home_marker = "/home/" + "wz" + "ns"
    for fname in (
        "awnix_a30_search_bridge.py",
        "awnix_tier_profiles.py",
        "awnix-aithersearch",
        "awnix-palette",
        "awnix-uprize-desktop",
    ):
        txt = (LINUX_DIR / fname).read_text(encoding="utf-8")
        assert "\r\n" not in txt, f"CRLF found in {fname}"
        assert owner_home_marker not in txt, f"Owner home path leaked in {fname}"
        assert not re.search(r"100\.64\.0\.[1-9]\b", txt), f"Private tailnet IP leaked in {fname}"
    bridge_txt = (LINUX_DIR / "awnix_a30_search_bridge.py").read_text(encoding="utf-8")
    assert "#8b5cf6" not in bridge_txt.lower(), "Banned neon-violet hex #8b5cf6 found in awnix_a30_search_bridge.py"
    for fname in ("awnix_a30_search_bridge.py", "awnix-aithersearch"):
        txt = (LINUX_DIR / fname).read_text(encoding="utf-8")
        assert "MALLOC_ARENA_MAX" in txt
        assert not re.search(r"\bAether\b", txt, re.IGNORECASE), f"Aether typo in {fname}"
