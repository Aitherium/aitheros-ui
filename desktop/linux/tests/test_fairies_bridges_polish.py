"""Round 1 polish tests for native awnix <-> Fairies/UprizeOS bridges.

Covers:
  - awnix_neuralnet_bridge.py: parallel cold collection, endpoint negative cooldowns,
    non-blocking delta ticks, inspect_deps verb, safe input parsing, atomic 0o600
    pain state persistence, dynamic mesh config discovery, human status labels.
  - awnix_platform_bridge.py: batched systemd checks, SWR non-blocking cache refresh,
    remote host cooldowns, /api/neuralnet/frame (+delta) & /api/neuralnet/action
    route parity, human status labels & health_summary, awnix_wm focus delegation.
  - awnix_hearth_telemetry.py: Tailscale TTL cache, parallel peer latency probes +
    negative cooldown, SWR allow_stale background refresh, human status/posture
    labels across services/drive/mesh/quota/overlay, zero "standby" copy.
  - Cross-bridge hygiene: zero "Aether" typos, zero CRLF, zero hardcoded owner IPs.
"""
from __future__ import annotations

import re
import stat
import sys
import time
from pathlib import Path
from typing import Any, List, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_hearth_telemetry as ht  # noqa: E402
import awnix_neuralnet_bridge as nn  # noqa: E402
import awnix_platform_bridge as pb  # noqa: E402


# ── 1. awnix_neuralnet_bridge.py ────────────────────────────────────────────


