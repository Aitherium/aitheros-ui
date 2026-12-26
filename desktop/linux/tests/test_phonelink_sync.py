"""Unit & integration tests for Phone Link / Virtual Phone Twin sync across AitherOS desktop surfaces."""
from __future__ import annotations

import base64
import http.server
import importlib.machinery
import importlib.util
import json
import socket
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))


def _load_script(mod_name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _http_json(url: str, method: str = "GET", payload: Dict[str, Any] | None = None, headers: Dict[str, str] | None = None) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=3.0) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _http_text(url: str) -> Tuple[int, str]:
    with urllib.request.urlopen(url, timeout=3.0) as resp:
        return resp.status, resp.read().decode("utf-8")


def _http_bytes(url: str, headers: Dict[str, str] | None = None) -> Tuple[int, bytes, str, Dict[str, str]]:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=3.0) as resp:
        hdrs = {k.lower(): v for k, v in resp.headers.items()}
        return resp.status, resp.read(), resp.headers.get("Content-Type") or "", hdrs


@pytest.fixture()
def mock_awdesk():
    """Spin up a lightweight loopback HTTP server implementing the :47931 /phone/* contract."""
    recorded: List[Tuple[str, str, Dict[str, Any]]] = []
    svg_b64 = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32"></svg>').decode("ascii")
    qr_data_url = f"data:image/svg+xml;base64,{svg_b64}"

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def _send(self, code: int, obj: Dict[str, Any]):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            recorded.append(("GET", self.path, {}))
            if self.path == "/phone/snapshot?raw=1":
                jpg = b"\xff\xd8\xff\xd9"
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.end_headers()
                self.wfile.write(jpg)
                return
            if self.path == "/phone/snapshot":
                self._send(200, {"ok": True, "available": True, "streamPath": "/phone/stream", "width": 1080, "height": 2400})
                return
            if self.path == "/phone/status":
                self._send(
                    200,
                    {
                        "ok": True,
                        "status": "connected",
                        "headline": "Pixel 9 Pro linked",
                        "model": "Pixel 9 Pro",
                        "deviceId": "dev-pixel9",
                        "transport": "lan-ws",
                        "lanAddrs": ["192.168.1.55"],
                        "meshAddr": "100.64.0.3",
                        "port": 47938,
                        "meshListening": True,
                        "mirrorState": "virtual",
                        "capabilities": ["mirror", "virtual-display", "apps", "notifications", "clipboard"],
                        "pinnedPhones": ["dev-pixel9"],
                        "notificationsCount": 2,
                        "appsCount": 2,
                    },
                )
                return
            if self.path == "/phone/qr":
                self._send(
                    200,
                    {
                        "ok": True,
                        "code": "ABCD-9876",
                        "expiresAt": 1999999999000,
                        "uri": "aither://phone-pair?code=ABCD-9876&host=192.168.1.55&port=47938",
                        "qrDataUrl": qr_data_url,
                        "lanAddrs": ["192.168.1.55"],
                        "meshAddr": "100.64.0.3",
                        "port": 47938,
                        "deskId": "desk-awnix0",
                        "deskName": "awnix0",
                    },
                )
                return
            if self.path == "/phone/apps":
                self._send(
                    200,
                    {
                        "ok": True,
                        "apps": [
                            {"pkg": "com.whatsapp", "label": "WhatsApp", "category": "Messaging", "iconB64": ""},
                            {"pkg": "org.mozilla.firefox", "label": "Firefox", "category": "Browser", "iconB64": ""},
                        ],
                    },
                )
                return
            if self.path == "/phone/notifications":
                self._send(
                    200,
                    {
                        "ok": True,
                        "notifications": [
                            {"id": "n1", "pkg": "com.whatsapp", "appLabel": "WhatsApp", "title": "Alex", "text": "On my way!"},
                            {"id": "n2", "pkg": "com.google.android.gm", "appLabel": "Gmail", "title": "Build Green", "text": "CI passed"},
                        ],
                    },
                )
                return
            self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(ln) if ln > 0 else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
            recorded.append(("POST", self.path, body))
            if self.path == "/phone/open":
                self._send(200, {"ok": True, "opened": True})
                return
            if self.path == "/phone/qr":
                self._send(
                    200,
                    {
                        "ok": True,
                        "code": "NEWQ-1122",
                        "expiresAt": 1999999999000,
                        "uri": "aither://phone-pair?code=NEWQ-1122",
                        "qrDataUrl": qr_data_url,
                        "lanAddrs": ["192.168.1.55"],
                        "meshAddr": "100.64.0.3",
                        "port": 47938,
                        "deskId": "desk-awnix0",
                        "deskName": "awnix0",
                    },
                )
                return
            if self.path == "/phone/app/open":
                self._send(200, {"ok": True, "pkg": body.get("pkg"), "openPanel": body.get("openPanel")})
                return
            if self.path == "/phone/action":
                self._send(200, {"ok": True, "action": body.get("action"), "echo": body})
                return
            if self.path == "/phone/pin-desktop":
                self._send(200, {"ok": True, "pkg": body.get("pkg"), "pinned": True})
                return
            self._send(404, {"ok": False, "error": "not found"})

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}", recorded
    finally:
        srv.shutdown()
        srv.server_close()


