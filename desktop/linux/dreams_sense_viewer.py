"""Live Dream · Daydream · Slumber · AitherSense Viewer for AitherOS Mission Control (:9446/dreams).

Aggregates REAL live data across both Windows and Linux hosts (zero mock data):
  1. Nightly Curated Dreams: ~/.aither/dream/{last_run.json,pending.json,applied-*.json}
     + ~/.aither/awm/memory.db (scope LIKE '%dream%')
  2. AitherSense (PerceptionCore :8096): /affect, /agents/affect, /pain/dashboard
  3. Daydream & InnerLife (PerceptionCore :8096): /innerlife/consciousness, /innerlife/state,
     /innerlife/thoughts, /innerlife/reflections
  4. Slumber (PerceptionCore :8096): /innerlife/slumber/thoughts
  5. World-Model Dreams (AitherCNS :8194): /health, /dream, /prospector/dream
"""
from __future__ import annotations

import concurrent.futures
import glob
import json
import os
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


def _percep_base() -> str:
    return (os.environ.get("AITHER_PERCEPTION_URL") or "https://127.0.0.1:8096").rstrip("/")


def _cns_base() -> str:
    return (os.environ.get("AITHER_CNS_URL") or "https://127.0.0.1:8194").rstrip("/")


def _aither_home() -> Path:
    env = os.environ.get("AITHER_HOME")
    if env:
        return Path(env).expanduser()
    cand = Path.home() / ".aither"
    if cand.exists():
        return cand
    # WSL2 / dual-boot Windows home fallback when running under root inspecting Windows user home
    user_name = os.environ.get("SUDO_USER") or os.environ.get("USER") or Path.home().name
    if user_name:
        for win_root in (Path("/var/mnt/c/Users"), Path("/mnt/c/Users")):
            win_cand = win_root / user_name / ".aither"
            if win_cand.exists():
                return win_cand
    return cand


def _fetch_json(url: str, timeout: float = 2.5) -> Tuple[bool, Any, str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "AitherOS-DreamsViewer/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return True, json.loads(raw), ""
    except Exception as exc:
        return False, None, str(exc)[:180]


def _read_json_file(path: Path) -> Optional[Any]:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return None
    return None


def _load_dream_disk() -> Dict[str, Any]:
    home = _aither_home()
    dream_dir = home / "dream"
    awm_db = home / "awm" / "memory.db"
    last_run = _read_json_file(dream_dir / "last_run.json")
    pending = _read_json_file(dream_dir / "pending.json")
    proposals = []
    if isinstance(pending, dict) and isinstance(pending.get("proposals"), list):
        proposals = pending["proposals"]
    elif isinstance(pending, list):
        proposals = pending

    # Historical applied/dropped dream runs
    history: List[Dict[str, Any]] = []
    if dream_dir.is_dir():
        files = sorted(
            [p for p in dream_dir.iterdir() if p.is_file() and (p.name.startswith("applied-dream-") or p.name.startswith("dropped-dream-")) and p.suffix == ".json"],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:20]
        for f in files:
            data = _read_json_file(f)
            items = []
            if isinstance(data, dict) and isinstance(data.get("proposals"), list):
                items = data["proposals"]
            elif isinstance(data, list):
                items = data
            history.append({
                "file": f.name,
                "kind": "applied" if f.name.startswith("applied-") else "dropped",
                "count": len(items),
                "mtime": datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).isoformat(),
                "sample": [
                    {
                        "key": it.get("key", ""),
                        "kind": it.get("kind", ""),
                        "value": str(it.get("value", ""))[:220],
                        "sessions": len(it.get("sessions") or []),
                    }
                    for it in items[:5]
                    if isinstance(it, dict)
                ],
            })

    # Curated dream memories inside awm/memory.db
    curated: List[Dict[str, Any]] = []
    total_curated = 0
    scopes: Dict[str, int] = {}
    db_error = ""
    if awm_db.is_file():
        try:
            con = sqlite3.connect(f"file:{awm_db}?mode=ro", uri=True, timeout=2.0)
            try:
                total_curated = int(con.execute("SELECT COUNT(*) FROM memories WHERE scope LIKE '%dream%'").fetchone()[0])
                for sc, cnt in con.execute("SELECT scope, COUNT(*) FROM memories WHERE scope LIKE '%dream%' GROUP BY scope ORDER BY COUNT(*) DESC").fetchall():
                    scopes[str(sc)] = int(cnt)
                rows = con.execute(
                    "SELECT id, scope, key, value, kind, created, updated, hits, meta "
                    "FROM memories WHERE scope LIKE '%dream%' ORDER BY updated DESC LIMIT 200"
                ).fetchall()
                for rid, sc, key, val, kind, created, updated, hits, meta in rows:
                    meta_obj = {}
                    if meta:
                        try:
                            meta_obj = json.loads(meta) if isinstance(meta, str) else {}
                        except Exception:
                            meta_obj = {}
                    curated.append({
                        "id": rid,
                        "scope": sc,
                        "key": key,
                        "value": val,
                        "kind": kind or "dream",
                        "created": created,
                        "updated": updated,
                        "hits": hits or 0,
                        "sessions": len(meta_obj.get("sessions") or []) if isinstance(meta_obj, dict) else 0,
                    })
            finally:
                con.close()
        except Exception as exc:
            db_error = str(exc)[:180]
    else:
        db_error = f"memory.db not found at {awm_db}"

    return {
        "dream_dir": str(dream_dir),
        "awm_db": str(awm_db),
        "db_error": db_error,
        "last_run": last_run,
        "pending_count": len(proposals),
        "pending": proposals,
        "history": history,
        "curated_total": total_curated,
        "scopes": scopes,
        "curated": curated,
    }


