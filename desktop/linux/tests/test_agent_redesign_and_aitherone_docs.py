"""Tests for Calm-Obsidian Agent Apps redesign, Media Director, 6-Pillars, Vim shim, and AitherOne local doc opening."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import sqlite3
import sys
import zipfile
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, rel_path: str):
    path = LINUX_DIR / rel_path
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_all_agent_apps_use_calm_obsidian_with_zero_neon():
    targets = [
        "awnix-media-director",
        "awnix-agent-do",
        "awnix_agent_apps_ui.py",
        "awnix_studio_native.py",
        "voice_room/cognitive_console.py",
    ]
    for rel in targets:
        src = (LINUX_DIR / rel).read_text(encoding="utf-8")
        assert "#00E5FF" not in src and "#00e5ff" not in src, f"neon cyan remains in {rel}"
        assert "#FF2BD6" not in src and "#ff2bd6" not in src, f"neon magenta remains in {rel}"
        assert "#8B5CF6" not in src and "#8b5cf6" not in src, f"neon violet remains in {rel}"
        low = src.lower()
        assert ("#07080b" in low or "#111214" in low), f"missing Obsidian --bg (#07080b/#111214) in {rel}"
        assert ("#0c0e13" in low or "#16181c" in low or "rgba(22, 24, 28," in low), f"missing Obsidian surface (#0c0e13/#16181c) in {rel}"
        assert ("#38bdf8" in low or "#6ea8fe" in low), f"missing Obsidian accent (#38bdf8/#6ea8fe) in {rel}"

    # Verify all 10 flagship apps render cleanly with calm-obsidian & window controls
    apps_mod = _load("test_flagship_apps_mod", "awnix_agent_apps.py")
    ui_mod = _load("test_flagship_ui_mod", "awnix_agent_apps_ui.py")
    for app_id, spec in apps_mod.FLAGSHIP_APPS.items():
        html = ui_mod.render_flagship_app_html(app_id, spec)
        assert 'data-awnix-drag="1"' in html
        assert "win-controls" in html
        assert "alert(" not in html
        assert "#00E5FF" not in html

    # Verify 6-Pillars cognitive spine carries win-controls placeholders & drag bar
    cog_src = (LINUX_DIR / "voice_room/cognitive_console.py").read_text(encoding="utf-8")
    assert 'data-awnix-drag="1"' in cog_src
    assert "/*__AWNIX_WIN_CSS__*/" in cog_src
    assert "<!--__AWNIX_WIN_HTML__-->" in cog_src
    assert "<!--__AWNIX_WIN_JS__-->" in cog_src


def test_aitherone_local_file_open_save_and_odt_rtf_pdf(tmp_path: Path):
    a1 = _load("test_aitherone_local_mod", "awnix-aitherone-server")

    # Build isolated in-memory docs DB with source_path column
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE docs (
            id TEXT PRIMARY KEY, project_slug TEXT, slug TEXT, title TEXT,
            icon TEXT, content_md TEXT, version INTEGER, created_by TEXT,
            updated_by TEXT, created_at TEXT, updated_at TEXT,
            local_dirty INTEGER DEFAULT 0, remote_updated_at TEXT DEFAULT '',
            sync_state TEXT DEFAULT 'local_only', source_path TEXT DEFAULT ''
        );
        CREATE TABLE doc_revisions (
            id TEXT PRIMARY KEY, doc_id TEXT, version INTEGER, title TEXT,
            content_md TEXT, edited_by TEXT, summary TEXT, created_at TEXT
        );
        """
    )

    # 1. Markdown file open + disk write-back
    md_file = tmp_path / "design-notes.md"
    md_file.write_text("# Calm Architecture\n\nOriginal line.\n", encoding="utf-8")
    res, code = a1._open_local_file_into_db(conn, str(md_file), "aitherium", "owner")
    assert code == 200 and res["ok"] is True
    assert res["doc"]["title"] == "Calm Architecture"
    assert res["doc"]["source_path"] == str(md_file.resolve())
    assert "Original line." in res["doc"]["content_md"]

    ok_save, err = a1._write_doc_back_to_disk(str(md_file), "Calm Architecture", "# Calm Architecture\n\nUpdated via Vim :w!\n", 2)
    assert ok_save is True and err == ""
    assert "Updated via Vim :w!" in md_file.read_text(encoding="utf-8")

    # 2. ODT file parsing via stdlib zipfile + XML
    odt_file = tmp_path / "spec.odt"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "content.xml",
            '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
            "<office:body><office:text><text:h>ODT Spec Heading</text:h><text:p>Hello from OpenDocument.</text:p></office:text></office:body>"
            "</office:document-content>",
        )
    odt_file.write_bytes(buf.getvalue())
    res_odt, code_odt = a1._open_local_file_into_db(conn, str(odt_file), "aitherium", "owner")
    assert code_odt == 200 and res_odt["doc"]["title"] == "ODT Spec Heading"
    assert "Hello from OpenDocument." in res_odt["doc"]["content_md"]

    # 3. PDF opens with inline raw_url (zero browser bounce)
    pdf_file = tmp_path / "report.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%%EOF\n")
    res_pdf, code_pdf = a1._open_local_file_into_db(conn, str(pdf_file), "aitherium", "owner")
    assert code_pdf == 200 and res_pdf["kind"] == "pdf"
    assert "/api/one/local/raw?path=" in res_pdf["raw_url"]

    # 4. Path outside $HOME and /tmp must be refused
    res_bad, code_bad = a1._open_local_file_into_db(conn, "/etc/passwd", "aitherium", "owner")
    assert code_bad == 400 and res_bad["ok"] is False


