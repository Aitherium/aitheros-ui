"""Regression tests for zero-flap OS switching, Stage Manager visual stacks, and A2UI rich synthesis."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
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


def test_fairies_and_uprizeos_share_spatial_surface_zero_restart_transition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FAIRIES owns the 1M-particle/Earth Spatial OS (?tier=fairies) and shares awnix-uprize-desktop with UprizeOS (?tier=uprizeos); AitherOS runs clean Dev & Platform OS on awnix-hearth-desktop (no 1M particles / Earth)."""
    ad = _load("ad_spatial_transition_test", "aither-desktop")

    active_units = {"awnix-uprize-desktop.service": True, "awnix-hearth-desktop.service": True, "awnix-desktop-canvas.service": False}
    poked_uprize: List[str] = []
    poked_hearth: List[str] = []
    run_calls: List[List[str]] = []

    monkeypatch.setattr(ad.shutil, "which", lambda c: "/usr/bin/systemctl" if c == "systemctl" else None)
    monkeypatch.setattr(ad, "_unit_active", lambda u: bool(active_units.get(u, False)))
    monkeypatch.setattr(ad, "_poke_uprize_desktop", lambda cmd="reload": (poked_uprize.append(cmd) or "ok"))
    monkeypatch.setattr(ad, "_poke_hearth_desktop", lambda cmd="reload": (poked_hearth.append(cmd) or "ok"))
    monkeypatch.setattr(ad.subprocess, "run", lambda cmd, **_kw: (run_calls.append(list(cmd)) or mock.Mock(returncode=0)))

    ad._sync_desktop_surface_transition("fairies", use_legacy_cairo=False, has_hearth_bin=True, has_uprize_bin=True)
    assert poked_uprize == ["appearance obsidian", "tier fairies"]
    assert [c for c in run_calls if "stop" not in c] == []

    poked_uprize.clear()
    run_calls.clear()
    ad._sync_desktop_surface_transition("uprizeos", use_legacy_cairo=False, has_hearth_bin=True, has_uprize_bin=True)
    assert poked_uprize == ["appearance obsidian", "tier uprizeos"]
    assert [c for c in run_calls if "stop" not in c] == []

    poked_uprize.clear()
    poked_hearth.clear()
    ad._sync_desktop_surface_transition("aitheros", use_legacy_cairo=False, has_hearth_bin=True, has_uprize_bin=True)
    assert poked_uprize == []
    assert poked_hearth == ["appearance obsidian", "show aitheros"]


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
    """All 4 OS editions expose exact openaw.org 6-theme presets (aither/nixmas/frost/hearth/obsidian/daylight) + legacy aliases."""
    ad = _load("ad_light_presets_test", "aither-desktop")
    for stage in ("hearth", "aitheros", "uprizeos", "fairies"):
        for mode in ("aither", "nixmas", "frost", "hearth", "obsidian", "daylight"):
            preset = f"{stage}-{mode}"
            assert preset in ad.PRESETS, f"Missing openaw.org preset {preset}"
            assert ad._resolve_preset_for_stage(stage, {"color_scheme": mode}) == preset
        # Legacy aliases map cleanly to exact openaw.org themes
        assert ad._resolve_preset_for_stage(stage, {"color_scheme": "light"}) == f"{stage}-daylight"
        assert ad._resolve_preset_for_stage(stage, {"color_scheme": "stone"}) == f"{stage}-daylight"
        assert ad._resolve_preset_for_stage(stage, {"color_scheme": "nordic"}) == f"{stage}-frost"
        assert ad._resolve_preset_for_stage(stage, {"color_scheme": "forest"}) == f"{stage}-nixmas"
        assert ad._resolve_preset_for_stage(stage, {"color_scheme": "contrast"}) == f"{stage}-aither"
        assert ad.PRESETS[f"{stage}-daylight"].get("is_light") is True
        assert ad.PRESETS[f"{stage}-daylight"].get("bg_deep") == "#f5f2eb"
        assert ad.PRESETS[f"{stage}-daylight"].get("bg_surface") == "#fffdf8"
        assert ad._resolve_preset_for_stage(stage, {"color_scheme": "obsidian"}) != f"{stage}-daylight"
    assert ad._resolve_color_scheme({"color_scheme": "daylight"}) == "daylight"
    assert ad._resolve_color_scheme({"color_scheme": "aither"}) == "aither"
    assert ad._resolve_color_scheme({"color_scheme": "nixmas"}) == "nixmas"
    assert ad._resolve_color_scheme({"color_scheme": "frost"}) == "frost"
    assert ad._resolve_color_scheme({"color_scheme": "hearth"}) == "hearth"
    assert ad._resolve_color_scheme({"color_scheme": "dark"}) == "obsidian"
    assert ad._resolve_color_scheme({"theme": {"is_light": True}}) == "daylight"
    # Zen mode points cleanly to OpenAW
    assert ad.get_progression_stage_status({"ui_shell": "uprizeos", "layout_mode": "zen"})["zen_overlay_url"] == "https://www.openaw.org"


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

    # Switch to HomeOS (hearth) in frost theme -> shows hearth, hides uprize in warm standby (0 systemctl stops!)
    ad._sync_desktop_surface_transition(
        "hearth",
        use_legacy_cairo=False,
        has_hearth_bin=True,
        has_uprize_bin=True,
        color_scheme="frost",
        warm_standby=True,
    )
    assert "appearance frost" in poked_hearth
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
        color_scheme="aither",
        warm_standby=True,
    )
    assert "appearance aither" in poked_uprize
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
    """Regression: clicking any of the 6 openaw.org themes propagates verbatim through Hearth and UprizeOS hosts, and gestures/XR are never force-enabled on OS switch."""
    hd = _load("hd_6theme_bridge_test", "awnix-hearth-desktop")
    ud = _load("ud_6theme_bridge_test", "awnix-uprize-desktop")
    ad = _load("ad_6theme_bridge_test", "aither-desktop")

    # 1. Hearth resolve_hearth_action must pass all 6 openaw.org palettes verbatim (never collapse to 'toggle'!)
    for mode in ("aither", "nixmas", "frost", "hearth", "obsidian", "daylight"):
        argv = hd.resolve_hearth_action("theme.scheme", {"scheme": mode}, home=tmp_path)
        assert argv is not None and argv[-2:] == ["color-scheme", mode], f"Hearth collapsed {mode} -> {argv}"

    # 2. Hearth load_active_shell_profile(override_scheme=...) must return exact openaw.org palettes
    for mode, expected_bg in (
        ("aither", "#07080b"),
        ("nixmas", "#060c0e"),
        ("frost", "#070b13"),
        ("hearth", "#07080b"),
        ("obsidian", "#0d0c0a"),
        ("daylight", "#f5f2eb"),
    ):
        prof = hd.load_active_shell_profile(home=tmp_path, override_stage="hearth", override_scheme=mode)
        assert prof["color_scheme"] == mode
        assert prof["is_light"] is (mode == "daylight")
        assert prof["palette"]["bg_void"] == expected_bg

    # 3. UprizeOS _dispatch_appearance_js must preserve all 6 openaw.org themes + legacy aliases
    linux_dir = Path(__file__).resolve().parent.parent
    uprize_src = (linux_dir / "awnix-uprize-desktop").read_text(encoding="utf-8")
    assert 's = _normalize_theme_mode(scheme)' in uprize_src
    assert 's = "light" if str(scheme or "").strip().lower() == "light" else "dark"' not in uprize_src
    for mode in ("aither", "nixmas", "frost", "hearth", "obsidian", "daylight"):
        assert ud._normalize_theme_mode(mode) == mode
    assert ud._normalize_theme_mode("light") == "daylight"
    assert ud._normalize_theme_mode("stone") == "daylight"
    assert ud._normalize_theme_mode("nordic") == "frost"
    assert ud._normalize_theme_mode("forest") == "nixmas"
    assert ud._normalize_theme_mode("contrast") == "aither"

    # 4. Hearth CSS must explicitly theme Daylight (#F5F2EB / #FFFDF8) + Aither/Nixmas/Frost/Hearth/Obsidian
    hcss = (linux_dir / "hearth-web/hearth.css").read_text(encoding="utf-8")
    assert 'body[data-appearance="daylight"] .tier-quick-chip' in hcss
    assert 'body[data-appearance="daylight"] .tier-quick-chip.tier-quick-warm' in hcss
    assert 'body[data-appearance="aither"] .tier-quick-chip' in hcss
    assert 'body[data-appearance="nixmas"] .tier-quick-chip' in hcss
    assert 'body[data-appearance="frost"] .tier-quick-chip' in hcss

    # 5. aither-desktop must NEVER force-start gestures/XR when switching to UprizeOS
    ad_src = (linux_dir / "aither-desktop").read_text(encoding="utf-8")
    assert "if mods.get(\"gestures\", True) or is_uprize_shell:" not in ad_src
    assert '"awnix-xr.service"' not in ad_src.split("spatial_units = [", 1)[1].split("]", 1)[0]

    # 6. awnix-shell-mode must NOT truncate /api/xr/cam (>180 KiB) at 131072 bytes
    sm_src = (linux_dir / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "resp.read(131072)" not in sm_src
    assert "resp.read(4 * 1024 * 1024)" in sm_src

    # 7. save_config mirrors ui_shell into legacy ~/.config/aither/desktop.json
    legacy_dir = tmp_path / ".config" / "aither"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "desktop.json").write_text('{"ui_shell": "fairies"}\n', encoding="utf-8")
    awnix_cfg = tmp_path / ".config" / "awnix" / "desktop.json"
    old_home, old_cfg = ad.HOME, ad.DESKTOP_CFG
    try:
        ad.HOME = tmp_path
        ad.DESKTOP_CFG = awnix_cfg
        ad.save_config({"ui_shell": "uprizeos", "color_scheme": "aither"}, awnix_cfg)
    finally:
        ad.HOME = old_home
        ad.DESKTOP_CFG = old_cfg
    synced = json.loads((legacy_dir / "desktop.json").read_text(encoding="utf-8"))
    assert synced["ui_shell"] == "uprizeos"
    assert synced["color_scheme"] == "aither"




