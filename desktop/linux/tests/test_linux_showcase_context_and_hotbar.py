"""Comprehensive tests for F5.1a Bounded Context (aither.context.v1), Secret Scrubbing,
awnix-agent-do integration, and awnix-mmo-hotbar 4-tier adaptive decks & slot dispatch."""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import os
import socket
import stat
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


def test_context_envelope_bounds_ring_cap_and_secret_scrubbing(tmp_path: Path) -> None:
    ce = _load("awnix_context_env_test", "awnix_context_envelope.py")

    secret_samples = [
        "sk-ant-" + "api03-ABCDEF1234567890secretvalue",
        "sk-proj-" + "XYZ9876543210abcdef123456",
        "sk_" + "live_51AbCdEfGhIjKlMnOpQrStUvWxYz",
        "ghp_" + "1234567890abcdefghijklmnopqrstuvwxyz",
        "github_" + "pat_11ABCDEFGH_0123456789abcdefABCDEF",
        "AKIA" + "IOSFODNN7EXAMPLE",
        "xoxb" + "-1234567890-1234567890-abcdefghijklmnop",
        "aither_sk_" + "supersecretkey99887766",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAtestkeymaterial\n-----END RSA PRIVATE KEY-----",
        "password=MySuperSecretPass123!",
        "api_key=AbCdEfGh12345678IjKlMnOp",
        "TokenValueAbCdEfGh1234567890XyZ",
    ]
    for sample in secret_samples:
        assert ce.looks_secret(sample) is True, f"Expected looks_secret=True for {sample[:24]}"
        scrubbed, red_cnt = ce.scrub_text(sample)
        assert red_cnt >= 1
        assert "[REDACTED_SECRET]" in scrubbed
        assert "MySuperSecretPass123" not in scrubbed
        assert "testkeymaterial" not in scrubbed
        assert "supersecretkey99887766" not in scrubbed

    # Normal paths and benign prose must NOT be falsely redacted
    clean_text, clean_cnt = ce.scrub_text("Editing /home/operator/dev/aitheros-ui/desktop/linux/awnix-agent-do")
    assert clean_cnt == 0 and "[REDACTED_SECRET]" not in clean_text

    # Build envelope from probed data containing secrets in title & clipboard
    env_path = tmp_path / "rt" / "aither" / "context-envelope.json"
    probed = {
        "os_tier": "hearth",
        "workspace_id": "ws-2",
        "active_window": {
            "id": "0xabc",
            "title": "config.env — api_key=sk-ant-api03-SECRET9988776655",
            "app_id": "Code",
            "backend": "hyprctl",
        },
        "clipboard": "export TOKEN=ghp_1234567890abcdefghijklmnopqrstuvwxyz\nBearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIn0.sig1234567890",
        "scrub_redactions": 0,
    }
    env_doc = ce.build_context_envelope(
        session_id="sess-test",
        active_verb="code",
        probed=probed,
        home=tmp_path,
        xdg_runtime_dir=tmp_path / "rt",
        state_path=env_path,
        persist=True,
    )
    assert env_doc["schema"] == "aither.context.v1"
    assert env_doc["os_tier"] == "homeos"
    assert env_doc["privacy_tier"] == "local_strict"
    assert env_doc["scrubbed"] is True
    assert env_doc["scrub_redactions"] >= 3
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600

    disk_raw = env_path.read_text(encoding="utf-8")
    assert "SECRET9988776655" not in disk_raw
    assert "ghp_1234567890" not in disk_raw
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in disk_raw

    # Append 9 steps -> ring buffer MUST strictly cap at <= 6, summary <= 4000 chars
    cur = env_doc
    for i in range(9):
        cur = ce.append_step(
            cur,
            action=f"act_{i}",
            target="editor",
            summary=(f"Step {i} " + ("x" * 350) + f" sk-proj-SECRETSTEP{i}1234567890"),
            outcome="ok",
            state_path=env_path,
            home=tmp_path,
            persist=True,
        )
    assert len(cur["recent_steps"]) == 6
    assert cur["recent_steps"][0]["action"] == "act_3"
    assert cur["recent_steps"][-1]["action"] == "act_8"
    assert len(cur["context_summary"]) <= 4000
    assert "SECRETSTEP" not in env_path.read_text(encoding="utf-8")

    # Clear envelope resets recent_steps and context_summary cleanly
    cleared = ce.clear_context_envelope(state_path=env_path, home=tmp_path)
    assert cleared["recent_steps"] == []
    assert cleared["context_summary"] == ""


