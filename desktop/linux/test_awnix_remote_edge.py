#!/usr/bin/env python3
"""Unit & integration tests for awnix-remote HMAC edge auth, CORS, input & PTY WebSocket."""
from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import json
import os
import socket
import struct
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent / "awnix-remote"


def _load_awnix_remote():
    loader = importlib.machinery.SourceFileLoader("awnix_remote_mod", str(_SCRIPT))
    spec = importlib.util.spec_from_loader("awnix_remote_mod", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _ws_client_frame(opcode: int, payload: bytes) -> bytes:
    mask = b"\x12\x34\x56\x78"
    header = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", n))
    header.extend(mask)
    masked = bytes(payload[i] ^ mask[i & 3] for i in range(n))
    return bytes(header) + masked


class AwnixRemoteEdgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.mod = _load_awnix_remote()
        cls.secret = "test-awbeam-edge-signing-key-32bytes-0123456"
        os.environ["AWBEAM_EDGE_SIGNING_KEY"] = cls.secret
        os.environ["AWBEAM_ALLOWED_HOSTS"] = "garg-desktop,beam-garg-desktop.a30.link"
        cls.mod._EDGE_CFG_CACHE["mtime"] = -999.0
        cls.mod._EDGE_CFG_CACHE["hosts"] = set()
        cls.srv = cls.mod.ThreadingHTTPServer(("127.0.0.1", 0), cls.mod.RemoteHandler)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()
        cls.srv.server_close()

    def _mint(self, *, role: str = "owner", host: str = "beam-garg-desktop.a30.link", exp_offset: int = 900) -> str:
        return self.mod.mint_edge_ticket(
            {
                "host": host,
                "device_id": "dev_garg_desktop",
                "sub": "usr_jmorse",
                "login": "jmorse",
                "role": role,
                "caps": ["view"] if role == "viewer" else ["view", "control", "pty"],
                "exp": int(time.time()) + exp_offset,
            },
            key=self.secret,
        )

    def _req(self, path: str, *, method: str = "GET", headers=None, body=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        hdrs = dict(headers or {})
        data = json.dumps(body).encode("utf-8") if body is not None else None
        if data is not None:
            hdrs.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_ticket_verify_cases(self) -> None:
        t = self._mint()
        ok, claims, reason = self.mod.verify_edge_ticket(t)
        self.assertTrue(ok, reason)
        assert claims is not None
        self.assertEqual(claims["sub"], "usr_jmorse")

        # Expired
        expired = self._mint(exp_offset=-10)
        ok, _, reason = self.mod.verify_edge_ticket(expired)
        self.assertFalse(ok)
        self.assertIn("expired", reason)

        # Bad host
        bad_host = self._mint(host="other-box.a30.link")
        ok, _, reason = self.mod.verify_edge_ticket(bad_host)
        self.assertFalse(ok)
        self.assertIn("host", reason)

        # Tampered sig
        parts = t.split(".")
        tampered = f"{parts[0]}.{parts[1]}.{'A' * len(parts[2])}"
        ok, _, reason = self.mod.verify_edge_ticket(tampered)
        self.assertFalse(ok)
        self.assertIn("signature", reason)

    def test_fail_closed_tunnel_auth_and_cors(self) -> None:
        # Unauthenticated tunnel request MUST return 401
        code, hdrs, _ = self._req(
            "/api/status",
            headers={
                "Host": "beam-garg-desktop.a30.link",
                "CF-Connecting-IP": "203.0.113.5",
                "Origin": "https://www.openaw.org",
            },
        )
        self.assertEqual(code, 401)
        self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "https://www.openaw.org")

        # Evil origin gets NO ACAO header
        code, hdrs, _ = self._req(
            "/api/status",
            headers={
                "Host": "beam-garg-desktop.a30.link",
                "CF-Connecting-IP": "203.0.113.5",
                "Origin": "https://evil.example",
            },
        )
        self.assertEqual(code, 401)
        self.assertIsNone(hdrs.get("Access-Control-Allow-Origin"))

        # Valid owner ticket succeeds
        tok = self._mint(role="owner")
        code, hdrs, body = self._req(
            "/api/status",
            headers={
                "Host": "beam-garg-desktop.a30.link",
                "CF-Connecting-IP": "203.0.113.5",
                "Authorization": f"Bearer {tok}",
                "Origin": "https://openaw-preview.aitherium.com",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(hdrs.get("Access-Control-Allow-Origin"), "https://openaw-preview.aitherium.com")
        st = json.loads(body)
        self.assertTrue(st["ok"])
        self.assertFalse(st["readonly"])

        # Operator & user roles with openaw caps (awbeam/awtunnel/ssh) MUST be writable (readonly=False)
        for rname in ("operator", "user"):
            op_tok = self.mod.mint_edge_ticket(
                {
                    "host": "beam-garg-desktop.a30.link",
                    "device_id": "dev_garg_desktop",
                    "sub": "usr_jmorse",
                    "login": "jmorse",
                    "role": rname,
                    "caps": ["awbeam", "awtunnel", "local_llm", "ssh"],
                    "exp": int(time.time()) + 900,
                },
                key=self.secret,
            )
            code, _, body = self._req(
                "/api/status",
                headers={
                    "Host": "beam-garg-desktop.a30.link",
                    "CF-Connecting-IP": "203.0.113.5",
                    "Authorization": f"Bearer {op_tok}",
                },
            )
            self.assertEqual(code, 200)
            self.assertFalse(json.loads(body)["readonly"], f"role={rname} must be writable")

        # Viewer ticket blocked on POST /api/input with 403
        vtok = self._mint(role="viewer")
        code, _, body = self._req(
            "/api/input",
            method="POST",
            headers={
                "Host": "beam-garg-desktop.a30.link",
                "CF-Connecting-IP": "203.0.113.5",
                "Authorization": f"Bearer {vtok}",
            },
            body={"type": "move", "nx": 0.5, "ny": 0.5},
        )
        self.assertEqual(code, 403)
        self.assertIn("read-only", body.decode("utf-8"))

    def test_pty_websocket_owner_and_viewer(self) -> None:
        # 1. Unauth WS over tunnel MUST get HTTP 401
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5.0)
        s.sendall(
            (
                "GET /api/pty/ws HTTP/1.1\r\n"
                "Host: beam-garg-desktop.a30.link\r\n"
                "CF-Connecting-IP: 203.0.113.5\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        first = s.recv(1024).decode("ascii", "replace")
        s.close()
        self.assertTrue(first.startswith("HTTP/1.1 401"), first)

        # 2. Owner WS executes echo and resizes
        tok = self._mint(role="owner")
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5.0)
        s.settimeout(4.0)
        s.sendall(
            (
                f"GET /api/pty/ws?ticket={tok}&cols=90&rows=28 HTTP/1.1\r\n"
                "Host: beam-garg-desktop.a30.link\r\n"
                "CF-Connecting-IP: 203.0.113.5\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            buf.extend(s.recv(4096))
        hdr_end = buf.index(b"\r\n\r\n") + 4
        self.assertTrue(bytes(buf[:hdr_end]).startswith(b"HTTP/1.1 101"))
        del buf[:hdr_end]

        s.sendall(_ws_client_frame(0x1, json.dumps({"type": "resize", "cols": 100, "rows": 30}).encode()))
        s.sendall(_ws_client_frame(0x1, json.dumps({"type": "input", "data": "echo AWBEAM_UNIT_OK\n"}).encode()))

        collected = ""
        got_ready = False
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and "AWBEAM_UNIT_OK" not in collected:
            try:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf.extend(chunk)
            except socket.timeout:
                break
            for op, pl in self.mod._ws_parse_frames(buf):
                if op == 0x1:
                    msg = json.loads(pl.decode("utf-8"))
                    if msg.get("type") == "ready":
                        got_ready = True
                    elif msg.get("type") == "output":
                        collected += msg.get("data", "")
        s.sendall(_ws_client_frame(0x8, b""))
        s.close()
        self.assertTrue(got_ready)
        self.assertIn("AWBEAM_UNIT_OK", collected)

        # 3. Viewer WS blocks input with read-only error
        vtok = self._mint(role="viewer")
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5.0)
        s.settimeout(4.0)
        s.sendall(
            (
                f"GET /api/pty/ws?ticket={vtok} HTTP/1.1\r\n"
                "Host: beam-garg-desktop.a30.link\r\n"
                "CF-Connecting-IP: 203.0.113.5\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            buf.extend(s.recv(4096))
        del buf[: buf.index(b"\r\n\r\n") + 4]
        s.sendall(_ws_client_frame(0x1, json.dumps({"type": "input", "data": "echo SHOULD_NOT_RUN\n"}).encode()))
        got_ro_err = False
        got_output = ""
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not got_ro_err:
            try:
                buf.extend(s.recv(4096))
            except socket.timeout:
                break
            for op, pl in self.mod._ws_parse_frames(buf):
                if op == 0x1:
                    msg = json.loads(pl.decode("utf-8"))
                    if msg.get("type") == "error" and "read-only" in msg.get("error", ""):
                        got_ro_err = True
                    elif msg.get("type") == "output":
                        got_output += msg.get("data", "")
        s.sendall(_ws_client_frame(0x8, b""))
        s.close()
        self.assertTrue(got_ro_err)
        self.assertNotIn("SHOULD_NOT_RUN", got_output)


if __name__ == "__main__":
    unittest.main()