def test_m3_no_teal_cyan_electric_blue_homeos_openaw_and_no_workos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """M3 gate: zero teal/cyan tokens, Electric Blue #38bdf8/#0284c7 + Graphite/Platinum parity, 6px scrollbars, real HomeOS OpenAW views, zero WorkOS UI copy, and zero fairies.space external popups."""
    linux_dir = Path(__file__).resolve().parent.parent
    target_files = [
        "aither-desktop",
        "awnix-hearth-desktop",
        "awnix-uprize-desktop",
        "awnix-shell-mode",
        "hearth-web/hearth.css",
        "hearth-web/hearth.js",
        "hearth-web/hpc.css",
        "hearth-web/hpc.html",
        "hearth-web/hpc.js",
        "hearth-web/index.html",
    ]
    banned_re = re.compile(
        r"(#5ec9cc|#4fd8dc|#0b7a83|#a8faff|#00e5ff|#7adde0|#22d3ee|#2dd4bf"
        r"|rgba\(\s*79,\s*216,\s*220|rgba\(\s*94,\s*201,\s*204|rgba\(\s*11,\s*122,\s*131"
        r"|\bcyan\b|\bteal\b)",
        re.IGNORECASE,
    )
    for rel in target_files:
        txt = (linux_dir / rel).read_text(encoding="utf-8")
        m = banned_re.search(txt)
        assert m is None, f"Banned teal/cyan token {m.group(0)!r} found in {rel}"

    # Electric Blue + Obsidian + Graphite + Platinum + 6px thin scrollbars
    hcss = (linux_dir / "hearth-web/hearth.css").read_text(encoding="utf-8")
    assert "#38BDF8" in hcss and "#0284C7" in hcss and "#13151A" in hcss and "#E4E8F0" in hcss
    assert "width: 6px;" in hcss and "height: 6px;" in hcss and "scrollbar-width: thin;" in hcss
    hpc_css = (linux_dir / "hearth-web/hpc.css").read_text(encoding="utf-8")
    assert "#38bdf8" in hpc_css and "width: 6px;" in hpc_css

    ad = _load("ad_m3_electric_blue_test", "aither-desktop")
    assert ad.PRESETS["aitheros-aither"]["accent"].lower() == "#38bdf8"
    assert ad.PRESETS["aitheros-graphite"]["bg_deep"].lower() == "#13151a"
    assert ad.PRESETS["aitheros-platinum"]["accent"].lower() == "#e4e8f0"
    assert ad.BOOT_PROFILES["occupysaas-suite"]["label"] == "OccupySaaS Business Suite"

    hd = _load("hd_m3_electric_blue_test", "awnix-hearth-desktop")
    prof_a = hd.load_active_shell_profile(home=tmp_path, override_stage="hearth", override_scheme="aither")
    assert prof_a["palette"]["primary"].lower() == "#38bdf8"
    assert prof_a["palette"]["bg_void"].lower() == "#07080b"

    # Zero visible WorkOS UI copy
    idx_html = (linux_dir / "hearth-web/index.html").read_text(encoding="utf-8")
    hpc_html = (linux_dir / "hearth-web/hpc.html").read_text(encoding="utf-8")
    hjs = (linux_dir / "hearth-web/hearth.js").read_text(encoding="utf-8")
    for text_blob, name in ((idx_html, "index.html"), (hpc_html, "hpc.html"), (hjs, "hearth.js")):
        assert "Inspect WorkOS" not in text_blob, f"Visible WorkOS copy in {name}"
        assert "WORKOS LIVE" not in text_blob, f"Visible WORKOS LIVE copy in {name}"
        assert "WorkOS Control Plane" not in text_blob, f"Visible WorkOS copy in {name}"
        assert "WorkOS parity" not in text_blob and "WorkOS enrollment" not in text_blob, f"Visible WorkOS copy in {name}"
        assert "Enterprise WorkOS" not in text_blob, f"Visible WorkOS copy in {name}"

    # Zero hardcoded family demo chips & zero external bounce popups
    for placeholder in ("data-family-demo", "Dinner Planner", "Homework Helper", "Family Budget"):
        assert placeholder not in idx_html, f"Hardcoded family demo placeholder {placeholder!r} in index.html"
    assert "data-family-demo" not in hjs
    assert "Open fairies.space" not in hjs
    assert "aitherium.com/os" not in hjs
    assert "https://fairies.space/" not in str(hd.resolve_hearth_action("app.open", {"app": "fairies-web"}, home=tmp_path))

    # Real HomeOS OpenAW personal capabilities wired in index.html, hearth.js, and awnix-hearth-desktop
    for starter in ("family-hearth", "personal-mail", "notes-calendar", "files-homestead", "media-sound"):
        assert f'data-homeos-view="{starter}"' in idx_html
    for view in ("ask", "chat", "feed", "spaces", "messages", "notes"):
        assert f'data-homeos-tab="{view}"' in idx_html
    assert "/api/openaw/ask" in hjs and "/api/openaw/chat" in hjs and "/api/openaw/notes" in hjs
    # Floating OS WM + single-row non-wrapping dock + zero muddy brown HomeOS windows
    assert "rgba(17, 13, 10" not in hcss and "#140f0b" not in hcss.lower()
    assert "flex-wrap: nowrap !important;" in hcss
    assert "@container in-os-win (max-width: 820px)" in hcss

    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    code_ask, res_ask = hd._hearth_openaw_ask({"query": "aither"}, home=tmp_path, spaces_dir=tmp_path / "sp", state_path=tmp_path / "seed.json")
    assert code_ask == 200 and res_ask["ok"] is True
    code_chat, res_chat = hd._hearth_openaw_chat({"message": "hello"}, home=tmp_path)
    assert code_chat == 200 and res_chat["ok"] is True
    code_feed, res_feed = hd._hearth_openaw_feed(home=tmp_path, state_path=tmp_path / "seed.json")
    assert code_feed == 200 and res_feed["ok"] is True
    code_sp, res_sp = hd._hearth_openaw_spaces(spaces_dir=tmp_path / "sp", state_path=tmp_path / "seed.json")
    assert code_sp == 200 and res_sp["ok"] is True
    code_np, res_np = hd._hearth_openaw_notes("POST", {"title": "Groceries", "content": "Apples"}, home=tmp_path)
    assert code_np == 200 and res_np["ok"] is True
    code_ng, res_ng = hd._hearth_openaw_notes("GET", None, home=tmp_path)
    assert code_ng == 200 and any(n["title"] == "Groceries" for n in res_ng["notes"])
    code_mp, res_mp = hd._hearth_openaw_messages("POST", {"text": "Home check-in"}, home=tmp_path)
    assert code_mp == 200 and len(res_mp["messages"]) == 1

    # Preserve XR hands-on & gestures check
    sm_src = (linux_dir / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "✋ Hands ON" in sm_src and "✋ Hands" in sm_src


def test_m3_desktop_anywhere_openaw_deployed_apps_and_3part_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify desktop-anywhere OpenAW deployed app sync (~/.config/awnix/deployed-apps.json) & 3-part Catalog taxonomy (Projects, Completed Apps, Completed Solutions)."""
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    hd = _load("hd_m3_catalog_test", "awnix-hearth-desktop")
    ud = _load("ud_m3_catalog_test", "awnix-uprize-desktop")
    linux_dir = Path(__file__).resolve().parent.parent

    # 1. Hearth POST / GET deployed OpenAW app + invalid URL rejection
    c_bad, _ = hd._hearth_openaw_deployed_apps("POST", {"name": "Bad", "url": "javascript:alert(1)"}, home=tmp_path)
    assert c_bad == 400
    c_cidr_bypass, _ = hd._hearth_openaw_deployed_apps("POST", {"name": "Spoof", "url": "http://100.64.attacker.com/app"}, home=tmp_path)
    assert c_cidr_bypass == 400
    c_cgnat, _ = hd._hearth_openaw_deployed_apps("POST", {"name": "MeshApp", "url": "http://100.64.0.3:3000/app"}, home=tmp_path)
    assert c_cgnat == 200
    c_ok, r_ok = hd._hearth_openaw_deployed_apps("POST", {"name": "My Budget Tracker", "url": "https://budget.openaw.org/"}, home=tmp_path)
    assert c_ok == 200 and r_ok["ok"] is True and r_ok["app"]["slug"] == "my-budget-tracker"
    assert (tmp_path / ".config/awnix/deployed-apps.json").is_file()

    c_get, r_get = hd._hearth_openaw_deployed_apps("GET", None, home=tmp_path)
    assert c_get == 200 and any(a["url"] == "https://budget.openaw.org/" for a in r_get["apps"])

    # 2. 3-Part Catalog Taxonomy in Hearth & UprizeOS
    c_cat, r_cat = hd._hearth_apps_catalog(home=tmp_path)
    assert c_cat == 200 and r_cat["ok"] is True
    tax = r_cat["taxonomy"]
    assert set(tax.keys()) == {"projects", "completed_apps", "completed_solutions"}
    assert any(p["name"] == "My Budget Tracker" for p in tax["projects"])
    assert any(a["id"] == "salescompel" for a in tax["completed_apps"])
    assert any(s["id"] == "occupysaas-suite" for s in tax["completed_solutions"])

    c_ucat, r_ucat = ud.platform_route("GET", "/api/apps/catalog", {}, {})
    assert c_ucat == 200 and set(r_ucat["taxonomy"].keys()) == {"projects", "completed_apps", "completed_solutions"}

    # 3. Safe desktop launch argv for openaw-deployed in both Hearth and UprizeOS
    argv_h = hd.resolve_hearth_action("app.open", {"app": "openaw-deployed", "url": "https://budget.openaw.org/", "slug": "my-budget-tracker"}, home=tmp_path)
    assert argv_h is not None and argv_h[1:] == ["https://budget.openaw.org/", "my-budget-tracker"]
    argv_u = ud.resolve_bridge_action("app.open", {"app": "openaw-deployed", "url": "https://budget.openaw.org/", "slug": "my-budget-tracker"}, home=tmp_path)
    assert argv_u is not None and argv_u[1:] == ["https://budget.openaw.org/", "my-budget-tracker"]
    assert hd.resolve_hearth_action("app.open", {"app": "openaw-deployed", "url": "file:///etc/passwd"}, home=tmp_path) is None

    # 4. UI exposes Catalog tab cleanly without clutter
    idx_html = (linux_dir / "hearth-web/index.html").read_text(encoding="utf-8")
    hjs = (linux_dir / "hearth-web/hearth.js").read_text(encoding="utf-8")
    assert 'data-ext-tab="catalog"' in idx_html
    assert "/api/apps/catalog" in hjs and "/api/openaw/deployed-apps" in hjs


def test_screenshot7_headless_awdesk_and_no_auto_gestures_xr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Screenshot #7 regression: Electron awdesk stays strictly headless (:47931 bridge only) on native awnix Linux even with fairy_pin=True & explicit swarm/both avatar-dock.json; gestures/XR default off; zero cyan/teal in fairy-voice/electron tokens."""
    import re as _re
    from unittest import mock

    ad = _load("ad_screenshot7_test", "aither-desktop")
    linux_dir = Path(__file__).resolve().parent.parent
    repo_root = linux_dir.parent.parent

    # 1. fairy_pin=True + avatar-dock.json explicit swarm / both keeps persistent floating fairy orb
    # enabled (AWDESK_DISABLE_ORB=0, orb.json visible=True) while silencing duplicate Desk cards/avatars
    # (AWDESK_DISABLE_AVATAR=1, AWDESK_DISABLE_CARD_TOASTS=1, card.mode="off", avatarHidden=True);
    # displayMode="off" puts Desk into fully headless mode (AWDESK_DISABLE_ORB=1, visible=False).
    for mode in ("swarm", "both", "off"):
        home = tmp_path / f"home_{mode}"
        (home / ".config" / "awnix").mkdir(parents=True)
        (home / ".config" / "Desk").mkdir(parents=True)
        (home / ".aither").mkdir(parents=True)
        (home / ".config" / "awnix" / "desktop.json").write_text(
            json.dumps({"ui_shell": "uprizeos", "modules": {"fairy_pin": True, "gestures": False}}),
            encoding="utf-8",
        )
        (home / ".config" / "Desk" / "avatar-dock.json").write_text(
            json.dumps({"displayMode": mode, "displaySwarm": 6, "explicit": True}),
            encoding="utf-8",
        )
        (home / ".config" / "Desk" / "orb.json").write_text(
            json.dumps({"visible": True, "swarm": True, "cluster": True, "card": {"mode": "open"}}),
            encoding="utf-8",
        )
        (home / ".aither" / "desk-companion.json").write_text(
            json.dumps({"avatarHidden": False, "companion": "both"}),
            encoding="utf-8",
        )

        ch = ad.converge_desk_headless_config(home=home)
        assert ch["orb_json"] is True and ch["companion_json"] is True
        orb_cfg = json.loads((home / ".config" / "Desk" / "orb.json").read_text(encoding="utf-8"))
        comp_cfg = json.loads((home / ".aither" / "desk-companion.json").read_text(encoding="utf-8"))
        expect_visible = mode in ("swarm", "both")
        # Legacy "swarm" migrates to singular "fairy" with zero cluster ring (swarm=False, cluster=False)
        assert orb_cfg["visible"] is expect_visible and orb_cfg["swarm"] is False and orb_cfg["cluster"] is False
        assert orb_cfg["card"]["mode"] == "off"
        assert comp_cfg["avatarHidden"] is True and comp_cfg["companion"] == "fairy"
        if mode == "swarm":
            dock_after = json.loads((home / ".config" / "Desk" / "avatar-dock.json").read_text(encoding="utf-8"))
            assert dock_after["displayMode"] == "fairy" and dock_after["singleFairyMigrated"] is True

        env = ad._awdesk_env(home=home, base_env={"HOME": str(home)})
        assert env["AWDESK_DISABLE_ORB"] == ("0" if expect_visible else "1")
        assert env["AWDESK_DISABLE_AVATAR"] == "1"
        assert env["AWDESK_DISABLE_CARD_TOASTS"] == "1"

    # 2. Native laptop touchpad gestures (awnix-gestures.service: 3F down minimize,
    # workspace swipes) default True, while webcam hand-tracking XR (awnix-xr*) stays
    # strictly opt-in False and stopped unless explicitly enabled.
    assert ad.DEFAULT_CONFIG["modules"]["gestures"] is True

    cfg_dir = tmp_path / "cfg_xr" / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    monkeypatch.setattr(ad, "CFG_DIR", cfg_dir)
    monkeypatch.setattr(ad, "WAYBAR_DIR", tmp_path / "cfg_xr" / ".config" / "waybar")
    monkeypatch.setattr(ad, "THEME_DIR", cfg_dir / "theme")
    monkeypatch.setattr(ad, "is_unified_shell_enabled", lambda *_a, **_kw: False)
    monkeypatch.setattr(ad, "focused_monitor_name", lambda _env=None: "eDP-1")
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda *_a, **_kw: [])
    monkeypatch.setattr(ad, "_ensure_spawn", lambda *_a, **_kw: None)
    monkeypatch.setattr(ad, "_proc_running", lambda *_a, **_kw: None)
    monkeypatch.setattr(ad, "_enforce_fairy_pins", lambda: 0)
    monkeypatch.setattr(ad, "_close_embed_taskbar_windows", lambda env=None: None)
    monkeypatch.setattr(ad.shutil, "which", lambda c: f"/usr/bin/{c}" if c in ("systemctl", "hyprctl", "pkill") else None)

    run_calls = []
    active_units = {
        "awnix-gestures.service": False,
        "awnix-xr.service": True,
        "awnix-xr-overlay.service": True,
        "awnix-uprize-desktop.service": True,
        "awnix-waybar-top.service": True,
        "awnix-stage.service": True,
    }

    def fake_run(cmd, **_kw):
        cmd_l = list(cmd)
        run_calls.append(cmd_l)
        if len(cmd_l) >= 4 and cmd_l[:3] == ["systemctl", "--user", "is-active"]:
            return mock.Mock(returncode=0, stdout="\n".join("active" if active_units.get(u, False) else "inactive" for u in cmd_l[3:]) + "\n")
        return mock.Mock(returncode=0, stdout="")

    monkeypatch.setattr(ad.subprocess, "run", fake_run)
    # Default gestures=True starts touchpad gestures while stopping webcam XR services
    cfg_up_def = {
        "schema": 3,
        "ui_shell": "uprizeos",
        "layout_mode": "command",
        "top_bar_mode": "single",
        "modules": {"canvas": True, "mmo_hotbar": True, "left_rail": False, "right_rail": False, "bottom_dock": False, "gestures": True, "port9001": False, "fairy_pin": True},
        "theme": {"preset": "uprizeos", **ad.PRESETS["uprizeos"]},
    }
    st_def = ad.reconcile_modules(cfg_up_def, cfg_dir=cfg_dir, skip_waybar_sync=True, skip_monitor_reserved=True)
    assert st_def["gestures"] is True and st_def["xr"] is False
    stop_calls_def = [c for c in run_calls if c[:3] == ["systemctl", "--user", "stop"]]
    start_calls_def = [c for c in run_calls if c[:3] == ["systemctl", "--user", "start"]]
    stopped_def = set(stop_calls_def[0][4:]) if stop_calls_def else set()
    started_def = set(start_calls_def[0][4:]) if start_calls_def else set()
    assert {"awnix-xr.service", "awnix-xr-overlay.service"}.issubset(stopped_def)
    assert "awnix-gestures.service" in started_def
    assert not ({"awnix-xr.service", "awnix-xr-overlay.service"} & started_def)

    # Explicit gestures=False still stops awnix-gestures.service cleanly
    run_calls.clear()
    active_units["awnix-gestures.service"] = True
    cfg_up = {
        "schema": 3,
        "ui_shell": "uprizeos",
        "layout_mode": "command",
        "top_bar_mode": "single",
        "modules": {"canvas": True, "mmo_hotbar": True, "left_rail": False, "right_rail": False, "bottom_dock": False, "gestures": False, "port9001": False, "fairy_pin": True},
        "theme": {"preset": "uprizeos", **ad.PRESETS["uprizeos"]},
    }
    st = ad.reconcile_modules(cfg_up, cfg_dir=cfg_dir, skip_waybar_sync=True, skip_monitor_reserved=True)
    assert st["gestures"] is False and st["xr"] is False
    stop_calls = [c for c in run_calls if c[:3] == ["systemctl", "--user", "stop"]]
    start_calls = [c for c in run_calls if c[:3] == ["systemctl", "--user", "start"]]
    stopped = set(stop_calls[0][4:]) if stop_calls else set()
    started = set(start_calls[0][4:]) if start_calls else set()
    assert {"awnix-gestures.service", "awnix-xr.service", "awnix-xr-overlay.service"}.issubset(stopped)
    assert not ({"awnix-gestures.service", "awnix-xr.service", "awnix-xr-overlay.service"} & started)

    # 2b. One-time migration heals poisoned gestures=False (including PR #172's gestures_default_migrated)
    # back to True, while respecting explicit gestures_user_disabled=True opt-outs.
    poisoned_cfg_p = tmp_path / "poisoned_desktop.json"
    poisoned_cfg_p.write_text(
        json.dumps({"schema": 3, "ui_shell": "hearth", "gestures_default_migrated": True, "modules": {"gestures": False}}),
        encoding="utf-8",
    )
    healed = ad.load_config(poisoned_cfg_p, aitherd_agent_active=False)
    assert healed["modules"]["gestures"] is True
    assert healed["touchpad_gestures_restored_v2"] is True
    persisted = json.loads(poisoned_cfg_p.read_text(encoding="utf-8"))
    assert persisted["modules"]["gestures"] is True and persisted["touchpad_gestures_restored_v2"] is True

    opted_out_cfg_p = tmp_path / "opted_out_desktop.json"
    opted_out_cfg_p.write_text(
        json.dumps({"schema": 3, "ui_shell": "hearth", "gestures_user_disabled": True, "modules": {"gestures": False}}),
        encoding="utf-8",
    )
    kept_off = ad.load_config(opted_out_cfg_p, aitherd_agent_active=False)
    assert kept_off["modules"]["gestures"] is False
    assert kept_off["gestures_user_disabled"] is True

    # Native touchpad gestures stay in default_services; webcam XR stays opt-in only & decoupled
    assert "awnix-gestures.service" in ad.PROGRESSION_STAGES["uprizeos"]["default_services"]
    for svc in ("awnix-xr.service", "awnix-xr-overlay.service"):
        assert svc not in ad.PROGRESSION_STAGES["uprizeos"]["default_services"]
    xr_unit_txt = (repo_root / "desktop/linux/awnix-xr.service").read_text(encoding="utf-8")
    assert "awnix-gestures.service" not in xr_unit_txt

    # 2c. Regression guard: layout/stage POST /config payloads carrying stale modules.gestures=False
    # MUST NEVER disable native touchpad gestures or stamp gestures_user_disabled=True!
    import threading as _th
    import urllib.request as _ur

    guard_home = tmp_path / "guard_home"
    guard_cfg_p = guard_home / ".config" / "awnix" / "desktop.json"
    guard_cfg_p.parent.mkdir(parents=True)
    guard_cfg_p.write_text(
        json.dumps({"schema": 3, "ui_shell": "aitheros", "layout_mode": "command", "modules": {"gestures": True, "canvas": True}}),
        encoding="utf-8",
    )
    ctx_g = ad.create_daemon_server(
        port=0,
        cfg_path=guard_cfg_p,
        apply_executor=lambda cfg, flags, gen: dict(cfg.get("modules") or {}),
        start_watcher=False,
        initial_apply=False,
        coalesce_s=0.01,
    )
    srv_g = ctx_g["server"]
    t_g = _th.Thread(target=srv_g.serve_forever, daemon=True)
    t_g.start()
    try:
        base_g = f"http://127.0.0.1:{ctx_g['port']}"
        for bad_payload in (
            {"layout_mode": "zen", "modules": {"gestures": False, "canvas": False}},
            {"ui_shell": "fairies", "layout_mode": "command", "modules": {"gestures": False, "canvas": True}},
        ):
            req = _ur.Request(
                f"{base_g}/config",
                data=json.dumps(bad_payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with _ur.urlopen(req, timeout=3) as r:
                assert r.status == 200
            persisted_g = json.loads(guard_cfg_p.read_text(encoding="utf-8"))
            assert persisted_g["modules"]["gestures"] is True, f"Bulk switch payload poisoned gestures: {bad_payload}"
            assert not persisted_g.get("gestures_user_disabled"), f"Bulk switch payload forged gestures_user_disabled: {bad_payload}"

        # Explicit single-module disable (no layout_mode / ui_shell) still honors deliberate user opt-out
        req_off = _ur.Request(
            f"{base_g}/config",
            data=json.dumps({"modules": {"gestures": False}, "explicit_gestures_toggle": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with _ur.urlopen(req_off, timeout=3) as r:
            assert r.status == 200
        persisted_off = json.loads(guard_cfg_p.read_text(encoding="utf-8"))
        assert persisted_off["modules"]["gestures"] is False
        assert persisted_off["gestures_user_disabled"] is True
    finally:
        srv_g.shutdown()
        srv_g.server_close()

    # 2d. Hardened awnix-gestures.service (never permanent start-limit-hit, >=60s Wayland wait)
    # and suspend/resume touchpad re-enumeration watchdog inside awnix-gestures.
    gest_unit_txt = (repo_root / "desktop/linux/awnix-gestures.service").read_text(encoding="utf-8")
    assert "StartLimitIntervalSec=0" in gest_unit_txt
    assert "seq 1 300" in gest_unit_txt
    assert "Restart=always" in gest_unit_txt
    gest_bin_txt = (repo_root / "desktop/linux/awnix-gestures").read_text(encoding="utf-8")
    assert "_touchpad_device_watchdog" in gest_bin_txt
    assert "following touchpad re-enum" in gest_bin_txt

    # 3. Zero banned teal/cyan tokens in awnix-fairy-voice and Electron desk theme/orb files
    banned_re = _re.compile(r"(#5ec9cc|#4fd8dc|#0b7a83|#a8faff|#00e5ff|#7adde0|#22d3ee|#2dd4bf)", _re.IGNORECASE)
    for rel in (
        "desktop/linux/awnix-fairy-voice",
        "apps/desk/electron/aither-tokens.css",
        "apps/desk/electron/aither-themes.json",
        "apps/desk/electron/aither-beadspace.html",
        "apps/desk/electron/orb.html",
    ):
        txt = (repo_root / rel).read_text(encoding="utf-8")
        assert not banned_re.search(txt), f"Banned cyan/teal hex in {rel}"
    fv = (repo_root / "desktop/linux/awnix-fairy-voice").read_text(encoding="utf-8")
    assert "0.0, 0.90, 1.0" not in fv and "0.0, 0.92, 1.0" not in fv and "0.0, 0.86, 1.0" not in fv


def test_four_tier_split_fairies_owns_spatial_os_not_aitheros() -> None:
    """Verify 4-tier architectural split: HomeOS (warm Hearth flame), AitherOS (Dev & Platform, NO 1M particles/Earth), UprizeOS (Business Hydra, NO particles/Earth), FAIRIES (THE Spatial OS: 1M WebGL2 particles + Planet Earth + Spatial Rings + GPU Cluster OS)."""
    linux_dir = Path(__file__).resolve().parent.parent
    repo_root = linux_dir.parent.parent
    ad = _load("ad_four_tier_split_test", "aither-desktop")

    aith_desc = (ad.PROGRESSION_STAGES["aitheros"]["tagline"] + " " + ad.PROGRESSION_STAGES["aitheros"]["description"]).lower()
    assert "1m" not in aith_desc and "planet earth" not in aith_desc and "spatial ui" not in aith_desc

    up_desc = (ad.PROGRESSION_STAGES["uprizeos"]["tagline"] + " " + ad.PROGRESSION_STAGES["uprizeos"]["description"]).lower()
    assert "10-headed" in up_desc and "autonomous ops" in up_desc

    fa = ad.PROGRESSION_STAGES["fairies"]
    fa_desc = (fa["tagline"] + " " + fa["description"]).lower()
    assert "spatial os" in fa_desc and "1m" in fa_desc and "planet earth" in fa_desc and "spatial rings" in fa_desc and "a30.sh" in fa_desc
    assert {"spatial_3d", "webgl2_particles", "planet_earth", "spatial_rings"}.issubset(set(fa["capabilities"]))

    up_src = (linux_dir / "awnix-uprize-desktop").read_text(encoding="utf-8")
    assert '"fairies"' in up_src
    sm_src = (linux_dir / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "Living 1M Particles" not in sm_src
    assert "THE Spatial OS" in sm_src
    hjs = (linux_dir / "hearth-web" / "hearth.js").read_text(encoding="utf-8")
    assert "Spatial UI + Living 1M Particles" not in hjs
    assert "THE Spatial OS" in hjs
    idx = (linux_dir / "hearth-web" / "index.html").read_text(encoding="utf-8")
    assert "Living 1M Particles" not in idx.split('data-stage="fairies"')[0].split('data-stage="aitheros"')[1]

    tp = json.loads((repo_root / "packages" / "shell-contract" / "tier-profiles.json").read_text(encoding="utf-8"))
    assert "1m living particles" not in tp["tiers"]["aitheros"]["description"].lower()
    assert "planet earth" not in tp["tiers"]["aitheros"]["description"].lower()
    assert "planet earth" in tp["tiers"]["fairies"]["description"].lower()
    assert "1m webgl2 particles" in tp["tiers"]["fairies"]["description"].lower()

    # FAIRIES activity ring verbs use cluster verbs (Fabric | Swarms | Models / awzeal | Mesh / PXE | OSINT / Earth), NEVER Shop | Watch | Sci-Fi & Anime
    arm = _load("arm_fairies_verbs_test", "awnix_activity_rings.py")
    assert arm.FAIRIES_CLUSTER_VERBS and [v["id"] for v in arm.FAIRIES_CLUSTER_VERBS] == ["fabric", "swarms", "models", "mesh", "osint_earth"]
    fa_verbs = arm.load_activity_tree(os_tier="fairies", customer_tenant=False, include_tasks=False)
    assert [v["id"] for v in fa_verbs] == ["fabric", "swarms", "models", "mesh", "osint_earth"]
    assert "Sci-Fi & Anime" not in json.dumps(fa_verbs)
    aith_verbs = arm.load_activity_tree(os_tier="aitheros", customer_tenant=False, include_tasks=False)
    assert len(aith_verbs) == 11 and aith_verbs[0]["id"] == "shop"
    import tempfile as _tf
    with _tf.TemporaryDirectory(prefix="awnix-nav-fa-") as _td:
        _fh = Path(_td)
        (_fh / ".config" / "awnix").mkdir(parents=True)
        (_fh / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"ui_shell": "fairies"}), encoding="utf-8")
        nav_fa = arm.ActivityRingNavigator(home=_fh)
        assert [v["id"] for v in nav_fa.verbs] == ["fabric", "swarms", "models", "mesh", "osint_earth"]


def test_hearth_web_desktop_to_web_embed_and_openaw_bridge() -> None:
    """Verify hearth-web supports /hearth/ relative paths, ?shell=hearth|aitheros&embed=1 init, responsive ~700px embed CSS, and OpenAW parent postMessage + CORS bridge."""
    linux_dir = Path(__file__).resolve().parent.parent
    hw_dir = linux_dir / "hearth-web"
    idx = (hw_dir / "index.html").read_text(encoding="utf-8")
    hpc = (hw_dir / "hpc.html").read_text(encoding="utf-8")
    hjs = (hw_dir / "hearth.js").read_text(encoding="utf-8")
    hcss = (hw_dir / "hearth.css").read_text(encoding="utf-8")

    # 1. Relative bundle paths (never root-relative /hearth.css or /hearth.js that break under /hearth/)
    assert 'href="./hearth.css"' in idx and 'href="/hearth.css"' not in idx
    assert 'src="./hearth.js"' in idx and 'src="/hearth.js"' not in idx
    assert 'href="./hpc"' in idx
    assert 'href="./hpc.css"' in hpc and 'src="./hpc.js"' in hpc

    # 2. URL query init (?shell=hearth|aitheros&embed=1) + parent postMessage + OpenAW CORS fallback
    assert "URLSearchParams(window.location.search" in hjs
    assert 'classList.add("is-embedded")' in hjs
    assert 'openaw:ai_generate' in hjs
    assert 'openaw:ai_result' in hjs
    assert 'openaw:tier' in hjs
    assert 'uprize:tier_changed' in hjs
    assert "https://www.openaw.org" in hjs and "api/search" in hjs and "api/ask" in hjs

    # 3. Origin validation, grounded Space items, and non-leaking theme mode in show()
    assert "openaw\\.org|aitherium\\.com" in hjs
    assert "if (!trustedOrigin) return;" in hjs
    assert "items," in hjs and "results: aiRes.results || []" in hjs
    assert 't !== "hearth" && state.themeMode === "hearth"' in hjs

    # 4. Embedded CSS prevents ~700px prompt clipping or horizontal overflow
    assert "body.is-embedded .prompt-pill" in hcss
    assert "body.is-embedded .aitheros-operator-hud" in hcss

    # 5. AitherOS Dev & Platform cockpit + OpenCopilot (zero consumer verbs, zero awcopilot/Companion Fairies clutter)
    assert 'id="aitheros-activity-bar"' not in idx
    assert "awcopilot &amp; Companion Fairies" not in idx
    assert "Persona &amp; Companion Fairies" not in idx
    assert "Personal Spaces" not in idx
    for dev_app in ("opencopilot", "terminal", "mcp-portal", "router", "microsec", "build-app", "repos", "aitherbench", "dev-docs"):
        assert f'data-op-app="{dev_app}"' in idx
    # Zero top marketing taglines in HomeOS or AitherOS (Law #0 OS cleanliness)
    assert 'id="hearth-headline" class="hearth-headline" hidden' in idx
    assert "Your home canvas. Calm, private, and ready to help." not in hjs
    assert "AitherOS · Dev & Platform OS." not in hjs
    assert "100% on this PC · Plain English · Zero jargon" not in hjs
    assert "OpenCopilot · AitherOS Platform (318 Services) · awdk · awsh · awnix" not in hjs
    assert "Aitherium Cloud" in hjs and "OpenAW Cloud" not in hjs
    assert "body.is-embedded .stage-toggle" in hcss and "body.is-embedded .copilot-edge-handle" in hcss

    # 6. Unified In-OS Window Manager (HomeOS + AitherOS real work inside OS; never ejecting cards to OpenAW tabs)
    assert 'id="in-os-wm"' in idx and 'id="in-os-dock"' in idx
    assert "data-hearth-window" in hjs and "data-win-back" in hjs and "data-win-min" in hjs and "data-win-close" in hjs and "data-win-restore" in hjs
    op_block = hjs.split('const opApp = e.target.closest("[data-op-app]")')[1][:420]
    assert "openDevAppInOs(" in op_block and "openaw:open_workspace_tab" not in op_block
    assert "openaw:workspace_fetch" in hjs and "openaw:workspace_fetch_result" in hjs
    for ep in ("/api/projects", "/api/store/apps", "/api/my/fleet", "/api/agent-portal/templates"):
        assert ep in hjs
    for hv in ("family-hearth", "personal-mail", "notes-calendar", "files-homestead", "media-sound"):
        assert f'data-homeos-view="{hv}"' in idx
        assert f'"{hv}"' in hjs

    # 7. Life Verbs & Keyword Intent Engine owned exclusively by HomeOS (shell=hearth), NEVER AitherOS
    assert 'id="home-verbs-bar"' in idx and 'data-tier-scope="hearth-only"' in idx
    for lv in ("home", "shop", "create", "research", "news", "watch", "listen", "read", "fix", "locate", "social", "finance"):
        assert f'data-home-verb="{lv}"' in idx
    assert 'body[data-shell="hearth"] .home-verbs-bar[data-tier-scope="hearth-only"]' in hcss
    assert "scrollbar-width: none" in hcss and ".home-verbs-bar::-webkit-scrollbar" in hcss
    assert "detectHomeVerbFromText" in hjs and "activateHomeVerb" in hjs
    assert 'id="in-os-topbar"' in idx and 'id="hearth-modal-host"' in idx
    assert 'data-spawn-child' in hjs and 'data-hearth-modal="true"' in hjs and "openHearthModal" in hjs
    assert 'data-adaptive-bar="true"' in idx and 'id="adaptive-bar-popover"' in idx and 'id="adaptive-off-chip"' in idx
    assert "aither_adaptive_bar_v1" in hjs and 'data-adaptive-item="' in hjs and 'data-adaptive-toggle="true"' in hjs


def test_aitheros_tier2_floating_windows_bridge_and_6layer_mcp_parity() -> None:
    """Verify Tier 2 AitherOS floating OS windows wire all 7 awnix platform bridge endpoints, 6-layer 2,568-tool routed MCP (top 5-8 cap, envelopes, 3-step LoRA trace, Decision Cards, decoy_tools hygiene), aw* bricks, silicon health, and preserve #in-os-wm geometry."""
    linux_dir = Path(__file__).resolve().parent.parent
    hw_dir = linux_dir / "hearth-web"
    hcss = (hw_dir / "hearth.css").read_text(encoding="utf-8")
    hjs = (hw_dir / "hearth.js").read_text(encoding="utf-8")

    # 1. Floating WM invariants preserved (#in-os-wm fixed z-index:24 + syncInOsWmBounds --wm-bottom + <820px split)
    wm_block = hcss.split(".in-os-wm {", 1)[1].split("}", 1)[0]
    assert "position: fixed;" in wm_block and "z-index: 24;" in wm_block
    assert "syncInOsWmBounds" in hjs and "--wm-bottom" in hjs
    assert "@container in-os-win (max-width: 820px)" in hcss

    # 2. All 7 exact platform bridge endpoints wired cleanly with static web preview guard
    for ep in (
        "/api/apps/catalog",
        "/api/apps/launch",
        "/api/platform/summary",
        "/api/mcp/tools",
        "/api/mcp/call",
        "/api/packs-skills",
        "/api/packs-skills/action",
    ):
        assert ep in hjs, f"Missing platform bridge endpoint {ep} in hearth.js"
    assert "fetchAppsCatalog" in hjs and "launchNativeApp" in hjs and "fetchPlatformSummary" in hjs
    assert "searchMcpTools" in hjs and "invokeMcpTool" in hjs and "fetchPacksSkills" in hjs and "runPacksSkillsAction" in hjs

    # 3. 6 Tier 2 AitherOS engineering pillar native launchers & live controls
    for marker in (
        'data-ide-launch="awcode"',
        'data-ide-launch="forge-ide"',
        "$0 Fusion",
        'data-sh-launch="awnix-awsh"',
        'data-sh-launch="aither-tui"',
        'data-sh-launch="awnix-awdk"',
        '"awkno"',
        '"awfind"',
        '"awgraph"',
        '"awm"',
        '"awgit"',
        '"awrise"',
        "RTX 5090 (:8126)",
        "DGX Spark 35B (:8124)",
        "DGX Spark 284B (:8131)",
        'data-ms-launch="aither-microsec"',
        'data-ms-launch="aither-decisions"',
        'data-ba-launch="awnix-strata-files"',
        'data-ba-launch="awbeam"',
        'data-ba-launch="awdive"',
    ):
        assert marker in hjs, f"Missing AitherOS pillar wiring marker {marker!r} in hearth.js"

    # 4. 6-Layer 2,568-tool Routed MCP + 37 awpack + 112 awskills + 102 aw* bricks
    for mcp_marker in (
        "aither_find_tools",
        "aither_call",
        "aither_status",
        "AGENT_CAPABILITY_ENVELOPES",
        "Prospero",
        "Demiurge",
        "Atlas",
        "Athena / MicroSec",
        "delegate_to",
        ":intent-slot-router",
        ":tool-reach",
        ":ignis",
        "pending_approval",
        "decision_card_id",
        "Approve &amp; Replay Exact Call",
        "decoy_tools",
        "tool_reach",
        "awpack (37)",
        "awskills (112)",
        "aw* Bricks (102)",
        "formatToolReachPct",
        "Local awnix Catalog",
    ):
        assert mcp_marker in hjs, f"Missing 6-layer MCP marker {mcp_marker!r} in hearth.js"

    # 5. Visual QA invariants: hide injected .hearth-win-controls on embedded/hearth/aitheros & elevate dock tooltips cleanly
    assert 'body.is-embedded .hearth-win-controls' in hcss
    assert 'body[data-shell="hearth"] .hearth-win-controls' in hcss
    assert 'body[data-shell="aitheros"] .hearth-win-controls' in hcss
    assert ".homeos-dock-item:focus-visible .dock-tooltip" not in hcss


def test_round2_darkglass_typography_live_theme_and_devibecoded_windows() -> None:
    """Round 2 craft gate: bundled OFL Inter + JetBrains Mono @font-face, 8 canonical DarkGlass presets wired to /api/theme/darkglass.css & /api/theme, Linear/Raycast hairline tables, and zero cartoon emojis in HomeOS/AitherOS windows."""
    linux_dir = Path(__file__).resolve().parent.parent
    hw_dir = linux_dir / "hearth-web"
    idx = (hw_dir / "index.html").read_text(encoding="utf-8")
    hcss = (hw_dir / "hearth.css").read_text(encoding="utf-8")
    hjs = (hw_dir / "hearth.js").read_text(encoding="utf-8")

    # 1. Bundled OFL variable font files + @font-face declarations + antialiased OpenType typography
    assert (hw_dir / "fonts" / "inter-var.woff2").is_file()
    assert (hw_dir / "fonts" / "jetbrains-mono-var.woff2").is_file()
    assert "@font-face" in hcss
    assert "./fonts/inter-var.woff2" in hcss
    assert "./fonts/jetbrains-mono-var.woff2" in hcss
    assert "-webkit-font-smoothing: antialiased" in hcss
    assert '"cv02"' in hcss and '"cv11"' in hcss

    # 2. All 8 canonical DarkGlass theme presets in CSS, Control Center UI, and JS live bridge
    presets = (
        "aitherium-obsidian",
        "aitherium-dark-glass",
        "obsidian-blue",
        "fairies-frost",
        "midnight-violet",
        "emerald-noir",
        "hearth",
        "daylight",
    )
    for preset in presets:
        assert f':root[data-darkglass-theme="{preset}"]' in hcss, f"Missing DarkGlass CSS token block {preset}"
        assert f'data-dg-preset="{preset}"' in idx, f"Missing Control Center theme button {preset}"
        assert f'"{preset}"' in hjs, f"Missing DarkGlass preset spec {preset} in hearth.js"
    assert "/api/theme/darkglass.css" in hjs
    assert '"/api/theme"' in hjs
    assert "attachDarkGlassStylesheet" in hjs and "applyDarkGlassTheme" in hjs and "hydrateDarkGlassTheme" in hjs

    # 3. Linear / Raycast architectural hairline classes & 2-col HomeOS panels (zero empty dark voids)
    for cls in (
        ".dg-telemetry-strip",
        ".dg-table",
        ".dg-row",
        ".dg-envelope-strip",
        ".dg-lora-grid",
        ".dg-decision-card",
        ".dg-silicon-strip",
        ".dg-brick-strip",
        ".homeos-split",
        ".homeos-panel",
    ):
        assert cls in hcss, f"Missing DarkGlass primitive {cls} in hearth.css"
    assert "dg-table" in hjs and "dg-telemetry-strip" in hjs and "homeos-split" in hjs and "dg-silicon-strip" in hjs

    # 4. Zero cartoon emojis in our upgraded HomeOS & AitherOS windows/dock/Spotlight
    wm_section = hjs.split("async function mountInOsWindowContent(", 1)[1].split("if (dom.btnHomeosClose)", 1)[0]
    for banned_emoji in ("🐧", "🛡", "📄", "📥", "🎵", "⚡", "🧭", "🎨", "📖", "🎮", "🌐"):
        assert banned_emoji not in wm_section, f"Cartoon emoji {banned_emoji!r} still inside floating OS windows"

    # 5. Tier 2 AitherOS OS purity: ZERO 6-card webpage grid in center canvas; sleek monochrome SVG Glass App Dock at bottom + top bar
    assert 'class="op-grid"' not in idx and 'class="op-card"' not in idx, "Webpage 6-card grid must NOT exist in Tier 2 AitherOS"
    assert 'id="aitheros-pillars"' not in idx
    assert 'id="aitheros-glass-dock"' in idx and 'id="aitheros-dock-windows"' in idx
    assert 'id="btn-aitheros-dock-spotlight"' in idx and "btnAitherosDockSpotlight" in hjs
    aither_dock_slice = idx.split('id="aitheros-glass-dock"', 1)[1].split("</nav>", 1)[0]
    for dev_app in ("opencopilot", "terminal", "mcp-portal", "router", "microsec", "build-app"):
        assert f'data-op-app="{dev_app}"' in aither_dock_slice, f"Missing {dev_app} launcher on AitherOS Glass Dock"
    assert aither_dock_slice.count('class="dock-svg"') >= 9
    assert aither_dock_slice.count('class="dock-running-dot"') >= 8
    assert 'body[data-shell="aitheros"] .aitheros-glass-dock[data-tier-scope="aitheros-only"]' in hcss
    assert "aitherosGlassDock" in hjs and "aitherosDockWindows" in hjs

    # 6. Universal + Connect Workspace OS Window (Coding Agents · Remote MCP · Local mcp.json · External A2A/ACP)
    assert 'data-op-app="connect-workspace"' in idx and "+ Connect" in idx
    for ep in (
        "/api/connect/status",
        "/api/connect/harness",
        "/api/connect/mcp",
        "/api/connect/agent",
        "/api/connect/remove",
    ):
        assert ep in hjs, f"Missing Universal + Connect endpoint {ep} in hearth.js"
    for marker in (
        '"connect-workspace"',
        "Google Antigravity",
        "Claude Code",
        "Codex CLI",
        "Cursor",
        "Windsurf",
        "Hermes Agent",
        "a30.link/pair",
        "parseMcpJsonSnippet",
        "isSafeHttpsConnectUrl",
        "awrun",
        "awwall",
        "/.well-known/agent.json",
    ):
        assert marker in hjs, f"Missing Universal + Connect marker {marker!r} in hearth.js"
    # Visual QA invariants (#55): .win-tabs & .dg-telemetry-strip never flex-shrink to 0px; idle desktop privacy caption never clips
    win_tabs_block = hcss.split("/* 2. Underline Segmented Tabs", 1)[1].split("}", 1)[0]
    assert "flex-shrink: 0;" in win_tabs_block
    assert 'body:not(.is-embedded)[data-shell="aitheros"] .privacy-caption' in hcss



