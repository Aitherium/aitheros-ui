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

import getpass
import ipaddress
import json
import math
import os
import re
import secrets
import shutil
import socket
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
_WORKOS_MESH_GPU = ""
try:
    from awnix_mesh_config import get_gpu_host as _get_workos_gpu_host
    _WORKOS_MESH_GPU = _get_workos_gpu_host()
except Exception:
    _WORKOS_MESH_GPU = os.environ.get("AWNIX_5090_HOST", "").strip()

FAIRIES_IDENTITY_CANDIDATES: Tuple[str, ...] = tuple(
    u for u in (
        "https://idp.aitherium.com",
        f"https://{_WORKOS_MESH_GPU}:8115" if _WORKOS_MESH_GPU else "",
        "http://127.0.0.1:8115",
    ) if u
)
FAIRIES_SECRETS_CANDIDATES: Tuple[str, ...] = tuple(
    u for u in (
        f"https://{_WORKOS_MESH_GPU}:8111" if _WORKOS_MESH_GPU else "",
        "http://127.0.0.1:8111",
    ) if u
)
DISCOVERY_CACHE_TTL_S = 10.0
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
VALID_MFA_METHODS = frozenset({"webauthn", "totp", "passkey", "recovery_code", "sms"})
VALID_MFA_POLICIES = frozenset({"strict", "required", "nudge", "disabled"})
VALID_RADAR_ENTRY_TYPES = frozenset({"ip", "domain", "email", "user_agent"})
LOCAL_BRICKS = ("awiam", "awdit", "awseal", "awshare", "awbac", "awpermit")

DEFAULT_RADAR_POLICY: Dict[str, Any] = {
    "brute_force_max_attempts": 5,
    "brute_force_window_s": 900,
    "impossible_travel_enabled": True,
    "bot_protection_enabled": True,
    "block_disposable_email": True,
}
DEFAULT_MFA_POLICIES: Tuple[Dict[str, Any], ...] = (
    {"role": "admin", "required": True, "policy": "required", "methods": ["webauthn", "totp"], "grace_period_days": 0},
    {"role": "operator", "required": True, "policy": "required", "methods": ["webauthn", "totp"], "grace_period_days": 7},
    {"role": "member", "required": False, "policy": "nudge", "methods": ["webauthn", "totp"], "grace_period_days": 14},
)

_TENANT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_DOMAIN_RE = re.compile(r"^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/+-]{0,127}$")
_EVENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_FIELD_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,63}$")
_HEX_KEY_RE = re.compile(r"^[0-9a-fA-F]{32,128}$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$")
_ROLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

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


def _parse_strict_int(
    val: Any,
    default: Optional[int] = None,
    *,
    min_val: Optional[int] = None,
    max_val: Optional[int] = None,
    field: str = "value",
) -> Tuple[Optional[int], Optional[str]]:
    if val is None:
        if default is None:
            return None, f"invalid {field}: must be an integer"
        v = int(default)
    elif isinstance(val, bool):
        return None, f"invalid {field}: must be an integer"
    elif isinstance(val, float):
        if math.isnan(val) or math.isinf(val) or not val.is_integer():
            return None, f"invalid {field}: must be an integer"
        v = int(val)
    elif isinstance(val, int):
        v = val
    elif isinstance(val, str):
        s = val.strip()
        if not s:
            return None, f"invalid {field}: must be an integer"
        try:
            v = int(s, 10)
        except ValueError:
            return None, f"invalid {field}: must be an integer"
    else:
        return None, f"invalid {field}: must be an integer"
    if min_val is not None and v < min_val:
        return None, f"invalid {field}: out of range (min {min_val})"
    if max_val is not None and v > max_val:
        return None, f"invalid {field}: out of range (max {max_val})"
    return v, None


def _parse_strict_float(
    val: Any,
    default: Optional[float] = None,
    *,
    field: str = "value",
) -> Tuple[Optional[float], Optional[str]]:
    if val is None:
        if default is None:
            return None, f"invalid {field}: must be a finite number"
        return float(default), None
    if isinstance(val, bool):
        return None, f"invalid {field}: must be a finite number"
    if isinstance(val, (int, float)):
        f = float(val)
    elif isinstance(val, str):
        s = val.strip()
        if not s:
            return None, f"invalid {field}: must be a finite number"
        try:
            f = float(s)
        except ValueError:
            return None, f"invalid {field}: must be a finite number"
    else:
        return None, f"invalid {field}: must be a finite number"
    if not math.isfinite(f):
        return None, f"invalid {field}: must be finite"
    return f, None


def _coerce_safe_int(val: Any, default: int) -> int:
    parsed, err = _parse_strict_int(val, default)
    return parsed if (err is None and parsed is not None) else default


def _coerce_safe_float(val: Any, default: float) -> float:
    parsed, err = _parse_strict_float(val, default)
    return parsed if (err is None and parsed is not None) else default


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                return doc
    except Exception:
        pass
    return {}


_DISCOVERY_CACHE: Dict[Tuple[str, str, Tuple[str, ...], int], Tuple[str, float]] = {}
_DISCOVERY_LOCK = threading.RLock()


def _clear_discovery_cache() -> None:
    with _DISCOVERY_LOCK:
        _DISCOVERY_CACHE.clear()


def _workos_cfg_path(home_dir: Path) -> Path:
    return home_dir / ".config" / "awnix" / "workos" / "config.json"


def _workos_cfg(home_dir: Path) -> Dict[str, Any]:
    return _read_json(_workos_cfg_path(home_dir))


def _write_json_0600(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    raw = json.dumps(data, indent=2, sort_keys=True) + "\n"
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}.{uuid.uuid4().hex[:6]}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, raw.encode("utf-8"))
    finally:
        os.close(fd)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(str(tmp), str(path))


def _probe_candidates(
    kind: str,
    candidates: Tuple[str, ...],
    probe_path: str,
    fallback_url: str,
    home_dir: Path,
) -> str:
    cache_key = (kind, str(home_dir), candidates, id(_http))
    now = time.monotonic()
    with _DISCOVERY_LOCK:
        cached = _DISCOVERY_CACHE.get(cache_key)
        if cached and now < cached[1]:
            return cached[0]

    selected = ""
    reachable_fallback = ""
    for raw_cand in candidates:
        cand = _clean_url(raw_cand)
        if not cand:
            continue
        res = _http("GET", f"{cand}{probe_path}", home_dir, timeout=PROBE_TIMEOUT_S)
        st = res.get("status")
        if st == 200:
            selected = cand
            break
        if st in (401, 403) and not reachable_fallback:
            reachable_fallback = cand

    resolved = selected or reachable_fallback or fallback_url
    with _DISCOVERY_LOCK:
        _DISCOVERY_CACHE[cache_key] = (resolved, time.monotonic() + DISCOVERY_CACHE_TTL_S)
    return resolved


def _resolve_server_url(server_url: Optional[str], home_dir: Path) -> str:
    cfg = _workos_cfg(home_dir)
    explicit = (
        _clean_url(server_url)
        or _clean_url(os.environ.get("AWNIX_WORKOS_SERVER_URL"))
        or _clean_url(os.environ.get("AITHER_WORKOS_SERVER_URL"))
        or _clean_url(os.environ.get("AITHER_IDENTITY_URL"))
        or _clean_url(os.environ.get("FAIRIES_SERVER_URL"))
        or _clean_url(cfg.get("server_url"))
    )
    if explicit:
        return explicit
    return _probe_candidates(
        "identity",
        FAIRIES_IDENTITY_CANDIDATES,
        "/v1/workos/status",
        DEFAULT_FAIRIES_IDENTITY_URL,
        home_dir,
    )


