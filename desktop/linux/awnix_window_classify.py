#!/usr/bin/env python3
"""Shared Hyprland window classification helpers for awnix desktop daemons.

Distinguishes Desk's floating avatar / orb / toast chrome windows (which stay
exempt from Stage Manager, touchpad gestures, scrubber thumbnails, and dock
slots) from real user app windows hosted inside the Desk Electron binary
(such as `AitherShell — Terminal`, `Settings`, `Inbox`, `Decisions`, `Fleet`,
`Stage & characters`, `Cast & voices`, `Virtual Phone`, etc.).
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

DESK_CHROME_TITLES = frozenset({
    "",
    "aither",
    "aitheros",
    "aitheros overlay",
    "aitheros orb",
    "aitheros fairy",
    "aitheros toast",
    "aitheros osd",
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
    "settings",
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
    "popped out",
)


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

    if isinstance(client, Mapping):
        if client.get("floating") and 0 < w <= 460 and 0 < h <= 560:
            return True

    return False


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
