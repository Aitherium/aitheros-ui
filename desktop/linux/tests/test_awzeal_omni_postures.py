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
        assert "--mmproj" in txt
        assert "--port 10000" in txt
        assert "awzeal-v2-5070.service" in txt  # Conflicts=

    assert "AWZEAL_KV_FP16=1" in unit_4b
    assert "aitherbits-4b-v3-omni" in unit_4b
    assert "aither-grounder" in unit_4b
    assert "--audio-proj" in unit_4b
    assert "--whisper-gguf" in unit_4b

    # Base 35B 128E unit must reference real on-disk v2 128E files (no missing v3 filenames)
    assert "AitherZeal-35B-128E-v3-Hadamard-Zipf.gguf" not in unit_35b
    assert "AitherZeal-35B-v3-PLE-PTQ2_A32.gguf" not in unit_35b
    assert "AitherZeal-35B-128E-v3-WhisperSmall-AudioProj.audioproj.gguf" not in unit_35b
    assert "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf" in unit_35b
    assert "mmproj-Qwen4-35B-A3B-Q8_0.gguf" in unit_35b
    assert "aitherzeal-35b-v2-128e" in unit_35b
    assert "--kv-quant tq2" in unit_35b
    assert "--ple-mode ssd-lru" in unit_35b
    assert "--max-ctx 1048576" in unit_35b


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


def test_posture_switch_syncs_awsh_configs_and_evicts_stale_cache(tmp_path: Path) -> None:
    import yaml

    script = LINUX_DIR / "awzeal-model-posture"
    local_copy = tmp_path / "awzeal-model-posture"
    local_copy.write_bytes(script.read_bytes().replace(b"\r\n", b"\n"))
    local_copy.chmod(0o755)

    aither_home = tmp_path / ".aither"
    tui_dir = aither_home / "tui"
    tui_dir.mkdir(parents=True)
    (aither_home / "config.json").write_text(json.dumps({"model": "aitherzeal-35b-5070"}), encoding="utf-8")
    (aither_home / "awsh-llm-resolved.env").write_text(
        "AITHER_LLM_URL=http://127.0.0.1:10000/v1\n"
        "AITHER_LLM_MODEL=aitherzeal-35b-5070\n"
        "AWNIX_DISPLAY_MODEL=aitherzeal-35b-5070\n"
        "AWVISION_MODEL=aitherzeal-35b-5070\n",
        encoding="utf-8",
    )
    (tui_dir / "config.yaml").write_text(
        yaml.safe_dump({
            "model": {"provider": "custom:local-awzeal-10000", "base_url": "http://127.0.0.1:10000/v1", "default": "aitherzeal-35b-5070"},
            "custom_providers": [{
                "name": "Local awzeal-d (:10000)",
                "base_url": "http://127.0.0.1:10000/v1",
                "model": "aitherzeal-35b-5070",
                "models": {"aitherzeal-35b-5070": {}, "aitherzeal-35b": {}},
            }],
        }, sort_keys=False),
        encoding="utf-8",
    )
    (tui_dir / "provider_models_cache.json").write_text(
        json.dumps({
            "custom:http://127.0.0.1:10000/v1#abc": {"models": ["aitherzeal-35b-5070"]},
            "google-ai-ultra": {"models": ["gemini-4-hydrogen"]},
        }),
        encoding="utf-8",
    )

    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True, exist_ok=True)
    (models_dir / "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf").write_bytes(b"gguf")

    env = dict(os.environ)
    env.update({
        "HOME": str(tmp_path),
        "AITHER_HOME": str(aither_home),
        "AWZEAL_MODEL_DIR": str(models_dir),
        "AWPOOL_STATE_FILE": str(tmp_path / ".config" / "aither" / "active-posture.json"),
        "AWZEAL_SKIP_SYSTEMCTL": "1",
        "AWZEAL_SKIP_WAYBAR_SIGNAL": "1",
    })
    subprocess.run([str(local_copy), "set", "skydive-4b-omni"], env=env, capture_output=True, text=True, check=True)

    assert json.loads((aither_home / "config.json").read_text(encoding="utf-8"))["model"] == "aitherbits-4b-v3-omni"
    renv = (aither_home / "awsh-llm-resolved.env").read_text(encoding="utf-8")
    assert "AITHER_LLM_MODEL=aitherbits-4b-v3-omni" in renv
    assert "AWNIX_DISPLAY_MODEL=aitherbits-4b-v3-omni" in renv
    assert "AWVISION_MODEL=aitherbits-4b-v3-omni" in renv
    tcfg = yaml.safe_load((tui_dir / "config.yaml").read_text(encoding="utf-8"))
    assert tcfg["model"]["default"] == "aitherbits-4b-v3-omni"
    assert tcfg["custom_providers"][0]["model"] == "aitherbits-4b-v3-omni"
    assert list(tcfg["custom_providers"][0]["models"].keys()) == ["aitherbits-4b-v3-omni"]
    pcache = json.loads((tui_dir / "provider_models_cache.json").read_text(encoding="utf-8"))
    assert not any("127.0.0.1:10000" in k for k in pcache)
    assert "google-ai-ultra" in pcache


