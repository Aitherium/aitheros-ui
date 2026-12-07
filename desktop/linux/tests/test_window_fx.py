"""Unit tests for desktop/linux/awnix-window-fx particle physics, cache, and zero-idle timer."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import math
from pathlib import Path
import sys

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
SCRIPT_PATH = LINUX_DIR / "awnix-window-fx"
CONF_PATH = LINUX_DIR / "awnix-user.conf"
SERVICE_PATH = LINUX_DIR / "awnix-window-fx.service"


def _load_window_fx():
    loader = importlib.machinery.SourceFileLoader("awnix_window_fx", str(SCRIPT_PATH))
    spec = importlib.util.spec_from_loader("awnix_window_fx", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["awnix_window_fx"] = mod
    loader.exec_module(mod)
    return mod


fx = _load_window_fx()


def _dist_to_rect(px: float, py: float, x: float, y: float, w: float, h: float) -> float:
    dx = max(x - px, 0.0, px - (x + w))
    dy = max(y - py, 0.0, py - (y + h))
    return math.hypot(dx, dy)


def test_materialize_particles_start_outside_and_converge_to_perimeter():
    x, y, w, h = 200.0, 120.0, 900.0, 600.0
    burst = fx.create_materialize_burst(x, y, w, h, now_t=0.0, seed=42)
    assert burst.kind == "in"
    assert len(burst.particles) == 36
    assert len(burst.smoke_puffs) == 22
    assert burst.duration_s == pytest.approx(0.320)

    # Smoke plumes cover the surface and clear toward 0 alpha
    for puff in burst.smoke_puffs:
        early = fx.sample_smoke_puff(puff, puff.delay_s + puff.duration_s * 0.2, "in")
        late = fx.sample_smoke_puff(puff, puff.delay_s + puff.duration_s * 0.95, "in")
        assert early is not None and late is not None
        assert late[3] < early[3]

    # Sparks converge toward target coordinates
    for p in burst.particles:
        d0 = math.hypot(p.x0 - p.x1, p.y0 - p.y1)
        assert d0 >= 23.0
        mid = fx.sample_particle(p, p.delay_s + p.duration_s * 0.5, "in")
        assert mid is not None
        assert math.hypot(mid[0] - p.x1, mid[1] - p.y1) < d0


def test_dematerialize_particles_start_on_perimeter_and_disperse_outward():
    x, y, w, h = 150.0, 100.0, 800.0, 500.0
    burst = fx.create_dematerialize_burst(x, y, w, h, now_t=0.0, seed=7)
    assert burst.kind == "out"
    assert len(burst.particles) == 44
    assert len(burst.smoke_puffs) == 28
    assert burst.duration_s == pytest.approx(0.360)

    # BAMF smoke puffs expand and drift upward as they evaporate
    for puff in burst.smoke_puffs:
        assert puff.r1 > puff.r0
        assert puff.y1 < puff.y0 + 60.0
        early = fx.sample_smoke_puff(puff, puff.delay_s + puff.duration_s * 0.15, "out")
        late = fx.sample_smoke_puff(puff, puff.delay_s + puff.duration_s * 0.9, "out")
        assert early is not None and late is not None
        assert late[2] > early[2]  # expands
        assert late[3] < early[3]  # evaporates

    for p in burst.particles:
        assert math.hypot(p.x1 - p.x0, p.y1 - p.y0) >= 10.0
        early = fx.sample_particle(p, p.delay_s + p.duration_s * 0.1, "out")
        late = fx.sample_particle(p, p.delay_s + p.duration_s * 0.9, "out")
        assert early is not None and late is not None
        assert late[3] < early[3]  # dissolves smoothly


def test_geometry_cache_normalizes_addresses_and_ignores_overlays():
    cache = fx.WindowGeometryCache()
    count = cache.sync_clients(
        [
            {"address": "0x00ff10", "at": [40, 60], "size": [1000, 700], "class": "chromium-browser", "title": "Docs"},
            {"address": "0x00ff20", "at": [0, 0], "size": [1920, 1080], "class": "awnix-window-fx", "title": ""},
            {"address": "0x00ff30", "at": [10, 10], "size": [100, 100], "class": "Desk", "title": "Aither spirit"},
        ]
    )
    assert count == 1
    box = cache.pop("ff10")
    assert box is not None
    assert (box.x, box.y, box.w, box.h) == (40.0, 60.0, 1000.0, 700.0)
    assert cache.get("0x00ff10") is None


def test_burst_engine_zero_idle_timer_cleanup():
    starts = []
    engine = fx.BurstEngine(on_timer_start=lambda: starts.append(1))
    assert engine.timer_running is False

    engine.spawn_in(100, 100, 500, 400, now_t=1.0)
    engine.spawn_out(100, 100, 500, 400, now_t=1.02)
    assert engine.timer_running is True
    assert len(starts) == 1  # single timer shared across bursts

    assert engine.prune(1.10) is True
    assert engine.timer_running is True

    assert engine.prune(1.50) is False
    assert engine.timer_running is False
    assert engine.snapshot() == []

    # Subsequent burst restarts timer cleanly
    engine.spawn_in(10, 10, 200, 200, now_t=5.0)
    assert engine.timer_running is True
    assert len(starts) == 2


def test_self_test_and_config_portability(capsys: pytest.CaptureFixture[str]):
    assert fx.run_self_test() == 0
    out = capsys.readouterr().out
    assert "awnix-window-fx --self-test: PASS" in out

    conf = CONF_PATH.read_text(encoding="utf-8")
    assert "bezier = materialize, 0.16, 1.0, 0.3, 1.0" in conf
    assert "bezier = dematerialize, 0.4, 0.0, 1.0, 1.0" in conf
    assert "animation = windowsIn, 1, 1.8, materialize, popin 100%" in conf
    assert "animation = windowsOut, 1, 1.5, dematerialize, popin 100%" in conf

    svc = SERVICE_PATH.read_text(encoding="utf-8")
    assert "/home/wzns" not in svc
    assert "ExecStart=%h/.local/bin/awnix-window-fx" in svc


def test_special_workspace_movewindowv2_triggers_dematerialize_and_materialize():
    cache = fx.WindowGeometryCache()
    cache.sync_clients(
        [
            {
                "address": "0xaa11",
                "at": [1500, 72],
                "size": [420, 960],
                "class": "chrome-hlmfknhcfhjjngckfpacgleffckpmphe__sidepanel.html-Default",
                "title": "awcopilot",
                "workspace": {"id": 1, "name": "1"},
            }
        ]
    )
    engine = fx.BurstEngine()

    # Moving to special:awnix-right fires dematerialize ("out")
    res_out = fx.handle_movewindowv2(cache, engine, "aa11", "special:awnix-right", now_t=1.0)
    assert res_out == "out"
    assert len(engine.snapshot()) == 1
    assert engine.snapshot()[0].kind == "out"
    assert all(2.4 <= p.radius <= 4.6 for p in engine.snapshot()[0].particles)

    # Moving back from special:awnix-right to workspace 1 fires materialize ("in")
    res_in = fx.handle_movewindowv2(cache, engine, "aa11", "1", now_t=2.0)
    assert res_in == "in"
    assert any(b.kind == "in" for b in engine.snapshot())


def test_left_rail_uses_materialize_not_slide_right():
    shell_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "RevealerTransitionType.SLIDE_RIGHT" not in shell_src
    assert "RevealerTransitionType.NONE" in shell_src
    assert "rail-materialize" in shell_src
    assert "rail-dematerialize" in shell_src
    assert "_left_rail_fx_rect" in shell_src
    conf_src = CONF_PATH.read_text(encoding="utf-8")
    assert "layerrule = noanim, awnix-shell-left" in conf_src


def test_glsl_shader_and_burst_spec_with_snapshot():
    assert fx.parse_burst_spec("100,80,600,400,out") == (100.0, 80.0, 600.0, 400.0, "out", "")
    assert fx.parse_burst_spec("100,80,600,400,out,/tmp/snap.png") == (
        100.0, 80.0, 600.0, 400.0, "out", "/tmp/snap.png"
    )
    assert "fbm(" in fx.FRAG_SHADER_BODY
    assert "u_has_tex" in fx.FRAG_SHADER_BODY
    assert "cellPx = 10.0" in fx.FRAG_SHADER_BODY
