"""Single source of truth for bidirectional AitherOS Workspace Link & Sync.

Reconciles state cleanly across:
- ``~/.aither/workspace.json``
- ``~/.config/awnix/workspace.json``
- ``~/.aither/auth.json`` (NEVER prints, logs, or returns tokens)
- ``~/.aither/settings.json`` (optional ``awsettings`` mirror when present)
- ``https://app.aitherium.com`` (when authenticated)

Stdlib-only.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple


DEFAULT_PORTAL_URL = "https://app.aitherium.com"
DEFAULT_API_BASE_URL = "https://api.aitherium.com"
DEFAULT_OIDC_ISSUER = "https://idp.aitherium.com"
_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_TOKEN_KEY_RE = re.compile(r"(token|secret|password|authorization|cookie)", re.I)


def _home_path(home: Optional[Path | str] = None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slugify(value: Any, fallback: str = "") -> str:
    s = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    s = _SLUG_RE.sub("-", s).strip("-")
    s = re.sub(r"-{2,}", "-", s)
    return s or fallback


def _atomic_write_json(path: Path, payload: Dict[str, Any], mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    text = json.dumps(payload, indent=2) + "\n"
    tmp.write_text(text, encoding="utf-8")
    try:
        os.chmod(tmp, mode)
    except OSError:
        pass
    os.replace(tmp, path)


def _read_json_strict(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Read a JSON object from ``path``; return ``(None, None)`` if missing."""
    if not path.exists():
        return None, None
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"{path.name}: {exc.strerror or exc}"
    if not raw.strip():
        return {}, None
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return None, f"{path.name}: invalid JSON ({exc})"
    if not isinstance(data, dict):
        return None, f"{path.name}: expected JSON object"
    return data, None


def _load_awnix_sso() -> Any:
    here = Path(__file__).resolve().parent
    for cand in (here, Path.home() / ".local" / "bin"):
        s = str(cand)
        if cand.is_dir() and s not in sys.path:
            sys.path.insert(0, s)
    try:
        import awnix_sso as _sso  # type: ignore

        return _sso
    except Exception:
        return None


def _collect_secret_values(auth_doc: Optional[Dict[str, Any]]) -> List[str]:
    secrets: List[str] = []

    def _walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str) and v.strip() and len(v.strip()) >= 8 and _TOKEN_KEY_RE.search(str(k)):
                    secrets.append(v.strip())
                else:
                    _walk(v)
        elif isinstance(obj, list):
            for item in obj:
                _walk(item)

    if isinstance(auth_doc, dict):
        _walk(auth_doc)
    return sorted(set(secrets), key=len, reverse=True)


def _sanitize_error(msg: Any, secrets: Sequence_Like = ()) -> Optional[str]:
    text = str(msg or "").strip()
    if not text:
        return None
    for secret in secrets:
        if secret and secret in text:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/=]+", r"\1[REDACTED]", text)
    return text[:240]


Sequence_Like = Tuple[str, ...] | List[str]