def test_aither_tui_and_resolve_llm_env_never_hardcode_unavailable_aitherzeal(tmp_path: Path) -> None:
    import importlib.machinery
    import importlib.util
    import sys
    import yaml

    resolve_src = (LINUX_DIR / "awnix-resolve-llm-env").read_text(encoding="utf-8")
    assert 'LLM_MODEL="aitherzeal-35b"' not in resolve_src
    assert 'LLM_MODEL="aitherzeal-35b-dgx"' not in resolve_src
    assert "aitherzeal-35b-5070" not in resolve_src

    loader = importlib.machinery.SourceFileLoader("aither_tui_reconcile_test", str(LINUX_DIR / "aither-tui"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)

    tui_dir = tmp_path / ".aither" / "tui"
    tui_dir.mkdir(parents=True)
    cfg_path = tui_dir / "config.yaml"
    cfg_path.write_text(
        yaml.safe_dump({
            "model": {
                "provider": "custom:local-awzeal-10000",
                "base_url": "http://127.0.0.1:10000/v1",
                "default": "aitherzeal-35b-5070",
            },
            "custom_providers": [{
                "name": "Local awzeal-d (:10000)",
                "base_url": "http://127.0.0.1:10000/v1",
                "model": "aitherzeal-35b-5070",
                "models": {"aitherzeal-35b-5070": {}, "aitherzeal-35b": {}},
            }],
        }, sort_keys=False),
        encoding="utf-8",
    )
    tenant = {"skin": "aither", "plugins": ["aitheros", "wesyn"]}
    endpoint = {
        "label": "Local awzeal-d (:10000)",
        "base_url": "http://127.0.0.1:10000/v1",
        "root_url": "http://127.0.0.1:10000",
        "model": "aitherbits-4b-v3-omni",
        "models": ["aitherbits-4b-v3-omni"],
        "ssl_verify": True,
        "live": True,
    }
    mod.ensure_config(home=tmp_path, tenant=tenant, endpoint=endpoint)
    reconciled = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert reconciled["model"]["default"] == "aitherbits-4b-v3-omni"
    assert reconciled["custom_providers"][0]["model"] == "aitherbits-4b-v3-omni"
    assert list(reconciled["custom_providers"][0]["models"].keys()) == ["aitherbits-4b-v3-omni"]


def test_gpu_posture_switch_rewrites_remote_llm_urls_and_releases_media_lease(tmp_path: Path) -> None:
    script = LINUX_DIR / "awzeal-model-posture"
    local_copy = tmp_path / "awzeal-model-posture"
    local_copy.write_bytes(script.read_bytes().replace(b"\r\n", b"\n"))
    local_copy.chmod(0o755)

    aither_home = tmp_path / ".aither"
    aither_home.mkdir(parents=True)
    (aither_home / "awsh-llm-resolved.env").write_text(
        "AITHER_LLM_URL=http://100.64.0.2:8126/v1\n"
        "AITHER_LLM_BASE_URL=http://100.64.0.2:8126/v1\n"
        "AITHER_LOCAL_LLM_URL=http://100.64.0.2:8126\n"
        "AITHER_LLM_MODEL=aitherzeal-35b\n"
        "AITHER_MODEL=aitherzeal-35b-engineer-mixed\n"
        "AWNIX_DISPLAY_MODEL=aitherzeal-35b\n"
        "AWVISION_URL=http://100.64.0.1:8124\n"
        "AWVISION_MODEL=aitherzeal-35b-engineer-mixed\n",
        encoding="utf-8",
    )
    (aither_home / "media-hub-gpu-lease.json").write_text(
        json.dumps({"state": "active", "owner": "media-hub", "inference_route": "dgx"}),
        encoding="utf-8",
    )

    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True)
    (models_dir / "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf").write_bytes(b"gguf")

    env = dict(os.environ)
    env.update({
        "HOME": str(tmp_path),
        "AITHER_HOME": str(aither_home),
        "AWZEAL_MODEL_DIR": str(models_dir),
        "AWPOOL_STATE_FILE": str(tmp_path / ".config" / "aither" / "active-posture.json"),
        "AWZEAL_SKIP_SYSTEMCTL": "1",
        "AWZEAL_SKIP_WAYBAR_SIGNAL": "1",
    })
    subprocess.run([str(local_copy), "set", "skydive-4b-omni"], env=env, capture_output=True, text=True, check=True)

    renv = (aither_home / "awsh-llm-resolved.env").read_text(encoding="utf-8")
    assert "AITHER_LLM_URL=http://127.0.0.1:10000/v1" in renv
    assert "AITHER_LLM_BASE_URL=http://127.0.0.1:10000/v1" in renv
    assert "AITHER_LOCAL_LLM_URL=http://127.0.0.1:10000" in renv
    assert "AITHER_LLM_MODEL=aitherbits-4b-v3-omni" in renv
    assert "AITHER_MODEL=aitherbits-4b-v3-omni" in renv
    assert "AWVISION_URL=http://127.0.0.1:10000" in renv
    assert "AWVISION_MODEL=aitherbits-4b-v3-omni" in renv

    lease = json.loads((aither_home / "media-hub-gpu-lease.json").read_text(encoding="utf-8"))
    assert lease["state"] == "released"
    assert "skydive-4b-omni" in lease["released_by"]


