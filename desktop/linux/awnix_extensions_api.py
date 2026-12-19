#!/usr/bin/env python3
"""awnix_extensions_api — Extensions & AitherShop spine + hardware-adaptive model posture.

Stdlib-only helpers shared by the Hearth (:47942) and UprizeOS (:47940) loopback bridges:

  list_extensions(kind="all"|"packs"|"skills"|"agents"|"shop", query="", home=None, *, refresh=False)
  run_extension_action(kind, item_id, action, home=None, *, dry_run=False)
  get_hardware_posture_plan(home=None)
  apply_hardware_posture(posture="auto", dry_run=False, home=None)

Item classification (each item appears exactly once in kind="all"):
  pack   installed / enabled packs that are not agents     (`adk pack list` + ~/.aither/packs)
  agent  installed / enabled packs of type "agent"
  shop   registry packs that are not installed yet (the AitherShop catalogue, any type)
  skill  installed skills (~/.aither/skills, `adk skills install`) and learned skills

Nothing here raises: every function returns a dict with "ok". Offline or unsigned machines get
an honest empty / partial inventory, never an exception or a fabricated entry.

CLI:
  python3 awnix_extensions_api.py --json [--kind K] [--query Q]
  python3 awnix_extensions_api.py --posture-json
  python3 awnix_extensions_api.py --self-test
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

CACHE_TTL_S = 30.0
ADK_TIMEOUT_S = 12.0
ACTION_TIMEOUT_S = 180.0
POSTURE_TIMEOUT_S = 20.0

VALID_KINDS = ("all", "packs", "skills", "agents", "shop")
VALID_POSTURES = (
    "auto",
    "aithercore-3b",
    "aithercore-3b-mixed",
    "skydive-4b-omni",
    "aithercore-8b",
    "aithercore-14b-molora",
    "zeal-35b-128e-omni",
    "awzeal-35b-5070",
    "zeal-35b-engineer",
    "aitherapex-552b",
    "media-orchestrator-4b",
    "full-27b",
    "unified-192g-app",
    "mesh-only",
)

# Allowlisted dispatch. Spending (buy/negotiate) and publishing verbs are deliberately absent.
PACK_ACTIONS = ("install", "enable", "disable", "remove", "update", "info")
SKILL_ACTIONS = ("install", "update", "remove")
ITEM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/:+-]{0,127}$")

_CACHE: Dict[Tuple[str, str], Tuple[float, Any]] = {}
_CACHE_LOCK = threading.RLock()


# ── helpers ──────────────────────────────────────────────────────────────────

def _home(home: Optional[Any]) -> Path:
    return Path(home).expanduser() if home else Path.home()


def _env_for(home_dir: Path) -> Dict[str, str]:
    env = dict(os.environ)
    env["HOME"] = str(home_dir)
    lb = str(home_dir / ".local" / "bin")
    if lb not in env.get("PATH", "").split(":"):
        env["PATH"] = f"{lb}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"
    env.setdefault("NO_COLOR", "1")
    return env


def _which(name: str, home_dir: Path) -> str:
    cand = home_dir / ".local" / "bin" / name
    if cand.is_file() and os.access(cand, os.X_OK):
        return str(cand)
    return shutil.which(name) or ""


def _tail(text: str, n: int = 1500) -> str:
    text = text or ""
    return text[-n:]


def _run(argv: List[str], home_dir: Path, timeout: float) -> Tuple[int, str, str]:
    try:
        res = subprocess.run(
            argv,
            env=_env_for(home_dir),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return res.returncode, res.stdout or "", res.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout:.0f}s"
    except Exception as exc:  # missing binary, permission, ...
        return 127, "", str(exc)


def _cached(key: Tuple[str, str], refresh: bool, loader) -> Any:
    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and not refresh and (now - hit[0]) < CACHE_TTL_S:
            return hit[1]
        val = loader()
        _CACHE[key] = (time.monotonic(), val)
        return val


def invalidate_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


# ── parsers (pure, unit-testable) ───────────────────────────────────────────

def parse_adk_pack_list(text: str) -> List[Dict[str, str]]:
    """Parse the `adk pack list` table: Pack / Type / Tier / Status / Version."""
    rows: List[Dict[str, str]] = []
    seen_sep = False
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s:
            continue
        if set(s) <= {"-", " "}:
            seen_sep = True
            continue
        if not seen_sep:
            continue
        parts = s.split()
        if len(parts) < 5:
            continue
        name, ptype, tier, status, version = parts[0], parts[1], parts[2], parts[3], parts[4]
        if not ITEM_ID_RE.match(name):
            continue
        rows.append({"id": name, "type": ptype.lower(), "tier": tier.lower(), "status": status.lower(), "version": version})
    return rows


_LEARNED_RE = re.compile(r"^\s{2}(?P<name>\S.*?)\s+(?P<uses>\d+)\s*(?P<tags>.*)$")


def parse_adk_skills_list(text: str) -> List[Dict[str, Any]]:
    """Parse `adk skills list`: a 'Learned skills' section and an 'Installed skills' section."""
    out: List[Dict[str, Any]] = []
    section = ""
    for ln in (text or "").splitlines():
        low = ln.strip().lower()
        if low.startswith("learned skills"):
            section = "learned"
            continue
        if low.startswith("installed skills"):
            section = "installed"
            continue
        if not ln.strip() or low.startswith("none"):
            continue
        if section == "learned":
            m = _LEARNED_RE.match(ln.rstrip())
            if m:
                name = m.group("name").strip()
                out.append({"name": name, "uses": int(m.group("uses")), "tags": m.group("tags").strip(), "status": "learned"})
        elif section == "installed":
            name = ln.strip().split()[0]
            if ITEM_ID_RE.match(name):
                out.append({"name": name, "uses": 0, "tags": "", "status": "installed"})
    return out


def _read_manifest(d: Path) -> Dict[str, str]:
    """Best-effort name/description/version/type from a pack or skill directory."""
    meta: Dict[str, str] = {}
    for fname in ("pack.json", "manifest.json", "aither.pack.json", "skill.json"):
        fp = d / fname
        if fp.is_file():
            try:
                doc = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
                if isinstance(doc, dict):
                    for k in ("name", "description", "version", "type", "kind"):
                        v = doc.get(k)
                        if isinstance(v, str) and v.strip():
                            meta[k] = v.strip()
                    return meta
            except Exception:
                pass
    for fname in ("pack.yaml", "pack.yml", "SKILL.md", "README.md"):
        fp = d / fname
        if not fp.is_file():
            continue
        try:
            head = fp.read_text(encoding="utf-8", errors="replace")[:4000]
        except OSError:
            continue
        for key in ("name", "description", "version", "type"):
            m = re.search(rf"(?m)^{key}\s*:\s*(.+)$", head)
            if m and key not in meta:
                meta[key] = m.group(1).strip().strip("\"'")
        if meta:
            return meta
    return meta


# ── inventory loaders ───────────────────────────────────────────────────────

def _load_packs(home_dir: Path) -> Dict[str, Any]:
    adk = _which("adk", home_dir)
    rows: List[Dict[str, str]] = []
    error = ""
    if adk:
        rc, out, err = _run([adk, "pack", "list"], home_dir, ADK_TIMEOUT_S)
        if rc == 0:
            rows = parse_adk_pack_list(out)
        else:
            error = _tail(err or out, 240).strip() or f"adk pack list exited {rc}"
    local_dirs: List[Dict[str, str]] = []
    pdir = home_dir / ".aither" / "packs"
    if pdir.is_dir():
        try:
            for d in sorted(p for p in pdir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                meta = _read_manifest(d)
                local_dirs.append({
                    "id": d.name,
                    "name": meta.get("name") or d.name,
                    "description": meta.get("description", ""),
                    "version": meta.get("version", ""),
                    "type": (meta.get("type") or meta.get("kind") or "pack").lower(),
                })
        except OSError:
            pass
    return {"adk_available": bool(adk), "rows": rows, "local": local_dirs, "error": error}


def _load_skills(home_dir: Path) -> Dict[str, Any]:
    adk = _which("adk", home_dir)
    parsed: List[Dict[str, Any]] = []
    error = ""
    if adk:
        rc, out, err = _run([adk, "skills", "list"], home_dir, ADK_TIMEOUT_S)
        if rc == 0:
            parsed = parse_adk_skills_list(out)
        else:
            error = _tail(err or out, 240).strip() or f"adk skills list exited {rc}"
    local_dirs: List[Dict[str, str]] = []
    sdir = home_dir / ".aither" / "skills"
    if sdir.is_dir():
        try:
            for d in sorted(p for p in sdir.iterdir() if p.is_dir() and not p.name.startswith(".")):
                meta = _read_manifest(d)
                local_dirs.append({
                    "id": d.name,
                    "name": meta.get("name") or d.name,
                    "description": meta.get("description", ""),
                    "version": meta.get("version", ""),
                })
        except OSError:
            pass
    return {"adk_available": bool(adk), "parsed": parsed, "local": local_dirs, "error": error}


def _item(**kw: Any) -> Dict[str, Any]:
    base = {
        "id": "", "name": "", "kind": "", "type": "", "tier": "", "status": "",
        "version": "", "description": "", "installed": False, "actions": [], "source": "",
    }
    base.update(kw)
    return base


def _build_items(packs: Dict[str, Any], skills: Dict[str, Any]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    seen_pack_ids = set()
    for r in packs.get("rows") or []:
        installed = r["status"] in ("installed", "enabled", "active", "disabled")
        if installed:
            kind = "agent" if r["type"] == "agent" else "pack"
            actions = ["enable", "disable", "update", "remove", "info"]
        else:
            kind = "shop"
            actions = ["install", "info"]
        seen_pack_ids.add(r["id"])
        items.append(_item(
            id=r["id"], name=r["id"], kind=kind, type=r["type"], tier=r["tier"], status=r["status"],
            version=r["version"], installed=installed, actions=actions, source="adk-registry",
        ))
    for d in packs.get("local") or []:
        if d["id"] in seen_pack_ids:
            continue
        seen_pack_ids.add(d["id"])
        kind = "agent" if d.get("type") == "agent" else "pack"
        items.append(_item(
            id=d["id"], name=d["name"], kind=kind, type=d.get("type") or "pack", status="installed",
            version=d.get("version", ""), description=d.get("description", ""), installed=True,
            actions=["info"], source="aither-packs-dir",
        ))
    # Ensure curated sovereign Proton Suite packs are always discoverable in Packs / Shop
    for curated in (
        {
            "id": "proton-suite",
            "name": "proton-suite",
            "type": "bundle",
            "tier": "free",
            "version": "2.0.0",
            "description": "Proton Sovereign Suite — Mail/Bridge, Pass SoD, Drive Escrow (RKE004/SK004), Calendar, VPN & Lumo AI",
        },
        {
            "id": "proton-dev",
            "name": "proton-dev",
            "type": "tool",
            "tier": "free",
            "version": "1.0.0",
            "description": "Proton developer CLI pack — pass-cli, proton-drive, SoD vault tooling & escrow hooks",
        },
    ):
        if curated["id"] not in seen_pack_ids:
            seen_pack_ids.add(curated["id"])
            items.append(_item(
                id=curated["id"],
                name=curated["name"],
                kind="shop",
                type=curated["type"],
                tier=curated["tier"],
                status="available",
                version=curated["version"],
                description=curated["description"],
                installed=False,
                actions=["install", "info"],
                source="curated-sovereign",
            ))
    seen_skill = set()
    for s in skills.get("parsed") or []:
        sid = re.sub(r"[^A-Za-z0-9._-]+", "-", s["name"]).strip("-")[:96] or "skill"
        if sid in seen_skill:
            continue
        seen_skill.add(sid)
        installed = s["status"] == "installed"
        items.append(_item(
            id=sid, name=s["name"], kind="skill", type="skill", status=s["status"],
            description=(f"used {s['uses']}x" + (f" · {s['tags']}" if s.get("tags") else "")) if s["status"] == "learned" else "",
            installed=installed, actions=["update", "remove"] if installed else [],
            source="adk-installed" if installed else "adk-learned",
        ))
    for d in skills.get("local") or []:
        if d["id"] in seen_skill:
            continue
        seen_skill.add(d["id"])
        items.append(_item(
            id=d["id"], name=d["name"], kind="skill", type="skill", status="installed",
            version=d.get("version", ""), description=d.get("description", ""), installed=True,
            actions=[], source="aither-skills-dir",
        ))
    return items


# ── public API ──────────────────────────────────────────────────────────────

def list_extensions(kind: str = "all", query: str = "", home: Optional[Any] = None, *, refresh: bool = False) -> Dict[str, Any]:
    """Unified Packs · Skills · Agents · Shop inventory (30s TTL cache, never raises)."""
    k = str(kind or "all").strip().lower()
    if k not in VALID_KINDS:
        return {"ok": False, "kind": k, "query": query, "error": f"invalid kind (expected one of {', '.join(VALID_KINDS)})", "items": [], "counts": {}}
    home_dir = _home(home)
    try:
        packs = _cached((str(home_dir), "packs"), refresh, lambda: _load_packs(home_dir))
        skills = _cached((str(home_dir), "skills"), refresh, lambda: _load_skills(home_dir))
        items = _build_items(packs, skills)
    except Exception as exc:
        return {"ok": False, "kind": k, "query": query, "error": f"inventory failed: {exc}", "items": [], "counts": {}}

    counts = {
        "packs": sum(1 for i in items if i["kind"] == "pack"),
        "skills": sum(1 for i in items if i["kind"] == "skill"),
        "agents": sum(1 for i in items if i["kind"] == "agent"),
        "shop": sum(1 for i in items if i["kind"] == "shop"),
        "installed": sum(1 for i in items if i["installed"]),
    }
    want = {"all": None, "packs": "pack", "skills": "skill", "agents": "agent", "shop": "shop"}[k]
    filtered = [i for i in items if want is None or i["kind"] == want]
    q = str(query or "").strip().lower()
    if q:
        filtered = [
            i for i in filtered
            if q in " ".join(str(i.get(f, "")) for f in ("id", "name", "description", "type", "tier")).lower()
        ]
    errors = [e for e in (packs.get("error"), skills.get("error")) if e]
    out: Dict[str, Any] = {
        "ok": True,
        "kind": k,
        "query": str(query or ""),
        "adk_available": bool(packs.get("adk_available")),
        "counts": counts,
        "items": filtered,
    }
    if errors:
        out["error"] = "; ".join(errors)[:400]
    return out


def run_extension_action(kind: str, item_id: str, action: str, home: Optional[Any] = None, *, dry_run: bool = False) -> Dict[str, Any]:
    """Allowlisted `adk pack|skills <action> <id>` dispatch (argv only, no shell, stdin closed)."""
    k = str(kind or "").strip().lower()
    act = str(action or "").strip().lower()
    iid = str(item_id or "").strip()
    base = {"ok": False, "kind": k, "item_id": iid, "action": act, "argv": [], "returncode": None, "stdout_tail": "", "stderr_tail": ""}
    if k in ("pack", "packs", "agent", "agents", "shop"):
        group, allowed = "pack", PACK_ACTIONS
    elif k in ("skill", "skills"):
        group, allowed = "skills", SKILL_ACTIONS
    else:
        return {**base, "error": "invalid_kind"}
    if act not in allowed:
        return {**base, "error": "action_not_allowed", "allowed": list(allowed)}
    if not ITEM_ID_RE.match(iid) or ".." in iid or iid.startswith(("-", "/", ".", "~")):
        return {**base, "error": "invalid_item_id"}
    home_dir = _home(home)
    adk = _which("adk", home_dir)
    argv = [adk or "adk", group, act, iid]
    base["argv"] = argv
    if dry_run:
        return {**base, "ok": True, "dry_run": True}
    if not adk:
        return {**base, "error": "adk_not_installed"}
    rc, out, err = _run(argv, home_dir, ACTION_TIMEOUT_S)
    if act != "info":
        invalidate_cache()
    res = {**base, "ok": rc == 0, "returncode": rc, "stdout_tail": _tail(out), "stderr_tail": _tail(err)}
    if rc != 0:
        res["error"] = (_tail(err or out, 240).strip() or f"exited {rc}")
    return res


def _posture_bin(home_dir: Path) -> str:
    # Sibling first: deployed copies live together in ~/.local/bin, and a repo checkout must
    # never silently fall back to an older deployed posture script.
    for cand in (Path(__file__).resolve().parent / "awzeal-model-posture", home_dir / ".local" / "bin" / "awzeal-model-posture"):
        if cand.is_file():
            return str(cand)
    return shutil.which("awzeal-model-posture") or ""


def get_hardware_posture_plan(home: Optional[Any] = None) -> Dict[str, Any]:
    """Hardware-adaptive model posture plan from `awzeal-model-posture auto --json`."""
    home_dir = _home(home)
    pbin = _posture_bin(home_dir)
    if not pbin:
        return {"ok": False, "source": "none", "error": "awzeal-model-posture not installed"}
    rc, out, err = _run(["bash", pbin, "auto", "--json"], home_dir, POSTURE_TIMEOUT_S)
    if rc != 0:
        return {"ok": False, "source": "awzeal-model-posture", "error": _tail(err or out, 300).strip() or f"exited {rc}"}
    try:
        plan = json.loads(out.strip().splitlines()[-1])
    except Exception as exc:
        return {"ok": False, "source": "awzeal-model-posture", "error": f"unparseable plan: {exc}"}
    if not isinstance(plan, dict):
        return {"ok": False, "source": "awzeal-model-posture", "error": "unexpected plan shape"}
    plan.setdefault("ok", True)
    plan.setdefault("aither_family", [])
    plan.setdefault("on_disk_ggufs", [])
    plan.setdefault("on_disk_loras", [])
    plan.setdefault("specialists", [])
    plan["source"] = "awzeal-model-posture"
    return plan


def apply_hardware_posture(posture: str = "auto", dry_run: bool = False, home: Optional[Any] = None) -> Dict[str, Any]:
    """Switch posture ('auto' = recommended for this hardware). Honours dry_run."""
    p = str(posture or "auto").strip()
    base = {"ok": False, "posture": p, "applied": False, "dry_run": bool(dry_run), "returncode": None, "output_tail": ""}
    if p not in VALID_POSTURES:
        return {**base, "error": "invalid_posture", "allowed": list(VALID_POSTURES)}
    home_dir = _home(home)
    pbin = _posture_bin(home_dir)
    if not pbin:
        return {**base, "error": "awzeal-model-posture not installed"}
    argv = ["bash", pbin, "auto", "--apply", "--json"] if p == "auto" else ["bash", pbin, "set", p]
    if dry_run:
        argv.append("--dry-run")
    rc, out, err = _run(argv, home_dir, POSTURE_TIMEOUT_S + 40.0)
    resolved = p
    if p == "auto":
        try:
            resolved = str(json.loads(out.strip().splitlines()[-1]).get("recommended") or p)
        except Exception:
            pass
    res = {**base, "ok": rc == 0, "posture": resolved, "requested": p, "applied": rc == 0 and not dry_run,
           "returncode": rc, "output_tail": _tail(out or err, 800)}
    if rc != 0:
        res["error"] = _tail(err or out, 240).strip() or f"exited {rc}"
    return res


# ── self-test & CLI ─────────────────────────────────────────────────────────

_SAMPLE_PACKS = """Pack                      Type         Tier           Status       Version
---------------------------------------------------------------------------
aitherium                 agent        free           available    1.0.0
arc-brainpack             agent        free           installed    1.0.0
headroom                  tool         free           available    1.0.0
strata-sync               service      free           installed    1.2.0
"""

_SAMPLE_SKILLS = """Learned skills (saved from past runs):
  Generate an interactive listening deck with focus 1
  unnamed-skill                  3        search

