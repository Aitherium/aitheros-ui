#!/usr/bin/env python3
"""Tests for awnix_workos_bridge.py and /api/workos/* routes in awnix-uprize-desktop.

Exercises real subprocess invocations of `awiam`, `awdit`, `awseal`, `awshare`, `awbac`,
and `awpermit` in isolated `tmp_path` directories, local-sovereign SQLite fallback (0600),
live FAIRIES mock server proxying, secret-value redaction, and UprizeLocalWebServer HTTP routing.
"""
from __future__ import annotations

import hashlib
import http.server
import importlib.machinery
import importlib.util
import json
import os
import shutil
import socketserver
import stat
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_workos_bridge as bridge  # noqa: E402


def _load_uprize_desktop() -> Any:
    path = LINUX_DIR / "awnix-uprize-desktop"
    loader = importlib.machinery.SourceFileLoader("_awnix_uprize_desktop_workos_test", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


class _MockFairiesServer:
    """In-process HTTP server simulating FAIRIES AitherIdentity (/v1/workos/*, /audit/events) + AitherSecrets."""

    def __init__(self) -> None:
        self.received_audit_events: List[Dict[str, Any]] = []
        self.domains: List[Dict[str, Any]] = []
        self.connections: List[Dict[str, Any]] = []
        self.warrants: List[Dict[str, Any]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def _send(self, code: int, obj: Any) -> None:
                raw = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> Dict[str, Any]:
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n else {}

            def do_GET(self) -> None:
                p = self.path.split("?", 1)[0]
                if p == "/v1/workos/status":
                    self._send(200, {
                        "ok": True,
                        "sso_connections": len(outer.connections),
                        "domains": len(outer.domains),
                        "verified_domains": sum(1 for d in outer.domains if d.get("status") == "verified"),
                        "directories": 1,
                        "log_streams": 1,
                        "warrants": len(outer.warrants),
                    })
                    return
                if p == "/health/detail":
                    self._send(200, {"status": "healthy", "vault": "unlocked", "value": "SHOULD_NEVER_LEAK"})
                    return
                if p == "/secrets" or p.startswith("/v1/secrets/scoped/"):
                    self._send(200, {
                        "secrets": [
                            {
                                "name": "OIDC_CLIENT_SECRET",
                                "scope": "org",
                                "scope_id": "acme",
                                "version": 3,
                                "rotation_status": "current",
                                "value": "SUPER_SECRET_RAW_VALUE_12345",
                                "plaintext": "RAW_PLAINTEXT_LEAK",
                                "private_key": "-----BEGIN PRIVATE KEY-----",
                            }
                        ]
                    })
                    return
                if p.endswith("/domains"):
                    self._send(200, {"domains": outer.domains})
                    return
                if p == "/v1/workos/sso/connections":
                    self._send(200, {"connections": outer.connections})
                    return
                if p == "/v1/workos/fga/warrants":
                    self._send(200, {"warrants": outer.warrants})
                    return
                if p == "/v1/workos/audit/log-streams":
                    self._send(200, {"log_streams": [{"id": "ls_1", "name": "Splunk SOC", "format": "ocsf", "destination_type": "splunk"}]})
                    return
                if p == "/v1/workos/directory-sync/directories":
                    self._send(200, {"directories": [{"id": "dir_acme", "name": "Okta SCIM"}]})
                    return
                if p == "/v1/workos/directory-sync/directories/dir_acme/snapshot":
                    self._send(200, {
                        "directory_id": "dir_acme",
                        "users": [
                            {"id": "scim-alice", "email": "alice@acme.io", "active": True},
                            {"id": "scim-bob", "email": "bob@acme.io", "active": False},
                        ],
                        "groups": [{"id": "grp_eng", "name": "Engineering"}],
                    })
                    return
                self._send(404, {"error": "not_found"})

            def do_POST(self) -> None:
                p = self.path.split("?", 1)[0]
                body = self._read_json()
                if p == "/audit/events":
                    outer.received_audit_events.append(body)
                    self._send(201, {"ok": True, "ingested": True})
                    return
                if p.endswith("/domains"):
                    rec = {
                        "id": "dom_live_1",
                        "domain": body.get("domain"),
                        "txt_host": f"_aither-verify.{body.get('domain')}",
                        "txt_value": "aither-verify=live123",
                        "status": "pending",
                    }
                    outer.domains.append(rec)
                    # Mirror workos_parity.py top-level created record response
                    self._send(201, rec)
                    return
                if p.endswith("/verify"):
                    if "/dom_fail_422/" in p:
                        self._send(422, {"id": "dom_fail_422", "verified": False, "detail": "DNS TXT verification failed"})
                        return
                    for d in outer.domains:
                        d["status"] = "verified"
                    self._send(200, {"verified": True, **(outer.domains[0] if outer.domains else {})})
                    return
                if p == "/v1/workos/portal/generate-link":
                    self._send(201, {
                        "ok": True,
                        "token": "live_portal_tok_1",
                        "intent": body.get("intent"),
                        "link": f"http://127.0.0.1:{outer.port}/v1/workos/portal/live_portal_tok_1",
                        "expires_at": "2099-01-01T00:00:00Z",
                    })
                    return
                if p == "/v1/workos/sso/connections":
                    # Mirror workos_parity.py CreateSSOConnectionRequest validation
                    if not body.get("provider"):
                        self._send(422, {"detail": "provider required"})
                        return
                    if body.get("connection_type") == "saml" and not (body.get("idp_entity_id") or body.get("idp_sso_url")):
                        self._send(422, {"detail": "idp_entity_id or idp_sso_url required"})
                        return
                    if body.get("connection_type") == "oidc" and not body.get("issuer_url"):
                        self._send(422, {"detail": "issuer_url required"})
                        return
                    conn = {"id": "conn_live_1", **body, "state": "active"}
                    outer.connections.append(conn)
                    # Top-level record response
                    self._send(201, conn)
                    return
                if p == "/v1/workos/fga/warrants":
                    w = {"id": "war_live_1", **body}
                    outer.warrants.append(w)
                    # Top-level record response
                    self._send(201, w)
                    return
                if p == "/v1/workos/fga/check":
                    ok = any(
                        w["subject"] == body.get("subject")
                        and w["relation"] == body.get("relation")
                        and w["object"] == body.get("object")
                        for w in outer.warrants
                    )
                    self._send(200, {"ok": True, "allowed": ok, "result": "authorized" if ok else "not_authorized"})
                    return
                self._send(404, {"error": "not_found"})

        class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        self._srv = _Server(("127.0.0.1", 0), Handler)
        self.port = int(self._srv.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()


def _http_req(method: str, url: str, payload: Any = None, headers: Dict[str, str] | None = None) -> Tuple[int, Dict[str, Any]]:
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return int(exc.code), json.loads(exc.read().decode("utf-8") or "{}")


# ── 1. Real awiam subprocess tests ───────────────────────────────────────────

@pytest.mark.skipif(not shutil.which("awiam"), reason="awiam binary not installed")
def test_awiam_real_lifecycle_and_scim_sync(tmp_path: Path) -> None:
    store = tmp_path / "awiam" / "store.json"

    # Add & list
    added = bridge.awiam_add_principal("alice", email="alice@acme.test", home=tmp_path, store_path=store)
    assert added["ok"] is True
    listed = bridge.awiam_list_principals(home=tmp_path, store_path=store)
    assert listed["ok"] is True
    assert listed["count"] == 1
    assert listed["principals"][0]["id"] == "alice"
    assert listed["principals"][0]["active"] is True

    # Issue & revoke token
    issued = bridge.awiam_issue_token("alice", home=tmp_path, store_path=store)
    assert issued["ok"] is True
    assert len(issued["token"]) >= 16
    revoked = bridge.awiam_revoke_token(issued["token"], home=tmp_path, store_path=store)
    assert revoked["ok"] is True

    # Deactivate
    deact = bridge.awiam_deactivate_principal("alice", home=tmp_path, store_path=store)
    assert deact["ok"] is True
    listed2 = bridge.awiam_list_principals(home=tmp_path, store_path=store)
    assert listed2["principals"][0]["active"] is False

    # SCIM snapshot sync
    snap = {
        "directory_id": "dir_test",
        "users": [
            {"id": "carol", "email": "carol@acme.test", "active": True},
            {"id": "dave", "email": "dave@acme.test", "active": False},
        ],
        "groups": [{"id": "g1", "name": "Ops"}],
    }
    sync_res = bridge.sync_directory_to_awiam(snap, home=tmp_path, store_path=store)
    assert sync_res["ok"] is True
    assert "carol" in sync_res["added"]
    assert "dave" in sync_res["deactivated"]
    final_list = bridge.awiam_list_principals(home=tmp_path, store_path=store)
    by_id = {p["id"]: p for p in final_list["principals"]}
    assert by_id["carol"]["active"] is True
    assert by_id["dave"]["active"] is False


@pytest.mark.skipif(not shutil.which("awiam"), reason="awiam binary not installed")
def test_awiam_revoke_leading_dash_token_deterministic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """G16: tokens from secrets.token_urlsafe start with '-' ~1/64 of the time.
    Verify both bridge `--` arg separation and live `awiam` revocation on forced '-' tokens."""
    import time

    store = tmp_path / "awiam" / "dash_store.json"
    added = bridge.awiam_add_principal("alice_dash", email="alice@acme.test", home=tmp_path, store_path=store)
    assert added["ok"] is True

    # 1. Inject real hashed sessions with forced leading-'-' tokens (including '-h...' prefix)
    for forced_tok in ("-MlF_forced_dash_tok_12345", "-hMlF_forced_dash_tok_67890"):
        doc = json.loads(store.read_text(encoding="utf-8"))
        tok_hash = hashlib.sha256(forced_tok.encode("utf-8")).hexdigest()
        doc.setdefault("sessions", {})[tok_hash] = {
            "subject": "alice_dash",
            "issued": time.time(),
            "expires": time.time() + 3600,
        }
        store.write_text(json.dumps(doc), encoding="utf-8")

        revoked = bridge.awiam_revoke_token(forced_tok, home=tmp_path, store_path=store)
        assert revoked["ok"] is True and revoked["revoked"] is True, revoked
        after_doc = json.loads(store.read_text(encoding="utf-8"))
        assert tok_hash not in after_doc.get("sessions", {}), "session was not actually revoked"

    # 2. Verify `--` separator is passed before positional token even if binary is mocked
    seen_argvs: List[List[str]] = []
    real_run_cli = bridge._run_cli

    def _spy_run_cli(argv: List[str], timeout: float = 4.0) -> Dict[str, Any]:
        seen_argvs.append(list(argv))
        return real_run_cli(argv, timeout=timeout)

    monkeypatch.setattr(bridge, "_run_cli", _spy_run_cli)
    res_unknown = bridge.awiam_revoke_token("-abc123", home=tmp_path, store_path=store)
    assert res_unknown["ok"] is True
    assert seen_argvs and "--" in seen_argvs[-1]
    assert seen_argvs[-1][seen_argvs[-1].index("--") + 1] == "-abc123"


# ── 2. Real awbac + awpermit subprocess tests ────────────────────────────────

@pytest.mark.skipif(not shutil.which("awbac"), reason="awbac binary not installed")
def test_awbac_explain_allow_deny_and_unjudged(tmp_path: Path) -> None:
    # Missing policy -> exit 2 -> unjudged (fail-closed)
    missing = bridge.awbac_explain("alice", "secrets:read", "prod", home=tmp_path, policy_path=tmp_path / "missing.json")
    assert missing["allowed"] is False
    assert missing["decision"] == "unjudged"
    assert missing["exit_code"] == 2

    # Real policy file
    pol = tmp_path / "policy.json"
    pol.write_text(json.dumps({
        "roles": {
            "viewer": {"grants": ["secrets:read:*"], "inherits": []},
            "admin": {"grants": ["secrets:write:*"], "inherits": ["viewer"]},
        },
        "subjects": {"alice": ["admin"], "bob": ["viewer"]},
    }), encoding="utf-8")

    allow = bridge.awbac_explain("alice", "secrets:read", "db_url", home=tmp_path, policy_path=pol)
    assert allow["ok"] is True
    assert allow["allowed"] is True
    assert allow["decision"] == "allow"
    assert allow["exit_code"] == 0

    deny = bridge.awbac_explain("bob", "secrets:write", "db_url", home=tmp_path, policy_path=pol)
    assert deny["ok"] is True
    assert deny["allowed"] is False
    assert deny["decision"] == "deny"
    assert deny["exit_code"] == 1


@pytest.mark.skipif(not shutil.which("awpermit"), reason="awpermit binary not installed")
def test_awpermit_real_mint_and_verify(tmp_path: Path) -> None:
    kp = tmp_path / "issuer.key"
    ks = tmp_path / "keyset.json"
    assert subprocess.run(["awpermit", "keygen", "--key", str(kp)], check=False).returncode == 0
    ks_proc = subprocess.run(["awpermit", "keyset", "--iss", "https://fairies.local", "--key", str(kp)], capture_output=True, text=True, check=False)
    assert ks_proc.returncode == 0
    ks.write_text(ks_proc.stdout, encoding="utf-8")

    mint = subprocess.run(
        ["awpermit", "mint", "--iss", "https://fairies.local", "--key", str(kp),
         "--sub", "agent:deploy", "--for", "alice", "--aud", "vault", "--scope", "secrets:read"],
        capture_output=True, text=True, check=False,
    )
    assert mint.returncode == 0
    tok = mint.stdout.strip()

    ok_ver = bridge.awpermit_verify_permit(tok, "vault", keyset_path=ks, action="secrets:read", home=tmp_path)
    assert ok_ver["ok"] is True
    assert ok_ver["valid"] is True
    assert ok_ver["decision"] == "holds"

    bad_ver = bridge.awpermit_verify_permit(tok, "vault", keyset_path=ks, action="secrets:delete", home=tmp_path)
    assert bad_ver["ok"] is True
    assert bad_ver["valid"] is False
    assert bad_ver["decision"] == "refused"


# ── 3. Real awdit subprocess tests + OCSF shipping ───────────────────────────

@pytest.mark.skipif(not shutil.which("awdit"), reason="awdit binary not installed")
def test_awdit_real_verify_append_tail_tamper_and_ocsf_ship(tmp_path: Path) -> None:
    log = tmp_path / "awdit" / "workos.jsonl"

    # Missing log -> exit 2 -> status == "missing" (never verified!)
    v_missing = bridge.awdit_verify(home=tmp_path, log_path=log)
    assert v_missing["verified"] is False
    assert v_missing["status"] == "missing"
    assert v_missing["exit_code"] == 2

    # Append two records
    a1 = bridge.awdit_append("sso.login", actor="alice@acme.io", action="login", target="uprizeos", outcome="allow", home=tmp_path, log_path=log)
    a2 = bridge.awdit_append("rbac.deny", actor="bob@acme.io", action="write", target="vault", outcome="deny", home=tmp_path, log_path=log)
    assert a1["ok"] is True and len(a1["hash"]) == 64
    assert a2["ok"] is True and len(a2["hash"]) == 64

    # Verify intact chain -> exit 0 -> verified
    v_ok = bridge.awdit_verify(home=tmp_path, log_path=log)
    assert v_ok["verified"] is True
    assert v_ok["status"] == "verified"
    assert v_ok["exit_code"] == 0
    assert v_ok["count"] == 2

    # Tail
    tail = bridge.awdit_tail(limit=10, home=tmp_path, log_path=log, server_url="http://127.0.0.1:1")
    assert tail["ok"] is True
    assert tail["count"] == 2
    assert tail["records"][0]["event"] == "sso.login"

    # Ship OCSF to mock FAIRIES server
    srv = _MockFairiesServer()
    try:
        shipped = bridge.ship_awdit_to_fairies(home=tmp_path, log_path=log, server_url=srv.url)
        assert shipped["ok"] is True
        assert shipped["mode"] == "fairies-live"
        assert shipped["shipped"] == 2
        assert len(srv.received_audit_events) == 2
        assert srv.received_audit_events[0]["ocsf_version"] == "1.1.0"
        assert srv.received_audit_events[0]["unmapped"]["awdit_hash"] == a1["hash"]
    finally:
        srv.close()

    # Tamper with log -> exit 1 -> tampered
    raw_text = log.read_text(encoding="utf-8").replace("alice@acme.io", "mallory@evil.io")
    log.write_text(raw_text, encoding="utf-8")
    v_tamper = bridge.awdit_verify(home=tmp_path, log_path=log)
    assert v_tamper["verified"] is False
    assert v_tamper["status"] == "tampered"
    assert v_tamper["exit_code"] == 1


# ── 4. Real awseal + awshare subprocess tests ────────────────────────────────

@pytest.mark.skipif(not (shutil.which("awseal") and shutil.which("awshare")), reason="awseal/awshare not installed")
def test_awseal_and_awshare_real_verification(tmp_path: Path) -> None:
    kp = tmp_path / "org.key"
    assert subprocess.run(["awseal", "keygen", "--path", str(kp)], check=False).returncode == 0
    pk = bridge.awseal_pubkey(key_path=kp, home=tmp_path)
    assert pk["ok"] is True and len(pk["pubkey"]) == 64

    pkg = tmp_path / "policy_pack"
    pkg.mkdir()
    (pkg / "policy.json").write_text('{"roles":{}}', encoding="utf-8")
    assert subprocess.run(["awseal", "sign", str(pkg), "--subject", "workos-policy", "--key-path", str(kp)], check=False).returncode == 0

    ver_ok = bridge.awseal_verify(pkg, expected_key=pk["pubkey"], home=tmp_path)
    assert ver_ok["verified"] is True
    assert ver_ok["status"] == "verified"
    assert ver_ok["key_trusted"] is True

    # Publish & inspect via awshare
    bdir = tmp_path / "bundles"
    bdir.mkdir()
    pub = subprocess.run(["awshare", "publish", str(pkg), "--out", str(bdir), "--name", "policy-v1"], capture_output=True, text=True, check=False)
    assert pub.returncode == 0
    manifests = list(bdir.glob("*.awshare.json"))
    assert len(manifests) == 1

    insp = bridge.awshare_inspect(manifests[0], home=tmp_path)
    assert insp["ok"] is True
    assert insp["manifest"]["name"] == "policy-v1"

    trust = bridge.get_trust_status(home=tmp_path, policy_dir=pkg, bundles_dir=bdir, key_path=kp)
    assert trust["ok"] is True
    assert trust["org_pubkey"] == pk["pubkey"]
    assert trust["policy_seal"]["verified"] is True
    assert trust["bundles_count"] == 1

    # Tamper with policy file -> awseal verify must fail (exit 1)
    (pkg / "policy.json").write_text('{"roles":{"hacked":{}}}', encoding="utf-8")
    ver_bad = bridge.awseal_verify(pkg, expected_key=pk["pubkey"], home=tmp_path)
    assert ver_bad["verified"] is False
    assert ver_bad["status"] == "failed"
    assert ver_bad["exit_code"] == 1


# ── 5. AitherSecrets metadata redaction & FAIRIES live vs local-sovereign ────

def test_secrets_metadata_never_leaks_raw_values_and_fairies_live_proxy(tmp_path: Path) -> None:
    srv = _MockFairiesServer()
    try:
        posture = bridge.get_workos_posture(home=tmp_path, server_url=srv.url, secrets_url=srv.url)
        assert posture["ok"] is True
        assert posture["mode"] == "fairies-live"
        assert posture["fairies_server"]["identity"]["live"] is True
        assert posture["fairies_server"]["secrets"]["live"] is True
        # Ensure raw "value" key from health/detail was stripped
        assert "value" not in posture["fairies_server"]["secrets"]["health"]
        assert "SHOULD_NEVER_LEAK" not in json.dumps(posture)

        sec = bridge.get_secrets_metadata(home=tmp_path, secrets_url=srv.url, scope="org", scope_id="acme")
        assert sec["ok"] is True
        assert sec["mode"] == "fairies-live"
        assert sec["count"] == 1
        assert sec["secrets"][0]["name"] == "OIDC_CLIENT_SECRET"
        dumped = json.dumps(sec)
        assert "SUPER_SECRET_RAW_VALUE_12345" not in dumped
        assert "RAW_PLAINTEXT_LEAK" not in dumped
        assert "BEGIN PRIVATE KEY" not in dumped

        # Proxy domains, portal link, SSO connections, FGA warrants & check
        dom = bridge.workos_add_domain("acme.io", "acme", home=tmp_path, server_url=srv.url)
        assert dom["ok"] is True and dom["mode"] == "fairies-live" and dom["domain"]["id"] == "dom_live_1"
        ver_422 = bridge.workos_verify_domain("dom_fail_422", "acme", home=tmp_path, server_url=srv.url)
        assert ver_422["ok"] is True and ver_422["mode"] == "fairies-live" and ver_422["verified"] is False
        ver = bridge.workos_verify_domain("dom_live_1", "acme", home=tmp_path, server_url=srv.url)
        assert ver["ok"] is True and ver["verified"] is True and ver["mode"] == "fairies-live"
        link = bridge.workos_generate_portal_link("sso", "acme", home=tmp_path, server_url=srv.url)
        assert link["ok"] is True and link["mode"] == "fairies-live" and link["token"] == "live_portal_tok_1"
        conn = bridge.workos_create_sso_connection(
            {"name": "Okta SAML", "protocol": "saml", "metadata_url": "https://idp.acme.io/sso", "tenant_id": "acme"},
            home=tmp_path,
            server_url=srv.url,
        )
        assert conn["ok"] is True and conn["mode"] == "fairies-live" and conn["connection"]["provider"] == "saml"
        conn_oidc = bridge.workos_create_sso_connection(
            {"name": "Keycloak OIDC", "protocol": "oidc", "issuer": "https://auth.acme.io", "tenant_id": "acme"},
            home=tmp_path,
            server_url=srv.url,
        )
        assert conn_oidc["ok"] is True and conn_oidc["mode"] == "fairies-live" and conn_oidc["connection"]["issuer_url"] == "https://auth.acme.io"
        war = bridge.workos_create_fga_warrant("user:alice", "admin", "org:acme", "acme", home=tmp_path, server_url=srv.url)
        assert war["ok"] is True and war["mode"] == "fairies-live" and war["warrant"]["id"] == "war_live_1"
        chk = bridge.workos_fga_check("user:alice", "admin", "org:acme", "acme", home=tmp_path, server_url=srv.url)
        assert chk["ok"] is True and chk["allowed"] is True and chk["mode"] == "fairies-live"
    finally:
        srv.close()


def test_local_sovereign_sqlite_fallback_and_0600_permissions(tmp_path: Path) -> None:
    offline = "http://127.0.0.1:1"
    posture = bridge.get_workos_posture(home=tmp_path, server_url=offline, secrets_url=offline)
    assert posture["ok"] is True
    assert posture["mode"] == "local-sovereign"

    # Domain add + fail-closed verify + TXT match verify
    d = bridge.workos_add_domain("corp.example", "org1", home=tmp_path, server_url=offline)
    assert d["ok"] is True and d["mode"] == "local-sovereign"
    did = d["domain"]["id"]
    txt_val = d["domain"]["txt_value"]

    # Check DB file mode is 0600
    db_file = tmp_path / ".local" / "share" / "awnix" / "workos-local.db"
    assert db_file.is_file()
    assert stat.S_IMODE(os.stat(db_file).st_mode) == 0o600

    v_fail = bridge.workos_verify_domain(did, "org1", home=tmp_path, server_url=offline, txt_records=[])
    assert v_fail["verified"] is False
    v_ok = bridge.workos_verify_domain(did, "org1", home=tmp_path, server_url=offline, txt_records=[txt_val])
    assert v_ok["verified"] is True

    # Portal link intents
    bad_intent = bridge.workos_generate_portal_link("unknown_intent", "org1", home=tmp_path, server_url=offline)
    assert bad_intent["ok"] is False
    good_link = bridge.workos_generate_portal_link("domain_verification", "org1", home=tmp_path, server_url=offline)
    assert good_link["ok"] is True and good_link["mode"] == "local-sovereign"

    # SSO connection + FGA warrant + fail-closed check
    c = bridge.workos_create_sso_connection({"name": "Keycloak OIDC", "connection_type": "oidc", "tenant_id": "org1", "domains": ["corp.example"]}, home=tmp_path, server_url=offline)
    assert c["ok"] is True and c["mode"] == "local-sovereign"
    conns = bridge.workos_list_sso_connections("org1", home=tmp_path, server_url=offline)
    assert conns["count"] == 1

    w = bridge.workos_create_fga_warrant("user:alice", "editor", "doc:1", "org1", home=tmp_path, server_url=offline)
    assert w["ok"] is True
    assert bridge.workos_fga_check("user:alice", "editor", "doc:1", "org1", home=tmp_path, server_url=offline)["allowed"] is True
    assert bridge.workos_fga_check("user:bob", "editor", "doc:1", "org1", home=tmp_path, server_url=offline)["allowed"] is False


# ── 6. End-to-end HTTP routing via UprizeLocalWebServer (:47940) ─────────────

def test_uprize_desktop_http_workos_routes_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWNIX_WORKOS_HOME", str(tmp_path))
    monkeypatch.setenv("AWNIX_WORKOS_SERVER_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AWNIX_SECRETS_URL", "http://127.0.0.1:1")
    mod = _load_uprize_desktop()
    srv = mod.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start().rstrip("/")
    try:
        # 1. GET /api/workos/status
        code, st = _http_req("GET", f"{base}/api/workos/status")
        assert code == 200 and st["ok"] is True and st["mode"] == "local-sovereign"

        # 2. Cross-origin guard must block non-loopback Origin
        code_bad, _ = _http_req("GET", f"{base}/api/workos/status", headers={"Origin": "https://evil.example"})
        assert code_bad == 403

        # 3. Domains GET/POST + verify
        code, d_post = _http_req("POST", f"{base}/api/workos/domains", {"domain": "uprize.test", "tenant_id": "t1"})
        assert code == 200 and d_post["ok"] is True
        code, d_get = _http_req("GET", f"{base}/api/workos/domains?tenant_id=t1")
        assert code == 200 and d_get["count"] == 1
        code, d_ver = _http_req("POST", f"{base}/api/workos/domains/verify", {"domain_id": d_post["domain"]["id"], "tenant_id": "t1"})
        assert code == 200 and d_ver["ok"] is True

        # 4. Portal link
        code, pl = _http_req("POST", f"{base}/api/workos/portal/link", {"intent": "sso", "tenant_id": "t1"})
        assert code == 200 and pl["ok"] is True and pl["intent"] == "sso"

        # 5. SSO connections
        code, sc = _http_req("POST", f"{base}/api/workos/sso/connections", {"name": "Entra SAML", "connection_type": "saml", "tenant_id": "t1"})
        assert code == 200 and sc["ok"] is True
        code, sc_list = _http_req("GET", f"{base}/api/workos/sso/connections?tenant_id=t1")
        assert code == 200 and sc_list["count"] == 1

        # 6. IAM principals & sync
        if shutil.which("awiam"):
            code, iam_add = _http_req("POST", f"{base}/api/workos/iam/principals", {"action": "add", "id": "eve", "email": "eve@uprize.test"})
            assert code == 200 and iam_add["ok"] is True
            code, iam_list = _http_req("GET", f"{base}/api/workos/iam/principals")
            assert code == 200 and any(p["id"] == "eve" for p in iam_list["principals"])
            code, iam_sync = _http_req("POST", f"{base}/api/workos/iam/sync", {"snapshot": {"users": [{"id": "frank", "email": "frank@uprize.test", "active": True}]}})
            assert code == 200 and iam_sync["ok"] is True and "frank" in iam_sync["added"]

        # 7. RBAC explain & FGA warrants
        if shutil.which("awbac"):
            pol = tmp_path / "pol.json"
            pol.write_text(json.dumps({"roles": {"ops": {"grants": ["deploy:run"]}}, "subjects": {"eve": ["ops"]}}), encoding="utf-8")
            code, exp = _http_req("POST", f"{base}/api/workos/rbac/explain", {"subject": "eve", "action": "deploy", "resource": "run", "policy_path": str(pol)})
            assert code == 200 and exp["allowed"] is True
        code, fw = _http_req("POST", f"{base}/api/workos/fga/warrants", {"subject": "user:eve", "relation": "owner", "object": "proj:1", "tenant_id": "t1"})
        assert code == 200 and fw["ok"] is True
        code, fw_list = _http_req("GET", f"{base}/api/workos/fga/warrants?tenant_id=t1")
        assert code == 200 and fw_list["count"] == 1
        code, fchk = _http_req("POST", f"{base}/api/workos/fga/check", {"subject": "user:eve", "relation": "owner", "object": "proj:1", "tenant_id": "t1"})
        assert code == 200 and fchk["allowed"] is True

        # 8. Audit append, tail, verify
        if shutil.which("awdit"):
            code, a_app = _http_req("POST", f"{base}/api/workos/audit/append", {"event": "workstation.boot", "actor": "eve", "action": "boot", "target": "uprizeos", "outcome": "allow"})
            assert code == 200 and a_app["ok"] is True
            code, a_ver = _http_req("GET", f"{base}/api/workos/audit/verify")
            assert code == 200 and a_ver["verified"] is True
            code, a_tail = _http_req("GET", f"{base}/api/workos/audit/tail?limit=10")
            assert code == 200 and a_tail["count"] >= 1

        # 9. Trust status, verify-seal, secrets metadata
        code, tr = _http_req("GET", f"{base}/api/workos/trust/status")
        assert code == 200 and tr["ok"] is True
        code, vs = _http_req("POST", f"{base}/api/workos/trust/verify-seal", {"directory": str(tmp_path)})
        assert code == 200 and vs["verified"] is False and vs["status"] == "unjudged"
        code, sm = _http_req("GET", f"{base}/api/workos/secrets/metadata")
        assert code == 200 and sm["ok"] is True and sm["values_redacted"] is True
    finally:
        srv.stop()
