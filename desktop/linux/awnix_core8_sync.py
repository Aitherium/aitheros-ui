#!/usr/bin/env python3
"""awnix_core8_sync.py — Unified Core-8 Local-First Sync & Company Brain Ontology Engine.

Connects AitherOne (:8224), AitherStrata / ~/AitherDrive (:9445), AitherNexus (:8225),
Calendar (awnix_calendar_store.py), AitherMail (:8205), and awshare/awseal/awnest
with zero cloud account required (LAN/Mesh-first, optional cloud mirror metadata).

Pure Python 3 stdlib, cross-platform (zero POSIX-only imports).

CLI:
    python3 awnix_core8_sync.py status [--json]
    python3 awnix_core8_sync.py mirror [--json]
    python3 awnix_core8_sync.py ingest [--force] [--json]
    python3 awnix_core8_sync.py bundle [--out-dir DIR] [--no-seal] [--json]
    python3 awnix_core8_sync.py apply <bundle_path> --target <dir> [--json]
    python3 awnix_core8_sync.py sync-all [--force] [--bundle] [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

# ── Defaults (resolved dynamically so HOME/env overrides work cleanly in tests) ──

INDEXABLE_FILE_EXTS: Set[str] = {
    ".md", ".markdown", ".txt", ".rst", ".org",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".rs", ".go", ".sh", ".sql", ".csv",
}

SKIP_DIR_NAMES: Set[str] = {
    ".git", ".hg", ".svn", "__pycache__", "node_modules", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".ruff_cache",
}

SKIP_FILE_NAMES: Set[str] = {
    ".aither-sync-baseline.json",
    "awseal.json",
    ".DS_Store",
    "Thumbs.db",
}

PERSONAL_WORKSPACES: Set[str] = {"local", "personal", "private", "home"}

MAX_INDEX_FILE_BYTES = int(os.environ.get("AITHER_CORE8_MAX_FILE_BYTES", str(256 * 1024)))
MAX_INDEX_FILES = int(os.environ.get("AITHER_CORE8_MAX_FILES", "500"))
MAX_CONTENT_CHARS = 24000

_SSL_UNVERIFIED = ssl._create_unverified_context()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def default_drive_dir() -> Path:
    env = (os.environ.get("AITHER_DRIVE_DIR") or "").strip()
    return Path(env).expanduser() if env else (Path.home() / "AitherDrive")


def default_aitherone_db() -> Path:
    env_db = (os.environ.get("AITHERONE_DB_PATH") or "").strip()
    if env_db:
        return Path(env_db).expanduser()
    env_dir = (os.environ.get("AITHERONE_DATA_DIR") or "").strip()
    base = Path(env_dir).expanduser() if env_dir else (Path.home() / ".local" / "share" / "aitherone")
    return base / "aitherone.db"


def default_calendar_db() -> Path:
    env = (os.environ.get("AITHER_CALENDAR_DB") or "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".local" / "state" / "awnix" / "calendar.sqlite"


def default_state_dir() -> Path:
    env = (os.environ.get("AITHER_CORE8_STATE_DIR") or "").strip()
    return Path(env).expanduser() if env else (Path.home() / ".local" / "share" / "aither-core8")


def default_state_file(state_dir: Optional[Path] = None) -> Path:
    return (state_dir or default_state_dir()) / "sync_state.json"


def default_bundle_dir(state_dir: Optional[Path] = None) -> Path:
    return (state_dir or default_state_dir()) / "bundles"


def default_seal_key_path(state_dir: Optional[Path] = None) -> Path:
    env = (os.environ.get("AITHER_CORE8_SEAL_KEY") or "").strip()
    if env:
        return Path(env).expanduser()
    return (state_dir or default_state_dir()) / "sync_awseal.key"


def default_nexus_url() -> str:
    return (os.environ.get("AITHER_NEXUS_URL") or "http://127.0.0.1:8225").strip().rstrip("/")


def default_mail_url() -> str:
    return (os.environ.get("AITHERMAIL_URL") or "http://127.0.0.1:8205").strip().rstrip("/")


def default_strata_url() -> str:
    return (os.environ.get("AITHER_STRATA_URL") or "http://127.0.0.1:9445").strip().rstrip("/")


def slugify(raw: str, default: str = "untitled") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(raw or "").lower()).strip("-")
    return (s[:72] or default)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def _scope_for_workspace(workspace: str, override: Optional[str] = None) -> str:
    if override and str(override).strip():
        return str(override).strip()
    ws = slugify(workspace or "local", default="local")
    if ws in PERSONAL_WORKSPACES:
        return "personal"
    return f"company:{ws}"


def _yaml_quote(val: str) -> str:
    return json.dumps(str(val or ""), ensure_ascii=False)


# ── Content-Hash State Ledger ────────────────────────────────────────────────


def load_sync_state(state_file: Optional[Path] = None) -> Dict[str, Any]:
    path = Path(state_file) if state_file is not None else default_state_file()
    if not path.is_file():
        return {
            "version": 1,
            "updated_at": "",
            "ingested_hashes": {},
            "last_mirror": None,
            "last_ingest": None,
            "last_bundle": None,
        }
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw.setdefault("version", 1)
            raw.setdefault("updated_at", "")
            raw.setdefault("ingested_hashes", {})
            raw.setdefault("last_mirror", None)
            raw.setdefault("last_ingest", None)
            raw.setdefault("last_bundle", None)
            return raw
    except Exception:
        pass
    return {
        "version": 1,
        "updated_at": "",
        "ingested_hashes": {},
        "last_mirror": None,
        "last_ingest": None,
        "last_bundle": None,
    }


def save_sync_state(state: Dict[str, Any], state_file: Optional[Path] = None) -> Path:
    path = Path(state_file) if state_file is not None else default_state_file()
    state["updated_at"] = now_iso()
    _atomic_write_text(path, json.dumps(state, indent=2, sort_keys=True) + "\n")
    return path


# ── Deterministic Ontology Extraction (Entities & Relations) ─────────────────

_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_MENTION_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@([A-Za-z][A-Za-z0-9._-]{1,31})\b")
_TAG_RE = re.compile(r"(?<![A-Za-z0-9_/&])#([A-Za-z][A-Za-z0-9_-]{1,40})\b")
_WIKILINK_RE = re.compile(r"\[\[([^\]|\n]{1,120})(?:\|[^\]\n]*)?\]\]")
_MD_LINK_RE = re.compile(r"\[[^\]]{1,120}\]\(([^)\s]{1,240})\)")
_FILE_REF_RE = re.compile(
    r"(?:~\/|\.{1,2}\/|\/?[A-Za-z0-9_.-]+\/)[A-Za-z0-9_./-]+\.(?:md|markdown|txt|json|yaml|yml|py|js|ts|csv|xlsx|docx|pptx|pdf)\b"
)
_HEX_COLOR_RE = re.compile(r"^[0-9a-fA-F]{3}$|^[0-9a-fA-F]{6}$")


def extract_ontology(
    title: str,
    text: str,
    *,
    workspace: str = "",
    source_pillar: str = "docs",
    item_id: str = "",
    author: str = "",
    extra_tags: Optional[Sequence[str]] = None,
    extra_file_refs: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Lightweight, deterministic ontology extraction (people/emails, #tags, [[wikilinks]],
    project/workspace links, and doc->file references)."""
    clean_title = str(title or "").strip() or (item_id or "Untitled")
    body = f"{clean_title}\n{str(text or '')}"
    artifact_id = f"{source_pillar}:{item_id}" if item_id else f"{source_pillar}:{slugify(clean_title)}"

    entities_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    relations_map: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    tags_out: List[str] = []
    tags_seen: Set[str] = set()

    def _add_entity(etype: str, value: str, label: Optional[str] = None) -> None:
        v = str(value or "").strip()
        if not v or len(entities_map) >= 48:
            return
        key = (etype, v.lower())
        if key not in entities_map:
            entities_map[key] = {
                "id": f"{etype.lower()}:{slugify(v, default='item')}",
                "type": etype,
                "label": str(label or v).strip(),
                "value": v,
            }

    def _add_rel(subj: str, pred: str, obj: str, confidence: float = 0.9) -> None:
        s = str(subj or "").strip()
        p = str(pred or "").strip()
        o = str(obj or "").strip()
        if not (s and p and o) or len(relations_map) >= 64:
            return
        key = (s.lower(), p.lower(), o.lower())
        if key not in relations_map:
            relations_map[key] = {
                "subject": s,
                "predicate": p,
                "object": o,
                "confidence": round(float(confidence), 3),
            }

    def _add_tag(tag: str) -> None:
        t = str(tag or "").strip().lstrip("#").lower()
        if not t or _HEX_COLOR_RE.match(t) or len(t) > 48:
            return
        if t not in tags_seen:
            tags_seen.add(t)
            tags_out.append(t)

    # 0. Primary artifact entity
    art_type = {
        "docs": "Document",
        "files": "File",
        "calendar": "Event",
        "mail": "Message",
        "messenger": "Message",
    }.get(source_pillar, "Document")
    _add_entity(art_type, artifact_id, label=clean_title)

    # 1. Workspace / Project link
    ws = str(workspace or "").strip()
    if ws:
        ws_slug = slugify(ws)
        _add_entity("Project", ws_slug, label=ws)
        _add_rel(clean_title, "belongs_to_workspace", f"project:{ws_slug}", 0.98)

    # 2. Author / owner
    clean_author = str(author or "").strip()
    if clean_author and clean_author.lower() not in {"local", "unknown", "system"}:
        _add_entity("Person", clean_author, label=clean_author)
        _add_rel(clean_title, "authored_by", clean_author, 0.95)

    # 3. Emails (Person)
    for m in _EMAIL_RE.finditer(body):
        email = m.group(1).lower()
        _add_entity("Person", email, label=email)
        _add_rel(clean_title, "mentions_person", email, 0.94)

    # 4. @mentions (Person)
    for m in _MENTION_RE.finditer(body):
        handle = m.group(1).strip()
        if handle.lower() in {"media", "keyframes", "import", "param", "return", "type"}:
            continue
        _add_entity("Person", f"@{handle.lower()}", label=f"@{handle}")
        _add_rel(clean_title, "mentions_person", f"@{handle.lower()}", 0.88)

    # 5. #tags (Tag)
    for m in _TAG_RE.finditer(body):
        raw_tag = m.group(1).strip()
        if _HEX_COLOR_RE.match(raw_tag):
            continue
        t_low = raw_tag.lower()
        _add_tag(t_low)
        _add_entity("Tag", f"#{t_low}", label=f"#{t_low}")
        _add_rel(clean_title, "tagged_with", f"#{t_low}", 0.92)

    for et in (extra_tags or []):
        t_low = str(et or "").strip().lstrip("#").lower()
        if t_low and not _HEX_COLOR_RE.match(t_low):
            _add_tag(t_low)
            _add_entity("Tag", f"#{t_low}", label=f"#{t_low}")

    # 6. [[wikilinks]] (Concept / WikiLink)
    for m in _WIKILINK_RE.finditer(body):
        target = m.group(1).strip()
        if not target:
            continue
        _add_entity("Concept", target, label=target)
        _add_rel(clean_title, "links_to", target, 0.95)

    # 7. Doc -> File references (markdown links & file path tokens)
    file_refs: List[str] = []
    for m in _MD_LINK_RE.finditer(body):
        href = m.group(1).strip()
        if href.startswith(("http://", "https://", "mailto:", "#")):
            continue
        file_refs.append(href)
    for m in _FILE_REF_RE.finditer(body):
        file_refs.append(m.group(0).strip())
    for ref in (extra_file_refs or []):
        if ref:
            file_refs.append(str(ref).strip())

    seen_refs: Set[str] = set()
    for ref in file_refs:
        norm_ref = ref.strip().rstrip(".,;:")
        if not norm_ref or norm_ref in seen_refs:
            continue
        seen_refs.add(norm_ref)
        _add_entity("File", norm_ref, label=Path(norm_ref).name or norm_ref)
        _add_rel(clean_title, "references_file", norm_ref, 0.9)

    return {
        "entities": list(entities_map.values()),
        "relations": list(relations_map.values()),
        "tags": tags_out[:24],
    }


