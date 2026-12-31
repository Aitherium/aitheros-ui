"""Unit tests for awnix-palette, awnix-radial, and awnix-keyhud UX & DarkGlass polish."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import math
import re
import signal
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
PALETTE_BIN = LINUX_DIR / "awnix-palette"
RADIAL_BIN = LINUX_DIR / "awnix-radial"
KEYHUD_BIN = LINUX_DIR / "awnix-keyhud"

CANONICAL_RADII_PX = {6, 8, 12, 16, 999}


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _extract_border_radii(css: str) -> set[int]:
    vals: set[int] = set()
    for m in re.finditer(r"border(?:-[a-z]+)?-radius\s*:\s*(\d+)px", css):
        vals.add(int(m.group(1)))
    return vals


# ── 1. awnix-palette: ranking, copy, empty states, CSS tokens & query IPC ────

def test_palette_fuzzy_ranking_exact_prefix_recent_fuzzy():
    pal = _load_mod("awnix_palette_polish_rank", PALETTE_BIN)

    s_exact = pal.fuzzy_score("calc", "Calc")
    s_exact_primary = pal.fuzzy_score("calc", "Calc — Quick Math")
    s_prefix = pal.fuzzy_score("calc", "Calculator")
    s_recent_fuzzy = pal.fuzzy_score("calc", "Desk Calendar Check", recent_score=3.5)
    s_fuzzy = pal.fuzzy_score("calc", "Desk Calendar Check", recent_score=0.0)
    s_subseq = pal.fuzzy_score("calc", "Quick Math C-A-L-C")
    s_miss = pal.fuzzy_score("calc", "Firefox Browser")

    assert s_exact > s_exact_primary > s_prefix > s_recent_fuzzy > s_fuzzy > 0
    assert s_recent_fuzzy > s_subseq > 0
    assert s_miss == 0

    # CamelCase / word-initial acronyms
    assert pal.fuzzy_score("as", "AitherShell") > 0
    assert pal.fuzzy_score("cc", "Obsidian Quick Control Center") > 0
    assert pal.fuzzy_score("dm", "Dark Matters") > 0

    # Grouped search integrates recent_scores during non-empty queries and keeps Files last
    cat = [
        {"id": "app:fuzzy", "title": "System Calendar Check", "subtitle": "tools", "group": "Apps", "kind": "app", "cmd": "true"},
        {"id": "app:recent", "title": "Desk Calendar Check", "subtitle": "recent tool", "group": "Apps", "kind": "app", "cmd": "true"},
        {"id": "app:prefix", "title": "Calculator", "subtitle": "math", "group": "Apps", "kind": "app", "cmd": "true"},
        {"id": "app:exact", "title": "Calc", "subtitle": "exact", "group": "Apps", "kind": "app", "cmd": "true"},
    ]
    _, _, groups = pal.search_grouped(
        "calc",
        cat,
        recent_scores={"app:recent": 4.0},
        file_items=[{"id": "file:1", "title": "calc.txt", "subtitle": "~/calc.txt", "group": "Files", "kind": "file", "cmd": "true"}],
    )
    labels = [g["label"] for g in groups]
    assert labels == ["Apps", "Files"]
    ordered_ids = [it["id"] for it in groups[0]["items"]]
    assert ordered_ids == ["app:exact", "app:prefix", "app:recent", "app:fuzzy"]

    # Headless search respects recent_scores boost too
    hs = pal.headless_search("power", recent_scores={"ctrl-power-settings": 5.0})
    assert hs and hs[0]["id"] in ("ctrl-power-settings", "ctrl-power-menu")


def test_palette_exact_app_group_beats_fuzzy_quick_control_while_files_stay_last():
    pal = _load_mod("awnix_palette_polish_group_order", PALETTE_BIN)
    cat = [
        {"id": "ctrl-browser", "title": "AitherBrowser", "subtitle": "open web firefox alternative", "group": "Quick Controls", "kind": "action", "cmd": "true"},
        {"id": "app:firefox", "title": "Firefox", "subtitle": "Web Browser", "group": "Apps", "kind": "app", "cmd": "firefox"},
    ]
    _, _, groups = pal.search_grouped(
        "firefox",
        cat,
        file_items=[{"id": "file:ff", "title": "firefox.log", "subtitle": "~/firefox.log", "group": "Files", "kind": "file", "cmd": "true"}],
        recent_scores={},
    )
    labels = [g["label"] for g in groups]
    assert labels[0] == "Apps"
    assert labels[-1] == "Files"


def test_palette_clean_copy_shortcut_keycaps_and_empty_state_actions():
    pal = _load_mod("awnix_palette_polish_copy", PALETTE_BIN)

    t1, s1, k1 = pal.extract_shortcut_and_clean_copy(
        "Clipboard History (Super+V)",
        "Browse, search, pin, and paste Wayland clipboard history",
    )
    assert t1 == "Clipboard History"
    assert k1 == "Super+V"
    assert pal.split_shortcut_tokens(k1) == ["Super", "V"]

    t2, s2, k2 = pal.extract_shortcut_and_clean_copy(
        "Capture HUD (Screenshot, Record, OCR, Vision, Color)",
        "Region, Window, Screen, Annotate (Print)",
    )
    assert k2 == "Print"
    assert "(Print)" not in s2

    t3, s3, k3 = pal.extract_shortcut_and_clean_copy(
        "AitherOne — Sovereign Office Suite (Local :8224)",
        "Docs, Sheets, Slides (:8224/#sheets) (office, word, excel)",
    )
    assert ":8224" not in t3
    assert ":8224" not in s3
    assert "(office, word, excel)" not in s3
    assert k3 == ""

    t4, s4, k4 = pal.extract_shortcut_and_clean_copy(
        "Keybind HUD",
        "[SUPER + /]  #keyhud_toggle",
    )
    assert k4 == "SUPER+/"
    assert pal.split_shortcut_tokens(k4) == ["Super", "/"]
    assert "#keyhud_toggle" not in s4

    # Helpful no-results fallback actions
    fb = pal.build_empty_state_actions("check gpu temp")
    assert [a["kind"] for a in fb] == ["fallback-ask", "fallback-files", "fallback-cmd"]
    assert all("check gpu temp" in a["title"] for a in fb)
    assert pal.build_empty_state_actions("   ") == []

    # Inline :port tags & Rolodex defaults must have ZERO surviving :NNNN tokens after display cleaning
    t5, s5, _ = pal.extract_shortcut_and_clean_copy(
        "Aither Code (Native GPUI)",
        "Native Rust GPUI IDE — Aither Router :8150, Sovereign Fusion ($0)",
    )
    assert ":8150" not in t5 and ":8150" not in s5 and "Sovereign Fusion ($0)" in s5

    t6, s6, _ = pal.extract_shortcut_and_clean_copy(
        "Dark Matters",
        "The Lattice Realm (local :8799 or fleet)",
    )
    assert ":8799" not in s6 and "(local or fleet)" in s6

    port_re = re.compile(r":\d{3,5}")
    for q in pal.QUICK_CONTROLS:
        dt, ds, dk = pal.extract_shortcut_and_clean_copy(q["title"], q.get("subtitle", ""))
        assert not port_re.search(dt), f"Raw port in QUICK_CONTROLS display title ({q['id']}): {dt}"
        assert not port_re.search(ds), f"Raw port in QUICK_CONTROLS display subtitle ({q['id']}): {ds}"
        assert not port_re.search(dk), f"Raw port in QUICK_CONTROLS shortcut badge ({q['id']}): {dk}"

    for r in pal.DEFAULT_AWNIX_ROLODEX:
        raw_sub = str(r.get("subtitle") or r.get("target") or "")
        dt, ds, dk = pal.extract_shortcut_and_clean_copy(str(r.get("title") or ""), raw_sub)
        assert not port_re.search(dt), f"Raw port in ROLODEX display title ({r['id']}): {dt}"
        assert not port_re.search(ds), f"Raw port in ROLODEX display subtitle ({r['id']}): {ds}"
        assert not port_re.search(dk), f"Raw port in ROLODEX shortcut badge ({r['id']}): {dk}"

    # Verify mixed parenthetical extracts ONLY the shortcut and keeps clean descriptive text
    tb, sb, kb = pal.extract_shortcut_and_clean_copy(
        "AitherShell (Terminal)",
        "Open native Electron AitherShell (:8362 multi-tab terminal, Super+Enter)",
    )
    assert kb == "Super+Enter" and ":8362" not in sb and "multi-tab terminal" in sb

    for ring in pal.RADIAL_RINGS:
        for sl in ring["slices"]:
            dt, _, _ = pal.extract_shortcut_and_clean_copy(sl["label"], "")
            assert not port_re.search(dt), f"Raw port in RADIAL_RINGS display label ({sl['id']}): {dt}"

    src = PALETTE_BIN.read_text(encoding="utf-8")
    assert "disp_r_title, disp_r_sub, _r_kbd = extract_shortcut_and_clean_copy(" in src


def test_palette_darkglass_css_radii_tokens_and_query_socket(tmp_path: Path, monkeypatch):
    pal = _load_mod("awnix_palette_polish_css", PALETTE_BIN)

    # Default AitherOS tokens use canonical Obsidian #07080B / #38BDF8
    th_default = pal.read_theme_palette(home=tmp_path)
    assert th_default["deep"] == "#07080B"
    assert th_default["surface"] == "#0C0E13"
    assert th_default["accent"] == "#38BDF8"

    # Hearth uses Obsidian deep/surface (zero muddy brown #040303 / #0D0A08)
    cfg = tmp_path / ".config/awnix/desktop.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"ui_shell": "hearth"}), encoding="utf-8")
    th_hearth = pal.read_theme_palette(home=tmp_path)
    assert th_hearth["deep"] == "#07080B"
    assert th_hearth["surface"] == "#0C0E13"

    css = pal.build_palette_css(th_default, reduce_motion=False)
    radii = _extract_border_radii(css)
    assert radii <= CANONICAL_RADII_PX, f"Non-canonical radii in palette CSS: {radii - CANONICAL_RADII_PX}"
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in css
    assert ":focus-visible" in css
    assert ".row-kbd-cap" in css
    assert ".empty-state-card" in css

    css_rm = pal.build_palette_css(th_default, reduce_motion=True)
    assert "transition: none;" in css_rm

    # Daemon --query command parsing & fast IPC dispatch
    assert pal.parse_daemon_command("query firefox") == ("query", "firefox")
    received = []

    def on_cmd(action, arg):
        received.append((action, arg))
        ev = threading.Event()
        ev.set()
        return ev

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    sock_path = tmp_path / "awnix-palette.sock"
    srv = pal.PaletteSocketServer(on_cmd, sock_path=sock_path)
    srv.start()
    try:
        with mock.patch.object(pal, "_run_gtk", side_effect=AssertionError("must not cold-start GTK")):
            assert pal.main(["--query", "fire"]) == 0
        assert received == [("query", "fire")]
    finally:
        srv.stop()

    src = PALETTE_BIN.read_text(encoding="utf-8")
    assert "Gtk.PropagationPhase.CAPTURE" in src
    assert "_scroll_row_into_view" in src
    assert "notify::is-active" in src
    assert "_reset_transient_state" in src
    assert "async_op_gen" in src


# ── 2. awnix-radial: deadzone, hysteresis, seamless bands & clean labels ─────

def test_radial_hit_detection_deadzone_hysteresis_and_seamless_bands():
    rad = _load_mod("awnix_radial_polish_hit", RADIAL_BIN)

    # 1. Generous center deadzone & inner orbital collar
    c_hit = rad.hit_test_power_radial(0.0, 0.0)
    assert c_hit["zone"] == "center" and c_hit["hover_center"] is True
    c_edge = rad.hit_test_power_radial(61.5, 0.0)
    assert c_edge["zone"] == "center" and c_edge["hover_center"] is True

    # Empty orbital collar between center (62) and Tier-1 (114-4=110) never misfires Tier-1
    collar = rad.hit_test_power_radial(85.0, 0.0, fairy_positions=[])
    assert collar["zone"] == "deadzone" and collar["hover_tier"] == -1

    # 2. Tier-1 top wedge (index 0 at -pi/2) and sticky boundary hysteresis
    t0 = rad.hit_test_power_radial(0.0, -150.0)
    assert t0["zone"] == "tier1" and t0["hover_tier"] == 0

    # Boundary between wedge 0 (-90 deg) and wedge 1 (-30 deg) is at -60 deg (-pi/3).
    # Moving 1.5 deg past -60 deg while previously hovering wedge 0 stays locked on wedge 0!
    just_past = math.radians(-60.0 + 1.5)
    assert rad.resolve_sector_index(just_past, 6, prev_index=0) == 0
    # Moving 5 deg past cleanly switches to wedge 1!
    clearly_past = math.radians(-60.0 + 5.0)
    assert rad.resolve_sector_index(clearly_past, 6, prev_index=0) == 1

    # 3. Seamless Tier-1 -> Tier-2 radial handoff (zero dead moat across 192..204px!)
    # Construct 2 adjacent Tier-2 petals around top (-pi/2) with a visual gap between them
    top = -math.pi / 2.0
    child_arcs = [
        (0, top - 0.50, top - 0.015, 204.0, 286.0, "cmd0", "Child 0", "h0"),
        (1, top + 0.015, top + 0.50, 204.0, 286.0, "cmd1", "Child 1", "h1"),
    ]
    for r_probe in (190.0, 194.0, 198.0, 200.0, 204.0, 250.0, 294.0):
        probe = rad.hit_test_power_radial(
            math.cos(top - 0.20) * r_probe,
            math.sin(top - 0.20) * r_probe,
            active_tier=0,
            child_arcs=child_arcs,
        )
        assert probe["zone"] in ("tier1", "tier2"), f"Dead moat at radius {r_probe}: {probe}"

    # Clicking directly on the 2px visual seam between Child 0 and Child 1 resolves to nearest child (not outside!)
    seam_hit = rad.hit_test_power_radial(
        math.cos(top - 0.004) * 245.0,
        math.sin(top - 0.004) * 245.0,
        active_tier=0,
        child_arcs=child_arcs,
    )
    assert seam_hit["zone"] == "tier2" and seam_hit["hover_child"] == 0

    # Clearly outside outer forgiveness margin -> outside (dismisses cleanly on click)
    out_hit = rad.hit_test_power_radial(0.0, -330.0, active_tier=0, child_arcs=child_arcs)
    assert out_hit["zone"] == "outside"


def test_radial_concentric_seams_clean_labels_and_dismiss_hooks():
    rad = _load_mod("awnix_radial_polish_rings", RADIAL_BIN)

    ctrl = rad.ConcentricRingController(initial_expanded=3)
    # Center deadzone returns None
    assert ctrl.hit_test(10.0, 10.0) is None
    # Seam between Ring 1 (r_out=146) and Ring 2 (r_in=154) at dist=150 hits cleanly without dead moat
    assert ctrl.hit_test(0.0, -150.0) is not None
    # Seam between Ring 2 (r_out=220) and Ring 3 (r_in=228) at dist=224 hits cleanly
    assert ctrl.hit_test(0.0, -224.0) is not None
    # Clearly outside Ring 3 returns None
    assert ctrl.hit_test(0.0, -340.0) is None

    # Clean iconography/hints — zero raw :port tags on Tier-2 petals
    for tier in rad.RADIAL_TIERS:
        for ch in tier["children"]:
            assert not re.search(r":\d{4}", ch["hint"]), f"Raw port in radial hint: {ch}"
            assert not re.search(r":\d{4}", ch["label"]), f"Raw port in radial label: {ch}"

    assert rad.ease_out_cubic(0.0) == 0.0
    assert rad.ease_out_cubic(1.0) == 1.0
    assert rad.ease_out_cubic(0.5) > 0.8

    src = RADIAL_BIN.read_text(encoding="utf-8")
    assert "Gtk.PropagationPhase.CAPTURE" in src
    assert "notify::is-active" in src
    assert "_draw_hint_pill" in src
    assert "--query" in src


# ── 3. awnix-keyhud: 6px keycaps, plane grouping, instant toggle & typing ────

def test_keyhud_keycaps_grouping_toggle_and_darkglass_css(tmp_path: Path):
    kh = _load_mod("awnix_keyhud_polish_mod", KEYHUD_BIN)

    # 1. Keycap decomposition
    sm, caps = kh.split_combo_keycaps({"mods": ["SUPER", "SHIFT"], "key": "s", "submap": ""})
    assert sm == "" and caps == ["Super", "Shift", "S"]
    sm2, caps2 = kh.split_combo_keycaps({"mods": ["SUPER"], "key": "slash", "submap": "vim_normal"})
    assert sm2 == "vim_normal" and caps2 == ["Super", "/"]

    # 2. Plane grouping preserves canonical PLANES order & skips empty planes
    sample = [
        {"plane": "AI & Voice", "desc": "Voice", "combo": "ALT + V"},
        {"plane": "Window & Workspaces", "desc": "Close", "combo": "SUPER + Q"},
        {"plane": "AI & Voice", "desc": "Dictate", "combo": "SUPER + ALT + D"},
    ]
    grouped = kh.group_bindings_by_plane(sample)
    assert [p for p, _ in grouped] == ["Window & Workspaces", "AI & Voice"]
    assert len(grouped[1][1]) == 2

    # 3. Multi-word fuzzy matching
    assert kh.fuzzy_score("super screenshot", {"desc": "Capture Screenshot", "combo": "SUPER + SHIFT + S", "plane": "Capture & Snapshot", "arg": ""}) > 0

    # 4. Single-instance instant toggle via PID + /proc cmdline validation
    pid_file = tmp_path / "awnix-keyhud.pid"
    fake_proc = tmp_path / "proc"
    (fake_proc / "424242").mkdir(parents=True)
    (fake_proc / "424242" / "cmdline").write_bytes(b"python3\x00/home/user/.local/bin/awnix-keyhud\x00")
    pid_file.write_text("424242\n", encoding="utf-8")
    killed = []
    assert kh.toggle_existing_keyhud(pid_file, kill_fn=lambda pid, sig: killed.append((pid, sig)), proc_root=fake_proc) is True
    assert killed == [(424242, signal.SIGTERM)]
    assert not pid_file.exists()

    # Unrelated PID must NOT be killed
    (fake_proc / "555555").mkdir(parents=True)
    (fake_proc / "555555" / "cmdline").write_bytes(b"/usr/bin/bash\x00")
    pid_file.write_text("555555\n", encoding="utf-8")
    killed2 = []
    assert kh.toggle_existing_keyhud(pid_file, kill_fn=lambda pid, sig: killed2.append((pid, sig)), proc_root=fake_proc) is False
    assert killed2 == []
    assert not pid_file.exists()

    # 5. Canonical DarkGlass CSS & 6px keycaps
    css = kh.build_keyhud_css(kh._resolve_keyhud_darkglass(home=tmp_path), reduce_motion=False).decode("utf-8")
    radii = _extract_border_radii(css)
    assert radii <= CANONICAL_RADII_PX, f"Non-canonical radii in keyhud CSS: {radii - CANONICAL_RADII_PX}"
    assert ".kh-cap-mod" in css and ".kh-cap-key" in css
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in css
    assert ":focus-visible" in css
    assert "#64748B" not in css  # raised to WCAG AA+ #7B8BA1

    css_rm = kh.build_keyhud_css(kh._resolve_keyhud_darkglass(home=tmp_path), reduce_motion=True).decode("utf-8")
    assert "transition: none;" in css_rm

    # 6. Regression guard: bare j/k never steals typing when search entry is focused
    src = KEYHUD_BIN.read_text(encoding="utf-8")
    assert "not search.get_text()" not in src
    assert "not search.has_focus()" in src
    assert "notify::is-active" in src
    assert "toggle_existing_keyhud()" in src


# ── 4. Cross-surface brand & portability hygiene ─────────────────────────────

def test_owned_surfaces_brand_spelling_and_zero_apple_cliches():
    bad_brand = "Ae" + "ther"
    legacy_home = "/home/" + "wzns"
    for path in (PALETTE_BIN, RADIAL_BIN, KEYHUD_BIN):
        txt = path.read_text(encoding="utf-8")
        assert bad_brand not in txt, f"Misspelled brand in {path.name}"
        assert bad_brand.lower() not in txt.lower(), f"Case-insensitive misspelled brand in {path.name}"
        assert "Spotlight" not in txt, f"Apple cliché in {path.name}"
        assert "SF Pro" not in txt, f"Apple font in {path.name}"
        assert legacy_home not in txt, f"Hardcoded home path in {path.name}"
        assert "\r\n" not in txt, f"CRLF line endings in {path.name}"
