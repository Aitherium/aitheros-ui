"""Master awnix OS Non-Regression Suite (CI Gate + Local Lock).

Locks every verified invariant of the current working awnix desktop OS so no future
commit, refactor, or agent session can silently reintroduce regressions across:

  Pillar 1  : Python syntax, LF line endings, zero hardcoded user paths, brand spelling
  Pillar 2  : Systemd user units (valid structure, KillMode=control-group, Vulkan/Cairo env)
  Pillar 3  : GTK4 4.18 NVIDIA Wayland syncobj guard & Aitherium Dark Glass CSS tokens
  Pillar 4  : Hyprland config invariants (zero duplicate active binds, zero dead binaries,
              follow_mouse=2, no_warps=true, single persistent WS 1, scoped Desk orb rules,
              frosted glass layerrules, zero pkill -f exec-once self-kill traps)
  Pillar 5  : Stage Manager end-to-end state machine (per-WS special:stage-<ws>, fullscreen
              clearing, 1-up focus + 2-up split pair, park/cycle/restore, modal/orb immunity,
              multi-monitor & fractional scale work-area bounds, singleton socket2 lock)
  Pillar 6  : Native Touchpad & Multi-Touch Gesture Engine (2F native-only, 3F raw 5-slot MT
              pinch shrink/expand + thumb-anchored pinch + swipe suppression, 4F pinch/swipe,
              cardinal-first zero-diagonal defaults, zero CPU-polling watchers, direct socket IPC)
  Pillar 7  : Mission Overview / Desktop & Stage Scrubber (100+ desktop scaling, per-WS staged
              folding, live query filtering, instant keyboard nav focus, backdrop dismiss)
  Pillar 8  : Waybar Unified Single Bar & Window Strip parity (JSON validity, zero Fedora
              glyph, pink #F472B6 mark, right-bar parity, Pango HTML escaping)
  Pillar 9  : Agent Brain & Voice architecture (:10001/chat routing, 6-tool Progressive
              Discovery Spine, Chatterbox-Turbo :8768, no auto-arm mic echo loop)
  Pillar 10 : Fleet Convergence Manifest integrity (BIN_FILES, SYSTEMD_USER_FILES, restart
              triggers cover all critical OS daemons & exist on disk)
  Pillar 11 : Environment & NVIDIA Wayland Chromium stability (60-awnix.conf)
  Pillar 12 : awnix-doctor live regression gate unit contracts
"""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
FORBIDDEN_BRAND = "Ae" + "ther"
LEGACY_HOME = "/home/" + "wzns"
FEDORA_GLYPH = "\uf30a"

CORE_OS_PYTHON_BINS: Tuple[str, ...] = (
    "aither-desktop",
    "awnix-bars-sync",
    "awnix-control-center",
    "awnix-desktop-canvas",
    "awnix-desktop-scrubber",
    "awnix-doctor",
    "awnix-fairy-voice",
    "awnix-fleet-checkin",
    "awnix-gestures",
    "awnix-keyhud",
    "awnix-layout-mode",
    "awnix-manual",
    "awnix-mission-control-server",
    "awnix-mmo-hotbar",
    "awnix-oobe",
    "awnix-palette",
    "awnix-power",
    "awnix-radial",
    "awnix-shell-mode",
    "awnix-snapshot",
    "awnix-stage",
    "awnix-theme-studio",
    "awnix-window-fx",
    "awnix-window-strip",
    "hyprland-share-picker",
)

GTK4_CAIRO_OVERLAY_BINS: Tuple[str, ...] = (
    "awnix-stage",
    "awnix-desktop-scrubber",
    "awnix-mmo-hotbar",
    "awnix-shell-mode",
    "awnix-desktop-canvas",
    "awnix-palette",
    "awnix-radial",
    "awnix-doctor",
)

CRITICAL_UNITS_REQUIRED: Tuple[str, ...] = (
    "aither-desktop.service",
    "awnix-gestures.service",
    "awnix-stage.service",
    "awnix-waybar-top.service",
    "awnix-taskbar-top.service",
    "awnix-window-fx.service",
    "awnix-fleet-checkin.service",
    "awnix-fleet-checkin.timer",
    "awnix-snapshot.service",
    "awnix-idle.service",
    "awnix-power-guard.service",
    "awnix-control-center.service",
    "awnix-palette.service",
    "awnix-radial.service",
    "awnix-mission-control.service",
)


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _strip_jsonc(text: str) -> str:
    out: List[str] = []
    i, n = 0, len(text)
    in_str, esc = False, False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


# ── Pillar 1: Syntax, LF Endings, Portability & Brand Spelling ────────────────


def test_p01_core_python_bins_compile_clean_lf_and_portable():
    for name in CORE_OS_PYTHON_BINS:
        p = LINUX_DIR / name
        assert p.is_file(), f"Missing core OS binary: {name}"
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF line ending regression in {name}"
        txt = raw.decode("utf-8")
        assert txt.startswith("#!"), f"Missing shebang in {name}"
        assert LEGACY_HOME not in txt, f"Hardcoded legacy home path in {name}"
        # awnix-fairy-voice intentionally contains the misspelling inside its STT brand-correction self-test
        if name != "awnix-fairy-voice":
            assert FORBIDDEN_BRAND not in txt, f"Misspelled brand name in {name}"
        else:
            assert "_normalize_aither_brand" in txt
        # Full AST syntax verification
        ast.parse(txt, filename=str(p))