def test_context_probe_user_sock_safety_and_agent_do_end_to_end(tmp_path: Path) -> None:
    ce = _load("awnix_context_env_probe_test", "awnix_context_envelope.py")
    ado = _load("awnix_agent_do_test", "awnix-agent-do")

    # Preserve Calm-Obsidian CSS invariants in awnix-agent-do
    ado_src = (LINUX_DIR / "awnix-agent-do").read_text(encoding="utf-8")
    for neon in ("#00E5FF", "#FF2BD6", "#8B5CF6"):
        assert neon.lower() not in ado_src.lower()
    assert "#111214" in ado_src and "#6ea8fe" in ado_src

    # Mock contextd Unix socket + user.sock safety check
    rt_dir = tmp_path / "rt"
    (rt_dir / "aither").mkdir(parents=True)
    ctx_sock = rt_dir / "awnix-contextd.sock"
    ctx_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    ctx_srv.bind(str(ctx_sock))
    ctx_srv.listen(2)

    def _serve_ctx():
        conn, _ = ctx_srv.accept()
        conn.recv(512)
        conn.sendall(json.dumps({"active_app": "Code", "active_title": "app.py", "workspace": "3"}).encode("utf-8"))
        conn.close()

    t_ctx = threading.Thread(target=_serve_ctx, daemon=True)
    t_ctx.start()

    # Create user.sock with safe 0600 permissions and listen for bus emission
    u_sock = rt_dir / "aither" / "user.sock"
    u_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    u_srv.bind(str(u_sock))
    os.chmod(u_sock, 0o600)
    u_srv.listen(2)
    bus_received: List[Dict[str, Any]] = []

    def _serve_user():
        conn, _ = u_srv.accept()
        raw = conn.recv(8192).decode("utf-8", errors="replace").strip()
        if raw:
            bus_received.append(json.loads(raw))
        conn.close()

    t_u = threading.Thread(target=_serve_user, daemon=True)
    t_u.start()

    # Mock :10001/chat HTTP endpoint to inspect received context_envelope & model_route
    received_posts: List[Dict[str, Any]] = []

    class _ChatHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            received_posts.append(body)
            out = json.dumps({"reply": "Fixed app.py lint issue."}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ChatHandler)
    port = srv.server_address[1]
    t_http = threading.Thread(target=srv.serve_forever, daemon=True)
    t_http.start()

    try:
        probed = ce.probe_desktop_context(
            home=tmp_path,
            xdg_runtime_dir=rt_dir,
            contextd_sock=ctx_sock,
            contextd_url="",
            user_sock=u_sock,
            awdive_url="",
            clip_runner=lambda: "sk-live-secret-token-should-be-redacted-12345",
        )
        assert probed["active_window"]["backend"] == "awnix-contextd-sock"
        assert probed["active_window"]["app_id"] == "Code"
        assert probed["user_sock"]["safe"] is True
        assert "should-be-redacted" not in probed["clipboard"]

        state_file = rt_dir / "aither" / "context-envelope.json"
        env_doc = ce.build_context_envelope(
            session_id="awnix-agent-do",
            probed=probed,
            home=tmp_path,
            xdg_runtime_dir=rt_dir,
            state_path=state_file,
            persist=True,
        )
        ctx_arg = {
            "class": "Code",
            "title": "app.py",
            "workspace": "3",
            "domain": "code",
            "clipboard": probed["clipboard"],
            "context_envelope": env_doc,
        }
        reply = ado._call_awsh_agent(
            "Fix the error in app.py",
            ctx_arg,
            home=tmp_path,
            xdg_runtime_dir=rt_dir,
            state_path=state_file,
            agent_url=f"http://127.0.0.1:{port}/chat",
            bus_emit=True,
        )
        assert "Fixed app.py" in reply
        assert len(received_posts) == 1
        post_body = received_posts[0]
        assert post_body["context_envelope"]["schema"] == "aither.context.v1"
        assert post_body["model_route"]["schema"] == "aither.model_route.v1"
        assert "should-be-redacted" not in json.dumps(post_body)
        assert len(ctx_arg["context_envelope"]["recent_steps"]) == 1
        t_u.join(timeout=1.5)
        assert len(bus_received) == 1 and bus_received[0]["envelope"]["schema"] == "aither.context.v1"
    finally:
        srv.shutdown()
        srv.server_close()
        ctx_srv.close()
        u_srv.close()
        t_ctx.join(timeout=1.0)


