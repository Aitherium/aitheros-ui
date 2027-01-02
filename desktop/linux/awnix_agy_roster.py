#!/usr/bin/env python3
"""awnix_agy_roster — Canonical 14 AGY Workbench Roster & Desktop Launcher Sync.

Single source of truth on the awnix Linux desktop mirroring AitherVeil's
``workforce-roster.ts`` (12 core openAW workforce/v1 AgentPacks + ``aither``
HomeOS prime + ``themis`` governance across 6 departments).

Provides:
  - ``AGY_WORKBENCHES`` (14 canonical AGY Workbenches) + ``AGY_WORKFORCE_HUB``
  - ``SUB_AGENT_ALIASES`` mapping folded/specialist sub-agents (``iris``,
    ``iris media studio``, ``umbra``, ``chaos``, ``apollo``, ``terra``,
    ``aeros``, ``ignis``, ``civic``, ``code``, ``microsec``, ``homeos``, ...)
    to their canonical AGY workbench(es)
  - ``sync_agy_desktop_entries()`` to idempotently write
    ``~/.local/share/applications/awnix-agy-<id>.desktop`` with bespoke
    ``Icon=aither-*`` icons and fold duplicate ``iris-media-studio.desktop``
    into unified Eusyra · Iris (``https://eusyra.com``)
  - ``build_palette_agy_items()`` for ``awnix-palette`` first-class
    "AGY Agents" discovery
  - ``rewrite_legacy_agent_url()`` & ``migrate_legacy_agent_command()`` to
    upgrade stale ``app.aitherium.com/workspace/agents/*`` and
    ``lyra.aitherium.com/lyra`` URLs to canonical AGY Workbench URLs
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

AITHERIUM_ORIGIN = "https://aitherium.com"
OPENAW_ORIGIN = "https://www.openaw.org"
EUSYRA_URL = "https://eusyra.com"
AGY_WORKFORCE_HUB_URL = f"{AITHERIUM_ORIGIN}/agents"

AGY_DEPARTMENTS: Tuple[Dict[str, str], ...] = (
    {"id": "executive", "label": "Executive & Ops"},
    {"id": "research", "label": "Research & Knowledge"},
    {"id": "growth", "label": "Growth & Content"},
    {"id": "revenue", "label": "Finance & Revenue"},
    {"id": "engineering", "label": "Engineering & QA"},
    {"id": "security", "label": "Security & Infra"},
)


def _wm_class_for_url(url: str) -> str:
    sp = urlsplit(url)
    host = (sp.hostname or "").lower()
    path_slug = sp.path.strip("/").replace("/", "_").lower()
    return f"chrome-{host}__{path_slug}-Default"


def _make_workbench(
    *,
    agent_id: str,
    name: str,
    role: str,
    department: str,
    department_label: str,
    url: str,
    icon: str,
    accent: str,
    glyph: str,
    categories: str,
    aliases: Sequence[str] = (),
    sub_agents: Sequence[str] = (),
    keywords: Sequence[str] = (),
    desktop_slug: Optional[str] = None,
    auth_policy: str = "public_workbench",
    is_core_pack: bool = True,
    mcp_url: str = "/api/mcp",
) -> Dict[str, Any]:
    d_slug = (desktop_slug or agent_id).strip().lower()
    agy_path = url if not url.startswith(AITHERIUM_ORIGIN) else (url[len(AITHERIUM_ORIGIN):] or "/")
    kw_seen: List[str] = []
    for raw in (
        agent_id,
        d_slug,
        name.lower(),
        department,
        department_label.lower(),
        icon,
        *aliases,
        *sub_agents,
        *keywords,
        "agy",
        "workforce",
        f"adk hire {agent_id}",
    ):
        tok = str(raw or "").strip().lower()
        if tok and tok not in kw_seen:
            kw_seen.append(tok)
    return {
        "id": agent_id,
        "slug": icon.removeprefix("aither-"),
        "desktop_slug": d_slug,
        "desktop_id": f"awnix-agy-{d_slug}",
        "desktop_filename": f"awnix-agy-{d_slug}.desktop",
        "name": name,
        "role": role,
        "department": department,
        "department_label": department_label,
        "url": url,
        "agy_path": agy_path,
        "icon": icon,
        "accent": accent,
        "glyph": glyph,
        "categories": categories,
        "wm_class": _wm_class_for_url(url),
        "auth_policy": auth_policy,
        "is_core_pack": is_core_pack,
        "mcp_url": mcp_url,
        "a2a_card_url": f"{OPENAW_ORIGIN}/.well-known/a2a/aitherium/{agent_id}/agent.json",
        "openaw_workforce_url": f"{OPENAW_ORIGIN}/workforce?agent={agent_id}",
        "pack_install_cmd": f"adk hire {agent_id}",
        "aliases": tuple(str(a).strip().lower() for a in aliases if str(a).strip()),
        "sub_agents": tuple(str(s).strip().lower() for s in sub_agents if str(s).strip()),
        "keywords": tuple(kw_seen),
    }


AGY_WORKBENCHES: Tuple[Dict[str, Any], ...] = (
    # ── Executive & Ops ──
    _make_workbench(
        agent_id="aither",
        desktop_slug="aither",
        name="Aither (AGY)",
        role="HomeOS Prime & Living OS Shell",
        department="executive",
        department_label="Executive & Ops",
        url=f"{AITHERIUM_ORIGIN}/agy",
        icon="aither-agy",
        accent="#F5A642",
        glyph="✦",
        categories="Network;System;Utility;",
        aliases=("agy", "homeos", "homeos agy", "aither", "aitheros", "/homeos", "/agy"),
        keywords=("executive", "prime", "living os", "shell", "workbench"),
        is_core_pack=False,
    ),
    _make_workbench(
        agent_id="atlas",
        name="Atlas",
        role="Platform Brain & Executive Orchestrator",
        department="executive",
        department_label="Executive & Ops",
        url=f"{AITHERIUM_ORIGIN}/atlas",
        icon="aither-atlas",
        accent="#60A5FA",
        glyph="◉",
        categories="Network;Office;ProjectManagement;",
        aliases=("atlas", "civic", "genesis", "platform brain", "orchestrator"),
        sub_agents=("civic", "genesis"),
        keywords=("expeditions", "ops", "fleet", "pm", "planning", "coordinator"),
    ),
    _make_workbench(
        agent_id="themis",
        name="Themis",
        role="Governance, Legal & Decision Cards",
        department="executive",
        department_label="Executive & Ops",
        url=f"{AITHERIUM_ORIGIN}/themis",
        icon="aither-themis",
        accent="#818CF8",
        glyph="⚖",
        categories="Network;Office;",
        aliases=("themis", "civic", "governance", "legal", "decision cards"),
        sub_agents=("civic",),
        keywords=("policy", "compliance", "approvals", "decisions", "counsel"),
        is_core_pack=False,
    ),
    # ── Research & Knowledge ──
    _make_workbench(
        agent_id="lyra",
        name="Lyra",
        role="Research & Knowledge Synthesis Lead",
        department="research",
        department_label="Research & Knowledge",
        url=f"{AITHERIUM_ORIGIN}/lyra",
        icon="aither-lyra",
        accent="#38BDF8",
        glyph="♪",
        categories="Network;Education;Science;",
        aliases=("lyra", "research", "knowledge"),
        keywords=("synthesis", "citations", "evidence", "scholar", "deep research"),
    ),
    _make_workbench(
        agent_id="vera",
        name="Vera",
        role="Technical Documentation & Release Writer",
        department="research",
        department_label="Research & Knowledge",
        url=f"{AITHERIUM_ORIGIN}/vera",
        icon="aither-vera",
        accent="#34D399",
        glyph="✓",
        categories="Network;Office;Development;",
        aliases=("vera", "herald", "scribe", "docs", "documentation"),
        sub_agents=("scribe",),
        keywords=("editorial", "spec", "release notes", "writer", "briefings"),
    ),
    # ── Growth & Content ──
    _make_workbench(
        agent_id="iris",
        desktop_slug="eusyra",
        name="Eusyra · Iris",
        role="Visual Artisan & Eusyra Creative Director",
        department="growth",
        department_label="Growth & Content",
        url=EUSYRA_URL,
        icon="aither-eusyra",
        accent="#FB7185",
        glyph="▶",
        categories="Graphics;AudioVideo;Network;",
        aliases=(
            "eusyra",
            "iris",
            "iris media studio",
            "iris-media-studio",
            "eusyra studio",
            "umbra",
            "aither studio",
        ),
        sub_agents=("iris", "umbra"),
        keywords=("visual", "media", "image", "video", "film", "audio", "creative", "studio", "art"),
        mcp_url=f"{EUSYRA_URL}/mcp",
    ),
    _make_workbench(
        agent_id="hera",
        name="Hera",
        role="Chief Marketing Officer & Newsroom Wire",
        department="growth",
        department_label="Growth & Content",
        url=f"{AITHERIUM_ORIGIN}/hera",
        icon="aither-hera",
        accent="#F5A642",
        glyph="◈",
        categories="Network;Office;",
        aliases=("hera", "wire", "cmo", "marketing", "newsroom"),
        keywords=("growth", "launch", "campaigns", "social", "broadcast", "comms"),
    ),
    _make_workbench(
        agent_id="saga",
        name="Saga",
        role="Storytelling, Narrative & World Director",
        department="growth",
        department_label="Growth & Content",
        url=f"{AITHERIUM_ORIGIN}/saga",
        icon="aither-saga",
        accent="#F5A642",
        glyph="✎",
        categories="Network;Graphics;Office;",
        aliases=("saga", "storytelling", "narrative", "world director"),
        keywords=("lore", "chapters", "worlds", "creative", "story"),
    ),
    # ── Finance & Revenue ──
    _make_workbench(
        agent_id="plutus",
        name="Plutus",
        role="Chief Finance Officer & Financial Governance",
        department="revenue",
        department_label="Finance & Revenue",
        url=f"{AITHERIUM_ORIGIN}/plutus",
        icon="aither-plutus",
        accent="#34D399",
        glyph="◇",
        categories="Network;Office;Finance;",
        aliases=("plutus", "cfo", "finance", "treasury"),
        keywords=("budget", "accounting", "billing", "spend", "revenue", "owner"),
        auth_policy="owner_gated",
    ),
    _make_workbench(
        agent_id="prospero",
        name="Prospero",
        role="VP Sales & Revenue Pipeline",
        department="revenue",
        department_label="Finance & Revenue",
        url=f"{AITHERIUM_ORIGIN}/prospero",
        icon="aither-prospero",
        accent="#FACC15",
        glyph="✦",
        categories="Network;Office;Finance;",
        aliases=("prospero", "sales", "pipeline", "crm"),
        keywords=("revenue", "deals", "prospects", "outreach", "enterprise"),
    ),
    # ── Engineering & QA ──
    _make_workbench(
        agent_id="demiurge",
        name="Demiurge",
        role="Code Architect & Software Craftsman",
        department="engineering",
        department_label="Engineering & QA",
        url=f"{AITHERIUM_ORIGIN}/demiurge",
        icon="aither-demiurge",
        accent="#38BDF8",
        glyph="❖",
        categories="Development;Network;",
        aliases=("demiurge", "demi", "code", "/code", "ignis", "genesis"),
        sub_agents=("ignis", "genesis"),
        keywords=("architect", "engineering", "forge", "software", "refactor", "build"),
    ),
    _make_workbench(
        agent_id="hydra",
        name="Hydra",
        role="QA & Code Review Guardian",
        department="engineering",
        department_label="Engineering & QA",
        url=f"{AITHERIUM_ORIGIN}/hydra",
        icon="aither-hydra",
        accent="#10B981",
        glyph="▲",
        categories="Development;Network;",
        aliases=("hydra", "ignis", "qa", "code review"),
        sub_agents=("ignis",),
        keywords=("guardian", "testing", "verify", "quality", "audit", "pr review"),
    ),
    # ── Security & Infra ──
    _make_workbench(
        agent_id="athena",
        name="Athena",
        role="Security & Compliance Oracle (MicroSec SOC)",
        department="security",
        department_label="Security & Infra",
        url=f"{AITHERIUM_ORIGIN}/microsec",
        icon="aither-athena",
        accent="#34D399",
        glyph="⛨",
        categories="System;Security;Network;",
        aliases=("athena", "/athena", "microsec", "/microsec", "chaos", "soc"),
        sub_agents=("chaos",),
        keywords=("security", "compliance", "oracle", "red team", "shield", "threat", "awseal"),
    ),
    _make_workbench(
        agent_id="prometheus",
        name="Prometheus",
        role="Infrastructure & DevOps Titan",
        department="security",
        department_label="Security & Infra",
        url=f"{AITHERIUM_ORIGIN}/prometheus",
        icon="aither-prometheus",
        accent="#FB7185",
        glyph="✦",
        categories="System;Network;Development;",
        aliases=("prometheus", "apollo", "terra", "aeros", "infra", "devops"),
        sub_agents=("apollo", "terra", "aeros"),
        keywords=("infrastructure", "sre", "fleet", "deploy", "mesh", "cloud", "titan"),
    ),
)

AGY_WORKFORCE_HUB: Dict[str, Any] = {
    "id": "workforce-hub",
    "slug": "agents",
    "desktop_slug": "agents",
    "desktop_id": "awnix-agy-agents",
    "name": "AGY Workforce Hub",
    "role": "Browse all 14 canonical AGY Workbenches across 6 departments",
    "department": "executive",
    "department_label": "Executive & Ops",
    "url": AGY_WORKFORCE_HUB_URL,
    "agy_path": "/agents",
    "icon": "aither-agy",
    "accent": "#38BDF8",
    "glyph": "◈",
    "wm_class": _wm_class_for_url(AGY_WORKFORCE_HUB_URL),
    "auth_policy": "public_workbench",
    "is_core_pack": False,
    "aliases": ("agents", "workforce", "roster", "agy hub", "workforce hub", "all agents", "adk hire"),
    "sub_agents": (),
    "keywords": (
        "agents",
        "workforce",
        "agy",
        "roster",
        "directory",
        "departments",
        "workbenches",
        "adk hire",
        "openaw",
        "aitherium",
    ),
}

_BY_ID: Dict[str, Dict[str, Any]] = {entry["id"]: entry for entry in AGY_WORKBENCHES}

# Explicit sub-agent and alias map -> ordered tuple of canonical workbench IDs.
SUB_AGENT_ALIASES: Dict[str, Tuple[str, ...]] = {
    "iris": ("iris",),
    "iris media studio": ("iris",),
    "iris-media-studio": ("iris",),
    "eusyra": ("iris",),
    "eusyra studio": ("iris",),
    "umbra": ("iris",),
    "chaos": ("athena",),
    "microsec": ("athena",),
    "soc": ("athena",),
    "apollo": ("prometheus",),
    "terra": ("prometheus",),
    "aeros": ("prometheus",),
    "ignis": ("hydra", "demiurge"),
    "civic": ("atlas", "themis"),
    "code": ("demiurge",),
    "demi": ("demiurge",),
    "homeos": ("aither",),
    "agy": ("aither",),
    "scribe": ("vera",),
    "herald": ("vera",),
    "wire": ("hera",),
    "genesis": ("atlas", "demiurge"),
}

# Duplicate standalone desktop entries folded into unified Eusyra · Iris.
FOLDED_DUPLICATE_DESKTOPS: Tuple[str, ...] = (
    "iris-media-studio.desktop",
    "awnix-ext-iris-media-studio.desktop",
)

# Legacy agent URL path/host patterns -> canonical AGY Workbench ID.
_LEGACY_WORKSPACE_AGENT_RE = re.compile(
    r"^https?://app\.aitherium\.com/workspace/agents/([a-z0-9_-]+)(?:[/?#].*)?$",
    re.IGNORECASE,
)
_LEGACY_SUBDOMAIN_AGENT_HOSTS: Dict[str, str] = {
    "demiurge.aitherium.com": "demiurge",
    "atlas.aitherium.com": "atlas",
    "lyra.aitherium.com": "lyra",
    "vera.aitherium.com": "vera",
    "hera.aitherium.com": "hera",
    "saga.aitherium.com": "saga",
    "iris.aitherium.com": "iris",
    "themis.aitherium.com": "themis",
    "plutus.aitherium.com": "plutus",
    "prospero.aitherium.com": "prospero",
    "hydra.aitherium.com": "hydra",
    "athena.aitherium.com": "athena",
    "prometheus.aitherium.com": "prometheus",
}
_LEGACY_AITHERIUM_PATH_TO_ID: Dict[str, str] = {
    "iris": "iris",
    "eusyra": "iris",
    "code": "demiurge",
    "athena": "athena",
    "homeos": "aither",
}


def list_agy_workbenches(
    *,
    include_owner_gated: bool = True,
    department: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return canonical AGY Workbenches (optionally filtered by department/auth policy)."""
    dept_norm = str(department or "").strip().lower()
    out: List[Dict[str, Any]] = []
    for entry in AGY_WORKBENCHES:
        if not include_owner_gated and entry["auth_policy"] == "owner_gated":
            continue
        if dept_norm and entry["department"] != dept_norm:
            continue
        out.append(dict(entry))
    return out