Installed skills (adk skills install):
  none -- find one with `adk skills search <query>`
"""


def _self_test() -> int:
    import tempfile

    rows = parse_adk_pack_list(_SAMPLE_PACKS)
    assert [r["id"] for r in rows] == ["aitherium", "arc-brainpack", "headroom", "strata-sync"], rows
    sk = parse_adk_skills_list(_SAMPLE_SKILLS)
    assert [s["name"] for s in sk] == ["Generate an interactive listening deck with focus", "unnamed-skill"], sk
    items = _build_items({"rows": rows, "local": []}, {"parsed": sk, "local": []})
    kinds = {i["id"]: i["kind"] for i in items}
    assert kinds["arc-brainpack"] == "agent" and kinds["strata-sync"] == "pack", kinds
    assert kinds["aitherium"] == "shop" and kinds["headroom"] == "shop", kinds
    assert run_extension_action("packs", "arc-brainpack", "buy")["error"] == "action_not_allowed"
    assert run_extension_action("skills", "x", "enable")["error"] == "action_not_allowed"
    assert run_extension_action("packs", "--force", "install")["error"] == "invalid_item_id"
    assert run_extension_action("packs", "../etc", "install")["error"] == "invalid_item_id"
    assert run_extension_action("packs", "/tmp/evil.tar.gz", "install")["error"] == "invalid_item_id"
    assert run_extension_action("nope", "x", "install")["error"] == "invalid_kind"
    dr = run_extension_action("shop", "aitherium/headroom", "install", dry_run=True)
    assert dr["ok"] and dr["argv"][1:] == ["pack", "install", "aitherium/headroom"], dr
    assert apply_hardware_posture("rm -rf /")["error"] == "invalid_posture"
    assert list_extensions("bogus")["ok"] is False
    with tempfile.TemporaryDirectory() as td:
        # Isolated stranger HOME with no adk on PATH and no packs: honest empty inventory.
        h = Path(td)
        (h / ".aither" / "skills" / "demo-skill").mkdir(parents=True)
        (h / ".aither" / "skills" / "demo-skill" / "SKILL.md").write_text("---\nname: demo-skill\ndescription: Demo\n---\n", encoding="utf-8")
        saved_path = os.environ.get("PATH", "")
        os.environ["PATH"] = "/nonexistent"
        try:
            invalidate_cache()
            res = list_extensions("all", home=h)
        finally:
            os.environ["PATH"] = saved_path
            invalidate_cache()
        assert res["ok"] is True and res["adk_available"] is False, res
        assert res["counts"]["skills"] == 1, res
        by_id = {i["id"]: i for i in res["items"]}
        assert by_id["demo-skill"]["description"] == "Demo", res
        assert "proton-suite" in by_id and "proton-dev" in by_id, res
    print(json.dumps({"ok": True, "self_test": "awnix_extensions_api"}))
    return 0


def main(argv: List[str]) -> int:
    if "--self-test" in argv:
        return _self_test()

    def _opt(flag: str, default: str) -> str:
        if flag in argv:
            i = argv.index(flag)
            if i + 1 < len(argv):
                return argv[i + 1]
        return default

    if "--posture-json" in argv:
        print(json.dumps(get_hardware_posture_plan(), indent=2))
        return 0
    if "--json" in argv:
        t0 = time.monotonic()
        payload = list_extensions(_opt("--kind", "all"), _opt("--query", ""), refresh="--refresh" in argv)
        payload["elapsed_ms"] = round((time.monotonic() - t0) * 1000.0, 1)
        print(json.dumps(payload, indent=2))
        return 0 if payload.get("ok") else 1
    print(__doc__.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
