"""Regression tests for Wave 2C-1 Comms, Browser & Remote Obsidian DarkGlass polish and Proton Pass fix."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import inspect
import json
import re
import signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent
AAC_DIR = REPO_ROOT / "apps" / "aac-comms"

CANONICAL_PX_RADII = {"0px", "6px", "8px", "12px", "16px", "999px"}
BORDER_RADIUS_PX_RE = re.compile(r"border-radius\s*:\s*([^;}{]+)")


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _assert_canonical_radii(css_text: str, label: str) -> None:
    bad: list[str] = []
    for m in BORDER_RADIUS_PX_RE.finditer(css_text):
        raw_val = m.group(1).strip()
        for px in re.findall(r"\b\d+(?:\.\d+)?px\b", raw_val):
            if px not in CANONICAL_PX_RADII:
                bad.append(f"{px} in '{raw_val}'")
    assert not bad, f"{label} contains non-canonical border-radius values: {bad}"


def test_proton_pass_vaults_keyring_and_quota_errors_fail_soft_auth_required(tmp_path: Path, monkeypatch):
    ent = _load("awnix_ent_pass_polish_1", LINUX_DIR / "awnix_enterprise_stack.py")
    monkeypatch.setattr(ent, "_which_in", lambda name, _h: "/usr/bin/pass-cli" if name == "pass-cli" else "")
    captured_env: dict[str, str] = {}

    def fake_run(cmd, *, env=None, **_kw):
        if env:
            captured_env.update(env)
        return SimpleNamespace(
            returncode=1,
            stdout="",
            stderr=(
                "Error: Error creating client features\n\nCaused by:\n"
                "    0: Failed to get encryption key for database\n"
                "    1: Could not get local key from keyring\n"
                "    2: Error accessing keyring: Platform failure: QuotaExceeded\n"
            ),
        )

    monkeypatch.setattr(ent.subprocess, "run", fake_run)
    res = ent.proton_pass_vaults(home=tmp_path)
    assert res["ok"] is True
    assert res["authenticated"] is False
    assert res["auth_required"] is True
    assert res["vaults"] == []
    assert "Aither-Breakglass" in res["excluded_vaults"]
    assert "Caused by:" not in res["error"]
    assert captured_env.get("DISPLAY") == ""
    assert captured_env.get("WAYLAND_DISPLAY") == ""
    assert captured_env.get("GPG_TTY") == ""


def test_proton_pass_vaults_timeout_and_breakglass_exclusion(tmp_path: Path, monkeypatch):
    ent = _load("awnix_ent_pass_polish_2", LINUX_DIR / "awnix_enterprise_stack.py")
    monkeypatch.setattr(ent, "_which_in", lambda name, _h: "/usr/bin/pass-cli" if name == "pass-cli" else "")

    def fake_timeout(*_a, **_kw):
        raise subprocess.TimeoutExpired(cmd=["pass-cli"], timeout=6.0)

    monkeypatch.setattr(ent.subprocess, "run", fake_timeout)
    res_to = ent.proton_pass_vaults(home=tmp_path)
    assert res_to["ok"] is True and res_to["auth_required"] is True and res_to["vaults"] == []
    assert "Aither-Breakglass" in res_to["excluded_vaults"]

    payload = json.dumps(
        [
            {"name": "Personal", "share_id": "s1", "item_count": 12, "password": "MUST_NOT_LEAK"},
            {"name": "Aither-Breakglass", "share_id": "s2", "item_count": 3},
        ]
    )
    monkeypatch.setattr(
        ent.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout=payload, stderr=""),
    )
    res_ok = ent.proton_pass_vaults(home=tmp_path)
    assert res_ok["ok"] is True and res_ok["authenticated"] is True and res_ok["auth_required"] is False
    assert len(res_ok["vaults"]) == 1
    assert res_ok["vaults"][0]["name"] == "Personal"
    assert "password" not in res_ok["vaults"][0]
    assert "Aither-Breakglass" in res_ok["excluded_vaults"]


def test_proton_drive_list_handles_keyring_locked_honestly(tmp_path: Path, monkeypatch):
    ent = _load("awnix_ent_drive_polish", LINUX_DIR / "awnix_enterprise_stack.py")
    monkeypatch.setattr(ent, "_which_in", lambda name, _h: "/usr/bin/proton-drive" if name == "proton-drive" else "")
    monkeypatch.setattr(
        ent.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="Error accessing keyring: secret service locked",
        ),
    )
    res = ent.proton_drive_list(home=tmp_path)
    assert res["ok"] is True
    assert res["authenticated"] is False
    assert res["auth_required"] is True
    assert res["entries"] == []


def test_browser_and_proton_mail_launchers_syntax_and_recovery():
    for name in ("awnix-browser", "awnix-proton-mail"):
        p = LINUX_DIR / name
        chk = subprocess.run(["sh", "-n", str(p)], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, f"{name} sh -n failed: {chk.stderr}"
        text = p.read_text(encoding="utf-8")
        assert "MALLOC_ARENA_MAX" in text
        assert 'if [ -z "${WAYLAND_DISPLAY:-}" ]; then' in text
        assert 'if [ -z "${DISPLAY:-}" ]; then' in text

    pm_text = (LINUX_DIR / "awnix-proton-mail").read_text(encoding="utf-8")
    assert "Setting up Proton Mail" in pm_text
    assert "Installing verified Proton Mail desktop app" in pm_text


def test_browser_menu_obsidian_css_radii_and_live_gtk4_parse():
    bm = _load("awnix_bm_polish_mod", LINUX_DIR / "awnix-browser-menu")
    css_norm = bm.build_browser_menu_css(reduce_motion=False).decode("utf-8")
    css_red = bm.build_browser_menu_css(reduce_motion=True).decode("utf-8")

    for label, css in (("normal", css_norm), ("reduced", css_red)):
        _assert_canonical_radii(css, f"awnix-browser-menu ({label})")
        assert ":focus-visible" in css
        assert "inset 0 1px 0 rgba(255, 255, 255, 0.08)" in css
        assert "#64748B" not in css and "#64748b" not in css
        assert "transition: all" not in css
        assert "#F1F5F9" in css

    assert "cubic-bezier(0.22, 1, 0.36, 1)" in css_norm
    assert "transition: none;" in css_red

    # Live GTK4 Gtk.CssProvider validation (zero parse errors in both modes)
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    for label, raw in (("normal", css_norm.encode("utf-8")), ("reduced", css_red.encode("utf-8"))):
        errors: list[str] = []
        prov = Gtk.CssProvider()
        prov.connect("parsing-error", lambda _p, _sec, err: errors.append(err.message))
        prov.load_from_data(raw)
        assert not errors, f"GTK4 CSS parsing errors in awnix-browser-menu ({label}): {errors}"


def test_browser_menu_reduce_motion_toggle_pid_and_clean_hints(tmp_path: Path, monkeypatch):
    bm = _load("awnix_bm_polish_helpers", LINUX_DIR / "awnix-browser-menu")

    # 1. Reduced motion from desktop.json and env override
    monkeypatch.delenv("AWNIX_REDUCE_MOTION", raising=False)
    assert bm._is_reduce_motion_enabled(home=tmp_path) is False
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "desktop.json").write_text(json.dumps({"accessibility": {"reduce_motion": True}}), encoding="utf-8")
    assert bm._is_reduce_motion_enabled(home=tmp_path) is True
    monkeypatch.setenv("AWNIX_REDUCE_MOTION", "0")
    assert bm._is_reduce_motion_enabled(home=tmp_path) is False

    # 2. Clean hints (no raw chrome:// URLs or Apple glyphs in visible UI)
    for _sec, items in bm.MENU_SECTIONS:
        for it in items:
            assert "chrome://" not in it["hint"], f"raw chrome:// hint leaked on {it['id']}"
            assert "⌘" not in it["icon"] and "⌘" not in it["label"] and "⌘" not in it["hint"]

    # 3. PID toggle verifies /proc/<pid>/cmdline before SIGTERM
    pid_file = tmp_path / "bm.pid"
    proc_root = tmp_path / "proc"
    (proc_root / "4242").mkdir(parents=True)
    (proc_root / "4242" / "cmdline").write_bytes(b"python3\x00/home/user/.local/bin/awnix-browser-menu\x00")
    pid_file.write_text("4242", encoding="utf-8")
    killed: list[tuple[int, int]] = []
    assert bm.toggle_existing_browser_menu(pid_file, kill_fn=lambda p, s: killed.append((p, s)), proc_root=proc_root) is True
    assert killed == [(4242, int(signal.SIGTERM))]
    assert not pid_file.exists()

    # Reused PID pointing to unrelated process must NOT be signaled
    (proc_root / "5252").mkdir(parents=True)
    (proc_root / "5252" / "cmdline").write_bytes(b"/usr/bin/firefox\x00")
    pid_file.write_text("5252", encoding="utf-8")
    killed.clear()
    assert bm.toggle_existing_browser_menu(pid_file, kill_fn=lambda p, s: killed.append((p, s)), proc_root=proc_root) is False
    assert killed == []
    assert not pid_file.exists()

    # 4. Keyboard capture, Up/Down nav, blur dismiss, signal handlers wired
    src = (LINUX_DIR / "awnix-browser-menu").read_text(encoding="utf-8")
    for token in (
        "Gtk.PropagationPhase.CAPTURE",
        "notify::is-active",
        "Gdk.KEY_Down",
        "Gdk.KEY_Up",
        "Gdk.KEY_Escape",
        "GLib.unix_signal_add",
    ):
        assert token in src, f"awnix-browser-menu missing {token}"


def test_aac_pair_page_and_pwa_obsidian_darkglass_polish():
    aac = _load("awnix_aac_polish_mod", LINUX_DIR / "awnix-aac")
    pair_html = aac.build_pair_page("http://192.168.1.50:9470/", "http://127.0.0.1:9470/")

    _assert_canonical_radii(pair_html, "awnix-aac pair page")
    _assert_canonical_radii(aac._FALLBACK_WIN_CSS, "awnix-aac fallback win css")
    for token in (
        "Pair Any Phone or Tablet",
        "/api/qr.svg",
        "#07080B",
        "#0C0E13",
        "#141824",
        "#F1F5F9",
        "#38BDF8",
        "#34D399",
        "inset 0 1px 0 rgba(255, 255, 255, 0.08)",
        ":focus-visible",
        "prefers-reduced-motion: reduce",
        'data-reduce-motion="true"',
        "copy-url-btn",
        "<details",
    ):
        assert token in pair_html, f"pair page missing {token}"
    assert "-apple-system" not in pair_html

    manifest = json.loads((AAC_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["theme_color"].lower() == "#07080b"
    assert manifest["background_color"].lower() == "#07080b"

    idx_html = (AAC_DIR / "index.html").read_text(encoding="utf-8")
    _assert_canonical_radii(idx_html, "apps/aac-comms/index.html")
    for token in (
        'content="#07080b"',
        "--bg: #07080b;",
        "--surface: #0c0e13;",
        "--surface-2: #141824;",
        "--text: #f1f5f9;",
        "--speak-bg: #34d399;",
        'html[data-theme="soft-pastel"]',
        'html[data-theme="cvi-high-contrast"]',
        "--fk-pronoun-bg:",
        ":focus-visible",
        "prefers-reduced-motion: reduce",
        'html[data-reduce-motion="true"]',
        "cubic-bezier(0.22, 1, 0.36, 1)",
    ):
        assert token in idx_html, f"AAC index.html missing {token}"
    assert "-apple-system" not in idx_html

    app_js = (AAC_DIR / "aacApp.mjs").read_text(encoding="utf-8")
    assert "visibilitychange" in app_js
    assert 'document.visibilityState === "hidden"' in app_js
    assert 'e.key === "Escape"' in app_js
    assert "e.target === dom.caregiverModal" in app_js
    assert "e.target === dom.pinModal" in app_js


def test_remote_html_fallback_labels_and_lean_polling():
    rem = _load("awnix_remote_polish_mod", LINUX_DIR / "awnix-remote")

    _assert_canonical_radii(rem.REMOTE_HTML, "awnix-remote REMOTE_HTML")
    _assert_canonical_radii(rem._PHONE_TWIN_FALLBACK_HTML, "awnix-remote _PHONE_TWIN_FALLBACK_HTML")
    _assert_canonical_radii(rem._FALLBACK_WIN_CSS, "awnix-remote _FALLBACK_WIN_CSS")

    for token in (
        "#07080B",
        "#090B10",
        "#0C0E13",
        "#141824",
        "#F1F5F9",
        "#94A3B8",
        "#7B8BA1",
        "#38BDF8",
        "#34D399",
        "#F5A642",
        "#F87171",
        "cubic-bezier(0.22,1,0.36,1)",
        ":focus-visible",
        "prefers-reduced-motion:reduce",
        'data-reduce-motion="true"',
        "document.hidden",
        "visibilitychange",
        "syncStreamVisibility",
        "event.key==='Escape'",
        "screen-placeholder",
        "Connecting to live screen",
        "Stream offline",
        "retryStream()",
        "naturalWidth > 1",
        "flex-wrap:nowrap",
        "ws-group",
    ):
        assert token in rem.REMOTE_HTML, f"REMOTE_HTML missing {token}"

    assert "#screen{display:none;" in rem.REMOTE_HTML
    assert "#screen.is-live{display:block}" in rem.REMOTE_HTML
    assert 'data-stream-src="/stream.mjpeg?fps=4&q=70"' in rem.REMOTE_HTML
    assert "#64748B" not in rem.REMOTE_HTML
    assert "transition:all" not in rem.REMOTE_HTML.replace(" ", "")
    assert "(:47989)" not in rem.REMOTE_HTML
    assert "Open :8362" not in rem._PHONE_TWIN_FALLBACK_HTML
    assert "Open Phone Twin" in rem._PHONE_TWIN_FALLBACK_HTML
    assert ":focus-visible" in rem._PHONE_TWIN_FALLBACK_HTML

    # Default serve poll interval is >= 15s (lean idle)
    sig = inspect.signature(rem.serve)
    assert sig.parameters["mesh_poll_interval"].default >= 15.0

    # detect_remote_apps label has no raw (:9449) port spam
    with (
        mock.patch.object(rem, "detect_moonlight_cmd", return_value=None),
        mock.patch.object(rem, "detect_remmina_cmd", return_value=None),
        mock.patch.object(rem, "_flatpak_installed", return_value=False),
        mock.patch.object(rem, "_port_open", return_value=False),
        mock.patch.object(rem, "_detect_mesh_ip", return_value=""),
    ):
        apps = {a["id"]: a for a in rem.detect_remote_apps()}
    assert apps["awnix-remote"]["label"] == "Aither Remote Viewer"


def test_wave2c1_owned_files_hygiene_and_memory_guards():
    owned_files = [
        LINUX_DIR / "awnix-browser",
        LINUX_DIR / "awnix-browser-menu",
        LINUX_DIR / "awnix-proton-mail",
        LINUX_DIR / "awnix_enterprise_stack.py",
        LINUX_DIR / "awnix-aac",
        LINUX_DIR / "awnix-remote",
        *sorted(p for p in AAC_DIR.iterdir() if p.is_file()),
    ]
    for path in owned_files:
        raw = path.read_bytes()
        assert b"\r" not in raw, f"CRLF detected in {path}"
        text = raw.decode("utf-8")
        assert "Aether" not in text, f"'Aether' typo in {path}"
        assert "-apple-system" not in text, f"'-apple-system' in {path}"
        assert "SF Pro" not in text, f"'SF Pro' in {path}"
        assert "Spotlight" not in text, f"'Spotlight' in {path}"
        assert "⌘" not in text, f"Apple command glyph '⌘' in {path}"
        assert "/home/wzns" not in text, f"hardcoded /home/wzns in {path}"
        assert "/run/user/1000" not in text, f"hardcoded /run/user/1000 in {path}"

    for launcher in ("awnix-browser", "awnix-proton-mail", "awnix-browser-menu", "awnix-aac", "awnix-remote"):
        assert "MALLOC_ARENA_MAX" in (LINUX_DIR / launcher).read_text(encoding="utf-8"), f"{launcher} missing MALLOC_ARENA_MAX"
