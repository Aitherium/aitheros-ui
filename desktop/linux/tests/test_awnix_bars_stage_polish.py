"""Quality, visual token, GTK CSS, Pango, Stage Manager & Hyprland polish tests for awnix bars & stage."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
AWKIT_HYPR_CONF = REPO_ROOT / "packages" / "awkit-shell" / "linux" / "70-awkit-unified-shell.conf"
MOTION_HYPR_CONF = LINUX_DIR / "hypr-conf.d" / "90-awnix-obsidian-motion.conf"
TABS_HYPR_CONF = LINUX_DIR / "hypr-conf.d" / "88-awnix-terminal-tabs.conf"


def _load_script(mod_name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _strip_css_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _gtk_parse_css(version: str, css_bytes: bytes) -> List[str]:
    """Validate CSS live via GTK3 or GTK4 Gtk.CssProvider in an isolated subprocess."""
    code = (
        "import sys, gi\n"
        f"gi.require_version('Gtk', {version!r})\n"
        "from gi.repository import Gtk\n"
        "p = Gtk.CssProvider()\n"
        "errs = []\n"
        "def on_err(_p, sec, err):\n"
        "    loc = sec.get_start_location().lines + 1 if hasattr(sec, 'get_start_location') else sec.get_start_line() + 1\n"
        "    errs.append(f'L{loc}: {err.message}')\n"
        "p.connect('parsing-error', on_err)\n"
        "p.load_from_data(sys.stdin.buffer.read())\n"
        "import json; print(json.dumps(errs))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        input=css_bytes,
        capture_output=True,
        check=False,
        timeout=10,
    )
    if proc.returncode != 0:
        pytest.skip(f"GTK {version} unavailable in test environment: {proc.stderr.decode('utf-8', errors='ignore')}")
    return json.loads(proc.stdout.decode("utf-8").strip() or "[]")


# ── 1. Live GTK3 & GTK4 CSS Validation + Obsidian DarkGlass Tokens ───────────


def test_waybar_css_variants_parse_cleanly_in_gtk3_and_enforce_obsidian_tokens():
    bs = _load_script("bars_sync_css_polish_test", "awnix-bars-sync")
    css_targets = {
        "waybar.css": (LINUX_DIR / "waybar.css").read_bytes(),
        "waybar-unified.css": (LINUX_DIR / "waybar-unified.css").read_bytes(),
        "waybar-taskbar.css": (LINUX_DIR / "waybar-taskbar.css").read_bytes(),
        "fallback-hearth.css": bs._fallback_hearth_waybar_css().encode("utf-8"),
    }
    for name, raw in css_targets.items():
        errs = _gtk_parse_css("3.0", raw)
        assert errs == [], f"GTK3 CSS parse errors in {name}: {errs}"

    uni_css = (LINUX_DIR / "waybar-unified.css").read_text(encoding="utf-8")
    dual_css = (LINUX_DIR / "waybar.css").read_text(encoding="utf-8")
    task_css = (LINUX_DIR / "waybar-taskbar.css").read_text(encoding="utf-8")

    # No active selector renders hot-pink #F472B6 on waybar-unified.css; #custom-menu uses Obsidian #38bdf8
    uni_no_comments = _strip_css_comments(uni_css)
    assert "#F472B6" not in uni_no_comments and "#f472b6" not in uni_no_comments
    assert re.search(r"#custom-menu\s*\{[^}]*color:\s*#38bdf8", uni_no_comments, re.I)

    # Smooth 150ms cubic-bezier(0.22, 1, 0.36, 1) easing across all 3 variants
    for label, txt in (("waybar-unified.css", uni_css), ("waybar.css", dual_css), ("waybar-taskbar.css", task_css)):
        assert "150ms cubic-bezier(0.22, 1, 0.36, 1)" in txt, f"Missing fluid 150ms easing in {label}"
        assert "rgba(12, 14, 19, 0.96)" in txt, f"Missing Obsidian DarkGlass tooltip surface in {label}"
        assert "border-radius: 8px;" in txt, f"Missing canonical 8px tooltip radius in {label}"
        assert "SF Pro" not in txt

    # De-noised idle telemetry pills (borderless ghost by default; tinted border only on active/warn/crit)
    for label, txt in (("waybar-unified.css", uni_no_comments), ("waybar.css", _strip_css_comments(dual_css))):
        m = re.search(r"#custom-calm,\s*#custom-trio,\s*#custom-sysops,\s*#custom-device,\s*#custom-awdive\s*\{([^}]+)\}", txt)
        assert m is not None, f"Missing grouped right telemetry rule in {label}"
        block = m.group(1)
        assert "background: transparent;" in block, f"Right telemetry pills must be ghost-transparent when idle in {label}"
        assert "border: 1px solid transparent;" in block, f"Right telemetry pills must omit idle box borders in {label}"

    # Drop harsh dashed + italic styling on minimized pills
    for label, txt in (("waybar-unified.css", uni_no_comments), ("waybar-taskbar.css", _strip_css_comments(task_css))):
        assert "dashed" not in txt, f"Harsh dashed border found in {label}"
        assert "font-style: italic" not in txt, f"Harsh italic minimized styling found in {label}"


def test_stage_strip_css_parses_cleanly_in_gtk4_with_reduced_motion_and_zero_apple_cliches():
    st = _load_script("stage_css_polish_test", "awnix-stage")

    default_css = st.build_stage_css(accent="#38BDF8", reduced_motion=False)
    hearth_css = st.build_stage_css(accent="#F5A642", reduced_motion=False)
    reduced_css = st.build_stage_css(accent="#38BDF8", reduced_motion=True)

    for label, blob in (("default", default_css), ("hearth", hearth_css), ("reduced", reduced_css)):
        errs = _gtk_parse_css("4.0", blob)
        assert errs == [], f"GTK4 CSS parse errors in stage {label}: {errs}"

    default_txt = default_css.decode("utf-8")
    assert "cubic-bezier(0.22, 1, 0.36, 1)" in default_txt
    assert ":focus-visible" in default_txt
    assert "dashed" not in default_txt
    assert "#F472B6" not in default_txt and "#f472b6" not in default_txt
    assert "#F87171" in default_txt
    assert "#F5A642" in default_txt
    assert "#34D399" in default_txt

    hearth_txt = hearth_css.decode("utf-8")
    assert "#F5A642" in hearth_txt and "rgba(245, 166, 66," in hearth_txt

    reduced_txt = reduced_css.decode("utf-8")
    assert "transition: none;" in reduced_txt
    assert "cubic-bezier(" not in reduced_txt

    # Zero Apple traffic-light RGB tuples or macOS clichés in awnix-stage source
    src = (LINUX_DIR / "awnix-stage").read_text(encoding="utf-8")
    assert "(0.95, 0.42, 0.42)" not in src, "Apple traffic-light red/yellow/green dots must stay removed"
    assert "macOS" not in src and "macos" not in src.lower()
    assert "_refresh_strip" not in src, "Undefined _refresh_strip NameError regression detected"
    assert "EventControllerMotion" in src
    assert "refresh_source_id" in src
    assert "GLib.source_remove" in src


# ── 2. Waybar JSONC Syntax & Strict Pango Tooltip Safety ─────────────────────


def test_waybar_jsonc_configs_valid_json_and_all_tooltips_valid_pango():
    for fname in ("waybar.jsonc", "waybar-unified.jsonc", "waybar-taskbar.jsonc"):
        cfg = json.loads((LINUX_DIR / fname).read_text(encoding="utf-8"))
        for mod_name, mod_cfg in cfg.items():
            if not isinstance(mod_cfg, dict):
                continue
            tf = mod_cfg.get("tooltip-format")
            if isinstance(tf, str) and tf.strip():
                # Validate Pango XML strictly (raw unescaped '&' raises ET.ParseError!)
                safe_placeholders = re.sub(r"\{[^}]+\}", "VALUE", tf)
                try:
                    ET.fromstring(f"<markup>{safe_placeholders}</markup>")
                except ET.ParseError as exc:
                    raise AssertionError(f"{fname} [{mod_name}].tooltip-format invalid Pango XML: {tf!r} ({exc})") from exc
                assert "Aether" not in tf, f"Typo 'Aether' in {fname} [{mod_name}]"

    # Compact button in Row 2 taskbar updates immediately on RTMIN+15
    taskbar = json.loads((LINUX_DIR / "waybar-taskbar.jsonc").read_text(encoding="utf-8"))
    assert taskbar["custom/win-compact"].get("signal") == 15


# ── 3. Window Strip Friendly Tooltips, Loopback Cleaning & Atomic State ──────


def test_window_strip_tooltips_clean_pango_safe_and_atomic_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ws = _load_script("window_strip_polish_test", "awnix-window-strip")

    # Loopback URLs clean to friendly app names without exposing raw ports
    assert ws._clean_title("chromium-browser", "http://127.0.0.1:47940/", 20) == "UprizeOS"
    assert ws._clean_title("chromium-browser", "http://127.0.0.1:47936/", 20) == "HomeOS"
    assert ws._clean_title("chrome-127.0.0.1__-Default", "http://127.0.0.1:8205/", 20) == "AitherMail"
    assert ws._clean_title("Desk", "◈ AitherOS Studio", 20) == "AitherOS Studio"

    # Slot tooltip hides raw @ (x,y) coordinates and raw Chromium PWA class slugs, while escaping Pango XML
    slot = ws.format_slot_payload(
        {
            "address": "0xabc",
            "ws_id": 2,
            "ws_name": "2",
            "home_ws": 2,
            "x": 240,
            "y": 42,
            "class": "chrome-127.0.0.1__capture-studio-Default",
            "title": "Q4 & <Design> Shots",
        },
        n_vis=2,
        compact=False,
        unified=True,
        active_addr="0xabc",
        active_ws=2,
    )
    assert "@ (240,42)" not in slot["tooltip"]
    assert "chrome-127.0.0.1__" not in slot["tooltip"]
    assert "Capture Studio" in slot["tooltip"]
    assert "&amp;" in slot["tooltip"] and "&lt;" in slot["tooltip"]
    ET.fromstring(f"<markup>{slot['text']}</markup>")
    ET.fromstring(f"<markup>{slot['tooltip']}</markup>")

    # Atomic state save avoids corrupt writes and skips redundant unchanged rewrites
    st_file = tmp_path / "window-strip-state.json"
    monkeypatch.setattr(ws, "STATE_FILE", st_file)
    ws._save_state({"offset": 2, "compact": True, "layer": "ws"})
    assert json.loads(st_file.read_text(encoding="utf-8")) == {"offset": 2, "compact": True, "layer": "ws"}
    mt1 = st_file.stat().st_mtime_ns
    ws._save_state({"offset": 2, "compact": True, "layer": "ws"})
    assert st_file.stat().st_mtime_ns == mt1


# ── 4. Bars Sync Reduced-Motion Drop-in & Obsidian 4-Tier Boot Sync ──────────


def test_bars_sync_reduced_motion_and_obsidian_awdive_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    bs = _load_script("bars_sync_polish_test", "awnix-bars-sync")
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(json.dumps({"ui_shell": "hearth", "reduce_motion": True}), encoding="utf-8")

    st = bs.read_desktop_state(cfg_p)
    assert st["reduce_motion"] is True

    # Reduced motion drop-in created when enabled, cleanly removed when disabled
    assert bs.sync_reduced_motion_hypr_conf(True, home=tmp_path, apply_live=False) is True
    rm_conf = tmp_path / ".config" / "hypr" / "conf.d" / "98-awnix-reduced-motion.conf"
    assert rm_conf.is_file()
    rm_txt = rm_conf.read_text(encoding="utf-8")
    assert "enabled = false" in rm_txt and "passes = 1" in rm_txt

    assert bs.sync_reduced_motion_hypr_conf(False, home=tmp_path, apply_live=False) is True
    assert not rm_conf.exists()

    # Boot theme payloads use Obsidian #07080b / #090b10 (zero muddy brown #050404) & canonical 4-tier accents
    sent: List[Dict[str, Any]] = []

    class _Resp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_urlopen(req, timeout=0.25):
        sent.append(json.loads(req.data.decode("utf-8")))
        return _Resp()

    monkeypatch.setattr(bs.urllib.request, "urlopen", fake_urlopen)
    for shell, exp_accent in (("hearth", "#f5a642"), ("aitheros", "#38bdf8"), ("uprizeos", "#34d399"), ("fairies", "#e8b04a")):
        assert bs._sync_awdive_theme_boot({"ui_shell": shell, "is_zen": False}) is True
        assert sent[-1]["bg_deep"] == "#07080b"
        assert sent[-1]["bg_base"] == "#090b10"
        assert sent[-1]["accent"] == exp_accent


# ── 5. Mesh Pill Multi-Errand Overflow & Self-Tests ──────────────────────────


def test_mesh_pill_multi_errand_tooltip_and_self_tests():
    mp = _load_script("mesh_pill_polish_test", "awnix-mesh-pill")
    assert mp.self_test() == 0

    now = 1700000000.0
    errands = {f"e{i}": {"label": f"Task #{i} & <verify>", "node_id": "spark"} for i in range(6)}
    payload = mp.format_waybar_payload(
        {
            "state": "running",
            "label": "Task #0 & <verify>",
            "running_count": 6,
            "running_errands": errands,
            "session_id": "primary-user",
            "expires_at": now + 60.0,
        },
        now=now,
    )
    assert payload["class"] == "running"
    assert "(+5)" in payload["text"]
    assert "6 active tasks" in payload["tooltip"]
    assert "+2 more active" in payload["tooltip"]
    assert "Right-click: Mission Control" in payload["tooltip"]
    ET.fromstring(f"<markup>{payload['text']}</markup>")
    ET.fromstring(f"<markup>{payload['tooltip']}</markup>")

    st = _load_script("stage_selftest_polish", "awnix-stage")
    assert st._self_test() == 0

    lm = _load_script("layout_mode_selftest_polish", "awnix-layout-mode")
    assert lm._self_test() == 0


def test_stage_reduced_motion_and_layout_mode_preserves_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    st = _load_script("stage_rm_test", "awnix-stage")
    monkeypatch.delenv("AWNIX_REDUCE_MOTION", raising=False)
    cfg = tmp_path / "desktop.json"
    cfg.write_text(json.dumps({"reduce_motion": False}), encoding="utf-8")
    assert st.is_reduced_motion_enabled(cfg) is False
    cfg.write_text(json.dumps({"accessibility": {"reduce_motion": True}}), encoding="utf-8")
    assert st.is_reduced_motion_enabled(cfg) is True

    lm = _load_script("layout_mode_meta_test", "awnix-layout-mode")
    lm_state = tmp_path / "layout-mode.json"
    lm_state.write_text(json.dumps({"mode": "cascade", "hearth_opt_in": True}), encoding="utf-8")
    monkeypatch.setattr(lm, "STATE_FILE", lm_state)
    lm._save_mode("cascade")
    saved = json.loads(lm_state.read_text(encoding="utf-8"))
    assert saved["mode"] == "cascade" and saved.get("hearth_opt_in") is True


# ── 6. Hyprland 0.45.2+ Motion Drop-in, Terminal Tabs & Unified Shell Rules ──


def test_hyprland_motion_blur_and_unified_shell_rules():
    motion_txt = MOTION_HYPR_CONF.read_text(encoding="utf-8")
    assert "bezier = obsidianFluid, 0.22, 1.0, 0.36, 1.0" in motion_txt
    assert "animation = windowsIn, 1, 1.8, obsidianFluid, popin 94%" in motion_txt
    assert "animation = windowsMove, 1, 2.0, obsidianFluid" in motion_txt
    assert "animation = workspaces, 1, 2.2, obsidianFluid, slide" in motion_txt
    assert "passes = 2" in motion_txt
    assert "new_optimizations = true" in motion_txt
    assert "vfr = true" in motion_txt
    assert "animate_manual_resizes = false" in motion_txt
    assert "animate_mouse_windowdragging = false" in motion_txt
    # Strictly Hyprland 0.45.2 safe: no active >=0.47 noscreenshare or >=0.53 windowrule
    for ln in motion_txt.splitlines():
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        assert "noscreenshare" not in s
        assert not s.startswith("windowrule =")

    tabs_txt = TABS_HYPR_CONF.read_text(encoding="utf-8")
    assert "col.inactive = rgba(0C0E13EE)" in tabs_txt
    assert "text_color = rgba(F1F5F9FF)" in tabs_txt

    awkit_txt = AWKIT_HYPR_CONF.read_text(encoding="utf-8")
    for ln in awkit_txt.splitlines():
        s = ln.strip()
        if s.startswith("windowrulev2"):
            assert ("title:^(" in s or "initialTitle:^(" in s), f"Unscoped Desk rule: {s}"
    assert awkit_txt.count("opacity 1.0 override 1.0 override") >= 5


# ── 7. Global Hygiene Across All Owned Files (LF, Aither spelling, zero leaks) ─


def test_owned_files_hygiene_lf_spelling_and_portability():
    owned = [
        LINUX_DIR / "waybar.css",
        LINUX_DIR / "waybar.jsonc",
        LINUX_DIR / "waybar-taskbar.css",
        LINUX_DIR / "waybar-taskbar.jsonc",
        LINUX_DIR / "waybar-unified.css",
        LINUX_DIR / "waybar-unified.jsonc",
        LINUX_DIR / "awnix-bars-sync",
        LINUX_DIR / "awnix-window-strip",
        LINUX_DIR / "awnix-mesh-pill",
        LINUX_DIR / "awnix-stage",
        LINUX_DIR / "awnix-layout-mode",
        AWKIT_HYPR_CONF,
        *sorted((LINUX_DIR / "hypr-conf.d").glob("*.conf")),
    ]
    for p in owned:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert "Aether" not in txt and "aether" not in txt, f"Misspelled Aether detected in {p}"
        assert "/home/wzns" not in txt, f"Hardcoded home path in {p}"
        assert "/run/user/1000" not in txt, f"Hardcoded UID path in {p}"


# ── 8. Performance Micro-Wave 1: Waybar Fork Storm & Stage Idle Wakeups ──────


def test_waybar_jsonc_calm_fallback_intervals_kill_fork_storm():
    for fname in ("waybar.jsonc", "waybar-unified.jsonc", "waybar-taskbar.jsonc"):
        cfg = json.loads((LINUX_DIR / fname).read_text(encoding="utf-8"))
        for mod_name, mod_cfg in cfg.items():
            if not isinstance(mod_cfg, dict) or "exec" not in mod_cfg:
                continue
            iv = mod_cfg.get("interval")
            if isinstance(iv, (int, float)):
                assert iv >= 15, f"{fname} [{mod_name}] polls every {iv}s (<15s fork storm)"
                if mod_cfg.get("signal") == 15:
                    assert iv >= 30, f"{fname} [{mod_name}] has signal:15 so fallback interval must be >=30s (got {iv}s)"

    # Unified single bar active-module idle fork budget: <4,000 forks/hr (down ~90% from ~29,500 forks/hr)
    uni = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    active_mods = set(uni.get("modules-left", []) + uni.get("modules-center", []) + uni.get("modules-right", []))
    forks_per_hr = 0.0
    for m in active_mods:
        mc = uni.get(m)
        if isinstance(mc, dict) and "exec" in mc and isinstance(mc.get("interval"), (int, float)) and mc["interval"] > 0:
            forks_per_hr += 3600.0 / float(mc["interval"])
    assert forks_per_hr < 4000.0, f"waybar-unified.jsonc idle forks/hr too high: {forks_per_hr:.0f}"


def test_window_strip_shared_snapshot_cache_and_compact_btn_zero_ipc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    ws = _load_script("window_strip_perf_test", "awnix-window-strip")
    snap_file = tmp_path / "awnix-window-strip-snapshot.json"
    calls: List[str] = []

    def fake_hypr(cmd: str) -> Any:
        calls.append(cmd)
        if cmd == "clients":
            return [{"address": "0x1", "workspace": {"id": 1, "name": "1"}, "class": "foot", "title": "Term", "mapped": True, "at": [10, 40], "size": [800, 600]}]
        if cmd == "activeworkspace":
            return {"id": 1, "name": "1"}
        if cmd == "activewindow":
            return {"address": "0x1"}
        if cmd == "monitors":
            return [{"name": "eDP-1", "focused": True, "width": 1920, "height": 1200}]
        return None

    monkeypatch.setattr(ws, "_hypr_json", fake_hypr)

    # First call populates snapshot cache (0o600) with 1 Hyprland roundtrip across keys
    s1 = ws._load_shared_snapshot(need_monitors=True, need_activewindow=True, cache_path=snap_file, now=1000.0)
    assert len(calls) == 4
    assert snap_file.is_file()
    assert (snap_file.stat().st_mode & 0o777) == 0o600
    assert s1["activeworkspace"]["id"] == 1

    # Subsequent multi-slot reads within 500ms TTL hit shared cache with ZERO Hyprland IPC calls
    for dt in (0.05, 0.20, 0.49):
        s_hit = ws._load_shared_snapshot(need_monitors=True, need_activewindow=True, cache_path=snap_file, now=1000.0 + dt)
        assert s_hit["activewindow"]["address"] == "0x1"
    assert len(calls) == 4, f"Expected 0 extra IPC calls on warm snapshot hits, got {calls[4:]}"

    # Explicit invalidation clears snapshot immediately
    ws._invalidate_snapshot_cache(snap_file)
    assert not snap_file.exists()
    ws._load_shared_snapshot(cache_path=snap_file, now=1000.30)
    assert len(calls) == 8

    # TTL expiration (>0.50s) refreshes snapshot
    ws._load_shared_snapshot(cache_path=snap_file, now=1000.90)
    assert len(calls) == 12

    # Unreachable Hyprland (None clients + None activeworkspace) must NOT poison the cache
    ws._invalidate_snapshot_cache(snap_file)
    monkeypatch.setattr(ws, "_hypr_json", lambda _cmd: None)
    ws._load_shared_snapshot(cache_path=snap_file, now=1001.0)
    assert not snap_file.exists()

    # compact-btn fast path executes with ZERO Hyprland IPC calls
    st_file = tmp_path / "window-strip-state.json"
    st_file.write_text(json.dumps({"offset": 0, "compact": True, "layer": "ws"}), encoding="utf-8")
    monkeypatch.setattr(ws, "STATE_FILE", st_file)
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: (_ for _ in ()).throw(AssertionError(f"Unexpected IPC: {cmd}")))
    assert ws.main(["awnix-window-strip", "compact-btn"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["text"] == "⊟" and "active" in out["class"]

    # Source contracts: direct Unix socket IPC + single-flight flock coalescing
    src = (LINUX_DIR / "awnix-window-strip").read_text(encoding="utf-8")
    assert "def _hypr_socket_json(" in src
    assert "fcntl.flock(" in src


def test_stage_monitor_cache_mtime_json_cache_and_idle_gates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    st = _load_script("stage_perf_test", "awnix-stage")

    # 1. Monitor geometry cache + socket2 invalidation + work_area reuse
    mon_calls: List[List[str]] = []
    mon_data = [{"focused": True, "x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]

    def fake_stage_hypr(cmd: List[str]) -> Any:
        mon_calls.append(list(cmd))
        if cmd == ["monitors"]:
            return list(mon_data)
        return None

    monkeypatch.setattr(st, "hypr_json", fake_stage_hypr)
    st.invalidate_monitor_cache()
    m1 = st._get_cached_monitors()
    m2 = st._get_cached_monitors()
    wa = st.work_area(include_strip=False)
    assert len(m1) == 1 and len(m2) == 1 and wa == (8, 40, 1904, 1092)
    assert len(mon_calls) == 1, f"Monitor cache missed on repeated queries: {mon_calls}"

    st.invalidate_monitor_cache()
    st._get_cached_monitors()
    assert len(mon_calls) == 2

    # 2. Mtime-cached JSON reader avoids re-reading unchanged files & refreshes on edit/save
    cfg_p = tmp_path / "desktop.json"
    cfg_p.write_text(json.dumps({"ui_shell": "aitheros", "reduce_motion": False}), encoding="utf-8")
    st._invalidate_json_cache(cfg_p)

    orig_read_text = Path.read_text
    read_hits = 0

    def counting_read_text(self: Path, *args: Any, **kwargs: Any) -> str:
        nonlocal read_hits
        if self == cfg_p:
            read_hits += 1
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    for _ in range(5):
        assert st._read_json_mtime_cached(cfg_p)["ui_shell"] == "aitheros"
    assert read_hits == 1, f"Expected 1 disk read across 5 unchanged calls, got {read_hits}"

    cfg_p.write_text(json.dumps({"ui_shell": "hearth", "reduce_motion": True, "pad": 123}), encoding="utf-8")
    assert st._read_json_mtime_cached(cfg_p)["ui_shell"] == "hearth"
    assert read_hits == 2

    # 3. Demand-driven peek polling truth table (0 wakeups/s in resting tile/pinned/visible states)
    assert st.needs_peek_polling(mode="tile", autohide=True, staged_count=2, minimized_count=0, strip_visible=False, peek_until=0.0, now=100.0) is False
    assert st.needs_peek_polling(mode="cascade", autohide=False, staged_count=0, minimized_count=0, strip_visible=False, peek_until=0.0, now=100.0) is False
    assert st.needs_peek_polling(mode="cascade", autohide=False, staged_count=3, minimized_count=1, strip_visible=True, peek_until=0.0, now=100.0) is False
    assert st.needs_peek_polling(mode="cascade", autohide=False, staged_count=2, minimized_count=0, strip_visible=False, peek_until=0.0, now=100.0) is True
    assert st.needs_peek_polling(mode="cascade", autohide=True, staged_count=0, minimized_count=0, strip_visible=False, peek_until=0.0, now=100.0) is True
    assert st.needs_peek_polling(mode="cascade", autohide=False, staged_count=0, minimized_count=0, strip_visible=True, peek_until=103.5, now=100.0) is True

    # 4. Periodic grim thumbnail capture idle/visibility gates
    assert st.should_run_periodic_thumb_capture(mode="tile", capture_enabled=True, strip_visible=True, staged_count=2, minimized_count=0, last_activity_ts=95.0, now=100.0) is False
    assert st.should_run_periodic_thumb_capture(mode="cascade", capture_enabled=False, strip_visible=True, staged_count=2, minimized_count=0, last_activity_ts=95.0, now=100.0) is False
    assert st.should_run_periodic_thumb_capture(mode="cascade", capture_enabled=True, strip_visible=False, staged_count=0, minimized_count=0, last_activity_ts=95.0, now=100.0) is False
    assert st.should_run_periodic_thumb_capture(mode="cascade", capture_enabled=True, strip_visible=True, staged_count=2, minimized_count=0, last_activity_ts=50.0, now=100.0) is False
    assert st.should_run_periodic_thumb_capture(mode="cascade", capture_enabled=True, strip_visible=True, staged_count=2, minimized_count=0, last_activity_ts=90.0, now=100.0) is True
    assert st.should_run_periodic_thumb_capture(mode="cascade", capture_enabled=True, strip_visible=False, staged_count=1, minimized_count=0, last_activity_ts=90.0, now=100.0) is True

    # 5. Source contracts: zero unconditional 160ms peek loop; monitor cache invalidation & snapshot unlink wired
    src = (LINUX_DIR / "awnix-stage").read_text(encoding="utf-8")
    assert "GLib.timeout_add(160, _autohide_peek_tick)" not in src
    assert "def _sync_peek_timer(" in src
    assert "invalidate_monitor_cache()" in src
    assert "awnix-window-strip-snapshot.json" in src


# ── 9. Unified Stage-Extended Top Bar & Interactive Hover Pop-Outs ───────────


def test_stage_topbar_filters_pinned_overlays_truthful_stage_pill_and_consistent_apps(tmp_path: Path):
    st = _load_script("stage_topbar_model_test", "awnix-stage")

    # Simulate exact live awnix0 layout with pinned Desk overlays, awconnect sidepanel,
    # maximized Antigravity (fullscreen=1), staged + minimized windows, and distinct web apps.
    clients = [
        {"address": "0xsw", "class": "Desk", "title": "Aither swarm", "pinned": True, "floating": True, "mapped": True, "workspace": {"id": 8, "name": "8"}, "size": [143, 143]},
        {"address": "0xsp", "class": "Desk", "title": "Aither spirit", "pinned": True, "floating": True, "mapped": True, "workspace": {"id": 8, "name": "8"}, "size": [53, 53]},
        {"address": "0xaw", "class": "chrome-127.0.0.1__copilot_sidepanel.html-Default", "title": "awconnect", "pinned": False, "floating": True, "mapped": True, "workspace": {"id": -96, "name": "special:awnix-right"}},
        {"address": "0xae", "class": "chrome-127.0.0.1__aeon-Default", "title": "Aither Command Center · Aeon Ops", "pinned": False, "mapped": True, "workspace": {"id": 1, "name": "1"}},
        {"address": "0xo1", "class": "chrome-www.openaw.org__-Default", "title": "openAW", "pinned": False, "mapped": True, "workspace": {"id": 3, "name": "3"}},
        {"address": "0xo2", "class": "chrome-www.openaw.org__-Default", "title": "openAW — Agents", "pinned": False, "mapped": True, "workspace": {"id": 3, "name": "3"}},
        {"address": "0xo3", "class": "chrome-www.openaw.org__-Default", "title": "openAW — Docs", "pinned": False, "mapped": True, "workspace": {"id": 3, "name": "3"}},
        {"address": "0xac", "class": "artcraft", "title": "ArtCraft", "pinned": False, "mapped": True, "workspace": {"id": 4, "name": "4"}},
        {"address": "0xfl", "class": "chrome-127.0.0.1__-Default", "title": "Fleet & Tenant Drift Matrix · AitherOS Native", "pinned": False, "mapped": True, "workspace": {"id": 6, "name": "6"}},
        {"address": "0xag", "class": "antigravity", "title": "Massive Swarm OS Polish", "pinned": False, "mapped": True, "fullscreen": 1, "workspace": {"id": 8, "name": "8"}},
        {"address": "0xst8", "class": "foot", "title": "AitherShell", "pinned": False, "mapped": True, "workspace": {"id": -88, "name": "special:stage-8"}},
        {"address": "0xmn8", "class": "chrome-127.0.0.1__strata-Default", "title": "AitherStrata — File Manager", "pinned": False, "mapped": True, "workspace": {"id": -98, "name": "special:minimized"}},
    ]
    homes = {"0xmn8": {"home_ws": 8, "class": "chrome-127.0.0.1__strata-Default", "title": "AitherStrata — File Manager"}}

    # Switching across desktops 8 -> 3 -> 4 -> 8 MUST NEVER carry ghost pinned Desk overlays
    for active_ws in (8, 3, 4, 8):
        m_off = st.build_stage_topbar_model(clients, active_ws_id=active_ws, active_win_addr="0xag" if active_ws == 8 else "", stage_mode="tile", homes=homes)
        m_on = st.build_stage_topbar_model(clients, active_ws_id=active_ws, active_win_addr="0xag" if active_ws == 8 else "", stage_mode="cascade", homes=homes)
        all_addrs = {w["address"] for d in m_off["desktops"] for w in d["windows"]}
        assert "0xsw" not in all_addrs and "0xsp" not in all_addrs and "0xaw" not in all_addrs
        # Current-desktop app pills MUST stay 100% consistent between Stage OFF and Stage ON
        assert [w["address"] for w in m_off["current_apps"]] == [w["address"] for w in m_on["current_apps"]]
        # Truthful Stage Manager pill text
        assert m_off["stage_pill"]["text"] == "◫ Stage" and m_off["stage_pill"]["active"] is False
        assert m_on["stage_pill"]["text"].startswith("◧ Stage · ") and m_on["stage_pill"]["active"] is True

    m8_off = st.build_stage_topbar_model(clients, active_ws_id=8, active_win_addr="0xag", stage_mode="tile", homes=homes)
    m8_on = st.build_stage_topbar_model(clients, active_ws_id=8, active_win_addr="0xag", stage_mode="cascade", homes=homes)
    assert m8_off["hide_topbar"] is False, "Maximized (fullscreen==1) must keep top bar visible"
    assert [w["state"] for w in m8_off["current_apps"]] == ["active", "staged", "minimized"]
    assert m8_on["stage_pill"]["text"] == "◧ Stage · 2"

    # True fullscreen (fullscreen==2) DOES hide top bar cleanly
    fs_clients = [dict(c, fullscreen=2) if c["address"] == "0xag" else c for c in clients]
    m8_fs = st.build_stage_topbar_model(fs_clients, active_ws_id=8, active_win_addr="0xag", stage_mode="tile", homes=homes)
    assert m8_fs["hide_topbar"] is True

    # Desktop 3 has 3 identical openAW windows -> capped at 1 unique glyph + '+2' extra badge (never 3 Chrome icons!)
    d3 = next(d for d in m8_off["desktops"] if d["ws_id"] == 3)
    assert d3["unique_glyphs"] == ["◎"] and d3["extra_count"] == 2
    d1 = next(d for d in m8_off["desktops"] if d["ws_id"] == 1)
    assert d1["unique_glyphs"] == ["◈"] and d1["windows"][0]["app_name"] == "Aeon Ops"
    d6 = next(d for d in m8_off["desktops"] if d["ws_id"] == 6)
    assert d6["unique_glyphs"] == ["◈"] and d6["windows"][0]["app_name"] == "Fleet Matrix"

    # Untruncated long titles (>90 chars) survive into the App Hover Card cleanly
    long_title = "Massive Swarm OS Polish Pass - Outside of Project - Antigravity Engineering Workspace Architecture Review"
    long_clients = [dict(c, title=long_title) if c["address"] == "0xag" else c for c in clients]
    m8_long = st.build_stage_topbar_model(long_clients, active_ws_id=8, active_win_addr="0xag", stage_mode="tile", homes=homes)
    long_card = st.build_topbar_hover_card_model(m8_long, "app", "0xag")
    assert long_card is not None and long_card["window"]["title"] == long_title

    # Hover Pop-Out card models: desktop, stage (this + all), app (addr + index)
    desk_card = st.build_topbar_hover_card_model(m8_off, "desktop", "8")
    assert desk_card is not None and desk_card["window_count"] == 3
    stage_this = st.build_topbar_hover_card_model(m8_on, "stage", scope="this")
    assert stage_this is not None and stage_this["stage_on"] is True and len(stage_this["other_desktops"]) == 4
    stage_all = st.build_topbar_hover_card_model(m8_off, "stage", scope="all")
    assert stage_all is not None and stage_all["total_apps"] == 9
    app_card = st.build_topbar_hover_card_model(m8_off, "app", "0")
    assert app_card is not None and app_card["window"]["address"] == "0xag" and app_card["window"]["app_name"] == "Antigravity"

    # Geometry clamp reserves Waybar right modules and keeps pop-outs inside monitor bounds
    assert st.compute_topbar_max_width(1920) <= 1110
    assert st.compute_popout_left_margin(1850, 424, 1920) <= 1920 - 424 - 8
    assert st.compute_popout_left_margin(-20, 344, 1920) == 6

    # Mode pill resolves Zen / HomeOS / UprizeOS / FAIRIES / AitherOS cleanly
    dcfg = tmp_path / "desktop.json"
    for payload, exp in (
        ({"layout_mode": "zen", "ui_shell": "uprizeos"}, "✦ Zen ▾"),
        ({"layout_mode": "command", "ui_shell": "hearth"}, "⌂ HomeOS ▾"),
        ({"layout_mode": "command", "ui_shell": "uprizeos"}, "▲ UprizeOS ▾"),
        ({"layout_mode": "command", "ui_shell": "fairies"}, "✦ FAIRIES ▾"),
        ({"layout_mode": "command", "ui_shell": "aitheros"}, "✦ AitherOS ▾"),
    ):
        dcfg.write_text(json.dumps(payload), encoding="utf-8")
        st._invalidate_json_cache(dcfg)
        assert st.resolve_topbar_mode_pill(dcfg)["text"] == exp

    # Zero-focus-steal LayerShell + exclusive_zone(-1) + hover bridge + IPC contracts in awnix-stage source
    src = (LINUX_DIR / "awnix-stage").read_text(encoding="utf-8")
    assert 'set_namespace(topbar_win, "awnix-stage-topbar")' in src
    assert 'set_namespace(pop_win, "awnix-stage-popout")' in src
    assert "set_exclusive_zone(topbar_win, -1)" in src
    assert "set_exclusive_zone(pop_win, -1)" in src
    assert src.count("layer_shell.KeyboardMode.NONE") >= 3
    assert "TOPBAR_HOVER_LEAVE_MS = 220" in src
    assert 'if cmd == "topbar-hover":' in src
    assert "import awnix_app_icons as _awnix_app_icons" in src
    assert "make_gtk_icon_widget(" in src
    assert "⌘" not in src, "Apple command glyph ⌘ must never appear in awnix-stage"

    # Canonical #23 radii ({6, 8, 12, 16, 999}px) and Inter vs JetBrains Mono hierarchy in topbar/popout CSS
    tb_css = src.split("/* -- Unified Stage-Extended Top Bar", 1)[1].split('"""', 1)[0]
    radii_found = {int(m) for m in re.findall(r"border-radius:\s*(\d+)px", tb_css)}
    assert radii_found <= {6, 8, 12, 16, 999}, f"Non-canonical topbar/popout border-radius values: {radii_found}"
    for sel in (".tb-stage-lbl", ".tb-pop-toggle", ".tb-pop-seg-btn", ".tb-pop-app", ".tb-pop-btn"):
        block = tb_css.split(f"{sel} {{", 1)[1].split("}", 1)[0]
        assert 'font-family: "Inter"' in block, f"{sel} must lead with Inter sans-serif, got: {block}"
    for sel in (".tb-desk-num", ".tb-pop-kicker", ".tb-pop-badge", ".tb-pop-kbd"):
        block = tb_css.split(f"{sel} {{", 1)[1].split("}", 1)[0]
        assert 'font-family: "JetBrains Mono"' in block, f"{sel} must use JetBrains Mono, got: {block}"

    # Real bespoke SVG/PNG icon resolution via awnix_app_icons across all live Aitherium & 3rd-party apps
    for ws_id_chk, exp_icon_sub in (
        (1, "aither-aeon.svg"),
        (3, "aither-openaw.svg"),
        (6, "aither-fleet.svg"),
    ):
        dk = next(d for d in m8_off["desktops"] if d["ws_id"] == ws_id_chk)
        assert dk["unique_icons"], f"Desktop {ws_id_chk} missing unique_icons"
        assert exp_icon_sub in dk["unique_icons"][0]["icon_path"], (
            f"Expected bespoke {exp_icon_sub} on D{ws_id_chk}, got {dk['unique_icons'][0]}"
        )
    # Desktop scrubber also imports awnix_app_icons for Super+O Mission Overview icons
    scrubber_src = (LINUX_DIR / "awnix-desktop-scrubber").read_text(encoding="utf-8")
    assert "import awnix_app_icons as _awnix_app_icons" in scrubber_src
    assert "make_gtk_icon_widget(" in scrubber_src

    # Lockscreen thumbnail guard: never overwrite app previews while swaylock/hyprlock is running
    fake_proc = tmp_path / "proc"
    (fake_proc / "123").mkdir(parents=True)
    (fake_proc / "123" / "comm").write_text("waybar\n", encoding="utf-8")
    assert st._is_screen_locked(proc_root=fake_proc) is False
    (fake_proc / "456").mkdir(parents=True)
    (fake_proc / "456" / "comm").write_text("swaylock\n", encoding="utf-8")
    assert st._is_screen_locked(proc_root=fake_proc) is True


