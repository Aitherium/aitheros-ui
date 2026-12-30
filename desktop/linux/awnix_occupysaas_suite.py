#!/usr/bin/env python3
"""awnix_occupysaas_suite — Full 10-Headed Occupy Hydra Business Suite & Multi-Engine Deployer.

Stdlib-only. Shared by the UprizeOS (:47940) loopback bridge so UprizeOS ("AitherIdentity")
unifies all 10 clean-room Apache-2.0 Occupy Hydra enterprise applications with live
Aitherium infrastructure (`awrun`, `AitherComet`, `AitherZero`, `AitherIdentity`,
`AitherSecrets`, `AitherStrata`, `AitherMail`, `AitherNexus`, and `awdit`):

  1. ZeroAuthy   (Auth0 / Okta drop-in OIDC/SAML/MFA IdP)      — :8443
  2. SalesCompel (Salesforce CRM drop-in)                       — :8080
  3. Gidora      (Jira Cloud REST API issue tracker)            — :8084
  4. SignXLine   (DocuSign eSignature REST API v2.1)            — :8444
  5. Sophidora   (Confluence-compatible team wiki)              — :8086
  6. Servidora   (ServiceNow Table API IT service desk)         — :8088
  7. SereneHR    (BambooHR People Ops & ADA medical vault)      — :8089
  8. Whisperwell (Zulip /api/v1/* team & agent messaging)       — :8091
  9. Greetwell   (Intercom / Fin support & $0.00 local AI)      — :8093
 10. DataWell    (Datadog metrics, SLO monitors & .anb receipts)— :8095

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
    "serenehr": {
        "id": "serenehr",
        "name": "SereneHR",
        "replaces": "BambooHR",
        "category": "HR & People Ops",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/serenehr",
        "image": "ghcr.io/occupysaas/serenehr:dev",
        "release": "main",
        "scheme": "http",
        "host_port": 8089,
        "container_port": 8080,
        "default_url": "http://127.0.0.1:8089",
        "health_path": "/healthz",
        "unit_name": "aither-serenehr",
        "accent": "#EC4899",
        "summary": "BambooHR-compatible employee directory, PTO, reviews, onboarding & segregated ADA medical vault",
        "integrations": ["zeroauthy-oidc", "signxline-offers", "servidora-onboarding", "whisperwell-rooms", "awdit"],
    },
    "whisperwell": {
        "id": "whisperwell",
        "name": "Whisperwell",
        "replaces": "Slack / Zulip",
        "category": "Team Messaging",
        "license": "Apache-2.0",
        "repo": "https://github.com/Aitherium/whisperwell-mobile",
        "image": "ghcr.io/aitherium/aither-relay-zulip:latest",
        "release": "v1.0.0",
        "scheme": "http",
        "host_port": 8091,
        "container_port": 8091,
        "default_url": "http://127.0.0.1:8091",
        "health_path": "/healthz",
        "unit_name": "aither-whisperwell",
        "accent": "#38BDF8",
        "summary": "Zulip /api/v1/* team & agent rooms over hosted AitherRelay + AitherMesh wire",
        "integrations": ["zeroauthy-oidc", "aither-relay", "hydra-ops-brief", "awdit"],
    },
    "greetwell": {
        "id": "greetwell",
        "name": "Greetwell",
        "replaces": "Intercom / Fin",
        "category": "Customer Support",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/greetwell",
        "image": "ghcr.io/occupysaas/greetwell:dev",
        "release": "main",
        "scheme": "http",
        "host_port": 8093,
        "container_port": 8080,
        "default_url": "http://127.0.0.1:8093",
        "health_path": "/healthz",
        "unit_name": "aither-greetwell",
        "accent": "#14B8A6",
        "summary": "Intercom-compatible shared inbox, website chat widget, help center & $0.00/resolution local AI (SalesCompel + Gidora + Sophidora linked)",
        "integrations": ["zeroauthy-oidc", "salescompel-context", "gidora-escalation", "sophidora-kb", "datawell-receipts", "awdit"],
    },
    "datawell": {
        "id": "datawell",
        "name": "DataWell",
        "replaces": "Datadog",
        "category": "Observability & Data",
        "license": "Apache-2.0",
        "repo": "https://github.com/occupysaas/datawell",
        "image": "ghcr.io/occupysaas/datawell:dev",
        "release": "main",
        "scheme": "http",
        "host_port": 8095,
        "container_port": 8080,
        "default_url": "http://127.0.0.1:8095",
        "health_path": "/healthz",
        "unit_name": "aither-datawell",
        "accent": "#8B5CF6",
        "summary": "Datadog-compatible metrics, logs, OTLP traces, SLO monitors & Chronicle .anb replay receipts across all 10 Hydra heads",
        "integrations": ["zeroauthy-oidc", "chronicle-anb", "hydra-ops-brief", "awlert", "awdit"],
    },
}

OCCUPYSAAS_APP_ORDER: Tuple[str, ...] = (
    "zeroauthy",
    "salescompel",
    "gidora",
    "signxline",
    "sophidora",
    "servidora",
    "serenehr",
    "whisperwell",
    "greetwell",
    "datawell",
)

OCCUPYSAAS_BUNDLES: Dict[str, Dict[str, Any]] = {
    "occupy-hydra-10": {
        "id": "occupy-hydra-10",
        "name": "Full 10-Headed Occupy Hydra Suite (All 10)",
        "description": "Complete 10-head sovereign enterprise suite: ZeroAuthy, SalesCompel, Gidora, SignXLine, Sophidora, Servidora, SereneHR, Whisperwell, Greetwell & DataWell",
        "apps": list(OCCUPYSAAS_APP_ORDER),
    },
    "occupy-hydra-8": {
        "id": "occupy-hydra-8",
        "name": "Occupy Hydra Core 8",
        "description": "8-head enterprise suite: ZeroAuthy, SalesCompel, Gidora, SignXLine, Sophidora, Servidora, SereneHR & Whisperwell",
        "apps": ["zeroauthy", "salescompel", "gidora", "signxline", "sophidora", "servidora", "serenehr", "whisperwell"],
    },
    "full-suite": {
        "id": "full-suite",
        "name": "Full Occupy Hydra Business Suite (All 10)",
        "description": "Complete sovereign enterprise suite: Identity, CRM, Jira Issues, DocuSign eSign, Confluence Wiki, ServiceNow ITSM, BambooHR People Ops, Whisperwell Rooms, Greetwell Support & DataWell Observability",
        "apps": list(OCCUPYSAAS_APP_ORDER),
    },
    "people-comms": {
        "id": "people-comms",
        "name": "People Ops & Team Comms Stack",
        "description": "ZeroAuthy SSO + SereneHR Directory/PTO + Whisperwell Zulip Rooms + SignXLine Offer Letters",
        "apps": ["zeroauthy", "serenehr", "whisperwell", "signxline"],
    },
    "identity-core": {
        "id": "identity-core",
        "name": "Identity Core",
        "description": "ZeroAuthy OpenID Certified OIDC/SAML/MFA foundation for AitherIdentity",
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
SERENEHR_PTO_STATUSES = ("pending", "approved", "rejected", "cancelled")
GREETWELL_CHANNELS = ("widget", "email", "help_center", "in_app", "api")
GREETWELL_PRIORITIES = ("urgent", "high", "normal", "low")
DATAWELL_SEVERITIES = ("critical", "error", "warning", "info")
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


_AUDIT_SUPPRESS = threading.local()


def _audit(event: str, *, target: str = "", outcome: str = "allow", fields: Optional[Dict[str, Any]] = None, home_dir: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Best-effort tamper-evident audit append via sibling awnix_workos_bridge."""
    if getattr(_AUDIT_SUPPRESS, "depth", 0) > 0:
        return None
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

