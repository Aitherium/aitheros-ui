"""Comprehensive Checkpoint 2 (M4A + M4B + M4C + M5 + M6) End-to-End Verification Suite:
- M4C: Hardware-adaptive Aither model family ladder (AitherCore 3B/8B/14B MoLoRA, AitherBits 4B-v3 SkyDive,
       AitherZeal 35B, AitherApex 552B) + on-disk GGUFs/LoRAs + 4 MoLoRA specialists.
- M4B: Local AitherSearch (:8114) bootstrap + self-test + cgroups, and AitherNexus (:8225) Unified Local
       Intelligence Hub (web/deep/unified search, async research + save-to-brain 428 gate, browse, awm, awgraph).
- M4A + M5: 10-minute enterprise detether journey (ZeroAuthy + SalesCompel -> AitherOne Proposal ->
       ArtCraft VRAM lease -> Obscura -> fail-closed 428 AitherMail -> A2A BeadSpace -> SkyDive/awdive).
- M5 Dynamic MCP-to-UI (`awnix-a2ui-host :9454` projection + loopback-only invoke + F1-F10 hotbar),
  Hearth (:47942) & UprizeOS (:47940) CP2 loopback bridges + CSRF guards, fleet-checkin/boot-profile
  registration, and strict static hygiene across all Checkpoint 2 artifacts.
"""
from __future__ import annotations

import http.server
import importlib.machinery
import importlib.util
import json
import os
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent

SEARCH_BIN = LINUX_DIR / "awnix-aithersearch"
SEARCH_SVC = LINUX_DIR / "aither-search.service"
POSTURE_BIN = LINUX_DIR / "awzeal-model-posture"
EXT_API = LINUX_DIR / "awnix_extensions_api.py"
ENT_STACK = LINUX_DIR / "awnix_enterprise_stack.py"
NEXUS_BIN = LINUX_DIR / "awnix-nexus-server"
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
    timeout: float = 6.0,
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


def _start_stub(handler_cls) -> Tuple[_ThreadingServer, str]:
    srv = _ThreadingServer(("127.0.0.1", 0), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host, port = srv.server_address
    return srv, f"http://{host}:{port}"


# ---------------------------------------------------------------------------
# M4C: Aither Model Family Ladder & MoLoRA Specialists
# ---------------------------------------------------------------------------


def test_m4c_aither_model_family_ladder_and_molora_specialists(tmp_path: Path):
    model_dir = tmp_path / ".local" / "share" / "awnix" / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    seed_files = [
        "AitherCore-3B-Hadamard-PTQ2_A32.gguf",
        "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf",
        "AitherCore-8B-Hadamard-PTQ2_A32.gguf",
        "AitherCore-14B-Hadamard-PTQ2_A32.gguf",
        "AitherCore-14B-EmpiricalVerifier-LoRA.gguf",
        "AitherBits-4B-v3-MolmoWeb2-LoRA.gguf",
        "AitherZeal-35B-128E-v3-Hadamard-Zipf.gguf",
        "AitherZeal-35B-v2-PTQ1_0-MoTE.gguf",
        "Ternary-Bonsai-2-4B-PTQ1_0.gguf",
        "Ternary-Bonsai-2.5-27B-PTQ1_0.gguf",
    ]
    for fn in seed_files:
        with (model_dir / fn).open("wb") as fh:
            fh.truncate(2 * 1024 * 1024)

    rt_dir = tmp_path / "rt"
    rt_dir.mkdir(exist_ok=True)

    def _probe(gpu: Dict[str, Any], ram_gb: str) -> Dict[str, Any]:
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "XDG_RUNTIME_DIR": str(rt_dir),
            "AWZEAL_MODEL_DIR": str(model_dir),
            "AWZEAL_SKIP_SYSTEMCTL": "1",
            "AWZEAL_FAKE_GPU_JSON": json.dumps(gpu),
            "AWZEAL_FAKE_RAM_GB": ram_gb,
        }
        p = subprocess.run(["bash", str(POSTURE_BIN), "auto", "--json"], env=env, capture_output=True, text=True, timeout=10, check=False)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)

    doc_12g = _probe({"vendor": "nvidia", "name": "RTX 5070 Laptop", "vram_total_mb": 12288, "vram_free_mb": 11500}, "32")
    assert doc_12g["ok"] is True
    assert isinstance(doc_12g.get("aither_family"), list) and len(doc_12g["aither_family"]) >= 6
    fam_postures = {x["posture"] for x in doc_12g["aither_family"]}
    for p_id in ("aithercore-3b", "skydive-4b-omni", "aithercore-8b", "aithercore-14b-molora", "zeal-35b-128e-omni", "aitherapex-552b"):
        assert p_id in fam_postures, f"Missing {p_id} in aither_family"
    assert isinstance(doc_12g.get("on_disk_ggufs"), list) and len(doc_12g["on_disk_ggufs"]) >= 8
    assert any("EmpiricalVerifier" in l for l in (doc_12g.get("on_disk_loras") or []))
    spec_ids = {s["id"] for s in (doc_12g.get("specialists") or [])}
    assert {"aithercore/scout", "aithercore/ignis", "aithercore/aither", "aithercore/auto"} <= spec_ids

    # 8 GB GPU fits AitherCore-14B MoLoRA (~6.9 GiB) or AitherCore-8B
    doc_8g = _probe({"vendor": "nvidia", "name": "RTX 4060", "vram_total_mb": 8192, "vram_free_mb": 7800}, "16")
    assert doc_8g["recommended"] in ("aithercore-14b-molora", "aithercore-8b", "full-27b")

    # 4 GB GPU fits AitherCore-3B / SkyDive-4B-Omni
    doc_4g = _probe({"vendor": "nvidia", "name": "GTX 1650", "vram_total_mb": 4096, "vram_free_mb": 3800}, "16")
    assert doc_4g["recommended"] in ("aithercore-8b", "skydive-4b-omni", "aithercore-3b", "aithercore-3b-mixed")