def test_media_hub_gpu_lease_preserves_and_restores_omni_posture(tmp_path: Path) -> None:
    posture_copy = tmp_path / "awzeal-model-posture"
    posture_copy.write_bytes((LINUX_DIR / "awzeal-model-posture").read_bytes().replace(b"\r\n", b"\n"))
    posture_copy.chmod(0o755)

    lease_copy = tmp_path / "media-hub-gpu-lease"
    lease_copy.write_bytes((LINUX_DIR / "media-hub-gpu-lease").read_bytes().replace(b"\r\n", b"\n"))
    lease_copy.chmod(0o755)

    aither_home = tmp_path / ".aither"
    models_dir = tmp_path / "models"
    models_dir.mkdir(parents=True)
    (models_dir / "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf").write_bytes(b"gguf")

    env = dict(os.environ)
    env.update({
        "HOME": str(tmp_path),
        "AITHER_HOME": str(aither_home),
        "AWZEAL_MODEL_DIR": str(models_dir),
        "AWPOOL_STATE_FILE": str(tmp_path / ".config" / "aither" / "active-posture.json"),
        "AWZEAL_POSTURE_BIN": str(posture_copy),
        "AWZEAL_SKIP_SYSTEMCTL": "1",
        "AWZEAL_SKIP_WAYBAR_SIGNAL": "1",
    })
    subprocess.run([str(posture_copy), "set", "skydive-4b-omni"], env=env, capture_output=True, text=True, check=True)
    subprocess.run([str(lease_copy), "acquire"], env=env, capture_output=True, text=True, check=True)

    ldoc = json.loads((aither_home / "media-hub-gpu-lease.json").read_text(encoding="utf-8"))
    assert ldoc["state"] == "active"
    assert ldoc["previous_posture"] == "skydive-4b-omni"

    pdoc_leased = json.loads((aither_home / "model-posture.json").read_text(encoding="utf-8"))
    assert pdoc_leased["posture"] == "media-orchestrator-4b"

    res_rel = subprocess.run([str(lease_copy), "release", "--restore-local"], env=env, capture_output=True, text=True, check=True)
    assert "restored skydive-4b-omni" in res_rel.stdout
    pdoc_restored = json.loads((aither_home / "model-posture.json").read_text(encoding="utf-8"))
    assert pdoc_restored["posture"] == "skydive-4b-omni"


