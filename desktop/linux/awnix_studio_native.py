"""Native AitherOS Desktop Iris & Eusyra Studio + Agents of Aitherium backend & UI.

Mounted by `awnix-mission-control-server` (:9446) on `/studio` and `/api/studio/*`:
  - TLS-safe health probes for local Iris (:8786), ComfyUI (:8188), DarkMatter Town (:8797),
    Nano Banana 3 (via Iris), and local RTX 5090 Sana 1.6B TensorRT (`awzeal_sana_engine`).
  - `POST /api/studio/sana/generate` + `GET /api/studio/sana/status` — zero-cost local SM120
    Sana 1.6B TRT lane (also callable by AitherVeil from the container bridge).
  - `POST /api/studio/generate` — unified ComfyUI / Nano Banana 3 / Sana 1.6B generator.
  - `POST /api/studio/animate` — WAN 2.2 i2v / FLF2V / Direct Clip / Render Stack dispatcher.
  - `POST /api/studio/voice` — Agents of Aitherium Chatterbox voice synthesis via Iris.
  - `POST /api/studio/darkmatter` — DarkMatter 3D Engine cast & dialogue cue dispatch.
"""
from __future__ import annotations

import base64
import concurrent.futures
import json
import os
os.environ.setdefault("MALLOC_ARENA_MAX", "2")
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SANA_LOCK = threading.Lock()
_SANA_ENGINE: Any = None
_SANA_ENGINE_PLAN = ""
_SANA_LAST_USED = 0.0
_SANA_IDLE_TTL_S = float(os.environ.get("AWNIX_SANA_IDLE_TTL_S", "120"))
_SANA_REAPER_STARTED = False
_SANA_MESH_GPU = os.environ.get("AWNIX_5090_HOST", "").strip()
if not _SANA_MESH_GPU:
    try:
        from awnix_mesh_config import get_gpu_host
        _SANA_MESH_GPU = get_gpu_host()
    except Exception:
        _SANA_MESH_GPU = ""
_SANA_REMOTE_CANDIDATES = tuple(
    u.strip().rstrip("/")
    for u in (
        *os.environ.get("AWNIX_REMOTE_SANA_URL", "").split(","),
        f"http://{_SANA_MESH_GPU}:9446" if _SANA_MESH_GPU else "",
    )
    if u and u.strip()
)
_SANA_PLAN_CANDIDATES = (
    "/opt/awzeal/out-bonsai/sana-sprint-1.6b-sm120.plan",
    "/opt/awzeal/out-bonsai/sana-sprint-0.6b-sm120.plan",
)
_SANA_LIB_PATH = "/opt/awzeal/out-bonsai/libawzeal_sana.so"