def test_hotbar_tier_decks_and_context_aware_dispatch(tmp_path: Path) -> None:
    hb = _load("awnix_hotbar_showcase_test", "awnix-mmo-hotbar")
    ce = _load("awnix_context_env_hb_test", "awnix_context_envelope.py")

    # 1. Default os_tier=None keeps exact baseline UprizeOS deck behavior
    base_code = hb.get_adaptive_context_deck("code", page=0)
    assert base_code["slots"][0]["label"] == "CmdPal"
    assert "os_tier" not in base_code

    # 2. All 4 OS tiers produce specialized decks
    d_home = hb.get_adaptive_context_deck("desktop", page=0, os_tier="homeos")
    d_aith = hb.get_adaptive_context_deck("code", page=0, os_tier="aitheros")
    d_upri = hb.get_adaptive_context_deck("desktop", page=0, os_tier="uprizeos")
    d_fair = hb.get_adaptive_context_deck("desktop", page=0, os_tier="fairies")
    assert d_home["os_tier"] == "homeos" and any(s["label"] == "Hearth" for s in d_home["slots"])
    assert d_aith["os_tier"] == "aitheros" and any(s["label"] == "Fusion" for s in d_aith["slots"])
    assert d_upri["os_tier"] == "uprizeos" and any(s["label"] == "ZeroAuthy" for s in d_upri["slots"])
    assert d_fair["os_tier"] == "fairies" and any(s["label"] == "Swarm100K" for s in d_fair["slots"])

    # Controller tier switching works cleanly
    ctrl = hb.AdaptiveDeckController(initial_context="desktop", os_tier="homeos")
    assert ctrl.status()["os_tier"] == "homeos"
    ctrl.set_os_tier("fairies")
    assert ctrl.current_deck()["os_tier"] == "fairies"

    # 3. Context-aware slot dispatch:
    # (a) wtype slot routes to awdive when reachable with aither.context.v1
    env_path = tmp_path / "rt" / "aither" / "context-envelope.json"
    env_doc = ce.build_context_envelope(home=tmp_path, xdg_runtime_dir=tmp_path / "rt", state_path=env_path, persist=True)
    awdive_posts: List[Dict[str, Any]] = []

    def _fake_post(url: str, payload: Dict[str, Any], _t: float):
        if "9452" in url:
            awdive_posts.append(payload)
            return {"ok": True, "acted": True}
        return None

    wtype_slot = hb.CONTEXT_DECKS["browser"][0][0]  # New Tab (wtype)
    res_aw = hb.dispatch_context_slot(
        wtype_slot,
        envelope=env_doc,
        http_poster=_fake_post,
        home=tmp_path,
        xdg_runtime_dir=tmp_path / "rt",
        state_path=env_path,
    )
    assert res_aw["ok"] is True and res_aw["via"] == "awdive"
    assert len(awdive_posts) == 1 and awdive_posts[0]["context_envelope"]["schema"] == "aither.context.v1"

    # (b) when awdive is offline, wtype falls back cleanly to cmd_runner and appends bounded context step
    ran_cmds: List[Any] = []
    res_fb = hb.dispatch_context_slot(
        wtype_slot,
        envelope=res_aw["context_envelope"],
        http_poster=lambda *_a: None,
        cmd_runner=lambda c, _e: (ran_cmds.append(c), True)[1],
        home=tmp_path,
        xdg_runtime_dir=tmp_path / "rt",
        state_path=env_path,
    )
    assert res_fb["ok"] is True and res_fb["via"] == "wtype_fallback"
    assert len(ran_cmds) == 1 and "wtype" in ran_cmds[0]
    assert len(res_fb["context_envelope"]["recent_steps"]) == 2

    # (c) agent_do slot forwards prompt + aither.context.v1
    agent_calls: List[Any] = []
    agent_slot = d_aith["slots"][7]  # Agent Do
    res_ag = hb.dispatch_context_slot(
        agent_slot,
        envelope=res_fb["context_envelope"],
        agent_do_runner=lambda p, e: (agent_calls.append((p, e)), {"ok": True})[1],
        home=tmp_path,
        xdg_runtime_dir=tmp_path / "rt",
        state_path=env_path,
    )
    assert res_ag["ok"] is True and res_ag["via"] == "agent_do"
    assert len(agent_calls) == 1 and agent_calls[0][1]["schema"] == "aither.context.v1"


