#!/usr/bin/env python3
"""awnix_enterprise_stack — sovereign ZeroAuthy (:8443) + SalesCompel (:8080) + openAW workspace engine.

Stdlib-only. Shared by the Hearth (:47942), UprizeOS (:47940) and A2UI (:9454) loopback bridges.

  get_enterprise_status(zeroauthy_url=None, salescompel_url=None, home=None)
  provision_enterprise_demo_configs(org="acme", home=None, dry_run=False)
  salescompel_list_deals(stage=None, home=None, base_url=None)
  salescompel_create_deal(deal, home=None, base_url=None)
  salescompel_update_deal(deal_id, patch, home=None, base_url=None)
  salescompel_list_accounts(home=None, base_url=None)
  salescompel_import_salesforce(records, home=None, base_url=None)
  salescompel_seed_demo(org="acme", home=None)
  get_beadspace_enterprise_graph(home=None)

Modes (decided per call, never mixed inside one operation):
  live-salescompel        SalesCompel answers GET /healthz with HTTP 200 -> REST at /api/v1/{deals,accounts,
                          import/salesforce}. NOTE: that REST shape is an assumed v1 contract; no SalesCompel
                          source or API spec ships with this repo.
  local-sovereign-ledger  otherwise -> SQLite ledger at ~/.local/share/awnix/salescompel-local.db (0600).

Nothing is fabricated: probes report exactly what answered, the ledger starts empty (demo rows only via
an explicit salescompel_seed_demo / import), and provisioning stages configs + user units without pulling
images or starting anything. Every public function returns a dict with "ok" and never raises.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_ZEROAUTHY_URL = "https://127.0.0.1:8443"
DEFAULT_SALESCOMPEL_URL = "http://127.0.0.1:8080"
DEFAULT_NEXUS_URL = "http://127.0.0.1:8225"
DEFAULT_AITHERONE_URL = "http://127.0.0.1:8224"
DEFAULT_ARTCRAFT_URL = "http://127.0.0.1:12345"
DEFAULT_OBSCURA_URL = "http://127.0.0.1:3000"
DEFAULT_AITHERMAIL_URL = "http://127.0.0.1:8205"
DEFAULT_AWDIVE_URL = "http://127.0.0.1:9452"
DEFAULT_AWDESK_URL = "http://127.0.0.1:47931"
DEFAULT_AWSH_AGENT_URL = "http://127.0.0.1:10001"
MAIL_CONFIRM_TTL_S = 300.0
_MAIL_TOKENS: Dict[str, Dict[str, Any]] = {}
_MAIL_LOCK = threading.Lock()
_PROTON_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_PROTON_LOCK = threading.Lock()
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
PROTON_ALLOWED_SETTINGS: Dict[str, str] = {
    "lumo_enabled": "bool",
    "lumo_default_model": "str",
    "rke004_enabled": "bool",
    "sk004_enabled": "bool",
    "escrow_dir": "path",
    "pat_rotation_days": "int",
}
_SECRET_VALUE_PATTERNS = (
    re.compile(r"(?i)\b(sk-[a-z0-9_-]{12,}|ghp_[a-z0-9]{12,}|glpat-[a-z0-9_-]{12,}|akia[0-9a-z]{16}|xox[bap]-[a-z0-9-]{10,})"),
    re.compile(r"(?i)(pass://|-----begin\s+[a-z ]*private\s+key|bearer\s+\S{8,}|password\s*=|token\s*=|secret\s*=|api_key\s*=)"),
    re.compile(r"^[A-Fa-f0-9]{32,}$"),
    re.compile(r"^[A-Za-z0-9+/=_-]{40,}$"),
)
PROBE_TIMEOUT_S = 0.8
REST_TIMEOUT_S = 6.0
STATUS_TTL_S = 3.0
MAX_IMPORT_ROWS = 5000
MAX_NEXUS_SYNC_PER_CALL = 200

STAGES = ("prospecting", "qualification", "proposal", "negotiation", "closed_won", "closed_lost")
OPEN_STAGES = ("prospecting", "qualification", "proposal", "negotiation")
STAGE_PROBABILITY = {"prospecting": 10, "qualification": 25, "proposal": 50, "negotiation": 75, "closed_won": 100, "closed_lost": 0}
STAGE_TO_BEAD_STATUS = {
    "prospecting": "open",
    "qualification": "open",
    "proposal": "in_progress",
    "negotiation": "in_progress",
    "closed_won": "done",
    "closed_lost": "closed",
}
# Salesforce default Opportunity stages + common synonyms -> our six stages
STAGE_ALIASES = {
    "prospecting": "prospecting", "prospect": "prospecting", "lead": "prospecting", "new": "prospecting",
    "qualification": "qualification", "qualify": "qualification", "qualified": "qualification",
    "needs analysis": "qualification", "value proposition": "qualification",
    "id. decision makers": "qualification", "id decision makers": "qualification",
    "perception analysis": "qualification", "discovery": "qualification",
    "proposal": "proposal", "proposal/price quote": "proposal", "quote": "proposal", "proposal sent": "proposal",
    "negotiation": "negotiation", "negotiation/review": "negotiation", "review": "negotiation", "contract": "negotiation",
    "closed_won": "closed_won", "closed won": "closed_won", "won": "closed_won",
    "closed_lost": "closed_lost", "closed lost": "closed_lost", "lost": "closed_lost",
}
ORG_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_LEDGER_LOCK = threading.RLock()
_STATUS_CACHE: Dict[Tuple[str, str, str], Tuple[float, Dict[str, Any]]] = {}
_STATUS_LOCK = threading.Lock()


# ── paths & config ───────────────────────────────────────────────────────────

def _home(home: Optional[Any]) -> Path:
    return Path(home).expanduser() if home else Path.home()


def _enterprise_root(home_dir: Path) -> Path:
    return home_dir / ".config" / "awnix" / "enterprise"


def _ledger_path(home_dir: Path) -> Path:
    return home_dir / ".local" / "share" / "awnix" / "salescompel-local.db"


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                return doc
    except Exception:
        pass
    return {}


def _enterprise_cfg(home_dir: Path) -> Dict[str, Any]:
    return _read_json(_enterprise_root(home_dir) / "enterprise.json")


def _clean_url(raw: Any) -> str:
    val = str(raw or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(val)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    return val


def _resolve_urls(zeroauthy_url: Optional[str], salescompel_url: Optional[str], home_dir: Path) -> Tuple[str, str]:
    cfg = _enterprise_cfg(home_dir)
    za = (
        _clean_url(zeroauthy_url)
        or _clean_url(os.environ.get("AWNIX_ZEROAUTHY_URL"))
        or _clean_url(cfg.get("zeroauthy_url"))
        or DEFAULT_ZEROAUTHY_URL
    )
    sc = (
        _clean_url(salescompel_url)
        or _clean_url(os.environ.get("AWNIX_SALESCOMPEL_URL"))
        or _clean_url(cfg.get("salescompel_url"))
        or DEFAULT_SALESCOMPEL_URL
    )
    return za, sc


def _org(home_dir: Path, org: Optional[str] = None) -> str:
    cand = str(org or _enterprise_cfg(home_dir).get("org") or "acme").strip().lower()
    return cand if ORG_RE.match(cand) else "acme"


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _is_loopback(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ── HTTP ─────────────────────────────────────────────────────────────────────

def _ssl_context(url: str, home_dir: Path) -> Tuple[Optional[ssl.SSLContext], bool]:
    """(context, verified). Loopback appliances use our provisioned cert when present."""
    if not url.lower().startswith("https://"):
        return None, True
    if _is_loopback(url):
        root = _enterprise_root(home_dir)
        certs = sorted(root.glob("*/tls/zeroauthy.crt")) if root.is_dir() else []
        if certs:
            try:
                ctx = ssl.create_default_context(cafile=str(certs[0]))
                return ctx, True
            except Exception:
                pass
        # Self-signed local appliance without a staged cert: loopback only, reported as unverified.
        return ssl._create_unverified_context(), False
    return ssl.create_default_context(), True


def _http(
    method: str,
    url: str,
    home_dir: Path,
    *,
    payload: Optional[Any] = None,
    timeout: float = PROBE_TIMEOUT_S,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Returns {status, body, error, tls_verified}; status None when nothing answered."""
    req_headers = {"Accept": "application/json", "User-Agent": "awnix-enterprise-stack/1"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    ctx, verified = _ssl_context(url, home_dir)
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read(2_000_000).decode("utf-8", errors="replace")
            status = int(resp.status)
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read(200_000).decode("utf-8", errors="replace")
        except Exception:
            pass
        status = int(exc.code)
    except Exception as exc:
        return {"status": None, "body": None, "error": str(getattr(exc, "reason", exc))[:200], "tls_verified": verified}
    body: Any = None
    if raw.strip():
        try:
            body = json.loads(raw)
        except Exception:
            body = raw[:500]
    return {"status": status, "body": body, "error": "" if 200 <= status < 300 else f"HTTP {status}", "tls_verified": verified}


# ── status ───────────────────────────────────────────────────────────────────

def _session(home_dir: Path) -> Dict[str, Any]:
    doc = _read_json(_enterprise_root(home_dir) / "zeroauthy-session.json")
    out = {"active": False, "sub": "", "email": "", "expires_at": "", "issuer": ""}
    if not doc:
        return out
    exp = doc.get("expires_at")
    exp_epoch = 0.0
    if isinstance(exp, (int, float)):
        exp_epoch = float(exp)
    elif isinstance(exp, str) and exp.strip():
        try:
            exp_epoch = time.mktime(time.strptime(exp.strip().replace("Z", ""), "%Y-%m-%dT%H:%M:%S")) - time.timezone
        except Exception:
            exp_epoch = 0.0
    sub = str(doc.get("sub") or "").strip()
    out.update({
        "sub": sub,
        "email": str(doc.get("email") or ""),
        "expires_at": exp if isinstance(exp, str) else (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(exp_epoch)) if exp_epoch else ""),
        "issuer": str(doc.get("issuer") or ""),
        "active": bool(sub) and exp_epoch > time.time(),
    })
    return out


def _bearer(home_dir: Path) -> Dict[str, str]:
    doc = _read_json(_enterprise_root(home_dir) / "zeroauthy-session.json")
    tok = str(doc.get("access_token") or "").strip()
    if tok and _session(home_dir)["active"]:
        return {"Authorization": f"Bearer {tok}"}
    return {}


def _ledger_stats(home_dir: Path) -> Dict[str, Any]:
    path = _ledger_path(home_dir)
    out = {"path": str(path), "exists": path.is_file(), "deals": 0, "accounts": 0, "pipeline_total": 0.0, "won_total": 0.0, "currency": "USD"}
    if not path.is_file():
        return out
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2.0)
        try:
            out["deals"] = int(conn.execute("SELECT COUNT(*) FROM deals").fetchone()[0])
            out["accounts"] = int(conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0])
            q = ",".join("?" for _ in OPEN_STAGES)
            out["pipeline_total"] = float(conn.execute(f"SELECT COALESCE(SUM(amount),0) FROM deals WHERE stage IN ({q})", OPEN_STAGES).fetchone()[0])
            out["won_total"] = float(conn.execute("SELECT COALESCE(SUM(amount),0) FROM deals WHERE stage='closed_won'").fetchone()[0])
        finally:
            conn.close()
    except Exception as exc:
        out["error"] = str(exc)[:160]
    return out


def get_enterprise_status(zeroauthy_url: Optional[str] = None, salescompel_url: Optional[str] = None, home: Optional[Any] = None) -> Dict[str, Any]:
    """Live, non-blocking ZeroAuthy + SalesCompel probe (parallel, ~0.8s worst case, 3s TTL cache)."""
    home_dir = _home(home)
    za, sc = _resolve_urls(zeroauthy_url, salescompel_url, home_dir)
    key = (str(home_dir), za, sc)
    now = time.monotonic()
    with _STATUS_LOCK:
        hit = _STATUS_CACHE.get(key)
        if hit and (now - hit[0]) < STATUS_TTL_S:
            return json.loads(json.dumps(hit[1]))
    t0 = time.monotonic()
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_disc = pool.submit(_http, "GET", f"{za}/.well-known/openid-configuration", home_dir)
            f_zh = pool.submit(_http, "GET", f"{za}/healthz", home_dir)
            f_sh = pool.submit(_http, "GET", f"{sc}/healthz", home_dir)
            disc, zh, sh = f_disc.result(), f_zh.result(), f_sh.result()
    except Exception as exc:
        return {"ok": False, "error": f"probe failed: {exc}", "mode": "local-sovereign-ledger"}

    disc_doc = disc["body"] if isinstance(disc.get("body"), dict) else {}
    oidc_ok = disc["status"] == 200 and bool(disc_doc.get("issuer")) and bool(disc_doc.get("authorization_endpoint"))
    zeroauthy = {
        "url": za,
        "reachable": disc["status"] is not None or zh["status"] is not None,
        "healthz_ok": zh["status"] == 200,
        "oidc_discovery_ok": oidc_ok,
        "issuer": str(disc_doc.get("issuer") or "") if oidc_ok else "",
        "authorization_endpoint": str(disc_doc.get("authorization_endpoint") or "") if oidc_ok else "",
        "token_endpoint": str(disc_doc.get("token_endpoint") or "") if oidc_ok else "",
        "jwks_uri": str(disc_doc.get("jwks_uri") or "") if oidc_ok else "",
        "tls_verified": bool(disc.get("tls_verified")),
        "error": "" if (oidc_ok or zh["status"] == 200) else (disc.get("error") or zh.get("error") or "unreachable"),
    }
    salescompel = {
        "url": sc,
        "reachable": sh["status"] is not None,
        "healthz_ok": sh["status"] == 200,
        "http_status": sh["status"],
        "api_contract": "assumed-v1 (/api/v1)",
        "error": "" if sh["status"] == 200 else (sh.get("error") or "unreachable"),
    }
    org = _org(home_dir)
    status = {
        "ok": True,
        "mode": "live-salescompel" if salescompel["healthz_ok"] else "local-sovereign-ledger",
        "zeroauthy": zeroauthy,
        "salescompel": salescompel,
        "session": _session(home_dir),
        "ledger": _ledger_stats(home_dir),
        "provisioned": {
            "org": org,
            "config_dir": str(_enterprise_root(home_dir) / org),
            "exists": (_enterprise_root(home_dir) / org / "zeroauthy.env").is_file(),
        },
        "checked_at": _now_iso(),
        "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
    }
    with _STATUS_LOCK:
        _STATUS_CACHE[key] = (time.monotonic(), status)
    return json.loads(json.dumps(status))


def _salescompel_live(home_dir: Path, base_url: Optional[str]) -> Tuple[bool, str]:
    st = get_enterprise_status(salescompel_url=base_url, home=home_dir)
    sc = st.get("salescompel") or {}
    return bool(sc.get("healthz_ok")), str(sc.get("url") or DEFAULT_SALESCOMPEL_URL)


# ── provisioning ─────────────────────────────────────────────────────────────

