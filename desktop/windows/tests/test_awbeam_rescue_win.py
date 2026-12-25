"""Unit tests for Windows awbeam-rescue-win fail-closed CPU rescue viewer."""

from __future__ import annotations

import importlib.util
from pathlib import Path

MOD_PATH = Path(__file__).resolve().parents[1] / "awbeam-rescue-win.py"


def _load():
    spec = importlib.util.spec_from_file_location("awbeam_rescue_win_test", MOD_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_bind_targets_never_binds_wildcard(monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "detect_mesh_ip", lambda: "100.64.0.8")
    targets = mod.bind_targets(9449)
    assert targets == ["127.0.0.1", "100.64.0.8"]
    assert "0.0.0.0" not in targets


def test_assist_grant_and_revoke_lifecycle():
    mod = _load()
    mod.revoke_assist()
    assert mod.get_active_assist() is None
    g = mod.grant_assist(mode="control", ttl_seconds=300, issue="nvenc wedged")
    assert g["ok"] is True and g["mode"] == "control"
    active = mod.get_active_assist()
    assert active is not None and active["grant_id"] == g["grant_id"]
    rev = mod.revoke_assist()
    assert rev["revoked"] is True
    assert mod.get_active_assist() is None


def test_parse_sunshine_nvenc_flags():
    mod = _load()
    ok = mod.parse_sunshine_serverinfo(
        '<root><hostname>DESKTOP</hostname><ServerCodecModeSupport>852225</ServerCodecModeSupport>'
        '<state>SUNSHINE_SERVER_FREE</state><currentgame>0</currentgame></root>'
    )
    sw = mod.parse_sunshine_serverinfo(
        '<root><hostname>DESKTOP</hostname><ServerCodecModeSupport>786689</ServerCodecModeSupport>'
        '<state>SUNSHINE_SERVER_BUSY</state><currentgame>881448767</currentgame></root>'
    )
    assert ok and ok["nvenc_capable"] is True
    assert sw and sw["nvenc_capable"] is False
