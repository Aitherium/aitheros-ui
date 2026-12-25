"""Tests for Aither Hello daemon, HMAC store, fusion, C PAM module, and Hearth UI integration."""
from __future__ import annotations

import getpass
import importlib.machinery
import importlib.util
import json
import math
import os
import shutil
import stat
import struct
import subprocess
import sys
import threading
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_hello_core as hc


def _load_script_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _synth_voice_pcm(base_hz: float, *, duration_s: float = 1.0, rate: int = 16000) -> bytes:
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


def test_embedding_store_hmac_integrity_and_permissions(tmp_path: Path) -> None:
    store = hc.EmbeddingStore(tmp_path / "vault")
    rec = store.add_template("alice", "face", [3.0, 4.0, 0.0], label="ir-front")
    assert rec["label"] == "ir-front"
    assert "embedding" not in rec

    mode_key = stat.S_IMODE(store.key_path.stat().st_mode)
    mode_data = stat.S_IMODE(store.data_path.stat().st_mode)
    assert mode_key == 0o600
    assert mode_data == 0o600

    tmpls = store.get_templates("alice", "face")
    assert len(tmpls) == 1
    assert abs(tmpls[0]["embedding"][0] - 0.6) < 1e-4

    # Default high-assurance policy invariants
    assert store.get_policy("alice", "swaylock") == "face_or_voice"
    assert store.get_policy("alice", "sudo") == "face_and_voice"
    assert store.get_policy("alice", "polkit-1") == "face_and_voice"

    # Tamper with stored JSON without updating HMAC -> fail closed
    raw = json.loads(store.data_path.read_text(encoding="utf-8"))
    raw["payload"]["users"]["alice"]["face"][0]["label"] = "evil-injected"
    store.data_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(hc.StoreIntegrityError):
        store.load()


def test_voice_embedding_distinguishes_speakers_and_rejects_silence() -> None:
    v1_a, ok1, rms1 = hc.extract_voice_embedding(_synth_voice_pcm(140.0))
    v1_b, ok2, _ = hc.extract_voice_embedding(_synth_voice_pcm(142.0))
    v2, ok3, _ = hc.extract_voice_embedding(_synth_voice_pcm(480.0))
    assert ok1 and ok2 and ok3 and v1_a and v1_b and v2
    assert rms1 > 0.01
    assert hc.cosine_similarity(v1_a, v1_b) > 0.90
    assert hc.cosine_similarity(v1_a, v2) < 0.70

    v_sil, ok_sil, _ = hc.extract_voice_embedding(b"\x00\x00" * 16000)
    assert v_sil is None and ok_sil is False
    assert hc.phrase_matches("aither unlock", "Aither, please unlock!") is True
    assert hc.phrase_matches("aither unlock", "hello world") is False


def test_fusion_policies_spoof_rejection_and_lockout(tmp_path: Path) -> None:
    cfg = hc.AitherHelloConfig(
        socket_path=str(tmp_path / "h.sock"),
        storage_dir=str(tmp_path / "store"),
        max_failures=2,
        lockout_seconds=30.0,
    )
    store = hc.EmbeddingStore(cfg.storage_dir)
    v_state = {"s": hc.FaceSample(embedding=[1.0, 0.0, 0.0, 0.0], liveness=0.95, is_ir=True)}
    a_state = {"s": hc.VoiceSample(embedding=[0.0, 1.0, 0.0, 0.0], has_speech=True, rms=0.2, transcript="aither unlock")}
    fusion = hc.FusionEngine(
        cfg,
        store,
        hc.VisionEngine(backend=hc.MockVisionBackend(lambda _t: v_state["s"])),
        hc.VoiceEngine(backend=hc.MockVoiceBackend(lambda _t: a_state["s"])),
    )

    # Unenrolled -> not_enrolled (PAM_IGNORE)
    assert fusion.verify("bob", "swaylock")["decision"] == "not_enrolled"

    store.add_template("bob", "face", [1.0, 0.0, 0.0, 0.0])
    store.add_template("bob", "voice", [0.0, 1.0, 0.0, 0.0])

    # sudo requires both -> allow when both match
    assert fusion.verify("bob", "sudo")["decision"] == "allow"

    # Spoofed face liveness on sudo -> deny even though voice matches
    v_state["s"] = hc.FaceSample(embedding=[1.0, 0.0, 0.0, 0.0], liveness=0.10, is_ir=False)
    r_spoof = fusion.verify("bob", "sudo")
    assert r_spoof["decision"] == "deny"
    assert "liveness_spoof_rejected" in r_spoof["reason"]

    # swaylock (face_or_voice) still allows via valid voice & resets failure streak
    assert fusion.verify("bob", "swaylock")["decision"] == "allow"

    # Two consecutive full failures trigger lockout
    a_state["s"] = hc.VoiceSample(embedding=[0.0, 0.0, 1.0, 0.0], has_speech=True, rms=0.2)
    assert fusion.verify("bob", "swaylock")["decision"] == "deny"
    assert fusion.verify("bob", "swaylock")["decision"] == "deny"
    r_lock = fusion.verify("bob", "swaylock")
    assert r_lock["decision"] == "deny"
    assert "locked_out" in r_lock["reason"]


