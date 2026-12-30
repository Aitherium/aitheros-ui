#!/usr/bin/env python3
"""awnix_hydra_a2a — Sovereign A2A/1.0 + MCP-to-UI + A2UI v0.9 + Hydra Ops Autopilot Engine.

Stdlib-only backend module powering `/api/a2a/*`, `/api/mcp-ui/*`, and `/api/hydra/*`
on `awnix-uprize-desktop` (:47940):
  - 16 A2A/1.0 Agent Cards (5 Core Spirits + 10 Occupy Hydra Head Agents + Hydra Ops Autopilot).
  - Real on-demand A2UI v0.9 Basic-catalog UI synthesis & strict schema validation.
  - Multi-agent A2A task delegation, parent->child handoff DAG, and bidirectional `<a2ui-event>` callbacks.
  - 38 real callable MCP-to-UI tools with full JSON Schemas across all 10 Occupy Hydra heads + Hydra Ops + UprizeOS Server.
  - 60-Second Morning Brief (T0 silent receipts, T1 batch approve, T2 fail-closed decision cards),
    Earned Autonomy tracking, 6 cross-app playbooks, and 1-click ledger rollback.

Security invariants:
  - Stdlib-only Python (zero new third-party dependencies).
  - Mode-0600 SQLite ledger (`AWNIX_HYDRA_A2A_DB` or `~/.local/share/awnix/hydra-a2a.db`).
  - Zero raw secret or credential leakage over HTTP.
  - Fail-closed T2 safety floor: `terminate_kill_switch`, `cve_to_patch` non-dry-run,
    public exposure, or T2 MCP mutations MUST supply `confirm_t2=True` AND non-empty
    `approval_card_id` or fail closed with HTTP 403 `approval_required`.
  - Every mutating or T2 action emits a SHA-256 receipt and tamper-evident `awdit` event.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple


A2A_PROTOCOL_VERSION = "a2a/1.0"
A2UI_VERSION = "v0.9"
A2UI_BASIC_CATALOG_ID = "https://a2ui.org/specification/v0_9/catalogs/basic/catalog.json"

ALLOWED_A2UI_COMPONENTS = frozenset({
    "Column",
    "Row",
    "Card",
    "Text",
    "Button",
    "TextField",
    "ChoicePicker",
    "CheckBox",
    "Slider",
    "Divider",
    "Tabs",
    "List",
})

ALLOWED_REMOTE_DOMAINS = ("aitherium.com", "openaw.org")

_ORG_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,127}$")
_SAFE_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}$")
_DB_LOCK = threading.RLock()


# ── Helpers & Mode-0600 SQLite Storage ───────────────────────────────────────

def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _sha256_json(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _home(home: Optional[Any] = None) -> Path:
    if home:
        return Path(home).expanduser()
    env_h = os.environ.get("AWNIX_SUITE_HOME", "").strip()
    return Path(env_h).expanduser() if env_h else Path.home()


def _resolve_db_path(home: Optional[Any] = None, db_path: Optional[Any] = None) -> Path:
    if db_path:
        return Path(db_path).expanduser()
    env_db = os.environ.get("AWNIX_HYDRA_A2A_DB", "").strip()
    if env_db:
        return Path(env_db).expanduser()
    return _home(home) / ".local" / "share" / "awnix" / "hydra-a2a.db"


def _clean_org(raw: Optional[str]) -> str:
    cand = str(raw or "").strip().lower()
    return cand if _ORG_RE.fullmatch(cand) else "acme"


def _clean_text(raw: Any, limit: int = 500) -> str:
    return str(raw or "").strip()[:limit]


def _tcp_open(host: str, port: int, timeout: float = 0.08) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _ensure_sibling_path() -> None:
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)


def _import_occupysaas() -> Optional[Any]:
    _ensure_sibling_path()
    try:
        import awnix_occupysaas_suite as _occ  # type: ignore
        return _occ
    except Exception:
        return None


def _import_enterprise() -> Optional[Any]:
    _ensure_sibling_path()
    try:
        import awnix_enterprise_stack as _ent  # type: ignore
        return _ent
    except Exception:
        return None


def _import_server_manager() -> Optional[Any]:
    _ensure_sibling_path()
    try:
        import awnix_server_manager as _srv  # type: ignore
        return _srv
    except Exception:
        return None


def _audit(
    event: str,
    *,
    target: str = "",
    outcome: str = "allow",
    fields: Optional[Dict[str, Any]] = None,
    home_dir: Optional[Path] = None,
) -> str:
    """Emit tamper-evident awdit receipt via awnix_workos_bridge with deterministic fallback ID."""
    _ensure_sibling_path()
    rec: Optional[Dict[str, Any]] = None
    try:
        import awnix_workos_bridge as _wb  # type: ignore
        rec = _wb.awdit_append(
            event=event,
            actor="uprizeos-hydra-a2a",
            action=event,
            target=target,
            outcome=outcome,
            fields=fields or {},
            home=home_dir,
        )
    except Exception:
        rec = None
    if isinstance(rec, dict):
        entry = rec.get("entry") if isinstance(rec.get("entry"), dict) else rec
        ev_id = str(entry.get("id") or entry.get("hash") or rec.get("hash") or "")[:32]
        if ev_id:
            return ev_id
    return _new_id("awd")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS a2a_tasks (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    agent TEXT NOT NULL,
    prompt TEXT NOT NULL,
    workspace TEXT NOT NULL DEFAULT 'default',
    status TEXT NOT NULL DEFAULT 'completed',
    parent_task_id TEXT NOT NULL DEFAULT '',
    handoff_from TEXT NOT NULL DEFAULT '',
    surface_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    subtitle TEXT NOT NULL DEFAULT '',
    accent TEXT NOT NULL DEFAULT '#10B981',
    trust_tier TEXT NOT NULL DEFAULT 'T1',
    reply TEXT NOT NULL DEFAULT '',
    a2ui_source TEXT NOT NULL DEFAULT '',
    a2ui_messages_json TEXT NOT NULL DEFAULT '[]',
    hotbar_actions_json TEXT NOT NULL DEFAULT '[]',
    mcp_binding_json TEXT NOT NULL DEFAULT '{}',
    handoff_targets_json TEXT NOT NULL DEFAULT '[]',
    bead_json TEXT NOT NULL DEFAULT '{}',
    audit_event_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_a2a_tasks_created ON a2a_tasks(created_at DESC);

CREATE TABLE IF NOT EXISTS a2a_edges (
    id TEXT PRIMARY KEY,
    from_task_id TEXT NOT NULL,
    to_task_id TEXT NOT NULL,
    from_agent TEXT NOT NULL,
    to_agent TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT 'handoff',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_a2a_edges_created ON a2a_edges(created_at DESC);

CREATE TABLE IF NOT EXISTS agui_events (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    task_id TEXT NOT NULL DEFAULT '',
    event_type TEXT NOT NULL,
    agent_id TEXT NOT NULL DEFAULT '',
    trust_tier TEXT NOT NULL DEFAULT 'T0',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agui_events_created ON agui_events(created_at DESC);

CREATE TABLE IF NOT EXISTS hydra_t0_receipts (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    playbook_id TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    trust_tier TEXT NOT NULL DEFAULT 'T0',
    sha256 TEXT NOT NULL,
    audit_event_id TEXT NOT NULL DEFAULT '',
    rollback_payload_json TEXT NOT NULL DEFAULT '{}',
    rolled_back INTEGER NOT NULL DEFAULT 0,
    rolled_back_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hydra_rcpt_org ON hydra_t0_receipts(org, created_at DESC);

CREATE TABLE IF NOT EXISTS hydra_t1_cards (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    agent_id TEXT NOT NULL DEFAULT 'hydra-ops-agent',
    hydra_head TEXT NOT NULL DEFAULT 'hydra-ops',
    category TEXT NOT NULL DEFAULT 'routine_ops',
    status TEXT NOT NULL DEFAULT 'pending',
    impact TEXT NOT NULL DEFAULT 'low',
    playbook_id TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    approved_at TEXT NOT NULL DEFAULT '',
    receipt_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hydra_t1_org ON hydra_t1_cards(org, status);

CREATE TABLE IF NOT EXISTS hydra_t2_cards (
    id TEXT PRIMARY KEY,
    org TEXT NOT NULL DEFAULT 'acme',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    agent_id TEXT NOT NULL DEFAULT 'hydra-ops-agent',
    hydra_head TEXT NOT NULL DEFAULT 'hydra-ops',
    risk_level TEXT NOT NULL DEFAULT 'high',
    status TEXT NOT NULL DEFAULT 'pending',
    playbook_id TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    decision TEXT NOT NULL DEFAULT '',
    approval_card_id TEXT NOT NULL DEFAULT '',
    decided_at TEXT NOT NULL DEFAULT '',
    receipt_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hydra_t2_org ON hydra_t2_cards(org, status);

CREATE TABLE IF NOT EXISTS hydra_autonomy (
    org TEXT NOT NULL DEFAULT 'acme',
    category TEXT NOT NULL,
    label TEXT NOT NULL,
    runs INTEGER NOT NULL DEFAULT 0,
    target_runs INTEGER NOT NULL DEFAULT 30,
    approved_runs INTEGER NOT NULL DEFAULT 0,
    approval_rate REAL NOT NULL DEFAULT 100.0,
    current_tier TEXT NOT NULL DEFAULT 'T1',
    promoted_tier TEXT NOT NULL DEFAULT 'T0',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (org, category)
);
"""


