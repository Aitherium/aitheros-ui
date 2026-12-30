"""Regression tests for zero-flap OS switching, Stage Manager visual stacks, and A2UI rich synthesis."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    sys.dont_write_bytecode = True
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_waybar_active_config_ignores_unused_custom_menu_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Switching OS tiers in single-bar unified mode must NOT restart awnix-waybar-top.service (SIGUSR2 only!)."""
    ad = _load("ad_waybar_no_restart_test", "aither-desktop")
    wb_dir = tmp_path / "waybar"
    th_dir = tmp_path / "theme"
    wb_dir.mkdir(parents=True)
    th_dir.mkdir(parents=True)

    calls: List[List[str]] = []
    monkeypatch.setattr(ad.shutil, "which", lambda c: f"/usr/bin/{c}" if c in ("systemctl", "pkill") else None)
    monkeypatch.setattr(ad.subprocess, "run", lambda cmd, **_kw: (calls.append(list(cmd)) or mock.Mock(returncode=0, stdout="active\ninactive\n")))

    active_states = {"awnix-waybar-top.service": True, "awnix-taskbar-top.service": False}
    cfg_h = {
        "schema": 3,
        "ui_shell": "hearth",
        "layout_mode": "command",
        "top_bar_mode": "single",
        "theme": {"preset": "hearth", **ad.PRESETS["hearth"]},
        "modules": {"canvas": True},
    }
    res1 = ad._sync_and_reload_waybar(
        cfg_h,
        brand_info={"brand": "Hearth", "slug": "hearth", "is_branded": True},
        waybar_dir=wb_dir,
        theme_dir=th_dir,
        src_dir=LINUX_DIR,
        unit_states=active_states,
    )
    assert res1["action"] == "restart"  # initial file creation

    # Now switch Hearth -> UprizeOS -> AitherOS -> FAIRIES: only unused custom/menu changes -> ZERO restarts!
    for sh, br, slug, preset in (
        ("uprizeos", "UprizeOS", "uprize", "uprizeos"),
        ("aitheros", "AitherOS", "aitherium", "aitherium-obsidian"),
        ("fairies", "FAIRIES", "fairies", "fairies"),
        ("hearth", "Hearth", "hearth", "hearth"),
    ):
        calls.clear()
        cfg_s = {
            "schema": 3,
            "ui_shell": sh,
            "layout_mode": "command",
            "top_bar_mode": "single",
            "theme": {"preset": preset, **ad.PRESETS[preset]},
            "modules": {"canvas": True},
        }
        res = ad._sync_and_reload_waybar(
            cfg_s,
            brand_info={"brand": br, "slug": slug, "is_branded": True},
            waybar_dir=wb_dir,
            theme_dir=th_dir,
            src_dir=LINUX_DIR,
            unit_states=active_states,
        )
        assert res["cfg_changed"] is False, f"{sh}: unused custom/menu must not trigger Waybar restart"
        assert res["action"] in ("sigusr2", "noop"), f"{sh}: expected sigusr2/noop, got {res}"
        assert not any("restart" in c for c in calls), f"{sh}: unexpected Waybar restart: {calls}"
        assert ["pkill", "-RTMIN+11", "-x", "waybar"] in calls