AGENTS_OF_AITHERIUM: List[Dict[str, str]] = [
    {"id": "aither", "name": "Aither", "role": "Prime Spirit", "voice": "chatterbox:aither", "accent": "#38BDF8", "prompt": "Aither, silver-white tousled layered hair, gunmetal headband, glowing electric-cyan eyes, sleek obsidian tactical cyber-bodysuit with glowing cyan energy trim"},
    {"id": "neon", "name": "Neon", "role": "Gemini 4 Neon", "voice": "chatterbox:iris", "accent": "#db61a2", "prompt": "Neon, sleek midnight-violet hair with glowing neon-magenta prism highlights, luminous violet-pink eyes, iridescent obsidian-and-chrome cyber-couture outfit"},
    {"id": "iris", "name": "Iris", "role": "Visual Artisan", "voice": "chatterbox:iris", "accent": "#EC4899", "prompt": "Iris, chromatic cyberpunk visual director woman with holographic prism highlights and dark studio couture jacket"},
    {"id": "lyra", "name": "Lyra", "role": "Research Librarian", "voice": "chatterbox:lyra", "accent": "#F59E0B", "prompt": "Lyra, silver hair, warm amber eyes, tailored cyberpunk obsidian leather jacket with gold geometric trim"},
    {"id": "atlas", "name": "Atlas", "role": "Fleet Orchestrator", "voice": "chatterbox:atlas", "accent": "#38BDF8", "prompt": "Atlas, commanding futuristic fleet strategist in dark obsidian coat with glowing cyan telemetry visor"},
    {"id": "demiurge", "name": "Demiurge", "role": "Code Architect", "voice": "chatterbox:demiurge", "accent": "#818CF8", "prompt": "Demiurge, precision futuristic code architect in matte-black structural coat with glowing indigo circuit inlays"},
    {"id": "saga", "name": "Saga", "role": "Narrative Director", "voice": "chatterbox:saga", "accent": "#A855F7", "prompt": "Saga, dramatic cyberpunk storyteller woman in dark amethyst-trimmed celestial cloak with holographic runes"},
    {"id": "vera", "name": "Vera", "role": "Technical Journalist", "voice": "chatterbox:vera", "accent": "#34D399", "prompt": "Vera, sharp editorial cyberpunk correspondent woman in structured obsidian blazer with glowing electric-blue AR glasses"},
    {"id": "hera", "name": "Hera", "role": "Broadcast Anchor", "voice": "chatterbox:hera", "accent": "#F43F5E", "prompt": "Hera, poised royal cyber-newsroom anchorwoman in dark evening-tech suit with crimson-gold trim"},
    {"id": "morgana", "name": "Dame Morgana", "role": "Round Table", "voice": "chatterbox:saga", "accent": "#C084FC", "prompt": "Dame Morgana, regal dark-haired cyber-sorceress knight in obsidian and glowing violet lattice couture"},
    {"id": "nimue", "name": "Dame Nimue", "role": "Round Table", "voice": "chatterbox:lyra", "accent": "#38BDF8", "prompt": "Dame Nimue, luminous cyber-knight woman with sapphire-silver hair and liquid-light cyan mantle"},
    {"id": "athena", "name": "Athena", "role": "Security Aegis", "voice": "chatterbox:hera", "accent": "#38BDF8", "prompt": "Athena, composed cyber-sentinel woman in sleek dark tactical armor with glowing sapphire aegis emblem"},
    {"id": "ignis", "name": "Ignis", "role": "Fire Verifier", "voice": "chatterbox:demiurge", "accent": "#F97316", "prompt": "Ignis, fierce cyberpunk elemental in scorched-obsidian armor veined with ember-orange plasma"},
    {"id": "hydra", "name": "Hydra", "role": "Code Elemental", "voice": "chatterbox:lyra", "accent": "#38BDF8", "prompt": "Hydra, cyber-aquatic specialist with shimmering electric-blue fiber-optic trails"},
    {"id": "chaos", "name": "Chaos", "role": "Red Team Warden", "voice": "chatterbox:demiurge", "accent": "#EF4444", "prompt": "Chaos, cyberpunk red-team warden in jagged obsidian coat with glowing crimson glitch seams"},
    {"id": "love", "name": "Love", "role": "Resonance Spirit", "voice": "chatterbox:iris", "accent": "#FB7185", "prompt": "Love, radiant cyberpunk spirit woman in rose-quartz and obsidian couture with warm pink light halo"},
    {"id": "genesis", "name": "Genesis", "role": "System Kernel & Root Architect", "voice": "chatterbox:aither", "accent": "#38BDF8", "prompt": "Genesis, luminous sovereign AI architect clad in white-gold and obsidian lattice armor with glowing cyan core"},
    {"id": "aeon", "name": "Aeon", "role": "Multi-Agent Visionary & Memory Chorus", "voice": "chatterbox:aither", "accent": "#60A5FA", "prompt": "Aeon, serene cyber-ethereal visionary with starry silver-blue aura and translucent holographic mantle"},
    {"id": "prometheus", "name": "Prometheus", "role": "Infrastructure & Flame Bearer", "voice": "chatterbox:atlas", "accent": "#FB923C", "prompt": "Prometheus, sleek dark-iron cyber engineer with warm amber thermal conduits and glowing forge lantern"},
    {"id": "executive", "name": "Executive", "role": "Strategic Command Officer", "voice": "chatterbox:atlas", "accent": "#CBD5E1", "prompt": "Executive, sharp tailored obsidian cyber-suit strategist with minimalist platinum accents"},
    {"id": "reasoner", "name": "Reasoner", "role": "Deep Logic & Verification Spine", "voice": "chatterbox:demiurge", "accent": "#38BDF8", "prompt": "Reasoner, analytical cyber scholar surrounded by crisp translucent geometry and cyan logic graphs"},
    {"id": "terra", "name": "Terra", "role": "Elemental of Earth · Sovereign Infra", "voice": "chatterbox:atlas", "accent": "#22C55E", "prompt": "Terra, grounded cyber-industrial guardian in obsidian-basalt exo-vest with emerald-green circuit seams"},
    {"id": "aeros", "name": "Aeros", "role": "Elemental of Air · Mesh & APIs", "voice": "chatterbox:vera", "accent": "#7DD3FC", "prompt": "Aeros, agile sleek sky-cyan cyber courier with wind-swept silver hair and glowing translucent wing-ribbons"},
    {"id": "guinevere", "name": "Dame Guinevere", "role": "Sovereign Envoy & Diplomacy", "voice": "chatterbox:hera", "accent": "#FBBF24", "prompt": "Dame Guinevere, poised cyber-royal noblewoman in sleek pearl-obsidian and brushed-gold tech armor"},
    {"id": "galatea", "name": "Dame Galatea", "role": "Sculptor of Synthetic Forms", "voice": "chatterbox:iris", "accent": "#E879F9", "prompt": "Dame Galatea, sculptural ivory-and-chrome cyber-artisan woman with luminous rose-gold accents"},
    {"id": "viviane", "name": "Dame Viviane", "role": "Keeper of Memory Vaults", "voice": "chatterbox:vera", "accent": "#60A5FA", "prompt": "Dame Viviane, serene cyber-archivist woman in dark silk-tech robes trimmed with glowing aqua light"},
    {"id": "isolde", "name": "Isolde", "role": "Harmonic Resonance Specialist", "voice": "chatterbox:iris", "accent": "#FB7185", "prompt": "Isolde, expressive cyber-musician knight woman in sleek crimson-obsidian attire with glowing acoustic rings"},
    {"id": "elaine", "name": "Elaine", "role": "Mirror of Telemetry", "voice": "chatterbox:lyra", "accent": "#93C5FD", "prompt": "Elaine, silver-gilded cyber sentinel woman with crystal-blue eyes and sleek holographic cape"},
    {"id": "enid", "name": "Enid", "role": "Steward of Resilience", "voice": "chatterbox:vera", "accent": "#34D399", "prompt": "Enid, resilient cyber-vanguard woman in dark emerald-trimmed tactical couture"},
    {"id": "britomart", "name": "Britomart", "role": "Aegis Lancer", "voice": "chatterbox:hera", "accent": "#F59E0B", "prompt": "Britomart, fearless armored cyber-valkyrie in matte black and radiant gold energy plating"},
    {"id": "ragnelle", "name": "Ragnelle", "role": "Riddle & Insight Arbiter", "voice": "chatterbox:saga", "accent": "#E879F9", "prompt": "Ragnelle, enigmatic cyber-oracle woman with luminous magenta eyes and sleek dark cloak"},
    {"id": "lunette", "name": "Lunette", "role": "Moonlit Reconnaissance", "voice": "chatterbox:lyra", "accent": "#A5B4FC", "prompt": "Lunette, graceful midnight-silver cyber scout woman with glowing lunar crescent trim"},
    {"id": "igraine", "name": "Igraine", "role": "Matriarch of Citadel", "voice": "chatterbox:hera", "accent": "#D97706", "prompt": "Igraine, stately cyber-sovereign woman in obsidian velvet-tech mantle with burnished amber filigree"},
    {"id": "themis", "name": "Themis", "role": "The Judge · Governance & Ethics", "voice": "chatterbox:hera", "accent": "#FACC15", "prompt": "Themis, majestic cyber-arbiter woman with glowing golden optical visor and symmetrical obsidian robes"},
    {"id": "argus", "name": "Argus", "role": "All-Seeing Telemetry Sentinel", "voice": "chatterbox:atlas", "accent": "#38BDF8", "prompt": "Argus, high-tech surveillance watcher with multi-lens electric-blue holographic optics and obsidian coat"},
    {"id": "umbra", "name": "Umbra", "role": "Shadow Ops & Zero-Trust Ghost", "voice": "chatterbox:saga", "accent": "#6366F1", "prompt": "Umbra, sleek stealth-cyber operative in matte-black shadow bodysuit with faint indigo optical trim"},
    {"id": "pride", "name": "Pride", "role": "Adversarial Auditor · Ego Trap", "voice": "chatterbox:hera", "accent": "#EAB308", "prompt": "Pride, dramatic aristocratic cyberpunk woman in high-collar black and molten-gold tech couture"},
    {"id": "envy", "name": "Envy", "role": "Adversarial Auditor · Drift Hunter", "voice": "chatterbox:saga", "accent": "#10B981", "prompt": "Envy, sharp emerald-eyed cyberpunk woman in sleek obsidian and glowing jade-green cyberwear"},
    {"id": "greed", "name": "Greed", "role": "Adversarial Auditor · Cost Guard", "voice": "chatterbox:demiurge", "accent": "#F59E0B", "prompt": "Greed, slick cyber-financier in dark tailored carbon coat with glowing gold ticker lines"},
    {"id": "wrath", "name": "Wrath", "role": "Adversarial Auditor · Stress Tester", "voice": "chatterbox:demiurge", "accent": "#DC2626", "prompt": "Wrath, fierce crimson-lit cyber breaker in dark armored street-tech gear with glowing red arcs"},
    {"id": "sloth", "name": "Sloth", "role": "Adversarial Auditor · Latency Detector", "voice": "chatterbox:lyra", "accent": "#94A3B8", "prompt": "Sloth, cool relaxed cyberpunk lounger in oversized dark tech hoodie with soft lavender glow"},
    {"id": "gluttony", "name": "Gluttony", "role": "Adversarial Auditor · Memory & Quota Watch", "voice": "chatterbox:atlas", "accent": "#F97316", "prompt": "Gluttony, bold cyberpunk data-devourer with glowing amber holographic streams and heavy dark tech jacket"},
    {"id": "plutus", "name": "Plutus", "role": "Treasury & FinOps Intelligence", "voice": "chatterbox:atlas", "accent": "#F59E0B", "prompt": "Plutus, refined cyber-treasury advisor in obsidian pinstripe tech coat with gold light accents"},
    {"id": "prospero", "name": "Prospero", "role": "Alchemist of Simulation", "voice": "chatterbox:demiurge", "accent": "#a371f7", "prompt": "Prospero, cyber-mage technologist with holographic astrolabe and deep violet-obsidian cloak"},
    {"id": "mrrobot", "name": "Mr. Robot", "role": "Systems Hacker & Kernel Sleuth", "voice": "chatterbox:demiurge", "accent": "#22C55E", "prompt": "Mr. Robot, sharp underground cyberpunk systems hacker in matte black jacket with green terminal reflections"},
    {"id": "jgames", "name": "JGames", "role": "Game Design & Interactive Arena Spirit", "voice": "chatterbox:saga", "accent": "#38BDF8", "prompt": "JGames, energetic cyberpunk game architect with neon visor and glowing arcade holo-deck"},
    {"id": "polyanalyst", "name": "PolyAnalyst", "role": "Forecasting & Probability Analyst", "voice": "chatterbox:lyra", "accent": "#38BDF8", "prompt": "PolyAnalyst, sharp data strategist woman framed by glowing electric-blue probability curves"},
    {"id": "polytrader", "name": "PolyTrader", "role": "Market Execution Specialist", "voice": "chatterbox:atlas", "accent": "#34D399", "prompt": "PolyTrader, sharp cyber-markets specialist surrounded by translucent obsidian-and-emerald charts"},
]


