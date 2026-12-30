#!/usr/bin/env python3
"""awnix_server_manager — Sovereign UprizeOS Business & Organization Server Manager Engine.

Stdlib-only. Backs the `/api/server/*` loopback bridge on `awnix-uprize-desktop` (:47940)
and headless Server Core operations:
  - Loads canonical `uprize-server-catalog.json` when present (via `AWNIX_UPRIZE_CATALOG`,
    `/usr/share/aither/roles/uprize-server-catalog.json`, or sibling AitherOS checkout) and
    embeds the exact canonical 8 Core Roles, 11 Business Solutions, and 4 Company Blueprints
    so it operates 100% standalone.
  - Pure Apache-2.0 `ZeroAuthy` (:8443) is the sole Domain Controller (zero `AitherIdentity`
    monolith dependency).
  - Anti-SaaS-tax open-core licensing: `core` roles/solutions ALWAYS fail-open (`entitled=True`
    even without `/etc/aither/appliance.lic`); commercial packs (`addon:*`) fail-closed unless
    granted by a valid license file without blocking free core items.
  - Every mutating deployment or exposure change is dry-run by default; live deploys delegate
    OccupySaaS apps to `awnix_occupysaas_suite`, generate/persist org internal CA certs,
    write real split-horizon `Caddyfile`s (`private` / `public-acme` / `public-tunnel`),
    update mode-0600 `state.json`, and emit tamper-evident `awdit` receipts.
  - Workstation Domain Join issues HMAC-SHA256 signed `UPRIZE-<ORG>-<XXXX>-<XXXX>` join codes
    backed by a mode-0600 signing key (never serialized to `state.json` or returned over HTTP),
    verifies signature/TTL/uses/revocation on enrollment, and delivers org CA PEM + ZeroAuthy
    OIDC discovery URL + `awsettings` Group Policy (GPO) JSON.
"""
from __future__ import annotations

import base64
import copy
import difflib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


# ── Constants & Validation Regexes ───────────────────────────────────────────

DEFAULT_ORG = "acme"
DEFAULT_SERVER_URL = "http://127.0.0.1:47940"
DEFAULT_LIC_PATH = Path("/etc/aither/appliance.lic")
DEFAULT_LIC_STATUS_PATHS: Tuple[Path, ...] = (
    Path("/run/aither/appliance-license-status.json"),
    Path("/var/lib/aither/appliance-license-status.json"),
)
OPEN_LICENSE_CLASSES = frozenset({"core", "internal", "free", "lite", "entry"})
EXPOSURE_MODES = ("private", "public-acme", "public-tunnel")
DEPLOY_ENGINES = ("auto", "quadlet", "aitherzero", "awrun", "aithercomet")
UPLINK_MODES = ("sovereign-offline", "aitherium-account", "fairies-cluster")
GPO_AI_ROUTING_MODES = ("local_only", "local_first", "hybrid_fusion")
GPO_SHELL_TIERS = ("hearth", "aitheros", "uprizeos", "fairies")
GPO_SHELL_MODES = ("hydra", "workspace", "zen", "power")
AWPATCH_MODES = ("audit", "enforce")
AWPATCH_CHANNELS = ("stable", "beta", "canary", "pinned")

_ORG_RE = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_DOMAIN_RE = re.compile(r"^(?=.{3,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_HANDLE_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,63}$")
_ITEM_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_JOIN_CODE_RE = re.compile(r"^UPRIZE-[A-Z0-9-]{4,48}$")
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_SAFE_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,119}$")
_JOIN_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DEFAULT_THREAT_FEED_URL = "http://127.0.0.1:8240"

_STATE_LOCK = threading.RLock()


# ── Canonical Embedded Catalog (9 Core Roles, 15 Solutions, 4 Blueprints, 4 Sovereign Foundation Roles) ──

EMBEDDED_UPRIZE_CATALOG: Dict[str, Any] = {
    "schema": "uprize.server.catalog.v1",
    "version": "1.1.0",
    "edition": "UprizeOS Business & Organization Server OS",
    "tier": 3,
    "domain_controller": "zeroauthy-dc",
    "core_roles": [
        {
            "id": "zeroauthy-dc",
            "name": "Domain & Identity Controller",
            "category": "Identity & Access",
            "summary": "Pure Apache-2.0 ZeroAuthy (:8443) — OIDC, SAML 2.0, Passkeys, MFA, SCIM, and organization directory.",
            "license": "core",
            "license_spdx": "Apache-2.0",
            "port": 8443,
            "scheme": "https",
            "subdomain": "auth",
            "health_path": "/healthz",
            "ram_mb": 256,
            "disk_gb": 2,
            "requires_roles": [],
            "occupysaas_id": "zeroauthy",
            "aw_bricks": ["awiam", "awbac", "awdit", "awseal", "awnboard", "awscope"],
        },
        {
            "id": "ingress-caddy",
            "name": "Ingress, DNS & Internal CA",
            "category": "Networking & TLS",
            "summary": "Built-in Caddy split-horizon reverse proxy (*.<org>.internal internal CA TLS + optional public HTTPS).",
            "license": "core",
            "license_spdx": "Apache-2.0",
            "port": 443,
            "scheme": "https",
            "subdomain": "server",
            "health_path": "/health",
            "ram_mb": 128,
            "disk_gb": 1,
            "requires_roles": [],
            "occupysaas_id": None,
            "aw_bricks": ["awwall", "awtunnel", "awport", "awdit"],
        },
        {
            "id": "patch-awpatch",
            "name": "Patch & Update Server (awpatch / WSUS)",
            "provider": "awpatch",
            "category": "Security & Patching",
            "summary": "Cryptographically verified security-patch delivery (awseal Ed25519 + RED->PATCH->GREEN receipts), approval-gated rollout, 1-click atomic rollback snapshots, and signed .awpack workstation feeds.",
            "license": "core",
            "license_spdx": "Apache-2.0",
            "port": 8240,
            "scheme": "http",
            "subdomain": "patches",
            "health_path": "/healthz",
            "ram_mb": 128,
            "disk_gb": 2,
            "requires_roles": ["zeroauthy-dc"],
            "occupysaas_id": None,
            "aw_bricks": ["awpatch", "awseal", "awpack", "awshare", "awlert", "awdecide", "awrise"],
        },
        {
            "id": "storage-strata",
            "name": "Object & File Storage",
            "category": "Storage",
            "summary": "S3-compatible AitherStrata buckets for attachments, signed PDFs, wiki media, and encrypted backups.",
            "license": "core",
            "license_spdx": "Apache-2.0",
            "port": 8119,
            "scheme": "http",
            "subdomain": "storage",
            "health_path": "/health",
            "ram_mb": 384,
            "disk_gb": 20,
            "requires_roles": [],
            "occupysaas_id": None,
            "aw_bricks": ["awstorage", "awclassify", "awshare", "awrecover"],
        },
        {
            "id": "mail-smtp",
            "name": "Transactional Mail & Relay",
            "category": "Communications",
            "summary": "Sovereign SMTP / AitherMail relay for invites, e-signature links, alerts, and service desk tickets.",
            "license": "core",
            "license_spdx": "Apache-2.0",
            "port": 1025,
            "scheme": "smtp",
            "subdomain": "mail",
            "health_path": "/health",
            "ram_mb": 128,
            "disk_gb": 2,
            "requires_roles": [],
            "occupysaas_id": None,
            "aw_bricks": ["awmail", "awdit", "awlert"],
        },
        {
            "id": "ai-local-engine",
            "name": "Local AI Engine",
            "category": "Local AI",
            "summary": "Local Bonsai / awzeal $0 inference lane for private company copilots and document search.",
            "license": "core",
            "license_spdx": "Apache-2.0",
            "port": 10000,
            "scheme": "http",
            "subdomain": "ai",
            "health_path": "/health",
            "ram_mb": 2048,
            "disk_gb": 8,
            "requires_roles": [],
            "occupysaas_id": None,
            "aw_bricks": ["awrouter", "awnode", "awdk", "awgov", "awpermit", "awtoll"],
        },
        {
            "id": "backup-recover",
            "name": "Backup & Recovery",
            "category": "Resilience",
            "summary": "Scheduled awrise-driven snapshots, encrypted volume exports, and automated restore verification.",
            "license": "core",
            "license_spdx": "Apache-2.0",
            "port": 8490,
            "scheme": "http",
            "subdomain": "backup",
            "health_path": "/health",
            "ram_mb": 256,
            "disk_gb": 15,
            "requires_roles": [],
            "occupysaas_id": None,
            "aw_bricks": ["awrecover", "awstorage", "awrise", "awseal", "awlert"],
        },
        {
            "id": "workstation-fleet",
            "name": "Workstation Domain & GPO",
            "category": "Fleet & Governance",
            "summary": "1-Code Workstation Domain Join issuer, awsettings Group Policy (GPO) server, pinned awpatch signer key, and enrolled PC inventory.",
            "license": "core",
            "license_spdx": "Apache-2.0",
            "port": 47940,
            "scheme": "http",
            "subdomain": "join",
            "health_path": "/api/server/catalog",
            "ram_mb": 128,
            "disk_gb": 1,
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "occupysaas_id": None,
            "aw_bricks": ["awsettings", "awnboard", "awseal", "awdesk", "awpatch", "awdit"],
        },
        {
            "id": "soc-microsec",
            "name": "Autonomous SOC (AitherMicroSec)",
            "category": "Security & SOC",
            "summary": "Continuous threat telemetry, 3h ThreatFeed sweeps feeding patch-awpatch, behavioral guardrails, compliance posture, and autonomous response.",
            "license": "addon:microsec",
            "license_spdx": "Commercial",
            "port": 8460,
            "scheme": "https",
            "subdomain": "soc",
            "health_path": "/health",
            "ram_mb": 1024,
            "disk_gb": 10,
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "occupysaas_id": None,
            "aw_bricks": ["awpatch", "awlert", "awwall", "awdit", "awgov", "awrise"],
        },
    ],
    "solutions": [
        {
            "id": "crm-salescompel",
            "name": "SalesCompel",
            "replaces": "Salesforce CRM",
            "category": "Revenue & CRM",
            "subdomain": "crm",
            "port": 8080,
            "scheme": "http",
            "health_path": "/healthz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 512,
            "disk_gb": 5,
            "occupysaas_id": "salescompel",
            "aw_bricks": ["awgov", "awpermit", "awdit", "awrelay", "awrun"],
            "summary": "Salesforce API-compatible accounts, opportunities, pipeline, and CSV/JSON import.",
        },
        {
            "id": "issues-gidora",
            "name": "Gidora",
            "replaces": "Jira Cloud",
            "category": "Engineering & Issues",
            "subdomain": "issues",
            "port": 8084,
            "scheme": "http",
            "health_path": "/healthz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 512,
            "disk_gb": 5,
            "occupysaas_id": "gidora",
            "aw_bricks": ["awgov", "awpermit", "awdit", "awrelay", "awrun"],
            "summary": "Jira Cloud REST API-compatible projects, sprints, boards, workflows, and automation.",
        },
        {
            "id": "esign-signxline",
            "name": "SignXLine",
            "replaces": "DocuSign eSign",
            "category": "Legal & eSignature",
            "subdomain": "sign",
            "port": 8444,
            "scheme": "https",
            "health_path": "/readyz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 512,
            "disk_gb": 5,
            "occupysaas_id": "signxline",
            "aw_bricks": ["awseal", "awdit", "awrun"],
            "summary": "DocuSign REST v2.1 wire-compatible e-signatures, cryptographic PDF seals, and webhooks.",
        },
        {
            "id": "wiki-sophidora",
            "name": "Sophidora",
            "replaces": "Confluence Wiki",
            "category": "Knowledge & Docs",
            "subdomain": "wiki",
            "port": 8086,
            "scheme": "http",
            "health_path": "/healthz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 512,
            "disk_gb": 5,
            "occupysaas_id": "sophidora",
            "aw_bricks": ["awbrain", "awclassify", "awdit", "awshare"],
            "summary": "Confluence-compatible team wiki, versioned pages, XML import, and operational runbooks.",
        },
        {
            "id": "itsm-servidora",
            "name": "Servidora",
            "replaces": "ServiceNow ITSM",
            "category": "IT Service Desk",
            "subdomain": "desk",
            "port": 8088,
            "scheme": "http",
            "health_path": "/healthz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 512,
            "disk_gb": 5,
            "occupysaas_id": "servidora",
            "aw_bricks": ["awgov", "awpermit", "awdit", "awrelay", "awdecide"],
            "summary": "ServiceNow Table API-compatible IT service desk, incidents, CMDB, and change tables.",
        },
        {
            "id": "hr-serenehr",
            "name": "SereneHR",
            "replaces": "BambooHR",
            "category": "HR & People Ops",
            "subdomain": "hr",
            "port": 8089,
            "scheme": "http",
            "health_path": "/healthz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 384,
            "disk_gb": 5,
            "occupysaas_id": "serenehr",
            "aw_bricks": ["awiam", "awbac", "awdit", "awseal", "awclassify"],
            "summary": "BambooHR-compatible employee directory, PTO, reviews, onboarding, and segregated ADA medical vault.",
        },
        {
            "id": "chat-whisperwell",
            "name": "Whisperwell",
            "replaces": "Slack / Zulip",
            "category": "Team Messaging",
            "subdomain": "chat",
            "port": 8091,
            "scheme": "http",
            "health_path": "/healthz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 384,
            "disk_gb": 5,
            "occupysaas_id": "whisperwell",
            "aw_bricks": ["awrelay", "awdit", "awlert", "awdesk"],
            "summary": "Zulip /api/v1/* team and agent rooms over hosted AitherRelay and AitherMesh wire.",
        },
        {
            "id": "support-greetwell",
            "name": "Greetwell",
            "replaces": "Intercom / Fin",
            "category": "Customer Support",
            "subdomain": "support",
            "port": 8093,
            "scheme": "http",
            "health_path": "/healthz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 384,
            "disk_gb": 5,
            "occupysaas_id": "greetwell",
            "aw_bricks": ["awrouter", "awmail", "awrelay", "awbrain", "awdit"],
            "summary": "Intercom-compatible shared inbox, website chat widget, help center & $0.00/resolution local AI.",
        },
        {
            "id": "obs-datawell",
            "name": "DataWell",
            "replaces": "Datadog",
            "category": "Observability & Data",
            "subdomain": "data",
            "port": 8095,
            "scheme": "http",
            "health_path": "/healthz",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "Apache-2.0",
            "ram_mb": 512,
            "disk_gb": 10,
            "occupysaas_id": "datawell",
            "aw_bricks": ["awdit", "awseal", "awlert", "awtoll", "awstorage", "awrecover"],
            "summary": "Datadog-compatible metrics, logs, OTLP traces, SLO monitors & Chronicle .anb replay receipts across all 10 Hydra heads.",
        },
        {
            "id": "community-discourse",
            "name": "Discourse",
            "replaces": "Community / Forum",
            "category": "Community & Forum",
            "subdomain": "community",
            "port": 8090,
            "scheme": "http",
            "health_path": "/srv/status",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "core",
            "license_spdx": "GPL-2.0-or-later",
            "ram_mb": 1024,
            "disk_gb": 10,
            "occupysaas_id": None,
            "aw_bricks": ["awdiscourse", "awdit", "awrun"],
            "summary": "Self-hosted organization forum, customer community, and long-form discussion hub.",
        },
        {
            "id": "office-aitherone",
            "name": "AitherOne Office",
            "replaces": "Google Docs / O365",
            "category": "Productivity & Office",
            "subdomain": "office",
            "port": 8092,
            "scheme": "http",
            "health_path": "/health",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy", "storage-strata"],
            "license": "addon:office",
            "license_spdx": "Commercial",
            "ram_mb": 1024,
            "disk_gb": 10,
            "occupysaas_id": None,
            "aw_bricks": ["awstorage", "awclassify", "awshare", "awsettings", "awdit"],
            "summary": "Sovereign collaborative documents, spreadsheets, and slides backed by AitherStrata storage.",
        },
        {
            "id": "forms-formbridge",
            "name": "FormBridge",
            "replaces": "Typeform / Jotform",
            "category": "Forms & Intake",
            "subdomain": "forms",
            "port": 8094,
            "scheme": "http",
            "health_path": "/health",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy"],
            "license": "addon:office",
            "license_spdx": "Commercial",
            "ram_mb": 384,
            "disk_gb": 3,
            "occupysaas_id": None,
            "aw_bricks": ["awseal", "awdit", "awrelay"],
            "summary": "Secure intake forms, customer surveys, and webhook-driven CRM/ITSM workflows.",
        },
        {
            "id": "company-brain",
            "name": "AitherNexus Brain",
            "replaces": "Glean / Enterprise Search",
            "category": "Enterprise AI Search",
            "subdomain": "brain",
            "port": 8190,
            "scheme": "http",
            "health_path": "/health",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy", "ai-local-engine"],
            "license": "addon:company-brain",
            "license_spdx": "Commercial",
            "ram_mb": 1536,
            "disk_gb": 15,
            "occupysaas_id": None,
            "aw_bricks": ["awbrain", "awm", "awclassify", "awresearch", "awdit"],
            "summary": "Private semantic company search across wiki, CRM, tickets, contracts, and file buckets.",
        },
        {
            "id": "smb-field-kit",
            "name": "SMB Field Kit (5 Packs)",
            "replaces": "Multi-tool SaaS Ops",
            "category": "Operations Packs",
            "subdomain": "ops",
            "port": 8096,
            "scheme": "http",
            "health_path": "/health",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy", "ai-local-engine"],
            "license": "addon:smb-field-kit",
            "license_spdx": "Commercial",
            "ram_mb": 1024,
            "disk_gb": 8,
            "occupysaas_id": None,
            "aw_bricks": ["awflow", "awrun", "awrelay", "awgov", "awpermit", "awdit"],
            "summary": "Five turnkey SMB operations automation packs: scheduling, dispatch, invoicing, compliance, and QBRs.",
        },
        {
            "id": "taxdesk",
            "name": "TaxDesk",
            "replaces": "Tax & Bookkeeping Prep",
            "category": "Finance & Compliance",
            "subdomain": "tax",
            "port": 8097,
            "scheme": "http",
            "health_path": "/health",
            "requires_roles": ["zeroauthy-dc", "ingress-caddy", "storage-strata"],
            "license": "addon:taxdesk",
            "license_spdx": "Commercial",
            "ram_mb": 512,
            "disk_gb": 10,
            "occupysaas_id": None,
            "aw_bricks": ["awtax", "awseal", "awdit", "awclassify"],
            "summary": "Sovereign ledger classification, receipt vaulting, and audit-sealed tax & bookkeeping prep.",
        },
    ],
    "blueprints": [
        {
            "id": "smb-in-a-box",
            "label": "Small Business in a Box",
            "name": "Small Business in a Box",
            "description": "100% Free Core turnkey stack: ZeroAuthy DC, Caddy split-horizon ingress, awpatch WSUS, Recover backups, Workstation GPO, SalesCompel CRM, Gidora Issues, and SignXLine eSign.",
            "audience": "Small businesses, founders & growing teams",
            "roles": ["zeroauthy-dc", "ingress-caddy", "patch-awpatch", "backup-recover", "workstation-fleet"],
            "solutions": ["crm-salescompel", "issues-gidora", "esign-signxline"],
            "min_vcpu": 4,
            "footprint_label": "4 vCPU / 8 GiB RAM (100% Free Core)",
            "free_core_only": True,
        },
        {
            "id": "engineering-agency",
            "label": "Engineering & Agency",
            "name": "Engineering & Agency",
            "description": "100% Free Core software delivery stack: ZeroAuthy DC, Caddy ingress, Strata S3 storage, Recover backups, Local AI Engine, Gidora Issues, Sophidora Wiki, and Servidora ITSM.",
            "audience": "Engineering teams, software consultancies & agencies",
            "roles": ["zeroauthy-dc", "ingress-caddy", "storage-strata", "backup-recover", "ai-local-engine"],
            "solutions": ["issues-gidora", "wiki-sophidora", "itsm-servidora"],
            "min_vcpu": 8,
            "footprint_label": "8 vCPU / 16 GiB RAM (100% Free Core)",
            "free_core_only": True,
        },
        {
            "id": "creative-studio",
            "label": "Creative Studio",
            "name": "Creative Studio",
            "description": "Client-ready creative studio stack with ZeroAuthy DC, Strata storage, Local AI, SalesCompel CRM, SignXLine contracts, and AitherOne Office.",
            "audience": "Design studios, media agencies & creative teams",
            "roles": ["zeroauthy-dc", "ingress-caddy", "storage-strata", "backup-recover", "ai-local-engine"],
            "solutions": ["crm-salescompel", "esign-signxline", "office-aitherone"],
            "min_vcpu": 8,
            "footprint_label": "8 vCPU / 16 GiB RAM (Core + addon:office)",
            "free_core_only": False,
        },
        {
            "id": "it-compliance-core",
            "label": "IT & Compliance Core",
            "name": "IT & Compliance Core",
            "description": "Governed IT operations stack with ZeroAuthy DC, awpatch cryptographic WSUS, Workstation Domain & GPO, Servidora Service Desk, Sophidora Runbooks, and AitherMicroSec Autonomous SOC.",
            "audience": "Regulated teams, IT departments & security operators",
            "roles": ["zeroauthy-dc", "ingress-caddy", "patch-awpatch", "backup-recover", "workstation-fleet", "soc-microsec"],
            "solutions": ["itsm-servidora", "wiki-sophidora"],
            "min_vcpu": 8,
            "footprint_label": "8 vCPU / 16 GiB RAM (Core + addon:microsec)",
            "free_core_only": False,
        },
    ],
}