# ── Part 1: AitherOne -> ~/AitherDrive/ Mirror ───────────────────────────────


def _parse_existing_mirror_id(path: Path) -> Optional[str]:
    """Return the mirrored item id if `path` was created by Core-8 AitherOne mirror, else None."""
    if not path.is_file():
        return None
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:2048]
    except Exception:
        return None
    if path.suffix.lower() == ".md":
        if head.startswith("---\n"):
            end = head.find("\n---\n", 4)
            if end != -1:
                fm = head[4:end]
                m_src = re.search(r'^mirror_source:\s*"?aitherone"?\s*$', fm, re.M)
                m_id = re.search(r'^id:\s*"([^"]+)"\s*$', fm, re.M)
                if m_src and m_id:
                    return m_id.group(1)
    elif path.suffix.lower() == ".json":
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                fm = obj.get("frontmatter") if isinstance(obj.get("frontmatter"), dict) else obj
                if fm.get("mirror_source") == "aitherone" and fm.get("id"):
                    return str(fm["id"])
        except Exception:
            return None
    return None


def _choose_safe_mirror_path(parent: Path, base_slug: str, ext: str, item_id: str, claimed: Set[Path]) -> Path:
    """Pick a deterministic mirror filename without ever clobbering an unrelated user file."""
    short_id = slugify(item_id[-8:] if len(item_id) >= 8 else item_id, default="id")
    cand = parent / f"{base_slug}{ext}"
    if cand not in claimed:
        if not cand.exists() or _parse_existing_mirror_id(cand) == item_id:
            claimed.add(cand)
            return cand
    # Collision with another mirrored item OR an unrelated user file -> disambiguate cleanly!
    cand2 = parent / f"{base_slug}-{short_id}{ext}"
    idx = 2
    while cand2 in claimed or (cand2.exists() and _parse_existing_mirror_id(cand2) != item_id):
        cand2 = parent / f"{base_slug}-{short_id}-{idx}{ext}"
        idx += 1
    claimed.add(cand2)
    return cand2


