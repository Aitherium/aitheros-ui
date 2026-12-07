"""Unit tests for awnix-shell-mode left sidebar Push vs Overlay persistence & exclusive-zone logic."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import tempfile
from pathlib import Path


LINUX_DIR = Path(__file__).resolve().parent.parent
SHELL_MODE_BIN = LINUX_DIR / "awnix-shell-mode"


def _load_shell_mode():
    loader = importlib.machinery.SourceFileLoader("awnix_shell_mode_test", str(SHELL_MODE_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_left_rail_layer_spec_push_vs_overlay():
    mod = _load_shell_mode()

    # Pinned + Push -> Layer.TOP + full exclusive_zone (pushes apps right!)
    s_push = mod.compute_left_rail_layer_spec(expanded=True, pinned=True, mode="push", width=248)
    assert s_push["layer"] == "top"
    assert s_push["exclusive_zone"] == 248
    assert s_push["width"] == 248
    assert s_push["keyboard_mode"] == "on_demand"

    # Pinned + Overlay -> Layer.OVERLAY + exclusive_zone=0 (draws over apps without reflow!)
    s_over = mod.compute_left_rail_layer_spec(expanded=True, pinned=True, mode="overlay", width=248)
    assert s_over["layer"] == "overlay"
    assert s_over["exclusive_zone"] == 0
    assert s_over["width"] == 248

    # Unpinned hover -> Layer.OVERLAY + EDGE_STRIP_W (8)
    s_hover = mod.compute_left_rail_layer_spec(expanded=True, pinned=False, mode="push", width=248)
    assert s_hover["layer"] == "overlay"
    assert s_hover["exclusive_zone"] == mod.EDGE_STRIP_W

    # Collapsed -> Layer.OVERLAY + EDGE_STRIP_W + keyboard_mode=none
    s_col = mod.compute_left_rail_layer_spec(expanded=False, pinned=False, mode="push", width=248)
    assert s_col["layer"] == "overlay"
    assert s_col["exclusive_zone"] == mod.EDGE_STRIP_W
    assert s_col["width"] == mod.EDGE_STRIP_W
    assert s_col["keyboard_mode"] == "none"


def test_left_rail_prefs_persistence_preserves_desktop_json():
    mod = _load_shell_mode()
    with tempfile.TemporaryDirectory(prefix="awnix-rail-") as td:
        p = Path(td) / "desktop.json"
        p.write_text(json.dumps({"schema": 1, "modules": {"left_rail": True}}), encoding="utf-8")

        d = mod.load_left_rail_prefs(p)
        assert d["pinned"] is True
        assert d["mode"] == "push"
        assert d["width"] == mod.DEFAULT_LEFT_W

        mod.save_left_rail_prefs(pinned=True, mode="overlay", width=272, path=p)
        reloaded = mod.load_left_rail_prefs(p)
        assert reloaded == {"pinned": True, "mode": "overlay", "width": 272}

        raw = json.loads(p.read_text(encoding="utf-8"))
        assert raw["modules"]["left_rail"] is True  # preserved!


def test_no_hardcoded_wzns_paths_in_shell_mode():
    src = SHELL_MODE_BIN.read_text(encoding="utf-8")
    assert "/home/wzns/.local/bin/" not in src


def test_single_instance_flock_blocks_duplicate(monkeypatch):
    mod = _load_shell_mode()
    with tempfile.TemporaryDirectory(prefix="awnix-flock-") as td:
        monkeypatch.setenv("XDG_RUNTIME_DIR", td)
        fh1 = mod._acquire_single_instance_lock("awnix-shell-left")
        assert fh1 is not None
        fh2 = mod._acquire_single_instance_lock("awnix-shell-left")
        assert fh2 is None
        fh1.close()
        fh3 = mod._acquire_single_instance_lock("awnix-shell-left")
        assert fh3 is not None
        fh3.close()

