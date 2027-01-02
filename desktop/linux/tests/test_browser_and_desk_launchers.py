"""Regression tests for AitherBrowser and AitherDesk (`awdesk open`) launcher wiring.

Verifies:
  1. Zero references to dead port :8132 remain in palette, Uprize desktop, extensions,
     hotbar, awkit-shell, or desktop entries.
  2. Every AitherBrowser entrypoint (palette Quick Controls, hot actions, Rolodex app_map,
     .desktop entry, extension manifest, MMO hotbar, hotbar-manifest, Uprize bridge,
     encasing-shell-launcher) invokes native AitherBrowser inside awdesk
     (`awnix-open-browser --aitherbrowser` / `awdesk browser` / `browser.open`), NEVER `:8132`
     or standalone Chromium / Chuzz fallback on explicit `--aitherbrowser`.
  3. `awdesk open` / `AitherDesk (awdesk :47931)` raises the real native AitherDesk outer
     shell / AitherBrowser workspace via `POST /desktop/app` -> `browserWindow.createBrowserWindow`,
     NEVER `showDesktopApp()` (`aitherium.com/os/`) or GobboNet.
"""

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
REPO_ROOT = LINUX_DIR.parent.parent
PALETTE_BIN = LINUX_DIR / "awnix-palette"
OPEN_BROWSER_BIN = LINUX_DIR / "awnix-open-browser"
AWDESK_BIN = LINUX_DIR / "awdesk"
HOTBAR_BIN = LINUX_DIR / "awnix-mmo-hotbar"
UPRIZE_BIN = LINUX_DIR / "awnix-uprize-desktop"
BROWSER_DESKTOP = LINUX_DIR / "aither-browser.desktop"
DESK_DESKTOP = LINUX_DIR / "aither-desk.desktop"
BROWSER_EXT = LINUX_DIR / "extensions" / "aither-browser.extension.json"
DESK_EXT = LINUX_DIR / "extensions" / "aither-desktop.extension.json"
AWKIT_LAUNCHER = REPO_ROOT / "packages" / "awkit-shell" / "surfaces" / "encasing-shell-launcher.html"
HOTBAR_MANIFEST = REPO_ROOT / "packages" / "awkit-shell" / "shared" / "hotbar-manifest.json"
DESK_MAIN = REPO_ROOT / "apps" / "desk" / "electron" / "main.cjs"
DESK_BRIDGE = REPO_ROOT / "apps" / "desk" / "electron" / "bridge-server.cjs"


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class _ThreadedHTTP(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def test_no_8132_or_standalone_web_app_for_aitherbrowser():
    for path in (
        PALETTE_BIN,
        OPEN_BROWSER_BIN,
        AWDESK_BIN,
        HOTBAR_BIN,
        UPRIZE_BIN,
        BROWSER_DESKTOP,
        BROWSER_EXT,
        AWKIT_LAUNCHER,
        HOTBAR_MANIFEST,
    ):
        txt = path.read_text(encoding="utf-8")
        assert "8132" not in txt, f"Dead port :8132 still referenced in {path.name}"


def test_palette_rolodex_and_hot_actions_route_aitherbrowser_to_awdesk():
    pal = _load_script("awnix_palette_browser_reg", PALETTE_BIN)

    for target in ("aitherbrowser", "aither-browser"):
        cmd = pal.rolodex_cmd_for_item({"id": target, "kind": "app", "target": target})
        assert "8132" not in cmd
        assert "awnix-open-app" not in cmd
        assert "awnix-open-browser" in cmd
        assert "--legacy-aitherbrowser" not in cmd

    hits = {r["id"]: r for r in pal.headless_search("aitherbrowser")}
    assert "ctrl-aitherbrowser" in hits
    assert "awnix-open-browser" in hits["ctrl-aitherbrowser"]["cmd"]
    assert "--legacy-aitherbrowser" not in hits["ctrl-aitherbrowser"]["cmd"]

    # Hot action bar browser button routes to crash-isolated openAW Chromium via awnix-open-browser.
    pal_txt = PALETTE_BIN.read_text(encoding="utf-8")
    assert '"id": "browser", "short": "Browser", "label": "Browser / openAW (Crash-Isolated)"' in pal_txt
    assert '"cmd": "~/.local/bin/awnix-open-browser"' in pal_txt


def test_desktop_extension_hotbar_uprize_and_awkit_launch_aitherbrowser():
    # .desktop entry launches crash-isolated openAW Chromium (decoupled from aither-desktop.service)
    b_desk = BROWSER_DESKTOP.read_text(encoding="utf-8")
    assert "Exec=awnix-open-browser %U" in b_desk
    assert "StartupWMClass=chromium-browser" in b_desk
    assert "8132" not in b_desk

    # Extension manifest
    ext = json.loads(BROWSER_EXT.read_text(encoding="utf-8"))
    assert ext["id"] == "aither-browser"
    assert ext["entry"] == "awnix-open-browser"

    # Uprize bridge resolves aitherbrowser / aither-browser to awnix-open-browser
    up = _load_script("awnix_uprize_browser_reg", UPRIZE_BIN)
    for app_id in ("aitherbrowser", "aither-browser"):
        argv = up.resolve_bridge_action("app.open", {"app": app_id})
        assert argv is not None
        assert argv[0].endswith("awnix-open-browser")
        assert not any("8132" in a for a in argv)

    # MMO Hotbar + shared manifest
    manifest = json.loads(HOTBAR_MANIFEST.read_text(encoding="utf-8"))
    browser_slots = [s for s in manifest["layers"]["apps_1"] if s["id"] == "slot_browser"]
    assert len(browser_slots) == 1
    assert "awnix-open-browser" in browser_slots[0]["linux_cmd"]
    assert browser_slots[0]["match"] != "chromium-browser"

    hb_txt = HOTBAR_BIN.read_text(encoding="utf-8")
    assert '"id": "dk_browser"' in hb_txt
    assert "awnix-open-browser" in hb_txt

    # awkit-shell launcher uses browser.open (NOT console.open / Living Desktop in Chromium)
    launcher_txt = AWKIT_LAUNCHER.read_text(encoding="utf-8")
    assert '{ lb: "AitherBrowser", cmd: "browser.open"' in launcher_txt
    assert '{ lb: "Browser", ic: "globe", cmd: "browser.open" }' in launcher_txt
    assert 'Open AitherOS Living Desktop in Chromium' not in launcher_txt


def test_explicit_aitherbrowser_never_falls_back_to_chuzz_or_chromium(monkeypatch):
    ob = _load_script("awnix_open_browser_reg", OPEN_BROWSER_BIN)

    spawned: List[List[str]] = []
    monkeypatch.setattr(ob, "dismiss_active_special_workspace", lambda: None)
    monkeypatch.setattr(ob, "_hypr_json", lambda cmd: [])
    monkeypatch.setattr(ob, "_open_in_aitherbrowser", lambda urls, **kw: False)
    monkeypatch.setattr(ob, "_spawn", lambda cmd: spawned.append(cmd))
    monkeypatch.setattr(ob.shutil, "which", lambda name: None)

    # Explicit --legacy-aitherbrowser MUST NEVER fall back to Chuzz/Chromium when awdesk is unreachable
    rc = ob.main(["awnix-open-browser", "--legacy-aitherbrowser"])
    assert rc == 1
    assert spawned == [], f"Explicit --legacy-aitherbrowser must NEVER fall back to Chuzz/Chromium: {spawned}"

    # Normal default / --aitherbrowser routes directly to crash-isolated multi-tab openAW Chromium (NO chromeless --app=)
    monkeypatch.setattr(ob, "_probe_rust_awdesk_shell_ready", lambda home=None: None)
    rc_def = ob.main(["awnix-open-browser", "--aitherbrowser"])
    assert rc_def == 0
    assert len(spawned) == 1
    assert spawned[0][0] in ob.NORMAL_BROWSER_CLASSES
    assert f"--class={ob.OPENAW_APP_CLASS}" in spawned[0]
    assert ob.DEFAULT_BROWSER_HOME_URL in spawned[0]
    assert not any(a.startswith("--app=") for a in spawned[0])


def test_awdesk_open_raises_aitherdesk_never_gobbonet():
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
                self._json({"ok": True})
                return
            self._json({"ok": False}, 404)

        def do_POST(self) -> None:
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
            calls.append(("POST", self.path, body))
            self._json({
                "ok": True,
                "opened": "app",
                "surface": "aitherdesk",
                "browser": {"open": True, "activeUrl": "https://aitherium.com/", "activeTitle": "AitherBrowser"},
            })

    srv = _ThreadedHTTP(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        env = {**os.environ, "AWDESK_BRIDGE_URL": f"http://127.0.0.1:{port}", "AWDESK_NO_FOCUS": "1"}
        r_open = subprocess.run(["sh", str(AWDESK_BIN), "open"], capture_output=True, text=True, env=env, check=False)
        assert r_open.returncode == 0, r_open.stderr
        assert ("POST", "/desktop/app", {}) in calls
        assert not any("gobbonet" in p.lower() for _, p, _ in calls)
    finally:
        srv.shutdown()
        srv.server_close()

    # Desktop + extension entrypoints for AitherDesk invoke `awdesk open`
    assert "Exec=awdesk open" in DESK_DESKTOP.read_text(encoding="utf-8")
    assert json.loads(DESK_EXT.read_text(encoding="utf-8"))["entry"] == "awdesk open"

    # Electron main.cjs desktopHandler("app") MUST raise browserWindow.createBrowserWindow, NEVER showDesktopApp()
    main_src = DESK_MAIN.read_text(encoding="utf-8")
    idx = main_src.find("desktopHandler: (mode) =>")
    assert idx != -1
    block = main_src[idx:idx + 900]
    code_lines = "\n".join(line for line in block.splitlines() if not line.lstrip().startswith("//"))
    assert 'mode === "app"' in code_lines
    assert "browserWindow.createBrowserWindow" in code_lines
    assert 'surface: "aitherdesk"' in code_lines
    assert "showDesktopApp(" not in code_lines
    assert "gobbonet" not in code_lines.lower()

    # Bridge exposes GET /browser/tabs for live window/tab verification
    bridge_src = DESK_BRIDGE.read_text(encoding="utf-8")
    assert 'request.url === "/browser/tabs"' in bridge_src


def test_wayland_browser_env_recovery_and_60_awnix_browser_override(tmp_path, monkeypatch):
    """60-awnix.conf must override /etc/environment.d/60-awnix-browser.conf and launchers recover display sockets."""
    import importlib.util
    import socket as _socket

    linux_dir = Path(__file__).resolve().parents[1]
    env_conf = (linux_dir / "environment.d" / "60-awnix.conf").read_text(encoding="utf-8")
    assert "BROWSER=$HOME/.local/bin/awnix-browser" in env_conf

    browser_sh = (linux_dir / "awnix-browser").read_text(encoding="utf-8")
    assert 'if [ -z "${WAYLAND_DISPLAY:-}" ]; then' in browser_sh
    assert 'if [ -z "${DISPLAY:-}" ]; then' in browser_sh

    checkin_src = (linux_dir / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '("CHROMIUM_USER_FLAGS=", "BROWSER=")' in checkin_src

    spec = importlib.util.spec_from_file_location("awnix_wm_under_test", linux_dir / "awnix_wm.py")
    assert spec and spec.loader
    wm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wm)

    sock_path = tmp_path / "wayland-1"
    srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
    try:
        srv.bind(str(sock_path))
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        env = wm.hypr_env()
        assert env.get("WAYLAND_DISPLAY") == "wayland-1"
    finally:
        srv.close()
