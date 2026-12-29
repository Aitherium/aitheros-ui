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
  3. uprizeos (UprizeOS) — Enterprise & SMB Business Workstation OS (WorkOS, CRM, Backends, XR)
  4. fairies  (FAIRIES)  — Server & Supercomputer Cluster OS (Control Plane + HPC Compute Plane)
"""
from __future__ import annotations

import copy
import json
import os
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CANONICAL_TIER_ORDER: Tuple[str, ...] = ("hearth", "aitheros", "uprizeos", "fairies")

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
        "tagline": "Home · Calm Family Desktop & GobboNet Local Companion",
        "description": "Warm OLED family desktop with plain-English spaces (Recipes, Budget, Study, Journal) and local-only GobboNet — zero jargon, safe defaults.",
        "brand_defaults": {
            "brand": "HomeOS",
            "slug": "hearth",
            "subtitle": "Family Seed OS",
            "portal_url": "https://aitherium.com/os/",
            "accent": "#f4a261",
            "accent_alt": "#e07a5f",
        },
        "theme_preset": "hearth",
        "palette": {
            "bg_void": "#040303",
            "bg_mid": "#0a0605",
            "bg_center": "#130b07",
            "primary": "#f4a261",
            "secondary": "#e07a5f",
            "highlight": "#ffcf5c",
            "card_bg": "rgba(13, 10, 8, 0.90)",
        },
        "bottom_clearance_px": 0,
        "default_ai": "gobbonet",
        "default_ai_label": "GobboNet",
        "default_ai_url": "http://127.0.0.1:4196",
        "default_ai_mcp": "http://127.0.0.1:4196/mcp",
        "default_ai_bin": "awnix-gobbonet",
        "default_apps": ["gobbonet", "hearth-spaces", "artcraft", "browser", "aitherone"],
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
        "tagline": "Pro · Sovereign AI Workstation · awcopilot + AitherShell + Mission Control",
        "description": "Sovereign DarkGlass workstation with awcopilot right-rail, Action Bar, AitherShell, Mission Control, Strata Files, Expeditions, and companion fairies.",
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
        "aliases": ["uprizeos", "upriseos", "uprize", "enterprise", "business", "spatial", "3d", "activity", "new", "3"],
        "glyph": "▲",
        "label": "UprizeOS",
        "short_label": "UprizeOS",
        "role": "Enterprise",
        "level": "Tier 3 · Enterprise & SMB Business Workstation OS",
        "target_user": "Enterprise & SMB teams, IT admins, revenue/ops operators, and XR knowledge workers",
        "domain": "WorkOS-parity Identity & Trust (enrolled in FAIRIES Server OS), SalesCompel CRM, Local/Cloud/BYOK Backends, Proton Suite, A2UI & Spatial XR",
        "tagline": "Enterprise · WorkOS AuthKit/Radar · SalesCompel CRM · Backends · Spatial XR",
        "description": "Enterprise/SMB Workstation OS enrolled in FAIRIES Server OS — WorkOS parity (SSO/AuthKit/Radar/SCIM/RBAC/Vault/SIEM), SalesCompel CRM, Backends, Proton Suite, A2UI & Spatial XR.",
        "brand_defaults": {
            "brand": "UprizeOS",
            "slug": "uprize",
            "subtitle": "Enterprise Workstation OS",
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
        "default_apps": ["workos", "salescompel", "backends", "proton", "zeroauthy", "browser", "terminal"],
        "default_services": [
            "awnix-uprize-desktop.service",
            "awnix-gestures.service",
            "awnix-a2ui-host.service",
            "awdive.service",
            "awnix-stt.service",
            "awnix-stt-shim.service",
            "awnix-fairy-voice.service",
            "awnix-xr.service",
            "awnix-xr-overlay.service",
        ],
        "hidden_surfaces": ["aitheros_mmo_hotbar", "aitheros_side_rails", "family_seed_starters"],
        "capabilities": ["workos_parity", "authkit_radar", "fairies_enrollment", "salescompel_crm", "backends_hub", "spatial_3d", "gestures", "voice", "agentic", "a2ui", "mcp_to_ui", "awkit"],
        "flagship_demo_flow": {
            "id": "uprizeos-enterprise-demo",
            "title": "60s Enterprise & SMB Business OS Demo",
            "steps": [
                "Open Enterprise Identity & Trust (WorkOS Parity): 1-click FAIRIES Server enrollment + AuthKit MFA/Invites + Radar live defense",
                "Switch to SalesCompel CRM pipeline and Local/Cloud/BYOK Backends routing telemetry",
                "Generate a live A2UI v0.9 business app or toggle Spatial XR Command Deck",
            ],
        },
        "actionbar_profile": {
            "density": "adaptive",
            "default_visible": True,
            "allowed_lanes": ["ring", "window", "agents", "enterprise", "xr"],
            "quick_actions": ["workos", "crm", "backends", "generate_ui", "xr_toggle", "drive"],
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
            "allowed_ctrl_scopes": ["audio", "display", "xr", "windows", "apps", "shell_switch", "workos_read"],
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
        "role": "Server & HPC",
        "level": "Tier 4 · Server & Supercomputer Cluster OS",
        "target_user": "Infrastructure/HPC engineers, enterprise control-plane admins, and distributed AI cluster operators",
        "domain": "Dual-Plane Sovereign Server OS: Control Plane (AitherIdentity/WorkOS enrollment for UprizeOS, Vault, Registry, Flow) + Compute Plane (bare-metal PXE/bootc, awzeal-3fs KV, AitherApex-284B/552B, MoLoRA)",
        "tagline": "Tier 4 · FAIRIES Server & Supercomputer Cluster OS (Control Plane + HPC Fabric)",
        "description": "FAIRIES (Frontier Artificial Intelligence Research in Ethical Sciences) unites the Enterprise Server Control Plane (AitherIdentity/WorkOS fleet enrollment, Secrets, Registry) with the HPC Compute Plane (awnix PXE/bootc, awzeal-3fs KV, MoLoRA).",
        "planes": {
            "control_plane": {
                "label": "Server OS Control Plane",
                "services": ["AitherIdentity (WorkOS Parity)", "AitherSecrets Vault", "AitherRegistry", "AitherFlow", "AitherComet + AitherZero IaC"],
                "role": "Enrolls and governs UprizeOS enterprise workstations (SSO/SCIM/AuthKit/Radar/RBAC/SIEM)",
            },
            "compute_plane": {
                "label": "HPC Supercomputer Compute Plane",
                "services": ["awnix bootc + awboot PXE", "awzeal-core + awzeal-3fs KV", "AitherApex-284B/552B Inference", "Certified MoLoRA Training"],
                "role": "Bare-metal GPU racks, DGX Spark / Blackwell supernodes, distributed inference & continual training",
            },
        },
        "companion_fairies_note": "Distinct from lowercase cross-tier companion fairies (awdesk orbiting agent sprites & awnix-fairy-voice narrator).",
        "brand_defaults": {
            "brand": "FAIRIES",
            "slug": "fairies",
            "subtitle": "Server & HPC Cluster OS",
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
        "default_ai_label": "awzeal-core · 3FS KV · MoLoRA",
        "default_ai_url": "http://127.0.0.1:47942",
        "hpc_url": "http://127.0.0.1:47942/hpc",
        "web_url": "https://fairies.space/",
        "default_apps": ["fairies-hpc", "workos-fleet", "model-forge", "aither-flow", "aither-registry", "terminal"],
        "default_services": ["awnix-hearth-desktop.service"],
        "hidden_surfaces": ["family_seed_starters", "family_popover_items", "aitheros_mmo_hotbar", "aitheros_side_rails"],
        "capabilities": ["server_control_plane", "workos_fleet_host", "hpc_cluster", "awzeal_3fs", "molora", "pxe_bootc", "cluster_estimator"],
        "flagship_demo_flow": {
            "id": "fairies-dual-plane-demo",
            "title": "60s Dual-Plane Server & HPC Cluster Demo",
            "steps": [
                "Inspect live Dual-Plane HUD: Server Control Plane (WorkOS/AitherIdentity + enrolled UprizeOS nodes) alongside Compute Plane (GPU silicon + AitherMesh rack)",
                "Open /hpc Topology & Capacity Estimator with verified batch=1 silicon & MoLoRA receipts",
                "Dispatch live cluster/fabric inspection or jump cleanly to any enrolled UprizeOS / AitherOS / HomeOS tier",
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


def get_tier_profile(tier_id: Any, *, home: Optional[Path] = None) -> Dict[str, Any]:
    """Return a deepcopy of the canonical Tier Profile dict."""
    tid = normalize_tier_id(tier_id)
    c = load_tier_contract(home=home)
    tiers = c.get("tiers") if isinstance(c.get("tiers"), dict) else _FALLBACK_TIERS
    return copy.deepcopy(tiers.get(tid) or _FALLBACK_TIERS[tid])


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


def read_active_tier(
    *,
    home: Optional[Path] = None,
    fallback_http: bool = False,
    status_url: str = "http://127.0.0.1:47936/status",
) -> Dict[str, Any]:
    """Read the live active OS tier from desktop.json (primary: ~/.config/awnix/desktop.json, fallback: ~/.config/aither/desktop.json -> :47936/status)."""
    h = home or Path.home()
    cfg_p = resolve_desktop_config_path(home=h)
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
    raw_shell = str(raw.get("ui_shell") or "").strip().lower()
    tier = normalize_tier_id(raw_shell, default="aitheros") if raw_shell else "aitheros"
    layout_mode = str(raw.get("layout_mode") or "command").strip().lower()
    is_zen = layout_mode in ("zen", "minimal")
    return {
        "tier": tier,
        "ui_shell": tier,
        "layout_mode": layout_mode,
        "zen": is_zen,
        "config_path": str(cfg_p),
        "source": source,
        "profile": get_tier_profile(tier, home=h),
    }


def build_tiers_payload(*, cfg: Optional[Dict[str, Any]] = None, home: Optional[Path] = None) -> Dict[str, Any]:
    """Build JSON response payload for GET /tiers on aither-desktop (:47936) and hearth (:47942)."""
    h = home or Path.home()
    c = load_tier_contract(home=h)
    if isinstance(cfg, dict) and cfg.get("ui_shell"):
        active_id = normalize_tier_id(cfg.get("ui_shell"), default="aitheros")
        layout_mode = str(cfg.get("layout_mode") or "command").strip().lower()
        is_zen = layout_mode in ("zen", "minimal")
    else:
        act = read_active_tier(home=h)
        active_id = act["tier"]
        layout_mode = act["layout_mode"]
        is_zen = act["zen"]
    return {
        "ok": True,
        "version": c.get("version", "1.0.0"),
        "active": active_id,
        "active_index": CANONICAL_TIER_ORDER.index(active_id),
        "layout_mode": layout_mode,
        "zen": is_zen,
        "order": list(CANONICAL_TIER_ORDER),
        "current": get_tier_profile(active_id, home=h),
        "tiers": get_all_tier_profiles(home=h),
        "config_paths": c.get("config_paths", {}),
        "task_classes": c.get("task_classes", {}),
    }
