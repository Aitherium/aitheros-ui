#!/usr/bin/env python3
"""awnix_phonelink_client — Shared zero-dependency stdlib client for awdesk Phone Link & Virtual Phone Twin.

Talks to the awdesk loopback bridge at http://127.0.0.1:47931/phone/* with a fast 1.5s timeout
and fail-soft JSON payloads so Control Center, Console UI (:9444), awcopilot right-rail, and
Desktop Anywhere (:9449) never crash when awdesk is restarting or offline.

Also provides `pin_phone_app_desktop_entry()` to materialize `.desktop` launchers in
`~/.local/share/applications/aither-phone-<slug>.desktop` invoking `awdesk phone launch <pkg>`.
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_BASE_URL = os.environ.get("AWDESK_PHONE_BASE_URL", "http://127.0.0.1:47931").rstrip("/")
DEFAULT_TIMEOUT = 1.5
DEFAULT_PHONE_PORT = 47938

_PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,191}$")
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")


def _resolve_base_url(base_url: Optional[str] = None) -> str:
    if base_url is not None and str(base_url).strip():
        return str(base_url).strip().rstrip("/")
    return os.environ.get("AWDESK_PHONE_BASE_URL", DEFAULT_BASE_URL).strip().rstrip("/") or "http://127.0.0.1:47931"


def _offline_status(error: str = "awdesk offline") -> Dict[str, Any]:
    return {
        "ok": False,
        "status": "offline",
        "headline": "Virtual Phone Twin offline",
        "model": "",
        "deviceId": "",
        "transport": "",
        "lanAddrs": [],
        "meshAddr": "",
        "port": DEFAULT_PHONE_PORT,
        "meshListening": False,
        "mirrorState": "idle",
        "capabilities": [],
        "pinnedPhones": [],
        "notificationsCount": 0,
        "appsCount": 0,
        "error": error,
    }


def _request_json(
    method: str,
    path: str,
    payload: Optional[Dict[str, Any]] = None,
    *,
    base_url: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    url = f"{_resolve_base_url(base_url)}{path}"
    headers = {
        "Accept": "application/json",
        "User-Agent": "awnix-phonelink-client/1.0",
    }
    data: Optional[bytes] = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif method.upper() == "POST":
        data = b"{}"
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return {"ok": 200 <= resp.status < 300}
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                parsed.setdefault("ok", 200 <= resp.status < 300)
                return parsed
            return {"ok": True, "data": parsed}
    except urllib.error.HTTPError as exc:
        raw_err = ""
        try:
            raw_err = exc.read().decode("utf-8", errors="replace").strip()
        except Exception:
            raw_err = ""
        if raw_err:
            try:
                parsed_err = json.loads(raw_err)
                if isinstance(parsed_err, dict):
                    parsed_err.setdefault("ok", False)
                    parsed_err.setdefault("status", "offline" if exc.code in (404, 502, 503, 504) else "error")
                    parsed_err.setdefault("httpStatus", int(exc.code))
                    parsed_err.setdefault("error", f"HTTP {exc.code}")
                    return parsed_err
            except Exception:
                pass
        return {
            "ok": False,
            "status": "offline" if exc.code in (404, 502, 503, 504) else "error",
            "httpStatus": int(exc.code),
            "error": f"HTTP {exc.code}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "offline",
            "error": str(exc)[:180] or type(exc).__name__,
        }


def get_status(*, base_url: Optional[str] = None, timeout: float = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    """Fetch GET /phone/status with fail-soft defaults."""
    res = _request_json("GET", "/phone/status", base_url=base_url, timeout=timeout)
    base = _offline_status(str(res.get("error") or ""))
    if not res.get("ok"):
        out = dict(base)
        out.update({k: v for k, v in res.items() if v is not None})
        out["ok"] = False
        out["status"] = str(out.get("status") or "offline")
        return out
    out = dict(base)
    out.pop("error", None)
    out.update(res)
    out["ok"] = True
    out["status"] = str(out.get("status") or "ready")
    out["lanAddrs"] = list(out.get("lanAddrs") or [])
    out["capabilities"] = list(out.get("capabilities") or [])
    out["pinnedPhones"] = list(out.get("pinnedPhones") or [])
    out["port"] = int(out.get("port") or DEFAULT_PHONE_PORT)
    out["notificationsCount"] = int(out.get("notificationsCount") or 0)
    out["appsCount"] = int(out.get("appsCount") or 0)
    return out


def open_phone_twin(
    payload: Optional[Dict[str, Any]] = None,
    *,
    base_url: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Trigger POST /phone/open to summon the native awdesk Virtual Phone Twin window."""
    return _request_json("POST", "/phone/open", payload or {}, base_url=base_url, timeout=timeout)


