"""Native AitherOS Flagship Agentic & Studio Apps Backend.

Provides real, local-first, zero-stub desktop experiences mounted by
`awnix-mission-control-server` (:9446) under `/apps/<app_id>/` and hosted with
guaranteed-unique Wayland app_ids through `awnix-host`:

  Flagship Agent Experiences (6):
    - atlas              Atlas — Fleet & Project Orchestrator (Expeditions, Decisions, awrise, awsh)
    - iris               Iris — Visual Artisan & Media Director (ComfyUI, Sana TRT, NB3, WAN 2.2, Gallery)
    - saga               Saga — World Builder, Codex & Story Studio (Local Projects + app.aitherium.com/saga)
    - demi               Demi (Demiurge) — Code Architect & Forge Studio (Git Repos, awsh :8362, Fusion)
    - vera               Vera — The Herald (Markdown Editorial & Spec Studio + Local Vault)
    - hera               Hera — The Wire (Live Platform Broadcast, Fleet Pulse & Decision-Gated Comms)

  Flagship Studio, Engine, Game & OSINT Surfaces (4):
    - eusyra-studio      Eusyra Studio (Film Director + Real Eusyra Sound DAW :4195 + Cast/Voice + Creator Space :4190)
    - darkmatter-engine  DarkMatter Engine (Real darkmatter-core :8480 3D Physics, Bob CAD & Streamable MCP)
    - dark-matters       Dark Matters (Real dark-matters :8799 3D RPG, Town World :8797 & Fleet Living Desktop)
    - aithernet          AitherNet (formerly ShadowBroker — Real OSINT Globe :3100/:8000, MicroSec :8240 & Mesh)
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

try:
    import awnix_studio_native as _studio_native  # type: ignore
except Exception:
    _studio_native = None  # type: ignore[assignment]

try:
    import awnix_stack_api as _stack_api  # type: ignore
except Exception:
    _stack_api = None  # type: ignore[assignment]


FLAGSHIP_APPS: Dict[str, Dict[str, Any]] = {
    "atlas": {
        "id": "atlas",
        "kind": "agent",
        "agent_id": "atlas",
        "name": "Atlas",
        "title": "Atlas · Fleet & Project Orchestrator",
        "subtitle": "Expeditions, Kanban & PM board, live Decision Cards, awrise schedules, and fleet telemetry",
        "accent": "#38BDF8",
        "accent_alt": "#00E5FF",
        "icon": "🧭",
        "launcher": "awnix-atlas",
        "cloud_url": "https://aitherium.com/?app=atlas-pm",
        "cloud_label": "Open Atlas PM Cloud",
        "quick_prompts": [
            "Audit live fleet health and summarize anything degraded or awaiting a decision.",
            "Break down our top priority into an ordered expedition with verification gates.",
            "Review active awsh harness sessions and open decision cards right now.",
        ],
    },
    "iris": {
        "id": "iris",
        "kind": "agent",
        "agent_id": "iris",
        "name": "Iris",
        "title": "Iris · Visual Artisan & Media Director",
        "subtitle": "Multi-engine generation (ComfyUI, Sana 1.6B TRT, Nano Banana 3), Character Forge, WAN 2.2 video & gallery",
        "accent": "#EC4899",
        "accent_alt": "#F472B6",
        "icon": "🎨",
        "launcher": "awnix-iris",
        "cloud_url": "https://app.aitherium.com/studio?mode=design",
        "cloud_label": "Open Iris Design Cloud",
        "quick_prompts": [
            "Craft a consistent character sheet prompt in DarkGlass obsidian style with exact lighting cues.",
            "Design a 3-shot storyboard sequence ready for Sana 1.6B TRT keyframes and WAN 2.2 motion.",
            "Review my active brand palette and suggest key visual framing for a launch hero image.",
        ],
    },
    "saga": {
        "id": "saga",
        "kind": "agent",
        "agent_id": "saga",
        "name": "Saga",
        "title": "Saga · World Builder & Story Studio",
        "subtitle": "Worlds, Lore Codex, Characters, Chapters, LitRPG Play, Iris art & DarkMatter 3D staging",
        "accent": "#A855F7",
        "accent_alt": "#C084FC",
        "icon": "📖",
        "launcher": "awnix-saga",
        "cloud_url": "https://app.aitherium.com/saga",
        "cloud_label": "Open Saga Cloud Studio",
        "quick_prompts": [
            "Expand the active world's lore codex with 3 factions, conflicting motives, and a central mystery.",
            "Draft the next interactive scene beat with 3 meaningful player choices and state consequences.",
            "Turn the current chapter beat into a DarkMatter 3D stage direction and Iris keyframe prompt.",
        ],
    },
    "demi": {
        "id": "demi",
        "kind": "agent",
        "agent_id": "demiurge",
        "name": "Demi",
        "title": "Demi (Demiurge) · Code Architect & Forge Studio",
        "subtitle": "Live repositories & worktrees, awsh coding harnesses (:8362), Fusion router tiers & architecture review",
        "accent": "#818CF8",
        "accent_alt": "#06B6D4",
        "icon": "⚒️",
        "launcher": "awnix-demi",
        "cloud_url": "https://app.aitherium.com/?app=ide",
        "cloud_label": "Open Forge IDE Cloud",
        "quick_prompts": [
            "Inspect the active repository status and propose a minimal, test-verified refactor plan.",
            "Recommend the best local/Fusion model tier for an architectural review vs rapid test fixes.",
            "Draft an awgit-safe implementation checklist with hard live verification gates.",
        ],
    },
    "vera": {
        "id": "vera",
        "kind": "agent",
        "agent_id": "vera",
        "name": "Vera",
        "title": "Vera · The Herald (Editorial & Spec Studio)",
        "subtitle": "Markdown editorial desk, live preview, local article vault, technical specs & AitherOne publishing bridge",
        "accent": "#2DD4BF",
        "accent_alt": "#34D399",
        "icon": "✒️",
        "launcher": "awnix-vera",
        "cloud_url": "https://app.aitherium.com/vera",
        "cloud_label": "Open Vera Herald Cloud",
        "quick_prompts": [
            "Tighten the active draft: cut filler, sharpen claims, and flag any statement missing verification.",
            "Turn our latest engineering milestone into a crisp technical blog post with concrete proof.",
            "Draft an API & UX specification table with clear acceptance criteria and edge cases.",
        ],
    },
    "hera": {
        "id": "hera",
        "kind": "agent",
        "agent_id": "hera",
        "name": "Hera",
        "title": "Hera · The Wire (Newsroom & Growth Ops)",
        "subtitle": "Live platform activity wire, local fleet pulse, multi-channel broadcast desk & Decision Card release gate",
        "accent": "#F43F5E",
        "accent_alt": "#FB7185",
        "icon": "📡",
        "launcher": "awnix-hera",
        "cloud_url": "https://app.aitherium.com/workspace/agents/hera",
        "cloud_label": "Open Hera Console Cloud",
        "quick_prompts": [
            "Turn today's live platform activity into a crisp 3-bullet broadcast update for Discord and Wesyn.",
            "Draft a multi-channel launch packet (Discord announcement, X thread, Substack teaser) for approval.",
            "Audit our current live broadcast feed and highlight any offline signals honestly.",
        ],
    },
    "eusyra-studio": {
        "id": "eusyra-studio",
        "kind": "studio",
        "agent_id": "iris",
        "name": "Eusyra Studio",
        "title": "Eusyra Studio · Film, Sound DAW, Cast Stage & Creator Suite",
        "subtitle": "Unified creator studio: Film/Video workflows, Eusyra Sound DAW (:4195), Agents Cast & Chatterbox Voice, Creator Space (:4190)",
        "accent": "#F472B6",
        "accent_alt": "#00E5FF",
        "icon": "🎬",
        "launcher": "awnix-eusyra-studio",
        "cloud_url": "https://studio.aitherium.com/",
        "cloud_label": "Open Eusyra Cloud Studio",
        "quick_prompts": [
            "Plan a 15-second Eusyra teaser: 3 keyframes, WAN 2.2 motion notes, and Eusyra Sound beat tempo.",
            "Write a 4-line dialogue scene for Aither, Iris, and Atlas ready for Chatterbox voice & DarkMatter 3D.",
            "Outline a Nixmas or character sticker pack manifest with 8 consistent poses and transparent styling.",
        ],
    },
    "darkmatter-engine": {
        "id": "darkmatter-engine",
        "kind": "engine",
        "agent_id": "demiurge",
        "name": "DarkMatter Engine",
        "title": "DarkMatter Engine · Deterministic 3D Physics & CAD Lab",
        "subtitle": "Real local darkmatter-core (:8480) — XPBD/FEA/PBF/MNA/Thermal/Blast solvers, Bob native 3D CAD & Streamable HTTP MCP",
        "accent": "#00E5FF",
        "accent_alt": "#34D399",
        "icon": "⚛️",
        "launcher": "awnix-darkmatter-engine",
        "cloud_url": "http://127.0.0.1:8480/",
        "cloud_label": "Open Full 3D Lab (:8480)",
        "quick_prompts": [
            "List the deterministic physics solvers and MCP tools exposed by DarkMatter Engine.",
            "Design a truss or XPBD tensile membrane experiment I can run in the local physics lab.",
            "Explain how to send a Bob native 3D CAD export into a Blender Cycles render pass.",
        ],
    },
    "dark-matters": {
        "id": "dark-matters",
        "kind": "game",
        "agent_id": "saga",
        "name": "Dark Matters",
        "title": "Dark Matters · The Lattice Realm (3D RPG & Town World)",
        "subtitle": "Launch the real local Dark Matters 3D engine (:8799), Town World (:8797), Triad Watch, or Fleet Living Desktop",
        "accent": "#A855F7",
        "accent_alt": "#F59E0B",
        "icon": "🎮",
        "launcher": "awnix-darkmatters",
        "cloud_url": "https://aitherium.com/?app=darkmatters",
        "cloud_label": "Open Fleet Realm",
        "quick_prompts": [
            "Draft a playable encounter in The Lattice Realm with grounded companion narration cues.",
            "Suggest a Town World cast scene to trigger via Kimodo motion and Chatterbox dialogue.",
            "Check which local Dark Matters runtime surfaces (:8799 / :8797) are live right now.",
        ],
    },
    "aithernet": {
        "id": "aithernet",
        "kind": "osint",
        "agent_id": "atlas",
        "name": "AitherNet",
        "title": "AitherNet · Global OSINT, Threat Intel & Mesh Globe",
        "subtitle": "Unified AitherNet OSINT board (formerly ShadowBroker, :3100/:8000), MicroSec ThreatFeed (:8240), AitherMesh peers & Universe",
        "accent": "#22D3EE",
        "accent_alt": "#FB7185",
        "icon": "🌐",
        "launcher": "awnix-aithernet",
        "cloud_url": "https://arc.aitherium.com/",
        "cloud_label": "Open AitherNet Universe",
        "quick_prompts": [
            "Summarize live AitherNet threat markers (:8240) and AitherMesh peer reachability right now.",
            "Draft an OSINT verification checklist for correlating orbital, maritime, and cyber feeds.",
            "Check whether the local AitherNet OSINT standby stack (:3100/:8000) is running or sleeping.",
        ],
    },
}

SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def _home_dir(home: Optional[Path] = None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def _runtime_dir() -> Path:
    rt = (os.environ.get("XDG_RUNTIME_DIR") or "").strip()
    if rt and Path(rt).is_dir():
        return Path(rt)
    uid_dir = Path(f"/run/user/{os.getuid()}")
    if uid_dir.is_dir():
        return uid_dir
    return Path(tempfile.gettempdir())


def _safe_slug(raw: str, prefix: str = "item") -> str:
    s = SLUG_RE.sub("-", str(raw or "").strip().lower()).strip("-_")[:48]
    return s or f"{prefix}-{uuid.uuid4().hex[:8]}"


def _tcp_open(host: str, port: int, timeout: float = 0.45) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 2.0,
) -> Dict[str, Any]:
    hdrs = {"Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    body: Optional[bytes] = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    ctx = None
    if url.startswith("https://127.0.0.1") or url.startswith("https://localhost"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"raw": raw[:500]}
            return {"ok": True, "status": resp.status, "data": parsed}
    except urllib.error.HTTPError as he:
        raw = he.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = {"error": raw[:400]}
        return {
            "ok": False,
            "status": he.code,
            "data": parsed,
            "error": str(parsed.get("error") or parsed.get("detail") or f"HTTP {he.code}"),
        }
    except Exception as exc:
        return {"ok": False, "status": 0, "error": str(exc)[:200]}


def _read_local_daemon_token(home: Optional[Path] = None) -> str:
    env_tok = os.environ.get("AITHER_LOCAL_TOKEN", "").strip()
    if env_tok:
        return env_tok
    h = _home_dir(home)
    for cand in (h / ".aither" / "daemon-token", h / ".aither" / "local-token"):
        try:
            if cand.is_file():
                tok = cand.read_text(encoding="utf-8").strip()
                if tok:
                    return tok
        except OSError:
            pass
    return ""


def _app_store_dir(namespace: str, home: Optional[Path] = None) -> Path:
    d = _home_dir(home) / ".aither" / namespace
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read_json_file(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        pass
    return default


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ── Local Service Discovery & Real Process Launching ──────────────────────────


def discover_darkmatter_core_dir(home: Optional[Path] = None) -> Optional[Path]:
    h = _home_dir(home)
    cands = [
        Path(os.environ["DARKMATTER_CORE_DIR"]).expanduser() if os.environ.get("DARKMATTER_CORE_DIR") else None,
        h / "dev" / "darkmatter-core",
        h / "darkmatter-core",
        Path("/opt/darkmatter-core"),
    ]
    for c in cands:
        if c and (c / "src" / "server" / "httpServer.mjs").is_file():
            return c
    return None


def discover_dark_matters_dir(home: Optional[Path] = None) -> Optional[Path]:
    h = _home_dir(home)
    cands = [
        Path(os.environ["DARKMATTERS_DIR"]).expanduser() if os.environ.get("DARKMATTERS_DIR") else None,
        h / "dark-matters",
        h / "dev" / "dark-matters",
        Path("/opt/dark-matters"),
    ]
    for c in cands:
        if c and (c / "engine" / "package.json").is_file():
            return c
    return None


def discover_aitheros_repo(home: Optional[Path] = None) -> Optional[Path]:
    h = _home_dir(home)
    cands = [
        Path(os.environ["AITHEROS_REPO"]).expanduser() if os.environ.get("AITHEROS_REPO") else None,
        Path(os.environ["AITHEROS_ROOT"]).expanduser() if os.environ.get("AITHEROS_ROOT") else None,
        h / "dev" / "AitherOS",
        h / "AitherOS",
    ]
    for c in cands:
        if c and (c / "AitherOS" / "apps").is_dir():
            return c
    return None


def start_darkmatter_engine(port: int = 8480, home: Optional[Path] = None) -> Dict[str, Any]:
    if _tcp_open("127.0.0.1", port, timeout=0.4):
        hz = _http_json(f"http://127.0.0.1:{port}/healthz", timeout=1.5)
        return {"ok": True, "already_running": True, "port": port, "url": f"http://127.0.0.1:{port}/", "health": hz.get("data")}
    repo = discover_darkmatter_core_dir(home=home)
    if not repo:
        return {"ok": False, "error": "darkmatter-core checkout not found (expected ~/dev/darkmatter-core)"}
    node_bin = shutil.which("node")
    if not node_bin:
        return {"ok": False, "error": "node runtime not found on PATH"}
    log_path = _runtime_dir() / "awnix-darkmatter-engine.log"
    env = dict(os.environ)
    env["PORT"] = str(port)
    env["HOST"] = "127.0.0.1"
    try:
        with open(log_path, "ab") as lf:
            proc = subprocess.Popen(
                [node_bin, "src/server/httpServer.mjs"],
                cwd=str(repo),
                env=env,
                stdout=lf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
    except OSError as exc:
        return {"ok": False, "error": f"failed to spawn darkmatter-core: {exc}"}
    for _ in range(30):
        time.sleep(0.15)
        if _tcp_open("127.0.0.1", port, timeout=0.35):
            hz = _http_json(f"http://127.0.0.1:{port}/healthz", timeout=1.5)
            return {
                "ok": True,
                "started": True,
                "pid": proc.pid,
                "port": port,
                "url": f"http://127.0.0.1:{port}/",
                "mcp_url": f"http://127.0.0.1:{port}/mcp",
                "log": str(log_path),
                "health": hz.get("data"),
            }
    return {"ok": False, "error": f"darkmatter-core did not bind :{port} in time (see {log_path})", "log": str(log_path)}


def start_dark_matters_game(port: int = 8799, home: Optional[Path] = None) -> Dict[str, Any]:
    if _tcp_open("127.0.0.1", port, timeout=0.4):
        return {"ok": True, "already_running": True, "port": port, "url": f"http://127.0.0.1:{port}/"}
    repo = discover_dark_matters_dir(home=home)
    if not repo:
        return {"ok": False, "error": "dark-matters checkout not found (expected ~/dark-matters)"}
    npm_bin = shutil.which("npm")
    if not npm_bin:
        return {"ok": False, "error": "npm not found on PATH"}
    log_path = _runtime_dir() / "awnix-dark-matters.log"
    env = dict(os.environ)
    env["PORT"] = str(port)
    try:
        with open(log_path, "ab") as lf:
            proc = subprocess.Popen(
                [npm_bin, "--prefix", "engine", "run", "web"],
                cwd=str(repo),
                env=env,
                stdout=lf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
    except OSError as exc:
        return {"ok": False, "error": f"failed to spawn dark-matters: {exc}"}
    for _ in range(40):
        time.sleep(0.2)
        if _tcp_open("127.0.0.1", port, timeout=0.35):
            return {"ok": True, "started": True, "pid": proc.pid, "port": port, "url": f"http://127.0.0.1:{port}/", "log": str(log_path)}
    return {
        "ok": True,
        "starting": True,
        "pid": proc.pid,
        "port": port,
        "url": f"http://127.0.0.1:{port}/",
        "log": str(log_path),
        "note": "Dark Matters engine is booting in background; refresh in a few seconds.",
    }


def start_eusyra_service(service: str, home: Optional[Path] = None) -> Dict[str, Any]:
    svc = str(service or "").strip().lower()
    repo = discover_aitheros_repo(home=home)
    if svc == "sound":
        port = 4195
        if _tcp_open("127.0.0.1", port, timeout=0.4):
            return {"ok": True, "already_running": True, "service": "sound", "port": port, "url": f"http://127.0.0.1:{port}/"}
        if not repo or not (repo / "AitherOS" / "apps" / "eusyra-sound" / "serve.py").is_file():
            return {"ok": False, "error": "AitherOS/apps/eusyra-sound/serve.py not found locally"}
        py_bin = shutil.which("python3.11") or shutil.which("python3") or sys.executable
        log_path = _runtime_dir() / "awnix-eusyra-sound.log"
        try:
            with open(log_path, "ab") as lf:
                proc = subprocess.Popen(
                    [py_bin, str(repo / "AitherOS" / "apps" / "eusyra-sound" / "serve.py"), "--port", str(port)],
                    cwd=str(repo / "AitherOS" / "apps" / "eusyra-sound"),
                    stdout=lf,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    close_fds=True,
                )
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        for _ in range(30):
            time.sleep(0.15)
            if _tcp_open("127.0.0.1", port, timeout=0.35):
                return {"ok": True, "started": True, "pid": proc.pid, "service": "sound", "port": port, "url": f"http://127.0.0.1:{port}/", "log": str(log_path)}
        return {"ok": False, "error": f"Eusyra Sound did not bind :{port} (see {log_path})", "log": str(log_path)}

    if svc == "creator-studio":
        port = 4190
        if _tcp_open("127.0.0.1", port, timeout=0.4):
            return {"ok": True, "already_running": True, "service": "creator-studio", "port": port, "url": f"http://127.0.0.1:{port}/"}
        if not repo or not (repo / "AitherOS" / "apps" / "creator-studio" / "serve.py").is_file():
            return {"ok": False, "error": "AitherOS/apps/creator-studio/serve.py not found locally"}
        py_bin = shutil.which("python3.11") or shutil.which("python3") or sys.executable
        log_path = _runtime_dir() / "awnix-creator-studio.log"
        try:
            with open(log_path, "ab") as lf:
                proc = subprocess.Popen(
                    [py_bin, str(repo / "AitherOS" / "apps" / "creator-studio" / "serve.py")],
                    cwd=str(repo / "AitherOS" / "apps" / "creator-studio"),
                    stdout=lf,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                    close_fds=True,
                )
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        for _ in range(30):
            time.sleep(0.15)
            if _tcp_open("127.0.0.1", port, timeout=0.35):
                return {"ok": True, "started": True, "pid": proc.pid, "service": "creator-studio", "port": port, "url": f"http://127.0.0.1:{port}/", "log": str(log_path)}
        return {"ok": False, "error": f"Creator Studio did not bind :{port} (see {log_path})", "log": str(log_path)}

    return {"ok": False, "error": f"unknown Eusyra service: {svc}"}


def control_aithernet_stack(action: str) -> Dict[str, Any]:
    act = str(action or "status").strip().lower()
    if act not in ("start", "stop", "status"):
        return {"ok": False, "error": f"unsupported action: {act}"}
    # Support both new aithernet-* and existing installed standby unit names (load-bearing compat).
    units = [
        ("aithernet-backend-standby.service", "shadowbroker-backend-standby.service"),
        ("aithernet-frontend-standby.service", "shadowbroker-frontend-standby.service"),
    ]
    user_units_dir = Path.home() / ".config" / "systemd" / "user"
    resolved: List[str] = []
    for preferred, legacy in units:
        if (user_units_dir / preferred).is_file():
            resolved.append(preferred)
        elif (user_units_dir / legacy).is_file():
            resolved.append(legacy)
    if act == "status":
        states: Dict[str, str] = {}
        for u in resolved:
            r = subprocess.run(["systemctl", "--user", "is-active", u], capture_output=True, text=True, timeout=2.0, check=False)
            states[u] = (r.stdout or r.stderr or "unknown").strip()
        return {"ok": True, "units": states, "frontend_3100": _tcp_open("127.0.0.1", 3100), "microsec_8240": _tcp_open("127.0.0.1", 8240)}
    if not resolved:
        return {"ok": False, "error": "No local AitherNet standby systemd units installed under ~/.config/systemd/user"}
    out: Dict[str, Any] = {}
    for u in resolved:
        r = subprocess.run(["systemctl", "--user", act, u], capture_output=True, text=True, timeout=15.0, check=False)
        out[u] = {"returncode": r.returncode, "stderr": r.stderr.strip()[:200]}
    return {"ok": all(v["returncode"] == 0 for v in out.values()), "action": act, "results": out, "frontend_3100": _tcp_open("127.0.0.1", 3100)}


# ── Real Local Agentic Chat (:10001 awsh-agent) ───────────────────────────────


def _agent_chat_sessions_path(app_id: str, home: Optional[Path] = None) -> Path:
    return _app_store_dir("agent-apps", home=home) / f"{_safe_slug(app_id, 'app')}_chat.json"


def load_chat_history(app_id: str, home: Optional[Path] = None) -> List[Dict[str, Any]]:
    data = _read_json_file(_agent_chat_sessions_path(app_id, home=home), [])
    return data if isinstance(data, list) else []


def _fusion_fallback_chat(
    spec: Dict[str, Any],
    agent_id: str,
    full_prompt: str,
    hist: List[Dict[str, Any]],
) -> Tuple[bool, str, str, str]:
    """Fail over to local Fusion Router (:8150 /v1/chat/completions) when :10001 is wedged or busy."""
    fusion_base = os.environ.get("AWNIX_FUSION_URL", "http://127.0.0.1:8150").rstrip("/")
    model_id = os.environ.get("AWNIX_FUSION_MODEL", "aitherzeal-35b-dgx").strip() or "aitherzeal-35b-dgx"
    messages: List[Dict[str, str]] = [
        {
            "role": "system",
            "content": (
                f"You are {spec['name']} ({spec['title']}) inside AitherOS. "
                f"Capabilities: {spec['subtitle']}. "
                "Be direct, accurate, concise, and never fabricate tool results or online status."
            ),
        }
    ]
    for item in hist[-8:]:
        r = str(item.get("role") or "")
        t = str(item.get("text") or "").strip()
        if r in ("user", "assistant") and t:
            messages.append({"role": r, "content": t[:1500]})
    messages.append({"role": "user", "content": full_prompt})

    res = _http_json(
        f"{fusion_base}/v1/chat/completions",
        method="POST",
        payload={"model": model_id, "messages": messages, "max_tokens": 768, "temperature": 0.4},
        timeout=35.0,
    )
    if not res.get("ok"):
        return False, "", "", str(res.get("error") or "Fusion router unreachable")
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    reply = ""
    if isinstance(data.get("choices"), list) and data["choices"]:
        reply = str(((data["choices"][0] or {}).get("message") or {}).get("content") or "").strip()
    if not reply:
        return False, "", "", "Fusion router returned an empty reply"
    used_model = str(data.get("model") or model_id)
    return True, reply, f"{used_model} (fusion-router)", ""


def agent_chat_send(app_id: str, payload: Dict[str, Any], *, home: Optional[Path] = None) -> Tuple[int, Dict[str, Any]]:
    spec = FLAGSHIP_APPS.get(app_id)
    if not spec:
        return 404, {"ok": False, "error": f"Unknown app: {app_id}"}
    message = str(payload.get("message") or payload.get("prompt") or "").strip()
    if not message:
        return 400, {"ok": False, "error": "message is required"}
    context_note = str(payload.get("context") or "").strip()
    agent_id = str(payload.get("agent") or spec.get("agent_id") or "aither").strip().lower()
    session_id = str(payload.get("session_id") or f"awnix-app-{app_id}").strip()

    agent_base = os.environ.get("AWNIX_AGENT_URL", "http://127.0.0.1:10001").rstrip("/")
    tok = _read_local_daemon_token(home=home)
    hdrs: Dict[str, str] = {}
    if tok:
        hdrs["X-Aither-Local-Token"] = tok
        hdrs["Authorization"] = f"Bearer {tok}"

    full_prompt = message
    if context_note:
        full_prompt = f"[App Context: {spec['title']}]\n{context_note}\n\n[User Request]\n{message}"

    hist = load_chat_history(app_id, home=home)
    t0 = time.perf_counter()

    # Skip hanging on :10001 if its health reports a wedged inflight turn (>10s)
    skip_primary_reason = ""
    h_probe = _http_json(f"{agent_base}/health", timeout=1.2)
    if h_probe.get("ok") and isinstance(h_probe.get("data"), dict):
        chat_st = h_probe["data"].get("chat") or {}
        if int(chat_st.get("inflight") or 0) > 0 and float(chat_st.get("oldest_age_s") or 0) > 10.0:
            skip_primary_reason = f"awsh-agent busy (inflight={chat_st.get('inflight')}, age={chat_st.get('oldest_age_s')}s)"

    if skip_primary_reason:
        res: Dict[str, Any] = {"ok": False, "status": 503, "error": skip_primary_reason}
    else:
        res = _http_json(
            f"{agent_base}/chat",
            method="POST",
            payload={
                "message": full_prompt,
                "agent": agent_id,
                "session_id": session_id,
                "source": f"awnix-app:{app_id}",
            },
            headers=hdrs,
            timeout=14.0,
        )

    reply = ""
    model = ""
    if res.get("ok"):
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        reply = str(data.get("response") or data.get("reply") or data.get("content") or data.get("message") or "").strip()
        if not reply and isinstance(data.get("choices"), list) and data["choices"]:
            reply = str(((data["choices"][0] or {}).get("message") or {}).get("content") or "").strip()
        model = str(data.get("model") or data.get("llm_backend") or "local-awsh-agent")

    fusion_err = ""
    if not reply:
        f_ok, f_reply, f_model, fusion_err = _fusion_fallback_chat(spec, agent_id, full_prompt, hist)
        if f_ok:
            reply = f_reply
            model = f_model

    elapsed_ms = int((time.perf_counter() - t0) * 1000)
    ts = int(time.time())
    hist.append({"role": "user", "text": message, "agent": agent_id, "ts": ts})

    if not reply:
        err_msg = str(res.get("error") or "Local awsh-agent (:10001) returned empty reply")
        if fusion_err:
            err_msg = f"{err_msg}; Fusion failover failed: {fusion_err}"
        _write_json_atomic(_agent_chat_sessions_path(app_id, home=home), hist[-60:])
        return 502, {
            "ok": False,
            "error": f"Local agent runtime ({agent_base}) failed: {err_msg}",
            "agent": agent_id,
            "elapsed_ms": elapsed_ms,
        }

    hist.append({"role": "assistant", "text": reply, "agent": agent_id, "model": model, "elapsed_ms": elapsed_ms, "ts": int(time.time())})
    _write_json_atomic(_agent_chat_sessions_path(app_id, home=home), hist[-60:])
    return 200, {
        "ok": True,
        "reply": reply,
        "agent": agent_id,
        "model": model,
        "elapsed_ms": elapsed_ms,
        "history": hist[-30:],
    }


# ── Per-App Real State Collectors & Domain Actions ────────────────────────────


def _collect_local_repos(home: Optional[Path] = None, limit: int = 16) -> List[Dict[str, Any]]:
    h = _home_dir(home)
    roots = [h / "dev", h]
    seen: set[str] = set()
    repos: List[Dict[str, Any]] = []
    for root in roots:
        if not root.is_dir():
            continue
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for p in entries:
            if len(repos) >= limit:
                break
            if not p.is_dir() or p.name.startswith("."):
                continue
            if not (p / ".git").exists():
                continue
            key = str(p.resolve())
            if key in seen:
                continue
            seen.add(key)
            branch = ""
            head_msg = ""
            dirty = 0
            try:
                br = subprocess.run(["git", "-C", str(p), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=1.5, check=False)
                branch = br.stdout.strip()
                lg = subprocess.run(["git", "-C", str(p), "log", "-n", "1", "--format=%h %s"], capture_output=True, text=True, timeout=1.5, check=False)
                head_msg = lg.stdout.strip()[:96]
                st = subprocess.run(["git", "-C", str(p), "status", "--porcelain"], capture_output=True, text=True, timeout=1.5, check=False)
                dirty = len([ln for ln in st.stdout.splitlines() if ln.strip()])
            except Exception:
                pass
            repos.append({
                "name": p.name,
                "path": str(p),
                "branch": branch or "detached",
                "head": head_msg,
                "dirty": dirty,
            })
    return repos


def _collect_awrise_jobs(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    h = _home_dir(home)
    for cand in (h / ".aither" / "awrise" / "jobs.json", h / ".config" / "awrise" / "jobs.json"):
        doc = _read_json_file(cand, None)
        if isinstance(doc, dict):
            jobs_map = doc.get("jobs") if isinstance(doc.get("jobs"), dict) else doc
            out: List[Dict[str, Any]] = []
            for k, v in list(jobs_map.items())[:25]:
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


def _collect_mesh_peers() -> List[Dict[str, Any]]:
    ts_bin = shutil.which("tailscale")
    if not ts_bin:
        return []
    try:
        r = subprocess.run([ts_bin, "status", "--json"], capture_output=True, text=True, timeout=2.5, check=False)
        if r.returncode != 0:
            return []
        doc = json.loads(r.stdout)
        peers: List[Dict[str, Any]] = []
        self_node = doc.get("Self")
        if isinstance(self_node, dict):
            ips = self_node.get("TailscaleIPs") or []
            peers.append({
                "name": str(self_node.get("HostName") or "this-node"),
                "ip": str(ips[0]) if ips else "",
                "os": str(self_node.get("OS") or ""),
                "online": True,
                "self": True,
            })
        peer_map = doc.get("Peer") or {}
        if isinstance(peer_map, dict):
            for p in peer_map.values():
                if not isinstance(p, dict):
                    continue
                ips = p.get("TailscaleIPs") or []
                peers.append({
                    "name": str(p.get("HostName") or p.get("DNSName") or "peer").split(".")[0],
                    "ip": str(ips[0]) if ips else "",
                    "os": str(p.get("OS") or ""),
                    "online": bool(p.get("Online", False)),
                    "self": False,
                })
        return sorted(peers, key=lambda x: (not x["self"], not x["online"], x["name"]))
    except Exception:
        return []


def _collect_local_gallery(home: Optional[Path] = None, limit: int = 24) -> List[Dict[str, Any]]:
    h = _home_dir(home)
    dirs = [h / "Aither-Media", h / ".aither" / "iris-gallery", h / "Screenshots", h / "Pictures"]
    exts = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
    items: List[Tuple[float, Path]] = []
    for d in dirs:
        if not d.is_dir():
            continue
        try:
            for p in d.iterdir():
                if p.is_file() and p.suffix.lower() in exts:
                    try:
                        items.append((p.stat().st_mtime, p))
                    except OSError:
                        pass
        except OSError:
            pass
    items.sort(key=lambda t: t[0], reverse=True)
    out: List[Dict[str, Any]] = []
    for mtime, p in items[:limit]:
        out.append({
            "name": p.name,
            "path": str(p),
            "folder": p.parent.name,
            "mtime": int(mtime),
            "size_kb": max(1, int(p.stat().st_size / 1024)),
        })
    return out


def _collect_local_decisions(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    # Probe live awdesk (:47931) first, then local ~/.aither/decisions
    res = _http_json("http://127.0.0.1:47931/decisions", timeout=1.5)
    if res.get("ok"):
        d = res.get("data")
        cards = d.get("cards") if isinstance(d, dict) else (d if isinstance(d, list) else [])
        if isinstance(cards, list):
            return [c for c in cards if isinstance(c, dict)][:20]
    h = _home_dir(home)
    dec_dir = h / ".aither" / "decisions"
    out: List[Dict[str, Any]] = []
    if dec_dir.is_dir():
        for fp in sorted(dec_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:20]:
            doc = _read_json_file(fp, None)
            if isinstance(doc, dict):
                out.append(doc)
    return out


def _create_decision_card(title: str, summary: str, *, source: str, home: Optional[Path] = None) -> Dict[str, Any]:
    cid = f"dec-{uuid.uuid4().hex[:8]}"
    card = {
        "id": cid,
        "title": title[:160],
        "summary": summary[:1000],
        "source": source,
        "status": "pending",
        "created_at": int(time.time()),
        "options": [
            {"key": "approve", "label": "Approve & Publish"},
            {"key": "revise", "label": "Needs Revision"},
            {"key": "reject", "label": "Reject"},
        ],
    }
    dec_dir = _home_dir(home) / ".aither" / "decisions"
    dec_dir.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(dec_dir / f"{cid}.json", card)
    return card


def get_app_state(app_id: str, *, home: Optional[Path] = None) -> Tuple[int, Dict[str, Any]]:
    spec = FLAGSHIP_APPS.get(app_id)
    if not spec:
        return 404, {"ok": False, "error": f"Unknown app: {app_id}"}

    agent_health = _http_json(os.environ.get("AWNIX_AGENT_URL", "http://127.0.0.1:10001").rstrip("/") + "/health", timeout=2.0)
    awsh_health = _http_json("http://127.0.0.1:8362/health", timeout=2.0)
    awnode_health = _http_json("http://127.0.0.1:8310/health", timeout=2.0)

    base: Dict[str, Any] = {
        "ok": True,
        "app": spec,
        "runtime": {
            "agent_online": bool(agent_health.get("ok")),
            "agent_model": (agent_health.get("data") or {}).get("llm_backend") if isinstance(agent_health.get("data"), dict) else None,
            "awsh_online": bool(awsh_health.get("ok")),
            "awsh_sessions": (awsh_health.get("data") or {}).get("sessions", 0) if isinstance(awsh_health.get("data"), dict) else 0,
            "awnode_online": bool(awnode_health.get("ok")),
        },
        "chat_history": load_chat_history(app_id, home=home)[-24:],
    }

    if app_id == "atlas":
        work = {}
        if _stack_api is not None and hasattr(_stack_api, "stack_work"):
            try:
                work = _stack_api.stack_work()
            except Exception:
                work = {}
        base["atlas"] = {
            "decisions": _collect_local_decisions(home=home),
            "awrise_jobs": _collect_awrise_jobs(home=home),
            "mesh_peers": _collect_mesh_peers(),
            "work": work,
        }
        return 200, base

    if app_id == "iris":
        sana = _studio_native.sana_status() if _studio_native is not None else {"ready": False}
        roster = _studio_native.AGENTS_OF_AITHERIUM if _studio_native is not None else []
        base["iris"] = {
            "iris_8786": _tcp_open("127.0.0.1", 8786),
            "comfyui_8188": _tcp_open("127.0.0.1", 8188),
            "sana": sana,
            "roster": roster,
            "gallery": _collect_local_gallery(home=home),
        }
        return 200, base

    if app_id == "saga":
        pdir = _app_store_dir("saga/projects", home=home)
        projects: List[Dict[str, Any]] = []
        for fp in sorted(pdir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            doc = _read_json_file(fp, None)
            if isinstance(doc, dict):
                projects.append(doc)
        if not projects:
            starter = {
                "id": "lattice-chronicles",
                "title": "The Lattice Chronicles",
                "genre": "Cyberpunk LitRPG / Sovereign Sci-Fi",
                "premise": "A living operating system awakens across a mesh of sovereign worlds.",
                "world_atlas": [
                    {"name": "Obsidian Citadel", "region": "Core Ring", "notes": "Seat of Aither, Atlas, and Demiurge."},
                    {"name": "Eusyra Spire", "region": "Prism Ward", "notes": "Iris's holographic film, sound & character foundry."},
                ],
                "codex": [
                    {"term": "AitherMesh", "kind": "Infrastructure", "summary": "Encrypted WireGuard ley-lines linking sovereign nodes."},
                ],
                "characters": [
                    {"name": "Aither", "role": "Prime Spirit", "voice": "chatterbox:aither"},
                    {"name": "Saga", "role": "Narrative Director", "voice": "chatterbox:saga"},
                ],
                "chapters": [
                    {"title": "Chapter 1: First Signal", "summary": "The mesh wakes up and the first expedition launches.", "body": "Electric-cyan telemetry flickered across the DarkGlass skyline as the first sovereign node answered the call."},
                ],
                "updated_at": int(time.time()),
            }
            _write_json_atomic(pdir / "lattice-chronicles.json", starter)
            projects.append(starter)
        base["saga"] = {
            "projects": projects,
            "cloud_url": "https://app.aitherium.com/saga",
            "darkmatter_town_8797": _tcp_open("127.0.0.1", 8797),
            "iris_8786": _tcp_open("127.0.0.1", 8786),
        }
        return 200, base

    if app_id == "demi":
        fusion = _http_json("http://127.0.0.1:8150/health", timeout=0.8)
        sessions_res = _http_json("http://127.0.0.1:8362/api/sessions", timeout=1.0)
        sessions_data = sessions_res.get("data")
        sessions = sessions_data if isinstance(sessions_data, list) else (sessions_data.get("sessions", []) if isinstance(sessions_data, dict) else [])
        base["demi"] = {
            "repos": _collect_local_repos(home=home),
            "awsh_sessions": sessions[:20],
            "fusion_8150": bool(fusion.get("ok")),
            "awsh_harnesses": (awsh_health.get("data") or {}).get("harnesses_installed", []) if isinstance(awsh_health.get("data"), dict) else [],
        }
        return 200, base

    if app_id == "vera":
        adir = _app_store_dir("vera/articles", home=home)
        articles: List[Dict[str, Any]] = []
        for fp in sorted(adir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            doc = _read_json_file(fp, None)
            if isinstance(doc, dict):
                articles.append(doc)
        if not articles:
            starter_art = {
                "id": "aitheros-native-apps-brief",
                "title": "AitherOS Native Agent Experiences — Spec & Editorial Brief",
                "kind": "technical-article",
                "status": "draft",
                "tags": ["aitheros", "agents", "local-first"],
                "body": "# AitherOS Native Agent Experiences\n\nEvery flagship spirit — **Atlas**, **Iris**, **Saga**, **Demi**, **Vera**, and **Hera** — runs as a dedicated, sovereign local app wired to real daemons (`:10001`, `:8362`, `:8310`, `:9446`).\n\n## Verification Checklist\n- [x] Real local agent chat with persistent memory\n- [x] Declarative Hyprland extension manifest (`95-awnix-extensions.conf`)\n- [ ] Human review before external publication\n",
                "updated_at": int(time.time()),
            }
            _write_json_atomic(adir / "aitheros-native-apps-brief.json", starter_art)
            articles.append(starter_art)
        briefings_dir = _home_dir(home) / "Briefings"
        workspace_docs: List[Dict[str, str]] = []
        for scan_dir in (briefings_dir, _home_dir(home)):
            if scan_dir.is_dir():
                for md in sorted(scan_dir.glob("*.md"))[:12]:
                    workspace_docs.append({"name": md.name, "path": str(md)})
        base["vera"] = {
            "articles": articles,
            "workspace_docs": workspace_docs[:16],
            "aitherone_8224": _tcp_open("127.0.0.1", 8224),
        }
        return 200, base

    if app_id == "hera":
        bdir = _app_store_dir("hera/broadcasts", home=home)
        broadcasts: List[Dict[str, Any]] = []
        for fp in sorted(bdir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            doc = _read_json_file(fp, None)
            if isinstance(doc, dict):
                broadcasts.append(doc)
        wire = _http_json("https://api.aitherium.com/api/live-activity", timeout=2.2)
        base["hera"] = {
            "wire_online": bool(wire.get("ok")),
            "wire": wire.get("data") if wire.get("ok") else None,
            "wire_error": None if wire.get("ok") else wire.get("error"),
            "broadcasts": broadcasts,
            "decisions": _collect_local_decisions(home=home),
        }
        return 200, base

    if app_id == "eusyra-studio":
        sana = _studio_native.sana_status() if _studio_native is not None else {"ready": False}
        roster = _studio_native.AGENTS_OF_AITHERIUM if _studio_native is not None else []
        repo = discover_aitheros_repo(home=home)
        base["eusyra"] = {
            "iris_8786": _tcp_open("127.0.0.1", 8786),
            "comfyui_8188": _tcp_open("127.0.0.1", 8188),
            "sound_4195": _tcp_open("127.0.0.1", 4195),
            "sound_local_available": bool(repo and (repo / "AitherOS" / "apps" / "eusyra-sound" / "serve.py").is_file()),
            "creator_studio_4190": _tcp_open("127.0.0.1", 4190),
            "creator_studio_local_available": bool(repo and (repo / "AitherOS" / "apps" / "creator-studio" / "serve.py").is_file()),
            "darkmatter_town_8797": _tcp_open("127.0.0.1", 8797),
            "voice_cloner_8768": _tcp_open("127.0.0.1", 8768),
            "sana": sana,
            "roster": roster,
            "gallery": _collect_local_gallery(home=home),
            "sound_cloud_url": "https://app.aitherium.com/studio/sound",
            "studio_cloud_url": "https://studio.aitherium.com/",
        }
        return 200, base

    if app_id == "darkmatter-engine":
        repo = discover_darkmatter_core_dir(home=home)
        dm_host = "127.0.0.1"
        up = _tcp_open("127.0.0.1", 8480)
        if not up:
            # Automatically fail over to configured AitherMesh DarkMatter Core host (env or ~/.aither/mesh.json)
            fleet_host = os.environ.get("AITHER_DARKMATTER_HOST", "").strip()
            if not fleet_host:
                try:
                    from awnix_mesh_config import get_gpu_host
                    fleet_host = get_gpu_host(home=home)
                except Exception:
                    fleet_host = ""
            if fleet_host and _tcp_open(fleet_host, 8480, timeout=0.6):
                dm_host = fleet_host
                up = True
        dm_base = f"http://{dm_host}:8480"
        hz = _http_json(f"{dm_base}/healthz", timeout=1.2) if up else {"ok": False}
        scenarios = _http_json(f"{dm_base}/api/scenarios", timeout=1.2) if up else {"ok": False}
        tools = _http_json(f"{dm_base}/api/tools", timeout=1.2) if up else {"ok": False}
        base["darkmatter_engine"] = {
            "repo_found": repo is not None,
            "repo_path": str(repo) if repo else "",
            "online": up and bool(hz.get("ok")),
            "host": dm_host,
            "port": 8480,
            "url": f"{dm_base}/",
            "mcp_url": f"{dm_base}/mcp",
            "health": hz.get("data") if hz.get("ok") else None,
            "scenarios": scenarios.get("data") if scenarios.get("ok") else [],
            "tools": tools.get("data") if tools.get("ok") else [],
        }
        return 200, base

    if app_id == "dark-matters":
        repo = discover_dark_matters_dir(home=home)
        base["dark_matters"] = {
            "repo_found": repo is not None,
            "repo_path": str(repo) if repo else "",
            "local_8799": _tcp_open("127.0.0.1", 8799),
            "town_8797": _tcp_open("127.0.0.1", 8797),
            "local_url": "http://127.0.0.1:8799/",
            "town_local_url": "http://127.0.0.1:8797/town-world/",
            "fleet_url": "https://aitherium.com/?app=darkmatters",
            "town_cloud_url": "https://aitherium.com/town/",
            "watch_url": "https://aitherium.com/?app=darkmatters&mode=watch",
        }
        return 200, base

    if app_id == "aithernet":
        fe_up = _tcp_open("127.0.0.1", 3100)
        ms_up = _tcp_open("127.0.0.1", 8240)
        threats = _http_json("http://127.0.0.1:8240/api/threats", timeout=1.2) if ms_up else {"ok": False}
        th_data = threats.get("data")
        markers = th_data if isinstance(th_data, list) else (th_data.get("threats") or th_data.get("items") or [] if isinstance(th_data, dict) else [])
        base["aithernet"] = {
            "frontend_3100": fe_up,
            "frontend_url": "http://127.0.0.1:3100/",
            "microsec_8240": ms_up,
            "threats": markers[:30] if isinstance(markers, list) else [],
            "mesh_peers": _collect_mesh_peers(),
            "universe_url": "https://arc.aitherium.com/",
            "osint_cloud_url": "https://aithernet.aitherium.com/",
            "compat_cloud_url": "https://shadowbroker.aitherium.com/",
            "stack": control_aithernet_stack("status"),
        }
        return 200, base

    return 200, base


def dispatch_app_post(app_id: str, subpath: str, payload: Dict[str, Any], *, home: Optional[Path] = None) -> Tuple[int, Dict[str, Any]]:
    sub = subpath.strip("/")
    if sub == "api/chat":
        return agent_chat_send(app_id, payload, home=home)

    if app_id == "atlas" and sub == "api/spawn":
        agent = _safe_slug(str(payload.get("agent") or "atlas"), "atlas")
        awdesk_bin = shutil.which("awdesk") or str(_home_dir(home) / ".local" / "bin" / "awdesk")
        if Path(awdesk_bin).exists():
            subprocess.Popen([awdesk_bin, "terminal", "--agent", agent], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return 200, {"ok": True, "spawned": agent}
        return 503, {"ok": False, "error": "awdesk binary not found"}

    if app_id in ("iris", "eusyra-studio", "saga") and sub == "api/generate":
        if _studio_native is None:
            return 503, {"ok": False, "error": "awnix_studio_native unavailable"}
        return _studio_native.studio_generate(payload)

    if app_id in ("iris", "eusyra-studio") and sub == "api/animate":
        if _studio_native is None:
            return 503, {"ok": False, "error": "awnix_studio_native unavailable"}
        return _studio_native.studio_animate(payload)

    if app_id in ("iris", "eusyra-studio", "saga") and sub == "api/voice":
        if _studio_native is None:
            return 503, {"ok": False, "error": "awnix_studio_native unavailable"}
        return _studio_native.studio_voice(payload)

    if app_id in ("iris", "eusyra-studio", "saga") and sub == "api/darkmatter":
        if _studio_native is None:
            return 503, {"ok": False, "error": "awnix_studio_native unavailable"}
        return _studio_native.studio_darkmatter_say(payload)

    if app_id == "eusyra-studio" and sub == "api/service":
        res = start_eusyra_service(str(payload.get("service") or ""), home=home)
        return (200 if res.get("ok") else 502), res

    if app_id == "saga" and sub == "api/projects":
        pdir = _app_store_dir("saga/projects", home=home)
        title = str(payload.get("title") or "Untitled World").strip()
        pid = _safe_slug(str(payload.get("id") or title), "world")
        doc = {
            "id": pid,
            "title": title,
            "genre": str(payload.get("genre") or "Interactive World"),
            "premise": str(payload.get("premise") or ""),
            "world_atlas": payload.get("world_atlas") if isinstance(payload.get("world_atlas"), list) else [],
            "codex": payload.get("codex") if isinstance(payload.get("codex"), list) else [],
            "characters": payload.get("characters") if isinstance(payload.get("characters"), list) else [],
            "chapters": payload.get("chapters") if isinstance(payload.get("chapters"), list) else [],
            "updated_at": int(time.time()),
        }
        _write_json_atomic(pdir / f"{pid}.json", doc)
        return 200, {"ok": True, "project": doc}

    if app_id == "demi" and sub == "api/repo-inspect":
        repo_path = Path(str(payload.get("path") or "")).expanduser()
        h = _home_dir(home).resolve()
        try:
            resolved = repo_path.resolve()
            resolved.relative_to(h)
        except Exception:
            return 403, {"ok": False, "error": "repo path must be inside home directory"}
        if not (resolved / ".git").exists():
            return 404, {"ok": False, "error": "not a git repository"}
        st = subprocess.run(["git", "-C", str(resolved), "status", "-sb"], capture_output=True, text=True, timeout=3.0, check=False)
        diff = subprocess.run(["git", "-C", str(resolved), "diff", "--stat"], capture_output=True, text=True, timeout=3.0, check=False)
        log = subprocess.run(["git", "-C", str(resolved), "log", "-n", "8", "--oneline"], capture_output=True, text=True, timeout=3.0, check=False)
        wt = subprocess.run(["git", "-C", str(resolved), "worktree", "list"], capture_output=True, text=True, timeout=3.0, check=False)
        return 200, {
            "ok": True,
            "path": str(resolved),
            "status": st.stdout.strip(),
            "diff_stat": diff.stdout.strip() or "(clean working tree)",
            "log": log.stdout.strip(),
            "worktrees": wt.stdout.strip(),
        }

    if app_id == "demi" and sub == "api/spawn":
        agent = _safe_slug(str(payload.get("agent") or "demiurge"), "demiurge")
        awdesk_bin = shutil.which("awdesk") or str(_home_dir(home) / ".local" / "bin" / "awdesk")
        if Path(awdesk_bin).exists():
            subprocess.Popen([awdesk_bin, "terminal", "--agent", agent], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return 200, {"ok": True, "spawned": agent}
        return 503, {"ok": False, "error": "awdesk binary not found"}

    if app_id == "vera" and sub == "api/articles":
        adir = _app_store_dir("vera/articles", home=home)
        title = str(payload.get("title") or "Untitled Draft").strip()
        aid = _safe_slug(str(payload.get("id") or title), "article")
        doc = {
            "id": aid,
            "title": title,
            "kind": str(payload.get("kind") or "technical-article"),
            "status": str(payload.get("status") or "draft"),
            "tags": payload.get("tags") if isinstance(payload.get("tags"), list) else [],
            "body": str(payload.get("body") or ""),
            "updated_at": int(time.time()),
        }
        _write_json_atomic(adir / f"{aid}.json", doc)
        return 200, {"ok": True, "article": doc}

    if app_id == "vera" and sub == "api/export":
        title = str(payload.get("title") or "draft").strip()
        body = str(payload.get("body") or "")
        slug = _safe_slug(str(payload.get("id") or title), "draft")
        out_dir = _home_dir(home) / "Briefings"
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{slug}.md"
        out_path.write_text(body, encoding="utf-8")
        return 200, {"ok": True, "path": str(out_path), "bytes": len(body.encode("utf-8"))}

    if app_id == "hera" and sub == "api/broadcasts":
        bdir = _app_store_dir("hera/broadcasts", home=home)
        title = str(payload.get("title") or "Broadcast Update").strip()
        bid = _safe_slug(str(payload.get("id") or title), "broadcast")
        channels = payload.get("channels") if isinstance(payload.get("channels"), list) else ["discord", "wesyn"]
        doc = {
            "id": bid,
            "title": title,
            "channels": [str(c) for c in channels],
            "body": str(payload.get("body") or ""),
            "status": str(payload.get("status") or "draft"),
            "updated_at": int(time.time()),
        }
        if payload.get("gate_decision"):
            card = _create_decision_card(
                f"Hera Broadcast: {title}",
                f"Channels: {', '.join(doc['channels'])}\n\n{doc['body']}",
                source="hera-wire",
                home=home,
            )
            doc["status"] = "awaiting-decision"
            doc["decision_id"] = card["id"]
        _write_json_atomic(bdir / f"{bid}.json", doc)
        return 200, {"ok": True, "broadcast": doc}

    if app_id == "darkmatter-engine" and sub == "api/control":
        act = str(payload.get("action") or "start").strip().lower()
        if act == "start":
            res = start_darkmatter_engine(port=int(payload.get("port") or 8480), home=home)
            return (200 if res.get("ok") else 502), res
        return 400, {"ok": False, "error": f"unsupported action: {act}"}

    if app_id == "dark-matters" and sub == "api/control":
        act = str(payload.get("action") or "start").strip().lower()
        if act == "start":
            res = start_dark_matters_game(port=int(payload.get("port") or 8799), home=home)
            return (200 if res.get("ok") else 502), res
        return 400, {"ok": False, "error": f"unsupported action: {act}"}

    if app_id == "aithernet" and sub == "api/control":
        res = control_aithernet_stack(str(payload.get("action") or "status"))
        return (200 if res.get("ok") else 502), res

    return 404, {"ok": False, "error": f"Unknown endpoint /{app_id}/{sub}"}


def serve_gallery_file(raw_path: str, *, home: Optional[Path] = None) -> Tuple[int, bytes, str]:
    h = _home_dir(home).resolve()
    allowed_roots = [
        (h / "Aither-Media").resolve(),
        (h / ".aither" / "iris-gallery").resolve(),
        (h / "Screenshots").resolve(),
        (h / "Pictures").resolve(),
    ]
    try:
        target = Path(raw_path).expanduser().resolve()
    except Exception:
        return 400, b"invalid path", "text/plain; charset=utf-8"
    if not target.is_file():
        return 404, b"not found", "text/plain; charset=utf-8"
    ok_root = False
    for r in allowed_roots:
        try:
            target.relative_to(r)
            ok_root = True
            break
        except ValueError:
            continue
    if not ok_root:
        return 403, b"forbidden", "text/plain; charset=utf-8"
    ct = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    return 200, target.read_bytes(), ct


def dispatch_http_get(path: str, query: str = "", *, home: Optional[Path] = None) -> Optional[Tuple[int, bytes, str]]:
    """Route `/apps/<app_id>` and `/apps/<app_id>/api/*` for awnix-mission-control-server."""
    if path == "/api/apps/catalog":
        raw = json.dumps({"ok": True, "apps": list(FLAGSHIP_APPS.values())}).encode("utf-8")
        return 200, raw, "application/json; charset=utf-8"

    if not path.startswith("/apps/"):
        return None

    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        return None
    app_id = parts[1]
    if app_id not in FLAGSHIP_APPS:
        return None
    sub = "/".join(parts[2:])

    if not sub:
        import awnix_agent_apps_ui as _ui  # type: ignore

        html = _ui.render_flagship_app_html(app_id, FLAGSHIP_APPS[app_id])
        return 200, html.encode("utf-8"), "text/html; charset=utf-8"

    if sub == "api/state":
        code, payload = get_app_state(app_id, home=home)
        return code, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8"

    if sub == "api/media":
        qs = urllib.parse.parse_qs(query)
        raw_p = (qs.get("path") or [""])[0]
        return serve_gallery_file(raw_p, home=home)

    return 404, json.dumps({"ok": False, "error": f"Unknown GET /apps/{app_id}/{sub}"}).encode("utf-8"), "application/json; charset=utf-8"


def dispatch_http_post(path: str, payload: Dict[str, Any], *, home: Optional[Path] = None) -> Optional[Tuple[int, Dict[str, Any]]]:
    if not path.startswith("/apps/"):
        return None
    parts = [p for p in path.split("/") if p]
    if len(parts) < 3:
        return None
    app_id = parts[1]
    if app_id not in FLAGSHIP_APPS:
        return None
    sub = "/".join(parts[2:])
    return dispatch_app_post(app_id, sub, payload, home=home)
