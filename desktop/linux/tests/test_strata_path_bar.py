"""Targeted pytest suite for AitherStrata (:9445) dual-mode editable path bar & clipboard copy."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import socket as _sock
import subprocess
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = LINUX_DIR / "awnix-strata-server"


def _load_server_module(name: str = "awnix_strata_path_bar_test_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(SERVER_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _http_req(url: str, method: str = "GET", payload: Dict[str, Any] | None = None, token: str | None = None) -> Tuple[int, str, bytes]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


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


def test_html_contains_editable_path_bar_copy_button_shortcuts_and_valid_js():
    mod = _load_server_module("awnix_strata_html_check")
    html = mod.HTML_PAGE

    # Dual-mode path bar elements
    for marker in (
        'id="path-bar-wrap"',
        'id="path-bar"',
        'id="crumbs"',
        'id="path-input"',
        'id="btn-path-edit"',
        'id="btn-path-go"',
        'id="btn-path-cancel"',
        'id="btn-path-copy"',
        'id="path-error"',
        'id="insp-copy-path"',
        "Copy current path (Ctrl+Shift+C)",
        "✓ Copied!",
        "navigator.clipboard",
        "/api/clipboard",
        "normalizePathInput",
        "file:\\/\\/",
        'key === "l"',
        'key === "d"',
        'key === "c"',
        ".path-bar,.path-bar-wrap",
    ):
        assert marker in html, f"Missing UI/JS marker in HTML_PAGE: {marker!r}"

    # Verify LF endings in awnix-strata-server
    assert b"\r\n" not in SERVER_SCRIPT.read_bytes()

    # Validate inline JS syntax + normalizePathInput behavior if node is available
    node_bin = shutil.which("node")
    if node_bin:
        m = re.search(r"<script>(.*)</script>", html, flags=re.DOTALL)
        assert m is not None
        js_src = m.group(1)
        chk = subprocess.run([node_bin, "--check"], input=js_src, text=True, capture_output=True, timeout=5)
        assert chk.returncode == 0, f"Inline JS syntax error:\n{chk.stderr}"

        # Extract normalizePathInput and run real JS assertions against edge cases
        fn_match = re.search(r"function normalizePathInput\(raw\)\s*\{.*?\n\}", js_src, flags=re.DOTALL)
        assert fn_match is not None
        harness = (
            fn_match.group(0)
            + "\nconst assert = require('assert');\n"
            + "assert.strictEqual(normalizePathInput('  \"/var/home/wzns/My File.txt\"  '), '/var/home/wzns/My File.txt');\n"
            + "assert.strictEqual(normalizePathInput(\"  '/tmp//a///b/'  \"), '/tmp/a/b');\n"
            + "assert.strictEqual(normalizePathInput('file:///var/home/wzns/My%20Docs/'), '/var/home/wzns/My Docs');\n"
            + "assert.strictEqual(normalizePathInput('file://localhost/tmp/hello%20world.txt'), '/tmp/hello world.txt');\n"
            + "assert.strictEqual(normalizePathInput('\"file:///tmp/x%20y/\"'), '/tmp/x y');\n"
            + "assert.strictEqual(normalizePathInput('/'), '/');\n"
            + "assert.strictEqual(normalizePathInput('~/Downloads///'), '~/Downloads');\n"
            + "assert.strictEqual(normalizePathInput('~/literal%20name.txt'), '~/literal%20name.txt');\n"
            + "console.log('JS_OK');\n"
        )
        run = subprocess.run([node_bin, "-e", harness], text=True, capture_output=True, timeout=5)
        assert run.returncode == 0 and "JS_OK" in run.stdout, f"JS normalizer check failed: {run.stderr}"


def test_backend_normalize_raw_path_edge_cases():
    mod = _load_server_module("awnix_strata_norm_check")
    cases = [
        ('  "/var/home/wzns/My Docs/"  ', "/var/home/wzns/My Docs"),
        ("'/tmp//foo///bar/'", "/tmp/foo/bar"),
        ("file:///var/home/wzns/hello%20world.txt", "/var/home/wzns/hello world.txt"),
        ("file://localhost/tmp/sub%20dir/", "/tmp/sub dir"),
        ('"file:///tmp/a%20b/"', "/tmp/a b"),
        ("///", "/"),
        ("/", "/"),
        ("~/Downloads/", "~/Downloads"),
        ("~/", "~"),
        ("~/keep%20literal.txt", "~/keep%20literal.txt"),
        ("   ", ""),
    ]
    for raw, expected in cases:
        cleaned, err = mod._normalize_raw_path(raw)
        assert err is None, f"Unexpected error for {raw!r}: {err}"
        assert cleaned == expected, f"For {raw!r}: expected {expected!r}, got {cleaned!r}"

    bad_clean, bad_err = mod._normalize_raw_path("/tmp/bad\x00path")
    assert bad_err is not None and bad_clean == ""


def test_http_list_ls_and_resolve_tilde_dir_file_and_404(strata_server, tmp_path, monkeypatch):
    mod, base = strata_server
    tok = mod.SESSION_TOKEN

    fake_home = tmp_path / "home_user"
    docs_dir = fake_home / "My Docs"
    docs_dir.mkdir(parents=True)
    target_file = docs_dir / "report 2026.txt"
    target_file.write_text("quarterly summary\n", encoding="utf-8")
    hidden_file = docs_dir / ".secret.env"
    hidden_file.write_text("KEY=1\n", encoding="utf-8")

    monkeypatch.setenv("HOME", str(fake_home))

    # 1. Resolve '~' via both /api/list and /api/resolve
    for endpoint in ("/api/list", "/api/ls"):
        code, _, raw = _http_req(f"{base}{endpoint}?path={urllib.parse.quote('~')}", token=tok)
        assert code == 200
        body = json.loads(raw.decode("utf-8"))
        assert body["ok"] is True
        assert body["path"] == str(fake_home.resolve())
        assert body["is_file"] is False
        assert body["selected_path"] is None

    code, _, raw = _http_req(f"{base}/api/resolve?path={urllib.parse.quote('~/My Docs/')}", token=tok)
    assert code == 200
    rbody = json.loads(raw.decode("utf-8"))
    assert rbody["ok"] is True
    assert rbody["is_dir"] is True
    assert rbody["is_file"] is False
    assert rbody["dir"] == str(docs_dir.resolve())

    # 2. Existing directory via quoted file:// URI with %20 and extra slashes
    uri_dir = f'"file://{urllib.parse.quote(str(docs_dir))}///"'
    code, _, raw = _http_req(f"{base}/api/list?path={urllib.parse.quote(uri_dir)}", token=tok)
    assert code == 200
    body = json.loads(raw.decode("utf-8"))
    assert body["ok"] is True
    assert body["path"] == str(docs_dir.resolve())
    assert body["is_file"] is False
    assert any(it["name"] == "report 2026.txt" for it in body["items"])

    # 3. Existing file -> parent dir + selected_path + selected_item
    quoted_file = f'"{target_file}"'
    code, _, raw = _http_req(f"{base}/api/list?path={urllib.parse.quote(quoted_file)}", token=tok)
    assert code == 200
    body = json.loads(raw.decode("utf-8"))
    assert body["ok"] is True
    assert body["is_file"] is True
    assert body["path"] == str(docs_dir.resolve())
    assert body["selected_path"] == str(target_file.resolve())
    assert body["selected_item"]["name"] == "report 2026.txt"
    assert any(it["path"] == str(target_file.resolve()) for it in body["items"])

    # 3b. Existing dotfile while hidden=0 still returns parent dir and includes selected dotfile
    code, _, raw = _http_req(f"{base}/api/list?path={urllib.parse.quote(str(hidden_file))}&hidden=0", token=tok)
    assert code == 200
    body = json.loads(raw.decode("utf-8"))
    assert body["ok"] is True
    assert body["is_file"] is True
    assert body["selected_path"] == str(hidden_file.resolve())
    assert any(it["path"] == str(hidden_file.resolve()) for it in body["items"])

    # 3c. Relative path resolution with base=<dir>
    code, _, raw = _http_req(
        f"{base}/api/list?path={urllib.parse.quote('My Docs')}&base={urllib.parse.quote(str(fake_home))}",
        token=tok,
    )
    assert code == 200
    body = json.loads(raw.decode("utf-8"))
    assert body["ok"] is True
    assert body["path"] == str(docs_dir.resolve())

    # 4. Nonexistent path -> clear HTTP 404 with error message
    missing = str(fake_home / "does-not-exist-xyz")
    for ep in ("/api/list", "/api/ls", "/api/resolve"):
        code, _, raw = _http_req(f"{base}{ep}?path={urllib.parse.quote(missing)}", token=tok)
        assert code == 404, f"Expected 404 for {ep} on missing path, got {code}"
        body = json.loads(raw.decode("utf-8"))
        assert body["ok"] is False
        assert "not found" in body["error"].lower()


def test_http_clipboard_endpoint_with_wayland_stub_and_honest_failure(strata_server, tmp_path, monkeypatch):
    mod, base = strata_server
    tok = mod.SESSION_TOKEN

    if not hasattr(_sock, "AF_UNIX"):
        pytest.skip("AF_UNIX not available")

    rt = tmp_path / "run"
    rt.mkdir()
    sock_path = rt / "wayland-1"
    srv = _sock.socket(_sock.AF_UNIX, _sock.SOCK_STREAM)
    try:
        srv.bind(str(sock_path))
        srv.listen(1)

        out_data = tmp_path / "clip.txt"
        stub_dir = tmp_path / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "wl-copy"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            f"open({str(out_data)!r}, 'wb').write(sys.stdin.buffer.read())\n",
            encoding="utf-8",
        )
        stub.chmod(0o755)
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt))
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
        monkeypatch.setenv("PATH", f"{stub_dir}:{os.environ.get('PATH', '')}")

        # Valid POST /api/clipboard
        sample_path = "/var/home/wzns/-dash folder/notes.md"
        code, _, raw = _http_req(f"{base}/api/clipboard", method="POST", payload={"text": sample_path}, token=tok)
        assert code == 200
        body = json.loads(raw.decode("utf-8"))
        assert body["ok"] is True
        assert body["text"] == sample_path
        assert out_data.read_text(encoding="utf-8") == sample_path

        # Empty text rejected with 400
        code_empty, _, raw_empty = _http_req(f"{base}/api/clipboard", method="POST", payload={"text": ""}, token=tok)
        assert code_empty == 400
        assert json.loads(raw_empty.decode("utf-8"))["ok"] is False
    finally:
        srv.close()

    # Without any Wayland socket, /api/clipboard fails honestly with 500
    empty_rt = tmp_path / "empty_run"
    empty_rt.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(empty_rt))
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    code_fail, _, raw_fail = _http_req(f"{base}/api/clipboard", method="POST", payload={"text": "/tmp"}, token=tok)
    assert code_fail == 500
    fail_body = json.loads(raw_fail.decode("utf-8"))
    assert fail_body["ok"] is False
    assert "Wayland" in fail_body["error"]
