"""Performance & 60fps regression tests for desktop/linux/awnix-capture."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

try:
    import cairo  # type: ignore
except ImportError:  # pragma: no cover - optional on headless ubuntu CI without pycairo
    cairo = None  # type: ignore

_NEED_CAIRO = pytest.mark.skipif(cairo is None, reason="pycairo not installed")


LINUX_DIR = Path(__file__).resolve().parent.parent
CAPTURE_BIN = LINUX_DIR / "awnix-capture"


def _load_capture(name: str = "awnix_capture_perf_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(CAPTURE_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_capture_monitor_png_uses_grim_l0_with_graceful_fallback(tmp_path: Path, monkeypatch):
    cap = _load_capture("awnix_capture_perf_grim_test")
    monkeypatch.setattr(cap.shutil, "which", lambda cmd: "/usr/bin/grim" if cmd == "grim" else None)

    seen_cmds: list[list[str]] = []

    def fake_run_ok(cmd, **_kw):
        seen_cmds.append(list(cmd))
        Path(cmd[-1]).write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return subprocess.CompletedProcess(cmd, 0)

    out1 = tmp_path / "fast.png"
    with mock.patch.object(cap.subprocess, "run", side_effect=fake_run_ok):
        assert cap.capture_monitor_png({"name": "eDP-1"}, out1) is True
    assert seen_cmds == [["grim", "-l", "0", "-o", "eDP-1", str(out1)]]

    # Older grim rejecting -l 0 retries cleanly without -l
    seen_retry: list[list[str]] = []

    def fake_run_fallback(cmd, **_kw):
        seen_retry.append(list(cmd))
        if "-l" in cmd:
            return subprocess.CompletedProcess(cmd, 1)
        Path(cmd[-1]).write_bytes(b"\x89PNG\r\n\x1a\nfallback")
        return subprocess.CompletedProcess(cmd, 0)

    out2 = tmp_path / "fallback.png"
    with mock.patch.object(cap.subprocess, "run", side_effect=fake_run_fallback):
        assert cap.capture_monitor_png({"name": "HDMI-A-1"}, out2) is True
    assert seen_retry == [
        ["grim", "-l", "0", "-o", "HDMI-A-1", str(out2)],
        ["grim", "-o", "HDMI-A-1", str(out2)],
    ]

    # Explicit compression=None invokes grim without -l (for compact full-screen CLI saves)
    seen_default: list[list[str]] = []
    out3 = tmp_path / "default.png"
    with mock.patch.object(cap.subprocess, "run", side_effect=lambda cmd, **_kw: (seen_default.append(list(cmd)), Path(cmd[-1]).write_bytes(b"png"), subprocess.CompletedProcess(cmd, 0))[2]):
        assert cap.capture_monitor_png({"name": "eDP-1"}, out3, compression=None) is True
    assert seen_default == [["grim", "-o", "eDP-1", str(out3)]]


@_NEED_CAIRO
def test_prescaled_overlay_cache_dimensions_dimming_and_fast_frame_time():
    cap = _load_capture("awnix_capture_perf_cache_test")
    img_w, img_h = 2560, 1600
    w, h = 1920, 1200

    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, img_w, img_h)
    c0 = cairo.Context(surf)
    c0.set_source_rgb(0.8, 0.8, 0.8)
    c0.paint()

    deep_rgb = (0.05, 0.06, 0.09)
    bg_bright, bg_dimmed = cap._build_scaled_overlay_cache(surf, w, h, deep_rgb, dim_alpha=0.44)
    assert (bg_bright.get_width(), bg_bright.get_height()) == (w, h)
    assert (bg_dimmed.get_width(), bg_dimmed.get_height()) == (w, h)

    # Verify dimmed cache actually bakes the ~44% dark tint compared to bright cache
    bright_data = bg_bright.get_data()
    dimmed_data = bg_dimmed.get_data()
    mid_off = (h // 2) * bg_bright.get_stride() + (w // 2) * 4
    bright_r = bright_data[mid_off + 2]
    dimmed_r = dimmed_data[mid_off + 2]
    assert bright_r >= 195
    assert 95 <= dimmed_r <= 135 < bright_r

    # Benchmark full frame blit + clipped preview rect + bounded 4x loupe
    dst = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    scratch = None
    times_ms = []
    for _ in range(10):
        ctx = cairo.Context(dst)
        t0 = time.perf_counter()
        ctx.set_operator(cairo.OPERATOR_SOURCE)
        ctx.set_source_surface(bg_dimmed, 0, 0)
        ctx.paint()
        ctx.set_operator(cairo.OPERATOR_OVER)

        ctx.save()
        ctx.rectangle(300, 200, 800, 500)
        ctx.clip()
        ctx.set_operator(cairo.OPERATOR_SOURCE)
        ctx.set_source_surface(bg_bright, 0, 0)
        ctx.paint()
        ctx.restore()

        scratch = cap._draw_loupe_fast(
            ctx, surf, 1176, 776, 1466, 933, deep_rgb, loupe_r=56, zoom=4.0, scratch_surf=scratch
        )
        times_ms.append((time.perf_counter() - t0) * 1000.0)

    avg_ms = sum(times_ms) / len(times_ms)
    # Must stay dramatically below the 60fps 16.6ms budget (typically ~1-3ms)
    assert avg_ms < 16.0, f"Expected <16ms/frame for 60fps overlay, got {avg_ms:.2f}ms"


@_NEED_CAIRO
def test_fast_loupe_bounded_scratch_reuse_edge_clamping_and_alignment():
    cap = _load_capture("awnix_capture_perf_loupe_test")
    img_w, img_h = 320, 200
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, img_w, img_h)
    c0 = cairo.Context(surf)
    c0.set_source_rgb(0.1, 0.1, 0.1)
    c0.paint()
    # Paint a 3x3 marker block centered at (120, 80) in #38BDF8
    c0.set_source_rgb(0x38 / 255.0, 0xBD / 255.0, 0xF8 / 255.0)
    c0.rectangle(119, 79, 3, 3)
    c0.fill()

    dst = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 400)
    ctx = cairo.Context(dst)
    deep_rgb = (0.05, 0.06, 0.09)
    scratch1 = cap._draw_loupe_fast(ctx, surf, 200, 200, 120, 80, deep_rgb, loupe_r=56, zoom=4.0)
    assert scratch1.get_width() <= 36 and scratch1.get_height() <= 36

    # Pixel right at loupe center (200, 200) must match #38BDF8
    hx = cap._sample_surface_hex(dst.get_data(), dst.get_stride(), 400, 400, 200, 200, is_bgra=True)
    assert hx == "#38BDF8"

    # Reuses existing scratch surface cleanly and handles screen-corner coordinates safely
    scratch2 = cap._draw_loupe_fast(
        ctx, surf, 80, 80, 0, 0, deep_rgb, loupe_r=56, zoom=4.0, scratch_surf=scratch1
    )
    assert scratch2 is scratch1
    scratch3 = cap._draw_loupe_fast(
        ctx, surf, 300, 300, img_w - 1, img_h - 1, deep_rgb, loupe_r=56, zoom=4.0, scratch_surf=scratch2
    )
    assert scratch3 is scratch1


def test_frame_draw_coalescer_60fps_burst_and_clean_cancel():
    cap = _load_capture("awnix_capture_perf_coalesce_test")
    now = [100.0]
    draws = [0]
    timers: dict[int, tuple[int, object]] = {}
    removed: list[int] = []
    next_tid = [1]

    def fake_timeout_add(ms: int, cb):
        tid = next_tid[0]
        next_tid[0] += 1
        timers[tid] = (ms, cb)
        return tid

    def fake_source_remove(tid: int):
        removed.append(tid)
        timers.pop(tid, None)
        return True

    coalescer = cap._FrameDrawCoalescer(
        lambda: draws.__setitem__(0, draws[0] + 1),
        fake_timeout_add,
        fake_source_remove,
        interval_ms=16,
        clock_fn=lambda: now[0],
    )

    # Simulate 240Hz motion burst (240 events over 10ms)
    for _ in range(240):
        now[0] += 0.00004
        coalescer.request()

    # Immediate leading draw fired once; remaining 239 events coalesced into a single pending 16ms timer
    assert draws[0] == 1
    assert len(timers) == 1
    tid, (ms, cb) = next(iter(timers.items()))
    assert ms == 16

    # Fire trailing tick after 16ms -> triggers 1 trailing draw and returns False
    now[0] += 0.016
    timers.pop(tid)
    assert cb() is False
    assert draws[0] == 2
    assert len(timers) == 1

    # No further motion -> next cooldown tick performs 0 draws, returns False, leaves 0 active timers
    tid2, (_ms2, cb2) = next(iter(timers.items()))
    timers.pop(tid2)
    assert cb2() is False
    assert draws[0] == 2
    assert len(timers) == 0

    # Cancel cleans up any active timer cleanly (used by _dismiss_overlay)
    now[0] += 0.02
    coalescer.request()
    assert len(timers) == 1
    pending_tid = next(iter(timers))
    coalescer.cancel()
    assert pending_tid in removed
    assert len(timers) == 0


@_NEED_CAIRO
def test_in_memory_cairo_crop_and_compact_full_png(tmp_path: Path):
    cap = _load_capture("awnix_capture_perf_crop_test")
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 640, 480)
    c0 = cairo.Context(surf)
    c0.set_source_rgb(0.08, 0.10, 0.14)
    c0.paint()
    c0.set_source_rgb(0x38 / 255.0, 0xBD / 255.0, 0xF8 / 255.0)
    c0.rectangle(100, 120, 40, 30)
    c0.fill()

    # Cropped PNG preserves exact dimensions & marker pixel with no .png.tmp leftover
    crop_out = tmp_path / "cropped.png"
    res = cap._crop_cairo_surface_to_png(surf, crop_out, (100, 120, 40, 30))
    assert res == crop_out and crop_out.is_file()
    assert not crop_out.with_suffix(".png.tmp").exists()
    loaded = cairo.ImageSurface.create_from_png(str(crop_out))
    assert (loaded.get_width(), loaded.get_height()) == (40, 30)
    assert cap.sample_png_pixel_hex(crop_out, 5, 5) == "#38BDF8"

    # Full-surface save (rect_px=None) writes compact zlib-compressed PNG (far smaller than 640*480*4=1.2MB raw)
    full_out = tmp_path / "full.png"
    cap._crop_cairo_surface_to_png(surf, full_out, None)
    assert full_out.is_file()
    assert full_out.stat().st_size < 50_000
    loaded_full = cairo.ImageSurface.create_from_png(str(full_out))
    assert (loaded_full.get_width(), loaded_full.get_height()) == (640, 480)


def test_on_draw_and_overlay_perf_contracts():
    raw = CAPTURE_BIN.read_bytes()
    assert b"\r" not in raw, "awnix-capture must be LF-only"
    src = raw.decode("utf-8")

    # on_draw must use pre-scaled 1:1 OPERATOR_SOURCE cache & bounded loupe (never per-frame ctx.scale(sx, sy))
    on_draw_block = src.split("def on_draw(", 1)[1].split("canvas.set_draw_func(on_draw)", 1)[0]
    assert "_build_scaled_overlay_cache(" in on_draw_block
    assert "cairo.OPERATOR_SOURCE" in on_draw_block
    assert "cairo.OPERATOR_OVER" in on_draw_block
    assert "_draw_loupe_fast(" in on_draw_block
    assert "ctx.scale(sx, sy)" not in on_draw_block
    assert "ctx.set_source_surface(surf, 0, 0)" not in on_draw_block

    # Motion & drag-update must go through 60fps coalescer, and _dismiss_overlay cancels it
    dismiss_block = src.split("def _dismiss_overlay(", 1)[1].split("_TOOL_HINTS", 1)[0]
    assert "draw_coalescer.cancel()" in dismiss_block
    motion_drag_block = src.split("def _on_motion(", 1)[1].split("def on_drag_end(", 1)[0]
    assert "_schedule_draw()" in motion_drag_block
    assert "canvas.queue_draw()" not in motion_drag_block

    # _finish_with_crop uses fast in-memory Cairo crop with crop_png_rect fallback
    finish_block = src.split("def _finish_with_crop(", 1)[1].split("def on_activate(", 1)[0]
    assert "_crop_cairo_surface_to_png(" in finish_block
    assert "crop_png_rect(" in finish_block
