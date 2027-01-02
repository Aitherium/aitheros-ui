"""Regression tests for awnix-hearth-desktop native Linux topbar clearance & standalone popout actions."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
HEARTH_BIN = LINUX_DIR / "awnix-hearth-desktop"
HEARTH_WEB_DIR = LINUX_DIR / "hearth-web"


def _load_hearth_mod(name: str = "awnix_hearth_desktop_topbar_mod"):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(HEARTH_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_native_webkit_url_appends_native_topbar_on_linux_only() -> None:
    hd = _load_hearth_mod("awnix_hearth_desktop_topbar_url")

    # Native Linux LayerShell WebKitGTK window gets ?native_topbar=1
    u_linux = hd.build_native_webkit_url("http://127.0.0.1:47942/", platform="linux", env={})
    assert u_linux == "http://127.0.0.1:47942/?native_topbar=1"

    # Preserves existing query parameters and is idempotent
    u_q = hd.build_native_webkit_url("http://127.0.0.1:47942/?theme=hearth", platform="linux", env={})
    assert "theme=hearth" in u_q and "native_topbar=1" in u_q
    assert hd.build_native_webkit_url(u_q, platform="linux", env={}).count("native_topbar=") == 1

    # Explicit opt-out or non-Linux platform leaves URL unchanged (standalone menubar preserved)
    assert hd.build_native_webkit_url("http://127.0.0.1:47942/", platform="linux", env={"HEARTH_NATIVE_TOPBAR": "0"}) == "http://127.0.0.1:47942/"
    assert hd.build_native_webkit_url("http://127.0.0.1:47942/", platform="win32", env={}) == "http://127.0.0.1:47942/"


def test_hearth_web_has_native_topbar_css_and_js_rules() -> None:
    css = (HEARTH_WEB_DIR / "hearth.css").read_text(encoding="utf-8")
    js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")

    # JS detects native_topbar=1 and applies body.has-native-topbar cleanly
    assert 'URL_PARAMS.get("native_topbar")' in js
    assert "has-native-topbar" in js
    assert "HAS_NATIVE_TOPBAR" in js

    # CSS hides left/right menubar chrome & floats only the centered pill strip below y=0..32px
    assert "body.has-native-topbar .macos-menubar" in css
    assert "body.has-native-topbar .macos-menubar-left" in css
    assert "body.has-native-topbar .macos-menubar-right" in css
    assert "top: 38px;" in css
    assert "body.has-native-topbar:not(.is-embedded) .macos-menubar .home-verbs-bar" in css
    assert "body.has-native-topbar:not(.is-embedded) .macos-menubar #aitheros-operator-bar" in css


def test_resolve_hearth_popout_app_action(tmp_path: Path) -> None:
    hd = _load_hearth_mod("awnix_hearth_desktop_popout_mod")
    lbin = tmp_path / ".local" / "bin"
    lbin.mkdir(parents=True)
    (lbin / "awnix-open-app").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")

    argv = hd.resolve_hearth_action("hearth.popout_app", {"card_id": "note", "port": 47942}, home=tmp_path)
    assert argv == [str(lbin / "awnix-open-app"), "http://127.0.0.1:47942/app/note", "hearth-app-note"]

    # Rejects empty/invalid card IDs
    assert hd.resolve_hearth_action("hearth.popout_app", {"card_id": ""}, home=tmp_path) is None
    # Falls back to default port when invalid port passed
    argv_def = hd.resolve_hearth_action("hearth.popout_app", {"card_id": "kanban", "port": 12}, home=tmp_path)
    assert argv_def == [str(lbin / "awnix-open-app"), "http://127.0.0.1:47942/app/kanban", "hearth-app-kanban"]
