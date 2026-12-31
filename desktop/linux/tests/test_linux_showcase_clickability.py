"""F10.1 Exhaustive Clickability, Handler, Fallback & 4-Tier OS Parity Tests for M1-Linux."""
from __future__ import annotations

import ast
import http.server
import importlib.machinery
import importlib.util
import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlparse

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


def test_hotbar_handler_safety_and_ast_guards() -> None:
    hb = _load("awnix_hotbar_f10_test", "awnix-mmo-hotbar")
    src = (LINUX_DIR / "awnix-mmo-hotbar").read_text(encoding="utf-8")

    # 1. Every non-dynamic LEVEL_META entry key must exist in DEFAULT_PAGES
    for lv in hb.LEVEL_META:
        if lv["kind"] not in ("dock", "adaptive_skills", "skills_packs"):
            assert lv["key"] in hb.DEFAULT_PAGES, f"Missing DEFAULT_PAGES key for {lv}"

    # 2. _summon_hovered_or_selected must return early for adaptive_skills/skills_packs & guard cfg.get
    m_sum = re.search(r"def _summon_hovered_or_selected\(.*?(?=\n\s{8}def _handle_ipc_cmd)", src, re.DOTALL)
    assert m_sum is not None
    sum_body = m_sum.group(0)
    assert 'if meta["kind"] in ("adaptive_skills", "skills_packs"):' in sum_body
    sk_block = sum_body.split('if meta["kind"] in ("adaptive_skills", "skills_packs"):')[1].split('elif meta["kind"] == "dock":')[0]
    assert 'return {"ok": True' in sk_block
    assert 'return {"ok": False' in sk_block
    assert 'cfg.get(meta["key"])' in sum_body

    # 3. _right_click_slot must check active overlay decks BEFORE LEVEL_META
    m_rc = re.search(r"def _right_click_slot\(.*?(?=\n\s{8}prev_btn\.set_tooltip_text)", src, re.DOTALL)
    assert m_rc is not None
    rc_body = m_rc.group(0)
    pos_mag = rc_body.find("magnify_state")
    pos_act = rc_body.find("activity_state")
    pos_a2 = rc_body.find("a2ui_projected_deck")
    pos_adp = rc_body.find("adaptive_context_deck")
    pos_lv = rc_body.find("LEVEL_META[")
    assert 0 <= pos_mag < pos_act < pos_a2 < pos_adp < pos_lv

    # 4. pin-active clamps selected index and falls back page_key safely
    m_pin = re.search(r"def _pin_active_to_slot\(.*?(?=\n\s{8}def _open_browser_slot_menu)", src, re.DOTALL)
    assert m_pin is not None
    pin_body = m_pin.group(0)
    assert "0 <= int(idx) < 10" in pin_body
    assert 'meta["key"] in cfg' in pin_body


