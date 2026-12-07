"""Tests for awnix-palette Launcher discoverability of recorder, power, WoL, stratagem & dictate."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path


LINUX_DIR = Path(__file__).resolve().parent.parent
PALETTE_BIN = LINUX_DIR / "awnix-palette"
RECORD_DESKTOP = LINUX_DIR / "awnix-record.desktop"
POWER_DESKTOP = LINUX_DIR / "awnix-power.desktop"


def _load_palette_module():
    loader = importlib.machinery.SourceFileLoader("awnix_palette_mod", str(PALETTE_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_palette_search_discovers_record_power_wol_stratagem_dictate():
    mod = _load_palette_module()
    expected_queries = {
        "record": {"ctrl-record-screen", "ctrl-record-region", "ctrl-record-stop", "ctrl-record-folder"},
        "sleep": {"ctrl-sleep", "ctrl-power-menu", "ctrl-power-settings"},
        "hibernate": {"ctrl-hibernate", "ctrl-power-menu", "ctrl-power-settings"},
        "wol": {"ctrl-wol", "ctrl-power-settings"},
        "power": {"ctrl-power-menu", "ctrl-power-settings"},
        "stratagem": {"ctrl-stratagem"},
        "dictate": {"ctrl-dictate"},
    }
    for query, must_have in expected_queries.items():
        results = mod.headless_search(query)
        found_ids = {r["id"] for r in results}
        missing = must_have - found_ids
        assert not missing, f"query {query!r} missing {missing}; got {found_ids}"

    lock_item = next(q for q in mod.QUICK_CONTROLS if q["id"] == "ctrl-lock")
    assert lock_item["cmd"] == "~/.local/bin/awnix-power lock"


def test_desktop_entries_valid_and_portable():
    rec = RECORD_DESKTOP.read_text(encoding="utf-8")
    assert "Name=Screen Recorder" in rec
    assert "Keywords=record;screen;video;capture;wf-recorder;mp4;" in rec
    assert "Exec=awnix-record" in rec
    assert "/home/wzns" not in rec

    pwr = POWER_DESKTOP.read_text(encoding="utf-8")
    assert "Name=Power & Wake-on-LAN" in pwr
    assert "Keywords=power;sleep;suspend;hibernate;lock;timers;wol;wake;" in pwr
    assert "Exec=awnix-power settings" in pwr
    assert "/home/wzns" not in pwr