def get_agy_agent(query: str) -> Optional[Dict[str, Any]]:
    """Return the primary canonical AGY Workbench matching an id, path, URL, or alias."""
    matches = resolve_agy_agent(query)
    return matches[0] if matches else None


def resolve_agy_agent(query: str) -> List[Dict[str, Any]]:
    """Resolve an agent id, workbench slug, URL path, or sub-agent alias to canonical workbenches."""
    raw = str(query or "").strip().lower()
    if not raw:
        return []
    key = raw.lstrip("/")
    if key.startswith("aither-"):
        key = key[len("aither-"):]
    if key.startswith("awnix-agy-"):
        key = key[len("awnix-agy-"):]

    # 1. Exact workbench ID
    if key in _BY_ID:
        return [dict(_BY_ID[key])]

    # 2. Exact sub-agent / alias table (preserves multi-target order e.g. ignis -> hydra, demiurge)
    if key in SUB_AGENT_ALIASES:
        return [dict(_BY_ID[aid]) for aid in SUB_AGENT_ALIASES[key] if aid in _BY_ID]

    # 3. Exact desktop slug / icon slug / display name / path / URL / alias match
    exact: List[Dict[str, Any]] = []
    for entry in AGY_WORKBENCHES:
        cands = {
            entry["id"],
            entry["slug"],
            entry["desktop_slug"],
            entry["name"].lower(),
            entry["url"].lower().rstrip("/"),
            entry["agy_path"].lower().lstrip("/"),
            *entry["aliases"],
            *entry["sub_agents"],
        }
        if raw.rstrip("/") in cands or key in cands:
            exact.append(dict(entry))
    return exact


