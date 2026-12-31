"""Regression tests for headless test-window isolation, singleton focus-or-launch
deduplication, debounce locks, and awnix runtime performance optimizations.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import py_compile
import stat
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest

TESTS_DIR = Path(__file__).resolve().parent
LINUX_DIR = TESTS_DIR.parent

if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))
import conftest as linux_conftest  # noqa: E402


def _load_script(mod_name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


# ── 1. Permanent Test-Window Isolation (`conftest.py`) ──────────────────────


def test_conftest_strips_live_display_vars_and_isolates_runtime_dir():
    for var in ("WAYLAND_DISPLAY", "DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE"):
        assert var not in os.environ, f"conftest must strip {var} by default"
    assert os.environ.get("AWNIX_HEADLESS_TEST_GUARD") == "1"
    rt = Path(os.environ["XDG_RUNTIME_DIR"]).resolve()
    assert str(rt).startswith(str(Path(tempfile.gettempdir()).resolve()))


def test_conftest_gui_guard_blocks_live_gui_spawns_and_allows_safe_tests(tmp_path: Path):
    # Live GUI binaries and launcher invocations must be blocked
    blocked_cases = [
        ["artcraft"],
        ["/usr/local/bin/artcraft"],
        ["awnix-artcraft"],
        ["foot"],
        ["foot", "--app-id=aither-tui"],
        ["chromium-browser", "--app=https://example.com"],
        ["/usr/bin/xdg-open", "https://example.com"],
        [sys.executable, str(LINUX_DIR / "awnix-a2ui-host"), "--render-window", "/tmp/spec.json"],
        [str(LINUX_DIR / "awnix-a2ui-host"), "launch", "--app", "zeroauthy"],
        [str(LINUX_DIR / "awnix-a2ui-host"), "spawn", "hello world"],
        [str(LINUX_DIR / "awnix-a2ui-host"), "prompt"],
        ["hyprctl", "dispatch", "exec", "--", "foot"],
        ["systemd-run", "--user", "--scope", "--", "artcraft"],
        ["sh", "-c", "foot --title demo"],
    ]
    for cmd in blocked_cases:
        blocked, reason = linux_conftest.is_blocked_gui_command(cmd)
        assert blocked is True, f"Expected conftest guard to block {cmd!r}, got reason={reason!r}"

    # Actual subprocess.Popen / subprocess.run on a blocked GUI binary fails closed with RuntimeError
    with pytest.raises(RuntimeError, match="Blocked live GUI spawn"):
        subprocess.Popen(["foot"])
    with pytest.raises(RuntimeError, match="Blocked live GUI exec"):
        os.execv("/usr/bin/artcraft", ["/usr/bin/artcraft"])

    # Safe commands MUST pass without false positives:
    # 1. Headless GTK CSS parse check via python3 -c
    ok_css, _ = linux_conftest.is_blocked_gui_command(
        [sys.executable, "-c", "import gi; gi.require_version('Gtk', '4.0'); from gi.repository import Gtk; Gtk.CssProvider()"]
    )
    assert ok_css is False

    # 2. Inspection / dry-run / --no-gui flags
    for safe_cmd in (
        [sys.executable, str(LINUX_DIR / "awnix-artcraft"), "--check-runtime"],
        [sys.executable, str(LINUX_DIR / "awnix-artcraft"), "--status"],
        [sys.executable, str(LINUX_DIR / "awnix-a2ui-host"), "launch", "--app", "zeroauthy", "--no-gui"],
        ["bash", "-n", str(LINUX_DIR / "awnix-open-app")],
        ["bash", str(LINUX_DIR / "awnix-open-app"), "--calc-geometry"],
    ):
        blocked, reason = linux_conftest.is_blocked_gui_command(safe_cmd)
        assert blocked is False, f"Safe command unexpectedly blocked: {safe_cmd!r} ({reason})"

    # 3. Fake binaries staged inside tmp_path (used by unit tests) are allowed
    fake_artcraft = tmp_path / "bin" / "artcraft"
    fake_artcraft.parent.mkdir(parents=True)
    fake_artcraft.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    fake_artcraft.chmod(0o755)
    assert linux_conftest.is_blocked_gui_command([str(fake_artcraft)])[0] is False

    # 4. Explicit opt-in override works
    assert linux_conftest.is_blocked_gui_command(["foot"], env={"AITHER_TEST_ALLOW_LIVE_DISPLAY": "1"})[0] is False

    # 5. Live GTK4 Gtk.CssProvider still parses cleanly inside headless pytest
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import gi; gi.require_version('Gtk','4.0'); from gi.repository import Gtk; "
            "p=Gtk.CssProvider(); p.load_from_data(b'window { background: #07080b; }'); print('OK')",
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode == 0:
        assert proc.stdout.strip() == "OK"


# ── 2. `awnix-artcraft` Singleton Focus-or-Raise, Debounce & `--new-window` ─


def test_artcraft_singleton_focus_or_raise_debounce_and_new_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ac = _load_script("awnix_artcraft_singleton_test", "awnix-artcraft")
    apprun = tmp_path / ".local" / "opt" / "artcraft-app" / "squashfs-root" / "AppRun"
    apprun.parent.mkdir(parents=True)
    apprun.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    apprun.chmod(0o755)

    monkeypatch.setattr(ac.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "rt"))
    bridge_calls: List[int] = []
    monkeypatch.setattr(ac, "ensure_bridge_running", lambda: (bridge_calls.append(1), True)[1])
    exec_calls: List[Any] = []
    monkeypatch.setattr(ac.os, "execv", lambda p, a: exec_calls.append((p, a)))

    # 1. Existing ArtCraft window on another workspace or special:hotbar -> focuses/restores & skips execv + bridge!
    dispatched: List[List[str]] = []
    fake_clients = [
        {
            "address": "0xac01",
            "class": "artcraft",
            "initialClass": "artcraft",
            "title": "ArtCraft",
            "workspace": {"id": -97, "name": "special:hotbar"},
            "focused": False,
        }
    ]
    addr = ac.focus_existing_artcraft_window(
        clients=fake_clients,
        active_ws=2,
        hypr_batch_fn=lambda cmds: (dispatched.append(list(cmds)), True)[1],
    )
    assert addr == "0xac01"
    flat = " ; ".join(c for batch in dispatched for c in batch)
    assert "0xac01" in flat and "focuswindow" in flat

    monkeypatch.setattr(ac, "focus_existing_artcraft_window", lambda: "0xac01")
    assert ac.main([]) == 0
    assert exec_calls == [], "Must NOT spawn duplicate ArtCraft when existing window was focused"
    assert bridge_calls == [], "Focusing an already-open ArtCraft must short-circuit bridge polling"

    # 2. --new-window explicitly overrides singleton focus & debounce
    assert ac.main(["--new-window", "--project", "second"]) == 0
    assert len(exec_calls) == 1
    assert exec_calls[0] == (str(apprun), [str(apprun), "--project", "second"])

    # 3. Rapid double-click within 1.5s debounce window when no window has mapped yet -> ONLY 1 launch!
    exec_calls.clear()
    monkeypatch.setattr(ac, "focus_existing_artcraft_window", lambda: None)
    monkeypatch.setattr(ac, "LAUNCH_DEBOUNCE_S", 1.5)
    assert ac.main([]) == 0
    assert ac.main([]) == 0  # debounced!
    assert len(exec_calls) == 1, f"Rapid double-click spawned duplicates: {exec_calls}"

    # 4. Direct debounce timing check: allows again once window expires
    rt_dir = tmp_path / "rt-clock"
    assert ac.acquire_launch_debounce("artcraft", window_s=1.5, runtime_dir=rt_dir, scope_key="u1", now_monotonic=100.0) is True
    assert ac.acquire_launch_debounce("artcraft", window_s=1.5, runtime_dir=rt_dir, scope_key="u1", now_monotonic=100.8) is False
    assert ac.acquire_launch_debounce("artcraft", window_s=1.5, runtime_dir=rt_dir, scope_key="u1", now_monotonic=101.6) is True

    # 5. Zero forbidden web-fallback tokens in awnix-artcraft
    src = (LINUX_DIR / "awnix-artcraft").read_text(encoding="utf-8")
    for forbidden in ("--web", "awnix-open-app", "/studio", "chromium", "xdg-open"):
        assert forbidden not in src


# ── 3. `awnix-a2ui-host` Singleton Focus, Dedup Bugfix, Debounce & Lean WebKit ─


def test_a2ui_singleton_app_dedup_focus_new_window_and_lean_webkit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    a2 = _load_script("awnix_a2ui_singleton_test", "awnix-a2ui-host")

    # 1. Headless guard blocks GTK spawn even if WAYLAND_DISPLAY is injected
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-99")
    assert a2._can_spawn_gtk_window() is False

    # 2. Canonical singleton key collapses empty prompt vs "Launch native zeroauthy" for same app
    assert a2._singleton_key(app="zeroauthy", prompt="") == ("app", "zeroauthy")
    assert a2._singleton_key(app="zeroauthy", prompt="Launch native zeroauthy") == ("app", "zeroauthy")

    # 3. Rapid double launch of ZeroAuthy deduplicates cleanly (only 1 spawn), while --new-window opens a 2nd
    spawned: List[str] = []
    alive_pids: set[int] = set()
    next_pid = [42000]

    def _fake_spawn(spec, _p):
        spawned.append(spec["id"])
        next_pid[0] += 1
        alive_pids.add(next_pid[0])
        return next_pid[0]

    def _fake_kill(pid: int, sig: int):
        if pid not in alive_pids:
            raise ProcessLookupError(pid)
        if sig != 0:
            alive_pids.discard(pid)

    monkeypatch.setattr(a2.os, "kill", _fake_kill)
    mgr = a2.A2UIWindowManager(
        state_dir=tmp_path / "a2ui-1",
        poster=lambda *_a, **_k: None,
        window_spawner=_fake_spawn,
        debounce_s=1.5,
    )
    w1 = mgr.spawn("", app="zeroauthy", spawn_os_window=True)
    w2 = mgr.spawn("", app="zeroauthy", spawn_os_window=True)
    assert w1["id"] == w2["id"]
    assert w2.get("deduped") is True
    assert len(spawned) == 1

    w3 = mgr.spawn("", app="zeroauthy", spawn_os_window=True, new_window=True)
    assert w3["id"] != w1["id"]
    assert len(spawned) == 2

    # Closing the window releases its debounce lock so reopening works immediately
    assert mgr.close_window(w1["id"]) is True
    assert mgr.close_window(w3["id"]) is True
    w4 = mgr.spawn("", app="zeroauthy", spawn_os_window=True)
    assert w4.get("deduped") is not True
    assert len(spawned) == 3

    # 4. Existing live Hyprland org.aitheros.a2ui window -> focuses/raises & NEVER calls spawner!
    focused_batches: List[List[str]] = []
    live_clients = [
        {
            "address": "0xaa55",
            "class": "org.aitheros.a2ui",
            "initialClass": "org.aitheros.a2ui",
            "title": "SalesCompel — Native CRM Desk",
            "workspace": {"id": 3, "name": "3"},
            "pid": 999999,
            "focused": False,
        }
    ]
    spawned_sales: List[str] = []
    mgr_live = a2.A2UIWindowManager(
        state_dir=tmp_path / "a2ui-2",
        poster=lambda *_a, **_k: None,
        window_spawner=lambda spec, _p: (spawned_sales.append(spec["id"]), 55555)[1],
        hypr_clients_fn=lambda: live_clients,
        hypr_batch_fn=lambda cmds: (focused_batches.append(list(cmds)), True)[1],
    )
    res_focus = mgr_live.spawn("", app="salescompel", spawn_os_window=True)
    assert res_focus["status"] == "focused"
    assert res_focus["deduped"] is True
    assert res_focus["focused"] is True
    assert res_focus["window_address"] == "0xaa55"
    assert spawned_sales == [], "Must NOT spawn duplicate SalesCompel when Hyprland window exists"
    assert any("0xaa55" in c for b in focused_batches for c in b)

    # 5. Cross-process debounce lock blocks a second manager instance within 1.5s
    state_shared = tmp_path / "a2ui-shared"
    assert a2._acquire_a2ui_debounce(("app", "proton"), state_dir=state_shared, window_s=1.5, now_monotonic=50.0) is True
    assert a2._acquire_a2ui_debounce(("app", "proton"), state_dir=state_shared, window_s=1.5, now_monotonic=50.7) is False
    assert a2._acquire_a2ui_debounce(("app", "proton"), state_dir=state_shared, window_s=1.5, now_monotonic=51.6) is True

    # 6. Lean WebKitGTK configuration sets ephemeral session, 192MB MemoryPressureSettings, DOCUMENT_VIEWER & disables WebGL/WebAudio/PageCache
    recorded: Dict[str, Any] = {}

    class _FakeMPS:
        @classmethod
        def new(cls):
            return cls()

        def set_memory_limit(self, v):
            recorded["mem_limit"] = v

        def set_conservative_threshold(self, v):
            recorded["cons_thresh"] = v

        def set_strict_threshold(self, v):
            recorded["strict_thresh"] = v

        def set_poll_interval(self, v):
            recorded["poll_interval"] = v

    class _FakeSession:
        @classmethod
        def new_ephemeral(cls):
            recorded["ephemeral"] = True
            return cls()

        def set_memory_pressure_settings(self, mps):
            recorded["mps_attached"] = isinstance(mps, _FakeMPS)

    class _FakeCtx:
        @classmethod
        def get_default(cls):
            return cls()

        def set_cache_model(self, model):
            recorded["cache_model"] = model

    class _FakeSettings:
        def set_enable_javascript(self, v):
            recorded["js"] = v

        def set_enable_developer_extras(self, v):
            recorded["devtools"] = v

        def set_enable_webgl(self, v):
            recorded["webgl"] = v

        def set_enable_webaudio(self, v):
            recorded["webaudio"] = v

        def set_enable_media_stream(self, v):
            recorded["media_stream"] = v

        def set_enable_page_cache(self, v):
            recorded["page_cache"] = v

        def set_enable_smooth_scrolling(self, v):
            recorded["smooth_scroll"] = v

        def set_hardware_acceleration_policy(self, v):
            recorded["hw_accel"] = v

    class _FakeWebKit:
        NetworkSession = _FakeSession
        MemoryPressureSettings = _FakeMPS
        WebContext = _FakeCtx
        Settings = _FakeSettings

        class CacheModel:
            DOCUMENT_VIEWER = "DOCUMENT_VIEWER"

        class HardwareAccelerationPolicy:
            NEVER = "NEVER"

    sess, ctx, stgs = a2._configure_lean_webkit(_FakeWebKit)
    assert sess is not None and ctx is not None and stgs is not None
    assert recorded["ephemeral"] is True
    assert recorded["mps_attached"] is True
    assert recorded["mem_limit"] == a2.A2UI_WEBKIT_MEMORY_LIMIT_MB
    assert recorded["cache_model"] == "DOCUMENT_VIEWER"
    assert recorded["webgl"] is False and recorded["webaudio"] is False and recorded["page_cache"] is False
    assert recorded["hw_accel"] == "NEVER"


# ── 4. `awnix-open-app` Debounce, `--new-window` & Consolidated Preflight ───


def test_open_app_debounce_new_window_and_tokenized_hint_recall(tmp_path: Path):
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True)
    hypr_log = tmp_path / "hyprctl.log"
    chrome_count = tmp_path / "chrome.count"

    def _write_hypr(clients: List[Dict[str, Any]]) -> None:
        hypr = fake_bin / "hyprctl"
        hypr.write_text(
            f"""#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
