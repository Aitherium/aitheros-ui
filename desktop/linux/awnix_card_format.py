#!/usr/bin/env python3
"""awnix_card_format — Canonical cross-OS Decision Card, Fairy & Notification formatter.

Python parity twin of ``apps/desk/electron/fairy-attention.cjs`` + ``notify-policy.cjs``:
  - Strips raw HTML, ``<style>``/``<script>``, oversized ``<img src="data:image/...;base64,...">``
    tags (complete or truncated), leaked email/Trustifi CSS rules, and inline markdown.
  - Clips on word boundaries (never mid-word like ``A commen`` or ``curren``).
  - Extracts clean ``(agent, host)`` provenance from dict or string ``card["source"]``.
  - Extracts clickable external ``http(s)`` links (GitHub issues/PRs first, skipping loopback/internal).
  - Preserves option ``consequence`` and ``recommended`` across all Linux surfaces
    (``awnix-fairy-voice``, ``awnix-shell-mode``, ``awnix-decisions``).
  - Reads BOTH per-card ``~/.aither/decisions/d-*.json`` files AND legacy ``decisions.json``.
  - Owns canonical cross-OS Companion Mode state (Fairy / Avatar / Both / Off + Alerts/DND)
    backed by ``~/.config/Desk/avatar-dock.json``, ``~/.config/awnix/fairy-alerts.json``,
    ``~/.config/Desk/orb.json``, and ``~/.aither/desk-companion.json``.
"""

from __future__ import annotations

import html as _html
import json
import os
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_STYLE_SCRIPT_RE = re.compile(r"<(style|script)\b[^>]*>[\s\S]*?</\1>", re.IGNORECASE)
_IMG_DATA_URI_RE = re.compile(
    r"<img\b[^>\n]*src\s*=\s*[\"']?data:image/[^\"'\s>\n]*[^>\n]*>?", re.IGNORECASE
)
_DATA_URI_RE = re.compile(r"data:image/[a-z0-9.+-]+;base64,[A-Za-z0-9+/=….-]*", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9:_-]*(?:\s+[^>\n]*)?>")
_TRUNC_TAG_RE = re.compile(r"<[a-zA-Z][a-zA-Z0-9:_-]*\s+[^>\n]{10,}(?=\n|$)")
_CSS_RULE_RE = re.compile(
    r"(?:^|[\s;])(?:[a-z0-9_-]*[.#][a-z0-9_.:-]+(?:\s*,\s*[a-z0-9_.#:-]+)*)\s*\{[^}]{0,1200}(?:\}|$)",
    re.IGNORECASE,
)
_DUP_IMG_RE = re.compile(r"(?:\[embedded image\]\s*){2,}")
_CARD_URL_RE = re.compile(r"https?://[^\s<>\"'`)\]]+", re.IGNORECASE)
_GH_ISSUE_RE = re.compile(
    r"^https?://github\.com/[^/]+/[^/]+/(issues|pull)/(\d+)(?:[/?#].*)?$", re.IGNORECASE
)
_SUBJECT_LINE_RE = re.compile(r"^subject:\s*(.+)$", re.IGNORECASE)
_RUNAWAY_COST_RE = re.compile(r"~?\$\d{10,}(?:\.\d+)?")
_RUNAWAY_DIGITS_RE = re.compile(r"\d{18,}")


def sanitize_card_text(raw: Any) -> str:
    """Strip HTML, base64 data URIs, leaked CSS, and inline markdown cleanly."""
    s = str("" if raw is None else raw)
    if not s:
        return ""
    s = _STYLE_SCRIPT_RE.sub(" ", s)
    s = _IMG_DATA_URI_RE.sub("[embedded image]", s)
    s = _DATA_URI_RE.sub("[embedded image]", s)
    s = _HTML_TAG_RE.sub(" ", s)
    s = _TRUNC_TAG_RE.sub(" ", s)
    s = _html.unescape(s).replace("\xa0", " ")
    s = _CSS_RULE_RE.sub(" ", s)
    s = _DUP_IMG_RE.sub("[embedded image] ", s)
    s = _RUNAWAY_COST_RE.sub("~est. cost", s)
    s = _RUNAWAY_DIGITS_RE.sub("…", s)
    s = re.sub(r"`([^`\n]+)`", r"\1", s)
    s = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", s)
    s = re.sub(r"__([^_\n]+)__", r"\1", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]{2,}", " ", ln).strip() for ln in s.split("\n")]
    out_lines: List[str] = []
    for ln in lines:
        if ln:
            out_lines.append(ln)
        elif out_lines and out_lines[-1] != "":
            out_lines.append("")
    return "\n".join(out_lines).strip()


