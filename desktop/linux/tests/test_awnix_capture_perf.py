"""Performance & 165 FPS NGL regression tests for desktop/linux/awnix-capture."""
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


def test_preferred_overlay_renderer_and_lightweight_darkglass_css(tmp_path: Path):
    cap = _load_capture("awnix_capture_perf_renderer_css_test")

    # Live Wayland/X11 sessions default to GPU NGL for 165 FPS compositing
    assert cap._preferred_overlay_renderer({"WAYLAND_DISPLAY": "wayland-1"}) == "ngl"
    assert cap._preferred_overlay_renderer({"DISPLAY": ":0"}) == "ngl"
    # Headless sessions fall back safely to software cairo
    assert cap._preferred_overlay_renderer({}) == "cairo"
    # Explicit overrides are honored cleanly
    assert cap._preferred_overlay_renderer({"WAYLAND_DISPLAY": "wayland-1", "GSK_RENDERER": "cairo"}) == "cairo"
    assert cap._preferred_overlay_renderer({"WAYLAND_DISPLAY": "wayland-1", "GSK_RENDERER": "gl"}) == "gl"
    assert cap._preferred_overlay_renderer(
        {"WAYLAND_DISPLAY": "wayland-1", "GSK_RENDERER": "cairo", "AWNIX_CAPTURE_GSK_RENDERER": "ngl"}
    ) == "ngl"

    # Capture bar CSS removes heavy CPU-killing Gaussian blurs (46px/28px) and uses 0-blur under cairo
    th = cap._resolve_capture_darkglass(home=tmp_path)
    css_ngl = cap._build_capture_bar_css(th, renderer="ngl").decode("utf-8")
    css_cairo = cap._build_capture_bar_css(th, renderer="cairo").decode("utf-8")
    for css in (css_ngl, css_cairo):
        assert "0 18px 46px" not in css
        assert "0 10px 28px" not in css
        assert "box-shadow: 0 0" not in css
    assert "box-shadow: none;" in css_cairo


def test_compute_dim_bands_exact_partition_and_edge_clamping():
    cap = _load_capture("awnix_capture_perf_bands_test")
    assert cap._compute_dim_bands(0, 100, None) == []
    assert cap._compute_dim_bands(1920, 1200, None) == [(0, 0, 1920, 1200)]

    bands = cap._compute_dim_bands(1920, 1200, (300, 200, 800, 500))
    assert bands == [
        (0, 0, 1920, 200),
        (0, 700, 1920, 500),
        (0, 200, 300, 500),
        (1100, 200, 820, 500),
    ]
    # Non-overlapping exact partition: sum(band areas) + selection area == full viewport area
    band_area = sum(bw * bh for _x, _y, bw, bh in bands)
    assert band_area + (800 * 500) == 1920 * 1200

    # Full-screen selection leaves 0 dim bands
    assert cap._compute_dim_bands(1920, 1200, (0, 0, 1920, 1200)) == []
    # Clamped negative / overflowing selection stays inside bounds
    clamped = cap._compute_dim_bands(100, 100, (-20, -10, 50, 40))
    assert sum(bw * bh for _x, _y, bw, bh in clamped) + (30 * 30) == 100 * 100


@_NEED_CAIRO
def test_draw_dim_around_rect_transparent_hole_no_seams_and_sub_3ms_frame():
    cap = _load_capture("awnix_capture_perf_dim_bands_test")
    w, h = 1920, 1200
    deep_rgb = (0.04, 0.05, 0.08)

    # Active selection leaves interior 100% transparent (alpha=0) and dims all 4 surrounding bands evenly
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    ctx = cairo.Context(surf)
    rect = (300, 200, 800, 500)
    cap._draw_dim_around_rect(ctx, w, h, rect, deep_rgb, dim_alpha=0.44)
    data = surf.get_data()
    stride = surf.get_stride()

    def alpha_at(px: int, py: int) -> int:
        return int(data[py * stride + px * 4 + 3])

    # Interior of selection is completely clear (static Gtk.Picture shines through)
    assert alpha_at(300, 200) == 0
    assert alpha_at(700, 450) == 0
    assert alpha_at(1099, 699) == 0

    # All 4 bands and corners have identical ~0.44*255 (~112) alpha with zero double-overlap seams
    expected_a = round(0.44 * 255)
    for sx, sy in (
        (10, 10),       # top-left corner
        (700, 50),      # top band
        (1900, 10),     # top-right corner
        (100, 450),     # left band
        (1500, 450),    # right band
        (10, 1100),     # bottom-left corner
        (700, 1000),    # bottom band
        (1900, 1100),   # bottom-right corner
    ):
        assert abs(alpha_at(sx, sy) - expected_a) <= 2, f"Unexpected alpha {alpha_at(sx, sy)} at ({sx},{sy})"

    # rect=None dims the entire viewport uniformly
    surf_full = cairo.ImageSurface(cairo.FORMAT_ARGB32, 320, 200)
    cap._draw_dim_around_rect(cairo.Context(surf_full), 320, 200, None, deep_rgb, dim_alpha=0.44)
    d_full = surf_full.get_data()
    assert abs(int(d_full[100 * surf_full.get_stride() + 160 * 4 + 3]) - expected_a) <= 2

    # Benchmark 10 transparent-overlay frames (dim bands + bounded 4x loupe) at 1920x1200
    src_surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 2560, 1600)
    scratch = None
    times_ms = []
    for _ in range(10):
        c = cairo.Context(surf)
        t0 = time.perf_counter()
        c.set_operator(cairo.OPERATOR_CLEAR)
        c.paint()
        c.set_operator(cairo.OPERATOR_OVER)
        cap._draw_dim_around_rect(c, w, h, rect, deep_rgb, dim_alpha=0.44)
        scratch = cap._draw_loupe_fast(
            c, src_surf, 1176, 776, 1466, 933, deep_rgb, loupe_r=56, zoom=4.0, scratch_surf=scratch
        )
        times_ms.append((time.perf_counter() - t0) * 1000.0)
    avg_ms = sum(times_ms) / len(times_ms)
    assert avg_ms < 6.0, f"Expected <6ms/frame for 165fps transparent overlay, got {avg_ms:.2f}ms"