def search_agy_agents(
    query: str,
    *,
    include_hub: bool = False,
    include_owner_gated: bool = True,
) -> List[Dict[str, Any]]:
    """Search canonical AGY Workbenches by id, name, sub-agent alias, role, or department."""
    q = str(query or "").strip().lower()
    pool: List[Dict[str, Any]] = list_agy_workbenches(include_owner_gated=include_owner_gated)
    if include_hub:
        pool.append(dict(AGY_WORKFORCE_HUB))
    if not q:
        return pool

    direct = resolve_agy_agent(q)
    direct_ids = [d["id"] for d in direct]
    scored: List[Tuple[int, int, Dict[str, Any]]] = []
    for idx, entry in enumerate(pool):
        eid = entry["id"]
        if eid in direct_ids:
            scored.append((1000 - direct_ids.index(eid) * 10, idx, entry))
            continue
        name_l = entry["name"].lower()
        aliases = entry.get("aliases") or ()
        sub_agents = entry.get("sub_agents") or ()
        keywords = entry.get("keywords") or ()
        role_l = str(entry.get("role") or "").lower()
        dept_l = str(entry.get("department_label") or "").lower()
        score = 0
        if eid == q or name_l == q or q in aliases or q in sub_agents:
            score = 900
        elif eid.startswith(q) or name_l.startswith(q) or any(a.startswith(q) for a in aliases) or any(s.startswith(q) for s in sub_agents):
            score = 750
        elif any(q in a for a in aliases) or any(q in s for s in sub_agents):
            score = 620
        elif q in name_l or any(kw.startswith(q) for kw in keywords):
            score = 520
        elif q in role_l or q in dept_l or any(q in kw for kw in keywords):
            score = 400
        if score > 0:
            scored.append((score, idx, entry))
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [row[2] for row in scored]