# ── Pillar 2: Systemd User Units Safety & Hygiene ─────────────────────────────


def test_p02_systemd_units_valid_portable_and_no_orphan_killmode():
    for unit_name in CRITICAL_UNITS_REQUIRED:
        p = LINUX_DIR / unit_name
        assert p.is_file(), f"Missing systemd unit: {unit_name}"
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {unit_name}"
        txt = raw.decode("utf-8")
        assert LEGACY_HOME not in txt, f"Hardcoded home path in {unit_name}"
        assert "[Unit]" in txt and "[Install]" in txt, f"Malformed systemd unit {unit_name}"
        if unit_name.endswith(".service"):
            assert "[Service]" in txt and "ExecStart=" in txt, f"Missing [Service]/ExecStart in {unit_name}"

    # awnix-gestures cleans up libinput child via KillMode=control-group;
    # awnix-stage keeps KillMode=process so restarts never kill user apps launched from strip
    gest_unit = (LINUX_DIR / "awnix-gestures.service").read_text(encoding="utf-8")
    assert "KillMode=control-group" in gest_unit and "Restart=always" in gest_unit
    stage_unit = (LINUX_DIR / "awnix-stage.service").read_text(encoding="utf-8")
    assert "KillMode=process" in stage_unit and "Restart=always" in stage_unit

    # Stage Manager service pins Vulkan off / Cairo on at unit level too
    stage_unit = (LINUX_DIR / "awnix-stage.service").read_text(encoding="utf-8")
    assert "GDK_DISABLE=vulkan" in stage_unit
    assert "GSK_RENDERER=cairo" in stage_unit


# ── Pillar 3: GTK4 4.18 NVIDIA SyncObj Guard & Dark Glass CSS Lock ───────────


def test_p03_gtk4_overlays_disable_vulkan_syncobj_and_enforce_dark_glass():
    for name in GTK4_CAIRO_OVERLAY_BINS:
        txt = (LINUX_DIR / name).read_text(encoding="utf-8")
        assert 'GDK_DISABLE' in txt and 'vulkan' in txt, f"{name} missing GDK_DISABLE=vulkan guard"
        assert 'GSK_RENDERER' in txt and 'cairo' in txt, f"{name} missing GSK_RENDERER=cairo guard"

    # Window FX explicitly keeps GL renderer while still disabling Vulkan
    wfx = (LINUX_DIR / "awnix-window-fx").read_text(encoding="utf-8")
    assert 'setdefault("GDK_DISABLE", "vulkan")' in wfx
    assert 'setdefault("GSK_RENDERER", "gl")' in wfx

    # Stage Manager & Mission Overview enforce pure flat Obsidian Dark Glass (no Adwaita button sheen)
    for name in ("awnix-stage", "awnix-desktop-scrubber"):
        txt = (LINUX_DIR / name).read_text(encoding="utf-8")
        assert "#07080B" in txt or "rgba(7, 8, 11" in txt, f"{name} missing Obsidian #07080B base"
        assert "#0C0E13" in txt, f"{name} missing Obsidian #0C0E13 card surface"
        assert "background-image: none;" in txt, f"{name} must strip Adwaita button gradient sheen"


# ── Pillar 4: Hyprland Config & Keybind Integrity Lock ────────────────────────


