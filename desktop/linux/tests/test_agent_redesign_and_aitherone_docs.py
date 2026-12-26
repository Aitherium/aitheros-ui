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
        assert "#111214" in src, f"missing Calm-Obsidian --bg #111214 in {rel}"
        assert ("#16181c" in src or "rgba(22, 24, 28," in src), f"missing Calm-Obsidian surface #16181c in {rel}"
        assert "#6ea8fe" in src, f"missing Calm-Obsidian accent #6ea8fe in {rel}"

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