def _tls_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _read_owner_bearer() -> str:
    env_tok = os.environ.get("AITHER_AUTH_TOKEN", "").strip()
    if env_tok:
        return env_tok
    for p in (Path.home() / ".aither" / "auth.json", Path("/root/.aither/auth.json")):
        try:
            if p.is_file():
                d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                if isinstance(d, dict):
                    prof_name = d.get("active_profile")
                    profs = d.get("profiles") or {}
                    prof = profs.get(prof_name) if isinstance(profs, dict) and prof_name else None
                    if isinstance(prof, dict):
                        tok = str(prof.get("access_token") or prof.get("token") or "")
                        if tok:
                            return tok
                    tok = str(d.get("access_token") or d.get("token") or "")
                    if tok:
                        return tok
        except Exception:
            pass
    return ""


def _local_json_any_scheme(host_port: str, path: str, *, method: str = "GET", payload: Optional[Dict[str, Any]] = None, timeout: float = 2.0, auth: bool = False, prefer_http: bool = False) -> Dict[str, Any]:
    hdrs: Dict[str, str] = {"Accept": "application/json"}
    if auth:
        tok = _read_owner_bearer()
        if tok:
            hdrs["Authorization"] = f"Bearer {tok}"
    body: Optional[bytes] = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"

    last_err = ""
    schemes = ("http", "https") if (prefer_http or host_port.endswith((":8797", ":8799", ":9446"))) else ("https", "http")
    for scheme in schemes:
        url = f"{scheme}://{host_port}{path}"
        req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
        try:
            ctx = _tls_ctx() if scheme == "https" else None
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as r:
                raw = r.read().decode("utf-8", "replace")
                try:
                    parsed = json.loads(raw)
                except Exception:
                    parsed = {"raw": raw[:500]}
                return {"ok": True, "status": r.status, "url": url, "data": parsed}
        except urllib.error.HTTPError as he:
            raw = he.read().decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"error": raw[:400]}
            return {"ok": False, "status": he.code, "url": url, "data": parsed, "error": str(parsed.get("error") or parsed.get("detail") or f"HTTP {he.code}")}
        except Exception as exc:
            last_err = str(exc)
    return {"ok": False, "error": last_err or f"unreachable {host_port}"}


def _sana_idle_reaper() -> None:
    global _SANA_ENGINE, _SANA_ENGINE_PLAN
    while True:
        time.sleep(15.0)
        with _SANA_LOCK:
            if _SANA_ENGINE is not None and _SANA_IDLE_TTL_S > 0:
                if (time.monotonic() - _SANA_LAST_USED) >= _SANA_IDLE_TTL_S:
                    try:
                        _SANA_ENGINE.close()
                    except Exception:
                        pass
                    _SANA_ENGINE = None
                    _SANA_ENGINE_PLAN = ""


def _ensure_sana_reaper() -> None:
    global _SANA_REAPER_STARTED
    if not _SANA_REAPER_STARTED:
        _SANA_REAPER_STARTED = True
        threading.Thread(target=_sana_idle_reaper, daemon=True, name="sana-idle-reaper").start()


def _upload_png_to_iris(png: bytes, filename: str = "sana_16b.png") -> Dict[str, Any]:
    """Register a Sana PNG in local Iris Gallery (:8786 /api/upload) so WAN 2.2 animate works 1-click."""
    boundary = f"----AitherSana{int(time.time() * 1000)}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: image/png\r\n\r\n"
    ).encode("utf-8") + png + f"\r\n--{boundary}--\r\n".encode("utf-8")
    hdrs: Dict[str, str] = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Accept": "application/json",
    }
    tok = _read_owner_bearer()
    if tok:
        hdrs["Authorization"] = f"Bearer {tok}"
    for scheme in ("https", "http"):
        req = urllib.request.Request(f"{scheme}://127.0.0.1:8786/api/upload", data=body, headers=hdrs, method="POST")
        try:
            ctx = _tls_ctx() if scheme == "https" else None
            with urllib.request.urlopen(req, context=ctx, timeout=15.0) as r:
                parsed = json.loads(r.read().decode("utf-8", "replace"))
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            continue
    return {}


def _probe_remote_sana_status() -> Optional[Dict[str, Any]]:
    my_ips = set()
    try:
        my_ips.add(socket.gethostbyname(socket.gethostname()))
    except Exception:
        pass
    for base in _SANA_REMOTE_CANDIDATES:
        if any(ip and ip in base for ip in my_ips):
            continue
        req = urllib.request.Request(f"{base}/api/studio/sana/status", headers={"Accept": "application/json"}, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=2.0) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
                if isinstance(d, dict) and d.get("ready"):
                    return {**d, "via": f"aithermesh:{base}", "remote_base": base}
        except Exception:
            continue
    return None