def test_resolve_llm_env_prefers_local_gpu_then_spark_over_5090(tmp_path: Path) -> None:
    import http.server
    import threading

    def make_handler(health_doc: dict, models_doc: dict):
        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(health_doc if self.path == "/health" else models_doc).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        return H

    srv_cpu = http.server.HTTPServer(("127.0.0.1", 0), make_handler(
        {"status": "ok", "model": "aitherbits-4b-v3-omni", "engine": "awzeal-bonsai-c", "aitherkvcache": {"backend": "cpu"}},
        {"data": [{"id": "aitherbits-4b-v3-omni"}]},
    ))
    srv_gpu = http.server.HTTPServer(("127.0.0.1", 0), make_handler(
        {"status": "ok", "model": "aitherbits-4b-v3-omni", "engine": "awzeal-d", "vision": True, "aitherkvcache": {"backend": "cuda"}},
        {"data": [{"id": "aitherbits-4b-v3-omni"}]},
    ))
    srv_spark = http.server.HTTPServer(("127.0.0.1", 0), make_handler(
        {"status": "ok", "model": "aitherzeal-35b-engineer-mixed"},
        {"data": [{"id": "aitherzeal-35b-engineer-mixed"}]},
    ))
    srv_5090 = http.server.HTTPServer(("127.0.0.1", 0), make_handler(
        {"status": "ok", "model": "aitherzeal-35b"},
        {"data": [{"id": "aitherzeal-35b"}]},
    ))
    servers = [srv_cpu, srv_gpu, srv_spark, srv_5090]
    threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in servers]
    for t in threads:
        t.start()

    try:
        resolve_copy = tmp_path / "awnix-resolve-llm-env"
        resolve_copy.write_bytes((LINUX_DIR / "awnix-resolve-llm-env").read_bytes().replace(b"\r\n", b"\n"))
        resolve_copy.chmod(0o755)

        out1 = tmp_path / "out_gpu.env"
        env1 = dict(os.environ)
        env1.update({
            "AWNIX_LLM_ENV_OUT": str(out1),
            "AWNIX_LOCAL_LLM_PROBE_URL": f"http://127.0.0.1:{srv_gpu.server_port}",
            "AWNIX_SPARK_PROBE_URL": f"http://127.0.0.1:{srv_spark.server_port}",
            "AWNIX_5090_PROBE_URL": f"http://127.0.0.1:{srv_5090.server_port}",
            "AWNIX_SKIP_SYSTEMCTL": "1",
        })
        subprocess.run([str(resolve_copy)], env=env1, check=True)
        txt1 = out1.read_text(encoding="utf-8")
        assert f"AITHER_LLM_URL=http://127.0.0.1:{srv_gpu.server_port}/v1" in txt1
        assert "AITHER_LLM_MODEL=aitherbits-4b-v3-omni" in txt1
        assert "AITHER_MODEL=aitherbits-4b-v3-omni" in txt1
        assert f"AWVISION_URL=http://127.0.0.1:{srv_gpu.server_port}" in txt1

        out2 = tmp_path / "out_cpu_fallback.env"
        env2 = dict(os.environ)
        env2.update({
            "AWNIX_LLM_ENV_OUT": str(out2),
            "AWNIX_LOCAL_LLM_PROBE_URL": f"http://127.0.0.1:{srv_cpu.server_port}",
            "AWNIX_SPARK_PROBE_URL": f"http://127.0.0.1:{srv_spark.server_port}",
            "AWNIX_5090_PROBE_URL": f"http://127.0.0.1:{srv_5090.server_port}",
            "AWNIX_SKIP_SYSTEMCTL": "1",
        })
        subprocess.run([str(resolve_copy)], env=env2, check=True)
        txt2 = out2.read_text(encoding="utf-8")
        assert f"AITHER_LLM_URL=http://127.0.0.1:{srv_spark.server_port}/v1" in txt2
        assert "AITHER_LLM_MODEL=aitherzeal-35b-engineer-mixed" in txt2
        assert "AITHER_MODEL=aitherzeal-35b-engineer-mixed" in txt2
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()