def test_hotbar_catalog_completeness_and_dispatch(tmp_path: Path) -> None:
    hb = _load("awnix_hotbar_f10_catalog_test", "awnix-mmo-hotbar")

    # 1. All DEFAULT_PAGES, CONTEXT_DECKS, TIER_CONTEXT_OVERRIDES, TIER_CONTEXT_PAGE2_OVERRIDES, ADAPTIVE_SKILL_POOL slots have dispatch target
    for page_name, items in hb.DEFAULT_PAGES.items():
        assert len(items) == 10, f"{page_name} should have 10 slots"
        for it in items:
            assert it.get("cmd") or it.get("action") or it.get("swarm_target") or it.get("agent_prompt"), it

    pool_ids = {str(s["id"]) for s in hb.ADAPTIVE_SKILL_POOL}
    for sk in hb.ADAPTIVE_SKILL_POOL:
        assert sk.get("cmd") or sk.get("swarm_target") or sk.get("agent_prompt"), sk

    for pg in hb.DEFAULT_LEFT_WING_PAGES:
        for sid in pg:
            assert sid in pool_ids, f"Left wing skill {sid} missing in ADAPTIVE_SKILL_POOL"
    for dom, sids in hb.DOMAIN_WING_ORDER.items():
        for sid in sids:
            assert sid in pool_ids, f"Domain wing {dom} skill {sid} missing in ADAPTIVE_SKILL_POOL"

    manifest = json.loads((LINUX_DIR.parent.parent / "tokens" / "hotbar-manifest.json").read_text(encoding="utf-8"))
    for entry in (manifest.get("slots") or manifest.get("items") or []):
        if isinstance(entry, dict):
            assert entry.get("cmd") or entry.get("action") or entry.get("id")

    # 2. dispatch_context_slot succeeds cleanly in headless mock mode for every context deck x page x tier
    called_cmds: List[str] = []
    for tier in (None, "homeos", "aitheros", "uprizeos", "fairies"):
        for ctx in hb.CONTEXT_ORDER:
            for p_idx in (0, 1):
                deck = hb.get_adaptive_context_deck(ctx, page=p_idx, os_tier=tier)
                assert len(deck["slots"]) == 10
                for sl in deck["slots"]:
                    assert sl.get("cmd") or sl.get("agent_prompt") or sl.get("swarm_target"), sl
                    res = hb.dispatch_context_slot(
                        sl,
                        home=tmp_path,
                        xdg_runtime_dir=tmp_path / "rt",
                        http_poster=lambda u, body, _t=None: {"ok": True},
                        sock_sender=lambda p, line, _t=None: True,
                        cmd_runner=lambda c, _env=None: called_cmds.append(c) or True,
                        agent_do_runner=lambda p, env: {"ok": True},
                    )
                    assert res.get("slot_id")
    assert len(called_cmds) > 0


def test_hotbar_homeos_zero_enterprise_leaks_and_ui_shell_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hb = _load("awnix_hotbar_f10_homeos_test", "awnix-mmo-hotbar")

    bad_terms = ("zeroauthy", "salescompel", "awcode", "copilot", "cmdctr", "aitheros", "uprizeos", "beadspace")
    for ctx in hb.CONTEXT_ORDER:
        for pg in (0, 1):
            deck = hb.get_adaptive_context_deck(ctx, page=pg, os_tier="homeos")
            for s in deck["slots"]:
                blob = f"{s.get('label', '')} {s.get('desc', '')}".lower()
                for term in bad_terms:
                    assert term not in blob, f"HomeOS leak '{term}' in ctx={ctx} page={pg}: {s}"

    # Radial descriptions in neutral CONTEXT_DECKS should not hardcode UprizeOS
    for ctx, pages in hb.CONTEXT_DECKS.items():
        for pg_idx, slots in enumerate(pages):
            for s in slots:
                if "radial" in str(s.get("id") or "") or s.get("label") == "Rings":
                    assert "UprizeOS" not in str(s.get("desc") or ""), f"UprizeOS leak in CONTEXT_DECKS[{ctx}][{pg_idx}]"

    # _current_ui_shell normalizes all 4 tiers while preserving _activity_verbs_allowed_in_current_shell() == False for aitheros
    monkeypatch.setattr(hb.Path, "home", classmethod(lambda cls: tmp_path))
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    for raw_shell, expected in (
        ("homeos", "hearth"),
        ("hearth", "hearth"),
        ("fairies", "fairies"),
        ("uprizeos", "uprizeos"),
        ("upriseos", "uprizeos"),
        ("aitheros", "aitheros"),
    ):
        cfg_p.write_text(json.dumps({"ui_shell": raw_shell}), encoding="utf-8")
        assert hb._current_ui_shell(home=tmp_path) == expected
    cfg_p.write_text(json.dumps({"ui_shell": "aitheros"}), encoding="utf-8")
    assert hb._activity_verbs_allowed_in_current_shell(home=tmp_path) is False


