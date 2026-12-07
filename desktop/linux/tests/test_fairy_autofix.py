"""Tests for awnix-fairy-voice Decision Card autonomous fix dispatch and portability."""

from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import sys
import threading
from pathlib import Path
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
FAIRY_BIN = LINUX_DIR / "awnix-fairy-voice"
USER_CONF = LINUX_DIR / "awnix-user.conf"
CONSOLE_UI = LINUX_DIR / "awnix-console-ui"


def _load_fairy_module():
    loader = importlib.machinery.SourceFileLoader("awnix_fairy_voice_mod", str(FAIRY_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_is_autofix_directive_classifier():
    mod = _load_fairy_module()
    positives = [
        "go fix it",
        "Go fix this please",
        "fix it",
        "fix this",
        "make a PR for this",
        "open an issue and fix it",
        "file an issue",
        "resolve this",
        "handle it",
        "take care of it",
        "patch it",
        "remediate this failure",
        "investigate and fix",
        "ship a fix",
        "@demiurge check the parser",
        "/fix-ci",
    ]
    for msg in positives:
        assert mod._is_autofix_directive(msg) is True, f"expected autofix directive for: {msg!r}"

    negatives = [
        "",
        "   ",
        "what happened here?",
        "why did this alert fire?",
        "explain this card in plain English",
        "tell me more about the error",
    ]
    for msg in negatives:
        assert mod._is_autofix_directive(msg) is False, f"expected plain Q&A for: {msg!r}"


def test_dispatch_autonomous_fix_posts_sessions_with_bearer_and_steers():
    mod = _load_fairy_module()
    captured = {"health_auth": None, "session_auth": None, "session_body": None}

    class _FakeHarnessHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            if self.path == "/health":
                captured["health_auth"] = self.headers.get("Authorization")
                body = json.dumps({"ok": True, "harnesses_installed": ["aither", "awdk", "claude"]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            if self.path == "/sessions":
                captured["session_auth"] = self.headers.get("Authorization")
                length = int(self.headers.get("Content-Length") or 0)
                captured["session_body"] = json.loads(self.rfile.read(length).decode("utf-8"))
                body = json.dumps({"id": "sess-autofix-42", "status": "running"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeHarnessHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        card_ctx = {
            "id": "card-991",
            "title": "Waybar crashes after suspend",
            "summary": "waybar exits with code 139 on resume from sleep",
            "source": "aither-sentinel",
            "host": "awnix0",
            "facts": ["exit_code=139", "unit=waybar.service"],
        }
        steers = []
        with mock.patch.object(mod, "HARNESS_PORTS", (port,)), \
             mock.patch.object(mod, "_read_token", return_value="tok-secret-123"), \
             mock.patch.object(mod, "_submit_steer", side_effect=lambda cid, note: steers.append((cid, note)) or True), \
             mock.patch.object(mod, "_ask_aither_agent", side_effect=AssertionError("should not fall back to :10001/chat")):
            res = mod._dispatch_autonomous_fix("go fix it", card_ctx)

        assert res["ok"] is True
        assert res["backend"] == "harness"
        assert res["port"] == port
        assert res["harness"] == "awdk"
        assert res["session_id"] == "sess-autofix-42"
        assert f"Dispatched autonomous fix session sess-autofix-42 on :{port}" in res["reply"]
        assert "Fusion + local/platform agents -> Issue -> Code Fix -> PR -> Review -> Notify" in res["reply"]

        assert captured["health_auth"] == "Bearer tok-secret-123"
        assert captured["session_auth"] == "Bearer tok-secret-123"
        body = captured["session_body"]
        assert body["harness"] == "awdk"
        assert body["title"].startswith("Fix: Waybar crashes after suspend")
        prompt = body["initial_prompt"]
        for expected in (
            "Copilot Fusion",
            "Demiurge",
            "Atlas",
            "Lyra",
            "gh issue",
            "awgit wt",
            "gh pr create",
            "adk decide ask",
            "card-991",
            "exit_code=139",
        ):
            assert expected in prompt, f"missing contract term {expected!r} in initial_prompt"

        assert steers == [("card-991", "Dispatched autonomous fix session sess-autofix-42: go fix it")]
    finally:
        srv.shutdown()
        srv.server_close()


def test_dispatch_autonomous_fix_falls_back_to_chat_when_harness_unreachable():
    mod = _load_fairy_module()
    card_ctx = {
        "id": "card-500",
        "title": "Redis connection refused",
        "summary": "local redis socket unreachable",
        "source": "sentinel",
        "host": "garg-jason",
        "facts": ["port=6379"],
    }
    chat_calls = []

    def fake_chat(prompt, *, session_id="", card_ctx=None, timeout=55.0):
        chat_calls.append((prompt, session_id, card_ctx, timeout))
        return {"reply": "Diagnosed via :10001/chat fallback and restarted redis."}

    with mock.patch.object(mod, "HARNESS_PORTS", (1,)), \
         mock.patch.object(mod, "_read_token", return_value="tok-x"), \
         mock.patch.object(mod, "_submit_steer", return_value=True), \
         mock.patch.object(mod, "_ask_aither_agent", side_effect=fake_chat):
        res = mod._dispatch_autonomous_fix("fix it", card_ctx)

    assert res["ok"] is True
    assert res["backend"] == "chat-fallback"
    assert "restarted redis" in res["reply"]
    assert len(chat_calls) == 1
    assert "Copilot Fusion" in chat_calls[0][0]
    assert "gh pr create" in chat_calls[0][0]
    assert chat_calls[0][1] == "fairy-fix-card-500"


def test_no_hardcoded_wzns_radial_paths_in_user_conf_or_console_ui():
    conf_text = USER_CONF.read_text(encoding="utf-8")
    assert "/home/wzns/.local/bin/awnix-radial" not in conf_text
    assert 'UNIX-CONNECT:${XDG_RUNTIME_DIR:-/tmp}/awnix-radial.sock' in conf_text

    console_text = CONSOLE_UI.read_text(encoding="utf-8")
    assert "/home/wzns/.local/bin/awnix-radial" not in console_text
    assert "/home/wzns/.local/bin/" not in console_text