def launch_command_for_agent(
    agent: Dict[str, Any],
    *,
    exec_bin: str = "~/.local/bin/awnix-open-app",
    quote_url: bool = True,
) -> str:
    """Return the canonical ``awnix-open-app <url> <icon>`` command for an AGY agent."""
    url = str(agent["url"]).strip()
    icon = str(agent["icon"]).strip()
    if quote_url:
        return f"{exec_bin} {shlex.quote(url)} {icon}"
    return f"{exec_bin} {url} {icon}"


def rewrite_legacy_agent_url(url: str) -> str:
    """Rewrite stale legacy agent URLs to canonical live AGY Workbench URLs."""
    raw = str(url or "").strip()
    if not raw:
        return raw

    # 1. Legacy app.aitherium.com/workspace/agents/<id>
    m = _LEGACY_WORKSPACE_AGENT_RE.match(raw)
    if m:
        agent = get_agy_agent(m.group(1))
        if agent is not None:
            return str(agent["url"])

    sp = urlsplit(raw)
    host = (sp.hostname or "").lower()
    path_clean = sp.path.strip("/").lower()

    # 2. Legacy app.aitherium.com/studio?mode=media -> https://eusyra.com
    if host == "app.aitherium.com" and path_clean == "studio" and "mode=media" in (sp.query or "").lower():
        return EUSYRA_URL

    # 3. Legacy agent subdomains (lyra.aitherium.com/lyra, demiurge.aitherium.com/demiurge, saga.aitherium.com, ...)
    if host in _LEGACY_SUBDOMAIN_AGENT_HOSTS:
        agent = get_agy_agent(_LEGACY_SUBDOMAIN_AGENT_HOSTS[host])
        if agent is not None:
            return str(agent["url"])

    # 4. Legacy alias paths on aitherium.com (/iris -> https://eusyra.com, /athena -> /microsec, /code -> /demiurge)
    if host in ("aitherium.com", "www.aitherium.com") and path_clean in _LEGACY_AITHERIUM_PATH_TO_ID:
        agent = get_agy_agent(_LEGACY_AITHERIUM_PATH_TO_ID[path_clean])
        if agent is not None:
            return str(agent["url"])

    return raw


