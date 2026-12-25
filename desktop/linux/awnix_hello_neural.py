#!/usr/bin/env python3
"""awnix_hello_neural — Sovereign CPU-fast ONNX neural face & voice biometrics for Aither Hello.

Runs open-weight Apache-2.0 / MIT ONNX models strictly on CPU (0 MiB dGPU VRAM):
  - Face detection:    OpenCV Zoo YuNet (`face_detection_yunet_2023mar.onnx`, MIT, ~228 KB)
  - Face embedding:    OpenCV Zoo SFace (`face_recognition_sface_2021dec.onnx`, Apache-2.0, ~37 MB, 128-dim)
  - Speaker embedding: WeSpeaker ResNet34 (`wespeaker_en_voxceleb_resnet34.onnx`, Apache-2.0, ~26 MB, 256-dim)

Runtime strategy:
  - Uses in-process `onnxruntime` directly when available in the active Python interpreter.
  - Otherwise transparently spawns and reuses a persistent CPU-only worker subprocess using
    `/opt/awnix/voice-venv/bin/python` (or `$AITHER_HELLO_ONNX_PYTHON`) over a compact
    binary-framed pipe protocol so system Python 3.13 seamlessly runs Python 3.11 ONNXRuntime
    with <2 ms IPC overhead and warm cached sessions.
  - Never writes raw images or audio to disk; verifies SHA-256 of every downloaded ONNX file.
"""
from __future__ import annotations

import atexit
import hashlib
import io
import json
import math
import os
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import numpy as _np
except ImportError:
    _np = None  # type: ignore[assignment]

FACE_BACKEND_NEURAL = "onnx_sface"
FACE_BACKEND_FALLBACK = "hog_fallback"
VOICE_BACKEND_NEURAL = "onnx_wespeaker"
VOICE_BACKEND_FALLBACK = "spectral_fallback"

MODEL_SPECS: Dict[str, Dict[str, Any]] = {
    "face_detector": {
        "name": "YuNet",
        "filename": "face_detection_yunet_2023mar.onnx",
        "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        "license": "MIT",
        "urls": (
            "https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx",
            "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
        ),
    },
    "face_recognizer": {
        "name": "SFace",
        "filename": "face_recognition_sface_2021dec.onnx",
        "sha256": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
        "license": "Apache-2.0",
        "dim": 128,
        "urls": (
            "https://huggingface.co/opencv/face_recognition_sface/resolve/main/face_recognition_sface_2021dec.onnx",
            "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx",
        ),
    },
    "speaker_verifier": {
        "name": "WeSpeaker ResNet34",
        "filename": "wespeaker_en_voxceleb_resnet34.onnx",
        "sha256": "6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8",
        "license": "Apache-2.0",
        "dim": 256,
        "urls": (
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx",
        ),
    },
}

_YUNET_INPUT_SIZE = 640
_YUNET_STRIDES = (8, 16, 32)
_YUNET_OUTPUT_NAMES = [
    "cls_8",
    "cls_16",
    "cls_32",
    "obj_8",
    "obj_16",
    "obj_32",
    "bbox_8",
    "bbox_16",
    "bbox_32",
    "kps_8",
    "kps_16",
    "kps_32",
]

# Canonical 5-point reference landmarks for 112x112 SFace / ArcFace alignment
# (right eye, left eye, nose tip, right mouth corner, left mouth corner)
_SFACE_DST_POINTS = (
    (38.2946, 51.6963),
    (73.5318, 51.5014),
    (56.0252, 71.7366),
    (41.5493, 92.3655),
    (70.7299, 92.2041),
)

_SYSTEM_MODELS_DIR = Path("/var/lib/aither-hello/models")
_CANDIDATE_WORKER_PYTHONS = (
    "/opt/awnix/voice-venv/bin/python",
    "/opt/awnix/voice-venv/bin/python3",
)

# Inline CPU-only ONNX persistent worker script executed under the discovered voice-venv Python.
_WORKER_SCRIPT = r'''
import json, os, struct, sys
import numpy as np
import onnxruntime as ort

os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")
os.environ.setdefault("ROCR_VISIBLE_DEVICES", "")

_sessions = {}

def _read_exact(stream, n):
    chunks = []
    rem = n
    while rem > 0:
        b = stream.read(rem)
        if not b:
            return None
        chunks.append(b)
        rem -= len(b)
    return b"".join(chunks)

def _write_msg(stream, header_dict, blobs=()):
    hb = json.dumps(header_dict, separators=(",", ":")).encode("utf-8")
    stream.write(struct.pack(">I", len(hb)))
    stream.write(hb)
    for blob in blobs:
        stream.write(blob)
    stream.flush()

def _get_session(model_path):
    sess = _sessions.get(model_path)
    if sess is not None:
        return sess
    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    opts.intra_op_num_threads = min(4, max(1, os.cpu_count() or 4))
    opts.inter_op_num_threads = 1
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
    _sessions[model_path] = sess
    return sess

def main():
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        len_raw = _read_exact(stdin, 4)
        if len_raw is None:
            break
        (hlen,) = struct.unpack(">I", len_raw)
        hraw = _read_exact(stdin, hlen)
        if hraw is None:
            break
        try:
            req = json.loads(hraw.decode("utf-8"))
        except Exception as exc:
            _write_msg(stdout, {"ok": False, "error": f"bad_header:{exc}"})
            continue
        op = req.get("op")
        if op == "quit":
            _write_msg(stdout, {"ok": True})
            break
        if op == "ping":
            _write_msg(stdout, {"ok": True, "ort_version": getattr(ort, "__version__", "")})
            continue
        if op != "run":
            _write_msg(stdout, {"ok": False, "error": f"unknown_op:{op}"})
            continue
        try:
            feed = {}
            for spec in req.get("inputs") or []:
                raw = _read_exact(stdin, int(spec["nbytes"]))
                if raw is None:
                    return
                arr = np.frombuffer(raw, dtype=np.dtype(spec["dtype"])).reshape(tuple(spec["shape"]))
                feed[spec["name"]] = arr
            sess = _get_session(req["model_path"])
            out_names = req.get("output_names")
            outs = sess.run(out_names, feed)
            out_meta = []
            blobs = []
            for o in outs:
                arr = np.ascontiguousarray(o)
                raw_o = arr.tobytes()
                out_meta.append({
                    "shape": list(arr.shape),
                    "dtype": str(arr.dtype),
                    "nbytes": len(raw_o),
                })
                blobs.append(raw_o)
            _write_msg(stdout, {"ok": True, "outputs": out_meta}, blobs)
        except Exception as exc:
            _write_msg(stdout, {"ok": False, "error": str(exc)})

if __name__ == "__main__":
    main()
'''


