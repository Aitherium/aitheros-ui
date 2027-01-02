#!/usr/bin/env python3
"""awnix_platform_bridge — Unified Pure-Stdlib Native awnix & Platform API Bridge.

Mounted identically inside:
  - awnix-hearth-desktop (:47942) — HomeOS (Tier 1) & AitherOS (Tier 2)
  - awnix-uprize-desktop (:47940) — UprizeOS (Tier 3) & FAIRIES (Tier 4)

Implements loopback-safe, fast-timeout (1.5s probe, 15s TTL cache) JSON APIs:
  1. GET  /api/apps/catalog?tier=&q=&kind=
  2. POST /api/apps/launch  {id, tier?}
  3. GET  /api/platform/summary?force=0|1
  4. GET  /api/mcp/tools?q=&module=&tier=&agent=&limit=
     POST /api/mcp/call  {tool, arguments?, agent?, confirm?, approved?, decision_card_id?, hop?}
     GET  /api/mcp/decisions
     POST /api/mcp/decisions/<id>/approve
     POST /api/mcp/decisions/<id>/reject
  5. GET  /api/packs-skills?kind=all|packs|skills|bricks|personas&tier=&q=&division=
     POST /api/packs-skills/action  {kind, id, action}
  6. GET  /api/platform/software-factory?force=0|1
     POST /api/platform/dispatch  {action, payload?}

Enforces the 6-Layer 2,022+ MCP Tool Architecture:
  - 2-hop semantic progressive disclosure (--routed, top 5-8 schema cap, never dumps 2,000 schemas)
  - Per-agent capability envelopes (~15-30 tools) with A2A delegate_to handoff on out-of-domain
  - 3-step LoRA trace (:intent-slot-router -> :tool-reach schema validation + 1 self-repair -> :ignis post-check)
  - Split Read-Auto (<=4 hops) vs Write-Gated Decision Card staging & exact-payload replay
  - Continuous tool hygiene (decoy_tools quarantine + awtoll telemetry logging)
"""
from __future__ import annotations

import concurrent.futures
import configparser
import copy
import hashlib
import importlib.machinery
import importlib.util
import ipaddress
import json
import os
import re
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

# ── Constants & Configuration ────────────────────────────────────────────────

PROBE_TIMEOUT_S = float(os.environ.get("AWNIX_BRIDGE_PROBE_TIMEOUT_S", "1.5"))
CACHE_TTL_S = float(os.environ.get("AWNIX_BRIDGE_CACHE_TTL_S", "15.0"))
CANONICAL_TIERS: Tuple[str, ...] = ("hearth", "aitheros", "uprizeos", "fairies")

META_TOOLS: Tuple[str, ...] = ("aither_find_tools", "aither_call", "aither_status")
MAX_SCHEMA_CAP = 8
DEFAULT_SCHEMA_LIMIT = 6
MAX_READ_HOPS = 4

MCP_TOTAL_MODULES = 336
MCP_TOTAL_TOOLS = 2568
DEFAULT_TOOL_REACH_SCORE = 0.96

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,127}$")
_SAFE_TOOL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_HEX_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]{1,20}$")
_SECRET_KEY_RE = re.compile(
    r"(?:token|secret|password|passwd|api_key|apikey|private_key|authorization|cookie|credential)",
    re.IGNORECASE,
)

# Persistent decoy tools quarantine defaults (never returned in discovery or executable)
_DEFAULT_DECOY_TOOLS = frozenset({
    "legacy_shell_eval",
    "raw_eval_tool",
    "deprecated_dump_all_tools",
    "unsafe_exec_shell",
    "debug_dump_secrets",
})

# Read-Auto vs Write-Gated tool classification
_READ_EXACT_TOOLS = frozenset({
    "aither_find_tools",
    "aither_status",
    "dr_search",
    "dr_status",
})
_READ_PATTERNS = (
    re.compile(r"_list(?:_|$)"),
    re.compile(r"_status(?:_|$)"),
    re.compile(r"_summary(?:_|$)"),
    re.compile(r"_search(?:_|$)"),
    re.compile(r"_get(?:_|$)"),
    re.compile(r"_inspect(?:_|$)"),
    re.compile(r"_health(?:_|$)"),
    re.compile(r"_stats(?:_|$)"),
    re.compile(r"_read(?:_|$)"),
    re.compile(r"_query(?:_|$)"),
    re.compile(r"_find(?:_|$)"),
    re.compile(r"_discover(?:_|$)"),
    re.compile(r"_check(?:_|$)"),
    re.compile(r"\.(?:list|status|summary|search|get|inspect|health|stats|read|query|find|check)"),
)
_WRITE_PATTERNS = (
    re.compile(r"_draft(?:_|$)"),
    re.compile(r"_upsert(?:_|$)"),
    re.compile(r"_send(?:_|$)"),
    re.compile(r"_deploy(?:_|$)"),
    re.compile(r"_transition(?:_|$)"),
    re.compile(r"_delete(?:_|$)"),
    re.compile(r"_create(?:_|$)"),
    re.compile(r"_update(?:_|$)"),
    re.compile(r"_write(?:_|$)"),
    re.compile(r"_apply(?:_|$)"),
    re.compile(r"_revoke(?:_|$)"),
    re.compile(r"_exec(?:_|$)"),
    re.compile(r"_run(?:_|$)"),
    re.compile(r"_start(?:_|$)"),
    re.compile(r"_stop(?:_|$)"),
    re.compile(r"_set(?:_|$)"),
    re.compile(r"_advance(?:_|$)"),
    re.compile(r"_publish(?:_|$)"),
    re.compile(r"_rollback(?:_|$)"),
    re.compile(r"\.(?:draft|upsert|send|deploy|transition|delete|create|update|write|apply|revoke|exec|run|start|stop|set|advance|publish|rollback)"),
)

# Tight Per-Agent Capability Envelopes (~15-30 tools per agent, NOT 2,000)
AGENT_CAPABILITY_ENVELOPES: Dict[str, Dict[str, Any]] = {
    "prospero": {
        "agent": "prospero",
        "allowed_namespaces": ["salescompel.*", "signxline.*", "greetwell.*", "mail.*", "aithermail.*"],
        "max_tools": 24,
    },
    "demiurge": {
        "agent": "demiurge",
        "allowed_namespaces": ["gidora.*", "sophidora.*", "awgit.*", "awrun.*", "codegraph.*", "filesystem.*", "tasks.*"],
        "max_tools": 28,
    },
    "atlas": {
        "agent": "atlas",
        "allowed_namespaces": ["servidora.*", "gidora.*", "serenehr.*", "whisperwell.*", "fleet.*", "infrastructure.*", "flow.*"],
        "max_tools": 28,
    },
    "athena": {
        "agent": "athena",
        "allowed_namespaces": ["zeroauthy.*", "signxline.*", "servidora.*", "threat.*", "microsec.*", "rbac.*", "awpatch.*"],
        "max_tools": 24,
    },
    "microsec": {
        "agent": "microsec",
        "allowed_namespaces": ["zeroauthy.*", "signxline.*", "servidora.*", "threat.*", "microsec.*", "awpatch.*"],
        "max_tools": 24,
    },
    "lyra": {
        "agent": "lyra",
        "allowed_namespaces": ["platform_brain.*", "deep_research.*", "dr_*", "brain.*", "aithergraph.*", "notebooks.*", "math_swarm.*", "world_model.*"],
        "max_tools": 26,
    },
    "iris": {
        "agent": "iris",
        "allowed_namespaces": ["iris.*", "eusyra.*", "character_forge.*", "media.*", "artcraft.*"],
        "max_tools": 24,
    },
    "plutus": {
        "agent": "plutus",
        "allowed_namespaces": ["plutus.*", "markets.*", "stripe_admin.*", "taxdesk.*"],
        "max_tools": 20,
    },
    "hera": {
        "agent": "hera",
        "allowed_namespaces": ["hera.*", "relay.*", "broadcast.*", "discourse.*", "social.*"],
        "max_tools": 20,
    },
    "vera": {
        "agent": "vera",
        "allowed_namespaces": ["vera.*", "openaw.*", "notebooks.*", "aitherone.*", "spec.*"],
        "max_tools": 20,
    },
    "themis": {
        "agent": "themis",
        "allowed_namespaces": ["rbac.*", "policy.*", "audit.*", "awdit.*", "zeroauthy.*"],
        "max_tools": 20,
    },
    "saga": {
        "agent": "saga",
        "allowed_namespaces": ["saga.*", "dark_matters.*", "gobbonet.*", "character_forge.*"],
        "max_tools": 20,
    },
    "aither": {
        "agent": "aither",
        "allowed_namespaces": ["hearth.*", "tasks.*", "fleet.*", "aither_sprite.*", "flow.*"],
        "max_tools": 28,
    },
}

# Canonical primary owner per namespace for A2A delegation
NAMESPACE_PRIMARY_OWNER: Dict[str, str] = {
    "salescompel": "prospero",
    "signxline": "prospero",
    "greetwell": "prospero",
    "mail": "prospero",
    "aithermail": "prospero",
    "gidora": "demiurge",
    "sophidora": "demiurge",
    "awgit": "demiurge",
    "awrun": "demiurge",
    "codegraph": "demiurge",
    "filesystem": "demiurge",
    "tasks": "demiurge",
    "servidora": "atlas",
    "serenehr": "atlas",
    "whisperwell": "atlas",
    "fleet": "atlas",
    "infrastructure": "atlas",
    "flow": "atlas",
    "zeroauthy": "athena",
    "threat": "athena",
    "microsec": "athena",
    "awpatch": "athena",
    "rbac": "athena",
    "platform_brain": "lyra",
    "deep_research": "lyra",
    "dr": "lyra",
    "brain": "lyra",
    "aithergraph": "lyra",
    "notebooks": "lyra",
    "math_swarm": "lyra",
    "world_model": "lyra",
    "iris": "iris",
    "eusyra": "iris",
    "character_forge": "iris",
    "media": "iris",
    "artcraft": "iris",
    "plutus": "plutus",
    "markets": "plutus",
    "stripe_admin": "plutus",
    "taxdesk": "plutus",
    "hera": "hera",
    "relay": "hera",
    "broadcast": "hera",
    "discourse": "hera",
    "vera": "vera",
    "openaw": "vera",
    "aitherone": "vera",
    "saga": "saga",
    "dark_matters": "saga",
    "gobbonet": "saga",
    "hearth": "aither",
    "aither_sprite": "aither",
    "awstorage": "atlas",
    "training": "lyra",
    "cloud_training": "lyra",
    "cloud_deploy": "demiurge",
    "external": "aither",
    "agent_skills": "demiurge",
}

# OccupySaaS & core systemd user units monitored on the local awnix host
OCCUPYSAAS_SYSTEMD_UNITS: Tuple[Dict[str, Any], ...] = (
    {"id": "salescompel", "unit": "aither-salescompel.service", "label": "SalesCompel CRM", "port": 8080, "category": "crm", "tiers": ["uprizeos", "aitheros"]},
    {"id": "signxline", "unit": "aither-signxline.service", "label": "SignXLine eSign", "port": 8444, "category": "legal", "tiers": ["uprizeos"]},
    {"id": "gidora", "unit": "aither-gidora.service", "label": "Gidora Issues", "port": 8084, "category": "engineering", "tiers": ["uprizeos", "aitheros"]},
    {"id": "zeroauthy", "unit": "aither-zeroauthy.service", "label": "ZeroAuthy Identity DC", "port": 8443, "category": "security", "tiers": ["uprizeos", "fairies"]},
    {"id": "sophidora", "unit": "aither-sophidora.service", "label": "Sophidora Wiki", "port": 8086, "category": "knowledge", "tiers": ["uprizeos", "aitheros"]},
    {"id": "servidora", "unit": "aither-servidora.service", "label": "Servidora ITSM", "port": 8088, "category": "ops", "tiers": ["uprizeos"]},
    {"id": "serenehr", "unit": "aither-serenehr.service", "label": "SereneHR People", "port": 8089, "category": "people", "tiers": ["uprizeos"]},
    {"id": "whisperwell", "unit": "aither-whisperwell.service", "label": "Whisperwell Chat", "port": 8091, "category": "comms", "tiers": ["uprizeos"]},
    {"id": "greetwell", "unit": "aither-greetwell.service", "label": "Greetwell Support", "port": 8093, "category": "support", "tiers": ["uprizeos"]},
    {"id": "datawell", "unit": "aither-datawell.service", "label": "DataWell Observability", "port": 8095, "category": "observability", "tiers": ["uprizeos", "fairies"]},
    {"id": "aither-one", "unit": "aither-one.service", "label": "AitherOne Office Suite", "port": 8224, "category": "office", "tiers": ["hearth", "aitheros", "uprizeos"]},
    {"id": "aither-mail", "unit": "aither-standby-mail.service", "label": "AitherMail Local", "port": 8205, "category": "comms", "tiers": ["hearth", "aitheros", "uprizeos"]},
)

# 10 Flagship Apps fallback definition (enriched dynamically from awnix_agent_apps.py when present)
_FLAGSHIP_FALLBACK: Dict[str, Dict[str, Any]] = {
    "atlas": {"id": "atlas", "name": "Atlas", "subtitle": "Fleet & Project Orchestrator — Expeditions, Kanban, Decisions & awrise", "category": "orchestration", "icon": "compass", "launcher": "awnix-atlas", "agent_id": "atlas", "tiers": ["aitheros", "uprizeos", "fairies"]},
    "iris": {"id": "iris", "name": "Iris", "subtitle": "Visual Artisan & Media Director — ComfyUI, Sana TRT, WAN 2.2 & Gallery", "category": "creative", "icon": "palette", "launcher": "awnix-iris", "agent_id": "iris", "tiers": ["hearth", "aitheros", "fairies"]},
    "saga": {"id": "saga", "name": "Saga", "subtitle": "World Builder, Lore Codex & Story Studio", "category": "creative", "icon": "book-open", "launcher": "awnix-saga", "agent_id": "saga", "tiers": ["hearth", "aitheros", "fairies"]},
    "demi": {"id": "demi", "name": "Demi", "subtitle": "Demiurge Code Architect & Forge Studio — Repos, awsh & Fusion", "category": "development", "icon": "hammer", "launcher": "awnix-demi", "agent_id": "demiurge", "tiers": ["aitheros", "fairies"]},
    "vera": {"id": "vera", "name": "Vera", "subtitle": "The Herald — Markdown Editorial, Technical Specs & Publishing", "category": "writing", "icon": "pen-tool", "launcher": "awnix-vera", "agent_id": "vera", "tiers": ["aitheros", "uprizeos", "fairies"]},
    "hera": {"id": "hera", "name": "Hera", "subtitle": "The Wire — Platform Broadcast, Fleet Pulse & Growth Comms", "category": "comms", "icon": "radio", "launcher": "awnix-hera", "agent_id": "hera", "tiers": ["aitheros", "uprizeos", "fairies"]},
    "eusyra-studio": {"id": "eusyra-studio", "name": "Eusyra Studio", "subtitle": "Film Director, Eusyra Sound DAW (:4195), Cast & Creator Suite", "category": "creative", "icon": "film", "launcher": "awnix-eusyra-studio", "agent_id": "iris", "tiers": ["hearth", "aitheros", "fairies"]},
    "darkmatter-engine": {"id": "darkmatter-engine", "name": "DarkMatter Engine", "subtitle": "Deterministic 3D Physics Lab (:8480), Bob CAD & Streamable MCP", "category": "simulation", "icon": "atom", "launcher": "awnix-darkmatter-engine", "agent_id": "demiurge", "tiers": ["aitheros", "fairies"]},
    "dark-matters": {"id": "dark-matters", "name": "Dark Matters", "subtitle": "The Lattice Realm 3D RPG (:8799) & Town World (:8797)", "category": "gaming", "icon": "gamepad-2", "launcher": "awnix-darkmatters", "agent_id": "saga", "tiers": ["hearth", "aitheros", "fairies"]},
    "aithernet": {"id": "aithernet", "name": "AitherNet", "subtitle": "Global OSINT Globe, MicroSec ThreatFeed (:8240) & Mesh Telemetry", "category": "security", "icon": "globe", "launcher": "awnix-aithernet", "agent_id": "atlas", "tiers": ["aitheros", "uprizeos", "fairies"]},
}

# Persona -> Flagship App mapping
_PERSONA_FLAGSHIP_MAP: Dict[str, str] = {
    "atlas": "atlas",
    "iris": "iris",
    "saga": "saga",
    "demiurge": "demi",
    "vera": "vera",
    "hera": "hera",
    "prometheus": "darkmatter-engine",
}

# ── Canonical Manifest Seeds (Zero Fabricated Entries — Exact Match to master_catalog.yaml & ecosystem.yaml) ──

# All 37 First-Party awpack Toolpacks: (id, version, license, status, tool_count, summary)
CANONICAL_AWPACKS: Tuple[Tuple[str, str, str, str, int, str], ...] = (
    ("openaw", "0.3.1", "Apache-2.0", "preview", 35, "openAW collaboration, AitherOne Office Suite (Docs, Sheets, Slides, Notebooks, Tables, Proposals), and Dual-Blog Studio."),
    ("discourse", "0.1.0", "Apache-2.0", "preview", 18, "Self-hosted Discourse community forum with OIDC SSO, AitherSMTP mail, HMAC webhooks, and awdiscourse synthesis."),
    ("aitherbrowser", "0.1.0", "proprietary", "preview", 12, "Untethered local Chromium driven by pilot_* tools — sessions, screenshots, extraction, and local saved logins."),
    ("deep-research", "1.1.0", "proprietary", "preview", 10, "Multi-engine keyless web research and cited report writing (dr_*) with optional AitherOS Fusion QA synthesis."),
    ("iris-studio", "0.1.0", "Apache-2.0", "preview", 7, "Creator tool pack for Iris x Eusyra Studio Art, Music, Music Video jobs, and agent pairing."),
    ("persona", "0.1.0", "proprietary", "preview", 7, "Desktop VRM avatar bridge for Persona — state, animation, voice, and audio over loopback."),
    ("app-factory", "0.1.0", "Apache-2.0", "preview", 6, "Composable customer app factory: queue triage, clean-room aw* brick builds, Decision-Card-gated publishing."),
    ("awbeam", "0.1.0", "Apache-2.0", "published", 6, "Operate awcast/Sunshine & awbeam/Moonlight over AitherMesh with :9449 rescue viewer and NVENC health canaries."),
    ("exa", "0.1.0", "Apache-2.0", "published", 6, "Agentic semantic web search, known-URL content extraction, and async multi-step Deep Research powered by Exa."),
    ("gobbonet", "0.2.0", "proprietary", "preview", 6, "Run GobboNet chat on a local agent loop with scoped campaign memory and lorebook import-export."),
    ("smb-customer-followup", "0.1.0", "Apache-2.0", "preview", 6, "Scheduled local awrise sweep of stale quotes and customers gated behind awdesk Decision Card sign-off."),
    ("smb-invoicing", "0.1.0", "Apache-2.0", "preview", 6, "Local-first invoice and receipt triage with duplicate/anomaly checks, Decision Card gate, and zero cloud egress."),
    ("smb-lead-response", "0.1.0", "Apache-2.0", "preview", 6, "Local-first inbound lead qualification, reply drafting, Decision Card approval, and SalesCompel CRM logging."),
    ("smb-ops-desk", "0.1.0", "Apache-2.0", "preview", 6, "Daily local morning brief and Decision Card inbox digest across the SMB Field Kit with zero cloud egress."),
    ("smb-order-intake", "0.1.0", "Apache-2.0", "preview", 6, "Local-first order and quote intake extracting structured line items with Decision Card approval and CSV/ERP export."),
    ("awpatch", "0.1.0", "Apache-2.0", "published", 5, "Signed security-patch operations: Ed25519 awseal verification, RED->PATCH->GREEN proof receipts, atomic rollback."),
    ("bead-space", "0.2.0", "proprietary", "preview", 5, "BeadSpace for agents: read the live work universe (constellations & beads) and add, update, or link beads."),
    ("dgg-research", "0.1.0", "proprietary", "preview", 5, "Documentary record research agent: actor resolution, verbatim quoting, and explicit corpus null recording."),
    ("math-swarm", "0.1.0", "Apache-2.0", "preview", 5, "Kernel-verified evolutionary math swarm across awzeal/Spark/GHA/Lambda gated by Lean 4, Z3 SMT, and SymPy."),
    ("microsec_playbook", "0.2.1", "Apache-2.0", "published", 5, "Zero-to-verified Awzeal MicroSec setup playbook: 13 KB WASM / 15 KB static ELF runtime, 3h Autonomous SOC, 6-gate E2E."),
    ("ps5-bridge", "0.1.0", "proprietary", "preview", 5, "Play relinked PS5 titles via AnyPS5 Aither bridge: watch frames and send controller inputs."),
    ("aither-brain-mcp", "0.1.0", "Apache-2.0", "preview", 4, "Local-first standalone RAG/knowledge pack (SQLite FTS5) with incremental indexing and secret exclusion."),
    ("aither-mail-calendar", "0.1.0", "Apache-2.0", "preview", 4, "Mail and calendar agent tools with fail-closed Decision Card confirmation gates on outbound sends."),
    ("fusion-coding", "1.1.0", "proprietary", "preview", 4, "AitherOS Fusion multi-tier coding pack: Neurons + MCTS checkpoints + Ignis, tenant presets, and telemetry."),
    ("opencopilot-dev", "0.1.0", "Apache-2.0", "preview", 4, "OpenCopilot Dev Env Pack: doctor checks, Fusion/BYOK presets (sovereign/balanced/max), and .mcp.json generation."),
    ("secure-mcp", "0.1.0", "Apache-2.0", "preview", 4, "Deploy and verify a fail-closed self-hosted MCP server using awnode, awseal, awwall, awtunnel, and OIDC tokens."),
    ("mode-business-desk", "0.1.0", "Apache-2.0", "preview", 3, "Business Desk operating mode bundle: CRM, mail/calendar Decision Cards, SMB Field Kit, and AitherOne docs."),
    ("mode-engineering-team", "0.1.0", "Apache-2.0", "preview", 3, "Engineering Team operating mode bundle: multi-agent coding, architecture, research, browser QA, and signed patching."),
    ("mode-iris-eusyra-studio", "0.1.0", "Apache-2.0", "preview", 3, "Iris x Eusyra Studio operating mode bundle for art, music, video, DJ transitions, and 3D VRM stage choreography."),
    ("salescompel", "0.2.0", "Apache-2.0", "preview", 3, "Run Apache-2.0 OccupySaaS SalesCompel CRM plus Decision-Card-gated lead upsert, pipeline summary, and deal advance."),
    ("signxline", "0.1.0", "Apache-2.0", "preview", 3, "Sovereign SignXLine e-signature integration: Decision-Card-gated envelope drafting and HMAC webhook verification."),
    ("traffic", "0.1.0", "proprietary", "preview", 3, "Live AitherOS traffic meter, host/LLM resource gauges, and Playground Queue Mode controls."),
    ("zeroauthy", "0.2.0", "Apache-2.0", "preview", 3, "Stand up Apache-2.0 ZeroAuthy Go identity provider with OIDC discovery, health check, and Space RBAC bindings."),
    ("awconnect", "0.1.0", "MIT", "preview", 0, "Browser extension handing active tab context to local awnode/awsh daemon over loopback."),
    ("awdesk", "0.1.0", "proprietary", "preview", 0, "Aither desktop companion: tray avatar, human-confirmed Decision Cards, and local browser bridge."),
    ("awnode", "0.1.0", "MIT", "preview", 0, "Lightweight local hardware MCP gateway exposing GPUs, local LLMs, and ComfyUI behind one endpoint."),
    ("free-cloud", "0.1.0", "proprietary", "preview", 0, "Local-first routing with your own free-tier API keys next and paid APIs last."),
)

# All 112 Portable awskills: (id, description)
CANONICAL_AWSKILLS: Tuple[Tuple[str, str], ...] = (
    ("acp-drive", "Drive any external ACP agent from your agent via Agent Client Protocol."),
    ("acp-serve", "Expose an AitherOS agent to ACP editors (JetBrains, Zed, VS Code, Neovim, Obsidian)."),
    ("adk-deepseek-coder", "Fill-in-the-middle, repo packing, and verifiable reward loops with DeepSeek-Coder."),
    ("adk-harnesses", "One shell that drives every coding harness (awsh, Claude Code, Codex, Antigravity)."),
    ("adk-unsloth", "Local LoRA/QLoRA training and serving wired directly to your agent."),
    ("adversarial-verification", "Independent adversarial verification so agents never grade their own homework."),
    ("agent-disk-hygiene", "Prevent coding agents from silently filling local disks with stale worktrees and caches."),
    ("agent-integrations", "Integrate awdk and AitherOS with mainstream coding harnesses."),
    ("agent-operating-doctrine", "Standing instructions, tool order, and hook wiring for disciplined coding agents."),
    ("agents-everywhere", "Turn an agent idea into a verified tool across awdk, awsh, MCP, WebMCP, and PWAs."),
    ("aither-agent-notebook", "Turn a one-shot build prompt into a reviewable, re-runnable agent notebook plan."),
    ("aither-awdk-quickstart", "Install awdk, run a local AI agent, and manage packs and skills with adk."),
    ("aither-code-intelligence", "Stand up and verify semantic code search layers so agents stop reading unneeded files."),
    ("aither-codegraph", "Call-graph-aware AST/tree-sitter code index that finds structure instead of strings."),
    ("aither-discord-agent", "Deploy an awdk agent as an operator-in-the-loop Discord bot."),
    ("aither-headroom", "Cut agent token cost with reversible context compression."),
    ("aither-interop", "Bidirectional interoperability between AitherOS, Hermes Agent, and external harnesses."),
    ("aither-pack-authoring", "Scaffold, validate, and publish first-party awpack toolpacks with adk pack."),
    ("aither-powered-coding", "Wire coding agents to AitherOS local/Fusion models with automatic failover."),
    ("aither-prospector", "Semantic file-explorer guiding agents where to look in large monorepos."),
    ("aither-retrieval", "Fused multi-modal Aither Retrieval surface across text, code, and memory."),
    ("aither-start", "Zero-to-working local agent setup detecting hardware automatically."),
    ("aitherbrowser", "Enable local untethered AitherBrowser driven by pilot_* MCP tools."),
    ("aitherconnect", "Wire machine, local agent, and browser into AitherOS via awconnect."),
    ("aithermesh", "Stand up a private WireGuard AitherMesh overlay and onboard nodes."),
    ("aithernode", "Expose a machine's local GPUs and backends as MCP tools via awnode."),
    ("aitherzero", "Cross-platform host provisioning via numbered PowerShell 7+ automation scripts."),
    ("antigravity-setup", "Install, audit, and configure Antigravity CLI hooks and MCP for AitherOS."),
    ("awconnect", "Connect local browser sessions to awnode/awsh daemons over loopback."),
    ("awdesk", "Install and operate the native Aither desktop companion and Decision Cards."),
    ("awdk", "Run a sovereign AI agent locally in three commands with the awdk toolkit."),
    ("awembed", "Train a domain-specific embedding model that outperforms generic vectors."),
    ("awgit-claude-code", "Semantic edit-op and lease workflow using awgit alongside coding harnesses."),
    ("awgit-setup", "Configure awgit semantic version control on top of git."),
    ("awknowledge", "Measured operating doctrine for running coding agents at program scale."),
    ("blog-to-book", "Compile an engineering blog corpus into print-ready Typst PDF and EPUB 3."),
    ("bonsai-27b", "Run PrismML Bonsai-27B in ~3.8 GB on a plain CPU host."),
    ("bonsai2-27b", "Serve Ternary-Bonsai-2-27B (PTQ1_0 / PQ2_0) as an OpenAI-compatible endpoint."),
    ("book-to-documentary", "Adapt a canon-locked technical book into a multi-voice 1080p24 documentary."),
    ("character-art-studio", "Iris step-by-step anatomy construction, posed sheets, and multi-angle turnarounds."),
    ("character-forge", "Consistent character identity, animation rigs, and talking VRM avatars."),
    ("claude-code-hooks-fast", "Eliminate shell-hook process-spawn overhead on Windows and Linux."),
    ("claude-model-switcher", "Switch coding harnesses seamlessly between local AitherOS models and providers."),
    ("operator-doctrine", "Alias for awknowledge measured coding-agent operating doctrine."),
    ("compare-versions", "Compare files, commits, or releases with structural and behavioral diffs."),
    ("concurrent-safe-git", "Commit safely in shared multi-agent worktrees without clobbering peers."),
    ("debt-ledger", "Maintain a collision-free master tech-debt ledger with severity tables."),
    ("decision-cards", "Surface structured human-confirmed Decision Cards for gated mutations."),
    ("deer-flow", "Operate DeerFlow LangGraph super-agent workflows for research and coding."),
    ("dependencies", "Audit project dependencies, upgrades, and vulnerability advisories."),
    ("deploy-tree", "Respect deploy-tree isolation rules so live containers stay clean."),
    ("dgx_spark-deepseek-v4", "Serve 284B sparse MoE at ~30 tok/s on a single DGX Spark desk node."),
    ("do-my-taxes", "Privacy-first local 1040 tax preparation from W-2/1099/broker ingestion."),
    ("docker-network-ops", "Diagnose container DNS and overlay latency issues systematically."),
    ("docker-wsl2-build-safety", "Prevent bulk Docker builds from wedging WSL2 hosts."),
    ("docker-wsl2-disk-reclaim", "Reclaim dynamically expanded WSL2 Docker VHDX disk space safely."),
    ("event-loop-debugger", "Detect and fix synchronous blocking calls inside Python asyncio services."),
    ("fail-closed-authz", "Audit auth, tenancy, and entitlement code against six fail-closed defect classes."),
    ("finetune-that-improves", "Hard-oracle fine-tuning discipline proving new checkpoints beat baseline."),
    ("floci-local-cloud", "Exercise cloud automation locally against MIT-licensed AWS/Azure/GCP emulators."),
    ("github-actions-image-pipeline", "Cache and stage container image builds cleanly in GitHub Actions."),
    ("github-agentic-c2", "Use GitHub issues, PRs, and git as an auditable agent control plane."),
    ("github-artifact-quota", "Detect and resolve GitHub Actions artifact storage quota freezes."),
    ("github-runner-fleet", "Stand up, verify, and heal self-hosted GitHub Actions runner fleets."),
    ("gpu-vram-attribution", "Attribute exact GPU VRAM consumption across containers and daemons."),
    ("graph-a-repo", "Turn a repository or knowledge base into a queryable semantic graph."),
    ("graph-rag-agent", "Build a graph-backed RAG agent over local documents with awdk."),
    ("hermes-agent", "Install and run Hermes Agent pointed at sovereign local models."),
    ("hetzner-fleet", "Provision Hetzner bare metal and VPS nodes directly into AitherMesh."),
    ("i-have-adhd", "Lead with the next action, numbered steps, and crisp low-friction status."),
    ("install-skills", "Install portable awskills across Claude Code, Codex, Hermes, and Antigravity."),
    ("lan-latency", "Diagnose wired LAN latency and jitter spikes on local compute nodes."),
    ("llm-serving", "Serve AitherOS fleet models via vLLM/awzeal with deterministic tuning."),
    ("local-image-generation", "Generate images locally via ComfyUI, Sana 1.6B TRT, and SD.Next."),
    ("local-inference", "Select and tune local LLM backends (awzeal, llama.cpp, vLLM, Ollama)."),
    ("local-research", "Delegate codebase and web exploration locally to preserve frontier context."),
    ("moat-guard", "Open-core release hygiene preventing private code leaks before publish."),
    ("model-fitness-benchmark", "Evaluate candidate models with hard mechanical oracles instead of vibes."),
    ("model-quantization", "Quantize LLMs to 4-bit/ternary while preserving lm_head/projector precision."),
    ("nvidia-cuda-mcp", "Query up-to-date CUDA documentation and kernel references via MCP."),
    ("ods", "One-command Osmantic Deployment System turning a machine into a private AI server."),
    ("omninode-node", "Join the OmniNode P2P inference mesh in one command."),
    ("openaw", "Connect agents and scripts to openAW search, spaces, and app builder."),
    ("openclaw", "Install and wire OpenClaw personal assistant to local hardware models."),
    ("performance", "Profile and optimize latency, memory, and throughput bottlenecks."),
    ("pooled-inference", "Shard large 284B+ MoE models across multiple local consumer GPUs."),
    ("pooling-deepseek-v4-flash", "Recipe for serving 284B DeepSeek-V4-Flash across multi-box memory pools."),
    ("prove-it-live", "Live-proof verification doctrine: require checks that can actually fail."),
    ("ps5-bridge", "Drive relinked PS5 titles through the local AnyPS5 Aither bridge."),
    ("purecss-art", "Hand-coded layered pure HTML+CSS illustrations."),
    ("ramble-driven-development", "Capture fast intent via voice/ramble and let harnesses enforce precision."),
    ("recover-docker", "Hard-recover wedged Docker Desktop WSL2 engines and restart containers."),
    ("refactor", "Structure-preserving refactoring for clarity and maintainability."),
    ("repo-intake", "Evaluate external GitHub repositories into explicit adopt/adapt/skip decisions."),
    ("repo-is-not-a-runtime", "Separate git checkouts cleanly from running daemon state and data."),
    ("repo-to-website", "Publish any repository README as a live GitHub Pages landing site."),
    ("resume-all", "Snapshot and cleanly resume coding harness sessions across reboots."),
    ("safe-bulk-rename", "Execute collision-safe bulk symbol/product renames in shared worktrees."),
    ("salescompel", "Build and operate Apache-2.0 SalesCompel CRM locally."),
    ("secretguard", "Scan repositories for leaked secrets and purge them safely."),
    ("security-audit", "Comprehensive security audits of code, dependencies, and runtime config."),
    ("ship-an-app-free", "Ship working web apps on $0 free tiers (GH Pages + GH Actions)."),
    ("sovereign-gift-links", "Build byte-verified, single-use, anti-bot sovereign digital gift doors."),
    ("split-inference", "Shard one LLM across multiple machines with llama.cpp RPC."),
    ("tau", "Install and configure Tau minimalist Python terminal coding agent."),
    ("website-as-code", "GitHub Pages frontend + Cloudflare Tunnel backend with live fallback guards."),
    ("windows-goodbye", "Import awnix as a sovereign WSL2 distro with one PowerShell command."),
    ("windows-kernel-leak", "Diagnose Windows process-spawn slowdowns and handle/kernel leaks."),
    ("worktrees", "Manage multi-agent git worktrees exclusively via awgit wt."),
    ("world-model-engineering", "Integrate predictive JEPA/LeWorldModel rollouts into agentic loops."),
    ("xy-charts", "Render deterministic data charts to PNG/SVG/PDF or interactive HTML."),
    ("zeroauthy", "Stand up Apache-2.0 clean-room ZeroAuthy OIDC/SSO identity provider."),
)

