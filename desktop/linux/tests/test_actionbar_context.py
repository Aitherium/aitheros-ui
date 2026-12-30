"""Comprehensive tests for Action Bar, ContextEnvelope v1, Privacy Shield, and 4-Tier UX."""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import os
import socket
import socketserver
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _start_http_stub(handler_cls):
    class _Srv(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _start_user_bus_stub(sock_path: Path, payload: Dict[str, Any]):
    """Minimal HTTP-over-Unix-socket stub mimicking aitherd-user /context/state."""
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    srv.listen(4)
    stop_ev = threading.Event()

    def _serve():
        srv.settimeout(0.2)
        raw_body = json.dumps(payload).encode("utf-8")
        resp = (
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(raw_body)}\r\nConnection: close\r\n\r\n".encode("ascii")
            + raw_body
        )
        while not stop_ev.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.recv(1024)
                conn.sendall(resp)
            finally:
                conn.close()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    return srv, stop_ev, t


# ── 1. Shared ContextEnvelope v1 (`awnix_context_envelope.py`) ───────────────

def test_context_envelope_user_sock_dwell_redaction_and_tiers(tmp_path: Path):
    import awnix_context_envelope as ce

    # Newest-mtime desktop.json across ~/.config/aither & ~/.config/awnix across all 4 tiers
    awnix_cfg = tmp_path / ".config" / "awnix" / "desktop.json"
    aither_cfg = tmp_path / ".config" / "aither" / "desktop.json"
    awnix_cfg.parent.mkdir(parents=True)
    aither_cfg.parent.mkdir(parents=True)
    awnix_cfg.write_text(json.dumps({"ui_shell": "hearth"}), encoding="utf-8")
    assert ce.read_active_tier(home=tmp_path) == "hearth"
    time.sleep(0.01)
    aither_cfg.write_text(json.dumps({"ui_shell": "fairies"}), encoding="utf-8")
    assert ce.read_active_tier(home=tmp_path) == "fairies"

    # Live aitherd-user socket read + dwell_s derivation when focus_dwell_s == 999
    now = time.time()
    usock = tmp_path / "user.sock"
    bus_payload = {
        "ok": True,
        "state": {"active_window": "antigravity,agent_engine.py - awdive", "workspace": "2", "focus_dwell_s": 999.0, "fullscreen": 0},
        "recent_events": [{"type": "hypr.activewindow", "ts": now - 14.5}],
    }
    srv, stop_ev, thr = _start_user_bus_stub(usock, bus_payload)
    try:
        marker = tmp_path / "awnix-clipboard-secret.json"
        marker.write_text(json.dumps({"sha256": "deadbeef1234", "kind": "api_key", "expires_at": now + 60.0}), encoding="utf-8")
        env = ce.capture_context_envelope(
            source_surface="palette",
            home=tmp_path,
            user_sock=usock,
            marker_path=marker,
            clipboard_runner=lambda *a, **kw: mock.Mock(returncode=0, stdout=b"selected code snippet"),
        )
        assert env["schema"] == "aither.context.v1"
        assert env["tier"] == "fairies"
        assert env["source_transport"] == "aitherd-user"
        assert env["focus"]["app_class"] == "antigravity"
        assert env["focus"]["domain"] == "code"
        assert 10.0 <= env["focus"]["dwell_s"] <= 20.0
        assert env["privacy"]["clipboard_redacted"] is True
        assert env["clipboard"]["kind"] == "redacted"
        assert env["selection"]["text"] == "selected code snippet"

        # Nonce fencing escapes spoofed markers
        fenced = ce.fence_context_for_prompt(env)
        assert "=== DESKTOP_CONTEXT [" in fenced
        assert "[REDACTED BY PRIVACY SHIELD]" in fenced
    finally:
        stop_ev.set()
        srv.close()
        thr.join(timeout=1.0)

    # Sensitive window redacts title + clipboard even without secret marker
    sens_env = ce.capture_context_envelope(
        source_surface="palette",
        home=tmp_path,
        user_sock=tmp_path / "missing.sock",
        hypr_fetcher=lambda: {"class": "bitwarden", "title": "Bitwarden Master Vault", "workspace": {"name": "1"}},
        clipboard_runner=lambda *a, **kw: mock.Mock(returncode=0, stdout=b"hunter2-secret"),
    )
    assert sens_env["focus"]["sensitive"] is True
    assert sens_env["focus"]["title"] == "[REDACTED]"
    assert sens_env["clipboard"]["kind"] == "redacted"

    # Tier-tailored contextual suggestions (HomeOS zero jargon, FAIRIES Dual-Plane)
    home_sugs = ce.suggest_actions_for_context({"tier": "hearth", "focus": {"domain": "web"}})
    assert any("Guide Me" in s["title"] for s in home_sugs)
    assert not any("lora" in s["title"].lower() or "osint" in s["title"].lower() for s in home_sugs)

    fairies_sugs = ce.suggest_actions_for_context({"tier": "fairies", "focus": {"domain": "ops"}})
    assert any("HPC" in s["title"] for s in fairies_sugs)
    assert any("AitherIdentity" in s["title"] for s in fairies_sugs)


