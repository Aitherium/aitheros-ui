#!/usr/bin/env python3
"""awnix_app_icons — Canonical Aitherium Dark Glass App Icon Resolver & GTK4 Widget Helper.

Resolves every Hyprland window / desktop app cleanly to:
  {
      "app_id":    str,   # canonical slug (e.g. "aither-openaw", "antigravity", "artcraft")
      "name":      str,   # clean human-friendly display name
      "icon_path": str,   # absolute path to real .svg/.png icon on disk ("" if none)
      "icon_name": str,   # freedesktop icon theme name (e.g. "aither-openaw", "artcraft")
      "accent":    str,   # canonical hex accent color
      "glyph":     str,   # crisp fallback glyph when rendering text-only
  }

Resolution order:
  1. Custom Aitherium / openAW / HomeOS / UprizeOS / FAIRIES / Occupy Hydra /
     Creative & Media Hub apps (native windows AND Chromium --app= / PWA URLs
     matched by class, initialClass, and window title) -> bespoke `aither-*.svg`.
  2. Installed Linux & 3rd-party apps (Antigravity, ArtCraft, Chromium, Firefox,
     VS Code, Cursor, Obsidian, Discord, Blender, Proton Mail, Steam, Thunar, etc.)
     -> real `.desktop` Icon= + installed icon theme / pixmaps / Electron ASAR icon.
  3. Clean dark-glass fallback monogram badge only for truly unknown binaries —
     never a generic Chrome wheel for any custom Aitherium web app.
"""
from __future__ import annotations

import functools
import json
import os
import re
import shlex
import struct
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

os.environ.setdefault("MALLOC_ARENA_MAX", "2")

_GENERIC_DESKTOP_ICONS = frozenset({
    "",
    "application-x-executable",
    "applications-development",
    "applications-internet",
    "applications-other",
    "applications-system",
    "dialog-question",
    "exec",
    "system-run",
    "unknown",
    "web-browser",
})

