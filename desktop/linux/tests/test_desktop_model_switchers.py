#!/usr/bin/env python3
"""Unit tests for all awnix desktop model switchers, postures, mission-control fusion state,
backends API normalization, hearth.js model card, and aither-tui Mesh Off pruning."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

import pytest
import yaml

LINUX_DIR = Path(__file__).resolve().parent.parent
POSTURE_SCRIPT = LINUX_DIR / "awzeal-model-posture"
LANE_SCRIPT = LINUX_DIR / "awzeal_local_lane.py"
CONSOLE_UI = LINUX_DIR / "awnix-console-ui"
MISSION_CONTROL = LINUX_DIR / "awnix-mission-control-server"
BACKENDS_API = LINUX_DIR / "awnix_backends_api.py"
HEARTH_JS = LINUX_DIR / "hearth-web" / "hearth.js"
TUI_SCRIPT = LINUX_DIR / "aither-tui"
UNIT_35B = LINUX_DIR / "awzeal-35b-128e-omni.service"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _seed_on_disk_models(model_dir: Path) -> None:
    model_dir.mkdir(parents=True, exist_ok=True)
    # Create sparse >=2 MiB files for every model actually installed on awnix0
    present_files = [
        "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf",
        "Ternary-Bonsai-2-4B-PTQ1_0.gguf",
        "Ternary-Bonsai-2-4B-mmproj-Q8_0.gguf",
        "AitherCore-3B-Hadamard-PTQ2_A32.gguf",
        "AitherCore-3B-Hadamard-Mixed.gguf",
        "AitherCore-8B-Hadamard-PTQ2_A32.gguf",
        "AitherCore-8B-Hadamard-Mixed.gguf",
        "AitherCore-14B-Hadamard-PTQ2_A32.gguf",
        "AitherCore-14B-Hadamard-Mixed.gguf",
        "AitherCore-14B-EmpiricalVerifier-LoRA.gguf",
        "Ternary-Bonsai-2.5-27B-PTQ1_0.gguf",
        "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf",
        "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf",
        "AitherZeal-35B-v2-PTQ1_0-MoTE.gguf",
        "mmproj-Qwen4-35B-A3B-Q8_0.gguf",
    ]
    for name in present_files:
        p = model_dir / name
        with p.open("wb") as fh:
            fh.truncate(2 * 1024 * 1024)


def _posture_env(tmp_path: Path, model_dir: Path) -> Dict[str, str]:
    env = dict(os.environ)
    env.update({
        "HOME": str(tmp_path),
        "AITHER_HOME": str(tmp_path / ".aither"),
        "AWZEAL_MODEL_DIR": str(model_dir),
        "AWPOOL_STATE_FILE": str(tmp_path / ".config" / "aither" / "active-posture.json"),
        "AWZEAL_SKIP_SYSTEMCTL": "1",
        "AWZEAL_SKIP_WAYBAR_SIGNAL": "1",
        "AWZEAL_FAKE_GPU_JSON": json.dumps({
            "vendor": "nvidia",
            "name": "RTX 5070 Laptop GPU",
            "vram_total_mb": 12231,
            "vram_free_mb": 11800,
        }),
        "AWZEAL_FAKE_RAM_GB": "32",
    })
    return env


def _parse_env(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        if "=" in ln and not ln.strip().startswith("#"):
            k, v = ln.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


# ── 1. awzeal-model-posture: all 13 postures + fail-fast + mmproj sync ───────


@pytest.mark.parametrize(
    "posture,expected_gguf,expected_mmproj,expected_alias,expected_unit",
    [
        ("aithercore-3b", "AitherCore-3B-Hadamard-PTQ2_A32.gguf", "", "aithercore-3b-ptq2", "awzeal-orchestrator.service"),
        ("aithercore-3b-mixed", "AitherCore-3B-Hadamard-Mixed.gguf", "", "aithercore-3b-mixed", "awzeal-orchestrator.service"),
        ("aithercore-8b", "AitherCore-8B-Hadamard-PTQ2_A32.gguf", "", "aithercore-8b-ptq2", "awzeal-orchestrator.service"),
        ("aithercore-8b-mixed", "AitherCore-8B-Hadamard-Mixed.gguf", "", "aithercore-8b-mixed", "awzeal-orchestrator.service"),
        ("aithercore-14b-molora", "AitherCore-14B-Hadamard-PTQ2_A32.gguf", "", "aithercore-14b-ptq2", "awzeal-orchestrator.service"),
        ("aithercore-14b-mixed", "AitherCore-14B-Hadamard-Mixed.gguf", "", "aithercore-14b-mixed", "awzeal-orchestrator.service"),
        ("full-27b", "Ternary-Bonsai-2.5-27B-PTQ1_0.gguf", "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf", "bonsai2.5-27b", "awzeal-orchestrator.service"),
        ("unified-192g-app", "Ternary-Bonsai-2.5-27B-PTQ1_0.gguf", "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf", "bonsai2.5-27b", "awzeal-orchestrator.service"),
        ("media-orchestrator-4b", "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf", "Ternary-Bonsai-2-4B-mmproj-Q8_0.gguf", "aitherbits-4b-v3-omni", "awzeal-orchestrator.service"),
        ("skydive-4b-omni", "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf", "Ternary-Bonsai-2-4B-mmproj-Q8_0.gguf", "aitherbits-4b-v3-omni", "awzeal-aitherbits-4b-omni.service"),
        ("zeal-35b-128e-omni", "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf", "mmproj-Qwen4-35B-A3B-Q8_0.gguf", "aitherzeal-35b-v2-128e", "awzeal-35b-128e-omni.service"),
        ("awzeal-35b-5070", "AitherZeal-35B-v2-PTQ1_0-MoTE.gguf", "mmproj-Qwen4-35B-A3B-Q8_0.gguf", "aitherzeal-35b-5070", "awzeal-v2-5070.service"),
    ],
)
def test_awzeal_model_posture_installed_postures_write_truthful_env_and_never_use_masked_unit(
    tmp_path: Path,
    posture: str,
    expected_gguf: str,
    expected_mmproj: str,
    expected_alias: str,
    expected_unit: str,
) -> None:
    model_dir = tmp_path / "models"
    _seed_on_disk_models(model_dir)
    # Seed a mismatched 27B mmproj symlink to prove every non-27B posture replaces or clears it!
    (model_dir / "current-mmproj.gguf").symlink_to(model_dir / "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf")
    env = _posture_env(tmp_path, model_dir)

    # 1. Dry-run must NEVER unmask/restart awnix-model.service and must target expected_unit
    dr = subprocess.run(
        ["bash", str(POSTURE_SCRIPT), "set", posture, "--dry-run"],
        env=env, capture_output=True, text=True, check=False,
    )
    assert dr.returncode == 0, dr.stderr
    assert "unmask awnix-model.service" not in dr.stdout
    assert "restart awnix-model.service" not in dr.stdout
    assert f"restart {expected_unit}" in dr.stdout

    # 2. Apply posture (with systemctl skipped) and verify env, json, and symlinks
    ap = subprocess.run(
        ["bash", str(POSTURE_SCRIPT), "set", posture],
        env=env, capture_output=True, text=True, check=False,
    )
    assert ap.returncode == 0, ap.stderr
    env_kv = _parse_env(tmp_path / ".aither" / "awzeal-posture.env")
    assert env_kv["AWZEAL_POSTURE"] == posture
    assert env_kv["AWZEAL_MODEL"] == str(model_dir / expected_gguf)
    assert env_kv["AWZEAL_MODEL_ID"] == expected_alias
    assert env_kv["AWZEAL_ALIAS"] == expected_alias
    assert env_kv["AWZEAL_KV_QUANT"] == "tq2"
    assert int(env_kv["AWZEAL_CTX"]) > 0
    assert env_kv["AWZEAL_TARGET_UNIT"] == expected_unit

    if expected_unit == "awzeal-orchestrator.service":
        assert env_kv["AWZEAL_ORCH_MODEL"] == str(model_dir / expected_gguf)
        assert env_kv["AWZEAL_ORCH_ALIAS"] == expected_alias
        assert env_kv["AWZEAL_ORCH_KV_QUANT"] == "tq2"
    else:
        # Fallback orchestrator for dedicated GPU units must be truthful 4B CPU (never stale 14B!)
        assert "AitherCore-14B" not in env_kv["AWZEAL_ORCH_MODEL"]
        assert "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf" in env_kv["AWZEAL_ORCH_MODEL"]
        assert env_kv["AWZEAL_ORCH_USE_GPU"] == "0"

    cur_gguf = model_dir / "current.gguf"
    assert cur_gguf.resolve() == (model_dir / expected_gguf).resolve()
    cur_mm = model_dir / "current-mmproj.gguf"
    if expected_mmproj:
        assert env_kv["AWZEAL_MMPROJ"] == str(model_dir / expected_mmproj)
        assert cur_mm.is_symlink() and cur_mm.resolve() == (model_dir / expected_mmproj).resolve()
    else:
        assert env_kv["AWZEAL_MMPROJ"] == ""
        assert not cur_mm.exists() and not cur_mm.is_symlink()

    pdoc = json.loads((tmp_path / ".aither" / "model-posture.json").read_text(encoding="utf-8"))
    assert pdoc["posture"] == posture
    assert pdoc["gguf_file"] == expected_gguf
    assert pdoc["mmproj_file"] == expected_mmproj
    assert pdoc["kv_quant"] == "tq2"
    assert pdoc["target_unit"] == expected_unit


def test_awzeal_model_posture_mesh_only_and_missing_gguf_fail_fast(tmp_path: Path) -> None:
    model_dir = tmp_path / "models"
    _seed_on_disk_models(model_dir)
    env = _posture_env(tmp_path, model_dir)

    # mesh-only clears mmproj and disables all model units
    rm = subprocess.run(["bash", str(POSTURE_SCRIPT), "set", "mesh-only"], env=env, capture_output=True, text=True, check=False)
    assert rm.returncode == 0, rm.stderr
    assert not (model_dir / "current-mmproj.gguf").exists()

    # Missing GGUF postures MUST fail fast with exit != 0 + actionable pull command without touching state
    for missing_posture, pull_hint in (
        ("zeal-35b-engineer", "adk models pull aitherzeal-35b-engineer"),
        ("aitherapex-552b", "adk models pull aitherapex-552b"),
    ):
        res = subprocess.run(
            ["bash", str(POSTURE_SCRIPT), "set", missing_posture],
            env=env, capture_output=True, text=True, check=False,
        )
        assert res.returncode != 0
        assert "not installed on disk" in res.stderr
        assert pull_hint in res.stderr
        # State must remain mesh-only (untouched)
        pdoc = json.loads((tmp_path / ".aither" / "model-posture.json").read_text(encoding="utf-8"))
        assert pdoc["posture"] == "mesh-only"

    # status --json and list --json report available: false on missing postures
    st = subprocess.run(["bash", str(POSTURE_SCRIPT), "status", "--json"], env=env, capture_output=True, text=True, check=True)
    st_doc = json.loads(st.stdout)
    assert st_doc["ok"] is True
    by_p = {p["posture"]: p for p in st_doc["postures"]}
    assert by_p["zeal-35b-engineer"]["available"] is False
    assert "adk models pull" in by_p["zeal-35b-engineer"]["install_hint"]
    assert by_p["aitherapex-552b"]["available"] is False
    assert by_p["zeal-35b-128e-omni"]["available"] is True
    assert by_p["media-orchestrator-4b"]["available"] is True
    assert by_p["mesh-only"]["available"] is True


# ── 2. awzeal_local_lane.py & awnix-console-ui ───────────────────────────────


def test_awzeal_local_lane_syncs_mmproj_avoids_alias_pollution_and_uses_posture_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = tmp_path / "models"
    _seed_on_disk_models(model_dir)
    # Seed stale 27B mmproj symlink
    (model_dir / "current-mmproj.gguf").symlink_to(model_dir / "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf")

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AITHER_HOME", str(tmp_path / ".aither"))
    monkeypatch.setenv("AWZEAL_MODEL_DIR", str(model_dir))
    monkeypatch.setenv("AWZEAL_POSTURE_BIN", str(POSTURE_SCRIPT))
    monkeypatch.setenv("AWZEAL_LANE_MIN_BYTES", "1024")
    monkeypatch.setenv("AWZEAL_SKIP_SYSTEMCTL", "1")
    monkeypatch.setenv("AWZEAL_SKIP_WAYBAR_SIGNAL", "1")
    monkeypatch.setenv("AWPOOL_STATE_FILE", str(tmp_path / ".config" / "aither" / "active-posture.json"))

    lane_mod = _load_mod("awzeal_local_lane_test", LANE_SCRIPT)
    assert set(lane_mod.LANES.keys()) == {
        "aithercore-14b-omni",
        "aithercore-8b-omni",
        "aithercore-3b-omni",
        "aitherzeal-35b-v2-128e",
        "aithercore-14b-mixed",
        "aithercore-8b-mixed",
        "aitherbits-4b-v3-omni",
        "bonsai2.5-27b",
    }
    assert "awnix-model.service" not in LANE_SCRIPT.read_text(encoding="utf-8")

    # Switch to 14B mixed (no mmproj) -> must clear stale 27B mmproj symlink!
    r14 = lane_mod.switch_lane("aithercore-14b-mixed", restart=True)
    assert r14["ok"] is True, r14
    assert r14["posture"] == "aithercore-14b-mixed"
    assert (model_dir / "current.gguf").resolve() == (model_dir / "AitherCore-14B-Hadamard-Mixed.gguf").resolve()
    assert not (model_dir / "current-mmproj.gguf").exists()
    cmd14 = lane_mod.build_serve_cmd("aithercore-14b-mixed")
    assert "bonsai2.5-27b" not in " ".join(cmd14)
    assert "aitherzeal-35b" not in " ".join(cmd14)

    # Switch to 4B omni -> must pair 4B mmproj, never 27B mmproj, and zero alias pollution!
    r4 = lane_mod.switch_lane("aitherbits-4b-v3-omni", restart=True)
    assert r4["ok"] is True, r4
    assert (model_dir / "current-mmproj.gguf").resolve() == (model_dir / "Ternary-Bonsai-2-4B-mmproj-Q8_0.gguf").resolve()
    cmd4 = lane_mod.build_serve_cmd("aitherbits-4b-v3-omni")
    assert "bonsai2.5-27b" not in " ".join(cmd4)
    assert "aitherzeal-35b" not in " ".join(cmd4)
    assert str(model_dir / "Ternary-Bonsai-2-4B-mmproj-Q8_0.gguf") in cmd4

    # Switch to 35B v2 128E -> pairs Qwen4-35B mmproj
    r35 = lane_mod.switch_lane("aitherzeal-35b-v2-128e", restart=True)
    assert r35["ok"] is True, r35
    assert (model_dir / "current-mmproj.gguf").resolve() == (model_dir / "mmproj-Qwen4-35B-A3B-Q8_0.gguf").resolve()


def test_awnix_console_ui_uses_local_bin_lane_script() -> None:
    src = CONSOLE_UI.read_text(encoding="utf-8")
    assert "awzeal-omni/awzeal_local_lane.py" not in src
    assert ".local/bin/awzeal_local_lane.py" in src


# ── 3. awnix-mission-control-server /api/fusion/state & stale fallback ───────


def test_mission_control_fusion_state_timeouts_and_graceful_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    mc = _load_mod("awnix_mc_fusion_test", MISSION_CONTROL)
    seen_timeouts: list[tuple[str, float]] = []

    def _fake_local(url: str, timeout: float = 2.0) -> Dict[str, Any]:
        seen_timeouts.append((url, timeout))
        if url.endswith(":10000/v1/models"):
            return {"ok": False, "error": "timed out"}
        if url.endswith(":10000/health"):
            return {"ok": True, "status": 200, "data": {"ok": True, "model": "aitherzeal-35b-v2-128e"}}
        if url.endswith(":8150/v1/models"):
            return {"ok": True, "status": 200, "data": {"object": "list", "data": [{"id": "aither-fusion-sovereign"}]}}
        if url.endswith(":8150/health"):
            return {"ok": True, "status": 200, "data": {"ok": True, "service": "aither-fusion-standby"}}
        if url.endswith(":8150/api/router/policy"):
            return {"ok": False, "error": "HTTP Error 404: Not Found"}
        if url.endswith(":8150/v1/fusion/presets"):
            return {"ok": True, "status": 200, "data": {"presets": [{"id": "sovereign"}]}}
        return {"ok": False, "error": "unexpected"}

    def _fake_cloud(api_path: str, timeout: float = 8.0) -> Dict[str, Any]:
        seen_timeouts.append((api_path, timeout))
        if api_path == "/api/router/policy":
            return {"ok": False, "error": "HTTP Error 404: Not Found"}
        if "mcp.aitherium.com/v1/models" in api_path:
            return {"ok": True, "status": 200, "data": {"data": [{"id": "aitherzeal-35b"}]}}
        return {"ok": False, "error": "unexpected"}

    monkeypatch.setattr(mc, "_mc_local_json", _fake_local)
    monkeypatch.setattr(mc, "_mc_cloud_json", _fake_cloud)

    state = mc._native_fusion_state()
    assert state["ok"] is True
    assert state["local_llm"]["ok"] is True
    assert state["local_llm"]["data"]["data"][0]["id"] == "aitherzeal-35b-v2-128e"
    assert state["local_router"]["ok"] is True
    assert state["local_policy"]["ok"] is True
    assert state["local_policy"]["source"] == "local_fusion_presets"
    assert state["cloud_policy"]["ok"] is True
    assert state["cloud_policy"]["source"] == "mcp_gateway_models"
    # All timeouts must be >= 3.0s (no 0.8s starvation!)
    for url, t in seen_timeouts:
        assert t >= 3.0, f"timeout too low ({t}s) for {url}"

    mc_src = MISSION_CONTROL.read_text(encoding="utf-8")
    assert 'or "aitherzeal-35b-dgx"' not in mc_src


# ── 4. awnix_backends_api.py, hearth.js, aither-tui ──────────────────────────


def test_backends_api_defaults_and_posture_slug_normalization(tmp_path: Path) -> None:
    bm = _load_mod("awnix_backends_norm_test", BACKENDS_API)
    inv = bm.list_backends(probe=False, home=tmp_path)
    by_id = {b["id"]: b for b in inv["backends"]}
    assert by_id["awzeal-local"]["model"] == "aitherzeal-35b-v2-128e"
    assert "bonsai2-4b" not in by_id["awzeal-local"]["models"]
    assert "zeal-35b-128e-omni" not in by_id["awzeal-local"]["models"]
    assert "aithercore-14b-molora" not in by_id["awzeal-local"]["models"]
    assert "zeal-35b-128e-omni" not in by_id["aither-router"]["models"]
    assert "bonsai2-4b" not in by_id["aither-router"]["models"]

    sw1 = bm.switch_backend("awzeal-local", model="zeal-35b-128e-omni", home=tmp_path)
    assert sw1["ok"] is True and sw1["active_model"] == "aitherzeal-35b-v2-128e"

    sw2 = bm.switch_backend("awzeal-local", model="aithercore-14b-molora", home=tmp_path)
    assert sw2["ok"] is True and sw2["active_model"] == "aithercore-14b-mixed"


def test_hearth_js_aithergale_95b() -> None:
    js = HEARTH_JS.read_text(encoding="utf-8")
    assert 'id: "aithergale"' in js
    assert 'params: "422B"' not in js
    assert 'params: "95B"' in js


def test_aither_tui_prunes_unreachable_spark_8131(tmp_path: Path) -> None:
    tui = _load_mod("aither_tui_mesh_prune_test", TUI_SCRIPT)
    tui_dir = tmp_path / ".aither" / "tui"
    tui_dir.mkdir(parents=True)
    cfg = tui_dir / "config.yaml"
    cfg.write_text(
        yaml.safe_dump({
            "model": {"provider": "google-ai-ultra", "default": "gemini-4-hydrogen"},
            "custom_providers": [
                {"name": "Local awzeal-d (:10000)", "base_url": "http://127.0.0.1:10000/v1", "models": {"aitherzeal-35b-v2-128e": {}}},
                {"name": "DGX Spark AitherApex-552B (100.64.0.1:8131)", "base_url": "http://100.64.0.1:8131/v1", "models": ["aitherapex-552b"]},
            ],
        }, sort_keys=False),
        encoding="utf-8",
    )
    endpoint = {
        "label": "Local awzeal-d (:10000)",
        "base_url": "http://127.0.0.1:10000/v1",
        "root_url": "http://127.0.0.1:10000",
        "model": "aitherzeal-35b-v2-128e",
        "models": ["aitherzeal-35b-v2-128e"],
        "ssl_verify": True,
        "live": True,
    }
    tui.ensure_config(
        home=tmp_path,
        tenant={"skin": "aither", "plugins": ["aitheros", "wesyn"]},
        endpoint=endpoint,
        mesh_probe_fn=lambda _h, _p: False,
    )
    doc = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    urls = [p.get("base_url") for p in doc["custom_providers"]]
    assert "http://100.64.0.1:8131/v1" not in urls
    assert doc["model"]["default"] == "gemini-4-hydrogen"


# ── 5. GPU_MODEL_UNITS lease-yield coverage & omni unit Conflicts= ───────────


def test_gpu_model_units_and_omni_conflicts_include_local_gpu_and_loyal_6gb() -> None:
    posture_src = POSTURE_SCRIPT.read_text(encoding="utf-8")
    gpu_line = next(ln for ln in posture_src.splitlines() if ln.startswith("GPU_MODEL_UNITS="))
    for unit in (
        "awzeal-v2-5070.service",
        "awzeal-35b-128e-omni.service",
        "awzeal-local-gpu.service",
        "awzeal-aitherbits-4b-omni.service",
        "awzeal-loyal-6gb-5070.service",
    ):
        assert unit in gpu_line, f"{unit} missing from GPU_MODEL_UNITS: {gpu_line}"

    omni_unit = (LINUX_DIR / "awzeal-aitherbits-4b-omni.service").read_text(encoding="utf-8")
    conflicts_line = next(ln for ln in omni_unit.splitlines() if ln.startswith("Conflicts="))
    for unit in (
        "awzeal-35b-128e-omni.service",
        "awzeal-aitherbits-4b.service",
        "awzeal-local-gpu.service",
        "awzeal-loyal-6gb-5070.service",
    ):
        assert unit in conflicts_line, f"{unit} missing from omni Conflicts=: {conflicts_line}"


# ── 6. build_gpu_dispatch_cmd(): unsupported-arch fail-fast, AWZEAL_MAX_SLOTS, AWZEAL_NO_MMPROJ ─


def _write_minimal_gguf(path: Path, arch: str) -> Path:
    """Write a minimal GGUF v3 header containing general.architecture=<arch>."""
    key = b"general.architecture"
    val = arch.encode("utf-8")
    payload = (
        b"GGUF"
        + struct.pack("<IQQ", 3, 0, 1)
        + struct.pack("<Q", len(key))
        + key
        + struct.pack("<IQ", 8, len(val))
        + val
    )
    path.write_bytes(payload)
    return path


def _flag_value(cmd: list[str], flag: str) -> str:
    idx = cmd.index(flag)
    return cmd[idx + 1]


def test_build_gpu_dispatch_cmd_fails_fast_on_unsupported_arch_and_dispatches_supported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AITHER_HOME", str(tmp_path / ".aither"))
    monkeypatch.setenv("AWZEAL_MODEL_DIR", str(model_dir))
    monkeypatch.setenv("AWZEAL_GPU_VRAM_MIB", "12231")
    monkeypatch.delenv("AWZEAL_MAX_SLOTS", raising=False)
    monkeypatch.delenv("AWZEAL_GPU_SLOTS", raising=False)
    monkeypatch.delenv("AWZEAL_NO_MMPROJ", raising=False)
    monkeypatch.delenv("AWZEAL_GPU_MMPROJ", raising=False)

    lane_mod = _load_mod("awzeal_local_lane_arch_test", LANE_SCRIPT)

    # 1. nemochonk (AitherGale-95B) fails fast with actionable ValueError
    gale = _write_minimal_gguf(model_dir / "AitherGale-95B-MixedV3.gguf", "nemochonk")
    with pytest.raises(ValueError) as exc_info:
        lane_mod.build_gpu_dispatch_cmd(gale, alias="aithergale-95b-mixedv3")
    msg = str(exc_info.value)
    assert "nemochonk" in msg
    for supported in ("qwen4exp", "mistral3", "qwen35", "qwen3"):
        assert supported in msg
    assert "aitherzeal-35b-128e" in msg
    assert "aitherzeal-35b-orchestrator" in msg

    # 2. Other unsupported GGUF architectures (e.g. llama) also fail fast instead of hitting awzeal_serve.py
    llama = _write_minimal_gguf(model_dir / "Some-Llama-8B.gguf", "llama")
    with pytest.raises(ValueError) as exc_llama:
        lane_mod.build_gpu_dispatch_cmd(llama, alias="some-llama-8b")
    assert "llama" in str(exc_llama.value)
    assert "qwen4exp" in str(exc_llama.value)
    assert "aitherzeal-35b-128e" in str(exc_llama.value)

    # 3. serve_gpu() / main(["serve-gpu"]) prints error to stderr and returns exit code 2 (RestartPreventExitStatus=2)
    monkeypatch.setenv("AWZEAL_GPU_MODEL", str(gale))
    monkeypatch.setenv("AWZEAL_GPU_ALIAS", "aithergale-95b-mixedv3")
    rc = lane_mod.main(["serve-gpu"])
    captured = capsys.readouterr()
    assert rc == 2
    assert "nemochonk" in captured.err
    assert "aitherzeal-35b-128e" in captured.err
    assert not (tmp_path / ".config" / "awnix" / "model-lane.json").exists()

    # 4. All 4 supported architectures dispatch to the right server
    q4 = _write_minimal_gguf(model_dir / "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf", "qwen4exp")
    cmd_q4 = lane_mod.build_gpu_dispatch_cmd(q4, alias="aitherzeal-35b-128e")
    assert cmd_q4[2].endswith("awzeal_qwen4_v2_serve.py")

    for arch, fname in (
        ("mistral3", "AitherCore-8B-Hadamard-Mixed.gguf"),
        ("qwen35", "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf"),
        ("qwen3", "Bonsai-4B-Qwen3.gguf"),
    ):
        gguf = _write_minimal_gguf(model_dir / fname, arch)
        cmd = lane_mod.build_gpu_dispatch_cmd(gguf, alias=gguf.stem.lower())
        assert cmd[2].endswith("awzeal_serve.py"), f"{arch} should dispatch to awzeal_serve.py"


def test_build_gpu_dispatch_cmd_honors_awzeal_max_slots_and_no_mmproj(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    q4_128e = _write_minimal_gguf(model_dir / "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf", "qwen4exp")
    q4_256e = _write_minimal_gguf(model_dir / "AitherZeal-35B-v2-256E-PTQ1_0-MoTE.gguf", "qwen4exp")
    q4_mmproj = model_dir / "mmproj-Qwen4-35B-A3B-Q8_0.gguf"
    q4_mmproj.write_bytes(b"GGUF-mmproj")
    q35_4b = _write_minimal_gguf(model_dir / "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf", "qwen35")
    q35_mmproj = model_dir / "Ternary-Bonsai-2-4B-mmproj-Q8_0.gguf"
    q35_mmproj.write_bytes(b"GGUF-4b-mmproj")

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AITHER_HOME", str(tmp_path / ".aither"))
    monkeypatch.setenv("AWZEAL_MODEL_DIR", str(model_dir))
    monkeypatch.setenv("AWZEAL_GPU_VRAM_MIB", "12231")
    monkeypatch.delenv("AWZEAL_MAX_SLOTS", raising=False)
    monkeypatch.delenv("AWZEAL_GPU_SLOTS", raising=False)
    monkeypatch.delenv("AWZEAL_NO_MMPROJ", raising=False)
    monkeypatch.delenv("AWZEAL_GPU_MMPROJ", raising=False)
    monkeypatch.delenv("AWZEAL_VRAM_HEADROOM_GIB", raising=False)

    lane_mod = _load_mod("awzeal_local_lane_slots_test", LANE_SCRIPT)

    # 1. Default when AWZEAL_MAX_SLOTS is unset: 128E -> 2 slots + mmproj attached
    cmd_default = lane_mod.build_gpu_dispatch_cmd(q4_128e, alias="aitherzeal-35b-128e")
    assert _flag_value(cmd_default, "--n-slots") == "2"
    assert "--mmproj" in cmd_default
    assert _flag_value(cmd_default, "--mmproj") == str(q4_mmproj)

    # 2. AWZEAL_MAX_SLOTS=1 (from awzeal-local-gpu.service) -> --n-slots 1
    monkeypatch.setenv("AWZEAL_MAX_SLOTS", "1")
    cmd_slot1 = lane_mod.build_gpu_dispatch_cmd(q4_128e, alias="aitherzeal-35b-128e")
    assert _flag_value(cmd_slot1, "--n-slots") == "1"

    # 3. Larger valid positive integer AWZEAL_MAX_SLOTS=4 -> --n-slots 4
    monkeypatch.setenv("AWZEAL_MAX_SLOTS", "4")
    cmd_slot4 = lane_mod.build_gpu_dispatch_cmd(q4_128e, alias="aitherzeal-35b-128e")
    assert _flag_value(cmd_slot4, "--n-slots") == "4"

    # 4. Invalid AWZEAL_MAX_SLOTS values (0, negative, non-numeric) safely fall back to default 2
    for bad in ("0", "-1", "abc", ""):
        monkeypatch.setenv("AWZEAL_MAX_SLOTS", bad)
        cmd_bad = lane_mod.build_gpu_dispatch_cmd(q4_128e, alias="aitherzeal-35b-128e")
        assert _flag_value(cmd_bad, "--n-slots") == "2", f"bad AWZEAL_MAX_SLOTS={bad!r} should fall back to 2"

    # 5. AWZEAL_GPU_SLOTS overrides AWZEAL_MAX_SLOTS when valid; invalid falls through to AWZEAL_MAX_SLOTS
    monkeypatch.setenv("AWZEAL_MAX_SLOTS", "1")
    monkeypatch.setenv("AWZEAL_GPU_SLOTS", "3")
    assert _flag_value(lane_mod.build_gpu_dispatch_cmd(q4_128e), "--n-slots") == "3"
    monkeypatch.setenv("AWZEAL_GPU_SLOTS", "0")
    assert _flag_value(lane_mod.build_gpu_dispatch_cmd(q4_128e), "--n-slots") == "1"
    monkeypatch.delenv("AWZEAL_GPU_SLOTS", raising=False)

    # 6. 256E tight-VRAM auto-tune on 12 GiB GPU defaults to 1 slot + 0.45 GiB headroom when unset
    monkeypatch.delenv("AWZEAL_MAX_SLOTS", raising=False)
    cmd_256e = lane_mod.build_gpu_dispatch_cmd(q4_256e, alias="aitherzeal-35b-orchestrator")
    assert _flag_value(cmd_256e, "--n-slots") == "1"
    assert _flag_value(cmd_256e, "--vram-headroom-gib") == "0.45"
    assert "--mmproj" in cmd_256e

    # 7. AWZEAL_NO_MMPROJ=1 skips --mmproj cleanly on both qwen4exp (256E max KV) and qwen35 (4B omni)
    monkeypatch.setenv("AWZEAL_NO_MMPROJ", "1")
    cmd_256e_nomm = lane_mod.build_gpu_dispatch_cmd(q4_256e, alias="aitherzeal-35b-orchestrator")
    assert "--mmproj" not in cmd_256e_nomm
    cmd_4b_nomm = lane_mod.build_gpu_dispatch_cmd(q35_4b, alias="aitherbits-4b-v3-omni")
    assert "--mmproj" not in cmd_4b_nomm

    # 8. AWZEAL_NO_MMPROJ=0 re-enables auto mmproj; AWZEAL_GPU_MMPROJ=none also disables it
    monkeypatch.setenv("AWZEAL_NO_MMPROJ", "0")
    assert "--mmproj" in lane_mod.build_gpu_dispatch_cmd(q4_256e, alias="aitherzeal-35b-orchestrator")
    assert _flag_value(lane_mod.build_gpu_dispatch_cmd(q35_4b), "--mmproj") == str(q35_mmproj)
    monkeypatch.setenv("AWZEAL_GPU_MMPROJ", "none")
    assert "--mmproj" not in lane_mod.build_gpu_dispatch_cmd(q4_256e, alias="aitherzeal-35b-orchestrator")


def test_local_lane_aithercore_omni_and_read_active_lane_mtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    model_dir = tmp_path / "models"
    model_dir.mkdir(parents=True, exist_ok=True)
    g14 = model_dir / "AitherCore-14B-Anima-Spine-v3-Hadamard-Mixed.gguf"
    g14.write_bytes(b"\x00" * 4096)
    mm14 = model_dir / "AitherCore-14B-Pixtral-mmproj-Q8_0.gguf"
    mm14.write_bytes(b"GGUF-mmproj")

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AITHER_HOME", str(tmp_path / ".aither"))
    monkeypatch.setenv("AWZEAL_MODEL_DIR", str(model_dir))
    monkeypatch.setenv("AWZEAL_LANE_MIN_BYTES", "1024")

    lane_mod = _load_mod("awzeal_local_lane_omni_test", LANE_SCRIPT)
    assert lane_mod._auto_mmproj_for_gguf(g14, "mistral3") == mm14

    # Seed older model-lane.json (35B) then newer model-posture.json (14B omni)
    lane_file = tmp_path / ".config" / "awnix" / "model-lane.json"
    lane_file.parent.mkdir(parents=True, exist_ok=True)
    lane_file.write_text(json.dumps({"lane": "aitherzeal-35b-v2-128e"}), encoding="utf-8")
    os.utime(lane_file, (time.time() - 60, time.time() - 60))

    posture_file = tmp_path / ".aither" / "model-posture.json"
    posture_file.parent.mkdir(parents=True, exist_ok=True)
    posture_file.write_text(json.dumps({"posture": "aithercore-14b-omni", "model_id": "aithercore-14b-omni"}), encoding="utf-8")

    assert lane_mod.read_active_lane() == "aithercore-14b-omni"
    st = lane_mod.status_dict()
    assert st["active"] == "aithercore-14b-omni"
    by_id = {x["id"]: x for x in st["lanes"]}
    assert by_id["aithercore-14b-omni"]["ready"] is True
    assert by_id["aithercore-14b-omni"]["mmproj_ready"] is True
    assert by_id["aithercore-14b-omni"]["vram_gib"] == 10.2


def test_backends_api_blocks_anthropic_permanently(tmp_path: Path) -> None:
    bm = _load_mod("awnix_backends_block_test", BACKENDS_API)
    inv = bm.list_backends(probe=False, home=tmp_path)
    ids = {b["id"] for b in inv["backends"]}
    assert "anthropic" not in ids
    assert "anthropic" in (inv.get("blocked_providers") or [])

    cfg_res = bm.configure_backend(
        "anthropic",
        base_url="https://api.anthropic.com/v1",
        model="claude-3-7-sonnet",
        home=tmp_path,
    )
    assert cfg_res["ok"] is False
    assert cfg_res["http_status"] == 403
    assert cfg_res["error"] == "provider_blocked"

    sw_res = bm.switch_backend("openrouter", model="anthropic/claude-3.5-sonnet", home=tmp_path)
    assert sw_res["ok"] is False
    assert sw_res["http_status"] == 403
    assert sw_res["error"] == "provider_blocked"



