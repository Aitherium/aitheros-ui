#!/usr/bin/env python3
"""awnix_occupysaas_suite — Full 6-App OccupySaaS WorkOS Business Suite & Multi-Engine Deployer.

Stdlib-only. Shared by the UprizeOS (:47940) loopback bridge so UprizeOS ("WorkOS")
unifies all 6 clean-room Apache-2.0 OccupySaaS enterprise applications with live
Aitherium infrastructure (`awrun`, `AitherComet`, `AitherZero`, `AitherIdentity`,
`AitherSecrets`, `AitherStrata`, `AitherMail`, `AitherNexus`, and `awdit`):

  1. ZeroAuthy   (Auth0 / Okta drop-in OIDC/SAML/MFA IdP)      — :8443
  2. SalesCompel (Salesforce CRM drop-in)                       — :8080
  3. Gidora      (Jira Cloud REST API issue tracker)            — :8084
  4. SignXLine   (DocuSign eSignature REST API v2.1)            — :8444
  5. Sophidora   (Confluence-compatible team wiki)              — :8086
  6. Servidora   (ServiceNow Table API IT service desk)         — :8088

Modes (explicit on every response, never fabricated):
  live-<app>               Upstream container answered health/REST probe.
  local-sovereign-ledger   Offline / standalone mode backed by mode-0600 SQLite
                           at ~/.local/share/awnix/occupysaas-suite.db.

Security invariants:
  - Raw secret values (DB passwords, OIDC client secrets, master keys) are
    written only to mode-0600 files and NEVER returned over HTTP or stdout.
  - Every mutating deploy/wiring/sign/escalation call emits an `awdit` event.
  - No fake remote success: if AitherComet or awrun is unreachable/unapproved,
    the response states `ok: False` (or explicit fallback reason) honestly.
"""
from __future__ import annotations

import base64
import hashlib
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
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


# ── Canonical 6-App OccupySaaS Suite Catalog ─────────────────────────────────

OCCUPYSAAS_APPS: Dict[str, Dict[str, Any]] = {
    "zeroauthy": {
        "id": "zeroauthy",
        "name": "ZeroAuthy",
        "replaces": "Auth0 / Okta",
        "category": "Identity & SSO",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/zeroauthy",
        "image": "ghcr.io/occupysaas/zeroauthy:sha256-36d37bfd24b8e4df446f4bc8cd56c1a71aad695bd6b83f74b16239eb29766dfd",
        "release": "v1.0.0",
        "scheme": "https",
        "host_port": 8443,
        "container_port": 8443,
        "default_url": "https://127.0.0.1:8443",
        "health_path": "/healthz",
        "unit_name": "aither-zeroauthy",
        "accent": "#10B981",
        "summary": "OpenID Certified OIDC, SAML 2.0, Passkeys, MFA & SCIM identity provider",
        "integrations": ["oidc-root", "workos-federation", "awiam", "awdit"],
    },
    "salescompel": {
        "id": "salescompel",
        "name": "SalesCompel",
        "replaces": "Salesforce CRM",
        "category": "Revenue & CRM",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/salescompel",
        "image": "ghcr.io/occupysaas/salescompel:sha256-0f689e63c90b2d188e0982a614316f52008c03a67e40cb3256522c2bc8796503",
        "release": "v0.1.1",
        "scheme": "http",
        "host_port": 8080,
        "container_port": 8080,
        "default_url": "http://127.0.0.1:8080",
        "health_path": "/healthz",
        "unit_name": "aither-salescompel",
        "accent": "#38BDF8",
        "summary": "Salesforce API-compatible accounts, opportunities, pipeline & CSV/JSON import",
        "integrations": ["zeroauthy-oidc", "signxline-esign", "aithernexus", "beadspace"],
    },
    "gidora": {
        "id": "gidora",
        "name": "Gidora",
        "replaces": "Jira Cloud",
        "category": "Engineering & Issues",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/gidora",
        "image": "ghcr.io/occupysaas/gidora:sha256-4c819953a3aef65f2ffcd8b9b8f7db86c7bb75e28e2d7cb5575233232281fc5e",
        "release": "v1.0.0-rc.3",
        "scheme": "http",
        "host_port": 8084,
        "container_port": 8080,
        "default_url": "http://127.0.0.1:8084",
        "health_path": "/healthz",
        "unit_name": "aither-gidora",
        "accent": "#60A5FA",
        "summary": "Jira Cloud REST API-compatible projects, sprints, boards, workflows & automation",
        "integrations": ["zeroauthy-oidc", "strata-s3", "aithermail-smtp", "servidora-escalation", "aithernexus"],
    },
    "signxline": {
        "id": "signxline",
        "name": "SignXLine",
        "replaces": "DocuSign eSignature",
        "category": "Legal & eSignature",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/signxline",
        "image": "ghcr.io/occupysaas/signxline:v0.1.0-rc.2",
        "release": "v0.1.0-rc.2",
        "scheme": "https",
        "host_port": 8444,
        "container_port": 8443,
        "default_url": "https://127.0.0.1:8444",
        "health_path": "/readyz",
        "unit_name": "aither-signxline",
        "accent": "#F59E0B",
        "summary": "DocuSign REST v2.1 wire-compatible e-signatures, cryptographic PDF seals & webhooks",
        "integrations": ["salescompel-contracts", "strata-s3", "aithermail-smtp", "awseal", "awdit"],
    },
    "sophidora": {
        "id": "sophidora",
        "name": "Sophidora",
        "replaces": "Confluence Wiki",
        "category": "Knowledge & Docs",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/sophidora",
        "image": "ghcr.io/occupysaas/sophidora:dev",
        "release": "main",
        "scheme": "http",
        "host_port": 8086,
        "container_port": 8080,
        "default_url": "http://127.0.0.1:8086",
        "health_path": "/healthz",
        "unit_name": "aither-sophidora",
        "accent": "#A78BFA",
        "summary": "Confluence-compatible team wiki, versioned pages, XML import & runbooks",
        "integrations": ["zeroauthy-oidc", "strata-s3", "aithermail-smtp", "servidora-kb", "aithernexus"],
    },
    "servidora": {
        "id": "servidora",
        "name": "Servidora",
        "replaces": "ServiceNow ITSM",
        "category": "IT Service Desk",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/servidora",
        "image": "ghcr.io/occupysaas/servidora:dev",
        "release": "main",
        "scheme": "http",
        "host_port": 8088,
        "container_port": 8080,
        "default_url": "http://127.0.0.1:8088",
        "health_path": "/healthz",
        "unit_name": "aither-servidora",
        "accent": "#34D399",
        "summary": "ServiceNow Table API-compatible IT service desk, incidents, CMDB & change tables",
        "integrations": ["zeroauthy-oidc", "gidora-escalation", "sophidora-kb", "aithermail-smtp", "awdit"],
    },
}

OCCUPYSAAS_APP_ORDER: Tuple[str, ...] = (
    "zeroauthy",
    "salescompel",
    "gidora",
    "signxline",
    "sophidora",
    "servidora",
)

OCCUPYSAAS_BUNDLES: Dict[str, Dict[str, Any]] = {
    "full-suite": {
        "id": "full-suite",
        "name": "Full OccupySaaS WorkOS (All 6)",
        "description": "Complete sovereign enterprise suite: Identity, CRM, Jira Issues, DocuSign eSign, Confluence Wiki & ServiceNow ITSM",
        "apps": list(OCCUPYSAAS_APP_ORDER),
    },
    "identity-core": {
        "id": "identity-core",
        "name": "Identity Core",
        "description": "ZeroAuthy OpenID Certified OIDC/SAML/MFA foundation for WorkOS",
        "apps": ["zeroauthy"],
    },
    "revenue-ops": {
        "id": "revenue-ops",
        "name": "Revenue & Contracts Stack",
        "description": "ZeroAuthy SSO + SalesCompel CRM + SignXLine eSignature deal-to-sign workflow",
        "apps": ["zeroauthy", "salescompel", "signxline"],
    },
    "engineering-ops": {
        "id": "engineering-ops",
        "name": "Engineering & Knowledge Stack",
        "description": "ZeroAuthy SSO + Gidora Issue Tracker + Sophidora Team Wiki",
        "apps": ["zeroauthy", "gidora", "sophidora"],
    },
    "it-ops": {
        "id": "it-ops",
        "name": "IT Service & Operations Stack",
        "description": "ZeroAuthy SSO + Servidora Service Desk + Gidora Escalations + Sophidora Runbooks",
        "apps": ["zeroauthy", "servidora", "gidora", "sophidora"],
    },
}

GIDORA_STATUSES = ("todo", "in_progress", "in_review", "done")
GIDORA_TYPES = ("task", "story", "bug", "epic", "incident")
GIDORA_PRIORITIES = ("critical", "high", "medium", "low")
SIGNX_STATUSES = ("draft", "sent", "viewed", "signed", "voided")
SERVIDORA_STATES = ("new", "in_progress", "on_hold", "resolved", "closed")
SERVIDORA_PRIORITIES = ("P1", "P2", "P3", "P4")
DEPLOY_ENGINES = ("auto", "quadlet", "aitherzero", "awrun", "aithercomet")

DEFAULT_STRATA_S3_URL = "http://127.0.0.1:8119"
DEFAULT_AITHERMAIL_SMTP = "127.0.0.1:1025"
DEFAULT_NEXUS_URL = "http://127.0.0.1:8225"
DEFAULT_POSTGRES_HOST = "127.0.0.1:5432"
PROBE_TIMEOUT_S = 0.7
REST_TIMEOUT_S = 5.0

_ORG_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_ID_RE = re.compile(r"^[A-Za-z0-9._:@/-]{1,80}$")
_SPACE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,23}$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}$")
_DB_LOCK = threading.RLock()


# ── Helpers & Paths ──────────────────────────────────────────────────────────

def _home(home: Optional[Any]) -> Path:
    if home:
        return Path(home).expanduser()
    env_h = os.environ.get("AWNIX_SUITE_HOME", "").strip()
    return Path(env_h).expanduser() if env_h else Path.home()


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _enterprise_root(home_dir: Path) -> Path:
    return home_dir / ".config" / "awnix" / "enterprise"


def _suite_cfg_path(home_dir: Path) -> Path:
    return _enterprise_root(home_dir) / "occupysaas-suite.json"


def _db_path(home_dir: Path) -> Path:
    return home_dir / ".local" / "share" / "awnix" / "occupysaas-suite.db"


def _clean_org(raw: Optional[str], home_dir: Path) -> str:
    cand = str(raw or "").strip().lower()
    if cand and _ORG_RE.match(cand):
        return cand
    cfg = _read_json(_suite_cfg_path(home_dir))
    saved = str(cfg.get("org") or "").strip().lower()
    return saved if _ORG_RE.match(saved) else "acme"