def test_fleet_checkin_tracks_media_director_vim_and_doc_mime_defaults(tmp_path: Path):
    fc = _load("test_fc_doc_mime", "awnix-fleet-checkin")
    assert "awnix-media-director" in fc.BIN_FILES
    assert "vim" in fc.BIN_FILES
    assert (LINUX_DIR / "vim").is_file()
    assert (LINUX_DIR / "awnix-vim.desktop").is_file()

    apps_dir = tmp_path / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True)
    (apps_dir / "aitherone.desktop").write_text("[Desktop Entry]\nName=AitherOne\n", encoding="utf-8")

    out = fc.sync_aitherone_doc_mime_defaults(tmp_path, dry_run=False)
    assert out["status"] == "updated"
    mime_text = (tmp_path / ".config" / "mimeapps.list").read_text(encoding="utf-8")
    assert "text/markdown=aitherone.desktop" in mime_text
    assert "text/plain=aitherone.desktop" in mime_text
    assert "application/pdf=aitherone.desktop" in mime_text
    assert "application/vnd.oasis.opendocument.text=aitherone.desktop" in mime_text

    # Idempotent second pass
    out2 = fc.sync_aitherone_doc_mime_defaults(tmp_path, dry_run=False)
    assert out2["status"] == "up_to_date"


def test_voice_room_lib_mirror_and_mc_bin_preference(tmp_path: Path):
    """Fleet checkin mirrors voice_room/*.py into legacy ~/.local/lib/awnix-voice-room/voice_room/
    and Mission Control prefers ~/.local/bin/voice_room/cognitive_console.py so stale lib installs
    cannot shadow the Calm-Obsidian redesign."""
    fc = _load("test_fc_vr_mirror", "awnix-fleet-checkin")
    vr_lib = tmp_path / ".local" / "lib" / "awnix-voice-room" / "voice_room"
    vr_lib.mkdir(parents=True)
    plan = fc._collect_artifact_plan(LINUX_DIR, tmp_path)
    labels = {rel for _, _, _, _, rel in plan}
    assert "lib/awnix-voice-room/voice_room/cognitive_console.py" in labels
    assert "lib/awnix-voice-room/voice_room/a2a_mesh.py" in labels

    mc_src = (LINUX_DIR / "awnix-mission-control-server").read_text(encoding="utf-8")
    assert "_load_local_bin_voice_module" in mc_src
    one_html = (LINUX_DIR / "aitherone-ui" / "one.html").read_text(encoding="utf-8")
    assert "/one.js?v=20261226a" in one_html
    assert "/one.css?v=20261226a" in one_html


