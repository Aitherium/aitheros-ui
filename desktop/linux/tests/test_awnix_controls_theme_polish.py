"""Polish & regression tests for awnix Control Center, System Settings, Power Menu, Theme Studio, and DarkGlass tokens."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
GTK_CSS = REPO_ROOT / "desktop" / "gtk" / "gtk-darkglass.css"
AWKIT_DIR = REPO_ROOT / "packages" / "awkit-theme"
TOKENS_DIR = REPO_ROOT / "tokens"

OWNED_TEXT_FILES = [
    LINUX_DIR / "awnix-control-center",
    LINUX_DIR / "awnix-settings",
    LINUX_DIR / "awnix-power",
    LINUX_DIR / "awnix-theme",
    LINUX_DIR / "awnix-theme-studio",
    GTK_CSS,
    AWKIT_DIR / "awkit-vars.css",
    AWKIT_DIR / "ThemeProvider.tsx",
    AWKIT_DIR / "package.json",
    TOKENS_DIR / "darkglass.css",
    TOKENS_DIR / "presets.json",
    TOKENS_DIR / "stratagems.json",
    TOKENS_DIR / "hotbar-manifest.json",
]

CANONICAL_RADII_PX = {0, 2, 3, 6, 8, 12, 16, 999}
DISALLOWED_SPRAWL_RADII_PX = {4, 5, 7, 9, 10, 11, 13, 14, 15, 18}


def _load_script(mod_name: str, path: Path) -> Any:
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _srgb_channel(byte_val: int) -> float:
    c = byte_val / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _relative_luminance(hex_color: str) -> float:
    h = hex_color.strip().lstrip("#")
    assert len(h) == 6, f"Expected 6-digit hex color, got {hex_color!r}"
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return 0.2126 * _srgb_channel(r) + 0.7152 * _srgb_channel(g) + 0.0722 * _srgb_channel(b)


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(fg_hex)
    l2 = _relative_luminance(bg_hex)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _extract_border_radii_px(css_text: str) -> List[int]:
    vals: List[int] = []
    for match in re.finditer(r"border-radius\s*:\s*([^;]+);", css_text, flags=re.IGNORECASE):
        raw = match.group(1)
        for px in re.findall(r"(\d+(?:\.\d+)?)px", raw):
            vals.append(int(round(float(px))))
    return vals


# =============================================================================
# 1. Shared Obsidian DarkGlass Tokens, Contrast, Hygiene & Brand Consistency
# =============================================================================


def test_obsidian_darkglass_palette_meets_wcag_aa_contrast():
    surfaces = ["#07080b", "#090b10", "#0c0e13", "#141824"]
    inks_and_accents = [
        "#f1f5f9",
        "#cbd5e1",
        "#94a3b8",
        "#7b8ba1",
        "#38bdf8",
        "#34d399",
        "#f5a642",
        "#f87171",
    ]
    for bg in surfaces:
        for fg in inks_and_accents:
            ratio = _contrast_ratio(fg, bg)
            assert ratio >= 4.5, f"WCAG AA contrast failure: {fg} on {bg} = {ratio:.2f}:1 (< 4.5:1)"


def test_owned_files_hygiene_branding_and_no_apple_cliches():
    forbidden_owner = ("/home/wzns", "/run/user/1000", "100.64.0.")
    apple_cliches = ("SF Pro Display", "SF Pro Text", "-apple-system", "BlinkMacSystemFont", "macos-")
    for path in OWNED_TEXT_FILES:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {path}"
        text = raw.decode("utf-8")
        assert "Aether" not in text and "aether" not in text, f"Forbidden 'Aether' spelling in {path}"
        for bad in forbidden_owner:
            assert bad not in text, f"Hardcoded host/owner leak {bad!r} in {path}"
        for cliche in apple_cliches:
            assert cliche not in text, f"Apple cliché {cliche!r} found in {path}"


def test_shared_gtk_and_web_tokens_unified_obsidian_darkglass():
    gtk_text = GTK_CSS.read_text(encoding="utf-8")
    awkit_vars = (AWKIT_DIR / "awkit-vars.css").read_text(encoding="utf-8")
    tokens_dg = (TOKENS_DIR / "darkglass.css").read_text(encoding="utf-8")
    theme_provider = (AWKIT_DIR / "ThemeProvider.tsx").read_text(encoding="utf-8")

    for label, css in (
        ("gtk-darkglass.css", gtk_text),
        ("awkit-vars.css", awkit_vars),
        ("tokens/darkglass.css", tokens_dg),
    ):
        low = css.lower()
        assert "#07080b" in low, f"{label} missing canonical Obsidian canvas #07080b"
        assert "#0c0e13" in low, f"{label} missing canonical Obsidian surface #0c0e13"
        assert "#38bdf8" in low, f"{label} missing canonical AitherOS accent #38bdf8"
        assert ":focus-visible" in low or "--focus-ring" in low, f"{label} missing visible focus ring"
        assert "cubic-bezier(0.22, 1, 0.36, 1)" in low, f"{label} missing fluid easing curve"
        bad_radii = [r for r in _extract_border_radii_px(css) if r in DISALLOWED_SPRAWL_RADII_PX]
        assert not bad_radii, f"{label} has non-canonical border radii: {bad_radii}"

    # Web token stylesheets must guard both OS and user reduced-motion preferences
    for label, css in (("awkit-vars.css", awkit_vars), ("tokens/darkglass.css", tokens_dg)):
        assert "prefers-reduced-motion: reduce" in css, f"{label} missing prefers-reduced-motion guard"
        assert 'data-reduce-motion="true"' in css, f"{label} missing [data-reduce-motion='true'] guard"

    # ThemeProvider supports safe reset-to-defaults
    assert "clearThemeOverrides" in theme_provider
    assert "resetPaletteColors" in theme_provider
    assert "#07080b" in theme_provider.lower()

    # Token JSON files stay valid and preserve tier branding
    presets = json.loads((TOKENS_DIR / "presets.json").read_text(encoding="utf-8"))
    assert presets["presets"]["obsidian"]["bg"] == "#07080b"
    assert presets["presets"]["obsidian"]["accent"] == "#38bdf8"
    assert presets["presets"]["hearth"]["accent"] == "#f4a261"
    assert presets["presets"]["uprizeos"]["accent"] == "#10b981"
    assert "fairies" in presets["presets"]

    stratagems = json.loads((TOKENS_DIR / "stratagems.json").read_text(encoding="utf-8"))
    assert "(:10001)" not in json.dumps(stratagems)
    json.loads((TOKENS_DIR / "hotbar-manifest.json").read_text(encoding="utf-8"))


# =============================================================================
# 2. Quick Control Center (desktop/linux/awnix-control-center)
# =============================================================================


def test_control_center_quick_tiles_calm_dnd_and_gpu_posture(tmp_path):
    cc = _load_script("awnix_cc_polish_mod", LINUX_DIR / "awnix-control-center")
    rt_dir = tmp_path / "rt"
    rt_dir.mkdir()

    # Calm Mode fallback when awnix-calm binary is unavailable (rc=127)
    calls: List[List[str]] = []

    def fail_runner(cmd: List[str], timeout: float = 3.0) -> Tuple[int, str]:
        calls.append(cmd)
        return (127, "command not found")

    res_on = cc.toggle_calm_mode(True, rt_dir=rt_dir, home=tmp_path, runner=fail_runner)
    assert res_on["ok"] is True
    assert res_on["enabled"] is True
    assert res_on.get("fallback") is True
    assert cc.read_calm_mode_state(rt_dir=rt_dir, home=tmp_path)["enabled"] is True

    res_off = cc.toggle_calm_mode(False, rt_dir=rt_dir, home=tmp_path, runner=fail_runner)
    assert res_off["ok"] is True
    assert res_off["enabled"] is False
    assert cc.read_calm_mode_state(rt_dir=rt_dir, home=tmp_path)["enabled"] is False

    # Do Not Disturb persists state cleanly and toggles back
    dnd_on = cc.toggle_dnd_mode(True, home=tmp_path, runner=fail_runner, notify_daemon=False)
    assert dnd_on["ok"] is True
    assert dnd_on["dnd"] is True
    assert cc.read_dnd_state(home=tmp_path)["dnd"] is True

    dnd_off = cc.toggle_dnd_mode(False, home=tmp_path, runner=fail_runner, notify_daemon=False)
    assert dnd_off["ok"] is True
    assert dnd_off["dnd"] is False
    assert cc.read_dnd_state(home=tmp_path)["dnd"] is False

    # GPU Posture cycles deterministically through all 4 postures
    seen_postures: List[str] = []
    for _ in range(4):
        step = cc.cycle_gpu_posture(home=tmp_path, runner=fail_runner)
        assert step["ok"] is True
        seen_postures.append(step["posture"])
    assert seen_postures == ["creator", "quiet", "heavy-moe", "fleet-multi"]


def test_control_center_audio_brightness_graceful_fallback_and_coalesced_slider(tmp_path, monkeypatch):
    cc = _load_script("awnix_cc_polish_mod", LINUX_DIR / "awnix-control-center")

    # Backlight detector ignores asus_screenpad-only directories gracefully
    bl_dir = tmp_path / "backlight"
    (bl_dir / "asus_screenpad").mkdir(parents=True)
    (bl_dir / "asus_screenpad" / "brightness").write_text("50\n", encoding="utf-8")
    (bl_dir / "asus_screenpad" / "max_brightness").write_text("100\n", encoding="utf-8")
    monkeypatch.setattr(cc.shutil, "which", lambda name: f"/usr/bin/{name}")
    backends_no_bl = cc.detect_control_backends(backlight_dir=bl_dir)
    assert backends_no_bl["brightness"] is False

    (bl_dir / "intel_backlight").mkdir(parents=True)
    (bl_dir / "intel_backlight" / "brightness").write_text("500\n", encoding="utf-8")
    (bl_dir / "intel_backlight" / "max_brightness").write_text("1000\n", encoding="utf-8")
    backends_with_bl = cc.detect_control_backends(backlight_dir=bl_dir)
    assert backends_with_bl["brightness"] is True

    # Volume falls back from wpctl -> pactl, and fails gracefully when neither exists
    def pactl_only(cmd: List[str], timeout: float = 2.0) -> Tuple[int, str]:
        if cmd[0] == "wpctl":
            return (127, "not found")
        if cmd[0] == "pactl":
            return (0, "")
        return (127, "not found")

    vol_fb = cc.apply_audio_volume("@DEFAULT_AUDIO_SINK@", 72, runner=pactl_only)
    assert vol_fb["ok"] is True
    assert vol_fb["backend"] == "pactl"
    assert vol_fb["value"] == 72

    def no_backends(cmd: List[str], timeout: float = 2.0) -> Tuple[int, str]:
        return (127, "missing")

    vol_unavail = cc.apply_audio_volume("@DEFAULT_AUDIO_SINK@", 50, runner=no_backends)
    assert vol_unavail["ok"] is False
    assert "unavailable" in vol_unavail["detail"].lower()

    mute_unavail = cc.toggle_audio_mute("@DEFAULT_AUDIO_SINK@", runner=no_backends)
    assert mute_unavail["ok"] is False
    assert "unavailable" in mute_unavail["detail"].lower()

    # Brightness clamps safely and reports unavailable cleanly
    br_cmds: List[List[str]] = []

    def br_ok(cmd: List[str], timeout: float = 2.0) -> Tuple[int, str]:
        br_cmds.append(cmd)
        return (0, "")

    br_res = cc.apply_display_brightness(1, runner=br_ok)
    assert br_res["ok"] is True
    assert br_res["value"] == 5  # Clamped to safe minimum 5%
    assert br_cmds and br_cmds[0][-1] == "5%"

    br_miss = cc.apply_display_brightness(60, runner=no_backends)
    assert br_miss["ok"] is False
    assert "unavailable" in br_miss["detail"].lower()

    # CoalescedActionDispatcher collapses rapid slider bursts and delivers final value
    delivered: List[int] = []
    done_ev = threading.Event()

    def record(val: int) -> None:
        delivered.append(val)
        if val == 99:
            done_ev.set()

    disp = cc.CoalescedActionDispatcher(interval_s=0.02)
    try:
        for v in range(1, 100):
            disp.submit("vol", record, v)
        assert done_ev.wait(timeout=2.0), f"Final slider value 99 not delivered; got {delivered}"
        assert delivered[-1] == 99
        assert len(delivered) < 25, f"Expected coalescing of 99 bursts, got {len(delivered)} calls"
    finally:
        disp.close()


def test_control_center_css_radii_focus_and_plain_english_ui():
    cc = _load_script("awnix_cc_polish_mod", LINUX_DIR / "awnix-control-center")
    css = cc.build_css(cc.resolve_theme_and_brand(home=Path("/nonexistent-empty-home"))).decode("utf-8")

    assert "window * {" not in css, "Blanket window * outline wipe must not exist"
    assert ":focus-visible" in css
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in css
    assert "border-top: 2px solid rgba(56, 189, 248" in css
    bad_radii = [r for r in _extract_border_radii_px(css) if r in DISALLOWED_SPRAWL_RADII_PX]
    assert not bad_radii, f"Non-canonical border radii in Control Center CSS: {bad_radii}"

    src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    for required in (
        "Calm Mode",
        "Do Not Disturb",
        "GPU Posture",
        "cc-quick-grid",
        "cc-toast",
        "CoalescedActionDispatcher",
    ):
        assert required in src, f"Missing expected Control Center polish feature {required!r}"
    for leaked_cli in (
        "awnix-remote assist-request --ttl 15m",
        "awnix-rpc.service (:50054)",
        "(:47931)",
        "(:47989)",
        "(:47990)",
        "EventSequenceState.CLAIMED",
    ):
        assert leaked_cli not in src, f"Raw CLI/port/buggy token leaked in Control Center: {leaked_cli!r}"
    # Zero raw :port numbers in UI labels/tooltips
    for idx, ln in enumerate(src.splitlines(), 1):
        assert not re.search(r"(?:label=|set_text|set_tooltip_text|title=).{0,80}:\d{4,5}", ln), (
            f"Raw port leaked in Control Center UI at line {idx}: {ln.strip()}"
        )


# =============================================================================
# 3. System Settings (desktop/linux/awnix-settings)
# =============================================================================


def test_settings_sections_plain_english_and_safe_reset_to_defaults(tmp_path):
    st = _load_script("awnix_settings_polish_mod", LINUX_DIR / "awnix-settings")

    assert len(st.SETTINGS_SECTIONS) == 8
    assert st.normalize_settings_section("care") == "care"
    assert st.normalize_settings_section("calm") == "care"
    assert st.normalize_settings_section("theme") == "appearance"
    assert st.normalize_settings_section("audio") == "display"
    assert st.normalize_settings_section("wifi") == "network"
    assert st.normalize_settings_section("battery") == "power"
    assert st.normalize_settings_section("security") == "privacy"
    assert st.normalize_settings_section("aither") == "workspace"
    assert st.normalize_settings_section("updates") == "updates"
    assert st.normalize_settings_section("awpack") == "updates"
    assert st.normalize_settings_section("unknown-section") == "care"

    # Plain-English descriptions: no raw CLI flags or port numbers
    for key, desc in st.SETTINGS_DESCRIPTIONS.items():
        assert "--" not in desc, f"Raw CLI flag in settings description {key}: {desc}"
        assert not re.search(r":\d{4,5}", desc), f"Raw port in settings description {key}: {desc}"

    # Dry-run must not write files
    dry = st.reset_settings_to_defaults("all", home=tmp_path, dry_run=True, live_reload=False)
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert len(dry["changes"]) >= 10
    assert not (tmp_path / ".config").exists()

    # Live reset preserves auth.json & workspace.json while resetting prefs
    auth_p = tmp_path / ".aither" / "auth.json"
    ws_p = tmp_path / ".aither" / "workspace.json"
    auth_p.parent.mkdir(parents=True)
    auth_p.write_text('{"access_token":"secret-keep"}\n', encoding="utf-8")
    ws_p.write_text('{"org":"keep-org"}\n', encoding="utf-8")

    st.write_reduce_motion(True, home=tmp_path, apply_live=False)
    assert st.read_reduce_motion(home=tmp_path) is True

    applied = st.reset_settings_to_defaults("all", home=tmp_path, dry_run=False, live_reload=False)
    assert applied["ok"] is True
    assert st.read_reduce_motion(home=tmp_path) is False
    assert json.loads(auth_p.read_text(encoding="utf-8"))["access_token"] == "secret-keep"
    assert json.loads(ws_p.read_text(encoding="utf-8"))["org"] == "keep-org"

    # CSS tokens, canonical radii & focus rings
    css = st.build_settings_css(st.resolve_settings_theme(home=tmp_path)).decode("utf-8")
    assert "#07080b" in css.lower()
    assert ":focus-visible" in css
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in css
    bad_radii = [r for r in _extract_border_radii_px(css) if r in DISALLOWED_SPRAWL_RADII_PX]
    assert not bad_radii, f"Non-canonical border radii in Settings CSS: {bad_radii}"

    # CLI flags work cleanly
    res_self = subprocess.run([sys.executable, str(LINUX_DIR / "awnix-settings"), "--self-test"], capture_output=True, text=True, timeout=10)
    assert res_self.returncode == 0, res_self.stderr
    res_dry = subprocess.run([sys.executable, str(LINUX_DIR / "awnix-settings"), "--reset-defaults", "--dry-run"], capture_output=True, text=True, timeout=10)
    assert res_dry.returncode == 0, res_dry.stderr
    parsed = json.loads(res_dry.stdout)
    assert parsed["ok"] is True and parsed["dry_run"] is True


# =============================================================================
# 4. Theme Studio & awnix-theme (desktop/linux/awnix-theme*)
# =============================================================================


def test_theme_cli_and_studio_plain_english_reset_and_css():
    th = _load_script("awnix_theme_cli_polish_mod", LINUX_DIR / "awnix-theme")
    assert th.translate_args(["reset"]) == ["apply", "aitherium-obsidian"]
    assert th.translate_args(["default"]) == ["apply", "aitherium-obsidian"]
    assert th.translate_args(["list"]) == ["list"]

    ts = _load_script("awnix_theme_studio_polish_mod", LINUX_DIR / "awnix-theme-studio")
    themes = ts.load_themes()
    assert len(themes) >= 12
    for item in themes:
        tid = item["id"]
        desc = ts.theme_plain_description(tid)
        assert desc and len(desc) >= 6
        assert tid not in desc, f"Raw slug {tid!r} leaked into plain description: {desc!r}"

    studio_css = ts.build_studio_css("#38BDF8").decode("utf-8")
    assert "rgba(7, 8, 11" in studio_css.lower()
    assert "#0c0e13" in studio_css.lower()
    assert ":focus-visible" in studio_css
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in studio_css
    bad_studio = [r for r in _extract_border_radii_px(studio_css) if r in DISALLOWED_SPRAWL_RADII_PX]
    assert not bad_studio, f"Non-canonical border radii in Theme Studio CSS: {bad_studio}"

    obsidian = next(t for t in themes if t["id"] == "aitherium-obsidian")
    dg_css = ts.render_darkglass_css(obsidian, themes)
    assert "prefers-reduced-motion: reduce" in dg_css
    assert 'data-reduce-motion="true"' in dg_css
    assert "--radius-lg: 16px" in dg_css

    gtk_css = ts.render_gtk_css(obsidian)
    assert ":focus-visible" in gtk_css
    bad_gtk = [r for r in _extract_border_radii_px(gtk_css) if r in DISALLOWED_SPRAWL_RADII_PX]
    assert not bad_gtk, f"Non-canonical border radii in rendered GTK CSS: {bad_gtk}"

    studio_src = (LINUX_DIR / "awnix-theme-studio").read_text(encoding="utf-8")
    assert "Reset Default" in studio_src
    assert "EventSequenceState.CLAIMED" not in studio_src


# =============================================================================
# 5. Power Menu & Power Settings (desktop/linux/awnix-power)
# =============================================================================


def test_power_menu_backdrop_dismiss_css_and_plain_english_labels():
    pw = _load_script("awnix_power_polish_mod", LINUX_DIR / "awnix-power")

    # Backdrop dismiss geometry
    bounds = (100.0, 80.0, 460.0, 420.0)
    assert pw.should_backdrop_dismiss(250.0, 200.0, bounds) is False
    assert pw.should_backdrop_dismiss(100.0, 80.0, bounds) is False
    assert pw.should_backdrop_dismiss(560.0, 500.0, bounds) is False
    assert pw.should_backdrop_dismiss(40.0, 200.0, bounds) is True
    assert pw.should_backdrop_dismiss(700.0, 200.0, bounds) is True
    assert pw.should_backdrop_dismiss(250.0, 20.0, bounds) is True
    assert pw.should_backdrop_dismiss(250.0, 600.0, bounds) is True
    assert pw.should_backdrop_dismiss(10.0, 10.0, None) is False
    assert pw.should_backdrop_dismiss(10.0, 10.0, (0.0, 0.0, 0.0, 100.0)) is False

    # Plain-English dropdown maps cover every valid key
    for k in pw.VALID_POWER_BUTTON_ACTIONS:
        assert k in pw.POWER_BUTTON_LABELS and "--" not in pw.POWER_BUTTON_LABELS[k]
    for k in pw.VALID_POWER_LONG_ACTIONS:
        assert k in pw.POWER_LONG_LABELS and "--" not in pw.POWER_LONG_LABELS[k]
    for k in pw.VALID_LID_ACTIONS:
        assert k in pw.LID_ACTION_LABELS and "--" not in pw.LID_ACTION_LABELS[k]

    # Obsidian CSS tokens, AA+ footer ink, canonical radii, focus rings
    css = pw.build_obsidian_css().decode("utf-8")
    assert ".power-backdrop" in css
    assert ":focus-visible" in css
    assert "#7B8BA1" in css
    assert "#64748B" not in css.upper()
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in css
    bad_radii = [r for r in _extract_border_radii_px(css) if r in DISALLOWED_SPRAWL_RADII_PX]
    assert not bad_radii, f"Non-canonical border radii in Power CSS: {bad_radii}"

    # Source checks for outside-click dismiss, 2-step restart confirmation, Reset Defaults, no raw CLI jargon in UI
    src = (LINUX_DIR / "awnix-power").read_text(encoding="utf-8")
    ui_idx = src.index("def _run_power_menu(")
    ui_src = src[ui_idx:]
    assert "Confirm Restart" in ui_src
    assert "Confirm Power Off" in ui_src
    assert "Reset Defaults" in ui_src
    assert "should_backdrop_dismiss(x, y, bounds)" in ui_src
    assert "EventSequenceState.CLAIMED" not in src
    for raw_jargon in (
        "Immediate swaylock",
        "via systemd-inhibit",
        "ethtool magic",
        "iw phy0 wowlan",
        "50-awnix-wol.link",
        "Screen Off (DPMS)",
    ):
        assert raw_jargon not in ui_src, f"Raw technical jargon still exposed in Power UI: {raw_jargon!r}"


def test_all_gtk4_stylesheets_parse_with_zero_errors():
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    cc = _load_script("awnix_cc_polish_mod", LINUX_DIR / "awnix-control-center")
    st = _load_script("awnix_settings_polish_mod", LINUX_DIR / "awnix-settings")
    ts = _load_script("awnix_theme_studio_polish_mod", LINUX_DIR / "awnix-theme-studio")
    pw = _load_script("awnix_power_polish_mod", LINUX_DIR / "awnix-power")

    sheets = [
        ("gtk-darkglass.css", GTK_CSS.read_bytes()),
        ("awnix-control-center", cc.build_css(cc.resolve_theme_and_brand(home=Path("/nonexistent-empty-home")))),
        ("awnix-settings", st.build_settings_css(st.resolve_settings_theme(home=Path("/nonexistent-empty-home")))),
        ("awnix-theme-studio", ts.build_studio_css("#38BDF8")),
        ("render_gtk_css", ts.render_gtk_css(ts.load_themes()[0]).encode("utf-8")),
        ("awnix-power", pw.build_obsidian_css()),
    ]
    for label, css_bytes in sheets:
        errs: List[str] = []
        prov = Gtk.CssProvider()
        prov.connect("parsing-error", lambda _p, sec, err: errs.append(f"{sec.to_string()}: {err.message}"))
        if hasattr(prov, "load_from_string"):
            prov.load_from_string(css_bytes.decode("utf-8"))
        else:
            prov.load_from_data(css_bytes)
        assert not errs, f"GTK4 CSS parse errors in {label}: {errs}"


# =============================================================================
# 6. Idle Performance & Zero Hidden Polling (Control Center Daemon)
# =============================================================================


def test_telemetry_cache_pauses_when_hidden_and_refreshes_immediately_on_show():
    cc = _load_script("awnix_cc_polish_mod", LINUX_DIR / "awnix-control-center")
    lock = threading.Lock()
    probes = [0]
    ev_first = threading.Event()
    ev_show = threading.Event()
    ev_second_visible = threading.Event()

    def fake_probe():
        with lock:
            probes[0] += 1
            n = probes[0]
        if n >= 1:
            ev_first.set()
        if n >= 2:
            ev_show.set()
        if n >= 3:
            ev_second_visible.set()
        return {"probe_n": n, "updated_at": time.time()}

    # Pause-when-hidden mode: 1 startup warmup, then 0 forks while hidden
    cache = cc.TelemetryCache(
        interval_s=0.05,
        hidden_interval_s=60.0,
        initially_visible=False,
        pause_when_hidden=True,
        warmup_on_start=True,
        probe=fake_probe,
    )
    cache.start()
    try:
        assert ev_first.wait(timeout=1.0), "Startup warmup probe did not run"
        time.sleep(0.25)  # 5x active interval while hidden
        with lock:
            hidden_count = probes[0]
        assert hidden_count == 1, f"Expected 0 background probes while hidden, got {hidden_count - 1} extra"

        # Summon/show triggers an immediate fresh refresh and active polling
        t0 = time.monotonic()
        cache.set_visible(True, refresh=True)
        assert ev_show.wait(timeout=0.5), "Immediate refresh on summon/show did not trigger"
        assert (time.monotonic() - t0) < 0.35, "Summon refresh latency too high"
        assert ev_second_visible.wait(timeout=1.0), "Active polling did not continue while visible"

        # Hiding stops polling immediately
        cache.set_visible(False, refresh=False)
        time.sleep(0.08)
        with lock:
            after_hide = probes[0]
        time.sleep(0.25)
        with lock:
            later_hidden = probes[0]
        assert later_hidden == after_hide, f"Expected 0 probes after hide, saw {later_hidden - after_hide}"
    finally:
        cache.stop()

    # Backoff mode (pause_when_hidden=False): backs off to hidden_interval_s (60s) when hidden
    backoff_probes = [0]
    ev_b1 = threading.Event()
    ev_b2 = threading.Event()

    def backoff_probe():
        backoff_probes[0] += 1
        if backoff_probes[0] >= 1:
            ev_b1.set()
        if backoff_probes[0] >= 2:
            ev_b2.set()
        return {"n": backoff_probes[0]}

    cache_b = cc.TelemetryCache(
        interval_s=0.05,
        hidden_interval_s=60.0,
        initially_visible=False,
        pause_when_hidden=False,
        warmup_on_start=True,
        probe=backoff_probe,
    )
    cache_b.start()
    try:
        assert ev_b1.wait(timeout=1.0)
        time.sleep(0.22)
        assert backoff_probes[0] == 1, f"Hidden backoff failed: ran {backoff_probes[0]} probes in 0.22s"
        cache_b.set_visible(True, refresh=True)
        assert ev_b2.wait(timeout=0.5), "Backoff cache failed to wake on show"
    finally:
        cache_b.stop()


def test_support_countdown_controller_zero_idle_wakeups():
    cc = _load_script("awnix_cc_polish_mod", LINUX_DIR / "awnix-control-center")
    added: List[Tuple[int, int, Any]] = []
    removed: List[int] = []
    next_id = [100]
    tick_returns = [True]

    def fake_add(sec: int, cb: Any) -> int:
        next_id[0] += 1
        tid = next_id[0]
        added.append((tid, sec, cb))
        return tid

    def fake_remove(tid: int) -> None:
        removed.append(tid)

    ctrl = cc.SupportCountdownController(fake_add, fake_remove, lambda: tick_returns[0], interval_s=1)

    # Idle / hidden / wrong-tab states must NEVER register a 1s timer
    assert ctrl.sync(visible=False, active_tab="wifi", support_active=True) is False
    assert ctrl.sync(visible=True, active_tab="audio", support_active=True) is False
    assert ctrl.sync(visible=True, active_tab="wifi", support_active=False) is False
    assert not added and not ctrl.is_running

    # Active support on visible Wi-Fi tab starts exactly one 1s timer
    assert ctrl.sync(visible=True, active_tab="wifi", support_active=True) is True
    assert ctrl.sync(visible=True, active_tab="wifi", support_active=True) is True
    assert len(added) == 1 and ctrl.is_running

    # Tick returning True keeps running; returning False auto-stops cleanly
    cb = added[0][2]
    assert cb() is True and ctrl.is_running
    tick_returns[0] = False
    assert cb() is False and not ctrl.is_running

    # Re-arming and hiding explicitly removes the GLib timer source
    tick_returns[0] = True
    assert ctrl.sync(visible=True, active_tab="wifi", support_active=True) is True
    assert len(added) == 2 and ctrl.is_running
    assert ctrl.sync(visible=False, active_tab="wifi", support_active=True) is False
    assert not ctrl.is_running and removed == [added[1][0]]

    # Source contract: no unconditional 1s support timer, visibility-aware TelemetryCache & select()-based socket server
    src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    assert "GLib.timeout_add_seconds(1, _tick_support_countdown)" not in src
    assert "SupportCountdownController(" in src
    assert "hidden_interval_s=60.0" in src
    assert "pause_when_hidden=True" in src
    assert "cache.set_visible(True, refresh=True)" in src
    assert "select.select(" in src


def test_control_center_socket_server_zero_poll_wakeup_and_fast_stop(tmp_path):
    cc = _load_script("awnix_cc_polish_mod", LINUX_DIR / "awnix-control-center")
    sock_path = tmp_path / "cc-perf.sock"
    srv = cc.ControlCenterSocketServer(lambda _a, _t, ack: ack.set() if ack else None, sock_path=sock_path)
    srv.start()
    try:
        ok, dt_ms = cc.send_daemon_command("ping", sock_path=sock_path, timeout=0.5)
        assert ok is True and dt_ms < 50.0
    finally:
        t0 = time.monotonic()
        srv.stop()
        assert (time.monotonic() - t0) < 0.25, "Socket server stop() blocked unexpectedly"
        assert srv._wake_r is None and srv._wake_w is None