# ---------------------------------------------------------------------------
# M4B: Local AitherSearch (:8114) & Nexus Unified Local Intelligence Hub
# ---------------------------------------------------------------------------


def test_m4b_local_aithersearch_and_nexus_unified_intelligence_hub(tmp_path: Path, monkeypatch):
    # 1. awnix-aithersearch --bootstrap-config + --self-test + systemd cgroups
    env_bs = {**os.environ, "HOME": str(tmp_path)}
    p_bs = subprocess.run([sys.executable, str(SEARCH_BIN), "--bootstrap-config"], env=env_bs, capture_output=True, text=True, timeout=10, check=False)
    assert p_bs.returncode == 0, p_bs.stderr
    awf_cfg = json.loads((tmp_path / ".aither" / "awfind.json").read_text(encoding="utf-8"))
    awb_cfg = json.loads((tmp_path / ".aither" / "awbrowse.json").read_text(encoding="utf-8"))
    assert awf_cfg["url"] == "http://127.0.0.1:8114"
    assert awb_cfg["url"] == "http://127.0.0.1:3000"

    p_st = subprocess.run([sys.executable, str(SEARCH_BIN), "--self-test"], env=env_bs, capture_output=True, text=True, timeout=15, check=False)
    assert p_st.returncode == 0, p_st.stderr

    svc_txt = SEARCH_SVC.read_text(encoding="utf-8")
    assert "MemoryHigh=512M" in svc_txt and "MemoryMax=1G" in svc_txt and "CPUQuota=60%" in svc_txt
    assert "--bootstrap-config" in svc_txt and "awnix-aithersearch" in svc_txt

    # 2. Stub local AitherSearch + stub local web page
    class _SearchAndWebStub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):
            if self.path == "/health":
                out = json.dumps({"status": "healthy", "service": "AitherSearch"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
            html = b"<html><head><title>Acme Sovereign Docs</title></head><body><h1>Sovereign Hub</h1><a href='/pricing'>Pricing</a></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            q = body.get("query") or body.get("question") or "aither"
            if "research" in self.path:
                res = {
                    "ok": True,
                    "answer": f"Deep local research synthesis for {q}",
                    "report_md": f"# Report: {q}\n\nSovereign finding.",
                    "citations": [{"title": "Local Doc", "url": "http://127.0.0.1/doc", "snippet": "Verified locally"}],
                }
            else:
                res = {
                    "query": q,
                    "answer": f"Quick answer for {q}",
                    "results": [{"title": f"Result for {q}", "url": "http://127.0.0.1/doc", "snippet": "Matched locally", "score": 0.95, "source": "local"}],
                    "citations": [{"title": "Local Doc", "url": "http://127.0.0.1/doc", "snippet": "Matched locally"}],
                }
            raw = json.dumps(res).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    stub_srv, stub_url = _start_stub(_SearchAndWebStub)
    monkeypatch.setenv("AITHER_SEARCH_URL", stub_url)
    monkeypatch.setenv("OBSCURA_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AWBROWSE_URL", "http://127.0.0.1:1")

    nx = _load_mod("awnix_nexus_cp2", NEXUS_BIN)
    orig_find_cli = nx._find_cli
    monkeypatch.setattr(nx, "_find_cli", lambda name: None if name == "awresearch" else orig_find_cli(name))
    nx_srv = nx.create_server(host="127.0.0.1", port=0, db_path=tmp_path / "cp2-nexus.db", nexus_upstreams=[], retrieval_upstreams=[])
    threading.Thread(target=nx_srv.serve_forever, daemon=True).start()
    nx_base = f"http://127.0.0.1:{nx_srv.server_address[1]}"

    try:
        # Seed personal note
        _http_json(f"{nx_base}/api/nexus/ingest", method="POST", body={"title": "Sovereign Plan", "content": "Detether from SaaS", "scope": "personal"})

        # Web + deep + unified search
        c_w, r_w = _http_json(f"{nx_base}/api/search/web", method="POST", body={"query": "Sovereign", "limit": 5})
        assert c_w == 200 and r_w["ok"] is True and r_w["count"] >= 1
        assert _http_json(f"{nx_base}/api/search/web", method="POST", body={"query": ""})[0] == 400

        c_d, r_d = _http_json(f"{nx_base}/api/search/deep", method="POST", body={"query": "Sovereign"})
        assert c_d == 200 and r_d["ok"] is True

        c_u, r_u = _http_json(f"{nx_base}/api/search/unified", method="POST", body={"query": "Sovereign", "scopes": ["personal"], "include": ["nexus", "web"]})
        assert c_u == 200 and r_u["ok"] is True
        assert "nexus" in r_u["sources_used"] and "web" in r_u["sources_used"]
        assert r_u["count"] >= 2

        # Async research + poll + save-to-brain (personal 201, company 428 -> 200 -> 403 reuse)
        c_rs, r_rs = _http_json(f"{nx_base}/api/research/start", method="POST", body={"question": "Zero-cloud sovereign CRM", "depth": "standard"})
        assert c_rs == 202 and r_rs["ok"] is True and r_rs["job_id"]
        jid = r_rs["job_id"]

        assert _http_json(f"{nx_base}/api/research/status/does-not-exist")[0] == 404
        st_doc = {}
        for _ in range(30):
            c_st, st_doc = _http_json(f"{nx_base}/api/research/status/{jid}")
            assert c_st == 200
            if st_doc.get("status") in ("completed", "failed"):
                break
            time.sleep(0.15)
        assert st_doc.get("status") == "completed"

        c_sp, r_sp = _http_json(f"{nx_base}/api/research/save-to-brain", method="POST", body={"job_id": jid, "scope": "personal"})
        assert c_sp == 201 and r_sp["ok"] is True and r_sp["scope"] == "personal"

        c_sc1, r_sc1 = _http_json(f"{nx_base}/api/research/save-to-brain", method="POST", body={"job_id": jid, "scope": "company", "workspace_id": "acme"})
        assert c_sc1 == 428 and r_sc1.get("promote_token")
        tok = r_sc1["promote_token"]
        c_sc2, r_sc2 = _http_json(
            f"{nx_base}/api/research/save-to-brain",
            method="POST",
            body={"job_id": jid, "scope": "company", "workspace_id": "acme", "promote_token": tok, "confirm": True},
        )
        assert c_sc2 == 200 and r_sc2["ok"] is True and r_sc2["scope"] == "company"
        c_reuse, _ = _http_json(
            f"{nx_base}/api/research/save-to-brain",
            method="POST",
            body={"job_id": jid, "scope": "company", "promote_token": tok, "confirm": True},
        )
        assert c_reuse == 403

        # Browse (invalid URL -> 400; local stub page -> 200 via http-fetch fallback)
        assert _http_json(f"{nx_base}/api/browse", method="POST", body={"url": "not-a-url"})[0] == 400
        c_br, r_br = _http_json(f"{nx_base}/api/browse", method="POST", body={"url": f"{stub_url}/docs"})
        assert c_br == 200 and r_br["ok"] is True and "Acme Sovereign Docs" in (r_br.get("title") or "")

        # awm + awgraph endpoints return valid structured dicts (never crash)
        assert _http_json(f"{nx_base}/api/awm/recall", method="POST", body={"query": "test"})[0] == 200
        assert _http_json(f"{nx_base}/api/graph/query", method="POST", body={"query": "nexus"})[0] == 200
        assert _http_json(f"{nx_base}/api/graph/stats")[0] == 200
    finally:
        nx_srv.shutdown()
        nx_srv.server_close()
        stub_srv.shutdown()
        stub_srv.server_close()


# ---------------------------------------------------------------------------
# M4A + M5: 10-Minute Enterprise Detether E2E Journey
# ---------------------------------------------------------------------------


def test_m4a_m5_enterprise_detether_aitherone_artcraft_obscura_aithermail_a2a_skydive(tmp_path: Path, monkeypatch):
    ent = _load_mod("awnix_enterprise_stack_cp2", ENT_STACK)
    nx = _load_mod("awnix_nexus_ent_cp2", NEXUS_BIN)

    nx_srv = nx.create_server(host="127.0.0.1", port=0, db_path=tmp_path / "ent-nexus.db", nexus_upstreams=[], retrieval_upstreams=[])
    threading.Thread(target=nx_srv.serve_forever, daemon=True).start()
    nx_base = f"http://127.0.0.1:{nx_srv.server_address[1]}"
    monkeypatch.setenv("AITHER_NEXUS_URL", nx_base)

    # Stub AitherMail server for verified Step-2 delivery
    mail_sent: List[Dict[str, Any]] = []

    class _MailStub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            mail_sent.append(body)
            raw = json.dumps({"ok": True, "id": "msg-101"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    mail_srv, mail_url = _start_stub(_MailStub)
    try:
        # 1. Provision + seed + Salesforce CSV import
        prov = ent.provision_enterprise_demo_configs(org="acme", home=tmp_path, dry_run=False)
        assert prov["ok"] is True
        ent.salescompel_seed_demo(org="acme", home=tmp_path)
        imp = ent.salescompel_import_salesforce(
            "Id,Name,AccountName,Amount,StageName\n006DT01,Acme Sovereign Rollout,Acme Corp,125000,Proposal/Price Quote\n",
            home=tmp_path,
        )
        assert imp["ok"] is True and imp["count"] >= 1
        deals = ent.salescompel_list_deals(home=tmp_path)["deals"]
        deal = next(d for d in deals if d.get("external_id") == "006DT01")

        # 2. AitherOne Proposal (honest offline draft fallback when :8224 closed)
        prop = ent.create_aitherone_proposal(deal_id=deal["id"], context={"notes": "Include 99.9% local SLA"}, home=tmp_path, aitherone_url="http://127.0.0.1:1")
        assert prop["ok"] is True and "Acme Sovereign Rollout" in prop["content_md"]
        assert prop["aitherone_live"] is False

        # 3. ArtCraft status + VRAM lease dry-run
        ac = ent.artcraft_status_and_render(prompt="Acme hero banner", lease_vram=True, dry_run=True, home=tmp_path, artcraft_url="http://127.0.0.1:1")
        assert ac["ok"] is True and ac["reachable"] is False

        # 4. Obscura non-blocking status
        ob = ent.obscura_status_and_task(url="http://127.0.0.1:1", action="status", home=tmp_path, obscura_url="http://127.0.0.1:1", awdesk_url="http://127.0.0.1:1")
        assert ob["ok"] is True and ob["reachable"] is False

        # 5. AitherMail fail-closed 428 -> 503 offline (never fabricates 200) -> 200 live -> 403 reuse
        m1 = ent.aithermail_send("cfo@acme.example", "Proposal Ready", "Attached.", home=tmp_path, mail_url="http://127.0.0.1:1")
        assert m1["http_status"] == 428 and m1.get("confirm_token")
        tok_off = m1["confirm_token"]

        m_noconf = ent.aithermail_send("cfo@acme.example", "Proposal Ready", "Attached.", confirm_token=tok_off, confirm=False, home=tmp_path, mail_url="http://127.0.0.1:1")
        assert m_noconf["http_status"] == 403

        m_off = ent.aithermail_send("cfo@acme.example", "Proposal Ready", "Attached.", confirm_token=tok_off, confirm=True, home=tmp_path, mail_url="http://127.0.0.1:1")
        assert m_off["http_status"] == 503 and m_off["ok"] is False

        m_live1 = ent.aithermail_send("cfo@acme.example", "Proposal Ready", "Attached.", home=tmp_path, mail_url=mail_url)
        assert m_live1["http_status"] == 428 and m_live1.get("confirm_token")
        tok_live = m_live1["confirm_token"]
        m_live2 = ent.aithermail_send("cfo@acme.example", "Proposal Ready", "Attached.", confirm_token=tok_live, confirm=True, home=tmp_path, mail_url=mail_url)
        assert m_live2["http_status"] == 200 and m_live2["ok"] is True and m_live2["sent"] is True
        assert len(mail_sent) == 1

        m_reuse = ent.aithermail_send("cfo@acme.example", "Proposal Ready", "Attached.", confirm_token=tok_live, confirm=True, home=tmp_path, mail_url=mail_url)
        assert m_reuse["http_status"] == 403

        # 6. A2A delegation -> persisted into BeadSpace enterprise graph
        a2a = ent.a2a_delegate("atlas", "Verify Acme compliance matrix", workspace="acme", home=tmp_path)
        assert a2a["ok"] is True and a2a["task_id"]
        graph = ent.get_beadspace_enterprise_graph(home=tmp_path)
        assert graph["ok"] is True
        assert any(n.get("source") == "a2a" or "atlas" in str(n.get("assignee") or "").lower() for n in graph["nodes"])

        # 7. SkyDive vs awdive dispatch — hermetic: NEVER drive the live desktop (:9452) or live Obscura (:3000)
        drive_goals: List[Dict[str, Any]] = []

        class _AwdiveStub(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def _send(self, payload: Dict[str, Any], code: int = 200) -> None:
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._send({"ok": True, "service": "awdive-stub"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or "0")
                drive_goals.append(json.loads(self.rfile.read(n).decode("utf-8") or "{}"))
                self._send({"ok": True, "accepted": True}, code=202)

        dive_srv, dive_url = _start_stub(_AwdiveStub)
        closed_obscura = "http://127.0.0.1:1"
        try:
            # Offline Obscura + URL => honest not-dispatched (never fabricated)
            sd1 = ent.skydive_dispatch(target="skydive", task="Inspect Salesforce export", url="https://crm.example", home=tmp_path, obscura_url=closed_obscura)
            assert sd1["target"] == "skydive" and sd1["ok"] is False and sd1["dispatched"] is False
            # No URL => status-only SkyDive readiness
            sd1b = ent.skydive_dispatch(target="skydive", task="Readiness check", home=tmp_path, obscura_url=closed_obscura)
            assert sd1b["ok"] is True and sd1b["dispatched"] is False
            # awdive drive goes ONLY to the local stub
            sd2 = ent.skydive_dispatch(target="awdive", task="Open terminal", home=tmp_path, awdive_url=dive_url)
            assert sd2["ok"] is True and sd2["target"] == "awdive" and sd2["dispatched"] is True
            assert drive_goals and drive_goals[-1].get("goal") == "Open terminal"
            # awdive offline => honest 'awdive_offline', never dispatched
            sd3 = ent.skydive_dispatch(target="awdive", task="Open terminal", home=tmp_path, awdive_url="http://127.0.0.1:1")
            assert sd3["ok"] is False and sd3["dispatched"] is False
        finally:
            dive_srv.shutdown()
            dive_srv.server_close()
    finally:
        nx_srv.shutdown()
        nx_srv.server_close()
        mail_srv.shutdown()
        mail_srv.server_close()


# ---------------------------------------------------------------------------
# M5 Dynamic MCP-to-UI + Hearth & UprizeOS CP2 Loopback Bridges + Hygiene
# ---------------------------------------------------------------------------


def test_m5_mcp_to_ui_hearth_uprize_cp2_bridges_and_hygiene(tmp_path: Path, monkeypatch):
    a2ui = _load_mod("awnix_a2ui_cp2", A2UI_BIN)
    fc = _load_mod("awnix_fleet_cp2", FLEET_BIN)
    ad = _load_mod("aither_desktop_cp2", AITHER_DESKTOP_BIN)
    nx = _load_mod("awnix_nexus_cp2_br", NEXUS_BIN)
    hd = _load_mod("awnix_hearth_cp2_br", HEARTH_BIN)
    up = _load_mod("awnix_uprize_cp2_br", UPRIZE_BIN)

    # 1. Dynamic MCP-to-UI projection + F1-F10 hotbar + loopback-only gateway invoke
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    th_dir.mkdir(parents=True)
    (tmp_path / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"ui_shell": "hearth"}), encoding="utf-8")
    (th_dir / "darkglass-live.json").write_text(json.dumps({"ui_shell": "hearth", "accent": "#f4a261"}), encoding="utf-8")

    proj_file = tmp_path / "active-window-projection.json"
    spec = a2ui.project_mcp_ui_spec(
        {
            "pack": "salescompel",
            "tool": "salescompel.create_deal",
            "schema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "title": "Deal Name"},
                    "amount": {"type": "number", "title": "Amount USD"},
                },
                "required": ["name"],
            },
        },
        home=tmp_path,
        projection_path=proj_file,
    )
    assert spec["kind"] == "mcp_ui"
    assert spec["accent"].upper() == "#F4A261"
    assert spec["tools"] and spec["tools"][0]["fields"]
    assert proj_file.is_file()

    # Non-loopback gateway must be rejected 403
    c_bad_gw, _ = a2ui.invoke_mcp_tool("salescompel.create_deal", {"name": "X"}, gateway_url="https://evil.example")
    assert c_bad_gw == 403

    # Local stub MCP JSON-RPC gateway invocation -> 200
    class _McpStub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            raw = json.dumps({"jsonrpc": "2.0", "id": "1", "result": {"content": [{"type": "text", "text": "Deal created"}]}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    mcp_srv, mcp_url = _start_stub(_McpStub)
    monkeypatch.delenv("AITHER_TEST_OFFLINE", raising=False)
    try:
        c_inv, r_inv = a2ui.invoke_mcp_tool("salescompel.create_deal", {"name": "Test"}, gateway_url=mcp_url)
        assert c_inv == 200 and r_inv["ok"] is True
    finally:
        mcp_srv.shutdown()
        mcp_srv.server_close()

    # 2. Hearth & UprizeOS CP2 loopback bridges + CSRF guards
    nx_srv = nx.create_server(host="127.0.0.1", port=0, db_path=tmp_path / "br-nexus.db", nexus_upstreams=[], retrieval_upstreams=[])
    threading.Thread(target=nx_srv.serve_forever, daemon=True).start()
    nx_base = f"http://127.0.0.1:{nx_srv.server_address[1]}"

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AITHER_NEXUS_URL", nx_base)
    # Hermetic: bridges must never drive the live desktop (:9452), live Obscura (:3000), live AitherMail (:8205), or live awzeal (:10000)
    monkeypatch.setenv("AWDIVE_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AWDIVE_LOCAL_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AITHER_OBSCURA_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AWZEAL_URL", "http://127.0.0.1:1")
    if hasattr(up, "AWDIVE_LOCAL_URL"):
        monkeypatch.setattr(up, "AWDIVE_LOCAL_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(hd, "NEXUS_BASE_URL", nx_base)
    if hasattr(up, "NEXUS_BASE_URL"):
        monkeypatch.setattr(up, "NEXUS_BASE_URL", nx_base)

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
        # Hearth CP2 endpoints
        assert _http_json(f"{h_base}/api/a2a/delegate", method="POST", body={"agent": "atlas", "prompt": "Check KPIs"})[0] == 200
        assert _http_json(f"{h_base}/api/mcp-ui/project", method="POST", body={"pack": "salescompel"})[0] == 200
        assert _http_json(f"{h_base}/api/skydive/run", method="POST", body={"target": "skydive", "task": "Inspect page"})[0] == 200
        assert _http_json(
            f"{h_base}/api/apps/aithermail/send",
            method="POST",
            body={"to": "ceo@acme.example", "subject": "Update", "body": "Ready"},
        )[0] == 428
        assert _http_json(
            f"{h_base}/api/a2a/delegate",
            method="POST",
            body={"agent": "atlas", "prompt": "evil"},
            headers={"Origin": "https://evil.example"},
        )[0] == 403

        # UprizeOS CP2 endpoints
        assert _http_json(f"{u_base}/api/a2a/delegate", method="POST", body={"agent": "demi", "prompt": "Review architecture"})[0] == 200
        assert _http_json(f"{u_base}/api/mcp-ui/project", method="POST", body={"pack": "salescompel"})[0] == 200
        assert _http_json(f"{u_base}/api/skydive/run", method="POST", body={"target": "skydive", "task": "Show pipeline"})[0] == 200
        assert _http_json(
            f"{u_base}/api/apps/aithermail/send",
            method="POST",
            body={"to": "ceo@acme.example", "subject": "Update", "body": "Ready"},
        )[0] == 428
        c_g, g = _http_json(f"{u_base}/api/agents/graph")
        assert c_g == 200 and any("demi" in str(n.get("assignee") or "").lower() or n.get("source") == "a2a" for n in g.get("nodes", []))
        assert _http_json(
            f"{u_base}/api/mcp-ui/project",
            method="POST",
            body={"pack": "salescompel"},
            headers={"Sec-Fetch-Site": "cross-site"},
        )[0] == 403
    finally:
        hearth_srv.stop()
        uprize_srv.stop()
        nx_srv.shutdown()
        nx_srv.server_close()

    # 3. Fleet checkin + boot profile registration for awnix-aithersearch / aither-search.service
    assert "awnix-aithersearch" in fc.BIN_FILES
    assert "aither-search.service" in fc.SYSTEMD_USER_FILES
    assert "aither-search.service" in ad.BOOT_PROFILES["desktop"]["units"]
    assert "aither-search.service" in ad.BOOT_PROFILES["enterprise-demo"]["units"]

    # 4. Strict hygiene across all 20 Checkpoint 2 files
    audit = [
        SEARCH_BIN,
        SEARCH_SVC,
        REPO_ROOT / "apps" / "desk" / "electron" / "search-client.cjs",
        REPO_ROOT / "apps" / "desk" / "electron" / "universal-search.cjs",
        REPO_ROOT / "apps" / "desk" / "electron" / "explore-graph.cjs",
        POSTURE_BIN,
        EXT_API,
        ENT_STACK,
        NEXUS_BIN,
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
        assert "/home/wzns" not in txt, f"/home/wzns in {p}"
        assert "/run/user/1000" not in txt, f"/run/user/1000 in {p}"
        assert "Aether" not in txt, f"Aether in {p}"
        assert "EventSequenceState.CLAIMED" not in txt, f"CLAIMED in {p}"


# ---------------------------------------------------------------------------
# M7: Full Proton Sovereign Suite (SoD, Breakglass Exclusion, Bridges & A2UI)
# ---------------------------------------------------------------------------


def test_m7_proton_sovereign_suite_sod_security_bridges_and_a2ui_preset(tmp_path: Path, monkeypatch):
    ent = _load_mod("awnix_enterprise_stack_m7", ENT_STACK)
    a2ui = _load_mod("awnix_a2ui_m7", A2UI_BIN)
    hd = _load_mod("awnix_hearth_m7", HEARTH_BIN)
    up = _load_mod("awnix_uprize_m7", UPRIZE_BIN)

    monkeypatch.setenv("HOME", str(tmp_path))

    # 1. Status + allowlisted settings + strict SoD & secret-shape refusal
    st = ent.get_proton_status(home=tmp_path)
    assert st["ok"] is True
    assert "settings" in st and "vault_separation" in st and "mail" in st and "lumo" in st
    assert "BEGIN PRIVATE KEY" not in json.dumps(st)

    ok_set = ent.update_proton_setting("lumo_enabled", True, home=tmp_path)
    assert ok_set["ok"] is True and ok_set["http_status"] == 200

    ok_rke = ent.update_proton_setting("proton.rke004_enabled", True, home=tmp_path)
    assert ok_rke["ok"] is True and ok_rke["http_status"] == 200

    # Secret shapes must be rejected (400)
    bad_sec = ent.update_proton_setting("lumo_default_model", "sk-live-secret1234567890abcdef", home=tmp_path)
    assert bad_sec["ok"] is False and bad_sec["http_status"] == 400

    # SoD / Aither-Breakglass references must be rejected (403)
    bad_sod = ent.update_proton_setting("escrow_dir", "/my-files/Aither-Breakglass", home=tmp_path)
    assert bad_sod["ok"] is False and bad_sod["http_status"] == 403

    # Unknown / disallowed keys must be rejected (400 or 403)
    bad_key = ent.update_proton_setting("breakglass_vault", "AitherSecrets-Mirror", home=tmp_path)
    assert bad_key["ok"] is False and bad_key["http_status"] in (400, 403)

    # Pass vaults metadata-only & hard-excludes Aither-Breakglass
    pv = ent.proton_pass_vaults(home=tmp_path)
    assert pv["ok"] is True
    for v in pv.get("vaults") or []:
        assert "breakglass" not in str(v.get("name") or "").lower()
        assert "password" not in v and "secret" not in v

    # Drive traversal rejected
    drv_bad = ent.proton_drive_list(path="/my-files/../etc/passwd", home=tmp_path)
    assert drv_bad["ok"] is False

    # Mail inbox offline honesty (zero fabricated messages)
    mail_off = ent.proton_mail_inbox(home=tmp_path, mail_url="http://127.0.0.1:1")
    assert mail_off["ok"] is True and mail_off["online"] is False and mail_off["messages"] == []

    # 2. A2UI proton preset + proton-suite / proton-dev MCP-UI projection
    p_spec = a2ui.build_window_spec("open proton", app="proton", home=tmp_path)
    assert p_spec.get("status") == "ready" and "Proton" in json.dumps(p_spec)
    proj_p = a2ui.project_mcp_ui_spec({"pack": "proton-suite"}, home=tmp_path, projection_path=tmp_path / "p.json")
    assert proj_p["kind"] == "mcp_ui" and proj_p["tools"]

    # 3. Stub :9454 returning spec-only JSON -> verify #96 UprizeOS bridge synthesizes a2uiSource!
    class _A2uiSpecOnlyStub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_POST(self):
            raw = json.dumps({
                "ok": True,
                "spec": proj_p,
                "window": {"id": proj_p["id"]},
                "hotbar_actions": proj_p.get("hotbar_actions") or [],
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    a2ui_stub, a2ui_url = _start_stub(_A2uiSpecOnlyStub)
    monkeypatch.setattr(up, "A2UI_HOST_URL", a2ui_url)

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
        # Hearth /api/proton/* + SoD 403 + secret 400 + CSRF 403
        assert _http_json(f"{h_base}/api/proton/status")[0] == 200
        assert _http_json(f"{h_base}/api/proton/pass/vaults")[0] == 200
        assert _http_json(f"{h_base}/api/proton/settings", method="POST", body={"key": "escrow_dir", "value": "Aither-Breakglass"})[0] == 403
        assert _http_json(f"{h_base}/api/proton/settings", method="POST", body={"key": "lumo_default_model", "value": "ghp_1234567890abcdef1234567890abcdef1234"})[0] == 400
        assert _http_json(f"{h_base}/api/proton/settings", method="POST", body={"key": "lumo_enabled", "value": True}, headers={"Origin": "https://evil.example"})[0] == 403

        # UprizeOS /api/proton/* + SoD 403 + secret 400 + CSRF 403
        assert _http_json(f"{u_base}/api/proton/status")[0] == 200
        assert _http_json(f"{u_base}/api/proton/pass/vaults")[0] == 200
        assert _http_json(f"{u_base}/api/proton/settings", method="POST", body={"key": "escrow_dir", "value": "Aither-Breakglass"})[0] == 403
        assert _http_json(f"{u_base}/api/proton/settings", method="POST", body={"key": "lumo_default_model", "value": "sk-proj-secret1234567890abcdef1234"})[0] == 400
        assert _http_json(f"{u_base}/api/proton/settings", method="POST", body={"key": "lumo_enabled", "value": True}, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403

        # #96 Regression test: UprizeOS POST /api/mcp-ui/project against live spec-only :9454 MUST synthesize a2uiSource!
        c_proj, r_proj = _http_json(f"{u_base}/api/mcp-ui/project", method="POST", body={"pack": "proton-suite"})
        assert c_proj == 200 and r_proj["ok"] is True
        assert r_proj.get("via") == "a2ui-host"
        assert isinstance(r_proj.get("a2uiSource"), str) and "createSurface" in r_proj["a2uiSource"]
        assert isinstance(r_proj.get("a2ui_messages"), list) and len(r_proj["a2ui_messages"]) >= 2
    finally:
        hearth_srv.stop()
        uprize_srv.stop()
        a2ui_stub.shutdown()
        a2ui_stub.server_close()


# ---------------------------------------------------------------------------
# M8: Local <-> Cloud Backend Switching & M8B Zero-Hole Edge-to-Edge Desktop
# ---------------------------------------------------------------------------


def test_m8_backends_routing_security_and_m8b_zero_hole_desktop(tmp_path: Path, monkeypatch):
    backends_mod = _load_mod("awnix_backends_api_m8", LINUX_DIR / "awnix_backends_api.py")
    a2ui = _load_mod("awnix_a2ui_m8", A2UI_BIN)
    fc = _load_mod("awnix_fleet_m8", FLEET_BIN)
    ad = _load_mod("aither_desktop_m8", AITHER_DESKTOP_BIN)
    hd = _load_mod("awnix_hearth_m8", HEARTH_BIN)
    up = _load_mod("awnix_uprize_m8", UPRIZE_BIN)

    monkeypatch.setenv("HOME", str(tmp_path))
    aither_dir = tmp_path / ".aither"
    aither_dir.mkdir(parents=True, exist_ok=True)
    # Pre-existing config key must survive switch_backend untouched
    (aither_dir / "config.json").write_text(json.dumps({"tenant_custom_flag": "keep-me"}), encoding="utf-8")

    # 1. Discovery (Anthropic permanently blocked; >= 14 sovereign + allowed BYOK backends)
    listed = backends_mod.list_backends(probe=False, home=tmp_path)
    assert listed["ok"] is True and listed["counts"]["total"] >= 14
    ids = {b["id"] for b in listed["backends"]}
    assert {"awzeal-local", "ollama", "llamacpp", "proton-lumo", "deepseek", "openrouter", "openai", "gemini"} <= ids
    assert "anthropic" not in ids
    assert "anthropic" in (listed.get("blocked_providers") or [])

    # 2. SSRF metadata IP blocks -> 400
    for ssrf_url in (
        "http://169.254.169.254/latest/meta-data",
        "http://[fd00:ec2::254]/v1",
        "http://metadata.google.internal/computeMetadata/v1",
        "file:///etc/passwd",
    ):
        r_ssrf = backends_mod.configure_backend("bad-ssrf", base_url=ssrf_url, home=tmp_path)
        assert r_ssrf["ok"] is False and r_ssrf["http_status"] == 400

    # 3. Write-only API key storage: zero plaintext in backends.json (0600) & zero echo
    stored_secrets: Dict[str, str] = {}
    def _set_sec(k: str, v: str) -> Tuple[bool, str]:
        stored_secrets[k] = v
        return True, "stored"

    r_cfg = backends_mod.configure_backend(
        "openai",
        model="gpt-4o-mini",
        api_key="sk-test-never-write-to-disk-999",
        home=tmp_path,
        secret_setter=_set_sec,
        secret_lister=lambda: set(stored_secrets.keys()),
    )
    assert r_cfg["ok"] is True and r_cfg["key_configured"] is True
    assert "sk-test-never-write-to-disk-999" not in json.dumps(r_cfg)
    bfile = aither_dir / "backends.json"
    assert bfile.is_file()
    assert "sk-test-never-write-to-disk-999" not in bfile.read_text(encoding="utf-8")
    assert (os.stat(bfile).st_mode & 0o077) == 0

    # 4. Unconfigured cloud under cloud_primary -> 400 key_required; Anthropic -> 403 provider_blocked
    r_req = backends_mod.switch_backend(
        backend_id="deepseek",
        routing_mode="cloud_primary",
        home=tmp_path,
        secret_lister=lambda: set(),
    )
    assert r_req["ok"] is False and r_req["http_status"] == 400

    r_blk = backends_mod.switch_backend(
        backend_id="anthropic",
        routing_mode="cloud_primary",
        home=tmp_path,
        secret_lister=lambda: {"ANTHROPIC_API_KEY"},
    )
    assert r_blk["ok"] is False and r_blk["http_status"] == 403 and r_blk["error"] == "provider_blocked"

    # 5. Atomic switch: local_only (AITHER_OFFLINE=1) <-> hybrid_fusion (AITHER_OFFLINE=0) preserving config.json
    sw_loc = backends_mod.switch_backend(backend_id="awzeal-local", routing_mode="local_only", home=tmp_path)
    assert sw_loc["ok"] is True and sw_loc["local_only_enforced"] is True
    env_loc = (aither_dir / "awsh-llm-resolved.env").read_text(encoding="utf-8")
    assert "AITHER_OFFLINE=1" in env_loc
    assert json.loads((aither_dir / "config.json").read_text(encoding="utf-8"))["tenant_custom_flag"] == "keep-me"

    sw_hyb = backends_mod.switch_backend(
        backend_id="openai",
        routing_mode="hybrid_fusion",
        fallback_backend_id="awzeal-local",
        home=tmp_path,
        secret_lister=lambda: set(stored_secrets.keys()),
    )
    assert sw_hyb["ok"] is True and sw_hyb["local_only_enforced"] is False
    env_hyb = (aither_dir / "awsh-llm-resolved.env").read_text(encoding="utf-8")
    assert "AITHER_OFFLINE=0" in env_hyb

    # 6. Custom endpoint add, probe against local stub /v1/models, delete (built-in delete -> 400)
    class _ModelStub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):
            raw = json.dumps({"data": [{"id": "custom-7b-local"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    stub_srv, stub_url = _start_stub(_ModelStub)
    try:
        r_add = backends_mod.configure_backend(
            "my-vllm",
            label="My Local vLLM",
            kind="custom",
            base_url=f"{stub_url}/v1",
            model="custom-7b-local",
            home=tmp_path,
        )
        assert r_add["ok"] is True
        r_pr = backends_mod.probe_backend("my-vllm", home=tmp_path)
        assert r_pr["ok"] is True and r_pr["reachable"] is True and "custom-7b-local" in r_pr["discovered_models"]
        assert backends_mod.delete_custom_backend("awzeal-local", home=tmp_path)["http_status"] == 400
        assert backends_mod.delete_custom_backend("my-vllm", home=tmp_path)["ok"] is True
    finally:
        stub_srv.shutdown()
        stub_srv.server_close()

    # 7. Hearth & UprizeOS /api/backends/* + /health ready + CSRF 403 + SSRF 400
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
        c_hh, hh = _http_json(f"{h_base}/health")
        assert c_hh == 200 and hh["ok"] is True and hh.get("ready") is True
        c_uh, uh = _http_json(f"{u_base}/health")
        assert c_uh == 200 and uh["ok"] is True and uh.get("ready") is True

        assert _http_json(f"{h_base}/api/backends")[0] == 200
        assert _http_json(f"{u_base}/api/backends")[0] == 200
        assert _http_json(f"{h_base}/api/backends/configure", method="POST", body={"backend_id": "x", "base_url": "http://169.254.169.254/latest"})[0] == 400
        assert _http_json(f"{u_base}/api/backends/configure", method="POST", body={"backend_id": "x", "base_url": "http://169.254.169.254/latest"})[0] == 400
        assert _http_json(f"{h_base}/api/backends/switch", method="POST", body={"backend_id": "awzeal-local"}, headers={"Origin": "https://evil.example"})[0] == 403
        assert _http_json(f"{u_base}/api/backends/switch", method="POST", body={"backend_id": "awzeal-local"}, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    finally:
        hearth_srv.stop()
        uprize_srv.stop()

    # 8. M8B zero-hole geometry defaults, service hardening, CLI, A2UI preset & fleet registration
    up_src = UPRIZE_BIN.read_text(encoding="utf-8")
    assert "set_background_color" in up_src
    assert "--awnix-top-inset" in up_src and "--awnix-bottom-inset" in up_src
    up_svc = (LINUX_DIR / "awnix-uprize-desktop.service").read_text(encoding="utf-8")
    assert "KillMode=control-group" in up_svc and "MemoryHigh=512M" in up_svc and "MemoryMax=900M" in up_svc and "CPUQuota=120%" in up_svc
    assert "/run/user/1000" not in up_svc

    hd_src = HEARTH_BIN.read_text(encoding="utf-8")
    assert "set_background_color" in hd_src

    assert hasattr(ad, "_wait_surface_ready") and hasattr(ad, "_sync_desktop_surface_transition")
    assert "awnix_backends_api.py" in fc.BIN_FILES
    b_spec = a2ui.build_window_spec("open backends", app="backends", home=tmp_path)
    assert b_spec.get("status") == "ready"
