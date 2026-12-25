"""Comprehensive unit + live-mock integration tests for Core-8 Local-First Sync & Company Brain Ontology."""

from __future__ import annotations

import ast
import http.server
import importlib.machinery
import importlib.util
import json
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
SYNC_SCRIPT = LINUX_DIR / "awnix_core8_sync.py"
AITHERONE_SCRIPT = LINUX_DIR / "awnix-aitherone-server"
STRATA_SCRIPT = LINUX_DIR / "awnix-strata-server"
NEXUS_SCRIPT = LINUX_DIR / "awnix-nexus-server"
CALENDAR_SCRIPT = LINUX_DIR / "awnix_calendar_store.py"

POSIX_ONLY_MODULES = {
    "fcntl", "grp", "pwd", "termios", "tty", "pty",
    "resource", "posix", "syslog", "crypt", "spwd", "nis", "curses",
}


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Any]:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except Exception:
            body = {"raw": raw}
        return exc.code, body


def _seed_aitherone_db(db_path: Path):
    one_mod = _load_script("aitherone_seed_helper", AITHERONE_SCRIPT)
    one_mod.DATA_DIR = db_path.parent
    one_mod.DB_PATH = db_path
    one_mod._CONN = None
    conn = one_mod.db()
    ts = one_mod.now_iso()
    conn.execute(
        "INSERT OR REPLACE INTO docs (id, project_slug, slug, title, icon, content_md, version, created_by, updated_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            "doc_core8_arch",
            "aitherium",
            "core8-architecture",
            "Core-8 Architecture Spec",
            "✦",
            "# Core-8 Architecture Spec\n\nOwner: alice@aitherium.io and @vera.\n"
            "Links to [[Company Brain]] and [[AitherDrive Sync]].\n"
            "Tags: #core8 #sovereign #5FA8FF\n"
            "See ~/AitherDrive/specs/network.yaml and [checklist](docs/release-checklist.md).\n",
            2,
            "lyra",
            "vera",
            ts,
            ts,
        ),
    )
    conn.execute(
        "INSERT OR REPLACE INTO docs (id, project_slug, slug, title, icon, content_md, version, created_by, updated_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            "doc_personal_journal",
            "local",
            "personal-journal",
            "Personal Daily Notes",
            "📄",
            "# Personal Daily Notes\n\nRemember #groceries and [[Weekend Plan]].\n",
            1,
            "owner",
            "owner",
            ts,
            ts,
        ),
    )
    conn.execute(
        "INSERT OR REPLACE INTO docs (id, project_slug, slug, title, icon, content_md, version, created_by, updated_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            "doc_collision_guard",
            "aitherium",
            "user-existing",
            "User Existing Collision Doc",
            "📄",
            "# Mirrored Doc\nMust never clobber unrelated user file.\n",
            1,
            "owner",
            "owner",
            ts,
            ts,
        ),
    )
    conn.commit()
    conn.close()
    one_mod._CONN = None
    return db_path


@pytest.fixture()
def ephemeral_nexus(tmp_path: Path):
    nx_mod = _load_script("awnix_nexus_core8_test", NEXUS_SCRIPT)
    db_file = tmp_path / "nexus.db"
    srv = nx_mod.create_server(
        host="127.0.0.1",
        port=0,
        db_path=db_file,
        nexus_upstreams=[],
        retrieval_upstreams=[],
    )
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}", db_file, nx_mod
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)