_sha256_cache: Dict[str, Tuple[int, int, str]] = {}
_sha256_lock = threading.Lock()
_mel_fb_cache: Dict[Tuple[int, int, int, float, float], Any] = {}
_runtime_probe_cache: Optional[Dict[str, Any]] = None
_runtime_probe_lock = threading.Lock()


def default_models_dir() -> Path:
    """Return the default storage directory for Aither Hello ONNX models."""
    env = os.environ.get("AITHER_HELLO_MODELS_DIR", "").strip()
    if env:
        return Path(env).expanduser()
    if os.getuid() == 0 and (_SYSTEM_MODELS_DIR.is_dir() or _SYSTEM_MODELS_DIR.parent.is_dir()):
        return _SYSTEM_MODELS_DIR
    return Path.home() / ".local/share/aither-hello/models"


def _resolve_models_dir(models_dir: Optional[Path] = None, *, for_read: bool = True) -> Path:
    if models_dir is not None:
        return Path(models_dir).expanduser()
    primary = default_models_dir()
    if for_read:
        if _dir_has_any_model(primary):
            return primary
        # When running as root (aither-hellod-system.service), also check system model path.
        if _SYSTEM_MODELS_DIR != primary and _dir_has_any_model(_SYSTEM_MODELS_DIR):
            return _SYSTEM_MODELS_DIR
    return primary


def _dir_has_any_model(mdir: Path) -> bool:
    if not mdir.is_dir():
        return False
    return any((mdir / spec["filename"]).is_file() for spec in MODEL_SPECS.values())


