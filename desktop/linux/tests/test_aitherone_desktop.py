"""Targeted pytest suite for Unified AitherOne Desktop Workspace (:8224)."""

from __future__ import annotations

import base64
import http.server
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import socketserver
import sqlite3
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = LINUX_DIR / "awnix-aitherone-server"
LAUNCHER_SCRIPT = LINUX_DIR / "awnix-aitherone"
DESKTOP_FILE = LINUX_DIR / "aitherone.desktop"


def _load_server_module(name: str = "awnix_aitherone_server_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(SERVER_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class _MockUpstreamHandler(http.server.BaseHTTPRequestHandler):
    recorded: List[Tuple[str, str, Dict[str, str], Dict[str, Any]]] = []

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send_json(self, obj: Any, status: int = 200) -> None:
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        self.__class__.recorded.append(("GET", self.path, dict(self.headers), {}))
        if self.path == "/v1/fusion/presets":
            self._send_json({
                "presets": [
                    {"id": "sovereign", "label": "Sovereign $0", "est_cost_per_task_usd": 0.0, "tier0_fast_model": "aitherzeal-35b"},
                    {"id": "balanced", "label": "Balanced", "est_cost_per_task_usd": 0.35, "tier0_fast_model": "aitherzeal-35b"},
                    {"id": "max", "label": "Max", "est_cost_per_task_usd": 1.5, "tier0_fast_model": "aitherzeal-35b"},
                ],
                "benchmarks": {"copilot_fusion_usd_per_task": 4.13},
            })
            return
        if self.path == "/v1/fusion/usage":
            self._send_json({
                "runs": 7,
                "spend_usd": 0.35,
                "saved_vs_copilot_usd": 28.56,
                "ignis_pass_rate": 100.0,
                "tier_tokens": {"tier0_local": 12000, "local_share_pct": 94.5},
            })
            return
        if self.path == "/api/me/workspaces":
            self._send_json({
                "workspaces": [
                    {"id": "ws_aitherium", "name": "Aitherium HQ", "slug": "aitherium"},
                ]
            })
            return
        if self.path.startswith("/api/objects"):
            self._send_json({
                "objects": [
                    {"key": "ws_aitherium/spec.md", "name": "spec.md", "size": 128},
                ]
            })
            return
        self._send_json({"ok": False}, 404)

    def do_POST(self) -> None:
        ln = int(self.headers.get("Content-Length") or "0")
        body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
        self.__class__.recorded.append(("POST", self.path, dict(self.headers), body))
        if self.path == "/v1/fusion/run":
            self._send_json({
                "ok": True,
                "preset": body.get("preset", "sovereign"),
                "neurons_fired": 6,
                "ignis_passed": True,
                "crystallized": True,
                "saved_vs_copilot_usd": 4.13,
                "summary": f"Built via mock Fusion: {body.get('prompt', '')}",
            })
            return
        if self.path == "/chat":
            self._send_json({
                "reply": f"Persistent awsh-agent reply for {body.get('session_id')}: {body.get('message')}",
                "tool_calls": ["recall"],
            })
            return
        if self.path == "/api/studio/generate":
            self._send_json({
                "ok": True,
                "asset_id": "iris_asset_42",
                "url": "https://127.0.0.1:8786/assets/iris_asset_42.png",
                "prompt": body.get("prompt", ""),
            })
            return
        self._send_json({"ok": False}, 404)


class _ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _http_json(url: str, method: str = "GET", payload: Dict[str, Any] | None = None) -> Tuple[int, Dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


@pytest.fixture()
def aitherone_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _MockUpstreamHandler.recorded = []
    upstream = _ThreadedServer(("127.0.0.1", 0), _MockUpstreamHandler)
    up_port = upstream.server_address[1]
    up_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    up_thread.start()

    # Fake HOME with ~/.aither/daemon-token + Documents sample file
    fake_home = tmp_path / "home"
    (fake_home / ".aither").mkdir(parents=True)
    (fake_home / ".aither" / "daemon-token").write_text("tok_test_daemon_123\n", encoding="utf-8")
    (fake_home / "Documents").mkdir(parents=True)
    (fake_home / "Documents" / "notes.md").write_text("# Sample Note\nHello AitherOne\n", encoding="utf-8")

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("AITHERONE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("AITHER_FUSION_BASE", f"http://127.0.0.1:{up_port}")
    monkeypatch.setenv("AWNIX_AGENT_URL", f"http://127.0.0.1:{up_port}/chat")
    monkeypatch.setenv("AITHER_VEIL_URL", f"http://127.0.0.1:{up_port}")
    monkeypatch.setenv("AITHER_STRATA_URL", f"http://127.0.0.1:{up_port}")
    monkeypatch.setenv("AITHER_IRIS_URL", f"http://127.0.0.1:{up_port}")

    mod = _load_server_module(f"aitherone_mod_{up_port}")
    mod.db()

    srv = mod.ThreadedHTTPServer(("127.0.0.1", 0), mod.AitherOneHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        yield f"http://127.0.0.1:{port}", mod, up_port, fake_home
    finally:
        srv.shutdown()
        srv.server_close()
        upstream.shutdown()
        upstream.server_close()


def test_health_and_html_markers(aitherone_env):
    base, _mod, _up_port, _home = aitherone_env
    code, health = _http_json(f"{base}/health")
    assert code == 200
    assert health["ok"] is True
    assert health["version"] == "unified-v2"
    assert ":10000" not in health["agent_url"]

    with urllib.request.urlopen(f"{base}/", timeout=5) as resp:
        assert resp.status == 200
        body = resp.read().decode("utf-8")
    assert "one.js" in body and "/local-bridge.js" in body and "AitherOne" in body

    with urllib.request.urlopen(f"{base}/spine", timeout=5) as resp:
        assert resp.status == 200
        spine_body = resp.read().decode("utf-8")
    assert 'data-aitherone-desktop="unified-v2"' in spine_body
    assert "#07080B" in spine_body and "#0C0E13" in spine_body
    assert "Build with Fusion" in spine_body
    assert "Company Room" in spine_body
    assert "Aither Chat" in spine_body
    assert "data-tab=\"brain\"" in spine_body
    assert "data-tab=\"roadmap\"" in spine_body
    assert "data-tab=\"canvas\"" in spine_body
    assert "data-tab=\"docs\"" in spine_body
    assert "data-tab=\"sheets\"" in spine_body
    assert "data-tab=\"slides\"" in spine_body


def test_fusion_presets_usage_and_run_proxy(aitherone_env):
    base, _mod, _up_port, _home = aitherone_env

    code, presets = _http_json(f"{base}/api/fusion/presets")
    assert code == 200
    assert presets["ok"] is True
    assert presets["source"] == "live"
    assert [p["id"] for p in presets["presets"]] == ["sovereign", "balanced", "max"]

    code, usage = _http_json(f"{base}/api/fusion/usage")
    assert code == 200
    assert usage["ok"] is True
    assert usage["source"] == "live"
    assert usage["runs"] == 7
    assert usage["saved_vs_copilot_usd"] == 28.56

    code, bad = _http_json(f"{base}/api/fusion/run", method="POST", payload={"preset": "sovereign"})
    assert code == 400
    assert bad["ok"] is False

    code, run = _http_json(
        f"{base}/api/fusion/run",
        method="POST",
        payload={"prompt": "Build unified Roadmap tab", "preset": "Sovereign $0", "roadmap_item_id": "rm_unified_desktop"},
    )
    assert code == 200
    assert run["ok"] is True
    assert run["source"] == "live"
    assert run["preset"] == "sovereign"
    assert run["neurons_fired"] == 6
    assert run["ignis_passed"] is True
    assert run["crystallized"] is True
    assert run["saved_vs_copilot_usd"] == 4.13

    code, rm = _http_json(f"{base}/api/one/roadmap?project=aitherium")
    assert code == 200
    assert len(rm["runs"]) >= 1
    assert rm["runs"][0]["neurons_fired"] == 6


def test_fusion_graceful_offline_fallback(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, _mod, _up_port, _home = aitherone_env
    # Point to an unused loopback port so Fusion proxy hits connection refused
    monkeypatch.setenv("AITHER_FUSION_BASE", "http://127.0.0.1:1")

    code, presets = _http_json(f"{base}/api/fusion/presets")
    assert code == 200
    assert presets["ok"] is True
    assert presets["offline"] is True
    assert presets["source"] == "fallback"
    assert len(presets["presets"]) == 3

    code, usage = _http_json(f"{base}/api/fusion/usage")
    assert code == 200
    assert usage["ok"] is True
    assert usage["offline"] is True

    code, run = _http_json(f"{base}/api/fusion/run", method="POST", payload={"prompt": "Offline test", "preset": "balanced"})
    assert code == 200
    assert run["ok"] is True
    assert run["offline"] is True
    assert run["preset"] == "balanced"
    assert "saved_vs_copilot_usd" in run


def test_persistent_aither_chat_and_no_10000(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, mod, _up_port, _home = aitherone_env

    code, res = _http_json(
        f"{base}/api/chat",
        method="POST",
        payload={"spirit": "aither", "message": "Check status", "session_id": "aitherone-desktop"},
    )
    assert code == 200
    assert res["ok"] is True
    assert "aitherone-desktop" in res["reply"]
    chat_reqs = [r for r in _MockUpstreamHandler.recorded if r[1] == "/chat"]
    assert len(chat_reqs) == 1
    headers_lower = {k.lower(): v for k, v in chat_reqs[0][2].items()}
    assert headers_lower.get("x-aither-local-token") == "tok_test_daemon_123"

    # Guard: even if env tries stateless :10000, resolver forces :10001/chat
    monkeypatch.setenv("AWNIX_AGENT_URL", "http://127.0.0.1:10000/v1/chat/completions")
    assert mod._resolve_agent_url() == "http://127.0.0.1:10001/chat"


def test_canvas_relay_and_office_preserved(aitherone_env):
    base, _mod, _up_port, fake_home = aitherone_env

    code, files = _http_json(f"{base}/api/canvas/files")
    assert code == 200
    assert files["ok"] is True
    assert any(e["name"] == "notes.md" for e in files["entries"])

    code, chs = _http_json(f"{base}/api/relay/channels")
    assert code == 200
    assert any(c["name"] == "#company-room" for c in chs["channels"])

    code, posted = _http_json(f"{base}/api/relay/messages", method="POST", payload={"channel": "#company-room", "body": "Ship AitherOne v2"})
    assert code == 201
    assert posted["ok"] is True

    code, sheet = _http_json(f"{base}/api/one/sheets/sheet_local_kpis")
    assert code == 200
    assert sheet["sheet"]["evaluated"]["C7"] == 12
    assert sheet["sheet"]["evaluated"]["F9"] == "On Track"


def test_portability_and_desktop_mime_types():
    for path in (SERVER_SCRIPT, LAUNCHER_SCRIPT, DESKTOP_FILE):
        text = path.read_text(encoding="utf-8")
        assert "/home/wzns/" not in text, f"Hardcoded /home/wzns/ found in {path.name}"

    desktop_txt = DESKTOP_FILE.read_text(encoding="utf-8")
    for mime in (
        "text/markdown",
        "text/csv",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ):
        assert mime in desktop_txt
    assert "Unified AitherOne Desktop Workspace" in desktop_txt


def test_agents_workspaces_strata_and_artcraft(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, mod, _up_port, fake_home = aitherone_env

    # 1. All Agents roster (9 agents strictly routed to :10001/chat)
    code, ag = _http_json(f"{base}/api/agents")
    assert code == 200
    assert ag["ok"] is True
    names = [a["name"] for a in ag["agents"]]
    for expected in ("Aither", "Demiurge", "Atlas", "Lyra", "Iris", "Vera", "Hera", "Ignis", "Athena"):
        assert expected in names

    # 2. Workspaces (Veil live + local creation + fallback)
    code, ws = _http_json(f"{base}/api/workspaces")
    assert code == 200
    assert ws["ok"] is True
    assert ws["source"] == "veil"
    assert any(w["id"] == "ws_aitherium" for w in ws["workspaces"])
    assert any(w["id"] == "ws_default" for w in ws["workspaces"])

    code, created = _http_json(f"{base}/api/workspaces", method="POST", payload={"name": "Field Ops"})
    assert code == 201
    assert created["workspace"]["id"] == "field-ops"
    assert (fake_home / "AitherOne" / "workspaces" / "field-ops").is_dir()

    # Verify X-Aither-Workspace header is forwarded to Fusion
    req = urllib.request.Request(f"{base}/api/fusion/usage", headers={"X-Aither-Workspace": "ws_aitherium"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 200
    usage_reqs = [r for r in _MockUpstreamHandler.recorded if r[1] == "/v1/fusion/usage"]
    assert any({k.lower(): v for k, v in r[2].items()}.get("x-aither-workspace") == "ws_aitherium" for r in usage_reqs)

    # 3. Strata (live + offline local ~/AitherOne/strata fallback + save)
    code, st_live = _http_json(f"{base}/api/strata/objects?workspace=ws_aitherium")
    assert code == 200
    assert st_live["source"] == "live"
    assert st_live["objects"][0]["name"] == "spec.md"

    code, saved = _http_json(
        f"{base}/api/strata/objects",
        method="POST",
        payload={"name": "brief.md", "content": "# Sovereign Brief\n", "workspace": "ws_aitherium"},
    )
    assert code == 201
    assert (fake_home / "AitherOne" / "strata" / "ws-aitherium" / "brief.md").is_file()

    monkeypatch.setenv("AITHER_STRATA_URL", "http://127.0.0.1:1")
    code, st_fb = _http_json(f"{base}/api/strata/objects?workspace=ws_aitherium")
    assert code == 200
    assert st_fb["offline"] is True
    assert any(o["name"] == "brief.md" for o in st_fb["objects"])

    # 4. ArtCraft (consolidated aitheros-iris :8786/api/studio/generate + never :8200 + offline SVG fallback)
    code, art_live = _http_json(
        f"{base}/api/artcraft/generate",
        method="POST",
        payload={"prompt": "Obsidian architecture diagram", "target": "slide", "workspace_id": "ws_aitherium"},
    )
    assert code == 200
    assert art_live["ok"] is True
    assert art_live["source"] == "iris-live"
    assert art_live["asset_id"] == "iris_asset_42"

    # Guard: retired mediaforge:8200 is refused and normalized to :8786
    monkeypatch.setenv("AITHER_IRIS_URL", "http://127.0.0.1:8200")
    assert mod._resolve_iris_url() == "https://127.0.0.1:8786"

    monkeypatch.setenv("AITHER_IRIS_URL", "http://127.0.0.1:1")
    code, art_fb = _http_json(
        f"{base}/api/artcraft/generate",
        method="POST",
        payload={"prompt": "Offline slide visual", "target": "doc", "workspace_id": "ws_aitherium"},
    )
    assert code == 200
    assert art_fb["ok"] is True
    assert art_fb["offline"] is True
    assert "<svg" in art_fb["svg"]
    assert Path(art_fb["path"]).is_file()


def test_expanded_formula_engine_and_multi_sheet_tabs(aitherone_env):
    base, _mod, _up_port, _home = aitherone_env
    cells_tab1 = {
        "A1": "Item", "B1": "Team", "C1": "Score",
        "A2": "Alpha", "B2": "Vera", "C2": "10",
        "A3": "Beta", "B3": "Lyra", "C3": "25",
        "A4": "Gamma", "B4": "Vera", "C4": "40",
        "A5": "Delta", "B5": "Hera", "C5": "15",
        "E1": '=SUMIF(B2:B5,"Vera",C2:C5)',
        "E2": '=COUNTIF(C2:C5,">=20")',
        "E3": "=COUNTA(A1:A5)",
        "E4": "=MEDIAN(C2:C5)",
        "E5": "=PRODUCT(2,3,4)",
        "E6": "=POWER(2,5)",
        "E7": "=SQRT(81)",
        "E8": "=IFERROR(10/0,99)",
        "E9": '=IF(AND(C2>5,OR(C3=25,C4=0),NOT(FALSE)),"PASS","FAIL")',
        "E10": '=CONCAT(UPPER(TRIM("  hello   world  ")),"!",LEN("abc"))',
        "E11": '=LOWER(LEFT("AITHER",3)) & "-" & RIGHT("OBSIDIAN",4)',
        "E12": "=TODAY()",
        "E13": '=VLOOKUP("Gamma",A2:C5,3,FALSE)',
        "E14": '=INDEX(C2:C5,MATCH("Lyra",B2:B5,0))',
        "E15": '=IFERROR(VLOOKUP("Missing",A2:C5,2,FALSE),"NOT_FOUND")',
    }
    cells_tab2 = {"A1": "100", "A2": "250", "A3": "=SUM(A1:A2)"}

    code, created = _http_json(
        f"{base}/api/one/sheets",
        method="POST",
        payload={
            "project": "aitherium",
            "title": "Parity Workbook",
            "tabs": [
                {"id": "tab_1", "name": "KPIs", "rows": 20, "cols": 8, "cells": cells_tab1},
                {"id": "tab_2", "name": "Summary", "rows": 10, "cols": 6, "cells": cells_tab2},
            ],
        },
    )
    assert code == 201
    sh = created["sheet"]
    ev = sh["evaluated"]
    assert ev["E1"] == 50
    assert ev["E2"] == 2
    assert ev["E3"] == 5
    assert ev["E4"] == 20
    assert ev["E5"] == 24
    assert ev["E6"] == 32
    assert ev["E7"] == 9
    assert ev["E8"] == 99
    assert ev["E9"] == "PASS"
    assert ev["E10"] == "HELLO WORLD!3"
    assert ev["E11"] == "ait-DIAN"
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", str(ev["E12"]))
    assert ev["E13"] == 40
    assert ev["E14"] == 25
    assert ev["E15"] == "NOT_FOUND"
    # Multi-sheet tab 2 evaluated independently & top-level backward-compat matches tab 0
    assert sh["tab_count"] == 2
    assert len(sh["tabs"]) == 2
    assert sh["tabs"][1]["name"] == "Summary"
    assert sh["tabs"][1]["evaluated"]["A3"] == 350
    assert sh["local_dirty"] == 1
    assert sh["sync_state"] == "local_only"


def test_native_ooxml_export_import_and_media(aitherone_env):
    base, _mod, _up_port, _home = aitherone_env

    # 1. Native .docx export (PK\x03\x04) + round-trip import
    md_src = (
        "# Architecture Brief\n\n"
        "## Overview\n\n"
        "This has **bold** and `code` spans.\n\n"
        "- First item\n"
        "- Second item\n\n"
        "| Track | Owner |\n"
        "| --- | --- |\n"
        "| Engineering | Vera |\n"
    )
    code, created_doc = _http_json(
        f"{base}/api/one/docs",
        method="POST",
        payload={"project": "aitherium", "title": "Architecture Brief", "content_md": md_src},
    )
    assert code == 201
    doc_id = created_doc["doc"]["id"]

    with urllib.request.urlopen(f"{base}/api/one/docs/{doc_id}/export/docx", timeout=5) as resp:
        assert resp.status == 200
        assert "wordprocessingml.document" in resp.headers.get("Content-Type", "")
        docx_bytes = resp.read()
    assert docx_bytes[:4] == b"PK\x03\x04"
    with zipfile.ZipFile(io.BytesIO(docx_bytes)) as zf:
        names = set(zf.namelist())
        assert "[Content_Types].xml" in names
        assert "word/document.xml" in names
        assert "word/styles.xml" in names

    # Round-trip import .docx
    req = urllib.request.Request(
        f"{base}/api/one/docs/import/docx?project=aitherium&filename=arch.docx",
        data=docx_bytes,
        headers={"Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 201
        imported_doc = json.loads(resp.read().decode("utf-8"))
    assert imported_doc["ok"] is True
    assert imported_doc["doc"]["title"] == "Architecture Brief"
    assert "## Overview" in imported_doc["doc"]["content_md"]
    assert "First item" in imported_doc["doc"]["content_md"]
    assert "Engineering" in imported_doc["doc"]["content_md"]

    # 2. Native multi-tab .xlsx export (PK\x03\x04) + round-trip import
    code, created_sh = _http_json(
        f"{base}/api/one/sheets",
        method="POST",
        payload={
            "project": "aitherium",
            "title": "Revenue Model",
            "tabs": [
                {"id": "t1", "name": "Inputs", "rows": 16, "cols": 8, "cells": {"A1": "Units", "B1": "12", "B2": "=B1*3"}},
                {"id": "t2", "name": "Notes", "rows": 16, "cols": 8, "cells": {"A1": "Sovereign Plan"}},
            ],
        },
    )
    assert code == 201
    sh_id = created_sh["sheet"]["id"]

    with urllib.request.urlopen(f"{base}/api/one/sheets/{sh_id}/export/xlsx", timeout=5) as resp:
        assert resp.status == 200
        assert "spreadsheetml.sheet" in resp.headers.get("Content-Type", "")
        xlsx_bytes = resp.read()
    assert xlsx_bytes[:4] == b"PK\x03\x04"
    with zipfile.ZipFile(io.BytesIO(xlsx_bytes)) as zf:
        names = set(zf.namelist())
        assert "xl/workbook.xml" in names
        assert "xl/sharedStrings.xml" in names
        assert "xl/worksheets/sheet1.xml" in names
        assert "xl/worksheets/sheet2.xml" in names

    # Round-trip import .xlsx
    req = urllib.request.Request(
        f"{base}/api/one/sheets/import/xlsx?project=aitherium&filename=rev.xlsx",
        data=xlsx_bytes,
        headers={"Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=5) as resp:
        assert resp.status == 201
        imported_sh = json.loads(resp.read().decode("utf-8"))
    assert imported_sh["ok"] is True
    assert imported_sh["sheet"]["tab_count"] == 2
    assert imported_sh["sheet"]["tabs"][0]["name"] == "Inputs"
    assert imported_sh["sheet"]["tabs"][0]["cells"]["B2"] == "=B1*3"
    assert imported_sh["sheet"]["tabs"][0]["evaluated"]["B2"] == 36
    assert imported_sh["sheet"]["tabs"][1]["name"] == "Notes"
    assert imported_sh["sheet"]["tabs"][1]["cells"]["A1"] == "Sovereign Plan"

    # 3. Native .pptx export (PK\x03\x04)
    with urllib.request.urlopen(f"{base}/api/one/slides/deck_local_aitherium/export/pptx", timeout=5) as resp:
        assert resp.status == 200
        assert "presentationml.presentation" in resp.headers.get("Content-Type", "")
        pptx_bytes = resp.read()
    assert pptx_bytes[:4] == b"PK\x03\x04"
    with zipfile.ZipFile(io.BytesIO(pptx_bytes)) as zf:
        names = set(zf.namelist())
        assert "ppt/presentation.xml" in names
        assert "ppt/slides/slide1.xml" in names
        assert "ppt/slides/slide2.xml" in names
        assert "ppt/slideLayouts/slideLayout1.xml" in names
        assert "ppt/slideMasters/slideMaster1.xml" in names
        assert "ppt/notesSlides/notesSlide1.xml" in names

    # 4. Local /api/one/media upload/serve & validation
    png_1x1 = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    code, med = _http_json(
        f"{base}/api/one/media?project=aitherium",
        method="POST",
        payload={"filename": "dot.png", "content_type": "image/png", "data_b64": base64.b64encode(png_1x1).decode("ascii")},
    )
    assert code == 201
    assert med["ok"] is True
    with urllib.request.urlopen(f"{base}{med['url']}", timeout=5) as resp:
        assert resp.status == 200
        assert resp.headers.get("Content-Type") == "image/png"
        assert "immutable" in resp.headers.get("Cache-Control", "")
        assert resp.read() == png_1x1

    # Reject disallowed MIME and >750KB oversize
    code_bad, _ = _http_json(
        f"{base}/api/one/media",
        method="POST",
        payload={"filename": "x.html", "content_type": "text/html", "data_b64": base64.b64encode(b"<script>").decode("ascii")},
    )
    assert code_bad == 400
    code_big, _ = _http_json(
        f"{base}/api/one/media",
        method="POST",
        payload={"filename": "huge.png", "content_type": "image/png", "data_b64": base64.b64encode(b"\x89PNG" + b"0" * (760 * 1024)).decode("ascii")},
    )
    assert code_big == 413


def test_bidirectional_sync_conflict_preservation_and_auth_prompt(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, _mod, _up_port, fake_home = aitherone_env

    remote_state: Dict[str, Any] = {
        "docs": {
            "doc_remote_1": {
                "id": "doc_remote_1",
                "slug": "shared-spec",
                "title": "Shared Spec",
                "icon": "📄",
                "content_md": "# Shared Spec\nRemote v1",
                "version": 1,
                "created_by": "vera",
                "updated_by": "vera",
                "created_at": "2026-12-07T10:00:00Z",
                "updated_at": "2026-12-07T10:00:00Z",
            }
        },
        "sheets": {},
        "slides": {},
        "notebooks": {},
        "databases": {},
        "pushed_requests": [],
    }

    class _MockOpenAW(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, obj: Any, status: int = 200) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            p = self.path.split("?", 1)[0]
            if p == "/api/one/docs":
                self._send_json({"ok": True, "docs": list(remote_state["docs"].values())}); return
            if p == "/api/one/sheets":
                self._send_json({"ok": True, "sheets": list(remote_state["sheets"].values())}); return
            if p == "/api/one/slides":
                self._send_json({"ok": True, "decks": list(remote_state["slides"].values())}); return
            if p == "/api/one/notebooks":
                self._send_json({"ok": True, "notebooks": list(remote_state["notebooks"].values())}); return
            if p == "/api/one/databases":
                self._send_json({"ok": True, "databases": list(remote_state["databases"].values())}); return
            self._send_json({"ok": False}, 404)

        def do_POST(self) -> None:
            auth = self.headers.get("Authorization") or ""
            if auth != "Bearer tok_openaw_valid":
                self._send_json({"ok": False, "error": "unauthorized"}, 401); return
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
            p = self.path.split("?", 1)[0]
            remote_state["pushed_requests"].append(("POST", p, body))
            ts = "2026-12-07T20:30:00Z"
            if p == "/api/one/docs":
                rid = f"doc_cloud_{len(remote_state['docs']) + 1}"
                obj = {"id": rid, "title": body["title"], "content_md": body.get("content_md", ""), "updated_at": ts}
                remote_state["docs"][rid] = obj
                self._send_json({"ok": True, "doc": obj}, 201); return
            if p == "/api/one/sheets":
                rid = f"sh_cloud_{len(remote_state['sheets']) + 1}"
                obj = {"id": rid, "title": body["title"], "cells": body.get("cells", {}), "updated_at": ts}
                remote_state["sheets"][rid] = obj
                self._send_json({"ok": True, "sheet": obj}, 201); return
            if p == "/api/one/slides":
                rid = f"deck_cloud_{len(remote_state['slides']) + 1}"
                obj = {"id": rid, "title": body["title"], "slides": body.get("slides", []), "updated_at": ts}
                remote_state["slides"][rid] = obj
                self._send_json({"ok": True, "deck": obj}, 201); return
            if p == "/api/one/notebooks":
                rid = f"nb_cloud_{len(remote_state['notebooks']) + 1}"
                obj = {"id": rid, "title": body["title"], "updated_at": ts}
                remote_state["notebooks"][rid] = obj
                self._send_json({"ok": True, "notebook": obj}, 201); return
            if p == "/api/one/databases":
                rid = f"db_cloud_{len(remote_state['databases']) + 1}"
                obj = {"id": rid, "name": body["name"], "updated_at": ts}
                remote_state["databases"][rid] = obj
                self._send_json({"ok": True, "database": obj}, 201); return
            if p.endswith("/rows"):
                self._send_json({"ok": True, "row": {"id": "row_cloud_1"}}, 201); return
            self._send_json({"ok": False}, 404)

        def do_PUT(self) -> None:
            auth = self.headers.get("Authorization") or ""
            if auth != "Bearer tok_openaw_valid":
                self._send_json({"ok": False, "error": "unauthorized"}, 401); return
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
            p = self.path.split("?", 1)[0]
            remote_state["pushed_requests"].append(("PUT", p, body))
            ts = "2026-12-07T20:35:00Z"
            did = p.rsplit("/", 1)[-1]
            if did in remote_state["docs"]:
                remote_state["docs"][did].update({"title": body["title"], "content_md": body["content_md"], "updated_at": ts})
                self._send_json({"ok": True, "doc": remote_state["docs"][did]}); return
            self._send_json({"ok": False}, 404)

    mock_openaw = _ThreadedServer(("127.0.0.1", 0), _MockOpenAW)
    oa_port = mock_openaw.server_address[1]
    threading.Thread(target=mock_openaw.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("OPENAW_API_URL", f"http://127.0.0.1:{oa_port}")
        monkeypatch.delenv("OPENAW_PAT", raising=False)

        # 1. Pull remote doc cleanly
        code, pull1 = _http_json(f"{base}/api/one/sync/openaw", method="POST", payload={"project": "aitherium"})
        assert code == 200 and pull1["pulled"]["docs"] == 1

        # 2. Edit doc locally -> marks local_dirty=1
        code, edited = _http_json(
            f"{base}/api/one/docs/doc_remote_1",
            method="PUT",
            payload={"title": "Shared Spec", "content_md": "# Shared Spec\nLOCAL UNPUSHED EDIT"},
        )
        assert code == 200 and edited["doc"]["local_dirty"] == 1

        # 3. Remote changes concurrently -> pull MUST NOT overwrite local edits!
        remote_state["docs"]["doc_remote_1"]["content_md"] = "# Shared Spec\nREMOTE CONCURRENT EDIT"
        remote_state["docs"]["doc_remote_1"]["updated_at"] = "2026-12-07T11:00:00Z"

        code, pull2 = _http_json(f"{base}/api/one/sync/openaw", method="POST", payload={"project": "aitherium"})
        assert code == 200
        assert pull2["conflict_count"] == 1
        assert pull2["conflicts"][0]["local_id"] == "doc_remote_1"

        # Verify local doc preserved verbatim AND remote conflict sibling created
        code, local_doc = _http_json(f"{base}/api/one/docs/doc_remote_1")
        assert code == 200
        assert "LOCAL UNPUSHED EDIT" in local_doc["doc"]["content_md"]
        assert local_doc["doc"]["sync_state"] == "conflict"

        code, all_docs = _http_json(f"{base}/api/one/docs?project=aitherium")
        conflict_siblings = [d for d in all_docs["docs"] if "(Remote Conflict)" in d["title"]]
        assert len(conflict_siblings) == 1
        assert "REMOTE CONCURRENT EDIT" in conflict_siblings[0]["content_md"]

        # 4. Unauthenticated push returns 401 with clean `adk login` prompt
        code, no_auth = _http_json(f"{base}/api/one/sync/push", method="POST", payload={"project": "aitherium"})
        assert code == 401
        assert no_auth["auth_required"] is True
        assert "adk login" in no_auth["error"]

        # 5. Create local-only Doc, Sheet, Slide, Notebook, Database + Row, sign in via ~/.aither/auth.json, and push!
        (fake_home / ".aither" / "auth.json").write_text(
            json.dumps({"active_profile": "idp.aitherium.com", "profiles": {"idp.aitherium.com": {"access_token": "tok_openaw_valid", "endpoint": "https://idp.aitherium.com"}}}),
            encoding="utf-8",
        )
        assert _http_json(f"{base}/api/one/docs", method="POST", payload={"project": "aitherium", "title": "Local Draft Doc", "content_md": "Hello cloud"})[0] == 201
        assert _http_json(f"{base}/api/one/sheets", method="POST", payload={"project": "aitherium", "title": "Local Sheet", "cells": {"A1": "7"}})[0] == 201
        assert _http_json(f"{base}/api/one/slides", method="POST", payload={"project": "aitherium", "title": "Local Deck"})[0] == 201
        assert _http_json(f"{base}/api/one/notebooks", method="POST", payload={"project": "aitherium", "title": "Local Notebook"})[0] == 201
        code_db, created_db = _http_json(f"{base}/api/one/databases", method="POST", payload={"project": "aitherium", "name": "Local Table"})
        assert code_db == 201
        assert _http_json(f"{base}/api/one/databases/{created_db['database']['id']}/rows", method="POST", payload={"cells": {"title": "Row 1"}})[0] == 201

        code, bidir = _http_json(f"{base}/api/one/sync/bidirectional", method="POST", payload={"project": "aitherium"})
        assert code == 200
        assert bidir["ok"] is True
        assert bidir["pushed"]["docs"] == 1
        assert bidir["pushed"]["sheets"] == 1
        assert bidir["pushed"]["slides"] == 1
        assert bidir["pushed"]["notebooks"] == 1
        assert bidir["pushed"]["databases"] == 1
        assert bidir["pushed"]["db_rows"] == 1
        # Conflicted doc was NOT blindly overwritten or pushed
        assert any(s["id"] == "doc_remote_1" for s in bidir["skipped_conflicts"])

        # 6. Verify /local-bridge.js toolbar markers
        with urllib.request.urlopen(f"{base}/local-bridge.js", timeout=5) as resp:
            js = resp.read().decode("utf-8")
        assert "⇅ Sync Both Ways" in js
        assert "↑ Push Local" in js
        assert "↓ Pull Cloud" in js
        assert "badge-local-sync-state" in js
        assert "adk login" in js
    finally:
        mock_openaw.shutdown()
        mock_openaw.server_close()


def test_additive_sqlite_migration_on_legacy_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Ensure existing awnix SQLite databases without sync/tab columns migrate cleanly."""
    data_dir = tmp_path / "legacy_data"
    data_dir.mkdir(parents=True)
    db_file = data_dir / "aitherone.db"
    conn = sqlite3.connect(str(db_file))
    conn.executescript(
        """
        CREATE TABLE docs (
            id TEXT PRIMARY KEY, project_slug TEXT NOT NULL, slug TEXT NOT NULL, title TEXT NOT NULL,
            icon TEXT NOT NULL, content_md TEXT NOT NULL, version INTEGER NOT NULL,
            created_by TEXT NOT NULL, updated_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO docs VALUES ('doc_old', 'aitherium', 'old', 'Legacy Doc', '📄', '# Legacy', 1, 'wzns', 'wzns', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("AITHERONE_DATA_DIR", str(data_dir))
    mod = _load_server_module("aitherone_legacy_mig_mod")
    c = mod.db()
    cols = {r[1] for r in c.execute("PRAGMA table_info(docs)").fetchall()}
    assert {"local_dirty", "remote_updated_at", "sync_state", "remote_id", "conflict_of", "conflict_meta_json"} <= cols
    row = c.execute("SELECT title, local_dirty, sync_state FROM docs WHERE id='doc_old'").fetchone()
    assert row["title"] == "Legacy Doc"
    assert row["local_dirty"] == 0
    assert row["sync_state"] == "synced"


def test_keep_crud_checklist_toggle_and_quick_capture(aitherone_env):
    base, _mod, _up_port, _home = aitherone_env

    # Create a checklist note
    code, created = _http_json(
        f"{base}/api/keep/notes",
        method="POST",
        payload={
            "scope": "personal",
            "kind": "checklist",
            "title": "Launch Checklist",
            "color": "emerald",
            "labels": ["Release", "ops"],
            "pinned": True,
            "items": [
                {"id": "itm-1", "text": "Run pytest", "checked": False, "sort_order": 0},
                {"id": "itm-2", "text": "Push tags", "checked": False, "sort_order": 1},
            ],
        },
    )
    assert code == 201
    note = created["note"]
    nid = note["note_id"]
    assert note["kind"] == "checklist"
    assert note["color"] == "emerald"
    assert note["labels"] == ["release", "ops"]
    assert note["pinned"] is True
    assert note["unchecked_count"] == 2
    assert note["synced"] is False

    # 1-tap checkbox toggle
    code, toggled = _http_json(f"{base}/api/keep/notes/{nid}/toggle/itm-1", method="POST", payload={})
    assert code == 200
    assert toggled["note"]["items"][0]["checked"] is True
    assert toggled["note"]["unchecked_count"] == 1

    # PATCH note metadata (title, color, archive)
    code, patched = _http_json(
        f"{base}/api/keep/notes/{nid}",
        method="PATCH",
        payload={"title": "Release Checklist v2", "color": "amber", "archived": True},
    )
    assert code == 200
    assert patched["note"]["title"] == "Release Checklist v2"
    assert patched["note"]["color"] == "amber"
    assert patched["note"]["archived"] is True
    assert patched["note"]["pinned"] is False  # archiving unpins

    # Default list excludes archived; archived=true returns it
    code, active_list = _http_json(f"{base}/api/keep/notes")
    assert code == 200
    assert all(n["note_id"] != nid for n in active_list["notes"])

    code, arch_list = _http_json(f"{base}/api/keep/notes?archived=true")
    assert code == 200
    assert any(n["note_id"] == nid for n in arch_list["notes"])

    # Soft delete -> trash -> restore -> permanent delete
    code, soft_del = _http_json(f"{base}/api/keep/notes/{nid}", method="DELETE")
    assert code == 200
    assert soft_del["deleted"] is True and soft_del["permanent"] is False

    code, trash_list = _http_json(f"{base}/api/keep/notes?trashed=1")
    assert code == 200
    assert any(n["note_id"] == nid for n in trash_list["notes"])

    code, restored = _http_json(f"{base}/api/keep/notes/{nid}/restore", method="POST", payload={})
    assert code == 200
    assert restored["note"]["deleted_at"] == ""

    code, perm_del = _http_json(f"{base}/api/keep/notes/{nid}?permanent=1", method="DELETE")
    assert code == 200
    assert perm_del["permanent"] is True

    code, after_purge = _http_json(f"{base}/api/keep/notes?include_trashed=1&archived=all")
    assert all(n["note_id"] != nid for n in after_purge["notes"])

    # Quick capture auto-detects checklist lines and title
    code, quick = _http_json(
        f"{base}/api/keep/quick",
        method="POST",
        payload={
            "text": "Groceries\n- [ ] Milk\n- [x] Coffee\n- Bread",
            "scope": "family",
            "labels": ["home"],
        },
    )
    assert code == 201
    qn = quick["note"]
    assert qn["kind"] == "checklist"
    assert qn["scope"] == "family"
    assert qn["title"] == "Groceries"
    assert len(qn["items"]) == 3
    assert qn["items"][1]["checked"] is True
    assert qn["unchecked_count"] == 2


def test_keep_workspace_scoping_and_promote_to_doc(aitherone_env):
    base, _mod, _up_port, _home = aitherone_env

    # Create notes across Personal, Family, ws_alpha, ws_beta
    assert _http_json(f"{base}/api/keep/notes", method="POST", payload={"scope": "personal", "title": "Personal Idea", "body": "Private note"})[0] == 201
    assert _http_json(f"{base}/api/keep/notes", method="POST", payload={"scope": "family", "title": "Family Trip", "body": "Pack jackets"})[0] == 201
    code_a, ws_a = _http_json(
        f"{base}/api/keep/notes",
        method="POST",
        payload={
            "scope": "workspace",
            "workspace_id": "ws_alpha",
            "kind": "checklist",
            "title": "Alpha Architecture Spec",
            "body": "Core design points.",
            "items": [
                {"text": "SQLite local store", "checked": True},
                {"text": "Mesh clipboard sync", "checked": False},
            ],
            "labels": ["arch", "alpha"],
            "ocr_text": "Diagram label: AitherOne :8224",
        },
    )
    assert code_a == 201
    assert _http_json(
        f"{base}/api/keep/notes",
        method="POST",
        payload={"scope": "workspace", "workspace_id": "ws_beta", "title": "Beta Secret", "body": "Isolated"},
    )[0] == 201

    # Workspace filter isolates strictly to ws_alpha
    code, only_alpha = _http_json(f"{base}/api/keep/notes?scope=workspace&workspace_id=ws_alpha")
    assert code == 200
    assert [n["title"] for n in only_alpha["notes"]] == ["Alpha Architecture Spec"]

    # All view scoped to ws_alpha includes personal + family + ws_alpha, excludes ws_beta
    code, all_alpha = _http_json(f"{base}/api/keep/notes?workspace_id=ws_alpha")
    assert code == 200
    titles = {n["title"] for n in all_alpha["notes"]}
    assert {"Personal Idea", "Family Trip", "Alpha Architecture Spec"} <= titles
    assert "Beta Secret" not in titles

    # Promote Keep checklist note to a real AitherOne Doc in aitherone.db
    alpha_id = ws_a["note"]["note_id"]
    code, promoted = _http_json(
        f"{base}/api/keep/notes/{alpha_id}/to-doc",
        method="POST",
        payload={"project": "aitherium"},
    )
    assert code == 201
    assert promoted["ok"] is True
    doc_id = promoted["doc"]["id"]
    assert promoted["doc"]["title"] == "Alpha Architecture Spec"
    assert "- [x] SQLite local store" in promoted["markdown"]
    assert "- [ ] Mesh clipboard sync" in promoted["markdown"]
    assert "Diagram label: AitherOne :8224" in promoted["markdown"]

    # Verify the promoted doc actually exists in AitherOne Docs API & DB
    code, fetched_doc = _http_json(f"{base}/api/one/docs/{doc_id}")
    assert code == 200
    assert fetched_doc["doc"]["title"] == "Alpha Architecture Spec"
    assert "- [x] SQLite local store" in fetched_doc["doc"]["content_md"]
    assert len(fetched_doc["revisions"]) >= 1


def test_keep_clipboard_search_and_from_clip_offline_fallback(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, _mod, _up_port, fake_home = aitherone_env

    # Create a real local ~/.local/share/awnix/clipboard.db matching awnix-clipboard schema
    clip_dir = fake_home / ".local" / "share" / "awnix"
    clip_dir.mkdir(parents=True, exist_ok=True)
    clip_db = clip_dir / "clipboard.db"
    conn = sqlite3.connect(str(clip_db))
    conn.execute(
        """
        CREATE TABLE history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sha256 TEXT NOT NULL UNIQUE,
            content TEXT NOT NULL,
            preview TEXT NOT NULL,
            pinned INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO history (sha256, content, preview, pinned, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        ("sha_clip_001", "Deploy AitherKeep on awnix0", "Deploy AitherKeep on awnix0", 1, 1735000000.0, 1735000001.0),
    )
    conn.execute(
        "INSERT INTO history (sha256, content, preview, pinned, created_at, updated_at) VALUES (?,?,?,?,?,?)",
        ("sha_clip_002", "Unpinned scratch text", "Unpinned scratch text", 0, 1735000000.0, 1735000002.0),
    )
    conn.commit()
    conn.close()

    # Point mesh Strata to closed port + ensure no auth token -> falls back cleanly to local clipboard.db
    monkeypatch.setenv("AITHER_CLIPBOARD_STRATA_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("XDG_DATA_HOME", str(fake_home / ".local" / "share"))
    monkeypatch.delenv("OPENAW_PAT", raising=False)

    code, res = _http_json(
        f"{base}/api/keep/clipboard-search",
        method="POST",
        payload={"query": "AitherKeep", "pinned_only": True},
    )
    assert code == 200
    assert res["ok"] is True
    assert res["offline"] is True
    assert res["source"] == "local-clipboard-db"
    assert res["count"] == 1
    assert res["items"][0]["sha256"] == "sha_clip_001"

    # Promote local clip by sha256 alone via /api/keep/from-clip
    code, clip_note = _http_json(
        f"{base}/api/keep/from-clip",
        method="POST",
        payload={"sha256": "sha_clip_001", "scope": "workspace", "workspace_id": "aitherium"},
    )
    assert code == 201
    assert clip_note["note"]["source_clip_sha256"] == "sha_clip_001"
    assert "Deploy AitherKeep on awnix0" in clip_note["note"]["title"]
    assert "clipboard" in clip_note["note"]["labels"]

    # Also test inline OCR clip promotion
    code, ocr_clip = _http_json(
        f"{base}/api/keep/from-clip",
        method="POST",
        payload={
            "sha256": "sha_img_999",
            "title": "Whiteboard Capture",
            "ocr_text": "Q1 OKRs: 100% local-first Keep",
            "source_host": "dgx-spark",
            "scope": "personal",
        },
    )
    assert code == 201
    assert ocr_clip["note"]["ocr_text"] == "Q1 OKRs: 100% local-first Keep"
    assert "dgx-spark" in ocr_clip["note"]["labels"]

    # Test live mesh Strata clipboard search when reachable
    class _MockMeshClipboard(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            if self.path == "/clipboard/search":
                raw = json.dumps({
                    "ok": True,
                    "items": [{"sha256": "sha_mesh_77", "kind": "text", "text": "Mesh synced clip", "preview": "Mesh synced clip", "source_host": "spark"}],
                }).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

    mesh_srv = _ThreadedServer(("127.0.0.1", 0), _MockMeshClipboard)
    mesh_port = mesh_srv.server_address[1]
    threading.Thread(target=mesh_srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("AITHER_CLIPBOARD_STRATA_URL", f"http://127.0.0.1:{mesh_port}")
        code, live_res = _http_json(f"{base}/api/keep/clipboard-search", method="POST", payload={"query": "Mesh"})
        assert code == 200
        assert live_res["source"] == "mesh-strata"
        assert live_res["offline"] is False
        assert live_res["items"][0]["sha256"] == "sha_mesh_77"
    finally:
        mesh_srv.shutdown()
        mesh_srv.server_close()


def test_keep_sync_online_and_offline_failsoft(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, _mod, _up_port, fake_home = aitherone_env
    monkeypatch.delenv("OPENAW_PAT", raising=False)

    # Create a local Keep note while offline/unauthenticated
    code, created = _http_json(
        f"{base}/api/keep/notes",
        method="POST",
        payload={"scope": "personal", "title": "Offline Draft", "body": "Queued for sync"},
    )
    assert code == 201
    local_id = created["note"]["note_id"]

    # 1. Fail-soft when no auth.json token exists
    code, sync_no_auth = _http_json(f"{base}/api/keep/sync", method="POST", payload={})
    assert code == 200
    assert sync_no_auth["ok"] is True
    assert sync_no_auth["offline"] is True
    assert sync_no_auth["auth_required"] is True
    assert sync_no_auth["outbox_pending"] >= 1

    # Write ~/.aither/auth.json token
    (fake_home / ".aither" / "auth.json").write_text(
        json.dumps({"active_profile": "idp.aitherium.com", "profiles": {"idp.aitherium.com": {"access_token": "tok_keep_sync_99", "endpoint": "https://idp.aitherium.com"}}}),
        encoding="utf-8",
    )

    # 2. Fail-soft when AITHER_APP_URL is unreachable
    monkeypatch.setenv("AITHER_APP_URL", "http://127.0.0.1:1")
    code, sync_offline = _http_json(f"{base}/api/keep/sync", method="POST", payload={})
    assert code == 200
    assert sync_offline["ok"] is True
    assert sync_offline["offline"] is True
    assert sync_offline["outbox_pending"] >= 1

    # 3. Online bidirectional sync against mock AITHER_APP_URL/api/hearth/keep/*
    remote_notes: Dict[str, Dict[str, Any]] = {
        "note-remote-1": {
            "note_id": "note-remote-1",
            "scope": "family",
            "workspace_id": "",
            "kind": "note",
            "title": "From Cloud Keep",
            "body": "Pulled over sync",
            "items": [],
            "color": "indigo",
            "labels": ["cloud"],
            "pinned": True,
            "archived": False,
            "deleted_at": "",
            "reminder_at": "",
            "source_clip_sha256": "",
            "created_at": "2026-12-24T12:00:00Z",
            "updated_at": "2026-12-24T12:00:00Z",
        }
    }
    recorded_calls: List[Tuple[str, str, str, str]] = []

    class _MockKeepCloud(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send(self, obj: Any, status: int = 200) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            recorded_calls.append(("GET", self.path, self.headers.get("Authorization") or "", self.headers.get("X-Workspace-ID") or ""))
            if self.headers.get("Authorization") != "Bearer tok_keep_sync_99":
                self._send({"ok": False}, 401)
                return
            if self.path.startswith("/api/hearth/keep/notes"):
                self._send({"ok": True, "notes": list(remote_notes.values())})
                return
            self._send({"ok": False}, 404)

        def do_POST(self) -> None:
            recorded_calls.append(("POST", self.path, self.headers.get("Authorization") or "", self.headers.get("X-Workspace-ID") or ""))
            if self.headers.get("Authorization") != "Bearer tok_keep_sync_99":
                self._send({"ok": False}, 401)
                return
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
            if self.path == "/api/hearth/keep/notes":
                rnid = "note-cloud-pushed-1"
                obj = dict(body, note_id=rnid, created_at="2026-12-24T12:10:00Z", updated_at="2026-12-24T12:10:00Z")
                remote_notes[rnid] = obj
                self._send({"ok": True, "note": obj}, 200)
                return
            self._send({"ok": False}, 404)

    cloud_srv = _ThreadedServer(("127.0.0.1", 0), _MockKeepCloud)
    cloud_port = cloud_srv.server_address[1]
    threading.Thread(target=cloud_srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("AITHER_APP_URL", f"http://127.0.0.1:{cloud_port}")
        code, sync_ok = _http_json(f"{base}/api/keep/sync", method="POST", payload={"workspace_id": "aitherium"})
        assert code == 200
        assert sync_ok["ok"] is True
        assert sync_ok["offline"] is False
        assert sync_ok["synced"] is True
        assert sync_ok["pushed"] == 1
        assert sync_ok["pulled"] >= 2
        assert sync_ok["outbox_pending"] == 0

        # Verify remote note pulled into local SQLite and local pushed note marked synced
        code, listed = _http_json(f"{base}/api/keep/notes")
        assert code == 200
        by_title = {n["title"]: n for n in listed["notes"]}
        assert "From Cloud Keep" in by_title
        assert by_title["From Cloud Keep"]["synced"] is True
        assert "Offline Draft" in by_title
        assert by_title["Offline Draft"]["synced"] is True
        assert by_title["Offline Draft"]["note_id"] == "note-cloud-pushed-1"
        assert local_id != "note-cloud-pushed-1"
        assert any(c[0] == "POST" and c[1] == "/api/hearth/keep/notes" and c[2] == "Bearer tok_keep_sync_99" and c[3] == "aitherium" for c in recorded_calls)
        # Full-board pull uses X-Workspace-ID header (NEVER &workspace_id= query) so personal & family notes aren't dropped
        assert any(c[0] == "GET" and c[1] == "/api/hearth/keep/notes?include_trashed=1" and c[3] == "aitherium" for c in recorded_calls)
    finally:
        cloud_srv.shutdown()
        cloud_srv.server_close()


def test_keep_sync_offline_create_patch_toggle_remaps_note_id(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    """Regression: offline create + patch + toggle replayed in a single sync must use remapped remote note_id."""
    base, _mod, _up_port, fake_home = aitherone_env
    monkeypatch.delenv("OPENAW_PAT", raising=False)
    (fake_home / ".aither" / "auth.json").write_text(
        json.dumps({"active_profile": "idp.aitherium.com", "profiles": {"idp.aitherium.com": {"access_token": "tok_remap_77", "endpoint": "https://idp.aitherium.com"}}}),
        encoding="utf-8",
    )

    # 1. Offline create + offline patch + offline toggle before any sync
    code, created = _http_json(
        f"{base}/api/keep/notes",
        method="POST",
        payload={
            "scope": "personal",
            "kind": "checklist",
            "title": "Offline Checklist",
            "items": [{"id": "itm-a", "text": "Step A", "checked": False, "sort_order": 0}],
        },
    )
    assert code == 201
    local_id = created["note"]["note_id"]

    code, _ = _http_json(
        f"{base}/api/keep/notes/{local_id}",
        method="PATCH",
        payload={"title": "Offline Checklist Edited", "pinned": True},
    )
    assert code == 200

    code, _ = _http_json(f"{base}/api/keep/notes/{local_id}/toggle/itm-a", method="POST", payload={})
    assert code == 200

    remote_store: Dict[str, Dict[str, Any]] = {}
    calls: List[Tuple[str, str]] = []

    class _MockRemapCloud(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send(self, obj: Any, status: int = 200) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            calls.append(("GET", self.path))
            if self.path.startswith("/api/hearth/keep/notes"):
                self._send({"ok": True, "notes": list(remote_store.values())})
                return
            self._send({"ok": False}, 404)

        def do_POST(self) -> None:
            calls.append(("POST", self.path))
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
            if self.path == "/api/hearth/keep/notes":
                rnid = "note-server-remapped-1"
                obj = dict(body, note_id=rnid, created_at="2026-12-24T13:00:00Z", updated_at="2026-12-24T13:00:00Z")
                remote_store[rnid] = obj
                self._send({"ok": True, "note": obj}, 200)
                return
            m = re.match(r"^/api/hearth/keep/notes/([^/]+)/toggle/([^/]+)$", self.path)
            if m:
                rnid, iid = m.group(1), m.group(2)
                if rnid not in remote_store:
                    self._send({"ok": False, "error": "not found"}, 404)
                    return
                for it in remote_store[rnid].get("items") or []:
                    if it["id"] == iid:
                        it["checked"] = not bool(it["checked"])
                self._send({"ok": True, "note": remote_store[rnid]}, 200)
                return
            self._send({"ok": False}, 404)

        def do_PATCH(self) -> None:
            calls.append(("PATCH", self.path))
            ln = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}
            m = re.match(r"^/api/hearth/keep/notes/([^/]+)$", self.path)
            if m and m.group(1) in remote_store:
                remote_store[m.group(1)].update(body)
                self._send({"ok": True, "note": remote_store[m.group(1)]}, 200)
                return
            self._send({"ok": False, "error": "not found"}, 404)

    srv = _ThreadedServer(("127.0.0.1", 0), _MockRemapCloud)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("AITHER_APP_URL", f"http://127.0.0.1:{port}")
        code, sync_res = _http_json(f"{base}/api/keep/sync", method="POST", payload={})
        assert code == 200
        assert sync_res["ok"] is True
        assert sync_res["synced"] is True
        assert sync_res["pushed"] == 3
        assert sync_res["outbox_pending"] == 0
        assert sync_res["errors"] == []

        # Confirm PATCH and toggle hit the remapped server note_id (never stale local_id)
        assert ("PATCH", "/api/hearth/keep/notes/note-server-remapped-1") in calls
        assert ("POST", "/api/hearth/keep/notes/note-server-remapped-1/toggle/itm-a") in calls
        assert all(local_id not in path for _m, path in calls)

        rn = remote_store["note-server-remapped-1"]
        assert rn["title"] == "Offline Checklist Edited"
        assert rn["pinned"] is True
        assert rn["items"][0]["checked"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_keep_ui_assets_present_and_portable():
    ui_dir = LINUX_DIR / "aitherone-ui"
    html_txt = (ui_dir / "one.html").read_text(encoding="utf-8")
    js_txt = (ui_dir / "one.js").read_text(encoding="utf-8")
    css_txt = (ui_dir / "one.css").read_text(encoding="utf-8")

    for name, txt in (("one.html", html_txt), ("one.js", js_txt), ("one.css", css_txt)):
        assert "/home/wzns/" not in txt, f"Hardcoded /home/wzns/ found in {name}"

    assert 'data-tab="keep"' in html_txt
    assert 'id="panel-keep"' in html_txt
    assert 'id="keep-clip-drawer"' in html_txt
    assert 'id="btn-keep-sync"' in html_txt
    assert '"keep"' in js_txt
    assert "/api/keep/notes" in js_txt
    assert "/api/keep/sync" in js_txt
    assert "/api/keep/from-clip" in js_txt
    assert "/api/keep/clipboard-search" in js_txt
    assert "Promote to Doc" in js_txt
    assert ".keep-masonry" in css_txt


def test_artcraft_bridge_iris_eusyra_integration(aitherone_env, monkeypatch: pytest.MonkeyPatch):
    base, _mod, _up_port, _fake_home = aitherone_env
    import base64
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from socketserver import ThreadingMixIn

    class _Threaded(ThreadingMixIn, HTTPServer):
        daemon_threads = True

    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    bridge_calls = []

    class _MockBridge(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, obj, status=200):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            bridge_calls.append(("GET", self.path))
            if self.path == "/v1/aither/status":
                self._send({
                    "ok": True,
                    "service": "aither-artcraft-bridge",
                    "backends": {
                        "iris": {"online": True, "status": 200, "latency_ms": 12},
                        "eusyra_studio": {"online": True, "status": 200, "latency_ms": 8},
                    },
                    "eusyra_studio_url": "http://127.0.0.1:8765/eusyra-studio",
                    "iris_studio_url": "http://127.0.0.1:9446/studio",
                })
                return
            if self.path.startswith("/v1/aither/gallery"):
                self._send({
                    "ok": True,
                    "count": 1,
                    "items": [{
                        "token": "m_test123",
                        "media_class": "image",
                        "filename": "render.png",
                        "mime_type": "image/png",
                        "title": "Obsidian Render",
                        "prompt": "obsidian temple",
                        "model": "flux_1_dev",
                        "url": f"http://127.0.0.1:{self.server.server_port}/media/m_test123/render.png",
                        "eusyra_media_id": "e_media_7",
                        "created_at": "2026-12-25T00:00:00Z",
                    }],
                })
                return
            if self.path == "/media/m_test123/render.png":
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(tiny_png)))
                self.end_headers()
                self.wfile.write(tiny_png)
                return
            self._send({"ok": False}, 404)

        def do_POST(self):
            ln = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(ln).decode("utf-8")) if ln else {}
            bridge_calls.append(("POST", self.path, body))
            if self.path == "/v1/aither/enhance-prompt":
                self._send({"ok": True, "enhanced": f"Cinematic {body.get('prompt', '')}", "enhanced_prompt": f"Cinematic {body.get('prompt', '')}"})
                return
            if self.path == "/v1/aither/generate":
                self._send({
                    "ok": True,
                    "job_token": "jinf_1",
                    "status": "complete_success",
                    "media_token": "m_test123",
                    "media_url": f"http://127.0.0.1:{self.server.server_port}/media/m_test123/render.png",
                    "filename": "render.png",
                    "mime_type": "image/png",
                    "eusyra_media_id": "e_media_7",
                    "prompt": body.get("prompt", ""),
                })
                return
            if self.path == "/v1/aither/send-to-eusyra/m_test123":
                self._send({"ok": True, "media_token": "m_test123", "eusyra_media_id": "e_media_7"})
                return
            self._send({"ok": False}, 404)

    srv = _Threaded(("127.0.0.1", 0), _MockBridge)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("AITHER_ARTCRAFT_URL", f"http://127.0.0.1:{port}")
        # Simulate live Iris returning 404 on /api/studio/generate (real Iris exposes /op/txt2img)
        monkeypatch.setenv("AITHER_IRIS_URL", f"http://127.0.0.1:{port}")

        code, st = _http_json(f"{base}/api/artcraft/status")
        assert code == 200 and st["bridge_online"] is True
        assert st["backends"]["iris"]["online"] is True
        assert st["backends"]["eusyra_studio"]["online"] is True

        code, enh = _http_json(f"{base}/api/artcraft/enhance-prompt", method="POST", payload={"prompt": "glass citadel"})
        assert code == 200 and enh["enhanced"] == "Cinematic glass citadel"

        code, gen = _http_json(
            f"{base}/api/artcraft/generate",
            method="POST",
            payload={"prompt": "glass citadel", "workspace_id": "aitherium", "via": "artcraft"},
        )
        assert code == 200 and gen["ok"] is True and gen["offline"] is False
        assert gen["source"] == "artcraft-iris-live"
        assert gen["eusyra_media_id"] == "e_media_7"
        assert gen["url"].startswith("/api/one/media/")

        code, imp = _http_json(
            f"{base}/api/artcraft/import",
            method="POST",
            payload={
                "filename": "pushed.png",
                "mime_type": "image/png",
                "title": "From ArtCraft",
                "workspace_id": "aitherium",
                "target": "doc",
                "data_b64": base64.b64encode(tiny_png).decode("ascii"),
            },
        )
        assert code == 201 and imp["ok"] is True and imp["created"]["kind"] == "doc"

        code, gal = _http_json(f"{base}/api/artcraft/gallery?project=aitherium")
        assert code == 200 and gal["bridge_online"] is True and gal["count"] >= 2

        code, eus = _http_json(
            f"{base}/api/artcraft/send-to-eusyra",
            method="POST",
            payload={"media_token": "m_test123", "create_shot": False},
        )
        assert code == 200 and eus["ok"] is True and eus["eusyra_media_id"] == "e_media_7"
    finally:
        srv.shutdown()
        srv.server_close()


def test_studio_ui_assets_present_and_portable():
    ui_dir = LINUX_DIR / "aitherone-ui"
    html_txt = (ui_dir / "one.html").read_text(encoding="utf-8")
    js_txt = (ui_dir / "one.js").read_text(encoding="utf-8")
    assert 'data-tab="studio"' in html_txt
    assert 'id="panel-studio"' in html_txt
    assert 'id="btn-studio-enhance"' in html_txt
    assert 'id="btn-studio-launch-artcraft"' in html_txt
    assert "/api/artcraft/status" in js_txt
    assert "/api/artcraft/gallery" in js_txt
    assert "/api/artcraft/send-to-eusyra" in js_txt
    assert "/api/artcraft/launch" in js_txt



