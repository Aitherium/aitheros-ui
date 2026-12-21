"""Comprehensive Checkpoint 1 (M1 + M2 + M3) verification suite:
- M1: Bare-bones Extension Spine (`awnix_extensions_api.py`) + Hardware-Adaptive `awzeal-model-posture`
- M2: Two-Tier Personal<->Company Brain (`awnix-nexus-server :8225`, fail-closed promote gate, `aither-nexus.service`)
- M3: Sovereign `ZeroAuthy` + `SalesCompel` + `openAW` Workspace + BeadSpace graph (`awnix_enterprise_stack.py`)
- Loopback platform endpoints & CSRF/Origin guards on Hearth (`:47942`) and UprizeOS (`:47940`)
- `awnix-a2ui-host` Hearth amber skin + live enterprise presets, `awnix-fleet-checkin` manifest,
  `aither-desktop` boot profiles & `#72` mako notification fix, and repo hygiene.
"""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import os
import socketserver
import sqlite3
import stat
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent

EXT_API = LINUX_DIR / "awnix_extensions_api.py"
ENT_STACK = LINUX_DIR / "awnix_enterprise_stack.py"
POSTURE_BIN = LINUX_DIR / "awzeal-model-posture"
NEXUS_BIN = LINUX_DIR / "awnix-nexus-server"
NEXUS_SVC = LINUX_DIR / "aither-nexus.service"
HEARTH_BIN = LINUX_DIR / "awnix-hearth-desktop"
UPRIZE_BIN = LINUX_DIR / "awnix-uprize-desktop"
A2UI_BIN = LINUX_DIR / "awnix-a2ui-host"
FLEET_BIN = LINUX_DIR / "awnix-fleet-checkin"
AITHER_DESKTOP_BIN = LINUX_DIR / "aither-desktop"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 15.0,
) -> Tuple[int, Any]:
    hdrs = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(resp.status), (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except Exception:
            parsed = {"raw": raw}
        return int(exc.code), parsed


class _ThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _start_stub_server(handler_cls) -> Tuple[_ThreadingServer, str]:
    srv = _ThreadingServer(("127.0.0.1", 0), handler_cls)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    host, port = srv.server_address
    return srv, f"http://{host}:{port}"


# ---------------------------------------------------------------------------
# M1: Extension Spine & Hardware-Adaptive Model Posture
# ---------------------------------------------------------------------------


def test_m1_extensions_api_and_hardware_posture_auto(tmp_path: Path):
    ext = _load_mod("awnix_extensions_api_m1", EXT_API)

    # Seed isolated local packs & skills (works completely offline without adk or cloud)
    pack_dir = tmp_path / ".aither" / "packs" / "demo-pack"
    pack_dir.mkdir(parents=True)
    (pack_dir / "pack.yaml").write_text(
        "name: Demo Pack\nversion: 0.2.0\ndescription: Local sovereign test pack\n",
        encoding="utf-8",
    )
    skill_dir = tmp_path / ".aither" / "skills" / "focus-helper"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: Focus Helper\ndescription: Helps focus.\n---\n# Focus Helper\n", encoding="utf-8")

    ext.invalidate_cache()
    res_all = ext.list_extensions(kind="all", query="", home=tmp_path, refresh=True)
    assert res_all["ok"] is True
    assert isinstance(res_all["items"], list)
    assert isinstance(res_all["counts"], dict)
    ids = {it["id"] for it in res_all["items"]}
    assert "demo-pack" in ids
    assert any("focus-helper" in i for i in ids)

    res_q = ext.list_extensions(kind="packs", query="demo-pack", home=tmp_path)
    assert res_q["ok"] is True and any(it["id"] == "demo-pack" for it in res_q["items"])

    # Allowlist enforcement: disallowed action & shell-injection IDs must fail closed
    bad_act = ext.run_extension_action("pack", "demo-pack", "exec-shell", home=tmp_path, dry_run=True)
    assert bad_act["ok"] is False and bad_act.get("error") == "action_not_allowed"

    bad_id = ext.run_extension_action("pack", "../evil;rm -rf /", "install", home=tmp_path, dry_run=True)
    assert bad_id["ok"] is False

    dry_ok = ext.run_extension_action("pack", "demo-pack", "info", home=tmp_path, dry_run=True)
    assert dry_ok["ok"] is True and isinstance(dry_ok.get("argv"), list)

    # Hardware-adaptive awzeal-model-posture auto --json across hardware matrices
    model_dir = tmp_path / ".local" / "share" / "awnix" / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    for gguf in (
        "Ternary-Bonsai-2.5-27B-PTQ1_0.gguf",
        "AitherZeal-35B-v2-PTQ1_0-MoTE.gguf",
        "Ternary-Bonsai-2-4B-PTQ1_0.gguf",
    ):
        gp = model_dir / gguf
        with gp.open("wb") as fh:
            fh.truncate(2 * 1024 * 1024)
    cases = [
        ({"vendor": "amd", "name": "Radeon RX 7800 XT", "vram_total_mb": 16384, "vram_free_mb": 15000}, "32", "full-27b"),
        ({"vendor": "nvidia", "name": "RTX 5070 Laptop", "vram_total_mb": 12288, "vram_free_mb": 11500}, "32", "awzeal-35b-5070"),
        ({"vendor": "none", "name": "CPU", "vram_total_mb": 0, "vram_free_mb": 0}, "16", "media-orchestrator-4b"),
        ({"vendor": "amd", "name": "Strix Halo", "vram_total_mb": 98304, "vram_free_mb": 90000}, "192", "unified-192g-app"),
    ]
    for gpu_obj, ram_gb, expected in cases:
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "XDG_RUNTIME_DIR": str(tmp_path / "rt"),
            "AWZEAL_MODEL_DIR": str(model_dir),
            "AWZEAL_FAKE_GPU_JSON": json.dumps(gpu_obj),
            "AWZEAL_FAKE_RAM_GB": ram_gb,
        }
        (tmp_path / "rt").mkdir(exist_ok=True)
        proc = subprocess.run(
            ["bash", str(POSTURE_BIN), "auto", "--json"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        doc = json.loads(proc.stdout)
        assert doc["ok"] is True
        assert doc["recommended"] == expected, f"Expected {expected} for {gpu_obj}/{ram_gb}G, got {doc}"
        assert isinstance(doc.get("candidates"), list) and len(doc["candidates"]) >= 3

    # Active GPU lease forces VRAM-free 4B posture on 12GB laptop
    lease_file = tmp_path / ".aither" / "awzeal-gpu-lease.json"
    lease_file.parent.mkdir(parents=True, exist_ok=True)
    lease_file.write_text(json.dumps({"state": "active", "reason": "blender"}), encoding="utf-8")
    env_lease = {
        **os.environ,
        "HOME": str(tmp_path),
        "XDG_RUNTIME_DIR": str(tmp_path / "rt"),
        "AWZEAL_MODEL_DIR": str(model_dir),
        "AWZEAL_SKIP_SYSTEMCTL": "1",
        "AWZEAL_FAKE_GPU_JSON": json.dumps({"vendor": "nvidia", "name": "RTX 5070", "vram_total_mb": 12288, "vram_free_mb": 11500}),
        "AWZEAL_FAKE_RAM_GB": "32",
    }
    proc_l = subprocess.run(["bash", str(POSTURE_BIN), "auto", "--json"], env=env_lease, capture_output=True, text=True, timeout=10, check=False)
    assert proc_l.returncode == 0, proc_l.stderr
    doc_l = json.loads(proc_l.stdout)
    assert doc_l["gpu_lease_active"] is True
    assert doc_l["recommended"] == "media-orchestrator-4b"

    plan = ext.get_hardware_posture_plan(home=tmp_path)
    assert plan["ok"] is True and "recommended" in plan and "hardware" in plan

    app_dry = ext.apply_hardware_posture(posture="auto", dry_run=True, home=tmp_path)
    assert app_dry["ok"] is True and app_dry["dry_run"] is True

    # Module CLI self-test
    st = subprocess.run([sys.executable, str(EXT_API), "--self-test"], capture_output=True, text=True, timeout=15, check=False)
    assert st.returncode == 0, st.stderr


# ---------------------------------------------------------------------------
# M2: Two-Tier Personal <-> Company Brain on AitherNexus (:8225)
# ---------------------------------------------------------------------------


def test_m2_nexus_two_tier_scopes_privacy_promote_and_sync_hearth(tmp_path: Path):
    nx = _load_mod("awnix_nexus_server_m2", NEXUS_BIN)

    # 1. Verify legacy DB migration (without scope/workspace_id/author_sub/visibility)
    db_path = tmp_path / "nexus.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE memories (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            tier TEXT NOT NULL DEFAULT 'L1',
            collection TEXT NOT NULL DEFAULT 'general',
            workspace TEXT NOT NULL DEFAULT 'tnt_aitherium',
            kind TEXT NOT NULL DEFAULT 'memory',
            tags_json TEXT NOT NULL DEFAULT '[]',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            source TEXT NOT NULL DEFAULT 'local-sqlite',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    conn.execute(
        """INSERT INTO memories VALUES (
            'legacy-1', 'Legacy Note', 'Old private reminder', 'L2', 'notes',
            'tnt_old', 'memory', '[]', '{}', 'manual', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
        )"""
    )
    conn.commit()
    conn.close()

    # 2. Stub upstream recorder (proves personal scope NEVER leaves localhost)
    upstream_hits: List[Tuple[str, Any]] = []

    class _UpstreamHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(n).decode("utf-8", errors="replace") if n else "{}"
            body = json.loads(raw) if raw.strip() else {}
            upstream_hits.append((self.path, body))
            if "search" in self.path or "retrieve" in self.path:
                out = {"results": [{"id": "up-1", "title": "Remote Org Handbook", "content": "Acme SLA", "score": 0.9}]}
            else:
                out = {"ok": True}
            payload = json.dumps(out).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    # 3. Stub decision harness (tests approved vs denied vs wrong-memory decision verification)
    decisions_db: Dict[str, Dict[str, Any]] = {}

    class _HarnessHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            did = f"dec-{len(decisions_db) + 1}"
            decisions_db[did] = {
                "id": did,
                "status": "open",
                "answer": None,
                "dedupe_key": body.get("dedupe_key", ""),
            }
            payload = json.dumps({"ok": True, "id": did, "decision": decisions_db[did]}).encode("utf-8")
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            did = self.path.rstrip("/").split("/")[-1]
            doc = decisions_db.get(did)
            if not doc:
                self.send_response(404)
                self.end_headers()
                return
            payload = json.dumps(doc).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    up_srv, up_url = _start_stub_server(_UpstreamHandler)
    h_srv, h_url = _start_stub_server(_HarnessHandler)
    nexus_srv = nx.create_server(
        host="127.0.0.1",
        port=0,
        db_path=db_path,
        nexus_upstreams=[up_url],
        retrieval_upstreams=[up_url],
        decision_desk_url="http://127.0.0.1:1",
        harness_urls=[h_url],
    )
    t_nx = threading.Thread(target=nexus_srv.serve_forever, daemon=True)
    t_nx.start()
    nx_base = f"http://127.0.0.1:{nexus_srv.server_address[1]}"

    try:
        # Check migrated row
        c_sc, sc0 = _http_json(f"{nx_base}/api/nexus/scopes")
        assert c_sc == 200 and sc0["ok"] is True
        assert sc0["counts"]["personal"] == 1 and sc0["counts"]["company"] == 0
        assert "tnt_old" in sc0["workspaces"]

        # Personal ingest: visibility forced 'private', NEVER forwarded to upstreams
        c_ing1, ing1 = _http_json(
            f"{nx_base}/api/nexus/ingest",
            method="POST",
            body={
                "title": "Family Dentist",
                "content": "Tuesday 3pm checkup",
                "scope": "personal",
                "visibility": "org",  # must be forced to private!
                "upsert_key": "personal:dentist",
                "metadata": {"source_app": "hearth"},
            },
        )
        assert c_ing1 == 201 and ing1["ok"] is True
        assert ing1["forwarded"] is False
        assert ing1["memory"]["scope"] == "personal"
        assert ing1["memory"]["visibility"] == "private"
        assert len(upstream_hits) == 0, f"Personal ingest leaked to upstream: {upstream_hits}"

        # Upsert with same key returns 200 and upserted=True
        c_ing1b, ing1b = _http_json(
            f"{nx_base}/api/nexus/ingest",
            method="POST",
            body={
                "title": "Family Dentist",
                "content": "Wednesday 4pm checkup",
                "scope": "personal",
                "upsert_key": "personal:dentist",
            },
        )
        assert c_ing1b == 200 and ing1b["upserted"] is True
        personal_mem_id = ing1b["memory"]["id"]

        # Personal-only search: 0 upstream hits, provenance fields present
        c_sp, sp = _http_json(
            f"{nx_base}/api/nexus/search",
            method="POST",
            body={"query": "Dentist", "scopes": ["personal"]},
        )
        assert c_sp == 200 and sp["ok"] is True
        assert len(upstream_hits) == 0, "Personal-only search hit upstream!"
        assert len(sp["results"]) >= 1
        hit0 = sp["results"][0]
        for key in ("scope", "workspace_id", "source_app", "visibility", "author_sub"):
            assert key in hit0, f"Missing provenance key {key} in {hit0}"
        assert hit0["scope"] == "personal"

        # Invalid scopes -> 400
        c_bad_sc, _ = _http_json(
            f"{nx_base}/api/nexus/search",
            method="POST",
            body={"query": "Dentist", "scopes": ["nonexistent"]},
        )
        assert c_bad_sc == 400

        # Company ingest: forwarded to upstream
        c_ing2, ing2 = _http_json(
            f"{nx_base}/api/nexus/ingest",
            method="POST",
            body={
                "title": "Acme Q4 Playbook",
                "content": "Enterprise renewal strategy",
                "scope": "company",
                "workspace_id": "acme",
                "visibility": "team",
            },
        )
        assert c_ing2 == 201 and ing2["memory"]["scope"] == "company"
        assert ing2["forwarded"] is True and len(upstream_hits) >= 1

        # Two-step fail-closed promote via token
        c_p1, p1 = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": personal_mem_id},
        )
        assert c_p1 == 428 and p1["status"] == "confirmation_required"
        tok = p1["promote_token"]
        assert tok and p1["preview"]["from_scope"] == "personal"

        # Confirm missing -> 403
        c_nc, _ = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": personal_mem_id, "promote_token": tok},
        )
        assert c_nc == 403

        # Valid Step 2 -> 200
        c_p2, p2 = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": personal_mem_id, "promote_token": tok, "confirm": True, "workspace_id": "acme"},
        )
        assert c_p2 == 200 and p2["ok"] is True
        assert p2["memory"]["scope"] == "company"
        assert p2["receipt"]["promoted_via"] == "token"

        # Already company -> 409
        c_dup, _ = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": personal_mem_id},
        )
        assert c_dup == 409

        # Token reuse on another personal memory -> 403
        c_re, _ = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": "legacy-1", "promote_token": tok, "confirm": True},
        )
        assert c_re == 403

        # Decision Card promote flow: open -> 403, bogus -> 403, approved -> 200
        c_d1, d1 = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": "legacy-1", "request_decision": True},
        )
        assert c_d1 == 428 and d1.get("decision_id")
        dec_id = d1["decision_id"]

        c_open, _ = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": "legacy-1", "decision_id": dec_id},
        )
        assert c_open == 403

        c_bogus, _ = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": "legacy-1", "decision_id": "dec-nonexistent"},
        )
        assert c_bogus == 403

        decisions_db[dec_id]["status"] = "answered"
        decisions_db[dec_id]["answer"] = "approve"
        c_appr, appr = _http_json(
            f"{nx_base}/api/nexus/promote",
            method="POST",
            body={"memory_id": "legacy-1", "decision_id": dec_id},
        )
        assert c_appr == 200 and appr["receipt"]["promoted_via"] == "decision"

        # sync-hearth idempotency
        sp_dir = tmp_path / "hearth-spaces"
        sp_dir.mkdir()
        seed_f = tmp_path / "hearth-seed.json"
        seed_f.write_text(json.dumps({"scene": "cards", "cards": [{"id": "recipes", "title": "Recipes"}]}), encoding="utf-8")
        (sp_dir / "recipes.json").write_text(
            json.dumps({"kind": "tiles", "items": [{"title": "Sourdough"}]}),
            encoding="utf-8",
        )
        c_sh1, sh1 = _http_json(
            f"{nx_base}/api/nexus/sync-hearth",
            method="POST",
            body={"spaces_dir": str(sp_dir), "seed_file": str(seed_f)},
        )
        assert c_sh1 == 200 and sh1["ok"] is True and sh1["indexed"] >= 1
        c_sh2, sh2 = _http_json(
            f"{nx_base}/api/nexus/sync-hearth",
            method="POST",
            body={"spaces_dir": str(sp_dir), "seed_file": str(seed_f)},
        )
        assert c_sh2 == 200 and sh2["indexed"] == 0 and sh2["updated"] == 0 and sh2["skipped"] >= 1
    finally:
        nexus_srv.shutdown()
        nexus_srv.server_close()
        up_srv.shutdown()
        up_srv.server_close()
        h_srv.shutdown()
        h_srv.server_close()

    # Service cgroup limits
    svc_txt = NEXUS_SVC.read_text(encoding="utf-8")
    assert "ExecStart=%h/.local/bin/awnix-nexus-server" in svc_txt
    assert "MemoryHigh=256M" in svc_txt
    assert "MemoryMax=512M" in svc_txt
    assert "CPUQuota=40%" in svc_txt


