#!/usr/bin/env python3
"""awnix_workos_bridge — Local aw* Sovereign Bricks <-> FAIRIES Server WorkOS Parity Bridge.

Stdlib-only. Shared by the UprizeOS (:47940) loopback bridge so UprizeOS (Enterprise Workstation OS)
has live WorkOS parity with FAIRIES Server OS (`AitherIdentity` + `AitherSecrets` + `RBAC`) and
seamlessly falls back to local sovereign bricks (`awiam`, `awdit`, `awseal`, `awshare`, `awbac`,
`awpermit`) + a local SQLite store (`~/.local/share/awnix/workos-local.db`, mode 0600) when offline.

Modes (explicit on every response, never fabricated):
  fairies-live      FAIRIES Server AitherIdentity answered GET /v1/workos/status with HTTP 200.
  local-sovereign   Offline / standalone workstation mode backed by local aw* bricks + SQLite.

Security invariants:
  - Raw secret values are NEVER returned or logged by `get_secrets_metadata()`.
  - `awdit verify`, `awseal verify`, `awbac explain`, and `awpermit verify` preserve exit code 2
    ("unjudged" / "missing") as distinct from exit 0 ("verified"/"allow") and exit 1 ("tampered"/"deny").
  - Every public function returns a dict with `"ok"` and never raises.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

DEFAULT_FAIRIES_IDENTITY_URL = "http://127.0.0.1:8115"
DEFAULT_FAIRIES_SECRETS_URL = "http://127.0.0.1:8111"
DEFAULT_TENANT_ID = "default"
PROBE_TIMEOUT_S = 0.8
REST_TIMEOUT_S = 5.0
CLI_TIMEOUT_S = 10.0

VALID_PORTAL_INTENTS = frozenset({
    "sso",
    "dsync",
    "audit_logs",
    "log_streams",
    "domain_verification",
    "certificate_renewal",
})
VALID_SSO_TYPES = frozenset({"saml", "oidc", "SAML", "OIDC"})
LOCAL_BRICKS = ("awiam", "awdit", "awseal", "awshare", "awbac", "awpermit")

_TENANT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_DOMAIN_RE = re.compile(r"^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/+-]{0,127}$")
_EVENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_FIELD_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_HEX_KEY_RE = re.compile(r"^[0-9a-fA-F]{32,128}$")

# Allowlisted metadata keys for AitherSecrets responses — raw values are NEVER passed through.
_SECRET_METADATA_ALLOWLIST = frozenset({
    "name",
    "key",
    "scope",
    "scope_id",
    "version",
    "created_at",
    "updated_at",
    "rotated_at",
    "rotation_status",
    "rotation_days",
    "next_rotation_at",
    "driver",
    "tags",
    "description",
    "key_id",
    "source",
    "exists",
})
_SECRET_FORBIDDEN_KEYS = frozenset({
    "value",
    "secret",
    "secret_value",
    "plaintext",
    "raw",
    "password",
    "token",
    "private_key",
    "api_key",
    "data",
    "ciphertext",
})

_DB_LOCK = threading.RLock()


# ── paths, config & helpers ──────────────────────────────────────────────────

def _home(home: Optional[Any]) -> Path:
    if home:
        return Path(home).expanduser()
    env_home = os.environ.get("AWNIX_WORKOS_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser()
    return Path.home()


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _clean_url(raw: Any) -> str:
    val = str(raw or "").strip().rstrip("/")
    if not val:
        return ""
    parsed = urllib.parse.urlparse(val)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    return val


def _clean_tenant(raw: Any) -> str:
    val = str(raw or "").strip()
    if val and _TENANT_RE.fullmatch(val):
        return val
    return DEFAULT_TENANT_ID


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                return doc
    except Exception:
        pass
    return {}


def _workos_cfg(home_dir: Path) -> Dict[str, Any]:
    return _read_json(home_dir / ".config" / "awnix" / "workos" / "config.json")


def _resolve_server_url(server_url: Optional[str], home_dir: Path) -> str:
    cfg = _workos_cfg(home_dir)
    return (
        _clean_url(server_url)
        or _clean_url(os.environ.get("AWNIX_WORKOS_SERVER_URL"))
        or _clean_url(os.environ.get("AITHER_IDENTITY_URL"))
        or _clean_url(os.environ.get("FAIRIES_SERVER_URL"))
        or _clean_url(cfg.get("server_url"))
        or DEFAULT_FAIRIES_IDENTITY_URL
    )


def _resolve_secrets_url(secrets_url: Optional[str], home_dir: Path) -> str:
    cfg = _workos_cfg(home_dir)
    return (
        _clean_url(secrets_url)
        or _clean_url(os.environ.get("AWNIX_SECRETS_URL"))
        or _clean_url(os.environ.get("AITHER_SECRETS_URL"))
        or _clean_url(cfg.get("secrets_url"))
        or DEFAULT_FAIRIES_SECRETS_URL
    )


def _db_path(home_dir: Path) -> Path:
    return home_dir / ".local" / "share" / "awnix" / "workos-local.db"


def _awiam_store_path(home_dir: Path, store_path: Optional[Any] = None) -> Path:
    if store_path:
        return Path(store_path).expanduser()
    env = os.environ.get("AWNIX_AWIAM_STORE", "").strip()
    if env:
        return Path(env).expanduser()
    return home_dir / ".local" / "share" / "awnix" / "awiam" / "store.json"


def _awdit_log_path(home_dir: Path, log_path: Optional[Any] = None) -> Path:
    if log_path:
        return Path(log_path).expanduser()
    env = os.environ.get("AWNIX_AWDIT_LOG", "").strip()
    if env:
        return Path(env).expanduser()
    return home_dir / ".local" / "share" / "awnix" / "awdit" / "workos-audit.jsonl"


def _awbac_policy_path(home_dir: Path, policy_path: Optional[Any] = None) -> Path:
    if policy_path:
        return Path(policy_path).expanduser()
    env = os.environ.get("AWNIX_AWBAC_POLICY", "").strip()
    if env:
        return Path(env).expanduser()
    return home_dir / ".config" / "awnix" / "workos" / "awbac-policy.json"


def _awseal_key_path(home_dir: Path, key_path: Optional[Any] = None) -> Path:
    if key_path:
        return Path(key_path).expanduser()
    env = os.environ.get("AWNIX_AWSEAL_KEY", "").strip()
    if env:
        return Path(env).expanduser()
    default_aither = home_dir / ".aither" / "awseal" / "key.ed25519"
    if default_aither.is_file():
        return default_aither
    return home_dir / ".config" / "awnix" / "workos" / "awseal.key"


def _awshare_bundles_dir(home_dir: Path, bundles_dir: Optional[Any] = None) -> Path:
    if bundles_dir:
        return Path(bundles_dir).expanduser()
    env = os.environ.get("AWNIX_AWSHARE_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    return home_dir / ".local" / "share" / "awnix" / "awshare"


def _awpermit_dir(home_dir: Path, permits_dir: Optional[Any] = None) -> Path:
    if permits_dir:
        return Path(permits_dir).expanduser()
    env = os.environ.get("AWNIX_AWPERMIT_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    return home_dir / ".local" / "share" / "awnix" / "awpermit"


def _find_binary(name: str, home_dir: Optional[Path] = None) -> str:
    found = shutil.which(name)
    if found:
        return found
    for d in (
        (home_dir or Path.home()) / ".local" / "bin",
        Path.home() / ".local" / "bin",
        Path("/usr/local/bin"),
        Path("/usr/bin"),
    ):
        cand = d / name
        if cand.is_file() and os.access(str(cand), os.X_OK):
            return str(cand)
    return ""


def _run_cli(argv: List[str], *, timeout: float = CLI_TIMEOUT_S, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Run a local aw* brick binary safely (never shell=True, never raises)."""
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
        )
        return {
            "executed": True,
            "returncode": int(proc.returncode),
            "stdout": proc.stdout or "",
            "stderr": proc.stderr or "",
            "error": "",
        }
    except FileNotFoundError:
        return {"executed": False, "returncode": 127, "stdout": "", "stderr": "", "error": f"binary_not_found: {argv[0]}"}
    except subprocess.TimeoutExpired:
        return {"executed": False, "returncode": 124, "stdout": "", "stderr": "", "error": "timeout"}
    except Exception as exc:
        return {"executed": False, "returncode": 2, "stdout": "", "stderr": "", "error": str(exc)[:200]}