# Tuple format:
# (app_id, friendly_name, icon_name, accent, glyph, class_tokens, title_tokens)
# Ordered from most specific to most general so specialized sub-apps win cleanly.
_BESPOKE_RULES: Tuple[Tuple[str, str, str, str, str, Tuple[str, ...], Tuple[str, ...]], ...] = (
    # ── Core OS & Workspaces ──
    (
        "aither-openaw",
        "openAW",
        "aither-openaw",
        "#38BDF8",
        "◈",
        ("aither-openaw", "openaw", "openaw.org", "www.openaw.org", "awnix-oobe", "oobe"),
        ("openaw", "welcome & guided tour"),
    ),
    (
        "aither-aeon",
        "Aeon Ops",
        "aither-aeon",
        "#38BDF8",
        "✦",
        ("127.0.0.1__aeon", "__aeon", "aeon-ops", "aeon", "fusion-center", "fusion_center"),
        ("aeon ops", "aither command center", "command center", "fusion center"),
    ),
    (
        "aither-fleet",
        "Fleet Matrix",
        "aither-fleet",
        "#38BDF8",
        "⊞",
        ("mission-control", "awnix-mission-control", "aithernet", "aithermesh", "aither-swarm", "fleet"),
        ("fleet & tenant drift matrix", "fleet matrix", "drift matrix", "mission control", "aithernet", "aither swarm"),
    ),
    (
        "aither-strata",
        "AitherStrata",
        "aither-strata",
        "#60A5FA",
        "▤",
        ("127.0.0.1__strata", "__strata", "awnix-strata", "aither-strata", "share-vault", "share_vault"),
        ("aitherstrata", "strata files", "strata —", "share vault"),
    ),
    (
        "aither-hearth",
        "HomeOS",
        "aither-hearth",
        "#F5A642",
        "✿",
        ("hearthos", "awnix-hearth", "aither-hearth", "hearth"),
        ("homeos", "aither hearth", "hearth"),
    ),
    (
        "aither-uprize",
        "UprizeOS",
        "aither-uprize",
        "#34D399",
        "▲",
        ("uprizeos", "uprize.aitherium.com", "awnix-uprize", "uprize"),
        ("uprizeos", "uprize"),
    ),
    (
        "aither-fairies",
        "FAIRIES",
        "aither-fairies",
        "#FACC15",
        "✦",
        ("fairies.space", "fairiesos", "fairies", "bead-space", "beadspace"),
        ("fairies", "beadspace", "neuralnet universe"),
    ),
    (
        "aither-one",
        "AitherOne",
        "aither-one",
        "#818CF8",
        "◫",
        ("aitherone", "aither-one", "127.0.0.1__aitherone"),
        ("aitherone", "aitherone sheets", "aitherone slides", "aitherone blogs"),
    ),
    (
        "aither-mail",
        "AitherMail",
        "aither-mail",
        "#38BDF8",
        "✉",
        ("aither-mail", "aithermail", "127.0.0.1__mail"),
        ("aithermail",),
    ),
    (
        "aither-calendar",
        "Aither Calendar",
        "aither-calendar",
        "#F87171",
        "◷",
        ("awnix-calendar", "aither-calendar", "127.0.0.1__calendar"),
        ("aither calendar", "calendar, tasks, alarms"),
    ),
    (
        "aither-code",
        "AwCode",
        "aither-code",
        "#38BDF8",
        "<>",
        ("awcode", "aither-awcode", "com.aitherium.awcode", "awnix-app-awcode", "aithercode"),
        ("awcode", "aithercode"),
    ),
    (
        "aither-copilot",
        "openCopilot",
        "aither-copilot",
        "#38BDF8",
        "◎",
        ("copilot_sidepanel", "opencopilot", "awconnect", "aither-chat", "aitherchat", "awnix-app-aitherchat"),
        ("opencopilot", "awconnect", "aitherchat", "copilot"),
    ),
    (
        "aither-search",
        "AitherSearch",
        "aither-search",
        "#38BDF8",
        "⌕",
        ("aithersearch", "aither-search", "a30.sh", "a30"),
        ("aithersearch", "a30.sh"),
    ),
    (
        "aither-browser",
        "AitherBrowser",
        "aither-browser",
        "#22D3EE",
        "◉",
        ("aither-browser", "aitherbrowser"),
        ("aitherbrowser",),
    ),
    (
        "aither-shell",
        "AitherShell",
        "aither-shell",
        "#34D399",
        ">_",
        ("aithershell", "awnix-awsh", "awnix-awdk", "awnix-awnode", "aither-tui", "awsh"),
        ("aithershell", "aither tui", "awsh ·", "awdk ·", "awnode ·"),
    ),
    (
        "aither-decisions",
        "Decisions",
        "aither-decisions",
        "#F5A642",
        "✓",
        ("aither-decisions", "127.0.0.1__decisions", "__decisions", "awnix-app-decisions", "awnix-decisions", "awdecide"),
        ("aitheros decisions", "decision center", "decision cards", "decisions inbox"),
    ),
    (
        "aither-nexus",
        "AitherNexus",
        "aither-nexus",
        "#818CF8",
        "❖",
        ("aither-nexus", "awnix-nexus", "model-forge", "awnix-model-forge"),
        ("aithernexus", "model forge", "aither model forge"),
    ),
    (
        "aither-capture",
        "Capture Studio",
        "aither-capture",
        "#F87171",
        "●",
        ("awnix-capture", "awnix-record", "awnix-snapshot", "aither-capture"),
        ("capture & vision", "capture studio", "screen recorder", "live workspace snapshot"),
    ),
    (
        "aither-voice",
        "Voice Studio",
        "aither-voice",
        "#2DD4BF",
        "♪",
        ("awnix-voice", "aither-voice", "tinyasr", "awdive"),
        ("voice studio", "tinyasr", "awdive"),
    ),
    (
        "aither-theme",
        "Theme Studio",
        "aither-theme",
        "#FB7185",
        "◐",
        ("awnix-theme-studio", "awnix-theme", "theme-studio"),
        ("theme studio", "aitheros theme studio"),
    ),
    (
        "aither-control",
        "Control Center",
        "aither-control",
        "#38BDF8",
        "⚙",
        ("awnix-control-center", "awnix-settings", "awnix-keyhud", "awnix-power", "aither-control"),
        ("control center", "aitheros settings", "awnix settings", "keybind hud"),
    ),
    (
        "aither-doctor",
        "System Care",
        "aither-doctor",
        "#34D399",
        "+",
        ("awnix-doctor", "awnix-system-care", "awnix-support", "aither-doctor"),
        ("fix with aither", "system care", "aither doctor", "aither support"),
    ),
    (
        "aither-aac",
        "AitherAAC",
        "aither-aac",
        "#FBBF24",
        "◒",
        ("aither-aac", "awnix-app-aither-aac", "awnix-aac", "aac-comms"),
        ("aitheraac", "aac voice board", "aac comms"),
    ),
    (
        "aither-manual",
        "Living Manual",
        "aither-manual",
        "#38BDF8",
        "▤",
        ("awnix-manual", "aither-manual"),
        ("living manual", "aither manual"),
    ),
    # ── 14 Canonical AGY Workbenches (workforce-roster.ts) + Unified Eusyra · Iris ──
    (
        "aither-eusyra",
        "Eusyra · Iris",
        "aither-eusyra",
        "#FB7185",
        "▶",
        ("eusyra", "awnix-eusyra", "iris-media", "awnix-iris", "aither-studio", "awnix-studio", "awxr-studio", "awnix-media-viewer"),
        ("eusyra", "iris media", "iris studio", "aither studio", "awxr", "aither media viewer"),
    ),
    (
        "aither-agy",
        "HomeOS AGY",
        "aither-agy",
        "#F5A642",
        "✦",
        ("aither-agy", "homeos-agy", "ext_agy"),
        ("homeos agy", "agy workbench"),
    ),
    (
        "aither-atlas",
        "Atlas",
        "aither-atlas",
        "#60A5FA",
        "◉",
        ("aither-atlas", "ext_atlas", "atlas"),
        ("atlas",),
    ),
    (
        "aither-themis",
        "Themis",
        "aither-themis",
        "#818CF8",
        "⚖",
        ("aither-themis", "ext_themis", "themis"),
        ("themis",),
    ),
    (
        "aither-lyra",
        "Lyra",
        "aither-lyra",
        "#38BDF8",
        "♪",
        ("aither-lyra", "ext_lyra", "lyra"),
        ("lyra",),
    ),
    (
        "aither-vera",
        "Vera",
        "aither-vera",
        "#34D399",
        "✓",
        ("aither-vera", "ext_vera", "vera-herald", "awnix-vera", "vera"),
        ("vera herald", "vera"),
    ),
    (
        "aither-hera",
        "Hera",
        "aither-hera",
        "#F5A642",
        "◈",
        ("aither-hera", "ext_hera", "hera-wire", "hera"),
        ("hera wire", "hera"),
    ),
    (
        "aither-saga",
        "Saga",
        "aither-saga",
        "#F5A642",
        "✎",
        ("aither-saga", "ext_saga", "saga-studio", "awnix-saga", "saga"),
        ("saga studio", "saga"),
    ),
    (
        "aither-plutus",
        "Plutus",
        "aither-plutus",
        "#34D399",
        "◇",
        ("aither-plutus", "ext_plutus", "plutus"),
        ("plutus",),
    ),
    (
        "aither-prospero",
        "Prospero",
        "aither-prospero",
        "#FACC15",
        "✦",
        ("aither-prospero", "ext_prospero", "prospero"),
        ("prospero",),
    ),
    (
        "aither-demiurge",
        "Demiurge",
        "aither-demiurge",
        "#38BDF8",
        "❖",
        ("aither-demiurge", "ext_demiurge", "demi-forge", "demiurge"),
        ("demiurge", "demi forge"),
    ),
    (
        "aither-hydra",
        "Hydra",
        "aither-hydra",
        "#10B981",
        "▲",
        ("aither-hydra", "ext_hydra", "occupy-hydra", "hydra"),
        ("occupy hydra", "hydra suite", "hydra"),
    ),
    (
        "aither-athena",
        "Athena",
        "aither-athena",
        "#34D399",
        "⛨",
        ("aither-athena", "ext_athena", "aither-microsec", "microsec", "athena"),
        ("athena", "aither microsec", "microsec"),
    ),
    (
        "aither-prometheus",
        "Prometheus",
        "aither-prometheus",
        "#FB7185",
        "✦",
        ("aither-prometheus", "ext_prometheus", "prometheus"),
        ("prometheus",),
    ),
    (
        "aither-darkmatter",
        "DarkMatter",
        "aither-darkmatter",
        "#6366F1",
        "⬢",
        ("darkmatter", "dark-matters", "darkmatter-engine"),
        ("darkmatter", "dark matters"),
    ),
    # ── Remote / Mesh Streaming (keep existing awbeam / awcast SVGs!) ──
    (
        "awbeam",
        "Aither Remote",
        "awbeam",
        "#38BDF8",
        "⇄",
        ("awbeam", "awnix-remote", "aither-remote"),
        ("aither remote", "remote desktop (aithermesh)", "awbeam"),
    ),
    (
        "awcast",
        "awcast",
        "awcast",
        "#10B981",
        "◉",
        ("awcast", "sunshine"),
        ("awcast", "sunshine"),
    ),
    # ── 10-Headed Occupy Hydra Business Suite + Ecosystem ──
    (
        "aither-zeroauthy",
        "ZeroAuthy",
        "aither-zeroauthy",
        "#10B981",
        "⛨",
        ("zeroauthy",),
        ("zeroauthy",),
    ),
    (
        "aither-salescompel",
        "SalesCompel",
        "aither-salescompel",
        "#F59E0B",
        "↗",
        ("salescompel",),
        ("salescompel",),
    ),
    (
        "aither-servidora",
        "Servidora",
        "aither-servidora",
        "#2DD4BF",
        "≡",
        ("servidora",),
        ("servidora",),
    ),
    (
        "aither-sophidora",
        "Sophidora",
        "aither-sophidora",
        "#818CF8",
        "✦",
        ("sophidora",),
        ("sophidora",),
    ),
    (
        "aither-serenehr",
        "SereneHR",
        "aither-serenehr",
        "#34D399",
        "◎",
        ("serenehr", "serene-hr"),
        ("serenehr", "serene hr"),
    ),
    (
        "aither-whisperwell",
        "WhisperWell",
        "aither-whisperwell",
        "#818CF8",
        "◌",
        ("whisperwell",),
        ("whisperwell",),
    ),
    (
        "aither-greetwell",
        "GreetWell",
        "aither-greetwell",
        "#FB923C",
        "☀",
        ("greetwell",),
        ("greetwell",),
    ),
    (
        "aither-datawell",
        "DataWell",
        "aither-datawell",
        "#38BDF8",
        "⛁",
        ("datawell",),
        ("datawell",),
    ),
    (
        "aither-gidora",
        "Gidora",
        "aither-gidora",
        "#34D399",
        "▤",
        ("gidora",),
        ("gidora",),
    ),
    (
        "aither-signxline",
        "SignXLine",
        "aither-signxline",
        "#38BDF8",
        "✎",
        ("signxline",),
        ("signxline",),
    ),
    (
        "aither-grantdesk",
        "GrantDesk",
        "aither-grantdesk",
        "#FACC15",
        "★",
        ("grantdesk", "grant-desk"),
        ("grantdesk", "grant desk"),
    ),
    (
        "aither-gargtracker",
        "GargTracker",
        "aither-gargtracker",
        "#F5A642",
        "◎",
        ("gargtracker", "certtracker", "cert-tracker"),
        ("gargtracker", "certtracker", "resume forge"),
    ),
    (
        "aither-gobbonet",
        "GobboNet",
        "aither-gobbonet",
        "#4ADE80",
        "✿",
        ("gobbonet", "awnix-gobbonet", "persona"),
        ("gobbonet", "persona (avatars"),
    ),
    # ── AitherDesk (matched AFTER AwCode/AitherBrowser/AitherShell since they may share WM_CLASS=Desk) ──
    (
        "aither-desk",
        "AitherDesk",
        "aither-desk",
        "#38BDF8",
        "◈",
        ("aither-desk", "awdesk", "com.aitherium.aitheros-shell", "rolodex", "aitheros-overlay"),
        ("aitherdesk", "ask aither", "rolodex", "aitheros living overlay"),
    ),
)

