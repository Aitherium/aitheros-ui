#!/usr/bin/env python3
"""awnix_tier_profiles — Canonical 4-OS Tier Profile Contract loader & normalizer.

Single stdlib-only source of truth shared across:
  - aither-desktop (:47936)
  - awnix-hearth-desktop (:47942)
  - awnix-uprize-desktop (:47940)
  - awnix-bars-sync, awnix-shell-mode, awnix-control-center
  - awnix_model_router, awnix_context_envelope, awnix_os_control

Canonical OS Tier Ladder:
  1. hearth   (HomeOS)   — Consumer & Family Desktop (calm, zero-jargon, local_only)
  2. aitheros (AitherOS) — Sovereign AI Operator Workstation (DarkGlass, awcopilot)
  3. uprizeos (UprizeOS) — Business & Organization Server OS (Server Core + Desktop Experience, ZeroAuthy DC, OccupySaaS, Caddy Ingress)
  4. fairies  (FAIRIES)  — AI Supercomputer & Multi-Node GPU Cluster OS (awboot PXE, awzeal-3fs KV, MoLoRA, Swarm100K)
"""
from __future__ import annotations

import base64
import copy
import datetime as _dt
import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

CANONICAL_TIER_ORDER: Tuple[str, ...] = ("hearth", "aitheros", "uprizeos", "fairies")

DEFAULT_EDITION_PATH: Path = Path("/etc/awnix/edition.json")
DEFAULT_LICENSE_STATUS_PATH: Path = Path("/var/lib/aither/license/status.json")
DEFAULT_LICENSE_PUBKEY_PATH: Path = Path("/usr/share/aither/license-pubkey.pem")
DEFAULT_APPLIANCE_LICENSE_PATH: Path = Path("/etc/aither/appliance.lic")

AITHERSHOP_URL: str = "https://aitherium.com/shop"
DEFAULT_SIGNIN_CMD: str = "adk login"

# Calendar-based 30-day grace period after license `exp` (APPLIANCE-LICENSING-SPEC.md + license-lifecycle.json).
# Active within [exp, exp + 30d] with non-blocking renewal warning (`license_state="grace"`).
# Past exp + 30d -> fail-closed `license_state="lapsed"` stepping cleanly back to Free HomeOS (zero bricking).
# Revoked or invalid/tampered licenses NEVER receive grace.
GRACE_PERIOD_DAYS: int = 30
GRACE_PERIOD_SECONDS: int = GRACE_PERIOD_DAYS * 86400

# Published Ed25519 verification roots (public keys ONLY — ZERO signing keys or signing code).
# 1. /usr/share/aither/license-pubkey.pem is always loaded first as the immutable OS root.
# 2. Published adk.licensing account-signing root (for `adk login` / `~/.aither/license.json`)
#    is used ONLY when no explicit pubkey_path / AITHER_LICENSE_PUBKEY_PATH override is supplied.
_ACCOUNT_LICENSE_ROOT_HEX: str = (
    "71f4e4da93095b3f1d29a3f01d27358d1398de9f0d5c0d8e3e0cb35199ac6980"
)
_LEGACY_APPLIANCE_ROOT_HEX: str = (
    "1a468a332d6cfc5378edf7083b6d845bcfdf141fbce28e6dbe521dd6b84e233f"
)
_ED25519_SPKI_PREFIX: bytes = bytes.fromhex("302a300506032b6570032100")

APPLIANCE_TIER_RANK: Dict[str, int] = {
    "free": 0,
    "standard": 1,
    "professional": 2,
    "sovereign": 3,
}

REQUIRED_LICENSE_TIER: Dict[str, str] = {
    "hearth": "free",
    "aitheros": "standard",
    "uprizeos": "professional",
    "fairies": "sovereign",
}

_LICENSE_TIER_TO_APPLIANCE: Dict[str, str] = {
    # Free floor
    "free": "free",
    "community": "free",
    "explorer": "free",
    "lite": "free",
    "homeos": "free",
    "hearth": "free",
    # Tier 2: AitherOS (Standard / Developer)
    "standard": "standard",
    "starter": "standard",
    "developer": "standard",
    "builder": "standard",
    "entry": "standard",
    "aitheros": "standard",
    "platform_developer": "standard",
    "os_aitheros_monthly": "standard",
    "os_aitheros_outright": "standard",
    # Tier 3: UprizeOS (Professional / Business)
    "professional": "professional",
    "pro": "professional",
    "team": "professional",
    "business": "professional",
    "uprizeos": "professional",
    "upriseos": "professional",
    "platform_professional": "professional",
    "os_uprizeos_monthly": "professional",
    "os_uprizeos_outright": "professional",
    # Tier 4: FAIRIES (Sovereign / Enterprise)
    "sovereign": "sovereign",
    "enterprise": "sovereign",
    "full": "sovereign",
    "pro-reasoning": "sovereign",
    "platform": "sovereign",
    "internal": "sovereign",
    "fairies": "sovereign",
    "platform_enterprise": "sovereign",
    "os_fairies_monthly": "sovereign",
    "os_fairies_outright": "sovereign",
}

_TIER_PACK_GRANTS: Dict[str, Set[str]] = {
    "hearth": set(),
    "aitheros": {"os-aitheros", "os_aitheros", "os_aitheros_monthly", "os_aitheros_outright", "aitheros"},
    "uprizeos": {"os-uprizeos", "os_uprizeos", "os_uprizeos_monthly", "os_uprizeos_outright", "uprizeos"},
    "fairies": {"os-fairies", "os_fairies", "os_fairies_monthly", "os_fairies_outright", "fairies"},
}

TIER_PRICING: Dict[str, Dict[str, Any]] = {
    "hearth": {
        "tier": "hearth",
        "os_tier": "homeos",
        "label": "HomeOS",
        "license_tier": "free",
        "monthly_usd": 0,
        "outright_usd": 0,
        "renewal_yr_usd": 0,
        "unit": "forever",
        "free_forever": True,
        "step_up_credit": True,
        "zero_bricking": True,
        "monthly_label": "$0 Free Forever",
        "outright_label": "$0 Free Forever",
        "outright_note": "Free forever · source-available · zero account required · always unlocked",
        "monthly_sku": "",
        "outright_sku": "",
        "checkout_url": "https://github.com/Aitherium/awnix/releases/tag/awnix-iso-homeos-2027.01.01",
        "outright_checkout_url": "https://github.com/Aitherium/awnix/releases/tag/awnix-iso-homeos-2027.01.01",
    },
    "aitheros": {
        "tier": "aitheros",
        "os_tier": "aitheros",
        "label": "AitherOS",
        "license_tier": "standard",
        "monthly_usd": 29,
        "outright_usd": 249,
        "renewal_yr_usd": 79,
        "unit": "per node",
        "free_forever": False,
        "step_up_credit": True,
        "zero_bricking": True,
        "monthly_label": "$29/mo",
        "outright_label": "$249 outright",
        "outright_note": "Perpetual + 1 yr signed updates · optional $79/yr renewal · 100% step-up credit",
        "monthly_sku": "os_aitheros_monthly",
        "outright_sku": "os_aitheros_outright",
        "checkout_url": "https://aitherium.com/shop?sku=os_aitheros_monthly",
        "outright_checkout_url": "https://aitherium.com/shop?sku=os_aitheros_outright",
    },
    "uprizeos": {
        "tier": "uprizeos",
        "os_tier": "uprizeos",
        "label": "UprizeOS",
        "license_tier": "professional",
        "monthly_usd": 99,
        "outright_usd": 999,
        "renewal_yr_usd": 299,
        "unit": "per node · unlimited seats",
        "free_forever": False,
        "step_up_credit": True,
        "zero_bricking": True,
        "monthly_label": "$99/mo",
        "outright_label": "$999 outright",
        "outright_note": "Per node, unlimited team seats · perpetual + 1 yr signed updates · optional $299/yr renewal",
        "monthly_sku": "os_uprizeos_monthly",
        "outright_sku": "os_uprizeos_outright",
        "checkout_url": "https://aitherium.com/shop?sku=os_uprizeos_monthly",
        "outright_checkout_url": "https://aitherium.com/shop?sku=os_uprizeos_outright",
    },
    "fairies": {
        "tier": "fairies",
        "os_tier": "fairies",
        "label": "FAIRIES",
        "license_tier": "sovereign",
        "monthly_usd": 499,
        "fleet_monthly_usd": 799,
        "outright_usd": 2999,
        "renewal_yr_usd": 799,
        "unit": "up to 4 GPU nodes · $2,999/node outright",
        "free_forever": False,
        "step_up_credit": True,
        "zero_bricking": True,
        "monthly_label": "$499/mo",
        "fleet_monthly_label": "$799/mo fleet",
        "outright_label": "$2,999 outright",
        "outright_note": "Per node · Enterprise Multi-Node PO · optional $799/yr renewal · 100% step-up credit",
        "monthly_sku": "os_fairies_monthly",
        "outright_sku": "os_fairies_outright",
        "checkout_url": "https://aitherium.com/shop?sku=os_fairies_monthly",
        "outright_checkout_url": "https://aitherium.com/shop?sku=os_fairies_outright",
    },
}

# Graphical Fedora 42 desktop lineage: all 4 desktop shells (HomeOS, AitherOS, UprizeOS, FAIRIES)
# live inside the signed `ghcr.io/aitherium/awnix-homeos:stable` graphical desktop image so tier
# unlocks happen instantaneously in-place without cross-rebasing onto headless EL9 server images.
# Explicit /etc/awnix/edition.json `upgrade_images` maps (e.g. EL9 headless servers) are still honored.
DEFAULT_UPGRADE_IMAGES: Dict[str, str] = {
    "homeos": "ghcr.io/aitherium/awnix-homeos:stable",
    "hearth": "ghcr.io/aitherium/awnix-homeos:stable",
    "aitheros": "ghcr.io/aitherium/awnix-homeos:stable",
    "uprizeos": "ghcr.io/aitherium/awnix-homeos:stable",
    "fairies": "ghcr.io/aitherium/awnix-homeos:stable",
}

_STRICT_TARGET_ALIASES: Dict[str, str] = {
    "hearth": "hearth",
    "homeos": "hearth",
    "home": "hearth",
    "family": "hearth",
    "seed": "hearth",
    "aither-hearth": "hearth",
    "1": "hearth",
    "aitheros": "aitheros",
    "aither": "aitheros",
    "pro": "aitheros",
    "workstation": "aitheros",
    "dev": "aitheros",
    "2": "aitheros",
    "uprizeos": "uprizeos",
    "upriseos": "uprizeos",
    "uprize": "uprizeos",
    "business": "uprizeos",
    "enterprise": "uprizeos",
    "hydra": "uprizeos",
    "3": "uprizeos",
    "fairies": "fairies",
    "fairiesos": "fairies",
    "fairies.space": "fairies",
    "hpc": "fairies",
    "cluster": "fairies",
    "supercomputer": "fairies",
    "awnix-hpc": "fairies",
    "4": "fairies",
}

TIER_UPGRADE_META: Dict[str, Dict[str, Any]] = {
    "hearth": {
        "tier": "hearth",
        "os_tier": "homeos",
        "stage": 1,
        "glyph": "✿",
        "label": "HomeOS",
        "short_headline": "Hearth, Family & Local AitherSearch",
        "summary": "Calm, zero-clutter family desktop with Hearth spaces and 100% local $0 AitherSearch.",
        "highlights": [
            "Warm Hearth desktop & everyday life spaces",
            "100% private local AitherSearch ($0 offline)",
            "Zero developer, business, or cluster clutter",
        ],
        "accent": "#F5A642",
        "requires_full_os_image": False,
    },
    "aitheros": {
        "tier": "aitheros",
        "os_tier": "aitheros",
        "stage": 2,
        "glyph": "◈",
        "label": "AitherOS",
        "short_headline": "Personal AI, OpenCopilot & awcode",
        "summary": "Unlocks Sovereign AI Workstation with OpenCopilot, awcode, AitherShell, MCP Portal & local coding models.",
        "highlights": [
            "Personal AI Workstation with OpenCopilot & awcode",
            "AitherShell, MCP Portal, Router & local coding models",
            "Keeps all your HomeOS spaces, files & settings intact",
        ],
        "accent": "#38BDF8",
        "requires_full_os_image": True,
    },
    "uprizeos": {
        "tier": "uprizeos",
        "os_tier": "uprizeos",
        "stage": 3,
        "glyph": "▲",
        "label": "UprizeOS",
        "short_headline": "Hydra Business Suite & A2A Ops",
        "summary": "Unlocks Hydra Business Suite, a30.sh 5-specialist workforce, ZeroAuthy DC & Unified Server Manager.",
        "highlights": [
            "10-Headed OccupySaaS Hydra Business Suite & A2A Ops",
            "a30.sh 5-specialist workforce (Plutus, Themis, Lyra, Hera, Vera · Aitherium sign-in)",
            "ZeroAuthy Domain Controller, Caddy Ingress & Server Manager",
        ],
        "accent": "#34D399",
        "requires_full_os_image": True,
    },
    "fairies": {
        "tier": "fairies",
        "os_tier": "fairies",
        "stage": 4,
        "glyph": "✦",
        "label": "FAIRIES",
        "short_headline": "Full Unlocked Neural & Spatial Suite",
        "summary": "Unlocks Spatial OS, NeuralNet Universe, Beadspace, awzeal-3fs KV fabric, MoLoRA & /hpc GPU Cluster.",
        "highlights": [
            "Full unlocked NeuralNet Universe, Beadspace & Spatial OS",
            "Multi-node GPU Cluster OS, awboot PXE & /hpc Topology",
            "awzeal-3fs tiered KV, MoLoRA training & Swarm100K",
        ],
        "accent": "#E8B04A",
        "requires_full_os_image": True,
    },
}

