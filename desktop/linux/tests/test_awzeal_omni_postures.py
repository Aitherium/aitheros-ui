#!/usr/bin/env python3
"""Tests for v3 Omni Skydive postures (skydive-4b-omni & zeal-35b-128e-omni) and fleet-checkin posture respect."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent


def test_v3_omni_systemd_units_portable_and_tuned() -> None:
    unit_4b = (LINUX_DIR / "awzeal-aitherbits-4b-omni.service").read_text(encoding="utf-8")
    unit_35b = (LINUX_DIR / "awzeal-35b-128e-omni.service").read_text(encoding="utf-8")

    for name, txt in (("4b", unit_4b), ("35b-128e", unit_35b)):
        assert "/home/wzns" not in txt, f"{name} unit must use portable %h paths"
        assert "AWZEAL_PREFIX_KV=1" in txt
        assert "AWZEAL_PKV_MIN_TOKENS=64" in txt
        assert "--audio-proj" in txt
        assert "--whisper-gguf" in txt
        assert "--mmproj" in txt
        assert "--port 10000" in txt
        assert "awzeal-v2-5070.service" in txt  # Conflicts=

    assert "AWZEAL_KV_FP16=1" in unit_4b
    assert "aitherbits-4b-v3-omni" in unit_4b
    assert "aither-grounder" in unit_4b

    assert "--ple-file" in unit_35b
    assert "--ple-mode mmap" in unit_35b
    assert "--no-ple-ram" in unit_35b
    assert "aitherzeal-35b-128e-omni" in unit_35b


def test_awzeal_model_posture_skydive_4b_and_35b_128e(tmp_path: Path) -> None:
    script = LINUX_DIR / "awzeal-model-posture"
    # Strip any CRLF in a temp copy if running from Windows mount
    local_copy = tmp_path / "awzeal-model-posture"
    local_copy.write_bytes(script.read_bytes().replace(b"\r\n", b"\n"))
    local_copy.chmod(0o755)

    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True)
    (model_dir / "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf").write_bytes(b"gguf")
    (model_dir / "AitherBits-4B-v3-Omni-GUI-AudioVision-LoRA.gguf").write_bytes(b"lora")
    (model_dir / "AitherZeal-35B-128E-v3-Hadamard-Zipf.gguf").write_bytes(b"gguf")

    env = dict(os.environ)
    env.update(
        {
            "HOME": str(tmp_path),
            "AITHER_HOME": str(tmp_path / ".aither"),
            "AWZEAL_MODEL_DIR": str(model_dir),
            "AWPOOL_STATE_FILE": str(tmp_path / ".config" / "aither" / "active-posture.json"),
            "AWZEAL_SKIP_SYSTEMCTL": "1",
            "AWZEAL_SKIP_WAYBAR_SIGNAL": "1",
        }
    )

    r4 = subprocess.run([str(local_copy), "set", "skydive-4b-omni"], env=env, capture_output=True, text=True, check=True)
    assert "skydive-4b-omni" in r4.stdout
    ap = json.loads((tmp_path / ".config" / "aither" / "active-posture.json").read_text(encoding="utf-8"))
    assert ap["posture"] == "skydive-4b-omni"
    assert ap["awzeal_posture"] == "skydive-4b-omni"
    assert ap["awzeal_engine"] == "awzeal-d"
    assert ap["awzeal_model_id"] == "aitherbits-4b-v3-omni"
    assert ap["expected_dgpu_vram_mb"] == 2600
    env4 = (tmp_path / ".aither" / "awzeal-omni-4b.env").read_text(encoding="utf-8")
    assert "--lora" in env4 and "AitherBits-4B-v3-Omni-GUI-AudioVision-LoRA.gguf" in env4

    r35 = subprocess.run([str(local_copy), "set", "zeal-35b-128e-omni"], env=env, capture_output=True, text=True, check=True)
    assert "zeal-35b-128e-omni" in r35.stdout
    ap2 = json.loads((tmp_path / ".config" / "aither" / "active-posture.json").read_text(encoding="utf-8"))
    assert ap2["posture"] == "zeal-35b-128e-omni"
    assert ap2["awzeal_posture"] == "zeal-35b-128e-omni"
    assert ap2["expected_dgpu_vram_mb"] == 9200
    env35 = (tmp_path / ".aither" / "awzeal-omni-35b-128e.env").read_text(encoding="utf-8")
    assert env35.strip() == 'AWZEAL_OMNI_EXTRA_ARGS=""'


def test_fleet_checkin_includes_omni_units_and_respects_postures() -> None:
    src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awzeal-aitherbits-4b-omni.service"' in src
    assert '"awzeal-35b-128e-omni.service"' in src
    assert "def _resolve_local_llm_unit" in src
    assert 'awzeal_posture == "skydive-4b-omni"' in src
    assert 'awzeal_posture == "zeal-35b-128e-omni"' in src
    assert 'engine_name == "llama-server"' in src