def test_secret_scrubbing_underscore_padding_slice_boundaries_and_isolation(tmp_path: Path) -> None:
    ce = _load("awnix_context_env_regression_test", "awnix_context_envelope.py")

    # 1. Underscore-adjacent prefixes, JWTs, and entropy-diluted padded tokens MUST redact cleanly
    bypass_samples = [
        ("STEP_IDX_12_sk-ant-api03-SuperSecretAnthropicKey9876543210_" + ("M" * 220), "sk-ant-"),
        ("STEP_IDX_13_ghp_A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6_" + ("M" * 220), "ghp_"),
        ("target_13_eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkFpdGhlckFkbWluIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c", "eyJ"),
        ("STEP_IDX_9_Z9xK2mP7qR4vT8wN3bL6cY1hF5jD0sG2a_" + ("M" * 220), "Z9xK"),
        ("Z9xK2mP7qR4vT8wN3bL6cY1hF5jD0sG2a" + ("M" * 220), "Z9xK"),
    ]
    for sample, leaked_marker in bypass_samples:
        assert ce.looks_secret(sample) is True, f"Missed looks_secret for {leaked_marker}"
        out, n = ce.scrub_text(sample)
        assert n > 0 and "[REDACTED_SECRET]" in out and leaked_marker not in out, (leaked_marker, n, out[:100])

    # Benign paths/identifiers remain unredacted
    benign, b_cnt = ce.scrub_text("Editing /home/wzns/dev/aitheros-ui/desktop/linux/awnix-agent-do STEP_IDX_1_normal_ok")
    assert b_cnt == 0 and "[REDACTED_SECRET]" not in benign

    # 2. Secrets spanning slice boundaries (>120 target, >280 summary, >600 clipboard) must be scrubbed BEFORE slicing
    long_target = ("prefix_" * 16) + "sk-ant-api03-BoundarySpanSecret9876543210"
    long_summary = ("word " * 53) + "ghp_A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6"
    long_clip = ("note " * 116) + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    probed = ce.probe_desktop_context(
        home=tmp_path,
        xdg_runtime_dir=tmp_path / "rt",
        contextd_url="",
        awdive_url="",
        hypr_runner=lambda _args: "",
        clip_runner=lambda: long_clip,
    )
    assert "eyJ" not in probed["clipboard"] and "[REDACTED_SECRET]" in probed["clipboard"]

    env_doc = ce.sanitize_context_envelope({
        "token_budget": "bad",
        "active_window": {
            "id": "win_sk-ant-api03-WinIdSecret9876543210",
            "title": "ok",
            "app_id": "Code",
            "backend": "bk_ghp_A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6",
        },
        "recent_steps": [{"action": "step", "target": long_target, "summary": long_summary, "outcome": "ok"}],
    })
    assert env_doc["token_budget"] == ce.DEFAULT_TOKEN_BUDGET
    assert "WinIdSecret" not in env_doc["active_window"]["id"]
    assert "ghp_" not in env_doc["active_window"]["backend"]
    assert "BoundarySpanSecret" not in env_doc["recent_steps"][0]["target"]
    assert "ghp_" not in env_doc["recent_steps"][0]["summary"]

    # 3. default_envelope_path isolates non-real home even when /run/user/<uid> exists
    iso_home = tmp_path / "isolated_home"
    iso_path = ce.default_envelope_path(home=iso_home)
    assert str(iso_path).startswith(str(iso_home.resolve()))
    assert iso_path == iso_home.resolve() / ".local" / "state" / "awnix" / "context-envelope.json"

    # 4. Alphanumeric-adjacent secret prefix & JWT concatenation must redact cleanly without leaking prefix/JWT
    import base64

    def _b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    jwt_hdr = _b64(b'{"alg":"HS256","typ":"JWT"}')
    jwt_sig = _b64(b"signature_bytes_1234567890")
    space_payload = _b64(b'{ "sub": "1234567890", "name": "Alice" }')
    pretty_payload = _b64(b'{\n  "sub": "1234567890"\n}')
    space_jwt = f"{jwt_hdr}.{space_payload}.{jwt_sig}"
    pretty_jwt = f"{jwt_hdr}.{pretty_payload}.{jwt_sig}"
    assert space_jwt.split(".")[1].startswith("eyAi")
    assert pretty_jwt.split(".")[1].startswith("ewog")

    concat_cases = [
        ("C" * 20 + "ghp_BoundaryGitHubSecret1234567890ABCD", "ghp_"),
        ("B" * 20 + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c", "eyJ"),
        ("B" * 20 + space_jwt, "eyJ"),
        ("B" * 20 + pretty_jwt, "eyJ"),
        ("A" * 20 + "sk-ant-api03-ConcatSecret9876543210", "sk-ant-"),
        ("D" * 20 + "AKIAIOSFODNN7EXAMPLE", "AKIA"),
    ]
    for sample, marker in concat_cases:
        assert ce.looks_secret(sample) is True, f"Missed looks_secret for concat {marker}"
        red_out, red_n = ce.scrub_text(sample)
        assert red_n >= 1 and "[REDACTED_SECRET]" in red_out and marker not in red_out, (marker, red_n, red_out)

    for benign_str in (
        "my_normal_snake_case_identifier_here",
        "test_linux_showcase_context_and_hotbar",
        "desktop_linux_awnix_context_envelope_v1",
        "task-implementation_test_12345678",
        "sk_test_file",
        "my_disk_usage_report",
        "token_123_abc",
        "task_id_aither_context_v1",
        "desk_session_management_controller_state",
        "user_selected_workspace_layout_command_mode",
    ):
        clean_out, clean_n = ce.scrub_text(benign_str)
        assert clean_n == 0 and clean_out == benign_str


