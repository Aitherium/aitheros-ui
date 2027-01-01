"""Unit & live loopback HTTP parity tests for awnix-hearth-desktop (:47942).

Verifies full 4-OS API parity with awnix-uprize-desktop (:47940):
  - GET  /api/tier/capabilities (canonical 4-tier progressive ladder)
  - GET  /api/trinity/status, /api/opencopilot/status, /api/openaw/status
  - POST /api/opencopilot/dispatch (tier-gated + secret-scrubbed)
  - GET  /api/aithersearch/health, POST /api/aithersearch/ask, POST /api/a30/ask
  - GET  /api/awpack/status, POST /api/awpack/{check,upgrade,hold,rollback}
  - GET  /api/awcode/status, POST /api/awcode/launch
  - Strict loopback Host/Origin/Sec-Fetch-Site 403, Content-Type 415, 413, 405, and 400 validation guards
"""
from __future__ import annotations

import ast
import http.client
import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_script(mod_name: str, filename: str) -> Any:
    path = LINUX_DIR / filename
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _raw_http(
    port: int,
    method: str,
    path: str,
    *,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10.0)
    try:
        hdrs: Dict[str, str] = {"Host": f"127.0.0.1:{port}"}
        if headers:
            hdrs.update(headers)
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_hdrs, raw
    finally:
        conn.close()


def _http_json(
    port: int,
    method: str,
    path: str,
    *,
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, Any], Dict[str, str]]:
    hdrs: Dict[str, str] = {}
    body_bytes: Optional[bytes] = None
    if payload is not None:
        body_bytes = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    status, resp_hdrs, raw = _raw_http(port, method, path, body=body_bytes, headers=hdrs)
    doc: Dict[str, Any] = json.loads(raw.decode("utf-8")) if raw.strip() else {}
    return status, doc, resp_hdrs


def _write_desktop_tier(home: Path, ui_shell: str) -> None:
    cfg_dir = home / ".config" / "awnix"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "desktop.json").write_text(
        json.dumps({"ui_shell": ui_shell}),
        encoding="utf-8",
    )