# Known 3rd-party / native Linux apps: (app_id, friendly_name, icon_candidates, accent, glyph, match_tokens)
_THIRDPARTY_SPECS: Tuple[Tuple[str, str, Tuple[str, ...], str, str, Tuple[str, ...]], ...] = (
    ("antigravity", "Antigravity", ("antigravity",), "#38BDF8", "✦", ("antigravity",)),
    ("artcraft", "ArtCraft", ("artcraft",), "#FB7185", "✦", ("artcraft",)),
    ("proton-mail", "Proton Mail", ("proton-mail", "protonmail-desktop", "protonmail-desktop-unofficial"), "#818CF8", "✉", ("proton-mail", "proton mail", "protonmail")),
    ("firefox", "Firefox", ("firefox", "org.mozilla.firefox"), "#FB923C", "◉", ("firefox", "mozilla-firefox")),
    ("chromium", "Chromium", ("chromium-browser", "chromium", "org.chromium.Chromium", "google-chrome"), "#60A5FA", "◉", ("chromium-browser", "chromium", "google-chrome")),
    ("code", "VS Code", ("visual-studio-code", "code", "com.visualstudio.code"), "#38BDF8", "<>", ("code-url-handler", "visual-studio-code", "code-oss", "code")),
    ("cursor", "Cursor", ("cursor",), "#38BDF8", "<>", ("cursor",)),
    ("obsidian", "Obsidian", ("obsidian", "md.obsidian.Obsidian"), "#A78BFA", "◈", ("obsidian",)),
    ("vesktop", "Vesktop", ("vesktop", "dev.vencord.Vesktop", "discord"), "#818CF8", "◎", ("vesktop",)),
    ("discord", "Discord", ("discord", "com.discordapp.Discord"), "#818CF8", "◎", ("discord",)),
    ("blender", "Blender", ("blender", "org.blender.Blender"), "#FB923C", "⬢", ("blender",)),
    ("steam", "Steam", ("steam", "com.valvesoftware.Steam"), "#60A5FA", "◈", ("steam",)),
    ("thunar", "Thunar", ("org.xfce.thunar", "thunar"), "#60A5FA", "▤", ("thunar",)),
    ("foot", "Foot", ("foot", "utilities-terminal"), "#34D399", ">_", ("foot", "footclient")),
    ("kitty", "Kitty", ("kitty", "utilities-terminal"), "#34D399", ">_", ("kitty",)),
    ("alacritty", "Alacritty", ("Alacritty", "alacritty", "utilities-terminal"), "#F5A642", ">_", ("alacritty",)),
    ("libreoffice", "LibreOffice", ("libreoffice-startcenter", "libreoffice-writer", "libreoffice-calc"), "#34D399", "▤", ("libreoffice", "soffice")),
    ("spotify", "Spotify", ("spotify-client", "spotify", "com.spotify.Client"), "#22C55E", "♪", ("spotify",)),
    ("vlc", "VLC", ("vlc", "org.videolan.VLC"), "#FB923C", "▶", ("vlc",)),
    ("gimp", "GIMP", ("gimp", "org.gimp.GIMP"), "#94A3B8", "◐", ("gimp",)),
)

