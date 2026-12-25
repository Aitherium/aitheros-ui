"""Tests for cold-boot greetd system daemon, HMAC vault sync, and unified Fairy <-> Hello voiceprint store."""
from __future__ import annotations

import configparser
import getpass
import importlib.machinery
import importlib.util
import json
import math
import os
import stat
import struct
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_hello_core as hc
import awnix_hello_sync as hs


def _load_script_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _synth_voice_pcm(base_hz: float, *, duration_s: float = 1.2, rate: int = 16000) -> bytes:
    n = int(duration_s * rate)
    out = bytearray()
    for i in range(n):
        t = i / rate
        env = 0.6 + 0.4 * math.sin(2.0 * math.pi * 3.0 * t)
        s = env * (
            0.55 * math.sin(2.0 * math.pi * base_hz * t)
            + 0.30 * math.sin(2.0 * math.pi * (base_hz * 2.0) * t)
            + 0.15 * math.sin(2.0 * math.pi * (base_hz * 3.0) * t)
        )
        v = max(-32767, min(32767, int(round(s * 9000))))
        out.extend(struct.pack("<h", v))
    return bytes(out)


def test_system_service_unit_directives_and_lf() -> None:
    unit_path = LINUX_DIR / "aither-hellod-system.service"
    raw = unit_path.read_bytes()
    assert b"\r" not in raw, "aither-hellod-system.service must use pure LF line endings"

    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(raw.decode("utf-8"))

    assert parser.has_section("Unit")
    assert parser.has_section("Service")
    assert parser.has_section("Install")

    after = parser.get("Unit", "After")
    assert "systemd-udev-settle.service" in after
    assert "local-fs.target" in after
    assert parser.get("Unit", "Before") == "greetd.service"

    assert parser.get("Service", "RuntimeDirectory") == "aither-hello"
    assert parser.get("Service", "RuntimeDirectoryMode") == "0755"
    assert parser.get("Service", "StateDirectory") == "aither-hello"
    assert parser.get("Service", "MemoryHigh") == "256M"
    assert parser.get("Service", "MemoryMax") == "512M"
    assert parser.get("Service", "ExecStart") == (
        "/usr/bin/python3 /var/lib/aither-hello/bin/aither-hellod "
        "--system --socket /run/aither-hello/aither-hello.sock "
        "--storage-dir /var/lib/aither-hello/vault"
    )
    assert parser.get("Install", "WantedBy") == "multi-user.target"


def test_install_system_daemon_stages_files_modes_models_and_verifies_ping(tmp_path: Path) -> None:
    src_bin = tmp_path / "src_bin"
    src_bin.mkdir()
    for fname in (
        "aither-hellod",
        "awnix_hello_core.py",
        "awnix_hello_neural.py",
        "awnix_audio_fix.py",
        "awnix_hello_sync.py",
    ):
        (src_bin / fname).write_text(f"# stub {fname}\n", encoding="utf-8")

    models_src = tmp_path / "models_src"
    models_src.mkdir()
    (models_src / "face_sface.onnx").write_bytes(b"ONNX_STUB")

    sys_root = tmp_path / "var_lib_aither_hello"
    unit_dst = tmp_path / "etc_systemd" / "aither-hellod-system.service"
    sock_path = tmp_path / "run_aither_hello" / "aither-hello.sock"

    daemon = hc.AitherHelloDaemon(
        hc.AitherHelloConfig(
            socket_path=str(sock_path),
            storage_dir=str(sys_root / "vault"),
            allow_system_mode_socket=True,
        )
    )
    th = threading.Thread(target=daemon.serve_forever, daemon=True)
    th.start()
    try:
        assert daemon.wait_until_ready(timeout=5.0)
        res = hs.install_system_daemon(
            src_bin,
            LINUX_DIR / "aither-hellod-system.service",
            system_root=sys_root,
            unit_dst=unit_dst,
            socket_path=sock_path,
            models_src_dir=models_src,
            enable_service=False,
            verify_ping=True,
        )
    finally:
        daemon.stop()
        th.join(timeout=3.0)

    assert res["ok"] is True
    assert res["ping_ok"] is True
    assert res["ping"]["service"] == "aither-hellod"
    assert len(res["staged_files"]) == 5
    assert unit_dst.is_file()
    assert stat.S_IMODE(unit_dst.stat().st_mode) == 0o644
    assert stat.S_IMODE((sys_root / "bin" / "aither-hellod").stat().st_mode) == 0o755
    for py_name in ("awnix_hello_core.py", "awnix_hello_neural.py", "awnix_audio_fix.py", "awnix_hello_sync.py"):
        assert stat.S_IMODE((sys_root / "bin" / py_name).stat().st_mode) == 0o644
    assert stat.S_IMODE((sys_root / "vault").stat().st_mode) == 0o700
    assert (sys_root / "models" / "face_sface.onnx").is_file()
    assert stat.S_IMODE((sys_root / "models" / "face_sface.onnx").stat().st_mode) == 0o644