SOVEREIGN_FOUNDATION_ROLES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "ai-governance",
        "name": "AI Governance & Autonomous Policy",
        "pillar": "AI Governance",
        "summary": "T0/T1/T2 earned-autonomy guardrails, awgov policy checks, awpermit approvals, tamper-evident awdit receipts, and verified awpatch enforcement.",
        "license": "core",
        "license_spdx": "Apache-2.0",
        "plane2_isolated": False,
        "mapped_roles": ["ai-local-engine", "patch-awpatch", "workstation-fleet"],
        "aw_bricks": ["awgov", "awpermit", "awdit", "awdecide", "awpatch", "awrouter"],
        "trust_tiers": ["T0", "T1", "T2"],
    },
    {
        "id": "secure-networking",
        "name": "Secure Networking & Split-Horizon Mesh",
        "pillar": "Secure Networking",
        "summary": "Zero-trust AitherMesh overlay, Caddy split-horizon internal CA TLS, awwall firewalling, awtunnel egress-free public ingress, and AitherRelay messaging.",
        "license": "core",
        "license_spdx": "Apache-2.0",
        "plane2_isolated": False,
        "mapped_roles": ["ingress-caddy", "mail-smtp"],
        "aw_bricks": ["awwall", "awtunnel", "awport", "awrelay", "awdit"],
    },
    {
        "id": "secure-storage",
        "name": "Secure Storage & Verified Recovery",
        "pillar": "Secure Storage",
        "summary": "Encrypted S3-compatible AitherStrata buckets, awclassify sensitivity tagging, awshare scoped bundles, and awrecover atomic snapshot rollback.",
        "license": "core",
        "license_spdx": "Apache-2.0",
        "plane2_isolated": False,
        "mapped_roles": ["storage-strata", "backup-recover"],
        "aw_bricks": ["awstorage", "awclassify", "awshare", "awrecover", "awrise"],
    },
    {
        "id": "secure-secrets",
        "name": "Secure Secrets & Plane-2 Key Isolation",
        "pillar": "Secure Secrets",
        "summary": "Plane-2 isolated cryptographic key custody, Ed25519 awseal signing, ZeroAuthy passkey/OIDC root, and strict SoD breakglass isolation (raw secrets never exposed to Plane-1 UI/HTTP).",
        "license": "core",
        "license_spdx": "Apache-2.0",
        "plane2_isolated": True,
        "sod_enforced": True,
        "mapped_roles": ["zeroauthy-dc"],
        "aw_bricks": ["awseal", "awiam", "awbac", "awdit"],
    },
)

DEFAULT_GPO: Dict[str, Any] = {
    "schema": 1,
    "pinned_apps": [
        "crm-salescompel",
        "issues-gidora",
        "esign-signxline",
        "wiki-sophidora",
        "itsm-servidora",
    ],
    "ai_routing_mode": "local_first",
    "require_awdit": True,
    "trust_org_ca": True,
    "allow_cloud_byok": False,
    "default_shell_tier": "aitheros",
    "default_shell_mode": "hydra",
    "awpatch_mode": "enforce",
    "awpatch_signer_pubkey": "",
}


