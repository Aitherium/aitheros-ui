"""Comprehensive tests for awnix-host (Standard OS UI Surface Host) and
manifest-driven awnix-fleet-checkin dynamic discovery & extension syncing."""

from __future__ import annotations

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import zlib

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
HOST_BIN = LINUX_DIR / "awnix-host"
FLEET_CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _raw_req(
    port: int,
    method: str,
    raw_path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4.0)
    try:
        conn.request(method, raw_path, body=body, headers=headers or {})
        resp = conn.getresponse()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, resp.read()
    finally:
        conn.close()


def _minimal_png(width: int = 8, height: int = 6) -> bytes:
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + (b"\x00\xe5\xff" * width) for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")


def test_hygiene_and_permissions():
    assert HOST_BIN.is_file()
    assert os.access(HOST_BIN, os.X_OK), "awnix-host must be executable (0755)"
    for path in (HOST_BIN, FLEET_CHECKIN_BIN, Path(__file__).resolve()):
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {path}"
        txt = raw.decode("utf-8")
        assert "/home/" + "wzns" not in txt, f"Hardcoded user home in {path}"
        assert "/run/user/" + "1000" not in txt, f"Hardcoded runtime UID dir in {path}"
        assert "Ae" + "ther" not in txt, f"Disallowed spelling in {path}"


