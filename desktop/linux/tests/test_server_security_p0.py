"""Regression tests for AUI-P0-01 (:9446 Mission Control) and AUI-P0-02 (:9445 Strata)."""

from __future__ import annotations

import http.client
import importlib.machinery
import importlib.util
import json
import os
import stat
import sys
import threading
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load_script(name: str, rel_filename: str):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    path = LINUX_DIR / rel_filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _raw_http(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, bytes, dict[str, str]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        hdrs = dict(headers or {})
        conn.putrequest(method, path, skip_host=("Host" in hdrs or "host" in hdrs))
        if "Host" not in hdrs and "host" not in hdrs:
            conn.putheader("Host", f"127.0.0.1:{port}")
        if body is not None and "Content-Length" not in hdrs:
            hdrs["Content-Length"] = str(len(body))
        for k, v in hdrs.items():
            conn.putheader(k, v)
        conn.endheaders(body)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, raw, {k.lower(): v for k, v in resp.getheaders()}
    finally:
        conn.close()


def test_mission_control_auth_dns_rebinding_action_allowlist_ssh_copilot(
    tmp_path, monkeypatch
):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    runtime_dir = tmp_path / "xdg_runtime"
    runtime_dir.mkdir(mode=0o700)

    # Plant fake ~/.aither/auth.json containing a secret bearer token
    aither_dir = fake_home / ".aither"
    aither_dir.mkdir()
    secret_cloud_tok = "eyJ_SUPER_SECRET_CLOUD_TOKEN_DO_NOT_LEAK_999"
    (aither_dir / "auth.json").write_text(
        json.dumps({
            "active_profile": "default",
            "profiles": {"default": {"access_token": secret_cloud_tok}},
        }),
        encoding="utf-8",
    )

    # Plant copilot dir AND sibling prefix-collision dir
    copilot_dir = fake_home / ".local" / "share" / "awconnect-awnix"
    sibling_secret_dir = fake_home / ".local" / "share" / "awconnect-awnix-secret"
    copilot_dir.mkdir(parents=True)
    sibling_secret_dir.mkdir(parents=True)
    (copilot_dir / "sidepanel.html").write_text("<h1>Copilot</h1>", encoding="utf-8")
    (sibling_secret_dir / "flag.txt").write_text("SIBLING_SECRET_FLAG", encoding="utf-8")

    tok_file = runtime_dir / "awnix" / "mc.token"
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))
    monkeypatch.setenv("AWNIX_MC_TOKEN_FILE", str(tok_file))
    monkeypatch.setenv("AWNIX_COPILOT_ROOT", str(copilot_dir))
    monkeypatch.delenv("AWNIX_MC_TOKEN", raising=False)

    mc = _load_script("awnix_mc_server_test", "awnix-mission-control-server")

    # Verify per-boot token file permissions (0600 inside 0700 dir)
    assert tok_file.is_file()
    assert stat.S_IMODE(os.stat(tok_file).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(tok_file.parent).st_mode) == 0o700
    token = tok_file.read_text(encoding="utf-8").strip()
    assert token == mc.SESSION_TOKEN and len(token) >= 32

    spawned: list[list[str]] = []
    monkeypatch.setattr(mc, "_spawn", lambda argv: spawned.append(list(argv)))

    srv = mc.ThreadingHTTPServer(("127.0.0.1", 0), mc.MCHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1. Missing or wrong token on /api/* -> 401
        st, _, _ = _raw_http(port, "GET", "/api/copilot-session")
        assert st == 401
        st, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers={"Content-Type": "application/json", "X-Awnix-Token": "wrong"},
            body=b'{"action":"preset","id":"open_strata"}',
        )
        assert st == 401

        # 2. DNS rebinding (non-loopback Host) -> 403 even with valid token
        st, _, _ = _raw_http(
            port, "GET", "/api/copilot-session",
            headers={"Host": f"attacker.rebind.test:{port}", "Authorization": f"Bearer {token}"},
        )
        assert st == 403

        # 3. Cross-origin browser CSRF (foreign Origin) -> 403 even with valid token
        st, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers={
                "Origin": "https://evil.example",
                "Content-Type": "application/json",
                "X-Awnix-Token": token,
            },
            body=b'{"action":"preset","id":"open_strata"}',
        )
        assert st == 403

        # 4. Simple-request text/plain CSRF -> 415
        st, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers={"Content-Type": "text/plain", "X-Awnix-Token": token},
            body=b'{"action":"preset","id":"open_strata"}',
        )
        assert st == 415

        auth_json = {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{port}",
            "X-Awnix-Token": token,
        }

        # 5. Arbitrary `cmd` execution is rejected with 403 and NEVER spawns
        st, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers=auth_json,
            body=json.dumps({"action": "cmd", "cmd": "touch /tmp/pwned"}).encode(),
        )
        assert st == 403
        assert spawned == []

        # 6. Unknown preset action ID rejected with 403
        st, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers=auth_json,
            body=json.dumps({"action": "preset", "id": "evil_shell"}).encode(),
        )
        assert st == 403
        assert spawned == []

        # 7. Allowlisted preset action succeeds
        st, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers=auth_json,
            body=json.dumps({"action": "preset", "id": "open_strata"}).encode(),
        )
        assert st == 200
        assert len(spawned) == 1 and spawned[0][-1].endswith("awnix-strata-files")

        # 8. SSH option injection rejected with 400; valid SSH target includes `--`
        spawned.clear()
        st, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers=auth_json,
            body=json.dumps({"action": "ssh", "host": "-oProxyCommand=id"}).encode(),
        )
        assert st == 400
        assert spawned == []

        st, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers=auth_json,
            body=json.dumps({"action": "ssh", "host": "100.64.0.2", "label": "gpu-box"}).encode(),
        )
        assert st == 200
        assert len(spawned) == 1
        assert spawned[0][-3:] == ["ssh", "--", "100.64.0.2"]

        # 9. GET /api/copilot-session NEVER leaks raw ~/.aither/auth.json tokens
        st, raw, _ = _raw_http(
            port, "GET", "/api/copilot-session",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert st == 200
        assert secret_cloud_tok.encode() not in raw
        parsed = json.loads(raw.decode("utf-8"))
        assert parsed["authenticated"] is True
        assert "token" not in parsed

        # 10. /copilot/* sibling prefix traversal blocked (403); valid file works (200)
        st_sib, raw_sib, _ = _raw_http(port, "GET", "/copilot/../awconnect-awnix-secret/flag.txt")
        assert st_sib == 403 and b"SIBLING_SECRET_FLAG" not in raw_sib

        st_enc, raw_enc, _ = _raw_http(port, "GET", "/copilot/%2e%2e/awconnect-awnix-secret/flag.txt")
        assert st_enc == 403 and b"SIBLING_SECRET_FLAG" not in raw_enc

        st_ok, raw_ok, _ = _raw_http(port, "GET", "/copilot/sidepanel.html")
        assert st_ok == 200 and b"<h1>Copilot</h1>" in raw_ok
    finally:
        srv.shutdown()
        srv.server_close()


def test_strata_auth_dns_rebinding_home_confinement_upload_cap_and_ssh(
    tmp_path, monkeypatch
):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("OUTSIDE_HOME_SECRET", encoding="utf-8")

    inside = fake_home / "notes.txt"
    inside.write_text("HELLO_INSIDE_HOME", encoding="utf-8")
    escape_link = fake_home / "escape_link.txt"
    escape_link.symlink_to(outside)

    runtime_dir = tmp_path / "xdg_runtime"
    runtime_dir.mkdir(mode=0o700)
    tok_file = runtime_dir / "awnix" / "strata.token"

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))
    monkeypatch.setenv("AWNIX_STRATA_TOKEN_FILE", str(tok_file))
    monkeypatch.setenv("AWNIX_STRATA_MAX_UPLOAD_BYTES", "1024")
    monkeypatch.delenv("AWNIX_STRATA_TOKEN", raising=False)

    strata = _load_script("awnix_strata_server_test", "awnix-strata-server")

    assert tok_file.is_file()
    assert stat.S_IMODE(os.stat(tok_file).st_mode) == 0o600
    token = tok_file.read_text(encoding="utf-8").strip()
    assert token == strata.SESSION_TOKEN

    # Direct _safe_path checks
    with pytest.raises(PermissionError):
        strata._safe_path("/etc/passwd")
    with pytest.raises(PermissionError):
        strata._safe_path(str(outside))
    with pytest.raises(PermissionError):
        strata._safe_path(str(escape_link))
    assert strata._safe_path(str(inside)) == inside.resolve()

    launched: list[list[str]] = []
    monkeypatch.setattr(strata, "_launch_detached", lambda argv: launched.append(list(argv)))

    srv = strata.ThreadingHTTPServer(("127.0.0.1", 0), strata.StrataHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1. Unauthenticated API call -> 401
        st, _, _ = _raw_http(port, "GET", f"/api/raw?path={inside}")
        assert st == 401

        # 2. DNS rebinding Host -> 403
        st, _, _ = _raw_http(
            port, "GET", "/api/ls",
            headers={"Host": f"evil.rebind:{port}", "Authorization": f"Bearer {token}"},
        )
        assert st == 403

        # 3. Cross-origin Origin -> 403
        st, _, _ = _raw_http(
            port, "GET", "/api/ls",
            headers={"Origin": "https://evil.example", "X-Awnix-Token": token},
        )
        assert st == 403

        auth_hdr = {"Authorization": f"Bearer {token}"}

        # 4. Reading/listing/uploading outside $HOME or via symlink -> 403
        for path_url in (
            "/api/raw?path=/etc/passwd",
            f"/api/preview?path={outside}",
            f"/api/raw?path={escape_link}",
            "/api/ls?path=/etc",
        ):
            st, raw, _ = _raw_http(port, "GET", path_url, headers=auth_hdr)
            assert st == 403, f"Expected 403 for {path_url}, got {st}"
            assert b"OUTSIDE_HOME_SECRET" not in raw

        st_up_out, _, _ = _raw_http(
            port, "POST", f"/api/upload?dir={tmp_path}&name=pwn.sh",
            headers=auth_hdr, body=b"echo pwn",
        )
        assert st_up_out == 403
        assert not (tmp_path / "pwn.sh").exists()

        # 5. Reading inside $HOME succeeds
        st_ok, raw_ok, _ = _raw_http(port, "GET", f"/api/raw?path={inside}", headers=auth_hdr)
        assert st_ok == 200 and raw_ok == b"HELLO_INSIDE_HOME"

        # 6. Upload cap enforced (413 when > MAX_UPLOAD_BYTES=1024; 200 when <= 1024)
        st_big, _, _ = _raw_http(
            port, "POST", f"/api/upload?dir={fake_home}&name=big.bin",
            headers=auth_hdr, body=b"X" * 2048,
        )
        assert st_big == 413
        assert not (fake_home / "big.bin").exists()

        st_small, _, _ = _raw_http(
            port, "POST", f"/api/upload?dir={fake_home}&name=ok.txt",
            headers=auth_hdr, body=b"hello strata",
        )
        assert st_small == 200
        assert (fake_home / "ok.txt").read_bytes() == b"hello strata"

        # 7. SSH option injection rejected (400); valid host passes `--`
        auth_json = {"Content-Type": "application/json", "X-Awnix-Token": token}
        st_ssh_bad, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers=auth_json,
            body=json.dumps({"action": "ssh", "host": "-oProxyCommand=id"}).encode(),
        )
        assert st_ssh_bad == 400
        assert launched == []

        st_ssh_ok, _, _ = _raw_http(
            port, "POST", "/api/action",
            headers=auth_json,
            body=json.dumps({"action": "ssh", "host": "100.64.0.1"}).encode(),
        )
        assert st_ssh_ok == 200
        assert launched[-1][-3:] == ["ssh", "--", "100.64.0.1"]
    finally:
        srv.shutdown()
        srv.server_close()
