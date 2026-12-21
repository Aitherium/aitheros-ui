#!/usr/bin/env python3
"""Unified local LLM lane dispatcher & switcher for awnix0 (:10000).

Reads ~/.config/awnix/model-lane.json (and ~/.aither/model-posture.json),
synchronizes current.gguf + current-mmproj.gguf cleanly without alias pollution,
and delegates live switching to `awzeal-model-posture` (never legacy masked units).
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional


def _home() -> pathlib.Path:
    return pathlib.Path(os.environ.get("HOME") or str(pathlib.Path.home())).expanduser()


def _models_dir() -> pathlib.Path:
    raw = os.environ.get("AWZEAL_MODEL_DIR", "").strip()
    return pathlib.Path(raw).expanduser() if raw else (_home() / ".local/share/awnix/models")


def _state_file() -> pathlib.Path:
    return _home() / ".config/awnix/model-lane.json"


def _posture_file() -> pathlib.Path:
    raw = os.environ.get("AITHER_HOME", "").strip()
    base = pathlib.Path(raw).expanduser() if raw else (_home() / ".aither")
    return base / "model-posture.json"


def _posture_bin() -> str:
    env_bin = os.environ.get("AWZEAL_POSTURE_BIN", "").strip()
    if env_bin and pathlib.Path(env_bin).is_file():
        return env_bin
    for cand in (
        _home() / ".local/bin/awzeal-model-posture",
        pathlib.Path(__file__).resolve().parent / "awzeal-model-posture",
    ):
        if cand.is_file():
            return str(cand)
    return shutil.which("awzeal-model-posture") or str(_home() / ".local/bin/awzeal-model-posture")


def _min_gguf_bytes() -> int:
    try:
        return max(1, int(os.environ.get("AWZEAL_LANE_MIN_BYTES", "100000000")))
    except ValueError:
        return 100_000_000


HOME = _home()
MODELS_DIR = _models_dir()
STATE_FILE = _state_file()
OMNI_DIR = HOME / "awzeal-dyn"
WARM_PREFIX = HOME / ".local/state/awnix/awzeal/warm_prefixes.json"
EDITS_DIR = HOME / ".local/state/awnix/awzeal/edits"
WORLD_DIR = HOME / ".local/state/awnix/awzeal/worldmodel"
MMPROJ = MODELS_DIR / "current-mmproj.gguf"

LANES: Dict[str, Dict[str, Any]] = {
    "aitherzeal-35b-v2-128e": {
        "id": "aitherzeal-35b-v2-128e",
        "model_id": "aitherzeal-35b-v2-128e",
        "posture": "zeal-35b-128e-omni",
        "label": "AitherZeal-35B v2 128E (1M Ctx + Vision)",
        "detail": "AitherZeal-35B-v2-128E PTQ1 MoTE · 1M TQ2 KV · SSD-LRU PLE + Vision",
        "engine": "awzeal-qwen4-v2",
        "gguf": "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf",
        "mmproj": "mmproj-Qwen4-35B-A3B-Q8_0.gguf",
        "extra_aliases": "aitherzeal-35b,aitherzeal-35b-v2",
        "ctx": 1048576,
        "kv_quant": "tq2",
        "vision": True,
        "vram_gib": 9.2,
    },
    "aithercore-14b-mixed": {
        "id": "aithercore-14b-mixed",
        "model_id": "aithercore-14b-mixed",
        "posture": "aithercore-14b-mixed",
        "label": "AitherCore-14B Mixed (Hadamard · 128K)",
        "detail": "AitherCore-14B-Hadamard-Mixed · 6.1 GiB · TQ2 KV",
        "engine": "awzeal-core",
        "gguf": "AitherCore-14B-Hadamard-Mixed.gguf",
        "mmproj": None,
        "extra_aliases": "aithercore-14b",
        "ctx": 131072,
        "kv_quant": "tq2",
        "vision": False,
        "vram_gib": 6.9,
    },
    "aithercore-8b-mixed": {
        "id": "aithercore-8b-mixed",
        "model_id": "aithercore-8b-mixed",
        "posture": "aithercore-8b-mixed",
        "label": "AitherCore-8B Mixed (Daily Driver · 128K)",
        "detail": "AitherCore-8B-Hadamard-Mixed · 4.0 GiB · TQ2 KV",
        "engine": "awzeal-core",
        "gguf": "AitherCore-8B-Hadamard-Mixed.gguf",
        "mmproj": None,
        "extra_aliases": "aithercore-8b",
        "ctx": 131072,
        "kv_quant": "tq2",
        "vision": False,
        "vram_gib": 4.5,
    },
    "aitherbits-4b-v3-omni": {
        "id": "aitherbits-4b-v3-omni",
        "model_id": "aitherbits-4b-v3-omni",
        "posture": "skydive-4b-omni",
        "label": "AitherBits-4B v3 Omni (Audio + Vision)",
        "detail": "AitherBits-4B-v3-Hadamard-PTQ2_A32 · ~2.6 GiB VRAM · Native Audio/Vision",
        "engine": "awzeal-d",
        "gguf": "AitherBits-4B-v3-Hadamard-PTQ2_A32.gguf",
        "mmproj": "Ternary-Bonsai-2-4B-mmproj-Q8_0.gguf",
        "extra_aliases": "aitherbits-4b,aither-grounder",
        "ctx": 8192,
        "kv_quant": "tq2",
        "vision": True,
        "vram_gib": 2.6,
    },
    "bonsai2.5-27b": {
        "id": "bonsai2.5-27b",
        "model_id": "bonsai2.5-27b",
        "posture": "full-27b",
        "label": "Bonsai 2.5 27B (PTQ1 + Vision)",
        "detail": "Ternary-Bonsai-2.5-27B PTQ1 · 7.7 GiB VRAM · Vision mmproj",
        "engine": "awzeal-core",
        "gguf": "Ternary-Bonsai-2.5-27B-PTQ1_0.gguf",
        "mmproj": "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf",
        "extra_aliases": "bonsai2-27b,bonsai2.5-27b-5070",
        "ctx": 32768,
        "kv_quant": "tq2",
        "vision": True,
        "vram_gib": 7.7,
    },
}

# Backward-compatible aliases from legacy UI buttons / posture slugs.
LANE_ALIASES: Dict[str, str] = {
    "aitherzeal-35b": "aitherzeal-35b-v2-128e",
    "aitherzeal-35b-5070": "aitherzeal-35b-v2-128e",
    "zeal-35b-128e-omni": "aitherzeal-35b-v2-128e",
    "aithercore-14b-molora": "aithercore-14b-mixed",
    "aithercore-8b": "aithercore-8b-mixed",
    "skydive-4b-omni": "aitherbits-4b-v3-omni",
    "media-orchestrator-4b": "aitherbits-4b-v3-omni",
    "aitherbits-4b-v2": "aitherbits-4b-v3-omni",
    "bonsai2-4b": "aitherbits-4b-v3-omni",
    "bonsai2.5-ptq1": "bonsai2.5-27b",
    "bonsai2.5-pq2": "bonsai2.5-27b",
    "full-27b": "bonsai2.5-27b",
}

DEFAULT_LANE = "aitherzeal-35b-v2-128e"


def normalize_lane_id(lane_id: str) -> str:
    clean = str(lane_id or "").strip().lower()
    if clean in LANES:
        return clean
    return LANE_ALIASES.get(clean, clean)


def read_active_lane() -> str:
    sf = _state_file()
    try:
        if sf.is_file():
            d = json.loads(sf.read_text(encoding="utf-8"))
            lane = normalize_lane_id(str(d.get("lane") or ""))
            if lane in LANES:
                return lane
    except Exception:
        pass
    pf = _posture_file()
    try:
        if pf.is_file():
            d = json.loads(pf.read_text(encoding="utf-8"))
            for key in ("model_id", "posture"):
                cand = normalize_lane_id(str(d.get(key) or ""))
                if cand in LANES:
                    return cand
    except Exception:
        pass
    return DEFAULT_LANE


def sync_symlinks(models_dir: pathlib.Path, gguf_path: pathlib.Path, mmproj_name: Optional[str]) -> Optional[pathlib.Path]:
    """Keep current.gguf and current-mmproj.gguf strictly paired (unlink stale mmproj when absent)."""
    cur = models_dir / "current.gguf"
    try:
        if cur.is_symlink() or cur.exists():
            cur.unlink()
        cur.symlink_to(gguf_path)
    except OSError:
        pass

    cur_mmproj = models_dir / "current-mmproj.gguf"
    mmproj_path: Optional[pathlib.Path] = None
    if mmproj_name:
        cand = models_dir / mmproj_name
        if cand.is_file() and cand.stat().st_size > 0:
            mmproj_path = cand
    try:
        if cur_mmproj.is_symlink() or cur_mmproj.exists():
            cur_mmproj.unlink()
        if mmproj_path is not None:
            cur_mmproj.symlink_to(mmproj_path)
    except OSError:
        pass
    return mmproj_path


def status_dict() -> Dict[str, Any]:
    active = read_active_lane()
    mdir = _models_dir()
    min_bytes = _min_gguf_bytes()
    items: List[Dict[str, Any]] = []
    for lid, meta in LANES.items():
        gguf_path = mdir / meta["gguf"]
        part_path = mdir / (meta["gguf"] + ".part")
        ready = gguf_path.is_file() and gguf_path.stat().st_size >= min_bytes
        downloading = part_path.is_file()
        size_gb = round(gguf_path.stat().st_size / (1024**3), 2) if ready else (
            round(part_path.stat().st_size / (1024**3), 2) if downloading else 0.0
        )
        mmproj_name = meta.get("mmproj")
        mmproj_ready = bool(mmproj_name and (mdir / mmproj_name).is_file())
        items.append({
            **meta,
            "active": lid == active,
            "ready": ready,
            "mmproj_ready": mmproj_ready,
            "downloading": downloading,
            "size_gib": size_gb,
        })
    return {"active": active, "lanes": items}


def switch_lane(lane_id: str, restart: bool = True, dry_run: bool = False) -> Dict[str, Any]:
    resolved_id = normalize_lane_id(lane_id)
    if resolved_id not in LANES:
        return {"ok": False, "error": f"Unknown model lane: {lane_id}"}
    meta = LANES[resolved_id]
    mdir = _models_dir()
    min_bytes = _min_gguf_bytes()
    gguf_name = meta["gguf"]
    label = meta["label"]
    gguf_path = mdir / gguf_name
    if not gguf_path.is_file() or gguf_path.stat().st_size < min_bytes:
        return {
            "ok": False,
            "error": f"{gguf_name} is not installed on disk ({mdir}); run: adk models pull {meta['model_id']}",
        }

    mmproj_name = meta.get("mmproj")
    mmproj_path = (mdir / mmproj_name) if (mmproj_name and (mdir / mmproj_name).is_file()) else None

    if not dry_run:
        sf = _state_file()
        sf.parent.mkdir(parents=True, exist_ok=True)
        sf.write_text(
            json.dumps(
                {
                    "lane": resolved_id,
                    "model_id": meta["model_id"],
                    "posture": meta["posture"],
                    "gguf": str(gguf_path),
                    "mmproj": str(mmproj_path) if mmproj_path else None,
                },
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )
        sync_symlinks(mdir, gguf_path, mmproj_name)

    posture_output = ""
    if restart:
        pbin = _posture_bin()
        if not pathlib.Path(pbin).is_file():
            return {"ok": False, "error": f"awzeal-model-posture not found at {pbin}"}
        argv = ["bash", pbin, "set", meta["posture"]]
        if dry_run:
            argv.append("--dry-run")
        env = dict(os.environ)
        env["AWZEAL_MODEL_DIR"] = str(mdir)
        proc = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=20, check=False)
        posture_output = (proc.stdout or proc.stderr or "").strip()
        if proc.returncode != 0:
            return {
                "ok": False,
                "lane": resolved_id,
                "posture": meta["posture"],
                "error": posture_output or f"awzeal-model-posture exited {proc.returncode}",
            }
        if not dry_run and shutil.which("notify-send"):
            try:
                subprocess.Popen(
                    ["notify-send", "-a", "AitherOS Model", "-t", "3500", f"Switching Local LLM -> {label}", meta["detail"]],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass

    return {
        "ok": True,
        "lane": resolved_id,
        "model_id": meta["model_id"],
        "posture": meta["posture"],
        "label": label,
        "mmproj": str(mmproj_path) if mmproj_path else None,
        "dry_run": dry_run,
        "posture_output": posture_output,
    }


def build_serve_cmd(lane_id: Optional[str] = None) -> List[str]:
    """Construct the exec argv for the selected lane with truthful aliases and paired mmproj only."""
    lid = normalize_lane_id(lane_id or read_active_lane())
    meta = LANES.get(lid, LANES[DEFAULT_LANE])
    mdir = _models_dir()
    gguf_path = mdir / meta["gguf"]
    if not gguf_path.is_file():
        lid = DEFAULT_LANE
        meta = LANES[DEFAULT_LANE]
        gguf_path = mdir / meta["gguf"]

    port = str(os.environ.get("AWNIX_MODEL_PORT") or "10000")
    mmproj_name = meta.get("mmproj")
    mmproj_path = (mdir / mmproj_name) if (mmproj_name and (mdir / mmproj_name).is_file()) else None
    home = _home()
    dyn_dir = home / "awzeal-dyn"

    if meta["engine"] == "awzeal-qwen4-v2":
        cmd = [
            "/usr/bin/python3", "-u", str(dyn_dir / "awzeal_qwen4_v2_serve.py"),
            "--gguf", str(gguf_path),
            "--lib", str(dyn_dir / "out-bonsai/libawzeal_qwen4_v2.so"),
            "--model-id", meta["model_id"],
            "--host", "127.0.0.1",
            "--port", port,
            "--max-ctx", str(meta["ctx"]),
            "--n-slots", "2",
            "--kv-quant", str(meta["kv_quant"]),
            "--ple-mode", "ssd-lru",
            "--ple-cache-mb", "2048",
            "--vram-headroom-gib", "0.65",
        ]
        if meta.get("extra_aliases"):
            cmd.extend(["--extra-aliases", str(meta["extra_aliases"])])
        if mmproj_path is not None:
            cmd.extend(["--mmproj", str(mmproj_path)])
        return cmd

    if meta["engine"] == "awzeal-d":
        cmd = [
            str(home / ".local/bin/awzeal-d"),
            "--gguf", str(gguf_path),
            "--lib", str(dyn_dir / "out-v3/libawzeal_qwen4_v2.so"),
            "--model-id", meta["model_id"],
            "--host", "127.0.0.1",
            "--port", port,
            "--max-ctx", str(meta["ctx"]),
            "--n-slots", "2",
            "--vram-headroom-gib", "0.75",
        ]
        if meta.get("extra_aliases"):
            cmd.extend(["--extra-aliases", str(meta["extra_aliases"])])
        if mmproj_path is not None:
            cmd.extend(["--mmproj", str(mmproj_path)])
        return cmd

    serve_py = pathlib.Path(
        os.environ.get("AWNIX_AWZEAL_SERVE_PY") or "/home/wzns/dev/awzeal-core-swarm/python/awzeal_serve.py"
    )
    if not serve_py.is_file():
        serve_py = dyn_dir / "awzeal_serve.py"
    cpu_lib = next(
        (
            str(p)
            for p in (
                home / ".local/lib/awzeal/libawzeal_bonsai.so",
                pathlib.Path("/home/wzns/dev/awzeal-core-swarm/build/libawzeal_bonsai.so"),
                pathlib.Path("/opt/awzeal/out-bonsai/libawzeal_bonsai.so"),
            )
            if p.is_file()
        ),
        "/opt/awzeal/out-bonsai/libawzeal_bonsai.so",
    )
    cuda_lib = next(
        (
            str(p)
            for p in (
                home / ".local/lib/awzeal/libawzeal_cuda.so",
                pathlib.Path("/opt/awzeal/out-bonsai/libawzeal_cuda.so"),
            )
            if p.is_file()
        ),
        "",
    )
    cmd = [
        "/usr/bin/python3", "-u", str(serve_py),
        "--lib", cpu_lib,
        "--model", str(gguf_path),
        "--alias", meta["model_id"],
        "--extra-aliases", str(meta.get("extra_aliases") or ""),
        "--compat-aliases", "",
        "--host", "127.0.0.1",
        "--port", port,
        "--ctx", str(meta["ctx"]),
        "--kv-quant", str(meta["kv_quant"]),
        "--slots", "1",
        "--edits-dir", str(home / ".local/state/awnix/awzeal/edits"),
        "--world-model-dir", str(home / ".local/state/awnix/awzeal/worldmodel"),
    ]
    if cuda_lib:
        cmd.extend(["--cuda-lib", cuda_lib])
    if mmproj_path is not None:
        cmd.extend(["--mmproj", str(mmproj_path)])
    return cmd


def serve() -> int:
    cmd = build_serve_cmd()
    os.execv(cmd[0], cmd)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] == "serve":
        return serve()
    if args[0] == "status":
        print(json.dumps(status_dict(), indent=2))
        return 0
    if args[0] == "use" and len(args) >= 2:
        res = switch_lane(
            args[1],
            restart="--no-restart" not in args,
            dry_run="--dry-run" in args,
        )
        print(json.dumps(res))
        return 0 if res.get("ok") else 1
    print("Usage: awzeal_local_lane.py [serve|status|use <lane_id> [--no-restart] [--dry-run]]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