# ---------------------------------------------------------------------------
# M3: ZeroAuthy + SalesCompel + openAW Workspace + BeadSpace Graph
# ---------------------------------------------------------------------------


def test_m3_enterprise_stack_zeroauthy_salescompel_import_and_beadspace(tmp_path: Path, monkeypatch):
    ent = _load_mod("awnix_enterprise_stack_m3", ENT_STACK)
    nx = _load_mod("awnix_nexus_server_m3", NEXUS_BIN)

    nexus_srv = nx.create_server(
        host="127.0.0.1",
        port=0,
        db_path=tmp_path / "m3-nexus.db",
        nexus_upstreams=[],
        retrieval_upstreams=[],
    )
    threading.Thread(target=nexus_srv.serve_forever, daemon=True).start()
    nx_base = f"http://127.0.0.1:{nexus_srv.server_address[1]}"
    monkeypatch.setenv("AITHER_NEXUS_URL", nx_base)

    try:
        # 1. Status probe: zero fabricated remote reachability
        st = ent.get_enterprise_status(
            zeroauthy_url="https://127.0.0.1:1",
            salescompel_url="http://127.0.0.1:1",
            home=tmp_path,
        )
        assert st["ok"] is True
        assert st["mode"] == "local-sovereign-ledger"
        assert st["zeroauthy"]["reachable"] is False
        assert st["salescompel"]["reachable"] is False

        # 2. Provisioning dry-run + real tmpdir (0600 key, 3-principal DSNs, zero secrets returned)
        prov_dry = ent.provision_enterprise_demo_configs(org="acme", home=tmp_path, dry_run=True)
        assert prov_dry["ok"] is True

        prov = ent.provision_enterprise_demo_configs(org="acme", home=tmp_path, dry_run=False)
        assert prov["ok"] is True
        prov_json = json.dumps(prov)
        assert "BEGIN PRIVATE KEY" not in prov_json
        assert "DATABASE_URL=postgres" not in prov_json

        cfg_dir = Path(prov["config_dir"])
        env_files = list(cfg_dir.glob("*.env"))
        assert env_files, "Expected staged .env files in enterprise config dir"
        combined_env = "\n".join(p.read_text(encoding="utf-8") for p in env_files)
        for dsn_var in ("MIGRATION_DATABASE_URL", "DATABASE_URL", "AUTH_DATABASE_URL"):
            assert dsn_var in combined_env, f"Missing 3-principal DSN {dsn_var}"

        # Master key / env secrets are 0600
        for p in cfg_dir.rglob("*"):
            if p.is_file() and (p.suffix in (".key", ".env") or "master" in p.name):
                mode = stat.S_IMODE(p.stat().st_mode)
                assert (mode & 0o077) == 0, f"Secret file {p} too permissive: {oct(mode)}"

        unit_dir = tmp_path / ".config" / "systemd" / "user"
        assert (unit_dir / "aither-zeroauthy.service").is_file()
        assert (unit_dir / "aither-salescompel.service").is_file()

        # 3. SalesCompel CRUD + seed_demo + Nexus company sync (zero personal leak)
        seeded = ent.salescompel_seed_demo(org="acme", home=tmp_path)
        assert seeded["ok"] is True and seeded.get("deals_created", 0) >= 3

        created = ent.salescompel_create_deal(
            {"name": "Globex Expansion", "account_name": "Globex Corp", "amount": 85000, "stage": "proposal", "owner": "alex"},
            home=tmp_path,
        )
        assert created["ok"] is True and created["deal"]["amount"] == 85000.0
        did = created["deal"]["id"]

        updated = ent.salescompel_update_deal(did, {"stage": "negotiation", "probability": 80}, home=tmp_path)
        assert updated["ok"] is True and updated["deal"]["stage"] == "negotiation"

        listed = ent.salescompel_list_deals(stage="negotiation", home=tmp_path)
        assert listed["ok"] is True and any(d["id"] == did for d in listed["deals"])

        accts = ent.salescompel_list_accounts(home=tmp_path)
        assert accts["ok"] is True and any(a["name"] == "Globex Corp" for a in accts["accounts"])

        # Verify deal synced to Nexus company scope ONLY (zero personal leak)
        c_comp, r_comp = _http_json(f"{nx_base}/api/nexus/search", method="POST", body={"query": "Globex", "scopes": ["company"]})
        assert c_comp == 200 and len(r_comp["results"]) >= 1
        c_pers, r_pers = _http_json(f"{nx_base}/api/nexus/search", method="POST", body={"query": "Globex", "scopes": ["personal"]})
        assert c_pers == 200 and len(r_pers["results"]) == 0

        # 4. Salesforce JSON + CSV import (idempotent on external_id)
        sf_json = [
            {"Id": "006SF001", "Name": "Initech Annual", "AccountName": "Initech", "Amount": 42000, "StageName": "Proposal/Price Quote"},
        ]
        imp1 = ent.salescompel_import_salesforce(sf_json, home=tmp_path)
        assert imp1["ok"] is True and imp1["count"] >= 1
        sf_csv = "Id,Name,AccountName,Amount,StageName\n006SF001,Initech Annual,Initech,45000,Negotiation/Review\n006SF002,Soylent Pilot,Soylent,19000,Qualification\n"
        imp2 = ent.salescompel_import_salesforce(sf_csv, home=tmp_path)
        assert imp2["ok"] is True and imp2["count"] >= 2

        all_deals = ent.salescompel_list_deals(home=tmp_path)["deals"]
        sf1_matches = [d for d in all_deals if d.get("external_id") == "006SF001"]
        assert len(sf1_matches) == 1 and sf1_matches[0]["amount"] == 45000.0

        # 5. BeadSpace enterprise graph contract
        graph = ent.get_beadspace_enterprise_graph(home=tmp_path)
        assert graph["ok"] is True
        assert isinstance(graph["nodes"], list) and len(graph["nodes"]) >= 4
        assert isinstance(graph["edges"], list)
        assert graph["summary"]["deals"] >= 5
        assert graph["summary"]["pipeline_total"] >= 85000
        assert any(n.get("source") == "salescompel" for n in graph["nodes"])
    finally:
        nexus_srv.shutdown()
        nexus_srv.server_close()

    st_cli = subprocess.run([sys.executable, str(ENT_STACK), "--self-test"], capture_output=True, text=True, timeout=15, check=False)
    assert st_cli.returncode == 0, st_cli.stderr