# ── HTTP transport ───────────────────────────────────────────────────────────

def _is_loopback(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _ssl_context(url: str) -> Tuple[Optional[ssl.SSLContext], bool]:
    if not url.lower().startswith("https://"):
        return None, True
    if _is_loopback(url):
        ca_bundle = os.environ.get("AITHER_CA_BUNDLE", "").strip()
        if ca_bundle and Path(ca_bundle).is_file():
            try:
                return ssl.create_default_context(cafile=ca_bundle), True
            except Exception:
                pass
        return ssl._create_unverified_context(), False
    return ssl.create_default_context(), True


def _auth_headers(home_dir: Path) -> Dict[str, str]:
    tok = (
        os.environ.get("AWNIX_WORKOS_TOKEN", "").strip()
        or os.environ.get("AITHER_IDENTITY_TOKEN", "").strip()
        or str(_workos_cfg(home_dir).get("access_token") or "").strip()
    )
    if tok:
        return {"Authorization": f"Bearer {tok}"}
    return {}


def _http(
    method: str,
    url: str,
    home_dir: Path,
    *,
    payload: Optional[Any] = None,
    timeout: float = PROBE_TIMEOUT_S,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Stdlib HTTP JSON helper returning {status, body, error, tls_verified}."""
    req_headers = {"Accept": "application/json", "User-Agent": "awnix-workos-bridge/1"}
    req_headers.update(_auth_headers(home_dir))
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    ctx, verified = _ssl_context(url)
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
    return {
        "status": status,
        "body": body,
        "error": "" if 200 <= status < 300 else f"HTTP {status}",
        "tls_verified": verified,
    }


# ── local-sovereign SQLite store (0600) ──────────────────────────────────────

_WORKOS_SCHEMA = """
CREATE TABLE IF NOT EXISTS domains (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    domain TEXT NOT NULL,
    verification_token TEXT NOT NULL,
    txt_host TEXT NOT NULL,
    txt_value TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    verified_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, domain)
);
CREATE TABLE IF NOT EXISTS sso_connections (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    connection_type TEXT NOT NULL DEFAULT 'oidc',
    state TEXT NOT NULL DEFAULT 'active',
    domains_json TEXT NOT NULL DEFAULT '[]',
    issuer TEXT NOT NULL DEFAULT '',
    entity_id TEXT NOT NULL DEFAULT '',
    acs_url TEXT NOT NULL DEFAULT '',
    client_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS portal_links (
    token TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    intent TEXT NOT NULL,
    return_url TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fga_warrants (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    relation TEXT NOT NULL,
    object TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, subject, relation, object)
);
CREATE TABLE IF NOT EXISTS log_streams (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    name TEXT NOT NULL,
    destination_type TEXT NOT NULL DEFAULT 'webhook',
    format TEXT NOT NULL DEFAULT 'ocsf',
    endpoint TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS secrets_metadata (
    name TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'org',
    scope_id TEXT NOT NULL DEFAULT 'default',
    version INTEGER NOT NULL DEFAULT 1,
    rotation_status TEXT NOT NULL DEFAULT 'unknown',
    driver TEXT NOT NULL DEFAULT 'local',
    updated_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (scope, scope_id, name)
);
CREATE TABLE IF NOT EXISTS directory_sync_cache (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    users_count INTEGER NOT NULL DEFAULT 0,
    groups_count INTEGER NOT NULL DEFAULT 0,
    users_json TEXT NOT NULL DEFAULT '[]',
    groups_json TEXT NOT NULL DEFAULT '[]'
);
"""


def _open_db(home_dir: Path) -> sqlite3.Connection:
    path = _db_path(home_dir)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(_WORKOS_SCHEMA)
    return conn


def _local_counts(home_dir: Path) -> Dict[str, int]:
    path = _db_path(home_dir)
    counts = {
        "domains": 0,
        "verified_domains": 0,
        "sso_connections": 0,
        "directories": 0,
        "log_streams": 0,
        "warrants": 0,
    }
    if not path.is_file():
        return counts
    try:
        with _DB_LOCK:
            conn = _open_db(home_dir)
            try:
                counts["domains"] = int(conn.execute("SELECT COUNT(*) FROM domains").fetchone()[0])
                counts["verified_domains"] = int(conn.execute("SELECT COUNT(*) FROM domains WHERE status='verified'").fetchone()[0])
                counts["sso_connections"] = int(conn.execute("SELECT COUNT(*) FROM sso_connections").fetchone()[0])
                counts["directories"] = int(conn.execute("SELECT COUNT(*) FROM directory_sync_cache").fetchone()[0])
                counts["log_streams"] = int(conn.execute("SELECT COUNT(*) FROM log_streams").fetchone()[0])
                counts["warrants"] = int(conn.execute("SELECT COUNT(*) FROM fga_warrants").fetchone()[0])
            finally:
                conn.close()
    except Exception:
        pass
    return counts


# ── 1. Live Posture Probe ────────────────────────────────────────────────────

def _probe_local_bricks(home_dir: Path) -> Dict[str, Dict[str, Any]]:
    bricks: Dict[str, Dict[str, Any]] = {}
    for name in LOCAL_BRICKS:
        bin_path = _find_binary(name, home_dir)
        entry: Dict[str, Any] = {
            "available": bool(bin_path),
            "path": bin_path,
        }
        if name == "awiam":
            st = _awiam_store_path(home_dir)
            entry["store_path"] = str(st)
            entry["store_exists"] = st.is_file()
        elif name == "awdit":
            lg = _awdit_log_path(home_dir)
            entry["log_path"] = str(lg)
            entry["log_exists"] = lg.is_file()
        elif name == "awbac":
            pol = _awbac_policy_path(home_dir)
            entry["policy_path"] = str(pol)
            entry["policy_exists"] = pol.is_file()
        elif name == "awseal":
            kp = _awseal_key_path(home_dir)
            entry["key_path"] = str(kp)
            entry["key_exists"] = kp.is_file()
        elif name == "awshare":
            bd = _awshare_bundles_dir(home_dir)
            entry["bundles_dir"] = str(bd)
            entry["bundles_exists"] = bd.is_dir()
        elif name == "awpermit":
            pd = _awpermit_dir(home_dir)
            entry["permits_dir"] = str(pd)
            entry["permits_exists"] = pd.is_dir()
        bricks[name] = entry
    return bricks


def get_workos_posture(
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
    secrets_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Live probe of FAIRIES Server (AitherIdentity + AitherSecrets) + real local aw* brick status."""
    t0 = time.monotonic()
    home_dir = _home(home)
    id_url = _resolve_server_url(server_url, home_dir)
    sec_url = _resolve_secrets_url(secrets_url, home_dir)

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_id = pool.submit(_http, "GET", f"{id_url}/v1/workos/status", home_dir, timeout=PROBE_TIMEOUT_S)
            f_sec = pool.submit(_http, "GET", f"{sec_url}/health/detail", home_dir, timeout=PROBE_TIMEOUT_S)
            id_res = f_id.result()
            sec_res = f_sec.result()
    except Exception as exc:
        id_res = {"status": None, "body": None, "error": str(exc)[:160], "tls_verified": True}
        sec_res = {"status": None, "body": None, "error": str(exc)[:160], "tls_verified": True}

    id_body = id_res.get("body") if isinstance(id_res.get("body"), dict) else {}
    sec_body = sec_res.get("body") if isinstance(sec_res.get("body"), dict) else {}
    identity_live = id_res.get("status") == 200
    secrets_live = sec_res.get("status") == 200
    mode = "fairies-live" if identity_live else "local-sovereign"

    bricks = _probe_local_bricks(home_dir)
    local_counts = _local_counts(home_dir)
    principals_res = awiam_list_principals(home=home_dir)
    local_principals_count = len(principals_res.get("principals") or []) if principals_res.get("ok") else 0

    summary: Dict[str, Any]
    if identity_live and id_body:
        summary = {
            "sso_connections": int(id_body.get("sso_connections", id_body.get("connections", 0)) or 0),
            "domains": int(id_body.get("domains", id_body.get("verified_domains", 0)) or 0),
            "verified_domains": int(id_body.get("verified_domains", 0) or 0),
            "directories": int(id_body.get("directories", 0) or 0),
            "log_streams": int(id_body.get("log_streams", 0) or 0),
            "warrants": int(id_body.get("warrants", 0) or 0),
            "local_principals": local_principals_count,
        }
    else:
        summary = {**local_counts, "local_principals": local_principals_count}

    return {
        "ok": True,
        "mode": mode,
        "fairies_server": {
            "identity": {
                "url": id_url,
                "reachable": id_res.get("status") is not None,
                "live": identity_live,
                "http_status": id_res.get("status"),
                "tls_verified": bool(id_res.get("tls_verified")),
                "error": "" if identity_live else (id_res.get("error") or "unreachable"),
                "status": id_body if identity_live else {},
            },
            "secrets": {
                "url": sec_url,
                "reachable": sec_res.get("status") is not None,
                "live": secrets_live,
                "http_status": sec_res.get("status"),
                "tls_verified": bool(sec_res.get("tls_verified")),
                "error": "" if secrets_live else (sec_res.get("error") or "unreachable"),
                "health": {
                    k: v for k, v in sec_body.items()
                    if k not in _SECRET_FORBIDDEN_KEYS and not isinstance(v, (bytes, bytearray))
                } if secrets_live else {},
            },
        },
        "bricks": bricks,
        "bricks_ready": sum(1 for b in bricks.values() if b.get("available")),
        "bricks_total": len(LOCAL_BRICKS),
        "summary": summary,
        "local_db": {
            "path": str(_db_path(home_dir)),
            "exists": _db_path(home_dir).is_file(),
        },
        "checked_at": _now_iso(),
        "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
    }


# ── 2. awiam Integration (Local Offline Principal Store) ─────────────────────

def awiam_list_principals(home: Optional[Any] = None, store_path: Optional[Any] = None) -> Dict[str, Any]:
    """List local principals via `awiam --store <path> list`."""
    home_dir = _home(home)
    store = _awiam_store_path(home_dir, store_path)
    binary = _find_binary("awiam", home_dir)
    if not binary:
        return {"ok": False, "error": "awiam_not_installed", "principals": [], "store_path": str(store)}
    if not store.is_file():
        return {"ok": True, "principals": [], "count": 0, "store_path": str(store), "store_exists": False}

    res = _run_cli([binary, "--store", str(store), "list"])
    if res["returncode"] != 0:
        return {
            "ok": False,
            "error": (res["stderr"] or res["error"] or "awiam_list_failed").strip()[:200],
            "principals": [],
            "store_path": str(store),
            "exit_code": res["returncode"],
        }
    principals: List[Dict[str, Any]] = []
    for line in res["stdout"].splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("\t")
        pid = parts[0].strip()
        status = parts[1].strip() if len(parts) > 1 else "active"
        email = parts[2].strip() if len(parts) > 2 else ""
        principals.append({
            "id": pid,
            "status": status,
            "active": status.lower() == "active",
            "email": email,
            "source": "awiam",
        })
    return {
        "ok": True,
        "principals": principals,
        "count": len(principals),
        "store_path": str(store),
        "store_exists": True,
    }


def awiam_add_principal(
    principal_id: str,
    email: str = "",
    home: Optional[Any] = None,
    store_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Add a local principal via `awiam --store <path> add <id> [--email <email>]`."""
    pid = str(principal_id or "").strip()
    if not pid or not _ID_RE.fullmatch(pid):
        return {"ok": False, "error": "invalid_principal_id"}
    home_dir = _home(home)
    store = _awiam_store_path(home_dir, store_path)
    binary = _find_binary("awiam", home_dir)
    if not binary:
        return {"ok": False, "error": "awiam_not_installed"}
    store.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    argv = [binary, "--store", str(store), "add"]
    em = str(email or "").strip()
    if em:
        argv.extend(["--email", em])
    argv.extend(["--", pid])
    res = _run_cli(argv)
    if res["returncode"] != 0:
        return {
            "ok": False,
            "error": (res["stderr"] or res["stdout"] or res["error"] or "awiam_add_failed").strip()[:200],
            "exit_code": res["returncode"],
        }
    return {
        "ok": True,
        "principal": {"id": pid, "email": em, "status": "active", "active": True},
        "store_path": str(store),
    }


def awiam_deactivate_principal(
    principal_id: str,
    home: Optional[Any] = None,
    store_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Deactivate a local principal via `awiam --store <path> deactivate <id>`."""
    pid = str(principal_id or "").strip()
    if not pid or not _ID_RE.fullmatch(pid):
        return {"ok": False, "error": "invalid_principal_id"}
    home_dir = _home(home)
    store = _awiam_store_path(home_dir, store_path)
    binary = _find_binary("awiam", home_dir)
    if not binary:
        return {"ok": False, "error": "awiam_not_installed"}
    res = _run_cli([binary, "--store", str(store), "deactivate", "--", pid])
    if res["returncode"] != 0:
        return {
            "ok": False,
            "error": (res["stderr"] or res["stdout"] or res["error"] or "awiam_deactivate_failed").strip()[:200],
            "exit_code": res["returncode"],
        }
    return {"ok": True, "id": pid, "status": "inactive", "active": False, "store_path": str(store)}


def awiam_issue_token(
    principal_id: str,
    home: Optional[Any] = None,
    store_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Issue a local workstation token via `awiam --store <path> issue <id>`."""
    pid = str(principal_id or "").strip()
    if not pid or not _ID_RE.fullmatch(pid):
        return {"ok": False, "error": "invalid_principal_id"}
    home_dir = _home(home)
    store = _awiam_store_path(home_dir, store_path)
    binary = _find_binary("awiam", home_dir)
    if not binary:
        return {"ok": False, "error": "awiam_not_installed"}
    res = _run_cli([binary, "--store", str(store), "issue", "--", pid])
    if res["returncode"] != 0:
        return {
            "ok": False,
            "error": (res["stderr"] or res["stdout"] or res["error"] or "awiam_issue_failed").strip()[:200],
            "exit_code": res["returncode"],
        }
    token = res["stdout"].strip().splitlines()[-1].strip() if res["stdout"].strip() else ""
    return {"ok": True, "id": pid, "token": token, "store_path": str(store)}


def awiam_revoke_token(
    token: str,
    home: Optional[Any] = None,
    store_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Revoke a local workstation token via `awiam --store <path> revoke <token>`."""
    tok = str(token or "").strip()
    if not tok or len(tok) > 512:
        return {"ok": False, "error": "invalid_token"}
    home_dir = _home(home)
    store = _awiam_store_path(home_dir, store_path)
    binary = _find_binary("awiam", home_dir)
    if not binary:
        return {"ok": False, "error": "awiam_not_installed"}
    res = _run_cli([binary, "--store", str(store), "revoke", "--", tok])
    if res["returncode"] != 0:
        return {
            "ok": False,
            "error": (res["stderr"] or res["stdout"] or res["error"] or "awiam_revoke_failed").strip()[:200],
            "exit_code": res["returncode"],
        }
    return {"ok": True, "revoked": True, "store_path": str(store)}


def sync_directory_to_awiam(
    snapshot: Optional[Dict[str, Any]] = None,
    *,
    home: Optional[Any] = None,
    store_path: Optional[Any] = None,
    server_url: Optional[str] = None,
    directory_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Mirror a FAIRIES SCIM directory snapshot into the local `awiam` store for offline auth."""
    home_dir = _home(home)
    store = _awiam_store_path(home_dir, store_path)
    mode = "local-sovereign"
    source = "snapshot"

    if snapshot is None:
        id_url = _resolve_server_url(server_url, home_dir)
        target_dir_id = str(directory_id or "").strip()
        if not target_dir_id:
            dirs_res = _http("GET", f"{id_url}/v1/workos/directory-sync/directories", home_dir, timeout=REST_TIMEOUT_S)
            if dirs_res.get("status") == 200 and isinstance(dirs_res.get("body"), dict):
                dirs = dirs_res["body"].get("directories") or dirs_res["body"].get("data") or []
                if isinstance(dirs, list) and dirs:
                    target_dir_id = str(dirs[0].get("id") or "")
        if target_dir_id:
            snap_res = _http(
                "GET",
                f"{id_url}/v1/workos/directory-sync/directories/{urllib.parse.quote(target_dir_id, safe='')}/snapshot",
                home_dir,
                timeout=REST_TIMEOUT_S,
            )
            if snap_res.get("status") == 200 and isinstance(snap_res.get("body"), dict):
                snapshot = snap_res["body"]
                mode = "fairies-live"
                source = f"fairies:{target_dir_id}"
        if snapshot is None:
            return {
                "ok": False,
                "mode": mode,
                "error": "no_snapshot_available",
                "detail": "FAIRIES directory snapshot unavailable and no snapshot payload provided",
                "added": [],
                "deactivated": [],
                "unchanged": [],
            }

    users = snapshot.get("users") if isinstance(snapshot, dict) else None
    groups = snapshot.get("groups") if isinstance(snapshot, dict) else []
    if not isinstance(users, list):
        return {"ok": False, "mode": mode, "error": "invalid_snapshot_users"}
    if not isinstance(groups, list):
        groups = []

    existing_res = awiam_list_principals(home=home_dir, store_path=store)
    if not existing_res.get("ok") and existing_res.get("error") == "awiam_not_installed":
        return {"ok": False, "mode": mode, "error": "awiam_not_installed"}
    existing_map = {p["id"]: p for p in (existing_res.get("principals") or [])}

    added: List[str] = []
    deactivated: List[str] = []
    unchanged: List[str] = []
    errors: List[Dict[str, str]] = []

    for u in users:
        if not isinstance(u, dict):
            continue
        uid = str(u.get("id") or u.get("username") or u.get("email") or "").strip()
        email = str(u.get("email") or "").strip()
        state = str(u.get("state") or "").strip().lower()
        active = bool(u.get("active", state not in ("suspended", "inactive", "deactivated", "deleted")))
        if not uid or not _ID_RE.fullmatch(uid):
            errors.append({"id": uid, "error": "invalid_principal_id"})
            continue

        cur = existing_map.get(uid)
        if active:
            if cur is None:
                r = awiam_add_principal(uid, email=email, home=home_dir, store_path=store)
                if r.get("ok"):
                    added.append(uid)
                else:
                    errors.append({"id": uid, "error": str(r.get("error") or "add_failed")})
            else:
                unchanged.append(uid)
        else:
            if cur is None:
                r_add = awiam_add_principal(uid, email=email, home=home_dir, store_path=store)
                if not r_add.get("ok"):
                    errors.append({"id": uid, "error": str(r_add.get("error") or "add_failed")})
                    continue
                r_deact = awiam_deactivate_principal(uid, home=home_dir, store_path=store)
                if r_deact.get("ok"):
                    deactivated.append(uid)
                else:
                    errors.append({"id": uid, "error": str(r_deact.get("error") or "deactivate_failed")})
            elif cur.get("active"):
                r_deact = awiam_deactivate_principal(uid, home=home_dir, store_path=store)
                if r_deact.get("ok"):
                    deactivated.append(uid)
                else:
                    errors.append({"id": uid, "error": str(r_deact.get("error") or "deactivate_failed")})
            else:
                unchanged.append(uid)

    synced_at = _now_iso()
    try:
        with _DB_LOCK:
            conn = _open_db(home_dir)
            try:
                dir_key = str(snapshot.get("directory_id") or directory_id or "local-sync")
                conn.execute(
                    """INSERT INTO directory_sync_cache (id, source, synced_at, users_count, groups_count, users_json, groups_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET
                           source=excluded.source, synced_at=excluded.synced_at,
                           users_count=excluded.users_count, groups_count=excluded.groups_count,
                           users_json=excluded.users_json, groups_json=excluded.groups_json""",
                    (dir_key, source, synced_at, len(users), len(groups), json.dumps(users), json.dumps(groups)),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception:
        pass

    return {
        "ok": True,
        "mode": mode,
        "source": source,
        "store_path": str(store),
        "added": added,
        "deactivated": deactivated,
        "unchanged": unchanged,
        "errors": errors,
        "total_users": len(users),
        "total_groups": len(groups),
        "synced_at": synced_at,
    }


# ── 3. awbac + awpermit Integration ──────────────────────────────────────────

def awbac_explain(
    subject: str,
    action: str,
    resource: str = "",
    *,
    home: Optional[Any] = None,
    policy_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Run `awbac explain <policy> <subject> <permission>` (fail-closed; exit 2 = unjudged)."""
    subj = str(subject or "").strip()
    act = str(action or "").strip()
    res_str = str(resource or "").strip()
    if not subj or not act:
        return {"ok": False, "allowed": False, "decision": "invalid", "error": "subject_and_action_required"}
    if res_str:
        permission = act if act.endswith(f":{res_str}") else f"{act}:{res_str}"
    else:
        permission = act

    home_dir = _home(home)
    pol = _awbac_policy_path(home_dir, policy_path)
    binary = _find_binary("awbac", home_dir)
    if not binary:
        return {
            "ok": False,
            "allowed": False,
            "decision": "unjudged",
            "error": "awbac_not_installed",
            "subject": subj,
            "action": act,
            "resource": res_str,
            "permission": permission,
            "policy_path": str(pol),
        }

    run = _run_cli([binary, "explain", "--", str(pol), subj, permission])
    rc = run["returncode"]
    out_line = (run["stdout"] or run["stderr"] or run["error"] or "").strip()
    if rc == 0:
        decision = "allow"
        reason = out_line.split(":", 1)[1].strip() if ":" in out_line else out_line
    elif rc == 1:
        decision = "deny"
        reason = out_line.split(":", 1)[1].strip() if ":" in out_line else out_line
    else:
        decision = "unjudged"
        reason = out_line or "policy_unreadable_or_missing"

    return {
        "ok": rc in (0, 1),
        "allowed": rc == 0,
        "decision": decision,
        "reason": reason,
        "subject": subj,
        "action": act,
        "resource": res_str,
        "permission": permission,
        "exit_code": rc,
        "policy_path": str(pol),
        "policy_exists": pol.is_file(),
    }


def awpermit_list_permits(home: Optional[Any] = None, permits_dir: Optional[Any] = None) -> Dict[str, Any]:
    """List local Ed25519 permit metadata files in `~/.local/share/awnix/awpermit/`."""
    home_dir = _home(home)
    pdir = _awpermit_dir(home_dir, permits_dir)
    binary = _find_binary("awpermit", home_dir)
    permits: List[Dict[str, Any]] = []
    if pdir.is_dir():
        for p in sorted(pdir.glob("*.json")):
            if p.name == "keyset.json":
                continue
            doc = _read_json(p)
            if not doc:
                continue
            permits.append({
                "id": str(doc.get("id") or p.stem),
                "sub": str(doc.get("sub") or ""),
                "act_for": str(doc.get("act_for") or doc.get("for") or ""),
                "aud": str(doc.get("aud") or ""),
                "scope": doc.get("scope") if isinstance(doc.get("scope"), list) else [],
                "exp": doc.get("exp"),
                "iss": str(doc.get("iss") or ""),
                "has_token": bool(doc.get("token")),
            })
    return {
        "ok": True,
        "awpermit_available": bool(binary),
        "permits_dir": str(pdir),
        "keyset_exists": (pdir / "keyset.json").is_file(),
        "permits": permits,
        "count": len(permits),
    }


def awpermit_verify_permit(
    token: str,
    audience: str,
    *,
    keyset_path: Optional[Any] = None,
    action: str = "",
    amount: Optional[str] = None,
    currency: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Verify an Ed25519 permit via `awpermit verify` (exit 0=valid, 1=refused, 2=unjudged)."""
    tok = str(token or "").strip()
    aud = str(audience or "").strip()
    if not tok or not aud:
        return {"ok": False, "valid": False, "decision": "invalid", "error": "token_and_audience_required"}
    home_dir = _home(home)
    binary = _find_binary("awpermit", home_dir)
    if not binary:
        return {"ok": False, "valid": False, "decision": "unjudged", "error": "awpermit_not_installed"}
    ks = Path(keyset_path).expanduser() if keyset_path else (_awpermit_dir(home_dir) / "keyset.json")
    argv = [binary, "verify", "--aud", aud, "--keyset", str(ks)]
    if action:
        argv.extend(["--action", str(action).strip()])
    if amount is not None and str(amount).strip():
        argv.extend(["--amount", str(amount).strip()])
    if currency:
        argv.extend(["--currency", str(currency).strip()])
    argv.extend(["--", tok])

    run = _run_cli(argv)
    rc = run["returncode"]
    detail = (run["stdout"] or run["stderr"] or run["error"] or "").strip()
    decision = "holds" if rc == 0 else ("refused" if rc == 1 else "unjudged")
    return {
        "ok": rc in (0, 1),
        "valid": rc == 0,
        "decision": decision,
        "detail": detail,
        "exit_code": rc,
        "aud": aud,
        "keyset_path": str(ks),
    }


# ── 4. awdit Integration (Tamper-Evident Audit Chain + OCSF Shipping) ────────

def awdit_verify(home: Optional[Any] = None, log_path: Optional[Any] = None) -> Dict[str, Any]:
    """Verify audit chain integrity via `awdit verify --json <log>` (0=verified, 1=tampered, 2=missing/unjudged)."""
    home_dir = _home(home)
    lg = _awdit_log_path(home_dir, log_path)
    binary = _find_binary("awdit", home_dir)
    if not binary:
        return {
            "ok": False,
            "verified": False,
            "status": "unjudged",
            "exit_code": 127,
            "error": "awdit_not_installed",
            "log_path": str(lg),
        }

    run = _run_cli([binary, "verify", "--json", "--", str(lg)])
    rc = run["returncode"]
    parsed: Dict[str, Any] = {}
    if run["stdout"].strip():
        try:
            doc = json.loads(run["stdout"])
            if isinstance(doc, dict):
                parsed = doc
        except Exception:
            pass

    if rc == 0:
        status = "verified"
    elif rc == 1:
        status = "tampered"
    else:
        status = "missing" if not lg.is_file() else "unjudged"

    return {
        "ok": True,
        "verified": rc == 0,
        "status": status,
        "exit_code": rc,
        "count": int(parsed.get("count") or 0),
        "head": str(parsed.get("head") or ""),
        "anchored": bool(parsed.get("anchored", False)),
        "problems": parsed.get("problems") if isinstance(parsed.get("problems"), list) else [],
        "detail": (run["stderr"] or "").strip()[:200],
        "log_path": str(lg),
        "log_exists": lg.is_file(),
    }


def awdit_tail(
    limit: int = 50,
    home: Optional[Any] = None,
    log_path: Optional[Any] = None,
    server_url: Optional[str] = None,
    query: str = "",
) -> Dict[str, Any]:
    """Read recent records via `awdit tail -n <limit> <log>` + SIEM log streams summary."""
    home_dir = _home(home)
    lg = _awdit_log_path(home_dir, log_path)
    n = max(1, min(500, int(limit or 50)))
    binary = _find_binary("awdit", home_dir)
    records: List[Dict[str, Any]] = []

    if binary and lg.is_file():
        run = _run_cli([binary, "tail", "-n", str(n), "--", str(lg)])
        if run["returncode"] == 0:
            q_low = str(query or "").strip().lower()
            for line in run["stdout"].splitlines():
                line = line.strip()
                if not line:
                    continue
                if q_low and q_low not in line.lower():
                    continue
                try:
                    rec = json.loads(line)
                    if isinstance(rec, dict):
                        records.append(rec)
                except Exception:
                    records.append({"raw": line})

    # Log streams from FAIRIES if live, else local SQLite
    mode = "local-sovereign"
    log_streams: List[Dict[str, Any]] = []
    id_url = _resolve_server_url(server_url, home_dir)
    ls_res = _http("GET", f"{id_url}/v1/workos/audit/log-streams", home_dir, timeout=PROBE_TIMEOUT_S)
    if ls_res.get("status") == 200 and isinstance(ls_res.get("body"), dict):
        mode = "fairies-live"
        raw_ls = ls_res["body"].get("log_streams") or ls_res["body"].get("data") or []
        if isinstance(raw_ls, list):
            log_streams = raw_ls
    else:
        try:
            with _DB_LOCK:
                conn = _open_db(home_dir)
                try:
                    rows = conn.execute("SELECT * FROM log_streams ORDER BY created_at DESC").fetchall()
                    log_streams = [dict(r) for r in rows]
                finally:
                    conn.close()
        except Exception:
            pass

    return {
        "ok": True,
        "mode": mode,
        "records": records,
        "entries": records,
        "count": len(records),
        "log_streams": log_streams,
        "log_path": str(lg),
        "log_exists": lg.is_file(),
        "awdit_available": bool(binary),
    }


def awdit_append(
    event: str,
    *,
    actor: str = "",
    action: str = "",
    target: str = "",
    outcome: str = "allow",
    fields: Optional[Dict[str, Any]] = None,
    home: Optional[Any] = None,
    log_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Append a tamper-evident record via `awdit append <log> <event> --field k=v ...`."""
    ev = str(event or "").strip()
    if not ev or not _EVENT_RE.fullmatch(ev):
        return {"ok": False, "error": "invalid_event_name"}
    home_dir = _home(home)
    lg = _awdit_log_path(home_dir, log_path)
    binary = _find_binary("awdit", home_dir)
    if not binary:
        return {"ok": False, "error": "awdit_not_installed"}
    lg.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    kv: Dict[str, str] = {}
    if actor:
        kv["actor"] = str(actor).strip()[:200]
    if action:
        kv["action"] = str(action).strip()[:200]
    if target:
        kv["target"] = str(target).strip()[:200]
    if outcome:
        kv["outcome"] = str(outcome).strip()[:64]
    if isinstance(fields, dict):
        for k, v in fields.items():
            ks = str(k).strip()
            if _FIELD_KEY_RE.fullmatch(ks) and ks.lower() not in _SECRET_FORBIDDEN_KEYS:
                kv[ks] = str(v).strip()[:300]

    argv = [binary, "append"]
    for k, v in kv.items():
        argv.extend(["--field", f"{k}={v}"])
    argv.extend(["--", str(lg), ev])

    run = _run_cli(argv)
    if run["returncode"] != 0:
        return {
            "ok": False,
            "error": (run["stderr"] or run["stdout"] or run["error"] or "awdit_append_failed").strip()[:200],
            "exit_code": run["returncode"],
        }
    rec_hash = run["stdout"].strip().splitlines()[-1].strip() if run["stdout"].strip() else ""
    return {
        "ok": True,
        "hash": rec_hash,
        "event": ev,
        "fields": kv,
        "log_path": str(lg),
    }


def format_awdit_record_ocsf(record: Dict[str, Any]) -> Dict[str, Any]:
    """Convert an `awdit` JSONL record into an OCSF v1.1 structured event payload."""
    data = record.get("data") if isinstance(record.get("data"), dict) else {}
    event_name = str(record.get("event") or "workstation.audit")
    ts_raw = record.get("ts")
    ts_ms = int(float(ts_raw) * 1000) if isinstance(ts_raw, (int, float)) else int(time.time() * 1000)
    outcome = str(data.get("outcome") or "unknown").lower()
    status_id = 1 if outcome in ("allow", "success", "ok", "verified") else (2 if outcome in ("deny", "fail", "error", "tampered") else 0)
    return {
        "ocsf_version": "1.1.0",
        "class_uid": 6003,  # API / Audit Activity
        "category_uid": 6,  # Application Activity
        "severity_id": 1 if status_id == 1 else (3 if status_id == 2 else 1),
        "time": ts_ms,
        "activity_name": event_name,
        "status": outcome,
        "status_id": status_id,
        "actor": {
            "user": {"name": str(data.get("actor") or "local-workstation")},
        },
        "target": {
            "name": str(data.get("target") or ""),
            "action": str(data.get("action") or event_name),
        },
        "metadata": {
            "product": {"name": "UprizeOS awdit", "vendor_name": "Aitherium"},
            "version": "1.1.0",
        },
        "unmapped": {
            "awdit_hash": str(record.get("hash") or ""),
            "awdit_prev": str(record.get("prev") or ""),
            "fields": {k: v for k, v in data.items() if k.lower() not in _SECRET_FORBIDDEN_KEYS},
        },
    }


def ship_awdit_to_fairies(
    *,
    home: Optional[Any] = None,
    log_path: Optional[Any] = None,
    server_url: Optional[str] = None,
    limit: int = 100,
) -> Dict[str, Any]:
    """Format local `awdit` records into OCSF JSON and ship to FAIRIES `POST /audit/events`."""
    home_dir = _home(home)
    tail_res = awdit_tail(limit=limit, home=home_dir, log_path=log_path, server_url=server_url)
    records = tail_res.get("records") or []
    ocsf_events = [format_awdit_record_ocsf(r) for r in records if isinstance(r, dict)]
    if not ocsf_events:
        return {"ok": True, "mode": "local-sovereign", "shipped": 0, "formatted": 0, "events": []}

    id_url = _resolve_server_url(server_url, home_dir)
    shipped = 0
    errors: List[str] = []
    mode = "local-sovereign"
    for ev in ocsf_events:
        res = _http("POST", f"{id_url}/audit/events", home_dir, payload=ev, timeout=REST_TIMEOUT_S)
        if res.get("status") in (200, 201, 202):
            shipped += 1
            mode = "fairies-live"
        else:
            errors.append(res.get("error") or "unreachable")
            if res.get("status") is None:
                break  # Server offline — stop immediately instead of N timeouts

    return {
        "ok": True,
        "mode": mode,
        "shipped": shipped,
        "formatted": len(ocsf_events),
        "errors": errors[:5],
        "endpoint": f"{id_url}/audit/events",
        "events": ocsf_events,
    }


# ── 5. awseal + awshare + AitherSecrets Integration ──────────────────────────

def awseal_pubkey(key_path: Optional[Any] = None, home: Optional[Any] = None) -> Dict[str, Any]:
    """Return the org/workstation Ed25519 public key via `awseal pubkey` (never private key)."""
    home_dir = _home(home)
    binary = _find_binary("awseal", home_dir)
    kp = _awseal_key_path(home_dir, key_path)
    if not binary:
        return {"ok": False, "error": "awseal_not_installed", "pubkey": "", "key_path": str(kp)}
    if not kp.is_file():
        return {"ok": True, "pubkey": "", "key_exists": False, "key_path": str(kp)}
    run = _run_cli([binary, "pubkey", "--path", str(kp)])
    if run["returncode"] != 0:
        return {
            "ok": False,
            "error": (run["stderr"] or run["error"] or "awseal_pubkey_failed").strip()[:200],
            "pubkey": "",
            "key_path": str(kp),
        }
    return {"ok": True, "pubkey": run["stdout"].strip(), "key_exists": True, "key_path": str(kp)}


def awseal_verify(
    target_dir: Any,
    *,
    expected_key: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Verify a sealed policy/pack directory via `awseal verify --json` (0=verified, 1=failed, 2=unjudged)."""
    tdir = Path(str(target_dir or "")).expanduser()
    if not str(target_dir or "").strip():
        return {"ok": False, "verified": False, "status": "invalid", "error": "target_dir_required"}
    home_dir = _home(home)
    binary = _find_binary("awseal", home_dir)
    if not binary:
        return {
            "ok": True,
            "available": False,
            "verified": False,
            "status": "unjudged",
            "error": "awseal_not_installed",
            "directory": str(tdir),
        }

    argv = [binary, "verify", "--json"]
    ek = str(expected_key or "").strip()
    if ek:
        if not _HEX_KEY_RE.fullmatch(ek):
            return {"ok": False, "verified": False, "status": "invalid", "error": "invalid_expected_key"}
        argv.extend(["--key", ek])
    argv.extend(["--", str(tdir)])

    run = _run_cli(argv)
    rc = run["returncode"]
    parsed: Dict[str, Any] = {}
    if run["stdout"].strip():
        try:
            doc = json.loads(run["stdout"])
            if isinstance(doc, dict):
                parsed = doc
        except Exception:
            pass

    status = "verified" if rc == 0 else ("failed" if rc == 1 else "unjudged")
    return {
        "ok": True,
        "verified": rc == 0,
        "status": status,
        "exit_code": rc,
        "directory": str(tdir),
        "subject": str(parsed.get("subject") or ""),
        "public_key": str(parsed.get("public_key") or ""),
        "signature_ok": bool(parsed.get("signature_ok", False)),
        "content_ok": bool(parsed.get("content_ok", False)),
        "key_trusted": parsed.get("key_trusted"),
        "diff": parsed.get("diff") if isinstance(parsed.get("diff"), dict) else {},
        "detail": (run["stderr"] or "").strip()[:200],
    }


def awshare_inspect(manifest_path: Any, home: Optional[Any] = None) -> Dict[str, Any]:
    """Inspect a sealed/unsealed bundle manifest via `awshare inspect <manifest>`."""
    mpath = Path(str(manifest_path or "")).expanduser()
    if not str(manifest_path or "").strip():
        return {"ok": False, "error": "manifest_path_required"}
    home_dir = _home(home)
    binary = _find_binary("awshare", home_dir)
    if not binary:
        return {"ok": False, "error": "awshare_not_installed", "manifest_path": str(mpath)}
    run = _run_cli([binary, "inspect", "--", str(mpath)])
    if run["returncode"] != 0:
        return {
            "ok": False,
            "error": (run["stderr"] or run["stdout"] or run["error"] or "awshare_inspect_failed").strip()[:200],
            "exit_code": run["returncode"],
            "manifest_path": str(mpath),
        }
    manifest: Dict[str, Any] = {}
    try:
        doc = json.loads(run["stdout"])
        if isinstance(doc, dict):
            manifest = doc
    except Exception:
        manifest = {"raw": run["stdout"][:500]}
    return {
        "ok": True,
        "manifest_path": str(mpath),
        "manifest": manifest,
    }


def get_trust_status(
    *,
    home: Optional[Any] = None,
    policy_dir: Optional[Any] = None,
    bundles_dir: Optional[Any] = None,
    key_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Aggregate org pubkey, policy directory `awseal` verification, and `awshare` bundle manifests."""
    home_dir = _home(home)
    pk = awseal_pubkey(key_path=key_path, home=home_dir)
    pdir = Path(policy_dir).expanduser() if policy_dir else (home_dir / ".config" / "awnix" / "workos" / "policy")
    seal_res: Dict[str, Any]
    if pdir.is_dir():
        seal_res = awseal_verify(pdir, expected_key=pk.get("pubkey") or "", home=home_dir)
    else:
        seal_res = {"ok": True, "verified": False, "status": "unjudged", "directory": str(pdir), "detail": "policy_dir_not_present"}

    bdir = _awshare_bundles_dir(home_dir, bundles_dir)
    bundles: List[Dict[str, Any]] = []
    if bdir.is_dir():
        for mf in sorted(bdir.glob("*.awshare.json"))[:50]:
            insp = awshare_inspect(mf, home=home_dir)
            if insp.get("ok"):
                m = insp.get("manifest") or {}
                bundles.append({
                    "manifest_path": str(mf),
                    "name": str(m.get("name") or mf.stem),
                    "digest": str(m.get("digest") or ""),
                    "sealed": bool(m.get("sealed", False)),
                    "size": int(m.get("size") or 0),
                    "files_count": len(m.get("files") or []) if isinstance(m.get("files"), list) else 0,
                    "created": str(m.get("created") or ""),
                })

    return {
        "ok": True,
        "org_pubkey": pk.get("pubkey") or "",
        "org_key_exists": bool(pk.get("key_exists")),
        "awseal_available": bool(_find_binary("awseal", home_dir)),
        "awshare_available": bool(_find_binary("awshare", home_dir)),
        "policy_seal": seal_res,
        "bundles_dir": str(bdir),
        "bundles": bundles,
        "bundles_count": len(bundles),
        "checked_at": _now_iso(),
    }


def _sanitize_secret_item(item: Any, *, default_scope: str = "org", default_scope_id: str = "default") -> Optional[Dict[str, Any]]:
    """Strip any raw secret value fields unconditionally; keep metadata only."""
    if isinstance(item, str):
        name = item.strip()
        return {"name": name, "scope": default_scope, "scope_id": default_scope_id, "rotation_status": "unknown"} if name else None
    if not isinstance(item, dict):
        return None
    clean: Dict[str, Any] = {}
    for k, v in item.items():
        kl = str(k).lower()
        if kl in _SECRET_FORBIDDEN_KEYS:
            continue
        if kl in _SECRET_METADATA_ALLOWLIST:
            clean[kl] = v
    if "name" not in clean and "key" in clean:
        clean["name"] = str(clean.pop("key"))
    if not clean.get("name"):
        return None
    clean.setdefault("scope", default_scope)
    clean.setdefault("scope_id", default_scope_id)
    clean.setdefault("rotation_status", "unknown")
    return clean


def get_secrets_metadata(
    *,
    home: Optional[Any] = None,
    secrets_url: Optional[str] = None,
    scope: str = "",
    scope_id: str = "",
) -> Dict[str, Any]:
    """Return scoped secret metadata from AitherSecrets (or local SQLite). NEVER returns raw values."""
    home_dir = _home(home)
    sec_url = _resolve_secrets_url(secrets_url, home_dir)
    sc = str(scope or "").strip()
    sid = str(scope_id or "").strip()

    if sc and sid:
        endpoint = f"{sec_url}/v1/secrets/scoped/{urllib.parse.quote(sc, safe='')}/{urllib.parse.quote(sid, safe='')}"
    else:
        endpoint = f"{sec_url}/secrets"

    res = _http("GET", endpoint, home_dir, timeout=PROBE_TIMEOUT_S)
    if res.get("status") == 200:
        body = res.get("body")
        raw_items: List[Any] = []
        if isinstance(body, list):
            raw_items = body
        elif isinstance(body, dict):
            for key in ("secrets", "items", "keys", "metadata", "data"):
                val = body.get(key)
                if isinstance(val, list):
                    raw_items = val
                    break
        items = []
        for it in raw_items:
            sanitized = _sanitize_secret_item(it, default_scope=sc or "org", default_scope_id=sid or "default")
            if sanitized:
                items.append(sanitized)
        return {
            "ok": True,
            "mode": "fairies-live",
            "secrets_url": sec_url,
            "scope": sc or "all",
            "scope_id": sid or "default",
            "secrets": items,
            "count": len(items),
            "values_redacted": True,
        }

    # Offline fallback: local-sovereign SQLite metadata table (never stores raw secret values)
    items = []
    try:
        with _DB_LOCK:
            conn = _open_db(home_dir)
            try:
                if sc and sid:
                    rows = conn.execute(
                        "SELECT name, scope, scope_id, version, rotation_status, driver, updated_at, created_at FROM secrets_metadata WHERE scope=? AND scope_id=? ORDER BY name",
                        (sc, sid),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT name, scope, scope_id, version, rotation_status, driver, updated_at, created_at FROM secrets_metadata ORDER BY scope, name"
                    ).fetchall()
                items = [dict(r) for r in rows]
            finally:
                conn.close()
    except Exception:
        pass

    return {
        "ok": True,
        "mode": "local-sovereign",
        "secrets_url": sec_url,
        "scope": sc or "all",
        "scope_id": sid or "default",
        "secrets": items,
        "count": len(items),
        "values_redacted": True,
    }


# ── 6. WorkOS Proxy + Local-Sovereign SQLite Fallback ────────────────────────

def workos_list_domains(
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http("GET", f"{id_url}/v1/workos/organizations/{urllib.parse.quote(tid, safe='')}/domains", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        domains = res["body"].get("domains") or res["body"].get("data") or []
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "domains": domains, "count": len(domains)}

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            rows = conn.execute("SELECT * FROM domains WHERE tenant_id=? ORDER BY created_at DESC", (tid,)).fetchall()
            domains = [dict(r) for r in rows]
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign", "tenant_id": tid, "domains": domains, "count": len(domains)}


def workos_add_domain(
    domain: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    dom = str(domain or "").strip().lower().rstrip(".")
    if not _DOMAIN_RE.fullmatch(dom):
        return {"ok": False, "error": "invalid_domain"}
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http(
        "POST",
        f"{id_url}/v1/workos/organizations/{urllib.parse.quote(tid, safe='')}/domains",
        home_dir,
        payload={"domain": dom},
        timeout=REST_TIMEOUT_S,
    )
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        body_doc = dict(res["body"])
        dom_obj = body_doc.get("domain") if isinstance(body_doc.get("domain"), dict) else body_doc
        return {"ok": True, "mode": "fairies-live", "domain": dom_obj}

    did = _new_id("dom")
    tok = f"aither-verify={secrets.token_hex(16)}"
    txt_host = f"_aither-verify.{dom}"
    now = _now_iso()
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            existing = conn.execute("SELECT * FROM domains WHERE tenant_id=? AND domain=?", (tid, dom)).fetchone()
            if existing:
                row = dict(existing)
            else:
                conn.execute(
                    """INSERT INTO domains (id, tenant_id, domain, verification_token, txt_host, txt_value, status, verified_at, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'pending', '', ?)""",
                    (did, tid, dom, tok, txt_host, tok, now),
                )
                conn.commit()
                row = dict(conn.execute("SELECT * FROM domains WHERE id=?", (did,)).fetchone())
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign", "domain": row}


def workos_verify_domain(
    domain_id: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
    txt_records: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    did = str(domain_id or "").strip()
    if not did or not _ID_RE.fullmatch(did):
        return {"ok": False, "error": "invalid_domain_id"}
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http(
        "POST",
        f"{id_url}/v1/workos/organizations/{urllib.parse.quote(tid, safe='')}/domains/{urllib.parse.quote(did, safe='')}/verify",
        home_dir,
        payload={},
        timeout=REST_TIMEOUT_S,
    )
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        body_doc = dict(res["body"])
        dom_obj = body_doc.get("domain") if isinstance(body_doc.get("domain"), dict) else body_doc
        return {
            "ok": True,
            "mode": "fairies-live",
            "verified": bool(body_doc.get("verified", dom_obj.get("status") == "verified")),
            "domain": dom_obj,
            "detail": str(body_doc.get("detail") or "DNS TXT record verified"),
        }
    if res.get("status") == 422 and isinstance(res.get("body"), dict):
        body_doc = dict(res["body"])
        dom_obj = body_doc.get("domain") if isinstance(body_doc.get("domain"), dict) else body_doc
        return {
            "ok": True,
            "mode": "fairies-live",
            "verified": False,
            "domain": dom_obj,
            "detail": str(body_doc.get("detail") or "DNS TXT verification failed"),
        }

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            row = conn.execute("SELECT * FROM domains WHERE tenant_id=? AND (id=? OR domain=?)", (tid, did, did.lower())).fetchone()
            if not row:
                return {"ok": False, "mode": "local-sovereign", "error": "domain_not_found"}
            rec = dict(row)
            expected = rec["txt_value"]
            observed: List[str] = [str(x).strip().strip('"') for x in (txt_records or [])]
            if txt_records is None and shutil.which("dig"):
                dig = _run_cli(["dig", "+short", "TXT", rec["txt_host"]], timeout=3.0)
                if dig["returncode"] == 0:
                    observed = [line.strip().strip('"') for line in dig["stdout"].splitlines() if line.strip()]
            verified = expected in observed
            if verified:
                now = _now_iso()
                conn.execute("UPDATE domains SET status='verified', verified_at=? WHERE id=?", (now, rec["id"]))
                conn.commit()
                rec["status"] = "verified"
                rec["verified_at"] = now
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "verified": verified,
        "domain": rec,
        "detail": "DNS TXT record matched" if verified else f"TXT record not found at {rec['txt_host']} (fail-closed)",
    }


def workos_generate_portal_link(
    intent: str = "sso",
    tenant_id: str = DEFAULT_TENANT_ID,
    return_url: str = "",
    ttl_seconds: int = 300,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    intent_clean = str(intent or "sso").strip().lower()
    if intent_clean not in VALID_PORTAL_INTENTS:
        return {"ok": False, "error": f"invalid_intent (expected one of {', '.join(sorted(VALID_PORTAL_INTENTS))})"}
    ttl = max(30, min(3600, int(ttl_seconds or 300)))
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    payload = {
        "tenant_id": tid,
        "intent": intent_clean,
        "return_url": str(return_url or "").strip(),
        "ttl_seconds": ttl,
    }
    res = _http("POST", f"{id_url}/v1/workos/portal/generate-link", home_dir, payload=payload, timeout=REST_TIMEOUT_S)
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        out = dict(res["body"])
        out.setdefault("ok", True)
        out["mode"] = "fairies-live"
        return out

    tok = f"wos_local_{secrets.token_urlsafe(24)}"
    exp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + ttl))
    now = _now_iso()
    link = f"{id_url}/v1/workos/portal/{tok}"
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            conn.execute(
                """INSERT INTO portal_links (token, tenant_id, intent, return_url, link, expires_at, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (tok, tid, intent_clean, payload["return_url"], link, exp_iso, now),
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "intent": intent_clean,
        "token": tok,
        "link": link,
        "expires_at": exp_iso,
        "ttl_seconds": ttl,
    }


def workos_list_sso_connections(
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http("GET", f"{id_url}/v1/workos/sso/connections?tenant_id={urllib.parse.quote(tid, safe='')}", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        conns = res["body"].get("connections") or res["body"].get("data") or []
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "connections": conns, "count": len(conns)}

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            rows = conn.execute("SELECT * FROM sso_connections WHERE tenant_id=? ORDER BY created_at DESC", (tid,)).fetchall()
            conns = []
            for r in rows:
                d = dict(r)
                try:
                    d["domains"] = json.loads(d.pop("domains_json", "[]") or "[]")
                except Exception:
                    d["domains"] = []
                conns.append(d)
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign", "tenant_id": tid, "connections": conns, "count": len(conns)}


def workos_create_sso_connection(
    payload: Dict[str, Any],
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {"ok": False, "error": "invalid_payload"}
    name = str(payload.get("name") or "").strip()[:120]
    if not name:
        return {"ok": False, "error": "name_required"}
    ctype = str(payload.get("connection_type") or payload.get("protocol") or payload.get("type") or "oidc").strip().lower()
    if ctype not in ("saml", "oidc"):
        return {"ok": False, "error": "invalid_connection_type (expected saml or oidc)"}
    tid = _clean_tenant(payload.get("tenant_id"))
    domains = payload.get("domains") if isinstance(payload.get("domains"), list) else []
    clean_domains = [str(d).strip().lower() for d in domains if _DOMAIN_RE.fullmatch(str(d).strip().lower())]

    home_dir = _home(home)
    id_url = _resolve_server_url(server_url, home_dir)
    issuer_val = str(payload.get("issuer_url") or payload.get("issuer") or "").strip()[:300]
    entity_val = str(payload.get("idp_entity_id") or payload.get("entity_id") or "").strip()[:300]
    sso_url_val = str(
        payload.get("idp_sso_url")
        or payload.get("metadata_url")
        or payload.get("acs_url")
        or issuer_val
        or ""
    ).strip()[:300]
    provider_val = str(payload.get("provider") or ("saml" if ctype == "saml" else "oidc")).strip()[:64]
    req_body = {
        "tenant_id": tid,
        "name": name,
        "connection_type": ctype,
        "provider": provider_val,
        "domains": clean_domains,
        "issuer": issuer_val,
        "issuer_url": issuer_val,
        "entity_id": entity_val,
        "idp_entity_id": entity_val,
        "acs_url": str(payload.get("acs_url") or "").strip()[:300],
        "idp_sso_url": sso_url_val,
        "client_id": str(payload.get("client_id") or "").strip()[:160],
    }
    res = _http("POST", f"{id_url}/v1/workos/sso/connections", home_dir, payload=req_body, timeout=REST_TIMEOUT_S)
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        body_doc = dict(res["body"])
        conn_obj = body_doc.get("connection") if isinstance(body_doc.get("connection"), dict) else body_doc
        return {"ok": True, "mode": "fairies-live", "connection": conn_obj}

    cid = _new_id("conn")
    now = _now_iso()
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            conn.execute(
                """INSERT INTO sso_connections
                   (id, tenant_id, name, connection_type, state, domains_json, issuer, entity_id, acs_url, client_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)""",
                (cid, tid, name, ctype, json.dumps(clean_domains), req_body["issuer"], req_body["entity_id"], req_body["acs_url"], req_body["client_id"], now, now),
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "connection": {
            "id": cid,
            "tenant_id": tid,
            "name": name,
            "connection_type": ctype,
            "state": "active",
            "domains": clean_domains,
            "issuer": req_body["issuer"],
            "entity_id": req_body["entity_id"],
            "acs_url": req_body["acs_url"],
            "client_id": req_body["client_id"],
            "created_at": now,
            "updated_at": now,
        },
    }


def workos_list_fga_warrants(
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    permits = awpermit_list_permits(home=home_dir).get("permits") or []
    res = _http("GET", f"{id_url}/v1/workos/fga/warrants?tenant_id={urllib.parse.quote(tid, safe='')}", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        warrants = res["body"].get("warrants") or res["body"].get("data") or []
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "warrants": warrants, "permits": permits, "count": len(warrants)}

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            rows = conn.execute("SELECT * FROM fga_warrants WHERE tenant_id=? ORDER BY created_at DESC", (tid,)).fetchall()
            warrants = [dict(r) for r in rows]
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign", "tenant_id": tid, "warrants": warrants, "permits": permits, "count": len(warrants)}


def workos_create_fga_warrant(
    subject: str,
    relation: str,
    obj: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    subj = str(subject or "").strip()
    rel = str(relation or "").strip()
    target = str(obj or "").strip()
    if not subj or not rel or not target:
        return {"ok": False, "error": "subject_relation_object_required"}
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    req_body = {"tenant_id": tid, "subject": subj, "relation": rel, "object": target}
    res = _http("POST", f"{id_url}/v1/workos/fga/warrants", home_dir, payload=req_body, timeout=REST_TIMEOUT_S)
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        body_doc = dict(res["body"])
        war_obj = body_doc.get("warrant") if isinstance(body_doc.get("warrant"), dict) else body_doc
        return {"ok": True, "mode": "fairies-live", "warrant": war_obj}

    wid = _new_id("war")
    now = _now_iso()
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            existing = conn.execute(
                "SELECT * FROM fga_warrants WHERE tenant_id=? AND subject=? AND relation=? AND object=?",
                (tid, subj, rel, target),
            ).fetchone()
            if existing:
                row = dict(existing)
            else:
                conn.execute(
                    "INSERT INTO fga_warrants (id, tenant_id, subject, relation, object, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (wid, tid, subj, rel, target, now),
                )
                conn.commit()
                row = dict(conn.execute("SELECT * FROM fga_warrants WHERE id=?", (wid,)).fetchone())
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign", "warrant": row}


def workos_fga_check(
    subject: str,
    relation: str,
    obj: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Check FGA warrant (ReBAC) against FAIRIES server or local SQLite (fail-closed)."""
    subj = str(subject or "").strip()
    rel = str(relation or "").strip()
    target = str(obj or "").strip()
    if not subj or not rel or not target:
        return {"ok": False, "allowed": False, "error": "subject_relation_object_required"}
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    req_body = {"tenant_id": tid, "subject": subj, "relation": rel, "object": target}
    res = _http("POST", f"{id_url}/v1/workos/fga/check", home_dir, payload=req_body, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        out = dict(res["body"])
        out.setdefault("ok", True)
        out["allowed"] = bool(out.get("allowed", out.get("result") == "authorized"))
        out["mode"] = "fairies-live"
        return out

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            row = conn.execute(
                "SELECT id FROM fga_warrants WHERE tenant_id=? AND subject=? AND relation=? AND object=? LIMIT 1",
                (tid, subj, rel, target),
            ).fetchone()
        finally:
            conn.close()
    allowed = row is not None
    return {
        "ok": True,
        "mode": "local-sovereign",
        "allowed": allowed,
        "result": "authorized" if allowed else "not_authorized",
        "tenant_id": tid,
        "subject": subj,
        "relation": rel,
        "object": target,
    }
