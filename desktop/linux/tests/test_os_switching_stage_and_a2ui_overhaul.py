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
    assert poked_uprize == ["appearance obsidian", "tier aitheros"]
    assert run_calls == [], f"Expected zero systemctl restarts on uprizeos->aitheros switch, got {run_calls}"

    poked_uprize.clear()
    ad._sync_desktop_surface_transition("uprizeos", use_legacy_cairo=False, has_hearth_bin=True, has_uprize_bin=True)
    assert poked_uprize == ["appearance obsidian", "tier uprizeos"]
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


def test_contrasting_light_presets_for_all_four_os_editions_and_appearance_persistence() -> None:
    """All 4 OS editions expose curated 5-theme contrasting presets (obsidian/stone/nordic/forest/contrast) and preserve color_scheme across OS switches."""
    ad = _load("ad_light_presets_test", "aither-desktop")
    for stage in ("hearth", "aitheros", "uprizeos", "fairies"):
        for mode in ("stone", "nordic", "forest", "contrast"):
            preset = f"{stage}-{mode}"
            assert preset in ad.PRESETS, f"Missing curated preset {preset}"
            assert ad._resolve_preset_for_stage(stage, {"color_scheme": mode}) == preset
        # Legacy 'light' alias maps cleanly to editorial Warm Stone
        assert ad._resolve_preset_for_stage(stage, {"color_scheme": "light"}) == f"{stage}-stone"
        assert ad.PRESETS[f"{stage}-stone"].get("is_light") is True
        assert ad._resolve_preset_for_stage(stage, {"color_scheme": "obsidian"}) != f"{stage}-stone"
    assert ad._resolve_color_scheme({"color_scheme": "stone"}) == "stone"
    assert ad._resolve_color_scheme({"color_scheme": "nordic"}) == "nordic"
    assert ad._resolve_color_scheme({"color_scheme": "forest"}) == "forest"
    assert ad._resolve_color_scheme({"color_scheme": "contrast"}) == "contrast"
    assert ad._resolve_color_scheme({"color_scheme": "dark"}) == "obsidian"
    assert ad._resolve_color_scheme({"theme": {"is_light": True}}) == "stone"


def test_warm_standby_surface_transition_zero_cold_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    """Warm-standby transition flips Hearth <-> UprizeOS via hide/show sockets with ZERO systemctl stop/restart calls."""
    ad = _load("ad_warm_standby_test", "aither-desktop")
    active = {
        "awnix-uprize-desktop.service": True,
        "awnix-hearth-desktop.service": True,
        "awnix-desktop-canvas.service": False,
    }
    poked_uprize: List[str] = []
    poked_hearth: List[str] = []
    run_calls: List[List[str]] = []

    monkeypatch.setattr(ad.shutil, "which", lambda c: "/usr/bin/systemctl" if c == "systemctl" else None)
    monkeypatch.setattr(ad, "_unit_active", lambda u: bool(active.get(u, False)))
    monkeypatch.setattr(ad, "_poke_uprize_desktop", lambda cmd="reload": (poked_uprize.append(cmd) or "ok"))
    monkeypatch.setattr(ad, "_poke_hearth_desktop", lambda cmd="reload": (poked_hearth.append(cmd) or "ok"))
    monkeypatch.setattr(ad.subprocess, "run", lambda cmd, **_kw: (run_calls.append(list(cmd)) or mock.Mock(returncode=0)))

    # Switch to HomeOS (hearth) in nordic theme -> shows hearth, hides uprize in warm standby (0 systemctl stops!)
    ad._sync_desktop_surface_transition(
        "hearth",
        use_legacy_cairo=False,
        has_hearth_bin=True,
        has_uprize_bin=True,
        color_scheme="nordic",
        warm_standby=True,
    )
    assert "appearance nordic" in poked_hearth
    assert "show hearth" in poked_hearth
    assert "hide" in poked_uprize
    assert run_calls == [], f"Warm standby should not kill services: {run_calls}"

    # Switch back to UprizeOS -> shows uprizeos, hides hearth in warm standby (0 systemctl stops!)
    poked_uprize.clear()
    poked_hearth.clear()
    ad._sync_desktop_surface_transition(
        "uprizeos",
        use_legacy_cairo=False,
        has_hearth_bin=True,
        has_uprize_bin=True,
        color_scheme="nordic",
        warm_standby=True,
    )
    assert "appearance nordic" in poked_uprize
    assert "tier uprizeos" in poked_uprize
    assert "hide" in poked_hearth
    assert run_calls == [], f"Warm standby should not kill services: {run_calls}"