def test_awnix_host_static_routes_isolation_and_security(tmp_path: Path):
    host = _load_mod("awnix_host_static_test", HOST_BIN)

    assert host.derive_app_id("notes-pad") == "chrome-127.0.0.1__ext_notes-pad-Default"
    with pytest.raises(ValueError):
        host.validate_ext_id("../escape")
    with pytest.raises(ValueError):
        host.validate_ext_id("BadUpper")

    app_dir = tmp_path / "app"
    sub_dir = app_dir / "nested"
    sub_dir.mkdir(parents=True)
    (app_dir / "index.html").write_text("<h1>Root Extension Index</h1>", encoding="utf-8")
    (app_dir / "app.js").write_text("console.log('aither');", encoding="utf-8")
    (sub_dir / "index.html").write_text("<p>Nested Page</p>", encoding="utf-8")

    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP_SECRET", encoding="utf-8")
    escape_link = app_dir / "escape.txt"
    escape_link.symlink_to(outside_secret)

    fake_home = tmp_path / "home"
    th_dir = fake_home / ".config" / "awnix" / "theme"
    th_dir.mkdir(parents=True)
    (fake_home / ".config" / "awnix" / "desktop.json").write_text(
        json.dumps({"ui_shell": "uprizeos"}) + "\n", encoding="utf-8"
    )
    (th_dir / "darkglass-live.json").write_text(
        json.dumps({"ui_shell": "uprizeos", "accent": "#10b981", "bg_deep": "#030508"}) + "\n",
        encoding="utf-8",
    )

    srv = host.AwnixHostServer(
        ext_id="notes-pad",
        static_dir=app_dir,
        title="Notes Pad",
        port=0,
        home=fake_home,
    )
    app_url = srv.start()
    try:
        port = srv.bound_port
        assert app_url == f"http://127.0.0.1:{port}/ext/notes-pad/"

        # 1. Redirect `/` and `/ext/<id>` -> `/ext/<id>/`
        c, h, _ = _raw_req(port, "GET", "/")
        assert c == 302 and h.get("location") == "/ext/notes-pad/"
        c, h, _ = _raw_req(port, "GET", "/ext/notes-pad?tab=1")
        assert c == 302 and h.get("location") == "/ext/notes-pad/?tab=1"

        # 2. Serves static index.html, JS asset, and nested directory index
        c, h, b = _raw_req(port, "GET", "/ext/notes-pad/")
        assert c == 200 and "text/html" in h.get("content-type", "") and b"Root Extension Index" in b
        c, h, b = _raw_req(port, "GET", "/ext/notes-pad/app.js")
        assert c == 200 and "javascript" in h.get("content-type", "") and b"aither" in b
        c, _, b = _raw_req(port, "GET", "/ext/notes-pad/nested/")
        assert c == 200 and b"Nested Page" in b

        # 3. Route isolation: another extension ID or bare unknown route returns 404
        c, _, _ = _raw_req(port, "GET", "/ext/other-ext/")
        assert c == 404
        c, _, _ = _raw_req(port, "GET", "/index.html")
        assert c == 404

        # 4. Health, DarkGlass theme, and OS SDK endpoints
        c, _, b = _raw_req(port, "GET", "/api/aither/health")
        health = json.loads(b.decode("utf-8"))
        assert c == 200 and health["ok"] is True and health["id"] == "notes-pad" and health["host"] == "awnix-host"
        assert health["app_id"] == "chrome-127.0.0.1__ext_notes-pad-Default"

        c, _, b = _raw_req(port, "GET", "/api/aither/theme")
        theme = json.loads(b.decode("utf-8"))
        assert c == 200 and theme["ok"] is True and theme["ui_shell"] == "uprizeos"
        assert theme["accent"].lower() == "#10b981" and theme["bg_deep"] == "#030508"
        assert theme["css_vars"]["--accent"].lower() == "#10b981"
        assert "--bg-deep" in theme["css_vars"] and "--bg-surface" in theme["css_vars"] and "--fg" in theme["css_vars"]

        c, h, b = _raw_req(port, "GET", "/api/aither/os-sdk.js")
        sdk_js = b.decode("utf-8")
        assert c == 200 and "javascript" in h.get("content-type", "")
        for sym in ("window.AitherOS", "getTheme", "pickFolder", "copyText", "pinCanvas", "notify", "--bg-deep", "--bg-surface", "--fg", "--accent"):
            assert sym in sdk_js

        # 5. Same-origin Origin header allowed; cross-origin / cross-site / wrong-port / DNS rebind -> 403
        c, _, _ = _raw_req(port, "GET", "/api/aither/health", headers={"Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"})
        assert c == 200
        for bad_hdrs in (
            {"Origin": "https://evil.example"},
            {"Origin": "null"},
            {"Origin": f"http://127.0.0.1:{port + 1}"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Host": "evil.example"},
        ):
            c, _, _ = _raw_req(port, "GET", "/api/aither/health", headers=bad_hdrs)
            assert c == 403, f"Expected 403 for headers={bad_hdrs}, got {c}"

        # 6. Path traversal (raw, encoded, double-encoded, symlink escape) -> 403
        for bad_path in (
            "/ext/notes-pad/../../etc/passwd",
            "/ext/notes-pad/%2e%2e/%2e%2e/etc/passwd",
            "/ext/notes-pad/%252e%252e/secret.txt",
            "/ext/notes-pad/escape.txt",
        ):
            c, _, _ = _raw_req(port, "GET", bad_path)
            assert c == 403, f"Expected 403 for {bad_path}, got {c}"
    finally:
        srv.stop()


def test_awnix_host_bridge_endpoints_and_url_proxy(tmp_path: Path):
    host = _load_mod("awnix_host_bridge_test", HOST_BIN)

    # Local upstream server to verify --url reverse proxy under /ext/<id>/
    class _UpstreamHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            payload = json.dumps({"upstream_path": self.path}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    up_srv = ThreadingHTTPServer(("127.0.0.1", 0), _UpstreamHandler)
    up_port = int(up_srv.server_address[1])
    up_thread = threading.Thread(target=up_srv.serve_forever, daemon=True)
    up_thread.start()

    copied: list[str] = []
    notified: list[tuple[str, str, str, str]] = []
    picked: list[str] = []

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    img_p = fake_home / "sample.png"
    img_p.write_bytes(_minimal_png(16, 12))

    # Reject non-loopback --url
    with pytest.raises(ValueError):
        host.validate_local_upstream_url("https://example.com/app")

    srv = host.AwnixHostServer(
        ext_id="proxy-app",
        upstream_url=f"http://127.0.0.1:{up_port}",
        title="Proxy App",
        port=0,
        home=fake_home,
        on_copy=lambda text: (copied.append(text) or {"ok": True, "bytes": len(text)}),
        on_notify=lambda app, title, body, urg: (notified.append((app, title, body, urg)) or {"ok": True}),
        on_pick_folder=lambda init_dir: (picked.append(init_dir) or {"ok": True, "path": str(fake_home)}),
    )
    srv.start()
    try:
        port = srv.bound_port

        # Upstream proxy preserves path + query under /ext/<id>/
        c, _, b = _raw_req(port, "GET", "/ext/proxy-app/hello?mode=dark")
        assert c == 200 and json.loads(b.decode("utf-8"))["upstream_path"] == "/hello?mode=dark"

        # POST /api/aither/copy
        c, _, b = _raw_req(
            port,
            "POST",
            "/api/aither/copy",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"text": "hello aither"}).encode("utf-8"),
        )
        assert c == 200 and json.loads(b.decode("utf-8"))["ok"] is True
        assert copied == ["hello aither"]

        # POST /api/aither/notify
        c, _, b = _raw_req(
            port,
            "POST",
            "/api/aither/notify",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"title": "Build Done", "body": "Ready", "urgency": "low"}).encode("utf-8"),
        )
        assert c == 200 and json.loads(b.decode("utf-8"))["ok"] is True
        assert notified and "Proxy App" in notified[0][0] and notified[0][1] == "Build Done"

        # POST /api/aither/pick-folder
        c, _, b = _raw_req(
            port,
            "POST",
            "/api/aither/pick-folder",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"initial_dir": str(fake_home)}).encode("utf-8"),
        )
        assert c == 200 and json.loads(b.decode("utf-8"))["path"] == str(fake_home)
        assert picked == [str(fake_home)]

        # POST /api/aither/pin-canvas (real awnix_capture_settings integration into isolated fake_home!)
        c, _, b = _raw_req(
            port,
            "POST",
            "/api/aither/pin-canvas",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"path": str(img_p), "title": "Hosted Pin", "target": "both"}).encode("utf-8"),
        )
        pin_res = json.loads(b.decode("utf-8"))
        assert c == 200 and pin_res["ok"] is True
        dc_file = fake_home / ".config" / "awnix" / "desktop-canvas.json"
        board_file = fake_home / "Aither Boards" / "capture-board.json"
        assert dc_file.is_file() and board_file.is_file()

        # POST /api/aither/pin-canvas rejects /etc/passwd and cross-origin with 403
        c, _, _ = _raw_req(
            port,
            "POST",
            "/api/aither/pin-canvas",
            headers={"Content-Type": "application/json"},
            body=json.dumps({"path": "/etc/passwd"}).encode("utf-8"),
        )
        assert c == 403
        c, _, _ = _raw_req(
            port,
            "POST",
            "/api/aither/copy",
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
            body=json.dumps({"text": "nope"}).encode("utf-8"),
        )
        assert c == 403
    finally:
        srv.stop()
        up_srv.shutdown()
        up_srv.server_close()


