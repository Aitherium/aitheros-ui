"""P0 security regression tests for Mission Control (:9446) and Strata (:9445) local daemons (AUI-01)."""
from __future__ import annotations

import http.client
import importlib.machinery
import importlib.util
import json
import os
import stat
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
MC_SCRIPT = LINUX_DIR / "awnix-mission-control-server"
STRATA_SCRIPT = LINUX_DIR / "awnix-strata-server"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _raw_http(
    port: int,
    method: str,
    path: str,
    *,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    host_override: Optional[str] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    try:
        hdrs: Dict[str, str] = {}
        if headers:
            hdrs.update(headers)
        if host_override is not None:
            conn.putrequest(method, path, skip_host=True)
            if host_override != "":
                conn.putheader("Host", host_override)
        else:
            conn.putrequest(method, path)
        for k, v in hdrs.items():
            conn.putheader(k, v)
        if body is not None and "Content-Length" not in {k.title() for k in hdrs}:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        data = resp.read()
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_hdrs, data
    finally:
        conn.close()


@pytest.fixture()
def mc_srv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake_home = tmp_path / "mc_home"
    fake_home.mkdir()
    tok_file = fake_home / ".aither" / "mission-control.token"
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("AWNIX_MC_TOKEN_FILE", str(tok_file))
    monkeypatch.delenv("AWNIX_MC_TOKEN", raising=False)
    monkeypatch.delenv("AWNIX_TRUSTED_EXTENSION_IDS", raising=False)
    monkeypatch.delenv("AWNIX_TRUSTED_ORIGINS", raising=False)

    mod = _load_mod("mc_sec_p0_mod", MC_SCRIPT)
    srv = mod.ThreadingHTTPServer(("127.0.0.1", 0), mod.MCHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield mod, port, fake_home, tok_file
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture()
def strata_srv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    fake_home = tmp_path / "strata_home"
    fake_home.mkdir()
    drive = fake_home / "AitherDrive"
    drive.mkdir()
    tok_file = fake_home / ".aither" / "strata.token"
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("AITHER_DRIVE_DIR", str(drive))
    monkeypatch.setenv("AWNIX_STRATA_TOKEN_FILE", str(tok_file))
    monkeypatch.delenv("AWNIX_STRATA_TOKEN", raising=False)
    monkeypatch.delenv("AWNIX_STRATA_ROOT", raising=False)
    monkeypatch.delenv("AITHER_CORE8_STATE_DIR", raising=False)
    monkeypatch.delenv("AWNIX_TRUSTED_ORIGINS", raising=False)

    mod = _load_mod("strata_sec_p0_mod", STRATA_SCRIPT)
    srv = mod.ThreadingHTTPServer(("127.0.0.1", 0), mod.StrataHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield mod, port, fake_home, tok_file
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------------------
# 1. Token file permissions & env overrides
# ---------------------------------------------------------------------------

def test_token_files_have_0600_perms_and_0700_dir(mc_srv, strata_srv):
    mc_mod, _, _, mc_tok_file = mc_srv
    st_mod, _, _, st_tok_file = strata_srv

    for tok, path in ((mc_mod.SESSION_TOKEN, mc_tok_file), (st_mod.SESSION_TOKEN, st_tok_file)):
        assert len(tok) >= 32
        assert path.is_file()
        assert path.read_text(encoding="utf-8").strip() == tok
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_token_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    custom_tok_file = tmp_path / "custom" / "mc.tok"
    monkeypatch.setenv("AWNIX_MC_TOKEN", "custom-explicit-secret-token-123456")
    monkeypatch.setenv("AWNIX_MC_TOKEN_FILE", str(custom_tok_file))
    mod = _load_mod("mc_sec_override_mod", MC_SCRIPT)
    assert mod.SESSION_TOKEN == "custom-explicit-secret-token-123456"
    assert custom_tok_file.read_text(encoding="utf-8").strip() == "custom-explicit-secret-token-123456"
    assert stat.S_IMODE(custom_tok_file.stat().st_mode) == 0o600


# ---------------------------------------------------------------------------
# 2. Bearer auth enforcement on :9446, :9445, and _SanaBridgeHandler
# ---------------------------------------------------------------------------

def test_mc_bearer_auth_and_public_routes(mc_srv):
    mod, port, _, _ = mc_srv
    tok = mod.SESSION_TOKEN

    # Public routes return 200 without auth
    for pub in ("/health", "/api/health", "/"):
        code, hdrs, _ = _raw_http(port, "GET", pub)
        assert code == 200, f"{pub} returned {code}"
        assert hdrs.get("x-content-type-options") == "nosniff"

    # Protected APIs reject missing, wrong, or truncated tokens with 401 + WWW-Authenticate
    for bad_hdrs in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": f"Bearer {tok[:10]}"}):
        code, hdrs, _ = _raw_http(port, "GET", "/api/spirits", headers=bad_hdrs)
        assert code == 401
        assert hdrs.get("www-authenticate") == "Bearer"

        code_p, hdrs_p, _ = _raw_http(
            port,
            "POST",
            "/api/action",
            body=b'{"action":"preset","id":"open_strata"}',
            headers={"Content-Type": "application/json", **bad_hdrs},
        )
        assert code_p == 401
        assert hdrs_p.get("www-authenticate") == "Bearer"

    # Valid Authorization: Bearer and X-Awnix-Token succeed
    for good_hdrs in ({"Authorization": f"Bearer {tok}"}, {"X-Awnix-Token": tok}):
        code, _, raw = _raw_http(port, "GET", "/api/spirits", headers=good_hdrs)
        assert code == 200
        assert "spirits" in json.loads(raw.decode("utf-8"))


def test_strata_bearer_auth_and_public_routes(strata_srv):
    mod, port, _, _ = strata_srv
    tok = mod.SESSION_TOKEN

    for pub in ("/health", "/api/health", "/", "/strata"):
        code, hdrs, _ = _raw_http(port, "GET", pub)
        assert code == 200
        assert hdrs.get("x-content-type-options") == "nosniff"

    for bad_hdrs in ({}, {"Authorization": "Bearer nope"}, {"X-Awnix-Token": tok[:8]}):
        code, hdrs, _ = _raw_http(port, "GET", "/api/ls", headers=bad_hdrs)
        assert code == 401
        assert hdrs.get("www-authenticate") == "Bearer"

    for good_hdrs in ({"Authorization": f"Bearer {tok}"}, {"X-Awnix-Token": tok}):
        code, _, raw = _raw_http(port, "GET", "/api/ls", headers=good_hdrs)
        assert code == 200
        assert json.loads(raw.decode("utf-8"))["ok"] is True


def test_sana_bridge_handler_enforces_auth_and_content_type(mc_srv):
    mod, _, _, _ = mc_srv
    bsrv = mod.ThreadingHTTPServer(("127.0.0.1", 0), mod._SanaBridgeHandler)
    bport = bsrv.server_address[1]
    t = threading.Thread(target=bsrv.serve_forever, daemon=True)
    t.start()
    try:
        code, hdrs, _ = _raw_http(bport, "GET", "/api/studio/sana/status")
        assert code == 401 and hdrs.get("www-authenticate") == "Bearer"

        code_p, _, _ = _raw_http(
            bport,
            "POST",
            "/api/studio/sana/generate",
            body=b"prompt=hi",
            headers={"Authorization": f"Bearer {mod.SESSION_TOKEN}", "Content-Type": "text/plain"},
        )
        assert code_p == 415
    finally:
        bsrv.shutdown()
        bsrv.server_close()


# ---------------------------------------------------------------------------
# 3. DNS rebinding (Host header) & strict Origin / CORS allowlist
# ---------------------------------------------------------------------------

def test_dns_rebinding_host_header_rejected_on_both_daemons(mc_srv, strata_srv):
    mc_mod, mc_port, _, _ = mc_srv
    st_mod, st_port, _, _ = strata_srv

    for port, tok, api_path in (
        (mc_port, mc_mod.SESSION_TOKEN, "/api/spirits"),
        (st_port, st_mod.SESSION_TOKEN, "/api/ls"),
    ):
        for bad_host in ("attacker.rebind.test:9446", f"198.51.100.10:{port}", ""):
            code, _, _ = _raw_http(
                port,
                "GET",
                api_path,
                headers={"Authorization": f"Bearer {tok}"},
                host_override=bad_host,
            )
            assert code == 403, f"Expected 403 for Host={bad_host!r}, got {code}"

        for ok_host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
            code, _, _ = _raw_http(
                port,
                "GET",
                api_path,
                headers={"Authorization": f"Bearer {tok}"},
                host_override=ok_host,
            )
            assert code == 200, f"Expected 200 for Host={ok_host!r}, got {code}"


def test_strict_origin_and_pinned_extension_cors(mc_srv, strata_srv, monkeypatch: pytest.MonkeyPatch):
    mc_mod, mc_port, _, _ = mc_srv
    st_mod, st_port, _, _ = strata_srv

    foreign_origins = (
        "https://evil.example",
        "chrome-extension://aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "moz-extension://12345678-1234-1234-1234-1234567890ab",
        "aither://evil",
        "null",
    )

    for bad_origin in foreign_origins:
        # Rejected on Mission Control /api/stack/* GET and OPTIONS (never reflected!)
        for method in ("GET", "OPTIONS"):
            code, hdrs, _ = _raw_http(
                mc_port,
                method,
                "/api/stack/rails",
                headers={"Authorization": f"Bearer {mc_mod.SESSION_TOKEN}", "Origin": bad_origin},
            )
            assert code == 403, f"MC {method} origin {bad_origin} returned {code}"
            assert hdrs.get("access-control-allow-origin") != bad_origin

        # Rejected on Strata
        code_s, _, _ = _raw_http(
            st_port,
            "GET",
            "/api/ls",
            headers={"Authorization": f"Bearer {st_mod.SESSION_TOKEN}", "Origin": bad_origin},
        )
        assert code_s == 403

    # Pinned extension ID is allowed on /api/stack/* OPTIONS + GET, NOT on unrelated /api/action
    pinned_origin = f"chrome-extension://{mc_mod.PINNED_EXTENSION_ID}"
    code_opt, hdrs_opt, _ = _raw_http(mc_port, "OPTIONS", "/api/stack/rails", headers={"Origin": pinned_origin})
    assert code_opt == 204
    assert hdrs_opt.get("access-control-allow-origin") == pinned_origin

    code_act, _, _ = _raw_http(
        mc_port,
        "POST",
        "/api/action",
        body=b'{"action":"preset","id":"open_strata"}',
        headers={
            "Authorization": f"Bearer {mc_mod.SESSION_TOKEN}",
            "Content-Type": "application/json",
            "Origin": pinned_origin,
        },
    )
    assert code_act == 403

    # AWNIX_TRUSTED_EXTENSION_IDS override works for valid 32-char [a-p] IDs and rejects '*'
    custom_id = "bcdefghijklmnopabcdefghijklmnoab"
    monkeypatch.setenv("AWNIX_TRUSTED_EXTENSION_IDS", f"*,{custom_id}")
    code_c, hdrs_c, _ = _raw_http(
        mc_port,
        "OPTIONS",
        "/api/stack/rails",
        headers={"Origin": f"chrome-extension://{custom_id}"},
    )
    assert code_c == 204
    assert hdrs_c.get("access-control-allow-origin") == f"chrome-extension://{custom_id}"


# ---------------------------------------------------------------------------
# 4. Content-Type enforcement on do_POST
# ---------------------------------------------------------------------------

def test_post_content_type_enforcement(mc_srv, strata_srv):
    mc_mod, mc_port, _, _ = mc_srv
    st_mod, st_port, _, _ = strata_srv

    for bad_ct in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=abc"):
        code_mc, _, _ = _raw_http(
            mc_port,
            "POST",
            "/api/action",
            body=b'{"action":"preset","id":"open_strata"}',
            headers={"Authorization": f"Bearer {mc_mod.SESSION_TOKEN}", "Content-Type": bad_ct},
        )
        assert code_mc == 415

        code_st, _, _ = _raw_http(
            st_port,
            "POST",
            "/api/action",
            body=b'{"action":"mkdir","name":"x"}',
            headers={"Authorization": f"Bearer {st_mod.SESSION_TOKEN}", "Content-Type": bad_ct},
        )
        assert code_st == 415

    # Malformed JSON -> 400
    code_bad_json, _, _ = _raw_http(
        mc_port,
        "POST",
        "/api/action",
        body=b"{not-json",
        headers={"Authorization": f"Bearer {mc_mod.SESSION_TOKEN}", "Content-Type": "application/json"},
    )
    assert code_bad_json == 400


# ---------------------------------------------------------------------------
# 5. Mission Control action allowlist & argument hardening
# ---------------------------------------------------------------------------

def test_mc_action_allowlist_and_injection_blocks(mc_srv, monkeypatch: pytest.MonkeyPatch):
    mod, port, _, _ = mc_srv
    spawned: List[List[str]] = []
    monkeypatch.setattr(mod, "_spawn", lambda argv, **kw: spawned.append(list(argv)))

    hdrs = {"Authorization": f"Bearer {mod.SESSION_TOKEN}", "Content-Type": "application/json"}

    # Arbitrary cmd execution is permanently disabled (403) and never spawns
    code, _, _ = _raw_http(port, "POST", "/api/action", body=json.dumps({"action": "cmd", "cmd": "id"}).encode(), headers=hdrs)
    assert code == 403
    assert spawned == []

    # Unknown preset -> 403
    code, _, _ = _raw_http(port, "POST", "/api/action", body=json.dumps({"action": "preset", "id": "evil_shell"}).encode(), headers=hdrs)
    assert code == 403
    assert spawned == []

    # Allowlisted preset -> 200 and spawns expected argv
    code, _, _ = _raw_http(port, "POST", "/api/action", body=json.dumps({"action": "preset", "id": "open_strata"}).encode(), headers=hdrs)
    assert code == 200
    assert len(spawned) == 1 and spawned[0][0].endswith("awnix-strata-files")

    # SSH option injection blocked (400), valid RFC 5737 host passes with `--`
    spawned.clear()
    code_bad_ssh, _, _ = _raw_http(port, "POST", "/api/action", body=json.dumps({"action": "ssh", "host": "-oProxyCommand=id"}).encode(), headers=hdrs)
    assert code_bad_ssh == 400
    assert spawned == []

    code_ok_ssh, _, _ = _raw_http(port, "POST", "/api/action", body=json.dumps({"action": "ssh", "host": "198.51.100.10"}).encode(), headers=hdrs)
    assert code_ok_ssh == 200
    assert len(spawned) == 1 and "ssh -- 198.51.100.10" in spawned[0]

    # Invalid Hyprland address rejected (400)
    for bad_addr in ("not-hex", "0x123;rm -rf /", ""):
        code_f, _, _ = _raw_http(port, "POST", "/api/action", body=json.dumps({"action": "focus", "addr": bad_addr}).encode(), headers=hdrs)
        assert code_f == 400

    # Non-http(s) launch URLs rejected (400)
    for bad_url in ("file:///etc/passwd", "javascript:alert(1)", "ftp://example.com"):
        code_l, _, _ = _raw_http(port, "POST", "/api/action", body=json.dumps({"action": "launch", "url": bad_url}).encode(), headers=hdrs)
        assert code_l == 400


# ---------------------------------------------------------------------------
# 6. Path confinement on Mission Control (:9446) and Strata (:9445)
# ---------------------------------------------------------------------------

def test_mc_copilot_and_image_path_confinement(mc_srv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod, port, _, _ = mc_srv
    copilot_root = tmp_path / "awconnect-awnix"
    copilot_root.mkdir()
    (copilot_root / "sidepanel.html").write_text("<html><body>ok</body></html>", encoding="utf-8")

    # Sibling prefix-collision directory
    sibling_secret = tmp_path / "awconnect-awnix-secret"
    sibling_secret.mkdir()
    (sibling_secret / "flag.txt").write_text("SECRET", encoding="utf-8")

    monkeypatch.setenv("AWNIX_COPILOT_ROOT", str(copilot_root))

    for attack in (
        "/copilot/../awconnect-awnix-secret/flag.txt",
        "/copilot/%2e%2e/awconnect-awnix-secret/flag.txt",
        "/copilot/%2e%2e/%2e%2e/etc/passwd",
    ):
        code, _, raw = _raw_http(port, "GET", attack)
        assert code in (403, 404)
        assert b"SECRET" not in raw

    # Valid sidepanel returns 200
    code_ok, _, raw_ok = _raw_http(port, "GET", "/copilot/sidepanel.html")
    assert code_ok == 200 and b"ok" in raw_ok

    # ROOM_IMAGE_DIR is NOT the world-accessible /tmp/awnix-room-images path and is 0700
    assert mod.ROOM_IMAGE_DIR != Path("/tmp/awnix-room-images")
    assert mod.ROOM_IMAGE_DIR.name == "room-images"
    assert stat.S_IMODE(mod.ROOM_IMAGE_DIR.stat().st_mode) == 0o700


def test_strata_path_confinement_upload_cap_and_arg_validation(strata_srv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod, port, fake_home, _ = strata_srv
    tok = mod.SESSION_TOKEN
    auth = {"Authorization": f"Bearer {tok}"}
    json_auth = {**auth, "Content-Type": "application/json"}

    # Outside file (under tmp_path, NOT inside fake_home or AWNIX_STRATA_ROOT)
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")

    # Symlink inside home pointing outside home
    evil_link = fake_home / "escape_link.txt"
    evil_link.symlink_to(outside)

    # 1. GET endpoints reject /etc/passwd, outside path, and escaping symlink with 403
    for bad in ("/etc/passwd", str(outside), str(evil_link), "../outside_secret.txt"):
        q = urllib.parse.quote(bad)
        for ep in ("/api/raw?path=", "/api/preview?path=", "/api/ls?path=", "/api/list?path=", "/api/resolve?path="):
            code, _, raw = _raw_http(port, "GET", f"{ep}{q}", headers=auth)
            assert code == 403, f"Expected 403 for {ep}{bad}, got {code}"
            assert b"TOP_SECRET_OUTSIDE" not in raw

    # 2. /api/sync/status?state_dir=... rejects outside dir with 403
    code_ss, _, _ = _raw_http(port, "GET", f"/api/sync/status?state_dir={urllib.parse.quote(str(tmp_path))}", headers=auth)
    assert code_ss == 403

    # 3. POST /api/sync/bundle rejects outside drive_dir, state_dir, out_dir with 403
    for field in ("drive_dir", "state_dir", "out_dir"):
        code_b, _, _ = _raw_http(
            port,
            "POST",
            "/api/sync/bundle",
            body=json.dumps({field: str(tmp_path)}).encode(),
            headers=json_auth,
        )
        assert code_b == 403, f"Expected 403 for bundle {field} escape, got {code_b}"

    # 4. POST /api/strata/tokengate/ask rejects outside & symlink escape with 403
    for bad in (str(outside), str(evil_link), "/etc/passwd"):
        code_tg, _, _ = _raw_http(
            port,
            "POST",
            "/api/strata/tokengate/ask",
            body=json.dumps({"path": bad, "question": "read"}).encode(),
            headers=json_auth,
        )
        assert code_tg == 403

    # 5. Upload confinement + size cap (413)
    code_u_esc, _, _ = _raw_http(
        port,
        "POST",
        f"/api/upload?dir={urllib.parse.quote(str(tmp_path))}&name=evil.txt",
        body=b"hello",
        headers={**auth, "Content-Type": "application/octet-stream"},
    )
    assert code_u_esc == 403

    monkeypatch.setenv("AWNIX_STRATA_MAX_UPLOAD_BYTES", "1024")
    code_u_big, _, _ = _raw_http(
        port,
        "POST",
        f"/api/upload?dir={urllib.parse.quote(str(fake_home))}&name=too_big.bin",
        body=b"A" * 2048,
        headers={**auth, "Content-Type": "application/octet-stream"},
    )
    assert code_u_big == 413
    assert not (fake_home / "too_big.bin").exists()

    # 6. Action ssh & taildrop_send reject leading '-'
    sample = fake_home / "note.txt"
    sample.write_text("hi", encoding="utf-8")
    code_ssh, _, _ = _raw_http(
        port,
        "POST",
        "/api/action",
        body=json.dumps({"action": "ssh", "host": "-oProxyCommand=id"}).encode(),
        headers=json_auth,
    )
    assert code_ssh == 400

    code_td, _, _ = _raw_http(
        port,
        "POST",
        "/api/action",
        body=json.dumps({"action": "taildrop_send", "path": str(sample), "host": "-flag"}).encode(),
        headers=json_auth,
    )
    assert code_td == 400


# ---------------------------------------------------------------------------
# 7. Deepening security regressions (Origin port-80, /apps/*/api/*, Referrer-Policy,
#    dangling-symlink upload/duplicate, _awnix_runtime_dir fallback, awnix-install)
# ---------------------------------------------------------------------------

def test_origin_implicit_port80_rejected_and_referrer_policy_set(mc_srv, strata_srv):
    mc_mod, mc_port, _, _ = mc_srv
    st_mod, st_port, _, _ = strata_srv

    # Implicit port-80 Origin (`http://127.0.0.1` without port) MUST be rejected when server is not on port 80
    for bad_origin in ("http://127.0.0.1", "http://localhost"):
        code_mc, _, _ = _raw_http(
            mc_port,
            "GET",
            "/api/state",
            headers={"Authorization": f"Bearer {mc_mod.SESSION_TOKEN}", "Origin": bad_origin},
        )
        assert code_mc == 403, f"MC must reject implicit port-80 Origin {bad_origin!r}, got {code_mc}"

        code_st, _, _ = _raw_http(
            st_port,
            "GET",
            "/api/ls",
            headers={"Authorization": f"Bearer {st_mod.SESSION_TOKEN}", "Origin": bad_origin},
        )
        assert code_st == 403, f"Strata must reject implicit port-80 Origin {bad_origin!r}, got {code_st}"

    # Referrer-Policy: no-referrer set on both MC and Strata responses
    code_h_mc, hdrs_mc, _ = _raw_http(mc_port, "GET", "/health")
    assert code_h_mc == 200 and hdrs_mc.get("referrer-policy") == "no-referrer"

    code_h_st, hdrs_st, _ = _raw_http(st_port, "GET", "/health")
    assert code_h_st == 200 and hdrs_st.get("referrer-policy") == "no-referrer"


def test_mc_apps_api_requires_auth_and_sana_bridge_rejects_foreign_origin(mc_srv):
    mc_mod, mc_port, _, _ = mc_srv

    # Unauthenticated /apps/*/api/* MUST be 401 (no longer leaked via public /apps/ prefix)
    code_unauth, _, _ = _raw_http(mc_port, "GET", "/apps/demo/api/secret")
    assert code_unauth == 401

    # Bootstrap script injects token for /apps/*/api/*
    code_root, _, raw_root = _raw_http(mc_port, "GET", "/")
    assert code_root == 200 and b"u.pathname.startsWith('/apps/')&&u.pathname.includes('/api/')" in raw_root

    # _SanaBridgeHandler rejects foreign Origin with 403 and sends Referrer-Policy: no-referrer
    bridge_srv = mc_mod.ThreadingHTTPServer(("127.0.0.1", 0), mc_mod._SanaBridgeHandler)
    bridge_port = bridge_srv.server_address[1]
    t = threading.Thread(target=bridge_srv.serve_forever, daemon=True)
    t.start()
    try:
        code_b, hdrs_b, _ = _raw_http(
            bridge_port,
            "GET",
            "/v1/health",
            headers={"Authorization": f"Bearer {mc_mod.SESSION_TOKEN}", "Origin": "https://evil.example"},
        )
        assert code_b == 403
        assert hdrs_b.get("referrer-policy") == "no-referrer"
    finally:
        bridge_srv.shutdown()
        bridge_srv.server_close()


def test_mc_runtime_dir_unwritable_fallback(mc_srv, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mc_mod, _, _, _ = mc_srv
    ro_dir = tmp_path / "ro_runtime"
    ro_dir.mkdir(mode=0o555)
    try:
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(ro_dir))
        res = mc_mod._awnix_runtime_dir()
        assert res != ro_dir / "awnix-mission-control"
        assert os.access(res, os.W_OK)
    finally:
        ro_dir.chmod(0o755)


def test_strata_dangling_symlink_upload_and_duplicate_blocked(strata_srv, tmp_path: Path):
    mod, port, fake_home, _ = strata_srv
    tok = mod.SESSION_TOKEN
    auth = {"Authorization": f"Bearer {tok}"}
    json_auth = {**auth, "Content-Type": "application/json"}

    # 1. Pre-existing dangling symlink pointing OUTSIDE fake_home -> upload must NOT create outside file
    outside_target = tmp_path / "pwned_upload.txt"
    assert not outside_target.exists()
    dangling = fake_home / "drop.txt"
    dangling.symlink_to(outside_target)

    code_u, _, raw_u = _raw_http(
        port,
        "POST",
        f"/api/upload?dir={urllib.parse.quote(str(fake_home))}&name=drop.txt",
        body=b"SHOULD_NOT_ESCAPE",
        headers={**auth, "Content-Type": "application/octet-stream"},
    )
    assert code_u == 403, f"Dangling-symlink upload target must be 403, got {code_u} ({raw_u!r})"
    assert not outside_target.exists(), "Upload wrote through dangling symlink outside confined directory!"
    assert dangling.is_symlink(), "Failed upload must not delete pre-existing symlink"

    # 2. Dangling symlink at `<stem>_copy<suf>` during duplicate -> must skip symlink and not write outside
    src_file = fake_home / "notes.txt"
    src_file.write_text("safe content", encoding="utf-8")
    outside_dup = tmp_path / "pwned_dup.txt"
    dangling_dup = fake_home / "notes_copy.txt"
    dangling_dup.symlink_to(outside_dup)

    code_d, _, raw_d = _raw_http(
        port,
        "POST",
        "/api/action",
        body=json.dumps({"action": "duplicate", "path": str(src_file)}).encode(),
        headers=json_auth,
    )
    assert code_d == 200, f"Duplicate should safely skip dangling symlink to notes_copy2.txt, got {code_d} ({raw_d!r})"
    assert not outside_dup.exists(), "Duplicate wrote through dangling symlink outside confined directory!"
    assert (fake_home / "notes_copy2.txt").is_file()


def test_awnix_install_refuses_symlink_container_unit(tmp_path: Path):
    inst_path = LINUX_DIR / "awnix-install"
    inst_mod = _load_mod("awnix_install_symlink_test_mod", inst_path)
    qdir = tmp_path / ".config" / "containers" / "systemd"
    qdir.mkdir(parents=True)
    outside = tmp_path / "outside_target.txt"
    (qdir / "postgres.container").symlink_to(outside)

    with pytest.raises(PermissionError):
        inst_mod.install_item("postgres", lane="quadlet", home=tmp_path, dry_run=False)
    assert not outside.exists()