# Canonical Progressive 4-Tier OS Capability Ladder (HomeOS -> AitherOS -> UprizeOS -> Fairies)
TIER_CAPABILITIES: Dict[str, Dict[str, Any]] = {
    "hearth": {
        "tier": "hearth",
        "stage": 1,
        "label": "HomeOS",
        "summary": "Hearth (openaw.org) + Local AitherSearch ($0)",
        "hearth_openaw": True,
        "aithersearch_local": True,
        "opencopilot": False,
        "hydra_business": False,
        "a30_specialists": False,
        "fairies_cluster": False,
        "neuralnet_universe": False,
        "all_unlocked": False,
        "engines": ["hearth", "openaw", "aithersearch"],
        "allowed_specialists": [],
    },
    "aitheros": {
        "tier": "aitheros",
        "stage": 2,
        "label": "AitherOS",
        "summary": "HomeOS + openCopilot.dev Fully Integrated",
        "hearth_openaw": True,
        "aithersearch_local": True,
        "opencopilot": True,
        "hydra_business": False,
        "a30_specialists": False,
        "fairies_cluster": False,
        "neuralnet_universe": False,
        "all_unlocked": False,
        "engines": ["hearth", "openaw", "aithersearch", "opencopilot"],
        "allowed_specialists": [],
    },
    "uprizeos": {
        "tier": "uprizeos",
        "stage": 3,
        "label": "UprizeOS",
        "summary": "AitherOS + Hydra Business Suite + a30.sh 5-Specialist Workforce",
        "hearth_openaw": True,
        "aithersearch_local": True,
        "opencopilot": True,
        "hydra_business": True,
        "a30_specialists": True,
        "fairies_cluster": False,
        "neuralnet_universe": False,
        "all_unlocked": False,
        "engines": ["hearth", "openaw", "aithersearch", "opencopilot", "hydra", "a30"],
        "allowed_specialists": ["plutus", "themis", "lyra", "hera", "vera"],
    },
    "fairies": {
        "tier": "fairies",
        "stage": 4,
        "label": "FAIRIES",
        "summary": "All Tiers + Fairies Cluster, Beadspace, NeuralNet Universe & HPC Fully Unlocked",
        "hearth_openaw": True,
        "aithersearch_local": True,
        "opencopilot": True,
        "hydra_business": True,
        "a30_specialists": True,
        "fairies_cluster": True,
        "neuralnet_universe": True,
        "all_unlocked": True,
        "engines": ["hearth", "openaw", "aithersearch", "opencopilot", "hydra", "a30", "fairies", "neuralnet", "hpc"],
        "allowed_specialists": ["plutus", "themis", "lyra", "hera", "vera"],
    },
}

_FALLBACK_TIERS: Dict[str, Dict[str, Any]] = {
    "hearth": {
        "stage": 1,
        "id": "hearth",
        "ui_shell": "hearth",
        "ui_mode": "hearth",
        "aliases": ["hearth", "homeos", "home", "family", "seed", "aither-hearth", "1"],
        "glyph": "✿",
        "label": "HomeOS",
        "short_label": "HomeOS",
        "role": "Home",
        "level": "Tier 1 · Consumer & Family Desktop",
        "target_user": "Families, parents, kids, and everyday home users",
        "domain": "Calm everyday home assistant, private family spaces, zero-jargon local defaults",
        "tagline": "Personal & Family Only · Calm Family Desktop & GobboNet Local Companion",
        "description": "Personal & Family Only — warm OLED home desktop with plain-English family spaces (Recipes, Budget, Study, Journal) and local-only GobboNet; zero business or developer clutter.",
        "brand_defaults": {
            "brand": "HomeOS",
            "slug": "hearth",
            "subtitle": "Family Seed OS",
            "portal_url": "https://aitherium.com/os/",
            "accent": "#F5A642",
            "accent_alt": "#e07a5f",
        },
        "theme_preset": "hearth",
        "palette": {
            "bg_void": "#07080B",
            "bg_mid": "#0C0E14",
            "bg_center": "#13151A",
            "primary": "#F5A642",
            "secondary": "#e07a5f",
            "highlight": "#ffcf5c",
            "card_bg": "rgba(10, 12, 18, 0.96)",
        },
        "bottom_clearance_px": 0,
        "default_ai": "gobbonet",
        "default_ai_label": "GobboNet",
        "default_ai_url": "http://127.0.0.1:4196",
        "default_ai_mcp": "http://127.0.0.1:4196/mcp",
        "default_ai_bin": "awnix-gobbonet",
        "default_apps": [
            "awnix-strata-files",
            "aither-browser",
            "aither-mail",
            "awnix-calendar",
            "aitherone",
            "awnix-media-viewer",
            "artcraft",
            "gobbonet",
            "awnix-theme-studio",
        ],
        "default_services": ["awnix-hearth-desktop.service", "awnix-gobbonet.service", "aither-artcraft-bridge.service", "aither-one.service"],
        "hidden_surfaces": ["company_brain", "molora_chips", "a2a_agent_chips", "swarm_pulse", "mmo_hotbar", "left_rail", "right_rail", "cloud_byok_default", "skydive_engine_toggle"],
        "capabilities": ["local_only_spaces", "gobbonet_chat", "family_safe_guard", "plain_english_guide", "calm_mode"],
        "flagship_demo_flow": {
            "id": "homeos-family-demo",
            "title": "60s Calm Family Home Demo",
            "steps": [
                "Open warm zero-jargon HomeOS canvas (no developer/enterprise menus)",
                "Ask in plain English to grow a family Dinner Planner or Study Helper space",
                "Open GobboNet local companion or Guide-me helper with 100% on-device privacy",
            ],
        },
        "actionbar_profile": {
            "density": "calm",
            "default_visible": False,
            "allowed_lanes": ["ask", "guide", "apps"],
            "quick_actions": ["ask_gobbonet", "grow_space", "guide_me", "calm_mode"],
            "context_privacy": "strict_local_redacted",
            "company_brain": False,
            "computer_use_default": "guide",
        },
        "model_policy_profile": {
            "routing_mode": "local_only",
            "default_lane": "local_fast_safe",
            "max_tier_auto": 1,
            "allow_cloud_byok": False,
            "allow_mesh_burst": False,
            "vram_guard": "yield_to_media_cpu_4b",
            "default_hint": "local-omni-safe",
        },
        "voice_ctrl_profile": {
            "persona": "warm_family",
            "voice_id": "chatterbox:hearth",
            "speed": 0.96,
            "exaggeration": 0.45,
            "tone": "gentle_plain_english",
            "confirm_risk_min": "medium",
            "allowed_ctrl_scopes": ["audio", "display", "calm", "apps", "shell_switch"],
            "blocked_ctrl_scopes": ["services_stop", "firewall", "tenant", "cluster", "gpu_posture"],
            "audit_log": False,
        },
    },
    "aitheros": {
        "stage": 2,
        "id": "aitheros",
        "ui_shell": "aitheros",
        "ui_mode": "power",
        "aliases": ["aitheros", "pro", "command", "expanded", "classic", "power", "workstation", "2"],
        "glyph": "◈",
        "label": "AitherOS",
        "short_label": "AitherOS",
        "role": "Pro",
        "level": "Tier 2 · Sovereign AI Operator Workstation",
        "target_user": "Developers, AI operators, builders, and sovereign power users",
        "domain": "DarkGlass multi-agent command cockpit, local-first coding, terminal, and companion fairies",
        "tagline": "Dev & Platform OS · Obsidian + Electric Blue · awcopilot + OpenAW",
        "description": "Clean fast Dev & Platform OS — Obsidian + Electric Blue (#38BDF8) / Platinum workstation with awcopilot right-rail, Action Bar, AitherShell, Mission Control, Strata Files, Expeditions, OpenAW, and companion fairies.",
        "brand_defaults": {
            "brand": "AitherOS",
            "slug": "aitherium",
            "subtitle": "Sovereign AI Workstation",
            "portal_url": "https://app.aitherium.com",
            "accent": "#6ea8fe",
            "accent_alt": "#9096a2",
        },
        "theme_preset": "aitherium-obsidian",
        "palette": {
            "bg_void": "#111214",
            "bg_mid": "#16181c",
            "bg_center": "#1f2228",
            "primary": "#6ea8fe",
            "secondary": "#9096a2",
            "highlight": "#9cc2fe",
            "card_bg": "rgba(22, 24, 28, 0.94)",
        },
        "bottom_clearance_px": 64,
        "default_ai": "awcopilot",
        "default_ai_label": "awcopilot",
        "default_ai_url": "http://127.0.0.1:47931",
        "default_ai_bin": "awdesk",
        "default_apps": ["terminal", "awcopilot", "browser", "files", "mission-control", "expeditions", "aitherone"],
        "default_services": ["aither-desktop.service", "awnix-mission-control.service", "awnix-right-handle.service", "aither-one.service"],
        "hidden_surfaces": ["family_seed_starters", "workos_org_admin_chrome"],
        "capabilities": ["darkglass_cockpit", "awcopilot", "multi_agent_command", "companion_fairies", "local_first_tools", "decision_cards"],
        "flagship_demo_flow": {
            "id": "aitheros-operator-demo",
            "title": "60s Sovereign Operator Workstation Demo",
            "steps": [
                "Land on DarkGlass Operator Cockpit with quick-launch actions (AitherShell, awcopilot, Mission Control, Expeditions)",
                "Use Action Bar or voice to launch multi-agent coding/system command with live context pill",
                "Inspect Decision Card approval + companion fairies working locally with $0 VRAM-safe routing",
            ],
        },
        "actionbar_profile": {
            "density": "compact",
            "default_visible": True,
            "allowed_lanes": ["command", "agents", "windows", "context", "tools"],
            "quick_actions": ["terminal", "awcopilot", "files", "mission_control", "decisions", "drive"],
            "context_privacy": "operator_scoped",
            "company_brain": True,
            "computer_use_default": "drive",
        },
        "model_policy_profile": {
            "routing_mode": "local_first",
            "default_lane": "sovereign_operator",
            "max_tier_auto": 2,
            "allow_cloud_byok": "policy_opt_in",
            "allow_mesh_burst": True,
            "vram_guard": "12gb_aware_drain",
            "default_hint": "awzeal-local-or-mesh-35b",
        },
        "voice_ctrl_profile": {
            "persona": "tactical_operator",
            "voice_id": "chatterbox:aither",
            "speed": 1.08,
            "exaggeration": 0.35,
            "tone": "crisp_concise",
            "confirm_risk_min": "high",
            "allowed_ctrl_scopes": ["all_workstation"],
            "blocked_ctrl_scopes": [],
            "audit_log": False,
        },
    },
    "uprizeos": {
        "stage": 3,
        "id": "uprizeos",
        "ui_shell": "uprizeos",
        "ui_mode": "activity",
        "aliases": ["uprizeos", "upriseos", "uprize", "uprize-server", "business-server", "org-server", "enterprise", "business", "spatial", "3d", "activity", "new", "3"],
        "glyph": "▲",
        "label": "UprizeOS",
        "short_label": "UprizeOS",
        "role": "Business Server",
        "level": "Tier 3 · Business & Organization Server OS",
        "form_factors": ["server-core", "desktop-experience"],
        "target_user": "Businesses, organizations, IT admins, revenue/ops teams, and sovereign server operators",
        "domain": "Business & Organization Server OS (Server Core headless :9443 + Desktop Experience :47940 with Server Manager): pure Apache-2.0 ZeroAuthy Domain Controller, full 6-app OccupySaaS Business Suite, split-horizon Caddy Ingress & internal CA, 1-Code Workstation Domain Join & awsettings GPO, Backends, Proton Suite, A2UI & Spatial XR",
        "tagline": "Business & Enterprise · 10-Headed OccupySaaS Hydra · Autonomous Ops · 4 Sovereign Roles",
        "description": "Business & Enterprise — 10-Headed OccupySaaS Hydra + Autonomous Ops + 4 Sovereign Roles (ZeroAuthy DC, Caddy Ingress, Unified Server Manager; no 1M particles or Planet Earth).",
        "brand_defaults": {
            "brand": "UprizeOS",
            "slug": "uprize",
            "subtitle": "Business & Organization Server OS",
            "portal_url": "https://uprize.aitherium.com/",
            "accent": "#10b981",
            "accent_alt": "#f97316",
        },
        "theme_preset": "uprizeos",
        "palette": {
            "bg_void": "#030508",
            "bg_mid": "#040c0d",
            "bg_center": "#061a16",
            "primary": "#10b981",
            "secondary": "#38bdf8",
            "highlight": "#6ee7b7",
            "card_bg": "rgba(8, 16, 18, 0.90)",
        },
        "bottom_clearance_px": 64,
        "default_ai": "spatial-agentic",
        "default_ai_label": "Spatial A2UI · MCP-to-UI · awkit",
        "default_ai_url": "http://127.0.0.1:47940",
        "a2ui_url": "http://127.0.0.1:9454",
        "awdive_url": "http://127.0.0.1:9452",
        "xr_url": "http://127.0.0.1:9455",
        "default_apps": ["server-manager", "workos", "occupysaas", "salescompel", "backends", "proton", "zeroauthy", "browser", "terminal"],
        "default_services": [
            "awnix-uprize-desktop.service",
            "awnix-gestures.service",
            "awnix-a2ui-host.service",
            "awdive.service",
            "awnix-stt.service",
            "awnix-stt-shim.service",
            "awnix-fairy-voice.service",
        ],
        "hidden_surfaces": ["aitheros_mmo_hotbar", "aitheros_side_rails", "family_seed_starters"],
        "capabilities": [
            "server_manager",
            "server_core_headless",
            "desktop_experience",
            "zeroauthy_dc",
            "occupysaas_6app_suite",
            "caddy_split_horizon_ingress",
            "workstation_domain_join",
            "awsettings_gpo",
            "awdit_audit_trail",
            "awrun_comet_aitherzero_deploy",
            "workos_parity",
            "authkit_radar",
            "fairies_uplink",
            "salescompel_crm",
            "backends_hub",
            "spatial_3d",
            "gestures",
            "voice",
            "agentic",
            "a2ui",
            "mcp_to_ui",
            "awkit",
        ],
        "flagship_demo_flow": {
            "id": "uprizeos-business-server-demo",
            "title": "60s Business & Organization Server OS Demo",
            "steps": [
                "Open Unified Server Manager (Core Roles, Business Solutions, 1-Click Blueprints) and preview Small Business in a Box dry-run plan",
                "Deploy pure Apache-2.0 ZeroAuthy DC + OccupySaaS Suite with split-horizon Caddy Ingress (*.acme.internal internal CA TLS)",
                "Mint a signed 1-Code Workstation Domain Join code with awsettings Group Policy (GPO) and inspect tamper-evident awdit receipts",
            ],
        },
        "actionbar_profile": {
            "density": "adaptive",
            "default_visible": True,
            "allowed_lanes": ["ring", "window", "agents", "enterprise", "xr"],
            "quick_actions": ["server_manager", "workos", "crm", "backends", "generate_ui", "xr_toggle", "drive"],
            "context_privacy": "tenant_audit_scoped",
            "company_brain": True,
            "computer_use_default": "drive_audited",
        },
        "model_policy_profile": {
            "routing_mode": "local_first",
            "default_lane": "enterprise_policy",
            "max_tier_auto": 3,
            "allow_cloud_byok": "tenant_policy",
            "allow_mesh_burst": True,
            "vram_guard": "12gb_aware_drain",
            "default_hint": "tenant-backends-tab",
        },
        "voice_ctrl_profile": {
            "persona": "enterprise_exec",
            "voice_id": "chatterbox:vera",
            "speed": 1.02,
            "exaggeration": 0.30,
            "tone": "professional_clear",
            "confirm_risk_min": "medium",
            "allowed_ctrl_scopes": ["audio", "display", "xr", "windows", "apps", "shell_switch", "workos_read", "server_manager_plan"],
            "blocked_ctrl_scopes": ["firewall_disable"],
            "audit_log": True,
        },
    },
    "fairies": {
        "stage": 4,
        "id": "fairies",
        "ui_shell": "fairies",
        "ui_mode": "fairies",
        "aliases": ["fairies", "fairiesos", "fairies.space", "hpc", "cluster", "supercomputer", "server", "server-os", "awnix-hpc", "4"],
        "glyph": "✦",
        "label": "FAIRIES",
        "short_label": "FAIRIES",
        "role": "AI Supercomputer & GPU Cluster",
        "level": "Tier 4 · AI Supercomputer & Multi-Node GPU Cluster OS",
        "target_user": "AI infrastructure/HPC engineers, bare-metal GPU rack operators, and multi-node cluster administrators",
        "domain": "AI Supercomputer & Multi-Node GPU Cluster OS: bare-metal awboot PXE/bootc provisioning, awzeal-3fs distributed KV fabric, MoLoRA continual training, Swarm100K microagent swarms, and multi-server cluster orchestration with optional OIDC/SCIM & compute uplink from UprizeOS servers",
        "tagline": "Tier 4 · FAIRIES THE Spatial OS & AI Supercomputer Cluster (1M Particles · Planet Earth · Spatial Rings · a30.sh)",
        "description": "FAIRIES (a30.sh / fairies.space) is THE Spatial OS — owns 1M WebGL2 particles, Planet Earth, Spatial Rings, and AI Supercomputer & Multi-Node GPU Cluster OS (awboot PXE/bootc, awzeal-3fs KV, MoLoRA, Swarm100K).",
        "planes": {
            "control_plane": {
                "label": "Multi-Server Cluster Control Plane",
                "services": ["Multi-Server Cluster Orchestration", "Optional UprizeOS OIDC/SCIM & Compute Uplink", "AitherSecrets Vault", "AitherRegistry", "AitherFlow + AitherComet"],
                "role": "Coordinates multi-node GPU fleets, optional UprizeOS compute uplinks, signed artifacts, and cluster-wide governance",
            },
            "compute_plane": {
                "label": "AI Supercomputer Compute Plane",
                "services": ["awnix bootc + awboot PXE", "awzeal-core + awzeal-3fs KV", "AitherApex-284B/552B Inference", "Certified MoLoRA Training", "Swarm100K Distributed Orchestration"],
                "role": "Bare-metal GPU racks, DGX Spark / Blackwell supernodes, distributed inference, Swarm100K & continual MoLoRA training",
            },
        },
        "companion_fairies_note": "Distinct from lowercase cross-tier companion fairies (awdesk orbiting agent sprites & awnix-fairy-voice narrator).",
        "brand_defaults": {
            "brand": "FAIRIES",
            "slug": "fairies",
            "subtitle": "AI Supercomputer & HPC Cluster OS",
            "portal_url": "https://fairies.space/",
            "accent": "#e8b04a",
            "accent_alt": "#38bdf8",
        },
        "theme_preset": "fairies",
        "palette": {
            "bg_void": "#03040a",
            "bg_mid": "#060917",
            "bg_center": "#0d1228",
            "primary": "#e8b04a",
            "secondary": "#38bdf8",
            "highlight": "#ffd479",
            "card_bg": "rgba(10, 14, 28, 0.92)",
        },
        "bottom_clearance_px": 0,
        "default_ai": "awzeal-cluster",
        "default_ai_label": "awzeal-core · 3FS KV · MoLoRA · Swarm100K",
        "default_ai_url": "http://127.0.0.1:47940",
        "hpc_url": "http://127.0.0.1:47942/hpc",
        "web_url": "https://fairies.space/",
        "default_apps": ["fairies-hpc", "workos-fleet", "model-forge", "aither-flow", "aither-registry", "terminal"],
        "default_services": ["awnix-uprize-desktop.service"],
        "hidden_surfaces": ["family_seed_starters", "family_popover_items", "aitheros_mmo_hotbar", "aitheros_side_rails"],
        "capabilities": [
            "spatial_3d",
            "webgl2_particles",
            "planet_earth",
            "spatial_rings",
            "ai_supercomputer",
            "multi_node_gpu_cluster",
            "awboot_pxe",
            "awzeal_3fs",
            "molora",
            "swarm100k",
            "multi_server_orchestration",
            "server_control_plane",
            "workos_fleet_host",
            "hpc_cluster",
            "pxe_bootc",
            "cluster_estimator",
        ],
        "flagship_demo_flow": {
            "id": "fairies-dual-plane-demo",
            "title": "60s AI Supercomputer & GPU Cluster Demo",
            "steps": [
                "Inspect live Dual-Plane HUD: Multi-Server Cluster Control Plane alongside Bare-Metal GPU Compute Plane (awboot PXE + AitherMesh rack)",
                "Open /hpc Topology & Capacity Estimator with verified awzeal-3fs KV, MoLoRA & Swarm100K silicon receipts",
                "Dispatch live cluster/fabric inspection or link an UprizeOS Business Server compute uplink",
            ],
        },
        "actionbar_profile": {
            "density": "telemetry",
            "default_visible": False,
            "allowed_lanes": ["cluster", "control_plane", "fabric", "terminal"],
            "quick_actions": ["topology_hpc", "workos_fleet", "mesh_probe", "forge_tiers", "terminal"],
            "context_privacy": "cluster_ops_no_pii",
            "company_brain": False,
            "computer_use_default": "operator_explicit",
        },
        "model_policy_profile": {
            "routing_mode": "local_first",
            "default_lane": "cluster_hpc",
            "max_tier_auto": 2,
            "allow_cloud_byok": False,
            "allow_mesh_burst": True,
            "vram_guard": "cluster_scheduler",
            "default_hint": "awzeal-cluster-35b-284b",
        },
        "voice_ctrl_profile": {
            "persona": "cluster_commander",
            "voice_id": "chatterbox:lyra",
            "speed": 1.04,
            "exaggeration": 0.65,
            "tone": "expressive_precise",
            "confirm_risk_min": "high",
            "allowed_ctrl_scopes": ["all_cluster_ops"],
            "blocked_ctrl_scopes": [],
            "audit_log": True,
        },
    },
}