_DESKTOP_INDEX_CACHE: Optional[Dict[str, Dict[str, str]]] = None
_DESKTOP_INDEX_HOME: str = ""
_ICON_FILE_CACHE: Dict[Tuple[str, str], str] = {}


def _home_dir(home: Optional[Path] = None) -> Path:
    return home if home is not None else Path.home()


def _bespoke_icon_search_dirs(home: Optional[Path] = None) -> Tuple[Path, ...]:
    h = _home_dir(home)
    mod_dir = Path(__file__).resolve().parent
    cands: List[Path] = [
        h / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps",
        mod_dir / "icons",
    ]
    dev_icons = h / "dev" / "aitheros-ui" / "desktop" / "linux" / "icons"
    if dev_icons not in cands:
        cands.append(dev_icons)
    return tuple(cands)


def find_bespoke_icon_path(icon_name: str, *, home: Optional[Path] = None) -> str:
    """Locate a bespoke `aither-*.svg` / `awbeam.svg` / `awcast.svg` file on disk."""
    clean = str(icon_name or "").strip()
    if not clean:
        return ""
    for d in _bespoke_icon_search_dirs(home):
        for ext in (".svg", ".png"):
            cand = d / f"{clean}{ext}"
            if cand.is_file():
                return str(cand)
    return ""


def _parse_desktop_file(path: Path) -> Optional[Dict[str, str]]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    in_entry = False
    name = icon = wm_class = exec_cmd = ""
    for raw_ln in text.splitlines():
        ln = raw_ln.strip()
        if not ln or ln.startswith("#"):
            continue
        if ln.startswith("["):
            in_entry = ln == "[Desktop Entry]"
            continue
        if not in_entry or "=" not in ln:
            continue
        k, v = ln.split("=", 1)
        k = k.strip()
        v = v.strip()
        if k == "Name" and not name:
            name = v
        elif k == "Icon" and not icon:
            icon = v
        elif k == "StartupWMClass" and not wm_class:
            wm_class = v
        elif k == "Exec" and not exec_cmd:
            exec_cmd = v
    if not (name or icon or wm_class):
        return None
    exe_base = ""
    if exec_cmd:
        try:
            parts = shlex.split(exec_cmd)
            for tok in parts:
                if "=" in tok and not tok.startswith(("/", ".")):
                    continue
                if tok in ("env", "flatpak", "run"):
                    continue
                if tok.startswith("-"):
                    continue
                exe_base = Path(tok).name
                break
        except ValueError:
            exe_base = Path(exec_cmd.split()[0]).name
    return {
        "stem": path.stem,
        "path": str(path),
        "name": name,
        "icon": icon,
        "wm_class": wm_class,
        "exec": exec_cmd,
        "exe_base": exe_base,
    }


def _desktop_search_dirs(home: Optional[Path] = None) -> Tuple[Path, ...]:
    h = _home_dir(home)
    return (
        h / ".local" / "share" / "applications",
        h / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
        Path("/var/lib/flatpak/exports/share/applications"),
    )


def _load_desktop_index(home: Optional[Path] = None) -> Dict[str, Dict[str, str]]:
    """Build a lightweight lookup map from lowercase token -> .desktop metadata."""
    global _DESKTOP_INDEX_CACHE, _DESKTOP_INDEX_HOME
    h = _home_dir(home)
    h_str = str(h)
    if _DESKTOP_INDEX_CACHE is not None and _DESKTOP_INDEX_HOME == h_str:
        return _DESKTOP_INDEX_CACHE

    idx: Dict[str, Dict[str, str]] = {}

    def _register(key: str, meta: Dict[str, str]) -> None:
        k = str(key or "").strip().lower()
        if not k:
            return
        cur = idx.get(k)
        if cur is None:
            idx[k] = meta
            return
        # Prefer an entry with a non-generic Icon= over a generic fallback
        cur_ic = str(cur.get("icon") or "").strip().lower()
        new_ic = str(meta.get("icon") or "").strip().lower()
        if cur_ic in _GENERIC_DESKTOP_ICONS and new_ic not in _GENERIC_DESKTOP_ICONS:
            idx[k] = meta

    for d in _desktop_search_dirs(h):
        if not d.is_dir():
            continue
        try:
            entries = sorted(d.glob("*.desktop"))
        except OSError:
            continue
        for p in entries:
            meta = _parse_desktop_file(p)
            if meta is None:
                continue
            _register(meta["stem"], meta)
            if meta["wm_class"]:
                _register(meta["wm_class"], meta)
            if meta["exe_base"]:
                _register(meta["exe_base"], meta)
            if meta["name"]:
                _register(meta["name"], meta)
            # Also register last reverse-DNS component (e.g. org.blender.Blender -> blender)
            if "." in meta["stem"]:
                _register(meta["stem"].rsplit(".", 1)[-1], meta)

    _DESKTOP_INDEX_CACHE = idx
    _DESKTOP_INDEX_HOME = h_str
    return idx


def _extract_asar_icon(asar_path: Path, cache_key: str, *, home: Optional[Path] = None) -> str:
    """Extract bundled icon PNG from an installed Electron `app.asar` into ~/.cache/awnix-icons/."""
    if not asar_path.is_file():
        return ""
    h = _home_dir(home)
    cache_dir = h / ".cache" / "awnix-icons"
    safe_key = re.sub(r"[^A-Za-z0-9._-]+", "_", cache_key.lower()).strip("_") or "app"
    out_png = cache_dir / f"{safe_key}.png"
    try:
        src_mtime = asar_path.stat().st_mtime
        if out_png.is_file() and out_png.stat().st_mtime >= src_mtime and out_png.stat().st_size > 100:
            return str(out_png)
    except OSError:
        pass

    try:
        with open(asar_path, "rb") as f:
            f.seek(4)
            hdr_pickle = struct.unpack("<III", f.read(12))
            data_off = 8 + hdr_pickle[0]
            hdr_len = hdr_pickle[2]
            if hdr_len <= 0 or hdr_len > 32 * 1024 * 1024:
                return ""
            hdr = json.loads(f.read(hdr_len).decode("utf-8", errors="ignore"))

            best_info: Optional[Dict[str, Any]] = None
            best_score = -1

            def _walk(node: Dict[str, Any], prefix: str = "") -> None:
                nonlocal best_info, best_score
                for k, v in (node.get("files") or {}).items():
                    if not isinstance(v, dict):
                        continue
                    rel = f"{prefix}/{k}" if prefix else k
                    if "files" in v:
                        _walk(v, rel)
                        continue
                    low = rel.lower()
                    if not low.endswith(".png") or "offset" not in v or "size" not in v:
                        continue
                    sz = int(v.get("size") or 0)
                    if sz < 256 or sz > 4 * 1024 * 1024:
                        continue
                    score = 0
                    if low == "icon.png":
                        score = 100
                    elif low.endswith("/icon.png") or low.endswith(f"/{safe_key}.png"):
                        score = 85
                    elif "linux" in low and ("icon" in low or "code.png" in low):
                        score = 75
                    elif "icon" in low or "logo" in low:
                        score = 50
                    if score > best_score:
                        best_score = score
                        best_info = v

            _walk(hdr)
            if best_info is None:
                return ""
            f.seek(data_off + int(best_info["offset"]))
            raw = f.read(int(best_info["size"]))
            if raw[:8] != b"\x89PNG\r\n\x1a\n":
                return ""
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = cache_dir / f".{safe_key}.{os.getpid()}.tmp"
            tmp.write_bytes(raw)
            os.replace(tmp, out_png)
            return str(out_png)
    except Exception:
        return ""


