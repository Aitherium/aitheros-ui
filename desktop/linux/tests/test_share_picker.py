"""Unit tests for Aitherium Engineering Dark Glass hyprland-share-picker & xdph wiring."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
PICKER_SCRIPT = LINUX_DIR / "hyprland-share-picker"
CHECKIN_SCRIPT = LINUX_DIR / "awnix-fleet-checkin"
USER_CONF = LINUX_DIR / "awnix-user.conf"
XDPH_DROPIN = LINUX_DIR / "systemd-dropins" / "xdg-desktop-portal-hyprland.service.d" / "10-awnix-picker.conf"


def _load_mod(path: Path, name: str) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_parse_window_sharing_list_real_payload():
    mod = _load_mod(PICKER_SCRIPT, "sp_parse")
    raw = (
        "2988291824[HC>]Desk[HT>]Aither[HE>]"
        "2988292800[HC>]awnix-awsh[HT>]AitherShell[HE>]"
        "2989322144[HC>]chrome-127.0.0.1__copilot_sidepanel.html-Default[HT>]awcopilot[HE>]"
        "2989422896[HC>]chromium-browser[HT>]Aitherium/AitherApex-552B · Hugging Face - Chromium[HE>]"
        "2989331600[HC>]Desk[HT>]Aither spirit[HE>]"
        "2989422896[HC>]chromium-browser[HT>]duplicate id ignored[HE>]"
    )
    items = mod.parse_window_sharing_list(raw)
    assert len(items) == 5
    by_id = {w["id"]: w for w in items}
    assert by_id["2988292800"]["class"] == "awnix-awsh"
    assert by_id["2988292800"]["title"] == "AitherShell"
    assert by_id["2988292800"]["is_overlay"] is False
    assert by_id["2989322144"]["is_overlay"] is True
    assert by_id["2989331600"]["is_overlay"] is True
    assert by_id["2989422896"]["title"].startswith("Aitherium/AitherApex")


def test_format_selection_exact_xdph_wire_protocol():
    mod = _load_mod(PICKER_SCRIPT, "sp_wire")
    assert mod.format_selection("screen", "eDP-1", allow_token=False) == "[SELECTION]/screen:eDP-1"
    assert mod.format_selection("screen", "eDP-1", allow_token=True) == "[SELECTION]r/screen:eDP-1"
    assert mod.format_selection("window", "2988292800", allow_token=False) == "[SELECTION]/window:2988292800"
    assert mod.format_selection("window", "2988292800", allow_token=True) == "[SELECTION]r/window:2988292800"
    assert mod.format_selection("region", "eDP-1@120,80,1280,720", allow_token=False) == "[SELECTION]/region:eDP-1@120,80,1280,720"
    assert mod.format_selection("region", "eDP-1@120,80,1280,720", allow_token=True) == "[SELECTION]r/region:eDP-1@120,80,1280,720"
    with pytest.raises(ValueError):
        mod.format_selection("bogus", "eDP-1")
    with pytest.raises(ValueError):
        mod.format_selection("screen", "")


def test_parse_slurp_output():
    mod = _load_mod(PICKER_SCRIPT, "sp_slurp")
    assert mod.parse_slurp_output("eDP-1 100 200 1280 720\n") == "eDP-1@100,200,1280,720"
    assert mod.parse_slurp_output("DP-1 0 0 1920 1080") == "DP-1@0,0,1920,1080"
    assert mod.parse_slurp_output("") is None
    assert mod.parse_slurp_output("eDP-1 10 20 0 500") is None
    assert mod.parse_slurp_output("bad line") is None


def test_normalize_monitors_and_enrich_windows_order():
    mod = _load_mod(PICKER_SCRIPT, "sp_enrich")
    mons = mod.normalize_monitors(
        [
            {
                "id": 1,
                "name": "HDMI-A-1",
                "make": "LG",
                "model": "UltraFine",
                "width": 3840,
                "height": 2160,
                "refreshRate": 60.0,
                "x": 1920,
                "y": 0,
                "scale": 1.5,
                "focused": False,
                "activeWorkspace": {"id": 2, "name": "2"},
            },
            {
                "id": 0,
                "name": "eDP-1",
                "make": "BOE",
                "model": "NE160QDM-NZ6",
                "width": 2560,
                "height": 1600,
                "refreshRate": 165.0,
                "x": 0,
                "y": 0,
                "scale": 1.33,
                "focused": True,
                "activeWorkspace": {"id": 6, "name": "6"},
            },
        ]
    )
    assert len(mons) == 2
    assert mons[0]["name"] == "eDP-1"
    assert mons[0]["logical_w"] == 1920
    assert mons[0]["logical_h"] == 1200
    assert mons[1]["name"] == "HDMI-A-1"

    entries = mod.parse_window_sharing_list(
        "101[HC>]Desk[HT>]Aither spirit[HE>]"
        "102[HC>]foot[HT>]foot[HE>]"
        "103[HC>]chromium-browser[HT>]Docs - Chromium[HE>]"
    )
    clients = [
        {"address": "0xaaa", "class": "chromium-browser", "title": "Docs - Chromium", "workspace": {"id": 6, "name": "6"}, "size": [1900, 1100]},
        {"address": "0xbbb", "class": "foot", "title": "foot", "workspace": {"id": 1, "name": "1"}, "size": [900, 600]},
    ]
    enriched = mod.enrich_windows(entries, clients, active_addr="0xaaa")
    # Active primary window first, other primary app second, overlay last
    assert [w["id"] for w in enriched] == ["103", "102", "101"]
    assert enriched[0]["focused"] is True
    assert enriched[0]["workspace"] == "6"
    assert enriched[0]["width"] == 1900
    assert enriched[2]["is_overlay"] is True

    # Filter matches by title, app label, or workspace
    assert [w["id"] for w in mod.filter_windows(enriched, "chromium")] == ["103"]
    assert [w["id"] for w in mod.filter_windows(enriched, "foot")] == ["102"]


def test_theme_resolution_aitherium_and_gargbot_and_css_gtk4_clean(tmp_path: Path):
    mod = _load_mod(PICKER_SCRIPT, "sp_theme")

    # Default Aitherium Obsidian
    th_a = mod.resolve_theme_and_brand(home=tmp_path)
    assert th_a["tenant"] == "aitherium"
    assert th_a["bg_deep"].lower() == "#07080b"
    assert th_a["accent"].lower() == "#00e5ff"
    assert "AITHERIUM" in th_a["kicker"]
    css_a = mod.build_css(th_a).decode("utf-8")
    assert ".sp-card" in css_a
    assert "overflow:" not in css_a  # GTK4 uses Gtk.Overflow.HIDDEN, not CSS overflow

    # Custom tenant skinning (Slate + Gold)
    tenant_home = tmp_path / "acme"
    (tenant_home / ".aither").mkdir(parents=True)
    (tenant_home / ".aither" / "tenant.json").write_text(
        json.dumps({"slug": "acme", "tenant_id": "tnt_acme", "brand": "AcmeBot", "accent": "#f4b740"}),
        encoding="utf-8",
    )
    th_g = mod.resolve_theme_and_brand(home=tenant_home)
    assert th_g["tenant"] == "acme"
    assert th_g["accent"].lower() == "#f4b740"
    assert th_g["bg_deep"].lower() == "#0d1117"
    assert "ACMEBOT" in th_g["kicker"]


def test_self_test_cli_and_fleet_wiring(tmp_path: Path):
    proc = subprocess.run(
        [sys.executable, str(PICKER_SCRIPT), "--self-test"],
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(proc.stdout.strip())
    assert payload["ok"] is True

    # Verify systemd drop-in exists and uses portable %h (zero hardcoded /home/wzns)
    assert XDPH_DROPIN.is_file()
    dropin_txt = XDPH_DROPIN.read_text(encoding="utf-8")
    assert "%h/.local/bin" in dropin_txt
    assert "/home/wzns" not in dropin_txt

    # Verify awnix-user.conf enables frosted glass blur on awnix-share-picker
    uc_txt = USER_CONF.read_text(encoding="utf-8")
    assert "awnix-share-picker" in uc_txt

    # Verify awnix-fleet-checkin includes hyprland-share-picker and the xdph drop-in
    fc = _load_mod(CHECKIN_SCRIPT, "sp_fc")
    assert "hyprland-share-picker" in fc.BIN_FILES
    plan = fc._collect_artifact_plan(LINUX_DIR, tmp_path)
    labels = {rel for _, _, _, _, rel in plan}
    assert "bin/hyprland-share-picker" in labels
    assert "systemd/xdg-desktop-portal-hyprland.service.d/10-awnix-picker.conf" in labels