def test_context_envelope_dispatch_awdive_honors_homeos_guide_default():
    import awnix_context_envelope as ce

    seen: List[Dict[str, Any]] = []

    class _H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            seen.append({"path": self.path, "body": body})
            raw = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, base = _start_http_stub(_H)
    try:
        r_home = ce.dispatch_awdive("help me save", tier="hearth", base_url=base)
        assert r_home["ok"] is True
        assert seen[-1]["path"] == "/guide"
        assert seen[-1]["body"]["mode"] == "guide"

        r_pro = ce.dispatch_awdive("click save", tier="aitheros", base_url=base)
        assert r_pro["ok"] is True
        assert seen[-1]["path"] == "/drive"
        assert seen[-1]["body"]["mode"] == "drive"
    finally:
        srv.shutdown()
        srv.server_close()


# ── 2. awnix-clipboard orphan PNG cleanup, paste suppression & secret_status ─

def test_clipboard_prunes_orphan_images_and_honors_awdive_suppress(tmp_path: Path, monkeypatch):
    cb = _load("awnix_clipboard_ctx_test", LINUX_DIR / "awnix-clipboard")
    monkeypatch.setattr(cb, "MAX_HISTORY", 2)

    # Create 3 distinct valid minimal PNGs; 3rd insertion prunes the 1st and MUST unlink its PNG!
    def _png(seed: int) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + bytes([seed]) * 32

    cb.store_image_bytes(_png(1), data_dir=tmp_path)
    time.sleep(0.01)
    cb.store_image_bytes(_png(2), data_dir=tmp_path)
    time.sleep(0.01)
    imd = cb.images_dir(tmp_path)
    assert len(list(imd.glob("clip-*.png"))) == 2
    cb.store_image_bytes(_png(3), data_dir=tmp_path)
    remaining_pngs = list(imd.glob("clip-*.png"))
    assert len(remaining_pngs) == 2, f"Expected oldest orphan PNG unlinked, found {remaining_pngs}"

    # awdive paste suppression guard (<1.5s old skips storing synthetic paste)
    sup = tmp_path / "awdive-paste-suppress.ts"
    sup.write_text(str(time.time()), encoding="utf-8")
    assert cb.store_text("synthetic awdive paste", data_dir=tmp_path, suppress_path=sup) is None

    # secret_status helper
    mp = tmp_path / "secret.json"
    mp.write_text(json.dumps({"sha256": "abcd1234", "kind": "aws_key", "expires_at": time.time() + 45}), encoding="utf-8")
    st = cb.secret_status(marker_path=mp)
    assert st["active"] is True and st["kind"] == "aws_key" and st["remaining_s"] > 0


# ── 3. awnix-a2ui-host model router, context envelope & stale projection ─────