def test_hearth_tier_capabilities_4_tier_ladder_http(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    hearth = _load_script("awnix_hearth_parity_tier_test", "awnix-hearth-desktop")
    _write_desktop_tier(tmp_path, "hearth")

    srv = hearth.HearthLocalWebServer(
        web_dir=None,
        port=0,
        state_path=tmp_path / "seed.json",
        spaces_dir=tmp_path / "spaces",
        home=tmp_path,
    )
    srv.start()
    try:
        # 1. Default active tier reads desktop.json ("hearth")
        code0, doc0, _ = _http_json(srv.port, "GET", "/api/tier/capabilities")
        assert code0 == 200 and doc0["ok"] is True
        assert doc0["tier"] == "hearth"
        assert doc0["active_tier"] == "hearth"
        assert doc0["order"] == ["hearth", "aitheros", "uprizeos", "fairies"]
        assert set(doc0["ladder"].keys()) == {"hearth", "aitheros", "uprizeos", "fairies"}

        # 2. Switch desktop.json -> aitheros and verify active_tier tracks live
        _write_desktop_tier(tmp_path, "aitheros")
        code1, doc1, _ = _http_json(srv.port, "GET", "/api/tier/capabilities")
        assert code1 == 200 and doc1["tier"] == "aitheros" and doc1["active_tier"] == "aitheros"
        assert doc1["capabilities"]["opencopilot"] is True
        assert doc1["capabilities"]["a30_specialists"] is False

        # 3. Query all 4 canonical tiers (including aliases)
        for alias, exp_tier, exp_oc, exp_hydra, exp_a30, exp_fairies, exp_all in (
            ("homeos", "hearth", False, False, False, False, False),
            ("aitheros", "aitheros", True, False, False, False, False),
            ("uprize", "uprizeos", True, True, True, False, False),
            ("fairies", "fairies", True, True, True, True, True),
        ):
            st, td, _ = _http_json(srv.port, "GET", f"/api/tier/capabilities?tier={alias}")
            assert st == 200 and td["ok"] is True and td["tier"] == exp_tier
            caps = td["capabilities"]
            assert caps["hearth_openaw"] is True
            assert caps["aithersearch_local"] is True
            assert caps["opencopilot"] is exp_oc
            assert caps["hydra_business"] is exp_hydra
            assert caps["a30_specialists"] is exp_a30
            assert caps["fairies_cluster"] is exp_fairies
            assert caps["all_unlocked"] is exp_all
    finally:
        srv.stop()


def test_hearth_trinity_opencopilot_and_openaw_status_http(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    hearth = _load_script("awnix_hearth_parity_trinity_test", "awnix-hearth-desktop")
    _write_desktop_tier(tmp_path, "hearth")

    (tmp_path / ".aither").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".aither" / "workspace.json").write_text(
        json.dumps({"slug": "hearth-lab", "name": "Hearth Lab"}),
        encoding="utf-8",
    )
    (tmp_path / ".aither" / "auth.json").write_text(
        json.dumps({"access_token": "tok_never_leak_hearth_999", "email": "ops@example.com"}),
        encoding="utf-8",
    )

    srv = hearth.HearthLocalWebServer(
        web_dir=None,
        port=0,
        state_path=tmp_path / "seed.json",
        spaces_dir=tmp_path / "spaces",
        home=tmp_path,
    )
    srv.start()
    try:
        # Tier 1 HomeOS: Hearth + AitherSearch only
        c1, d1, _ = _http_json(srv.port, "GET", "/api/trinity/status?tier=homeos&force=1")
        assert c1 == 200 and d1["ok"] is True and d1["tier"] == "hearth"
        assert d1["capabilities"]["openaw"] is True
        assert d1["capabilities"]["aithersearch"] is True
        assert d1["capabilities"]["opencopilot"] is False
        assert d1["capabilities"]["a30_specialists"] is False
        assert d1["pillars"]["a30"]["specialists"] == []

        # Tier 2 AitherOS: adds openCopilot
        c2, d2, _ = _http_json(srv.port, "GET", "/api/trinity/status?tier=aitheros&force=1")
        assert c2 == 200 and d2["tier"] == "aitheros"
        assert d2["capabilities"]["opencopilot"] is True
        assert d2["capabilities"]["a30_specialists"] is False

        # Tier 3 UprizeOS: adds Hydra Business + 5 a30 specialists
        c3, d3, _ = _http_json(srv.port, "GET", "/api/trinity/status?tier=uprizeos&force=1")
        assert c3 == 200 and d3["tier"] == "uprizeos"
        assert d3["capabilities"]["hydra_business"] is True
        assert d3["capabilities"]["a30_specialists"] is True
        assert len(d3["pillars"]["a30"]["specialists"]) == 5

        # Tier 4 FAIRIES: all unlocked
        c4, d4, _ = _http_json(srv.port, "GET", "/api/trinity/status?tier=fairies&force=1")
        assert c4 == 200 and d4["tier"] == "fairies"
        assert d4["capabilities"]["all_unlocked"] is True

        # openAW status returns workspace without leaking access_token
        c_oa, d_oa, _ = _http_json(srv.port, "GET", "/api/openaw/status?force=1")
        assert c_oa == 200 and d_oa["ok"] is True and d_oa["workspace"] == "hearth-lab"
        assert "tok_never_leak_hearth_999" not in json.dumps(d_oa)

        # openCopilot status & dispatch tier gating
        c_oc1, d_oc1, _ = _http_json(srv.port, "GET", "/api/opencopilot/status?tier=hearth&force=1")
        assert c_oc1 == 200 and d_oc1["tier_allowed"] is False

        c_oc2, d_oc2, _ = _http_json(srv.port, "GET", "/api/opencopilot/status?tier=aitheros&force=1")
        assert c_oc2 == 200 and d_oc2["tier_allowed"] is True

        c_dp_lock, d_dp_lock, _ = _http_json(
            srv.port,
            "POST",
            "/api/opencopilot/dispatch",
            payload={"prompt": "Audit PR", "lane": "pr-verify", "tier": "hearth"},
        )
        assert c_dp_lock == 403 and d_dp_lock["error"] == "tier_locked"

        c_dp_ok, d_dp_ok, _ = _http_json(
            srv.port,
            "POST",
            "/api/opencopilot/dispatch",
            payload={
                "prompt": "Verify diff with api_key=sk-secret999888777",
                "lane": "pr-verify",
                "tier": "aitheros",
            },
        )
        assert c_dp_ok == 200 and d_dp_ok["ok"] is True and d_dp_ok["lane"] == "pr-verify"
        assert "sk-secret999888777" not in json.dumps(d_dp_ok)
    finally:
        srv.stop()


def test_hearth_aithersearch_and_a30_5_specialist_http_parity(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    srch = _load_script("awnix_aithersearch_hearth_parity_mod", "awnix-aithersearch")
    ab = _load_script("awnix_a30_bridge_hearth_parity_mod", "awnix_a30_search_bridge.py")
    hearth = _load_script("awnix_hearth_parity_a30_test", "awnix-hearth-desktop")
    _write_desktop_tier(tmp_path, "hearth")

    engine = srch.LocalSearchEngine(offline_mode=True)
    s_srv = ThreadingHTTPServer(("127.0.0.1", 0), srch._make_handler(engine))
    s_port = s_srv.server_address[1]
    threading.Thread(target=s_srv.serve_forever, daemon=True).start()

    monkeypatch.setattr(hearth, "AITHERSEARCH_URL", f"http://127.0.0.1:{s_port}")
    monkeypatch.setattr(hearth, "_A30_SEARCH_BRIDGE_MOD", ab)

    srv = hearth.HearthLocalWebServer(
        web_dir=None,
        port=0,
        state_path=tmp_path / "seed.json",
        spaces_dir=tmp_path / "spaces",
        home=tmp_path,
    )
    srv.start()
    try:
        # 1. GET /api/aithersearch/health
        st_h, health, _ = _http_json(srv.port, "GET", "/api/aithersearch/health?force=1")
        assert st_h == 200 and health["ok"] is True and health["local_online"] is True
        assert len(health["specialists"]) == 5
        assert not re.search(r"100\.64\.0\.\d+", json.dumps(health))

        # 2. POST /api/aithersearch/ask: empty -> 400; hearth blocks a30 escalation; uprizeos enables it
        st_empty, bad, _ = _http_json(srv.port, "POST", "/api/aithersearch/ask", payload={"query": "   "})
        assert st_empty == 400 and bad["error"] == "query_required"

        st_q1, ans1, _ = _http_json(
            srv.port,
            "POST",
            "/api/aithersearch/ask",
            payload={"query": "Sovereign AI", "mode": "unified", "specialist": "lyra", "tier": "hearth", "escalate_to_a30": True},
        )
        assert st_q1 == 200 and ans1["ok"] is True and ans1["tier"] == "hearth"
        assert ans1["card"]["show_a30_specialists"] is False
        assert ans1["card"]["escalate_url"] == ""

        st_q3, ans3, _ = _http_json(
            srv.port,
            "POST",
            "/api/aithersearch/ask",
            payload={"query": "Sovereign AI", "mode": "unified", "specialist": "lyra", "tier": "uprizeos"},
        )
        assert st_q3 == 200 and ans3["ok"] is True and ans3["tier"] == "uprizeos"
        assert ans3["card"]["show_a30_specialists"] is True
        assert ans3["card"]["escalate_url"].startswith("https://a30.sh/")

        # 3. POST /api/a30/ask: empty -> 400; Tier 1/2 -> 403 tier_locked; Tier 3/4 -> 200
        st_a_bad, _, _ = _http_json(srv.port, "POST", "/api/a30/ask", payload={})
        assert st_a_bad == 400

        for locked_tier, exp_tid in (("hearth", "hearth"), ("homeos", "hearth"), ("aitheros", "aitheros")):
            st_lk, lk_res, _ = _http_json(
                srv.port,
                "POST",
                "/api/a30/ask",
                payload={"query": "SEC 10-K filings", "specialist": "plutus", "tier": locked_tier},
            )
            assert st_lk == 403
            assert lk_res["ok"] is False
            assert lk_res["error"] == "tier_locked"
            assert lk_res["required_tier"] == "uprizeos"
            assert lk_res["tier"] == exp_tid
            assert lk_res["capabilities"]["a30_specialists"] is False

        for unlocked_tier, exp_tid in (("uprizeos", "uprizeos"), ("fairies", "fairies")):
            st_ok, ok_res, _ = _http_json(
                srv.port,
                "POST",
                "/api/a30/ask",
                payload={"query": "SEC 10-K filings", "specialist": "plutus", "tier": unlocked_tier, "fallback_local": True},
            )
            assert st_ok == 200 and ok_res["ok"] is True
            assert ok_res["tier"] == exp_tid
            assert ok_res["specialist"] == "plutus"
            assert ok_res["escalate_url"].startswith("https://a30.sh/")
            assert ok_res["card"]["show_a30_specialists"] is True
    finally:
        srv.stop()
        s_srv.shutdown()
        s_srv.server_close()


def test_hearth_awpack_and_awcode_4_tier_http_parity(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    hearth = _load_script("awnix_hearth_parity_awpack_test", "awnix-hearth-desktop")
    _write_desktop_tier(tmp_path, "hearth")

    sample_snapshot = {
        "ok": True,
        "awpack_available": True,
        "repo_signed_verified": True,
        "repos": [{"id": "aitherium-official", "enabled": True, "synced": True}],
        "packages": [
            {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.0.0", "available_version": "1.1.0"},
            {"name": "awdk", "kind": "brick", "installed_version": "0.9.0", "available_version": "0.10.0"},
            {"name": "awcode", "kind": "app", "installed_version": "0.1.0", "available_version": "0.2.0"},
        ],
        "updates": [
            {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.0.0", "available_version": "1.1.0", "is_upgrade": True},
            {"name": "awdk", "kind": "brick", "installed_version": "0.9.0", "available_version": "0.10.0", "is_upgrade": True},
            {"name": "awcode", "kind": "app", "installed_version": "0.1.0", "available_version": "0.2.0", "is_upgrade": True},
        ],
        "updates_count": 3,
        "holds": {},
    }
    fake_mgr = SimpleNamespace(
        get_awpack_status=lambda **_kw: dict(sample_snapshot),
        check_updates=lambda **_kw: dict(sample_snapshot),
        upgrade_packages=lambda **kw: {
            "ok": True,
            "applied_count": 1,
            "mode": "plan" if kw.get("dry_run") else "apply",
            "packages": kw.get("packages") or [],
        },
        hold_package=lambda pkg, **kw: {"ok": True, "package": pkg, "held": bool(kw.get("hold", True))},
        rollback_package=lambda pkg, **kw: {"ok": True, "package": pkg, "dry_run": bool(kw.get("dry_run", False))},
    )
    monkeypatch.setattr(hearth, "_AWPACK_MANAGER_MOD", fake_mgr)

    spawned_cmds: list[list[str]] = []
    srv = hearth.HearthLocalWebServer(
        web_dir=None,
        port=0,
        state_path=tmp_path / "seed.json",
        spaces_dir=tmp_path / "spaces",
        home=tmp_path,
        on_action=lambda argv: (spawned_cmds.append(list(argv)), True)[1],
    )
    srv.start()
    try:
        # Tier 1 HomeOS: safe OS/UI update check ONLY; stack mutations + awcode locked (403)
        c_h_st, d_h_st, _ = _http_json(srv.port, "GET", "/api/awpack/status?tier=hearth")
        assert c_h_st == 200 and d_h_st["ok"] is True
        assert d_h_st["tier"] == "hearth" and d_h_st["tier_scope"] == "os_ui_only"
        assert d_h_st["full_stack_allowed"] is False and d_h_st["awcode_allowed"] is False
        assert [p["name"] for p in d_h_st["packages"]] == ["aitheros-ui"]
        assert [u["name"] for u in d_h_st["updates"]] == ["aitheros-ui"]

        c_h_chk, d_h_chk, _ = _http_json(srv.port, "POST", "/api/awpack/check", payload={"tier": "hearth", "sync": True})
        assert c_h_chk == 200 and d_h_chk["tier_scope"] == "os_ui_only"
        assert [u["name"] for u in d_h_chk["updates"]] == ["aitheros-ui"]

        c_h_awc, d_h_awc, _ = _http_json(srv.port, "GET", "/api/awcode/status?tier=hearth")
        assert c_h_awc == 200 and d_h_awc["allowed"] is False and d_h_awc["mode"] == "tier_locked"

        for locked_path, payload in (
            ("/api/awpack/upgrade", {"tier": "hearth", "package": "awdk"}),
            ("/api/awpack/hold", {"tier": "hearth", "package": "awdk"}),
            ("/api/awpack/rollback", {"tier": "hearth", "package": "awdk"}),
            ("/api/awcode/launch", {"tier": "hearth", "action": "launch"}),
        ):
            c_lk, d_lk, _ = _http_json(srv.port, "POST", locked_path, payload=payload)
            assert c_lk == 403 and d_lk["error"] == "tier_locked" and d_lk["required_tier"] == "aitheros"

        # Tiers 2, 3, 4: full aw* stack + awcode unlocked
        for tier in ("aitheros", "uprizeos", "fairies"):
            c_st, d_st, _ = _http_json(srv.port, "GET", f"/api/awpack/status?tier={tier}")
            assert c_st == 200 and d_st["tier"] == tier and d_st["tier_scope"] == "full_stack"
            assert d_st["full_stack_allowed"] is True and d_st["awcode_allowed"] is True
            assert len(d_st["packages"]) == 3 and isinstance(d_st["awcode"], dict)

            c_up, d_up, _ = _http_json(
                srv.port,
                "POST",
                "/api/awpack/upgrade",
                payload={"tier": tier, "package": "awcode", "packages": ["awcode"], "apply": True, "execute": True},
            )
            assert c_up == 200 and d_up["ok"] is True and d_up["mode"] == "apply"

            c_hd, d_hd, _ = _http_json(
                srv.port, "POST", "/api/awpack/hold", payload={"tier": tier, "package": "awdk", "hold": True}
            )
            assert c_hd == 200 and d_hd["ok"] is True and d_hd["held"] is True

            c_uh, d_uh, _ = _http_json(
                srv.port, "POST", "/api/awpack/hold", payload={"tier": tier, "package": "awdk", "action": "unhold"}
            )
            assert c_uh == 200 and d_uh["ok"] is True and d_uh["held"] is False

            c_rb, d_rb, _ = _http_json(
                srv.port, "POST", "/api/awpack/rollback", payload={"tier": tier, "package": "awdk", "dry_run": True}
            )
            assert c_rb == 200 and d_rb["ok"] is True and d_rb["dry_run"] is True

            c_as, d_as, _ = _http_json(srv.port, "GET", f"/api/awcode/status?tier={tier}")
            assert c_as == 200 and d_as["allowed"] is True and d_as["tier"] == tier

            before_spawn = len(spawned_cmds)
            c_lc, d_lc, _ = _http_json(
                srv.port,
                "POST",
                "/api/awcode/launch",
                payload={"tier": tier, "action": "launch", "workspace": "default", "new_window": True},
            )
            assert c_lc == 200 and d_lc["ok"] is True and d_lc["tier"] == tier
            assert len(spawned_cmds) == before_spawn + 1
            assert "--cwd" not in spawned_cmds[-1]
    finally:
        srv.stop()


def test_hearth_awpack_live_real_manager_end_to_end(tmp_path: Path, monkeypatch) -> None:
    """End-to-end HTTP integration with real sibling awnix_awpack_manager.py (zero mock manager)."""
    if not (LINUX_DIR / "awnix_awpack_manager.py").is_file():
        pytest.skip("awnix_awpack_manager.py not present")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    hearth = _load_script("awnix_hearth_parity_real_awpack", "awnix-hearth-desktop")

    state_p = tmp_path / ".aither" / "state" / "awpack-updates.json"
    state_p.parent.mkdir(parents=True)
    state_p.write_text(
        json.dumps({
            "schema_version": 1,
            "awpack_available": True,
            "repo_signed_verified": True,
            "repos": [{"id": "aitherium-official", "enabled": True, "synced": True}],
            "packages": [
                {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.0.0", "available_version": "1.0.1"},
                {"name": "awdk", "kind": "brick", "installed_version": "0.5.0", "available_version": "0.6.0"},
            ],
            "updates": [
                {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.0.0", "available_version": "1.0.1", "is_upgrade": True},
                {"name": "awdk", "kind": "brick", "installed_version": "0.5.0", "available_version": "0.6.0", "is_upgrade": True},
            ],
            "updates_count": 2,
            "holds": {},
        }),
        encoding="utf-8",
    )

    srv = hearth.HearthLocalWebServer(
        web_dir=None,
        port=0,
        state_path=tmp_path / "seed.json",
        spaces_dir=tmp_path / "spaces",
        home=tmp_path,
    )
    srv.start()
    try:
        c_h, d_h, _ = _http_json(srv.port, "GET", "/api/awpack/status?tier=hearth")
        assert c_h == 200 and d_h["ok"] is True and d_h["tier_scope"] == "os_ui_only"
        assert [p["name"] for p in d_h["packages"]] == ["aitheros-ui"]

        c_a, d_a, _ = _http_json(srv.port, "GET", "/api/awpack/status?tier=aitheros")
        assert c_a == 200 and d_a["ok"] is True and d_a["tier_scope"] == "full_stack"
        assert {p["name"] for p in d_a["packages"]} == {"aitheros-ui", "awdk"}
        assert d_a["awcode_allowed"] is True
    finally:
        srv.stop()


def test_hearth_parity_security_guards_403_415_405_400_413(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    hearth = _load_script("awnix_hearth_parity_sec_test", "awnix-hearth-desktop")
    _write_desktop_tier(tmp_path, "aitheros")

    srv = hearth.HearthLocalWebServer(
        web_dir=None,
        port=0,
        state_path=tmp_path / "seed.json",
        spaces_dir=tmp_path / "spaces",
        home=tmp_path,
    )
    srv.start()
    try:
        # 1. DNS-rebinding Host header rejected with 403 across GET, POST, OPTIONS
        for method, path in (
            ("GET", "/api/tier/capabilities"),
            ("GET", "/api/trinity/status"),
            ("GET", "/api/awpack/status"),
            ("GET", "/api/awcode/status"),
            ("POST", "/api/a30/ask"),
            ("POST", "/api/awpack/upgrade"),
            ("OPTIONS", "/api/trinity/status"),
        ):
            st, _, _ = _raw_http(
                srv.port,
                method,
                path,
                body=b"{}" if method == "POST" else None,
                headers={"Host": f"evil.example:{srv.port}", "Content-Type": "application/json"},
            )
            assert st == 403, f"Expected 403 Forbidden host for {method} {path}, got {st}"

        # 2. Cross-origin Origin & Sec-Fetch-Site: cross-site rejected with 403 on BOTH GET and POST
        for method, path in (
            ("GET", "/api/tier/capabilities"),
            ("GET", "/api/trinity/status"),
            ("GET", "/api/awpack/status"),
            ("GET", "/api/awcode/status"),
            ("POST", "/api/a30/ask"),
            ("POST", "/api/awpack/check"),
            ("POST", "/api/awcode/launch"),
            ("OPTIONS", "/api/awpack/status"),
        ):
            st_o, _, _ = _raw_http(
                srv.port,
                method,
                path,
                body=b"{}" if method == "POST" else None,
                headers={"Origin": "https://evil.example", "Content-Type": "application/json"},
            )
            assert st_o == 403, f"Expected 403 cross-origin for {method} {path}, got {st_o}"

            st_s, _, _ = _raw_http(
                srv.port,
                method,
                path,
                body=b"{}" if method == "POST" else None,
                headers={"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"},
            )
            assert st_s == 403, f"Expected 403 cross-site for {method} {path}, got {st_s}"

        # 3. Trusted loopback Origin succeeds with matching CORS header
        loopback_origin = f"http://127.0.0.1:{srv.port}"
        st_ok, doc_ok, hdrs_ok = _http_json(
            srv.port, "GET", "/api/tier/capabilities", headers={"Origin": loopback_origin}
        )
        assert st_ok == 200 and doc_ok["ok"] is True
        assert hdrs_ok.get("access-control-allow-origin") == loopback_origin

        st_opt, hdrs_opt, _ = _raw_http(
            srv.port, "OPTIONS", "/api/awpack/status", headers={"Origin": loopback_origin}
        )
        assert st_opt == 204 and hdrs_opt.get("access-control-allow-origin") == loopback_origin

        # 4. Content-Type 415 enforcement on POST parity endpoints
        for path, ct in (
            ("/api/a30/ask", "text/plain"),
            ("/api/awpack/check", "application/x-www-form-urlencoded"),
            ("/api/awpack/upgrade", "text/plain; charset=utf-8"),
            ("/api/awcode/launch", ""),
        ):
            hdrs = {"Content-Type": ct} if ct else {}
            st_415, _, raw_415 = _raw_http(srv.port, "POST", path, body=b'{"query":"hi"}', headers=hdrs)
            assert st_415 == 415, f"Expected 415 for POST {path} Content-Type={ct!r}, got {st_415}"
            assert json.loads(raw_415.decode("utf-8"))["error"] == "json_required"

        # 5. Payload size limit 413 on parity routes (> 16 KiB)
        oversized = json.dumps({"query": "x" * 20000}).encode("utf-8")
        st_413, _, raw_413 = _raw_http(
            srv.port, "POST", "/api/a30/ask", body=oversized, headers={"Content-Type": "application/json"}
        )
        assert st_413 == 413 and json.loads(raw_413.decode("utf-8"))["error"] == "payload_too_large"

        # 6. CLI flag injection / bad package names rejected with 400
        for bad_pkg in ("--config=/tmp/evil", "-f", "awdk;rm -rf /", "../etc/passwd"):
            for mut_path in ("/api/awpack/upgrade", "/api/awpack/hold", "/api/awpack/rollback"):
                st_b, d_b, _ = _http_json(
                    srv.port, "POST", mut_path, payload={"tier": "aitheros", "package": bad_pkg}
                )
                assert st_b == 400 and d_b["error"] == "invalid_package"

        # 7. HTTP method guards (405)
        for bad_m, path in (
            ("POST", "/api/tier/capabilities"),
            ("POST", "/api/trinity/status"),
            ("POST", "/api/awpack/status"),
            ("POST", "/api/awcode/status"),
            ("POST", "/api/aithersearch/health"),
            ("GET", "/api/a30/ask"),
            ("GET", "/api/aithersearch/ask"),
            ("GET", "/api/opencopilot/dispatch"),
            ("GET", "/api/awpack/check"),
            ("GET", "/api/awpack/upgrade"),
            ("GET", "/api/awpack/hold"),
            ("GET", "/api/awpack/rollback"),
            ("GET", "/api/awcode/launch"),
            ("PATCH", "/api/awpack/status"),
            ("DELETE", "/api/trinity/status"),
        ):
            st_405, _, raw_405 = _raw_http(
                srv.port,
                bad_m,
                path,
                body=b"{}" if bad_m in ("POST", "PATCH") else None,
                headers={"Content-Type": "application/json"} if bad_m in ("POST", "PATCH") else None,
            )
            assert st_405 == 405, f"Expected 405 for {bad_m} {path}, got {st_405}"
            assert json.loads(raw_405.decode("utf-8"))["error"] == "method_not_allowed"
    finally:
        srv.stop()


def test_hearth_parity_hygiene_and_ruff_f821() -> None:
    hearth_bin = LINUX_DIR / "awnix-hearth-desktop"
    test_file = Path(__file__).resolve()
    owner_home_marker = "/" + "home" + "/" + "wz" + "ns"

    for p in (hearth_bin, test_file):
        raw = p.read_bytes()
        assert b"\r" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert owner_home_marker not in txt, f"Hardcoded owner home path leaked in {p}"
        assert not re.search(r"100\.64\.0\.[1-9]\b", txt), f"Private tailnet IP leaked in {p}"
        ast.parse(txt, filename=str(p))

    ruff = shutil.which("ruff")
    if ruff:
        chk = subprocess.run(
            [ruff, "check", "--select", "F821,F822,F823", str(hearth_bin), str(test_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert chk.returncode == 0, f"ruff F821/F822/F823 failed:\n{chk.stdout}\n{chk.stderr}"