def clip_word(text: Any, limit: int) -> str:
    """Clip text at a clean word/line boundary (never mid-word)."""
    t = re.sub(r"[ \t]+\n", "\n", str("" if text is None else text)).strip()
    if limit <= 1 or len(t) <= limit:
        return t
    hard = t[: limit - 1]
    min_cut = int((limit - 1) * 0.72)
    cut = max(hard.rfind(" "), hard.rfind("\n"))
    body = hard[:cut].rstrip() if cut >= min_cut else hard.rstrip()
    return body.rstrip(",;: ") + "…"


def extract_source(card: Optional[Dict[str, Any]], fallback_agent: str = "aither") -> Tuple[str, str]:
    """Return ``(agent, host)`` from a card, handling both string and dict ``source``."""
    if not isinstance(card, dict):
        return fallback_agent, ""
    src = card.get("source")
    agent = ""
    host = ""
    if isinstance(src, dict):
        agent = str(
            src.get("agent")
            or src.get("service")
            or src.get("app")
            or src.get("name")
            or src.get("origin")
            or ""
        ).strip()
        host = str(src.get("host") or src.get("node") or src.get("machine") or "").strip()
    elif isinstance(src, str):
        agent = src.strip()
    if not agent:
        agent = str(
            card.get("agent")
            or card.get("origin")
            or card.get("service")
            or card.get("app")
            or fallback_agent
        ).strip()
    if not host:
        host = str(card.get("host") or card.get("hostname") or card.get("node") or "").strip()
    return (agent or fallback_agent)[:80], host[:80]


def face_summary(raw: Any, title: str = "", limit: int = 560) -> str:
    """Clean a card summary for the compact card face: drop redundant ``Subject:`` lines."""
    clean = sanitize_card_text(raw)
    if not clean:
        return ""
    title_low = str(title or "").lower()
    kept: List[str] = []
    for ln in clean.split("\n"):
        m = _SUBJECT_LINE_RE.match(ln.strip())
        if m and m.group(1) and m.group(1).strip().lower() in title_low:
            continue
        kept.append(ln)
    merged = "\n".join(kept).strip() or clean
    return clip_word(merged, limit)


def _label_for_url(url: str, prefix: str = "") -> str:
    m = _GH_ISSUE_RE.match(url)
    if m:
        kind = "PR" if m.group(1).lower() == "pull" else "Issue"
        return f"{kind} #{m.group(2)} ↗"
    clean_pref = re.sub(r"[:\s]+$", "", str(prefix or "")).strip()
    if clean_pref and len(clean_pref) <= 20:
        return f"{clean_pref[0].upper()}{clean_pref[1:]} ↗"
    try:
        host = (urllib.parse.urlparse(url).hostname or "").removeprefix("www.")
        return f"{host} ↗" if host else "Open link ↗"
    except Exception:
        return "Open link ↗"


