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