def _file_sha256(path: Path) -> str:
    st = path.stat()
    key = str(path)
    with _sha256_lock:
        cached = _sha256_cache.get(key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    digest = h.hexdigest()
    with _sha256_lock:
        _sha256_cache[key] = (st.st_mtime_ns, st.st_size, digest)
    return digest


def _l2_normalize_list(vec: Any) -> Optional[List[float]]:
    if _np is not None:
        arr = _np.asarray(vec, dtype=_np.float64).reshape(-1)
        if arr.size == 0 or not _np.all(_np.isfinite(arr)):
            return None
        norm = float(_np.linalg.norm(arr))
        if norm < 1e-9:
            return None
        return [round(float(x), 6) for x in (arr / norm).tolist()]
    vals = [float(x) for x in vec]
    if not vals:
        return None
    norm = math.sqrt(sum(v * v for v in vals))
    if norm < 1e-9 or math.isnan(norm) or math.isinf(norm):
        return None
    return [round(v / norm, 6) for v in vals]


def _probe_runtime(*, force: bool = False) -> Dict[str, Any]:
    """Detect whether CPU ONNX Runtime is available in-process or via the voice-venv worker."""
    global _runtime_probe_cache
    with _runtime_probe_lock:
        if _runtime_probe_cache is not None and not force:
            return dict(_runtime_probe_cache)

        force_worker = os.environ.get("AITHER_HELLO_FORCE_WORKER", "").strip().lower() in ("1", "true", "yes")
        if not force_worker:
            try:
                import onnxruntime as ort  # type: ignore[import-not-found]

                if _np is not None:
                    res = {
                        "runtime_available": True,
                        "runtime_mode": "direct",
                        "runtime_python": sys.executable,
                        "onnxruntime_version": str(getattr(ort, "__version__", "")),
                    }
                    _runtime_probe_cache = res
                    return dict(res)
            except Exception:
                pass

        candidates: List[str] = []
        env_py = os.environ.get("AITHER_HELLO_ONNX_PYTHON", "").strip()
        if env_py:
            candidates.append(env_py)
        candidates.extend(_CANDIDATE_WORKER_PYTHONS)
        user_venv_py = str(Path.home() / ".local/share/aither-hello/venv/bin/python")
        if user_venv_py not in candidates:
            candidates.append(user_venv_py)

        seen: set[str] = set()
        for py in candidates:
            if not py or py in seen:
                continue
            seen.add(py)
            if not (os.path.isfile(py) and os.access(py, os.X_OK)):
                continue
            try:
                env = dict(os.environ)
                env["CUDA_VISIBLE_DEVICES"] = ""
                env["ROCR_VISIBLE_DEVICES"] = ""
                proc = subprocess.run(
                    [py, "-c", "import onnxruntime as o, numpy; print(getattr(o, '__version__', ''))"],
                    capture_output=True,
                    text=True,
                    timeout=5.0,
                    stdin=subprocess.DEVNULL,
                    env=env,
                )
                if proc.returncode == 0:
                    ver = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""
                    res = {
                        "runtime_available": True,
                        "runtime_mode": "venv_worker",
                        "runtime_python": py,
                        "onnxruntime_version": ver,
                    }
                    _runtime_probe_cache = res
                    return dict(res)
            except Exception:
                continue

        res = {
            "runtime_available": False,
            "runtime_mode": "unavailable",
            "runtime_python": "",
            "onnxruntime_version": "",
        }
        _runtime_probe_cache = res
        return dict(res)


class _OnnxRunner:
    """Thread-safe CPU-only ONNX execution engine (in-process OR persistent voice-venv worker)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._direct_sessions: Dict[str, Any] = {}
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._proc_python: str = ""

    def _run_direct(
        self,
        model_path: str,
        inputs: Dict[str, Any],
        output_names: Optional[Sequence[str]] = None,
    ) -> List[Any]:
        import onnxruntime as ort  # type: ignore[import-not-found]

        sess = self._direct_sessions.get(model_path)
        if sess is None:
            opts = ort.SessionOptions()
            opts.log_severity_level = 3
            opts.intra_op_num_threads = min(4, max(1, os.cpu_count() or 4))
            opts.inter_op_num_threads = 1
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            sess = ort.InferenceSession(model_path, sess_options=opts, providers=["CPUExecutionProvider"])
            self._direct_sessions[model_path] = sess
        return list(sess.run(list(output_names) if output_names else None, inputs))

    def _ensure_worker_locked(self, worker_python: str) -> subprocess.Popen[bytes]:
        if self._proc is not None and self._proc.poll() is None and self._proc_python == worker_python:
            return self._proc
        self._stop_worker_locked()
        env = dict(os.environ)
        env["CUDA_VISIBLE_DEVICES"] = ""
        env["ROCR_VISIBLE_DEVICES"] = ""
        env["OMP_NUM_THREADS"] = str(min(4, max(1, os.cpu_count() or 4)))
        proc = subprocess.Popen(
            [worker_python, "-u", "-c", _WORKER_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        self._proc = proc
        self._proc_python = worker_python
        return proc

    @staticmethod
    def _read_exact(stream: Any, n: int) -> Optional[bytes]:
        chunks: List[bytes] = []
        rem = n
        while rem > 0:
            part = stream.read(rem)
            if not part:
                return None
            chunks.append(part)
            rem -= len(part)
        return b"".join(chunks)

    def _stop_worker_locked(self) -> None:
        proc = self._proc
        self._proc = None
        self._proc_python = ""
        if proc is None:
            return
        try:
            if proc.poll() is None and proc.stdin is not None:
                hb = b'{"op":"quit"}'
                proc.stdin.write(struct.pack(">I", len(hb)) + hb)
                proc.stdin.flush()
                proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        finally:
            for st in (proc.stdin, proc.stdout):
                try:
                    if st is not None:
                        st.close()
                except Exception:
                    pass

    def _run_worker_once_locked(
        self,
        worker_python: str,
        model_path: str,
        inputs: Dict[str, Any],
        output_names: Optional[Sequence[str]] = None,
    ) -> List[Any]:
        assert _np is not None
        proc = self._ensure_worker_locked(worker_python)
        assert proc.stdin is not None and proc.stdout is not None

        in_meta = []
        blobs: List[bytes] = []
        for name, val in inputs.items():
            arr = _np.ascontiguousarray(val)
            raw = arr.tobytes()
            in_meta.append(
                {
                    "name": str(name),
                    "shape": list(arr.shape),
                    "dtype": str(arr.dtype),
                    "nbytes": len(raw),
                }
            )
            blobs.append(raw)

        req_hdr = {
            "op": "run",
            "model_path": str(model_path),
            "inputs": in_meta,
            "output_names": list(output_names) if output_names else None,
        }
        hb = json.dumps(req_hdr, separators=(",", ":")).encode("utf-8")
        proc.stdin.write(struct.pack(">I", len(hb)))
        proc.stdin.write(hb)
        for blob in blobs:
            proc.stdin.write(blob)
        proc.stdin.flush()

        len_raw = self._read_exact(proc.stdout, 4)
        if len_raw is None:
            raise RuntimeError("onnx_worker_eof")
        (rlen,) = struct.unpack(">I", len_raw)
        rhdr_raw = self._read_exact(proc.stdout, rlen)
        if rhdr_raw is None:
            raise RuntimeError("onnx_worker_truncated_header")
        resp = json.loads(rhdr_raw.decode("utf-8"))
        if not resp.get("ok"):
            raise RuntimeError(f"onnx_worker_error:{resp.get('error', 'unknown')}")

        outs: List[Any] = []
        for om in resp.get("outputs") or []:
            raw_o = self._read_exact(proc.stdout, int(om["nbytes"]))
            if raw_o is None:
                raise RuntimeError("onnx_worker_truncated_tensor")
            arr = _np.frombuffer(raw_o, dtype=_np.dtype(om["dtype"])).reshape(tuple(om["shape"])).copy()
            outs.append(arr)
        return outs

    def run(
        self,
        model_path: str | Path,
        inputs: Dict[str, Any],
        output_names: Optional[Sequence[str]] = None,
    ) -> List[Any]:
        rt = _probe_runtime()
        if not rt["runtime_available"]:
            raise RuntimeError("onnxruntime_unavailable")
        with self._lock:
            if rt["runtime_mode"] == "direct":
                return self._run_direct(str(model_path), inputs, output_names)
            worker_py = str(rt["runtime_python"])
            try:
                return self._run_worker_once_locked(worker_py, str(model_path), inputs, output_names)
            except Exception:
                # Restart worker once cleanly if it exited unexpectedly
                self._stop_worker_locked()
                return self._run_worker_once_locked(worker_py, str(model_path), inputs, output_names)

    def shutdown(self) -> None:
        with self._lock:
            self._stop_worker_locked()
            self._direct_sessions.clear()


_RUNNER = _OnnxRunner()


def shutdown_worker() -> None:
    """Cleanly terminate the persistent ONNX worker subprocess if running."""
    _RUNNER.shutdown()


atexit.register(shutdown_worker)


def model_status(models_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Inspect ONNX runtime availability and verified open-weight model files."""
    mdir = _resolve_models_dir(models_dir, for_read=True)
    rt = _probe_runtime()
    models_out: Dict[str, Dict[str, Any]] = {}
    missing: List[str] = []
    total_bytes = 0

    for key, spec in MODEL_SPECS.items():
        path = mdir / spec["filename"]
        present = path.is_file()
        size_bytes = 0
        sha_ok = False
        sha_actual = ""
        if present:
            try:
                size_bytes = path.stat().st_size
                total_bytes += size_bytes
                sha_actual = _file_sha256(path)
                sha_ok = sha_actual.lower() == spec["sha256"].lower()
            except OSError:
                present = False
                sha_ok = False
        if not (present and sha_ok):
            missing.append(key)
        entry: Dict[str, Any] = {
            "name": spec["name"],
            "filename": spec["filename"],
            "path": str(path),
            "present": present,
            "sha256_expected": spec["sha256"],
            "sha256_actual": sha_actual,
            "sha256_ok": sha_ok,
            "size_bytes": size_bytes,
            "license": spec["license"],
        }
        if "dim" in spec:
            entry["dim"] = spec["dim"]
        models_out[key] = entry

    runtime_ok = bool(rt["runtime_available"] and _np is not None)
    face_ready = bool(
        runtime_ok
        and models_out["face_detector"]["present"]
        and models_out["face_detector"]["sha256_ok"]
        and models_out["face_recognizer"]["present"]
        and models_out["face_recognizer"]["sha256_ok"]
    )
    voice_ready = bool(
        runtime_ok
        and models_out["speaker_verifier"]["present"]
        and models_out["speaker_verifier"]["sha256_ok"]
    )
    ready = bool(face_ready and voice_ready)

    face_backend = FACE_BACKEND_NEURAL if face_ready else FACE_BACKEND_FALLBACK
    voice_backend = VOICE_BACKEND_NEURAL if voice_ready else VOICE_BACKEND_FALLBACK
    if ready:
        backend_label = "ONNX Neural (SFace + WeSpeaker)"
    elif face_ready:
        backend_label = "ONNX Partial (SFace Face · Spectral Voice)"
    elif voice_ready:
        backend_label = "ONNX Partial (HOG Face · WeSpeaker Voice)"
    else:
        backend_label = "Fallback (HOG + Spectral)"

    return {
        "ok": True,
        "ready": ready,
        "face_ready": face_ready,
        "voice_ready": voice_ready,
        "runtime_available": runtime_ok,
        "runtime_mode": rt["runtime_mode"] if runtime_ok else "unavailable",
        "runtime_python": rt["runtime_python"] if runtime_ok else "",
        "onnxruntime_version": rt["onnxruntime_version"] if runtime_ok else "",
        "device": "cpu",
        "models_dir": str(mdir),
        "face_backend": face_backend,
        "voice_backend": voice_backend,
        "backend_label": backend_label,
        "models": models_out,
        "missing": missing,
        "total_size_mb": round(total_bytes / (1024.0 * 1024.0), 2),
    }


def _download_and_verify(urls: Sequence[str], dest: Path, expected_sha256: str, *, timeout_s: float = 120.0) -> Tuple[bool, str]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err = "no_urls"
    for url in urls:
        tmp = dest.parent / f".{dest.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "AitherHello/1.0 (ONNX Biometrics)"},
                method="GET",
            )
            h = hashlib.sha256()
            with urllib.request.urlopen(req, timeout=timeout_s) as resp, tmp.open("wb") as out:
                while True:
                    chunk = resp.read(1 << 18)
                    if not chunk:
                        break
                    out.write(chunk)
                    h.update(chunk)
            digest = h.hexdigest()
            if digest.lower() != expected_sha256.lower():
                tmp.unlink(missing_ok=True)
                last_err = f"sha256_mismatch:{digest[:16]}!=expected:{expected_sha256[:16]}"
                continue
            os.chmod(tmp, 0o644)
            os.replace(tmp, dest)
            with _sha256_lock:
                st = dest.stat()
                _sha256_cache[str(dest)] = (st.st_mtime_ns, st.st_size, digest)
            return True, ""
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            last_err = f"{type(exc).__name__}:{exc}"
            continue
    return False, last_err


