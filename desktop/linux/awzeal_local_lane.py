#!/usr/bin/env python3
"""Unified local LLM lane dispatcher & switcher (:10000).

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
    "aithercore-14b-omni": {
        "id": "aithercore-14b-omni",
        "model_id": "aithercore-14b-omni",
        "posture": "aithercore-14b-omni",
        "label": "AitherCore-14B Anima Omni (Vision + Audio)",
        "detail": "AitherCore-14B-Anima-Spine-v3 · ~10.2 GiB VRAM · Pixtral Vision + Whisper Audio",
        "engine": "awzeal-d",
        "gguf": "AitherCore-14B-Anima-Spine-v3-Hadamard-Mixed.gguf",
        "gguf_fallbacks": ["AitherCore-14B-Hadamard-Mixed.gguf"],
        "mmproj": "AitherCore-14B-Pixtral-mmproj-Q8_0.gguf",
        "extra_aliases": "aithercore-14b,aithercore-14b-anima",
        "ctx": 8192,
        "kv_quant": "fp16",
        "vision": True,
        "audio": True,
        "vram_gib": 10.2,
    },
    "aithercore-8b-omni": {
        "id": "aithercore-8b-omni",
        "model_id": "aithercore-8b-omni",
        "posture": "aithercore-8b-omni",
        "label": "AitherCore-8B Omni (Vision + Audio)",
        "detail": "AitherCore-8B-Hadamard-Mixed · ~5.2 GiB VRAM · Pixtral Vision + Whisper Audio",
        "engine": "awzeal-d",
        "gguf": "AitherCore-8B-Hadamard-Mixed.gguf",
        "mmproj": "AitherCore-8B-Pixtral-mmproj-Q8_0.gguf",
        "extra_aliases": "aithercore-8b",
        "ctx": 8192,
        "kv_quant": "fp16",
        "vision": True,
        "audio": True,
        "vram_gib": 5.2,
    },
    "aithercore-3b-omni": {
        "id": "aithercore-3b-omni",
        "model_id": "aithercore-3b-omni",
        "posture": "aithercore-3b-omni",
        "label": "AitherCore-3B Omni (Fast Vision + Audio)",
        "detail": "AitherCore-3B-Hadamard-Mixed · ~3.4 GiB VRAM · <0.7s Pixtral Vision + Whisper Audio",
        "engine": "awzeal-d",
        "gguf": "AitherCore-3B-Hadamard-Mixed.gguf",
        "mmproj": "AitherCore-3B-Pixtral-mmproj-Q8_0.gguf",
        "extra_aliases": "aithercore-3b,aither-grounder",
        "ctx": 8192,
        "kv_quant": "fp16",
        "vision": True,
        "audio": True,
        "vram_gib": 3.4,
    },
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
        "audio": True,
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
    "aithercore-14b-anima": "aithercore-14b-omni",
    "aithercore-14b-anima-omni": "aithercore-14b-omni",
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


def _resolve_lane_gguf(mdir: pathlib.Path, meta: Dict[str, Any], min_bytes: int = 1) -> pathlib.Path:
    """Resolve primary GGUF or an accepted fallback GGUF for a lane."""
    primary = mdir / str(meta["gguf"])
    if primary.is_file() and primary.stat().st_size >= min_bytes:
        return primary
    for alt in meta.get("gguf_fallbacks") or ():
        cand = mdir / str(alt)
        if cand.is_file() and cand.stat().st_size >= min_bytes:
            return cand
    return primary


def read_active_lane() -> str:
    """Resolve active local lane from the freshest valid state file (model-lane.json vs model-posture.json)."""
    candidates: List[tuple[float, str]] = []
    sf = _state_file()
    try:
        if sf.is_file():
            d = json.loads(sf.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                for key in ("lane", "model_id", "posture"):
                    lane = normalize_lane_id(str(d.get(key) or ""))
                    if lane in LANES:
                        candidates.append((sf.stat().st_mtime, lane))
                        break
    except Exception:
        pass
    pf = _posture_file()
    try:
        if pf.is_file():
            d = json.loads(pf.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                for key in ("model_id", "posture"):
                    cand = normalize_lane_id(str(d.get(key) or ""))
                    if cand in LANES:
                        candidates.append((pf.stat().st_mtime, cand))
                        break
    except Exception:
        pass
    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]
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
        gguf_path = _resolve_lane_gguf(mdir, meta, min_bytes=min_bytes)
        part_path = mdir / (gguf_path.name + ".part")
        ready = gguf_path.is_file() and gguf_path.stat().st_size >= min_bytes
        downloading = part_path.is_file()
        size_gb = round(gguf_path.stat().st_size / (1024**3), 2) if ready else (
            round(part_path.stat().st_size / (1024**3), 2) if downloading else 0.0
        )
        mmproj_name = meta.get("mmproj")
        mmproj_ready = bool(mmproj_name and (mdir / mmproj_name).is_file())
        items.append({
            **meta,
            "gguf_resolved": gguf_path.name,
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
    label = meta["label"]
    gguf_path = _resolve_lane_gguf(mdir, meta, min_bytes=min_bytes)
    gguf_name = gguf_path.name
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
    gguf_path = _resolve_lane_gguf(mdir, meta)
    if not gguf_path.is_file():
        lid = DEFAULT_LANE
        meta = LANES[DEFAULT_LANE]
        gguf_path = _resolve_lane_gguf(mdir, meta)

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
        os.environ.get("AWNIX_AWZEAL_SERVE_PY") or str(home / "dev/awzeal-core-swarm/python/awzeal_serve.py")
    )
    if not serve_py.is_file():
        serve_py = dyn_dir / "awzeal_serve.py"
    cpu_lib = next(
        (
            str(p)
            for p in (
                home / ".local/lib/awzeal/libawzeal_bonsai.so",
                home / "dev/awzeal-core-swarm/build/libawzeal_bonsai.so",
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


def detect_gguf_arch(gguf_path: pathlib.Path) -> str:
    """Read ``general.architecture`` from a GGUF header (fast 64 KiB peek, fails soft to '')."""
    import struct

    try:
        with gguf_path.open("rb") as fh:
            head = fh.read(65536)
        key = b"general.architecture"
        idx = head.find(key)
        if idx == -1:
            return ""
        off = idx + len(key)
        vtype = struct.unpack_from("<I", head, off)[0]
        if vtype == 8:  # GGUF_TYPE_STRING
            slen = struct.unpack_from("<Q", head, off + 4)[0]
            if 0 < slen < 128:
                return head[off + 12 : off + 12 + slen].decode("utf-8", "replace").strip().lower()
    except Exception:
        return ""
    return ""


SUPPORTED_GPU_ARCHS = ("qwen4exp", "mistral3", "qwen35", "qwen3")


def _parse_positive_int(raw: Optional[str]) -> Optional[int]:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        val = int(text)
    except ValueError:
        return None
    return val if val >= 1 else None


def _probe_gpu_vram_mib() -> int:
    """Return total GPU VRAM in MiB via nvidia-smi (0 if unavailable)."""
    env_vram = os.environ.get("AWZEAL_GPU_VRAM_MIB", "").strip()
    if env_vram.isdigit():
        return int(env_vram)
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if r.returncode == 0 and r.stdout.strip():
            return int(float(r.stdout.strip().splitlines()[0].strip()))
    except Exception:
        pass
    return 0


def _auto_mmproj_for_gguf(gguf_path: pathlib.Path, arch: str) -> Optional[pathlib.Path]:
    """Return a matching mmproj GGUF alongside ``gguf_path`` when applicable."""
    if os.environ.get("AWZEAL_NO_MMPROJ", "").strip().lower() in {"1", "true", "yes", "on"}:
        return None
    env_mm = os.environ.get("AWZEAL_GPU_MMPROJ", "").strip()
    if env_mm:
        if env_mm.lower() in {"none", "off", "0", "false", "disabled"}:
            return None
        p = pathlib.Path(env_mm).expanduser()
        return p if p.is_file() else None
    name_l = gguf_path.name.lower()
    mdir = gguf_path.parent
    cands: List[str] = []
    if arch == "qwen4exp" or "aitherzeal" in name_l or "qwen4" in name_l:
        cands = ["mmproj-Qwen4-35B-A3B-Q8_0.gguf"]
    elif "aithercore-14b" in name_l:
        cands = ["AitherCore-14B-Pixtral-mmproj-Q8_0.gguf"]
    elif "aithercore-8b" in name_l:
        cands = ["AitherCore-8B-Pixtral-mmproj-Q8_0.gguf"]
    elif "aithercore-3b" in name_l:
        cands = ["AitherCore-3B-Pixtral-mmproj-Q8_0.gguf"]
    elif "aitherbits-4b" in name_l or "bonsai-2-4b" in name_l:
        cands = ["Ternary-Bonsai-2-4B-mmproj-Q8_0.gguf"]
    elif "bonsai-2.5-27b" in name_l:
        cands = ["Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf"]
    for c in cands:
        p = mdir / c
        if p.is_file():
            return p
    return None


def build_gpu_dispatch_cmd(
    gguf_path: Optional[pathlib.Path] = None,
    *,
    alias: Optional[str] = None,
    ctx: Optional[str] = None,
    kv_quant: Optional[str] = None,
    port: Optional[str] = None,
) -> List[str]:
    """Build the universal GPU server command for ANY on-disk GGUF by inspecting its GGUF header."""
    home = _home()
    dyn_dir = home / "awzeal-dyn"
    models_dir = _models_dir()

    raw_model = str(gguf_path) if gguf_path is not None else (os.environ.get("AWZEAL_GPU_MODEL") or "").strip()
    if not raw_model:
        raw_model = str(models_dir / "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf")
    model_path = pathlib.Path(raw_model).expanduser()
    if not model_path.is_file():
        raise FileNotFoundError(f"AWZEAL_GPU_MODEL not found: {model_path}")

    eff_alias = (alias or os.environ.get("AWZEAL_GPU_ALIAS") or model_path.stem).strip()
    eff_ctx = str(ctx or os.environ.get("AWZEAL_GPU_CTX") or "auto").strip()
    eff_kv = (kv_quant or os.environ.get("AWZEAL_GPU_KV_QUANT") or "tq2").strip()
    eff_port = str(port or os.environ.get("AWNIX_MODEL_PORT") or "10000").strip()
    arch = detect_gguf_arch(model_path)
    if not arch and "aithergale" in model_path.name.lower():
        arch = "nemochonk"
    if arch and arch not in SUPPORTED_GPU_ARCHS:
        supported_list = ", ".join(SUPPORTED_GPU_ARCHS)
        detail = (
            " (AitherGale-95B requires 32-40+ GiB VRAM/RAM and nemochonk SSM runtime support)"
            if arch == "nemochonk"
            else ""
        )
        raise ValueError(
            f"Unsupported GGUF architecture '{arch}' for {model_path.name}{detail}. "
            f"Supported local GPU architectures: {supported_list}. "
            "Try aitherzeal-35b-128e (1M) or aitherzeal-35b-orchestrator (256K)."
        )
    mmproj_path = _auto_mmproj_for_gguf(model_path, arch)

    if arch == "qwen4exp":
        serve_q4 = next(
            (
                p
                for p in (
                    dyn_dir / "awzeal_qwen4_v2_serve.py",
                    home / "dev/awzeal-core-swarm/python/awzeal_qwen4_v2_serve.py",
                    pathlib.Path("/opt/awzeal/awzeal_qwen4_v2_serve.py"),
                )
                if p.is_file()
            ),
            dyn_dir / "awzeal_qwen4_v2_serve.py",
        )
        lib_q4 = next(
            (
                p
                for p in (
                    dyn_dir / "out-bonsai/libawzeal_qwen4_v2.so",
                    home / "dev/awzeal-core-swarm/build/libawzeal_qwen4_v2.so",
                    pathlib.Path("/opt/awzeal/out-bonsai/libawzeal_qwen4_v2.so"),
                )
                if p.is_file()
            ),
            dyn_dir / "out-bonsai/libawzeal_qwen4_v2.so",
        )
        max_ctx = "1048576" if eff_ctx.lower() in {"", "auto"} else eff_ctx
        # On 12 GiB GPUs (e.g. RTX 5070 laptop), 256E weights (8.81 GiB) are ~3.3 GiB larger
        # than 128E (5.49 GiB). Use 1 active slot + 0.45 GiB headroom so 256E maximizes TQ2
        # VRAM KV (~384K with Q8 mmproj, ~602K text-only), while 128E keeps 2 slots + full 1M.
        vram_mib = _probe_gpu_vram_mib()
        try:
            file_gib = model_path.stat().st_size / (1024**3)
        except OSError:
            file_gib = 0.0
        is_256e_tight_vram = (
            0 < vram_mib <= 13500
            and ("128e" not in model_path.name.lower())
            and (file_gib >= 21.0 or "256e" in model_path.name.lower() or "v2.1" in model_path.name.lower())
        )
        env_slots = _parse_positive_int(os.environ.get("AWZEAL_GPU_SLOTS"))
        if env_slots is None:
            env_slots = _parse_positive_int(os.environ.get("AWZEAL_MAX_SLOTS"))
        n_slots = str(env_slots if env_slots is not None else (1 if is_256e_tight_vram else 2))
        headroom_gib = os.environ.get("AWZEAL_VRAM_HEADROOM_GIB", "").strip() or (
            "0.45" if is_256e_tight_vram else "0.65"
        )
        if is_256e_tight_vram:
            os.environ.setdefault("AWZEAL_PKV_MAX_ENTRIES", "2")
        cmd = [
            "/usr/bin/python3", "-u", str(serve_q4),
            "--gguf", str(model_path),
            "--lib", str(lib_q4),
            "--model-id", eff_alias,
            "--host", "127.0.0.1",
            "--port", eff_port,
            "--max-ctx", max_ctx,
            "--n-slots", n_slots,
            "--max-pages", "16384",
            "--kv-quant", eff_kv,
            "--ple-mode", "ssd-lru",
            "--ple-cache-mb", "2048",
            "--vram-headroom-gib", headroom_gib,
        ]
        if mmproj_path is not None:
            cmd.extend(["--mmproj", str(mmproj_path)])
        return cmd

    serve_py = next(
        (
            p
            for p in (
                pathlib.Path(os.environ.get("AWNIX_AWZEAL_SERVE_PY", "")) if os.environ.get("AWNIX_AWZEAL_SERVE_PY") else pathlib.Path("/nonexistent"),
                home / "dev/awzeal-core-swarm/python/awzeal_serve.py",
                dyn_dir / "awzeal_serve.py",
                pathlib.Path("/opt/awzeal/awzeal_serve.py"),
            )
            if p.is_file()
        ),
        dyn_dir / "awzeal_serve.py",
    )
    cpu_lib = next(
        (
            str(p)
            for p in (
                home / "dev/awzeal-core-swarm/build/libawzeal_bonsai.so",
                home / ".local/lib/awzeal/libawzeal_bonsai.so",
                dyn_dir / "out-bonsai/libawzeal_bonsai.so",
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
                home / "dev/awzeal-core-swarm/build/libawzeal_cuda.so",
                home / ".local/lib/awzeal/libawzeal_cuda.so",
                dyn_dir / "out-bonsai/libawzeal_cuda.so",
                pathlib.Path("/opt/awzeal/out-bonsai/libawzeal_cuda.so"),
            )
            if p.is_file()
        ),
        "",
    )
    edits_dir = home / ".local/state/awnix/awzeal-gpu/edits"
    wm_dir = home / ".local/state/awnix/awzeal-gpu/worldmodel"
    edits_dir.mkdir(parents=True, exist_ok=True)
    wm_dir.mkdir(parents=True, exist_ok=True)
    bonsai_slots = _parse_positive_int(os.environ.get("AWZEAL_GPU_SLOTS"))
    if bonsai_slots is None:
        bonsai_slots = _parse_positive_int(os.environ.get("AWZEAL_MAX_SLOTS"))
    cmd = [
        "/usr/bin/python3", "-u", str(serve_py),
        "--lib", cpu_lib,
        "--model", str(model_path),
        "--alias", eff_alias,
        "--extra-aliases", "",
        "--compat-aliases", "default",
        "--host", "127.0.0.1",
        "--port", eff_port,
        "--ctx", eff_ctx,
        "--kv-quant", eff_kv,
        "--arena-mb", "0",
        "--slots", str(bonsai_slots if bonsai_slots is not None else 1),
        "--threads", "6",
        "--no-backchannel-prewarm",
        "--edits-dir", str(edits_dir),
        "--world-model-dir", str(wm_dir),
    ]
    if cuda_lib:
        cmd.extend(["--cuda-lib", cuda_lib])
    if mmproj_path is not None:
        cmd.extend(["--mmproj", str(mmproj_path)])
    return cmd


def _atomic_write_json(path: pathlib.Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def sync_system_active_model(
    model_path: pathlib.Path,
    alias: str,
    *,
    engine: str = "awzeal-core",
    ctx: str = "auto",
    kv_quant: str = "tq2",
    backend: str = "cuda",
    unit: str = "awzeal-local-gpu.service",
    port: str = "10000",
) -> Dict[str, Any]:
    """Synchronize the active local model across all AitherOS/awnix system state files.

    Updates:
      - ~/.config/awnix/model-lane.json (Control Center / Mission Control / Desktop / Hearth)
      - ~/.aither/model-posture.json (awzeal-model-posture / Waybar)
      - ~/.config/aither/active-posture.json (awnix posture / fleet status)
      - ~/.aither/config.json (awdk / adk local inference model + URL)
    Best-effort & atomic per file; never aborts model startup on a single file error.
    """
    from datetime import datetime, timezone

    home = _home()
    aither_dir = pathlib.Path(os.environ.get("AITHER_HOME") or str(home / ".aither")).expanduser()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    local_url = f"http://127.0.0.1:{port}/v1"
    updated: List[str] = []

    def _read_json(p: pathlib.Path) -> Dict[str, Any]:
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    # 1. ~/.config/awnix/model-lane.json
    try:
        lane_path = _state_file()
        lane_doc = _read_json(lane_path)
        lane_doc.update({
            "lane": alias,
            "model_id": alias,
            "gguf": str(model_path),
            "engine": engine,
            "backend": backend,
            "ctx": ctx,
            "kv_quant": kv_quant,
            "unit": unit,
            "url": local_url,
            "updated_at": now_iso,
        })
        _atomic_write_json(lane_path, lane_doc)
        updated.append(str(lane_path))
    except Exception:
        pass

    # 2. ~/.aither/model-posture.json
    try:
        posture_path = aither_dir / "model-posture.json"
        posture_doc = _read_json(posture_path)
        posture_doc.update({
            "engine": engine,
            "model_id": alias,
            "gguf_file": model_path.name,
            "unit": unit,
            "backend": backend,
            "updated_at": now_iso,
        })
        _atomic_write_json(posture_path, posture_doc)
        updated.append(str(posture_path))
    except Exception:
        pass

    # 3. ~/.config/aither/active-posture.json
    try:
        active_path = pathlib.Path(
            os.environ.get("AWPOOL_STATE_FILE") or str(home / ".config/aither/active-posture.json")
        ).expanduser()
        active_doc = _read_json(active_path)
        active_doc.update({
            "llm_url": local_url,
            "awzeal_engine": engine,
            "awzeal_model_id": alias,
            "awzeal_unit": unit,
            "applied_at": now_iso,
        })
        _atomic_write_json(active_path, active_doc)
        updated.append(str(active_path))
    except Exception:
        pass

    # 4. ~/.aither/config.json (awdk / adk)
    try:
        cfg_path = aither_dir / "config.json"
        if cfg_path.is_file():
            cfg_doc = _read_json(cfg_path)
            cfg_doc["model"] = alias
            cfg_doc["inference_model"] = alias
            cfg_doc["local_inference_url"] = local_url
            _atomic_write_json(cfg_path, cfg_doc)
            updated.append(str(cfg_path))
    except Exception:
        pass

    # 5. ~/.aither/backends.json (converge local active_model)
    try:
        backends_path = aither_dir / "backends.json"
        if backends_path.is_file():
            bdoc = _read_json(backends_path)
            active_bid = str(bdoc.get("active_backend_id") or "awzeal-local").strip().lower()
            if active_bid in ("awzeal-local", "aither-router", "") and bdoc.get("active_model") != alias:
                bdoc["active_model"] = alias
                bdoc["updated_at"] = now_iso
                _atomic_write_json(backends_path, bdoc)
                updated.append(str(backends_path))
    except Exception:
        pass

    return {"ok": True, "model_id": alias, "gguf": str(model_path), "updated": updated}


def serve() -> int:
    cmd = build_serve_cmd()
    os.execv(cmd[0], cmd)
    return 0


def serve_gpu() -> int:
    models_dir = _models_dir()
    raw_model = (os.environ.get("AWZEAL_GPU_MODEL") or "").strip() or str(
        models_dir / "AitherZeal-35B-v2-128E-PTQ1_0-MoTE.gguf"
    )
    model_path = pathlib.Path(raw_model).expanduser()
    alias = (os.environ.get("AWZEAL_GPU_ALIAS") or model_path.stem).strip()
    ctx = str(os.environ.get("AWZEAL_GPU_CTX") or "auto").strip()
    kv_quant = (os.environ.get("AWZEAL_GPU_KV_QUANT") or "tq2").strip()
    port = str(os.environ.get("AWNIX_MODEL_PORT") or "10000").strip()
    try:
        cmd = build_gpu_dispatch_cmd(model_path, alias=alias, ctx=ctx, kv_quant=kv_quant, port=port)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"awzeal_local_lane: {exc}", file=sys.stderr)
        return 2
    engine = "awzeal-qwen4-v2" if "awzeal_qwen4_v2_serve.py" in str(cmd[2]) else "awzeal-core"
    sync_system_active_model(
        model_path, alias, engine=engine, ctx=ctx, kv_quant=kv_quant, backend="cuda", port=port
    )
    os.execv(cmd[0], cmd)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] == "serve":
        return serve()
    if args[0] == "serve-gpu":
        return serve_gpu()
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
    print("Usage: awzeal_local_lane.py [serve|serve-gpu|status|use <lane_id> [--no-restart] [--dry-run]]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
