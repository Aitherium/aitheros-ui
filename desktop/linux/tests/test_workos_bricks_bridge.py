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
_LINUX_DIR_STR = str(LINUX_DIR)
if _LINUX_DIR_STR in sys.path:
    sys.path.remove(_LINUX_DIR_STR)
sys.path.insert(0, _LINUX_DIR_STR)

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
        self.sessions: List[Dict[str, Any]] = [
            {"id": "abcdef0123456789", "created_at": "2026-12-26T01:00:00Z", "last_active": "2026-12-26T05:00:00Z", "is_current": True},
            {"id": "9988776655443322", "created_at": "2026-12-25T10:00:00Z", "last_active": "2026-12-26T04:00:00Z", "is_current": False},
        ]
        self.invites: List[Dict[str, Any]] = []
        self.mfa_policies: Dict[str, Dict[str, Any]] = {
            "admin": {"role": "admin", "policy": "required", "required": True, "methods": ["webauthn", "totp"], "grace_period_days": 0},
            "operator": {"role": "operator", "policy": "required", "required": True, "methods": ["webauthn", "totp"], "grace_period_days": 7},
            "member": {"role": "member", "policy": "nudge", "required": False, "methods": ["webauthn", "totp"], "grace_period_days": 14},
        }
        self.radar_policy: Dict[str, Any] = {
            "tenant_id": "acme",
            "brute_force_max_attempts": 5,
            "brute_force_window_s": 900,
            "impossible_travel_enabled": True,
            "bot_protection_enabled": True,
            "block_disposable_email": True,
            "updated_at": "2026-12-26T06:00:00Z",
        }
        self.radar_events: List[Dict[str, Any]] = [
            {
                "id": "rad_live_1",
                "tenant_id": "acme",
                "event_type": "brute_force_blocked",
                "verdict": "block",
                "risk_score": 92.0,
                "ip_address": "203.0.113.9",
                "reason": "Max attempts exceeded",
                "created_at": "2026-12-26T06:10:00Z",
            },
        ]
        self.radar_blocklist: List[Dict[str, Any]] = []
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

            def _bundle_payload(self, tenant_id: str, device_id: str) -> Dict[str, Any]:
                return {
                    "tenant_id": tenant_id,
                    "issued_at": "2026-12-26T07:00:00Z",
                    "org_pubkey": "ed25519:LIVE_ORG_PUBKEY_BASE64URL_DEMO",
                    "enrolled_device_id": device_id or "wkst_live_001",
                    "signature_alg": "Ed25519",
                    "signature": "sig_demo_ed25519",
                    "awbac_policy": {
                        "roles": {
                            "viewer": {"grants": ["status:read:*"], "inherits": []},
                            "admin": {"grants": ["domains:write:*", "radar:write:*"], "inherits": ["viewer"]},
                        },
                        "subjects": {"scim-alice": ["admin"]},
                    },
                    "awiam_snapshot": {
                        "tenant_id": tenant_id,
                        "directory_id": "dir_acme",
                        "users": [
                            {"id": "scim-alice", "email": "alice@acme.io", "active": True},
                        ],
                        "groups": [{"id": "grp_eng", "name": "Engineering"}],
                    },
                    "fga_warrants": [
                        {"id": "war_bundle_1", "subject": "user:scim-alice", "relation": "admin", "object": f"org:{tenant_id}"},
                    ],
                }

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
                if p == "/v1/workos/workstation/bundle":
                    self._send(200, self._bundle_payload("acme", "wkst_live_001"))
                    return
                if p == "/auth/webauthn/status":
                    self._send(200, {
                        "available": True,
                        "has_credentials": True,
                        "credentials": [{"id": "cred_yubi_1", "name": "YubiKey 5C"}],
                    })
                    return
                if p == "/auth/me/sessions":
                    self._send(200, {"sessions": list(outer.sessions), "count": len(outer.sessions)})
                    return
                if p == "/admin/invites":
                    self._send(200, {"invites": list(outer.invites)})
                    return
                if p == "/admin/2fa/policies":
                    self._send(200, dict(outer.mfa_policies))
                    return
                if p == "/v1/workos/radar/policy":
                    self._send(200, dict(outer.radar_policy))
                    return
                if p == "/v1/workos/radar/events":
                    self._send(200, {"tenant_id": "acme", "events": list(outer.radar_events), "count": len(outer.radar_events)})
                    return
                if p == "/v1/workos/radar/blocklist":
                    self._send(200, {"tenant_id": "acme", "entries": list(outer.radar_blocklist), "blocklist": list(outer.radar_blocklist), "count": len(outer.radar_blocklist)})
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

            def do_PUT(self) -> None:
                p = self.path.split("?", 1)[0]
                body = self._read_json()
                if p.startswith("/admin/2fa/policies/"):
                    role = p.rsplit("/", 1)[-1]
                    pol = {
                        "role": role,
                        "policy": body.get("policy", "required"),
                        "required": bool(body.get("required", body.get("policy") in ("required", "strict"))),
                        "methods": body.get("methods") or ["webauthn", "totp"],
                        "grace_period_days": int(body.get("grace_period_days", 0)),
                        "updated_at": "2026-12-26T07:01:00Z",
                    }
                    outer.mfa_policies[role] = pol
                    self._send(200, {"message": f"Policy updated for role '{role}'", "policy": pol})
                    return
                if p == "/v1/workos/radar/policy":
                    outer.radar_policy.update({k: v for k, v in body.items() if v is not None})
                    outer.radar_policy["updated_at"] = "2026-12-26T07:02:00Z"
                    self._send(200, dict(outer.radar_policy))
                    return
                self._send(404, {"error": "not_found"})

            def do_DELETE(self) -> None:
                p = self.path.split("?", 1)[0]
                if p.startswith("/admin/invites/"):
                    iid = p.rsplit("/", 1)[-1]
                    before = len(outer.invites)
                    outer.invites = [i for i in outer.invites if i.get("id") != iid]
                    if len(outer.invites) < before:
                        self._send(200, {"revoked": True, "id": iid})
                    else:
                        self._send(404, {"detail": "Invite not found"})
                    return
                if p.startswith("/v1/workos/radar/blocklist/"):
                    eid = p.rsplit("/", 1)[-1]
                    before = len(outer.radar_blocklist)
                    outer.radar_blocklist = [e for e in outer.radar_blocklist if e.get("id") != eid]
                    if len(outer.radar_blocklist) < before:
                        self._send(200, {"deleted": True, "id": eid, "tenant_id": "acme"})
                    else:
                        self._send(404, {"detail": "not_found"})
                    return
                self._send(404, {"error": "not_found"})

            def do_POST(self) -> None:
                p = self.path.split("?", 1)[0]
                body = self._read_json()
                if p == "/v1/workos/workstation/enroll":
                    self._send(201, self._bundle_payload(str(body.get("tenant_id") or "acme"), str(body.get("device_id") or "wkst_live_001")))
                    return
                if p == "/auth/me/sessions/revoke":
                    sid = str(body.get("id") or body.get("session_id") or "")
                    before = len(outer.sessions)
                    if sid == "all":
                        outer.sessions = []
                    else:
                        outer.sessions = [s for s in outer.sessions if s.get("id") != sid]
                    revoked = before - len(outer.sessions)
                    if revoked > 0 or sid == "all":
                        self._send(200, {"revoked": revoked})
                    else:
                        self._send(404, {"detail": "session not found"})
                    return
                if p == "/admin/invites":
                    inv = {
                        "id": f"inv_live_{len(outer.invites) + 1}",
                        "email": body.get("email", ""),
                        "roles": body.get("roles") or ["member"],
                        "note": body.get("note", ""),
                        "created_at": "2026-12-26T07:00:00Z",
                        "expires_at": "2027-01-02T07:00:00Z",
                        "consumable": True,
                    }
                    outer.invites.append(inv)
                    self._send(201, {"invite": inv})
                    return
                if p == "/v1/workos/radar/events":
                    ev = {"id": f"rad_live_{len(outer.radar_events) + 1}", "created_at": "2026-12-26T07:05:00Z", **body}
                    outer.radar_events.insert(0, ev)
                    self._send(201, ev)
                    return
                if p == "/v1/workos/radar/blocklist":
                    et = body.get("entry_type") or body.get("type") or "ip"
                    entry = {
                        "id": f"blk_live_{len(outer.radar_blocklist) + 1}",
                        "tenant_id": body.get("tenant_id") or "acme",
                        "entry_type": et,
                        "type": et,
                        "value": body.get("value", ""),
                        "reason": body.get("reason", ""),
                        "created_at": "2026-12-26T07:05:00Z",
                    }
                    outer.radar_blocklist.append(entry)
                    self._send(201, entry)
                    return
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
    c = bridge.workos_create_sso_connection(
        {"name": "Keycloak OIDC", "connection_type": "oidc", "tenant_id": "org1", "domains": ["corp.example"]},
        home=tmp_path,
        server_url=offline,
    )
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

        # 6. IAM principals & sync (including UI revoke-by-principal-id without token)
        if shutil.which("awiam"):
            code, iam_add = _http_req("POST", f"{base}/api/workos/iam/principals", {"action": "add", "id": "eve", "email": "eve@uprize.test"})
            assert code == 200 and iam_add["ok"] is True
            code, iam_list = _http_req("GET", f"{base}/api/workos/iam/principals")
            assert code == 200 and any(p["id"] == "eve" for p in iam_list["principals"])
            code, iam_rev = _http_req("POST", f"{base}/api/workos/iam/principals", {"action": "revoke", "id": "eve", "principal_id": "eve"})
            assert code == 200 and iam_rev["ok"] is True and iam_rev["active"] is False
            code, iam_sync = _http_req(
                "POST",
                f"{base}/api/workos/iam/sync",
                {"snapshot": {"users": [{"id": "frank", "email": "frank@uprize.test", "active": True}]}},
            )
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
            code, a_app = _http_req(
                "POST",
                f"{base}/api/workos/audit/append",
                {"event": "workstation.boot", "actor": "eve", "action": "boot", "target": "uprizeos", "outcome": "allow"},
            )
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

        # 10. 1-click workstation enrollment (P0-3)
        code, en = _http_req("POST", f"{base}/api/workos/enroll", {"tenant_id": "t1", "org_name": "Uprize Corp"})
        assert code == 200 and en["ok"] is True and en["enrolled"] is True
        assert en["tenant_id"] == "t1" and en["org_name"] == "Uprize Corp"
        assert en["posture"]["enrolled"] is True
        assert en["bricks_initialized_count"] >= 3  # awbac policy, awshare, awpermit always initialized even without CLIs

        # 11. AuthKit routes (P1-1)
        code, ak_st = _http_req("GET", f"{base}/api/workos/authkit/status?tenant_id=t1")
        assert code == 200 and ak_st["ok"] is True and len(ak_st["mfa_policies"]) >= 3
        code, ak_inv = _http_req("POST", f"{base}/api/workos/authkit/invites", {"email": "new@uprize.test", "role": "operator", "tenant_id": "t1"})
        assert code == 200 and ak_inv["ok"] is True and ak_inv["invite"]["email"] == "new@uprize.test"
        code, ak_invs = _http_req("GET", f"{base}/api/workos/authkit/invites?tenant_id=t1")
        assert code == 200 and ak_invs["count"] == 1
        code, ak_mfa = _http_req("POST", f"{base}/api/workos/authkit/mfa-policy", {"role": "member", "required": True, "methods": ["webauthn", "totp"], "tenant_id": "t1"})
        assert code == 200 and ak_mfa["ok"] is True and ak_mfa["policy"]["required"] is True
        code, ak_mfa_get = _http_req("GET", f"{base}/api/workos/authkit/mfa-policy?tenant_id=t1")
        assert code == 200 and any(p["role"] == "member" and p["required"] is True for p in ak_mfa_get["policies"])
        code, ak_ses = _http_req("GET", f"{base}/api/workos/authkit/sessions?tenant_id=t1")
        assert code == 200 and ak_ses["ok"] is True
        code, ak_rev = _http_req("POST", f"{base}/api/workos/authkit/sessions/revoke", {"session_id": "all", "tenant_id": "t1"})
        assert code == 200 and ak_rev["ok"] is True

        # 12. Radar routes (P1-2) including POST action:"remove" AND HTTP DELETE
        code, r_pol = _http_req("GET", f"{base}/api/workos/radar/policy?tenant_id=t1")
        assert code == 200 and r_pol["ok"] is True and "awwall" in r_pol
        code, r_upd = _http_req("POST", f"{base}/api/workos/radar/policy", {"tenant_id": "t1", "brute_force_max_attempts": 3, "bot_protection_enabled": True})
        assert code == 200 and r_upd["ok"] is True and r_upd["policy"]["brute_force_max_attempts"] == 3
        code, r_add1 = _http_req("POST", f"{base}/api/workos/radar/blocklist", {"entry_type": "ip", "value": "198.51.100.7", "reason": "brute_force", "tenant_id": "t1"})
        assert code == 200 and r_add1["ok"] is True
        code, r_add2 = _http_req("POST", f"{base}/api/workos/radar/blocklist", {"entry_type": "domain", "value": "spam.example", "reason": "disposable", "tenant_id": "t1"})
        assert code == 200 and r_add2["ok"] is True
        code, r_bl = _http_req("GET", f"{base}/api/workos/radar/blocklist?tenant_id=t1")
        assert code == 200 and r_bl["count"] == 2
        # Remove via POST action="remove"
        code, r_rm1 = _http_req("POST", f"{base}/api/workos/radar/blocklist", {"action": "remove", "id": r_add1["entry"]["id"], "tenant_id": "t1"})
        assert code == 200 and r_rm1["ok"] is True and r_rm1["removed"] is True
        # Remove via HTTP DELETE
        code, r_rm2 = _http_req("DELETE", f"{base}/api/workos/radar/blocklist?id={r_add2['entry']['id']}&tenant_id=t1")
        assert code == 200 and r_rm2["ok"] is True and r_rm2["removed"] is True
        code, r_bl2 = _http_req("GET", f"{base}/api/workos/radar/blocklist?tenant_id=t1")
        assert code == 200 and r_bl2["count"] == 0
        code, r_evs = _http_req("GET", f"{base}/api/workos/radar/events?tenant_id=t1&limit=20")
        assert code == 200 and r_evs["ok"] is True and r_evs["count"] >= 2
    finally:
        srv.stop()


