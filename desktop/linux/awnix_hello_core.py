#!/usr/bin/env python3
"""awnix_hello_core — Sovereign local Voice + Vision biometric authentication engine for AitherOS.

Zero cloud dependency, zero raw photos or audio stored on disk:
  - Stores ONLY normalized biometric embeddings inside an HMAC-SHA256 integrity-verified,
    mode-0600 JSON vault (`~/.config/awnix/aither-hello/store.json` + `store.key`).
  - VisionEngine: IR-preferring V4L2 camera discovery, RAM-only ffmpeg burst capture,
    128-dim multi-scale gradient + local contrast appearance embedding (with optional ONNX
    InsightFace upgrade), and multi-frame temporal + sharpness anti-spoof liveness scoring.
  - VoiceEngine: RAM-only PipeWire 16kHz PCM capture, 64-dim log-spectral + delta speaker
    voiceprint (NumPy fastpath + pure-stdlib Goertzel fallback), VAD speech gate, and
    optional local `awnix-stt` (:10004) challenge/wake phrase check.
  - FusionEngine: per-service policies (`face_or_voice` for lock screens, `face_and_voice`
    for `sudo`/`polkit-1`, plus `face_only`, `voice_only`, `disabled`) and brute-force lockout.
  - AitherHelloDaemon: NDJSON Unix domain socket IPC with strict `SO_PEERCRED` UID checks
    (allows only `uid == 0` PAM callers or the target user's own UID).
"""
from __future__ import annotations

import dataclasses
import hashlib
import hmac
import io
import json
import math
import os
import pwd
import secrets
import select
import shutil
import socket
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:
    import awnix_audio_fix as _audio_fix
except Exception:
    _audio_fix = None

try:
    import awnix_hello_neural as _neural
except Exception:
    _neural = None

PROTOCOL_VERSION = 1

DEFAULT_OPTIONS: Dict[str, Any] = {
    "require_phrase": False,
}

DEFAULT_POLICIES: Dict[str, str] = {
    "swaylock": "face_or_voice",
    "hyprlock": "face_or_voice",
    "greetd": "face_or_voice",
    "sddm": "face_or_voice",
    "gdm-password": "face_or_voice",
    "login": "face_or_voice",
    "sudo": "face_and_voice",
    "sudo-i": "face_and_voice",
    "polkit-1": "face_and_voice",
}

VALID_POLICIES = frozenset({"face_or_voice", "face_and_voice", "face_only", "voice_only", "disabled"})
SYSTEM_SOCKET_PATH = "/run/aither-hello/aither-hello.sock"
STT_LOCAL_URL = "http://127.0.0.1:10004/v1/audio/transcriptions"
DEFAULT_PAM_SO_PATH = "/var/lib/aither-hello/pam_aither_hello.so"


def default_user_socket_path(uid: Optional[int] = None) -> str:
    if uid is None:
        xdg = os.environ.get("XDG_RUNTIME_DIR")
        if xdg:
            return str(Path(xdg) / "aither-hello.sock")
        uid = os.getuid()
    return f"/run/user/{uid}/aither-hello.sock"


def resolve_client_socket(explicit: Optional[str] = None, user: Optional[str] = None) -> str:
    if explicit:
        return explicit
    env_sock = os.environ.get("AITHER_HELLO_SOCKET")
    if env_sock:
        return env_sock
    if Path(SYSTEM_SOCKET_PATH).exists():
        return SYSTEM_SOCKET_PATH
    target_uid = os.getuid()
    if user:
        try:
            target_uid = pwd.getpwnam(user).pw_uid
        except KeyError:
            pass
    cand = default_user_socket_path(target_uid)
    if Path(cand).exists():
        return cand
    return default_user_socket_path()


def default_storage_dir() -> Path:
    return Path.home() / ".config/awnix/aither-hello"


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _l2_normalize(vec: Sequence[float]) -> Optional[List[float]]:
    if not vec:
        return None
    norm = math.sqrt(sum(float(x) * float(x) for x in vec))
    if norm < 1e-9 or math.isnan(norm) or math.isinf(norm):
        return None
    return [round(float(x) / norm, 6) for x in vec]


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return -1.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        fx = float(x)
        fy = float(y)
        dot += fx * fy
        na += fx * fx
        nb += fy * fy
    denom = math.sqrt(na * nb)
    if denom < 1e-12:
        return -1.0
    return max(-1.0, min(1.0, dot / denom))


@dataclasses.dataclass
class AitherHelloConfig:
    socket_path: str = ""
    storage_dir: str = ""
    face_threshold: float = 0.78
    voice_threshold: float = 0.78
    neural_face_threshold: float = 0.42
    neural_voice_threshold: float = 0.52
    liveness_threshold: float = 0.55
    max_failures: int = 5
    lockout_seconds: float = 60.0
    verify_timeout_ms: int = 4500
    require_phrase: bool = False
    default_phrase: str = "aither unlock"
    camera_device: str = ""
    audio_target: str = "@DEFAULT_AUDIO_SOURCE@"
    stt_url: str = STT_LOCAL_URL
    allow_system_mode_socket: bool = False
    models_dir: str = ""

    def __post_init__(self) -> None:
        if not self.socket_path:
            self.socket_path = default_user_socket_path()
        if not self.storage_dir:
            self.storage_dir = str(default_storage_dir())


def _neural_status(models_dir: Optional[Path] = None) -> Dict[str, Any]:
    if _neural is not None:
        try:
            return _neural.model_status(models_dir)
        except Exception:
            pass
    return {
        "ok": True,
        "ready": False,
        "face_ready": False,
        "voice_ready": False,
        "runtime_available": False,
        "runtime_mode": "unavailable",
        "runtime_python": "",
        "onnxruntime_version": "",
        "device": "cpu",
        "models_dir": str(models_dir) if models_dir else str(Path.home() / ".local/share/aither-hello/models"),
        "face_backend": "hog_fallback",
        "voice_backend": "spectral_fallback",
        "backend_label": "Fallback (HOG + Spectral)",
        "models": {},
        "missing": ["face_detector", "face_recognizer", "speaker_verifier"],
        "total_size_mb": 0.0,
    }


class StoreIntegrityError(RuntimeError):
    """Raised when HMAC-SHA256 verification fails on the local biometric store."""