def test_awnix_host_cli_check_runtime_and_self_test():
    host = _load_mod("awnix_host_cli_test", HOST_BIN)

    # Chromium launch argv builds isolated profile & unique /ext/<id>/ app URL
    cmd = host.build_chromium_cmd(
        "/usr/bin/chromium-browser",
        "http://127.0.0.1:4242/ext/demo-app/",
        ext_id="demo-app",
        prof_dir=Path("/tmp/awnix-host-demo-app-999"),
        width=1280,
        height=720,
    )
    assert "--app=http://127.0.0.1:4242/ext/demo-app/" in cmd
    assert "--class=chrome-127.0.0.1__ext_demo-app-Default" in cmd
    assert "--user-data-dir=/tmp/awnix-host-demo-app-999" in cmd
    assert "--window-size=1280,720" in cmd

    r_rt = subprocess.run([sys.executable, str(HOST_BIN), "--check-runtime"], capture_output=True, text=True, check=False)
    wk_ok, _ = host._probe_webkit_runtime()
    if host._find_chromium_bin() or wk_ok:
        assert r_rt.returncode == 0, r_rt.stderr
        assert "OK:" in r_rt.stdout
    else:
        assert r_rt.returncode == 1 and "UNAVAILABLE" in r_rt.stderr

    r_st = subprocess.run([sys.executable, str(HOST_BIN), "--self-test"], capture_output=True, text=True, check=False)
    assert r_st.returncode == 0, r_st.stderr
    assert "PASS" in r_st.stdout