# ── 7. Smart FAIRIES Server Discovery (P0-1) ─────────────────────────────────

def test_smart_discovery_override_never_probes_network_and_candidate_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bridge._clear_discovery_cache()
    calls: List[str] = []
    real_http = bridge._http

    def _spy_http(method: str, url: str, home_dir: Path, **kw: Any) -> Dict[str, Any]:
        calls.append(url)
        return real_http(method, url, home_dir, **kw)

    monkeypatch.setattr(bridge, "_http", _spy_http)
    # 1. Explicit env var MUST return immediately with ZERO probe calls
    monkeypatch.setenv("AWNIX_WORKOS_SERVER_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AWNIX_SECRETS_URL", "http://127.0.0.1:2")
    assert bridge._resolve_server_url(None, tmp_path) == "http://127.0.0.1:1"
    assert bridge._resolve_secrets_url(None, tmp_path) == "http://127.0.0.1:2"
    assert calls == []

    # 2. AITHER_WORKOS_SERVER_URL override also skips probing
    monkeypatch.delenv("AWNIX_WORKOS_SERVER_URL", raising=False)
    monkeypatch.setenv("AITHER_WORKOS_SERVER_URL", "http://127.0.0.1:3")
    assert bridge._resolve_server_url(None, tmp_path) == "http://127.0.0.1:3"
    assert calls == []

    # 3. Candidate probing order when NO explicit override is set
    for k in ("AWNIX_WORKOS_SERVER_URL", "AITHER_WORKOS_SERVER_URL", "AITHER_IDENTITY_URL", "FAIRIES_SERVER_URL", "AWNIX_SECRETS_URL", "AITHER_SECRETS_URL"):
        monkeypatch.delenv(k, raising=False)
    srv = _MockFairiesServer()
    try:
        monkeypatch.setattr(bridge, "FAIRIES_IDENTITY_CANDIDATES", ("http://127.0.0.1:1", srv.url, "http://127.0.0.1:2"))
        monkeypatch.setattr(bridge, "FAIRIES_SECRETS_CANDIDATES", ("http://127.0.0.1:1", srv.url))
        bridge._clear_discovery_cache()
        resolved_id = bridge._resolve_server_url(None, tmp_path)
        resolved_sec = bridge._resolve_secrets_url(None, tmp_path)
        assert resolved_id == srv.url
        assert resolved_sec == srv.url
        assert calls[0] == "http://127.0.0.1:1/v1/workos/status"
        assert calls[1] == f"{srv.url}/v1/workos/status"
    finally:
        srv.close()

    # 4. Internal CA bundle detection works for non-loopback HTTPS URLs
    fake_ca = tmp_path / ".aither" / "tls" / "ca-bundle-with-fleet.pem"
    fake_ca.parent.mkdir(parents=True, exist_ok=True)
    fake_ca.write_text("", encoding="utf-8")
    monkeypatch.delenv("AITHER_CA_BUNDLE", raising=False)
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    assert bridge._find_ca_bundle(tmp_path) == str(fake_ca)