def get_qr(
    *,
    refresh: bool = False,
    base_url: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Fetch GET /phone/qr (or POST /phone/qr when refresh=True) for zero-ADB pairing."""
    method = "POST" if refresh else "GET"
    res = _request_json(method, "/phone/qr", {} if refresh else None, base_url=base_url, timeout=timeout)
    defaults: Dict[str, Any] = {
        "ok": False,
        "status": "offline",
        "code": "",
        "expiresAt": 0,
        "uri": "",
        "qrDataUrl": "",
        "lanAddrs": [],
        "meshAddr": "",
        "port": DEFAULT_PHONE_PORT,
        "deskId": "",
        "deskName": "",
    }
    if not res.get("ok"):
        defaults.update(res)
        defaults["ok"] = False
        return defaults
    defaults.pop("status", None)
    defaults.update(res)
    defaults["ok"] = True
    defaults["lanAddrs"] = list(defaults.get("lanAddrs") or [])
    defaults["port"] = int(defaults.get("port") or DEFAULT_PHONE_PORT)
    return defaults


def get_apps(*, base_url: Optional[str] = None, timeout: float = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    """Fetch GET /phone/apps returning synced Android apps."""
    res = _request_json("GET", "/phone/apps", base_url=base_url, timeout=timeout)
    if not res.get("ok"):
        out = {"ok": False, "status": "offline", "apps": [], "error": str(res.get("error") or "awdesk offline")}
        out.update(res)
        out["ok"] = False
        if not isinstance(out.get("apps"), list):
            out["apps"] = []
        return out
    apps = res.get("apps")
    out = dict(res)
    out["ok"] = True
    out["apps"] = apps if isinstance(apps, list) else []
    return out


def open_app(
    pkg: str,
    *,
    open_panel: bool = True,
    base_url: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Launch an Android app inside Virtual Phone Twin via POST /phone/app/open."""
    clean_pkg = str(pkg or "").strip()
    if not clean_pkg:
        return {"ok": False, "status": "error", "error": "missing pkg"}
    return _request_json(
        "POST",
        "/phone/app/open",
        {"pkg": clean_pkg, "openPanel": bool(open_panel)},
        base_url=base_url,
        timeout=timeout,
    )


def get_notifications(*, base_url: Optional[str] = None, timeout: float = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    """Fetch GET /phone/notifications returning live phone notifications."""
    res = _request_json("GET", "/phone/notifications", base_url=base_url, timeout=timeout)
    if not res.get("ok"):
        out = {
            "ok": False,
            "status": "offline",
            "notifications": [],
            "error": str(res.get("error") or "awdesk offline"),
        }
        out.update(res)
        out["ok"] = False
        if not isinstance(out.get("notifications"), list):
            out["notifications"] = []
        return out
    items = res.get("notifications")
    out = dict(res)
    out["ok"] = True
    out["notifications"] = items if isinstance(items, list) else []
    return out


def send_action(
    action: str,
    extra: Optional[Dict[str, Any]] = None,
    *,
    base_url: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Dict[str, Any]:
    """Send POST /phone/action (mirror-start, virtual-start, mirror-stop, forget, notif-*, clipboard-push, input)."""
    act = str(action or "").strip()
    if not act:
        return {"ok": False, "status": "error", "error": "missing action"}
    body: Dict[str, Any] = {}
    if isinstance(extra, dict):
        body.update(extra)
    body["action"] = act
    return _request_json("POST", "/phone/action", body, base_url=base_url, timeout=timeout)


def _slugify_pkg(pkg: str) -> str:
    s = _SLUG_CLEAN_RE.sub("-", str(pkg or "").strip().lower()).strip("-")
    return (s or "app")[:64]


def _sanitize_desktop_value(value: str) -> str:
    return re.sub(r"[\r\n]+", " ", str(value or "")).strip()


def _write_icon_from_b64(icon_b64: str, slug: str, icons_dir: Path) -> Optional[Path]:
    raw_str = str(icon_b64 or "").strip()
    if not raw_str:
        return None
    ext = "png"
    b64_part = raw_str
    if raw_str.startswith("data:"):
        m = re.match(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.*)$", raw_str, flags=re.DOTALL)
        if not m:
            return None
        mime_sub = m.group(1).lower()
        b64_part = m.group(2)
        if "svg" in mime_sub:
            ext = "svg"
        elif "jpeg" in mime_sub or "jpg" in mime_sub:
            ext = "jpg"
        elif "webp" in mime_sub:
            ext = "webp"
    try:
        blob = base64.b64decode(b64_part, validate=False)
    except Exception:
        return None
    if not blob:
        return None
    icons_dir.mkdir(parents=True, exist_ok=True)
    icon_path = icons_dir / f"aither-phone-{slug}.{ext}"
    tmp_path = icon_path.with_suffix(icon_path.suffix + ".tmp")
    tmp_path.write_bytes(blob)
    tmp_path.replace(icon_path)
    return icon_path


def pin_phone_app_desktop_entry(
    pkg: str,
    label: str,
    icon_b64: Optional[str] = None,
    *,
    home: Optional[Path] = None,
    awdesk_bin: Optional[str] = None,
) -> Dict[str, Any]:
    """Write `~/.local/share/applications/aither-phone-<slug>.desktop` launching `awdesk phone launch <pkg>`."""
    clean_pkg = str(pkg or "").strip()
    if not clean_pkg or not _PKG_RE.match(clean_pkg):
        return {"ok": False, "error": f"invalid Android package name: {clean_pkg!r}"}
    clean_label = _sanitize_desktop_value(label) or clean_pkg
    slug = _slugify_pkg(clean_pkg)

    base_home = Path(home) if home is not None else Path.home()
    apps_dir = base_home / ".local" / "share" / "applications"
    icons_dir = base_home / ".local" / "share" / "icons" / "aither-phone"
    apps_dir.mkdir(parents=True, exist_ok=True)

    resolved_bin = str(awdesk_bin).strip() if awdesk_bin else str(base_home / ".local" / "bin" / "awdesk")
    exec_line = f"{resolved_bin} phone launch {clean_pkg}"

    icon_path: Optional[Path] = None
    if icon_b64:
        try:
            icon_path = _write_icon_from_b64(icon_b64, slug, icons_dir)
        except Exception:
            icon_path = None
    icon_val = str(icon_path) if icon_path is not None else "phone"

    desktop_path = apps_dir / f"aither-phone-{slug}.desktop"
    content = "\n".join(
        [
            "[Desktop Entry]",
            "Type=Application",
            "Version=1.0",
            f"Name={clean_label}",
            f"Comment=Launch {clean_label} in AitherOS Virtual Phone Twin",
            f"Exec={exec_line}",
            f"Icon={icon_val}",
            "Terminal=false",
            "Categories=Network;Utility;AitherPhone;",
            f"Keywords=phone;android;twin;{clean_pkg};",
            "StartupNotify=true",
            f"X-Aither-Phone-Package={clean_pkg}",
            "",
        ]
    )
    tmp_path = desktop_path.with_suffix(".desktop.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.chmod(tmp_path, 0o644)
    tmp_path.replace(desktop_path)

    return {
        "ok": True,
        "pkg": clean_pkg,
        "label": clean_label,
        "slug": slug,
        "desktopFile": str(desktop_path),
        "desktop_file": str(desktop_path),
        "iconFile": str(icon_path) if icon_path else "",
        "exec": exec_line,
    }


def pin_desktop(
    pkg: str,
    label: str = "",
    icon_b64: Optional[str] = None,
    *,
    base_url: Optional[str] = None,
    timeout: float = DEFAULT_TIMEOUT,
    home: Optional[Path] = None,
    awdesk_bin: Optional[str] = None,
) -> Dict[str, Any]:
    """Pin a phone app via POST /phone/pin-desktop and guarantee local `.desktop` launcher exists."""
    clean_pkg = str(pkg or "").strip()
    clean_label = str(label or "").strip() or clean_pkg
    payload: Dict[str, Any] = {"pkg": clean_pkg, "label": clean_label}
    if icon_b64:
        payload["iconB64"] = icon_b64
    remote_res = _request_json("POST", "/phone/pin-desktop", payload, base_url=base_url, timeout=timeout)
    local_res = pin_phone_app_desktop_entry(
        clean_pkg,
        clean_label,
        icon_b64=icon_b64,
        home=home,
        awdesk_bin=awdesk_bin,
    )
    if remote_res.get("ok"):
        out = dict(local_res)
        out.update(remote_res)
        out["ok"] = True
        out.setdefault("desktopFile", local_res.get("desktopFile", ""))
        return out
    if local_res.get("ok"):
        local_res["remoteSync"] = False
        local_res["remoteError"] = str(remote_res.get("error") or "")
        return local_res
    return remote_res


def format_phone_pill(status: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """Build compact status pill label + tooltip for awcopilot right-rail & Control Center."""
    st = status if isinstance(status, dict) else _offline_status()
    state = str(st.get("status") or "offline").strip().lower()
    model = str(st.get("model") or "").strip()
    headline = str(st.get("headline") or "").strip()
    notif_cnt = int(st.get("notificationsCount") or 0)
    apps_cnt = int(st.get("appsCount") or 0)
    lan_addrs: List[str] = [str(x) for x in (st.get("lanAddrs") or []) if str(x).strip()]
    mesh_addr = str(st.get("meshAddr") or "").strip()
    port = int(st.get("port") or DEFAULT_PHONE_PORT)
    connected = bool(st.get("ok")) and state in ("connected", "linked", "mirroring", "virtual", "online", "paired")

    if connected:
        badge = f" · {notif_cnt}" if notif_cnt > 0 else ""
        label = f"📱 Phone{badge}"
        css_state = "connected"
    elif bool(st.get("ok")):
        label = "📱 Phone"
        css_state = "ready"
    else:
        label = "📱 Phone"
        css_state = "offline"

    addr_hint = f"{lan_addrs[0]}:{port}" if lan_addrs else (f"{mesh_addr}:{port}" if mesh_addr else f":{port}")
    display_name = (
        model if (connected and model and model.lower() != "your phone")
        else (headline or (model if model.lower() != "your phone" else "") or state.title())
    )
    lines = [
        f"Virtual Phone Twin: {display_name}",
        f"State: {state} · Endpoint: {addr_hint}",
        f"Notifications: {notif_cnt} · Synced Apps: {apps_cnt}",
        "Left-click: Open Virtual Phone Twin · Right-click: Phone Quick Menu",
    ]
    return {
        "label": label,
        "state": css_state,
        "tooltip": "\n".join(lines),
        "addr": addr_hint,
        "connected": "true" if connected else "false",
    }