def test_aitheros_and_uprizeos_share_spatial_surface_zero_restart_transition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Switching between AitherOS (Spatial + 1M particles) and UprizeOS (Spatial minus particles) pokes socket with ZERO cold restart."""
    ad = _load("ad_spatial_transition_test", "aither-desktop")

    active_units = {"awnix-uprize-desktop.service": True, "awnix-hearth-desktop.service": False, "awnix-desktop-canvas.service": False}
    poked_uprize: List[str] = []
    run_calls: List[List[str]] = []

    monkeypatch.setattr(ad.shutil, "which", lambda c: "/usr/bin/systemctl" if c == "systemctl" else None)
    monkeypatch.setattr(ad, "_unit_active", lambda u: bool(active_units.get(u, False)))
    monkeypatch.setattr(ad, "_poke_uprize_desktop", lambda cmd="reload": (poked_uprize.append(cmd) or "ok"))
    monkeypatch.setattr(ad.subprocess, "run", lambda cmd, **_kw: (run_calls.append(list(cmd)) or mock.Mock(returncode=0)))

    ad._sync_desktop_surface_transition("aitheros", use_legacy_cairo=False, has_hearth_bin=True, has_uprize_bin=True)
    assert poked_uprize == ["tier aitheros"]
    assert run_calls == [], f"Expected zero systemctl restarts on uprizeos->aitheros switch, got {run_calls}"

    poked_uprize.clear()
    ad._sync_desktop_surface_transition("uprizeos", use_legacy_cairo=False, has_hearth_bin=True, has_uprize_bin=True)
    assert poked_uprize == ["tier uprizeos"]
    assert run_calls == [], f"Expected zero systemctl restarts on aitheros->uprizeos switch, got {run_calls}"


def test_uprize_desktop_reads_active_tier_and_appends_query(tmp_path: Path) -> None:
    up = _load("uprize_tier_query_test", "awnix-uprize-desktop")
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(json.dumps({"ui_shell": "aitheros"}), encoding="utf-8")
    assert up._read_active_os_tier(home=tmp_path) == "aitheros"
    assert up._append_tier_query("http://127.0.0.1:47940/", "aitheros") == "http://127.0.0.1:47940/?tier=aitheros"
    assert up._append_tier_query("http://127.0.0.1:47940/?tier=uprizeos", "aitheros") == "http://127.0.0.1:47940/?tier=uprizeos"


def test_hearth_js_does_not_morph_into_fake_uprize_ghost_surface() -> None:
    js = (LINUX_DIR / "hearth-web" / "hearth.js").read_text(encoding="utf-8")
    assert "Switching to ▲ UprizeOS" in js
    assert "Igniting UprizeOS Universe" not in js
    assert "_stageSwitchLockUntil" in js


def test_stage_manager_clean_a2ui_labels_and_zero_tofu_box_glyphs() -> None:
    st = _load("awnix_stage_overhaul_test", "awnix-stage")
    assert st.glyph_for_class("chuzz", "Chuzz") == "◉"
    assert st.glyph_for_class("unknown-custom-app", "Mystery") != "□"
    assert st.short_stack_label("org.aitheros.a2ui", "ZeroAuthy — Sovereign OIDC & Passkeys") == "ZeroAuthy"
    assert st.short_stack_label("org.aitheros.a2ui", "SalesCompel — Native CRM Desk") == "SalesCompel"
    # Verify fixed compact Cairo thumbnail dimensions (never 340px vertical portrait blowouts)
    assert st.THUMB_H <= 96
    assert st.DESK_STACK_H <= 104


def test_a2ui_host_rejects_audio_lora_hallucinations_and_parses_structured_json() -> None:
    a2 = _load("awnix_a2ui_overhaul_test", "awnix-a2ui-host")

    # Audio-LoRA hallucinations rejected for text prompts
    assert a2._is_degenerate_llm_reply("Quiet ambient pause with no spoken words.", "Give me a 5-bullet world briefing") is True
    assert a2._is_degenerate_llm_reply("Three 440 Hz pure middle-A sine tones separated by silence.", "Give 3 tech headlines") is True
    assert a2._is_degenerate_llm_reply("An 880 Hz high-pitched octave sine tone with no speech.", "Summarize markets") is True
    # Valid answers accepted
    assert a2._is_degenerate_llm_reply("1. Sovereign AI hardware adoption accelerated in Q4.", "Give me a 5-bullet world briefing") is False

    # Structured JSON parsing into rich cards + KPI metrics + live sources
    raw_json = json.dumps({
        "title": "World & Tech Briefing",
        "summary": "Sovereign AI silicon and regulatory shifts lead today's global tech headlines.",
        "metrics": [{"label": "Stories", "value": "5 curated"}, {"label": "Source", "value": "Live Mesh"}],
        "sections": [
            {"heading": "Top Headlines", "items": ["Regulators review major exchange deal", "Open-weight local models hit 100 tok/s"]},
        ],
    })
    summary, clean_t, metrics, sections = a2._parse_structured_a2ui_reply(
        f"```json\n{raw_json}\n```",
        "Give me a 5-bullet world and tech briefing",
        sources=[{"title": "Bloomberg Tech", "url": "https://bloomberg.com/tech", "snippet": "News"}],
    )
    assert clean_t == "World & Tech Briefing"
    assert "Sovereign AI" in summary
    assert len(metrics) == 2
    assert len(sections) == 2
    assert sections[-1]["heading"] == "Live Sources (AitherSearch)"

    # Contextual actions: briefing gets Refresh + Copy + Open Top Source (never hardcoded Open Terminal!)
    acts = a2._contextual_actions_for_window(
        "Give me a 5-bullet world and tech briefing",
        "note",
        sources=[{"title": "Bloomberg", "url": "https://bloomberg.com/tech", "snippet": "x"}],
    )
    labels = [a["label"] for a in acts]
    assert any("Refresh" in l for l in labels)
    assert any("Copy" in l for l in labels)
    assert any("Open Top Source" in l for l in labels)
    assert "Open Terminal" not in labels