def _resolve_installed_app_bundle_icon(app_slug: str, exec_cmd: str = "", *, home: Optional[Path] = None) -> str:
    """Resolve bundled icon for user-space /opt or ~/.local/opt Electron/native apps (e.g. Antigravity)."""
    h = _home_dir(home)
    slug = re.sub(r"[^a-z0-9._-]+", "", str(app_slug or "").strip().lower())
    if not slug:
        return ""

    roots: List[Path] = [
        h / ".local" / "opt" / slug,
        Path("/opt") / slug,
        Path("/usr/share") / slug,
        Path("/usr/lib") / slug,
    ]

    # Follow wrapper scripts in ~/.local/bin/<slug> or Exec= to find real opt directory
    exe_cands: List[Path] = []
    if exec_cmd:
        try:
            tok = shlex.split(exec_cmd)[0]
            exe_cands.append(Path(tok).expanduser())
        except Exception:
            pass
    exe_cands.append(h / ".local" / "bin" / slug)
    for ep in exe_cands:
        if ep.is_file():
            try:
                head = ep.read_bytes()[:2048]
                if head.startswith(b"#!"):
                    txt = head.decode("utf-8", errors="ignore")
                    for m in re.finditer(r'["\']?(/[^\s"\']+)["\']?', txt):
                        p = Path(m.group(1))
                        if p.parent.is_dir() and p.parent not in roots:
                            roots.append(p.parent)
                else:
                    rp = ep.resolve().parent
                    if rp not in roots:
                        roots.append(rp)
            except OSError:
                continue

    for root in roots:
        if not root.is_dir():
            continue
        for rel in (
            "icon.png",
            "icon.svg",
            f"{slug}.png",
            f"{slug}.svg",
            "resources/app/resources/linux/code.png",
            f"resources/app/resources/linux/{slug}.png",
            "resources/icon.png",
        ):
            cand = root / rel
            if cand.is_file():
                return str(cand)
        asar = root / "resources" / "app.asar"
        if asar.is_file():
            extracted = _extract_asar_icon(asar, slug, home=h)
            if extracted:
                return extracted
    return ""


def _resolve_theme_icon_file(icon_name: str, *, home: Optional[Path] = None) -> str:
    """Resolve a freedesktop icon name or file path to a concrete .svg/.png on disk."""
    raw = str(icon_name or "").strip()
    if not raw:
        return ""
    h = _home_dir(home)
    ck = (str(h), raw)
    if ck in _ICON_FILE_CACHE:
        cached = _ICON_FILE_CACHE[ck]
        if not cached or Path(cached).is_file():
            return cached

    # 1. Direct file path
    if "/" in raw:
        p = Path(raw).expanduser()
        if p.is_file():
            _ICON_FILE_CACHE[ck] = str(p)
            return str(p)

    stem = Path(raw).stem if raw.lower().endswith((".svg", ".png", ".xpm")) else raw

    # 2. Check bespoke icons first if aither-* / awbeam / awcast
    if stem.startswith(("aither-", "awbeam", "awcast")):
        bp = find_bespoke_icon_path(stem, home=h)
        if bp:
            _ICON_FILE_CACHE[ck] = bp
            return bp

    # 3. Scan standard icon themes (preferring crisp full-color scalable/high-res apps)
    theme_roots = (
        h / ".local" / "share" / "icons" / "hicolor",
        h / ".local" / "share" / "flatpak" / "exports" / "share" / "icons" / "hicolor",
        Path("/usr/share/icons/Papirus"),
        Path("/usr/share/icons/Papirus-Dark"),
        Path("/usr/share/icons/hicolor"),
        Path("/var/lib/flatpak/exports/share/icons/hicolor"),
        Path("/usr/share/icons/Adwaita"),
        Path("/usr/share/icons/breeze"),
    )
    size_dirs = (
        "scalable/apps",
        "256x256/apps",
        "256x256@2/apps",
        "128x128/apps",
        "64x64/apps",
        "48x48/apps",
        "32x32/apps",
        "24x24/apps",
        "16x16/apps",
        "scalable/categories",
        "48x48/categories",
        "64x64/categories",
        "scalable/places",
        "48x48/places",
    )
    for root in theme_roots:
        if not root.is_dir():
            continue
        for sdir in size_dirs:
            base_d = root / sdir
            if not base_d.is_dir():
                continue
            for ext in (".svg", ".png"):
                cand = base_d / f"{stem}{ext}"
                if cand.is_file():
                    _ICON_FILE_CACHE[ck] = str(cand)
                    return str(cand)

    # 4. /usr/share/pixmaps
    pix = Path("/usr/share/pixmaps")
    if pix.is_dir():
        for ext in (".svg", ".png", ""):
            cand = pix / f"{stem}{ext}"
            if cand.is_file():
                _ICON_FILE_CACHE[ck] = str(cand)
                return str(cand)

    # 5. Live Gtk.IconTheme fallback when a display is attached
    if os.environ.get("AWNIX_HEADLESS_TEST_GUARD") != "1" and (
        os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
    ):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Gdk", "4.0")
            from gi.repository import Gdk, Gtk

            disp = Gdk.Display.get_default()
            if disp is not None:
                theme = Gtk.IconTheme.get_for_display(disp)
                if theme.has_icon(stem):
                    paint = theme.lookup_icon(stem, None, 32, 2, Gtk.TextDirection.LTR, 0)
                    fobj = paint.get_file() if paint is not None else None
                    fpath = fobj.get_path() if fobj is not None else None
                    if fpath and Path(fpath).is_file():
                        _ICON_FILE_CACHE[ck] = fpath
                        return fpath
        except Exception:
            pass

    _ICON_FILE_CACHE[ck] = ""
    return ""


