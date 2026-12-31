"""Unit & contract tests for Sovereign Trinity Bridge (awnix_platform_bridge) and Control Center Sovereign Engines strip."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
BRIDGE_PATH = LINUX_DIR / "awnix_platform_bridge.py"
CC_PATH = LINUX_DIR / "awnix-control-center"

DISALLOWED_SPRAWL_RADII_PX = {4, 5, 7, 9, 10, 11, 13, 14, 15, 18}


def _load_mod(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


# =============================================================================
# 1. awnix_platform_bridge.py — Sovereign Trinity Routes, Dispatch & 4-Tier Ladder
# =============================================================================


def test_trinity_bridge_routes_registered_and_offline_safe(tmp_path, monkeypatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load_mod("awnix_platform_bridge_trinity_test", BRIDGE_PATH)

    for route in (
        "/api/trinity/status",
        "/api/opencopilot/status",
        "/api/opencopilot/dispatch",
        "/api/openaw/status",
    ):
        assert br.is_bridge_route(route) is True, f"Route missing from BRIDGE_ROUTE_PATHS: {route}"

    # Write workspace + auth (with a secret token that MUST NEVER leak)
    (tmp_path / ".aither").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".aither" / "workspace.json").write_text(
        json.dumps({"slug": "acme-lab", "name": "Acme Lab"}),
        encoding="utf-8",
    )
    (tmp_path / ".aither" / "auth.json").write_text(
        json.dumps({"access_token": "tok_super_secret_never_leak", "email": "ops@example.com"}),
        encoding="utf-8",
    )

    code_oa, doc_oa = br.dispatch_bridge_http("GET", "/api/openaw/status?force=1", home=tmp_path)
    assert code_oa == 200
    assert doc_oa["ok"] is True
    assert doc_oa["workspace"] == "acme-lab"
    assert doc_oa["signed_in"] is True
    assert "tok_super_secret_never_leak" not in json.dumps(doc_oa)

    code_oc, doc_oc = br.dispatch_bridge_http("GET", "/api/opencopilot/status?force=1", home=tmp_path)
    assert code_oc == 200
    assert doc_oc["ok"] is True
    assert doc_oc["domain"] == "opencopilot.dev"
    assert len(doc_oc["lanes"]) == 5
    assert doc_oc["cost_usd"] == 0.0

    # Dispatch validation
    code_bad, doc_bad = br.dispatch_bridge_http("POST", "/api/opencopilot/dispatch", body={"prompt": "   "}, home=tmp_path)
    assert code_bad == 400 and doc_bad["ok"] is False

    code_lane, doc_lane = br.dispatch_bridge_http(
        "POST", "/api/opencopilot/dispatch", body={"prompt": "Review PR", "lane": "invalid-lane"}, home=tmp_path
    )
    assert code_lane == 400 and doc_lane["error"] == "invalid_lane"

    # Offline local queue fallback (safe, $0, persists 0600 job file with inline secrets scrubbed)
    code_q, doc_q = br.dispatch_bridge_http(
        "POST",
        "/api/opencopilot/dispatch",
        body={
            "prompt": "Verify PR diff hygiene with api_key=sk-testsecret999999999 and Bearer tok_secret_abc12345",
            "lane": "pr-verify",
            "workspace": "acme-lab",
        },
        home=tmp_path,
    )
    assert code_q == 200
    assert doc_q["ok"] is True
    assert doc_q["lane"] == "pr-verify"
    assert doc_q["status"] == "queued"
    assert doc_q["cost_usd"] == 0.0
    assert doc_q["answer"]
    q_file = tmp_path / ".aither" / "opencopilot_queue" / f"{doc_q['job_id']}.json"
    assert q_file.is_file()
    q_disk = q_file.read_text(encoding="utf-8")
    assert "sk-testsecret999999999" not in q_disk
    assert "tok_secret_abc12345" not in q_disk
    assert "[REDACTED]" in q_disk


def test_trinity_opencopilot_live_probe_and_secret_scrubbing(tmp_path):
    br = _load_mod("awnix_platform_bridge_trinity_test", BRIDGE_PATH)

    def fake_probe(url: str, timeout: float) -> Tuple[bool, int, Dict[str, Any], Optional[str]]:
        if url.endswith("/v1/models"):
            return True, 200, {"data": [{"id": "aitherzeal-35b-engineer"}]}, None
        if url.endswith("/v1/chat/completions"):
            return (
                True,
                200,
                {
                    "choices": [{"message": {"content": "PR hygiene verified: 0 leaks, all tests green."}}],
                    "api_key": "sk-must-be-scrubbed",
                    "token": "secret-token-drop",
                },
                None,
            )
        if url.endswith(":8362/health") or url.endswith(":8224/health") or url.endswith(":8114/health"):
            return True, 200, {"ok": True}, None
        return False, 0, {}, "offline"

    oc_status = br.get_opencopilot_status(force=True, home=tmp_path, probe_fn=fake_probe)
    assert oc_status["status"] == "live"
    assert oc_status["local_silicon_live"] is True
    assert oc_status["active_model"] == "aitherzeal-35b-engineer"

    code, doc = br.dispatch_bridge_http(
        "POST",
        "/api/opencopilot/dispatch",
        body={"prompt": "Audit diff", "lane": "pr-verify", "repo": "uprizeos"},
        home=tmp_path,
        probe_fn=fake_probe,
    )
    assert code == 200
    assert doc["ok"] is True
    assert doc["status"] == "completed"
    assert doc["method"] == "opencopilot-sovereign-live"
    assert "PR hygiene verified" in doc["answer"]
    dumped = json.dumps(doc)
    assert "sk-must-be-scrubbed" not in dumped
    assert "secret-token-drop" not in dumped

    # Direct dispatch_opencopilot helper also succeeds with mocked live silicon
    code_dp, doc_dp = br.dispatch_opencopilot(
        "Check types",
        lane="sovereign",
        tier="aitheros",
        home=tmp_path,
        probe_fn=fake_probe,
    )
    assert code_dp == 200 and doc_dp["ok"] is True


def test_trinity_bridge_enforces_canonical_4_tier_ladder(tmp_path, monkeypatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    br = _load_mod("awnix_platform_bridge_trinity_test", BRIDGE_PATH)

    # Tier 1 · HomeOS
    c1, d1 = br.dispatch_bridge_http("GET", "/api/trinity/status?tier=homeos&force=1", home=tmp_path)
    assert c1 == 200 and d1["tier"] == "hearth"
    assert d1["capabilities"]["openaw"] is True
    assert d1["capabilities"]["aithersearch"] is True
    assert d1["capabilities"]["opencopilot"] is False
    assert d1["capabilities"]["hydra_business"] is False
    assert d1["capabilities"]["a30_specialists"] is False
    assert d1["capabilities"]["fairies_hpc"] is False
    assert [e["id"] for e in d1["engines"]] == ["openaw", "a30"]
    assert d1["pillars"]["a30"]["name"] == "AitherSearch"
    assert d1["pillars"]["a30"]["specialists"] == []

    # Tier 2 · AitherOS
    c2, d2 = br.dispatch_bridge_http("GET", "/api/trinity/status?tier=aitheros&force=1", home=tmp_path)
    assert c2 == 200 and d2["tier"] == "aitheros"
    assert d2["capabilities"]["opencopilot"] is True
    assert d2["capabilities"]["hydra_business"] is False
    assert d2["capabilities"]["a30_specialists"] is False
    assert [e["id"] for e in d2["engines"]] == ["openaw", "opencopilot", "a30"]
    assert d2["pillars"]["a30"]["name"] == "AitherSearch"

    # Tier 3 · UprizeOS
    c3, d3 = br.dispatch_bridge_http("GET", "/api/trinity/status?tier=uprize&force=1", home=tmp_path)
    assert c3 == 200 and d3["tier"] == "uprizeos"
    assert d3["capabilities"]["opencopilot"] is True
    assert d3["capabilities"]["hydra_business"] is True
    assert d3["capabilities"]["a30_specialists"] is True
    assert d3["capabilities"]["fairies_hpc"] is False
    assert len(d3["pillars"]["a30"]["specialists"]) == 5

    # Tier 4 · Fairies
    c4, d4 = br.dispatch_bridge_http("GET", "/api/trinity/status?tier=fairies&force=1", home=tmp_path)
    assert c4 == 200 and d4["tier"] == "fairies"
    assert d4["capabilities"]["fairies_hpc"] is True
    assert d4["capabilities"]["all_unlocked"] is True

    # API-boundary 403 tier_locked on POST /api/opencopilot/dispatch for HomeOS (Tier 1)
    c_lock, d_lock = br.dispatch_bridge_http(
        "POST",
        "/api/opencopilot/dispatch",
        body={"prompt": "Audit diff", "lane": "pr-verify", "tier": "hearth"},
        home=tmp_path,
    )
    assert c_lock == 403
    assert d_lock["ok"] is False
    assert d_lock["error"] == "tier_locked"
    assert d_lock["required_tier"] == "aitheros"
    assert d_lock["tier"] == "hearth"

    c_st_lock, d_st_lock = br.dispatch_bridge_http("GET", "/api/opencopilot/status?tier=homeos&force=1", home=tmp_path)
    assert c_st_lock == 200
    assert d_st_lock["tier"] == "hearth"
    assert d_st_lock["tier_allowed"] is False

    # Unlocks cleanly on Tier 2 AitherOS, Tier 3 UprizeOS, Tier 4 Fairies
    for unlocked_tier in ("aitheros", "uprizeos", "fairies"):
        c_u, d_u = br.dispatch_bridge_http(
            "POST",
            "/api/opencopilot/dispatch",
            body={"prompt": "Check types", "lane": "sovereign", "tier": unlocked_tier},
            home=tmp_path,
        )
        assert c_u == 200 and d_u["ok"] is True, f"openCopilot should unlock on {unlocked_tier}"


# =============================================================================
# 2. awnix-control-center — Sovereign Engines Strip, 4-Tier Ladder & DarkGlass CSS
# =============================================================================


def test_control_center_sovereign_engines_strip_tier_ladder_and_launchers(tmp_path, monkeypatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    cc = _load_mod("awnix_cc_trinity_test", CC_PATH)

    # 4-tier progressive visibility
    assert cc.visible_sovereign_engine_ids("hearth") == ["openaw", "a30"]
    assert cc.visible_sovereign_engine_ids("homeos") == ["openaw", "a30"]
    assert cc.visible_sovereign_engine_ids("aitheros") == ["openaw", "opencopilot", "a30"]
    assert cc.visible_sovereign_engine_ids("uprizeos") == ["openaw", "opencopilot", "a30"]
    assert cc.visible_sovereign_engine_ids("fairies") == ["openaw", "opencopilot", "a30"]

    # Default telemetry carries sovereign_engines with zero hidden subprocesses
    default_t = cc._default_telemetry()
    assert "sovereign_engines" in default_t
    assert "engines" in default_t["sovereign_engines"]

    # Collect with mocked bridge status
    class _FakeBridge:
        @staticmethod
        def get_sovereign_trinity_status(*, tier=None, home=None):
            return {
                "pillars": {
                    "openaw": {"status": "live", "detail": "Workspace connected"},
                    "opencopilot": {"status": "live", "detail": "Local Fusion active"},
                    "a30": {"status": "live", "local_online": True, "detail": "Local AitherSearch online"},
                }
            }

    st_home = cc.collect_sovereign_engines_status(tier="hearth", home=tmp_path, bridge_mod=_FakeBridge)
    assert st_home["visible_ids"] == ["openaw", "a30"]
    assert st_home["engines"]["a30"]["name"] == "AitherSearch"
    assert st_home["engines"]["a30"]["state_label"] == "Local"

    st_uprize = cc.collect_sovereign_engines_status(tier="uprizeos", home=tmp_path, bridge_mod=_FakeBridge)
    assert st_uprize["visible_ids"] == ["openaw", "opencopilot", "a30"]
    assert st_uprize["engines"]["a30"]["name"] == "a30.sh / Search"
    assert st_uprize["engines"]["opencopilot"]["state_label"] == "Live"

    # 1-click launch resolver respects local bins & HomeOS gating
    local_bin = tmp_path / ".local" / "bin"
    local_bin.mkdir(parents=True)
    fake_search = local_bin / "awnix-aithersearch"
    fake_search.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    assert cc.resolve_sovereign_engine_launch_cmd("a30", home=tmp_path, which_fn=lambda _: None) == [str(fake_search)]
    assert cc.resolve_sovereign_engine_launch_cmd("opencopilot", tier="aitheros", home=tmp_path, which_fn=lambda _: None) == [
        "xdg-open",
        "https://opencopilot.dev",
    ]
    assert cc.resolve_sovereign_engine_launch_cmd("opencopilot", tier="hearth", home=tmp_path, which_fn=lambda _: None) == [
        "xdg-open",
        "https://www.openaw.org",
    ]
    # Tier-gated web fallback for "a30" when local binaries are absent
    empty_home = tmp_path / "no_bins"
    empty_home.mkdir()
    assert cc.resolve_sovereign_engine_launch_cmd("a30", tier="hearth", home=empty_home, which_fn=lambda _: None) == [
        "xdg-open",
        "https://www.openaw.org",
    ]
    assert cc.resolve_sovereign_engine_launch_cmd("a30", tier="aitheros", home=empty_home, which_fn=lambda _: None) == [
        "xdg-open",
        "https://www.openaw.org",
    ]
    assert cc.resolve_sovereign_engine_launch_cmd("a30", tier="uprizeos", home=empty_home, which_fn=lambda _: None) == [
        "xdg-open",
        "https://a30.sh",
    ]
    assert cc.resolve_sovereign_engine_launch_cmd("a30", tier="fairies", home=empty_home, which_fn=lambda _: None) == [
        "xdg-open",
        "https://a30.sh",
    ]


def test_control_center_css_and_hygiene_contracts():
    cc = _load_mod("awnix_cc_trinity_test", CC_PATH)
    css = cc.build_css(cc.resolve_theme_and_brand(home=Path("/nonexistent-trinity-home"))).decode("utf-8")

    for selector in (".cc-engines-strip", "button.cc-engine-pill", ".cc-engine-dot", ".cc-engine-name"):
        assert selector in css, f"Missing Sovereign Engines CSS selector {selector}"

    radii = [
        int(round(float(px)))
        for m in re.finditer(r"border-radius\s*:\s*([^;]+);", css, flags=re.IGNORECASE)
        for px in re.findall(r"(\d+(?:\.\d+)?)px", m.group(1))
    ]
    bad = [r for r in radii if r in DISALLOWED_SPRAWL_RADII_PX]
    assert not bad, f"Disallowed non-canonical border radii in Control Center CSS: {bad}"

    # Verify GTK4 CssProvider parses cleanly with 0 errors when PyGObject GTK4 is installed
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        errors = []
        prov = Gtk.CssProvider()
        prov.connect("parsing-error", lambda _p, _sec, err: errors.append(str(err)))
        if hasattr(prov, "load_from_string"):
            prov.load_from_string(css)
        else:
            prov.load_from_data(css.encode("utf-8"))
        assert not errors, f"GTK4 CSS parse errors: {errors}"
    except (ImportError, ValueError):
        pass

    # Hygiene: zero Aether typos, zero owner tailnet IPs/hosts (reuse canonical test_no_owner_leaks regexes)
    leak_mod = _load_mod("test_no_owner_leaks_reuse", LINUX_DIR / "tests" / "test_no_owner_leaks.py")
    for p in (BRIDGE_PATH, CC_PATH):
        src = p.read_text(encoding="utf-8")
        assert "Aether" not in src and "aether" not in src, f"Forbidden 'Aether' spelling in {p.name}"
        assert not leak_mod.OWNER_IP_RE.search(src), f"Hardcoded tailnet IP in {p.name}"
        assert not leak_mod.OWNER_HOST_RE.search(src), f"Hardcoded owner host in {p.name}"
        assert not leak_mod.OWNER_USER_TENANT_RE.search(src), f"Hardcoded owner user/tenant in {p.name}"

    cc_src = CC_PATH.read_text(encoding="utf-8")
    assert "pause_when_hidden" in cc_src
    assert "SOVEREIGN ENGINES" in cc_src
    assert "cc-engines-strip" in cc_src
    assert 'state["live_tier"] = live_tier' in cc_src
    assert 'engines_hdr.set_text("HOME ENGINES" if live_tier == "hearth" else "SOVEREIGN ENGINES")' in cc_src
    for idx, ln in enumerate(cc_src.splitlines(), 1):
        assert not re.search(r"(?:label=|set_text|set_tooltip_text|title=).{0,80}:\d{4,5}", ln), (
            f"Raw port leaked in Control Center UI at line {idx}: {ln.strip()}"
        )
