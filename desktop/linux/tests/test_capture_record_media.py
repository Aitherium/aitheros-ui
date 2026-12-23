"""Comprehensive tests for AitherOS Screen Recording (awnix-record), Capture HUD (awnix-capture),
Native Dark Glass Media Viewer/Player (awnix-media-viewer), and Fleet Convergence MIME wiring."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent

RECORD_BIN = LINUX_DIR / "awnix-record"
RECORD_DESKTOP = LINUX_DIR / "awnix-record.desktop"
CAPTURE_BIN = LINUX_DIR / "awnix-capture"
CAPTURE_DESKTOP = LINUX_DIR / "awnix-capture.desktop"
SCREENSHOT_BIN = LINUX_DIR / "awnix-screenshot"
MEDIA_VIEWER_BIN = LINUX_DIR / "awnix-media-viewer"
MEDIA_VIEWER_DESKTOP = LINUX_DIR / "awnix-media-viewer.desktop"
SHELL_MODE_BIN = LINUX_DIR / "awnix-shell-mode"
FLEET_CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"
WAVE12_CONF = LINUX_DIR / "hypr-conf.d" / "60-awnix-wave12.conf"
WAYBAR_JSONC = LINUX_DIR / "waybar.jsonc"
WAYBAR_UNIFIED_JSONC = LINUX_DIR / "waybar-unified.jsonc"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _minimal_png(width: int = 8, height: int = 6) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + (b"\xf4\xa2\x61" * width) for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")


def test_hygiene_layershell_invariants_and_waybar_wiring():
    audit_files = [
        RECORD_BIN,
        RECORD_DESKTOP,
        CAPTURE_BIN,
        CAPTURE_DESKTOP,
        SCREENSHOT_BIN,
        MEDIA_VIEWER_BIN,
        MEDIA_VIEWER_DESKTOP,
        WAVE12_CONF,
        WAYBAR_JSONC,
    ]
    for p in audit_files:
        assert p.is_file(), f"Missing {p}"
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert "/home/wzns" not in txt, f"Hardcoded /home/wzns in {p}"
        assert "/run/user/1000" not in txt, f"Hardcoded /run/user/1000 in {p}"
        assert "Aether" not in txt, f"Disallowed 'Aether' spelling in {p}"
        assert "EventSequenceState.CLAIMED" not in txt, f"Disallowed CLAIMED in {p}"

    # LayerShell surfaces must preload libgtk4-layer-shell before import gi
    for ls_bin in (RECORD_BIN, CAPTURE_BIN):
        src = ls_bin.read_text(encoding="utf-8")
        idx_pre = src.find("libgtk4-layer-shell")
        idx_gi = src.find("import gi")
        assert idx_pre != -1 and idx_gi != -1 and idx_pre < idx_gi, f"Bad LayerShell preload order in {ls_bin}"
        assert "super().do_shutdown()" not in src

    mv_src = MEDIA_VIEWER_BIN.read_text(encoding="utf-8")
    assert "super().do_shutdown()" not in mv_src

    # Desktop entries & Hyprland wave12 bindings
    mv_desk = MEDIA_VIEWER_DESKTOP.read_text(encoding="utf-8")
    for mime in ("image/png", "image/jpeg", "image/webp", "video/mp4", "video/webm", "video/x-matroska"):
        assert mime in mv_desk
    assert "Exec=awnix-media-viewer %U" in mv_desk

    w12 = WAVE12_CONF.read_text(encoding="utf-8")
    assert "awnix-record start --screen --audio" in w12
    assert "awnix-capture gallery" in w12
    assert "awnix-record" in w12

    for wb_p in (WAYBAR_JSONC, WAYBAR_UNIFIED_JSONC):
        wb = json.loads(wb_p.read_text(encoding="utf-8"))
        rec_mod = wb.get("custom/recording")
        assert isinstance(rec_mod, dict)
        assert rec_mod.get("signal") == 12
        assert "awnix-record status --waybar" in str(rec_mod.get("exec") or "")
        assert "awnix-record stop" in str(rec_mod.get("on-click") or "")


def test_awnix_record_codecs_audio_geometry_waybar_and_selftest(tmp_path: Path, capsys, monkeypatch):
    rec = _load_mod("awnix_record_crm_test", RECORD_BIN)

    # Even geometry sanitization for yuv420p
    assert rec.sanitize_even_geom("101,203 1919x1079") == "101,203 1918x1078"
    assert rec.sanitize_even_geom("0,0 1920x1200") == "0,0 1920x1200"

    # Codec cascade prefers working hardware/software H.264 plan
    plan = rec.select_wf_codec_plan()
    assert isinstance(plan, list) and len(plan) >= 1

    # Missing / zero-byte recording validation fails cleanly
    assert rec.verify_recording_file(str(tmp_path / "does-not-exist.mp4"))["ok"] is False
    empty_mp4 = tmp_path / "empty.mp4"
    empty_mp4.write_bytes(b"")
    assert rec.verify_recording_file(str(empty_mp4))["ok"] is False

    # Theme-adaptive HUD loading across Hearth / AitherOS / UprizeOS
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    th_dir.mkdir(parents=True)
    for shell, accent in (("hearth", "#f4a261"), ("aitheros", "#00e5ff"), ("uprizeos", "#10b981")):
        desk_p = tmp_path / ".config" / "awnix" / "desktop.json"
        dg_p = th_dir / "darkglass-live.json"
        desk_p.write_text(json.dumps({"ui_shell": shell}), encoding="utf-8")
        dg_p.write_text(json.dumps({"ui_shell": shell, "accent": accent}), encoding="utf-8")
        hud_th = rec.load_hud_theme(darkglass_path=dg_p, desktop_path=desk_p)
        assert hud_th["accent"].lower() == accent

    # Waybar status output: idle vs active recording (class includes "rec" and "recording")
    monkeypatch.setattr(rec, "_read_state", lambda: None)
    capsys.readouterr()
    assert rec._cmd_status(waybar=True) == 0
    idle_out = json.loads(capsys.readouterr().out)
    assert idle_out["text"] == "" and idle_out["class"] == "idle"

    monkeypatch.setattr(
        rec,
        "_read_state",
        lambda: {
            "pid": os.getpid(),
            "mode": "screen",
            "backend": "wf-recorder",
            "started_at": time.time() - 65,
            "path": str(tmp_path / "demo.mp4"),
            "audio": True,
            "mic": False,
        },
    )
    capsys.readouterr()
    assert rec._cmd_status(waybar=True) == 0
    rec_out = json.loads(capsys.readouterr().out)
    assert "● REC" in rec_out["text"] and "Stop" in rec_out["text"]
    assert "rec" in rec_out["class"] and "recording" in rec_out["class"]

    # CLI --self-test
    r = subprocess.run([sys.executable, str(RECORD_BIN), "--self-test"], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    st_json = json.loads(r.stdout)
    assert st_json["ok"] is True


def test_awnix_capture_handoff_darkglass_and_shell_mode_recording_pill(tmp_path: Path):
    cap = _load_mod("awnix_capture_crm_test", CAPTURE_BIN)
    sm = _load_mod("awnix_shell_mode_crm_test", SHELL_MODE_BIN)

    # Dark Glass theme adaptation across Hearth / AitherOS / UprizeOS
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    th_dir.mkdir(parents=True)
    for shell, accent in (("hearth", "#f4a261"), ("aitheros", "#00e5ff"), ("uprizeos", "#10b981")):
        (tmp_path / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"ui_shell": shell}), encoding="utf-8")
        (th_dir / "darkglass-live.json").write_text(json.dumps({"ui_shell": shell, "accent": accent}), encoding="utf-8")
        dg = cap._resolve_capture_darkglass(home=tmp_path)
        assert dg["accent"].lower() == accent

    # Record handoff & media viewer resolution
    handoff_hud = cap.build_record_handoff_cmd(open_hud_when_empty=True)
    assert "awnix-record" in handoff_hud[0] and "hud" in handoff_hud
    handoff_reg = cap.build_record_handoff_cmd(rect_logical=(10, 20, 400, 300))
    assert "--region" in handoff_reg and "--audio" in handoff_reg
    assert cap.resolve_media_viewer_bin(home=tmp_path) is not None

    # awnix-shell-mode recording_pill_payload (idle, live active, dead PID)
    st_file = tmp_path / "awnix-record.json"
    p_idle = sm.recording_pill_payload(state_path=st_file)
    assert p_idle["text"] == "" and p_idle["class"] == "idle"

    st_file.write_text(
        json.dumps({"pid": os.getpid(), "mode": "screen", "backend": "wf-recorder", "started_at": time.time() - 12, "path": "/tmp/a.mp4"}),
        encoding="utf-8",
    )
    p_live = sm.recording_pill_payload(state_path=st_file)
    assert "● REC" in p_live["text"]
    assert "rec" in p_live["class"]

    st_file.write_text(json.dumps({"pid": 99999999, "mode": "screen", "started_at": time.time() - 10}), encoding="utf-8")
    p_dead = sm.recording_pill_payload(state_path=st_file)
    assert p_dead["class"] == "idle"

    # CLI --self-test
    r = subprocess.run([sys.executable, str(CAPTURE_BIN), "--self-test"], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["ok"] is True


def test_awnix_media_viewer_range_streaming_security_gallery_and_selftest(tmp_path: Path):
    mv = _load_mod("awnix_media_viewer_crm_test", MEDIA_VIEWER_BIN)

    # Seed isolated home with Screenshots, Recordings, and Videos
    shots_dir = tmp_path / "Pictures" / "Screenshots"
    recs_dir = tmp_path / "Videos" / "Recordings"
    shots_dir.mkdir(parents=True)
    recs_dir.mkdir(parents=True)

    img_p = shots_dir / "shot-01.png"
    img_p.write_bytes(_minimal_png(16, 12))
    vid_p = recs_dir / "clip-01.mp4"
    vid_payload = bytes(range(256)) * 4  # 1024 bytes deterministic range check
    vid_p.write_bytes(vid_payload)

    # Gallery payload
    gal_s = mv.collect_gallery_payload(tab="screenshots", home=tmp_path)
    assert gal_s["tab"] == "screenshots" and any(it["name"] == "shot-01.png" for it in gal_s["items"])
    gal_r = mv.collect_gallery_payload(tab="recordings", home=tmp_path)
    assert gal_r["tab"] == "recordings" and any(it["name"] == "clip-01.mp4" for it in gal_r["items"])

    # Path validation blocks traversal and sensitive files
    allowed = mv.default_allowed_roots(home=tmp_path)
    assert mv.validate_local_media_path(str(img_p), allowed_roots=allowed) == img_p.resolve()
    assert mv.validate_local_media_path("/etc/passwd", allowed_roots=allowed) is None
    assert mv.validate_local_media_path(str(shots_dir / ".." / ".." / ".ssh" / "id_rsa"), allowed_roots=allowed) is None

    # Live loopback MediaViewerServer HTTP 206 Range streaming + security checks
    srv = mv.MediaViewerServer(port=0, home=tmp_path, initial_file=vid_p)
    base = srv.start().rstrip("/")
    try:
        q_vid = urllib.parse.quote(str(vid_p), safe="")
        q_img = urllib.parse.quote(str(img_p), safe="")

        # 1. Full PNG serve + metadata
        with urllib.request.urlopen(f"{base}/media?path={q_img}", timeout=3.0) as resp:
            assert resp.status == 200
            assert "image/png" in resp.headers.get("Content-Type", "")
            assert resp.read().startswith(b"\x89PNG\r\n\x1a\n")

        # 2. HTTP 206 Partial Content byte-range streaming (start-end, open-ended, suffix)
        req_r1 = urllib.request.Request(f"{base}/media?path={q_vid}", headers={"Range": "bytes=0-63"})
        with urllib.request.urlopen(req_r1, timeout=3.0) as resp:
            assert resp.status == 206
            assert resp.headers.get("Content-Range") == "bytes 0-63/1024"
            assert resp.headers.get("Accept-Ranges") == "bytes"
            assert resp.read() == vid_payload[:64]

        req_r2 = urllib.request.Request(f"{base}/media?path={q_vid}", headers={"Range": "bytes=1000-"})
        with urllib.request.urlopen(req_r2, timeout=3.0) as resp:
            assert resp.status == 206
            assert resp.headers.get("Content-Range") == "bytes 1000-1023/1024"
            assert resp.read() == vid_payload[1000:]

        req_r3 = urllib.request.Request(f"{base}/media?path={q_vid}", headers={"Range": "bytes=-32"})
        with urllib.request.urlopen(req_r3, timeout=3.0) as resp:
            assert resp.status == 206
            assert resp.headers.get("Content-Range") == "bytes 992-1023/1024"
            assert resp.read() == vid_payload[-32:]

        # Out-of-range -> 416
        req_oob = urllib.request.Request(f"{base}/media?path={q_vid}", headers={"Range": "bytes=5000-6000"})
        try:
            urllib.request.urlopen(req_oob, timeout=3.0)
            assert False, "Expected 416 Range Not Satisfiable"
        except urllib.error.HTTPError as exc:
            assert exc.code == 416

        # 3. Path traversal & cross-origin -> 403 (including /media-web)
        for bad_url, hdrs in (
            (f"{base}/media?path=%2Fetc%2Fpasswd", {}),
            (f"{base}/media-web?path=%2Fetc%2Fpasswd", {}),
            (f"{base}/api/gallery?tab=screenshots", {"Origin": "https://evil.example"}),
            (f"{base}/api/gallery?tab=screenshots", {"Sec-Fetch-Site": "cross-site"}),
        ):
            try:
                urllib.request.urlopen(urllib.request.Request(bad_url, headers=hdrs), timeout=3.0)
                assert False, f"Expected 403 for {bad_url}"
            except urllib.error.HTTPError as exc:
                assert exc.code == 403
    finally:
        srv.stop()

    assert "VP8" in mv.WEBKIT_NATIVE_VIDEO_CODECS and "VP9" in mv.WEBKIT_NATIVE_VIDEO_CODECS
    mv_src = MEDIA_VIEWER_BIN.read_text(encoding="utf-8")
    assert 'preload="auto"' in mv_src and "/media-web" in mv_src

    # CLI --check-runtime & --self-test
    r_rt = subprocess.run([sys.executable, str(MEDIA_VIEWER_BIN), "--check-runtime"], capture_output=True, text=True, check=False)
    if importlib.util.find_spec("gi") is not None or mv._find_chromium_app_bin():
        assert r_rt.returncode == 0, r_rt.stderr
        assert ("WebKit" in r_rt.stdout) or ("Chromium" in r_rt.stdout)
    else:
        assert r_rt.returncode == 1 and "UNAVAILABLE" in r_rt.stderr
    r_st = subprocess.run([sys.executable, str(MEDIA_VIEWER_BIN), "--self-test"], capture_output=True, text=True, check=False)
    assert r_st.returncode == 0, r_st.stderr


def test_fleet_checkin_media_viewer_manifest_and_mime_defaults(tmp_path: Path, monkeypatch):
    fc = _load_mod("awnix_fleet_checkin_crm_test", FLEET_CHECKIN_BIN)
    for required_bin in ("awnix-media-viewer", "awnix-record", "awnix-capture", "awnix-screenshot"):
        assert required_bin in fc.BIN_FILES

    plan = fc._collect_artifact_plan(source_linux_dir=LINUX_DIR, home=tmp_path, top_bar_mode="single")
    dst_names = {dst.name for (_, dst, _, _, _) in plan}
    for expected in (
        "awnix-media-viewer",
        "awnix-media-viewer.desktop",
        "awnix-record",
        "awnix-record.desktop",
        "awnix-capture",
        "awnix-capture.desktop",
        "awnix-screenshot",
    ):
        assert expected in dst_names, f"Missing {expected} from fleet-checkin plan"

    # Idempotent XDG MIME registration (isolated to tmp_path without invoking host xdg-mime)
    apps_dir = tmp_path / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True, exist_ok=True)
    (apps_dir / "awnix-media-viewer.desktop").write_text("[Desktop Entry]\nName=Aither Media Viewer\n", encoding="utf-8")
    r1 = fc.sync_media_viewer_mime_defaults(home=tmp_path, run_cmd=lambda *_a, **_kw: (0, "", ""))
    assert r1["status"] in ("updated", "converged") and len(r1["updated"]) == 7
    mime_txt = (tmp_path / ".config" / "mimeapps.list").read_text(encoding="utf-8")
    for mt in ("image/png", "image/jpeg", "image/webp", "image/gif", "video/mp4", "video/webm", "video/x-matroska"):
        assert f"{mt}=awnix-media-viewer.desktop" in mime_txt
    r2 = fc.sync_media_viewer_mime_defaults(home=tmp_path, run_cmd=lambda *_a, **_kw: (0, "", ""))
    assert r2["status"] == "up_to_date" and not r2["updated"]


def test_awnix_record_auto_open_encoding_status_clipboard_and_dbus_env(tmp_path: Path, capsys, monkeypatch):
    rec = _load_mod("awnix_record_feedback_test", RECORD_BIN)

    # 1. auto_open defaults to True in _load_prefs() and --no-open is accepted by CLI
    monkeypatch.setattr(rec, "PREFS_FILE", tmp_path / "record.json")
    prefs = rec._load_prefs()
    assert prefs["auto_open"] is True

    # 2. Waybar status shows "⏳ Encoding GIF…" with ["rec", "encoding"] during GIF conversion
    monkeypatch.setattr(
        rec,
        "_read_state",
        lambda: {
            "pid": os.getpid(),
            "encoding": True,
            "encoding_format": "gif",
            "started_at": time.time() - 4,
            "path": str(tmp_path / "out.mp4"),
        },
    )
    capsys.readouterr()
    assert rec._cmd_status(waybar=True) == 0
    enc_out = json.loads(capsys.readouterr().out)
    assert "Encoding GIF" in enc_out["text"]
    assert "rec" in enc_out["class"] and "encoding" in enc_out["class"]

    # 3. build_file_uri_list + non-blocking detached _wl_copy_file via text/uri-list
    demo_gif = tmp_path / "family clip.gif"
    demo_gif.write_bytes(b"GIF89a")
    uri_list = rec.build_file_uri_list(str(demo_gif))
    assert uri_list.startswith("file://") and uri_list.endswith("\r\n") and "family%20clip.gif" in uri_list

    popen_calls = []

    class _FakeStdin:
        def __init__(self):
            self.buf = b""
            self.closed = False

        def write(self, data: bytes):
            self.buf += data

        def close(self):
            self.closed = True

    class _FakeProc:
        def __init__(self, cmd, **kw):
            self.stdin = _FakeStdin()
            self.cmd = cmd
            self.kw = kw

        def wait(self, timeout=None):
            return 0

    def _fake_popen(cmd, **kw):
        p = _FakeProc(cmd, **kw)
        popen_calls.append(p)
        return p

    monkeypatch.setattr(rec.shutil, "which", lambda c, **kw: f"/usr/bin/{c}" if c == "wl-copy" else None)
    monkeypatch.setattr(rec.subprocess, "Popen", _fake_popen)
    assert rec._wl_copy_file(str(demo_gif)) is True
    assert popen_calls and popen_calls[0].cmd == ["wl-copy", "--type", "text/uri-list"]
    assert popen_calls[0].kw.get("close_fds") is True and popen_calls[0].kw.get("start_new_session") is True
    assert popen_calls[0].stdin.buf.decode("utf-8") == uri_list and popen_calls[0].stdin.closed is True

    # 4. _hypr_env() preserves explicit DBUS_SESSION_BUS_ADDRESS and reconstructs when missing
    rt_dir = tmp_path / "rt"
    rt_dir.mkdir()
    (rt_dir / "bus").write_text("", encoding="utf-8")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    env_rebuilt = rec._hypr_env()
    assert env_rebuilt.get("DBUS_SESSION_BUS_ADDRESS") == f"unix:path={rt_dir}/bus"

    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/custom/dbus")
    env_kept = rec._hypr_env()
    assert env_kept.get("DBUS_SESSION_BUS_ADDRESS") == "unix:path=/custom/dbus"

    # 5. _cmd_stop(..., no_open=True) suppresses auto-open while auto_open=True launches viewer
    opened_paths = []
    monkeypatch.setattr(rec, "_open_media_file", lambda p: opened_paths.append(p) or True)
    monkeypatch.setattr(rec, "_spawn_saved_notification", lambda *_a, **_kw: None)
    monkeypatch.setattr(rec, "_notify", lambda *_a, **_kw: True)
    monkeypatch.setattr(rec, "_signal_waybar", lambda: None)
    monkeypatch.setattr(rec, "_clear_state", lambda: None)
    monkeypatch.setattr(rec, "_write_state", lambda _st: None)
    monkeypatch.setattr(rec, "_pid_alive", lambda _pid: False)
    monkeypatch.setattr(rec, "verify_recording_file", lambda p: {"ok": True, "size_bytes": 12345, "duration_s": 2.0})
    monkeypatch.setattr(
        rec,
        "_read_state",
        lambda: {"pid": 99999999, "output": str(demo_gif), "gif": False, "backend": "wf-recorder", "started_at": time.time() - 2},
    )
    capsys.readouterr()
    assert rec._cmd_stop(emit_json=True, no_open=True) == 0
    stop_no_open = json.loads(capsys.readouterr().out)
    assert stop_no_open["ok"] is True and stop_no_open["opened"] is False and opened_paths == []

    capsys.readouterr()
    assert rec._cmd_stop(emit_json=True, no_open=False) == 0
    stop_auto = json.loads(capsys.readouterr().out)
    assert stop_auto["ok"] is True and stop_auto["opened"] is True and opened_paths == [str(demo_gif)]


def test_capture_studio_settings_staging_markup_canvas_and_record_review(tmp_path: Path, monkeypatch):
    import base64

    cfg = _load_mod("awnix_capture_settings_test", LINUX_DIR / "awnix_capture_settings.py")
    mv = _load_mod("awnix_media_viewer_studio_test", MEDIA_VIEWER_BIN)
    rec = _load_mod("awnix_record_studio_test", RECORD_BIN)
    cap = _load_mod("awnix_capture_studio_test", CAPTURE_BIN)

    # 1. Shared capture settings persistence & mirror to record.json
    custom_shots = tmp_path / "CustomShots"
    custom_recs = tmp_path / "CustomRecs"
    saved_cfg = cfg.save_capture_settings(
        {
            "screenshots_dir": str(custom_shots),
            "recordings_dir": str(custom_recs),
            "save_mode": "prompt",
            "quality": "lossless",
            "countdown_s": 3,
            "auto_pin_desktop_canvas": True,
        },
        home=tmp_path,
    )
    assert saved_cfg["save_mode"] == "prompt"
    assert saved_cfg["quality"] == "lossless"
    assert saved_cfg["countdown_s"] == 3
    reloaded = cfg.load_capture_settings(home=tmp_path)
    assert reloaded["screenshots_dir"] == str(custom_shots)
    assert reloaded["recordings_dir"] == str(custom_recs)
    assert (tmp_path / ".config" / "awnix" / "record.json").is_file()

    # 2. Stage -> Commit -> Dual Canvas pin (Desktop Canvas JSON + AitherDesk Board JSON)
    raw_png = tmp_path / "raw.png"
    raw_png.write_bytes(_minimal_png(24, 16))
    stage_dir = tmp_path / "rt-stage"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(stage_dir))
    staged = cfg.stage_capture_file(raw_png, prefix="demo", ext=".png")
    assert staged.is_file() and cfg.is_staged_path(staged)

    pin_desk = cfg.pin_to_desktop_canvas(staged, title="Demo Pin", home=tmp_path, ensure_running=False)
    assert pin_desk["ok"] is True
    dc_doc = json.loads((tmp_path / ".config" / "awnix" / "desktop-canvas.json").read_text(encoding="utf-8"))
    assert any(it.get("kind") == "image" and it.get("name") == "Demo Pin" for it in dc_doc["pins"])

    pin_board = cfg.pin_to_aither_board(staged, title="Demo Board", home=tmp_path)
    assert pin_board["ok"] is True
    board_doc = json.loads((tmp_path / "Aither Boards" / "capture-board.json").read_text(encoding="utf-8"))
    assert board_doc["version"] == 2 and any(it.get("type") == "image" for it in board_doc["items"])

    # 3. Live MediaViewerServer Studio API: /api/settings, /api/save-annotated, /api/commit-capture, /api/pin-canvas, /api/discard-capture
    srv = mv.MediaViewerServer(port=0, home=tmp_path, initial_file=staged, review_mode=True, staged=True, start_annotate=True)
    base = srv.start().rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/api/bootstrap", timeout=3.0) as r:
            boot = json.loads(r.read().decode("utf-8"))
            assert boot["ok"] is True and boot["review_mode"] is True and boot["staged"] is True and boot["start_annotate"] is True

        def _post(ep: str, body: dict) -> dict:
            req = urllib.request.Request(
                f"{base}{ep}",
                data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # Update settings over HTTP
        s_res = _post("/api/settings", {"save_mode": "review", "screenshots_dir": str(custom_shots)})
        assert s_res["ok"] is True and s_res["settings"]["save_mode"] == "review"

        # Save flattened annotated PNG to custom folder
        b64_png = "data:image/png;base64," + base64.b64encode(_minimal_png(20, 12)).decode("ascii")
        ann_res = _post(
            "/api/save-annotated",
            {"path": str(staged), "data_url": b64_png, "dest_dir": str(custom_shots), "filename": "annotated-demo.png", "copy": False},
        )
        assert ann_res["ok"] is True and Path(ann_res["path"]).is_file()
        assert Path(ann_res["path"]).parent.resolve() == custom_shots.resolve()

        # Commit a second staged file + discard a third staged file
        staged2 = cfg.stage_capture_file(raw_png, prefix="commit", ext=".png")
        cm_res = _post("/api/commit-capture", {"path": str(staged2), "dest_dir": str(custom_shots), "filename": "committed.png", "copy": False})
        assert cm_res["ok"] is True and Path(cm_res["path"]).is_file() and not staged2.exists()

        staged3 = cfg.stage_capture_file(raw_png, prefix="discard", ext=".png")
        dc_res = _post("/api/discard-capture", {"path": str(staged3)})
        assert dc_res["ok"] is True and not staged3.exists()
    finally:
        srv.stop()

    # 4. awnix-record: Gallery command passes --gallery --tab recordings, quality adjusts bitrate/CRF, staged stop opens Studio
    gal_cmd = rec.build_gallery_launch_cmd(tab="recordings")
    assert "--gallery" in gal_cmd and "--tab" in gal_cmd and "recordings" in gal_cmd
    q_std = rec.select_wf_codec_plan({"h264_nvenc", "libx264", "aac"}, has_nvidia=True, quality="standard")
    q_max = rec.select_wf_codec_plan({"h264_nvenc", "libx264", "aac"}, has_nvidia=True, quality="lossless")
    assert q_std[0]["codec_params"] != q_max[0]["codec_params"]

    studio_calls = []
    monkeypatch.setattr(rec, "_open_capture_studio", lambda p, **kw: studio_calls.append((p, kw)) or True)
    monkeypatch.setattr(rec, "_wl_copy_file", lambda _p: True)
    monkeypatch.setattr(rec, "_clear_state", lambda: None)
    monkeypatch.setattr(rec, "_pid_alive", lambda _pid: False)
    monkeypatch.setattr(rec, "verify_recording_file", lambda _p: {"ok": True, "size_bytes": 9999, "duration_s": 3.2})
    monkeypatch.setattr(
        rec,
        "_read_state",
        lambda: {"pid": 99999999, "output": str(raw_png), "gif": False, "staged": True, "save_mode": "prompt", "started_at": time.time() - 3},
    )
    assert rec._cmd_stop(emit_json=False, no_open=False) == 0
    assert len(studio_calls) == 1 and studio_calls[0][1]["staged"] is True and studio_calls[0][1]["prompt_save"] is True

    # 5. awnix-capture: finalize_capture_output honors review / prompt / auto modes
    cfg.save_capture_settings({"save_mode": "review", "screenshots_dir": str(custom_shots), "copy_to_clipboard": False}, home=tmp_path)
    fin_rev = cap.finalize_capture_output(raw_png, home_dir=tmp_path)
    assert fin_rev["action"] == "studio_review" and fin_rev["staged"] is True

    cfg.save_capture_settings({"save_mode": "auto", "screenshots_dir": str(custom_shots), "copy_to_clipboard": False, "open_studio_after_capture": False}, home=tmp_path)
    fin_auto = cap.finalize_capture_output(raw_png, home_dir=tmp_path)
    assert fin_auto["action"] == "notify_saved" and Path(fin_auto["path"]).parent.resolve() == custom_shots.resolve()


def test_screenshot_defaults_non_interrupting_toast_and_click_to_open(tmp_path: Path, monkeypatch):
    cfg = _load_mod("awnix_capture_settings_toast_test", LINUX_DIR / "awnix_capture_settings.py")
    cap = _load_mod("awnix_capture_toast_test", CAPTURE_BIN)

    # 1. Fresh defaults save automatically and do NOT pop Capture Studio over the user's work
    fresh_home = tmp_path / "fresh-home"
    fresh_home.mkdir()
    defaults = cfg.load_capture_settings(home=fresh_home)
    assert defaults["schema"] == 2
    assert defaults["save_mode"] == "auto"
    assert defaults["open_studio_after_capture"] is False
    assert defaults["auto_open"] is False

    # 1b. Legacy schema=1 config with intrusive review+auto-open migrates once to toast mode,
    #     while explicit opt-in after schema=2 is preserved.
    legacy_home = tmp_path / "legacy-home"
    legacy_cfg_p = legacy_home / ".config" / "awnix" / "capture-settings.json"
    legacy_cfg_p.parent.mkdir(parents=True, exist_ok=True)
    legacy_cfg_p.write_text(
        json.dumps({"schema": 1, "save_mode": "review", "open_studio_after_capture": True, "auto_open": True}) + "\n",
        encoding="utf-8",
    )
    migrated = cfg.load_capture_settings(home=legacy_home)
    assert migrated["schema"] == 2
    assert migrated["save_mode"] == "auto"
    assert migrated["open_studio_after_capture"] is False
    explicit = cfg.save_capture_settings({"save_mode": "review", "open_studio_after_capture": True}, home=legacy_home)
    assert explicit["schema"] == 2 and explicit["save_mode"] == "review" and explicit["open_studio_after_capture"] is True
    assert cfg.load_capture_settings(home=legacy_home)["save_mode"] == "review"

    # 2. finalize_capture_output on fresh home saves screenshot + returns notify_saved (not studio_review/studio_auto)
    raw_png = tmp_path / "shot.png"
    raw_png.write_bytes(_minimal_png(32, 20))
    monkeypatch.setattr(cap, "_wl_copy_png", lambda _p: True)
    fin_default = cap.finalize_capture_output(raw_png, home_dir=fresh_home)
    assert fin_default["action"] == "notify_saved"
    assert fin_default["staged"] is False
    assert Path(fin_default["path"]).is_file()

    # 3. Explicit annotate/markup still opens Capture Studio Markup Canvas when requested
    stage_dir = tmp_path / "rt-toast"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(stage_dir))
    fin_markup = cap.finalize_capture_output(raw_png, home_dir=fresh_home, force_annotate=True)
    assert fin_markup["action"] == "studio_review" and fin_markup["annotate"] is True

    # 4. Toast CSS + LayerShell focus-safety invariants + notify-send fallback default click action
    th = cap._resolve_capture_darkglass(home=fresh_home)
    css = cap._build_capture_toast_css(th).decode("utf-8")
    assert "window.awnix-capture-toast" in css and "background-color: transparent" in css
    src = CAPTURE_BIN.read_text(encoding="utf-8")
    assert 'layer_shell.set_namespace(win, "awnix-capture-toast")' in src
    assert "layer_shell.set_keyboard_mode(win, layer_shell.KeyboardMode.NONE)" in src

    cmd = cap._build_notify_saved_cmd(Path(fin_default["path"]), title="Region Captured")
    assert "-A" in cmd and "default=Open" in cmd

    # 5. Clicking 'default' on notify-send fallback opens Capture Studio on the saved screenshot
    launched = []
    monkeypatch.setenv("AWNIX_CAPTURE_TOAST_BACKEND", "notify")
    monkeypatch.setattr(cap.shutil, "which", lambda c, **kw: f"/usr/bin/{c}" if c == "notify-send" else None)

    class _FakeRunRes:
        returncode = 0
        stdout = "default\n"
        stderr = ""

    monkeypatch.setattr(cap.subprocess, "run", lambda *a, **kw: _FakeRunRes())
    monkeypatch.setattr(cap, "launch_media_viewer", lambda p, **kw: launched.append((Path(p), kw)) or "awnix-media-viewer")
    assert cap._run_interactive_notify_saved(Path(fin_default["path"]), "Region Captured") == 0
    assert len(launched) == 1
    assert launched[0][0] == Path(fin_default["path"])
    assert launched[0][1].get("review") is True