# ── 8. 1-Click Workstation Enrollment & Policy Bootstrap (P0-3) ──────────────

@pytest.mark.skipif(
    not all(shutil.which(b) for b in ("awseal", "awiam", "awbac", "awdit")),
    reason="aw* sovereign brick binaries not installed",
)
def test_workstation_enroll_real_bricks_local_and_fairies_live(tmp_path: Path) -> None:
    offline = "http://127.0.0.1:1"
    # 1. First run offline (local-sovereign) bootstraps all 6 brick stores cleanly
    en1 = bridge.workos_enroll_workstation(tenant_id="acme", org_name="Acme Corp", server_url=offline, home=tmp_path)
    assert en1["ok"] is True
    assert en1["enrolled"] is True
    assert en1["mode"] == "local-sovereign"
    assert en1["tenant_id"] == "acme"
    assert len(en1["org_pubkey"]) == 64
    assert en1["bricks_initialized"]["awseal"]["sealed"] is True
    assert en1["bricks_initialized"]["awbac"]["initialized"] is True
    assert en1["bricks_initialized"]["awiam"]["principals_count"] >= 1
    assert en1["bricks_initialized"]["awdit"]["initialized"] is True
    assert en1["bricks_initialized"]["awshare"]["initialized"] is True
    assert en1["bricks_initialized"]["awpermit"]["initialized"] is True
    assert en1["posture"]["enrolled"] is True
    assert en1["posture"]["bricks_initialized"] == 6

    # Real awseal verify succeeds on BOTH ~/.config/awnix/workos/ and policy/
    workos_dir = tmp_path / ".config" / "awnix" / "workos"
    ver_root = bridge.awseal_verify(workos_dir, expected_key=en1["workstation_pubkey"], home=tmp_path)
    assert ver_root["verified"] is True and ver_root["key_trusted"] is True
    trust = bridge.get_trust_status(home=tmp_path)
    assert trust["policy_seal"]["verified"] is True

    # Real awbac explain uses bootstrapped least-privilege policy
    op = bridge._local_operator_id()
    assert bridge.awbac_explain(op, "domains:write", "acme", home=tmp_path)["allowed"] is True
    assert bridge.awbac_explain("workstation:local", "domains:write", "acme", home=tmp_path)["allowed"] is False

    # Real awdit verify proves intact workstation.enrolled audit chain
    aud_ver = bridge.awdit_verify(home=tmp_path)
    assert aud_ver["verified"] is True and aud_ver["count"] >= 1
    aud_tail = bridge.awdit_tail(limit=10, home=tmp_path, server_url=offline)
    assert any(r.get("event") == "workstation.enrolled" for r in aud_tail["records"])

    # 2. Second run is strictly idempotent (same key & device_id, seal remains valid)
    en2 = bridge.workos_enroll_workstation(tenant_id="acme", org_name="Acme Corp", server_url=offline, home=tmp_path)
    assert en2["ok"] is True and en2["enrolled"] is True
    assert en2["org_pubkey"] == en1["org_pubkey"]
    assert en2["enrolled_device_id"] == en1["enrolled_device_id"]
    assert bridge.awseal_verify(workos_dir, expected_key=en2["workstation_pubkey"], home=tmp_path)["verified"] is True

    # 3. Live FAIRIES enrollment syncs signed bundle (policy, awiam snapshot, fga warrants, org_pubkey)
    live_home = tmp_path / "live_home"
    srv = _MockFairiesServer()
    try:
        en_live = bridge.workos_enroll_workstation(tenant_id="acme", org_name="Acme Corp", server_url=srv.url, home=live_home)
        assert en_live["ok"] is True
        assert en_live["mode"] == "fairies-live"
        assert en_live["org_pubkey"] == "ed25519:LIVE_ORG_PUBKEY_BASE64URL_DEMO"
        assert en_live["signature_alg"] == "Ed25519"
        principals = bridge.awiam_list_principals(home=live_home)
        assert any(p["id"] == "scim-alice" for p in principals["principals"])
        assert bridge.awbac_explain("scim-alice", "domains:write", "acme", home=live_home)["allowed"] is True
    finally:
        srv.close()


