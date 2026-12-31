"""Polish & craft regression tests for awnix First-Boot OOBE and Native Hearth Desktop.

Covers Obsidian DarkGlass visual tokens, typography, keyboard & focus accessibility,
reduced-motion support, loading skeletons & error recovery, zero Apple clichés,
zero 'Aether' spelling errors, MSEC-002 safe two-step install hygiene, zero owner
leaks across OOBE/Hearth files, LF line endings, and JS/Python syntax checks.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import py_compile
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
OOBE_DIR = LINUX_DIR / "oobe-web"
HEARTH_DIR = LINUX_DIR / "hearth-web"

OWNED_TEXT_FILES = (
    OOBE_DIR / "index.html",
    OOBE_DIR / "oobe.css",
    OOBE_DIR / "oobe.js",
    LINUX_DIR / "awnix-oobe",
    HEARTH_DIR / "index.html",
    HEARTH_DIR / "hearth.css",
    HEARTH_DIR / "hearth.js",
    HEARTH_DIR / "hpc.html",
    HEARTH_DIR / "hpc.css",
    HEARTH_DIR / "hpc.js",
    LINUX_DIR / "awnix-hearth-desktop",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_oobe_obsidian_darkglass_tokens_motion_and_a11y() -> None:
    html = _read(OOBE_DIR / "index.html")
    css = _read(OOBE_DIR / "oobe.css")
    js = _read(OOBE_DIR / "oobe.js")
    host = _read(LINUX_DIR / "awnix-oobe")

    # Canonical Obsidian DarkGlass canvas & accents; zero SF Pro Display
    for token in ("#07080b", "#0c0e13", "#f1f5f9", "#94a3b8", "#f5a642", "#38bdf8", "#34d399"):
        assert token in css.lower(), f"Missing canonical Obsidian token {token} in oobe.css"
    assert "SF Pro Display" not in css
    assert "SF Pro Display" not in host

    # Progress hairline bar + keyboard hints + focusable modal cards
    assert 'id="oobe-progress-fill"' in html
    assert "kbd-cap" in html
    assert 'tabindex="-1"' in html

    # Directional slide/fade transitions + fluid cubic-bezier + reduced motion (both OS & data attr)
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in css
    assert "stageEnterForward" in css and "stageEnterBackward" in css
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert '[data-reduce-motion="true"]' in css
    assert ":focus-visible" in css

    # Compact Stage 4 side-by-side split & graceful offline path banner
    assert ".prefs-split" in css and "prefs-split" in js
    assert ".offline-banner" in css and "offline-banner" in js
    assert "btn-accent-soft" in css and "btn-accent-soft" in js

    # Instant keyboard navigation (ArrowLeft / ArrowRight / Enter / Escape)
    for key_token in ("ArrowRight", "ArrowLeft", "Escape", "Enter"):
        assert key_token in js, f"Missing keyboard navigation handler for {key_token} in oobe.js"

    # Strict DOM safety: zero unsafe HTML sinks in oobe.js
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in js, f"Unsafe DOM sink {sink!r} found in oobe.js"


def test_hearth_zero_apple_cliches_and_native_launcher_labels() -> None:
    html = _read(HEARTH_DIR / "index.html")
    css = _read(HEARTH_DIR / "hearth.css")

    # Zero macOS glyphs or Spotlight branding in user-facing HTML copy
    assert "⌘K" not in html
    assert "⌘" not in html
    assert "Ctrl+K" in html
    assert "Spotlight Launcher" not in html
    assert "Spotlight Search" not in html
    assert "Quick Launcher" in html or "Aither Launcher" in html
    assert "SF Pro Display" not in css

    # Preserve test-checked structural DOM IDs
    for dom_id in (
        "macos-menubar",
        "btn-spotlight-trigger",
        "spotlight-overlay",
        "spotlight-input",
        "spotlight-results",
        "btn-spotlight-close",
    ):
        assert f'id="{dom_id}"' in html


def test_hearth_motion_skeletons_error_recovery_and_fairies_footer() -> None:
    css = _read(HEARTH_DIR / "hearth.css")
    js = _read(HEARTH_DIR / "hearth.js")

    # Canonical WCAG AA+ dim/muted contrast & motion/radius tokens
    assert "--dg-muted: #7b8ba1;" in css
    assert "--ease-fluid: cubic-bezier(0.22, 1, 0.36, 1);" in css

    # FAIRIES bottom-right privacy caption anti-clipping rule
    assert 'body:not(.is-embedded)[data-shell="fairies"] .privacy-caption' in css

    # Reduced motion in CSS (OS media query + explicit Aither toggle) and JS canvas loop
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert '[data-reduce-motion="true"]' in css
    assert "isReducedMotion" in js
    assert "prefers-reduced-motion: reduce" in js

    # Loading skeletons & error recovery wired in CSS + JS
    for cls in (".dg-skeleton-card", ".dg-skeleton-line", ".dg-error-card", ".dg-retry-btn"):
        assert cls in css, f"Missing {cls} in hearth.css"
    assert "function buildSkeletonHtml(" in js
    assert "function buildErrorRecoveryHtml(" in js

    # DarkGlass dynamic theme stylesheet uses data attribute rather than orphan getElementById
    assert 'getElementById("dg-theme-css")' not in js
    assert 'link[data-dg-theme="1"]' in js

    # Canonical #23 radius scale {0, 6, 8, 12, 16, 999}px & zero legacy #6ea8fe across OOBE/Hearth/HPC CSS
    assert "#6ea8fe" not in css.lower()
    for css_path in (OOBE_DIR / "oobe.css", HEARTH_DIR / "hearth.css", HEARTH_DIR / "hpc.css"):
        text = _read(css_path)
        for lineno, line in enumerate(text.splitlines(), 1):
            if "border-radius:" not in line:
                continue
            px_vals = [float(x) for x in re.findall(r"\b(\d+(?:\.\d+)?)px\b", line)]
            bad = [v for v in px_vals if v not in (0.0, 6.0, 8.0, 12.0, 16.0, 999.0)]
            assert not bad, f"Non-canonical border-radius {bad} in {css_path.name}:{lineno}: {line.strip()}"


def test_hpc_obsidian_darkglass_skeletons_and_msec_002_hygiene() -> None:
    hpc_html = _read(HEARTH_DIR / "hpc.html")
    hpc_css = _read(HEARTH_DIR / "hpc.css")
    hpc_js = _read(HEARTH_DIR / "hpc.js")
    hearth_js = _read(HEARTH_DIR / "hearth.js")

    # Obsidian tokens + reduced motion + focus-visible + single-row desktop topbar
    assert "--bg: #07080b;" in hpc_css
    assert "--surface: #0c0e13;" in hpc_css
    assert "@media (prefers-reduced-motion: reduce)" in hpc_css
    assert '[data-reduce-motion="true"]' in hpc_css
    assert ":focus-visible" in hpc_css
    assert "hpc-skel-bar" in hpc_css and "renderTableSkeleton" in hpc_js
    assert "renderTableOffline" in hpc_js and "data-hpc-retry" in hpc_js
    assert "ArrowRight" in hpc_js and "ArrowLeft" in hpc_js

    # MSEC-002: zero curl | sh pipe-to-shell patterns; safe two-step download+run preserved
    pipe_rx = re.compile(r"curl\b[^\n]*\|\s*(?:ba)?sh\b")
    assert not pipe_rx.search(hpc_html), "Unsafe curl|sh command found in hpc.html"
    assert not pipe_rx.search(hearth_js), "Unsafe curl|sh command found in hearth.js"
    assert "curl -fsSL https://a30.sh/install -o aither-install.sh && sh aither-install.sh" in hearth_js
    assert "-o awzeal-install.sh && sh awzeal-install.sh" in hpc_html


def test_owned_files_brand_spelling_hygiene_and_lf_endings() -> None:
    owner_rx = re.compile(
        r"\b(?:100\.64\.0\.[1-9]|100\.64\.0\.x|awnix0|dgx-spark|desktop-wsl|wzns|garg0|tnt_garg|gargbot)\b",
        re.IGNORECASE,
    )
    aether_rx = re.compile(r"\bAether\b", re.IGNORECASE)

    for path in OWNED_TEXT_FILES:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF line endings found in {path.name}"
        text = raw.decode("utf-8")
        assert not aether_rx.search(text), f"Misspelled 'Aether' found in {path.name}"
        m = owner_rx.search(text)
        assert m is None, f"Owner leak {m.group(0)!r} found in {path.name}"
        assert "/home/wzns" not in text, f"Hardcoded home path in {path.name}"
        assert "/run/user/1000" not in text, f"Hardcoded runtime path in {path.name}"


def test_js_and_python_syntax_checks() -> None:
    for py_host in (LINUX_DIR / "awnix-oobe", LINUX_DIR / "awnix-hearth-desktop"):
        py_compile.compile(str(py_host), doraise=True)

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available in PATH")
    for js_file in (OOBE_DIR / "oobe.js", HEARTH_DIR / "hearth.js", HEARTH_DIR / "hpc.js"):
        res = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
        assert res.returncode == 0, f"node --check failed on {js_file.name}: {res.stderr}"


def _load_hearth_host(mod_name: str):
    path = LINUX_DIR / "awnix-hearth-desktop"
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_hearth_webkit_memory_limits_and_cache_model(tmp_path: Path, monkeypatch) -> None:
    """Verify Bottleneck #3: MALLOC_ARENA_MAX=2, DOCUMENT_VIEWER, MemoryPressureSettings (256-384 MiB), ON_DEMAND hw accel."""
    host_src = _read(LINUX_DIR / "awnix-hearth-desktop")
    assert 'os.environ.setdefault("MALLOC_ARENA_MAX", "2")' in host_src
    assert 'kwargs={"poll_interval": 1.0}' in host_src
    assert "GLib.timeout_add(1500, _watch_shell_theme)" not in host_src
    assert "GLib.timeout_add(2000, _watch_occlusion)" not in host_src

    monkeypatch.delenv("AWNIX_HEARTH_HW_ACCEL", raising=False)
    hd = _load_hearth_host("awnix_hearth_perf_webkit_test")
    assert 256 <= hd.HEARTH_WEBKIT_MEMORY_LIMIT_MB <= 384

    calls: dict[str, object] = {}

    class FakeMPS:
        @classmethod
        def new(cls):
            return cls()

        def set_memory_limit(self, v: int) -> None:
            calls["mem_limit"] = v

        def set_conservative_threshold(self, v: float) -> None:
            calls["conservative"] = v

        def set_strict_threshold(self, v: float) -> None:
            calls["strict"] = v

        def set_poll_interval(self, v: float) -> None:
            calls["poll_interval"] = v

    class FakeSession:
        def __init__(self, data_dir: str, cache_dir: str) -> None:
            calls["session_dirs"] = (data_dir, cache_dir)

        @classmethod
        def new(cls, data_dir: str, cache_dir: str):
            return cls(data_dir, cache_dir)

        def set_memory_pressure_settings(self, mps) -> None:
            calls["mps_attached"] = mps

    class FakeWebContext:
        def set_cache_model(self, model) -> None:
            calls["cache_model"] = model

        @classmethod
        def get_default(cls):
            return cls()

    class FakeSettings:
        def set_enable_javascript(self, v: bool) -> None:
            calls["js"] = v

        def set_enable_webgl(self, v: bool) -> None:
            calls["webgl"] = v

        def set_enable_smooth_scrolling(self, v: bool) -> None:
            calls["smooth"] = v

        def set_javascript_can_access_clipboard(self, v: bool) -> None:
            calls["clipboard"] = v

        def set_enable_page_cache(self, v: bool) -> None:
            calls["page_cache"] = v

        def set_enable_developer_extras(self, v: bool) -> None:
            calls["devtools"] = v

        def set_hardware_acceleration_policy(self, pol) -> None:
            calls["hw_accel"] = pol

    fake_webkit = SimpleNamespace(
        NetworkSession=FakeSession,
        MemoryPressureSettings=FakeMPS,
        WebContext=FakeWebContext,
        CacheModel=SimpleNamespace(DOCUMENT_VIEWER="DOCUMENT_VIEWER", WEB_BROWSER="WEB_BROWSER"),
        Settings=FakeSettings,
        HardwareAccelerationPolicy=SimpleNamespace(ON_DEMAND="ON_DEMAND", ALWAYS="ALWAYS", NEVER="NEVER"),
    )

    session, ctx, settings = hd._configure_hearth_webkit(fake_webkit, tmp_path / "data", tmp_path / "cache")
    assert session is not None and ctx is not None and settings is not None
    assert calls["cache_model"] == "DOCUMENT_VIEWER"
    assert isinstance(calls["mps_attached"], FakeMPS)
    assert 256 <= int(calls["mem_limit"]) <= 384
    assert calls["conservative"] == 0.55
    assert calls["strict"] == 0.80
    assert calls["poll_interval"] == 15.0
    assert calls["page_cache"] is False
    assert calls["hw_accel"] == "ON_DEMAND"
    assert calls["js"] is True and calls["webgl"] is True