def test_neuralnet_parallel_offline_fallback_labels_and_cooldown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    nn.clear_caches()
    calls: List[str] = []

    def slow_offline_http(url: str, timeout: float = 1.0, headers=None):
        calls.append(url)
        time.sleep(0.05)
        return False, 0, {}, "connection refused"

    t0 = time.perf_counter()
    snap = nn.build_neuralnet_snapshot(
        force=True,
        home=tmp_path,
        http_fn=slow_offline_http,
        systemctl_runner=lambda _u: "inactive",
        tcp_probe_fn=lambda _h, _p, _t: (False, None),
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Parallelized collection across galaxy, flux, pulse, systemd, and silicon probes
    assert elapsed_ms < 450.0, f"Offline snapshot took too long ({elapsed_ms:.1f}ms)"
    assert snap["ok"] is True
    assert snap["mode"] == "live_local"
    assert isinstance(snap.get("mode_label"), str) and "Local" in snap["mode_label"]
    assert isinstance(snap.get("status_label"), str) and len(snap["status_label"]) > 0
    assert isinstance(snap["pulse"].get("pain_level_label"), str)
    assert all(isinstance(n.get("health_label"), str) for n in snap["nodes"])
    assert all(isinstance(ly.get("health_label"), str) for ly in snap["layers"])

    # Fast-fail when /stats and /metrics/json are dead: no second round-trip to /mailboxes or /pain/dashboard
    assert not any(u.endswith("/mailboxes") for u in calls)
    assert not any(u.endswith("/pain/dashboard") for u in calls)
    assert not any("/events/history" in u for u in calls)

    # Endpoint cooldown suppresses immediate re-probing of dead flux/pulse/galaxy endpoints
    monkeypatch.delenv("AITHER_TEST_OFFLINE", raising=False)
    nn.clear_caches()
    cd_calls: List[str] = []

    def cd_http(url: str, timeout: float = 1.0, headers=None):
        cd_calls.append(url)
        return False, 0, {}, "connection refused"

    nn._fetch_flux(cd_http, home=tmp_path, force=False, use_cooldown=True)
    nn._fetch_pulse(cd_http, {}, {}, home=tmp_path, force=False, use_cooldown=True)
    nn._fetch_galaxy(cd_http, force=True, home=tmp_path, use_cooldown=True)
    first_count = len(cd_calls)
    assert first_count >= 3
    with nn._STATE_LOCK:
        nn._CACHE["galaxy_ts"] = 0.0
        nn._CACHE["galaxy"] = None
    nn._fetch_flux(cd_http, home=tmp_path, force=False, use_cooldown=True)
    nn._fetch_pulse(cd_http, {}, {}, home=tmp_path, force=False, use_cooldown=True)
    nn._fetch_galaxy(cd_http, force=False, home=tmp_path, use_cooldown=True)
    assert len(cd_calls) == first_count, "Cooldown should suppress immediate re-probing of dead endpoints"


def test_neuralnet_delta_preserves_caches_and_verbs_are_hardened(tmp_path: Path):
    nn.clear_caches()
    galaxy_hits = 0

    def counting_http(url: str, timeout: float = 1.0, headers=None):
        nonlocal galaxy_hits
        if "/api/aithernet/galaxy" in url:
            galaxy_hits += 1
            return True, 200, {"ok": True, "totals": {"meshes": 1, "devices": 3, "devices_online": "3"}}, None
        if url.endswith("/stats"):
            return True, 200, {"running": True, "mailboxes": 12, "packets_per_second": 4.2}, None
        if url.endswith("/mailboxes"):
            return True, 200, {"mailboxes": [{"service": "AitherPulse", "sent": 5, "received": 8, "dropped": 0}]}, None
        if url.endswith("/metrics/json"):
            return True, 200, {"cpu_percent": 12.0, "memory_percent": 33.0, "total_pain_score": 0.1}, None
        if url.endswith("/pain/dashboard"):
            return True, 200, {"total_pain_score": 0.1, "pain_level": "calm", "top_pain_points": []}, None
        if "/events/history" in url:
            return True, 200, {"events": []}, None
        return False, 404, {}, "not found"

    snap = nn.build_neuralnet_snapshot(
        force=True,
        home=tmp_path,
        http_fn=counting_http,
        systemctl_runner=lambda _u: "active",
        tcp_probe_fn=lambda _h, _p, _t: (True, 1.2),
    )
    assert galaxy_hits == 1

    # Delta tick must NOT bust the 60s galaxy cache on every 1-2s UI refresh
    delta = nn.build_neuralnet_delta(
        since_seq=snap["seq"],
        home=tmp_path,
        http_fn=counting_http,
        systemctl_runner=lambda _u: "active",
        tcp_probe_fn=lambda _h, _p, _t: (True, 1.2),
    )
    assert delta["ok"] is True
    assert delta["since_seq"] == snap["seq"]
    assert isinstance(delta.get("hot_nodes"), list)
    assert galaxy_hits == 1, "Delta polling must reuse cached galaxy telemetry"
    assert isinstance(delta.get("mode_label"), str) and len(delta["mode_label"]) > 0
    assert isinstance(delta.get("status_label"), str) and len(delta["status_label"]) > 0

    # inspect_deps verb returns direct + transitive topology cleanly
    code, deps = nn.execute_neuralnet_verb("inspect_deps", {"node_id": "layer:L6"}, home=tmp_path)
    assert code == 200 and deps["ok"] is True
    assert deps["node_id"] == "layer:L6"
    assert isinstance(deps["deps"], list) and isinstance(deps["direct_deps"], list)
    assert isinstance(deps["dependents"], list)

    # Invalid minutes / port inputs fail cleanly instead of raising ValueError
    code_s, res_s = nn.execute_neuralnet_verb(
        "snooze_pain", {"pain_id": "disk_high", "minutes": "not-a-number"}, home=tmp_path
    )
    assert code_s == 200 and res_s["ok"] is True
    pain_file = nn._pain_state_path(tmp_path)
    assert pain_file.is_file()
    assert stat.S_IMODE(pain_file.stat().st_mode) == 0o600

    code_p, res_p = nn.execute_neuralnet_verb(
        "probe_node", {"node_id": "svc:Pulse", "port": "bad-port"}, home=tmp_path
    )
    assert code_p == 200 and res_p["ok"] is True
    assert res_p["reachable"] is False
    assert res_p["status_label"] == "No Port Bound"


def test_neuralnet_dynamic_mesh_config_hosts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    nn.clear_caches()
    for var in ("AITHER_MESH_CORE_HOST", "AWNIX_FLEET_HOST", "AWNIX_5090_HOST", "AWNIX_SPARK_HOST"):
        monkeypatch.delenv(var, raising=False)

    # Standalone mode without mesh.env falls back safely to loopback
    nodes_standalone = {n["id"]: n["host"] for n in nn._resolve_silicon_nodes(tmp_path)}
    assert nodes_standalone["gpu:rtx5090"] == "127.0.0.1"
    assert nodes_standalone["gpu:dgx_spark"] == "127.0.0.1"

    # Configured mesh.env overrides silicon hosts dynamically (read via awnix_mesh_config)
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "mesh.env").write_text(
        "AWNIX_5090_HOST=198.51.100.20\nAWNIX_SPARK_HOST=198.51.100.30\n",
        encoding="utf-8",
    )
    nodes_cfg = {n["id"]: n["host"] for n in nn._resolve_silicon_nodes(tmp_path)}
    assert nodes_cfg["gpu:rtx5090"] == "198.51.100.20"
    assert nodes_cfg["gpu:dgx_spark"] == "198.51.100.30"