# ---------------------------------------------------------------------------
# Hearth (:47942) & UprizeOS (:47940) Loopback Endpoints + CSRF Guards
# ---------------------------------------------------------------------------


def test_hearth_and_uprize_loopback_platform_endpoints_and_csrf_guards(tmp_path: Path, monkeypatch):
    nx = _load_mod("awnix_nexus_server_loop", NEXUS_BIN)
    hd = _load_mod("awnix_hearth_desktop_loop", HEARTH_BIN)
    up = _load_mod("awnix_uprize_desktop_loop", UPRIZE_BIN)

    nexus_srv = nx.create_server(
        host="127.0.0.1",
        port=0,
        db_path=tmp_path / "loop-nexus.db",
        nexus_upstreams=[],
        retrieval_upstreams=[],
    )
    threading.Thread(target=nexus_srv.serve_forever, daemon=True).start()
    nx_base = f"http://127.0.0.1:{nexus_srv.server_address[1]}"

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AITHER_NEXUS_URL", nx_base)
    monkeypatch.delenv("AITHER_TEST_OFFLINE", raising=False)
    monkeypatch.setattr(hd, "NEXUS_BASE_URL", nx_base)
    if hasattr(up, "NEXUS_BASE_URL"):
        monkeypatch.setattr(up, "NEXUS_BASE_URL", nx_base)

    # Seed one personal memory in live temp Nexus
    _, ing = _http_json(
        f"{nx_base}/api/nexus/ingest",
        method="POST",
        body={"title": "Personal Draft", "content": "Launch notes", "scope": "personal"},
    )
    mem_id = ing["memory"]["id"]

    hearth_srv = hd.HearthLocalWebServer(
        web_dir=LINUX_DIR / "hearth-web",
        port=0,
        state_path=tmp_path / "hearth-seed.json",
        spaces_dir=tmp_path / "hearth-spaces",
        home=tmp_path,
        on_action=lambda _argv: True,
    )
    uprize_srv = up.UprizeLocalWebServer(web_dir=None, port=0)

    h_base = hearth_srv.start().rstrip("/")
    u_base = uprize_srv.start().rstrip("/")
    try:
        # --- Hearth endpoints ---
        assert _http_json(f"{h_base}/api/extensions?kind=all")[0] == 200
        assert _http_json(f"{h_base}/api/posture")[0] == 200
        c_hbs, hbs = _http_json(f"{h_base}/api/brain/status")
        assert c_hbs == 200 and hbs["ok"] is True and hbs["nexus_up"] is True

        c_hbq, hbq = _http_json(f"{h_base}/api/brain/search", method="POST", body={"query": "Launch", "scopes": ["personal"]})
        assert c_hbq == 200 and hbq["ok"] is True and len(hbq["results"]) >= 1

        c_hp1, hp1 = _http_json(f"{h_base}/api/brain/promote", method="POST", body={"memory_id": mem_id})
        assert c_hp1 == 428 and hp1.get("promote_token")
        c_hp2, hp2 = _http_json(
            f"{h_base}/api/brain/promote",
            method="POST",
            body={"memory_id": mem_id, "promote_token": hp1["promote_token"], "confirm": True},
        )
        assert c_hp2 == 200 and hp2["ok"] is True

        assert _http_json(f"{h_base}/api/enterprise/status")[0] == 200
        c_hd_post, hd_post = _http_json(
            f"{h_base}/api/enterprise/salescompel/deals",
            method="POST",
            body={"name": "Hearth Deal", "account_name": "SunCo", "amount": 12000, "stage": "qualification"},
        )
        assert c_hd_post == 200 and hd_post["ok"] is True
        c_hd_get, hd_get = _http_json(f"{h_base}/api/enterprise/salescompel/deals")
        assert c_hd_get == 200 and any(d["name"] == "Hearth Deal" for d in hd_get["deals"])

        # Cross-origin & cross-site CSRF guards on Hearth
        assert _http_json(
            f"{h_base}/api/brain/promote",
            method="POST",
            body={"memory_id": "x"},
            headers={"Origin": "https://evil.example"},
        )[0] == 403
        assert _http_json(
            f"{h_base}/api/extensions/action",
            method="POST",
            body={"kind": "pack", "item_id": "x", "action": "info"},
            headers={"Sec-Fetch-Site": "cross-site"},
        )[0] == 403

        # --- UprizeOS endpoints ---
        assert _http_json(f"{u_base}/api/extensions?kind=all")[0] == 200
        assert _http_json(f"{u_base}/api/posture")[0] == 200
        c_ubs, ubs = _http_json(f"{u_base}/api/brain/status")
        assert c_ubs == 200 and ubs["ok"] is True

        # Seed a fresh personal memory for UprizeOS promote gate check
        _, ing2 = _http_json(
            f"{nx_base}/api/nexus/ingest",
            method="POST",
            body={"title": "Uprize Memo", "content": "Pipeline review", "scope": "personal"},
        )
        mem_id2 = ing2["memory"]["id"]
        c_up1, up1 = _http_json(f"{u_base}/api/brain/promote", method="POST", body={"memory_id": mem_id2})
        assert c_up1 == 428 and up1.get("promote_token")
        c_up2, up2 = _http_json(
            f"{u_base}/api/brain/promote",
            method="POST",
            body={"memory_id": mem_id2, "promote_token": up1["promote_token"], "confirm": True},
        )
        assert c_up2 == 200 and up2["ok"] is True

        assert _http_json(f"{u_base}/api/enterprise/status")[0] == 200
        c_ud, ud = _http_json(
            f"{u_base}/api/enterprise/salescompel/deals",
            method="POST",
            body={"name": "Uprize Enterprise", "account_name": "Northstar", "amount": 95000, "stage": "proposal"},
        )
        assert c_ud == 200 and ud["ok"] is True
        u_did = ud["deal"]["id"]
        c_upatch, upatch = _http_json(
            f"{u_base}/api/enterprise/salescompel/deals/{u_did}",
            method="PATCH",
            body={"stage": "closed_won"},
        )
        assert c_upatch == 200 and upatch["deal"]["stage"] == "closed_won"

        c_gr, gr = _http_json(f"{u_base}/api/agents/graph")
        assert c_gr == 200 and isinstance(gr.get("nodes"), list)
        assert any(n.get("source") == "salescompel" for n in gr["nodes"])

        # Cross-origin & cross-site CSRF guards on UprizeOS
        assert _http_json(
            f"{u_base}/api/brain/promote",
            method="POST",
            body={"memory_id": "x"},
            headers={"Origin": "https://evil.example"},
        )[0] == 403
        assert _http_json(
            f"{u_base}/api/enterprise/salescompel/deals",
            method="POST",
            body={"name": "evil"},
            headers={"Sec-Fetch-Site": "cross-site"},
        )[0] == 403

        # Hearth offline promote gate must return 503 nexus_offline (never fabricated 200)
        monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
        c_off1, off1 = _http_json(f"{h_base}/api/brain/promote", method="POST", body={"memory_id": "hearth:off1"})
        assert c_off1 == 428 and off1.get("promote_token")
        c_off2, off2 = _http_json(
            f"{h_base}/api/brain/promote",
            method="POST",
            body={"memory_id": "hearth:off1", "promote_token": off1["promote_token"], "confirm": True},
        )
        assert c_off2 == 503 and off2.get("ok") is False and off2.get("error") == "nexus_offline"
    finally:
        hearth_srv.stop()
        uprize_srv.stop()
        nexus_srv.shutdown()
        nexus_srv.server_close()


