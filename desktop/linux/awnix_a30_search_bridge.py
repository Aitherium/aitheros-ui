#!/usr/bin/env python3
"""Native awnix AitherSearch (:8114) + a30.sh 5-Specialist A2A Search Bridge.

Local-first unified search and answer engine for awnix desktop surfaces
(`awnix-aithersearch`, `awnix-palette`, `awnix-uprize-desktop`):
  1. Queries local sovereign AitherSearch (`/v1/unified`, `/search/quick`,
     `/search/deep`, `/search/recall`) first at $0 cost.
  2. Escalates seamlessly to `https://a30.sh` 5-Specialist A2A Engine
     (`Plutus`, `Themis`, `Lyra`, `Hera`, `Vera`) on user request or when
     local search is unavailable.
  3. Non-blocking TTL caching (health & queries) + per-endpoint negative
     cooldowns so offline peers never stall UI launchers or desktop HTTP APIs.
  4. Pure Python stdlib only, `MALLOC_ARENA_MAX=2`, zero hardcoded private IPs
     or owner hostnames, zero raw `:port` strings in user-facing labels.
"""
from __future__ import annotations

import concurrent.futures
import copy
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

os.environ.setdefault("MALLOC_ARENA_MAX", "2")

SCHEMA_VERSION = "aither.a30-search/1"
DEFAULT_LOCAL_SEARCH_URL = "http://127.0.0.1:8114"
DEFAULT_A30_BASE_URL = "https://a30.sh"
USER_AGENT = "awnix-a30-search-bridge/1.0 (+https://a30.sh)"

HEALTH_CACHE_TTL_S = 15.0
QUERY_CACHE_TTL_S = 30.0
MAX_QUERY_CACHE = 96
LOCAL_COOLDOWN_S = 15.0
A30_COOLDOWN_S = 20.0
LOCAL_HTTP_TIMEOUT_S = 3.5
A30_HTTP_TIMEOUT_S = 8.0
HEALTH_PROBE_TIMEOUT_S = 0.8
QUERY_MAX_CHARS = 512

VALID_SEARCH_MODES = ("unified", "quick", "deep", "recall")
CANONICAL_TIER_ORDER: Tuple[str, ...] = ("hearth", "aitheros", "uprizeos", "fairies")

# Canonical Progressive 4-Tier OS Capability Ladder (mirrored with awnix_tier_profiles.py & sovereign-trinity.ts)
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

_TIER_ALIASES: Dict[str, str] = {
    "hearth": "hearth",
    "homeos": "hearth",
    "home": "hearth",
    "family": "hearth",
    "seed": "hearth",
    "1": "hearth",
    "aitheros": "aitheros",
    "pro": "aitheros",
    "workstation": "aitheros",
    "power": "aitheros",
    "2": "aitheros",
    "uprizeos": "uprizeos",
    "uprize": "uprizeos",
    "upriseos": "uprizeos",
    "enterprise": "uprizeos",
    "business": "uprizeos",
    "3": "uprizeos",
    "fairies": "fairies",
    "fairiesos": "fairies",
    "hpc": "fairies",
    "cluster": "fairies",
    "supercomputer": "fairies",
    "4": "fairies",
}


def normalize_tier(raw: Any, *, default: str = "aitheros") -> str:
    """Normalize any tier alias into one of CANONICAL_TIER_ORDER."""
    key = str(raw or "").strip().lower()
    if key in _TIER_ALIASES:
        return _TIER_ALIASES[key]
    return default if default in TIER_CAPABILITIES else "aitheros"


def get_tier_capabilities(tier: Any = None, *, home: Optional[Path] = None) -> Dict[str, Any]:
    """Return canonical progressive 4-tier capability flags (reads active OS tier when omitted)."""
    if tier is None or str(tier).strip() == "":
        resolved = "aitheros"
        try:
            import awnix_tier_profiles as _atp  # type: ignore
            resolved = str(_atp.read_active_tier(home=home).get("tier") or "aitheros")
        except Exception:
            h = _home_dir(home)
            for rel in (".config/awnix/desktop.json", ".config/aither/desktop.json"):
                p = h / rel
                if p.is_file():
                    try:
                        doc = json.loads(p.read_text(encoding="utf-8", errors="ignore") or "{}")
                        if isinstance(doc, dict) and doc.get("ui_shell"):
                            resolved = normalize_tier(doc.get("ui_shell"))
                            break
                    except Exception:
                        continue
        tid = normalize_tier(resolved)
    else:
        tid = normalize_tier(tier)
    return copy.deepcopy(TIER_CAPABILITIES.get(tid, TIER_CAPABILITIES["aitheros"]))

# Canonical 5-Specialist a30.sh A2A roster (aligned with https://a30.sh/api/health)
A30_CORE_SPECIALISTS: Tuple[Dict[str, Any], ...] = (
    {
        "id": "plutus",
        "name": "Plutus",
        "title": "Markets & SEC Filings",
        "badge": "PL",
        "accent": "#f5a642",
        "tagline": "SEC filings, market catalysts, pricing & financial analysis",
    },
    {
        "id": "themis",
        "name": "Themis",
        "title": "Global Law & Compliance",
        "badge": "TH",
        "accent": "#818cf8",
        "tagline": "Global statutes, regulations, compliance & legal citations",
    },
    {
        "id": "lyra",
        "name": "Lyra",
        "title": "Deep Research & Science",
        "badge": "LY",
        "accent": "#38bdf8",
        "tagline": "Peer-reviewed science, arXiv preprints & evidence synthesis",
    },
    {
        "id": "hera",
        "name": "Hera",
        "title": "Newsroom & Corroboration",
        "badge": "HR",
        "accent": "#fb7185",
        "tagline": "Live world & tech wire corroboration and executive briefs",
    },
    {
        "id": "vera",
        "name": "Vera",
        "title": "Engineering & Specs",
        "badge": "VR",
        "accent": "#34d399",
        "tagline": "Architecture specs, repositories, systems & code trade-offs",
    },
)