# ── 2. awnix_platform_bridge.py ─────────────────────────────────────────────


def test_platform_bridge_swr_cache_cooldown_and_human_labels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    pb.clear_caches()

    # 1. Cold summary probe populates cache and exposes clean human-readable labels
    s1 = pb.build_platform_summary(force=True, home=tmp_path)
    assert s1["ok"] is True
    assert s1["stale"] is False
    assert isinstance(s1.get("status_label"), str) and len(s1["status_label"]) > 0
    hs = s1.get("health_summary")
    assert isinstance(hs, dict)
    assert hs["total_count"] == 8 and hs["status_label"] == s1["status_label"]
    assert isinstance(s1["awsh"].get("status_label"), str)
    assert isinstance(s1["mcp_gateway"].get("status_label"), str)

    # 2. Age cache into SWR stale window (> CACHE_TTL_S, < STALE_TTL_S) -> instant non-blocking stale=True return
    cache_key = f"platform_summary:{tmp_path}"
    with pb._TTL_LOCK:
        ts, payload = pb._TTL_CACHE[cache_key]
        pb._TTL_CACHE[cache_key] = (ts - (pb.CACHE_TTL_S + 2.0), payload)

    s_stale = pb.build_platform_summary(force=False, home=tmp_path)
    assert s_stale["ok"] is True
    assert s_stale["stale"] is True
    assert s_stale["cached"] is True

    # 3. Remote host negative cooldown suppresses immediate retry against dead mesh peers
    pb._mark_host_cooldown("198.51.100.44", seconds=15.0)
    assert pb._is_host_cooled_down("198.51.100.44") is True
    assert pb._is_host_cooled_down("127.0.0.1") is False  # loopback never cooled down
    pb.clear_caches()
    assert pb._is_host_cooled_down("198.51.100.44") is False

    # 4. Software factory exposes status_label and zero "standby" copy
    sf = pb.build_software_factory_snapshot(force=True, home=tmp_path)
    assert sf["ok"] is True
    assert "standby" not in str(sf).lower()
    for lane in sf.get("lanes", []):
        assert isinstance(lane.get("status_label"), str)