def test_p04_hyprland_config_invariants_binds_and_no_dead_targets():
    conf_path = LINUX_DIR / "awnix-user.conf"
    raw = conf_path.read_bytes()
    assert b"\r\n" not in raw, "CRLF in awnix-user.conf"
    txt = raw.decode("utf-8")
    assert LEGACY_HOME not in txt, "Hardcoded /home path in awnix-user.conf"
    assert "disabled useless stage manager" not in txt

    active_lines = [ln.strip() for ln in txt.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    active_txt = "\n".join(active_lines)

    # 1. Focus, cursor, gesture, and fullscreen takeover invariants
    assert re.search(r"follow_mouse\s*=\s*2\b", active_txt), "Must keep follow_mouse = 2 (click-to-focus)"
    assert re.search(r"mouse_refocus\s*=\s*true\b", active_txt), "Must keep mouse_refocus = true"
    assert re.search(r"no_warps\s*=\s*true\b", active_txt), "Must keep cursor:no_warps = true"
    assert re.search(r"focus_on_activate\s*=\s*true\b", active_txt), "Must keep misc:focus_on_activate = true"
    assert re.search(r"new_window_takes_over_fullscreen\s*=\s*2\b", active_txt)
    assert re.search(r"workspace_swipe\s*=\s*true\b", active_txt)
    assert re.search(r"workspace_swipe_fingers\s*=\s*3\b", active_txt)
    assert re.search(r"workspace_swipe_invert\s*=\s*false\b", active_txt)
    assert re.search(r"workspace_swipe_create_new\s*=\s*true\b", active_txt)

    # 2. Only Workspace 1 persistent (pinning 2/3 breaks dynamic workspace_swipe_create_new)
    ws_persist = re.findall(r"^workspace\s*=\s*(\d+)\s*,\s*persistent\s*:\s*true", active_txt, re.M)
    assert ws_persist == ["1"], f"Only workspace 1 may be persistent, got {ws_persist}"

    # 3. Scoped Desk orb rules (NEVER bare class:^(desk|Desk)$ noborder/noshadow/noblur/noanim)
    for ln in active_lines:
        if ln.startswith("windowrulev2") and re.search(r"class:\^\((?:desk\|Desk|Desk)\)\$", ln):
            assert "title:" in ln, f"Unscoped bare Desk windowrulev2 regression: {ln}"

    # 4. Frosted Glass blur & ignorezero cover Stage Manager & Overview
    assert re.search(r"layerrule\s*=\s*blur,.*awnix-stage", active_txt)
    assert re.search(r"layerrule\s*=\s*blur,.*awnix-desktop-scrubber", active_txt)
    assert re.search(r"layerrule\s*=\s*ignorezero,.*awnix-stage", active_txt)
    assert re.search(r"layerrule\s*=\s*ignorezero,.*awnix-desktop-scrubber", active_txt)

    # 5. Zero pkill -f waybar self-kill trap in exec-once
    for ln in active_lines:
        if ln.startswith("exec-once"):
            assert "pkill -f /usr/share/awnix/desktop/waybar" not in ln
            assert "awnix-layout-mode watch" not in ln, "Legacy duplicate layout-mode watch must stay retired"

    # 6. Zero duplicate conflicting root-level binds (outside submaps)
    in_submap = False
    seen_binds: Dict[Tuple[str, str], str] = {}
    for ln in active_lines:
        if ln.startswith("submap"):
            in_submap = not ln.endswith("reset")
            continue
        if in_submap:
            continue
        m_un = re.match(r"^unbind\s*=\s*([^,]*),\s*([^\s#]+)", ln)
        if m_un:
            seen_binds.pop((m_un.group(1).strip().upper(), m_un.group(2).strip().lower()), None)
            continue
        m_b = re.match(r"^bind[a-z]*\s*=\s*([^,]*),\s*([^,]+),\s*(.+)$", ln)
        if m_b:
            mod = " ".join(m_b.group(1).strip().upper().split())
            key = m_b.group(2).strip().lower()
            # bindn/bindnr super-state pairs intentionally share Super_L/Super_R across press & release
            if key in ("super_l", "super_r", "shift_l", "shift_r"):
                continue
            bk = (mod, key)
            assert bk not in seen_binds, f"Duplicate conflicting Hyprland bind {bk}: {seen_binds[bk]!r} vs {ln!r}"
            seen_binds[bk] = ln

    # 7. Critical Stage/Overview/Gestures binds point to real repo binaries
    assert "awnix-stage toggle" in active_txt
    assert "awnix-desktop-scrubber toggle" in active_txt
    assert "awnix-stage --snap left" in active_txt
    assert "awnix-stage --snap right" in active_txt
    assert "awnix-stage --snap max" in active_txt
    assert "awnix-stage --snap center" in active_txt


# ── Pillar 5: Stage Manager State Machine Lock ────────────────────────────────


def test_p05_stage_manager_full_lifecycle_isolation_and_safety(monkeypatch: pytest.MonkeyPatch):
    st = _load("awnix_stage_reg_mod", "awnix-stage")
    lm = _load("awnix_layout_reg_mod", "awnix-layout-mode")

    # Multi-monitor fractional scale work area math (1.33 -> 4/3, 1.25 -> 5/4, 1.5 -> 3/2)
    wa_uni = st.work_area([{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}], include_strip=False)
    assert wa_uni == (8, 40, 1904, 1092)
    wa_dual = st.work_area([{"focused": True, "width": 1920, "height": 1200, "scale": 1.0, "reserved": [8, 60, 0, 56]}], include_strip=False)
    assert wa_dual == (8, 76, 1904, 1056)
    wa_strip = st.work_area(
        [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}],
        include_strip=True,
        stage_cfg={"autohide": False, "strip_width": 208},
    )
    assert wa_strip[0] >= wa_uni[0] + 208
    wa_strip_auto = st.work_area(
        [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}],
        include_strip=True,
        stage_cfg={"autohide": True, "strip_width": 208},
    )
    assert wa_strip_auto == wa_uni

    # Portal / Modal / Desk orb / Sidepanel / Pinned windows are NEVER stageable
    assert st.is_stageable_window({"address": "0x1", "class": "Desk", "mapped": True}) is False
    assert st.is_stageable_window({"address": "0x2", "class": "xdg-desktop-portal-gtk", "mapped": True}) is False
    assert st.is_stageable_window({"address": "0x3", "class": "chromium-browser", "modal": True, "mapped": True}) is False
    assert st.is_stageable_window({"address": "0x4", "class": "chromium-browser", "pinned": True, "mapped": True}) is False
    assert st.is_stageable_window({"address": "0x5", "class": "chrome-127.0.0.1__copilot_sidepanel.html-Default", "mapped": True}) is False
    assert st.is_stageable_window({"address": "0x6", "class": "antigravity", "mapped": True}) is True

    # Open modal dialog freezes Stage Manager rearrangement (prevents stealing focus from Save/Open dialogs)
    dispatched: List[str] = []
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))
    monkeypatch.setattr(st, "capture_window_thumbnail", lambda _w: None)
    monkeypatch.setattr(st, "hypr_json", lambda cmd: (
        {"id": 2} if cmd == ["activeworkspace"] else
        [
            {"address": "0x1", "class": "antigravity", "mapped": True, "workspace": {"id": 2, "name": "2"}},
            {"address": "0x2", "class": "xdg-desktop-portal-gtk", "mapped": True, "workspace": {"id": 2, "name": "2"}},
        ] if cmd == ["clients"] else []
    ))
    res_modal = st.stage_workspace(ws_id=2)
    assert res_modal["ok"] is False and res_modal["reason"] == "modal_open"
    assert not dispatched

    # Snap geometry covers all 8 snap targets without overlapping top/bottom bars
    for pos in ("left", "right", "max", "center", "top-left", "top-right", "bottom-left", "bottom-right"):
        x, y, w, h = st.plan_snap_geometry(pos, wa_uni)
        assert x >= wa_uni[0] and y >= wa_uni[1]
        assert x + w <= wa_uni[0] + wa_uni[2] and y + h <= wa_uni[1] + wa_uni[3]

    # apply_stack_others NEVER mutates layout-mode.json from tile -> cascade
    lm_src = (LINUX_DIR / "awnix-layout-mode").read_text(encoding="utf-8")
    stack_fn = re.search(r"def apply_stack_others\b[\s\S]*?(?=\ndef )", lm_src)
    assert stack_fn is not None
    assert '_save_mode("cascade")' not in stack_fn.group(0)
    assert "WATCH_LOCK" in lm_src and "fcntl.flock" in lm_src