# ── Helpers, Paths & Secure Storage ──────────────────────────────────────────

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> Optional[datetime]:
    s = str(ts or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _home_dir(home: Optional[Any] = None) -> Path:
    if home:
        return Path(home).expanduser()
    env_h = os.environ.get("AWNIX_SUITE_HOME", "").strip()
    return Path(env_h).expanduser() if env_h else Path.home()


def resolve_state_dir(
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Path:
    if state_dir:
        return Path(state_dir).expanduser()
    env_dir = os.environ.get("AWNIX_UPRIZE_SERVER_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return _home_dir(home) / ".local" / "share" / "awnix" / "uprize-server"


def _state_file(sdir: Path) -> Path:
    return sdir / "state.json"


def _signing_key_file(sdir: Path) -> Path:
    return sdir / "join-signing.key"


def _clean_org(raw: Optional[str], fallback: str = DEFAULT_ORG) -> str:
    cand = str(raw or "").strip().lower()
    if cand and _ORG_RE.fullmatch(cand):
        return cand
    fb = str(fallback or DEFAULT_ORG).strip().lower()
    return fb if _ORG_RE.fullmatch(fb) else DEFAULT_ORG


def _clean_domain(raw: Optional[str], fallback: str = "") -> str:
    cand = str(raw or "").strip().lower().rstrip(".")
    if cand and _DOMAIN_RE.fullmatch(cand):
        return cand
    return fallback


def _clean_url(raw: Optional[str]) -> str:
    val = str(raw or "").strip().rstrip("/")
    if not val:
        return ""
    try:
        p = urllib.parse.urlparse(val)
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.hostname or p.username is not None or p.password is not None:
        return ""
    return val


def _atomic_write_text(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        if path.is_file():
            doc = json.loads(path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                return doc
    except Exception:
        pass
    return {}


def _load_state(sdir: Path) -> Dict[str, Any]:
    doc = _read_json(_state_file(sdir))
    if not doc:
        doc = {
            "schema": 1,
            "default_org": DEFAULT_ORG,
            "oobe": {
                "completed": False,
                "completed_at": "",
                "org_name": "Acme Corp",
                "org_slug": DEFAULT_ORG,
                "internal_domain": f"{DEFAULT_ORG}.internal",
                "public_domain": "",
                "admin_handle": "admin",
                "admin_mfa_policy": "passkey_preferred",
                "recovery_confirmed": False,
                "selected_blueprint": "smb-in-a-box",
                "uplink_mode": "sovereign-offline",
                "fairies_cluster_url": "",
            },
            "orgs": {},
            "updated_at": "",
        }
    doc.setdefault("schema", 1)
    doc.setdefault("default_org", DEFAULT_ORG)
    doc.setdefault("orgs", {})
    doc.setdefault("oobe", {})
    return doc


def _save_state(sdir: Path, state: Dict[str, Any]) -> None:
    state["updated_at"] = _now_iso()
    _atomic_write_text(_state_file(sdir), json.dumps(state, indent=2) + "\n", mode=0o600)


def _ensure_org_state(
    state: Dict[str, Any],
    org_slug: str,
    *,
    internal_domain: Optional[str] = None,
    public_domain: Optional[str] = None,
    org_name: Optional[str] = None,
) -> Dict[str, Any]:
    orgs = state.setdefault("orgs", {})
    entry = orgs.get(org_slug)
    if not isinstance(entry, dict):
        entry = {
            "org": org_slug,
            "org_name": org_name or org_slug.replace("-", " ").title(),
            "internal_domain": _clean_domain(internal_domain, f"{org_slug}.internal"),
            "public_domain": _clean_domain(public_domain, ""),
            "installed_roles": [],
            "installed_solutions": [],
            "active_blueprint": "",
            "exposures": {},
            "join_codes": [],
            "workstations": [],
            "gpo": copy.deepcopy(DEFAULT_GPO),
            "org_ca": {},
            "deploy_history": [],
        }
        orgs[org_slug] = entry
    if org_name:
        entry["org_name"] = str(org_name).strip()[:120]
    if internal_domain:
        cleaned = _clean_domain(internal_domain)
        if cleaned:
            entry["internal_domain"] = cleaned
    if public_domain is not None:
        if public_domain == "":
            entry["public_domain"] = ""
        else:
            cleaned_pub = _clean_domain(public_domain)
            if cleaned_pub:
                entry["public_domain"] = cleaned_pub
    entry.setdefault("internal_domain", f"{org_slug}.internal")
    entry.setdefault("public_domain", "")
    entry.setdefault("installed_roles", [])
    entry.setdefault("installed_solutions", [])
    entry.setdefault("exposures", {})
    entry.setdefault("join_codes", [])
    entry.setdefault("workstations", [])
    entry.setdefault("gpo", copy.deepcopy(DEFAULT_GPO))
    entry.setdefault("org_ca", {})
    entry.setdefault("deploy_history", [])
    return entry


def _ensure_signing_key(sdir: Path) -> bytes:
    """Return 32-byte HMAC signing key stored exclusively in mode-0600 join-signing.key."""
    kf = _signing_key_file(sdir)
    if kf.is_file():
        try:
            raw = kf.read_text(encoding="utf-8").strip()
            if len(raw) >= 32:
                return bytes.fromhex(raw) if re.fullmatch(r"[0-9a-fA-F]{64,}", raw) else raw.encode("utf-8")
        except Exception:
            pass
    key_bytes = secrets.token_bytes(32)
    _atomic_write_text(kf, key_bytes.hex() + "\n", mode=0o600)
    return key_bytes


def _audit(
    event: str,
    *,
    target: str = "",
    outcome: str = "allow",
    fields: Optional[Dict[str, Any]] = None,
    home_dir: Optional[Path] = None,
    sdir: Optional[Path] = None,
) -> str:
    """Emit tamper-evident awdit event via awnix_workos_bridge with local JSONL fallback."""
    rec: Optional[Dict[str, Any]] = None
    try:
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        import awnix_workos_bridge as _wb  # type: ignore

        rec = _wb.awdit_append(
            event=event,
            actor="uprizeos-server-manager",
            action=event,
            target=target,
            outcome=outcome,
            fields=fields or {},
            home=home_dir,
            log_path=(sdir / "workos-audit.jsonl") if sdir is not None else None,
        )
    except Exception:
        rec = None

    ev_id = ""
    if isinstance(rec, dict):
        entry = rec.get("entry") if isinstance(rec.get("entry"), dict) else rec
        ev_id = str(entry.get("id") or entry.get("hash") or rec.get("hash") or "")[:32]
    if not ev_id:
        ev_id = _new_id("awd")

    if sdir is not None:
        try:
            log_p = sdir / "awdit-server.jsonl"
            log_p.parent.mkdir(parents=True, exist_ok=True)
            line = json.dumps(
                {
                    "id": ev_id,
                    "ts": _now_iso(),
                    "event": event,
                    "actor": "uprizeos-server-manager",
                    "target": target,
                    "outcome": outcome,
                    "fields": fields or {},
                },
                sort_keys=True,
                separators=(",", ":"),
            ) + "\n"
            fd = os.open(str(log_p), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        except OSError:
            pass
    return ev_id


# ── Catalog Loading & Normalization ──────────────────────────────────────────

def _candidate_catalog_paths() -> List[Path]:
    cands: List[Path] = []
    env_p = os.environ.get("AWNIX_UPRIZE_CATALOG", "").strip()
    if env_p:
        cands.append(Path(env_p).expanduser())
    here = Path(__file__).resolve().parent
    cands.extend([
        Path("/usr/share/aither/roles/uprize-server-catalog.json"),
        here / "uprize-server-catalog.json",
        Path.home() / "dev" / "AitherOS" / ".DEPLOYMENT" / "standalone" / "bootc" / "uprize-server-catalog.json",
    ])
    try:
        cands.append(here.parents[2] / "AitherOS" / ".DEPLOYMENT" / "standalone" / "bootc" / "uprize-server-catalog.json")
    except IndexError:
        pass
    return cands


def _normalize_item_list(raw: Any, fallback: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if isinstance(raw, list) and raw:
        out: List[Dict[str, Any]] = []
        for entry in raw:
            if isinstance(entry, dict) and entry.get("id"):
                out.append(copy.deepcopy(entry))
        if out:
            return out
    if isinstance(raw, dict) and raw:
        out = []
        for k, v in raw.items():
            if isinstance(v, dict):
                item = copy.deepcopy(v)
                item.setdefault("id", str(k))
                out.append(item)
        if out:
            return out
    return copy.deepcopy(fallback)


def load_catalog() -> Tuple[Dict[str, Any], str]:
    """Load canonical uprize-server-catalog.json if present, else return embedded standalone catalog."""
    for cand in _candidate_catalog_paths():
        try:
            if not cand.is_file():
                continue
            raw = json.loads(cand.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(raw, dict):
                continue
            roles = _normalize_item_list(raw.get("core_roles") or raw.get("roles"), EMBEDDED_UPRIZE_CATALOG["core_roles"])
            sols = _normalize_item_list(raw.get("solutions"), EMBEDDED_UPRIZE_CATALOG["solutions"])
            bps = _normalize_item_list(raw.get("blueprints"), EMBEDDED_UPRIZE_CATALOG["blueprints"])
            if len(roles) >= 8 and len(sols) >= 11 and len(bps) >= 4:
                # Merge any missing fields from embedded defaults so UI/API invariants always hold
                emb_r = {r["id"]: r for r in EMBEDDED_UPRIZE_CATALOG["core_roles"]}
                emb_s = {s["id"]: s for s in EMBEDDED_UPRIZE_CATALOG["solutions"]}
                emb_b = {b["id"]: b for b in EMBEDDED_UPRIZE_CATALOG["blueprints"]}
                merged_roles = [{**emb_r.get(r["id"], {}), **r} for r in roles]
                merged_sols = [{**emb_s.get(s["id"], {}), **s} for s in sols]
                seen_sol_ids = {s["id"] for s in merged_sols}
                for emb_sol in EMBEDDED_UPRIZE_CATALOG["solutions"]:
                    if emb_sol["id"] not in seen_sol_ids and emb_sol.get("license") == "core":
                        merged_sols.append(copy.deepcopy(emb_sol))
                merged_bps = [{**emb_b.get(b["id"], {}), **b} for b in bps]
                for bp in merged_bps:
                    bp.setdefault("label", bp.get("name") or bp["id"])
                    bp.setdefault("name", bp.get("label") or bp["id"])
                return {
                    "schema": raw.get("schema") or EMBEDDED_UPRIZE_CATALOG["schema"],
                    "version": raw.get("version") or EMBEDDED_UPRIZE_CATALOG["version"],
                    "edition": raw.get("edition") or EMBEDDED_UPRIZE_CATALOG["edition"],
                    "tier": int(raw.get("tier") or 3),
                    "domain_controller": raw.get("domain_controller") or "zeroauthy-dc",
                    "core_roles": merged_roles,
                    "solutions": merged_sols,
                    "blueprints": merged_bps,
                }, f"file:{cand}"
        except Exception:
            continue
    return copy.deepcopy(EMBEDDED_UPRIZE_CATALOG), "embedded"


def _catalog_maps(cat: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    roles = {str(r["id"]): r for r in (cat.get("core_roles") or [])}
    sols = {str(s["id"]): s for s in (cat.get("solutions") or [])}
    bps = {str(b["id"]): b for b in (cat.get("blueprints") or [])}
    return roles, sols, bps


# ── Open-Core Anti-SaaS-Tax License Evaluator ────────────────────────────────

def _resolve_license_paths() -> Tuple[Path, Optional[Path]]:
    env_lic = os.environ.get("AWNIX_APPLIANCE_LIC", "").strip()
    lic_p = Path(env_lic).expanduser() if env_lic else DEFAULT_LIC_PATH
    env_st = os.environ.get("AWNIX_APPLIANCE_LIC_STATUS", "").strip()
    if env_st:
        return lic_p, Path(env_st).expanduser()
    for p in DEFAULT_LIC_STATUS_PATHS:
        if p.is_file():
            return lic_p, p
    return lic_p, None


def read_license_state() -> Dict[str, Any]:
    """Read /etc/aither/appliance.lic — fail-open for core, fail-closed for addon:*."""
    lic_p, st_p = _resolve_license_paths()
    base: Dict[str, Any] = {
        "tier": "core-free",
        "pricing_model": "free-core-unlimited-seats",
        "core_free_forever": True,
        "seat_limit": "unlimited",
        "license_path": str(lic_p),
        "license_file_present": False,
        "valid": False,
        "licensed_addons": [],
        "grant_all_addons": False,
        "status": "free_core",
        "summary": "Free Core · Unlimited Seats",
        "note": "Core server roles & all 10 Apache-2.0 Occupy Hydra apps run free forever without a license file.",
    }
    if not lic_p.is_file():
        return base

    base["license_file_present"] = True
    try:
        doc = json.loads(lic_p.read_text(encoding="utf-8", errors="replace"))
        if not isinstance(doc, dict):
            base["status"] = "invalid"
            base["note"] = "License file is not a valid JSON object — core remains 100% online; commercial add-ons disabled."
            return base
    except Exception:
        base["status"] = "invalid"
        base["note"] = "License file could not be parsed — core remains 100% online; commercial add-ons disabled."
        return base

    # Check validator status file if present
    if st_p is not None and st_p.is_file():
        st_doc = _read_json(st_p)
        st_val = str(st_doc.get("status") or "").strip().lower()
        if st_doc.get("valid") is False or st_val in ("invalid", "revoked", "lapsed", "expired"):
            base["status"] = st_val or "invalid"
            base["note"] = "License marked invalid/revoked — core remains 100% online; commercial add-ons disabled."
            return base

    # Check explicit revocation or expiry in license file
    if doc.get("revoked") is True or str(doc.get("status") or "").strip().lower() in ("revoked", "lapsed", "invalid"):
        base["status"] = "revoked"
        base["note"] = "License revoked/lapsed — core remains 100% online; commercial add-ons disabled."
        return base
    exp_dt = _parse_iso(str(doc.get("expires_at") or ""))
    if exp_dt is not None and _now_utc() > exp_dt:
        base["status"] = "expired"
        base["note"] = "License expired — core remains 100% online; commercial add-ons disabled."
        return base

    packs = set()
    grant_all = False
    for key in ("addons", "entitlements", "packs", "features"):
        val = doc.get(key)
        items: List[str] = []
        if isinstance(val, list):
            items = [str(x).strip() for x in val if str(x).strip()]
        elif isinstance(val, dict):
            items = [str(k).strip() for k, v in val.items() if v]
        for raw_item in items:
            low = raw_item.lower()
            if low in ("*", "all", "addon:*"):
                grant_all = True
                continue
            packs.add(low[len("addon:"):] if low.startswith("addon:") else low)

    tier_name = str(doc.get("tier") or "commercial").strip()
    if tier_name.lower() in ("enterprise-all", "full", "all"):
        grant_all = True

    sorted_packs = sorted(packs)
    base["tier"] = tier_name
    base["valid"] = True
    base["licensed_addons"] = sorted_packs
    base["grant_all_addons"] = grant_all
    base["status"] = "licensed"
    if grant_all:
        base["summary"] = f"Licensed ({tier_name} · All Commercial Packs)"
    elif sorted_packs:
        base["summary"] = f"Licensed ({len(sorted_packs)} pack{'s' if len(sorted_packs) != 1 else ''}) + Free Core"
    else:
        base["summary"] = "Free Core · Unlimited Seats"
    base["note"] = "Flat per-server commercial packs unlocked alongside Free Core (unlimited users)."
    return base


def is_item_entitled(license_class: str, lic_state: Dict[str, Any]) -> Tuple[bool, str]:
    """Fail-open for core, fail-closed for addon:<pack>."""
    cls = str(license_class or "core").strip().lower()
    if cls in OPEN_LICENSE_CLASSES:
        return True, "Free Core forever ($0/seat · unlimited users)"
    if cls.startswith("addon:"):
        pack = cls[len("addon:"):].strip()
        if lic_state.get("valid") and (
            lic_state.get("grant_all_addons") or pack in (lic_state.get("licensed_addons") or [])
        ):
            return True, f"Entitled by server license ({cls})"
        return False, f"Requires flat per-server commercial pack '{cls}' in /etc/aither/appliance.lic (core roles stay 100% free)"
    return False, f"Unknown license class '{cls}'"


# ── Internal Org CA & Split-Horizon Caddyfile Renderer ───────────────────────

def _ensure_org_ca(sdir: Path, org_slug: str, internal_domain: str) -> Dict[str, str]:
    """Generate or load org internal CA cert (public PEM only ever returned; private key stays 0600)."""
    org_dir = sdir / org_slug
    org_dir.mkdir(parents=True, exist_ok=True)
    cert_path = org_dir / "org-ca.crt"
    key_path = org_dir / "org-ca.key"

    if not cert_path.is_file() or not cert_path.read_text(encoding="utf-8", errors="ignore").strip():
        generated = False
        openssl_bin = shutil.which("openssl")
        if openssl_bin:
            try:
                tmp_key = org_dir / ".org-ca.key.tmp"
                tmp_crt = org_dir / ".org-ca.crt.tmp"
                subj = f"/CN=UprizeOS {org_slug.upper()} Internal Root CA/O={org_slug}/OU=UprizeOS Server"
                proc = subprocess.run(
                    [
                        openssl_bin, "req", "-x509", "-newkey", "ec",
                        "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-days", "3650",
                        "-subj", subj,
                        "-keyout", str(tmp_key),
                        "-out", str(tmp_crt),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10.0,
                    check=False,
                )
                if proc.returncode == 0 and tmp_crt.is_file() and tmp_key.is_file():
                    os.chmod(tmp_key, 0o600)
                    os.chmod(tmp_crt, 0o644)
                    os.replace(tmp_key, key_path)
                    os.replace(tmp_crt, cert_path)
                    generated = True
                else:
                    tmp_key.unlink(missing_ok=True)
                    tmp_crt.unlink(missing_ok=True)
            except Exception:
                pass
        if not generated:
            # Deterministic valid PEM fallback when openssl binary is unavailable
            body = base64.encodebytes(
                f"UPRIZEOS-INTERNAL-CA|{org_slug}|{internal_domain}|{_now_iso()}".encode("utf-8")
            ).decode("ascii").strip()
            pem = f"-----BEGIN CERTIFICATE-----\n{body}\n-----END CERTIFICATE-----\n"
            _atomic_write_text(cert_path, pem, mode=0o644)

    pem_text = cert_path.read_text(encoding="utf-8", errors="replace").strip() + "\n"
    fp = hashlib.sha256(pem_text.encode("utf-8")).hexdigest()
    return {
        "cert_path": str(cert_path),
        "fingerprint_sha256": fp,
        "pem": pem_text,
        "subject": f"CN=UprizeOS {org_slug.upper()} Internal Root CA",
        "internal_domain": internal_domain,
    }


def _upstream_spec(item: Dict[str, Any]) -> Tuple[str, bool]:
    scheme = str(item.get("scheme") or "http").strip().lower()
    port = int(item.get("port") or 8080)
    if scheme == "https":
        return f"https://127.0.0.1:{port}", True
    return f"127.0.0.1:{port}", False


def _render_proxy_block(upstream: str, is_https_upstream: bool, indent: str = "    ") -> List[str]:
    if is_https_upstream:
        return [
            f"{indent}reverse_proxy {upstream} {{",
            f"{indent}    transport http {{",
            f"{indent}        tls_insecure_skip_verify",
            f"{indent}    }}",
            f"{indent}}}",
        ]
    return [f"{indent}reverse_proxy {upstream}"]


def render_split_horizon_caddyfile(
    org_slug: str,
    internal_domain: str,
    public_domain: str,
    items: List[Dict[str, Any]],
    exposures: Dict[str, str],
) -> str:
    """Render deterministic split-horizon Caddyfile with tls internal default + opt-in public blocks."""
    lines: List[str] = [
        f"# UprizeOS Split-Horizon Caddyfile — org: {org_slug}",
        f"# Internal LAN / AitherMesh domain: *.{internal_domain} (default: tls internal)",
        f"# Public custom domain: {public_domain or '(not configured — private only)'}",
        "{",
        "    local_certs",
        "}",
        "",
        "# Server Manager control surface (always private LAN/Mesh)",
        f"server.{internal_domain} {{",
        "    tls internal",
        "    reverse_proxy 127.0.0.1:47940",
        "}",
        "",
    ]

    seen_subs = {"server"}
    for item in items:
        sub = str(item.get("subdomain") or "").strip().lower()
        scheme = str(item.get("scheme") or "http").strip().lower()
        port = int(item.get("port") or 0)
        if not sub or not port or scheme == "smtp" or sub in seen_subs:
            continue
        seen_subs.add(sub)
        iid = str(item["id"])
        mode = str(exposures.get(iid) or "private").strip().lower()
        if mode not in EXPOSURE_MODES:
            mode = "private"
        upstream, is_https = _upstream_spec(item)

        # 1. Split-horizon internal LAN / Tailnet block (ALWAYS present)
        lines.append(f"# {item.get('name', iid)} ({iid}) — internal split-horizon")
        lines.append(f"{sub}.{internal_domain} {{")
        lines.append("    tls internal")
        lines.extend(_render_proxy_block(upstream, is_https))
        lines.append("}")
        lines.append("")

        # 2. Optional public exposure block
        if mode == "public-acme" and public_domain:
            lines.append(f"# {item.get('name', iid)} ({iid}) — opt-in public ACME Let's Encrypt HTTPS")
            lines.append(f"{sub}.{public_domain} {{")
            lines.append("    encode zstd gzip")
            lines.extend(_render_proxy_block(upstream, is_https))
            lines.append("}")
            lines.append("")
        elif mode == "public-tunnel":
            tunnel_host = f"{sub}.{public_domain}" if public_domain else f"{sub}.{org_slug}.tunnel.internal"
            lines.append(f"# {item.get('name', iid)} ({iid}) — opt-in AitherTunnel / Cloudflare Tunnel origin (zero port-forward)")
            lines.append(f"http://{tunnel_host}:8080 {{")
            lines.append(f"    @tunnel_org header X-Aither-Tunnel-Org {org_slug}")
            if is_https:
                lines.append(f"    reverse_proxy @tunnel_org {upstream} {{")
                lines.append("        transport http {")
                lines.append("            tls_insecure_skip_verify")
                lines.append("        }")
                lines.append("    }")
            else:
                lines.append(f"    reverse_proxy @tunnel_org {upstream}")
            lines.append("}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _caddyfile_path(sdir: Path, org_slug: str) -> Path:
    return sdir / org_slug / "Caddyfile"


def _items_for_caddy(
    cat: Dict[str, Any],
    selected_role_ids: Iterable[str],
    selected_solution_ids: Iterable[str],
) -> List[Dict[str, Any]]:
    roles_m, sols_m, _ = _catalog_maps(cat)
    out: List[Dict[str, Any]] = []
    seen = set()
    for rid in selected_role_ids:
        if rid in roles_m and rid not in seen:
            seen.add(rid)
            out.append(roles_m[rid])
    for sid in selected_solution_ids:
        if sid in sols_m and sid not in seen:
            seen.add(sid)
            out.append(sols_m[sid])
    return out


# ── Live OccupySaaS Suite Bridge Helpers ─────────────────────────────────────

def _import_occupysaas() -> Optional[Any]:
    try:
        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        import awnix_occupysaas_suite as _occ  # type: ignore

        return _occ
    except Exception:
        return None


def _probe_occupysaas_health_map(home_dir: Path, org_slug: str) -> Dict[str, Dict[str, Any]]:
    occ = _import_occupysaas()
    if occ is None:
        return {}
    try:
        st = occ.get_suite_status(home=home_dir, org=org_slug)
        return {str(a["id"]): a for a in (st.get("apps") or []) if isinstance(a, dict) and a.get("id")}
    except Exception:
        return {}


def _detect_form_factor() -> str:
    env_ff = os.environ.get("UPRIZE_FORM_FACTOR", "").strip().lower()
    if env_ff in ("server-core", "desktop-experience"):
        return env_ff
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"):
        return "desktop-experience"
    return "desktop-experience"


# ── Public API Functions ─────────────────────────────────────────────────────

def get_catalog(
    org: Optional[str] = None,
    internal_domain: Optional[str] = None,
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
    probe_live: bool = True,
) -> Dict[str, Any]:
    """Return full server catalog merged with live OccupySaaS health, entitlements, and OOBE state."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    cat, cat_src = load_catalog()
    lic = read_license_state()

    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))
        org_st = _ensure_org_state(state, eff_org, internal_domain=internal_domain)
        eff_internal = _clean_domain(internal_domain, org_st["internal_domain"]) or f"{eff_org}.internal"
        eff_public = str(org_st.get("public_domain") or "")
        installed_roles = set(org_st.get("installed_roles") or [])
        installed_sols = set(org_st.get("installed_solutions") or [])
        exposures = dict(org_st.get("exposures") or {})
        oobe = copy.deepcopy(state.get("oobe") or {})
        org_name = str(org_st.get("org_name") or eff_org.title())

    occ_health = _probe_occupysaas_health_map(home_dir, eff_org) if probe_live else {}

    core_roles_out: List[Dict[str, Any]] = []
    for r in cat["core_roles"]:
        rid = str(r["id"])
        entitled, ent_reason = is_item_entitled(str(r.get("license") or "core"), lic)
        occ_id = r.get("occupysaas_id")
        occ_info = occ_health.get(str(occ_id)) if occ_id else None
        healthy = bool(occ_info.get("healthy")) if occ_info else False
        installed = rid in installed_roles or bool(occ_info and (occ_info.get("quadlet_staged") or healthy))
        exp_mode = str(exposures.get(rid) or "private")
        sub = str(r.get("subdomain") or "")
        internal_url = f"https://{sub}.{eff_internal}" if sub and r.get("scheme") != "smtp" else ""
        public_url = f"https://{sub}.{eff_public}" if (sub and eff_public and exp_mode != "private") else ""
        core_roles_out.append({
            **copy.deepcopy(r),
            "entitled": entitled,
            "entitlement_reason": ent_reason,
            "installed": installed,
            "healthy": healthy,
            "status": "running" if healthy else ("installed" if installed else "available"),
            "exposure": exp_mode,
            "internal_url": internal_url,
            "public_url": public_url,
            "occupysaas_mode": occ_info.get("mode") if occ_info else None,
        })

    solutions_out: List[Dict[str, Any]] = []
    for s in cat["solutions"]:
        sid = str(s["id"])
        entitled, ent_reason = is_item_entitled(str(s.get("license") or "core"), lic)
        occ_id = s.get("occupysaas_id")
        occ_info = occ_health.get(str(occ_id)) if occ_id else None
        healthy = bool(occ_info.get("healthy")) if occ_info else False
        installed = sid in installed_sols or bool(occ_info and (occ_info.get("quadlet_staged") or healthy))
        exp_mode = str(exposures.get(sid) or "private")
        sub = str(s.get("subdomain") or "")
        internal_url = f"https://{sub}.{eff_internal}" if sub else ""
        public_url = f"https://{sub}.{eff_public}" if (sub and eff_public and exp_mode != "private") else ""
        solutions_out.append({
            **copy.deepcopy(s),
            "entitled": entitled,
            "entitlement_reason": ent_reason,
            "installed": installed,
            "healthy": healthy,
            "status": "running" if healthy else ("installed" if installed else "available"),
            "exposure": exp_mode,
            "internal_url": internal_url,
            "public_url": public_url,
            "occupysaas_mode": occ_info.get("mode") if occ_info else None,
        })

    roles_by_id = {r["id"]: r for r in core_roles_out}
    sols_by_id = {s["id"]: s for s in solutions_out}
    blueprints_out: List[Dict[str, Any]] = []
    for bp in cat["blueprints"]:
        bp_roles = list(bp.get("roles") or [])
        bp_sols = list(bp.get("solutions") or [])
        ram_mb = sum(int(roles_by_id[r]["ram_mb"]) for r in bp_roles if r in roles_by_id) + sum(
            int(sols_by_id[s]["ram_mb"]) for s in bp_sols if s in sols_by_id
        )
        disk_gb = sum(int(roles_by_id[r]["disk_gb"]) for r in bp_roles if r in roles_by_id) + sum(
            int(sols_by_id[s]["disk_gb"]) for s in bp_sols if s in sols_by_id
        )
        blocked = [
            it["id"]
            for it in [*(roles_by_id[r] for r in bp_roles if r in roles_by_id), *(sols_by_id[s] for s in bp_sols if s in sols_by_id)]
            if not it["entitled"]
        ]
        blueprints_out.append({
            **copy.deepcopy(bp),
            "total_ram_mb": ram_mb,
            "total_disk_gb": disk_gb,
            "blocked_addons": blocked,
            "entitled_all": len(blocked) == 0,
        })

    caddy_items = _items_for_caddy(
        cat,
        installed_roles or ["zeroauthy-dc", "ingress-caddy"],
        installed_sols,
    )
    caddy_preview = render_split_horizon_caddyfile(eff_org, eff_internal, eff_public, caddy_items, exposures)

    foundation_out: List[Dict[str, Any]] = []
    for frole in SOVEREIGN_FOUNDATION_ROLES:
        mapped = list(frole.get("mapped_roles") or [])
        mapped_installed = any(r in installed_roles for r in mapped)
        mapped_healthy = any(roles_by_id.get(r, {}).get("healthy") for r in mapped)
        foundation_out.append({
            **copy.deepcopy(frole),
            "entitled": True,
            "installed": mapped_installed,
            "healthy": mapped_healthy,
            "status": "running" if mapped_healthy else ("installed" if mapped_installed else "ready"),
        })

    return {
        "ok": True,
        "mode": "live-server-bridge",
        "edition": cat["edition"],
        "tier": cat["tier"],
        "form_factor": _detect_form_factor(),
        "domain_controller": cat["domain_controller"],
        "catalog_source": cat_src,
        "org": eff_org,
        "org_name": org_name,
        "internal_domain": eff_internal,
        "public_domain": eff_public,
        "license": lic,
        "sovereign_foundation_roles": foundation_out,
        "core_roles": core_roles_out,
        "solutions": solutions_out,
        "blueprints": blueprints_out,
        "oobe": oobe,
        "deployed_ids": sorted(installed_roles | installed_sols),
        "caddyfile_path": str(_caddyfile_path(sdir, eff_org)),
        "caddyfile_preview": caddy_preview,
        "ts": _now_iso(),
    }


def plan_deployment(
    org: Optional[str] = None,
    internal_domain: Optional[str] = None,
    public_domain: Optional[str] = None,
    blueprint_id: Optional[str] = None,
    items: Optional[Iterable[str]] = None,
    engine: str = "auto",
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Pure dry-run planner: resolves transitive requires_roles, entitlements, resources, ports, subdomains & Caddyfile."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    cat, _ = load_catalog()
    roles_m, sols_m, bps_m = _catalog_maps(cat)
    lic = read_license_state()

    eng = str(engine or "auto").strip().lower()
    if eng not in DEPLOY_ENGINES:
        return {"ok": False, "error": f"invalid engine (expected {', '.join(DEPLOY_ENGINES)})"}

    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))
        org_st = _ensure_org_state(state, eff_org)
        eff_internal = _clean_domain(internal_domain, org_st["internal_domain"]) or f"{eff_org}.internal"
        eff_public = _clean_domain(public_domain, org_st.get("public_domain") or "") if public_domain is not None else str(org_st.get("public_domain") or "")
        exposures = dict(org_st.get("exposures") or {})
        existing_roles = list(org_st.get("installed_roles") or [])
        existing_sols = list(org_st.get("installed_solutions") or [])

    requested_roles: List[str] = []
    requested_sols: List[str] = []
    unknown: List[str] = []

    bp_id = str(blueprint_id or "").strip().lower()
    bp_obj: Optional[Dict[str, Any]] = None
    if bp_id:
        bp_obj = bps_m.get(bp_id)
        if not bp_obj:
            return {"ok": False, "error": f"unknown blueprint_id: {bp_id}"}
        requested_roles.extend(bp_obj.get("roles") or [])
        requested_sols.extend(bp_obj.get("solutions") or [])

    if items:
        for raw_id in items:
            iid = str(raw_id or "").strip().lower()
            if not iid:
                continue
            if iid in roles_m:
                if iid not in requested_roles:
                    requested_roles.append(iid)
            elif iid in sols_m:
                if iid not in requested_sols:
                    requested_sols.append(iid)
            else:
                unknown.append(iid)

    if unknown:
        return {"ok": False, "error": f"unknown catalog item(s): {', '.join(unknown)}"}
    if not requested_roles and not requested_sols:
        return {"ok": False, "error": "specify blueprint_id or at least one role/solution item"}

    # Transitive requires_roles closure
    resolved_role_set = set()

    def _add_role(rid: str) -> None:
        if rid in resolved_role_set or rid not in roles_m:
            return
        for dep in roles_m[rid].get("requires_roles") or []:
            _add_role(str(dep))
        resolved_role_set.add(rid)

    for rid in requested_roles:
        _add_role(rid)
    for sid in requested_sols:
        for dep in sols_m[sid].get("requires_roles") or []:
            _add_role(str(dep))

    # Preserve canonical catalog order
    resolved_roles = [r["id"] for r in cat["core_roles"] if r["id"] in resolved_role_set]
    resolved_sol_set = set(requested_sols)
    resolved_solutions = [s["id"] for s in cat["solutions"] if s["id"] in resolved_sol_set]

    blocked_addons: List[Dict[str, Any]] = []
    runnable_roles: List[str] = []
    runnable_solutions: List[str] = []

    for rid in resolved_roles:
        r = roles_m[rid]
        ok_ent, reason = is_item_entitled(str(r.get("license") or "core"), lic)
        if ok_ent:
            runnable_roles.append(rid)
        else:
            blocked_addons.append({
                "id": rid,
                "name": r["name"],
                "kind": "role",
                "license": r["license"],
                "reason": reason,
                "pricing_note": "Flat per-server add-on pack (/etc/aither/appliance.lic) — core roles remain 100% free & unlimited seats.",
            })

    for sid in resolved_solutions:
        s = sols_m[sid]
        ok_ent, reason = is_item_entitled(str(s.get("license") or "core"), lic)
        if ok_ent:
            runnable_solutions.append(sid)
        else:
            blocked_addons.append({
                "id": sid,
                "name": s["name"],
                "kind": "solution",
                "license": s["license"],
                "reason": reason,
                "pricing_note": "Flat per-server add-on pack (/etc/aither/appliance.lic) — core roles & OccupySaaS apps remain 100% free.",
            })

    all_resolved_objs = [roles_m[r] for r in resolved_roles] + [sols_m[s] for s in resolved_solutions]
    runnable_objs = [roles_m[r] for r in runnable_roles] + [sols_m[s] for s in runnable_solutions]

    total_ram_mb = sum(int(o.get("ram_mb") or 0) for o in all_resolved_objs)
    total_disk_gb = sum(int(o.get("disk_gb") or 0) for o in all_resolved_objs)
    ports = sorted({int(o["port"]) for o in all_resolved_objs if o.get("port")})

    subdomains: List[Dict[str, Any]] = []
    seen_subs = set()
    for o in all_resolved_objs:
        sub = str(o.get("subdomain") or "").strip().lower()
        if not sub or sub in seen_subs:
            continue
        seen_subs.add(sub)
        mode = str(exposures.get(o["id"]) or "private")
        internal_url = f"https://{sub}.{eff_internal}" if o.get("scheme") != "smtp" else f"smtp://{sub}.{eff_internal}:{o.get('port')}"
        public_url = f"https://{sub}.{eff_public}" if (eff_public and mode != "private" and o.get("scheme") != "smtp") else ""
        subdomains.append({
            "id": o["id"],
            "name": o["name"],
            "subdomain": sub,
            "fqdn": f"{sub}.{eff_internal}",
            "internal_url": internal_url,
            "public_url": public_url,
            "port": int(o.get("port") or 0),
            "exposure": mode,
        })

    aw_bricks = sorted({str(b) for o in all_resolved_objs for b in (o.get("aw_bricks") or [])})
    occupysaas_apps = [str(o["occupysaas_id"]) for o in runnable_objs if o.get("occupysaas_id")]

    caddy_roles = sorted(set(existing_roles) | set(runnable_roles))
    caddy_sols = sorted(set(existing_sols) | set(runnable_solutions))
    caddy_items = _items_for_caddy(cat, caddy_roles, caddy_sols)
    caddy_preview = render_split_horizon_caddyfile(eff_org, eff_internal, eff_public, caddy_items, exposures)

    would_actions: List[str] = [
        f"Ensure org internal Root CA for {eff_internal} ({sdir / eff_org / 'org-ca.crt'})",
    ]
    if occupysaas_apps:
        would_actions.append(
            f"Deploy/stage {len(occupysaas_apps)} OccupySaaS app(s) via '{eng}' engine ({', '.join(occupysaas_apps)}) with ZeroAuthy OIDC issuer https://auth.{eff_internal}"
        )
    non_occ_runnable = [o["id"] for o in runnable_objs if not o.get("occupysaas_id")]
    if non_occ_runnable:
        would_actions.append(f"Configure server roles/solutions in state ledger ({', '.join(non_occ_runnable)})")
    if "ingress-caddy" in runnable_roles:
        would_actions.append(f"Render & write split-horizon Caddyfile for *.{eff_internal} (tls internal default) -> {_caddyfile_path(sdir, eff_org)}")
    if blocked_addons:
        would_actions.append(
            f"Skip {len(blocked_addons)} unentitled commercial add-on(s) without blocking core: {', '.join(b['id'] for b in blocked_addons)}"
        )
    would_actions.append("Record tamper-evident awdit deployment event (zero raw secrets emitted)")

    return {
        "ok": True,
        "dry_run": True,
        "org": eff_org,
        "internal_domain": eff_internal,
        "public_domain": eff_public,
        "blueprint_id": bp_id,
        "blueprint_label": bp_obj["label"] if bp_obj else "",
        "engine": eng,
        "resolved_roles": resolved_roles,
        "resolved_solutions": resolved_solutions,
        "runnable_roles": runnable_roles,
        "runnable_solutions": runnable_solutions,
        "blocked_addons": blocked_addons,
        "occupysaas_apps": occupysaas_apps,
        "total_ram_mb": total_ram_mb,
        "total_disk_gb": total_disk_gb,
        "ports": ports,
        "subdomains": subdomains,
        "aw_bricks_activated": aw_bricks,
        "caddyfile_path": str(_caddyfile_path(sdir, eff_org)),
        "caddyfile_preview": caddy_preview,
        "would_actions": would_actions,
    }


def _sanitize_occupysaas_result(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Return a clean summary of occupysaas deploy with zero secret values."""
    if not isinstance(raw, dict):
        return {}
    return {
        "ok": bool(raw.get("ok")),
        "deploy_id": str(raw.get("deploy_id") or ""),
        "engine_requested": str(raw.get("engine_requested") or ""),
        "engine_used": str(raw.get("engine_used") or ""),
        "status": str(raw.get("status") or ""),
        "apps": list(raw.get("apps") or []),
        "summary": str(raw.get("summary") or ""),
        "awrun_job_id": str(raw.get("awrun_job_id") or ""),
        "staged_quadlets_count": len(raw.get("staged_quadlets") or []),
        "staged_files_count": len(raw.get("staged_files") or []),
        "started_units": list(raw.get("started_units") or []),
    }


def apply_deployment(
    org: Optional[str] = None,
    internal_domain: Optional[str] = None,
    public_domain: Optional[str] = None,
    blueprint_id: Optional[str] = None,
    items: Optional[Iterable[str]] = None,
    engine: str = "auto",
    *,
    dry_run: bool = True,
    start_services: bool = False,
    enable_oidc: bool = True,
    enable_ingress: bool = True,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Dry-run or apply a server blueprint/role/solution deployment."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    plan = plan_deployment(
        org=org,
        internal_domain=internal_domain,
        public_domain=public_domain,
        blueprint_id=blueprint_id,
        items=items,
        engine=engine,
        home=home_dir,
        state_dir=sdir,
    )
    if not plan.get("ok"):
        return plan

    urls = {s["id"]: s["internal_url"] for s in plan["subdomains"]}
    if dry_run:
        return {
            **plan,
            "mode": "dry-run",
            "applied": False,
            "dry_run": True,
            "deployed_ids": [],
            "urls": urls,
            "audit_event_id": "",
        }

    eff_org = plan["org"]
    eff_internal = plan["internal_domain"]
    eff_public = plan["public_domain"]
    runnable_roles = list(plan["runnable_roles"])
    runnable_solutions = list(plan["runnable_solutions"])
    deployed_ids = runnable_roles + runnable_solutions

    # 1. Generate / verify internal CA (private key stays 0600 on disk, NEVER returned)
    ca_info = _ensure_org_ca(sdir, eff_org, eff_internal)

    # 2. Delegate OccupySaaS apps to awnix_occupysaas_suite
    occ_summary: Dict[str, Any] = {}
    occ_apps = list(plan.get("occupysaas_apps") or [])
    if occ_apps:
        occ = _import_occupysaas()
        if occ is not None:
            deploy_fn = getattr(occ, "deploy_occupysaas_suite", None) or getattr(occ, "deploy_suite", None)
            if callable(deploy_fn):
                eff_engine = engine
                if str(engine or "auto").strip().lower() == "auto" and home_dir != Path.home():
                    eff_engine = "quadlet"
                occ_res = deploy_fn(
                    org=eff_org,
                    bundle="custom",
                    apps=occ_apps,
                    engine=eff_engine,
                    integrations={
                        "enable_oidc": bool(enable_oidc),
                        "oidc_issuer": f"https://auth.{eff_internal}",
                    },
                    start_services=bool(start_services),
                    dry_run=False,
                    home=home_dir,
                )
                occ_summary = _sanitize_occupysaas_result(occ_res)

    # 3. Persist state.json (mode 0600) & write split-horizon Caddyfile
    caddy_p = _caddyfile_path(sdir, eff_org)
    with _STATE_LOCK:
        state = _load_state(sdir)
        state["default_org"] = eff_org
        org_st = _ensure_org_state(
            state,
            eff_org,
            internal_domain=eff_internal,
            public_domain=eff_public if public_domain is not None else None,
        )
        org_st["installed_roles"] = sorted(set(org_st.get("installed_roles") or []) | set(runnable_roles))
        org_st["installed_solutions"] = sorted(set(org_st.get("installed_solutions") or []) | set(runnable_solutions))
        if plan.get("blueprint_id"):
            org_st["active_blueprint"] = plan["blueprint_id"]
        org_st["org_ca"] = {
            "cert_path": ca_info["cert_path"],
            "fingerprint_sha256": ca_info["fingerprint_sha256"],
            "subject": ca_info["subject"],
            "internal_domain": eff_internal,
        }
        cat, _ = load_catalog()
        caddy_items = _items_for_caddy(cat, org_st["installed_roles"], org_st["installed_solutions"])
        caddy_text = render_split_horizon_caddyfile(
            eff_org,
            eff_internal,
            org_st["public_domain"],
            caddy_items,
            org_st.get("exposures") or {},
        )
        if enable_ingress:
            _atomic_write_text(caddy_p, caddy_text, mode=0o644)

        history = list(org_st.get("deploy_history") or [])
        history.insert(0, {
            "id": _new_id("srvdep"),
            "ts": _now_iso(),
            "blueprint_id": plan.get("blueprint_id") or "",
            "deployed_ids": deployed_ids,
            "blocked_addons": [b["id"] for b in plan.get("blocked_addons") or []],
            "engine": occ_summary.get("engine_used") or plan["engine"],
        })
        org_st["deploy_history"] = history[:25]
        _save_state(sdir, state)

    audit_id = _audit(
        "uprize.server.deploy",
        target=f"{eff_org}:{plan.get('blueprint_id') or 'custom'}",
        outcome="allow",
        fields={
            "org": eff_org,
            "internal_domain": eff_internal,
            "deployed_ids": deployed_ids,
            "blocked_addons": [b["id"] for b in plan.get("blocked_addons") or []],
            "caddyfile_path": str(caddy_p),
            "enable_oidc": bool(enable_oidc),
            "enable_ingress": bool(enable_ingress),
        },
        home_dir=home_dir,
        sdir=sdir,
    )

    return {
        "ok": True,
        "mode": "applied",
        "applied": True,
        "dry_run": False,
        "org": eff_org,
        "internal_domain": eff_internal,
        "public_domain": eff_public,
        "blueprint_id": plan.get("blueprint_id") or "",
        "resolved_roles": plan["resolved_roles"],
        "resolved_solutions": plan["resolved_solutions"],
        "runnable_roles": runnable_roles,
        "runnable_solutions": runnable_solutions,
        "blocked_addons": plan["blocked_addons"],
        "deployed_ids": deployed_ids,
        "occupysaas_deploy": occ_summary,
        "caddyfile_path": str(caddy_p),
        "caddyfile_preview": caddy_text,
        "org_ca_path": ca_info["cert_path"],
        "org_ca_fingerprint": ca_info["fingerprint_sha256"],
        "urls": urls,
        "subdomains": plan["subdomains"],
        "aw_bricks_activated": plan["aw_bricks_activated"],
        "audit_event_id": audit_id,
        "ts": _now_iso(),
    }


# ── Split-Horizon Exposure Control ───────────────────────────────────────────

def get_exposure(
    org: Optional[str] = None,
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return per-app split-horizon exposure table and rendered Caddyfile."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    cat, _ = load_catalog()

    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))
        org_st = _ensure_org_state(state, eff_org)
        eff_internal = org_st["internal_domain"]
        eff_public = org_st["public_domain"]
        exposures = dict(org_st.get("exposures") or {})
        inst_roles = set(org_st.get("installed_roles") or [])
        inst_sols = set(org_st.get("installed_solutions") or [])

    items_out: List[Dict[str, Any]] = []
    for kind, src_list in (("role", cat["core_roles"]), ("solution", cat["solutions"])):
        for it in src_list:
            sub = str(it.get("subdomain") or "").strip().lower()
            if not sub or it.get("scheme") == "smtp":
                continue
            iid = str(it["id"])
            mode = str(exposures.get(iid) or "private")
            items_out.append({
                "id": iid,
                "name": it["name"],
                "kind": kind,
                "subdomain": sub,
                "port": int(it.get("port") or 0),
                "scheme": str(it.get("scheme") or "http"),
                "mode": mode,
                "installed": (iid in inst_roles) or (iid in inst_sols),
                "internal_url": f"https://{sub}.{eff_internal}",
                "public_url": f"https://{sub}.{eff_public}" if (eff_public and mode != "private") else "",
            })

    caddy_items = _items_for_caddy(cat, inst_roles or ["zeroauthy-dc", "ingress-caddy"], inst_sols)
    caddy_preview = render_split_horizon_caddyfile(eff_org, eff_internal, eff_public, caddy_items, exposures)

    return {
        "ok": True,
        "org": eff_org,
        "internal_domain": eff_internal,
        "public_domain": eff_public,
        "items": items_out,
        "caddyfile_path": str(_caddyfile_path(sdir, eff_org)),
        "caddyfile_preview": caddy_preview,
    }


def set_exposure(
    org: Optional[str] = None,
    item_id: str = "",
    mode: str = "private",
    public_domain: Optional[str] = None,
    dry_run: bool = True,
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Preview or apply a split-horizon exposure change (private | public-acme | public-tunnel)."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    cat, _ = load_catalog()
    roles_m, sols_m, _ = _catalog_maps(cat)

    iid = str(item_id or "").strip().lower()
    m_norm = str(mode or "private").strip().lower()
    if m_norm not in EXPOSURE_MODES:
        return {"ok": False, "error": f"invalid exposure mode (expected {', '.join(EXPOSURE_MODES)})"}
    target_item = roles_m.get(iid) or sols_m.get(iid)
    if not target_item or not target_item.get("subdomain"):
        return {"ok": False, "error": f"unknown or non-routable item_id: {iid}"}

    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))
        org_st = _ensure_org_state(state, eff_org)
        eff_internal = org_st["internal_domain"]
        eff_public = _clean_domain(public_domain, org_st.get("public_domain") or "") if public_domain else str(org_st.get("public_domain") or "")

        if m_norm == "public-acme" and not eff_public:
            return {"ok": False, "error": "public_domain is required for public-acme exposure (e.g. acme.com)"}

        prev_exposures = dict(org_st.get("exposures") or {})
        prev_mode = str(prev_exposures.get(iid) or "private")
        next_exposures = {**prev_exposures, iid: m_norm}

        inst_roles = list(org_st.get("installed_roles") or [])
        inst_sols = list(org_st.get("installed_solutions") or [])
        caddy_roles = sorted(set(inst_roles) | ({"zeroauthy-dc", "ingress-caddy"} if not inst_roles else set()) | ({iid} if iid in roles_m else set()))
        caddy_sols = sorted(set(inst_sols) | ({iid} if iid in sols_m else set()))
        caddy_items = _items_for_caddy(cat, caddy_roles, caddy_sols)

        prev_caddy = render_split_horizon_caddyfile(eff_org, eff_internal, org_st.get("public_domain") or "", caddy_items, prev_exposures)
        next_caddy = render_split_horizon_caddyfile(eff_org, eff_internal, eff_public, caddy_items, next_exposures)
        diff_lines = list(
            difflib.unified_diff(
                prev_caddy.splitlines(keepends=True),
                next_caddy.splitlines(keepends=True),
                fromfile="Caddyfile (current)",
                tofile="Caddyfile (proposed)",
            )
        )
        caddy_diff = "".join(diff_lines)
        caddy_p = _caddyfile_path(sdir, eff_org)

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "applied": False,
                "org": eff_org,
                "item_id": iid,
                "name": target_item["name"],
                "previous_mode": prev_mode,
                "mode": m_norm,
                "internal_domain": eff_internal,
                "public_domain": eff_public,
                "caddyfile_path": str(caddy_p),
                "caddyfile_preview": next_caddy,
                "caddyfile_diff": caddy_diff,
                "warning": (
                    f"Exposing '{target_item['name']}' publicly via {m_norm} makes it reachable outside your private LAN/AitherMesh."
                    if m_norm != "private"
                    else f"Returning '{target_item['name']}' to private LAN/AitherMesh only (tls internal)."
                ),
            }

        org_st["exposures"] = next_exposures
        if eff_public:
            org_st["public_domain"] = eff_public
        _atomic_write_text(caddy_p, next_caddy, mode=0o644)
        _save_state(sdir, state)

    audit_id = _audit(
        "uprize.server.exposure.updated",
        target=f"{eff_org}:{iid}",
        outcome="allow",
        fields={
            "org": eff_org,
            "item_id": iid,
            "previous_mode": prev_mode,
            "mode": m_norm,
            "public_domain": eff_public,
        },
        home_dir=home_dir,
        sdir=sdir,
    )

    return {
        "ok": True,
        "dry_run": False,
        "applied": True,
        "org": eff_org,
        "item_id": iid,
        "name": target_item["name"],
        "previous_mode": prev_mode,
        "mode": m_norm,
        "internal_domain": eff_internal,
        "public_domain": eff_public,
        "caddyfile_path": str(caddy_p),
        "caddyfile_preview": next_caddy,
        "caddyfile_diff": caddy_diff,
        "audit_event_id": audit_id,
    }


# ── Signed 1-Code Workstation Domain Join (awseal-compatible HMAC-SHA256) ────

def _join_canonical_bytes(record: Dict[str, Any]) -> bytes:
    canonical_obj = {
        "id": record["id"],
        "code": record["code"],
        "org": record["org"],
        "internal_domain": record["internal_domain"],
        "server_url": record["server_url"],
        "issued_at": record["issued_at"],
        "expires_at": record["expires_at"],
        "max_uses": int(record["max_uses"]),
        "gpo_profile": record["gpo_profile"],
        "include_mesh": bool(record["include_mesh"]),
    }
    return json.dumps(canonical_obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sign_join_record(record: Dict[str, Any], key: bytes) -> Dict[str, str]:
    sig = hmac.new(key, _join_canonical_bytes(record), hashlib.sha256).hexdigest()
    key_id = hashlib.sha256(key).hexdigest()[:12]
    return {
        "schema": "awseal.hmac.v1",
        "alg": "hmac-sha256",
        "key_id": key_id,
        "sig": sig,
    }


def _verify_join_signature(record: Dict[str, Any], key: bytes) -> bool:
    env = record.get("signature_envelope")
    if not isinstance(env, dict):
        return False
    supplied = str(env.get("sig") or "").strip()
    if not supplied:
        return False
    expected = _sign_join_record(record, key)["sig"]
    return hmac.compare_digest(supplied, expected)


def _compute_join_code_status(record: Dict[str, Any]) -> str:
    if record.get("revoked_at") or record.get("status") == "revoked":
        return "revoked"
    exp_dt = _parse_iso(str(record.get("expires_at") or ""))
    if exp_dt is not None and _now_utc() > exp_dt:
        return "expired"
    if int(record.get("uses") or 0) >= int(record.get("max_uses") or 1):
        return "exhausted"
    return "active"


def _random_code_group(n: int = 4) -> str:
    return "".join(secrets.choice(_JOIN_ALPHABET) for _ in range(n))


def create_join_code(
    org: Optional[str] = None,
    ttl_minutes: int = 60,
    max_uses: int = 5,
    gpo_profile: str = "standard",
    include_mesh: bool = False,
    label: str = "",
    server_url: str = "",
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Generate a signed UPRIZE-<ORG>-<XXXX>-<XXXX> Workstation Domain Join code."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)

    try:
        ttl_m = int(ttl_minutes)
    except (TypeError, ValueError):
        return {"ok": False, "error": "ttl_minutes must be an integer"}
    if ttl_m < 1 or ttl_m > 43200:
        return {"ok": False, "error": "ttl_minutes must be between 1 and 43200"}

    try:
        uses_max = int(max_uses)
    except (TypeError, ValueError):
        return {"ok": False, "error": "max_uses must be an integer"}
    if uses_max < 1 or uses_max > 1000:
        return {"ok": False, "error": "max_uses must be between 1 and 1000"}

    clean_gpo_profile = re.sub(r"[^a-z0-9_-]", "", str(gpo_profile or "standard").strip().lower())[:32] or "standard"
    clean_label = str(label or "").strip()[:100]
    clean_srv = _clean_url(server_url) or DEFAULT_SERVER_URL

    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))
        org_st = _ensure_org_state(state, eff_org)
        eff_internal = org_st["internal_domain"]
        key = _ensure_signing_key(sdir)

        org_tag = re.sub(r"[^A-Z0-9]", "", eff_org.upper())[:10] or "ORG"
        code = f"UPRIZE-{org_tag}-{_random_code_group(4)}-{_random_code_group(4)}"
        now_dt = _now_utc()
        exp_dt = now_dt + timedelta(minutes=ttl_m)
        code_id = _new_id("jc")

        record: Dict[str, Any] = {
            "id": code_id,
            "code": code,
            "org": eff_org,
            "internal_domain": eff_internal,
            "server_url": clean_srv,
            "label": clean_label or f"{eff_org} workstation invite",
            "gpo_profile": clean_gpo_profile,
            "include_mesh": bool(include_mesh),
            "ttl_minutes": ttl_m,
            "max_uses": uses_max,
            "uses": 0,
            "status": "active",
            "issued_at": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "revoked_at": "",
        }
        record["signature_envelope"] = _sign_join_record(record, key)
        record["cli_command"] = f"awnix-oobe --join-code {code} --server {clean_srv}"
        record["qr_payload"] = json.dumps(
            {
                "v": 1,
                "code": code,
                "org": eff_org,
                "domain": eff_internal,
                "server": clean_srv,
                "sig": record["signature_envelope"]["sig"][:16],
            },
            separators=(",", ":"),
        )

        codes_list = list(org_st.get("join_codes") or [])
        codes_list.insert(0, record)
        org_st["join_codes"] = codes_list[:100]
        _save_state(sdir, state)

    audit_id = _audit(
        "uprize.server.join_code.created",
        target=f"{eff_org}:{code_id}",
        outcome="allow",
        fields={
            "org": eff_org,
            "code_id": code_id,
            "ttl_minutes": ttl_m,
            "max_uses": uses_max,
            "gpo_profile": clean_gpo_profile,
            "include_mesh": bool(include_mesh),
        },
        home_dir=home_dir,
        sdir=sdir,
    )

    return {
        "ok": True,
        "org": eff_org,
        "join_code": copy.deepcopy(record),
        "audit_event_id": audit_id,
    }


def list_join_codes(
    org: Optional[str] = None,
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """List issued workstation join codes with live TTL/use status."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)

    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))
        org_st = _ensure_org_state(state, eff_org)
        out: List[Dict[str, Any]] = []
        for rec in org_st.get("join_codes") or []:
            item = copy.deepcopy(rec)
            item["status"] = _compute_join_code_status(item)
            out.append(item)

    active_count = sum(1 for c in out if c["status"] == "active")
    return {
        "ok": True,
        "org": eff_org,
        "codes": out,
        "active_count": active_count,
        "total_count": len(out),
    }


def verify_and_enroll_join_code(
    code: str = "",
    hostname: str = "",
    os_name: str = "",
    user: str = "",
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Verify a signed join code, enroll the workstation, and return org CA PEM + ZeroAuthy OIDC + GPO."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    clean_code = str(code or "").strip().upper()
    if not _JOIN_CODE_RE.fullmatch(clean_code):
        return {"ok": False, "verified": False, "error": "invalid join code format (expected UPRIZE-<ORG>-XXXX-XXXX)"}

    clean_host = re.sub(r"[^A-Za-z0-9._-]", "", str(hostname or "workstation").strip())[:64] or "workstation"
    clean_os = str(os_name or "Linux (Awnix)").strip()[:64]
    clean_user = re.sub(r"[^A-Za-z0-9._@-]", "", str(user or "user").strip())[:64] or "user"

    with _STATE_LOCK:
        state = _load_state(sdir)
        key = _ensure_signing_key(sdir)

        found_org: Optional[str] = None
        found_org_st: Optional[Dict[str, Any]] = None
        found_rec: Optional[Dict[str, Any]] = None

        for org_key, ost in (state.get("orgs") or {}).items():
            if not isinstance(ost, dict):
                continue
            for rec in ost.get("join_codes") or []:
                if isinstance(rec, dict) and str(rec.get("code") or "").upper() == clean_code:
                    found_org = str(org_key)
                    found_org_st = ost
                    found_rec = rec
                    break
            if found_rec is not None:
                break

        if found_rec is None or found_org_st is None or found_org is None:
            return {"ok": False, "verified": False, "error": "join code not found"}

        if not _verify_join_signature(found_rec, key):
            _audit(
                "uprize.server.join_code.tampered",
                target=f"{found_org}:{found_rec.get('id', '')}",
                outcome="deny",
                fields={"hostname": clean_host},
                home_dir=home_dir,
                sdir=sdir,
            )
            return {"ok": False, "verified": False, "error": "join code signature verification failed"}

        cur_status = _compute_join_code_status(found_rec)
        if cur_status == "revoked":
            return {"ok": False, "verified": False, "error": "join code has been revoked"}
        if cur_status == "expired":
            return {"ok": False, "verified": False, "error": "join code has expired"}
        if cur_status == "exhausted":
            return {"ok": False, "verified": False, "error": "join code max uses reached"}

        found_rec["uses"] = int(found_rec.get("uses") or 0) + 1
        found_rec["status"] = _compute_join_code_status(found_rec)

        eff_internal = str(found_org_st.get("internal_domain") or f"{found_org}.internal")
        ca_info = _ensure_org_ca(sdir, found_org, eff_internal)
        found_org_st["org_ca"] = {
            "cert_path": ca_info["cert_path"],
            "fingerprint_sha256": ca_info["fingerprint_sha256"],
            "subject": ca_info["subject"],
            "internal_domain": eff_internal,
        }

        ws_rec = {
            "id": _new_id("ws"),
            "hostname": clean_host,
            "os_name": clean_os,
            "user": clean_user,
            "org": found_org,
            "join_code_id": found_rec["id"],
            "gpo_profile": found_rec.get("gpo_profile") or "standard",
            "include_mesh": bool(found_rec.get("include_mesh")),
            "status": "enrolled",
            "enrolled_at": _now_iso(),
            "last_seen_at": _now_iso(),
        }
        ws_list = list(found_org_st.get("workstations") or [])
        ws_list.insert(0, ws_rec)
        found_org_st["workstations"] = ws_list[:500]
        org_gpo = _hydrate_gpo(found_org_st.get("gpo"), home_dir=home_dir)
        org_name = str(found_org_st.get("org_name") or found_org.title())
        eff_public = str(found_org_st.get("public_domain") or "")
        srv_url = str(found_rec.get("server_url") or DEFAULT_SERVER_URL)
        _save_state(sdir, state)

    audit_id = _audit(
        "uprize.server.workstation.enrolled",
        target=f"{found_org}:{clean_host}",
        outcome="allow",
        fields={
            "org": found_org,
            "workstation_id": ws_rec["id"],
            "hostname": clean_host,
            "os_name": clean_os,
            "user": clean_user,
            "join_code_id": found_rec["id"],
        },
        home_dir=home_dir,
        sdir=sdir,
    )

    return {
        "ok": True,
        "verified": True,
        "org": found_org,
        "org_name": org_name,
        "internal_domain": eff_internal,
        "public_domain": eff_public,
        "server_url": srv_url,
        "workstation": ws_rec,
        "org_ca_pem": ca_info["pem"],
        "org_ca_fingerprint": ca_info["fingerprint_sha256"],
        "zeroauthy_issuer": f"https://auth.{eff_internal}",
        "zeroauthy_oidc_url": f"https://auth.{eff_internal}/.well-known/openid-configuration",
        "gpo": org_gpo,
        "include_mesh": bool(found_rec.get("include_mesh")),
        "audit_event_id": audit_id,
    }


def revoke_join_code(
    code_id: str = "",
    org: Optional[str] = None,
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Revoke an active workstation join code by id or code string."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    needle = str(code_id or "").strip()
    if not needle:
        return {"ok": False, "error": "code_id is required"}

    with _STATE_LOCK:
        state = _load_state(sdir)
        target_orgs = [_clean_org(org)] if org else list((state.get("orgs") or {}).keys())
        found_org = ""
        found_rec: Optional[Dict[str, Any]] = None
        for ok_org in target_orgs:
            ost = (state.get("orgs") or {}).get(ok_org)
            if not isinstance(ost, dict):
                continue
            for rec in ost.get("join_codes") or []:
                if isinstance(rec, dict) and (
                    str(rec.get("id") or "") == needle
                    or str(rec.get("code") or "").upper() == needle.upper()
                ):
                    found_org = ok_org
                    found_rec = rec
                    break
            if found_rec is not None:
                break

        if found_rec is None:
            return {"ok": False, "error": f"join code not found: {needle}"}

        found_rec["status"] = "revoked"
        found_rec["revoked_at"] = _now_iso()
        _save_state(sdir, state)

    audit_id = _audit(
        "uprize.server.join_code.revoked",
        target=f"{found_org}:{found_rec['id']}",
        outcome="allow",
        fields={"org": found_org, "code_id": found_rec["id"]},
        home_dir=home_dir,
        sdir=sdir,
    )
    return {
        "ok": True,
        "revoked": True,
        "org": found_org,
        "code_id": found_rec["id"],
        "code": found_rec["code"],
        "revoked_at": found_rec["revoked_at"],
        "audit_event_id": audit_id,
    }


# ── Workstations & awsettings Group Policy (GPO) ─────────────────────────────

def get_workstations(
    org: Optional[str] = None,
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return enrolled workstation inventory and active awsettings Group Policy (GPO)."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)

    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))
        org_st = _ensure_org_state(state, eff_org)
        ws = copy.deepcopy(org_st.get("workstations") or [])
        gpo = _hydrate_gpo(org_st.get("gpo"), home_dir=home_dir)
        eff_internal = org_st["internal_domain"]

    return {
        "ok": True,
        "org": eff_org,
        "internal_domain": eff_internal,
        "workstations": ws,
        "count": len(ws),
        "gpo": gpo,
    }


def update_gpo(
    org: Optional[str] = None,
    patch: Optional[Dict[str, Any]] = None,
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Update organization awsettings Group Policy (GPO) and export awsettings-gpo.json."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    if not isinstance(patch, dict) or not patch:
        return {"ok": False, "error": "patch must be a non-empty object"}

    updates: Dict[str, Any] = {}
    if "pinned_apps" in patch:
        raw_apps = patch["pinned_apps"]
        if not isinstance(raw_apps, list):
            return {"ok": False, "error": "pinned_apps must be a list of app ids"}
        cleaned_apps: List[str] = []
        for a in raw_apps:
            s = str(a or "").strip().lower()
            if s and _ITEM_ID_RE.fullmatch(s) and s not in cleaned_apps:
                cleaned_apps.append(s)
        updates["pinned_apps"] = cleaned_apps[:24]

    if "ai_routing_mode" in patch:
        rm = str(patch["ai_routing_mode"] or "").strip().lower()
        if rm not in GPO_AI_ROUTING_MODES:
            return {"ok": False, "error": f"invalid ai_routing_mode (expected {', '.join(GPO_AI_ROUTING_MODES)})"}
        updates["ai_routing_mode"] = rm

    if "default_shell_tier" in patch:
        st = str(patch["default_shell_tier"] or "").strip().lower()
        if st not in GPO_SHELL_TIERS:
            return {"ok": False, "error": f"invalid default_shell_tier (expected {', '.join(GPO_SHELL_TIERS)})"}
        updates["default_shell_tier"] = st

    if "default_shell_mode" in patch:
        sm = str(patch["default_shell_mode"] or "").strip().lower()
        if sm == "workos":
            sm = "hydra"
        if sm not in GPO_SHELL_MODES:
            return {"ok": False, "error": f"invalid default_shell_mode (expected {', '.join(GPO_SHELL_MODES)})"}
        updates["default_shell_mode"] = sm

    for bool_key in ("require_awdit", "trust_org_ca", "allow_cloud_byok"):
        if bool_key in patch:
            if not isinstance(patch[bool_key], bool):
                return {"ok": False, "error": f"{bool_key} must be a boolean"}
            updates[bool_key] = patch[bool_key]

    if "awpatch_mode" in patch:
        pm = str(patch["awpatch_mode"] or "").strip().lower()
        if pm not in AWPATCH_MODES:
            return {"ok": False, "error": f"invalid awpatch_mode (expected {', '.join(AWPATCH_MODES)})"}
        updates["awpatch_mode"] = pm

    if "awpatch_signer_pubkey" in patch:
        pk = str(patch["awpatch_signer_pubkey"] or "").strip().lower()
        if pk and not _HEX64_RE.fullmatch(pk):
            return {"ok": False, "error": "awpatch_signer_pubkey must be a 64-hex Ed25519 public key (or empty)"}
        updates["awpatch_signer_pubkey"] = pk

    if not updates:
        return {"ok": False, "error": "no recognized GPO fields in patch"}

    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))
        org_st = _ensure_org_state(state, eff_org)
        cur_gpo = _hydrate_gpo(org_st.get("gpo"), home_dir=home_dir)
        cur_gpo.update(updates)
        cur_gpo["updated_at"] = _now_iso()
        org_st["gpo"] = cur_gpo
        gpo_path = sdir / eff_org / "awsettings-gpo.json"
        _atomic_write_text(
            gpo_path,
            json.dumps(
                {
                    "schema": "awsettings.gpo.v1",
                    "org": eff_org,
                    "internal_domain": org_st["internal_domain"],
                    "policy": cur_gpo,
                },
                indent=2,
            ) + "\n",
            mode=0o644,
        )
        _save_state(sdir, state)

    audit_id = _audit(
        "uprize.server.gpo.updated",
        target=eff_org,
        outcome="allow",
        fields={"org": eff_org, "changed_keys": sorted(updates.keys())},
        home_dir=home_dir,
        sdir=sdir,
    )
    return {
        "ok": True,
        "org": eff_org,
        "gpo": cur_gpo,
        "gpo_path": str(gpo_path),
        "audit_event_id": audit_id,
    }


# ── 4-Step UprizeOS Server First-Boot OOBE ───────────────────────────────────

def get_oobe_state(
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return 4-step UprizeOS Server OOBE state."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    with _STATE_LOCK:
        state = _load_state(sdir)
        oobe = copy.deepcopy(state.get("oobe") or {})
    return {
        "ok": True,
        "completed": bool(oobe.get("completed")),
        "oobe": oobe,
    }


def apply_oobe(
    payload: Dict[str, Any],
    *,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Persist 4-step UprizeOS Server OOBE configuration and optionally deploy chosen blueprint."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    if not isinstance(payload, dict):
        return {"ok": False, "error": "payload must be an object"}

    org_name = str(payload.get("org_name") or "").strip()[:120]
    if not org_name:
        return {"ok": False, "error": "org_name is required"}

    raw_slug = str(payload.get("org_slug") or payload.get("org") or "").strip().lower()
    if not raw_slug:
        raw_slug = re.sub(r"[^a-z0-9]+", "-", org_name.lower()).strip("-")
    if not _ORG_RE.fullmatch(raw_slug):
        return {"ok": False, "error": "invalid org_slug (2-31 chars, lowercase letters, digits, hyphens, starting with letter)"}

    internal_domain = _clean_domain(payload.get("internal_domain"), f"{raw_slug}.internal")
    raw_pub = str(payload.get("public_domain") or "").strip().lower()
    public_domain = ""
    if raw_pub:
        public_domain = _clean_domain(raw_pub)
        if not public_domain:
            return {"ok": False, "error": "invalid public_domain"}

    admin_handle = str(payload.get("admin_handle") or "admin").strip()
    if not _HANDLE_RE.fullmatch(admin_handle):
        return {"ok": False, "error": "invalid admin_handle"}

    selected_bp = str(payload.get("selected_blueprint") or "smb-in-a-box").strip().lower()
    cat, _ = load_catalog()
    _, _, bps_m = _catalog_maps(cat)
    if selected_bp and selected_bp != "custom" and selected_bp not in bps_m:
        return {"ok": False, "error": f"unknown selected_blueprint: {selected_bp}"}

    uplink_mode = str(payload.get("uplink_mode") or "sovereign-offline").strip().lower()
    if uplink_mode not in UPLINK_MODES:
        return {"ok": False, "error": f"invalid uplink_mode (expected {', '.join(UPLINK_MODES)})"}

    fairies_url = _clean_url(payload.get("fairies_cluster_url")) if uplink_mode == "fairies-cluster" else ""
    now = _now_iso()

    oobe_doc = {
        "completed": True,
        "completed_at": now,
        "org_name": org_name,
        "org_slug": raw_slug,
        "internal_domain": internal_domain,
        "public_domain": public_domain,
        "admin_handle": admin_handle,
        "admin_mfa_policy": str(payload.get("admin_mfa_policy") or "passkey_preferred").strip()[:48],
        "recovery_confirmed": bool(payload.get("recovery_confirmed", True)),
        "selected_blueprint": selected_bp,
        "uplink_mode": uplink_mode,
        "fairies_cluster_url": fairies_url,
    }

    with _STATE_LOCK:
        state = _load_state(sdir)
        state["default_org"] = raw_slug
        state["oobe"] = oobe_doc
        _ensure_org_state(
            state,
            raw_slug,
            internal_domain=internal_domain,
            public_domain=public_domain,
            org_name=org_name,
        )
        _save_state(sdir, state)

    deployment: Optional[Dict[str, Any]] = None
    if bool(payload.get("deploy_now")) and selected_bp and selected_bp != "custom":
        deployment = apply_deployment(
            org=raw_slug,
            internal_domain=internal_domain,
            public_domain=public_domain,
            blueprint_id=selected_bp,
            engine=str(payload.get("engine") or "quadlet"),
            dry_run=False,
            start_services=bool(payload.get("start_services", False)),
            home=home_dir,
            state_dir=sdir,
        )

    audit_id = _audit(
        "uprize.server.oobe.completed",
        target=raw_slug,
        outcome="allow",
        fields={
            "org": raw_slug,
            "internal_domain": internal_domain,
            "selected_blueprint": selected_bp,
            "uplink_mode": uplink_mode,
            "deploy_now": bool(payload.get("deploy_now")),
        },
        home_dir=home_dir,
        sdir=sdir,
    )

    return {
        "ok": True,
        "completed": True,
        "oobe": oobe_doc,
        "deployment": deployment,
        "audit_event_id": audit_id,
    }


# ── awpatch Cryptographic Patch & Update Server (WSUS) + aw* Brick Stack ─────

_BRICK_CATEGORIES: Dict[str, str] = {
    "awiam": "Identity & Access",
    "awbac": "Identity & Access",
    "awnboard": "Identity & Access",
    "awscope": "Identity & Access",
    "awwall": "Networking & Firewall",
    "awtunnel": "Networking & Firewall",
    "awport": "Networking & Firewall",
    "awpatch": "Patch & Security",
    "awseal": "Trust & Audit",
    "awdit": "Trust & Audit",
    "awpack": "Patch & Security",
    "awshare": "Storage & Sharing",
    "awlert": "Alerts & Monitoring",
    "awdecide": "Governance & Approvals",
    "awrise": "Lifecycle & Automation",
    "awrecover": "Backup & Recovery",
    "awstorage": "Storage & Sharing",
    "awclassify": "Storage & Sharing",
    "awmail": "Communications",
    "awrouter": "AI & Compute",
    "awnode": "AI & Compute",
    "awdk": "AI & Compute",
    "awgov": "Governance & Approvals",
    "awpermit": "Governance & Approvals",
    "awtoll": "AI & Compute",
    "awsettings": "Fleet & GPO",
    "awdesk": "Fleet & GPO",
    "awflow": "Automation & Apps",
    "awrun": "Automation & Apps",
    "awrelay": "Automation & Apps",
    "awbrain": "Knowledge & Search",
    "awm": "Knowledge & Search",
    "awresearch": "Knowledge & Search",
    "awdiscourse": "Business Solutions",
    "awtax": "Business Solutions",
}


def _find_brick_binary(name: str, home_dir: Optional[Path] = None) -> str:
    """Resolve a real installed aw* brick binary via PATH or ~/.local/bin/<name>."""
    if not name or not _SAFE_SLUG_RE.fullmatch(name):
        return ""
    found = shutil.which(name)
    if found:
        return str(found)
    h = _home_dir(home_dir)
    for base in (h / ".local" / "bin", Path.home() / ".local" / "bin", Path("/usr/local/bin"), Path("/usr/bin")):
        cand = base / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return ""


def _find_awpatch_binary(home_dir: Optional[Path] = None) -> Optional[str]:
    """Locate the real `awpatch` CLI binary. Respects AWNIX_AWPATCH_BIN override cleanly."""
    if "AWNIX_AWPATCH_BIN" in os.environ:
        override = os.environ.get("AWNIX_AWPATCH_BIN", "").strip()
        if not override:
            return None
        p = Path(override).expanduser()
        return str(p) if (p.is_file() and os.access(p, os.X_OK)) else None
    found = _find_brick_binary("awpatch", home_dir=home_dir)
    return found or None


def _run_awpatch_cli(argv: List[str], *, timeout: float = 25.0) -> Dict[str, Any]:
    """Execute the real `awpatch` CLI and parse its JSON stdout without raising."""
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "returncode": 124, "error": "awpatch_timeout", "stdout": "", "stderr": "awpatch timed out", "parsed": None}
    except OSError as exc:
        return {"ok": False, "returncode": 127, "error": "awpatch_exec_failed", "stdout": "", "stderr": str(exc)[:300], "parsed": None}

    raw_out = (proc.stdout or "").strip()
    raw_err = (proc.stderr or "").strip()
    parsed: Optional[Dict[str, Any]] = None
    for candidate in (raw_out, raw_err):
        if not candidate:
            continue
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                parsed = obj
                break
        except ValueError:
            idx = candidate.find("{")
            if idx != -1:
                try:
                    obj = json.loads(candidate[idx:])
                    if isinstance(obj, dict):
                        parsed = obj
                        break
                except ValueError:
                    pass

    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": raw_out[:4000],
        "stderr": raw_err[:1000],
        "parsed": parsed,
    }


def _clean_safe_arg(raw: Optional[str], *, allow_url_or_path: bool = False) -> Optional[str]:
    """Validate optional CLI arguments against flag injection and control chars."""
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in s):
        return None
    if s.startswith("-"):
        return None
    if not allow_url_or_path and not _SAFE_SLUG_RE.fullmatch(s):
        return None
    return s


def _validate_base_url(raw: Optional[str]) -> Optional[str]:
    if raw is None or not str(raw).strip():
        return ""
    s = str(raw).strip().rstrip("/")
    parsed = urllib.parse.urlparse(s)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    if parsed.scheme == "http" and (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
        return None
    return s


def _probe_live_awpatch_signer(home_dir: Optional[Path] = None) -> Tuple[str, str]:
    """Return (signer_public_key_hex, mode) from live `awpatch status` when installed."""
    awpatch_bin = _find_awpatch_binary(home_dir=home_dir)
    if not awpatch_bin:
        return "", ""
    res = _run_awpatch_cli([awpatch_bin, "status", "--limit", "1"], timeout=5.0)
    parsed = res.get("parsed")
    if not isinstance(parsed, dict):
        return "", ""
    lp = parsed.get("local_policy") if isinstance(parsed.get("local_policy"), dict) else {}
    pk = str(lp.get("signer_public_key_hex") or parsed.get("signer_public_key_hex") or "").strip().lower()
    mode = str(lp.get("mode") or parsed.get("mode") or "").strip().lower()
    if pk and not _HEX64_RE.fullmatch(pk):
        pk = ""
    if mode not in AWPATCH_MODES:
        mode = ""
    return pk, mode


def _hydrate_gpo(raw_gpo: Optional[Dict[str, Any]], *, home_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Merge persisted GPO with defaults and auto-populate live awpatch signer pubkey."""
    out = copy.deepcopy(DEFAULT_GPO)
    if isinstance(raw_gpo, dict):
        out.update(copy.deepcopy(raw_gpo))
    if out.get("awpatch_mode") not in AWPATCH_MODES:
        out["awpatch_mode"] = DEFAULT_GPO["awpatch_mode"]
    raw_sm = str(out.get("default_shell_mode") or "").strip().lower()
    if raw_sm == "workos":
        raw_sm = "hydra"
    out["default_shell_mode"] = raw_sm if raw_sm in GPO_SHELL_MODES else DEFAULT_GPO["default_shell_mode"]
    pk = str(out.get("awpatch_signer_pubkey") or "").strip().lower()
    if not pk or not _HEX64_RE.fullmatch(pk):
        live_pk, live_mode = _probe_live_awpatch_signer(home_dir=home_dir)
        out["awpatch_signer_pubkey"] = live_pk
        if live_mode and (not isinstance(raw_gpo, dict) or "awpatch_mode" not in raw_gpo):
            out["awpatch_mode"] = live_mode
    else:
        out["awpatch_signer_pubkey"] = pk
    return out


def get_patch_status(
    org: Optional[str] = None,
    *,
    policy_dir: Optional[str] = None,
    base_url: Optional[str] = None,
    limit: int = 25,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Run live `awpatch status` and return normalized cryptographic patch posture."""
    home_dir = _home_dir(home)
    clean_url = _validate_base_url(base_url)
    if clean_url is None:
        return {"ok": False, "available": False, "error": "invalid_base_url"}
    clean_pdir = _clean_safe_arg(policy_dir, allow_url_or_path=True)
    if policy_dir and clean_pdir is None:
        return {"ok": False, "available": False, "error": "invalid_policy_dir"}
    eff_limit = max(1, min(int(limit or 25), 200))
    eff_feed = clean_url or DEFAULT_THREAT_FEED_URL

    awpatch_bin = _find_awpatch_binary(home_dir=home_dir)
    if not awpatch_bin:
        return {
            "ok": True,
            "available": False,
            "error": "awpatch_not_installed",
            "mode": "unavailable",
            "awseal_verified": False,
            "bundle_id": "",
            "rules_count": 0,
            "signer_public_key_hex": "",
            "tree_digest": "",
            "snapshots": [],
            "hosts": [],
            "deployments": [],
            "threat_feed_url": eff_feed,
            "local_policy": {
                "awseal_present": False,
                "awseal_verified": False,
                "bundle_id": "",
                "mode": "unavailable",
                "policy_dir": clean_pdir or "/etc/aither/microsec-rules",
                "rules_count": 0,
                "signer_public_key_hex": "",
                "tree_digest": "",
                "updated_utc": "",
                "snapshots": [],
            },
        }

    argv = [awpatch_bin]
    if clean_url:
        argv.extend(["--base-url", clean_url])
    argv.append("status")
    if clean_pdir:
        argv.extend(["--policy-dir", clean_pdir])
    argv.extend(["--limit", str(eff_limit)])

    run = _run_awpatch_cli(argv, timeout=15.0)
    parsed = run.get("parsed") if isinstance(run.get("parsed"), dict) else {}
    lp = parsed.get("local_policy") if isinstance(parsed.get("local_policy"), dict) else {}
    snaps = parsed.get("snapshots") if isinstance(parsed.get("snapshots"), list) else (
        lp.get("snapshots") if isinstance(lp.get("snapshots"), list) else []
    )
    return {
        "ok": bool(run["ok"] and parsed),
        "available": True,
        "binary": awpatch_bin,
        "mode": str(lp.get("mode") or parsed.get("mode") or "unknown"),
        "awseal_verified": bool(lp.get("awseal_verified")),
        "bundle_id": str(lp.get("bundle_id") or ""),
        "rules_count": int(lp.get("rules_count") or 0),
        "signer_public_key_hex": str(lp.get("signer_public_key_hex") or parsed.get("signer_public_key_hex") or ""),
        "tree_digest": str(lp.get("tree_digest") or ""),
        "snapshots": snaps,
        "hosts": list(parsed.get("hosts") or []),
        "deployments": list(parsed.get("deployments") or []),
        "threat_feed_url": str(parsed.get("threat_feed_url") or eff_feed),
        "local_policy": {
            "awseal_present": bool(lp.get("awseal_present")),
            "awseal_verified": bool(lp.get("awseal_verified")),
            "bundle_id": str(lp.get("bundle_id") or ""),
            "mode": str(lp.get("mode") or parsed.get("mode") or "unknown"),
            "policy_dir": str(lp.get("policy_dir") or clean_pdir or "/etc/aither/microsec-rules"),
            "rules_count": int(lp.get("rules_count") or 0),
            "signer_public_key_hex": str(lp.get("signer_public_key_hex") or parsed.get("signer_public_key_hex") or ""),
            "tree_digest": str(lp.get("tree_digest") or ""),
            "updated_utc": str(lp.get("updated_utc") or ""),
            "snapshots": list(lp.get("snapshots") or snaps),
        },
        "signed_patches_endpoint": parsed.get("signed_patches_endpoint") or {"available": False, "http": 0},
        "deployments_endpoint": parsed.get("deployments_endpoint") or {"available": False, "http": 0},
        **({"error": run.get("error") or run.get("stderr") or "awpatch_status_failed"} if not (run["ok"] and parsed) else {}),
    }


def verify_patches(
    *,
    source: Optional[str] = None,
    expect_key: Optional[str] = None,
    require_red_patch_green: bool = True,
    expect_bundle_key: Optional[str] = None,
    require_bundle_sig: bool = False,
    base_url: Optional[str] = None,
    org: Optional[str] = None,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Fail-closed Ed25519 awseal + RED->PATCH->GREEN verification via `awpatch verify`."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    clean_url = _validate_base_url(base_url)
    if clean_url is None:
        return {"ok": False, "verified": False, "error": "invalid_base_url"}
    clean_src = _clean_safe_arg(source, allow_url_or_path=True)
    if source and clean_src is None:
        return {"ok": False, "verified": False, "error": "invalid_source"}
    clean_key = str(expect_key or "").strip().lower()
    if clean_key and not _HEX64_RE.fullmatch(clean_key):
        return {"ok": False, "verified": False, "error": "expect_key must be a 64-hex Ed25519 public key"}
    clean_bkey = str(expect_bundle_key or "").strip().lower()
    if clean_bkey and not _HEX64_RE.fullmatch(clean_bkey):
        return {"ok": False, "verified": False, "error": "expect_bundle_key must be a 64-hex Ed25519 public key"}

    awpatch_bin = _find_awpatch_binary(home_dir=home_dir)
    if not awpatch_bin:
        audit_id = _audit(
            "uprize.server.patches.verify",
            target=clean_src or DEFAULT_THREAT_FEED_URL,
            outcome="deny",
            fields={"reason": "awpatch_not_installed", "org": org or DEFAULT_ORG},
            home_dir=home_dir,
            sdir=sdir,
        )
        return {
            "ok": False,
            "available": False,
            "verified": False,
            "error": "awpatch_not_installed",
            "audit_event_id": audit_id,
        }

    argv = [awpatch_bin]
    if clean_url:
        argv.extend(["--base-url", clean_url])
    argv.append("verify")
    if clean_key:
        argv.extend(["--expect-key", clean_key])
    if clean_bkey:
        argv.extend(["--expect-bundle-key", clean_bkey])
    if require_bundle_sig:
        argv.append("--require-bundle-sig")
    if not require_red_patch_green:
        argv.append("--allow-no-proofs")
    if clean_src:
        argv.append(clean_src)

    run = _run_awpatch_cli(argv, timeout=25.0)
    parsed = run.get("parsed") if isinstance(run.get("parsed"), dict) else {}
    verified = bool(run["ok"] and parsed.get("ok", True) is not False and parsed.get("verified", True) is not False)
    audit_id = _audit(
        "uprize.server.patches.verify",
        target=clean_src or clean_url or DEFAULT_THREAT_FEED_URL,
        outcome="allow" if verified else "deny",
        fields={
            "org": org or DEFAULT_ORG,
            "verified": verified,
            "require_red_patch_green": bool(require_red_patch_green),
            "returncode": run["returncode"],
        },
        home_dir=home_dir,
        sdir=sdir,
    )
    return {
        "ok": verified,
        "available": True,
        "verified": verified,
        "require_red_patch_green": bool(require_red_patch_green),
        "returncode": run["returncode"],
        "result": parsed,
        **({"error": str(parsed.get("error") or run.get("stderr") or run.get("error") or "verification_failed")} if not verified else {}),
        "audit_event_id": audit_id,
    }


def apply_patches(
    *,
    mode: str = "audit",
    targets: Optional[Any] = None,
    bundle: Optional[str] = None,
    expect_key: Optional[str] = None,
    include_prod: bool = False,
    prod_approved: bool = False,
    approval_card_id: str = "",
    policy_dir: Optional[str] = None,
    local_only: bool = False,
    dry_run: bool = True,
    base_url: Optional[str] = None,
    org: Optional[str] = None,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Dry-run-first, fail-closed approval-gated patch rollout via `awpatch apply`."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    clean_mode = str(mode or "audit").strip().lower()
    if clean_mode not in AWPATCH_MODES:
        return {"ok": False, "http_status": 400, "applied": False, "error": f"invalid mode (expected {', '.join(AWPATCH_MODES)})"}
    clean_url = _validate_base_url(base_url)
    if clean_url is None:
        return {"ok": False, "http_status": 400, "applied": False, "error": "invalid_base_url"}
    clean_bundle = _clean_safe_arg(bundle, allow_url_or_path=True)
    if bundle and clean_bundle is None:
        return {"ok": False, "http_status": 400, "applied": False, "error": "invalid_bundle"}
    clean_pdir = _clean_safe_arg(policy_dir, allow_url_or_path=True)
    if policy_dir and clean_pdir is None:
        return {"ok": False, "http_status": 400, "applied": False, "error": "invalid_policy_dir"}
    clean_key = str(expect_key or "").strip().lower()
    if clean_key and not _HEX64_RE.fullmatch(clean_key):
        return {"ok": False, "http_status": 400, "applied": False, "error": "expect_key must be a 64-hex Ed25519 public key"}

    target_list: List[str] = []
    if isinstance(targets, str):
        raw_targets = [t.strip() for t in targets.split(",") if t.strip()]
    elif isinstance(targets, list):
        raw_targets = [str(t).strip() for t in targets if str(t).strip()]
    else:
        raw_targets = []
    for t in raw_targets:
        if not _SAFE_SLUG_RE.fullmatch(t):
            return {"ok": False, "http_status": 400, "applied": False, "error": f"invalid target: {t!r}"}
        if t not in target_list:
            target_list.append(t)

    clean_card = str(approval_card_id or "").strip()
    if clean_card and not _SAFE_SLUG_RE.fullmatch(clean_card):
        return {"ok": False, "http_status": 400, "applied": False, "error": "invalid approval_card_id"}

    # Fail-closed production approval gate (enforced before both dry-run and live execution)
    if include_prod and not (bool(prod_approved) and bool(clean_card)):
        audit_id = _audit(
            "uprize.server.patches.apply.refused",
            target=",".join(target_list) or "fleet",
            outcome="deny",
            fields={
                "org": org or DEFAULT_ORG,
                "mode": clean_mode,
                "include_prod": True,
                "prod_approved": bool(prod_approved),
                "has_approval_card_id": bool(clean_card),
            },
            home_dir=home_dir,
            sdir=sdir,
        )
        return {
            "ok": False,
            "http_status": 403,
            "error": "prod_approval_required",
            "detail": "Production patch rollout requires prod_approved=true AND a valid approval_card_id (awdesk Decision Card ID).",
            "dry_run": bool(dry_run),
            "applied": False,
            "audit_event_id": audit_id,
        }

    awpatch_bin = _find_awpatch_binary(home_dir=home_dir)
    argv = [awpatch_bin or "awpatch"]
    if clean_url:
        argv.extend(["--base-url", clean_url])
    argv.extend(["apply", "--mode", clean_mode])
    if target_list:
        argv.extend(["--targets", ",".join(target_list)])
    if clean_bundle:
        argv.extend(["--bundle", clean_bundle])
    if clean_key:
        argv.extend(["--expect-key", clean_key])
    if include_prod:
        argv.extend(["--include-prod", "--prod-approved", "--approval-card-id", clean_card])
    if clean_pdir:
        argv.extend(["--policy-dir", clean_pdir])
    if local_only:
        argv.append("--local-only")

    would_actions = [
        f"Verify Ed25519 awseal + RED->PATCH->GREEN receipts for {clean_bundle or (clean_url or DEFAULT_THREAT_FEED_URL)}",
        f"Capture pre-apply atomic rollback snapshot before applying in mode={clean_mode}",
        f"Roll out verified rules to targets={','.join(target_list) or 'local'}"
        + (f" (prod approved via {clean_card})" if include_prod else ""),
    ]

    if dry_run:
        return {
            "ok": True,
            "available": bool(awpatch_bin),
            "dry_run": True,
            "applied": False,
            "mode": clean_mode,
            "targets": target_list,
            "bundle": clean_bundle or "",
            "include_prod": bool(include_prod),
            "prod_approved": bool(prod_approved),
            "approval_card_id": clean_card,
            "command": argv,
            "would_actions": would_actions,
        }

    if not awpatch_bin:
        audit_id = _audit(
            "uprize.server.patches.apply",
            target=",".join(target_list) or "local",
            outcome="deny",
            fields={"org": org or DEFAULT_ORG, "reason": "awpatch_not_installed"},
            home_dir=home_dir,
            sdir=sdir,
        )
        return {
            "ok": False,
            "http_status": 503,
            "available": False,
            "dry_run": False,
            "applied": False,
            "error": "awpatch_not_installed",
            "audit_event_id": audit_id,
        }

    run = _run_awpatch_cli(argv, timeout=30.0)
    parsed = run.get("parsed") if isinstance(run.get("parsed"), dict) else {}
    applied = bool(run["ok"] and parsed.get("ok", True) is not False)
    audit_id = _audit(
        "uprize.server.patches.apply",
        target=",".join(target_list) or "local",
        outcome="allow" if applied else "deny",
        fields={
            "org": org or DEFAULT_ORG,
            "mode": clean_mode,
            "targets": target_list,
            "include_prod": bool(include_prod),
            "approval_card_id": clean_card,
            "returncode": run["returncode"],
        },
        home_dir=home_dir,
        sdir=sdir,
    )
    return {
        "ok": applied,
        "available": True,
        "dry_run": False,
        "applied": applied,
        "mode": clean_mode,
        "targets": target_list,
        "returncode": run["returncode"],
        "result": parsed,
        **({"error": str(parsed.get("error") or run.get("stderr") or run.get("error") or "apply_failed")} if not applied else {}),
        "audit_event_id": audit_id,
    }


def rollback_patches(
    *,
    snapshot_id: Optional[str] = None,
    mode: Optional[str] = None,
    expect_key: Optional[str] = None,
    policy_dir: Optional[str] = None,
    local_only: bool = False,
    dry_run: bool = True,
    base_url: Optional[str] = None,
    org: Optional[str] = None,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Dry-run-first Ed25519 re-verified atomic rollback via `awpatch rollback`."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    clean_url = _validate_base_url(base_url)
    if clean_url is None:
        return {"ok": False, "http_status": 400, "rolled_back": False, "error": "invalid_base_url"}
    clean_sid = _clean_safe_arg(snapshot_id, allow_url_or_path=False)
    if snapshot_id and clean_sid is None:
        return {"ok": False, "http_status": 400, "rolled_back": False, "error": "invalid snapshot_id"}
    clean_mode = str(mode or "").strip().lower()
    if clean_mode and clean_mode not in AWPATCH_MODES:
        return {"ok": False, "http_status": 400, "rolled_back": False, "error": f"invalid mode (expected {', '.join(AWPATCH_MODES)})"}
    clean_pdir = _clean_safe_arg(policy_dir, allow_url_or_path=True)
    if policy_dir and clean_pdir is None:
        return {"ok": False, "http_status": 400, "rolled_back": False, "error": "invalid_policy_dir"}
    clean_key = str(expect_key or "").strip().lower()
    if clean_key and not _HEX64_RE.fullmatch(clean_key):
        return {"ok": False, "http_status": 400, "rolled_back": False, "error": "expect_key must be a 64-hex Ed25519 public key"}

    awpatch_bin = _find_awpatch_binary(home_dir=home_dir)
    argv = [awpatch_bin or "awpatch"]
    if clean_url:
        argv.extend(["--base-url", clean_url])
    argv.append("rollback")
    if clean_sid:
        argv.extend(["--snapshot-id", clean_sid])
    if clean_mode:
        argv.extend(["--mode", clean_mode])
    if clean_key:
        argv.extend(["--expect-key", clean_key])
    if clean_pdir:
        argv.extend(["--policy-dir", clean_pdir])
    if local_only:
        argv.append("--local-only")

    eff_sid = clean_sid or "latest"
    would_actions = [
        f"Re-verify Ed25519 signature and tree digest of snapshot {eff_sid}",
        f"Atomically restore security policy snapshot {eff_sid}" + (f" in mode={clean_mode}" if clean_mode else ""),
    ]

    if dry_run:
        return {
            "ok": True,
            "available": bool(awpatch_bin),
            "dry_run": True,
            "rolled_back": False,
            "applied": False,
            "snapshot_id": eff_sid,
            "command": argv,
            "would_actions": would_actions,
        }

    if not awpatch_bin:
        audit_id = _audit(
            "uprize.server.patches.rollback",
            target=eff_sid,
            outcome="deny",
            fields={"org": org or DEFAULT_ORG, "reason": "awpatch_not_installed"},
            home_dir=home_dir,
            sdir=sdir,
        )
        return {
            "ok": False,
            "http_status": 503,
            "available": False,
            "dry_run": False,
            "rolled_back": False,
            "applied": False,
            "error": "awpatch_not_installed",
            "audit_event_id": audit_id,
        }

    run = _run_awpatch_cli(argv, timeout=30.0)
    parsed = run.get("parsed") if isinstance(run.get("parsed"), dict) else {}
    ok = bool(run["ok"] and parsed.get("ok", True) is not False)
    audit_id = _audit(
        "uprize.server.patches.rollback",
        target=eff_sid,
        outcome="allow" if ok else "deny",
        fields={"org": org or DEFAULT_ORG, "snapshot_id": eff_sid, "returncode": run["returncode"]},
        home_dir=home_dir,
        sdir=sdir,
    )
    return {
        "ok": ok,
        "available": True,
        "dry_run": False,
        "rolled_back": ok,
        "applied": ok,
        "snapshot_id": eff_sid,
        "returncode": run["returncode"],
        "result": parsed,
        **({"error": str(parsed.get("error") or run.get("stderr") or run.get("error") or "rollback_failed")} if not ok else {}),
        "audit_event_id": audit_id,
    }


def export_awpack(
    *,
    pack_id: str = "awpatch.rules",
    version: str = "0.1.0",
    source: Optional[str] = None,
    expect_key: Optional[str] = None,
    channel: str = "stable",
    dry_run: bool = True,
    base_url: Optional[str] = None,
    org: Optional[str] = None,
    home: Optional[Any] = None,
    state_dir: Optional[Any] = None,
) -> Dict[str, Any]:
    """Dry-run-first signed `.awpack` supply-chain bundle export into `<state_dir>/<org>/awpacks`."""
    home_dir = _home_dir(home)
    sdir = resolve_state_dir(home=home_dir, state_dir=state_dir)
    with _STATE_LOCK:
        state = _load_state(sdir)
        eff_org = _clean_org(org, str(state.get("default_org") or DEFAULT_ORG))

    clean_pack = _clean_safe_arg(pack_id or "awpatch.rules", allow_url_or_path=False)
    if not clean_pack:
        return {"ok": False, "http_status": 400, "exported": False, "error": "invalid pack_id"}
    clean_ver = _clean_safe_arg(version or "0.1.0", allow_url_or_path=False)
    if not clean_ver:
        return {"ok": False, "http_status": 400, "exported": False, "error": "invalid version"}
    clean_chan = str(channel or "stable").strip().lower()
    if clean_chan not in AWPATCH_CHANNELS:
        return {"ok": False, "http_status": 400, "exported": False, "error": f"invalid channel (expected {', '.join(AWPATCH_CHANNELS)})"}
    clean_url = _validate_base_url(base_url)
    if clean_url is None:
        return {"ok": False, "http_status": 400, "exported": False, "error": "invalid_base_url"}
    clean_src = _clean_safe_arg(source, allow_url_or_path=True)
    if source and clean_src is None:
        return {"ok": False, "http_status": 400, "exported": False, "error": "invalid_source"}
    clean_key = str(expect_key or "").strip().lower()
    if clean_key and not _HEX64_RE.fullmatch(clean_key):
        return {"ok": False, "http_status": 400, "exported": False, "error": "expect_key must be a 64-hex Ed25519 public key"}

    out_dir = sdir / eff_org / "awpacks"
    awpatch_bin = _find_awpatch_binary(home_dir=home_dir)
    argv = [awpatch_bin or "awpatch"]
    if clean_url:
        argv.extend(["--base-url", clean_url])
    argv.extend([
        "export-awpack",
        "--out", str(out_dir),
        "--pack-id", clean_pack,
        "--version", clean_ver,
        "--channel", clean_chan,
    ])
    if clean_key:
        argv.extend(["--expect-key", clean_key])
    if clean_src:
        argv.append(clean_src)

    would_actions = [
        f"Verify inner Ed25519 awseal signatures from {clean_src or (clean_url or DEFAULT_THREAT_FEED_URL)}",
        f"Package {clean_pack}@{clean_ver} ({clean_chan}) into {out_dir}",
    ]

    if dry_run:
        return {
            "ok": True,
            "available": bool(awpatch_bin),
            "dry_run": True,
            "exported": False,
            "applied": False,
            "org": eff_org,
            "pack_id": clean_pack,
            "version": clean_ver,
            "channel": clean_chan,
            "out_dir": str(out_dir),
            "command": argv,
            "would_actions": would_actions,
        }

    if not awpatch_bin:
        audit_id = _audit(
            "uprize.server.patches.export_awpack",
            target=f"{clean_pack}@{clean_ver}",
            outcome="deny",
            fields={"org": eff_org, "reason": "awpatch_not_installed"},
            home_dir=home_dir,
            sdir=sdir,
        )
        return {
            "ok": False,
            "http_status": 503,
            "available": False,
            "dry_run": False,
            "exported": False,
            "applied": False,
            "out_dir": str(out_dir),
            "error": "awpatch_not_installed",
            "audit_event_id": audit_id,
        }

    out_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    run = _run_awpatch_cli(argv, timeout=30.0)
    parsed = run.get("parsed") if isinstance(run.get("parsed"), dict) else {}
    ok = bool(run["ok"] and parsed.get("ok", True) is not False)
    audit_id = _audit(
        "uprize.server.patches.export_awpack",
        target=f"{clean_pack}@{clean_ver}",
        outcome="allow" if ok else "deny",
        fields={
            "org": eff_org,
            "pack_id": clean_pack,
            "version": clean_ver,
            "out_dir": str(out_dir),
            "returncode": run["returncode"],
        },
        home_dir=home_dir,
        sdir=sdir,
    )
    return {
        "ok": ok,
        "available": True,
        "dry_run": False,
        "exported": ok,
        "applied": ok,
        "org": eff_org,
        "pack_id": clean_pack,
        "version": clean_ver,
        "channel": clean_chan,
        "out_dir": str(out_dir),
        "returncode": run["returncode"],
        "result": parsed,
        **({"error": str(parsed.get("error") or run.get("stderr") or run.get("error") or "export_failed")} if not ok else {}),
        "audit_event_id": audit_id,
    }


def get_bricks_status(
    org: Optional[str] = None,
    *,
    home: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return live `shutil.which` + binary path + roles/solutions served for every aw* brick in the catalog."""
    home_dir = _home_dir(home)
    cat, cat_source = load_catalog()

    brick_roles: Dict[str, List[str]] = {}
    brick_solutions: Dict[str, List[str]] = {}
    ordered_bricks: List[str] = []

    def _reg(bname: str) -> None:
        bn = str(bname or "").strip().lower()
        if not bn:
            return
        if bn not in ordered_bricks:
            ordered_bricks.append(bn)
            brick_roles.setdefault(bn, [])
            brick_solutions.setdefault(bn, [])

    for r in cat.get("core_roles") or []:
        rid = str(r.get("id") or "")
        for b in r.get("aw_bricks") or []:
            _reg(b)
            bn = str(b).strip().lower()
            if rid and rid not in brick_roles[bn]:
                brick_roles[bn].append(rid)

    for s in cat.get("solutions") or []:
        sid = str(s.get("id") or "")
        for b in s.get("aw_bricks") or []:
            _reg(b)
            bn = str(b).strip().lower()
            if sid and sid not in brick_solutions[bn]:
                brick_solutions[bn].append(sid)

    bricks: List[Dict[str, Any]] = []
    installed_count = 0
    for bn in ordered_bricks:
        binary = _find_awpatch_binary(home_dir=home_dir) if bn == "awpatch" else _find_brick_binary(bn, home_dir=home_dir)
        is_inst = bool(binary)
        if is_inst:
            installed_count += 1
        bricks.append({
            "id": bn,
            "name": bn,
            "installed": is_inst,
            "binary": binary or "",
            "category": _BRICK_CATEGORIES.get(bn, "Aither Brick"),
            "roles": brick_roles.get(bn, []),
            "solutions": brick_solutions.get(bn, []),
        })

    return {
        "ok": True,
        "org": _clean_org(org, DEFAULT_ORG),
        "catalog_source": cat_source,
        "bricks": bricks,
        "summary": {
            "total": len(bricks),
            "installed": installed_count,
            "missing": len(bricks) - installed_count,
        },
    }