def test_platform_bridge_batched_systemd_and_neuralnet_route_parity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pb.clear_caches()

    # 1. Batched systemd check executes ONE subprocess call for multiple units and caches for 5s
    monkeypatch.delenv("AITHER_TEST_OFFLINE", raising=False)
    monkeypatch.setattr(pb.shutil, "which", lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None)
    sub_calls = 0

    class _FakeCompleted:
        def __init__(self, stdout: str):
            self.stdout = stdout
            self.returncode = 0

    def fake_run(cmd, **_kwargs):
        nonlocal sub_calls
        sub_calls += 1
        units = cmd[3:]
        return _FakeCompleted("\n".join("active" if i % 2 == 0 else "inactive" for i, _ in enumerate(units)))

    monkeypatch.setattr(pb.subprocess, "run", fake_run)
    res1 = pb._batch_check_systemd_units(["unit-a.service", "unit-b.service", "unit-c.service"])
    assert sub_calls == 1
    assert res1 == {"unit-a.service": "active", "unit-b.service": "inactive", "unit-c.service": "active"}
    res2 = pb._batch_check_systemd_units(["unit-a.service", "unit-b.service", "unit-c.service"])
    assert sub_calls == 1, "Second check within 5s TTL should use cached systemd states"
    assert res2["unit-a.service"] == "active"

    # 2. Route parity: /api/neuralnet/frame (+delta) and /api/neuralnet/action are registered & dispatched
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    assert "/api/neuralnet/frame" in pb.BRIDGE_ROUTE_PATHS
    assert "/api/neuralnet/action" in pb.BRIDGE_ROUTE_PATHS

    res_f = pb.dispatch_bridge_http("GET", "/api/neuralnet/frame", home=tmp_path)
    assert res_f is not None
    code_f, body_f = res_f
    assert code_f == 200 and body_f["ok"] is True
    assert body_f["schema"] == "aither.fairies-neuralnet/1"

    res_d = pb.dispatch_bridge_http("GET", "/api/neuralnet/frame?delta=1&since_seq=1", home=tmp_path)
    assert res_d is not None
    code_d, body_d = res_d
    assert code_d == 200 and body_d["ok"] is True
    assert body_d["since_seq"] == 1
    assert isinstance(body_d.get("hot_nodes"), list)

    res_a = pb.dispatch_bridge_http(
        "POST",
        "/api/neuralnet/action",
        body={"action": "inspect_deps", "node_id": "layer:L6"},
        home=tmp_path,
    )
    assert res_a is not None
    code_a, body_a = res_a
    assert code_a == 200 and body_a["ok"] is True
    assert body_a["node_id"] == "layer:L6"


def test_platform_bridge_delegates_focus_to_awnix_wm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    pb.clear_caches()

    focused_addrs: List[str] = []

    class _FakeWM:
        @staticmethod
        def focus_or_raise(addr: str, *, home=None) -> bool:
            focused_addrs.append(addr)
            return True

    monkeypatch.setattr(pb, "_try_load_awnix_wm", lambda **_kw: _FakeWM())

    apps_dir = tmp_path / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True)
    (apps_dir / "awnix-strata-files.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Strata Files\nExec=awnix-strata-files\n",
        encoding="utf-8",
    )
    fake_windows = [
        {"address": "0x77bb22", "class": "awnix-strata-files", "title": "Strata Files", "workspace": 1, "focused": False},
    ]
    code, res = pb.launch_catalog_app(
        "awnix-strata-files",
        home=tmp_path,
        script_dir=LINUX_DIR,
        desktop_dirs=[apps_dir],
        hypr_runner=lambda: fake_windows,
        systemctl_runner=lambda _u: "inactive",
        spawner=None,
    )
    assert code == 200 and res["ok"] is True
    assert res["focused"] is True
    assert res["method"] == "hypr-focus"
    assert focused_addrs == ["0x77bb22"]


# ── 3. awnix_hearth_telemetry.py ────────────────────────────────────────────