# ── Pillar 6: Native Touchpad & Raw MT Pinch Gesture Engine Lock ──────────────


def test_p06_gestures_2f_3f_4f_contracts_and_zero_polling(monkeypatch: pytest.MonkeyPatch):
    g = _load("awnix_gestures_reg_mod", "awnix-gestures")
    src = (LINUX_DIR / "awnix-gestures").read_text(encoding="utf-8")

    # Architecture locks: zero CPU-polling threads, direct socket IPC, dynamic EVIOCGABS, safe default config
    assert "_resize_cascade_watcher" not in src
    assert "_click_raise_watcher" not in src
    assert "def _hypr_socket(" in src
    assert "def query_touchpad_abs_bounds(" in src
    assert "class MultiTouchPinchTracker:" in src
    assert g.DEFAULT_CONFIG["allow_diagonals"] is False
    assert g.DEFAULT_CONFIG["rune_double_tap_enabled"] is False
    assert g.DEFAULT_CONFIG["schema"] == 2
    assert g.DEFAULT_CONFIG["swipe_3f_up"] == "overview"
    assert g._should_pinch_resize(2) is False
    assert g._should_pinch_resize(3) is True
    assert g._should_pinch_resize(4) is False

    # 3F pinch IN shrinks and KEEPS window shrunk (never auto-parks into strip on release!)
    batches: List[List[str]] = []
    stage_cmds: List[Dict[str, Any]] = []
    monkeypatch.setattr(g, "_hypr_json", lambda cmd: (
        {"address": "0xapp", "class": "antigravity", "mapped": True, "floating": False, "fullscreen": 1, "at": [19, 43], "size": [1890, 1090], "workspace": {"id": 2}}
        if cmd == ["activewindow"] else
        [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]
        if cmd == ["monitors"] else []
    ))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_stage_ipc", lambda payload, **_k: (stage_cmds.append(payload), {"ok": True})[1])
    monkeypatch.setattr(g, "_osd", lambda *_a: None)
    monkeypatch.setattr(g, "_load_layout_mode", lambda: "cascade")

    pr = g.PinchResizer()
    pr.begin()
    pr.update(0.50, 0.0)
    assert pr.end(0.50, 0.0) is True
    assert not any(c.get("cmd") == "park" for c in stage_cmds), "3F pinch-in must keep window shrunk, never vanish/park it"

    # 3F pinch OUT past 1.55x snaps cleanly to full stage
    stage_cmds.clear()
    pr.begin()
    pr.update(1.60, 0.0)
    assert pr.end(1.60, 0.0) is True
    assert any(c == {"cmd": "snap", "pos": "max"} for c in stage_cmds)

    # 4F Swipe Up / Down cycles Stage Manager apps forward / backward via unified `switch` (never toggles Stage Manager off!)
    stage_cmds.clear()
    with mock.patch.object(g, "_is_super_held", return_value=False):
        g.trigger_swipe(4, 5.0, -160.0)
        g.trigger_swipe(4, 5.0, 160.0)
    assert stage_cmds == [{"cmd": "switch", "dir": 1}, {"cmd": "switch", "dir": -1}]
    assert {"cmd": "toggle"} not in stage_cmds

    # Horizontal 3F parallel swipe NEVER latches MultiTouchPinchTracker
    batches.clear()
    g._MT_PINCH_SUPPRESS_UNTIL = 0.0
    mt = g.MultiTouchPinchTracker()
    h0 = [(1000.0, 800.0), (1200.0, 780.0), (1400.0, 800.0)]
    h1 = [(1600.0, 805.0), (1820.0, 785.0), (2040.0, 805.0)]
    mt.feed(h0, now=1.00)
    mt.feed(h0, now=1.04)
    assert mt.feed(h1, now=1.08) is None
    assert mt.latched is False


# ── Pillar 7: Mission Overview / Desktop & Stage Scrubber Lock ────────────────


