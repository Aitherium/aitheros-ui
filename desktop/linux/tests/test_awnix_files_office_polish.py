"""Comprehensive polish & regression tests for AitherStrata Files, AitherOne Office, Clipboard & Capture HUD."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
AITHERONE_UI = LINUX_DIR / "aitherone-ui"

OWNED_FILES = [
    LINUX_DIR / "awnix-strata-files",
    LINUX_DIR / "awnix-strata-server",
    AITHERONE_UI / "one.html",
    AITHERONE_UI / "one.css",
    AITHERONE_UI / "one.js",
    AITHERONE_UI / "openaw-themes.css",
    AITHERONE_UI / "openaw-themes.js",
    LINUX_DIR / "awnix-aitherone",
    LINUX_DIR / "awnix-aitherone-server",
    LINUX_DIR / "awnix-clipboard",
    LINUX_DIR / "awnix-capture",
    LINUX_DIR / "awnix-screenshot",
    LINUX_DIR / "awnix_capture_settings.py",
]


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


def _make_fake_png(width: int = 320, height: int = 180) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        + b"\x00" * 32
    )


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


# ── 1. Brand, LF line endings & owner-leak hygiene ───────────────────────────


def test_owned_files_brand_spelling_lf_and_zero_owner_leaks():
    forbidden_owner = re.compile(
        r"(?:/home/wzns|/run/user/1000|\b(?:awnix0|dgx-spark|desktop-wsl|100\.64\.0\.[1-9])\b)",
        re.IGNORECASE,
    )
    aether_re = re.compile(r"\bAether\w*", re.IGNORECASE)
    for p in OWNED_FILES:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        text = raw.decode("utf-8")
        m_aether = aether_re.search(text)
        assert not m_aether, f"Misspelled 'Aether' ({m_aether.group(0)!r}) in {p}"
        m_owner = forbidden_owner.search(text)
        assert not m_owner, f"Owner leak ({m_owner.group(0)!r}) in {p}"


# ── 2. AitherStrata File Manager polish ──────────────────────────────────────


def test_strata_ui_tokens_navigation_keyboard_and_js_syntax():
    src = (LINUX_DIR / "awnix-strata-server").read_text(encoding="utf-8")
    assert "<title>AitherStrata — File Manager</title>" in src
    # Canonical Obsidian DarkGlass + backward-compat surface tokens
    for tok in ("#07080b", "#0c0e13", "#111214", "#16181c", "#38bdf8", ":focus-visible", "prefers-reduced-motion"):
        assert tok in src, f"Missing expected Strata token {tok!r}"
    # Forward navigation, keyboard nav, quick preview, search clear, peer count, NVMe bar
    for marker in (
        'id="btn-fwd"',
        "forwardHistory",
        'id="btn-search-clear"',
        'id="peers-count"',
        "ArrowDown",
        "ArrowUp",
        "Space",
        "st-mini-fill",
        "Clear Filter",
    ):
        assert marker in src, f"Missing expected Strata UX polish marker {marker!r}"
    # Verify inline <script> inside HTML_PAGE passes node --check
    srv = _load_mod("awnix_strata_server_polish_test", LINUX_DIR / "awnix-strata-server")
    scripts = re.findall(r"<script>(.*?)</script>", srv.HTML_PAGE, flags=re.S)
    assert scripts, "Expected inline script in awnix-strata-server HTML_PAGE"
    for i, sc in enumerate(scripts):
        _node_check_js(sc, f"awnix-strata-server HTML_PAGE script #{i}")


def test_strata_launcher_help_and_bash_syntax():
    launcher = LINUX_DIR / "awnix-strata-files"
    chk = subprocess.run(["bash", "-n", str(launcher)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, chk.stderr
    res = subprocess.run(["bash", str(launcher), "--help"], capture_output=True, text=True, check=False)
    assert res.returncode == 0
    assert "AitherStrata" in res.stdout


# ── 3. AitherOne Office Suite & theme parity ─────────────────────────────────


def test_aitherone_js_syntax_and_zero_undefined_set_active_tab():
    one_js = (AITHERONE_UI / "one.js").read_text(encoding="utf-8")
    themes_js = (AITHERONE_UI / "openaw-themes.js").read_text(encoding="utf-8")
    _node_check_js(one_js, "aitherone-ui/one.js")
    _node_check_js(themes_js, "aitherone-ui/openaw-themes.js")
    assert "setActiveTab(" not in one_js, "Undefined setActiveTab() ReferenceError must stay removed"
    assert 'activateTab("notebooks"' in one_js
    assert "setSaveState(" in one_js
    assert "setFocusMode(" in one_js
    assert "openaw:themechange" in one_js


def test_aitherone_theme_parity_and_default_obsidian_no_nixmas_hijack():
    themes_css = (AITHERONE_UI / "openaw-themes.css").read_text(encoding="utf-8")
    themes_js = (AITHERONE_UI / "openaw-themes.js").read_text(encoding="utf-8")
    # Daylight light theme defines complete semantic variables for readable contrast
    light_idx = themes_css.find('html[data-theme="light"]')
    assert light_idx >= 0
    light_block = themes_css[light_idx : light_idx + 2200]
    for var in ("--bg:", "--surface:", "--surface-2:", "--text:", "--muted:", "--border:", "--accent:", "--ok:", "--warn:", "--bad:"):
        assert var in light_block, f"Light theme missing semantic variable {var}"
    # Hearth uses canonical Obsidian base instead of muddy brown
    assert "#0D0907" not in themes_css
    # Default theme on AitherOne is Obsidian DarkGlass ("dark"), not December Nixmas hijack
    assert 'return "dark"' in themes_js


def test_aitherone_html_css_layout_fixes_and_no_raw_ports():
    one_html = (AITHERONE_UI / "one.html").read_text(encoding="utf-8")
    one_css = (AITHERONE_UI / "one.css").read_text(encoding="utf-8")
    # Preserve cache-busting query strings expected by existing tests
    assert '/one.css?v=20261226a' in one_html
    assert '/one.js?v=20261226a' in one_html
    # Layout fixes for hidden pill, non-inflating .one-col inputs, centered sidebar CTAs & bottom clearance
    assert "[hidden]" in one_css and "display: none !important" in one_css
    assert ".one-col > input" in one_css and "flex: 0 0 auto" in one_css
    assert ".one-col > button { justify-content: center" in one_css
    assert "padding: 16px 20px 72px" in one_css
    assert "\u275d" not in one_html, "Dingbat U+275D renders as tofu on Linux fonts; use crisp Quote label"
    assert ".one-tb-group" in one_css
    assert ".one-focus-mode" in one_css
    assert ":focus-visible" in one_css
    assert "prefers-reduced-motion" in one_css
    # Save indicators and focus mode buttons present in HTML
    for el_id in ('id="doc-save-state"', 'id="sheet-save-state"', 'id="deck-save-state"', 'id="btn-doc-focus"'):
        assert el_id in one_html
    # No raw localhost/mesh port numbers in visible HTML copy (allow tooltips/attributes only if needed, none in text nodes)
    visible_text = re.sub(r"<[^>]+>", " ", one_html)
    for raw_port in (":9445", ":8224", ":12345", ":8786", ":8765", ":8225"):
        assert raw_port not in visible_text, f"Raw port {raw_port} leaked into visible AitherOne UI copy"


def test_aitherone_launcher_and_server_bridge_js():
    launcher = LINUX_DIR / "awnix-aitherone"
    chk = subprocess.run(["bash", "-n", str(launcher)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, chk.stderr
    res = subprocess.run(["bash", str(launcher), "--help"], capture_output=True, text=True, check=False)
    assert res.returncode == 0
    assert "AitherOne" in res.stdout

    srv = _load_mod("awnix_aitherone_server_polish_test", LINUX_DIR / "awnix-aitherone-server")
    assert 'data-aitherone-desktop="unified-v2"' in srv.UNIFIED_HTML
    assert "#07080B" in srv.UNIFIED_HTML and "#0C0E13" in srv.UNIFIED_HTML
    visible_spine = re.sub(r"<script>.*?</script>|<style>.*?</style>|<[^>]+>", " ", srv.UNIFIED_HTML, flags=re.S)
    for raw_port in (":8224", ":10001", ":8150", ":8786"):
        assert raw_port not in visible_spine, f"Raw port {raw_port} leaked in /spine visible copy"
    _node_check_js(srv.LOCAL_BRIDGE_JS, "awnix-aitherone-server LOCAL_BRIDGE_JS")


# ── 4. Clipboard History bugfixes, instant search & GTK4 HUD ─────────────────


def test_clipboard_secret_guard_atomic_write_and_focus_warning(tmp_path: Path):
    cb = _load_mod("awnix_clipboard_polish_test", LINUX_DIR / "awnix-clipboard")
    dd = tmp_path / "data"
    marker = tmp_path / "secret-marker.json"
    # Previously raised NameError: _atomic_write_text is not defined!
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
    rid = cb.store_text(secret, data_dir=dd, secret_guard=True, secret_ttl=45, marker_path=marker)
    assert rid is None
    assert marker.is_file()
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600
    assert cb.list_history(data_dir=dd) == []

    notices = []
    msg = cb.check_focus_secret_warning(
        "discord",
        marker_path=marker,
        notify_fn=lambda title, body: notices.append((title, body)),
    )
    assert msg is not None and "GitHub token" in msg
    assert len(notices) == 1
    # Second focus on same window class is suppressed cleanly
    assert cb.check_focus_secret_warning("discord", marker_path=marker, notify_fn=lambda t, b: notices.append((t, b))) is None


def test_clipboard_multitoken_search_filters_paste_and_orphan_image_cleanup(tmp_path: Path):
    cb = _load_mod("awnix_clipboard_search_test", LINUX_DIR / "awnix-clipboard")
    dd = tmp_path / "data"

    id_url = cb.store_text("https://docs.aitherium.com/api/v2/guide", data_dir=dd, secret_guard=False)
    id_txt = cb.store_text("Quarterly roadmap notes\nLine two", data_dir=dd, secret_guard=False)
    assert id_url is not None and id_txt is not None
    cb.toggle_pin(id_url, data_dir=dd)

    # Managed clipboard image + external screenshot
    id_managed_img = cb.store_image_bytes(_make_fake_png(120, 80), label="clip-snip.png", data_dir=dd)
    assert id_managed_img is not None
    managed_files = list((dd / "clipboard-images").glob("clip-*.png"))
    assert len(managed_files) == 1

    ext_shot = tmp_path / "external-shot.png"
    ext_shot.write_bytes(_make_fake_png(640, 360))
    id_ext_img = cb.store_image_file(ext_shot, data_dir=dd)
    assert id_ext_img is not None

    # Multi-token search + metadata enrichment
    hits = cb.list_history(query="aitherium guide", data_dir=dd)
    assert len(hits) == 1 and hits[0]["id"] == id_url
    assert hits[0]["is_url"] is True
    assert hits[0]["char_count"] == len("https://docs.aitherium.com/api/v2/guide")
    assert hits[0]["age_label"]

    # Kind & pinned filters
    assert [r["id"] for r in cb.list_history(kind="url", data_dir=dd)] == [id_url]
    assert [r["id"] for r in cb.list_history(pinned_only=True, data_dir=dd)] == [id_url]
    assert len(cb.list_history(kind="image", data_dir=dd)) == 2
    txt_rows = cb.list_history(kind="text", data_dir=dd)
    assert any(r["id"] == id_txt and r["line_count"] == 2 for r in txt_rows)

    # Paste helper copies & returns structured response
    pasted = cb.paste_entry(id_txt, data_dir=dd, auto_paste=False, notify=False)
    assert pasted is not None and pasted["ok"] is True and pasted["copied"] is True

    # Deleting managed image unlinks orphan file; deleting external screenshot preserves original file
    assert cb.delete_entry(id_managed_img, data_dir=dd) is True
    assert not managed_files[0].exists(), "Managed orphan clipboard image should be removed on delete"
    assert cb.delete_entry(id_ext_img, data_dir=dd) is True
    assert ext_shot.is_file(), "External screenshot file must NEVER be unlinked by clipboard delete"


def test_clipboard_store_image_cli_accepts_positional_and_flag(tmp_path: Path):
    dd = tmp_path / "data"
    p1 = tmp_path / "pos.png"
    p2 = tmp_path / "flag.png"
    p1.write_bytes(_make_fake_png(100, 50))
    p2.write_bytes(_make_fake_png(200, 100))

    r1 = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix-clipboard"), "--data-dir", str(dd), "store-image", str(p1)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r1.returncode == 0, r1.stderr

    r2 = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix-clipboard"), "--data-dir", str(dd), "store-image", "--file", str(p2)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r2.returncode == 0, r2.stderr

    r_list = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix-clipboard"), "--data-dir", str(dd), "list", "--kind", "image", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_list.returncode == 0, r_list.stderr
    items = json.loads(r_list.stdout)
    assert len(items) == 2


def test_clipboard_hud_layershell_hygiene_and_css():
    src = (LINUX_DIR / "awnix-clipboard").read_text(encoding="utf-8")
    assert "libgtk4-layer-shell.so.0" in src
    assert src.index("libgtk4-layer-shell.so.0") < src.index("import gi")
    assert "EventSequenceState.CLAIMED" not in src
    assert "super().do_shutdown()" not in src
    cb = _load_mod("awnix_clipboard_css_test", LINUX_DIR / "awnix-clipboard")
    css = cb._build_clipboard_hud_css(cb._resolve_clipboard_darkglass()).decode("utf-8")
    assert ":focus-visible" in css
    assert "border-radius: 16px" in css
    assert "border-radius: 8px" in css
    # Live GTK4 CssProvider parse check (0 errors) when GTK4 bindings are present
    try:
        os.environ.setdefault("GDK_DISABLE", "vulkan")
        os.environ.setdefault("GSK_RENDERER", "cairo")
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk
    except Exception:
        return
    errors = []
    prov = Gtk.CssProvider()
    prov.connect("parsing-error", lambda _p, sec, err: errors.append(f"{sec.get_start_location().lines + 1}: {err.message}"))
    prov.load_from_data(css.encode("utf-8"))
    assert not errors, f"GTK4 CSS parse errors in awnix-clipboard HUD: {errors}"


# ── 5. Capture HUD, Screenshot Shim & Settings Schema Safety ─────────────────


def test_capture_hud_polish_shortcuts_clipboard_flag_and_meta(tmp_path: Path):
    src = (LINUX_DIR / "awnix-capture").read_text(encoding="utf-8")
    assert '[cb_bin, "store-image", "--file", str(pic_path)]' in src
    assert ".cap-sep" in src
    assert ".cap-hintbar" in src
    assert "_KEY_ACTION_MAP" in src
    assert "_TOOL_HINTS" in src

    cap = _load_mod("awnix_capture_polish_test", LINUX_DIR / "awnix-capture")
    th = cap._resolve_capture_darkglass(home=tmp_path)
    bar_css = cap._build_capture_bar_css(th).decode("utf-8")
    toast_css = cap._build_capture_toast_css(th).decode("utf-8")
    pop_css = cap._build_popover_css(th).decode("utf-8")
    for css in (bar_css, toast_css, pop_css):
        assert ":focus-visible" in css
        assert "140ms ease" in css
    assert "border-radius: 16px" in toast_css
    assert "border-radius: 12px" in bar_css

    shot = tmp_path / "sample.png"
    shot.write_bytes(_make_fake_png(1280, 720))
    meta = cap._format_capture_meta(shot)
    assert "1280×720" in meta and "KB" in meta


def test_screenshot_shim_help_and_translation():
    res = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix-screenshot"), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    assert "awnix-capture" in res.stdout
    mod = _load_mod("awnix_screenshot_polish_test", LINUX_DIR / "awnix-screenshot")
    assert mod.translate_args(["awnix-screenshot", "full"]) == ["screen"]
    assert mod.translate_args(["awnix-screenshot", "area"]) == ["region"]
    assert mod.translate_args(["awnix-screenshot", "text"]) == ["ocr"]


def test_capture_settings_schema_safety_corrupt_recovery_and_clamping(tmp_path: Path):
    cfg_mod = _load_mod("awnix_capture_settings_polish_test", LINUX_DIR / "awnix_capture_settings.py")
    sp = cfg_mod.settings_path(home=tmp_path)
    sp.parent.mkdir(parents=True, exist_ok=True)

    # 1. Corrupted JSON falls back cleanly to safe schema=2 defaults
    sp.write_text("{corrupt-json", encoding="utf-8")
    loaded = cfg_mod.load_capture_settings(home=tmp_path)
    assert loaded["schema"] == cfg_mod.SCHEMA_VERSION
    assert loaded["save_mode"] == "auto"
    assert loaded["replay_seconds"] == 30

    # 2. Future schema version (>2) is never downgraded on load or save
    sp.write_text(json.dumps({"schema": 5, "save_mode": "review", "future_flag": True, "replay_seconds": 9999}), encoding="utf-8")
    future = cfg_mod.load_capture_settings(home=tmp_path)
    assert future["schema"] == 5
    assert future["save_mode"] == "review"
    assert future["future_flag"] is True
    assert future["replay_seconds"] == 300

    saved = cfg_mod.save_capture_settings({"replay_seconds": 1, "fps": 120}, home=tmp_path)
    assert saved["schema"] == 5
    assert saved["replay_seconds"] == 5
    assert saved["fps"] == 120
    assert stat.S_IMODE(sp.stat().st_mode) == 0o600
    on_disk = json.loads(sp.read_text(encoding="utf-8"))
    assert on_disk["schema"] == 5 and on_disk["future_flag"] is True
