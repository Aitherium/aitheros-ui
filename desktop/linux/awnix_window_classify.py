#!/usr/bin/env python3
"""Shared Hyprland window classification helpers for awnix desktop daemons.

Distinguishes Desk's floating avatar / orb / toast chrome windows (which stay
exempt from Stage Manager, touchpad gestures, scrubber thumbnails, and dock
slots) from real user app windows hosted inside the Desk Electron binary
(such as `AitherShell — Terminal`, `Settings`, `Inbox`, `Decisions`, `Fleet`,
`Stage & characters`, `Cast & voices`, `Virtual Phone`, etc.), and interoperates
cleanly with the canonical `awnix_wm` Window Manager Kernel and extension roles.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping, Optional

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

try:
    import awnix_wm as _awnix_wm
except Exception:
    _awnix_wm = None

DESK_CHROME_TITLES = frozenset({
    "",
    "aither",
    "aitheros",
    "aitheros overlay",
    "aitheros orb",
    "aitheros fairy",
    "aitheros toast",
    "aitheros osd",
    "aitheros window fx",
    "aitheros stratagem caller",
    "aither radial constellation",
    "aither launcher",
    "aither desk",
    "aither spirit",
    "aither spirit trail",
    "aither nudge",
    "aither swarm",
    "needs you",
    "ask aither",
    "aither quick menu",
    "aither command",
    "aither pinned fairy",
    "aither taskbar",
    "aither taskbar · open",
    "desk",
})

DESK_USER_APP_MARKERS = (
    "aithershell",
    "terminal",
    "aitherbrowser",
    "aither browser",
    "aitherdesk",
    "settings",
    "explore",
    "decisions",
    "inbox",
    "stage &",
    "cast &",
    "fleet",
    "phone",
    "console",
    "strata",
    "mission control",
    "notebooks",
    "boards",
    "localai",
    "darkmatter",
    "hearth",
    "canvas",
    "browser",
    "business",
    "studio",
    "capture",
    "mail",
    "calendar",
    "chat",
    "voice",
    "search",
    "aithernet",
    "eusyra",
    "iris",
    "saga",
    "vera",
    "demi",
    "hera",
    "atlas",
    "popped out",
    "assistant panel",
)


def _is_desk_chrome_local(
    client: Optional[Mapping[str, Any]] = None,
    *,
    cls_override: str = "",
    title_override: str = "",
) -> bool:
    raw_cls = cls_override or (client.get("class") if isinstance(client, Mapping) else "") or ""
    if str(raw_cls).strip().lower() != "desk":
        return False

    title = str(
        title_override
        or (client.get("title") if isinstance(client, Mapping) else "")
        or ""
    ).strip().lower()
    init_title = str(
        (client.get("initialTitle") if isinstance(client, Mapping) else "") or ""
    ).strip().lower()
    hay = f"{title} {init_title}"

    w, h = 0, 0
    if isinstance(client, Mapping):
        sz = client.get("size") or [0, 0]
        try:
            w = int(sz[0] or 0) if len(sz) >= 1 else 0
            h = int(sz[1] or 0) if len(sz) >= 2 else 0
        except (TypeError, ValueError):
            w, h = 0, 0

    is_full_app_size = w > 560 or h > 640

    if any(marker in hay for marker in DESK_USER_APP_MARKERS):
        return False

    if not is_full_app_size:
        for t in (title, init_title):
            if t and ("aitheros online" in t or t.startswith("aitheros — ")):
                return True

    if title in DESK_CHROME_TITLES and (init_title in DESK_CHROME_TITLES or not init_title):
        return True

    return False


def is_desk_chrome_window(
    client: Optional[Mapping[str, Any]] = None,
    *,
    cls_override: str = "",
    title_override: str = "",
) -> bool:
    """Return True ONLY for Desk's floating avatar/orb/HUD chrome windows.

    Real app windows inside the Desk Electron process (e.g. `class="Desk"`,
    `title="AitherShell — Terminal"`) return False so Stage Manager, gestures,
    z-order layer cycling, scrubber, Action Bar dock, and workspace snapshots
    treat them as first-class user windows.
    """
    raw_cls = cls_override or (client.get("class") if isinstance(client, Mapping) else "") or ""
    if str(raw_cls).strip().lower() != "desk":
        return False
    if _awnix_wm is not None:
        info = _awnix_wm.classify_window(
            client, cls_override=str(raw_cls), title_override=title_override
        )
        return info["role"] in ("chrome", "panel", "hud")
    return _is_desk_chrome_local(client, cls_override=cls_override, title_override=title_override)


def is_desk_user_window(
    client: Optional[Mapping[str, Any]] = None,
    *,
    cls_override: str = "",
    title_override: str = "",
) -> bool:
    """True when `client` is a real user app window hosted inside Electron `Desk`."""
    raw_cls = cls_override or (client.get("class") if isinstance(client, Mapping) else "") or ""
    if str(raw_cls).strip().lower() != "desk":
        return False
    return not is_desk_chrome_window(
        client, cls_override=cls_override, title_override=title_override
    )


def classify_window(
    client: Optional[Mapping[str, Any]],
    *,
    home: Optional[Path | str] = None,
    cls_override: str = "",
    title_override: str = "",
) -> dict[str, Any]:
    """Delegate canonical window classification to `awnix_wm.classify_window`."""
    if _awnix_wm is not None:
        return _awnix_wm.classify_window(
            client,
            home=home,
            cls_override=cls_override,
            title_override=title_override,
        )
    if is_desk_chrome_window(client, cls_override=cls_override, title_override=title_override):
        return {
            "role": "chrome",
            "manageable": False,
            "stageable": False,
            "minimizable": False,
            "closable": False,
            "extension_id": None,
        }
    return {
        "role": "app",
        "manageable": True,
        "stageable": True,
        "minimizable": True,
        "closable": True,
        "extension_id": None,
    }


def load_extension_roles(home: Optional[Path | str] = None) -> dict[str, dict[str, Any]]:
    """Delegate extension role loading to `awnix_wm.load_extension_roles`."""
    if _awnix_wm is not None:
        return _awnix_wm.load_extension_roles(home=home)
    return {}


def infer_surface_kind(client_or_kind: Any, *, home: Optional[Path | str] = None) -> str:
    """Delegate semantic surface sizing profile inference to `awnix_wm.infer_surface_kind`."""
    if _awnix_wm is not None and hasattr(_awnix_wm, "infer_surface_kind"):
        return str(_awnix_wm.infer_surface_kind(client_or_kind, home=home))
    if isinstance(client_or_kind, str):
        return client_or_kind.strip().lower() or "app"
    return "app"


def compute_default_geometry(
    kind_or_client: Any = "app",
    work_rect: Optional[tuple[int, int, int, int]] = None,
    **kwargs: Any,
) -> tuple[int, int, int, int]:
    """Delegate smart default sizing & centering to `awnix_wm.compute_default_geometry`."""
    if _awnix_wm is not None and hasattr(_awnix_wm, "compute_default_geometry"):
        return _awnix_wm.compute_default_geometry(kind_or_client, work_rect=work_rect, **kwargs)
    wx, wy, ww, wh = work_rect if work_rect is not None else (8, 40, 1904, 1092)
    tw = min(1280, max(640, int(ww * 0.78)))
    th = min(840, max(420, int(wh * 0.82)))
    return (wx + max(0, (ww - tw) // 2), wy + max(0, (wh - th) // 2), tw, th)
