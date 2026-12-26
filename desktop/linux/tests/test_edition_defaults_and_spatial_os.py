"""Tests for 4-edition defaults (HomeOS->GobboNet, AitherOS->awcopilot, UprizeOS->Spatial OS, FAIRIES->HPC Cluster OS)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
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
    for svc in ("awnix-gestures.service", "awnix-a2ui-host.service", "awdive.service", "awnix-stt.service", "awnix-xr.service"):
        assert svc in up["default_services"]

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
    assert 'href="/hpc"' in idx_html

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
        with urllib.request.urlopen(f"{base}/api/cluster", timeout=3.0) as r:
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