def test_pam_content_patching_and_unpatching_safe_ordering() -> None:
    cli_mod = _load_script_module("aither_hello_cli_mod", LINUX_DIR / "aither-hello")
    swaylock_orig = (
        "#%PAM-1.0\n"
        "auth        sufficient   pam_unix.so nullok try_first_pass\n"
        "-auth       sufficient   pam_fprintd.so timeout=5\n"
        "auth        include      system-auth\n"
    )
    patched = cli_mod.patch_pam_content(swaylock_orig, "swaylock", "/var/lib/aither-hello/pam_aither_hello.so")
    lines = patched.splitlines()
    unix_idx = next(i for i, ln in enumerate(lines) if "pam_unix.so" in ln)
    hello_idx = next(i for i, ln in enumerate(lines) if "pam_aither_hello.so" in ln)
    fprint_idx = next(i for i, ln in enumerate(lines) if "pam_fprintd.so" in ln)
    assert unix_idx < hello_idx < fprint_idx

    # Idempotent re-patch & clean unpatch
    assert cli_mod.patch_pam_content(patched, "swaylock", "/var/lib/aither-hello/pam_aither_hello.so") == patched
    assert cli_mod.unpatch_pam_content(patched) == swaylock_orig


def test_live_c_pam_to_daemon_e2e(tmp_path: Path) -> None:
    if not shutil.which("gcc"):
        pytest.skip("gcc not available")
    pam_src = LINUX_DIR / "pam" / "pam_aither_hello.c"
    test_src = LINUX_DIR / "pam" / "test_pam_so.c"
    pam_so = tmp_path / "pam_aither_hello.so"
    tester = tmp_path / "test_pam_so"

    subprocess.run(
        ["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared", "-fvisibility=hidden", str(pam_src), "-o", str(pam_so)],
        check=True,
    )
    subprocess.run(
        ["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-rdynamic", str(test_src), "-o", str(tester), "-ldl"],
        check=True,
    )

    user = getpass.getuser()
    sock = str(tmp_path / "aither-hello.sock")
    store_dir = str(tmp_path / "store")
    cfg = hc.AitherHelloConfig(socket_path=sock, storage_dir=store_dir)
    v_state = {"s": hc.FaceSample(embedding=[1.0, 0.0, 0.0, 0.0], liveness=0.96, is_ir=True)}
    a_state = {"s": hc.VoiceSample(embedding=[0.0, 1.0, 0.0, 0.0], has_speech=True, rms=0.22, transcript="aither unlock")}

    daemon = hc.AitherHelloDaemon(
        cfg,
        store=hc.EmbeddingStore(store_dir),
        vision=hc.VisionEngine(backend=hc.MockVisionBackend(lambda _t: v_state["s"])),
        voice=hc.VoiceEngine(backend=hc.MockVoiceBackend(lambda _t: a_state["s"])),
    )
    th = threading.Thread(target=daemon.serve_forever, daemon=True)
    th.start()
    try:
        assert daemon.wait_until_ready(timeout=5.0)
        cli = hc.DaemonClient(sock)
        assert cli.ping()["ok"] is True

        def call_pam(service: str) -> str:
            r = subprocess.run(
                [str(tester), "--so", str(pam_so), "--service", service, "--user", user, "--", f"socket={sock}"],
                capture_output=True,
                text=True,
                check=True,
            )
            return r.stdout.strip()

        assert "PAM_IGNORE" in call_pam("swaylock")
        assert cli.enroll(user, "face", "front-ir")["ok"] is True
        assert cli.enroll(user, "voice", "unlock-phrase")["ok"] is True
        assert "PAM_SUCCESS" in call_pam("sudo")

        v_state["s"] = hc.FaceSample(embedding=[1.0, 0.0, 0.0, 0.0], liveness=0.10, is_ir=False)
        assert "PAM_AUTH_ERR" in call_pam("sudo")
        assert "PAM_SUCCESS" in call_pam("swaylock")

        a_state["s"] = hc.VoiceSample(embedding=[0.0, 0.0, 1.0, 0.0], has_speech=True, rms=0.22)
        assert "PAM_AUTH_ERR" in call_pam("swaylock")
    finally:
        daemon.stop()
        th.join(timeout=3.0)


def test_hearth_ui_and_fleet_checkin_wiring() -> None:
    shell_txt = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "Senses, Audio & Hello" in shell_txt
    assert "Fix AMD ACP Mic" in shell_txt
    assert "aither-hellod" in shell_txt
    assert "vu-bar" in shell_txt
    assert 'stack.add_named(p_hello, "hello")' in shell_txt
    assert "Enable PAM Login (Lock" in shell_txt
    assert "run `aither-hello pam enable`" not in shell_txt

    fc_mod = _load_script_module("awnix_fleet_checkin_hello_mod", LINUX_DIR / "awnix-fleet-checkin")
    for required_bin in ("aither-hello", "aither-hellod", "awnix-mic-fix", "awnix_audio_fix.py", "awnix_hello_core.py"):
        assert required_bin in fc_mod.BIN_FILES
    assert "aither-hellod.service" in fc_mod.SYSTEMD_USER_FILES