def _is_aither_web_class(cls_low: str) -> bool:
    if not cls_low:
        return False
    return (
        cls_low.startswith("chrome-127.0.0.1__")
        or cls_low.startswith("chrome-localhost__")
        or "aitherium.com" in cls_low
        or "openaw.org" in cls_low
        or "fairies.space" in cls_low
        or "a30.sh" in cls_low
        or "opencopilot.dev" in cls_low
        or cls_low.startswith("awnix-app-")
    )


def _match_tokens(haystack: str, tokens: Tuple[str, ...]) -> bool:
    for tok in tokens:
        if not tok:
            continue
        if len(tok) <= 3:
            if re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", haystack):
                return True
        elif tok in haystack:
            return True
    return False


def _friendly_from_unknown(cls: str, title: str) -> Tuple[str, str]:
    raw_c = str(cls or "").strip()
    raw_t = str(title or "").strip()
    if raw_c.lower().startswith("chrome-"):
        body = raw_c[len("chrome-"):]
        body = re.sub(r"-(?:Default|Profile_\d+)$", "", body)
        host = body.split("__", 1)[0].replace("www.", "")
        if raw_t and len(raw_t) <= 36:
            name = raw_t.split(" — ", 1)[0].split(" · ", 1)[0].strip()
        else:
            name = host.split(".", 1)[0].replace("-", " ").title() if host else "Web App"
        slug = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-") or "webapp"
        return slug, name
    base = raw_c.rsplit(".", 1)[-1] if "." in raw_c else raw_c
    if base:
        clean = base.replace("-", " ").replace("_", " ").strip()
        name = clean.title() if clean.islower() else clean
        slug = re.sub(r"[^a-z0-9-]+", "-", base.lower()).strip("-") or "app"
        return slug, name
    if raw_t:
        name = raw_t[:28].strip()
        slug = re.sub(r"[^a-z0-9-]+", "-", name.lower()).strip("-") or "app"
        return slug, name
    return "app", "App"


_TITLE_MATCH_EXACT_CLASSES = frozenset({
    "",
    "desk",
    "aitheros",
    "org.aitheros.a2ui",
    "python3",
    "python",
    "webkitgtk",
})
_TITLE_MATCH_PREFIX_CLASSES = (
    "chrome-",
    "chromium",
    "google-chrome",
    "brave",
    "firefox",
    "awnix-",
    "aither-",
)


def _is_title_match_eligible_class(cls_low: str, init_low: str) -> bool:
    """Only allow Pass 1b bespoke title matching on web/wrapper/shell/empty classes.

    Native 3rd-party apps (antigravity, code, cursor, foot, kitty, obsidian, discord, etc.)
    must NEVER have their real brand icon hijacked by project/file/chat titles mentioning
    keywords like 'fairies', 'hearth', 'atlas', 'lyra', etc.
    """
    if not cls_low and not init_low:
        return True
    for c in (cls_low, init_low):
        if not c:
            continue
        if c in _TITLE_MATCH_EXACT_CLASSES:
            return True
        if c.startswith(_TITLE_MATCH_PREFIX_CLASSES):
            return True
        if _is_aither_web_class(c):
            return True
    return False


