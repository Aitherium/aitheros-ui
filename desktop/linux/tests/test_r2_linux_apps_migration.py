"""Comprehensive R2 integration tests for migrated Linux desktop apps and daemons.

Covers:
1. Calm-obsidian color tokens & zero unintended neon (#00E5FF / #8B5CF6) across all R2 UI apps,
   hearth-web/, and awnix_xr_gestures.py (with explicit allowlisted invariants).
2. Zero blocking prompt()/confirm(), awnix_win_controls / /api/win/* / close wiring,
   extracted <script> + hearth.js syntax (`node --check`), and extract_actions_from_html filtering.
3. HTTP resilience (BrokenPipeError / ConnectionResetError, HEAD /health 200 + empty body,
   POST Content-Length & JSON validation, SO_LINGER SSE cleanup) across all 11 R2 apps.
4. awnix_wm sibling-first sys.path[0] loading and zero raw hyprctl window-action subprocesses.
5. awnix-stt-shim executable/HTTP contract, awnix-stt-shim.service isolation, and awnix-fleet-checkin.
"""

from __future__ import annotations

import base64
import http.client
import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

R2_UI_FILES: Tuple[str, ...] = (
    "awnix-uprize-desktop",
    "awnix-shell-mode",
    "aither-desktop",
    "awnix-hearth-desktop",
    "hearth-web/hearth.css",
    "hearth-web/hearth.js",
    "awnix-xr",
    "awnix-host",
    "awnix-a2ui-host",
    "awnix-voice-remote",
)

R2_ALL_APPS: Tuple[str, ...] = (
    "awnix-uprize-desktop",
    "awnix-shell-mode",
    "aither-desktop",
    "awnix-hearth-desktop",
    "awnix-xr",
    "awnix-host",
    "awnix-a2ui-host",
    "awnix-voice-remote",
    "awnix-contextd",
    "awnix-aithersearch",
    "awnix-stt-shim",
)

EXPECTED_WIN_PATHS: Tuple[str, ...] = (
    "/api/win/close",
    "/api/win/minimize",
    "/api/win/fullscreen",
    "/api/win/drag_start",
    "/api/win/drag_move",
)

NEON_RE = re.compile(r"00e5ff|8b5cf6|0,\s*229,\s*255|139,\s*92,\s*246", re.IGNORECASE)
BLOCKING_MODAL_RE = re.compile(r"(?<![A-Za-z0-9_.])(?:window\.)?(prompt|confirm)\(")


def _load_script(mod_name: str, rel_path: str):
    path = LINUX_DIR / rel_path
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _raw_http(
    port: int,
    method: str,
    path: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4.0)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, resp.read()
    finally:
        conn.close()


def _raw_wire_http(port: int, raw_request: bytes) -> Tuple[int, bytes]:
    """Send raw HTTP bytes (supports invalid/oversized Content-Length without hanging)."""
    with socket.create_connection(("127.0.0.1", port), timeout=4.0) as sock:
        sock.sendall(raw_request)
        chunks: List[bytes] = []
        sock.settimeout(2.0)
        while True:
            try:
                buf = sock.recv(4096)
            except socket.timeout:
                break
            if not buf:
                break
            chunks.append(buf)
            joined = b"".join(chunks)
            if b"\r\n\r\n" in joined:
                head, tail = joined.split(b"\r\n\r\n", 1)
                m = re.search(rb"Content-Length:\s*(\d+)", head, re.I)
                if m and len(tail) >= int(m.group(1)):
                    break
        data = b"".join(chunks)
    assert b"\r\n" in data, f"empty HTTP response: {data!r}"
    status_line = data.split(b"\r\n", 1)[0].decode("latin1")
    code = int(status_line.split()[1])
    body = data.split(b"\r\n\r\n", 1)[1] if b"\r\n\r\n" in data else b""
    return code, body


def _assert_oversized_no_body_fast_reject(port: int, path: str, *, extra_headers: bytes = b"") -> None:
    raw_req = (
        f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1\r\n".encode("ascii")
        + extra_headers
        + b"Content-Length: 999999999\r\n\r\n"
    )
    t0 = time.monotonic()
    code, _ = _raw_wire_http(port, raw_req)
    elapsed = time.monotonic() - t0
    assert code in (400, 413), f"Expected 400/413 for oversized {path}, got {code}"
    assert elapsed < 0.5, f"Oversized no-body POST {path} hung for {elapsed:.3f}s"


def _assert_win_csrf_guard(
    port: int,
    path: str = "/api/win/close",
    *,
    extra_headers: bytes = b"",
    extra_hdr_dict: Optional[Dict[str, str]] = None,
    valid_codes: Tuple[int, ...] = (200, 404, 503),
    check_valid_loopback: bool = True,
) -> None:
    base_hdrs = {"Host": f"127.0.0.1:{port}", **(extra_hdr_dict or {})}
    if not extra_hdr_dict and extra_headers:
        for line in extra_headers.decode("ascii").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                base_hdrs[k.strip()] = v.strip()

    for bad_hdrs, label in (
        ({"Origin": "https://evil.example"}, "untrusted Origin"),
        ({"Origin": "http://100.64.0.1.evil.com"}, "100.64 prefix bypass Origin"),
        ({"Origin": "http://100.64.0.1@evil.com"}, "100.64 userinfo bypass Origin"),
        ({"Origin": "http://127.0.0.1.evil.com"}, "127.0.0.1 prefix bypass Origin"),
        ({"Origin": "http://localhost.evil.com"}, "localhost prefix bypass Origin"),
        ({"Origin": "null"}, "null Origin"),
        ({"Sec-Fetch-Site": "cross-site"}, "Sec-Fetch-Site: cross-site"),
    ):
        req_hdrs = {**base_hdrs, **bad_hdrs, "Content-Type": "application/json", "Content-Length": "2"}
        code, resp_hdrs, _ = _raw_http(port, "POST", path, headers=req_hdrs, body=b"{}")
        assert code == 403, f"Expected 403 for {label} on {path} (port {port}), got {code}"
        if "Origin" in bad_hdrs:
            assert resp_hdrs.get("access-control-allow-origin") != bad_hdrs["Origin"], (
                f"Reflected untrusted Origin {bad_hdrs['Origin']} on {path}"
            )
    if check_valid_loopback:
        ok_req = (
            f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n".encode("ascii")
            + extra_headers
            + f"Origin: http://127.0.0.1:{port}\r\nSec-Fetch-Site: same-origin\r\nContent-Length: 2\r\n\r\n{{}}".encode("ascii")
        )
        ok_code, _ = _raw_wire_http(port, ok_req)
        assert ok_code in valid_codes, f"Valid loopback Origin blocked on {path}: got {ok_code}"


class _BrokenWriter:
    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def write(self, _data: bytes) -> int:
        raise self._exc

    def flush(self) -> None:
        raise self._exc


def _make_dummy_handler(cls: type, *, headers: Optional[Dict[str, str]] = None, exc: Optional[BaseException] = None):
    obj = cls.__new__(cls)
    obj.request_version = "HTTP/1.1"
    obj.command = "GET"
    obj.path = "/health"
    obj.headers = http.client.HTTPMessage()
    for k, v in (headers or {}).items():
        obj.headers[k] = v
    obj.client_address = ("127.0.0.1", 12345)
    obj.wfile = _BrokenWriter(exc or BrokenPipeError("client disconnected"))
    obj.rfile = io.BytesIO(b"")
    obj._headers_buffer = []
    obj.send_response = lambda *_a, **_kw: None
    obj.send_header = lambda *_a, **_kw: None
    obj.end_headers = lambda *_a, **_kw: None
    return obj


# ---------------------------------------------------------------------------
# Group 1: calm-obsidian tokens & allowlisted exceptions
# ---------------------------------------------------------------------------


def test_r2_calm_obsidian_tokens_and_allowlisted_exceptions(tmp_path: Path) -> None:
    strict_zero_neon_files = (
        "awnix-uprize-desktop",
        "awnix-shell-mode",
        "awnix-hearth-desktop",
        "hearth-web/hearth.css",
        "hearth-web/hearth.js",
        "awnix-xr",
        "awnix-host",
        "awnix-a2ui-host",
        "awnix-voice-remote",
        "awnix_xr_gestures.py",
        "awnix-contextd",
        "awnix-aithersearch",
        "awnix-stt-shim",
    )
    for rel in strict_zero_neon_files:
        txt = (LINUX_DIR / rel).read_text(encoding="utf-8")
        hits = [
            (idx, line.strip())
            for idx, line in enumerate(txt.splitlines(), 1)
            if NEON_RE.search(line)
        ]
        assert not hits, f"Unexpected neon color tokens in {rel}: {hits}"

    # Verify calm-obsidian surface & accent tokens appear in migrated UI files.
    calm_checks: Dict[str, Tuple[str, ...]] = {
        "awnix-uprize-desktop": ("#111214", "#16181c", "#1f2228"),
        "awnix-shell-mode": ("#111214", "#16181c", "#1f2228", "#6ea8fe"),
        "awnix-hearth-desktop": ("#07080b", "#16181c", "#1f2228"),
        "hearth-web/hearth.css": ("#111214", "#16181c", "#1f2228"),
        "awnix-xr": ("#111214", "#16181c", "#1f2228", "#6ea8fe"),
        "awnix-host": ("#111214", "#16181c", "#6ea8fe"),
        "awnix-a2ui-host": ("#111214", "#16181c", "#1f2228", "#6ea8fe"),
        "awnix-voice-remote": ("#111214", "#16181c", "#1f2228", "#6ea8fe"),
    }
    for rel, tokens in calm_checks.items():
        low = (LINUX_DIR / rel).read_text(encoding="utf-8").lower()
        for tok in tokens:
            assert tok in low, f"Missing calm-obsidian token {tok} in {rel}"

    # Check awnix-voice-remote MOBILE_HTML, WATCH_HTML, and render_pair_page_html.
    vr = _load_script("r2_vr_tokens", "awnix-voice-remote")
    pair_html = vr.render_pair_page_html(token="tok-123", node_id="awnix0", port=9448, ips=["127.0.0.1"])
    for label, html_doc in (("MOBILE_HTML", vr.MOBILE_HTML), ("WATCH_HTML", vr.WATCH_HTML), ("PAIR_HTML", pair_html)):
        low = html_doc.lower()
        assert "#111214" in low and "#16181c" in low and "#6ea8fe" in low, f"{label} missing calm-obsidian tokens"
        assert not NEON_RE.search(html_doc), f"{label} contains neon color"

    # Check awnix_xr_gestures fallback bank and awnix-a2ui-host default brand skin use #6EA8FE.
    xrg = _load_script("r2_xrg_tokens", "awnix_xr_gestures.py")
    strat = xrg.AirStratagemEngine(manifest_path=tmp_path / "missing-stratagems.json")
    cmd_bank = [b for b in (strat.manifest.get("banks") or []) if b.get("id") == "command"][0]
    assert cmd_bank["color"] == "#6EA8FE"

    a2 = _load_script("r2_a2_tokens", "awnix-a2ui-host")
    skin = a2._read_active_brand_skin(home=tmp_path)
    assert skin["accent"] == "#6EA8FE"

    # Verify preserved exceptions:
    # 1) awnix-xr keeps --bg:#000000 in XR_HUD_HTML for XREAL Micro-OLED optical transparency.
    xr = _load_script("r2_xr_tokens", "awnix-xr")
    assert "--bg:#000000" in xr.XR_HUD_HTML

    # 2) aither-desktop keeps LEGACY_PRESETS["aitherium-obsidian"], PROGRESSION_STAGES["aitheros"],
    #    and DEFAULT_PLATFORM_WORKSPACE intact; only those allowlisted lines contain neon.
    ad_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    ad = _load_script("r2_ad_tokens", "aither-desktop")
    assert ad.PRESETS["aitherium-obsidian"]["accent"] == "#38bdf8"
    assert ad.PRESETS["aitherium-obsidian"]["accent_alt"] in ("#60a5fa", "#8b5cf6")
    assert ad.PROGRESSION_STAGES["aitheros"]["accent"] == "#38bdf8"
    assert ad.DEFAULT_PLATFORM_WORKSPACE["portal_url"] == "https://app.aitherium.com"
    assert ad.DEFAULT_PLATFORM_WORKSPACE["accent"] == "#38bdf8"

    ad_lines = ad_src.splitlines()
    for idx, line in enumerate(ad_lines, 1):
        if not NEON_RE.search(line):
            continue
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        # Only preset definitions (lines 1-230) and platform workspace defaults (lines 605-1000) may retain neon.
        assert (1 <= idx <= 230) or (605 <= idx <= 1000), (
            f"Unexpected neon token outside preserved aither-desktop presets/platform workspace at L{idx}: {line}"
        )

    # 3) awnix-mission-control-server remains untouched for tenant branding / app.aitherium.com defaults.
    mc_src = (LINUX_DIR / "awnix-mission-control-server").read_text(encoding="utf-8")
    assert '"#38bdf8"' in mc_src
    assert "https://app.aitherium.com" in mc_src


