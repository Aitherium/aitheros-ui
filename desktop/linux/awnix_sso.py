#!/usr/bin/env python3
"""awnix_sso.py — Cross-OS Aitherium SSO & multi-profile auth.json parity helper.

Matches apps/desk/electron/desk-session.cjs & encasing-shell.cjs semantics:
  - Multi-profile fallback across ~/.aither/auth.json (skips loopback `local` key,
    non-Aitherium endpoints, and tokens within 5 minutes of expiry).
  - Fail-closed tenant isolation: customer tenant hosts (e.g. <tenant>.aitherium.com)
    NEVER inherit a foreign/platform token and mint handoffs scoped to their own
    origin with `expected_tenant`.
  - Fail-soft external SSO handoff URL upgrade via
    POST https://idp.aitherium.com/auth/handoff/mint ->
    <origin>/api/auth/local-handoff?ticket=...&return=...
  - Portable `Path.home()` paths (zero hardcoded usernames).
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence
import urllib.parse
import urllib.request

PROFILE_ORDER = ("portal", "cloud")
CANONICAL_PROFILE_ORDER = ("portal", "cloud", "local")
EXPIRY_SKEW_S = 5 * 60
DEFAULT_IDP_BASE = "https://idp.aitherium.com"
DEFAULT_HANDOFF_HOST = "https://app.aitherium.com"

FIRST_PARTY_PLATFORM_HOSTS = frozenset({
    "aitherium.com", "www", "app", "api", "idp", "mail", "relay", "pulse", "saga",
    "one", "os", "portal", "docs", "blog", "status", "cloud", "auth", "account",
    "accounts", "cdn", "static", "assets", "ws", "stream", "media", "studio",
    "live", "chat", "search", "code", "git", "hub", "console", "admin", "billing",
    "help", "support", "iris", "lyra", "atlas", "hera", "demiurge", "vera",
})

PLATFORM_HOME_TENANTS = frozenset({"platform", "tnt_aitherium", "aitherium"})

_LOGIN_PREFIXES = (
    "/login",
    "/auth/login",
    "/signin",
    "/sign-in",
    "/auth/signin",
    "/oidc/authorize",
)


def normalize_tenant(value: Any) -> str:
    return str(value or "").strip().lower()


def is_aitherium_hosted_url(raw_url: Any) -> bool:
    try:
        u = urllib.parse.urlsplit(str(raw_url or "").strip())
    except ValueError:
        return False
    if u.scheme.lower() != "https" or not u.hostname:
        return False
    host = u.hostname.lower()
    return host == "aitherium.com" or host.endswith(".aitherium.com")


def is_aitherium_login_url(raw_url: Any) -> bool:
    if not is_aitherium_hosted_url(raw_url):
        return False
    try:
        p = (urllib.parse.urlsplit(str(raw_url or "").strip()).path or "").lower()
    except ValueError:
        return False
    return any(p == pref or p.startswith(f"{pref}/") for pref in _LOGIN_PREFIXES)


def is_aitherium_endpoint(raw: Any) -> bool:
    return is_aitherium_hosted_url(raw)


def expected_tenant_for_url(raw_url: Any) -> str:
    """Derive a customer tenant slug from https://<tenant>.aitherium.com/..., else ''."""
    if not is_aitherium_hosted_url(raw_url):
        return ""
    try:
        host = (urllib.parse.urlsplit(str(raw_url or "").strip()).hostname or "").lower()
    except ValueError:
        return ""
    if host == "aitherium.com" or not host.endswith(".aitherium.com"):
        return ""
    sub = host[: -len(".aitherium.com")]
    if not sub or "." in sub or sub in FIRST_PARTY_PLATFORM_HOSTS:
        return ""
    return sub


def tenant_matches(
    expected_tenant: str,
    tenant_id: str = "",
    tenant_slug: str = "",
    *,
    is_platform_admin: bool = False,
) -> bool:
    """Fail-closed tenant compatibility check matching desk-session.cjs."""
    want = normalize_tenant(expected_tenant)
    if not want:
        return True
    tid = normalize_tenant(tenant_id)
    slug = normalize_tenant(tenant_slug)
    cands = set()
    for raw in (tid, slug):
        if not raw:
            continue
        cands.add(raw)
        cands.add(raw.replace("-", "_"))
        cands.add(raw.replace("_", "-"))
        if raw.startswith("tnt_"):
            bare = raw[4:]
            cands.add(bare)
            cands.add(bare.replace("_", "-"))
        else:
            cands.add(f"tnt_{raw.replace('-', '_')}")
    if not cands:
        return False
    want_norm = want.replace("-", "_")
    if want in cands or want_norm in cands:
        return True
    if want_norm.startswith("tnt_") and want_norm[4:] in cands:
        return True
    if not want_norm.startswith("tnt_") and f"tnt_{want_norm}" in cands:
        return True
    if is_platform_admin and tid in PLATFORM_HOME_TENANTS and want_norm in PLATFORM_HOME_TENANTS:
        return True
    return False


