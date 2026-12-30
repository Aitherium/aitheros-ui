"""Unit tests for awnix_neuralnet_bridge (AitherNet Universe + L0-L12 NeuralNet + Pulse)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import awnix_neuralnet_bridge as nn  # noqa: E402


def _mock_http(url: str, timeout: float = 2.0, headers=None):
    if "/api/aithernet/galaxy" in url:
        return True, 200, {
            "schema": "aither.aithernet-galaxy/1",
            "view": "public",
            "totals": {"meshes": 2, "devices": 12, "devices_online": "5", "inference_per_sec": 0.42},
        }, None
    if url.endswith("/stats"):
        return True, 200, {"running": True, "uptime_seconds": 1200, "mailboxes": 374, "packets_per_second": 14.5}, None
    if url.endswith("/mailboxes"):
        return True, 200, {
            "count": 2,
            "mailboxes": [
                {"service": "AitherPulse", "sent": 100, "received": 250, "dropped": 0, "inbox_total": 3},
                {"service": "AitherStrata", "sent": 40, "received": 50, "dropped": 2, "inbox_total": 4},
            ],
        }, None
    if url.endswith("/metrics/json"):
        return True, 200, {
            "cpu_percent": 31.2,
            "memory_percent": 54.0,
            "memory_mb": 42000.0,
            "disk_percent": 71.0,
            "events_per_minute": 142.0,
            "total_pain_score": 0.59,
        }, None
    if url.endswith("/pain/dashboard"):
        return True, 200, {
            "total_pain_score": 0.59,
            "pain_level": "medium",
            "active_pain_signals": 1,
            "top_pain_points": [
                {"id": "disk_high", "category": "resource", "severity": 0.59, "message": "Low Disk Space: 97.9%", "source": "aitherpulse"},
            ],
        }, None
    if "/events/history" in url:
        return True, 200, {"events": [{"id": "ev1", "source": "StrataData", "type": "custom", "priority": "low"}]}, None
    return False, 404, {}, "not found"


def test_snapshot_fuses_galaxy_flux_pulse_and_13_layers(tmp_path: Path):
    snap = nn.build_neuralnet_snapshot(
        force=True,
        home=tmp_path,
        http_fn=_mock_http,
        systemctl_runner=lambda u: "active",
        tcp_probe_fn=lambda h, p, t: (True, 1.4),
    )
    assert snap["ok"] is True
    assert snap["schema"] == "aither.fairies-neuralnet/1"
    assert snap["mode"] == "live_mesh"
    assert len(snap["layers"]) == 13
    assert [l["id"] for l in snap["layers"]] == list(nn.LAYER_ORDER)
    assert snap["totals"]["meshes"] == 2
    assert snap["totals"]["devices"] == 12
    assert snap["totals"]["flux_mailboxes"] == 374
    assert snap["pulse"]["source"] == "live_pulse"
    assert snap["pulse"]["active_pain_signals"] == 1
    assert snap["pulse"]["pain_points"][0]["target_node_id"] == "svc:Strata"
    node_ids = {n["id"] for n in snap["nodes"]}
    assert "mesh:aitherium-core" in node_ids
    assert "mesh:federation" in node_ids
    assert "gpu:rtx5090" in node_ids
    assert "layer:L6" in node_ids
    assert "agent:aither" in node_ids
    assert "svc:Strata" in node_ids


def test_pain_ack_snooze_resolve_and_probe_verbs(tmp_path: Path):
    code, res = nn.execute_neuralnet_verb("ack_pain", {"pain_id": "disk_high"}, home=tmp_path)
    assert code == 200 and res["ok"] is True

    code2, res2 = nn.execute_neuralnet_verb("snooze_pain", {"pain_id": "disk_high", "minutes": 15}, home=tmp_path)
    assert code2 == 200 and res2["ok"] is True

    snap = nn.build_neuralnet_snapshot(
        force=True,
        home=tmp_path,
        http_fn=_mock_http,
        systemctl_runner=lambda u: "active",
        tcp_probe_fn=lambda h, p, t: (True, 2.2),
    )
    assert snap["pulse"]["active_pain_signals"] == 0
    assert snap["pulse"]["pain_points"][0]["acked"] is True
    assert snap["pulse"]["pain_points"][0]["snoozed"] is True

    code3, res3 = nn.execute_neuralnet_verb("resolve_pain", {"pain_id": "disk_high"}, home=tmp_path)
    assert code3 == 200 and res3["ok"] is True

    code4, res4 = nn.execute_neuralnet_verb(
        "probe_node",
        {"node_id": "gpu:rtx5090"},
        home=tmp_path,
        tcp_probe_fn=lambda h, p, t: (True, 1.8),
    )
    assert code4 == 200 and res4["reachable"] is True and res4["port"] == 8126

    code5, res5 = nn.execute_neuralnet_verb("stage_remediation", {"node_id": "svc:Strata", "kind": "ignis_triage"}, home=tmp_path)
    assert code5 == 200 and res5["status"] == "pending_approval" and res5["decision_card_id"].startswith("dc-nn-")