def migrate_legacy_agent_command(
    cmd: str,
    *,
    exec_bin: str = "~/.local/bin/awnix-open-app",
) -> Tuple[str, bool]:
    """Migrate a saved launcher/hotbar shell command if it references a legacy agent URL."""
    raw = str(cmd or "").strip()
    if not raw:
        return raw, False
    try:
        toks = shlex.split(raw)
    except ValueError:
        return raw, False
    if not toks:
        return raw, False

    url_found = ""
    if toks[0].endswith("awnix-open-app"):
        for tok in toks[1:]:
            if tok.startswith(("http://", "https://")):
                url_found = tok
                break
    elif toks[0] in ("chromium-browser", "chromium", "google-chrome"):
        for tok in toks[1:]:
            if tok.startswith("--app="):
                url_found = tok.split("=", 1)[1].strip().strip("'\"")
                break
    if not url_found:
        return raw, False

    rewritten = rewrite_legacy_agent_url(url_found)
    if rewritten == url_found:
        return raw, False

    # Find matching canonical workbench for the icon hint.
    icon = ""
    for entry in AGY_WORKBENCHES:
        if entry["url"].rstrip("/") == rewritten.rstrip("/"):
            icon = entry["icon"]
            break
    if icon:
        return f"{exec_bin} {shlex.quote(rewritten)} {icon}", True
    return f"{exec_bin} {shlex.quote(rewritten)}", True