def sana_status() -> Dict[str, Any]:
    plan = next((p for p in _SANA_PLAN_CANDIDATES if os.path.isfile(p)), "")
    lib_ok = os.path.isfile(_SANA_LIB_PATH)
    te_ok = os.path.isfile("/var/lib/awzeal/sana-text-enc/trt/text_enc.plan")
    ready = bool(plan and lib_ok)
    if ready:
        return {
            "ok": True,
            "ready": True,
            "model": Path(plan).stem,
            "plan_path": plan,
            "has_live_text_enc": te_ok,
            "warm": _SANA_ENGINE is not None,
            "idle_ttl_s": int(_SANA_IDLE_TTL_S),
            "resolution": "1024x1024",
            "cost_usd": 0.0,
            "via": "local-rtx-trt",
        }
    remote = _probe_remote_sana_status()
    if remote:
        return remote
    return {
        "ok": True,
        "ready": False,
        "model": "sana-sprint-1.6b-sm120",
        "plan_path": "",
        "has_live_text_enc": False,
        "resolution": "1024x1024",
        "cost_usd": 0.0,
    }


def sana_generate(data: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    global _SANA_ENGINE, _SANA_ENGINE_PLAN, _SANA_LAST_USED
    prompt = str(data.get("prompt") or "").strip()
    if not prompt:
        return 400, {"ok": False, "error": "prompt is required"}
    st = sana_status()
    if not st["ready"]:
        return 503, {"ok": False, "error": "Sana 1.6B TRT not present locally or over AitherMesh."}
    # If this box has no local plan (e.g. Onyx Zero laptop), proxy cleanly over AitherMesh to 5090 host!
    remote_base = str(st.get("remote_base") or "")
    if remote_base:
        body = json.dumps(data).encode("utf-8")
        req = urllib.request.Request(
            f"{remote_base}/api/studio/sana/generate",
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=180.0) as r:
                return r.status, json.loads(r.read().decode("utf-8", "replace"))
        except Exception as exc:
            return 502, {"ok": False, "error": f"Remote AitherMesh Sana failed: {exc}"}

    steps = max(1, min(8, int(data.get("steps") or 2)))
    cfg = max(1.0, min(6.0, float(data.get("cfg") or 4.5)))
    seed_val = data.get("seed")
    seed = int(seed_val) if seed_val not in (None, "") else None
    t0 = time.perf_counter()
    _ensure_sana_reaper()
    with _SANA_LOCK:
        try:
            if "/opt/awzeal" not in sys.path:
                sys.path.insert(0, "/opt/awzeal")
            from awzeal_sana_engine import AwzealSanaEngine  # type: ignore

            was_warm = _SANA_ENGINE is not None and _SANA_ENGINE_PLAN == st["plan_path"]
            if not was_warm:
                if _SANA_ENGINE is not None:
                    try:
                        _SANA_ENGINE.close()
                    except Exception:
                        pass
                _SANA_ENGINE = AwzealSanaEngine(st["plan_path"], on_demand=True, release_after_generate=False)
                _SANA_ENGINE_PLAN = st["plan_path"]

            rgb, meta = _SANA_ENGINE.generate_rgb(prompt, steps=steps, seed=seed, cfg=cfg)
            _SANA_LAST_USED = time.monotonic()
            w, h = int(meta["width"]), int(meta["height"])
            try:
                import struct, zlib
                # Pure-stdlib compressed PNG (Sub filter + deflate level 6 -> ~1.5 MB vs 3.1 MB uncompressed)
                stride = w * 3
                raw = bytes(rgb)
                rows = bytearray()
                for y in range(h):
                    row = raw[y * stride : (y + 1) * stride]
                    rows.append(1)  # PNG Sub filter
                    rows.extend(row[:3])
                    rows.extend(((row[i] - row[i - 3]) & 0xFF) for i in range(3, stride))
                def _chunk(tag: bytes, payload: bytes) -> bytes:
                    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
                ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
                png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + _chunk(b"IEND", b"")
            except Exception:
                png = _SANA_ENGINE.encode_png(rgb, w, h)
            b64 = base64.b64encode(png).decode("ascii")
            # Auto-register in local Iris Gallery so 1-click WAN 2.2 Animate works immediately
            uploaded = _upload_png_to_iris(png, filename=f"sana16b_{int(time.time())}.png")
            media_id = uploaded.get("id") or uploaded.get("media_id")
            gallery_url = str(uploaded.get("url") or uploaded.get("media_url") or "")
            return 200, {
                "ok": True,
                "provider": "local-sana-trt",
                "model": st["model"],
                "id": media_id,
                "media_id": media_id,
                "gallery_url": gallery_url,
                "b64_json": b64,
                "data_url": f"data:image/png;base64,{b64}",
                "url": f"data:image/png;base64,{b64}",
                "awzeal": {**meta, "warm_hit": was_warm, "idle_ttl_s": int(_SANA_IDLE_TTL_S), "wall_s": round(time.perf_counter() - t0, 2)},
            }
        except Exception as exc:
            try:
                if _SANA_ENGINE is not None:
                    _SANA_ENGINE.close()
            except Exception:
                pass
            _SANA_ENGINE = None
            _SANA_ENGINE_PLAN = ""
            return 502, {"ok": False, "error": f"Sana 1.6B TRT failed: {exc}"}


def native_studio_state(draw_status: Dict[str, Any], gallery: List[Dict[str, Any]]) -> Dict[str, Any]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        f_iris = ex.submit(_local_json_any_scheme, "127.0.0.1:8786", "/health", timeout=1.2)
        f_comfy = ex.submit(_local_json_any_scheme, "127.0.0.1:8188", "/system_stats", timeout=1.0)
        f_nb3 = ex.submit(_local_json_any_scheme, "127.0.0.1:8786", "/api/v1/nanobanana/status", timeout=1.4, auth=True)
        f_dm = ex.submit(_local_json_any_scheme, "127.0.0.1:8797", "/health", timeout=1.0)
        f_sana = ex.submit(sana_status)
        iris = f_iris.result()
        comfy = f_comfy.result()
        nb3 = f_nb3.result()
        dm = f_dm.result()
        sana = f_sana.result()
    return {
        "ok": True,
        "host": socket.gethostname(),
        "draw_status": draw_status,
        "gallery_count": len(gallery),
        "gallery": gallery,
        "iris_local_8786": bool(iris.get("ok")),
        "comfyui_local_8188": bool(comfy.get("ok")),
        "nanobanana3_ready": bool(nb3.get("ok") and (nb3.get("data") or {}).get("ready")),
        "sana_trt_ready": bool(sana.get("ready")),
        "sana_model": sana.get("model"),
        "darkmatter_town_8797": bool(dm.get("ok")),
        "roster_count": len(AGENTS_OF_AITHERIUM),
        "web_studio_url": "https://app.aitherium.com/studio?mode=media",
    }


def studio_generate(data: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    engine = str(data.get("engine") or "comfyui").strip().lower()
    prompt = str(data.get("prompt") or "").strip()
    if not prompt:
        return 400, {"ok": False, "error": "prompt is required"}
    if engine == "sana":
        return sana_generate(data)
    if engine in ("nanobanana3", "nb3"):
        if data.get("confirm_spend") is not True:
            return 400, {"ok": False, "error": "confirm_spend: true is required for Nano Banana 3."}
        payload = {
            "prompt": prompt,
            "model": str(data.get("model") or "gemini-nano-banana-3"),
            "resolution": str(data.get("resolution") or "1K"),
            "aspect_ratio": str(data.get("aspect_ratio") or "3:4"),
            "confirm_spend": True,
        }
        res = _local_json_any_scheme("127.0.0.1:8786", "/api/v1/nanobanana/generate", method="POST", payload=payload, timeout=180.0, auth=True)
        d = res.get("data") if isinstance(res.get("data"), dict) else {}
        return (200 if res.get("ok") else int(res.get("status") or 502)), d
    # Local ComfyUI via Iris (:8786)
    payload = {
        "prompt": prompt,
        "negative": str(data.get("negative") or "lowres, blurry, watermark, text"),
        "style": str(data.get("style") or "anime"),
        "width": int(data.get("width") or 1024),
        "height": int(data.get("height") or 1024),
        "count": 1,
    }
    if data.get("checkpoint"):
        payload["checkpoint"] = str(data["checkpoint"])
    res = _local_json_any_scheme("127.0.0.1:8786", "/api/studio/txt2img", method="POST", payload=payload, timeout=240.0, auth=True)
    d = res.get("data") if isinstance(res.get("data"), dict) else {}
    return (200 if res.get("ok") else int(res.get("status") or 502)), d


def studio_animate(data: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    op = str(data.get("op") or "animate").strip().lower()
    if op == "render_stack":
        stack = str(data.get("stack") or "")
        res = _local_json_any_scheme("127.0.0.1:8786", "/api/op/render_stack", method="POST", payload={"stack": stack}, timeout=20.0, auth=True)
        return (200 if res.get("ok") else int(res.get("status") or 502)), (res.get("data") or {"ok": False, "error": res.get("error")})
    if op not in ("animate", "flf2v", "direct_clip", "motion_library"):
        return 400, {"ok": False, "error": f"Unsupported video op: {op}"}
    payload = {k: v for k, v in data.items() if k != "op" and v not in (None, "")}
    res = _local_json_any_scheme("127.0.0.1:8786", f"/api/op/{op}/async", method="POST", payload=payload, timeout=45.0, auth=True)
    return (200 if res.get("ok") else int(res.get("status") or 502)), (res.get("data") or {"ok": False, "error": res.get("error")})


def studio_voice(data: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    text = str(data.get("text") or data.get("prompt") or "").strip()
    voice = str(data.get("voice") or "chatterbox:aither").strip()
    if not text:
        return 400, {"ok": False, "error": "text is required"}
    res = _local_json_any_scheme(
        "127.0.0.1:8786",
        "/api/audio/generate",
        method="POST",
        payload={"kind": "speech", "prompt": text, "voice": voice},
        timeout=45.0,
        auth=True,
    )
    return (200 if res.get("ok") else int(res.get("status") or 502)), (res.get("data") or {"ok": False, "error": res.get("error")})


def studio_darkmatter_say(data: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
    agent_id = str(data.get("agent_id") or "aither").strip().lower()
    text = str(data.get("text") or "").strip()
    move = str(data.get("move") or "kimodo-greet").strip()
    voice = str(data.get("voice") or f"chatterbox:{agent_id}").strip()
    if not text:
        return 400, {"ok": False, "error": "text is required"}
    # 1. Query DarkMatter Town (:8797) live twin roster & dispatch Kimodo motion cue if available
    town_ctx = _local_json_any_scheme("127.0.0.1:8797", "/api/town-world/context", timeout=2.0)
    town_data = town_ctx.get("data") if isinstance(town_ctx.get("data"), dict) else {}
    roster_handles = [str(r.get("handle") or "") for r in (town_data.get("roster") or []) if isinstance(r, dict)]
    has_twin = agent_id in roster_handles
    kimodo_res = _local_json_any_scheme(
        "127.0.0.1:8797",
        "/api/town-world/kimodo",
        method="POST",
        payload={"handle": agent_id if has_twin else "aither", "prompt": f"{agent_id} performs {move}: {text[:120]}"},
        timeout=8.0,
    )
    # 2. Dispatch non-blocking gesture cue to live DarkMatter Engine (:8799/api/gesture)
    dm_act = _local_json_any_scheme(
        "127.0.0.1:8799",
        "/api/gesture",
        method="POST",
        payload={"agent": agent_id if has_twin else "aither", "gesture": move, "text": text[:240]},
        timeout=4.0,
    )
    # 3. Synthesize Chatterbox voice audio so the client plays it immediately
    _, audio_data = studio_voice({"text": text, "voice": voice})
    ok = bool(town_ctx.get("ok") or dm_act.get("ok"))
    return (200 if ok else 502), {
        "ok": ok,
        "agent_id": agent_id,
        "has_3d_twin": has_twin,
        "town_twins": roster_handles,
        "move": move,
        "town_world_url": f"http://127.0.0.1:8797/town-world/?h={urllib.parse.quote(agent_id if has_twin else 'aither')}",
        "darkmatter_url": "https://app.aitherium.com/?app=darkmatters",
        "kimodo": kimodo_res.get("data") if kimodo_res.get("ok") else None,
        "engine_reply": dm_act.get("data") if dm_act.get("ok") else None,
        "audio": audio_data.get("audio") or audio_data.get("media_url") if isinstance(audio_data, dict) else None,
    }


def render_native_studio_html(nav_html: str) -> str:
    roster_json = json.dumps(AGENTS_OF_AITHERIUM)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Iris &amp; Eusyra Studio · Agents of Aitherium · AitherOS Native</title>
<style>
  :root {{ --bg:#07080b; --card:#0c0e13; --surface-2:#141824; --line:rgba(255,255,255,.09); --line-strong:rgba(255,255,255,.16); --ink:#f1f5f9; --dim:#94a3b8; --cyan:#38bdf8; --pink:#c084fc; --ok:#34d399; --gold:#f5a642; --ease:cubic-bezier(0.22, 1, 0.36, 1); }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink); font:13px/1.5 Inter,system-ui,-apple-system,sans-serif; min-height:100vh; }}
  .topbar {{ display:flex; align-items:center; justify-content:space-between; gap:8px; flex-wrap:wrap; padding:9px 14px; border-bottom:1px solid var(--line); background:var(--card); position:sticky; top:0; z-index:10; box-shadow:inset 0 1px 0 rgba(255,255,255,.04); }}
  .brand {{ font:600 12px/1 Inter,system-ui,sans-serif; letter-spacing:.02em; color:var(--ink); margin-right:8px; }}
  .nav-pill {{ color:var(--dim); text-decoration:none; padding:5px 9px; border:1px solid transparent; border-radius:6px; font-size:12px; transition:background-color 140ms var(--ease), border-color 140ms var(--ease), color 140ms var(--ease); }}
  .nav-pill:hover {{ color:var(--ink); border-color:var(--line); background:var(--surface-2); }}
  .nav-pill.active {{ color:#e0f2fe; background:rgba(56,189,248,.16); border-color:rgba(56,189,248,.45); }}
  .wrap {{ max-width:1280px; margin:0 auto; padding:16px 16px 40px; }}
  .hdr {{ display:flex; justify-content:space-between; align-items:flex-end; gap:12px; flex-wrap:wrap; margin-bottom:14px; }}
  h1 {{ margin:0; font-size:18px; font-weight:600; }}
  .sub {{ color:var(--dim); font-size:12px; margin-top:4px; }}
  .tabs {{ display:flex; gap:6px; flex-wrap:wrap; margin-bottom:12px; border-bottom:1px solid var(--line); padding-bottom:9px; }}
  .tab {{ background:var(--card); color:var(--dim); border:1px solid var(--line); border-radius:8px; padding:6px 11px; cursor:pointer; font:500 11.5px/1 Inter,system-ui,sans-serif; transition:background-color 140ms var(--ease), border-color 140ms var(--ease), color 140ms var(--ease); }}
  .tab:hover {{ color:var(--ink); border-color:var(--line-strong); background:var(--surface-2); }}
  .tab.active {{ color:#e0f2fe; border-color:rgba(56,189,248,.5); background:rgba(56,189,248,.16); }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(200px,1fr)); gap:9px; margin-bottom:12px; }}
  .split {{ display:grid; grid-template-columns:380px 1fr; gap:12px; }}
  @media (max-width:920px) {{ .split {{ grid-template-columns:1fr; }} }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:13px; box-shadow:inset 0 1px 0 rgba(255,255,255,.04); }}
  .k {{ font:600 10px/1 "JetBrains Mono",monospace; letter-spacing:.09em; text-transform:uppercase; color:var(--dim); margin-bottom:6px; }}
  .v {{ font-size:16px; font-weight:600; }}
  .ok {{ color:var(--ok); }} .warn {{ color:var(--gold); }}
  .btn {{ background:var(--surface-2); color:#e2e8f0; border:1px solid var(--line); border-radius:8px; padding:6px 11px; cursor:pointer; font:500 11.5px/1 Inter,system-ui,sans-serif; text-decoration:none; display:inline-flex; align-items:center; gap:6px; transition:background-color 140ms var(--ease), border-color 140ms var(--ease), color 140ms var(--ease); }}
  .btn:hover {{ border-color:var(--line-strong); background:#1b2131; color:var(--ink); }}
  .btn.primary {{ background:rgba(56,189,248,.18); color:#e0f2fe; border-color:rgba(56,189,248,.48); font-weight:600; }}
  .btn.pink {{ background:rgba(192,132,252,.16); color:#f3e8ff; border-color:rgba(192,132,252,.45); font-weight:600; }}
  input, select, textarea {{ width:100%; background:var(--bg); color:var(--ink); border:1px solid var(--line-strong); border-radius:8px; padding:7px 10px; font:12.5px/1.4 Inter,sans-serif; margin-bottom:8px; outline:none; transition:border-color 140ms var(--ease); }}
  input:focus, select:focus, textarea:focus {{ border-color:var(--cyan); }}
  .pill-grid {{ display:flex; flex-wrap:wrap; gap:6px; margin-bottom:10px; }}
  .pill {{ background:var(--bg); color:var(--dim); border:1px solid var(--line); border-radius:8px; padding:5px 9px; cursor:pointer; font:500 11px/1 "JetBrains Mono",monospace; transition:background-color 140ms var(--ease), border-color 140ms var(--ease), color 140ms var(--ease); }}
  .pill:hover {{ color:var(--ink); border-color:var(--line-strong); }}
  .pill.active {{ color:#e0f2fe; border-color:rgba(56,189,248,.5); background:rgba(56,189,248,.16); }}
  .stage {{ min-height:280px; border:1px solid var(--line); border-radius:12px; background:var(--bg); display:flex; flex-direction:column; align-items:center; justify-content:center; padding:14px; gap:10px; }}
  .stage img, .stage video {{ max-width:100%; max-height:480px; border-radius:8px; }}
  .status {{ font:11.5px/1.4 "JetBrains Mono",monospace; color:var(--cyan); margin-top:6px; white-space:pre-wrap; }}
  :focus-visible {{ outline:2px solid var(--cyan); outline-offset:2px; }}
  @media (prefers-reduced-motion: reduce) {{ *, *::before, *::after {{ animation-duration:0.01ms !important; transition-duration:0.01ms !important; scroll-behavior:auto !important; }} }}
  [data-reduce-motion="true"] *, [data-reduce-motion="true"] *::before, [data-reduce-motion="true"] *::after {{ animation-duration:0.01ms !important; transition-duration:0.01ms !important; }}
  /*__AWNIX_WIN_CSS__*/
</style>
</head>
<body data-awnix-native-hub="studio" data-studio-marker="awnix-native-iris-eusyra-agents-v1">
  <div class="topbar" data-awnix-drag="1"><div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;"><span class="brand">Iris &amp; Eusyra Studio</span>{nav_html}</div><!--__AWNIX_WIN_HTML__--></div>
  <div class="wrap">
    <div class="hdr">
      <div>
        <h1>Iris &amp; Eusyra Studio · Agents of Aitherium</h1>
        <div class="sub">Multi-Engine Generate (ComfyUI · Nano Banana 3 · Sana 1.6B TRT) · WAN 2.2 / LTX-2.3 Video Workflows · Full Roster Voice, 2D &amp; DarkMatter 3D Stage</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button class="btn" onclick="refreshState()">Refresh Telemetry</button>
        <a class="btn" href="https://app.aitherium.com/studio?mode=media" target="_blank" rel="noreferrer">Open Eusyra Cloud ↗</a>
        <a class="btn" href="https://app.aitherium.com/?app=darkmatters" target="_blank" rel="noreferrer">DarkMatter 3D ↗</a>
      </div>
    </div>

    <div id="cards" class="grid"></div>

    <div class="tabs">
      <button class="tab active" data-tab="gen" onclick="setTab('gen')">Generate (ComfyUI · NB3 · Sana)</button>
      <button class="tab" data-tab="vid" onclick="setTab('vid')">Video Workflows (WAN 2.2 · FLF2V)</button>
      <button class="tab" data-tab="roster" onclick="setTab('roster')">Agents of Aitherium (Roster · Voices · 2D/3D)</button>
    </div>

    <div id="pane-gen" class="split">
      <div class="card">
        <div class="k">Image Engine</div>
        <div class="pill-grid">
          <button class="pill active" data-eng="comfyui" onclick="setEngine('comfyui')">Iris ComfyUI ($0)</button>
          <button class="pill" data-eng="sana" onclick="setEngine('sana')">Sana 1.6B TRT ($0)</button>
          <button class="pill" data-eng="nanobanana3" onclick="setEngine('nanobanana3')">Nano Banana 3</button>
        </div>
        <div class="k">Prompt</div>
        <textarea id="gen-prompt" rows="4" placeholder="Describe characters, lighting, framing, style…"></textarea>
        <div id="nb3-opts" style="display:none;">
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
            <select id="nb3-aspect"><option value="3:4">3:4 Portrait</option><option value="16:9">16:9 Wide</option><option value="1:1">1:1 Square</option></select>
            <select id="nb3-res"><option value="1K">1K ($0.034)</option><option value="2K">2K ($0.050)</option></select>
          </div>
          <label style="display:flex;align-items:center;gap:6px;font-size:11.5px;color:var(--dim);margin-bottom:8px;">
            <input type="checkbox" id="nb3-confirm" style="width:auto;margin:0;" /> Confirm Gemini API spend
          </label>
        </div>
        <div id="sana-opts" style="display:none;grid-template-columns:1fr 1fr;gap:8px;">
          <div><div class="k">Steps</div><input id="sana-steps" type="number" min="1" max="8" value="2" /></div>
          <div><div class="k">CFG</div><input id="sana-cfg" type="number" min="1" max="6" step="0.1" value="4.5" /></div>
        </div>
        <button class="btn primary" style="width:100%;justify-content:center;" onclick="runGen()">Generate Image</button>
        <div id="gen-status" class="status"></div>
      </div>
      <div class="card">
        <div class="k">Render Stage</div>
        <div id="gen-stage" class="stage"><span style="color:var(--dim)">Pick ComfyUI, Sana 1.6B TRT, or Nano Banana 3 and click Generate.</span></div>
      </div>
    </div>

    <div id="pane-vid" class="split" style="display:none;">
      <div class="card">
        <div class="k">Animated Video Workflow</div>
        <div class="pill-grid">
          <button class="pill active" data-vop="animate" onclick="setVidOp('animate')">WAN 2.2 i2v</button>
          <button class="pill" data-vop="flf2v" onclick="setVidOp('flf2v')">First-Last Frame</button>
          <button class="pill" data-vop="direct_clip" onclick="setVidOp('direct_clip')">Director Auto-Clip</button>
        </div>
        <div class="k">ComfyUI Render Stack</div>
        <div class="pill-grid">
          <button class="pill active" onclick="switchStack('wan22')">WAN 2.2 i2v</button>
          <button class="pill" onclick="switchStack('ltx23-dg')">LTX-2.3 + DG</button>
        </div>
        <div class="k">Start Gallery Media ID</div>
        <input id="vid-start" placeholder="e.g. 411" />
        <div id="vid-end-wrap" style="display:none;"><div class="k">End Gallery Media ID</div><input id="vid-end" placeholder="e.g. 412" /></div>
        <div class="k">Physical Motion Prompt</div>
        <textarea id="vid-prompt" rows="3">subtle natural breathing, hair swaying gently, warm confident smile, slow smooth camera dolly-in</textarea>
        <button class="btn primary" style="width:100%;justify-content:center;" onclick="runVid()">Launch Animated Video Job</button>
        <div id="vid-status" class="status"></div>
      </div>
      <div class="card">
        <div class="k">Video Workflow Notes</div>
        <p style="color:var(--dim);margin-top:0;" title="Local Iris Engine (:8786)">Submits tracked async jobs directly to local Iris (<code>/api/op/animate/async</code>, <code>flf2v/async</code>, and <code>direct_clip/async</code>) with WAN 2.2 / LTX-2.3 stack switching.</p>
        <pre id="vid-raw" style="background:#050608;border:1px solid var(--line);border-radius:8px;padding:10px;color:#CBD5E1;overflow:auto;">Ready.</pre>
      </div>
    </div>

    <div id="pane-roster" class="split" style="display:none;">
      <div class="card">
        <div class="k">Agents of Aitherium · Cast Selection (1–4)</div>
        <div id="roster-pills" class="pill-grid"></div>
        <div class="k">Speaker &amp; Dialogue Line</div>
        <select id="roster-speaker"></select>
        <textarea id="roster-line" rows="3">Systems nominal across AitherMesh — ready to light up the stage?</textarea>
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <button class="btn primary" onclick="sendCastToGen('nanobanana3')">Cast Art (NB3)</button>
          <button class="btn" onclick="sendCastToGen('sana')">Sana 1.6B ($0)</button>
          <button class="btn" onclick="sendCastToGen('comfyui')">ComfyUI ($0)</button>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
          <button class="btn" onclick="speakRosterLine()">Synthesize Voice</button>
          <button class="btn pink" onclick="actDarkMatter()">Act in DarkMatter 3D</button>
        </div>
        <div id="roster-status" class="status"></div>
      </div>
      <div class="card">
        <div class="k">2D Stage Theatre &amp; Voice Playback</div>
        <div id="roster-stage" class="stage">
          <div id="stage-cast" style="display:flex;gap:12px;flex-wrap:wrap;justify-content:center;"></div>
          <div id="stage-sub" style="background:#0C0E13;border:1px solid var(--line);border-radius:8px;padding:10px 14px;width:100%;max-width:560px;"></div>
          <audio id="roster-audio" controls style="width:100%;max-width:560px;display:none;"></audio>
        </div>
      </div>
    </div>
  </div>
<script>
const ROSTER = {roster_json};
let ENGINE = 'comfyui', VID_OP = 'animate', CAST = ['aither', 'neon'];

function setTab(id) {{
  for (const t of ['gen','vid','roster']) {{
    document.getElementById('pane-'+t).style.display = t===id ? 'grid' : 'none';
  }}
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab===id));
}}
function setEngine(e) {{
  ENGINE = e;
  document.querySelectorAll('[data-eng]').forEach(b => b.classList.toggle('active', b.dataset.eng===e));
  document.getElementById('nb3-opts').style.display = e==='nanobanana3' ? 'block' : 'none';
  document.getElementById('sana-opts').style.display = e==='sana' ? 'grid' : 'none';
}}
function setVidOp(op) {{
  VID_OP = op;
  document.querySelectorAll('[data-vop]').forEach(b => b.classList.toggle('active', b.dataset.vop===op));
  document.getElementById('vid-end-wrap').style.display = op==='flf2v' ? 'block' : 'none';
}}
async function refreshState() {{
  try {{
    const d = await (await fetch('/api/studio/state', {{cache:'no-store'}})).json();
    const cards = [
      ['Local Iris', d.iris_local_8786 ? 'LIVE (TLS)' : 'OFFLINE', d.iris_local_8786 ? 'ok' : 'warn', 'Local Iris Engine (:8786)'],
      ['Nano Banana 3', d.nanobanana3_ready ? 'READY' : 'BYO KEY', d.nanobanana3_ready ? 'ok' : 'warn', 'Gemini Nano Banana 3 API'],
      ['Sana 1.6B TRT ($0)', d.sana_trt_ready ? 'GPU READY' : 'UNAVAILABLE', d.sana_trt_ready ? 'ok' : 'warn', 'Local / AitherMesh TensorRT Sana 1.6B'],
      ['ComfyUI', d.comfyui_local_8188 ? 'WARM' : 'ON-DEMAND', d.comfyui_local_8188 ? 'ok' : 'warn', 'Local ComfyUI Engine (:8188)'],
      ['DarkMatter Town', d.darkmatter_town_8797 ? 'LIVE' : 'OFFLINE', d.darkmatter_town_8797 ? 'ok' : 'warn', 'DarkMatter Town 3D Engine (:8797)'],
    ];
    document.getElementById('cards').innerHTML = cards.map(([k,v,c,t]) => `<div class="card" title="${{t}}"><div class="k">${{k}}</div><div class="v ${{c}}">${{v}}</div></div>`).join('');
  }} catch (e) {{}}
}}
async function runGen() {{
  const prompt = document.getElementById('gen-prompt').value.trim();
  const st = document.getElementById('gen-status');
  if (!prompt) return;
  st.textContent = 'Generating via ' + ENGINE + '…';
  const body = {{ engine: ENGINE, prompt }};
  if (ENGINE === 'nanobanana3') {{
    body.aspect_ratio = document.getElementById('nb3-aspect').value;
    body.resolution = document.getElementById('nb3-res').value;
    body.confirm_spend = document.getElementById('nb3-confirm').checked;
  }} else if (ENGINE === 'sana') {{
    body.steps = Number(document.getElementById('sana-steps').value || 2);
    body.cfg = Number(document.getElementById('sana-cfg').value || 4.5);
  }}
  try {{
    const r = await fetch('/api/studio/generate', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(body) }});
    const d = await r.json();
    if (!r.ok || d.ok === false) {{ st.textContent = 'Error: ' + (d.error || d.detail || r.status); return; }}
    const item = (d.items && d.items[0]) || d;
    const src = item.data_url || item.url || '';
    st.textContent = 'Render complete' + (item.id ? ' (Gallery #' + item.id + ')' : '') + ' ✓';
    if (src) document.getElementById('gen-stage').innerHTML = `<img src="${{src}}" />`;
  }} catch (e) {{ st.textContent = 'Error: ' + e; }}
}}
async function switchStack(stack) {{
  const r = await fetch('/api/studio/animate', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{op:'render_stack', stack}}) }});
  const d = await r.json();
  document.getElementById('vid-status').textContent = 'Render stack -> ' + stack;
  document.getElementById('vid-raw').textContent = JSON.stringify(d, null, 2);
}}
async function runVid() {{
  const mid = Number(document.getElementById('vid-start').value);
  const prompt = document.getElementById('vid-prompt').value.trim();
  const body = VID_OP==='flf2v'
    ? {{ op:'flf2v', image:mid, end_image:Number(document.getElementById('vid-end').value), prompt, seconds:2, fps:8, motion:'moderate' }}
    : VID_OP==='direct_clip'
      ? {{ op:'direct_clip', ref:mid, brief:prompt, seconds:2, motion:'moderate' }}
      : {{ op:'animate', image:mid, prompt, seconds:2, fps:8, motion:'moderate' }};
  document.getElementById('vid-status').textContent = 'Queuing ' + VID_OP + '…';
  const r = await fetch('/api/studio/animate', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify(body) }});
  const d = await r.json();
  document.getElementById('vid-raw').textContent = JSON.stringify(d, null, 2);
  document.getElementById('vid-status').textContent = r.ok ? 'Queued video job ✓' : ('Error: ' + (d.error || r.status));
}}
function renderRoster() {{
  document.getElementById('roster-pills').innerHTML = ROSTER.map(a =>
    `<button class="pill ${{CAST.includes(a.id)?'active':''}}" onclick="toggleCast('${{a.id}}')">${{a.name}}</button>`
  ).join('');
  const active = ROSTER.filter(a => CAST.includes(a.id));
  const sel = document.getElementById('roster-speaker');
  sel.innerHTML = active.map(a => `<option value="${{a.id}}">${{a.name}} (${{a.voice}})</option>`).join('');
  document.getElementById('stage-cast').innerHTML = active.map(a =>
    `<div style="border:1px solid ${{a.accent}}66;border-radius:8px;padding:8px 12px;background:#0C0E13;"><strong style="color:${{a.accent}}">${{a.name}}</strong><div style="font:10px monospace;color:var(--dim)">${{a.voice}}</div></div>`
  ).join('');
  document.getElementById('stage-sub').textContent = document.getElementById('roster-line').value;
}}
function toggleCast(id) {{
  if (CAST.includes(id)) {{ if (CAST.length > 1) CAST = CAST.filter(x => x !== id); }}
  else {{ CAST = CAST.length >= 4 ? [...CAST.slice(1), id] : [...CAST, id]; }}
  renderRoster();
}}
function sendCastToGen(eng) {{
  const active = ROSTER.filter(a => CAST.includes(a.id));
  document.getElementById('gen-prompt').value = 'Cinematic high-fashion cyberpunk anime key visual of ' + active.map(a => a.prompt).join(' beside ') + ' in a sleek obsidian holographic lounge, dramatic cyan and magenta lighting, masterpiece';
  setEngine(eng);
  setTab('gen');
}}
async function speakRosterLine() {{
  const sid = document.getElementById('roster-speaker').value;
  const a = ROSTER.find(x => x.id === sid) || ROSTER[0];
  const text = document.getElementById('roster-line').value.trim();
  document.getElementById('stage-sub').textContent = a.name + ': ' + text;
  document.getElementById('roster-status').textContent = 'Synthesizing ' + a.voice + '…';
  const r = await fetch('/api/studio/voice', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ text, voice: a.voice }}) }});
  const d = await r.json();
  document.getElementById('roster-status').textContent = r.ok ? 'Voice synthesized ✓ ' + (d.audio || '') : ('Voice note: ' + (d.error || r.status));
}}
async function actDarkMatter() {{
  const sid = document.getElementById('roster-speaker').value;
  const a = ROSTER.find(x => x.id === sid) || ROSTER[0];
  const text = document.getElementById('roster-line').value.trim();
  document.getElementById('roster-status').textContent = 'Dispatching ' + a.name + ' to DarkMatter 3D Engine…';
  const r = await fetch('/api/studio/darkmatter', {{ method:'POST', headers:{{'Content-Type':'application/json'}}, body:JSON.stringify({{ agent_id: a.id, text, voice: a.voice, move: 'kimodo_pose_flow' }}) }});
  const d = await r.json();
  document.getElementById('roster-status').textContent = r.ok ? 'Dispatched to DarkMatter 3D ✓' : ('DarkMatter bridge: ' + (d.error || r.status));
}}
refreshState();
renderRoster();
</script>
</body>
</html>"""