SPECIALISTS_BY_ID: Dict[str, Dict[str, Any]] = {s["id"]: s for s in A30_CORE_SPECIALISTS}
VALID_SPECIALIST_IDS = tuple(SPECIALISTS_BY_ID.keys())

_SPECIALIST_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "themis",
        re.compile(
            r"\b(law|legal|statute|cfr|ecfr|usc|gdpr|hipaa|compliance|regulation|contract|court|supreme\s+court|patent|copyright|license|themis|lexfina)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "plutus",
        re.compile(
            r"\b(sec|edgar|10-k|10-q|8-k|finance|financial|stock|market|revenue|margin|earnings|valuation|pricing|treasury|tax|crypto|gdp|inflation|fed|plutus)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "vera",
        re.compile(
            r"\b(code|python|rust|typescript|linux|hyprland|wayland|systemd|kernel|docker|kubernetes|api|github|architecture|benchmark|debug|compiler|sql|regex|spec|vera)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "hera",
        re.compile(
            r"\b(news|today|latest|breaking|headline|announced|release|launch|election|policy|update|wire|this\s+week|yesterday|hera)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "lyra",
        re.compile(
            r"\b(paper|arxiv|study|research|science|scientific|physics|biology|clinical|trial|citation|doi|proof|theorem|journal|experiment|lyra)\b",
            re.IGNORECASE,
        ),
    ),
)

_EXPLICIT_SPECIALIST_RE = re.compile(
    r"^(?:(?:ask|@)\s*)?(plutus|themis|lyra|hera|vera)\b(?:\s*[:,-]\s*|\s+)(.+)$",
    re.IGNORECASE,
)
_RAW_PORT_RE = re.compile(r"\s*\(?:\d{3,5}(?:\s*/\s*[^\s)]+)?\)?")
_SECRET_KEY_RE = re.compile(r"(token|secret|password|passwd|api[_-]?key|authorization|cookie)", re.IGNORECASE)

HttpFn = Callable[..., Tuple[bool, int, Any, Optional[str]]]

_LOCK = threading.RLock()
_HEALTH_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_QUERY_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_COOLDOWNS: Dict[str, float] = {}


def clear_caches() -> None:
    """Reset all health caches, query caches, and negative cooldowns."""
    with _LOCK:
        _HEALTH_CACHE.clear()
        _QUERY_CACHE.clear()
        _COOLDOWNS.clear()


def _is_test_offline() -> bool:
    return os.environ.get("AITHER_TEST_OFFLINE", "").strip() == "1"


def _home_dir(home: Optional[Path] = None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def _in_cooldown(key: str) -> bool:
    with _LOCK:
        until = _COOLDOWNS.get(key, 0.0)
    return time.monotonic() < until


def _mark_cooldown(key: str, seconds: float) -> None:
    with _LOCK:
        _COOLDOWNS[key] = time.monotonic() + max(1.0, float(seconds))


def _clear_cooldown(key: str) -> None:
    with _LOCK:
        _COOLDOWNS.pop(key, None)


def _is_loopback_url(url: str) -> bool:
    try:
        host = (urllib.parse.urlparse(str(url or "").strip()).hostname or "").lower()
        return host in ("127.0.0.1", "localhost", "::1")
    except Exception:
        return False


def resolve_local_search_url(
    base_url: Optional[str] = None,
    *,
    home: Optional[Path] = None,
) -> str:
    """Resolve local AitherSearch base URL from arg -> env -> ~/.aither/awfind.json -> loopback default."""
    if base_url and str(base_url).strip():
        return str(base_url).strip().rstrip("/")
    env_url = os.environ.get("AITHER_SEARCH_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    cfg_path = _home_dir(home) / ".aither" / "awfind.json"
    if cfg_path.is_file():
        try:
            doc = json.loads(cfg_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(doc, dict):
                cand = str(doc.get("url") or "").strip().rstrip("/")
                if cand.startswith(("http://", "https://")) and _is_loopback_url(cand):
                    return cand
        except Exception:
            pass
    return DEFAULT_LOCAL_SEARCH_URL


def resolve_a30_url(a30_url: Optional[str] = None) -> str:
    """Resolve a30.sh HTTPS base URL cleanly."""
    cand = str(a30_url or os.environ.get("AITHER_A30_URL") or DEFAULT_A30_BASE_URL).strip().rstrip("/")
    if not cand.startswith(("http://", "https://")):
        return DEFAULT_A30_BASE_URL
    return cand


def _read_a30_auth_token(home: Optional[Path] = None) -> str:
    for var in ("AITHER_A30_TOKEN", "A30_API_TOKEN"):
        val = os.environ.get(var, "").strip()
        if val:
            return val
    h = _home_dir(home)
    for rel in (".config/awnix/a30-auth.json", ".aither/a30-auth.json"):
        p = h / rel
        if p.is_file():
            try:
                doc = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(doc, dict):
                    tok = str(doc.get("access_token") or doc.get("token") or "").strip()
                    if tok:
                        return tok
            except Exception:
                continue
    return ""


def normalize_specialist(specialist: Optional[str]) -> str:
    """Normalize a specialist identifier to one of the 5 core IDs or 'auto'."""
    raw = str(specialist or "").strip().lower()
    if raw in SPECIALISTS_BY_ID:
        return raw
    if raw == "council":
        return "council"
    return "auto"


def parse_specialist_prefix(query: str) -> Tuple[Optional[str], str]:
    """Extract an optional leading specialist prefix (e.g. 'plutus: NVDA', '@themis GDPR')."""
    raw = str(query or "").strip()
    if not raw:
        return None, ""
    m = _EXPLICIT_SPECIALIST_RE.match(raw)
    if m:
        spec = m.group(1).lower()
        cleaned = m.group(2).strip()
        if spec in SPECIALISTS_BY_ID and cleaned:
            return spec, cleaned
    return None, raw


def recommend_specialist(query: str) -> str:
    """Choose the best matching a30.sh core specialist for a natural-language query."""
    explicit, clean_q = parse_specialist_prefix(query)
    if explicit:
        return explicit
    q = clean_q.strip()
    if not q:
        return "lyra"
    for spec_id, pat in _SPECIALIST_PATTERNS:
        if pat.search(q):
            return spec_id
    return "lyra"


def build_a30_escalate_url(query: str, specialist: Optional[str] = None, *, a30_url: Optional[str] = None) -> str:
    """Build a safe HTTPS deep-link to continue or verify a query on a30.sh."""
    base = resolve_a30_url(a30_url)
    params: Dict[str, str] = {}
    q = str(query or "").strip()[:QUERY_MAX_CHARS]
    if q:
        params["q"] = q
    spec = normalize_specialist(specialist)
    if spec != "auto":
        params["specialist"] = spec
    params["from"] = "awnix"
    return f"{base}/?{urllib.parse.urlencode(params)}"


def sanitize_display_text(text: str) -> str:
    """Strip raw `:port` noise from user-facing labels and card summaries."""
    cleaned = _RAW_PORT_RE.sub("", str(text or ""))
    return " ".join(cleaned.split()).strip()


def _default_http_json(
    url: str,
    *,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 3.0,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[bool, int, Any, Optional[str]]:
    hdrs: Dict[str, str] = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if headers:
        hdrs.update(headers)
    data: Optional[bytes] = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=max(0.2, float(timeout))) as resp:
            code = int(getattr(resp, "status", 200))
            raw = resp.read(512 * 1024).decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw.strip() else {}
            except ValueError:
                parsed = {"raw": raw[:1000]}
            return 200 <= code < 300, code, parsed, None
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read(65536).decode("utf-8", errors="replace")
        except Exception:
            pass
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except ValueError:
            parsed = {}
        return False, int(exc.code), parsed, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, 0, {}, str(getattr(exc, "reason", None) or exc)[:120]


def _extract_domain(url: str) -> str:
    try:
        host = (urllib.parse.urlparse(str(url or "")).hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def _normalize_citations(raw_doc: Dict[str, Any], max_items: int = 8) -> List[Dict[str, str]]:
    """Extract deduplicated structured citations from AitherSearch or a30.sh payloads."""
    out: List[Dict[str, str]] = []
    seen: set[str] = set()

    def _add(url: str, title: str = "", snippet: str = "", source: str = "") -> None:
        u = str(url or "").strip()
        if not u.startswith(("http://", "https://")) or u in seen:
            return
        seen.add(u)
        dom = _extract_domain(u)
        out.append({
            "title": (str(title or "").strip() or dom or u)[:160],
            "url": u[:1024],
            "domain": dom,
            "snippet": " ".join(str(snippet or "").split())[:260],
            "source": str(source or dom or "web")[:48],
        })

    for key in ("sources", "results", "items", "web_results", "citations"):
        rows = raw_doc.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if len(out) >= max_items:
                break
            if isinstance(row, str):
                _add(row)
            elif isinstance(row, dict):
                _add(
                    str(row.get("url") or row.get("href") or row.get("link") or ""),
                    str(row.get("title") or row.get("name") or ""),
                    str(row.get("snippet") or row.get("summary") or row.get("content") or row.get("body") or ""),
                    str(row.get("source") or row.get("provider") or row.get("specialist") or ""),
                )
        if len(out) >= max_items:
            break

    return out[:max_items]


def _extract_answer_text(raw_doc: Dict[str, Any], citations: Sequence[Dict[str, str]], query: str) -> str:
    for key in ("answer", "synthesis", "summary", "executive_summary", "result", "text", "message"):
        val = raw_doc.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()[:2400]
    if citations:
        lines = []
        for idx, cit in enumerate(citations[:4], 1):
            desc = cit.get("snippet") or cit.get("title") or cit.get("domain") or ""
            lines.append(f"[{idx}] {cit.get('title') or cit.get('domain')}: {desc}")
        return f"Key findings for '{query}':\n" + "\n".join(lines)
    return ""


def probe_aithersearch_health(
    *,
    base_url: Optional[str] = None,
    force: bool = False,
    home: Optional[Path] = None,
    http_fn: Optional[HttpFn] = None,
) -> Dict[str, Any]:
    """Probe local AitherSearch health with 15s TTL cache and 15s offline cooldown."""
    url_base = resolve_local_search_url(base_url, home=home)
    cache_key = f"local_health:{url_base}"
    use_cache = http_fn is None

    if use_cache and not force:
        now = time.monotonic()
        with _LOCK:
            hit = _HEALTH_CACHE.get(cache_key)
            if hit is not None and (now - hit[0]) < HEALTH_CACHE_TTL_S:
                res = copy.deepcopy(hit[1])
                res["cached"] = True
                return res
        if _in_cooldown("local_search"):
            return {
                "ok": False,
                "online": False,
                "status_label": "Local Search Offline",
                "mode": "cooldown",
                "providers": [],
                "cached": True,
                "latency_ms": None,
                "error": "cooldown",
            }
        if _is_test_offline() and not base_url and url_base == DEFAULT_LOCAL_SEARCH_URL:
            return {
                "ok": False,
                "online": False,
                "status_label": "Local Search Offline",
                "mode": "offline_test",
                "providers": [],
                "cached": False,
                "latency_ms": None,
                "error": "offline_test_mode",
            }

    if force:
        _clear_cooldown("local_search")

    http = http_fn or _default_http_json
    t0 = time.perf_counter()
    ok, code, data, err = http(f"{url_base}/health", method="GET", timeout=HEALTH_PROBE_TIMEOUT_S)
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    if ok and isinstance(data, dict):
        _clear_cooldown("local_search")
        providers = data.get("providers") if isinstance(data.get("providers"), list) else []
        res = {
            "ok": True,
            "online": True,
            "status_label": "AitherSearch Ready",
            "mode": str(data.get("mode") or "local"),
            "providers": [str(p) for p in providers[:8]],
            "cached": False,
            "latency_ms": latency_ms,
            "error": None,
        }
    else:
        if code == 0:
            _mark_cooldown("local_search", LOCAL_COOLDOWN_S)
        res = {
            "ok": False,
            "online": False,
            "status_label": "Local Search Offline",
            "mode": "offline",
            "providers": [],
            "cached": False,
            "latency_ms": latency_ms,
            "error": err or f"HTTP {code}",
        }

    if use_cache:
        with _LOCK:
            _HEALTH_CACHE[cache_key] = (time.monotonic(), copy.deepcopy(res))
    return res


def probe_a30_health(
    *,
    a30_url: Optional[str] = None,
    force: bool = False,
    http_fn: Optional[HttpFn] = None,
) -> Dict[str, Any]:
    """Probe a30.sh edge specialist health with 15s TTL cache and 20s offline cooldown."""
    base = resolve_a30_url(a30_url)
    cache_key = f"a30_health:{base}"
    use_cache = http_fn is None

    if use_cache and not force:
        now = time.monotonic()
        with _LOCK:
            hit = _HEALTH_CACHE.get(cache_key)
            if hit is not None and (now - hit[0]) < HEALTH_CACHE_TTL_S:
                res = copy.deepcopy(hit[1])
                res["cached"] = True
                return res
        if _in_cooldown("a30_edge"):
            return {
                "ok": False,
                "online": False,
                "status_label": "a30.sh Offline",
                "specialists": list(VALID_SPECIALIST_IDS),
                "cached": True,
                "latency_ms": None,
                "error": "cooldown",
            }
        if _is_test_offline():
            return {
                "ok": False,
                "online": False,
                "status_label": "a30.sh Offline (Local Mode)",
                "specialists": list(VALID_SPECIALIST_IDS),
                "cached": False,
                "latency_ms": None,
                "error": "offline_test_mode",
            }

    if force:
        _clear_cooldown("a30_edge")

    http = http_fn or _default_http_json
    t0 = time.perf_counter()
    ok, code, data, err = http(f"{base}/api/health", method="GET", timeout=max(1.2, HEALTH_PROBE_TIMEOUT_S))
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    if ok and isinstance(data, dict) and data.get("ok", True):
        _clear_cooldown("a30_edge")
        raw_specs = data.get("specialists") if isinstance(data.get("specialists"), list) else list(VALID_SPECIALIST_IDS)
        res = {
            "ok": True,
            "online": True,
            "status_label": "a30.sh A2A Ready",
            "specialists": [str(s) for s in raw_specs[:16]],
            "cached": False,
            "latency_ms": latency_ms,
            "error": None,
        }
    else:
        if code == 0:
            _mark_cooldown("a30_edge", A30_COOLDOWN_S)
        res = {
            "ok": False,
            "online": False,
            "status_label": "a30.sh Unreachable",
            "specialists": list(VALID_SPECIALIST_IDS),
            "cached": False,
            "latency_ms": latency_ms,
            "error": err or f"HTTP {code}",
        }

    if use_cache:
        with _LOCK:
            _HEALTH_CACHE[cache_key] = (time.monotonic(), copy.deepcopy(res))
    return res


def get_search_bridge_health(
    *,
    base_url: Optional[str] = None,
    a30_url: Optional[str] = None,
    force: bool = False,
    home: Optional[Path] = None,
    http_fn: Optional[HttpFn] = None,
) -> Dict[str, Any]:
    """Non-blocking combined health snapshot for local AitherSearch + a30.sh specialists."""
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=2)
    f_local = ex.submit(probe_aithersearch_health, base_url=base_url, force=force, home=home, http_fn=http_fn)
    f_a30 = ex.submit(probe_a30_health, a30_url=a30_url, force=force, http_fn=http_fn)
    try:
        concurrent.futures.wait([f_local, f_a30], timeout=2.0)
        local_h = f_local.result() if f_local.done() else {
            "ok": False, "online": False, "status_label": "Local Search Timeout", "providers": [], "error": "timeout"
        }
        a30_h = f_a30.result() if f_a30.done() else {
            "ok": False, "online": False, "status_label": "a30.sh Timeout", "specialists": list(VALID_SPECIALIST_IDS), "error": "timeout"
        }
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    local_up = bool(local_h.get("online"))
    a30_up = bool(a30_h.get("online"))
    if local_up and a30_up:
        status_label = "AitherSearch Local + a30.sh Ready"
    elif local_up:
        status_label = "AitherSearch Local Ready ($0)"
    elif a30_up:
        status_label = "a30.sh Edge Specialists Ready"
    else:
        status_label = "Offline — Sovereign Cache Mode"

    return {
        "ok": True,
        "schema": SCHEMA_VERSION,
        "status_label": status_label,
        "local_online": local_up,
        "a30_ready": a30_up,
        "local": local_h,
        "a30": a30_h,
        "specialists": [dict(s) for s in A30_CORE_SPECIALISTS],
        "malloc_arena_max": os.environ.get("MALLOC_ARENA_MAX", "2"),
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def query_local_aithersearch(
    query: str,
    *,
    mode: str = "unified",
    limit: int = 6,
    include_answer: bool = True,
    synthesize: bool = False,
    provider: Optional[str] = None,
    base_url: Optional[str] = None,
    home: Optional[Path] = None,
    http_fn: Optional[HttpFn] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Query local AitherSearch across /v1/unified, /search/quick, /search/deep, or /search/recall."""
    q = str(query or "").strip()[:QUERY_MAX_CHARS]
    rec_spec = recommend_specialist(q)
    if not q:
        return {
            "ok": False,
            "schema": SCHEMA_VERSION,
            "engine": "aithersearch_local",
            "engine_label": "AitherSearch Local",
            "error": "query_required",
            "status_label": "Empty Query",
            "recommended_specialist": rec_spec,
            "escalate_url": build_a30_escalate_url("", rec_spec),
        }

    eff_mode = str(mode or "unified").strip().lower()
    if eff_mode not in VALID_SEARCH_MODES:
        eff_mode = "unified"
    eff_limit = max(1, min(25, int(limit or 6)))
    url_base = resolve_local_search_url(base_url, home=home)
    cache_key = f"local:{url_base}:{eff_mode}:{eff_limit}:{provider or 'auto'}:{q.lower()}"

    if not force:
        now = time.monotonic()
        with _LOCK:
            hit = _QUERY_CACHE.get(cache_key)
            if hit is not None and (now - hit[0]) < QUERY_CACHE_TTL_S:
                cached_doc = copy.deepcopy(hit[1])
                cached_doc["cached"] = True
                return cached_doc

    if http_fn is None and not force:
        if _in_cooldown("local_search") or (_is_test_offline() and not base_url and url_base == DEFAULT_LOCAL_SEARCH_URL):
            return {
                "ok": False,
                "schema": SCHEMA_VERSION,
                "engine": "aithersearch_local",
                "engine_label": "AitherSearch Local",
                "mode": eff_mode,
                "query": q,
                "degraded": True,
                "status_label": "Local Search Offline",
                "answer": "",
                "citations": [],
                "results": [],
                "cached": False,
                "latency_ms": 0.0,
                "recommended_specialist": rec_spec,
                "escalate_url": build_a30_escalate_url(q, rec_spec),
                "error": "local_search_cooldown" if _in_cooldown("local_search") else "offline_test_mode",
            }

    if force:
        _clear_cooldown("local_search")

    http = http_fn or _default_http_json
    endpoint_map = {
        "unified": "/v1/unified",
        "quick": "/search/quick",
        "deep": "/search/deep",
        "recall": "/search/recall",
    }
    primary_ep = endpoint_map[eff_mode]
    payload: Dict[str, Any] = {
        "query": q,
        "mode": "deep" if eff_mode == "deep" else "quick",
        "limit": eff_limit,
        "include_answer": bool(include_answer),
        "synthesize": bool(synthesize or eff_mode in ("deep", "unified")),
    }
    if provider:
        payload["provider"] = str(provider).strip()

    t0 = time.perf_counter()
    ok, code, data, err = http(f"{url_base}{primary_ep}", method="POST", body=payload, timeout=LOCAL_HTTP_TIMEOUT_S)
    endpoint_used = primary_ep

    # Graceful compatibility fallback if a standalone AitherSearch server omits /search/recall or /v1/unified
    if not ok and code == 404:
        fallback_ep = "/v1/unified" if primary_ep == "/search/recall" else "/search/quick"
        fb_payload = dict(payload)
        if primary_ep == "/search/recall" and "provider" not in fb_payload:
            fb_payload["provider"] = "nexus"
        ok, code, data, err = http(f"{url_base}{fallback_ep}", method="POST", body=fb_payload, timeout=LOCAL_HTTP_TIMEOUT_S)
        endpoint_used = fallback_ep

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    if ok and isinstance(data, dict):
        _clear_cooldown("local_search")
        citations = _normalize_citations(data, max_items=eff_limit)
        answer = _extract_answer_text(data, citations, q)
        raw_results = data.get("results") if isinstance(data.get("results"), list) else citations
        res: Dict[str, Any] = {
            "ok": True,
            "schema": SCHEMA_VERSION,
            "engine": "aithersearch_local",
            "engine_label": "AitherSearch Local ($0)",
            "endpoint": endpoint_used,
            "mode": eff_mode,
            "query": q,
            "provider": str(data.get("provider") or "local"),
            "answer": answer,
            "citations": citations,
            "results": raw_results[:eff_limit],
            "total_results": len(raw_results),
            "cached": False,
            "degraded": False,
            "status_label": f"Local Search · {len(citations)} source{'s' if len(citations) != 1 else ''}",
            "latency_ms": latency_ms,
            "specialist": None,
            "specialist_label": None,
            "recommended_specialist": rec_spec,
            "escalate_url": build_a30_escalate_url(q, rec_spec),
            "error": None,
        }
        with _LOCK:
            if len(_QUERY_CACHE) >= MAX_QUERY_CACHE:
                oldest_key = min(_QUERY_CACHE, key=lambda k: _QUERY_CACHE[k][0])
                _QUERY_CACHE.pop(oldest_key, None)
            _QUERY_CACHE[cache_key] = (time.monotonic(), copy.deepcopy(res))
        return res

    if code == 0:
        _mark_cooldown("local_search", LOCAL_COOLDOWN_S)

    return {
        "ok": False,
        "schema": SCHEMA_VERSION,
        "engine": "aithersearch_local",
        "engine_label": "AitherSearch Local",
        "endpoint": endpoint_used,
        "mode": eff_mode,
        "query": q,
        "answer": "",
        "citations": [],
        "results": [],
        "total_results": 0,
        "cached": False,
        "degraded": True,
        "status_label": "Local Search Unavailable",
        "latency_ms": latency_ms,
        "specialist": None,
        "specialist_label": None,
        "recommended_specialist": rec_spec,
        "escalate_url": build_a30_escalate_url(q, rec_spec),
        "error": err or f"HTTP {code}",
    }


def ask_a30_specialist(
    query: str,
    *,
    specialist: Optional[str] = None,
    mode: str = "quick",
    a30_url: Optional[str] = None,
    auth_token: Optional[str] = None,
    home: Optional[Path] = None,
    http_fn: Optional[HttpFn] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Query the a30.sh 5-Specialist A2A Engine (Plutus, Themis, Lyra, Hera, Vera)."""
    explicit_spec, clean_q = parse_specialist_prefix(query)
    q = clean_q[:QUERY_MAX_CHARS]
    req_spec = normalize_specialist(specialist or explicit_spec)
    eff_spec = recommend_specialist(q) if req_spec == "auto" else req_spec
    spec_meta = SPECIALISTS_BY_ID.get(eff_spec, SPECIALISTS_BY_ID["lyra"])
    spec_label = (
        "a30.sh Council (5 Specialists)"
        if eff_spec == "council"
        else f"{spec_meta['name']} · {spec_meta['title']}"
    )
    base = resolve_a30_url(a30_url)
    esc_url = build_a30_escalate_url(q, eff_spec, a30_url=base)

    if not q:
        return {
            "ok": False,
            "schema": SCHEMA_VERSION,
            "engine": "a30_specialist",
            "engine_label": f"a30.sh · {spec_meta['name']}",
            "specialist": eff_spec,
            "specialist_label": spec_label,
            "error": "query_required",
            "status_label": "Empty Query",
            "escalate_url": esc_url,
        }

    eff_mode = "deep" if str(mode or "").strip().lower() == "deep" else "quick"
    cache_key = f"a30:{base}:{eff_spec}:{eff_mode}:{q.lower()}"
    if not force:
        now = time.monotonic()
        with _LOCK:
            hit = _QUERY_CACHE.get(cache_key)
            if hit is not None and (now - hit[0]) < QUERY_CACHE_TTL_S:
                cached_doc = copy.deepcopy(hit[1])
                cached_doc["cached"] = True
                return cached_doc

    if http_fn is None and not force:
        if _in_cooldown("a30_edge") or _is_test_offline():
            return {
                "ok": False,
                "schema": SCHEMA_VERSION,
                "engine": "a30_specialist",
                "engine_label": f"a30.sh · {spec_meta['name']}",
                "mode": eff_mode,
                "query": q,
                "specialist": eff_spec,
                "specialist_label": spec_label,
                "recommended_specialist": eff_spec if eff_spec in SPECIALISTS_BY_ID else "lyra",
                "answer": "",
                "citations": [],
                "results": [],
                "cached": False,
                "degraded": True,
                "auth_required": False,
                "status_label": "a30.sh Offline",
                "latency_ms": 0.0,
                "escalate_url": esc_url,
                "error": "a30_cooldown" if _in_cooldown("a30_edge") else "offline_test_mode",
            }

    if force:
        _clear_cooldown("a30_edge")

    token = (auth_token or "").strip() or _read_a30_auth_token(home=home)
    headers: Dict[str, str] = {
        "Accept": "application/json",
        "Origin": base,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    endpoint = "/api/a2a/parallel" if (eff_spec == "council" and token) else "/api/ask"
    body: Dict[str, Any] = {
        "query": q,
        "specialist": eff_spec,
        "mode": eff_mode,
    }

    http = http_fn or _default_http_json
    t0 = time.perf_counter()
    ok, code, data, err = http(f"{base}{endpoint}", method="POST", body=body, timeout=A30_HTTP_TIMEOUT_S, headers=headers)
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    if ok and isinstance(data, dict):
        _clear_cooldown("a30_edge")
        citations = _normalize_citations(data, max_items=8)
        answer = _extract_answer_text(data, citations, q)
        res: Dict[str, Any] = {
            "ok": True,
            "schema": SCHEMA_VERSION,
            "engine": "a30_specialist",
            "engine_label": f"a30.sh · {spec_meta['name']}",
            "endpoint": endpoint,
            "mode": eff_mode,
            "query": q,
            "specialist": eff_spec,
            "specialist_label": spec_label,
            "recommended_specialist": eff_spec if eff_spec in SPECIALISTS_BY_ID else "lyra",
            "answer": answer,
            "citations": citations,
            "results": citations,
            "total_results": len(citations),
            "cached": False,
            "degraded": False,
            "auth_required": False,
            "status_label": f"{spec_meta['name']} · {len(citations)} citation{'s' if len(citations) != 1 else ''}",
            "latency_ms": latency_ms,
            "escalate_url": esc_url,
            "error": None,
        }
        with _LOCK:
            if len(_QUERY_CACHE) >= MAX_QUERY_CACHE:
                oldest_key = min(_QUERY_CACHE, key=lambda k: _QUERY_CACHE[k][0])
                _QUERY_CACHE.pop(oldest_key, None)
            _QUERY_CACHE[cache_key] = (time.monotonic(), copy.deepcopy(res))
        return res

    if code == 401:
        signin_path = str((data or {}).get("signin_url") or "/auth/aionyn/start") if isinstance(data, dict) else "/auth/aionyn/start"
        signin_url = signin_path if signin_path.startswith("http") else f"{base}{signin_path}"
        msg = (
            str((data or {}).get("message") or "").strip()
            if isinstance(data, dict)
            else ""
        ) or f"Sign in with Aionyn on a30.sh to run {spec_meta['name']} deep specialist synthesis."
        return {
            "ok": False,
            "schema": SCHEMA_VERSION,
            "engine": "a30_specialist",
            "engine_label": f"a30.sh · {spec_meta['name']}",
            "endpoint": endpoint,
            "mode": eff_mode,
            "query": q,
            "specialist": eff_spec,
            "specialist_label": spec_label,
            "recommended_specialist": eff_spec if eff_spec in SPECIALISTS_BY_ID else "lyra",
            "answer": msg,
            "citations": [],
            "results": [],
            "total_results": 0,
            "cached": False,
            "degraded": True,
            "auth_required": True,
            "signin_url": signin_url,
            "status_label": f"Sign in required for {spec_meta['name']}",
            "latency_ms": latency_ms,
            "escalate_url": esc_url,
            "error": "auth_required",
        }

    if code == 0:
        _mark_cooldown("a30_edge", A30_COOLDOWN_S)

    return {
        "ok": False,
        "schema": SCHEMA_VERSION,
        "engine": "a30_specialist",
        "engine_label": f"a30.sh · {spec_meta['name']}",
        "endpoint": endpoint,
        "mode": eff_mode,
        "query": q,
        "specialist": eff_spec,
        "specialist_label": spec_label,
        "recommended_specialist": eff_spec if eff_spec in SPECIALISTS_BY_ID else "lyra",
        "answer": "",
        "citations": [],
        "results": [],
        "total_results": 0,
        "cached": False,
        "degraded": True,
        "auth_required": False,
        "status_label": f"{spec_meta['name']} Unreachable",
        "latency_ms": latency_ms,
        "escalate_url": esc_url,
        "error": err or f"HTTP {code}",
    }


def ask_unified(
    query: str,
    *,
    mode: str = "unified",
    specialist: Optional[str] = None,
    escalate_to_a30: bool = False,
    allow_fallback_a30: bool = True,
    limit: int = 6,
    base_url: Optional[str] = None,
    a30_url: Optional[str] = None,
    auth_token: Optional[str] = None,
    home: Optional[Path] = None,
    http_fn: Optional[HttpFn] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Local-first AitherSearch query with seamless 5-Specialist a30.sh A2A escalation."""
    explicit_spec, clean_q = parse_specialist_prefix(query)
    q = clean_q[:QUERY_MAX_CHARS]
    eff_spec = specialist or explicit_spec
    rec_spec = recommend_specialist(query)

    if not q:
        return {
            "ok": False,
            "schema": SCHEMA_VERSION,
            "engine": "offline_fallback",
            "engine_label": "AitherSearch",
            "query": "",
            "error": "query_required",
            "status_label": "Enter a question to search",
            "answer": "",
            "citations": [],
            "recommended_specialist": "lyra",
            "escalate_url": build_a30_escalate_url("", "lyra", a30_url=a30_url),
        }

    # Explicit escalation or named specialist prefix -> ask a30.sh specialist first, fallback to local AitherSearch if offline
    if escalate_to_a30 or (eff_spec and normalize_specialist(eff_spec) != "auto"):
        a30_res = ask_a30_specialist(
            q,
            specialist=eff_spec or rec_spec,
            mode="deep" if mode == "deep" else "quick",
            a30_url=a30_url,
            auth_token=auth_token,
            home=home,
            http_fn=http_fn,
            force=force,
        )
        if a30_res.get("ok"):
            return a30_res
        # Augment with local AitherSearch if a30.sh is offline or auth-gated so the user still gets instant local results
        local_fb = query_local_aithersearch(
            q,
            mode=mode,
            limit=limit,
            base_url=base_url,
            home=home,
            http_fn=http_fn,
            force=force,
        )
        if local_fb.get("ok") and (local_fb.get("answer") or local_fb.get("citations")):
            local_fb["specialist"] = a30_res.get("specialist")
            local_fb["specialist_label"] = a30_res.get("specialist_label")
            local_fb["escalate_url"] = a30_res.get("escalate_url") or local_fb.get("escalate_url")
            local_fb["a30_note"] = a30_res.get("status_label") or a30_res.get("error")
            local_fb["auth_required"] = bool(a30_res.get("auth_required"))
            if a30_res.get("signin_url"):
                local_fb["signin_url"] = a30_res["signin_url"]
            local_fb["status_label"] = f"Local Search Fallback ({a30_res.get('status_label') or 'a30.sh offline'})"
            return local_fb
        return a30_res

    # Default: Local-First sovereign AitherSearch ($0)
    local_res = query_local_aithersearch(
        q,
        mode=mode,
        limit=limit,
        base_url=base_url,
        home=home,
        http_fn=http_fn,
        force=force,
    )
    if local_res.get("ok") and (local_res.get("answer") or local_res.get("citations")):
        return local_res

    # Seamless escalation to a30.sh when local AitherSearch is offline/empty
    if allow_fallback_a30:
        a30_fb = ask_a30_specialist(
            q,
            specialist=rec_spec,
            mode="deep" if mode == "deep" else "quick",
            a30_url=a30_url,
            auth_token=auth_token,
            home=home,
            http_fn=http_fn,
            force=force,
        )
        if a30_fb.get("ok"):
            a30_fb["fallback_from"] = "aithersearch_local"
            return a30_fb

    spec_meta = SPECIALISTS_BY_ID.get(rec_spec, SPECIALISTS_BY_ID["lyra"])
    return {
        "ok": False,
        "schema": SCHEMA_VERSION,
        "engine": "offline_fallback",
        "engine_label": "AitherSearch (Offline)",
        "mode": mode,
        "query": q,
        "answer": f"Local AitherSearch is offline. Open {spec_meta['name']} on a30.sh or start AitherSearch locally.",
        "citations": [],
        "results": [],
        "total_results": 0,
        "cached": False,
        "degraded": True,
        "status_label": "Offline — Open a30.sh or Start Local Search",
        "latency_ms": local_res.get("latency_ms", 0.0),
        "specialist": None,
        "specialist_label": None,
        "recommended_specialist": rec_spec,
        "escalate_url": build_a30_escalate_url(q, rec_spec, a30_url=a30_url),
        "error": local_res.get("error") or "offline",
    }


def format_cited_answer_card(
    resp: Dict[str, Any],
    *,
    max_citations: int = 4,
    os_tier: Optional[str] = None,
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    """Produce a clean, port-free, tier-aware UI answer card dict for launcher, CLI, and desktop API."""
    query = str(resp.get("query") or "").strip()
    engine = str(resp.get("engine") or "aithersearch_local")
    tier_caps = get_tier_capabilities(os_tier, home=home)
    a30_unlocked = bool(tier_caps.get("a30_specialists"))
    rec_spec = str(resp.get("recommended_specialist") or recommend_specialist(query))
    if rec_spec not in SPECIALISTS_BY_ID:
        rec_spec = "lyra"
    active_spec = resp.get("specialist")
    spec_meta = SPECIALISTS_BY_ID.get(str(active_spec or rec_spec), SPECIALISTS_BY_ID["lyra"])

    badge = (
        f"a30 · {spec_meta['name'].upper()}"
        if engine == "a30_specialist"
        else ("LOCAL · $0" if engine == "aithersearch_local" else "OFFLINE")
    )
    header = sanitize_display_text(
        str(resp.get("specialist_label") or resp.get("engine_label") or "AitherSearch Local")
    )
    status_label = sanitize_display_text(str(resp.get("status_label") or header))
    body = sanitize_display_text(str(resp.get("answer") or ""))
    if not body:
        body = (
            f"No direct answer returned for '{query}'. Try escalating to {spec_meta['name']} on a30.sh."
            if a30_unlocked
            else f"No local answer returned for '{query}'. Try rephrasing or checking AitherSearch."
        )

    raw_cits = resp.get("citations") if isinstance(resp.get("citations"), list) else []
    citations: List[Dict[str, str]] = []
    for idx, cit in enumerate(raw_cits[:max(1, int(max_citations))], 1):
        if not isinstance(cit, dict):
            continue
        url = str(cit.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        dom = str(cit.get("domain") or _extract_domain(url))
        title = sanitize_display_text(str(cit.get("title") or dom or url))[:120]
        citations.append({
            "index": str(idx),
            "title": title,
            "domain": dom,
            "url": url,
            "label": f"[{idx}] {title}" + (f" · {dom}" if dom and dom not in title.lower() else ""),
        })

    lat = resp.get("latency_ms")
    lat_str = f"{float(lat):.0f}ms" if isinstance(lat, (int, float)) and lat > 0 else ""
    footer_parts = [status_label]
    if lat_str:
        footer_parts.append(lat_str)
    if resp.get("cached"):
        footer_parts.append("cached")
    footer = " · ".join(p for p in footer_parts if p)

    plain_lines = [f"{header} ({footer})", "", body]
    if citations:
        plain_lines.append("")
        plain_lines.append("Sources:")
        for c in citations:
            plain_lines.append(f"  {c['label']} — {c['url']}")
    escalate_url = str(resp.get("escalate_url") or build_a30_escalate_url(query, rec_spec))

    return {
        "ok": bool(resp.get("ok")),
        "engine": engine,
        "badge": badge,
        "tier": tier_caps["tier"],
        "tier_label": tier_caps["label"],
        "tier_capabilities": tier_caps,
        "show_a30_specialists": a30_unlocked or engine == "a30_specialist",
        "header": header,
        "status_label": status_label,
        "body": body,
        "citations": citations,
        "footer": footer,
        "specialist": active_spec,
        "recommended_specialist": rec_spec if a30_unlocked else None,
        "escalate_url": escalate_url if (a30_unlocked or engine == "a30_specialist") else "",
        "auth_required": bool(resp.get("auth_required")),
        "signin_url": str(resp.get("signin_url") or ""),
        "plain_text": "\n".join(plain_lines),
    }