def test_phonelink_client_offline_fail_soft():
    pl = _load_script("awnix_phonelink_client_test", LINUX_DIR / "awnix_phonelink_client.py")
    dead_url = f"http://127.0.0.1:{_free_port()}"

    st = pl.get_status(base_url=dead_url, timeout=0.4)
    assert st["ok"] is False
    assert st["status"] == "offline"
    assert st["port"] == 47938
    assert st["notificationsCount"] == 0

    qr = pl.get_qr(base_url=dead_url, timeout=0.4)
    assert qr["ok"] is False
    assert qr["qrDataUrl"] == ""

    apps = pl.get_apps(base_url=dead_url, timeout=0.4)
    assert apps["ok"] is False
    assert apps["apps"] == []

    notifs = pl.get_notifications(base_url=dead_url, timeout=0.4)
    assert notifs["ok"] is False
    assert notifs["notifications"] == []

    op = pl.open_phone_twin(base_url=dead_url, timeout=0.4)
    assert op["ok"] is False
    assert op["status"] == "offline"

    act = pl.send_action("mirror-start", base_url=dead_url, timeout=0.4)
    assert act["ok"] is False


def test_phonelink_client_live_contract(mock_awdesk):
    base_url, recorded = mock_awdesk
    pl = _load_script("awnix_phonelink_client_test", LINUX_DIR / "awnix_phonelink_client.py")

    st = pl.get_status(base_url=base_url)
    assert st["ok"] is True
    assert st["status"] == "connected"
    assert st["model"] == "Pixel 9 Pro"
    assert st["lanAddrs"] == ["192.168.1.55"]
    assert st["notificationsCount"] == 2
    assert st["appsCount"] == 2

    qr = pl.get_qr(base_url=base_url)
    assert qr["ok"] is True
    assert qr["code"] == "ABCD-9876"
    assert qr["qrDataUrl"].startswith("data:image/svg+xml;base64,")

    qr2 = pl.get_qr(refresh=True, base_url=base_url)
    assert qr2["ok"] is True
    assert qr2["code"] == "NEWQ-1122"

    apps = pl.get_apps(base_url=base_url)
    assert apps["ok"] is True
    assert [a["pkg"] for a in apps["apps"]] == ["com.whatsapp", "org.mozilla.firefox"]

    launch = pl.open_app("com.whatsapp", open_panel=True, base_url=base_url)
    assert launch["ok"] is True
    assert launch["pkg"] == "com.whatsapp"
    assert launch["openPanel"] is True

    notifs = pl.get_notifications(base_url=base_url)
    assert notifs["ok"] is True
    assert len(notifs["notifications"]) == 2

    act = pl.send_action("notif-reply", {"id": "n1", "text": "See you soon"}, base_url=base_url)
    assert act["ok"] is True
    assert act["action"] == "notif-reply"
    assert act["echo"]["text"] == "See you soon"

    pill = pl.format_phone_pill(st)
    assert pill["label"] == "📱 Phone · 2"
    assert pill["state"] == "connected"
    assert "Pixel 9 Pro" in pill["tooltip"]
    assert "Notifications: 2" in pill["tooltip"]

    assert ("POST", "/phone/app/open", {"pkg": "com.whatsapp", "openPanel": True}) in recorded