def test_workstation_enroll_graceful_without_aw_binaries_ci_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """CI runner simulation: ZERO aw* binaries installed anywhere -> must NEVER fail hard with 500."""
    monkeypatch.setattr(bridge, "_find_binary", lambda *_a, **_kw: "")
    en = bridge.workos_enroll_workstation(tenant_id="ci-org", org_name="CI Runner", server_url="http://127.0.0.1:1", home=tmp_path)
    assert en["ok"] is True
    assert en["enrolled"] is True
    assert en["mode"] == "local-sovereign"
    assert en["bricks_ready"] == 0
    for name in ("awseal", "awbac", "awiam", "awdit", "awshare", "awpermit"):
        assert en["bricks_initialized"][name]["available"] is False
    # Policy JSON, config.json, awshare/awpermit dirs, and 0600 SQLite DB still created cleanly
    assert (tmp_path / ".config" / "awnix" / "workos" / "awbac-policy.json").is_file()
    assert (tmp_path / ".config" / "awnix" / "workos" / "config.json").is_file()
    assert (tmp_path / ".local" / "share" / "awnix" / "awshare").is_dir()
    assert (tmp_path / ".local" / "share" / "awnix" / "awpermit").is_dir()
    # Radar policy also gracefully reports awwall available=False without crashing
    rad = bridge.workos_radar_get_policy("ci-org", home=tmp_path, server_url="http://127.0.0.1:1")
    assert rad["ok"] is True and rad["awwall"]["available"] is False