def test_hearth_telemetry_labels_swr_tailscale_cache_and_peer_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    ht.clear_telemetry_cache()

    # 1. _parse_router uses clean "idle — no model loaded" copy (never "standby") + status_label
    r_idle = ht._parse_router(
        (True, 200, {"data": []}, 1.2),
        (True, 200, {"ok": True, "service": "router", "inference_ready": False}, 1.5),
    )
    assert "standby" not in r_idle["service"]["detail"].lower()
    assert "idle" in r_idle["service"]["detail"].lower()
    assert r_idle["service"]["status_label"] == "Healthy"

    # 2. Peer latency probes run in parallel and record negative cooldown on dead peers
    tcp_calls: List[Tuple[str, int]] = []

    def slow_dead_tcp(ip: str, port: int, timeout: float = 0.035):
        tcp_calls.append((ip, port))
        time.sleep(0.03)
        return False, None

    monkeypatch.setattr(ht, "_probe_tcp", slow_dead_tcp)
    t0 = time.perf_counter()
    lat1 = ht._probe_peer_latency("198.51.100.99")
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert lat1 is None
    assert dt_ms < 120.0, f"4-port peer probe should run in parallel, took {dt_ms:.1f}ms"
    assert len(tcp_calls) == 4

    # Immediate repeat hits negative cooldown (0 new TCP probes)
    lat2 = ht._probe_peer_latency("198.51.100.99")
    assert lat2 is None
    assert len(tcp_calls) == 4

    # 3. Tailscale status TTL cache avoids repeated subprocess forks within 5s
    ts_runs = 0

    class _FakeTS:
        returncode = 0
        stdout = '{"BackendState": "Running", "Self": {"TailscaleIPs": ["198.51.100.1"], "HostName": "local-node"}, "Peer": {}}'

    monkeypatch.setattr(ht.shutil, "which", lambda cmd: "/usr/bin/tailscale" if cmd == "tailscale" else None)

    def fake_ts_run(*_args, **_kwargs):
        nonlocal ts_runs
        ts_runs += 1
        return _FakeTS()

    monkeypatch.setattr(ht.subprocess, "run", fake_ts_run)
    ts1 = ht._read_tailscale_status()
    ts2 = ht._read_tailscale_status()
    assert ts1["BackendState"] == "Running"
    assert ts2["BackendState"] == "Running"
    assert ts_runs == 1, "Tailscale status should be cached within TAILSCALE_CACHE_TTL_S"

    # 4. Snapshot & overlay carry human-readable status/posture labels and SWR allow_stale works cleanly
    snap = ht.collect_hearth_telemetry(models_dir=tmp_path, force=True, home=tmp_path)
    assert snap["stale"] is False
    assert isinstance(snap["status_label"], str) and len(snap["status_label"]) > 0
    assert isinstance(snap["posture_label"], str) and len(snap["posture_label"]) > 0
    assert isinstance(snap["mesh"]["status_label"], str) and "Connected" in snap["mesh"]["status_label"]
    assert isinstance(snap["drive"]["status_label"], str)
    assert isinstance(snap["quota"]["cloud"]["status_label"], str)
    assert isinstance(snap["quota"]["tenant_quota"]["status_label"], str)
    for svc in snap["services"].values():
        assert isinstance(svc.get("status_label"), str)

    # Expire into SWR stale window -> allow_stale=True serves immediately with stale=True
    cache_key = (str(tmp_path), str(tmp_path))
    with ht._CACHE_LOCK:
        ts_cached, cached_snap = ht._SNAPSHOT_CACHE[cache_key]
        ht._SNAPSHOT_CACHE[cache_key] = (ts_cached - 5.0, cached_snap)

    stale_snap = ht.collect_hearth_telemetry(
        models_dir=tmp_path, force=False, ttl=3.0, stale_ttl=15.0, allow_stale=True, home=tmp_path
    )
    assert stale_snap["stale"] is True
    assert stale_snap["status_label"] == snap["status_label"]

    overlay = ht.get_overlay_telemetry_summary(force=True, home=tmp_path)
    assert isinstance(overlay["status_label"], str)
    assert isinstance(overlay["posture_label"], str)
    assert isinstance(overlay["mesh_status_label"], str)
    assert isinstance(overlay["cloud_status_label"], str)


# ── 4. Cross-Bridge Hygiene Invariants ──────────────────────────────────────


def test_owned_bridges_strict_aither_spelling_lf_and_no_owner_ip_leaks():
    for fname in (
        "awnix_neuralnet_bridge.py",
        "awnix_platform_bridge.py",
        "awnix_hearth_telemetry.py",
    ):
        text = (LINUX_DIR / fname).read_text(encoding="utf-8")
        assert "\r\n" not in text, f"CRLF found in {fname}"
        assert not re.search(r"\bAether\b", text, re.IGNORECASE), f"Aether typo found in {fname}"
        assert not re.search(r"100\.64\.0\.[1-9]\b", text), f"Hardcoded owner tailnet IP found in {fname}"
