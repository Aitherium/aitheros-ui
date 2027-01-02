"""Tests for Hearth Deep Interactive App Engines, :10000 model discovery, WebApp synthesis, Refine/Revert, Legacy Stub Auto-Upgrade, and /app/<id> Runner."""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
HEARTH_BIN = LINUX_DIR / "awnix-hearth-desktop"
HEARTH_WEB_DIR = LINUX_DIR / "hearth-web"


def _load_hearth_mod(name: str = "awnix_hearth_desktop_deep_mod"):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(HEARTH_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _http_req(
    url: str,
    *,
    method: str = "GET",
    body: Dict[str, Any] | None = None,
) -> Tuple[int, str, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            ctype = str(resp.headers.get("Content-Type") or "")
            return int(resp.status), ctype, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        ctype = str(exc.headers.get("Content-Type") or "")
        return int(exc.code), ctype, exc.read().decode("utf-8", errors="replace")


def _http_json(url: str, *, method: str = "GET", body: Dict[str, Any] | None = None) -> Tuple[int, Dict[str, Any]]:
    code, _ctype, raw = _http_req(url, method=method, body=body)
    return code, json.loads(raw or "{}")


class _MockLLMServer:
    def __init__(self, handler_fn: Callable[[str, str, Dict[str, Any]], Tuple[int, Dict[str, Any]]]) -> None:
        self._fn = handler_fn
        self.calls: List[Tuple[str, str, Dict[str, Any]]] = []
        self._srv: http.server.ThreadingHTTPServer | None = None
        self._th: threading.Thread | None = None
        self.base_url = ""

    def __enter__(self) -> "_MockLLMServer":
        outer = self

        class _H(http.server.BaseHTTPRequestHandler):
            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

            def do_GET(self) -> None:
                outer.calls.append(("GET", self.path, {}))
                code, doc = outer._fn("GET", self.path, {})
                raw = json.dumps(doc).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}") if n > 0 else {}
                outer.calls.append(("POST", self.path, body))
                code, doc = outer._fn("POST", self.path, body)
                raw = json.dumps(doc).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
        port = self._srv.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._th = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._th.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()


def test_grow_all_six_new_native_engines_plus_webapp_and_standalone_runner(tmp_path: Path, monkeypatch) -> None:
    hd = _load_hearth_mod("awnix_hearth_desktop_deep_grow")
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    monkeypatch.delenv("AITHER_ROUTER_URL", raising=False)
    monkeypatch.delenv("AWZEAL_URL", raising=False)

    srv = hd.HearthLocalWebServer(
        web_dir=HEARTH_WEB_DIR,
        port=0,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
        home=tmp_path,
        on_action=lambda _argv: True,
    )
    base = srv.start().rstrip("/")
    try:
        cases = [
            ("Note", "notes", "notes"),
            ("Project Kanban", "kanban", "columns"),
            ("Pomodoro Timer", "timer", "presets"),
            ("Expense Sheet", "table", "columns"),
            ("Sketchpad", "canvas", "brush_color"),
            ("Spanish Flashcards", "flashcards", "cards"),
            ("DnD dice roller", "webapp", "html"),
        ]
        grown_ids: List[str] = []
        for prompt, expected_kind, required_key in cases:
            code, res = _http_json(
                f"{base}/api/grow",
                method="POST",
                body={"prompt": prompt, "use_llm": False},
            )
            assert code == 200, f"grow failed for {prompt!r}: {res}"
            assert res["ok"] is True
            assert res["card"]["kind"] == expected_kind, f"{prompt!r} -> {res['card']['kind']} != {expected_kind}"
            assert res["space"]["kind"] == expected_kind
            assert required_key in res["space"]
            assert res["billing"] == "$0 Sovereign Local"
            assert res["cost_usd"] == 0.0
            cid = res["card"]["id"]
            grown_ids.append(cid)

            # Every grown app serves HTTP 200 standalone interactive runner at GET /app/<id>
            acode, actype, ahtml = _http_req(f"{base}/app/{cid}", method="GET")
            assert acode == 200, f"GET /app/{cid} returned {acode}"
            assert "text/html" in actype
            assert 'data-app-id="' + cid + '"' in ahtml
            assert "sa-refine-form" in ahtml
            assert "hearthState" in ahtml

        # Verify webapp fallback HTML is a real interactive app (not a 4-line stub checklist)
        c_wa, r_wa = _http_json(f"{base}/api/spaces/dnd-dice-roller")
        assert c_wa == 200
        assert r_wa["data"]["kind"] == "webapp"
        assert "d20" in r_wa["data"]["html"] or "Polyhedral Dice" in r_wa["data"]["html"]
        assert "hearthState" in r_wa["data"]["html"]

        # Verify 404 on unknown /app/<missing>
        mcode, _mct, _mhtml = _http_req(f"{base}/app/nonexistent-app-xyz")
        assert mcode == 404

        # Verify POST /api/spaces/<id>/refine & POST /api/spaces/<id>/revert
        ref_code, ref_res = _http_json(
            f"{base}/api/spaces/note/refine",
            method="POST",
            body={"instruction": "Add a dark markdown export toolbar", "use_llm": False},
        )
        assert ref_code == 200 and ref_res["ok"] is True
        assert ref_res["data"]["kind"] == "webapp"
        assert ref_res["versions_count"] == 1
        assert "Add a dark markdown export toolbar" in ref_res["data"]["html"]

        rev_code, rev_res = _http_json(
            f"{base}/api/spaces/note/revert",
            method="POST",
            body={},
        )
        assert rev_code == 200 and rev_res["ok"] is True
        assert rev_res["data"]["kind"] == "notes"
        assert rev_res["versions_count"] == 0
        assert len(rev_res["data"]["notes"]) >= 1

        # Second revert fails cleanly with 400 when history is empty
        rev2_code, rev2_res = _http_json(f"{base}/api/spaces/note/revert", method="POST", body={})
        assert rev2_code == 400 and rev2_res["ok"] is False
    finally:
        srv.stop()


def test_local_awzeal_port_10000_model_discovery_and_llm_webapp_synthesis(tmp_path: Path, monkeypatch) -> None:
    hd = _load_hearth_mod("awnix_hearth_desktop_awzeal_10000")

    def awzeal_handler(method: str, path: str, body: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        if method == "GET" and path == "/v1/models":
            return 200, {
                "data": [
                    {"id": "aithercore-14b-omni", "aither": {"available": True, "billing": "$0 local"}},
                ]
            }
        if method == "POST" and path == "/v1/chat/completions":
            return 200, {
                "id": "cmpl-wa-1",
                "model": body.get("model"),
                "choices": [{
                    "message": {
                        "content": (
                            "```html\n<!DOCTYPE html><html><head><title>Guitar Tuner</title></head>"
                            "<body><h1>Guitar Chord Tuner</h1><button id='pluck'>Pluck E2</button>"
                            "<script>window.hearthState&&window.hearthState.save({tuned:true});</script>"
                            "</body></html>\n```"
                        )
                    }
                }],
                "usage": {"prompt_tokens": 120, "completion_tokens": 180},
            }
        return 404, {"ok": False}

    with _MockLLMServer(awzeal_handler) as z_mock:
        monkeypatch.setenv("AITHER_ROUTER_URL", "http://127.0.0.1:1")
        monkeypatch.setenv("AWZEAL_URL", z_mock.base_url)
        monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
        monkeypatch.setenv("HEARTH_LOCAL_MODEL", "aitherbits-4b")

        card = hd.infer_card_from_prompt("guitar chord tuner")
        assert card["kind"] == "webapp"

        space = hd.synthesize_custom_space("guitar chord tuner", card, allow_llm=True, home=tmp_path)
        assert space["kind"] == "webapp"
        # Proves :10000 /v1/models was queried instead of blindly sending HEARTH_LOCAL_MODEL="aitherbits-4b"!
        assert space["engine"] == "local-llm:aithercore-14b-omni"
        assert "Guitar Chord Tuner" in space["html"]
        assert "```" not in space["html"]
        model_gets = [p for m, p, _ in z_mock.calls if m == "GET" and p == "/v1/models"]
        chat_posts = [b for m, p, b in z_mock.calls if m == "POST" and p == "/v1/chat/completions"]
        assert len(model_gets) >= 1
        assert len(chat_posts) == 1
        assert chat_posts[0]["model"] == "aithercore-14b-omni"
        assert chat_posts[0]["max_tokens"] == 2600

        # Sandboxed srcdoc injects strict CSP + hearthState bridge
        srcdoc = hd.build_sandboxed_webapp_srcdoc(space["html"], {"tuned": True}, card["id"])
        assert "default-src 'none'" in srcdoc
        assert "window.hearthState=" in srcdoc
        assert "hearth:webapp:save" in srcdoc


def test_legacy_shallow_stub_note_auto_upgrades_without_touching_user_cards(tmp_path: Path) -> None:
    hd = _load_hearth_mod("awnix_hearth_desktop_legacy_upgrade")
    spaces_dir = tmp_path / "hearth-spaces"
    spaces_dir.mkdir(parents=True)

    # 1. Legacy shallow stub "Note" card (ONLY boilerplate items) auto-upgrades cleanly to real `notes` app
    stub_card = {"id": "note", "title": "Note", "kind": "lines", "prompt": "Note"}
    (spaces_dir / "note.json").write_text(
        json.dumps({
            "kind": "checklist",
            "engine": "local-structured",
            "items": [
                {"id": "i1", "text": "First step for Note", "tag": "START", "done": False},
                {"id": "i2", "text": "Capture quick items or check off inline", "tag": "LIVE", "done": False},
                {"id": "i3", "text": "Pop out into its own window anytime", "tag": "POPOUT", "done": False},
                {"id": "i4", "text": "Stored 100% locally on this PC", "tag": "LOCAL", "done": True},
            ],
        }),
        encoding="utf-8",
    )
    upgraded = hd.load_space_data(stub_card, spaces_dir)
    assert upgraded["kind"] == "notes"
    assert stub_card["kind"] == "notes"
    assert isinstance(upgraded.get("notes"), list) and len(upgraded["notes"]) >= 1
    persisted = json.loads((spaces_dir / "note.json").read_text(encoding="utf-8"))
    assert persisted["kind"] == "notes"

    # 2. A checklist card with even ONE user-added item is NEVER overwritten
    user_card = {"id": "my-note-list", "title": "My Note List", "kind": "lines", "prompt": "My Note List"}
    (spaces_dir / "my-note-list.json").write_text(
        json.dumps({
            "kind": "checklist",
            "items": [
                {"id": "u1", "text": "Buy organic strawberries before 5pm", "tag": "USER", "done": False},
                {"id": "i2", "text": "Capture quick items or check off inline", "tag": "LIVE", "done": False},
            ],
        }),
        encoding="utf-8",
    )
    preserved = hd.load_space_data(user_card, spaces_dir)
    assert preserved["kind"] == "checklist"
    assert preserved["items"][0]["text"] == "Buy organic strawberries before 5pm"


def test_standalone_app_injected_scripts_syntax_csp_sandbox_and_caret_safety(tmp_path: Path) -> None:
    """Regression test for #619: valid JS after _inject_win_controls, clean CSP, safe sandbox flags, and non-jumping Notes title."""
    import html.parser
    import shutil
    import subprocess

    hd = _load_hearth_mod("awnix_hearth_desktop_standalone_qa")
    hearth_js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")

    # Both hearth.js and awnix-hearth-desktop allow form onsubmit + local downloads inside strict no-same-origin sandbox
    assert 'setAttribute("sandbox", "allow-scripts allow-forms allow-downloads")' in hearth_js
    assert "allow-same-origin" not in hearth_js.split("renderWebAppWidget", 1)[1][:900]
    assert "form-action 'none'" in hearth_js
    assert "form-action 'none'" in hd._WEBAPP_CSP

    card = hd.infer_card_from_prompt("Note")
    data = hd.default_space_data(card)
    served = hd._inject_win_controls(hd.render_standalone_app_html(card, data))

    # Zero HTML-entity mangling inside JS CSP constant
    assert "&#x27;" not in served
    assert "default-src 'none'" in served
    assert "form-action 'none'" in served
    assert 'setAttribute("sandbox", "allow-scripts allow-forms allow-downloads")' in served
    assert "if (document.activeElement !== titleInp)" in served
    assert "renderMarkdown(cur.body" in served

    # Every <script> block in _inject_win_controls(render_standalone_app_html(...)) parses cleanly with node --check
    class _ScriptCollector(html.parser.HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self._in_script = False
            self._buf: List[str] = []
            self.scripts: List[str] = []

        def handle_starttag(self, tag: str, attrs: Any) -> None:
            if tag.lower() == "script":
                self._in_script = True
                self._buf = []

        def handle_endtag(self, tag: str) -> None:
            if tag.lower() == "script" and self._in_script:
                self._in_script = False
                self.scripts.append("".join(self._buf))

        def handle_data(self, chunk: str) -> None:
            if self._in_script:
                self._buf.append(chunk)

    parser = _ScriptCollector()
    parser.feed(served)
    assert len(parser.scripts) >= 1, "expected standalone app <script> block"
    # Win controls must NEVER be injected inside the standalone <script> block
    assert "hearth-win-controls" not in parser.scripts[0]
    assert served.count("</body>") == 1
    assert served.count("</head>") == 1

    node_bin = shutil.which("node")
    if node_bin:
        for idx, script_src in enumerate(parser.scripts):
            js_file = tmp_path / f"standalone_script_{idx}.js"
            js_file.write_text(script_src, encoding="utf-8")
            proc = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, text=True, timeout=10)
            assert proc.returncode == 0, f"Script #{idx} syntax error:\n{proc.stderr}"