def test_pin_phone_app_desktop_entry_and_sanitization(tmp_path: Path, mock_awdesk):
    base_url, _ = mock_awdesk
    pl = _load_script("awnix_phonelink_client_test", LINUX_DIR / "awnix_phonelink_client.py")

    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfakepng").decode("ascii")
    res = pl.pin_phone_app_desktop_entry(
        "com.whatsapp",
        "WhatsApp Messenger",
        icon_b64=f"data:image/png;base64,{png_b64}",
        home=tmp_path,
    )
    assert res["ok"] is True
    desktop_file = Path(res["desktopFile"])
    assert desktop_file.is_file()
    assert desktop_file.name == "aither-phone-com-whatsapp.desktop"
    content = desktop_file.read_text(encoding="utf-8")
    assert f"Exec={tmp_path}/.local/bin/awdesk phone launch com.whatsapp" in content
    assert "Name=WhatsApp Messenger" in content
    assert "X-Aither-Phone-Package=com.whatsapp" in content
    icon_file = Path(res["iconFile"])
    assert icon_file.is_file()
    assert f"Icon={icon_file}" in content

    # Rejects shell-injection characters in package names
    bad = pl.pin_phone_app_desktop_entry("com.bad;rm -rf /", "Bad", home=tmp_path)
    assert bad["ok"] is False

    # pin_desktop creates local .desktop even when awdesk is offline
    dead_url = f"http://127.0.0.1:{_free_port()}"
    off_res = pl.pin_desktop("org.mozilla.firefox", "Firefox", base_url=dead_url, timeout=0.3, home=tmp_path)
    assert off_res["ok"] is True
    assert (tmp_path / ".local/share/applications/aither-phone-org-mozilla-firefox.desktop").is_file()

    # pin_desktop syncs with live awdesk AND writes local .desktop
    live_res = pl.pin_desktop("com.spotify.music", "Spotify", base_url=base_url, home=tmp_path)
    assert live_res["ok"] is True
    assert (tmp_path / ".local/share/applications/aither-phone-com-spotify-music.desktop").is_file()


