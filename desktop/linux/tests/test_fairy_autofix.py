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


def test_dispatch_autonomous_fix_posts_sessions_with_bearer_and_steers(tmp_path: Path):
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
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else "{}"
            if self.path == "/sessions":
                captured["session_auth"] = self.headers.get("Authorization")
                captured["session_body"] = json.loads(raw)
                body = json.dumps({"id": "sess-autofix-42", "status": "running"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/sessions/sess-autofix-42/submit":
                captured["submit_auth"] = self.headers.get("Authorization")
                captured["submit_body"] = json.loads(raw)
                body = json.dumps({"ok": True, "turn": 1, "seq": 1}).encode("utf-8")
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
        receipt_log = tmp_path / "fix-dispatches.jsonl"
        with mock.patch.object(mod, "HARNESS_PORTS", (port,)), \
             mock.patch.object(mod, "_find_awrun_bin", return_value=""), \
             mock.patch.object(mod, "FIX_DISPATCH_LOG", receipt_log), \
             mock.patch.object(mod, "_read_token", return_value="tok-secret-123"), \
             mock.patch.object(mod, "_submit_steer", side_effect=lambda cid, note: steers.append((cid, note)) or True), \
             mock.patch.object(mod, "_ask_aither_agent", side_effect=AssertionError("should not fall back to :10001/chat")):
            res = mod._dispatch_autonomous_fix("go fix it", card_ctx, home=tmp_path)

        assert res["ok"] is True
        assert res["backend"] == "harness"
        assert res["port"] == port
        assert res["harness"] == "awdk"
        assert res["session_id"] == "sess-autofix-42"
        assert res["submitted"] is True
        assert res["submit_via"] == "submit"
        assert f"Dispatched autonomous fix session sess-autofix-42 on :{port}" in res["reply"]
        assert "Fusion + local/platform agents -> Issue -> Code Fix -> PR -> Review -> Notify" in res["reply"]

        assert captured["health_auth"] == "Bearer tok-secret-123"
        assert captured["session_auth"] == "Bearer tok-secret-123"
        assert captured["submit_auth"] == "Bearer tok-secret-123"
        body = captured["session_body"]
        assert body["harness"] == "awdk"
        assert body["title"].startswith("Fix: Waybar crashes after suspend")
        prompt = captured["submit_body"]["text"]
        assert body["initial_prompt"] == prompt
        assert body["prompt"] == prompt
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
            assert expected in prompt, f"missing contract term {expected!r} in submitted turn"

        assert steers == [("card-991", "Dispatched autonomous fix session sess-autofix-42: go fix it")]
    finally:
        srv.shutdown()
        srv.server_close()


def test_fix_dispatch_choice_detector_and_submit_fail_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AITHER_HOST_TAILNET_IPS", "remote-gpu-node=198.51.100.42")
    mod = _load_fairy_module()
    assert mod._is_fix_dispatch_choice("investigate", "Dispatch fix agent") is True
    assert mod._is_fix_dispatch_choice("dispatch", "Dispatch fix agent") is True
    assert mod._is_fix_dispatch_choice("custom_opt", "Investigate and repair this target") is True
    assert mod._is_fix_dispatch_choice("dismiss", "Dismiss") is False
    assert mod._is_fix_dispatch_choice("defer", "Defer to next 12h scout") is False

    # Remote origin hint is dynamically resolved so fix agent targets the actual origin node
    prompt = mod._build_autonomous_fix_prompt(
        "Owner clicked 'Dispatch fix agent'",
        {
            "id": "d-g9qp",
            "title": "Eusyra watchdog: darkmatter unrecoverable",
            "host": "REMOTE-GPU-NODE",
            "facts": ["target=darkmatter", "health_url=http://127.0.0.1:8480/healthz"],
        },
    )
    assert "198.51.100.42" in prompt and "REMOTE-GPU-NODE" in prompt
    assert "- remote_note:" in prompt

    # If POST /sessions succeeds without prompt_submitted AND /submit+/input fail, fail closed to fallback
    class _BrokenSubmitHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, "harnesses_installed": ["awdk"]}).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            if self.path == "/sessions":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"id": "sess-orphan-1"}).encode("utf-8"))
                return
            self.send_response(409)
            self.end_headers()

        def do_DELETE(self):
            self.send_response(200)
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BrokenSubmitHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with mock.patch.object(mod, "HARNESS_PORTS", (port,)), \
             mock.patch.object(mod, "_find_awrun_bin", return_value=""), \
             mock.patch.object(mod, "FIX_DISPATCH_LOG", tmp_path / "fix-dispatches.jsonl"), \
             mock.patch.object(mod, "_read_token", return_value="tok-x"), \
             mock.patch.object(mod, "_submit_steer", return_value=True), \
             mock.patch.object(mod, "_ask_aither_agent", return_value={"reply": "fallback handled"}):
            res = mod._dispatch_autonomous_fix(
                "go fix it", {"id": "d-fail", "title": "Broken"}, home=tmp_path
            )
        assert res["backend"] == "chat-fallback"
    finally:
        srv.shutdown()
        srv.server_close()


