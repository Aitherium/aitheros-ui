"""Tests for 2-finger pinch -> Ctrl+= / Ctrl+- zoom bridge in awnix-gestures."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from unittest import mock

GESTURES_PATH = Path(__file__).resolve().parents[1] / "awnix-gestures"


def _load_gestures():
    loader = importlib.machinery.SourceFileLoader("awnix_gestures_pinch2f", str(GESTURES_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_should_pinch_2f_zoom_targets_keyboard_zoom_apps_only():
    g = _load_gestures()
    cfg = dict(g.DEFAULT_CONFIG)

    assert g.should_pinch_2f_zoom({"address": "0x1", "class": "antigravity", "title": "Antigravity"}, cfg) is True
    assert g.should_pinch_2f_zoom({"address": "0x2", "class": "code-oss", "title": "VS Code"}, cfg) is True
    assert g.should_pinch_2f_zoom({"address": "0x3", "class": "jetbrains-idea", "title": "IntelliJ"}, cfg) is True
    assert g.should_pinch_2f_zoom({"address": "0x4", "class": "com.mitchellh.ghostty", "title": "Ghostty"}, cfg) is True
    assert g.should_pinch_2f_zoom({"address": "0x5", "class": "obsidian", "title": "Vault"}, cfg) is True
    assert g.should_pinch_2f_zoom({"address": "0x6", "class": "Desk", "title": "AitherShell — Terminal"}, cfg) is True

    # Native pinch-zoom apps must NOT be double-zoomed
    assert g.should_pinch_2f_zoom({"address": "0x7", "class": "chromium-browser", "title": "Docs"}, cfg) is False
    assert g.should_pinch_2f_zoom({"address": "0x8", "class": "firefox", "title": "Firefox"}, cfg) is False
    assert g.should_pinch_2f_zoom({"address": "0x9", "class": "Desk", "title": "Discord — AitherBrowser"}, cfg) is False
    assert g.should_pinch_2f_zoom({"address": "0xa", "class": "blender", "title": "Blender"}, cfg) is False
    assert g.should_pinch_2f_zoom(
        {"address": "0xb", "class": "chrome-127.0.0.1__capture-studio-Default", "title": "Capture Studio"}, cfg
    ) is False

    # No false substring match on 'code'
    assert g.should_pinch_2f_zoom({"address": "0xc", "class": "barcode-scanner", "title": "Scanner"}, cfg) is False

    # Disabled via config
    off = dict(cfg, pinch_2f_zoom=False)
    assert g.should_pinch_2f_zoom({"address": "0x1", "class": "antigravity", "title": "Antigravity"}, off) is False


def test_should_pinch_2f_zoom_all_except_native_mode():
    g = _load_gestures()
    cfg = dict(g.DEFAULT_CONFIG, pinch_2f_zoom_mode="all_except_native")

    assert g.should_pinch_2f_zoom({"address": "0x1", "class": "custom-electron-app", "title": "App"}, cfg) is True
    assert g.should_pinch_2f_zoom({"address": "0x2", "class": "firefox", "title": "Firefox"}, cfg) is False
    assert g.should_pinch_2f_zoom({"address": "0x3", "class": "Desk", "title": "Page — AitherBrowser"}, cfg) is False


def test_pinch_2f_zoomer_live_steps_and_debounce():
    g = _load_gestures()
    dispatched: list[tuple[str, int]] = []
    osds: list[str] = []
    cfg = dict(g.DEFAULT_CONFIG, pinch_2f_zoom_step=1.15, pinch_2f_zoom_min_interval_s=0.08)
    zoomer = g.Pinch2FZoomer(
        dispatch_fn=lambda addr, d: dispatched.append((addr, d)),
        cfg_fn=lambda: cfg,
        osd_fn=lambda msg: osds.append(msg),
    )

    antigrav = {"address": "0x5572dc412560", "class": "antigravity", "title": "Antigravity"}
    assert zoomer.begin(antigrav) is True

    # Small jitter below 1.15 threshold does nothing
    assert zoomer.update(1.08, now=1.00) == 0
    assert dispatched == []

    # Spreading to 1.18 fires +1 (Ctrl+=)
    assert zoomer.update(1.18, now=1.10) == 1
    assert dispatched == [("0x5572dc412560", 1)]

    # Burst within min_interval_s (0.08s) is debounced
    assert zoomer.update(1.40, now=1.13) == 0
    assert len(dispatched) == 1

    # Continued spread after interval fires second +1
    assert zoomer.update(1.40, now=1.25) == 1
    assert dispatched == [("0x5572dc412560", 1), ("0x5572dc412560", 1)]

    # Reversing pinch inward (1.40 -> 1.15 -> ratio 0.82 <= 1/1.15 = 0.869) fires -1 (Ctrl+-)
    assert zoomer.update(1.15, now=1.40) == -1
    assert dispatched[-1] == ("0x5572dc412560", -1)

    assert zoomer.end() == 3
    assert zoomer.active is False
    assert zoomer.update(1.50, now=2.00) == 0


def test_dispatch_pinch_zoom_shortcut_uses_hyprland_sendshortcut():
    g = _load_gestures()
    with mock.patch.object(g, "hypr_dispatch") as hd:
        g._dispatch_pinch_zoom_shortcut("0xabc", 1)
        g._dispatch_pinch_zoom_shortcut("0xabc", -1)
    assert hd.call_args_list == [
        mock.call("sendshortcut", "CTRL, equal, address:0xabc"),
        mock.call("sendshortcut", "CTRL, minus, address:0xabc"),
    ]