def _clean_url(raw: Any) -> str:
    val = str(raw or "").strip().rstrip("/")
    if not val:
        return ""
    p = urllib.parse.urlparse(val)
    if p.scheme not in ("http", "https") or not p.hostname:
        return ""
    return val


def _clean_text(raw: Any, limit: int) -> str:
    return str(raw or "").strip()[:limit]


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                return doc
    except Exception:
        pass
    return {}


def _write_json(path: Path, data: Dict[str, Any], mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, mode)
    tmp.replace(path)


def _write_secret(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, content.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(path, 0o600)


def _is_loopback(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _ssl_context(url: str) -> Optional[ssl.SSLContext]:
    if not url.lower().startswith("https://"):
        return None
    if _is_loopback(url):
        return ssl._create_unverified_context()
    # Allow internal AitherMesh 100.64.0.0/10 self-signed CA if not in system store
    host = urllib.parse.urlparse(url).hostname or ""
    try:
        if ipaddress.ip_address(host) in ipaddress.ip_network("100.64.0.0/10"):
            ca = Path("/etc/aither/tls/ca.crt")
            if ca.is_file():
                return ssl.create_default_context(cafile=str(ca))
            return ssl._create_unverified_context()
    except ValueError:
        pass
    return ssl.create_default_context()


def _http(
    method: str,
    url: str,
    *,
    payload: Optional[Any] = None,
    timeout: float = PROBE_TIMEOUT_S,
    headers: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    hdrs = {"Accept": "application/json", "User-Agent": "awnix-occupysaas-suite/1.0"}
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    ctx = _ssl_context(url)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read(1_000_000).decode("utf-8", errors="replace")
            status = int(resp.status)
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read(100_000).decode("utf-8", errors="replace")
        except Exception:
            pass
        status = int(exc.code)
    except Exception as exc:
        return {"status": None, "body": None, "error": str(getattr(exc, "reason", exc))[:180]}
    body: Any = None
    if raw.strip():
        try:
            body = json.loads(raw)
        except Exception:
            body = raw[:400]
    return {"status": status, "body": body, "error": None}


def _tcp_open(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _audit(event: str, *, target: str = "", outcome: str = "allow", fields: Optional[Dict[str, Any]] = None, home_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Best-effort tamper-evident audit append via sibling awnix_workos_bridge."""
    try:
        import awnix_workos_bridge as _wb  # type: ignore
        return _wb.awdit_append(
            event=event,
            actor="uprizeos-workos",
            action=event,
            target=target,
            outcome=outcome,
            fields=fields or {},
            home=home_dir,
        )
    except Exception:
        return None


# ── SQLite Sovereign Ledger ──────────────────────────────────────────────────

_SCHEMA = """
CREATE TABLE IF NOT EXISTS gidora_issues (
    id TEXT PRIMARY KEY,
    issue_key TEXT NOT NULL UNIQUE,
    project TEXT NOT NULL DEFAULT 'OPS',
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    issue_type TEXT NOT NULL DEFAULT 'task',
    status TEXT NOT NULL DEFAULT 'todo',
    priority TEXT NOT NULL DEFAULT 'medium',
    sprint TEXT NOT NULL DEFAULT 'Sprint 1',
    assignee TEXT NOT NULL DEFAULT '',
    linked_deal_id TEXT NOT NULL DEFAULT '',
    linked_incident_id TEXT NOT NULL DEFAULT '',
    nexus_synced_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gidora_status ON gidora_issues(status);

CREATE TABLE IF NOT EXISTS signxline_envelopes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    recipient_name TEXT NOT NULL DEFAULT '',
    recipient_email TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    document_summary TEXT NOT NULL DEFAULT '',
    linked_deal_id TEXT NOT NULL DEFAULT '',
    linked_account TEXT NOT NULL DEFAULT '',
    seal_sha256 TEXT NOT NULL DEFAULT '',
    audit_receipt_id TEXT NOT NULL DEFAULT '',
    signed_at TEXT NOT NULL DEFAULT '',
    nexus_synced_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signx_status ON signxline_envelopes(status);

CREATE TABLE IF NOT EXISTS sophidora_pages (
    id TEXT PRIMARY KEY,
    space_key TEXT NOT NULL DEFAULT 'ENG',
    title TEXT NOT NULL,
    body_markdown TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    author TEXT NOT NULL DEFAULT 'operator',
    tags_json TEXT NOT NULL DEFAULT '[]',
    linked_service TEXT NOT NULL DEFAULT '',
    nexus_synced_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_soph_space ON sophidora_pages(space_key);

CREATE TABLE IF NOT EXISTS sophidora_revisions (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    body_markdown TEXT NOT NULL,
    author TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS servidora_incidents (
    id TEXT PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    short_description TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    priority TEXT NOT NULL DEFAULT 'P3',
    state TEXT NOT NULL DEFAULT 'new',
    category TEXT NOT NULL DEFAULT 'infrastructure',
    assigned_to TEXT NOT NULL DEFAULT '',
    linked_gidora_key TEXT NOT NULL DEFAULT '',
    linked_kb_page_id TEXT NOT NULL DEFAULT '',
    nexus_synced_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_serv_state ON servidora_incidents(state);

CREATE TABLE IF NOT EXISTS deploy_runs (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL,
    bundle TEXT NOT NULL,
    engine TEXT NOT NULL,
    engine_used TEXT NOT NULL,
    apps_json TEXT NOT NULL,
    dry_run INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    awrun_job_id TEXT NOT NULL DEFAULT '',
    comet_deployment_ids_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_deploy_created ON deploy_runs(created_at DESC);
"""


def _connect(home_dir: Path) -> sqlite3.Connection:
    path = _db_path(home_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT, 0o600)
        os.close(fd)
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(_SCHEMA)
    return conn


# ── Engine & Service Discovery (100% Honest Live Probes) ─────────────────────

def _resolve_app_url(app_id: str, home_dir: Path) -> str:
    spec = OCCUPYSAAS_APPS[app_id]
    env_key = f"AWNIX_{app_id.upper()}_URL"
    cfg = _read_json(_suite_cfg_path(home_dir))
    urls = cfg.get("urls") if isinstance(cfg.get("urls"), dict) else {}
    return (
        _clean_url(os.environ.get(env_key))
        or _clean_url(urls.get(app_id))
        or str(spec["default_url"])
    )


def _find_awrun_bin() -> Optional[str]:
    cand = shutil.which("awrun")
    if cand:
        return cand
    local = Path.home() / ".local" / "bin" / "awrun"
    return str(local) if local.is_file() else None


def _find_pwsh_bin() -> Optional[str]:
    cand = shutil.which("pwsh")
    if cand:
        return cand
    local = Path.home() / ".local" / "bin" / "pwsh"
    return str(local) if local.is_file() else None


def _find_aitherzero_script(home_dir: Path) -> Tuple[Optional[Path], Optional[Path]]:
    """Locate 3069_Deploy-OccupySaaSSuite.ps1 and deploy-occupysaas-suite.psd1."""
    roots = [
        os.environ.get("AITHERZERO_ROOT", "").strip(),
        str(home_dir / "dev" / "AitherOS" / ".PRODUCTS" / ".AITHERZERO"),
        str(Path.home() / "dev" / "AitherOS" / ".PRODUCTS" / ".AITHERZERO"),
        str(home_dir / "dev" / "AitherZero"),
        str(Path.home() / "dev" / "AitherZero"),
    ]
    script_found: Optional[Path] = None
    pb_found: Optional[Path] = None
    for raw in roots:
        if not raw:
            continue
        r = Path(raw).expanduser()
        if not r.is_dir():
            continue
        sc = r / "library" / "automation-scripts" / "30-deploy" / "3069_Deploy-OccupySaaSSuite.ps1"
        pb = r / "plugins" / "aitheros" / "playbooks" / "deploy-occupysaas-suite.psd1"
        if script_found is None and sc.is_file():
            script_found = sc
        if pb_found is None and pb.is_file():
            pb_found = pb
    return script_found, pb_found


def _discover_mesh_peer_hosts(home_dir: Optional[Path] = None) -> List[str]:
    """Discover non-loopback mesh peer hosts dynamically from env & local user config (zero hardcoded IPs)."""
    hd = _home(home_dir)
    hosts: List[str] = []

    def _add_url(raw: Any) -> None:
        if not isinstance(raw, str) or not raw.strip():
            return
        s = raw.strip()
        if "://" not in s:
            host = s.split("/")[0].split(":")[0].strip()
        else:
            host = (urllib.parse.urlparse(s).hostname or "").strip()
        if not host or host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
            return
        if host not in hosts:
            hosts.append(host)

    for env_key in ("AITHER_FAIRIES_URL", "AITHER_GENESIS_URL", "AITHER_COMET_URL", "ZEROAUTHY_URL"):
        _add_url(os.environ.get(env_key))
    for raw_peer in (os.environ.get("AITHER_MESH_PEERS") or "").split(","):
        _add_url(raw_peer)

    # 1. Enrolled WorkOS / FAIRIES server config
    workos_cfg = _read_json(hd / ".config" / "awnix" / "workos.json")
    _add_url(workos_cfg.get("fairies_server_url"))

    # 2. User mesh.json (awnix_mesh_config convention)
    mesh_cfg = _read_json(hd / ".aither" / "mesh.json")
    eps = mesh_cfg.get("endpoints")
    if isinstance(eps, dict):
        for v in eps.values():
            _add_url(v)
    m_peers = mesh_cfg.get("peers")
    if isinstance(m_peers, list):
        for p in m_peers:
            if isinstance(p, dict):
                _add_url(p.get("url") or p.get("host") or p.get("ip"))

    # 3. User world-model.json peer registry
    wm_cfg = _read_json(hd / ".aither" / "world-model.json")
    _add_url(wm_cfg.get("peer_cuda_url"))
    wm_peers = wm_cfg.get("peers")
    if isinstance(wm_peers, dict):
        for p in wm_peers.values():
            if isinstance(p, dict):
                _add_url(p.get("journal_url") or p.get("fast_url"))

    return hosts[:6]


def _probe_comet_urls(home_dir: Optional[Path] = None) -> Dict[str, Any]:
    candidates: List[str] = []
    env_c = _clean_url(os.environ.get("AITHER_COMET_URL"))
    if env_c:
        candidates.append(env_c)
    candidates.extend([
        "http://127.0.0.1:8125/comet",
        "http://127.0.0.1:8155",
    ])
    for host in _discover_mesh_peer_hosts(home_dir):
        url = f"http://{host}:8125/comet"
        if url not in candidates:
            candidates.append(url)
    for base in candidates:
        res = _http("GET", f"{base}/health", timeout=0.45)
        if res["status"] == 200:
            return {"reachable": True, "url": base, "http_status": 200}
    return {"reachable": False, "url": candidates[0], "candidates_checked": candidates}


def _probe_awrun_queue() -> Dict[str, Any]:
    awrun_bin = _find_awrun_bin()
    if not awrun_bin:
        return {"available": False, "bin": None, "queued": 0, "items": []}
    try:
        proc = subprocess.run(
            [awrun_bin, "queue", "--json"],
            capture_output=True, text=True, timeout=4.0, check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout)
            items = parsed if isinstance(parsed, list) else (parsed.get("items") or parsed.get("runs") or [])
            if not isinstance(items, list):
                items = []
            return {
                "available": True,
                "bin": awrun_bin,
                "queued": len(items),
                "items": items[:25],
            }
        return {"available": True, "bin": awrun_bin, "queued": 0, "items": [], "detail": (proc.stderr or "")[:160]}
    except Exception as exc:
        return {"available": True, "bin": awrun_bin, "queued": 0, "items": [], "error": str(exc)[:160]}


def _systemd_unit_state(unit_name: str) -> str:
    if not shutil.which("systemctl"):
        return "unavailable"
    try:
        r = subprocess.run(
            ["systemctl", "--user", "is-active", f"{unit_name}.service"],
            capture_output=True, text=True, timeout=1.5, check=False,
        )
        out = (r.stdout or "").strip()
        return out or ("active" if r.returncode == 0 else "inactive")
    except Exception:
        return "unknown"


def _probe_single_app(app_id: str, home_dir: Path) -> Dict[str, Any]:
    spec = OCCUPYSAAS_APPS[app_id]
    url = _resolve_app_url(app_id, home_dir)
    hpath = str(spec["health_path"])
    r = _http("GET", f"{url}{hpath}", timeout=PROBE_TIMEOUT_S)
    reachable = r["status"] is not None
    healthy = bool(r["status"] in (200, 204))
    # Check configured AitherMesh peers for ZeroAuthy (:8443) when local loopback isn't running
    mesh_fallback = ""
    if app_id == "zeroauthy" and not healthy and _is_loopback(url):
        for host in _discover_mesh_peer_hosts(home_dir):
            cand = f"https://{host}:8443"
            mr = _http("GET", f"{cand}/healthz", timeout=0.45)
            if mr["status"] in (200, 204):
                reachable = True
                healthy = True
                mesh_fallback = cand
                break
    q_path = home_dir / ".config" / "containers" / "systemd" / f"{spec['unit_name']}.container"
    org = _clean_org(None, home_dir)
    env_path = _enterprise_root(home_dir) / org / f"{app_id}.env"
    unit_state = _systemd_unit_state(spec["unit_name"]) if home_dir == Path.home() else "staged"
    return {
        "id": app_id,
        "name": spec["name"],
        "replaces": spec["replaces"],
        "category": spec["category"],
        "license": spec["license"],
        "repo": spec["repo"],
        "image": spec["image"],
        "release": spec["release"],
        "accent": spec["accent"],
        "summary": spec["summary"],
        "integrations": list(spec["integrations"]),
        "url": mesh_fallback or url,
        "default_url": spec["default_url"],
        "host_port": spec["host_port"],
        "unit_name": f"{spec['unit_name']}.service",
        "unit_state": unit_state,
        "quadlet_staged": q_path.is_file(),
        "env_staged": env_path.is_file(),
        "reachable": reachable,
        "healthy": healthy,
        "http_status": r["status"],
        "mode": f"live-{app_id}" if healthy else "local-sovereign-ledger",
        "mesh_routed": bool(mesh_fallback),
    }


def get_suite_status(home: Optional[Any] = None, org: Optional[str] = None) -> Dict[str, Any]:
    """Live posture across all 6 OccupySaaS apps, business integrations, and deploy engines."""
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    suite_cfg = _read_json(_suite_cfg_path(home_dir))

    with ThreadPoolExecutor(max_workers=8) as pool:
        app_futs = {aid: pool.submit(_probe_single_app, aid, home_dir) for aid in OCCUPYSAAS_APP_ORDER}
        comet_fut = pool.submit(_probe_comet_urls, home_dir)
        awrun_fut = pool.submit(_probe_awrun_queue)
        strata_fut = pool.submit(_tcp_open, "127.0.0.1", 8119, 0.35)
        smtp_fut = pool.submit(_tcp_open, "127.0.0.1", 1025, 0.35)
        nexus_fut = pool.submit(_tcp_open, "127.0.0.1", 8225, 0.35)

        apps = [app_futs[aid].result() for aid in OCCUPYSAAS_APP_ORDER]
        comet_info = comet_fut.result()
        awrun_info = awrun_fut.result()
        strata_up = strata_fut.result()
        smtp_up = smtp_fut.result()
        nexus_up = nexus_fut.result()

    az_script, az_pb = _find_aitherzero_script(home_dir)
    pwsh_bin = _find_pwsh_bin()
    podman_bin = shutil.which("podman")

    counts = {"gidora_issues": 0, "signxline_envelopes": 0, "sophidora_pages": 0, "servidora_incidents": 0, "deploy_runs": 0}
    try:
        with _DB_LOCK:
            conn = _connect(home_dir)
            try:
                counts["gidora_issues"] = int(conn.execute("SELECT COUNT(*) FROM gidora_issues").fetchone()[0])
                counts["signxline_envelopes"] = int(conn.execute("SELECT COUNT(*) FROM signxline_envelopes").fetchone()[0])
                counts["sophidora_pages"] = int(conn.execute("SELECT COUNT(*) FROM sophidora_pages").fetchone()[0])
                counts["servidora_incidents"] = int(conn.execute("SELECT COUNT(*) FROM servidora_incidents").fetchone()[0])
                counts["deploy_runs"] = int(conn.execute("SELECT COUNT(*) FROM deploy_runs").fetchone()[0])
            finally:
                conn.close()
    except Exception:
        pass

    live_count = sum(1 for a in apps if a["healthy"])
    staged_count = sum(1 for a in apps if a["quadlet_staged"] or a["env_staged"])

    integrations = suite_cfg.get("integrations") if isinstance(suite_cfg.get("integrations"), dict) else {}
    za_app = next((a for a in apps if a["id"] == "zeroauthy"), {})
    business_integrations = {
        "oidc_sso": {
            "enabled": bool(integrations.get("enable_oidc", True)),
            "issuer": str(integrations.get("oidc_issuer") or za_app.get("url") or OCCUPYSAAS_APPS["zeroauthy"]["default_url"]),
            "live": bool(za_app.get("healthy")),
            "wired_apps": ["salescompel", "gidora", "sophidora", "servidora"],
        },
        "strata_s3": {
            "enabled": bool(integrations.get("enable_strata_s3", True)),
            "url": str(integrations.get("strata_s3_url") or DEFAULT_STRATA_S3_URL),
            "live": bool(strata_up),
            "wired_apps": ["gidora", "sophidora", "signxline"],
        },
        "aithermail_smtp": {
            "enabled": bool(integrations.get("enable_aithermail", True)),
            "addr": str(integrations.get("smtp_addr") or DEFAULT_AITHERMAIL_SMTP),
            "live": bool(smtp_up),
            "wired_apps": ["salescompel", "gidora", "signxline", "sophidora", "servidora"],
        },
        "company_brain_nexus": {
            "enabled": True,
            "url": _clean_url(os.environ.get("AITHER_NEXUS_URL")) or DEFAULT_NEXUS_URL,
            "live": bool(nexus_up),
            "wired_apps": ["salescompel", "gidora", "signxline", "sophidora", "servidora"],
        },
        "cross_app_workflows": {
            "enabled": bool(integrations.get("enable_cross_links", True)),
            "links": [
                {"id": "crm_to_esign", "from": "salescompel", "to": "signxline", "label": "Deal -> Contract eSignature + awdit Seal"},
                {"id": "itsm_to_jira", "from": "servidora", "to": "gidora", "label": "Incident -> Engineering Issue Escalation"},
                {"id": "wiki_to_itsm", "from": "sophidora", "to": "servidora", "label": "Team Wiki Runbook -> Service Desk KB"},
                {"id": "oidc_to_suite", "from": "zeroauthy", "to": "all", "label": "ZeroAuthy / WorkOS SSO -> All 6 Apps"},
            ],
        },
    }

    return {
        "ok": True,
        "org": org_slug,
        "suite_version": "1.0.0",
        "apps": apps,
        "bundles": [OCCUPYSAAS_BUNDLES[k] for k in ("full-suite", "revenue-ops", "engineering-ops", "it-ops", "identity-core")],
        "summary": {
            "total_apps": len(apps),
            "live_apps": live_count,
            "staged_apps": staged_count,
            "ledger_counts": counts,
        },
        "engines": {
            "awrun": awrun_info,
            "aithercomet": comet_info,
            "aitherzero": {
                "available": bool(pwsh_bin and az_script),
                "pwsh": pwsh_bin,
                "script": str(az_script) if az_script else None,
                "playbook": str(az_pb) if az_pb else None,
            },
            "podman_quadlet": {
                "available": bool(podman_bin),
                "podman": podman_bin,
                "quadlet_dir": str(home_dir / ".config" / "containers" / "systemd"),
            },
        },
        "business_integrations": business_integrations,
        "ts": _now_iso(),
    }


# ── Gidora (Jira Cloud REST Issue Tracker) ───────────────────────────────────

def gidora_list_issues(
    status: Optional[str] = None,
    project: Optional[str] = None,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    st = str(status or "").strip().lower()
    if st and st not in GIDORA_STATUSES:
        return {"ok": False, "error": f"invalid status (expected {', '.join(GIDORA_STATUSES)})", "issues": [], "count": 0}
    proj = str(project or "").strip().upper()
    if proj and not _SPACE_RE.match(proj):
        return {"ok": False, "error": "invalid project key", "issues": [], "count": 0}

    url = _resolve_app_url("gidora", home_dir)
    probe = _http("GET", f"{url}/healthz", timeout=0.35)
    if probe["status"] == 200:
        r = _http("GET", f"{url}/rest/api/3/search", timeout=REST_TIMEOUT_S)
        if r["status"] == 200 and isinstance(r["body"], dict) and isinstance(r["body"].get("issues"), list):
            return {"ok": True, "mode": "live-gidora", "url": url, "issues": r["body"]["issues"], "count": len(r["body"]["issues"])}

    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            if st and proj:
                rows = conn.execute(
                    "SELECT * FROM gidora_issues WHERE status = ? AND project = ? ORDER BY updated_at DESC",
                    (st, proj),
                ).fetchall()
            elif st:
                rows = conn.execute(
                    "SELECT * FROM gidora_issues WHERE status = ? ORDER BY updated_at DESC",
                    (st,),
                ).fetchall()
            elif proj:
                rows = conn.execute(
                    "SELECT * FROM gidora_issues WHERE project = ? ORDER BY updated_at DESC",
                    (proj,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM gidora_issues ORDER BY updated_at DESC").fetchall()
        finally:
            conn.close()
    issues = [dict(r) for r in rows]
    return {"ok": True, "mode": "local-sovereign-ledger", "url": url, "issues": issues, "count": len(issues)}


def gidora_create_issue(payload: Dict[str, Any], home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload must be an object"}
    title = _clean_text(payload.get("title") or payload.get("summary"), 200)
    if not title:
        return {"ok": False, "error": "title is required"}
    project = _clean_text(payload.get("project") or "OPS", 16).upper()
    if not _SPACE_RE.match(project):
        project = "OPS"
    itype = str(payload.get("issue_type") or "task").strip().lower()
    if itype not in GIDORA_TYPES:
        itype = "task"
    status = str(payload.get("status") or "todo").strip().lower()
    if status not in GIDORA_STATUSES:
        status = "todo"
    priority = str(payload.get("priority") or "medium").strip().lower()
    if priority not in GIDORA_PRIORITIES:
        priority = "medium"
    sprint = _clean_text(payload.get("sprint") or "Sprint 1", 64)
    assignee = _clean_text(payload.get("assignee"), 80)
    desc = _clean_text(payload.get("description"), 4000)
    linked_deal = _clean_text(payload.get("linked_deal_id"), 80)
    linked_inc = _clean_text(payload.get("linked_incident_id"), 80)

    now = _now_iso()
    iid = _new_id("gid")
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            cnt = int(conn.execute("SELECT COUNT(*) FROM gidora_issues WHERE project = ?", (project,)).fetchone()[0])
            issue_key = f"{project}-{101 + cnt}"
            while conn.execute("SELECT 1 FROM gidora_issues WHERE issue_key = ?", (issue_key,)).fetchone():
                cnt += 1
                issue_key = f"{project}-{101 + cnt}"
            conn.execute(
                """INSERT INTO gidora_issues
                   (id, issue_key, project, title, description, issue_type, status, priority, sprint,
                    assignee, linked_deal_id, linked_incident_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, issue_key, project, title, desc, itype, status, priority, sprint, assignee, linked_deal, linked_inc, now, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM gidora_issues WHERE id = ?", (iid,)).fetchone())
        finally:
            conn.close()
    _audit("gidora.issue.created", target=row["issue_key"], fields={"project": project, "priority": priority}, home_dir=home_dir)
    return {"ok": True, "mode": "local-sovereign-ledger", "issue": row}


def gidora_update_issue(issue_id: str, patch: Dict[str, Any], home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not _ID_RE.match(str(issue_id or "")):
        return {"ok": False, "error": "invalid issue_id"}
    if not isinstance(patch, dict):
        return {"ok": False, "error": "patch must be an object"}
    updates: Dict[str, Any] = {}
    if "title" in patch:
        t = _clean_text(patch["title"], 200)
        if t:
            updates["title"] = t
    if "description" in patch:
        updates["description"] = _clean_text(patch["description"], 4000)
    if "status" in patch:
        st = str(patch["status"]).strip().lower()
        if st not in GIDORA_STATUSES:
            return {"ok": False, "error": f"invalid status (expected {', '.join(GIDORA_STATUSES)})"}
        updates["status"] = st
    if "priority" in patch:
        pr = str(patch["priority"]).strip().lower()
        if pr not in GIDORA_PRIORITIES:
            return {"ok": False, "error": f"invalid priority (expected {', '.join(GIDORA_PRIORITIES)})"}
        updates["priority"] = pr
    if "assignee" in patch:
        updates["assignee"] = _clean_text(patch["assignee"], 80)
    if "sprint" in patch:
        updates["sprint"] = _clean_text(patch["sprint"], 64)
    if not updates:
        return {"ok": False, "error": "no valid fields to update"}
    updates["updated_at"] = _now_iso()

    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            row = conn.execute(
                "SELECT * FROM gidora_issues WHERE id = ? OR issue_key = ?",
                (issue_id, issue_id),
            ).fetchone()
            if not row:
                return {"ok": False, "error": "issue_not_found"}
            merged = dict(row)
            merged.update(updates)
            conn.execute(
                """UPDATE gidora_issues
                   SET title = ?, description = ?, status = ?, priority = ?,
                       assignee = ?, sprint = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    merged["title"],
                    merged["description"],
                    merged["status"],
                    merged["priority"],
                    merged["assignee"],
                    merged["sprint"],
                    merged["updated_at"],
                    row["id"],
                ),
            )
            conn.commit()
            updated = dict(conn.execute("SELECT * FROM gidora_issues WHERE id = ?", (row["id"],)).fetchone())
        finally:
            conn.close()
    _audit("gidora.issue.updated", target=updated["issue_key"], fields={"status": updated["status"]}, home_dir=home_dir)
    return {"ok": True, "mode": "local-sovereign-ledger", "issue": updated}


# ── SignXLine (DocuSign eSignature REST v2.1) ────────────────────────────────

def _seal_envelope_digest(env: Dict[str, Any]) -> str:
    canonical = json.dumps(
        {
            "id": env.get("id"),
            "title": env.get("title"),
            "recipient_email": env.get("recipient_email"),
            "document_summary": env.get("document_summary"),
            "linked_deal_id": env.get("linked_deal_id"),
            "signed_at": env.get("signed_at"),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def signxline_list_envelopes(status: Optional[str] = None, home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    st = str(status or "").strip().lower()
    if st and st not in SIGNX_STATUSES:
        return {"ok": False, "error": f"invalid status (expected {', '.join(SIGNX_STATUSES)})", "envelopes": [], "count": 0}
    url = _resolve_app_url("signxline", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            if st:
                rows = conn.execute("SELECT * FROM signxline_envelopes WHERE status = ? ORDER BY updated_at DESC", (st,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM signxline_envelopes ORDER BY updated_at DESC").fetchall()
        finally:
            conn.close()
    envs = [dict(r) for r in rows]
    return {"ok": True, "mode": "local-sovereign-ledger", "url": url, "envelopes": envs, "count": len(envs)}


def signxline_create_envelope(payload: Dict[str, Any], home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload must be an object"}
    title = _clean_text(payload.get("title") or payload.get("subject"), 200)
    if not title:
        return {"ok": False, "error": "title is required"}
    r_name = _clean_text(payload.get("recipient_name"), 120)
    r_email = _clean_text(payload.get("recipient_email"), 160).lower()
    if r_email and not _EMAIL_RE.match(r_email):
        return {"ok": False, "error": "invalid recipient_email"}
    status = str(payload.get("status") or "sent").strip().lower()
    if status not in SIGNX_STATUSES:
        status = "sent"
    doc_sum = _clean_text(payload.get("document_summary"), 2000)
    deal_id = _clean_text(payload.get("linked_deal_id"), 80)
    acct = _clean_text(payload.get("linked_account"), 160)

    now = _now_iso()
    eid = _new_id("env")
    signed_at = now if status == "signed" else ""
    seal = _seal_envelope_digest({
        "id": eid, "title": title, "recipient_email": r_email,
        "document_summary": doc_sum, "linked_deal_id": deal_id, "signed_at": signed_at,
    }) if status == "signed" else ""

    rec = _audit("signxline.envelope.created", target=eid, fields={"status": status, "linked_deal_id": deal_id}, home_dir=home_dir)
    receipt_id = str((rec or {}).get("entry", {}).get("hash") or (rec or {}).get("hash") or "")[:24]

    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(
                """INSERT INTO signxline_envelopes
                   (id, title, recipient_name, recipient_email, status, document_summary,
                    linked_deal_id, linked_account, seal_sha256, audit_receipt_id, signed_at, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (eid, title, r_name, r_email, status, doc_sum, deal_id, acct, seal, receipt_id, signed_at, now, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM signxline_envelopes WHERE id = ?", (eid,)).fetchone())
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign-ledger", "envelope": row}


def signxline_update_envelope(envelope_id: str, patch: Dict[str, Any], home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not _ID_RE.match(str(envelope_id or "")):
        return {"ok": False, "error": "invalid envelope_id"}
    if not isinstance(patch, dict):
        return {"ok": False, "error": "patch must be an object"}
    status = str(patch.get("status") or "").strip().lower()
    if status and status not in SIGNX_STATUSES:
        return {"ok": False, "error": f"invalid status (expected {', '.join(SIGNX_STATUSES)})"}

    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            existing = conn.execute("SELECT * FROM signxline_envelopes WHERE id = ?", (envelope_id,)).fetchone()
            if not existing:
                return {"ok": False, "error": "envelope_not_found"}
            cur = dict(existing)
            now = _now_iso()
            new_status = status or cur["status"]
            signed_at = cur["signed_at"]
            seal = cur["seal_sha256"]
            receipt_id = cur["audit_receipt_id"]
            if new_status == "signed" and not signed_at:
                signed_at = now
                cur["signed_at"] = signed_at
                seal = _seal_envelope_digest(cur)
                rec = _audit("signxline.envelope.signed", target=envelope_id, fields={"seal_sha256": seal, "linked_deal_id": cur["linked_deal_id"]}, home_dir=home_dir)
                receipt_id = str((rec or {}).get("entry", {}).get("hash") or (rec or {}).get("hash") or seal)[:24]
            elif new_status == "voided":
                _audit("signxline.envelope.voided", target=envelope_id, fields={}, home_dir=home_dir)
            conn.execute(
                "UPDATE signxline_envelopes SET status = ?, signed_at = ?, seal_sha256 = ?, audit_receipt_id = ?, updated_at = ? WHERE id = ?",
                (new_status, signed_at, seal, receipt_id, now, envelope_id),
            )
            conn.commit()
            updated = dict(conn.execute("SELECT * FROM signxline_envelopes WHERE id = ?", (envelope_id,)).fetchone())
        finally:
            conn.close()
    return {"ok": True, "mode": "local-sovereign-ledger", "envelope": updated}


def signxline_create_from_deal(
    deal_id: str,
    *,
    recipient_name: str = "",
    recipient_email: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Cross-app CRM -> eSign workflow: create a SignXLine contract envelope from a SalesCompel deal."""
    home_dir = _home(home)
    if not _ID_RE.match(str(deal_id or "")):
        return {"ok": False, "error": "invalid deal_id"}
    deal: Optional[Dict[str, Any]] = None
    try:
        import awnix_enterprise_stack as _es  # type: ignore
        res = _es.salescompel_list_deals(home=home_dir)
        for d in (res.get("deals") or []):
            if str(d.get("id")) == str(deal_id):
                deal = d
                break
    except Exception:
        deal = None
    if deal is None:
        return {"ok": False, "error": "deal_not_found"}

    acct = str(deal.get("account_name") or deal.get("owner") or "Enterprise Account")
    amt = float(deal.get("amount") or 0.0)
    cur = str(deal.get("currency") or "USD")
    summary = (
        f"Master Services Agreement & Order Form for {deal.get('name')} ({acct}) — "
        f"{cur} {amt:,.0f} · Stage: {deal.get('stage')} · Close: {deal.get('close_date') or 'TBD'}"
    )
    return signxline_create_envelope(
        {
            "title": f"MSA & Order Form — {deal.get('name')}",
            "recipient_name": recipient_name or str(deal.get("owner") or acct),
            "recipient_email": recipient_email,
            "status": "sent",
            "document_summary": summary,
            "linked_deal_id": str(deal.get("id")),
            "linked_account": acct,
        },
        home=home_dir,
    )


# ── Sophidora (Confluence Team Wiki) ─────────────────────────────────────────

def sophidora_list_pages(space_key: Optional[str] = None, home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    sp = str(space_key or "").strip().upper()
    if sp and not _SPACE_RE.match(sp):
        return {"ok": False, "error": "invalid space_key", "pages": [], "count": 0}
    url = _resolve_app_url("sophidora", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            if sp:
                rows = conn.execute("SELECT * FROM sophidora_pages WHERE space_key = ? ORDER BY updated_at DESC", (sp,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM sophidora_pages ORDER BY updated_at DESC").fetchall()
        finally:
            conn.close()
    pages = []
    for r in rows:
        d = dict(r)
        try:
            d["tags"] = json.loads(d.pop("tags_json", "[]") or "[]")
        except Exception:
            d["tags"] = []
        pages.append(d)
    return {"ok": True, "mode": "local-sovereign-ledger", "url": url, "pages": pages, "count": len(pages)}


def sophidora_create_page(payload: Dict[str, Any], home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload must be an object"}
    title = _clean_text(payload.get("title"), 200)
    if not title:
        return {"ok": False, "error": "title is required"}
    sp = _clean_text(payload.get("space_key") or "ENG", 24).upper()
    if not _SPACE_RE.match(sp):
        sp = "ENG"
    body = _clean_text(payload.get("body_markdown") or payload.get("body"), 32000)
    author = _clean_text(payload.get("author") or "operator", 80)
    linked_svc = _clean_text(payload.get("linked_service"), 80)
    tags = [str(t).strip()[:32] for t in (payload.get("tags") or []) if str(t).strip()][:10]

    now = _now_iso()
    pid = _new_id("page")
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(
                """INSERT INTO sophidora_pages
                   (id, space_key, title, body_markdown, version, author, tags_json, linked_service, created_at, updated_at)
                   VALUES (?,?,?,?,1,?,?,?,?,?)""",
                (pid, sp, title, body, author, json.dumps(tags), linked_svc, now, now),
            )
            conn.execute(
                "INSERT INTO sophidora_revisions (id, page_id, version, body_markdown, author, created_at) VALUES (?,?,1,?,?,?)",
                (_new_id("rev"), pid, body, author, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM sophidora_pages WHERE id = ?", (pid,)).fetchone())
        finally:
            conn.close()
    row["tags"] = tags
    row.pop("tags_json", None)
    _audit("sophidora.page.created", target=pid, fields={"space_key": sp, "title": title}, home_dir=home_dir)
    return {"ok": True, "mode": "local-sovereign-ledger", "page": row}


def sophidora_update_page(page_id: str, patch: Dict[str, Any], home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not _ID_RE.match(str(page_id or "")):
        return {"ok": False, "error": "invalid page_id"}
    if not isinstance(patch, dict):
        return {"ok": False, "error": "patch must be an object"}
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            cur = conn.execute("SELECT * FROM sophidora_pages WHERE id = ?", (page_id,)).fetchone()
            if not cur:
                return {"ok": False, "error": "page_not_found"}
            title = _clean_text(patch.get("title") or cur["title"], 200)
            body = _clean_text(patch.get("body_markdown") if "body_markdown" in patch else cur["body_markdown"], 32000)
            author = _clean_text(patch.get("author") or cur["author"], 80)
            ver = int(cur["version"]) + 1
            now = _now_iso()
            conn.execute(
                "UPDATE sophidora_pages SET title = ?, body_markdown = ?, version = ?, author = ?, updated_at = ? WHERE id = ?",
                (title, body, ver, author, now, page_id),
            )
            conn.execute(
                "INSERT INTO sophidora_revisions (id, page_id, version, body_markdown, author, created_at) VALUES (?,?,?,?,?,?)",
                (_new_id("rev"), page_id, ver, body, author, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM sophidora_pages WHERE id = ?", (page_id,)).fetchone())
        finally:
            conn.close()
    try:
        row["tags"] = json.loads(row.pop("tags_json", "[]") or "[]")
    except Exception:
        row["tags"] = []
    _audit("sophidora.page.updated", target=page_id, fields={"version": ver}, home_dir=home_dir)
    return {"ok": True, "mode": "local-sovereign-ledger", "page": row}


# ── Servidora (ServiceNow Table API IT Service Desk) ─────────────────────────

def servidora_list_incidents(state: Optional[str] = None, home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    st = str(state or "").strip().lower()
    if st and st not in SERVIDORA_STATES:
        return {"ok": False, "error": f"invalid state (expected {', '.join(SERVIDORA_STATES)})", "incidents": [], "count": 0}
    url = _resolve_app_url("servidora", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            if st:
                rows = conn.execute("SELECT * FROM servidora_incidents WHERE state = ? ORDER BY updated_at DESC", (st,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM servidora_incidents ORDER BY updated_at DESC").fetchall()
        finally:
            conn.close()
    incs = [dict(r) for r in rows]
    return {"ok": True, "mode": "local-sovereign-ledger", "url": url, "incidents": incs, "count": len(incs)}


def servidora_create_incident(payload: Dict[str, Any], home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload must be an object"}
    short_desc = _clean_text(payload.get("short_description") or payload.get("title"), 240)
    if not short_desc:
        return {"ok": False, "error": "short_description is required"}
    desc = _clean_text(payload.get("description"), 4000)
    prio = str(payload.get("priority") or "P3").strip().upper()
    if prio not in SERVIDORA_PRIORITIES:
        prio = "P3"
    state = str(payload.get("state") or "new").strip().lower()
    if state not in SERVIDORA_STATES:
        state = "new"
    cat = _clean_text(payload.get("category") or "infrastructure", 64).lower()
    assigned = _clean_text(payload.get("assigned_to"), 80)
    kb_id = _clean_text(payload.get("linked_kb_page_id"), 80)

    now = _now_iso()
    iid = _new_id("inc")
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            cnt = int(conn.execute("SELECT COUNT(*) FROM servidora_incidents").fetchone()[0])
            num = f"INC{10001 + cnt:07d}"
            while conn.execute("SELECT 1 FROM servidora_incidents WHERE number = ?", (num,)).fetchone():
                cnt += 1
                num = f"INC{10001 + cnt:07d}"
            conn.execute(
                """INSERT INTO servidora_incidents
                   (id, number, short_description, description, priority, state, category, assigned_to,
                    linked_kb_page_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, num, short_desc, desc, prio, state, cat, assigned, kb_id, now, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM servidora_incidents WHERE id = ?", (iid,)).fetchone())
        finally:
            conn.close()
    _audit("servidora.incident.created", target=row["number"], fields={"priority": prio, "category": cat}, home_dir=home_dir)
    return {"ok": True, "mode": "local-sovereign-ledger", "incident": row}


def servidora_update_incident(incident_id: str, patch: Dict[str, Any], home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    if not _ID_RE.match(str(incident_id or "")):
        return {"ok": False, "error": "invalid incident_id"}
    if not isinstance(patch, dict):
        return {"ok": False, "error": "patch must be an object"}
    updates: Dict[str, Any] = {}
    if "state" in patch:
        st = str(patch["state"]).strip().lower()
        if st not in SERVIDORA_STATES:
            return {"ok": False, "error": f"invalid state (expected {', '.join(SERVIDORA_STATES)})"}
        updates["state"] = st
    if "priority" in patch:
        pr = str(patch["priority"]).strip().upper()
        if pr not in SERVIDORA_PRIORITIES:
            return {"ok": False, "error": f"invalid priority (expected {', '.join(SERVIDORA_PRIORITIES)})"}
        updates["priority"] = pr
    if "assigned_to" in patch:
        updates["assigned_to"] = _clean_text(patch["assigned_to"], 80)
    if "linked_kb_page_id" in patch:
        updates["linked_kb_page_id"] = _clean_text(patch["linked_kb_page_id"], 80)
    if "short_description" in patch:
        sd = _clean_text(patch["short_description"], 240)
        if sd:
            updates["short_description"] = sd
    if not updates:
        return {"ok": False, "error": "no valid fields to update"}
    updates["updated_at"] = _now_iso()

    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            row = conn.execute(
                "SELECT * FROM servidora_incidents WHERE id = ? OR number = ?",
                (incident_id, incident_id),
            ).fetchone()
            if not row:
                return {"ok": False, "error": "incident_not_found"}
            merged = dict(row)
            merged.update(updates)
            conn.execute(
                """UPDATE servidora_incidents
                   SET state = ?, priority = ?, assigned_to = ?, linked_kb_page_id = ?,
                       short_description = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    merged["state"],
                    merged["priority"],
                    merged["assigned_to"],
                    merged["linked_kb_page_id"],
                    merged["short_description"],
                    merged["updated_at"],
                    row["id"],
                ),
            )
            conn.commit()
            updated = dict(conn.execute("SELECT * FROM servidora_incidents WHERE id = ?", (row["id"],)).fetchone())
        finally:
            conn.close()
    _audit("servidora.incident.updated", target=updated["number"], fields={"state": updated["state"]}, home_dir=home_dir)
    return {"ok": True, "mode": "local-sovereign-ledger", "incident": updated}


def servidora_escalate_to_gidora(incident_id: str, *, project: str = "ITSM", home: Optional[Any] = None) -> Dict[str, Any]:
    """Cross-app ITSM -> Jira workflow: escalate a Servidora incident into a linked Gidora issue."""
    home_dir = _home(home)
    if not _ID_RE.match(str(incident_id or "")):
        return {"ok": False, "error": "invalid incident_id"}
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            row = conn.execute("SELECT * FROM servidora_incidents WHERE id = ? OR number = ?", (incident_id, incident_id)).fetchone()
            if not row:
                return {"ok": False, "error": "incident_not_found"}
            inc = dict(row)
        finally:
            conn.close()

    prio_map = {"P1": "critical", "P2": "high", "P3": "medium", "P4": "low"}
    issue_res = gidora_create_issue(
        {
            "project": project,
            "title": f"[{inc['number']}] {inc['short_description']}",
            "description": f"Escalated from Servidora incident {inc['number']} ({inc['category']}).\n\n{inc['description']}",
            "issue_type": "incident",
            "status": "todo",
            "priority": prio_map.get(inc["priority"], "medium"),
            "assignee": inc["assigned_to"],
            "linked_incident_id": inc["id"],
        },
        home=home_dir,
    )
    if not issue_res.get("ok"):
        return issue_res
    issue = issue_res["issue"]
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(
                "UPDATE servidora_incidents SET linked_gidora_key = ?, state = CASE WHEN state = 'new' THEN 'in_progress' ELSE state END, updated_at = ? WHERE id = ?",
                (issue["issue_key"], _now_iso(), inc["id"]),
            )
            conn.commit()
            updated_inc = dict(conn.execute("SELECT * FROM servidora_incidents WHERE id = ?", (inc["id"],)).fetchone())
        finally:
            conn.close()
    _audit("servidora.incident.escalated", target=inc["number"], fields={"gidora_key": issue["issue_key"]}, home_dir=home_dir)
    return {"ok": True, "incident": updated_inc, "issue": issue}


# ── Company Brain Sync & Explicit Demo Seed ──────────────────────────────────

def sync_record_to_nexus(app_id: str, record_id: str, home: Optional[Any] = None) -> Dict[str, Any]:
    """Index a Gidora issue, SignXLine envelope, Sophidora page, or Servidora incident into AitherNexus Company Brain."""
    home_dir = _home(home)
    app = str(app_id or "").strip().lower()
    if app not in ("gidora", "signxline", "sophidora", "servidora"):
        return {"ok": False, "error": "unsupported_app"}
    if not _ID_RE.match(str(record_id or "")):
        return {"ok": False, "error": "invalid_record_id"}

    _NEXUS_SELECT_SQL = {
        "gidora": "SELECT * FROM gidora_issues WHERE id = ? OR issue_key = ?",
        "signxline": "SELECT * FROM signxline_envelopes WHERE id = ? OR id = ?",
        "sophidora": "SELECT * FROM sophidora_pages WHERE id = ? OR id = ?",
        "servidora": "SELECT * FROM servidora_incidents WHERE id = ? OR number = ?",
    }
    _NEXUS_UPDATE_SQL = {
        "gidora": "UPDATE gidora_issues SET nexus_synced_at = ? WHERE id = ?",
        "signxline": "UPDATE signxline_envelopes SET nexus_synced_at = ? WHERE id = ?",
        "sophidora": "UPDATE sophidora_pages SET nexus_synced_at = ? WHERE id = ?",
        "servidora": "UPDATE servidora_incidents SET nexus_synced_at = ? WHERE id = ?",
    }
    select_sql = _NEXUS_SELECT_SQL[app]
    update_sql = _NEXUS_UPDATE_SQL[app]
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            row = conn.execute(select_sql, (record_id, record_id)).fetchone()
            if not row:
                return {"ok": False, "error": "record_not_found"}
            rec = dict(row)
        finally:
            conn.close()

    org = _clean_org(None, home_dir)
    title = str(rec.get("title") or rec.get("short_description") or rec.get("id"))
    content = json.dumps(rec, ensure_ascii=False, indent=2)[:4000]
    nexus_url = _clean_url(os.environ.get("AITHER_NEXUS_URL")) or DEFAULT_NEXUS_URL
    upsert_key = f"occupysaas:{app}:{rec['id']}"
    resp = _http(
        "POST",
        f"{nexus_url}/api/nexus/ingest",
        payload={
            "title": f"[{app.upper()}] {title}",
            "content": content,
            "scope": "company",
            "visibility": "team",
            "collection": f"occupysaas:{app}",
            "workspace": org,
            "workspace_id": org,
            "upsert_key": upsert_key,
            "tags": ["occupysaas", app, org],
            "metadata": {"source_app": app, "record_id": rec["id"]},
        },
        timeout=3.0,
    )
    if resp["status"] not in (200, 201):
        return {"ok": False, "error": "nexus_offline", "http_status": resp["status"], "detail": resp["error"]}
    now = _now_iso()
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(update_sql, (now, rec["id"]))
            conn.commit()
        finally:
            conn.close()
    return {"ok": True, "synced_at": now, "upsert_key": upsert_key, "app": app, "record_id": rec["id"]}


def seed_occupysaas_workos_demo(org: str = "acme", home: Optional[Any] = None) -> Dict[str, Any]:
    """Explicitly seed linked demo data across Gidora, SignXLine, Sophidora, and Servidora."""
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    created = {"gidora": 0, "signxline": 0, "sophidora": 0, "servidora": 0}

    if gidora_list_issues(home=home_dir)["count"] == 0:
        for item in (
            {"project": "WORKOS", "title": "Enable ZeroAuthy OIDC SSO across all 6 OccupySaaS services", "issue_type": "epic", "status": "in_progress", "priority": "high", "sprint": "WorkOS Q1", "assignee": "platform-team"},
            {"project": "WORKOS", "title": "Wire SignXLine MSA envelopes to SalesCompel deal close", "issue_type": "story", "status": "in_review", "priority": "high", "sprint": "WorkOS Q1", "assignee": "revops"},
            {"project": "ITSM", "title": "Configure AitherStrata S3 lifecycle retention for Gidora & Sophidora attachments", "issue_type": "task", "status": "todo", "priority": "medium", "sprint": "WorkOS Q1", "assignee": "infra"},
        ):
            if gidora_create_issue(item, home=home_dir).get("ok"):
                created["gidora"] += 1

    if signxline_list_envelopes(home=home_dir)["count"] == 0:
        for item in (
            {"title": f"Enterprise Master Services Agreement — {org_slug.title()}", "recipient_name": "Alex Rivera", "recipient_email": f"alex@{org_slug}.example.com", "status": "sent", "document_summary": "Annual WorkOS + FAIRIES Server deployment MSA ($120,000 ARR)", "linked_account": f"{org_slug.title()} Holdings"},
            {"title": "Mutual NDA & Data Processing Addendum (Zero-Egress)", "recipient_name": "Jordan Chen", "recipient_email": f"legal@{org_slug}.example.com", "status": "signed", "document_summary": "Sovereign local-first DPA with cryptographic awseal & awdit audit receipts", "linked_account": "Northwind Logistics"},
        ):
            if signxline_create_envelope(item, home=home_dir).get("ok"):
                created["signxline"] += 1

    kb_id = ""
    if sophidora_list_pages(home=home_dir)["count"] == 0:
        r1 = sophidora_create_page(
            {
                "space_key": "ITSM",
                "title": "ZeroAuthy OIDC + WorkOS Failover Runbook",
                "body_markdown": "# ZeroAuthy OIDC Failover\n\n1. Verify `https://127.0.0.1:8443/healthz`.\n2. Run `awrun queue --json` to inspect active deploys.\n3. Verify tamper-evident `awdit` audit chain before promoting.",
                "tags": ["runbook", "oidc", "zeroauthy", "workos"],
                "linked_service": "zeroauthy",
            },
            home=home_dir,
        )
        if r1.get("ok"):
            created["sophidora"] += 1
            kb_id = str(r1["page"]["id"])
        r2 = sophidora_create_page(
            {
                "space_key": "ENG",
                "title": "OccupySaaS Architecture on Aitherium Infrastructure",
                "body_markdown": "# OccupySaaS WorkOS\n\nAll 6 clean-room Apache-2.0 apps orchestrated by **AitherZero** `.psd1` playbooks, **AitherComet** Quadlets, and **awrun** priority queues.",
                "tags": ["architecture", "aitherzero", "aithercomet", "awrun"],
                "linked_service": "aithercomet",
            },
            home=home_dir,
        )
        if r2.get("ok"):
            created["sophidora"] += 1

    if servidora_list_incidents(home=home_dir)["count"] == 0:
        for item in (
            {"short_description": "Verify AitherMail SMTP relay TLS cert for SignXLine envelope notifications", "description": "Ensure port 1025 Proton/AitherMail bridge delivers e-sign invites.", "priority": "P2", "state": "in_progress", "category": "email", "assigned_to": "it-ops", "linked_kb_page_id": kb_id},
            {"short_description": "Onboard new engineering workstation into FAIRIES WorkOS + Gidora SSO", "description": "Standard workstation enrollment + SCIM group sync via awiam.", "priority": "P3", "state": "new", "category": "access", "assigned_to": "helpdesk", "linked_kb_page_id": kb_id},
        ):
            if servidora_create_incident(item, home=home_dir).get("ok"):
                created["servidora"] += 1

    return {"ok": True, "org": org_slug, "created": created}


# ── Real Multi-Engine Deployment Orchestrator (AitherZero / awrun / Comet / Quadlet) ──

def _resolve_selected_apps(bundle: str, apps: Optional[Iterable[str]]) -> List[str]:
    if apps:
        out: List[str] = []
        for a in apps:
            k = str(a or "").strip().lower()
            if k in OCCUPYSAAS_APPS and k not in out:
                out.append(k)
        if out:
            return out
    b = OCCUPYSAAS_BUNDLES.get(str(bundle or "full-suite").strip().lower())
    return list(b["apps"]) if b else list(OCCUPYSAAS_APP_ORDER)


def _render_quadlet_and_env(
    app_id: str,
    org_slug: str,
    base_dir: Path,
    integrations: Dict[str, Any],
    selected_apps: List[str],
) -> Tuple[str, str, Dict[str, Any]]:
    spec = OCCUPYSAAS_APPS[app_id]
    db_prefix = org_slug.replace("-", "_")
    db_role = f"{db_prefix}_{app_id}"
    db_pass = secrets.token_urlsafe(24)
    oidc_secret = secrets.token_urlsafe(24)
    pg_host = str(integrations.get("postgres_host") or DEFAULT_POSTGRES_HOST)
    oidc_issuer = str(integrations.get("oidc_issuer") or OCCUPYSAAS_APPS["zeroauthy"]["default_url"])
    strata_url = str(integrations.get("strata_s3_url") or DEFAULT_STRATA_S3_URL)
    smtp_addr = str(integrations.get("smtp_addr") or DEFAULT_AITHERMAIL_SMTP)
    en_oidc = bool(integrations.get("enable_oidc", True))
    en_s3 = bool(integrations.get("enable_strata_s3", True))
    en_smtp = bool(integrations.get("enable_aithermail", True))
    en_links = bool(integrations.get("enable_cross_links", True))

    upper = app_id.upper()
    app_url = f"{spec['scheme']}://127.0.0.1:{spec['host_port']}"
    env_path = base_dir / f"{app_id}.env"

    env_lines = [
        f"# OccupySaaS {spec['name']} ({spec['replaces']}) — org={org_slug} (mode 0600)",
        f"{upper}_IMAGE={spec['image']}",
        f"{upper}_URL={app_url}",
        f"{upper}_PORT={spec['host_port']}",
    ]
    if app_id == "zeroauthy":
        env_lines.extend([
            f"ZEROAUTHY_SERVER__LISTEN=:{spec['container_port']}",
            f"ZEROAUTHY_SERVER__SYSTEM_HOST=system.localhost:{spec['host_port']}",
            "ZEROAUTHY_STORAGE__DSN=sqlite:///data/zeroauthy.db",
            "ZEROAUTHY_STORAGE__AUTO_MIGRATE=true",
            "ZEROAUTHY_SERVER__TLS_SELF_SIGNED=true",
            f"ZEROAUTHY_SECURITY__MASTER_KEY={base64.b64encode(secrets.token_bytes(32)).decode('ascii')}",
        ])
    elif app_id == "salescompel":
        env_lines.append(f"DATABASE_URL=postgres://{db_role}:{db_pass}@{pg_host}/{db_role}?sslmode=disable")
        if en_oidc:
            env_lines.extend([
                f"OIDC_ISSUER={oidc_issuer}",
                f"OIDC_CLIENT_ID=salescompel-{org_slug}",
                f"OIDC_CLIENT_SECRET={oidc_secret}",
            ])
    elif app_id == "signxline":
        env_lines.extend([
            f"SIGNXLINE_LISTEN=0.0.0.0:{spec['container_port']}",
            f"SIGNXLINE_DATABASE_URL=postgres://{db_role}:{db_pass}@{pg_host}/{db_role}?sslmode=disable",
            f"SIGNXLINE_MASTER_KEY={base64.b64encode(secrets.token_bytes(32)).decode('ascii')}",
        ])
        if en_smtp:
            env_lines.extend([
                f"SIGNXLINE_SMTP_ADDR={smtp_addr}",
                f"SIGNXLINE_SMTP_FROM=sign@{org_slug}.local",
            ])
    else:
        env_lines.append(f"{upper}_DATABASE_URL=postgres://{db_role}:{db_pass}@{pg_host}/{db_role}?sslmode=disable")
        if en_oidc:
            env_lines.extend([
                f"{upper}_OIDC_ISSUER={oidc_issuer}",
                f"{upper}_OIDC_CLIENT_ID={app_id}-{org_slug}",
                f"{upper}_OIDC_CLIENT_SECRET={oidc_secret}",
                f"{upper}_OIDC_NAME=ZeroAuthy SSO ({org_slug})",
            ])
        if en_s3 and app_id in ("gidora", "sophidora"):
            env_lines.extend([
                f"{upper}_S3_URL={strata_url}",
                f"{upper}_S3_REGION=us-east-1",
            ])
        if en_smtp:
            env_lines.extend([
                f"{upper}_SMTP_ADDR={smtp_addr}",
                f"{upper}_SMTP_FROM={app_id}@{org_slug}.local",
            ])
        if en_links and app_id == "servidora":
            if "gidora" in selected_apps:
                env_lines.append("SERVIDORA_GIDORA_NETWORKS=127.0.0.0/8,100.64.0.0/10")
            if "sophidora" in selected_apps:
                env_lines.append("SERVIDORA_SOPHIDORA_URL=http://127.0.0.1:8086")
                env_lines.append("SERVIDORA_SOPHIDORA_SPACE=ITSM")

    quadlet_text = (
        "[Unit]\n"
        f"Description=OccupySaaS {spec['name']} ({spec['replaces']}) — org {org_slug}\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Container]\n"
        f"ContainerName={spec['unit_name']}\n"
        f"Image={spec['image']}\n"
        f"PublishPort=127.0.0.1:{spec['host_port']}:{spec['container_port']}\n"
        f"EnvironmentFile={env_path}\n"
        "PodmanArgs=--memory=512m\n\n"
        "[Service]\n"
        "Restart=on-failure\n"
        "TimeoutStartSec=90\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    comet_spec = {
        "service_name": spec["unit_name"],
        "image": spec["image"],
        "target": "quadlet",
        "ports": [spec["host_port"]],
        "health_check": f"{app_url}{spec['health_path']}",
        "env_vars": {
            f"{upper}_URL": app_url,
            f"{upper}_PORT": str(spec["host_port"]),
        },
    }
    return ("\n".join(env_lines) + "\n"), quadlet_text, comet_spec


def _render_aitherzero_psd1(org_slug: str, bundle: str, apps: List[str], integrations: Dict[str, Any]) -> str:
    app_csv = ",".join(apps)
    return (
        f"# Generated by UprizeOS WorkOS (awnix_occupysaas_suite) for org '{org_slug}'\n"
        "@{\n"
        f"    Org              = '{org_slug}'\n"
        f"    Bundle           = '{bundle}'\n"
        f"    Apps             = '{app_csv}'\n"
        f"    EnableOidc       = {'$true' if integrations.get('enable_oidc', True) else '$false'}\n"
        f"    EnableStrataS3   = {'$true' if integrations.get('enable_strata_s3', True) else '$false'}\n"
        f"    EnableAitherMail = {'$true' if integrations.get('enable_aithermail', True) else '$false'}\n"
        f"    EnableCrossLinks = {'$true' if integrations.get('enable_cross_links', True) else '$false'}\n"
        f"    ZeroAuthyUrl     = '{integrations.get('oidc_issuer') or OCCUPYSAAS_APPS['zeroauthy']['default_url']}'\n"
        f"    StrataS3Url      = '{integrations.get('strata_s3_url') or DEFAULT_STRATA_S3_URL}'\n"
        f"    SmtpAddr         = '{integrations.get('smtp_addr') or DEFAULT_AITHERMAIL_SMTP}'\n"
        "}\n"
    )


def wire_business_integrations(
    org: str = "acme",
    integrations: Optional[Dict[str, Any]] = None,
    *,
    dry_run: bool = False,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Persist business integration wiring policy (ZeroAuthy OIDC, Strata S3, AitherMail SMTP, cross-app links)."""
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    opts = integrations if isinstance(integrations, dict) else {}
    normalized = {
        "enable_oidc": bool(opts.get("enable_oidc", True)),
        "enable_strata_s3": bool(opts.get("enable_strata_s3", True)),
        "enable_aithermail": bool(opts.get("enable_aithermail", True)),
        "enable_cross_links": bool(opts.get("enable_cross_links", True)),
        "oidc_issuer": _clean_url(opts.get("oidc_issuer")) or OCCUPYSAAS_APPS["zeroauthy"]["default_url"],
        "strata_s3_url": _clean_url(opts.get("strata_s3_url")) or DEFAULT_STRATA_S3_URL,
        "smtp_addr": _clean_text(opts.get("smtp_addr") or DEFAULT_AITHERMAIL_SMTP, 120),
        "postgres_host": _clean_text(opts.get("postgres_host") or DEFAULT_POSTGRES_HOST, 120),
    }
    cfg_p = _suite_cfg_path(home_dir)
    existing = _read_json(cfg_p)
    merged = {
        **existing,
        "schema": 1,
        "org": org_slug,
        "integrations": normalized,
        "updated_at": _now_iso(),
    }
    if not dry_run:
        _write_json(cfg_p, merged, mode=0o644)
        _audit("occupysaas.integrations.wired", target=org_slug, fields={
            "oidc": normalized["enable_oidc"],
            "s3": normalized["enable_strata_s3"],
            "smtp": normalized["enable_aithermail"],
            "cross_links": normalized["enable_cross_links"],
        }, home_dir=home_dir)
    return {
        "ok": True,
        "org": org_slug,
        "dry_run": bool(dry_run),
        "config_path": str(cfg_p),
        "integrations": normalized,
    }


def deploy_suite(
    *,
    org: str = "acme",
    bundle: str = "full-suite",
    apps: Optional[Iterable[str]] = None,
    engine: str = "auto",
    integrations: Optional[Dict[str, Any]] = None,
    comet_url: str = "",
    start_services: bool = False,
    dry_run: bool = True,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Plan or deploy the OccupySaaS Business Suite via AitherZero, awrun, AitherComet, or Podman Quadlets."""
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    eng = str(engine or "auto").strip().lower()
    if eng not in DEPLOY_ENGINES:
        return {"ok": False, "error": f"invalid engine (expected {', '.join(DEPLOY_ENGINES)})"}
    bundle_norm = str(bundle or "full-suite").strip().lower()
    selected = _resolve_selected_apps(bundle_norm, apps)
    wire_res = wire_business_integrations(org_slug, integrations, dry_run=dry_run, home=home_dir)
    integ = wire_res["integrations"]

    base_dir = _enterprise_root(home_dir) / org_slug
    quadlet_dir = home_dir / ".config" / "containers" / "systemd"
    psd1_path = base_dir / "occupysaas-suite.psd1"
    psd1_text = _render_aitherzero_psd1(org_slug, bundle_norm, selected, integ)

    staged_files: List[Dict[str, Any]] = []
    staged_quadlets: List[Dict[str, Any]] = []
    comet_specs: List[Dict[str, Any]] = []
    sql_lines = [f"-- OccupySaaS WorkOS PostgreSQL init for org '{org_slug}'"]

    for app_id in selected:
        env_text, q_text, c_spec = _render_quadlet_and_env(app_id, org_slug, base_dir, integ, selected)
        env_p = base_dir / f"{app_id}.env"
        q_p = quadlet_dir / f"{OCCUPYSAAS_APPS[app_id]['unit_name']}.container"
        comet_specs.append({**c_spec, "dry_run": bool(dry_run)})

        if app_id != "zeroauthy":
            db_r = f"{org_slug.replace('-', '_')}_{app_id}"
            sql_lines.append(f"CREATE ROLE {db_r} LOGIN;")
            sql_lines.append(f"CREATE DATABASE {db_r} OWNER {db_r};")

        if dry_run:
            staged_files.append({"path": str(env_p), "app": app_id, "status": "planned", "mode": "0600"})
            staged_quadlets.append({"path": str(q_p), "unit": f"{OCCUPYSAAS_APPS[app_id]['unit_name']}.service", "app": app_id, "status": "planned"})
        else:
            if not env_p.is_file():
                _write_secret(env_p, env_text)
                staged_files.append({"path": str(env_p), "app": app_id, "status": "created", "mode": "0600"})
            else:
                staged_files.append({"path": str(env_p), "app": app_id, "status": "exists", "mode": "0600"})
            quadlet_dir.mkdir(parents=True, exist_ok=True)
            q_p.write_text(q_text, encoding="utf-8")
            os.chmod(q_p, 0o644)
            staged_quadlets.append({"path": str(q_p), "unit": f"{OCCUPYSAAS_APPS[app_id]['unit_name']}.service", "app": app_id, "status": "written"})

    sql_p = base_dir / "postgres-init-suite.sql"
    if not dry_run:
        if not sql_p.is_file():
            _write_secret(sql_p, "\n".join(sql_lines) + "\n")
        base_dir.mkdir(parents=True, exist_ok=True)
        psd1_path.write_text(psd1_text, encoding="utf-8")
        os.chmod(psd1_path, 0o644)
    staged_files.append({"path": str(sql_p), "app": "postgres", "status": "planned" if dry_run else "staged", "mode": "0600"})
    staged_files.append({"path": str(psd1_path), "app": "aitherzero", "status": "planned" if dry_run else "written", "mode": "0644"})

    # Resolve execution engine honestly
    az_script, _az_pb = _find_aitherzero_script(home_dir)
    pwsh_bin = _find_pwsh_bin()
    awrun_bin = _find_awrun_bin()
    comet_probe = _probe_comet_urls(home_dir)
    eff_comet = _clean_url(comet_url) or (comet_probe["url"] if comet_probe["reachable"] else "")

    engine_used = eng
    if eng == "auto":
        if eff_comet:
            engine_used = "aithercomet"
        elif pwsh_bin and az_script:
            engine_used = "aitherzero"
        else:
            engine_used = "quadlet"

    engine_output: Dict[str, Any] = {}
    awrun_job_id = ""
    comet_ids: List[str] = []
    started_units: List[str] = []
    ok = True
    status = "planned" if dry_run else "staged"

    if engine_used == "aitherzero":
        if pwsh_bin and az_script:
            argv = [
                pwsh_bin, "-NoProfile", "-NonInteractive", "-File", str(az_script),
                "-Org", org_slug, "-Bundle", bundle_norm, "-Apps", ",".join(selected),
                "-ConfigDir", str(base_dir), "-Target", "quadlet", "-JsonOutput",
            ]
            if dry_run:
                argv.append("-DryRun")
            if start_services and not dry_run:
                argv.append("-StartServices")
            try:
                proc = subprocess.run(argv, capture_output=True, text=True, timeout=45, check=False)
                parsed = None
                if proc.stdout.strip():
                    try:
                        parsed = json.loads(proc.stdout)
                    except ValueError:
                        parsed = {"stdout": proc.stdout[-1200:]}
                engine_output = {
                    "returncode": proc.returncode,
                    "script": str(az_script),
                    "result": parsed,
                    "stderr": (proc.stderr or "")[-600:],
                }
                ok = proc.returncode == 0
                status = ("planned" if dry_run else "deployed") if ok else "failed"
            except Exception as exc:
                ok = False
                status = "failed"
                engine_output = {"error": str(exc)[:200]}
        else:
            ok = False
            status = "engine_unavailable"
            engine_output = {
                "error": "pwsh or 3069_Deploy-OccupySaaSSuite.ps1 not found on host",
                "pwsh": pwsh_bin,
                "script": str(az_script) if az_script else None,
            }

    elif engine_used == "awrun":
        if not awrun_bin:
            ok = False
            status = "engine_unavailable"
            engine_output = {"error": "awrun CLI not installed on host"}
        else:
            az_args = [
                "-Org", org_slug, "-Bundle", bundle_norm, "-Apps", ",".join(selected),
                "-ConfigDir", str(base_dir), "-Target", "quadlet", "-JsonOutput",
            ]
            if dry_run:
                az_args.append("-DryRun")
            if start_services and not dry_run:
                az_args.append("-StartServices")
            spec_payload = {
                "playbook": "30-deploy/3069_Deploy-OccupySaaSSuite.ps1",
                "repo_dir": str(az_script.parents[3]) if az_script else "",
                "args": az_args,
                "dry_run": bool(dry_run),
            }
            argv = [
                awrun_bin, "submit", "--json", "--kind", "aitherzero",
                "--name", f"occupysaas-{org_slug}-{bundle_norm}",
                "--spec-json", json.dumps(spec_payload),
            ]
            if dry_run:
                # Dry-run previews the exact awrun submission without cluttering the live queue
                engine_output = {
                    "dry_run": True,
                    "awrun_bin": awrun_bin,
                    "command": argv,
                    "spec": spec_payload,
                }
                status = "planned"
            else:
                try:
                    proc = subprocess.run(argv, capture_output=True, text=True, timeout=15, check=False)
                    parsed = None
                    if proc.stdout.strip():
                        try:
                            parsed = json.loads(proc.stdout)
                        except ValueError:
                            parsed = {"stdout": proc.stdout[-800:]}
                    if isinstance(parsed, dict):
                        awrun_job_id = str(parsed.get("id") or parsed.get("run_id") or "")
                    engine_output = {
                        "returncode": proc.returncode,
                        "job": parsed,
                        "stderr": (proc.stderr or "")[-600:],
                    }
                    ok = proc.returncode == 0
                    status = "queued" if ok else "failed"
                except Exception as exc:
                    ok = False
                    status = "failed"
                    engine_output = {"error": str(exc)[:200]}

    elif engine_used == "aithercomet":
        if not eff_comet:
            ok = False
            status = "comet_offline"
            engine_output = {
                "error": "AitherComet unreachable on local or AitherMesh endpoints",
                "comet_probe": comet_probe,
                "planned_specs": comet_specs,
            }
        elif dry_run:
            engine_output = {"dry_run": True, "comet_url": eff_comet, "planned_specs": comet_specs}
            status = "planned"
        else:
            dispatches = []
            all_ok = True
            for c_spec in comet_specs:
                r = _http("POST", f"{eff_comet}/deploy", payload=c_spec, timeout=12.0)
                item_ok = r["status"] in (200, 201, 202)
                if not item_ok:
                    all_ok = False
                if isinstance(r["body"], dict) and r["body"].get("deployment_id"):
                    comet_ids.append(str(r["body"]["deployment_id"]))
                dispatches.append({
                    "service_name": c_spec["service_name"],
                    "ok": item_ok,
                    "http_status": r["status"],
                    "response": r["body"],
                    "error": r["error"],
                })
            engine_output = {"comet_url": eff_comet, "dispatches": dispatches}
            ok = all_ok
            status = "deployed" if all_ok else "partial_failure"

    else:
        # Local rootless Podman Quadlet engine
        if not dry_run and home_dir == Path.home() and shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=10, check=False)
            if start_services:
                for q in staged_quadlets:
                    subprocess.run(["systemctl", "--user", "start", "--no-block", q["unit"]], capture_output=True, timeout=10, check=False)
                    started_units.append(q["unit"])
        status = "planned" if dry_run else ("started" if started_units else "staged")
        engine_output = {
            "quadlet_dir": str(quadlet_dir),
            "started_units": started_units,
        }

    run_id = _new_id("dep")
    summary = f"{engine_used} ({'dry-run' if dry_run else status}) for org '{org_slug}' — {len(selected)} app(s): {', '.join(selected)}"
    now = _now_iso()
    try:
        with _DB_LOCK:
            conn = _connect(home_dir)
            try:
                conn.execute(
                    """INSERT INTO deploy_runs
                       (id, org, bundle, engine, engine_used, apps_json, dry_run, status,
                        awrun_job_id, comet_deployment_ids_json, summary, details_json, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        run_id, org_slug, bundle_norm, eng, engine_used, json.dumps(selected),
                        1 if dry_run else 0, status, awrun_job_id, json.dumps(comet_ids),
                        summary, json.dumps({"staged_quadlets": len(staged_quadlets), "started_units": started_units}), now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
    except Exception:
        pass

    _audit(
        "occupysaas.suite.deploy",
        target=f"{org_slug}:{bundle_norm}",
        outcome="allow" if ok else "deny",
        fields={"engine": engine_used, "dry_run": bool(dry_run), "apps": selected, "status": status},
        home_dir=home_dir,
    )

    return {
        "ok": ok,
        "deploy_id": run_id,
        "org": org_slug,
        "bundle": bundle_norm,
        "apps": selected,
        "engine_requested": eng,
        "engine_used": engine_used,
        "dry_run": bool(dry_run),
        "status": status,
        "summary": summary,
        "awrun_job_id": awrun_job_id,
        "comet_deployment_ids": comet_ids,
        "started_units": started_units,
        "psd1_path": str(psd1_path),
        "psd1_preview": psd1_text,
        "staged_files": staged_files,
        "staged_quadlets": staged_quadlets,
        "integrations": integ,
        "engine_output": engine_output,
        "created_at": now,
    }


deploy_occupysaas_suite = deploy_suite


def list_deploy_jobs(limit: int = 25, home: Optional[Any] = None) -> Dict[str, Any]:
    """Return local deploy run ledger merged with live awrun queue items."""
    home_dir = _home(home)
    lim = max(1, min(int(limit or 25), 100))
    runs: List[Dict[str, Any]] = []
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            rows = conn.execute("SELECT * FROM deploy_runs ORDER BY created_at DESC LIMIT ?", (lim,)).fetchall()
            for r in rows:
                d = dict(r)
                d["dry_run"] = bool(d.get("dry_run"))
                d["apps"] = json.loads(d.pop("apps_json", "[]") or "[]")
                d["comet_deployment_ids"] = json.loads(d.pop("comet_deployment_ids_json", "[]") or "[]")
                d["details"] = json.loads(d.pop("details_json", "{}") or "{}")
                runs.append(d)
        finally:
            conn.close()
    awrun_q = _probe_awrun_queue()
    return {
        "ok": True,
        "runs": runs,
        "count": len(runs),
        "awrun_queue": awrun_q,
    }


def control_suite_app(app_id: str, action: str, home: Optional[Any] = None) -> Dict[str, Any]:
    """Start, stop, restart, or inspect a staged OccupySaaS systemd user unit."""
    home_dir = _home(home)
    aid = str(app_id or "").strip().lower()
    act = str(action or "status").strip().lower()
    if aid not in OCCUPYSAAS_APPS:
        return {"ok": False, "error": f"unknown app: {aid}"}
    if act not in ("start", "stop", "restart", "status"):
        return {"ok": False, "error": f"unsupported action: {act}"}
    unit = f"{OCCUPYSAAS_APPS[aid]['unit_name']}.service"
    if act == "status":
        return {"ok": True, "app": aid, "unit": unit, "state": _systemd_unit_state(OCCUPYSAAS_APPS[aid]["unit_name"])}
    if not shutil.which("systemctl"):
        return {"ok": False, "app": aid, "unit": unit, "error": "systemctl unavailable"}
    cmd = ["systemctl", "--user", act, "--no-block", unit]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=10, check=False)
    _audit(f"occupysaas.app.{act}", target=unit, outcome="allow" if r.returncode == 0 else "deny", home_dir=home_dir)
    return {
        "ok": r.returncode == 0,
        "app": aid,
        "unit": unit,
        "action": act,
        "state": _systemd_unit_state(OCCUPYSAAS_APPS[aid]["unit_name"]),
        "stderr": (r.stderr or "").strip()[:240],
    }


def get_suite_beadspace_items(home: Optional[Any] = None) -> Dict[str, Any]:
    """Return Gidora issues, SignXLine envelopes, Sophidora pages & Servidora incidents for BeadSpace."""
    home_dir = _home(home)
    return {
        "ok": True,
        "gidora_issues": gidora_list_issues(home=home_dir).get("issues", [])[:25],
        "signxline_envelopes": signxline_list_envelopes(home=home_dir).get("envelopes", [])[:25],
        "sophidora_pages": sophidora_list_pages(home=home_dir).get("pages", [])[:25],
        "servidora_incidents": servidora_list_incidents(home=home_dir).get("incidents", [])[:25],
    }