def _write_secret(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(content)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _unit_text(name: str, desc: str, org: str, env_file: str, image_var: str, container: str, publish: str, extra_mounts: str) -> str:
    base = f"%h/.config/awnix/enterprise/{org}"
    return f"""[Unit]
Description={desc} (local sovereign appliance, org={org})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
EnvironmentFile={base}/{env_file}
# Never pulls: the image must already be loaded locally (podman load / podman build).
ExecCondition=/bin/sh -c 'command -v podman >/dev/null 2>&1 && podman image exists "${image_var}"'
ExecStart=/bin/sh -c 'exec podman run --rm --pull=never --name {container} --env-file {base}/{env_file}{extra_mounts} -p {publish} "${image_var}"'
ExecStop=/bin/sh -c 'podman stop -t 10 {container} >/dev/null 2>&1 || true'
Restart=on-failure
RestartSec=5
MemoryMax=768M

[Install]
WantedBy=default.target
"""


def provision_enterprise_demo_configs(org: str = "acme", home: Optional[Any] = None, dry_run: bool = False) -> Dict[str, Any]:
    """Stage ZeroAuthy + SalesCompel configs: TLS cert/key, 0600 master key, 3-principal Postgres DSNs,
    and user units (written, NOT enabled or started; images are never downloaded). Never returns secrets."""
    o = str(org or "acme").strip().lower()
    if not ORG_RE.match(o):
        return {"ok": False, "org": o, "error": "invalid_org (lowercase letters, digits, '-', 2-31 chars)"}
    home_dir = _home(home)
    root = _enterprise_root(home_dir)
    cdir = root / o
    tls_dir = cdir / "tls"
    unit_dir = home_dir / ".config" / "systemd" / "user"
    db = o.replace("-", "_")
    secret_bundle = [cdir / "postgres-init.sql", cdir / "zeroauthy.env", cdir / "salescompel.env"]
    files: List[Dict[str, Any]] = []
    present = [p.is_file() for p in secret_bundle]
    if any(present) and not all(present):
        return {
            "ok": False, "org": o, "config_dir": str(cdir), "dry_run": bool(dry_run),
            "error": "partial_provision: some secret files exist and others do not; refusing to regenerate DSN passwords",
            "present": [str(p) for p, ok in zip(secret_bundle, present) if ok],
        }
    bundle_exists = all(present)
    plan_status = "planned" if dry_run else "created"

    # 1. TLS cert/key for the local issuer (EC P-256, SAN localhost + 127.0.0.1)
    crt, key = tls_dir / "zeroauthy.crt", tls_dir / "zeroauthy.key"
    if crt.is_file() and key.is_file():
        files += [{"path": str(crt), "kind": "tls_cert", "status": "exists", "mode": "0644"},
                  {"path": str(key), "kind": "tls_key", "status": "exists", "mode": "0600"}]
    elif not shutil.which("openssl"):
        files += [{"path": str(crt), "kind": "tls_cert", "status": "skipped_no_openssl", "mode": "0644"},
                  {"path": str(key), "kind": "tls_key", "status": "skipped_no_openssl", "mode": "0600"}]
    elif dry_run:
        files += [{"path": str(crt), "kind": "tls_cert", "status": "planned", "mode": "0644"},
                  {"path": str(key), "kind": "tls_key", "status": "planned", "mode": "0600"}]
    else:
        tls_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(cdir, 0o700)
        r = subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
             "-days", "825", "-subj", f"/CN=zeroauthy.{o}.local", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1",
             "-keyout", str(key), "-out", str(crt)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if r.returncode != 0 or not crt.is_file() or not key.is_file():
            return {"ok": False, "org": o, "config_dir": str(cdir), "error": f"openssl failed: {(r.stderr or '')[-200:]}"}
        os.chmod(key, 0o600)
        os.chmod(crt, 0o644)
        files += [{"path": str(crt), "kind": "tls_cert", "status": "created", "mode": "0644"},
                  {"path": str(key), "kind": "tls_key", "status": "created", "mode": "0600"}]

    # 2. Master key (32 random bytes, base64)
    mkey = cdir / "master.key"
    if mkey.is_file():
        files.append({"path": str(mkey), "kind": "master_key", "status": "exists", "mode": "0600"})
    else:
        if not dry_run:
            _write_secret(mkey, base64.b64encode(secrets.token_bytes(32)).decode("ascii") + "\n")
        files.append({"path": str(mkey), "kind": "master_key", "status": plan_status, "mode": "0600"})

    # 3. Three-principal Postgres DSNs + env files + role/database init SQL (generated together)
    if bundle_exists:
        for p, kind in zip(secret_bundle, ("postgres_init_sql", "zeroauthy_env", "salescompel_env")):
            files.append({"path": str(p), "kind": kind, "status": "exists", "mode": "0600"})
    else:
        if not dry_run:
            pw = {r: secrets.token_urlsafe(24) for r in ("migrator", "app", "auth")}
            pg = os.environ.get("AWNIX_ENTERPRISE_PG", "127.0.0.1:5432")

            def dsn(role: str, dbname: str) -> str:
                return f"postgres://{db}_{role}:{pw[role]}@{pg}/{dbname}?sslmode=disable"

            sql = (
                f"-- Generated by awnix_enterprise_stack for org '{o}'. Run once: psql -v ON_ERROR_STOP=1 -f postgres-init.sql\n"
                f"CREATE ROLE {db}_migrator LOGIN PASSWORD '{pw['migrator']}';\n"
                f"CREATE ROLE {db}_app LOGIN PASSWORD '{pw['app']}';\n"
                f"CREATE ROLE {db}_auth LOGIN PASSWORD '{pw['auth']}';\n"
                f"CREATE DATABASE {db}_salescompel OWNER {db}_migrator;\n"
                f"CREATE DATABASE {db}_zeroauthy OWNER {db}_migrator;\n"
                f"GRANT CONNECT ON DATABASE {db}_salescompel TO {db}_app;\n"
                f"GRANT CONNECT ON DATABASE {db}_zeroauthy TO {db}_auth;\n"
                f"\\connect {db}_salescompel\n"
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {db}_migrator GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {db}_app;\n"
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {db}_migrator GRANT USAGE, SELECT ON SEQUENCES TO {db}_app;\n"
                f"\\connect {db}_zeroauthy\n"
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {db}_migrator GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {db}_auth;\n"
                f"ALTER DEFAULT PRIVILEGES FOR ROLE {db}_migrator GRANT USAGE, SELECT ON SEQUENCES TO {db}_auth;\n"
            )
            za_env = (
                "# ZeroAuthy local sovereign OIDC provider (0600; container-internal paths)\n"
                "ZEROAUTHY_IMAGE=localhost/zeroauthy:latest\n"
                "ZEROAUTHY_LISTEN=0.0.0.0:8443\n"
                "ZEROAUTHY_ISSUER=https://127.0.0.1:8443\n"
                "ZEROAUTHY_TLS_CERT=/run/zeroauthy/tls/zeroauthy.crt\n"
                "ZEROAUTHY_TLS_KEY=/run/zeroauthy/tls/zeroauthy.key\n"
                "ZEROAUTHY_MASTER_KEY_FILE=/run/zeroauthy/master.key\n"
                f"MIGRATION_DATABASE_URL={dsn('migrator', db + '_zeroauthy')}\n"
                f"AUTH_DATABASE_URL={dsn('auth', db + '_zeroauthy')}\n"
            )
            sc_env = (
                "# SalesCompel local CRM (0600)\n"
                "SALESCOMPEL_IMAGE=localhost/salescompel:latest\n"
                "SALESCOMPEL_LISTEN=0.0.0.0:8080\n"
                "OIDC_ISSUER=https://127.0.0.1:8443\n"
                f"OIDC_CLIENT_ID=salescompel-{o}\n"
                f"MIGRATION_DATABASE_URL={dsn('migrator', db + '_salescompel')}\n"
                f"DATABASE_URL={dsn('app', db + '_salescompel')}\n"
                f"AUTH_DATABASE_URL={dsn('auth', db + '_zeroauthy')}\n"
            )
            _write_secret(secret_bundle[0], sql)
            _write_secret(secret_bundle[1], za_env)
            _write_secret(secret_bundle[2], sc_env)
        for p, kind in zip(secret_bundle, ("postgres_init_sql", "zeroauthy_env", "salescompel_env")):
            files.append({"path": str(p), "kind": kind, "status": plan_status, "mode": "0600"})

    # 4. Non-secret pointer config
    ecfg = root / "enterprise.json"
    if ecfg.is_file():
        files.append({"path": str(ecfg), "kind": "enterprise_config", "status": "exists", "mode": "0644"})
    else:
        if not dry_run:
            root.mkdir(parents=True, exist_ok=True)
            ecfg.write_text(json.dumps({
                "schema": 1, "org": o, "zeroauthy_url": DEFAULT_ZEROAUTHY_URL,
                "salescompel_url": DEFAULT_SALESCOMPEL_URL, "provisioned_at": _now_iso(),
            }, indent=2) + "\n", encoding="utf-8")
        files.append({"path": str(ecfg), "kind": "enterprise_config", "status": plan_status, "mode": "0644"})

    # 5. User units (staged only)
    units = []
    unit_specs = [
        ("aither-zeroauthy.service", _unit_text(
            "aither-zeroauthy", "ZeroAuthy OIDC", o, "zeroauthy.env", "ZEROAUTHY_IMAGE", "aither-zeroauthy",
            "127.0.0.1:8443:8443",
            f" -v %h/.config/awnix/enterprise/{o}/tls:/run/zeroauthy/tls:ro,Z -v %h/.config/awnix/enterprise/{o}/master.key:/run/zeroauthy/master.key:ro,Z")),
        ("aither-salescompel.service", _unit_text(
            "aither-salescompel", "SalesCompel CRM", o, "salescompel.env", "SALESCOMPEL_IMAGE", "aither-salescompel",
            "127.0.0.1:8080:8080", "")),
    ]
    for uname, text in unit_specs:
        upath = unit_dir / uname
        if upath.is_file() and upath.read_text(encoding="utf-8", errors="replace") == text:
            status = "exists"
        else:
            status = plan_status if not upath.is_file() else ("planned_update" if dry_run else "updated")
            if not dry_run:
                unit_dir.mkdir(parents=True, exist_ok=True)
                upath.write_text(text, encoding="utf-8")
                os.chmod(upath, 0o644)
        units.append({"path": str(upath), "unit": uname, "status": status, "enabled": False})
    if not dry_run and home_dir == Path.home() and shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=10, check=False)

    return {
        "ok": True,
        "org": o,
        "dry_run": bool(dry_run),
        "config_dir": str(cdir),
        "files": files,
        "units": units,
        "next_steps": [
            "Load the appliance images locally (never pulled): podman load -i <image>.tar, tagged localhost/zeroauthy:latest and localhost/salescompel:latest",
            f"Create the Postgres roles & databases once: psql -v ON_ERROR_STOP=1 -f {cdir / 'postgres-init.sql'}",
            "Start them: aither-desktop profile enable enterprise-demo (or systemctl --user enable --now aither-zeroauthy.service aither-salescompel.service)",
        ],
    }