def test_fleet_checkin_heals_stale_96_model_sync_and_cpu_voice_cloner_lease(tmp_path: Path) -> None:
    import importlib.machinery
    import importlib.util
    import sys

    loader = importlib.machinery.SourceFileLoader("awnix_fleet_checkin_heal_test", str(LINUX_DIR / "awnix-fleet-checkin"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)

    dropin_dir = tmp_path / ".config" / "systemd" / "user" / "awsh-agent.service.d"
    dropin_dir.mkdir(parents=True)
    (dropin_dir / "95-mesh-llm-and-awm.conf").write_text("[Service]\nExecStartPre=-%h/.local/bin/awnix-resolve-llm-env\n", encoding="utf-8")
    f96 = dropin_dir / "96-model-sync.conf"
    f96.write_text("[Service]\nEnvironment=AITHER_LLM_MODEL=aitherzeal-35b-engineer-mixed\nEnvironment=AITHER_MODEL=aitherzeal-35b-engineer-mixed\n", encoding="utf-8")

    qdir = tmp_path / ".config" / "containers" / "systemd"
    qdir.mkdir(parents=True)
    vc = qdir / "aitheros-addon-voice-cloner.container"
    vc.write_text(
        "[Unit]\n"
        "Description=Voice cloner\n"
        "After=media-hub-gpu-lease.service\n"
        "Wants=media-hub-gpu-lease.service\n"
        "[Container]\n"
        "Environment=AITHER_GPU_ARBITER=false\n"
        "Environment=AITHER_VOICE_CLONE_DEVICE=cpu\n",
        encoding="utf-8",
    )

    res = mod._heal_stale_llm_dropins_and_cpu_voice_lease(tmp_path)
    assert res["removed_96_model_sync"] is True
    assert res["healed_voice_cloner_quadlet"] is True
    assert not f96.exists()
    vc_after = vc.read_text(encoding="utf-8")
    assert "media-hub-gpu-lease.service" not in vc_after
    assert "Environment=AITHER_VOICE_CLONE_DEVICE=cpu" in vc_after

    # Second run is a clean idempotent no-op
    res2 = mod._heal_stale_llm_dropins_and_cpu_voice_lease(tmp_path)
    assert res2 == {"removed_96_model_sync": False, "healed_voice_cloner_quadlet": False}


def test_aithercore_omni_units_postures_and_fleet_checkin(tmp_path: Path) -> None:
    for size, expected_model, expected_vram in (
        ("3b", "aithercore-3b-omni", 3400),
        ("8b", "aithercore-8b-omni", 5200),
        ("14b", "aithercore-14b-omni", 10200),
    ):
        unit = (LINUX_DIR / f"awzeal-aithercore-{size}-omni.service").read_text(encoding="utf-8")
        assert "/home/wzns" not in unit
        assert "AWZEAL_KV_FP16=1" in unit
        assert "AWZEAL_MMPROJ_Q8_RESIDENT=1" in unit
        assert f"AitherCore-{size.upper()}-Pixtral-mmproj-Q8_0.gguf" in unit
        assert "--audio-proj" in unit
        assert "--whisper-gguf" in unit
        assert "libawzeal_cuda.so" in unit
        assert f"--model-id {expected_model}" in unit

    fc_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    for size in ("3b", "8b", "14b"):
        assert f'"awzeal-aithercore-{size}-omni.service"' in fc_src
        assert f'awzeal_posture == "aithercore-{size}-omni"' in fc_src

    script = LINUX_DIR / "awzeal-model-posture"
    local_copy = tmp_path / "awzeal-model-posture"
    local_copy.write_bytes(script.read_bytes().replace(b"\r\n", b"\n"))
    local_copy.chmod(0o755)
    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True)
    (model_dir / "AitherCore-3B-Hadamard-Mixed.gguf").write_bytes(b"gguf")
    (model_dir / "AitherCore-3B-Omni-AudioVisionGUI-LoRA.gguf").write_bytes(b"lora")
    (model_dir / "AitherCore-8B-Hadamard-Mixed.gguf").write_bytes(b"gguf")
    (model_dir / "AitherCore-14B-Anima-Spine-v3-Hadamard-Mixed.gguf").write_bytes(b"gguf")

    env = dict(os.environ)
    env.update({
        "HOME": str(tmp_path),
        "XDG_CONFIG_HOME": str(tmp_path / ".config"),
        "AITHER_HOME": str(tmp_path / ".aither"),
        "AWZEAL_MODEL_DIR": str(model_dir),
        "AWPOOL_STATE_FILE": str(tmp_path / ".config" / "aither" / "active-posture.json"),
        "AWZEAL_SKIP_SYSTEMCTL": "1",
        "AWZEAL_SKIP_WAYBAR_SIGNAL": "1",
    })
    for size, expected_model, expected_vram in (
        ("3b", "aithercore-3b-omni", 3400),
        ("8b", "aithercore-8b-omni", 5200),
        ("14b", "aithercore-14b-omni", 10200),
    ):
        r = subprocess.run([str(local_copy), "set", f"aithercore-{size}-omni"], env=env, capture_output=True, text=True, check=True)
        assert f"aithercore-{size}-omni" in r.stdout
        ap = json.loads((tmp_path / ".config" / "aither" / "active-posture.json").read_text(encoding="utf-8"))
        assert ap["awzeal_posture"] == f"aithercore-{size}-omni"
        assert ap["awzeal_model_id"] == expected_model
        assert ap["expected_dgpu_vram_mb"] == expected_vram

    env3 = (tmp_path / ".aither" / "awzeal-omni-aithercore-3b.env").read_text(encoding="utf-8")
    assert "--lora" in env3 and "AitherCore-3B-Omni-AudioVisionGUI-LoRA.gguf" in env3
    env14 = (tmp_path / ".aither" / "awzeal-omni-aithercore-14b.env").read_text(encoding="utf-8")
    assert "AitherCore-14B-Anima-Spine-v3-Hadamard-Mixed.gguf" in env14
    rlist = subprocess.run([str(local_copy), "list"], env=env, capture_output=True, text=True, check=True)
    assert "aithercore-3b-omni" in rlist.stdout and "aithercore-14b-omni" in rlist.stdout

    # Verify single-config convergence wrote model-lane.json for aithercore-14b-omni
    lane_doc = json.loads((tmp_path / ".config" / "awnix" / "model-lane.json").read_text(encoding="utf-8"))
    assert lane_doc["lane"] == "aithercore-14b-omni"
    assert lane_doc["posture"] == "aithercore-14b-omni"


