"""Unit tests for the declarative AitherMesh node controller (awnix_mesh_controller.py)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOD_PATH = ROOT / "awnix_mesh_controller.py"


def _load_mod():
    spec = importlib.util.spec_from_file_location("awnix_mesh_controller_test", MOD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_policy_roundtrip_and_normalization(tmp_path: Path):
    mc = _load_mod()
    p0 = mc.load_policy(home=tmp_path)
    assert p0["enabled"] is True
    assert p0["rpc_pool_mode"] == "auto"
    assert p0["standby_failover_mode"] == "auto"
    assert p0["tailscale_auto_rejoin"] is True
    assert "aither-standby-mail.service" not in mc.STANDBY_FAILOVER_UNITS

    saved = mc.save_policy(
        {
            "rpc_pool_mode": "on",
            "standby_failover_mode": "force_on",
            "primary_peers": "100.64.0.1, 100.64.0.2, 100.64.0.9",
            "rpc_max_vram_pct": 55,
            "standby_return_grace_s": 120,
        },
        home=tmp_path,
    )
    assert saved["rpc_pool_mode"] == "on"
    assert saved["standby_failover_mode"] == "force_on"
    assert saved["primary_peers"] == ["100.64.0.1", "100.64.0.2", "100.64.0.9"]
    assert saved["rpc_max_vram_pct"] == 55
    assert saved["standby_return_grace_s"] == 120
    assert mc.load_policy(home=tmp_path) == saved


def test_tailscale_auto_rejoin_and_cooldown():
    mc = _load_mod()
    pol = mc.normalize_policy({"tailscale_auto_rejoin": True, "tailscale_rejoin_cooldown_s": 120})

    # Headscale unreachable -> no rejoin
    obs_down = {
        "tailscale_running": False,
        "backend_state": "NoState",
        "headscale_reachable": False,
        "online_peers": [],
        "healthy_primaries": [],
        "rpc_active": False,
        "standby_active_count": 5,
        "standby_total": 5,
    }
    plan0 = mc.compute_reconcile_plan(pol, obs_down, {}, now=1000.0)
    assert all(a["kind"] != "tailscale_rejoin" for a in plan0["actions"])

    # Headscale comes back -> triggers rejoin
    obs_up = dict(obs_down, headscale_reachable=True)
    plan1 = mc.compute_reconcile_plan(pol, obs_up, {}, now=1000.0)
    assert any(a["kind"] == "tailscale_rejoin" for a in plan1["actions"])
    assert plan1["next_state"]["last_rejoin_attempt"] == 1000.0

    # Within cooldown -> suppressed
    plan2 = mc.compute_reconcile_plan(pol, obs_up, plan1["next_state"], now=1050.0)
    assert all(a["kind"] != "tailscale_rejoin" for a in plan2["actions"])

    # After cooldown -> retries
    plan3 = mc.compute_reconcile_plan(pol, obs_up, plan1["next_state"], now=1130.0)
    assert any(a["kind"] == "tailscale_rejoin" for a in plan3["actions"])


def test_rpc_pool_auto_respects_mesh_and_vram_headroom():
    mc = _load_mod()
    pol = mc.normalize_policy({"rpc_pool_mode": "auto", "rpc_max_vram_pct": 60})

    # Mesh online + VRAM busy (73%) -> stops RPC
    plan_busy = mc.compute_reconcile_plan(
        pol,
        {
            "tailscale_running": True,
            "backend_state": "Running",
            "online_peers": ["100.64.0.1"],
            "healthy_primaries": ["100.64.0.1"],
            "gpu_vram_pct": 73,
            "rpc_active": True,
            "standby_active_count": 0,
            "standby_total": 5,
        },
        {},
        now=2000.0,
    )
    rpc_acts = [a for a in plan_busy["actions"] if a["kind"] == "rpc_service"]
    assert len(rpc_acts) == 1 and rpc_acts[0]["want_active"] is False

    # Mesh online + VRAM free (12%) -> starts RPC
    plan_free = mc.compute_reconcile_plan(
        pol,
        {
            "tailscale_running": True,
            "backend_state": "Running",
            "online_peers": ["100.64.0.1"],
            "healthy_primaries": ["100.64.0.1"],
            "gpu_vram_pct": 12,
            "rpc_active": False,
            "standby_active_count": 0,
            "standby_total": 5,
        },
        {},
        now=2000.0,
    )
    rpc_acts2 = [a for a in plan_free["actions"] if a["kind"] == "rpc_service"]
    assert len(rpc_acts2) == 1 and rpc_acts2[0]["want_active"] is True


def test_standby_auto_failover_and_anti_flap_grace():
    mc = _load_mod()
    pol = mc.normalize_policy({"standby_failover_mode": "auto", "standby_return_grace_s": 90})

    # Mesh offline & standby down -> starts all 5 standby clones
    obs_fail = {
        "tailscale_running": False,
        "backend_state": "NoState",
        "headscale_reachable": False,
        "online_peers": [],
        "healthy_primaries": [],
        "rpc_active": False,
        "standby_active_count": 2,
        "standby_total": 5,
    }
    p_fail = mc.compute_reconcile_plan(pol, obs_fail, {}, now=3000.0)
    sb_start = [a for a in p_fail["actions"] if a["kind"] == "standby_units"]
    assert len(sb_start) == 1 and sb_start[0]["want_active"] is True
    assert "aither-standby-mail.service" not in sb_start[0]["units"]

    # Primary returns at t=3100 -> holds standby during 90s grace window
    obs_ret = dict(obs_fail, tailscale_running=True, backend_state="Running", online_peers=["100.64.0.1"], healthy_primaries=["100.64.0.1"], standby_active_count=5)
    p_hold = mc.compute_reconcile_plan(pol, obs_ret, p_fail["next_state"], now=3100.0)
    assert all(a["kind"] != "standby_units" for a in p_hold["actions"])
    assert p_hold["next_state"]["primary_healthy_since"] == 3100.0

    # Still within grace at t=3160 -> keeps holding
    p_hold2 = mc.compute_reconcile_plan(pol, obs_ret, p_hold["next_state"], now=3160.0)
    assert all(a["kind"] != "standby_units" for a in p_hold2["actions"])

    # Past grace at t=3195 -> cleanly stops standby 5
    p_shed = mc.compute_reconcile_plan(pol, obs_ret, p_hold2["next_state"], now=3195.0)
    sb_stop = [a for a in p_shed["actions"] if a["kind"] == "standby_units"]
    assert len(sb_stop) == 1 and sb_stop[0]["want_active"] is False

    # force_on overrides even when primaries are healthy
    pol_force = mc.normalize_policy({"standby_failover_mode": "force_on"})
    p_force = mc.compute_reconcile_plan(pol_force, dict(obs_ret, standby_active_count=0), {}, now=3200.0)
    sb_f = [a for a in p_force["actions"] if a["kind"] == "standby_units"]
    assert len(sb_f) == 1 and sb_f[0]["want_active"] is True


def test_disabled_controller_is_noop():
    mc = _load_mod()
    pol = mc.normalize_policy({"enabled": False, "rpc_pool_mode": "on", "standby_failover_mode": "off"})
    plan = mc.compute_reconcile_plan(pol, {"tailscale_running": False, "headscale_reachable": True, "rpc_active": False, "standby_active_count": 5, "standby_total": 5}, {}, now=4000.0)
    assert plan["actions"] == []
    assert plan["enabled"] is False