def build_palette_agy_items(
    *,
    include_hub: bool = True,
    include_owner_gated: bool = True,
    exec_bin: str = "~/.local/bin/awnix-open-app",
    customer_tenant: bool = False,
) -> List[Dict[str, str]]:
    """Build first-class 'AGY Agents' group items for awnix-palette (Super+Space)."""
    items: List[Dict[str, str]] = []
    for entry in AGY_WORKBENCHES:
        if not include_owner_gated and entry["auth_policy"] == "owner_gated":
            continue
        if customer_tenant and entry["id"] == "saga":
            continue
        kw = " ".join(entry["keywords"])
        sub_note = f"{entry['department_label']} · {entry['role']}"
        items.append({
            "id": f"agy:{entry['id']}",
            "title": f"{entry['name']} — {entry['role']}",
            "subtitle": sub_note,
            "keywords": kw,
            "aliases": "|".join(entry["aliases"]),
            "group": "AGY Agents",
            "kind": "agent",
            "badge": "AGY",
            "icon": entry["icon"],
            "accent": entry["accent"],
            "url": entry["url"],
            "agy_id": entry["id"],
            "department": entry["department_label"],
            "dispatch": "exec",
            "cmd": launch_command_for_agent(entry, exec_bin=exec_bin, quote_url=True),
        })
    if include_hub:
        hub = AGY_WORKFORCE_HUB
        items.append({
            "id": "agy:workforce-hub",
            "title": f"{hub['name']} — All 14 Canonical Agents",
            "subtitle": f"{hub['role']} ({hub['url']})",
            "keywords": " ".join(hub["keywords"]),
            "aliases": "|".join(hub["aliases"]),
            "group": "AGY Agents",
            "kind": "agent",
            "badge": "AGY",
            "icon": hub["icon"],
            "accent": hub["accent"],
            "url": hub["url"],
            "agy_id": "workforce-hub",
            "department": hub["department_label"],
            "dispatch": "exec",
            "cmd": launch_command_for_agent(hub, exec_bin=exec_bin, quote_url=True),
        })
    return items


def render_agy_desktop_entry(
    agent: Dict[str, Any],
    *,
    exec_bin: str = "awnix-open-app",
) -> str:
    """Render a clean freedesktop ``.desktop`` entry for a canonical AGY Workbench."""
    # Note: XDG .desktop Exec= does not expand ~; bare 'awnix-open-app' resolves via PATH.
    url = str(agent["url"]).strip()
    icon = str(agent["icon"]).strip()
    keywords = ";".join(agent["keywords"]) + ";"
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        f"Name={agent['name']}",
        f"GenericName=AGY Workbench — {agent['department_label']}",
        f"Comment={agent['role']}",
        f"Exec={exec_bin} {url} {icon}",
        f"Icon={icon}",
        "Terminal=false",
        f"Categories={agent['categories']}",
        f"Keywords={keywords}",
        f"StartupWMClass={agent['wm_class']}",
        "StartupNotify=false",
        f"X-Awnix-AGY-Id={agent['id']}",
        f"X-Awnix-AGY-Department={agent['department']}",
        f"X-Awnix-AGY-Url={url}",
        "X-Awnix-AGY-Managed=true",
    ]
    return "\n".join(lines) + "\n"