def test_control_center_stack_quota_css_and_tier_branding(tmp_path: Path) -> None:
    cc = _load("awnix_cc_f10_test", "awnix-control-center")
    src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")

    # 1. snap must NOT be overwritten by _sapi.get_stack_summary() before snap.get("quota")
    assert "stack_snap = _sapi.get_stack_summary()" in src
    assert re.search(r"(?<![a-z_])snap\s*=\s*_sapi\.get_stack_summary", src) is None

    # 2. tab_counts["aither"] updated, footer says "1-6 Tabs", async pair, input_focused, tz changed
    assert 'tab_counts["aither"].set_text(' in src
    assert "1-6 Tabs  ·  N Alerts  ·  / Filter  ·  Esc Close" in src
    assert "1-5 Tabs" not in src
    assert 'name="awnix-cc-pair"' in src
    assert "input_focused=_input_widget_focused()" in src
    assert 'tz_filter_ent.connect("changed"' in src
    assert "_term_cmd(" in src

    # 3. Every add_css_class("cc-...") used in the file must have a CSS rule in build_css()
    used_classes = set(re.findall(r'add_css_class\("(cc-[a-z0-9_-]+)"\)', src))
    assert "cc-row-title" in used_classes and "cc-badge" in used_classes
    css_text = cc.build_css(cc.resolve_theme_and_brand(home=tmp_path)).decode("utf-8")
    for cls_name in sorted(used_classes):
        assert f".{cls_name}" in css_text, f"CSS class .{cls_name} missing from build_css()"

    # 4. resolve_theme_and_brand handles homeos/hearth, uprizeos/upriseos, fairies, aitheros
    for shell, exp_brand in (
        ("hearth", "Hearth"),
        ("homeos", "Hearth"),
        ("uprizeos", "UprizeOS"),
        ("upriseos", "UprizeOS"),
        ("fairies", "FAIRIES"),
        ("aitheros", "AitherOS"),
    ):
        sub = tmp_path / f"shell_{shell}"
        (sub / ".config" / "awnix").mkdir(parents=True, exist_ok=True)
        (sub / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"ui_shell": shell}), encoding="utf-8")
        th = cc.resolve_theme_and_brand(home=sub)
        assert th["brand_name"] == exp_brand, f"shell={shell} got {th['brand_name']}"


def test_routed_llm_auth_format_and_available_guards(tmp_path: Path) -> None:
    mr = _load("awnix_mr_f10_test", "awnix_model_router.py")
    ado = _load("awnix_ado_f10_test", "awnix-agent-do")
    fv = _load("awnix_fv_f10_test", "awnix-fairy-voice")

    recorded_requests: List[Dict[str, Any]] = []

    class _MockHandler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            recorded_requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
            if self.path.endswith("/messages"):
                resp = {"content": [{"type": "text", "text": "anthropic ok"}]}
            else:
                resp = {"choices": [{"message": {"content": "openai ok"}}]}
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}/v1"

        # 1. Agent-Do skips available=False, missing requires_key=True, and blocked providers, then succeeds on allowed BYOK
        route_byok = {
            "fallback_chain": [
                {"backend_id": "dead-local", "model": "m0", "base_url": base, "available": False, "is_local": True, "requires_key": False, "api_format": "openai"},
                {"backend_id": "anthropic", "model": "claude-sonnet-4-6", "base_url": base, "available": True, "is_local": False, "requires_key": True, "secret_key_name": "TEST_ANT_KEY", "api_format": "anthropic"},
                {"backend_id": "openai", "model": "gpt-4o", "base_url": base, "available": True, "is_local": False, "requires_key": True, "secret_key_name": "MISSING_OPENAI_KEY", "api_format": "openai"},
                {"backend_id": "deepseek", "model": "deepseek-chat", "base_url": base, "available": True, "is_local": False, "requires_key": True, "secret_key_name": "TEST_DS_KEY", "api_format": "openai"},
            ]
        }
        ans = ado._call_routed_llm_fallback(
            "Check status",
            route_byok,
            home=tmp_path,
            secret_lookup=lambda k: "ds-secret-123" if k == "TEST_DS_KEY" else ("ant-secret-123" if k == "TEST_ANT_KEY" else ""),
        )
        assert ans == "openai ok"
        assert len(recorded_requests) == 1
        req0 = recorded_requests[0]
        assert req0["path"] == "/v1/chat/completions"
        assert req0["headers"].get("authorization") == "Bearer ds-secret-123"
        assert "chat_template_kwargs" not in req0["body"]

        # 2. Fairy-Voice sends Authorization Bearer without chat_template_kwargs on non-local OpenAI BYOK
        recorded_requests.clear()
        route_oai = {
            "fallback_chain": [
                {"backend_id": "openai", "model": "gpt-4o", "base_url": base, "available": True, "is_local": False, "requires_key": True, "secret_key_name": "TEST_OAI_KEY", "api_format": "openai"},
            ]
        }
        fv_orig_env = fv.LOCAL_LLM_URL
        fv.LOCAL_LLM_URL = ""
        try:
            d_oai, used_r = fv._call_routed_chat(
                "voice_turn",
                [{"role": "user", "content": "hi"}],
                route_override=route_oai,
                home=tmp_path,
                secret_lookup=lambda k: "oai-secret-456" if k == "TEST_OAI_KEY" else "",
            )
        finally:
            fv.LOCAL_LLM_URL = fv_orig_env
        assert d_oai is not None and used_r["selected_backend_id"] == "openai"
        assert len(recorded_requests) == 1
        req1 = recorded_requests[0]
        assert req1["path"] == "/v1/chat/completions"
        assert req1["headers"].get("authorization") == "Bearer oai-secret-456"
        assert "chat_template_kwargs" not in req1["body"]

        # 3. Fairy-Voice history recall & _submit_steer multi-token source checks
        fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
        assert 'st["active_payload"]' in fv_src
        assert "_resolve_bin(\"awnix-open-app\")" in fv_src
        assert "for ctok in _read_cloud_tokens():" in fv_src
    finally:
        srv.shutdown()
        srv.server_close()