def _resolve_secrets_url(secrets_url: Optional[str], home_dir: Path) -> str:
    cfg = _workos_cfg(home_dir)
    explicit = (
        _clean_url(secrets_url)
        or _clean_url(os.environ.get("AWNIX_SECRETS_URL"))
        or _clean_url(os.environ.get("AITHER_SECRETS_URL"))
        or _clean_url(cfg.get("secrets_url"))
    )
    if explicit:
        return explicit
    return _probe_candidates(
        "secrets",
        FAIRIES_SECRETS_CANDIDATES,
        "/health/detail",
        DEFAULT_FAIRIES_SECRETS_URL,
        home_dir,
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


def _find_ca_bundle(home_dir: Optional[Path] = None) -> str:
    candidates: List[Path] = []
    for env_key in ("AITHER_CA_BUNDLE", "SSL_CERT_FILE"):
        val = os.environ.get(env_key, "").strip()
        if val:
            candidates.append(Path(val).expanduser())
    if home_dir is not None:
        candidates.extend([
            home_dir / ".aither" / "tls" / "ca-bundle-with-fleet.pem",
            home_dir / ".aither" / "aithernet-ca-bundle.pem",
        ])
    candidates.extend([
        Path.home() / ".aither" / "tls" / "ca-bundle-with-fleet.pem",
        Path.home() / ".aither" / "aithernet-ca-bundle.pem",
        Path("/etc/aither/tls/ca-bundle-with-fleet.pem"),
        Path("/etc/aither/ca.pem"),
    ])
    for cand in candidates:
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    return ""


def _ssl_context(url: str, home_dir: Optional[Path] = None) -> Tuple[Optional[ssl.SSLContext], bool]:
    if not url.lower().startswith("https://"):
        return None, True
    ca_bundle = _find_ca_bundle(home_dir)
    if ca_bundle:
        try:
            ctx = ssl.create_default_context()
            ctx.load_verify_locations(cafile=ca_bundle)
            return ctx, True
        except Exception:
            pass
    if _is_loopback(url):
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
CREATE TABLE IF NOT EXISTS authkit_sessions (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    subject TEXT NOT NULL DEFAULT '',
    is_current INTEGER NOT NULL DEFAULT 0,
    revoked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_active TEXT NOT NULL,
    expires_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS authkit_invites (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    email TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'member',
    status TEXT NOT NULL DEFAULT 'pending',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS authkit_mfa_policies (
    tenant_id TEXT NOT NULL DEFAULT 'default',
    role TEXT NOT NULL,
    required INTEGER NOT NULL DEFAULT 0,
    policy TEXT NOT NULL DEFAULT 'nudge',
    methods_json TEXT NOT NULL DEFAULT '["webauthn","totp"]',
    grace_period_days INTEGER NOT NULL DEFAULT 14,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (tenant_id, role)
);
CREATE TABLE IF NOT EXISTS radar_policies (
    tenant_id TEXT PRIMARY KEY,
    brute_force_max_attempts INTEGER NOT NULL DEFAULT 5,
    brute_force_window_s INTEGER NOT NULL DEFAULT 900,
    impossible_travel_enabled INTEGER NOT NULL DEFAULT 1,
    bot_protection_enabled INTEGER NOT NULL DEFAULT 1,
    block_disposable_email INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS radar_events (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    event_type TEXT NOT NULL,
    verdict TEXT NOT NULL DEFAULT 'allow',
    risk_score REAL NOT NULL DEFAULT 0.0,
    ip_address TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS radar_blocklist (
    id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL DEFAULT 'default',
    entry_type TEXT NOT NULL,
    value TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(tenant_id, entry_type, value)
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
            "initialized": False,
        }
        if name == "awiam":
            st = _awiam_store_path(home_dir)
            entry["store_path"] = str(st)
            entry["store_exists"] = st.is_file()
            entry["initialized"] = entry["store_exists"]
        elif name == "awdit":
            lg = _awdit_log_path(home_dir)
            entry["log_path"] = str(lg)
            entry["log_exists"] = lg.is_file()
            entry["initialized"] = entry["log_exists"]
        elif name == "awbac":
            pol = _awbac_policy_path(home_dir)
            entry["policy_path"] = str(pol)
            entry["policy_exists"] = pol.is_file()
            entry["initialized"] = entry["policy_exists"]
        elif name == "awseal":
            kp = _awseal_key_path(home_dir)
            entry["key_path"] = str(kp)
            entry["key_exists"] = kp.is_file()
            entry["initialized"] = entry["key_exists"]
        elif name == "awshare":
            bd = _awshare_bundles_dir(home_dir)
            entry["bundles_dir"] = str(bd)
            entry["bundles_exists"] = bd.is_dir()
            entry["initialized"] = entry["bundles_exists"]
        elif name == "awpermit":
            pd = _awpermit_dir(home_dir)
            entry["permits_dir"] = str(pd)
            entry["permits_exists"] = pd.is_dir()
            entry["initialized"] = entry["permits_exists"]
        bricks[name] = entry
    return bricks


def get_workos_posture(
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
    secrets_url: Optional[str] = None,
    tenant_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Live probe of FAIRIES Server (AitherIdentity + AitherSecrets) + real local aw* brick status."""
    t0 = time.monotonic()
    home_dir = _home(home)
    id_url = _resolve_server_url(server_url, home_dir)
    sec_url = _resolve_secrets_url(secrets_url, home_dir)
    status_qs = f"?tenant_id={urllib.parse.quote(_clean_tenant(tenant_id), safe='')}" if tenant_id else ""

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_id = pool.submit(_http, "GET", f"{id_url}/v1/workos/status{status_qs}", home_dir, timeout=PROBE_TIMEOUT_S)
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
    cfg = _workos_cfg(home_dir)
    enrolled_flag = bool(cfg.get("enrolled"))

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
        "enrolled": enrolled_flag,
        "enrollment": {
            "enrolled": enrolled_flag,
            "tenant_id": str(cfg.get("tenant_id") or DEFAULT_TENANT_ID),
            "org_name": str(cfg.get("org_name") or ""),
            "org_pubkey": str(cfg.get("org_pubkey") or ""),
            "workstation_pubkey": str(cfg.get("workstation_pubkey") or ""),
            "enrolled_device_id": str(cfg.get("enrolled_device_id") or ""),
            "enrolled_at": str(cfg.get("enrolled_at") or ""),
            "mode": str(cfg.get("enrollment_mode") or ""),
        },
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
        "bricks_initialized": sum(1 for b in bricks.values() if b.get("initialized")),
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

    has_verdict_json = bool(parsed) and (
        "ok" in parsed or "problems" in parsed or "count" in parsed
    )
    err_detail = (run.get("stderr") or run.get("error") or "").strip()[:200]

    if rc == 0:
        status = "verified"
        call_ok = True
    elif rc == 1:
        if has_verdict_json and parsed.get("ok") is not True:
            status = "tampered"
            call_ok = True
        else:
            status = "error"
            call_ok = False
            if not err_detail:
                err_detail = (run.get("stdout") or f"awdit_exit_{rc}").strip()[:200]
    else:
        status = "missing" if not lg.is_file() else "unjudged"
        call_ok = True

    res: Dict[str, Any] = {
        "ok": call_ok,
        "verified": rc == 0,
        "status": status,
        "exit_code": rc,
        "count": int(parsed.get("count") or 0),
        "head": str(parsed.get("head") or ""),
        "anchored": bool(parsed.get("anchored", False)),
        "problems": parsed.get("problems") if isinstance(parsed.get("problems"), list) else [],
        "detail": err_detail,
        "log_path": str(lg),
        "log_exists": lg.is_file(),
    }
    if not call_ok:
        res["error"] = err_detail or f"awdit_exit_{rc}"
    return res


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
    n_parsed, err_lim = _parse_strict_int(limit, 50, min_val=1, max_val=10000, field="limit")
    if err_lim is not None or n_parsed is None:
        return {"ok": False, "error": err_lim or "invalid limit"}
    n = max(1, min(500, n_parsed))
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
    """Format local `awdit` records into OCSF JSON and ship to FAIRIES `POST /v1/workos/audit/events` (fallback `/audit/events`)."""
    home_dir = _home(home)
    tail_res = awdit_tail(limit=limit, home=home_dir, log_path=log_path, server_url=server_url)
    if not tail_res.get("ok"):
        return tail_res
    records = tail_res.get("records") or []
    ocsf_events = [format_awdit_record_ocsf(r) for r in records if isinstance(r, dict)]
    if not ocsf_events:
        return {"ok": True, "mode": "local-sovereign", "shipped": 0, "formatted": 0, "events": []}

    id_url = _resolve_server_url(server_url, home_dir)
    shipped = 0
    errors: List[str] = []
    mode = "local-sovereign"
    target_endpoint = f"{id_url}/v1/workos/audit/events"
    fallback_endpoint = f"{id_url}/audit/events"
    used_endpoint = target_endpoint

    for ev in ocsf_events:
        res = _http("POST", used_endpoint, home_dir, payload=ev, timeout=REST_TIMEOUT_S)
        if res.get("status") in (404, 405) and used_endpoint != fallback_endpoint:
            used_endpoint = fallback_endpoint
            res = _http("POST", used_endpoint, home_dir, payload=ev, timeout=REST_TIMEOUT_S)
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
        "endpoint": used_endpoint,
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
    if policy_dir:
        pdir = Path(policy_dir).expanduser()
    else:
        policy_sub = home_dir / ".config" / "awnix" / "workos" / "policy"
        workos_root = home_dir / ".config" / "awnix" / "workos"
        if (policy_sub / "awseal.json").is_file():
            pdir = policy_sub
        elif (workos_root / "awseal.json").is_file():
            pdir = workos_root
        else:
            pdir = policy_sub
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
    ttl_parsed, err_ttl = _parse_strict_int(ttl_seconds, 300, min_val=1, max_val=86400, field="ttl_seconds")
    if err_ttl is not None or ttl_parsed is None:
        return {"ok": False, "error": err_ttl or "invalid ttl_seconds"}
    ttl = max(30, min(3600, ttl_parsed))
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


# ── 7. 1-Click Workstation Enrollment & Signed Policy Bootstrap (P0-3) ───────

def _local_operator_id() -> str:
    raw = ""
    try:
        raw = getpass.getuser() or ""
    except Exception:
        raw = os.environ.get("USER") or ""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "", raw.strip())[:64]
    if cleaned and _ID_RE.fullmatch(cleaned):
        return cleaned
    return "operator"


def _default_awbac_policy(operator_id: str) -> Dict[str, Any]:
    return {
        "roles": {
            "viewer": {
                "grants": ["audit:read:*", "domains:read:*", "sso:read:*", "status:read:*"],
                "inherits": [],
            },
            "operator": {
                "grants": ["directory:sync:*", "permits:verify:*", "radar:read:*", "secrets:metadata:*"],
                "inherits": ["viewer"],
            },
            "admin": {
                "grants": [
                    "domains:write:*",
                    "sso:write:*",
                    "fga:write:*",
                    "radar:write:*",
                    "authkit:write:*",
                    "policy:write:*",
                ],
                "inherits": ["operator"],
            },
        },
        "subjects": {
            operator_id: ["admin"],
            "workstation:local": ["operator"],
        },
    }


def _is_valid_awbac_policy(doc: Any) -> bool:
    return (
        isinstance(doc, dict)
        and isinstance(doc.get("roles"), dict)
        and isinstance(doc.get("subjects"), dict)
    )


def workos_enroll_workstation(
    tenant_id: str = DEFAULT_TENANT_ID,
    org_name: str = "",
    server_url: Optional[str] = None,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """1-click idempotent workstation enrollment + local aw* sovereign brick bootstrap.

    Calls FAIRIES `POST /v1/workos/workstation/enroll` / `GET /v1/workos/workstation/bundle`
    when live, or runs clean `local-sovereign` bootstrap when offline. Never fails hard if
    `aw*` binaries are absent (e.g. headless CI runner) — reports `available: false` per brick.
    """
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    org_clean = str(org_name or "").strip()[:120]
    local_user = _local_operator_id()
    enrolled_at = _now_iso()

    workos_dir = home_dir / ".config" / "awnix" / "workos"
    workos_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    policy_subdir = workos_dir / "policy"
    policy_subdir.mkdir(parents=True, exist_ok=True, mode=0o700)

    prev_cfg = _workos_cfg(home_dir)
    device_id = str(prev_cfg.get("enrolled_device_id") or "").strip() or _new_id("wkst")
    steps: List[Dict[str, Any]] = []
    bricks_initialized: Dict[str, Dict[str, Any]] = {}

    # Step 1: Ensure local awseal keypair (idempotent — never overwrites existing key)
    awseal_bin = _find_binary("awseal", home_dir)
    key_path = _awseal_key_path(home_dir)
    workstation_pubkey = ""
    if awseal_bin:
        key_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not key_path.is_file():
            kg = _run_cli([awseal_bin, "keygen", "--path", str(key_path)])
            if kg["returncode"] == 0 and key_path.is_file():
                try:
                    os.chmod(key_path, 0o600)
                except OSError:
                    pass
                steps.append({"step": "awseal_keygen", "ok": True, "available": True, "status": "created", "detail": str(key_path)})
            else:
                steps.append({
                    "step": "awseal_keygen",
                    "ok": False,
                    "available": True,
                    "status": "error",
                    "detail": (kg["stderr"] or kg["error"] or "keygen_failed").strip()[:200],
                })
        else:
            steps.append({"step": "awseal_keygen", "ok": True, "available": True, "status": "existing", "detail": str(key_path)})
        pk_res = awseal_pubkey(key_path=key_path, home=home_dir)
        workstation_pubkey = str(pk_res.get("pubkey") or "")
    else:
        steps.append({"step": "awseal_keygen", "ok": True, "available": False, "status": "unavailable", "detail": "awseal binary not installed"})

    # Step 2: FAIRIES workstation enroll / signed trust bundle fetch (with offline fallback)
    mode = "local-sovereign"
    bundle: Dict[str, Any] = {}
    id_url = _resolve_server_url(server_url, home_dir)
    try:
        hostname = socket.gethostname()[:128]
    except Exception:
        hostname = "workstation"

    enroll_payload = {
        "tenant_id": tid,
        "org_name": org_clean,
        "hostname": hostname,
        "device_id": device_id,
        "os_edition": "uprizeos",
        "device_pubkey": workstation_pubkey,
    }
    en_res = _http("POST", f"{id_url}/v1/workos/workstation/enroll", home_dir, payload=enroll_payload, timeout=REST_TIMEOUT_S)
    if en_res.get("status") in (200, 201) and isinstance(en_res.get("body"), dict):
        bundle = dict(en_res["body"])
        mode = "fairies-live"
    if not bundle or not _is_valid_awbac_policy(bundle.get("awbac_policy")):
        if en_res.get("status") is not None:
            b_res = _http(
                "GET",
                f"{id_url}/v1/workos/workstation/bundle?tenant_id={urllib.parse.quote(tid, safe='')}&device_id={urllib.parse.quote(device_id, safe='')}",
                home_dir,
                timeout=REST_TIMEOUT_S,
            )
            if b_res.get("status") == 200 and isinstance(b_res.get("body"), dict):
                merged = dict(b_res["body"])
                merged.update({k: v for k, v in bundle.items() if v})
                bundle = merged
                mode = "fairies-live"

    enrolled_device_id = str(bundle.get("enrolled_device_id") or bundle.get("device_id") or device_id)
    server_org_pubkey = str(bundle.get("org_pubkey") or "").strip()
    org_pubkey = server_org_pubkey or workstation_pubkey
    signature_alg = str(bundle.get("signature_alg") or "").strip()

    steps.append({
        "step": "fairies_bundle",
        "ok": True,
        "status": "synced" if mode == "fairies-live" else "offline_fallback",
        "detail": f"{id_url} ({signature_alg or 'local'})" if mode == "fairies-live" else "FAIRIES offline — using local-sovereign bootstrap",
    })

    # Cache any FGA warrants received in the signed bundle into local SQLite
    server_warrants = bundle.get("fga_warrants")
    if isinstance(server_warrants, list) and server_warrants:
        try:
            with _DB_LOCK:
                conn = _open_db(home_dir)
                try:
                    for w in server_warrants:
                        if not isinstance(w, dict):
                            continue
                        subj = str(w.get("subject") or "").strip()
                        if not subj and w.get("subject_id"):
                            subj = f"{str(w.get('subject_type') or 'user').strip()}:{str(w.get('subject_id')).strip()}"
                        rel = str(w.get("relation") or "").strip()
                        obj = str(w.get("object") or "").strip()
                        if not obj and w.get("resource_id"):
                            obj = f"{str(w.get('resource_type') or 'resource').strip()}:{str(w.get('resource_id')).strip()}"
                        if subj and rel and obj:
                            wid = str(w.get("id") or _new_id("war"))
                            conn.execute(
                                "INSERT OR IGNORE INTO fga_warrants (id, tenant_id, subject, relation, object, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                                (wid, tid, subj, rel, obj, str(w.get("created_at") or enrolled_at)),
                            )
                    conn.commit()
                finally:
                    conn.close()
        except Exception:
            pass

    # Step 3: Write awbac policy (synced from FAIRIES or default enterprise least-privilege)
    pol_path = _awbac_policy_path(home_dir)
    pol_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    server_policy = bundle.get("awbac_policy")
    if _is_valid_awbac_policy(server_policy):
        policy_doc = server_policy
        pol_status = "synced"
    elif pol_path.is_file() and _is_valid_awbac_policy(_read_json(pol_path)):
        policy_doc = _read_json(pol_path)
        pol_status = "existing"
    else:
        policy_doc = _default_awbac_policy(local_user)
        pol_status = "written"

    pol_text = json.dumps(policy_doc, indent=2, sort_keys=True) + "\n"
    pol_path.write_text(pol_text, encoding="utf-8")
    (policy_subdir / "awbac-policy.json").write_text(pol_text, encoding="utf-8")
    awbac_avail = bool(_find_binary("awbac", home_dir))
    bricks_initialized["awbac"] = {
        "available": awbac_avail,
        "initialized": pol_path.is_file(),
        "policy_path": str(pol_path),
        "status": pol_status if awbac_avail else "policy_written_cli_unavailable",
    }
    steps.append({"step": "awbac_policy", "ok": True, "available": awbac_avail, "status": pol_status, "detail": str(pol_path)})

    # Step 4: Persist enrollment metadata to config.json BEFORE sealing workos_dir
    if not signature_alg:
        signature_alg = "local-awseal" if (awseal_bin and key_path.is_file()) else "none"
    new_cfg = dict(prev_cfg)
    new_cfg.update({
        "enrolled": True,
        "tenant_id": tid,
        "org_name": org_clean or str(prev_cfg.get("org_name") or ""),
        "enrolled_device_id": enrolled_device_id,
        "org_pubkey": org_pubkey,
        "workstation_pubkey": workstation_pubkey,
        "signature_alg": signature_alg,
        "enrollment_mode": mode,
        "enrolled_at": enrolled_at,
    })
    if mode == "fairies-live":
        new_cfg["enrolled_server_url"] = id_url
    _write_json_0600(_workos_cfg_path(home_dir), new_cfg)

    # Step 5: Seal policy_subdir first, then workos_dir so both verify cleanly
    sealed = False
    seal_detail = "awseal binary not installed"
    if awseal_bin and key_path.is_file():
        s_pol = _run_cli([awseal_bin, "sign", str(policy_subdir), "--subject", f"workos-policy:{tid}", "--key-path", str(key_path)])
        s_root = _run_cli([awseal_bin, "sign", str(workos_dir), "--subject", f"workos-config:{tid}", "--key-path", str(key_path)])
        sealed = s_pol["returncode"] == 0 and s_root["returncode"] == 0
        seal_detail = str(workos_dir / "awseal.json") if sealed else (s_root["stderr"] or s_pol["stderr"] or "seal_failed").strip()[:200]
        steps.append({"step": "awseal_sign", "ok": sealed, "available": True, "status": "sealed" if sealed else "error", "detail": seal_detail})
    else:
        steps.append({"step": "awseal_sign", "ok": True, "available": bool(awseal_bin), "status": "unavailable", "detail": seal_detail})

    bricks_initialized["awseal"] = {
        "available": bool(awseal_bin),
        "initialized": key_path.is_file(),
        "key_path": str(key_path),
        "sealed": sealed,
        "status": "sealed" if sealed else ("unavailable" if not awseal_bin else "unsealed"),
    }

    # Step 6: Sync initial principals into awiam store
    awiam_bin = _find_binary("awiam", home_dir)
    awiam_store = _awiam_store_path(home_dir)
    if awiam_bin:
        server_snapshot = bundle.get("awiam_snapshot")
        iam_status = "bootstrapped"
        if isinstance(server_snapshot, dict) and isinstance(server_snapshot.get("users"), list) and server_snapshot["users"]:
            sync_r = sync_directory_to_awiam(server_snapshot, home=home_dir, store_path=awiam_store)
            iam_status = "synced" if sync_r.get("ok") else "sync_error"
        cur_principals = awiam_list_principals(home=home_dir, store_path=awiam_store)
        existing_ids = {p["id"] for p in (cur_principals.get("principals") or [])}
        if not existing_ids:
            add_r = awiam_add_principal(local_user, email=f"{local_user}@workstation.local", home=home_dir, store_path=awiam_store)
            if add_r.get("ok"):
                existing_ids.add(local_user)
                iam_status = "bootstrapped"
            else:
                iam_status = str(add_r.get("error") or "add_failed")
        elif iam_status == "bootstrapped":
            iam_status = "existing"
        final_p = awiam_list_principals(home=home_dir, store_path=awiam_store)
        p_count = int(final_p.get("count") or len(existing_ids))
        bricks_initialized["awiam"] = {
            "available": True,
            "initialized": awiam_store.is_file(),
            "store_path": str(awiam_store),
            "principals_count": p_count,
            "status": iam_status,
        }
        steps.append({"step": "awiam_sync", "ok": awiam_store.is_file(), "available": True, "status": iam_status, "detail": f"{p_count} principal(s)"})
    else:
        bricks_initialized["awiam"] = {
            "available": False,
            "initialized": awiam_store.is_file(),
            "store_path": str(awiam_store),
            "principals_count": 0,
            "status": "unavailable",
        }
        steps.append({"step": "awiam_sync", "ok": True, "available": False, "status": "unavailable", "detail": "awiam binary not installed"})

    # Step 7: Append workstation.enrolled event to awdit audit chain
    awdit_bin = _find_binary("awdit", home_dir)
    awdit_log = _awdit_log_path(home_dir)
    if awdit_bin:
        ev_r = awdit_append(
            "workstation.enrolled",
            actor=local_user,
            action="enroll",
            target=f"tenant:{tid}",
            outcome="allow",
            fields={"mode": mode, "device_id": enrolled_device_id, "org_name": org_clean or tid},
            home=home_dir,
            log_path=awdit_log,
        )
        bricks_initialized["awdit"] = {
            "available": True,
            "initialized": awdit_log.is_file(),
            "log_path": str(awdit_log),
            "event_hash": str(ev_r.get("hash") or ""),
            "status": "appended" if ev_r.get("ok") else str(ev_r.get("error") or "append_failed"),
        }
        steps.append({
            "step": "awdit_event",
            "ok": bool(ev_r.get("ok")),
            "available": True,
            "status": "appended" if ev_r.get("ok") else "error",
            "detail": str(ev_r.get("hash") or ev_r.get("error") or ""),
        })
    else:
        bricks_initialized["awdit"] = {
            "available": False,
            "initialized": awdit_log.is_file(),
            "log_path": str(awdit_log),
            "event_hash": "",
            "status": "unavailable",
        }
        steps.append({"step": "awdit_event", "ok": True, "available": False, "status": "unavailable", "detail": "awdit binary not installed"})

    # Step 8: Ensure awshare and awpermit directories exist
    share_dir = _awshare_bundles_dir(home_dir)
    permit_dir = _awpermit_dir(home_dir)
    share_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    permit_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    awshare_avail = bool(_find_binary("awshare", home_dir))
    awpermit_avail = bool(_find_binary("awpermit", home_dir))
    bricks_initialized["awshare"] = {
        "available": awshare_avail,
        "initialized": share_dir.is_dir(),
        "bundles_dir": str(share_dir),
        "status": "ready" if awshare_avail else "dir_ready_cli_unavailable",
    }
    bricks_initialized["awpermit"] = {
        "available": awpermit_avail,
        "initialized": permit_dir.is_dir(),
        "permits_dir": str(permit_dir),
        "status": "ready" if awpermit_avail else "dir_ready_cli_unavailable",
    }
    steps.append({
        "step": "awshare_awpermit_dirs",
        "ok": share_dir.is_dir() and permit_dir.is_dir(),
        "available": awshare_avail and awpermit_avail,
        "status": "ready",
        "detail": f"{share_dir}, {permit_dir}",
    })

    # Ensure local SQLite DB exists with 0600 permissions
    try:
        with _DB_LOCK:
            conn = _open_db(home_dir)
            conn.close()
    except Exception:
        pass

    posture = get_workos_posture(home=home_dir, server_url=server_url, tenant_id=tid)
    init_count = sum(1 for b in bricks_initialized.values() if b.get("initialized"))
    ready_count = sum(1 for b in bricks_initialized.values() if b.get("available"))

    return {
        "ok": True,
        "mode": mode,
        "enrolled": True,
        "tenant_id": tid,
        "org_name": new_cfg["org_name"],
        "enrolled_device_id": enrolled_device_id,
        "org_pubkey": org_pubkey,
        "workstation_pubkey": workstation_pubkey,
        "signature_alg": signature_alg,
        "bricks_initialized": bricks_initialized,
        "bricks_initialized_count": init_count,
        "bricks_ready": ready_count,
        "bricks_total": len(LOCAL_BRICKS),
        "steps": steps,
        "enrolled_at": enrolled_at,
        "posture": posture,
    }


# ── 8. AuthKit Bridge (Passkeys, MFA Policies, Invites, Sessions) (P1-1) ─────

def _seed_default_mfa_policies(conn: sqlite3.Connection, tid: str) -> None:
    now = _now_iso()
    for p in DEFAULT_MFA_POLICIES:
        conn.execute(
            """INSERT OR IGNORE INTO authkit_mfa_policies
               (tenant_id, role, required, policy, methods_json, grace_period_days, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                tid,
                p["role"],
                1 if p["required"] else 0,
                p["policy"],
                json.dumps(p["methods"]),
                int(p["grace_period_days"]),
                now,
            ),
        )


def _normalize_mfa_policy_row(role: str, raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        pol_str = str(raw.get("policy") or ("required" if raw.get("required") else "nudge")).strip().lower()
        if pol_str not in VALID_MFA_POLICIES:
            pol_str = "required" if raw.get("required") else "nudge"
        req = bool(raw.get("required", pol_str in ("required", "strict")))
        raw_methods = raw.get("methods")
        if isinstance(raw_methods, str):
            try:
                raw_methods = json.loads(raw_methods)
            except Exception:
                raw_methods = ["webauthn", "totp"]
        methods = [str(m).strip().lower() for m in (raw_methods if isinstance(raw_methods, list) else ["webauthn", "totp"]) if str(m).strip().lower() in VALID_MFA_METHODS]
        if not methods:
            methods = ["webauthn", "totp"]
        return {
            "role": str(raw.get("role") or role).strip(),
            "required": req,
            "policy": pol_str,
            "methods": methods,
            "grace_period_days": max(0, min(365, _coerce_safe_int(raw.get("grace_period_days"), 0 if req else 14))),
            "updated_at": str(raw.get("updated_at") or ""),
        }
    pol_str = str(raw or "nudge").strip().lower()
    req = pol_str in ("required", "strict")
    return {
        "role": role,
        "required": req,
        "policy": pol_str if pol_str in VALID_MFA_POLICIES else ("required" if req else "nudge"),
        "methods": ["webauthn", "totp"],
        "grace_period_days": 0 if req else 14,
        "updated_at": "",
    }


def _parse_fairies_mfa_policies(body: Any) -> List[Dict[str, Any]]:
    policies: List[Dict[str, Any]] = []
    if isinstance(body, list):
        for item in body:
            if isinstance(item, dict) and item.get("role"):
                policies.append(_normalize_mfa_policy_row(str(item["role"]), item))
    elif isinstance(body, dict):
        inner = body.get("policies") if isinstance(body.get("policies"), (dict, list)) else body
        if isinstance(inner, list):
            for item in inner:
                if isinstance(item, dict) and item.get("role"):
                    policies.append(_normalize_mfa_policy_row(str(item["role"]), item))
        elif isinstance(inner, dict):
            for role_key, val in inner.items():
                if role_key in ("ok", "status", "count", "message", "tenant_id"):
                    continue
                policies.append(_normalize_mfa_policy_row(str(role_key), val))
    return policies


def _read_awiam_active_sessions(home_dir: Path) -> List[Dict[str, Any]]:
    """Read active session metadata from local awiam store (hash prefixes only, NEVER raw tokens)."""
    store = _awiam_store_path(home_dir)
    doc = _read_json(store)
    raw_sess = doc.get("sessions")
    if not isinstance(raw_sess, dict):
        return []
    now_ts = time.time()
    out: List[Dict[str, Any]] = []
    for tok_hash, meta in raw_sess.items():
        if not isinstance(meta, dict):
            continue
        exp = float(meta.get("expires") or 0)
        if exp and exp < now_ts:
            continue
        issued = float(meta.get("issued") or now_ts)
        sid = str(tok_hash)[:16]
        out.append({
            "id": sid,
            "session_id": sid,
            "subject": str(meta.get("subject") or ""),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(issued)),
            "last_active": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(issued)),
            "expires_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(exp)) if exp else "",
            "is_current": False,
            "source": "awiam",
        })
    return out


def _normalize_invite_record(raw: Dict[str, Any], tid: str) -> Dict[str, Any]:
    raw_roles = raw.get("roles")
    roles: List[str] = []
    if isinstance(raw_roles, list):
        roles = [str(r).strip() for r in raw_roles if str(r).strip()]
    role = str(raw.get("role") or (roles[0] if roles else "member")).strip() or "member"
    if not roles:
        roles = [role]
    revoked = bool(raw.get("revoked", False))
    status = str(raw.get("status") or "").strip().lower()
    if not status:
        if revoked:
            status = "revoked"
        elif raw.get("consumable") is False:
            status = "consumed"
        else:
            status = "pending"
    return {
        "id": str(raw.get("id") or ""),
        "tenant_id": str(raw.get("tenant_id") or tid),
        "email": str(raw.get("email") or ""),
        "role": role,
        "roles": roles,
        "status": status,
        "note": str(raw.get("note") or ""),
        "created_at": str(raw.get("created_at") or ""),
        "expires_at": str(raw.get("expires_at") or ""),
        "consumable": bool(raw.get("consumable", status == "pending")),
    }


def workos_authkit_get_mfa_policies(
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http("GET", f"{id_url}/admin/2fa/policies", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and res.get("body") is not None:
        policies = _parse_fairies_mfa_policies(res["body"])
        return {
            "ok": True,
            "mode": "fairies-live",
            "tenant_id": tid,
            "policies": policies,
            "count": len(policies),
        }

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            _seed_default_mfa_policies(conn, tid)
            conn.commit()
            rows = conn.execute(
                "SELECT role, required, policy, methods_json, grace_period_days, updated_at FROM authkit_mfa_policies WHERE tenant_id=? ORDER BY role",
                (tid,),
            ).fetchall()
            policies = []
            for r in rows:
                d = dict(r)
                d["methods"] = d.pop("methods_json", '["webauthn","totp"]')
                policies.append(_normalize_mfa_policy_row(d["role"], d))
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "policies": policies,
        "count": len(policies),
    }


def workos_authkit_set_mfa_policy(
    role: str,
    required: bool,
    methods: Optional[List[str]] = None,
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    policy: Optional[str] = None,
    grace_period_days: Optional[int] = None,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    role_clean = str(role or "").strip().lower()
    if not role_clean or not _ROLE_RE.fullmatch(role_clean):
        return {"ok": False, "error": "invalid_role"}
    if not isinstance(required, bool):
        return {"ok": False, "error": "invalid required: must be a boolean"}
    req_bool = required
    pol_clean = str(policy or "").strip().lower()
    if pol_clean not in VALID_MFA_POLICIES:
        pol_clean = "required" if req_bool else "nudge"
    if methods is not None and not isinstance(methods, list):
        return {"ok": False, "error": "invalid_methods"}
    clean_methods = [
        str(m).strip().lower()
        for m in (methods if methods is not None else ["webauthn", "totp"])
        if str(m).strip().lower() in VALID_MFA_METHODS
    ]
    if not clean_methods:
        clean_methods = ["webauthn", "totp"]
    if grace_period_days is None:
        grace = 0 if req_bool else 14
    else:
        grace_parsed, err_grace = _parse_strict_int(grace_period_days, min_val=0, max_val=365, field="grace_period_days")
        if err_grace is not None or grace_parsed is None:
            return {"ok": False, "error": err_grace or "invalid grace_period_days"}
        grace = grace_parsed

    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    payload = {
        "role": role_clean,
        "required": req_bool,
        "policy": pol_clean,
        "methods": clean_methods,
        "grace_period_days": grace,
    }
    res = _http(
        "PUT",
        f"{id_url}/admin/2fa/policies/{urllib.parse.quote(role_clean, safe='')}",
        home_dir,
        payload=payload,
        timeout=REST_TIMEOUT_S,
    )
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        body_doc = res["body"]
        pol_raw = body_doc.get("policy") if isinstance(body_doc.get("policy"), dict) else body_doc
        normalized = _normalize_mfa_policy_row(role_clean, {**payload, **(pol_raw if isinstance(pol_raw, dict) else {})})
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "policy": normalized}

    now = _now_iso()
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            _seed_default_mfa_policies(conn, tid)
            conn.execute(
                """INSERT INTO authkit_mfa_policies
                   (tenant_id, role, required, policy, methods_json, grace_period_days, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(tenant_id, role) DO UPDATE SET
                       required=excluded.required,
                       policy=excluded.policy,
                       methods_json=excluded.methods_json,
                       grace_period_days=excluded.grace_period_days,
                       updated_at=excluded.updated_at""",
                (tid, role_clean, 1 if req_bool else 0, pol_clean, json.dumps(clean_methods), grace, now),
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "policy": {
            "role": role_clean,
            "required": req_bool,
            "policy": pol_clean,
            "methods": clean_methods,
            "grace_period_days": grace,
            "updated_at": now,
        },
    }


def workos_authkit_list_sessions(
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http("GET", f"{id_url}/auth/me/sessions", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        raw_list = res["body"].get("sessions") or []
        sessions: List[Dict[str, Any]] = []
        if isinstance(raw_list, list):
            for s in raw_list:
                if not isinstance(s, dict):
                    continue
                sid = str(s.get("id") or s.get("session_id") or "")
                sessions.append({
                    "id": sid,
                    "session_id": sid,
                    "subject": str(s.get("subject") or s.get("username") or ""),
                    "created_at": str(s.get("created_at") or ""),
                    "last_active": str(s.get("last_active") or s.get("last_activity") or ""),
                    "expires_at": str(s.get("expires_at") or ""),
                    "is_current": bool(s.get("is_current", False)),
                    "source": "fairies",
                })
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "sessions": sessions, "count": len(sessions)}

    sessions = []
    seen: set[str] = set()
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            rows = conn.execute(
                "SELECT id, subject, is_current, created_at, last_active, expires_at FROM authkit_sessions WHERE tenant_id=? AND revoked=0 ORDER BY last_active DESC",
                (tid,),
            ).fetchall()
            for r in rows:
                sid = str(r["id"])
                seen.add(sid)
                sessions.append({
                    "id": sid,
                    "session_id": sid,
                    "subject": str(r["subject"] or ""),
                    "created_at": str(r["created_at"] or ""),
                    "last_active": str(r["last_active"] or ""),
                    "expires_at": str(r["expires_at"] or ""),
                    "is_current": bool(r["is_current"]),
                    "source": "local",
                })
        finally:
            conn.close()
    for aw_s in _read_awiam_active_sessions(home_dir):
        if aw_s["id"] not in seen:
            sessions.append(aw_s)
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "sessions": sessions,
        "count": len(sessions),
    }


def _is_generic_route_404(body: Any) -> bool:
    if not isinstance(body, dict):
        return True
    detail = str(body.get("detail") or "").strip()
    if detail == "Not Found":
        return True
    return body.get("error") == "not_found" and not detail


def workos_authkit_revoke_session(
    session_id: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    sid = str(session_id or "").strip()
    if not sid or (sid.lower() != "all" and not _ID_RE.fullmatch(sid)):
        return {"ok": False, "revoked": False, "error": "invalid_session_id"}
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http(
        "POST",
        f"{id_url}/auth/me/sessions/revoke",
        home_dir,
        payload={"id": sid, "session_id": sid},
        timeout=REST_TIMEOUT_S,
    )
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        cnt = max(0, _coerce_safe_int(res["body"].get("revoked"), 1))
        return {
            "ok": True,
            "mode": "fairies-live",
            "tenant_id": tid,
            "session_id": sid,
            "revoked": cnt > 0,
            "revoked_count": cnt,
        }

    revoked_count = 0
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            if sid.lower() == "all":
                cur = conn.execute("UPDATE authkit_sessions SET revoked=1 WHERE tenant_id=? AND revoked=0", (tid,))
            else:
                cur = conn.execute("UPDATE authkit_sessions SET revoked=1 WHERE tenant_id=? AND id=? AND revoked=0", (tid, sid))
            revoked_count += int(cur.rowcount or 0)
            conn.commit()
        finally:
            conn.close()

    # Also revoke matching hash-prefix session(s) in local awiam store.json if present
    store = _awiam_store_path(home_dir)
    if store.is_file():
        try:
            doc = _read_json(store)
            sess_map = doc.get("sessions")
            if isinstance(sess_map, dict) and sess_map:
                if sid.lower() == "all":
                    removed_keys = list(sess_map.keys())
                else:
                    removed_keys = [k for k in sess_map.keys() if k == sid or k.startswith(sid)]
                if removed_keys:
                    for k in removed_keys:
                        sess_map.pop(k, None)
                    revoked_count += len(removed_keys)
                    _write_json_0600(store, doc)
        except Exception:
            pass

    if revoked_count == 0 and res.get("status") == 404:
        err_mode = "local-sovereign" if _is_generic_route_404(res.get("body")) else "fairies-live"
        return {
            "ok": False,
            "mode": err_mode,
            "tenant_id": tid,
            "session_id": sid,
            "revoked": False,
            "revoked_count": 0,
            "error": "session_not_found",
        }

    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "session_id": sid,
        "revoked": revoked_count > 0,
        "revoked_count": revoked_count,
    }


def workos_authkit_list_invites(
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http("GET", f"{id_url}/admin/invites", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        raw_inv = res["body"].get("invites") or []
        invites = [_normalize_invite_record(it, tid) for it in raw_inv if isinstance(it, dict)]
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "invites": invites, "count": len(invites)}

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            rows = conn.execute(
                "SELECT id, tenant_id, email, role, status, note, created_at, expires_at FROM authkit_invites WHERE tenant_id=? ORDER BY created_at DESC",
                (tid,),
            ).fetchall()
            invites = [_normalize_invite_record(dict(r), tid) for r in rows]
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign", "tenant_id": tid, "invites": invites, "count": len(invites)}


def workos_authkit_create_invite(
    email: str,
    role: str = "member",
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    expires_hours: int = 168,
    note: str = "",
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    em = str(email or "").strip().lower()
    if not em or not _EMAIL_RE.fullmatch(em):
        return {"ok": False, "error": "invalid_email"}
    role_clean = str(role or "member").strip().lower()
    if not _ROLE_RE.fullmatch(role_clean):
        return {"ok": False, "error": "invalid_role"}
    exp_h, err_exp = _parse_strict_int(expires_hours, 168, min_val=1, max_val=24 * 365, field="expires_hours")
    if err_exp is not None or exp_h is None:
        return {"ok": False, "error": err_exp or "invalid expires_hours"}
    note_clean = str(note or "").strip()[:240]

    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    req_body = {
        "email": em,
        "roles": [role_clean],
        "expires_hours": exp_h,
        "note": note_clean or f"tenant:{tid}",
        "send_email": True,
    }
    res = _http("POST", f"{id_url}/admin/invites", home_dir, payload=req_body, timeout=REST_TIMEOUT_S)
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        body_doc = res["body"]
        inv_raw = body_doc.get("invite") if isinstance(body_doc.get("invite"), dict) else body_doc
        return {
            "ok": True,
            "mode": "fairies-live",
            "tenant_id": tid,
            "invite": _normalize_invite_record(inv_raw, tid),
        }

    iid = _new_id("inv")
    now = _now_iso()
    exp_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + exp_h * 3600))
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            conn.execute(
                """INSERT INTO authkit_invites
                   (id, tenant_id, email, role, status, note, created_at, expires_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)""",
                (iid, tid, em, role_clean, note_clean, now, exp_iso),
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "invite": _normalize_invite_record(
            {
                "id": iid,
                "tenant_id": tid,
                "email": em,
                "role": role_clean,
                "status": "pending",
                "note": note_clean,
                "created_at": now,
                "expires_at": exp_iso,
            },
            tid,
        ),
    }


def workos_authkit_revoke_invite(
    invite_id: str,
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    iid = str(invite_id or "").strip()
    if not iid or not _ID_RE.fullmatch(iid):
        return {"ok": False, "revoked": False, "error": "invalid_invite_id"}
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http("DELETE", f"{id_url}/admin/invites/{urllib.parse.quote(iid, safe='')}", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") in (200, 204):
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "invite_id": iid, "revoked": True}

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            cur = conn.execute("UPDATE authkit_invites SET status='revoked' WHERE tenant_id=? AND id=? AND status!='revoked'", (tid, iid))
            conn.commit()
            updated = int(cur.rowcount or 0) > 0
        finally:
            conn.close()
    if not updated and res.get("status") == 404:
        err_mode = "local-sovereign" if _is_generic_route_404(res.get("body")) else "fairies-live"
        return {"ok": False, "mode": err_mode, "tenant_id": tid, "invite_id": iid, "revoked": False, "error": "invite_not_found"}
    return {"ok": True, "mode": "local-sovereign", "tenant_id": tid, "invite_id": iid, "revoked": updated}


def workos_authkit_status(
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Aggregate WebAuthn/passkeys status, role 2FA/MFA policies, active sessions count, and invites count."""
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            f_wa = pool.submit(_http, "GET", f"{id_url}/auth/webauthn/status", home_dir, timeout=PROBE_TIMEOUT_S)
            f_pol = pool.submit(_http, "GET", f"{id_url}/admin/2fa/policies", home_dir, timeout=PROBE_TIMEOUT_S)
            f_ses = pool.submit(_http, "GET", f"{id_url}/auth/me/sessions", home_dir, timeout=PROBE_TIMEOUT_S)
            f_inv = pool.submit(_http, "GET", f"{id_url}/admin/invites", home_dir, timeout=PROBE_TIMEOUT_S)
            wa_res = f_wa.result()
            pol_res = f_pol.result()
            ses_res = f_ses.result()
            inv_res = f_inv.result()
    except Exception:
        wa_res = pol_res = ses_res = inv_res = {"status": None, "body": None}

    any_live = any(r.get("status") == 200 for r in (wa_res, pol_res, ses_res, inv_res))
    mode = "fairies-live" if any_live else "local-sovereign"

    if wa_res.get("status") == 200 and isinstance(wa_res.get("body"), dict):
        wa_b = wa_res["body"]
        creds = wa_b.get("credentials") if isinstance(wa_b.get("credentials"), list) else []
        webauthn = {
            "available": bool(wa_b.get("available", False)),
            "has_credentials": bool(wa_b.get("has_credentials", len(creds) > 0)),
            "credentials": creds,
            "passkeys_count": len(creds),
            "detail": str(wa_b.get("message") or ("WebAuthn active" if wa_b.get("available") else "WebAuthn unavailable")),
        }
    else:
        webauthn = {
            "available": False,
            "has_credentials": False,
            "credentials": [],
            "passkeys_count": 0,
            "detail": "FAIRIES AitherIdentity offline — local-sovereign workstation mode",
        }

    if pol_res.get("status") == 200 and pol_res.get("body") is not None:
        mfa_policies = _parse_fairies_mfa_policies(pol_res["body"])
    else:
        with _DB_LOCK:
            conn = _open_db(home_dir)
            try:
                _seed_default_mfa_policies(conn, tid)
                conn.commit()
                rows = conn.execute(
                    "SELECT role, required, policy, methods_json, grace_period_days, updated_at FROM authkit_mfa_policies WHERE tenant_id=? ORDER BY role",
                    (tid,),
                ).fetchall()
                mfa_policies = []
                for r in rows:
                    d = dict(r)
                    d["methods"] = d.pop("methods_json", '["webauthn","totp"]')
                    mfa_policies.append(_normalize_mfa_policy_row(d["role"], d))
            finally:
                conn.close()

    if ses_res.get("status") == 200 and isinstance(ses_res.get("body"), dict):
        raw_s = ses_res["body"].get("sessions") or []
        sessions_count = int(ses_res["body"].get("count", len(raw_s) if isinstance(raw_s, list) else 0) or 0)
    else:
        with _DB_LOCK:
            conn = _open_db(home_dir)
            try:
                local_s_cnt = int(conn.execute("SELECT COUNT(*) FROM authkit_sessions WHERE tenant_id=? AND revoked=0", (tid,)).fetchone()[0])
            finally:
                conn.close()
        sessions_count = local_s_cnt + len(_read_awiam_active_sessions(home_dir))

    if inv_res.get("status") == 200 and isinstance(inv_res.get("body"), dict):
        raw_i = inv_res["body"].get("invites") or []
        invites_count = len(raw_i) if isinstance(raw_i, list) else 0
    else:
        with _DB_LOCK:
            conn = _open_db(home_dir)
            try:
                invites_count = int(conn.execute("SELECT COUNT(*) FROM authkit_invites WHERE tenant_id=? AND status='pending'", (tid,)).fetchone()[0])
            finally:
                conn.close()

    return {
        "ok": True,
        "mode": mode,
        "tenant_id": tid,
        "webauthn": webauthn,
        "mfa_policies": mfa_policies,
        "sessions_count": sessions_count,
        "invites_count": invites_count,
        "checked_at": _now_iso(),
    }


# ── 9. Radar Security Bridge (Policy, Events, Blocklist + awwall) (P1-2) ─────

def _probe_awwall(home_dir: Path) -> Dict[str, Any]:
    binary = _find_binary("awwall", home_dir)
    if not binary:
        return {
            "available": False,
            "path": "",
            "default_action": "unknown",
            "allow_rules": 0,
            "deny_rules": 0,
            "hosts_sinkhole_active": False,
            "systemd_active": False,
            "active": False,
            "detail": "awwall_not_installed",
        }
    run = _run_cli([binary, "status"], timeout=2.0)
    out = run.get("stdout") or ""
    default_action = "unknown"
    allow_rules = 0
    deny_rules = 0
    hosts_active = False
    systemd_active = False
    for line in out.splitlines():
        low = line.lower().strip()
        if low.startswith("default action:"):
            default_action = line.split(":", 1)[1].strip().lower()
        elif low.startswith("allow rules:"):
            m = re.search(r"\d+", line.split(":", 1)[1])
            if m:
                allow_rules = int(m.group(0))
        elif low.startswith("deny rules:"):
            m = re.search(r"\d+", line.split(":", 1)[1])
            if m:
                deny_rules = int(m.group(0))
        elif low.startswith("hosts sinkhole:"):
            hosts_active = "active" in low
        elif low.startswith("systemd unit:"):
            systemd_active = "active=active" in low
    active = hosts_active or systemd_active or default_action == "deny"
    return {
        "available": True,
        "path": binary,
        "default_action": default_action,
        "allow_rules": allow_rules,
        "deny_rules": deny_rules,
        "hosts_sinkhole_active": hosts_active,
        "systemd_active": systemd_active,
        "active": active,
        "detail": f"default={default_action}, deny_rules={deny_rules}, hosts_sinkhole={'active' if hosts_active else 'inactive'}",
    }


def _normalize_radar_policy(tid: str, raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    return {
        "tenant_id": str(src.get("tenant_id") or tid),
        "brute_force_max_attempts": max(1, min(1000, _coerce_safe_int(src.get("brute_force_max_attempts"), DEFAULT_RADAR_POLICY["brute_force_max_attempts"]))),
        "brute_force_window_s": max(10, min(86400, _coerce_safe_int(src.get("brute_force_window_s"), DEFAULT_RADAR_POLICY["brute_force_window_s"]))),
        "impossible_travel_enabled": bool(src.get("impossible_travel_enabled", DEFAULT_RADAR_POLICY["impossible_travel_enabled"])),
        "bot_protection_enabled": bool(src.get("bot_protection_enabled", DEFAULT_RADAR_POLICY["bot_protection_enabled"])),
        "block_disposable_email": bool(src.get("block_disposable_email", DEFAULT_RADAR_POLICY["block_disposable_email"])),
        "updated_at": str(src.get("updated_at") or ""),
    }


def workos_radar_get_policy(
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    awwall_info = _probe_awwall(home_dir)

    res = _http("GET", f"{id_url}/v1/workos/radar/policy?tenant_id={urllib.parse.quote(tid, safe='')}", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        b = res["body"]
        pol_src = b.get("policy") if isinstance(b.get("policy"), dict) else b
        return {
            "ok": True,
            "mode": "fairies-live",
            "tenant_id": tid,
            "policy": _normalize_radar_policy(tid, pol_src),
            "awwall": awwall_info,
        }

    row_dict: Dict[str, Any] = {}
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            row = conn.execute("SELECT * FROM radar_policies WHERE tenant_id=?", (tid,)).fetchone()
            if row:
                row_dict = dict(row)
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "policy": _normalize_radar_policy(tid, row_dict),
        "awwall": awwall_info,
    }


def workos_radar_update_policy(
    payload: Dict[str, Any],
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {"ok": False, "error": "invalid_payload"}
    home_dir = _home(home)
    tid = _clean_tenant(payload.get("tenant_id") or tenant_id)
    awwall_info = _probe_awwall(home_dir)

    # Start from current saved local policy (or defaults) for clean partial updates
    current_local: Dict[str, Any] = dict(DEFAULT_RADAR_POLICY)
    try:
        with _DB_LOCK:
            conn = _open_db(home_dir)
            try:
                row = conn.execute("SELECT * FROM radar_policies WHERE tenant_id=?", (tid,)).fetchone()
                if row:
                    current_local = _normalize_radar_policy(tid, dict(row))
            finally:
                conn.close()
    except Exception:
        pass

    merged = dict(current_local)
    if "brute_force_max_attempts" in payload and payload["brute_force_max_attempts"] is not None:
        max_att, err_att = _parse_strict_int(
            payload["brute_force_max_attempts"],
            min_val=1,
            max_val=1000,
            field="brute_force_max_attempts",
        )
        if err_att is not None or max_att is None:
            return {"ok": False, "error": err_att or "invalid brute_force_max_attempts"}
        merged["brute_force_max_attempts"] = max_att
    if "brute_force_window_s" in payload and payload["brute_force_window_s"] is not None:
        win_s, err_win = _parse_strict_int(
            payload["brute_force_window_s"],
            min_val=10,
            max_val=86400,
            field="brute_force_window_s",
        )
        if err_win is not None or win_s is None:
            return {"ok": False, "error": err_win or "invalid brute_force_window_s"}
        merged["brute_force_window_s"] = win_s

    for bool_key in ("impossible_travel_enabled", "bot_protection_enabled", "block_disposable_email"):
        if bool_key in payload and payload[bool_key] is not None:
            if not isinstance(payload[bool_key], bool):
                return {"ok": False, "error": f"invalid {bool_key}: must be a boolean"}
            merged[bool_key] = payload[bool_key]

    req_body = {
        "tenant_id": tid,
        "brute_force_max_attempts": merged["brute_force_max_attempts"],
        "brute_force_window_s": merged["brute_force_window_s"],
        "impossible_travel_enabled": merged["impossible_travel_enabled"],
        "bot_protection_enabled": merged["bot_protection_enabled"],
        "block_disposable_email": merged["block_disposable_email"],
    }
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http("PUT", f"{id_url}/v1/workos/radar/policy", home_dir, payload=req_body, timeout=REST_TIMEOUT_S)
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        b = res["body"]
        pol_src = b.get("policy") if isinstance(b.get("policy"), dict) else b
        return {
            "ok": True,
            "mode": "fairies-live",
            "tenant_id": tid,
            "policy": _normalize_radar_policy(tid, {**req_body, **pol_src}),
            "awwall": awwall_info,
        }

    now = _now_iso()
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            conn.execute(
                """INSERT INTO radar_policies
                   (tenant_id, brute_force_max_attempts, brute_force_window_s,
                    impossible_travel_enabled, bot_protection_enabled, block_disposable_email, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(tenant_id) DO UPDATE SET
                       brute_force_max_attempts=excluded.brute_force_max_attempts,
                       brute_force_window_s=excluded.brute_force_window_s,
                       impossible_travel_enabled=excluded.impossible_travel_enabled,
                       bot_protection_enabled=excluded.bot_protection_enabled,
                       block_disposable_email=excluded.block_disposable_email,
                       updated_at=excluded.updated_at""",
                (
                    tid,
                    req_body["brute_force_max_attempts"],
                    req_body["brute_force_window_s"],
                    1 if req_body["impossible_travel_enabled"] else 0,
                    1 if req_body["bot_protection_enabled"] else 0,
                    1 if req_body["block_disposable_email"] else 0,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    req_body["updated_at"] = now
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "policy": _normalize_radar_policy(tid, req_body),
        "awwall": awwall_info,
    }


def _normalize_radar_event(raw: Dict[str, Any], tid: str) -> Dict[str, Any]:
    meta = raw.get("metadata")
    if meta is None and "metadata_json" in raw:
        try:
            meta = json.loads(raw.get("metadata_json") or "{}")
        except Exception:
            meta = {}
    if not isinstance(meta, dict):
        meta = {}
    return {
        "id": str(raw.get("id") or ""),
        "tenant_id": str(raw.get("tenant_id") or tid),
        "event_type": str(raw.get("event_type") or ""),
        "verdict": str(raw.get("verdict") or "allow"),
        "risk_score": max(0.0, min(100.0, _coerce_safe_float(raw.get("risk_score"), 0.0))),
        "ip_address": str(raw.get("ip_address") or ""),
        "email": str(raw.get("email") or ""),
        "domain": str(raw.get("domain") or ""),
        "user_agent": str(raw.get("user_agent") or ""),
        "reason": str(raw.get("reason") or ""),
        "metadata": meta,
        "created_at": str(raw.get("created_at") or ""),
    }


def workos_radar_list_events(
    tenant_id: str = DEFAULT_TENANT_ID,
    limit: int = 50,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    n, err_lim = _parse_strict_int(limit, 50, min_val=1, max_val=500, field="limit")
    if err_lim is not None or n is None:
        return {"ok": False, "error": err_lim or "invalid limit"}
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http(
        "GET",
        f"{id_url}/v1/workos/radar/events?tenant_id={urllib.parse.quote(tid, safe='')}&limit={n}",
        home_dir,
        timeout=REST_TIMEOUT_S,
    )
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        raw_evs = res["body"].get("events") or res["body"].get("data") or []
        events = [_normalize_radar_event(e, tid) for e in raw_evs if isinstance(e, dict)]
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "events": events, "count": len(events)}

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            rows = conn.execute(
                "SELECT * FROM radar_events WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
                (tid, n),
            ).fetchall()
            events = [_normalize_radar_event(dict(r), tid) for r in rows]
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign", "tenant_id": tid, "events": events, "count": len(events)}


def workos_radar_record_event(
    payload: Dict[str, Any],
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        return {"ok": False, "error": "invalid_payload"}
    ev_type = str(payload.get("event_type") or "").strip()[:120]
    if not ev_type or not _EVENT_RE.fullmatch(ev_type):
        return {"ok": False, "error": "invalid_event_type"}
    home_dir = _home(home)
    tid = _clean_tenant(payload.get("tenant_id") or tenant_id)
    verdict = str(payload.get("verdict") or "block").strip().lower()[:32]
    if "risk_score" in payload and payload["risk_score"] is not None:
        parsed_score, err_score = _parse_strict_float(payload["risk_score"], field="risk_score")
        if err_score is not None or parsed_score is None:
            return {"ok": False, "error": err_score or "invalid risk_score"}
        risk_score = max(0.0, min(100.0, parsed_score))
    else:
        risk_score = 0.0
    meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    req_body = {
        "tenant_id": tid,
        "event_type": ev_type,
        "verdict": verdict,
        "risk_score": risk_score,
        "ip_address": str(payload.get("ip_address") or "").strip()[:64],
        "email": str(payload.get("email") or "").strip()[:200],
        "domain": str(payload.get("domain") or "").strip()[:200],
        "user_agent": str(payload.get("user_agent") or "").strip()[:256],
        "reason": str(payload.get("reason") or "").strip()[:256],
        "metadata": meta,
    }
    id_url = _resolve_server_url(server_url, home_dir)
    res = _http("POST", f"{id_url}/v1/workos/radar/events", home_dir, payload=req_body, timeout=REST_TIMEOUT_S)
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        b = res["body"]
        ev_obj = b.get("event") if isinstance(b.get("event"), dict) else b
        return {"ok": True, "mode": "fairies-live", "tenant_id": tid, "event": _normalize_radar_event(ev_obj, tid)}

    eid = _new_id("rad")
    now = _now_iso()
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            conn.execute(
                """INSERT INTO radar_events
                   (id, tenant_id, event_type, verdict, risk_score, ip_address, email, domain, user_agent, reason, metadata_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    eid,
                    tid,
                    ev_type,
                    verdict,
                    risk_score,
                    req_body["ip_address"],
                    req_body["email"],
                    req_body["domain"],
                    req_body["user_agent"],
                    req_body["reason"],
                    json.dumps(meta),
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "event": _normalize_radar_event({**req_body, "id": eid, "created_at": now}, tid),
    }


def _normalize_blocklist_entry(raw: Dict[str, Any], tid: str) -> Dict[str, Any]:
    et = str(raw.get("entry_type") or raw.get("type") or "").strip().lower()
    return {
        "id": str(raw.get("id") or ""),
        "tenant_id": str(raw.get("tenant_id") or tid),
        "entry_type": et,
        "type": et,
        "value": str(raw.get("value") or ""),
        "reason": str(raw.get("reason") or ""),
        "created_at": str(raw.get("created_at") or ""),
    }


def _validate_blocklist_value(entry_type: str, value: str) -> Tuple[bool, str]:
    val = str(value or "").strip()
    if not val or len(val) > 256:
        return False, ""
    if entry_type == "ip":
        try:
            ipaddress.ip_network(val, strict=False)
            return True, val
        except ValueError:
            return False, ""
    if entry_type == "domain":
        low = val.lower().rstrip(".")
        return (bool(_DOMAIN_RE.fullmatch(low)), low)
    if entry_type == "email":
        low = val.lower()
        return (bool(_EMAIL_RE.fullmatch(low)), low)
    if entry_type == "user_agent":
        if any(ord(c) < 32 for c in val):
            return False, ""
        return True, val
    return False, ""


def workos_radar_list_blocklist(
    tenant_id: str = DEFAULT_TENANT_ID,
    entry_type: str = "",
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    et_filter = str(entry_type or "").strip().lower()
    if et_filter and et_filter not in VALID_RADAR_ENTRY_TYPES:
        return {"ok": False, "error": "invalid_entry_type"}

    id_url = _resolve_server_url(server_url, home_dir)
    qs = f"tenant_id={urllib.parse.quote(tid, safe='')}"
    if et_filter:
        qs += f"&entry_type={urllib.parse.quote(et_filter, safe='')}"
    res = _http("GET", f"{id_url}/v1/workos/radar/blocklist?{qs}", home_dir, timeout=REST_TIMEOUT_S)
    if res.get("status") == 200 and isinstance(res.get("body"), dict):
        b = res["body"]
        raw_items = b.get("entries") or b.get("blocklist") or b.get("data") or []
        entries = [_normalize_blocklist_entry(it, tid) for it in raw_items if isinstance(it, dict)]
        return {
            "ok": True,
            "mode": "fairies-live",
            "tenant_id": tid,
            "entries": entries,
            "blocklist": entries,
            "count": len(entries),
        }

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            if et_filter:
                rows = conn.execute(
                    "SELECT * FROM radar_blocklist WHERE tenant_id=? AND entry_type=? ORDER BY created_at DESC",
                    (tid, et_filter),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM radar_blocklist WHERE tenant_id=? ORDER BY created_at DESC",
                    (tid,),
                ).fetchall()
            entries = [_normalize_blocklist_entry(dict(r), tid) for r in rows]
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "entries": entries,
        "blocklist": entries,
        "count": len(entries),
    }


def workos_radar_add_blocklist_entry(
    entry_type: str,
    value: str,
    reason: str = "",
    tenant_id: str = DEFAULT_TENANT_ID,
    *,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    et = str(entry_type or "").strip().lower()
    if et not in VALID_RADAR_ENTRY_TYPES:
        return {"ok": False, "error": f"invalid_entry_type (expected one of {', '.join(sorted(VALID_RADAR_ENTRY_TYPES))})"}
    valid, clean_val = _validate_blocklist_value(et, value)
    if not valid:
        return {"ok": False, "error": f"invalid_blocklist_value_for_{et}"}

    reason_clean = str(reason or "").strip()[:240]
    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)
    req_body = {
        "tenant_id": tid,
        "entry_type": et,
        "type": et,
        "value": clean_val,
        "reason": reason_clean,
    }
    res = _http("POST", f"{id_url}/v1/workos/radar/blocklist", home_dir, payload=req_body, timeout=REST_TIMEOUT_S)
    if res.get("status") in (200, 201) and isinstance(res.get("body"), dict):
        b = res["body"]
        entry_obj = b.get("entry") if isinstance(b.get("entry"), dict) else b
        return {
            "ok": True,
            "mode": "fairies-live",
            "tenant_id": tid,
            "entry": _normalize_blocklist_entry(entry_obj, tid),
        }

    bid = _new_id("blk")
    now = _now_iso()
    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            existing = conn.execute(
                "SELECT * FROM radar_blocklist WHERE tenant_id=? AND entry_type=? AND value=?",
                (tid, et, clean_val),
            ).fetchone()
            if existing:
                row = dict(existing)
            else:
                conn.execute(
                    "INSERT INTO radar_blocklist (id, tenant_id, entry_type, value, reason, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (bid, tid, et, clean_val, reason_clean, now),
                )
                conn.execute(
                    """INSERT INTO radar_events
                       (id, tenant_id, event_type, verdict, risk_score, ip_address, email, domain, user_agent, reason, metadata_json, created_at)
                       VALUES (?, ?, 'blocklist.added', 'block', 90.0, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        _new_id("rad"),
                        tid,
                        clean_val if et == "ip" else "",
                        clean_val if et == "email" else "",
                        clean_val if et == "domain" else "",
                        clean_val if et == "user_agent" else "",
                        reason_clean or f"Blocked {et}: {clean_val}",
                        json.dumps({"entry_id": bid, "entry_type": et}),
                        now,
                    ),
                )
                conn.commit()
                row = dict(conn.execute("SELECT * FROM radar_blocklist WHERE id=?", (bid,)).fetchone())
        finally:
            conn.close()
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "entry": _normalize_blocklist_entry(row, tid),
    }


def workos_radar_remove_blocklist_entry(
    entry_id: str = "",
    *,
    entry_type: str = "",
    value: str = "",
    tenant_id: str = DEFAULT_TENANT_ID,
    home: Optional[Any] = None,
    server_url: Optional[str] = None,
) -> Dict[str, Any]:
    eid = str(entry_id or "").strip()
    et = str(entry_type or "").strip().lower()
    val = str(value or "").strip()
    if not eid and not (et and val):
        return {"ok": False, "removed": False, "error": "entry_id_or_type_and_value_required"}
    if eid and not _ID_RE.fullmatch(eid):
        return {"ok": False, "removed": False, "error": "invalid_entry_id"}
    if et and et not in VALID_RADAR_ENTRY_TYPES:
        return {"ok": False, "removed": False, "error": "invalid_entry_type"}

    home_dir = _home(home)
    tid = _clean_tenant(tenant_id)
    id_url = _resolve_server_url(server_url, home_dir)

    res: Dict[str, Any]
    if eid:
        res = _http(
            "DELETE",
            f"{id_url}/v1/workos/radar/blocklist/{urllib.parse.quote(eid, safe='')}?tenant_id={urllib.parse.quote(tid, safe='')}",
            home_dir,
            timeout=REST_TIMEOUT_S,
        )
        if res.get("status") in (404, 405):
            alt = _http(
                "DELETE",
                f"{id_url}/v1/workos/radar/blocklist?id={urllib.parse.quote(eid, safe='')}&tenant_id={urllib.parse.quote(tid, safe='')}",
                home_dir,
                timeout=REST_TIMEOUT_S,
            )
            if alt.get("status") in (200, 204):
                res = alt
    else:
        qs = (
            f"tenant_id={urllib.parse.quote(tid, safe='')}"
            f"&entry_type={urllib.parse.quote(et, safe='')}"
            f"&value={urllib.parse.quote(val, safe='')}"
        )
        res = _http("DELETE", f"{id_url}/v1/workos/radar/blocklist?{qs}", home_dir, timeout=REST_TIMEOUT_S)

    if res.get("status") in (200, 204):
        return {
            "ok": True,
            "mode": "fairies-live",
            "tenant_id": tid,
            "removed": True,
            "id": eid,
            "deleted_count": 1,
        }

    with _DB_LOCK:
        conn = _open_db(home_dir)
        try:
            if eid:
                cur = conn.execute("DELETE FROM radar_blocklist WHERE tenant_id=? AND id=?", (tid, eid))
            else:
                cur = conn.execute(
                    "DELETE FROM radar_blocklist WHERE tenant_id=? AND entry_type=? AND value=?",
                    (tid, et, val.lower() if et in ("domain", "email") else val),
                )
            deleted = int(cur.rowcount or 0)
            if deleted > 0:
                conn.execute(
                    """INSERT INTO radar_events
                       (id, tenant_id, event_type, verdict, risk_score, reason, metadata_json, created_at)
                       VALUES (?, ?, 'blocklist.removed', 'allow', 0.0, ?, ?, ?)""",
                    (
                        _new_id("rad"),
                        tid,
                        f"Removed blocklist entry {eid or val}",
                        json.dumps({"entry_id": eid, "entry_type": et, "value": val}),
                        _now_iso(),
                    ),
                )
            conn.commit()
        finally:
            conn.close()
    if deleted == 0 and res.get("status") == 404:
        err_mode = "local-sovereign" if _is_generic_route_404(res.get("body")) else "fairies-live"
        return {
            "ok": False,
            "mode": err_mode,
            "tenant_id": tid,
            "removed": False,
            "id": eid,
            "deleted_count": 0,
            "error": "blocklist_entry_not_found",
        }
    return {
        "ok": True,
        "mode": "local-sovereign",
        "tenant_id": tid,
        "removed": deleted > 0,
        "id": eid,
        "deleted_count": deleted,
    }
