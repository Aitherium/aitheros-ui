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


def test_collect_status_reports_input_capability_and_detect_mesh_ip_fallback(monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "probe_sunshine_local", lambda port=47989: None)
    monkeypatch.setattr(mod, "read_gpu_guard_state", lambda: None)
    monkeypatch.setattr(mod, "detect_mesh_ip", lambda: "100.64.0.8")
    st = mod.collect_status()
    assert st["ok"] is True
    assert st["service"] == "awbeam-rescue-win"
    assert st["transport"] == "cpu_gdi_rescue"
    assert st["mesh_ip"] == "100.64.0.8"
    assert st["remote_url"] == "http://100.64.0.8:9449/"
    assert st["input_capable"] is (mod.os.name == "nt")
    assert st["input_backend"] == ("SendInput" if mod.os.name == "nt" else None)

    # Verify detect_mesh_ip falls back to socket.getaddrinfo when tailscale binary is unavailable
    mod2 = _load()

    def _raise_oserror(*_args, **_kwargs):
        raise OSError("tailscale missing")

    monkeypatch.setattr(mod2.subprocess, "run", _raise_oserror)
    monkeypatch.setattr(
        mod2.socket,
        "getaddrinfo",
        lambda *_a, **_kw: [
            (mod2.socket.AF_INET, mod2.socket.SOCK_STREAM, 6, "", ("192.168.1.232", 0)),
            (mod2.socket.AF_INET, mod2.socket.SOCK_STREAM, 6, "", ("100.64.0.8", 0)),
        ],
    )
    assert mod2.detect_mesh_ip() == "100.64.0.8"


def test_windows_fleet_checkin_provisions_awbeam_rescue_task_and_firewall():
    ps1_path = Path(__file__).resolve().parents[1] / "aither-windows-fleet-checkin.ps1"
    raw = ps1_path.read_bytes()
    assert b"\r\n" not in raw, "CRLF detected in aither-windows-fleet-checkin.ps1"
    text = raw.decode("utf-8")

    assert "function Ensure-AwbeamRescueService" in text
    assert 'AitherOS-awbeam-rescue' in text
    assert 'AitherOS-awbeam-rescue-9449' in text
    assert '100.64.0.0/10' in text
    assert '-LocalPort $Port' in text
    assert '-ErrorAction Stop' in text
    assert 'awbeam-rescue-win.py' in text
    assert 'awbeam_rescue = $awbeamRescue' in text
    # Must run in both dirty-worktree and normal checkin paths
    assert text.count("Ensure-AwbeamRescueService -RepoRoot $RepoDir") >= 2

