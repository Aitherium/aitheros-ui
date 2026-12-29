#!/usr/bin/env python3
"""Unit tests for awnix_model_router.py (4-tier sovereign routing, VRAM/slot failover,
EMA/cooldowns, permanent Anthropic blocklist, OS-tier contracts) and awnix_backends_api.py integration."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
ROUTER_PATH = LINUX_DIR / "awnix_model_router.py"
BACKENDS_PATH = LINUX_DIR / "awnix_backends_api.py"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


@pytest.fixture()
def router():
    mod = _load_mod("awnix_model_router_unit", ROUTER_PATH)
    mod.reset_caches()
    return mod


def _make_telemetry(
    *,
    local_reachable: bool = True,
    local_model: str = "aithercore-14b-omni",
    local_vision: bool = True,
    local_audio: bool = True,
    vram_used_mb: float = 10140.0,
    vram_free_mb: float = 1709.0,
    vram_total_mb: float = 12231.0,
    n_slots: int = 1,
    active_slots: int = 0,
    gpu_leased: bool = False,
    mesh_reachable: bool = True,
    mesh_model: str = "aitherzeal-35b-engineer-mixed",
    mesh_vision: bool = True,
) -> Dict[str, Any]:
    lanes: Dict[str, Dict[str, Any]] = {
        "awzeal-local": {
            "id": "awzeal-local",
            "label": "AitherZeal Local (:10000)",
            "kind": "local",
            "base_url": "http://127.0.0.1:10000/v1",
            "chat_url": "http://127.0.0.1:10000/v1/chat/completions",
            "reachable": local_reachable,
            "latency_ms": 95.0 if local_reachable else None,
            "model": local_model if local_reachable else "",
            "models": [local_model] if local_reachable else [],
            "vision": local_vision,
            "audio": local_audio,
            "n_slots": n_slots,
            "active_slots": active_slots,
            "slot_saturated": bool(n_slots > 0 and active_slots >= n_slots),
            "vram_used_mb": vram_used_mb,
            "vram_free_mb": vram_free_mb,
            "vram_total_mb": vram_total_mb,
            "vram_pressure": bool(vram_total_mb > 0 and vram_free_mb < 768.0),
            "is_cpu": False,
        },
        "aither-router": {
            "id": "aither-router",
            "label": "Aither Standby Router (:8150)",
            "kind": "local",
            "base_url": "http://127.0.0.1:8150/v1",
            "chat_url": "http://127.0.0.1:8150/v1/chat/completions",
            "reachable": True,
            "latency_ms": 140.0,
            "model": "aither-fusion-sovereign",
            "models": ["aither-fusion-sovereign"],
            "vision": True,
            "audio": False,
            "n_slots": 4,
            "active_slots": 0,
        },
    }
    if mesh_reachable:
        lanes["mesh-198-51-100-10-8124"] = {
            "id": "mesh-198-51-100-10-8124",
            "label": "Mesh Peer Engineer (:8124)",
            "kind": "mesh",
            "base_url": "http://198.51.100.10:8124/v1",
            "chat_url": "http://198.51.100.10:8124/v1/chat/completions",
            "reachable": True,
            "latency_ms": 180.0,
            "model": mesh_model,
            "models": [mesh_model],
            "vision": mesh_vision,
            "audio": False,
            "n_slots": 4,
            "active_slots": 0,
        }
    return {
        "lanes": lanes,
        "vram_used_mb": vram_used_mb,
        "vram_free_mb": vram_free_mb,
        "vram_total_mb": vram_total_mb,
        "vram_pressure": bool(vram_total_mb > 0 and vram_free_mb < 768.0),
        "gpu_leased": gpu_leased,
        "gpu_lease_source": "media-hub-gpu-lease.json" if gpu_leased else "",
        "local_slots_active": active_slots,
        "local_slots_total": n_slots,
        "local_slot_saturated": bool(n_slots > 0 and active_slots >= n_slots),
        "local_vision_ready": local_vision,
        "local_audio_ready": local_audio,
    }


def test_canonical_task_classes_and_cached_sub_5ms_decision(router, tmp_path: Path) -> None:
    expected = {
        "os_control", "voice_cmd_instant", "window_op", "shell_switch", "actionbar_exact",
        "voice_turn", "actionbar_intent", "palette_ask", "ui_grounding", "hearth_card", "a2ui_compact",
        "computer_use_vision", "multi_step_agent", "code_edit", "enterprise_reasoning", "deep_research", "cluster_ops",
        "frontier_escalation", "explicit_cloud_byok",
    }
    assert expected.issubset(set(router.TASK_CLASS_SPECS.keys()))

    tele = _make_telemetry()
    # Tier 0 deterministic
    r0 = router.select_route("os_control", os_tier="aitheros", home=tmp_path, telemetry=tele)
    assert r0["ok"] is True
    assert r0["tier"] == 0
    assert r0["backend_id"] == "deterministic"
    assert r0["cloud_egress"] is False

    # Tier 1 local omni (<300ms target)
    r1 = router.select_route("voice_turn", os_tier="aitheros", home=tmp_path, telemetry=tele)
    assert r1["ok"] is True
    assert r1["tier"] == 1
    assert r1["backend_id"] == "awzeal-local"
    assert r1["model"] == "aithercore-14b-omni"
    assert r1["skip_redundant_grounder"] is True

    # Cached decision speed budget: average <5ms across 50 invocations
    t0 = time.monotonic()
    for _ in range(50):
        res = router.select_route("actionbar_intent", os_tier="aitheros", home=tmp_path, telemetry=tele)
        assert res["ok"] is True
    avg_ms = ((time.monotonic() - t0) * 1000.0) / 50.0
    assert avg_ms < 5.0, f"cached select_route too slow: {avg_ms:.2f}ms"


def test_homeos_enforces_strict_local_only_and_blocks_mesh_and_cloud(router, tmp_path: Path) -> None:
    tele = _make_telemetry(local_reachable=True, mesh_reachable=True)

    # Tier 1 stays on-device $0 with strict privacy guard and capped tokens
    r1 = router.select_route("hearth_card", os_tier="hearth", home=tmp_path, telemetry=tele)
    assert r1["ok"] is True
    assert r1["os_tier"] == "hearth"
    assert r1["routing_mode"] == "local_only"
    assert r1["backend_id"] == "awzeal-local"
    assert r1["cloud_egress"] is False
    assert r1["max_tokens"] <= 260
    assert all(not fb["backend_id"].startswith("mesh-") for fb in r1["fallback_chain"])

    # Even under heavy token estimate, HomeOS never bursts to mesh by default
    r2 = router.select_route("code_edit", os_tier="hearth", token_estimate=8000, home=tmp_path, telemetry=tele)
    assert r2["ok"] is True
    assert r2["backend_id"] == "awzeal-local"
    assert all(not fb["backend_id"].startswith("mesh-") for fb in r2["fallback_chain"])

    # Tier 3 cloud escalation is blocked under HomeOS policy
    r3 = router.select_route(
        "frontier_escalation",
        os_tier="hearth",
        home=tmp_path,
        telemetry=tele,
        secret_lister=lambda: {"DEEPSEEK_API_KEY", "GEMINI_API_KEY"},
    )
    assert r3["ok"] is False
    assert r3["blocked"] is True
    assert r3["error"] == "cloud_egress_blocked_by_os_tier_policy"


def test_fairies_offloads_cluster_ops_to_mesh_and_blocks_cloud_byok(router, tmp_path: Path) -> None:
    tele = _make_telemetry(local_reachable=True, mesh_reachable=True)

    # Voice/HUD stays instant on local :10000
    r_voice = router.select_route("voice_turn", os_tier="fairies", home=tmp_path, telemetry=tele)
    assert r_voice["ok"] is True
    assert r_voice["backend_id"] == "awzeal-local"

    # Cluster ops offloads to mesh peer on FAIRIES
    r_cluster = router.select_route("cluster_ops", os_tier="fairies", home=tmp_path, telemetry=tele)
    assert r_cluster["ok"] is True
    assert r_cluster["backend_id"] == "mesh-198-51-100-10-8124"
    assert r_cluster["model"] == "aitherzeal-35b-engineer-mixed"
    assert r_cluster["fallback_reason"] == "fairies_cluster_offload"
    assert r_cluster["cloud_egress"] is False

    # Cloud BYOK blocked by default on FAIRIES
    r_cloud = router.select_route(
        "explicit_cloud_byok",
        os_tier="fairies",
        home=tmp_path,
        telemetry=tele,
        secret_lister=lambda: {"OPENAI_API_KEY"},
    )
    assert r_cloud["ok"] is False
    assert r_cloud["blocked"] is True


def test_uprizeos_allows_policy_gated_byok_with_audit_and_fails_closed_without_key(router, tmp_path: Path) -> None:
    tele = _make_telemetry()
    # Without any keyring secrets -> fails closed with actionable error
    r_nokey = router.select_route(
        "explicit_cloud_byok",
        os_tier="uprizeos",
        home=tmp_path,
        telemetry=tele,
        secret_lister=lambda: set(),
    )
    assert r_nokey["ok"] is False
    assert r_nokey["blocked"] is True
    assert r_nokey["error"] == "byok_key_not_configured"

    # With non-blocked BYOK key -> routes cleanly with cloud_egress=True and audit_required=True
    r_ok = router.select_route(
        "explicit_cloud_byok",
        os_tier="uprizeos",
        home=tmp_path,
        telemetry=tele,
        secret_lister=lambda: {"DEEPSEEK_API_KEY"},
    )
    assert r_ok["ok"] is True
    assert r_ok["tier"] == 3
    assert r_ok["backend_id"] == "deepseek"
    assert r_ok["cloud_egress"] is True
    assert r_ok["audit_required"] is True


def test_anthropic_and_claude_permanently_blocked_everywhere(router, tmp_path: Path) -> None:
    for bad in (
        "anthropic",
        "claude",
        "claude-3-5-sonnet",
        "anthropic/claude-3.7-sonnet",
        "byok:anthropic",
        "https://api.anthropic.com/v1",
    ):
        assert router.is_blocked_provider(bad) is True

    for ok_val in ("aithercore-14b-omni", "deepseek", "gemini-2.5-pro", "http://127.0.0.1:10000/v1"):
        assert router.is_blocked_provider(ok_val) is False

    tele = _make_telemetry()
    r_prov = router.select_route(
        "explicit_cloud_byok",
        os_tier="uprizeos",
        explicit_backend_id="anthropic",
        home=tmp_path,
        telemetry=tele,
    )
    assert r_prov["ok"] is False
    assert r_prov["blocked"] is True
    assert r_prov["error"] == "provider_permanently_blocked_by_mesh_policy"

    r_mod = router.select_route(
        "code_edit",
        os_tier="aitheros",
        explicit_model="claude-3-5-sonnet-20241022",
        home=tmp_path,
        telemetry=tele,
    )
    assert r_mod["ok"] is False
    assert r_mod["blocked"] is True


def test_vram_pressure_slot_saturation_gpu_lease_and_cooldown_failover(router, tmp_path: Path) -> None:
    # 1. Slot saturated on single-slot local :10000 -> fails over to mesh peer
    tele_sat = _make_telemetry(n_slots=1, active_slots=1, mesh_reachable=True)
    r_sat = router.select_route("voice_turn", os_tier="aitheros", home=tmp_path, telemetry=tele_sat)
    assert r_sat["ok"] is True
    assert r_sat["backend_id"] == "mesh-198-51-100-10-8124"
    assert r_sat["fallback_reason"] == "local_slot_saturated"

    # 2. VRAM pressure (<768 MiB free) on Tier 2 code_edit -> offloads to mesh peer
    tele_vram = _make_telemetry(vram_free_mb=420.0, vram_used_mb=11811.0, mesh_reachable=True)
    r_vram = router.select_route("code_edit", os_tier="aitheros", home=tmp_path, telemetry=tele_vram)
    assert r_vram["ok"] is True
    assert r_vram["backend_id"] == "mesh-198-51-100-10-8124"
    assert r_vram["fallback_reason"] == "local_vram_or_slot_pressure"

    # 3. GPU leased to Blender/Media-Forge -> offloads Tier 2 to mesh
    tele_lease = _make_telemetry(gpu_leased=True, mesh_reachable=True)
    r_lease = router.select_route("multi_step_agent", os_tier="aitheros", home=tmp_path, telemetry=tele_lease)
    assert r_lease["ok"] is True
    assert r_lease["backend_id"] == "mesh-198-51-100-10-8124"

    # 4. EMA TTFT + 60s circuit-breaker cooldown & recovery
    local_chat = "http://127.0.0.1:10000/v1/chat/completions"
    tele_ok = _make_telemetry()
    router.record_lane_result(local_chat, "aithercore-14b-omni", ok=False, cooldown_s=60.0)
    r_cool = router.select_route("voice_turn", os_tier="aitheros", home=tmp_path, telemetry=tele_ok)
    assert r_cool["backend_id"] == "mesh-198-51-100-10-8124"

    # Successful probe clears cooldown and restores local priority
    rec = router.record_lane_result(local_chat, "aithercore-14b-omni", latency_ms=140.0, ok=True)
    assert rec["ok"] is True and rec["cooled"] is False and rec["ema_ms"] == 140.0
    r_back = router.select_route("voice_turn", os_tier="aitheros", home=tmp_path, telemetry=tele_ok)
    assert r_back["backend_id"] == "awzeal-local"


def test_resolve_os_tier_checks_both_desktop_json_paths_by_mtime(router, tmp_path: Path) -> None:
    awnix_desk = tmp_path / ".config" / "awnix" / "desktop.json"
    aither_desk = tmp_path / ".config" / "aither" / "desktop.json"
    awnix_desk.parent.mkdir(parents=True, exist_ok=True)
    aither_desk.parent.mkdir(parents=True, exist_ok=True)

    aither_desk.write_text(json.dumps({"ui_shell": "uprizeos"}), encoding="utf-8")
    os.utime(aither_desk, (time.time() - 120, time.time() - 120))
    awnix_desk.write_text(json.dumps({"ui_shell": "hearth"}), encoding="utf-8")

    assert router.resolve_os_tier(tmp_path, force=True) == "hearth"

    # Update canonical aither/desktop.json to newer mtime -> takes precedence
    aither_desk.write_text(json.dumps({"ui_shell": "fairies"}), encoding="utf-8")
    os.utime(aither_desk, (time.time() + 10, time.time() + 10))
    assert router.resolve_os_tier(tmp_path, force=True) == "fairies"


def test_backends_api_exposes_router_telemetry_preview_and_route_task(tmp_path: Path) -> None:
    bm = _load_mod("awnix_backends_router_int_test", BACKENDS_PATH)
    desk = tmp_path / ".config" / "aither" / "desktop.json"
    desk.parent.mkdir(parents=True, exist_ok=True)
    desk.write_text(json.dumps({"ui_shell": "hearth"}), encoding="utf-8")

    inv = bm.list_backends(probe=False, home=tmp_path)
    assert inv["ok"] is True
    assert inv["os_tier"] == "hearth"
    assert inv["tier_policy"]["routing_mode"] == "local_only"
    assert inv["tier_policy"]["allow_cloud_byok"] is False
    assert inv["tier_policy"]["allow_mesh_burst"] is False
    assert isinstance(inv.get("vram_telemetry"), dict)
    assert isinstance(inv.get("task_routing_preview"), list)
    assert len(inv["task_routing_preview"]) >= 6
    preview_classes = {r["task_class"] for r in inv["task_routing_preview"]}
    assert {"os_control", "swarm_micro", "edge_worker", "voice_turn", "computer_use_vision", "enterprise_reasoning"} <= preview_classes
    assert isinstance(inv.get("usage_summary"), dict)
    assert inv["usage_summary"]["ok"] is True

    rt = bm.route_task("os_control", os_tier="hearth", home=tmp_path)
    assert rt["ok"] is True
    assert rt["tier"] == 0
    assert rt["backend_id"] == "deterministic"


def test_swarm_micro_and_edge_worker_routing_and_homeos_guard(
    router, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AITHER_EDGE_WORKER_URL", raising=False)
    monkeypatch.delenv("CLOUDFLARE_WORKER_URL", raising=False)

    # 1. swarm_micro routes to $0 local zero-libc/WASM microagent swarm on all tiers
    r_sw = router.select_route("swarm_micro", os_tier="aitheros", home=tmp_path)
    assert r_sw["ok"] is True
    assert r_sw["tier"] == 0
    assert r_sw["backend_id"] == "microagent-swarm"
    assert r_sw["cost_badge"] == "$0 MicroSwarm"
    assert r_sw["cloud_egress"] is False
    assert r_sw["decision_ms"] < 5.0

    # Alias resolution works too
    assert router.normalize_task_class("microsec") == "swarm_micro"
    assert router.normalize_task_class("cf_worker") == "edge_worker"

    # 2. edge_worker uses remote Cloudflare Edge Worker on AitherOS/UprizeOS/FAIRIES when configured
    monkeypatch.setenv("AITHER_EDGE_WORKER_URL", "https://edge-worker.example.org/run")
    r_w_aither = router.select_route("edge_worker", os_tier="aitheros", home=tmp_path)
    assert r_w_aither["ok"] is True
    assert r_w_aither["tier"] == 1
    assert r_w_aither["backend_id"] == "edge-worker"
    assert r_w_aither["cost_badge"] == "$0 Edge Worker"
    assert r_w_aither["cloud_egress"] is True

    r_w_fairies = router.select_route("edge_worker", os_tier="fairies", home=tmp_path)
    assert r_w_fairies["ok"] is True
    assert r_w_fairies["backend_id"] == "edge-worker"
    assert r_w_fairies["audit_required"] is True

    # 3. HomeOS strictly refuses cloud worker egress and stays local $0
    r_w_home = router.select_route("edge_worker", os_tier="hearth", home=tmp_path)
    assert r_w_home["ok"] is True
    assert r_w_home["backend_id"] == "local-worker"
    assert r_w_home["cloud_egress"] is False
    assert r_w_home["fallback_reason"] == "homeos_no_cloud_worker_egress"

    # 4. Blocked Anthropic URL is refused fail-closed even for edge_worker
    monkeypatch.setenv("AITHER_EDGE_WORKER_URL", "https://api.anthropic.com/v1/messages")
    r_w_blk = router.select_route("edge_worker", os_tier="uprizeos", home=tmp_path)
    assert r_w_blk["ok"] is False
    assert r_w_blk["blocked"] is True
    assert r_w_blk["error"] == "provider_permanently_blocked_by_mesh_policy"


def test_usage_telemetry_persistence_0600_and_backends_api_summary(router, tmp_path: Path) -> None:
    # Fresh empty usage summary
    empty = router.get_usage_summary(home=tmp_path)
    assert empty["ok"] is True
    assert empty["totals"]["requests"] == 0
    assert empty["totals"]["cost_usd"] == 0.0

    # Record local, microswarm, edge_worker, and BYOK calls
    router.record_usage(
        "awzeal-local", "aithercore-14b-omni",
        tier=1, task_class="voice_turn", tokens_est=240, cost_usd=0.0, latency_ms=110.0, home=tmp_path,
    )
    router.record_usage(
        "microagent-swarm", "awzeal-microsec-swarm10k",
        tier=0, task_class="swarm_micro", tokens_est=0, cost_usd=0.0, latency_ms=14.0, home=tmp_path,
    )
    router.record_usage(
        "edge-worker", "cloudflare-edge-worker",
        tier=1, task_class="edge_worker", tokens_est=120, cost_usd=0.0, latency_ms=56.0, cloud_egress=False, home=tmp_path,
    )
    router.record_usage(
        "deepseek", "deepseek-chat",
        tier=3, task_class="explicit_cloud_byok", tokens_est=1000, cost_usd=0.0014, latency_ms=820.0, cloud_egress=True, home=tmp_path,
    )

    summary = router.get_usage_summary(home=tmp_path)
    upath = Path(summary["usage_path"])
    assert upath.is_file()
    assert (upath.stat().st_mode & 0o777) == 0o600
    assert summary["totals"]["requests"] == 4
    assert summary["totals"]["tokens_est"] == 1360
    assert summary["totals"]["cost_usd"] == pytest.approx(0.0014, abs=1e-6)
    assert summary["totals"]["avg_ms"] == pytest.approx(250.0, abs=0.2)
    assert summary["totals"]["microswarm_runs"] == 1
    assert summary["totals"]["worker_offloads"] == 1
    assert summary["totals"]["sovereign_pct"] == 75.0
    assert summary["by_lane"]["microagent-swarm"]["microswarm_runs"] == 1
    assert summary["by_lane"]["edge-worker"]["worker_offloads"] == 1

    # Exposed cleanly through awnix_backends_api.list_backends() and get_usage_summary()
    bm = _load_mod("awnix_backends_usage_test", BACKENDS_PATH)
    inv = bm.list_backends(probe=False, home=tmp_path)
    assert inv["usage_summary"]["totals"]["requests"] == 4
    assert inv["usage_summary"]["totals"]["microswarm_runs"] == 1
    assert bm.get_usage_summary(home=tmp_path)["totals"]["worker_offloads"] == 1


def test_open_core_hygiene_no_hardcoded_private_ips_or_personal_paths() -> None:
    src = ROUTER_PATH.read_text(encoding="utf-8")
    assert ("100." + "64.") not in src
    assert ("/home/" + "wzns") not in src