def test_a2ui_host_router_context_and_close_clears_projection(tmp_path: Path, monkeypatch):
    a2ui = _load("awnix_a2ui_ctx_test", LINUX_DIR / "awnix-a2ui-host")
    seen_prompts: List[str] = []

    def _fake_poster(url: str, payload: Dict[str, Any], **kwargs):
        seen_prompts.append(str(payload.get("prompt") or payload.get("message") or ""))
        return {"reply": "- First summary item\n- Second action item"}

    ctx_env = {
        "schema": "aither.context.v1",
        "tier": "uprizeos",
        "focus": {"app_class": "chromium", "title": "Q4 Pipeline", "domain": "web", "sensitive": False},
        "clipboard": {"kind": "text", "preview": "Acme Corp $50k"},
    }
    spec = a2ui.build_window_spec(
        "Build pipeline checklist",
        home=tmp_path,
        poster=_fake_poster,
        context=ctx_env,
        tier="uprizeos",
    )
    assert spec["tier"] == "uprizeos"
    assert "chromium" in spec["context_summary"]
    assert seen_prompts and "=== DESKTOP_CONTEXT [" in seen_prompts[0]
    assert "Acme Corp" in seen_prompts[0]

    # Projection writes ttl_s and close_window clears it
    proj = tmp_path / "active-actions.json"
    monkeypatch.setattr(a2ui, "ACTIVE_PROJECTION_FILE", proj)
    mgr = a2ui.A2UIWindowManager(state_dir=tmp_path, poster=_fake_poster)
    sp = mgr.spawn("Build checklist", spawn_os_window=False, context=ctx_env, tier="uprizeos")
    a2ui.write_active_window_projection(sp, path=proj, ttl_s=300.0)
    assert proj.is_file()
    doc = json.loads(proj.read_text(encoding="utf-8"))
    assert doc["ttl_s"] == 300.0
    assert mgr.close_window(sp["id"]) is True
    assert not proj.exists()


# ── 4. awnix_enterprise_stack.skydive_dispatch mode & context forwarding ─────

def test_enterprise_skydive_dispatch_guide_endpoint_and_context(tmp_path: Path):
    import awnix_enterprise_stack as ent

    calls: List[Dict[str, Any]] = []

    class _H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_GET(self):
            calls.append({"method": "GET", "path": self.path})
            raw = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            calls.append({"method": "POST", "path": self.path, "body": body})
            raw = json.dumps({"ok": True, "accepted": True}).encode("utf-8")
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, base = _start_http_stub(_H)
    try:
        r_guide = ent.skydive_dispatch(
            target="awdive",
            task="Highlight Deploy",
            mode="guide",
            home=tmp_path,
            awdive_url=base,
            context={"schema": "aither.context.v1", "tier": "hearth"},
        )
        assert r_guide["ok"] is True and r_guide["mode"] == "guide"
        post_calls = [c for c in calls if c["method"] == "POST"]
        assert post_calls[-1]["path"] == "/guide"
        assert post_calls[-1]["body"]["context"]["tier"] == "hearth"

        r_obs = ent.skydive_dispatch(target="awdive", task="", mode="observe", home=tmp_path, awdive_url=base)
        assert r_obs["ok"] is True
        assert any(c["method"] == "GET" and c["path"] == "/observe" for c in calls)
    finally:
        srv.shutdown()
        srv.server_close()


# ── 5. awnix-mmo-hotbar mcp-invoke:, user.sock, stale A2UI & 4-tier decks ────