def extract_links(card: Optional[Dict[str, Any]], max_links: int = 3) -> List[Dict[str, str]]:
    """Extract clickable external http(s) links from facts/summary/detail (GitHub first)."""
    if not isinstance(card, dict) or str(card.get("kind") or "").lower() == "credential":
        return []
    seen: set[str] = set()
    found: List[Tuple[int, str, str]] = []

    def _scan(raw: Any, allow_prefix: bool) -> None:
        text = str(raw or "")
        if not text:
            return
        for m in _CARD_URL_RE.finditer(text):
            url = m.group(0).rstrip(".,;:!?")
            if not url.lower().startswith(("http://", "https://")) or url in seen:
                continue
            try:
                host = (urllib.parse.urlparse(url).hostname or "").lower()
                if (
                    not host
                    or "." not in host
                    or host in ("localhost", "127.0.0.1", "0.0.0.0")
                    or host.startswith("127.")
                    or host.endswith((".local", ".internal"))
                ):
                    continue
            except Exception:
                continue
            seen.add(url)
            before = text[: m.start()].strip() if allow_prefix else ""
            pref = before if re.match(r"^[A-Za-z][A-Za-z0-9 _-]{0,18}:$", before) else ""
            prio = 0 if _GH_ISSUE_RE.match(url) else 1
            found.append((prio, url, _label_for_url(url, pref)))

    for lk in (card.get("links") or []):
        if isinstance(lk, dict) and lk.get("url"):
            _scan(lk["url"], False)
        elif isinstance(lk, str):
            _scan(lk, False)
    if card.get("url"):
        _scan(card["url"], False)
    for f in (card.get("facts") or []):
        if isinstance(f, str):
            _scan(f, True)
    _scan(card.get("summary"), False)
    _scan(card.get("detail"), False)
    found.sort(key=lambda item: item[0])
    return [{"url": u, "label": lbl} for _, u, lbl in found[:max_links]]


def normalize_options(card: Optional[Dict[str, Any]], max_options: int = 6) -> List[Dict[str, Any]]:
    """Normalize card options preserving ``recommended`` and sanitized word-clipped ``consequence``."""
    if not isinstance(card, dict):
        return []
    raw_opts = card.get("options") if isinstance(card.get("options"), list) else []
    default_key = str(card.get("default_key") or card.get("defaultKey") or "").strip().lower()
    out: List[Dict[str, Any]] = []
    any_rec = False
    for o in raw_opts[:max_options]:
        if isinstance(o, dict):
            key = str(o.get("key") or o.get("id") or o.get("label") or "").strip()
            if not key:
                continue
            label = clip_word(sanitize_card_text(o.get("label") or o.get("title") or key), 120)
            cons = clip_word(sanitize_card_text(o.get("consequence") or ""), 280)
            if cons.lower().strip(". ") == label.lower().strip(". "):
                cons = ""
            rec = bool(o.get("recommended"))
            if rec:
                any_rec = True
            out.append({"key": key, "label": label or key, "consequence": cons, "recommended": rec})
        elif isinstance(o, str) and o.strip():
            k = o.strip()
            out.append({"key": k, "label": k, "consequence": "", "recommended": False})
    if not any_rec and default_key:
        for o in out:
            if o["key"].lower() == default_key:
                o["recommended"] = True
                break
    return out


