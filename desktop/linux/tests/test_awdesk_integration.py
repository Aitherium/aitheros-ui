"""Regression tests for native awdesk CLI, desktop entry, palette, bash completion, and Uprize bridge."""

from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import os
import socketserver
import subprocess
import threading
from pathlib import Path
from typing import Any, Dict, List, Tuple

LINUX_DIR = Path(__file__).resolve().parent.parent
AWDESK_BIN = LINUX_DIR / "awdesk"
DESK_DESKTOP = LINUX_DIR / "aither-desk.desktop"
BASHRC_NATIVE = LINUX_DIR / "bashrc.d" / "50-awsh-native.sh"
PALETTE_BIN = LINUX_DIR / "awnix-palette"
UPRIZE_BIN = LINUX_DIR / "awnix-uprize-desktop"


class _ThreadedHTTP(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_awdesk_cli_help_and_live_bridge_verbs():
    calls: List[Tuple[str, str, Dict[str, Any]]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _json(self, obj: Any, code: int = 200) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            calls.append(("GET", self.path, {}))
            if self.path == "/health":
                self._json({"ok": True, "lastState": {"phase": "active", "activity": "listening"}, "memory": {"totalMb": 256}})
                return
            if self.path == "/desktop/status":
                self._json({"ok": True, "opened": "app", "url": "https://aitherium.com/os/"})
                return
            if self.path == "/decisions":
                self._json({"decisions": [{"id": "d-1", "title": "Test card"}]})
                return
            if self.path == "/fleet/status":
                self._json({"ok": True, "mode": "up"})
                return
            self._json({"ok": False}, 404)

        def do_POST(self) -> None:
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
            calls.append(("POST", self.path, body))
            self._json({"ok": True, "path": self.path})

    srv = _ThreadedHTTP(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        env = {**os.environ, "AWDESK_BRIDGE_URL": f"http://127.0.0.1:{port}"}
        r_help = subprocess.run(["sh", str(AWDESK_BIN), "--help"], capture_output=True, text=True, env=env, check=False)
        assert r_help.returncode == 0
        assert "awdesk" in r_help.stdout and "decisions" in r_help.stdout

        r_st = subprocess.run(["sh", str(AWDESK_BIN), "status", "--json"], capture_output=True, text=True, env=env, check=False)
        assert r_st.returncode == 0, r_st.stderr
        data = json.loads(r_st.stdout)
        assert data["ok"] is True
        assert data["decisions_open"] == 1
        assert data["phase"] == "active"

        r_open = subprocess.run(["sh", str(AWDESK_BIN), "open"], capture_output=True, text=True, env=env, check=False)
        assert r_open.returncode == 0, r_open.stderr
        assert ("POST", "/desktop/app", {}) in calls

        r_bare = subprocess.run(["sh", str(AWDESK_BIN)], capture_output=True, text=True, env=env, check=False)
        assert r_bare.returncode == 0, r_bare.stderr

        r_dec = subprocess.run(["sh", str(AWDESK_BIN), "decisions", "--json"], capture_output=True, text=True, env=env, check=False)
        assert r_dec.returncode == 0
        assert json.loads(r_dec.stdout)["decisions"][0]["id"] == "d-1"

        r_spk = subprocess.run(["sh", str(AWDESK_BIN), "speak", "Build", "is", "green"], capture_output=True, text=True, env=env, check=False)
        assert r_spk.returncode == 0, r_spk.stderr
        assert ("POST", "/speak", {"text": "Build is green"}) in calls
    finally:
        srv.shutdown()
        srv.server_close()


def test_aither_desk_desktop_and_shell_wiring():
    txt = DESK_DESKTOP.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in txt
    assert "Name=AitherDesk" in txt
    assert "awdesk" in txt
    assert "StartupWMClass=Desk" in txt
    assert "MimeType=x-scheme-handler/desk;" in txt
    assert "[Desktop Action decisions]" in txt
    assert ("/home/" + "wzns") not in txt
    assert "\r\n" not in txt

    sh_txt = BASHRC_NATIVE.read_text(encoding="utf-8")
    assert "complete -W " in sh_txt and " awdesk" in sh_txt


def test_palette_and_uprize_desktop_awdesk_integration():
    pal = _load_mod("awnix_palette_awdesk_test", PALETTE_BIN)
    hits = {r["id"]: r for r in pal.headless_search("awdesk")}
    assert "ctrl-awdesk" in hits
    assert "awdesk open" in hits["ctrl-awdesk"]["cmd"]

    cmd = pal.rolodex_cmd_for_item({"id": "awdesk", "kind": "app", "target": "awdesk"})
    assert "awdesk open" in cmd

    up = _load_mod("awnix_uprize_awdesk_test", UPRIZE_BIN)
    argv_desk = up.resolve_bridge_action("app.open", {"app": "awdesk"})
    assert argv_desk is not None and argv_desk[-1] == "open" and argv_desk[0].endswith("awdesk")
    argv_dec = up.resolve_bridge_action("app.open", {"app": "decisions"})
    assert argv_dec is not None and argv_dec[0].endswith("awnix-decisions")
    assert '"awdesk": _probe_port(47931)' in UPRIZE_BIN.read_text(encoding="utf-8")