def test_resolve_host_tailnet_ip_dynamic_sources(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AITHER_HOST_TAILNET_IPS", raising=False)
    monkeypatch.delenv("AWNIX_HOST_TAILNET_IPS", raising=False)
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    mod = _load_fairy_module()
    mod._TAILNET_HOST_CACHE = (0.0, {})

    # 1. Standalone unconfigured host has zero hardcoded owner/tailnet defaults
    assert not hasattr(mod, "_KNOWN_HOST_TAILNET_IPS")
    assert mod._resolve_host_tailnet_ip("unconfigured-peer", home=tmp_path) == ""

    # 2. Explicit tailnet_ip on card_ctx wins immediately
    assert (
        mod._resolve_host_tailnet_ip(
            "any-peer",
            {"tailnet_ip": "198.51.100.9"},
            home=tmp_path,
        )
        == "198.51.100.9"
    )

    # 3. awnix_mesh_config (~/.aither/mesh.json + ~/.aither/fleet_nodes.json) resolves peers & skips loopback
    aither_dir = tmp_path / ".aither"
    aither_dir.mkdir(parents=True)
    (aither_dir / "mesh.json").write_text(
        json.dumps(
            {
                "hosts": {
                    "render-box": "198.51.100.11",
                    "loopback-box": "127.0.0.1",
                },
                "peers": [
                    {
                        "id": "compute-node",
                        "url": "https://198.51.100.12:8362",
                        "aliases": ["compute-alias"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (aither_dir / "fleet_nodes.json").write_text(
        json.dumps(
            {
                "nodes": [
                    {"id": "edge-node", "label": "Edge", "url": "http://198.51.100.13:8362"},
                    {"id": "local-self", "label": "Local", "url": "http://127.0.0.1:8362"},
                ]
            }
        ),
        encoding="utf-8",
    )
    assert mod._resolve_host_tailnet_ip("render-box", home=tmp_path) == "198.51.100.11"
    assert mod._resolve_host_tailnet_ip("compute-alias", home=tmp_path) == "198.51.100.12"
    assert mod._resolve_host_tailnet_ip("edge-node", home=tmp_path) == "198.51.100.13"
    assert mod._resolve_host_tailnet_ip("loopback-box", home=tmp_path) == ""
    assert mod._resolve_host_tailnet_ip("local-self", home=tmp_path) == ""

    # 4. Env overrides (JSON or CSV) take precedence over mesh.json
    monkeypatch.setenv("AITHER_HOST_TAILNET_IPS", json.dumps({"render-box": "198.51.100.99"}))
    assert mod._resolve_host_tailnet_ip("render-box", home=tmp_path) == "198.51.100.99"
    monkeypatch.delenv("AITHER_HOST_TAILNET_IPS", raising=False)

    # 5. Live `tailscale status --json` fallback maps Self + Peer HostName & DNSName (IPv4 preferred)
    monkeypatch.delenv("AITHER_TEST_OFFLINE", raising=False)
    mod._TAILNET_HOST_CACHE = (0.0, {})
    fake_ts = json.dumps(
        {
            "Self": {
                "HostName": "local-laptop",
                "DNSName": "local-laptop.example.ts.net.",
                "TailscaleIPs": ["fd7a:115c:a1e0::1", "198.51.100.20"],
            },
            "Peer": {
                "peer-1": {
                    "HostName": "WORKSTATION-A",
                    "DNSName": "workstation-a.example.ts.net.",
                    "TailscaleIPs": ["198.51.100.21", "fd7a:115c:a1e0::2"],
                }
            },
        }
    )
    with mock.patch.object(mod.subprocess, "check_output", return_value=fake_ts) as mocked_ts:
        assert mod._resolve_host_tailnet_ip("workstation-a", home=tmp_path) == "198.51.100.21"
        assert mod._resolve_host_tailnet_ip("workstation-a.example.ts.net", home=tmp_path) == "198.51.100.21"
        assert mod._resolve_host_tailnet_ip("local-laptop", home=tmp_path) == "198.51.100.20"
        assert mocked_ts.call_count == 1  # cached across lookups


def test_dispatch_autonomous_fix_falls_back_to_chat_when_harness_unreachable(tmp_path: Path):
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
         mock.patch.object(mod, "_find_awrun_bin", return_value=""), \
         mock.patch.object(mod, "FIX_DISPATCH_LOG", tmp_path / "fix-dispatches.jsonl"), \
         mock.patch.object(mod, "_read_token", return_value="tok-x"), \
         mock.patch.object(mod, "_submit_steer", return_value=True), \
         mock.patch.object(mod, "_ask_aither_agent", side_effect=fake_chat):
        res = mod._dispatch_autonomous_fix("fix it", card_ctx, home=tmp_path)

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


def test_cloud_tokens_prefers_session_bearer_and_falls_back_on_401(tmp_path):
    mod = _load_fairy_module()
    sb = tmp_path / "session-bearer"
    sb.write_text("sb-tok-good\n", encoding="utf-8")
    af = tmp_path / "auth.json"
    af.write_text(json.dumps({"access_token": "auth-tok-backup"}), encoding="utf-8")

    with mock.patch.object(mod, "SESSION_BEARER_FILE", sb), \
         mock.patch.object(mod, "AUTH_FILE", af):
        toks = mod._read_cloud_tokens()
        assert toks == ["sb-tok-good", "auth-tok-backup"]

    seen_auths = []
    seen_bodies = []

    class _CloudHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            seen_auths.append(self.headers.get("Authorization"))
            length = int(self.headers.get("Content-Length") or 0)
            seen_bodies.append(json.loads(self.rfile.read(length).decode("utf-8")))
            if self.headers.get("Authorization") == "Bearer sb-tok-expired":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"error":"expired"}')
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CloudHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with mock.patch.object(mod, "HARNESS_PORTS", ()), \
             mock.patch.object(mod, "CLOUD_DECISIONS_URL", f"http://127.0.0.1:{port}/api/decisions"), \
             mock.patch.object(mod, "_read_cloud_tokens", return_value=["sb-tok-expired", "auth-tok-valid"]):
            ok = mod._submit_answer("d-mock-1", "ship_now", "clicked")
        assert ok is True
        assert seen_auths == ["Bearer sb-tok-expired", "Bearer auth-tok-valid"]
        assert seen_bodies[-1]["choice"] == "ship_now"
        assert seen_bodies[-1]["answer"] == "ship_now"
    finally:
        srv.shutdown()
        srv.server_close()


def test_humanize_option_label_and_verbal_yes_approval():
    mod = _load_fairy_module()
    # Bug 1C: must strip (Recommended)/★ and NEVER split hyphenated "Non-engineering" into "Non"
    lbl = mod._humanize_option_label({"key": "non_eng", "label": "★ (Recommended) Non-engineering / founder track"})
    assert lbl.lower().startswith("non"), lbl
    assert "non engineering" in lbl.lower() or "non-engineering" in lbl.lower(), f"garbled option label: {lbl!r}"

    # Bug 1B: "Yeah." / "Ship it" / "Do it" must select recommended/first option
    card = {
        "id": "d-test",
        "title": "Ship release?",
        "options": [
            {"key": "hold", "label": "Hold for later"},
            {"key": "ship", "label": "Ship Nixmas Prod + Publish Blog", "recommended": True},
        ],
    }
    for phrase in ("Yeah.", "yes", "ship it", "do it", "go ahead", "recommended"):
        intent, opt = mod.match_voice_to_card(phrase, card)
        assert intent == "answer", f"failed to match {phrase!r}"
        assert opt["key"] == "ship", f"expected recommended option for {phrase!r}, got {opt}"


def test_synthesize_chatterbox_tries_mesh_before_10004(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AWNIX_5090_HOST", "100.64.0.2")
    monkeypatch.setenv("AWNIX_AWZEAL_URL", "0")
    monkeypatch.delenv("AWNIX_SPARK_HOST", raising=False)
    mod = _load_fairy_module()
    tried = []

    def fake_try(url, payload, hdrs, timeout):
        tried.append(url)
        if url == "http://198.51.100.2:8768":
            return b"RIFF\x24\x00\x00\x00WAVEfmt "
        raise OSError("connection refused")

    with mock.patch.object(mod, "MESH_CLONER_URLS", ("https://198.51.100.2:8768", "http://198.51.100.2:8768")), \
         mock.patch.object(mod, "_try_awzeal_plane1_tts", return_value=None), \
         mock.patch.object(mod, "_try_cloner_url", side_effect=fake_try), \
         mock.patch.object(mod, "_report_cloner_health"):
        wav = mod._synthesize_chatterbox("Hello user", agent="aither")

    assert wav is not None and wav.startswith(b"RIFF")
    assert tried == [mod.CLONER_URL, "https://198.51.100.2:8768", "http://198.51.100.2:8768"]


def test_mesh_cloner_urls_empty_on_unconfigured_machine(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    for var in (
        "AWNIX_5090_HOST",
        "AWNIX_SPARK_HOST",
        "AWNIX_MESH_PEERS",
        "AITHER_MESH_PEERS",
        "AWNIX_AWZEAL_URL",
        "AITHER_AWZEAL_AUDIO_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    mod = _load_fairy_module()
    assert mod.MESH_CLONER_URLS == ()
    assert mod.AWZEAL_TTS_URL == ""


def test_start_of_utterance_wake_and_anti_eavesdrop_gates():
    mod = _load_fairy_module()
    # Mid-sentence "Aither" during dictation MUST be rejected
    assert mod._is_cold_wake_utterance("We are making Aither OS so fucking good right now") is False
    assert mod._is_cold_wake_utterance("system. That's what Aither computes.") is False
    assert mod._is_cold_wake_utterance("Also Aither keeps eavesdropping on my voice") is False

    # Start-of-utterance wake MUST be accepted
    assert mod._is_cold_wake_utterance("Hey Aither, what is my battery?") is True
    assert mod._is_cold_wake_utterance("Aither, open settings") is True
    assert mod._is_cold_wake_utterance("uh hey aither check status") is True
    assert mod._is_cold_wake_utterance("Hey fairy, read that card") is True

    # Tiny garbled follow-ups rejected when no active card, accepted for real commands
    assert mod._is_tiny_garbled_followup("also 8", has_active_card=False) is True
    assert mod._is_tiny_garbled_followup("8", has_active_card=False) is True
    assert mod._is_tiny_garbled_followup("uh", has_active_card=False) is True
    assert mod._is_tiny_garbled_followup("stop", has_active_card=False) is False
    assert mod._is_tiny_garbled_followup("yes", has_active_card=False) is False
    assert mod._is_tiny_garbled_followup("also 8", has_active_card=True) is False


def test_external_mic_yield_and_session_context_injection(tmp_path):
    mod = _load_fairy_module()
    sample_pactl = (
        'Source Output #42\n'
        '\tCorked: no\n'
        '\tProperties:\n'
        '\t\tapplication.name = "Chromium"\n'
        '\t\tapplication.process.binary = "chromium-browser"\n'
        '\t\tapplication.process.id = "999999"\n'
    )
    busy, app = mod._is_external_mic_busy(pactl_output=sample_pactl)
    assert busy is True and app == "Chromium"

    self_only_pactl = (
        'Source Output #11\n'
        '\tCorked: no\n'
        '\tProperties:\n'
        '\t\tapplication.name = "pw-record"\n'
        '\t\tapplication.process.binary = "pw-record"\n'
        '\t\tapplication.process.id = "12345"\n'
    )
    assert mod._is_external_mic_busy(pactl_output=self_only_pactl) == (False, "")

    ctx_file = tmp_path / "active-session-context.json"
    ctx_file.write_text(json.dumps({
        "sessions": [{
            "channel": "#session-8b61ff51",
            "turns": [
                {"role": "user", "text": "Fix the Aither sidebar push mode"},
                {"role": "assistant", "text": "Sidebar push mode deployed on awnix0."},
            ],
        }]
    }), encoding="utf-8")
    with mock.patch.object(mod, "ACTIVE_SESSION_CTX_FILE", ctx_file), \
         mock.patch.object(mod, "CONTEXTD_URL", "http://127.0.0.1:1/unreachable"):
        snippet = mod._fetch_active_session_context(timeout=0.5)
    assert "[ACTIVE WORKSPACE & ANTIGRAVITY SESSION CONTEXT]" in snippet
    assert "#session-8b61ff51" in snippet
    assert "Fix the Aither sidebar push mode" in snippet


def test_phonetics_separated_from_display_and_clean_card_announcement():
    mod = _load_fairy_module()
    # Display text & logs must NEVER contain "Eigh-therium" or "Clawd"
    disp = mod.clean_for_speech("Aitherium and Claude on awnix")
    assert "Aitherium" in disp and "Claude" in disp
    assert "Eigh-therium" not in disp and "Clawd" not in disp
    # TTS phonetics applied ONLY right before synthesis
    tts = mod._apply_tts_phonetics(disp)
    assert "Eigh-therium" in tts and "Clawd" in tts and "aw-nix" in tts

    # Card announcement reads all 3 options cleanly and never ends with dangling "Want to."
    card = {
        "id": "d-7777",
        "title": "GOAL: Ship release",
        "options": [
            {"key": "approve", "label": "Approve"},
            {"key": "hold", "label": "Hold"},
            {"key": "reject", "label": "Reject"},
        ],
    }
    spoken = mod._fallback_human_card_summary(card, include_options=True)
    assert "Want to." not in spoken
    assert "Approve, Hold, or Reject?" in spoken


def test_announced_cards_persist_and_backlog_never_reblasts(tmp_path):
    mod = _load_fairy_module()
    ann_file = tmp_path / "fairy-announced-cards.json"
    now = 1_800_000_000.0

    with mock.patch.object(mod, "BUBBLE_ANNOUNCED_FILE", ann_file):
        # Write one fresh ID and one >30d expired ID
        ann_file.write_text(json.dumps({"d-old-seen": now - 600, "d-ancient": now - (35 * 86400)}), encoding="utf-8")
        loaded = mod._load_announced_cards(now=now)
        assert "d-old-seen" in loaded
        assert "d-ancient" not in loaded

        # Persisted mark survives a fresh reload
        mod._mark_cards_announced(["d-7g3x", "d-ewc4"], now=now)
        reloaded = mod._load_announced_cards(now=now + 10)
        assert {"d-old-seen", "d-7g3x", "d-ewc4"}.issubset(reloaded.keys())

    # Scenario 1: Startup fetch failed (seeded 0), then first successful poll returns 2 backlog cards ->
    # MUST seed them silently (to_announce == []) instead of blasting all old cards at once.
    announced = set()
    to_ann, seen, seeded = mod._select_new_cards_to_announce(
        [], announced, daemon_started_at=now, backlog_seeded=False, fetch_ok=False
    )
    assert to_ann == [] and seen == [] and seeded is False

    backlog = [
        {"id": "d-7g3x", "title": "awrise: org-hera-newsroom-wire failed", "created_at": now - 7200},
        {"id": "d-ewc4", "title": "Eusyra watchdog: awzeal", "created_at": now - 300000},
    ]
    to_ann, seen, seeded = mod._select_new_cards_to_announce(
        backlog, announced, daemon_started_at=now, backlog_seeded=seeded, fetch_ok=True
    )
    assert to_ann == []
    assert set(seen) == {"d-7g3x", "d-ewc4"}
    assert seeded is True

    # Scenario 2: Even after backlog_seeded=True, an old pre-startup card surfacing later (e.g. pagination)
    # MUST be seeded silently, while a genuinely brand-new card IS announced exactly once.
    mixed = [
        {"id": "d-v3jg", "title": "3-day-old watchdog card", "created_at": now - 250000},
        {"id": "d-new1", "title": "Fresh deploy approval", "created_at": now + 5},
    ]
    to_ann, seen, seeded = mod._select_new_cards_to_announce(
        mixed, announced, daemon_started_at=now, backlog_seeded=seeded, fetch_ok=True
    )
    assert [c["id"] for c in to_ann] == ["d-new1"]
    assert set(seen) == {"d-v3jg", "d-new1"}

    # Second pass with the same cards announces nothing
    to_ann2, seen2, _ = mod._select_new_cards_to_announce(
        mixed, announced, daemon_started_at=now, backlog_seeded=seeded, fetch_ok=True
    )
    assert to_ann2 == [] and seen2 == []


def test_fetch_cloud_cards_retries_backup_token_and_reports_status():
    mod = _load_fairy_module()
    seen_auths = []

    class _CloudListHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            seen_auths.append(self.headers.get("Authorization"))
            if self.headers.get("Authorization") == "Bearer expired-tok":
                self.send_response(401)
                self.end_headers()
                self.wfile.write(b'{"error":"unauthorized"}')
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            payload = {
                "decisions": [
                    {"id": "d-open1", "status": "open", "kind": "decision", "title": "Approve?"},
                    {"id": "d-cred1", "status": "open", "kind": "credential", "title": "Secret"},
                ]
            }
            self.wfile.write(json.dumps(payload).encode("utf-8"))

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CloudListHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        mod._CLOUD_CACHE.update({"ts": 0.0, "cards": [], "ok": False})
        with mock.patch.object(mod, "CLOUD_DECISIONS_URL", f"http://127.0.0.1:{port}/api/decisions"), \
             mock.patch.object(mod, "_read_cloud_tokens", return_value=["expired-tok", "good-tok"]):
            cards, ok = mod._fetch_cloud_cards_with_status()
        assert ok is True
        assert [c["id"] for c in cards] == ["d-open1"]
        assert seen_auths == ["Bearer expired-tok", "Bearer good-tok"]

        # Transient network outage must NOT wipe previously cached cards and must report ok=False
        mod._CLOUD_CACHE["ts"] = 0.0
        with mock.patch.object(mod, "CLOUD_DECISIONS_URL", "http://127.0.0.1:1/unreachable"), \
             mock.patch.object(mod, "_read_cloud_tokens", return_value=["good-tok"]):
            cards2, ok2 = mod._fetch_cloud_cards_with_status()
        assert ok2 is False
        assert [c["id"] for c in cards2] == ["d-open1"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_submit_answer_detailed_surfaces_exact_http_error_and_bubble_autodismiss_invariants():
    mod = _load_fairy_module()

    class _Err404Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            _ = self.rfile.read(length)
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"detail":"no such wake: aither-core-swarm-neurons"}')

    real_urlopen = mod.urllib.request.urlopen

    def _isolated_urlopen(req, *args, **kwargs):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if "127.0.0.1:9446" in url or "localhost:9446" in url:
            raise mod.urllib.error.URLError("isolated :9446 in unit test")
        return real_urlopen(req, *args, **kwargs)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Err404Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with mock.patch.object(mod, "HARNESS_PORTS", ()), \
             mock.patch.object(mod, "CLOUD_DECISIONS_URL", f"http://127.0.0.1:{port}/api/decisions"), \
             mock.patch.object(mod, "_read_cloud_tokens", return_value=["tok-1"]), \
             mock.patch.object(mod.urllib.request, "urlopen", side_effect=_isolated_urlopen), \
             mock.patch.object(mod.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="", stderr="no such card")):
            ok, detail = mod._submit_answer_detailed("d-e39f", "fix", "clicked")
        assert ok is False
        assert "404" in detail
        assert "no such wake: aither-core-swarm-neurons" in detail
    finally:
        srv.shutdown()
        srv.server_close()

    # Static regression checks on awnix-fairy-voice bubble UX invariants:
    src = FAIRY_BIN.read_text(encoding="utf-8")
    assert 'st["answered"] = True' in src
    assert 'st["engaged"] = False' in src
    assert "_schedule_close(2200, after_answer=True)" in src
    assert "_spawn_detached_ack(" in src
    assert '"--speak-ack"' in src
    assert "fairy-bubble.log" in src

    # Duplicate Electron Desk nudge + action card stay muted on awnix Linux (native awnix-fairy-voice owns bubbles):
    hypr_src = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "pin, title:^(Aither spirit|Aither swarm" not in hypr_src
    assert "special:desk-nudge-muted silent, class:^(Desk)$, title:^(Aither nudge)$" in hypr_src
    assert "special:desk-nudge-muted silent, class:^(desk|Desk)$, title:^(Aither Fairy Action Card)$" in hypr_src

    # Parity check: encasing-shell-bubble.html clears engaged/busy before scheduling post-answer hide:
    win_bubble = (LINUX_DIR.parent / "windows" / "encasing-shell-bubble.html").read_text(encoding="utf-8")
    assert "afterAnswer: true" in win_bubble
    assert "engaged = false;" in win_bubble


def test_pw_dump_call_and_camera_detection_and_speech_dnd_gate(tmp_path):
    mod = _load_fairy_module()

    # 1. Idle/suspended PipeWire nodes + self echo-cancel/pw-record must NOT look busy
    idle_pw = [
        {
            "id": 36,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "running",
                "props": {"media.class": "Stream/Input/Audio", "node.name": "echo-cancel-capture"},
            },
        },
        {
            "id": 53,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "running",
                "props": {
                    "media.class": "Stream/Input/Audio",
                    "application.name": "pw-record",
                    "application.process.binary": "pw-record",
                    "application.process.id": "12345",
                },
            },
        },
        {
            "id": 52,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "suspended",
                "props": {"media.class": "Video/Source", "media.role": "Camera", "node.name": "v4l2_input.cam0"},
            },
        },
    ]
    assert mod._is_external_mic_busy(pw_dump_objects=idle_pw) == (False, "")

    # 2. Active Chromium call input stream MUST trigger busy without pactl
    call_pw = idle_pw + [
        {
            "id": 107,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "running",
                "props": {
                    "media.class": "Stream/Input/Audio",
                    "application.name": "Chromium input",
                    "application.process.binary": "chromium-browser",
                    "application.process.id": "2182283",
                },
            },
        },
    ]
    busy, app = mod._is_external_mic_busy(pw_dump_objects=call_pw)
    assert busy is True and "Chromium" in app

    # 3. Running webcam on video call (even if user muted mic!) MUST trigger auto-DND
    cam_pw = [
        {
            "id": 52,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "running",
                "props": {
                    "media.class": "Video/Source",
                    "media.role": "Camera",
                    "node.description": "Laptop Webcam Module",
                },
            },
        },
    ]
    cam_busy, cam_app = mod._is_external_mic_busy(pw_dump_objects=cam_pw)
    assert cam_busy is True and "Camera" in cam_app

    # 4. Manual mute + timed mute expiry + speak_as_fairy gating (unprompted blocked, force=True allowed)
    cfg = tmp_path / "fairy-alerts.json"
    with mock.patch.object(mod, "FAIRY_CFG_FILE", cfg), \
         mock.patch.object(mod, "_log_history") as _log_m, \
         mock.patch.object(mod, "_synthesize_chatterbox", return_value=b"RIFF") as synth_m, \
         mock.patch.object(mod, "_surface_visual_fairy_bubble"), \
         mock.patch.object(mod, "_play_via_fairy_or_local", return_value=True):
        mod._set_alerts_enabled(False, notify_ui=False, path=cfg)
        assert mod._alerts_enabled() is False
        assert mod.speak_as_fairy("New decision card waiting.", force=False) is False
        assert synth_m.call_count == 0

        # Explicit user read (--read-now / force=True) still speaks
        assert mod.speak_as_fairy("Explicit read request.", force=True) is True
        assert synth_m.call_count == 1

        # Expired timed mute auto-unmutes
        cfg.write_text(json.dumps({"enabled": False, "until": 1.0}), encoding="utf-8")
        assert mod._alerts_enabled() is True

        # Active video call suppresses unprompted speech even when manual DND is off
        with mock.patch.object(mod, "_cached_external_call_busy", return_value=(True, "Chromium input")):
            assert mod.speak_as_fairy("Card during call.", force=False) is False
            assert synth_m.call_count == 1

    # 5. Waybar inbox JSON reflects active / manual DND / auto-call DND states cleanly
    p_on = mod._waybar_inbox_payload(open_count=2, alerts_enabled=True, call_busy=(False, ""))
    assert p_on["class"] == "waiting" and "\uf0a2" in p_on["text"] and "2" in p_on["text"]
    p_dnd = mod._waybar_inbox_payload(open_count=2, alerts_enabled=False, call_busy=(False, ""))
    assert p_dnd["class"] == "dnd" and "\uf1f6" in p_dnd["text"] and "MUTED" in p_dnd["tooltip"]
    p_call = mod._waybar_inbox_payload(open_count=1, alerts_enabled=True, call_busy=(True, "Chromium input"))
    assert p_call["class"] == "call-dnd" and "\uf1f6" in p_call["text"] and "Chromium input" in p_call["tooltip"]

    # 6. Dedicated 1-tap Waybar Fairy Voice button payload
    f_on = mod._waybar_fairy_payload(alerts_enabled=True, call_busy=(False, ""))
    assert f_on["class"] == "on" and f_on["text"] == "\U000f050a"
    f_dnd = mod._waybar_fairy_payload(alerts_enabled=False, call_busy=(False, ""))
    assert f_dnd["class"] == "dnd" and f_dnd["text"] == "\U000f050b"
    f_call = mod._waybar_fairy_payload(alerts_enabled=True, call_busy=(True, "Zoom"))
    assert f_call["class"] == "call-dnd" and f_call["text"] == "\U000f050b" and "Zoom" in f_call["tooltip"]


def test_clean_for_speech_preserves_decimal_numbers_and_strips_hex_hashes():
    mod = _load_fairy_module()
    raw = "Snapshot xray-1797424455 at timestamp 1797424455.82603 commit deadbeef1234"
    cleaned = mod.clean_for_speech(raw, max_chars=240)
    assert "1797424455" in cleaned, cleaned
    assert "1797424455.82603" in cleaned, cleaned
    assert "deadbeef1234" not in cleaned, cleaned


def test_waybar_inbox_never_polls_unauthenticated_10001_decisions():
    mod = _load_fairy_module()
    seen_urls = []

    class _FakeResp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return b'{"decisions": [{"id": "d-1"}, {"id": "d-2"}]}'

    def _fake_urlopen(req, timeout=1.0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        seen_urls.append(url)
        return _FakeResp()

    with mock.patch.object(mod.urllib.request, "urlopen", side_effect=_fake_urlopen):
        p = mod._waybar_inbox_payload(alerts_enabled=True, call_busy=(False, ""))
    assert all(":10001/decisions" not in u for u in seen_urls), seen_urls
    assert "2" in p["text"]


def test_agent_chat_fallback_reports_timeout_truthfully():
    mod = _load_fairy_module()
    mod._LAST_AGENT_CHAT_ERROR["msg"] = "TimeoutError: timed out"
    msg = mod._format_agent_chat_fallback("Could not reach local agent (:10001/chat) — try Chat.")
    assert "timed out" in msg.lower(), msg
    mod._LAST_AGENT_CHAT_ERROR["msg"] = ""
    msg2 = mod._format_agent_chat_fallback("Could not reach local agent (:10001/chat) — try Chat.")
    assert msg2 == "Could not reach local agent (:10001/chat) — try Chat."


def test_dispatch_autonomous_fix_awrun_http_dedupes_50_flapping_alerts(tmp_path: Path):
    mod = _load_fairy_module()
    state = {"runs": [], "submit_calls": 0, "last_submit": None}

    class _FakeAwrunHarness(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            if self.path == "/health":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, "harnesses_installed": ["awdk"]}).encode())
                return
            if self.path.startswith("/awrun/queue"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"runs": list(state["runs"])}).encode())
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if self.path == "/awrun/submit":
                state["submit_calls"] += 1
                state["last_submit"] = body
                item = {
                    "id": f"r-fix{state['submit_calls']:04d}",
                    "kind": body.get("kind"),
                    "status": "queued",
                    "spec": body.get("spec") or {},
                }
                state["runs"].append(item)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(item).encode())
                return
            self.send_response(404)
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FakeAwrunHarness)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    receipt_log = tmp_path / ".aither" / "ops" / "fix-dispatches.jsonl"
    card_ctx = {
        "id": "d-flap-1",
        "title": "Eusyra watchdog: darkmatter unrecoverable",
        "host": "DESKTOP-EG38V5F",
        "source": "eusyra-watchdog",
        "facts": ["target=darkmatter", "unit=aither-darkmatter-core.service"],
    }
    decisions_sent = []
    try:
        def wm_low(**_kw):
            return {"reachable": True, "ok": True, "low_risk": True, "mean_surprise": 0.2}

        with mock.patch.object(mod, "HARNESS_PORTS", (port,)), \
             mock.patch.object(mod, "_find_awrun_bin", return_value=""), \
             mock.patch.object(mod, "_read_token", return_value="tok-awrun"), \
             mock.patch.object(mod, "_submit_steer", return_value=True), \
             mock.patch.object(
                 mod,
                 "_emit_decisions_receipt",
                 side_effect=lambda line, **_kw: decisions_sent.append(line) or True,
             ):
            outs = [
                mod._dispatch_autonomous_fix(
                    "Watchdog auto-heal darkmatter",
                    card_ctx,
                    autonomous=True,
                    home=tmp_path,
                    dispatch_log=receipt_log,
                    world_model_probe=wm_low,
                )
                for _ in range(50)
            ]

        assert state["submit_calls"] == 1
        assert outs[0]["ok"] is True
        assert outs[0]["backend"] == "awrun"
        assert outs[0]["deduped"] is False
        assert outs[0]["dedupe_key"] == "fix:desktop-eg38v5f:darkmatter"
        assert outs[0]["tier"] == 0
        assert outs[0]["run_id"] == "r-fix0001"
        assert len(decisions_sent) == 1
        assert "fix:desktop-eg38v5f:darkmatter" in decisions_sent[0]
        assert all(o["deduped"] is True and o["run_id"] == "r-fix0001" for o in outs[1:])

        lines = [json.loads(x) for x in receipt_log.read_text(encoding="utf-8").splitlines()]
        assert len(lines) == 50
        assert sum(1 for x in lines if x["deduped"]) == 49
        assert sum(1 for x in lines if not x["deduped"]) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_dispatch_autonomous_fix_awrun_cli_and_race_dedupe(tmp_path: Path):
    mod = _load_fairy_module()
    receipt_log = tmp_path / "fix-dispatches.jsonl"
    card_ctx = {
        "id": "d-cli-1",
        "title": "Eusyra watchdog: stage unrecoverable",
        "host": "DESKTOP-EG38V5F",
        "facts": ["target=stage"],
    }
    calls = []

    def fake_run(argv, **_kw):
        calls.append(list(argv))
        if argv[1] == "queue":
            if len(calls) == 1:
                return mock.Mock(returncode=0, stdout="[]", stderr="")
            return mock.Mock(
                returncode=0,
                stdout=json.dumps([
                    {"id": "r-race99", "name": "fix.desktop-eg38v5f.stage", "status": "queued"}
                ]),
                stderr="",
            )
        if argv[1] == "submit":
            if len([c for c in calls if c[1] == "submit"]) == 1:
                assert "--name" in argv
                assert "fix.desktop-eg38v5f.stage" in argv
                assert "--lineage" in argv
                assert "intent=fix:desktop-eg38v5f:stage" in argv
                return mock.Mock(
                    returncode=0,
                    stdout=json.dumps({"id": "r-cli01", "status": "queued"}),
                    stderr="",
                )
            return mock.Mock(
                returncode=2,
                stdout="",
                stderr="ERROR: an open run is already named 'fix.desktop-eg38v5f.stage'",
            )
        return mock.Mock(returncode=1, stdout="", stderr="unexpected")

    def wm_low(**_kw):
        return {"reachable": True, "ok": True, "low_risk": True, "mean_surprise": 0.1}

    with mock.patch.object(mod, "HARNESS_PORTS", ()), \
         mock.patch.object(mod, "_find_awrun_bin", return_value="/fake/awrun"), \
         mock.patch.object(mod.subprocess, "run", side_effect=fake_run), \
         mock.patch.object(mod, "_submit_steer", return_value=True):
        res1 = mod._dispatch_autonomous_fix(
            "Heal stage",
            card_ctx,
            home=tmp_path,
            dispatch_log=receipt_log,
            world_model_probe=wm_low,
        )
        assert res1["ok"] is True
        assert res1["backend"] == "awrun"
        assert res1["transport"] == "cli"
        assert res1["run_id"] == "r-cli01"
        assert res1["deduped"] is False

        # Second call sees active run in queue -> deduped without calling submit
        res2 = mod._dispatch_autonomous_fix(
            "Heal stage",
            card_ctx,
            home=tmp_path,
            dispatch_log=receipt_log,
            world_model_probe=wm_low,
        )
        assert res2["ok"] is True
        assert res2["deduped"] is True
        assert res2["run_id"] == "r-race99"

    # Simulate race where queue returned [] then submit returned "already named"
    race_calls = []

    def fake_race_run(argv, **_kw):
        race_calls.append(list(argv))
        if argv[1] == "queue":
            if len(race_calls) == 1:
                return mock.Mock(returncode=0, stdout="[]", stderr="")
            return mock.Mock(
                returncode=0,
                stdout=json.dumps([
                    {"id": "r-winner", "name": "fix.desktop-eg38v5f.stage", "status": "queued"}
                ]),
                stderr="",
            )
        return mock.Mock(
            returncode=2,
            stdout="",
            stderr="ERROR: an open run is already named 'fix.desktop-eg38v5f.stage'",
        )

    with mock.patch.object(mod, "HARNESS_PORTS", ()), \
         mock.patch.object(mod, "_find_awrun_bin", return_value="/fake/awrun"), \
         mock.patch.object(mod.subprocess, "run", side_effect=fake_race_run), \
         mock.patch.object(mod, "_submit_steer", return_value=True):
        res3 = mod._dispatch_autonomous_fix(
            "Heal stage",
            card_ctx,
            home=tmp_path,
            dispatch_log=receipt_log,
            world_model_probe=wm_low,
        )
        assert res3["ok"] is True
        assert res3["deduped"] is True
        assert res3["run_id"] == "r-winner"