def _set_desktop_nodisplay(content: str, *, note: str) -> str:
    """Return .desktop file content with NoDisplay=true ensured under [Desktop Entry]."""
    lines = content.replace("\r\n", "\n").splitlines()
    out: List[str] = []
    in_main = False
    saw_main = False
    replaced_nodisplay = False
    inserted_note = any(note in ln for ln in lines)

    for ln in lines:
        s = ln.strip()
        if s.startswith("["):
            if in_main and not replaced_nodisplay:
                out.append("NoDisplay=true")
                replaced_nodisplay = True
            in_main = s == "[Desktop Entry]"
            if in_main:
                saw_main = True
            out.append(ln)
            if in_main and not inserted_note:
                out.append(note)
                inserted_note = True
            continue
        if in_main and s.lower().startswith("nodisplay="):
            if not replaced_nodisplay:
                out.append("NoDisplay=true")
                replaced_nodisplay = True
            continue
        out.append(ln)

    if not saw_main:
        return (
            "[Desktop Entry]\n"
            f"{note}\n"
            "Type=Application\n"
            "Name=Iris Media Studio\n"
            f"Exec=awnix-open-app {EUSYRA_URL} aither-eusyra\n"
            "Icon=aither-eusyra\n"
            "NoDisplay=true\n"
            "Hidden=true\n"
        )
    if in_main and not replaced_nodisplay:
        out.append("NoDisplay=true")
    return "\n".join(out) + "\n"


def _write_if_changed(path: Path, content: str) -> bool:
    """Atomically write LF-only text to ``path`` only when content differs."""
    try:
        if path.is_file() and path.read_text(encoding="utf-8") == content:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(content, encoding="utf-8", newline="\n")
    os.chmod(tmp, 0o644)
    tmp.replace(path)
    return True


def default_applications_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".local" / "share")
    return base / "applications"


