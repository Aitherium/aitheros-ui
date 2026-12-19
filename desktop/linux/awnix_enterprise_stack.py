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
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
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

    agents = _agent_summary()
    for name in agents["registered"]:
        nodes.append({
            "id": f"agent:{name}", "title": name, "cluster": "company:workforce",
            "status": "in_progress" if agents["inflight"] > 0 and len(agents["registered"]) == 1 else "open",
            "assignee": name, "source": agents["source"], "kind": "agent",
        })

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
        },
        "live": mode == "live-salescompel",
        "deals": len(deals),
        "accounts": len(accts),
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