# All 102 Aither World Bricks: (id, layer, status, summary)
CANONICAL_BRICKS: Tuple[Tuple[str, str, str, str], ...] = (
    ("awdk", "harness", "public", "Build AI agent fleets — 3 lines, any backend, local or cloud."),
    ("awskills", "memory", "public", "Portable agent skills — self-contained procedures an agent loads on demand."),
    ("awpack", "harness", "public", "First-party agent packs — versioned and installable on their own."),
    ("awm", "memory", "public", "A portable, scoped agent memory."),
    ("aitheros", "substrate", "unpublished", "One file you run, and the machine has a local AI stack."),
    ("awdaemons", "substrate", "unpublished", "The AitherOS daemons as one file — no Python, no signing, no install."),
    ("awdesk", "senses", "no-pages", "Aither World Desk — tray, avatars, decision cards, Living Desktop."),
    ("awnode", "substrate", "public", "A lightweight local gateway bridging apps to local AI backends."),
    ("awrun", "work", "public", "Priority-aware queue and dispatcher for agentic runs and CI builds."),
    ("awpool", "work", "public", "Elastic free-tier work pool across GitHub-hosted runners."),
    ("awedgerunner", "substrate", "public", "Run agent and CI work on edge runners across your mesh."),
    ("awgraph", "memory", "public", "Semantic code graph for agents — AST + tree-sitter call graphs."),
    ("awgit", "work", "public", "Semantic version control on top of git — edit-ops and file leases."),
    ("awdelphi", "reasoning", "public", "Anonymous multi-round expert panels producing a converged answer with trace."),
    ("awclassify", "reasoning", "public", "Classify documents — type, readership, audience, and topic."),
    ("awdecide", "reasoning", "public", "Typed-decision contract (choice/score/bool) over a ladder of backends."),
    ("awtoll", "trust", "public", "Measure what every tool call costs in context from real transcripts."),
    ("awseal", "trust", "public", "Ed25519 sign an artifact so anyone can verify integrity."),
    ("awpatch", "trust", "unpublished", "Cryptographically verified security-patch delivery and atomic rollback."),
    ("awshare", "reach", "public", "Publish an artifact and fetch it back verified."),
    ("awspace", "reach", "public", "Turn any README or Space template into a live GitHub Pages site."),
    ("awsuite", "reach", "public", "Workspace apps as agent tools where no write happens without approval."),
    ("awdit", "trust", "public", "Append-only hash-chained audit trail whose gaps are detectable."),
    ("awbac", "trust", "public", "Role-based access control that fails closed and explains itself."),
    ("awiam", "trust", "public", "Directory and session store that fails honestly."),
    ("awtunnel", "reach", "public", "Reach a local service that has no public address."),
    ("awpermit", "trust", "public", "Scoped, spend-capped, accountable agent capability permits."),
    ("awnest", "trust", "public", "Human-verification gate for community spaces."),
    ("awrena", "reasoning", "public", "Put two agents head to head with a checkable verdict."),
    ("awnboard", "reach", "public", "Self-hosted onboarding front gate for any service."),
    ("awcap", "harness", "public", "Describe a capability once; invoke via CLI, Python, MCP, or relay."),
    ("awexpress", "senses", "public", "Expression packs of stickers, captions, and sounds compiled for every app."),
    ("awscope", "trust", "public", "Unified scope graph for home and work requiring consent to cross."),
    ("awgather", "reach", "public", "Community events synchronized across calendar and Discord."),
    ("awplay", "senses", "public", "Stream a game from your own PC/handheld over your private network."),
    ("awnix", "substrate", "public", "Immutable x86_64 & ARM64 Linux base built for sovereign agents."),
    ("awrecover", "substrate", "public", "Labelled system snapshots with all-or-nothing atomic restore."),
    ("awstorage", "memory", "public", "Index, classify, and diff every drive across every mesh node."),
    ("awsync", "work", "merged", "Keep clients converged with platform state without hiding uncertainty."),
    ("awrelay", "reach", "public", "Portable encrypted agent messaging — findings, alerts, coordination."),
    ("awask", "reach", "public", "Ask the operator a structured question and act on the answer."),
    ("awmail", "reach", "public", "Give an agent a real local-first email address to send and receive."),
    ("awdiscord", "reach", "public", "Run any agent on Discord with an operator in the loop."),
    ("awcrowd", "reach", "public", "Collect community answers and synthesize them with citations."),
    ("mediaforge", "senses", "unpublished", "Creative rendering studio — scenes, boards, and character continuity."),
    ("awnet", "substrate", "public", "Agentic mesh networking — host and join encrypted overlays."),
    ("awswarm", "reasoning", "public", "Run large models across a pool of smaller local GPUs."),
    ("awfind", "memory", "public", "Portable search client — query, results, and ranking."),
    ("awindex", "memory", "public", "Curated git-backed internet index with verifiable trust."),
    ("awbrowse", "senses", "public", "Portable browser automation client — DOM, network, and screenshots."),
    ("awprove", "work", "public", "Drive a page as a real user and prove what actually rendered."),
    ("awdeck", "senses", "public", "Turn an outline into a narrated video with voice provenance."),
    ("awvoice", "senses", "public", "Local speech transcription and Chatterbox voice synthesis."),
    ("awvision", "senses", "public", "Image inspection, Q&A, and visual comparison."),
    ("awcams", "senses", "public", "Private camera recording and event summaries on local storage."),
    ("awscreen", "senses", "public", "Inspect live screen state and grounded click targets."),
    ("awforge", "senses", "planned", "Agent-driven render pipeline — grade, master, animate, train."),
    ("awkit", "senses", "public", "Render live A2UI agent panels directly from tool results."),
    ("awbeads", "senses", "public", "Spatial canvas for arranging and connecting live work beads."),
    ("awsprite", "senses", "public", "Companion spirit that grows strictly from what you teach it."),
    ("awbonsai", "substrate", "public", "Run a quantized language model locally in the browser with zero upload."),
    ("awasp", "substrate", "public", "Stream multi-gigabyte models onto memory-constrained devices."),
    ("awknowledge", "memory", "public", "Evidence-backed engineering doctrine for reliable coding agents."),
    ("awbrain", "memory", "public", "Linked markdown knowledge graph with claims pinned to evidence."),
    ("gawbbonet", "senses", "public", "GobboNet campaigns powered by scoped agent memory and graph recall."),
    ("aitherkvcache", "substrate", "public", "Sub-byte KV cache quantization for high-context LLM inference."),
    ("awrtifact", "work", "public", "Chunked verifiable artifact mirroring via GitHub releases."),
    ("AitherZero", "work", "public", "Cross-platform PowerShell 7+ host provisioning automation."),
    ("AitherConnect", "reach", "public", "Browser extension for page context and Living OS overlay."),
    ("awreason", "reasoning", "public", "Portable reasoning client tracking phases, thoughts, and chains."),
    ("awrecurse", "reasoning", "public", "Recursive reasoning over contexts far larger than a model window."),
    ("awprism", "reasoning", "public", "Turn failures into ranked hypotheses with confirmation tests."),
    ("awrepl", "harness", "public", "Persistent stateful REPL surviving across agent turns."),
    ("awreport", "work", "public", "Secret-scrubbed, deduplicated automated bug reporting."),
    ("awresearch", "reasoning", "public", "Ask a research question and get a cited, verifiable report."),
    ("awfocus", "harness", "public", "Inspect, search, and steer active coding harness sessions."),
    ("awgym", "reasoning", "public", "ARC world-model training gym with multi-role evaluation."),
    ("awpredict", "reasoning", "public", "Latent world-model prediction and surprise scoring."),
    ("awevolve", "reasoning", "public", "Hard-oracle evolutionary file improvement loop."),
    ("awsh", "harness", "public", "Multi-harness AI terminal where natural language meets shell."),
    ("awmine", "memory", "public", "Mine outcomes, lessons, and reusable procedures from agent transcripts."),
    ("awrise", "work", "public", "Wake an agent on a schedule, run one bounded job, and sleep."),
    ("awkno", "memory", "public", "Offline man page for every Aither World brick, stack, and law."),
    ("awwall", "trust", "public", "Fail-closed egress firewall policy for agent workloads."),
    ("awrouter", "harness", "public", "Fleet model router selecting backends by cost, latency, and capability."),
    ("awembed", "memory", "public", "Train domain-tuned local embedding models."),
    ("awlog", "work", "planned", "Ask logs what is failing instead of manual grepping."),
    ("awtax", "work", "public", "Parse tax PDFs (W-2, 1099, returns) into checkable local tables."),
    ("awflow", "work", "public", "Deterministic workflow runtime with journal replay and budget caps."),
    ("awsettings", "trust", "public", "Portable signed agent permissions and configuration."),
    ("awavatar", "senses", "public", "Compile one character spec into rigged animated avatar packs."),
    ("awsaga", "senses", "planned", "World-pack storytelling engine with continuity verification."),
    ("awiris", "senses", "planned", "Reference-image style cards and visual critique."),
    ("awgov", "trust", "public", "Unified policy decision engine (allow, deny, or needs-owner) per tool call."),
    ("awbench", "work", "public", "Hard-oracle benchmark harness for served models with zero LLM-judge bias."),
    ("awstream", "senses", "public", "Dual-stream live producer with OBS control and 1080p HUD."),
    ("awlert", "trust", "public", "Ed25519-signed, AES-256-GCM encrypted lifecycle service alerts."),
    ("awport", "reach", "public", "Leased, firewall-gated encrypted TCP/UDP port forwarding across meshes."),
    ("awboot", "substrate", "unpublished", "Verifiable PXE, iPXE, UEFI HTTP Boot, and bootc bare-metal provisioning."),
    ("awdiscourse", "reach", "unpublished", "Read threads, draft cited replies, and verify Discourse webhooks."),
    ("awcode", "harness", "public", "Native Rust GPUI IDE wired to awrouter and Sovereign Fusion."),
    ("awmusic", "senses", "unpublished", "Sovereign local audio deck for composing and sharing tracks."),
)

# All 62 Forge Agent Personas across all 11 Divisions: (division, (agents...))
CANONICAL_FORGE_DIVISIONS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("core", ("aither", "atlas", "demiurge")),
    ("specialists", ("athena", "automation", "chaos", "executive", "iris", "lyra", "themis")),
    ("elementals", ("aeros", "hydra", "ignis", "terra")),
    ("commerce", ("argus", "plutus", "prospero")),
    ("creative", ("prometheus", "saga", "umbra")),
    ("heralds", ("hera", "vera")),
    ("knights", ("britomart", "elaine", "enid", "galatea", "guinevere", "igraine", "isolde", "lunette", "morgana", "nimue", "ragnelle", "viviane")),
    ("social", ("aeon", "genesis", "love", "malfoid", "mrrobot", "wrath")),
    ("sins", ("envy", "gluttony", "greed", "pride", "sloth")),
    ("civic", ("civic_clerk", "civic_herald", "civic_registrar", "civic_scout")),
    ("unassigned", ("analyst", "claude-code", "edge-worker", "guildbot", "genesis_sovereign", "hermes", "jgames", "openclaw", "polyanalyst", "polytrader", "reasoner", "steamdeck", "system")),
)

_PERSONA_ROLES: Dict[str, str] = {
    "aither": "root",
    "atlas": "orchestrator",
    "demiurge": "architect",
    "athena": "security",
    "iris": "creative",
    "lyra": "research",
    "themis": "governance",
    "prospero": "commerce",
    "plutus": "finance",
    "argus": "monitoring",
    "hera": "wire",
    "vera": "editorial",
    "saga": "storytelling",
    "prometheus": "world_model",
    "ignis": "verifier",
    "hydra": "enterprise",
    "aeros": "routing",
    "terra": "storage",
}

# Top 20 MCP modules from master_catalog.yaml (total across gateway: 336 modules / 2,568 tools)
CANONICAL_MCP_TOP_MODULES: Tuple[Tuple[str, str, int], ...] = (
    ("infrastructure", "mcp_infrastructure.py", 51),
    ("flow", "mcp_flow.py", 44),
    ("hearth", "mcp_hearth.py", 41),
    ("notebooks", "mcp_notebooks.py", 40),
    ("aithergraph", "mcp_aithergraph.py", 36),
    ("saga", "mcp_saga.py", 36),
    ("awstorage", "mcp_awstorage.py", 30),
    ("stripe_admin", "mcp_stripe_admin.py", 29),
    ("relay", "mcp_relay.py", 28),
    ("aither_sprite", "mcp_aither_sprite.py", 26),
    ("training", "mcp_training.py", 26),
    ("cloud_training", "mcp_cloud_training.py", 24),
    ("filesystem", "mcp_filesystem.py", 23),
    ("tasks", "mcp_tasks.py", 23),
    ("cloud_deploy", "mcp_cloud_deploy.py", 21),
    ("rbac", "mcp_rbac.py", 21),
    ("character_forge", "mcp_character_forge.py", 20),
    ("external", "mcp_external.py", 19),
    ("agent_skills", "mcp_agent_skills.py", 18),
    ("platform_brain", "mcp_platform_brain.py", 18),
)

