"""Unit tests for Onyx Zero parity, Tailscale/AitherMesh Waybar visibility, agy MCP sync, and harness tailnet."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_device_and_sysops_pills_show_live_tailscale_status():
    sm = _load("awnix_shell_mode_ts_test", LINUX_DIR / "awnix-shell-mode")

    with mock.patch.object(sm, "_read_net_summary", return_value=("\uf1eb", "SpectrumSetup-27", True)), \
         mock.patch.object(sm, "_read_tailscale_summary", return_value=(True, True, "100.64.0.3", 6, 7)), \
         mock.patch.object(sm, "_read_bt_summary", return_value=(True, 0)), \
         mock.patch.object(sm, "_read_battery_info", return_value=(93, "Discharging")):
        dev = sm.device_pill_payload()
    assert "Mesh .3" in dev["text"], dev
    assert "100.64.0.3" in dev["tooltip"] and "6/7 peers" in dev["tooltip"], dev

    with mock.patch.object(sm, "_read_net_summary", return_value=("\uf1eb", "Wi-Fi", True)), \
         mock.patch.object(sm, "_read_tailscale_summary", return_value=(True, False, "", 0, 0)), \
         mock.patch.object(sm, "_read_bt_summary", return_value=(False, 0)), \
         mock.patch.object(sm, "_read_battery_info", return_value=(80, "Charging")):
        dev_off = sm.device_pill_payload()
    assert "Mesh Off" in dev_off["text"] and "Disconnected" in dev_off["tooltip"], dev_off

    with mock.patch.object(sm, "_read_hw_telemetry", return_value=(12.0, 32.0, 37, 48)), \
         mock.patch.object(sm, "_read_active_posture", return_value="creator"), \
         mock.patch.object(sm, "_probe_tcp_port", return_value=True), \
         mock.patch.object(sm, "_probe_local_harness", return_value=(True, 8362)), \
         mock.patch.object(sm, "_probe_pulse_health", return_value=(True, "Live")), \
         mock.patch.object(sm, "_read_tailscale_summary", return_value=(True, True, "100.64.0.3", 6, 7)):
        sysops = sm.sysops_pill_payload()
    assert "100.64.0.3" in sysops["tooltip"] and "6/7 peers" in sysops["tooltip"], sysops


def test_harness_tailnet_socat_argv_builder():
    ht = _load("awnix_harness_tailnet_test", LINUX_DIR / "awnix-harness-tailnet")
    argv = ht.build_socat_argv("100.64.0.3", 8362, 10002, socat_bin="/usr/bin/socat")
    assert argv == [
        "/usr/bin/socat",
        "TCP-LISTEN:8362,bind=100.64.0.3,reuseaddr,fork",
        "TCP:127.0.0.1:10002",
    ]


def test_aither_tui_seeds_copilot_fusion_and_fleet_nodes(tmp_path: Path):
    tui = _load("aither_tui_parity_test", LINUX_DIR / "aither-tui")
    home = tmp_path / "home"
    home.mkdir()
    tenant = {"tenant_id": "tnt_aitherium", "skin": "aither", "plugins": ["aitheros", "wesyn"]}
    ep = {
        "label": "Local AitherZeal (Laptop)",
        "base_url": "http://127.0.0.1:10000/v1",
        "root_url": "http://127.0.0.1:10000",
        "model": "aitherzeal-35b",
        "ssl_verify": True,
        "live": True,
    }
    cfg = tui.ensure_config(home=home, tenant=tenant, endpoint=ep)
    raw = cfg.read_text(encoding="utf-8")
    assert "https://fusion.a30.services/v1" in raw
    assert "aither-fusion-sovereign" in raw

    # Standalone machine with no mesh.json seeds empty nodes list
    fn_empty = tui.ensure_fleet_nodes_config(home)
    assert json.loads(fn_empty.read_text(encoding="utf-8")) == {"nodes": []}
    fn_empty.unlink()

    # Configured mesh peers in ~/.aither/mesh.json are seeded into fleet_nodes.json
    mesh_cfg = home / ".aither" / "mesh.json"
    mesh_cfg.parent.mkdir(parents=True, exist_ok=True)
    mesh_cfg.write_text(
        json.dumps({
            "nodes": [
                {"id": "pc-win", "label": "Workstation (Windows)", "url": "http://198.51.100.8:8363"},
                {"id": "pc-wsl", "label": "Workstation WSL (awnix)", "url": "http://198.51.100.2:8362"},
                {"id": "laptop", "label": "Laptop Node", "url": "http://198.51.100.3:8362"},
                {"id": "compute-peer", "label": "Compute Peer", "url": "http://198.51.100.1:8362"},
            ]
        }),
        encoding="utf-8",
    )
    fn = tui.ensure_fleet_nodes_config(home)
    doc = json.loads(fn.read_text(encoding="utf-8"))
    ids = {n["id"] for n in doc["nodes"]}
    assert ids == {"pc-win", "pc-wsl", "laptop", "compute-peer"}


def test_fleet_checkin_antigravity_mcp_sync_is_non_destructive(tmp_path: Path):
    fc = _load("awnix_fc_agy_test", LINUX_DIR / "awnix-fleet-checkin")
    home = tmp_path / "home"
    cfg_dir = home / ".gemini" / "antigravity"
    cfg_dir.mkdir(parents=True)
    cfg_file = cfg_dir / "mcp_config.json"
    # Seed both a user custom server AND a broken legacy entry that must be healed
    cfg_file.write_text(
        json.dumps({
            "mcpServers": {
                "custom-user": {"command": "my-mcp"},
                "aitheros-awsh": {"command": "/home/wzns/.local/bin/adk", "args": ["mcp", "--awsh"]},
                "aither-fusion-copilot": {"command": "/usr/bin/python3.11", "args": ["-m", "adk.harnesses.fusion_mcp"]},
            }
        }),
        encoding="utf-8",
    )

    changed1, out_path = fc.sync_antigravity_mcp_config(home, dry_run=False)
    assert changed1 is True and out_path == cfg_file
    doc = json.loads(cfg_file.read_text(encoding="utf-8"))
    servers = doc["mcpServers"]
    assert "custom-user" in servers
    for req in ("aither-fusion-copilot", "aither-router", "aitheros-awsh", "aither-local", "aither-mail"):
        assert req in servers
    assert servers["aitheros-awsh"]["args"] == ["-m", "adk.harnesses.mcp_stdio"]
    assert servers["aither-local"]["args"] == ["-m", "adk.awdelegate", "--mcp"]
    assert servers["aither-fusion-copilot"]["args"][0].endswith("aither-fusion-copilot/mcp_server.py")

    changed2, _ = fc.sync_antigravity_mcp_config(home, dry_run=False)
    assert changed2 is False


def test_doctor_aithermesh_accepts_spark_8131_and_tui_repairs_8124_fallback(tmp_path: Path, monkeypatch):
    doc = _load("awnix_doctor_spark_8131_test", LINUX_DIR / "awnix-doctor")
    tui = _load("aither_tui_spark_repair_test", LINUX_DIR / "aither-tui")
    monkeypatch.setenv("AWNIX_SPARK_PROBE_URL", "http://100.64.254.1:8131")
    monkeypatch.setenv("AWNIX_5090_PROBE_URL", "http://100.64.254.2:8126")
    monkeypatch.setenv("AITHER_MESH_APEX_URL", "http://100.64.254.1:8131")

    def _fake_tcp(host: str, port: int, timeout: float = 1.0):
        if host == "100.64.254.1" and port == 8131:
            return True, "ok"
        if host == "100.64.254.2" and port in (8126, 8098):
            return True, "ok"
        return False, "closed"

    res = doc.check_aithermesh(
        run_fn=lambda argv, timeout=1.5: (0, json.dumps({"BackendState": "Running", "Self": {"TailscaleIPs": ["100.64.254.3"]}})),
        tcp_fn=_fake_tcp,
        home=tmp_path,
    )
    assert res["status"] == "pass"
    assert "Compute:8131=OK" in res["summary"]

    home = tmp_path / "home"
    hdir = home / ".hermes"
    hdir.mkdir(parents=True)
    cfg = hdir / "config.yaml"
    cfg.write_text(
        "model:\n  provider: custom\n  default: aitherzeal-35b\n  base_url: http://100.64.254.2:8126/v1\n"
        "fallback_model:\n  provider: custom\n  model: aitherzeal-35b-dgx\n  base_url: http://100.64.254.1:8124/v1\n"
        "custom_providers: []\n",
        encoding="utf-8",
    )
    tui.ensure_config(
        home=home,
        tenant={"tenant_id": "tnt_aitherium", "skin": "aither", "plugins": ["aitheros", "wesyn"]},
        endpoint={"label": "Local", "base_url": "http://127.0.0.1:10000/v1", "root_url": "http://127.0.0.1:10000", "model": "aitherzeal-35b-local", "ssl_verify": False, "live": True},
        mesh_probe_fn=lambda host, port: host == "100.64.254.1" and port == 8131,
    )
    updated = cfg.read_text(encoding="utf-8")
    assert "http://127.0.0.1:10000/v1" in updated
    assert "http://100.64.254.1:8131/v1" in updated
    assert "http://100.64.254.1:8124/v1" not in updated

    # When Mesh is Off / Apex :8131 is unreachable, prune the dead peer entry so /model never stalls.
    tui.ensure_config(
        home=home,
        tenant={"tenant_id": "tnt_aitherium", "skin": "aither", "plugins": ["aitheros", "wesyn"]},
        endpoint={"label": "Local", "base_url": "http://127.0.0.1:10000/v1", "root_url": "http://127.0.0.1:10000", "model": "aitherzeal-35b-local", "ssl_verify": False, "live": True},
        mesh_probe_fn=lambda _host, _port: False,
    )
    pruned = cfg.read_text(encoding="utf-8")
    assert "http://100.64.254.1:8131/v1" not in pruned


def test_fresh_external_machine_has_zero_hardcoded_mesh_probes(tmp_path: Path, monkeypatch):
    doc = _load("awnix_doctor_fresh_ext_test", LINUX_DIR / "awnix-doctor")
    tui = _load("aither_tui_fresh_ext_test", LINUX_DIR / "aither-tui")
    mc = _load("awnix_mc_fresh_ext_test", LINUX_DIR / "awnix_mesh_controller.py")
    mcfg = _load("awnix_mcfg_fresh_ext_test", LINUX_DIR / "awnix_mesh_config.py")

    for var in ("AWNIX_SPARK_HOST", "AWNIX_5090_HOST", "AITHER_MESH_PEERS", "AITHER_MESH_PRIMARY_PEERS", "AITHER_ROUTER_URL"):
        monkeypatch.delenv(var, raising=False)

    fresh_home = tmp_path / "fresh-home"
    fresh_home.mkdir()

    # 1. Portable mesh config defaults to empty with zero hardcoded 100.64.0.* IPs
    loaded = mcfg.load_mesh_config(home=fresh_home, env={})
    assert loaded["spark_host"] == ""
    assert loaded["gpu_host"] == ""
    assert loaded["primary_peers"] == []
    assert loaded["nodes"] == []
    assert mc.DEFAULT_POLICY["primary_peers"] == []

    # 2. ensure_fleet_nodes_config seeds empty nodes list on fresh external machine
    fn = tui.ensure_fleet_nodes_config(fresh_home)
    seeded = json.loads(fn.read_text(encoding="utf-8"))
    assert seeded == {"nodes": []}
    assert "100.64.0." not in fn.read_text(encoding="utf-8")

    # 3. check_aithermesh makes ZERO unsolicited tcp_fn probes when no peers are configured
    probed = []
    res = doc.check_aithermesh(
        run_fn=lambda argv, timeout=1.5: (0, json.dumps({"BackendState": "Running", "Self": {"TailscaleIPs": ["100.64.0.99"]}})),
        tcp_fn=lambda host, port, timeout=1.0: (probed.append((host, port)), (False, "unsolicited"))[1],
        home=fresh_home,
    )
    assert probed == [], f"Unsolicited mesh probes fired on fresh machine: {probed}"
    assert res["status"] == "pass"
    assert "configured peers: none" in res["summary"]


def test_v2_auth_json_profile_bearer_and_fusion_user_agent(tmp_path: Path):
    fc = _load("awnix_fc_auth_v2_test", LINUX_DIR / "awnix-fleet-checkin")
    tui = _load("aither_tui_auth_v2_test", LINUX_DIR / "aither-tui")
    doc = _load("awnix_doctor_auth_v2_test", LINUX_DIR / "awnix-doctor")

    home = tmp_path / "home"
    aither_dir = home / ".aither"
    aither_dir.mkdir(parents=True)
    v2_auth = {
        "version": 2,
        "active_profile": "api.aitherium.com::platform",
        "active_tenant_id": "tnt_aitherium",
        "profiles": {
            "local": {"access_token": "local-loopback-tok"},
            "api.aitherium.com::platform": {
                "endpoint": "https://api.aitherium.com",
                "access_token": "jwt-platform-v2-live",
                "tenant_id": "tnt_aitherium",
            },
        },
    }
    (aither_dir / "auth.json").write_text(json.dumps(v2_auth), encoding="utf-8")

    with mock.patch.dict("os.environ", {"AITHER_API_TOKEN": "", "AITHER_BEARER_TOKEN": "", "AITHER_AUTH_TOKEN": ""}):
        tok_fc, src_fc = fc._read_auth_bearer(home)
        assert tok_fc == "jwt-platform-v2-live"
        assert src_fc == "auth.json:api.aitherium.com::platform"
        assert tui._read_aither_bearer(home) == "jwt-platform-v2-live"
        assert doc._read_aither_auth_bearer(home) == "jwt-platform-v2-live"

        seen_hdrs = {}

        def _fake_fusion(url, body, hdrs):
            seen_hdrs.update(hdrs)
            return {"ok": True, "reply": "ok", "tier": "sovereign"}

        res = doc.fix_with_hermes_fusion(
            {"counts": {"pass": 1, "warn": 0, "fail": 0}, "checks": []},
            home=home,
            post_fn=_fake_fusion,
        )
        assert res["ok"] is True
        assert seen_hdrs.get("Authorization") == "Bearer jwt-platform-v2-live"
        assert "AitherOS/awnix-doctor" in str(seen_hdrs.get("User-Agent") or "")
