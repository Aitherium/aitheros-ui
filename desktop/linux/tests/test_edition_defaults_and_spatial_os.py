"""Tests for 4-edition defaults (HomeOS->GobboNet, AitherOS->awcopilot, UprizeOS->Spatial OS, FAIRIES->HPC Cluster OS)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
import time
import urllib.request
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    sys.dont_write_bytecode = True
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_progression_stages_edition_defaults() -> None:
    ad = _load("aither_desktop_editions_test", "aither-desktop")
    stages = ad.PROGRESSION_STAGES
    assert ad.PROGRESSION_STAGE_ORDER == ("hearth", "aitheros", "uprizeos", "fairies")

    # HomeOS (Hearth) -> GobboNet default
    assert stages["hearth"]["default_ai"] == "gobbonet"
    assert stages["hearth"]["default_ai_url"] == "http://127.0.0.1:4196"
    assert "awnix-gobbonet.service" in stages["hearth"]["default_services"]

    # AitherOS -> awcopilot default
    assert stages["aitheros"]["default_ai"] == "awcopilot"
    assert "awnix-right-handle.service" in stages["aitheros"]["default_services"]

    # UprizeOS -> Full Spatial OS (gesture + voice + agentic + A2UI + MCP-to-UI + awkit)
    up = stages["uprizeos"]
    assert up["default_ai"] == "spatial-agentic"
    assert {"spatial_3d", "gestures", "voice", "agentic", "a2ui", "mcp_to_ui", "awkit"} <= set(up["capabilities"])
    for svc in ("awnix-uprize-desktop.service", "awnix-gestures.service", "awnix-a2ui-host.service", "awdive.service", "awnix-stt.service"):
        assert svc in up["default_services"]
    tp = _load("awnix_tier_profiles_editions_test", "awnix_tier_profiles.py")
    tp_up_svcs = tp.get_tier_profile("uprizeos")["default_services"]
    assert "awnix-gestures.service" in tp_up_svcs
    for opt_svc in ("awnix-xr.service", "awnix-xr-overlay.service"):
        assert opt_svc not in up["default_services"]
        assert opt_svc not in tp_up_svcs

    # FAIRIES (fairies.space) -> Tier 4 HPC Supercomputer Cluster OS
    fa = stages["fairies"]
    assert fa["stage"] == 4
    assert fa["label"] == "FAIRIES"
    assert fa["default_ai"] == "awzeal-cluster"
    assert fa["hpc_url"] == "http://127.0.0.1:47942/hpc"
    assert fa["web_url"] == "https://fairies.space/"
    assert "fairies" in ad.PRESETS
    assert ad.normalize_progression_stage("fairies.space") == "fairies"
    assert ad.normalize_progression_stage("hpc") == "fairies"
    assert ad.normalize_progression_stage("next", "uprizeos") == "fairies"
    assert ad.normalize_progression_stage("next", "fairies") == "hearth"

    # CLI argparse choices accept fairies / fairies.space / hpc on both set-ui and stage
    ad_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    assert '"fairies", "fairiesos", "fairies.space", "hpc"' in ad_src
    assert 'order = ("aitheros", "hearth", "uprizeos", "fairies")' in ad_src


def test_hearth_shell_profiles_and_uprize_spatial_api() -> None:
    hearth_src = (LINUX_DIR / "awnix-hearth-desktop").read_text(encoding="utf-8")
    assert '"default_ai": "gobbonet"' in hearth_src
    assert '"default_ai": "awcopilot"' in hearth_src
    assert '"default_ai": "awzeal-cluster"' in hearth_src
    assert '"gobbonet": [str(lbin / "awnix-gobbonet")]' in hearth_src
    assert '"awcopilot": [str(lbin / "awdesk")]' in hearth_src
    assert '"/api/cluster"' in hearth_src
    assert '"/api/certifications"' in hearth_src
    assert '"/hpc"' in hearth_src

    uprize_src = (LINUX_DIR / "awnix-uprize-desktop").read_text(encoding="utf-8")
    for route in ('"/api/spatial/"', '"/api/spatial/capabilities"', '"/api/spatial/gesture"', '"/api/spatial/voice-command"', '"/api/mcp-ui/project"'):
        assert route in uprize_src
    assert 'data-uprize-stage-btn' in uprize_src
    assert '"fairies"' in uprize_src


def test_fairies_local_edition_surfaces_and_http(tmp_path: Path) -> None:
    hd = _load("awnix_hearth_fairies_test", "awnix-hearth-desktop")
    up = _load("awnix_uprize_fairies_test", "awnix-uprize-desktop")
    bs = _load("awnix_bars_sync_fairies_test", "awnix-bars-sync")
    sm = _load("awnix_shell_mode_fairies_test", "awnix-shell-mode")

    assert "fairies" in hd.SHELL_PROFILES
    assert hd.resolve_hearth_action("shell.switch", {"target": "fairies"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "aither-desktop"),
        "set-ui",
        "fairies",
        "--open",
    ]
    assert up.resolve_bridge_action("shell.switch", {"target": "fairies"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "aither-desktop"),
        "stage",
        "fairies",
    ]
    assert bs.normalize_ui_shell("fairies.space") == "fairies"
    assert bs.effective_bar_mode(False, "dual", ui_shell="fairies") == "single"

    # Waybar workspace pill renders FAIRIES cleanly
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    cfg_p.write_text(json.dumps({"ui_shell": "fairies", "layout_mode": "command"}), encoding="utf-8")
    pill = sm.workspace_pill_payload(cfg_path=cfg_p, home=tmp_path)
    assert "FAIRIES" in pill["text"]

    # Desktop entry & static /hpc bundle exist
    desk_file = LINUX_DIR / "fairiesos.desktop"
    assert desk_file.is_file()
    assert "set-ui fairies --open" in desk_file.read_text(encoding="utf-8")
    for fname in ("index.html", "hearth.css", "hearth.js", "hpc.html", "hpc.css", "hpc.js"):
        assert (LINUX_DIR / "hearth-web" / fname).is_file(), f"Missing hearth-web/{fname}"

    idx_html = (LINUX_DIR / "hearth-web" / "index.html").read_text(encoding="utf-8")
    assert 'data-stage="fairies"' in idx_html
    assert 'data-shell="fairies"' in idx_html
    assert 'href="./hpc"' in idx_html

    # Live loopback HTTP check on ephemeral port: /hpc, /api/cluster, /api/certifications
    srv = hd.HearthLocalWebServer(
        web_dir=LINUX_DIR / "hearth-web",
        port=0,
        state_path=tmp_path / "seed.json",
        spaces_dir=tmp_path / "spaces",
        home=tmp_path,
    )
    base = srv.start().rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/hpc", timeout=3.0) as r:
            assert r.status == 200
            hpc_body = r.read().decode("utf-8")
            assert "FAIRIES" in hpc_body and "Cluster Estimator" in hpc_body
        with urllib.request.urlopen(f"{base}/api/cluster", timeout=12.0) as r:
            assert r.status == 200
            cluster = json.loads(r.read().decode("utf-8"))
            assert cluster["ok"] is True
            assert len(cluster["silicon_receipts"]) >= 4
        with urllib.request.urlopen(f"{base}/api/certifications", timeout=3.0) as r:
            assert r.status == 200
            certs = json.loads(r.read().decode("utf-8"))
            assert certs["ok"] is True
            assert any(c["credential"] == "FAIRIES-T4" for c in certs["cartridges"])
    finally:
        srv.stop()


def test_resolve_hearth_web_dir_prefers_share_when_installed_in_bin(tmp_path: Path, monkeypatch) -> None:
    """Installed ~/.local/bin/awnix-hearth-desktop must prefer fleet-synced ~/.local/share/awnix/hearth-web over stale ~/.local/bin/hearth-web."""
    monkeypatch.delenv("HEARTH_WEB_DIR", raising=False)
    hd = _load("hearth_desktop_webdir_test", "awnix-hearth-desktop")
    bin_dir = tmp_path / ".local" / "bin"
    stale_bin_web = bin_dir / "hearth-web"
    stale_bin_web.mkdir(parents=True)
    (stale_bin_web / "index.html").write_text("stale", encoding="utf-8")

    share_web = tmp_path / ".local" / "share" / "awnix" / "hearth-web"
    share_web.mkdir(parents=True)
    (share_web / "index.html").write_text("fresh", encoding="utf-8")

    resolved_bin = hd.resolve_hearth_web_dir(home=tmp_path, script_dir=bin_dir)
    assert resolved_bin == share_web.resolve()

    # Running directly from a source checkout (non-bin script_dir) still prefers sibling hearth-web
    src_dir = tmp_path / "repo" / "desktop" / "linux"
    src_web = src_dir / "hearth-web"
    src_web.mkdir(parents=True)
    (src_web / "index.html").write_text("source", encoding="utf-8")
    resolved_src = hd.resolve_hearth_web_dir(home=tmp_path, script_dir=src_dir)
    assert resolved_src == src_web.resolve()


def test_fairies_cluster_payload_ranks_live_mesh_peers_from_devices(monkeypatch) -> None:
    """build_fairies_cluster_payload must extract non-self peers from telemetry devices and rank compute nodes first."""
    hd = _load("hearth_desktop_webdir_test", "awnix-hearth-desktop")
    fake_snap = {
        "host": "awnix0",
        "devices": [
            {"id": "awnix0", "name": "This PC", "ip": "100.64.0.3", "online": True, "self": True, "kind": "pc"},
            {"id": "aitheros-aws-core", "name": "aitheros-aws-core", "ip": "100.64.0.9", "online": True, "self": False, "kind": "pc", "latency_ms": None},
            {"id": "desktop-wsl", "name": "desktop-wsl", "ip": "100.64.0.2", "online": True, "self": False, "kind": "desktop", "latency_ms": 18.4},
            {"id": "dgx-spark", "name": "dgx-spark", "ip": "100.64.0.1", "online": True, "self": False, "kind": "dgx", "latency_ms": 12.2},
            {"id": "awnix-garg", "name": "awnix-garg", "ip": "100.64.0.7", "online": True, "self": False, "kind": "pc", "latency_ms": 9.8},
        ],
        "mesh": {"connected": True, "online_peers": 4},
        "services": {},
    }
    monkeypatch.setattr(hd, "collect_hearth_snapshot", lambda: fake_snap)
    payload = hd.build_fairies_cluster_payload()
    assert payload["ok"] is True
    ln = payload["local_node"]
    assert ln["hostname"] == "awnix0"
    names = [p["name"] for p in ln["peers"]]
    assert names[:3] == ["dgx-spark", "desktop-wsl", "awnix-garg"]
    assert ln["peers"][0]["latency_ms"] == 12.2
    assert "This PC" not in names and "awnix0" not in names


def test_fairies_production_veil_and_genesis_bridge(tmp_path: Path, monkeypatch) -> None:
    """FAIRIES local desktop must expose production AitherVeil + AitherGenesis bridge targets & payload."""
    hd = _load("hearth_desktop_veil_bridge", "awnix-hearth-desktop")
    fake_prod = {
        "genesis": {
            "reachable": True,
            "url": "https://100.64.0.2:8001",
            "health": {"status": "ok", "vllm_slots_available": 16},
            "cluster_nodes": [{"id": "local", "name": "RTX 5090 (Desktop)", "online": True, "vram_gb": 32}],
            "cluster_summary": {"total_vram_gb": 160.0, "online_nodes": 1},
            "gpu_fleet": {"fleet": {"total_vram_gb": 160.0, "healthy_pools": 1, "total_pools": 2, "active_backends": 2}},
            "os_tiers": {"ok": True, "ladder": ["homeos", "aitheros", "upriseos", "fairies"]},
        },
        "veil": {
            "base_url": "http://100.64.0.2:3000",
            "fairies_url": "http://100.64.0.2:3000/fairies",
            "os_url": "http://100.64.0.2:3000/os",
            "fleet_url": "http://100.64.0.2:3000/mission-control?tab=fleet",
            "model_forge_url": "http://100.64.0.2:3000/forge/models",
            "mesh_direct": True,
        },
    }
    monkeypatch.setattr(hd, "_probe_production_genesis_and_veil", lambda **kw: fake_prod)
    payload = hd.build_fairies_cluster_payload(home=tmp_path)
    assert payload["genesis"]["reachable"] is True
    assert payload["genesis"]["gpu_fleet"]["fleet"]["total_vram_gb"] == 160.0
    assert payload["veil"]["mesh_direct"] is True

    assert hd.resolve_hearth_action("app.open", {"app": "fairies-veil"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "awnix-open-app"),
        "http://100.64.0.2:3000/fairies",
        "fairies-veil",
    ]
    assert hd.resolve_hearth_action("app.open", {"app": "veil-os"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "awnix-open-app"),
        "http://100.64.0.2:3000/os",
        "aitherveil-os",
    ]
    assert hd.resolve_hearth_action("app.open", {"app": "veil-fleet"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "awnix-open-app"),
        "http://100.64.0.2:3000/mission-control?tab=fleet",
        "aitherveil-fleet",
    ]
    assert hd.resolve_hearth_action("app.open", {"app": "veil-model-forge"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "awnix-open-app"),
        "http://100.64.0.2:3000/forge/models",
        "aitherveil-model-forge",
    ]
    assert hd.resolve_hearth_action("app.open", {"app": "fairies-fabric"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "awnix-open-app"),
        "http://100.64.0.2:3000/fairies?tab=fabric",
        "fairies-fabric",
    ]
    assert hd.resolve_hearth_action("app.open", {"app": "veil-neuralnet"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "awnix-open-app"),
        "http://100.64.0.2:3000/neuralnet",
        "aitherveil-neuralnet",
    ]
    assert hd.resolve_hearth_action("app.open", {"app": "veil-registry"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "awnix-open-app"),
        "http://100.64.0.2:3000/registry",
        "aitherveil-registry",
    ]
    assert hd.resolve_hearth_action("app.open", {"app": "veil-flow"}, home=tmp_path) == [
        str(tmp_path / ".local" / "bin" / "awnix-open-app"),
        "http://100.64.0.2:3000/os?app=flow",
        "aitherveil-flow",
    ]
    hearth_js = (
        Path(__file__).resolve().parents[1] / "hearth-web" / "hearth.js"
    ).read_text(encoding="utf-8")
    assert 'if (String(state.activeTheme || "").toLowerCase() === "fairies") return "seed";' in hearth_js


def test_probe_production_genesis_and_veil_concurrent_subqueries(monkeypatch) -> None:
    """Genesis 4 sub-queries + Veil liveness must run concurrently so /api/cluster stays fast under mesh latency."""
    hd = _load("awnix_hearth_parallel_genesis_test", "awnix-hearth-desktop")
    monkeypatch.delenv("AITHER_TEST_OFFLINE", raising=False)
    monkeypatch.delenv("AITHER_VEIL_URL", raising=False)
    monkeypatch.setenv("AITHER_GENESIS_URL", "https://127.0.0.1:18001")
    monkeypatch.setattr(hd.shutil, "which", lambda c: "/usr/bin/tailscale" if c == "tailscale" else None)

    recorded_timeouts: list[float] = []

    def fake_get_json(url: str, timeout: float = 1.6):
        recorded_timeouts.append(timeout)
        if url.endswith("/health"):
            return {"status": "ok"}
        time.sleep(0.35)
        if url.endswith("/cluster/nodes"):
            return {"nodes": [{"id": "n1", "online": True}], "summary": {"online_nodes": 1}}
        if url.endswith("/gpu-fleet/status"):
            return {"fleet": {"total_vram_gb": 160.0}}
        if url.endswith("/model-forge/os-tiers"):
            return {"ok": True, "ladder": ["homeos", "aitheros", "upriseos", "fairies"]}
        if url.endswith("/cluster/fabric"):
            return {"ok": True, "fabric": "mesh"}
        return None

    def fake_is_live(_url: str, timeout: float = 1.0) -> bool:
        recorded_timeouts.append(timeout)
        time.sleep(0.35)
        return True

    monkeypatch.setattr(hd, "_fairies_http_get_json", fake_get_json)
    monkeypatch.setattr(hd, "_fairies_http_is_live", fake_is_live)

    t0 = time.monotonic()
    res = hd._probe_production_genesis_and_veil(force=True)
    elapsed = time.monotonic() - t0

    assert elapsed < 0.9, f"Expected parallel Genesis+Veil probes <0.9s, took {elapsed:.3f}s"
    assert all(t <= 0.9 for t in recorded_timeouts), f"Expected bounded <=0.9s timeouts, got {recorded_timeouts}"
    assert res["genesis"]["reachable"] is True
    assert len(res["genesis"]["cluster_nodes"]) == 1
    assert res["genesis"]["gpu_fleet"]["fleet"]["total_vram_gb"] == 160.0
    assert res["genesis"]["os_tiers"]["ok"] is True
    assert res["genesis"]["fabric"]["ok"] is True
    assert res["veil"]["mesh_direct"] is True