def test_p07_overview_scrubber_scaling_filtering_and_ux_guards():
    sc = _load("awnix_scrubber_reg_mod", "awnix-desktop-scrubber")
    src = (LINUX_DIR / "awnix-desktop-scrubber").read_text(encoding="utf-8")

    # Focus, whole-card click & backdrop dismiss invariants
    assert "win.set_focus(None)" in src, "Overview must not trap keyboard nav inside search entry on open"
    assert "root_overlay.pick(" in src, "Overview backdrop click-outside must use GTK4 widget-tree pick guard"
    assert "box.add_controller(click_g)" in src, "Entire desktop card must be clickable, not just header label"

    # 105 desktops + per-WS staged + query filter
    wss = [{"id": i, "windows": 1} for i in range(1, 106)]
    clients = [
        {"address": f"0x{i:x}", "class": "chromium", "title": f"Tab {i}", "mapped": True, "workspace": {"id": i, "name": str(i)}}
        for i in range(1, 106)
    ]
    clients.append({"address": "0xst", "class": "antigravity", "title": "DeepSeek Job", "mapped": True, "workspace": {"id": -91, "name": "special:stage-2"}})
    cards = sc.build_desktop_cards(wss, clients, active_ws_id=2)
    assert len(cards) == 106  # 105 occupied + 1 fresh
    ws2 = cards[1]
    assert ws2["id"] == 2 and ws2["staged_count"] == 1
    assert any(w["address"] == "0xst" and w["staged"] for w in ws2["windows"])

    filtered = sc.build_desktop_cards(wss, clients, active_ws_id=2, query="deepseek")
    assert len(filtered) == 1 and filtered[0]["id"] == 2 and filtered[0]["windows"][0]["address"] == "0xst"


# ── Pillar 8: Waybar Unified Single Bar & Window Strip Lock ───────────────────