def test_fleet_checkin_bin_files_dynamic_discovery_and_extension_sync(tmp_path: Path):
    fc = _load_mod("awnix_fleet_checkin_host_test", FLEET_CHECKIN_BIN)

    # Required explicit BIN_FILES entries for the OS Extension & WM Kernel stack
    for required in (
        "awnix_wm.py",
        "awnix_extensions.py",
        "awnix-ext",
        "awnix-host",
        "awnix_capture_settings.py",
    ):
        assert required in fc.BIN_FILES, f"Missing {required} from BIN_FILES"

    # Dynamic discovery picks up new executable awnix-* and awnix_*.py, skips tests/backups/units/desktops
    src_linux = tmp_path / "repo" / "desktop" / "linux"
    src_linux.mkdir(parents=True)

    new_bin = src_linux / "awnix-future-ext"
    new_bin.write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
    os.chmod(new_bin, 0o755)

    shebang_bin = src_linux / "awnix-shebang-only"
    shebang_bin.write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
    os.chmod(shebang_bin, 0o644)

    new_helper = src_linux / "awnix_future_helper.py"
    new_helper.write_text("VALUE = 42\n", encoding="utf-8")

    # Ignored candidates: tests, backups, units, desktop entries, non-executable plain notes
    (src_linux / "awnix_future_test.py").write_text("def test_x(): pass\n", encoding="utf-8")
    (src_linux / "test_awnix_future.py").write_text("def test_y(): pass\n", encoding="utf-8")
    bak = src_linux / "awnix-future-ext.bak"
    bak.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(bak, 0o755)
    tilde = src_linux / "awnix-future-ext~"
    tilde.write_text("#!/bin/sh\n", encoding="utf-8")
    os.chmod(tilde, 0o755)
    desk = src_linux / "awnix-future-ext.desktop"
    desk.write_text("[Desktop Entry]\nName=Future\n", encoding="utf-8")
    os.chmod(desk, 0o755)
    svc = src_linux / "awnix-future-ext.service"
    svc.write_text("[Unit]\nDescription=Future\n", encoding="utf-8")
    os.chmod(svc, 0o755)
    (src_linux / "awnix-plain-notes").write_text("not a script\n", encoding="utf-8")

    # Bundled extension manifests under desktop/linux/extensions/*.extension.json
    ext_dir = src_linux / "extensions"
    ext_dir.mkdir()
    (ext_dir / "capture-studio.extension.json").write_text(
        json.dumps({"schema": 1, "id": "capture-studio", "name": "Capture Studio"}) + "\n",
        encoding="utf-8",
    )
    (ext_dir / "fallback-slug.extension.json").write_text(
        json.dumps({"schema": 1, "name": "Fallback Slug"}) + "\n",
        encoding="utf-8",
    )
    (ext_dir / "bad-id.extension.json").write_text(
        json.dumps({"schema": 1, "id": "../escape"}) + "\n",
        encoding="utf-8",
    )

    discovered = fc._discover_managed_bins(src_linux)
    assert "awnix-future-ext" in discovered
    assert "awnix-shebang-only" in discovered
    assert "awnix_future_helper.py" in discovered
    for skipped in (
        "awnix_future_test.py",
        "test_awnix_future.py",
        "awnix-future-ext.bak",
        "awnix-future-ext~",
        "awnix-future-ext.desktop",
        "awnix-future-ext.service",
        "awnix-plain-notes",
    ):
        assert skipped not in discovered, f"Should not discover {skipped}"

    fake_home = tmp_path / "home"
    plan = fc._collect_artifact_plan(src_linux, fake_home, top_bar_mode="single")
    dst_map = {rel: (dst, mode, grp) for (_, dst, mode, grp, rel) in plan}

    assert "bin/awnix-future-ext" in dst_map
    assert "bin/awnix-shebang-only" in dst_map
    assert "bin/awnix_future_helper.py" in dst_map
    assert "extensions/capture-studio/extension.json" in dst_map
    assert dst_map["extensions/capture-studio/extension.json"][0] == (
        fake_home / ".local" / "share" / "awnix" / "extensions" / "capture-studio" / "extension.json"
    )
    assert dst_map["extensions/capture-studio/extension.json"][2] == "extensions"
    assert "extensions/fallback-slug/extension.json" in dst_map
    assert all("escape" not in rel for rel in dst_map)

    # Full run_checkin converges discovered bins and extension manifests cleanly (idempotent on 2nd run)
    rc1, rec1 = fc.run_checkin(
        trigger="manual",
        source_dir=tmp_path / "repo",
        home=fake_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", ""),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc1 == 0 and rec1["status"] == "converged"
    assert (fake_home / ".local" / "bin" / "awnix-future-ext").is_file()
    assert (fake_home / ".local" / "bin" / "awnix_future_helper.py").is_file()
    synced_manifest = fake_home / ".local" / "share" / "awnix" / "extensions" / "capture-studio" / "extension.json"
    assert synced_manifest.is_file()
    assert json.loads(synced_manifest.read_text(encoding="utf-8"))["id"] == "capture-studio"

    rc2, rec2 = fc.run_checkin(
        trigger="manual",
        source_dir=tmp_path / "repo",
        home=fake_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", ""),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc2 == 0 and rec2["status"] == "up_to_date" and not rec2["changed_files"]
