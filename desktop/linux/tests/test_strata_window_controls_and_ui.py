"""Unit tests for AitherStrata window controls, modal dialogs, UI bugfixes, and BrokenPipe safety."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = LINUX_DIR / "awnix-strata-server"


def _load_server_module(name: str = "awnix_strata_win_ctrl_test_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(SERVER_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _http_post(url: str, payload: Dict[str, Any] | None = None) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture()
def strata_server():
    mod = _load_server_module()
    srv = mod.ThreadingHTTPServer(("127.0.0.1", 0), mod.StrataHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield mod, f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_html_window_controls_modal_and_valid_js():
    mod = _load_server_module("awnix_strata_html_check_mod")
    html = mod.HTML_PAGE
    for marker in (
        'id="btn-win-min"',
        'id="btn-win-max"',
        'id="btn-win-close"',
        'id="strata-modal"',
        'class="win-controls"',
        "/api/win/close",
        "/api/win/minimize",
    ):
        assert marker in html, f"missing expected marker: {marker}"

    m = re.search(r"<script>(.*?)</script>", html, re.S)
    assert m is not None, "missing embedded <script>"
    script = m.group(1)

    # No blocking native prompt() or confirm() calls
    assert not re.search(r"\bprompt\s*\(", script), "found bare prompt() call"
    assert not re.search(r"\bconfirm\s*\(", script), "found bare confirm() call"

    # selectItem must NOT re-render the entire grid/list (breaks dblclick & flickers)
    sel_match = re.search(r"async function selectItem\(it\)\s*\{(.*?)\n\}", script, re.S)
    assert sel_match is not None, "selectItem function not found"
    assert "renderItems(" not in sel_match.group(1), "selectItem should update selection in-place"
    assert "_previewSeq" in sel_match.group(1), "selectItem must guard preview race with _previewSeq"

    # loadDir must guard out-of-order responses
    assert "let _dirSeq = 0;" in script
    assert "if (seq !== _dirSeq) return false;" in script

    # initTitlebarDrag must exclude .win-controls and use drag threshold
    assert ".win-controls" in script
    assert "Math.hypot(" in script

    # Valid JS syntax when node is available
    if shutil.which("node"):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as fh:
            fh.write(script)
            js_path = Path(fh.name)
        try:
            res = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
            assert res.returncode == 0, f"JS syntax error:\n{res.stderr}"
        finally:
            js_path.unlink(missing_ok=True)


def test_win_control_endpoints_dispatch_to_awnix_wm(strata_server, monkeypatch):
    mod, base = strata_server
    calls = []
    strata_win = {
        "address": "0xstrata1",
        "class": "chrome-127.0.0.1__strata-Default",
        "initialClass": "chrome-127.0.0.1__strata-Default",
        "title": "AitherStrata — Mesh File Manager",
        "floating": False,
        "at": [100, 100],
    }

    fake_wm = SimpleNamespace(
        hypr_env=lambda: {},
        hypr_json=lambda args: strata_win if args == ["activewindow"] else [],
        list_clients=lambda: [strata_win],
        close_window=lambda addr, client=None: (calls.append(("close", addr)) or {"ok": True, "closed": True}),
        minimize_window=lambda addr: (calls.append(("minimize", addr)) or {"ok": True}),
        hypr_dispatch=lambda cmd, arg="": (calls.append((cmd, arg)) or True),
        is_special_workspace=lambda w: False,
        classify_window=lambda w: {"manageable": True},
    )
    monkeypatch.setattr(mod, "_awnix_wm", fake_wm)

    code, data = _http_post(f"{base}/api/win/minimize")
    assert code == 200 and data["ok"] is True and data["address"] == "0xstrata1"

    code, data = _http_post(f"{base}/api/win/fullscreen")
    assert code == 200 and data["ok"] is True and data["address"] == "0xstrata1"

    code, data = _http_post(f"{base}/api/win/close")
    assert code == 200 and data["ok"] is True and data["closed"] is True and data["address"] == "0xstrata1"

    assert ("minimize", "0xstrata1") in calls
    assert ("focuswindow", "address:0xstrata1") in calls
    assert ("fullscreen", "1") in calls
    assert ("close", "0xstrata1") in calls


def test_win_control_returns_404_when_no_strata_window(strata_server, monkeypatch):
    mod, base = strata_server
    other_win = {
        "address": "0xother",
        "class": "kitty",
        "initialClass": "kitty",
        "title": "Terminal",
    }
    fake_wm = SimpleNamespace(
        hypr_env=lambda: {},
        hypr_json=lambda args: other_win if args == ["activewindow"] else [],
        list_clients=lambda: [other_win],
        close_window=lambda addr, client=None: {"ok": True, "closed": True},
        minimize_window=lambda addr: {"ok": True},
        hypr_dispatch=lambda cmd, arg="": True,
    )
    monkeypatch.setattr(mod, "_awnix_wm", fake_wm)

    for ep in ("/api/win/close", "/api/win/minimize", "/api/win/fullscreen"):
        code, data = _http_post(f"{base}{ep}")
        assert code == 404 and data["ok"] is False


def test_send_bytes_swallows_broken_pipe():
    mod = _load_server_module("awnix_strata_bpipe_mod")
    handler = mod.StrataHandler.__new__(mod.StrataHandler)
    handler.send_response = lambda code: None
    handler.send_header = lambda k, v: None
    handler.end_headers = lambda: None

    class _BrokenWfile:
        def write(self, data):
            raise BrokenPipeError(32, "Broken pipe")

    handler.wfile = _BrokenWfile()
    # Must not raise
    handler._send_bytes(200, b"hello", "text/plain")