@pytest.fixture()
def mock_mail_server():
    class _MailHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):
            if self.path.startswith("/mail/inbox"):
                body = json.dumps(
                    {
                        "messages": [
                            {
                                "id": "mail_core8_001",
                                "subject": "Q4 Sovereign Rollout Review",
                                "from": "bob@aitherium.io",
                                "body": "Hi @lyra, please review [[Company Brain]] and #core8 milestones in ~/AitherDrive/specs/network.yaml.",
                                "priority": "high",
                                "category": "engineering",
                                "tags": ["q4", "rollout"],
                                "timestamp": "2026-12-20T12:00:00Z",
                            }
                        ],
                        "total": 1,
                        "unread": 1,
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    class _Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = _Srv(("127.0.0.1", 0), _MailHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)


def test_cross_platform_stdlib_and_portability():
    for script in (SYNC_SCRIPT, AITHERONE_SCRIPT, STRATA_SCRIPT, NEXUS_SCRIPT, CALENDAR_SCRIPT):
        src = script.read_text(encoding="utf-8")
        assert "/home/wzns/" not in src, f"Hardcoded user path in {script.name}"
        tree = ast.parse(src)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        bad = imported & POSIX_ONLY_MODULES
        assert not bad, f"POSIX-only imports in {script.name}: {bad}"


def test_aitherone_strata_default_port_9445(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AITHER_STRATA_URL", raising=False)
    one_mod = _load_script("aitherone_default_strata_check", AITHERONE_SCRIPT)
    assert one_mod.STRATA_API_BASE == "http://127.0.0.1:9445"
    assert "8084" not in one_mod.STRATA_API_BASE

    monkeypatch.setenv("AITHER_STRATA_URL", "http://127.0.0.1:19445/")
    one_mod2 = _load_script("aitherone_override_strata_check", AITHERONE_SCRIPT)
    assert one_mod2.STRATA_API_BASE == "http://127.0.0.1:19445"


def test_aitherone_to_drive_mirror_incremental_and_non_clobbering(tmp_path: Path):
    sync_mod = _load_script("awnix_core8_sync_mirror_test", SYNC_SCRIPT)
    db_path = _seed_aitherone_db(tmp_path / "aitherone.db")
    drive_dir = tmp_path / "AitherDrive"
    state_file = tmp_path / "state" / "sync_state.json"

    # Pre-create unrelated user file at a colliding doc path + unrelated root file
    user_colliding = drive_dir / "AitherOne" / "aitherium" / "docs" / "user-existing.md"
    user_colliding.parent.mkdir(parents=True, exist_ok=True)
    user_colliding.write_text("# My Personal Unrelated User File\nDO NOT OVERWRITE!\n", encoding="utf-8")
    unrelated_root = drive_dir / "my-notes.md"
    unrelated_root.write_text("# Keep Me\n", encoding="utf-8")

    # 1. Initial mirror
    r1 = sync_mod.mirror_aitherone_to_drive(db_path=db_path, drive_dir=drive_dir, state_file=state_file)
    assert r1["ok"] is True
    assert r1["written"] == r1["total_items"]
    assert r1["by_kind"]["docs"] >= 3
    assert r1["by_kind"]["notebooks"] >= 2
    assert r1["by_kind"]["sheets"] >= 1
    assert r1["by_kind"]["slides"] >= 1

    # Unrelated user files must remain untouched!
    assert user_colliding.read_text(encoding="utf-8") == "# My Personal Unrelated User File\nDO NOT OVERWRITE!\n"
    assert unrelated_root.read_text(encoding="utf-8") == "# Keep Me\n"

    # Verify frontmatter on mirrored doc (company scope vs personal scope)
    arch_md = drive_dir / "AitherOne" / "aitherium" / "docs" / "core8-architecture.md"
    assert arch_md.is_file()
    arch_txt = arch_md.read_text(encoding="utf-8")
    assert 'id: "doc_core8_arch"' in arch_txt
    assert 'title: "Core-8 Architecture Spec"' in arch_txt
    assert 'workspace: "aitherium"' in arch_txt
    assert 'scope: "company:aitherium"' in arch_txt
    assert "sha256:" in arch_txt
    assert "updated_at:" in arch_txt

    personal_md = drive_dir / "AitherOne" / "local" / "docs" / "personal-journal.md"
    assert personal_md.is_file()
    assert 'scope: "personal"' in personal_md.read_text(encoding="utf-8")

    # Verify JSON mirror for sheets has deterministic frontmatter
    sheet_files = list((drive_dir / "AitherOne" / "aitherium" / "sheets").glob("*.json"))
    assert len(sheet_files) >= 1
    sh_obj = json.loads(sheet_files[0].read_text(encoding="utf-8"))
    for req_k in ("id", "title", "workspace", "updated_at", "sha256", "scope"):
        assert req_k in sh_obj["frontmatter"]

    # 2. Second mirror run must be an idempotent no-op (zero rewrites!)
    mtime_before = arch_md.stat().st_mtime_ns
    r2 = sync_mod.mirror_aitherone_to_drive(db_path=db_path, drive_dir=drive_dir, state_file=state_file)
    assert r2["ok"] is True
    assert r2["written"] == 0
    assert r2["unchanged"] == r1["total_items"]
    assert arch_md.stat().st_mtime_ns == mtime_before

    # 3. Updating 1 doc rewrites ONLY that 1 file
    import sqlite3
    conn = sqlite3.connect(str(db_path))
    conn.execute("UPDATE docs SET content_md = ?, version = 3 WHERE id = 'doc_core8_arch'", ("# Updated Spec v3\n",))
    conn.commit()
    conn.close()

    r3 = sync_mod.mirror_aitherone_to_drive(db_path=db_path, drive_dir=drive_dir, state_file=state_file)
    assert r3["ok"] is True
    assert r3["written"] == 1
    assert r3["unchanged"] == r1["total_items"] - 1
    assert "# Updated Spec v3" in arch_md.read_text(encoding="utf-8")


@pytest.mark.parametrize("use_awshare", [True, False])
def test_bundle_verify_tamper_and_conflict_safe_apply(tmp_path: Path, use_awshare: bool):
    sync_mod = _load_script(f"awnix_core8_sync_bundle_{use_awshare}", SYNC_SCRIPT)
    src_drive = tmp_path / "src_drive"
    out_dir = tmp_path / "bundles"
    target_dir = tmp_path / "target_drive"
    key_path = tmp_path / "keys" / "test_awseal.key"

    (src_drive / "notes").mkdir(parents=True)
    (src_drive / "notes" / "alpha.md").write_text("alpha v1\n", encoding="utf-8")
    (src_drive / "notes" / "beta.md").write_text("beta v1\n", encoding="utf-8")
    # Identical duplicate content to verify dedup accounting
    (src_drive / "notes" / "beta-copy.md").write_text("beta v1\n", encoding="utf-8")

    b1 = sync_mod.build_sync_bundle(
        src_drive,
        out_dir,
        bundle_name="snap-v1",
        seal=True,
        key_path=key_path,
        use_awshare=use_awshare,
    )
    assert b1["ok"] is True
    assert b1["file_count"] == 3
    assert b1["unique_blobs"] == 2
    assert b1["dedup_saved_bytes"] == len(b"beta v1\n")
    assert b1["zero_cloud_account"] is True
    assert b1["transport"] == "lan-mesh-first"
    assert Path(b1["manifest_path"]).is_file()
    assert Path(b1["archive_path"]).is_file()

    # Apply v1 to clean target_dir
    ap1 = sync_mod.verify_and_apply_bundle(
        Path(b1["bundle_path"]),
        target_dir,
        expected_pubkey=b1["awseal_public_key"] or None,
        use_awshare=use_awshare,
    )
    assert ap1["ok"] is True
    assert ap1["verified"] is True
    assert ap1["applied_count"] == 3
    assert ap1["conflict_count"] == 0
    assert (target_dir / "notes" / "alpha.md").read_text(encoding="utf-8") == "alpha v1\n"

    # Re-apply identical bundle -> 100% unchanged, 0 conflicts
    ap1_again = sync_mod.verify_and_apply_bundle(
        Path(b1["bundle_path"]),
        target_dir,
        use_awshare=use_awshare,
    )
    assert ap1_again["ok"] is True
    assert ap1_again["unchanged_count"] == 3
    assert ap1_again["conflict_count"] == 0

    # Local edit on alpha.md in target_dir, while beta.md remains untouched locally
    (target_dir / "notes" / "alpha.md").write_text("alpha LOCAL EDIT — MUST SURVIVE!\n", encoding="utf-8")

    # Source updates BOTH alpha.md and beta.md for v2
    (src_drive / "notes" / "alpha.md").write_text("alpha REMOTE v2\n", encoding="utf-8")
    (src_drive / "notes" / "beta.md").write_text("beta REMOTE v2\n", encoding="utf-8")

    b2 = sync_mod.build_sync_bundle(
        src_drive,
        out_dir,
        bundle_name="snap-v2",
        seal=True,
        key_path=key_path,
        use_awshare=use_awshare,
    )
    assert b2["ok"] is True

    ap2 = sync_mod.verify_and_apply_bundle(
        Path(b2["bundle_path"]),
        target_dir,
        expected_pubkey=b2["awseal_public_key"] or None,
        use_awshare=use_awshare,
    )
    assert ap2["ok"] is True
    assert ap2["verified"] is True
    # alpha.md was locally modified -> MUST NOT be overwritten; conflict sibling created!
    assert (target_dir / "notes" / "alpha.md").read_text(encoding="utf-8") == "alpha LOCAL EDIT — MUST SURVIVE!\n"
    assert ap2["conflict_count"] == 1
    conflict_rel = ap2["conflicts"][0]["conflict_path"]
    assert ".conflict-" in conflict_rel
    assert (target_dir / conflict_rel).read_text(encoding="utf-8") == "alpha REMOTE v2\n"
    # beta.md was untouched locally -> cleanly fast-forwarded to v2!
    assert (target_dir / "notes" / "beta.md").read_text(encoding="utf-8") == "beta REMOTE v2\n"
    assert "notes/beta.md" in ap2["updated"]

    # Tamper detection: corrupt archive bytes -> MUST FAIL CLOSED before touching target_dir
    tamper_dir = tmp_path / "tamper_target"
    arch_p = Path(b2["archive_path"])
    arch_p.write_bytes(arch_p.read_bytes() + b"CORRUPTED")
    bad = sync_mod.verify_and_apply_bundle(Path(b2["bundle_path"]), tamper_dir, use_awshare=use_awshare)
    assert bad["ok"] is False
    assert bad["verified"] is False
    assert "digest" in bad["error"]
    assert not tamper_dir.exists()


def test_deterministic_ontology_extraction():
    sync_mod = _load_script("awnix_core8_sync_ont", SYNC_SCRIPT)
    ont = sync_mod.extract_ontology(
        "Platform Launch Plan",
        "Lead: founder@aitherium.io with @lyra and @vera.\n"
        "Tags: #launch #core8 #00E5FF (color ignored).\n"
        "Links: [[Company Brain]] and [[Sovereign Mesh|Mesh]].\n"
        "Files: ~/AitherDrive/specs/roadmap.md and [budget](finance/q4.xlsx).",
        workspace="aitherium",
        source_pillar="docs",
        item_id="doc_launch",
        author="vera",
    )
    ent_types = {(e["type"], e["value"]) for e in ont["entities"]}
    assert ("Person", "founder@aitherium.io") in ent_types
    assert ("Person", "@lyra") in ent_types
    assert ("Person", "vera") in ent_types
    assert ("Tag", "#launch") in ent_types
    assert ("Tag", "#core8") in ent_types
    assert ("Tag", "#00e5ff") not in ent_types
    assert ("Concept", "Company Brain") in ent_types
    assert ("Concept", "Sovereign Mesh") in ent_types
    assert ("Project", "aitherium") in ent_types
    assert ("File", "~/AitherDrive/specs/roadmap.md") in ent_types
    assert ("File", "finance/q4.xlsx") in ent_types

    preds = {r["predicate"] for r in ont["relations"]}
    assert {"belongs_to_workspace", "authored_by", "mentions_person", "tagged_with", "links_to", "references_file"} <= preds


def test_full_multi_pillar_ingest_ontology_summary_and_search(
    tmp_path: Path, ephemeral_nexus, mock_mail_server
):
    nexus_base, _nexus_db, _nx_mod = ephemeral_nexus
    sync_mod = _load_script("awnix_core8_sync_ingest_test", SYNC_SCRIPT)
    cal_mod = _load_script("awnix_cal_ingest_test", CALENDAR_SCRIPT)

    aitherone_db = _seed_aitherone_db(tmp_path / "aitherone.db")
    drive_dir = tmp_path / "AitherDrive"
    cal_db = tmp_path / "calendar.sqlite"
    state_file = tmp_path / "state" / "sync_state.json"

    # Populate user files in AitherDrive (personal + company + oversized file)
    (drive_dir / "Company" / "aitherium").mkdir(parents=True)
    (drive_dir / "Company" / "aitherium" / "runbook.md").write_text(
        "# Ops Runbook\nContact ops@aitherium.io for [[Zero Wait Failover]] #ops.\n",
        encoding="utf-8",
    )
    (drive_dir / "personal-todo.txt").write_text("Buy coffee beans #personal\n", encoding="utf-8")
    (drive_dir / "too-big.txt").write_text("X" * 5000, encoding="utf-8")

    # Populate CalendarStore events + tasks
    cal_store = cal_mod.CalendarStore(cal_db)
    cal_store.create_event(
        "Core-8 Architecture Review",
        "2026-12-22",
        start_time="10:00",
        end_time="11:00",
        notes="Review [[Company Brain]] with alice@aitherium.io #core8",
    )
    cal_store.create_task("Ship Core-8 Sync", due_date="2026-12-23", priority="high", notes="#release")
    exported_cal = cal_mod.export_calendar_json(cal_db)
    assert exported_cal["ok"] is True
    assert exported_cal["count"] == 2

    # Mirror first so doc->file references exist
    m_res = sync_mod.mirror_aitherone_to_drive(db_path=aitherone_db, drive_dir=drive_dir, state_file=state_file)
    assert m_res["ok"] is True

    # Ingest all pillars into ephemeral Nexus (with size cap excluding too-big.txt)
    ing1 = sync_mod.ingest_all_to_nexus(
        aitherone_db=aitherone_db,
        drive_dir=drive_dir,
        calendar_db=cal_db,
        mail_url=mock_mail_server,
        nexus_url=nexus_base,
        state_file=state_file,
        mirrored_map=m_res["mirrored_map"],
        max_file_bytes=4096,
    )
    assert ing1["ok"] is True
    assert ing1["mail_online"] is True
    assert ing1["ingested"] == ing1["candidates"]
    assert ing1["by_pillar"]["docs"]["ingested"] >= 3
    assert ing1["by_pillar"]["files"]["ingested"] == 2  # runbook.md + personal-todo.txt (too-big.txt skipped!)
    assert ing1["by_pillar"]["calendar"]["ingested"] == 2
    assert ing1["by_pillar"]["mail"]["ingested"] == 1
    assert ing1["by_pillar"]["messenger"]["ingested"] >= 1

    # Second ingest run must be O(changed) instant no-op!
    ing2 = sync_mod.ingest_all_to_nexus(
        aitherone_db=aitherone_db,
        drive_dir=drive_dir,
        calendar_db=cal_db,
        mail_url=mock_mail_server,
        nexus_url=nexus_base,
        state_file=state_file,
        mirrored_map=m_res["mirrored_map"],
        max_file_bytes=4096,
    )
    assert ing2["ok"] is True
    assert ing2["ingested"] == 0
    assert ing2["skipped_unchanged"] == ing1["candidates"]

    # Offline AitherMail must fail-soft cleanly without crashing ingest!
    ing_offline_mail = sync_mod.ingest_all_to_nexus(
        aitherone_db=aitherone_db,
        drive_dir=drive_dir,
        calendar_db=cal_db,
        mail_url="http://127.0.0.1:1",
        nexus_url=nexus_base,
        state_file=state_file,
        mirrored_map=m_res["mirrored_map"],
        max_file_bytes=4096,
    )
    assert ing_offline_mail["ok"] is True
    assert ing_offline_mail["mail_online"] is False

    # Verify Nexus /api/health and /api/ontology/summary
    hc, hbody = _http_json(f"{nexus_base}/api/health")
    assert hc == 200 and hbody["ok"] is True

    oc, ont_sum = _http_json(f"{nexus_base}/api/ontology/summary")
    assert oc == 200 and ont_sum["ok"] is True
    assert ont_sum["entity_count"] >= 10
    assert ont_sum["relation_count"] >= 10
    assert ont_sum["fact_count"] >= 10
    for pillar in ("docs", "files", "calendar", "mail", "messenger"):
        assert ont_sum["by_pillar"][pillar] >= 1, f"Missing pillar {pillar}: {ont_sum['by_pillar']}"
    assert ont_sum["by_scope"]["personal"] >= 3
    assert ont_sum["by_scope"]["company"] >= 3
    assert "company:aitherium" in ont_sum["by_scope_label"]

    # Verify /api/search (GET + POST) and /api/search/unified return provenance across all sources!
    for query, expect_app, expect_pillar in [
        ("Architecture Spec", "aitherone", "docs"),
        ("Ops Runbook", "strata", "files"),
        ("Ship Core-8 Sync", "calendar", "calendar"),
        ("Sovereign Rollout Review", "aithermail", "mail"),
    ]:
        sc_get, res_get = _http_json(f"{nexus_base}/api/search?q={urllib.parse.quote(query)}")
        assert sc_get == 200 and res_get["ok"] is True and res_get["count"] >= 1
        top = res_get["results"][0]
        assert top["source_app"] == expect_app
        assert top["source_pillar"] == expect_pillar
        assert top["provenance"]["source_app"] == expect_app
        assert top["provenance"]["source_pillar"] == expect_pillar

        sc_uni, res_uni = _http_json(
            f"{nexus_base}/api/search/unified",
            method="POST",
            payload={"query": query, "include": ["nexus"]},
        )
        assert sc_uni == 200 and res_uni["ok"] is True and res_uni["count"] >= 1
        uni_top = res_uni["results"][0]
        assert uni_top["source_app"] == expect_app
        assert uni_top["source_pillar"] == expect_pillar
        assert uni_top["provenance"]["source_app"] == expect_app

    # Invalid scope must still be rejected fail-closed with 400
    bad_sc, _ = _http_json(
        f"{nexus_base}/api/nexus/ingest",
        method="POST",
        payload={"title": "Bad", "content": "Nope", "scope": "public-everyone"},
    )
    assert bad_sc == 400


def test_live_aitherone_and_strata_http_routes_and_bg_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ephemeral_nexus
):
    nexus_base, _nexus_db, _ = ephemeral_nexus
    drive_dir = tmp_path / "AitherDrive"
    state_dir = tmp_path / "core8_state"
    one_data_dir = tmp_path / "aitherone_data"
    one_data_dir.mkdir(parents=True)

    monkeypatch.setenv("AITHER_DRIVE_DIR", str(drive_dir))
    monkeypatch.setenv("AITHER_CORE8_STATE_DIR", str(state_dir))
    monkeypatch.setenv("AITHER_NEXUS_URL", nexus_base)
    monkeypatch.setenv("AITHERMAIL_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AITHERONE_DATA_DIR", str(one_data_dir))
    monkeypatch.setenv("AITHERONE_ENABLE_AUTO_SYNC", "1")
    monkeypatch.delenv("AITHER_STRATA_URL", raising=False)

    # Start ephemeral AitherStrata (:9445 equivalent)
    st_mod = _load_script("awnix_strata_core8_live", STRATA_SCRIPT)
    st_srv = st_mod.ThreadingHTTPServer(("127.0.0.1", 0), st_mod.StrataHandler)
    st_port = st_srv.server_address[1]
    st_base = f"http://127.0.0.1:{st_port}"
    st_thread = threading.Thread(target=st_srv.serve_forever, daemon=True)
    st_thread.start()

    # Start ephemeral AitherOne (:8224 equivalent)
    one_mod = _load_script("awnix_aitherone_core8_live", AITHERONE_SCRIPT)
    one_mod.DATA_DIR = one_data_dir
    one_mod.DB_PATH = one_data_dir / "aitherone.db"
    one_mod._CONN = None
    one_mod.db()
    one_srv = one_mod.ThreadedHTTPServer(("127.0.0.1", 0), one_mod.AitherOneHandler)
    one_port = one_srv.server_address[1]
    one_base = f"http://127.0.0.1:{one_port}"
    one_thread = threading.Thread(target=one_srv.serve_forever, daemon=True)
    one_thread.start()

    try:
        # 1. AitherOne /api/health returns 200 with fixed default strata_base (:9445)
        c_h, b_h = _http_json(f"{one_base}/api/health")
        assert c_h == 200 and b_h["ok"] is True
        assert b_h["strata_base"] == "http://127.0.0.1:9445"

        # 2. AitherOne /api/sync/status & POST /api/sync/run
        c_ss, b_ss = _http_json(f"{one_base}/api/sync/status")
        assert c_ss == 200 and b_ss["ok"] is True

        c_run, b_run = _http_json(
            f"{one_base}/api/sync/run",
            method="POST",
            payload={"drive_dir": str(drive_dir), "state_dir": str(state_dir), "nexus_url": nexus_base},
        )
        assert c_run == 200 and b_run["ok"] is True
        assert b_run["mirror"]["total_items"] >= 1
        assert b_run["ingest"]["ingested"] >= 1

        # 3. Create a doc via POST /api/one/docs -> async background sync mirrors & ingests!
        c_doc, b_doc = _http_json(
            f"{one_base}/api/one/docs",
            method="POST",
            payload={
                "project": "aitherium",
                "title": "Background Hook Proof",
                "content_md": "# Background Hook Proof\nSynced automatically for [[Core8 Hook]] #autosync\n",
            },
        )
        assert c_doc == 201 and b_doc["ok"] is True
        doc_slug = b_doc["doc"]["slug"]
        expected_mirror = drive_dir / "AitherOne" / "aitherium" / "docs" / f"{doc_slug}.md"
        deadline = time.time() + 5.0
        while time.time() < deadline and not expected_mirror.is_file():
            time.sleep(0.1)
        assert expected_mirror.is_file(), "Background sync hook did not mirror new doc"

        # 4. AitherStrata /api/health, pinned AitherDrive in /api/ls, /api/sync/status, POST /api/sync/bundle
        monkeypatch.setenv("AWNIX_STRATA_ROOT", str(tmp_path))
        st_auth = {"Authorization": f"Bearer {st_mod.SESSION_TOKEN}"}

        c_sh, b_sh = _http_json(f"{st_base}/api/health")
        assert c_sh == 200 and b_sh["ok"] is True

        c_ls, b_ls = _http_json(f"{st_base}/api/ls?path={urllib.parse.quote(str(drive_dir))}", headers=st_auth)
        assert c_ls == 200 and b_ls["ok"] is True
        assert any(pl["label"] == "AitherDrive" and pl.get("pinned") is True for pl in b_ls["places"])

        c_st, b_st = _http_json(f"{st_base}/api/sync/status?state_dir={urllib.parse.quote(str(state_dir))}", headers=st_auth)
        assert c_st == 200 and b_st["ok"] is True
        assert b_st["file_count"] >= 1
        assert b_st["pinned_drive_root"] == str(drive_dir)

        bundle_out = tmp_path / "strata_bundles"
        c_bn, b_bn = _http_json(
            f"{st_base}/api/sync/bundle",
            method="POST",
            payload={"drive_dir": str(drive_dir), "out_dir": str(bundle_out), "bundle_name": "strata-live"},
            headers=st_auth,
        )
        assert c_bn == 200 and b_bn["ok"] is True
        assert Path(b_bn["manifest_path"]).is_file()
        assert Path(b_bn["archive_path"]).is_file()

        c_obj, b_obj = _http_json(f"{st_base}/api/objects?workspace=aitherium", headers=st_auth)
        assert c_obj == 200 and b_obj["ok"] is True and len(b_obj["objects"]) >= 1
    finally:
        one_srv.shutdown()
        one_srv.server_close()
        st_srv.shutdown()
        st_srv.server_close()
        one_thread.join(timeout=2.0)
        st_thread.join(timeout=2.0)


def test_cli_subcommands_end_to_end(tmp_path: Path, ephemeral_nexus):
    nexus_base, _, _ = ephemeral_nexus
    db_path = _seed_aitherone_db(tmp_path / "aitherone.db")
    drive_dir = tmp_path / "AitherDrive"
    state_dir = tmp_path / "state"
    out_dir = tmp_path / "bundles"

    common = [
        "--drive-dir", str(drive_dir),
        "--aitherone-db", str(db_path),
        "--calendar-db", str(tmp_path / "cal.sqlite"),
        "--state-dir", str(state_dir),
        "--nexus-url", nexus_base,
        "--mail-url", "http://127.0.0.1:1",
        "--json",
    ]
    for subcmd, extra in [
        ("status", []),
        ("mirror", []),
        ("ingest", []),
        ("bundle", ["--out-dir", str(out_dir), "--name", "cli-test"]),
        ("sync-all", []),
    ]:
        proc = subprocess.run(
            [sys.executable, str(SYNC_SCRIPT), subcmd, *common, *extra],
            capture_output=True,
            text=True,
            timeout=25,
        )
        assert proc.returncode == 0, f"CLI {subcmd} failed: {proc.stderr}\n{proc.stdout}"
        data = json.loads(proc.stdout)
        assert data["ok"] is True