def resolve_app_identity(
    cls: str,
    title: str = "",
    initial_class: str = "",
    *,
    home: Optional[Path] = None,
) -> Dict[str, str]:
    """Resolve canonical identity & real icon path for ANY Aitherium or Linux app window."""
    raw_cls = str(cls or "").strip()
    raw_init = str(initial_class or "").strip()
    raw_title = str(title or "").strip()
    cls_low = raw_cls.lower()
    init_low = raw_init.lower()
    title_low = raw_title.lower()
    cls_blob = f"{cls_low} {init_low}".strip()

    # Special pre-check: Proton Mail & ArtCraft are real native/3rd-party apps with their own brand icons
    if "proton" in cls_blob and "mail" in f"{cls_blob} {title_low}":
        ip = _resolve_theme_icon_file("proton-mail", home=home) or _resolve_theme_icon_file("protonmail-desktop", home=home)
        return {
            "app_id": "proton-mail",
            "name": "Proton Mail",
            "icon_path": ip,
            "icon_name": "proton-mail",
            "accent": "#818CF8",
            "glyph": "✉",
        }
    if "artcraft" in cls_blob or (
        _is_title_match_eligible_class(cls_low, init_low)
        and (title_low == "artcraft" or title_low.startswith("artcraft "))
    ):
        ip = _resolve_theme_icon_file("artcraft", home=home)
        return {
            "app_id": "artcraft",
            "name": "ArtCraft",
            "icon_path": ip,
            "icon_name": "artcraft",
            "accent": "#FB7185",
            "glyph": "✦",
        }

    # ── 1. Bespoke Aitherium / openAW / HomeOS / UprizeOS / FAIRIES / Hydra / Media Hub ──
    # Pass 1a: match by class/initialClass tokens first (most specific)
    for app_id, name, icon_name, accent, glyph, cls_toks, _title_toks in _BESPOKE_RULES:
        if _match_tokens(cls_blob, cls_toks):
            return {
                "app_id": app_id,
                "name": name,
                "icon_path": find_bespoke_icon_path(icon_name, home=home),
                "icon_name": icon_name,
                "accent": accent,
                "glyph": glyph,
            }

    # Pass 1b: match by title tokens ONLY on web/wrapper/shell/empty classes
    # (handles Desk sub-windows like AwCode/AitherBrowser AND chrome-127.0.0.1__-Default apps
    # like "Fleet & Tenant Drift Matrix · AitherOS Native" without hijacking native 3rd-party apps)
    if title_low and _is_title_match_eligible_class(cls_low, init_low):
        # Desk sub-window suffix precedence: browsing a page mentioning "Fairies" inside AitherBrowser
        # must keep the AitherBrowser icon (same for AwCode / AitherShell suffixes).
        if cls_low == "desk" or init_low == "desk":
            if title_low == "aitherbrowser" or title_low.endswith(
                ("— aitherbrowser", "- aitherbrowser", "· aitherbrowser", "| aitherbrowser")
            ):
                return {
                    "app_id": "aither-browser",
                    "name": "AitherBrowser",
                    "icon_path": find_bespoke_icon_path("aither-browser", home=home),
                    "icon_name": "aither-browser",
                    "accent": "#22D3EE",
                    "glyph": "◉",
                }
            if title_low == "awcode" or title_low.endswith(("— awcode", "- awcode", "· awcode", "| awcode")):
                return {
                    "app_id": "aither-code",
                    "name": "AwCode",
                    "icon_path": find_bespoke_icon_path("aither-code", home=home),
                    "icon_name": "aither-code",
                    "accent": "#38BDF8",
                    "glyph": "<>",
                }
            if title_low == "aithershell" or title_low.endswith(
                ("— aithershell", "- aithershell", "· aithershell", "| aithershell")
            ):
                return {
                    "app_id": "aither-shell",
                    "name": "AitherShell",
                    "icon_path": find_bespoke_icon_path("aither-shell", home=home),
                    "icon_name": "aither-shell",
                    "accent": "#34D399",
                    "glyph": ">_",
                }

        for app_id, name, icon_name, accent, glyph, _cls_toks, title_toks in _BESPOKE_RULES:
            if _match_tokens(title_low, title_toks):
                return {
                    "app_id": app_id,
                    "name": name,
                    "icon_path": find_bespoke_icon_path(icon_name, home=home),
                    "icon_name": icon_name,
                    "accent": accent,
                    "glyph": glyph,
                }

    # Pass 1c: Desk WM_CLASS default -> AitherDesk
    if cls_low == "desk" or init_low == "desk":
        return {
            "app_id": "aither-desk",
            "name": "AitherDesk",
            "icon_path": find_bespoke_icon_path("aither-desk", home=home),
            "icon_name": "aither-desk",
            "accent": "#38BDF8",
            "glyph": "◈",
        }

    # Pass 1d: Any other local/Aitherium web app window -> NEVER a generic Chrome wheel!
    if _is_aither_web_class(cls_low) or _is_aither_web_class(init_low):
        slug, nice_name = _friendly_from_unknown(raw_cls or raw_init, raw_title)
        return {
            "app_id": f"aither-web-{slug}",
            "name": nice_name,
            "icon_path": find_bespoke_icon_path("aither-openaw", home=home),
            "icon_name": "aither-openaw",
            "accent": "#38BDF8",
            "glyph": "◈",
        }

    # ── 2. Installed Linux & Third-Party Apps (.desktop + Icon Theme + Electron ASAR) ──
    desk_idx = _load_desktop_index(home=home)

    # Check curated 3rd-party specs first for crisp friendly names + preferred icon candidates
    for app_id, name, icon_cands, accent, glyph, match_toks in _THIRDPARTY_SPECS:
        # Don't accidentally match a random website tab inside Chromium as Chromium if it's a chrome-* PWA
        if app_id == "chromium" and (cls_low.startswith("chrome-") or init_low.startswith("chrome-")):
            continue
        if _match_tokens(cls_blob, match_toks):
            # Look up .desktop entry first for its Icon= and Exec=
            d_meta = desk_idx.get(cls_low) or desk_idx.get(init_low) or desk_idx.get(app_id)
            icon_path = ""
            resolved_icon_name = icon_cands[0]
            if d_meta:
                d_icon = str(d_meta.get("icon") or "").strip()
                if d_icon and d_icon.lower() not in _GENERIC_DESKTOP_ICONS:
                    icon_path = _resolve_theme_icon_file(d_icon, home=home)
                    if icon_path:
                        resolved_icon_name = d_icon
            if not icon_path:
                for cand in icon_cands:
                    p = _resolve_theme_icon_file(cand, home=home)
                    if p:
                        icon_path = p
                        resolved_icon_name = cand
                        break
            if not icon_path:
                exec_cmd = str((d_meta or {}).get("exec") or "")
                icon_path = _resolve_installed_app_bundle_icon(app_id, exec_cmd=exec_cmd, home=home)
            return {
                "app_id": app_id,
                "name": name,
                "icon_path": icon_path,
                "icon_name": resolved_icon_name,
                "accent": accent,
                "glyph": glyph,
            }

    # Dynamic .desktop lookup for ANY other installed Linux app
    lookup_keys = [cls_low, init_low]
    if "." in cls_low:
        lookup_keys.append(cls_low.rsplit(".", 1)[-1])
    if "." in init_low:
        lookup_keys.append(init_low.rsplit(".", 1)[-1])
    for key in lookup_keys:
        if not key:
            continue
        d_meta = desk_idx.get(key)
        if d_meta is None:
            continue
        d_name = str(d_meta.get("name") or "").strip() or _friendly_from_unknown(raw_cls, raw_title)[1]
        d_icon = str(d_meta.get("icon") or "").strip()
        icon_path = ""
        if d_icon and d_icon.lower() not in _GENERIC_DESKTOP_ICONS:
            icon_path = _resolve_theme_icon_file(d_icon, home=home)
        if not icon_path:
            icon_path = _resolve_installed_app_bundle_icon(
                d_meta.get("exe_base") or key,
                exec_cmd=str(d_meta.get("exec") or ""),
                home=home,
            )
        if not icon_path and d_icon:
            icon_path = _resolve_theme_icon_file(d_icon, home=home)
        return {
            "app_id": re.sub(r"[^a-z0-9._-]+", "-", key).strip("-") or "app",
            "name": d_name,
            "icon_path": icon_path,
            "icon_name": d_icon or key,
            "accent": "#38BDF8",
            "glyph": (d_name[:1] or "◈").upper(),
        }

    # Direct theme icon lookup by raw WM_CLASS (handles apps with matching theme icon but no .desktop)
    for key in (cls_low, init_low):
        if not key or key.startswith("chrome-"):
            continue
        tp = _resolve_theme_icon_file(key, home=home)
        if tp:
            slug, nice_name = _friendly_from_unknown(raw_cls or raw_init, raw_title)
            return {
                "app_id": slug,
                "name": nice_name,
                "icon_path": tp,
                "icon_name": key,
                "accent": "#38BDF8",
                "glyph": (nice_name[:1] or "◈").upper(),
            }

    # ── 3. Clean Dark-Glass Fallback for Unknown Binaries ──
    slug, nice_name = _friendly_from_unknown(raw_cls or raw_init, raw_title)
    return {
        "app_id": slug,
        "name": nice_name,
        "icon_path": "",
        "icon_name": "",
        "accent": "#38BDF8",
        "glyph": (nice_name[:1] or "◈").upper(),
    }