def test_waybar_fallback_overlay_filtering_truthful_nav_left_and_fleet_handoff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    # 1. Both waybar.jsonc & waybar-unified.jsonc strip pinned Desk overlays to "" ahead of catch-all rules
    for fname in ("waybar.jsonc", "waybar-unified.jsonc"):
        cfg = json.loads((LINUX_DIR / fname).read_text(encoding="utf-8"))
        rw = cfg["hyprland/workspaces"]["window-rewrite"]
        keys = list(rw.keys())
        ov_key = "title<^(Aither spirit.*|Aither swarm|Aither pinned fairy|awconnect)$>"
        assert rw.get(ov_key) == ""
        assert keys.index(ov_key) < keys.index("class<Desk|desk|aitheros>")
        assert keys.index(ov_key) < keys.index("class<chromium-browser|chromium|google-chrome|brave-browser|firefox|chrome-.*>")
        assert rw.get("class<chrome-.*openaw.*>") == " ◎"
        assert rw.get("class<chrome-.*aeon.*>") == " ◈"
        assert "⌘" not in (LINUX_DIR / fname).read_text(encoding="utf-8")

    # 2. waybar-unified.jsonc hands modules-left cleanly to awnix-stage while keeping modules-right untouched
    uni = json.loads((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8"))
    dual = json.loads((LINUX_DIR / "waybar.jsonc").read_text(encoding="utf-8"))
    assert uni["modules-left"] == []
    assert uni["modules-right"] == dual["modules-right"]

    # 3. awnix-window-strip nav-left NEVER lies and says "Staged" while Stage Manager is OFF
    ws = _load_script("winstrip_truthful_nav_test", "awnix-window-strip")
    st_file = tmp_path / "strip.json"
    st_file.write_text(json.dumps({"offset": 0, "compact": False, "layer": "stage"}), encoding="utf-8")
    monkeypatch.setattr(ws, "STATE_FILE", st_file)
    monkeypatch.setattr(ws, "_stage_mode_active", lambda: False)
    monkeypatch.setattr(ws, "load_minimized_homes", lambda path=None: {})
    monkeypatch.setattr(
        ws,
        "_hypr_json",
        lambda cmd: {"id": 8}
        if cmd == "activeworkspace"
        else [{"address": "0xag", "class": "antigravity", "title": "Antigravity", "mapped": True, "workspace": {"id": 8, "name": "8"}}],
    )
    assert ws.main(["awnix-window-strip", "nav-left", "--unified"]) == 0
    nav_off = json.loads(capsys.readouterr().out)
    assert "Staged" not in nav_off["text"] and nav_off["text"] == "◫ Stage"
    assert "active" not in nav_off["class"]

    # 4. fleet-checkin single-bar migrator seamlessly transitions legacy modules-left -> []
    fc = _load_script("fc_topbar_handoff_test", "awnix-fleet-checkin")
    live_cfg = tmp_path / "config.jsonc"
    live_cfg.write_text(
        json.dumps({
            "height": 32,
            "modules-left": ["custom/workspace", "hyprland/workspaces", "custom/nav-left", "custom/win-0"],
            "modules-right": uni["modules-right"],
            "hyprland/workspaces": {"window-rewrite": {"class<Desk|desk|aitheros>": " ✦"}},
        }),
        encoding="utf-8",
    )
    assert fc._migrate_single_bar_omni_pills(live_cfg, LINUX_DIR / "waybar-unified.jsonc") is True
    migrated = json.loads(live_cfg.read_text(encoding="utf-8"))
    assert migrated["modules-left"] == []
    assert migrated["hyprland/workspaces"]["window-rewrite"]["title<^(Aither spirit.*|Aither swarm|Aither pinned fairy|awconnect)$>"] == ""


def test_stage_strip_autohide_default_and_rule9_schema_v1_to_v2_migration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Left Stage Strip defaults to autohide=True when Stage Top Bar is active, with
    a one-time Rule 9 schema 1 -> 2 migration that never overwrites later v2 opt-ins."""
    st = _load_script("awnix_stage_autohide_mig_test", "awnix-stage")
    monkeypatch.delenv("AWKIT_UNIFIED_SHELL", raising=False)
    fake_home = tmp_path / "home"
    cfg_dir = fake_home / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    desk_uni = cfg_dir / "desktop.json"
    desk_uni.write_text(json.dumps({"top_bar_mode": "single", "layout_mode": "zen", "ui_shell": "aitheros"}), encoding="utf-8")
    stage_cfg = cfg_dir / "stage-manager.json"
    monkeypatch.setattr(st, "STAGE_CFG_FILE", stage_cfg)

    # 1. Fresh install with unified Stage Top Bar active -> autohide=True, auto_park_on_open=False, schema=3 (no stray file written)
    fresh = st.load_stage_config(stage_cfg, desktop_cfg=desk_uni, home=fake_home)
    assert fresh["schema"] == 3
    assert fresh["autohide"] is True
    assert fresh["auto_park_on_open"] is False
    assert not stage_cfg.exists()

    # Fresh install in dual-bar command mode -> autohide=False (no Stage Top Bar pop-outs)
    desk_dual = tmp_path / "desktop-dual.json"
    desk_dual.write_text(json.dumps({"top_bar_mode": "dual", "layout_mode": "command", "ui_shell": "aitheros"}), encoding="utf-8")
    fresh_dual = st.load_stage_config(stage_cfg, desktop_cfg=desk_dual, home=fake_home)
    assert fresh_dual["autohide"] is False

    # 2. Legacy pre-schema (implicit v1) stage-manager.json migrates ONCE to schema=3 + autohide=True + auto_park_on_open=False
    legacy_payload = {
        "autohide": False,
        "strip_width": 224,
        "max_visible_cards": 8,
        "capture_thumbnails": True,
        "auto_park_on_open": True,
        "auto_activate": True,
    }
    stage_cfg.write_text(json.dumps(legacy_payload, indent=2) + "\n", encoding="utf-8")
    st._invalidate_json_cache(stage_cfg)
    migrated = st.load_stage_config(stage_cfg, desktop_cfg=desk_uni, home=fake_home)
    assert migrated["schema"] == 3
    assert migrated["autohide"] is True
    assert migrated["auto_park_on_open"] is False
    assert migrated["strip_width"] == 224 and migrated["max_visible_cards"] == 8
    on_disk = json.loads(stage_cfg.read_text(encoding="utf-8"))
    assert on_disk["schema"] == 3 and on_disk["autohide"] is True and on_disk["auto_park_on_open"] is False and on_disk["strip_width"] == 224

    # Explicit schema: 1 with autohide: False also migrates once cleanly
    stage_cfg.write_text(json.dumps({"schema": 1, "autohide": False, "strip_width": 208}), encoding="utf-8")
    st._invalidate_json_cache(stage_cfg)
    mig_v1 = st.load_stage_config(stage_cfg, desktop_cfg=desk_uni, home=fake_home)
    assert mig_v1["schema"] == 3 and mig_v1["autohide"] is True and mig_v1["auto_park_on_open"] is False

    # 3. Explicit user opt-in under schema >= 3 (`awnix-stage autohide off` / `auto_park_on_open: True`) is preserved forever
    mig_v1["autohide"] = False
    mig_v1["auto_park_on_open"] = True
    st.save_stage_config(mig_v1, cfg_path=stage_cfg)
    saved_v3 = json.loads(stage_cfg.read_text(encoding="utf-8"))
    assert saved_v3["schema"] == 3 and saved_v3["autohide"] is False and saved_v3["auto_park_on_open"] is True

    reloaded = st.load_stage_config(stage_cfg, desktop_cfg=desk_uni, home=fake_home)
    assert reloaded["schema"] == 3 and reloaded["autohide"] is False and reloaded["auto_park_on_open"] is True

    # 4. work_area gives full 1920px width under autohide=True and reserves strip only when pinned (autohide=False)
    mon_uni = [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [8, 32, 0, 56]}]
    wa_full = st.work_area(mon_uni, include_strip=False)
    assert st.work_area(mon_uni, include_strip=True, stage_cfg={"autohide": True, "strip_width": 208}) == wa_full
    wa_pin = st.work_area(mon_uni, include_strip=True, stage_cfg={"autohide": False, "strip_width": 208})
    assert wa_pin[0] >= wa_full[0] + 208 and wa_pin[2] <= wa_full[2] - 208


def test_homeos_hearth_never_kills_awnix_stage_and_keeps_topbar_alive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """P0 regression lock: switching to HomeOS (hearth) must NEVER stop/kill awnix-stage.service
    when the unified topbar is active (otherwise the left half of Waybar disappears!).
    Instead, Stage Manager suspends cleanly to tile while awnix-stage-topbar keeps rendering."""
    import unittest.mock as mock

    ad = _load_script("ad_homeos_stage_alive_test", "aither-desktop")
    st = _load_script("st_homeos_stage_alive_test", "awnix-stage")
    fc = _load_script("fc_homeos_stage_alive_test", "awnix-fleet-checkin")
    monkeypatch.delenv("AWKIT_UNIFIED_SHELL", raising=False)

    fake_home = tmp_path / "home"
    cfg_dir = fake_home / ".config" / "awnix"
    wb_dir = fake_home / ".config" / "waybar"
    sysd_dir = fake_home / ".config" / "systemd" / "user"
    lbin = fake_home / ".local" / "bin"
    for d in (cfg_dir, wb_dir, sysd_dir, lbin):
        d.mkdir(parents=True, exist_ok=True)
    (sysd_dir / "awnix-stage.service").write_text("[Unit]\nDescription=stage\n", encoding="utf-8")
    (lbin / "awnix-hearth-desktop").write_text("#!/bin/sh\n", encoding="utf-8")

    # 1. _unified_topbar_needs_stage: True for single / hearth / zen / modules-left=[]; False for explicit dual
    assert ad._unified_topbar_needs_stage(fake_home, cfg={"ui_shell": "hearth", "layout_mode": "command", "top_bar_mode": "single"}) is True
    assert ad._unified_topbar_needs_stage(fake_home, cfg={"ui_shell": "hearth", "layout_mode": "command", "top_bar_mode": "dual"}) is True
    assert ad._unified_topbar_needs_stage(fake_home, cfg={"ui_shell": "aitheros", "layout_mode": "command", "top_bar_mode": "dual"}) is False
    (wb_dir / "config.jsonc").write_text(json.dumps({"modules-left": []}), encoding="utf-8")
    assert ad._unified_topbar_needs_stage(fake_home, cfg={"ui_shell": "aitheros", "layout_mode": "command", "top_bar_mode": "dual"}) is True
    (wb_dir / "config.jsonc").unlink()

    # 2. reconcile_modules in HomeOS (hearth) WITHOUT hearth_opt_in: keeps awnix-stage.service ALIVE
    #    and calls _graceful_stop_stage (AWNIX_STAGE_SUSPEND=1 off) instead of stopping/killing the daemon
    desk_p = cfg_dir / "desktop.json"
    hearth_cfg = {
        "schema": 3,
        "ui_shell": "hearth",
        "layout_mode": "command",
        "top_bar_mode": "single",
        "modules": {"canvas": False, "mmo_hotbar": False, "left_rail": False, "right_rail": False, "bottom_dock": False, "gestures": True, "port9001": True, "fairy_pin": True},
        "theme": {"preset": "hearth", **ad.PRESETS["hearth"]},
    }
    desk_p.write_text(json.dumps(hearth_cfg), encoding="utf-8")
    monkeypatch.setattr(ad, "HOME", fake_home)
    monkeypatch.setattr(ad, "CFG_DIR", cfg_dir)
    monkeypatch.setattr(ad, "WAYBAR_DIR", wb_dir)
    monkeypatch.setattr(ad, "THEME_DIR", cfg_dir / "theme")

    run_calls: List[List[str]] = []
    killed: List[str] = []
    suspended: List[Path] = []

    def fake_run(cmd, **_kw):
        cmd_l = list(cmd)
        run_calls.append(cmd_l)
        if len(cmd_l) >= 4 and cmd_l[:3] == ["systemctl", "--user", "is-active"]:
            out = "\n".join("active" if u == "awnix-stage.service" else "inactive" for u in cmd_l[3:]) + "\n"
            return mock.Mock(returncode=0, stdout=out)
        return mock.Mock(returncode=0, stdout="")

    monkeypatch.setattr(ad.shutil, "which", lambda c: f"/usr/bin/{c}" if c in ("systemctl", "hyprctl", "pkill") else None)
    monkeypatch.setattr(ad.subprocess, "run", fake_run)
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda pat, **_kw: (killed.append(pat) or []))
    monkeypatch.setattr(ad, "_graceful_stop_stage", lambda home=None: suspended.append(home or fake_home))
    monkeypatch.setattr(ad, "_enforce_fairy_pins", lambda: 0)
    monkeypatch.setattr(ad, "_close_embed_taskbar_windows", lambda env=None: None)
    monkeypatch.setattr(ad, "apply_monitor_reserved_for_cfg", lambda *_a, **_k: None)

    res = ad.reconcile_modules(hearth_cfg, cfg_dir=cfg_dir, skip_waybar_sync=True, skip_monitor_reserved=True)
    assert res["stage"] is True
    assert suspended, "Entering Hearth without opt-in must still suspend Stage tiling cleanly"
    assert not any("awnix-stage" in p for p in killed), f"Must never kill awnix-stage in HomeOS: {killed}"
    stop_cmds = [c for c in run_calls if c[:3] == ["systemctl", "--user", "stop"]]
    assert not any("awnix-stage.service" in c for c in stop_cmds), f"Must never stop awnix-stage.service in HomeOS: {stop_cmds}"

    # 3. _restart_live_theme_surfaces in non-Zen HomeOS (hearth) also NEVER stops or kills awnix-stage
    run_calls.clear()
    killed.clear()
    monkeypatch.setattr(ad, "_reload_waybar_smooth", lambda **_kw: None)
    ad._restart_live_theme_surfaces(lbin, ui_shell="hearth", is_zen=False, home=fake_home)
    assert not any("awnix-stage" in p for p in killed)
    assert not any("awnix-stage.service" in c for c in run_calls if c[:3] == ["systemctl", "--user", "stop"])

    # 4. switch_ui_shell -> hearth gates awnix-stage.service stop/kill behind `not topbar_needs_stage`
    ad_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    assert "if not topbar_needs_stage:\n                    hearth_stop_units.append(\"awnix-stage.service\")" in ad_src
    assert "if topbar_needs_stage:\n                    _systemctl_batch(\"start\", [\"awnix-stage.service\"], no_block=True)" in ad_src

    # 5. awnix-stage in HomeOS (hearth) without hearth_opt_in: effective_stage_mode() == 'tile'
    #    while preserving layout-mode.json='cascade' AND rendering awnix-stage-topbar (HomeOS pill + ◫ Stage)
    lm_p = cfg_dir / "layout-mode.json"
    lm_p.write_text(json.dumps({"mode": "cascade", "manual": True}), encoding="utf-8")
    assert st.is_hearth_stage_suspended(desktop_cfg=desk_p, state_file=lm_p) is True
    assert st.effective_stage_mode(desktop_cfg=desk_p, state_file=lm_p) == "tile"
    assert st.resolve_topbar_mode_pill(desk_p, home=fake_home)["text"] == "⌂ HomeOS ▾"
    tb_model = st.build_stage_topbar_model(
        [{"address": "0x1", "class": "antigravity", "title": "Antigravity", "mapped": True, "workspace": {"id": 1, "name": "1"}}],
        active_ws_id=1,
        active_win_addr="0x1",
        stage_mode=st.effective_stage_mode(desktop_cfg=desk_p, state_file=lm_p),
        homes={},
    )
    assert tb_model["hide_topbar"] is False
    assert tb_model["stage_pill"]["text"] == "◫ Stage" and tb_model["stage_pill"]["active"] is False
    assert len(tb_model["current_apps"]) == 1
    # Explicit hearth_opt_in turns Stage ON inside HomeOS cleanly
    lm_p.write_text(json.dumps({"mode": "cascade", "manual": True, "hearth_opt_in": True}), encoding="utf-8")
    st._invalidate_json_cache(lm_p)
    assert st.effective_stage_mode(desktop_cfg=desk_p, state_file=lm_p) == "cascade"
    # Switching back to UprizeOS seamlessly resumes cascade even without hearth_opt_in
    lm_p.write_text(json.dumps({"mode": "cascade", "manual": True}), encoding="utf-8")
    desk_p.write_text(json.dumps({"ui_shell": "uprizeos", "layout_mode": "command", "top_bar_mode": "single"}), encoding="utf-8")
    st._invalidate_json_cache(lm_p)
    st._invalidate_json_cache(desk_p)
    assert st.effective_stage_mode(desktop_cfg=desk_p, state_file=lm_p) == "cascade"

    # 6. awnix-fleet-checkin memory-diet isolation NEVER excludes awnix-stage.service in HomeOS
    desk_p.write_text(json.dumps(hearth_cfg), encoding="utf-8")
    assert "awnix-stage.service" not in fc._inactive_shell_units_for_desktop(fake_home)
