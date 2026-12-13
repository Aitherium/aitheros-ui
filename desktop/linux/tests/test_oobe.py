"""Unit tests for awnix-oobe (tenant skinning, multi-profile SSO, voice ops, adaptation profile, LF/portability)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import struct
import wave
from pathlib import Path
from unittest import mock

OOBE_BIN = Path(__file__).resolve().parents[1] / "awnix-oobe"
FAIRY_BIN = Path(__file__).resolve().parents[1] / "awnix-fairy-voice"


def _load_mod(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_tenant_branding_garg_vs_aitherium(tmp_path: Path):
    mod = _load_mod(OOBE_BIN, "oobe_brand")
    garg_cfg = tmp_path / "garg.json"
    garg_cfg.write_text(json.dumps({"tenant": "tnt_garg", "brand": "GargBot"}), encoding="utf-8")
    gb = mod.detect_tenant_brand(garg_cfg)
    assert gb["is_garg"] is True
    assert gb["accent"] == "#F4B740"
    assert "dark matter" not in json.dumps(gb).lower()

    aith_cfg = tmp_path / "aith.json"
    aith_cfg.write_text(json.dumps({"tenant": "tnt_aitherium", "brand": "AitherOS"}), encoding="utf-8")
    ab = mod.detect_tenant_brand(aith_cfg)
    assert ab["is_garg"] is False
    assert ab["brand"] == "AitherOS"
    assert ab["accent"] == "#00E5FF"


def test_read_sso_status_multi_profile_and_flat(tmp_path: Path):
    mod = _load_mod(OOBE_BIN, "oobe_sso")
    auth_p = tmp_path / "auth.json"
    # Multi-profile adk login schema (previously broken — returned signed_in=False!)
    auth_p.write_text(json.dumps({
        "active_profile": "portal",
        "profiles": {
            "local": {"access_token": "ignored-local"},
            "portal": {
                "access_token": "tok_abc123",
                "tenant_id": "tnt_aitherium",
                "user": {"email": "david@aitherium.com", "username": "david"},
            },
        },
    }), encoding="utf-8")
    st = mod.read_sso_status(auth_p)
    assert st["signed_in"] is True
    assert st["email"] == "david@aitherium.com"
    assert st["username"] == "david"

    # Legacy flat schema still works
    flat_p = tmp_path / "auth-flat.json"
    flat_p.write_text(json.dumps({"access_token": "tok_flat", "email": "ops@aitherium.com"}), encoding="utf-8")
    st2 = mod.read_sso_status(flat_p)
    assert st2["signed_in"] is True
    assert st2["email"] == "ops@aitherium.com"

    # Missing file -> signed_in=False
    assert mod.read_sso_status(tmp_path / "missing.json")["signed_in"] is False


def test_apply_adaptation_profile_and_if_needed_gating(tmp_path: Path):
    mod = _load_mod(OOBE_BIN, "oobe_apply")
    state_p = tmp_path / "oobe-state.json"
    assert mod.should_run_oobe(state_p) is True

    res = mod.apply_adaptation_profile(
        display_name="Jason Morse",
        role="operations",
        agent_mode="proactive",
        vision_level="screen",
        layout_mode="command",
        cfg_dir=tmp_path,
        post_live=False,
    )
    assert res["ok"] is True
    assert mod.should_run_oobe(state_p) is False

    prof = json.loads((tmp_path / "user-profile.json").read_text(encoding="utf-8"))
    assert prof["display_name"] == "Jason Morse"
    assert prof["role"] == "operations"
    assert prof["agent_mode"] == "proactive"

    vis = json.loads((tmp_path / "vision-sense.json").read_text(encoding="utf-8"))
    assert vis["enabled"] is True
    assert vis["screen_watch_enabled"] is True
    assert vis["camera_watch_enabled"] is False

    alerts = json.loads((tmp_path / "fairy-alerts.json").read_text(encoding="utf-8"))
    assert alerts["enabled"] is True


def test_run_voice_command_parses_json_and_errors():
    mod = _load_mod(OOBE_BIN, "oobe_voice")
    fake_ok = mock.Mock(returncode=0, stdout='noise line\n{"ok": true, "samples_count": 1, "message": "Voice sample #1 saved."}\n', stderr="")
    with mock.patch.object(mod, "_resolve_bin", return_value="/usr/local/bin/awnix-fairy-voice"), \
         mock.patch.object(mod.subprocess, "run", return_value=fake_ok):
        r = mod.run_voice_command("--enroll-voice", 6, unmute=True)
    assert r["ok"] is True
    assert r["samples_count"] == 1
    assert "saved" in r["message"]

    fake_err = mock.Mock(returncode=1, stdout="", stderr="PipeWire socket unavailable")
    with mock.patch.object(mod, "_resolve_bin", return_value="/usr/local/bin/awnix-fairy-voice"), \
         mock.patch.object(mod.subprocess, "run", return_value=fake_err):
        r2 = mod.run_voice_command("--test-voice", 3, unmute=True)
    assert r2["ok"] is False
    assert "PipeWire" in r2["message"]


def test_fairy_voice_strips_riff_header_and_extracts_voiceprint(tmp_path: Path):
    import math
    fv = _load_mod(FAIRY_BIN, "fairy_voice_oobe_test")
    # Build a synthetic 1-second 16kHz WAV (with RIFF header, matching pw-record stdout)
    sr = 16000
    samples = [int(6000 * math.sin(2 * math.pi * 220 * i / sr) + 3000 * math.sin(2 * math.pi * 660 * i / sr)) for i in range(sr)]
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    wav_path = tmp_path / "sample.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    wav_bytes = wav_path.read_bytes()
    assert wav_bytes[:4] == b"RIFF"
    stripped = fv._strip_wav_header(wav_bytes)
    assert len(stripped) == len(pcm)
    vec = fv._extract_local_voiceprint(wav_bytes)
    assert vec is not None and len(vec) == 24
    peak, voiced = fv._pcm_stats(wav_bytes)
    assert peak > 0.05 and voiced >= 10


def test_oobe_portability_and_lf_endings():
    raw = OOBE_BIN.read_bytes()
    assert b"\r\n" not in raw
    txt = raw.decode("utf-8")
    assert "/home/wzns" not in txt
    assert "/run/user/1000" not in txt
    assert "Aether" not in txt
