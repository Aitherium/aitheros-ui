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
    if importlib.util.find_spec("gi") is not None:
        assert r_rt.returncode == 0, r_rt.stderr
        assert "WebKit" in r_rt.stdout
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