def sync_agy_desktop_entries(
    applications_dir: Optional[Path] = None,
    *,
    exec_bin: str = "awnix-open-app",
    fold_duplicates: bool = True,
    refresh_db: bool = True,
) -> Dict[str, Any]:
    """Idempotently sync all 14 canonical AGY Workbench ``.desktop`` launchers.

    - Writes ``awnix-agy-<desktop_slug>.desktop`` for all 14 AGY Workbenches
      launching via ``awnix-open-app <url> aither-<slug>`` (with
      ``https://eusyra.com`` for unified Eusyra · Iris).
    - When ``fold_duplicates=True``, hides duplicate standalone
      ``iris-media-studio.desktop`` (and ``awnix-ext-iris-media-studio.desktop``
      if present) with ``NoDisplay=true`` so Iris is consolidated into
      ``awnix-agy-eusyra.desktop`` while typing ``iris`` launches Eusyra.
    """
    app_dir = Path(applications_dir) if applications_dir is not None else default_applications_dir()
    app_dir.mkdir(parents=True, exist_ok=True)

    written: List[str] = []
    unchanged: List[str] = []
    folded: List[str] = []
    removed: List[str] = []
    files: List[str] = []

    for entry in AGY_WORKBENCHES:
        dest = app_dir / entry["desktop_filename"]
        content = render_agy_desktop_entry(entry, exec_bin=exec_bin)
        files.append(str(dest))
        if _write_if_changed(dest, content):
            written.append(dest.name)
        else:
            unchanged.append(dest.name)

    if fold_duplicates:
        note = "# Consolidated into awnix-agy-eusyra.desktop (Eusyra · Iris -> https://eusyra.com)"
        # Always shadow iris-media-studio.desktop so system or user copies stay hidden.
        primary_dup = app_dir / "iris-media-studio.desktop"
        if primary_dup.is_file():
            existing = primary_dup.read_text(encoding="utf-8", errors="replace")
            updated = _set_desktop_nodisplay(existing, note=note)
        else:
            updated = (
                "[Desktop Entry]\n"
                f"{note}\n"
                "Type=Application\n"
                "Name=Iris Media Studio\n"
                f"Exec={exec_bin} {EUSYRA_URL} aither-eusyra\n"
                "Icon=aither-eusyra\n"
                "NoDisplay=true\n"
                "Hidden=true\n"
            )
        if _write_if_changed(primary_dup, updated):
            folded.append(primary_dup.name)

        # Hide extension-generated duplicate if present on disk.
        ext_dup = app_dir / "awnix-ext-iris-media-studio.desktop"
        if ext_dup.is_file():
            existing = ext_dup.read_text(encoding="utf-8", errors="replace")
            updated = _set_desktop_nodisplay(existing, note=note)
            if _write_if_changed(ext_dup, updated):
                folded.append(ext_dup.name)

        # Remove legacy competing awnix-agy-iris.desktop if present alongside awnix-agy-eusyra.desktop.
        stale_iris = app_dir / "awnix-agy-iris.desktop"
        if stale_iris.is_file():
            try:
                stale_iris.unlink()
                removed.append(stale_iris.name)
            except OSError:
                pass

    if refresh_db and (written or folded or removed):
        upd = shutil.which("update-desktop-database")
        if upd:
            try:
                subprocess.run(
                    [upd, "-q", str(app_dir)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5.0,
                    check=False,
                )
            except Exception:
                pass

    return {
        "ok": True,
        "applications_dir": str(app_dir),
        "count": len(AGY_WORKBENCHES),
        "written": written,
        "unchanged": unchanged,
        "folded": folded,
        "removed": removed,
        "files": files,
    }


def _self_test() -> int:
    import tempfile

    assert len(AGY_DEPARTMENTS) == 6
    assert len(AGY_WORKBENCHES) == 14
    ids = [a["id"] for a in AGY_WORKBENCHES]
    assert len(set(ids)) == 14
    assert all(a["icon"].startswith("aither-") for a in AGY_WORKBENCHES)

    iris = get_agy_agent("iris")
    assert iris is not None and iris["url"] == EUSYRA_URL and iris["icon"] == "aither-eusyra"
    for alias in ("iris", "iris media studio", "umbra", "eusyra"):
        hit = get_agy_agent(alias)
        assert hit is not None and hit["id"] == "iris" and hit["url"] == EUSYRA_URL

    assert get_agy_agent("chaos")["id"] == "athena"
    assert get_agy_agent("microsec")["url"] == "https://aitherium.com/microsec"
    for a in ("apollo", "terra", "aeros"):
        assert get_agy_agent(a)["id"] == "prometheus"
    assert [x["id"] for x in resolve_agy_agent("ignis")] == ["hydra", "demiurge"]
    assert [x["id"] for x in resolve_agy_agent("civic")] == ["atlas", "themis"]

    assert rewrite_legacy_agent_url("https://app.aitherium.com/workspace/agents/demiurge?embed=1&host=os") == "https://aitherium.com/demiurge"
    assert rewrite_legacy_agent_url("https://lyra.aitherium.com/lyra?embed=1&host=os") == "https://aitherium.com/lyra"
    assert rewrite_legacy_agent_url("https://aitherium.com/iris") == "https://eusyra.com"

    with tempfile.TemporaryDirectory(prefix="awnix-agy-roster-test-") as td:
        app_dir = Path(td)
        (app_dir / "iris-media-studio.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Iris Media Studio\nExec=awnix-iris\n",
            encoding="utf-8",
        )
        r1 = sync_agy_desktop_entries(app_dir, refresh_db=False)
        assert r1["ok"] is True and r1["count"] == 14 and len(r1["written"]) == 14
        assert "iris-media-studio.desktop" in r1["folded"]
        assert "NoDisplay=true" in (app_dir / "iris-media-studio.desktop").read_text(encoding="utf-8")
        r2 = sync_agy_desktop_entries(app_dir, refresh_db=False)
        assert r2["written"] == [] and len(r2["unchanged"]) == 14 and r2["folded"] == []

    print("awnix_agy_roster self-test: PASS (14/14 canonical AGY Workbenches)")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="awnix_agy_roster")
    ap.add_argument("--list", action="store_true", help="list all 14 canonical AGY Workbenches")
    ap.add_argument("--json", action="store_true", help="emit JSON output")
    ap.add_argument("--sync", action="store_true", help="sync ~/.local/share/applications/awnix-agy-*.desktop")
    ap.add_argument("--dir", default=None, help="override target applications directory for --sync")
    ap.add_argument("--no-fold", action="store_true", help="skip folding duplicate iris-media-studio.desktop")
    ap.add_argument("--resolve", default=None, help="resolve an agent id or sub-agent alias")
    ap.add_argument("--search", default=None, help="search AGY Workbenches by keyword/alias")
    ap.add_argument("--self-test", action="store_true", help="run headless self-test")
    args = ap.parse_args(argv)

    if args.self_test:
        return _self_test()
    if args.sync:
        res = sync_agy_desktop_entries(
            Path(args.dir) if args.dir else None,
            fold_duplicates=not args.no_fold,
        )
        print(json.dumps(res, indent=2) if args.json else f"Synced {res['count']} AGY desktop launchers into {res['applications_dir']} (written={len(res['written'])}, unchanged={len(res['unchanged'])}, folded={len(res['folded'])})")
        return 0
    if args.resolve is not None:
        hits = resolve_agy_agent(args.resolve)
        if args.json:
            print(json.dumps(hits, indent=2))
        else:
            for h in hits:
                print(f"{h['id']}\t{h['name']}\t{h['icon']}\t{h['url']}")
        return 0 if hits else 1
    if args.search is not None:
        hits = search_agy_agents(args.search, include_hub=True)
        if args.json:
            print(json.dumps(hits, indent=2))
        else:
            for h in hits:
                print(f"{h['id']}\t{h['name']}\t{h['icon']}\t{h['url']}")
        return 0
    rows = list_agy_workbenches()
    if args.json:
        print(json.dumps({"departments": AGY_DEPARTMENTS, "workbenches": rows, "hub": AGY_WORKFORCE_HUB}, indent=2))
    else:
        for r in rows:
            print(f"{r['id']:12s} {r['icon']:18s} {r['department_label']:22s} {r['url']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