# ---------------------------------------------------------------------------
# A2UI Live Presets, Fleet Checkin Manifest, Boot Profiles, Mako Fix & Hygiene
# ---------------------------------------------------------------------------


def test_a2ui_hearth_skin_live_presets_fleet_manifest_mako_and_hygiene(tmp_path: Path):
    a2ui = _load_mod("awnix_a2ui_host_m3", A2UI_BIN)
    fc = _load_mod("awnix_fleet_checkin_m3", FLEET_BIN)
    ad = _load_mod("aither_desktop_m3", AITHER_DESKTOP_BIN)
    ent = _load_mod("awnix_enterprise_stack_a2ui_test", ENT_STACK)

    # Hearth amber skin in A2UI host
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    th_dir.mkdir(parents=True)
    (tmp_path / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"ui_shell": "hearth"}), encoding="utf-8")
    (th_dir / "darkglass-live.json").write_text(json.dumps({"ui_shell": "hearth", "accent": "#f4a261"}), encoding="utf-8")
    skin = a2ui._read_active_brand_skin(home=tmp_path)
    assert skin["skin"] == "hearth" and skin["accent"].upper() == "#F4A261"

    # Seed local SalesCompel ledger and confirm build_window_spec enriches presets dynamically
    ent.salescompel_seed_demo(org="acme", home=tmp_path)
    sc_spec = a2ui.build_window_spec("open salescompel", app="salescompel", home=tmp_path)
    za_spec = a2ui.build_window_spec("open zeroauthy", app="zeroauthy", home=tmp_path)
    assert sc_spec.get("status") == "ready" and "$" in json.dumps(sc_spec)
    assert za_spec.get("status") == "ready" and "ZeroAuthy" in json.dumps(za_spec)

    # Fleet checkin manifest covers all new Checkpoint 1 artifacts
    for required in ("awnix_extensions_api.py", "awnix_enterprise_stack.py", "awnix-nexus-server", "awzeal-model-posture"):
        assert required in fc.BIN_FILES, f"Missing {required} from fleet-checkin BIN_FILES"

    # aither-desktop boot profiles + #72 mako notification fix
    assert "aither-nexus.service" in ad.BOOT_PROFILES["desktop"]["units"]
    assert "enterprise-demo" in ad.BOOT_PROFILES
    ent_units = ad.BOOT_PROFILES["enterprise-demo"]["units"]
    assert "aither-zeroauthy.service" in ent_units and "aither-salescompel.service" in ent_units

    mako_txt = ad.render_mako_conf({"preset": "hearth", "bg_surface": "#050404", "fg": "#f5efe6", "accent": "#f4a261", "border": "#f4a261"})
    idx_fairy = mako_txt.find("[mode=fairy-active]")
    idx_rec = mako_txt.find("[mode=fairy-active app-name=awnix-record]")
    assert idx_fairy != -1 and idx_rec != -1 and idx_rec > idx_fairy
    assert "invisible=0" in mako_txt[idx_rec : idx_rec + 120]

    # Strict static hygiene across all Checkpoint 1 files
    audit = [
        EXT_API,
        ENT_STACK,
        POSTURE_BIN,
        NEXUS_BIN,
        NEXUS_SVC,
        HEARTH_BIN,
        LINUX_DIR / "hearth-web" / "index.html",
        LINUX_DIR / "hearth-web" / "hearth.css",
        LINUX_DIR / "hearth-web" / "hearth.js",
        UPRIZE_BIN,
        A2UI_BIN,
        FLEET_BIN,
        AITHER_DESKTOP_BIN,
    ]
    for p in audit:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {p}"
        txt = raw.decode("utf-8")
        assert "/home/wzns" not in txt, f"Hardcoded /home/wzns in {p}"
        assert "/run/user/1000" not in txt, f"Hardcoded /run/user/1000 in {p}"
        assert "Aether" not in txt, f"Disallowed 'Aether' spelling in {p}"
        assert "EventSequenceState.CLAIMED" not in txt, f"Disallowed CLAIMED in {p}"