def ensure_models(
    download: bool = True,
    models_dir: Optional[Path] = None,
    *,
    timeout_s: float = 120.0,
) -> Dict[str, Any]:
    """Verify (and optionally download) all SHA-256 pinned ONNX models into `models_dir`."""
    mdir = _resolve_models_dir(models_dir, for_read=False)
    downloaded: List[str] = []
    verified: List[str] = []
    errors: Dict[str, str] = {}

    for key, spec in MODEL_SPECS.items():
        dest = mdir / spec["filename"]
        if dest.is_file():
            try:
                if _file_sha256(dest).lower() == spec["sha256"].lower():
                    verified.append(key)
                    continue
            except OSError:
                pass
        if not download:
            continue
        ok, err = _download_and_verify(spec["urls"], dest, spec["sha256"], timeout_s=timeout_s)
        if ok:
            downloaded.append(key)
            verified.append(key)
        else:
            errors[key] = err

    st = model_status(mdir)
    st["downloaded"] = downloaded
    st["verified"] = verified
    st["errors"] = errors
    if download:
        st["ok"] = bool(not errors and not st["missing"])
    else:
        st["ok"] = bool(not errors)
    return st


# ---------------------------------------------------------------------------
# YuNet Face Detection + SFace 5-point Similarity Alignment (pure NumPy + PIL)
# ---------------------------------------------------------------------------


def _nms_xywh(boxes: Any, scores: Any, iou_thresh: float = 0.30, top_k: int = 16) -> List[int]:
    if boxes.shape[0] == 0:
        return []
    order = _np.argsort(scores)[::-1]
    x1 = boxes[:, 0]
    y1 = boxes[:, 1]
    x2 = boxes[:, 0] + boxes[:, 2]
    y2 = boxes[:, 1] + boxes[:, 3]
    areas = _np.maximum(0.0, boxes[:, 2]) * _np.maximum(0.0, boxes[:, 3])
    keep: List[int] = []
    while order.size > 0 and len(keep) < top_k:
        i = int(order[0])
        keep.append(i)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = _np.maximum(x1[i], x1[rest])
        yy1 = _np.maximum(y1[i], y1[rest])
        xx2 = _np.minimum(x2[i], x2[rest])
        yy2 = _np.minimum(y2[i], y2[rest])
        inter = _np.maximum(0.0, xx2 - xx1) * _np.maximum(0.0, yy2 - yy1)
        union = areas[i] + areas[rest] - inter + 1e-6
        iou = inter / union
        order = rest[iou <= iou_thresh]
    return keep


