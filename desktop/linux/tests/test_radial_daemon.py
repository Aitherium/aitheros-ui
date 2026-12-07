"""Tests for awnix-radial pre-warmed daemon socket IPC, async telemetry cache, and hint clamping."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
RADIAL_BIN = LINUX_DIR / "awnix-radial"
RADIAL_SERVICE = LINUX_DIR / "awnix-radial.service"


def _load_radial_module():
    loader = importlib.machinery.SourceFileLoader("awnix_radial_mod", str(RADIAL_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_socket_toggle_show_hide_dispatch_and_speed():
    mod = _load_radial_module()
    received = []
    visible = [False]

    def on_cmd(action: str, arg):
        received.append((action, arg))
        if action == "toggle":
            visible[0] = not visible[0]
        elif action == "show":
            visible[0] = True
        elif action == "hide":
            visible[0] = False

    with tempfile.TemporaryDirectory(prefix="awnix-rad-") as td:
        sock_path = Path(td) / "awnix-radial.sock"
        srv = mod.RadialSocketServer(on_cmd, sock_path=sock_path)
        srv.start()
        try:
            assert mod._send_daemon_command("ping", sock_path=sock_path) is True

            t0 = time.perf_counter()
            assert mod._send_daemon_command("toggle", sock_path=sock_path) is True
            assert mod._send_daemon_command("toggle", sock_path=sock_path) is True
            assert mod._send_daemon_command("show apps", sock_path=sock_path) is True
            assert mod._send_daemon_command("hide", sock_path=sock_path) is True
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            assert received == [
                ("toggle", None),
                ("toggle", None),
                ("show", "apps"),
                ("hide", None),
            ]
            assert visible[0] is False
            assert elapsed_ms < 250.0, f"4 socket round-trips too slow: {elapsed_ms:.1f}ms"
        finally:
            srv.stop()

        assert not sock_path.exists()
        assert mod._send_daemon_command("toggle", sock_path=sock_path) is False


def test_main_uses_fast_socket_client_without_launching_gtk(monkeypatch):
    mod = _load_radial_module()
    received = []

    with tempfile.TemporaryDirectory(prefix="awnix-rad-") as td:
        monkeypatch.setenv("XDG_RUNTIME_DIR", td)
        sock_path = Path(td) / "awnix-radial.sock"
        srv = mod.RadialSocketServer(lambda a, arg: received.append((a, arg)), sock_path=sock_path)
        srv.start()
        try:
            with mock.patch.object(mod, "_run_radial", side_effect=AssertionError("must not cold-start GTK")):
                assert mod.main(["awnix-radial"]) == 0
                assert mod.main(["awnix-radial", "--tier", "media"]) == 0
                assert mod.main(["awnix-radial", "--hide"]) == 0
            assert received == [
                ("toggle", None),
                ("show", "media"),
                ("hide", None),
            ]
        finally:
            srv.stop()


def test_async_telemetry_cache_zero_sync_nvidia_smi_on_get():
    mod = _load_radial_module()
    probe_calls = []
    probe_started = threading.Event()
    allow_probe_finish = threading.Event()

    def slow_gpu_probe() -> str:
        probe_calls.append(time.monotonic())
        probe_started.set()
        allow_probe_finish.wait(timeout=1.0)
        return "5070 4096/12288M · 18%"

    cache = mod.TelemetryCache(
        interval_s=5.0,
        gpu_probe=slow_gpu_probe,
        shell_probe=lambda: "Desk",
    )
    cache.start()
    try:
        assert probe_started.wait(timeout=1.0)
        # Even while nvidia-smi is blocked in background thread, get() must return instantaneously
        # and NEVER invoke subprocess.check_output synchronously.
        with mock.patch.object(subprocess, "check_output", side_effect=AssertionError("sync subprocess forbidden")):
            t0 = time.perf_counter()
            snap = cache.get()
            dt_ms = (time.perf_counter() - t0) * 1000.0
        assert dt_ms < 20.0
        assert snap["shell"] == "Desk"
        assert snap["gpu"] == ""

        allow_probe_finish.set()
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and not cache.get()["gpu"]:
            time.sleep(0.01)
        assert cache.get()["gpu"] == "5070 4096/12288M · 18%"
        assert len(probe_calls) == 1
    finally:
        allow_probe_finish.set()
        cache.stop()


def test_hint_strip_clamped_inside_monitor_width():
    mod = _load_radial_module()
    # Wide monitor, cursor near left edge (cx=220)
    layout = mod._compute_hint_strip_layout(cx=220.0, cy=400.0, width=1920.0, height=1080.0, r_outer=286.0)
    assert layout is not None
    hx, hy, max_w = layout
    assert max_w == 1920 - 48
    assert hx - max_w / 2.0 >= 24.0 - 1e-6
    assert hx + max_w / 2.0 <= 1920.0 - 24.0 + 1e-6
    assert hy == pytest.approx(400.0 + 286.0 + 28.0)

    # Narrow monitor, cursor near right edge
    layout2 = mod._compute_hint_strip_layout(cx=900.0, cy=300.0, width=1024.0, height=768.0, r_outer=286.0)
    assert layout2 is not None
    hx2, _hy2, max_w2 = layout2
    assert max_w2 == 1024 - 48
    assert hx2 - max_w2 / 2.0 >= 24.0 - 1e-6
    assert hx2 + max_w2 / 2.0 <= 1024.0 - 24.0 + 1e-6

    # Too close to bottom -> hidden cleanly
    assert mod._compute_hint_strip_layout(cx=500.0, cy=800.0, width=1920.0, height=1080.0, r_outer=286.0) is None


def test_systemd_service_is_portable():
    text = RADIAL_SERVICE.read_text(encoding="utf-8")
    assert "%h/.local/bin/awnix-radial --daemon" in text
    assert "/home/wzns" not in text
    assert "WantedBy=default.target" in text