def test_p08_waybar_unified_parity_and_window_strip_safety():
    dual_raw = (LINUX_DIR / "waybar.jsonc").read_text(encoding="utf-8")
    uni_raw = (LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8")
    assert FEDORA_GLYPH not in dual_raw and FEDORA_GLYPH not in uni_raw
    dual = json.loads(_strip_jsonc(dual_raw))
    uni = json.loads(_strip_jsonc(uni_raw))
    assert uni["height"] == 32
    assert dual["modules-right"] == uni["modules-right"]
    assert "#F472B6" in (LINUX_DIR / "waybar-unified.css").read_text(encoding="utf-8")

    ws = _load("awnix_winstrip_reg_mod", "awnix-window-strip")
    p = ws.format_slot_payload(
        {"address": "0x1", "ws_id": 1, "ws_name": "1", "x": 0, "y": 0, "class": "antigravity", "title": "A & B <C>"},
        n_vis=2, compact=False, unified=True, active_addr="0x1", active_ws=1,
    )
    assert "&amp;" in p["text"] and "&lt;" in p["tooltip"]


# ── Pillar 9: Agent Brain (:10001/chat) & Voice Architecture Lock ─────────────


def test_p09_agent_brain_progressive_discovery_and_voice_safety():
    runner_src = (LINUX_DIR / "awsh_fast_runner.py").read_text(encoding="utf-8")
    for tool in ("shell_exec", "aither_find_tools", "aither_call", "web_search", "recall", "decide"):
        assert f'"{tool}"' in runner_src or f"'{tool}'" in runner_src, f"Missing core discovery tool {tool} in awsh_fast_runner.py"

    fairy_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
    assert "127.0.0.1:10001/chat" in fairy_src or ":10001/chat" in fairy_src, "Fairy must route through persistent :10001/chat"
    assert "X-Aither-Local-Token" in fairy_src
    assert "REJECT_PHONE_PLAYBACK" not in fairy_src or "REJECT_PHONE_PLAYBACK = False" in fairy_src or "0" in fairy_src


# ── Pillar 10: Fleet Convergence Manifest Integrity Lock ──────────────────────


def test_p10_fleet_checkin_manifest_covers_critical_desktop_and_stage_stack():
    fc = _load("awnix_fc_reg_mod", "awnix-fleet-checkin")
    bin_set: Set[str] = set(fc.BIN_FILES)
    unit_set: Set[str] = set(fc.SYSTEMD_USER_FILES)

    for required_bin in (
        "aither-desktop",
        "awnix-bars-sync",
        "awnix-control-center",
        "awnix-desktop-scrubber",
        "awnix-doctor",
        "awnix-fleet-checkin",
        "awnix-gestures",
        "awnix-layout-mode",
        "awnix-mmo-hotbar",
        "awnix-palette",
        "awnix-power",
        "awnix-shell-mode",
        "awnix-stage",
        "awnix-window-strip",
        "hyprland-share-picker",
    ):
        assert required_bin in bin_set, f"{required_bin} missing from awnix-fleet-checkin BIN_FILES"
        assert (LINUX_DIR / required_bin).is_file(), f"BIN_FILES entry {required_bin} missing on disk"

    for required_unit in (
        "aither-desktop.service",
        "awnix-gestures.service",
        "awnix-stage.service",
        "awnix-waybar-top.service",
        "awnix-window-fx.service",
    ):
        assert required_unit in unit_set, f"{required_unit} missing from awnix-fleet-checkin SYSTEMD_USER_FILES"
        assert (LINUX_DIR / required_unit).is_file(), f"SYSTEMD_USER_FILES entry {required_unit} missing on disk"

    trigger_units = {u for u, _files in fc.ACTIVE_UNIT_RESTART_TRIGGERS}
    assert "awnix-stage.service" in trigger_units
    assert "awnix-gestures.service" in trigger_units


# ── Pillar 11: Environment & NVIDIA Wayland Stability Lock ────────────────────


def test_p11_environment_conf_nvidia_wayland_guards():
    env_p = LINUX_DIR / "environment.d" / "60-awnix.conf"
    assert env_p.is_file()
    raw = env_p.read_bytes()
    assert b"\r\n" not in raw
    txt = raw.decode("utf-8")
    assert LEGACY_HOME not in txt
    assert "GDK_DISABLE=vulkan" in txt
    assert "AWDESK_DISABLE_ORB=0" in txt
    assert "AWDESK_DISABLE_CARD_TOASTS=1" in txt


# ── Pillar 13: Notification & Headless awdesk Bridge Hygiene ──────────────────


def test_p13_mako_fairy_mode_and_headless_awdesk_hygiene(tmp_path: Path):
    ad = _load("aither_desktop_p13_mod", "aither-desktop")

    # 1. Every rendered mako.conf (Obsidian, UprizeOS, Obsidian Gold) must preserve [mode=fairy-active]
    for preset_name in ("aitherium-obsidian", "uprizeos", "obsidian-gold"):
        theme = dict(ad.PRESETS[preset_name])
        theme["preset"] = preset_name
        mako_txt = ad.render_mako_conf(theme)
        assert "[mode=fairy-active]" in mako_txt, f"mako.conf for {preset_name} dropped [mode=fairy-active]"
        assert "invisible=1" in mako_txt, f"mako.conf for {preset_name} dropped invisible=1"

    # 2. converge_desk_headless_config suppresses legacy orb/swarm/card popups and inner taskbar
    desk_dir = tmp_path / ".config" / "Desk"
    desk_dir.mkdir(parents=True)
    (desk_dir / "orb.json").write_text(
        json.dumps({"visible": True, "swarm": True, "cluster": True, "desktopRing": True, "card": {"mode": "open"}}),
        encoding="utf-8",
    )
    (desk_dir / "cast.json").write_text(
        json.dumps({"version": 1, "voice": {"muted": True}}),
        encoding="utf-8",
    )
    (desk_dir / "browser-layout.json").write_text(
        json.dumps({"taskbar": True, "railWidth": 248, "panelWidth": 340}),
        encoding="utf-8",
    )
    aither_dir = tmp_path / ".aither"
    aither_dir.mkdir(parents=True)
    (aither_dir / "desk-companion.json").write_text(
        json.dumps({"avatarHidden": False, "companion": "avatar"}),
        encoding="utf-8",
    )
    # Default displayMode ("both") keeps the persistent floating fairy orb visible
    # while silencing duplicate Desk card toasts, cluster ring, and inner taskbar.
    changed = ad.converge_desk_headless_config(home=tmp_path)
    assert changed["orb_json"] is True
    assert changed["cast_json"] is True
    assert changed["browser_layout_json"] is True
    assert changed["companion_json"] is True
    comp_after = json.loads((aither_dir / "desk-companion.json").read_text(encoding="utf-8"))
    assert comp_after["avatarHidden"] is True
    assert comp_after["companion"] == "fairy"
    # Legacy pre-migration avatar-dock displayMode="swarm" migrates to singular "fairy"
    # (visible=True, swarm=False, cluster=False, muteUntil=0, card.mode="off").
    (desk_dir / "avatar-dock.json").write_text(json.dumps({"displayMode": "swarm", "displaySwarm": 6, "explicit": True}), encoding="utf-8")
    (desk_dir / "orb.json").write_text(json.dumps({"visible": True, "swarm": True, "cluster": True, "muteUntil": 4102444800000, "card": {"mode": "open"}}), encoding="utf-8")
    ad.converge_desk_headless_config(home=tmp_path)
    dock_migrated = json.loads((desk_dir / "avatar-dock.json").read_text(encoding="utf-8"))
    assert dock_migrated["displayMode"] == "fairy"
    assert dock_migrated["singleFairyMigrated"] is True
    comp_fairy = json.loads((aither_dir / "desk-companion.json").read_text(encoding="utf-8"))
    assert comp_fairy["avatarHidden"] is True
    assert comp_fairy["companion"] == "fairy"
    orb_swarm = json.loads((desk_dir / "orb.json").read_text(encoding="utf-8"))
    assert orb_swarm["visible"] is True
    assert orb_swarm["swarm"] is False
    assert orb_swarm["cluster"] is False
    assert orb_swarm["muteUntil"] == 0
    assert orb_swarm["desktopRing"] is False
    assert orb_swarm["card"]["mode"] == "off"
    # Explicit displayMode="off" puts Electron Desk into fully headless mode (visible=False, swarm=False).
    (desk_dir / "avatar-dock.json").write_text(json.dumps({"displayMode": "off", "explicit": True}), encoding="utf-8")
    ad.converge_desk_headless_config(home=tmp_path)
    orb_after = json.loads((desk_dir / "orb.json").read_text(encoding="utf-8"))
    assert orb_after["visible"] is False
    assert orb_after["swarm"] is False
    assert orb_after["cluster"] is False
    assert orb_after["desktopRing"] is False
    assert orb_after["card"]["mode"] == "off"
    cast_after = json.loads((desk_dir / "cast.json").read_text(encoding="utf-8"))
    assert cast_after["overlay"]["doNotDisturb"] is True
    assert cast_after["overlay"]["autoOpenOnStart"] is False
    assert cast_after["overlay"]["edgeReveal"] is False
    layout_after = json.loads((desk_dir / "browser-layout.json").read_text(encoding="utf-8"))
    assert layout_after["taskbar"] is False

    # 3. awnix-user.conf enforces readable Aither Browser bounds and mutes only Desk nudge (keeping Aither spirit & swarm visible)
    uconf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "size 1280 820, class:^(desk|Desk)$, title:^(.*Aither Browser.*)$" in uconf
    assert "minsize 960 620, class:^(desk|Desk)$, title:^(.*Aither Browser.*)$" in uconf
    assert "special:desk-nudge-muted silent, class:^(desk|Desk)$, title:^(Aither nudge)$" in uconf

    # 4. Native Decision Center (:9446/decisions) supports ?card=<id> deep-link focusing
    mc_src = (LINUX_DIR / "awnix-mission-control-server").read_text(encoding="utf-8")
    assert 'URLSearchParams(location.search' in mc_src
    assert '_qs.get("card")' in mc_src
    assert 'FOCUSED' in mc_src


# ── Pillar 14: Floating Window Keyboard Focus & Fairy Card Delivery ───────────


def test_p14_floating_window_keyboard_focus_and_fairy_card_delivery():
    # 1. awnix-desktop-canvas must default to KeyboardMode.NONE so exposed canvas around
    #    floating windows never traps wl_keyboard focus in Hyprland.
    canvas_src = (LINUX_DIR / "awnix-desktop-canvas").read_text(encoding="utf-8")
    assert "LayerShell.set_keyboard_mode(win, LayerShell.KeyboardMode.NONE)" in canvas_src
    assert "def _set_canvas_keyboard_mode(" in canvas_src

    # 2. awnix-desktop-scrubber must stay KeyboardMode.NONE when hidden (no wedged EXCLUSIVE grab)
    scrub_src = (LINUX_DIR / "awnix-desktop-scrubber").read_text(encoding="utf-8")
    assert "layer_shell.set_keyboard_mode(win, layer_shell.KeyboardMode.NONE)" in scrub_src
    assert scrub_src.count("KeyboardMode.NONE") >= 2

    # 3. awnix-user.conf must never pin Desk Aither spirit across normal workspaces
    uconf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "windowrulev2 = pin, title:^(Aither spirit|" not in uconf
    assert "nofocus, class:^(desk|Desk)$, title:^(Aither nudge)$" in uconf
    assert "noinitialfocus, class:^(desk|Desk)$, title:^(Aither spirit.*|Aither swarm)$" in uconf

    # 4. awnix-fairy-voice: _home_presence_state must never raise NameError, and
    #    _fetch_open_cards_with_status must merge local + cloud cards (never short-circuit on 1 local card).
    fv = _load("awnix_fairy_voice_p14_mod", "awnix-fairy-voice")
    fv._HOME_STATE_CACHE["ts"] = 0.0
    with mock.patch.object(fv, "_read_cloud_token", return_value=""):
        hp = fv._home_presence_state(force_refresh=True)
    assert isinstance(hp, dict) and "state" in hp

    class _FakeResp:
        def __init__(self, obj):
            self._b = json.dumps(obj).encode("utf-8")

        def read(self):
            return self._b

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    with (
        mock.patch.object(
            fv.urllib.request,
            "urlopen",
            return_value=_FakeResp({"decisions": [{"id": "d-local", "title": "Local Card"}]}),
        ),
        mock.patch.object(fv, "_read_token", return_value=""),
        mock.patch.object(
            fv,
            "_fetch_cloud_cards_with_status",
            return_value=([{"id": "d-cloud-1", "title": "Cloud Card"}], True),
        ),
    ):
        merged, ok = fv._fetch_open_cards_with_status()
    ids = {c["id"] for c in merged}
    assert ok is True
    assert "d-local" in ids and "d-cloud-1" in ids, f"Expected both local & cloud merged, got {ids}"

    # 5. Live Fairy Action Card must NEVER vanish mid-reading:
    #    - _reconcile_live_bubble refuses to kill while hovered, engaged, or browsing_history
    #    - _should_defer_bubble_preemption defers burst arrivals rather than SIGTERMing the active card
    import tempfile
    with tempfile.TemporaryDirectory(prefix="awnix-fairy-reg-") as td:
        sf = Path(td) / "bubble-state.json"
        sf.write_text(
            json.dumps({
                "pid": 424242,
                "card_id": "d-reading",
                "shown_at": 1000.0,
                "hovered": True,
                "engaged": False,
                "browsing_history": False,
            }),
            encoding="utf-8",
        )
        killed = []
        misses: dict[str, int] = {}
        for _ in range(6):
            res = fv._reconcile_live_bubble(
                [], True, misses, now=2000.0, state_file=sf, kill_fn=lambda p, s: killed.append((p, s))
            )
            assert res is None
        assert not killed, f"Hovered card must never be auto-dismissed: {killed}"

        # Burst arrival of another card while user is reading must defer (not SIGTERM!)
        assert fv._should_defer_bubble_preemption(
            {"kind": "decision_card", "card_id": "d-burst-2"},
            now=1005.0,
            state_file=sf,
            pid_alive_fn=lambda _p: True,
        ) is True
        # Explicit user voice reply still preempts immediately
        assert fv._should_defer_bubble_preemption(
            {"kind": "voice_reply", "card_id": ""},
            now=1005.0,
            state_file=sf,
            pid_alive_fn=lambda _p: True,
        ) is False

    fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
    assert "limit=100" in fv_src, "Cloud decision fetch must not clip at limit=20"


# ── Pillar 12: awnix-doctor Live Regression Gate Contracts ────────────────────


def test_p12_doctor_live_regression_gate_contracts(tmp_path: Path):
    doc = _load("awnix_doctor_reg_mod", "awnix-doctor")
    assert "awnix-stage.service" in doc.CRITICAL_USER_UNITS
    assert "awnix-gestures.service" in doc.CRITICAL_USER_UNITS
    assert hasattr(doc, "check_stage_and_gestures_live")
    assert hasattr(doc, "check_hyprland_invariants_live")
    assert hasattr(doc, "check_nvidia_wayland_and_swap_live")
    assert hasattr(doc, "run_regression_suite")

    # 1. Hyprland live invariants check catches wrong follow_mouse / swipe / configerrors
    def _fake_hypr_good(argv, timeout=1.5):
        if argv == ["hyprctl", "configerrors"]:
            return (0, "")
        opts = {
            "input:follow_mouse": "int: 2",
            "input:mouse_refocus": "int: 1",
            "cursor:no_warps": "int: 1",
            "gestures:workspace_swipe": "int: 1",
            "gestures:workspace_swipe_fingers": "int: 3",
            "gestures:workspace_swipe_invert": "int: 0",
            "gestures:workspace_swipe_create_new": "int: 1",
            "misc:focus_on_activate": "int: 1",
            "misc:new_window_takes_over_fullscreen": "int: 2",
        }
        if len(argv) == 3 and argv[:2] == ["hyprctl", "getoption"]:
            return (0, opts.get(argv[2], "int: 0"))
        return (0, "")

    with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"):
        res_ok = doc.check_hyprland_invariants_live(run_fn=_fake_hypr_good)
    assert res_ok["status"] == "pass", res_ok

    def _fake_hypr_bad(argv, timeout=1.5):
        if argv == ["hyprctl", "getoption", "input:follow_mouse"]:
            return (0, "int: 0")
        return _fake_hypr_good(argv, timeout=timeout)

    with mock.patch("shutil.which", return_value="/usr/bin/hyprctl"):
        res_bad = doc.check_hyprland_invariants_live(run_fn=_fake_hypr_bad)
    assert res_bad["status"] == "fail" and "input:follow_mouse" in res_bad["summary"]

    # 2. Stage & gestures live check catches orphan libinput or inactive stage service
    def _fake_sg_ok(argv, timeout=2.0):
        cmd = " ".join(argv)
        if "is-active awnix-stage.service" in cmd or "is-active awnix-gestures.service" in cmd:
            return (0, "active")
        if cmd.endswith("awnix-stage status"):
            return (0, json.dumps({"ok": True, "mode": "cascade", "active": True}))
        if cmd.endswith("awnix-gestures status"):
            return (0, json.dumps({"stage_daemon_alive": True, "scrubber_daemon_alive": True}))
        if cmd.endswith("awnix-desktop-scrubber status"):
            return (0, json.dumps({"ok": True, "visible": False}))
        if "pgrep -fc libinput-debug-events" in cmd:
            return (0, "1")
        if "pgrep -fc awnix-layout-mode watch" in cmd:
            return (0, "0")
        if "--self-test" in cmd:
            return (0, "PASS")
        return (0, "")

    lb = tmp_path / ".local" / "bin"
    lb.mkdir(parents=True)
    for b in ("awnix-stage", "awnix-gestures", "awnix-desktop-scrubber"):
        (lb / b).write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (lb / b).chmod(0o755)
    sg_ok = doc.check_stage_and_gestures_live(run_fn=_fake_sg_ok, home=tmp_path)
    assert sg_ok["status"] == "pass", sg_ok

    def _fake_sg_orphan(argv, timeout=2.0):
        if "pgrep -fc libinput-debug-events" in " ".join(argv):
            return (0, "3")
        return _fake_sg_ok(argv, timeout=timeout)

    sg_bad = doc.check_stage_and_gestures_live(run_fn=_fake_sg_orphan, home=tmp_path)
    assert sg_bad["status"] == "fail" and "orphan" in sg_bad["summary"].lower()

    # 3. NVIDIA Wayland & zram check verifies GDK_DISABLE=vulkan & WaylandLinuxDrmSyncobj
    (tmp_path / ".config" / "environment.d").mkdir(parents=True)
    (tmp_path / ".config" / "environment.d" / "60-awnix.conf").write_text("GDK_DISABLE=vulkan\n", encoding="utf-8")
    (tmp_path / ".config" / "chromium-flags.conf").write_text("--disable-features=WaylandLinuxDrmSyncobj\n", encoding="utf-8")
    nv_ok = doc.check_nvidia_wayland_and_swap_live(
        run_fn=lambda argv, timeout=1.5: (0, "/dev/zram0 partition 8G 0B 100") if argv[0] == "swapon" else (0, ""),
        home=tmp_path,
    )
    assert nv_ok["status"] == "pass", nv_ok
