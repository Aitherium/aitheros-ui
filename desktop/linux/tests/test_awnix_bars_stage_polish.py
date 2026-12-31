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