_CACHE_LOCK = threading.Lock()
_CONTRACT_CACHE: Optional[Dict[str, Any]] = None
_CONTRACT_CACHE_PATH: Optional[str] = None
_CONTRACT_CACHE_MTIME: float = 0.0


def _candidate_contract_paths(home: Optional[Path] = None) -> List[Path]:
    h = home or Path.home()
    here = Path(__file__).resolve().parent
    cands: List[Path] = []
    env_p = os.environ.get("AWNIX_TIER_PROFILES_PATH", "").strip()
    if env_p:
        cands.append(Path(env_p).expanduser())
    cands.extend([
        here.parent.parent / "packages" / "shell-contract" / "tier-profiles.json",
        h / ".local" / "share" / "awnix" / "shell-contract" / "tier-profiles.json",
        Path("/usr/share/awnix/shell-contract/tier-profiles.json"),
    ])
    return cands


def load_tier_contract(*, home: Optional[Path] = None, force: bool = False) -> Dict[str, Any]:
    """Load canonical tier-profiles.json with mtime caching and embedded stdlib fallback."""
    global _CONTRACT_CACHE, _CONTRACT_CACHE_PATH, _CONTRACT_CACHE_MTIME
    with _CACHE_LOCK:
        for cand in _candidate_contract_paths(home=home):
            if cand.is_file():
                try:
                    mt = cand.stat().st_mtime
                    if not force and _CONTRACT_CACHE is not None and _CONTRACT_CACHE_PATH == str(cand) and _CONTRACT_CACHE_MTIME == mt:
                        return copy.deepcopy(_CONTRACT_CACHE)
                    raw = json.loads(cand.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(raw, dict) and isinstance(raw.get("tiers"), dict):
                        _CONTRACT_CACHE = raw
                        _CONTRACT_CACHE_PATH = str(cand)
                        _CONTRACT_CACHE_MTIME = mt
                        return copy.deepcopy(raw)
                except Exception:
                    continue
        return {
            "version": "1.0.0",
            "status": "fallback",
            "order": list(CANONICAL_TIER_ORDER),
            "config_paths": {
                "primary": "~/.config/awnix/desktop.json",
                "fallback": "~/.config/aither/desktop.json",
                "live_theme": "~/.config/awnix/theme/darkglass-live.json",
                "status_url": "http://127.0.0.1:47936/status",
            },
            "tiers": copy.deepcopy(_FALLBACK_TIERS),
        }


def _alias_map(contract: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    c = contract if isinstance(contract, dict) else load_tier_contract()
    tiers = c.get("tiers") if isinstance(c.get("tiers"), dict) else _FALLBACK_TIERS
    amap: Dict[str, str] = {}
    for tid in CANONICAL_TIER_ORDER:
        t = tiers.get(tid) or _FALLBACK_TIERS[tid]
        amap[tid] = tid
        for alias in (t.get("aliases") or []):
            s = str(alias or "").strip().lower()
            if s:
                amap[s] = tid
    return amap


def normalize_tier_id(raw: Any, *, default: str = "aitheros", current: Optional[str] = None) -> str:
    """Normalize any tier alias or relative step ('next'|'prev') into one of CANONICAL_TIER_ORDER."""
    t = str(raw or "").strip().lower()
    amap = _alias_map()
    if t in amap:
        return amap[t]
    if t in ("next", "prev"):
        cur = amap.get(str(current or default).strip().lower(), default if default in CANONICAL_TIER_ORDER else "aitheros")
        idx = CANONICAL_TIER_ORDER.index(cur)
        step = 1 if t == "next" else -1
        return CANONICAL_TIER_ORDER[(idx + step) % len(CANONICAL_TIER_ORDER)]
    return default if default in CANONICAL_TIER_ORDER else "aitheros"


def get_tier_capabilities(tier_id: Any = None, *, home: Optional[Path] = None) -> Dict[str, Any]:
    """Return a deepcopy of the canonical progressive capability flags for a tier."""
    if tier_id is None or str(tier_id).strip() == "":
        tid = read_active_tier(home=home)["tier"]
    else:
        tid = normalize_tier_id(tier_id)
    return copy.deepcopy(TIER_CAPABILITIES.get(tid, TIER_CAPABILITIES["aitheros"]))


def get_tier_profile(tier_id: Any, *, home: Optional[Path] = None) -> Dict[str, Any]:
    """Return a deepcopy of the canonical Tier Profile dict."""
    tid = normalize_tier_id(tier_id)
    c = load_tier_contract(home=home)
    tiers = c.get("tiers") if isinstance(c.get("tiers"), dict) else _FALLBACK_TIERS
    prof = copy.deepcopy(tiers.get(tid) or _FALLBACK_TIERS[tid])
    prof["tier_capabilities"] = copy.deepcopy(TIER_CAPABILITIES.get(tid, TIER_CAPABILITIES["aitheros"]))
    return prof


def get_all_tier_profiles(*, home: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Return all 4 canonical Tier Profile dicts in stage order (1..4)."""
    c = load_tier_contract(home=home)
    tiers = c.get("tiers") if isinstance(c.get("tiers"), dict) else _FALLBACK_TIERS
    return [copy.deepcopy(tiers.get(tid) or _FALLBACK_TIERS[tid]) for tid in CANONICAL_TIER_ORDER]


def get_actionbar_profile(tier_id: Any, *, home: Optional[Path] = None) -> Dict[str, Any]:
    return copy.deepcopy(get_tier_profile(tier_id, home=home).get("actionbar_profile") or {})


def get_model_policy_profile(tier_id: Any, *, home: Optional[Path] = None) -> Dict[str, Any]:
    return copy.deepcopy(get_tier_profile(tier_id, home=home).get("model_policy_profile") or {})


def get_voice_ctrl_profile(tier_id: Any, *, home: Optional[Path] = None) -> Dict[str, Any]:
    return copy.deepcopy(get_tier_profile(tier_id, home=home).get("voice_ctrl_profile") or {})


def ui_mode_for_tier(tier_id: Any) -> str:
    tid = normalize_tier_id(tier_id)
    return str(get_tier_profile(tid).get("ui_mode") or ("hearth" if tid == "hearth" else ("activity" if tid == "uprizeos" else ("fairies" if tid == "fairies" else "power"))))


def brand_defaults_for_tier(tier_id: Any, *, home: Optional[Path] = None) -> Dict[str, Any]:
    prof = get_tier_profile(tier_id, home=home)
    bd = dict(prof.get("brand_defaults") or {})
    bd.setdefault("glyph", prof.get("glyph", "◈"))
    bd.setdefault("label", prof.get("label", "AitherOS"))
    bd.setdefault("theme_preset", prof.get("theme_preset", "aitherium-obsidian"))
    return bd


def resolve_desktop_config_path(home: Optional[Path] = None) -> Path:
    """Return canonical ~/.config/awnix/desktop.json (falling back to ~/.config/aither/desktop.json if only fallback exists)."""
    h = home or Path.home()
    primary = h / ".config" / "awnix" / "desktop.json"
    if primary.is_file():
        return primary
    legacy = h / ".config" / "aither" / "desktop.json"
    if legacy.is_file():
        return legacy
    return primary


def tier_to_os_tier(tier_id: Any) -> str:
    """Map canonical tier/shell id ('hearth'|'aitheros'|'uprizeos'|'fairies') to OS tier id ('homeos'|...)."""
    tid = normalize_tier_id(tier_id, default="aitheros")
    return "homeos" if tid == "hearth" else tid


def parse_strict_target_tier(raw: Any) -> Optional[str]:
    """Strictly parse a target OS tier/shell name into CANONICAL_TIER_ORDER or return None."""
    s = str(raw or "").strip().lower()
    if not s:
        return None
    return _STRICT_TARGET_ALIASES.get(s)


def _resolve_edition_path(edition_path: Optional[Path] = None) -> Path:
    if edition_path is not None:
        return Path(edition_path)
    env_p = str(os.environ.get("AWNIX_EDITION_JSON_PATH") or "").strip()
    if env_p:
        return Path(env_p).expanduser()
    return DEFAULT_EDITION_PATH


def _atomic_write_json_file(path: Path, data: Dict[str, Any], *, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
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


def _read_json_file_dict(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8", errors="ignore") or "{}")
        return loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def _apply_image_channel(image_ref: str, channel: Optional[str]) -> str:
    ref = str(image_ref or "").strip()
    if not ref or not channel:
        return ref
    ch = str(channel).strip().lower()
    if ch not in ("stable", "beta"):
        return ref
    if "@" in ref:
        return ref
    last_slash = ref.rfind("/")
    last_colon = ref.rfind(":")
    if last_colon > last_slash:
        return f"{ref[:last_colon]}:{ch}"
    return f"{ref}:{ch}"


def read_system_edition(*, edition_path: Optional[Path] = None) -> Dict[str, Any]:
    """Read baked OS edition metadata from /etc/awnix/edition.json (or AWNIX_EDITION_JSON_PATH)."""
    ed_p = _resolve_edition_path(edition_path)
    raw = _read_json_file_dict(ed_p)
    present = bool(ed_p.is_file() and raw)

    raw_edition = str(raw.get("edition") or "").strip().lower()
    raw_os_tier = str(raw.get("os_tier") or "").strip().lower()
    raw_shell = str(raw.get("ui_shell") or "").strip().lower()
    raw_variant = str(raw.get("variant") or "").strip()
    bootc_image = str(raw.get("bootc_image") or "").strip()
    default_channel = str(raw.get("default_channel") or "stable").strip().lower()
    if default_channel not in ("stable", "beta"):
        default_channel = "stable"

    is_pure_homeos = bool(
        present
        and (
            raw_edition in ("homeos", "hearth", "home")
            or raw_os_tier in ("homeos", "hearth", "home")
        )
    )

    if is_pure_homeos:
        norm_edition = "homeos"
        norm_os_tier = "homeos"
        norm_shell = "hearth"
    elif present:
        parsed = (
            parse_strict_target_tier(raw_shell)
            or parse_strict_target_tier(raw_os_tier)
            or parse_strict_target_tier(raw_edition)
        )
        norm_shell = parsed or "aitheros"
        norm_os_tier = tier_to_os_tier(norm_shell)
        norm_edition = raw_edition or norm_os_tier
    else:
        norm_edition = ""
        norm_os_tier = ""
        norm_shell = ""

    # Merge upgrade image map from edition.json over canonical defaults
    upgrade_images: Dict[str, str] = {
        k: _apply_image_channel(v, default_channel) for k, v in DEFAULT_UPGRADE_IMAGES.items()
    }
    raw_img_map = (
        raw.get("upgrade_images")
        or raw.get("bootc_images")
        or raw.get("rebase_images")
        or raw.get("images")
    )
    if isinstance(raw_img_map, dict):
        for k, v in raw_img_map.items():
            img = str(v or "").strip()
            if not img:
                continue
            kt = parse_strict_target_tier(k)
            if kt == "hearth":
                upgrade_images["homeos"] = img
                upgrade_images["hearth"] = img
            elif kt:
                upgrade_images[kt] = img

    raw_targets = raw.get("upgrade_targets")
    upgrade_targets: List[str] = []
    if isinstance(raw_targets, list):
        for item in raw_targets:
            kt = parse_strict_target_tier(item)
            if kt:
                os_t = tier_to_os_tier(kt)
                if os_t not in upgrade_targets:
                    upgrade_targets.append(os_t)
    if not upgrade_targets:
        upgrade_targets = ["aitheros", "uprizeos", "fairies"] if is_pure_homeos else ["homeos", "aitheros", "uprizeos", "fairies"]

    upgradable = bool(raw.get("upgradable", True))
    upgrade_helper = str(raw.get("upgrade_helper") or "awnix-edition-upgrade").strip() or "awnix-edition-upgrade"
    label = str(raw.get("label") or ("HomeOS" if is_pure_homeos else ("AitherOS" if present else ""))).strip()
    if is_pure_homeos and not bootc_image:
        bootc_image = upgrade_images["homeos"]

    return {
        "present": present,
        "path": str(ed_p),
        "schema": int(raw.get("schema") or 1),
        "edition": norm_edition,
        "os_tier": norm_os_tier,
        "ui_shell": norm_shell,
        "label": label,
        "variant": raw_variant or ("awnix-homeos" if is_pure_homeos else ""),
        "bootc_image": bootc_image,
        "default_channel": default_channel,
        "is_pure_homeos": is_pure_homeos,
        "upgradable": upgradable,
        "upgrade_targets": upgrade_targets,
        "upgrade_images": upgrade_images,
        "upgrade_helper": upgrade_helper,
        "raw": raw,
    }


def is_pure_homeos_edition(*, edition_path: Optional[Path] = None) -> bool:
    """Return True when /etc/awnix/edition.json marks this OS image as Pure HomeOS."""
    return bool(read_system_edition(edition_path=edition_path).get("is_pure_homeos"))


def read_active_tier(
    *,
    home: Optional[Path] = None,
    fallback_http: bool = False,
    status_url: str = "http://127.0.0.1:47936/status",
    edition_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Read the live active OS tier from desktop.json -> darkglass-live.json -> /etc/awnix/edition.json -> default."""
    h = home or Path.home()
    cfg_p = resolve_desktop_config_path(home=h)
    edition = read_system_edition(edition_path=edition_path)
    raw: Dict[str, Any] = {}
    source = "default"
    if cfg_p.is_file():
        try:
            loaded = json.loads(cfg_p.read_text(encoding="utf-8", errors="ignore") or "{}")
            if isinstance(loaded, dict):
                raw = loaded
                source = str(cfg_p)
        except Exception:
            pass
    if not raw and fallback_http:
        try:
            with urllib.request.urlopen(status_url, timeout=0.35) as resp:
                if resp.status == 200:
                    loaded = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
                    if isinstance(loaded, dict):
                        raw = loaded
                        source = status_url
        except Exception:
            pass
    if not raw:
        dg_p = h / ".config" / "awnix" / "theme" / "darkglass-live.json"
        if dg_p.is_file():
            try:
                loaded = json.loads(dg_p.read_text(encoding="utf-8", errors="ignore") or "{}")
                if isinstance(loaded, dict):
                    raw = loaded
                    source = str(dg_p)
            except Exception:
                pass

    raw_shell = str(raw.get("ui_shell") or raw.get("os_tier") or "").strip().lower()
    if raw_shell:
        tier = normalize_tier_id(raw_shell, default="aitheros")
    elif edition.get("is_pure_homeos"):
        tier = "hearth"
        source = str(edition.get("path") or DEFAULT_EDITION_PATH)
    elif edition.get("present") and edition.get("ui_shell"):
        tier = normalize_tier_id(edition.get("ui_shell"), default="aitheros")
        source = str(edition.get("path") or DEFAULT_EDITION_PATH)
    else:
        tier = "aitheros"

    layout_mode = str(raw.get("layout_mode") or "command").strip().lower()
    is_zen = layout_mode in ("zen", "minimal")
    return {
        "tier": tier,
        "os_tier": tier_to_os_tier(tier),
        "ui_shell": tier,
        "layout_mode": layout_mode,
        "zen": is_zen,
        "config_path": str(cfg_p),
        "source": source,
        "edition": edition,
        "is_pure_homeos": bool(edition.get("is_pure_homeos")),
        "profile": get_tier_profile(tier, home=h),
    }


def is_homeos_isolated(
    *,
    home: Optional[Path] = None,
    edition_path: Optional[Path] = None,
) -> bool:
    """Return True when the active machine is operating in isolated HomeOS mode (no dev/enterprise/FAIRIES clutter)."""
    h = home or Path.home()
    act = read_active_tier(home=h, edition_path=edition_path)
    return act["tier"] == "hearth"


def _upgrade_state_path(home: Optional[Path] = None) -> Path:
    h = home or Path.home()
    return h / ".config" / "awnix" / "edition-upgrade-state.json"


def read_upgrade_state(*, home: Optional[Path] = None) -> Dict[str, Any]:
    """Read persisted ~/.config/awnix/edition-upgrade-state.json receipt."""
    p = _upgrade_state_path(home=home)
    raw = _read_json_file_dict(p)
    return {
        "schema": int(raw.get("schema") or 1),
        "path": str(p),
        "exists": bool(p.is_file() and raw),
        "original_edition": str(raw.get("original_edition") or ""),
        "previous_tier": str(raw.get("previous_tier") or ""),
        "active_tier": str(raw.get("active_tier") or ""),
        "os_tier": str(raw.get("os_tier") or ""),
        "bootc_staged": bool(raw.get("bootc_staged", False)),
        "bootc_staged_image": str(raw.get("bootc_staged_image") or ""),
        "reboot_required": bool(raw.get("reboot_required", False)),
        "rebase_status": str(raw.get("rebase_status") or "idle"),
        "manual_command": str(raw.get("manual_command") or ""),
        "updated_at": str(raw.get("updated_at") or ""),
        "history": list(raw.get("history") or [])[-20:],
    }


def _b64url_decode_bytes(raw: str) -> bytes:
    s = str(raw or "").strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _hex_ed25519_to_pem(pub_hex: str) -> Optional[bytes]:
    try:
        raw32 = bytes.fromhex(str(pub_hex or "").strip())
        if len(raw32) != 32:
            return None
        der = _ED25519_SPKI_PREFIX + raw32
        b64 = base64.b64encode(der).decode("ascii")
        lines = [b64[i : i + 64] for i in range(0, len(b64), 64)]
        return ("-----BEGIN PUBLIC KEY-----\n" + "\n".join(lines) + "\n-----END PUBLIC KEY-----\n").encode("ascii")
    except Exception:
        return None


def _parse_exp_timestamp(val: Any) -> Optional[float]:
    if val is None or val == "" or val == 0 or val == "0":
        return None
    if isinstance(val, (int, float)):
        v = float(val)
        return v if v > 0 else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            v = float(s)
            return v if v > 0 else None
        except ValueError:
            pass
        try:
            return _dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _normalize_appliance_tier(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        return "free"
    return _LICENSE_TIER_TO_APPLIANCE.get(s, "free")


def _extract_packs_from_payload(doc: Dict[str, Any]) -> Set[str]:
    packs: Set[str] = set()
    sources: List[Any] = [doc.get("packs"), doc.get("addons")]
    ent = doc.get("entitlements")
    if isinstance(ent, dict):
        sources.extend([ent.get("packs"), ent.get("addons")])
    for src in sources:
        if isinstance(src, list):
            for item in src:
                s = str(item or "").strip().lower()
                if s.startswith("addon:"):
                    s = s[len("addon:") :]
                if s:
                    packs.add(s)
        elif isinstance(src, dict):
            for k, v in src.items():
                if v:
                    s = str(k or "").strip().lower()
                    if s.startswith("addon:"):
                        s = s[len("addon:") :]
                    if s:
                        packs.add(s)
    sku = str(doc.get("sku") or "").strip().lower()
    if sku:
        packs.add(sku)
    return packs


def _resolve_trusted_pubkey_pems(pubkey_path: Optional[Path] = None) -> List[bytes]:
    """Load trusted Ed25519 verification public keys (PEM).

    When an explicit ``pubkey_path``, ``AITHER_LICENSE_PUBKEY_PATH``, or
    ``AITHER_LICENSE_PUBLIC_KEY`` (hex) is provided, ONLY those key(s) are trusted
    (deterministic fail-closed testing and sovereign-root pinning).
    Otherwise, loads ``/usr/share/aither/license-pubkey.pem`` plus the published
    ``adk.licensing`` Ed25519 verification roots so both appliance and account licenses verify.
    """
    pems: List[bytes] = []
    explicit_env_path = str(os.environ.get("AITHER_LICENSE_PUBKEY_PATH") or "").strip()
    explicit_env_hex = str(os.environ.get("AITHER_LICENSE_PUBLIC_KEY") or "").strip()
    is_explicit = (pubkey_path is not None) or bool(explicit_env_path) or bool(explicit_env_hex)

    if pubkey_path is None and not explicit_env_path and explicit_env_hex:
        for tok in explicit_env_hex.replace(",", " ").split():
            if tok and not set(tok) <= {"0"}:
                p = _hex_ed25519_to_pem(tok)
                if p is not None and p not in pems:
                    pems.append(p)
        return pems

    target_p = Path(pubkey_path) if pubkey_path is not None else (
        Path(explicit_env_path).expanduser() if explicit_env_path else DEFAULT_LICENSE_PUBKEY_PATH
    )
    try:
        if target_p.is_file():
            raw = target_p.read_bytes()
            if b"BEGIN PUBLIC KEY" in raw:
                pems.append(raw)
    except OSError:
        pass
    if not is_explicit:
        for hex_root in (_ACCOUNT_LICENSE_ROOT_HEX, _LEGACY_APPLIANCE_ROOT_HEX):
            pem = _hex_ed25519_to_pem(hex_root)
            if pem is not None and pem not in pems:
                pems.append(pem)
    return pems


def _verify_ed25519_bytes(pubkey_pems: List[bytes], data: bytes, sig: bytes) -> bool:
    """Verify a raw 64-byte Ed25519 signature offline against trusted PEM public keys (fail-closed)."""
    if not pubkey_pems or not data or len(sig) != 64:
        return False

    # 1. Preferred: cryptography Ed25519PublicKey (in-process, zero subprocess overhead)
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key

        tried_crypto = False
        for pem in pubkey_pems:
            try:
                pub = load_pem_public_key(pem)
                if not isinstance(pub, Ed25519PublicKey):
                    continue
                tried_crypto = True
                pub.verify(sig, data)
                return True
            except InvalidSignature:
                continue
            except Exception:
                continue
        if tried_crypto:
            return False
    except ImportError:
        pass

    # 2. Fallback: OpenSSL 3 pkeyutl -verify -pubin -rawin (stdlib-only hosts)
    openssl_bin = shutil.which("openssl")
    if not openssl_bin:
        return False
    try:
        with tempfile.TemporaryDirectory(prefix="awnix-ed25519-") as td:
            td_p = Path(td)
            data_p = td_p / "data.bin"
            sig_p = td_p / "sig.bin"
            data_p.write_bytes(data)
            sig_p.write_bytes(sig)
            for idx, pem in enumerate(pubkey_pems):
                pub_p = td_p / f"pub_{idx}.pem"
                pub_p.write_bytes(pem)
                proc = subprocess.run(
                    [
                        openssl_bin,
                        "pkeyutl",
                        "-verify",
                        "-pubin",
                        "-inkey",
                        str(pub_p),
                        "-rawin",
                        "-in",
                        str(data_p),
                        "-sigfile",
                        str(sig_p),
                    ],
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    timeout=5.0,
                    check=False,
                )
                if proc.returncode == 0:
                    return True
    except Exception:
        return False
    return False


def _format_utc_iso(ts: float) -> str:
    """Format an epoch timestamp as canonical ISO-8601 UTC string."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(ts)))


def _evaluate_expiry_window(
    exp_ts: Optional[float],
    cur_now: float,
    *,
    grace_seconds: int = GRACE_PERIOD_SECONDS,
) -> Tuple[str, int, Optional[str], int]:
    """Evaluate calendar expiry against the 30-day grace window.

    Returns ``(state, grace_until_ts, grace_until_iso, grace_days_remaining)``:
      - ``"valid"``: perpetual (``exp_ts is None``) or ``cur_now <= exp_ts``
      - ``"grace"``: ``exp_ts < cur_now <= exp_ts + grace_seconds`` (still entitled with warning)
      - ``"lapsed"``: ``cur_now > exp_ts + grace_seconds`` (fail-closed back to Free HomeOS)
    """
    if exp_ts is None or cur_now <= exp_ts:
        return ("valid", 0, None, 0)
    grace_until_ts = int(exp_ts) + int(grace_seconds)
    grace_until_iso = _format_utc_iso(grace_until_ts)
    if cur_now <= grace_until_ts:
        rem_s = max(0.0, float(grace_until_ts) - cur_now)
        days_rem = max(1, min(GRACE_PERIOD_DAYS, int(math.ceil(rem_s / 86400.0))))
        return ("grace", grace_until_ts, grace_until_iso, days_rem)
    return ("lapsed", grace_until_ts, grace_until_iso, 0)


def _verify_signed_license_envelope(
    raw_content: Any,
    pubkey_pems: List[bytes],
    *,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Verify an AITHER1.* or adk {"payload","signature"} Ed25519 license envelope (fail-closed)."""
    cur_now = float(time.time() if now is None else now)
    payload_bytes: Optional[bytes] = None
    sig_bytes: Optional[bytes] = None

    envelope_str: Optional[str] = None
    envelope_dict: Optional[Dict[str, Any]] = None

    if isinstance(raw_content, str):
        s = raw_content.strip()
        if s.startswith("AITHER1."):
            envelope_str = s
        elif s.startswith("{"):
            try:
                parsed = json.loads(s)
                if isinstance(parsed, dict):
                    envelope_dict = parsed
            except ValueError:
                return {"valid": False, "state": "invalid", "error": "malformed_json"}
        else:
            return {"valid": False, "state": "invalid", "error": "unrecognized_format"}
    elif isinstance(raw_content, dict):
        envelope_dict = raw_content
    else:
        return {"valid": False, "state": "invalid", "error": "unrecognized_type"}

    if envelope_dict is not None:
        # Unwrap nested AITHER1 string if present in JSON wrapper
        for k in ("license_key", "envelope", "license"):
            v = envelope_dict.get(k)
            if isinstance(v, str) and v.strip().startswith("AITHER1."):
                envelope_str = v.strip()
                break
        if envelope_str is None:
            raw_p = envelope_dict.get("payload")
            raw_s = envelope_dict.get("signature")
            if not isinstance(raw_p, str) or not isinstance(raw_s, str) or not raw_p.strip() or not raw_s.strip():
                return {"valid": False, "state": "invalid", "error": "missing_signature"}
            try:
                try:
                    payload_bytes = base64.b64decode(raw_p, validate=True)
                except Exception:
                    payload_bytes = _b64url_decode_bytes(raw_p)
                s_clean = raw_s.strip()
                if len(s_clean) == 128 and all(c in "0123456789abcdefABCDEF" for c in s_clean):
                    sig_bytes = bytes.fromhex(s_clean)
                else:
                    try:
                        sig_bytes = base64.b64decode(s_clean, validate=True)
                    except Exception:
                        sig_bytes = _b64url_decode_bytes(s_clean)
            except Exception:
                return {"valid": False, "state": "invalid", "error": "bad_encoding"}

    if envelope_str is not None:
        parts = envelope_str.split(".")
        if len(parts) != 3 or parts[0] != "AITHER1":
            return {"valid": False, "state": "invalid", "error": "bad_aither1_envelope"}
        try:
            payload_bytes = _b64url_decode_bytes(parts[1])
            sig_bytes = _b64url_decode_bytes(parts[2])
        except Exception:
            return {"valid": False, "state": "invalid", "error": "bad_b64url"}

    if not payload_bytes or not sig_bytes or len(sig_bytes) != 64:
        return {"valid": False, "state": "invalid", "error": "invalid_signature_length"}

    if not _verify_ed25519_bytes(pubkey_pems, payload_bytes, sig_bytes):
        return {"valid": False, "state": "invalid", "error": "signature_verification_failed"}

    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        return {"valid": False, "state": "invalid", "error": "invalid_payload_json"}
    if not isinstance(payload, dict):
        return {"valid": False, "state": "invalid", "error": "payload_not_object"}

    if bool(payload.get("revoked")) or str(payload.get("status") or payload.get("state") or "").strip().lower() == "revoked":
        return {"valid": False, "state": "revoked", "error": "license_revoked", "lic_id": str(payload.get("lic_id") or "")}

    exp_ts = _parse_exp_timestamp(payload.get("exp") if "exp" in payload else payload.get("expires_at"))
    win_state, grace_ts, grace_iso, grace_days = _evaluate_expiry_window(exp_ts, cur_now)
    if win_state == "lapsed":
        return {
            "valid": False,
            "state": "lapsed",
            "error": "license_lapsed",
            "exp": exp_ts,
            "grace_until": grace_iso,
            "grace_until_ts": grace_ts,
            "grace_days_remaining": 0,
            "lic_id": str(payload.get("lic_id") or ""),
        }

    ent_block = payload.get("entitlements") if isinstance(payload.get("entitlements"), dict) else {}
    raw_tier = str(ent_block.get("appliance_tier") or payload.get("tier") or payload.get("sku") or "free").strip().lower()
    appliance_tier = _normalize_appliance_tier(raw_tier)
    packs = _extract_packs_from_payload(payload)
    # Also derive tier from explicit OS pack grants if tier string wasn't mapped directly
    if APPLIANCE_TIER_RANK.get(appliance_tier, 0) == 0:
        if packs & _TIER_PACK_GRANTS["fairies"]:
            appliance_tier = "sovereign"
        elif packs & _TIER_PACK_GRANTS["uprizeos"]:
            appliance_tier = "professional"
        elif packs & _TIER_PACK_GRANTS["aitheros"]:
            appliance_tier = "standard"

    return {
        "valid": True,
        "state": win_state,  # "valid" or "grace"
        "in_grace": win_state == "grace",
        "grace_until": grace_iso,
        "grace_until_ts": grace_ts,
        "grace_days_remaining": grace_days,
        "appliance_tier": appliance_tier,
        "tier_rank": APPLIANCE_TIER_RANK.get(appliance_tier, 0),
        "raw_tier": raw_tier,
        "packs": sorted(packs),
        "lic_id": str(payload.get("lic_id") or ""),
        "sku": str(payload.get("sku") or ""),
        "exp": exp_ts or 0,
        "perpetual": exp_ts is None,
    }


def _collect_verified_license_summary(
    *,
    home: Optional[Path] = None,
    status_path: Optional[Path] = None,
    pubkey_path: Optional[Path] = None,
    licenses_dir: Optional[Path] = None,
    appliance_lic_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Evaluate all system & user Ed25519 license artifacts fail-closed (highest active/grace tier + union of packs)."""
    h = home or Path.home()
    cur_now = float(time.time() if now is None else now)
    pubkey_pems = _resolve_trusted_pubkey_pems(pubkey_path=pubkey_path)

    env_status = str(os.environ.get("AITHER_LICENSE_STATUS_PATH") or "").strip()
    st_p = Path(status_path) if status_path is not None else (
        Path(env_status).expanduser() if env_status else DEFAULT_LICENSE_STATUS_PATH
    )
    env_app_lic = str(os.environ.get("AITHER_APPLIANCE_LICENSE_PATH") or "").strip()
    app_lic_p = Path(appliance_lic_path) if appliance_lic_path is not None else (
        Path(env_app_lic).expanduser() if env_app_lic else DEFAULT_APPLIANCE_LICENSE_PATH
    )

    if licenses_dir is not None:
        lic_dir = Path(licenses_dir)
    elif home is None and str(os.environ.get("AITHER_LICENSES_DIR") or "").strip():
        lic_dir = Path(str(os.environ.get("AITHER_LICENSES_DIR")).strip()).expanduser()
    else:
        lic_dir = h / ".aither" / "licenses"

    if home is None and str(os.environ.get("AITHER_LICENSE_FILE") or "").strip():
        acct_lic_p = Path(str(os.environ.get("AITHER_LICENSE_FILE")).strip()).expanduser()
    else:
        acct_lic_p = h / ".aither" / "license.json"

    best_rank = 0
    best_tier = "free"
    best_source = "none"
    best_state = "unlicensed"
    best_grace_until: Optional[str] = None
    best_grace_until_ts: int = 0
    best_grace_days: int = 0
    lapsed_grace_until: Optional[str] = None
    lapsed_grace_until_ts: int = 0
    granted_packs: Set[str] = set()
    denial_states: List[str] = []
    revoked_ids: Set[str] = set()
    system_status_revoked = False

    def _consider_candidate(
        *,
        cand_state: str,
        cand_rank: int,
        cand_tier: str,
        cand_source: str,
        cand_grace_until: Optional[str] = None,
        cand_grace_until_ts: int = 0,
        cand_grace_days: int = 0,
    ) -> None:
        nonlocal best_rank, best_tier, best_source, best_state
        nonlocal best_grace_until, best_grace_until_ts, best_grace_days
        cur_entitled = best_state in ("valid", "grace")
        # Higher rank wins; at equal rank, active "valid" beats "grace" (and either beats non-entitled).
        take = False
        if not cur_entitled:
            take = True
        elif cand_rank > best_rank:
            take = True
        elif cand_rank == best_rank and best_state == "grace" and cand_state == "valid":
            take = True
        elif cand_rank == best_rank and best_state == "grace" and cand_state == "grace" and cand_grace_days > best_grace_days:
            take = True
        if take:
            best_rank = cand_rank
            best_tier = cand_tier
            best_source = cand_source
            best_state = cand_state
            best_grace_until = cand_grace_until if cand_state == "grace" else None
            best_grace_until_ts = cand_grace_until_ts if cand_state == "grace" else 0
            best_grace_days = cand_grace_days if cand_state == "grace" else 0

    # 1. System appliance status (/var/lib/aither/license/status.json) — gracefully handle 0750 PermissionError!
    try:
        if st_p.is_file():
            st_doc = json.loads(st_p.read_text(encoding="utf-8", errors="ignore") or "{}")
            if isinstance(st_doc, dict) and st_doc:
                st_state = str(st_doc.get("state") or st_doc.get("status") or "").strip().lower()
                st_lic_id = str(st_doc.get("lic_id") or "").strip()
                if st_state in ("valid", "grace", "expired"):
                    exp_ts = _parse_exp_timestamp(st_doc.get("exp") if "exp" in st_doc else st_doc.get("expires_at"))
                    if exp_ts is not None:
                        win_state, g_ts, g_iso, g_days = _evaluate_expiry_window(exp_ts, cur_now)
                    elif st_state == "grace":
                        g_exp = _parse_exp_timestamp(st_doc.get("grace_until") or st_doc.get("grace_until_ts"))
                        if g_exp is not None and cur_now > g_exp:
                            win_state, g_ts, g_iso, g_days = ("lapsed", int(g_exp), _format_utc_iso(g_exp), 0)
                        elif g_exp is not None:
                            rem_d = max(1, min(GRACE_PERIOD_DAYS, int(math.ceil(max(0.0, g_exp - cur_now) / 86400.0))))
                            win_state, g_ts, g_iso, g_days = ("grace", int(g_exp), _format_utc_iso(g_exp), rem_d)
                        else:
                            win_state, g_ts, g_iso, g_days = ("lapsed", 0, None, 0)
                    elif st_state == "expired":
                        # Expired status.json with no exp timestamp cannot prove it is still within 30d grace -> fail closed
                        win_state, g_ts, g_iso, g_days = ("lapsed", 0, None, 0)
                    else:
                        win_state, g_ts, g_iso, g_days = ("valid", 0, None, 0)

                    if win_state in ("valid", "grace"):
                        ent_b = st_doc.get("entitlements") if isinstance(st_doc.get("entitlements"), dict) else {}
                        app_t = _normalize_appliance_tier(ent_b.get("appliance_tier") or st_doc.get("tier") or st_doc.get("sku"))
                        rk = APPLIANCE_TIER_RANK.get(app_t, 0)
                        st_packs = _extract_packs_from_payload(st_doc)
                        granted_packs.update(st_packs)
                        _consider_candidate(
                            cand_state=win_state,
                            cand_rank=rk,
                            cand_tier=app_t,
                            cand_source=str(st_p),
                            cand_grace_until=g_iso,
                            cand_grace_until_ts=g_ts,
                            cand_grace_days=g_days,
                        )
                    else:
                        denial_states.append("lapsed")
                        if g_iso:
                            lapsed_grace_until = g_iso
                            lapsed_grace_until_ts = g_ts
                elif st_state in ("revoked", "refused", "invalid", "lapsed"):
                    denial_states.append(st_state)
                    if st_state in ("revoked", "refused"):
                        system_status_revoked = True
                        if st_lic_id:
                            revoked_ids.add(st_lic_id)
    except (OSError, ValueError):
        pass

    # 2. System appliance envelope (/etc/aither/appliance.lic) — only if readable & not revoked in status.json
    if not system_status_revoked:
        try:
            if app_lic_p.is_file():
                raw_lic = app_lic_p.read_text(encoding="utf-8", errors="ignore").strip()
                if raw_lic:
                    ver = _verify_signed_license_envelope(raw_lic, pubkey_pems, now=cur_now)
                    if ver.get("valid") and (not ver.get("lic_id") or ver["lic_id"] not in revoked_ids):
                        granted_packs.update(ver.get("packs") or [])
                        _consider_candidate(
                            cand_state=str(ver.get("state") or "valid"),
                            cand_rank=int(ver.get("tier_rank") or 0),
                            cand_tier=str(ver.get("appliance_tier") or "free"),
                            cand_source=str(app_lic_p),
                            cand_grace_until=ver.get("grace_until"),
                            cand_grace_until_ts=int(ver.get("grace_until_ts") or 0),
                            cand_grace_days=int(ver.get("grace_days_remaining") or 0),
                        )
                    elif ver.get("state") in ("revoked", "lapsed", "expired", "invalid"):
                        denial_states.append(str(ver["state"]))
                        if ver.get("state") == "lapsed" and ver.get("grace_until"):
                            lapsed_grace_until = str(ver["grace_until"])
                            lapsed_grace_until_ts = int(ver.get("grace_until_ts") or 0)
        except OSError:
            pass

    # 3. User account & offline Ed25519 licenses (~/.aither/license.json + ~/.aither/licenses/*.json)
    user_files: List[Path] = []
    try:
        if acct_lic_p.is_file():
            user_files.append(acct_lic_p)
    except OSError:
        pass
    try:
        if lic_dir.is_dir():
            user_files.extend(sorted(p for p in lic_dir.iterdir() if p.is_file() and p.suffix.lower() in (".json", ".lic")))
    except OSError:
        pass

    for lf in user_files:
        try:
            raw_txt = lf.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if not raw_txt:
            continue
        ver = _verify_signed_license_envelope(raw_txt, pubkey_pems, now=cur_now)
        if ver.get("valid"):
            lid = str(ver.get("lic_id") or "")
            if lid and lid in revoked_ids:
                denial_states.append("revoked")
                continue
            granted_packs.update(ver.get("packs") or [])
            _consider_candidate(
                cand_state=str(ver.get("state") or "valid"),
                cand_rank=int(ver.get("tier_rank") or 0),
                cand_tier=str(ver.get("appliance_tier") or "free"),
                cand_source=str(lf),
                cand_grace_until=ver.get("grace_until"),
                cand_grace_until_ts=int(ver.get("grace_until_ts") or 0),
                cand_grace_days=int(ver.get("grace_days_remaining") or 0),
            )
        else:
            st_fail = str(ver.get("state") or "invalid")
            if st_fail in ("revoked", "lapsed", "expired", "invalid"):
                denial_states.append(st_fail)
                if st_fail == "lapsed" and ver.get("grace_until"):
                    lapsed_grace_until = str(ver["grace_until"])
                    lapsed_grace_until_ts = int(ver.get("grace_until_ts") or 0)

    if best_state not in ("valid", "grace") and denial_states:
        # Prioritize most specific denial state: revoked > lapsed > expired > refused > invalid
        for pref in ("revoked", "lapsed", "expired", "refused", "invalid"):
            if pref in denial_states:
                best_state = pref
                break

    eff_grace_active = best_state == "grace"
    eff_grace_until: Optional[str] = best_grace_until if eff_grace_active else None
    eff_grace_ts: Optional[int] = int(best_grace_until_ts) if (eff_grace_active and best_grace_until_ts) else None
    eff_grace_days = int(best_grace_days) if eff_grace_active else 0
    eff_grace_msg = (
        f"30-day calendar grace period active ({eff_grace_days} day(s) remaining"
        f"{f' until {eff_grace_until}' if eff_grace_until else ''}). "
        f"Renew at {AITHERSHOP_URL} or step back to HomeOS ($0 Free Forever) with zero data loss."
        if eff_grace_active
        else ""
    )

    return {
        "license_state": best_state,
        "state": best_state,
        "active_license_tier": best_tier,
        "active_tier": best_tier,
        "tier_rank": best_rank,
        "license_source": best_source,
        "granted_packs": sorted(granted_packs),
        "pubkey_loaded": bool(pubkey_pems),
        "grace_period_days": GRACE_PERIOD_DAYS,
        "grace_active": eff_grace_active,
        "grace_warning": eff_grace_active,
        "grace_until": eff_grace_until,
        "grace_until_ts": eff_grace_ts,
        "grace_days_remaining": eff_grace_days,
        "grace_message": eff_grace_msg,
    }


def get_tier_pricing(tier_id: Any = None) -> Dict[str, Any]:
    """Return canonical Monthly + Outright commercial pricing metadata for one tier or all 4 tiers."""
    if tier_id is None or str(tier_id).strip() == "":
        return copy.deepcopy(TIER_PRICING)
    tid = normalize_tier_id(tier_id, default="hearth")
    return copy.deepcopy(TIER_PRICING.get(tid, TIER_PRICING["hearth"]))


def check_tier_entitlement(
    target_tier: Any,
    *,
    home: Optional[Path] = None,
    status_path: Optional[Path] = None,
    pubkey_path: Optional[Path] = None,
    licenses_dir: Optional[Path] = None,
    appliance_lic_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Fail-closed commercial entitlement gate for OS tiers (HomeOS is ALWAYS free & unlocked).

    Verifies /var/lib/aither/license/status.json AND offline Ed25519-signed
    ~/.aither/license.json + ~/.aither/licenses/*.json (+ /etc/aither/appliance.lic) against
    /usr/share/aither/license-pubkey.pem. Enforces a 30-day calendar grace period after `exp`
    (license_state="grace", non-blocking renewal warning) before failing closed to
    license_state="lapsed" (HTTP 402 / exit 2 back to Free HomeOS). Zero unsigned bypasses.
    """
    parsed = parse_strict_target_tier(target_tier)
    if parsed is None:
        return {
            "ok": False,
            "entitled": False,
            "entitlement_required": False,
            "error": "invalid_target_tier",
            "detail": f"Unsupported target tier: {target_tier!r}. Expected homeos, aitheros, uprizeos, or fairies.",
        }

    h = home or Path.home()
    os_t = tier_to_os_tier(parsed)
    pricing = copy.deepcopy(TIER_PRICING[parsed])
    req_lic_tier = REQUIRED_LICENSE_TIER[parsed]
    req_rank = APPLIANCE_TIER_RANK[req_lic_tier]
    summary = _collect_verified_license_summary(
        home=h,
        status_path=status_path,
        pubkey_path=pubkey_path,
        licenses_dir=licenses_dir,
        appliance_lic_path=appliance_lic_path,
        now=now,
    )
    active_ok = summary["license_state"] in ("valid", "grace")

    # Tier 1 HomeOS is ALWAYS free forever — returning to HomeOS never requires a license!
    if parsed == "hearth":
        return {
            "ok": True,
            "entitled": True,
            "entitlement_required": False,
            "target_tier": "hearth",
            "target_os_tier": "homeos",
            "required_tier": "free",
            "active_license_tier": summary["active_license_tier"],
            "license_state": summary["license_state"] if active_ok else "free_floor",
            "license_source": summary["license_source"] if active_ok else "homeos_free_forever",
            "granted_packs": summary["granted_packs"],
            "grace_active": bool(summary["grace_active"]),
            "grace_warning": bool(summary["grace_warning"]),
            "grace_until": summary["grace_until"],
            "grace_until_ts": summary["grace_until_ts"],
            "grace_days_remaining": summary["grace_days_remaining"],
            "grace_message": summary["grace_message"],
            "pricing": pricing,
            "checkout_url": pricing["checkout_url"],
            "shop_url": AITHERSHOP_URL,
            "signin_cmd": DEFAULT_SIGNIN_CMD,
            "message": "HomeOS is $0 Free Forever — always unlocked.",
        }

    granted_set = set(summary["granted_packs"])
    pack_rank = 0
    if granted_set & _TIER_PACK_GRANTS["fairies"]:
        pack_rank = 3
    elif granted_set & _TIER_PACK_GRANTS["uprizeos"]:
        pack_rank = 2
    elif granted_set & _TIER_PACK_GRANTS["aitheros"]:
        pack_rank = 1
    eff_rank = max(int(summary["tier_rank"]) if active_ok else 0, pack_rank)
    is_entitled = bool(active_ok and eff_rank >= req_rank)
    lbl = TIER_UPGRADE_META[parsed]["label"]

    if is_entitled:
        in_grace = summary["license_state"] == "grace"
        if in_grace:
            days_left = int(summary["grace_days_remaining"] or 0)
            g_until = str(summary["grace_until"] or "")
            grace_msg = (
                f"{lbl} is active in 30-day calendar grace period ({days_left} day(s) remaining"
                f"{f' until {g_until}' if g_until else ''}). Renew at {AITHERSHOP_URL} or step back to HomeOS ($0 Free Forever) with zero data loss."
            )
            msg = grace_msg
        else:
            grace_msg = ""
            msg = f"{lbl} is entitled ({summary['active_license_tier']})."
        return {
            "ok": True,
            "entitled": True,
            "entitlement_required": False,
            "target_tier": parsed,
            "target_os_tier": os_t,
            "target_label": lbl,
            "required_tier": req_lic_tier,
            "active_license_tier": summary["active_license_tier"],
            "license_state": summary["license_state"],
            "license_source": summary["license_source"],
            "granted_packs": summary["granted_packs"],
            "grace_active": in_grace,
            "grace_warning": in_grace,
            "grace_until": summary["grace_until"],
            "grace_until_ts": summary["grace_until_ts"],
            "grace_days_remaining": summary["grace_days_remaining"],
            "grace_message": grace_msg,
            "pricing": pricing,
            "checkout_url": pricing["checkout_url"],
            "outright_checkout_url": pricing["outright_checkout_url"],
            "shop_url": AITHERSHOP_URL,
            "signin_cmd": DEFAULT_SIGNIN_CMD,
            "message": msg,
        }

    eff_state = (
        "insufficient_tier"
        if active_ok
        else str(summary["license_state"] or "unlicensed")
    )
    if eff_state == "lapsed":
        deny_msg = (
            f"Your {lbl} license's 30-day calendar grace period has elapsed. "
            f"HomeOS ($0 Free Forever) remains unlocked with all files intact. "
            f"Renew at {AITHERSHOP_URL} ({pricing['monthly_label']} or {pricing['outright_label']}) or sign in with `{DEFAULT_SIGNIN_CMD}`."
        )
    else:
        deny_msg = (
            f"{lbl} requires a verified {req_lic_tier} license "
            f"({pricing['monthly_label']} or {pricing['outright_label']}; 100% step-up credit, zero bricking). "
            f"Upgrade at {AITHERSHOP_URL} or sign in with `{DEFAULT_SIGNIN_CMD}`."
        )
    return {
        "ok": False,
        "entitled": False,
        "entitlement_required": True,
        "error": "entitlement_required",
        "http_status": 402,
        "target_tier": parsed,
        "target_os_tier": os_t,
        "target_label": lbl,
        "required_tier": req_lic_tier,
        "active_license_tier": summary["active_license_tier"],
        "license_state": eff_state,
        "license_source": summary["license_source"],
        "granted_packs": summary["granted_packs"],
        "grace_active": False,
        "grace_warning": False,
        "grace_until": None,
        "grace_until_ts": None,
        "grace_days_remaining": 0,
        "grace_message": "",
        "pricing": pricing,
        "checkout_url": pricing["checkout_url"],
        "outright_checkout_url": pricing["outright_checkout_url"],
        "shop_url": AITHERSHOP_URL,
        "signin_cmd": DEFAULT_SIGNIN_CMD,
        "message": deny_msg,
    }


def get_all_tier_entitlements(
    *,
    home: Optional[Path] = None,
    status_path: Optional[Path] = None,
    pubkey_path: Optional[Path] = None,
    licenses_dir: Optional[Path] = None,
    appliance_lic_path: Optional[Path] = None,
    now: Optional[float] = None,
) -> Dict[str, Dict[str, Any]]:
    """Return entitlement checks for all 4 canonical tiers (hearth, aitheros, uprizeos, fairies)."""
    return {
        tid: check_tier_entitlement(
            tid,
            home=home,
            status_path=status_path,
            pubkey_path=pubkey_path,
            licenses_dir=licenses_dir,
            appliance_lic_path=appliance_lic_path,
            now=now,
        )
        for tid in CANONICAL_TIER_ORDER
    }


def build_upgrade_ladder(
    *,
    home: Optional[Path] = None,
    edition_path: Optional[Path] = None,
    active_tier: Optional[str] = None,
    channel: Optional[str] = None,
    status_path: Optional[Path] = None,
    pubkey_path: Optional[Path] = None,
    licenses_dir: Optional[Path] = None,
    appliance_lic_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Build the canonical 4-step HomeOS -> AitherOS -> UprizeOS -> FAIRIES upgrade ladder payload."""
    h = home or Path.home()
    edition = read_system_edition(edition_path=edition_path)
    if active_tier:
        cur = normalize_tier_id(active_tier, default="hearth")
    else:
        cur = read_active_tier(home=h, edition_path=edition_path)["tier"]
    cur_idx = CANONICAL_TIER_ORDER.index(cur)
    eff_channel = channel if channel in ("stable", "beta") else str(edition.get("default_channel") or "stable")
    img_map = dict(edition.get("upgrade_images") or DEFAULT_UPGRADE_IMAGES)
    is_pure_homeos = bool(edition.get("is_pure_homeos"))
    current_bootc = str(edition.get("bootc_image") or "")
    ent_map = get_all_tier_entitlements(
        home=h,
        status_path=status_path,
        pubkey_path=pubkey_path,
        licenses_dir=licenses_dir,
        appliance_lic_path=appliance_lic_path,
    )

    steps: List[Dict[str, Any]] = []
    for idx, tid in enumerate(CANONICAL_TIER_ORDER):
        meta = copy.deepcopy(TIER_UPGRADE_META[tid])
        caps = copy.deepcopy(TIER_CAPABILITIES[tid])
        pricing = copy.deepcopy(TIER_PRICING[tid])
        ent = ent_map[tid]
        entitled = bool(ent.get("entitled"))
        os_t = tier_to_os_tier(tid)
        tgt_img = _apply_image_channel(str(img_map.get(os_t) or img_map.get(tid) or DEFAULT_UPGRADE_IMAGES.get(os_t, "")), eff_channel)
        needs_rebase = bool(
            is_pure_homeos
            and meta.get("requires_full_os_image")
            and tgt_img
            and tgt_img != current_bootc
        )
        if idx == cur_idx:
            relation = "current"
            cta = "Current Edition"
        elif tid == "hearth":
            relation = "rollback"
            cta = "Return to HomeOS"
        elif entitled:
            relation = "upgrade" if idx > cur_idx else "downgrade"
            cta = f"Unlock & Switch to {meta['label']}" if idx > cur_idx else f"Switch to {meta['label']}"
        else:
            relation = "upgrade" if idx > cur_idx else "locked"
            cta = "Upgrade on AitherShop"
        steps.append({
            **meta,
            "relation": relation,
            "current": idx == cur_idx,
            "unlocked": entitled,
            "entitled": entitled,
            "entitlement_required": not entitled,
            "required_tier": REQUIRED_LICENSE_TIER[tid],
            "license_state": ent.get("license_state", "unlicensed"),
            "license_source": ent.get("license_source", "none"),
            "grace_active": bool(ent.get("grace_active")),
            "grace_warning": bool(ent.get("grace_warning")),
            "grace_until": ent.get("grace_until"),
            "grace_until_ts": ent.get("grace_until_ts"),
            "grace_days_remaining": ent.get("grace_days_remaining", 0),
            "grace_message": str(ent.get("grace_message") or ""),
            "pricing": pricing,
            "checkout_url": pricing["checkout_url"],
            "outright_checkout_url": pricing["outright_checkout_url"],
            "shop_url": AITHERSHOP_URL,
            "signin_cmd": DEFAULT_SIGNIN_CMD,
            "cta": cta,
            "needs_bootc_rebase": needs_rebase,
            "target_image": tgt_img,
            "capabilities": caps,
        })
    return steps


def build_upgrade_plan(
    target_tier: Any,
    *,
    home: Optional[Path] = None,
    edition_path: Optional[Path] = None,
    channel: Optional[str] = None,
    rebase_os: bool = True,
    status_path: Optional[Path] = None,
    pubkey_path: Optional[Path] = None,
    licenses_dir: Optional[Path] = None,
    appliance_lic_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compute a dry-run upgrade/switch/rollback plan between current tier and target_tier."""
    h = home or Path.home()
    parsed = parse_strict_target_tier(target_tier)
    if parsed is None:
        return {
            "ok": False,
            "error": "invalid_target_tier",
            "detail": f"Unsupported target tier: {target_tier!r}. Expected homeos, aitheros, uprizeos, or fairies.",
            "allowed_targets": ["homeos", "aitheros", "uprizeos", "fairies"],
        }
    if channel is not None and str(channel).strip().lower() not in ("", "stable", "beta"):
        return {
            "ok": False,
            "error": "invalid_channel",
            "detail": f"Unsupported channel: {channel!r}. Expected 'stable' or 'beta'.",
        }

    act = read_active_tier(home=h, edition_path=edition_path)
    edition = act["edition"]
    cur_tier = act["tier"]
    cur_idx = CANONICAL_TIER_ORDER.index(cur_tier)
    tgt_idx = CANONICAL_TIER_ORDER.index(parsed)
    target_os_tier = tier_to_os_tier(parsed)
    eff_channel = str(channel or edition.get("default_channel") or "stable").strip().lower()
    if eff_channel not in ("stable", "beta"):
        eff_channel = "stable"

    if tgt_idx == cur_idx:
        direction = "same"
    elif tgt_idx > cur_idx:
        direction = "upgrade"
    elif parsed == "hearth":
        direction = "rollback"
    else:
        direction = "downgrade"

    cur_caps = get_tier_capabilities(cur_tier, home=h)
    tgt_caps = get_tier_capabilities(parsed, home=h)
    cur_engines = set(cur_caps.get("engines") or [])
    new_engines = [e for e in (tgt_caps.get("engines") or []) if e not in cur_engines]

    ent = check_tier_entitlement(
        parsed,
        home=h,
        status_path=status_path,
        pubkey_path=pubkey_path,
        licenses_dir=licenses_dir,
        appliance_lic_path=appliance_lic_path,
    )

    img_map = dict(edition.get("upgrade_images") or DEFAULT_UPGRADE_IMAGES)
    target_image = _apply_image_channel(
        str(img_map.get(target_os_tier) or img_map.get(parsed) or DEFAULT_UPGRADE_IMAGES.get(target_os_tier, "")),
        eff_channel,
    )
    current_bootc = str(edition.get("bootc_image") or "")
    up_state = read_upgrade_state(home=h)
    already_staged = bool(up_state.get("bootc_staged") and up_state.get("bootc_staged_image") == target_image)
    needs_bootc_rebase = bool(
        rebase_os
        and direction == "upgrade"
        and bool(edition.get("is_pure_homeos"))
        and bool(TIER_UPGRADE_META[parsed].get("requires_full_os_image"))
        and target_image
        and target_image != current_bootc
        and not already_staged
    )

    return {
        "ok": True,
        "from_tier": cur_tier,
        "from_os_tier": tier_to_os_tier(cur_tier),
        "from_edition": str(edition.get("edition") or tier_to_os_tier(cur_tier)),
        "target_tier": parsed,
        "target_os_tier": target_os_tier,
        "target_shell": parsed,
        "target_label": TIER_UPGRADE_META[parsed]["label"],
        "direction": direction,
        "channel": eff_channel,
        "entitled": bool(ent.get("entitled")),
        "entitlement_required": not bool(ent.get("entitled")),
        "required_tier": ent.get("required_tier"),
        "active_license_tier": ent.get("active_license_tier"),
        "license_state": ent.get("license_state"),
        "license_source": ent.get("license_source"),
        "pricing": ent.get("pricing"),
        "checkout_url": ent.get("checkout_url"),
        "outright_checkout_url": ent.get("pricing", {}).get("outright_checkout_url", AITHERSHOP_URL),
        "shop_url": AITHERSHOP_URL,
        "signin_cmd": DEFAULT_SIGNIN_CMD,
        "shell_unlock_immediate": True,
        "preserves_user_data": True,
        "reversible": True,
        "rollback_target": "homeos",
        "needs_bootc_rebase": needs_bootc_rebase,
        "already_staged": already_staged,
        "current_image": current_bootc,
        "target_image": target_image,
        "reboot_recommended": needs_bootc_rebase or already_staged,
        "newly_unlocked_engines": new_engines,
        "capabilities": tgt_caps,
        "edition": edition,
        "ladder": build_upgrade_ladder(
            home=h,
            edition_path=edition_path,
            active_tier=cur_tier,
            channel=eff_channel,
            status_path=status_path,
            pubkey_path=pubkey_path,
            licenses_dir=licenses_dir,
            appliance_lic_path=appliance_lic_path,
        ),
    }


def _default_upgrade_run_cmd(argv: List[str], timeout: float = 30.0) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError as exc:
        return 127, "", str(exc)


def _find_upgrade_helper(helper_name: str, home: Path) -> Optional[str]:
    clean = str(helper_name or "awnix-edition-upgrade").strip()
    if not clean:
        clean = "awnix-edition-upgrade"
    cands = [
        Path(clean) if "/" in clean else None,
        Path("/usr/bin") / Path(clean).name,
        Path("/usr/libexec/awnix") / Path(clean).name,
        home / ".local" / "bin" / Path(clean).name,
    ]
    for p in cands:
        if p is not None and p.is_file() and os.access(p, os.X_OK):
            return str(p)
    found = shutil.which(clean)
    return found


def _find_local_or_system_bin(name: str, home: Path) -> Optional[str]:
    here = Path(__file__).resolve().parent
    for cand in (home / ".local" / "bin" / name, here / name, Path("/usr/bin") / name):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return shutil.which(name)


def execute_tier_upgrade(
    target_tier: Any,
    *,
    home: Optional[Path] = None,
    edition_path: Optional[Path] = None,
    dry_run: bool = False,
    sync_packs: bool = True,
    rebase_os: bool = True,
    switch_shell: bool = True,
    channel: Optional[str] = None,
    run_cmd: Optional[Callable[..., Tuple[int, str, str]]] = None,
    apply_shell_fn: Optional[Callable[[str], Any]] = None,
    status_path: Optional[Path] = None,
    pubkey_path: Optional[Path] = None,
    licenses_dir: Optional[Path] = None,
    appliance_lic_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Execute seamless in-place tier upgrade or reversible return across HomeOS -> AitherOS -> UprizeOS -> FAIRIES.

    - Fail-closed commercial entitlement gate on paid tiers (AitherOS / UprizeOS / FAIRIES);
      HomeOS is $0 Free Forever and ALWAYS unlocked.
    - Preserves 100% of user data, files, spaces, and custom desktop keys.
    - Immediately unlocks the target desktop shell (`desktop.json`, `os-tier.json`, `aither-desktop`).
    - Optionally syncs required UI/packs (`awnix-awpack-sync` / `awnix-fleet-checkin`).
    - When upgrading from a lean Pure HomeOS (`awnix-homeos`) image to a higher tier, invokes
      `awnix-edition-upgrade --target <os_tier> --json` (or falls back to `bootc switch --quiet <image>`)
      and reports clear `bootc_staged` + `reboot_required` status without EVER forcing an automatic reboot.
    """
    h = home or Path.home()
    plan = build_upgrade_plan(
        target_tier,
        home=h,
        edition_path=edition_path,
        channel=channel,
        rebase_os=rebase_os,
        status_path=status_path,
        pubkey_path=pubkey_path,
        licenses_dir=licenses_dir,
        appliance_lic_path=appliance_lic_path,
    )
    if not plan.get("ok"):
        return plan

    if dry_run:
        return {
            **plan,
            "dry_run": True,
            "applied": False,
            "shell_unlocked": False,
            "bootc_staged": bool(plan.get("already_staged")),
            "reboot_required": bool(plan.get("already_staged")),
            "message": f"Dry-run plan ready for {plan['target_label']} (no changes written).",
        }

    # Fail-closed commercial entitlement enforcement (zero unsigned bypasses; HomeOS always free)
    ent_check = check_tier_entitlement(
        plan["target_tier"],
        home=h,
        status_path=status_path,
        pubkey_path=pubkey_path,
        licenses_dir=licenses_dir,
        appliance_lic_path=appliance_lic_path,
    )
    if not ent_check.get("entitled"):
        return {
            **ent_check,
            "applied": False,
            "dry_run": False,
            "shell_unlocked": False,
            "ladder": plan["ladder"],
            "edition": plan["edition"],
        }

    prev_tier = str(plan["from_tier"])
    tgt_tier = str(plan["target_tier"])
    tgt_os_tier = str(plan["target_os_tier"])
    direction = str(plan["direction"])
    edition = plan["edition"]
    eff_channel = str(plan["channel"])
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    headless_guard = (
        run_cmd is None
        and (
            os.environ.get("AWNIX_HEADLESS_TEST_GUARD") == "1"
            or os.environ.get("AITHER_TEST_OFFLINE") == "1"
        )
    )
    runner = run_cmd or _default_upgrade_run_cmd

    steps: Dict[str, Any] = {
        "config_persist": {"ok": False},
        "shell_switch": {"ok": True, "status": "skipped"},
        "pack_sync": {"ok": True, "status": "skipped"},
        "bootc_rebase": {"ok": True, "status": "not_required"},
    }

    # 1. Atomically persist tier/mode state while preserving ALL existing user config & data
    desk_p = h / ".config" / "awnix" / "desktop.json"
    desk_cur = _read_json_file_dict(desk_p)
    tgt_prof = get_tier_profile(tgt_tier, home=h)
    tgt_ui_mode = ui_mode_for_tier(tgt_tier)
    desk_cur["ui_shell"] = tgt_tier
    desk_cur["ui_mode"] = tgt_ui_mode
    desk_cur["os_tier"] = tgt_os_tier
    if not isinstance(desk_cur.get("modules"), dict):
        desk_cur["modules"] = {}
    if tgt_tier in ("hearth", "uprizeos", "fairies"):
        desk_cur["modules"]["left_rail"] = False
        desk_cur["modules"]["right_rail"] = False
        desk_cur["modules"]["mmo_hotbar"] = False
        desk_cur["modules"]["bottom_dock"] = False
        desk_cur["modules"]["canvas"] = True
    else:
        desk_cur["modules"]["left_rail"] = True
        desk_cur["modules"]["mmo_hotbar"] = not bool(desk_cur.get("mmo_hotbar_user_disabled", False))
        desk_cur["modules"]["bottom_dock"] = bool(desk_cur.get("bottom_dock_user_enabled", False))
        desk_cur["modules"]["canvas"] = True
    if "theme" not in desk_cur or isinstance(desk_cur.get("theme"), dict):
        theme_cur = dict(desk_cur.get("theme") or {}) if isinstance(desk_cur.get("theme"), dict) else {}
        theme_cur["preset"] = str(tgt_prof.get("theme_preset") or ("hearth" if tgt_tier == "hearth" else "aitherium-obsidian"))
        desk_cur["theme"] = theme_cur
    _atomic_write_json_file(desk_p, desk_cur, mode=0o644)

    # Mirror legacy ~/.config/aither/desktop.json only if directory already exists
    legacy_desk_p = h / ".config" / "aither" / "desktop.json"
    if legacy_desk_p.parent.is_dir():
        leg_cur = _read_json_file_dict(legacy_desk_p)
        leg_cur["ui_shell"] = tgt_tier
        leg_cur["os_tier"] = tgt_os_tier
        _atomic_write_json_file(legacy_desk_p, leg_cur, mode=0o644)

    # Update awsettings os-tier.json
    env_tier_file = str(os.environ.get("AWSETTINGS_OS_TIER_FILE") or "").strip()
    os_tier_p = Path(env_tier_file).expanduser() if (env_tier_file and home is None) else (h / ".aither" / "os-tier.json")
    os_tier_cur = _read_json_file_dict(os_tier_p)
    os_tier_cur["version"] = int(os_tier_cur.get("version") or 1)
    os_tier_cur["tier"] = tgt_os_tier
    os_tier_cur["updated_at"] = now_iso
    _atomic_write_json_file(os_tier_p, os_tier_cur, mode=0o644)

    # Non-destructively update preferred_tier in onboarding-state.json if it already exists
    ob_p = h / ".config" / "awnix" / "onboarding-state.json"
    if ob_p.is_file():
        ob_cur = _read_json_file_dict(ob_p)
        if ob_cur:
            ob_cur["preferred_tier"] = tgt_tier
            ob_cur["updated_at"] = now_iso
            _atomic_write_json_file(ob_p, ob_cur, mode=0o644)

    steps["config_persist"] = {
        "ok": True,
        "desktop_json": str(desk_p),
        "os_tier_json": str(os_tier_p),
    }

    # 2. Immediately unlock/switch desktop shell
    shell_unlocked = True
    if switch_shell:
        if apply_shell_fn is not None:
            try:
                fn_res = apply_shell_fn(tgt_tier)
                steps["shell_switch"] = {"ok": True, "status": "applied_callback", "detail": fn_res if isinstance(fn_res, (dict, str, bool)) else "ok"}
            except Exception as exc:
                steps["shell_switch"] = {"ok": False, "status": "callback_error", "error": str(exc)[:200]}
        elif headless_guard:
            steps["shell_switch"] = {"ok": True, "status": "skipped_headless_guard", "target": tgt_tier}
        else:
            ad_bin = _find_local_or_system_bin("aither-desktop", h)
            if ad_bin:
                rc_sh, out_sh, err_sh = runner([ad_bin, "set-ui", tgt_tier], 20.0)
                steps["shell_switch"] = {
                    "ok": rc_sh == 0,
                    "status": "switched" if rc_sh == 0 else "command_failed",
                    "command": [ad_bin, "set-ui", tgt_tier],
                    "rc": rc_sh,
                    "detail": (out_sh or err_sh)[:200],
                }
            else:
                steps["shell_switch"] = {"ok": True, "status": "config_only_no_aither_desktop"}

    # 3. Sync required UI/packs when upgrading to a higher tier
    if sync_packs and direction == "upgrade":
        if headless_guard:
            steps["pack_sync"] = {"ok": True, "status": "skipped_headless_guard"}
        else:
            pack_results: List[Dict[str, Any]] = []
            awpack_bin = _find_local_or_system_bin("awnix-awpack-sync", h)
            if awpack_bin:
                rc_pk, out_pk, err_pk = runner([awpack_bin, "--once"], 30.0)
                pack_results.append({
                    "tool": "awnix-awpack-sync",
                    "ok": rc_pk == 0,
                    "rc": rc_pk,
                    "detail": (out_pk or err_pk)[:180],
                })
            checkin_bin = _find_local_or_system_bin("awnix-fleet-checkin", h)
            if checkin_bin:
                rc_fc, out_fc, err_fc = runner([checkin_bin, "run", "--trigger", "tier-upgrade"], 45.0)
                pack_results.append({
                    "tool": "awnix-fleet-checkin",
                    "ok": rc_fc == 0,
                    "rc": rc_fc,
                    "detail": (out_fc or err_fc)[:180],
                })
            if pack_results:
                steps["pack_sync"] = {
                    "ok": any(r["ok"] for r in pack_results),
                    "status": "synced" if all(r["ok"] for r in pack_results) else "partial",
                    "runs": pack_results,
                }
            else:
                steps["pack_sync"] = {"ok": True, "status": "no_sync_tool_installed"}

    # 4. Stage OS-layer bootc rebase when upgrading from lean Pure HomeOS image (never auto-reboots)
    up_prev = read_upgrade_state(home=h)
    bootc_staged = bool(up_prev.get("bootc_staged") and up_prev.get("bootc_staged_image") == plan["target_image"])
    bootc_staged_image = str(up_prev.get("bootc_staged_image") or "") if bootc_staged else ""
    reboot_required = bootc_staged
    rebase_status = "already_staged" if bootc_staged else "not_required"
    manual_command = ""
    target_image = str(plan.get("target_image") or "")

    if plan.get("needs_bootc_rebase") and rebase_os:
        helper_bin = _find_upgrade_helper(str(edition.get("upgrade_helper") or "awnix-edition-upgrade"), h)
        manual_command = (
            f"sudo awnix-edition-upgrade --target {tgt_os_tier} --channel {eff_channel}"
            if helper_bin
            else f"sudo bootc switch {target_image}"
        )
        if headless_guard:
            rebase_status = "skipped_headless_guard"
            steps["bootc_rebase"] = {
                "ok": True,
                "status": rebase_status,
                "target_image": target_image,
                "manual_command": manual_command,
            }
        elif helper_bin:
            argv_up = [helper_bin, "--target", tgt_os_tier, "--channel", eff_channel, "--json"]
            rc_up, out_up, err_up = runner(argv_up, 60.0)
            parsed_up: Dict[str, Any] = {}
            if out_up.strip():
                try:
                    cand = json.loads(out_up.strip().splitlines()[-1])
                    if isinstance(cand, dict):
                        parsed_up = cand
                except Exception:
                    parsed_up = {}
            if rc_up == 0 and parsed_up.get("ok", True):
                bootc_staged = bool(parsed_up.get("bootc_staged", False))
                reboot_required = bool(parsed_up.get("reboot_required", bootc_staged))
                if parsed_up.get("target_image"):
                    target_image = str(parsed_up["target_image"])
                if bootc_staged:
                    bootc_staged_image = target_image
                    rebase_status = "staged_reboot_recommended"
                else:
                    rebase_status = "helper_completed_shell_unlocked"
            else:
                rebase_status = "manual_command_ready"
            steps["bootc_rebase"] = {
                "ok": rc_up == 0,
                "via": "awnix-edition-upgrade",
                "status": rebase_status,
                "rc": rc_up,
                "bootc_staged": bootc_staged,
                "reboot_required": reboot_required,
                "target_image": target_image,
                "manual_command": manual_command if not bootc_staged else "",
                "detail": str(parsed_up.get("message") or parsed_up.get("error") or err_up or out_up)[:220],
            }
        else:
            bootc_bin = shutil.which("bootc") or ("bootc" if run_cmd is not None else None)
            if bootc_bin and target_image:
                rc_bc, out_bc, err_bc = runner([bootc_bin, "switch", "--quiet", target_image], 60.0)
                if rc_bc == 0:
                    bootc_staged = True
                    bootc_staged_image = target_image
                    reboot_required = True
                    rebase_status = "staged_reboot_recommended"
                else:
                    rebase_status = "manual_command_ready"
                steps["bootc_rebase"] = {
                    "ok": rc_bc == 0,
                    "via": "bootc",
                    "status": rebase_status,
                    "rc": rc_bc,
                    "bootc_staged": bootc_staged,
                    "reboot_required": reboot_required,
                    "target_image": target_image,
                    "manual_command": manual_command if not bootc_staged else "",
                    "detail": (err_bc or out_bc)[:220],
                }
            else:
                rebase_status = "manual_command_ready"
                steps["bootc_rebase"] = {
                    "ok": True,
                    "via": "none",
                    "status": rebase_status,
                    "bootc_staged": False,
                    "reboot_required": False,
                    "target_image": target_image,
                    "manual_command": manual_command,
                    "detail": "bootc unavailable on host; desktop shell unlocked immediately.",
                }
    elif direction == "rollback":
        rebase_status = "shell_rollback_lossless"
        reboot_required = False
        steps["bootc_rebase"] = {
            "ok": True,
            "status": rebase_status,
            "bootc_staged": False,
            "reboot_required": False,
            "detail": "Returned to calm HomeOS mode immediately with all user data preserved.",
        }

    # 5. Persist upgrade receipt & history (preserving original edition)
    history = list(up_prev.get("history") or [])
    history.append({
        "at": now_iso,
        "from_tier": prev_tier,
        "to_tier": tgt_tier,
        "to_os_tier": tgt_os_tier,
        "direction": direction,
        "bootc_staged": bootc_staged,
        "target_image": target_image if bootc_staged else "",
    })
    state_doc: Dict[str, Any] = {
        "schema": 1,
        "original_edition": up_prev.get("original_edition") or str(edition.get("edition") or tier_to_os_tier(prev_tier)),
        "previous_tier": prev_tier,
        "active_tier": tgt_tier,
        "os_tier": tgt_os_tier,
        "bootc_staged": bootc_staged,
        "bootc_staged_image": bootc_staged_image,
        "reboot_required": reboot_required,
        "rebase_status": rebase_status,
        "manual_command": manual_command if (plan.get("needs_bootc_rebase") and not bootc_staged) else "",
        "updated_at": now_iso,
        "history": history[-20:],
    }
    _atomic_write_json_file(_upgrade_state_path(home=h), state_doc, mode=0o644)

    if direction == "rollback":
        msg = "Returned to HomeOS · Hearth. All files, spaces, and settings remain intact."
    elif bootc_staged:
        msg = f"{TIER_UPGRADE_META[tgt_tier]['label']} desktop unlocked immediately. OS packages staged via bootc — reboot when ready to finish OS-layer upgrade."
    elif plan.get("needs_bootc_rebase"):
        msg = f"{TIER_UPGRADE_META[tgt_tier]['label']} desktop unlocked immediately. Run the staged bootc command anytime if you also want full OS-layer packages."
    else:
        msg = f"{TIER_UPGRADE_META[tgt_tier]['label']} is now active. All user data preserved."

    return {
        "ok": True,
        "applied": True,
        "dry_run": False,
        "entitled": True,
        "entitlement_required": False,
        "license_state": ent_check.get("license_state", "valid"),
        "license_source": ent_check.get("license_source", "none"),
        "active_license_tier": ent_check.get("active_license_tier", "free"),
        "grace_active": bool(ent_check.get("grace_active")),
        "grace_warning": bool(ent_check.get("grace_warning")),
        "grace_until": ent_check.get("grace_until"),
        "grace_until_ts": ent_check.get("grace_until_ts"),
        "grace_days_remaining": ent_check.get("grace_days_remaining", 0),
        "grace_message": str(ent_check.get("grace_message") or ""),
        "pricing": ent_check.get("pricing"),
        "previous_tier": prev_tier,
        "active_tier": tgt_tier,
        "tier": tgt_tier,
        "os_tier": tgt_os_tier,
        "target_tier": tgt_tier,
        "target_os_tier": tgt_os_tier,
        "target_shell": tgt_tier,
        "target_label": TIER_UPGRADE_META[tgt_tier]["label"],
        "direction": direction,
        "shell_unlocked": shell_unlocked,
        "user_data_preserved": True,
        "reversible": True,
        "rollback_target": "homeos",
        "needs_bootc_rebase": bool(plan.get("needs_bootc_rebase")),
        "bootc_staged": bootc_staged,
        "bootc_staged_image": bootc_staged_image,
        "reboot_required": reboot_required,
        "rebase_status": rebase_status,
        "target_image": target_image,
        "manual_command": state_doc["manual_command"],
        "message": msg,
        "steps": steps,
        "capabilities": get_tier_capabilities(tgt_tier, home=h),
        "ladder": build_upgrade_ladder(
            home=h,
            edition_path=edition_path,
            active_tier=tgt_tier,
            channel=eff_channel,
            status_path=status_path,
            pubkey_path=pubkey_path,
            licenses_dir=licenses_dir,
            appliance_lic_path=appliance_lic_path,
        ),
        "edition": edition,
        "state": state_doc,
    }


def rollback_to_homeos(
    *,
    home: Optional[Path] = None,
    edition_path: Optional[Path] = None,
    dry_run: bool = False,
    switch_shell: bool = True,
    rebase_os: bool = False,
    run_cmd: Optional[Callable[..., Tuple[int, str, str]]] = None,
    apply_shell_fn: Optional[Callable[[str], Any]] = None,
) -> Dict[str, Any]:
    """Reversibly return to calm HomeOS · Hearth mode while preserving all user data."""
    return execute_tier_upgrade(
        "hearth",
        home=home,
        edition_path=edition_path,
        dry_run=dry_run,
        sync_packs=False,
        rebase_os=rebase_os,
        switch_shell=switch_shell,
        run_cmd=run_cmd,
        apply_shell_fn=apply_shell_fn,
    )


def build_tiers_payload(
    *,
    cfg: Optional[Dict[str, Any]] = None,
    home: Optional[Path] = None,
    edition_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build JSON response payload for GET /tiers on aither-desktop (:47936) and hearth (:47942)."""
    h = home or Path.home()
    c = load_tier_contract(home=h)
    edition = read_system_edition(edition_path=edition_path)
    if isinstance(cfg, dict) and cfg.get("ui_shell"):
        active_id = normalize_tier_id(cfg.get("ui_shell"), default="aitheros")
        layout_mode = str(cfg.get("layout_mode") or "command").strip().lower()
        is_zen = layout_mode in ("zen", "minimal")
    else:
        act = read_active_tier(home=h, edition_path=edition_path)
        active_id = act["tier"]
        layout_mode = act["layout_mode"]
        is_zen = act["zen"]
    entitlements_map = get_all_tier_entitlements(home=h)
    lic_summary = _collect_verified_license_summary(home=h)
    return {
        "ok": True,
        "version": c.get("version", "1.0.0"),
        "active": active_id,
        "os_tier": tier_to_os_tier(active_id),
        "active_index": CANONICAL_TIER_ORDER.index(active_id),
        "layout_mode": layout_mode,
        "zen": is_zen,
        "order": list(CANONICAL_TIER_ORDER),
        "current": get_tier_profile(active_id, home=h),
        "capabilities": get_tier_capabilities(active_id, home=h),
        "tier_capabilities": copy.deepcopy(TIER_CAPABILITIES),
        "pricing": copy.deepcopy(TIER_PRICING),
        "entitlements": entitlements_map,
        "license": lic_summary,
        "checkout_url": AITHERSHOP_URL,
        "signin_cmd": DEFAULT_SIGNIN_CMD,
        "tiers": get_all_tier_profiles(home=h),
        "edition": edition,
        "upgrade_state": read_upgrade_state(home=h),
        "upgrade_ladder": build_upgrade_ladder(home=h, edition_path=edition_path, active_tier=active_id),
        "config_paths": c.get("config_paths", {}),
        "task_classes": c.get("task_classes", {}),
    }