def _extract_auth_info(auth_doc: Optional[Dict[str, Any]], home: Path) -> Dict[str, Any]:
    """Inspect ``auth.json`` safely; token stays strictly in-memory for outbound sync calls."""
    if not isinstance(auth_doc, dict) or not auth_doc:
        return {"authenticated": False, "token": "", "user_label": "", "workspaces": [], "secrets": []}

    secrets = _collect_secret_values(auth_doc)
    token = ""
    user_label = ""
    raw_ws: List[Dict[str, Any]] = []

    sso = _load_awnix_sso()
    if sso is not None:
        try:
            tokens = sso.read_auth_store_tokens(auth_path=home / ".aither" / "auth.json")
            if tokens:
                token = str(tokens[0].get("token") or "").strip()
        except Exception:
            pass
        try:
            user_label = str(sso.resolve_auth_user_label(auth_doc) or "").strip()
        except Exception:
            pass

    if not token:
        for key in ("access_token", "token"):
            val = str(auth_doc.get(key) or "").strip()
            if val:
                token = val
                break

    if not token and isinstance(auth_doc.get("profiles"), dict):
        profs = auth_doc["profiles"]
        active = str(auth_doc.get("active_profile") or "").strip()
        order = [active, *profs.keys()] if active else list(profs.keys())
        for name in order:
            if not name or str(name).strip().lower() == "local":
                continue
            prof = profs.get(name)
            if not isinstance(prof, dict):
                continue
            for key in ("access_token", "token"):
                val = str(prof.get(key) or "").strip()
                if val:
                    token = val
                    break
            if token:
                break

    if not user_label:
        for obj in (auth_doc, auth_doc.get("user") if isinstance(auth_doc.get("user"), dict) else {}):
            for key in ("email", "username", "name"):
                val = str(obj.get(key) or "").strip()
                if val and val.lower() not in ("local", "root"):
                    user_label = val
                    break
            if user_label:
                break

    ws_list = auth_doc.get("workspaces")
    if isinstance(ws_list, list):
        for item in ws_list:
            if isinstance(item, dict):
                raw_ws.append(item)

    if isinstance(auth_doc.get("profiles"), dict):
        for pname, pval in auth_doc["profiles"].items():
            if str(pname).strip().lower() == "local" or not isinstance(pval, dict):
                continue
            tid = str(pval.get("tenant_id") or "").strip()
            slug = str(pval.get("tenant_slug") or pval.get("slug") or "").strip()
            if tid or slug:
                raw_ws.append(
                    {
                        "id": str(pval.get("workspace_id") or slug or tid),
                        "slug": slug or tid,
                        "name": str(pval.get("tenant_name") or pval.get("name") or slug or tid),
                        "tenant_id": tid,
                        "portal_url": str(pval.get("portal_url") or ""),
                    }
                )

    authenticated = bool(token)
    if not authenticated and (
        str(auth_doc.get("refresh_token") or "").strip()
        or str(auth_doc.get("email") or "").strip()
        or (isinstance(auth_doc.get("user"), dict) and str(auth_doc["user"].get("email") or "").strip())
    ):
        authenticated = True

    return {
        "authenticated": authenticated,
        "token": token,
        "user_label": user_label,
        "workspaces": raw_ws,
        "secrets": secrets,
    }


def _normalize_workspace(
    doc: Optional[Dict[str, Any]],
    *,
    fallback_local: bool = True,
) -> Dict[str, Any]:
    d = doc if isinstance(doc, dict) else {}
    raw_id = str(d.get("id") or "").strip()
    raw_slug = _slugify(d.get("slug") or raw_id, "")
    raw_tid = str(d.get("tenant_id") or d.get("tenant") or "").strip()
    raw_name = str(d.get("name") or d.get("brand") or "").strip()
    explicit_standalone = d.get("standalone")

    is_local = (
        (explicit_standalone is True and not raw_tid and raw_slug in ("", "local"))
        or (raw_id.lower() == "local")
        or (raw_slug == "local" and not raw_tid)
        or (fallback_local and not raw_id and not raw_slug and not raw_tid and not raw_name)
    )

    if is_local:
        return {
            "schema_version": 1,
            "id": "local",
            "slug": "local",
            "name": raw_name or "On This PC",
            "brand": str(d.get("brand") or raw_name or "On This PC"),
            "tenant_id": "",
            "standalone": True,
            "portal_url": "",
            "api_base_url": "",
            "oidc_issuer": "",
            "updated_at": str(d.get("updated_at") or ""),
        }

    slug = raw_slug or _slugify(raw_tid, "aitherium")
    if slug in ("aitherium", "aither", "aitheros", "platform"):
        default_name = "Aitherium"
        default_portal = DEFAULT_PORTAL_URL
        default_api = DEFAULT_API_BASE_URL
        default_tid = raw_tid or "tnt_aitherium"
    elif "garg" in slug or "garg" in raw_tid.lower():
        slug = "garg"
        default_name = "GargBot"
        default_portal = "https://garg.aitherium.com"
        default_api = "https://garg-api.aitherium.com"
        default_tid = raw_tid or "tnt_garg"
    elif "uprize" in slug or "uprize" in raw_tid.lower():
        slug = "uprize"
        default_name = "UprizeOS"
        default_portal = f"{DEFAULT_PORTAL_URL}/uprize"
        default_api = DEFAULT_API_BASE_URL
        default_tid = raw_tid or "tnt_uprize"
    else:
        default_name = raw_name or slug.replace("-", " ").title() or "Workspace"
        default_portal = f"https://{slug}.aitherium.com" if slug else DEFAULT_PORTAL_URL
        default_api = DEFAULT_API_BASE_URL
        default_tid = raw_tid or f"tnt_{slug.replace('-', '_')}"

    name = raw_name or default_name
    out: Dict[str, Any] = {
        "schema_version": 1,
        "id": raw_id or slug,
        "slug": slug,
        "name": name,
        "brand": str(d.get("brand") or name),
        "tenant_id": default_tid,
        "standalone": False,
        "portal_url": str(d.get("portal_url") or default_portal).strip(),
        "api_base_url": str(d.get("api_base_url") or default_api).strip(),
        "oidc_issuer": str(d.get("oidc_issuer") or DEFAULT_OIDC_ISSUER).strip(),
        "updated_at": str(d.get("updated_at") or ""),
    }
    for extra in ("brand_subtitle", "accent", "theme", "tier"):
        if extra in d and d[extra] is not None:
            out[extra] = d[extra]
    return out