def apply_pending_dreams() -> Dict[str, Any]:
    """Run dream_cycle.py --apply-pending cleanly on host."""
    candidates: List[Path] = []
    for env_key in ("AITHEROS_ROOT", "AITHER_REPO_ROOT", "AITHEROS_REPO_ROOT"):
        root = os.environ.get(env_key, "").strip()
        if root:
            candidates.append(Path(root).expanduser() / "AitherOS" / "lib" / "memory" / "dream_cycle.py")
    candidates.extend([
        Path.home() / "AitherOS" / "AitherOS" / "lib" / "memory" / "dream_cycle.py",
        Path.home() / "AitherOS" / "lib" / "memory" / "dream_cycle.py",
        Path.home() / "dev" / "AitherOS" / "AitherOS" / "lib" / "memory" / "dream_cycle.py",
        Path.home() / ".aither" / "lib" / "memory" / "dream_cycle.py",
    ])
    script = next((p for p in candidates if p.is_file()), None)
    if not script:
        return {"ok": False, "error": "dream_cycle.py not found on this host"}
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "--apply-pending"],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        return {
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout": (proc.stdout or "")[-800:],
            "stderr": (proc.stderr or "")[-800:],
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def build_dreams_snapshot() -> Dict[str, Any]:
    t0 = time.time()
    pbase = _percep_base()
    cbase = _cns_base()

    endpoints = {
        "affect": f"{pbase}/affect",
        "agents_affect": f"{pbase}/agents/affect",
        "pain": f"{pbase}/pain/dashboard",
        "inner_state": f"{pbase}/innerlife/state",
        "consciousness": f"{pbase}/innerlife/consciousness",
        "thoughts": f"{pbase}/innerlife/thoughts",
        "slumber_thoughts": f"{pbase}/innerlife/slumber/thoughts",
        "reflections": f"{pbase}/innerlife/reflections",
        "cns_health": f"{cbase}/health",
        "cns_dream": f"{cbase}/dream?modality=telemetry&steps=6",
        "prospector_dream": f"{cbase}/prospector/dream?rows=12",
    }

    results: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = {k: pool.submit(_fetch_json, u, 2.5) for k, u in endpoints.items()}
        disk_fut = pool.submit(_load_dream_disk)
        for k, fut in futs.items():
            ok, data, err = fut.result()
            results[k] = {"ok": ok, "data": data, "error": err}
        dream_disk = disk_fut.result()

    # Normalize thoughts & slumber lists cleanly
    thoughts_raw = results["thoughts"]["data"]
    active_thoughts = []
    if isinstance(thoughts_raw, dict):
        active_thoughts = thoughts_raw.get("active_thoughts") or thoughts_raw.get("thoughts") or []
    elif isinstance(thoughts_raw, list):
        active_thoughts = thoughts_raw

    slumber_raw = results["slumber_thoughts"]["data"]
    slumber_thoughts = slumber_raw if isinstance(slumber_raw, list) else (
        (slumber_raw or {}).get("thoughts", []) if isinstance(slumber_raw, dict) else []
    )

    reflections_raw = results["reflections"]["data"]
    reflections = (reflections_raw or {}).get("reflections", []) if isinstance(reflections_raw, dict) else []

    return {
        "ok": True,
        "ts": datetime.now(timezone.utc).isoformat(),
        "elapsed_ms": round((time.time() - t0) * 1000, 1),
        "sources": {
            "perception_core": {
                "url": pbase,
                "online": bool(results["affect"]["ok"] or results["consciousness"]["ok"]),
                "error": results["affect"]["error"] if not results["affect"]["ok"] else "",
            },
            "aither_cns": {
                "url": cbase,
                "online": bool(results["cns_health"]["ok"]),
                "dream_view_url": f"{cbase}/dream/view",
                "prospector_view_url": f"{cbase}/prospector/view",
                "error": results["cns_health"]["error"] if not results["cns_health"]["ok"] else "",
            },
        },
        "dreams": dream_disk,
        "sense": {
            "affect": results["affect"]["data"] if results["affect"]["ok"] else None,
            "agents_affect": (results["agents_affect"]["data"] or {}).get("agents", {}) if results["agents_affect"]["ok"] and isinstance(results["agents_affect"]["data"], dict) else {},
            "pain": results["pain"]["data"] if results["pain"]["ok"] else None,
        },
        "daydream": {
            "state": results["inner_state"]["data"] if results["inner_state"]["ok"] else None,
            "consciousness": (results["consciousness"]["data"] or {}).get("snapshot") if results["consciousness"]["ok"] and isinstance(results["consciousness"]["data"], dict) else None,
            "active_thoughts": active_thoughts,
            "reflections": reflections,
        },
        "slumber": {
            "thoughts": slumber_thoughts,
        },
        "world_model": {
            "cns_health": results["cns_health"]["data"] if results["cns_health"]["ok"] else None,
            "cns_dream": results["cns_dream"]["data"] if results["cns_dream"]["ok"] else None,
            "prospector": results["prospector_dream"]["data"] if results["prospector_dream"]["ok"] else None,
        },
    }


DREAMS_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Dreams · Daydream · Slumber · AitherSense — AitherOS</title>
<style>
  :root {
    --bg: #07080B;
    --surface: #0C0E13;
    --surface-2: #11151E;
    --line: rgba(148, 163, 184, 0.14);
    --line-strong: rgba(56, 189, 248, 0.34);
    --text: #E6EDF6;
    --muted: #8B9BB4;
    --dim: #5F6F87;
    --cyan: #38BDF8;
    --violet: #A78BFA;
    --emerald: #34D399;
    --amber: #FBBF24;
    --rose: #FB7185;
    --mono: "JetBrains Mono", "Cascadia Code", Consolas, monospace;
    --sans: Inter, "Segoe UI", system-ui, -apple-system, sans-serif;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; height: 100%; background: var(--bg); color: var(--text);
    font-family: var(--sans); font-size: 13px; line-height: 1.45;
  }
  ::-webkit-scrollbar { width: 7px; height: 7px; }
  ::-webkit-scrollbar-track { background: #07080B; }
  ::-webkit-scrollbar-thumb { background: rgba(148,163,184,0.22); border-radius: 4px; }
  ::-webkit-scrollbar-thumb:hover { background: rgba(56,189,248,0.45); }

  .app { display: flex; flex-direction: column; min-height: 100vh; }
  .topbar {
    position: sticky; top: 0; z-index: 20;
    display: flex; align-items: center; gap: 10px; padding: 10px 16px;
    background: rgba(7, 8, 11, 0.94); backdrop-filter: blur(12px);
    border-bottom: 1px solid var(--line);
  }
  .brand {
    display: flex; align-items: center; gap: 8px; font-weight: 700; font-size: 13.5px; letter-spacing: 0.02em;
  }
  .brand-dot {
    width: 8px; height: 8px; border-radius: 50%; background: var(--violet);
    box-shadow: 0 0 10px rgba(167,139,250,0.85);
  }
  .nav-links { display: flex; gap: 6px; margin-left: 10px; }
  .nav-a, .btn {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 5px 10px; border-radius: 6px; font-size: 11.5px; font-weight: 600;
    color: var(--muted); background: var(--surface); border: 1px solid var(--line);
    text-decoration: none; cursor: pointer; transition: all 120ms ease;
  }
  .nav-a:hover, .btn:hover { color: var(--text); border-color: var(--line-strong); background: var(--surface-2); }
  .nav-a.active { color: #E0F2FE; border-color: rgba(167,139,250,0.55); background: rgba(167,139,250,0.14); }
  .btn.primary { color: #07080B; background: var(--cyan); border-color: var(--cyan); }
  .btn.primary:hover { background: #7DD3FC; }
  .btn.violet { color: #EDE9FE; background: rgba(167,139,250,0.16); border-color: rgba(167,139,250,0.45); }
  .spacer { flex: 1; }
  .pill {
    font-family: var(--mono); font-size: 10.5px; padding: 3px 8px; border-radius: 999px;
    border: 1px solid var(--line); background: var(--surface); color: var(--muted);
  }
  .pill.ok { color: var(--emerald); border-color: rgba(52,211,153,0.35); background: rgba(52,211,153,0.08); }
  .pill.warn { color: var(--amber); border-color: rgba(251,191,36,0.38); background: rgba(251,191,36,0.09); }
  .pill.bad { color: var(--rose); border-color: rgba(251,113,133,0.42); background: rgba(251,113,133,0.10); }
  .pill.v { color: var(--violet); border-color: rgba(167,139,250,0.38); background: rgba(167,139,250,0.09); }

  .wrap { max-width: 1520px; width: 100%; margin: 0 auto; padding: 14px 16px 28px; display: flex; flex-direction: column; gap: 14px; }

  .narrative-banner {
    background: linear-gradient(135deg, rgba(167,139,250,0.11), rgba(56,189,248,0.07));
    border: 1px solid rgba(167,139,250,0.28); border-radius: 10px;
    padding: 12px 15px; display: flex; align-items: flex-start; gap: 12px;
  }
  .narrative-icon { font-size: 18px; color: var(--violet); line-height: 1.2; flex: none; }
  .narrative-kicker { font: 700 10px/1 var(--mono); letter-spacing: 0.08em; text-transform: uppercase; color: var(--violet); margin-bottom: 4px; }
  .narrative-text { font-size: 13.5px; color: #F1F5F9; margin: 0; }
  .narrative-meta { margin-top: 6px; display: flex; flex-wrap: wrap; gap: 6px; }

  .gauges { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
  @media (max-width: 1020px) { .gauges { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  .gcard {
    background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
    padding: 11px 13px; display: flex; align-items: center; gap: 12px;
  }
  .ring { width: 44px; height: 44px; flex: none; }
  .g-lbl { font: 700 10px/1.1 var(--mono); text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); }
  .g-val { font: 700 17px/1.25 var(--sans); color: var(--text); margin-top: 2px; }
  .g-sub { font-size: 11px; color: var(--dim); margin-top: 1px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 240px; }

  .tabs { display: flex; gap: 6px; flex-wrap: wrap; border-bottom: 1px solid var(--line); padding-bottom: 8px; }
  .tab {
    padding: 6px 12px; border-radius: 7px; font-size: 12px; font-weight: 600;
    color: var(--muted); background: transparent; border: 1px solid transparent; cursor: pointer;
  }
  .tab:hover { color: var(--text); background: var(--surface); }
  .tab.active { color: #E0F2FE; background: rgba(56,189,248,0.12); border-color: rgba(56,189,248,0.38); }

  .grid-2 { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
  @media (max-width: 980px) { .grid-2 { grid-template-columns: 1fr; } }

  .card {
    background: var(--surface); border: 1px solid var(--line); border-radius: 10px;
    display: flex; flex-direction: column; min-height: 0;
  }
  .card-hdr {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 10px 13px; border-bottom: 1px solid var(--line);
  }
  .card-title { font: 700 11px/1 var(--mono); text-transform: uppercase; letter-spacing: 0.07em; color: #CBD5E1; display: flex; align-items: center; gap: 7px; }
  .card-body { padding: 11px 13px; display: flex; flex-direction: column; gap: 8px; max-height: 520px; overflow-y: auto; }
  .card-body.tall { max-height: 680px; }

  .row {
    background: var(--surface-2); border: 1px solid var(--line); border-radius: 8px;
    padding: 9px 11px; display: flex; flex-direction: column; gap: 4px;
  }
  .row-top { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .key-code { font: 600 11px/1.2 var(--mono); color: var(--cyan); }
  .row-text { font-size: 12.5px; color: #E2E8F0; word-break: break-word; font-family: var(--sans); }
  .row-mono { font: 11.5px/1.45 var(--mono); color: #CBD5E1; white-space: pre-wrap; word-break: break-word; }
  .row-meta { font: 10.5px/1.2 var(--mono); color: var(--dim); display: flex; gap: 10px; flex-wrap: wrap; }

  .bar-row { display: grid; grid-template-columns: 130px 1fr 56px; align-items: center; gap: 10px; font-size: 12px; }
  .bar-track { height: 7px; background: #161C29; border-radius: 999px; overflow: hidden; }
  .bar-fill { height: 100%; border-radius: 999px; background: var(--cyan); transition: width 220ms ease; }

  .search-bar { display: flex; gap: 8px; align-items: center; }
  .search-in {
    flex: 1; padding: 7px 10px; border-radius: 7px; border: 1px solid var(--line);
    background: #090B10; color: var(--text); font: 12px var(--sans); outline: none;
  }
  .search-in:focus { border-color: var(--cyan); }

  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 7px 9px; border-bottom: 1px solid var(--line); }
  th { font: 700 10px/1 var(--mono); text-transform: uppercase; color: var(--muted); position: sticky; top: 0; background: var(--surface); }
  td.mono { font-family: var(--mono); font-size: 11.5px; }
  .empty { color: var(--dim); font-style: italic; padding: 14px 4px; text-align: center; }
  .hidden { display: none !important; }
</style>
</head>
<body>
<div class="app">
  <div class="topbar">
    <div class="brand"><span class="brand-dot"></span>DREAMS · DAYDREAM · SLUMBER · AITHERSENSE</div>
    <div class="nav-links">
      <a class="nav-a" href="/">◈ Mission Control</a>
      <a class="nav-a" href="/brain">◈ 6-Pillars</a>
      <a class="nav-a active" href="/dreams">☾ Dreams &amp; Sense</a>
    </div>
    <span class="spacer"></span>
    <span class="pill" id="pPercep">PerceptionCore: --</span>
    <span class="pill" id="pCns">AitherCNS: --</span>
    <span class="pill" id="pUpdated">--</span>
    <button class="btn" id="btnAuto" title="Toggle 5s live refresh">● Live 5s</button>
    <button class="btn primary" id="btnRefresh">↻ Refresh</button>
  </div>

  <div class="wrap">
    <!-- Live Inner Narrative / Consciousness Banner -->
    <div class="narrative-banner">
      <div class="narrative-icon">☾</div>
      <div style="flex:1;min-width:0">
        <div class="narrative-kicker">LIVE INNER NARRATIVE · AITHERSENSE CONSCIOUSNESS SNAPSHOT</div>
        <p class="narrative-text" id="narrativeText">Connecting to PerceptionCore (:8096) &amp; local AitherMemory dream store…</p>
        <div class="narrative-meta" id="narrativeMeta"></div>
      </div>
    </div>

    <!-- 4 SVG Arc Gauges -->
    <div class="gauges">
      <div class="gcard">
        <svg class="ring" viewBox="0 0 44 44">
          <circle cx="22" cy="22" r="18" fill="none" stroke="#182235" stroke-width="4" />
          <circle id="arcDreams" cx="22" cy="22" r="18" fill="none" stroke="#A78BFA" stroke-width="4" stroke-linecap="round" stroke-dasharray="113.1" stroke-dashoffset="113.1" transform="rotate(-90 22 22)" />
        </svg>
        <div>
          <div class="g-lbl">CURATED DREAMS (AWM)</div>
          <div class="g-val" id="valDreams">--</div>
          <div class="g-sub" id="subDreams">loading ~/.aither/dream…</div>
        </div>
      </div>
      <div class="gcard">
        <svg class="ring" viewBox="0 0 44 44">
          <circle cx="22" cy="22" r="18" fill="none" stroke="#182235" stroke-width="4" />
          <circle id="arcAffect" cx="22" cy="22" r="18" fill="none" stroke="#38BDF8" stroke-width="4" stroke-linecap="round" stroke-dasharray="113.1" stroke-dashoffset="113.1" transform="rotate(-90 22 22)" />
        </svg>
        <div>
          <div class="g-lbl">AITHERSENSE AFFECT</div>
          <div class="g-val" id="valAffect">--</div>
          <div class="g-sub" id="subAffect">valence / confidence / openness</div>
        </div>
      </div>
      <div class="gcard">
        <svg class="ring" viewBox="0 0 44 44">
          <circle cx="22" cy="22" r="18" fill="none" stroke="#182235" stroke-width="4" />
          <circle id="arcPain" cx="22" cy="22" r="18" fill="none" stroke="#FB7185" stroke-width="4" stroke-linecap="round" stroke-dasharray="113.1" stroke-dashoffset="113.1" transform="rotate(-90 22 22)" />
        </svg>
        <div>
          <div class="g-lbl">PAIN &amp; REFLEX SIGNALS</div>
          <div class="g-val" id="valPain">--</div>
          <div class="g-sub" id="subPain">checking pain dashboard…</div>
        </div>
      </div>
      <div class="gcard">
        <svg class="ring" viewBox="0 0 44 44">
          <circle cx="22" cy="22" r="18" fill="none" stroke="#182235" stroke-width="4" />
          <circle id="arcCns" cx="22" cy="22" r="18" fill="none" stroke="#34D399" stroke-width="4" stroke-linecap="round" stroke-dasharray="113.1" stroke-dashoffset="113.1" transform="rotate(-90 22 22)" />
        </svg>
        <div>
          <div class="g-lbl">CNS WORLD-MODEL DREAMS</div>
          <div class="g-val" id="valCns">--</div>
          <div class="g-sub" id="subCns">probing :8194…</div>
        </div>
      </div>
    </div>

    <!-- Filter Tabs -->
    <div class="tabs" role="tablist">
      <button class="tab active" data-tab="overview">Overview</button>
      <button class="tab" data-tab="curated">Curated Dreams <span id="cntCurated"></span></button>
      <button class="tab" data-tab="daydream">Daydream &amp; InnerLife <span id="cntDaydream"></span></button>
      <button class="tab" data-tab="slumber">Slumber <span id="cntSlumber"></span></button>
      <button class="tab" data-tab="sense">AitherSense &amp; Pain <span id="cntPain"></span></button>
      <button class="tab" data-tab="worldmodel">World-Model CNS</button>
    </div>

    <!-- OVERVIEW -->
    <div id="view-overview" class="grid-2">
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">☾ PENDING DREAM CURATION QUEUE</span>
          <div style="display:flex;gap:6px;align-items:center">
            <span class="pill v" id="ovPendingBadge">0 pending</span>
            <button class="btn violet" id="btnApplyPending">Apply Pending</button>
          </div>
        </div>
        <div class="card-body" id="ovPendingList"></div>
      </div>

      <div class="card">
        <div class="card-hdr">
          <span class="card-title">✦ LIVE DAYDREAM &amp; INNERLIFE STREAM</span>
          <span class="pill" id="ovThoughtBadge">0 active</span>
        </div>
        <div class="card-body" id="ovThoughtsList"></div>
      </div>

      <div class="card">
        <div class="card-hdr">
          <span class="card-title">⚡ AITHERSENSE AFFECT &amp; PAIN SIGNALS</span>
          <span class="pill" id="ovPainBadge">--</span>
        </div>
        <div class="card-body" id="ovSenseBody"></div>
      </div>

      <div class="card">
        <div class="card-hdr">
          <span class="card-title">🌙 SLUMBER CONSOLIDATION THOUGHTS</span>
          <span class="pill" id="ovSlumberBadge">0 rows</span>
        </div>
        <div class="card-body" id="ovSlumberList"></div>
      </div>
    </div>

    <!-- CURATED DREAMS -->
    <div id="view-curated" class="hidden" style="display:flex;flex-direction:column;gap:12px">
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">☾ LAST NIGHTLY DREAM CYCLE &amp; PENDING PROPOSALS</span>
          <div style="display:flex;gap:6px;align-items:center">
            <span class="pill" id="dreamRunMeta">--</span>
            <button class="btn violet" id="btnApplyPending2">Apply Pending to AWM</button>
          </div>
        </div>
        <div class="card-body" id="curPendingList"></div>
      </div>

      <div class="card">
        <div class="card-hdr">
          <span class="card-title">◈ CURATED DREAM MEMORY BANK (AWM)</span>
          <span class="pill v" id="curBankMeta">--</span>
        </div>
        <div style="padding:10px 13px 0">
          <div class="search-bar">
            <input class="search-in" id="dreamSearch" placeholder="Search curated dream procedures, lessons, scopes, or keys…" />
          </div>
        </div>
        <div class="card-body tall" id="curBankList"></div>
      </div>

      <div class="card">
        <div class="card-hdr">
          <span class="card-title">⏱ NIGHTLY DREAM ARCHIVE (~/.aither/dream/)</span>
        </div>
        <div class="card-body" id="curHistoryList"></div>
      </div>
    </div>

    <!-- DAYDREAM & INNERLIFE -->
    <div id="view-daydream" class="hidden grid-2">
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">✦ ACTIVE DAYDREAMS &amp; MUSINGS (:8096/innerlife/thoughts)</span>
          <span class="pill" id="ddCount">--</span>
        </div>
        <div class="card-body tall" id="ddThoughts"></div>
      </div>
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">◎ CONSCIOUSNESS STATE &amp; REASONING MODIFIERS</span>
        </div>
        <div class="card-body tall" id="ddState"></div>
      </div>
    </div>

    <!-- SLUMBER -->
    <div id="view-slumber" class="hidden">
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">🌙 SLUMBER CONSOLIDATION STREAM (:8096/innerlife/slumber/thoughts)</span>
          <span class="pill v" id="slCount">--</span>
        </div>
        <div class="card-body tall" id="slList"></div>
      </div>
    </div>

    <!-- AITHERSENSE & PAIN -->
    <div id="view-sense" class="hidden grid-2">
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">⚡ GLOBAL &amp; PER-AGENT AFFECT STATE (:8096/affect)</span>
        </div>
        <div class="card-body tall" id="senseAffect"></div>
      </div>
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">▲ ACTIVE PAIN POINTS &amp; CIRCUIT SIGNALS (:8096/pain/dashboard)</span>
        </div>
        <div class="card-body tall" id="sensePain"></div>
      </div>
    </div>

    <!-- WORLD-MODEL CNS -->
    <div id="view-worldmodel" class="hidden grid-2">
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">🧠 AITHERCNS LATENT ROLLOUT (:8194/dream)</span>
          <a class="btn" id="lnkCnsView" href="https://127.0.0.1:8194/dream/view" target="_blank" rel="noreferrer">Open CNS View ↗</a>
        </div>
        <div class="card-body tall" id="wmCns"></div>
      </div>
      <div class="card">
        <div class="card-hdr">
          <span class="card-title">📈 PROSPECTOR TELEMETRY IMAGINATION (:8194/prospector/dream)</span>
          <a class="btn" id="lnkProspView" href="https://127.0.0.1:8194/prospector/view" target="_blank" rel="noreferrer">Open Prospector ↗</a>
        </div>
        <div class="card-body tall" id="wmProsp"></div>
      </div>
    </div>
  </div>
</div>

<script>
(() => {
  const $ = (id) => document.getElementById(id);
  let snap = null;
  let activeTab = "overview";
  let autoOn = true;
  let timer = null;

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }
  function setArc(id, frac) {
    const el = $(id);
    if (!el) return;
    const f = Math.max(0.03, Math.min(1, Number(frac) || 0));
    el.setAttribute("stroke-dashoffset", (113.1 * (1 - f)).toFixed(1));
  }
  function fmtTs(t) {
    if (!t) return "";
    if (typeof t === "number") return new Date(t * 1000).toLocaleString();
    const d = new Date(t);
    return isNaN(d.getTime()) ? String(t) : d.toLocaleTimeString();
  }
  function renderBar(label, val, max = 1, color = "#38BDF8") {
    const pct = Math.max(0, Math.min(100, ((Number(val) || 0) / max) * 100));
    return `<div class="bar-row"><span style="color:var(--muted)">${esc(label)}</span><div class="bar-track"><div class="bar-fill" style="width:${pct.toFixed(1)}%;background:${color}"></div></div><span class="mono" style="text-align:right;font-family:var(--mono);font-size:11px">${(Number(val) || 0).toFixed(3)}</span></div>`;
  }
  function renderProposalRow(p) {
    const sess = Array.isArray(p.sessions) ? p.sessions.length : 0;
    const ev = Array.isArray(p.evidence) ? p.evidence.join(", ") : "";
    return `<div class="row">
      <div class="row-top">
        <span class="pill v">${esc(p.kind || "dream")}</span>
        <span class="key-code">${esc(p.key || "")}</span>
        <span class="pill">${sess} sessions</span>
      </div>
      <div class="row-mono">${esc(p.value || "")}</div>
      ${ev ? `<div class="row-meta"><span>evidence: ${esc(ev)}</span></div>` : ""}
    </div>`;
  }
  function renderThoughtRow(t) {
    const colors = Array.isArray(t.emotional_color) ? t.emotional_color : [];
    const inten = Number(t.intensity || 0);
    return `<div class="row">
      <div class="row-top">
        <span class="pill ${colors.includes("pain") || colors.includes("anger") ? "bad" : "ok"}">${esc(t.thought_type || t.type || "musing")}</span>
        ${colors.map((c) => `<span class="pill">${esc(c)}</span>`).join("")}
        <span class="pill">intensity ${inten.toFixed(2)}</span>
        <span style="margin-left:auto;font:10.5px var(--mono);color:var(--dim)">${esc(fmtTs(t.timestamp))}</span>
      </div>
      <div class="row-text">${esc(t.content || t.text || "")}</div>
      ${t.trigger ? `<div class="row-meta"><span>trigger: ${esc(t.trigger)}</span></div>` : ""}
    </div>`;
  }

  function renderCuratedBank() {
    const q = ($("dreamSearch").value || "").trim().toLowerCase();
    const list = (snap?.dreams?.curated || []).filter((m) => {
      if (!q) return true;
      return (`${m.key} ${m.value} ${m.scope} ${m.kind}`).toLowerCase().includes(q);
    });
    if (!list.length) {
      $("curBankList").innerHTML = `<div class="empty">No matching curated dream memories.</div>`;
      return;
    }
    $("curBankList").innerHTML = list.map((m) => `
      <div class="row">
        <div class="row-top">
          <span class="pill v">${esc(m.kind)}</span>
          <span class="key-code">${esc(m.key)}</span>
          <span class="pill">${esc(m.scope)}</span>
          <span class="pill ok">hits: ${m.hits || 0}</span>
          <span style="margin-left:auto;font:10.5px var(--mono);color:var(--dim)">${esc(fmtTs(m.updated))}</span>
        </div>
        <div class="row-mono">${esc(m.value)}</div>
      </div>`).join("");
  }

  function render() {
    if (!snap) return;
    const d = snap.dreams || {};
    const s = snap.sense || {};
    const dd = snap.daydream || {};
    const sl = snap.slumber || {};
    const wm = snap.world_model || {};
    const srcs = snap.sources || {};

    // Status pills
    const pOn = srcs.perception_core?.online;
    $("pPercep").className = `pill ${pOn ? "ok" : "bad"}`;
    $("pPercep").textContent = `PerceptionCore: ${pOn ? "live" : "offline"}`;
    const cOn = srcs.aither_cns?.online;
    $("pCns").className = `pill ${cOn ? "ok" : "warn"}`;
    $("pCns").textContent = `AitherCNS: ${cOn ? "live" : "offline"}`;
    $("pUpdated").textContent = `${fmtTs(snap.ts)} · ${snap.elapsed_ms}ms`;

    // Inner narrative
    const cs = dd.consciousness || {};
    const af = s.affect || {};
    $("narrativeText").textContent = cs.inner_narrative || af.prompt_modifier || "No live inner narrative reported by PerceptionCore yet.";
    const domSens = Array.isArray(cs.dominant_sensations) ? cs.dominant_sensations.slice(0, 5) : [];
    $("narrativeMeta").innerHTML = [
      cs.mood ? `<span class="pill v">mood: ${esc(cs.mood)}</span>` : "",
      af.dominant_sensation ? `<span class="pill ${af.dominant_sensation === "pain" ? "bad" : "ok"}">dominant: ${esc(af.dominant_sensation)}</span>` : "",
      `<span class="pill">active thoughts: ${cs.active_thoughts_count ?? (dd.active_thoughts || []).length}</span>`,
      ...domSens.map(([name, score]) => `<span class="pill">${esc(name)} ${Number(score).toFixed(2)}</span>`),
    ].join("");

    // 4 Gauges
    const totalCur = d.curated_total || 0;
    const pendCnt = d.pending_count || 0;
    $("valDreams").textContent = `${totalCur} curated · ${pendCnt} pending`;
    $("subDreams").textContent = d.last_run ? `${d.last_run.sessions_read || 0} sessions · ${d.last_run.procedures_read || 0} procs scanned` : (d.db_error || "local awm store");
    setArc("arcDreams", Math.min(1, totalCur / 150));

    const val = Number(af.valence ?? 0);
    const conf = Number(af.confidence ?? 0);
    $("valAffect").textContent = cs.mood ? `${cs.mood} (${val.toFixed(2)})` : (af.dominant_sensation || "offline");
    $("subAffect").textContent = `val ${val.toFixed(2)} · conf ${conf.toFixed(2)} · open ${Number(af.openness || 0).toFixed(2)}`;
    setArc("arcAffect", Math.max(0.1, (val + 1) / 2));

    const pain = s.pain || {};
    const pScore = Number(pain.total_pain_score || 0);
    const pActive = Number(pain.active_pain_signals || 0);
    $("valPain").textContent = `${pain.pain_level || "none"} (${pScore.toFixed(2)})`;
    $("subPain").textContent = `${pActive} active signals · ${(af.active_sensation_count || 0)} sensations`;
    setArc("arcPain", Math.min(1, pScore / 4));

    const cnsH = wm.cns_health || {};
    const cnsD = wm.cns_dream || {};
    const prosp = wm.prospector || {};
    $("valCns").textContent = cnsH.cns_steps != null ? `${cnsH.cns_steps} steps` : "offline";
    $("subCns").textContent = prosp.features_total ? `${prosp.features_total} telemetry features · ${prosp.rollout_bins || 0} imagined bins` : (cnsD.modality ? `modality: ${cnsD.modality}` : "world model idle");
    setArc("arcCns", cOn ? 0.88 : 0.05);

    // Tab counts
    $("cntCurated").textContent = `(${totalCur}+${pendCnt})`;
    $("cntDaydream").textContent = `(${(dd.active_thoughts || []).length})`;
    $("cntSlumber").textContent = `(${(sl.thoughts || []).length})`;
    $("cntPain").textContent = `(${pActive})`;

    // Overview
    $("ovPendingBadge").textContent = `${pendCnt} pending`;
    const pendHtml = (d.pending || []).length
      ? (d.pending || []).map(renderProposalRow).join("")
      : `<div class="empty">No pending dream proposals waiting — all curated memories applied to AWM.</div>`;
    $("ovPendingList").innerHTML = pendHtml;
    $("curPendingList").innerHTML = pendHtml;
    $("btnApplyPending").disabled = pendCnt === 0;
    $("btnApplyPending2").disabled = pendCnt === 0;

    const thoughts = dd.active_thoughts || [];
    $("ovThoughtBadge").textContent = `${thoughts.length} active`;
    $("ddCount").textContent = `${thoughts.length} active thoughts`;
    const thHtml = thoughts.length ? thoughts.map(renderThoughtRow).join("") : `<div class="empty">No active daydream thoughts right now.</div>`;
    $("ovThoughtsList").innerHTML = thHtml;
    $("ddThoughts").innerHTML = thHtml;

    const slThoughts = sl.thoughts || [];
    $("ovSlumberBadge").textContent = `${slThoughts.length} thoughts`;
    $("slCount").textContent = `${slThoughts.length} slumber consolidation thoughts`;
    const slHtml = slThoughts.length ? slThoughts.map(renderThoughtRow).join("") : `<div class="empty">No slumber thoughts captured yet.</div>`;
    $("ovSlumberList").innerHTML = slHtml;
    $("slList").innerHTML = slHtml;

    // Overview Sense & Pain
    $("ovPainBadge").textContent = `${pain.pain_level || "clear"} · ${pActive} signals`;
    $("ovPainBadge").className = `pill ${pActive > 0 ? "bad" : "ok"}`;
    const painPts = Array.isArray(pain.top_pain_points) ? pain.top_pain_points : [];
    $("ovSenseBody").innerHTML = `
      ${renderBar("Valence", (val + 1) / 2, 1, "#38BDF8")}
      ${renderBar("Confidence", conf, 1, "#34D399")}
      ${renderBar("Openness", af.openness || 0, 1, "#A78BFA")}
      ${renderBar("Existential Depth", af.existential_depth || 0, 1, "#FBBF24")}
      <div style="margin-top:6px;font:700 10px var(--mono);color:var(--muted);text-transform:uppercase">TOP PAIN SIGNALS</div>
      ${painPts.length ? painPts.map((pt) => `
        <div class="row">
          <div class="row-top">
            <span class="pill bad">${esc(pt.category || "pain")} · sev ${Number(pt.severity || 0).toFixed(1)}</span>
            <span class="key-code">${esc(pt.id || "")}</span>
            <span class="pill">${esc(pt.source || "")}</span>
          </div>
          <div class="row-text">${esc(pt.message || "")}</div>
        </div>`).join("") : `<div class="empty">No active pain signals.</div>`}
    `;

    // Curated Dreams tab metadata + bank + archive
    if (d.last_run) {
      $("dreamRunMeta").textContent = `${d.last_run.run_id || ""} · ${d.last_run.scope || ""} · ${d.last_run.status || ""}`;
    }
    $("curBankMeta").textContent = `${totalCur} memories · ${Object.keys(d.scopes || {}).join(", ") || "aitherium:dream"}`;
    renderCuratedBank();
    $("curHistoryList").innerHTML = (d.history || []).length
      ? (d.history || []).map((h) => `
        <div class="row">
          <div class="row-top">
            <span class="pill ${h.kind === "applied" ? "ok" : "warn"}">${esc(h.kind)}</span>
            <span class="key-code">${esc(h.file)}</span>
            <span class="pill">${h.count} items</span>
            <span style="margin-left:auto;font:10.5px var(--mono);color:var(--dim)">${esc(fmtTs(h.mtime))}</span>
          </div>
          ${(h.sample || []).map((it) => `<div class="row-mono" style="font-size:11px;color:var(--muted)">• [${esc(it.kind)}] ${esc(it.value)}</div>`).join("")}
        </div>`).join("")
      : `<div class="empty">No historical dream runs in ~/.aither/dream yet.</div>`;

    // Daydream state
    const st = dd.state || {};
    const stAf = st.affect || {};
    $("ddState").innerHTML = `
      <div class="row">
        <div class="row-top"><span class="pill v">mood: ${esc(st.mood || cs.mood || "unknown")}</span><span class="pill">caution: ${Number(stAf.caution_level || 0).toFixed(2)}</span><span class="pill">creativity: ${Number(stAf.creativity_boost || 0).toFixed(2)}</span></div>
        <div class="row-text">${esc(cs.inner_narrative || "")}</div>
      </div>
      ${Array.isArray(stAf.reasoning_modifiers) && stAf.reasoning_modifiers.length ? `
        <div class="row">
          <div class="card-title">REASONING MODIFIERS</div>
          ${stAf.reasoning_modifiers.map((m) => `<div class="row-text">• ${esc(m)}</div>`).join("")}
        </div>` : ""}
      ${af.prompt_modifier ? `
        <div class="row">
          <div class="card-title">LIVE AFFECT PROMPT MODIFIER</div>
          <div class="row-mono">${esc(af.prompt_modifier)}</div>
        </div>` : ""}
      <div class="row">
        <div class="card-title">RECENT THOUGHTS (${(st.recent_thoughts || []).length})</div>
        ${(st.recent_thoughts || []).slice(0, 12).map((rt) => `<div class="row-text">• <span class="pill">${esc(rt.type || "musing")}</span> ${esc(rt.content || "")}</div>`).join("") || '<div class="empty">None</div>'}
      </div>
    `;

    // Sense & Pain full tab
    const agents = s.agents_affect || {};
    $("senseAffect").innerHTML = `
      <div class="row">
        <div class="card-title">GLOBAL AITHERSENSE VECTOR</div>
        ${renderBar("Valence (-1..+1)", (val + 1) / 2, 1, "#38BDF8")}
        ${renderBar("Arousal", af.arousal || 0, 1, "#FBBF24")}
        ${renderBar("Confidence", conf, 1, "#34D399")}
        ${renderBar("Openness", af.openness || 0, 1, "#A78BFA")}
        ${renderBar("Existential Depth", af.existential_depth || 0, 1, "#F472B6")}
      </div>
      <div class="card-title" style="margin-top:6px">PER-AGENT AFFECT (${Object.keys(agents).length})</div>
      ${Object.values(agents).map((ag) => `
        <div class="row">
          <div class="row-top">
            <span class="key-code">${esc(ag.agent_id)}</span>
            <span class="pill v">${esc(ag.mood || "neutral")}</span>
            <span class="pill">${esc(ag.source || "live")}</span>
            <span class="pill">val ${Number(ag.valence || 0).toFixed(2)} · conf ${Number(ag.confidence || 0).toFixed(2)}</span>
          </div>
        </div>`).join("") || `<div class="empty">No per-agent affect records.</div>`}
    `;
    const cats = pain.category_scores || {};
    $("sensePain").innerHTML = `
      <div class="row">
        <div class="row-top">
          <span class="pill ${pActive > 0 ? "bad" : "ok"}">pain level: ${esc(pain.pain_level || "none")}</span>
          <span class="pill">score: ${pScore.toFixed(3)}</span>
          <span class="pill">${pActive} active signals</span>
        </div>
        ${Object.entries(cats).map(([k, v]) => renderBar(k, v, 3, "#FB7185")).join("")}
      </div>
      ${painPts.map((pt) => `
        <div class="row">
          <div class="row-top">
            <span class="pill bad">${esc(pt.category || "")} · sev ${Number(pt.severity || 0).toFixed(2)}</span>
            <span class="key-code">${esc(pt.id || "")}</span>
            <span class="pill">${esc(pt.source || "")}</span>
          </div>
          <div class="row-text">${esc(pt.message || "")}</div>
        </div>`).join("") || `<div class="empty">No active pain points.</div>`}
    `;

    // World Model tab
    if (srcs.aither_cns?.dream_view_url) $("lnkCnsView").href = srcs.aither_cns.dream_view_url;
    if (srcs.aither_cns?.prospector_view_url) $("lnkProspView").href = srcs.aither_cns.prospector_view_url;
    const labels = Array.isArray(cnsD.labels) ? cnsD.labels : [];
    const frames = Array.isArray(cnsD.frames) ? cnsD.frames : [];
    $("wmCns").innerHTML = cOn ? `
      <div class="row">
        <div class="row-top">
          <span class="pill ok">cns_steps: ${cnsH.cns_steps ?? 0}</span>
          <span class="pill">device: ${esc(cnsH.device || "cpu")}</span>
          ${cnsD.beats_copy_last != null ? `<span class="pill ${cnsD.beats_copy_last ? "ok" : "warn"}">${cnsD.beats_copy_last ? "BEATS copy-last" : "training vs copy-last"}</span>` : ""}
        </div>
        <div class="row-meta">
          <span>modality: ${esc(cnsD.modality || "telemetry")}</span>
          <span>imagined frames: ${frames.length}</span>
          <span>labels: ${labels.length}</span>
          ${cnsD.model_mse != null ? `<span>model MSE: ${Number(cnsD.model_mse).toFixed(4)} vs copy-last ${Number(cnsD.copy_last_mse || 0).toFixed(4)}</span>` : ""}
        </div>
      </div>
      ${labels.length && frames.length ? `
        <table><thead><tr><th>Feature</th><th>Step 1</th><th>Final Step (${frames.length})</th></tr></thead><tbody>
        ${labels.slice(0, 24).map((lbl, idx) => `<tr><td class="mono">${esc(lbl)}</td><td class="mono">${Number(frames[0]?.[idx] ?? 0).toFixed(3)}</td><td class="mono">${Number(frames[frames.length - 1]?.[idx] ?? 0).toFixed(3)}</td></tr>`).join("")}
        </tbody></table>` : `<div class="empty">CNS running — waiting for telemetry dream frames.</div>`}
    ` : `<div class="empty">AitherCNS (:8194) offline.</div>`;

    const pRows = Array.isArray(prosp.rows) ? prosp.rows : [];
    const pCross = Array.isArray(prosp.crossings) ? prosp.crossings : [];
    $("wmProsp").innerHTML = pRows.length ? `
      <div class="row">
        <div class="row-top">
          <span class="pill ok">${prosp.features_total || pRows.length} features</span>
          <span class="pill">${prosp.history_bins || 0} history bins</span>
          <span class="pill v">${prosp.rollout_bins || 0} imagined bins</span>
          ${prosp.beats_copy_last != null ? `<span class="pill ${prosp.beats_copy_last ? "ok" : "warn"}">${prosp.beats_copy_last ? "BEATS copy-last" : "warming up"}</span>` : ""}
        </div>
        ${pCross.length ? pCross.map((c) => `<div class="row-text">▲ Forecast crossing: <b>${esc(c.key)}</b> ${esc(c.current)} → ${esc(c.predicted)} (~${Math.round((c.eta_s || 0) / 60)}m)</div>`).join("") : ""}
      </div>
      <table><thead><tr><th>Metric</th><th>Now</th><th>Imagined (+${prosp.rollout_bins || 0} bins)</th></tr></thead><tbody>
      ${pRows.map((r) => {
        const now = (r.history || [])[r.history.length - 1];
        const fut = (r.rollout || [])[r.rollout.length - 1];
        return `<tr><td class="mono">${esc(r.key)}</td><td class="mono">${now != null ? Number(now).toFixed(3) : "--"}</td><td class="mono" style="color:var(--cyan)">${fut != null ? Number(fut).toFixed(3) : "--"}</td></tr>`;
      }).join("")}
      </tbody></table>
    ` : `<div class="empty">Prospector dream rollout not available yet.</div>`;
  }

  async function refresh() {
    try {
      const r = await fetch("/api/dreams", { cache: "no-store" });
      if (r.ok) {
        snap = await r.json();
        render();
      }
    } catch (e) {
      $("narrativeText").textContent = "Failed to fetch /api/dreams: " + e;
    }
  }

  async function applyPending() {
    for (const id of ["btnApplyPending", "btnApplyPending2"]) {
      const b = $(id); if (b) { b.disabled = true; b.textContent = "Applying…"; }
    }
    try {
      const r = await fetch("/api/dreams/apply", { method: "POST" });
      const j = await r.json();
      if (!j.ok) alert("Apply failed: " + (j.error || j.stderr || "unknown error"));
    } finally {
      for (const id of ["btnApplyPending", "btnApplyPending2"]) {
        const b = $(id); if (b) { b.textContent = id === "btnApplyPending" ? "Apply Pending" : "Apply Pending to AWM"; }
      }
      await refresh();
    }
  }

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeTab = btn.dataset.tab;
      document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b === btn));
      ["overview", "curated", "daydream", "slumber", "sense", "worldmodel"].forEach((k) => {
        const el = $("view-" + k);
        if (!el) return;
        el.classList.toggle("hidden", k !== activeTab);
        if (k === "curated") el.style.display = k === activeTab ? "flex" : "";
      });
    });
  });

  $("dreamSearch").addEventListener("input", renderCuratedBank);
  $("btnRefresh").addEventListener("click", refresh);
  $("btnApplyPending").addEventListener("click", applyPending);
  $("btnApplyPending2").addEventListener("click", applyPending);
  $("btnAuto").addEventListener("click", () => {
    autoOn = !autoOn;
    $("btnAuto").textContent = autoOn ? "● Live 5s" : "○ Paused";
  });

  refresh();
  timer = setInterval(() => { if (autoOn && !document.hidden) refresh(); }, 5000);
})();
</script>
</body>
</html>
"""