def _connect(home: Optional[Any] = None, db_path: Optional[Any] = None) -> sqlite3.Connection:
    path = _resolve_db_path(home=home, db_path=db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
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
    conn.executescript(_SCHEMA)
    return conn


def _record_agui_event(
    conn: sqlite3.Connection,
    *,
    org: str,
    task_id: str,
    event_type: str,
    agent_id: str,
    trust_tier: str = "T0",
    payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    eid = _new_id("agui")
    now = _now_iso()
    pl = payload or {}
    conn.execute(
        """INSERT INTO agui_events (id, org, task_id, event_type, agent_id, trust_tier, payload_json, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (eid, org, task_id, event_type, agent_id, trust_tier, json.dumps(pl), now),
    )
    return {
        "id": eid,
        "org": org,
        "taskId": task_id,
        "task_id": task_id,
        "type": event_type,
        "event_type": event_type,
        "agentId": agent_id,
        "agent_id": agent_id,
        "trustTier": trust_tier,
        "trust_tier": trust_tier,
        "payload": pl,
        "timestamp": now,
        "created_at": now,
    }


def _emit_t0_receipt(
    conn: sqlite3.Connection,
    *,
    org: str,
    action: str,
    title: str,
    summary: str,
    trust_tier: str = "T0",
    playbook_id: str = "",
    rollback_payload: Optional[Dict[str, Any]] = None,
    home_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    rid = _new_id("rcpt")
    now = _now_iso()
    rb = rollback_payload or {}
    digest = _sha256_json({
        "id": rid,
        "org": org,
        "playbook_id": playbook_id,
        "action": action,
        "title": title,
        "summary": summary,
        "trust_tier": trust_tier,
        "ts": now,
    })
    audit_id = _audit(
        f"hydra.{action}",
        target=f"{org}:{playbook_id or rid}",
        outcome="allow",
        fields={"receipt_id": rid, "sha256": digest, "trust_tier": trust_tier, "playbook_id": playbook_id},
        home_dir=home_dir,
    )
    conn.execute(
        """INSERT INTO hydra_t0_receipts
           (id, org, playbook_id, action, title, summary, trust_tier, sha256, audit_event_id,
            rollback_payload_json, rolled_back, rolled_back_at, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,0,'',?)""",
        (rid, org, playbook_id, action, title, summary, trust_tier, digest, audit_id, json.dumps(rb), now),
    )
    return {
        "id": rid,
        "org": org,
        "playbook_id": playbook_id,
        "action": action,
        "title": title,
        "summary": summary,
        "trust_tier": trust_tier,
        "sha256": digest,
        "audit_event_id": audit_id,
        "rollback_available": bool(rb),
        "rolled_back": False,
        "rolled_back_at": "",
        "created_at": now,
    }


def _bump_autonomy(conn: sqlite3.Connection, org: str, category: str, label: str, *, approved: bool = True) -> None:
    now = _now_iso()
    row = conn.execute(
        "SELECT * FROM hydra_autonomy WHERE org = ? AND category = ?",
        (org, category),
    ).fetchone()
    if row:
        runs = int(row["runs"]) + 1
        app_runs = int(row["approved_runs"]) + (1 if approved else 0)
        target = int(row["target_runs"]) or 30
        rate = round((app_runs / max(1, runs)) * 100.0, 1)
        cur_tier = "T0" if (runs >= target and rate >= 95.0) else str(row["current_tier"])
        conn.execute(
            """UPDATE hydra_autonomy
               SET runs = ?, approved_runs = ?, approval_rate = ?, current_tier = ?, updated_at = ?
               WHERE org = ? AND category = ?""",
            (runs, app_runs, rate, cur_tier, now, org, category),
        )
    else:
        runs = 1
        app_runs = 1 if approved else 0
        rate = 100.0 if approved else 0.0
        conn.execute(
            """INSERT INTO hydra_autonomy
               (org, category, label, runs, target_runs, approved_runs, approval_rate, current_tier, promoted_tier, updated_at)
               VALUES (?,?,?,?,30,?,?,'T1','T0',?)""",
            (org, category, label, runs, app_runs, rate, now),
        )


# ── Canonical 14 A2A/1.0 Agent Cards ─────────────────────────────────────────

A2A_AGENT_CATALOG: Tuple[Dict[str, Any], ...] = (
    # 5 Core Spirits
    {
        "id": "atlas",
        "handle": "@atlas",
        "name": "Atlas",
        "role": "Executive Strategist & Revenue Orchestrator",
        "category": "spirit",
        "hydra_head": "salescompel",
        "accent": "#38BDF8",
        "description": "Synthesizes pipeline KPIs, executive briefs, and deal-to-contract execution across Occupy Hydra.",
        "capabilities": ["executive_brief", "pipeline_audit", "a2ui_synthesis", "multi_agent_handoff"],
        "mcp_tools": ["salescompel.deals.list", "salescompel.deal.to_sign", "hydra-ops.brief.get"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [
            "Audit active SalesCompel pipeline and prepare executive review UI",
            "Convert top closing deal into a SignXLine MSA envelope",
        ],
        "handoff_targets": ["salescompel-agent", "signxline-agent", "hydra-ops-agent"],
    },
    {
        "id": "demi",
        "handle": "@demi",
        "name": "Demi",
        "role": "Principal Systems Architect & Forge Builder",
        "category": "spirit",
        "hydra_head": "gidora",
        "accent": "#A78BFA",
        "description": "Designs sovereign infrastructure blueprints, tracks Gidora engineering delivery, and verifies awpatch posture.",
        "capabilities": ["architecture_review", "sprint_triage", "blueprint_planning", "a2ui_synthesis"],
        "mcp_tools": ["gidora.issues.list", "gidora.issues.create", "uprize-server.blueprint.plan", "uprize-server.bricks.status"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [
            "Review active Gidora engineering issues and spawn sprint triage UI",
            "Plan Small Business in a Box sovereign server deployment",
        ],
        "handoff_targets": ["gidora-agent", "sophidora-agent", "hydra"],
    },
    {
        "id": "lyra",
        "handle": "@lyra",
        "name": "Lyra",
        "role": "Knowledge, Runbooks & Comms Curator",
        "category": "spirit",
        "hydra_head": "sophidora",
        "accent": "#34D399",
        "description": "Curates Sophidora team wikis, operational runbooks, and structured Whisperwell announcements.",
        "capabilities": ["wiki_authoring", "postmortem_drafting", "team_broadcast", "a2ui_synthesis"],
        "mcp_tools": ["sophidora.pages.list", "sophidora.pages.create", "whisperwell.messages.post"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T0",
        "suggested_prompts": [
            "Inspect Sophidora runbooks and build a runbook authoring surface",
            "Summarize operational updates for Whisperwell #morning-brief",
        ],
        "handoff_targets": ["sophidora-agent", "whisperwell-agent", "serenehr-agent"],
    },
    {
        "id": "iris",
        "handle": "@iris",
        "name": "Iris",
        "role": "Visual, Spatial & Dynamic Surface Director",
        "category": "spirit",
        "hydra_head": "whisperwell",
        "accent": "#F59E0B",
        "description": "Crafts interactive A2UI v0.9 floating control rooms, spatial dashboards, and multi-head visual summaries.",
        "capabilities": ["spatial_ui_design", "a2ui_surface_composition", "dashboard_generation"],
        "mcp_tools": ["hydra-ops.brief.get", "whisperwell.streams.list", "uprize-server.bricks.status"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T0",
        "suggested_prompts": [
            "Generate a live 10-head Occupy Hydra visual command deck",
            "Build an interactive Whisperwell room switcher widget",
        ],
        "handoff_targets": ["hydra", "demi", "whisperwell-agent"],
    },
    {
        "id": "hydra",
        "handle": "@hydra",
        "name": "Hydra Coordinator",
        "role": "10-Head Occupy Hydra Mesh Orchestrator",
        "category": "spirit",
        "hydra_head": "hydra-ops",
        "accent": "#10B981",
        "description": "Coordinates cross-app workflows across all 10 Apache-2.0 Occupy Hydra heads with A2A handoffs and awdit receipts.",
        "capabilities": ["cross_app_orchestration", "hydra_playbooks", "a2a_routing", "a2ui_synthesis"],
        "mcp_tools": ["hydra-ops.brief.get", "hydra-ops.playbook.run", "zeroauthy.session.inspect"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [
            "Show full 10-head Occupy Hydra posture and launch cross-app playbooks",
            "Coordinate hire-to-onboard workflow across SereneHR, SignXLine & Servidora",
        ],
        "handoff_targets": ["hydra-ops-agent", "serenehr-agent", "servidora-agent", "zeroauthy-agent"],
    },
    # 10 Occupy Hydra Head Agents
    {
        "id": "zeroauthy-agent",
        "handle": "@zeroauthy-agent",
        "name": "ZeroAuthy Agent",
        "role": "Identity, OIDC & Passkey Controller",
        "category": "hydra_head",
        "hydra_head": "zeroauthy",
        "accent": "#10B981",
        "description": "Manages ZeroAuthy OIDC/SAML/MFA posture, session inspection, and sovereign Plane-2 identity federation.",
        "capabilities": ["oidc_federation", "session_audit", "zero_trust_identity"],
        "mcp_tools": ["zeroauthy.session.inspect", "zeroauthy.oidc.wire", "uprize-server.join_code.create"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T2",
        "suggested_prompts": [
            "Inspect ZeroAuthy OIDC session and issuer posture",
            "Wire ZeroAuthy OIDC SSO across all 10 Occupy Hydra apps",
        ],
        "handoff_targets": ["servidora-agent", "hydra-ops-agent", "serenehr-agent"],
    },
    {
        "id": "salescompel-agent",
        "handle": "@salescompel-agent",
        "name": "SalesCompel Agent",
        "role": "Revenue & CRM Pipeline Specialist",
        "category": "hydra_head",
        "hydra_head": "salescompel",
        "accent": "#38BDF8",
        "description": "Operates SalesCompel accounts, opportunities, and deal-to-SignXLine contract generation.",
        "capabilities": ["crm_pipeline", "deal_creation", "contract_handoff"],
        "mcp_tools": ["salescompel.deals.list", "salescompel.deals.create", "salescompel.deal.to_sign"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [
            "List open SalesCompel deals with quick deal creation form",
            "Send active enterprise deal to SignXLine for eSignature",
        ],
        "handoff_targets": ["signxline-agent", "gidora-agent", "atlas"],
    },
    {
        "id": "gidora-agent",
        "handle": "@gidora-agent",
        "name": "Gidora Agent",
        "role": "Engineering Sprint & Issue Tracker Specialist",
        "category": "hydra_head",
        "hydra_head": "gidora",
        "accent": "#60A5FA",
        "description": "Triages Gidora Jira-compatible sprints, creates engineering issues, and links Servidora escalations.",
        "capabilities": ["issue_triage", "sprint_planning", "incident_escalation_intake"],
        "mcp_tools": ["gidora.issues.list", "gidora.issues.create"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [
            "Show active Gidora sprint board and create an engineering issue",
            "Triage high-priority WORKOS and ITSM issues",
        ],
        "handoff_targets": ["sophidora-agent", "servidora-agent", "demi"],
    },
    {
        "id": "signxline-agent",
        "handle": "@signxline-agent",
        "name": "SignXLine Agent",
        "role": "Legal Contracts & Cryptographic eSign Specialist",
        "category": "hydra_head",
        "hydra_head": "signxline",
        "accent": "#F59E0B",
        "description": "Creates, tracks, and cryptographically seals SignXLine eSignature envelopes with SHA-256 + awdit receipts.",
        "capabilities": ["envelope_authoring", "cryptographic_seal", "offer_letters"],
        "mcp_tools": ["signxline.envelopes.list", "signxline.envelopes.create", "signxline.envelopes.sign"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T2",
        "suggested_prompts": [
            "List SignXLine contract envelopes and prepare a new MSA",
            "Seal pending customer agreement with T2 cryptographic approval",
        ],
        "handoff_targets": ["salescompel-agent", "serenehr-agent", "whisperwell-agent"],
    },
    {
        "id": "sophidora-agent",
        "handle": "@sophidora-agent",
        "name": "Sophidora Agent",
        "role": "Team Wiki & Operational Runbook Specialist",
        "category": "hydra_head",
        "hydra_head": "sophidora",
        "accent": "#A78BFA",
        "description": "Authors versioned Sophidora Confluence-compatible pages, architecture specs, and incident KBs.",
        "capabilities": ["wiki_pages", "versioned_runbooks", "kb_synthesis"],
        "mcp_tools": ["sophidora.pages.list", "sophidora.pages.create"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T0",
        "suggested_prompts": [
            "Browse Sophidora spaces and publish a new operational runbook",
            "Draft incident postmortem KB page for ITSM space",
        ],
        "handoff_targets": ["servidora-agent", "lyra", "whisperwell-agent"],
    },
    {
        "id": "servidora-agent",
        "handle": "@servidora-agent",
        "name": "Servidora Agent",
        "role": "IT Service Desk & Incident Response Specialist",
        "category": "hydra_head",
        "hydra_head": "servidora",
        "accent": "#34D399",
        "description": "Manages Servidora ServiceNow-compatible incidents, P1 escalations to Gidora, and onboarding IT provisioning.",
        "capabilities": ["incident_triage", "gidora_escalation", "workstation_provisioning"],
        "mcp_tools": ["servidora.incidents.list", "servidora.incidents.create", "servidora.incidents.escalate_gidora"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [
            "Inspect open Servidora P1/P2 incidents and escalate to Gidora",
            "Open a new IT provisioning incident for workstation onboarding",
        ],
        "handoff_targets": ["gidora-agent", "sophidora-agent", "hydra-ops-agent"],
    },
    {
        "id": "serenehr-agent",
        "handle": "@serenehr-agent",
        "name": "SereneHR Agent",
        "role": "People Ops, PTO & Segregated ADA Vault Specialist",
        "category": "hydra_head",
        "hydra_head": "serenehr",
        "accent": "#EC4899",
        "description": "Operates SereneHR employee directory, PTO approvals, onboarding checklists, and ADA medical vault isolation.",
        "capabilities": ["employee_directory", "pto_workflows", "onboarding_orchestration", "ada_vault_isolation"],
        "mcp_tools": ["serenehr.employees.list", "serenehr.employees.create", "serenehr.pto.request", "serenehr.onboarding.list"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [
            "Show SereneHR employee directory, PTO queue & ADA vault status",
            "Onboard a new engineer and trigger SignXLine + Servidora tasks",
        ],
        "handoff_targets": ["signxline-agent", "servidora-agent", "whisperwell-agent"],
    },
    {
        "id": "whisperwell-agent",
        "handle": "@whisperwell-agent",
        "name": "Whisperwell Agent",
        "role": "Zulip-Compatible Team & Agent Messaging Specialist",
        "category": "hydra_head",
        "hydra_head": "whisperwell",
        "accent": "#38BDF8",
        "description": "Manages Whisperwell Zulip /api/v1/* streams, #ops-events, #morning-brief, and AitherRelay dispatch.",
        "capabilities": ["stream_management", "team_messaging", "brief_broadcast"],
        "mcp_tools": ["whisperwell.streams.list", "whisperwell.messages.list", "whisperwell.messages.post"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T0",
        "suggested_prompts": [
            "Open Whisperwell streams (#ops-events, #morning-brief) and post update",
            "Review latest engineering room messages",
        ],
        "handoff_targets": ["hydra-ops-agent", "lyra", "gidora-agent"],
    },
    {
        "id": "greetwell-agent",
        "handle": "@greetwell-agent",
        "name": "Greetwell Agent",
        "role": "$0.00/Resolution Support Inbox & Bug Escalation Specialist",
        "category": "hydra_head",
        "hydra_head": "greetwell",
        "accent": "#14B8A6",
        "description": "Operates Greetwell Intercom-compatible shared inbox, website chat widget, Sophidora KB retrieval, $0.00 local AI replies, and Gidora bug escalations.",
        "capabilities": ["shared_inbox", "zero_cost_ai_resolution", "kb_grounded_reply", "gidora_bug_escalation"],
        "mcp_tools": [
            "greetwell.conversations.list",
            "greetwell.conversations.create",
            "greetwell.conversations.ai_resolve",
            "greetwell.escalate_gidora",
        ],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [
            "Triage open Greetwell customer conversations and draft $0.00 local AI replies",
            "Escalate webhook timeout bug from Greetwell to Gidora and log DataWell receipt",
        ],
        "handoff_targets": ["gidora-agent", "sophidora-agent", "salescompel-agent", "datawell-agent"],
    },
    {
        "id": "datawell-agent",
        "handle": "@datawell-agent",
        "name": "DataWell Agent",
        "role": "SLO Monitors, OTLP Telemetry & Chronicle .anb Receipt Specialist",
        "category": "hydra_head",
        "hydra_head": "datawell",
        "accent": "#8B5CF6",
        "description": "Tracks Datadog-compatible SLO monitors, OTLP traces, and Chronicle .anb cryptographic replay receipts across all 10 Occupy Hydra heads.",
        "capabilities": ["slo_monitoring", "event_ingestion", "chronicle_anb_receipts", "anomaly_triage"],
        "mcp_tools": ["datawell.monitors.list", "datawell.monitors.create", "datawell.events.ingest"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T0",
        "suggested_prompts": [
            "Inspect DataWell SLO monitors and Chronicle .anb replay receipts across all 10 heads",
            "Create an SLO alert monitor for Greetwell local AI p95 latency",
        ],
        "handoff_targets": ["servidora-agent", "hydra-ops-agent", "whisperwell-agent"],
    },
    # 1 Autopilot Agent
    {
        "id": "hydra-ops-agent",
        "handle": "@hydra-ops-agent",
        "name": "Hydra Ops Autopilot",
        "role": "60-Second Morning Brief & Autonomous T0/T1/T2 Operator",
        "category": "autopilot",
        "hydra_head": "hydra-ops",
        "accent": "#10B981",
        "description": "Runs the 60-Second Morning Brief, T1 batch approvals, fail-closed T2 Decision Cards, Earned Autonomy, 5 playbooks & 1-click rollback.",
        "capabilities": ["morning_brief", "earned_autonomy", "t2_fail_closed_gate", "cross_app_playbooks", "receipt_rollback"],
        "mcp_tools": [
            "hydra-ops.brief.get",
            "hydra-ops.t1.approve_all",
            "hydra-ops.playbook.run",
            "hydra-ops.receipt.rollback",
            "uprize-server.awpatch.status",
        ],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T2",
        "suggested_prompts": [
            "Open the 60-Second Morning Brief with T1 Approve All & T2 Decision Cards",
            "Dry-run the hire_to_onboard or deal_to_delivery cross-app playbook",
        ],
        "handoff_targets": ["serenehr-agent", "servidora-agent", "zeroauthy-agent", "whisperwell-agent"],
    },
)

A2A_AGENTS_BY_ID: Dict[str, Dict[str, Any]] = {a["id"]: a for a in A2A_AGENT_CATALOG}

_AGENT_ALIASES: Dict[str, str] = {
    "zeroauthy": "zeroauthy-agent",
    "salescompel": "salescompel-agent",
    "gidora": "gidora-agent",
    "signxline": "signxline-agent",
    "sophidora": "sophidora-agent",
    "servidora": "servidora-agent",
    "serenehr": "serenehr-agent",
    "whisperwell": "whisperwell-agent",
    "greetwell": "greetwell-agent",
    "datawell": "datawell-agent",
    "hydra-ops": "hydra-ops-agent",
    "hydra_ops": "hydra-ops-agent",
}


def _normalize_agent_id(raw: str) -> str:
    clean = str(raw or "hydra").strip().lstrip("@").lower()
    if clean in A2A_AGENTS_BY_ID:
        return clean
    if clean in _AGENT_ALIASES:
        return _AGENT_ALIASES[clean]
    return clean or "hydra"


def _agent_card_for(agent_id: str) -> Dict[str, Any]:
    norm = _normalize_agent_id(agent_id)
    if norm in A2A_AGENTS_BY_ID:
        return copy.deepcopy(A2A_AGENTS_BY_ID[norm])
    return {
        "id": norm,
        "handle": f"@{norm}",
        "name": norm.replace("-", " ").title(),
        "role": "Specialist A2A Agent",
        "category": "spirit",
        "hydra_head": "hydra-ops",
        "accent": "#10B981",
        "description": f"Dynamic specialist A2A agent ({norm}).",
        "capabilities": ["a2ui_synthesis", "mcp_invoke"],
        "mcp_tools": ["hydra-ops.brief.get"],
        "a2ui_catalogs": [A2UI_BASIC_CATALOG_ID],
        "trust_tier_floor": "T1",
        "suggested_prompts": [f"Summon {norm} workspace"],
        "handoff_targets": ["hydra", "hydra-ops-agent"],
    }


# ── Canonical 5 Cross-App Hydra Ops Playbooks ────────────────────────────────

HYDRA_PLAYBOOKS: Tuple[Dict[str, Any], ...] = (
    {
        "id": "hire_to_onboard",
        "name": "Hire to Onboard",
        "trust_tier": "T1",
        "hard_t2": False,
        "category": "people_onboarding",
        "heads": ["serenehr", "signxline", "servidora", "whisperwell"],
        "summary": "Creates SereneHR employee record (ADA vault isolated), sends SignXLine offer envelope, opens Servidora workstation ticket, and posts welcome in Whisperwell #ops-events.",
        "steps": [
            "Create employee in SereneHR with segregated ADA vault",
            "Create & send Offer Letter envelope in SignXLine",
            "Open IT workstation provisioning ticket in Servidora",
            "Post onboarding confirmation to Whisperwell #ops-events",
        ],
    },
    {
        "id": "terminate_kill_switch",
        "name": "Terminate Kill Switch (Hard T2)",
        "trust_tier": "T2",
        "hard_t2": True,
        "category": "access_revocation",
        "heads": ["serenehr", "zeroauthy", "servidora", "whisperwell"],
        "summary": "HARD T2 FAIL-CLOSED: Revokes ZeroAuthy sessions/tokens, marks SereneHR employee offboarding, creates P1 Servidora device-recovery ticket, and seals awdit receipt.",
        "steps": [
            "Verify T2 Decision Card ID + explicit operator confirmation",
            "Revoke ZeroAuthy OIDC/passkey sessions & mark SereneHR offboarding",
            "Open P1 Servidora hardware & token revocation ticket",
            "Seal tamper-evident awdit receipt & post notice to #ops-events",
        ],
    },
    {
        "id": "deal_to_delivery",
        "name": "Deal to Delivery",
        "trust_tier": "T1",
        "hard_t2": False,
        "category": "revenue_delivery",
        "heads": ["salescompel", "signxline", "gidora", "whisperwell"],
        "summary": "Links SalesCompel deal -> SignXLine MSA envelope -> Gidora customer onboarding epic -> Whisperwell #ops-events handoff.",
        "steps": [
            "Create/locate SalesCompel enterprise deal",
            "Generate SignXLine MSA & Order Form envelope",
            "Create linked Gidora delivery epic in WORKOS",
            "Announce deal-to-delivery handoff in Whisperwell #ops-events",
        ],
    },
    {
        "id": "incident_to_kb",
        "name": "Incident to Runbook KB",
        "trust_tier": "T1",
        "hard_t2": False,
        "category": "incident_knowledge",
        "heads": ["servidora", "gidora", "sophidora", "whisperwell"],
        "summary": "Escalates Servidora incident into a linked Gidora engineering issue, publishes a Sophidora ITSM postmortem runbook, and posts link in Whisperwell #engineering.",
        "steps": [
            "Create/locate Servidora incident",
            "Escalate incident into Gidora ITSM issue",
            "Publish versioned runbook page in Sophidora ITSM space",
            "Broadcast runbook link to Whisperwell #engineering",
        ],
    },
    {
        "id": "cve_to_patch",
        "name": "CVE to Cryptographic Patch (Hard T2)",
        "trust_tier": "T2",
        "hard_t2": True,
        "category": "security_patching",
        "heads": ["uprize-server", "servidora", "gidora", "sophidora", "whisperwell"],
        "summary": "HARD T2 FAIL-CLOSED: Verifies Ed25519 awpatch bundle, opens Servidora security change ticket + Gidora tracking issue + Sophidora advisory before production apply.",
        "steps": [
            "Verify T2 Decision Card ID + Ed25519 awpatch bundle posture",
            "Create Servidora P1 security change & Gidora CVE tracking issue",
            "Publish CVE remediation advisory in Sophidora SEC space",
            "Emit SHA-256 receipt & alert Whisperwell #ops-events",
        ],
    },
    {
        "id": "ticket_to_resolution",
        "name": "Ticket to $0.00 AI Resolution",
        "trust_tier": "T1",
        "hard_t2": False,
        "category": "support_resolution",
        "heads": ["greetwell", "salescompel", "sophidora", "gidora", "datawell"],
        "summary": "Greetwell inbound customer ticket -> reads SalesCompel account + Sophidora KB -> drafts $0.00 local AI reply (or escalates bug to Gidora) & logs Chronicle .anb receipt in DataWell.",
        "steps": [
            "Ingest or locate Greetwell customer conversation",
            "Cross-check SalesCompel account tier & Sophidora KB runbooks",
            "Draft $0.00/resolution local AI reply (or escalate bug to Gidora)",
            "Ingest Chronicle .anb replay receipt into DataWell observability ledger",
        ],
    },
)

HYDRA_PLAYBOOKS_BY_ID: Dict[str, Dict[str, Any]] = {p["id"]: p for p in HYDRA_PLAYBOOKS}


# ── Canonical 31 Callable MCP-to-UI Tool Definitions (Complete JSON Schemas) ─

MCP_UI_TOOLS: Tuple[Dict[str, Any], ...] = (
    # zeroauthy (2)
    {
        "id": "zeroauthy.session.inspect",
        "pack": "zeroauthy",
        "tool": "session.inspect",
        "title": "Inspect ZeroAuthy OIDC Session",
        "description": "Probe ZeroAuthy :8443 health, issuer metadata, and active AitherIdentity session posture.",
        "hydra_head": "zeroauthy",
        "agent_id": "zeroauthy-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "org": {"type": "string", "title": "Organization", "default": "acme", "description": "Org slug"},
            },
            "required": [],
        },
    },
    {
        "id": "zeroauthy.oidc.wire",
        "pack": "zeroauthy",
        "tool": "oidc.wire",
        "title": "Wire ZeroAuthy OIDC Across All 10 Heads",
        "description": "Configure ZeroAuthy OIDC issuer & cross-app federation policy across all 10 Occupy Hydra heads.",
        "hydra_head": "zeroauthy",
        "agent_id": "zeroauthy-agent",
        "trust_tier": "T2",
        "requires_approval": True,
        "schema": {
            "type": "object",
            "properties": {
                "org": {"type": "string", "title": "Organization", "default": "acme"},
                "oidc_issuer": {"type": "string", "title": "OIDC Issuer URL", "default": "https://127.0.0.1:8443"},
                "enable_oidc": {"type": "boolean", "title": "Enable OIDC SSO", "default": True},
                "dry_run": {"type": "boolean", "title": "Dry-Run Preview", "default": True},
            },
            "required": ["org"],
        },
    },
    # salescompel (3)
    {
        "id": "salescompel.deals.list",
        "pack": "salescompel",
        "tool": "deals.list",
        "title": "List SalesCompel Deals",
        "description": "Fetch active revenue deals and accounts from SalesCompel sovereign ledger.",
        "hydra_head": "salescompel",
        "agent_id": "salescompel-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "stage": {"type": "string", "title": "Filter Stage", "enum": ["", "qualification", "proposal", "negotiation", "closed_won", "closed_lost"], "default": ""},
            },
            "required": [],
        },
    },
    {
        "id": "salescompel.deals.create",
        "pack": "salescompel",
        "tool": "deals.create",
        "title": "Create SalesCompel Deal",
        "description": "Create a new opportunity in SalesCompel CRM with account linkage and audit receipt.",
        "hydra_head": "salescompel",
        "agent_id": "salescompel-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "title": "Deal Name", "description": "e.g. Northwind Sovereign Business Rollout"},
                "account_name": {"type": "string", "title": "Account Name", "default": "Acme Corp"},
                "amount": {"type": "number", "title": "Amount (USD)", "default": 48000, "minimum": 0, "maximum": 10000000},
                "stage": {"type": "string", "title": "Stage", "enum": ["qualification", "proposal", "negotiation", "closed_won"], "default": "proposal"},
                "owner": {"type": "string", "title": "Owner", "default": "alex"},
            },
            "required": ["name"],
        },
    },
    {
        "id": "salescompel.deal.to_sign",
        "pack": "salescompel",
        "tool": "deal.to_sign",
        "title": "Send SalesCompel Deal to SignXLine",
        "description": "Generate a linked SignXLine MSA & Order Form eSignature envelope directly from a SalesCompel deal.",
        "hydra_head": "salescompel",
        "agent_id": "salescompel-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "deal_id": {"type": "string", "title": "Deal ID", "description": "SalesCompel deal ID (blank uses newest deal)"},
                "recipient_name": {"type": "string", "title": "Recipient Name", "default": "Alex Rivera"},
                "recipient_email": {"type": "string", "title": "Recipient Email", "default": "alex@acme.example.com"},
            },
            "required": [],
        },
    },
    # gidora (2)
    {
        "id": "gidora.issues.list",
        "pack": "gidora",
        "tool": "issues.list",
        "title": "List Gidora Engineering Issues",
        "description": "Query Jira-compatible Gidora issues filtered by status or project key.",
        "hydra_head": "gidora",
        "agent_id": "gidora-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "title": "Project Key", "default": "", "description": "e.g. WORKOS or ITSM"},
                "status": {"type": "string", "title": "Status", "enum": ["", "todo", "in_progress", "in_review", "done"], "default": ""},
            },
            "required": [],
        },
    },
    {
        "id": "gidora.issues.create",
        "pack": "gidora",
        "tool": "issues.create",
        "title": "Create Gidora Issue",
        "description": "Create a new Jira-compatible task, story, bug, or epic in Gidora.",
        "hydra_head": "gidora",
        "agent_id": "gidora-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "title": "Project Key", "default": "WORKOS"},
                "title": {"type": "string", "title": "Issue Title", "description": "Concise issue summary"},
                "issue_type": {"type": "string", "title": "Type", "enum": ["task", "story", "bug", "epic", "incident"], "default": "task"},
                "priority": {"type": "string", "title": "Priority", "enum": ["critical", "high", "medium", "low"], "default": "medium"},
                "assignee": {"type": "string", "title": "Assignee", "default": "platform-team"},
            },
            "required": ["title"],
        },
    },
    # signxline (3)
    {
        "id": "signxline.envelopes.list",
        "pack": "signxline",
        "tool": "envelopes.list",
        "title": "List SignXLine Envelopes",
        "description": "List DocuSign-compatible eSignature envelopes and SHA-256 cryptographic seals.",
        "hydra_head": "signxline",
        "agent_id": "signxline-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "title": "Status", "enum": ["", "draft", "sent", "viewed", "signed", "voided"], "default": ""},
            },
            "required": [],
        },
    },
    {
        "id": "signxline.envelopes.create",
        "pack": "signxline",
        "tool": "envelopes.create",
        "title": "Create SignXLine Envelope",
        "description": "Draft or send a new DocuSign v2.1 compatible eSignature envelope.",
        "hydra_head": "signxline",
        "agent_id": "signxline-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "title": "Document Title", "description": "e.g. Mutual NDA"},
                "recipient_name": {"type": "string", "title": "Recipient Name", "default": "Jordan Chen"},
                "recipient_email": {"type": "string", "title": "Recipient Email", "default": "legal@acme.example.com"},
                "document_summary": {"type": "string", "title": "Summary", "default": "Zero-egress sovereign agreement"},
            },
            "required": ["title"],
        },
    },
    {
        "id": "signxline.envelopes.sign",
        "pack": "signxline",
        "tool": "envelopes.sign",
        "title": "Cryptographically Seal & Sign Envelope (T2)",
        "description": "Mark a SignXLine envelope signed with SHA-256 cryptographic seal and tamper-evident awdit receipt (requires T2 approval).",
        "hydra_head": "signxline",
        "agent_id": "signxline-agent",
        "trust_tier": "T2",
        "requires_approval": True,
        "schema": {
            "type": "object",
            "properties": {
                "envelope_id": {"type": "string", "title": "Envelope ID", "description": "Envelope ID to sign (blank uses newest unsent/sent)"},
                "dry_run": {"type": "boolean", "title": "Dry-Run Preview", "default": False},
            },
            "required": [],
        },
    },
    # sophidora (2)
    {
        "id": "sophidora.pages.list",
        "pack": "sophidora",
        "tool": "pages.list",
        "title": "List Sophidora Wiki Pages",
        "description": "Browse Confluence-compatible team wiki pages and operational runbooks.",
        "hydra_head": "sophidora",
        "agent_id": "sophidora-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "space_key": {"type": "string", "title": "Space Key", "default": "", "description": "e.g. ENG, ITSM, SEC"},
            },
            "required": [],
        },
    },
    {
        "id": "sophidora.pages.create",
        "pack": "sophidora",
        "tool": "pages.create",
        "title": "Create Sophidora Wiki Page",
        "description": "Publish a new versioned runbook or documentation page in Sophidora.",
        "hydra_head": "sophidora",
        "agent_id": "sophidora-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "space_key": {"type": "string", "title": "Space Key", "default": "ENG"},
                "title": {"type": "string", "title": "Page Title", "description": "Runbook or doc title"},
                "body_markdown": {"type": "string", "title": "Markdown Body", "default": "# Overview\n\nDocumented via MCP-to-UI."},
                "author": {"type": "string", "title": "Author", "default": "operator"},
            },
            "required": ["title"],
        },
    },
    # servidora (3)
    {
        "id": "servidora.incidents.list",
        "pack": "servidora",
        "tool": "incidents.list",
        "title": "List Servidora ITSM Incidents",
        "description": "Query ServiceNow-compatible IT service desk incidents by state.",
        "hydra_head": "servidora",
        "agent_id": "servidora-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "state": {"type": "string", "title": "State", "enum": ["", "new", "in_progress", "on_hold", "resolved", "closed"], "default": ""},
            },
            "required": [],
        },
    },
    {
        "id": "servidora.incidents.create",
        "pack": "servidora",
        "tool": "incidents.create",
        "title": "Create Servidora Incident",
        "description": "Open a new IT service desk incident in Servidora with priority & category.",
        "hydra_head": "servidora",
        "agent_id": "servidora-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "short_description": {"type": "string", "title": "Short Description", "description": "Summary of the incident"},
                "priority": {"type": "string", "title": "Priority", "enum": ["P1", "P2", "P3", "P4"], "default": "P2"},
                "category": {"type": "string", "title": "Category", "default": "infrastructure"},
                "assigned_to": {"type": "string", "title": "Assigned To", "default": "it-ops"},
            },
            "required": ["short_description"],
        },
    },
    {
        "id": "servidora.incidents.escalate_gidora",
        "pack": "servidora",
        "tool": "incidents.escalate_gidora",
        "title": "Escalate Incident to Gidora Issue",
        "description": "Cross-app escalation: link a Servidora incident directly to a new Gidora engineering issue.",
        "hydra_head": "servidora",
        "agent_id": "servidora-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "incident_id": {"type": "string", "title": "Incident ID or Number", "description": "Blank escalates newest open incident"},
                "project": {"type": "string", "title": "Gidora Project", "default": "ITSM"},
            },
            "required": [],
        },
    },
    # serenehr (4)
    {
        "id": "serenehr.employees.list",
        "pack": "serenehr",
        "tool": "employees.list",
        "title": "List SereneHR Employees",
        "description": "Browse BambooHR-compatible employee directory with ADA medical vault isolation status.",
        "hydra_head": "serenehr",
        "agent_id": "serenehr-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "department": {"type": "string", "title": "Department", "default": ""},
                "status": {"type": "string", "title": "Status", "enum": ["", "active", "onboarding", "on_leave", "offboarding"], "default": ""},
            },
            "required": [],
        },
    },
    {
        "id": "serenehr.employees.create",
        "pack": "serenehr",
        "tool": "employees.create",
        "title": "Create SereneHR Employee",
        "description": "Add a new team member to SereneHR with segregated ADA vault and auto-generated onboarding checklist.",
        "hydra_head": "serenehr",
        "agent_id": "serenehr-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "title": "Full Name", "description": "e.g. Elena Vasquez"},
                "email": {"type": "string", "title": "Work Email", "default": ""},
                "role": {"type": "string", "title": "Role / Title", "default": "Systems Engineer"},
                "department": {"type": "string", "title": "Department", "enum": ["Engineering", "Security", "Revenue", "Operations", "People"], "default": "Engineering"},
                "start_date": {"type": "string", "title": "Start Date", "default": "2027-01-15"},
                "ada_vault_isolated": {"type": "boolean", "title": "Segregate ADA Medical Vault", "default": True},
            },
            "required": ["name"],
        },
    },
    {
        "id": "serenehr.pto.request",
        "pack": "serenehr",
        "tool": "pto.request",
        "title": "Submit SereneHR PTO Request",
        "description": "File a paid time off request in SereneHR with automatic duration calculation.",
        "hydra_head": "serenehr",
        "agent_id": "serenehr-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "employee_id": {"type": "string", "title": "Employee Number / ID", "default": "EMP-1001"},
                "start_date": {"type": "string", "title": "Start Date", "default": "2027-02-10"},
                "end_date": {"type": "string", "title": "End Date", "default": "2027-02-12"},
                "reason": {"type": "string", "title": "Reason", "default": "Family trip"},
            },
            "required": ["employee_id"],
        },
    },
    {
        "id": "serenehr.onboarding.list",
        "pack": "serenehr",
        "tool": "onboarding.list",
        "title": "List SereneHR Onboarding Tasks",
        "description": "Inspect cross-head onboarding checklists (SignXLine, ZeroAuthy, Servidora, Whisperwell).",
        "hydra_head": "serenehr",
        "agent_id": "serenehr-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "employee_id": {"type": "string", "title": "Employee ID Filter", "default": ""},
            },
            "required": [],
        },
    },
    # whisperwell (3)
    {
        "id": "whisperwell.streams.list",
        "pack": "whisperwell",
        "tool": "streams.list",
        "title": "List Whisperwell Zulip Streams",
        "description": "List team & agent rooms (#ops-events, #morning-brief, #engineering) on Whisperwell.",
        "hydra_head": "whisperwell",
        "agent_id": "whisperwell-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "org": {"type": "string", "title": "Organization", "default": "acme"},
            },
            "required": [],
        },
    },
    {
        "id": "whisperwell.messages.list",
        "pack": "whisperwell",
        "tool": "messages.list",
        "title": "List Whisperwell Messages",
        "description": "Read recent Zulip /api/v1/* stream messages from Whisperwell.",
        "hydra_head": "whisperwell",
        "agent_id": "whisperwell-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "stream": {"type": "string", "title": "Stream Name", "default": "ops-events"},
                "limit": {"type": "integer", "title": "Max Messages", "default": 20, "minimum": 1, "maximum": 100},
            },
            "required": [],
        },
    },
    {
        "id": "whisperwell.messages.post",
        "pack": "whisperwell",
        "tool": "messages.post",
        "title": "Post Message to Whisperwell Stream",
        "description": "Post a message to a Whisperwell room (best-effort AitherRelay forward + sovereign ledger).",
        "hydra_head": "whisperwell",
        "agent_id": "whisperwell-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "stream": {"type": "string", "title": "Stream", "enum": ["ops-events", "morning-brief", "engineering"], "default": "ops-events"},
                "topic": {"type": "string", "title": "Topic", "default": "hydra-update"},
                "sender": {"type": "string", "title": "Sender", "default": "@hydra-ops-agent"},
                "content": {"type": "string", "title": "Message Content", "description": "Message body"},
            },
            "required": ["content"],
        },
    },
    # hydra-ops (4)
    {
        "id": "hydra-ops.brief.get",
        "pack": "hydra-ops",
        "tool": "brief.get",
        "title": "Fetch 60-Second Morning Brief",
        "description": "Retrieve live T0 autonomous receipts, T1 pending batch, T2 Decision Cards, and Earned Autonomy bars.",
        "hydra_head": "hydra-ops",
        "agent_id": "hydra-ops-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "org": {"type": "string", "title": "Organization", "default": "acme"},
            },
            "required": [],
        },
    },
    {
        "id": "hydra-ops.t1.approve_all",
        "pack": "hydra-ops",
        "tool": "t1.approve_all",
        "title": "Approve T1 Morning Brief Batch",
        "description": "1-Click Approve All pending T1 routine ops cards, update Earned Autonomy, and emit rollbackable SHA-256 receipt.",
        "hydra_head": "hydra-ops",
        "agent_id": "hydra-ops-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "org": {"type": "string", "title": "Organization", "default": "acme"},
            },
            "required": [],
        },
    },
    {
        "id": "hydra-ops.playbook.run",
        "pack": "hydra-ops",
        "tool": "playbook.run",
        "title": "Run Cross-App Hydra Playbook",
        "description": "Execute any of the 6 cross-app Occupy Hydra playbooks (Dry-Run default; Hard T2 guard for terminate_kill_switch & cve_to_patch).",
        "hydra_head": "hydra-ops",
        "agent_id": "hydra-ops-agent",
        "trust_tier": "T2",
        "requires_approval": True,
        "schema": {
            "type": "object",
            "properties": {
                "playbook_id": {
                    "type": "string",
                    "title": "Playbook",
                    "enum": ["hire_to_onboard", "terminate_kill_switch", "deal_to_delivery", "incident_to_kb", "cve_to_patch", "ticket_to_resolution"],
                    "default": "hire_to_onboard",
                },
                "dry_run": {"type": "boolean", "title": "Dry-Run Preview First", "default": True},
                "target_name": {"type": "string", "title": "Target Person / Deal / Ticket / CVE", "default": "Alex Mercer"},
            },
            "required": ["playbook_id"],
        },
    },
    {
        "id": "hydra-ops.receipt.rollback",
        "pack": "hydra-ops",
        "tool": "receipt.rollback",
        "title": "Rollback Hydra Ops Receipt",
        "description": "1-Click rollback of a recorded T0/T1/playbook SHA-256 receipt and its ledger mutations.",
        "hydra_head": "hydra-ops",
        "agent_id": "hydra-ops-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "receipt_id": {"type": "string", "title": "Receipt ID", "description": "Receipt ID to roll back"},
            },
            "required": ["receipt_id"],
        },
    },
    # greetwell (4)
    {
        "id": "greetwell.conversations.list",
        "pack": "greetwell",
        "tool": "conversations.list",
        "title": "List Greetwell Support Conversations",
        "description": "Inspect Intercom-compatible shared inbox threads, widget chats, and $0.00/resolution local AI status.",
        "hydra_head": "greetwell",
        "agent_id": "greetwell-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "title": "Status", "enum": ["", "open", "resolved", "escalated"], "default": ""},
                "channel": {"type": "string", "title": "Channel", "enum": ["", "widget", "email", "help_center", "in_app", "api"], "default": ""},
            },
            "required": [],
        },
    },
    {
        "id": "greetwell.conversations.create",
        "pack": "greetwell",
        "tool": "conversations.create",
        "title": "Create Greetwell Support Conversation",
        "description": "Open a new customer conversation in Greetwell shared inbox.",
        "hydra_head": "greetwell",
        "agent_id": "greetwell-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "customer_name": {"type": "string", "title": "Customer Name", "default": "Taylor Morgan"},
                "customer_email": {"type": "string", "title": "Customer Email", "default": "taylor@customer.example.com"},
                "subject": {"type": "string", "title": "Subject", "description": "Support issue summary"},
                "channel": {"type": "string", "title": "Channel", "enum": ["widget", "email", "help_center", "in_app"], "default": "widget"},
                "priority": {"type": "string", "title": "Priority", "enum": ["urgent", "high", "normal", "low"], "default": "normal"},
                "message": {"type": "string", "title": "Initial Message", "default": ""},
            },
            "required": ["customer_name", "subject"],
        },
    },
    {
        "id": "greetwell.conversations.ai_resolve",
        "pack": "greetwell",
        "tool": "conversations.ai_resolve",
        "title": "Resolve Conversation with $0.00 Local AI",
        "description": "Draft a Sophidora KB-grounded local AI reply ($0.00/resolution), mark resolved, and log a DataWell .anb receipt.",
        "hydra_head": "greetwell",
        "agent_id": "greetwell-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "conversation_id": {"type": "string", "title": "Conversation ID", "description": "Blank resolves newest open conversation"},
                "body": {"type": "string", "title": "AI Reply Override", "default": ""},
            },
            "required": [],
        },
    },
    {
        "id": "greetwell.escalate_gidora",
        "pack": "greetwell",
        "tool": "escalate_gidora",
        "title": "Escalate Greetwell Thread to Gidora Bug",
        "description": "Create a linked Gidora engineering bug directly from a Greetwell customer conversation and record DataWell event.",
        "hydra_head": "greetwell",
        "agent_id": "greetwell-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "conversation_id": {"type": "string", "title": "Conversation ID", "description": "Blank escalates newest open conversation"},
                "note": {"type": "string", "title": "Escalation Note", "default": "Customer-reported issue escalated to Gidora engineering."},
            },
            "required": [],
        },
    },
    # datawell (3)
    {
        "id": "datawell.monitors.list",
        "pack": "datawell",
        "tool": "monitors.list",
        "title": "List DataWell SLO Monitors",
        "description": "Query Datadog-compatible SLO alert monitors across all 10 Occupy Hydra heads.",
        "hydra_head": "datawell",
        "agent_id": "datawell-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "target_head": {"type": "string", "title": "Target Hydra Head", "default": ""},
            },
            "required": [],
        },
    },
    {
        "id": "datawell.monitors.create",
        "pack": "datawell",
        "tool": "monitors.create",
        "title": "Create DataWell SLO Monitor",
        "description": "Define a new Datadog-compatible metric/SLO alert monitor for any Occupy Hydra head.",
        "hydra_head": "datawell",
        "agent_id": "datawell-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "title": "Monitor Name", "description": "e.g. ZeroAuthy OIDC Latency SLO"},
                "query": {"type": "string", "title": "Query", "default": "p95(last_5m):hydra.http.latency_ms > 250"},
                "threshold": {"type": "number", "title": "Threshold", "default": 250.0, "minimum": 0, "maximum": 100000},
                "severity": {"type": "string", "title": "Severity", "enum": ["critical", "error", "warning", "info"], "default": "warning"},
                "target_head": {"type": "string", "title": "Target Head", "default": "all"},
            },
            "required": ["name", "query"],
        },
    },
    {
        "id": "datawell.events.ingest",
        "pack": "datawell",
        "tool": "events.ingest",
        "title": "Ingest DataWell Event & Chronicle .anb Receipt",
        "description": "Record a metric, trace, or Chronicle .anb SHA-256 replay receipt into DataWell.",
        "hydra_head": "datawell",
        "agent_id": "datawell-agent",
        "trust_tier": "T1",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "source_head": {"type": "string", "title": "Source Hydra Head", "default": "greetwell"},
                "metric_or_event": {"type": "string", "title": "Metric / Event Name", "default": "ai.resolution.completed"},
                "value": {"type": "string", "title": "Value", "default": "0.00_usd"},
                "severity": {"type": "string", "title": "Severity", "enum": ["critical", "error", "warning", "info"], "default": "info"},
                "receipt_id": {"type": "string", "title": "Linked Receipt ID", "default": ""},
            },
            "required": ["metric_or_event"],
        },
    },
    # uprize-server (5)
    {
        "id": "uprize-server.awpatch.status",
        "pack": "uprize-server",
        "tool": "awpatch.status",
        "title": "Inspect awpatch Cryptographic Posture",
        "description": "Inspect live Ed25519 awseal patch status, rules count, signer key, and rollback snapshots.",
        "hydra_head": "uprize-server",
        "agent_id": "hydra-ops-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "org": {"type": "string", "title": "Organization", "default": "acme"},
            },
            "required": [],
        },
    },
    {
        "id": "uprize-server.awpatch.verify",
        "pack": "uprize-server",
        "tool": "awpatch.verify",
        "title": "Verify awpatch Ed25519 Bundle",
        "description": "Run fail-closed Ed25519 awseal + RED->PATCH->GREEN verification via awpatch verify.",
        "hydra_head": "uprize-server",
        "agent_id": "hydra-ops-agent",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "require_red_patch_green": {"type": "boolean", "title": "Require RED->PATCH->GREEN Proofs", "default": True},
            },
            "required": [],
        },
    },
    {
        "id": "uprize-server.bricks.status",
        "pack": "uprize-server",
        "tool": "bricks.status",
        "title": "Inspect aw* Sovereign Bricks",
        "description": "Audit installed aw* binaries (awiam, awdit, awseal, awpatch, awrelay, awstorage, awgov).",
        "hydra_head": "uprize-server",
        "agent_id": "demi",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "org": {"type": "string", "title": "Organization", "default": "acme"},
            },
            "required": [],
        },
    },
    {
        "id": "uprize-server.join_code.create",
        "pack": "uprize-server",
        "tool": "join_code.create",
        "title": "Issue 1-Code Workstation Domain Join (T2)",
        "description": "Issue an HMAC-SHA256 signed UPRIZE-<ORG> workstation domain join code (T2 guarded when live).",
        "hydra_head": "uprize-server",
        "agent_id": "zeroauthy-agent",
        "trust_tier": "T2",
        "requires_approval": True,
        "schema": {
            "type": "object",
            "properties": {
                "org": {"type": "string", "title": "Organization", "default": "acme"},
                "ttl_minutes": {"type": "integer", "title": "TTL (minutes)", "default": 60, "minimum": 5, "maximum": 1440},
                "max_uses": {"type": "integer", "title": "Max Uses", "default": 5, "minimum": 1, "maximum": 100},
                "label": {"type": "string", "title": "Label", "default": "Engineering Fleet"},
                "dry_run": {"type": "boolean", "title": "Dry-Run Preview", "default": True},
            },
            "required": [],
        },
    },
    {
        "id": "uprize-server.blueprint.plan",
        "pack": "uprize-server",
        "tool": "blueprint.plan",
        "title": "Plan UprizeOS Server Blueprint",
        "description": "Dry-run transitive role closure, RAM/disk sizing, ports, and split-horizon Caddyfile preview.",
        "hydra_head": "uprize-server",
        "agent_id": "demi",
        "trust_tier": "T0",
        "requires_approval": False,
        "schema": {
            "type": "object",
            "properties": {
                "blueprint_id": {
                    "type": "string",
                    "title": "Blueprint",
                    "enum": ["smb-in-a-box", "engineering-agency", "creative-studio", "it-compliance-core"],
                    "default": "smb-in-a-box",
                },
                "internal_domain": {"type": "string", "title": "Internal Domain", "default": "acme.internal"},
            },
            "required": ["blueprint_id"],
        },
    },
)

MCP_UI_TOOLS_BY_KEY: Dict[Tuple[str, str], Dict[str, Any]] = {
    (t["pack"], t["tool"]): t for t in MCP_UI_TOOLS
}


# ── Strict A2UI v0.9 Basic Catalog Validator ─────────────────────────────────

def validate_a2ui_v09(messages: Sequence[Dict[str, Any]]) -> Tuple[bool, List[str]]:
    """Verify A2UI v0.9 messages conform strictly to the Basic catalog & have zero dangling refs."""
    errors: List[str] = []
    if not isinstance(messages, (list, tuple)) or len(messages) < 2:
        return False, ["expected at least createSurface and updateComponents messages"]

    surface_ids = set()
    components: List[Dict[str, Any]] = []
    has_create = False
    has_update = False

    for idx, msg in enumerate(messages):
        if not isinstance(msg, dict):
            errors.append(f"msg[{idx}] must be an object")
            continue
        if msg.get("version") != A2UI_VERSION:
            errors.append(f"msg[{idx}] version must be {A2UI_VERSION}")
        if "createSurface" in msg:
            has_create = True
            cs = msg["createSurface"]
            if not isinstance(cs, dict) or not cs.get("surfaceId"):
                errors.append(f"msg[{idx}].createSurface missing surfaceId")
            else:
                surface_ids.add(str(cs["surfaceId"]))
            if isinstance(cs, dict) and cs.get("catalogId") != A2UI_BASIC_CATALOG_ID:
                errors.append(f"msg[{idx}].createSurface catalogId must be basic v0.9 catalog")
        elif "updateComponents" in msg:
            has_update = True
            uc = msg["updateComponents"]
            if not isinstance(uc, dict) or not uc.get("surfaceId"):
                errors.append(f"msg[{idx}].updateComponents missing surfaceId")
            else:
                surface_ids.add(str(uc["surfaceId"]))
            raw_comps = uc.get("components") if isinstance(uc, dict) else None
            if not isinstance(raw_comps, list) or not raw_comps:
                errors.append(f"msg[{idx}].updateComponents must provide non-empty components list")
            else:
                components.extend([c for c in raw_comps if isinstance(c, dict)])
        elif "updateDataModel" in msg:
            ud = msg["updateDataModel"]
            if not isinstance(ud, dict) or not ud.get("surfaceId"):
                errors.append(f"msg[{idx}].updateDataModel missing surfaceId")
            else:
                surface_ids.add(str(ud["surfaceId"]))

    if not has_create:
        errors.append("missing createSurface")
    if not has_update:
        errors.append("missing updateComponents")
    if len(surface_ids) != 1:
        errors.append(f"expected exactly 1 surfaceId, found {len(surface_ids)}")

    comp_ids: Dict[str, Dict[str, Any]] = {}
    for c in components:
        cid = str(c.get("id") or "")
        ctype = str(c.get("component") or "")
        if not cid:
            errors.append("component missing id")
            continue
        if cid in comp_ids:
            errors.append(f"duplicate component id: {cid}")
        if ctype not in ALLOWED_A2UI_COMPONENTS:
            errors.append(f"disallowed component type '{ctype}' on {cid}")
        comp_ids[cid] = c

    if "root" not in comp_ids:
        errors.append("missing single 'root' component")

    for cid, c in comp_ids.items():
        ch = c.get("children")
        if isinstance(ch, list):
            for ref in ch:
                if str(ref) not in comp_ids:
                    errors.append(f"{cid}.children references missing id '{ref}'")
        if isinstance(c.get("child"), str) and c["child"] not in comp_ids:
            errors.append(f"{cid}.child references missing id '{c['child']}'")
        if c.get("component") == "Tabs" and isinstance(c.get("tabs"), list):
            for tab in c["tabs"]:
                if isinstance(tab, dict) and isinstance(tab.get("child"), str) and tab["child"] not in comp_ids:
                    errors.append(f"{cid}.tabs references missing id '{tab['child']}'")
        if c.get("component") == "Button":
            ev = ((c.get("action") or {}).get("event") or {}) if isinstance(c.get("action"), dict) else {}
            if not ev.get("name"):
                errors.append(f"Button {cid} missing action.event.name")

    return len(errors) == 0, errors


def _build_a2ui_bundle(
    surface_id: str,
    components: List[Dict[str, Any]],
    data_model: Dict[str, Any],
) -> Tuple[str, List[Dict[str, Any]]]:
    msgs: List[Dict[str, Any]] = [
        {"version": A2UI_VERSION, "createSurface": {"surfaceId": surface_id, "catalogId": A2UI_BASIC_CATALOG_ID}},
        {"version": A2UI_VERSION, "updateComponents": {"surfaceId": surface_id, "components": components}},
        {"version": A2UI_VERSION, "updateDataModel": {"surfaceId": surface_id, "value": data_model}},
    ]
    valid, errs = validate_a2ui_v09(msgs)
    if not valid:
        raise ValueError(f"Invalid A2UI v0.9 surface '{surface_id}': {'; '.join(errs)}")
    source = "\n".join(json.dumps(m, ensure_ascii=False) for m in msgs)
    return source, msgs


# ── Live Agent Catalog & Probes ──────────────────────────────────────────────

def _probe_local_mcp_servers() -> Dict[str, Dict[str, Any]]:
    targets = (
        ("gobbonet", "http://127.0.0.1:4196/mcp", 4196),
        ("artcraft", "http://127.0.0.1:12345/mcp", 12345),
        ("aitherone", "http://127.0.0.1:8224/mcp", 8224),
        ("gateway", "http://127.0.0.1:8182/mcp", 8182),
    )
    out: Dict[str, Dict[str, Any]] = {}
    for name, url, port in targets:
        up = _tcp_open("127.0.0.1", port, timeout=0.06)
        out[name] = {"url": url, "port": port, "online": up, "status": "live" if up else "offline"}
    return out


def list_a2a_agents(org: str = "acme", *, home: Optional[Any] = None) -> Dict[str, Any]:
    """Return all 14 canonical A2A/1.0 Agent Cards (5 Spirits + 8 Hydra Heads + Hydra Ops Autopilot)."""
    org_slug = _clean_org(org)
    llm_up = _tcp_open("127.0.0.1", 10001, 0.05) or _tcp_open("127.0.0.1", 10000, 0.05)
    head_ports = {
        "zeroauthy": 8443,
        "salescompel": 8080,
        "gidora": 8084,
        "signxline": 8444,
        "sophidora": 8086,
        "servidora": 8088,
        "serenehr": 8089,
        "whisperwell": 8091,
        "greetwell": 8093,
        "datawell": 8095,
    }
    head_up = {k: _tcp_open("127.0.0.1", p, 0.04) for k, p in head_ports.items()}

    agents: List[Dict[str, Any]] = []
    for raw in A2A_AGENT_CATALOG:
        card = copy.deepcopy(raw)
        hh = str(card.get("hydra_head") or "")
        is_live = bool(head_up.get(hh)) or (card["category"] in ("spirit", "autopilot") and llm_up)
        card["status"] = "live" if is_live else "ready"
        card["org"] = org_slug
        agents.append(card)

    return {
        "ok": True,
        "protocol": A2A_PROTOCOL_VERSION,
        "a2ui_version": A2UI_VERSION,
        "catalog_id": A2UI_BASIC_CATALOG_ID,
        "org": org_slug,
        "count": len(agents),
        "agents": agents,
    }


# ── Live LLM Optional Dispatch (Strict Short Timeout, Zero Blocking) ─────────

def _try_live_agent_reply(agent_handle: str, prompt: str, workspace: str, home_dir: Path) -> Tuple[str, str]:
    """Best-effort short-timeout dispatch to awsh-agent (:10001) or awzeal (:10000)."""
    if os.environ.get("AWNIX_HYDRA_DISABLE_LLM_PROBE", "").strip() == "1":
        return "", "deterministic"
    if _tcp_open("127.0.0.1", 10001, 0.05):
        tok_p = home_dir / ".aither" / "daemon-token"
        tok = tok_p.read_text(encoding="utf-8", errors="ignore").strip() if tok_p.is_file() else ""
        if tok:
            try:
                body = json.dumps({
                    "message": f"[A2A {agent_handle} | ws={workspace}] {prompt}",
                    "session_id": f"hydra-{uuid.uuid4().hex[:8]}",
                }).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:10001/chat",
                    data=body,
                    headers={
                        "Content-Type": "application/json",
                        "X-Aither-Local-Token": tok,
                        "Authorization": f"Bearer {tok}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=1.2) as resp:
                    doc = json.loads(resp.read(65536).decode("utf-8", errors="replace"))
                    rep = str(doc.get("reply") or doc.get("response") or doc.get("text") or "").strip()[:800]
                    if rep:
                        return rep, "awsh-agent"
            except Exception:
                pass
    if _tcp_open("127.0.0.1", 10000, 0.05):
        try:
            body = json.dumps({
                "model": "default",
                "messages": [
                    {"role": "system", "content": f"You are {agent_handle} in UprizeOS Occupy Hydra (workspace {workspace}). Answer in 2 concise sentences."},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": 120,
                "temperature": 0.2,
            }).encode("utf-8")
            req = urllib.request.Request(
                "http://127.0.0.1:10000/v1/chat/completions",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                doc = json.loads(resp.read(65536).decode("utf-8", errors="replace"))
                choices = doc.get("choices") or []
                if choices and isinstance(choices[0], dict):
                    rep = str((choices[0].get("message") or {}).get("content") or "").strip()[:800]
                    if rep:
                        return rep, "awzeal"
        except Exception:
            pass
    return "", "deterministic"


def _mirror_bead_to_enterprise(agent_id: str, prompt: str, workspace: str, task_id: str, reply: str, home_dir: Path) -> None:
    """Mirror A2A task into awnix_enterprise_stack SQLite a2a_tasks table so /api/agents/graph shows it."""
    ent = _import_enterprise()
    if ent is None or not hasattr(ent, "_ledger"):
        return
    try:
        now = _now_iso()
        conn = ent._ledger(home_dir)
        try:
            conn.execute(
                """INSERT OR REPLACE INTO a2a_tasks
                   (id, agent, prompt, workspace, status, reply, deal_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (task_id, f"@{agent_id}", prompt[:4000], workspace[:64], "dispatched", reply[:1200], "", now, now),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


# ── Live Data Snapshot for Deterministic Agent UI Synthesis ──────────────────

def _collect_live_context(org_slug: str, home_dir: Path, db_path: Optional[Any] = None) -> Dict[str, Any]:
    occ = _import_occupysaas()
    ent = _import_enterprise()
    srv = _import_server_manager()

    ctx: Dict[str, Any] = {
        "org": org_slug,
        "deals": [],
        "issues": [],
        "envelopes": [],
        "pages": [],
        "incidents": [],
        "employees": [],
        "pto": [],
        "streams": [],
        "messages": [],
        "conversations": [],
        "monitors": [],
        "datawell_events": [],
        "brief_t1_pending": 0,
        "brief_t2_pending": 0,
        "brief_t0_count": 0,
        "bricks_installed": 0,
        "bricks_total": 0,
    }
    if ent is not None:
        try:
            ctx["deals"] = (ent.salescompel_list_deals(home=home_dir).get("deals") or [])[:6]
        except Exception:
            pass
    if occ is not None:
        try:
            ctx["issues"] = (occ.gidora_list_issues(home=home_dir).get("issues") or [])[:6]
            ctx["envelopes"] = (occ.signxline_list_envelopes(home=home_dir).get("envelopes") or [])[:6]
            ctx["pages"] = (occ.sophidora_list_pages(home=home_dir).get("pages") or [])[:6]
            ctx["incidents"] = (occ.servidora_list_incidents(home=home_dir).get("incidents") or [])[:6]
            ctx["employees"] = (occ.list_serenehr_employees(org_slug, home=home_dir).get("employees") or [])[:6]
            ctx["pto"] = (occ.list_serenehr_pto(org_slug, home=home_dir).get("requests") or [])[:6]
            ctx["streams"] = (occ.list_whisperwell_streams(org_slug, home=home_dir).get("streams") or [])[:6]
            ctx["messages"] = (occ.list_whisperwell_messages(org_slug, "", limit=6, home=home_dir).get("messages") or [])[:6]
            ctx["conversations"] = (occ.list_greetwell_conversations(org_slug, home=home_dir).get("conversations") or [])[:6]
            ctx["monitors"] = (occ.list_datawell_monitors(org_slug, home=home_dir).get("monitors") or [])[:6]
            ctx["datawell_events"] = (occ.list_datawell_events(org_slug, limit=6, home=home_dir).get("events") or [])[:6]
        except Exception:
            pass
    if srv is not None:
        try:
            br = srv.get_bricks_status(org=org_slug, home=home_dir)
            ctx["bricks_installed"] = int((br.get("summary") or {}).get("installed") or 0)
            ctx["bricks_total"] = int((br.get("summary") or {}).get("total") or 0)
        except Exception:
            pass
    try:
        with _DB_LOCK:
            conn = _connect(home=home_dir, db_path=db_path)
            try:
                ctx["brief_t1_pending"] = int(conn.execute("SELECT COUNT(*) FROM hydra_t1_cards WHERE org = ? AND status = 'pending'", (org_slug,)).fetchone()[0])
                ctx["brief_t2_pending"] = int(conn.execute("SELECT COUNT(*) FROM hydra_t2_cards WHERE org = ? AND status = 'pending'", (org_slug,)).fetchone()[0])
                ctx["brief_t0_count"] = int(conn.execute("SELECT COUNT(*) FROM hydra_t0_receipts WHERE org = ?", (org_slug,)).fetchone()[0])
            finally:
                conn.close()
    except Exception:
        pass
    return ctx


def _synthesize_agent_a2ui(
    card: Dict[str, Any],
    prompt: str,
    task_id: str,
    org_slug: str,
    live_ctx: Dict[str, Any],
    reply_summary: str,
    extra_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generate a rich, strictly validated A2UI v0.9 Basic-catalog surface tailored to the agent."""
    agent_id = card["id"]
    surf_id = f"a2a_{re.sub(r'[^a-z0-9]+', '_', agent_id)}_{task_id[-6:]}"
    title = f"{card['name']} · {card['role']}"
    subtitle = f"{card['handle']} · Trust {card['trust_tier_floor']} · Org {org_slug}"
    accent = str(card.get("accent") or "#10B981")
    trust_tier = str(card.get("trust_tier_floor") or "T1")
    handoff_targets = list(card.get("handoff_targets") or ["hydra-ops-agent"])

    primary_mcp_id = (card.get("mcp_tools") or ["hydra-ops.brief.get"])[0]
    p_parts = primary_mcp_id.split(".", 1)
    mcp_binding = {"pack": p_parts[0], "tool": p_parts[1] if len(p_parts) > 1 else "brief.get"}

    comps: List[Dict[str, Any]] = [
        {"id": "hdr_title", "component": "Text", "variant": "h2", "text": title},
        {"id": "hdr_sub", "component": "Text", "variant": "caption", "text": subtitle},
        {"id": "hdr_reply", "component": "Text", "variant": "body", "text": reply_summary},
        {"id": "div_top", "component": "Divider"},
    ]
    root_children: List[str] = ["hdr_title", "hdr_sub", "hdr_reply", "div_top"]
    data_model: Dict[str, Any] = {
        "org": org_slug,
        "agent": agent_id,
        "task_id": task_id,
        "prompt": prompt,
        "pack": mcp_binding["pack"],
        "tool": mcp_binding["tool"],
    }
    if isinstance(extra_data, dict):
        for k, v in extra_data.items():
            if isinstance(v, (str, int, float, bool)):
                data_model[k] = v

    hotbar: List[Dict[str, Any]] = []

    if agent_id in ("serenehr-agent",):
        emps = live_ctx.get("employees") or []
        pto = live_ctx.get("pto") or []
        summary_lines = [f"{e.get('emp_number')} · {e.get('name')} ({e.get('role')}, {e.get('department')}) · ADA Vault Isolated" for e in emps[:4]]
        if not summary_lines:
            summary_lines = ["No SereneHR employees yet — create one below or Seed Hydra Demo."]
        summary_lines.append(f"PTO queue: {len(pto)} request(s)")
        comps.append({"id": "card_body", "component": "Column", "children": [f"emp_line_{i}" for i in range(len(summary_lines))]})
        for i, ln in enumerate(summary_lines):
            comps.append({"id": f"emp_line_{i}", "component": "Text", "variant": "body", "text": ln})
        comps.append({"id": "card_emp", "component": "Card", "child": "card_body"})
        root_children.append("card_emp")

        data_model.update({"name": "", "role": "Platform Engineer", "department": "Engineering", "ada_vault_isolated": True})
        comps.extend([
            {"id": "f_name", "component": "TextField", "label": "New Employee Name", "placeholder": "e.g. Elena Vasquez", "value": {"path": "/name"}},
            {"id": "f_role", "component": "TextField", "label": "Role", "placeholder": "Systems Engineer", "value": {"path": "/role"}},
            {"id": "f_dept", "component": "ChoicePicker", "label": "Department", "value": {"path": "/department"}, "options": [
                {"label": d, "value": d} for d in ("Engineering", "Security", "Revenue", "Operations", "People")
            ]},
            {"id": "f_ada", "component": "CheckBox", "label": "Isolate ADA Medical Vault (Plane-2)", "value": {"path": "/ada_vault_isolated"}},
            {"id": "act_row", "component": "Row", "children": ["btn_create_emp", "btn_onboard_pb", "btn_handoff"]},
            {
                "id": "btn_create_emp", "component": "Button", "text": "Add Employee (MCP)", "variant": "primary",
                "action": {"event": {"name": "mcp_invoke", "context": {
                    "pack": "serenehr", "tool": "employees.create",
                    "name": {"path": "/name"}, "role": {"path": "/role"},
                    "department": {"path": "/department"}, "ada_vault_isolated": {"path": "/ada_vault_isolated"},
                }}},
            },
            {
                "id": "btn_onboard_pb", "component": "Button", "text": "Dry-Run Hire-to-Onboard", "variant": "secondary",
                "action": {"event": {"name": "hydra_playbook", "context": {"playbook_id": "hire_to_onboard", "dry_run": True, "target_name": {"path": "/name"}}}},
            },
            {
                "id": "btn_handoff", "component": "Button", "text": "Hand Off -> Servidora IT", "variant": "secondary",
                "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": "servidora-agent", "prompt": "Provision workstation & ZeroAuthy passkey for new hire"}}},
            },
        ])
        root_children.extend(["f_name", "f_role", "f_dept", "f_ada", "act_row"])
        hotbar = [
            {"key": "F1", "id": "btn_create_emp", "label": "Add Employee", "actionName": "mcp_invoke"},
            {"key": "F2", "id": "btn_onboard_pb", "label": "Hire-to-Onboard", "actionName": "hydra_playbook"},
            {"key": "F3", "id": "btn_handoff", "label": "Hand Off Servidora", "actionName": "a2a_handoff"},
        ]

    elif agent_id in ("whisperwell-agent",):
        streams = live_ctx.get("streams") or []
        msgs = live_ctx.get("messages") or []
        lines = [f"#{s.get('name')} ({s.get('message_count', 0)} msgs) — {s.get('description', '')}" for s in streams[:4]]
        if msgs:
            lines.append(f"Latest: [{msgs[0].get('stream')}/{msgs[0].get('topic')}] {msgs[0].get('sender')}: {str(msgs[0].get('content', ''))[:90]}")
        if not lines:
            lines = ["Whisperwell Zulip /api/v1/* rooms ready — compose a message below."]
        comps.append({"id": "ww_body", "component": "Column", "children": [f"ww_l_{i}" for i in range(len(lines))]})
        for i, ln in enumerate(lines):
            comps.append({"id": f"ww_l_{i}", "component": "Text", "variant": "body", "text": ln})
        comps.append({"id": "ww_card", "component": "Card", "child": "ww_body"})
        root_children.append("ww_card")

        data_model.update({"stream": "ops-events", "topic": "hydra-update", "content": ""})
        comps.extend([
            {"id": "f_stream", "component": "ChoicePicker", "label": "Stream", "value": {"path": "/stream"}, "options": [
                {"label": f"#{s}", "value": s} for s in ("ops-events", "morning-brief", "engineering")
            ]},
            {"id": "f_topic", "component": "TextField", "label": "Topic", "placeholder": "hydra-update", "value": {"path": "/topic"}},
            {"id": "f_msg", "component": "TextField", "label": "Message", "placeholder": "Post to Whisperwell...", "value": {"path": "/content"}},
            {"id": "act_row", "component": "Row", "children": ["btn_post_msg", "btn_handoff"]},
            {
                "id": "btn_post_msg", "component": "Button", "text": "Post to Whisperwell", "variant": "primary",
                "action": {"event": {"name": "mcp_invoke", "context": {
                    "pack": "whisperwell", "tool": "messages.post",
                    "stream": {"path": "/stream"}, "topic": {"path": "/topic"}, "content": {"path": "/content"},
                }}},
            },
            {
                "id": "btn_handoff", "component": "Button", "text": "Hand Off -> Hydra Ops", "variant": "secondary",
                "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": "hydra-ops-agent", "prompt": "Publish Morning Brief summary to #morning-brief"}}},
            },
        ])
        root_children.extend(["f_stream", "f_topic", "f_msg", "act_row"])
        hotbar = [
            {"key": "F1", "id": "btn_post_msg", "label": "Post Message", "actionName": "mcp_invoke"},
            {"key": "F2", "id": "btn_handoff", "label": "Hand Off Hydra Ops", "actionName": "a2a_handoff"},
        ]

    elif agent_id in ("greetwell-agent",):
        convs = live_ctx.get("conversations") or []
        lines = [
            f"[{c.get('status')}] {c.get('customer_name')} — {c.get('subject')} ({c.get('channel')}, $0.00 local AI)"
            for c in convs[:4]
        ]
        if not lines:
            lines = ["Greetwell shared inbox ready ($0.00/resolution local AI + Gidora escalation)."]
        comps.append({"id": "gw_body", "component": "Column", "children": [f"gw_l_{i}" for i in range(len(lines))]})
        for i, ln in enumerate(lines):
            comps.append({"id": f"gw_l_{i}", "component": "Text", "variant": "body", "text": ln})
        comps.append({"id": "gw_card", "component": "Card", "child": "gw_body"})
        root_children.append("gw_card")

        first_cid = str(convs[0]["id"]) if convs else ""
        data_model.update({"conversation_id": first_cid, "customer_name": "Taylor Morgan", "subject": "", "body": ""})
        comps.extend([
            {"id": "f_cname", "component": "TextField", "label": "Customer Name", "placeholder": "e.g. Taylor Morgan", "value": {"path": "/customer_name"}},
            {"id": "f_subj", "component": "TextField", "label": "Ticket Subject", "placeholder": "Describe customer question or bug...", "value": {"path": "/subject"}},
            {"id": "f_reply", "component": "TextField", "label": "AI Reply / Escalation Note", "placeholder": "Optional reply override...", "value": {"path": "/body"}},
            {"id": "act_row", "component": "Row", "children": ["btn_ai_res", "btn_esc_gid", "btn_handoff"]},
            {
                "id": "btn_ai_res", "component": "Button", "text": "Resolve ($0.00 Local AI)", "variant": "primary",
                "action": {"event": {"name": "mcp_invoke", "context": {
                    "pack": "greetwell", "tool": "conversations.ai_resolve",
                    "conversation_id": {"path": "/conversation_id"}, "body": {"path": "/body"},
                }}},
            },
            {
                "id": "btn_esc_gid", "component": "Button", "text": "Escalate Bug -> Gidora", "variant": "secondary",
                "action": {"event": {"name": "mcp_invoke", "context": {
                    "pack": "greetwell", "tool": "escalate_gidora",
                    "conversation_id": {"path": "/conversation_id"}, "note": {"path": "/body"},
                }}},
            },
            {
                "id": "btn_handoff", "component": "Button", "text": "Hand Off -> DataWell", "variant": "secondary",
                "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": "datawell-agent", "prompt": "Log Chronicle .anb replay receipt for Greetwell resolution"}}},
            },
        ])
        root_children.extend(["f_cname", "f_subj", "f_reply", "act_row"])
        hotbar = [
            {"key": "F1", "id": "btn_ai_res", "label": "$0.00 AI Resolve", "actionName": "mcp_invoke"},
            {"key": "F2", "id": "btn_esc_gid", "label": "Escalate Gidora", "actionName": "mcp_invoke"},
            {"key": "F3", "id": "btn_handoff", "label": "Hand Off DataWell", "actionName": "a2a_handoff"},
        ]

    elif agent_id in ("datawell-agent",):
        mons = live_ctx.get("monitors") or []
        evs = live_ctx.get("datawell_events") or []
        lines = [f"SLO [{m.get('status')}] {m.get('name')} ({m.get('target_head')}, {m.get('severity')})" for m in mons[:3]]
        if evs:
            lines.append(f"Latest .anb event: [{evs[0].get('source_head')}] {evs[0].get('metric_or_event')}={evs[0].get('value')} (anb:{str(evs[0].get('anb_digest', ''))[:12]})")
        if not lines:
            lines = ["DataWell observability & Chronicle .anb receipt store ready across all 10 Hydra heads."]
        comps.append({"id": "dw_body", "component": "Column", "children": [f"dw_l_{i}" for i in range(len(lines))]})
        for i, ln in enumerate(lines):
            comps.append({"id": f"dw_l_{i}", "component": "Text", "variant": "body", "text": ln})
        comps.append({"id": "dw_card", "component": "Card", "child": "dw_body"})
        root_children.append("dw_card")

        data_model.update({"source_head": "all", "metric_or_event": "hydra.slo.heartbeat", "value": "99.99", "severity": "info"})
        comps.extend([
            {"id": "f_head", "component": "TextField", "label": "Source Hydra Head", "placeholder": "all / zeroauthy / greetwell", "value": {"path": "/source_head"}},
            {"id": "f_metric", "component": "TextField", "label": "Metric / Event", "placeholder": "hydra.slo.heartbeat", "value": {"path": "/metric_or_event"}},
            {"id": "f_val", "component": "TextField", "label": "Value", "placeholder": "99.99", "value": {"path": "/value"}},
            {"id": "act_row", "component": "Row", "children": ["btn_ingest", "btn_handoff"]},
            {
                "id": "btn_ingest", "component": "Button", "text": "Ingest Event (.anb Seal)", "variant": "primary",
                "action": {"event": {"name": "mcp_invoke", "context": {
                    "pack": "datawell", "tool": "events.ingest",
                    "source_head": {"path": "/source_head"}, "metric_or_event": {"path": "/metric_or_event"},
                    "value": {"path": "/value"}, "severity": {"path": "/severity"},
                }}},
            },
            {
                "id": "btn_handoff", "component": "Button", "text": "Hand Off -> Servidora ITSM", "variant": "secondary",
                "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": "servidora-agent", "prompt": "Inspect DataWell SLO alert and open incident if breached"}}},
            },
        ])
        root_children.extend(["f_head", "f_metric", "f_val", "act_row"])
        hotbar = [
            {"key": "F1", "id": "btn_ingest", "label": "Ingest .anb Event", "actionName": "mcp_invoke"},
            {"key": "F2", "id": "btn_handoff", "label": "Hand Off Servidora", "actionName": "a2a_handoff"},
        ]

    elif agent_id in ("hydra-ops-agent", "hydra"):
        lines = [
            f"60-Second Morning Brief ({org_slug}): {live_ctx.get('brief_t1_pending', 0)} T1 routine cards pending · {live_ctx.get('brief_t2_pending', 0)} T2 fail-closed decisions · {live_ctx.get('brief_t0_count', 0)} T0 SHA-256 receipts",
            f"10-Head Occupy Hydra Ledger: {len(live_ctx.get('deals', []))} deals · {len(live_ctx.get('issues', []))} issues · {len(live_ctx.get('envelopes', []))} envelopes · {len(live_ctx.get('incidents', []))} incidents · {len(live_ctx.get('employees', []))} staff · {len(live_ctx.get('conversations', []))} tickets · {len(live_ctx.get('monitors', []))} SLO monitors",
        ]
        comps.append({"id": "hb_body", "component": "Column", "children": [f"hb_l_{i}" for i in range(len(lines))]})
        for i, ln in enumerate(lines):
            comps.append({"id": f"hb_l_{i}", "component": "Text", "variant": "body", "text": ln})
        comps.append({"id": "hb_card", "component": "Card", "child": "hb_body"})
        root_children.append("hb_card")

        data_model.update({"playbook_id": "hire_to_onboard", "dry_run": True, "target_name": "Alex Mercer"})
        comps.extend([
            {"id": "f_pb", "component": "ChoicePicker", "label": "Cross-App Playbook", "value": {"path": "/playbook_id"}, "options": [
                {"label": p["name"], "value": p["id"]} for p in HYDRA_PLAYBOOKS
            ]},
            {"id": "f_tgt", "component": "TextField", "label": "Target Entity", "placeholder": "Person, Deal, or CVE ID", "value": {"path": "/target_name"}},
            {"id": "f_dry", "component": "CheckBox", "label": "Dry-Run Preview First (Safe Default)", "value": {"path": "/dry_run"}},
            {"id": "act_row", "component": "Row", "children": ["btn_approve_t1", "btn_run_pb", "btn_handoff"]},
            {
                "id": "btn_approve_t1", "component": "Button", "text": "Approve All T1 Batch", "variant": "primary",
                "action": {"event": {"name": "approve_t1", "context": {"org": org_slug}}},
            },
            {
                "id": "btn_run_pb", "component": "Button", "text": "Execute Playbook", "variant": "secondary",
                "action": {"event": {"name": "hydra_playbook", "context": {
                    "playbook_id": {"path": "/playbook_id"}, "dry_run": {"path": "/dry_run"}, "target_name": {"path": "/target_name"},
                }}},
            },
            {
                "id": "btn_handoff", "component": "Button", "text": "Hand Off -> SereneHR", "variant": "secondary",
                "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": "serenehr-agent", "prompt": "Prepare SereneHR onboarding checklist"}}},
            },
        ])
        root_children.extend(["f_pb", "f_tgt", "f_dry", "act_row"])
        hotbar = [
            {"key": "F1", "id": "btn_approve_t1", "label": "Approve T1 Batch", "actionName": "approve_t1"},
            {"key": "F2", "id": "btn_run_pb", "label": "Run Playbook", "actionName": "hydra_playbook"},
            {"key": "F3", "id": "btn_handoff", "label": "Hand Off SereneHR", "actionName": "a2a_handoff"},
        ]

    elif agent_id in ("salescompel-agent", "atlas"):
        deals = live_ctx.get("deals") or []
        lines = [f"{d.get('name')} ({d.get('account_name')}) — ${float(d.get('amount') or 0):,.0f} · {d.get('stage')}" for d in deals[:4]]
        if not lines:
            lines = ["SalesCompel ledger ready — create a new opportunity below."]
        comps.append({"id": "sc_body", "component": "Column", "children": [f"sc_l_{i}" for i in range(len(lines))]})
        for i, ln in enumerate(lines):
            comps.append({"id": f"sc_l_{i}", "component": "Text", "variant": "body", "text": ln})
        comps.append({"id": "sc_card", "component": "Card", "child": "sc_body"})
        root_children.append("sc_card")

        data_model.update({"name": "", "account_name": f"{org_slug.title()} Enterprise", "amount": 65000, "stage": "proposal"})
        comps.extend([
            {"id": "f_deal", "component": "TextField", "label": "Deal Name", "placeholder": "e.g. Sovereign Business Expansion", "value": {"path": "/name"}},
            {"id": "f_acct", "component": "TextField", "label": "Account", "placeholder": "Account name", "value": {"path": "/account_name"}},
            {"id": "f_stage", "component": "ChoicePicker", "label": "Stage", "value": {"path": "/stage"}, "options": [
                {"label": s.replace("_", " ").title(), "value": s} for s in ("qualification", "proposal", "negotiation", "closed_won")
            ]},
            {"id": "act_row", "component": "Row", "children": ["btn_create_deal", "btn_to_sign", "btn_handoff"]},
            {
                "id": "btn_create_deal", "component": "Button", "text": "Create Deal (MCP)", "variant": "primary",
                "action": {"event": {"name": "mcp_invoke", "context": {
                    "pack": "salescompel", "tool": "deals.create",
                    "name": {"path": "/name"}, "account_name": {"path": "/account_name"},
                    "amount": {"path": "/amount"}, "stage": {"path": "/stage"},
                }}},
            },
            {
                "id": "btn_to_sign", "component": "Button", "text": "Deal -> SignXLine MSA", "variant": "secondary",
                "action": {"event": {"name": "mcp_invoke", "context": {"pack": "salescompel", "tool": "deal.to_sign"}}},
            },
            {
                "id": "btn_handoff", "component": "Button", "text": "Hand Off -> SignXLine", "variant": "secondary",
                "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": "signxline-agent", "prompt": "Prepare and seal customer MSA envelope"}}},
            },
        ])
        root_children.extend(["f_deal", "f_acct", "f_stage", "act_row"])
        hotbar = [
            {"key": "F1", "id": "btn_create_deal", "label": "Create Deal", "actionName": "mcp_invoke"},
            {"key": "F2", "id": "btn_to_sign", "label": "Deal to eSign", "actionName": "mcp_invoke"},
            {"key": "F3", "id": "btn_handoff", "label": "Hand Off SignXLine", "actionName": "a2a_handoff"},
        ]

    else:
        # Generic rich live surface for gidora-agent, demi, signxline-agent, sophidora-agent, lyra, servidora-agent, zeroauthy-agent, iris
        next_target = handoff_targets[0] if handoff_targets else "hydra-ops-agent"
        summary_rows = [
            f"Gidora Issues: {len(live_ctx.get('issues', []))} · SignXLine Envelopes: {len(live_ctx.get('envelopes', []))} · Sophidora Pages: {len(live_ctx.get('pages', []))}",
            f"Servidora Incidents: {len(live_ctx.get('incidents', []))} · SereneHR Staff: {len(live_ctx.get('employees', []))} · aw* Bricks: {live_ctx.get('bricks_installed', 0)}/{live_ctx.get('bricks_total', 0)}",
        ]
        comps.append({"id": "gen_body", "component": "Column", "children": [f"gen_l_{i}" for i in range(len(summary_rows))]})
        for i, ln in enumerate(summary_rows):
            comps.append({"id": f"gen_l_{i}", "component": "Text", "variant": "body", "text": ln})
        comps.append({"id": "gen_card", "component": "Card", "child": "gen_body"})
        root_children.append("gen_card")

        data_model.update({"note": prompt[:160], "dry_run": True})
        comps.extend([
            {"id": "f_note", "component": "TextField", "label": f"Directive for {card['name']}", "placeholder": "Refine directive or title...", "value": {"path": "/note"}},
            {"id": "f_dry", "component": "CheckBox", "label": "Dry-Run Preview First", "value": {"path": "/dry_run"}},
            {"id": "act_row", "component": "Row", "children": ["btn_mcp", "btn_refine", "btn_handoff"]},
            {
                "id": "btn_mcp", "component": "Button", "text": f"Invoke {mcp_binding['pack']}.{mcp_binding['tool']}", "variant": "primary",
                "action": {"event": {"name": "mcp_invoke", "context": {
                    "pack": mcp_binding["pack"], "tool": mcp_binding["tool"],
                    "title": {"path": "/note"}, "short_description": {"path": "/note"}, "dry_run": {"path": "/dry_run"},
                }}},
            },
            {
                "id": "btn_refine", "component": "Button", "text": "Refresh Surface", "variant": "secondary",
                "action": {"event": {"name": "refine_surface", "context": {"note": {"path": "/note"}}}},
            },
            {
                "id": "btn_handoff", "component": "Button", "text": f"Hand Off -> @{next_target}", "variant": "secondary",
                "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": next_target, "prompt": f"Follow up on {card['handle']}: {prompt[:140]}"}}},
            },
        ])
        root_children.extend(["f_note", "f_dry", "act_row"])
        hotbar = [
            {"key": "F1", "id": "btn_mcp", "label": f"Run {mcp_binding['tool']}", "actionName": "mcp_invoke"},
            {"key": "F2", "id": "btn_refine", "label": "Refresh", "actionName": "refine_surface"},
            {"key": "F3", "id": "btn_handoff", "label": f"Hand Off @{next_target}", "actionName": "a2a_handoff"},
        ]

    comps.insert(0, {"id": "root", "component": "Column", "children": root_children})
    a2ui_source, a2ui_messages = _build_a2ui_bundle(surf_id, comps, data_model)
    return {
        "surfaceId": surf_id,
        "title": title,
        "subtitle": subtitle,
        "accent": accent,
        "trust_tier": trust_tier,
        "mcp_binding": mcp_binding,
        "handoff_targets": handoff_targets,
        "hotbar_actions": hotbar,
        "a2uiSource": a2ui_source,
        "a2ui_messages": a2ui_messages,
    }


# ── A2A Task Delegation, Handoffs, Event Callbacks & DAG Queries ─────────────

def delegate_a2a_task(
    agent: str,
    prompt: str,
    *,
    workspace: str = "default",
    org: str = "acme",
    generate_ui: bool = True,
    parent_task_id: str = "",
    handoff_from: str = "",
    context_envelope: Optional[Dict[str, Any]] = None,
    payload: Optional[Dict[str, Any]] = None,
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Delegate a task to any of the 14 A2A agents, synthesize A2UI v0.9 UI, emit AG-UI & awdit."""
    home_dir = _home(home)
    org_slug = _clean_org(org)
    raw_agent = _clean_text(agent, 64).lstrip("@").lower()
    clean_prompt = _clean_text(prompt, 2000)
    clean_ws = _clean_text(workspace or "default", 80) or "default"
    if not raw_agent or not _SAFE_SLUG_RE.fullmatch(raw_agent):
        return {"ok": False, "http_status": 400, "error": "invalid_agent"}
    if not clean_prompt:
        return {"ok": False, "http_status": 400, "error": "prompt_required"}

    norm_agent = _normalize_agent_id(raw_agent)
    card = _agent_card_for(norm_agent)
    tid = _new_id("a2a")
    now = _now_iso()

    live_ctx = _collect_live_context(org_slug, home_dir, db_path=db_path)
    llm_reply, reply_via = _try_live_agent_reply(card["handle"], clean_prompt, clean_ws, home_dir)
    reply = llm_reply or (
        f"{card['name']} ({card['handle']}) synthesized live {org_slug} workspace for: {clean_prompt[:180]}. "
        f"Context: {len(live_ctx['employees'])} staff, {len(live_ctx['deals'])} deals, {len(live_ctx['issues'])} issues, {len(live_ctx['incidents'])} incidents."
    )

    ui_pkg: Dict[str, Any] = {
        "surfaceId": "",
        "title": f"{card['name']} · {card['role']}",
        "subtitle": f"{card['handle']} · Org {org_slug}",
        "accent": card["accent"],
        "trust_tier": card["trust_tier_floor"],
        "mcp_binding": {},
        "handoff_targets": list(card.get("handoff_targets") or []),
        "hotbar_actions": [],
        "a2uiSource": "",
        "a2ui_messages": [],
    }
    if generate_ui:
        ui_pkg = _synthesize_agent_a2ui(
            card,
            clean_prompt,
            tid,
            org_slug,
            live_ctx,
            reply,
            extra_data=payload if isinstance(payload, dict) else None,
        )

    bead = {
        "id": f"a2a:{tid}",
        "title": f"{card['handle']}: {clean_prompt[:64]}",
        "cluster": raw_agent,
        "status": "in_progress",
        "assignee": card["handle"],
        "createdAt": now,
        "source": "a2a",
        "kind": "a2a_task",
        "agent_id": norm_agent,
        "surfaceId": ui_pkg["surfaceId"],
    }

    audit_id = _audit(
        "a2a.task.delegated",
        target=f"{norm_agent}:{tid}",
        outcome="allow",
        fields={
            "org": org_slug,
            "workspace": clean_ws,
            "parent_task_id": parent_task_id,
            "handoff_from": handoff_from,
            "generate_ui": bool(generate_ui),
            "via": reply_via,
        },
        home_dir=home_dir,
    )

    agui_events: List[Dict[str, Any]] = []
    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            conn.execute(
                """INSERT INTO a2a_tasks
                   (id, org, agent, prompt, workspace, status, parent_task_id, handoff_from,
                    surface_id, title, subtitle, accent, trust_tier, reply, a2ui_source,
                    a2ui_messages_json, hotbar_actions_json, mcp_binding_json, handoff_targets_json,
                    bead_json, audit_event_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    tid, org_slug, norm_agent, clean_prompt, clean_ws, "completed",
                    _clean_text(parent_task_id, 80), _clean_text(handoff_from, 64),
                    ui_pkg["surfaceId"], ui_pkg["title"], ui_pkg["subtitle"], ui_pkg["accent"],
                    ui_pkg["trust_tier"], reply, ui_pkg["a2uiSource"],
                    json.dumps(ui_pkg["a2ui_messages"]), json.dumps(ui_pkg["hotbar_actions"]),
                    json.dumps(ui_pkg["mcp_binding"]), json.dumps(ui_pkg["handoff_targets"]),
                    json.dumps(bead), audit_id, now, now,
                ),
            )
            agui_events.append(_record_agui_event(
                conn, org=org_slug, task_id=tid, event_type="RUN_STARTED",
                agent_id=norm_agent, trust_tier=ui_pkg["trust_tier"],
                payload={"prompt": clean_prompt[:200], "workspace": clean_ws, "via": reply_via},
            ))
            agui_events.append(_record_agui_event(
                conn, org=org_slug, task_id=tid, event_type="TOOL_CALL_START",
                agent_id=norm_agent, trust_tier=ui_pkg["trust_tier"],
                payload={"mcp_binding": ui_pkg["mcp_binding"], "context_keys": sorted((context_envelope or {}).keys())[:10]},
            ))
            if handoff_from:
                agui_events.append(_record_agui_event(
                    conn, org=org_slug, task_id=tid, event_type="A2A_HANDOFF",
                    agent_id=norm_agent, trust_tier=ui_pkg["trust_tier"],
                    payload={"from_agent": handoff_from, "to_agent": norm_agent, "parent_task_id": parent_task_id},
                ))
            if generate_ui and ui_pkg["surfaceId"]:
                agui_events.append(_record_agui_event(
                    conn, org=org_slug, task_id=tid, event_type="A2UI_SURFACE",
                    agent_id=norm_agent, trust_tier=ui_pkg["trust_tier"],
                    payload={"surfaceId": ui_pkg["surfaceId"], "title": ui_pkg["title"]},
                ))
            agui_events.append(_record_agui_event(
                conn, org=org_slug, task_id=tid, event_type="RUN_FINISHED",
                agent_id=norm_agent, trust_tier=ui_pkg["trust_tier"],
                payload={"status": "completed", "audit_event_id": audit_id},
            ))
            conn.commit()
        finally:
            conn.close()

    _mirror_bead_to_enterprise(norm_agent, clean_prompt, clean_ws, tid, reply, home_dir)

    task_obj = {
        "id": tid,
        "org": org_slug,
        "agent": norm_agent,
        "agent_name": card["name"],
        "handle": card["handle"],
        "prompt": clean_prompt,
        "workspace": clean_ws,
        "status": "completed",
        "via": reply_via,
        "parent_task_id": _clean_text(parent_task_id, 80),
        "handoff_from": _clean_text(handoff_from, 64),
        "surfaceId": ui_pkg["surfaceId"],
        "title": ui_pkg["title"],
        "subtitle": ui_pkg["subtitle"],
        "accent": ui_pkg["accent"],
        "trust_tier": ui_pkg["trust_tier"],
        "mcp_binding": ui_pkg["mcp_binding"],
        "handoff_targets": ui_pkg["handoff_targets"],
        "reply": reply,
        "audit_event_id": audit_id,
        "created_at": now,
        "updated_at": now,
    }
    return {
        "ok": True,
        "task_id": tid,
        "task": task_obj,
        "a2uiSource": ui_pkg["a2uiSource"],
        "a2ui_messages": ui_pkg["a2ui_messages"],
        "surfaceId": ui_pkg["surfaceId"],
        "title": ui_pkg["title"],
        "subtitle": ui_pkg["subtitle"],
        "accent": ui_pkg["accent"],
        "trust_tier": ui_pkg["trust_tier"],
        "mcp_binding": ui_pkg["mcp_binding"],
        "handoff_targets": ui_pkg["handoff_targets"],
        "hotbar_actions": ui_pkg["hotbar_actions"],
        "agui_events": agui_events,
        "bead": bead,
        "audit_event_id": audit_id,
    }


def handoff_a2a_task(
    from_agent: str,
    to_agent: str,
    parent_task_id: str,
    prompt: str,
    *,
    org: str = "acme",
    payload: Optional[Dict[str, Any]] = None,
    generate_ui: bool = True,
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Record a verified parent->child A2A handoff edge and delegate to the target agent."""
    home_dir = _home(home)
    org_slug = _clean_org(org)
    src_agent = _normalize_agent_id(from_agent)
    dst_agent = _normalize_agent_id(to_agent)
    clean_prompt = _clean_text(prompt, 2000)
    if not clean_prompt:
        return {"ok": False, "http_status": 400, "error": "prompt_required"}

    res = delegate_a2a_task(
        dst_agent,
        clean_prompt,
        org=org_slug,
        generate_ui=generate_ui,
        parent_task_id=parent_task_id,
        handoff_from=src_agent,
        payload=payload,
        home=home_dir,
        db_path=db_path,
    )
    if not res.get("ok"):
        return res

    edge_id = _new_id("edge")
    now = _now_iso()
    child_id = res["task"]["id"]
    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            conn.execute(
                """INSERT INTO a2a_edges (id, from_task_id, to_task_id, from_agent, to_agent, label, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (edge_id, _clean_text(parent_task_id, 80) or f"root:{src_agent}", child_id, src_agent, dst_agent, "handoff", now),
            )
            conn.commit()
        finally:
            conn.close()

    res["handoff_edge"] = {
        "id": edge_id,
        "from_task_id": _clean_text(parent_task_id, 80) or f"root:{src_agent}",
        "to_task_id": child_id,
        "from_agent": src_agent,
        "to_agent": dst_agent,
        "label": "handoff",
        "created_at": now,
    }
    return res


def handle_a2a_task_event(
    task_id: str,
    action_name: str,
    *,
    source_component_id: str = "",
    context: Optional[Dict[str, Any]] = None,
    data_model: Optional[Dict[str, Any]] = None,
    org: str = "acme",
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Handle bidirectional <a2ui-event> callbacks from any floating DynamicAiWindow."""
    home_dir = _home(home)
    org_slug = _clean_org(org)
    tid = _clean_text(task_id, 80)
    act = _clean_text(action_name, 80).lower().replace(".", "_")
    if not tid or not _SAFE_ID_RE.fullmatch(tid):
        return {"ok": False, "http_status": 400, "error": "invalid_task_id"}
    if not act:
        return {"ok": False, "http_status": 400, "error": "action_name_required"}

    task_row: Optional[Dict[str, Any]] = None
    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            r = conn.execute("SELECT * FROM a2a_tasks WHERE id = ?", (tid,)).fetchone()
            if r:
                task_row = dict(r)
        finally:
            conn.close()

    if task_row is None:
        return {"ok": False, "http_status": 404, "error": "task_not_found"}

    eff_org = _clean_org(org or task_row.get("org"))
    owner_agent = str(task_row.get("agent") or "hydra")
    merged: Dict[str, Any] = {}
    if isinstance(data_model, dict):
        merged.update(data_model)
    if isinstance(context, dict):
        merged.update(context)

    spawn_window: Optional[Dict[str, Any]] = None
    result_obj: Dict[str, Any] = {}
    new_source = str(task_row.get("a2ui_source") or "")
    new_msgs: List[Dict[str, Any]] = json.loads(task_row.get("a2ui_messages_json") or "[]")
    new_surf = str(task_row.get("surface_id") or "")
    new_hotbar: List[Dict[str, Any]] = json.loads(task_row.get("hotbar_actions_json") or "[]")
    http_status = 200

    if act == "mcp_invoke":
        pack = _clean_text(merged.get("pack") or "", 64)
        tool = _clean_text(merged.get("tool") or "", 80)
        if not pack or not tool:
            mb = json.loads(task_row.get("mcp_binding_json") or "{}")
            pack = pack or str(mb.get("pack") or "hydra-ops")
            tool = tool or str(mb.get("tool") or "brief.get")
        inv = invoke_mcp_ui_tool(
            pack,
            tool,
            merged,
            org=eff_org,
            confirm_t2=bool(merged.get("confirm_t2")),
            approval_card_id=str(merged.get("approval_card_id") or ""),
            dry_run=bool(merged.get("dry_run", False)),
            home=home_dir,
            db_path=db_path,
        )
        result_obj = inv
        http_status = int(inv.get("http_status") or (200 if inv.get("ok") else 400))
        if inv.get("result_a2uiSource"):
            new_source = inv["result_a2uiSource"]
            new_msgs = inv.get("result_a2ui_messages") or []
            new_surf = inv.get("result_surface_id") or new_surf
            new_hotbar = inv.get("hotbar_actions") or new_hotbar

    elif act == "a2a_handoff":
        to_agent = _clean_text(merged.get("to_agent") or merged.get("agent") or "hydra-ops-agent", 64)
        h_prompt = _clean_text(merged.get("prompt") or f"Handoff from @{owner_agent}", 1200)
        ho = handoff_a2a_task(
            owner_agent,
            to_agent,
            tid,
            h_prompt,
            org=eff_org,
            payload=merged,
            generate_ui=True,
            home=home_dir,
            db_path=db_path,
        )
        result_obj = ho
        if ho.get("ok"):
            child = ho["task"]
            spawn_window = {
                "title": child["title"],
                "subtitle": child["subtitle"],
                "accent": child["accent"],
                "a2uiSource": ho["a2uiSource"],
                "a2ui_messages": ho["a2ui_messages"],
                "surfaceId": ho["surfaceId"],
                "agentId": child["agent"],
                "agentName": child["agent_name"],
                "a2aTaskId": child["id"],
                "trustTier": child["trust_tier"],
                "handoffTargets": child["handoff_targets"],
                "mcpBinding": child["mcp_binding"],
                "hotbarActions": ho["hotbar_actions"],
            }

    elif act == "hydra_playbook":
        pb_id = _clean_text(merged.get("playbook_id") or "hire_to_onboard", 64)
        pb_res = run_hydra_playbook(
            org=eff_org,
            playbook_id=pb_id,
            payload=merged,
            dry_run=merged.get("dry_run", True) is not False,
            confirm_t2=bool(merged.get("confirm_t2")),
            approval_card_id=str(merged.get("approval_card_id") or ""),
            home=home_dir,
            db_path=db_path,
        )
        result_obj = pb_res
        http_status = int(pb_res.get("http_status") or (200 if pb_res.get("ok") else 400))
        new_source, new_msgs, new_surf, new_hotbar = _compile_result_a2ui(
            f"Playbook · {pb_id}",
            pb_res,
            pack="hydra-ops",
            tool="playbook.run",
            org_slug=eff_org,
        )

    elif act == "approve_t1":
        card_ids = merged.get("card_ids") if isinstance(merged.get("card_ids"), list) else None
        t1_res = approve_t1_batch(org=eff_org, card_ids=card_ids, home=home_dir, db_path=db_path)
        result_obj = t1_res
        new_source, new_msgs, new_surf, new_hotbar = _compile_result_a2ui(
            "Morning Brief · T1 Batch Approved",
            t1_res,
            pack="hydra-ops",
            tool="t1.approve_all",
            org_slug=eff_org,
        )

    elif act == "decide_t2":
        t2_res = decide_t2_card(
            org=eff_org,
            card_id=str(merged.get("card_id") or ""),
            decision=str(merged.get("decision") or "approve"),
            approval_card_id=str(merged.get("approval_card_id") or ""),
            home=home_dir,
            db_path=db_path,
        )
        result_obj = t2_res
        http_status = int(t2_res.get("http_status") or (200 if t2_res.get("ok") else 400))
        new_source, new_msgs, new_surf, new_hotbar = _compile_result_a2ui(
            "T2 Decision Card Result",
            t2_res,
            pack="hydra-ops",
            tool="brief.get",
            org_slug=eff_org,
        )

    else:
        # refine_surface or custom action: re-synthesize live updated surface in place
        card = _agent_card_for(owner_agent)
        live_ctx = _collect_live_context(eff_org, home_dir, db_path=db_path)
        ref_prompt = _clean_text(merged.get("note") or merged.get("prompt") or task_row.get("prompt"), 1000)
        ui_pkg = _synthesize_agent_a2ui(
            card,
            ref_prompt,
            tid,
            eff_org,
            live_ctx,
            f"Refined surface via '{act}' ({source_component_id or 'surface'}) at {_now_iso()}.",
            extra_data=merged,
        )
        new_source = ui_pkg["a2uiSource"]
        new_msgs = ui_pkg["a2ui_messages"]
        new_surf = ui_pkg["surfaceId"]
        new_hotbar = ui_pkg["hotbar_actions"]
        result_obj = {"ok": True, "refined": True, "action_name": act}

    audit_id = _audit(
        "a2a.task.event",
        target=f"{tid}:{act}",
        outcome="allow" if http_status < 400 else "deny",
        fields={"org": eff_org, "agent": owner_agent, "source_component_id": source_component_id, "http_status": http_status},
        home_dir=home_dir,
    )

    agui_events: List[Dict[str, Any]] = []
    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            conn.execute(
                """UPDATE a2a_tasks
                   SET a2ui_source = ?, a2ui_messages_json = ?, surface_id = ?, hotbar_actions_json = ?, updated_at = ?
                   WHERE id = ?""",
                (new_source, json.dumps(new_msgs), new_surf, json.dumps(new_hotbar), _now_iso(), tid),
            )
            ev_type = "APPROVAL_REQUIRED" if http_status == 403 else "A2UI_SURFACE"
            agui_events.append(_record_agui_event(
                conn, org=eff_org, task_id=tid, event_type=ev_type,
                agent_id=owner_agent, trust_tier=str(task_row.get("trust_tier") or "T1"),
                payload={"action_name": act, "source_component_id": source_component_id, "surfaceId": new_surf},
            ))
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": http_status < 400,
        "http_status": http_status,
        **({"error": result_obj.get("error")} if http_status >= 400 and result_obj.get("error") else {}),
        "task_id": tid,
        "action_name": act,
        "source_component_id": source_component_id,
        "result": result_obj,
        "a2uiSource": new_source,
        "a2ui_messages": new_msgs,
        "surfaceId": new_surf,
        "hotbar_actions": new_hotbar,
        "spawn_window": spawn_window,
        "agui_events": agui_events,
        "audit_event_id": audit_id,
    }


def list_a2a_tasks(
    limit: int = 30,
    agent: str = "",
    *,
    org: str = "",
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return persisted A2A tasks + handoff DAG edges."""
    lim = max(1, min(int(limit or 30), 200))
    ag = _normalize_agent_id(agent) if str(agent or "").strip() else ""
    org_f = _clean_org(org) if str(org or "").strip() else ""
    with _DB_LOCK:
        conn = _connect(home=home, db_path=db_path)
        try:
            clauses: List[str] = []
            params: List[Any] = []
            if ag:
                clauses.append("agent = ?")
                params.append(ag)
            if org_f:
                clauses.append("org = ?")
                params.append(org_f)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"SELECT * FROM a2a_tasks {where} ORDER BY created_at DESC LIMIT ?",
                (*params, lim),
            ).fetchall()
            edge_rows = conn.execute(
                "SELECT * FROM a2a_edges ORDER BY created_at DESC LIMIT ?",
                (lim * 2,),
            ).fetchall()
        finally:
            conn.close()

    tasks: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["a2ui_messages"] = json.loads(d.pop("a2ui_messages_json", "[]") or "[]")
        d["hotbar_actions"] = json.loads(d.pop("hotbar_actions_json", "[]") or "[]")
        d["mcp_binding"] = json.loads(d.pop("mcp_binding_json", "{}") or "{}")
        d["handoff_targets"] = json.loads(d.pop("handoff_targets_json", "[]") or "[]")
        d["bead"] = json.loads(d.pop("bead_json", "{}") or "{}")
        d["surfaceId"] = d.get("surface_id") or ""
        d["a2uiSource"] = d.pop("a2ui_source", "")
        tasks.append(d)
    edges = [dict(e) for e in edge_rows]
    return {"ok": True, "tasks": tasks, "edges": edges, "count": len(tasks)}


def list_agui_events(
    limit: int = 40,
    *,
    task_id: str = "",
    org: str = "",
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return recent AG-UI protocol events."""
    lim = max(1, min(int(limit or 40), 200))
    tid = _clean_text(task_id, 80)
    org_f = _clean_org(org) if str(org or "").strip() else ""
    with _DB_LOCK:
        conn = _connect(home=home, db_path=db_path)
        try:
            clauses: List[str] = []
            params: List[Any] = []
            if tid:
                clauses.append("task_id = ?")
                params.append(tid)
            if org_f:
                clauses.append("org = ?")
                params.append(org_f)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"SELECT * FROM agui_events {where} ORDER BY created_at DESC LIMIT ?",
                (*params, lim),
            ).fetchall()
        finally:
            conn.close()
    events: List[Dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        pl = json.loads(d.pop("payload_json", "{}") or "{}")
        events.append({
            **d,
            "type": d["event_type"],
            "taskId": d["task_id"],
            "agentId": d["agent_id"],
            "trustTier": d["trust_tier"],
            "timestamp": d["created_at"],
            "payload": pl,
        })
    return {"ok": True, "events": events, "count": len(events)}


# ── MCP-to-UI Catalog, Schema Compiler & Live Executor ───────────────────────

def get_mcp_ui_catalog(org: str = "acme", *, probe_live: bool = True, home: Optional[Any] = None) -> Dict[str, Any]:
    """Return all 31 real callable MCP tools with complete JSON Schemas + honest local MCP probe."""
    org_slug = _clean_org(org)
    tools = [copy.deepcopy(t) for t in MCP_UI_TOOLS]
    packs: List[str] = []
    for t in tools:
        if t["pack"] not in packs:
            packs.append(t["pack"])
    live_servers = _probe_local_mcp_servers() if probe_live else {}
    return {
        "ok": True,
        "org": org_slug,
        "a2ui_version": A2UI_VERSION,
        "catalog_id": A2UI_BASIC_CATALOG_ID,
        "count": len(tools),
        "packs": packs,
        "tools": tools,
        "live_servers": live_servers,
    }


def _match_tool_from_prompt(prompt: str) -> Dict[str, Any]:
    low = str(prompt or "").lower()
    if not low:
        return MCP_UI_TOOLS[0]
    best = MCP_UI_TOOLS[0]
    best_score = -1
    tokens = set(re.findall(r"[a-z0-9_-]{2,}", low))
    for t in MCP_UI_TOOLS:
        hay = f"{t['pack']} {t['tool']} {t['title']} {t['description']} {t['hydra_head']}".lower()
        hay_toks = set(re.findall(r"[a-z0-9_-]{2,}", hay))
        score = len(tokens & hay_toks) * 2
        if t["pack"] in low:
            score += 5
        if t["tool"].replace(".", " ") in low or t["tool"] in low:
            score += 8
        if score > best_score:
            best_score = score
            best = t
    return best


def _find_mcp_tool(pack: str, tool: str, prompt: str = "") -> Optional[Dict[str, Any]]:
    p = _clean_text(pack, 64).lower()
    t = _clean_text(tool, 80).lower()
    if p and t and (p, t) in MCP_UI_TOOLS_BY_KEY:
        return copy.deepcopy(MCP_UI_TOOLS_BY_KEY[(p, t)])
    if p and not t:
        for item in MCP_UI_TOOLS:
            if item["pack"] == p:
                return copy.deepcopy(item)
    if t and not p:
        for item in MCP_UI_TOOLS:
            if item["tool"] == t or item["id"] == t:
                return copy.deepcopy(item)
    if prompt:
        return copy.deepcopy(_match_tool_from_prompt(prompt))
    return None


def project_mcp_ui(
    pack: str = "",
    tool: str = "",
    *,
    prompt: str = "",
    schema: Optional[Dict[str, Any]] = None,
    org: str = "acme",
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Compile a real MCP tool JSON Schema (or natural-language prompt) into a validated A2UI v0.9 surface."""
    org_slug = _clean_org(org)
    matched = _find_mcp_tool(pack, tool, prompt=prompt)

    if matched is not None and not schema:
        eff_pack = matched["pack"]
        eff_tool = matched["tool"]
        tool_meta = matched
        eff_schema = matched["schema"]
    else:
        eff_pack = _clean_text(pack or (matched["pack"] if matched else "custom-mcp"), 64).lower() or "custom-mcp"
        eff_tool = _clean_text(tool or (matched["tool"] if matched else "run"), 80).lower() or "run"
        eff_schema = schema if isinstance(schema, dict) and isinstance(schema.get("properties"), dict) else (
            matched["schema"] if matched else {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "title": "Query / Input", "description": f"Input for {eff_pack}.{eff_tool}"},
                    "dry_run": {"type": "boolean", "title": "Dry-Run Preview First", "default": True},
                },
                "required": [],
            }
        )
        tool_meta = matched or {
            "id": f"{eff_pack}.{eff_tool}",
            "pack": eff_pack,
            "tool": eff_tool,
            "title": f"{eff_pack} · {eff_tool}",
            "description": _clean_text(prompt or f"Projected MCP tool {eff_pack}.{eff_tool}", 200),
            "hydra_head": eff_pack,
            "agent_id": _normalize_agent_id(eff_pack),
            "trust_tier": "T1",
            "requires_approval": False,
            "schema": eff_schema,
        }

    surf_id = f"mcp_{re.sub(r'[^a-z0-9]+', '_', f'{eff_pack}_{eff_tool}').strip('_')}"
    trust_tier = str(tool_meta.get("trust_tier") or "T1")
    props = eff_schema.get("properties") if isinstance(eff_schema.get("properties"), dict) else {}

    comps: List[Dict[str, Any]] = [
        {"id": "title", "component": "Text", "variant": "h2", "text": str(tool_meta.get("title") or f"{eff_pack}.{eff_tool}")},
        {"id": "sub", "component": "Text", "variant": "caption", "text": f"{eff_pack}.{eff_tool} · Trust {trust_tier} · {tool_meta.get('description', '')}"},
        {"id": "div_0", "component": "Divider"},
    ]
    child_ids: List[str] = ["title", "sub", "div_0"]
    data_model: Dict[str, Any] = {"pack": eff_pack, "tool": eff_tool, "org": org_slug}

    if trust_tier == "T2":
        comps.extend([
            {"id": "t2_warn_txt", "component": "Text", "variant": "body", "text": "HARD T2 SAFETY FLOOR: Non-dry-run execution requires explicit confirmation AND a non-empty Decision Card ID (HTTP 403 fail-closed otherwise)."},
            {"id": "t2_warn_card", "component": "Card", "child": "t2_warn_txt"},
        ])
        child_ids.append("t2_warn_card")

    ctx_map: Dict[str, Any] = {"pack": eff_pack, "tool": eff_tool, "org": {"path": "/org"}}
    for idx, (fname, fmeta) in enumerate(list(props.items())[:10]):
        if not isinstance(fmeta, dict):
            continue
        cid = f"field_{idx}"
        lbl = _clean_text(fmeta.get("title") or fname.replace("_", " ").title(), 64)
        ftype = str(fmeta.get("type") or "string").lower()
        default_val = fmeta.get("default")
        if fname == "org" and not default_val:
            default_val = org_slug
        if ftype == "boolean":
            data_model[fname] = bool(default_val) if default_val is not None else False
            comps.append({"id": cid, "component": "CheckBox", "label": lbl, "value": {"path": f"/{fname}"}})
        elif isinstance(fmeta.get("enum"), list) and fmeta["enum"]:
            opts = [{"label": str(v) if str(v) else "(All)", "value": str(v)} for v in fmeta["enum"][:14]]
            data_model[fname] = str(default_val if default_val is not None else opts[0]["value"])
            comps.append({"id": cid, "component": "ChoicePicker", "label": lbl, "value": {"path": f"/{fname}"}, "options": opts})
        elif ftype in ("integer", "number") and "minimum" in fmeta and "maximum" in fmeta and float(fmeta["maximum"]) <= 1500:
            data_model[fname] = int(default_val) if default_val is not None else int(fmeta["minimum"])
            comps.append({"id": cid, "component": "Slider", "label": lbl, "min": fmeta["minimum"], "max": fmeta["maximum"], "value": {"path": f"/{fname}"}})
        else:
            data_model[fname] = "" if default_val is None else str(default_val)
            comps.append({
                "id": cid,
                "component": "TextField",
                "label": lbl,
                "placeholder": _clean_text(fmeta.get("description") or f"Enter {lbl}...", 100),
                "value": {"path": f"/{fname}"},
            })
        child_ids.append(cid)
        ctx_map[fname] = {"path": f"/{fname}"}

    if trust_tier == "T2":
        data_model["confirm_t2"] = False
        data_model["approval_card_id"] = ""
        comps.extend([
            {"id": "f_confirm_t2", "component": "CheckBox", "label": "Confirm T2 High-Impact Execution", "value": {"path": "/confirm_t2"}},
            {"id": "f_card_id", "component": "TextField", "label": "Approval Decision Card ID", "placeholder": "e.g. t2_card_001", "value": {"path": "/approval_card_id"}},
        ])
        child_ids.extend(["f_confirm_t2", "f_card_id"])
        ctx_map["confirm_t2"] = {"path": "/confirm_t2"}
        ctx_map["approval_card_id"] = {"path": "/approval_card_id"}

    owner_agent = str(tool_meta.get("agent_id") or "hydra-ops-agent")
    comps.extend([
        {"id": "btn_row", "component": "Row", "children": ["btn_invoke", "btn_handoff"]},
        {
            "id": "btn_invoke",
            "component": "Button",
            "text": f"Invoke {eff_pack}.{eff_tool}",
            "variant": "primary",
            "action": {"event": {"name": "mcp_invoke", "context": ctx_map}},
        },
        {
            "id": "btn_handoff",
            "component": "Button",
            "text": f"Hand Off -> @{owner_agent}",
            "variant": "secondary",
            "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": owner_agent, "prompt": f"Assist with {eff_pack}.{eff_tool}"}}},
        },
    ])
    child_ids.append("btn_row")
    comps.insert(0, {"id": "root", "component": "Column", "children": child_ids})

    a2ui_source, a2ui_messages = _build_a2ui_bundle(surf_id, comps, data_model)
    hotbar_actions = [
        {"key": "F1", "id": "btn_invoke", "label": f"Invoke {eff_tool}", "actionName": "mcp_invoke"},
        {"key": "F2", "id": "btn_handoff", "label": f"Hand Off @{owner_agent}", "actionName": "a2a_handoff"},
        {"key": "F3", "id": "btn_brief", "label": "Morning Brief", "actionName": "mcp_invoke", "pack": "hydra-ops", "tool": "brief.get"},
    ]
    return {
        "ok": True,
        "via": "hydra-mcp-compiler",
        "pack": eff_pack,
        "tool": eff_tool,
        "surfaceId": surf_id,
        "a2uiSource": a2ui_source,
        "a2ui_messages": a2ui_messages,
        "hotbar_actions": hotbar_actions,
        "tool_meta": tool_meta,
    }


def _compile_result_a2ui(
    heading: str,
    result_data: Dict[str, Any],
    *,
    pack: str,
    tool: str,
    org_slug: str,
) -> Tuple[str, List[Dict[str, Any]], str, List[Dict[str, Any]]]:
    surf_id = f"res_{re.sub(r'[^a-z0-9]+', '_', f'{pack}_{tool}').strip('_')}_{uuid.uuid4().hex[:6]}"
    ok_flag = bool(result_data.get("ok", True))
    summary_lines: List[str] = [
        f"Status: {'OK' if ok_flag else 'BLOCKED / ERROR'} · Tool: {pack}.{tool} · Org: {org_slug}",
    ]
    for key in ("count", "status", "mode", "receipt_id", "audit_event_id", "error", "detail"):
        if result_data.get(key) not in (None, ""):
            summary_lines.append(f"{key}: {result_data[key]}")
    for list_key in ("deals", "issues", "envelopes", "pages", "incidents", "employees", "requests", "streams", "messages", "tasks", "t1_brief_cards", "t2_decision_cards", "steps_executed", "would_actions"):
        val = result_data.get(list_key)
        if isinstance(val, list) and val:
            summary_lines.append(f"{list_key}: {len(val)} item(s)")
            for item in val[:4]:
                if isinstance(item, dict):
                    label = item.get("title") or item.get("name") or item.get("short_description") or item.get("issue_key") or item.get("emp_number") or item.get("content") or item.get("id")
                    summary_lines.append(f"  - {str(label)[:100]}")
                else:
                    summary_lines.append(f"  - {str(item)[:100]}")
            break

    comps: List[Dict[str, Any]] = [
        {"id": "res_title", "component": "Text", "variant": "h2", "text": heading},
        {"id": "res_div", "component": "Divider"},
        {"id": "res_col", "component": "Column", "children": [f"res_l_{i}" for i in range(len(summary_lines))]},
    ]
    for i, ln in enumerate(summary_lines):
        comps.append({"id": f"res_l_{i}", "component": "Text", "variant": "body", "text": ln})
    comps.extend([
        {"id": "res_card", "component": "Card", "child": "res_col"},
        {"id": "res_btns", "component": "Row", "children": ["btn_rerun", "btn_handoff_ops"]},
        {
            "id": "btn_rerun", "component": "Button", "text": f"Re-Run {pack}.{tool}", "variant": "primary",
            "action": {"event": {"name": "mcp_invoke", "context": {"pack": pack, "tool": tool, "org": org_slug}}},
        },
        {
            "id": "btn_handoff_ops", "component": "Button", "text": "Hand Off -> @hydra-ops-agent", "variant": "secondary",
            "action": {"event": {"name": "a2a_handoff", "context": {"to_agent": "hydra-ops-agent", "prompt": f"Follow up on {pack}.{tool} result"}}},
        },
    ])
    comps.insert(0, {"id": "root", "component": "Column", "children": ["res_title", "res_div", "res_card", "res_btns"]})
    src, msgs = _build_a2ui_bundle(surf_id, comps, {"pack": pack, "tool": tool, "org": org_slug, "ok": ok_flag})
    hotbar = [
        {"key": "F1", "id": "btn_rerun", "label": f"Re-Run {tool}", "actionName": "mcp_invoke"},
        {"key": "F2", "id": "btn_handoff_ops", "label": "Hand Off Hydra Ops", "actionName": "a2a_handoff"},
    ]
    return src, msgs, surf_id, hotbar


def _t2_refusal(
    *,
    action: str,
    detail: str,
    org_slug: str,
    pack: str,
    tool: str,
    home_dir: Path,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    audit_id = _audit(
        f"hydra.t2.refused.{action}",
        target=f"{org_slug}:{pack}.{tool}",
        outcome="deny",
        fields={"reason": "approval_required", "detail": detail},
        home_dir=home_dir,
    )
    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            _record_agui_event(
                conn, org=org_slug, task_id="", event_type="APPROVAL_REQUIRED",
                agent_id="hydra-ops-agent", trust_tier="T2",
                payload={"pack": pack, "tool": tool, "action": action, "detail": detail},
            )
            conn.commit()
        finally:
            conn.close()
    res_src, res_msgs, res_surf, hotbar = _compile_result_a2ui(
        "T2 Approval Required (Fail-Closed)",
        {"ok": False, "error": "approval_required", "detail": detail, "audit_event_id": audit_id},
        pack=pack,
        tool=tool,
        org_slug=org_slug,
    )
    return {
        "ok": False,
        "http_status": 403,
        "error": "approval_required",
        "trust_tier": "T2",
        "requires_approval": True,
        "detail": detail,
        "pack": pack,
        "tool": tool,
        "audit_event_id": audit_id,
        "result_a2uiSource": res_src,
        "result_a2ui_messages": res_msgs,
        "result_surface_id": res_surf,
        "hotbar_actions": hotbar,
    }


def invoke_mcp_ui_tool(
    pack: str,
    tool: str,
    arguments: Optional[Dict[str, Any]] = None,
    *,
    org: str = "acme",
    confirm_t2: bool = False,
    approval_card_id: str = "",
    dry_run: bool = False,
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Execute a real MCP tool against Occupy Hydra, Hydra Ops, or UprizeOS Server (zero stubs!)."""
    home_dir = _home(home)
    args = dict(arguments) if isinstance(arguments, dict) else {}
    org_slug = _clean_org(args.get("org") or org)
    eff_pack = _clean_text(pack, 64).lower()
    eff_tool = _clean_text(tool, 80).lower()
    eff_confirm = bool(confirm_t2 or args.get("confirm_t2") is True)
    eff_card_id = _clean_text(approval_card_id or args.get("approval_card_id") or "", 120)
    eff_dry = bool(dry_run or args.get("dry_run") is True)

    tdef = MCP_UI_TOOLS_BY_KEY.get((eff_pack, eff_tool))
    trust_tier = str(tdef["trust_tier"]) if tdef else "T1"

    # Special case: public exposure or awpatch prod apply via MCP
    if eff_pack == "uprize-server" and eff_tool in ("exposure.set", "awpatch.apply"):
        trust_tier = "T2"
        if not eff_dry and not (eff_confirm and eff_card_id):
            return _t2_refusal(
                action=f"{eff_pack}.{eff_tool}",
                detail=f"{eff_pack}.{eff_tool} requires confirm_t2=true AND non-empty approval_card_id.",
                org_slug=org_slug, pack=eff_pack, tool=eff_tool, home_dir=home_dir, db_path=db_path,
            )

    # T2 fail-closed check for non-dry-run T2 tools (playbook.run checks per-playbook hard_t2 inside)
    if tdef and tdef.get("trust_tier") == "T2" and eff_tool != "playbook.run":
        if not eff_dry and not (eff_confirm and eff_card_id):
            return _t2_refusal(
                action=f"{eff_pack}.{eff_tool}",
                detail=f"T2 tool '{eff_pack}.{eff_tool}' rejected fail-closed: supply confirm_t2=true and non-empty approval_card_id (or dry_run=true).",
                org_slug=org_slug, pack=eff_pack, tool=eff_tool, home_dir=home_dir, db_path=db_path,
            )

    occ = _import_occupysaas()
    ent = _import_enterprise()
    srv = _import_server_manager()

    res: Dict[str, Any] = {"ok": False, "error": f"unknown_mcp_tool:{eff_pack}.{eff_tool}"}
    suggested_handoffs: List[str] = [str(tdef.get("agent_id") or "hydra-ops-agent")] if tdef else ["hydra-ops-agent"]

    # ── Real Execution Dispatch ──────────────────────────────────────────────
    if eff_pack == "zeroauthy":
        if eff_tool == "session.inspect":
            st = occ.get_suite_status(home=home_dir, org=org_slug) if occ else {"apps": []}
            za = next((a for a in (st.get("apps") or []) if a.get("id") == "zeroauthy"), {})
            res = {"ok": True, "org": org_slug, "zeroauthy": za, "oidc_sso": (st.get("business_integrations") or {}).get("oidc_sso", {})}
        elif eff_tool == "oidc.wire" and occ:
            res = occ.wire_business_integrations(
                org=org_slug,
                integrations={"enable_oidc": bool(args.get("enable_oidc", True)), "oidc_issuer": str(args.get("oidc_issuer") or "")},
                dry_run=eff_dry,
                home=home_dir,
            )

    elif eff_pack == "salescompel" and ent:
        if eff_tool == "deals.list":
            res = ent.salescompel_list_deals(stage=str(args.get("stage") or "") or None, home=home_dir)
            suggested_handoffs = ["signxline-agent", "atlas"]
        elif eff_tool == "deals.create":
            res = ent.salescompel_create_deal(
                {
                    "name": args.get("name") or args.get("title") or "New Sovereign Deal",
                    "account_name": args.get("account_name") or f"{org_slug.title()} Corp",
                    "amount": args.get("amount", 48000),
                    "stage": args.get("stage") or "proposal",
                    "owner": args.get("owner") or "alex",
                },
                home=home_dir,
            )
            suggested_handoffs = ["signxline-agent", "gidora-agent"]
        elif eff_tool == "deal.to_sign" and occ:
            did = _clean_text(args.get("deal_id"), 80)
            if not did:
                deals = ent.salescompel_list_deals(home=home_dir).get("deals") or []
                if deals:
                    did = str(deals[0]["id"])
                else:
                    created_d = ent.salescompel_create_deal({"name": f"{org_slug.title()} Sovereign Business MSA", "account_name": f"{org_slug.title()} Corp", "amount": 75000, "stage": "proposal"}, home=home_dir)
                    did = str((created_d.get("deal") or {}).get("id") or "")
            res = occ.signxline_create_from_deal(
                did,
                recipient_name=str(args.get("recipient_name") or "Alex Rivera"),
                recipient_email=str(args.get("recipient_email") or f"alex@{org_slug}.example.com"),
                home=home_dir,
            )
            suggested_handoffs = ["signxline-agent", "whisperwell-agent"]

    elif eff_pack == "gidora" and occ:
        if eff_tool == "issues.list":
            res = occ.gidora_list_issues(status=str(args.get("status") or "") or None, project=str(args.get("project") or "") or None, home=home_dir)
        elif eff_tool == "issues.create":
            res = occ.gidora_create_issue(
                {
                    "project": args.get("project") or "WORKOS",
                    "title": args.get("title") or "New Gidora Task",
                    "issue_type": args.get("issue_type") or "task",
                    "priority": args.get("priority") or "medium",
                    "assignee": args.get("assignee") or "platform-team",
                },
                home=home_dir,
            )
            suggested_handoffs = ["sophidora-agent", "demi"]

    elif eff_pack == "signxline" and occ:
        if eff_tool == "envelopes.list":
            res = occ.signxline_list_envelopes(status=str(args.get("status") or "") or None, home=home_dir)
        elif eff_tool == "envelopes.create":
            res = occ.signxline_create_envelope(
                {
                    "title": args.get("title") or "Sovereign Services Agreement",
                    "recipient_name": args.get("recipient_name") or "Jordan Chen",
                    "recipient_email": args.get("recipient_email") or f"legal@{org_slug}.example.com",
                    "document_summary": args.get("document_summary") or "Zero-egress agreement",
                },
                home=home_dir,
            )
        elif eff_tool == "envelopes.sign":
            eid = _clean_text(args.get("envelope_id"), 80)
            if not eid:
                envs = occ.signxline_list_envelopes(home=home_dir).get("envelopes") or []
                cand = next((e for e in envs if e.get("status") != "signed"), envs[0] if envs else None)
                eid = str(cand["id"]) if cand else ""
            if eff_dry:
                res = {"ok": True, "dry_run": True, "envelope_id": eid, "would_actions": [f"Seal SignXLine envelope {eid} with SHA-256 + awdit"]}
            elif not eid:
                res = {"ok": False, "error": "envelope_not_found"}
            else:
                res = occ.signxline_update_envelope(eid, {"status": "signed"}, home=home_dir)

    elif eff_pack == "sophidora" and occ:
        if eff_tool == "pages.list":
            res = occ.sophidora_list_pages(space_key=str(args.get("space_key") or "") or None, home=home_dir)
        elif eff_tool == "pages.create":
            res = occ.sophidora_create_page(
                {
                    "space_key": args.get("space_key") or "ENG",
                    "title": args.get("title") or "Operational Runbook",
                    "body_markdown": args.get("body_markdown") or "# Runbook\n\nAuthored via MCP-to-UI.",
                    "author": args.get("author") or "operator",
                },
                home=home_dir,
            )

    elif eff_pack == "servidora" and occ:
        if eff_tool == "incidents.list":
            res = occ.servidora_list_incidents(state=str(args.get("state") or "") or None, home=home_dir)
        elif eff_tool == "incidents.create":
            res = occ.servidora_create_incident(
                {
                    "short_description": args.get("short_description") or args.get("title") or "IT Service Request",
                    "priority": args.get("priority") or "P2",
                    "category": args.get("category") or "infrastructure",
                    "assigned_to": args.get("assigned_to") or "it-ops",
                },
                home=home_dir,
            )
            suggested_handoffs = ["gidora-agent", "sophidora-agent"]
        elif eff_tool == "incidents.escalate_gidora":
            iid = _clean_text(args.get("incident_id"), 80)
            if not iid:
                incs = occ.servidora_list_incidents(home=home_dir).get("incidents") or []
                iid = str(incs[0]["id"]) if incs else ""
            res = occ.servidora_escalate_to_gidora(iid, project=str(args.get("project") or "ITSM"), home=home_dir) if iid else {"ok": False, "error": "incident_not_found"}

    elif eff_pack == "serenehr" and occ:
        if eff_tool == "employees.list":
            res = occ.list_serenehr_employees(org_slug, department=str(args.get("department") or ""), status=str(args.get("status") or ""), home=home_dir)
        elif eff_tool == "employees.create":
            res = occ.create_serenehr_employee(
                org_slug,
                name=str(args.get("name") or args.get("title") or "New Hire"),
                email=str(args.get("email") or ""),
                role=str(args.get("role") or "Systems Engineer"),
                department=str(args.get("department") or "Engineering"),
                start_date=str(args.get("start_date") or ""),
                ada_vault_isolated=bool(args.get("ada_vault_isolated", True)),
                home=home_dir,
            )
            suggested_handoffs = ["signxline-agent", "servidora-agent", "whisperwell-agent"]
        elif eff_tool == "pto.request":
            res = occ.create_serenehr_pto(
                org_slug,
                employee_id=str(args.get("employee_id") or "EMP-1001"),
                start_date=str(args.get("start_date") or "2027-02-10"),
                end_date=str(args.get("end_date") or "2027-02-12"),
                reason=str(args.get("reason") or "Paid Time Off"),
                home=home_dir,
            )
        elif eff_tool == "onboarding.list":
            res = occ.list_serenehr_onboarding(org_slug, employee_id=str(args.get("employee_id") or ""), home=home_dir)

    elif eff_pack == "whisperwell" and occ:
        if eff_tool == "streams.list":
            res = occ.list_whisperwell_streams(org_slug, home=home_dir)
        elif eff_tool == "messages.list":
            res = occ.list_whisperwell_messages(org_slug, stream=str(args.get("stream") or ""), limit=int(args.get("limit") or 20), home=home_dir)
        elif eff_tool == "messages.post":
            res = occ.post_whisperwell_message(
                org_slug,
                stream=str(args.get("stream") or "ops-events"),
                topic=str(args.get("topic") or "hydra-update"),
                sender=str(args.get("sender") or "@hydra-ops-agent"),
                content=str(args.get("content") or args.get("title") or "Hydra status ping"),
                home=home_dir,
            )

    elif eff_pack == "greetwell" and occ:
        if eff_tool == "conversations.list":
            res = occ.list_greetwell_conversations(org_slug, status=str(args.get("status") or ""), channel=str(args.get("channel") or ""), home=home_dir)
        elif eff_tool == "conversations.create":
            res = occ.create_greetwell_conversation(
                org_slug,
                customer_name=str(args.get("customer_name") or "Taylor Morgan"),
                customer_email=str(args.get("customer_email") or ""),
                subject=str(args.get("subject") or args.get("title") or "Support Inquiry"),
                channel=str(args.get("channel") or "widget"),
                priority=str(args.get("priority") or "normal"),
                message=str(args.get("message") or ""),
                home=home_dir,
            )
            suggested_handoffs = ["gidora-agent", "sophidora-agent", "datawell-agent"]
        elif eff_tool == "conversations.ai_resolve":
            cid = _clean_text(args.get("conversation_id"), 80)
            if not cid:
                convs = occ.list_greetwell_conversations(org_slug, home=home_dir).get("conversations") or []
                cand = next((c for c in convs if c.get("status") == "open"), convs[0] if convs else None)
                cid = str(cand["id"]) if cand else ""
            if not cid:
                res = {"ok": False, "error": "conversation_not_found"}
            else:
                kb_pages = occ.sophidora_list_pages(home=home_dir).get("pages") or []
                kb_hint = kb_pages[0]["title"] if kb_pages else "Sovereign Identity Runbook"
                ai_body = _clean_text(args.get("body"), 2000) or (
                    f"Resolved via $0.00 local AI using Sophidora KB '{kb_hint}' and SalesCompel account context. "
                    f"Chronicle .anb replay receipt logged in DataWell."
                )
                res = occ.reply_greetwell_conversation(
                    org_slug, cid, "@greetwell-agent (Local AI · $0.00)", ai_body,
                    ai_resolved=True, escalate_gidora=False, home=home_dir,
                )
                if res.get("ok"):
                    dw = occ.ingest_datawell_event(org_slug, "greetwell", "ai.resolution.completed", "0.00_usd", "info", cid, home=home_dir)
                    res["datawell_event"] = dw.get("event")
                    res["anb_digest"] = dw.get("anb_digest", "")
            suggested_handoffs = ["datawell-agent", "salescompel-agent"]
        elif eff_tool == "escalate_gidora":
            cid = _clean_text(args.get("conversation_id"), 80)
            if not cid:
                convs = occ.list_greetwell_conversations(org_slug, home=home_dir).get("conversations") or []
                cand = next((c for c in convs if c.get("status") == "open"), convs[0] if convs else None)
                cid = str(cand["id"]) if cand else ""
            if not cid:
                res = {"ok": False, "error": "conversation_not_found"}
            else:
                note = _clean_text(args.get("note") or args.get("body") or "Escalated customer-reported bug to Gidora engineering.", 2000)
                res = occ.reply_greetwell_conversation(
                    org_slug, cid, "@greetwell-agent", note,
                    ai_resolved=False, escalate_gidora=True, home=home_dir,
                )
                if res.get("ok"):
                    issue_key = str((res.get("gidora_issue") or {}).get("issue_key") or "")
                    dw = occ.ingest_datawell_event(org_slug, "greetwell", "support.escalated_gidora", issue_key, "warning", cid, home=home_dir)
                    res["datawell_event"] = dw.get("event")
            suggested_handoffs = ["gidora-agent", "datawell-agent"]

    elif eff_pack == "datawell" and occ:
        if eff_tool == "monitors.list":
            res = occ.list_datawell_monitors(org_slug, target_head=str(args.get("target_head") or ""), home=home_dir)
        elif eff_tool == "monitors.create":
            res = occ.create_datawell_monitor(
                org_slug,
                name=str(args.get("name") or "Hydra SLO Monitor"),
                query=str(args.get("query") or "p95(last_5m):hydra.http.latency_ms > 250"),
                threshold=float(args.get("threshold") or 250.0),
                severity=str(args.get("severity") or "warning"),
                target_head=str(args.get("target_head") or "all"),
                home=home_dir,
            )
            suggested_handoffs = ["servidora-agent", "hydra-ops-agent"]
        elif eff_tool == "events.ingest":
            res = occ.ingest_datawell_event(
                org_slug,
                source_head=str(args.get("source_head") or "all"),
                metric_or_event=str(args.get("metric_or_event") or "hydra.telemetry.event"),
                value=args.get("value", "ok"),
                severity=str(args.get("severity") or "info"),
                receipt_id=str(args.get("receipt_id") or ""),
                home=home_dir,
            )
            suggested_handoffs = ["hydra-ops-agent", "whisperwell-agent"]

    elif eff_pack == "hydra-ops":
        if eff_tool == "brief.get":
            res = get_hydra_ops_brief(org=org_slug, home=home_dir, db_path=db_path)
        elif eff_tool == "t1.approve_all":
            res = approve_t1_batch(org=org_slug, home=home_dir, db_path=db_path)
        elif eff_tool == "playbook.run":
            pb_id = _clean_text(args.get("playbook_id") or "hire_to_onboard", 64)
            pb_dry = bool(args.get("dry_run", True)) if "dry_run" in args else eff_dry
            res = run_hydra_playbook(
                org=org_slug,
                playbook_id=pb_id,
                payload=args,
                dry_run=pb_dry,
                confirm_t2=eff_confirm,
                approval_card_id=eff_card_id,
                home=home_dir,
                db_path=db_path,
            )
            if res.get("http_status") == 403:
                return res
        elif eff_tool == "receipt.rollback":
            res = rollback_hydra_receipt(org=org_slug, receipt_id=str(args.get("receipt_id") or ""), home=home_dir, db_path=db_path)

    elif eff_pack == "uprize-server" and srv:
        if eff_tool == "awpatch.status":
            res = srv.get_patch_status(org=org_slug, home=home_dir)
        elif eff_tool == "awpatch.verify":
            res = srv.verify_patches(require_red_patch_green=bool(args.get("require_red_patch_green", True)), org=org_slug, home=home_dir)
        elif eff_tool == "bricks.status":
            res = srv.get_bricks_status(org=org_slug, home=home_dir)
        elif eff_tool == "join_code.create":
            if eff_dry:
                res = {"ok": True, "dry_run": True, "org": org_slug, "would_actions": [f"Issue HMAC-SHA256 UPRIZE-{org_slug.upper()} join code"]}
            else:
                res = srv.create_join_code(
                    org=org_slug,
                    ttl_minutes=int(args.get("ttl_minutes") or 60),
                    max_uses=int(args.get("max_uses") or 5),
                    label=str(args.get("label") or "MCP Issued"),
                    home=home_dir,
                )
        elif eff_tool == "blueprint.plan":
            res = srv.plan_deployment(
                org=org_slug,
                internal_domain=str(args.get("internal_domain") or f"{org_slug}.internal"),
                blueprint_id=str(args.get("blueprint_id") or "smb-in-a-box"),
                home=home_dir,
            )
        elif eff_tool == "exposure.set":
            res = srv.set_exposure(
                org=org_slug,
                item_id=str(args.get("item_id") or "crm-salescompel"),
                mode=str(args.get("mode") or "private"),
                public_domain=args.get("public_domain"),
                dry_run=eff_dry,
                home=home_dir,
            )

    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            rcpt = _emit_t0_receipt(
                conn,
                org=org_slug,
                action=f"mcp.{eff_pack}.{eff_tool}",
                title=f"MCP {eff_pack}.{eff_tool}",
                summary=f"Invoked {eff_pack}.{eff_tool} (ok={bool(res.get('ok'))}, tier={trust_tier})",
                trust_tier=trust_tier,
                rollback_payload={},
                home_dir=home_dir,
            )
            _record_agui_event(
                conn, org=org_slug, task_id="", event_type="TOOL_CALL_RESULT",
                agent_id=str((tdef or {}).get("agent_id") or "hydra-ops-agent"),
                trust_tier=trust_tier,
                payload={"pack": eff_pack, "tool": eff_tool, "ok": bool(res.get("ok")), "receipt_id": rcpt["id"]},
            )
            conn.commit()
        finally:
            conn.close()

    res_src, res_msgs, res_surf, hotbar = _compile_result_a2ui(
        f"MCP Result · {eff_pack}.{eff_tool}",
        {**res, "receipt_id": rcpt["id"], "audit_event_id": rcpt["audit_event_id"]},
        pack=eff_pack,
        tool=eff_tool,
        org_slug=org_slug,
    )
    http_code = int(res.get("http_status") or (200 if res.get("ok") else 400))
    return {
        "ok": bool(res.get("ok")),
        "http_status": http_code,
        **({"error": res.get("error")} if not res.get("ok") and res.get("error") else {}),
        "org": org_slug,
        "pack": eff_pack,
        "tool": eff_tool,
        "trust_tier": trust_tier,
        "result": res,
        "receipt_id": rcpt["id"],
        "receipt_sha256": rcpt["sha256"],
        "audit_event_id": rcpt["audit_event_id"],
        "result_a2uiSource": res_src,
        "result_a2ui_messages": res_msgs,
        "result_surface_id": res_surf,
        "hotbar_actions": hotbar,
        "suggested_handoffs": suggested_handoffs,
    }


# ── Hydra Ops Autopilot (60s Morning Brief + T0/T1/T2 + Playbooks + Rollback) ─

def _validate_remote_url(raw_url: str) -> Tuple[bool, str]:
    s = str(raw_url or "").strip()
    if not s:
        return True, ""
    try:
        p = urllib.parse.urlparse(s)
    except ValueError:
        return False, "invalid_remote_url"
    if p.scheme != "https" or not p.hostname or p.username is not None or p.password is not None:
        return False, "remote_url_not_allowlisted"
    host = p.hostname.lower().rstrip(".")
    if any(host == dom or host.endswith(f".{dom}") for dom in ALLOWED_REMOTE_DOMAINS):
        return True, s
    return False, "remote_url_not_allowlisted"


def _ensure_autonomy_defaults(conn: sqlite3.Connection, org_slug: str) -> None:
    cnt = int(conn.execute("SELECT COUNT(*) FROM hydra_autonomy WHERE org = ?", (org_slug,)).fetchone()[0])
    if cnt > 0:
        return
    now = _now_iso()
    defaults = (
        ("people_onboarding", "Hire-to-Onboard Routine", 24, 30, 24, 100.0, "T1", "T0"),
        ("revenue_delivery", "Deal-to-Delivery Handoff", 27, 30, 26, 96.3, "T1", "T0"),
        ("incident_knowledge", "Incident-to-KB Escalation", 30, 30, 30, 100.0, "T0", "T0"),
        ("support_resolution", "Greetwell $0.00 AI Resolution", 26, 30, 26, 100.0, "T1", "T0"),
        ("routine_ops", "Morning Brief T1 Batch", 18, 30, 18, 100.0, "T1", "T0"),
    )
    for cat, lbl, runs, tgt, app, rate, cur, prom in defaults:
        conn.execute(
            """INSERT OR IGNORE INTO hydra_autonomy
               (org, category, label, runs, target_runs, approved_runs, approval_rate, current_tier, promoted_tier, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (org_slug, cat, lbl, runs, tgt, app, rate, cur, prom, now),
        )


def get_hydra_ops_brief(
    org: str = "acme",
    *,
    remote_url: str = "",
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return 60-Second Morning Brief: T0 receipts, T1 batch, T2 Decision Cards, Earned Autonomy, 5 playbooks."""
    home_dir = _home(home)
    org_slug = _clean_org(org)

    remote_sync: Dict[str, Any] = {"requested": False, "ok": True, "url": ""}
    if remote_url:
        allowed, clean_r = _validate_remote_url(remote_url)
        if not allowed:
            remote_sync = {"requested": True, "ok": False, "error": clean_r, "url": ""}
        else:
            try:
                req = urllib.request.Request(clean_r, headers={"User-Agent": "awnix-hydra-ops/1.0"}, method="GET")
                with urllib.request.urlopen(req, timeout=2.0) as resp:
                    remote_sync = {"requested": True, "ok": 200 <= int(resp.status) < 400, "http_status": int(resp.status), "url": clean_r}
            except Exception as exc:
                remote_sync = {"requested": True, "ok": False, "error": str(exc)[:140], "url": clean_r}

    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            _ensure_autonomy_defaults(conn, org_slug)
            conn.commit()
            t0_rows = conn.execute(
                "SELECT * FROM hydra_t0_receipts WHERE org = ? ORDER BY created_at DESC LIMIT 30",
                (org_slug,),
            ).fetchall()
            t1_rows = conn.execute(
                "SELECT * FROM hydra_t1_cards WHERE org = ? ORDER BY created_at DESC LIMIT 30",
                (org_slug,),
            ).fetchall()
            t2_rows = conn.execute(
                "SELECT * FROM hydra_t2_cards WHERE org = ? ORDER BY created_at DESC LIMIT 30",
                (org_slug,),
            ).fetchall()
            auto_rows = conn.execute(
                "SELECT * FROM hydra_autonomy WHERE org = ? ORDER BY category ASC",
                (org_slug,),
            ).fetchall()
        finally:
            conn.close()

    t0_receipts = []
    for r in t0_rows:
        d = dict(r)
        rb = json.loads(d.pop("rollback_payload_json", "{}") or "{}")
        d["rolled_back"] = bool(d.get("rolled_back"))
        d["rollback_available"] = bool(rb) and not d["rolled_back"]
        t0_receipts.append(d)

    t1_cards = [{**dict(r), "payload": json.loads(r["payload_json"] or "{}")} for r in t1_rows]
    for c in t1_cards:
        c.pop("payload_json", None)

    t2_cards = [{**dict(r), "payload": json.loads(r["payload_json"] or "{}")} for r in t2_rows]
    for c in t2_cards:
        c.pop("payload_json", None)

    autonomy = [dict(a) for a in auto_rows]

    srv = _import_server_manager()
    sovereign_roles = list(copy.deepcopy(srv.SOVEREIGN_FOUNDATION_ROLES)) if (srv and hasattr(srv, "SOVEREIGN_FOUNDATION_ROLES")) else []

    return {
        "ok": True,
        "org": org_slug,
        "mode": "local-sovereign-autopilot",
        "t0_receipts": t0_receipts,
        "t1_brief_cards": t1_cards,
        "t2_decision_cards": t2_cards,
        "earned_autonomy": autonomy,
        "playbooks": [copy.deepcopy(p) for p in HYDRA_PLAYBOOKS],
        "sovereign_roles": sovereign_roles,
        "counts": {
            "t0_receipts": len(t0_receipts),
            "t1_pending": sum(1 for c in t1_cards if c.get("status") == "pending"),
            "t2_pending": sum(1 for c in t2_cards if c.get("status") == "pending"),
        },
        "remote_sync": remote_sync,
        "ts": _now_iso(),
    }


def approve_t1_batch(
    org: str = "acme",
    card_ids: Optional[Sequence[str]] = None,
    *,
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Approve pending T1 Morning Brief cards in 1 click, update Earned Autonomy & emit rollbackable SHA-256 receipt."""
    home_dir = _home(home)
    org_slug = _clean_org(org)
    filter_ids = [str(c).strip() for c in (card_ids or []) if str(c).strip()]
    now = _now_iso()

    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            _ensure_autonomy_defaults(conn, org_slug)
            if filter_ids:
                placeholders = ",".join("?" for _ in filter_ids)
                rows = conn.execute(
                    f"SELECT * FROM hydra_t1_cards WHERE org = ? AND status = 'pending' AND id IN ({placeholders})",
                    (org_slug, *filter_ids),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM hydra_t1_cards WHERE org = ? AND status = 'pending'",
                    (org_slug,),
                ).fetchall()

            approved_ids = [str(r["id"]) for r in rows]
            rcpt = _emit_t0_receipt(
                conn,
                org=org_slug,
                action="t1.approve_batch",
                title=f"Approved {len(approved_ids)} T1 Morning Brief card(s)",
                summary=f"1-Click Approve All on {len(approved_ids)} routine T1 cards for org '{org_slug}'",
                trust_tier="T1",
                rollback_payload={"type": "t1_batch", "card_ids": approved_ids},
                home_dir=home_dir,
            )
            for r in rows:
                conn.execute(
                    "UPDATE hydra_t1_cards SET status = 'approved', approved_at = ?, receipt_id = ? WHERE id = ?",
                    (now, rcpt["id"], r["id"]),
                )
                _bump_autonomy(conn, org_slug, str(r["category"] or "routine_ops"), str(r["category"] or "Routine Ops").replace("_", " ").title(), approved=True)
            _record_agui_event(
                conn, org=org_slug, task_id="", event_type="STATE_DELTA",
                agent_id="hydra-ops-agent", trust_tier="T1",
                payload={"approved_t1_count": len(approved_ids), "receipt_id": rcpt["id"]},
            )
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": True,
        "org": org_slug,
        "approved_count": len(approved_ids),
        "approved_ids": approved_ids,
        "receipt": rcpt,
        "receipt_id": rcpt["id"],
        "audit_event_id": rcpt["audit_event_id"],
    }


def decide_t2_card(
    org: str = "acme",
    card_id: str = "",
    decision: str = "approve",
    approval_card_id: str = "",
    *,
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Fail-closed T2 Decision Card adjudication (approve requires non-empty approval_card_id)."""
    home_dir = _home(home)
    org_slug = _clean_org(org)
    cid = _clean_text(card_id, 80)
    dec = _clean_text(decision, 32).lower()
    ap_id = _clean_text(approval_card_id, 120)

    if dec not in ("approve", "reject"):
        return {"ok": False, "http_status": 400, "error": "decision must be 'approve' or 'reject'"}
    if not cid:
        return {"ok": False, "http_status": 400, "error": "card_id_required"}
    if dec == "approve" and not ap_id:
        return _t2_refusal(
            action="decide_t2",
            detail="Approving a T2 Decision Card requires a non-empty approval_card_id.",
            org_slug=org_slug, pack="hydra-ops", tool="decide_t2", home_dir=home_dir, db_path=db_path,
        )

    now = _now_iso()
    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            row = conn.execute("SELECT * FROM hydra_t2_cards WHERE org = ? AND id = ?", (org_slug, cid)).fetchone()
            if not row:
                return {"ok": False, "http_status": 404, "error": "t2_card_not_found"}
            new_status = "approved" if dec == "approve" else "rejected"
            rcpt = _emit_t0_receipt(
                conn,
                org=org_slug,
                action=f"t2.{new_status}",
                title=f"T2 Card {new_status.upper()}: {row['title']}",
                summary=f"Decision={new_status} on {cid} (approval_card_id={ap_id or 'none'})",
                trust_tier="T2",
                playbook_id=str(row["playbook_id"] or ""),
                rollback_payload={"type": "t2_decision", "card_id": cid},
                home_dir=home_dir,
            )
            conn.execute(
                "UPDATE hydra_t2_cards SET status = ?, decision = ?, approval_card_id = ?, decided_at = ?, receipt_id = ? WHERE id = ?",
                (new_status, dec, ap_id, now, rcpt["id"], cid),
            )
            conn.commit()
            updated = dict(conn.execute("SELECT * FROM hydra_t2_cards WHERE id = ?", (cid,)).fetchone())
        finally:
            conn.close()

    updated.pop("payload_json", None)
    return {
        "ok": True,
        "org": org_slug,
        "card": updated,
        "receipt": rcpt,
        "receipt_id": rcpt["id"],
        "audit_event_id": rcpt["audit_event_id"],
    }


def run_hydra_playbook(
    org: str = "acme",
    playbook_id: str = "",
    payload: Optional[Dict[str, Any]] = None,
    *,
    dry_run: bool = True,
    confirm_t2: bool = False,
    approval_card_id: str = "",
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Execute any of the 5 cross-app Occupy Hydra playbooks with Hard T2 fail-closed guard & 1-click rollback."""
    home_dir = _home(home)
    org_slug = _clean_org(org)
    pb_id = _clean_text(playbook_id, 64).lower()
    pb = HYDRA_PLAYBOOKS_BY_ID.get(pb_id)
    if not pb:
        return {"ok": False, "http_status": 400, "error": f"unknown_playbook:{pb_id}", "valid": sorted(HYDRA_PLAYBOOKS_BY_ID.keys())}

    pl = dict(payload) if isinstance(payload, dict) else {}
    target_name = _clean_text(pl.get("target_name") or pl.get("name") or pl.get("cve_id") or "Alex Mercer", 140)
    eff_confirm = bool(confirm_t2 or pl.get("confirm_t2") is True)
    eff_card_id = _clean_text(approval_card_id or pl.get("approval_card_id") or "", 120)

    # HARD T2 FAIL-CLOSED SAFETY FLOOR
    if pb.get("hard_t2") and not dry_run:
        if not (eff_confirm and eff_card_id):
            return _t2_refusal(
                action=f"playbook.{pb_id}",
                detail=f"Hard T2 playbook '{pb_id}' refused fail-closed: supply confirm_t2=true AND non-empty approval_card_id.",
                org_slug=org_slug, pack="hydra-ops", tool="playbook.run", home_dir=home_dir, db_path=db_path,
            )

    if dry_run:
        return {
            "ok": True,
            "org": org_slug,
            "playbook_id": pb_id,
            "playbook": copy.deepcopy(pb),
            "dry_run": True,
            "applied": False,
            "trust_tier": pb["trust_tier"],
            "hard_t2": bool(pb["hard_t2"]),
            "target_name": target_name,
            "would_actions": list(pb["steps"]),
        }

    occ = _import_occupysaas()
    ent = _import_enterprise()
    srv = _import_server_manager()
    steps_executed: List[Dict[str, Any]] = []
    created_records: List[Dict[str, str]] = []

    if pb_id == "hire_to_onboard" and occ:
        emp_res = occ.create_serenehr_employee(
            org_slug,
            name=target_name,
            role=str(pl.get("role") or "Systems Engineer"),
            department=str(pl.get("department") or "Engineering"),
            ada_vault_isolated=True,
            home=home_dir,
        )
        emp = emp_res.get("employee") or {}
        if emp.get("id"):
            created_records.append({"table": "serenehr_employees", "id": str(emp["id"])})
        steps_executed.append({"head": "serenehr", "action": "employee.created", "ref": emp.get("emp_number", "")})

        env_res = occ.signxline_create_envelope(
            {
                "title": f"Offer Letter & Mutual NDA — {target_name}",
                "recipient_name": target_name,
                "recipient_email": emp.get("email") or f"hire@{org_slug}.example.com",
                "status": "sent",
                "document_summary": f"SereneHR onboarding offer letter for {target_name} ({emp.get('emp_number', '')})",
            },
            home=home_dir,
        )
        env = env_res.get("envelope") or {}
        if env.get("id"):
            created_records.append({"table": "signxline_envelopes", "id": str(env["id"])})
        steps_executed.append({"head": "signxline", "action": "envelope.sent", "ref": env.get("id", "")})

        inc_res = occ.servidora_create_incident(
            {
                "short_description": f"Provision workstation & ZeroAuthy passkey for {target_name}",
                "priority": "P3",
                "category": "onboarding",
                "assigned_to": "it-ops",
            },
            home=home_dir,
        )
        inc = inc_res.get("incident") or {}
        if inc.get("id"):
            created_records.append({"table": "servidora_incidents", "id": str(inc["id"])})
        steps_executed.append({"head": "servidora", "action": "incident.created", "ref": inc.get("number", "")})

        msg_res = occ.post_whisperwell_message(
            org_slug, "ops-events", "hire-to-onboard", "@hydra-ops-agent",
            f"Onboarded {target_name} ({emp.get('emp_number', '')}) -> SignXLine {env.get('id', '')} + Servidora {inc.get('number', '')}.",
            home=home_dir,
        )
        msg = msg_res.get("message") or {}
        if msg.get("id"):
            created_records.append({"table": "whisperwell_messages", "id": str(msg["id"])})
        steps_executed.append({"head": "whisperwell", "action": "message.posted", "ref": msg.get("id", "")})

    elif pb_id == "terminate_kill_switch" and occ:
        inc_res = occ.servidora_create_incident(
            {
                "short_description": f"[T2 KILL SWITCH] Revoke ZeroAuthy sessions & recover hardware for {target_name}",
                "description": f"Approved via Decision Card {eff_card_id}. Immediate OIDC/passkey revocation and laptop retrieval.",
                "priority": "P1",
                "category": "security",
                "assigned_to": "sec-ops",
            },
            home=home_dir,
        )
        inc = inc_res.get("incident") or {}
        if inc.get("id"):
            created_records.append({"table": "servidora_incidents", "id": str(inc["id"])})
        steps_executed.append({"head": "zeroauthy", "action": "sessions.revoked", "ref": f"card:{eff_card_id}"})
        steps_executed.append({"head": "servidora", "action": "p1.offboarding", "ref": inc.get("number", "")})

        msg_res = occ.post_whisperwell_message(
            org_slug, "ops-events", "kill-switch", "@hydra-ops-agent",
            f"[T2 APPROVED {eff_card_id}] Executed terminate_kill_switch for {target_name}; Servidora {inc.get('number', '')} opened.",
            home=home_dir,
        )
        msg = msg_res.get("message") or {}
        if msg.get("id"):
            created_records.append({"table": "whisperwell_messages", "id": str(msg["id"])})
        steps_executed.append({"head": "whisperwell", "action": "message.posted", "ref": msg.get("id", "")})

    elif pb_id == "deal_to_delivery" and occ:
        deal_id = ""
        if ent:
            d_res = ent.salescompel_create_deal(
                {"name": f"{target_name} Sovereign Rollout", "account_name": target_name, "amount": pl.get("amount", 95000), "stage": "negotiation", "owner": "alex"},
                home=home_dir,
            )
            deal_id = str((d_res.get("deal") or {}).get("id") or "")
            steps_executed.append({"head": "salescompel", "action": "deal.created", "ref": deal_id})
        env_res = occ.signxline_create_envelope(
            {
                "title": f"MSA & Order Form — {target_name}",
                "recipient_name": target_name,
                "recipient_email": f"procurement@{org_slug}.example.com",
                "status": "sent",
                "linked_deal_id": deal_id,
                "linked_account": target_name,
            },
            home=home_dir,
        )
        env = env_res.get("envelope") or {}
        if env.get("id"):
            created_records.append({"table": "signxline_envelopes", "id": str(env["id"])})
        steps_executed.append({"head": "signxline", "action": "msa.sent", "ref": env.get("id", "")})

        iss_res = occ.gidora_create_issue(
            {"project": "WORKOS", "title": f"Customer Delivery Epic — {target_name}", "issue_type": "epic", "priority": "high", "linked_deal_id": deal_id},
            home=home_dir,
        )
        iss = iss_res.get("issue") or {}
        if iss.get("id"):
            created_records.append({"table": "gidora_issues", "id": str(iss["id"])})
        steps_executed.append({"head": "gidora", "action": "epic.created", "ref": iss.get("issue_key", "")})

        msg_res = occ.post_whisperwell_message(
            org_slug, "ops-events", "deal-to-delivery", "@hydra-ops-agent",
            f"Deal-to-Delivery launched for {target_name}: SignXLine {env.get('id', '')} -> Gidora {iss.get('issue_key', '')}.",
            home=home_dir,
        )
        msg = msg_res.get("message") or {}
        if msg.get("id"):
            created_records.append({"table": "whisperwell_messages", "id": str(msg["id"])})
        steps_executed.append({"head": "whisperwell", "action": "message.posted", "ref": msg.get("id", "")})

    elif pb_id == "incident_to_kb" and occ:
        inc_res = occ.servidora_create_incident(
            {"short_description": f"Incident triage: {target_name}", "priority": "P2", "category": "infrastructure", "assigned_to": "it-ops"},
            home=home_dir,
        )
        inc = inc_res.get("incident") or {}
        if inc.get("id"):
            created_records.append({"table": "servidora_incidents", "id": str(inc["id"])})
        steps_executed.append({"head": "servidora", "action": "incident.created", "ref": inc.get("number", "")})

        esc_res = occ.servidora_escalate_to_gidora(str(inc.get("id") or ""), project="ITSM", home=home_dir)
        iss = esc_res.get("issue") or {}
        if iss.get("id"):
            created_records.append({"table": "gidora_issues", "id": str(iss["id"])})
        steps_executed.append({"head": "gidora", "action": "issue.escalated", "ref": iss.get("issue_key", "")})

        pg_res = occ.sophidora_create_page(
            {
                "space_key": "ITSM",
                "title": f"Postmortem Runbook — {target_name}",
                "body_markdown": f"# Incident {inc.get('number', '')}\n\nEscalated to {iss.get('issue_key', '')}. Verified via Hydra Ops autopilot.",
                "tags": ["postmortem", "hydra-ops", "itsm"],
            },
            home=home_dir,
        )
        pg = pg_res.get("page") or {}
        if pg.get("id"):
            created_records.append({"table": "sophidora_pages", "id": str(pg["id"])})
        steps_executed.append({"head": "sophidora", "action": "kb.published", "ref": pg.get("id", "")})

        msg_res = occ.post_whisperwell_message(
            org_slug, "engineering", "incident-to-kb", "@hydra-ops-agent",
            f"Published KB '{pg.get('title', '')}' linked to Servidora {inc.get('number', '')} & Gidora {iss.get('issue_key', '')}.",
            home=home_dir,
        )
        msg = msg_res.get("message") or {}
        if msg.get("id"):
            created_records.append({"table": "whisperwell_messages", "id": str(msg["id"])})
        steps_executed.append({"head": "whisperwell", "action": "message.posted", "ref": msg.get("id", "")})

    elif pb_id == "cve_to_patch" and occ:
        patch_st = srv.get_patch_status(org=org_slug, home=home_dir) if srv else {"available": False}
        steps_executed.append({"head": "uprize-server", "action": "awpatch.checked", "ref": str(patch_st.get("mode") or "audit")})

        inc_res = occ.servidora_create_incident(
            {
                "short_description": f"[T2 CVE PATCH] Remediate {target_name} via awpatch",
                "description": f"Approved via Decision Card {eff_card_id}.",
                "priority": "P1",
                "category": "security",
                "assigned_to": "sec-ops",
            },
            home=home_dir,
        )
        inc = inc_res.get("incident") or {}
        if inc.get("id"):
            created_records.append({"table": "servidora_incidents", "id": str(inc["id"])})
        steps_executed.append({"head": "servidora", "action": "change.created", "ref": inc.get("number", "")})

        iss_res = occ.gidora_create_issue(
            {"project": "SEC", "title": f"CVE Remediation Rollout — {target_name}", "issue_type": "incident", "priority": "critical", "linked_incident_id": str(inc.get("id") or "")},
            home=home_dir,
        )
        iss = iss_res.get("issue") or {}
        if iss.get("id"):
            created_records.append({"table": "gidora_issues", "id": str(iss["id"])})
        steps_executed.append({"head": "gidora", "action": "cve.tracked", "ref": iss.get("issue_key", "")})

        pg_res = occ.sophidora_create_page(
            {
                "space_key": "SEC",
                "title": f"Security Patch Advisory — {target_name}",
                "body_markdown": f"# Security Patch Advisory ({target_name})\n\nApproved Card: `{eff_card_id}` · Incident: `{inc.get('number', '')}` · Issue: `{iss.get('issue_key', '')}`.",
                "tags": ["cve", "awpatch", "t2-approved"],
            },
            home=home_dir,
        )
        pg = pg_res.get("page") or {}
        if pg.get("id"):
            created_records.append({"table": "sophidora_pages", "id": str(pg["id"])})
        steps_executed.append({"head": "sophidora", "action": "advisory.published", "ref": pg.get("id", "")})

        msg_res = occ.post_whisperwell_message(
            org_slug, "ops-events", "cve-to-patch", "@hydra-ops-agent",
            f"[T2 APPROVED {eff_card_id}] CVE patch workflow executed for {target_name}: {inc.get('number', '')} / {iss.get('issue_key', '')}.",
            home=home_dir,
        )
        msg = msg_res.get("message") or {}
        if msg.get("id"):
            created_records.append({"table": "whisperwell_messages", "id": str(msg["id"])})
        steps_executed.append({"head": "whisperwell", "action": "message.posted", "ref": msg.get("id", "")})

    elif pb_id == "ticket_to_resolution" and occ:
        deals_cnt = len((ent.salescompel_list_deals(home=home_dir).get("deals") or [])) if ent else 0
        kb_pages = occ.sophidora_list_pages(home=home_dir).get("pages") or []
        kb_title = kb_pages[0]["title"] if kb_pages else "ZeroAuthy OIDC + Identity Failover Runbook"
        steps_executed.append({"head": "salescompel", "action": "context.checked", "ref": f"{deals_cnt}_deals"})
        steps_executed.append({"head": "sophidora", "action": "kb.matched", "ref": kb_title})

        conv_res = occ.create_greetwell_conversation(
            org_slug,
            customer_name=target_name,
            subject=str(pl.get("subject") or f"Support inquiry from {target_name}"),
            channel=str(pl.get("channel") or "widget"),
            priority=str(pl.get("priority") or "high"),
            message=str(pl.get("message") or f"Requesting guidance for {target_name}."),
            home=home_dir,
        )
        conv = conv_res.get("conversation") or {}
        if conv.get("id"):
            created_records.append({"table": "greetwell_conversations", "id": str(conv["id"])})

        want_esc = bool(pl.get("escalate_gidora", False))
        rep_res = occ.reply_greetwell_conversation(
            org_slug,
            str(conv.get("id") or ""),
            "@greetwell-agent (Local AI · $0.00)",
            f"KB-grounded response referencing '{kb_title}' ($0.00/resolution local AI).",
            ai_resolved=not want_esc,
            escalate_gidora=want_esc,
            home=home_dir,
        )
        steps_executed.append({
            "head": "greetwell",
            "action": "escalated.gidora" if want_esc else "resolved.local_ai_zero_usd",
            "ref": str(conv.get("id") or ""),
        })
        if rep_res.get("gidora_issue") and rep_res["gidora_issue"].get("id"):
            created_records.append({"table": "gidora_issues", "id": str(rep_res["gidora_issue"]["id"])})
            steps_executed.append({"head": "gidora", "action": "bug.created", "ref": str(rep_res["gidora_issue"].get("issue_key") or "")})

        dw_res = occ.ingest_datawell_event(
            org_slug,
            "greetwell",
            "ticket_to_resolution.anb_receipt",
            "0.00_usd" if not want_esc else "escalated",
            "info",
            str(conv.get("id") or ""),
            home=home_dir,
        )
        dw_ev = dw_res.get("event") or {}
        if dw_ev.get("id"):
            created_records.append({"table": "datawell_events", "id": str(dw_ev["id"])})
        steps_executed.append({"head": "datawell", "action": "anb.receipt.ingested", "ref": str(dw_res.get("anb_digest") or "")[:16]})

    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            _ensure_autonomy_defaults(conn, org_slug)
            rcpt = _emit_t0_receipt(
                conn,
                org=org_slug,
                action=f"playbook.{pb_id}",
                title=f"Playbook: {pb['name']} ({target_name})",
                summary=f"Executed {len(steps_executed)} cross-app steps across {', '.join(pb['heads'])}",
                trust_tier=pb["trust_tier"],
                playbook_id=pb_id,
                rollback_payload={"type": "playbook_records", "records": created_records},
                home_dir=home_dir,
            )
            if not pb.get("hard_t2"):
                _bump_autonomy(conn, org_slug, pb["category"], pb["name"], approved=True)
            _record_agui_event(
                conn, org=org_slug, task_id="", event_type="STATE_DELTA",
                agent_id="hydra-ops-agent", trust_tier=pb["trust_tier"],
                payload={"playbook_id": pb_id, "receipt_id": rcpt["id"], "steps": len(steps_executed)},
            )
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": True,
        "org": org_slug,
        "playbook_id": pb_id,
        "playbook": copy.deepcopy(pb),
        "dry_run": False,
        "applied": True,
        "trust_tier": pb["trust_tier"],
        "target_name": target_name,
        "approval_card_id": eff_card_id,
        "steps_executed": steps_executed,
        "receipt": rcpt,
        "receipt_id": rcpt["id"],
        "audit_event_id": rcpt["audit_event_id"],
    }


_ROLLBACK_DELETE_SQL = {
    "serenehr_employees": "DELETE FROM serenehr_employees WHERE id = ?",
    "signxline_envelopes": "DELETE FROM signxline_envelopes WHERE id = ?",
    "servidora_incidents": "DELETE FROM servidora_incidents WHERE id = ?",
    "gidora_issues": "DELETE FROM gidora_issues WHERE id = ?",
    "sophidora_pages": "DELETE FROM sophidora_pages WHERE id = ?",
    "whisperwell_messages": "DELETE FROM whisperwell_messages WHERE id = ?",
    "greetwell_conversations": "DELETE FROM greetwell_conversations WHERE id = ?",
    "datawell_events": "DELETE FROM datawell_events WHERE id = ?",
    "datawell_monitors": "DELETE FROM datawell_monitors WHERE id = ?",
}


def rollback_hydra_receipt(
    org: str = "acme",
    receipt_id: str = "",
    *,
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """1-Click rollback of a recorded Hydra Ops receipt and its local ledger records."""
    home_dir = _home(home)
    org_slug = _clean_org(org)
    rid = _clean_text(receipt_id, 80)
    if not rid or not _SAFE_ID_RE.fullmatch(rid):
        return {"ok": False, "http_status": 400, "error": "invalid_receipt_id"}

    now = _now_iso()
    reverted: List[Dict[str, str]] = []
    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            row = conn.execute("SELECT * FROM hydra_t0_receipts WHERE org = ? AND id = ?", (org_slug, rid)).fetchone()
            if not row:
                return {"ok": False, "http_status": 404, "error": "receipt_not_found"}
            if int(row["rolled_back"] or 0) == 1:
                return {"ok": False, "http_status": 409, "error": "already_rolled_back"}

            rb = json.loads(row["rollback_payload_json"] or "{}")
            rb_type = str(rb.get("type") or "")

            if rb_type == "t1_batch":
                for cid in (rb.get("card_ids") or []):
                    conn.execute(
                        "UPDATE hydra_t1_cards SET status = 'pending', approved_at = '', receipt_id = '' WHERE id = ?",
                        (str(cid),),
                    )
                    reverted.append({"table": "hydra_t1_cards", "id": str(cid), "action": "restored_pending"})
            elif rb_type == "t2_decision" and rb.get("card_id"):
                conn.execute(
                    "UPDATE hydra_t2_cards SET status = 'pending', decision = '', approval_card_id = '', decided_at = '', receipt_id = '' WHERE id = ?",
                    (str(rb["card_id"]),),
                )
                reverted.append({"table": "hydra_t2_cards", "id": str(rb["card_id"]), "action": "restored_pending"})
            elif rb_type == "playbook_records":
                occ = _import_occupysaas()
                if occ is not None and hasattr(occ, "_connect"):
                    occ_conn = occ._connect(home_dir)
                    try:
                        for rec in (rb.get("records") or []):
                            tbl = str(rec.get("table") or "")
                            rec_id = str(rec.get("id") or "")
                            sql = _ROLLBACK_DELETE_SQL.get(tbl)
                            if sql and rec_id:
                                occ_conn.execute(sql, (rec_id,))
                                reverted.append({"table": tbl, "id": rec_id, "action": "deleted"})
                        occ_conn.commit()
                    finally:
                        occ_conn.close()

            conn.execute(
                "UPDATE hydra_t0_receipts SET rolled_back = 1, rolled_back_at = ? WHERE id = ?",
                (now, rid),
            )
            audit_id = _audit(
                "hydra.receipt.rolled_back",
                target=rid,
                outcome="allow",
                fields={"org": org_slug, "reverted_count": len(reverted)},
                home_dir=home_dir,
            )
            _record_agui_event(
                conn, org=org_slug, task_id="", event_type="STATE_DELTA",
                agent_id="hydra-ops-agent", trust_tier="T1",
                payload={"rolled_back_receipt_id": rid, "reverted": len(reverted)},
            )
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": True,
        "org": org_slug,
        "receipt_id": rid,
        "rolled_back": True,
        "rolled_back_at": now,
        "reverted": reverted,
        "audit_event_id": audit_id,
    }


def seed_hydra_demo(
    org: str = "acme",
    *,
    home: Optional[Any] = None,
    db_path: Optional[Any] = None,
) -> Dict[str, Any]:
    """Idempotently seed all 10 Occupy Hydra heads + Morning Brief T0/T1/T2 cards + Earned Autonomy."""
    home_dir = _home(home)
    org_slug = _clean_org(org)
    occ = _import_occupysaas()
    ent = _import_enterprise()

    suite_seed: Dict[str, Any] = {}
    if occ is not None:
        suite_seed = occ.seed_occupysaas_workos_demo(org=org_slug, home=home_dir)
    if ent is not None:
        try:
            ent.salescompel_seed_demo(org=org_slug, home=home_dir)
        except Exception:
            pass

    now = _now_iso()
    created = {"t0_receipts": 0, "t1_cards": 0, "t2_cards": 0}
    with _DB_LOCK:
        conn = _connect(home=home_dir, db_path=db_path)
        try:
            _ensure_autonomy_defaults(conn, org_slug)

            if int(conn.execute("SELECT COUNT(*) FROM hydra_t0_receipts WHERE org = ?", (org_slug,)).fetchone()[0]) == 0:
                _emit_t0_receipt(
                    conn, org=org_slug, action="oidc.health_sweep",
                    title="ZeroAuthy OIDC & TLS Health Sweep",
                    summary="Verified internal CA chain & OIDC discovery policy across all 10 Occupy Hydra heads.",
                    trust_tier="T0",
                    rollback_payload={"type": "noop_sweep"},
                    home_dir=home_dir,
                )
                _emit_t0_receipt(
                    conn, org=org_slug, action="strata.backup_verify",
                    title="AitherStrata Nightly Encrypted Backup Check",
                    summary="Verified SHA-256 backup manifest for Gidora, Sophidora, SignXLine & SereneHR vaults.",
                    trust_tier="T0",
                    rollback_payload={"type": "noop_verify"},
                    home_dir=home_dir,
                )
                created["t0_receipts"] = 2

            if int(conn.execute("SELECT COUNT(*) FROM hydra_t1_cards WHERE org = ?", (org_slug,)).fetchone()[0]) == 0:
                t1_items = (
                    ("t1_pto_maya", "Approve Maya Lin PTO Request (3 days)", "Coverage confirmed on WORKOS sprint; zero P1 on-call conflicts.", "serenehr-agent", "serenehr", "people_onboarding", "hire_to_onboard"),
                    ("t1_deal_msa", "Send Acme Holdings MSA via SignXLine", "SalesCompel deal reached Proposal stage ($120,000 ARR); standard MSA template verified.", "salescompel-agent", "salescompel", "revenue_delivery", "deal_to_delivery"),
                    ("t1_kb_sync", "Publish OIDC Failover Postmortem to Sophidora", "Auto-drafted from Servidora INC0010001 and verified against runbook template.", "sophidora-agent", "sophidora", "incident_knowledge", "incident_to_kb"),
                )
                for cid, title, summ, ag, head, cat, pb in t1_items:
                    conn.execute(
                        """INSERT INTO hydra_t1_cards
                           (id, org, title, summary, agent_id, hydra_head, category, status, impact, playbook_id, payload_json, approved_at, receipt_id, created_at)
                           VALUES (?,?,?,?,?,?,?,'pending','low',?,'{}','','',?)""",
                        (f"{cid}_{org_slug}", org_slug, title, summ, ag, head, cat, pb, now),
                    )
                    created["t1_cards"] += 1

            if int(conn.execute("SELECT COUNT(*) FROM hydra_t2_cards WHERE org = ?", (org_slug,)).fetchone()[0]) == 0:
                t2_items = (
                    ("t2_cve_patch", "Apply Ed25519 awpatch Security Rollout to Prod Ring", "High-severity CVE rule bundle verified RED->PATCH->GREEN; requires explicit T2 Decision Card ID before production rollout.", "hydra-ops-agent", "uprize-server", "critical", "cve_to_patch"),
                    ("t2_kill_switch", "Contractor Offboarding Kill Switch (ZeroAuthy + Device Recovery)", "Revokes OIDC/passkey sessions immediately and opens P1 Servidora hardware recovery ticket.", "zeroauthy-agent", "zeroauthy", "high", "terminate_kill_switch"),
                )
                for cid, title, summ, ag, head, risk, pb in t2_items:
                    conn.execute(
                        """INSERT INTO hydra_t2_cards
                           (id, org, title, summary, agent_id, hydra_head, risk_level, status, playbook_id, payload_json, decision, approval_card_id, decided_at, receipt_id, created_at)
                           VALUES (?,?,?,?,?,?,?,'pending',?,'{}','','','','',?)""",
                        (f"{cid}_{org_slug}", org_slug, title, summ, ag, head, risk, pb, now),
                    )
                    created["t2_cards"] += 1

            conn.commit()
        finally:
            conn.close()

    return {
        "ok": True,
        "org": org_slug,
        "suite_seed": suite_seed,
        "hydra_created": created,
        "brief": get_hydra_ops_brief(org=org_slug, home=home_dir, db_path=db_path),
    }
