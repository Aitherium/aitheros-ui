"""Tests for easy Display Resolution / UI Size controls & universal desktop right-click context menu."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

LINUX_DIR = Path(__file__).resolve().parent.parent
CC_BIN = LINUX_DIR / "awnix-control-center"
SETTINGS_BIN = LINUX_DIR / "awnix-settings"
PALETTE_BIN = LINUX_DIR / "awnix-palette"
HEARTH_JS = LINUX_DIR / "hearth-web" / "hearth.js"
HEARTH_DESKTOP_BIN = LINUX_DIR / "awnix-hearth-desktop"

# Exact MODE_RE enforced by /usr/bin/awnix-display
AWNIX_DISPLAY_MODE_RE = re.compile(r"^(?:preferred|\d{3,5}x\d{3,5}(?:@\d+(?:\.\d+)?)?)$")


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_build_display_set_cmd_uses_named_flags_and_normalizes_modes():
    cc = _load_mod("awnix_cc_display_cmd_test", CC_BIN)

    cmd = cc.build_display_set_cmd(
        "eDP-1",
        "2560x1600@165.00Hz",
        1.5,
        which_fn=lambda n: "/usr/bin/awnix-display" if n == "awnix-display" else None,
    )
    assert cmd == ["/usr/bin/awnix-display", "set", "--monitor", "eDP-1", "--mode", "2560x1600@165", "--scale", "1.5"]
    assert "--monitor" in cmd and "--mode" in cmd and "--scale" in cmd
    assert AWNIX_DISPLAY_MODE_RE.match(cmd[cmd.index("--mode") + 1])

    # Decimal refresh rates preserve fractional precision without trailing "Hz"
    assert cc.normalize_display_mode("2560x1600@59.95Hz") == "2560x1600@59.95"
    assert cc.normalize_display_mode("1920x1200@60.00Hz") == "1920x1200@60"
    assert cc.normalize_display_mode("") == "preferred"
    assert cc.normalize_display_mode("preferred") == "preferred"

    # Graceful fallback to hyprctl ONLY when awnix-display is missing
    fb_cmd = cc.build_display_set_cmd("HDMI-A-1", "3840x2160@60.00Hz", 2.0, which_fn=lambda _n: None)
    assert fb_cmd == ["hyprctl", "keyword", "monitor", "HDMI-A-1,3840x2160@60,auto,2"]

    # Source must never contain the old broken positional invocation
    src = CC_BIN.read_text(encoding="utf-8")
    assert '["awnix-display", "set", _mn' not in src


def test_ui_size_presets_and_logical_resolution_previews():
    cc = _load_mod("awnix_cc_display_presets_test", CC_BIN)

    by_id = {p["id"]: p for p in cc.DISPLAY_SIZE_PRESETS}
    expected = [
        ("xl", "Extra Large", "200%", 2.0, False, (1280, 800)),
        ("large", "Large", "175%", 1.75, False, (1463, 914)),
        ("comfortable", "Comfortable", "150%", 1.5, True, (1707, 1067)),
        ("crisp", "Crisp", "133%", 1.33, False, (1920, 1200)),
        ("compact", "Compact", "125%", 1.25, False, (2048, 1280)),
        ("native", "Native", "100%", 1.0, False, (2560, 1600)),
    ]
    assert len(cc.DISPLAY_SIZE_PRESETS) == len(expected)
    for pid, lbl, pct, sc, rec, exp_res in expected:
        p = by_id[pid]
        assert p["label"] == lbl
        assert p["pct"] == pct
        assert abs(float(p["scale"]) - sc) < 0.001
        assert bool(p["recommended"]) is rec
        assert cc.compute_logical_resolution(2560, 1600, sc) == exp_res
        cap_main, cap_sub = cc.format_ui_size_preset_caption(p, 2560, 1600)
        assert lbl in cap_main and pct in cap_main
        assert f"{exp_res[0]}×{exp_res[1]}" in cap_sub
        if rec:
            assert "Recommended" in cap_sub

    assert cc.format_display_mode_label("2560x1600@165.00Hz") == "2560 × 1600 · 165 Hz"
    assert cc.format_display_mode_label("preferred") == "Preferred (Auto)"


def test_parse_hypr_monitors_exposes_deduped_available_modes_and_logical_size():
    cc = _load_mod("awnix_cc_parse_mons_test", CC_BIN)

    raw = json.dumps([
        {
            "name": "eDP-1",
            "description": "Internal OLED 2560x1600",
            "width": 2560,
            "height": 1600,
            "refreshRate": 165.0,
            "scale": 1.33,
            "focused": True,
            "availableModes": [
                "2560x1600@165.00Hz",
                "2560x1600@165.00Hz",
                "2560x1600@60.00Hz",
                "1920x1200@165.00Hz",
                "1920x1080@165.00Hz",
                "1680x1050@165.00Hz",
                "1440x900@165.00Hz",
                "1280x800@165.00Hz",
            ],
        }
    ])
    mons = cc.parse_hypr_monitors(raw)
    assert len(mons) == 1
    m = mons[0]
    assert m["name"] == "eDP-1"
    assert m["scale"] == 1.33
    assert m["logical_width"] == 1920 and m["logical_height"] == 1200
    assert m["current_mode"] == "2560x1600@165"
    assert m["available_modes"] == [
        "2560x1600@165",
        "2560x1600@60",
        "1920x1200@165",
        "1920x1080@165",
        "1680x1050@165",
        "1440x900@165",
        "1280x800@165",
    ]
    for mode_spec in m["available_modes"]:
        assert AWNIX_DISPLAY_MODE_RE.match(mode_spec), f"Invalid mode spec: {mode_spec}"


def test_desktop_context_menu_contract_items_and_coordinate_clamping():
    cc = _load_mod("awnix_cc_ctx_menu_test", CC_BIN)

    # Layer.BACKGROUND / KeyboardMode.NONE click-catcher contract
    assert cc.DESKTOP_BACKDROP_CONTRACT["namespace"] == "awnix-desktop-backdrop"
    assert cc.DESKTOP_BACKDROP_CONTRACT["layer"] == "BACKGROUND"
    assert cc.DESKTOP_BACKDROP_CONTRACT["keyboard_mode"] == "NONE"
    assert cc.DESKTOP_BACKDROP_CONTRACT["exclusive_zone"] == -1
    assert set(cc.DESKTOP_BACKDROP_CONTRACT["anchors"]) == {"TOP", "BOTTOM", "LEFT", "RIGHT"}

    assert cc.DESKTOP_CTX_MENU_CONTRACT["namespace"] == "awnix-desktop-ctx-menu"
    assert cc.DESKTOP_CTX_MENU_CONTRACT["layer"] == "OVERLAY"
    assert cc.DESKTOP_CTX_MENU_CONTRACT["keyboard_mode"] == "ON_DEMAND"

    # Coordinate clamping keeps menu clear of top bar and monitor edges
    assert cc.clamp_context_menu_pos(0, 0, 296, 560, 1920, 1200) == (10, 36)
    cx_r, cy_r = cc.clamp_context_menu_pos(1910, 1190, 296, 560, 1920, 1200)
    assert cx_r == 1920 - 296 - 10
    assert cy_r == 1200 - 560 - 10
    cx_mid, cy_mid = cc.clamp_context_menu_pos(420, 310, 296, 560, 1920, 1200)
    assert (cx_mid, cy_mid) == (420, 310)
    # Also safe on small 200%-scaled 1280x800 screen
    cx_sm, cy_sm = cc.clamp_context_menu_pos(1250, 790, 296, 560, 1280, 800)
    assert 10 <= cx_sm <= 1280 - 296 - 10
    assert 36 <= cy_sm <= 800 - 560 - 10

    spec = cc.build_desktop_context_menu_spec(
        [{"name": "eDP-1", "width": 2560, "height": 1600, "scale": 1.33, "focused": True, "current_mode": "2560x1600@165"}],
        active_mode="zen",
        which_fn=lambda n: "/usr/bin/awnix-display" if n == "awnix-display" else None,
    )
    # Quick UI Size row
    sz_labels = [s["label"] for s in spec["ui_size_row"]]
    assert sz_labels == ["Larger (175%)", "Comfortable (150%)", "Crisp (133%)"]
    for s in spec["ui_size_row"]:
        assert s["cmd"][:3] == ["/usr/bin/awnix-display", "set", "--monitor"]
        assert "--mode" in s["cmd"] and "--scale" in s["cmd"]
    assert spec["ui_size_row"][2]["active"] is True
    assert spec["display_dialog"]["cmd"] == ["/usr/bin/awnix-display", "dialog"]

    # All required action items present with real commands
    all_items = {it["id"]: it for sec in spec["sections"] for it in sec["items"]}
    expected_cmds = {
        "terminal": ("awdesk", "terminal"),
        "browser": ("awnix-open-browser",),
        "files": ("awnix-strata-files",),
        "palette": ("awnix-palette",),
        "overview": ("awnix-desktop-scrubber", "toggle"),
        "show-all": ("awnix-stage", "restore-all"),
        "stage-toggle": ("awnix-stage", "toggle"),
        "screenshot": ("awnix-capture", "bar"),
        "theme-studio": ("awnix-theme-studio",),
        "control-center": ("awnix-control-center", "--show"),
        "settings": ("awnix-settings",),
    }
    for iid, tokens in expected_cmds.items():
        assert iid in all_items, f"Missing desktop context menu item: {iid}"
        joined = " ".join(all_items[iid]["cmd"])
        for tok in tokens:
            assert tok in joined, f"Expected {tok!r} in {iid} cmd {joined!r}"

    # All 5 OS modes present and active mode highlighted
    mode_ids = [m["id"] for m in spec["os_modes_row"]]
    assert mode_ids == ["hearth", "aitheros", "uprizeos", "fairies", "zen"]
    assert [m["id"] for m in spec["os_modes_row"] if m["active"]] == ["zen"]

    # Daemon mode source wires Layer.BACKGROUND + KeyboardMode.NONE + awnix-desktop-backdrop
    src = CC_BIN.read_text(encoding="utf-8")
    assert "LayerShell.set_namespace(bw, DESKTOP_BACKDROP_NAMESPACE)" in src
    assert "LayerShell.set_layer(bw, LayerShell.Layer.BACKGROUND)" in src
    assert "LayerShell.set_keyboard_mode(bw, LayerShell.KeyboardMode.NONE)" in src
    assert "LayerShell.set_exclusive_zone(bw, -1)" in src


def test_palette_display_scale_verbs_and_settings_display_card():
    pal = _load_mod("awnix_palette_display_scale_test", PALETTE_BIN)
    by_id = {it["id"]: it for it in pal.QUICK_CONTROLS}
    for cid, title_sub, cmd_sub in (
        ("ctrl-display-dialog", "Display Resolution & UI Scale", "awnix-display dialog"),
        ("ctrl-display-scale-150", "Make Screen Larger (150%)", "awnix-display set --scale 1.5"),
        ("ctrl-display-scale-175", "Make Screen Extra Large (175%)", "awnix-display set --scale 1.75"),
        ("ctrl-display-scale-133", "Make Screen Compact (133%)", "awnix-display set --scale 1.33"),
    ):
        assert cid in by_id, f"Missing QUICK_CONTROLS entry {cid}"
        assert title_sub in by_id[cid]["title"]
        assert cmd_sub in by_id[cid]["cmd"]

    # Searching "bigger", "resolution", and "scale" surfaces the new controls
    for q in ("bigger", "resolution", "scale"):
        hits = {r["id"] for r in pal.headless_search(q)}
        assert hits & {"ctrl-display-dialog", "ctrl-display-scale-150", "ctrl-display-scale-175", "ctrl-display-scale-133"}, (
            f"Query {q!r} returned no display scale verbs: {hits}"
        )

    # awnix-settings display tab contains Display Resolution & UI Size card + awnix-display dialog button
    st_src = SETTINGS_BIN.read_text(encoding="utf-8")
    assert "Display Resolution & UI Size" in st_src
    assert "Open Full Display Settings…" in st_src
    assert "cc.apply_display_mode_and_scale" in st_src
    assert "DISPLAY_SIZE_PRESETS" in st_src


def test_hearth_js_and_hearth_desktop_wire_display_menu_item_and_hygiene():
    js_src = HEARTH_JS.read_text(encoding="utf-8")
    assert 'data-ctx="display"' in js_src
    assert "Display &amp; Screen Size…" in js_src
    assert 'invokeNativeAction("app.open", { app: "display" })' in js_src

    chk_js = subprocess.run(["node", "--check", str(HEARTH_JS)], capture_output=True, text=True, check=False)
    assert chk_js.returncode == 0, chk_js.stderr

    hd = _load_mod("awnix_hearth_desktop_display_test", HEARTH_DESKTOP_BIN)
    argv = hd.resolve_hearth_action("app.open", {"app": "display"})
    assert argv is not None and len(argv) == 2
    assert argv[0].endswith("awnix-display") and argv[1] == "dialog"

    # Self-tests + LF-only + zero owner/typo leaks across all 5 files
    owner_home_token = "/home/" + "wz" + "ns"
    for p in (CC_BIN, SETTINGS_BIN, PALETTE_BIN, HEARTH_JS, HEARTH_DESKTOP_BIN):
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {p.name}"
        txt = raw.decode("utf-8")
        assert owner_home_token not in txt, f"Owner path leak in {p.name}"
        if p != HEARTH_JS:
            assert ("ae" + "ther") not in txt.lower(), f"Typo in {p.name}"

    for script in (CC_BIN, SETTINGS_BIN, PALETTE_BIN):
        res = subprocess.run([sys.executable, str(script), "--self-test"], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"{script.name} --self-test failed:\n{res.stdout}\n{res.stderr}"