# ── sovereign ledger ─────────────────────────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    industry TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    owner TEXT NOT NULL DEFAULT '',
    external_id TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'local',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_accounts_name ON accounts(name COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS deals (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    account_id TEXT NOT NULL DEFAULT '' ,
    amount REAL NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'USD',
    stage TEXT NOT NULL DEFAULT 'prospecting',
    probability INTEGER NOT NULL DEFAULT 10,
    close_date TEXT NOT NULL DEFAULT '',
    owner TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    external_id TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'local',
    stage_changed_at TEXT NOT NULL DEFAULT '',
    nexus_synced_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deals_stage ON deals(stage);
CREATE INDEX IF NOT EXISTS idx_deals_account ON deals(account_id);
CREATE INDEX IF NOT EXISTS idx_deals_external ON deals(external_id);
CREATE TABLE IF NOT EXISTS a2a_tasks (
    id TEXT PRIMARY KEY,
    agent TEXT NOT NULL,
    prompt TEXT NOT NULL,
    workspace TEXT NOT NULL DEFAULT 'default',
    status TEXT NOT NULL DEFAULT 'queued_local',
    reply TEXT NOT NULL DEFAULT '',
    deal_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_a2a_created ON a2a_tasks(created_at);
"""


def _ledger(home_dir: Path) -> sqlite3.Connection:
    path = _ledger_path(home_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists()
    if fresh:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(_SCHEMA)
    return conn


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def normalize_stage(raw: Any) -> str:
    key = re.sub(r"\s+", " ", str(raw or "").strip().lower().replace("_", " "))
    return STAGE_ALIASES.get(key, STAGE_ALIASES.get(key.replace(" ", "_"), ""))


def _clean_amount(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return 0.0
    try:
        val = float(str(raw).replace(",", "").replace("$", "").strip())
    except ValueError:
        return None
    return val if val >= 0 else None


def _clean_currency(raw: Any) -> str:
    cur = str(raw or "USD").strip().upper()
    return cur if re.match(r"^[A-Z]{3}$", cur) else "USD"


def _clean_date(raw: Any) -> str:
    val = str(raw or "").strip()[:10]
    return val if DATE_RE.match(val) else ""


def _clean_text(raw: Any, limit: int) -> str:
    return str(raw or "").strip()[:limit]


def _account_row(row: sqlite3.Row, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    d = {k: row[k] for k in ("id", "name", "industry", "website", "owner", "external_id", "source", "created_at", "updated_at")}
    if extra:
        d.update(extra)
    return d


def _deal_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = {k: row[k] for k in row.keys() if k != "account_name"}
    d["account_name"] = row["account_name"] if "account_name" in row.keys() else ""
    d["amount"] = float(d.get("amount") or 0.0)
    d["probability"] = int(d.get("probability") or 0)
    return d


_DEAL_SELECT = "SELECT d.*, COALESCE(a.name, '') AS account_name FROM deals d LEFT JOIN accounts a ON a.id = d.account_id"


def _find_or_create_account(conn: sqlite3.Connection, name: str, *, owner: str = "", source: str = "local", external_id: str = "") -> Tuple[str, bool]:
    row = conn.execute("SELECT id FROM accounts WHERE name = ? COLLATE NOCASE LIMIT 1", (name,)).fetchone()
    if row:
        return str(row["id"]), False
    aid = _new_id("acct")
    now = _now_iso()
    conn.execute(
        "INSERT INTO accounts (id, name, owner, external_id, source, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
        (aid, name, owner, external_id, source, now, now),
    )
    return aid, True


def _validate_deal(deal: Dict[str, Any], *, partial: bool) -> Tuple[Dict[str, Any], str]:
    out: Dict[str, Any] = {}
    if "name" in deal or not partial:
        name = _clean_text(deal.get("name"), 200)
        if not name:
            return {}, "name is required"
        out["name"] = name
    if "stage" in deal or not partial:
        stage = normalize_stage(deal.get("stage") or ("prospecting" if not partial else ""))
        if not stage:
            return {}, f"invalid stage (expected one of {', '.join(STAGES)})"
        out["stage"] = stage
    if "amount" in deal:
        amt = _clean_amount(deal.get("amount"))
        if amt is None:
            return {}, "amount must be a non-negative number"
        out["amount"] = amt
    elif not partial:
        out["amount"] = 0.0
    if "probability" in deal and deal.get("probability") not in (None, ""):
        try:
            out["probability"] = max(0, min(100, int(float(deal.get("probability")))))
        except (TypeError, ValueError):
            return {}, "probability must be 0-100"
    for key, limit in (("owner", 120), ("notes", 4000)):
        if key in deal:
            out[key] = _clean_text(deal.get(key), limit)
    if "currency" in deal or not partial:
        out["currency"] = _clean_currency(deal.get("currency"))
    if "close_date" in deal:
        out["close_date"] = _clean_date(deal.get("close_date"))
    if "external_id" in deal:
        out["external_id"] = _clean_text(deal.get("external_id"), 80)
    if "account_id" in deal and deal.get("account_id"):
        aid = str(deal.get("account_id")).strip()
        if not ID_RE.match(aid):
            return {}, "invalid account_id"
        out["account_id"] = aid
    if "account_name" in deal and _clean_text(deal.get("account_name"), 200):
        out["account_name"] = _clean_text(deal.get("account_name"), 200)
    return out, ""


# ── AitherNexus company-scope sync (best effort, fail-soft) ─────────────────

def _nexus_url() -> str:
    return _clean_url(os.environ.get("AITHER_NEXUS_URL")) or DEFAULT_NEXUS_URL


def _sync_deal_to_nexus(deal: Dict[str, Any], org: str, home_dir: Path) -> bool:
    amount = float(deal.get("amount") or 0.0)
    content = (
        f"{deal.get('name')} — account {deal.get('account_name') or 'n/a'} · stage {deal.get('stage')} · "
        f"{deal.get('currency') or 'USD'} {amount:,.0f} · probability {deal.get('probability')}% · "
        f"close {deal.get('close_date') or 'n/a'} · owner {deal.get('owner') or 'n/a'}"
    )
    upsert_key = f"salescompel:deal:{deal.get('id')}"
    payload = {
        "title": f"Deal: {deal.get('name')}",
        "content": content,
        "tier": "L3",
        "collection": "salescompel",
        "workspace": org,
        "workspace_id": org,
        "scope": "company",
        "visibility": "team",
        "tags": ["salescompel", "deal", str(deal.get("stage") or "")],
        "upsert_key": upsert_key,
        "metadata": {"source_app": "salescompel", "deal_id": deal.get("id"), "upsert_key": upsert_key},
    }
    res = _http("POST", f"{_nexus_url()}/api/nexus/ingest", home_dir, payload=payload, timeout=PROBE_TIMEOUT_S)
    return res["status"] in (200, 201)


def _sync_deals(conn: Optional[sqlite3.Connection], deals: Iterable[Dict[str, Any]], org: str, home_dir: Path) -> int:
    synced = 0
    for idx, d in enumerate(deals):
        if idx >= MAX_NEXUS_SYNC_PER_CALL:
            break
        if not _sync_deal_to_nexus(d, org, home_dir):
            break  # Nexus down: stop instead of paying N timeouts
        synced += 1
        if conn is not None:
            conn.execute("UPDATE deals SET nexus_synced_at = ? WHERE id = ?", (_now_iso(), d.get("id")))
    if conn is not None and synced:
        conn.commit()
    return synced


# ── live REST helpers (assumed v1 contract) ─────────────────────────────────

def _rest_list(body: Any, key: str) -> List[Dict[str, Any]]:
    if isinstance(body, list):
        return [x for x in body if isinstance(x, dict)]
    if isinstance(body, dict):
        for k in (key, "items", "data", "results"):
            if isinstance(body.get(k), list):
                return [x for x in body[k] if isinstance(x, dict)]
    return []


def _live_call(method: str, base: str, path: str, home_dir: Path, payload: Optional[Any] = None) -> Dict[str, Any]:
    return _http(method, f"{base}{path}", home_dir, payload=payload, timeout=REST_TIMEOUT_S, headers=_bearer(home_dir))


# ── SalesCompel public API ───────────────────────────────────────────────────

def salescompel_list_deals(stage: Optional[str] = None, home: Optional[Any] = None, base_url: Optional[str] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    st = ""
    if stage:
        st = normalize_stage(stage)
        if not st:
            return {"ok": False, "error": f"invalid stage (expected one of {', '.join(STAGES)})", "deals": [], "count": 0}
    live, base = _salescompel_live(home_dir, base_url)
    if live:
        q = f"?stage={urllib.parse.quote(st)}" if st else ""
        r = _live_call("GET", base, f"/api/v1/deals{q}", home_dir)
        if r["status"] != 200:
            return {"ok": False, "mode": "live-salescompel", "error": r["error"] or "request failed", "deals": [], "count": 0}
        deals = _rest_list(r["body"], "deals")
        total = sum(float(d.get("amount") or 0) for d in deals if normalize_stage(d.get("stage")) in OPEN_STAGES)
        return {"ok": True, "mode": "live-salescompel", "deals": deals, "count": len(deals), "pipeline_total": total}
    try:
        with _LEDGER_LOCK:
            conn = _ledger(home_dir)
            try:
                if st:
                    rows = conn.execute(f"{_DEAL_SELECT} WHERE d.stage = ? ORDER BY d.updated_at DESC", (st,)).fetchall()
                else:
                    rows = conn.execute(f"{_DEAL_SELECT} ORDER BY d.updated_at DESC").fetchall()
            finally:
                conn.close()
    except Exception as exc:
        return {"ok": False, "mode": "local-sovereign-ledger", "error": f"ledger error: {exc}", "deals": [], "count": 0}
    deals = [_deal_row(r) for r in rows]
    total = sum(d["amount"] for d in deals if d["stage"] in OPEN_STAGES)
    return {"ok": True, "mode": "local-sovereign-ledger", "deals": deals, "count": len(deals), "pipeline_total": total}


def salescompel_list_accounts(home: Optional[Any] = None, base_url: Optional[str] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    live, base = _salescompel_live(home_dir, base_url)
    if live:
        r = _live_call("GET", base, "/api/v1/accounts", home_dir)
        if r["status"] != 200:
            return {"ok": False, "mode": "live-salescompel", "error": r["error"] or "request failed", "accounts": [], "count": 0}
        accts = _rest_list(r["body"], "accounts")
        return {"ok": True, "mode": "live-salescompel", "accounts": accts, "count": len(accts)}
    q = ",".join("?" for _ in OPEN_STAGES)
    try:
        with _LEDGER_LOCK:
            conn = _ledger(home_dir)
            try:
                rows = conn.execute(
                    f"""SELECT a.*, COUNT(d.id) AS deal_count,
                               COALESCE(SUM(CASE WHEN d.stage IN ({q}) THEN d.amount ELSE 0 END), 0) AS pipeline_total
                        FROM accounts a LEFT JOIN deals d ON d.account_id = a.id
                        GROUP BY a.id ORDER BY a.name COLLATE NOCASE""",
                    OPEN_STAGES,
                ).fetchall()
            finally:
                conn.close()
    except Exception as exc:
        return {"ok": False, "mode": "local-sovereign-ledger", "error": f"ledger error: {exc}", "accounts": [], "count": 0}
    accts = [_account_row(r, {"deal_count": int(r["deal_count"]), "pipeline_total": float(r["pipeline_total"])}) for r in rows]
    return {"ok": True, "mode": "local-sovereign-ledger", "accounts": accts, "count": len(accts)}


def salescompel_create_deal(deal: Dict[str, Any], home: Optional[Any] = None, base_url: Optional[str] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not isinstance(deal, dict):
        return {"ok": False, "error": "deal must be an object"}
    clean, err = _validate_deal(deal, partial=False)
    if err:
        return {"ok": False, "error": err}
    live, base = _salescompel_live(home_dir, base_url)
    if live:
        r = _live_call("POST", base, "/api/v1/deals", home_dir, payload=clean)
        if r["status"] not in (200, 201):
            return {"ok": False, "mode": "live-salescompel", "error": r["error"] or "request failed"}
        body = r["body"] if isinstance(r["body"], dict) else {}
        return {"ok": True, "mode": "live-salescompel", "deal": body.get("deal", body), "nexus_synced": False}
    org = _org(home_dir)
    try:
        with _LEDGER_LOCK:
            conn = _ledger(home_dir)
            try:
                acct_id = clean.get("account_id", "")
                if acct_id and not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (acct_id,)).fetchone():
                    return {"ok": False, "mode": "local-sovereign-ledger", "error": "account_id not found"}
                if not acct_id and clean.get("account_name"):
                    acct_id, _ = _find_or_create_account(conn, clean["account_name"], owner=clean.get("owner", ""))
                did = _new_id("deal")
                now = _now_iso()
                stage = clean["stage"]
                conn.execute(
                    """INSERT INTO deals (id, name, account_id, amount, currency, stage, probability, close_date, owner,
                                          notes, external_id, source, stage_changed_at, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (did, clean["name"], acct_id, clean["amount"], clean["currency"], stage,
                     clean.get("probability", STAGE_PROBABILITY[stage]), clean.get("close_date", ""),
                     clean.get("owner", ""), clean.get("notes", ""), clean.get("external_id", ""), "local", now, now, now),
                )
                conn.commit()
                row = conn.execute(f"{_DEAL_SELECT} WHERE d.id = ?", (did,)).fetchone()
                out = _deal_row(row)
                synced = _sync_deals(conn, [out], org, home_dir) > 0
            finally:
                conn.close()
    except Exception as exc:
        return {"ok": False, "mode": "local-sovereign-ledger", "error": f"ledger error: {exc}"}
    return {"ok": True, "mode": "local-sovereign-ledger", "deal": out, "nexus_synced": synced}


def salescompel_update_deal(deal_id: str, patch: Dict[str, Any], home: Optional[Any] = None, base_url: Optional[str] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    did = str(deal_id or "").strip()
    if not ID_RE.match(did):
        return {"ok": False, "error": "invalid deal_id"}
    if not isinstance(patch, dict) or not patch:
        return {"ok": False, "error": "patch must be a non-empty object"}
    clean, err = _validate_deal(patch, partial=True)
    if err:
        return {"ok": False, "error": err}
    if not clean:
        return {"ok": False, "error": "no updatable fields in patch"}
    live, base = _salescompel_live(home_dir, base_url)
    if live:
        r = _live_call("PATCH", base, f"/api/v1/deals/{urllib.parse.quote(did)}", home_dir, payload=clean)
        if r["status"] != 200:
            return {"ok": False, "mode": "live-salescompel", "error": r["error"] or "request failed"}
        body = r["body"] if isinstance(r["body"], dict) else {}
        return {"ok": True, "mode": "live-salescompel", "deal": body.get("deal", body), "nexus_synced": False}
    org = _org(home_dir)
    try:
        with _LEDGER_LOCK:
            conn = _ledger(home_dir)
            try:
                cur = conn.execute("SELECT * FROM deals WHERE id = ?", (did,)).fetchone()
                if not cur:
                    return {"ok": False, "mode": "local-sovereign-ledger", "error": "deal not found"}
                sets: Dict[str, Any] = {}
                if "account_name" in clean and "account_id" not in clean:
                    sets["account_id"], _ = _find_or_create_account(conn, clean.pop("account_name"))
                clean.pop("account_name", None)
                if "account_id" in clean:
                    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (clean["account_id"],)).fetchone():
                        return {"ok": False, "mode": "local-sovereign-ledger", "error": "account_id not found"}
                sets.update(clean)
                now = _now_iso()
                if "stage" in sets and sets["stage"] != cur["stage"]:
                    sets["stage_changed_at"] = now
                    if "probability" not in sets:
                        sets["probability"] = STAGE_PROBABILITY[sets["stage"]]
                sets["updated_at"] = now
                cols = ", ".join(f"{k} = ?" for k in sets)
                conn.execute(f"UPDATE deals SET {cols} WHERE id = ?", (*sets.values(), did))
                conn.commit()
                out = _deal_row(conn.execute(f"{_DEAL_SELECT} WHERE d.id = ?", (did,)).fetchone())
                synced = _sync_deals(conn, [out], org, home_dir) > 0
            finally:
                conn.close()
    except Exception as exc:
        return {"ok": False, "mode": "local-sovereign-ledger", "error": f"ledger error: {exc}"}
    return {"ok": True, "mode": "local-sovereign-ledger", "deal": out, "nexus_synced": synced}


_SF_FIELDS = {
    "external_id": ("id", "opportunity id", "opportunityid", "opportunity_id"),
    "name": ("name", "opportunity name", "opportunityname"),
    "amount": ("amount", "expected revenue"),
    "stage": ("stagename", "stage", "stage name"),
    "close_date": ("closedate", "close date"),
    "probability": ("probability", "probability (%)"),
    "account_name": ("account.name", "accountname", "account name", "account"),
    "owner": ("owner.name", "ownername", "opportunity owner", "owner"),
    "currency": ("currencyisocode", "currency", "opportunity currency"),
    "notes": ("description", "next step", "nextstep"),
}


def _sf_pick(row: Dict[str, Any], field: str) -> Any:
    lowered = {str(k).strip().lower(): v for k, v in row.items()}
    for alias in _SF_FIELDS[field]:
        if alias in lowered and lowered[alias] not in (None, ""):
            return lowered[alias]
    if field == "account_name" and isinstance(row.get("Account"), dict):
        return row["Account"].get("Name")
    if field == "owner" and isinstance(row.get("Owner"), dict):
        return row["Owner"].get("Name")
    return None


def _parse_records(records: Any) -> Tuple[List[Dict[str, Any]], str]:
    if isinstance(records, list):
        return [r for r in records if isinstance(r, dict)], ""
    if isinstance(records, dict):
        inner = records.get("records")
        return ([r for r in inner if isinstance(r, dict)], "") if isinstance(inner, list) else ([], "object must contain a 'records' list")
    if isinstance(records, (bytes, bytearray)):
        records = records.decode("utf-8", errors="replace")
    if isinstance(records, str):
        text = records.strip().lstrip("\ufeff")
        if not text:
            return [], "empty input"
        if text[0] in "[{":
            try:
                return _parse_records(json.loads(text))
            except Exception as exc:
                return [], f"invalid JSON: {exc}"
        try:
            return [dict(r) for r in csv.DictReader(io.StringIO(text))], ""
        except Exception as exc:
            return [], f"invalid CSV: {exc}"
    return [], "records must be a list, a JSON string, or CSV text"


def salescompel_import_salesforce(records: Any, home: Optional[Any] = None, base_url: Optional[str] = None) -> Dict[str, Any]:
    """Import Salesforce Opportunity exports (JSON list / {records: [...]} / CSV). Dedupes on Salesforce Id."""
    home_dir = _home(home)
    rows, perr = _parse_records(records)
    if perr:
        return {"ok": False, "error": perr}
    if len(rows) > MAX_IMPORT_ROWS:
        return {"ok": False, "error": f"too many records ({len(rows)} > {MAX_IMPORT_ROWS}); split the import"}
    live, base = _salescompel_live(home_dir, base_url)
    if live:
        r = _live_call("POST", base, "/api/v1/import/salesforce", home_dir, payload={"records": rows})
        if r["status"] not in (200, 201, 202):
            return {"ok": False, "mode": "live-salescompel", "error": r["error"] or "request failed"}
        body = r["body"] if isinstance(r["body"], dict) else {}
        return {"ok": True, "mode": "live-salescompel", **{k: body.get(k) for k in ("accounts_created", "deals_created", "deals_updated", "skipped") if k in body}, "nexus_synced": 0}
    org = _org(home_dir)
    counts = {"accounts_created": 0, "deals_created": 0, "deals_updated": 0, "skipped": 0}
    errors: List[str] = []
    warnings: List[str] = []
    touched: List[str] = []
    try:
        with _LEDGER_LOCK:
            conn = _ledger(home_dir)
            try:
                for idx, raw in enumerate(rows):
                    name = _clean_text(_sf_pick(raw, "name"), 200)
                    if not name:
                        counts["skipped"] += 1
                        continue
                    raw_stage = _sf_pick(raw, "stage")
                    stage = normalize_stage(raw_stage) if raw_stage else "prospecting"
                    if not stage:
                        stage = "prospecting"
                        if len(warnings) < 20:
                            warnings.append(f"row {idx + 1}: unknown stage '{raw_stage}' -> prospecting")
                    amount = _clean_amount(_sf_pick(raw, "amount"))
                    if amount is None:
                        if len(errors) < 20:
                            errors.append(f"row {idx + 1}: invalid amount")
                        counts["skipped"] += 1
                        continue
                    prob_raw = _sf_pick(raw, "probability")
                    try:
                        prob = max(0, min(100, int(float(str(prob_raw).rstrip("%"))))) if prob_raw not in (None, "") else STAGE_PROBABILITY[stage]
                    except ValueError:
                        prob = STAGE_PROBABILITY[stage]
                    ext = _clean_text(_sf_pick(raw, "external_id"), 80)
                    owner = _clean_text(_sf_pick(raw, "owner"), 120)
                    acct_name = _clean_text(_sf_pick(raw, "account_name"), 200)
                    acct_id = ""
                    if acct_name:
                        acct_id, created = _find_or_create_account(conn, acct_name, owner=owner, source="salesforce-import")
                        counts["accounts_created"] += int(created)
                    fields = {
                        "name": name, "account_id": acct_id, "amount": amount,
                        "currency": _clean_currency(_sf_pick(raw, "currency")), "stage": stage, "probability": prob,
                        "close_date": _clean_date(_sf_pick(raw, "close_date")), "owner": owner,
                        "notes": _clean_text(_sf_pick(raw, "notes"), 4000),
                    }
                    now = _now_iso()
                    existing = conn.execute("SELECT id, stage FROM deals WHERE external_id = ? AND external_id != ''", (ext,)).fetchone() if ext else None
                    if existing:
                        if existing["stage"] != stage:
                            fields["stage_changed_at"] = now
                        fields["updated_at"] = now
                        cols = ", ".join(f"{k} = ?" for k in fields)
                        conn.execute(f"UPDATE deals SET {cols} WHERE id = ?", (*fields.values(), existing["id"]))
                        counts["deals_updated"] += 1
                        touched.append(str(existing["id"]))
                    else:
                        did = _new_id("deal")
                        conn.execute(
                            """INSERT INTO deals (id, name, account_id, amount, currency, stage, probability, close_date, owner,
                                                  notes, external_id, source, stage_changed_at, created_at, updated_at)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (did, fields["name"], fields["account_id"], fields["amount"], fields["currency"], fields["stage"],
                             fields["probability"], fields["close_date"], fields["owner"], fields["notes"], ext,
                             "salesforce-import", now, now, now),
                        )
                        counts["deals_created"] += 1
                        touched.append(did)
                conn.commit()
                deals = [_deal_row(r) for r in conn.execute(
                    f"{_DEAL_SELECT} WHERE d.id IN ({','.join('?' for _ in touched)})", touched).fetchall()] if touched else []
                synced = _sync_deals(conn, deals, org, home_dir)
            finally:
                conn.close()
    except Exception as exc:
        return {"ok": False, "mode": "local-sovereign-ledger", "error": f"ledger error: {exc}", **counts}
    return {"ok": True, "mode": "local-sovereign-ledger", **counts, "errors": errors, "warnings": warnings,
            "nexus_synced": synced, "count": len(rows)}


_DEMO_DEALS = [
    ("Northwind Robotics", "Northwind fleet-ops copilot rollout", 48000, "negotiation", "2027-01-30"),
    ("Northwind Robotics", "Northwind on-prem model posture pilot", 12500, "proposal", "2027-02-14"),
    ("Helios Clinics", "Helios sovereign intake assistant", 86000, "qualification", "2027-03-31"),
    ("Cobalt Freight", "Cobalt dispatch brain + SSO", 31000, "prospecting", "2027-04-15"),
    ("Cobalt Freight", "Cobalt pilot (phase 0)", 9000, "closed_won", "2026-12-01"),
]


def salescompel_seed_demo(org: str = "acme", home: Optional[Any] = None) -> Dict[str, Any]:
    """Explicit demo seed (clearly fictional rows, source='demo-seed'); idempotent."""
    home_dir = _home(home)
    o = str(org or "acme").strip().lower()
    if not ORG_RE.match(o):
        return {"ok": False, "error": "invalid_org"}
    live, _ = _salescompel_live(home_dir, None)
    if live:
        return {"ok": False, "mode": "live-salescompel", "error": "refusing to seed demo rows into a live SalesCompel"}
    counts = {"accounts_created": 0, "deals_created": 0}
    try:
        with _LEDGER_LOCK:
            conn = _ledger(home_dir)
            try:
                if conn.execute("SELECT COUNT(*) FROM deals WHERE source = 'demo-seed'").fetchone()[0]:
                    return {"ok": True, "mode": "local-sovereign-ledger", "already_seeded": True, **counts, "nexus_synced": 0}
                created_ids = []
                now = _now_iso()
                for acct, name, amount, stage, close in _DEMO_DEALS:
                    aid, made = _find_or_create_account(conn, acct, source="demo-seed")
                    counts["accounts_created"] += int(made)
                    did = _new_id("deal")
                    conn.execute(
                        """INSERT INTO deals (id, name, account_id, amount, currency, stage, probability, close_date, owner,
                                              notes, external_id, source, stage_changed_at, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (did, name, aid, float(amount), "USD", stage, STAGE_PROBABILITY[stage], close, "",
                         "Demo record (fictional).", "", "demo-seed", now, now, now),
                    )
                    counts["deals_created"] += 1
                    created_ids.append(did)
                conn.commit()
                deals = [_deal_row(r) for r in conn.execute(
                    f"{_DEAL_SELECT} WHERE d.id IN ({','.join('?' for _ in created_ids)})", created_ids).fetchall()]
                synced = _sync_deals(conn, deals, o, home_dir)
            finally:
                conn.close()
    except Exception as exc:
        return {"ok": False, "mode": "local-sovereign-ledger", "error": f"ledger error: {exc}", **counts}
    return {"ok": True, "mode": "local-sovereign-ledger", "already_seeded": False, **counts, "nexus_synced": synced}


# ── BeadSpace graph ──────────────────────────────────────────────────────────

def _company_brain_count(home_dir: Path) -> Optional[int]:
    r = _http("GET", f"{_nexus_url()}/api/nexus/scopes", home_dir, timeout=PROBE_TIMEOUT_S)
    if r["status"] == 200 and isinstance(r["body"], dict):
        counts = r["body"].get("counts")
        if isinstance(counts, dict):
            try:
                return int(counts.get("company") or 0)
            except (TypeError, ValueError):
                return None
    return None


def _agent_summary() -> Dict[str, Any]:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import awnix_hearth_telemetry as tele  # type: ignore

        snap = tele.collect_hearth_telemetry()
        summary = snap.get("agent_summary") if isinstance(snap.get("agent_summary"), dict) else {}
        return {
            "count": int(snap.get("active_agents") or 0),
            "registered": [str(x) for x in (summary.get("registered") or []) if str(x).strip()][:24],
            "inflight": int(summary.get("inflight") or 0),
            "source": str(summary.get("source") or "none"),
        }
    except Exception:
        return {"count": 0, "registered": [], "inflight": 0, "source": "none"}


def get_beadspace_enterprise_graph(home: Optional[Any] = None) -> Dict[str, Any]:
    """BeadSpace {nodes, edges, summary}: SalesCompel accounts + deals, Company Brain hub, live workforce."""
    home_dir = _home(home)
    deals_res = salescompel_list_deals(home=home_dir)
    accts_res = salescompel_list_accounts(home=home_dir)
    mode = str(deals_res.get("mode") or "local-sovereign-ledger")
    deals = deals_res.get("deals") or []
    accts = accts_res.get("accounts") or []
    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, str]] = []

    for a in accts:
        nodes.append({
            "id": f"acct:{a.get('id')}", "title": str(a.get("name") or "Account"), "cluster": "salescompel:accounts",
            "status": "open", "assignee": a.get("owner") or None, "createdAt": a.get("created_at"),
            "stateStartedAt": a.get("updated_at"), "source": "salescompel", "kind": "account",
        })
    brain_items = _company_brain_count(home_dir)
    if brain_items is not None:
        nodes.append({
            "id": "brain:company", "title": f"Company Brain · {brain_items} items", "cluster": "company:brain",
            "status": "in_progress" if brain_items else "open", "assignee": None, "source": "aithernexus", "kind": "brain",
        })
    stage_counts = {s: 0 for s in STAGES}
    acct_ids = {str(a.get("id")) for a in accts}
    for d in deals:
        stage = normalize_stage(d.get("stage")) or "prospecting"
        stage_counts[stage] += 1
        amount = float(d.get("amount") or 0.0)
        nid = f"deal:{d.get('id')}"
        nodes.append({
            "id": nid, "title": f"{d.get('name')} · {d.get('currency') or 'USD'} {amount:,.0f}",
            "cluster": "salescompel:pipeline", "status": STAGE_TO_BEAD_STATUS[stage], "assignee": d.get("owner") or None,
            "createdAt": d.get("created_at"), "stateStartedAt": d.get("stage_changed_at") or d.get("updated_at"),
            "source": "salescompel", "kind": "deal", "stage": stage, "amount": amount,
            "currency": d.get("currency") or "USD", "probability": d.get("probability"),
        })
        if str(d.get("account_id") or "") in acct_ids:
            edges.append({"from": f"acct:{d.get('account_id')}", "to": nid, "kind": "owns"})
        if brain_items is not None and d.get("nexus_synced_at"):
            edges.append({"from": "brain:company", "to": nid, "kind": "indexed"})

    # Merge OccupySaaS 6-app suite items (Gidora issues, SignXLine envelopes, Sophidora pages, Servidora incidents)
    try:
        import awnix_occupysaas_suite as _occ  # type: ignore
        s_items = _occ.get_suite_beadspace_items(home=home_dir)
        for iss in s_items.get("gidora_issues") or []:
            iid = f"gidora:{iss.get('issue_key') or iss.get('id')}"
            nodes.append({
                "id": iid, "title": f"{iss.get('issue_key')}: {iss.get('title')}",
                "cluster": "occupysaas:gidora", "status": "done" if iss.get("status") == "done" else ("in_progress" if iss.get("status") in ("in_progress", "in_review") else "open"),
                "assignee": iss.get("assignee") or None, "source": "gidora", "kind": "issue",
            })
            if iss.get("linked_deal_id"):
                edges.append({"from": f"deal:{iss.get('linked_deal_id')}", "to": iid, "kind": "tracks"})
        for env in s_items.get("signxline_envelopes") or []:
            eid = f"signxline:{env.get('id')}"
            nodes.append({
                "id": eid, "title": str(env.get("title") or "Envelope"),
                "cluster": "occupysaas:signxline", "status": "done" if env.get("status") == "signed" else "in_progress",
                "assignee": env.get("recipient_name") or None, "source": "signxline", "kind": "envelope",
            })
            if env.get("linked_deal_id"):
                edges.append({"from": f"deal:{env.get('linked_deal_id')}", "to": eid, "kind": "contract"})
        for pg in s_items.get("sophidora_pages") or []:
            pid = f"sophidora:{pg.get('id')}"
            nodes.append({
                "id": pid, "title": f"[{pg.get('space_key')}] {pg.get('title')}",
                "cluster": "occupysaas:sophidora", "status": "open", "assignee": pg.get("author") or None,
                "source": "sophidora", "kind": "wiki",
            })
        for inc in s_items.get("servidora_incidents") or []:
            inc_id = f"servidora:{inc.get('number') or inc.get('id')}"
            nodes.append({
                "id": inc_id, "title": f"{inc.get('number')} ({inc.get('priority')}): {inc.get('short_description')}",
                "cluster": "occupysaas:servidora", "status": "done" if inc.get("state") in ("resolved", "closed") else "in_progress",
                "assignee": inc.get("assigned_to") or None, "source": "servidora", "kind": "incident",
            })
            if inc.get("linked_gidora_key"):
                edges.append({"from": inc_id, "to": f"gidora:{inc.get('linked_gidora_key')}", "kind": "escalated"})
            if inc.get("linked_kb_page_id"):
                edges.append({"from": inc_id, "to": f"sophidora:{inc.get('linked_kb_page_id')}", "kind": "runbook"})
    except Exception:
        pass

    agents = _agent_summary()
    for name in agents["registered"]:
        nodes.append({
            "id": f"agent:{name}", "title": name, "cluster": "company:workforce",
            "status": "in_progress" if agents["inflight"] > 0 and len(agents["registered"]) == 1 else "open",
            "assignee": name, "source": agents["source"], "kind": "agent",
        })

    a2a_rows: List[Dict[str, Any]] = []
    try:
        with _LEDGER_LOCK:
            conn = _ledger(home_dir)
            try:
                a2a_rows = [dict(r) for r in conn.execute("SELECT * FROM a2a_tasks ORDER BY created_at DESC LIMIT 40").fetchall()]
            finally:
                conn.close()
    except Exception:
        a2a_rows = []
    deal_ids = {str(d.get("id")) for d in deals}
    for task in a2a_rows:
        tid = f"a2a:{task['id']}"
        bead_status = "in_progress" if task.get("status") in ("dispatched", "running") else ("done" if task.get("status") == "completed" else "open")
        nodes.append({
            "id": tid,
            "title": f"{task.get('agent')}: {str(task.get('prompt') or '')[:64]}",
            "cluster": "a2a:workforce",
            "status": bead_status,
            "assignee": task.get("agent") or None,
            "createdAt": task.get("created_at"),
            "stateStartedAt": task.get("updated_at"),
            "source": "a2a",
            "kind": "a2a_task",
            "workspace": task.get("workspace") or "default",
            "reply": str(task.get("reply") or "")[:240],
        })
        if task.get("deal_id") and str(task["deal_id"]) in deal_ids:
            edges.append({"from": tid, "to": f"deal:{task['deal_id']}", "kind": "assigned"})
        elif brain_items is not None:
            edges.append({"from": tid, "to": "brain:company", "kind": "consults"})

    pipeline_total = sum(float(d.get("amount") or 0) for d in deals if (normalize_stage(d.get("stage")) or "prospecting") in OPEN_STAGES)
    won_total = sum(float(d.get("amount") or 0) for d in deals if normalize_stage(d.get("stage")) == "closed_won")
    clusters = sorted({n["cluster"] for n in nodes})
    summary = {
        "totalBeads": len(nodes),
        "activeCount": sum(1 for n in nodes if n["status"] == "in_progress"),
        "clusters": clusters,
        "sources": {
            "salescompel": mode,
            "aithernexus": "live" if brain_items is not None else "offline",
            "agents": agents["source"],
            "a2a": f"{len(a2a_rows)} tasks",
        },
        "live": mode == "live-salescompel",
        "deals": len(deals),
        "accounts": len(accts),
        "a2a_tasks": len(a2a_rows),
        "pipeline_total": pipeline_total,
        "won_total": won_total,
        "by_stage": stage_counts,
        "agents_active": agents["count"],
        "company_brain_items": brain_items if brain_items is not None else 0,
        "mode": mode,
    }
    ok = bool(deals_res.get("ok")) and bool(accts_res.get("ok"))
    out = {"ok": ok, "nodes": nodes, "edges": edges, "summary": summary}
    if not ok:
        out["error"] = deals_res.get("error") or accts_res.get("error")
    return out


# ── M4A + M5: Sovereign Apps, A2A Workforce & SkyDive Dispatch ───────────────

def _posture_bin(home_dir: Path) -> str:
    for cand in (Path(__file__).resolve().parent / "awzeal-model-posture", home_dir / ".local" / "bin" / "awzeal-model-posture"):
        if cand.is_file():
            return str(cand)
    return shutil.which("awzeal-model-posture") or ""


def _obscura_rpc(obscura_base: str, method: str, params: Dict[str, Any], home_dir: Path, timeout: float = 6.0) -> Dict[str, Any]:
    """Minimal JSON-RPC 2.0 call to local Obscura MCP (`POST /mcp`)."""
    rpc_body = {"jsonrpc": "2.0", "id": uuid.uuid4().hex[:8], "method": method, "params": params}
    r = _http("POST", f"{obscura_base.rstrip('/')}/mcp", home_dir, payload=rpc_body, timeout=timeout)
    if r["status"] is None:
        return {"ok": False, "reachable": False, "error": r.get("error") or "obscura_unreachable"}
    if r["status"] >= 400:
        return {"ok": False, "reachable": True, "error": r.get("error") or f"HTTP {r['status']}"}
    body = r.get("body")
    if isinstance(body, dict) and body.get("error"):
        err_obj = body["error"]
        msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
        return {"ok": False, "reachable": True, "error": str(msg)[:200]}
    return {"ok": True, "reachable": True, "result": body.get("result") if isinstance(body, dict) else body}


def _extract_mcp_text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        content = result.get("content")
        if isinstance(content, list):
            parts = [str(c.get("text") or "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
            return "\n".join(p for p in parts if p).strip()
        if isinstance(result.get("text"), str):
            return result["text"]
    return ""


def create_aitherone_proposal(
    deal_id: Optional[str] = None,
    context: Optional[Any] = None,
    home: Optional[Any] = None,
    aitherone_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate a proposal from a SalesCompel deal + Company Brain context and create it in AitherOne (:8224)."""
    home_dir = _home(home)
    base = _clean_url(aitherone_url) or _clean_url(os.environ.get("AITHERONE_URL")) or DEFAULT_AITHERONE_URL
    org = _org(home_dir)
    deal: Optional[Dict[str, Any]] = None
    if deal_id:
        deals_res = salescompel_list_deals(home=home_dir)
        for d in deals_res.get("deals") or []:
            if str(d.get("id")) == str(deal_id):
                deal = d
                break

    ctx_text = ""
    if isinstance(context, dict):
        ctx_text = str(context.get("notes") or context.get("summary") or json.dumps(context))[:2000]
    elif isinstance(context, str):
        ctx_text = context.strip()[:2000]

    # Pull matching Company Brain citations from local AitherNexus (:8225) fail-soft
    brain_bullets: List[str] = []
    q = (deal.get("account_name") or deal.get("name")) if deal else (ctx_text[:60] if ctx_text else "")
    if q:
        nr = _http(
            "POST",
            f"{_nexus_url()}/api/nexus/search",
            home_dir,
            payload={"query": q, "scopes": ["company"], "limit": 5},
            timeout=PROBE_TIMEOUT_S,
        )
        if nr["status"] == 200 and isinstance(nr.get("body"), dict):
            for hit in (nr["body"].get("results") or [])[:4]:
                if isinstance(hit, dict):
                    brain_bullets.append(f"- **{hit.get('title', 'Context')}**: {str(hit.get('snippet') or '')[:180]}")

    title = (
        f"Proposal: {deal['name']} ({deal.get('account_name') or org.upper()})"
        if deal
        else f"Executive Proposal ({org.upper()})"
    )
    amount_line = (
        f"{deal.get('currency') or 'USD'} {float(deal.get('amount') or 0):,.0f} · Stage: `{deal.get('stage')}` · Target Close: {deal.get('close_date') or 'TBD'}"
        if deal
        else "Draft scope & commercial summary"
    )
    sections = [
        f"# {title}",
        "",
        f"> Generated locally for **{org}** · {amount_line}",
        "",
        "## Executive Summary",
        ctx_text or (deal.get("notes") if deal and deal.get("notes") else "Sovereign local-first rollout plan powered by Awnix, ZeroAuthy, SalesCompel, and AitherNexus."),
    ]
    if brain_bullets:
        sections += ["", "## Company Brain Context", *brain_bullets]
    sections += [
        "",
        "## Delivery Milestones",
        "1. Identity & Workspace Cutover (ZeroAuthy OIDC + openAW Workspace)",
        "2. CRM Pipeline & Company Brain Migration (SalesCompel + AitherNexus)",
        "3. On-Device Sovereign AI Deployment (AitherCore 14B MoLoRA / AitherZeal 35B)",
    ]
    content_md = "\n".join(sections) + "\n"

    # Attempt real doc creation on AitherOne (:8224/api/one/docs)
    r = _http(
        "POST",
        f"{base}/api/one/docs",
        home_dir,
        payload={"project": org, "title": title, "content_md": content_md},
        timeout=3.0,
    )
    if r["status"] in (200, 201) and isinstance(r.get("body"), dict) and r["body"].get("ok"):
        doc = r["body"].get("doc") if isinstance(r["body"].get("doc"), dict) else {}
        doc_id = str(doc.get("id") or _new_id("doc"))
        slug = str(doc.get("slug") or doc_id)
        return {
            "ok": True,
            "doc_id": doc_id,
            "slug": slug,
            "title": title,
            "url": f"{base}/?project={urllib.parse.quote(org)}#docs/{urllib.parse.quote(slug)}",
            "deal_id": deal_id or "",
            "aitherone_live": True,
            "content_md": content_md,
            "brain_citations": len(brain_bullets),
        }

    # Honest local Markdown draft when AitherOne :8224 is offline (never claims aitherone_live=True)
    draft_dir = home_dir / ".local" / "share" / "awnix" / "proposals"
    draft_dir.mkdir(parents=True, exist_ok=True)
    doc_id = _new_id("draft")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48] + f"-{doc_id[-4:]}"
    draft_path = draft_dir / f"{slug}.md"
    draft_path.write_text(content_md, encoding="utf-8")
    return {
        "ok": True,
        "doc_id": doc_id,
        "slug": slug,
        "title": title,
        "url": draft_path.as_uri(),
        "draft_path": str(draft_path),
        "deal_id": deal_id or "",
        "aitherone_live": False,
        "content_md": content_md,
        "brain_citations": len(brain_bullets),
        "error": r.get("error") or "aitherone_offline",
    }


def artcraft_status_and_render(
    prompt: str = "",
    lease_vram: bool = True,
    dry_run: bool = False,
    home: Optional[Any] = None,
    artcraft_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Probe native ArtCraft bridge (:12345) and optionally submit a prompt wrapped in VRAM lease-yield/restore."""
    home_dir = _home(home)
    base = _clean_url(artcraft_url) or _clean_url(os.environ.get("AITHER_ARTCRAFT_URL")) or DEFAULT_ARTCRAFT_URL
    h = _http("GET", f"{base}/health", home_dir, timeout=PROBE_TIMEOUT_S)
    reachable = h["status"] == 200
    health_doc = h.get("body") if isinstance(h.get("body"), dict) else {}
    clean_prompt = str(prompt or "").strip()

    if not clean_prompt:
        return {
            "ok": True,
            "reachable": reachable,
            "health": health_doc,
            "url": base,
            "lease_yielded": False,
            "lease_restored": False,
            "lease_info": {},
            "prompt": "",
            "render_submitted": False,
            "error": "" if reachable else (h.get("error") or "artcraft_offline"),
        }

    pbin = _posture_bin(home_dir)
    lease_yielded = False
    lease_restored = False
    lease_info: Dict[str, Any] = {}
    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    env.setdefault("AITHER_HOME", str(home_dir / ".aither"))

    def _run_lease(args: List[str]) -> Dict[str, Any]:
        if not pbin:
            return {"ok": False, "error": "awzeal-model-posture not found"}
        cmd = ["bash", pbin, *args, "--json"]
        if dry_run:
            cmd.append("--dry-run")
        try:
            r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30, check=False)
            lines = [ln for ln in (r.stdout or "").splitlines() if ln.strip()]
            return json.loads(lines[-1]) if lines else {"ok": r.returncode == 0}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    render_submitted = False
    job: Dict[str, Any] = {}
    err = ""
    try:
        if lease_vram:
            yr = _run_lease(["lease-yield", "artcraft-render"])
            lease_info["yield"] = yr
            lease_yielded = bool(yr.get("ok"))
        if dry_run:
            job = {"dry_run": True, "prompt": clean_prompt, "target": f"{base}/v1/prompts/create"}
        elif not reachable:
            err = h.get("error") or "artcraft_offline"
        else:
            rr = _http("POST", f"{base}/v1/prompts/create", home_dir, payload={"prompt": clean_prompt}, timeout=REST_TIMEOUT_S)
            if rr["status"] in (200, 201, 202):
                render_submitted = True
                job = rr.get("body") if isinstance(rr.get("body"), dict) else {"raw": rr.get("body")}
            else:
                er = _http("POST", f"{base}/v1/aither/enhance-prompt", home_dir, payload={"prompt": clean_prompt}, timeout=REST_TIMEOUT_S)
                if er["status"] in (200, 201):
                    render_submitted = True
                    job = er.get("body") if isinstance(er.get("body"), dict) else {"raw": er.get("body")}
                else:
                    err = rr.get("error") or er.get("error") or f"HTTP {rr['status']}"
    finally:
        if lease_vram and lease_yielded:
            res_r = _run_lease(["lease-restore"])
            lease_info["restore"] = res_r
            lease_restored = bool(res_r.get("ok"))

    return {
        "ok": reachable or dry_run,
        "reachable": reachable,
        "health": health_doc,
        "url": base,
        "lease_yielded": lease_yielded,
        "lease_restored": lease_restored,
        "lease_info": lease_info,
        "prompt": clean_prompt,
        "render_submitted": render_submitted,
        "job": job,
        "error": err,
    }


def obscura_status_and_task(
    url: str = "",
    action: str = "status",
    home: Optional[Any] = None,
    obscura_url: Optional[str] = None,
    awdesk_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Probe local Obscura MCP (:3000) + awdesk (:47931) and run navigate / extract_text / extract_salesforce."""
    home_dir = _home(home)
    ob_base = _clean_url(obscura_url) or _clean_url(os.environ.get("AITHER_OBSCURA_URL")) or DEFAULT_OBSCURA_URL
    desk_base = _clean_url(awdesk_url) or _clean_url(os.environ.get("AWDESK_URL")) or DEFAULT_AWDESK_URL
    act = str(action or "status").strip().lower()
    if act not in ("status", "navigate", "extract_text", "extract_salesforce"):
        return {"ok": False, "reachable": False, "url": url, "action": act, "engine": "obscura", "session_active": False, "error": "invalid_action"}

    desk_probe = _http("GET", f"{desk_base}/health", home_dir, timeout=PROBE_TIMEOUT_S)
    init_res = _obscura_rpc(
        ob_base,
        "initialize",
        {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "awnix-enterprise-stack", "version": "1.0"}},
        home_dir,
        timeout=1.5,
    )
    reachable = bool(init_res.get("reachable"))
    session_active = bool(init_res.get("ok"))

    if act == "status":
        return {
            "ok": True,
            "reachable": reachable,
            "url": ob_base,
            "action": "status",
            "engine": "obscura",
            "session_active": session_active,
            "awdesk_reachable": desk_probe["status"] == 200,
            "error": "" if session_active else str(init_res.get("error") or "obscura_offline"),
        }

    target_url = _clean_url(url)
    if not target_url:
        return {"ok": False, "reachable": reachable, "url": url, "action": act, "engine": "obscura", "session_active": session_active, "error": "valid http(s) url is required"}
    if not session_active:
        return {"ok": False, "reachable": reachable, "url": target_url, "action": act, "engine": "obscura", "session_active": False, "error": str(init_res.get("error") or "obscura_offline")}

    nav = _obscura_rpc(ob_base, "tools/call", {"name": "browser_navigate", "arguments": {"url": target_url}}, home_dir, timeout=12.0)
    if not nav.get("ok"):
        nav = _obscura_rpc(ob_base, "tools/call", {"name": "navigate", "arguments": {"url": target_url}}, home_dir, timeout=12.0)
    if not nav.get("ok"):
        return {"ok": False, "reachable": True, "url": target_url, "action": act, "engine": "obscura", "session_active": True, "error": str(nav.get("error") or "navigate_failed")}
    if act == "navigate":
        return {"ok": True, "reachable": True, "url": target_url, "action": act, "engine": "obscura", "session_active": True, "text": _extract_mcp_text(nav.get("result"))[:4000], "links": [], "extracted_records": []}

    txt_res = _obscura_rpc(ob_base, "tools/call", {"name": "browser_snapshot", "arguments": {}}, home_dir, timeout=10.0)
    if not txt_res.get("ok"):
        txt_res = _obscura_rpc(ob_base, "tools/call", {"name": "get_text", "arguments": {}}, home_dir, timeout=10.0)
    page_text = _extract_mcp_text(txt_res.get("result")) if txt_res.get("ok") else _extract_mcp_text(nav.get("result"))
    links = re.findall(r"https?://[^\s\"'<>]{6,180}", page_text)[:25]
    extracted_records: List[Dict[str, Any]] = []
    if act == "extract_salesforce":
        parsed, perr = _parse_records(page_text)
        if not perr and parsed:
            extracted_records = parsed[:100]
    return {
        "ok": True,
        "reachable": True,
        "url": target_url,
        "action": act,
        "engine": "obscura",
        "session_active": True,
        "text": page_text[:8000],
        "links": links,
        "extracted_records": extracted_records,
    }


def _harness_decision_create(title: str, summary: str, dedupe_key: str, home_dir: Path) -> Tuple[str, str]:
    tok_path = home_dir / ".aither" / "harness_token"
    tok = os.environ.get("AITHER_HARNESS_TOKEN") or (tok_path.read_text(encoding="utf-8", errors="ignore").strip() if tok_path.is_file() else "")
    hdrs = {"Authorization": f"Bearer {tok}"} if tok else {}
    bases = [b for b in [os.environ.get("AITHER_HARNESS_URL", ""), "http://127.0.0.1:8362", "http://127.0.0.1:10002"] if b]
    payload = {
        "title": title,
        "summary": summary,
        "kind": "outbound_action",
        "urgency": "high",
        "irreversible": True,
        "default": "deny",
        "dedupe_key": dedupe_key,
        "options": [{"key": "approve", "label": "Approve & Send"}, {"key": "deny", "label": "Cancel"}],
    }
    for base in bases:
        r = _http("POST", f"{base.rstrip('/')}/decisions", home_dir, payload=payload, headers=hdrs, timeout=1.5)
        if r["status"] in (200, 201) and isinstance(r.get("body"), dict):
            did = str(r["body"].get("id") or (r["body"].get("decision") or {}).get("id") or "")
            if did:
                return did, ""
    return "", "decision_daemon_unreachable"


def _harness_decision_verify(decision_id: str, expected_dedupe: str, home_dir: Path) -> Tuple[bool, str]:
    tok_path = home_dir / ".aither" / "harness_token"
    tok = os.environ.get("AITHER_HARNESS_TOKEN") or (tok_path.read_text(encoding="utf-8", errors="ignore").strip() if tok_path.is_file() else "")
    hdrs = {"Authorization": f"Bearer {tok}"} if tok else {}
    bases = [b for b in [os.environ.get("AITHER_HARNESS_URL", ""), "http://127.0.0.1:8362", "http://127.0.0.1:10002"] if b]
    saw_daemon = False
    for base in bases:
        r = _http("GET", f"{base.rstrip('/')}/decisions/{urllib.parse.quote(decision_id)}", home_dir, headers=hdrs, timeout=1.5)
        if r["status"] is None:
            continue
        saw_daemon = True
        if r["status"] == 404:
            continue
        if r["status"] == 200 and isinstance(r.get("body"), dict):
            doc = r["body"].get("decision") if isinstance(r["body"].get("decision"), dict) else r["body"]
            if str(doc.get("dedupe_key") or doc.get("dedupeKey") or "") != expected_dedupe:
                return False, "decision_not_for_this_email"
            st = str(doc.get("status") or "").lower()
            if st != "answered":
                return False, f"decision_not_resolved:{st or 'open'}"
            if str(doc.get("answer") or "").lower() != "approve":
                return False, "decision_denied"
            return True, ""
    return False, ("decision_not_found" if saw_daemon else "decision_daemon_unreachable")


def aithermail_send(
    to: str,
    subject: str,
    body: str,
    confirm_token: str = "",
    confirm: bool = False,
    decision_id: str = "",
    request_decision: bool = False,
    home: Optional[Any] = None,
    mail_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Fail-closed two-step Decision-Card-gated outbound email send via AitherMail (:8205)."""
    home_dir = _home(home)
    clean_to = _clean_text(to, 200)
    clean_subj = _clean_text(subject, 240)
    clean_body = _clean_text(body, 16000)
    if not clean_to or "@" not in clean_to or not clean_subj or not clean_body:
        return {"ok": False, "http_status": 400, "error": "valid recipient email, subject, and body are required"}

    digest = hashlib.sha256(f"{clean_to}\n{clean_subj}\n{clean_body}".encode("utf-8")).hexdigest()[:24]
    dedupe_key = f"aithermail-send:{digest}"
    now = time.monotonic()

    with _MAIL_LOCK:
        for k in [tk for tk, v in _MAIL_TOKENS.items() if now > v["expires"]]:
            _MAIL_TOKENS.pop(k, None)

    # Step 1: no proof presented -> issue single-use confirmation token (HTTP 428)
    if not confirm_token and not decision_id:
        tok = secrets.token_urlsafe(24)
        with _MAIL_LOCK:
            _MAIL_TOKENS[tok] = {"digest": digest, "expires": now + MAIL_CONFIRM_TTL_S, "used": False}
        resp: Dict[str, Any] = {
            "ok": False,
            "http_status": 428,
            "status": "confirmation_required",
            "confirm_token": tok,
            "expires_in_s": int(MAIL_CONFIRM_TTL_S),
            "preview": {"to": clean_to, "subject": clean_subj, "body_snippet": clean_body[:240]},
        }
        if request_decision:
            did, derr = _harness_decision_create(
                f"Send AitherMail to {clean_to}",
                f"Subject: {clean_subj}\n{clean_body[:160]}",
                dedupe_key,
                home_dir,
            )
            if did:
                resp["decision_id"] = did
            else:
                resp["decision_error"] = derr
        return resp

    # Step 2: verify proof (fail-closed -> 403 on any mismatch/reuse/unapproved)
    approved_via = ""
    if confirm_token:
        if not confirm:
            return {"ok": False, "http_status": 403, "error": "confirm_required"}
        with _MAIL_LOCK:
            rec = _MAIL_TOKENS.get(confirm_token)
            if not rec or rec.get("used"):
                return {"ok": False, "http_status": 403, "error": "invalid_or_used_token"}
            rec["used"] = True
            if now > rec["expires"]:
                return {"ok": False, "http_status": 403, "error": "token_expired"}
            if rec["digest"] != digest:
                return {"ok": False, "http_status": 403, "error": "token_payload_mismatch"}
        approved_via = "token"
    else:
        ok_d, derr = _harness_decision_verify(decision_id, dedupe_key, home_dir)
        if not ok_d:
            return {"ok": False, "http_status": 403, "error": derr}
        approved_via = "decision"

    base = _clean_url(mail_url) or _clean_url(os.environ.get("AITHERMAIL_URL")) or DEFAULT_AITHERMAIL_URL
    receipt = {
        "to": clean_to,
        "subject": clean_subj,
        "approved_via": approved_via,
        "decision_id": decision_id or "",
        "approved_at": _now_iso(),
    }
    r = _http(
        "POST",
        f"{base}/api/mail/send",
        home_dir,
        payload={"to": clean_to, "subject": clean_subj, "body": clean_body},
        timeout=4.0,
    )
    if r["status"] in (200, 201, 202):
        return {"ok": True, "http_status": 200, "sent": True, "receipt": receipt, "response": r.get("body")}
    return {
        "ok": False,
        "http_status": 503 if r["status"] is None else int(r["status"]),
        "sent": False,
        "retryable": r["status"] is None,
        "error": "aithermail_offline" if r["status"] is None else (r.get("error") or f"HTTP {r['status']}"),
        "receipt": receipt,
    }


def a2a_delegate(
    agent: str,
    prompt: str,
    workspace: str = "default",
    deal_id: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Delegate a specialist task (@atlas, @demi, @lyra, @iris, salescompel-agent), persist A2A bead for BeadSpace."""
    home_dir = _home(home)
    clean_agent = _clean_text(agent, 64)
    clean_prompt = _clean_text(prompt, 4000)
    clean_ws = _clean_text(workspace or "default", 64) or "default"
    if not clean_agent or not clean_prompt:
        return {"ok": False, "error": "agent and prompt are required"}
    if not re.match(r"^@?[A-Za-z0-9._-]{2,60}$", clean_agent):
        return {"ok": False, "error": "invalid_agent_handle"}

    tid = _new_id("a2a")
    now = _now_iso()
    status = "queued_local"
    reply = ""

    # Best-effort live dispatch to local awsh-agent (:10001/chat), with instant local :10000 fallback
    agent_base = _clean_url(os.environ.get("AWSH_AGENT_URL")) or DEFAULT_AWSH_AGENT_URL
    tok_p = home_dir / ".aither" / "daemon-token"
    tok = tok_p.read_text(encoding="utf-8", errors="ignore").strip() if tok_p.is_file() else ""
    if tok:
        r = _http(
            "POST",
            f"{agent_base}/chat",
            home_dir,
            payload={"message": f"[A2A delegate -> {clean_agent} | ws={clean_ws}] {clean_prompt}", "session_id": f"a2a-{tid}"},
            headers={"X-Aither-Local-Token": tok, "Authorization": f"Bearer {tok}"},
            timeout=6.0,
        )
        if r["status"] in (200, 201) and isinstance(r.get("body"), dict):
            reply = str(r["body"].get("reply") or r["body"].get("response") or r["body"].get("text") or "").strip()[:1200]
            if reply:
                status = "dispatched"

    if status != "dispatched":
        llm_base = _clean_url(os.environ.get("AWZEAL_URL")) or "http://127.0.0.1:10000"
        lr = _http(
            "POST",
            f"{llm_base}/v1/chat/completions",
            home_dir,
            payload={
                "model": "default",
                "messages": [
                    {"role": "system", "content": f"You are {clean_agent}, a specialist agent in AitherOS (workspace: {clean_ws}). Reply concisely with your immediate action plan or answer."},
                    {"role": "user", "content": clean_prompt},
                ],
                "max_tokens": 220,
                "temperature": 0.2,
            },
            timeout=12.0,
        )
        if lr["status"] == 200 and isinstance(lr.get("body"), dict):
            choices = lr["body"].get("choices") or []
            if choices and isinstance(choices[0], dict):
                msg = choices[0].get("message") or {}
                reply = str(msg.get("content") or "").strip()[:1200]
                if reply:
                    status = "dispatched"

    try:
        with _LEDGER_LOCK:
            conn = _ledger(home_dir)
            try:
                conn.execute(
                    "INSERT INTO a2a_tasks (id, agent, prompt, workspace, status, reply, deal_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (tid, clean_agent, clean_prompt, clean_ws, status, reply, _clean_text(deal_id, 80), now, now),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:
        return {"ok": False, "error": f"ledger error: {exc}"}

    bead = {
        "id": f"a2a:{tid}",
        "title": f"{clean_agent}: {clean_prompt[:64]}",
        "cluster": "a2a:workforce",
        "status": "in_progress" if status == "dispatched" else "open",
        "assignee": clean_agent,
        "createdAt": now,
        "source": "a2a",
        "kind": "a2a_task",
    }
    return {
        "ok": True,
        "task_id": tid,
        "agent": clean_agent,
        "prompt": clean_prompt,
        "workspace": clean_ws,
        "status": status,
        "reply": reply,
        "bead": bead,
    }


def skydive_dispatch(
    target: str = "awdive",
    task: str = "",
    url: str = "",
    mode: str = "guide",
    home: Optional[Any] = None,
    awdive_url: Optional[str] = None,
    obscura_url: Optional[str] = None,
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Unified computer-use dispatch: `awdive` (local Wayland :9452) vs `skydive` (4B-Omni + Obscura :3000)."""
    home_dir = _home(home)
    tgt = str(target or "awdive").strip().lower()
    clean_task = _clean_text(task, 1000)
    clean_mode = mode if mode in ("guide", "drive", "observe", "background", "dry-run") else "guide"
    if tgt not in ("awdive", "skydive"):
        return {"ok": False, "target": tgt, "error": "target must be 'awdive' or 'skydive'"}

    if tgt == "awdive":
        base = _clean_url(awdive_url) or _clean_url(os.environ.get("AWDIVE_URL")) or DEFAULT_AWDIVE_URL
        h = _http("GET", f"{base}/health", home_dir, timeout=PROBE_TIMEOUT_S)
        reachable = h["status"] == 200
        if not clean_task and clean_mode != "observe":
            return {
                "ok": True,
                "target": "awdive",
                "task": "",
                "url": base,
                "engine": "awdive",
                "mode": clean_mode,
                "reachable": reachable,
                "dispatched": False,
                "result": h.get("body") if isinstance(h.get("body"), dict) else {},
                "error": "" if reachable else (h.get("error") or "awdive_offline"),
            }
        if not reachable:
            return {"ok": False, "target": "awdive", "task": clean_task, "url": base, "engine": "awdive", "mode": clean_mode, "reachable": False, "dispatched": False, "error": h.get("error") or "awdive_offline"}
        if clean_mode == "observe":
            r = _http("GET", f"{base}/observe", home_dir, timeout=4.0)
        else:
            endpoint = f"{base}/guide" if clean_mode == "guide" else f"{base}/drive"
            payload: Dict[str, Any] = {"goal": clean_task, "mode": clean_mode}
            if isinstance(context, dict) and context:
                payload["context"] = dict(context)
            r = _http("POST", endpoint, home_dir, payload=payload, timeout=4.0)
        ok_d = r["status"] in (200, 201, 202)
        return {
            "ok": ok_d,
            "target": "awdive",
            "task": clean_task,
            "url": base,
            "engine": "awdive",
            "mode": clean_mode,
            "reachable": True,
            "dispatched": ok_d,
            "result": r.get("body") if isinstance(r.get("body"), dict) else {},
            "error": "" if ok_d else (r.get("error") or f"HTTP {r['status']}"),
        }

    # target == "skydive" (AitherBits-4B-v3 MolmoWeb2 + Obscura sandboxed browser)
    model_dir = Path(os.environ.get("AWZEAL_MODEL_DIR") or (home_dir / ".local" / "share" / "awnix" / "models"))
    skydive_gguf = (model_dir / "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf").is_file()
    molmo_lora = (model_dir / "AitherBits-4B-v3-MolmoWeb2-LoRA.gguf").is_file()
    explicit_url = str(url or "").strip()
    target_url = explicit_url
    if not target_url and clean_task:
        m_url = re.search(r"https?://[^\s\"'<>]+", clean_task)
        if m_url:
            target_url = m_url.group(0)
        else:
            low = clean_task.lower()
            if "fairies.space" in low:
                target_url = "https://fairies.space"
            elif "aitherium" in low:
                target_url = "https://aitherium.com"
            elif "github" in low:
                target_url = "https://github.com"
            elif "arxiv" in low:
                target_url = "https://arxiv.org"
            else:
                target_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote_plus(clean_task[:120])}"

    ob_st = obscura_status_and_task(url=target_url, action=("extract_text" if target_url else "status"), home=home_dir, obscura_url=obscura_url)
    dispatched = bool(target_url and ob_st.get("ok"))
    ground_plan = ""
    if dispatched and clean_task:
        llm_base = _clean_url(os.environ.get("AWZEAL_URL")) or "http://127.0.0.1:10000"
        page_ctx = str(ob_st.get("text") or "")[:1200]
        gr = _http(
            "POST",
            f"{llm_base}/v1/chat/completions",
            home_dir,
            payload={
                "model": "default",
                "messages": [
                    {"role": "system", "content": "You are AitherSkyDive (4B-Omni + Obscura browser agent). Given the user goal and extracted page text, return a crisp 2-3 bullet action summary or answer."},
                    {"role": "user", "content": f"Goal: {clean_task}\nURL: {target_url}\nPage excerpt:\n{page_ctx}"},
                ],
                "max_tokens": 180,
                "temperature": 0.1,
            },
            timeout=10.0,
        )
        if gr["status"] == 200 and isinstance(gr.get("body"), dict):
            ch = gr["body"].get("choices") or []
            if ch and isinstance(ch[0], dict):
                ground_plan = str((ch[0].get("message") or {}).get("content") or "").strip()[:800]

    return {
        "ok": True if (not explicit_url or dispatched) else False,
        "target": "skydive",
        "task": clean_task,
        "url": target_url or ob_st.get("url") or DEFAULT_OBSCURA_URL,
        "engine": "skydive-4b-omni+obscura",
        "reachable": bool(ob_st.get("reachable")),
        "dispatched": dispatched,
        "model_ready": skydive_gguf,
        "molmoweb2_lora_ready": molmo_lora,
        "result": {
            "obscura_session": bool(ob_st.get("session_active")),
            "text_preview": str(ob_st.get("text") or "")[:500],
            "links_count": len(ob_st.get("links") or []),
            "grounding_plan": ground_plan,
        },
        "error": str(ob_st.get("error") or ""),
    }


# ── M7: Proton Sovereign Suite (Mail/Bridge, Pass SoD, Drive Escrow, VPN, Lumo) ──

def _strip_ansi(text: Any) -> str:
    return _ANSI_RE.sub("", str(text or "")).strip()


def _tcp_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _which_in(name: str, home_dir: Path) -> str:
    cand = home_dir / ".local" / "bin" / name
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return shutil.which(name) or ""


def _proton_env(home_dir: Path) -> Dict[str, str]:
    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    lb = str(home_dir / ".local" / "bin")
    if lb not in env.get("PATH", "").split(":"):
        env["PATH"] = f"{lb}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
    env["NO_COLOR"] = "1"
    return env


def _proton_defaults() -> Dict[str, Any]:
    return {
        "mirror_vault": "AitherSecrets-Mirror",
        "breakglass_vault": "Aither-Breakglass",
        "escrow_dir": "/my-files/AitherEscrow",
        "drive_credentials_store": "pass",
        "pat_rotation_days": 90,
        "rke004_enabled": False,
        "sk004_enabled": False,
        "lumo_enabled": False,
        "lumo_default_model": "lumo-max",
        "lumo_base_url": "https://lumo-api.proton.me/v1",
    }


def _read_proton_settings_file(home_dir: Path) -> Tuple[Path, bool, Dict[str, Any]]:
    cfg_path = home_dir / ".aither" / "proton.json"
    defaults = _proton_defaults()
    raw = _read_json(cfg_path)
    present = cfg_path.is_file()
    if raw:
        for k in defaults:
            if k in raw:
                defaults[k] = raw[k]
    return cfg_path, present, defaults


def _looks_like_secret(val: Any) -> bool:
    s = str(val or "").strip()
    if not s:
        return False
    for pat in _SECRET_VALUE_PATTERNS:
        if pat.search(s):
            return True
    return False


def _sanitize_doctor_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    checks = []
    for chk in (doc.get("checks") or []):
        if isinstance(chk, dict):
            checks.append({
                "name": str(chk.get("name") or ""),
                "status": str(chk.get("status") or "unknown"),
                "detail": _strip_ansi(chk.get("detail") or "")[:240],
            })
    return {
        "ok": bool(doc.get("ok")),
        "status": str(doc.get("status") or ("ok" if doc.get("ok") else "fail")),
        "checks": checks,
        "warnings": [_strip_ansi(w)[:240] for w in (doc.get("warnings") or [])],
        "errors": [_strip_ansi(e)[:240] for e in (doc.get("errors") or [])],
    }


def _run_awsettings_proton(args: List[str], home_dir: Path, timeout: float = 8.0) -> Tuple[bool, Dict[str, Any], str]:
    bin_path = _which_in("awsettings", home_dir)
    if not bin_path:
        return False, {}, "awsettings_not_installed"
    try:
        r = subprocess.run(
            [bin_path, "proton", *args],
            env=_proton_env(home_dir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, {}, "awsettings_timeout"
    except Exception as exc:
        return False, {}, str(exc)[:200]
    raw = (r.stdout or "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return r.returncode == 0, parsed, _strip_ansi(r.stderr or "")[:200]
        except Exception:
            pass
    return r.returncode == 0, {}, _strip_ansi(r.stderr or r.stdout or f"exit {r.returncode}")[:200]


def _detect_proton_vpn(home_dir: Path) -> Dict[str, Any]:
    cli = _which_in("protonvpn-cli", home_dir) or _which_in("protonvpn", home_dir)
    iface = ""
    try:
        net_dir = Path("/sys/class/net")
        if net_dir.is_dir():
            for p in sorted(net_dir.iterdir()):
                if "proton" in p.name.lower() or p.name.lower().startswith("pvpn"):
                    iface = p.name
                    break
    except OSError:
        pass
    return {"cli_installed": bool(cli), "interface": iface, "connected": bool(iface)}


def _detect_proton_packs(home_dir: Path) -> Dict[str, Dict[str, Any]]:
    packs: Dict[str, Dict[str, Any]] = {
        "proton_suite": {"installed": False, "version": "2.0.0", "status": "available"},
        "proton_dev": {"installed": False, "version": "1.0.0", "status": "available"},
    }
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import awnix_extensions_api as ext  # type: ignore

        inv = ext.list_extensions(kind="all", query="proton", home=home_dir)
        for item in inv.get("items") or []:
            iid = str(item.get("id") or "").lower()
            if iid == "proton-suite":
                packs["proton_suite"] = {
                    "installed": bool(item.get("installed")),
                    "version": str(item.get("version") or "2.0.0"),
                    "status": str(item.get("status") or "available"),
                }
            elif iid == "proton-dev":
                packs["proton_dev"] = {
                    "installed": bool(item.get("installed")),
                    "version": str(item.get("version") or "1.0.0"),
                    "status": str(item.get("status") or "available"),
                }
    except Exception:
        pass
    return packs


def _filter_pass_vaults(raw_vaults: Any, breakglass_vault: str) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Return metadata-only vault entries, hard-excluding breakglass_vault and any *breakglass* vault."""
    bg_low = str(breakglass_vault or "Aither-Breakglass").strip().lower()
    items = raw_vaults if isinstance(raw_vaults, list) else (
        raw_vaults.get("vaults") if isinstance(raw_vaults, dict) and isinstance(raw_vaults.get("vaults"), list) else []
    )
    safe: List[Dict[str, Any]] = []
    excluded: List[str] = [breakglass_vault or "Aither-Breakglass"]
    for v in items:
        if isinstance(v, str):
            name = v.strip()
            vid = name
            icnt = None
        elif isinstance(v, dict):
            name = str(v.get("name") or v.get("title") or "").strip()
            vid = str(v.get("vault_id") or v.get("id") or v.get("share_id") or name).strip()
            icnt = v.get("item_count") if isinstance(v.get("item_count"), int) else None
        else:
            continue
        if not name:
            continue
        low = name.lower()
        if low == bg_low or "breakglass" in low:
            if name not in excluded:
                excluded.append(name)
            continue
        entry: Dict[str, Any] = {"id": vid, "name": name}
        if icnt is not None:
            entry["item_count"] = icnt
        safe.append(entry)
    return safe, excluded


def get_proton_status(home: Optional[Any] = None, *, force_refresh: bool = False) -> Dict[str, Any]:
    """Unified Proton Sovereign Suite status (3s cache, non-blocking, zero raw secrets)."""
    home_dir = _home(home)
    cache_key = str(home_dir)
    now = time.monotonic()
    with _PROTON_LOCK:
        hit = _PROTON_CACHE.get(cache_key)
        if hit and not force_refresh and (now - hit[0]) < STATUS_TTL_S:
            return json.loads(json.dumps(hit[1]))

    cfg_path, cfg_present, settings = _read_proton_settings_file(home_dir)
    aw_ok, aw_status, _aw_err = _run_awsettings_proton(["status", "--json"], home_dir, timeout=6.0)
    _doc_ok, aw_doctor, _doc_err = _run_awsettings_proton(["doctor", "--json"], home_dir, timeout=6.0)

    if aw_status and isinstance(aw_status.get("settings"), dict):
        for k in settings:
            if k in aw_status["settings"]:
                settings[k] = aw_status["settings"][k]
    cfg_meta = aw_status.get("config") if isinstance(aw_status.get("config"), dict) else {
        "path": str(cfg_path), "present": cfg_present, "errors": [],
    }
    mirror_v = str(settings.get("mirror_vault") or "AitherSecrets-Mirror")
    bg_v = str(settings.get("breakglass_vault") or "Aither-Breakglass")
    sod_ok = bool(mirror_v.strip()) and bool(bg_v.strip()) and mirror_v.strip().lower() != bg_v.strip().lower()
    vault_sep = aw_status.get("vault_separation") if isinstance(aw_status.get("vault_separation"), dict) else {
        "ok": sod_ok,
        "mirror_vault": mirror_v,
        "breakglass_vault": bg_v,
        "detail": f"{mirror_v} != {bg_v}" if sod_ok else "SoD violation: mirror_vault == breakglass_vault",
    }

    raw_pass = aw_status.get("pass_cli") if isinstance(aw_status.get("pass_cli"), dict) else {}
    pass_bin = _which_in("pass-cli", home_dir)
    pass_cli = {
        "installed": bool(raw_pass.get("installed")) if "installed" in raw_pass else bool(pass_bin),
        "version": str(raw_pass.get("version") or ""),
        "authenticated": bool(raw_pass.get("authenticated", False)),
        "email": str(raw_pass.get("email") or ""),
        "error": _strip_ansi(raw_pass.get("error") or "")[:240],
    }

    raw_drive = aw_status.get("proton_drive") if isinstance(aw_status.get("proton_drive"), dict) else {}
    drive_bin = _which_in("proton-drive", home_dir)
    proton_drive = {
        "installed": bool(raw_drive.get("installed")) if "installed" in raw_drive else bool(drive_bin),
        "version": str(raw_drive.get("version") or ""),
        "error": _strip_ansi(raw_drive.get("error") or "")[:240],
    }

    raw_cs = aw_status.get("credentials_store") if isinstance(aw_status.get("credentials_store"), dict) else {}
    credentials_store = {
        "configured": str(raw_cs.get("configured") or settings.get("drive_credentials_store") or "pass"),
        "ready": bool(raw_cs.get("ready", False)),
        "pass_installed": bool(raw_cs.get("pass_installed", bool(_which_in("pass", home_dir)))),
        "pass_version": str(raw_cs.get("pass_version") or ""),
    }

    mail_url = _clean_url(os.environ.get("AITHERMAIL_URL")) or DEFAULT_AITHERMAIL_URL
    mail_parsed = urllib.parse.urlparse(mail_url)
    mail_up = _tcp_open(mail_parsed.hostname or "127.0.0.1", mail_parsed.port or 8205, timeout=0.25)
    imap_up = _tcp_open("127.0.0.1", 1143, timeout=0.2)
    smtp_up = _tcp_open("127.0.0.1", 1025, timeout=0.2)
    mail_info = {
        "aithermail_url": mail_url,
        "aithermail_up": mail_up,
        "bridge_imap_up": imap_up,
        "bridge_smtp_up": smtp_up,
        "proton_mail_bin": _which_in("proton-mail", home_dir),
        "awnix_proton_mail_bin": _which_in("awnix-proton-mail", home_dir),
    }

    vpn_info = _detect_proton_vpn(home_dir)
    doctor = _sanitize_doctor_doc(aw_doctor) if aw_doctor else {
        "ok": bool(sod_ok and pass_cli["installed"] and proton_drive["installed"]),
        "status": "ok" if (sod_ok and pass_cli["authenticated"]) else "warn",
        "checks": [
            {"name": "vault_separation", "status": "ok" if sod_ok else "fail", "detail": str(vault_sep.get("detail") or "")},
        ],
        "warnings": [],
        "errors": [],
    }

    payload = {
        "ok": True,
        "config": {"path": str(cfg_meta.get("path") or cfg_path), "present": bool(cfg_meta.get("present")), "errors": list(cfg_meta.get("errors") or [])},
        "settings": settings,
        "vault_separation": vault_sep,
        "pass_cli": pass_cli,
        "proton_drive": proton_drive,
        "credentials_store": credentials_store,
        "mail": mail_info,
        "vpn": vpn_info,
        "calendar": {"web_url": "https://calendar.proton.me", "bridge_available": bool(imap_up or mail_up)},
        "lumo": {
            "enabled": bool(settings.get("lumo_enabled")),
            "default_model": str(settings.get("lumo_default_model") or "lumo-max"),
            "base_url": str(settings.get("lumo_base_url") or "https://lumo-api.proton.me/v1"),
        },
        "packs": _detect_proton_packs(home_dir),
        "doctor": doctor,
        "checked_at": _now_iso(),
    }
    with _PROTON_LOCK:
        _PROTON_CACHE[cache_key] = (time.monotonic(), payload)
    return json.loads(json.dumps(payload))


def update_proton_setting(key: str, value: Any, home: Optional[Any] = None) -> Dict[str, Any]:
    """Allowlisted Proton setting update (`awsettings proton set`), rejecting secret shapes & SoD violations."""
    home_dir = _home(home)
    raw_k = str(key or "").strip().lower()
    if raw_k.startswith("proton."):
        raw_k = raw_k[len("proton."):]

    # Hard SoD refusal on vault keys or any value referencing breakglass
    if raw_k in ("mirror_vault", "breakglass_vault"):
        return {"ok": False, "http_status": 403, "key": raw_k, "error": "sod_violation: vault separation keys cannot be modified via UI"}
    if "breakglass" in str(value or "").lower():
        return {"ok": False, "http_status": 403, "key": raw_k, "error": "sod_violation: breakglass vault cannot be referenced"}

    if raw_k not in PROTON_ALLOWED_SETTINGS:
        return {
            "ok": False,
            "http_status": 400,
            "key": raw_k,
            "error": f"setting_not_allowed (allowed: {', '.join(sorted(PROTON_ALLOWED_SETTINGS))})",
        }

    if _looks_like_secret(value):
        return {"ok": False, "http_status": 400, "key": raw_k, "error": "secret_shape_rejected: never store secrets in proton settings"}

    kind = PROTON_ALLOWED_SETTINGS[raw_k]
    coerced: Any = value
    if kind == "bool":
        if isinstance(value, bool):
            coerced = value
        elif isinstance(value, str) and value.strip().lower() in ("true", "1", "yes", "on"):
            coerced = True
        elif isinstance(value, str) and value.strip().lower() in ("false", "0", "no", "off"):
            coerced = False
        else:
            return {"ok": False, "http_status": 400, "key": raw_k, "error": "boolean value required"}
    elif kind == "int":
        try:
            coerced = int(value)
        except (TypeError, ValueError):
            return {"ok": False, "http_status": 400, "key": raw_k, "error": "integer value required"}
        if coerced < 7 or coerced > 365:
            return {"ok": False, "http_status": 400, "key": raw_k, "error": "pat_rotation_days must be 7..365"}
    elif kind == "path":
        coerced = str(value or "").strip()
        if not coerced.startswith("/") or ".." in coerced or len(coerced) > 160:
            return {"ok": False, "http_status": 400, "key": raw_k, "error": "escrow_dir must be a clean absolute path without '..'"}
    else:
        coerced = str(value or "").strip()
        if not coerced or len(coerced) > 80 or not re.match(r"^[A-Za-z0-9._:/-]+$", coerced):
            return {"ok": False, "http_status": 400, "key": raw_k, "error": "invalid setting value"}

    # Verify SoD still holds in current config before mutating
    cfg_path, _present, cur = _read_proton_settings_file(home_dir)
    if str(cur.get("mirror_vault") or "").strip().lower() == str(cur.get("breakglass_vault") or "").strip().lower():
        return {"ok": False, "http_status": 403, "key": raw_k, "error": "sod_violation: mirror_vault equals breakglass_vault"}

    cli_val = json.dumps(coerced) if isinstance(coerced, (bool, int)) else str(coerced)
    aw_bin = _which_in("awsettings", home_dir)
    if aw_bin:
        ok_s, _doc, err_s = _run_awsettings_proton(["set", raw_k, cli_val], home_dir, timeout=6.0)
        if not ok_s:
            low_e = err_s.lower()
            code = 403 if "sod" in low_e or "breakglass" in low_e else 400
            return {"ok": False, "http_status": code, "key": raw_k, "error": err_s or "awsettings_set_failed"}
    else:
        # Clean atomic fallback when awsettings isn't installed in isolated homes
        cur[raw_k] = coerced
        _write_secret(cfg_path, json.dumps(cur, indent=2) + "\n", mode=0o600)

    with _PROTON_LOCK:
        _PROTON_CACHE.pop(str(home_dir), None)
    _p, _pr, updated = _read_proton_settings_file(home_dir)
    return {"ok": True, "http_status": 200, "key": raw_k, "value": coerced, "settings": updated}


def proton_pass_vaults(home: Optional[Any] = None) -> Dict[str, Any]:
    """Metadata-only Proton Pass vault list, hard-excluding Aither-Breakglass and never returning secrets."""
    home_dir = _home(home)
    _p, _pr, settings = _read_proton_settings_file(home_dir)
    bg_vault = str(settings.get("breakglass_vault") or "Aither-Breakglass")
    pcli = _which_in("pass-cli", home_dir)
    if not pcli:
        return {"ok": True, "authenticated": False, "auth_required": True, "vaults": [], "excluded_vaults": [bg_vault], "error": "pass-cli not installed"}
    env = _proton_env(home_dir)
    env["GPG_TTY"] = ""
    env["DISPLAY"] = ""
    env["WAYLAND_DISPLAY"] = ""
    try:
        r = subprocess.run(
            [pcli, "vault", "list", "--output", "json"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=6.0,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": True,
            "authenticated": False,
            "auth_required": True,
            "vaults": [],
            "excluded_vaults": [bg_vault],
            "error": "Proton Pass sign-in required",
        }
    except Exception as exc:
        return {"ok": False, "authenticated": False, "auth_required": True, "vaults": [], "excluded_vaults": [bg_vault], "error": str(exc)[:200]}

    out_txt = (r.stdout or "").strip()
    err_txt = _strip_ansi(r.stderr or out_txt)[:240]
    if r.returncode != 0:
        low_err = err_txt.lower()
        unauth = any(
            tok in low_err
            for tok in (
                "authenticated",
                "no session",
                "login",
                "auth",
                "keyring",
                "encryption key",
                "secret service",
                "dbus",
                "quotaexceeded",
                "credential",
                "locked",
                "not signed",
                "pinentry",
                "store",
                "session",
            )
        )
        return {
            "ok": True if unauth else False,
            "authenticated": False,
            "auth_required": True,
            "vaults": [],
            "excluded_vaults": [bg_vault],
            "error": "Proton Pass sign-in or unlocked keyring required" if unauth else err_txt,
        }
    try:
        parsed = json.loads(out_txt) if out_txt else []
    except Exception:
        parsed = []
    vaults, excluded = _filter_pass_vaults(parsed, bg_vault)
    return {"ok": True, "authenticated": True, "auth_required": False, "vaults": vaults, "excluded_vaults": excluded}


def proton_drive_list(path: Optional[str] = None, home: Optional[Any] = None) -> Dict[str, Any]:
    """List Proton Drive escrow/folder contents via `proton-drive filesystem list` (honest auth_required if logged out)."""
    home_dir = _home(home)
    _p, _pr, settings = _read_proton_settings_file(home_dir)
    target = str(path or settings.get("escrow_dir") or "/my-files/AitherEscrow").strip()
    if ".." in target or not target.startswith("/"):
        return {"ok": False, "http_status": 400, "authenticated": False, "auth_required": False, "path": target, "entries": [], "error": "invalid_path"}

    dbin = _which_in("proton-drive", home_dir)
    if not dbin:
        return {"ok": True, "authenticated": False, "auth_required": True, "path": target, "entries": [], "error": "proton-drive not installed"}
    env = _proton_env(home_dir)
    env["GPG_TTY"] = ""
    env["DISPLAY"] = ""
    env["WAYLAND_DISPLAY"] = ""
    try:
        r = subprocess.run(
            [dbin, "filesystem", "list", target],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=2.5,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": True,
            "authenticated": False,
            "auth_required": True,
            "path": target,
            "entries": [],
            "error": "Proton Drive sign-in required",
        }
    except Exception as exc:
        return {"ok": False, "authenticated": False, "auth_required": True, "path": target, "entries": [], "error": str(exc)[:200]}

    out_txt = _strip_ansi(r.stdout or "")
    err_txt = _strip_ansi(r.stderr or out_txt)[:240]
    if r.returncode != 0:
        unauth = any(
            tok in err_txt.lower()
            for tok in (
                "login",
                "auth",
                "session",
                "credential",
                "gpg",
                "not signed",
                "pinentry",
                "store",
                "keyring",
                "secret service",
                "dbus",
                "quotaexceeded",
                "locked",
            )
        )
        return {
            "ok": True if unauth else False,
            "authenticated": False,
            "auth_required": True,
            "path": target,
            "entries": [],
            "error": "Proton Drive sign-in required" if unauth else err_txt,
        }
    entries: List[Dict[str, Any]] = []
    for ln in out_txt.splitlines():
        s = ln.strip()
        if not s or s.lower().startswith(("name ", "----")):
            continue
        is_dir = s.endswith("/")
        entries.append({"name": s.rstrip("/"), "type": "folder" if is_dir else "file"})
    return {"ok": True, "authenticated": True, "auth_required": False, "path": target, "entries": entries[:200]}


def proton_mail_inbox(
    limit: int = 15,
    query: str = "",
    home: Optional[Any] = None,
    mail_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Query live AitherMail (:8205) inbox/search; returns honest `offline` when unreachable (never fabricates mail)."""
    home_dir = _home(home)
    base = _clean_url(mail_url) or _clean_url(os.environ.get("AITHERMAIL_URL")) or DEFAULT_AITHERMAIL_URL
    lim = max(1, min(100, int(limit or 15)))
    q = str(query or "").strip()
    qs = f"?limit={lim}" + (f"&q={urllib.parse.quote(q)}" if q else "")
    for ep in (f"/api/mail/inbox{qs}", f"/api/messages{qs}"):
        r = _http("GET", f"{base}{ep}", home_dir, timeout=PROBE_TIMEOUT_S)
        if r["status"] is None:
            return {"ok": True, "online": False, "status": "offline", "url": base, "messages": [], "count": 0, "error": r.get("error") or "aithermail_offline"}
        if r["status"] == 200:
            msgs = _rest_list(r.get("body"), "messages")[:lim]
            return {"ok": True, "online": True, "status": "ok", "url": base, "messages": msgs, "count": len(msgs)}
    return {"ok": True, "online": False, "status": "offline", "url": base, "messages": [], "count": 0, "error": "aithermail_unavailable"}


def proton_doctor_run(home: Optional[Any] = None) -> Dict[str, Any]:
    """Fresh uncached `awsettings proton doctor --json` execution."""
    home_dir = _home(home)
    with _PROTON_LOCK:
        _PROTON_CACHE.pop(str(home_dir), None)
    _ok_cli, raw_doc, err = _run_awsettings_proton(["doctor", "--json"], home_dir, timeout=8.0)
    if raw_doc:
        san = _sanitize_doctor_doc(raw_doc)
        return {**san, "ok": True, "doctor_ok": san["ok"], "checked_at": _now_iso()}
    st = get_proton_status(home=home_dir, force_refresh=True)
    doc = st.get("doctor") or {}
    return {
        "ok": True,
        "doctor_ok": bool(doc.get("ok")),
        "status": str(doc.get("status") or "warn"),
        "checks": list(doc.get("checks") or []),
        "warnings": list(doc.get("warnings") or []),
        "errors": list(doc.get("errors") or ([err] if err else [])),
        "checked_at": _now_iso(),
    }


# ── self-test & CLI ──────────────────────────────────────────────────────────

def _self_test() -> int:
    import tempfile

    saved_nexus = os.environ.get("AITHER_NEXUS_URL")
    os.environ["AITHER_NEXUS_URL"] = "http://127.0.0.1:9"  # discard port: Nexus sync must fail soft
    try:
        with tempfile.TemporaryDirectory(prefix="awnix-ent-") as td:
            h = Path(td)
            st = get_enterprise_status("https://127.0.0.1:9", "http://127.0.0.1:9", home=h)
            assert st["ok"] and st["mode"] == "local-sovereign-ledger", st
            assert st["zeroauthy"]["reachable"] is False and st["session"]["active"] is False, st
            assert st["ledger"]["exists"] is False, st
            empty = salescompel_list_deals(home=h)
            assert empty["ok"] and empty["count"] == 0, empty
            assert salescompel_create_deal({"name": ""}, home=h)["ok"] is False
            assert salescompel_create_deal({"name": "X", "stage": "bogus"}, home=h)["ok"] is False
            assert salescompel_create_deal({"name": "X", "amount": -5}, home=h)["ok"] is False
            c = salescompel_create_deal({"name": "Pilot", "account_name": "Example Co", "amount": "1,200", "stage": "Proposal/Price Quote"}, home=h)
            assert c["ok"] and c["deal"]["stage"] == "proposal" and c["deal"]["amount"] == 1200.0, c
            assert c["deal"]["account_name"] == "Example Co" and c["nexus_synced"] is False, c
            u = salescompel_update_deal(c["deal"]["id"], {"stage": "closed won"}, home=h)
            assert u["ok"] and u["deal"]["stage"] == "closed_won" and u["deal"]["probability"] == 100, u
            assert salescompel_update_deal("missing", {"stage": "proposal"}, home=h)["ok"] is False
            csv_text = (
                "Id,Name,Account Name,Amount,StageName,CloseDate,Probability\n"
                "006A,Renewal,Example Co,5000,Negotiation/Review,2027-01-15,80\n"
                "006B,Expansion,Other Inc,7000,Weird Stage,2027-02-01,\n"
                ",,,,,,\n"
            )
            imp = salescompel_import_salesforce(csv_text, home=h)
            assert imp["ok"] and imp["deals_created"] == 2 and imp["accounts_created"] == 1 and imp["skipped"] == 1, imp
            assert imp["warnings"], imp
            imp2 = salescompel_import_salesforce([{"Id": "006A", "Name": "Renewal", "Amount": 6500, "StageName": "Closed Won"}], home=h)
            assert imp2["ok"] and imp2["deals_updated"] == 1 and imp2["deals_created"] == 0, imp2
            seed = salescompel_seed_demo(home=h)
            assert seed["ok"] and seed["deals_created"] == len(_DEMO_DEALS), seed
            assert salescompel_seed_demo(home=h)["already_seeded"] is True
            accts = salescompel_list_accounts(home=h)
            assert accts["ok"] and accts["count"] == 5, accts
            led = _ledger_path(h)
            assert (led.stat().st_mode & 0o777) == 0o600, oct(led.stat().st_mode)
            g = get_beadspace_enterprise_graph(home=h)
            assert g["ok"] and g["summary"]["deals"] == 8 and g["summary"]["accounts"] == 5, g["summary"]
            assert all({"id", "title", "cluster", "status"} <= set(n) for n in g["nodes"])
            assert any(e["kind"] == "owns" for e in g["edges"]) and not any(e["kind"] == "indexed" for e in g["edges"])
            assert provision_enterprise_demo_configs("Bad Org!", home=h)["ok"] is False
            plan = provision_enterprise_demo_configs("acme", home=h, dry_run=True)
            assert plan["ok"] and all(f["status"] in ("planned", "skipped_no_openssl") for f in plan["files"]), plan
            assert not (h / ".config" / "awnix" / "enterprise" / "acme").exists()
            prov = provision_enterprise_demo_configs("acme", home=h)
            assert prov["ok"], prov
            blob = json.dumps(prov)
            for secret_file in ("zeroauthy.env", "salescompel.env", "postgres-init.sql", "master.key"):
                p = h / ".config" / "awnix" / "enterprise" / "acme" / secret_file
                assert p.is_file() and (p.stat().st_mode & 0o777) == 0o600, (secret_file, oct(p.stat().st_mode))
            env_txt = (h / ".config" / "awnix" / "enterprise" / "acme" / "salescompel.env").read_text()
            for var in ("MIGRATION_DATABASE_URL=", "DATABASE_URL=", "AUTH_DATABASE_URL="):
                assert var in env_txt
            pw = env_txt.split("DATABASE_URL=postgres://acme_app:")[1].split("@")[0]
            assert pw and pw not in blob, "secret leaked into return value"
            unit = (h / ".config" / "systemd" / "user" / "aither-zeroauthy.service").read_text()
            assert "--pull=never" in unit and "%h/.config/awnix/enterprise/acme" in unit and str(h) not in unit
            again = provision_enterprise_demo_configs("acme", home=h)
            assert again["ok"] and all(f["status"] == "exists" for f in again["files"] if f["kind"] != "tls_cert" or f["status"] != "skipped_no_openssl"), again
            (h / ".config" / "awnix" / "enterprise" / "acme" / "zeroauthy.env").unlink()
            assert provision_enterprise_demo_configs("acme", home=h)["error"].startswith("partial_provision")

            # M4A + M5 checks (offline-safe, zero fabricated remote state)
            prop = create_aitherone_proposal(c["deal"]["id"], context="Board summary", home=h, aitherone_url="http://127.0.0.1:9")
            assert prop["ok"] and prop["aitherone_live"] is False and Path(prop["draft_path"]).is_file(), prop
            art = artcraft_status_and_render("isometric dark glass datacenter", lease_vram=True, dry_run=True, home=h, artcraft_url="http://127.0.0.1:9")
            assert art["ok"] and art["lease_yielded"] is True and art["lease_restored"] is True and art["render_submitted"] is False, art
            ob = obscura_status_and_task(action="status", home=h, obscura_url="http://127.0.0.1:9", awdesk_url="http://127.0.0.1:9")
            assert ob["ok"] and ob["reachable"] is False and ob["session_active"] is False, ob
            m1 = aithermail_send("buyer@example.com", "Proposal", "Hello team", home=h, mail_url="http://127.0.0.1:9")
            assert m1["http_status"] == 428 and m1["confirm_token"], m1
            m_nc = aithermail_send("buyer@example.com", "Proposal", "Hello team", confirm_token=m1["confirm_token"], confirm=False, home=h, mail_url="http://127.0.0.1:9")
            assert m_nc["http_status"] == 403, m_nc
            m2 = aithermail_send("buyer@example.com", "Proposal", "Hello team", confirm_token=m1["confirm_token"], confirm=True, home=h, mail_url="http://127.0.0.1:9")
            assert m2["http_status"] == 503 and m2["error"] == "aithermail_offline", m2
            m3 = aithermail_send("buyer@example.com", "Proposal", "Hello team", confirm_token=m1["confirm_token"], confirm=True, home=h, mail_url="http://127.0.0.1:9")
            assert m3["http_status"] == 403 and m3["error"] == "invalid_or_used_token", m3
            prev_awzeal = os.environ.get("AWZEAL_URL")
            os.environ["AWZEAL_URL"] = "http://127.0.0.1:9"
            try:
                a2a = a2a_delegate("@atlas", "Prepare Q2 architecture brief", workspace="acme", deal_id=c["deal"]["id"], home=h)
                assert a2a["ok"] and a2a["bead"]["cluster"] == "a2a:workforce", a2a
                g2 = get_beadspace_enterprise_graph(home=h)
                assert g2["summary"]["a2a_tasks"] == 1 and any(n["kind"] == "a2a_task" for n in g2["nodes"]), g2["summary"]
                sd = skydive_dispatch("skydive", task="Inspect CRM", home=h, obscura_url="http://127.0.0.1:9")
                assert sd["ok"] and sd["target"] == "skydive" and sd["reachable"] is False, sd
            finally:
                if prev_awzeal is None:
                    os.environ.pop("AWZEAL_URL", None)
                else:
                    os.environ["AWZEAL_URL"] = prev_awzeal

            # M7 Proton Suite checks (SoD, Breakglass exclusion, secret-shape rejection, offline honesty)
            ps = get_proton_status(home=h, force_refresh=True)
            assert ps["ok"] and ps["vault_separation"]["ok"] is True, ps
            assert update_proton_setting("lumo_enabled", True, home=h)["http_status"] == 200
            assert update_proton_setting("pat_rotation_days", 60, home=h)["http_status"] == 200
            assert update_proton_setting("unknown_key", "x", home=h)["http_status"] == 400
            assert update_proton_setting("lumo_default_model", "sk-live-secret1234567890", home=h)["http_status"] == 400
            assert update_proton_setting("escrow_dir", "/my-files/Aither-Breakglass", home=h)["http_status"] == 403
            assert update_proton_setting("mirror_vault", "Aither-Breakglass", home=h)["http_status"] == 403
            safe_v, excl_v = _filter_pass_vaults(
                [{"id": "v1", "name": "AitherSecrets-Mirror", "item_count": 4, "secret": "never"},
                 {"id": "v2", "name": "Aither-Breakglass", "item_count": 2},
                 {"id": "v3", "name": "Team-Breakglass-Backup"}],
                "Aither-Breakglass",
            )
            assert [v["name"] for v in safe_v] == ["AitherSecrets-Mirror"] and "secret" not in safe_v[0], safe_v
            assert "Aither-Breakglass" in excl_v and "Team-Breakglass-Backup" in excl_v, excl_v
            assert proton_drive_list("/my-files/../etc", home=h)["ok"] is False
            mi = proton_mail_inbox(home=h, mail_url="http://127.0.0.1:9")
            assert mi["ok"] and mi["online"] is False and mi["status"] == "offline" and mi["messages"] == [], mi
    finally:
        if saved_nexus is None:
            os.environ.pop("AITHER_NEXUS_URL", None)
        else:
            os.environ["AITHER_NEXUS_URL"] = saved_nexus
    print(json.dumps({"ok": True, "self_test": "awnix_enterprise_stack"}))
    return 0


def main(argv: List[str]) -> int:
    if "--self-test" in argv:
        return _self_test()
    if "--proton-json" in argv:
        print(json.dumps(get_proton_status(), indent=2))
        return 0
    if "--graph" in argv:
        print(json.dumps(get_beadspace_enterprise_graph(), indent=2))
        return 0
    if "--provision-dry-run" in argv:
        print(json.dumps(provision_enterprise_demo_configs(dry_run=True), indent=2))
        return 0
    if "--json" in argv:
        print(json.dumps(get_enterprise_status(), indent=2))
        return 0
    print(__doc__.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