CREATE TABLE IF NOT EXISTS serenehr_employees (
    id TEXT PRIMARY KEY,
    emp_number TEXT NOT NULL UNIQUE,
    org TEXT NOT NULL DEFAULT 'acme',
    name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    department TEXT NOT NULL DEFAULT 'Engineering',
    status TEXT NOT NULL DEFAULT 'active',
    start_date TEXT NOT NULL DEFAULT '',
    manager TEXT NOT NULL DEFAULT '',
    ada_vault_isolated INTEGER NOT NULL DEFAULT 1,
    onboarding_status TEXT NOT NULL DEFAULT 'in_progress',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_serenehr_emp_org ON serenehr_employees(org);

CREATE TABLE IF NOT EXISTS serenehr_pto (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    employee_id TEXT NOT NULL,
    employee_name TEXT NOT NULL DEFAULT '',
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    days REAL NOT NULL DEFAULT 1.0,
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    approved_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_serenehr_pto_org ON serenehr_pto(org);

CREATE TABLE IF NOT EXISTS serenehr_onboarding (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    employee_id TEXT NOT NULL,
    employee_name TEXT NOT NULL DEFAULT '',
    task_title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'people',
    status TEXT NOT NULL DEFAULT 'pending',
    linked_app TEXT NOT NULL DEFAULT '',
    linked_ref TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_serenehr_onb_org ON serenehr_onboarding(org);

CREATE TABLE IF NOT EXISTS whisperwell_streams (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    is_private INTEGER NOT NULL DEFAULT 0,
    member_count INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(org, name)
);
CREATE INDEX IF NOT EXISTS idx_ww_streams_org ON whisperwell_streams(org);

CREATE TABLE IF NOT EXISTS whisperwell_messages (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    stream TEXT NOT NULL,
    topic TEXT NOT NULL DEFAULT 'general',
    sender TEXT NOT NULL DEFAULT 'operator',
    content TEXT NOT NULL,
    relay_forwarded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ww_msgs_org_stream ON whisperwell_messages(org, stream, created_at DESC);

CREATE TABLE IF NOT EXISTS greetwell_conversations (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    customer_name TEXT NOT NULL,
    customer_email TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'widget',
    priority TEXT NOT NULL DEFAULT 'normal',
    status TEXT NOT NULL DEFAULT 'open',
    ai_resolved INTEGER NOT NULL DEFAULT 0,
    resolution_cost_usd REAL NOT NULL DEFAULT 0.0,
    linked_gidora_key TEXT NOT NULL DEFAULT '',
    linked_deal_id TEXT NOT NULL DEFAULT '',
    linked_kb_page_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gw_conv_org ON greetwell_conversations(org, updated_at DESC);

CREATE TABLE IF NOT EXISTS greetwell_messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    body TEXT NOT NULL,
    is_ai INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gw_msg_conv ON greetwell_messages(conversation_id, created_at ASC);

CREATE TABLE IF NOT EXISTS datawell_monitors (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    name TEXT NOT NULL,
    query TEXT NOT NULL,
    threshold REAL NOT NULL DEFAULT 95.0,
    severity TEXT NOT NULL DEFAULT 'warning',
    target_head TEXT NOT NULL DEFAULT 'all',
    status TEXT NOT NULL DEFAULT 'ok',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dw_mon_org ON datawell_monitors(org);

CREATE TABLE IF NOT EXISTS datawell_events (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    source_head TEXT NOT NULL DEFAULT 'all',
    metric_or_event TEXT NOT NULL,
    value_text TEXT NOT NULL DEFAULT '',
    severity TEXT NOT NULL DEFAULT 'info',
    receipt_id TEXT NOT NULL DEFAULT '',
    anb_digest TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dw_ev_org ON datawell_events(org, created_at DESC);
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

    # 1. Enrolled AitherIdentity / FAIRIES server config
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

    counts = {
        "gidora_issues": 0,
        "signxline_envelopes": 0,
        "sophidora_pages": 0,
        "servidora_incidents": 0,
        "serenehr_employees": 0,
        "serenehr_pto": 0,
        "whisperwell_streams": 0,
        "whisperwell_messages": 0,
        "greetwell_conversations": 0,
        "datawell_monitors": 0,
        "datawell_events": 0,
        "deploy_runs": 0,
    }
    try:
        with _DB_LOCK:
            conn = _connect(home_dir)
            try:
                counts["gidora_issues"] = int(conn.execute("SELECT COUNT(*) FROM gidora_issues").fetchone()[0])
                counts["signxline_envelopes"] = int(conn.execute("SELECT COUNT(*) FROM signxline_envelopes").fetchone()[0])
                counts["sophidora_pages"] = int(conn.execute("SELECT COUNT(*) FROM sophidora_pages").fetchone()[0])
                counts["servidora_incidents"] = int(conn.execute("SELECT COUNT(*) FROM servidora_incidents").fetchone()[0])
                counts["serenehr_employees"] = int(conn.execute("SELECT COUNT(*) FROM serenehr_employees WHERE org = ?", (org_slug,)).fetchone()[0])
                counts["serenehr_pto"] = int(conn.execute("SELECT COUNT(*) FROM serenehr_pto WHERE org = ?", (org_slug,)).fetchone()[0])
                counts["whisperwell_streams"] = int(conn.execute("SELECT COUNT(*) FROM whisperwell_streams WHERE org = ?", (org_slug,)).fetchone()[0])
                counts["whisperwell_messages"] = int(conn.execute("SELECT COUNT(*) FROM whisperwell_messages WHERE org = ?", (org_slug,)).fetchone()[0])
                counts["greetwell_conversations"] = int(conn.execute("SELECT COUNT(*) FROM greetwell_conversations WHERE org = ?", (org_slug,)).fetchone()[0])
                counts["datawell_monitors"] = int(conn.execute("SELECT COUNT(*) FROM datawell_monitors WHERE org = ?", (org_slug,)).fetchone()[0])
                counts["datawell_events"] = int(conn.execute("SELECT COUNT(*) FROM datawell_events WHERE org = ?", (org_slug,)).fetchone()[0])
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
            "wired_apps": ["salescompel", "gidora", "sophidora", "servidora", "serenehr", "whisperwell", "greetwell", "datawell"],
        },
        "strata_s3": {
            "enabled": bool(integrations.get("enable_strata_s3", True)),
            "url": str(integrations.get("strata_s3_url") or DEFAULT_STRATA_S3_URL),
            "live": bool(strata_up),
            "wired_apps": ["gidora", "sophidora", "signxline", "serenehr", "datawell"],
        },
        "aithermail_smtp": {
            "enabled": bool(integrations.get("enable_aithermail", True)),
            "addr": str(integrations.get("smtp_addr") or DEFAULT_AITHERMAIL_SMTP),
            "live": bool(smtp_up),
            "wired_apps": ["salescompel", "gidora", "signxline", "sophidora", "servidora", "serenehr", "greetwell"],
        },
        "company_brain_nexus": {
            "enabled": True,
            "url": _clean_url(os.environ.get("AITHER_NEXUS_URL")) or DEFAULT_NEXUS_URL,
            "live": bool(nexus_up),
            "wired_apps": ["salescompel", "gidora", "signxline", "sophidora", "servidora", "serenehr", "whisperwell", "greetwell", "datawell"],
        },
        "cross_app_workflows": {
            "enabled": bool(integrations.get("enable_cross_links", True)),
            "links": [
                {"id": "crm_to_esign", "from": "salescompel", "to": "signxline", "label": "Deal -> Contract eSignature + awdit Seal"},
                {"id": "itsm_to_jira", "from": "servidora", "to": "gidora", "label": "Incident -> Engineering Issue Escalation"},
                {"id": "wiki_to_itsm", "from": "sophidora", "to": "servidora", "label": "Team Wiki Runbook -> Service Desk KB"},
                {"id": "oidc_to_suite", "from": "zeroauthy", "to": "all", "label": "ZeroAuthy / AitherIdentity SSO -> All 10 Hydra Heads"},
                {"id": "hr_to_onboard", "from": "serenehr", "to": "servidora", "label": "Hire -> SignXLine Offer + Servidora Provisioning + Whisperwell"},
                {"id": "hydra_to_chat", "from": "whisperwell", "to": "all", "label": "Whisperwell Zulip Rooms -> Hydra Ops Morning Brief & Alerts"},
                {"id": "support_to_jira_data", "from": "greetwell", "to": "gidora", "label": "Greetwell $0.00 AI Support -> Gidora Bug Escalation + DataWell .anb Receipt"},
                {"id": "obs_to_hydra", "from": "datawell", "to": "all", "label": "DataWell SLO Monitors & Chronicle .anb Receipts -> All 10 Hydra Heads"},
            ],
        },
    }

    return {
        "ok": True,
        "org": org_slug,
        "suite_version": "2.1.0",
        "apps": apps,
        "bundles": [
            OCCUPYSAAS_BUNDLES[k]
            for k in ("occupy-hydra-10", "occupy-hydra-8", "full-suite", "people-comms", "revenue-ops", "engineering-ops", "it-ops", "identity-core")
        ],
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


# ── SereneHR (BambooHR-Compatible People Ops & Segregated ADA Medical Vault) ──

def _calc_pto_days(start_date: str, end_date: str) -> float:
    try:
        from datetime import date as _date
        d1 = _date.fromisoformat(str(start_date).strip()[:10])
        d2 = _date.fromisoformat(str(end_date).strip()[:10])
        delta = (d2 - d1).days + 1
        return float(max(1, min(delta, 90)))
    except Exception:
        return 1.0


def list_serenehr_employees(
    org: str = "acme",
    *,
    department: str = "",
    status: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    dept = _clean_text(department, 80)
    st = _clean_text(status, 32).lower()
    url = _resolve_app_url("serenehr", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            clauses = ["org = ?"]
            params: List[Any] = [org_slug]
            if dept:
                clauses.append("LOWER(department) = LOWER(?)")
                params.append(dept)
            if st:
                clauses.append("LOWER(status) = ?")
                params.append(st)
            sql = f"SELECT * FROM serenehr_employees WHERE {' AND '.join(clauses)} ORDER BY emp_number ASC"
            rows = conn.execute(sql, tuple(params)).fetchall()
        finally:
            conn.close()
    emps = []
    for r in rows:
        d = dict(r)
        d["ada_vault_isolated"] = bool(d.get("ada_vault_isolated", 1))
        emps.append(d)
    return {
        "ok": True,
        "org": org_slug,
        "mode": "local-sovereign-ledger",
        "url": url,
        "ada_vault_policy": "segregated-plane2-encrypted",
        "employees": emps,
        "count": len(emps),
    }


def create_serenehr_employee(
    org: str = "acme",
    name: str = "",
    email: str = "",
    role: str = "",
    department: str = "Engineering",
    start_date: str = "",
    ada_vault_isolated: bool = True,
    *,
    manager: str = "",
    status: str = "active",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    clean_name = _clean_text(name, 140)
    if not clean_name:
        return {"ok": False, "error": "name is required"}
    clean_email = _clean_text(email, 160).lower()
    if clean_email and not _EMAIL_RE.match(clean_email):
        return {"ok": False, "error": "invalid email"}
    if not clean_email:
        slug_name = re.sub(r"[^a-z0-9]+", ".", clean_name.lower()).strip(".") or "employee"
        clean_email = f"{slug_name}@{org_slug}.example.com"
    clean_role = _clean_text(role or "Team Member", 120)
    clean_dept = _clean_text(department or "Engineering", 80)
    clean_start = _clean_text(start_date or time.strftime("%Y-%m-%d", time.gmtime()), 32)
    clean_mgr = _clean_text(manager, 120)
    clean_status = _clean_text(status or "active", 32).lower()
    if clean_status not in ("active", "onboarding", "on_leave", "offboarding", "terminated"):
        clean_status = "active"
    iso_flag = 1 if bool(ada_vault_isolated) else 0
    now = _now_iso()
    eid = _new_id("emp")

    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            cnt = int(conn.execute("SELECT COUNT(*) FROM serenehr_employees").fetchone()[0])
            emp_num = f"EMP-{1001 + cnt}"
            while conn.execute("SELECT 1 FROM serenehr_employees WHERE emp_number = ?", (emp_num,)).fetchone():
                cnt += 1
                emp_num = f"EMP-{1001 + cnt}"
            conn.execute(
                """INSERT INTO serenehr_employees
                   (id, emp_number, org, name, email, role, department, status, start_date, manager,
                    ada_vault_isolated, onboarding_status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (eid, emp_num, org_slug, clean_name, clean_email, clean_role, clean_dept, clean_status, clean_start, clean_mgr, iso_flag, "in_progress", now, now),
            )
            default_tasks = (
                ("SignXLine Offer Letter & NDA", "legal", "signxline"),
                ("ZeroAuthy Passkey & OIDC Enrollment", "identity", "zeroauthy"),
                ("Servidora Workstation Provisioning", "it", "servidora"),
                ("Whisperwell Team Rooms & Orientation", "comms", "whisperwell"),
            )
            for t_title, t_cat, t_app in default_tasks:
                conn.execute(
                    """INSERT INTO serenehr_onboarding
                       (id, org, employee_id, employee_name, task_title, category, status, linked_app, linked_ref, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (_new_id("onb"), org_slug, emp_num, clean_name, t_title, t_cat, "pending", t_app, "", now, now),
                )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM serenehr_employees WHERE id = ?", (eid,)).fetchone())
        finally:
            conn.close()
    row["ada_vault_isolated"] = bool(row.get("ada_vault_isolated", 1))
    _audit("serenehr.employee.created", target=row["emp_number"], fields={"org": org_slug, "department": clean_dept, "ada_vault_isolated": bool(iso_flag)}, home_dir=home_dir)
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "employee": row}


def list_serenehr_pto(
    org: str = "acme",
    *,
    status: str = "",
    employee_id: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    st = _clean_text(status, 32).lower()
    if st and st not in SERENEHR_PTO_STATUSES:
        return {"ok": False, "error": f"invalid status (expected {', '.join(SERENEHR_PTO_STATUSES)})", "requests": [], "count": 0}
    emp_f = _clean_text(employee_id, 80)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            clauses = ["org = ?"]
            params: List[Any] = [org_slug]
            if st:
                clauses.append("status = ?")
                params.append(st)
            if emp_f:
                clauses.append("employee_id = ?")
                params.append(emp_f)
            rows = conn.execute(
                f"SELECT * FROM serenehr_pto WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC",
                tuple(params),
            ).fetchall()
        finally:
            conn.close()
    reqs = [dict(r) for r in rows]
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "requests": reqs, "pto": reqs, "count": len(reqs)}


def create_serenehr_pto(
    org: str = "acme",
    employee_id: str = "",
    start_date: str = "",
    end_date: str = "",
    reason: str = "",
    status: str = "pending",
    *,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    emp_ref = _clean_text(employee_id, 80)
    if not emp_ref:
        return {"ok": False, "error": "employee_id is required"}
    s_date = _clean_text(start_date or time.strftime("%Y-%m-%d", time.gmtime()), 32)
    e_date = _clean_text(end_date or s_date, 32)
    clean_reason = _clean_text(reason or "Paid Time Off", 400)
    st = _clean_text(status or "pending", 32).lower()
    if st not in SERENEHR_PTO_STATUSES:
        st = "pending"
    days = _calc_pto_days(s_date, e_date)
    now = _now_iso()
    pid = _new_id("pto")
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            emp_row = conn.execute(
                "SELECT id, emp_number, name FROM serenehr_employees WHERE org = ? AND (id = ? OR emp_number = ?)",
                (org_slug, emp_ref, emp_ref),
            ).fetchone()
            emp_id_norm = str(emp_row["emp_number"]) if emp_row else emp_ref
            emp_name = str(emp_row["name"]) if emp_row else emp_ref
            conn.execute(
                """INSERT INTO serenehr_pto
                   (id, org, employee_id, employee_name, start_date, end_date, days, reason, status, approved_by, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (pid, org_slug, emp_id_norm, emp_name, s_date, e_date, days, clean_reason, st, "auto" if st == "approved" else "", now, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM serenehr_pto WHERE id = ?", (pid,)).fetchone())
        finally:
            conn.close()
    _audit("serenehr.pto.created", target=pid, fields={"org": org_slug, "employee_id": emp_id_norm, "days": days, "status": st}, home_dir=home_dir)
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "request": row, "pto": row}


def update_serenehr_pto(
    org: str = "acme",
    pto_id: str = "",
    status: str = "",
    *,
    approved_by: str = "operator",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    pid = _clean_text(pto_id, 80)
    if not pid or not _ID_RE.match(pid):
        return {"ok": False, "error": "invalid pto_id"}
    st = _clean_text(status, 32).lower()
    if st not in SERENEHR_PTO_STATUSES:
        return {"ok": False, "error": f"invalid status (expected {', '.join(SERENEHR_PTO_STATUSES)})"}
    approver = _clean_text(approved_by or "operator", 80)
    now = _now_iso()
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            existing = conn.execute("SELECT * FROM serenehr_pto WHERE id = ?", (pid,)).fetchone()
            if not existing:
                return {"ok": False, "error": "pto_not_found"}
            conn.execute(
                "UPDATE serenehr_pto SET status = ?, approved_by = ?, updated_at = ? WHERE id = ?",
                (st, approver if st in ("approved", "rejected") else existing["approved_by"], now, pid),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM serenehr_pto WHERE id = ?", (pid,)).fetchone())
        finally:
            conn.close()
    _audit("serenehr.pto.updated", target=pid, fields={"org": org_slug, "status": st, "approved_by": approver}, home_dir=home_dir)
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "request": row, "pto": row}


def list_serenehr_onboarding(
    org: str = "acme",
    *,
    employee_id: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    emp_f = _clean_text(employee_id, 80)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            if emp_f:
                rows = conn.execute(
                    "SELECT * FROM serenehr_onboarding WHERE org = ? AND employee_id = ? ORDER BY created_at ASC",
                    (org_slug, emp_f),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM serenehr_onboarding WHERE org = ? ORDER BY created_at DESC",
                    (org_slug,),
                ).fetchall()
        finally:
            conn.close()
    tasks = [dict(r) for r in rows]
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "tasks": tasks, "onboarding": tasks, "count": len(tasks)}


# ── Whisperwell (Zulip /api/v1/* Team & Agent Rooms over AitherRelay) ────────

def _clean_stream_name(raw: Any) -> str:
    s = str(raw or "").strip().lstrip("#").lower()
    s = re.sub(r"[^a-z0-9._-]+", "-", s).strip("-")[:64]
    return s


def list_whisperwell_streams(org: str = "acme", *, home: Optional[Any] = None) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    url = _resolve_app_url("whisperwell", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            rows = conn.execute(
                "SELECT * FROM whisperwell_streams WHERE org = ? ORDER BY name ASC",
                (org_slug,),
            ).fetchall()
            streams = []
            for r in rows:
                d = dict(r)
                d["is_private"] = bool(d.get("is_private"))
                cnt_row = conn.execute(
                    "SELECT COUNT(*) FROM whisperwell_messages WHERE org = ? AND stream = ?",
                    (org_slug, d["name"]),
                ).fetchone()
                d["message_count"] = int(cnt_row[0]) if cnt_row else 0
                streams.append(d)
        finally:
            conn.close()
    return {
        "ok": True,
        "org": org_slug,
        "mode": "local-sovereign-ledger",
        "protocol": "zulip-api-v1",
        "url": url,
        "streams": streams,
        "count": len(streams),
    }


def create_whisperwell_stream(
    org: str = "acme",
    name: str = "",
    description: str = "",
    is_private: bool = False,
    *,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    sname = _clean_stream_name(name)
    if not sname:
        return {"ok": False, "error": "stream name is required"}
    desc = _clean_text(description, 400)
    priv = 1 if bool(is_private) else 0
    now = _now_iso()
    sid = _new_id("str")
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            existing = conn.execute(
                "SELECT * FROM whisperwell_streams WHERE org = ? AND name = ?",
                (org_slug, sname),
            ).fetchone()
            if existing:
                row = dict(existing)
                row["is_private"] = bool(row.get("is_private"))
                return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "already_exists": True, "stream": row}
            conn.execute(
                """INSERT INTO whisperwell_streams
                   (id, org, name, description, is_private, member_count, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (sid, org_slug, sname, desc, priv, 4, now, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM whisperwell_streams WHERE id = ?", (sid,)).fetchone())
        finally:
            conn.close()
    row["is_private"] = bool(row.get("is_private"))
    _audit("whisperwell.stream.created", target=f"#{sname}", fields={"org": org_slug, "is_private": bool(priv)}, home_dir=home_dir)
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "stream": row}


def list_whisperwell_messages(
    org: str = "acme",
    stream: str = "",
    *,
    limit: int = 50,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    sname = _clean_stream_name(stream) if stream else ""
    lim = max(1, min(int(limit or 50), 200))
    url = _resolve_app_url("whisperwell", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            if sname:
                rows = conn.execute(
                    "SELECT * FROM whisperwell_messages WHERE org = ? AND stream = ? ORDER BY created_at DESC LIMIT ?",
                    (org_slug, sname, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM whisperwell_messages WHERE org = ? ORDER BY created_at DESC LIMIT ?",
                    (org_slug, lim),
                ).fetchall()
        finally:
            conn.close()
    msgs = []
    for r in rows:
        d = dict(r)
        d["relay_forwarded"] = bool(d.get("relay_forwarded"))
        msgs.append(d)
    return {
        "ok": True,
        "org": org_slug,
        "stream": sname,
        "mode": "local-sovereign-ledger",
        "protocol": "zulip-api-v1",
        "url": url,
        "messages": msgs,
        "count": len(msgs),
    }


def post_whisperwell_message(
    org: str = "acme",
    stream: str = "",
    topic: str = "general",
    sender: str = "operator",
    content: str = "",
    *,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    sname = _clean_stream_name(stream or "ops-events")
    if not sname:
        return {"ok": False, "error": "stream is required"}
    clean_content = _clean_text(content, 4000)
    if not clean_content:
        return {"ok": False, "error": "content is required"}
    clean_topic = _clean_text(topic or "general", 120) or "general"
    clean_sender = _clean_text(sender or "operator", 80) or "operator"

    # Best-effort forward to live local AitherRelay Zulip-compat API; always persist honestly locally
    relay_forwarded = False
    url = _resolve_app_url("whisperwell", home_dir)
    probe = _http("GET", f"{url}/healthz", timeout=0.25)
    if probe["status"] in (200, 204):
        fwd = _http(
            "POST",
            f"{url}/api/v1/messages",
            payload={"type": "stream", "to": sname, "topic": clean_topic, "content": clean_content, "sender": clean_sender},
            timeout=0.6,
        )
        relay_forwarded = bool(fwd["status"] in (200, 201, 202))

    now = _now_iso()
    mid = _new_id("wmsg")
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(
                """INSERT OR IGNORE INTO whisperwell_streams
                   (id, org, name, description, is_private, member_count, created_at, updated_at)
                   VALUES (?,?,?,?,0,4,?,?)""",
                (_new_id("str"), org_slug, sname, f"Auto-created stream #{sname}", now, now),
            )
            conn.execute(
                """INSERT INTO whisperwell_messages
                   (id, org, stream, topic, sender, content, relay_forwarded, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (mid, org_slug, sname, clean_topic, clean_sender, clean_content, 1 if relay_forwarded else 0, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM whisperwell_messages WHERE id = ?", (mid,)).fetchone())
        finally:
            conn.close()
    row["relay_forwarded"] = bool(row.get("relay_forwarded"))
    _audit("whisperwell.message.posted", target=f"#{sname}/{clean_topic}", fields={"org": org_slug, "sender": clean_sender, "relay_forwarded": relay_forwarded}, home_dir=home_dir)
    return {
        "ok": True,
        "org": org_slug,
        "mode": "live-whisperwell" if relay_forwarded else "local-sovereign-ledger",
        "relay_forwarded": relay_forwarded,
        "message": row,
    }


# ── Greetwell (Intercom / Fin Drop-In Support & $0.00/Resolution Local AI) ───

def list_greetwell_conversations(
    org: str = "acme",
    *,
    status: str = "",
    channel: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    st = _clean_text(status, 32).lower()
    ch = _clean_text(channel, 32).lower()
    url = _resolve_app_url("greetwell", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            clauses = ["org = ?"]
            params: List[Any] = [org_slug]
            if st:
                clauses.append("LOWER(status) = ?")
                params.append(st)
            if ch:
                clauses.append("LOWER(channel) = ?")
                params.append(ch)
            rows = conn.execute(
                f"SELECT * FROM greetwell_conversations WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC",
                tuple(params),
            ).fetchall()
            convs: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["ai_resolved"] = bool(d.get("ai_resolved"))
                mrows = conn.execute(
                    "SELECT * FROM greetwell_messages WHERE conversation_id = ? ORDER BY created_at ASC",
                    (d["id"],),
                ).fetchall()
                d["messages"] = [{**dict(m), "is_ai": bool(m["is_ai"])} for m in mrows]
                convs.append(d)
        finally:
            conn.close()
    return {
        "ok": True,
        "org": org_slug,
        "mode": "local-sovereign-ledger",
        "url": url,
        "ai_cost_per_resolution_usd": 0.0,
        "conversations": convs,
        "count": len(convs),
    }


def create_greetwell_conversation(
    org: str = "acme",
    customer_name: str = "",
    customer_email: str = "",
    subject: str = "",
    channel: str = "widget",
    priority: str = "normal",
    message: str = "",
    *,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    cname = _clean_text(customer_name, 140)
    subj = _clean_text(subject, 240)
    if not cname or not subj:
        return {"ok": False, "error": "customer_name and subject are required"}
    cemail = _clean_text(customer_email, 160).lower()
    if cemail and not _EMAIL_RE.match(cemail):
        return {"ok": False, "error": "invalid customer_email"}
    if not cemail:
        slug_c = re.sub(r"[^a-z0-9]+", ".", cname.lower()).strip(".") or "customer"
        cemail = f"{slug_c}@customer.example.com"
    ch = _clean_text(channel or "widget", 32).lower()
    if ch not in GREETWELL_CHANNELS:
        ch = "widget"
    pr = _clean_text(priority or "normal", 32).lower()
    if pr not in GREETWELL_PRIORITIES:
        pr = "normal"
    init_msg = _clean_text(message or subj, 4000)

    cid = _new_id("gwc")
    now = _now_iso()
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(
                """INSERT INTO greetwell_conversations
                   (id, org, customer_name, customer_email, subject, channel, priority, status,
                    ai_resolved, resolution_cost_usd, linked_gidora_key, linked_deal_id, linked_kb_page_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,'open',0,0.0,'','','',?,?)""",
                (cid, org_slug, cname, cemail, subj, ch, pr, now, now),
            )
            conn.execute(
                """INSERT INTO greetwell_messages (id, conversation_id, sender, body, is_ai, created_at)
                   VALUES (?,?,?,?,0,?)""",
                (_new_id("gwm"), cid, cname, init_msg, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM greetwell_conversations WHERE id = ?", (cid,)).fetchone())
            mrows = conn.execute("SELECT * FROM greetwell_messages WHERE conversation_id = ? ORDER BY created_at ASC", (cid,)).fetchall()
        finally:
            conn.close()
    row["ai_resolved"] = bool(row.get("ai_resolved"))
    row["messages"] = [{**dict(m), "is_ai": bool(m["is_ai"])} for m in mrows]
    _audit("greetwell.conversation.created", target=cid, fields={"org": org_slug, "channel": ch, "priority": pr}, home_dir=home_dir)
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "conversation": row}


def reply_greetwell_conversation(
    org: str = "acme",
    conversation_id: str = "",
    sender: str = "operator",
    body: str = "",
    ai_resolved: bool = False,
    escalate_gidora: bool = False,
    *,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    cid = _clean_text(conversation_id, 80)
    if not cid or not _ID_RE.match(cid):
        return {"ok": False, "error": "invalid conversation_id"}
    clean_body = _clean_text(body, 4000)
    if not clean_body:
        return {"ok": False, "error": "body is required"}
    clean_sender = _clean_text(sender or ("@greetwell-agent (Local AI · $0.00)" if ai_resolved else "operator"), 120)

    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            existing = conn.execute("SELECT * FROM greetwell_conversations WHERE id = ?", (cid,)).fetchone()
            if not existing:
                return {"ok": False, "error": "conversation_not_found"}
            conv = dict(existing)
        finally:
            conn.close()

    gidora_issue: Optional[Dict[str, Any]] = None
    linked_key = str(conv.get("linked_gidora_key") or "")
    if escalate_gidora:
        prio_map = {"urgent": "critical", "high": "high", "normal": "medium", "low": "low"}
        g_res = gidora_create_issue(
            {
                "project": "SUP",
                "title": f"[Greetwell {cid}] {conv['subject']}",
                "description": f"Escalated from Greetwell customer {conv['customer_name']} ({conv['customer_email']}).\n\n{clean_body}",
                "issue_type": "bug",
                "priority": prio_map.get(str(conv.get("priority") or "normal"), "medium"),
                "assignee": "platform-team",
            },
            home=home_dir,
        )
        if g_res.get("ok") and isinstance(g_res.get("issue"), dict):
            gidora_issue = g_res["issue"]
            linked_key = str(gidora_issue.get("issue_key") or "")

    now = _now_iso()
    new_status = "escalated" if escalate_gidora else ("resolved" if ai_resolved else str(conv.get("status") or "open"))
    ai_flag = 1 if (ai_resolved or int(conv.get("ai_resolved") or 0)) else 0
    mid = _new_id("gwm")
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(
                """INSERT INTO greetwell_messages (id, conversation_id, sender, body, is_ai, created_at)
                   VALUES (?,?,?,?,?,?)""",
                (mid, cid, clean_sender, clean_body, 1 if ai_resolved else 0, now),
            )
            conn.execute(
                """UPDATE greetwell_conversations
                   SET status = ?, ai_resolved = ?, resolution_cost_usd = 0.0, linked_gidora_key = ?, updated_at = ?
                   WHERE id = ?""",
                (new_status, ai_flag, linked_key, now, cid),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM greetwell_conversations WHERE id = ?", (cid,)).fetchone())
            mrows = conn.execute("SELECT * FROM greetwell_messages WHERE conversation_id = ? ORDER BY created_at ASC", (cid,)).fetchall()
        finally:
            conn.close()
    row["ai_resolved"] = bool(row.get("ai_resolved"))
    row["messages"] = [{**dict(m), "is_ai": bool(m["is_ai"])} for m in mrows]
    _audit(
        "greetwell.conversation.replied",
        target=cid,
        fields={"org": org_slug, "ai_resolved": bool(ai_resolved), "escalate_gidora": bool(escalate_gidora), "linked_gidora_key": linked_key},
        home_dir=home_dir,
    )
    out: Dict[str, Any] = {
        "ok": True,
        "org": org_slug,
        "mode": "local-sovereign-ledger",
        "resolution_cost_usd": 0.0,
        "conversation": row,
    }
    if gidora_issue is not None:
        out["gidora_issue"] = gidora_issue
    return out


# ── DataWell (Datadog-Compatible SLO Monitors, Metrics & Chronicle .anb Receipts) ──

def list_datawell_monitors(
    org: str = "acme",
    *,
    target_head: str = "",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    th = _clean_text(target_head, 64).lower()
    url = _resolve_app_url("datawell", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            if th:
                rows = conn.execute(
                    "SELECT * FROM datawell_monitors WHERE org = ? AND LOWER(target_head) = ? ORDER BY updated_at DESC",
                    (org_slug, th),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM datawell_monitors WHERE org = ? ORDER BY updated_at DESC",
                    (org_slug,),
                ).fetchall()
        finally:
            conn.close()
    mons = [dict(r) for r in rows]
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "url": url, "monitors": mons, "count": len(mons)}


def create_datawell_monitor(
    org: str = "acme",
    name: str = "",
    query: str = "",
    threshold: float = 95.0,
    severity: str = "warning",
    target_head: str = "all",
    *,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    clean_name = _clean_text(name, 160)
    clean_query = _clean_text(query, 400)
    if not clean_name or not clean_query:
        return {"ok": False, "error": "name and query are required"}
    try:
        thr = float(threshold)
    except (TypeError, ValueError):
        thr = 95.0
    sev = _clean_text(severity or "warning", 32).lower()
    if sev not in DATAWELL_SEVERITIES:
        sev = "warning"
    thead = _clean_text(target_head or "all", 64).lower() or "all"
    mid = _new_id("dwm")
    now = _now_iso()
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(
                """INSERT INTO datawell_monitors
                   (id, org, name, query, threshold, severity, target_head, status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,'ok',?,?)""",
                (mid, org_slug, clean_name, clean_query, thr, sev, thead, now, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM datawell_monitors WHERE id = ?", (mid,)).fetchone())
        finally:
            conn.close()
    _audit("datawell.monitor.created", target=mid, fields={"org": org_slug, "target_head": thead, "severity": sev}, home_dir=home_dir)
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "monitor": row}


def list_datawell_events(
    org: str = "acme",
    *,
    source_head: str = "",
    severity: str = "",
    limit: int = 50,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    sh = _clean_text(source_head, 64).lower()
    sev = _clean_text(severity, 32).lower()
    lim = max(1, min(int(limit or 50), 200))
    url = _resolve_app_url("datawell", home_dir)
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            clauses = ["org = ?"]
            params: List[Any] = [org_slug]
            if sh:
                clauses.append("LOWER(source_head) = ?")
                params.append(sh)
            if sev:
                clauses.append("LOWER(severity) = ?")
                params.append(sev)
            rows = conn.execute(
                f"SELECT * FROM datawell_events WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT ?",
                (*params, lim),
            ).fetchall()
        finally:
            conn.close()
    evs = []
    for r in rows:
        d = dict(r)
        d["value"] = d.get("value_text", "")
        evs.append(d)
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "url": url, "events": evs, "count": len(evs)}


def ingest_datawell_event(
    org: str = "acme",
    source_head: str = "all",
    metric_or_event: str = "",
    value: Any = "",
    severity: str = "info",
    receipt_id: str = "",
    *,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    sh = _clean_text(source_head or "all", 64).lower() or "all"
    metric = _clean_text(metric_or_event, 200)
    if not metric:
        return {"ok": False, "error": "metric_or_event is required"}
    val_str = _clean_text(str(value if value is not None else ""), 400)
    sev = _clean_text(severity or "info", 32).lower()
    if sev not in DATAWELL_SEVERITIES:
        sev = "info"
    rcpt = _clean_text(receipt_id, 80)
    eid = _new_id("dwe")
    now = _now_iso()
    anb_digest = hashlib.sha256(
        json.dumps({"id": eid, "org": org_slug, "source_head": sh, "metric": metric, "value": val_str, "receipt_id": rcpt, "ts": now}, sort_keys=True).encode("utf-8")
    ).hexdigest()
    with _DB_LOCK:
        conn = _connect(home_dir)
        try:
            conn.execute(
                """INSERT INTO datawell_events
                   (id, org, source_head, metric_or_event, value_text, severity, receipt_id, anb_digest, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (eid, org_slug, sh, metric, val_str, sev, rcpt, anb_digest, now),
            )
            conn.commit()
            row = dict(conn.execute("SELECT * FROM datawell_events WHERE id = ?", (eid,)).fetchone())
        finally:
            conn.close()
    row["value"] = row.get("value_text", "")
    _audit("datawell.event.ingested", target=f"{sh}:{metric}", fields={"org": org_slug, "severity": sev, "anb_digest": anb_digest[:16]}, home_dir=home_dir)
    return {"ok": True, "org": org_slug, "mode": "local-sovereign-ledger", "anb_digest": anb_digest, "event": row}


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
    """Explicitly seed linked demo data across all 10 Occupy Hydra heads (incl. SereneHR, Whisperwell, Greetwell & DataWell)."""
    home_dir = _home(home)
    org_slug = _clean_org(org, home_dir)
    created = {
        "gidora": 0,
        "signxline": 0,
        "sophidora": 0,
        "servidora": 0,
        "serenehr_employees": 0,
        "serenehr_pto": 0,
        "whisperwell_streams": 0,
        "whisperwell_messages": 0,
        "greetwell_conversations": 0,
        "datawell_monitors": 0,
        "datawell_events": 0,
    }

    _AUDIT_SUPPRESS.depth = getattr(_AUDIT_SUPPRESS, "depth", 0) + 1
    try:
        if gidora_list_issues(home=home_dir)["count"] == 0:
            for item in (
                {"project": "WORKOS", "title": "Enable ZeroAuthy OIDC SSO across all 10 Occupy Hydra services", "issue_type": "epic", "status": "in_progress", "priority": "high", "sprint": "Hydra Q1", "assignee": "platform-team"},
                {"project": "WORKOS", "title": "Wire SignXLine MSA envelopes to SalesCompel deal close", "issue_type": "story", "status": "in_review", "priority": "high", "sprint": "Hydra Q1", "assignee": "revops"},
                {"project": "ITSM", "title": "Configure AitherStrata S3 lifecycle retention for Gidora & Sophidora attachments", "issue_type": "task", "status": "todo", "priority": "medium", "sprint": "Hydra Q1", "assignee": "infra"},
            ):
                if gidora_create_issue(item, home=home_dir).get("ok"):
                    created["gidora"] += 1

        if signxline_list_envelopes(home=home_dir)["count"] == 0:
            for item in (
                {"title": f"Enterprise Master Services Agreement — {org_slug.title()}", "recipient_name": "Alex Rivera", "recipient_email": f"alex@{org_slug}.example.com", "status": "sent", "document_summary": "Annual Business Suite + FAIRIES Server deployment MSA ($120,000 ARR)", "linked_account": f"{org_slug.title()} Holdings"},
                {"title": "Mutual NDA & Data Processing Addendum (Zero-Egress)", "recipient_name": "Jordan Chen", "recipient_email": f"legal@{org_slug}.example.com", "status": "signed", "document_summary": "Sovereign local-first DPA with cryptographic awseal & awdit audit receipts", "linked_account": "Northwind Logistics"},
            ):
                if signxline_create_envelope(item, home=home_dir).get("ok"):
                    created["signxline"] += 1

        kb_id = ""
        if sophidora_list_pages(home=home_dir)["count"] == 0:
            r1 = sophidora_create_page(
                {
                    "space_key": "ITSM",
                    "title": "ZeroAuthy OIDC + Identity Failover Runbook",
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
                    "title": "Occupy Hydra 10-Head Architecture on Aitherium Infrastructure",
                    "body_markdown": "# Occupy Hydra Business Suite\n\nAll 10 clean-room Apache-2.0 apps orchestrated by **AitherZero** `.psd1` playbooks, **AitherComet** Quadlets, **Hydra Ops** autopilot, **Greetwell** `$0.00` AI support, **DataWell** `.anb` observability, and **awrun** priority queues.",
                    "tags": ["architecture", "aitherzero", "aithercomet", "awrun", "hydra"],
                    "linked_service": "aithercomet",
                },
                home=home_dir,
            )
            if r2.get("ok"):
                created["sophidora"] += 1

        if servidora_list_incidents(home=home_dir)["count"] == 0:
            for item in (
                {"short_description": "Verify AitherMail SMTP relay TLS cert for SignXLine envelope notifications", "description": "Ensure port 1025 Proton/AitherMail bridge delivers e-sign invites.", "priority": "P2", "state": "in_progress", "category": "email", "assigned_to": "it-ops", "linked_kb_page_id": kb_id},
                {"short_description": "Onboard new engineering workstation into FAIRIES AitherIdentity + Gidora SSO", "description": "Standard workstation enrollment + SCIM group sync via awiam.", "priority": "P3", "state": "new", "category": "access", "assigned_to": "helpdesk", "linked_kb_page_id": kb_id},
            ):
                if servidora_create_incident(item, home=home_dir).get("ok"):
                    created["servidora"] += 1

        if list_serenehr_employees(org_slug, home=home_dir)["count"] == 0:
            seeded_emps = []
            for emp_spec in (
                ("Maya Lin", f"maya@{org_slug}.example.com", "Principal Systems Engineer", "Engineering", "2025-02-01"),
                ("Devon Brooks", f"devon@{org_slug}.example.com", "Staff Security Architect", "Security", "2025-05-15"),
                ("Priya Nair", f"priya@{org_slug}.example.com", "Revenue Operations Lead", "Revenue", "2025-09-01"),
            ):
                er = create_serenehr_employee(
                    org_slug,
                    emp_spec[0],
                    emp_spec[1],
                    emp_spec[2],
                    emp_spec[3],
                    emp_spec[4],
                    ada_vault_isolated=True,
                    home=home_dir,
                )
                if er.get("ok"):
                    created["serenehr_employees"] += 1
                    seeded_emps.append(er["employee"]["emp_number"])
            if seeded_emps and list_serenehr_pto(org_slug, home=home_dir)["count"] == 0:
                if create_serenehr_pto(org_slug, seeded_emps[0], "2027-01-18", "2027-01-20", "Winter recharge", status="pending", home=home_dir).get("ok"):
                    created["serenehr_pto"] += 1
                if len(seeded_emps) > 1 and create_serenehr_pto(org_slug, seeded_emps[1], "2027-02-08", "2027-02-09", "Security conference", status="approved", home=home_dir).get("ok"):
                    created["serenehr_pto"] += 1

        if list_whisperwell_streams(org_slug, home=home_dir)["count"] == 0:
            for sname, sdesc in (
                ("ops-events", "Live Occupy Hydra cross-app telemetry, incidents, and awdit receipts"),
                ("morning-brief", "60-second autonomous Hydra Ops T0/T1/T2 daily briefing room"),
                ("engineering", "Platform, Gidora sprint handoffs, and A2A architecture discussions"),
            ):
                sr = create_whisperwell_stream(org_slug, sname, sdesc, is_private=False, home=home_dir)
                if sr.get("ok"):
                    created["whisperwell_streams"] += 1
            if list_whisperwell_messages(org_slug, home=home_dir)["count"] == 0:
                starter_msgs = (
                    ("ops-events", "hydra-status", "@hydra-ops-agent", "All 10 Occupy Hydra heads registered; ZeroAuthy OIDC, Greetwell $0.00 AI support, DataWell .anb observability & awdit active."),
                    ("morning-brief", "daily-digest", "@hydra-ops-agent", "60-Second Morning Brief ready: 3 T1 routine cards queued for 1-click approval, 2 T2 decision cards awaiting explicit sign-off."),
                    ("engineering", "a2a-bridge", "@demi", "A2A/1.0 + A2UI v0.9 MCP-to-UI studio online across all 10 Occupy Hydra heads."),
                )
                for st_name, topic, sender, body_txt in starter_msgs:
                    mr = post_whisperwell_message(org_slug, st_name, topic, sender, body_txt, home=home_dir)
                    if mr.get("ok"):
                        created["whisperwell_messages"] += 1

        if list_greetwell_conversations(org_slug, home=home_dir)["count"] == 0:
            c1 = create_greetwell_conversation(
                org_slug,
                "Taylor Morgan",
                "taylor@northwind.example.com",
                "Passkey SSO enrollment on Linux workstation",
                channel="widget",
                priority="high",
                message="How do I enroll our team's Linux workstations using the 1-code ZeroAuthy domain join?",
                home=home_dir,
            )
            if c1.get("ok"):
                created["greetwell_conversations"] += 1
                reply_greetwell_conversation(
                    org_slug,
                    c1["conversation"]["id"],
                    "@greetwell-agent (Local AI · $0.00)",
                    "Per Sophidora ZeroAuthy Runbook: open UprizeOS Server Manager -> Join Codes, issue UPRIZE-<ORG> code, and run awnix-oobe Join Organization. Resolution cost: $0.00.",
                    ai_resolved=True,
                    escalate_gidora=False,
                    home=home_dir,
                )
            c2 = create_greetwell_conversation(
                org_slug,
                "Casey Rivera",
                "casey@helios.example.com",
                "Webhook retry timeout on SignXLine PDF seal callback",
                channel="email",
                priority="urgent",
                message="Our webhook receiver timed out on large 40MB contract bundles — can engineering inspect retry backoff?",
                home=home_dir,
            )
            if c2.get("ok"):
                created["greetwell_conversations"] += 1

        if list_datawell_monitors(org_slug, home=home_dir)["count"] == 0:
            for m_name, m_q, m_thr, m_sev, m_head in (
                ("ZeroAuthy OIDC Auth Availability SLO", "avg(last_5m):uptime{head:zeroauthy} < 99.9", 99.9, "critical", "zeroauthy"),
                ("Greetwell Local AI p95 Latency", "p95(last_5m):greetwell.ai.latency_ms > 1500", 1500.0, "warning", "greetwell"),
                ("10-Head Hydra awdit Receipt Continuity", "sum(last_15m):hydra.awdit.chain_breaks > 0", 0.0, "critical", "all"),
            ):
                if create_datawell_monitor(org_slug, m_name, m_q, m_thr, m_sev, m_head, home=home_dir).get("ok"):
                    created["datawell_monitors"] += 1

        if list_datawell_events(org_slug, home=home_dir)["count"] == 0:
            for s_head, metric, val, sev in (
                ("zeroauthy", "oidc.health.slo_pct", "99.98", "info"),
                ("greetwell", "ai.resolution.cost_usd", "0.00", "info"),
                ("datawell", "chronicle.anb.chain_verified", "10_heads_sealed", "info"),
            ):
                if ingest_datawell_event(org_slug, s_head, metric, val, sev, home=home_dir).get("ok"):
                    created["datawell_events"] += 1
    finally:
        _AUDIT_SUPPRESS.depth = max(0, getattr(_AUDIT_SUPPRESS, "depth", 1) - 1)

    _audit("occupysaas.demo.seeded", target=org_slug, fields={"created": created}, home_dir=home_dir)
    return {"ok": True, "org": org_slug, "created": created}


seed_occupysaas_demo = seed_occupysaas_workos_demo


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
        if app_id == "serenehr":
            env_lines.append("SERENEHR_ADA_VAULT_ISOLATED=true")
            if en_links and "signxline" in selected_apps:
                env_lines.append("SERENEHR_SIGNXLINE_URL=https://127.0.0.1:8444")
        if app_id == "whisperwell":
            env_lines.append("WHISPERWELL_ZULIP_API_V1=true")
            env_lines.append(f"WHISPERWELL_RELAY_URL={app_url}")
        if app_id == "greetwell":
            env_lines.append("GREETWELL_LOCAL_AI_COST_USD=0.00")
            if en_links and "gidora" in selected_apps:
                env_lines.append("GREETWELL_GIDORA_URL=http://127.0.0.1:8084")
        if app_id == "datawell":
            env_lines.append("DATAWELL_CHRONICLE_ANB_ENABLED=true")
            env_lines.append("DATAWELL_OTLP_ENABLED=true")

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
        f"# Generated by UprizeOS Business Suite (awnix_occupysaas_suite) for org '{org_slug}'\n"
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
    sql_lines = [f"-- OccupySaaS Business PostgreSQL init for org '{org_slug}'"]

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
    """Return entities across all 10 Occupy Hydra heads for BeadSpace."""
    home_dir = _home(home)
    org_slug = _clean_org(None, home_dir)
    return {
        "ok": True,
        "gidora_issues": gidora_list_issues(home=home_dir).get("issues", [])[:25],
        "signxline_envelopes": signxline_list_envelopes(home=home_dir).get("envelopes", [])[:25],
        "sophidora_pages": sophidora_list_pages(home=home_dir).get("pages", [])[:25],
        "servidora_incidents": servidora_list_incidents(home=home_dir).get("incidents", [])[:25],
        "serenehr_employees": list_serenehr_employees(org_slug, home=home_dir).get("employees", [])[:25],
        "whisperwell_streams": list_whisperwell_streams(org_slug, home=home_dir).get("streams", [])[:25],
        "greetwell_conversations": list_greetwell_conversations(org_slug, home=home_dir).get("conversations", [])[:25],
        "datawell_monitors": list_datawell_monitors(org_slug, home=home_dir).get("monitors", [])[:25],
    }