def test_hearth_visibility_gating_occlusion_cache_and_socket2_watcher(tmp_path: Path, monkeypatch) -> None:
    """Verify visibility gating, stat-only theme signature, TTL occlusion cache, and Hyprland socket2 watcher."""
    hd = _load_hearth_host("awnix_hearth_perf_occ_test")

    # 1. Window visibility gating
    vis_win = SimpleNamespace(is_visible=lambda: True)
    hid_win = SimpleNamespace(is_visible=lambda: False)
    assert hd._is_window_active(vis_win, False) is True
    assert hd._is_window_active(vis_win, True) is False
    assert hd._is_window_active(hid_win, False) is False
    assert hd._is_window_active(None, False) is False

    # 2. Stat-only theme signature changes only when files actually change
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    sig0 = hd._stat_theme_sig(tmp_path)
    assert sig0 == ((0, 0), (0, 0))
    (cfg_dir / "desktop.json").write_text('{"ui_shell": "hearth"}\n', encoding="utf-8")
    sig1 = hd._stat_theme_sig(tmp_path)
    assert sig1 != sig0
    assert hd._stat_theme_sig(tmp_path) == sig1

    # 3. TTL occlusion cache avoids redundant Hyprland IPC calls
    ipc_calls = {"n": 0}
    occ_flag = {"full": False}

    def fake_hypr_json(args):
        ipc_calls["n"] += 1
        return {"id": 1, "windows": 1 if occ_flag["full"] else 0, "hasfullscreen": occ_flag["full"]}

    monkeypatch.setattr(hd, "_awnix_wm", SimpleNamespace(hypr_json=fake_hypr_json, list_clients=lambda: []))
    hd._invalidate_occlusion_cache()
    assert hd._is_desktop_occluded(use_cache=True, max_age_s=10.0) is False
    assert hd._is_desktop_occluded(use_cache=True, max_age_s=10.0) is False
    assert ipc_calls["n"] == 1
    occ_flag["full"] = True
    hd._invalidate_occlusion_cache()
    assert hd._is_desktop_occluded(use_cache=True, max_age_s=10.0) is True
    assert ipc_calls["n"] == 2

    # 4. Real AF_UNIX socket2 watcher reacts to Hyprland workspace/fullscreen events without polling
    sock_path = tmp_path / "hypr.socket2.sock"
    srv_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv_sock.bind(str(sock_path))
    srv_sock.listen(1)

    events_seen: list[bool] = []
    got_event = threading.Event()
    active_gate = {"on": True}

    def on_occ(val: bool) -> None:
        events_seen.append(val)
        if val is False:
            got_event.set()

    watcher = hd._HyprOcclusionWatcher(
        on_occ,
        is_active_fn=lambda: active_gate["on"],
        socket2_path_fn=lambda: sock_path,
        debounce_s=0.02,
    )
    try:
        watcher.start()
        srv_sock.settimeout(3.0)
        conn, _ = srv_sock.accept()
        try:
            # Wait briefly for initial probe (occ_flag["full"] is True)
            deadline = time.monotonic() + 2.0
            while not events_seen and time.monotonic() < deadline:
                time.sleep(0.02)
            assert watcher.is_connected is True
            assert events_seen and events_seen[-1] is True

            # Flip to unoccluded and emit Hyprland workspace switch on socket2
            occ_flag["full"] = False
            time.sleep(0.04)
            conn.sendall(b"workspace>>2\n")
            assert got_event.wait(timeout=2.5), "socket2 watcher did not dispatch unoccluded event"
            assert events_seen[-1] is False

            # Hidden/inactive gate suppresses probes completely
            active_gate["on"] = False
            before = ipc_calls["n"]
            watcher.trigger_probe(force=True)
            time.sleep(0.05)
            assert ipc_calls["n"] == before
        finally:
            conn.close()
    finally:
        watcher.stop()
        srv_sock.close()