# ── 9. AuthKit (P1-1) & Radar (P1-2) Live Proxy + Local SQLite Fallback ──────

def test_authkit_and_radar_fairies_live_and_local_fallback(tmp_path: Path) -> None:
    # A. FAIRIES live proxy
    srv = _MockFairiesServer()
    try:
        st = bridge.workos_authkit_status("acme", home=tmp_path, server_url=srv.url)
        assert st["ok"] is True and st["mode"] == "fairies-live"
        assert st["webauthn"]["available"] is True and st["webauthn"]["passkeys_count"] == 1
        assert st["sessions_count"] == 2

        ses = bridge.workos_authkit_list_sessions("acme", home=tmp_path, server_url=srv.url)
        assert ses["ok"] is True and ses["mode"] == "fairies-live" and ses["count"] == 2
        rev = bridge.workos_authkit_revoke_session("9988776655443322", "acme", home=tmp_path, server_url=srv.url)
        assert rev["ok"] is True and rev["mode"] == "fairies-live" and rev["revoked"] is True
        assert bridge.workos_authkit_list_sessions("acme", home=tmp_path, server_url=srv.url)["count"] == 1

        inv = bridge.workos_authkit_create_invite("carol@acme.io", "operator", "acme", home=tmp_path, server_url=srv.url)
        assert inv["ok"] is True and inv["mode"] == "fairies-live" and inv["invite"]["role"] == "operator"
        invs = bridge.workos_authkit_list_invites("acme", home=tmp_path, server_url=srv.url)
        assert invs["count"] == 1
        inv_rev = bridge.workos_authkit_revoke_invite(inv["invite"]["id"], "acme", home=tmp_path, server_url=srv.url)
        assert inv_rev["ok"] is True and inv_rev["revoked"] is True

        mfa_upd = bridge.workos_authkit_set_mfa_policy("member", True, ["webauthn", "totp"], "acme", home=tmp_path, server_url=srv.url)
        assert mfa_upd["ok"] is True and mfa_upd["mode"] == "fairies-live" and mfa_upd["policy"]["required"] is True

        r_pol = bridge.workos_radar_get_policy("acme", home=tmp_path, server_url=srv.url)
        assert r_pol["ok"] is True and r_pol["mode"] == "fairies-live" and "awwall" in r_pol
        r_upd = bridge.workos_radar_update_policy({"brute_force_max_attempts": 4, "block_disposable_email": False}, "acme", home=tmp_path, server_url=srv.url)
        assert r_upd["ok"] is True and r_upd["mode"] == "fairies-live" and r_upd["policy"]["brute_force_max_attempts"] == 4
        assert r_upd["policy"]["block_disposable_email"] is False

        r_evs = bridge.workos_radar_list_events("acme", home=tmp_path, server_url=srv.url)
        assert r_evs["ok"] is True and r_evs["mode"] == "fairies-live" and r_evs["count"] == 1

        r_add = bridge.workos_radar_add_blocklist_entry("ip", "203.0.113.42", "credential_stuffing", "acme", home=tmp_path, server_url=srv.url)
        assert r_add["ok"] is True and r_add["mode"] == "fairies-live"
        r_bl = bridge.workos_radar_list_blocklist("acme", home=tmp_path, server_url=srv.url)
        assert r_bl["count"] == 1
        r_rm = bridge.workos_radar_remove_blocklist_entry(r_add["entry"]["id"], tenant_id="acme", home=tmp_path, server_url=srv.url)
        assert r_rm["ok"] is True and r_rm["mode"] == "fairies-live" and r_rm["removed"] is True
    finally:
        srv.close()

    # B. Local-sovereign SQLite fallback + fail-closed validation
    offline = "http://127.0.0.1:1"
    local_home = tmp_path / "offline_home"
    assert bridge.workos_authkit_create_invite("not-an-email", "member", "t2", home=local_home, server_url=offline)["ok"] is False
    assert bridge.workos_radar_add_blocklist_entry("ip", "not-an-ip", "", "t2", home=local_home, server_url=offline)["ok"] is False
    assert bridge.workos_radar_add_blocklist_entry("unknown_type", "x", "", "t2", home=local_home, server_url=offline)["ok"] is False

    inv_l = bridge.workos_authkit_create_invite("dave@local.test", "admin", "t2", home=local_home, server_url=offline)
    assert inv_l["ok"] is True and inv_l["mode"] == "local-sovereign"
    db_file = local_home / ".local" / "share" / "awnix" / "workos-local.db"
    assert stat.S_IMODE(os.stat(db_file).st_mode) == 0o600

    # Local awiam session surfaces in AuthKit sessions without leaking raw token, and revokes cleanly
    if shutil.which("awiam"):
        bridge.awiam_add_principal("dave", email="dave@local.test", home=local_home)
        tok_res = bridge.awiam_issue_token("dave", home=local_home)
        assert tok_res["ok"] is True
        raw_tok = tok_res["token"]
        ses_l = bridge.workos_authkit_list_sessions("t2", home=local_home, server_url=offline)
        assert ses_l["ok"] is True and ses_l["count"] >= 1
        assert raw_tok not in json.dumps(ses_l)  # Raw token NEVER leaked
        sid = ses_l["sessions"][0]["session_id"]
        rev_l = bridge.workos_authkit_revoke_session(sid, "t2", home=local_home, server_url=offline)
        assert rev_l["ok"] is True and rev_l["revoked"] is True
        assert bridge.workos_authkit_list_sessions("t2", home=local_home, server_url=offline)["count"] == 0