def _render_md_mirror(
    *,
    item_id: str,
    kind: str,
    title: str,
    workspace: str,
    scope: str,
    updated_at: str,
    body_md: str,
    extra_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    payload_for_hash = json.dumps(
        {
            "id": item_id,
            "kind": kind,
            "title": title,
            "workspace": workspace,
            "scope": scope,
            "updated_at": updated_at,
            "body": body_md,
            "extra": extra_meta or {},
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = sha256_text(payload_for_hash)
    lines = [
        "---",
        f"id: {_yaml_quote(item_id)}",
        f"kind: {_yaml_quote(kind)}",
        f"title: {_yaml_quote(title)}",
        f"workspace: {_yaml_quote(workspace)}",
        f"scope: {_yaml_quote(scope)}",
        f"updated_at: {_yaml_quote(updated_at)}",
        f"sha256: {_yaml_quote(digest)}",
        'mirror_source: "aitherone"',
    ]
    for k, v in sorted((extra_meta or {}).items()):
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            lines.append(f"{k}: {v}")
        else:
            lines.append(f"{k}: {_yaml_quote(str(v))}")
    lines.append("---")
    lines.append("")
    rendered = "\n".join(lines) + body_md.rstrip() + "\n"
    return rendered, digest


def _render_json_mirror(
    *,
    item_id: str,
    kind: str,
    title: str,
    workspace: str,
    scope: str,
    updated_at: str,
    data: Dict[str, Any],
) -> Tuple[str, str]:
    payload_for_hash = json.dumps(
        {
            "id": item_id,
            "kind": kind,
            "title": title,
            "workspace": workspace,
            "scope": scope,
            "updated_at": updated_at,
            "data": data,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    digest = sha256_text(payload_for_hash)
    doc = {
        "frontmatter": {
            "id": item_id,
            "kind": kind,
            "title": title,
            "workspace": workspace,
            "scope": scope,
            "updated_at": updated_at,
            "sha256": digest,
            "mirror_source": "aitherone",
        },
        "id": item_id,
        "kind": kind,
        "title": title,
        "workspace": workspace,
        "scope": scope,
        "updated_at": updated_at,
        "sha256": digest,
        **data,
    }
    rendered = json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    return rendered, digest


def _open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (table_name,),
    ).fetchone()
    return row is not None


def _safe_json_loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except Exception:
        return default


def mirror_aitherone_to_drive(
    *,
    db_path: Optional[Path] = None,
    drive_dir: Optional[Path] = None,
    scope_override: Optional[str] = None,
    state_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Mirror AitherOne SQLite docs, notebooks, sheets, and slides into ~/AitherDrive/AitherOne/."""
    db_file = Path(db_path) if db_path is not None else default_aitherone_db()
    drive_root = Path(drive_dir) if drive_dir is not None else default_drive_dir()
    mirror_root = drive_root / "AitherOne"
    mirror_root.mkdir(parents=True, exist_ok=True)

    if not db_file.is_file():
        return {
            "ok": True,
            "db_exists": False,
            "db_path": str(db_file),
            "drive_dir": str(drive_root),
            "mirror_root": str(mirror_root),
            "written": 0,
            "unchanged": 0,
            "total_items": 0,
            "by_kind": {"docs": 0, "notebooks": 0, "sheets": 0, "slides": 0},
            "files": [],
            "mirrored_map": {},
        }

    written = 0
    unchanged = 0
    by_kind = {"docs": 0, "notebooks": 0, "sheets": 0, "slides": 0}
    files_out: List[Dict[str, Any]] = []
    mirrored_map: Dict[str, str] = {}
    claimed: Set[Path] = set()

    conn = _open_sqlite_readonly(db_file)
    try:
        # 1. Docs (.md)
        if _table_exists(conn, "docs"):
            rows = conn.execute("SELECT * FROM docs ORDER BY project_slug ASC, id ASC").fetchall()
            for r in rows:
                ws = slugify(r["project_slug"] or "aitherium", default="aitherium")
                scope = _scope_for_workspace(ws, scope_override)
                item_id = str(r["id"])
                title = str(r["title"] or "Untitled Doc")
                slug = slugify(r["slug"] or title)
                updated_at = str(r["updated_at"] or r["created_at"] or "")
                body_md = str(r["content_md"] or f"# {title}\n")
                rendered, digest = _render_md_mirror(
                    item_id=item_id,
                    kind="doc",
                    title=title,
                    workspace=ws,
                    scope=scope,
                    updated_at=updated_at,
                    body_md=body_md,
                    extra_meta={
                        "version": int(r["version"] or 1),
                        "updated_by": str(r["updated_by"] or r["created_by"] or "local"),
                    },
                )
                target = _choose_safe_mirror_path(mirror_root / ws / "docs", slug, ".md", item_id, claimed)
                status = "unchanged"
                if not target.is_file() or target.read_bytes() != rendered.encode("utf-8"):
                    _atomic_write_text(target, rendered)
                    written += 1
                    status = "written"
                else:
                    unchanged += 1
                by_kind["docs"] += 1
                rel = target.relative_to(drive_root).as_posix()
                mirrored_map[f"doc:{item_id}"] = rel
                files_out.append({"id": item_id, "kind": "doc", "workspace": ws, "path": rel, "sha256": digest, "status": status})

        # 2. Notebooks (.md)
        if _table_exists(conn, "notebooks"):
            rows = conn.execute("SELECT * FROM notebooks ORDER BY project_slug ASC, id ASC").fetchall()
            for r in rows:
                ws = slugify(r["project_slug"] or "aitherium", default="aitherium")
                scope = _scope_for_workspace(ws, scope_override)
                item_id = str(r["id"])
                title = str(r["title"] or "Untitled Notebook")
                slug = slugify(title)
                updated_at = str(r["updated_at"] or r["created_at"] or "")
                desc = str(r["description"] or "").strip()
                body_md = f"# {title}\n\n{desc}\n" if desc else f"# {title}\n"
                rendered, digest = _render_md_mirror(
                    item_id=item_id,
                    kind="notebook",
                    title=title,
                    workspace=ws,
                    scope=scope,
                    updated_at=updated_at,
                    body_md=body_md,
                    extra_meta={
                        "owner": str(r["owner_id"] or "local"),
                        "icon": str(r["icon"] or ""),
                    },
                )
                target = _choose_safe_mirror_path(mirror_root / ws / "notebooks", slug, ".md", item_id, claimed)
                status = "unchanged"
                if not target.is_file() or target.read_bytes() != rendered.encode("utf-8"):
                    _atomic_write_text(target, rendered)
                    written += 1
                    status = "written"
                else:
                    unchanged += 1
                by_kind["notebooks"] += 1
                rel = target.relative_to(drive_root).as_posix()
                mirrored_map[f"notebook:{item_id}"] = rel
                files_out.append({"id": item_id, "kind": "notebook", "workspace": ws, "path": rel, "sha256": digest, "status": status})

        # 3. Sheets (.json)
        if _table_exists(conn, "sheets"):
            rows = conn.execute("SELECT * FROM sheets ORDER BY project_slug ASC, id ASC").fetchall()
            for r in rows:
                ws = slugify(r["project_slug"] or "aitherium", default="aitherium")
                scope = _scope_for_workspace(ws, scope_override)
                item_id = str(r["id"])
                title = str(r["title"] or "Untitled Sheet")
                slug = slugify(title)
                updated_at = str(r["updated_at"] or r["created_at"] or "")
                keys = set(r.keys())
                cells = _safe_json_loads(r["cells_json"], {})
                tabs = _safe_json_loads(r["tabs_json"], []) if "tabs_json" in keys else []
                rendered, digest = _render_json_mirror(
                    item_id=item_id,
                    kind="sheet",
                    title=title,
                    workspace=ws,
                    scope=scope,
                    updated_at=updated_at,
                    data={
                        "description": str(r["description"] or ""),
                        "rows_count": int(r["rows_count"] or 0),
                        "cols_count": int(r["cols_count"] or 0),
                        "owner": str(r["owner_id"] or "local"),
                        "cells": cells if isinstance(cells, dict) else {},
                        "tabs": tabs if isinstance(tabs, list) else [],
                    },
                )
                target = _choose_safe_mirror_path(mirror_root / ws / "sheets", slug, ".json", item_id, claimed)
                status = "unchanged"
                if not target.is_file() or target.read_bytes() != rendered.encode("utf-8"):
                    _atomic_write_text(target, rendered)
                    written += 1
                    status = "written"
                else:
                    unchanged += 1
                by_kind["sheets"] += 1
                rel = target.relative_to(drive_root).as_posix()
                mirrored_map[f"sheet:{item_id}"] = rel
                files_out.append({"id": item_id, "kind": "sheet", "workspace": ws, "path": rel, "sha256": digest, "status": status})

        # 4. Slides (.json)
        if _table_exists(conn, "slides"):
            rows = conn.execute("SELECT * FROM slides ORDER BY project_slug ASC, id ASC").fetchall()
            for r in rows:
                ws = slugify(r["project_slug"] or "aitherium", default="aitherium")
                scope = _scope_for_workspace(ws, scope_override)
                item_id = str(r["id"])
                title = str(r["title"] or "Untitled Deck")
                slug = slugify(title)
                updated_at = str(r["updated_at"] or r["created_at"] or "")
                slides_list = _safe_json_loads(r["slides_json"], [])
                rendered, digest = _render_json_mirror(
                    item_id=item_id,
                    kind="slides",
                    title=title,
                    workspace=ws,
                    scope=scope,
                    updated_at=updated_at,
                    data={
                        "description": str(r["description"] or ""),
                        "theme": str(r["theme"] or "obsidian"),
                        "owner": str(r["owner_id"] or "local"),
                        "slides": slides_list if isinstance(slides_list, list) else [],
                    },
                )
                target = _choose_safe_mirror_path(mirror_root / ws / "slides", slug, ".json", item_id, claimed)
                status = "unchanged"
                if not target.is_file() or target.read_bytes() != rendered.encode("utf-8"):
                    _atomic_write_text(target, rendered)
                    written += 1
                    status = "written"
                else:
                    unchanged += 1
                by_kind["slides"] += 1
                rel = target.relative_to(drive_root).as_posix()
                mirrored_map[f"slides:{item_id}"] = rel
                files_out.append({"id": item_id, "kind": "slides", "workspace": ws, "path": rel, "sha256": digest, "status": status})
    finally:
        conn.close()

    res = {
        "ok": True,
        "db_exists": True,
        "db_path": str(db_file),
        "drive_dir": str(drive_root),
        "mirror_root": str(mirror_root),
        "written": written,
        "unchanged": unchanged,
        "total_items": written + unchanged,
        "by_kind": by_kind,
        "files": files_out,
        "mirrored_map": mirrored_map,
        "timestamp": now_iso(),
    }

    if state_file is not None:
        st = load_sync_state(state_file)
        st["last_mirror"] = {
            "timestamp": res["timestamp"],
            "written": written,
            "unchanged": unchanged,
            "total_items": res["total_items"],
            "by_kind": by_kind,
            "drive_dir": str(drive_root),
        }
        save_sync_state(st, state_file)

    return res


# ── Part 2: Cross-Device Delta Sync Bundles (awshare + awseal + fallback) ───


def _iter_syncable_files(root: Path) -> List[Tuple[str, Path]]:
    """Return sorted list of (rel_posix_path, abs_path) for regular non-metadata files."""
    if not root.is_dir():
        return []
    out: List[Tuple[str, Path]] = []
    root_res = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root_res):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIR_NAMES and not d.startswith("."))
        dp = Path(dirpath)
        for fn in sorted(filenames):
            if fn in SKIP_FILE_NAMES or fn.startswith("."):
                continue
            fp = dp / fn
            if fp.is_symlink() or not fp.is_file():
                continue
            rel = fp.relative_to(root_res).as_posix()
            out.append((rel, fp))
    out.sort(key=lambda x: x[0])
    return out


def _ensure_awseal_key(awseal_bin: str, key_path: Path) -> Tuple[bool, str, str]:
    """Ensure an Ed25519 awseal signing key exists (mode 0600) and return (ok, pubkey_hex, err)."""
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if not key_path.is_file():
        res = subprocess.run(
            [awseal_bin, "keygen", "--path", str(key_path)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode != 0:
            return False, "", (res.stderr or res.stdout or "awseal keygen failed").strip()
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    pub = subprocess.run(
        [awseal_bin, "pubkey", "--path", str(key_path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    if pub.returncode != 0:
        return False, "", (pub.stderr or pub.stdout or "awseal pubkey failed").strip()
    pubkey_hex = ""
    for tok in (pub.stdout or "").split():
        if re.fullmatch(r"[0-9a-fA-F]{64}", tok):
            pubkey_hex = tok.lower()
            break
    if not pubkey_hex:
        pubkey_hex = (pub.stdout or "").strip().splitlines()[-1].strip()
    return True, pubkey_hex, ""


def _create_deterministic_tar_gz(stage_dir: Path, archive_path: Path) -> str:
    """Create a deterministic tar.gz from stage_dir and return its SHA-256 hex digest."""
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    files: List[Tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(stage_dir):
        dirnames.sort()
        dp = Path(dirpath)
        for fn in sorted(filenames):
            fp = dp / fn
            if fp.is_symlink() or not fp.is_file():
                continue
            files.append((fp.relative_to(stage_dir).as_posix(), fp))
    files.sort(key=lambda x: x[0])

    with tarfile.open(archive_path, "w:gz") as tf:
        for rel, fp in files:
            info = tf.gettarinfo(str(fp), arcname=rel)
            info.uid = 0
            info.gid = 0
            info.uname = "root"
            info.gname = "root"
            info.mtime = 0
            with fp.open("rb") as fh:
                tf.addfile(info, fh)
    return sha256_file(archive_path)


def _safe_extract_tar_gz(archive_path: Path, dest_dir: Path) -> List[str]:
    """Safely extract regular files from a tar.gz into dest_dir, rejecting path traversal & symlinks."""
    dest_res = dest_dir.resolve()
    dest_res.mkdir(parents=True, exist_ok=True)
    extracted: List[str] = []
    with tarfile.open(archive_path, "r:*") as tf:
        for member in tf.getmembers():
            raw_name = str(member.name or "").replace("\\", "/")
            if not raw_name or raw_name in (".", "./"):
                continue
            if raw_name.startswith("/"):
                raise ValueError(f"Blocked absolute archive path: {raw_name}")
            parts = [seg for seg in raw_name.split("/") if seg and seg != "."]
            if any(seg == ".." for seg in parts):
                raise ValueError(f"Blocked path traversal in archive: {raw_name}")
            if member.issym() or member.islnk() or member.isdev():
                raise ValueError(f"Blocked unsafe archive entry (symlink/device): {raw_name}")
            target = (dest_res.joinpath(*parts)).resolve()
            if target != dest_res and not target.is_relative_to(dest_res):
                raise ValueError(f"Archive entry escapes target root: {raw_name}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src_fh = tf.extractfile(member)
                if src_fh is None:
                    continue
                with src_fh, target.open("wb") as out_fh:
                    shutil.copyfileobj(src_fh, out_fh)
                extracted.append("/".join(parts))
    return extracted


def build_sync_bundle(
    drive_dir: Path,
    out_dir: Path,
    *,
    bundle_name: Optional[str] = None,
    seal: bool = True,
    key_path: Optional[Path] = None,
    use_awshare: bool = True,
    state_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Build a verifiable, deduped cross-device sync snapshot bundle over `drive_dir`.

    Uses real installed `awshare` + `awseal` when available, with a deterministic
    SHA-256 content-addressed bundle fallback when `awshare` is not on PATH.
    Zero cloud account required (LAN/Mesh first, optional cloud mirror metadata).
    """
    src_root = Path(drive_dir).expanduser().resolve()
    dest_out = Path(out_dir).expanduser().resolve()
    if not src_root.is_dir():
        return {"ok": False, "error": f"drive_dir does not exist: {src_root}"}

    dest_out.mkdir(parents=True, exist_ok=True)
    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bname = slugify(bundle_name or f"aitherdrive-{ts_slug}", default=f"aitherdrive-{ts_slug}")

    entries = _iter_syncable_files(src_root)
    file_hashes: Dict[str, str] = {}
    unique_blobs: Dict[str, int] = {}
    total_bytes = 0
    dedup_saved_bytes = 0

    awshare_bin = shutil.which("awshare") if use_awshare else None
    awseal_bin = shutil.which("awseal") if seal else None
    awnest_bin = shutil.which("awnest")

    with tempfile.TemporaryDirectory(prefix="core8-bundle-stage-") as td:
        stage_dir = Path(td) / "stage"
        stage_dir.mkdir(parents=True, exist_ok=True)

        for rel, fp in entries:
            h = sha256_file(fp)
            sz = fp.stat().st_size
            file_hashes[rel] = h
            total_bytes += sz
            if h in unique_blobs:
                dedup_saved_bytes += sz
            else:
                unique_blobs[h] = sz
            dst = stage_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(fp, dst)

        # Compute deterministic tree hash across sorted (rel, sha256) pairs
        tree_sha256 = sha256_text(
            "\n".join(f"{rel}:{file_hashes[rel]}" for rel in sorted(file_hashes))
        )

        # Optional awseal cryptographic directory seal inside the bundle
        awseal_signed = False
        awseal_pubkey = ""
        seal_note = ""
        if seal and awseal_bin and entries:
            kp = Path(key_path) if key_path is not None else default_seal_key_path()
            ok_k, pub_hex, err_k = _ensure_awseal_key(awseal_bin, kp)
            if ok_k:
                sres = subprocess.run(
                    [awseal_bin, "sign", str(stage_dir), "--subject", bname, "--key-path", str(kp)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if sres.returncode == 0 and (stage_dir / "awseal.json").is_file():
                    awseal_signed = True
                    awseal_pubkey = pub_hex
                else:
                    seal_note = (sres.stderr or sres.stdout or "awseal sign failed").strip()[:200]
            else:
                seal_note = err_k[:200]

        manifest_path = dest_out / f"{bname}.awshare.json"
        archive_path = dest_out / f"{bname}.tar.gz"
        awshare_used = False
        bundle_engine = "sha256-tar-fallback"

        if awshare_bin:
            pres = subprocess.run(
                [awshare_bin, "publish", str(stage_dir), "--out", str(dest_out), "--name", bname],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if pres.returncode == 0 and manifest_path.is_file() and archive_path.is_file():
                awshare_used = True
                bundle_engine = "awshare"
            else:
                # Fall back cleanly if awshare fails (e.g., empty dir edge case)
                awshare_used = False

        if not awshare_used:
            digest = _create_deterministic_tar_gz(stage_dir, archive_path)
            manifest_obj = {
                "version": 1,
                "name": bname,
                "created": now_iso(),
                "digest": digest,
                "size": archive_path.stat().st_size,
                "files": sorted(list(file_hashes.keys()) + (["awseal.json"] if awseal_signed else [])),
                "sealed": False,
                "meta": {},
            }
            _atomic_write_text(manifest_path, json.dumps(manifest_obj, indent=2, sort_keys=True) + "\n")

        # Enrich manifest["meta"] with Core-8 dedupe/provenance metadata (preserving awshare digest!)
        manifest_obj = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest_obj["meta"] = {
            "core8_sync_version": 1,
            "tree_sha256": tree_sha256,
            "file_count": len(file_hashes),
            "unique_blobs": len(unique_blobs),
            "total_bytes": total_bytes,
            "dedup_saved_bytes": dedup_saved_bytes,
            "file_hashes": file_hashes,
            "awshare_used": awshare_used,
            "awseal_signed": awseal_signed,
            "awseal_public_key": awseal_pubkey,
            "awnest_available": bool(awnest_bin),
            "transport": "lan-mesh-first",
            "zero_cloud_account": True,
            "cloud_mirror": {"enabled": False, "optional": True},
        }
        _atomic_write_text(manifest_path, json.dumps(manifest_obj, indent=2, sort_keys=True) + "\n")

    res = {
        "ok": True,
        "bundle_name": bname,
        "bundle_path": str(manifest_path),
        "manifest_path": str(manifest_path),
        "archive_path": str(archive_path),
        "digest": str(manifest_obj.get("digest") or ""),
        "archive_size": int(manifest_obj.get("size") or archive_path.stat().st_size),
        "tree_sha256": tree_sha256,
        "file_count": len(file_hashes),
        "unique_blobs": len(unique_blobs),
        "total_bytes": total_bytes,
        "dedup_saved_bytes": dedup_saved_bytes,
        "bundle_engine": bundle_engine,
        "awshare_used": awshare_used,
        "awseal_signed": awseal_signed,
        "awseal_public_key": awseal_pubkey,
        "awnest_available": bool(awnest_bin),
        "zero_cloud_account": True,
        "transport": "lan-mesh-first",
        "cloud_mirror": {"enabled": False, "optional": True},
        "created_at": str(manifest_obj.get("created") or now_iso()),
    }
    if seal_note:
        res["seal_note"] = seal_note

    if state_file is not None:
        st = load_sync_state(state_file)
        st["last_bundle"] = {
            "timestamp": res["created_at"],
            "bundle_name": bname,
            "manifest_path": str(manifest_path),
            "archive_path": str(archive_path),
            "digest": res["digest"],
            "file_count": len(file_hashes),
            "awshare_used": awshare_used,
            "awseal_signed": awseal_signed,
        }
        save_sync_state(st, state_file)

    return res


def _conflict_sibling_path(dst: Path, ts_tag: str) -> Path:
    """Create a conflict-safe sibling path containing `.conflict-<ts>` without clobbering existing files."""
    if dst.suffix:
        cand = dst.with_name(f"{dst.stem}.conflict-{ts_tag}{dst.suffix}")
    else:
        cand = dst.with_name(f"{dst.name}.conflict-{ts_tag}")
    idx = 2
    while cand.exists():
        if dst.suffix:
            cand = dst.with_name(f"{dst.stem}.conflict-{ts_tag}-{idx}{dst.suffix}")
        else:
            cand = dst.with_name(f"{dst.name}.conflict-{ts_tag}-{idx}")
        idx += 1
    return cand


def verify_and_apply_bundle(
    bundle_path: Path,
    target_dir: Path,
    *,
    expected_pubkey: Optional[str] = None,
    use_awshare: bool = True,
) -> Dict[str, Any]:
    """Verify a sync bundle (digest + awshare + awseal + per-file hashes) and merge conflict-safely.

    NEVER silently overwrites a locally modified file: preserves the local file intact and writes
    the incoming bundle version to `<stem>.conflict-<ts><ext>`.
    """
    bp = Path(bundle_path).expanduser().resolve()
    dst_root = Path(target_dir).expanduser().resolve()

    manifest_path: Optional[Path] = None
    if bp.is_dir():
        cands = sorted(bp.glob("*.awshare.json"))
        if len(cands) == 1:
            manifest_path = cands[0]
        elif len(cands) > 1:
            manifest_path = cands[-1]
    elif bp.name.endswith(".awshare.json"):
        manifest_path = bp
    elif bp.name.endswith(".tar.gz"):
        stem = bp.name[: -len(".tar.gz")]
        cand = bp.parent / f"{stem}.awshare.json"
        if cand.is_file():
            manifest_path = cand

    if manifest_path is None or not manifest_path.is_file():
        return {"ok": False, "verified": False, "error": f"Bundle manifest not found for: {bp}"}

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok": False, "verified": False, "error": f"Corrupt bundle manifest: {exc}"}

    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        return {"ok": False, "verified": False, "error": "Unsupported bundle manifest version"}

    bname = str(manifest.get("name") or "").strip()
    expected_digest = str(manifest.get("digest") or "").strip().lower()
    if not bname or not expected_digest:
        return {"ok": False, "verified": False, "error": "Bundle manifest missing name or digest"}

    archive_path = manifest_path.parent / f"{bname}.tar.gz"
    if not archive_path.is_file():
        return {"ok": False, "verified": False, "error": f"Bundle archive missing: {archive_path}"}

    # 1. Always verify archive SHA-256 BEFORE unpacking or touching target_dir
    actual_digest = sha256_file(archive_path).lower()
    if actual_digest != expected_digest:
        return {
            "ok": False,
            "verified": False,
            "error": "archive_digest_mismatch",
            "expected_digest": expected_digest,
            "actual_digest": actual_digest,
        }

    meta = manifest.get("meta") if isinstance(manifest.get("meta"), dict) else {}
    expected_file_hashes = meta.get("file_hashes") if isinstance(meta.get("file_hashes"), dict) else {}
    awshare_bin = shutil.which("awshare") if use_awshare else None
    awseal_bin = shutil.which("awseal")

    with tempfile.TemporaryDirectory(prefix="core8-bundle-apply-") as td:
        stage_dir = Path(td) / "stage"
        stage_dir.mkdir(parents=True, exist_ok=True)

        # 2. Unpack & verify with awshare fetch (or safe stdlib tar extraction fallback)
        awshare_verified = False
        if awshare_bin:
            fres = subprocess.run(
                [awshare_bin, "fetch", str(manifest_path), "--dest", str(stage_dir)],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if fres.returncode != 0:
                return {
                    "ok": False,
                    "verified": False,
                    "error": f"awshare_fetch_failed: {(fres.stderr or fres.stdout).strip()[:240]}",
                }
            awshare_verified = True
        else:
            try:
                _safe_extract_tar_gz(archive_path, stage_dir)
            except Exception as exc:
                return {"ok": False, "verified": False, "error": f"unsafe_or_corrupt_archive: {exc}"}

        # 3. Verify awseal Ed25519 signature if awseal.json is present (or expected_pubkey required)
        seal_file = stage_dir / "awseal.json"
        awseal_verified = False
        awseal_pubkey = ""
        if expected_pubkey and not seal_file.is_file():
            return {"ok": False, "verified": False, "error": "missing_awseal_signature"}
        if seal_file.is_file():
            if not awseal_bin:
                if expected_pubkey:
                    return {"ok": False, "verified": False, "error": "awseal_binary_unavailable"}
            else:
                vcmd = [awseal_bin, "verify", str(stage_dir), "--json"]
                if expected_pubkey:
                    vcmd.extend(["--key", expected_pubkey])
                vres = subprocess.run(vcmd, capture_output=True, text=True, timeout=30)
                try:
                    vdata = json.loads(vres.stdout or "{}")
                except Exception:
                    vdata = {}
                if vres.returncode != 0 or not vdata.get("ok"):
                    return {
                        "ok": False,
                        "verified": False,
                        "error": "awseal_verify_failed",
                        "detail": vdata or (vres.stderr or vres.stdout).strip()[:240],
                    }
                awseal_verified = True
                awseal_pubkey = str(vdata.get("public_key") or "")

        # 4. Verify per-file SHA-256 digests when recorded in manifest meta
        staged_files = _iter_syncable_files(stage_dir)
        staged_map = dict(staged_files)
        for rel, exp_h in expected_file_hashes.items():
            sf = staged_map.get(rel)
            if sf is None:
                return {"ok": False, "verified": False, "error": f"missing_manifest_file: {rel}"}
            got_h = sha256_file(sf)
            if got_h != exp_h:
                return {
                    "ok": False,
                    "verified": False,
                    "error": f"file_digest_mismatch: {rel}",
                    "expected": exp_h,
                    "actual": got_h,
                }

        # 5. Conflict-safe apply into target_dir
        dst_root.mkdir(parents=True, exist_ok=True)
        baseline_path = dst_root / ".aither-sync-baseline.json"
        baseline: Dict[str, str] = {}
        if baseline_path.is_file():
            try:
                raw_bl = json.loads(baseline_path.read_text(encoding="utf-8"))
                if isinstance(raw_bl, dict):
                    baseline = {str(k): str(v) for k, v in raw_bl.items()}
            except Exception:
                baseline = {}

        applied: List[str] = []
        updated: List[str] = []
        unchanged: List[str] = []
        conflicts: List[Dict[str, str]] = []
        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

        for rel, src_fp in staged_files:
            dst_fp = (dst_root / rel).resolve()
            if dst_fp != dst_root and not dst_fp.is_relative_to(dst_root):
                return {"ok": False, "verified": False, "error": f"target_escape: {rel}"}
            incoming_hash = sha256_file(src_fp)
            if not dst_fp.exists():
                _atomic_write_bytes(dst_fp, src_fp.read_bytes())
                baseline[rel] = incoming_hash
                applied.append(rel)
                continue

            local_hash = sha256_file(dst_fp)
            if local_hash == incoming_hash:
                baseline[rel] = incoming_hash
                unchanged.append(rel)
                continue

            prev_base = baseline.get(rel)
            if prev_base and local_hash == prev_base and incoming_hash != prev_base:
                # Local file has NOT been modified since last synced baseline -> safe fast-forward
                _atomic_write_bytes(dst_fp, src_fp.read_bytes())
                baseline[rel] = incoming_hash
                updated.append(rel)
            else:
                # Local file was modified (or pre-existed independently) -> NEVER overwrite!
                conflict_fp = _conflict_sibling_path(dst_fp, ts_tag)
                _atomic_write_bytes(conflict_fp, src_fp.read_bytes())
                conflicts.append(
                    {
                        "path": rel,
                        "conflict_path": conflict_fp.relative_to(dst_root).as_posix(),
                        "local_sha256": local_hash,
                        "incoming_sha256": incoming_hash,
                    }
                )

        _atomic_write_text(baseline_path, json.dumps(baseline, indent=2, sort_keys=True) + "\n")

    return {
        "ok": True,
        "verified": True,
        "awshare_verified": awshare_verified,
        "awseal_verified": awseal_verified,
        "awseal_public_key": awseal_pubkey,
        "bundle_name": bname,
        "digest": actual_digest,
        "target_dir": str(dst_root),
        "applied": applied,
        "updated": updated,
        "unchanged": unchanged,
        "conflicts": conflicts,
        "applied_count": len(applied),
        "updated_count": len(updated),
        "unchanged_count": len(unchanged),
        "conflict_count": len(conflicts),
    }


# ── Part 3: Company Brain & Ontology Ingest -> AitherNexus (:8225) ───────────


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 2.5,
) -> Tuple[int, Any]:
    headers = {"Accept": "application/json", "User-Agent": "awnix-core8-sync/1.0"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = _SSL_UNVERIFIED if url.lower().startswith("https://") else None
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(getattr(resp, "status", 200) or 200), (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            return int(exc.code), (json.loads(raw) if raw.strip() else {"error": raw})
        except Exception:
            return int(exc.code), {"error": str(exc)}
    except Exception as exc:
        return 0, {"error": str(exc)}


def _load_calendar_module() -> Any:
    """Import sibling awnix_calendar_store.py first so repo/install copies stay aligned."""
    here = Path(__file__).resolve().parent
    cand = here / "awnix_calendar_store.py"
    if cand.is_file():
        spec = importlib.util.spec_from_file_location("awnix_calendar_store_local", str(cand))
        if spec is not None and spec.loader is not None:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    try:
        import awnix_calendar_store  # type: ignore
        return awnix_calendar_store
    except Exception:
        return None


def _collect_aitherone_items(
    db_path: Path,
    drive_dir: Path,
    *,
    mirrored_map: Optional[Dict[str, str]] = None,
    scope_override: Optional[str] = None,
) -> List[Dict[str, Any]]:
    if not db_path.is_file():
        return []
    items: List[Dict[str, Any]] = []
    mmap = mirrored_map or {}
    conn = _open_sqlite_readonly(db_path)
    try:
        if _table_exists(conn, "docs"):
            for r in conn.execute("SELECT * FROM docs ORDER BY updated_at DESC").fetchall():
                ws = slugify(r["project_slug"] or "aitherium", default="aitherium")
                scope = _scope_for_workspace(ws, scope_override)
                did = str(r["id"])
                title = str(r["title"] or "Untitled Doc")
                content = str(r["content_md"] or "").strip()[:MAX_CONTENT_CHARS]
                mirror_rel = mmap.get(f"doc:{did}", "")
                extra_refs = [f"~/AitherDrive/{mirror_rel}"] if mirror_rel else []
                ont = extract_ontology(
                    title,
                    content,
                    workspace=ws,
                    source_pillar="docs",
                    item_id=did,
                    author=str(r["updated_by"] or r["created_by"] or ""),
                    extra_tags=["aitherone", "doc", ws],
                    extra_file_refs=extra_refs,
                )
                items.append(
                    {
                        "upsert_key": f"core8:aitherone:doc:{did}",
                        "title": title,
                        "content": content or title,
                        "tier": "L3",
                        "collection": "aitherone",
                        "workspace": ws,
                        "kind": "document",
                        "scope": scope,
                        "source_pillar": "docs",
                        "source_app": "aitherone",
                        "tags": ont["tags"],
                        "entities": ont["entities"],
                        "relations": ont["relations"],
                        "metadata": {
                            "source_app": "aitherone",
                            "source_pillar": "docs",
                            "source_id": did,
                            "aitherone_kind": "doc",
                            "slug": str(r["slug"] or ""),
                            "version": int(r["version"] or 1),
                            "mirror_path": mirror_rel,
                            "updated_at": str(r["updated_at"] or ""),
                        },
                    }
                )

        if _table_exists(conn, "notebooks"):
            for r in conn.execute("SELECT * FROM notebooks ORDER BY updated_at DESC").fetchall():
                ws = slugify(r["project_slug"] or "aitherium", default="aitherium")
                scope = _scope_for_workspace(ws, scope_override)
                nid = str(r["id"])
                title = str(r["title"] or "Untitled Notebook")
                desc = str(r["description"] or "").strip()
                content = f"# {title}\n\n{desc}".strip()[:MAX_CONTENT_CHARS]
                mirror_rel = mmap.get(f"notebook:{nid}", "")
                extra_refs = [f"~/AitherDrive/{mirror_rel}"] if mirror_rel else []
                ont = extract_ontology(
                    title,
                    content,
                    workspace=ws,
                    source_pillar="docs",
                    item_id=nid,
                    author=str(r["owner_id"] or ""),
                    extra_tags=["aitherone", "notebook", ws],
                    extra_file_refs=extra_refs,
                )
                items.append(
                    {
                        "upsert_key": f"core8:aitherone:notebook:{nid}",
                        "title": title,
                        "content": content,
                        "tier": "L3",
                        "collection": "aitherone",
                        "workspace": ws,
                        "kind": "note",
                        "scope": scope,
                        "source_pillar": "docs",
                        "source_app": "aitherone",
                        "tags": ont["tags"],
                        "entities": ont["entities"],
                        "relations": ont["relations"],
                        "metadata": {
                            "source_app": "aitherone",
                            "source_pillar": "docs",
                            "source_id": nid,
                            "aitherone_kind": "notebook",
                            "mirror_path": mirror_rel,
                            "updated_at": str(r["updated_at"] or ""),
                        },
                    }
                )

        if _table_exists(conn, "sheets"):
            for r in conn.execute("SELECT * FROM sheets ORDER BY updated_at DESC").fetchall():
                ws = slugify(r["project_slug"] or "aitherium", default="aitherium")
                scope = _scope_for_workspace(ws, scope_override)
                sid = str(r["id"])
                title = str(r["title"] or "Untitled Sheet")
                desc = str(r["description"] or "").strip()
                cells = _safe_json_loads(r["cells_json"], {})
                cell_lines = [f"{k}: {v}" for k, v in sorted(cells.items())[:120]] if isinstance(cells, dict) else []
                content = "\n".join([f"Sheet: {title}", desc] + cell_lines).strip()[:MAX_CONTENT_CHARS]
                mirror_rel = mmap.get(f"sheet:{sid}", "")
                extra_refs = [f"~/AitherDrive/{mirror_rel}"] if mirror_rel else []
                ont = extract_ontology(
                    title,
                    content,
                    workspace=ws,
                    source_pillar="docs",
                    item_id=sid,
                    author=str(r["updated_by"] or r["owner_id"] or ""),
                    extra_tags=["aitherone", "sheet", ws],
                    extra_file_refs=extra_refs,
                )
                items.append(
                    {
                        "upsert_key": f"core8:aitherone:sheet:{sid}",
                        "title": title,
                        "content": content,
                        "tier": "L3",
                        "collection": "aitherone",
                        "workspace": ws,
                        "kind": "document",
                        "scope": scope,
                        "source_pillar": "docs",
                        "source_app": "aitherone",
                        "tags": ont["tags"],
                        "entities": ont["entities"],
                        "relations": ont["relations"],
                        "metadata": {
                            "source_app": "aitherone",
                            "source_pillar": "docs",
                            "source_id": sid,
                            "aitherone_kind": "sheet",
                            "mirror_path": mirror_rel,
                            "updated_at": str(r["updated_at"] or ""),
                        },
                    }
                )

        if _table_exists(conn, "slides"):
            for r in conn.execute("SELECT * FROM slides ORDER BY updated_at DESC").fetchall():
                ws = slugify(r["project_slug"] or "aitherium", default="aitherium")
                scope = _scope_for_workspace(ws, scope_override)
                did = str(r["id"])
                title = str(r["title"] or "Untitled Deck")
                desc = str(r["description"] or "").strip()
                slides_list = _safe_json_loads(r["slides_json"], [])
                parts = [f"Slides: {title}", desc]
                if isinstance(slides_list, list):
                    for idx, sl in enumerate(slides_list[:40], start=1):
                        if not isinstance(sl, dict):
                            continue
                        parts.append(f"Slide {idx}: {sl.get('title') or ''}")
                        if sl.get("subtitle"):
                            parts.append(str(sl["subtitle"]))
                        for b in sl.get("bullets") or []:
                            parts.append(f"- {b}")
                        if sl.get("notes"):
                            parts.append(f"Notes: {sl['notes']}")
                content = "\n".join(p for p in parts if p).strip()[:MAX_CONTENT_CHARS]
                mirror_rel = mmap.get(f"slides:{did}", "")
                extra_refs = [f"~/AitherDrive/{mirror_rel}"] if mirror_rel else []
                ont = extract_ontology(
                    title,
                    content,
                    workspace=ws,
                    source_pillar="docs",
                    item_id=did,
                    author=str(r["updated_by"] or r["owner_id"] or ""),
                    extra_tags=["aitherone", "slides", ws],
                    extra_file_refs=extra_refs,
                )
                items.append(
                    {
                        "upsert_key": f"core8:aitherone:slides:{did}",
                        "title": title,
                        "content": content,
                        "tier": "L3",
                        "collection": "aitherone",
                        "workspace": ws,
                        "kind": "document",
                        "scope": scope,
                        "source_pillar": "docs",
                        "source_app": "aitherone",
                        "tags": ont["tags"],
                        "entities": ont["entities"],
                        "relations": ont["relations"],
                        "metadata": {
                            "source_app": "aitherone",
                            "source_pillar": "docs",
                            "source_id": did,
                            "aitherone_kind": "slides",
                            "mirror_path": mirror_rel,
                            "updated_at": str(r["updated_at"] or ""),
                        },
                    }
                )

        # Relay / Company Room messages -> messenger pillar
        if _table_exists(conn, "relay_messages"):
            for r in conn.execute("SELECT * FROM relay_messages ORDER BY created_at DESC LIMIT 200").fetchall():
                mid = str(r["id"])
                ch = str(r["channel"] or "#company-room").strip()
                author = str(r["author"] or "aither").strip()
                body = str(r["body"] or "").strip()[:MAX_CONTENT_CHARS]
                if not body:
                    continue
                scope = _scope_for_workspace("aitherium", scope_override)
                title = f"{ch} · {author}"
                ont = extract_ontology(
                    title,
                    body,
                    workspace="aitherium",
                    source_pillar="messenger",
                    item_id=mid,
                    author=author,
                    extra_tags=["messenger", "relay", ch.lstrip("#")],
                )
                items.append(
                    {
                        "upsert_key": f"core8:messenger:{mid}",
                        "title": title,
                        "content": body,
                        "tier": "L2",
                        "collection": "messenger",
                        "workspace": "aitherium",
                        "kind": "memory",
                        "scope": scope,
                        "source_pillar": "messenger",
                        "source_app": "messenger",
                        "tags": ont["tags"],
                        "entities": ont["entities"],
                        "relations": ont["relations"],
                        "metadata": {
                            "source_app": "messenger",
                            "source_pillar": "messenger",
                            "source_id": mid,
                            "channel": ch,
                            "author": author,
                            "created_at": str(r["created_at"] or ""),
                        },
                    }
                )
    finally:
        conn.close()
    return items


def _collect_drive_file_items(
    drive_dir: Path,
    *,
    max_file_bytes: int = MAX_INDEX_FILE_BYTES,
    max_files: int = MAX_INDEX_FILES,
    skip_mirrored_aitherone: bool = True,
    scope_override: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Scan ~/AitherDrive/ for indexable text/markdown/json/code files up to size cap."""
    if not drive_dir.is_dir():
        return []
    items: List[Dict[str, Any]] = []
    for rel, fp in _iter_syncable_files(drive_dir):
        if len(items) >= max_files:
            break
        if fp.suffix.lower() not in INDEXABLE_FILE_EXTS:
            continue
        try:
            st = fp.stat()
        except OSError:
            continue
        if st.st_size <= 0 or st.st_size > max_file_bytes:
            continue
        if skip_mirrored_aitherone and rel.startswith("AitherOne/") and _parse_existing_mirror_id(fp):
            continue
        try:
            text = fp.read_text(encoding="utf-8", errors="replace").strip()
        except Exception:
            continue
        if not text:
            continue
        content = text[:MAX_CONTENT_CHARS]
        # Infer workspace from top-level folder under AitherDrive/Company/<tenant>/... or personal
        parts = rel.split("/")
        ws = "local"
        scope = scope_override or "personal"
        if len(parts) >= 2 and parts[0].lower() in {"company", "shared", "team", "org"}:
            ws = slugify(parts[1], default="company")
            scope = scope_override or f"company:{ws}"
        elif len(parts) >= 2 and parts[0] == "AitherOne":
            ws = slugify(parts[1], default="aitherium")
            scope = _scope_for_workspace(ws, scope_override)
        title = fp.name
        ont = extract_ontology(
            title,
            content,
            workspace=ws if ws != "local" else "",
            source_pillar="files",
            item_id=rel,
            extra_tags=["strata", "aitherdrive", fp.suffix.lstrip(".").lower()],
            extra_file_refs=[f"~/AitherDrive/{rel}"],
        )
        items.append(
            {
                "upsert_key": f"core8:strata:file:{rel}",
                "title": title,
                "content": content,
                "tier": "L3",
                "collection": "strata",
                "workspace": ws if ws != "local" else "tnt_aitherium",
                "kind": "document",
                "scope": scope,
                "source_pillar": "files",
                "source_app": "strata",
                "tags": ont["tags"],
                "entities": ont["entities"],
                "relations": ont["relations"],
                "metadata": {
                    "source_app": "strata",
                    "source_pillar": "files",
                    "source_id": rel,
                    "rel_path": rel,
                    "abs_path": str(fp),
                    "byte_size": st.st_size,
                    "ext": fp.suffix.lower(),
                },
            }
        )
    return items


def _collect_calendar_items(
    calendar_db: Path,
    *,
    scope_override: Optional[str] = None,
) -> List[Dict[str, Any]]:
    cal_mod = _load_calendar_module()
    if cal_mod is None or not hasattr(cal_mod, "export_calendar_json"):
        return []
    exported = cal_mod.export_calendar_json(calendar_db, create_if_missing=False)
    if not exported.get("ok"):
        return []
    items: List[Dict[str, Any]] = []
    for rec in exported.get("items") or []:
        cid = str(rec.get("id") or "")
        ckind = str(rec.get("kind") or "event")
        title = str(rec.get("title") or "Untitled Calendar Item")
        content = str(rec.get("content") or title)[:MAX_CONTENT_CHARS]
        scope = scope_override or "personal"
        ont = extract_ontology(
            title,
            content,
            source_pillar="calendar",
            item_id=cid,
            extra_tags=list(rec.get("tags") or ["calendar"]),
        )
        items.append(
            {
                "upsert_key": f"core8:calendar:{ckind}:{cid}",
                "title": title,
                "content": content,
                "tier": "L2",
                "collection": "calendar",
                "workspace": "tnt_aitherium",
                "kind": "memory",
                "scope": scope,
                "source_pillar": "calendar",
                "source_app": "calendar",
                "tags": ont["tags"],
                "entities": ont["entities"],
                "relations": ont["relations"],
                "metadata": {
                    "source_app": "calendar",
                    "source_pillar": "calendar",
                    "source_id": cid,
                    "calendar_kind": ckind,
                    "date": str(rec.get("date") or rec.get("due_date") or ""),
                    "updated_at": str(rec.get("updated_at") or ""),
                },
            }
        )
    return items


def _collect_mail_items(
    mail_url: str,
    *,
    timeout: float = 2.0,
    scope_override: Optional[str] = None,
) -> Tuple[bool, List[Dict[str, Any]]]:
    """Fetch recent inbox messages from AitherMail (:8205), fail-soft when offline."""
    if not mail_url:
        return False, []
    code, data = _http_json(f"{mail_url.rstrip('/')}/mail/inbox", timeout=timeout)
    if code < 200 or code >= 300 or not isinstance(data, dict):
        return False, []
    messages = data.get("messages")
    if not isinstance(messages, list):
        return True, []
    items: List[Dict[str, Any]] = []
    for msg in messages[:100]:
        if not isinstance(msg, dict):
            continue
        mid = str(msg.get("id") or "")
        subject = str(msg.get("subject") or "Untitled Email").strip()
        body = str(msg.get("body") or msg.get("text") or "").strip()
        sender = str(msg.get("from") or msg.get("sender") or "").strip()
        if not mid:
            mid = sha256_text(f"{subject}:{body[:200]}")[:16]
        content_parts = [f"Subject: {subject}"]
        if sender:
            content_parts.append(f"From: {sender}")
        if body:
            content_parts.append(body)
        content = "\n".join(content_parts)[:MAX_CONTENT_CHARS]
        extra_tags = ["mail", "aithermail"]
        cat = str(msg.get("category") or "").strip()
        if cat:
            extra_tags.append(cat)
        for t in msg.get("tags") or []:
            if isinstance(t, str) and t.strip():
                extra_tags.append(t.strip())
        ont = extract_ontology(
            subject,
            content,
            source_pillar="mail",
            item_id=mid,
            author=sender,
            extra_tags=extra_tags,
        )
        items.append(
            {
                "upsert_key": f"core8:mail:{mid}",
                "title": subject,
                "content": content,
                "tier": "L2",
                "collection": "mail",
                "workspace": "tnt_aitherium",
                "kind": "memory",
                "scope": scope_override or "personal",
                "source_pillar": "mail",
                "source_app": "aithermail",
                "tags": ont["tags"],
                "entities": ont["entities"],
                "relations": ont["relations"],
                "metadata": {
                    "source_app": "aithermail",
                    "source_pillar": "mail",
                    "source_id": mid,
                    "sender": sender,
                    "priority": str(msg.get("priority") or ""),
                    "category": cat,
                    "timestamp": str(msg.get("timestamp") or ""),
                },
            }
        )
    return True, items


def _item_content_hash(item: Dict[str, Any]) -> str:
    stable = {
        "title": item.get("title", ""),
        "content": item.get("content", ""),
        "scope": item.get("scope", "personal"),
        "source_pillar": item.get("source_pillar", ""),
        "workspace": item.get("workspace", ""),
        "tags": item.get("tags", []),
        "entities": item.get("entities", []),
        "relations": item.get("relations", []),
    }
    return sha256_text(json.dumps(stable, sort_keys=True, ensure_ascii=False))


def ingest_all_to_nexus(
    *,
    aitherone_db: Optional[Path] = None,
    drive_dir: Optional[Path] = None,
    calendar_db: Optional[Path] = None,
    mail_url: Optional[str] = None,
    nexus_url: Optional[str] = None,
    state_file: Optional[Path] = None,
    mirrored_map: Optional[Dict[str, str]] = None,
    scope_override: Optional[str] = None,
    force: bool = False,
    max_file_bytes: int = MAX_INDEX_FILE_BYTES,
    include_mirrored_files: bool = False,
    timeout: float = 3.0,
) -> Dict[str, Any]:
    """Incrementally ingest changed Core-8 items (AitherOne, AitherDrive, Calendar, Mail)
    into AitherNexus (:8225/api/nexus/ingest) with deterministic ontology extraction."""
    db_one = Path(aitherone_db) if aitherone_db is not None else default_aitherone_db()
    d_root = Path(drive_dir) if drive_dir is not None else default_drive_dir()
    db_cal = Path(calendar_db) if calendar_db is not None else default_calendar_db()
    m_url = default_mail_url() if mail_url is None else mail_url
    n_url = (nexus_url or default_nexus_url()).rstrip("/")
    st_path = Path(state_file) if state_file is not None else default_state_file()

    state = load_sync_state(st_path)
    ledger: Dict[str, str] = dict(state.get("ingested_hashes") or {})

    aitherone_items = _collect_aitherone_items(
        db_one, d_root, mirrored_map=mirrored_map, scope_override=scope_override
    )
    drive_items = _collect_drive_file_items(
        d_root,
        max_file_bytes=max_file_bytes,
        skip_mirrored_aitherone=not include_mirrored_files,
        scope_override=scope_override,
    )
    cal_items = _collect_calendar_items(db_cal, scope_override=scope_override)
    mail_online, mail_items = _collect_mail_items(m_url, timeout=min(timeout, 2.0), scope_override=scope_override)

    all_items = aitherone_items + drive_items + cal_items + mail_items

    ingested = 0
    skipped_unchanged = 0
    failed = 0
    nexus_reachable = True
    by_pillar: Dict[str, Dict[str, int]] = {
        p: {"candidates": 0, "ingested": 0, "skipped": 0, "failed": 0}
        for p in ("docs", "files", "calendar", "mail", "messenger")
    }
    entities_total = 0
    relations_total = 0
    errors: List[str] = []

    for item in all_items:
        pillar = str(item.get("source_pillar") or "docs")
        if pillar not in by_pillar:
            by_pillar[pillar] = {"candidates": 0, "ingested": 0, "skipped": 0, "failed": 0}
        by_pillar[pillar]["candidates"] += 1
        entities_total += len(item.get("entities") or [])
        relations_total += len(item.get("relations") or [])

        ukey = str(item["upsert_key"])
        chash = _item_content_hash(item)
        if not force and ledger.get(ukey) == chash:
            skipped_unchanged += 1
            by_pillar[pillar]["skipped"] += 1
            continue

        meta = dict(item.get("metadata") or {})
        meta["content_sha256"] = chash
        meta["scope_label"] = item["scope"]
        meta["source_pillar"] = pillar
        meta["source_app"] = item["source_app"]
        meta["entities"] = item.get("entities") or []
        meta["relations"] = item.get("relations") or []

        payload = {
            "title": item["title"],
            "content": item["content"],
            "tier": item.get("tier", "L3"),
            "collection": item.get("collection", "general"),
            "workspace": item.get("workspace", "tnt_aitherium"),
            "workspace_id": item.get("workspace", "tnt_aitherium"),
            "kind": item.get("kind", "document"),
            "scope": item["scope"],
            "source_pillar": pillar,
            "source_app": item["source_app"],
            "tags": item.get("tags") or [],
            "upsert_key": ukey,
            "entities": item.get("entities") or [],
            "relations": item.get("relations") or [],
            "metadata": meta,
        }

        code, resp = _http_json(f"{n_url}/api/nexus/ingest", method="POST", payload=payload, timeout=timeout)
        if 200 <= code < 300 and isinstance(resp, dict) and resp.get("ok"):
            ledger[ukey] = chash
            ingested += 1
            by_pillar[pillar]["ingested"] += 1
        else:
            failed += 1
            by_pillar[pillar]["failed"] += 1
            if code == 0:
                nexus_reachable = False
            if len(errors) < 12:
                errors.append(f"{ukey}: HTTP {code} {resp}")

    state["ingested_hashes"] = ledger
    state["last_ingest"] = {
        "timestamp": now_iso(),
        "nexus_url": n_url,
        "nexus_reachable": nexus_reachable,
        "mail_online": mail_online,
        "candidates": len(all_items),
        "ingested": ingested,
        "skipped_unchanged": skipped_unchanged,
        "failed": failed,
        "by_pillar": by_pillar,
        "entities_extracted": entities_total,
        "relations_extracted": relations_total,
    }
    save_sync_state(state, st_path)

    return {
        "ok": failed == 0,
        "nexus_url": n_url,
        "nexus_reachable": nexus_reachable,
        "mail_online": mail_online,
        "candidates": len(all_items),
        "ingested": ingested,
        "skipped_unchanged": skipped_unchanged,
        "failed": failed,
        "by_pillar": by_pillar,
        "entities_extracted": entities_total,
        "relations_extracted": relations_total,
        "ledger_size": len(ledger),
        "state_file": str(st_path),
        "errors": errors,
        "timestamp": state["last_ingest"]["timestamp"],
    }


# ── Unified Status & Sync-All Orchestration ──────────────────────────────────


def get_sync_status(
    *,
    aitherone_db: Optional[Path] = None,
    drive_dir: Optional[Path] = None,
    calendar_db: Optional[Path] = None,
    state_dir: Optional[Path] = None,
    nexus_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Return a fast local snapshot of ~/AitherDrive, bundles, state ledger, and Core-8 tools."""
    db_one = Path(aitherone_db) if aitherone_db is not None else default_aitherone_db()
    d_root = Path(drive_dir) if drive_dir is not None else default_drive_dir()
    db_cal = Path(calendar_db) if calendar_db is not None else default_calendar_db()
    s_dir = Path(state_dir) if state_dir is not None else default_state_dir()
    st_file = default_state_file(s_dir)
    b_dir = default_bundle_dir(s_dir)
    n_url = (nexus_url or default_nexus_url()).rstrip("/")

    entries = _iter_syncable_files(d_root)
    total_bytes = 0
    mirrored_count = 0
    user_file_count = 0
    sample_files: List[Dict[str, Any]] = []
    for rel, fp in entries:
        try:
            sz = fp.stat().st_size
        except OSError:
            sz = 0
        total_bytes += sz
        is_mirror = rel.startswith("AitherOne/")
        if is_mirror:
            mirrored_count += 1
        else:
            user_file_count += 1
        if len(sample_files) < 50:
            sample_files.append({"path": rel, "size": sz, "mirrored": is_mirror})

    bundles: List[str] = []
    if b_dir.is_dir():
        bundles = sorted(p.name for p in b_dir.glob("*.awshare.json"))

    state = load_sync_state(st_file)
    return {
        "ok": True,
        "drive_dir": str(d_root),
        "drive_exists": d_root.is_dir(),
        "file_count": len(entries),
        "mirrored_file_count": mirrored_count,
        "user_file_count": user_file_count,
        "total_bytes": total_bytes,
        "files": sample_files,
        "aitherone_db": str(db_one),
        "aitherone_db_exists": db_one.is_file(),
        "calendar_db": str(db_cal),
        "calendar_db_exists": db_cal.is_file(),
        "state_file": str(st_file),
        "ledger_entries": len(state.get("ingested_hashes") or {}),
        "bundles_dir": str(b_dir),
        "bundle_count": len(bundles),
        "latest_bundle": bundles[-1] if bundles else None,
        "last_mirror": state.get("last_mirror"),
        "last_ingest": state.get("last_ingest"),
        "last_bundle": state.get("last_bundle"),
        "nexus_url": n_url,
        "strata_url": default_strata_url(),
        "mail_url": default_mail_url(),
        "tools": {
            "awshare": bool(shutil.which("awshare")),
            "awseal": bool(shutil.which("awseal")),
            "awnest": bool(shutil.which("awnest")),
        },
        "zero_cloud_account": True,
        "transport": "lan-mesh-first",
        "timestamp": now_iso(),
    }


def run_sync_all(
    *,
    aitherone_db: Optional[Path] = None,
    drive_dir: Optional[Path] = None,
    calendar_db: Optional[Path] = None,
    mail_url: Optional[str] = None,
    nexus_url: Optional[str] = None,
    state_dir: Optional[Path] = None,
    force: bool = False,
    create_bundle: bool = False,
    scope_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Run full Core-8 sync pipeline: AitherOne -> ~/AitherDrive mirror + Nexus ontology ingest (+ optional bundle)."""
    t0 = time.monotonic()
    s_dir = Path(state_dir) if state_dir is not None else default_state_dir()
    st_file = default_state_file(s_dir)
    d_root = Path(drive_dir) if drive_dir is not None else default_drive_dir()

    mirror_res = mirror_aitherone_to_drive(
        db_path=aitherone_db,
        drive_dir=d_root,
        scope_override=scope_override,
        state_file=st_file,
    )
    ingest_res = ingest_all_to_nexus(
        aitherone_db=aitherone_db,
        drive_dir=d_root,
        calendar_db=calendar_db,
        mail_url=mail_url,
        nexus_url=nexus_url,
        state_file=st_file,
        mirrored_map=mirror_res.get("mirrored_map") or {},
        scope_override=scope_override,
        force=force,
    )
    bundle_res = None
    if create_bundle:
        bundle_res = build_sync_bundle(
            d_root,
            default_bundle_dir(s_dir),
            key_path=default_seal_key_path(s_dir),
            state_file=st_file,
        )

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "ok": bool(mirror_res.get("ok")) and bool(ingest_res.get("ok")),
        "elapsed_ms": elapsed_ms,
        "mirror": {k: v for k, v in mirror_res.items() if k != "mirrored_map"},
        "ingest": ingest_res,
        "bundle": bundle_res,
        "timestamp": now_iso(),
    }


# ── CLI Entrypoint ───────────────────────────────────────────────────────────


def _add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", dest="as_json", action="store_true", help="Emit structured JSON output")
    p.add_argument("--drive-dir", default=None, help="Path to AitherDrive directory (default: ~/AitherDrive)")
    p.add_argument("--aitherone-db", default=None, help="Path to aitherone.db")
    p.add_argument("--calendar-db", default=None, help="Path to calendar.sqlite")
    p.add_argument("--state-dir", default=None, help="Path to core8 sync state dir")
    p.add_argument("--nexus-url", default=None, help="AitherNexus base URL (default: http://127.0.0.1:8225)")
    p.add_argument("--mail-url", default=None, help="AitherMail base URL (default: http://127.0.0.1:8205)")
    p.add_argument("--scope", default=None, help="Optional scope override (personal or company:<tenant>)")


def _print_output(data: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))
        return
    print(json.dumps(data, indent=2, ensure_ascii=False))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="awnix_core8_sync.py",
        description="Core-8 Local-First Sync & Company Brain Ontology Engine",
    )
    _add_common_args(parser)
    sub = parser.add_subparsers(dest="cmd")

    p_status = sub.add_parser("status", help="Show Core-8 drive, sync ledger, and bundle status")
    _add_common_args(p_status)

    p_mirror = sub.add_parser("mirror", help="Mirror AitherOne DB docs/notebooks/sheets/slides -> ~/AitherDrive/")
    _add_common_args(p_mirror)

    p_ingest = sub.add_parser("ingest", help="Ingest changed Core-8 items + ontology into AitherNexus")
    _add_common_args(p_ingest)
    p_ingest.add_argument("--force", action="store_true", help="Re-ingest even unchanged hashes")

    p_bundle = sub.add_parser("bundle", help="Build a verifiable cross-device sync bundle over ~/AitherDrive/")
    _add_common_args(p_bundle)
    p_bundle.add_argument("--out-dir", default=None, help="Output directory for bundle files")
    p_bundle.add_argument("--name", default=None, help="Bundle name")
    p_bundle.add_argument("--no-seal", action="store_true", help="Skip awseal signing")
    p_bundle.add_argument("--no-awshare", action="store_true", help="Use pure-Python SHA-256 bundle fallback")

    p_apply = sub.add_parser("apply", help="Verify and conflict-safely apply a sync bundle")
    _add_common_args(p_apply)
    p_apply.add_argument("bundle_path", help="Path to .awshare.json manifest or bundle directory")
    p_apply.add_argument("--target", required=True, help="Destination directory to merge into")
    p_apply.add_argument("--pubkey", default=None, help="Expected awseal Ed25519 public key hex")

    p_all = sub.add_parser("sync-all", help="Run mirror + ontology ingest (+ optional --bundle)")
    _add_common_args(p_all)
    p_all.add_argument("--force", action="store_true", help="Force re-ingest unchanged items")
    p_all.add_argument("--bundle", action="store_true", help="Also build a verifiable sync bundle")

    args = parser.parse_args(list(argv) if argv is not None else None)
    cmd = args.cmd or "status"

    drive_dir = Path(args.drive_dir).expanduser() if args.drive_dir else None
    aitherone_db = Path(args.aitherone_db).expanduser() if args.aitherone_db else None
    calendar_db = Path(args.calendar_db).expanduser() if args.calendar_db else None
    state_dir = Path(args.state_dir).expanduser() if args.state_dir else None
    state_file = default_state_file(state_dir)

    if cmd == "status":
        res = get_sync_status(
            aitherone_db=aitherone_db,
            drive_dir=drive_dir,
            calendar_db=calendar_db,
            state_dir=state_dir,
            nexus_url=args.nexus_url,
        )
    elif cmd == "mirror":
        res = mirror_aitherone_to_drive(
            db_path=aitherone_db,
            drive_dir=drive_dir,
            scope_override=args.scope,
            state_file=state_file,
        )
        res = {k: v for k, v in res.items() if k != "mirrored_map"}
    elif cmd == "ingest":
        res = ingest_all_to_nexus(
            aitherone_db=aitherone_db,
            drive_dir=drive_dir,
            calendar_db=calendar_db,
            mail_url=args.mail_url,
            nexus_url=args.nexus_url,
            state_file=state_file,
            scope_override=args.scope,
            force=bool(getattr(args, "force", False)),
        )
    elif cmd == "bundle":
        d_root = drive_dir or default_drive_dir()
        d_root.mkdir(parents=True, exist_ok=True)
        out_dir = Path(args.out_dir).expanduser() if getattr(args, "out_dir", None) else default_bundle_dir(state_dir)
        res = build_sync_bundle(
            d_root,
            out_dir,
            bundle_name=getattr(args, "name", None),
            seal=not bool(getattr(args, "no_seal", False)),
            key_path=default_seal_key_path(state_dir),
            use_awshare=not bool(getattr(args, "no_awshare", False)),
            state_file=state_file,
        )
    elif cmd == "apply":
        res = verify_and_apply_bundle(
            Path(args.bundle_path),
            Path(args.target),
            expected_pubkey=getattr(args, "pubkey", None),
        )
    elif cmd == "sync-all":
        res = run_sync_all(
            aitherone_db=aitherone_db,
            drive_dir=drive_dir,
            calendar_db=calendar_db,
            mail_url=args.mail_url,
            nexus_url=args.nexus_url,
            state_dir=state_dir,
            force=bool(getattr(args, "force", False)),
            create_bundle=bool(getattr(args, "bundle", False)),
            scope_override=args.scope,
        )
    else:
        parser.print_help()
        return 2

    _print_output(res, bool(getattr(args, "as_json", False)))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