def test_ast_widget_connect_and_no_unguarded_local_bin_popen() -> None:
    gtk_scripts = ("awnix-agent-do", "awnix-fairy-voice", "awnix-mmo-hotbar", "awnix-control-center")
    for fn in gtk_scripts:
        src = (LINUX_DIR / fn).read_text(encoding="utf-8")
        tree = ast.parse(src)
        assigned: Dict[str, int] = {}
        connected = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                f = node.value.func
                if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "Gtk" and f.attr in ("Button", "ToggleButton", "Entry"):
                    for t in node.targets:
                        if isinstance(t, ast.Name):
                            assigned[t.id] = node.lineno
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "connect":
                if isinstance(node.func.value, ast.Name):
                    connected.add(node.func.value.id)
        missing = {k: v for k, v in assigned.items() if k not in connected}
        assert not missing, f"{fn} has unconnected widgets: {missing}"

        # No unguarded Path.home() / ".local/bin/..." inside subprocess.Popen calls
        lines = src.splitlines()
        for i, ln in enumerate(lines, 1):
            if "Popen" in ln:
                ctx = "\n".join(lines[max(0, i - 2):min(len(lines), i + 5)])
                assert '.local/bin/' not in ctx, f"{fn}:{i} has unguarded .local/bin Popen: {ctx}"


def test_backends_and_model_router_matrix(tmp_path: Path) -> None:
    bapi = _load("awnix_bapi_f10_test", "awnix_backends_api.py")
    mr = _load("awnix_mr_f10_matrix_test", "awnix_model_router.py")

    by_id = {b["id"]: b for b in bapi.BUILTIN_BACKENDS}
    for b in bapi.BUILTIN_BACKENDS:
        u = urlparse(b["base_url"])
        assert u.scheme in ("http", "https") and u.netloc, b
    assert "anthropic" not in by_id and mr.is_blocked_provider("anthropic") is True
    assert "openai" in by_id
    for lid in mr.LOCAL_LANE_SPECS:
        assert lid in by_id, f"LOCAL_LANE_SPECS {lid} missing in BUILTIN_BACKENDS"

    for tier in ("homeos", "aitheros", "uprizeos", "fairies"):
        for t_cls in mr.VALID_TASK_CLASSES:
            route = mr.select_model_route(
                t_cls,
                os_tier=tier,
                home=tmp_path,
                probe_fn=lambda u: {"reachable": True, "latency_ms": 55.0, "discovered_models": []},
            )
            assert route["schema"] == "aither.model_route.v1"
            assert route["os_tier"] == tier
            assert route["task_class"] == t_cls
            assert len(route["fallback_chain"]) >= 3
            for item in route["fallback_chain"]:
                assert "requires_key" in item and "api_format" in item