def test_remote_404_falls_back_to_local_revoke_and_remove(tmp_path: Path) -> None:
    """Create-local -> revoke/remove when remote server returns 404 (partial server or offline-created entry)."""
    offline = "http://127.0.0.1:1"
    tid = "t404"

    # 1. Create invite, local SQLite session, and Radar blocklist entry offline
    inv = bridge.workos_authkit_create_invite("local404@acme.test", "operator", tid, home=tmp_path, server_url=offline)
    assert inv["ok"] is True and inv["mode"] == "local-sovereign"
    inv_id = inv["invite"]["id"]

    blk = bridge.workos_radar_add_blocklist_entry("ip", "198.51.100.44", "offline_rule", tid, home=tmp_path, server_url=offline)
    assert blk["ok"] is True and blk["mode"] == "local-sovereign"
    blk_id = blk["entry"]["id"]

    conn = bridge._open_db(tmp_path)
    try:
        now = bridge._now_iso()
        conn.execute(
            "INSERT INTO authkit_sessions (id, tenant_id, subject, is_current, revoked, created_at, last_active, expires_at) "
            "VALUES (?, ?, ?, 0, 0, ?, ?, ?)",
            ("sess_local_404", tid, "alice", now, now, ""),
        )
        conn.commit()
    finally:
        conn.close()

    # 2. Spin up a partial FastAPI-like server returning generic 404 {"detail": "Not Found"} for all routes
    class _Partial404Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

        def _send_404(self) -> None:
            raw = json.dumps({"detail": "Not Found"}).encode("utf-8")
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            self._send_404()

        def do_DELETE(self) -> None:
            self._send_404()

    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    partial_srv = _Srv(("127.0.0.1", 0), _Partial404Handler)
    partial_url = f"http://127.0.0.1:{partial_srv.server_address[1]}"
    th = threading.Thread(target=partial_srv.serve_forever, daemon=True)
    th.start()
    try:
        # All 3 local entries MUST revoke/remove cleanly even though remote answered 404
        r_inv = bridge.workos_authkit_revoke_invite(inv_id, tid, home=tmp_path, server_url=partial_url)
        assert r_inv["ok"] is True and r_inv["mode"] == "local-sovereign" and r_inv["revoked"] is True

        r_ses = bridge.workos_authkit_revoke_session("sess_local_404", tid, home=tmp_path, server_url=partial_url)
        assert r_ses["ok"] is True and r_ses["mode"] == "local-sovereign" and r_ses["revoked"] is True

        r_blk = bridge.workos_radar_remove_blocklist_entry(blk_id, tenant_id=tid, home=tmp_path, server_url=partial_url)
        assert r_blk["ok"] is True and r_blk["mode"] == "local-sovereign" and r_blk["removed"] is True

        # Absent locally + generic route 404 {"detail": "Not Found"} -> *_not_found with mode == local-sovereign
        miss_inv = bridge.workos_authkit_revoke_invite("inv_missing_999", tid, home=tmp_path, server_url=partial_url)
        assert miss_inv["ok"] is False and miss_inv["mode"] == "local-sovereign" and miss_inv["error"] == "invite_not_found"

        miss_ses = bridge.workos_authkit_revoke_session("sess_missing_999", tid, home=tmp_path, server_url=partial_url)
        assert miss_ses["ok"] is False and miss_ses["mode"] == "local-sovereign" and miss_ses["error"] == "session_not_found"

        miss_blk = bridge.workos_radar_remove_blocklist_entry("blk_missing_999", tenant_id=tid, home=tmp_path, server_url=partial_url)
        assert miss_blk["ok"] is False and miss_blk["mode"] == "local-sovereign" and miss_blk["error"] == "blocklist_entry_not_found"
    finally:
        partial_srv.shutdown()
        partial_srv.server_close()

    # 3. Resource-specific 404 from live FAIRIES when absent locally still reports fairies-live *_not_found
    live_srv = _MockFairiesServer()
    try:
        miss_live = bridge.workos_authkit_revoke_invite("inv_nonexistent_live", tid, home=tmp_path, server_url=live_srv.url)
        assert miss_live["ok"] is False and miss_live["mode"] == "fairies-live" and miss_live["error"] == "invite_not_found"
    finally:
        live_srv.close()


