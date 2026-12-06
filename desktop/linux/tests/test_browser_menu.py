"""Unit tests for awnix-browser-menu (full browser menu items, CDP/URL resolution, full-window open)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path


def _load_mod():
    p = Path(__file__).resolve().parent.parent / "awnix-browser-menu"
    spec = importlib.util.spec_from_loader(
        "awnix_browser_menu_mod", importlib.machinery.SourceFileLoader("awnix_browser_menu_mod", str(p))
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_menu_contains_all_required_browser_actions():
    m = _load_mod()
    ids = {it["id"] for _sec, items in m.MENU_SECTIONS for it in items}
    expected = {
        "back", "forward", "reload", "open_full", "new_tab", "new_win", "incognito",
        "downloads", "downloads_dir", "history", "bookmarks", "extensions", "settings", "passwords",
        "find", "print", "zoom_out", "zoom_reset", "zoom_in", "devtools", "copy_url",
    }
    assert expected.issubset(ids)


def test_url_resolution_cdp_and_chrome_class():
    m = _load_mod()
    # CDP match wins when title matches
    u1 = m.resolve_active_page_url(
        {"title": "Antigravity - Google Chrome", "class": "chrome-antigravity.google.com__u_1-Default"},
        cdp_targets=[{"title": "Antigravity", "url": "https://antigravity.google.com/u/1/workspace"}],
    )
    assert u1 == "https://antigravity.google.com/u/1/workspace"

    # Fallback to WM_CLASS reconstruction when CDP is unavailable
    u2 = m.resolve_active_page_url(
        {"title": "Antigravity", "class": "chrome-antigravity.google.com__u_1-Default"},
        cdp_targets=[],
    )
    assert u2 == "https://antigravity.google.com/u/1"


def test_build_browser_open_cmd_never_uses_app_flag():
    m = _load_mod()
    c1 = m.build_browser_open_cmd("chrome://downloads", has_normal_window=False, browser_bin="chromium-browser")
    assert c1 == ["chromium-browser", "--ozone-platform=wayland", "--new-window", "chrome://downloads"]
    assert not any(a.startswith("--app=") for a in c1)

    c2 = m.build_browser_open_cmd("chrome://history", has_normal_window=True, browser_bin="chromium-browser")
    assert c2 == ["chromium-browser", "--ozone-platform=wayland", "--new-tab", "chrome://history"]

    c3 = m.build_browser_open_cmd("chrome://newtab", incognito=True, browser_bin="chromium-browser")
    assert "--incognito" in c3