def test_autonomy_policy_three_tiers_world_model_and_fail_closed(tmp_path: Path):
    mod = _load_fairy_module()

    def wm_low(**_kw):
        return {"reachable": True, "ok": True, "low_risk": True, "mean_surprise": 0.25}

    def wm_high(**_kw):
        return {
            "reachable": True,
            "ok": True,
            "low_risk": False,
            "mean_surprise": 3.4,
            "detail": "high surprise",
        }

    # 1. Tier 0 allowlisted safe service + low-risk WorldModel -> auto-eligible
    d0 = mod._evaluate_autonomy_policy(
        "Watchdog heal darkmatter",
        {"host": "desktop-eg38v5f", "facts": ["target=darkmatter"]},
        explicit_human_approval=False,
        world_model_probe=wm_low,
        home=tmp_path,
    )
    assert d0["tier"] == 0
    assert d0["allowed"] is True
    assert d0["auto_eligible"] is True
    assert d0["dedupe_key"] == "fix:desktop-eg38v5f:darkmatter"

    # 2. Tier 0 target when WorldModel flags high risk -> escalates fail-closed to Tier 2
    d0_high = mod._evaluate_autonomy_policy(
        "Watchdog heal darkmatter",
        {"host": "desktop-eg38v5f", "facts": ["target=darkmatter"]},
        explicit_human_approval=False,
        world_model_probe=wm_high,
        home=tmp_path,
    )
    assert d0_high["tier"] == 2
    assert d0_high["allowed"] is False
    assert d0_high["requires_human_approval"] is True

    # 3. Tier 1 code/config fix -> requires approval by default, auto-eligible when opted in
    d1_default = mod._evaluate_autonomy_policy(
        "Patch parser bug and open PR",
        {"host": "awnix0", "source": "ci", "target": "parser-unit"},
        explicit_human_approval=False,
        home=tmp_path,
    )
    assert d1_default["tier"] == 1
    assert d1_default["allowed"] is False

    pol_file = tmp_path / ".aither" / "autonomy-policy.json"
    pol_file.parent.mkdir(parents=True)
    pol_file.write_text(json.dumps({"auto_dispatch_tier1": True}), encoding="utf-8")
    d1_optin = mod._evaluate_autonomy_policy(
        "Patch parser bug and open PR",
        {"host": "awnix0", "source": "ci", "target": "parser-unit"},
        explicit_human_approval=False,
        home=tmp_path,
    )
    assert d1_optin["tier"] == 1
    assert d1_optin["allowed"] is True

    # 4. Tier 2 (prod release / billing / destructive / unknown) -> ALWAYS blocked unattended
    for bad_msg, bad_ctx in (
        ("Promote prod release", {"host": "awnix0", "ring": "prod", "target": "darkmatter"}),
        ("Fix stripe billing webhook", {"host": "awnix0", "target": "billing"}),
        ("Run rm -rf on cache", {"host": "awnix0", "target": "darkmatter"}),
        ("Mystery alert", {"host": "awnix0", "target": "unknown-mystery-svc"}),
    ):
        d2 = mod._evaluate_autonomy_policy(
            bad_msg,
            bad_ctx,
            explicit_human_approval=False,
            world_model_probe=wm_low,
            home=tmp_path,
        )
        assert d2["tier"] == 2, f"expected Tier 2 for {bad_msg!r}, got {d2}"
        assert d2["allowed"] is False
        assert d2["requires_human_approval"] is True

    # 5. Corrupt autonomy-policy.json fails closed even for Tier 0 allowlisted targets
    pol_file.write_text("{broken json", encoding="utf-8")
    d_corrupt = mod._evaluate_autonomy_policy(
        "Heal darkmatter",
        {"host": "desktop-eg38v5f", "facts": ["target=darkmatter"]},
        explicit_human_approval=False,
        world_model_probe=wm_low,
        home=tmp_path,
    )
    assert d_corrupt["tier"] == 2
    assert d_corrupt["allowed"] is False
    assert d_corrupt["policy_valid"] is False