# ---------------------------------------------------------------------------
# Group 2: zero prompt()/confirm(), win-controls, node --check, close wiring
# ---------------------------------------------------------------------------


def test_r2_zero_blocking_prompt_or_confirm_and_win_controls_wiring(tmp_path: Path) -> None:
    ui_scan_files = (
        "awnix-uprize-desktop",
        "awnix-shell-mode",
        "aither-desktop",
        "awnix-hearth-desktop",
        "hearth-web/hearth.js",
        "awnix-xr",
        "awnix-host",
        "awnix-a2ui-host",
        "awnix-voice-remote",
    )
    for rel in ui_scan_files:
        txt = (LINUX_DIR / rel).read_text(encoding="utf-8")
        for idx, line in enumerate(txt.splitlines(), 1):
            if line.lstrip().startswith(("#", "//", "/*", "*")):
                continue
            assert not BLOCKING_MODAL_RE.search(line), f"Blocking prompt/confirm found in {rel}:{idx}: {line.strip()}"

    # WIN_CONTROLS_PATHS parity + _win_handle delegation across HTTP servers.
    for rel in ("awnix-uprize-desktop", "awnix-shell-mode", "awnix-hearth-desktop", "awnix-xr", "awnix-a2ui-host", "awnix-voice-remote"):
        mod = _load_script(f"r2_wc_{rel.replace('-', '_')}", rel)
        assert tuple(mod.WIN_CONTROLS_PATHS) == EXPECTED_WIN_PATHS, f"WIN_CONTROLS_PATHS mismatch in {rel}"
        orig_wc = mod._wc
        try:
            mod._wc = None
            code, body = mod._win_handle("/api/win/close")
            assert code == 503 and body.get("ok") is False, f"{rel} should return 503 when _wc is None"
        finally:
            mod._wc = orig_wc

    host_mod = _load_script("r2_wc_host", "awnix-host")
    assert tuple(host_mod.WIN_CONTROLS_PATHS) == EXPECTED_WIN_PATHS
    host_src = (LINUX_DIR / "awnix-host").read_text(encoding="utf-8")
    assert "closeWindow" in host_src and "Gtk.HeaderBar" in host_src and "KEY_w" in host_src

    a2_src = (LINUX_DIR / "awnix-a2ui-host").read_text(encoding="utf-8")
    assert "btn_close" in a2_src and "Close (Esc / Ctrl+W)" in a2_src and "win.close()" in a2_src

    # Verify _inject_win_controls output + node --check on every <script> block + hearth.js.
    up = _load_script("r2_wc_uprize_html", "awnix-uprize-desktop")
    hd = _load_script("r2_wc_hearth_html", "awnix-hearth-desktop")
    xr = _load_script("r2_wc_xr_html", "awnix-xr")
    vr = _load_script("r2_wc_vr_html", "awnix-voice-remote")

    injected_docs = {
        "uprize_fallback": up.build_local_fallback_html("Audit build", "build", "Audit", "#6ea8fe"),
        "uprize_wrapped": up.sanitize_and_wrap_html("<div><button id='go'>Run</button></div>", "Wrapped", "#6ea8fe"),
        "hearth_index": hd._inject_win_controls((LINUX_DIR / "hearth-web" / "index.html").read_text(encoding="utf-8")),
        "xr_hud": xr._inject_win_controls(xr.XR_HUD_HTML),
        "vr_mobile": vr._inject_win_controls(vr.MOBILE_HTML),
        "vr_watch": vr._inject_win_controls(vr.WATCH_HTML),
        "vr_pair": vr._inject_win_controls(vr.render_pair_page_html(token="t", node_id="n1", port=9448, ips=["127.0.0.1"])),
    }
    for name, doc in injected_docs.items():
        assert doc is not None
        for marker in ("btn-win-min", "btn-win-max", "btn-win-close", "awnix-modal"):
            assert marker in doc, f"Missing {marker} in {name}"
        scripts = re.findall(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", doc, flags=re.IGNORECASE)
        assert scripts, f"No <script> blocks found in {name}"
        for idx, sc in enumerate(scripts):
            if not sc.strip():
                continue
            js_file = tmp_path / f"{name}_{idx}.js"
            js_file.write_text(sc, encoding="utf-8")
            proc = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True, check=False)
            assert proc.returncode == 0, f"node --check failed on {name} script {idx}: {proc.stderr}"

    hearth_js_proc = subprocess.run(
        ["node", "--check", str(LINUX_DIR / "hearth-web" / "hearth.js")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert hearth_js_proc.returncode == 0, hearth_js_proc.stderr

    # Verify extract_actions_from_html filters out injected window controls & modal buttons.
    actions = up.extract_actions_from_html(injected_docs["uprize_fallback"])
    action_ids = {a["actionName"] for a in actions}
    assert {"add_item", "filter_open", "boost_signal", "export_json"}.issubset(action_ids)
    for bad in ("btn-win-min", "btn-win-max", "btn-win-close", "awnix-modal-ok", "awnix-modal-cancel"):
        assert bad not in action_ids and bad.replace("-", "_") not in action_ids


# ---------------------------------------------------------------------------
# Group 3: BrokenPipeError / ConnectionResetError, HEAD, POST validation
# ---------------------------------------------------------------------------


def test_r2_http_broken_pipe_head_and_post_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # --- Part A: Unit BrokenPipeError & ConnectionResetError across all 11 apps ---
    for exc_cls in (BrokenPipeError, ConnectionResetError):
        exc = exc_cls("simulated disconnect")

        # 1) Module-level _win_send_bytes with _wc=None
        for mod_name, rel in (
            ("r2_bp_up", "awnix-uprize-desktop"),
            ("r2_bp_sm", "awnix-shell-mode"),
            ("r2_bp_hd", "awnix-hearth-desktop"),
            ("r2_bp_xr", "awnix-xr"),
            ("r2_bp_vr", "awnix-voice-remote"),
        ):
            mod = _load_script(f"{mod_name}_{exc_cls.__name__}", rel)
            monkeypatch.setattr(mod, "_wc", None)
            h = _make_dummy_handler(http.server.BaseHTTPRequestHandler, exc=exc)
            assert mod._win_send_bytes(h, 200, b"{}", "application/json") is False

        # 2) awnix-contextd
        cd = _load_script(f"r2_bp_cd_{exc_cls.__name__}", "awnix-contextd")
        monkeypatch.setattr(cd, "_wc", None)
        bus = cd.ContextBus(vision_coord=False)
        cd_h = _make_dummy_handler(cd._make_handler(bus), exc=exc)
        cd_h._send_json(200, {"ok": True})

        # 3) awnix-aithersearch
        as_mod = _load_script(f"r2_bp_as_{exc_cls.__name__}", "awnix-aithersearch")
        monkeypatch.setattr(as_mod, "_wc", None)
        eng = as_mod.LocalSearchEngine(offline_mode=True)
        as_h = _make_dummy_handler(as_mod._make_handler(eng), exc=exc)
        as_h._send_json(200, {"ok": True})

        # 4) awnix-stt-shim
        stt = _load_script(f"r2_bp_stt_{exc_cls.__name__}", "awnix-stt-shim")
        stt_h = _make_dummy_handler(stt._Handler, exc=exc)
        assert stt_h._send_json(200, {"ok": True}) is False

        # 5) awnix-a2ui-host
        a2 = _load_script(f"r2_bp_a2_{exc_cls.__name__}", "awnix-a2ui-host")
        a2_mgr = a2.A2UIWindowManager(state_dir=tmp_path / f"a2-{exc_cls.__name__}", poster=lambda *_a, **_k: None)
        a2_srv = a2.create_http_server(a2_mgr, host="127.0.0.1", port=0)
        try:
            a2_h = _make_dummy_handler(a2_srv.RequestHandlerClass, exc=exc)
            a2_h._send_json(200, {"ok": True})
        finally:
            a2_srv.server_close()

        # 6) awnix-xr XrHandler
        xr = _load_script(f"r2_bp_xr_h_{exc_cls.__name__}", "awnix-xr")
        xrg = _load_script(f"r2_bp_xrg_{exc_cls.__name__}", "awnix_xr_gestures.py")
        xr_bus = xrg.SpatialGestureBus(config_path=tmp_path / "xr.json", dry_run=True)
        xr_dm = xr.XrDisplayManager(xr_bus.hypr, snapshot_file=tmp_path / "snap.json", config_path=tmp_path / "xr.json")
        xr_h = _make_dummy_handler(xr.create_xr_handler(xr_bus, xr_dm, "tok", 0), exc=exc)
        xr_h._send_json({"ok": True})

        # 7) awnix-host Handler
        hs = _load_script(f"r2_bp_hs_{exc_cls.__name__}", "awnix-host")
        static_d = tmp_path / f"hs-static-{exc_cls.__name__}"
        static_d.mkdir(exist_ok=True)
        (static_d / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
        host_srv = hs.AwnixHostServer(ext_id="r2-test", static_dir=static_d, port=0, home=tmp_path)
        host_srv.start()
        try:
            hs_h = _make_dummy_handler(host_srv._httpd.RequestHandlerClass, exc=exc)
            hs_h._send_json(200, {"ok": True})
        finally:
            host_srv.stop()

        # 8) awnix-voice-remote VoiceRemoteHandler
        vr = _load_script(f"r2_bp_vr_h_{exc_cls.__name__}", "awnix-voice-remote")
        vr_cls = vr.make_handler("vr-tok", peers={}, self_id="n1", disable_thread_sync=True)
        vr_h = _make_dummy_handler(vr_cls, exc=exc)
        vr_h._send_json(200, {"ok": True})
        vr_h._send_text(200, "ok")

        # 9) awnix-uprize-desktop UprizeLocalWebServer Handler
        up_bp = _load_script(f"r2_bp_up_h_{exc_cls.__name__}", "awnix-uprize-desktop")
        up_bp_srv = up_bp.UprizeLocalWebServer(web_dir=None, port=0)
        up_bp_srv.start()
        try:
            up_h = _make_dummy_handler(up_bp_srv._srv.RequestHandlerClass, exc=exc)
            up_h._send_json({"ok": True})
            up_h._send_text("ok")
        finally:
            up_bp_srv.stop()

        # 10) awnix-hearth-desktop HearthLocalWebServer Handler
        hd_bp = _load_script(f"r2_bp_hd_h_{exc_cls.__name__}", "awnix-hearth-desktop")
        hd_bp_srv = hd_bp.HearthLocalWebServer(
            web_dir=LINUX_DIR / "hearth-web",
            port=0,
            state_path=tmp_path / f"hd-bp-{exc_cls.__name__}.json",
            spaces_dir=tmp_path / f"hd-bp-sp-{exc_cls.__name__}",
            home=tmp_path,
            on_action=lambda _a: True,
        )
        hd_bp_srv.start()
        try:
            hd_h = _make_dummy_handler(hd_bp_srv._srv.RequestHandlerClass, exc=exc)
            hd_h._send_json({"ok": True})
            hd_h._send_text("ok")
        finally:
            hd_bp_srv.stop()

        # 11) aither-desktop Daemon Handler
        ad_bp = _load_script(f"r2_bp_ad_h_{exc_cls.__name__}", "aither-desktop")
        ad_bp_ctx = ad_bp.create_daemon_server(
            bind_host="127.0.0.1",
            port=0,
            cfg_path=tmp_path / f"ad-bp-{exc_cls.__name__}.json",
            apply_executor=lambda *_a, **_k: {"ok": True},
            start_watcher=False,
            initial_apply=False,
        )
        ad_bp_t = threading.Thread(target=ad_bp_ctx["server"].serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        ad_bp_t.start()
        try:
            ad_h = _make_dummy_handler(ad_bp_ctx["server"].RequestHandlerClass, exc=exc)
            ad_h._send(200, b'{"ok":true}')
        finally:
            ad_bp_ctx["shutdown"]()
            ad_bp_t.join(timeout=2.0)

    # --- Part B: Live ephemeral HTTP servers for all 11 apps ---
    # 1. awnix-contextd: HEAD /health, POST validation, SO_LINGER SSE /events cleanup
    cd = _load_script("r2_live_cd", "awnix-contextd")
    bus = cd.ContextBus(vision_coord=False)
    cd_srv = cd.ReusableThreadingHTTPServer(("127.0.0.1", 0), cd._make_handler(bus))
    cd_port = cd_srv.server_address[1]
    cd_t = threading.Thread(target=cd_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    cd_t.start()
    try:
        st, hdrs, body = _raw_http(cd_port, "HEAD", "/health")
        assert st == 200 and body == b"" and int(hdrs["content-length"]) > 0
        for raw_req, expected in (
            (b"POST /event HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n", 400),
            (b"POST /event HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n", 400),
            (b"POST /event HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 99999999\r\n\r\n", 413),
            (b"POST /event HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 4\r\n\r\n{bad", 400),
            (b"POST /event HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 5\r\n\r\n[1,2]", 400),
        ):
            code, _ = _raw_wire_http(cd_port, raw_req)
            assert code == expected, f"awnix-contextd expected {expected} for {raw_req!r}, got {code}"
        _assert_oversized_no_body_fast_reject(cd_port, "/event")
        # ContextBus(vision_coord=False) must return clean 503 instead of crashing with AttributeError
        st_vc_get, _, raw_vc_get = _raw_http(cd_port, "GET", "/vision/config")
        assert st_vc_get == 503 and json.loads(raw_vc_get)["error"] == "vision_module_unavailable"
        st_vc_post, _, raw_vc_post = _raw_http(
            cd_port,
            "POST",
            "/vision/config",
            headers={"Content-Type": "application/json", "Content-Length": "2"},
            body=b"{}",
        )
        assert st_vc_post == 503 and json.loads(raw_vc_post)["error"] == "vision_module_unavailable"

        # SO_LINGER immediate client reset on SSE /events
        s = socket.create_connection(("127.0.0.1", cd_port), timeout=2.0)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        s.sendall(b"GET /events HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        s.recv(512)
        s.close()
        # Publish one event to trigger write + unsubscribe of dead subscriber
        bus.publish("test.ping", {"ok": True})
        for _ in range(20):
            if bus.subscriber_count() == 0:
                break
            threading.Event().wait(0.05)
        assert bus.subscriber_count() == 0
    finally:
        cd_srv.shutdown()
        cd_srv.server_close()
        cd_t.join(timeout=2.0)

    # 2. awnix-aithersearch: HEAD /health, POST validation
    as_mod = _load_script("r2_live_as", "awnix-aithersearch")
    eng = as_mod.LocalSearchEngine(offline_mode=True)
    as_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), as_mod._make_handler(eng))
    as_port = as_srv.server_address[1]
    as_t = threading.Thread(target=as_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    as_t.start()
    try:
        st, hdrs, body = _raw_http(as_port, "HEAD", "/health")
        assert st == 200 and body == b"" and int(hdrs["content-length"]) > 0
        for raw_req in (
            b"POST /search HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n",
            b"POST /search HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -5\r\n\r\n",
            b"POST /search HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 99999999\r\n\r\n",
            b"POST /search HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\n{bad",
            b"POST /search HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\n[1,2]",
        ):
            code, _ = _raw_wire_http(as_port, raw_req)
            assert code == 400, f"awnix-aithersearch expected 400 for {raw_req!r}, got {code}"
        _assert_oversized_no_body_fast_reject(as_port, "/search")
    finally:
        as_srv.shutdown()
        as_srv.server_close()
        as_t.join(timeout=2.0)

    # 3. awnix-stt-shim: HEAD /health, POST validation
    stt = _load_script("r2_live_stt", "awnix-stt-shim")
    stt_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), stt._Handler)
    stt_port = stt_srv.server_address[1]
    stt_t = threading.Thread(target=stt_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    stt_t.start()
    try:
        st, hdrs, body = _raw_http(stt_port, "HEAD", "/health")
        assert st == 200 and body == b"" and int(hdrs["content-length"]) > 0
        for raw_req in (
            b"POST /voice/transcribe/base64 HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n",
            b"POST /voice/transcribe/base64 HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n",
            b"POST /voice/transcribe/base64 HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 999999999\r\n\r\n",
            b"POST /voice/transcribe/base64 HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\n{bad",
            b"POST /voice/transcribe/base64 HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\n[1,2]",
        ):
            code, _ = _raw_wire_http(stt_port, raw_req)
            assert code == 400, f"awnix-stt-shim expected 400 for {raw_req!r}, got {code}"
        _assert_oversized_no_body_fast_reject(stt_port, "/voice/transcribe/base64")
    finally:
        stt_srv.shutdown()
        stt_srv.server_close()
        stt_t.join(timeout=2.0)

    # 4. awnix-host: HEAD /api/aither/health + POST validation
    hs = _load_script("r2_live_host", "awnix-host")
    sdir = tmp_path / "host-live"
    sdir.mkdir()
    (sdir / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
    hs_srv = hs.AwnixHostServer(ext_id="r2-live", static_dir=sdir, port=0, home=tmp_path, allow_all_caps=True)
    hs_srv.start()
    try:
        hs_port = hs_srv.bound_port
        st, hdrs, body = _raw_http(hs_port, "HEAD", "/api/aither/health")
        assert st == 200 and body == b"" and int(hdrs["content-length"]) > 0
        for raw_req, expected in (
            (b"POST /api/aither/copy HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n", 400),
            (b"POST /api/aither/copy HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n", 413),
            (b"POST /api/aither/copy HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 99999999\r\n\r\n", 413),
            (b"POST /api/aither/copy HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\n{bad", 400),
            (b"POST /api/aither/copy HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\n[1,2]", 400),
        ):
            code, _ = _raw_wire_http(hs_port, raw_req)
            assert code == expected, f"awnix-host expected {expected} for {raw_req!r}, got {code}"
        _assert_oversized_no_body_fast_reject(hs_port, "/api/aither/copy")
        _assert_win_csrf_guard(hs_port, "/api/win/close")
    finally:
        hs_srv.stop()

    # 5. awnix-xr: hardened POST validation (400 on bad/negative/oversized CL & bad/non-dict JSON)
    xr = _load_script("r2_live_xr", "awnix-xr")
    xrg = _load_script("r2_live_xrg", "awnix_xr_gestures.py")
    xr_bus = xrg.SpatialGestureBus(config_path=tmp_path / "xr-live.json", dry_run=True)
    xr_dm = xr.XrDisplayManager(xr_bus.hypr, snapshot_file=tmp_path / "xr-snap.json", config_path=tmp_path / "xr-live.json")
    xr_srv = xr.ThreadingHTTPServer(("127.0.0.1", 0), xr.create_xr_handler(xr_bus, xr_dm, "tok", 0))
    xr_port = xr_srv.server_address[1]
    xr_t = threading.Thread(target=xr_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    xr_t.start()
    try:
        for raw_req in (
            b"POST /api/xr/gesture HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n",
            b"POST /api/xr/gesture HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n",
            b"POST /api/xr/gesture HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 99999999\r\n\r\n",
            b"POST /api/xr/gesture HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\n{bad",
            b"POST /api/xr/gesture HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\n[1,2]",
        ):
            code, _ = _raw_wire_http(xr_port, raw_req)
            assert code == 400, f"awnix-xr expected 400 for {raw_req!r}, got {code}"
        # Empty POST to /api/win/close still routes cleanly (not 400); invalid /api/win/* returns 400
        code, _ = _raw_wire_http(xr_port, b"POST /api/win/close HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n")
        assert code in (200, 404, 503)
        code_inv, _ = _raw_wire_http(xr_port, b"POST /api/win/invalid HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}")
        assert code_inv == 400, f"awnix-xr expected 400 on /api/win/invalid, got {code_inv}"
        _assert_oversized_no_body_fast_reject(xr_port, "/api/xr/gesture")
        _assert_win_csrf_guard(xr_port, "/api/win/close")
        _assert_win_csrf_guard(xr_port, "/api/xr/gesture", valid_codes=(200, 400))
        # N1: verify zero ACAO reflection on prefix-bypass Origins, and allow genuine Tailnet 100.64.0.0/10
        for bad_orig in ("http://100.64.0.1.evil.com", "http://100.64.0.1@evil.com", "http://127.0.0.1.evil.com", "null"):
            opt_code, opt_hdrs, _ = _raw_http(xr_port, "OPTIONS", "/api/xr/gesture", headers={"Origin": bad_orig})
            assert opt_code == 403
            assert "access-control-allow-origin" not in opt_hdrs
        tn_code, tn_hdrs, _ = _raw_http(
            xr_port,
            "POST",
            "/api/xr/gesture",
            headers={"Origin": "http://100.64.0.1:9455", "Content-Type": "application/json", "Content-Length": "2"},
            body=b"{}",
        )
        assert tn_code == 200 and tn_hdrs.get("access-control-allow-origin") == "http://100.64.0.1:9455"
    finally:
        xr_srv.shutdown()
        xr_srv.server_close()
        xr_t.join(timeout=2.0)

    # 6. awnix-a2ui-host: hardened POST validation
    a2 = _load_script("r2_live_a2", "awnix-a2ui-host")
    a2_mgr = a2.A2UIWindowManager(state_dir=tmp_path / "a2-live", poster=lambda *_a, **_k: None)
    a2_srv = a2.create_http_server(a2_mgr, host="127.0.0.1", port=0)
    a2_port = a2_srv.server_address[1]
    a2_t = threading.Thread(target=a2_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    a2_t.start()
    try:
        for raw_req in (
            b"POST /spawn HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n",
            b"POST /spawn HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n",
            b"POST /spawn HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 99999999\r\n\r\n",
            b"POST /spawn HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\n{bad",
            b"POST /spawn HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\n[1,2]",
        ):
            code, _ = _raw_wire_http(a2_port, raw_req)
            assert code == 400, f"awnix-a2ui-host expected 400 for {raw_req!r}, got {code}"
        code, _ = _raw_wire_http(a2_port, b"POST /api/win/close HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n")
        assert code in (200, 404, 503)
        code_inv, _ = _raw_wire_http(a2_port, b"POST /api/win/invalid HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}")
        assert code_inv == 400, f"awnix-a2ui-host expected 400 on /api/win/invalid, got {code_inv}"
        _assert_oversized_no_body_fast_reject(a2_port, "/spawn")
        _assert_win_csrf_guard(a2_port, "/api/win/close")
    finally:
        a2_srv.shutdown()
        a2_srv.server_close()
        a2_t.join(timeout=2.0)

    # 7. awnix-uprize-desktop: UprizeLocalWebServer POST validation
    up = _load_script("r2_live_up", "awnix-uprize-desktop")
    up_srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    up_srv.start()
    try:
        up_port = up_srv.port
        for raw_req in (
            b"POST /api/stage HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n",
            b"POST /api/stage HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n",
            b"POST /api/stage HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\n{bad",
            b"POST /api/stage HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\n[1,2]",
        ):
            code, _ = _raw_wire_http(up_port, raw_req)
            assert code == 400, f"awnix-uprize-desktop expected 400 for {raw_req!r}, got {code}"
        for ov_path in ("/api/stage", "/api/win/close", "/api/uprize/generate-ui"):
            _assert_oversized_no_body_fast_reject(up_port, ov_path)
        _assert_win_csrf_guard(up_port, "/api/win/close")
        _assert_win_csrf_guard(up_port, "/api/uprize/generate-ui", valid_codes=(200, 400))
        opt_bad_code, opt_bad_hdrs, _ = _raw_http(
            up_port, "OPTIONS", "/api/uprize/generate-ui", headers={"Origin": "https://evil.example"}
        )
        assert opt_bad_code == 403 and "access-control-allow-origin" not in opt_bad_hdrs
    finally:
        up_srv.stop()

    # 8. awnix-hearth-desktop: HearthLocalWebServer POST validation
    hd = _load_script("r2_live_hd", "awnix-hearth-desktop")
    hd_srv = hd.HearthLocalWebServer(
        web_dir=LINUX_DIR / "hearth-web",
        port=0,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
        home=tmp_path,
        on_action=lambda _argv: True,
    )
    hd_srv.start()
    try:
        hd_port = hd_srv.port
        for raw_req in (
            b"POST /api/scene HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n",
            b"POST /api/scene HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n",
            b"POST /api/scene HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\n{bad",
            b"POST /api/scene HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\n[1,2]",
            b"POST /api/scene HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n\xff\xfe",
        ):
            code, _ = _raw_wire_http(hd_port, raw_req)
            assert code == 400, f"awnix-hearth-desktop expected 400 for {raw_req!r}, got {code}"
        _assert_oversized_no_body_fast_reject(hd_port, "/api/scene")
        _assert_win_csrf_guard(hd_port, "/api/win/close")
        code_inv, _ = _raw_wire_http(hd_port, b"POST /api/win/invalid HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}")
        assert code_inv == 400, f"awnix-hearth-desktop expected 400 on /api/win/invalid, got {code_inv}"
    finally:
        hd_srv.stop()

    # 9. aither-desktop: create_daemon_server POST validation (without touching live ~/.config)
    ad = _load_script("r2_live_ad", "aither-desktop")
    ad_ctx = ad.create_daemon_server(
        bind_host="127.0.0.1",
        port=0,
        cfg_path=tmp_path / "desktop.json",
        apply_executor=lambda *_a, **_k: {"ok": True},
        start_watcher=False,
        initial_apply=False,
    )
    ad_t = threading.Thread(target=ad_ctx["server"].serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    ad_t.start()
    try:
        ad_port = ad_ctx["port"]
        for raw_req in (
            b"POST /theme HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n",
            b"POST /theme HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n",
            b"POST /theme HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 4\r\n\r\n{bad",
            b"POST /theme HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 5\r\n\r\n[1,2]",
        ):
            code, _ = _raw_wire_http(ad_port, raw_req)
            assert code == 400, f"aither-desktop expected 400 for {raw_req!r}, got {code}"
        for ov_path in ("/theme", "/gpu/lease/acquire"):
            _assert_oversized_no_body_fast_reject(ad_port, ov_path)
        # N2: /gpu/lease/{acquire,heartbeat,release} reject bad JSON, non-dict JSON, bad UTF-8, and invalid vram_mb with 400
        for lease_path in ("/gpu/lease/acquire", "/gpu/lease/heartbeat", "/gpu/lease/release"):
            for bad_body in (b"{bad", b"[1,2]", b"null", b"123", b'"x"', b"\xff\xfe"):
                raw_req = (
                    f"POST {lease_path} HTTP/1.1\r\nHost: 127.0.0.1:{ad_port}\r\n"
                    f"Content-Type: application/json\r\nContent-Length: {len(bad_body)}\r\n\r\n".encode("ascii")
                    + bad_body
                )
                code, _ = _raw_wire_http(ad_port, raw_req)
                assert code == 400, f"aither-desktop {lease_path} expected 400 for {bad_body!r}, got {code}"
        for bad_vram in (b'{"vram_mb":"abc"}', b'{"vram_mb":true}', b'{"vram_mb":0}', b'{"vram_mb":-64}', b'{"vram_mb":1.5}'):
            code, _, _ = _raw_http(
                ad_port,
                "POST",
                "/gpu/lease/acquire",
                headers={"Content-Type": "application/json", "Content-Length": str(len(bad_vram))},
                body=bad_vram,
            )
            assert code == 400, f"aither-desktop /gpu/lease/acquire expected 400 for {bad_vram!r}, got {code}"
        # Valid /gpu/lease/{acquire,heartbeat,release} roundtrip
        acq_code, _, acq_raw = _raw_http(
            ad_port,
            "POST",
            "/gpu/lease/acquire",
            headers={"Content-Type": "application/json", "Content-Length": "16"},
            body=b'{"vram_mb":4096}',
        )
        assert acq_code == 200
        acq_doc = json.loads(acq_raw)
        assert acq_doc["ok"] is True and acq_doc["granted_mb"] == 4096
        hb_body = json.dumps({"token": acq_doc["token"]}).encode("utf-8")
        hb_code, _, _ = _raw_http(
            ad_port,
            "POST",
            "/gpu/lease/heartbeat",
            headers={"Content-Type": "application/json", "Content-Length": str(len(hb_body))},
            body=hb_body,
        )
        assert hb_code == 200
        rel_code, _, _ = _raw_http(
            ad_port,
            "POST",
            "/gpu/lease/release",
            headers={"Content-Type": "application/json", "Content-Length": str(len(hb_body))},
            body=hb_body,
        )
        assert rel_code == 200
        # N3 & N1: CSRF Origin / Sec-Fetch-Site 403 enforcement & prefix-bypass CORS protection on aither-desktop
        for ad_route in ("/theme", "/config", "/stage", "/mem-relief", "/gpu/lease/acquire"):
            _assert_win_csrf_guard(
                ad_port,
                ad_route,
                extra_headers=b"Content-Type: application/json\r\n",
                valid_codes=(200, 400),
                check_valid_loopback=(ad_route not in ("/mem-relief", "/gpu/lease/acquire")),
            )
        # Valid aither:// and same-origin loopback requests work on aither-desktop
        aither_code, aither_hdrs, _ = _raw_http(
            ad_port,
            "POST",
            "/theme",
            headers={"Origin": "aither://space", "Content-Type": "application/json", "Content-Length": "2"},
            body=b"{}",
        )
        assert aither_code == 200 and aither_hdrs.get("access-control-allow-origin") == "aither://space"
        for bad_orig in ("http://127.0.0.1.evil.com", "http://100.64.0.1@evil.com", "null"):
            opt_code, opt_hdrs, _ = _raw_http(ad_port, "OPTIONS", "/theme", headers={"Origin": bad_orig})
            assert opt_code == 403 and "access-control-allow-origin" not in opt_hdrs
    finally:
        ad_ctx["shutdown"]()
        ad_t.join(timeout=2.0)

    # 10. awnix-shell-mode: _start_window_bridge _Handler on ephemeral port=0
    sm = _load_script("r2_live_sm", "awnix-shell-mode")
    captured: Dict[str, Any] = {}
    orig_ths = http.server.ThreadingHTTPServer

    class _CaptureServer(orig_ths):
        def __init__(self, _addr, handler_cls):
            super().__init__(("127.0.0.1", 0), handler_cls)
            captured["srv"] = self
            captured["ready"].set()

    captured["ready"] = threading.Event()
    monkeypatch.setattr(http.server, "ThreadingHTTPServer", _CaptureServer)
    sm._start_window_bridge()
    assert captured["ready"].wait(timeout=3.0)
    sm_srv = captured["srv"]
    try:
        sm_port = sm_srv.server_address[1]
        st, _, raw = _raw_http(sm_port, "GET", "/health")
        assert st == 200 and json.loads(raw)["ok"] is True
        for exc_cls in (BrokenPipeError, ConnectionResetError):
            sm_h = _make_dummy_handler(sm_srv.RequestHandlerClass, exc=exc_cls("disconnect"))
            assert sm_h._send_json(200, {"ok": True}) is False
        for raw_req in (
            b"POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n",
            b"POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n",
            b"POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 4\r\n\r\n{bad",
            b"POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 5\r\n\r\n[1,2]",
            b"POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 4\r\n\r\nnull",
            b"POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 3\r\n\r\n123",
            b'POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 3\r\n\r\n"x"',
            b"POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n\xff\xfe",
        ):
            code, _ = _raw_wire_http(sm_port, raw_req)
            assert code == 400, f"awnix-shell-mode expected 400 for {raw_req!r}, got {code}"
        # Preserve empty POST compatibility on /focus while rejecting unknown routes with 404
        empty_code, _ = _raw_wire_http(sm_port, b"POST /focus HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\n\r\n")
        assert empty_code == 200
        unk_code, _ = _raw_wire_http(
            sm_port,
            b"POST /unknown-bridge-route HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}",
        )
        assert unk_code == 404
        _assert_oversized_no_body_fast_reject(sm_port, "/focus")
        _assert_win_csrf_guard(sm_port, "/api/win/close", extra_headers=b"Content-Type: application/json\r\n")
    finally:
        sm_srv.shutdown()
        sm_srv.server_close()

    # 11. awnix-voice-remote: VoiceRemoteHandler POST validation
    vr = _load_script("r2_live_vr", "awnix-voice-remote")
    vr_cls = vr.make_handler("vr-secret-tok", peers={}, self_id="n1", disable_thread_sync=True)
    vr_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), vr_cls)
    vr_port = vr_srv.server_address[1]
    vr_t = threading.Thread(target=vr_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    vr_t.start()
    try:
        auth_hdr = b"Authorization: Bearer vr-secret-tok\r\n"
        for raw_req, expected in (
            (b"POST /api/ask HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: abc\r\n\r\n", 400),
            (b"POST /api/ask HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: -1\r\n\r\n", 413),
            (b"POST /api/ask HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: 99999999\r\n\r\n", 413),
            (b"POST /api/ask HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: 4\r\n\r\n{bad", 400),
            (b"POST /api/ask HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: 5\r\n\r\n[1,2]", 400),
        ):
            code, _ = _raw_wire_http(vr_port, raw_req)
            assert code == expected, f"awnix-voice-remote expected {expected} for {raw_req!r}, got {code}"
        _assert_oversized_no_body_fast_reject(vr_port, "/api/win/close")
        _assert_oversized_no_body_fast_reject(vr_port, "/api/ask", extra_headers=auth_hdr)
        _assert_win_csrf_guard(vr_port, "/api/win/close")
    finally:
        vr_srv.shutdown()
        vr_srv.server_close()
        vr_t.join(timeout=2.0)


# ---------------------------------------------------------------------------
# Group 4: awnix_wm sibling-first priority & zero raw hyprctl subprocesses
# ---------------------------------------------------------------------------


def test_r2_awnix_wm_delegation_and_zero_raw_hyprctl_subprocesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Isolate from any earlier test file that cached ~/.local/bin/awnix_wm.py in sys.modules,
    # while still exercising each module's own sibling-first sys.path[0] loader.
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "awnix_wm", raising=False)
    monkeypatch.delitem(sys.modules, "awnix_win_controls", raising=False)
    # Verify sibling-first sys.path[0] loading across all 6 WM-consuming modules.
    sibling_wm = str((LINUX_DIR / "awnix_wm.py").resolve())

    # Regression for F5: awnix_win_controls._load_awnix_wm() must promote sibling desktop/linux to sys.path[0]
    # even when desktop/linux starts at sys.path[1] and HOME/.local/bin contains a poisoned awnix_wm.py.
    poison_home = tmp_path / "poison-home"
    poison_bin = poison_home / ".local" / "bin"
    poison_bin.mkdir(parents=True)
    (poison_bin / "awnix_wm.py").write_text('raise RuntimeError("POISONED_AWNIX_WM_IMPORTED")\n', encoding="utf-8")
    dummy_dir = tmp_path / "dummy-first"
    dummy_dir.mkdir()
    monkeypatch.setenv("HOME", str(poison_home))
    monkeypatch.setattr(sys, "path", [str(dummy_dir), str(LINUX_DIR)])
    wc_mod = _load_script("r2_wc_poison_check", "awnix_win_controls.py")
    assert wc_mod._awnix_wm is not None
    assert Path(wc_mod._awnix_wm.__file__).resolve() == Path(sibling_wm)
    monkeypatch.delitem(sys.modules, "awnix_wm", raising=False)
    monkeypatch.delitem(sys.modules, "awnix_win_controls", raising=False)
    for rel in (
        "awnix-uprize-desktop",
        "awnix-shell-mode",
        "aither-desktop",
        "awnix-hearth-desktop",
        "awnix_xr_gestures.py",
        "awnix-contextd",
    ):
        src = (LINUX_DIR / rel).read_text(encoding="utf-8")
        assert "sys.path.insert(0," in src and "awnix_wm" in src, f"{rel} missing sibling-first sys.path[0] for awnix_wm"

    def _forbid_subprocess(*_a, **_kw):
        raise AssertionError("raw subprocess invoked when awnix_wm delegation should have handled it")

    class _FakeWm:
        def __init__(self) -> None:
            self.calls: List[Tuple[str, Any]] = []

        def hypr_dispatch(self, action: str, arg: str = "") -> bool:
            self.calls.append(("hypr_dispatch", (action, arg)))
            return True

        def focus_or_raise(self, addr: str) -> Dict[str, Any]:
            self.calls.append(("focus_or_raise", addr))
            return {"ok": True, "address": addr}

        def close_window(self, addr: str, **_kw: Any) -> Dict[str, Any]:
            self.calls.append(("close_window", addr))
            return {"ok": True, "address": addr}

        def hypr_json(self, cmd: List[str]) -> Any:
            self.calls.append(("hypr_json", list(cmd)))
            if cmd == ["activeworkspace"]:
                return {"id": 1, "windows": 1, "hasfullscreen": False}
            if cmd == ["clients"]:
                return []
            if cmd == ["cursorpos"]:
                return {"x": 120, "y": 240}
            return {}

        def hypr_socket(self, cmd: str, **_kw: Any) -> str:
            self.calls.append(("hypr_socket", cmd))
            if cmd == "cursorpos":
                return "120, 240"
            return "ok"

        def list_clients(self) -> List[Dict[str, Any]]:
            self.calls.append(("list_clients", None))
            return [
                {
                    "address": "0xdeadbeef",
                    "class": "chrome-aitherium.com__os-Default",
                    "mapped": True,
                    "floating": False,
                    "workspace": {"id": 1},
                    "size": [1920, 1080],
                }
            ]

    # 1. awnix-uprize-desktop
    up = _load_script("r2_wm_up", "awnix-uprize-desktop")
    assert Path(up._awnix_wm.__file__).resolve() == Path(sibling_wm)
    fake_up = _FakeWm()
    monkeypatch.setattr(up, "_awnix_wm", fake_up)
    monkeypatch.setattr(up.subprocess, "Popen", _forbid_subprocess)
    monkeypatch.setattr(up.subprocess, "run", _forbid_subprocess)
    assert up._execute_bridge_argv(["hyprctl", "dispatch", "workspace", "2"]) is True
    assert ("hypr_dispatch", ("workspace", "2")) in fake_up.calls

    # 2. awnix-shell-mode
    sm = _load_script("r2_wm_sm", "awnix-shell-mode")
    assert Path(sm._awnix_wm.__file__).resolve() == Path(sibling_wm)
    fake_sm = _FakeWm()
    monkeypatch.setattr(sm, "_awnix_wm", fake_sm)
    monkeypatch.setattr(sm.subprocess, "Popen", _forbid_subprocess)
    monkeypatch.setattr(sm.subprocess, "run", _forbid_subprocess)
    assert sm._hyprctl("dispatch", "focuswindow", "address:0x1") == "ok"
    assert sm._hyprctl("dispatch", "closewindow", "address:0x1") == "ok"
    assert ("hypr_dispatch", ("focuswindow", "address:0x1")) in fake_sm.calls
    assert ("hypr_dispatch", ("closewindow", "address:0x1")) in fake_sm.calls

    # 3. aither-desktop
    ad = _load_script("r2_wm_ad", "aither-desktop")
    assert Path(ad._awnix_wm.__file__).resolve() == Path(sibling_wm)
    fake_ad = _FakeWm()
    monkeypatch.setattr(ad, "_awnix_wm", fake_ad)
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda _pat: 0)
    monkeypatch.setattr(ad.subprocess, "Popen", _forbid_subprocess)
    monkeypatch.setattr(ad.subprocess, "run", _forbid_subprocess)
    ad._close_embed_taskbar_windows()
    monkeypatch.setattr(ad, "_list_web_overlay_window_addrs", lambda _env=None: ["0xcafe"])
    assert ad._close_web_overlay_windows() == 1
    assert ("close_window", "0xdeadbeef") in fake_ad.calls
    assert ("close_window", "0xcafe") in fake_ad.calls

    # 4. awnix-hearth-desktop
    hd = _load_script("r2_wm_hd", "awnix-hearth-desktop")
    assert Path(hd._awnix_wm.__file__).resolve() == Path(sibling_wm)
    fake_hd = _FakeWm()
    monkeypatch.setattr(hd, "_awnix_wm", fake_hd)
    monkeypatch.setattr(hd.subprocess, "Popen", _forbid_subprocess)
    monkeypatch.setattr(hd.subprocess, "run", _forbid_subprocess)
    assert hd._is_desktop_occluded() is True
    assert ("hypr_json", ["activeworkspace"]) in fake_hd.calls
    assert ("list_clients", None) in fake_hd.calls

    # 5. awnix-contextd
    cd = _load_script("r2_wm_cd", "awnix-contextd")
    assert Path(cd._wm.__file__).resolve() == Path(sibling_wm)
    fake_cd = _FakeWm()
    monkeypatch.setattr(cd, "_wm", fake_cd)
    monkeypatch.setattr(cd.subprocess, "check_output", _forbid_subprocess)
    assert cd._hypr_json(["activeworkspace"]) == {"id": 1, "windows": 1, "hasfullscreen": False}
    assert cd._cursor_pos() == "120, 240"
    assert ("hypr_json", ["activeworkspace"]) in fake_cd.calls
    assert ("hypr_socket", "cursorpos") in fake_cd.calls

    # 6. awnix_xr_gestures.py
    xrg = _load_script("r2_wm_xrg", "awnix_xr_gestures.py")
    assert Path(xrg._awnix_wm.__file__).resolve() == Path(sibling_wm)
    xrg_src = (LINUX_DIR / "awnix_xr_gestures.py").read_text(encoding="utf-8")
    assert "hyprctl" not in xrg_src or "dispatch" not in xrg_src


# ---------------------------------------------------------------------------
# Group 5: awnix-stt-shim, awnix-stt-shim.service, awnix-fleet-checkin
# ---------------------------------------------------------------------------


def test_r2_stt_shim_unit_and_fleet_checkin_registration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shim_path = LINUX_DIR / "awnix-stt-shim"
    svc_path = LINUX_DIR / "awnix-stt-shim.service"

    # Executable mode & LF-only & zero hardcoded /home/wzns
    assert shim_path.is_file()
    assert (shim_path.stat().st_mode & 0o777) == 0o755
    assert os.access(shim_path, os.X_OK)
    shim_raw = shim_path.read_bytes()
    assert b"\r\n" not in shim_raw and b"\r" not in shim_raw
    assert "/home/wzns" not in shim_raw.decode("utf-8")

    svc_raw = svc_path.read_bytes()
    assert b"\r\n" not in svc_raw and b"\r" not in svc_raw
    svc_txt = svc_raw.decode("utf-8")
    assert "/home/wzns" not in svc_txt
    assert "ConditionUser=!root" in svc_txt
    assert "ExecStart=%h/.local/bin/awnix-stt-shim" in svc_txt

    # Live awnix-stt-shim HTTP roundtrip against mock STT backend
    backend_mode = {"fail": False}

    class _MockSttHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None:
            return

        def do_GET(self) -> None:
            raw = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            ln = int(self.headers.get("Content-Length") or "0")
            _ = self.rfile.read(ln)
            if backend_mode["fail"]:
                self.send_response(500)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            raw = json.dumps({"text": "hello calm obsidian"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    mock_stt = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockSttHandler)
    mock_port = mock_stt.server_address[1]
    mock_t = threading.Thread(target=mock_stt.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    mock_t.start()

    shim_mod = _load_script("r2_stt_live", "awnix-stt-shim")
    monkeypatch.setattr(shim_mod, "STT_PORT", mock_port)
    monkeypatch.setattr(shim_mod, "STT_URL", f"http://127.0.0.1:{mock_port}/v1/audio/transcriptions")
    shim_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), shim_mod._Handler)
    shim_port = shim_srv.server_address[1]
    shim_t = threading.Thread(target=shim_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    shim_t.start()
    try:
        st, _, h_raw = _raw_http(shim_port, "GET", "/health")
        assert st == 200
        h_doc = json.loads(h_raw)
        assert h_doc["ok"] is True and h_doc["backend_ok"] is True

        # Successful transcription (wav skips ffmpeg and posts directly via curl to mock STT)
        wav_b64 = base64.b64encode(b"RIFF" + b"\x00" * 48).decode("ascii")
        payload = json.dumps({"audio_base64": wav_b64, "format": "wav"}).encode("utf-8")
        st, _, t_raw = _raw_http(
            shim_port,
            "POST",
            "/voice/transcribe/base64",
            headers={"Content-Type": "application/json", "Content-Length": str(len(payload))},
            body=payload,
        )
        assert st == 200
        assert json.loads(t_raw) == {"ok": True, "success": True, "text": "hello calm obsidian"}

        # Error paths -> 400 (including non-base64 chars requiring validate=True and invalid UTF-8)
        for bad_body in (
            b"{}",
            json.dumps({"audio_base64": "not-valid-base64!!!"}).encode("utf-8"),
            json.dumps({"audio_base64": "ab!cd"}).encode("utf-8"),
            b"[1,2,3]",
            b"\xff\xfe",
        ):
            st, _, _ = _raw_http(
                shim_port,
                "POST",
                "/voice/transcribe/base64",
                headers={"Content-Type": "application/json", "Content-Length": str(len(bad_body))},
                body=bad_body,
            )
            assert st == 400

        # Backend failure -> 502
        backend_mode["fail"] = True
        st, _, f_raw = _raw_http(
            shim_port,
            "POST",
            "/voice/transcribe/base64",
            headers={"Content-Type": "application/json", "Content-Length": str(len(payload))},
            body=payload,
        )
        assert st == 502 and json.loads(f_raw)["ok"] is False
    finally:
        shim_srv.shutdown()
        shim_srv.server_close()
        shim_t.join(timeout=2.0)
        mock_stt.shutdown()
        mock_stt.server_close()
        mock_t.join(timeout=2.0)

    # Registration in awnix-fleet-checkin
    fc = _load_script("r2_fc_check", "awnix-fleet-checkin")
    assert "awnix-stt-shim" in fc.BIN_FILES
    assert "awnix-stt-shim.service" in fc.SYSTEMD_USER_FILES
    assert ("awnix-stt-shim.service", frozenset({"awnix-stt-shim", "awnix-stt-shim.service"})) in fc.ACTIVE_UNIT_RESTART_TRIGGERS
    plan = fc._collect_artifact_plan(LINUX_DIR, home=tmp_path)
    rels = {item[4] for item in plan}
    assert "bin/awnix-stt-shim" in rels
    assert "systemd/awnix-stt-shim.service" in rels


# ---------------------------------------------------------------------------
# Group 6: Tier-5 Adversarial Hardening (G2, G4, G5, G6)
# ---------------------------------------------------------------------------


def test_r2_tier5_voice_remote_dns_rebinding_and_win_validation() -> None:
    vr = _load_script("r2_t5_vr", "awnix-voice-remote")
    vr_cls = vr.make_handler("vr-secret-tok", peers={}, self_id="n1", disable_thread_sync=True)
    vr_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), vr_cls)
    vr_port = vr_srv.server_address[1]
    vr_t = threading.Thread(target=vr_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    vr_t.start()
    try:
        # G2: DNS-rebinding CSRF bypass (Origin == Host on attacker domain) must return 403
        code_rebind, _, _ = _raw_http(
            vr_port,
            "POST",
            "/api/win/close",
            headers={
                "Host": f"evil.example.com:{vr_port}",
                "Origin": f"http://evil.example.com:{vr_port}",
                "Content-Type": "application/json",
                "Content-Length": "2",
            },
            body=b"{}",
        )
        assert code_rebind == 403, f"DNS-rebinding Origin==Host must be rejected with 403, got {code_rebind}"

        # G5: /api/win prefix routing & body validation
        for win_path in ("/api/win", "/api/win/invalid"):
            code_w, _, _ = _raw_http(
                vr_port,
                "POST",
                win_path,
                headers={"Host": f"127.0.0.1:{vr_port}", "Content-Type": "application/json", "Content-Length": "2"},
                body=b"{}",
            )
            assert code_w == 400, f"Expected 400 for {win_path}, got {code_w}"

        code_bad_win_json, _, _ = _raw_http(
            vr_port,
            "POST",
            "/api/win/close",
            headers={"Host": f"127.0.0.1:{vr_port}", "Content-Type": "application/json", "Content-Length": "9"},
            body=b"{bad-json",
        )
        assert code_bad_win_json == 400

        # G5: empty body on JSON route requiring a body returns 400 (not 413)
        code_empty_ask, _, _ = _raw_http(
            vr_port,
            "POST",
            "/api/ask",
            headers={
                "Host": f"127.0.0.1:{vr_port}",
                "Authorization": "Bearer vr-secret-tok",
                "Content-Length": "0",
            },
            body=b"",
        )
        assert code_empty_ask == 400, f"Expected 400 on empty /api/ask, got {code_empty_ask}"
    finally:
        vr_srv.shutdown()
        vr_srv.server_close()
        vr_t.join(timeout=2.0)


def test_r2_tier5_mission_control_and_sana_bridge_post_hardening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mc = _load_script("r2_t5_mc", "awnix-mission-control-server")
    monkeypatch.setenv("HOME", str(tmp_path))

    mc_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), mc.MCHandler)
    mc_port = mc_srv.server_address[1]
    mc_t = threading.Thread(target=mc_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    mc_t.start()

    sana_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), mc._SanaBridgeHandler)
    sana_port = sana_srv.server_address[1]
    sana_t = threading.Thread(target=sana_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    sana_t.start()
    try:
        auth_hdr = f"Authorization: Bearer {mc.SESSION_TOKEN}\r\n".encode("ascii")
        json_hdr = b"Content-Type: application/json\r\n"
        # G4: MCHandler Content-Length & JSON guards (400/413, zero dropped connections)
        for raw_req, expected in (
            (b"POST /api/os-tier HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: abc\r\n\r\n", 400),
            (
                b"POST /api/os-tier HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                + auth_hdr
                + "Content-Length: \u00b2\r\n\r\n".encode("utf-8"),
                400,
            ),
            (b"POST /api/os-tier HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: -1\r\n\r\n", 400),
            (b"POST /api/os-tier HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: 99999999\r\n\r\n", 413),
            (b"POST /api/os-tier HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + json_hdr + b"Content-Length: 9\r\n\r\n{bad-json", 400),
            (b"POST /api/os-tier HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + json_hdr + b"Content-Length: 5\r\n\r\n[1,2]", 400),
            (b"POST /api/win HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + json_hdr + b"Content-Length: 2\r\n\r\n{}", 400),
            (b"POST /api/win/invalid HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + json_hdr + b"Content-Length: 2\r\n\r\n{}", 400),
            (b"POST /api/win/close HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + json_hdr + b"Content-Length: 9\r\n\r\n{bad-json", 400),
        ):
            code, _ = _raw_wire_http(mc_port, raw_req)
            assert code == expected, f"MCHandler expected {expected} for {raw_req!r}, got {code}"

        # G4: _SanaBridgeHandler Origin/Sec-Fetch-Site/CL/JSON guards
        _assert_win_csrf_guard(
            sana_port,
            "/api/studio/sana/generate",
            extra_headers=auth_hdr + json_hdr,
            valid_codes=(200, 400, 503),
        )
        for raw_req, expected in (
            (b"POST /api/studio/sana/generate HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: abc\r\n\r\n", 400),
            (b"POST /api/studio/sana/generate HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: -1\r\n\r\n", 400),
            (b"POST /api/studio/sana/generate HTTP/1.1\r\nHost: 127.0.0.1\r\n" + auth_hdr + b"Content-Length: 99999999\r\n\r\n", 413),
            (
                b"POST /api/studio/sana/generate HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                + auth_hdr
                + json_hdr
                + b"Content-Length: 9\r\n\r\n{bad-json",
                400,
            ),
        ):
            code, _ = _raw_wire_http(sana_port, raw_req)
            assert code == expected, f"_SanaBridgeHandler expected {expected} for {raw_req!r}, got {code}"

        # OSError resilience
        h_mc = _make_dummy_handler(mc.MCHandler, exc=OSError("closed"))
        mc._mc_send_bytes_safe(h_mc, 200, b"{}")
    finally:
        mc_srv.shutdown()
        mc_srv.server_close()
        mc_t.join(timeout=2.0)
        sana_srv.shutdown()
        sana_srv.server_close()
        sana_t.join(timeout=2.0)


def test_r2_tier5_api_win_prefix_and_json_validation_across_servers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G6: normalize /api/win prefix routing, JSON validation, and OSError guards across
    awnix-uprize-desktop, awnix-shell-mode, and awnix-host."""
    # 1. awnix-uprize-desktop
    up = _load_script("r2_t5_up", "awnix-uprize-desktop")
    up_srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    up_srv.start()
    try:
        for path, body in (("/api/win", b"{}"), ("/api/win/invalid", b"{}"), ("/api/win/close", b"{not-json")):
            code, _, _ = _raw_http(
                up_srv.port,
                "POST",
                path,
                headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
                body=body,
            )
            assert code == 400, f"awnix-uprize-desktop {path} {body!r} -> {code}, expected 400"
    finally:
        up_srv.stop()

    # 2. awnix-host (+ OSError guard)
    hs = _load_script("r2_t5_hs", "awnix-host")
    sdir = tmp_path / "host-t5"
    sdir.mkdir()
    (sdir / "index.html").write_text("<html><body>ok</body></html>", encoding="utf-8")
    hs_srv = hs.AwnixHostServer(ext_id="r2-t5", static_dir=sdir, port=0, home=tmp_path, allow_all_caps=True)
    hs_srv.start()
    try:
        hs_h = _make_dummy_handler(hs_srv._httpd.RequestHandlerClass, exc=OSError("reset"))
        hs_h._send_json(200, {"ok": True})
        for path, body in (
            ("/api/win", b"{}"),
            ("/api/win/invalid", b"{}"),
            ("/api/win/close", b"{bad-json"),
            ("/ext/r2-t5/api/win", b"{}"),
            ("/ext/r2-t5/api/win/invalid", b"{}"),
        ):
            code, _, _ = _raw_http(
                hs_srv.bound_port,
                "POST",
                path,
                headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
                body=body,
            )
            assert code == 400, f"awnix-host {path} {body!r} -> {code}, expected 400"
    finally:
        hs_srv.stop()

    # 3. awnix-shell-mode
    sm = _load_script("r2_t5_sm", "awnix-shell-mode")
    captured: Dict[str, Any] = {"ready": threading.Event()}
    orig_ths = http.server.ThreadingHTTPServer

    class _CapSrv(orig_ths):
        def __init__(self, _addr, handler_cls):
            super().__init__(("127.0.0.1", 0), handler_cls)
            captured["srv"] = self
            captured["ready"].set()

    monkeypatch.setattr(http.server, "ThreadingHTTPServer", _CapSrv)
    sm._start_window_bridge()
    assert captured["ready"].wait(timeout=3.0)
    sm_srv = captured["srv"]
    try:
        sm_port = sm_srv.server_address[1]
        for path, body in (("/api/win", b"{}"), ("/api/win/invalid", b"{}"), ("/api/win/close", b"{bad-json")):
            code, _, _ = _raw_http(
                sm_port,
                "POST",
                path,
                headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
                body=body,
            )
            assert code == 400, f"awnix-shell-mode {path} {body!r} -> {code}, expected 400"
    finally:
        sm_srv.shutdown()
        sm_srv.server_close()


def test_r2_tier5_g12_g13_g14_param_validation_hardening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """G12 + G13 + G14 (+ sister awnix-aithersearch): non-int/bool/out-of-range/unhashable
    JSON & query parameters return clean HTTP 400 JSON instead of dropping sockets or 500."""
    # G12: awnix-mission-control-server
    mc = _load_script("r2_t5_g12_mc", "awnix-mission-control-server")
    monkeypatch.setenv("HOME", str(tmp_path))
    mc_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), mc.MCHandler)
    mc_port = mc_srv.server_address[1]
    mc_t = threading.Thread(target=mc_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    mc_t.start()
    try:
        for path, payload in (
            ("/api/aac/launch", {"port": "abc"}),
            ("/api/aac/launch", {"port": True}),
            ("/api/aac/launch", {"port": 99999}),
            ("/api/action", {"action": "focus", "addr": "0x1", "ws": "abc"}),
            ("/api/action", {"action": "focus", "addr": "0x1", "ws": True}),
            ("/api/room/config", {"active_spirits": [{"x": 1}]}),
            ("/api/room/config", {"active_spirits": "not-a-list"}),
            ("/api/calendar/timers", {"action": "create", "duration_sec": "abc"}),
        ):
            raw = json.dumps(payload).encode("utf-8")
            code, _, resp_b = _raw_http(
                mc_port,
                "POST",
                path,
                headers={
                    "Authorization": f"Bearer {mc.SESSION_TOKEN}",
                    "Content-Type": "application/json",
                    "Content-Length": str(len(raw)),
                },
                body=raw,
            )
            assert code == 400, f"G12 MC {path} {payload!r} -> {code}, expected 400"
            assert json.loads(resp_b).get("ok") is False
    finally:
        mc_srv.shutdown()
        mc_srv.server_close()
        mc_t.join(timeout=2.0)

    # G13: awnix-hearth-desktop
    hd = _load_script("r2_t5_g13_hd", "awnix-hearth-desktop")
    monkeypatch.setattr(hd, "NEXUS_BASE_URL", "http://127.0.0.1:1")
    h_srv = hd.HearthLocalWebServer(
        web_dir=None,
        port=0,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
        home=tmp_path,
        on_action=lambda _argv: True,
    )
    h_srv.start()
    try:
        for bad_lim in ("abc", True, 0, -5, 1.5):
            raw = json.dumps({"query": "x", "limit": bad_lim}).encode("utf-8")
            code, _, resp_b = _raw_http(
                h_srv.port,
                "POST",
                "/api/brain/search",
                headers={"Content-Type": "application/json", "Content-Length": str(len(raw))},
                body=raw,
            )
            assert code == 400, f"G13 Hearth limit={bad_lim!r} -> {code}, expected 400"
            assert json.loads(resp_b).get("ok") is False
        ok_raw = json.dumps({"query": "x", "limit": 5}).encode("utf-8")
        c_ok, _, _ = _raw_http(
            h_srv.port,
            "POST",
            "/api/brain/search",
            headers={"Content-Type": "application/json", "Content-Length": str(len(ok_raw))},
            body=ok_raw,
        )
        assert c_ok == 200
    finally:
        h_srv.stop()

    # G14: awnix-uprize-desktop
    up = _load_script("r2_t5_g14_up", "awnix-uprize-desktop")
    monkeypatch.setattr(up, "NEXUS_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(up, "AITHERSEARCH_URL", "http://127.0.0.1:1")
    up_srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    up_srv.start()
    try:
        for path, payload in (
            ("/api/workos/portal/link", {"ttl_seconds": "abc"}),
            ("/api/workos/portal/link", {"ttl_seconds": True}),
            ("/api/workos/portal/link", {"ttl_seconds": 0}),
            ("/api/workos/audit/ship", {"limit": "abc"}),
            ("/api/workos/audit/ship", {"limit": True}),
            ("/api/workos/audit/ship", {"limit": -2}),
            ("/api/search/web", {"query": "hi", "limit": "abc"}),
            ("/api/search/web", {"query": "hi", "limit": True}),
            ("/api/search/web", {"query": "hi", "limit": 0}),
        ):
            raw = json.dumps(payload).encode("utf-8")
            code, _, resp_b = _raw_http(
                up_srv.port,
                "POST",
                path,
                headers={"Content-Type": "application/json", "Content-Length": str(len(raw))},
                body=raw,
            )
            assert code == 400, f"G14 Uprize {path} {payload!r} -> {code}, expected 400 ({resp_b!r})"
            assert json.loads(resp_b).get("ok") is False

        c_tail, _, b_tail = _raw_http(up_srv.port, "GET", "/api/workos/audit/tail?limit=abc")
        assert c_tail == 400 and json.loads(b_tail).get("ok") is False
        deal_res, deal_err = up.sanitize_deal_payload({"name": "Deal", "amount": True})
        assert deal_res is None and deal_err == "invalid_amount"
    finally:
        up_srv.stop()

    # Sister sweep: awnix-aithersearch
    ase = _load_script("r2_t5_ase", "awnix-aithersearch")
    eng = ase.LocalSearchEngine(nexus_url="http://127.0.0.1:1", offline_mode=True)
    a_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ase._make_handler(eng))
    a_port = a_srv.server_address[1]
    a_t = threading.Thread(target=a_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    a_t.start()
    try:
        for path, payload in (
            ("/search", {"query": "hi", "limit": "abc"}),
            ("/search", {"query": "hi", "limit": True}),
            ("/search", {"query": "hi", "limit": 0}),
            ("/fetch", {"url": "https://example.com", "timeout": "nan"}),
            ("/fetch", {"url": "https://example.com", "timeout": -1}),
            ("/research", {"question": "hi", "max_sources": "abc"}),
        ):
            raw = json.dumps(payload).encode("utf-8")
            code, _, _ = _raw_http(
                a_port,
                "POST",
                path,
                headers={"Content-Type": "application/json", "Content-Length": str(len(raw))},
                body=raw,
            )
            assert code == 400, f"awnix-aithersearch {path} {payload!r} -> {code}, expected 400"
    finally:
        a_srv.shutdown()
        a_srv.server_close()
        a_t.join(timeout=2.0)


def test_r2_tier5_g17_decisions_and_hearth_minor_hardening(tmp_path: Path) -> None:
    """G17 (awnix-decisions) + Section 1.4 minor notes (awnix-hearth-desktop):
    - awnix-decisions rejects bad Content-Length, non-UTF8/malformed JSON, and invalid minutes
      ('abc', True, 0, -1, 1.5) with structured HTTP 400 JSON instead of dropping TCP sockets.
    - awnix-hearth-desktop accepts valid IPv6 loopback Host: [::1]:<port> and rejects
      NaN/Inf/bool pos coordinates in PATCH /api/spaces/<id> with HTTP 400."""
    # 1. G17: awnix-decisions
    dec = _load_script("r2_t5_g17_dec", "awnix-decisions")
    dec_handler = dec.make_handler(awdesk_base="http://127.0.0.1:1", mc_base="http://127.0.0.1:1", port=0, home=tmp_path)
    dec_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), dec_handler)
    dec_port = dec_srv.server_address[1]
    dec_t = threading.Thread(target=dec_srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    dec_t.start()
    try:
        for raw_req, expected_codes in (
            (b"POST /api/decisions/d1/snooze HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: abc\r\n\r\n", (400,)),
            (b"POST /api/decisions/d1/snooze HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: -1\r\n\r\n", (400, 413)),
            (b"POST /api/decisions/d1/snooze HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 99999999\r\n\r\n", (400, 413)),
            (b"POST /api/decisions/d1/snooze HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 4\r\n\r\n{bad", (400,)),
            (b"POST /api/decisions/d1/snooze HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n\xff\xfe", (400,)),
            (b"POST /api/decisions/d1/snooze HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 5\r\n\r\n[1,2]", (400,)),
        ):
            code, resp_b = _raw_wire_http(dec_port, raw_req)
            assert code in expected_codes, f"G17 awnix-decisions {raw_req!r} -> {code}, expected {expected_codes}"
            assert json.loads(resp_b).get("ok") is False

        for bad_mins in ("abc", True, False, 0, -5, 1.5, ""):
            raw = json.dumps({"minutes": bad_mins}).encode("utf-8")
            code, _, resp_b = _raw_http(
                dec_port,
                "POST",
                "/api/decisions/d1/snooze",
                headers={"Content-Type": "application/json", "Content-Length": str(len(raw))},
                body=raw,
            )
            assert code == 400, f"G17 awnix-decisions minutes={bad_mins!r} -> {code}, expected 400 ({resp_b!r})"
            assert json.loads(resp_b).get("ok") is False

        ok_raw = json.dumps({"minutes": 20}).encode("utf-8")
        c_ok, _, b_ok = _raw_http(
            dec_port,
            "POST",
            "/api/decisions/d1/snooze",
            headers={"Content-Type": "application/json", "Content-Length": str(len(ok_raw))},
            body=ok_raw,
        )
        assert c_ok == 200 and json.loads(b_ok).get("minutes") == 20
    finally:
        dec_srv.shutdown()
        dec_srv.server_close()
        dec_t.join(timeout=2.0)

    # 2. Section 1.4 minor notes: awnix-hearth-desktop
    hd = _load_script("r2_t5_minor_hd", "awnix-hearth-desktop")
    h_srv = hd.HearthLocalWebServer(
        web_dir=None,
        port=0,
        state_path=tmp_path / "hearth-minor-seed.json",
        spaces_dir=tmp_path / "hearth-minor-spaces",
        home=tmp_path,
        on_action=lambda _argv: True,
    )
    h_srv.start()
    try:
        # IPv6 loopback Host header must be accepted (200), userinfo/evil host rejected (403)
        c_v6, _, b_v6 = _raw_http(
            h_srv.port,
            "POST",
            "/api/plant-starters",
            headers={"Host": f"[::1]:{h_srv.port}", "Content-Type": "application/json", "Content-Length": "2"},
            body=b"{}",
        )
        assert c_v6 == 200, f"Expected 200 for IPv6 loopback Host, got {c_v6}: {b_v6!r}"
        cards = (json.loads(b_v6).get("state") or {}).get("cards") or []
        assert cards, f"Expected starter cards from /api/plant-starters, got {b_v6!r}"
        cid = str(cards[0]["id"])

        c_evil, _, _ = _raw_http(
            h_srv.port,
            "GET",
            "/api/state",
            headers={"Host": "127.0.0.1@evil.com"},
        )
        assert c_evil == 403

        # NaN / Infinity / bool in PATCH /api/spaces/<id> pos must return 400
        for bad_pos in (
            b'{"pos":{"nx":NaN,"ny":0.5}}',
            b'{"pos":{"nx":0.5,"ny":Infinity}}',
            b'{"pos":{"nx":true,"ny":0.5}}',
        ):
            c_nan, _, b_nan = _raw_http(
                h_srv.port,
                "PATCH",
                f"/api/spaces/{cid}",
                headers={"Content-Type": "application/json", "Content-Length": str(len(bad_pos))},
                body=bad_pos,
            )
            assert c_nan == 400, f"Expected 400 for {bad_pos!r}, got {c_nan}: {b_nan!r}"
            assert json.loads(b_nan).get("ok") is False
    finally:
        h_srv.stop()


def test_r2_tier5_g19_workos_strict_validation_and_utf8(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """G19: awnix-uprize-desktop & awnix_workos_bridge reject Infinity/NaN/bool/float ints,
    string booleans, and invalid UTF-8 with structured HTTP 400 / ok=False (never 502 or raising)."""
    monkeypatch.setenv("AWNIX_WORKOS_HOME", str(tmp_path))
    monkeypatch.setenv("AWNIX_WORKOS_SERVER_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AWNIX_SECRETS_URL", "http://127.0.0.1:1")
    bridge = _load_script("r2_t5_g19_bridge", "awnix_workos_bridge.py")
    assert bridge.workos_radar_update_policy({"brute_force_max_attempts": float("inf")}, home=tmp_path, server_url="http://127.0.0.1:1")["ok"] is False
    assert bridge.workos_radar_record_event({"event_type": "login.failed", "risk_score": "NaN"}, home=tmp_path, server_url="http://127.0.0.1:1")["ok"] is False
    assert bridge.workos_authkit_set_mfa_policy("member", "false", home=tmp_path, server_url="http://127.0.0.1:1")["ok"] is False  # type: ignore[arg-type]
    assert bridge.workos_authkit_create_invite("a@b.com", expires_hours=float("inf"), home=tmp_path, server_url="http://127.0.0.1:1")["ok"] is False  # type: ignore[arg-type]
    assert bridge.workos_radar_list_events(limit="abc", home=tmp_path, server_url="http://127.0.0.1:1")["ok"] is False  # type: ignore[arg-type]

    up = _load_script("r2_t5_g19_up", "awnix-uprize-desktop")
    up_srv = up.UprizeLocalWebServer(web_dir=None, port=0)
    up_srv.start()
    try:
        for path, raw_body in (
            ("/api/workos/radar/policy", b'{"brute_force_max_attempts": Infinity}'),
            ("/api/workos/radar/policy", b'{"brute_force_max_attempts": true}'),
            ("/api/workos/radar/policy", b'{"brute_force_max_attempts": 1.5}'),
            ("/api/workos/radar/events", b'{"event_type":"login.failed","risk_score":"NaN"}'),
            ("/api/workos/radar/events", b'{"event_type":"login.failed","risk_score":NaN}'),
            ("/api/workos/radar/events", b'{"event_type":"login.failed","risk_score":Infinity}'),
            ("/api/workos/authkit/mfa-policy", b'{"role":"member","required":"false"}'),
            ("/api/workos/radar/blocklist", b'\xff\xfe{"entry_type":"ip","value":"1.2.3.4"}'),
        ):
            code, _, resp_b = _raw_http(
                up_srv.port,
                "POST",
                path,
                headers={"Content-Type": "application/json", "Content-Length": str(len(raw_body))},
                body=raw_body,
            )
            assert code == 400, f"G19 {path} {raw_body!r} -> {code}, expected 400 ({resp_b!r})"
            assert json.loads(resp_b).get("ok") is False
    finally:
        up_srv.stop()
