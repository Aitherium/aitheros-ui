"""Comprehensive Obsidian DarkGlass polish & hygiene tests for Wave 2C-1 Creative & Media Suite."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"

OWNED_FILES = [
    LINUX_DIR / "awnix-mission-control",
    LINUX_DIR / "awnix-mission-control-server",
    LINUX_DIR / "awnix-iris",
    LINUX_DIR / "awnix-eusyra-studio",
    LINUX_DIR / "awnix-studio",
    LINUX_DIR / "awnix_studio_native.py",
    LINUX_DIR / "awnix-media-director",
    LINUX_DIR / "awnix-media-viewer",
    LINUX_DIR / "awnix-record",
]

CSS_BEARING_FILES = [
    LINUX_DIR / "awnix-mission-control-server",
    LINUX_DIR / "awnix_studio_native.py",
    LINUX_DIR / "awnix-media-director",
    LINUX_DIR / "awnix-media-viewer",
    LINUX_DIR / "awnix-record",
]

STRICT_RADII = frozenset({"0", "0px", "6px", "8px", "12px", "16px", "999px", "9999px", "50%"})


def _load_mod(name: str, path: Path):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _node_check_js(js_source: str, label: str) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
        tf.write(js_source)
        tmp_path = Path(tf.name)
    try:
        res = subprocess.run([node, "--check", str(tmp_path)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"JS syntax error in {label}:\n{res.stderr}"
    finally:
        tmp_path.unlink(missing_ok=True)


def _check_gtk4_css(label: str, css_bytes: bytes) -> None:
    try:
        os.environ.setdefault("GDK_DISABLE", "vulkan")
        os.environ.setdefault("GSK_RENDERER", "cairo")
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk
    except Exception:
        pytest.skip("GTK4 bindings unavailable")
    errors = []
    prov = Gtk.CssProvider()
    prov.connect("parsing-error", lambda _p, sec, err: errors.append(f"L{sec.get_start_location().lines + 1}: {err.message}"))
    prov.load_from_data(css_bytes)
    assert not errors, f"GTK4 CSS parse errors in {label}: {errors}"


# ── 1. Global Hygiene, Brand, MALLOC_ARENA_MAX & Canonical Radii ─────────────


def test_creative_media_owned_files_hygiene_brand_and_malloc():
    owner_re = re.compile(
        r"(?:/home/wzns|/run/user/1000|\b(?:awnix0|dgx-spark|desktop-wsl|100\.64\.0\.[1-9])\b)",
        re.IGNORECASE,
    )
    aether_re = re.compile(r"\bAether\w*", re.IGNORECASE)
    apple_re = re.compile(r"(?:⌘|SF Pro|macOS|◎ Spotlight)", re.IGNORECASE)
    for p in OWNED_FILES:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF line endings in {p.name}"
        text = raw.decode("utf-8")
        assert not aether_re.search(text), f"Misspelled 'Aether' found in {p.name}"
        assert not owner_re.search(text), f"Owner leak found in {p.name}"
        assert not apple_re.search(text), f"Apple cliché found in {p.name}"
        assert "MALLOC_ARENA_MAX" in text, f"Missing MALLOC_ARENA_MAX=2 arena cap in {p.name}"


def test_creative_media_strict_canonical_radii_and_zero_legacy_hex():
    for p in CSS_BEARING_FILES:
        text = p.read_text(encoding="utf-8")
        odd = []
        for i, ln in enumerate(text.splitlines(), 1):
            for m in re.finditer(r"border-radius\s*:\s*([^;}\"']+)", ln):
                val = m.group(1).strip()
                if "var(" in val:
                    continue
                if any(tok.rstrip(",") not in STRICT_RADII for tok in val.split()):
                    odd.append(f"L{i}:{val}")
        assert not odd, f"Non-canonical border-radius in {p.name}: {odd[:10]}"
        for bad_hex in ("#111214", "#16181c", "#6ea8fe", "#c94a53", "#F472B6"):
            assert bad_hex not in text, f"Legacy hex {bad_hex} still present in {p.name}"


# ── 2. Mission Control Launcher & Server ─────────────────────────────────────


def test_mission_control_launcher_syntax_and_help():
    mc = LINUX_DIR / "awnix-mission-control"
    chk = subprocess.run(["bash", "-n", str(mc)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, chk.stderr
    res = subprocess.run(["bash", str(mc), "--help"], capture_output=True, text=True, check=False)
    assert res.returncode == 0
    assert "awnix-mission-control" in res.stdout


def test_mission_control_server_a11y_visibility_timers_and_clean_ports():
    src = (LINUX_DIR / "awnix-mission-control-server").read_text(encoding="utf-8")
    styles = re.findall(r"<style[^>]*>(.*?)</style>", src, flags=re.S)
    assert len(styles) >= 12
    for idx, css in enumerate(styles):
        assert ":focus-visible" in css, f"Mission Control <style> #{idx} missing :focus-visible"
        assert "prefers-reduced-motion" in css, f"Mission Control <style> #{idx} missing prefers-reduced-motion"
        assert 'data-reduce-motion="true"' in css, f"Mission Control <style> #{idx} missing [data-reduce-motion]"

    # Every setInterval poller must check document.hidden to avoid background CPU burn
    interval_lines = [ln.strip() for ln in src.splitlines() if "setInterval(" in ln]
    assert interval_lines, "Expected setInterval pollers in Mission Control"
    for ln in interval_lines:
        assert "document.hidden" in ln, f"Unguarded background setInterval found: {ln}"

    # Visible labels scrubbed of raw port noise
    for raw_label in (
        "LIVE SOC (:8240)",
        "Agents &amp; Spirits (:10001/chat)",
        "awsh-agent (:10001)",
        ">Iris :8786<",
        ">ComfyUI :8188<",
        ":8242 AitherModelForge",
    ):
        assert raw_label not in src, f"Raw port leak still visible in Mission Control: {raw_label}"


# ── 3. Iris, Eusyra & Native Studio Suite ────────────────────────────────────


def test_iris_eusyra_and_studio_launchers():
    for name in ("awnix-iris", "awnix-eusyra-studio"):
        p = LINUX_DIR / name
        chk = subprocess.run(["bash", "-n", str(p)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, chk.stderr
        res = subprocess.run(["bash", str(p), "--help"], capture_output=True, text=True, check=False)
        assert res.returncode == 0
        assert name in res.stdout

    st = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix-studio"), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert st.returncode == 0, st.stderr
    assert "PASS" in st.stdout


def test_native_studio_obsidian_ui_js_syntax_and_no_port_cards():
    mod = _load_mod("awnix_studio_native_polish_test", LINUX_DIR / "awnix_studio_native.py")
    html = mod.render_native_studio_html("")
    for tok in ("#07080b", "#0c0e13", "#38bdf8", ":focus-visible", "prefers-reduced-motion", 'data-reduce-motion="true"'):
        assert tok in html, f"Native Studio HTML missing {tok!r}"
    for leaked in ("Local Iris (:8786)", "ComfyUI (:8188)", "DarkMatter Town (:8797)", "local Iris (:8786)"):
        assert leaked not in html, f"Raw port leak in Native Studio UI: {leaked}"
    scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
    assert scripts
    for i, sc in enumerate(scripts):
        _node_check_js(sc, f"awnix_studio_native inline script #{i}")


# ── 4. Media Director, Media Viewer & Screen Recorder ────────────────────────


def test_media_director_obsidian_gtk4_css_and_reduced_motion():
    md = _load_mod("awnix_media_director_polish_test", LINUX_DIR / "awnix-media-director")
    css_norm = md.build_director_css(reduce_motion=False)
    css_red = md.build_director_css(reduce_motion=True)
    _check_gtk4_css("awnix-media-director normal", css_norm)
    _check_gtk4_css("awnix-media-director reduced", css_red)
    norm_s = css_norm.decode("utf-8")
    red_s = css_red.decode("utf-8")
    assert "#07080b" in norm_s and "#0c0e13" in norm_s and "#38bdf8" in norm_s
    assert ":focus-visible" in norm_s
    assert "transition:" in norm_s and "transition:" not in red_s


def test_media_viewer_obsidian_tokens_a11y_js_and_selftest():
    mv = _load_mod("awnix_media_viewer_polish_test", LINUX_DIR / "awnix-media-viewer")
    for sh in ("aitheros", "hearth", "uprizeos"):
        th = mv.default_theme_for_shell(sh)
        assert th["bg_deep"] == "#07080b"
        assert th["bg_surface"] == "#0c0e13"
        assert th["radius"] == 12
    html = mv.VIEWER_HTML
    assert ":focus-visible" in html
    assert "prefers-reduced-motion" in html
    assert 'data-reduce-motion="true"' in html
    assert "transition: all" not in html
    assert "◎ Focus Box" in html
    scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.S)
    assert scripts
    for i, sc in enumerate(scripts):
        _node_check_js(sc, f"awnix-media-viewer VIEWER_HTML script #{i}")


def test_record_obsidian_gtk4_css_reduced_motion_and_hearth_base(tmp_path: Path):
    rec = _load_mod("awnix_record_polish_test", LINUX_DIR / "awnix-record")
    dc_dir = tmp_path / ".config" / "awnix"
    dc_dir.mkdir(parents=True)
    (dc_dir / "desktop.json").write_text('{"ui_shell":"hearth"}', encoding="utf-8")
    th_hearth = rec.load_hud_theme(darkglass_path=tmp_path / "missing.json", desktop_path=dc_dir / "desktop.json")
    assert th_hearth["bg_deep"] == "#07080b"
    assert th_hearth["bg_surface"] == "#0c0e13"

    css_norm = rec.build_hud_css(th_hearth, reduce_motion=False)
    css_red = rec.build_hud_css(th_hearth, reduce_motion=True)
    _check_gtk4_css("awnix-record normal", css_norm.encode("utf-8"))
    _check_gtk4_css("awnix-record reduced", css_red.encode("utf-8"))
    assert ":focus-visible" in css_norm
    assert "border-radius: 16px" in css_norm
    assert "transition:" in css_norm and "transition:" not in css_red