# High-value routed MCP tool catalog for instant 2-hop discovery & offline fallback
# Each tool includes real JSON Schema so :tool-reach pre-validation + 1 self-repair retry is exact.
CANONICAL_MCP_TOOLS: Tuple[Dict[str, Any], ...] = (
    # Prospero (OccupySaaS CRM / eSign / Support / Mail)
    {"name": "salescompel_list_deals", "module": "salescompel", "tier": "uprizeos", "description": "List active SalesCompel CRM deals and pipeline stages.", "input_schema": {"type": "object", "properties": {"stage": {"type": "string"}, "limit": {"type": "integer", "default": 20}}, "required": [], "additionalProperties": False}},
    {"name": "salescompel_pipeline_summary", "module": "salescompel", "tier": "uprizeos", "description": "Summarize open pipeline revenue and deal counts in SalesCompel.", "input_schema": {"type": "object", "properties": {"org": {"type": "string", "default": "default"}}, "required": [], "additionalProperties": False}},
    {"name": "salescompel_upsert_lead", "module": "salescompel", "tier": "uprizeos", "description": "Create or update a CRM lead in SalesCompel (Decision-Card gated).", "input_schema": {"type": "object", "properties": {"name": {"type": "string"}, "email": {"type": "string"}, "company": {"type": "string"}, "value_usd": {"type": "number"}}, "required": ["name", "email"], "additionalProperties": False}},
    {"name": "signxline_list_envelopes", "module": "signxline", "tier": "uprizeos", "description": "List SignXLine e-signature envelopes and signing status.", "input_schema": {"type": "object", "properties": {"status": {"type": "string"}, "limit": {"type": "integer", "default": 20}}, "required": [], "additionalProperties": False}},
    {"name": "signxline_draft_envelope", "module": "signxline", "tier": "uprizeos", "description": "Draft a SignXLine contract envelope for signature (Decision-Card gated).", "input_schema": {"type": "object", "properties": {"title": {"type": "string"}, "recipient_email": {"type": "string"}}, "required": ["title", "recipient_email"], "additionalProperties": False}},
    {"name": "greetwell_list_tickets", "module": "greetwell", "tier": "uprizeos", "description": "List open Greetwell customer support inbox threads.", "input_schema": {"type": "object", "properties": {"status": {"type": "string", "default": "open"}, "limit": {"type": "integer", "default": 20}}, "required": [], "additionalProperties": False}},
    {"name": "mail_list_inbox", "module": "mail", "tier": "hearth", "description": "List recent local AitherMail / Proton Bridge inbox messages.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 15}, "query": {"type": "string"}}, "required": [], "additionalProperties": False}},
    {"name": "mail_send_message", "module": "mail", "tier": "hearth", "description": "Send an outbound email message via AitherMail (Decision-Card gated).", "input_schema": {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}}, "required": ["to", "subject", "body"], "additionalProperties": False}},
    # Demiurge (Engineering / Code / Git / Issues)
    {"name": "gidora_list_issues", "module": "gidora", "tier": "uprizeos", "description": "List engineering issues and sprint items in Gidora.", "input_schema": {"type": "object", "properties": {"project": {"type": "string"}, "limit": {"type": "integer", "default": 20}}, "required": [], "additionalProperties": False}},
    {"name": "gidora_create_issue", "module": "gidora", "tier": "uprizeos", "description": "Create a new Gidora engineering issue (Decision-Card gated).", "input_schema": {"type": "object", "properties": {"title": {"type": "string"}, "priority": {"type": "string", "default": "P2"}, "project": {"type": "string"}}, "required": ["title"], "additionalProperties": False}},
    {"name": "sophidora_search_wiki", "module": "sophidora", "tier": "uprizeos", "description": "Search Sophidora engineering wiki pages and runbooks.", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 10}}, "required": ["query"], "additionalProperties": False}},
    {"name": "awgit_status", "module": "awgit", "tier": "aitheros", "description": "Inspect active awgit worktrees, branches, and file leases.", "input_schema": {"type": "object", "properties": {"repo": {"type": "string"}}, "required": [], "additionalProperties": False}},
    {"name": "awrun_list_jobs", "module": "awrun", "tier": "aitheros", "description": "List queued and active awrun agentic CI jobs.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 15}}, "required": [], "additionalProperties": False}},
    {"name": "codegraph_search", "module": "codegraph", "tier": "aitheros", "description": "Search semantic symbols and call graphs across local repositories.", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 10}}, "required": ["query"], "additionalProperties": False}},
    {"name": "filesystem_list_dir", "module": "filesystem", "tier": "aitheros", "description": "List files and directories inside an allowlisted workspace path.", "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"], "additionalProperties": False}},
    # Atlas (ITSM / Fleet / Infrastructure / Flow)
    {"name": "servidora_list_incidents", "module": "servidora", "tier": "uprizeos", "description": "List active Servidora ITSM incidents and SLA timers.", "input_schema": {"type": "object", "properties": {"org": {"type": "string", "default": "default"}, "limit": {"type": "integer", "default": 20}}, "required": [], "additionalProperties": False}},
    {"name": "serenehr_list_directory", "module": "serenehr", "tier": "uprizeos", "description": "List team directory entries in SereneHR.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}, "required": [], "additionalProperties": False}},
    {"name": "whisperwell_list_rooms", "module": "whisperwell", "tier": "uprizeos", "description": "List private encrypted team rooms in Whisperwell.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}, "required": [], "additionalProperties": False}},
    {"name": "fleet_status", "module": "fleet", "tier": "fairies", "description": "Inspect live AitherMesh fleet node reachability and GPU silicon posture.", "input_schema": {"type": "object", "properties": {"include_offline": {"type": "boolean", "default": True}}, "required": [], "additionalProperties": False}},
    {"name": "infrastructure_status", "module": "infrastructure", "tier": "fairies", "description": "Inspect local and fleet infrastructure services and health probes.", "input_schema": {"type": "object", "properties": {"service": {"type": "string"}}, "required": [], "additionalProperties": False}},
    {"name": "flow_list_runs", "module": "flow", "tier": "aitheros", "description": "List recent deterministic awflow workflow runs and journal checkpoints.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}, "required": [], "additionalProperties": False}},
    {"name": "infrastructure_deploy_unit", "module": "infrastructure", "tier": "fairies", "description": "Deploy or restart a managed infrastructure service unit (Decision-Card gated).", "input_schema": {"type": "object", "properties": {"unit": {"type": "string"}, "node": {"type": "string", "default": "local"}}, "required": ["unit"], "additionalProperties": False}},
    # Athena / MicroSec (Identity / Security / Signed Patching)
    {"name": "zeroauthy_status", "module": "zeroauthy", "tier": "uprizeos", "description": "Check ZeroAuthy OIDC Domain Controller health and issuer discovery.", "input_schema": {"type": "object", "properties": {"tenant_id": {"type": "string", "default": "default"}}, "required": [], "additionalProperties": False}},
    {"name": "microsec_status", "module": "microsec", "tier": "aitheros", "description": "Inspect AitherMicroSec (:8240) Autonomous SOC status and advisory counts.", "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
    {"name": "threat_list_advisories", "module": "threat", "tier": "fairies", "description": "List latest STIX 2.1 security advisories from AitherThreatFeed (:8240).", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}, "required": [], "additionalProperties": False}},
    {"name": "awpatch_apply_patch", "module": "awpatch", "tier": "fairies", "description": "Apply an Ed25519 awseal-verified security patch with atomic rollback (Decision-Card gated).", "input_schema": {"type": "object", "properties": {"pack_id": {"type": "string"}, "dry_run": {"type": "boolean", "default": True}}, "required": ["pack_id"], "additionalProperties": False}},
    {"name": "rbac_check_access", "module": "rbac", "tier": "uprizeos", "description": "Explain fail-closed RBAC decision for a subject, action, and resource.", "input_schema": {"type": "object", "properties": {"subject": {"type": "string"}, "action": {"type": "string"}, "resource": {"type": "string"}}, "required": ["subject", "action", "resource"], "additionalProperties": False}},
    # Lyra (Research / Brain / Math Swarm / World Model)
    {"name": "platform_brain_search", "module": "platform_brain", "tier": "fairies", "description": "Query Lyra / AitherBrain knowledge graph and indexed claims.", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 10}}, "required": ["query"], "additionalProperties": False}},
    {"name": "dr_search", "module": "deep_research", "tier": "fairies", "description": "Execute a keyless multi-angle Deep Research web sweep with citations.", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "depth": {"type": "string", "default": "standard"}}, "required": ["query"], "additionalProperties": False}},
    {"name": "aithergraph_query", "module": "aithergraph", "tier": "fairies", "description": "Traverse entities and causal edges in AitherGraph.", "input_schema": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 12}}, "required": ["query"], "additionalProperties": False}},
    {"name": "math_swarm_status", "module": "math_swarm", "tier": "fairies", "description": "Inspect active Lean 4 / Z3 / SymPy evolutionary math swarm batches.", "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
    {"name": "world_model_status", "module": "world_model", "tier": "fairies", "description": "Check LeWorldModel / JEPA predictive rollout engine posture.", "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
    # HomeOS / Hearth / Creative / Heralds
    {"name": "hearth_list_spaces", "module": "hearth", "tier": "hearth", "description": "List local private HomeOS family spaces stored on this PC.", "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
    {"name": "iris_list_jobs", "module": "iris", "tier": "aitheros", "description": "List recent Iris x Eusyra Studio media generation jobs.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}, "required": [], "additionalProperties": False}},
    {"name": "saga_list_worlds", "module": "saga", "tier": "hearth", "description": "List local Saga worlds, codex entries, and chapters.", "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
    {"name": "vera_list_drafts", "module": "vera", "tier": "aitheros", "description": "List local Markdown editorial drafts and specs in Vera vault.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}, "required": [], "additionalProperties": False}},
    {"name": "hera_wire_summary", "module": "hera", "tier": "aitheros", "description": "Summarize today's live platform broadcast wire and fleet pulse.", "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
    {"name": "notebooks_list_items", "module": "notebooks", "tier": "aitheros", "description": "List re-runnable Aither Agent Notebooks and run status.", "input_schema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 10}}, "required": [], "additionalProperties": False}},
)

# ── Thread-Safe TTL + Stale-While-Revalidate Cache & Peer Cooldowns ──────────

_TTL_LOCK = threading.Lock()
_TTL_CACHE: Dict[str, Tuple[float, Any]] = {}
_SWR_INFLIGHT: set[str] = set()
_HOST_COOLDOWN: Dict[str, float] = {}
STALE_TTL_S = float(os.environ.get("AWNIX_BRIDGE_STALE_TTL_S", "60.0"))
HOST_COOLDOWN_S = float(os.environ.get("AWNIX_BRIDGE_HOST_COOLDOWN_S", "20.0"))


def clear_caches() -> None:
    """Clear all internal TTL caches and peer cooldowns (tests and ?force=1 refreshes)."""
    with _TTL_LOCK:
        _TTL_CACHE.clear()
        _HOST_COOLDOWN.clear()
        _SWR_INFLIGHT.clear()


def _cache_get(key: str, ttl: float = CACHE_TTL_S) -> Tuple[bool, Any]:
    now = time.monotonic()
    with _TTL_LOCK:
        entry = _TTL_CACHE.get(key)
        if entry is not None and (now - entry[0]) < ttl:
            return True, copy.deepcopy(entry[1])
    return False, None


def _cache_get_swr(
    key: str,
    fresh_ttl: float = CACHE_TTL_S,
    stale_ttl: float = STALE_TTL_S,
) -> Tuple[str, Any]:
    """Return ('fresh'|'stale'|'miss', value) for non-blocking UI reads."""
    now = time.monotonic()
    with _TTL_LOCK:
        entry = _TTL_CACHE.get(key)
        if entry is not None:
            age = now - entry[0]
            if age < fresh_ttl:
                return "fresh", copy.deepcopy(entry[1])
            if age < stale_ttl:
                return "stale", copy.deepcopy(entry[1])
    return "miss", None


def _schedule_swr_refresh(key: str, refresh_fn: Callable[[], Any]) -> None:
    with _TTL_LOCK:
        if key in _SWR_INFLIGHT:
            return
        _SWR_INFLIGHT.add(key)

    def _run() -> None:
        try:
            refresh_fn()
        except Exception:
            pass
        finally:
            with _TTL_LOCK:
                _SWR_INFLIGHT.discard(key)

    threading.Thread(target=_run, name=f"awnix-swr-{key[:24]}", daemon=True).start()


def _cache_set(key: str, val: Any) -> None:
    with _TTL_LOCK:
        _TTL_CACHE[key] = (time.monotonic(), copy.deepcopy(val))


def _host_from_url(url: str) -> str:
    try:
        return (urllib.parse.urlparse(url).hostname or "").strip().lower()
    except Exception:
        return ""


def _is_loopback_host(host: str) -> bool:
    return host in ("127.0.0.1", "localhost", "::1", "")


def _is_host_cooled_down(host: str) -> bool:
    if _is_loopback_host(host):
        return False
    with _TTL_LOCK:
        until = _HOST_COOLDOWN.get(host, 0.0)
    return time.monotonic() < until


def _mark_host_cooldown(host: str, seconds: float = HOST_COOLDOWN_S) -> None:
    if _is_loopback_host(host):
        return
    with _TTL_LOCK:
        _HOST_COOLDOWN[host] = time.monotonic() + max(1.0, float(seconds))


def _clear_host_cooldown(host: str) -> None:
    if not host:
        return
    with _TTL_LOCK:
        _HOST_COOLDOWN.pop(host, None)


def _clear_all_host_cooldowns() -> None:
    with _TTL_LOCK:
        _HOST_COOLDOWN.clear()


def _try_load_awnix_wm(script_dir: Optional[Path] = None):
    try:
        import awnix_wm as _wm
        return _wm
    except Exception:
        sdir = str(_script_dir(script_dir))
        if sdir not in sys.path:
            sys.path.insert(0, sdir)
        try:
            import awnix_wm as _wm  # type: ignore
            return _wm
        except Exception:
            return None


def _load_mesh_cfg(home: Optional[Path] = None) -> Dict[str, Any]:
    try:
        import awnix_mesh_config as _mc
        return _mc.load_mesh_config(home=home)
    except Exception:
        sdir = str(_script_dir())
        if sdir not in sys.path:
            sys.path.insert(0, sdir)
        try:
            import awnix_mesh_config as _mc  # type: ignore
            return _mc.load_mesh_config(home=home)
        except Exception:
            return {}


# ── General Helpers ──────────────────────────────────────────────────────────


def _is_test_offline() -> bool:
    return os.environ.get("AITHER_TEST_OFFLINE") == "1"


def _home_dir(home: Optional[Path] = None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def _script_dir(script_dir: Optional[Path] = None) -> Path:
    return Path(script_dir) if script_dir is not None else Path(__file__).resolve().parent


def _scrub_secrets(obj: Any) -> Any:
    """Recursively redact any secret/token fields before returning JSON to UI callers."""
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if _SECRET_KEY_RE.search(ks):
                continue
            out[ks] = _scrub_secrets(v)
        return out
    if isinstance(obj, list):
        return [_scrub_secrets(x) for x in obj]
    return obj


def _atomic_write_json(path: Path, data: Any, *, mode: Optional[int] = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        if mode is not None:
            try:
                os.fchmod(fd, mode)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json_file(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        pass
    return default


def _read_bearer_token(home: Optional[Path] = None, env_keys: Sequence[str] = ("AITHER_LOCAL_TOKEN", "AITHER_MCP_TOKEN")) -> str:
    for ek in env_keys:
        val = os.environ.get(ek, "").strip()
        if val:
            return val
    h = _home_dir(home)
    for cand in (h / ".aither" / "daemon-token", h / ".aither" / "local-token"):
        try:
            if cand.is_file():
                tok = cand.read_text(encoding="utf-8", errors="ignore").strip()
                if tok:
                    return tok
        except OSError:
            pass
    return ""


def _http_probe_json(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = PROBE_TIMEOUT_S,
) -> Tuple[bool, int, Dict[str, Any], Optional[str]]:
    """Fast loopback/mesh JSON probe bounded strictly to timeout (default 1.5s)."""
    hdrs: Dict[str, str] = {"Accept": "application/json", "User-Agent": "awnix-platform-bridge/1.0"}
    if headers:
        hdrs.update(headers)
    data_bytes: Optional[bytes] = None
    if payload is not None:
        data_bytes = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data_bytes, headers=hdrs, method=method)
    ctx = None
    if url.startswith("https://127.0.0.1") or url.startswith("https://localhost") or url.startswith("https://100.64."):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            raw = resp.read(262144).decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except Exception:
                parsed = {"raw": raw[:300]}
            if not isinstance(parsed, dict):
                parsed = {"data": parsed}
            return True, int(getattr(resp, "status", 200)), parsed, None
    except urllib.error.HTTPError as he:
        raw = ""
        try:
            raw = he.read(65536).decode("utf-8", errors="replace")
        except Exception:
            pass
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except Exception:
            parsed = {"error": raw[:240]}
        if not isinstance(parsed, dict):
            parsed = {"error": str(parsed)[:240]}
        err = str(parsed.get("error") or parsed.get("detail") or f"HTTP {he.code}")
        return False, int(he.code), parsed, err
    except Exception as exc:
        return False, 0, {}, str(exc)[:180]


def _tcp_open(host: str, port: int, timeout: float = 0.25) -> bool:
    if _is_test_offline():
        return False
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _fleet_host(home: Optional[Path] = None) -> str:
    for key in ("AWNIX_FLEET_HOST", "AWNIX_5090_HOST", "AITHER_MESH_CORE_HOST"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    cfg = _load_mesh_cfg(home=home)
    return str(cfg.get("gpu_host") or "").strip()


def _spark_host(home: Optional[Path] = None) -> str:
    val = os.environ.get("AWNIX_SPARK_HOST", "").strip()
    if val:
        return val
    cfg = _load_mesh_cfg(home=home)
    return str(cfg.get("spark_host") or "").strip()


def _candidate_service_urls(port: int, *, include_fleet: bool = True, home: Optional[Path] = None) -> List[str]:
    urls = [f"http://127.0.0.1:{int(port)}"]
    if include_fleet:
        fh = _fleet_host(home=home)
        if fh and fh not in ("127.0.0.1", "localhost", "::1"):
            urls.append(f"http://{fh}:{int(port)}")
    return urls


def _probe_first_healthy(
    urls: Sequence[str],
    path: str = "/health",
    *,
    timeout: float = PROBE_TIMEOUT_S,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Tuple[bool, str, Dict[str, Any], Optional[str]]:
    if _is_test_offline() and probe_fn is None:
        return False, (urls[0] if urls else ""), {}, "offline_test_mode"
    last_err: Optional[str] = "unreachable"
    last_url = urls[0] if urls else ""
    per_try = max(0.35, min(timeout, PROBE_TIMEOUT_S))
    for base in urls:
        last_url = base
        host = _host_from_url(base)
        if probe_fn is None and _is_host_cooled_down(host):
            last_err = "peer_cooldown"
            continue
        full = f"{base.rstrip('/')}{path}"
        if probe_fn is not None:
            ok, code, data, err = probe_fn(full, per_try)
        else:
            ok, code, data, err = _http_probe_json(full, timeout=per_try)
        if ok:
            if probe_fn is None:
                _clear_host_cooldown(host)
            return True, base, data, None
        if probe_fn is None and code == 0:
            _mark_host_cooldown(host)
        last_err = err or "unreachable"
    return False, last_url, {}, last_err


# ── Hyprland & Systemd Live Helpers ──────────────────────────────────────────


def collect_hyprland_windows(
    *,
    hypr_runner: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """Return active Hyprland windows safely with 1.5s timeout and 15s cache."""
    if hypr_runner is not None:
        try:
            res = hypr_runner()
            return res if isinstance(res, list) else []
        except Exception:
            return []
    if _is_test_offline():
        return []
    if not force:
        hit, val = _cache_get("hypr_windows")
        if hit and isinstance(val, list):
            return val
    hyprctl = shutil.which("hyprctl")
    if not hyprctl:
        _cache_set("hypr_windows", [])
        return []
    try:
        proc = subprocess.run(
            [hyprctl, "clients", "-j"],
            capture_output=True,
            text=True,
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            _cache_set("hypr_windows", [])
            return []
        raw = json.loads(proc.stdout)
        if not isinstance(raw, list):
            _cache_set("hypr_windows", [])
            return []
        wins: List[Dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("mapped", True):
                continue
            ws_obj = item.get("workspace") if isinstance(item.get("workspace"), dict) else {}
            wins.append({
                "address": str(item.get("address") or ""),
                "class": str(item.get("class") or item.get("initialClass") or ""),
                "title": str(item.get("title") or item.get("initialTitle") or "")[:140],
                "workspace": int(ws_obj.get("id") or 0),
                "focused": bool(item.get("focusHistoryID", 99) == 0),
            })
        _cache_set("hypr_windows", wins)
        return wins
    except Exception:
        return []


def _check_systemd_unit(
    unit: str,
    *,
    systemctl_runner: Optional[Callable[[str], str]] = None,
) -> str:
    if systemctl_runner is not None:
        try:
            return str(systemctl_runner(unit) or "unknown").strip().lower()
        except Exception:
            return "unknown"
    if _is_test_offline():
        return "inactive"
    sc = shutil.which("systemctl")
    if not sc:
        return "unavailable"
    try:
        proc = subprocess.run(
            [sc, "--user", "is-active", unit],
            capture_output=True,
            text=True,
            timeout=min(1.0, PROBE_TIMEOUT_S),
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip().lower()
        return out or ("active" if proc.returncode == 0 else "inactive")
    except Exception:
        return "unknown"


def _batch_check_systemd_units(
    units: Sequence[str],
    *,
    systemctl_runner: Optional[Callable[[str], str]] = None,
    force: bool = False,
) -> Dict[str, str]:
    """Query multiple systemd --user units in ONE subprocess call (cached 5s) instead of N forks."""
    unit_list = [str(u) for u in units if str(u).strip()]
    if not unit_list:
        return {}
    if systemctl_runner is not None:
        return {u: _check_systemd_unit(u, systemctl_runner=systemctl_runner) for u in unit_list}
    if _is_test_offline():
        return {u: "inactive" for u in unit_list}

    cache_key = "systemd_batch:" + ",".join(unit_list)
    if not force:
        hit, cached = _cache_get(cache_key, ttl=5.0)
        if hit and isinstance(cached, dict):
            return cached

    sc = shutil.which("systemctl")
    if not sc:
        out = {u: "unavailable" for u in unit_list}
        _cache_set(cache_key, out)
        return out

    out = {u: "unknown" for u in unit_list}
    try:
        proc = subprocess.run(
            [sc, "--user", "is-active", *unit_list],
            capture_output=True,
            text=True,
            timeout=min(1.2, PROBE_TIMEOUT_S),
            check=False,
        )
        lines = [ln.strip().lower() for ln in (proc.stdout or "").splitlines() if ln.strip()]
        for u, val in zip(unit_list, lines):
            out[u] = val or "unknown"
    except Exception:
        pass
    _cache_set(cache_key, out)
    return out


# ── Deliverable 1: GET /api/apps/catalog & POST /api/apps/launch ─────────────


def _load_flagship_apps_module(script_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Load the 10 canonical flagship apps from awnix_agent_apps.py (falling back cleanly)."""
    sdir = _script_dir(script_dir)
    for cand in (sdir / "awnix_agent_apps.py", Path.home() / ".local" / "bin" / "awnix_agent_apps.py"):
        if not cand.is_file():
            continue
        try:
            mod = sys.modules.get("awnix_agent_apps")
            if mod is None:
                loader = importlib.machinery.SourceFileLoader("awnix_agent_apps", str(cand))
                spec = importlib.util.spec_from_loader(loader.name, loader)
                if spec is not None:
                    mod = importlib.util.module_from_spec(spec)
                    loader.exec_module(mod)
            fdict = getattr(mod, "FLAGSHIP_APPS", None) if mod is not None else None
            if isinstance(fdict, dict) and fdict:
                merged: Dict[str, Dict[str, Any]] = {}
                for fid, base in _FLAGSHIP_FALLBACK.items():
                    live = fdict.get(fid) if isinstance(fdict.get(fid), dict) else {}
                    merged[fid] = {
                        **base,
                        "name": str(live.get("name") or base["name"]),
                        "subtitle": str(live.get("subtitle") or base["subtitle"]),
                        "launcher": str(live.get("launcher") or base["launcher"]),
                        "agent_id": str(live.get("agent_id") or base["agent_id"]),
                    }
                return merged
        except Exception:
            continue
    return copy.deepcopy(_FLAGSHIP_FALLBACK)


def _classify_desktop_app(app_id: str, name: str, categories: str, exec_str: str) -> Tuple[str, List[str]]:
    """Assign a clean category and 4-tier visibility tags to a discovered .desktop app."""
    low = f"{app_id} {name} {categories} {exec_str}".lower()
    # Explicit HomeOS macOS/Pop!_OS core set
    home_core = {
        "awnix-strata-files", "aither-browser", "aither-mail", "awnix-calendar",
        "aitherone", "awnix-media-viewer", "artcraft", "gobbonet", "awnix-theme-studio",
        "awnix-system-care", "aither-aac", "awnix-capture", "awnix-record",
    }
    if app_id in home_core:
        tiers = ["hearth", "aitheros", "uprizeos"]
        if app_id in ("awnix-strata-files", "aither-browser", "awnix-theme-studio"):
            tiers.append("fairies")
    elif any(k in low for k in ("swarm", "bead-space", "microsec", "darkmatter", "aithernet", "fairies", "hpc", "cluster", "awxr")):
        tiers = ["aitheros", "fairies"]
    elif any(k in low for k in ("uprize", "salescompel", "signxline", "gidora", "zeroauthy", "sophidora", "servidora", "serenehr", "whisperwell", "greetwell", "datawell", "occupysaas", "garg")):
        tiers = ["uprizeos", "aitheros"]
    elif any(k in low for k in ("awsh", "awdk", "awnode", "awcode", "tui", "terminal", "vim", "decisions", "nexus", "awbeam", "awcast", "awdive", "doctor", "snapshot", "development")):
        tiers = ["aitheros", "uprizeos", "fairies"]
    elif any(k in low for k in ("audio", "video", "music", "photo", "graphics", "studio", "game", "art", "media")):
        tiers = ["hearth", "aitheros", "fairies"]
    else:
        tiers = ["hearth", "aitheros", "uprizeos"]

    if any(k in low for k in ("file", "strata", "nautilus", "dolphin")):
        cat = "files"
    elif any(k in low for k in ("browser", "chromium", "firefox", "web")):
        cat = "browser"
    elif any(k in low for k in ("mail", "chat", "calendar", "comms", "discord", "whisperwell")):
        cat = "comms"
    elif any(k in low for k in ("code", "ide", "awsh", "awdk", "terminal", "vim", "git", "tui", "development")):
        cat = "development"
    elif any(k in low for k in ("security", "microsec", "zeroauthy", "decisions", "shield", "aithernet")):
        cat = "security"
    elif any(k in low for k in ("media", "audio", "video", "art", "studio", "music", "camera", "record", "capture")):
        cat = "creative"
    elif any(k in low for k in ("office", "aitherone", "doc", "sheet", "slide", "note", "blog")):
        cat = "office"
    elif any(k in low for k in ("setting", "theme", "care", "power", "doctor", "install", "oobe", "system")):
        cat = "system"
    else:
        cat = "apps"
    return cat, tiers


def _parse_desktop_file(path: Path) -> Optional[Dict[str, Any]]:
    """Parse a freedesktop .desktop entry cleanly using stdlib configparser."""
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        cp.read_string(raw)
    except Exception:
        return None
    if not cp.has_section("Desktop Entry"):
        return None
    sec = cp["Desktop Entry"]
    if str(sec.get("Type", "Application")).strip() != "Application":
        return None
    if str(sec.get("Hidden", "false")).strip().lower() == "true":
        return None
    if str(sec.get("NoDisplay", "false")).strip().lower() == "true":
        return None
    name = str(sec.get("Name", "")).strip()
    exec_raw = str(sec.get("Exec", "")).strip()
    if not name or not exec_raw:
        return None
    app_id = re.sub(r"[^a-z0-9._-]+", "-", path.stem.strip().lower()).strip("-")
    if not app_id:
        return None
    subtitle = str(sec.get("Comment") or sec.get("GenericName") or "").strip()[:140]
    icon = str(sec.get("Icon") or "app-window").strip()
    cats = str(sec.get("Categories") or "").strip()
    wm_class = str(sec.get("StartupWMClass") or "").strip()
    cat, tiers = _classify_desktop_app(app_id, name, cats, exec_raw)
    # Strip desktop field codes (%u, %U, %f, %F, %i, %c, %k) for safe exec_hint
    exec_hint = re.sub(r"\s+%[fFuUdDnNickvm]", "", exec_raw).strip()
    return {
        "id": app_id,
        "name": name,
        "subtitle": subtitle or f"Native {name} application",
        "category": cat,
        "tiers": tiers,
        "kind": "native",
        "icon": icon,
        "exec_hint": exec_hint,
        "desktop_file": str(path),
        "desktop_stem": path.stem,
        "wm_class": wm_class,
        "running": False,
        "windows": [],
        "service_unit": None,
        "service_active": False,
    }


def _match_windows_for_app(app: Dict[str, Any], windows: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not windows:
        return []
    aid = str(app.get("id") or "").lower()
    name = str(app.get("name") or "").lower()
    wmc = str(app.get("wm_class") or "").lower()
    eh = str(app.get("exec_hint") or "").lower()
    tokens = {t for t in (aid, wmc, aid.replace("awnix-", ""), aid.replace("aither-", "")) if len(t) >= 3}
    matched: List[Dict[str, Any]] = []
    for w in windows:
        wc = str(w.get("class") or "").lower()
        wt = str(w.get("title") or "").lower()
        if any(tok in wc or (len(tok) >= 5 and tok in wt) for tok in tokens) or (len(name) >= 4 and name in wt):
            matched.append({
                "address": str(w.get("address") or ""),
                "title": str(w.get("title") or ""),
                "class": str(w.get("class") or ""),
                "workspace": int(w.get("workspace") or 0),
            })
        elif eh and len(eh.split()[0]) >= 5 and Path(eh.split()[0]).name.lower() in wc:
            matched.append({
                "address": str(w.get("address") or ""),
                "title": str(w.get("title") or ""),
                "class": str(w.get("class") or ""),
                "workspace": int(w.get("workspace") or 0),
            })
    return matched


def _load_deployed_openaw_apps(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    h = _home_dir(home)
    p = h / ".config" / "awnix" / "deployed-apps.json"
    raw = _read_json_file(p, [])
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, dict) and isinstance(raw.get("apps"), list):
        return [x for x in raw["apps"] if isinstance(x, dict)]
    return []


def build_apps_catalog(
    *,
    tier: str = "",
    query: str = "",
    kind: str = "",
    home: Optional[Path] = None,
    script_dir: Optional[Path] = None,
    desktop_dirs: Optional[Sequence[Path]] = None,
    hypr_runner: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    systemctl_runner: Optional[Callable[[str], str]] = None,
    include_system_usr: bool = True,
) -> Dict[str, Any]:
    """Merge installed native *.desktop apps + 10 flagship apps + OccupySaaS services."""
    h = _home_dir(home)
    sdir = _script_dir(script_dir)
    windows = collect_hyprland_windows(hypr_runner=hypr_runner)

    # Scan order: user local applications -> repo desktop/linux -> /usr/share/applications
    if desktop_dirs is not None:
        scan_dirs = [Path(d) for d in desktop_dirs]
    else:
        scan_dirs = [
            h / ".local" / "share" / "applications",
            sdir,
        ]
        if include_system_usr:
            scan_dirs.append(Path("/usr/share/applications"))

    by_id: Dict[str, Dict[str, Any]] = {}
    scan_key = "desktop_scan:" + "|".join(str(d) for d in scan_dirs)
    cached_hit, cached_scan = (False, None) if desktop_dirs is not None else _cache_get(scan_key)
    if cached_hit and isinstance(cached_scan, dict):
        by_id = cached_scan
    else:
        usr_added = 0
        for d in scan_dirs:
            if not d.is_dir():
                continue
            is_usr = str(d).startswith("/usr/share/")
            try:
                files = sorted(d.glob("*.desktop"), key=lambda p: p.name.lower())
            except OSError:
                continue
            for df in files:
                if is_usr and usr_added >= 80:
                    break
                entry = _parse_desktop_file(df)
                if not entry:
                    continue
                aid = entry["id"]
                if aid in by_id:
                    continue
                by_id[aid] = entry
                if is_usr:
                    usr_added += 1
        if desktop_dirs is None:
            _cache_set(scan_key, by_id)

    # Merge all 10 flagship apps from awnix_agent_apps.py (override/tag kind="flagship")
    flagships = _load_flagship_apps_module(script_dir=sdir)
    for fid, fspec in flagships.items():
        existing = by_id.get(fid)
        by_id[fid] = {
            "id": fid,
            "name": str(fspec["name"]),
            "subtitle": str(fspec["subtitle"]),
            "category": str(fspec.get("category") or "flagship"),
            "tiers": list(fspec.get("tiers") or ["aitheros", "fairies"]),
            "kind": "flagship",
            "icon": str(fspec.get("icon") or (existing.get("icon") if existing else "sparkles")),
            "exec_hint": str(fspec.get("launcher") or f"awnix-{fid}"),
            "desktop_file": existing.get("desktop_file") if existing else None,
            "desktop_stem": existing.get("desktop_stem") if existing else fid,
            "wm_class": existing.get("wm_class") if existing else f"awnix-{fid}",
            "running": False,
            "windows": [],
            "service_unit": None,
            "service_active": False,
        }

    # Merge OccupySaaS & local systemd service apps (attach service_unit + service_active via single batched check)
    svc_states = _batch_check_systemd_units(
        [str(svc["unit"]) for svc in OCCUPYSAAS_SYSTEMD_UNITS],
        systemctl_runner=systemctl_runner,
    )
    for svc in OCCUPYSAAS_SYSTEMD_UNITS:
        unit = str(svc["unit"])
        st = svc_states.get(unit, "unknown")
        sid = str(svc["id"])
        active = st == "active"
        if sid in by_id:
            by_id[sid]["service_unit"] = unit
            by_id[sid]["service_active"] = active
            if active:
                by_id[sid]["running"] = True
        else:
            by_id[sid] = {
                "id": sid,
                "name": str(svc["label"]),
                "subtitle": f"Sovereign service ({unit}) on :{svc['port']}",
                "category": str(svc.get("category") or "service"),
                "tiers": list(svc.get("tiers") or ["uprizeos"]),
                "kind": "service",
                "icon": "server",
                "exec_hint": f"awnix-open-app http://127.0.0.1:{svc['port']}/ {sid}",
                "desktop_file": None,
                "desktop_stem": None,
                "wm_class": sid,
                "running": active,
                "windows": [],
                "service_unit": unit,
                "service_active": active,
            }

    # Match active Hyprland windows against every discovered app
    all_apps: List[Dict[str, Any]] = []
    for app in by_id.values():
        matched_wins = _match_windows_for_app(app, windows)
        app["windows"] = matched_wins
        app["running"] = bool(matched_wins) or bool(app.get("service_active"))
        # Strip internal helper keys from public API response
        all_apps.append({
            "id": app["id"],
            "name": app["name"],
            "subtitle": app["subtitle"],
            "category": app["category"],
            "tiers": app["tiers"],
            "kind": app["kind"],
            "icon": app["icon"],
            "exec_hint": app["exec_hint"],
            "running": app["running"],
            "windows": app["windows"],
            "service_unit": app["service_unit"],
            "service_active": app["service_active"],
        })

    # Stable sort: running first, flagship next, then alphabetical
    kind_rank = {"flagship": 0, "native": 1, "service": 2}
    all_apps.sort(key=lambda a: (0 if a["running"] else 1, kind_rank.get(a["kind"], 3), a["name"].lower()))

    # Optional filters (?tier=, ?q=, ?kind=)
    tier_f = str(tier or "").strip().lower()
    kind_f = str(kind or "").strip().lower()
    q_f = str(query or "").strip().lower()
    filtered = all_apps
    if tier_f in CANONICAL_TIERS:
        filtered = [a for a in filtered if tier_f in (a.get("tiers") or [])]
    if kind_f in ("native", "flagship", "service"):
        filtered = [a for a in filtered if a["kind"] == kind_f]
    if q_f:
        filtered = [
            a for a in filtered
            if q_f in a["id"].lower()
            or q_f in a["name"].lower()
            or q_f in a["subtitle"].lower()
            or q_f in a["category"].lower()
        ]

    # Preserve legacy 3-part taxonomy + deployed_apps for existing callers/tests
    deployed = _load_deployed_openaw_apps(home=h)
    completed_apps = [
        {"id": "salescompel", "name": "SalesCompel", "description": "Native sovereign CRM & pipeline desk", "category": "completed_apps", "app_id": "salescompel"},
        {"id": "gidora", "name": "Gidora", "description": "Engineering issues, triage & sprint tracker", "category": "completed_apps", "app_id": "gidora"},
        {"id": "signxline", "name": "SignXLine", "description": "Cryptographic e-signature & contract flow", "category": "completed_apps", "app_id": "signxline"},
        {"id": "sophidora", "name": "Sophidora", "description": "Team wiki & verified knowledge base", "category": "completed_apps", "app_id": "sophidora"},
        {"id": "servidora", "name": "Servidora", "description": "ITSM incidents, SLAs & service catalog", "category": "completed_apps", "app_id": "servidora"},
        {"id": "serenehr", "name": "SereneHR", "description": "People directory, onboarding & PTO", "category": "completed_apps", "app_id": "serenehr"},
        {"id": "whisperwell", "name": "Whisperwell", "description": "Private team rooms & encrypted chat", "category": "completed_apps", "app_id": "whisperwell"},
        {"id": "greetwell", "name": "Greetwell", "description": "Customer inbox & escalation desk", "category": "completed_apps", "app_id": "greetwell"},
        {"id": "datawell", "name": "DataWell", "description": "Observability, metrics & trace explorer", "category": "completed_apps", "app_id": "datawell"},
        {"id": "zeroauthy", "name": "ZeroAuthy", "description": "Sovereign OIDC, Passkeys & SSO identity", "category": "completed_apps", "app_id": "zeroauthy"},
        {"id": "aitherone", "name": "AitherOne", "description": "Local docs, sheets & slides studio", "category": "completed_apps", "app_id": "aitherone"},
        {"id": "artcraft", "name": "ArtCraft", "description": "Local visual creation & canvas studio", "category": "completed_apps", "app_id": "artcraft"},
        {"id": "terminal", "name": "AitherShell", "description": "Local PTY harness & multi-agent terminal", "category": "completed_apps", "app_id": "terminal"},
    ]
    completed_solutions = [
        {"id": "occupysaas-suite", "name": "OccupySaaS Sovereign Business Suite", "description": "Full 10-Headed Hydra enterprise suite inside UprizeOS", "category": "completed_solutions", "app_id": "occupysaas"},
        {"id": "sovereign-dev-studio", "name": "Sovereign Dev Studio", "description": "AitherOS workstation + OpenAW + awsh + Strata files", "category": "completed_solutions", "app_id": "mission-control"},
        {"id": "homeos-personal-suite", "name": "HomeOS Personal Suite", "description": "OpenAW Ask/Search, Chat, Feed, Spaces, Messaging & Notes", "category": "completed_solutions", "app_id": "gobbonet"},
    ]

    counts = {
        "total": len(filtered),
        "native": sum(1 for a in filtered if a["kind"] == "native"),
        "flagship": sum(1 for a in filtered if a["kind"] == "flagship"),
        "service": sum(1 for a in filtered if a["kind"] == "service"),
        "running": sum(1 for a in filtered if a["running"]),
    }
    return {
        "ok": True,
        "ts": round(time.time(), 2),
        "apps": filtered,
        "counts": counts,
        "taxonomy": {
            "projects": deployed,
            "completed_apps": completed_apps,
            "completed_solutions": completed_solutions,
        },
        "deployed_apps": deployed,
    }


def _default_spawn(argv: List[str]) -> Tuple[bool, Optional[int], Optional[str]]:
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        return True, int(proc.pid), None
    except OSError as exc:
        return False, None, str(exc)[:180]


def launch_catalog_app(
    app_id: str,
    *,
    tier: str = "",
    home: Optional[Path] = None,
    script_dir: Optional[Path] = None,
    desktop_dirs: Optional[Sequence[Path]] = None,
    spawner: Optional[Callable[[List[str]], Tuple[bool, Optional[int], Optional[str]]]] = None,
    hypr_runner: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    systemctl_runner: Optional[Callable[[str], str]] = None,
    include_system_usr: bool = True,
) -> Tuple[int, Dict[str, Any]]:
    """Strictly allowlisted catalog app launcher — ZERO arbitrary shell execution."""
    raw_id = str(app_id or "").strip().lower()
    if not raw_id or not _SAFE_ID_RE.fullmatch(raw_id):
        return 400, {"ok": False, "id": raw_id, "tier": tier or "", "launched": False, "focused": False, "method": None, "pid": None, "error": "invalid_app_id"}

    catalog = build_apps_catalog(
        home=home,
        script_dir=script_dir,
        desktop_dirs=desktop_dirs,
        hypr_runner=hypr_runner,
        systemctl_runner=systemctl_runner,
        include_system_usr=include_system_usr,
    )
    app_map = {a["id"]: a for a in catalog["apps"]}
    entry = app_map.get(raw_id)
    if entry is None:
        return 404, {"ok": False, "id": raw_id, "tier": tier or "", "launched": False, "focused": False, "method": None, "pid": None, "error": f"unknown_app_id: {raw_id}"}

    eff_tier = str(tier or "").strip().lower()
    if eff_tier not in CANONICAL_TIERS:
        eff_tier = (entry.get("tiers") or ["aitheros"])[0]
    spawn = spawner or _default_spawn
    h = _home_dir(home)
    lbin = h / ".local" / "bin"

    # 1. Focus existing Hyprland window if already running (delegates to canonical awnix_wm in production)
    wins = entry.get("windows") or []
    if wins:
        addr = str(wins[0].get("address") or "").strip()
        if _HEX_ADDR_RE.match(addr):
            if spawner is not None:
                hyprctl = shutil.which("hyprctl")
                argv = [hyprctl or "hyprctl", "dispatch", "focuswindow", f"address:{addr}"]
                ok, pid, err = spawn(argv)
                return (200 if ok else 500), {
                    "ok": ok,
                    "id": raw_id,
                    "tier": eff_tier,
                    "launched": ok,
                    "focused": ok,
                    "method": "hypr-focus",
                    "pid": pid,
                    "error": err,
                }
            wm = _try_load_awnix_wm(script_dir=script_dir)
            if wm is not None and hasattr(wm, "focus_or_raise"):
                fres = wm.focus_or_raise(addr, home=h)
                if isinstance(fres, dict):
                    ok = bool(fres.get("ok"))
                    ferr = None if ok else str(fres.get("error") or "focus_failed")
                else:
                    ok = bool(fres)
                    ferr = None if ok else "focus_failed"
                return (200 if ok else 500), {
                    "ok": ok,
                    "id": raw_id,
                    "tier": eff_tier,
                    "launched": ok,
                    "focused": ok,
                    "method": "hypr-focus",
                    "pid": None,
                    "error": ferr,
                }

    # 2. Flagship app (:9446 / ~/.local/bin/awnix-<id>)
    if entry["kind"] == "flagship":
        hint = str(entry.get("exec_hint") or f"awnix-{raw_id}").strip()
        cand_bin = lbin / hint
        if cand_bin.is_file():
            argv = [str(cand_bin)]
        else:
            open_app = lbin / "awnix-open-app"
            open_bin = str(open_app) if open_app.is_file() else (shutil.which("awnix-open-app") or "awnix-open-app")
            argv = [open_bin, f"http://127.0.0.1:9446/apps/{raw_id}/", raw_id]
        ok, pid, err = spawn(argv)
        return (200 if ok else 500), {
            "ok": ok,
            "id": raw_id,
            "tier": eff_tier,
            "launched": ok,
            "focused": False,
            "method": "flagship-9446",
            "pid": pid,
            "error": err,
        }

    # 3. Service app via awnix-open-app
    if entry["kind"] == "service":
        hint_parts = shlex.split(str(entry.get("exec_hint") or ""))
        if len(hint_parts) >= 3 and hint_parts[0] == "awnix-open-app":
            open_app = lbin / "awnix-open-app"
            bin_p = str(open_app) if open_app.is_file() else (shutil.which("awnix-open-app") or "awnix-open-app")
            argv = [bin_p, hint_parts[1], hint_parts[2]]
            ok, pid, err = spawn(argv)
            return (200 if ok else 500), {
                "ok": ok,
                "id": raw_id,
                "tier": eff_tier,
                "launched": ok,
                "focused": False,
                "method": "awnix-open-app",
                "pid": pid,
                "error": err,
            }

    # 4. Native .desktop app via gtk-launch or safe parsed exec_hint (zero shell=True!)
    gtk_launch = shutil.which("gtk-launch")
    user_desktop = h / ".local" / "share" / "applications" / f"{raw_id}.desktop"
    sys_desktop = Path("/usr/share/applications") / f"{raw_id}.desktop"
    if gtk_launch and (user_desktop.is_file() or sys_desktop.is_file()):
        ok, pid, err = spawn([gtk_launch, f"{raw_id}.desktop"])
        return (200 if ok else 500), {
            "ok": ok,
            "id": raw_id,
            "tier": eff_tier,
            "launched": ok,
            "focused": False,
            "method": "gtk-launch",
            "pid": pid,
            "error": err,
        }

    try:
        argv = shlex.split(str(entry.get("exec_hint") or ""))
    except ValueError:
        argv = []
    if not argv:
        return 500, {"ok": False, "id": raw_id, "tier": eff_tier, "launched": False, "focused": False, "method": None, "pid": None, "error": "empty_exec_hint"}

    # Strip leading `env KEY=VAL` tokens safely if present in .desktop Exec=
    idx = 0
    if argv[0] == "env":
        idx = 1
        while idx < len(argv) and "=" in argv[idx] and not argv[idx].startswith("-"):
            idx += 1
    if idx < len(argv):
        cmd0 = argv[idx]
        if not os.path.isabs(cmd0):
            cand = lbin / cmd0
            if cand.is_file():
                argv[idx] = str(cand)
            else:
                found = shutil.which(cmd0)
                if found:
                    argv[idx] = found
    method = "awnix-open-app" if "awnix-open-app" in argv[idx if idx < len(argv) else 0] else "exec"
    ok, pid, err = spawn(argv)
    return (200 if ok else 500), {
        "ok": ok,
        "id": raw_id,
        "tier": eff_tier,
        "launched": ok,
        "focused": False,
        "method": method,
        "pid": pid,
        "error": err,
    }


# ── Deliverable 3: GET /api/platform/summary ─────────────────────────────────


def _collect_awrise_jobs(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    h = _home_dir(home)
    for cand in (h / ".aither" / "awrise" / "jobs.json", h / ".config" / "awrise" / "jobs.json"):
        doc = _read_json_file(cand, None)
        if not isinstance(doc, dict):
            continue
        jobs_map = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else doc
        out: List[Dict[str, Any]] = []
        for k, v in list(jobs_map.items())[:30]:
            if isinstance(v, dict):
                out.append({
                    "name": str(v.get("name") or k),
                    "schedule": str(v.get("schedule") or v.get("cron") or ""),
                    "enabled": bool(v.get("enabled", True)),
                    "last_state": str(v.get("last_state") or v.get("last_verdict") or "idle"),
                })
        if out:
            return out
    return []


def load_decoy_tools(home: Optional[Path] = None) -> List[str]:
    """Load persistent decoy_tools quarantine list from ~/.aither/decoy_tools.json + defaults."""
    decoys = set(_DEFAULT_DECOY_TOOLS)
    env_p = os.environ.get("AWNIX_DECOY_TOOLS_PATH", "").strip()
    h = _home_dir(home)
    cands: List[Path] = []
    if env_p:
        cands.append(Path(env_p).expanduser())
    cands.extend([
        h / ".aither" / "decoy_tools.json",
        h / ".config" / "awnix" / "decoy_tools.json",
    ])
    for cand in cands:
        doc = _read_json_file(cand, None)
        if isinstance(doc, list):
            decoys.update(str(x).strip() for x in doc if str(x).strip())
        elif isinstance(doc, dict):
            for key in ("decoy_tools", "quarantined", "tools"):
                if isinstance(doc.get(key), list):
                    decoys.update(str(x).strip() for x in doc[key] if str(x).strip())
    return sorted(decoys)


def build_platform_summary(
    *,
    force: bool = False,
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
    hypr_runner: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    systemctl_runner: Optional[Callable[[str], str]] = None,
) -> Dict[str, Any]:
    """Real-time fleet & local stack snapshot with 1.5s concurrent probes and non-blocking SWR cache."""
    h = _home_dir(home)
    cache_key = f"platform_summary:{h}"
    can_cache = probe_fn is None and hypr_runner is None and systemctl_runner is None
    if force and can_cache:
        _clear_all_host_cooldowns()
    if not force and can_cache:
        state, cached = _cache_get_swr(cache_key)
        if state == "fresh" and isinstance(cached, dict):
            cached["cached"] = True
            cached["stale"] = False
            return cached
        if state == "stale" and isinstance(cached, dict):
            _schedule_swr_refresh(cache_key, lambda: build_platform_summary(force=True, home=h))
            cached["cached"] = True
            cached["stale"] = True
            return cached

    spark = _spark_host(home=h) or "127.0.0.1"

    def _p_awsh() -> Dict[str, Any]:
        ok, url, data, err = _probe_first_healthy(_candidate_service_urls(8362, home=h), "/health", probe_fn=probe_fn)
        data = _scrub_secrets(data)
        spool = data.get("spool") if isinstance(data.get("spool"), dict) else {}
        sc = data.get("swarm_capacity") if isinstance(data.get("swarm_capacity"), dict) else {}
        return {
            "ok": ok,
            "status_label": "Online" if ok else "Offline",
            "url": url,
            "sessions": int(data.get("sessions") or 0),
            "active_sessions": int(sc.get("active_sessions") or data.get("sessions") or 0),
            "harnesses_installed": list(data.get("harnesses_installed") or []),
            "spool_published": int(spool.get("published") or 0),
            "error": err,
        }

    def _p_mcp() -> Dict[str, Any]:
        ok, url, data, err = _probe_first_healthy(_candidate_service_urls(8182, home=h), "/health", probe_fn=probe_fn)
        data = _scrub_secrets(data)
        bks = data.get("backends") if isinstance(data.get("backends"), dict) else {}
        decoys = load_decoy_tools(home=h)
        st = str(data.get("status") or ("healthy" if ok else "offline"))
        return {
            "ok": ok,
            "status_label": "Healthy" if ok else "Local Catalog Fallback",
            "url": url,
            "status": st,
            "modules_count": int(data.get("modules_count") or MCP_TOTAL_MODULES),
            "tools_count": int(data.get("tools_count") or MCP_TOTAL_TOOLS),
            "backends_checked": int(bks.get("checked") or 0),
            "unreachable_count": len(bks.get("unreachable") or []) if isinstance(bks.get("unreachable"), list) else 0,
            "routed_mode": True,
            "top_cap": MAX_SCHEMA_CAP,
            "decoy_quarantined_count": len(decoys),
            "tool_reach_score": DEFAULT_TOOL_REACH_SCORE,
            "error": err,
        }

    def _p_rtx5090() -> Dict[str, Any]:
        ok, url, data, err = _probe_first_healthy(_candidate_service_urls(8126, home=h), "/health", probe_fn=probe_fn)
        data = _scrub_secrets(data)
        gpu = data.get("gpu") if isinstance(data.get("gpu"), dict) else {}
        return {
            "ok": ok,
            "status_label": "Online" if ok else "Offline",
            "url": url,
            "model": str(data.get("gguf") or data.get("model") or "AitherZeal-35B"),
            "active_slots": int(data.get("active_slots") or 0),
            "gpu_name": str(gpu.get("gpu_name") or "NVIDIA RTX 5090"),
            "vram_used_mib": float(gpu.get("vram_used_mib") or 0.0),
            "vram_total_mib": float(gpu.get("vram_total_mib") or 32768.0),
            "error": err,
        }

    def _p_spark_35b() -> Dict[str, Any]:
        ok, url, data, err = _probe_first_healthy([f"http://{spark}:8124"], "/health", probe_fn=probe_fn)
        data = _scrub_secrets(data)
        gpu = data.get("gpu") if isinstance(data.get("gpu"), dict) else {}
        return {
            "ok": ok,
            "status_label": "Online" if ok else "Offline",
            "url": url,
            "model": str(data.get("gguf") or data.get("model") or "AitherZeal-35B-Engineer-v1-Mixed"),
            "active_slots": int(data.get("active_slots") or 0),
            "gpu_name": str(gpu.get("gpu_name") or "NVIDIA GB10 (DGX Spark)"),
            "error": err,
        }

    def _p_spark_284b() -> Dict[str, Any]:
        ok, url, data, err = _probe_first_healthy([f"http://{spark}:8131"], "/health", probe_fn=probe_fn)
        data = _scrub_secrets(data)
        comp = data.get("compute") if isinstance(data.get("compute"), dict) else {}
        return {
            "ok": ok,
            "status_label": "Online" if ok else "Offline",
            "url": url,
            "model": str(data.get("gguf") or data.get("model") or "AitherApex-284B / Bonsai-27B"),
            "active_slots": int(data.get("active_slots") or 0),
            "gpu_name": str(comp.get("gpu_name") or "NVIDIA GB10 (DGX Spark)"),
            "error": err,
        }

    def _p_onyx_local() -> Dict[str, Any]:
        ok, url, data, err = _probe_first_healthy(["http://127.0.0.1:10000", "http://127.0.0.1:10001"], "/health", probe_fn=probe_fn)
        data = _scrub_secrets(data)
        return {
            "ok": ok,
            "status_label": "Online" if ok else "Offline",
            "url": url,
            "model": str(data.get("gguf") or data.get("model") or "AitherZeal-35B-Local"),
            "active_slots": int(data.get("active_slots") or 0),
            "gpu_name": str(data.get("gpu_name") or "RTX 5070 Laptop (Onyx Zero)"),
            "error": err,
        }

    def _p_microsec() -> Dict[str, Any]:
        ok, url, data, err = _probe_first_healthy(_candidate_service_urls(8240, home=h), "/health", probe_fn=probe_fn)
        data = _scrub_secrets(data)
        return {
            "ok": ok,
            "status_label": "Online" if ok else "Offline",
            "url": url,
            "service": str(data.get("service") or "AitherThreatFeed"),
            "advisory_count": int(data.get("advisory_count") or 0),
            "rulepack_engines": list(data.get("rulepack_engines") or ["AitherFirewall", "AitherGuard", "AitherSentinel", "Sigma", "YARA"]),
            "error": err,
        }

    def _p_lyra() -> Dict[str, Any]:
        ok, url, data, err = _probe_first_healthy(_candidate_service_urls(8270, home=h), "/health", probe_fn=probe_fn)
        data = _scrub_secrets(data)
        return {
            "ok": ok,
            "status_label": "Online" if ok else "Offline",
            "url": url,
            "service": str(data.get("service") or "Lyra"),
            "agent_available": bool(data.get("agent_available", ok)),
            "error": err,
        }

    # Concurrent probes + batched systemd + parallel local port probes so worst-case wall latency stays <= 1.5s
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        f_awsh = pool.submit(_p_awsh)
        f_mcp = pool.submit(_p_mcp)
        f_5090 = pool.submit(_p_rtx5090)
        f_sp35 = pool.submit(_p_spark_35b)
        f_sp284 = pool.submit(_p_spark_284b)
        f_onyx = pool.submit(_p_onyx_local)
        f_ms = pool.submit(_p_microsec)
        f_lyra = pool.submit(_p_lyra)
        f_units = pool.submit(
            _batch_check_systemd_units,
            [str(svc["unit"]) for svc in OCCUPYSAAS_SYSTEMD_UNITS],
            systemctl_runner=systemctl_runner,
            force=force,
        )
        port_futs = {
            svc["id"]: pool.submit(_tcp_open, "127.0.0.1", int(svc["port"]), 0.10)
            for svc in OCCUPYSAAS_SYSTEMD_UNITS
        }

        awsh_res = f_awsh.result()
        mcp_res = f_mcp.result()
        rtx_res = f_5090.result()
        sp35_res = f_sp35.result()
        sp284_res = f_sp284.result()
        onyx_res = f_onyx.result()
        ms_res = f_ms.result()
        lyra_res = f_lyra.result()
        unit_states = f_units.result()
        port_states = {sid: fut.result() for sid, fut in port_futs.items()}

    jobs = _collect_awrise_jobs(home=h)
    occ_units: List[Dict[str, Any]] = []
    for svc in OCCUPYSAAS_SYSTEMD_UNITS:
        st = unit_states.get(str(svc["unit"]), "unknown")
        p_open = bool(port_states.get(svc["id"], False))
        active = st == "active"
        occ_units.append({
            "id": svc["id"],
            "unit": svc["unit"],
            "label": svc["label"],
            "active": active,
            "state": st,
            "status_label": "Running" if active else ("Listening" if p_open else "Stopped"),
            "port": int(svc["port"]),
            "port_open": p_open,
        })

    core_probes = (awsh_res, mcp_res, rtx_res, sp35_res, sp284_res, onyx_res, ms_res, lyra_res)
    online_count = sum(1 for item in core_probes if item.get("ok"))
    total_count = len(core_probes)
    if online_count == total_count:
        health_mode, health_label = "healthy", f"All {total_count} Core Services Online"
    elif online_count > 0:
        health_mode, health_label = "partial", f"{online_count}/{total_count} Services Online"
    else:
        health_mode, health_label = "local_fallback", "Local-First Mode (Mesh Offline)"

    windows = collect_hyprland_windows(hypr_runner=hypr_runner, force=force)
    persona_total = sum(len(a) for _, a in CANONICAL_FORGE_DIVISIONS)
    conn_mcps = _load_connected_mcps(home=h)
    conn_agents = _load_connected_agents(home=h)
    summary = {
        "ok": True,
        "ts": round(time.time(), 2),
        "cached": False,
        "stale": False,
        "status_label": health_label,
        "host": socket.gethostname(),
        "health_summary": {
            "mode": health_mode,
            "online_count": online_count,
            "total_count": total_count,
            "status_label": health_label,
        },
        "awsh": awsh_res,
        "mcp_gateway": mcp_res,
        "silicon": {
            "rtx5090": rtx_res,
            "dgx_spark_35b": sp35_res,
            "dgx_spark_284b": sp284_res,
            "onyx_zero_local": onyx_res,
        },
        "microsec": ms_res,
        "lyra_brain": lyra_res,
        "awrise": {
            "ok": True,
            "count": len(jobs),
            "enabled_count": sum(1 for j in jobs if j.get("enabled")),
            "jobs": jobs,
        },
        "occupysaas_units": occ_units,
        "windows": windows,
        "connected": {
            "mcps_count": len(conn_mcps),
            "agents_count": len(conn_agents),
            "mcps": [{"id": m["id"], "name": m["name"], "transport": m["transport"], "status": m.get("status", "connected")} for m in conn_mcps],
            "agents": [{"id": a["id"], "name": a["name"], "protocol": a["protocol"], "status": a.get("status", "connected")} for a in conn_agents],
        },
        "catalog_counts": {
            "mcp_modules": MCP_TOTAL_MODULES,
            "mcp_tools": MCP_TOTAL_TOOLS,
            "packs": len(CANONICAL_AWPACKS),
            "skills": len(CANONICAL_AWSKILLS),
            "bricks": len(CANONICAL_BRICKS),
            "personas": persona_total,
            "divisions": len(CANONICAL_FORGE_DIVISIONS),
        },
    }
    if can_cache:
        _cache_set(cache_key, summary)
    return summary


# ── Deliverable 4: 6-Layer Routed MCP Discovery, Call & Decision Cards ──────


def classify_mcp_tool_access(tool_name: str) -> str:
    """Classify tool as 'read' (auto-executes <=4 hops) or 'write' (Decision-Card gated)."""
    t = str(tool_name or "").strip().lower()
    if t in _READ_EXACT_TOOLS:
        return "read"
    if any(p.search(t) for p in _WRITE_PATTERNS):
        return "write"
    if any(p.search(t) for p in _READ_PATTERNS):
        return "read"
    # Fail-closed: unknown verbs default to write-gated
    return "write"


def _namespace_of_tool(tool_name: str, module: str = "") -> str:
    if module:
        return str(module).strip().lower()
    t = str(tool_name or "").strip().lower()
    if "." in t:
        return t.split(".", 1)[0]
    if "_" in t:
        parts = t.split("_")
        # Handle two-word module prefixes like platform_brain, deep_research, math_swarm, world_model
        if len(parts) >= 3 and f"{parts[0]}_{parts[1]}" in NAMESPACE_PRIMARY_OWNER:
            return f"{parts[0]}_{parts[1]}"
        return parts[0]
    return t


def owner_agent_for_tool(tool_name: str, module: str = "") -> str:
    ns = _namespace_of_tool(tool_name, module)
    return NAMESPACE_PRIMARY_OWNER.get(ns, "aither")


def _tool_allowed_in_envelope(tool_name: str, module: str, envelope: Dict[str, Any]) -> bool:
    t = str(tool_name or "").strip().lower()
    m = str(module or "").strip().lower()
    if t in META_TOOLS:
        return True
    for pat in envelope.get("allowed_namespaces") or []:
        p = str(pat).strip().lower()
        if p.endswith(".*"):
            ns = p[:-2]
            if m == ns or t.startswith(f"{ns}.") or t.startswith(f"{ns}_"):
                return True
        elif p.endswith("*"):
            pref = p[:-1]
            if t.startswith(pref) or m.startswith(pref.rstrip("_.")):
                return True
        elif t == p or m == p:
            return True
    return False


def _validate_and_repair_arguments(
    arguments: Any,
    schema: Dict[str, Any],
) -> Tuple[bool, Dict[str, Any], bool, str, List[str]]:
    """Local JSON-Schema pre-validation + 1 automatic self-repair retry (:tool-reach)."""
    if arguments is None:
        args: Dict[str, Any] = {}
    elif isinstance(arguments, dict):
        args = copy.deepcopy(arguments)
    else:
        return False, {}, False, "arguments must be a JSON object", ["arguments_not_object"]

    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    required = [str(r) for r in (schema.get("required") or [])]
    allow_extra = schema.get("additionalProperties", True) is not False

    def _check(candidate: Dict[str, Any]) -> List[str]:
        errs: List[str] = []
        for req_k in required:
            val = candidate.get(req_k)
            if req_k not in candidate or val is None or (isinstance(val, str) and not val.strip()):
                errs.append(f"missing_required:{req_k}")
        if not allow_extra and props:
            for k in list(candidate.keys()):
                if k not in props:
                    errs.append(f"unexpected_property:{k}")
        for k, val in candidate.items():
            pspec = props.get(k)
            if not isinstance(pspec, dict) or val is None:
                continue
            ptype = pspec.get("type")
            if ptype == "integer" and (isinstance(val, bool) or not isinstance(val, int)):
                errs.append(f"type_mismatch:{k}:integer")
            elif ptype == "number" and (isinstance(val, bool) or not isinstance(val, (int, float))):
                errs.append(f"type_mismatch:{k}:number")
            elif ptype == "boolean" and not isinstance(val, bool):
                errs.append(f"type_mismatch:{k}:boolean")
            elif ptype == "string" and not isinstance(val, str):
                errs.append(f"type_mismatch:{k}:string")
            elif ptype == "array" and not isinstance(val, list):
                errs.append(f"type_mismatch:{k}:array")
            elif ptype == "object" and not isinstance(val, dict):
                errs.append(f"type_mismatch:{k}:object")
        return errs

    first_errors = _check(args)
    if not first_errors:
        return True, args, False, "schema_valid", []

    # 1 automatic self-repair retry (:tool-reach)
    repaired_args = copy.deepcopy(args)
    repair_notes: List[str] = []

    # Drop unexpected properties if additionalProperties is False
    if not allow_extra and props:
        for k in list(repaired_args.keys()):
            if k not in props:
                repaired_args.pop(k, None)
                repair_notes.append(f"dropped_extra:{k}")

    # Fill schema defaults for missing required keys if schema declares a default
    for req_k in required:
        if req_k not in repaired_args or repaired_args[req_k] is None:
            pspec = props.get(req_k) if isinstance(props.get(req_k), dict) else {}
            if "default" in pspec:
                repaired_args[req_k] = copy.deepcopy(pspec["default"])
                repair_notes.append(f"defaulted:{req_k}")

    # Safe type coercions (e.g. "10" -> 10, "true" -> True, 42 -> "42")
    for k, val in list(repaired_args.items()):
        pspec = props.get(k)
        if not isinstance(pspec, dict) or val is None:
            continue
        ptype = pspec.get("type")
        if ptype == "integer" and not isinstance(val, bool):
            if isinstance(val, str) and re.fullmatch(r"-?\d+", val.strip()):
                repaired_args[k] = int(val.strip())
                repair_notes.append(f"coerced_int:{k}")
            elif isinstance(val, float) and val.is_integer():
                repaired_args[k] = int(val)
                repair_notes.append(f"coerced_int:{k}")
        elif ptype == "number" and not isinstance(val, bool) and isinstance(val, str):
            try:
                repaired_args[k] = float(val.strip())
                repair_notes.append(f"coerced_num:{k}")
            except ValueError:
                pass
        elif ptype == "boolean" and isinstance(val, str):
            low = val.strip().lower()
            if low in ("true", "1", "yes"):
                repaired_args[k] = True
                repair_notes.append(f"coerced_bool:{k}")
            elif low in ("false", "0", "no"):
                repaired_args[k] = False
                repair_notes.append(f"coerced_bool:{k}")
        elif ptype == "string" and isinstance(val, (int, float, bool)):
            repaired_args[k] = str(val)
            repair_notes.append(f"coerced_str:{k}")

    second_errors = _check(repaired_args)
    if not second_errors:
        return True, repaired_args, True, f"self_repaired({','.join(repair_notes)})", []
    return False, repaired_args, bool(repair_notes), f"validation_failed({','.join(second_errors)})", second_errors


def _decision_cards_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".config" / "awnix" / "mcp-decision-cards.json"


def _awtoll_log_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".config" / "awnix" / "awtoll-bridge.jsonl"


def _payload_digest(tool: str, arguments: Dict[str, Any]) -> str:
    canon = json.dumps({"tool": tool, "arguments": arguments}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _log_awtoll(
    *,
    tool: str,
    agent: str,
    access: str,
    latency_ms: int,
    ok: bool,
    est_tokens: int,
    repaired: bool,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    rec = {
        "ts": round(time.time(), 2),
        "tool": tool,
        "agent": agent,
        "access": access,
        "latency_ms": int(latency_ms),
        "ok": bool(ok),
        "est_tokens": int(est_tokens),
        "repaired": bool(repaired),
    }
    try:
        p = _awtoll_log_path(home=home)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
    except OSError:
        pass
    return rec


def _load_decision_cards(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    raw = _read_json_file(_decision_cards_path(home=home), [])
    return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def _save_decision_cards(cards: List[Dict[str, Any]], home: Optional[Path] = None) -> None:
    _atomic_write_json(_decision_cards_path(home=home), cards[-200:])


def list_mcp_decision_cards(*, home: Optional[Path] = None) -> Dict[str, Any]:
    cards = _load_decision_cards(home=home)
    return {"ok": True, "count": len(cards), "cards": list(reversed(cards))}


def _gateway_find_tools(
    query: str,
    *,
    limit: int,
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Optional[List[Dict[str, Any]]]:
    if _is_test_offline() and probe_fn is None:
        return None
    tok = _read_bearer_token(home=home, env_keys=("AITHER_MCP_TOKEN", "AITHER_LOCAL_TOKEN"))
    hdrs = {"Authorization": f"Bearer {tok}"} if tok else {}
    rpc_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "aither_find_tools",
            "arguments": {"query": query or "status", "limit": limit},
        },
    }
    for base in _candidate_service_urls(8182):
        url = f"{base}/mcp"
        if probe_fn is not None:
            ok, _code, data, _err = probe_fn(url, PROBE_TIMEOUT_S)
        else:
            ok, _code, data, _err = _http_probe_json(url, method="POST", payload=rpc_payload, headers=hdrs, timeout=PROBE_TIMEOUT_S)
        if not ok or not isinstance(data, dict):
            continue
        res = data.get("result") if isinstance(data.get("result"), dict) else data
        tools = res.get("tools") if isinstance(res.get("tools"), list) else None
        if isinstance(tools, list) and tools:
            return tools
    return None


def search_mcp_tools(
    *,
    query: str = "",
    module: str = "",
    tier: str = "",
    agent: str = "",
    limit: int = DEFAULT_SCHEMA_LIMIT,
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Dict[str, Any]:
    """2-hop routed MCP tool discovery enforcing top 5-8 schema cap, agent envelopes & decoy quarantine."""
    h = _home_dir(home)
    eff_limit = max(1, min(MAX_SCHEMA_CAP, int(limit or DEFAULT_SCHEMA_LIMIT)))
    q_clean = " ".join(str(query or "").split()).strip()
    q_low = q_clean.lower()
    mod_f = str(module or "").strip().lower()
    tier_f = str(tier or "").strip().lower()
    agent_f = str(agent or "").strip().lower()

    decoys = set(load_decoy_tools(home=h))
    envelope = copy.deepcopy(AGENT_CAPABILITY_ENVELOPES.get(agent_f)) if agent_f in AGENT_CAPABILITY_ENVELOPES else None

    # Try live gateway routed discovery first; fall back cleanly to canonical catalog
    source = "catalog_fallback"
    pool_tools: List[Dict[str, Any]] = []
    live_tools = _gateway_find_tools(q_clean or mod_f, limit=eff_limit, home=h, probe_fn=probe_fn)
    if live_tools:
        source = "gateway_live"
        for item in live_tools:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            tname = str(item["name"]).strip()
            tmod = str(item.get("module") or _namespace_of_tool(tname))
            pool_tools.append({
                "name": tname,
                "module": tmod,
                "description": str(item.get("description") or "")[:240],
                "tier": str(item.get("tier") or "aitheros"),
                "input_schema": item.get("inputSchema") or item.get("input_schema") or {"type": "object", "properties": {}, "required": []},
            })

    if not pool_tools:
        for item in CANONICAL_MCP_TOOLS:
            pool_tools.append(copy.deepcopy(item))

    # Merge registered BYO MCPs from ~/.aither/connected_mcps.json into 2-hop routed search
    seen_names = {str(t.get("name") or "") for t in pool_tools}
    for cm in _load_connected_mcps(home=h):
        mod_slug = re.sub(r"[^a-z0-9_]+", "_", str(cm.get("name") or "byo").lower()).strip("_") or "byo"
        for ct in cm.get("tools") or []:
            if not isinstance(ct, dict) or not ct.get("name"):
                continue
            tname = str(ct["name"]).strip()
            if tname in seen_names:
                continue
            seen_names.add(tname)
            pool_tools.append({
                "name": tname,
                "module": mod_slug,
                "description": str(ct.get("description") or f"Connected BYO MCP tool ({cm.get('name')})")[:240],
                "tier": "aitheros",
                "input_schema": ct.get("input_schema") if isinstance(ct.get("input_schema"), dict) else {"type": "object", "properties": {}, "required": []},
            })

    # Strip quarantined decoy tools unconditionally
    pool_tools = [t for t in pool_tools if str(t.get("name") or "").strip() not in decoys]

    # Check if module or query explicitly targets an out-of-domain namespace for the requested agent
    delegate_to: Optional[str] = None
    delegation_reason: Optional[str] = None
    if envelope is not None:
        probe_ns = mod_f
        if not probe_ns and q_low:
            for ns in NAMESPACE_PRIMARY_OWNER:
                if ns in q_low:
                    probe_ns = ns
                    break
        if probe_ns and not _tool_allowed_in_envelope(f"{probe_ns}_status", probe_ns, envelope):
            owner = NAMESPACE_PRIMARY_OWNER.get(probe_ns, "aither")
            if owner != agent_f:
                delegate_to = owner
                delegation_reason = f"Namespace '{probe_ns}' is owned by '{owner}' (outside '{agent_f}' capability envelope); delegate via A2A."

    # Filter & rank candidate tools
    ranked: List[Tuple[int, Dict[str, Any]]] = []
    for item in pool_tools:
        tname = str(item["name"])
        tmod = str(item.get("module") or _namespace_of_tool(tname)).lower()
        ttier = str(item.get("tier") or "aitheros").lower()
        tdesc = str(item.get("description") or "")

        if envelope is not None and not _tool_allowed_in_envelope(tname, tmod, envelope):
            continue
        if mod_f and tmod != mod_f and mod_f not in tmod:
            continue
        if tier_f in CANONICAL_TIERS and ttier != tier_f:
            continue

        score = 1
        if q_low:
            hay = f"{tname} {tmod} {tdesc}".lower()
            tokens = [tok for tok in re.split(r"[\s._-]+", q_low) if tok]
            if q_low == tname.lower():
                score = 100
            elif q_low in tname.lower():
                score = 60
            elif all(tok in hay for tok in tokens):
                score = 40
            elif any(tok in hay for tok in tokens):
                score = 15
            else:
                continue
        ranked.append((score, item))

    ranked.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    capped = [item for _, item in ranked[:eff_limit]]

    out_tools: List[Dict[str, Any]] = []
    for item in capped:
        tname = str(item["name"])
        tmod = str(item.get("module") or _namespace_of_tool(tname))
        access = classify_mcp_tool_access(tname)
        out_tools.append({
            "name": tname,
            "module": tmod,
            "description": str(item.get("description") or ""),
            "tier": str(item.get("tier") or "aitheros"),
            "access": access,
            "requires_approval": access == "write",
            "owner_agent": owner_agent_for_tool(tname, tmod),
            "input_schema": item.get("input_schema") or {"type": "object", "properties": {}, "required": []},
        })

    # If agent envelope filtered everything out, detect best A2A owner from unfiltered matches
    if envelope is not None and not out_tools and delegate_to is None and (q_low or mod_f):
        for item in pool_tools:
            hay = f"{item['name']} {item.get('module','')} {item.get('description','')}".lower()
            if (mod_f and mod_f in str(item.get("module", "")).lower()) or (q_low and any(tok in hay for tok in q_low.split() if len(tok) >= 3)):
                owner = owner_agent_for_tool(item["name"], str(item.get("module") or ""))
                if owner != agent_f:
                    delegate_to = owner
                    delegation_reason = f"Requested tool '{item['name']}' belongs to '{owner}' (outside '{agent_f}' envelope); delegate via A2A."
                    break

    modules_out = [
        {"module": m, "file": f, "tool_count": cnt}
        for m, f, cnt in CANONICAL_MCP_TOP_MODULES
    ]
    return {
        "ok": True,
        "source": source,
        "routed_mode": True,
        "meta_tools": list(META_TOOLS),
        "query": q_clean,
        "module": mod_f,
        "tier": tier_f,
        "agent": agent_f,
        "limit": eff_limit,
        "max_schema_cap": MAX_SCHEMA_CAP,
        "total_modules": MCP_TOTAL_MODULES,
        "total_tools": MCP_TOTAL_TOOLS,
        "matched_count": len(out_tools),
        "envelope": envelope,
        "delegate_to": delegate_to,
        "delegation_reason": delegation_reason,
        "tools": out_tools,
        "modules": modules_out,
        "hygiene": {
            "decoy_quarantined_count": len(decoys),
            "decoy_tools": sorted(decoys),
            "tool_reach_score": DEFAULT_TOOL_REACH_SCORE,
        },
    }


def _find_tool_schema(tool_name: str) -> Dict[str, Any]:
    for item in CANONICAL_MCP_TOOLS:
        if item["name"] == tool_name:
            return item.get("input_schema") or {"type": "object", "properties": {}, "required": []}
    return {"type": "object", "properties": {}, "required": []}


def _execute_gateway_mcp_call(
    tool: str,
    arguments: Dict[str, Any],
    *,
    home: Optional[Path] = None,
    gateway_caller: Optional[Callable[[str, Dict[str, Any]], Tuple[bool, Dict[str, Any], Optional[str]]]] = None,
) -> Tuple[bool, Dict[str, Any], Optional[str]]:
    if gateway_caller is not None:
        return gateway_caller(tool, arguments)

    # Built-in read meta-tools execute directly even offline
    if tool == "aither_status":
        return True, {"ok": True, "routed_mode": True, "modules": MCP_TOTAL_MODULES, "tools": MCP_TOTAL_TOOLS, "top_cap": MAX_SCHEMA_CAP}, None
    if tool == "aither_find_tools":
        found = search_mcp_tools(
            query=str(arguments.get("query") or ""),
            module=str(arguments.get("module") or ""),
            agent=str(arguments.get("agent") or ""),
            limit=int(arguments.get("limit") or DEFAULT_SCHEMA_LIMIT),
            home=home,
        )
        return True, found, None

    if _is_test_offline():
        return True, {
            "ok": True,
            "source": "offline_local_simulation",
            "tool": tool,
            "arguments": arguments,
            "items": [],
        }, None

    tok = _read_bearer_token(home=home, env_keys=("AITHER_MCP_TOKEN", "AITHER_LOCAL_TOKEN"))
    hdrs = {"Authorization": f"Bearer {tok}"} if tok else {}
    rpc_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "aither_call",
            "arguments": {"tool": tool, "arguments": arguments},
        },
    }
    last_err = "mcp_gateway_unreachable"
    for base in _candidate_service_urls(8182):
        ok, code, data, err = _http_probe_json(f"{base}/mcp", method="POST", payload=rpc_payload, headers=hdrs, timeout=PROBE_TIMEOUT_S)
        if ok:
            res = data.get("result") if isinstance(data.get("result"), dict) else data
            return True, _scrub_secrets(res), None
        last_err = err or f"HTTP {code}"
    return False, {}, last_err


def invoke_mcp_tool(
    tool: str,
    arguments: Optional[Dict[str, Any]] = None,
    *,
    agent: str = "",
    confirm: bool = False,
    approved: bool = False,
    decision_card_id: str = "",
    hop: int = 1,
    home: Optional[Path] = None,
    gateway_caller: Optional[Callable[[str, Dict[str, Any]], Tuple[bool, Dict[str, Any], Optional[str]]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Safe routed MCP call enforcing 6-layer architecture (envelope, 3-LoRA, Decision Cards, Ignis, awtoll)."""
    t0 = time.perf_counter()
    h = _home_dir(home)
    tool_name = str(tool or "").strip()
    agent_f = str(agent or "").strip().lower()

    if not tool_name or not _SAFE_TOOL_RE.fullmatch(tool_name):
        return 400, {
            "ok": False,
            "status": "validation_failed",
            "tool": tool_name,
            "access": "write",
            "owner_agent": "aither",
            "delegate_to": None,
            "decision_card_id": None,
            "decision_card": None,
            "repaired": False,
            "lora_trace": [],
            "result": None,
            "awtoll": None,
            "error": "invalid_tool_name",
        }

    # Layer 5: Decoy quarantine check
    decoys = set(load_decoy_tools(home=h))
    if tool_name in decoys:
        return 403, {
            "ok": False,
            "status": "failed",
            "tool": tool_name,
            "access": "write",
            "owner_agent": "athena",
            "delegate_to": None,
            "decision_card_id": None,
            "decision_card": None,
            "repaired": False,
            "lora_trace": [
                {"step": 1, "adapter": ":intent-slot-router", "status": "blocked", "detail": "Tool is quarantined in decoy_tools"},
            ],
            "result": None,
            "awtoll": None,
            "error": "quarantined_decoy_tool",
        }

    mod = _namespace_of_tool(tool_name)
    owner = owner_agent_for_tool(tool_name, mod)
    access = classify_mcp_tool_access(tool_name)

    # Layer 2: Per-agent capability envelope enforcement + A2A delegation
    if agent_f in AGENT_CAPABILITY_ENVELOPES:
        env = AGENT_CAPABILITY_ENVELOPES[agent_f]
        if not _tool_allowed_in_envelope(tool_name, mod, env):
            reason = f"Tool '{tool_name}' ({mod}.*) is owned by '{owner}' and outside '{agent_f}' capability envelope; delegate via A2A."
            return 403, {
                "ok": False,
                "status": "delegate_required",
                "tool": tool_name,
                "access": access,
                "owner_agent": owner,
                "delegate_to": owner,
                "decision_card_id": None,
                "decision_card": None,
                "repaired": False,
                "lora_trace": [
                    {"step": 1, "adapter": ":intent-slot-router", "status": "delegate", "detail": reason},
                ],
                "result": None,
                "awtoll": None,
                "error": reason,
            }

    # Layer 4: Bounded read-hop limit (<=4 hops per turn)
    if access == "read" and int(hop or 1) > MAX_READ_HOPS:
        return 429, {
            "ok": False,
            "status": "failed",
            "tool": tool_name,
            "access": access,
            "owner_agent": owner,
            "delegate_to": None,
            "decision_card_id": None,
            "decision_card": None,
            "repaired": False,
            "lora_trace": [
                {"step": 1, "adapter": ":intent-slot-router", "status": "blocked", "detail": f"Read hop {hop} exceeds max {MAX_READ_HOPS}"},
            ],
            "result": None,
            "awtoll": None,
            "error": "read_hop_limit_exceeded",
        }

    # Step 1 (:intent-slot-router)
    lora_trace: List[Dict[str, Any]] = [
        {
            "step": 1,
            "adapter": ":intent-slot-router",
            "status": "ok",
            "detail": f"owner={owner}, module={mod}, access={access}",
        }
    ]

    # Step 2 (:tool-reach) local JSON-Schema pre-validation + 1 automatic self-repair retry
    schema = _find_tool_schema(tool_name)
    valid, clean_args, repaired, reach_detail, val_errors = _validate_and_repair_arguments(
        arguments if arguments is not None else {},
        schema,
    )
    lora_trace.append({
        "step": 2,
        "adapter": ":tool-reach",
        "status": "ok" if valid else "failed",
        "repaired": repaired,
        "detail": reach_detail,
    })
    if not valid:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        toll = _log_awtoll(
            tool=tool_name, agent=agent_f or owner, access=access,
            latency_ms=latency_ms, ok=False, est_tokens=90, repaired=repaired, home=h,
        )
        return 400, {
            "ok": False,
            "status": "validation_failed",
            "tool": tool_name,
            "access": access,
            "owner_agent": owner,
            "delegate_to": None,
            "decision_card_id": None,
            "decision_card": None,
            "repaired": repaired,
            "lora_trace": lora_trace,
            "result": {"errors": val_errors},
            "awtoll": toll,
            "error": f"schema_validation_failed: {', '.join(val_errors)}",
        }

    # Layer 4: Write-Gated Decision Card staging & exact-payload replay
    is_approved = bool(approved or confirm)
    card_id = str(decision_card_id or "").strip()
    digest = _payload_digest(tool_name, clean_args)

    if access == "write":
        cards = _load_decision_cards(home=h)
        if not (is_approved and card_id):
            new_card_id = f"dc_{uuid.uuid4().hex[:12]}"
            card = {
                "id": new_card_id,
                "tool": tool_name,
                "module": mod,
                "arguments": clean_args,
                "payload_sha256": digest,
                "agent": agent_f or owner,
                "owner_agent": owner,
                "status": "pending_approval",
                "dry_run": True,
                "created_at": round(time.time(), 2),
            }
            cards.append(card)
            _save_decision_cards(cards, home=h)
            lora_trace.append({
                "step": 3,
                "adapter": ":ignis",
                "status": "pending_approval",
                "detail": f"Staged Decision Card {new_card_id}; awaiting owner approval before write replay.",
            })
            latency_ms = int((time.perf_counter() - t0) * 1000)
            toll = _log_awtoll(
                tool=tool_name, agent=agent_f or owner, access=access,
                latency_ms=latency_ms, ok=False, est_tokens=140, repaired=repaired, home=h,
            )
            return 202, {
                "ok": False,
                "status": "pending_approval",
                "tool": tool_name,
                "access": access,
                "owner_agent": owner,
                "delegate_to": None,
                "decision_card_id": new_card_id,
                "decision_card": card,
                "dry_run": True,
                "repaired": repaired,
                "lora_trace": lora_trace,
                "result": None,
                "awtoll": toll,
                "error": None,
            }

        # Verify card exists, is pending/approved, and matches exact validated payload digest
        matched_card = next((c for c in cards if c.get("id") == card_id), None)
        if matched_card is None:
            return 404, {
                "ok": False,
                "status": "failed",
                "tool": tool_name,
                "access": access,
                "owner_agent": owner,
                "delegate_to": None,
                "decision_card_id": card_id,
                "decision_card": None,
                "repaired": repaired,
                "lora_trace": lora_trace,
                "result": None,
                "awtoll": None,
                "error": "decision_card_not_found",
            }
        if matched_card.get("status") == "rejected":
            return 409, {
                "ok": False,
                "status": "failed",
                "tool": tool_name,
                "access": access,
                "owner_agent": owner,
                "delegate_to": None,
                "decision_card_id": card_id,
                "decision_card": matched_card,
                "repaired": repaired,
                "lora_trace": lora_trace,
                "result": None,
                "awtoll": None,
                "error": "decision_card_rejected",
            }
        if matched_card.get("payload_sha256") != digest or matched_card.get("tool") != tool_name:
            return 409, {
                "ok": False,
                "status": "failed",
                "tool": tool_name,
                "access": access,
                "owner_agent": owner,
                "delegate_to": None,
                "decision_card_id": card_id,
                "decision_card": matched_card,
                "repaired": repaired,
                "lora_trace": lora_trace,
                "result": None,
                "awtoll": None,
                "error": "decision_card_payload_mismatch",
            }

    # Execute tool call
    exec_ok, exec_res, exec_err = _execute_gateway_mcp_call(
        tool_name,
        clean_args,
        home=h,
        gateway_caller=gateway_caller,
    )

    # Step 3 (:ignis) post-condition verification — NEVER report ok:true on upstream ok:false or pending_approval
    upstream_failed = (
        not exec_ok
        or (isinstance(exec_res, dict) and exec_res.get("ok") is False)
        or (isinstance(exec_res, dict) and str(exec_res.get("status") or "").lower() == "pending_approval")
    )
    if upstream_failed:
        ignis_detail = str(exec_err or (exec_res.get("error") if isinstance(exec_res, dict) else "") or "upstream_post_condition_failed")
        lora_trace.append({
            "step": 3,
            "adapter": ":ignis",
            "status": "failed",
            "detail": ignis_detail,
        })
        latency_ms = int((time.perf_counter() - t0) * 1000)
        toll = _log_awtoll(
            tool=tool_name, agent=agent_f or owner, access=access,
            latency_ms=latency_ms, ok=False, est_tokens=160, repaired=repaired, home=h,
        )
        return 502, {
            "ok": False,
            "status": "failed",
            "tool": tool_name,
            "access": access,
            "owner_agent": owner,
            "delegate_to": None,
            "decision_card_id": card_id or None,
            "decision_card": None,
            "repaired": repaired,
            "lora_trace": lora_trace,
            "result": _scrub_secrets(exec_res),
            "awtoll": toll,
            "error": ignis_detail,
        }

    # Mark Decision Card executed when write call succeeded
    executed_card: Optional[Dict[str, Any]] = None
    if access == "write" and card_id:
        cards = _load_decision_cards(home=h)
        for c in cards:
            if c.get("id") == card_id:
                c["status"] = "executed"
                c["executed_at"] = round(time.time(), 2)
                executed_card = c
                break
        _save_decision_cards(cards, home=h)

    lora_trace.append({
        "step": 3,
        "adapter": ":ignis",
        "status": "verified",
        "detail": "Post-condition verified (upstream ok:true).",
    })
    latency_ms = int((time.perf_counter() - t0) * 1000)
    est_tokens = max(80, min(900, len(json.dumps(exec_res, default=str)) // 4 + 80))
    toll = _log_awtoll(
        tool=tool_name, agent=agent_f or owner, access=access,
        latency_ms=latency_ms, ok=True, est_tokens=est_tokens, repaired=repaired, home=h,
    )
    return 200, {
        "ok": True,
        "status": "executed",
        "tool": tool_name,
        "access": access,
        "owner_agent": owner,
        "delegate_to": None,
        "decision_card_id": card_id or None,
        "decision_card": executed_card,
        "repaired": repaired,
        "lora_trace": lora_trace,
        "result": _scrub_secrets(exec_res),
        "awtoll": toll,
        "error": None,
    }


def approve_mcp_decision_card(
    card_id: str,
    *,
    home: Optional[Path] = None,
    gateway_caller: Optional[Callable[[str, Dict[str, Any]], Tuple[bool, Dict[str, Any], Optional[str]]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Approve a staged Decision Card and replay the exact validated tool call."""
    cid = str(card_id or "").strip()
    h = _home_dir(home)
    cards = _load_decision_cards(home=h)
    card = next((c for c in cards if c.get("id") == cid), None)
    if card is None:
        return 404, {"ok": False, "status": "failed", "decision_card_id": cid, "error": "decision_card_not_found"}
    if card.get("status") == "rejected":
        return 409, {"ok": False, "status": "failed", "decision_card_id": cid, "error": "decision_card_rejected"}
    return invoke_mcp_tool(
        str(card["tool"]),
        dict(card.get("arguments") or {}),
        agent=str(card.get("agent") or ""),
        approved=True,
        decision_card_id=cid,
        home=h,
        gateway_caller=gateway_caller,
    )


def reject_mcp_decision_card(
    card_id: str,
    *,
    reason: str = "",
    home: Optional[Path] = None,
) -> Tuple[int, Dict[str, Any]]:
    cid = str(card_id or "").strip()
    h = _home_dir(home)
    cards = _load_decision_cards(home=h)
    card = next((c for c in cards if c.get("id") == cid), None)
    if card is None:
        return 404, {"ok": False, "status": "failed", "decision_card_id": cid, "error": "decision_card_not_found"}
    card["status"] = "rejected"
    card["rejected_at"] = round(time.time(), 2)
    if reason:
        card["reject_reason"] = str(reason)[:240]
    _save_decision_cards(cards, home=h)
    return 200, {"ok": True, "status": "rejected", "decision_card_id": cid, "decision_card": card}


# ── Deliverable 5: GET /api/packs-skills & POST /api/packs-skills/action ─────


def _tiers_for_pack(pack_id: str) -> List[str]:
    low = pack_id.lower()
    if low in ("gobbonet", "aither-mail-calendar", "persona"):
        return ["hearth", "aitheros"]
    if low.startswith("smb-") or low in ("salescompel", "signxline", "zeroauthy", "mode-business-desk", "discourse"):
        return ["uprizeos", "aitheros"]
    if low in ("math-swarm", "deep-research", "bead-space", "microsec_playbook", "awpatch", "traffic"):
        return ["fairies", "aitheros"]
    if low in ("iris-studio", "mode-iris-eusyra-studio", "ps5-bridge"):
        return ["hearth", "aitheros", "fairies"]
    return ["aitheros", "uprizeos", "fairies"]


def _tiers_for_brick(brick_id: str, layer: str) -> List[str]:
    low = brick_id.lower()
    if low in ("gawbbonet", "awdesk", "awmail", "awvoice", "awsprite"):
        return ["hearth", "aitheros"]
    if low in ("awiam", "awbac", "awdit", "awpermit", "awsettings", "awgov", "awtax"):
        return ["uprizeos", "aitheros", "fairies"]
    if low in ("awboot", "awswarm", "awbench", "aitherkvcache", "awpredict", "awgym", "awevolve", "awbonsai"):
        return ["fairies", "aitheros"]
    if layer in ("substrate", "reasoning"):
        return ["aitheros", "fairies"]
    return ["aitheros", "uprizeos", "fairies"]


def _tiers_for_persona(persona_id: str, division: str) -> List[str]:
    if persona_id in ("aither", "iris", "saga"):
        return ["hearth", "aitheros", "fairies"]
    if division in ("commerce", "civic") or persona_id in ("prospero", "themis", "hydra"):
        return ["uprizeos", "aitheros", "fairies"]
    return ["aitheros", "fairies"]


def _enabled_packs_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".config" / "awnix" / "enabled-packs.json"


def _load_enabled_packs(home: Optional[Path] = None) -> set[str]:
    h = _home_dir(home)
    enabled: set[str] = set()
    state = _read_json_file(_enabled_packs_path(home=h), None)
    if isinstance(state, dict):
        for k, v in state.items():
            if v:
                enabled.add(str(k))
    # Also detect installed pack folders in ~/.aitheros/packs or ~/.aither/packs
    for pdir in (h / ".aitheros" / "packs", h / ".aither" / "packs"):
        if pdir.is_dir():
            try:
                for ch in pdir.iterdir():
                    if ch.is_dir():
                        if not isinstance(state, dict) or state.get(ch.name) is not False:
                            enabled.add(ch.name)
            except OSError:
                pass
    return enabled


def _installed_skill_names(home: Optional[Path] = None) -> Dict[str, str]:
    h = _home_dir(home)
    found: Dict[str, str] = {}
    for sroot in (h / ".agents" / "skills", h / ".gemini" / "config" / "skills", h / "dev" / "AitherOS" / "awskills" / "skills"):
        if not sroot.is_dir():
            continue
        try:
            for item in sroot.iterdir():
                key = item.stem if item.is_file() else item.name
                found.setdefault(key, str(item))
        except OSError:
            continue
    return found


def build_packs_skills_catalog(
    *,
    kind: str = "all",
    tier: str = "",
    query: str = "",
    division: str = "",
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Expose all 37 awpack packs, 112 awskills, 102 aw* bricks, and 62 Forge personas across 11 divisions."""
    h = _home_dir(home)
    lbin = h / ".local" / "bin"
    kind_f = str(kind or "all").strip().lower()
    if kind_f not in ("all", "packs", "skills", "bricks", "personas"):
        kind_f = "all"
    tier_f = str(tier or "").strip().lower()
    q_f = str(query or "").strip().lower()
    div_f = str(division or "").strip().lower()

    enabled_packs = _load_enabled_packs(home=h)
    installed_skills = _installed_skill_names(home=h)

    packs: List[Dict[str, Any]] = []
    for pid, ver, lic, st, tcnt, summ in CANONICAL_AWPACKS:
        packs.append({
            "id": pid,
            "version": ver,
            "license": lic,
            "status": st,
            "tool_count": tcnt,
            "summary": summ,
            "tiers": _tiers_for_pack(pid),
            "enabled": pid in enabled_packs,
        })

    skills: List[Dict[str, Any]] = []
    for sid, desc in CANONICAL_AWSKILLS:
        spath = installed_skills.get(sid)
        stiers = ["hearth", "aitheros"] if sid in ("aither-start", "do-my-taxes", "i-have-adhd", "openaw", "awdesk") else (
            ["uprizeos", "aitheros"] if sid in ("salescompel", "zeroauthy", "fail-closed-authz", "decision-cards") else ["aitheros", "fairies"]
        )
        skills.append({
            "id": sid,
            "name": sid,
            "description": desc,
            "tiers": stiers,
            "installed": bool(spath),
            "path": spath,
        })

    # Single-pass PATH directory index instead of 102 sequential shutil.which() calls
    path_bins: Dict[str, str] = {}
    for pdir in (str(lbin), *(os.environ.get("PATH", "").split(os.pathsep))):
        if not pdir:
            continue
        try:
            with os.scandir(pdir) as it:
                for entry in it:
                    if entry.name not in path_bins and entry.is_file():
                        path_bins[entry.name] = entry.path
        except OSError:
            continue

    bricks: List[Dict[str, Any]] = []
    for bid, layer, st, summ in CANONICAL_BRICKS:
        bin_path = path_bins.get(bid)
        bricks.append({
            "id": bid,
            "name": bid,
            "layer": layer,
            "status": st,
            "summary": summ,
            "tiers": _tiers_for_brick(bid, layer),
            "installed": bool(bin_path),
            "bin_path": bin_path,
        })

    personas: List[Dict[str, Any]] = []
    divisions: List[Dict[str, Any]] = []
    for div_name, members in CANONICAL_FORGE_DIVISIONS:
        divisions.append({"id": div_name, "count": len(members), "agents": list(members)})
        for aid in members:
            env = AGENT_CAPABILITY_ENVELOPES.get(aid) or {}
            personas.append({
                "id": aid,
                "name": aid.replace("_", " ").replace("-", " ").title(),
                "division": div_name,
                "role": _PERSONA_ROLES.get(aid, div_name),
                "flagship_app": _PERSONA_FLAGSHIP_MAP.get(aid),
                "tiers": _tiers_for_persona(aid, div_name),
                "allowed_namespaces": list(env.get("allowed_namespaces") or []),
            })

    total_counts = {
        "packs": len(packs),
        "skills": len(skills),
        "bricks": len(bricks),
        "personas": len(personas),
        "divisions": len(divisions),
    }

    def _filter_list(items: List[Dict[str, Any]], fields: Sequence[str]) -> List[Dict[str, Any]]:
        out = items
        if tier_f in CANONICAL_TIERS:
            out = [it for it in out if tier_f in (it.get("tiers") or [])]
        if q_f:
            out = [it for it in out if any(q_f in str(it.get(f) or "").lower() for f in fields)]
        return out

    f_packs = _filter_list(packs, ("id", "summary", "license")) if kind_f in ("all", "packs") else []
    f_skills = _filter_list(skills, ("id", "name", "description")) if kind_f in ("all", "skills") else []
    f_bricks = _filter_list(bricks, ("id", "name", "layer", "summary")) if kind_f in ("all", "bricks") else []
    f_personas = _filter_list(personas, ("id", "name", "division", "role")) if kind_f in ("all", "personas") else []
    if div_f and f_personas:
        f_personas = [p for p in f_personas if p["division"] == div_f]

    connected_agents = _load_connected_agents(home=h)
    return {
        "ok": True,
        "kind": kind_f,
        "tier": tier_f,
        "query": q_f,
        "counts": total_counts,
        "packs": f_packs,
        "skills": f_skills,
        "bricks": f_bricks,
        "personas": f_personas,
        "divisions": divisions,
        "connected_agents": connected_agents,
    }


def run_packs_skills_action(
    kind: str,
    item_id: str,
    action: str,
    *,
    home: Optional[Path] = None,
    script_dir: Optional[Path] = None,
    spawner: Optional[Callable[[List[str]], Tuple[bool, Optional[int], Optional[str]]]] = None,
    cmd_runner: Optional[Callable[[List[str]], Tuple[int, str, str]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Execute safe allowlisted actions on packs, skills, bricks, or Forge personas."""
    k = str(kind or "").strip().lower()
    iid = str(item_id or "").strip()
    act = str(action or "").strip().lower()
    h = _home_dir(home)

    if k not in ("packs", "skills", "bricks", "personas"):
        return 400, {"ok": False, "kind": k, "id": iid, "action": act, "detail": None, "launched": False, "method": None, "error": "invalid_kind"}
    if not iid or not _SAFE_ID_RE.fullmatch(iid):
        return 400, {"ok": False, "kind": k, "id": iid, "action": act, "detail": None, "launched": False, "method": None, "error": "invalid_id"}
    if act not in ("enable", "disable", "info", "summon_persona"):
        return 400, {"ok": False, "kind": k, "id": iid, "action": act, "detail": None, "launched": False, "method": None, "error": "invalid_action"}

    cat = build_packs_skills_catalog(kind=k, home=h)
    items = cat.get(k) or []
    entry = next((it for it in items if str(it.get("id") or "").lower() == iid.lower()), None)
    if entry is None:
        return 404, {"ok": False, "kind": k, "id": iid, "action": act, "detail": None, "launched": False, "method": None, "error": f"not_found:{k}:{iid}"}

    if act == "info":
        return 200, {"ok": True, "kind": k, "id": entry["id"], "action": "info", "detail": entry, "launched": False, "method": "catalog-info", "error": None}

    if act in ("enable", "disable"):
        if k != "packs":
            return 400, {"ok": False, "kind": k, "id": entry["id"], "action": act, "detail": entry, "launched": False, "method": None, "error": "enable_disable_packs_only"}
        adk_bin = str(h / ".local" / "bin" / "adk") if (h / ".local" / "bin" / "adk").is_file() else (shutil.which("adk") or "")
        cli_out = ""
        cli_rc = 0
        if adk_bin or cmd_runner is not None:
            argv = [adk_bin or "adk", "pack", act, entry["id"]]
            if cmd_runner is not None:
                cli_rc, stdout, stderr = cmd_runner(argv)
                cli_out = (stdout or stderr or "").strip()[:300]
            elif not _is_test_offline():
                try:
                    proc = subprocess.run(argv, capture_output=True, text=True, timeout=6.0, check=False)
                    cli_rc = proc.returncode
                    cli_out = (proc.stdout or proc.stderr or "").strip()[:300]
                except Exception as exc:
                    cli_rc = 1
                    cli_out = str(exc)[:200]
        # Persist local enabled-packs.json toggle cleanly
        ep_path = _enabled_packs_path(home=h)
        state = _read_json_file(ep_path, {})
        if not isinstance(state, dict):
            state = {}
        state[entry["id"]] = (act == "enable")
        _atomic_write_json(ep_path, state)
        return 200, {
            "ok": True,
            "kind": "packs",
            "id": entry["id"],
            "action": act,
            "detail": {**entry, "enabled": act == "enable", "cli_rc": cli_rc, "cli_output": cli_out},
            "launched": False,
            "method": "adk-pack",
            "error": None,
        }

    # summon_persona
    if k != "personas":
        return 400, {"ok": False, "kind": k, "id": entry["id"], "action": act, "detail": entry, "launched": False, "method": None, "error": "summon_persona_requires_personas_kind"}

    flagship_id = entry.get("flagship_app")
    if flagship_id:
        code, lres = launch_catalog_app(
            str(flagship_id),
            tier="fairies",
            home=h,
            script_dir=script_dir,
            spawner=spawner,
            include_system_usr=False,
        )
        return code, {
            "ok": bool(lres.get("ok")),
            "kind": "personas",
            "id": entry["id"],
            "action": "summon_persona",
            "detail": {**entry, "launch": lres},
            "launched": bool(lres.get("launched")),
            "method": "flagship-app",
            "error": lres.get("error"),
        }

    # Non-flagship persona -> launch awsh/chat agent session cleanly
    spawn = spawner or _default_spawn
    lbin = h / ".local" / "bin"
    awsh_bin = str(lbin / "awsh") if (lbin / "awsh").is_file() else (shutil.which("awsh") or "awsh")
    term_bin = shutil.which("foot") or shutil.which("kitty") or shutil.which("xterm") or "foot"
    argv = [term_bin, f"--title=Persona: {entry['name']}", "-e", awsh_bin, "--agent", entry["id"]]
    ok, pid, err = spawn(argv)
    return (200 if ok else 500), {
        "ok": ok,
        "kind": "personas",
        "id": entry["id"],
        "action": "summon_persona",
        "detail": {**entry, "pid": pid},
        "launched": ok,
        "method": "awsh-session",
        "error": err,
    }


# ── Deliverable 6: Software Factory & Safe Dispatch ──────────────────────────

DISPATCH_ACTIONS = frozenset({
    "spawn_harness",
    "run_fusion_sovereign",
    "trigger_wake",
    "start_research",
    "query_brain",
    "summon_persona",
})
ALLOWED_HARNESSES = frozenset({"awsh", "awdk", "claude", "codex", "gemini", "aither", "aither-tui", "terminal"})


def _probe_single_worktree(p: Path, run_git: bool) -> Dict[str, Any]:
    branch = "main"
    head = ""
    dirty = 0
    if run_git:
        try:
            br = subprocess.run(["git", "-C", str(p), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=0.6, check=False)
            if br.returncode == 0 and br.stdout.strip():
                branch = br.stdout.strip()
            lg = subprocess.run(["git", "-C", str(p), "log", "-n", "1", "--format=%h %s"], capture_output=True, text=True, timeout=0.6, check=False)
            if lg.returncode == 0:
                head = lg.stdout.strip()[:90]
            st = subprocess.run(["git", "-C", str(p), "status", "--porcelain"], capture_output=True, text=True, timeout=0.6, check=False)
            if st.returncode == 0:
                dirty = len([ln for ln in st.stdout.splitlines() if ln.strip()])
        except Exception:
            pass
    return {"name": p.name, "path": str(p), "branch": branch, "dirty": dirty, "head": head}


def _collect_local_worktrees(home: Optional[Path] = None, limit: int = 12, *, force: bool = False) -> List[Dict[str, Any]]:
    h = _home_dir(home)
    cache_key = f"worktrees:{h}:{limit}"
    if not force:
        hit, cached = _cache_get(cache_key)
        if hit and isinstance(cached, list):
            return cached

    candidates: List[Path] = []
    seen: set[str] = set()
    for root in (h / "dev", h):
        if not root.is_dir():
            continue
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for p in entries:
            if len(candidates) >= limit:
                break
            if not p.is_dir() or p.name.startswith(".") or not (p / ".git").exists():
                continue
            rp = str(p.resolve())
            if rp in seen:
                continue
            seen.add(rp)
            candidates.append(p)

    run_git = not _is_test_offline() and bool(shutil.which("git"))
    if run_git and len(candidates) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(candidates))) as pool:
            out = list(pool.map(lambda p: _probe_single_worktree(p, True), candidates))
    else:
        out = [_probe_single_worktree(p, run_git) for p in candidates]
    _cache_set(cache_key, out)
    return out


def _collect_deep_research_reports(home: Optional[Path] = None, limit: int = 8) -> List[Dict[str, Any]]:
    h = _home_dir(home)
    reports: List[Dict[str, Any]] = []
    for d in (h / ".aitheros" / "deep_research", h / ".aither" / "deep_research"):
        if not d.is_dir():
            continue
        try:
            files = sorted(d.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            continue
        for f in files:
            if len(reports) >= limit:
                break
            if f.is_file() and f.suffix.lower() in (".md", ".json", ".html", ".pdf"):
                reports.append({
                    "id": f.stem,
                    "name": f.name,
                    "path": str(f),
                    "updated_at": round(f.stat().st_mtime, 1),
                })
    return reports


def _collect_harbor_jobs(home: Optional[Path] = None, limit: int = 8) -> List[Dict[str, Any]]:
    h = _home_dir(home)
    jobs: List[Dict[str, Any]] = []
    for d in (h / ".aither" / "harbor", h / ".aitheros" / "benchmarks", h / "dev" / "harbor-jobs"):
        if not d.is_dir():
            continue
        try:
            entries = sorted(d.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            continue
        for e in entries[:limit]:
            jobs.append({
                "id": e.stem,
                "name": e.name,
                "status": "recorded",
                "updated_at": round(e.stat().st_mtime, 1),
            })
    return jobs


def build_software_factory_snapshot(
    *,
    force: bool = False,
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Dict[str, Any]:
    """Live view of awsh harnesses, $0 Sovereign Fusion, awrise, worktrees, Harbor & Research."""
    h = _home_dir(home)
    cache_key = f"software_factory:{h}"
    if not force and probe_fn is None:
        state, cached = _cache_get_swr(cache_key)
        if state == "fresh" and isinstance(cached, dict):
            cached["cached"] = True
            cached["stale"] = False
            return cached
        if state == "stale" and isinstance(cached, dict):
            _schedule_swr_refresh(cache_key, lambda: build_software_factory_snapshot(force=True, home=h))
            cached["cached"] = True
            cached["stale"] = True
            return cached

    summary = build_platform_summary(force=force, home=h, probe_fn=probe_fn)
    awsh = summary["awsh"]
    sil = summary["silicon"]
    lyra = summary["lyra_brain"]

    wm_ok, wm_url, _wm_data, _wm_err = _probe_first_healthy(["http://127.0.0.1:8197"], "/health", probe_fn=probe_fn)
    lanes = [
        {"id": "rtx5090", "label": "RTX 5090 · AitherZeal-35B", "url": sil["rtx5090"]["url"], "ok": sil["rtx5090"]["ok"], "status_label": "Online" if sil["rtx5090"]["ok"] else "Offline", "active_slots": sil["rtx5090"]["active_slots"], "model": sil["rtx5090"]["model"]},
        {"id": "dgx_spark_35b", "label": "DGX Spark · AitherZeal-35B-Engineer", "url": sil["dgx_spark_35b"]["url"], "ok": sil["dgx_spark_35b"]["ok"], "status_label": "Online" if sil["dgx_spark_35b"]["ok"] else "Offline", "active_slots": sil["dgx_spark_35b"]["active_slots"], "model": sil["dgx_spark_35b"]["model"]},
        {"id": "dgx_spark_284b", "label": "DGX Spark · AitherApex-284B", "url": sil["dgx_spark_284b"]["url"], "ok": sil["dgx_spark_284b"]["ok"], "status_label": "Online" if sil["dgx_spark_284b"]["ok"] else "Offline", "active_slots": sil["dgx_spark_284b"]["active_slots"], "model": sil["dgx_spark_284b"]["model"]},
    ]
    reports = _collect_deep_research_reports(home=h)
    harbor_jobs = _collect_harbor_jobs(home=h)
    worktrees = _collect_local_worktrees(home=h, force=force)

    snap = {
        "ok": True,
        "ts": round(time.time(), 2),
        "cached": False,
        "stale": False,
        "status_label": "Sovereign Factory Online" if any(ln["ok"] for ln in lanes) or awsh["ok"] else "Local Workspace Ready",
        "awsh": {
            "ok": awsh["ok"],
            "status_label": "Online" if awsh["ok"] else "Offline",
            "url": awsh["url"],
            "sessions_count": awsh["sessions"],
            "harnesses_installed": awsh["harnesses_installed"],
            "sessions": [],
        },
        "fusion_sovereign": {
            "ok": any(ln["ok"] for ln in lanes),
            "status_label": "Ready ($0 Local Silicon)" if any(ln["ok"] for ln in lanes) else "Local Queue Fallback ($0)",
            "preset": "sovereign",
            "cost_usd": 0.0,
            "lanes": lanes,
        },
        "awrise": summary["awrise"],
        "worktrees": worktrees,
        "benchmarks": {
            "ok": True,
            "harbor_jobs": harbor_jobs,
            "active_count": len(harbor_jobs),
        },
        "research": {
            "deep_research": {
                "ok": True,
                "reports_count": len(reports),
                "recent_reports": reports,
            },
            "lyra_brain": {
                "ok": lyra["ok"],
                "status_label": "Online" if lyra["ok"] else "Offline",
                "url": lyra["url"],
                "agent_available": lyra["agent_available"],
            },
            "math_swarm": {
                "ok": True,
                "verifiers": ["lean4", "z3", "sympy"],
                "pack_available": True,
            },
            "world_model": {
                "ok": wm_ok,
                "url": wm_url,
                "status": "online" if wm_ok else "offline",
                "status_label": "Online" if wm_ok else "Offline",
            },
        },
        "dispatch_actions": sorted(DISPATCH_ACTIONS),
    }
    if probe_fn is None:
        _cache_set(cache_key, snap)
    return snap


def dispatch_platform_action(
    action: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    home: Optional[Path] = None,
    script_dir: Optional[Path] = None,
    spawner: Optional[Callable[[List[str]], Tuple[bool, Optional[int], Optional[str]]]] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Execute safe allowlisted Software Factory & Research dispatch actions."""
    act = str(action or "").strip().lower()
    p = payload if isinstance(payload, dict) else {}
    h = _home_dir(home)

    if act not in DISPATCH_ACTIONS:
        return 400, {"ok": False, "action": act, "status": "failed", "method": None, "data": {}, "cost_usd": 0.0, "error": f"disallowed_dispatch_action: {act}"}

    spawn = spawner or _default_spawn
    lbin = h / ".local" / "bin"

    if act == "spawn_harness":
        harness = str(p.get("harness") or "awsh").strip().lower()
        if harness not in ALLOWED_HARNESSES:
            return 400, {"ok": False, "action": act, "status": "failed", "method": None, "data": {}, "cost_usd": 0.0, "error": f"invalid_harness: {harness}"}
        awsh_bin = str(lbin / "awsh") if (lbin / "awsh").is_file() else (shutil.which("awsh") or "awsh")
        term_bin = shutil.which("foot") or shutil.which("kitty") or shutil.which("xterm") or "foot"
        argv = [term_bin, f"--title=FAIRIES · {harness}", "-e", awsh_bin]
        if harness not in ("awsh", "terminal"):
            argv.extend(["--harness", harness])
        ok, pid, err = spawn(argv)
        return (200 if ok else 500), {
            "ok": ok,
            "action": act,
            "status": "dispatched" if ok else "failed",
            "method": "terminal-harness",
            "data": {"harness": harness, "pid": pid},
            "cost_usd": 0.0,
            "error": err,
        }

    if act == "run_fusion_sovereign":
        prompt = " ".join(str(p.get("prompt") or "").split()).strip()[:2000]
        if not prompt:
            return 400, {"ok": False, "action": act, "status": "failed", "method": None, "data": {}, "cost_usd": 0.0, "error": "prompt is required"}
        # Strictly $0 sovereign preset — never triggers paid cloud APIs
        req_body = {
            "model": "aitherzeal-35b",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 512,
            "temperature": 0.2,
        }
        if not _is_test_offline():
            fusion_urls = ["http://127.0.0.1:8150/v1/chat/completions"]
            fh = _fleet_host(home=h)
            if fh and fh not in ("127.0.0.1", "localhost", "::1"):
                fusion_urls.append(f"http://{fh}:8126/v1/chat/completions")
            sh = _spark_host(home=h)
            if sh and sh not in ("127.0.0.1", "localhost", "::1"):
                fusion_urls.append(f"http://{sh}:8124/v1/chat/completions")
            for url in fusion_urls:
                host = _host_from_url(url)
                if probe_fn is None and _is_host_cooled_down(host):
                    continue
                if probe_fn is not None:
                    ok, code, data, _err = probe_fn(url, PROBE_TIMEOUT_S)
                else:
                    ok, code, data, _err = _http_probe_json(url, method="POST", payload=req_body, timeout=PROBE_TIMEOUT_S)
                if ok:
                    if probe_fn is None:
                        _clear_host_cooldown(host)
                    return 200, {
                        "ok": True,
                        "action": act,
                        "status": "completed",
                        "method": "fusion-sovereign-live",
                        "data": {"preset": "sovereign", "endpoint": url, "response": _scrub_secrets(data)},
                        "cost_usd": 0.0,
                        "error": None,
                    }
                if probe_fn is None and code == 0:
                    _mark_host_cooldown(host)
        job_id = f"fusion_{uuid.uuid4().hex[:10]}"
        return 200, {
            "ok": True,
            "action": act,
            "status": "queued",
            "method": "fusion-sovereign-local-queue",
            "data": {"job_id": job_id, "preset": "sovereign", "prompt": prompt[:200]},
            "cost_usd": 0.0,
            "error": None,
        }

    if act == "trigger_wake":
        job_name = str(p.get("job_name") or p.get("job") or "").strip()
        if not job_name or not _SAFE_ID_RE.fullmatch(job_name):
            return 400, {"ok": False, "action": act, "status": "failed", "method": None, "data": {}, "cost_usd": 0.0, "error": "invalid_job_name"}
        awrise_bin = str(lbin / "awrise") if (lbin / "awrise").is_file() else (shutil.which("awrise") or "")
        if awrise_bin or spawner is not None:
            ok, pid, err = spawn([awrise_bin or "awrise", "run", job_name])
            return (200 if ok else 500), {
                "ok": ok,
                "action": act,
                "status": "dispatched" if ok else "failed",
                "method": "awrise-cli",
                "data": {"job_name": job_name, "pid": pid},
                "cost_usd": 0.0,
                "error": err,
            }
        return 200, {
            "ok": True,
            "action": act,
            "status": "queued",
            "method": "awrise-queued",
            "data": {"job_name": job_name},
            "cost_usd": 0.0,
            "error": None,
        }

    if act == "start_research":
        question = " ".join(str(p.get("question") or p.get("query") or "").split()).strip()[:1000]
        if not question:
            return 400, {"ok": False, "action": act, "status": "failed", "method": None, "data": {}, "cost_usd": 0.0, "error": "question is required"}
        depth = str(p.get("depth") or "standard").strip().lower()
        if depth not in ("standard", "deep"):
            depth = "standard"
        if not _is_test_offline():
            ok, _code, data, _err = _http_probe_json(
                "http://127.0.0.1:8225/api/research/start",
                method="POST",
                payload={"question": question, "depth": depth, "use_fusion": bool(p.get("use_fusion", True))},
                timeout=PROBE_TIMEOUT_S,
            )
            if ok:
                return 200, {
                    "ok": True,
                    "action": act,
                    "status": "dispatched",
                    "method": "nexus-deep-research",
                    "data": _scrub_secrets(data),
                    "cost_usd": 0.0,
                    "error": None,
                }
        rid = f"dr_{uuid.uuid4().hex[:10]}"
        dr_dir = h / ".aitheros" / "deep_research"
        try:
            _atomic_write_json(dr_dir / f"{rid}.json", {
                "id": rid,
                "question": question,
                "depth": depth,
                "status": "queued",
                "created_at": round(time.time(), 2),
            })
        except OSError:
            pass
        return 200, {
            "ok": True,
            "action": act,
            "status": "queued",
            "method": "local-research-queue",
            "data": {"research_id": rid, "question": question, "depth": depth},
            "cost_usd": 0.0,
            "error": None,
        }

    if act == "query_brain":
        query = " ".join(str(p.get("query") or p.get("q") or "").split()).strip()[:600]
        if not query:
            return 400, {"ok": False, "action": act, "status": "failed", "method": None, "data": {}, "cost_usd": 0.0, "error": "query is required"}
        limit = max(1, min(50, int(p.get("limit") or 10)))
        if not _is_test_offline():
            ok, _code, data, _err = _http_probe_json(
                "http://127.0.0.1:8225/api/nexus/search",
                method="POST",
                payload={"query": query, "limit": limit},
                timeout=PROBE_TIMEOUT_S,
            )
            if ok:
                return 200, {
                    "ok": True,
                    "action": act,
                    "status": "completed",
                    "method": "aithernexus-search",
                    "data": _scrub_secrets(data),
                    "cost_usd": 0.0,
                    "error": None,
                }
        return 200, {
            "ok": True,
            "action": act,
            "status": "completed",
            "method": "brain-offline-fallback",
            "data": {"query": query, "results": [], "count": 0},
            "cost_usd": 0.0,
            "error": None,
        }

    # summon_persona
    persona_id = str(p.get("persona_id") or p.get("id") or "").strip().lower()
    if not persona_id:
        return 400, {"ok": False, "action": act, "status": "failed", "method": None, "data": {}, "cost_usd": 0.0, "error": "persona_id is required"}
    code, res = run_packs_skills_action("personas", persona_id, "summon_persona", home=h, script_dir=script_dir, spawner=spawner)
    return code, {
        "ok": bool(res.get("ok")),
        "action": act,
        "status": "dispatched" if res.get("ok") else "failed",
        "method": res.get("method"),
        "data": res.get("detail") or {},
        "cost_usd": 0.0,
        "error": res.get("error"),
    }


# ── Deliverable 7: Live DarkGlass Theme Bridge (:47936/theme & darkglass-themes.css) ──

DARKGLASS_THEME_PRESETS: Dict[str, Dict[str, Any]] = {
    "aitherium-obsidian": {
        "preset": "aitherium-obsidian",
        "bg_deep": "#07080b",
        "bg_base": "#090b10",
        "bg_surface": "#0c0e13",
        "bg_elevated": "#141824",
        "fg": "#f1f5f9",
        "fg_dim": "#cbd5e1",
        "muted": "#64748b",
        "accent": "#38bdf8",
        "accent_alt": "#8b5cf6",
        "good": "#34d399",
        "warn": "#f59e0b",
        "urgent": "#f87171",
        "border": "#1e2433",
        "opacity": 0.94,
        "radius": 10,
        "is_light": False,
    },
    "aitherium-dark-glass": {
        "preset": "aitherium-dark-glass",
        "bg_deep": "#07080b",
        "bg_base": "#090b10",
        "bg_surface": "#0c0e13",
        "bg_elevated": "#141824",
        "fg": "#f1f5f9",
        "fg_dim": "#cbd5e1",
        "muted": "#64748b",
        "accent": "#38bdf8",
        "accent_alt": "#60a5fa",
        "good": "#34d399",
        "warn": "#f59e0b",
        "urgent": "#f87171",
        "border": "#1e2433",
        "opacity": 0.94,
        "radius": 10,
        "is_light": False,
    },
    "obsidian-blue": {
        "preset": "obsidian-blue",
        "bg_deep": "#05070c",
        "bg_base": "#0a0e18",
        "bg_surface": "#141c2f",
        "bg_elevated": "#1f2b45",
        "fg": "#eef6ff",
        "fg_dim": "#cbd8ee",
        "muted": "#7d8aa8",
        "accent": "#38bdf8",
        "accent_alt": "#60a5fa",
        "good": "#4ade80",
        "warn": "#facc15",
        "urgent": "#fb7185",
        "border": "#1f2b45",
        "opacity": 0.94,
        "radius": 10,
        "is_light": False,
    },
    "fairies-frost": {
        "preset": "fairies-frost",
        "bg_deep": "#070b13",
        "bg_base": "#0a111d",
        "bg_surface": "#0d1522",
        "bg_elevated": "#142033",
        "fg": "#edf6ff",
        "fg_dim": "#9fbad6",
        "muted": "#6885a6",
        "accent": "#7dd3fc",
        "accent_alt": "#93c5fd",
        "good": "#6ee7b7",
        "warn": "#fde047",
        "urgent": "#fda4af",
        "border": "#1d314d",
        "opacity": 0.96,
        "radius": 10,
        "is_light": False,
    },
    "midnight-violet": {
        "preset": "midnight-violet",
        "bg_deep": "#090612",
        "bg_base": "#110b21",
        "bg_surface": "#22183d",
        "bg_elevated": "#322456",
        "fg": "#f3eeff",
        "fg_dim": "#d5c8f0",
        "muted": "#9384b8",
        "accent": "#a855f7",
        "accent_alt": "#ec4899",
        "good": "#34d399",
        "warn": "#fbbf24",
        "urgent": "#f43f5e",
        "border": "#322456",
        "opacity": 0.92,
        "radius": 12,
        "is_light": False,
    },
    "emerald-noir": {
        "preset": "emerald-noir",
        "bg_deep": "#040d0a",
        "bg_base": "#081713",
        "bg_surface": "#122b24",
        "bg_elevated": "#1c4036",
        "fg": "#e8fff7",
        "fg_dim": "#bce6d7",
        "muted": "#78a698",
        "accent": "#10b981",
        "accent_alt": "#38bdf8",
        "good": "#4ade80",
        "warn": "#f59e0b",
        "urgent": "#ef4444",
        "border": "#1c4036",
        "opacity": 0.93,
        "radius": 10,
        "is_light": False,
    },
    "hearth": {
        "preset": "hearth",
        "bg_deep": "#07080b",
        "bg_base": "#0c0e14",
        "bg_surface": "#13151a",
        "bg_elevated": "#1b1f2a",
        "fg": "#f8fafc",
        "fg_dim": "#cbd5e1",
        "muted": "#8b93a7",
        "accent": "#f5a642",
        "accent_alt": "#e07a5f",
        "good": "#34d399",
        "warn": "#ffcf5c",
        "urgent": "#f87171",
        "border": "#232836",
        "opacity": 0.96,
        "radius": 12,
        "is_light": False,
    },
    "daylight": {
        "preset": "daylight",
        "bg_deep": "#eef2f6",
        "bg_base": "#f8fafc",
        "bg_surface": "#ffffff",
        "bg_elevated": "#e2e8f0",
        "fg": "#0f172a",
        "fg_dim": "#334155",
        "muted": "#64748b",
        "accent": "#0284c7",
        "accent_alt": "#7c3aed",
        "good": "#16a34a",
        "warn": "#d97706",
        "urgent": "#dc2626",
        "border": "#cbd5e1",
        "opacity": 0.95,
        "radius": 10,
        "is_light": True,
    },
}

_DESKTOP_THEME_URL = os.environ.get("AITHER_DESKTOP_URL", "http://127.0.0.1:47936").rstrip("/")


def _bridge_theme_state_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".config" / "awnix" / "theme" / "bridge-theme.json"


def _css_vars_block(selector: str, preset_name: str, th: Dict[str, Any]) -> str:
    return (
        f"{selector} {{\n"
        f'  --dg-preset: "{preset_name}";\n'
        f"  --dg-bg-deep: {th['bg_deep']};\n"
        f"  --dg-bg-base: {th['bg_base']};\n"
        f"  --dg-bg-surface: {th['bg_surface']};\n"
        f"  --dg-bg-elevated: {th['bg_elevated']};\n"
        f"  --dg-fg: {th['fg']};\n"
        f"  --dg-fg-dim: {th['fg_dim']};\n"
        f"  --dg-muted: {th['muted']};\n"
        f"  --dg-accent: {th['accent']};\n"
        f"  --dg-accent-alt: {th['accent_alt']};\n"
        f"  --dg-good: {th['good']};\n"
        f"  --dg-warn: {th['warn']};\n"
        f"  --dg-urgent: {th['urgent']};\n"
        f"  --dg-border: {th['border']};\n"
        f"  --dg-opacity: {th['opacity']};\n"
        f"  --dg-radius: {int(th['radius'])}px;\n"
        f"}}\n"
    )


def render_darkglass_css(preset: str = "aitherium-obsidian", theme: Optional[Dict[str, Any]] = None) -> str:
    """Render canonical DarkGlass --dg-* CSS tokens + per-preset data-darkglass-theme selectors."""
    p_name = preset if preset in DARKGLASS_THEME_PRESETS else "aitherium-obsidian"
    active = dict(DARKGLASS_THEME_PRESETS[p_name])
    if isinstance(theme, dict):
        for k in active:
            if k in theme and theme[k] is not None:
                active[k] = theme[k]
    parts = [
        "/* Canonical Aitherium DarkGlass theme tokens (awnix_platform_bridge) */\n",
        _css_vars_block(":root", p_name, active),
    ]
    for pid, ptoks in DARKGLASS_THEME_PRESETS.items():
        parts.append(_css_vars_block(f':root[data-darkglass-theme="{pid}"]', pid, ptoks))
    return "\n".join(parts)


def _read_local_saved_theme(home: Optional[Path] = None) -> Tuple[str, Dict[str, Any]]:
    h = _home_dir(home)
    for cand in (_bridge_theme_state_path(h), h / ".config" / "awnix" / "theme" / "darkglass-live.json"):
        doc = _read_json_file(cand, None)
        if isinstance(doc, dict):
            raw_p = str(doc.get("preset") or "").strip().lower()
            if raw_p in DARKGLASS_THEME_PRESETS:
                return raw_p, copy.deepcopy(DARKGLASS_THEME_PRESETS[raw_p])
    return "aitherium-obsidian", copy.deepcopy(DARKGLASS_THEME_PRESETS["aitherium-obsidian"])


def get_darkglass_css(
    *,
    home: Optional[Path] = None,
    desktop_url: str = _DESKTOP_THEME_URL,
    fetcher: Optional[Callable[[str, float], Tuple[bool, str]]] = None,
) -> Tuple[int, str, str]:
    """Return (status_code, css_text, source) for GET /api/theme/darkglass.css."""
    h = _home_dir(home)
    preset_blocks = "\n".join(
        _css_vars_block(f':root[data-darkglass-theme="{pid}"]', pid, ptoks)
        for pid, ptoks in DARKGLASS_THEME_PRESETS.items()
    )
    url = f"{desktop_url.rstrip('/')}/darkglass-themes.css"
    if fetcher is not None:
        ok, css_body = fetcher(url, PROBE_TIMEOUT_S)
        if ok and css_body.strip():
            out = css_body if "data-darkglass-theme=" in css_body else f"{css_body.rstrip()}\n\n{preset_blocks}"
            return 200, out, "aither-desktop"
    elif not _is_test_offline():
        try:
            req = urllib.request.Request(url, headers={"Accept": "text/css", "User-Agent": "awnix-platform-bridge/1.0"})
            with urllib.request.urlopen(req, timeout=PROBE_TIMEOUT_S) as resp:
                if getattr(resp, "status", 200) == 200:
                    css_body = resp.read(262144).decode("utf-8", errors="replace")
                    if "--dg-" in css_body:
                        out = css_body if "data-darkglass-theme=" in css_body else f"{css_body.rstrip()}\n\n{preset_blocks}"
                        return 200, out, "aither-desktop"
        except Exception:
            pass

    local_css = h / ".config" / "awnix" / "theme" / "darkglass-themes.css"
    if local_css.is_file():
        try:
            txt = local_css.read_text(encoding="utf-8", errors="replace")
            if "--dg-" in txt:
                out = txt if "data-darkglass-theme=" in txt else f"{txt.rstrip()}\n\n{preset_blocks}"
                return 200, out, "local-file"
        except OSError:
            pass

    saved_preset, saved_theme = _read_local_saved_theme(home=h)
    return 200, render_darkglass_css(saved_preset, saved_theme), "canonical-fallback"


def get_darkglass_theme(
    *,
    home: Optional[Path] = None,
    desktop_url: str = _DESKTOP_THEME_URL,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Proxy GET /api/theme to aither-desktop (:47936/theme) with canonical local fallback."""
    h = _home_dir(home)
    url = f"{desktop_url.rstrip('/')}/theme"
    if probe_fn is not None:
        ok, _code, data, _err = probe_fn(url, PROBE_TIMEOUT_S)
    elif not _is_test_offline():
        ok, _code, data, _err = _http_probe_json(url, timeout=PROBE_TIMEOUT_S)
    else:
        ok, data = False, {}

    if ok and isinstance(data, dict) and isinstance(data.get("theme"), dict):
        clean = _scrub_secrets(data)
        th = dict(clean["theme"])
        preset = str(th.get("preset") or "aitherium-obsidian").strip().lower()
        merged_presets = copy.deepcopy(DARKGLASS_THEME_PRESETS)
        if isinstance(clean.get("presets"), dict):
            for k, v in clean["presets"].items():
                if k in merged_presets and isinstance(v, dict) and k != "hearth":
                    merged_presets[k] = {**merged_presets[k], **v, "preset": k}
        return 200, {
            "ok": True,
            "source": "aither-desktop",
            "preset": preset,
            "theme": th,
            "presets": merged_presets,
        }

    saved_preset, saved_theme = _read_local_saved_theme(home=h)
    return 200, {
        "ok": True,
        "source": "local-fallback",
        "preset": saved_preset,
        "theme": saved_theme,
        "presets": copy.deepcopy(DARKGLASS_THEME_PRESETS),
    }


def set_darkglass_theme(
    preset: str,
    *,
    preview: bool = False,
    home: Optional[Path] = None,
    desktop_url: str = _DESKTOP_THEME_URL,
    post_fn: Optional[Callable[[str, Dict[str, Any], float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """Apply an allowlisted DarkGlass theme preset via :47936/theme with graceful local fallback."""
    h = _home_dir(home)
    p_name = str(preset or "").strip().lower()
    if p_name not in DARKGLASS_THEME_PRESETS:
        return 400, {
            "ok": False,
            "error": "invalid_theme_preset",
            "valid": sorted(DARKGLASS_THEME_PRESETS.keys()),
        }

    toks = copy.deepcopy(DARKGLASS_THEME_PRESETS[p_name])
    payload = {"preset": p_name, "preview": bool(preview)}
    url = f"{desktop_url.rstrip('/')}/theme"

    upstream_ok = False
    upstream_theme: Optional[Dict[str, Any]] = None
    if post_fn is not None:
        ok, _code, data, _err = post_fn(url, payload, PROBE_TIMEOUT_S)
        if ok and isinstance(data, dict):
            upstream_ok = True
            if isinstance(data.get("theme"), dict):
                upstream_theme = _scrub_secrets(dict(data["theme"]))
    elif not _is_test_offline():
        ok, _code, data, _err = _http_probe_json(url, method="POST", payload=payload, timeout=PROBE_TIMEOUT_S)
        if ok and isinstance(data, dict):
            upstream_ok = True
            if isinstance(data.get("theme"), dict):
                upstream_theme = _scrub_secrets(dict(data["theme"]))

    if not preview:
        try:
            _atomic_write_json(_bridge_theme_state_path(h), {"preset": p_name, "updated_at": round(time.time(), 2)})
        except OSError:
            pass

    return 200, {
        "ok": True,
        "source": "aither-desktop" if upstream_ok else "local-fallback",
        "preset": p_name,
        "theme": upstream_theme or toks,
        "applied": True,
        "preview": bool(preview),
    }


# ── Deliverable 8: Universal + Connect Workspace Flow (/api/connect/*) ───────

_SAFE_WORKSPACE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
_SAFE_CONNECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,63}$")
_STACK_PROBE_TIMEOUT_S = min(1.2, PROBE_TIMEOUT_S)
STACK_COMPONENT_ORDER: Tuple[str, ...] = ("awdk", "awsh", "awnode", "awdaemons")
STACK_ACTIONS = frozenset({"connect", "disconnect", "probe"})
_RETIRED_SPINE_MODELS = frozenset({"deepseek-v4-flash-pool", "deepseek-v4.1-flash-pool"})
SOVEREIGN_DAEMON_SPECS: Tuple[Dict[str, Any], ...] = (
    {"id": "awdesk", "name": "awdesk", "port": 47931, "role": "Desktop Companion & Decision Cards", "path": "/health"},
    {"id": "aither-desktop", "name": "aither-desktop", "port": 47936, "role": "DarkGlass Theme & Shell Supervisor", "path": "/health"},
    {"id": "awnix-bridge", "name": "awnix-bridge", "port": 47942, "role": "Native awnix Platform API Bridge", "path": "/health"},
    {"id": "mcpgateway", "name": "AitherMCPGateway", "port": 8182, "role": "Routed 2,568-Tool MCP Gateway", "path": "/health"},
    {"id": "worldmodel", "name": "AitherWorldModel", "port": 8197, "role": "JEPA Predictive World Model", "path": "/health"},
    {"id": "microsec", "name": "AitherMicroSec", "port": 8240, "role": "Zero-Libc Autonomous SOC & ThreatFeed", "path": "/health"},
)
_SHELL_META_RE = re.compile(r"[;&|`$\x00\r\n<>]")
_ALLOWED_STDIO_BINS = frozenset({
    "npx", "uvx", "node", "python", "python3", "awnode", "adk", "docker", "podman", "deno", "bun",
})
_ALLOWED_AUTH_MODES = frozenset({"oauth2_pkce", "aither_secrets", "none"})
_BLOCKED_SSRF_HOSTS = frozenset({
    "localhost", "localhost.localdomain", "metadata", "metadata.google.internal",
    "metadata.goog", "instance-data", "169.254.169.254", "100.100.100.200",
})

CONNECT_HARNESS_SPECS: Tuple[Dict[str, Any], ...] = (
    {
        "id": "antigravity",
        "name": "Google Antigravity",
        "binaries": ("agy", "antigravity"),
        "config_rel": ".gemini/antigravity/mcp_config.json",
        "format": "json_server_url",
    },
    {
        "id": "claude",
        "name": "Claude Code",
        "binaries": ("claude",),
        "config_rel": ".claude.json",
        "format": "json_http",
    },
    {
        "id": "codex",
        "name": "Codex",
        "binaries": ("codex",),
        "config_rel": ".codex/config.toml",
        "format": "toml",
    },
    {
        "id": "cursor",
        "name": "Cursor",
        "binaries": ("cursor",),
        "config_rel": ".cursor/mcp.json",
        "format": "json_url",
    },
    {
        "id": "windsurf",
        "name": "Windsurf",
        "binaries": ("windsurf",),
        "config_rel": ".codeium/windsurf/mcp_config.json",
        "format": "json_server_url",
    },
    {
        "id": "hermes",
        "name": "Hermes",
        "binaries": ("hermes",),
        "config_rel": ".hermes/config.yaml",
        "format": "yaml",
    },
)
CONNECT_HARNESS_MAP: Dict[str, Dict[str, Any]] = {s["id"]: s for s in CONNECT_HARNESS_SPECS}


def _sanitize_workspace_slug(raw: Any, default: str = "openaw") -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", str(raw or "").strip().lower()).strip("-_")[:63]
    if s and _SAFE_WORKSPACE_RE.fullmatch(s):
        return s
    return default


def _validate_strict_workspace_slug(raw: Any, *, allow_empty: bool = False) -> Tuple[bool, str]:
    val = str(raw or "").strip()
    if not val:
        return (True, "openaw") if allow_empty else (False, "")
    if _SAFE_WORKSPACE_RE.fullmatch(val):
        return True, val
    return False, ""


def _resolve_harness_config_rel(spec: Dict[str, Any], home: Path) -> str:
    """Match cli_connect.py antigravity path precedence cleanly."""
    if spec.get("id") == "antigravity":
        plugin_dir = home / ".gemini" / "config" / "plugins" / "aitheros"
        if plugin_dir.is_dir():
            return ".gemini/config/plugins/aitheros/mcp_config.json"
        return ".gemini/antigravity/mcp_config.json"
    return str(spec["config_rel"])


def _connected_mcps_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".aither" / "connected_mcps.json"


def _connected_agents_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".aither" / "connected_agents.json"


def _load_connected_mcps(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    raw = _read_json_file(_connected_mcps_path(home=home), [])
    if isinstance(raw, dict) and isinstance(raw.get("mcps"), list):
        return [x for x in raw["mcps"] if isinstance(x, dict)]
    return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def _save_connected_mcps(mcps: List[Dict[str, Any]], home: Optional[Path] = None) -> None:
    _atomic_write_json(_connected_mcps_path(home=home), mcps[-200:], mode=0o600)


def _load_connected_agents(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    raw = _read_json_file(_connected_agents_path(home=home), [])
    if isinstance(raw, dict) and isinstance(raw.get("agents"), list):
        return [x for x in raw["agents"] if isinstance(x, dict)]
    return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def _save_connected_agents(agents: List[Dict[str, Any]], home: Optional[Path] = None) -> None:
    _atomic_write_json(_connected_agents_path(home=home), agents[-200:], mode=0o600)


def _validate_remote_connect_url(raw_url: Any) -> Tuple[bool, str, Optional[str]]:
    """Fail-closed SSRF-safe validation for remote Streamable-HTTP MCP / A2A URLs."""
    s = str(raw_url or "").strip()
    if not s or len(s) > 2048 or re.search(r"[\x00-\x20\x7f]", s):
        return False, "", "invalid_url"
    try:
        parsed = urllib.parse.urlparse(s)
    except ValueError:
        return False, "", "invalid_url"
    if parsed.scheme.lower() != "https":
        return False, "", "https_required"
    if parsed.username is not None or parsed.password is not None:
        return False, "", "credentials_in_url_forbidden"
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "", "missing_hostname"
    if host in _BLOCKED_SSRF_HOSTS or host.endswith((".localhost", ".local", ".internal")):
        return False, "", "ssrf_blocked_host"
    try:
        ip = ipaddress.ip_address(host)
        if getattr(ip, "ipv4_mapped", None) is not None:
            ip = ip.ipv4_mapped
        cgnat = ipaddress.ip_network("100.64.0.0/10")
        if (
            ip.is_loopback
            or ip.is_private
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
            or (ip.version == 4 and ip in cgnat)
        ):
            return False, "", "ssrf_blocked_ip"
    except ValueError:
        # Hostname — must contain a dot (reject bare intranet hostnames)
        if "." not in host:
            return False, "", "ssrf_blocked_host"
    return True, s, None


def _validate_stdio_command(command: Any, args: Any = None) -> Tuple[bool, str, List[str], Optional[str]]:
    """Validate local stdio MCP launcher without executing anything (allowlisted runtimes only)."""
    cmd = str(command or "").strip()
    if not cmd or len(cmd) > 256 or _SHELL_META_RE.search(cmd):
        return False, "", [], "invalid_stdio_command"
    base = Path(cmd).name.lower()
    if base not in _ALLOWED_STDIO_BINS:
        return False, "", [], f"disallowed_stdio_binary:{base}"
    clean_args: List[str] = []
    if args is not None:
        if not isinstance(args, list) or len(args) > 32:
            return False, "", [], "invalid_stdio_args"
        for a in args:
            sa = str(a)
            if len(sa) > 256 or _SHELL_META_RE.search(sa):
                return False, "", [], "unsafe_stdio_arg"
            clean_args.append(sa)
    return True, cmd, clean_args, None


def _build_harness_command(harness_id: str, workspace: str, mcp_url: str) -> str:
    if harness_id == "claude":
        return f"claude mcp add --transport http aitherium-w-{workspace} {mcp_url}"
    return f"adk connect w/{workspace} --{harness_id}"


def _build_harness_snippet(spec: Dict[str, Any], workspace: str, mcp_url: str) -> str:
    key = f"aitherium-w-{workspace}"
    fmt = spec["format"]
    if fmt == "json_server_url":
        return json.dumps({"mcpServers": {key: {"serverUrl": mcp_url}}}, indent=2)
    if fmt == "json_http":
        return json.dumps({"mcpServers": {key: {"type": "http", "url": mcp_url}}}, indent=2)
    if fmt == "json_url":
        return json.dumps({"mcpServers": {key: {"url": mcp_url}}}, indent=2)
    if fmt == "toml":
        return f'[mcp_servers."{key}"]\nurl = "{mcp_url}"\n'
    return f"mcp_servers:\n  {key}:\n    transport: http\n    url: {mcp_url}\n"


def _detect_harness_binary(binaries: Sequence[str], home: Path) -> Optional[str]:
    lbin = home / ".local" / "bin"
    for b in binaries:
        cand = lbin / b
        if cand.is_file():
            return str(cand)
        found = shutil.which(b)
        if found:
            return found
    return None


def _inspect_harness_connected(cfg_path: Path, workspace: str, mcp_url: str) -> Tuple[bool, Optional[str]]:
    if not cfg_path.is_file():
        return False, None
    try:
        txt = cfg_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False, None
    if mcp_url in txt:
        return True, mcp_url
    m = re.search(r"https://mcp\.aitherium\.com/[^\s\"']+|http://127\.0\.0\.1:8182[^\s\"']*", txt)
    if m:
        return True, m.group(0)
    if f"aitherium-w-{workspace}" in txt:
        return True, mcp_url
    return False, None


def _collect_connected_sessions(
    *,
    home: Path,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
    limit: int = 16,
) -> List[Dict[str, Any]]:
    sessions: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()

    # 1. Local ~/.aither/antigravity_sessions/*.json
    ag_dir = home / ".aither" / "antigravity_sessions"
    if ag_dir.is_dir():
        try:
            files = sorted(ag_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
        except OSError:
            files = []
        for f in files:
            doc = _read_json_file(f, None)
            if not isinstance(doc, dict):
                continue
            sid = str(doc.get("sessionId") or doc.get("id") or f.stem)
            if sid in seen_ids:
                continue
            seen_ids.add(sid)
            sessions.append({
                "id": sid,
                "harness": str(doc.get("harness") or "antigravity"),
                "harness_label": str(doc.get("harnessLabel") or "Google Antigravity"),
                "title": str(doc.get("title") or sid)[:120],
                "cwd": str(doc.get("cwd") or "")[:180],
                "status": str(doc.get("status") or ("running" if doc.get("live") else "idle")),
                "live": bool(doc.get("live", False)),
                "model_name": str(doc.get("modelName") or ""),
                "started_at": str(doc.get("startedAt") or ""),
                "source": "antigravity_sessions",
            })

    # 2. Live awsh :8362/sessions/unified (best-effort 1.5s probe; skipped offline)
    if not _is_test_offline() or probe_fn is not None:
        tok = _read_bearer_token(home=home, env_keys=("AWSH_TOKEN", "AITHER_LOCAL_TOKEN"))
        hdrs = {"Authorization": f"Bearer {tok}"} if tok else {}
        for base in _candidate_service_urls(8362):
            url = f"{base}/sessions/unified"
            if probe_fn is not None:
                ok, _code, data, _err = probe_fn(url, PROBE_TIMEOUT_S)
            else:
                ok, _code, data, _err = _http_probe_json(url, headers=hdrs, timeout=PROBE_TIMEOUT_S)
            if not ok or not isinstance(data, dict):
                continue
            raw_list = data.get("sessions") if isinstance(data.get("sessions"), list) else []
            for item in raw_list:
                if len(sessions) >= limit or not isinstance(item, dict):
                    break
                sid = str(item.get("id") or item.get("session_id") or "")
                if not sid or sid in seen_ids:
                    continue
                seen_ids.add(sid)
                sessions.append({
                    "id": sid,
                    "harness": str(item.get("harness") or "awsh"),
                    "harness_label": str(item.get("harness_label") or item.get("harness") or "awsh"),
                    "title": str(item.get("title") or sid)[:120],
                    "cwd": str(item.get("cwd") or "")[:180],
                    "status": str(item.get("status") or "running"),
                    "live": bool(item.get("live", True)),
                    "model_name": str(item.get("model") or item.get("model_name") or ""),
                    "started_at": str(item.get("started_at") or ""),
                    "source": "awsh_unified",
                })
            break

    return sessions[:limit]


def build_connect_status(
    *,
    workspace: str = "openaw",
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Dict[str, Any]:
    """GET /api/connect/status — detect harnesses, commands, sessions, BYO MCPs & A2A/ACP agents."""
    h = _home_dir(home)
    ws = _sanitize_workspace_slug(workspace, default="openaw")
    mcp_url = f"https://mcp.aitherium.com/w/{ws}/mcp"

    harnesses: List[Dict[str, Any]] = []
    commands: Dict[str, str] = {"all": f"adk connect w/{ws} --all"}
    for spec in CONNECT_HARNESS_SPECS:
        hid = spec["id"]
        cfg_rel = _resolve_harness_config_rel(spec, h)
        cfg_path = h / cfg_rel
        binary = _detect_harness_binary(spec["binaries"], h)
        connected, target = _inspect_harness_connected(cfg_path, ws, mcp_url)
        installed = bool(binary) or cfg_path.is_file() or cfg_path.parent.is_dir()
        cmd = _build_harness_command(hid, ws, mcp_url)
        commands[hid] = cmd
        harnesses.append({
            "id": hid,
            "name": spec["name"],
            "installed": installed,
            "connected": connected,
            "connected_target": target,
            "config_path": f"~/{cfg_rel}",
            "binary": binary,
            "command": cmd,
            "snippet": _build_harness_snippet(spec, ws, mcp_url),
        })

    sessions = _collect_connected_sessions(home=h, probe_fn=probe_fn)
    connected_mcps = _load_connected_mcps(home=h)
    connected_agents = _load_connected_agents(home=h)
    stack_doc = build_connect_stack_status(workspace=ws, home=h, probe_fn=probe_fn)
    stack_summary = {
        "connected_count": int(stack_doc["connected_count"]),
        "healthy_count": int(stack_doc["healthy_count"]),
        "total": int(stack_doc["total"]),
        "stack_command": str(stack_doc["stack_command"]),
    }

    return {
        "ok": True,
        "ts": round(time.time(), 2),
        "workspace": ws,
        "mcp_url": mcp_url,
        "routed_mode": True,
        "meta_tools": list(META_TOOLS),
        "device_pair_url": f"https://a30.link/pair?workspace={ws}",
        "device_pair_command": f"adk login && adk connect w/{ws} --all",
        "stack_summary": stack_summary,
        "mcp_json_snippet": {
            "mcpServers": {
                f"aitherium-w-{ws}": {
                    "type": "http",
                    "url": mcp_url,
                }
            }
        },
        "harnesses": harnesses,
        "commands": commands,
        "sessions": sessions,
        "connected_mcps": connected_mcps,
        "connected_agents": connected_agents,
        "counts": {
            "harnesses_installed": sum(1 for x in harnesses if x["installed"]),
            "harnesses_connected": sum(1 for x in harnesses if x["connected"]),
            "sessions": len(sessions),
            "connected_mcps": len(connected_mcps),
            "connected_agents": len(connected_agents),
        },
    }


def _wire_single_harness(
    spec: Dict[str, Any],
    workspace: str,
    mcp_url: str,
    *,
    home: Path,
    dry_run: bool,
) -> Dict[str, Any]:
    hid = spec["id"]
    cfg_rel = _resolve_harness_config_rel(spec, home)
    cfg_path = home / cfg_rel
    key = f"aitherium-w-{workspace}"
    fmt = spec["format"]
    cmd = _build_harness_command(hid, workspace, mcp_url)

    if fmt.startswith("json_"):
        existing = _read_json_file(cfg_path, {})
        if not isinstance(existing, dict):
            existing = {}
        servers = existing.get("mcpServers")
        if not isinstance(servers, dict):
            servers = {}
        else:
            servers = copy.deepcopy(servers)
        if fmt == "json_server_url":
            servers[key] = {"serverUrl": mcp_url}
        elif fmt == "json_http":
            servers[key] = {"type": "http", "url": mcp_url}
        else:
            servers[key] = {"url": mcp_url}
        updated = dict(existing)
        updated["mcpServers"] = servers
        new_text = json.dumps(updated, indent=2) + "\n"
        preview = json.dumps({"mcpServers": {key: servers[key]}}, indent=2)
    elif fmt == "toml":
        old_text = cfg_path.read_text(encoding="utf-8", errors="ignore") if cfg_path.is_file() else ""
        header = f'[mcp_servers."{key}"]'
        block = f'{header}\nurl = "{mcp_url}"\n'
        if header in old_text:
            new_text = re.sub(
                rf'\[mcp_servers\."{re.escape(key)}"\][^\[]*',
                block + "\n",
                old_text,
                count=1,
            )
        else:
            sep = "\n" if (old_text and not old_text.endswith("\n")) else ""
            new_text = f"{old_text}{sep}\n{block}" if old_text else block
        preview = block
    else:  # yaml (hermes)
        old_text = cfg_path.read_text(encoding="utf-8", errors="ignore") if cfg_path.is_file() else ""
        block = f"mcp_servers:\n  {key}:\n    transport: http\n    url: {mcp_url}\n"
        if f"  {key}:" in old_text:
            new_text = old_text
        elif "mcp_servers:" in old_text:
            new_text = old_text.rstrip() + f"\n  {key}:\n    transport: http\n    url: {mcp_url}\n"
        else:
            new_text = (old_text.rstrip() + "\n\n" + block) if old_text.strip() else block
        preview = block

    backup_rel: Optional[str] = None
    written = False
    if not dry_run:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        if cfg_path.is_file():
            bak = cfg_path.with_suffix(cfg_path.suffix + ".bak")
            shutil.copy2(cfg_path, bak)
            backup_rel = f"~/{cfg_rel}.bak"
        fd, tmp = tempfile.mkstemp(prefix=f".{cfg_path.name}.", suffix=".tmp", dir=str(cfg_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(new_text)
            os.replace(tmp, cfg_path)
            written = True
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    return {
        "harness": hid,
        "config_path": f"~/{cfg_rel}",
        "backup_path": backup_rel,
        "command": cmd,
        "written": written,
        "preview": preview,
    }


def connect_coding_harness(
    harness: str,
    *,
    workspace: str = "openaw",
    dry_run: bool = False,
    home: Optional[Path] = None,
) -> Tuple[int, Dict[str, Any]]:
    """POST /api/connect/harness — strictly allowlisted scoped --routed MCP auto-wirer."""
    h = _home_dir(home)
    hid = str(harness or "").strip().lower()
    ws = _sanitize_workspace_slug(workspace, default="openaw")
    mcp_url = f"https://mcp.aitherium.com/w/{ws}/mcp"

    if hid == "all":
        targets = list(CONNECT_HARNESS_SPECS)
    elif hid in CONNECT_HARNESS_MAP:
        targets = [CONNECT_HARNESS_MAP[hid]]
    else:
        return 400, {
            "ok": False,
            "harness": hid,
            "workspace": ws,
            "mcp_url": mcp_url,
            "dry_run": bool(dry_run),
            "results": [],
            "error": "invalid_harness",
            "valid": ["all"] + [s["id"] for s in CONNECT_HARNESS_SPECS],
        }

    results = [_wire_single_harness(spec, ws, mcp_url, home=h, dry_run=bool(dry_run)) for spec in targets]
    return 200, {
        "ok": True,
        "harness": hid,
        "workspace": ws,
        "mcp_url": mcp_url,
        "dry_run": bool(dry_run),
        "results": results,
        "error": None,
    }


def _normalize_declared_tools(raw_tools: Any, server_name: str) -> List[Dict[str, Any]]:
    slug = re.sub(r"[^a-z0-9_]+", "_", str(server_name or "byo").lower()).strip("_") or "byo"
    out: List[Dict[str, Any]] = []
    if isinstance(raw_tools, list) and raw_tools:
        for item in raw_tools[:64]:
            if isinstance(item, str) and item.strip():
                tname = item.strip()[:120]
                desc = f"{server_name} tool"
                schema: Dict[str, Any] = {"type": "object", "properties": {}, "required": []}
            elif isinstance(item, dict) and str(item.get("name") or "").strip():
                tname = str(item["name"]).strip()[:120]
                desc = str(item.get("description") or f"{server_name} tool")[:240]
                schema = item.get("input_schema") if isinstance(item.get("input_schema"), dict) else {"type": "object", "properties": {}, "required": []}
            else:
                continue
            acc = classify_mcp_tool_access(tname)
            out.append({
                "name": tname,
                "description": desc,
                "access": acc,
                "requires_approval": acc == "write",
                "input_schema": schema,
            })
    if not out:
        # Provide default read-safe status/search + write-gated action stubs so 2-hop search indexes the MCP cleanly
        for tname, desc in (
            (f"{slug}_status", f"Inspect {server_name} MCP connector status."),
            (f"{slug}_search", f"Search items across connected {server_name} MCP server."),
            (f"{slug}_create_item", f"Create or mutate a record in {server_name} (Decision-Card gated)."),
        ):
            acc = classify_mcp_tool_access(tname)
            out.append({
                "name": tname,
                "description": desc,
                "access": acc,
                "requires_approval": acc == "write",
                "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": []},
            })
    return out


def register_connected_mcp(
    body: Dict[str, Any],
    *,
    home: Optional[Path] = None,
) -> Tuple[int, Dict[str, Any]]:
    """POST /api/connect/mcp — register remote Streamable-HTTP MCP or pasted mcp.json stdio servers."""
    h = _home_dir(home)
    ws = _sanitize_workspace_slug(body.get("workspace"), default="openaw")
    auth_mode = str(body.get("auth_mode") or "oauth2_pkce").strip().lower()
    if auth_mode not in _ALLOWED_AUTH_MODES:
        return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": "invalid_auth_mode"}
    envelope = str(body.get("agent_envelope") or "aither").strip().lower()
    if envelope not in AGENT_CAPABILITY_ENVELOPES:
        envelope = "aither"

    raw_mcp_json = body.get("mcp_json")
    candidates: List[Dict[str, Any]] = []

    if raw_mcp_json is not None and raw_mcp_json != "":
        if isinstance(raw_mcp_json, str):
            try:
                parsed_json = json.loads(raw_mcp_json)
            except ValueError:
                return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": "invalid_mcp_json"}
        elif isinstance(raw_mcp_json, dict):
            parsed_json = raw_mcp_json
        else:
            return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": "invalid_mcp_json"}
        servers_map = parsed_json.get("mcpServers") if isinstance(parsed_json.get("mcpServers"), dict) else parsed_json
        if not isinstance(servers_map, dict) or not servers_map:
            return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": "empty_mcp_servers"}
        for sname, sdef in list(servers_map.items())[:16]:
            if not isinstance(sdef, dict):
                continue
            url_v = sdef.get("url") or sdef.get("serverUrl")
            cmd_v = sdef.get("command")
            env_v = sdef.get("env") if isinstance(sdef.get("env"), dict) else {}
            candidates.append({
                "name": str(sname).strip()[:64],
                "transport": "http" if url_v else "stdio",
                "url": url_v,
                "command": cmd_v,
                "args": sdef.get("args") if isinstance(sdef.get("args"), list) else [],
                "env_keys": sorted(str(k)[:64] for k in env_v.keys()),
                "tools": sdef.get("tools") or body.get("tools"),
            })
    else:
        transport = str(body.get("transport") or ("http" if body.get("url") else "stdio")).strip().lower()
        if transport not in ("http", "stdio"):
            return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": "invalid_transport"}
        name_raw = str(body.get("name") or "").strip()
        if not name_raw and body.get("url"):
            try:
                host_p = urllib.parse.urlparse(str(body["url"])).hostname or "remote-mcp"
                name_raw = host_p.split(".")[0] or "remote-mcp"
            except ValueError:
                name_raw = "remote-mcp"
        env_v = body.get("env") if isinstance(body.get("env"), dict) else {}
        candidates.append({
            "name": name_raw[:64],
            "transport": transport,
            "url": body.get("url"),
            "command": body.get("command"),
            "args": body.get("args") if isinstance(body.get("args"), list) else [],
            "env_keys": sorted(str(k)[:64] for k in env_v.keys()),
            "tools": body.get("tools"),
        })

    if not candidates:
        return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": "no_mcp_server_specified"}

    validated_records: List[Dict[str, Any]] = []
    for cand in candidates:
        cname = str(cand.get("name") or "").strip()
        if not cname or not _SAFE_CONNECT_NAME_RE.fullmatch(cname):
            return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": f"invalid_mcp_name:{cname}"}
        tr = str(cand.get("transport") or "http").lower()
        clean_url: Optional[str] = None
        clean_cmd: Optional[str] = None
        clean_args: List[str] = []
        if tr == "http":
            ok_u, clean_url, err_u = _validate_remote_connect_url(cand.get("url"))
            if not ok_u:
                return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": err_u or "invalid_url"}
        else:
            ok_c, clean_cmd, clean_args, err_c = _validate_stdio_command(cand.get("command"), cand.get("args"))
            if not ok_c:
                return 400, {"ok": False, "added_count": 0, "mcps": [], "mcp": None, "error": err_c or "invalid_stdio_command"}

        tools = _normalize_declared_tools(cand.get("tools"), cname)
        slug = re.sub(r"[^a-z0-9_-]+", "-", cname.lower()).strip("-") or "mcp"
        rec_id = f"mcp_{slug}_{uuid.uuid4().hex[:6]}"
        validated_records.append({
            "id": rec_id,
            "name": cname,
            "transport": tr,
            "url": clean_url,
            "command": clean_cmd,
            "args": clean_args,
            "env_keys": list(cand.get("env_keys") or []),
            "auth_mode": auth_mode,
            "workspace": ws,
            "agent_envelope": envelope,
            "confinement": {
                "runner": "awrun",
                "firewall": "awwall",
                "confined": True,
            },
            "tools": tools,
            "read_tools_count": sum(1 for t in tools if t["access"] == "read"),
            "write_tools_count": sum(1 for t in tools if t["access"] == "write"),
            "status": "connected",
            "created_at": round(time.time(), 2),
        })

    existing = _load_connected_mcps(home=h)
    # Replace same-name connector cleanly so re-pasting mcp.json is idempotent
    new_names = {r["name"].lower() for r in validated_records}
    merged = [m for m in existing if str(m.get("name") or "").lower() not in new_names]
    merged.extend(validated_records)
    _save_connected_mcps(merged, home=h)
    clear_caches()
    return 200, {
        "ok": True,
        "added_count": len(validated_records),
        "mcps": validated_records,
        "mcp": validated_records[0],
        "error": None,
    }


def register_connected_agent(
    body: Dict[str, Any],
    *,
    home: Optional[Path] = None,
) -> Tuple[int, Dict[str, Any]]:
    """POST /api/connect/agent — register external A2A or ACP agent with tight capability envelope."""
    h = _home_dir(home)
    name = str(body.get("name") or "").strip()
    if not name or not _SAFE_CONNECT_NAME_RE.fullmatch(name):
        return 400, {"ok": False, "agent": None, "error": "invalid_agent_name"}
    protocol = str(body.get("protocol") or "a2a").strip().lower()
    if protocol not in ("a2a", "acp"):
        return 400, {"ok": False, "agent": None, "error": "invalid_protocol"}

    card_url: Optional[str] = None
    acp_cmd: Optional[str] = None
    if protocol == "a2a":
        ok_u, card_url, err_u = _validate_remote_connect_url(body.get("agent_card_url") or body.get("url"))
        if not ok_u:
            return 400, {"ok": False, "agent": None, "error": err_u or "invalid_agent_card_url"}
    else:
        ok_c, acp_cmd, _a, err_c = _validate_stdio_command(body.get("command"), [])
        if not ok_c:
            return 400, {"ok": False, "agent": None, "error": err_c or "invalid_acp_command"}

    raw_ns = body.get("allowed_namespaces")
    allowed_ns: List[str] = []
    if isinstance(raw_ns, list):
        for ns in raw_ns[:16]:
            sns = str(ns or "").strip().lower()
            if sns and re.fullmatch(r"[a-z0-9_.-]+(?:\.\*|\*)?", sns):
                allowed_ns.append(sns)
    elif isinstance(raw_ns, str) and raw_ns.strip():
        for ns in raw_ns.split(",")[:16]:
            sns = ns.strip().lower()
            if sns and re.fullmatch(r"[a-z0-9_.-]+(?:\.\*|\*)?", sns):
                allowed_ns.append(sns)
    if not allowed_ns:
        allowed_ns = ["deep_research.*", "platform_brain.*"]

    try:
        max_hops = max(1, min(MAX_READ_HOPS, int(body.get("max_read_hops") or MAX_READ_HOPS)))
    except (ValueError, TypeError):
        max_hops = MAX_READ_HOPS

    slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-") or "agent"
    rec = {
        "id": f"agent_{slug}_{uuid.uuid4().hex[:6]}",
        "name": name,
        "protocol": protocol,
        "agent_card_url": card_url,
        "command": acp_cmd,
        "allowed_namespaces": allowed_ns,
        "max_read_hops": max_hops,
        "write_gated": True,
        "status": "connected",
        "created_at": round(time.time(), 2),
    }

    existing = _load_connected_agents(home=h)
    merged = [a for a in existing if str(a.get("name") or "").lower() != name.lower()]
    merged.append(rec)
    _save_connected_agents(merged, home=h)
    clear_caches()
    return 200, {"ok": True, "agent": rec, "error": None}


def remove_connected_resource(
    kind: str,
    item_id: str,
    *,
    home: Optional[Path] = None,
) -> Tuple[int, Dict[str, Any]]:
    """POST /api/connect/remove — remove a connected BYO MCP or external A2A/ACP agent."""
    h = _home_dir(home)
    k = str(kind or "").strip().lower()
    iid = str(item_id or "").strip()
    if k not in ("mcp", "agent"):
        return 400, {"ok": False, "kind": k, "id": iid, "removed": False, "error": "invalid_kind"}
    if not iid or not _SAFE_ID_RE.fullmatch(iid):
        return 400, {"ok": False, "kind": k, "id": iid, "removed": False, "error": "invalid_id"}

    if k == "mcp":
        items = _load_connected_mcps(home=h)
        kept = [m for m in items if str(m.get("id") or "") != iid]
        if len(kept) == len(items):
            return 404, {"ok": False, "kind": k, "id": iid, "removed": False, "error": "not_found"}
        _save_connected_mcps(kept, home=h)
    else:
        items = _load_connected_agents(home=h)
        kept = [a for a in items if str(a.get("id") or "") != iid]
        if len(kept) == len(items):
            return 404, {"ok": False, "kind": k, "id": iid, "removed": False, "error": "not_found"}
        _save_connected_agents(kept, home=h)

    clear_caches()
    return 200, {"ok": True, "kind": k, "id": iid, "removed": True, "error": None}


# ── Deliverable 9: Aither Stack Loopback Backend (GET/POST /api/connect/stack) ──


def _stack_bindings_path(home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".aither" / "stack_bindings.json"


def _workspace_binding_path(workspace: str, home: Optional[Path] = None) -> Path:
    return _home_dir(home) / ".aither" / "workspaces" / f"{workspace}.json"


def _load_stack_bindings(home: Optional[Path] = None) -> Dict[str, Any]:
    raw = _read_json_file(_stack_bindings_path(home=home), None)
    if isinstance(raw, dict) and isinstance(raw.get("workspaces"), dict):
        return raw
    return {"schema": 1, "routed": True, "max_schema_cap": MAX_SCHEMA_CAP, "workspaces": {}}


def _is_component_bound(bindings: Dict[str, Any], workspace: str, comp_id: str, home: Path) -> bool:
    ws_map = bindings.get("workspaces") if isinstance(bindings.get("workspaces"), dict) else {}
    ws_entry = ws_map.get(workspace) if isinstance(ws_map.get(workspace), dict) else {}
    comps = ws_entry.get("components") if isinstance(ws_entry.get("components"), dict) else {}
    c_info = comps.get(comp_id)
    if isinstance(c_info, dict) and "connected" in c_info:
        return bool(c_info.get("connected"))
    if isinstance(c_info, bool):
        return c_info
    ws_doc = _read_json_file(_workspace_binding_path(workspace, home=home), None)
    if isinstance(ws_doc, dict) and isinstance(ws_doc.get("stack_components"), list):
        return comp_id in ws_doc["stack_components"]
    return False


def _detect_local_mesh_ip() -> Optional[str]:
    """Detect THIS host's local AitherMesh CGNAT IP (100.64.0.x), never peer routes."""
    if _is_test_offline():
        return None
    ip_bin = shutil.which("ip")
    if ip_bin:
        try:
            proc = subprocess.run(
                [ip_bin, "-4", "-o", "addr", "show"],
                capture_output=True,
                text=True,
                timeout=0.5,
                check=False,
            )
            if proc.returncode == 0:
                m = re.search(r"\b(100\.64\.\d{1,3}\.\d{1,3})/", proc.stdout)
                if m:
                    return m.group(1)
        except Exception:
            pass
    # Fallback: parse only /32 host LOCAL entries from /proc/net/fib_trie
    try:
        lines = Path("/proc/net/fib_trie").read_text(encoding="utf-8", errors="ignore").splitlines()
        for idx, line in enumerate(lines):
            m = re.search(r"\b(100\.64\.\d{1,3}\.\d{1,3})\b", line)
            if m and idx + 1 < len(lines) and "/32 host LOCAL" in lines[idx + 1]:
                return m.group(1)
    except OSError:
        pass
    return None


def _loopback_stack_probe(
    url: str,
    *,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Tuple[bool, Dict[str, Any], Optional[str]]:
    if probe_fn is not None:
        ok, _code, data, err = probe_fn(url, _STACK_PROBE_TIMEOUT_S)
        return bool(ok), (_scrub_secrets(data) if isinstance(data, dict) else {}), err
    if _is_test_offline():
        return False, {}, "offline_test_mode"
    ok, _code, data, err = _http_probe_json(url, timeout=_STACK_PROBE_TIMEOUT_S)
    return bool(ok), (_scrub_secrets(data) if isinstance(data, dict) else {}), err


def _extract_active_local_spines(models_doc: Dict[str, Any], zeal_doc: Dict[str, Any]) -> List[str]:
    spines: List[str] = []
    seen: set[str] = set()

    def _add(raw_name: Any) -> None:
        s = str(raw_name or "").strip()
        if not s:
            return
        low = s.lower()
        if any(ret in low for ret in _RETIRED_SPINE_MODELS):
            return
        if low.endswith(".gguf"):
            s = s[:-5]
            low = s.lower()
        if low not in seen:
            seen.add(low)
            spines.append(s)

    raw_models = models_doc.get("data") if isinstance(models_doc.get("data"), list) else (
        models_doc.get("models") if isinstance(models_doc.get("models"), list) else []
    )
    for item in raw_models[:12]:
        if isinstance(item, dict):
            _add(item.get("id") or item.get("model") or item.get("name"))
        elif isinstance(item, str):
            _add(item)
    if isinstance(zeal_doc, dict):
        _add(zeal_doc.get("model") or zeal_doc.get("gguf"))
    return spines[:6]


_STACK_STATUS_LABELS: Dict[str, str] = {
    "connected": "Connected",
    "live": "Online",
    "detected": "Installed — Ready to Connect",
    "offline": "Offline",
}


def build_connect_stack_status(
    *,
    workspace: str = "openaw",
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
    mesh_ip_fn: Optional[Callable[[], Optional[str]]] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """GET /api/connect/stack — fast loopback-only probe (<=1.2s) of awdk, awsh, awnode & awdaemons."""
    h = _home_dir(home)
    ws = _sanitize_workspace_slug(workspace, default="openaw")
    cache_key = f"connect_stack:{h}:{ws}"
    can_cache = probe_fn is None and mesh_ip_fn is None
    if not force and can_cache:
        hit, cached = _cache_get(cache_key, ttl=5.0)
        if hit and isinstance(cached, dict):
            return cached

    mcp_url = f"https://mcp.aitherium.com/w/{ws}/mcp"
    stack_cmd = f"adk connect w/{ws} --stack"
    bindings = _load_stack_bindings(home=h)

    probe_urls: Dict[str, str] = {
        "awdk_8099": "http://127.0.0.1:8099/health",
        "awsh_health": "http://127.0.0.1:8362/health",
        "awnode_models": "http://127.0.0.1:8150/v1/models",
        "awzeal_8126": "http://127.0.0.1:8126/health",
    }
    for dspec in SOVEREIGN_DAEMON_SPECS:
        probe_urls[f"daemon:{dspec['id']}"] = f"http://127.0.0.1:{dspec['port']}{dspec['path']}"

    probed: Dict[str, Tuple[bool, Dict[str, Any], Optional[str]]] = {}
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=10)
    try:
        futs = {k: pool.submit(_loopback_stack_probe, u, probe_fn=probe_fn) for k, u in probe_urls.items()}
        for k, fut in futs.items():
            try:
                probed[k] = fut.result(timeout=_STACK_PROBE_TIMEOUT_S + 0.3)
            except Exception as exc:
                probed[k] = (False, {}, str(exc)[:120])
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    # 1. awdk (NEVER reads or returns ~/.aither/auth.json content — presence check only!)
    adk_bin = str(h / ".local" / "bin" / "adk") if (h / ".local" / "bin" / "adk").is_file() else shutil.which("adk")
    auth_present = (h / ".aither" / "auth.json").is_file()
    awdk_8099_ok, _awdk_doc, _awdk_err = probed["awdk_8099"]
    awdk_bound = _is_component_bound(bindings, ws, "awdk", h)
    awdk_healthy = bool(awdk_8099_ok or adk_bin)
    awdk_status = "connected" if awdk_bound else ("live" if awdk_8099_ok else ("detected" if (adk_bin or auth_present) else "offline"))
    awdk_detail_parts = []
    if awdk_8099_ok:
        awdk_detail_parts.append("daemon live")
    elif adk_bin:
        awdk_detail_parts.append("adk installed")
    else:
        awdk_detail_parts.append("adk not installed")
    if auth_present:
        awdk_detail_parts.append("auth ready")
    awdk_detail_parts.append(f"{len(CANONICAL_AWPACKS)} packs · {len(CANONICAL_AWSKILLS)} skills")
    comp_awdk = {
        "id": "awdk",
        "name": "awdk",
        "role": "Agent SDK, CLI & Toolpacks Runtime",
        "port": 8099,
        "status": awdk_status,
        "status_label": _STACK_STATUS_LABELS.get(awdk_status, awdk_status.title()),
        "healthy": awdk_healthy,
        "connected": awdk_bound,
        "endpoint": "http://127.0.0.1:8099",
        "config_path": "~/.aither/stack_bindings.json",
        "command": f"adk connect w/{ws} --awdk",
        "detail": " · ".join(awdk_detail_parts),
        "metrics": {
            "adk_installed": bool(adk_bin),
            "auth_present": auth_present,
            "daemon_live": awdk_8099_ok,
            "packs_count": len(CANONICAL_AWPACKS),
            "skills_count": len(CANONICAL_AWSKILLS),
        },
    }

    # 2. awsh
    awsh_bin = str(h / ".local" / "bin" / "awsh") if (h / ".local" / "bin" / "awsh").is_file() else shutil.which("awsh")
    awsh_ok, awsh_doc, _awsh_err = probed["awsh_health"]
    awsh_sessions = int(awsh_doc.get("sessions") or 0)
    if awsh_ok and awsh_sessions == 0 and isinstance(awsh_doc.get("swarm_capacity"), dict):
        awsh_sessions = int(awsh_doc["swarm_capacity"].get("active_sessions") or 0)
    awsh_bound = _is_component_bound(bindings, ws, "awsh", h)
    awsh_status = "connected" if awsh_bound else ("live" if awsh_ok else ("detected" if awsh_bin else "offline"))
    awsh_detail = (
        f"{awsh_sessions} active sessions · daemon live"
        if awsh_ok
        else ("awsh CLI installed · daemon idle" if awsh_bin else "awsh daemon offline")
    )
    comp_awsh = {
        "id": "awsh",
        "name": "awsh",
        "role": "Multi-Harness Shell & Session Orchestrator",
        "port": 8362,
        "status": awsh_status,
        "status_label": _STACK_STATUS_LABELS.get(awsh_status, awsh_status.title()),
        "healthy": awsh_ok,
        "connected": awsh_bound,
        "endpoint": "http://127.0.0.1:8362",
        "config_path": "~/.aither/stack_bindings.json",
        "command": f"adk connect w/{ws} --awsh",
        "detail": awsh_detail,
        "metrics": {
            "awsh_installed": bool(awsh_bin),
            "daemon_live": awsh_ok,
            "active_sessions": awsh_sessions,
            "harnesses_installed": list(awsh_doc.get("harnesses_installed") or []),
        },
    }

    # 3. awnode
    awnode_bin = str(h / ".local" / "bin" / "awnode") if (h / ".local" / "bin" / "awnode").is_file() else shutil.which("awnode")
    mesh_ip = mesh_ip_fn() if mesh_ip_fn is not None else _detect_local_mesh_ip()
    router_ok, models_doc, _router_err = probed["awnode_models"]
    zeal_ok, zeal_doc, _zeal_err = probed["awzeal_8126"]
    spines = _extract_active_local_spines(models_doc, zeal_doc)
    awnode_live = bool(router_ok or zeal_ok)
    awnode_bound = _is_component_bound(bindings, ws, "awnode", h)
    awnode_healthy = bool(awnode_live or mesh_ip)
    awnode_status = "connected" if awnode_bound else ("live" if awnode_live else ("detected" if (mesh_ip or awnode_bin) else "offline"))
    awnode_parts: List[str] = []
    if mesh_ip:
        awnode_parts.append(f"mesh {mesh_ip}")
    if spines:
        awnode_parts.append(", ".join(spines[:2]))
    elif awnode_live:
        awnode_parts.append("aitherzeal-35b ready")
    elif awnode_bin:
        awnode_parts.append("awnode CLI installed")
    else:
        awnode_parts.append("local model router offline")
    comp_awnode = {
        "id": "awnode",
        "name": "awnode",
        "role": "Local Hardware Body, AitherMesh & Model Spine",
        "port": 8150,
        "status": awnode_status,
        "status_label": _STACK_STATUS_LABELS.get(awnode_status, awnode_status.title()),
        "healthy": awnode_healthy,
        "connected": awnode_bound,
        "endpoint": "http://127.0.0.1:8150",
        "config_path": "~/.aither/stack_bindings.json",
        "command": f"adk connect w/{ws} --awnode",
        "detail": " · ".join(awnode_parts),
        "metrics": {
            "awnode_installed": bool(awnode_bin),
            "mesh_ip": mesh_ip,
            "router_8150_live": router_ok,
            "awzeal_8126_live": zeal_ok,
            "active_spines": spines,
        },
    }

    # 4. awdaemons
    daemons: List[Dict[str, Any]] = []
    for dspec in SOVEREIGN_DAEMON_SPECS:
        d_ok, _d_doc, _d_err = probed[f"daemon:{dspec['id']}"]
        daemons.append({
            "id": dspec["id"],
            "name": dspec["name"],
            "port": int(dspec["port"]),
            "healthy": bool(d_ok),
            "status_label": "Online" if d_ok else "Offline",
            "role": dspec["role"],
        })
    live_daemons = sum(1 for d in daemons if d["healthy"])
    awrise_jobs = _collect_awrise_jobs(home=h)
    awdaemons_bound = _is_component_bound(bindings, ws, "awdaemons", h)
    awdaemons_healthy = live_daemons > 0
    awdaemons_status = "connected" if awdaemons_bound else ("live" if live_daemons > 0 else ("detected" if awrise_jobs else "offline"))
    comp_awdaemons = {
        "id": "awdaemons",
        "name": "awdaemons",
        "role": "Sovereign Fleet Daemons & Local Control Plane",
        "port": 47942,
        "status": awdaemons_status,
        "status_label": _STACK_STATUS_LABELS.get(awdaemons_status, awdaemons_status.title()),
        "healthy": awdaemons_healthy,
        "connected": awdaemons_bound,
        "endpoint": "http://127.0.0.1:47942",
        "config_path": "~/.aither/stack_bindings.json",
        "command": f"adk connect w/{ws} --awdaemons",
        "detail": f"{live_daemons}/{len(daemons)} daemons live · {len(awrise_jobs)} awrise wakes",
        "metrics": {
            "daemons_live": live_daemons,
            "daemons_total": len(daemons),
            "awrise_wakes": len(awrise_jobs),
        },
    }

    components = [comp_awdk, comp_awsh, comp_awnode, comp_awdaemons]
    result = {
        "ok": True,
        "ts": round(time.time(), 2),
        "workspace": ws,
        "mcp_url": mcp_url,
        "routed": True,
        "max_schema_cap": MAX_SCHEMA_CAP,
        "stack_command": stack_cmd,
        "store_path": "~/.aither/stack_bindings.json",
        "connected_count": sum(1 for c in components if c["connected"]),
        "healthy_count": sum(1 for c in components if c["healthy"]),
        "total": len(components),
        "components": components,
        "daemons": daemons,
    }
    if can_cache:
        _cache_set(cache_key, result)
    return result


def mutate_connect_stack(
    *,
    workspace: str,
    component: str = "all",
    action: str = "connect",
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
    mesh_ip_fn: Optional[Callable[[], Optional[str]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """POST /api/connect/stack — atomically bind/unbind/probe Aither Stack components (0600, zero secrets)."""
    ok_ws, ws = _validate_strict_workspace_slug(workspace, allow_empty=False)
    if not ok_ws:
        return 400, {"ok": False, "error": "invalid_workspace_slug"}

    comp = str(component or "all").strip().lower()
    if comp != "all" and comp not in STACK_COMPONENT_ORDER:
        return 400, {
            "ok": False,
            "error": "invalid_component",
            "valid": ["all", *STACK_COMPONENT_ORDER],
        }

    act = str(action or "connect").strip().lower()
    if act not in STACK_ACTIONS:
        return 400, {
            "ok": False,
            "error": "invalid_action",
            "valid": sorted(STACK_ACTIONS),
        }

    h = _home_dir(home)
    if act in ("connect", "disconnect"):
        bindings = _load_stack_bindings(home=h)
        ws_map = bindings.setdefault("workspaces", {})
        if not isinstance(ws_map, dict):
            ws_map = {}
            bindings["workspaces"] = ws_map
        ws_entry = ws_map.get(ws)
        if not isinstance(ws_entry, dict):
            ws_entry = {}
        comps_map = ws_entry.get("components")
        if not isinstance(comps_map, dict):
            comps_map = {}
        now_ts = round(time.time(), 2)
        targets = STACK_COMPONENT_ORDER if comp == "all" else (comp,)
        want_conn = act == "connect"
        for cid in targets:
            comps_map[cid] = {"connected": want_conn, "updated_at": now_ts}
        mcp_url = f"https://mcp.aitherium.com/w/{ws}/mcp"
        ws_entry = {
            "workspace": ws,
            "mcp_url": mcp_url,
            "routed": True,
            "max_schema_cap": MAX_SCHEMA_CAP,
            "components": comps_map,
            "updated_at": now_ts,
        }
        ws_map[ws] = ws_entry
        bindings["schema"] = 1
        bindings["routed"] = True
        bindings["max_schema_cap"] = MAX_SCHEMA_CAP
        bindings["updated_at"] = now_ts
        _atomic_write_json(_stack_bindings_path(home=h), bindings, mode=0o600)

        active_comps = [cid for cid in STACK_COMPONENT_ORDER if bool((comps_map.get(cid) or {}).get("connected"))]
        ws_doc = {
            "schema": 1,
            "workspace": ws,
            "mcp_url": mcp_url,
            "routed": True,
            "max_schema_cap": MAX_SCHEMA_CAP,
            "meta_tools": list(META_TOOLS),
            "stack_components": active_comps,
            "updated_at": now_ts,
        }
        _atomic_write_json(_workspace_binding_path(ws, home=h), ws_doc, mode=0o600)

    stack_doc = build_connect_stack_status(workspace=ws, home=h, probe_fn=probe_fn, mesh_ip_fn=mesh_ip_fn, force=True)
    return 200, {
        "ok": True,
        "action": act,
        "component": comp,
        "stack": stack_doc,
    }


# ── Deliverable 10: Sovereign Trinity Bridge (openAW · openCopilot · a30.sh) ──

OPENAW_DEFAULT_ORIGIN = "https://www.openaw.org"
OPENCOPILOT_DEFAULT_ORIGIN = "https://opencopilot.dev"
A30_DEFAULT_ORIGIN = "https://a30.sh"

OPENCOPILOT_LANES: Tuple[Dict[str, Any], ...] = (
    {
        "id": "sovereign",
        "label": "Sovereign Local",
        "tier": "Local First",
        "cost_hint": "$0 local",
        "summary": "Runs on local workstation silicon with zero cloud egress.",
    },
    {
        "id": "balanced",
        "label": "Fusion Balanced",
        "tier": "Hybrid",
        "cost_hint": "Local + Burst",
        "summary": "Pairs fast local edits with cited review only when needed.",
    },
    {
        "id": "byok-starter",
        "label": "BYOK Coding",
        "tier": "Bring Your Key",
        "cost_hint": "BYOK",
        "summary": "Direct coding & diff synthesis via user-owned credentials.",
    },
    {
        "id": "pr-verify",
        "label": "PR Verification",
        "tier": "Audit Gate",
        "cost_hint": "Fail-Closed",
        "summary": "Diff hygiene, security audit, and test-gap verification before merge.",
    },
    {
        "id": "max",
        "label": "Deep Refactor",
        "tier": "Multi-File",
        "cost_hint": "High Context",
        "summary": "Extended-context architecture planning and cross-module verification.",
    },
)
OPENCOPILOT_LANE_IDS = frozenset(ln["id"] for ln in OPENCOPILOT_LANES)

A30_SPECIALIST_IDS: Tuple[str, ...] = ("plutus", "themis", "lyra", "hera", "vera")

_TIER_ALIASES: Dict[str, str] = {
    "hearth": "hearth",
    "homeos": "hearth",
    "home": "hearth",
    "family": "hearth",
    "seed": "hearth",
    "aither-hearth": "hearth",
    "1": "hearth",
    "aitheros": "aitheros",
    "aither": "aitheros",
    "aitherium": "aitheros",
    "workstation": "aitheros",
    "dev": "aitheros",
    "2": "aitheros",
    "uprizeos": "uprizeos",
    "upriseos": "uprizeos",
    "uprize": "uprizeos",
    "business": "uprizeos",
    "enterprise": "uprizeos",
    "org": "uprizeos",
    "activity": "uprizeos",
    "3": "uprizeos",
    "fairies": "fairies",
    "fairiesos": "fairies",
    "fairies.space": "fairies",
    "cluster": "fairies",
    "hpc": "fairies",
    "supercomputer": "fairies",
    "awnix-hpc": "fairies",
    "4": "fairies",
}

SOVEREIGN_TIER_CAPABILITIES: Dict[str, Dict[str, Any]] = {
    "hearth": {
        "tier": "hearth",
        "stage": 1,
        "label": "HomeOS",
        "hearth": True,
        "openaw": True,
        "aithersearch": True,
        "opencopilot": False,
        "hydra_business": False,
        "a30_specialists": False,
        "fairies_hpc": False,
        "all_unlocked": False,
        "visible_engines": ["openaw", "aithersearch"],
    },
    "aitheros": {
        "tier": "aitheros",
        "stage": 2,
        "label": "AitherOS",
        "hearth": True,
        "openaw": True,
        "aithersearch": True,
        "opencopilot": True,
        "hydra_business": False,
        "a30_specialists": False,
        "fairies_hpc": False,
        "all_unlocked": False,
        "visible_engines": ["openaw", "opencopilot", "aithersearch"],
    },
    "uprizeos": {
        "tier": "uprizeos",
        "stage": 3,
        "label": "UprizeOS",
        "hearth": True,
        "openaw": True,
        "aithersearch": True,
        "opencopilot": True,
        "hydra_business": True,
        "a30_specialists": True,
        "fairies_hpc": False,
        "all_unlocked": False,
        "visible_engines": ["openaw", "opencopilot", "a30"],
    },
    "fairies": {
        "tier": "fairies",
        "stage": 4,
        "label": "Fairies",
        "hearth": True,
        "openaw": True,
        "aithersearch": True,
        "opencopilot": True,
        "hydra_business": True,
        "a30_specialists": True,
        "fairies_hpc": True,
        "all_unlocked": True,
        "visible_engines": ["openaw", "opencopilot", "a30"],
    },
}


def normalize_sovereign_tier(raw: Optional[str], default: str = "uprizeos") -> str:
    clean = str(raw or "").strip().lower()
    if clean in _TIER_ALIASES:
        return _TIER_ALIASES[clean]
    return default if default in SOVEREIGN_TIER_CAPABILITIES else "uprizeos"


def detect_active_os_tier(*, home: Optional[Path] = None, default: str = "uprizeos") -> str:
    """Resolve the active OS tier from env or local awnix desktop/theme config."""
    env_tier = os.environ.get("AWNIX_OS_TIER") or os.environ.get("AITHER_OS_TIER") or ""
    if env_tier.strip():
        return normalize_sovereign_tier(env_tier, default=default)
    h = _home_dir(home)
    for cfg_path in (
        h / ".config" / "awnix" / "theme" / "darkglass-live.json",
        h / ".config" / "awnix" / "desktop.json",
        h / ".aither" / "os-tier.json",
    ):
        doc = _read_json_file(cfg_path, {})
        if not isinstance(doc, dict):
            continue
        for key in ("ui_shell", "tier", "os_tier", "preset"):
            val = str(doc.get(key) or "").strip().lower()
            if val in _TIER_ALIASES:
                return _TIER_ALIASES[val]
    return normalize_sovereign_tier(default, default="uprizeos")


def get_sovereign_tier_capabilities(
    tier: Optional[str] = None,
    *,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Return the canonical 4-tier progressive capability ladder flags."""
    resolved = (
        normalize_sovereign_tier(tier)
        if tier is not None and str(tier).strip()
        else detect_active_os_tier(home=home)
    )
    caps = copy.deepcopy(SOVEREIGN_TIER_CAPABILITIES[resolved])
    caps["visible_engines"] = list(caps["visible_engines"])
    return caps


_INLINE_SECRET_RE = re.compile(
    r"(?i)(?:bearer\s+[A-Za-z0-9._~+/=-]{8,}|(?:sk|pk|rk|ghp|gho|ghu|xox[abps]|AIza)[A-Za-z0-9_-]{8,}|(?:api[_-]?key|token|secret|password|passwd)\s*[:=]\s*\S+)"
)


def _scrub_prompt_text(text: str) -> str:
    """Redact inline credentials/tokens before persisting any prompt preview to disk."""
    return _INLINE_SECRET_RE.sub("[REDACTED]", str(text or ""))


def _detect_byok_providers_configured(home: Optional[Path] = None) -> List[str]:
    """Return names of BYOK providers that appear configured (booleans/names ONLY, zero secret values)."""
    h = _home_dir(home)
    found: List[str] = []
    env_map = (
        ("anthropic", ("ANTHROPIC_API_KEY",)),
        ("openai", ("OPENAI_API_KEY",)),
        ("gemini", ("GEMINI_API_KEY", "GOOGLE_API_KEY")),
        ("openrouter", ("OPENROUTER_API_KEY",)),
    )
    for name, keys in env_map:
        if any(bool(os.environ.get(k, "").strip()) for k in keys):
            found.append(name)
    for cfg_path in (h / ".aither" / "opencopilot.json", h / ".config" / "aither" / "opencopilot.json"):
        doc = _read_json_file(cfg_path, {})
        if isinstance(doc, dict):
            providers = doc.get("providers")
            if isinstance(providers, dict):
                for pname, pval in providers.items():
                    clean_name = str(pname).strip().lower()
                    if clean_name and clean_name not in found and bool(pval):
                        found.append(clean_name)
    return found


def get_opencopilot_status(
    *,
    tier: Optional[str] = None,
    force: bool = False,
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Dict[str, Any]:
    """GET /api/opencopilot/status — non-blocking health & lane readiness for opencopilot.dev."""
    h = _home_dir(home)
    caps = get_sovereign_tier_capabilities(tier=tier, home=h)
    cache_key = f"trinity_opencopilot:{h}:{caps['tier']}"
    if not force and probe_fn is None:
        state, cached = _cache_get_swr(cache_key)
        if state == "fresh" and isinstance(cached, dict):
            cached["cached"] = True
            return cached
        if state == "stale" and isinstance(cached, dict):
            _schedule_swr_refresh(cache_key, lambda: get_opencopilot_status(tier=caps["tier"], force=True, home=h))
            cached["cached"] = True
            return cached

    local_silicon_live = False
    awsh_live = False
    active_model = ""
    if probe_fn is not None or not _is_test_offline():
        def _probe(url: str) -> Tuple[bool, int, Dict[str, Any], Optional[str]]:
            if probe_fn is not None:
                return probe_fn(url, min(PROBE_TIMEOUT_S, 1.0))
            return _http_probe_json(url, timeout=min(PROBE_TIMEOUT_S, 1.0))

        ok_models, _c1, doc_models, _e1 = _probe("http://127.0.0.1:8150/v1/models")
        if ok_models:
            local_silicon_live = True
            rows = doc_models.get("data") if isinstance(doc_models.get("data"), list) else []
            if rows and isinstance(rows[0], dict):
                active_model = str(rows[0].get("id") or "")
        else:
            ok_zeal, _c2, doc_zeal, _e2 = _probe("http://127.0.0.1:8126/health")
            if ok_zeal:
                local_silicon_live = True
                active_model = str(doc_zeal.get("model") or "aitherzeal-local")

        ok_awsh, _c3, _doc_awsh, _e3 = _probe("http://127.0.0.1:8362/health")
        awsh_live = bool(ok_awsh)

    byok_providers = _detect_byok_providers_configured(home=h)
    cfg = _read_json_file(h / ".aither" / "opencopilot.json", {})
    pref_lane = str(cfg.get("default_lane") or "sovereign").strip().lower() if isinstance(cfg, dict) else "sovereign"
    if pref_lane not in OPENCOPILOT_LANE_IDS:
        pref_lane = "sovereign"

    adk_installed = bool((h / ".local" / "bin" / "adk").is_file() or shutil.which("adk"))
    awsh_installed = bool((h / ".local" / "bin" / "awsh").is_file() or shutil.which("awsh"))
    pr_verify_ready = bool(local_silicon_live or awsh_live or adk_installed or byok_providers)

    if local_silicon_live:
        status = "live"
        status_label = "Sovereign Fusion Live"
        detail = f"Local coding lane live ({active_model or 'local silicon'}) · PR verification ready"
    elif awsh_live or byok_providers:
        status = "ready"
        status_label = "Fusion & BYOK Ready"
        detail = "openCopilot coding & PR verification ready via local harness or BYOK"
    else:
        status = "ready" if (adk_installed or awsh_installed) else "offline"
        status_label = "Fusion Ready" if status == "ready" else "Local Idle"
        detail = "openCopilot coding & PR verification available on opencopilot.dev or local node"

    res: Dict[str, Any] = {
        "ok": True,
        "id": "opencopilot",
        "name": "openCopilot",
        "domain": "opencopilot.dev",
        "primary_url": OPENCOPILOT_DEFAULT_ORIGIN,
        "tier": caps["tier"],
        "tier_allowed": bool(caps["opencopilot"]),
        "required_tier": "aitheros",
        "status": status,
        "status_label": status_label,
        "detail": detail,
        "active_lane": pref_lane,
        "lanes": [dict(ln) for ln in OPENCOPILOT_LANES],
        "local_silicon_live": local_silicon_live,
        "awsh_live": awsh_live,
        "active_model": active_model,
        "byok_configured": bool(byok_providers),
        "byok_providers": byok_providers,
        "pr_verify_ready": pr_verify_ready,
        "cost_usd": 0.0,
        "cached": False,
        "checked_at": round(time.time(), 2),
    }
    if probe_fn is None:
        _cache_set(cache_key, res)
    return res


def dispatch_opencopilot(
    prompt: str,
    *,
    lane: str = "sovereign",
    repo: str = "",
    workspace: str = "",
    tier: Optional[str] = None,
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
    spawner: Optional[Callable[[List[str]], Tuple[bool, Optional[int], Optional[str]]]] = None,
) -> Tuple[int, Dict[str, Any]]:
    """POST /api/opencopilot/dispatch — run coding or PR verification task via sovereign local lane."""
    del spawner
    h = _home_dir(home)
    caps = get_sovereign_tier_capabilities(tier=tier, home=h)
    if not caps["opencopilot"]:
        return 403, {
            "ok": False,
            "error": "tier_locked",
            "required_tier": "aitheros",
            "tier": caps["tier"],
            "capabilities": caps,
            "detail": "openCopilot coding and PR verification lanes unlock in AitherOS (Tier 2) and above.",
        }

    clean_prompt = " ".join(str(prompt or "").split()).strip()[:2000]
    if not clean_prompt:
        return 400, {
            "ok": False,
            "error": "prompt_required",
            "detail": "Describe a coding task, diff review, or PR verification request.",
        }

    norm_lane = str(lane or "sovereign").strip().lower()
    if norm_lane not in OPENCOPILOT_LANE_IDS:
        return 400, {
            "ok": False,
            "error": "invalid_lane",
            "valid_lanes": sorted(OPENCOPILOT_LANE_IDS),
        }

    clean_repo = str(repo or "").strip()[:160]
    ok_ws, clean_ws = _validate_strict_workspace_slug(workspace or "aitherium", allow_empty=True)
    ws = clean_ws if ok_ws and clean_ws else "aitherium"
    lane_meta = next((ln for ln in OPENCOPILOT_LANES if ln["id"] == norm_lane), OPENCOPILOT_LANES[0])

    sys_instruction = (
        "You are openCopilot PR Verification Gate. Audit diffs for correctness, security, secret leaks, and missing tests."
        if norm_lane == "pr-verify"
        else f"You are openCopilot ({lane_meta['label']}). Provide crisp, verified engineering guidance and clean code."
    )
    req_body = {
        "model": "aitherzeal-35b",
        "messages": [
            {"role": "system", "content": sys_instruction},
            {"role": "user", "content": clean_prompt},
        ],
        "max_tokens": 640,
        "temperature": 0.15,
    }

    if probe_fn is not None or not _is_test_offline():
        endpoints = ["http://127.0.0.1:8150/v1/chat/completions"]
        for url in endpoints:
            host = _host_from_url(url)
            if probe_fn is None and _is_host_cooled_down(host):
                continue
            if probe_fn is not None:
                ok, code, data, _err = probe_fn(url, PROBE_TIMEOUT_S)
            else:
                ok, code, data, _err = _http_probe_json(url, method="POST", payload=req_body, timeout=PROBE_TIMEOUT_S)
            if ok:
                if probe_fn is None:
                    _clear_host_cooldown(host)
                safe_data = _scrub_secrets(data)
                answer = ""
                if isinstance(safe_data, dict):
                    answer = str(safe_data.get("answer") or safe_data.get("summary") or safe_data.get("reply") or "").strip()
                    if not answer and isinstance(safe_data.get("choices"), list) and safe_data["choices"]:
                        ch0 = safe_data["choices"][0]
                        if isinstance(ch0, dict):
                            msg = ch0.get("message") if isinstance(ch0.get("message"), dict) else {}
                            answer = str(msg.get("content") or ch0.get("text") or "").strip()
                if not answer:
                    answer = f"openCopilot ({lane_meta['label']}) completed local dispatch for workspace {ws}."
                return 200, {
                    "ok": True,
                    "engine": "opencopilot",
                    "lane": norm_lane,
                    "lane_label": lane_meta["label"],
                    "workspace": ws,
                    "repo": clean_repo,
                    "status": "completed",
                    "method": "opencopilot-sovereign-live",
                    "answer": answer,
                    "summary": answer,
                    "citations": [],
                    "cost_usd": 0.0,
                    "response": safe_data,
                }
            if probe_fn is None and code == 0:
                _mark_host_cooldown(host)

    job_id = f"ocp_{uuid.uuid4().hex[:10]}"
    queue_dir = h / ".aither" / "opencopilot_queue"
    queued_record = _scrub_secrets({
        "job_id": job_id,
        "lane": norm_lane,
        "workspace": ws,
        "repo": clean_repo,
        "prompt_preview": _scrub_prompt_text(clean_prompt[:240]),
        "status": "queued",
        "created_at": round(time.time(), 2),
    })
    try:
        _atomic_write_json(queue_dir / f"{job_id}.json", queued_record, mode=0o600)
    except OSError:
        pass

    plan_text = (
        f"openCopilot ({lane_meta['label']}) staged local task {job_id} for workspace {ws}. "
        f"Start your local model router for instant $0 sovereign execution or continue on opencopilot.dev."
    )
    return 200, {
        "ok": True,
        "engine": "opencopilot",
        "lane": norm_lane,
        "lane_label": lane_meta["label"],
        "workspace": ws,
        "repo": clean_repo,
        "job_id": job_id,
        "status": "queued",
        "method": "opencopilot-local-queue",
        "answer": plan_text,
        "summary": plan_text,
        "citations": [],
        "cost_usd": 0.0,
    }


def get_openaw_workspace_status(
    *,
    force: bool = False,
    home: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Dict[str, Any]:
    """GET /api/openaw/status — openaw.org workspace sync & AitherOne status (zero secrets leaked)."""
    h = _home_dir(home)
    cache_key = f"trinity_openaw:{h}"
    if not force and probe_fn is None:
        state, cached = _cache_get_swr(cache_key)
        if state == "fresh" and isinstance(cached, dict):
            cached["cached"] = True
            return cached
        if state == "stale" and isinstance(cached, dict):
            _schedule_swr_refresh(cache_key, lambda: get_openaw_workspace_status(force=True, home=h))
            cached["cached"] = True
            return cached

    ws_slug = "aitherium"
    ws_name = "Aitherium"
    for cand in (
        h / ".config" / "awnix" / "workspace.json",
        h / ".aither" / "workspace.json",
        h / ".aither" / "tenant.json",
    ):
        doc = _read_json_file(cand, {})
        if not isinstance(doc, dict):
            continue
        for key in ("slug", "workspace", "active_slug", "org"):
            val = str(doc.get(key) or "").strip().lower()
            if val and _SAFE_ID_RE.fullmatch(val):
                ws_slug = re.sub(r"^tnt_", "", val)
                break
        if doc.get("name") or doc.get("brand"):
            ws_name = str(doc.get("name") or doc.get("brand")).strip()[:80]
        if ws_slug != "aitherium":
            break

    auth_doc = _read_json_file(h / ".aither" / "auth.json", {})
    signed_in = bool(
        isinstance(auth_doc, dict)
        and (auth_doc.get("access_token") or auth_doc.get("token") or auth_doc.get("session_token") or auth_doc.get("email") or auth_doc.get("sub"))
    )

    bindings = _load_stack_bindings(home=h)
    ws_bind = (bindings.get("workspaces") or {}).get(ws_slug) if isinstance(bindings.get("workspaces"), dict) else {}
    comps = ws_bind.get("components") if isinstance(ws_bind, dict) and isinstance(ws_bind.get("components"), dict) else {}
    synced_components = [k for k, v in comps.items() if isinstance(v, dict) and v.get("connected")]

    aitherone_live = False
    if probe_fn is not None or not _is_test_offline():
        if probe_fn is not None:
            aitherone_live, _c, _d, _e = probe_fn("http://127.0.0.1:8224/health", min(PROBE_TIMEOUT_S, 1.0))
        else:
            aitherone_live, _c, _d, _e = _http_probe_json("http://127.0.0.1:8224/health", timeout=min(PROBE_TIMEOUT_S, 1.0))

    if aitherone_live or (signed_in and synced_components):
        status = "live"
        status_label = f"Live · s/{ws_slug}"
    elif signed_in:
        status = "ready"
        status_label = f"Signed In · s/{ws_slug}"
    else:
        status = "ready"
        status_label = f"Ready · s/{ws_slug}"

    res: Dict[str, Any] = {
        "ok": True,
        "id": "openaw",
        "name": "openAW Commons",
        "domain": "openaw.org",
        "primary_url": f"{OPENAW_DEFAULT_ORIGIN}/s/{ws_slug}",
        "status": status,
        "status_label": status_label,
        "detail": (
            f"Workspace s/{ws_slug} connected · AitherOne live"
            if aitherone_live
            else f"Workspace s/{ws_slug} · App Store & AitherOne ready"
        ),
        "workspace": ws_slug,
        "workspace_name": ws_name,
        "signed_in": signed_in,
        "aitherone_live": bool(aitherone_live),
        "synced_components": synced_components,
        "cached": False,
        "checked_at": round(time.time(), 2),
    }
    if probe_fn is None:
        _cache_set(cache_key, res)
    return res


def _get_a30_aithersearch_pillar_status(
    *,
    force: bool = False,
    home: Optional[Path] = None,
    script_dir: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Dict[str, Any]:
    """Resolve local AitherSearch + a30.sh pillar status, delegating to awnix_a30_search_bridge when available."""
    if probe_fn is None:
        try:
            sdir = _script_dir(script_dir)
            if str(sdir) not in sys.path:
                sys.path.insert(0, str(sdir))
            import awnix_a30_search_bridge as _a30_mod  # type: ignore

            health = _a30_mod.get_search_bridge_health(force=force, home=home)
            local_up = bool(health.get("local_online"))
            a30_up = bool(health.get("a30_ready"))
            status = "live" if (local_up or a30_up) else "ready"
            return {
                "ok": True,
                "id": "a30",
                "name": "a30.sh · AitherSearch",
                "domain": "a30.sh",
                "primary_url": A30_DEFAULT_ORIGIN,
                "status": status,
                "status_label": str(health.get("status_label") or ("Local Search Live" if local_up else "5 Specialists Ready")),
                "detail": (
                    "Local AitherSearch online with seamless a30.sh specialist escalation"
                    if local_up
                    else "a30.sh 5-specialist A2A engine ready"
                ),
                "local_online": local_up,
                "a30_ready": a30_up,
                "specialists": list(A30_SPECIALIST_IDS),
                "checked_at": round(time.time(), 2),
            }
        except Exception:
            pass

    local_up = False
    if probe_fn is not None or not _is_test_offline():
        if probe_fn is not None:
            local_up, _c, _d, _e = probe_fn("http://127.0.0.1:8114/health", min(PROBE_TIMEOUT_S, 1.0))
        else:
            local_up, _c, _d, _e = _http_probe_json("http://127.0.0.1:8114/health", timeout=min(PROBE_TIMEOUT_S, 1.0))

    return {
        "ok": True,
        "id": "a30",
        "name": "a30.sh · AitherSearch",
        "domain": "a30.sh",
        "primary_url": A30_DEFAULT_ORIGIN,
        "status": "live" if local_up else "ready",
        "status_label": "Local Search Live" if local_up else "5 Specialists Ready",
        "detail": (
            "Local AitherSearch online with seamless a30.sh escalation"
            if local_up
            else "Local AitherSearch idle · a30.sh 5-specialist engine ready"
        ),
        "local_online": bool(local_up),
        "a30_ready": True,
        "specialists": list(A30_SPECIALIST_IDS),
        "checked_at": round(time.time(), 2),
    }


def get_sovereign_trinity_status(
    *,
    tier: Optional[str] = None,
    force: bool = False,
    home: Optional[Path] = None,
    script_dir: Optional[Path] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
) -> Dict[str, Any]:
    """GET /api/trinity/status — unified tier-aware status for openAW, openCopilot, and a30.sh / AitherSearch."""
    h = _home_dir(home)
    caps = get_sovereign_tier_capabilities(tier=tier, home=h)
    resolved_tier = caps["tier"]

    openaw_st = get_openaw_workspace_status(force=force, home=h, probe_fn=probe_fn)
    a30_st = _get_a30_aithersearch_pillar_status(force=force, home=h, script_dir=script_dir, probe_fn=probe_fn)
    opencopilot_st = get_opencopilot_status(tier=resolved_tier, force=force, home=h, probe_fn=probe_fn)

    # Filter visible engines strictly by the canonical 4-tier ladder
    a30_view = dict(a30_st)
    if not caps["a30_specialists"]:
        a30_view["name"] = "AitherSearch"
        a30_view["status_label"] = "Local Search Live" if a30_st.get("local_online") else "Search Ready"
        a30_view["detail"] = "Calm local-first cited web search"
        a30_view["specialists"] = []

    visible_engines: List[Dict[str, Any]] = [openaw_st]
    if caps["opencopilot"]:
        visible_engines.append(opencopilot_st)
    visible_engines.append(a30_view)

    live_count = sum(1 for e in visible_engines if e.get("status") == "live")
    ready_count = sum(1 for e in visible_engines if e.get("status") in ("live", "ready"))

    return {
        "ok": True,
        "ts": round(time.time(), 2),
        "tier": resolved_tier,
        "tier_label": caps["label"],
        "capabilities": caps,
        "status_label": (
            f"{caps['label']} · {live_count}/{len(visible_engines)} Live"
            if live_count > 0
            else f"{caps['label']} · {ready_count}/{len(visible_engines)} Ready"
        ),
        "pillars": {
            "openaw": openaw_st,
            "opencopilot": opencopilot_st,
            "a30": a30_view,
        },
        "engines": visible_engines,
        "summary": {
            "live_count": live_count,
            "ready_count": ready_count,
            "total": len(visible_engines),
        },
    }


# ── Unified HTTP Router Entry Point (Mounted by Hearth :47942 & Uprize :47940) ──

BRIDGE_ROUTE_PATHS: Tuple[str, ...] = (
    "/api/apps/catalog",
    "/api/apps/launch",
    "/api/platform/summary",
    "/api/mcp/tools",
    "/api/mcp/call",
    "/api/mcp/decisions",
    "/api/packs-skills",
    "/api/packs-skills/action",
    "/api/platform/software-factory",
    "/api/platform/dispatch",
    "/api/theme",
    "/api/theme/darkglass.css",
    "/api/connect/status",
    "/api/connect/stack",
    "/api/connect/harness",
    "/api/connect/mcp",
    "/api/connect/agent",
    "/api/connect/remove",
    "/api/trinity/status",
    "/api/opencopilot/status",
    "/api/opencopilot/dispatch",
    "/api/openaw/status",
    "/api/neuralnet/frame",
    "/api/neuralnet/snapshot",
    "/api/neuralnet/delta",
    "/api/neuralnet/pulse",
    "/api/neuralnet/action",
    "/api/neuralnet/verb",
)


def is_bridge_route(path: str) -> bool:
    p = str(path or "").rstrip("/") or "/"
    if p in BRIDGE_ROUTE_PATHS:
        return True
    if p.startswith("/api/mcp/decisions/"):
        return True
    return False


def dispatch_bridge_http(
    method: str,
    path: str,
    query: Optional[Dict[str, List[str]]] = None,
    body: Optional[Dict[str, Any]] = None,
    *,
    home: Optional[Path] = None,
    script_dir: Optional[Path] = None,
    spawner: Optional[Callable[[List[str]], Tuple[bool, Optional[int], Optional[str]]]] = None,
    probe_fn: Optional[Callable[[str, float], Tuple[bool, int, Dict[str, Any], Optional[str]]]] = None,
    hypr_runner: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    systemctl_runner: Optional[Callable[[str], str]] = None,
    gateway_caller: Optional[Callable[[str, Dict[str, Any]], Tuple[bool, Dict[str, Any], Optional[str]]]] = None,
) -> Optional[Tuple[int, Dict[str, Any]]]:
    """Unified pure-stdlib route dispatcher for all 6 platform bridge endpoints."""
    m = str(method or "GET").upper()
    raw_path = str(path or "")
    qs: Dict[str, List[str]] = dict(query) if query is not None else {}
    if "?" in raw_path:
        raw_path, embedded_qs = raw_path.split("?", 1)
        if not qs and embedded_qs:
            qs = urllib.parse.parse_qs(embedded_qs, keep_blank_values=True)
    p = raw_path.rstrip("/") or "/"
    b = body if isinstance(body, dict) else {}

    def q1(key: str, default: str = "") -> str:
        vals = qs.get(key) or []
        return str(vals[0]) if vals else default

    if p == "/api/apps/catalog" and m == "GET":
        return 200, build_apps_catalog(
            tier=q1("tier"),
            query=q1("q"),
            kind=q1("kind"),
            home=home,
            script_dir=script_dir,
            hypr_runner=hypr_runner,
            systemctl_runner=systemctl_runner,
        )

    if p == "/api/apps/launch" and m == "POST":
        return launch_catalog_app(
            str(b.get("id") or ""),
            tier=str(b.get("tier") or ""),
            home=home,
            script_dir=script_dir,
            spawner=spawner,
            hypr_runner=hypr_runner,
            systemctl_runner=systemctl_runner,
        )

    if p == "/api/platform/summary" and m == "GET":
        force = q1("force", "0").strip().lower() in ("1", "true", "yes")
        return 200, build_platform_summary(
            force=force,
            home=home,
            probe_fn=probe_fn,
            hypr_runner=hypr_runner,
            systemctl_runner=systemctl_runner,
        )

    if p == "/api/mcp/tools" and m == "GET":
        raw_lim = q1("limit", str(DEFAULT_SCHEMA_LIMIT))
        try:
            lim = int(raw_lim)
        except ValueError:
            lim = DEFAULT_SCHEMA_LIMIT
        return 200, search_mcp_tools(
            query=q1("q") or q1("query"),
            module=q1("module"),
            tier=q1("tier"),
            agent=q1("agent"),
            limit=lim,
            home=home,
            probe_fn=probe_fn,
        )

    if p == "/api/mcp/call" and m == "POST":
        raw_hop = b.get("hop", 1)
        try:
            hop_i = int(raw_hop)
        except (ValueError, TypeError):
            hop_i = 1
        return invoke_mcp_tool(
            str(b.get("tool") or b.get("name") or ""),
            b.get("arguments") if isinstance(b.get("arguments"), dict) else {},
            agent=str(b.get("agent") or ""),
            confirm=bool(b.get("confirm", False)),
            approved=bool(b.get("approved", False)),
            decision_card_id=str(b.get("decision_card_id") or ""),
            hop=hop_i,
            home=home,
            gateway_caller=gateway_caller,
        )

    if p == "/api/mcp/decisions" and m == "GET":
        return 200, list_mcp_decision_cards(home=home)

    if p.startswith("/api/mcp/decisions/") and m == "POST":
        rest = p[len("/api/mcp/decisions/"):].strip("/")
        parts = rest.split("/")
        if len(parts) == 2 and parts[1] == "approve":
            return approve_mcp_decision_card(parts[0], home=home, gateway_caller=gateway_caller)
        if len(parts) == 2 and parts[1] == "reject":
            return reject_mcp_decision_card(parts[0], reason=str(b.get("reason") or ""), home=home)
        return 404, {"ok": False, "error": "unknown_decision_route"}

    if p == "/api/packs-skills" and m == "GET":
        return 200, build_packs_skills_catalog(
            kind=q1("kind", "all"),
            tier=q1("tier"),
            query=q1("q") or q1("query"),
            division=q1("division"),
            home=home,
        )

    if p == "/api/packs-skills/action" and m == "POST":
        return run_packs_skills_action(
            str(b.get("kind") or ""),
            str(b.get("id") or b.get("item_id") or ""),
            str(b.get("action") or ""),
            home=home,
            script_dir=script_dir,
            spawner=spawner,
        )

    if p == "/api/platform/software-factory" and m == "GET":
        force = q1("force", "0").strip().lower() in ("1", "true", "yes")
        return 200, build_software_factory_snapshot(force=force, home=home, probe_fn=probe_fn)

    if p == "/api/platform/dispatch" and m == "POST":
        return dispatch_platform_action(
            str(b.get("action") or ""),
            b.get("payload") if isinstance(b.get("payload"), dict) else {},
            home=home,
            script_dir=script_dir,
            spawner=spawner,
            probe_fn=probe_fn,
        )

    if p == "/api/theme" and m == "GET":
        return get_darkglass_theme(home=home, probe_fn=probe_fn)

    if p == "/api/theme" and m == "POST":
        return set_darkglass_theme(
            str(b.get("preset") or ""),
            preview=bool(b.get("preview", False)),
            home=home,
        )

    if p == "/api/connect/status" and m == "GET":
        return 200, build_connect_status(
            workspace=q1("workspace", "openaw"),
            home=home,
            probe_fn=probe_fn,
        )

    if p == "/api/connect/stack" and m == "GET":
        raw_ws = q1("workspace", "")
        ok_ws, clean_ws = _validate_strict_workspace_slug(raw_ws, allow_empty=True)
        if not ok_ws:
            return 400, {"ok": False, "error": "invalid_workspace_slug"}
        return 200, build_connect_stack_status(
            workspace=clean_ws,
            home=home,
            probe_fn=probe_fn,
        )

    if p == "/api/connect/stack" and m == "POST":
        return mutate_connect_stack(
            workspace=str(b.get("workspace") or ""),
            component=str(b.get("component") or "all"),
            action=str(b.get("action") or "connect"),
            home=home,
            probe_fn=probe_fn,
        )

    if p == "/api/connect/harness" and m == "POST":
        return connect_coding_harness(
            str(b.get("harness") or ""),
            workspace=str(b.get("workspace") or "openaw"),
            dry_run=bool(b.get("dry_run", False)),
            home=home,
        )

    if p == "/api/connect/mcp" and m == "POST":
        return register_connected_mcp(b, home=home)

    if p == "/api/connect/agent" and m == "POST":
        return register_connected_agent(b, home=home)

    if p == "/api/connect/remove" and m == "POST":
        return remove_connected_resource(
            str(b.get("kind") or ""),
            str(b.get("id") or ""),
            home=home,
        )

    if p == "/api/trinity/status" and m == "GET":
        force = q1("force", "0").strip().lower() in ("1", "true", "yes")
        return 200, get_sovereign_trinity_status(
            tier=q1("tier") or None,
            force=force,
            home=home,
            script_dir=script_dir,
            probe_fn=probe_fn,
        )

    if p == "/api/opencopilot/status" and m == "GET":
        force = q1("force", "0").strip().lower() in ("1", "true", "yes")
        return 200, get_opencopilot_status(
            tier=q1("tier") or None,
            force=force,
            home=home,
            probe_fn=probe_fn,
        )

    if p == "/api/opencopilot/dispatch" and m == "POST":
        return dispatch_opencopilot(
            str(b.get("prompt") or ""),
            lane=str(b.get("lane") or "sovereign"),
            repo=str(b.get("repo") or ""),
            workspace=str(b.get("workspace") or ""),
            tier=str(b.get("tier") or q1("tier") or "") or None,
            home=home,
            probe_fn=probe_fn,
            spawner=spawner,
        )

    if p == "/api/openaw/status" and m == "GET":
        force = q1("force", "0").strip().lower() in ("1", "true", "yes")
        return 200, get_openaw_workspace_status(
            force=force,
            home=home,
            probe_fn=probe_fn,
        )

    if p in ("/api/neuralnet/frame", "/api/neuralnet/snapshot", "/api/neuralnet/delta", "/api/neuralnet/pulse") and m == "GET":
        try:
            import awnix_neuralnet_bridge as _nn_bridge
        except Exception:
            if script_dir is not None and str(script_dir) not in sys.path:
                sys.path.insert(0, str(script_dir))
            import awnix_neuralnet_bridge as _nn_bridge  # type: ignore
        is_delta = p == "/api/neuralnet/delta" or (p == "/api/neuralnet/frame" and q1("delta", "0") == "1")
        if is_delta:
            try:
                since_seq = int(q1("since_seq", "0"))
            except ValueError:
                since_seq = 0
            return 200, _nn_bridge.build_neuralnet_delta(
                since_seq=since_seq,
                home=home,
                systemctl_runner=systemctl_runner,
            )
        if p in ("/api/neuralnet/frame", "/api/neuralnet/snapshot"):
            force = q1("force", "0").strip().lower() in ("1", "true", "yes")
            return 200, _nn_bridge.build_neuralnet_snapshot(
                force=force,
                layer_filter=q1("layer"),
                home=home,
                systemctl_runner=systemctl_runner,
            )
        snap = _nn_bridge.build_neuralnet_snapshot(
            force=q1("force", "0").strip().lower() in ("1", "true", "yes"),
            home=home,
            systemctl_runner=systemctl_runner,
        )
        return 200, {
            "ok": True,
            "schema": snap.get("schema"),
            "seq": snap.get("seq"),
            "generated_at": snap.get("generated_at"),
            "mode": snap.get("mode"),
            "mode_label": snap.get("mode_label"),
            "status_label": snap.get("status_label"),
            "pulse": snap.get("pulse"),
            "totals": snap.get("totals"),
        }

    if p in ("/api/neuralnet/action", "/api/neuralnet/verb") and m == "POST":
        try:
            import awnix_neuralnet_bridge as _nn_bridge
        except Exception:
            if script_dir is not None and str(script_dir) not in sys.path:
                sys.path.insert(0, str(script_dir))
            import awnix_neuralnet_bridge as _nn_bridge  # type: ignore
        return _nn_bridge.execute_neuralnet_verb(
            str(b.get("action") or ""),
            b.get("payload") if isinstance(b.get("payload"), dict) else b,
            home=home,
        )

    return None