with open({str(hypr_log)!r}, "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
if args[:2] == ["monitors", "-j"]:
    print(json.dumps([{{"name":"eDP-1","width":1920,"height":1080,"x":0,"y":0,"scale":1.0,"transform":0,"focused":True,"reserved":[0,32,0,0]}}]))
elif args[:2] == ["clients", "-j"]:
    print(json.dumps({clients!r}))
elif args[:2] == ["activeworkspace", "-j"]:
    print(json.dumps({{"id": 1, "name": "1"}}))
""",
            encoding="utf-8",
        )
        hypr.chmod(0o755)

    chrome = fake_bin / "chromium-browser"
    chrome.write_text(
        f"#!/usr/bin/env bash\necho 1 >> {str(chrome_count)!r}\n",
        encoding="utf-8",
    )
    chrome.chmod(0o755)

    home = tmp_path / "home"
    rt = tmp_path / "rt"
    home.mkdir()
    rt.mkdir()
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["XDG_RUNTIME_DIR"] = str(rt)
    env["XDG_STATE_HOME"] = str(tmp_path / "state")
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    env["AWNIX_OPEN_APP_DEBOUNCE_S"] = "2.0"

    # 1. Rapid double-launch of same URL within 2s -> chromium-browser launched ONLY ONCE!
    _write_hypr([])
    r1 = subprocess.run(["bash", str(LINUX_DIR / "awnix-open-app"), "http://127.0.0.1:9446/aeon"], env=env, capture_output=True, text=True, check=True)
    r2 = subprocess.run(["bash", str(LINUX_DIR / "awnix-open-app"), "http://127.0.0.1:9446/aeon"], env=env, capture_output=True, text=True, check=True)
    assert r1.returncode == 0 and r2.returncode == 0
    for _ in range(20):
        if chrome_count.is_file():
            break
        time.sleep(0.05)
    time.sleep(0.15)
    assert len(chrome_count.read_text(encoding="utf-8").splitlines()) == 1, "Rapid double-launch must be debounced!"

    # 2. --new-window bypasses debounce and spawns a 2nd window explicitly
    r3 = subprocess.run(["bash", str(LINUX_DIR / "awnix-open-app"), "--new-window", "http://127.0.0.1:9446/aeon"], env=env, capture_output=True, text=True, check=True)
    assert r3.returncode == 0
    for _ in range(20):
        if len(chrome_count.read_text(encoding="utf-8").splitlines()) >= 2:
            break
        time.sleep(0.05)
    assert len(chrome_count.read_text(encoding="utf-8").splitlines()) == 2

    # 3. Tokenized loopback hint recalls existing window (`mission-control-fleet` -> "Fleet & Tenant Drift Matrix")
    hypr_log.write_text("", encoding="utf-8")
    _write_hypr([
        {
            "address": "0xf1e37",
            "class": "chrome-127.0.0.1__-Default",
            "title": "Fleet & Tenant Drift Matrix · AitherOS Native",
            "workspace": {"id": 2, "name": "2"},
        }
    ])
    r4 = subprocess.run(
        ["bash", str(LINUX_DIR / "awnix-open-app"), "http://127.0.0.1:9446/?view=fleet", "mission-control-fleet"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert r4.returncode == 0
    logged = hypr_log.read_text(encoding="utf-8")
    assert "focuswindow address:0xf1e37" in logged
    assert len(chrome_count.read_text(encoding="utf-8").splitlines()) == 2


# ── 5. `aither-desktop` Runtime Performance Optimizations ───────────────────


def test_aither_desktop_perf_caches_and_lean_watcher_cadence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ad = _load_script("aither_desktop_perf_test", "aither-desktop")

    # 1. apply_monitor_reserved(..., force=False) memoizes identical periodic reserve updates
    run_cmds: List[List[str]] = []
    monkeypatch.setattr(ad.shutil, "which", lambda b: "/usr/bin/hyprctl" if b == "hyprctl" else None)
    monkeypatch.setattr(ad, "_hypr_env", lambda: {})
    monkeypatch.setattr(ad, "focused_monitor_name", lambda _env=None: "eDP-1")
    monkeypatch.setattr(ad.subprocess, "run", lambda cmd, **_kw: (run_cmds.append(list(cmd)), mock.Mock(returncode=0))[1])
    ad._LAST_MONITOR_RESERVED_STATE = ("", "", 0.0)

    ad.apply_monitor_reserved(True, monitor_name="eDP-1", force=False)
    ad.apply_monitor_reserved(True, monitor_name="eDP-1", force=False)
    assert len(run_cmds) == 1, f"Periodic identical addreserved should skip redundant fork: {run_cmds}"
    # Explicit force=True (layout switch/reload) still executes immediately
    ad.apply_monitor_reserved(True, monitor_name="eDP-1", force=True)
    assert len(run_cmds) == 2

    # 2. _system_unit_active caches system unit probe for 60s
    ad._SYSTEM_UNIT_ACTIVE_CACHE.clear()
    sys_calls: List[List[str]] = []
    monkeypatch.setattr(ad.shutil, "which", lambda b: "/usr/bin/systemctl" if b == "systemctl" else None)
    monkeypatch.setattr(
        ad.subprocess,
        "run",
        lambda cmd, **_kw: (sys_calls.append(list(cmd)), mock.Mock(returncode=0, stdout="active\n"))[1],
    )
    assert ad._system_unit_active("aitherd-agent.service") is True
    assert ad._system_unit_active("aitherd-agent.service") is True
    assert len(sys_calls) == 1, "60s TTL cache must avoid repeated systemctl is-active forks"

    # 3. _find_awdesk_main_pid reuses _read_proc_snapshot instead of raw /proc iterdir
    snap_calls: List[int] = []
    fake_exe = str(ad.HOME / ".local" / "share" / "awdesk" / "current" / "aitheros")
    monkeypatch.setattr(
        ad,
        "_read_proc_snapshot",
        lambda _root: (snap_calls.append(1), [(1001, [fake_exe, "--type=zygote"]), (1002, [fake_exe, "--background"])])[1],
    )
    assert ad._find_awdesk_main_pid() == 1002
    assert len(snap_calls) == 1

    # 4. _enforce_fairy_pins fast-exits when no Desk/fairy overlay clients exist (zero hypr_batch calls)
    batch_calls: List[Any] = []
    fake_wm = types.SimpleNamespace(
        list_clients=lambda: [{"address": "0x1", "class": "foot", "title": "shell"}],
        hypr_batch=lambda cmds: batch_calls.append(cmds),
    )
    monkeypatch.setattr(ad, "_awnix_wm", fake_wm)
    assert ad._enforce_fairy_pins(home=tmp_path) == 0
    assert batch_calls == []

    # 5. Source invariants: lean watcher intervals (1.0s wait, 6s fairy, 30s reconcile, adaptive mem) + awdive batched
    ad_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    assert "while not stop_evt.wait(1.0):" in ad_src
    assert "if tick % 6 == 0" in ad_src
    assert "if tick % 30 == 0" in ad_src
    assert "apply_cond.wait(timeout=2.0)" in ad_src
    assert "srv.serve_forever(poll_interval=1.0)" in ad_src
    assert '"awdive.service",' in ad_src


# ── 6. Micro-Wave 2: `awnix-calm`, `awnix-uprize-desktop`, `awnix-fairy-voice` ─


def test_awnix_calm_flock_singleton_and_idle_loop_optimizations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    calm = _load_script("awnix_calm_perf_test", "awnix-calm")
    lock_file = tmp_path / "awnix-calm.daemon.lock"

    # 1. Atomic flock singleton guard blocks concurrent duplicate daemon instances
    fh1 = calm.acquire_daemon_singleton_lock(lock_file)
    assert fh1 is not None
    try:
        assert str(os.getpid()) in lock_file.read_text(encoding="utf-8")
        assert calm.acquire_daemon_singleton_lock(lock_file) is None

        # Second run_daemon call while lock is held exits cleanly with rc=0 without running loop
        t0 = time.monotonic()
        rc_dup = calm.run_daemon(lock_path=lock_file)
        assert rc_dup == 0
        assert (time.monotonic() - t0) < 1.0
    finally:
        calm.release_daemon_singleton_lock(fh1)

    # Lock is cleanly re-acquirable after release
    fh2 = calm.acquire_daemon_singleton_lock(lock_file)
    assert fh2 is not None
    calm.release_daemon_singleton_lock(fh2)

    # 2. on_focus_change skips /proc scan when no processes are calmed
    scan_calls: List[int] = []
    monkeypatch.setattr(calm, "scan_user_processes", lambda *_a, **_kw: (scan_calls.append(1), {})[1])
    eng = calm.CalmEngine(cfg_path=tmp_path / "calm.json", st_path=tmp_path / "state.json")
    assert eng.on_focus_change(4242, "") == []
    assert scan_calls == [], "on_focus_change must not walk /proc when calmed set is empty"

    # 3. tick() skips pw-dump fork (detect_pipewire_pids) when system is smooth & nothing is calmed
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "meminfo").write_text(
        "MemTotal:       32000000 kB\nMemAvailable:   24000000 kB\nSwapTotal: 8000000 kB\nSwapFree: 8000000 kB\n",
        encoding="utf-8",
    )
    (proc / "swaps").write_text("Filename\tType\tSize\tUsed\tPriority\n", encoding="utf-8")
    (proc / "loadavg").write_text("0.20 0.15 0.10 1/200 1000\n", encoding="utf-8")
    pw_calls: List[int] = []
    monkeypatch.setattr(calm, "detect_pipewire_pids", lambda *_a, **_kw: (pw_calls.append(1), set())[1])
    eng_smooth = calm.CalmEngine(
        cfg_path=tmp_path / "calm.json",
        st_path=tmp_path / "state.json",
        proc_root=proc,
        psu_dir=tmp_path / "psu",
        thermal_dir=tmp_path / "thermal",
        nproc=8,
    )
    snap = eng_smooth.tick(now=100.0, fg_window={"pid": 100, "class": "foot"}, procs_override={})
    assert snap["active_calming"] is False
    assert pw_calls == [], "smooth idle tick must skip pw-dump fork"

    # 4. mtime-cached config loader skips repeated JSON reads when file is unchanged
    cfg_p = tmp_path / "calm.json"
    cfg_p.write_text(json.dumps({"enabled": True, "tick_seconds": 12.0}), encoding="utf-8")
    cache: Dict[str, Any] = {}
    orig_load = calm.load_config
    load_n = {"n": 0}
    monkeypatch.setattr(calm, "load_config", lambda p=None: (load_n.__setitem__("n", load_n["n"] + 1), orig_load(p))[1])
    c1 = calm._load_config_cached(cache, cfg_p)
    c2 = calm._load_config_cached(cache, cfg_p)
    assert c1["tick_seconds"] == 12.0 and c2["tick_seconds"] == 12.0
    assert load_n["n"] == 1


def test_awnix_uprize_desktop_visibility_occlusion_gate_and_lean_webkit(monkeypatch: pytest.MonkeyPatch):
    ud = _load_script("awnix_uprize_perf_mw2_test", "awnix-uprize-desktop")

    # 1. Visibility + occlusion gate helper
    assert ud.should_push_os_state(True, False) is True
    assert ud.should_push_os_state(False, False) is False
    assert ud.should_push_os_state(True, True) is False
    assert ud.should_push_os_state(False, True) is False
    assert ud.should_push_os_state(False, True, force=True) is True

    # 2. WebKit memory cap resolver (defaults inside 256-384 MiB, clamps env overrides)
    monkeypatch.delenv("AWNIX_UPRIZE_WEBKIT_MEM_LIMIT_MB", raising=False)
    default_mb = ud.resolve_webkit_memory_limit_mb()
    assert 256 <= default_mb <= 384
    monkeypatch.setenv("AWNIX_UPRIZE_WEBKIT_MEM_LIMIT_MB", "256")
    assert ud.resolve_webkit_memory_limit_mb() == 256
    monkeypatch.setenv("AWNIX_UPRIZE_WEBKIT_MEM_LIMIT_MB", "9999")
    assert ud.resolve_webkit_memory_limit_mb() == 512

    # 3. configure_lean_webkit applies DOCUMENT_VIEWER, MemoryPressureSettings, ON_DEMAND & MALLOC_ARENA_MAX=2
    applied: Dict[str, Any] = {}

    class _FakeMPS:
        def set_memory_limit(self, v):
            applied["mem_limit"] = v

        def set_conservative_threshold(self, v):
            applied["cons"] = v

        def set_strict_threshold(self, v):
            applied["strict"] = v

        def set_poll_interval(self, v):
            applied["poll"] = v

        def set_kill_threshold(self, v):
            applied["kill"] = v

    class _FakeCtx:
        def set_cache_model(self, m):
            applied["cache_model"] = m

        def set_memory_pressure_settings(self, mps):
            applied["ctx_mps"] = mps

    class _FakeSession:
        def set_memory_pressure_settings(self, mps):
            applied["session_mps"] = mps

    class _FakeSettings:
        def set_enable_page_cache(self, v):
            applied["page_cache"] = v

        def set_hardware_acceleration_policy(self, p):
            applied["hw_accel"] = p

    fake_ctx = _FakeCtx()
    fake_webkit = types.SimpleNamespace(
        WebContext=types.SimpleNamespace(get_default=lambda: fake_ctx),
        CacheModel=types.SimpleNamespace(DOCUMENT_VIEWER="DOCUMENT_VIEWER"),
        HardwareAccelerationPolicy=types.SimpleNamespace(ON_DEMAND="ON_DEMAND", ALWAYS="ALWAYS"),
        MemoryPressureSettings=_FakeMPS,
    )
    res = ud.configure_lean_webkit(
        fake_webkit,
        session=_FakeSession(),
        settings=_FakeSettings(),
        memory_limit_mb=320,
    )
    assert res["ok"] is True
    assert res["cache_model_applied"] is True
    assert res["memory_pressure_applied"] is True
    assert applied["cache_model"] == "DOCUMENT_VIEWER"
    assert applied["mem_limit"] == 320
    assert applied["cons"] == 0.55 and applied["strict"] == 0.80
    assert applied["poll"] == 15.0 and applied["kill"] == 0.0
    assert applied["page_cache"] is False
    assert applied["hw_accel"] == "ON_DEMAND"
    assert "session_mps" in applied and "ctx_mps" in applied
    assert os.environ.get("MALLOC_ARENA_MAX") == "2"

    # 4. Occlusion watcher dirty-flag lifecycle & source wiring
    w = ud._HyprOcclusionWatcher()
    assert w.consume_dirty() is True
    assert w.consume_dirty() is False
    w.mark_dirty()
    assert w.consume_dirty() is True

    ud_src = (LINUX_DIR / "awnix-uprize-desktop").read_text(encoding="utf-8")
    assert 'os.environ.setdefault("MALLOC_ARENA_MAX", "2")' in ud_src
    assert "configure_lean_webkit(WebKit, session=session, settings=settings)" in ud_src
    assert "should_push_os_state(win_vis, self._occluded)" in ud_src
    assert "self.win.is_visible()" in ud_src


def test_awnix_fairy_voice_cached_mic_mute_idle_backoff_and_zero_50hz_wpctl(monkeypatch: pytest.MonkeyPatch):
    fv = _load_script("awnix_fairy_voice_perf_mw2_test", "awnix-fairy-voice")

    # 1. Smooth stepped idle backoff helper
    seq = [fv.compute_idle_backoff_s(i, base_s=1.0, max_s=5.0) for i in range(8)]
    assert seq[0] == 1.0
    assert seq[-1] == 5.0
    assert all(seq[i] <= seq[i + 1] for i in range(len(seq) - 1))
    assert fv.compute_idle_backoff_s(10, base_s=2.0, max_s=8.0) == 8.0

    # 2. Interruptible sleep wakes immediately when stop event is set
    ev = threading.Event()
    ev.set()
    t0 = time.monotonic()
    fv._sleep_interruptible({"flag": True, "event": ev}, 5.0)
    assert (time.monotonic() - t0) < 0.25

    # 3. _cached_is_mic_muted & _cached_voice_room_active coalesce rapid hot-loop calls
    mute_calls = {"n": 0}
    room_calls = {"n": 0}
    fv._MIC_MUTE_CACHE.update({"ts": 0.0, "muted": False})
    fv._VOICE_ROOM_CACHE.update({"ts": 0.0, "active": False})
    monkeypatch.setattr(fv, "_is_mic_muted", lambda: (mute_calls.__setitem__("n", mute_calls["n"] + 1), False)[1])
    monkeypatch.setattr(fv, "_voice_room_active", lambda: (room_calls.__setitem__("n", room_calls["n"] + 1), False)[1])
    for _ in range(20):
        assert fv._cached_is_mic_muted(ttl_s=1.5) is False
        assert fv._cached_voice_room_active(ttl_s=0.5) is False
    assert mute_calls["n"] == 1, f"expected 1 wpctl probe across 20 calls, got {mute_calls['n']}"
    assert room_calls["n"] == 1, f"expected 1 voice-room probe across 20 calls, got {room_calls['n']}"
    assert fv._cached_is_mic_muted(ttl_s=1.5, force=True) is False
    assert mute_calls["n"] == 2

    # 4. _listen_one_utterance over 60 x 20ms frames must NOT fork wpctl 60 times!
    import io

    mute_calls["n"] = 0
    room_calls["n"] = 0
    fv._MIC_MUTE_CACHE.update({"ts": 0.0, "muted": False})
    fv._VOICE_ROOM_CACHE.update({"ts": 0.0, "active": False})
    fv._SPEAKING_EV.clear()
    fv._LAST_SPOKE_MONO = 0.0

    class _FakePwRecord:
        def __init__(self) -> None:
            self.stdout = io.BytesIO(b"\x00\x00" * (fv.FRAME_SAMPLES * 60))

        def terminate(self) -> None:
            return None

        def wait(self, timeout=None) -> int:
            return 0

        def kill(self) -> None:
            return None

    monkeypatch.setattr(fv.subprocess, "Popen", lambda *a, **kw: _FakePwRecord())
    res = fv._listen_one_utterance(max_wait_s=5.0, active_convo=False)
    assert res is None
    assert mute_calls["n"] <= 2, f"Hot 20ms audio loop forked wpctl {mute_calls['n']} times for 60 frames!"
    assert room_calls["n"] <= 2, f"Hot 20ms audio loop polled voice_room {room_calls['n']} times for 60 frames!"

    # 5. C-accelerated _frame_rms exactness
    import struct

    pcm_const = struct.pack("<320h", *([1000] * 320))
    assert abs(fv._frame_rms(pcm_const) - 1000.0) < 1e-6
    assert fv._frame_rms(b"") == 0.0

    # 6. Source invariants: idle backoff, gated card polling, MALLOC_ARENA_MAX=2
    fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
    assert 'os.environ.setdefault("MALLOC_ARENA_MAX", "2")' in fv_src
    assert "card_poll_s = 12.0 if is_idle_muted else 6.0" in fv_src
    assert "compute_idle_backoff_s(idle_streak, base_s=1.0, max_s=5.0)" in fv_src
    assert "if (metric_tick % 25) == 0" in fv_src


# ── 7. Wave 2A: `awnix-strata-indexer`, `awnix-window-fx`, `--bubble` TTL, `/api/projects|workspaces` ─


def test_strata_indexer_pruning_checkpoint_db_reset_and_unit_caps(tmp_path: Path):
    si = _load_script("awnix_strata_indexer_w2a_test", "awnix-strata-indexer")

    # 1. Heavy dir & giant binary blob pruning rules
    for bad in (
        "/proj/node_modules/pkg/index.js",
        "/proj/.git/objects/ab/1234",
        "/proj/.next/cache/webpack/a",
        "/proj/target/debug/bin",
        "/proj/__pycache__/foo.pyc",
        "/proj/.worktrees/foo/bar.py",
        "/proj/.venv/lib/python3.13/x.py",
        "/home/u/.cargo/registry/index",
        "/home/u/.rustup/toolchains/stable",
        "/models/qwen-27b.gguf",
        "/models/weights.safetensors",
        "/videos/demo.mp4",
    ):
        assert si.should_prune_path(bad) is True, f"expected {bad} to be pruned"
    assert si.should_prune_path("/docs/architecture.md") is False
    assert si.should_prune_path("/downloads/invoice.pdf") is False

    # 2. Stale out-of-scope DB root pruning (targeted delete vs bloated DB fast reset)
    import sqlite3

    db_small = tmp_path / "files_small.db"
    conn = sqlite3.connect(str(db_small))
    conn.execute("CREATE TABLE roots (node_id TEXT, root TEXT, file_count INTEGER)")
    conn.execute("CREATE TABLE files (root TEXT, path TEXT)")
    conn.execute("INSERT INTO roots VALUES ('n1', '/keep', 10), ('n1', '/stale/home', 500)")
    conn.execute("INSERT INTO files VALUES ('/keep', '/keep/a.txt'), ('/stale/home', '/stale/home/b.txt')")
    conn.commit()
    conn.close()
    res_p = si.prune_stale_db_roots(db_small, ["/keep"], "n1", max_db_bytes=10 * 1024 * 1024)
    assert res_p["action"] == "pruned"
    assert res_p["stale_roots"] == ["/stale/home"]
    conn2 = sqlite3.connect(str(db_small))
    assert conn2.execute("SELECT root FROM roots").fetchall() == [("/keep",)]
    assert conn2.execute("SELECT path FROM files").fetchall() == [("/keep/a.txt",)]
    conn2.close()

    # Bloated DB exceeding max_db_bytes with massive stale legacy root resets atomically
    db_big = tmp_path / "files_big.db"
    conn_b = sqlite3.connect(str(db_big))
    conn_b.execute("CREATE TABLE roots (node_id TEXT, root TEXT, file_count INTEGER)")
    conn_b.execute("INSERT INTO roots VALUES ('n1', '/stale/home', 3171530)")
    conn_b.commit()
    conn_b.close()
    res_r = si.prune_stale_db_roots(db_big, ["/keep"], "n1", max_db_bytes=128)
    assert res_r["action"] == "reset"
    assert not db_big.exists()

    # 3. Resumable mtime checkpoint skips unchanged roots and detects new files immediately
    r1 = tmp_path / "root1"
    r1.mkdir()
    (r1 / "a.txt").write_text("hi", encoding="utf-8")
    (r1 / "node_modules").mkdir()
    (r1 / "node_modules" / "ignored.js").write_text("x", encoding="utf-8")
    fp1 = si.compute_roots_fingerprint([str(r1)])
    cp_file = tmp_path / "cp.json"
    cp = {"schema": 1, "roots": {str(r1): {"pushed_at": time.time(), "fingerprint": fp1[str(r1)]}}}
    si.save_checkpoint(cp, cp_file)
    loaded_cp = si.load_checkpoint(cp_file)
    assert si.roots_needing_sync([str(r1)], fp1, loaded_cp) == []
    assert si.roots_needing_sync([str(r1)], fp1, loaded_cp, force=True) == [str(r1)]
    # Adding a real file dirties the root fingerprint
    (r1 / "b.txt").write_text("changed", encoding="utf-8")
    fp2 = si.compute_roots_fingerprint([str(r1)])
    assert si.roots_needing_sync([str(r1)], fp2, loaded_cp) == [str(r1)]

    # 4. systemd unit enforces MALLOC_ARENA_MAX=2, MemoryMax, and tight TimeoutStartSec
    svc_txt = (LINUX_DIR / "awnix-strata-index.service").read_text(encoding="utf-8")
    assert "Environment=MALLOC_ARENA_MAX=2" in svc_txt
    assert "MemoryMax=" in svc_txt
    assert "MemoryHigh=" in svc_txt
    assert "TimeoutStartSec=120" in svc_txt


def test_window_fx_idle_memory_reclaim_and_malloc_arena():
    fx = _load_script("awnix_window_fx_w2a_test", "awnix-window-fx")
    fx_src = (LINUX_DIR / "awnix-window-fx").read_text(encoding="utf-8")
    assert 'os.environ.setdefault("MALLOC_ARENA_MAX", "2")' in fx_src
    assert "detach_buffers" in fx_src

    eng = fx.BurstEngine()
    b = eng.spawn_out(10, 20, 400, 300, now_t=1.0)
    assert b is not None
    b.predecoded_rgba = (b"\xff" * 64, 4, 4)
    b.gl_tex_id = 77

    # While active, idle reclaim must NOT hide or detach
    events: List[str] = []
    fake_renderer = types.SimpleNamespace(
        release_idle_resources=lambda e: (events.append(f"tex:{e.drain_expired_textures()}"), 1)[1]
    )
    fake_gl = types.SimpleNamespace(
        make_current=lambda: events.append("make_current"),
        detach_buffers=lambda: events.append("detach_buffers"),
    )
    fake_win = types.SimpleNamespace(set_visible=lambda v: events.append(f"visible:{v}"))

    r_busy = fx.release_idle_memory(
        engine=eng, renderer=fake_renderer, gl_area=fake_gl, window=fake_win, trim_malloc=False
    )
    assert r_busy["skipped_active"] is True
    assert events == []

    # After burst expires, prune clears RGBA + particle lists & queues GL texture; reclaim frees everything
    assert eng.prune(2.0) is False
    assert b.predecoded_rgba is None and b.particles == [] and b.smoke_puffs == []
    r_idle = fx.release_idle_memory(
        engine=eng, renderer=fake_renderer, gl_area=fake_gl, window=fake_win, trim_malloc=True
    )
    assert r_idle["skipped_active"] is False
    assert r_idle["textures_freed"] == 1
    assert r_idle["buffers_detached"] is True
    assert r_idle["window_hidden"] is True
    assert events == ["make_current", "tex:[77]", "detach_buffers", "visible:False"]


def test_fairy_voice_bubble_ttl_watchdog_orphan_reaper_and_chatterbox_allowlist(tmp_path: Path):
    fv = _load_script("awnix_fairy_voice_w2a_test", "awnix-fairy-voice")

    # 1. Non-persistent and persistent bubbles both enforce finite idle & hard ceiling TTLs
    idle_np, ceil_np = fv.resolve_bubble_ttls(False)
    idle_p, ceil_p = fv.resolve_bubble_ttls(True)
    assert 15.0 <= idle_np <= 120.0
    assert 60.0 <= idle_p <= ceil_p <= 3600.0
    assert fv.should_expire_bubble(
        now_mono=100.0, started_mono=10.0, last_interaction_mono=10.0, persistent=False
    ) == (True, "idle_ttl")
    # Persistent hovered bubble does not expire at idle_ttl, but DOES expire at hard_ceiling
    assert fv.should_expire_bubble(
        now_mono=700.0, started_mono=10.0, last_interaction_mono=10.0, persistent=True, hovered=True
    ) == (False, "")
    assert fv.should_expire_bubble(
        now_mono=700.0, started_mono=10.0, last_interaction_mono=10.0, persistent=True, hovered=False
    ) == (True, "idle_ttl")
    assert fv.should_expire_bubble(
        now_mono=2000.0, started_mono=10.0, last_interaction_mono=1999.0, persistent=True, hovered=True
    ) == (True, "hard_ceiling")
    assert fv.should_expire_bubble(
        now_mono=15.0, started_mono=10.0, last_interaction_mono=15.0, persistent=True, superseded=True
    ) == (True, "superseded")

    # 2. _reap_orphan_bubble_processes reaps superseded + 3h-stuck orphans & cleans old payload JSONs
    fake_proc = tmp_path / "proc"
    fake_proc.mkdir()
    (fake_proc / "uptime").write_text("50000.00 10000.00\n", encoding="utf-8")
    rt = tmp_path / "rt"
    rt.mkdir()
    (rt / "awnix-fairy-bubble.pid").write_text("5002", encoding="utf-8")
    # PID 5001: superseded orphan (not owner 5002)
    p1 = fake_proc / "5001"
    p1.mkdir()
    (p1 / "cmdline").write_bytes(b"/usr/bin/python3\x00/usr/local/bin/awnix-fairy-voice\x00--bubble\x00")
    (p1 / "stat").write_text("5001 (python3) S 1 5001 5001 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 4990000 0 0\n", encoding="utf-8")
    # PID 5002: current owner, but stuck for 3.5 hours (started at tick 3700000 -> age ~13000s)
    p2 = fake_proc / "5002"
    p2.mkdir()
    (p2 / "cmdline").write_bytes(b"/usr/bin/python3\x00/usr/local/bin/awnix-fairy-voice\x00--bubble\x00")
    (p2 / "stat").write_text("5002 (python3) S 1 5002 5002 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 3700000 0 0\n", encoding="utf-8")
    # Stale payload file >1h old
    old_payload = rt / "awnix-fairy-bubble-payload-999-1.json"
    old_payload.write_text("{}", encoding="utf-8")
    os.utime(old_payload, (1000.0, 1000.0))

    killed: List[tuple] = []
    out = fv._reap_orphan_bubble_processes(
        proc_root=fake_proc,
        runtime_dir=rt,
        max_age_s=1800.0,
        now_ts=10000.0,
        kill_fn=lambda pid, sig: killed.append((pid, sig)),
        my_pid=9999,
    )
    assert set(out["reaped_pids"]) == {5001, 5002}
    assert len(killed) == 2
    assert old_payload.name in out["cleaned_payloads"]
    assert not old_payload.exists()

    # 3. Preserve commit 15aa675 Chatterbox voice allowlist untouched
    fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
    assert 'if raw_agent not in ("aither", "athena", "atlas", "demiurge", "hera", "iris", "lyra", "saga", "vera"):' in fv_src
    assert 'voice_tag = f"chatterbox:{raw_agent}"' in fv_src


def test_uprize_desktop_projects_and_workspaces_api_routes():
    ud = _load_script("awnix_uprize_proj_ws_test", "awnix-uprize-desktop")
    with (
        mock.patch.object(ud, "platform_invoke", return_value={"ok": True, "available": True, "result": {"ok": True}}),
        mock.patch.object(ud, "collect_os_snapshot", return_value={"services": {}, "workspaces": [{"id": 1, "active": True}]}),
    ):
        c1, d1 = ud.platform_route("GET", "/api/projects", {}, {})
        assert c1 == 200 and d1["ok"] is True and isinstance(d1.get("projects"), list)

        c2, d2 = ud.platform_route("GET", "/api/workspaces", {"limit": ["12"]}, {})
        assert c2 == 200 and d2["ok"] is True and isinstance(d2.get("workspaces"), list)

        c3, d3 = ud.platform_route("GET", "/api/workspaces/acme/swarms/overview", {}, {})
        assert c3 == 200 and d3["ok"] is True and d3["workspace"] == "acme"

        c4, d4 = ud.platform_route("GET", "/api/projects/acme/uprize-roles", {}, {})
        assert c4 == 200 and d4["ok"] is True and d4["org"] == "acme"

        c5, d5 = ud.platform_route("POST", "/api/projects/acme/hydra-ops/brief/approve-batch", {}, {"card_ids": []})
        assert c5 == 200 and d5["ok"] is True

        # Path traversal / invalid slugs rejected with 400
        c_bad, _ = ud.platform_route("GET", "/api/projects/..%2Fetc/uprize-roles", {}, {})
        assert c_bad == 400
        c_bad_ws, _ = ud.platform_route("GET", "/api/workspaces/bad;rm/swarms/overview", {}, {})
        assert c_bad_ws == 400


# ── 8. Static Syntax & Portability Hygiene on All Owned Files ───────────────


def test_owned_files_syntax_lf_and_portability():
    py_files = (
        TESTS_DIR / "conftest.py",
        TESTS_DIR / "test_awnix_perf_and_singleton.py",
        LINUX_DIR / "awnix-artcraft",
        LINUX_DIR / "awnix-a2ui-host",
        LINUX_DIR / "aither-desktop",
        LINUX_DIR / "awnix-calm",
        LINUX_DIR / "awnix-uprize-desktop",
        LINUX_DIR / "awnix-fairy-voice",
        LINUX_DIR / "awnix-strata-indexer",
        LINUX_DIR / "awnix-window-fx",
    )
    strict_brand_files = {
        "conftest.py",
        "test_awnix_perf_and_singleton.py",
        "awnix-artcraft",
        "awnix-a2ui-host",
        "aither-desktop",
        "awnix-calm",
        "awnix-strata-indexer",
        "awnix-window-fx",
    }
    for pf in py_files:
        raw = pf.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {pf}"
        py_compile.compile(str(pf), doraise=True)
        txt = raw.decode("utf-8")
        assert ("/home/" + "wzns") not in txt, f"Hardcoded owner home in {pf}"
        assert ("/run/user/" + "1000") not in txt, f"Hardcoded UID path in {pf}"
        if pf.name in strict_brand_files:
            assert ("Ae" + "ther") not in txt, f"Forbidden spelling in {pf}"

    svc_file = LINUX_DIR / "awnix-strata-index.service"
    assert b"\r\n" not in svc_file.read_bytes(), "CRLF found in awnix-strata-index.service"

    sh_file = LINUX_DIR / "awnix-open-app"
    raw_sh = sh_file.read_bytes()
    assert b"\r\n" not in raw_sh, "CRLF found in awnix-open-app"
    chk = subprocess.run(["bash", "-n", str(sh_file)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, f"bash -n failed on awnix-open-app: {chk.stderr}"