def read_local_decision_cards(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Read open cards from BOTH ``~/.aither/decisions/d-*.json`` and ``decisions.json``."""
    base = home or Path.home()
    aither = base / ".aither"
    by_id: Dict[str, Dict[str, Any]] = {}

    dec_dir = aither / "decisions"
    if dec_dir.is_dir():
        try:
            for p in sorted(dec_dir.glob("d-*.json")):
                try:
                    raw = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                except Exception:
                    continue
                if isinstance(raw, dict) and raw.get("id"):
                    st = str(raw.get("status") or "open").strip().lower()
                    if st in ("", "open", "pending", "waiting"):
                        by_id[str(raw["id"])] = raw
        except OSError:
            pass

    for single in (aither / "decisions.json", aither / "state" / "decisions.json"):
        if not single.is_file():
            continue
        try:
            raw = json.loads(single.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        items = raw.get("decisions") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        for item in (items or []):
            if isinstance(item, dict) and item.get("id"):
                st = str(item.get("status") or "open").strip().lower()
                if st in ("", "open", "pending", "waiting"):
                    by_id.setdefault(str(item["id"]), item)

    cards = list(by_id.values())
    cards.sort(key=lambda c: float(c.get("created_at") or c.get("createdAt") or 0), reverse=True)
    return cards


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


VALID_COMPANION_MODES = ("both", "swarm", "fairy", "avatar", "off")


def companion_state(home: Optional[Path] = None) -> Dict[str, Any]:
    """Read unified cross-OS Fairy / Avatar / Notification state."""
    h = home or Path.home()
    dock_path = h / ".config" / "Desk" / "avatar-dock.json"
    alerts_path = h / ".config" / "awnix" / "fairy-alerts.json"
    mode = "both"
    explicit = False
    display_swarm = 6
    if dock_path.is_file():
        try:
            d = json.loads(dock_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(d, dict):
                m = str(d.get("displayMode") or "both").strip().lower()
                if m in ("both", "swarm", "avatar", "fairy", "orb", "off", "none", "hidden"):
                    mode = "fairy" if m == "orb" else ("off" if m in ("none", "hidden") else m)
                explicit = bool(d.get("explicit"))
                raw_sw = d.get("displaySwarm")
                if isinstance(raw_sw, (int, float)) and not isinstance(raw_sw, bool):
                    display_swarm = max(1, min(12, int(raw_sw)))
        except Exception:
            pass
    alerts_on = True
    if alerts_path.is_file():
        try:
            a = json.loads(alerts_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(a, dict) and "enabled" in a:
                alerts_on = bool(a.get("enabled"))
        except Exception:
            pass
    return {
        "displayMode": mode,
        "displaySwarm": display_swarm,
        "explicit": explicit,
        "fairy": mode in ("both", "swarm", "fairy"),
        "avatar": mode in ("both", "swarm", "avatar"),
        "swarm": mode == "swarm",
        "alerts_enabled": alerts_on,
    }


def set_companion_mode(mode: str, home: Optional[Path] = None, *, display_swarm: Optional[int] = None) -> Dict[str, Any]:
    """Persist unified Companion Mode across Desk + awnix configs (portable ``~`` paths)."""
    m = str(mode or "both").strip().lower()
    if m == "orb":
        m = "fairy"
    elif m in ("none", "hidden"):
        m = "off"
    if m not in VALID_COMPANION_MODES:
        raise ValueError(f"invalid companion mode: {mode!r}")

    h = home or Path.home()
    want_fairy = m in ("both", "swarm", "fairy")
    want_avatar = m in ("both", "swarm", "avatar")
    want_swarm = m == "swarm"

    # 1. ~/.config/Desk/avatar-dock.json
    dock_path = h / ".config" / "Desk" / "avatar-dock.json"
    dock: Dict[str, Any] = {}
    if dock_path.is_file():
        try:
            raw = json.loads(dock_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(raw, dict):
                dock = raw
        except Exception:
            pass
    dock["displayMode"] = m
    dock["singleFairyMigrated"] = True
    if display_swarm is not None:
        dock["displaySwarm"] = max(1, min(12, int(display_swarm)))
    elif want_swarm and "displaySwarm" not in dock:
        dock["displaySwarm"] = 6
    dock["explicit"] = True
    dock["updated_at"] = time.time()
    _atomic_write_json(dock_path, dock)

    # 2. ~/.aither/desk-companion.json
    comp_path = h / ".aither" / "desk-companion.json"
    comp: Dict[str, Any] = {}
    if comp_path.is_file():
        try:
            raw = json.loads(comp_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(raw, dict):
                comp = raw
        except Exception:
            pass
    comp["avatarHidden"] = not want_avatar
    comp["companion"] = "both" if m == "swarm" else m
    _atomic_write_json(comp_path, comp)

    # 3. ~/.config/Desk/orb.json (preserve headless card.mode="off" on Linux so awnix-fairy-voice owns bubbles)
    orb_path = h / ".config" / "Desk" / "orb.json"
    if orb_path.is_file():
        try:
            orb = json.loads(orb_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(orb, dict):
                orb["visible"] = want_fairy
                orb["swarm"] = want_swarm
                orb["cluster"] = want_swarm
                _atomic_write_json(orb_path, orb)
        except Exception:
            pass

    return companion_state(h)


def set_fairy_alerts_enabled(enabled: bool, home: Optional[Path] = None) -> Dict[str, Any]:
    """Toggle Fairy voice/bubble notifications (and synced mako mode) cleanly."""
    h = home or Path.home()
    alerts_path = h / ".config" / "awnix" / "fairy-alerts.json"
    _atomic_write_json(alerts_path, {"enabled": bool(enabled), "updated_at": time.time()})
    return companion_state(h)