def test_hotbar_mcp_invoke_user_sock_stale_a2ui_and_tiers(tmp_path: Path):
    hb = _load("awnix_hotbar_ctx_test", LINUX_DIR / "awnix-mmo-hotbar")

    # 1. mcp-invoke:<tool> POSTs to :9454/mcp-ui/invoke
    invoked: List[Dict[str, Any]] = []

    class _H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            invoked.append({"path": self.path, "body": json.loads(self.rfile.read(n).decode("utf-8") or "{}")})
            raw = json.dumps({"ok": True, "summary": "3 deals found"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, base = _start_http_stub(_H)
    notes: List[tuple] = []
    try:
        res = hb.invoke_mcp_ui_action("mcp-invoke:salescompel.list_deals", a2ui_url=base, notify_fn=lambda t, m: notes.append((t, m)))
        assert res["ok"] is True
        assert invoked[-1]["path"] == "/mcp-ui/invoke"
        assert invoked[-1]["body"]["tool"] == "salescompel.list_deals"
        assert notes and "3 deals" in notes[0][1]
    finally:
        srv.shutdown()
        srv.server_close()

    # 2. Stale A2UI active-actions.json is rejected; fresh one loads
    proj = tmp_path / "active-actions.json"
    proj.write_text(json.dumps({"window_id": "a2ui-old", "title": "Old", "updated_at": time.time() - 600, "ttl_s": 300, "actions": [{"label": "Stale"}]}), encoding="utf-8")
    assert hb.load_a2ui_projected_deck(proj) is None
    proj.write_text(json.dumps({"window_id": "a2ui-new", "title": "Fresh", "updated_at": time.time(), "ttl_s": 300, "actions": [{"label": "Go", "cmd": "mcp-invoke:salescompel.list_deals"}]}), encoding="utf-8")
    fresh = hb.load_a2ui_projected_deck(proj)
    assert fresh is not None and fresh["slots"][0]["label"] == "Go"

    # 3. read_active_window_context prefers live aitherd-user user.sock
    usock = tmp_path / "hb-user.sock"
    usrv, ustop, uthr = _start_user_bus_stub(usock, {"ok": True, "state": {"active_window": "firefox,Docs"}})
    try:
        ctx = hb.read_active_window_context(user_sock=usock)
        assert ctx["source"] == "aitherd-user"
        assert ctx["context"] == "browser"
    finally:
        ustop.set()
        usrv.close()
        uthr.join(timeout=1.0)

    # 4. 4-tier shell detection & tier decks
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_p.parent.mkdir(parents=True)
    for raw_sh, expected in (("hearth", "hearth"), ("aitheros", "aitheros"), ("uprizeos", "uprizeos"), ("fairies", "fairies")):
        cfg_p.write_text(json.dumps({"ui_shell": raw_sh}), encoding="utf-8")
        assert hb._current_ui_shell(home=tmp_path) == expected
    hm_deck = hb.get_tier_adaptive_deck("hearth")
    assert hm_deck["code"] == "✿ HOMEOS" and len(hm_deck["slots"]) == 10
    fr_deck = hb.get_tier_adaptive_deck("fairies")
    assert fr_deck["code"] == "✦ FAIRIES" and any("Identity" in s["label"] for s in fr_deck["slots"])


# ── 6. awnix-palette 4-tier theme/catalog, ! drive, ? router & contextuals ───

def test_palette_four_tiers_drive_prefix_and_router_ask(tmp_path: Path, monkeypatch):
    pal = _load("awnix_palette_ctx_test", LINUX_DIR / "awnix-palette")

    # ! drive prefix & fixed ctrl-awdive
    assert pal.parse_query("! click save button") == ("drive", "click save button")
    awdive_ctrl = next(q for q in pal.QUICK_CONTROLS if q["id"] == "ctrl-awdive")
    assert "awdive toggle" in awdive_ctrl["cmd"]

    # 4-tier read_theme_palette including HomeOS (hearth)
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(json.dumps({"ui_shell": "hearth"}), encoding="utf-8")
    th_h = pal.read_theme_palette(home=tmp_path)
    assert th_h["kicker_brand"] == "HOMEOS" and th_h["accent"] == "#F4A261"

    cfg_p.write_text(json.dumps({"ui_shell": "fairies"}), encoding="utf-8")
    th_f = pal.read_theme_palette(home=tmp_path)
    assert th_f["kicker_brand"] == "FAIRIES" and th_f["accent"] == "#E8B04A"

    # HomeOS catalog strips developer/enterprise jargon
    home_cat = pal.build_catalog(os_tier="hearth", app_dirs=[], rolodex_cfg_dir=tmp_path / "r", include_bundled_extensions=False)
    home_titles = " ".join(i["title"].lower() for i in home_cat)
    assert "gobbonet" in home_titles and "guide me" in home_titles
    for banned in ("osint", "powershell", "dark matters", "molora", "salescompel"):
        assert banned not in home_titles

    # FAIRIES catalog exposes Dual-Plane Cluster Ops
    fairies_cat = pal.build_catalog(os_tier="fairies", app_dirs=[], rolodex_cfg_dir=tmp_path / "r", include_bundled_extensions=False)
    assert any(i.get("group") == "Cluster Ops" and "AitherIdentity" in i["title"] for i in fairies_cat)

    # Contextual group prepends on empty query
    ctx_grp = pal.build_contextual_group(
        envelope={"tier": "aitheros", "focus": {"app_class": "antigravity", "domain": "code", "sensitive": False}, "selection": {}, "clipboard": {}}
    )
    assert ctx_grp is not None and "antigravity" in ctx_grp["label"]
    _, _, groups = pal.search_grouped("", fairies_cat, contextual_group=ctx_grp)
    assert groups and groups[0]["id"] == "contextual"

    # ask_local_model uses awnix_model_router (never hardcoded bonsai-selfhost) + attaches fenced context
    seen_req: List[Dict[str, Any]] = []

    class _LlmH(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            seen_req.append(json.loads(self.rfile.read(n).decode("utf-8") or "{}"))
            raw = json.dumps({"choices": [{"message": {"content": "Routed reply"}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, base = _start_http_stub(_LlmH)
    try:
        fake_mr = mock.Mock()
        fake_mr.select_route.return_value = {
            "ok": True,
            "chat_url": f"{base}/v1/chat/completions",
            "model": "aithercore-14b-omni",
            "max_tokens": 200,
        }
        monkeypatch.setattr(pal, "_model_router_mod", lambda: fake_mr)
        ans = pal.ask_local_model(
            "Explain this error",
            os_tier="aitheros",
            context_envelope={"tier": "aitheros", "focus": {"app_class": "foot", "title": "pytest", "domain": "code", "sensitive": False}, "selection": {}, "clipboard": {}},
        )
        assert ans == "Routed reply"
        assert seen_req and seen_req[0]["model"] == "aithercore-14b-omni"
        assert "=== DESKTOP_CONTEXT [" in seen_req[0]["messages"][-1]["content"]
        fake_mr.select_route.assert_called_once()
    finally:
        srv.shutdown()
        srv.server_close()


# ── 7. awnix-agent-do smart routing & redacted context ───────────────────────

def test_agent_do_smart_dispatch_and_homeos_guide_safety():
    ado = _load("awnix_agent_do_ctx_test", LINUX_DIR / "awnix-agent-do")
    seen: List[Dict[str, Any]] = []

    class _H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            seen.append({"path": self.path, "body": body})
            raw = json.dumps({"ok": True, "reply": "Done from stub", "window": {"title": "Checklist"}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv, base = _start_http_stub(_H)
    try:
        home_ctx = {"tier": "hearth", "domain": "web", "envelope": {"tier": "hearth", "focus": {"app_class": "firefox", "title": "Recipes", "domain": "web", "sensitive": False}}}
        r1 = ado.dispatch_request("click the save button", home_ctx, awdive_url=base, a2ui_url=base, agent_url=f"{base}/chat")
        assert r1["ok"] is True and r1["route"] == "awdive:guide"
        assert seen[-1]["path"] == "/guide"

        pro_ctx = {"tier": "aitheros", "domain": "code", "envelope": {"tier": "aitheros", "focus": {"app_class": "antigravity", "title": "app.py", "domain": "code", "sensitive": False}}}
        r2 = ado.dispatch_request("spawn window: release checklist", pro_ctx, awdive_url=base, a2ui_url=base, agent_url=f"{base}/chat")
        assert r2["ok"] is True and r2["route"] == "a2ui"
        assert seen[-1]["path"] == "/spawn"

        r3 = ado.dispatch_request("summarize git diff", pro_ctx, awdive_url=base, a2ui_url=base, agent_url=f"{base}/chat")
        assert r3["ok"] is True and r3["route"] == "awsh-agent"
        assert seen[-1]["path"] == "/chat"
        assert "=== DESKTOP_CONTEXT [" in seen[-1]["body"]["message"]
    finally:
        srv.shutdown()
        srv.server_close()


# ── 8. waybar-unified.jsonc & waybar.jsonc custom/awdive live pill parity ────

def test_waybar_configs_mount_custom_awdive_pill_with_parity():
    uni = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    dual = json.loads((LINUX_DIR / "waybar.jsonc").read_text(encoding="utf-8"))
    assert "custom/awdive" in uni["modules-right"]
    assert "custom/awdive" in dual["modules-right"]
    assert uni["modules-right"] == dual["modules-right"]
    assert "custom/awdive" in uni and "custom/awdive" in dual