def test_posture_auto_respects_hearth_os_tier_headroom_and_converges_backends(tmp_path: Path) -> None:
    script = LINUX_DIR / "awzeal-model-posture"
    local_copy = tmp_path / "awzeal-model-posture"
    local_copy.write_bytes(script.read_bytes().replace(b"\r\n", b"\n"))
    local_copy.chmod(0o755)

    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True)
    for fname in (
        "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf",
        "AitherCore-14B-Anima-Spine-v3-Hadamard-Mixed.gguf",
        "AitherCore-8B-Hadamard-Mixed.gguf",
        "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf",
    ):
        with (model_dir / fname).open("wb") as fh:
            fh.truncate(2 * 1024 * 1024)

    aither_home = tmp_path / ".aither"
    aither_home.mkdir(parents=True)
    (aither_home / "backends.json").write_text(
        json.dumps({"active_backend_id": "awzeal-local", "active_model": "aitherzeal-35b-v2-128e"}),
        encoding="utf-8",
    )
    (aither_home / "config.json").write_text(
        json.dumps({"model": "aitherzeal-35b-v2-128e", "inference_model": "aitherzeal-35b-v2-128e"}),
        encoding="utf-8",
    )

    base_env = dict(os.environ)
    base_env.update({
        "HOME": str(tmp_path),
        "AITHER_HOME": str(aither_home),
        "AWZEAL_MODEL_DIR": str(model_dir),
        "AWPOOL_STATE_FILE": str(tmp_path / ".config" / "aither" / "active-posture.json"),
        "AWZEAL_SKIP_SYSTEMCTL": "1",
        "AWZEAL_SKIP_WAYBAR_SIGNAL": "1",
        "AWZEAL_FAKE_GPU_JSON": json.dumps({
            "vendor": "nvidia",
            "name": "RTX 5070 Laptop GPU",
            "vram_total_mb": 12231,
            "vram_free_mb": 11500,
        }),
        "AWZEAL_FAKE_RAM_GB": "32",
    })

    # HomeOS (hearth) on 12 GiB dGPU recommends VRAM-safe 8B omni instead of 35B/14B
    env_hearth = dict(base_env, AWZEAL_OS_TIER="hearth")
    r_hearth = subprocess.run([str(local_copy), "auto", "--json"], env=env_hearth, capture_output=True, text=True, check=True)
    d_hearth = json.loads(r_hearth.stdout)
    assert d_hearth["os_tier"] == "hearth"
    assert d_hearth["recommended"] == "aithercore-8b-omni"

    # AitherOS picks flagship 35B 128E when on disk
    env_aither = dict(base_env, AWZEAL_OS_TIER="aitheros")
    r_aither = subprocess.run([str(local_copy), "auto", "--json"], env=env_aither, capture_output=True, text=True, check=True)
    d_aither = json.loads(r_aither.stdout)
    assert d_aither["os_tier"] == "aitheros"
    assert d_aither["recommended"] == "zeal-35b-128e-omni"

    # Switching to aithercore-14b-omni converges backends.json + config.json inference_model + model-lane.json
    subprocess.run([str(local_copy), "set", "aithercore-14b-omni"], env=base_env, capture_output=True, text=True, check=True)
    assert json.loads((aither_home / "backends.json").read_text(encoding="utf-8"))["active_model"] == "aithercore-14b-omni"
    cfg = json.loads((aither_home / "config.json").read_text(encoding="utf-8"))
    assert cfg["model"] == "aithercore-14b-omni"
    assert cfg["inference_model"] == "aithercore-14b-omni"
    assert json.loads((tmp_path / ".config" / "awnix" / "model-lane.json").read_text(encoding="utf-8"))["lane"] == "aithercore-14b-omni"