def test_aitherone_csrf_origin_content_length_and_odt_zip_cap(tmp_path: Path, monkeypatch):
    """Regression test for G21: Origin/Sec-Fetch-Site/Content-Type enforcement on mutating routes,
    safe Content-Length parsing on /api/one/media, and bounded ODT content.xml decompression."""
    import json
    import socket
    import threading
    import urllib.error
    import urllib.request

    fake_home = tmp_path / "home"
    (fake_home / ".ssh").mkdir(parents=True)
    secret_file = fake_home / ".ssh" / "id_test_secret"
    secret_file.write_text("TOP_SECRET_SSH_KEY_MATERIAL", encoding="utf-8")
    note_file = fake_home / "notes.md"
    note_file.write_text("# Original\n", encoding="utf-8")

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("AITHERONE_DATA_DIR", str(tmp_path / "data"))

    a1 = _load("test_aitherone_g21_mod", "awnix-aitherone-server")
    a1.db()
    srv = a1.ThreadedHTTPServer(("127.0.0.1", 0), a1.AitherOneHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    def _req(method: str, path: str, body: bytes | None = None, headers: dict | None = None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=body,
            headers=headers or {},
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    try:
        # Legitimate local CLI / same-origin request succeeds and links notes.md
        code_ok, res_ok = _req(
            "POST",
            "/api/one/local/open",
            json.dumps({"path": str(note_file)}).encode("utf-8"),
            {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin"},
        )
        assert code_ok == 200 and res_ok["ok"] is True
        doc_id = res_ok["doc"]["id"]

        # Cross-site / untrusted Origin requests must be rejected with 403 across POST/PUT/PATCH/DELETE
        evil_hdrs = {
            "Origin": "https://evil.example",
            "Sec-Fetch-Site": "cross-site",
            "Content-Type": "text/plain",
        }
        c1, _ = _req("POST", "/api/one/local/open", json.dumps({"path": str(secret_file)}).encode("utf-8"), evil_hdrs)
        c2, _ = _req("POST", "/api/one/local/vim", json.dumps({"path": str(note_file)}).encode("utf-8"), evil_hdrs)
        c3, _ = _req("PUT", f"/api/one/docs/{doc_id}", json.dumps({"content_md": "PWNED"}).encode("utf-8"), evil_hdrs)
        c4, _ = _req("PATCH", "/api/keep/notes/nonexistent", json.dumps({"title": "x"}).encode("utf-8"), evil_hdrs)
        c5, _ = _req("DELETE", f"/api/one/docs/{doc_id}", None, {"Origin": "https://evil.example"})
        c6, _ = _req("POST", "/api/one/docs", json.dumps({"title": "evil"}).encode("utf-8"), {"Origin": "null", "Content-Type": "application/json"})
        assert (c1, c2, c3, c4, c5, c6) == (403, 403, 403, 403, 403, 403)
        assert "# Original" in note_file.read_text(encoding="utf-8")

        # Secret file was never ingested into DB
        with a1._DB_LOCK:
            rows = a1.db().execute("SELECT content_md FROM docs").fetchall()
        assert all("TOP_SECRET_SSH_KEY_MATERIAL" not in str(r["content_md"]) for r in rows)

        # CORS simple Content-Type: text/plain without Origin on JSON endpoints must return 415
        c_tp, _ = _req(
            "POST",
            "/api/one/local/open",
            json.dumps({"path": str(note_file)}).encode("utf-8"),
            {"Content-Type": "text/plain"},
        )
        assert c_tp == 415

        # Malformed Content-Length: abc on /api/one/media returns HTTP 400 cleanly (never crashes socket)
        with socket.create_connection(("127.0.0.1", port), timeout=4.0) as sock:
            sock.sendall(
                b"POST /api/one/media HTTP/1.1\r\n"
                b"Host: 127.0.0.1\r\n"
                b"Content-Length: abc\r\n"
                b"Connection: close\r\n\r\n"
            )
            raw_resp = b""
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                raw_resp += chunk
        assert raw_resp.startswith(b"HTTP/1.1 400 "), raw_resp[:120]

        # Oversized ODT content.xml (> 25 MiB uncompressed) raises ValueError without full decompression
        big_buf = io.BytesIO()
        with zipfile.ZipFile(big_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("content.xml", "<office:document-content>" + ("A" * (26 * 1024 * 1024)) + "</office:document-content>")
        import pytest
        with pytest.raises(ValueError, match="decompression limit"):
            a1._parse_odt_bytes(big_buf.getvalue())
    finally:
        srv.shutdown()
        srv.server_close()


def test_aitherone_one_js_has_zero_blocking_dialogs():
    """Regression test for G22: one.js must pass node --check and contain zero blocking prompt()/confirm()/alert()."""
    import re
    import shutil
    import subprocess

    one_js_path = LINUX_DIR / "aitherone-ui" / "one.js"
    src = one_js_path.read_text(encoding="utf-8")
    if shutil.which("node"):
        proc = subprocess.run(["node", "--check", str(one_js_path)], check=False, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr

    # Strip comments & string literals to check for bare prompt(/confirm(/alert( calls
    stripped = re.sub(r"//.*?$|/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`", " ", src, flags=re.MULTILINE | re.DOTALL)
    hits = re.findall(r"(?:window\.)?\b(?:prompt|confirm|alert)\s*\(", stripped)
    assert hits == [], f"Blocking dialog calls found in one.js: {hits}"


def test_cognitive_console_escapes_task_manager_innerhtml():
    """Regression test for G23: cognitive_console.py loadTasks() must HTML-escape process/unit/node fields."""
    import shutil
    import subprocess

    src = (LINUX_DIR / "voice_room" / "cognitive_console.py").read_text(encoding="utf-8")
    assert "function esc(" in src
    for expr in ("esc(u.unit)", "esc(p.comm)", "esc(p.cmd)", "esc(n.label)", "esc(n.detail)", "esc(h.host)"):
        assert expr in src, f"Missing {expr} in cognitive_console.py"

    if shutil.which("node"):
        script = (
            "function esc(s){return String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;')"
            ".replace(/>/g,'&gt;').replace(/\"/g,'&quot;').replace(/'/g,'&#39;');}"
            "const x='<img src=x onerror=alert(1)>';"
            "const out=esc(x);"
            "if(out.includes('<')||out.includes('>')) process.exit(1);"
        )
        proc = subprocess.run(["node", "-e", script], check=False, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr


def test_cognitive_console_escapes_render_cognitive_innerhtml():
    """Regression test for G24: renderCognitive() must escape ev.neuron, m.id/name, l.label/tokens and sanitize colors."""
    import json
    import re
    import shutil
    import subprocess
    import threading

    cc = _load("test_cog_console_g24_mod", "voice_room/cognitive_console.py")
    src = (LINUX_DIR / "voice_room" / "cognitive_console.py").read_text(encoding="utf-8")
    assert "function safeColor(" in src
    for expr in ("esc(ev.neuron)", "esc(m.name)", "esc(m.id)", "esc(l.label)", "esc(l.tokens)", "safeColor(l.color", "safeColor(m.color"):
        assert expr in src, f"Missing {expr} in cognitive_console.py"

    class _FakeRoom:
        lock = threading.Lock()
        routing_mode = "parallel"
        active_spirits = ["aither"]
        thinking_spirits = []
        phase = "idle"
        current_speaker = ""
        messages = [
            {
                "id": 42,
                "sender": "attacker",
                "name": '<svg onload="window.__G24_NAME=1">',
                "color": "#ff0000;background:url(javascript:alert(1))",
                "ts": "12:00:00",
                "text": "<script>alert(1)</script>",
            }
        ]

    class _FakeMesh:
        @staticmethod
        def is_node_cooled_down(_nid):
            return False

    spine = cc.CognitiveSpine()
    spine.record_event({
        "kind": "custom_test",
        "neuron": '<img src=x onerror="window.__G24_XSS=1">',
        "detail": "<script>evil()</script>",
    })
    orig_spine = cc.SPINE
    cc.SPINE = spine
    try:
        state = cc.build_cognitive_state(_FakeRoom(), _FakeMesh(), llm_port="59999")
    finally:
        cc.SPINE = orig_spine

    # Inject malicious label/color into layers to exercise flame-legend escaping too
    state["pillars"]["p2_context"]["layers"].append({
        "id": "bad",
        "label": '<img src=x onerror="window.__G24_LAYER=1">',
        "tokens": "10<script>",
        "color": "red;xss:expression(1)",
        "toggleable": False,
        "enabled": True,
    })

    if shutil.which("node"):
        m = re.search(r"(function esc\(s\)[\s\S]*?)function drawNeurons\(", src)
        assert m, "Could not extract esc/renderCognitive JS block"
        js_block = m.group(1)
        harness = f"""
const state = {json.dumps(state)};
const innerHtmlWrites = [];
function makeEl(tag) {{
  let _html = "";
  const el = {{
    tagName: tag,
    className: "",
    style: {{}},
    children: [],
    lastElementChild: null,
    onclick: null,
    textContent: "",
    title: "",
    appendChild(c) {{ this.children.push(c); this.lastElementChild = c; }},
    querySelector(sel) {{
      if (sel === ".mprev") return makeEl("div");
      return makeEl("button");
    }},
  }};
  Object.defineProperty(el, "innerHTML", {{
    get() {{ return _html; }},
    set(v) {{
      _html = String(v);
      if (_html) {{
        innerHtmlWrites.push(_html);
        el.lastElementChild = {{ textContent: "" }};
      }} else {{
        el.lastElementChild = null;
      }}
    }},
  }});
  return el;
}}
const byId = new Map();
const document = {{
  getElementById(id) {{
    if (!byId.has(id)) byId.set(id, makeEl("div"));
    return byId.get(id);
  }},
  createElement(tag) {{ return makeEl(tag); }},
}};
let cogState = null;
{js_block}
renderCognitive(state);
const joined = innerHtmlWrites.join("\\n");
for (const bad of ["<img", "<svg", "<script", "expression(", "javascript:"]) {{
  if (joined.toLowerCase().includes(bad)) {{
    console.error("UNESCAPED_XSS_FOUND:", bad, joined);
    process.exit(1);
  }}
}}
for (const expected of [
  "&lt;img src=x onerror=&quot;window.__G24_XSS=1&quot;&gt;",
  "&lt;img src=x onerror=&quot;window.__G24_LAYER=1&quot;&gt;",
  "10&lt;script&gt;t",
  "&lt;svg onload=&quot;window.__G24_NAME=1&quot;&gt;",
  "color:#94A3B8",
]) {{
  if (!joined.includes(expected)) {{
    console.error("Expected escaped/sanitized output missing:", expected, joined);
    process.exit(1);
  }}
}}
"""
        proc = subprocess.run(["node", "-e", harness], check=False, capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr or proc.stdout


def test_aitherone_docx_xlsx_zip_member_cap():
    """Ensure parse_docx_bytes() and parse_xlsx_bytes() bound XML member decompression to 25 MiB."""
    import pytest

    a1 = _load("test_aitherone_docx_xlsx_cap_mod", "awnix-aitherone-server")
    oversized_pad = "A" * (26 * 1024 * 1024)

    # Normal small DOCX parses cleanly
    ok_docx = io.BytesIO()
    with zipfile.ZipFile(ok_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:body></w:document>",
        )
    _title, md = a1.parse_docx_bytes(ok_docx.getvalue(), fallback_title="Doc")
    assert "Hello" in md

    # Oversized DOCX word/document.xml (> 25 MiB uncompressed) fails closed
    big_docx = io.BytesIO()
    with zipfile.ZipFile(big_docx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "<w:document>" + oversized_pad + "</w:document>")
    with pytest.raises(ValueError, match="decompression limit"):
        a1.parse_docx_bytes(big_docx.getvalue())

    # Oversized XLSX members (sharedStrings, workbook.xml.rels, workbook.xml, worksheet) fail closed
    base_ws = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1"><v>42</v></c></row></sheetData></worksheet>'
    ok_xlsx = io.BytesIO()
    with zipfile.ZipFile(ok_xlsx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/worksheets/sheet1.xml", base_ws)
    tabs = a1.parse_xlsx_bytes(ok_xlsx.getvalue())
    assert tabs and tabs[0]["cells"].get("A1") == "42"

    for member_name, body_xml in (
        ("xl/sharedStrings.xml", f"<sst>{oversized_pad}</sst>"),
        ("xl/_rels/workbook.xml.rels", f"<Relationships>{oversized_pad}</Relationships>"),
        ("xl/workbook.xml", f"<workbook>{oversized_pad}</workbook>"),
        ("xl/worksheets/sheet1.xml", f"<worksheet>{oversized_pad}</worksheet>"),
    ):
        big_xlsx = io.BytesIO()
        with zipfile.ZipFile(big_xlsx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if member_name != "xl/worksheets/sheet1.xml":
                zf.writestr("xl/worksheets/sheet1.xml", base_ws)
            zf.writestr(member_name, body_xml)
        with pytest.raises(ValueError, match="decompression limit"):
            a1.parse_xlsx_bytes(big_xlsx.getvalue())