def test_console_ui_phone_routes_live_and_offline(mock_awdesk, monkeypatch, tmp_path: Path):
    base_url, _ = mock_awdesk
    canonical_html = "<!doctype html><html><head><title>Canonical Phone Twin</title></head><body>CANONICAL_PHONE_TWIN_UI</body></html>"
    canonical_file = tmp_path / "phone_twin.html"
    canonical_file.write_text(canonical_html, encoding="utf-8")
    monkeypatch.setenv("AWDESK_PHONE_BASE_URL", base_url)
    monkeypatch.setenv("AWDK_PHONE_TWIN_HTML", str(canonical_file))
    cu = _load_script("awnix_console_ui_test", LINUX_DIR / "awnix-console-ui")
    pl = cu._phonelink()

    # Keep local desktop pinning inside tmp_path during test
    orig_pin = pl.pin_desktop
    monkeypatch.setattr(pl, "pin_desktop", lambda pkg, label="", icon_b64=None, **kw: orig_pin(pkg, label, icon_b64, home=tmp_path, **kw))

    srv = cu.ThreadingHTTPServer(("127.0.0.1", 0), cu._Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        code, html = _http_text(f"{base}/")
        assert code == 200
        assert 'data-tab="phone"' in html
        assert 'id="phone-twin-frame"' in html
        assert "/phone-twin?apiBase=/api/phone&amp;wsBase=ws://127.0.0.1:8362/desk/phone" in html

        code, shared_bytes, ctype, hdrs = _http_bytes(f"{base}/phone-twin")
        assert code == 200
        assert "text/html" in ctype
        assert shared_bytes.decode("utf-8") == canonical_html
        assert hdrs.get("x-frame-options", "").upper() != "DENY"

        cu_auth = {"Authorization": f"Bearer {cu.SESSION_TOKEN}"}
        code, st = _http_json(f"{base}/api/phone/status", headers=cu_auth)
        assert code == 200 and st["ok"] is True and st["model"] == "Pixel 9 Pro"

        code, qr = _http_json(f"{base}/api/phone/qr", headers=cu_auth)
        assert code == 200 and qr["ok"] is True and qr["qrDataUrl"].startswith("data:image/svg+xml;base64,")

        code, qr_new = _http_json(f"{base}/api/phone/qr", method="POST", payload={}, headers=cu_auth)
        assert code == 200 and qr_new["code"] == "NEWQ-1122"

        code, op = _http_json(f"{base}/api/phone/open", method="POST", payload={}, headers=cu_auth)
        assert code == 200 and op["ok"] is True

        code, apps = _http_json(f"{base}/api/phone/apps", headers=cu_auth)
        assert code == 200 and len(apps["apps"]) == 2

        code, ao = _http_json(f"{base}/api/phone/app/open", method="POST", payload={"pkg": "com.whatsapp", "openPanel": True}, headers=cu_auth)
        assert code == 200 and ao["ok"] is True and ao["pkg"] == "com.whatsapp"

        code, notifs = _http_json(f"{base}/api/phone/notifications", headers=cu_auth)
        assert code == 200 and len(notifs["notifications"]) == 2

        code, act = _http_json(f"{base}/api/phone/action", method="POST", payload={"action": "notif-dismiss", "id": "n1"}, headers=cu_auth)
        assert code == 200 and act["ok"] is True and act["action"] == "notif-dismiss"

        code, pin = _http_json(f"{base}/api/phone/pin-desktop", method="POST", payload={"pkg": "com.whatsapp", "label": "WhatsApp"}, headers=cu_auth)
        assert code == 200 and pin["ok"] is True
        assert (tmp_path / ".local/share/applications/aither-phone-com-whatsapp.desktop").is_file()

        code, snap = _http_json(f"{base}/api/phone/snapshot", headers=cu_auth)
        assert code == 200 and snap["available"] is True and snap["streamPath"] == "/phone/stream"

        code, snap_raw, snap_ct, _ = _http_bytes(f"{base}/api/phone/snapshot?raw=1", headers=cu_auth)
        assert code == 200 and "image/jpeg" in snap_ct and snap_raw == b"\xff\xd8\xff\xd9"

        # Fail-soft when awdesk is offline -> still HTTP 200 clean JSON
        monkeypatch.setenv("AWDESK_PHONE_BASE_URL", f"http://127.0.0.1:{_free_port()}")
        code, off = _http_json(f"{base}/api/phone/status", headers=cu_auth)
        assert code == 200 and off["ok"] is False and off["status"] == "offline"
    finally:
        srv.shutdown()
        srv.server_close()


def test_remote_desktop_anywhere_phone_routes_and_view(mock_awdesk, monkeypatch, tmp_path: Path):
    base_url, _ = mock_awdesk
    canonical_html = "<!doctype html><html><head><title>Canonical Phone Twin</title></head><body>CANONICAL_PHONE_TWIN_UI</body></html>"
    canonical_file = tmp_path / "phone_twin.html"
    canonical_file.write_text(canonical_html, encoding="utf-8")
    monkeypatch.setenv("AWDESK_PHONE_BASE_URL", base_url)
    monkeypatch.setenv("AWDK_PHONE_TWIN_HTML", str(canonical_file))
    rm = _load_script("awnix_remote_test", LINUX_DIR / "awnix-remote")
    pl = rm._phonelink()

    orig_pin = pl.pin_desktop
    monkeypatch.setattr(pl, "pin_desktop", lambda pkg, label="", icon_b64=None, **kw: orig_pin(pkg, label, icon_b64, home=tmp_path, **kw))

    srv = rm.ThreadingHTTPServer(("127.0.0.1", 0), rm.RemoteHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        code, html = _http_text(f"{base}/phone")
        assert code == 200
        assert "Virtual Phone Twin" in html
        assert "Toggle Desktop View" in html
        assert 'id="mode-desktop-btn"' in html
        assert 'id="mode-split-btn"' in html
        assert 'id="phone-twin-frame"' in html
        assert "/phone-twin?apiBase=/api/phone&amp;wsBase=ws://127.0.0.1:8362/desk/phone" in html

        code, shared_bytes, ctype, hdrs = _http_bytes(f"{base}/phone-twin")
        assert code == 200
        assert "text/html" in ctype
        assert shared_bytes.decode("utf-8") == canonical_html
        assert hdrs.get("x-frame-options", "").upper() != "DENY"

        code, st = _http_json(f"{base}/api/phone/status")
        assert code == 200 and st["ok"] is True and st["model"] == "Pixel 9 Pro"

        code, qr = _http_json(f"{base}/api/phone/qr")
        assert code == 200 and qr["ok"] is True and qr["qrDataUrl"].startswith("data:image/svg+xml;base64,")

        code, apps = _http_json(f"{base}/api/phone/apps")
        assert code == 200 and len(apps["apps"]) == 2

        code, ao = _http_json(f"{base}/api/phone/app/open", method="POST", payload={"pkg": "org.mozilla.firefox", "openPanel": True})
        assert code == 200 and ao["ok"] is True

        code, nav = _http_json(f"{base}/api/phone/action", method="POST", payload={"action": "input", "type": "nav", "key": "home"})
        assert code == 200 and nav["ok"] is True and nav["echo"]["key"] == "home"

        code, pin = _http_json(f"{base}/api/phone/pin-desktop", method="POST", payload={"pkg": "org.mozilla.firefox", "label": "Firefox"})
        assert code == 200 and pin["ok"] is True

        code, snap = _http_json(f"{base}/api/phone/snapshot")
        assert code == 200 and snap["available"] is True

        code, snap_raw, snap_ct, _ = _http_bytes(f"{base}/api/phone/snapshot?raw=1")
        assert code == 200 and "image/jpeg" in snap_ct and snap_raw == b"\xff\xd8\xff\xd9"

        # Offline fail-soft
        monkeypatch.setenv("AWDESK_PHONE_BASE_URL", f"http://127.0.0.1:{_free_port()}")
        code, off = _http_json(f"{base}/api/phone/status")
        assert code == 200 and off["ok"] is False and off["status"] == "offline"
    finally:
        srv.shutdown()
        srv.server_close()


def test_mission_control_phone_twin_routes_and_shared_ui_parity(mock_awdesk, monkeypatch, tmp_path: Path):
    """Verify :9446 /phone-twin, /api/phone/*, launch buttons, and byte-identical shared UI across :9446/:9444/:9449."""
    base_url, _ = mock_awdesk
    canonical_html = "<!doctype html><html><head><title>Canonical Phone Twin</title></head><body>SHARED_CANONICAL_UI_OK</body></html>"
    canonical_file = tmp_path / "phone_twin.html"
    canonical_file.write_text(canonical_html, encoding="utf-8")
    monkeypatch.setenv("AWDESK_PHONE_BASE_URL", base_url)
    monkeypatch.setenv("AWDK_PHONE_TWIN_HTML", str(canonical_file))

    mc = _load_script("awnix_mc_phone_test", LINUX_DIR / "awnix-mission-control-server")
    cu = _load_script("awnix_cu_parity_test", LINUX_DIR / "awnix-console-ui")
    rm = _load_script("awnix_rm_parity_test", LINUX_DIR / "awnix-remote")

    pl = mc._phonelink()
    orig_pin = pl.pin_desktop
    monkeypatch.setattr(pl, "pin_desktop", lambda pkg, label="", icon_b64=None, **kw: orig_pin(pkg, label, icon_b64, home=tmp_path, **kw))

    srv_mc = http.server.ThreadingHTTPServer(("127.0.0.1", 0), mc.MCHandler)
    srv_cu = cu.ThreadingHTTPServer(("127.0.0.1", 0), cu._Handler)
    srv_rm = rm.ThreadingHTTPServer(("127.0.0.1", 0), rm.RemoteHandler)
    for s in (srv_mc, srv_cu, srv_rm):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        base_mc = f"http://127.0.0.1:{srv_mc.server_address[1]}"
        base_cu = f"http://127.0.0.1:{srv_cu.server_address[1]}"
        base_rm = f"http://127.0.0.1:{srv_rm.server_address[1]}"

        # Launch buttons in Mission Control main page & threads (right beside Copilot ↗)
        code, home_html = _http_text(f"{base_mc}/")
        assert code == 200 and 'href="/phone-twin"' in home_html
        code, threads_html = _http_text(f"{base_mc}/threads")
        assert code == 200 and 'id="lnkCopilot"' in threads_html and 'id="lnkPhoneTwin"' in threads_html

        # Exact byte-for-byte parity on /phone-twin across :9446, :9444, and :9449
        c1, b1, ct1, h1 = _http_bytes(f"{base_mc}/phone-twin")
        c2, b2, ct2, h2 = _http_bytes(f"{base_cu}/phone-twin")
        c3, b3, ct3, h3 = _http_bytes(f"{base_rm}/phone-twin")
        assert (c1, c2, c3) == (200, 200, 200)
        assert "text/html" in ct1 and "text/html" in ct2 and "text/html" in ct3
        assert b1 == b2 == b3 == canonical_html.encode("utf-8")
        assert h1.get("x-frame-options", "").upper() != "DENY"
        assert h2.get("x-frame-options", "").upper() != "DENY"
        assert h3.get("x-frame-options", "").upper() != "DENY"

        # Full :9446 /api/phone/* contract
        mc_auth = {"Authorization": f"Bearer {mc.SESSION_TOKEN}"}
        code, st = _http_json(f"{base_mc}/api/phone/status", headers=mc_auth)
        assert code == 200 and st["ok"] is True and st["model"] == "Pixel 9 Pro"

        code, qr = _http_json(f"{base_mc}/api/phone/qr", headers=mc_auth)
        assert code == 200 and qr["ok"] is True and qr["qrDataUrl"].startswith("data:image/svg+xml;base64,")

        code, qr2 = _http_json(f"{base_mc}/api/phone/qr", method="POST", payload={}, headers=mc_auth)
        assert code == 200 and qr2["code"] == "NEWQ-1122"

        code, op = _http_json(f"{base_mc}/api/phone/open", method="POST", payload={}, headers=mc_auth)
        assert code == 200 and op["ok"] is True

        code, apps = _http_json(f"{base_mc}/api/phone/apps", headers=mc_auth)
        assert code == 200 and len(apps["apps"]) == 2

        code, ao = _http_json(f"{base_mc}/api/phone/app/open", method="POST", payload={"pkg": "com.whatsapp", "openPanel": True}, headers=mc_auth)
        assert code == 200 and ao["ok"] is True and ao["pkg"] == "com.whatsapp"

        code, notifs = _http_json(f"{base_mc}/api/phone/notifications", headers=mc_auth)
        assert code == 200 and len(notifs["notifications"]) == 2

        code, act = _http_json(f"{base_mc}/api/phone/action", method="POST", payload={"action": "mirror-start"}, headers=mc_auth)
        assert code == 200 and act["ok"] is True and act["action"] == "mirror-start"

        code, pin = _http_json(f"{base_mc}/api/phone/pin-desktop", method="POST", payload={"pkg": "com.whatsapp", "label": "WhatsApp"}, headers=mc_auth)
        assert code == 200 and pin["ok"] is True
        assert (tmp_path / ".local/share/applications/aither-phone-com-whatsapp.desktop").is_file()

        code, snap = _http_json(f"{base_mc}/api/phone/snapshot", headers=mc_auth)
        assert code == 200 and snap["available"] is True

        code, snap_raw, snap_ct, _ = _http_bytes(f"{base_mc}/api/phone/snapshot?raw=1", headers=mc_auth)
        assert code == 200 and "image/jpeg" in snap_ct and snap_raw == b"\xff\xd8\xff\xd9"

        # Fail-soft offline check
        monkeypatch.setenv("AWDESK_PHONE_BASE_URL", f"http://127.0.0.1:{_free_port()}")
        code, off = _http_json(f"{base_mc}/api/phone/status", headers=mc_auth)
        assert code == 200 and off["ok"] is False and off["status"] == "offline"
    finally:
        for s in (srv_mc, srv_cu, srv_rm):
            s.shutdown()
            s.server_close()


def test_shell_mode_init_gtk_display_wait_guard_and_phone_pill(monkeypatch, tmp_path: Path):
    sm = _load_script("awnix_shell_mode_pl_test", LINUX_DIR / "awnix-shell-mode")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)

    # 1. Waits cleanly while Gdk.Display.get_default() is None at boot, discovers wayland-1, returns display
    fake_display = object()
    state = {"calls": 0, "now": 0.0, "sleeps": []}

    class FakeDisplayCls:
        @staticmethod
        def get_default():
            state["calls"] += 1
            if state["calls"] >= 4:
                return fake_display
            return None

        @staticmethod
        def open(_name):
            return None

    class FakeGdk:
        Display = FakeDisplayCls

    class FakeGtk:
        @staticmethod
        def init_check():
            return state["calls"] >= 4

    def fake_sleep(dt: float):
        state["sleeps"].append(dt)
        state["now"] += dt
        if len(state["sleeps"]) == 1:
            (tmp_path / "wayland-1").write_text("", encoding="utf-8")

    disp = sm._wait_for_gdk_display(
        FakeGdk,
        FakeGtk,
        timeout_s=5.0,
        poll_s=0.25,
        sleep_fn=fake_sleep,
        monotonic_fn=lambda: state["now"],
        runtime_dir=tmp_path,
    )
    assert disp is fake_display
    assert len(state["sleeps"]) >= 1
    assert sm.os.environ.get("WAYLAND_DISPLAY") == "wayland-1"

    # 2. Times out cleanly with RuntimeError (never TypeError: Argument 0 does not allow None)
    clock = {"now": 0.0}

    class AlwaysNoneDisplay:
        @staticmethod
        def get_default():
            return None

        @staticmethod
        def open(_name):
            return None

    class DeadGdk:
        Display = AlwaysNoneDisplay

    with pytest.raises(RuntimeError, match="GDK display unavailable"):
        sm._wait_for_gdk_display(
            DeadGdk,
            None,
            timeout_s=0.5,
            poll_s=0.25,
            sleep_fn=lambda dt: clock.__setitem__("now", clock["now"] + dt),
            monotonic_fn=lambda: clock["now"],
            runtime_dir=tmp_path,
        )

    # 3. Phone Twin pill formatting in awcopilot right-rail
    pill_conn = sm.phone_twin_pill_payload(
        {
            "ok": True,
            "status": "connected",
            "model": "Pixel 9 Pro",
            "lanAddrs": ["192.168.1.55"],
            "port": 47938,
            "notificationsCount": 3,
            "appsCount": 18,
        }
    )
    assert pill_conn["label"] == "📱 Phone · 3"
    assert pill_conn["connected"] is True
    assert "Pixel 9 Pro" in pill_conn["tooltip"]
    assert "Notifications: 3" in pill_conn["tooltip"]

    pill_off = sm.phone_twin_pill_payload({"ok": False, "status": "offline"})
    assert pill_off["label"] == "📱 Phone"
    assert pill_off["connected"] is False

    # 4. Source invariants in awnix-shell-mode
    src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "_wait_for_gdk_display(Gdk, Gtk, timeout_s=remaining)" in src
    assert "phone_btn = Gtk.Button(label=\"📱 Phone\")" in src
    assert "phone_pop = Gtk.Popover()" in src