def test_install_system_daemon_privileged_commands_and_fail_closed(tmp_path: Path) -> None:
    src_bin = tmp_path / "src_bin"
    src_bin.mkdir()
    for fname in (
        "aither-hellod",
        "awnix_hello_core.py",
        "awnix_hello_neural.py",
        "awnix_audio_fix.py",
        "awnix_hello_sync.py",
    ):
        (src_bin / fname).write_text(f"# {fname}\n", encoding="utf-8")

    sys_root = tmp_path / "sys_root"
    unit_dst = tmp_path / "etc_sys" / "aither-hellod-system.service"
    sock_path = tmp_path / "run_sock" / "aither-hello.sock"

    recorded: List[List[str]] = []

    def spy_priv(argv, check=False, **_kw):
        cmd = [str(x) for x in argv]
        recorded.append(cmd)
        # Simulate inactive before install so systemctl enable --now runs cleanly
        if cmd[:3] == ["systemctl", "is-active", "--quiet"]:
            return subprocess.CompletedProcess(cmd, 3, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    daemon = hc.AitherHelloDaemon(
        hc.AitherHelloConfig(
            socket_path=str(sock_path),
            storage_dir=str(tmp_path / "live_vault"),
            allow_system_mode_socket=True,
        )
    )
    th = threading.Thread(target=daemon.serve_forever, daemon=True)
    th.start()
    try:
        assert daemon.wait_until_ready(timeout=5.0)
        res = hs.install_system_daemon(
            src_bin,
            LINUX_DIR / "aither-hellod-system.service",
            system_root=sys_root,
            unit_dst=unit_dst,
            socket_path=sock_path,
            enable_service=True,
            verify_ping=True,
            run_priv=spy_priv,
        )
    finally:
        daemon.stop()
        th.join(timeout=3.0)

    assert res["ok"] is True
    assert res["service_enabled"] is True
    assert res["ping_ok"] is True

    assert any(c[:4] == ["install", "-m", "0755", "-o"] and c[-1].endswith("/bin/aither-hellod") for c in recorded)
    assert any(c[:4] == ["install", "-m", "0644", "-o"] and c[-1].endswith("/bin/awnix_hello_core.py") for c in recorded)
    assert any(c[:4] == ["install", "-m", "0644", "-o"] and c[-1].endswith("aither-hellod-system.service") for c in recorded)
    assert any(c[:2] == ["chmod", "0700"] and c[-1].endswith("/vault") for c in recorded)
    assert ["systemctl", "daemon-reload"] in recorded
    assert ["systemctl", "enable", "--now", "aither-hellod-system.service"] in recorded

    # Missing socket -> ping fails closed
    res_fail = hs.install_system_daemon(
        src_bin,
        LINUX_DIR / "aither-hellod-system.service",
        system_root=sys_root,
        unit_dst=unit_dst,
        socket_path=tmp_path / "missing.sock",
        enable_service=True,
        verify_ping=True,
        ping_timeout_s=0.35,
        run_priv=spy_priv,
    )
    assert res_fail["ok"] is False
    assert res_fail["ping_ok"] is False
    assert "ping_failed" in res_fail["error"]


def test_sync_user_vault_to_system_resigns_preserves_users_strips_media_and_fails_on_tamper(tmp_path: Path) -> None:
    alice_dir = tmp_path / "alice_vault"
    sys_dir = tmp_path / "system_vault"

    # Pre-seed another user in the system vault to verify multi-user preservation
    sys_store_init = hc.EmbeddingStore(sys_dir)
    sys_store_init.add_template("carol", "face", [0.0, 0.0, 1.0, 0.0], label="carol-ir")

    alice_store = hc.EmbeddingStore(alice_dir)
    alice_store.add_template(
        "alice",
        "face",
        [1.0, 0.0, 0.0, 0.0],
        label="alice-face",
        meta={
            "is_ir": True,
            "backend": "onnx_sface",
            "image_b64": "AAAA_LEAKED_IMAGE",
            "jpeg": "RAW_JPEG_BYTES",
        },
    )
    alice_store.add_template(
        "alice",
        "voice",
        [0.0, 1.0, 0.0, 0.0],
        label="alice-voice",
        meta={
            "phrase": "aither unlock",
            "raw_pcm": "RAW_PCM_LEAK",
            "audio_b64": "AUDIO_B64_LEAK",
            "sample_path": "/home/alice/.config/awnix/voice-sample-last.wav",
            "oversized": "X" * 600,
        },
    )
    alice_store.set_policy("alice", "greetd", "face_or_voice")
    alice_store.set_policy("alice", "sudo", "face_and_voice")

    # Persist per-user options (compatible with neural-biometrics require_phrase option)
    alice_payload = alice_store.load()
    alice_payload["users"]["alice"]["options"] = {"require_phrase": True, "default_phrase": "open sesame"}
    alice_store.save(alice_payload)

    # Plant stray raw media files inside user vault dir — must NEVER be copied
    (alice_dir / "debug_capture.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    (alice_dir / "voice_clip.wav").write_bytes(b"RIFF....WAVE")

    res = hs.sync_user_vault_to_system("alice", alice_dir, sys_dir)
    assert res["ok"] is True
    assert res["synced"] is True
    assert res["face_count"] == 1
    assert res["voice_count"] == 1
    assert res["options"]["require_phrase"] is True

    # Strict permissions & independent cryptographic key
    assert stat.S_IMODE(sys_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE((sys_dir / "store.key").stat().st_mode) == 0o600
    assert stat.S_IMODE((sys_dir / "store.json").stat().st_mode) == 0o600
    assert (sys_dir / "store.key").read_text(encoding="utf-8") != (alice_dir / "store.key").read_text(encoding="utf-8")

    # Zero raw media files copied into system vault dir
    assert sorted(p.name for p in sys_dir.iterdir()) == ["store.json", "store.key"]

    # System vault HMAC passes, Carol preserved, forbidden metadata stripped
    sys_store = hc.EmbeddingStore(sys_dir)
    sys_payload = sys_store.load()
    assert len(sys_payload["users"]["carol"]["face"]) == 1
    assert len(sys_payload["users"]["alice"]["face"]) == 1
    assert len(sys_payload["users"]["alice"]["voice"]) == 1
    assert sys_payload["users"]["alice"]["options"]["require_phrase"] is True

    face_meta = sys_payload["users"]["alice"]["face"][0]["meta"]
    assert face_meta["is_ir"] is True
    assert face_meta["backend"] == "onnx_sface"
    assert "image_b64" not in face_meta and "jpeg" not in face_meta

    voice_meta = sys_payload["users"]["alice"]["voice"][0]["meta"]
    assert voice_meta["phrase"] == "aither unlock"
    for forbidden in ("raw_pcm", "audio_b64", "sample_path", "oversized"):
        assert forbidden not in voice_meta

    # Tampered user vault fails closed and leaves system vault intact
    tampered = json.loads((alice_dir / "store.json").read_text(encoding="utf-8"))
    tampered["payload"]["users"]["alice"]["face"][0]["label"] = "evil-tamper"
    (alice_dir / "store.json").write_text(json.dumps(tampered), encoding="utf-8")

    bad_res = hs.sync_user_vault_to_system("alice", alice_dir, sys_dir)
    assert bad_res["ok"] is False
    assert bad_res["synced"] is False
    assert "integrity" in bad_res["error"]
    assert sys_store.load()["users"]["alice"]["face"][0]["label"] == "alice-face"


def test_system_daemon_status_and_cold_boot_greetd_e2e(tmp_path: Path) -> None:
    user = getpass.getuser()
    user_dir = tmp_path / "user_vault"
    sys_dir = tmp_path / "system_vault"
    unit_dst = tmp_path / "aither-hellod-system.service"
    unit_dst.write_text((LINUX_DIR / "aither-hellod-system.service").read_text(encoding="utf-8"), encoding="utf-8")
    sys_sock = tmp_path / "system.sock"

    user_store = hc.EmbeddingStore(user_dir)
    user_store.add_template(user, "face", [1.0, 0.0, 0.0, 0.0], label="ir-front")
    user_store.add_template(user, "voice", [0.0, 1.0, 0.0, 0.0], label="unlock")

    def fake_systemctl(argv):
        return subprocess.CompletedProcess(list(argv), 0, "active\n", "")

    # Live system daemon with empty vault BEFORE sync -> ping_ok=True, templates_synced=False
    v_sample = hc.FaceSample(embedding=[1.0, 0.0, 0.0, 0.0], liveness=0.95, is_ir=True)
    a_sample = hc.VoiceSample(embedding=[0.0, 1.0, 0.0, 0.0], has_speech=True, rms=0.18, transcript="aither unlock")
    daemon = hc.AitherHelloDaemon(
        hc.AitherHelloConfig(
            socket_path=str(sys_sock),
            storage_dir=str(sys_dir),
            allow_system_mode_socket=True,
        ),
        store=hc.EmbeddingStore(sys_dir),
        vision=hc.VisionEngine(backend=hc.MockVisionBackend(lambda _t: v_sample)),
        voice=hc.VoiceEngine(backend=hc.MockVoiceBackend(lambda _t: a_sample)),
    )
    th = threading.Thread(target=daemon.serve_forever, daemon=True)
    th.start()
    try:
        assert daemon.wait_until_ready(timeout=5.0)
        st_before = hs.system_daemon_status(
            user,
            unit_path=unit_dst,
            socket_path=sys_sock,
            user_store_dir=user_dir,
            system_vault_dir=sys_dir,
            run_cmd=fake_systemctl,
        )
        assert st_before["ping_ok"] is True
        assert st_before["enabled"] is True
        assert st_before["active"] is True
        assert st_before["system_enrolled"] is False
        assert st_before["templates_synced"] is False
        assert st_before["ready_for_greetd"] is False

        # Sync via internal stdin helper CLI to prove privileged merge codepath too
        sanitized = hs._sanitize_user_entry(user_store.load()["users"][user])
        proc = subprocess.run(
            [
                sys.executable,
                str(LINUX_DIR / "awnix_hello_sync.py"),
                "--internal-merge-system-vault",
                "--system-vault",
                str(sys_dir),
            ],
            input=json.dumps({"user": user, "entry": sanitized}),
            capture_output=True,
            text=True,
            check=True,
        )
        helper_res = json.loads(proc.stdout)
        assert helper_res["ok"] is True
        assert helper_res["face_count"] == 1
        assert helper_res["voice_count"] == 1

        # Now system daemon status & cold-boot greetd verification both pass immediately
        st_after = hs.system_daemon_status(
            user,
            unit_path=unit_dst,
            socket_path=sys_sock,
            user_store_dir=user_dir,
            system_vault_dir=sys_dir,
            run_cmd=fake_systemctl,
        )
        assert st_after["ping_ok"] is True
        assert st_after["system_enrolled"] is True
        assert st_after["system_face_count"] == 1
        assert st_after["system_voice_count"] == 1
        assert st_after["templates_synced"] is True
        assert st_after["vault_in_sync"] is True
        assert st_after["ready_for_greetd"] is True

        ver = hc.DaemonClient(str(sys_sock)).verify(user, service="greetd")
        assert ver["ok"] is True
        assert ver["decision"] == "allow"
    finally:
        daemon.stop()
        th.join(timeout=3.0)


def test_unified_voice_enrollment_updates_fairy_hello_and_system_vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user = "wzns"
    hello_dir = tmp_path / "hello_store"
    fairy_path = tmp_path / "voice-profile.json"
    sys_dir = tmp_path / "system_vault"

    # Initial status: not_enrolled
    st0 = hs.import_existing_fairy_profile_status(user, hello_store_dir=hello_dir, fairy_profile_path=fairy_path)
    assert st0["status"] == "not_enrolled"
    assert st0["unified"] is False

    # Pure silence fails atomically without creating either file
    sil_res = hs.sync_voice_enrollment(
        b"\x00\x00" * 16000,
        user,
        hello_store_dir=hello_dir,
        fairy_profile_path=fairy_path,
        system_vault_dir=sys_dir,
    )
    assert sil_res["ok"] is False
    assert sil_res["error"] == "no_speech_detected"
    assert not fairy_path.exists()
    assert not (hello_dir / "store.json").exists()

    # Enroll once with speaker A -> updates Fairy 24-dim centroid + Hello store + system vault
    pcm_a1 = _synth_voice_pcm(140.0)
    pcm_a2 = _synth_voice_pcm(142.0)
    pcm_b = _synth_voice_pcm(490.0)

    res = hs.sync_voice_enrollment(
        pcm_a1,
        user,
        phrase="aither unlock",
        hello_store_dir=hello_dir,
        fairy_profile_path=fairy_path,
        system_vault_dir=sys_dir,
    )
    assert res["ok"] is True
    assert res["unified"] is True
    assert res["fairy_updated"] is True
    assert res["fairy_dim"] == 24
    assert res["fairy_samples_count"] == 1
    assert res["hello_updated"] is True
    assert res["hello_dim"] >= 64
    assert res["system_vault_synced"] is True

    assert stat.S_IMODE(fairy_path.stat().st_mode) == 0o600
    fdoc = json.loads(fairy_path.read_text(encoding="utf-8"))
    assert len(fdoc["centroid"]) == 24
    assert fdoc["unified_hello"] is True
    assert fdoc["hello_template_id"] == res["hello_template"]["id"]

    # System vault received the exact synced voice template
    sys_tmpls = hc.EmbeddingStore(sys_dir).get_templates(user, "voice")
    assert len(sys_tmpls) == 1
    assert sys_tmpls[0]["id"] == res["hello_template"]["id"]

    # Verify Fairy extractor parity and live verification against unified voice-profile.json
    fv = _load_script_module("awnix_fairy_sync_parity", LINUX_DIR / "awnix-fairy-voice")
    monkeypatch.setattr(fv, "VOICE_PROFILE_FILE", fairy_path)
    vec_sync = hs.extract_fairy_voiceprint(pcm_a1)
    vec_fairy = fv._extract_local_voiceprint(pcm_a1)
    assert vec_sync is not None and vec_fairy is not None
    assert hc.cosine_similarity(vec_sync, vec_fairy) > 0.99999

    ver_same = fv._verify_local_voiceprint(pcm_a2, threshold=0.78)
    ver_diff = fv._verify_local_voiceprint(pcm_b, threshold=0.78)
    assert ver_same is not None and ver_same[0] is True
    assert ver_diff is not None and ver_diff[0] is False

    # Unification status now reports unified
    st_u = hs.import_existing_fairy_profile_status(user, hello_store_dir=hello_dir, fairy_profile_path=fairy_path)
    assert st_u["status"] == "unified"
    assert st_u["unified"] is True
    assert st_u["fairy_enrolled"] is True
    assert st_u["hello_voice_enrolled"] is True
    assert "aither-hello" not in st_u["summary"]


def test_sync_voice_enrollment_uses_neural_extractor_when_present(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeNeural:
        @staticmethod
        def extract_neural_voice(raw_pcm: bytes, *, sample_rate: int = 16000, models_dir=None):
            vec = [1.0 if i == 0 else 0.0 for i in range(192)]
            return {
                "embedding": vec,
                "has_speech": True,
                "rms": 0.19,
                "backend": "onnx_wespeaker",
                "latency_ms": 14.2,
            }

    monkeypatch.setattr(hs, "_hello_neural", _FakeNeural())
    hello_dir = tmp_path / "hello_neural"
    fairy_path = tmp_path / "fairy_neural.json"
    res = hs.sync_voice_enrollment(
        _synth_voice_pcm(160.0),
        "wzns",
        hello_store_dir=hello_dir,
        fairy_profile_path=fairy_path,
    )
    assert res["ok"] is True
    assert res["hello_backend"] == "onnx_wespeaker"
    assert res["hello_dim"] == 192
    assert res["fairy_dim"] == 24
    tmpls = hc.EmbeddingStore(hello_dir).get_templates("wzns", "voice")
    assert len(tmpls) == 1
    assert tmpls[0]["dim"] == 192
    assert tmpls[0]["meta"]["backend"] == "onnx_wespeaker"


def test_fairy_voice_enroll_and_reset_hooks_sync_and_preserve_face(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fv = _load_script_module("awnix_fairy_voice_hooks_mod", LINUX_DIR / "awnix-fairy-voice")
    user = getpass.getuser()
    fairy_path = tmp_path / "voice-profile.json"
    hello_dir = tmp_path / "hello_store"

    # Pre-enroll a face template so we prove voice reset NEVER deletes face templates
    hc.EmbeddingStore(hello_dir).add_template(user, "face", [1.0, 0.0, 0.0, 0.0], label="ir-face")

    monkeypatch.setattr(fv, "VOICE_PROFILE_FILE", fairy_path)
    monkeypatch.setattr(fv, "HELLO_STORE_DIR", hello_dir)
    monkeypatch.setattr(fv, "_is_default_mic_muted", lambda: False)
    monkeypatch.setattr(fv, "_record_raw_pcm", lambda dur: (_synth_voice_pcm(150.0), None))
    monkeypatch.setattr(fv, "_save_last_sample_wav", lambda raw: str(tmp_path / "last.wav"))
    monkeypatch.setattr(fv, "_read_cloud_token", lambda: "")
    monkeypatch.setattr(fv, "_osd", lambda *a, **kw: None)

    enr = fv._enroll_voice_profile(duration_s=3.0)
    assert enr["ok"] is True
    assert enr["hello_synced"] is True
    assert fairy_path.is_file()
    store = hc.EmbeddingStore(hello_dir)
    assert len(store.get_templates(user, "voice")) == 1
    assert len(store.get_templates(user, "face")) == 1

    # Reset clears both voice stores while preserving face template
    rst = fv._reset_voice_profile(user=user)
    assert rst["ok"] is True
    assert rst["reset"] is True
    assert rst["hello_synced"] is True
    assert not fairy_path.exists()
    assert len(store.get_templates(user, "voice")) == 0
    assert len(store.get_templates(user, "face")) == 1


def test_voice_sync_preserves_existing_system_face_templates(tmp_path: Path) -> None:
    user = "wzns"
    hello_dir = tmp_path / "hello_voice_only"
    fairy_path = tmp_path / "voice-profile.json"
    sys_dir = tmp_path / "sys_vault"

    # Pre-seed a face template directly in system vault (not in user vault)
    hc.EmbeddingStore(sys_dir).add_template(user, "face", [1.0, 0.0, 0.0, 0.0], label="greetd-face")

    res = hs.sync_voice_enrollment(
        _synth_voice_pcm(155.0),
        user,
        hello_store_dir=hello_dir,
        fairy_profile_path=fairy_path,
        system_vault_dir=sys_dir,
    )
    assert res["ok"] is True
    assert res["system_vault_synced"] is True
    sys_store = hc.EmbeddingStore(sys_dir)
    assert len(sys_store.get_templates(user, "voice")) == 1
    assert len(sys_store.get_templates(user, "face")) == 1

    # Resetting voice also preserves the system vault's face template
    rst = hs.reset_voice_profiles(
        user,
        hello_store_dir=hello_dir,
        fairy_profile_path=fairy_path,
        system_vault_dir=sys_dir,
    )
    assert rst["ok"] is True
    assert rst["system_vault_synced"] is True
    assert len(sys_store.get_templates(user, "voice")) == 0
    assert len(sys_store.get_templates(user, "face")) == 1

