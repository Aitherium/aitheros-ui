"""Unit tests for awnix-decision-mesh-sync and fleet-checkin timer registration."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
import urllib.request

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(mod_name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_awnix_decision_mesh_sync_bidirectional_and_timer_wired(tmp_path: Path, monkeypatch):
    for fn in ("awnix-decision-mesh-sync", "awnix-decision-mesh-sync.service", "awnix-decision-mesh-sync.timer"):
        p = LINUX_DIR / fn
        assert p.is_file(), f"{fn} must exist"
        assert b"\r\n" not in p.read_bytes(), f"{fn} must use LF"

    fc = _load("awnix_fc_mesh_sync_mod", "awnix-fleet-checkin")
    assert "awnix-decision-mesh-sync" in fc.BIN_FILES
    assert "awnix-decision-mesh-sync.service" in fc.SYSTEMD_USER_FILES
    assert "awnix-decision-mesh-sync.timer" in fc.SYSTEMD_USER_FILES

    ms = _load("awnix_decision_mesh_sync_mod", "awnix-decision-mesh-sync")
    monkeypatch.setenv("AITHER_DECISIONS_ORIGIN", "spoke-test")

    ddir = tmp_path / ".aither" / "decisions"
    ddir.mkdir(parents=True, exist_ok=True)
    (ddir / "d-loc1.json").write_text(
        json.dumps({
            "id": "d-loc1",
            "title": "Approve release?",
            "summary": "Ready",
            "kind": "decision",
            "urgency": "high",
            "status": "open",
            "default_key": "yes",
            "options": [{"key": "yes", "label": "Approve", "consequence": "Ships"}],
            "facts": ["SHA verified"],
            "source": {"agent": "claude-code", "session_id": "s1"},
        }),
        encoding="utf-8",
    )

    hub_cards = {
        "d-hub2": {
            "id": "d-hub2",
            "title": "Hub ask",
            "summary": "From desktop hub",
            "kind": "decision",
            "urgency": "high",
            "status": "open",
            "default_key": "ok",
            "options": [{"key": "ok", "label": "OK", "consequence": "Proceeds"}],
            "facts": ["live"],
        }
    }

    def opener(req: urllib.request.Request, timeout: float):
        assert (req.get_header("User-agent") or "") == "aither-relay/1.0"
        if req.get_method() == "POST" and req.full_url.endswith("/raise"):
            body = json.loads(req.data.decode("utf-8"))
            hub_cards["d-hub1"] = {**body, "id": "d-hub1", "status": "open"}
            return 200, json.dumps({"decision": hub_cards["d-hub1"]})
        if req.get_method() == "GET" and "status=open" in req.full_url:
            return 200, json.dumps({"decisions": [c for c in hub_cards.values() if c["status"] == "open"]})
        if req.get_method() == "GET" and "status=all" in req.full_url:
            return 200, json.dumps({"decisions": list(hub_cards.values())})
        return 404, "{}"

    r1 = ms.sync_once(home=tmp_path, hub_url="https://hub.example/api/decisions", token="tok", opener=opener, skip_wsl=False)
    assert r1["ok"] is True
    assert "d-loc1->d-hub1" in r1["pushed_new"]
    assert "d-hub2" in r1["pulled_mirrors"]
    assert (ddir / "d-hub2.json").is_file()

    # Phone answers d-hub1 on hub -> flows down to d-loc1.json
    hub_cards["d-hub1"]["status"] = "answered"
    hub_cards["d-hub1"]["answer"] = "yes"
    hub_cards["d-hub1"]["answered_via"] = "phone"
    r2 = ms.sync_once(home=tmp_path, hub_url="https://hub.example/api/decisions", token="tok", opener=opener, skip_wsl=False)
    assert r2["ok"] is True
    assert any("d-loc1:yes" in x for x in r2["pulled_answers"])
    settled = json.loads((ddir / "d-loc1.json").read_text(encoding="utf-8"))
    assert settled["status"] == "answered" and settled["answer"] == "yes"