def _workspace_identity(ws: Dict[str, Any]) -> Tuple[str, str, str, bool]:
    return (
        str(ws.get("id") or "").strip(),
        str(ws.get("slug") or "").strip().lower(),
        str(ws.get("tenant_id") or "").strip(),
        bool(ws.get("standalone")),
    )


def _merge_workspaces(*groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    out: List[Dict[str, Any]] = []
    for grp in groups:
        for raw in grp or []:
            if not isinstance(raw, dict):
                continue
            norm = _normalize_workspace(raw, fallback_local=False)
            key = str(norm.get("id") or norm.get("slug") or "").strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "id": norm["id"],
                    "slug": norm["slug"],
                    "name": norm["name"],
                    "tenant_id": norm["tenant_id"],
                    "standalone": norm["standalone"],
                    "portal_url": norm["portal_url"],
                }
            )
    return out


def _parse_iso_epoch(raw: Any) -> float:
    s = str(raw or "").strip()
    if not s:
        return 0.0
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return datetime.fromisoformat(s).timestamp()
    except Exception:
        return 0.0


def _pick_authoritative_doc(
    aither_doc: Optional[Dict[str, Any]],
    cfg_doc: Optional[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Return ``(chosen_doc, diverged)`` between the two canonical workspace files."""
    if aither_doc is None and cfg_doc is None:
        return None, False
    if aither_doc is None:
        return cfg_doc, True
    if cfg_doc is None:
        return aither_doc, True
    norm_a = _normalize_workspace(aither_doc)
    norm_b = _normalize_workspace(cfg_doc)
    diverged = _workspace_identity(norm_a) != _workspace_identity(norm_b)
    if not diverged:
        return aither_doc, False
    ts_a = _parse_iso_epoch(aither_doc.get("updated_at"))
    ts_b = _parse_iso_epoch(cfg_doc.get("updated_at"))
    if ts_b > ts_a:
        return cfg_doc, True
    return aither_doc, True


def _paths(home: Path) -> Dict[str, Path]:
    return {
        "aither_ws": home / ".aither" / "workspace.json",
        "cfg_ws": home / ".config" / "awnix" / "workspace.json",
        "auth": home / ".aither" / "auth.json",
        "sync_state": home / ".config" / "awnix" / "workspace-sync.json",
        "settings": home / ".aither" / "settings.json",
    }


def _read_awsettings_mirror(path: Path) -> Optional[Dict[str, Any]]:
    doc, err = _read_json_strict(path)
    if err or not isinstance(doc, dict):
        return None
    return doc


def _update_awsettings_mirror(path: Path, active_ws: Dict[str, Any]) -> None:
    """Update ``workspace`` metadata inside ``~/.aither/settings.json`` only if it already exists."""
    if not path.exists():
        return
    doc, err = _read_json_strict(path)
    if err or not isinstance(doc, dict):
        return
    doc["active_workspace"] = active_ws["id"]
    doc["active_workspace_slug"] = active_ws["slug"]
    doc["workspace_updated_at"] = active_ws.get("updated_at") or _utc_now_iso()
    _atomic_write_json(path, doc, mode=0o600)


def get_workspace_state(home: Optional[Path | str] = None) -> Dict[str, Any]:
    """Return honest unified Workspace Link & Sync state (never includes tokens)."""
    h = _home_path(home)
    p = _paths(h)
    errors: List[str] = []

    aither_doc, err_a = _read_json_strict(p["aither_ws"])
    cfg_doc, err_c = _read_json_strict(p["cfg_ws"])
    auth_doc, err_auth = _read_json_strict(p["auth"])
    sync_doc, err_sync = _read_json_strict(p["sync_state"])

    for e in (err_a, err_c, err_auth, err_sync):
        if e:
            errors.append(e)

    auth_info = _extract_auth_info(auth_doc, h)
    secrets = auth_info["secrets"]
    authenticated = bool(auth_info["authenticated"])

    chosen_doc, diverged = _pick_authoritative_doc(aither_doc, cfg_doc)
    active_ws = _normalize_workspace(chosen_doc, fallback_local=True)

    # Include awsettings workspace hint only as non-destructive list entry if present
    settings_doc = _read_awsettings_mirror(p["settings"])
    settings_ws: List[Dict[str, Any]] = []
    if settings_doc and str(settings_doc.get("active_workspace") or "").strip():
        wid = str(settings_doc["active_workspace"]).strip()
        wslug = str(settings_doc.get("active_workspace_slug") or wid).strip()
        settings_ws.append({"id": wid, "slug": wslug, "name": wslug.replace("-", " ").title()})

    cached_remote = (sync_doc or {}).get("cached_workspaces") if isinstance(sync_doc, dict) else []
    if not isinstance(cached_remote, list):
        cached_remote = []

    workspaces = _merge_workspaces(
        [active_ws] if active_ws.get("id") else [],
        cached_remote,
        auth_info["workspaces"],
        settings_ws,
        [{"id": "local", "slug": "local", "name": "On This PC", "standalone": True}],
    )

    last_synced_at = str((sync_doc or {}).get("last_synced_at") or "").strip() or None
    last_sync_status = str((sync_doc or {}).get("last_sync_status") or "").strip().lower()
    last_sync_error = _sanitize_error((sync_doc or {}).get("error"), secrets)
    pending_changes = bool(diverged or (sync_doc or {}).get("pending_changes"))

    portal_url = str(active_ws.get("portal_url") or DEFAULT_PORTAL_URL).strip() or DEFAULT_PORTAL_URL

    if errors:
        status = "error"
        error_msg = _sanitize_error("; ".join(errors), secrets)
    elif active_ws.get("standalone") and not authenticated:
        status = "unauthenticated"
        error_msg = last_sync_error
    elif not authenticated:
        status = "unauthenticated"
        error_msg = last_sync_error
    elif active_ws.get("standalone"):
        status = "local-only"
        error_msg = last_sync_error
    elif last_sync_status == "unauthenticated":
        status = "unauthenticated"
        error_msg = last_sync_error
    elif last_sync_status == "online" and not last_sync_error:
        status = "online"
        error_msg = None
    elif last_sync_status == "error":
        status = "error"
        error_msg = last_sync_error
    else:
        status = "local-only"
        error_msg = last_sync_error

    return {
        "status": status,
        "authenticated": authenticated,
        "user_label": auth_info["user_label"],
        "active_workspace": active_ws,
        "workspaces": workspaces,
        "portal_url": portal_url,
        "last_synced_at": last_synced_at,
        "pending_changes": pending_changes,
        "error": error_msg,
    }


def set_active_workspace(
    workspace_id: str,
    *,
    home: Optional[Path | str] = None,
    label: Optional[str] = None,
    slug: Optional[str] = None,
    portal_url: Optional[str] = None,
    tenant_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Atomically switch the active workspace in both canonical workspace JSON files."""
    h = _home_path(home)
    p = _paths(h)
    clean_id = str(workspace_id or "").strip()
    if not clean_id:
        state = get_workspace_state(home=h)
        state["status"] = "error"
        state["error"] = "workspace_id is required"
        return state

    aither_doc, _ = _read_json_strict(p["aither_ws"])
    cfg_doc, _ = _read_json_strict(p["cfg_ws"])
    sync_doc, _ = _read_json_strict(p["sync_state"])
    auth_doc, _ = _read_json_strict(p["auth"])
    auth_info = _extract_auth_info(auth_doc, h)

    existing_base, _ = _pick_authoritative_doc(aither_doc, cfg_doc)
    base_extra: Dict[str, Any] = {}
    if isinstance(existing_base, dict):
        for k in ("brand_subtitle", "accent", "theme", "tier"):
            if k in existing_base:
                base_extra[k] = existing_base[k]

    # Reuse known metadata from cached/auth workspaces if matching ID/slug
    known: Dict[str, Any] = {}
    for src in (
        (sync_doc or {}).get("cached_workspaces") if isinstance(sync_doc, dict) else [],
        auth_info["workspaces"],
    ):
        for item in src or []:
            if isinstance(item, dict) and (
                str(item.get("id") or "").strip().lower() == clean_id.lower()
                or str(item.get("slug") or "").strip().lower() == clean_id.lower()
            ):
                known = dict(item)
                break
        if known:
            break

    is_local = clean_id.lower() == "local" or (slug or "").strip().lower() == "local"
    now_iso = _utc_now_iso()
    merged_in: Dict[str, Any] = {
        **base_extra,
        **known,
        "id": "local" if is_local else clean_id,
        "slug": "local" if is_local else (_slugify(slug or known.get("slug") or clean_id, "aitherium")),
        "standalone": is_local,
        "updated_at": now_iso,
    }
    if label:
        merged_in["name"] = str(label).strip()
        merged_in["brand"] = str(label).strip()
    if portal_url:
        merged_in["portal_url"] = str(portal_url).strip()
    if tenant_id is not None:
        merged_in["tenant_id"] = str(tenant_id).strip()

    ws_record = _normalize_workspace(merged_in, fallback_local=is_local)
    ws_record["updated_at"] = now_iso

    _atomic_write_json(p["aither_ws"], ws_record)
    _atomic_write_json(p["cfg_ws"], ws_record)
    _update_awsettings_mirror(p["settings"], ws_record)

    new_sync = dict(sync_doc) if isinstance(sync_doc, dict) else {}
    new_sync["pending_changes"] = bool(not is_local and auth_info["authenticated"])
    new_sync["updated_at"] = now_iso
    if is_local:
        new_sync["last_sync_status"] = "local-only"
        new_sync["error"] = None
    _atomic_write_json(p["sync_state"], new_sync)

    return get_workspace_state(home=h)


def _default_portal_base(active_ws: Dict[str, Any]) -> str:
    raw = str(active_ws.get("portal_url") or DEFAULT_PORTAL_URL).strip().rstrip("/")
    if not raw.startswith(("http://", "https://")):
        return DEFAULT_PORTAL_URL
    # Strip tenant subpaths like /uprize so /api/me/workspaces hits the portal root.
    m = re.match(r"^(https?://[^/]+)", raw)
    return m.group(1) if m else DEFAULT_PORTAL_URL


def sync_workspace_now(
    *,
    home: Optional[Path | str] = None,
    timeout: float = 4.0,
    opener: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Reconcile active workspace and workspace list against ``app.aitherium.com``."""
    h = _home_path(home)
    p = _paths(h)
    now_iso = _utc_now_iso()

    aither_doc, err_a = _read_json_strict(p["aither_ws"])
    cfg_doc, err_c = _read_json_strict(p["cfg_ws"])
    auth_doc, err_auth = _read_json_strict(p["auth"])
    sync_doc, _ = _read_json_strict(p["sync_state"])

    if err_a or err_c or err_auth:
        state = get_workspace_state(home=h)
        state["status"] = "error"
        return state

    auth_info = _extract_auth_info(auth_doc, h)
    secrets = auth_info["secrets"]
    token = auth_info["token"]

    # First reconcile any divergence between ~/.aither/workspace.json and ~/.config/awnix/workspace.json
    chosen_doc, diverged = _pick_authoritative_doc(aither_doc, cfg_doc)
    active_ws = _normalize_workspace(chosen_doc, fallback_local=True)
    if diverged:
        active_ws["updated_at"] = active_ws.get("updated_at") or now_iso
        _atomic_write_json(p["aither_ws"], active_ws)
        _atomic_write_json(p["cfg_ws"], active_ws)
        _update_awsettings_mirror(p["settings"], active_ws)

    new_sync: Dict[str, Any] = dict(sync_doc) if isinstance(sync_doc, dict) else {}
    pending = bool(diverged or new_sync.get("pending_changes"))

    if not auth_info["authenticated"] or not token:
        new_sync["last_sync_status"] = "unauthenticated"
        new_sync["error"] = None
        new_sync["pending_changes"] = False
        new_sync["updated_at"] = now_iso
        _atomic_write_json(p["sync_state"], new_sync)
        return get_workspace_state(home=h)

    base = _default_portal_base(active_ws)
    url = f"{base}/api/me/workspaces"
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
        "User-Agent": "awdk/1.0",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    open_fn = opener or urllib.request.urlopen

    try:
        with open_fn(req, timeout=float(timeout)) as resp:
            status_code = int(getattr(resp, "status", 200) or 200)
            body = resp.read().decode("utf-8", errors="replace")
        if status_code >= 400:
            raise urllib.error.HTTPError(url, status_code, f"HTTP {status_code}", hdrs=None, fp=None)  # type: ignore[arg-type]
        parsed = json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code == 401:
            new_sync["last_sync_status"] = "unauthenticated"
            new_sync["error"] = "Session expired — please sign in again"
        else:
            new_sync["last_sync_status"] = "local-only"
            new_sync["error"] = _sanitize_error(f"Workspace sync HTTP {code}", secrets)
        new_sync["pending_changes"] = pending
        new_sync["updated_at"] = now_iso
        _atomic_write_json(p["sync_state"], new_sync)
        return get_workspace_state(home=h)
    except Exception as exc:
        new_sync["last_sync_status"] = "local-only"
        new_sync["error"] = _sanitize_error(f"Offline or sync failed: {exc}", secrets)
        new_sync["pending_changes"] = pending
        new_sync["updated_at"] = now_iso
        _atomic_write_json(p["sync_state"], new_sync)
        return get_workspace_state(home=h)

    raw_list: List[Any] = []
    remote_active: Optional[Dict[str, Any]] = None
    if isinstance(parsed, dict):
        cand = parsed.get("workspaces")
        if isinstance(cand, list):
            raw_list = cand
        act = parsed.get("active_workspace") or parsed.get("activeWorkspace")
        if isinstance(act, dict):
            remote_active = act
        elif isinstance(act, str) and act.strip():
            remote_active = next(
                (w for w in raw_list if isinstance(w, dict) and str(w.get("id") or w.get("slug") or "") == act.strip()),
                None,
            )
    elif isinstance(parsed, list):
        raw_list = parsed

    norm_remote = _merge_workspaces([w for w in raw_list if isinstance(w, dict)])
    new_sync["cached_workspaces"] = norm_remote
    new_sync["last_synced_at"] = now_iso
    new_sync["last_sync_status"] = "online"
    new_sync["error"] = None

    # Reconcile active workspace bidirectionally without clobbering newer pending local choice
    if remote_active is not None:
        rem_norm = _normalize_workspace(remote_active, fallback_local=False)
        local_ts = _parse_iso_epoch(active_ws.get("updated_at"))
        remote_ts = _parse_iso_epoch(remote_active.get("updated_at"))
        if _workspace_identity(rem_norm) == _workspace_identity(active_ws):
            pending = False
        elif not pending or remote_ts > local_ts:
            rem_norm["updated_at"] = remote_active.get("updated_at") or now_iso
            _atomic_write_json(p["aither_ws"], rem_norm)
            _atomic_write_json(p["cfg_ws"], rem_norm)
            _update_awsettings_mirror(p["settings"], rem_norm)
            pending = False
    elif not active_ws.get("standalone") and any(
        w["id"] == active_ws["id"] or w["slug"] == active_ws["slug"] for w in norm_remote
    ):
        matched = next(w for w in norm_remote if w["id"] == active_ws["id"] or w["slug"] == active_ws["slug"])
        enriched = _normalize_workspace({**active_ws, **matched, "updated_at": now_iso}, fallback_local=False)
        _atomic_write_json(p["aither_ws"], enriched)
        _atomic_write_json(p["cfg_ws"], enriched)
        _update_awsettings_mirror(p["settings"], enriched)
        pending = False
    else:
        pending = False if active_ws.get("standalone") else pending

    new_sync["pending_changes"] = pending
    new_sync["updated_at"] = now_iso
    _atomic_write_json(p["sync_state"], new_sync)
    return get_workspace_state(home=h)


__all__ = [
    "DEFAULT_PORTAL_URL",
    "get_workspace_state",
    "set_active_workspace",
    "sync_workspace_now",
]