def _detect_faces_yunet(
    rgb_img: Any,
    yunet_path: Path,
    *,
    score_thresh: float = 0.55,
    nms_thresh: float = 0.30,
) -> List[Dict[str, Any]]:
    """Run YuNet on a PIL RGB image and return detections sorted by prominence."""
    from PIL import Image

    orig_w, orig_h = rgb_img.size
    scale = min(_YUNET_INPUT_SIZE / float(orig_w), _YUNET_INPUT_SIZE / float(orig_h))
    new_w = max(1, int(round(orig_w * scale)))
    new_h = max(1, int(round(orig_h * scale)))
    resized = rgb_img.resize((new_w, new_h), Image.Resampling.BILINEAR)

    canvas = _np.zeros((_YUNET_INPUT_SIZE, _YUNET_INPUT_SIZE, 3), dtype=_np.float32)
    rgb_arr = _np.asarray(resized, dtype=_np.float32)
    # OpenCV FaceDetectorYN uses BGR [0..255] float32 NCHW
    canvas[:new_h, :new_w, :] = rgb_arr[:, :, ::-1]
    blob = _np.ascontiguousarray(canvas.transpose(2, 0, 1)[None, :, :, :])

    outs = _RUNNER.run(yunet_path, {"input": blob}, output_names=_YUNET_OUTPUT_NAMES)
    n_strides = len(_YUNET_STRIDES)

    cand_boxes: List[Any] = []
    cand_kps: List[Any] = []
    cand_scores: List[Any] = []

    for i, stride in enumerate(_YUNET_STRIDES):
        cols = _YUNET_INPUT_SIZE // stride
        cls_s = _np.clip(outs[i].reshape(-1), 0.0, 1.0)
        obj_s = _np.clip(outs[i + n_strides].reshape(-1), 0.0, 1.0)
        scores = _np.sqrt(cls_s * obj_s)
        keep = _np.flatnonzero(scores >= score_thresh)
        if keep.size == 0:
            continue

        bbox = outs[i + 2 * n_strides].reshape(-1, 4)[keep]
        kps = outs[i + 3 * n_strides].reshape(-1, 10)[keep]
        r = (keep // cols).astype(_np.float32)
        c = (keep % cols).astype(_np.float32)

        cx = (c + bbox[:, 0]) * stride
        cy = (r + bbox[:, 1]) * stride
        bw = _np.exp(_np.clip(bbox[:, 2], -10.0, 10.0)) * stride
        bh = _np.exp(_np.clip(bbox[:, 3], -10.0, 10.0)) * stride

        x1 = (cx - 0.5 * bw) / scale
        y1 = (cy - 0.5 * bh) / scale
        w = bw / scale
        h = bh / scale

        boxes = _np.stack([x1, y1, w, h], axis=1)
        pts = _np.empty((keep.size, 5, 2), dtype=_np.float32)
        for lm in range(5):
            pts[:, lm, 0] = (kps[:, 2 * lm] + c) * stride / scale
            pts[:, lm, 1] = (kps[:, 2 * lm + 1] + r) * stride / scale

        cand_boxes.append(boxes)
        cand_kps.append(pts)
        cand_scores.append(scores[keep])

    if not cand_boxes:
        return []

    all_boxes = _np.concatenate(cand_boxes, axis=0)
    all_kps = _np.concatenate(cand_kps, axis=0)
    all_scores = _np.concatenate(cand_scores, axis=0)
    keep_idx = _nms_xywh(all_boxes, all_scores, iou_thresh=nms_thresh)

    dets: List[Dict[str, Any]] = []
    for idx in keep_idx:
        bx, by, bw, bh = [float(v) for v in all_boxes[idx]]
        bx = max(0.0, min(float(orig_w - 1), bx))
        by = max(0.0, min(float(orig_h - 1), by))
        bw = max(1.0, min(float(orig_w) - bx, bw))
        bh = max(1.0, min(float(orig_h) - by, bh))
        dets.append(
            {
                "bbox": [round(bx, 2), round(by, 2), round(bw, 2), round(bh, 2)],
                "landmarks": all_kps[idx].tolist(),
                "score": float(all_scores[idx]),
                "area": bw * bh,
            }
        )
    # Prioritize prominent foreground faces (score * sqrt(area))
    dets.sort(key=lambda d: d["score"] * math.sqrt(max(1.0, d["area"])), reverse=True)
    return dets


def _similarity_transform_2x3(src_pts: Any) -> Optional[Any]:
    """Compute OpenCV-identical 2x3 Umeyama similarity transform from 5 landmarks to 112x112 SFace space."""
    src = _np.asarray(src_pts, dtype=_np.float64).reshape(5, 2)
    dst = _np.asarray(_SFACE_DST_POINTS, dtype=_np.float64)

    src_mean = src.mean(axis=0)
    dst_mean = dst.mean(axis=0)
    src_demean = src - src_mean
    dst_demean = dst - dst_mean

    a_mat = (dst_demean.T @ src_demean) / 5.0
    d = _np.ones(2, dtype=_np.float64)
    if float(_np.linalg.det(a_mat)) < 0.0:
        d[1] = -1.0

    u, s, vt = _np.linalg.svd(a_mat)
    smax = float(max(s[0], s[1]))
    tol = smax * 2.0 * 1.1920929e-7
    rank = int(s[0] > tol) + int(s[1] > tol)
    if rank == 0:
        return None
    if rank == 1:
        if float(_np.linalg.det(u) * _np.linalg.det(vt)) > 0.0:
            rot = u @ vt
        else:
            rot = u @ _np.diag([1.0, -1.0]) @ vt
    else:
        rot = u @ _np.diag(d) @ vt

    var_src = float(_np.sum(src_demean * src_demean) / 5.0)
    if var_src < 1e-9:
        return None
    scale = float(_np.sum(s * d) / var_src)
    trans = dst_mean - scale * (rot @ src_mean)

    mat = _np.empty((2, 3), dtype=_np.float64)
    mat[:, :2] = scale * rot
    mat[:, 2] = trans
    return mat


def _warp_affine_bilinear_rgb(rgb_arr: Any, mat_2x3: Any, out_size: Tuple[int, int] = (112, 112)) -> Any:
    """Exact OpenCV-style bilinear inverse-mapped affine warp in pure NumPy (out_size=(W, H))."""
    out_w, out_h = out_size
    h, w, _ = rgb_arr.shape
    m3 = _np.vstack([mat_2x3, _np.array([[0.0, 0.0, 1.0]], dtype=_np.float64)])
    inv_m = _np.linalg.inv(m3)[:2, :]

    ys, xs = _np.mgrid[0:out_h, 0:out_w].astype(_np.float64)
    src_x = inv_m[0, 0] * xs + inv_m[0, 1] * ys + inv_m[0, 2]
    src_y = inv_m[1, 0] * xs + inv_m[1, 1] * ys + inv_m[1, 2]

    x0 = _np.floor(src_x).astype(_np.int32)
    y0 = _np.floor(src_y).astype(_np.int32)
    x1 = x0 + 1
    y1 = y0 + 1

    wx = (src_x - x0).astype(_np.float32)[:, :, None]
    wy = (src_y - y0).astype(_np.float32)[:, :, None]

    valid_00 = (x0 >= 0) & (x0 < w) & (y0 >= 0) & (y0 < h)
    valid_10 = (x1 >= 0) & (x1 < w) & (y0 >= 0) & (y0 < h)
    valid_01 = (x0 >= 0) & (x0 < w) & (y1 >= 0) & (y1 < h)
    valid_11 = (x1 >= 0) & (x1 < w) & (y1 >= 0) & (y1 < h)

    x0c = _np.clip(x0, 0, w - 1)
    y0c = _np.clip(y0, 0, h - 1)
    x1c = _np.clip(x1, 0, w - 1)
    y1c = _np.clip(y1, 0, h - 1)

    img_f = rgb_arr.astype(_np.float32)
    p00 = img_f[y0c, x0c] * valid_00[:, :, None]
    p10 = img_f[y0c, x1c] * valid_10[:, :, None]
    p01 = img_f[y1c, x0c] * valid_01[:, :, None]
    p11 = img_f[y1c, x1c] * valid_11[:, :, None]

    top = p00 * (1.0 - wx) + p10 * wx
    bot = p01 * (1.0 - wx) + p11 * wx
    return _np.clip(top * (1.0 - wy) + bot * wy, 0.0, 255.0)


def _align_face_112(rgb_img: Any, det: Dict[str, Any]) -> Any:
    """Align face to 112x112 RGB float32 using 5-point similarity warp (bbox-crop fallback)."""
    from PIL import Image

    rgb_arr = _np.asarray(rgb_img, dtype=_np.uint8)
    mat = _similarity_transform_2x3(det["landmarks"])
    if mat is not None:
        return _warp_affine_bilinear_rgb(rgb_arr, mat, (112, 112))
    bx, by, bw, bh = det["bbox"]
    crop = rgb_img.crop((int(bx), int(by), int(bx + bw), int(by + bh))).resize((112, 112), Image.Resampling.BILINEAR)
    return _np.asarray(crop, dtype=_np.float32)


def extract_neural_face(
    jpeg_frames: Sequence[bytes],
    *,
    is_ir: bool = False,
    device: str = "",
    models_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Extract a 128-dim L2-normalized SFace neural embedding + face-ROI liveness from JPEG frames.

    Returns `None` when ONNX models or runtime are not installed so callers fall back cleanly
    to the built-in HOG descriptor.
    """
    st = model_status(models_dir)
    if not st["face_ready"]:
        return None
    if not jpeg_frames:
        return {
            "embedding": [],
            "liveness": 0.0,
            "face_bbox": None,
            "face_score": 0.0,
            "sharpness": 0.0,
            "motion": 0.0,
            "backend": FACE_BACKEND_NEURAL,
            "latency_ms": 0.0,
            "device": device,
            "error": "no_frames",
        }
    try:
        from PIL import Image
    except ImportError:
        return None

    t0 = time.perf_counter()
    yunet_path = Path(st["models"]["face_detector"]["path"])
    sface_path = Path(st["models"]["face_recognizer"]["path"])

    decoded_imgs: List[Any] = []
    full_stds: List[float] = []
    for raw in jpeg_frames[:3]:
        try:
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            decoded_imgs.append(img)
            small = _np.asarray(img.resize((64, 64)), dtype=_np.float32) / 255.0
            gray = 0.299 * small[:, :, 0] + 0.587 * small[:, :, 1] + 0.114 * small[:, :, 2]
            full_stds.append(float(_np.std(gray)))
        except Exception:
            continue

    if not decoded_imgs:
        return {
            "embedding": [],
            "liveness": 0.0,
            "face_bbox": None,
            "face_score": 0.0,
            "sharpness": 0.0,
            "motion": 0.0,
            "backend": FACE_BACKEND_NEURAL,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "device": device,
            "error": "decode_failed",
        }

    mid_img = decoded_imgs[len(decoded_imgs) // 2]
    mid_arr = _np.asarray(mid_img.resize((64, 64)), dtype=_np.float32) / 255.0
    mid_gray = 0.299 * mid_arr[:, :, 0] + 0.587 * mid_arr[:, :, 1] + 0.114 * mid_arr[:, :, 2]
    brightness = float(_np.mean(mid_gray))
    scene_std = max(float(_np.std(mid_gray)), max(full_stds) if full_stds else 0.0)
    if brightness < 0.015 or scene_std < 0.012:
        return {
            "embedding": [],
            "liveness": 0.05,
            "face_bbox": None,
            "face_score": 0.0,
            "sharpness": 0.0,
            "motion": 0.0,
            "backend": FACE_BACKEND_NEURAL,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "device": device,
            "error": "frame_too_dark_or_occluded",
        }

    # Detect faces on each frame and collect aligned 112x112 face crops + embeddings
    embeddings: List[Any] = []
    best_det: Optional[Dict[str, Any]] = None
    best_score = -1.0
    face_grays: List[Any] = []
    color_stds: List[float] = []

    try:
        for img in decoded_imgs:
            dets = _detect_faces_yunet(img, yunet_path)
            if not dets:
                continue
            det = dets[0]
            aligned_rgb = _align_face_112(img, det)
            # OpenCV FaceRecognizerSF uses swapRB=true (RGB [0..255] float32 NCHW)
            blob = _np.ascontiguousarray(aligned_rgb.transpose(2, 0, 1)[None, :, :, :].astype(_np.float32))
            (feat,) = _RUNNER.run(sface_path, {"data": blob})
            vec = _np.asarray(feat, dtype=_np.float64).reshape(-1)
            norm = float(_np.linalg.norm(vec))
            if norm > 1e-9 and _np.all(_np.isfinite(vec)):
                embeddings.append(vec / norm)
            if det["score"] > best_score:
                best_score = det["score"]
                best_det = det

            # Face-ROI grayscale & chroma for anti-spoof liveness
            rgb01 = aligned_rgb / 255.0
            fgray = 0.299 * rgb01[:, :, 0] + 0.587 * rgb01[:, :, 1] + 0.114 * rgb01[:, :, 2]
            face_grays.append(fgray)
            chroma = float(_np.std(rgb01[:, :, 0] - rgb01[:, :, 2]) + _np.std(rgb01[:, :, 1] - rgb01[:, :, 2]))
            color_stds.append(chroma)
    except Exception:
        # Runtime failure -> return None so caller falls back cleanly
        return None

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if not embeddings or best_det is None:
        return {
            "embedding": [],
            "liveness": 0.0,
            "face_bbox": None,
            "face_score": 0.0,
            "sharpness": 0.0,
            "motion": 0.0,
            "backend": FACE_BACKEND_NEURAL,
            "latency_ms": elapsed_ms,
            "device": device,
            "error": "no_face_detected",
        }

    mean_emb = _np.mean(_np.stack(embeddings, axis=0), axis=0)
    emb = _l2_normalize_list(mean_emb)
    if emb is None:
        return {
            "embedding": [],
            "liveness": 0.0,
            "face_bbox": best_det["bbox"],
            "face_score": round(best_det["score"], 4),
            "sharpness": 0.0,
            "motion": 0.0,
            "backend": FACE_BACKEND_NEURAL,
            "latency_ms": elapsed_ms,
            "device": device,
            "error": "empty_embedding",
        }

    # Anti-spoof liveness computed on the detected face ROI + frame temporal micro-motion
    ref_face = face_grays[len(face_grays) // 2]
    lap = (
        -4.0 * ref_face[1:-1, 1:-1]
        + ref_face[:-2, 1:-1]
        + ref_face[2:, 1:-1]
        + ref_face[1:-1, :-2]
        + ref_face[1:-1, 2:]
    )
    sharpness = float(_np.var(lap))

    motion = 0.0
    if len(decoded_imgs) >= 2:
        bx, by, bw, bh = best_det["bbox"]
        box = (int(bx), int(by), max(int(bx) + 16, int(bx + bw)), max(int(by) + 16, int(by + bh)))
        crops: List[Any] = []
        for img in decoded_imgs:
            c_arr = _np.asarray(img.crop(box).resize((64, 64)), dtype=_np.float32) / 255.0
            crops.append(0.299 * c_arr[:, :, 0] + 0.587 * c_arr[:, :, 1] + 0.114 * c_arr[:, :, 2])
        diffs = [float(_np.mean(_np.abs(crops[i + 1] - crops[i]))) for i in range(len(crops) - 1)]
        motion = max(diffs) if diffs else 0.0

    sharp_score = min(1.0, sharpness / 0.0010)
    if len(decoded_imgs) >= 2:
        if 0.0008 <= motion <= 0.18:
            motion_score = 0.95
        elif motion < 0.0005:
            motion_score = 0.05
        elif motion < 0.0008:
            motion_score = 0.35
        else:
            motion_score = 0.65
    else:
        motion_score = 0.45
    contrast_score = min(1.0, max(float(_np.std(ref_face)), scene_std) / 0.10)
    chroma_score = 1.0 if is_ir else min(1.0, (sum(color_stds) / max(1, len(color_stds))) / 0.045)
    det_score = min(1.0, max(0.0, best_det["score"]))

    liveness = (
        0.25 * sharp_score
        + 0.35 * motion_score
        + 0.15 * contrast_score
        + 0.10 * chroma_score
        + 0.15 * det_score
    )
    if len(decoded_imgs) >= 2 and motion < 0.0005 and not is_ir:
        # Multi-frame burst with zero pixel delta -> reject static photo/replay spoofs
        liveness *= 0.45
    if is_ir:
        liveness = min(1.0, liveness + 0.15)

    return {
        "embedding": emb,
        "liveness": round(max(0.0, min(1.0, liveness)), 4),
        "face_bbox": best_det["bbox"],
        "face_score": round(best_det["score"], 4),
        "sharpness": round(sharpness, 6),
        "motion": round(motion, 6),
        "backend": FACE_BACKEND_NEURAL,
        "latency_ms": elapsed_ms,
        "device": device,
        "error": "",
    }


# ---------------------------------------------------------------------------
# WeSpeaker ResNet34 Neural Speaker Verification (80-dim Kaldi Log-Mel Fbank)
# ---------------------------------------------------------------------------


def _kaldi_mel_filterbank(
    sample_rate: int = 16000,
    n_fft: int = 512,
    num_bins: int = 80,
    low_freq: float = 20.0,
    high_freq: float = 7600.0,
) -> Any:
    key = (sample_rate, n_fft, num_bins, low_freq, high_freq)
    cached = _mel_fb_cache.get(key)
    if cached is not None:
        return cached

    def hz_to_mel(hz: float) -> float:
        return 1127.0 * math.log(1.0 + hz / 700.0)

    nyquist = sample_rate * 0.5
    hi = high_freq if high_freq > 0.0 else nyquist + high_freq
    hi = min(hi, nyquist)
    mel_lo = hz_to_mel(low_freq)
    mel_hi = hz_to_mel(hi)
    mel_pts = _np.linspace(mel_lo, mel_hi, num_bins + 2, dtype=_np.float64)

    n_freqs = n_fft // 2 + 1
    fft_freqs = (_np.arange(n_freqs, dtype=_np.float64) * sample_rate) / float(n_fft)
    fft_mels = 1127.0 * _np.log(1.0 + fft_freqs / 700.0)

    fb = _np.zeros((n_freqs, num_bins), dtype=_np.float64)
    for b in range(num_bins):
        left = mel_pts[b]
        center = mel_pts[b + 1]
        right = mel_pts[b + 2]
        up = (fft_mels - left) / max(center - left, 1e-12)
        down = (right - fft_mels) / max(right - center, 1e-12)
        fb[:, b] = _np.maximum(0.0, _np.minimum(up, down))

    fb32 = fb.astype(_np.float32)
    _mel_fb_cache[key] = fb32
    return fb32


def _compute_kaldi_fbank_80(samples_int16_scale: Any, sample_rate: int = 16000) -> Optional[Any]:
    """Compute WeSpeaker-compatible 80-dim Kaldi log-Mel Fbank with global CMN."""
    frame_len = int(round(0.025 * sample_rate))  # 400 @ 16 kHz
    frame_shift = int(round(0.010 * sample_rate))  # 160 @ 16 kHz
    n_fft = 1
    while n_fft < frame_len:
        n_fft <<= 1

    if samples_int16_scale.size < frame_len:
        return None

    frames = _np.lib.stride_tricks.sliding_window_view(samples_int16_scale, frame_len)[::frame_shift]
    if frames.shape[0] < 4:
        return None
    # Bound sequence length to 8s (800 frames) for predictable CPU latency
    if frames.shape[0] > 800:
        frames = frames[:800]
    frames = frames.astype(_np.float32, copy=True)

    # Per-frame DC offset removal + pre-emphasis (0.97)
    frames -= _np.mean(frames, axis=1, keepdims=True)
    prev = _np.concatenate([frames[:, :1], frames[:, :-1]], axis=1)
    frames -= 0.97 * prev

    # Povey window (standard Kaldi fbank default)
    idx = _np.arange(frame_len, dtype=_np.float32)
    window = _np.power(0.5 - 0.5 * _np.cos(2.0 * math.pi * idx / max(1, frame_len - 1)), 0.85)
    frames *= window[None, :]

    spec = _np.abs(_np.fft.rfft(frames, n=n_fft, axis=1)) ** 2
    mel_fb = _kaldi_mel_filterbank(sample_rate=sample_rate, n_fft=n_fft, num_bins=80)
    mel_energy = spec @ mel_fb
    fbank = _np.log(_np.maximum(mel_energy, 1e-10)).astype(_np.float32)

    # Global Cepstral Mean Normalization (matches WeSpeaker `feature_normalize_type: global-mean`)
    fbank -= _np.mean(fbank, axis=0, keepdims=True)
    return fbank


def extract_neural_voice(
    raw_pcm: bytes,
    *,
    sample_rate: int = 16000,
    models_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Extract a 256-dim L2-normalized WeSpeaker ResNet34 embedding from 16 kHz mono s16le PCM.

    Returns `None` when the ONNX speaker model or runtime is unavailable so callers fall back
    cleanly to the built-in 64-dim spectral voiceprint.
    """
    st = model_status(models_dir)
    if not st["voice_ready"]:
        return None

    t0 = time.perf_counter()
    if raw_pcm.startswith(b"RIFF") and len(raw_pcm) > 44:
        idx = raw_pcm.find(b"data")
        if 0 < idx < 128:
            raw_pcm = raw_pcm[idx + 8 :]

    n_even = len(raw_pcm) - (len(raw_pcm) % 2)
    if n_even < max(1600, sample_rate // 2):
        return {
            "embedding": [],
            "has_speech": False,
            "rms": 0.0,
            "backend": VOICE_BACKEND_NEURAL,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "error": "audio_too_short",
        }

    sig_i16 = _np.frombuffer(raw_pcm[:n_even], dtype="<i2").astype(_np.float32)
    if sample_rate != 16000 and sample_rate > 0:
        target_len = max(1, int(round(sig_i16.size * (16000.0 / float(sample_rate)))))
        xp = _np.linspace(0.0, 1.0, sig_i16.size, dtype=_np.float64)
        xq = _np.linspace(0.0, 1.0, target_len, dtype=_np.float64)
        sig_i16 = _np.interp(xq, xp, sig_i16).astype(_np.float32)
        sample_rate = 16000

    sig_norm = (sig_i16 - float(_np.mean(sig_i16))) / 32768.0
    total_rms = float(_np.sqrt(_np.mean(sig_norm * sig_norm)))

    # Energy-based VAD gate (aligned with awnix_hello_core.extract_voice_embedding)
    win = 512
    hop = 256
    voiced_indices: List[int] = []
    for i in range(0, max(0, sig_norm.size - win), hop):
        seg = sig_norm[i : i + win]
        if float(_np.sqrt(_np.mean(seg * seg))) >= 0.004:
            voiced_indices.append(i)

    if len(voiced_indices) < 4:
        return {
            "embedding": [],
            "has_speech": False,
            "rms": round(total_rms, 6),
            "backend": VOICE_BACKEND_NEURAL,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "error": "no_speech_detected",
        }

    # Trim dead leading/trailing silence while keeping ~150 ms padding around speech
    pad = int(0.15 * sample_rate)
    start_s = max(0, voiced_indices[0] - pad)
    end_s = min(sig_i16.size, voiced_indices[-1] + win + pad)
    trimmed = sig_i16[start_s:end_s]
    if trimmed.size < 4000:
        trimmed = sig_i16

    fbank = _compute_kaldi_fbank_80(trimmed, sample_rate=16000)
    if fbank is None:
        return {
            "embedding": [],
            "has_speech": False,
            "rms": round(total_rms, 6),
            "backend": VOICE_BACKEND_NEURAL,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "error": "audio_too_short",
        }

    model_path = Path(st["models"]["speaker_verifier"]["path"])
    try:
        feats_in = _np.ascontiguousarray(fbank[None, :, :].astype(_np.float32))
        (embs,) = _RUNNER.run(model_path, {"feats": feats_in})
    except Exception:
        return None

    emb = _l2_normalize_list(embs)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if emb is None:
        return {
            "embedding": [],
            "has_speech": False,
            "rms": round(total_rms, 6),
            "backend": VOICE_BACKEND_NEURAL,
            "latency_ms": elapsed_ms,
            "error": "empty_embedding",
        }

    return {
        "embedding": emb,
        "has_speech": True,
        "rms": round(total_rms, 6),
        "backend": VOICE_BACKEND_NEURAL,
        "latency_ms": elapsed_ms,
        "error": "",
    }