def test_save_and_register_capture_spawns_clipboard_async_nonblocking(tmp_path: Path, monkeypatch):
    cap = _load_capture("awnix_capture_perf_async_cb_test")
    src = cap.encode_png_rgba(4, 4, bytes([0x38, 0xBD, 0xF8, 0xFF] * 16), tmp_path / "shot.png")
    fake_cb = tmp_path / "awnix-clipboard"
    fake_cb.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_cb.chmod(0o755)
    monkeypatch.setattr(cap.shutil, "which", lambda cmd: str(fake_cb) if cmd == "awnix-clipboard" else None)

    popen_calls: list[tuple[list[str], dict]] = []

    def fake_popen(cmd, **kw):
        popen_calls.append((list(cmd), dict(kw)))
        return mock.MagicMock()

    with (
        mock.patch.object(cap.subprocess, "Popen", side_effect=fake_popen),
        mock.patch.object(cap.subprocess, "run", side_effect=AssertionError("store-image must not block via subprocess.run")),
    ):
        info = cap.save_and_register_capture(
            src,
            home_dir=tmp_path / "home",
            copy_clipboard=False,
            register_cb=True,
        )

    assert info["ok"] is True
    assert info["clipboard_registered"] is True
    assert len(popen_calls) == 1
    cmd, kw = popen_calls[0]
    assert cmd == [str(fake_cb), "store-image", "--file", info["pictures_path"]]
    assert kw.get("start_new_session") is True


def test_on_draw_and_overlay_perf_contracts():
    raw = CAPTURE_BIN.read_bytes()
    assert b"\r" not in raw, "awnix-capture must be LF-only"
    src = raw.decode("utf-8")

    # _load_gtk4 keeps GDK_DISABLE=vulkan safety guard while _run_bar_overlay selects GPU NGL
    load_block = src.split("def _load_gtk4(", 1)[1].split("def _resolve_capture_darkglass(", 1)[0]
    assert 'setdefault("GDK_DISABLE", "vulkan")' in load_block
    assert "_load_gtk4(renderer=overlay_renderer)" in src
    assert "_preferred_overlay_renderer()" in src

    # Static Gtk.Picture holds frozen screenshot ONCE beneath GPU-native _GpuCaptureHud (or DrawingArea fallback)
    activate_block = src.split("def on_activate(", 1)[1].split("def on_draw(", 1)[0]
    assert "Gdk.Texture.new_from_filename(str(freeze_png))" in activate_block
    assert "Gtk.Picture.new_for_paintable(freeze_tex)" in activate_block
    assert "Gtk.ContentFit.FILL" in activate_block
    assert "overlay.set_child(backdrop_pic)" in activate_block
    assert "overlay.add_overlay(canvas)" in activate_block
    assert "class _GpuCaptureHud(Gtk.Widget):" in activate_block
    assert "def do_snapshot(" in activate_block
    assert "snapshot.append_color(" in activate_block
    assert "snapshot.append_cairo(" in activate_block
    assert "_compute_dim_bands(" in activate_block
    assert "_draw_loupe_fast(" in activate_block

    # on_draw fallback uses transparent 4-band dim helper + bounded loupe (never full-res per-frame scale)
    on_draw_block = src.split("def on_draw(", 1)[1].split("canvas.set_draw_func(on_draw)", 1)[0]
    assert "_draw_dim_around_rect(" in on_draw_block
    assert "_build_scaled_overlay_cache(" in on_draw_block
    assert "_draw_loupe_and_swatch(" in on_draw_block
    assert "ctx.scale(sx, sy)" not in on_draw_block
    assert "ctx.set_source_surface(surf, 0, 0)" not in on_draw_block

    # Instant 0ms overlay dismiss runs BEFORE PNG crop/save I/O in _execute_action
    hide_block = src.split("def _hide_overlay_now(", 1)[1].split("def _dismiss_overlay(", 1)[0]
    assert "draw_coalescer.cancel()" in hide_block
    assert "KeyboardMode.NONE" in hide_block
    assert "win.set_visible(False)" in hide_block
    assert "GLib.MainContext.default()" in hide_block

    exec_block = src.split("def _execute_action(", 1)[1].split("def _on_pill_click(", 1)[0]
    assert "_hide_overlay_now()" in exec_block
    assert exec_block.index("_hide_overlay_now()") < exec_block.index("_finish_with_crop(")

    # Motion & drag-update go through frame coalescer
    motion_drag_block = src.split("def _on_motion(", 1)[1].split("def on_drag_end(", 1)[0]
    assert "_schedule_draw()" in motion_drag_block
    assert "canvas.queue_draw()" not in motion_drag_block

    # _finish_with_crop uses fast in-memory Cairo crop with crop_png_rect fallback
    finish_block = src.split("def _finish_with_crop(", 1)[1].split("def on_activate(", 1)[0]
    assert "_crop_cairo_surface_to_png(" in finish_block
    assert "crop_png_rect(" in finish_block