def test_awrun_agent_validation_and_visible_receipt_warnings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    mod = _load_fairy_module()

    # Rejects flag injection, traversal, spaces, and falls back to safe "aither"
    for bad in ("--exec=rm", "-v", "../evil", "bad name", "aither;id", "x" * 70):
        resolved = mod._resolve_awrun_agent(
            {"awrun_agent": bad}, {"awrun_agent": ""}, home=tmp_path
        )
        assert resolved == "aither", f"should reject unsafe agent {bad!r}, got {resolved!r}"

    assert (
        mod._resolve_awrun_agent({"awrun_agent": "Atlas-01.ops"}, home=tmp_path) == "atlas-01.ops"
    )

    # Receipt write logs warning to stderr on failure rather than silently swallowing
    bad_path = tmp_path / "as_dir"
    bad_path.mkdir()
    assert mod._record_fix_dispatch_receipt({"ok": True}, log_path=bad_path) is None
    err = capsys.readouterr().err
    assert "fix dispatch receipt write failed" in err

    # Respects AITHER_FIX_DISPATCH_LOG override
    env_log = tmp_path / "custom-ops" / "receipts.jsonl"
    monkeypatch.setenv("AITHER_FIX_DISPATCH_LOG", str(env_log))
    written = mod._record_fix_dispatch_receipt({"dedupe_key": "fix:n1:stage", "ok": True})
    assert written == env_log and env_log.is_file()

    # _emit_decisions_receipt warns on stderr on non-zero awrelay exit
    fake_awrelay = tmp_path / ".local" / "bin" / "awrelay"
    fake_awrelay.parent.mkdir(parents=True)
    fake_awrelay.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    fake_awrelay.chmod(0o755)
    with mock.patch.object(
        mod.subprocess, "run", return_value=mock.Mock(returncode=2, stdout="", stderr="offline")
    ):
        assert mod._emit_decisions_receipt("test receipt", home=tmp_path) is False
    err2 = capsys.readouterr().err
    assert "awrelay #decisions receipt failed" in err2








