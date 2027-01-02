"""Tests for awdesk Linux bridge coexistence, Rust --background daemon launch, and v0.8.4 runtime hygiene."""

from __future__ import annotations

import http.server
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

LINUX_DIR = Path(__file__).resolve().parent.parent
AWDESK_BIN = LINUX_DIR / "awdesk"

LDD_WEBKIT_OK = (
    "\tlinux-vdso.so.1 (0x00007ffe9c7f2000)\n"
    "\tlibwebkit2gtk-4.1.so.0 => /lib64/libwebkit2gtk-4.1.so.0 (0x00007f3a12000000)\n"
    "\tlibgtk-3.so.0 => /lib64/libgtk-3.so.0 (0x00007f3a11000000)\n"
    "\tlibc.so.6 => /lib64/libc.so.6 (0x00007f3a10400000)\n"
)


def _write_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _make_fake_bridge_stub(path: Path, log_file: Path, runtime_tag: str, port: int, *, version: str = "0.8.4") -> Path:
    """Create a stub executable that logs its argv and briefly serves HTTP /health + POST endpoints."""
    script = (
        "#!/bin/sh\n"
        f'if [ "${{1:-}}" = "--version" ]; then echo "awdesk-shell {version}"; exit 0; fi\n'
        f'printf "%s:%s\\n" "{runtime_tag}" "$*" >> "{log_file}"\n'
        f"python3 - {port} <<'PY'\n"
        "import http.server, json, sys, threading\n"
        "port = int(sys.argv[1])\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_GET(self):\n"
        "        body = json.dumps({'ok': True, 'service': 'stub'}).encode()\n"
        "        self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers(); self.wfile.write(body)\n"
        "    def do_POST(self):\n"
        "        ln = int(self.headers.get('Content-Length') or 0)\n"
        "        if ln: self.rfile.read(ln)\n"
        "        body = json.dumps({'ok': True, 'opened': True}).encode()\n"
        "        self.send_response(200); self.send_header('Content-Type','application/json'); self.end_headers(); self.wfile.write(body)\n"
        "srv = http.server.HTTPServer(('127.0.0.1', port), H)\n"
        "srv.timeout = 0.2\n"
        "for _ in range(25):\n"
        "    srv.handle_request()\n"
        "PY\n"
    )
    return _write_exec(path, script)


def test_awdesk_posix_syntax_and_zero_owner_leaks():
    raw = AWDESK_BIN.read_bytes()
    assert b"\r\n" not in raw
    txt = raw.decode("utf-8")
    assert ("/home/" + "wzns") not in txt
    assert ("ae" + "ther") not in txt.lower()
    chk = subprocess.run(["sh", "-n", str(AWDESK_BIN)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, chk.stderr


def test_awdesk_ensure_bridge_passes_background_to_rust_and_prefers_electron_for_desk_surfaces(tmp_path: Path):
    home = tmp_path / "home"
    xdg_data = home / ".local" / "share"
    opt_empty = tmp_path / "opt_empty"
    opt_empty.mkdir()
    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()

    # Create a PATH without systemd-run so the stub runs cleanly in test isolation
    for tool in ("sh", "python3", "grep", "tr", "dirname", "pwd", "nohup", "sleep", "cat"):
        src = None
        for d in os.environ.get("PATH", "/usr/bin:/bin").split(":"):
            cand = Path(d) / tool
            if cand.is_file() and os.access(cand, os.X_OK):
                src = cand
                break
        if src is not None:
            (fake_bin / tool).symlink_to(src)

    ldd_ok = _write_exec(tmp_path / "ldd-ok", f"#!/bin/sh\ncat <<'EOF'\n{LDD_WEBKIT_OK}EOF\n")
    log_file = tmp_path / "spawn.log"

    # Case 1: Non-browser Desk command (terminal) with AWDESK_RUNTIME=auto and Electron present ->
    # launches Electron Desk (--background) for full VRM/PTY/Decisions parity instead of Rust
    port_elec = _free_port()
    _make_fake_bridge_stub(home / ".local/bin/awdesk-shell", log_file, "rust", port_elec, version="0.8.4")
    _make_fake_bridge_stub(xdg_data / "awdesk/current/aitheros", log_file, "electron", port_elec)

    env_elec = {
        "PATH": str(fake_bin),
        "HOME": str(home),
        "XDG_DATA_HOME": str(xdg_data),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "AWDESK_OPT_DIR": str(opt_empty),
        "AWDESK_LDD_BIN": str(ldd_ok),
        "AWDESK_BRIDGE_URL": f"http://127.0.0.1:{port_elec}",
        "AWDESK_NO_FOCUS": "1",
    }
    res_term = subprocess.run(
        ["sh", str(AWDESK_BIN), "terminal", "--awsh"],
        capture_output=True,
        text=True,
        env=env_elec,
        timeout=15,
        check=False,
    )
    assert res_term.returncode == 0, res_term.stdout + res_term.stderr
    lines_elec = log_file.read_text(encoding="utf-8").splitlines()
    assert any(l.startswith("electron:") and "--background" in l for l in lines_elec), lines_elec
    assert not any(l.startswith("rust:") for l in lines_elec), lines_elec

    # Case 2: Browser / open bridge start with Rust v0.8.4 ready -> launches Rust with --background!
    log_file.write_text("", encoding="utf-8")
    port_rust = _free_port()
    _make_fake_bridge_stub(home / ".local/bin/awdesk-shell", log_file, "rust", port_rust, version="0.8.4")
    _make_fake_bridge_stub(xdg_data / "awdesk/current/aitheros", log_file, "electron", port_rust)

    env_rust = {**env_elec, "AWDESK_BRIDGE_URL": f"http://127.0.0.1:{port_rust}"}
    res_br = subprocess.run(
        ["sh", str(AWDESK_BIN), "browser", "https://www.openaw.org/"],
        capture_output=True,
        text=True,
        env=env_rust,
        timeout=15,
        check=False,
    )
    assert res_br.returncode == 0, res_br.stdout + res_br.stderr
    lines_rust = log_file.read_text(encoding="utf-8").splitlines()
    assert any(l.startswith("rust:") and "--background" in l for l in lines_rust), lines_rust

    # Case 3: When a live :47931 bridge is ALREADY running (e.g. Electron Desk), awdesk reuses it without spawning!
    log_file.write_text("", encoding="utf-8")
    hits: list[str] = []

    class LiveHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            hits.append(f"GET {self.path}")
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            if ln:
                self.rfile.read(ln)
            hits.append(f"POST {self.path}")
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.HTTPServer(("127.0.0.1", 0), LiveHandler)
    live_port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        env_live = {**env_elec, "AWDESK_BRIDGE_URL": f"http://127.0.0.1:{live_port}"}
        res_live = subprocess.run(
            ["sh", str(AWDESK_BIN), "speak", "hello"],
            capture_output=True,
            text=True,
            env=env_live,
            timeout=10,
            check=False,
        )
        assert res_live.returncode == 0, res_live.stdout + res_live.stderr
        assert "POST /speak" in hits
        assert log_file.read_text(encoding="utf-8").strip() == ""
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)
        time.sleep(0.05)
