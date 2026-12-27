"""Unit tests for awnix-capture, awnix-screenshot shim, and awnix-record --audio."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock


LINUX_DIR = Path(__file__).resolve().parent.parent
CAPTURE_BIN = LINUX_DIR / "awnix-capture"
SCREENSHOT_BIN = LINUX_DIR / "awnix-screenshot"
RECORD_BIN = LINUX_DIR / "awnix-record"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_focused_monitor_and_window_clamping():
    cap = _load("awnix_capture_test", CAPTURE_BIN)
    mon = cap.parse_focused_monitor([
        {"name": "DP-1", "x": 0, "y": 0, "width": 3840, "height": 2160, "scale": 1.5, "focused": False, "activeWorkspace": {"id": 2}},
        {"name": "eDP-1", "x": 2560, "y": 0, "width": 2560, "height": 1600, "scale": 1.333333, "focused": True, "activeWorkspace": {"id": 1}},
    ])
    assert mon["name"] == "eDP-1"
    assert mon["logical_width"] == 1920
    assert mon["logical_height"] == 1200

    wins = cap.get_monitor_windows(
        mon,
        clients=[
            {"address": "0x1", "mapped": True, "hidden": False, "workspace": {"id": 1}, "at": [2660, 100], "size": [800, 600], "class": "foot", "title": "foot"},
            {"address": "0x2", "mapped": True, "hidden": False, "workspace": {"id": 2}, "at": [100, 100], "size": [400, 400], "class": "other", "title": "other"},
        ],
    )
    assert len(wins) == 1
    assert wins[0]["x"] == 100 and wins[0]["y"] == 100


def test_png_crop_color_sample_and_save_pipeline(tmp_path: Path):
    cap = _load("awnix_capture_png_test", CAPTURE_BIN)
    rgba = bytearray(6 * 6 * 4)
    # Paint pixel (3, 4) -> #12ABEF
    off = (4 * 6 + 3) * 4
    rgba[off : off + 4] = bytes([0x12, 0xAB, 0xEF, 0xFF])
    src = cap.encode_png_rgba(6, 6, bytes(rgba), tmp_path / "frame.png")
    assert cap.sample_png_pixel_hex(src, 3, 4) == "#12ABEF"

    cropped = cap.crop_png_rect(src, tmp_path / "crop.png", 3, 4, 2, 2)
    assert cap.sample_png_pixel_hex(cropped, 0, 0) == "#12ABEF"

    saved = cap.save_and_register_capture(cropped, home_dir=tmp_path / "home", copy_clipboard=False, register_cb=False)
    assert Path(saved["pictures_path"]).is_file()
    assert Path(saved["screenshots_path"]).is_file()


def test_vision_endpoint_fallback_to_awsh_agent(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AWNIX_SPARK_HOST", raising=False)
    monkeypatch.delenv("AWNIX_5090_HOST", raising=False)
    monkeypatch.delenv("AWNIX_MESH_PEERS", raising=False)
    monkeypatch.delenv("AITHER_MESH_PEERS", raising=False)

    cap = _load("awnix_capture_vis_test", CAPTURE_BIN)
    assert [u for u, _m in cap.VISION_ENDPOINTS] == ["http://127.0.0.1:10000/v1/chat/completions"]
    png = cap.encode_png_rgba(2, 2, bytes([0, 0, 0, 255] * 4), tmp_path / "vis.png")
    tok_file = tmp_path / "daemon-token"
    tok_file.write_text("secret-test-token\n", encoding="utf-8")

    calls = []

    class _Resp:
        def __init__(self, status: int, data: dict):
            self.status = status
            self._raw = json.dumps(data).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def fake_open(req: urllib.request.Request, timeout: float = 15.0):
        calls.append((req.full_url, dict(req.header_items()), json.loads(req.data.decode("utf-8"))))
        if ":10000" in req.full_url or ":8124" in req.full_url:
            return _Resp(422, {"error": "image_url not supported"})
        if ":8098" in req.full_url:
            raise urllib.error.URLError("connection refused")
        return _Resp(200, {"response": "Detected Hyprland terminal error."})

    res = cap.ask_aither_vision(
        png,
        prompt="Explain error",
        endpoints=(
            ("http://198.51.100.11:8124/v1/chat/completions", "vision-1"),
            ("http://198.51.100.12:8098/v1/chat/completions", "vision-2"),
        ),
        token_file=tok_file,
        opener=fake_open,
    )
    assert res["ok"] is True
    assert res["backend"] == cap.LOCAL_AGENT_URL
    assert "Detected Hyprland terminal error." in res["answer"]
    # Unconfigured fresh machine: local :10000 -> :10001/chat only (zero unsolicited mesh probes)
    assert len(calls) == 2
    assert calls[0][0] == "http://127.0.0.1:10000/v1/chat/completions"
    # Verify X-Aither-Local-Token & session_id on :10001/chat fallback
    fb_url, fb_headers, fb_payload = calls[1]
    assert fb_url.endswith(":10001/chat")
    assert fb_headers.get("X-aither-local-token") == "secret-test-token"
    assert fb_payload["session_id"] == "awnix-capture-vision"


def test_vision_endpoints_try_configured_mesh_hosts_before_fallback(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AWNIX_SPARK_HOST", "198.51.100.10")
    monkeypatch.setenv("AWNIX_5090_HOST", "198.51.100.11")

    cap = _load("awnix_capture_vis_mesh_test", CAPTURE_BIN)
    assert [u for u, _m in cap.VISION_ENDPOINTS] == [
        "http://127.0.0.1:10000/v1/chat/completions",
        "http://198.51.100.10:8124/v1/chat/completions",
        "http://198.51.100.11:8098/v1/chat/completions",
    ]
    png = cap.encode_png_rgba(2, 2, bytes([0, 0, 0, 255] * 4), tmp_path / "vis_mesh.png")
    seen_urls = []

    class _Resp:
        def __init__(self, status: int, data: dict):
            self.status = status
            self._raw = json.dumps(data).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def fake_open(req: urllib.request.Request, timeout: float = 15.0):
        seen_urls.append(req.full_url)
        if ":10000" in req.full_url or ":8124" in req.full_url:
            return _Resp(422, {"error": "image_url not supported"})
        if ":8098" in req.full_url:
            raise urllib.error.URLError("connection refused")
        return _Resp(200, {"response": "Mesh fallback succeeded."})

    res = cap.ask_aither_vision(png, prompt="Check mesh", opener=fake_open)
    assert res["ok"] is True
    assert res["backend"] == cap.LOCAL_AGENT_URL
    assert seen_urls == [
        "http://127.0.0.1:10000/v1/chat/completions",
        "http://198.51.100.10:8124/v1/chat/completions",
        "http://198.51.100.11:8098/v1/chat/completions",
        cap.LOCAL_AGENT_URL,
    ]


def test_screenshot_shim_and_record_audio_and_selftests():
    shim = _load("awnix_screenshot_test", SCREENSHOT_BIN)
    assert shim.translate_args(["awnix-screenshot"]) == ["bar"]
    assert shim.translate_args(["awnix-screenshot", "full"]) == ["screen"]
    assert shim.translate_args(["awnix-screenshot", "edit"]) == ["annotate"]
    assert shim.translate_args(["awnix-screenshot", "text"]) == ["ocr"]
    assert shim.translate_args(["awnix-screenshot", "region"]) == ["region"]
    assert shim.translate_args(["awnix-screenshot", "vision"]) == ["vision"]

    rec = _load("awnix_record_test", RECORD_BIN)
    assert "-a" in rec.build_headless_cmd("wf-recorder", "/tmp/out.mp4", geom="0,0 100x100", audio=True)
    assert "--audio" in rec.build_headless_cmd("wl-screenrec", "/tmp/out.mp4", audio=True)
    assert "-a" in rec.build_headless_cmd("gpu-screen-recorder", "/tmp/out.mp4", audio=True)

    r_cap = subprocess.run([sys.executable, str(CAPTURE_BIN), "--self-test"], capture_output=True, text=True, check=True)
    assert json.loads(r_cap.stdout)["ok"] is True
    r_rec = subprocess.run([sys.executable, str(RECORD_BIN), "--self-test"], capture_output=True, text=True, check=True)
    assert json.loads(r_rec.stdout)["ok"] is True

    # Brand & portability check across M2 capture/record files
    bad_home = "/home/" + "wzns"
    bad_brand = "Ae" + "ther"
    for p in (CAPTURE_BIN, SCREENSHOT_BIN, RECORD_BIN, LINUX_DIR / "awnix-capture.desktop"):
        txt = p.read_text(encoding="utf-8")
        assert bad_home not in txt
        assert bad_brand not in txt


def test_sample_rgba_hex_no_per_frame_png_decode_and_idle_add_returns_false():
    cap = _load("awnix_capture_rgba_test", CAPTURE_BIN)
    buf = bytes([0x10, 0x20, 0x30, 0xFF, 0xAA, 0xBB, 0xCC, 0xFF])
    assert cap.sample_rgba_hex(buf, 2, 1, 0, 0) == "#102030"
    assert cap.sample_rgba_hex(buf, 2, 1, 1, 0) == "#AABBCC"
    # Clamped out-of-bounds coordinates
    assert cap.sample_rgba_hex(buf, 2, 1, 99, 99) == "#AABBCC"

    # Verify C-speed Cairo surface sampler (_sample_surface_hex) in BGRA and RGBA modes
    bgra_buf = bytes([0x30, 0x20, 0x10, 0xFF, 0xCC, 0xBB, 0xAA, 0xFF])
    assert cap._sample_surface_hex(bgra_buf, 8, 2, 1, 0, 0, is_bgra=True) == "#102030"
    assert cap._sample_surface_hex(bgra_buf, 8, 2, 1, 1, 0, is_bgra=True) == "#AABBCC"
    assert cap._sample_surface_hex(bgra_buf, 8, 2, 1, 99, 99, is_bgra=True) == "#AABBCC"
    assert cap._sample_surface_hex(buf, 8, 2, 1, 0, 0, is_bgra=False) == "#102030"

    src_txt = CAPTURE_BIN.read_text(encoding="utf-8")
    # Ensure on_draw and on_drag_begin never call sample_png_pixel_hex/decode_png_rgba on disk PNG
    draw_section = src_txt.split("def on_draw(", 1)[1].split("def on_drag_update(", 1)[0]
    assert "sample_png_pixel_hex" not in draw_section
    assert "decode_png_rgba" not in draw_section
    assert "_sample_surface_hex(surf_data," in draw_section
    # Ensure both on_draw and on_drag_begin use _sample_surface_hex
    drag_begin_section = src_txt.split("def on_drag_begin(", 1)[1].split("def on_drag_update(", 1)[0]
    assert "_sample_surface_hex(surf_data," in drag_begin_section
    # Ensure zero truthy tuple lambdas inside GLib.idle_add and idle callback returns False
    idle_lines = [line for line in src_txt.splitlines() if "GLib.idle_add" in line]
    assert idle_lines, "Expected GLib.idle_add usage in awnix-capture"
    for line in idle_lines:
        assert "lambda:" not in line
    finish_section = src_txt.split("def _finish_vision_ui(", 1)[1].split("def _worker(", 1)[0]
    assert "return False" in finish_section


def test_awnix_record_help_and_unknown_flags():
    for args in (["--help"], ["-h"], ["--audio", "--help"], ["start", "--help"]):
        r = subprocess.run([sys.executable, str(RECORD_BIN), *args], capture_output=True, text=True, check=False)
        assert r.returncode == 0
        assert "awnix-record" in r.stdout

    bad = subprocess.run([sys.executable, str(RECORD_BIN), "--definitely-unknown-flag"], capture_output=True, text=True, check=False)
    assert bad.returncode == 2
    assert "unknown option" in bad.stderr.lower()


def test_capture_overlay_ignores_exclusive_zones_edge_to_edge():
    """awnix-capture must set exclusive_zone=-1 and 0 margins on Layer.OVERLAY so Waybar/docks never box it in."""
    src_txt = CAPTURE_BIN.read_text(encoding="utf-8")
    assert "layer_shell.set_layer(win, layer_shell.Layer.OVERLAY)" in src_txt
    assert "layer_shell.set_exclusive_zone(win, -1)" in src_txt
    assert "layer_shell.set_margin(win, edge, 0)" in src_txt
    assert 'state["canvas_size"] = (w, h)' in src_txt