def list_all_bespoke_icons(*, home: Optional[Path] = None) -> List[Dict[str, str]]:
    """Return metadata for every registered bespoke icon in `_BESPOKE_RULES`."""
    seen: set[str] = set()
    out: List[Dict[str, str]] = []
    for app_id, name, icon_name, accent, glyph, _c, _t in _BESPOKE_RULES:
        if icon_name in seen:
            continue
        seen.add(icon_name)
        out.append({
            "app_id": app_id,
            "name": name,
            "icon_name": icon_name,
            "icon_path": find_bespoke_icon_path(icon_name, home=home),
            "accent": accent,
            "glyph": glyph,
        })
    return out


@functools.lru_cache(maxsize=256)
def _load_texture_cached(icon_path: str, size: int, scale: int = 2) -> Any:
    """Load & HiDPI-rasterize an SVG/PNG icon into a cached Gdk.Texture (<0.1ms on cache hit)."""
    if not icon_path or not Path(icon_path).is_file():
        return None
    try:
        import gi

        gi.require_version("Gdk", "4.0")
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import Gdk, GdkPixbuf

        px = max(12, int(size) * max(1, int(scale)))
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(icon_path, px, px, True)
        if pb is None:
            return None
        return Gdk.Texture.new_for_pixbuf(pb)
    except Exception:
        return None


@functools.lru_cache(maxsize=128)
def _render_monogram_texture(letter: str, accent: str, size: int, scale: int = 2) -> Any:
    """Generate a crisp dark-glass obsidian monogram SVG texture for unknown binaries."""
    ch = re.sub(r"[^A-Za-z0-9◈✦]", "", str(letter or "◈"))[:1].upper() or "◈"
    acc = accent if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(accent or "")) else "#38BDF8"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
        f'<rect x="3" y="3" width="58" height="58" rx="14" fill="#0D1117" stroke="{acc}" stroke-opacity="0.55" stroke-width="2.4"/>'
        f'<text x="32" y="42" text-anchor="middle" fill="#F1F5F9" font-family="Inter,sans-serif" font-size="30" font-weight="700">{ch}</text>'
        f"</svg>"
    ).encode("utf-8")
    try:
        import gi

        gi.require_version("Gdk", "4.0")
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import Gdk, GdkPixbuf

        loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
        px = max(12, int(size) * max(1, int(scale)))
        loader.set_size(px, px)
        loader.write(svg)
        loader.close()
        pb = loader.get_pixbuf()
        if pb is None:
            return None
        return Gdk.Texture.new_for_pixbuf(pb)
    except Exception:
        return None


def make_gtk_icon_widget(
    cls: str,
    title: str = "",
    size: int = 16,
    initial_class: str = "",
    *,
    home: Optional[Path] = None,
) -> Any:
    """Build a crisp HiDPI GTK4 `Gtk.Image` widget for any Aitherium or installed app."""
    ident = resolve_app_identity(cls, title=title, initial_class=initial_class, home=home)
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk
    except Exception:
        return None

    sz = max(12, int(size))
    tex = _load_texture_cached(ident["icon_path"], sz, 2) if ident.get("icon_path") else None
    if tex is None:
        tex = _render_monogram_texture(
            ident.get("name", "")[:1] or ident.get("glyph", "◈"),
            ident.get("accent", "#38BDF8"),
            sz,
            2,
        )
    if tex is not None:
        img = Gtk.Image.new_from_paintable(tex)
        img.set_pixel_size(sz)
        img.set_size_request(sz, sz)
        img.set_halign(Gtk.Align.CENTER)
        img.set_valign(Gtk.Align.CENTER)
        img.add_css_class("awnix-app-icon")
        return img

    if ident.get("icon_name"):
        img = Gtk.Image.new_from_icon_name(ident["icon_name"])
        img.set_pixel_size(sz)
        img.add_css_class("awnix-app-icon")
        return img

    lbl = Gtk.Label(label=ident.get("glyph") or "◈")
    lbl.add_css_class("awnix-app-icon-fallback")
    return lbl


def clear_caches() -> None:
    """Clear desktop/icon/texture caches (useful in tests or after icon pack updates)."""
    global _DESKTOP_INDEX_CACHE, _DESKTOP_INDEX_HOME
    _DESKTOP_INDEX_CACHE = None
    _DESKTOP_INDEX_HOME = ""
    _ICON_FILE_CACHE.clear()
    _load_texture_cached.cache_clear()
    _render_monogram_texture.cache_clear()


def _self_test() -> int:
    samples = [
        ("chrome-www.openaw.org__-Default", "openAW", "aither-openaw"),
        ("chrome-127.0.0.1__aeon-Default", "Aither Command Center · Aeon Ops", "aither-aeon"),
        ("chrome-127.0.0.1__-Default", "Fleet & Tenant Drift Matrix · AitherOS Native", "aither-fleet"),
        ("chrome-127.0.0.1__strata-Default", "AitherStrata — File Manager", "aither-strata"),
        ("chrome-127.0.0.1__copilot_sidepanel.html-Default", "awconnect", "aither-copilot"),
        ("Desk", "AwCode", "aither-code"),
        ("awnix-hearth-desktop", "HomeOS", "aither-hearth"),
        ("awnix-uprize-desktop", "UprizeOS", "aither-uprize"),
        ("fairiesos", "FAIRIES", "aither-fairies"),
        ("salescompel", "SalesCompel CRM", "aither-salescompel"),
        ("eusyra-studio", "Eusyra Studio", "aither-eusyra"),
        ("iris-media-studio", "Iris Media Studio", "aither-eusyra"),
        ("aither-mail", "AitherMail", "aither-mail"),
        ("aitherone", "AitherOne", "aither-one"),
        ("aither-themis", "Themis", "aither-themis"),
        ("aither-athena", "Athena", "aither-athena"),
        ("aither-prometheus", "Prometheus", "aither-prometheus"),
    ]
    for cls, title, exp_id in samples:
        res = resolve_app_identity(cls, title=title)
        assert res["app_id"] == exp_id, f"{cls}/{title} -> {res}"
        assert res["icon_path"] and Path(res["icon_path"]).is_file(), f"missing icon for {exp_id}: {res}"
    print(f"awnix_app_icons --self-test: PASS ({len(samples)} core apps + {len(list_all_bespoke_icons())} bespoke icons verified)")
    return 0


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())
    if len(sys.argv) >= 2:
        c_arg = sys.argv[1]
        t_arg = sys.argv[2] if len(sys.argv) >= 3 else ""
        print(json.dumps(resolve_app_identity(c_arg, title=t_arg), indent=2))
        raise SystemExit(0)
    print(json.dumps(list_all_bespoke_icons(), indent=2))