def _parse_iso_epoch(raw: Any) -> Optional[float]:
    s = str(raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _profile_tenant_info(name: str, profile: Dict[str, Any]) -> Dict[str, Any]:
    user = profile.get("user") if isinstance(profile.get("user"), dict) else {}
    tenant_id = normalize_tenant(profile.get("tenant_id") or user.get("tenant_id") or "")
    tenant_slug = normalize_tenant(profile.get("tenant_slug") or user.get("tenant_slug") or "")
    if not tenant_id and not tenant_slug and "::" in name:
        suffix = normalize_tenant("::".join(name.split("::")[1:]))
        if suffix:
            if suffix.startswith("tnt_"):
                tenant_id = suffix
            else:
                tenant_slug = suffix
    raw_roles = user.get("roles") if isinstance(user.get("roles"), list) else []
    roles = [normalize_tenant(r) for r in raw_roles]
    tier = normalize_tenant(profile.get("account_tier") or user.get("account_tier") or "")
    is_platform_admin = (
        tier == "platform_admin"
        or "super_admin" in roles
        or "platform_admin" in roles
    )
    return {
        "tenant_id": tenant_id,
        "tenant_slug": tenant_slug,
        "is_platform_admin": is_platform_admin,
    }


def pick_auth_store_tokens(
    text: str,
    *,
    now_s: Optional[float] = None,
    expected_tenant: str = "",
) -> List[Dict[str, Any]]:
    """Return all usable Aitherium bearer tokens from auth.json in priority order."""
    try:
        store = json.loads(str(text or ""))
    except Exception:
        return []
    if not isinstance(store, dict):
        return []
    profiles = store.get("profiles") if isinstance(store.get("profiles"), dict) else {}
    want_tenant = normalize_tenant(expected_tenant)
    now_val = datetime.now(timezone.utc).timestamp() if now_s is None else float(now_s)

    all_names = list(profiles.keys())
    order: List[str] = []
    if want_tenant:
        for name in all_names:
            if "::" in name and isinstance(profiles.get(name), dict):
                info = _profile_tenant_info(name, profiles[name])
                if tenant_matches(
                    want_tenant,
                    info["tenant_id"],
                    info["tenant_slug"],
                    is_platform_admin=info["is_platform_admin"],
                ):
                    order.append(name)
    active = store.get("active_profile")
    for name in [active, *PROFILE_ORDER, *all_names]:
        if isinstance(name, str) and name and name not in order:
            order.append(name)

    out: List[Dict[str, Any]] = []
    seen_tokens = set()
    for name in order:
        if name == "local":
            continue
        prof = profiles.get(name)
        if not isinstance(prof, dict):
            continue
        token = str(prof.get("access_token") or "").strip()
        if not token or token in seen_tokens:
            continue
        endpoint = prof.get("endpoint")
        # Tolerate profiles keyed by hostname (e.g. "api.aitherium.com") when endpoint is omitted
        if endpoint:
            if not is_aitherium_endpoint(endpoint):
                continue
        else:
            host_part = name.split("::", 1)[0].strip().lower()
            if host_part != "aitherium.com" and not host_part.endswith(".aitherium.com"):
                continue
        exp = _parse_iso_epoch(prof.get("expires_at"))
        if exp is not None and (exp - now_val) < EXPIRY_SKEW_S:
            continue
        info = _profile_tenant_info(name, prof)
        if want_tenant and not tenant_matches(
            want_tenant,
            info["tenant_id"],
            info["tenant_slug"],
            is_platform_admin=info["is_platform_admin"],
        ):
            continue
        seen_tokens.add(token)
        user = prof.get("user") if isinstance(prof.get("user"), dict) else {}
        out.append({
            "token": token,
            "profile": name,
            "username": str(user.get("username") or ""),
            "tenant_id": info["tenant_id"],
            "tenant_slug": info["tenant_slug"],
            "expires_at": exp,
        })
    return out


def auth_store_path(home: Optional[Path] = None) -> Path:
    base = home if home is not None else Path.home()
    return base / ".aither" / "auth.json"


def read_auth_store_tokens(
    *,
    auth_path: Optional[Path] = None,
    now_s: Optional[float] = None,
    expected_tenant: str = "",
) -> List[Dict[str, Any]]:
    path = auth_path if auth_path is not None else auth_store_path()
    try:
        return pick_auth_store_tokens(
            path.read_text(encoding="utf-8", errors="replace"),
            now_s=now_s,
            expected_tenant=expected_tenant,
        )
    except OSError:
        return []


def resolve_auth_profile(raw_auth: Any, *, allow_local: bool = True) -> Optional[Dict[str, Any]]:
    """Resolve the highest-priority auth.json profile per Interface Contract §1:
    active_profile -> portal -> cloud -> local (when allow_local) -> URL-keyed/other profiles.
    """
    auth = raw_auth
    if isinstance(raw_auth, str):
        try:
            auth = json.loads(raw_auth)
        except Exception:
            return None
    if not isinstance(auth, dict):
        return None
    profiles = auth.get("profiles") if isinstance(auth.get("profiles"), dict) else {}
    raw_order = [auth.get("active_profile"), *CANONICAL_PROFILE_ORDER, *profiles.keys()]
    seen = set()
    for name in raw_order:
        if not isinstance(name, str) or not name or name in seen:
            continue
        seen.add(name)
        if not allow_local and name == "local":
            continue
        prof = profiles.get(name)
        if not isinstance(prof, dict):
            continue
        tok = str(prof.get("access_token") or "").strip()
        if tok:
            return {"name": name, "profile": prof, "access_token": tok}
    return None


def resolve_auth_user_label(raw_auth: Any) -> str:
    """Resolve a human display label (userLabel) ignoring `local` and `root`."""
    auth = raw_auth
    if isinstance(raw_auth, str):
        try:
            auth = json.loads(raw_auth)
        except Exception:
            return ""
    if not isinstance(auth, dict):
        return ""
    profiles = auth.get("profiles") if isinstance(auth.get("profiles"), dict) else {}
    raw_order = [
        auth.get("active_profile"),
        "portal",
        "cloud",
        "api.aitherium.com",
        "idp.aitherium.com",
        *profiles.keys(),
    ]
    seen = set()
    for name in raw_order:
        if not isinstance(name, str) or not name or name == "local" or name in seen:
            continue
        seen.add(name)
        prof = profiles.get(name)
        if not isinstance(prof, dict):
            continue
        user = prof.get("user")
        if isinstance(user, dict):
            lbl = str(user.get("display_name") or user.get("username") or user.get("name") or "").strip()
            if lbl and lbl.lower() != "root":
                return lbl
    return ""


def mint_external_handoff_url(
    target_url: str,
    *,
    auth_path: Optional[Path] = None,
    tokens: Optional[Sequence[str]] = None,
    idp_base: str = DEFAULT_IDP_BASE,
    handoff_host: str = DEFAULT_HANDOFF_HOST,
    timeout: float = 1.5,
    opener: Optional[Callable[..., Any]] = None,
) -> str:
    """Fail-soft SSO handoff URL upgrade for launching *.aitherium.com in Chromium."""
    raw = str(target_url or "").strip()
    if not raw or not is_aitherium_hosted_url(raw) or is_aitherium_login_url(raw):
        return raw
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return raw
    if (parsed.path or "").lower().startswith("/api/auth/"):
        return raw

    expected_tenant = expected_tenant_for_url(raw)
    candidates: List[str] = []
    if tokens is not None:
        candidates = [str(t).strip() for t in tokens if str(t or "").strip()]
    else:
        for item in read_auth_store_tokens(auth_path=auth_path, expected_tenant=expected_tenant):
            tok = str(item.get("token") or "").strip()
            if tok:
                candidates.append(tok)
    if not candidates:
        return raw

    origin = f"{parsed.scheme}://{parsed.netloc}"
    mint_url = f"{str(idp_base).rstrip('/')}/auth/handoff/mint"
    target_handoff_host = origin if expected_tenant else str(handoff_host).rstrip("/")
    open_fn = opener or urllib.request.urlopen

    body_dict: Dict[str, Any] = {
        "client": "awnix-open-app",
        "audience": origin,
    }
    if expected_tenant:
        body_dict["expected_tenant"] = expected_tenant
    payload = json.dumps(body_dict).encode("utf-8")

    for tok in candidates:
        req = urllib.request.Request(
            mint_url,
            data=payload,
            headers={
                "Authorization": f"Bearer {tok}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "AitherDesk/1.0",
            },
            method="POST",
        )
        try:
            with open_fn(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                if status < 200 or status >= 300:
                    continue
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception:
            continue
        ticket = str(data.get("ticket") or "").strip() if isinstance(data, dict) else ""
        if not ticket:
            continue
        q_ticket = urllib.parse.quote(ticket, safe="")
        q_ret = urllib.parse.quote(raw, safe="")
        return f"{target_handoff_host}/api/auth/local-handoff?ticket={q_ticket}&return={q_ret}"
    return raw


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Awnix cross-OS Aitherium SSO helper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    hu = sub.add_parser("handoff-url")
    hu.add_argument("url")
    hu.add_argument("--timeout", type=float, default=1.5)
    hu.add_argument("--auth-file", default="")
    hu.add_argument("--idp-base", default=os.environ.get("AITHER_IDP_BASE", DEFAULT_IDP_BASE))
    hu.add_argument("--handoff-host", default=os.environ.get("AITHER_HANDOFF_HOST", DEFAULT_HANDOFF_HOST))
    args = ap.parse_args(argv)
    if args.cmd == "handoff-url":
        auth_p = Path(args.auth_file) if args.auth_file else None
        print(
            mint_external_handoff_url(
                args.url,
                auth_path=auth_p,
                idp_base=args.idp_base,
                handoff_host=args.handoff_host,
                timeout=args.timeout,
            )
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