class EmbeddingStore:
    """HMAC-SHA256 integrity-verified, mode-0600 local embedding-only store."""

    def __init__(self, storage_dir: str | Path) -> None:
        self.dir = Path(storage_dir)
        self.key_path = self.dir / "store.key"
        self.data_path = self.dir / "store.json"
        self._lock = threading.RLock()
        self._ensure_dir()

    def _ensure_dir(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.dir, 0o700)
        except OSError:
            pass

    def _get_or_create_key(self) -> bytes:
        self._ensure_dir()
        if self.key_path.is_file():
            raw = self.key_path.read_text(encoding="utf-8").strip()
            return bytes.fromhex(raw)
        key = secrets.token_bytes(32)
        tmp = self.dir / f".store.key.{os.getpid()}.tmp"
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (key.hex() + "\n").encode("ascii"))
        finally:
            os.close(fd)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.key_path)
        return key

    @staticmethod
    def _canonical_bytes(payload: Dict[str, Any]) -> bytes:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def _sign(self, payload: Dict[str, Any]) -> str:
        key = self._get_or_create_key()
        return hmac.new(key, self._canonical_bytes(payload), hashlib.sha256).hexdigest()

    def _empty_payload(self) -> Dict[str, Any]:
        return {"schema": 1, "users": {}}

    def load(self) -> Dict[str, Any]:
        with self._lock:
            if not self.data_path.is_file():
                return self._empty_payload()
            try:
                envelope = json.loads(self.data_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise StoreIntegrityError(f"corrupt_store_json: {exc}") from exc
            if not isinstance(envelope, dict) or "payload" not in envelope or "hmac" not in envelope:
                raise StoreIntegrityError("missing_hmac_envelope")
            payload = envelope["payload"]
            got_mac = str(envelope["hmac"])
            if not isinstance(payload, dict):
                raise StoreIntegrityError("invalid_payload_type")
            expected_mac = self._sign(payload)
            if not hmac.compare_digest(got_mac, expected_mac):
                raise StoreIntegrityError("hmac_mismatch")
            payload.setdefault("schema", 1)
            payload.setdefault("users", {})
            return payload

    def save(self, payload: Dict[str, Any]) -> None:
        with self._lock:
            self._ensure_dir()
            mac = self._sign(payload)
            envelope = {"version": 1, "hmac": mac, "payload": payload}
            raw = (json.dumps(envelope, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
            tmp = self.dir / f".store.json.{os.getpid()}.{threading.get_ident()}.tmp"
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, raw)
            finally:
                os.close(fd)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.data_path)

    def _user_entry(self, payload: Dict[str, Any], user: str) -> Dict[str, Any]:
        users = payload.setdefault("users", {})
        entry = users.setdefault(
            user,
            {
                "face": [],
                "voice": [],
                "policies": dict(DEFAULT_POLICIES),
                "options": dict(DEFAULT_OPTIONS),
            },
        )
        entry.setdefault("face", [])
        entry.setdefault("voice", [])
        pols = entry.setdefault("policies", {})
        for svc, default_pol in DEFAULT_POLICIES.items():
            pols.setdefault(svc, default_pol)
        opts = entry.setdefault("options", {})
        for opt_k, opt_v in DEFAULT_OPTIONS.items():
            opts.setdefault(opt_k, opt_v)
        return entry

    def add_template(
        self,
        user: str,
        modality: str,
        embedding: Sequence[float],
        *,
        label: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if modality not in ("face", "voice"):
            raise ValueError(f"unsupported modality: {modality}")
        normed = _l2_normalize(embedding)
        if normed is None:
            raise ValueError("embedding has zero norm or invalid values")
        with self._lock:
            payload = self.load()
            entry = self._user_entry(payload, user)
            rec = {
                "id": f"{modality}_{secrets.token_hex(6)}",
                "label": (label or f"{modality}-{len(entry[modality]) + 1}").strip()[:48],
                "embedding": normed,
                "dim": len(normed),
                "created_at": _utc_now(),
                "meta": dict(meta or {}),
            }
            entry[modality].append(rec)
            # Keep bounded to 10 templates per modality
            if len(entry[modality]) > 10:
                entry[modality] = entry[modality][-10:]
            self.save(payload)
            return {k: v for k, v in rec.items() if k != "embedding"}

    def get_templates(self, user: str, modality: str) -> List[Dict[str, Any]]:
        with self._lock:
            payload = self.load()
            entry = payload.get("users", {}).get(user)
            if not isinstance(entry, dict):
                return []
            items = entry.get(modality) or []
            return [dict(x) for x in items if isinstance(x, dict) and isinstance(x.get("embedding"), list)]

    def remove_templates(self, user: str, modality: str, template_id: Optional[str] = None) -> int:
        with self._lock:
            payload = self.load()
            entry = payload.get("users", {}).get(user)
            if not isinstance(entry, dict):
                return 0
            modalities = ("face", "voice") if modality == "all" else (modality,)
            removed = 0
            for mod in modalities:
                if mod not in ("face", "voice"):
                    continue
                cur = entry.get(mod) or []
                if template_id:
                    kept = [x for x in cur if x.get("id") != template_id]
                    removed += len(cur) - len(kept)
                    entry[mod] = kept
                else:
                    removed += len(cur)
                    entry[mod] = []
            self.save(payload)
            return removed

    def get_policies(self, user: str) -> Dict[str, str]:
        with self._lock:
            payload = self.load()
            merged = dict(DEFAULT_POLICIES)
            entry = payload.get("users", {}).get(user)
            if isinstance(entry, dict) and isinstance(entry.get("policies"), dict):
                for k, v in entry["policies"].items():
                    if isinstance(v, str) and v in VALID_POLICIES:
                        merged[str(k)] = v
            return merged

    def get_policy(self, user: str, service: str) -> str:
        pols = self.get_policies(user)
        return pols.get(service, DEFAULT_POLICIES.get(service, "face_or_voice"))

    def set_policy(self, user: str, service: str, policy: str) -> Dict[str, str]:
        if policy not in VALID_POLICIES:
            raise ValueError(f"invalid policy '{policy}'; expected one of {sorted(VALID_POLICIES)}")
        svc = (service or "").strip()
        if not svc:
            raise ValueError("service must be non-empty")
        with self._lock:
            payload = self.load()
            entry = self._user_entry(payload, user)
            entry["policies"][svc] = policy
            self.save(payload)
            return dict(entry["policies"])

    def get_options(self, user: str) -> Dict[str, Any]:
        with self._lock:
            payload = self.load()
            merged = dict(DEFAULT_OPTIONS)
            entry = payload.get("users", {}).get(user)
            if isinstance(entry, dict) and isinstance(entry.get("options"), dict):
                for k, v in entry["options"].items():
                    if k == "require_phrase":
                        merged["require_phrase"] = bool(v)
                    elif k == "default_phrase" and isinstance(v, str):
                        merged["default_phrase"] = v
            return merged

    def get_option(self, user: str, key: str, default: Any = None) -> Any:
        opts = self.get_options(user)
        return opts.get(key, default)

    def set_option(self, user: str, key: str, value: Any) -> Dict[str, Any]:
        k = (key or "").strip()
        if k == "require_phrase":
            if isinstance(value, bool):
                coerced: Any = value
            elif isinstance(value, (int, float)):
                coerced = bool(value)
            else:
                coerced = str(value).strip().lower() in ("1", "true", "yes", "on")
        elif k == "default_phrase":
            coerced = str(value or "").strip()[:80]
        else:
            raise ValueError(f"unsupported option '{k}'; expected 'require_phrase' or 'default_phrase'")
        with self._lock:
            payload = self.load()
            entry = self._user_entry(payload, user)
            entry["options"][k] = coerced
            self.save(payload)
            return self.get_options(user)

    def user_summary(self, user: str) -> Dict[str, Any]:
        with self._lock:
            payload = self.load()
            entry = payload.get("users", {}).get(user) or {}
            faces = [
                {k: v for k, v in x.items() if k != "embedding"}
                for x in (entry.get("face") or [])
                if isinstance(x, dict)
            ]
            voices = [
                {k: v for k, v in x.items() if k != "embedding"}
                for x in (entry.get("voice") or [])
                if isinstance(x, dict)
            ]
            opts = self.get_options(user)
            return {
                "user": user,
                "face_count": len(faces),
                "voice_count": len(voices),
                "enrolled": bool(faces or voices),
                "face_templates": faces,
                "voice_templates": voices,
                "policies": self.get_policies(user),
                "options": opts,
                "require_phrase": bool(opts.get("require_phrase", False)),
            }


@dataclasses.dataclass
class FaceSample:
    embedding: List[float]
    liveness: float
    is_ir: bool = False
    device: str = ""
    sharpness: float = 0.0
    motion: float = 0.0
    error: str = ""
    backend: str = "hog_fallback"
    face_bbox: Optional[List[float]] = None
    latency_ms: float = 0.0


@dataclasses.dataclass
class VoiceSample:
    embedding: List[float]
    has_speech: bool = True
    rms: float = 0.0
    transcript: str = ""
    muted: bool = False
    error: str = ""
    backend: str = "spectral_fallback"
    latency_ms: float = 0.0


def discover_v4l2_cameras() -> List[Dict[str, Any]]:
    """Discover capture-capable V4L2 camera nodes, preferring IR cameras first."""
    cams: List[Dict[str, Any]] = []
    sys_v4l = Path("/sys/class/video4linux")
    if not sys_v4l.is_dir():
        return cams
    for node_dir in sorted(sys_v4l.iterdir(), key=lambda p: p.name):
        dev = f"/dev/{node_dir.name}"
        if not Path(dev).exists():
            continue
        name = ""
        try:
            name = (node_dir / "name").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            name = node_dir.name
        # Filter out V4L2 metadata-only companion nodes when v4l2-ctl is available
        is_capture = True
        if shutil.which("v4l2-ctl"):
            try:
                proc = subprocess.run(
                    ["v4l2-ctl", "-d", dev, "--info"],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    stdin=subprocess.DEVNULL,
                )
                if proc.returncode == 0:
                    caps_part = proc.stdout.split("Device Caps", 1)[-1]
                    if "Video Capture" not in caps_part:
                        is_capture = False
            except Exception:
                pass
        if not is_capture:
            continue
        low = name.lower()
        is_ir = any(tok in low for tok in (" ir", "ir ", "infrared", "hello", "depth"))
        cams.append({"device": dev, "name": name or dev, "is_ir": is_ir})
    cams.sort(key=lambda c: (0 if c["is_ir"] else 1, c["device"]))
    return cams


def _split_mjpeg_frames(blob: bytes) -> List[bytes]:
    frames: List[bytes] = []
    pos = 0
    while True:
        start = blob.find(b"\xff\xd8", pos)
        if start < 0:
            break
        end = blob.find(b"\xff\xd9", start + 2)
        if end < 0:
            break
        frames.append(blob[start : end + 2])
        pos = end + 2
    return frames


def _awxr_token() -> str:
    for cand in (
        Path.home() / ".config/awnix/xr-token",
        Path.home() / ".config/awxr/xr-token",
    ):
        if cand.is_file():
            try:
                tok = cand.read_text(encoding="utf-8", errors="ignore").strip()
                if tok:
                    return tok
            except OSError:
                pass
    return ""


def fetch_awxr_preview_frames(
    *,
    count: int = 3,
    spacing_s: float = 0.11,
    timeout_s: float = 2.5,
    base_url: str = "http://127.0.0.1:9455",
) -> Tuple[List[bytes], Optional[str]]:
    """Fetch live JPEG frames from running `awxr :9455` so Hand Cam never blocks Aither Hello."""
    tok = _awxr_token()
    headers: Dict[str, str] = {}
    if tok:
        headers["X-Aither-XR-Token"] = tok
    frames: List[bytes] = []
    deadline = time.monotonic() + max(0.8, timeout_s)
    url = f"{base_url.rstrip('/')}/api/xr/cam/preview.jpg"
    for idx in range(max(1, count)):
        rem = max(0.25, deadline - time.monotonic())
        if rem <= 0.05:
            break
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=min(1.2, rem)) as resp:
                raw = resp.read(2_000_000)
                if raw and raw.startswith(b"\xff\xd8"):
                    frames.append(raw)
        except Exception as exc:
            if not frames:
                return [], str(exc)
            break
        if idx + 1 < count:
            time.sleep(min(spacing_s, max(0.02, deadline - time.monotonic())))
    return frames, (None if frames else "awxr_no_frames")


def extract_face_embedding_and_liveness(
    jpeg_frames: Sequence[bytes],
    *,
    is_ir: bool = False,
    device: str = "",
    use_neural: bool = True,
    models_dir: Optional[Path] = None,
) -> FaceSample:
    """Compute a 128-dim face embedding & anti-spoof liveness score (ONNX SFace with HOG fallback)."""
    if not jpeg_frames:
        return FaceSample(embedding=[], liveness=0.0, is_ir=is_ir, device=device, error="no_frames")

    if use_neural and _neural is not None:
        try:
            nres = _neural.extract_neural_face(
                jpeg_frames,
                is_ir=is_ir,
                device=device,
                models_dir=models_dir,
            )
        except Exception:
            nres = None
        if nres is not None:
            return FaceSample(
                embedding=list(nres.get("embedding") or []),
                liveness=float(nres.get("liveness") or 0.0),
                is_ir=is_ir,
                device=device,
                sharpness=float(nres.get("sharpness") or 0.0),
                motion=float(nres.get("motion") or 0.0),
                error=str(nres.get("error") or ""),
                backend=str(nres.get("backend") or "onnx_sface"),
                face_bbox=nres.get("face_bbox"),
                latency_ms=float(nres.get("latency_ms") or 0.0),
            )

    t0 = time.perf_counter()
    try:
        import numpy as np
        from PIL import Image
    except ImportError as exc:
        return FaceSample(embedding=[], liveness=0.0, is_ir=is_ir, device=device, error=f"missing_dep:{exc}", backend="hog_fallback")

    decoded: List[Any] = []
    full_stds: List[float] = []
    color_stds: List[float] = []
    for raw in jpeg_frames[:5]:
        try:
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            w, h = img.size
            full_arr = np.asarray(img.resize((64, 64)), dtype=np.float32) / 255.0
            full_gray = 0.299 * full_arr[:, :, 0] + 0.587 * full_arr[:, :, 1] + 0.114 * full_arr[:, :, 2]
            full_stds.append(float(np.std(full_gray)))
            # Balanced portrait ROI (handles wide 16:9 laptop webcams & dim rooms cleanly)
            cx0 = int(w * 0.15)
            cy0 = int(h * 0.08)
            cx1 = int(w * 0.85)
            cy1 = int(h * 0.92)
            roi = img.crop((cx0, cy0, max(cx0 + 16, cx1), max(cy0 + 16, cy1))).resize((64, 64))
            rgb = np.asarray(roi, dtype=np.float32) / 255.0
            gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
            decoded.append(gray)
            chroma = np.std(rgb[:, :, 0] - rgb[:, :, 2]) + np.std(rgb[:, :, 1] - rgb[:, :, 2])
            color_stds.append(float(chroma))
        except Exception:
            continue

    if not decoded:
        return FaceSample(embedding=[], liveness=0.0, is_ir=is_ir, device=device, error="decode_failed")

    mid = decoded[len(decoded) // 2]
    brightness = float(np.mean(mid))
    contrast = float(np.std(mid))
    scene_std = max(contrast, max(full_stds) if full_stds else 0.0)
    if brightness < 0.015 or scene_std < 0.012:
        return FaceSample(embedding=[], liveness=0.05, is_ir=is_ir, device=device, error="frame_too_dark_or_occluded")

    # Local illumination normalization (reduces lighting sensitivity)
    norm_img = (mid - brightness) / (contrast + 1e-5)

    # 4x4 spatial grid x 8 orientation bins (HOG-like) = 128 dims
    gx = np.zeros_like(norm_img)
    gy = np.zeros_like(norm_img)
    gx[:, 1:-1] = norm_img[:, 2:] - norm_img[:, :-2]
    gy[1:-1, :] = norm_img[2:, :] - norm_img[:-2, :]
    mag = np.sqrt(gx * gx + gy * gy)
    ang = (np.arctan2(gy, gx) + math.pi) / (2.0 * math.pi)  # [0, 1]

    feats: List[float] = []
    cell = 16  # 64 / 4
    for r in range(4):
        for c in range(4):
            sub_m = mag[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
            sub_a = ang[r * cell : (r + 1) * cell, c * cell : (c + 1) * cell]
            bins = np.clip((sub_a * 8.0).astype(np.int32), 0, 7)
            hist = np.zeros(8, dtype=np.float32)
            for bi in range(8):
                hist[bi] = float(np.sum(sub_m[bins == bi]))
            hnorm = float(np.linalg.norm(hist)) + 1e-5
            hist /= hnorm
            feats.extend(float(x) for x in hist)

    emb = _l2_normalize(feats)
    if emb is None:
        return FaceSample(embedding=[], liveness=0.0, is_ir=is_ir, device=device, error="empty_embedding")

    # Anti-spoof liveness heuristics: sharpness + micro-motion + dynamic contrast + IR bonus
    lap = (
        -4.0 * mid[1:-1, 1:-1]
        + mid[:-2, 1:-1]
        + mid[2:, 1:-1]
        + mid[1:-1, :-2]
        + mid[1:-1, 2:]
    )
    sharpness = float(np.var(lap))
    motion = 0.0
    if len(decoded) >= 2:
        diffs = [float(np.mean(np.abs(decoded[i + 1] - decoded[i]))) for i in range(len(decoded) - 1)]
        motion = max(diffs)

    sharp_score = min(1.0, sharpness / 0.0012)
    # Live human webcam has natural micro-motion (~0.0008..0.18); completely static 0.0 suggests frozen spoof
    motion_score = 0.92 if (0.0008 <= motion <= 0.18) else (0.30 if motion < 0.0008 else 0.65)
    contrast_score = min(1.0, scene_std / 0.10)
    chroma_score = 1.0 if is_ir else min(1.0, (sum(color_stds) / max(1, len(color_stds))) / 0.05)
    liveness = 0.30 * sharp_score + 0.40 * motion_score + 0.20 * contrast_score + 0.10 * chroma_score
    if is_ir:
        liveness = min(1.0, liveness + 0.15)
    return FaceSample(
        embedding=emb,
        liveness=round(max(0.0, min(1.0, liveness)), 4),
        is_ir=is_ir,
        device=device,
        sharpness=round(sharpness, 6),
        motion=round(motion, 6),
        backend="hog_fallback",
        latency_ms=round((time.perf_counter() - t0) * 1000.0, 2),
    )


class V4L2VisionBackend:
    """Live V4L2 camera capture backend with seamless `awxr :9455` frame sharing (zero disk writes)."""

    def __init__(
        self,
        preferred_device: str = "",
        awxr_url: str = "http://127.0.0.1:9455",
        *,
        models_dir: Optional[Path] = None,
    ) -> None:
        self.preferred_device = preferred_device
        self.awxr_url = awxr_url
        self.models_dir = models_dir

    def capture(self, timeout_s: float = 3.5) -> FaceSample:
        cams = discover_v4l2_cameras()
        if self.preferred_device:
            chosen = next((c for c in cams if c["device"] == self.preferred_device), None)
            if chosen is None and Path(self.preferred_device).exists():
                chosen = {"device": self.preferred_device, "name": self.preferred_device, "is_ir": False}
        else:
            chosen = cams[0] if cams else None

        # If awxr Hand Cam is actively streaming on :9455, read live preview frames directly
        # so Aither Hello works seamlessly without hitting V4L2 `Device or resource busy`.
        if self.awxr_url:
            awxr_frames, _ = fetch_awxr_preview_frames(count=3, spacing_s=0.11, timeout_s=min(2.0, timeout_s), base_url=self.awxr_url)
            if awxr_frames:
                dev_label = f"awxr:{chosen['device']}" if chosen else "awxr:/dev/video0"
                return extract_face_embedding_and_liveness(
                    awxr_frames,
                    is_ir=bool(chosen and chosen.get("is_ir")),
                    device=dev_label,
                    models_dir=self.models_dir,
                )

        if chosen is None:
            return FaceSample(embedding=[], liveness=0.0, error="no_camera_found")
        if not shutil.which("ffmpeg"):
            return FaceSample(embedding=[], liveness=0.0, device=chosen["device"], error="ffmpeg_not_installed")
        dev = chosen["device"]
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "v4l2",
            "-video_size",
            "640x480",
            "-i",
            dev,
            "-frames:v",
            "3",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-q:v",
            "5",
            "-",
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=max(1.5, timeout_s),
                stdin=subprocess.DEVNULL,
            )
            if proc.returncode != 0 or not proc.stdout:
                err = proc.stderr.decode("utf-8", errors="replace").strip()[:160]
                return FaceSample(embedding=[], liveness=0.0, is_ir=chosen["is_ir"], device=dev, error=err or "capture_failed")
            frames = _split_mjpeg_frames(proc.stdout)
            return extract_face_embedding_and_liveness(frames, is_ir=chosen["is_ir"], device=dev, models_dir=self.models_dir)
        except subprocess.TimeoutExpired:
            return FaceSample(embedding=[], liveness=0.0, is_ir=chosen["is_ir"], device=dev, error="camera_timeout")
        except OSError as exc:
            return FaceSample(embedding=[], liveness=0.0, is_ir=chosen["is_ir"], device=dev, error=str(exc))


class MockVisionBackend:
    """Deterministic vision backend for automated tests and C-PAM E2E verification."""

    def __init__(self, provider: Callable[[float], FaceSample]) -> None:
        self.provider = provider

    def capture(self, timeout_s: float = 3.5) -> FaceSample:
        return self.provider(timeout_s)


class VisionEngine:
    def __init__(self, *, backend: Any = None, preferred_device: str = "", models_dir: Optional[Path] = None) -> None:
        self.backend = (
            backend
            if backend is not None
            else V4L2VisionBackend(preferred_device=preferred_device, models_dir=models_dir)
        )

    def capture(self, timeout_s: float = 3.5) -> FaceSample:
        return self.backend.capture(timeout_s)


def extract_voice_embedding(raw_pcm: bytes, *, sample_rate: int = 16000) -> Tuple[Optional[List[float]], bool, float]:
    """Compute 64-dim L2-normalized log-spectral mean+std voiceprint from 16kHz mono s16le PCM."""
    if raw_pcm.startswith(b"RIFF") and len(raw_pcm) > 44:
        idx = raw_pcm.find(b"data")
        if 0 < idx < 128:
            raw_pcm = raw_pcm[idx + 8 :]
    n_even = len(raw_pcm) - (len(raw_pcm) % 2)
    if n_even < sample_rate // 2:
        return None, False, 0.0

    try:
        import numpy as np

        sig = np.frombuffer(raw_pcm[:n_even], dtype="<i2").astype(np.float64) / 32768.0
        sig = sig - float(np.mean(sig))
        total_rms = float(np.sqrt(np.mean(sig * sig)))
        win = 512
        hop = 256
        frames = []
        for i in range(0, max(0, sig.size - win), hop):
            seg = sig[i : i + win]
            if float(np.sqrt(np.mean(seg * seg))) >= 0.004:
                frames.append(seg)
        if len(frames) < 4:
            return None, False, round(total_rms, 6)
        hann = np.hanning(win)
        freqs = np.fft.rfftfreq(win, d=1.0 / sample_rate)
        edges = np.geomspace(80.0, 6800.0, 33)
        band_masks = [(freqs >= lo) & (freqs < hi) for lo, hi in zip(edges[:-1], edges[1:])]
        frame_vecs = []
        for seg in frames[:240]:
            spec = np.abs(np.fft.rfft(seg * hann)) ** 2
            bv = [math.log10(max(float(np.mean(spec[m])) if np.any(m) else 1e-12, 1e-12)) for m in band_masks]
            frame_vecs.append(bv)
        mat = np.array(frame_vecs, dtype=np.float64)
        mean_v = np.mean(mat, axis=0)
        std_v = np.std(mat, axis=0)
        mean_v = mean_v - float(np.mean(mean_v))
        feat = np.concatenate([mean_v, std_v])
        emb = _l2_normalize(feat.tolist())
        return emb, True, round(total_rms, 6)
    except ImportError:
        # Pure-stdlib Goertzel fallback (zero third-party deps)
        n = n_even // 2
        samples = struct.unpack(f"<{n}h", raw_pcm[:n_even])
        mean = sum(samples) / n
        sq = sum((x - mean) ** 2 for x in samples)
        total_rms = math.sqrt(sq / n) / 32768.0
        win = 256
        hop = 256
        voiced: List[List[float]] = []
        inv = 1.0 / 32768.0
        for i in range(0, max(0, n - win), hop):
            seg = [(samples[i + k] - mean) * inv for k in range(win)]
            rms = math.sqrt(sum(v * v for v in seg) / win)
            if rms >= 0.004:
                voiced.append(seg)
                if len(voiced) >= 48:
                    break
        if len(voiced) < 4:
            return None, False, round(total_rms, 6)
        hann = [0.5 - 0.5 * math.cos(2.0 * math.pi * k / (win - 1)) for k in range(win)]
        ratio = (6800.0 / 80.0) ** (1.0 / 31.0)
        freqs = [80.0 * (ratio ** b) for b in range(32)]
        coeffs = [2.0 * math.cos(2.0 * math.pi * f / sample_rate) for f in freqs]
        per_frame: List[List[float]] = []
        for seg in voiced:
            wseg = [seg[k] * hann[k] for k in range(win)]
            row = []
            for coeff in coeffs:
                s1 = 0.0
                s2 = 0.0
                for x in wseg:
                    s0 = x + coeff * s1 - s2
                    s2 = s1
                    s1 = s0
                p = s2 * s2 + s1 * s1 - coeff * s1 * s2
                row.append(math.log10(max(p, 1e-12)))
            per_frame.append(row)
        nf = len(per_frame)
        means = [sum(r[b] for r in per_frame) / nf for b in range(32)]
        stds = [math.sqrt(sum((r[b] - means[b]) ** 2 for r in per_frame) / nf) for b in range(32)]
        mm = sum(means) / 32.0
        means = [x - mm for x in means]
        emb = _l2_normalize(means + stds)
        return emb, True, round(total_rms, 6)


def _pcm_to_wav_bytes(raw_pcm: bytes, sample_rate: int = 16000) -> bytes:
    data_len = len(raw_pcm)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_len,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_len,
    )
    return header + raw_pcm


def _transcribe_local_stt(raw_pcm: bytes, stt_url: str = STT_LOCAL_URL, timeout_s: float = 2.5) -> str:
    if not stt_url or not raw_pcm:
        return ""
    wav_bytes = _pcm_to_wav_bytes(raw_pcm, sample_rate=16000)
    boundary = f"----AitherHello{secrets.token_hex(8)}"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="clip.wav"\r\n'
        f"Content-Type: audio/wav\r\n\r\n"
    ).encode("utf-8") + wav_bytes + (
        f"\r\n--{boundary}\r\n"
        f'Content-Disposition: form-data; name="model"\r\n\r\nwhisper-1\r\n'
        f"--{boundary}--\r\n"
    ).encode("utf-8")
    req = urllib.request.Request(
        stt_url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            doc = json.loads(resp.read().decode("utf-8", errors="replace"))
            return str(doc.get("text") or "").strip()
    except Exception:
        return ""


def phrase_matches(expected: str, transcript: str) -> bool:
    exp_tokens = [t for t in "".join(c if c.isalnum() else " " for c in (expected or "").lower()).split() if t]
    if not exp_tokens:
        return True
    got_tokens = set(t for t in "".join(c if c.isalnum() else " " for c in (transcript or "").lower()).split() if t)
    if not got_tokens:
        return False
    hits = sum(1 for t in exp_tokens if t in got_tokens)
    return (hits / len(exp_tokens)) >= 0.5


class PipeWireVoiceBackend:
    """Live PipeWire 16kHz mono voiceprint capture backend (RAM-only, ONNX WeSpeaker + spectral fallback)."""

    def __init__(
        self,
        audio_target: str = "@DEFAULT_AUDIO_SOURCE@",
        stt_url: str = STT_LOCAL_URL,
        use_stt: bool = True,
        *,
        models_dir: Optional[Path] = None,
    ) -> None:
        self.audio_target = audio_target
        self.stt_url = stt_url
        self.use_stt = use_stt
        self.models_dir = models_dir

    def _extract_from_pcm(self, raw: bytes, sample_rate: int = 16000) -> VoiceSample:
        nres: Optional[Dict[str, Any]] = None
        if _neural is not None:
            try:
                nres = _neural.extract_neural_voice(raw, sample_rate=sample_rate, models_dir=self.models_dir)
            except Exception:
                nres = None
        if nres is not None:
            has_speech = bool(nres.get("has_speech"))
            rms = float(nres.get("rms") or 0.0)
            emb = list(nres.get("embedding") or [])
            backend = str(nres.get("backend") or "onnx_wespeaker")
            latency_ms = float(nres.get("latency_ms") or 0.0)
            nerr = str(nres.get("error") or "")
            transcript = _transcribe_local_stt(raw, stt_url=self.stt_url, timeout_s=1.8) if (self.use_stt and has_speech) else ""
            if not emb or not has_speech:
                return VoiceSample(
                    embedding=[],
                    has_speech=False,
                    rms=rms,
                    transcript=transcript,
                    error=nerr or "no_speech_detected",
                    backend=backend,
                    latency_ms=latency_ms,
                )
            return VoiceSample(
                embedding=emb,
                has_speech=True,
                rms=rms,
                transcript=transcript,
                backend=backend,
                latency_ms=latency_ms,
            )

        t0 = time.perf_counter()
        emb, has_speech, rms = extract_voice_embedding(raw, sample_rate=sample_rate)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        transcript = _transcribe_local_stt(raw, stt_url=self.stt_url, timeout_s=1.8) if (self.use_stt and has_speech) else ""
        if emb is None or not has_speech:
            return VoiceSample(
                embedding=[],
                has_speech=False,
                rms=rms,
                transcript=transcript,
                error="no_speech_detected",
                backend="spectral_fallback",
                latency_ms=latency_ms,
            )
        return VoiceSample(
            embedding=emb,
            has_speech=True,
            rms=rms,
            transcript=transcript,
            backend="spectral_fallback",
            latency_ms=latency_ms,
        )

    def capture(self, timeout_s: float = 3.0) -> VoiceSample:
        if _audio_fix is not None:
            _, muted = _audio_fix.wpctl_get_volume(self.audio_target)
            if muted:
                return VoiceSample(embedding=[], has_speech=False, rms=0.0, muted=True, error="mic_muted")
            dur = max(1.2, min(4.0, timeout_s - 0.5))
            raw, err = _audio_fix.capture_pcm_bytes(self.audio_target, duration_s=dur, rate=16000, channels=1)
        else:
            raw, err = b"", "audio_fix_unavailable"
        if err or not raw:
            return VoiceSample(embedding=[], has_speech=False, rms=0.0, error=err or "empty_audio")
        return self._extract_from_pcm(raw, sample_rate=16000)


class MockVoiceBackend:
    """Deterministic voice backend for unit & C-PAM E2E tests."""

    def __init__(self, provider: Callable[[float], VoiceSample]) -> None:
        self.provider = provider

    def capture(self, timeout_s: float = 3.0) -> VoiceSample:
        return self.provider(timeout_s)


class VoiceEngine:
    def __init__(
        self,
        *,
        backend: Any = None,
        audio_target: str = "@DEFAULT_AUDIO_SOURCE@",
        stt_url: str = STT_LOCAL_URL,
        models_dir: Optional[Path] = None,
    ) -> None:
        self.backend = (
            backend
            if backend is not None
            else PipeWireVoiceBackend(audio_target=audio_target, stt_url=stt_url, models_dir=models_dir)
        )

    def capture(self, timeout_s: float = 3.0) -> VoiceSample:
        return self.backend.capture(timeout_s)


class LockoutTracker:
    """Per-user consecutive failure lockout tracker."""

    def __init__(self, max_failures: int = 5, lockout_seconds: float = 60.0) -> None:
        self.max_failures = max(1, int(max_failures))
        self.lockout_seconds = max(5.0, float(lockout_seconds))
        self._failures: Dict[str, int] = {}
        self._locked_until: Dict[str, float] = {}
        self._lock = threading.Lock()

    def is_locked(self, user: str) -> Tuple[bool, float]:
        with self._lock:
            until = self._locked_until.get(user, 0.0)
            rem = until - time.monotonic()
            if rem > 0:
                return True, round(rem, 1)
            if until > 0:
                self._locked_until.pop(user, None)
                self._failures.pop(user, None)
            return False, 0.0

    def record_success(self, user: str) -> None:
        with self._lock:
            self._failures.pop(user, None)
            self._locked_until.pop(user, None)

    def record_failure(self, user: str) -> Tuple[int, bool]:
        with self._lock:
            cnt = self._failures.get(user, 0) + 1
            self._failures[user] = cnt
            if cnt >= self.max_failures:
                self._locked_until[user] = time.monotonic() + self.lockout_seconds
                return cnt, True
            return cnt, False


class FusionEngine:
    """Multimodal Face + Voice verification policy engine."""

    def __init__(
        self,
        cfg: AitherHelloConfig,
        store: EmbeddingStore,
        vision: VisionEngine,
        voice: VoiceEngine,
        lockout: Optional[LockoutTracker] = None,
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.vision = vision
        self.voice = voice
        self.lockout = lockout or LockoutTracker(cfg.max_failures, cfg.lockout_seconds)

    @staticmethod
    def _select_compatible_templates(
        templates: Sequence[Dict[str, Any]],
        sample_backend: str,
        sample_dim: int,
    ) -> List[Dict[str, Any]]:
        same_dim = [t for t in templates if len(t.get("embedding") or ()) == sample_dim]
        if not same_dim:
            return []
        exact = [t for t in same_dim if (t.get("meta") or {}).get("backend") == sample_backend]
        if exact:
            return exact
        # Allow untagged templates (legacy or test mocks), never mix explicitly different backends
        return [
            t
            for t in same_dim
            if not (t.get("meta") or {}).get("backend") or (t.get("meta") or {}).get("backend") == sample_backend
        ]

    def _eval_face(self, templates: Sequence[Dict[str, Any]], timeout_s: float) -> Dict[str, Any]:
        if not templates:
            return {"attempted": False, "enrolled": False, "passed": False, "score": 0.0, "liveness": 0.0, "reason": "not_enrolled"}
        sample = self.vision.capture(timeout_s)
        if sample.error or not sample.embedding:
            return {
                "attempted": True,
                "enrolled": True,
                "passed": False,
                "score": 0.0,
                "liveness": float(sample.liveness),
                "is_ir": bool(sample.is_ir),
                "backend": sample.backend,
                "latency_ms": round(float(sample.latency_ms), 2),
                "reason": sample.error or "capture_empty",
            }
        compat = self._select_compatible_templates(templates, sample.backend, len(sample.embedding))
        if not compat:
            return {
                "attempted": True,
                "enrolled": True,
                "passed": False,
                "score": 0.0,
                "liveness": round(float(sample.liveness), 4),
                "is_ir": bool(sample.is_ir),
                "backend": sample.backend,
                "latency_ms": round(float(sample.latency_ms), 2),
                "reason": f"template_backend_mismatch:{sample.backend}",
            }
        best_sim = max(cosine_similarity(sample.embedding, t["embedding"]) for t in compat)
        thresh = self.cfg.neural_face_threshold if sample.backend.startswith("onnx_") else self.cfg.face_threshold
        liveness_ok = float(sample.liveness) >= self.cfg.liveness_threshold
        score_ok = best_sim >= thresh
        passed = bool(liveness_ok and score_ok)
        reason = "ok" if passed else ("liveness_spoof_rejected" if not liveness_ok else "face_mismatch")
        res: Dict[str, Any] = {
            "attempted": True,
            "enrolled": True,
            "passed": passed,
            "score": round(best_sim, 4),
            "threshold": thresh,
            "liveness": round(float(sample.liveness), 4),
            "is_ir": bool(sample.is_ir),
            "backend": sample.backend,
            "latency_ms": round(float(sample.latency_ms), 2),
            "reason": reason,
        }
        if sample.face_bbox is not None:
            res["face_bbox"] = sample.face_bbox
        return res

    def _eval_voice(
        self,
        templates: Sequence[Dict[str, Any]],
        timeout_s: float,
        *,
        require_phrase: Optional[bool] = None,
    ) -> Dict[str, Any]:
        if not templates:
            return {"attempted": False, "enrolled": False, "passed": False, "score": 0.0, "reason": "not_enrolled"}
        sample = self.voice.capture(timeout_s)
        if sample.muted:
            return {"attempted": True, "enrolled": True, "passed": False, "score": 0.0, "backend": sample.backend, "reason": "mic_muted"}
        if sample.error or not sample.embedding or not sample.has_speech:
            return {
                "attempted": True,
                "enrolled": True,
                "passed": False,
                "score": 0.0,
                "rms": float(sample.rms),
                "backend": sample.backend,
                "latency_ms": round(float(sample.latency_ms), 2),
                "reason": sample.error or "no_speech",
            }
        compat = self._select_compatible_templates(templates, sample.backend, len(sample.embedding))
        if not compat:
            return {
                "attempted": True,
                "enrolled": True,
                "passed": False,
                "score": 0.0,
                "rms": round(float(sample.rms), 5),
                "backend": sample.backend,
                "latency_ms": round(float(sample.latency_ms), 2),
                "reason": f"template_backend_mismatch:{sample.backend}",
            }
        best_sim = -1.0
        best_tmpl: Optional[Dict[str, Any]] = None
        for t in compat:
            sim = cosine_similarity(sample.embedding, t["embedding"])
            if sim > best_sim:
                best_sim = sim
                best_tmpl = t
        expected_phrase = str((best_tmpl or {}).get("meta", {}).get("phrase") or "")
        req_phrase = bool(self.cfg.require_phrase) if require_phrase is None else bool(require_phrase)
        phrase_ok = True
        if req_phrase and expected_phrase:
            phrase_ok = phrase_matches(expected_phrase, sample.transcript)
        thresh = self.cfg.neural_voice_threshold if sample.backend.startswith("onnx_") else self.cfg.voice_threshold
        score_ok = best_sim >= thresh
        passed = bool(score_ok and phrase_ok)
        reason = "ok" if passed else ("phrase_mismatch" if not phrase_ok else "voice_mismatch")
        return {
            "attempted": True,
            "enrolled": True,
            "passed": passed,
            "score": round(best_sim, 4),
            "threshold": thresh,
            "rms": round(float(sample.rms), 5),
            "transcript": sample.transcript,
            "phrase_ok": phrase_ok,
            "require_phrase": req_phrase,
            "backend": sample.backend,
            "latency_ms": round(float(sample.latency_ms), 2),
            "reason": reason,
        }

    def verify(self, user: str, service: str, *, timeout_ms: Optional[int] = None) -> Dict[str, Any]:
        t0 = time.monotonic()
        timeout_s = max(1.0, (timeout_ms or self.cfg.verify_timeout_ms) / 1000.0)
        try:
            policy = self.store.get_policy(user, service)
            face_tmpls = self.store.get_templates(user, "face")
            voice_tmpls = self.store.get_templates(user, "voice")
            user_require_phrase = bool(self.cfg.require_phrase or self.store.get_option(user, "require_phrase", False))
        except StoreIntegrityError as exc:
            return {
                "ok": False,
                "decision": "deny",
                "reason": f"store_tampered:{exc}",
                "policy": "error",
                "service": service,
                "user": user,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }

        if policy == "disabled":
            return {
                "ok": True,
                "decision": "disabled",
                "reason": "policy_disabled",
                "policy": policy,
                "service": service,
                "user": user,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }

        # Check enrollment sufficiency BEFORE trying sensors (instant PAM_IGNORE for unenrolled users)
        if policy == "face_only" and not face_tmpls:
            return {"ok": True, "decision": "not_enrolled", "reason": "face_not_enrolled", "policy": policy, "service": service, "user": user, "elapsed_ms": int((time.monotonic() - t0) * 1000)}
        if policy == "voice_only" and not voice_tmpls:
            return {"ok": True, "decision": "not_enrolled", "reason": "voice_not_enrolled", "policy": policy, "service": service, "user": user, "elapsed_ms": int((time.monotonic() - t0) * 1000)}
        if policy == "face_or_voice" and not face_tmpls and not voice_tmpls:
            return {"ok": True, "decision": "not_enrolled", "reason": "no_templates_enrolled", "policy": policy, "service": service, "user": user, "elapsed_ms": int((time.monotonic() - t0) * 1000)}
        if policy == "face_and_voice" and (not face_tmpls or not voice_tmpls):
            return {"ok": True, "decision": "not_enrolled", "reason": "mfa_requires_face_and_voice", "policy": policy, "service": service, "user": user, "elapsed_ms": int((time.monotonic() - t0) * 1000)}

        locked, rem_s = self.lockout.is_locked(user)
        if locked:
            return {
                "ok": False,
                "decision": "deny",
                "reason": f"locked_out({rem_s:.0f}s)",
                "policy": policy,
                "service": service,
                "user": user,
                "elapsed_ms": int((time.monotonic() - t0) * 1000),
            }

        face_res: Dict[str, Any] = {"attempted": False, "enrolled": bool(face_tmpls), "passed": False}
        voice_res: Dict[str, Any] = {"attempted": False, "enrolled": bool(voice_tmpls), "passed": False}
        allowed = False
        reason = "verification_failed"

        if policy == "face_only":
            face_res = self._eval_face(face_tmpls, timeout_s)
            allowed = face_res["passed"]
            reason = "face_ok" if allowed else str(face_res.get("reason") or "face_failed")
        elif policy == "voice_only":
            voice_res = self._eval_voice(voice_tmpls, timeout_s, require_phrase=user_require_phrase)
            allowed = voice_res["passed"]
            reason = "voice_ok" if allowed else str(voice_res.get("reason") or "voice_failed")
        elif policy == "face_or_voice":
            if face_tmpls:
                face_res = self._eval_face(face_tmpls, min(timeout_s, 2.5))
                if face_res["passed"]:
                    allowed = True
                    reason = "face_ok"
            if not allowed and voice_tmpls:
                rem = max(1.0, timeout_s - (time.monotonic() - t0))
                voice_res = self._eval_voice(voice_tmpls, rem, require_phrase=user_require_phrase)
                if voice_res["passed"]:
                    allowed = True
                    reason = "voice_ok"
            if not allowed:
                reason = f"face:{face_res.get('reason', 'skip')},voice:{voice_res.get('reason', 'skip')}"
        elif policy == "face_and_voice":
            face_res = self._eval_face(face_tmpls, min(timeout_s * 0.5, 2.5))
            if not face_res["passed"]:
                allowed = False
                reason = f"face_required_failed:{face_res.get('reason')}"
            else:
                rem = max(1.0, timeout_s - (time.monotonic() - t0))
                voice_res = self._eval_voice(voice_tmpls, rem, require_phrase=user_require_phrase)
                allowed = bool(face_res["passed"] and voice_res["passed"])
                reason = "face_and_voice_ok" if allowed else f"voice_required_failed:{voice_res.get('reason')}"

        if allowed:
            self.lockout.record_success(user)
            decision = "allow"
        else:
            self.lockout.record_failure(user)
            decision = "deny"

        return {
            "ok": True,
            "decision": decision,
            "reason": reason,
            "policy": policy,
            "service": service,
            "user": user,
            "face": face_res,
            "voice": voice_res,
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        }


def _get_peer_uid(conn: socket.socket) -> Optional[int]:
    if not hasattr(socket, "SO_PEERCRED"):
        return None
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        return int(uid)
    except OSError:
        return None


class AitherHelloDaemon:
    """NDJSON Unix-domain socket daemon for Aither Hello biometric login & Hearth UI."""

    def __init__(
        self,
        cfg: AitherHelloConfig,
        *,
        store: Optional[EmbeddingStore] = None,
        vision: Optional[VisionEngine] = None,
        voice: Optional[VoiceEngine] = None,
    ) -> None:
        self.cfg = cfg
        self._models_dir: Optional[Path] = Path(cfg.models_dir) if cfg.models_dir else None
        self.store = store or EmbeddingStore(cfg.storage_dir)
        self.vision = vision or VisionEngine(preferred_device=cfg.camera_device, models_dir=self._models_dir)
        self.voice = voice or VoiceEngine(audio_target=cfg.audio_target, stt_url=cfg.stt_url, models_dir=self._models_dir)
        self.lockout = LockoutTracker(cfg.max_failures, cfg.lockout_seconds)
        self.fusion = FusionEngine(cfg, self.store, self.vision, self.voice, self.lockout)
        self._stop_evt = threading.Event()
        self._ready_evt = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._daemon_uid = os.getuid()

    def _is_peer_authorized(self, peer_uid: Optional[int], target_user: str) -> bool:
        if peer_uid is None:
            return True
        if peer_uid == 0 or peer_uid == self._daemon_uid:
            return True
        try:
            return pwd.getpwnam(target_user).pw_uid == peer_uid
        except KeyError:
            return False

    def handle_request(self, req: Dict[str, Any], *, peer_uid: Optional[int] = None) -> Dict[str, Any]:
        op = str(req.get("op") or "").strip().lower()
        if op == "ping":
            return {
                "ok": True,
                "protocol": PROTOCOL_VERSION,
                "service": "aither-hellod",
                "socket": self.cfg.socket_path,
                "ts": _utc_now(),
            }

        user = str(req.get("user") or "").strip()
        if not user:
            try:
                user = pwd.getpwuid(self._daemon_uid).pw_name
            except KeyError:
                user = os.environ.get("USER", "root")

        if not self._is_peer_authorized(peer_uid, user):
            return {"ok": False, "decision": "deny", "reason": "permission_denied", "user": user}

        if op == "models_status":
            return _neural_status(self._models_dir)

        if op == "models_ensure":
            if _neural is None:
                st = _neural_status(self._models_dir)
                st["ok"] = False
                st["errors"] = {"module": "awnix_hello_neural_unavailable"}
                return st
            return _neural.ensure_models(download=bool(req.get("download", True)), models_dir=self._models_dir)

        if op == "status":
            try:
                summary = self.store.user_summary(user)
            except StoreIntegrityError as exc:
                return {"ok": False, "error": f"store_tampered:{exc}", "user": user}
            locked, rem_s = self.lockout.is_locked(user)
            nst = _neural_status(self._models_dir)
            effective_req_phrase = bool(self.cfg.require_phrase or summary.get("require_phrase", False))
            summary["require_phrase"] = effective_req_phrase
            return {
                "ok": True,
                "protocol": PROTOCOL_VERSION,
                "socket": self.cfg.socket_path,
                "locked": locked,
                "lockout_remaining_s": rem_s,
                "cameras": discover_v4l2_cameras(),
                "pam_so_installed": Path(DEFAULT_PAM_SO_PATH).is_file(),
                "neural": nst,
                "face_backend": nst["face_backend"],
                "voice_backend": nst["voice_backend"],
                **summary,
            }

        if op == "doctor":
            cams = discover_v4l2_cameras()
            audio_ok = False
            mic_muted = False
            if _audio_fix is not None:
                _, mic_muted = _audio_fix.wpctl_get_volume(self.cfg.audio_target)
                audio_ok = True
            nst = _neural_status(self._models_dir)
            try:
                req_phrase = bool(self.cfg.require_phrase or self.store.get_option(user, "require_phrase", False))
            except StoreIntegrityError:
                req_phrase = bool(self.cfg.require_phrase)
            return {
                "ok": True,
                "user": user,
                "socket": self.cfg.socket_path,
                "cameras": cams,
                "has_camera": bool(cams),
                "has_ir_camera": any(c["is_ir"] for c in cams),
                "ffmpeg_available": bool(shutil.which("ffmpeg")),
                "pipewire_available": bool(shutil.which("wpctl") and (shutil.which("pw-cat") or shutil.which("pw-record"))),
                "mic_muted": mic_muted,
                "audio_ready": audio_ok and not mic_muted,
                "pam_so_path": DEFAULT_PAM_SO_PATH,
                "pam_so_installed": Path(DEFAULT_PAM_SO_PATH).is_file(),
                "storage_dir": str(self.store.dir),
                "neural": nst,
                "face_backend": nst["face_backend"],
                "voice_backend": nst["voice_backend"],
                "require_phrase": req_phrase,
            }

        if op == "verify":
            service = str(req.get("service") or "swaylock").strip()
            timeout_ms = int(req.get("timeout_ms") or self.cfg.verify_timeout_ms)
            return self.fusion.verify(user, service, timeout_ms=timeout_ms)

        if op == "enroll":
            modality = str(req.get("modality") or "").strip().lower()
            label = str(req.get("label") or "").strip()
            phrase = str(req.get("phrase") or "").strip()
            timeout_s = max(1.5, int(req.get("timeout_ms") or 5500) / 1000.0)
            if modality == "face":
                sample = self.vision.capture(timeout_s)
                if sample.error or not sample.embedding:
                    return {
                        "ok": False,
                        "error": sample.error or "face_capture_failed",
                        "liveness": sample.liveness,
                        "backend": sample.backend,
                        "latency_ms": sample.latency_ms,
                    }
                if sample.liveness < self.cfg.liveness_threshold:
                    return {
                        "ok": False,
                        "error": "liveness_too_low",
                        "liveness": sample.liveness,
                        "backend": sample.backend,
                        "latency_ms": sample.latency_ms,
                    }
                meta: Dict[str, Any] = {
                    "is_ir": sample.is_ir,
                    "device": sample.device,
                    "liveness": sample.liveness,
                    "backend": sample.backend,
                }
                if sample.face_bbox is not None:
                    meta["face_bbox"] = sample.face_bbox
                rec = self.store.add_template(
                    user,
                    "face",
                    sample.embedding,
                    label=label or ("ir-face" if sample.is_ir else "webcam-face"),
                    meta=meta,
                )
                return {
                    "ok": True,
                    "modality": "face",
                    "template": rec,
                    "liveness": sample.liveness,
                    "backend": sample.backend,
                    "latency_ms": sample.latency_ms,
                }
            if modality == "voice":
                sample = self.voice.capture(timeout_s)
                if sample.muted:
                    return {"ok": False, "error": "mic_muted", "backend": sample.backend}
                if sample.error or not sample.embedding or not sample.has_speech:
                    return {
                        "ok": False,
                        "error": sample.error or "no_speech_detected",
                        "rms": sample.rms,
                        "backend": sample.backend,
                        "latency_ms": sample.latency_ms,
                    }
                rec = self.store.add_template(
                    user,
                    "voice",
                    sample.embedding,
                    label=label or "voiceprint",
                    meta={
                        "phrase": phrase or self.cfg.default_phrase,
                        "rms": sample.rms,
                        "transcript": sample.transcript,
                        "backend": sample.backend,
                    },
                )
                return {
                    "ok": True,
                    "modality": "voice",
                    "template": rec,
                    "rms": sample.rms,
                    "transcript": sample.transcript,
                    "backend": sample.backend,
                    "latency_ms": sample.latency_ms,
                }
            return {"ok": False, "error": f"unsupported_modality:{modality}"}

        if op == "remove":
            modality = str(req.get("modality") or "all").strip().lower()
            tid = req.get("id")
            removed = self.store.remove_templates(user, modality, str(tid) if tid else None)
            return {"ok": True, "user": user, "modality": modality, "removed": removed}

        if op == "policy_set":
            service = str(req.get("service") or "").strip()
            policy = str(req.get("policy") or "").strip()
            try:
                policies = self.store.set_policy(user, service, policy)
                return {"ok": True, "user": user, "service": service, "policy": policy, "policies": policies}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}

        if op in ("option_set", "set_option"):
            key = str(req.get("key") or "").strip()
            if not key and "require_phrase" in req:
                key = "require_phrase"
                val = req.get("require_phrase")
            elif not key and "default_phrase" in req:
                key = "default_phrase"
                val = req.get("default_phrase")
            else:
                val = req.get("value")
            try:
                opts = self.store.set_option(user, key, val)
                return {
                    "ok": True,
                    "user": user,
                    "key": key,
                    "options": opts,
                    "require_phrase": bool(opts.get("require_phrase", False)),
                }
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}

        if op in ("option_get", "get_options"):
            try:
                opts = self.store.get_options(user)
                return {
                    "ok": True,
                    "user": user,
                    "options": opts,
                    "require_phrase": bool(self.cfg.require_phrase or opts.get("require_phrase", False)),
                }
            except StoreIntegrityError as exc:
                return {"ok": False, "error": f"store_tampered:{exc}", "user": user}

        return {"ok": False, "error": f"unknown_op:{op}"}

    def _serve_client(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(6.0)
            peer_uid = _get_peer_uid(conn)
            buf = bytearray()
            while len(buf) < 65536:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf.extend(chunk)
                if b"\n" in chunk:
                    break
            line = bytes(buf).split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
            if not line:
                return
            try:
                req = json.loads(line)
                if not isinstance(req, dict):
                    resp = {"ok": False, "error": "invalid_json_object"}
                else:
                    resp = self.handle_request(req, peer_uid=peer_uid)
            except json.JSONDecodeError as exc:
                resp = {"ok": False, "error": f"json_decode_error:{exc}"}
            out = (json.dumps(resp, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
            conn.sendall(out)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def serve_forever(self) -> None:
        sock_path = Path(self.cfg.socket_path)
        sock_path.parent.mkdir(parents=True, exist_ok=True)
        if sock_path.exists():
            try:
                sock_path.unlink()
            except OSError:
                pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        mode = 0o666 if self.cfg.allow_system_mode_socket else 0o660
        try:
            os.chmod(sock_path, mode)
        except OSError:
            pass
        srv.listen(32)
        srv.setblocking(False)
        self._sock = srv
        self._ready_evt.set()
        try:
            while not self._stop_evt.is_set():
                r, _, _ = select.select([srv], [], [], 0.15)
                if not r:
                    continue
                try:
                    conn, _ = srv.accept()
                except OSError:
                    continue
                threading.Thread(target=self._serve_client, args=(conn,), daemon=True).start()
        finally:
            try:
                srv.close()
            except OSError:
                pass
            try:
                if sock_path.exists():
                    sock_path.unlink()
            except OSError:
                pass
            self._sock = None

    def wait_until_ready(self, timeout: float = 5.0) -> bool:
        return self._ready_evt.wait(timeout=timeout)

    def stop(self) -> None:
        self._stop_evt.set()


class DaemonClient:
    """Client for talking NDJSON over Unix domain socket to `aither-hellod`."""

    def __init__(self, socket_path: Optional[str] = None, *, timeout_s: float = 8.0) -> None:
        self.socket_path = socket_path or resolve_client_socket()
        self.timeout_s = float(timeout_s)

    def request(self, payload: Dict[str, Any], *, timeout_s: Optional[float] = None) -> Dict[str, Any]:
        sock_path = self.socket_path
        if not sock_path or not Path(sock_path).exists():
            return {"ok": False, "decision": "unavailable", "error": f"daemon_socket_missing:{sock_path}"}
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout_s or self.timeout_s)
        try:
            s.connect(sock_path)
            raw = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
            s.sendall(raw)
            buf = bytearray()
            while len(buf) < 131072:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf.extend(chunk)
                if b"\n" in chunk:
                    break
            line = bytes(buf).split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
            if not line:
                return {"ok": False, "decision": "unavailable", "error": "empty_daemon_response"}
            return json.loads(line)
        except Exception as exc:
            return {"ok": False, "decision": "unavailable", "error": str(exc)}
        finally:
            try:
                s.close()
            except OSError:
                pass

    def ping(self) -> Dict[str, Any]:
        return self.request({"op": "ping"}, timeout_s=1.2)

    def status(self, user: Optional[str] = None) -> Dict[str, Any]:
        req: Dict[str, Any] = {"op": "status"}
        if user:
            req["user"] = user
        return self.request(req, timeout_s=2.0)

    def enroll(self, user: str, modality: str, label: str = "", phrase: str = "", timeout_ms: int = 6000) -> Dict[str, Any]:
        return self.request(
            {"op": "enroll", "user": user, "modality": modality, "label": label, "phrase": phrase, "timeout_ms": timeout_ms},
            timeout_s=max(4.0, timeout_ms / 1000.0 + 2.5),
        )

    def verify(self, user: str, service: str = "swaylock", timeout_ms: int = 4500) -> Dict[str, Any]:
        return self.request(
            {"op": "verify", "user": user, "service": service, "timeout_ms": timeout_ms},
            timeout_s=max(3.0, timeout_ms / 1000.0 + 2.0),
        )

    def remove(self, user: str, modality: str = "all", template_id: Optional[str] = None) -> Dict[str, Any]:
        req: Dict[str, Any] = {"op": "remove", "user": user, "modality": modality}
        if template_id:
            req["id"] = template_id
        return self.request(req, timeout_s=2.5)

    def policy_set(self, user: str, service: str, policy: str) -> Dict[str, Any]:
        return self.request({"op": "policy_set", "user": user, "service": service, "policy": policy}, timeout_s=2.5)

    def set_option(self, user: str, key: str, value: Any) -> Dict[str, Any]:
        return self.request({"op": "option_set", "user": user, "key": key, "value": value}, timeout_s=2.5)

    def get_options(self, user: str) -> Dict[str, Any]:
        return self.request({"op": "option_get", "user": user}, timeout_s=2.0)

    def models_status(self) -> Dict[str, Any]:
        return self.request({"op": "models_status"}, timeout_s=3.0)

    def models_ensure(self, download: bool = True) -> Dict[str, Any]:
        return self.request({"op": "models_ensure", "download": bool(download)}, timeout_s=120.0)

    def doctor(self, user: Optional[str] = None) -> Dict[str, Any]:
        req: Dict[str, Any] = {"op": "doctor"}
        if user:
            req["user"] = user
        return self.request(req, timeout_s=3.0)