# ── 10. G19: Strict numeric, finite float, bool & UTF-8 input validation ─────

def test_g19_workos_bridge_direct_strict_validation_never_raises(tmp_path: Path) -> None:
    offline = "http://127.0.0.1:1"

    # 1. workos_radar_update_policy rejects Infinity, -Infinity, NaN, bool, non-int float, strings, out-of-range
    for bad_att in (float("inf"), float("-inf"), float("nan"), True, False, 1.5, "abc", "", 0, 1001):
        res = bridge.workos_radar_update_policy({"brute_force_max_attempts": bad_att}, "t_g19", home=tmp_path, server_url=offline)
        assert res["ok"] is False and "invalid" in res.get("error", ""), (bad_att, res)
    for bad_win in (float("inf"), float("nan"), True, 1.5, "abc", 5, 90000):
        res = bridge.workos_radar_update_policy({"brute_force_window_s": bad_win}, "t_g19", home=tmp_path, server_url=offline)
        assert res["ok"] is False and "invalid" in res.get("error", ""), (bad_win, res)
    for bad_bool in ("false", "true", 1, 0, "yes"):
        res = bridge.workos_radar_update_policy({"bot_protection_enabled": bad_bool}, "t_g19", home=tmp_path, server_url=offline)
        assert res["ok"] is False and "invalid" in res.get("error", ""), (bad_bool, res)

    # 2. workos_radar_record_event rejects NaN / Infinity / -Infinity / bool / non-numeric strings
    for bad_score in ("NaN", float("nan"), float("inf"), float("-inf"), "Infinity", True, False, "abc", ""):
        res = bridge.workos_radar_record_event(
            {"event_type": "login.failed", "risk_score": bad_score},
            "t_g19",
            home=tmp_path,
            server_url=offline,
        )
        assert res["ok"] is False and "risk_score" in res.get("error", ""), (bad_score, res)
    ok_ev = bridge.workos_radar_record_event(
        {"event_type": "login.failed", "risk_score": 42.5},
        "t_g19",
        home=tmp_path,
        server_url=offline,
    )
    assert ok_ev["ok"] is True and ok_ev["event"]["risk_score"] == 42.5

    # 3. workos_radar_list_events rejects non-finite/non-int/bool/out-of-range limit without raising
    for bad_lim in ("abc", float("inf"), float("nan"), True, 1.5, 0, 501, ""):
        res = bridge.workos_radar_list_events("t_g19", limit=bad_lim, home=tmp_path, server_url=offline)  # type: ignore[arg-type]
        assert res["ok"] is False and "invalid" in res.get("error", ""), (bad_lim, res)

    # 4. workos_authkit_set_mfa_policy rejects non-bool required & bad grace_period_days without raising
    for bad_req in ("false", "true", 1, 0, None):
        res = bridge.workos_authkit_set_mfa_policy("member", bad_req, tenant_id="t_g19", home=tmp_path, server_url=offline)  # type: ignore[arg-type]
        assert res["ok"] is False and "required" in res.get("error", ""), (bad_req, res)
    for bad_grace in (float("inf"), float("-inf"), float("nan"), "abc", True, 1.5, -1, 366, ""):
        res = bridge.workos_authkit_set_mfa_policy("member", False, grace_period_days=bad_grace, tenant_id="t_g19", home=tmp_path, server_url=offline)  # type: ignore[arg-type]
        assert res["ok"] is False and "invalid" in res.get("error", ""), (bad_grace, res)

    # 5. workos_authkit_create_invite rejects bad expires_hours without raising
    for bad_exp in (float("inf"), float("nan"), "abc", True, 1.5, 0, 9000, ""):
        res = bridge.workos_authkit_create_invite("a@b.com", expires_hours=bad_exp, tenant_id="t_g19", home=tmp_path, server_url=offline)  # type: ignore[arg-type]
        assert res["ok"] is False and "invalid" in res.get("error", ""), (bad_exp, res)

    # 6. workos_generate_portal_link & awdit_tail & ship_awdit_to_fairies never raise on bad numeric fields
    assert bridge.workos_generate_portal_link("sso", "t_g19", ttl_seconds=float("inf"), home=tmp_path, server_url=offline)["ok"] is False  # type: ignore[arg-type]
    assert bridge.awdit_tail(limit="abc", home=tmp_path, server_url=offline)["ok"] is False  # type: ignore[arg-type]
    assert bridge.ship_awdit_to_fairies(limit=True, home=tmp_path, server_url=offline)["ok"] is False  # type: ignore[arg-type]