def test_a2ui_daemon_timeout_never_spawns_duplicate_and_renders_rich_html_table(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Timeout on live :9454 daemon returns pending (NOT None), offline fallback never leaks search wrapper, and HTML renders tables + Light Mode."""
    a2 = _load("awnix_a2ui_wave2_test", "awnix-a2ui-host")

    # 1. Socket read timeout on live daemon must return pending dict (not None -> prevents 15.014s duplicate spawn!)
    def _raise_timeout(*_a: Any, **_kw: Any):
        raise TimeoutError("timed out")

    monkeypatch.setattr(a2.urllib.request, "urlopen", _raise_timeout)
    res = a2._daemon_request("POST", "/spawn", {"prompt": "compare 5090 and 4090"}, timeout=1.0)
    assert isinstance(res, dict) and res.get("ok") is True and res.get("pending") is True

    # 2. Offline fallback must never leak internal 'Live local search results' prompt wrapper
    offline_txt, backend = a2.query_local_ai_backend(
        "Live local search results (ground your response in these facts):\n- Foo\n\nRequest: compare 5090 and 4090",
        poster=lambda *_a, **_kw: None,
        home=tmp_path,
        raw_prompt="compare 5090 and 4090",
        kind_hint="table",
    )
    assert backend == "offline-fallback"
    assert "Live local search results" not in offline_txt
    assert "compare 5090 and 4090" in offline_txt
    assert "TABLE" in offline_txt

    # 3. Rich table + verdict extraction + responsive HTML5 renderer (Light & Dark)
    raw = json.dumps({
        "title": "RTX 5090 vs RTX 4090",
        "summary": "RTX 5090 wins raw compute and VRAM; RTX 4090 stays best value.",
        "verdict": "Buy 5090 for 32 GB local AI; keep 4090 for gaming value.",
        "metrics": [{"label": "VRAM", "value": "32 GB vs 24 GB"}],
        "table": {
            "columns": ["Spec", "RTX 5090", "RTX 4090", "Winner"],
            "rows": [
                ["VRAM", "32 GB GDDR7", "24 GB GDDR6X", "RTX 5090"],
                ["TDP", "575 W", "450 W", "RTX 4090"],
            ],
        },
        "sections": [{"heading": "Takeaways", "items": ["5090 has 1.79 TB/s bandwidth"]}],
    })
    tbl, verdict = a2._extract_rich_blocks(f"```json\n{raw}\n```")
    assert tbl is not None and len(tbl["columns"]) == 4 and len(tbl["rows"]) == 2
    assert "32 GB" in verdict

    html = a2._build_a2ui_html({
        "title": "▲ RTX 5090 vs RTX 4090",
        "subtitle": "UprizeOS Dynamic AI Window · TABLE · spark:8124",
        "kind": "table",
        "accent": "#047857",
        "is_light": True,
        "summary": "RTX 5090 wins raw compute and VRAM.",
        "verdict": verdict,
        "table": tbl,
        "metrics": [{"label": "VRAM", "value": "32 GB vs 24 GB"}],
        "sources": [{"title": "TechPowerUp", "url": "https://www.techpowerup.com/gpu", "snippet": "Specs"}],
        "sections": [{"heading": "Takeaways", "items": ["5090 has 1.79 TB/s bandwidth"]}],
        "actions": [{"label": "↻ Refresh", "cmd": "a2ui:refresh"}],
    })
    assert 'data-appearance="light"' in html
    assert "<table" in html and "RTX 5090" in html and "TechPowerUp" in html
    assert "winner-pill" in html


def test_five_theme_appearance_bridge_never_clobbers_to_dark_or_toggle(tmp_path: Path) -> None:
    """Regression: clicking any of the 5 curated palettes must propagate verbatim through both Hearth and UprizeOS hosts."""
    hd = _load("hd_5theme_bridge_test", "awnix-hearth-desktop")
    ud = _load("ud_5theme_bridge_test", "awnix-uprize-desktop")

    # 1. Hearth resolve_hearth_action must pass all 5 palettes verbatim (never collapse to 'toggle'!)
    for mode in ("obsidian", "stone", "nordic", "forest", "contrast"):
        argv = hd.resolve_hearth_action("theme.scheme", {"scheme": mode}, home=tmp_path)
        assert argv is not None and argv[-2:] == ["color-scheme", mode], f"Hearth collapsed {mode} -> {argv}"

    # 2. Hearth load_active_shell_profile(override_scheme=...) must return matching palette & color_scheme
    for mode, expected_bg in (
        ("stone", "#e6ded1"),
        ("nordic", "#232a38"),
        ("forest", "#1c1511"),
        ("contrast", "#000000"),
    ):
        prof = hd.load_active_shell_profile(home=tmp_path, override_stage="hearth", override_scheme=mode)
        assert prof["color_scheme"] == mode
        assert prof["is_light"] is (mode == "stone")
        assert prof["palette"]["bg_void"] == expected_bg

    # 3. UprizeOS _dispatch_appearance_js must preserve all 5 palettes (never collapse non-'light' to 'dark'!)
    linux_dir = Path(__file__).resolve().parent.parent
    uprize_src = (linux_dir / "awnix-uprize-desktop").read_text(encoding="utf-8")
    assert 's = _normalize_theme_mode(scheme)' in uprize_src
    assert 's = "light" if str(scheme or "").strip().lower() == "light" else "dark"' not in uprize_src
    assert ud._normalize_theme_mode("stone") == "stone"
    assert ud._normalize_theme_mode("nordic") == "nordic"
    assert ud._normalize_theme_mode("forest") == "forest"
    assert ud._normalize_theme_mode("contrast") == "contrast"
    assert ud._normalize_theme_mode("obsidian") == "obsidian"

    # 4. Hearth CSS must explicitly theme .tier-quick-chip & .tier-quick-warm on Warm Stone (zero dark-on-dark!)
    hcss = (linux_dir / "hearth-web/hearth.css").read_text(encoding="utf-8")
    assert 'body[data-appearance="stone"] .tier-quick-chip' in hcss
    assert 'body[data-appearance="stone"] .tier-quick-chip.tier-quick-warm' in hcss
    assert 'body[data-appearance="stone"] .hearth-headline' in hcss