def test_g19_uprize_desktop_http_workos_strict_validation_and_utf8(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWNIX_WORKOS_HOME", str(tmp_path))
    monkeypatch.setenv("AWNIX_WORKOS_SERVER_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AWNIX_SECRETS_URL", "http://127.0.0.1:1")
    mod = _load_uprize_desktop()
    srv = mod.UprizeLocalWebServer(web_dir=None, port=0)
    base = srv.start().rstrip("/")

    def _raw_post(path: str, raw_body: bytes) -> Tuple[int, Dict[str, Any]]:
        req = urllib.request.Request(
            f"{base}{path}",
            data=raw_body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return int(resp.status), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return int(exc.code), json.loads(exc.read().decode("utf-8") or "{}")

    try:
        # 1. POST /api/workos/radar/policy -> 400 on Infinity, NaN, bool, 1.5, "abc", non-bool flag
        for raw_p in (
            b'{"brute_force_max_attempts": Infinity}',
            b'{"brute_force_max_attempts": -Infinity}',
            b'{"brute_force_max_attempts": NaN}',
            b'{"brute_force_max_attempts": true}',
            b'{"brute_force_max_attempts": 1.5}',
            b'{"brute_force_max_attempts": "abc"}',
            b'{"brute_force_window_s": Infinity}',
            b'{"bot_protection_enabled": "false"}',
        ):
            code, doc = _raw_post("/api/workos/radar/policy", raw_p)
            assert code == 400 and doc.get("ok") is False, (raw_p, code, doc)

        # 2. POST /api/workos/radar/events -> 400 on "NaN", NaN, Infinity, -Infinity, bool, "abc"
        for raw_e in (
            b'{"event_type":"login.failed","risk_score":"NaN"}',
            b'{"event_type":"login.failed","risk_score":NaN}',
            b'{"event_type":"login.failed","risk_score":Infinity}',
            b'{"event_type":"login.failed","risk_score":-Infinity}',
            b'{"event_type":"login.failed","risk_score":true}',
            b'{"event_type":"login.failed","risk_score":"abc"}',
        ):
            code, doc = _raw_post("/api/workos/radar/events", raw_e)
            assert code == 400 and doc.get("ok") is False, (raw_e, code, doc)

        # 3. POST /api/workos/authkit/mfa-policy -> 400 on required:"false", non-bool, bad grace_period_days
        for raw_m in (
            b'{"role":"member","required":"false"}',
            b'{"role":"member","required":1}',
            b'{"role":"member","required":true,"grace_period_days":Infinity}',
            b'{"role":"member","required":true,"grace_period_days":"abc"}',
            b'{"role":"member","required":true,"grace_period_days":1.5}',
        ):
            code, doc = _raw_post("/api/workos/authkit/mfa-policy", raw_m)
            assert code == 400 and doc.get("ok") is False, (raw_m, code, doc)

        # 4. POST /api/workos/authkit/invites & GET /api/workos/radar/events bad params -> 400
        for raw_i in (
            b'{"email":"a@b.com","expires_hours":Infinity}',
            b'{"email":"a@b.com","expires_hours":1.5}',
            b'{"email":"a@b.com","expires_hours":true}',
        ):
            code, doc = _raw_post("/api/workos/authkit/invites", raw_i)
            assert code == 400 and doc.get("ok") is False, (raw_i, code, doc)

        code_g, doc_g = _http_req("GET", f"{base}/api/workos/radar/events?limit=abc")
        assert code_g == 400 and doc_g.get("ok") is False

        # 5. Invalid UTF-8 bytes in POST body -> HTTP 400 Invalid UTF-8
        code_u, doc_u = _raw_post("/api/workos/radar/blocklist", b'\xff\xfe{"entry_type":"ip","value":"1.2.3.4"}')
        assert code_u == 400 and doc_u.get("ok") is False and "UTF-8" in doc_u.get("error", "")
    finally:
        srv.stop()


def test_awdit_verify_distinguishes_rc1_error_from_tampered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """rc == 1 without valid JSON verdict output must report status='error', not 'tampered'."""
    log = tmp_path / "awdit" / "workos.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('{"event":"boot"}\n', encoding="utf-8")

    monkeypatch.setattr(bridge, "_find_binary", lambda name, _h=None: "/usr/bin/awdit" if name == "awdit" else "")

    # 1. rc == 1 crash (ModuleNotFoundError) with empty stdout -> status == "error", ok is False
    monkeypatch.setattr(
        bridge,
        "_run_cli",
        lambda _argv, timeout=4.0: {
            "returncode": 1,
            "stdout": "",
            "stderr": "Traceback (most recent call last):\nModuleNotFoundError: No module named 'awdit'",
            "error": "",
        },
    )
    err_res = bridge.awdit_verify(home=tmp_path, log_path=log)
    assert err_res["ok"] is False
    assert err_res["verified"] is False
    assert err_res["status"] == "error"
    assert err_res["exit_code"] == 1
    assert "ModuleNotFoundError" in err_res["detail"]
    assert "ModuleNotFoundError" in err_res["error"]

    # 2. rc == 1 with non-JSON stdout or empty JSON dict -> status == "error"
    for bad_stdout in ("not json at all", "{}"):
        monkeypatch.setattr(
            bridge,
            "_run_cli",
            lambda _argv, timeout=4.0, _out=bad_stdout: {
                "returncode": 1,
                "stdout": _out,
                "stderr": "unexpected failure",
                "error": "",
            },
        )
        bad_res = bridge.awdit_verify(home=tmp_path, log_path=log)
        assert bad_res["ok"] is False
        assert bad_res["verified"] is False
        assert bad_res["status"] == "error"

    # 3. rc == 1 with valid JSON tamper verdict payload -> status == "tampered", ok is True
    monkeypatch.setattr(
        bridge,
        "_run_cli",
        lambda _argv, timeout=4.0: {
            "returncode": 1,
            "stdout": json.dumps({
                "ok": False,
                "count": 3,
                "head": "deadbeef",
                "anchored": False,
                "problems": ["line 2 hash mismatch"],
            }),
            "stderr": "",
            "error": "",
        },
    )
    tamper_res = bridge.awdit_verify(home=tmp_path, log_path=log)
    assert tamper_res["ok"] is True
    assert tamper_res["verified"] is False
    assert tamper_res["status"] == "tampered"
    assert tamper_res["exit_code"] == 1
    assert tamper_res["count"] == 3
    assert tamper_res["problems"] == ["line 2 hash mismatch"]

