#!/usr/bin/env python3
"""awnix_vision_predict — awpredict Visual Surprise WorldModel + awvision Resident VLM Sensor.

Detects meaningful changes on webcam (/dev/video0) and Wayland screen (grim) using a
lightweight online latent transition predictor conforming to ``awpredict.contracts.WorldModel``,
and escalates ONLY high-surprise changes (or explicit interactive looks) to the live resident
multimodal vision model (``aitherzeal-35b-dgx`` on AitherMesh Spark :8124, PNG native).

Privacy & hardware invariants (hard-enforced):
  * Zero pixels on disk or in logs — every frame lives strictly in RAM bytes and is overwritten
    in place or discarded immediately after encoding/inference.
  * Sensitive windows (Bitwarden, 1Password, KeePass, pinentry, Incognito, etc.) are redacted
    BEFORE screen capture ever runs.
  * Yields immediately to external video calls (PipeWire Video/Source state=running) and closes
    the camera device on idle/lock/DND so the hardware privacy LED turns off.
  * Respects ``AWVISION_SIGHT=0`` global kill switch and ``~/.config/awnix/vision-sense.json``.
"""
from __future__ import annotations

import base64
import collections
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple

os.environ.setdefault("MALLOC_ARENA_MAX", "2")

try:
    import numpy as np

    _NP_OK = True
except Exception:
    np = None  # type: ignore[assignment]
    _NP_OK = False

try:
    from PIL import Image

    _PIL_OK = True
except Exception:
    Image = None  # type: ignore[assignment]
    _PIL_OK = False


KILL_ENV = "AWVISION_SIGHT"
CONFIG_PATH = Path.home() / ".config/awnix/vision-sense.json"
AWVISION_CONFIG_PATH = Path.home() / ".config/awvision/config.json"
CHECKPOINT_PATH = Path.home() / ".local/state/awnix/vision-worldmodel.json"

DEFAULT_VISION_CANDIDATES: Tuple[Tuple[str, str], ...] = (
    ("http://127.0.0.1:10000/v1/chat/completions", "aitherzeal-35b-local"),
)

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": True,
    "camera_watch_enabled": True,
    "camera_on_demand_enabled": True,
    "screen_watch_enabled": True,
    "screen_on_demand_enabled": True,
    "camera_device": "/dev/video0",
    "camera_fps": 1.5,
    "screen_poll_s": 3.0,
    "camera_poll_s": 1.0,
    "idle_camera_sleep_s": 120.0,
    "surprise_threshold": 2.4,
    "min_raw_surprise": 0.09,
    "min_tile_delta": 0.18,
    "min_look_floor_s": 10.0,
    "endpoint": "",
    "model": "",
}

SENSITIVE_WINDOW_RE = re.compile(
    r"(?i)(1password|bitwarden|keepass|lastpass|dashlane|enpass|proton\s*pass|"
    r"gnome-keyring|kwallet|pinentry|polkit|password|passphrase|secret\s*vault|"
    r"incognito|private\s*browsing|authy|authenticator|banking|chase\.com|fidelity)"
)


def is_sensitive_window(active_app: str = "", active_title: str = "") -> bool:
    return bool(SENSITIVE_WINDOW_RE.search(f"{active_app or ''} {active_title or ''}"))


def sight_killed(env: Optional[Dict[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return str(e.get(KILL_ENV, "")).strip().lower() in ("0", "off", "false", "no")


def load_vision_config(path: Optional[Path] = None) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    p = path or CONFIG_PATH
    try:
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                cfg.update(raw)
    except Exception:
        pass
    if sight_killed():
        cfg["enabled"] = False
    return cfg


def save_vision_config(updates: Dict[str, Any], path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or CONFIG_PATH
    cfg = load_vision_config(p)
    for k, v in (updates or {}).items():
        if k in DEFAULT_CONFIG:
            cfg[k] = v
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.parent / f".{p.name}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)
    return cfg


def _load_awvision_config() -> Dict[str, str]:
    try:
        if AWVISION_CONFIG_PATH.is_file():
            d = json.loads(AWVISION_CONFIG_PATH.read_text(encoding="utf-8", errors="replace"))
            if isinstance(d, dict):
                return {k: str(v) for k, v in d.items() if k in ("endpoint", "model") and v}
    except Exception:
        pass
    return {}


def _normalize_completions_url(raw: str) -> str:
    u = (raw or "").strip().rstrip("/")
    if not u:
        return ""
    if u.endswith("/v1/chat/completions"):
        return u
    if u.endswith("/v1"):
        return u + "/chat/completions"
    return u + "/v1/chat/completions"


_LOCAL_HEALTH_CACHE: Dict[str, Any] = {"ts": 0.0, "has_vision": False, "model": ""}


def _probe_local_vision_health(timeout: float = 0.6) -> Tuple[bool, str]:
    """Fast cached probe of local 127.0.0.1:10000/health for resident mmproj vision."""
    if os.environ.get("AITHER_TEST_OFFLINE") == "1":
        return (False, "")
    now = time.monotonic()
    if (now - float(_LOCAL_HEALTH_CACHE.get("ts") or 0.0)) < 15.0:
        return (bool(_LOCAL_HEALTH_CACHE["has_vision"]), str(_LOCAL_HEALTH_CACHE["model"]))
    has_vis = False
    model = ""
    try:
        with urllib.request.urlopen("http://127.0.0.1:10000/health", timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8", errors="replace"))
        if isinstance(d, dict):
            ef = (d.get("scheduler") or {}).get("engine_features") or {}
            has_vis = bool(d.get("vision") or d.get("mmproj") or d.get("mmproj_ready") or ef.get("vision_ready"))
            model = str(d.get("model") or "").strip()
    except Exception:
        pass
    _LOCAL_HEALTH_CACHE.update({"ts": now, "has_vision": has_vis, "model": model})
    return (has_vis, model)


def _is_isolated_temp_home(home_dir: Path) -> bool:
    """Return True iff `home_dir` resides under the system temp directory (e.g. pytest `tmp_path`)."""
    try:
        resolved = str(home_dir.resolve())
    except OSError:
        resolved = os.path.abspath(str(home_dir))
    for root_raw in (tempfile.gettempdir(), "/tmp"):
        if not root_raw:
            continue
        try:
            root = str(Path(root_raw).resolve())
        except OSError:
            root = os.path.abspath(root_raw)
        if resolved == root or resolved.startswith(root + os.sep):
            return True
    return False


def _should_read_host_mesh_files(
    home: Optional[Path] = None,
    allow_host_mesh_files: Optional[bool] = None,
) -> bool:
    """Avoid leaking ambient host `~/.config/awnix/mesh.env` / `~/.aither/mesh.json` during offline tests."""
    if home is not None:
        return True
    if allow_host_mesh_files is not None:
        return bool(allow_host_mesh_files)
    if os.environ.get("AITHER_TEST_OFFLINE") == "1" or "PYTEST_CURRENT_TEST" in os.environ:
        return _is_isolated_temp_home(Path.home())
    return True


def resolve_vision_endpoints(
    cfg: Optional[Dict[str, Any]] = None,
    *,
    home: Optional[Path] = None,
    allow_host_mesh_files: Optional[bool] = None,
) -> List[Tuple[str, str]]:
    """Return ordered list of (chat_completions_url, model_id) candidates — LOCAL :10000 FIRST."""
    out: List[Tuple[str, str]] = []
    seen: set[str] = set()

    def _add(url: str, model: str) -> None:
        norm = _normalize_completions_url(url)
        if not norm or norm in seen:
            return
        seen.add(norm)
        out.append((norm, (model or "aitherzeal-35b-5070").strip()))

    # 1. Explicit env / user config overrides first
    env_url = os.environ.get("AWVISION_URL", "").strip()
    env_model = os.environ.get("AWVISION_MODEL", "").strip()
    if env_url:
        _add(env_url, env_model or "aitherzeal-35b-5070")

    c = cfg if cfg is not None else load_vision_config()
    if c.get("endpoint"):
        _add(str(c["endpoint"]), str(c.get("model") or env_model or "aitherzeal-35b-5070"))

    # 2. Local GPU resident mmproj on 127.0.0.1:10000 ALWAYS preferred over mesh when available!
    local_vis, local_model = _probe_local_vision_health()
    if local_vis:
        _add("http://127.0.0.1:10000", local_model or "aitherzeal-35b-5070")

    # 3. ~/.config/awvision/config.json
    awv = _load_awvision_config()
    if awv.get("endpoint"):
        _add(awv["endpoint"], awv.get("model") or env_model or "aitherzeal-35b-dgx")

    # 4. Ordered defaults (local :10000 if vision-capable, then user-configured mesh fallbacks)
    for url, model in DEFAULT_VISION_CANDIDATES:
        if "127.0.0.1:10000" in url and not local_vis:
            continue
        _add(url, model)

    for raw_fb in (os.environ.get("AWVISION_FALLBACK_URLS") or "").split(","):
        if raw_fb.strip():
            _add(raw_fb.strip(), env_model or "aitherzeal-35b")

    target_home = Path(home) if home is not None else Path.home()
    read_mesh_files = _should_read_host_mesh_files(home=home, allow_host_mesh_files=allow_host_mesh_files)

    if read_mesh_files:
        mesh_cfg = target_home / ".aither" / "mesh.json"
        if mesh_cfg.is_file():
            try:
                doc = json.loads(mesh_cfg.read_text(encoding="utf-8", errors="replace"))
                if isinstance(doc, dict):
                    for raw_ep in doc.get("vision_endpoints") or []:
                        if isinstance(raw_ep, str) and raw_ep.strip():
                            _add(raw_ep.strip(), env_model or "aitherzeal-35b")
                    for peer in doc.get("peers") or []:
                        if isinstance(peer, dict) and str(peer.get("role") or "").lower() == "vision" and peer.get("url"):
                            _add(str(peer["url"]), str(peer.get("model") or env_model or "aitherzeal-35b"))
            except Exception:
                pass

    spark_host = ""
    gpu_host = ""
    if read_mesh_files:
        try:
            from awnix_mesh_config import load_mesh_config
            mc = load_mesh_config(home=target_home)
            spark_host = str(mc.get("spark_host") or "").strip()
            gpu_host = str(mc.get("gpu_host") or "").strip()
        except Exception:
            spark_host = os.environ.get("AWNIX_SPARK_HOST", "").strip()
            gpu_host = os.environ.get("AWNIX_5090_HOST", "").strip()
    else:
        spark_host = os.environ.get("AWNIX_SPARK_HOST", "").strip()
        gpu_host = os.environ.get("AWNIX_5090_HOST", "").strip()

    if spark_host:
        _add(f"http://{spark_host}:8124/v1/chat/completions", "aitherzeal-35b-dgx")
    if gpu_host:
        _add(f"http://{gpu_host}:8126/v1/chat/completions", "aitherzeal-35b")
    return out


# ── Pure-RAM Image Feature Extraction & PNG Conversion ───────────────────────


@dataclass
class FrameFeatures:
    """Compact privacy-safe representation of a frame (no reversible pixels)."""

    latent: List[float]       # normalized spatial luminance + edge + chroma vector (dim=384)
    grid16: List[float]       # 16x16 grayscale [0..1] for localized 4x4 tile delta
    dhash: int                # 64-bit difference hash
    sha256: str               # frame digest for deduplication/audit
    width: int = 0
    height: int = 0


def frame_bytes_to_png(raw_bytes: bytes, *, max_side: int = 512) -> bytes:
    """Decode JPEG/PNG bytes in RAM and re-encode as compact RGB PNG (Spark mmproj native)."""
    if not raw_bytes:
        return b""
    if not _PIL_OK:
        # If already PNG, pass through directly
        return raw_bytes if raw_bytes[:8] == b"\x89PNG\r\n\x1a\n" else raw_bytes
    with Image.open(io.BytesIO(raw_bytes)) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        longest = max(w, h)
        if longest > max_side and max_side > 0:
            scale = float(max_side) / float(longest)
            nw = max(32, int(round(w * scale)))
            nh = max(32, int(round(h * scale)))
            rgb = rgb.resize((nw, nh), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        rgb.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


def extract_frame_features(raw_bytes: bytes) -> Optional[FrameFeatures]:
    """Extract spatial latent vector (384-d), 16x16 grid, and 64-bit dhash in RAM."""
    if not raw_bytes:
        return None
    digest = hashlib.sha256(raw_bytes).hexdigest()[:24]
    if not _PIL_OK:
        # Pure-stdlib deterministic byte-bucket fallback when PIL is unavailable
        buckets = [0.0] * 384
        step = max(1, len(raw_bytes) // 384)
        for i in range(384):
            idx = min(len(raw_bytes) - 1, i * step)
            buckets[i] = raw_bytes[idx] / 255.0
        norm = math.sqrt(sum(v * v for v in buckets)) or 1.0
        lat = [v / norm for v in buckets]
        return FrameFeatures(latent=lat, grid16=buckets[:256], dhash=int(digest[:16], 16), sha256=digest)

    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            w, h = im.size
            gray16 = list(im.convert("L").resize((16, 16), Image.Resampling.BILINEAR).getdata())
            g16 = [p / 255.0 for p in gray16]

            # 64-bit dhash on 9x8 grayscale
            dh_px = list(im.convert("L").resize((9, 8), Image.Resampling.BILINEAR).getdata())
            bits = 0
            for r in range(8):
                base = r * 9
                for c in range(8):
                    bits = (bits << 1) | (1 if dh_px[base + c] > dh_px[base + c + 1] else 0)

            # 8x8 local gradient/edge energy (catches hands, fingers, popups cleanly)
            edges64: List[float] = []
            for r in range(8):
                for c in range(8):
                    r0, c0 = r * 2, c * 2
                    p00 = g16[r0 * 16 + c0]
                    p01 = g16[r0 * 16 + min(15, c0 + 1)]
                    p10 = g16[min(15, r0 + 1) * 16 + c0]
                    p11 = g16[min(15, r0 + 1) * 16 + min(15, c0 + 1)]
                    gx = abs(p01 - p00) + abs(p11 - p10)
                    gy = abs(p10 - p00) + abs(p11 - p01)
                    edges64.append(min(1.0, (gx + gy) * 1.25))

            # 8x8 chroma contrast (R-B + G-mean) so colored alerts / skin tones register
            rgb8 = list(im.convert("RGB").resize((8, 8), Image.Resampling.BILINEAR).getdata())
            chroma64: List[float] = []
            for r_v, g_v, b_v in rgb8:
                chroma64.append(((r_v - b_v) / 255.0) * 0.5 + 0.5)

            vec = g16 + edges64 + chroma64  # 256 + 64 + 64 = 384
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            lat = [v / norm for v in vec]
            return FrameFeatures(latent=lat, grid16=g16, dhash=bits, sha256=digest, width=w, height=h)
    except Exception:
        return None


def max_tile_delta(a: Sequence[float], b: Sequence[float]) -> float:
    """Maximum mean absolute difference across 16 spatial 4x4 tiles (0..1)."""
    if len(a) != 256 or len(b) != 256:
        return 1.0
    worst = 0.0
    for tr in range(4):
        for tc in range(4):
            acc = 0.0
            for dr in range(4):
                row = (tr * 4 + dr) * 16 + tc * 4
                for dc in range(4):
                    acc += abs(a[row + dc] - b[row + dc])
            tile_mean = acc / 16.0
            if tile_mean > worst:
                worst = tile_mean
    return worst


def hamming64(a: int, b: int) -> int:
    return bin((a ^ b) & ((1 << 64) - 1)).count("1")


def should_look_paced(
    since_last_look_s: float,
    last_latency_s: float,
    *,
    floor_s: float = 6.0,
) -> bool:
    """awvision latency pacing: never call VLM faster than max(floor, 2x last_latency)."""
    return since_last_look_s >= max(float(floor_s), 2.0 * max(0.0, float(last_latency_s)))


# ── awpredict.contracts.WorldModel Conformant Visual Surprise Engine ─────────


@dataclass
class _ActionDynamics:
    """Per-action lightweight diagonal residual predictor + adaptive surprise EMA."""

    dim: int
    mean_z: List[float]
    diag_w: List[float]
    bias: List[float]
    err_ema: float = 0.03
    err_var_ema: float = 0.0004
    steps: int = 0


class VisualSurpriseWorldModel:
    """Online visual transition world model conforming to ``awpredict.contracts.WorldModel``.

    Predicts ``z_{t+1}`` from ``(z_t, action)`` in compact 384-d visual latent space and
    measures calibrated prediction error (``surprise`` + adaptive z-score) to flag novel
    visual/screen transitions without calling a VLM on static frames.
    """

    def __init__(self, latent_dim: int = 384, lr: float = 0.08, max_buffer: int = 256) -> None:
        self.ok: bool = True
        self.dim: int = int(latent_dim)
        self.lr: float = float(lr)
        self._lock = threading.Lock()
        self._dynamics: Dict[str, _ActionDynamics] = {}
        self._buffer: Deque[Tuple[List[float], str, List[float]]] = collections.deque(maxlen=max_buffer)

    def _get_dyn(self, action: Any) -> _ActionDynamics:
        key = str(action or "idle")
        dyn = self._dynamics.get(key)
        if dyn is None:
            dyn = _ActionDynamics(
                dim=self.dim,
                mean_z=[0.0] * self.dim,
                diag_w=[0.0] * self.dim,
                bias=[0.0] * self.dim,
            )
            self._dynamics[key] = dyn
        return dyn

    def _to_vec(self, obs: Any) -> Optional[List[float]]:
        if obs is None:
            return None
        if isinstance(obs, FrameFeatures):
            return list(obs.latent)
        if isinstance(obs, (bytes, bytearray)):
            feat = extract_frame_features(bytes(obs))
            return list(feat.latent) if feat else None
        if _NP_OK and isinstance(obs, np.ndarray):
            flat = obs.astype(float).ravel().tolist()
            return flat if len(flat) == self.dim else None
        if isinstance(obs, (list, tuple)) and len(obs) == self.dim:
            return [float(x) for x in obs]
        return None

    # -- WorldModel Protocol Methods ------------------------------------------

    def encode(self, obs: Any, cond: Any = None) -> Optional[List[float]]:
        del cond
        return self._to_vec(obs)

    def predict(self, z: Any, action: Any, **kwargs: Any) -> Optional[List[float]]:
        del kwargs
        vec = self._to_vec(z)
        if vec is None:
            return None
        with self._lock:
            dyn = self._get_dyn(action)
            if _NP_OK:
                zv = np.asarray(vec, dtype=np.float32)
                mv = np.asarray(dyn.mean_z, dtype=np.float32)
                wv = np.asarray(dyn.diag_w, dtype=np.float32)
                bv = np.asarray(dyn.bias, dtype=np.float32)
                pred = zv + wv * (zv - mv) + bv
                nrm = float(np.linalg.norm(pred)) or 1.0
                return (pred / nrm).tolist()
            pred_l = [vec[i] + dyn.diag_w[i] * (vec[i] - dyn.mean_z[i]) + dyn.bias[i] for i in range(self.dim)]
            nrm = math.sqrt(sum(v * v for v in pred_l)) or 1.0
            return [v / nrm for v in pred_l]

    def surprise(self, obs: Any, action: Any, next_obs: Any, *args: Any, **kwargs: Any) -> Optional[float]:
        """L2 prediction error ||predict(enc(obs), action) - enc(next_obs)||_2."""
        del args, kwargs
        z0 = self.encode(obs)
        z1 = self.encode(next_obs)
        if z0 is None or z1 is None:
            return None
        z_hat = self.predict(z0, action)
        if z_hat is None:
            return None
        if _NP_OK:
            return float(np.linalg.norm(np.asarray(z_hat, dtype=np.float32) - np.asarray(z1, dtype=np.float32)))
        return math.sqrt(sum((a - b) ** 2 for a, b in zip(z_hat, z1)))

    def surprise_zscore(self, obs: Any, action: Any, next_obs: Any) -> Tuple[float, float]:
        """Return (raw_surprise, adaptive_z_score) calibrated to ambient baseline."""
        raw = self.surprise(obs, action, next_obs)
        if raw is None:
            return (0.0, 0.0)
        with self._lock:
            dyn = self._get_dyn(action)
            if dyn.steps < 2:
                # Warmup frames: treat large immediate shifts fairly, quiet frames low
                z = raw / 0.04
                return (raw, z)
            std = max(0.012, math.sqrt(max(1e-7, dyn.err_var_ema)))
            z = (raw - dyn.err_ema) / std
            return (raw, z)

    def observe(self, obs: Any, action: Any, next_obs: Any, *args: Any, **kwargs: Any) -> Dict[str, Any]:
        """Buffer one transition and update adaptive surprise baseline."""
        del args, kwargs
        z0 = self.encode(obs)
        z1 = self.encode(next_obs)
        if z0 is None or z1 is None:
            return {"ok": False, "buffered": len(self._buffer)}
        raw = self.surprise(z0, action, z1) or 0.0
        with self._lock:
            self._buffer.append((z0, str(action or "idle"), z1))
            dyn = self._get_dyn(action)
            # Update EMA baseline gently (clip outlier spikes so one huge wave doesn't blind future waves)
            alpha = 0.15 if dyn.steps < 12 else 0.06
            clipped = min(raw, max(0.08, dyn.err_ema * 2.5))
            diff = clipped - dyn.err_ema
            dyn.err_ema = (1.0 - alpha) * dyn.err_ema + alpha * clipped
            dyn.err_var_ema = (1.0 - alpha) * dyn.err_var_ema + alpha * (diff * diff)
            dyn.steps += 1
        return {"ok": True, "buffered": len(self._buffer), "raw_surprise": round(raw, 4)}

    def train_step(self, *args: Any, **kwargs: Any) -> Optional[Dict[str, Any]]:
        """Update online diagonal residual transition weights over recent buffered transitions."""
        del args
        max_batch = int(kwargs.get("batch_size", 16))
        with self._lock:
            if not self._buffer:
                return None
            batch = list(self._buffer)[-max_batch:]
            total_loss = 0.0
            for z0, act, z1 in batch:
                dyn = self._get_dyn(act)
                if _NP_OK:
                    v0 = np.asarray(z0, dtype=np.float32)
                    v1 = np.asarray(z1, dtype=np.float32)
                    mv = np.asarray(dyn.mean_z, dtype=np.float32)
                    wv = np.asarray(dyn.diag_w, dtype=np.float32)
                    bv = np.asarray(dyn.bias, dtype=np.float32)
                    centered = v0 - mv
                    pred = v0 + wv * centered + bv
                    err = v1 - pred
                    total_loss += float(np.mean(err * err))
                    # Online SGD with L2 decay (keeps residual bounded & stable)
                    wv = np.clip(wv * 0.99 + self.lr * err * centered, -0.5, 0.5)
                    bv = np.clip(bv * 0.99 + self.lr * err, -0.25, 0.25)
                    mv = mv * 0.95 + v0 * 0.05
                    dyn.diag_w = wv.tolist()
                    dyn.bias = bv.tolist()
                    dyn.mean_z = mv.tolist()
                else:
                    sq = 0.0
                    for i in range(self.dim):
                        c = z0[i] - dyn.mean_z[i]
                        pred_i = z0[i] + dyn.diag_w[i] * c + dyn.bias[i]
                        err_i = z1[i] - pred_i
                        sq += err_i * err_i
                        dyn.diag_w[i] = max(-0.5, min(0.5, dyn.diag_w[i] * 0.99 + self.lr * err_i * c))
                        dyn.bias[i] = max(-0.25, min(0.25, dyn.bias[i] * 0.99 + self.lr * err_i))
                        dyn.mean_z[i] = dyn.mean_z[i] * 0.95 + z0[i] * 0.05
                    total_loss += sq / float(self.dim)
            return {"loss": round(total_loss / max(1, len(batch)), 6), "n": len(batch)}

    def plan(
        self,
        raw_surprise: float = 0.0,
        z_score: float = 0.0,
        tile_delta: float = 0.0,
        *,
        surprise_threshold: float = 2.1,
        min_raw_surprise: float = 0.055,
        min_tile_delta: float = 0.14,
    ) -> Dict[str, Any]:
        """Rank observation actions ('observe_silent' vs 'look_vlm' vs 'flag_attention')."""
        salient = (
            (z_score >= surprise_threshold and (raw_surprise >= min_raw_surprise or tile_delta >= min_tile_delta))
            or (raw_surprise >= min_raw_surprise * 2.2)
            or (tile_delta >= min_tile_delta * 1.9)
        )
        if not salient:
            return {"action": "observe_silent", "score": round(float(z_score), 3)}
        if z_score >= surprise_threshold * 1.6 or tile_delta >= min_tile_delta * 2.2:
            return {"action": "flag_attention", "score": round(float(z_score), 3)}
        return {"action": "look_vlm", "score": round(float(z_score), 3)}

    def save(self, path: str, *args: Any, **kwargs: Any) -> bool:
        del args, kwargs
        try:
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                data = {
                    "dim": self.dim,
                    "lr": self.lr,
                    "dynamics": {
                        k: {
                            "err_ema": d.err_ema,
                            "err_var_ema": d.err_var_ema,
                            "steps": d.steps,
                            "mean_z": d.mean_z,
                            "diag_w": d.diag_w,
                            "bias": d.bias,
                        }
                        for k, d in self._dynamics.items()
                    },
                }
            tmp = p.parent / f".{p.name}.{os.getpid()}.tmp"
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, p)
            return True
        except Exception:
            return False

    def load(self, path: str, *args: Any, **kwargs: Any) -> bool:
        del args, kwargs
        try:
            p = Path(path)
            if not p.is_file():
                return False
            data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(data, dict) or int(data.get("dim", 0)) != self.dim:
                return False
            with self._lock:
                for k, dd in (data.get("dynamics") or {}).items():
                    if not isinstance(dd, dict):
                        continue
                    mz = dd.get("mean_z") or []
                    dw = dd.get("diag_w") or []
                    bs = dd.get("bias") or []
                    if len(mz) == self.dim and len(dw) == self.dim and len(bs) == self.dim:
                        self._dynamics[str(k)] = _ActionDynamics(
                            dim=self.dim,
                            mean_z=[float(x) for x in mz],
                            diag_w=[float(x) for x in dw],
                            bias=[float(x) for x in bs],
                            err_ema=float(dd.get("err_ema", 0.03)),
                            err_var_ema=float(dd.get("err_var_ema", 0.0004)),
                            steps=int(dd.get("steps", 0)),
                        )
            return True
        except Exception:
            return False


# ── Hardware-Safe Capture (Memory-Only, PipeWire Call-Aware) ─────────────────


def _wayland_env() -> Dict[str, str]:
    env = dict(os.environ)
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    env["XDG_RUNTIME_DIR"] = rt
    if not env.get("WAYLAND_DISPLAY"):
        for cand in sorted(Path(rt).glob("wayland-*")):
            if not cand.name.endswith(".lock") and cand.is_socket():
                env["WAYLAND_DISPLAY"] = cand.name
                break
    return env


def is_external_camera_in_use() -> Tuple[bool, str]:
    """Return (True, app_label) if PipeWire shows a Video/Source or camera stream running."""
    if not shutil.which("pw-dump"):
        return (False, "")
    try:
        raw = subprocess.check_output(["pw-dump"], text=True, stderr=subprocess.DEVNULL, timeout=1.0)
        objs = json.loads(raw or "[]")
    except Exception:
        return (False, "")
    for obj in objs if isinstance(objs, list) else []:
        if not isinstance(obj, dict) or obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        if str(info.get("state") or "").strip().lower() != "running":
            continue
        props = info.get("props") or {}
        mc = str(props.get("media.class") or "").strip()
        role = str(props.get("media.role") or "").strip().lower()
        if mc in ("Video/Source", "Stream/Input/Video") or role == "camera":
            lbl = str(
                props.get("application.name")
                or props.get("application.process.binary")
                or props.get("node.description")
                or props.get("node.name")
                or "Camera"
            )
            return (True, lbl)
    return (False, "")


def is_screen_locked() -> bool:
    """Return True when hyprlock/swaylock is active."""
    try:
        out = subprocess.check_output(
            ["pgrep", "-x", "hyprlock|swaylock|gtklock"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=0.5,
        )
        return bool(out.strip())
    except Exception:
        return False


def capture_screen_bytes(*, scale: float = 0.45, timeout: float = 3.0) -> Optional[bytes]:
    """Capture Wayland screen directly to PNG bytes in RAM via grim (zero disk files)."""
    if not shutil.which("grim"):
        return None
    try:
        proc = subprocess.run(
            ["grim", "-t", "png", "-s", str(scale), "-"],
            env=_wayland_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout and len(proc.stdout) > 256:
            return proc.stdout
    except Exception:
        pass
    return None


def capture_camera_once_bytes(
    device: str = "/dev/video0",
    *,
    size: str = "640x480",
    timeout: float = 5.0,
) -> Optional[bytes]:
    """Capture a single MJPG frame from V4L2 directly to RAM bytes via ffmpeg (zero disk files)."""
    if not device or not Path(device).exists() or not shutil.which("ffmpeg"):
        return None
    ext_busy, _ = is_external_camera_in_use()
    if ext_busy:
        return None
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "v4l2",
                "-input_format",
                "mjpeg",
                "-video_size",
                size,
                "-i",
                device,
                "-frames:v",
                "1",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout and proc.stdout[:2] == b"\xff\xd8":
            return proc.stdout
    except Exception:
        pass
    return None


class CameraStreamBuffer:
    """Low-FPS MJPG camera ring keeping ONLY the single latest frame in RAM (<15ms grab!).

    Starts on demand when active & unlocked; stops cleanly on idle/lock/external-call so the
    hardware webcam LED turns off completely when unused.
    """

    def __init__(self, device: str = "/dev/video0", fps: float = 1.5, size: str = "640x480") -> None:
        self.device = device
        self.fps = max(0.5, min(5.0, float(fps)))
        self.size = size
        self._lock = threading.Lock()
        self._latest_bytes: Optional[bytes] = None
        self._latest_ts: float = 0.0
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._running = False

    def is_running(self) -> bool:
        with self._lock:
            return self._running and self._proc is not None and self._proc.poll() is None

    def start(self) -> bool:
        if not self.device or not Path(self.device).exists() or not shutil.which("ffmpeg"):
            return False
        ext_busy, _ = is_external_camera_in_use()
        if ext_busy:
            self.stop()
            return False
        with self._lock:
            if self._running and self._proc is not None and self._proc.poll() is None:
                return True
            self._stop.clear()
            try:
                self._proc = subprocess.Popen(
                    [
                        "ffmpeg",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-f",
                        "v4l2",
                        "-input_format",
                        "mjpeg",
                        "-video_size",
                        self.size,
                        "-framerate",
                        "15",
                        "-i",
                        self.device,
                        "-vf",
                        f"fps={self.fps:.2f}",
                        "-f",
                        "image2pipe",
                        "-vcodec",
                        "mjpeg",
                        "-q:v",
                        "5",
                        "-",
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                self._proc = None
                self._running = False
                return False
            self._running = True
            self._thread = threading.Thread(target=self._reader_loop, daemon=True, name="awnix-cam-stream")
            self._thread.start()
            return True

    def _reader_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        buf = bytearray()
        try:
            while not self._stop.is_set() and proc.poll() is None:
                chunk = proc.stdout.read(8192)
                if not chunk:
                    break
                buf.extend(chunk)
                if len(buf) > 2_000_000:
                    del buf[:-262144]
                # Extract complete JPEG frames (SOI 0xFFD8 .. EOI 0xFFD9)
                while True:
                    soi = buf.find(b"\xff\xd8")
                    if soi < 0:
                        buf.clear()
                        break
                    if soi > 0:
                        del buf[:soi]
                    eoi = buf.find(b"\xff\xd9", 2)
                    if eoi < 0:
                        break
                    frame = bytes(buf[: eoi + 2])
                    del buf[: eoi + 2]
                    if len(frame) > 512:
                        with self._lock:
                            self._latest_bytes = frame
                            self._latest_ts = time.time()
        except Exception:
            pass
        finally:
            with self._lock:
                self._running = False

    def latest(self, max_age_s: float = 2.5) -> Optional[bytes]:
        with self._lock:
            if self._latest_bytes and (time.time() - self._latest_ts) <= max_age_s:
                return self._latest_bytes
            return None

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            proc = self._proc
            self._proc = None
            self._running = False
            self._latest_bytes = None
            self._latest_ts = 0.0
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


# ── Live Multimodal Vision Client (Resident mmproj PNG Fast-Path) ────────────


def query_vision_model(
    frame_bytes: bytes,
    prompt: str,
    *,
    system_prompt: str = "",
    max_tokens: int = 160,
    max_side: int = 512,
    timeout: float = 12.0,
    endpoints: Optional[Sequence[Tuple[str, str]]] = None,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> Dict[str, Any]:
    """Query the first live resident mmproj VLM using an in-memory PNG frame."""
    png_bytes = frame_bytes_to_png(frame_bytes, max_side=max_side)
    if not png_bytes:
        return {"ok": False, "error": "empty_frame"}
    b64 = base64.b64encode(png_bytes).decode("ascii")
    cands = list(endpoints) if endpoints is not None else resolve_vision_endpoints()
    last_err = "no_vision_endpoint"

    for url, model in cands:
        t0 = time.perf_counter()
        messages: List[Dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                    {"type": "text", "text": prompt},
                ],
            }
        )
        body = {
            "model": model,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": int(max_tokens),
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-Priority": "critical",
                "X-Caller-Priority": "0",
            },
            method="POST",
        )
        try:
            with opener(req, timeout=timeout) as r:
                res = json.loads(r.read().decode("utf-8", errors="replace"))
            msg = ((res.get("choices") or [{}])[0].get("message") or {})
            text = str(msg.get("content") or "").strip()
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
            latency_ms = int((time.perf_counter() - t0) * 1000)
            if text:
                return {
                    "ok": True,
                    "text": text,
                    "model": str(res.get("model") or model),
                    "endpoint": url,
                    "latency_ms": latency_ms,
                }
            last_err = f"empty_reply from {url}"
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:180]
            except Exception:
                detail = str(exc)
            last_err = f"HTTP {exc.code} from {url}: {detail}"
        except Exception as exc:
            last_err = f"{url}: {exc}"

    return {"ok": False, "error": last_err}


def _parse_triage_json(text: str) -> Dict[str, Any]:
    """Parse structured JSON returned by change-triage VLM prompt, failing soft."""
    clean = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    m = re.search(r"\{.*\}", clean, flags=re.S)
    if m:
        try:
            d = json.loads(m.group(0))
            if isinstance(d, dict):
                return {
                    "summary": str(d.get("summary") or clean)[:220],
                    "gesture_or_cue": str(d.get("gesture_or_cue") or "none")[:48],
                    "attention_worthy": bool(d.get("attention_worthy", False)),
                    "attention_reason": str(d.get("attention_reason") or "")[:160],
                }
        except Exception:
            pass
    return {
        "summary": clean[:220],
        "gesture_or_cue": "none",
        "attention_worthy": False,
        "attention_reason": "",
    }


# ── High-Level Sensor Coordinator (for awnix-contextd) ───────────────────────


@dataclass
class SourceState:
    last_feat: Optional[FrameFeatures] = None
    last_look_ts: float = 0.0
    last_latency_s: float = 1.5
    last_summary: str = ""
    last_gesture: str = "none"
    last_surprise: float = 0.0
    last_zscore: float = 0.0
    last_tile_delta: float = 0.0
    attention_flagged: bool = False
    attention_reason: str = ""
    redacted: bool = False
    endpoint: str = ""
    model: str = ""
    looks_count: int = 0
    ticks_count: int = 0


class VisionPredictCoordinator:
    """Coordinates awpredict surprise scoring + resident VLM triage for camera and screen."""

    def __init__(
        self,
        *,
        config_path: Optional[Path] = None,
        checkpoint_path: Optional[Path] = None,
        vlm_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> None:
        self.config_path = config_path or CONFIG_PATH
        self.checkpoint_path = checkpoint_path or CHECKPOINT_PATH
        self._vlm_fn = vlm_fn or query_vision_model
        self.world_model = VisualSurpriseWorldModel()
        self.world_model.load(str(self.checkpoint_path))
        self.sources: Dict[str, SourceState] = {
            "camera": SourceState(),
            "screen": SourceState(),
        }
        self._recent_flags: Deque[Dict[str, Any]] = collections.deque(maxlen=16)
        self._lock = threading.Lock()
        self._last_save_ts = time.time()
        self._cam_stream: Optional[CameraStreamBuffer] = None

    def config(self) -> Dict[str, Any]:
        return load_vision_config(self.config_path)

    def update_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        cfg = save_vision_config(updates, self.config_path)
        if not cfg.get("enabled") or not cfg.get("camera_watch_enabled"):
            self.stop_camera_stream()
        return cfg

    def _ensure_cam_stream(self, cfg: Dict[str, Any]) -> Optional[CameraStreamBuffer]:
        dev = str(cfg.get("camera_device") or "/dev/video0")
        if self._cam_stream is None or self._cam_stream.device != dev:
            if self._cam_stream is not None:
                self._cam_stream.stop()
            self._cam_stream = CameraStreamBuffer(device=dev, fps=float(cfg.get("camera_fps", 1.5)))
        return self._cam_stream

    def stop_camera_stream(self) -> None:
        if self._cam_stream is not None:
            self._cam_stream.stop()

    def evaluate_frame(
        self,
        source: str,
        raw_bytes: bytes,
        *,
        action: str = "idle",
        active_app: str = "",
        active_title: str = "",
        now: Optional[float] = None,
        force_look: bool = False,
    ) -> Dict[str, Any]:
        """Run awpredict world-model surprise on one frame; escalate to VLM only on salient change."""
        ts = time.time() if now is None else float(now)
        cfg = self.config()
        st = self.sources.setdefault(source, SourceState())
        st.ticks_count += 1

        if source == "screen" and is_sensitive_window(active_app, active_title):
            with self._lock:
                st.redacted = True
                st.attention_flagged = False
                st.attention_reason = ""
            return {"ok": True, "source": source, "redacted": True, "changed": False, "looked": False}

        feat = extract_frame_features(raw_bytes)
        if feat is None:
            return {"ok": False, "source": source, "error": "decode_failed"}

        prev = st.last_feat
        act_key = f"{source}:{action}"
        if prev is None:
            st.last_feat = feat
            st.redacted = False
            # Baseline first frame without spamming VLM unless force_look
            if not force_look:
                return {"ok": True, "source": source, "baseline": True, "changed": False, "looked": False}
            raw_surp, z_score, t_delta = 0.25, 3.0, 0.25
        else:
            raw_surp, z_score = self.world_model.surprise_zscore(prev, act_key, feat)
            t_delta = max_tile_delta(prev.grid16, feat.grid16)
            self.world_model.observe(prev, act_key, feat)
            if st.ticks_count % 4 == 0:
                self.world_model.train_step()
            st.last_feat = feat
            st.redacted = False

        st.last_surprise = round(raw_surp, 4)
        st.last_zscore = round(z_score, 3)
        st.last_tile_delta = round(t_delta, 4)

        plan = self.world_model.plan(
            raw_surp,
            z_score,
            t_delta,
            surprise_threshold=float(cfg.get("surprise_threshold", 2.4)),
            min_raw_surprise=float(cfg.get("min_raw_surprise", 0.09)),
            min_tile_delta=float(cfg.get("min_tile_delta", 0.18)),
        )
        wants_look = force_look or plan["action"] in ("look_vlm", "flag_attention")
        paced_ok = force_look or should_look_paced(
            ts - st.last_look_ts,
            st.last_latency_s,
            floor_s=float(cfg.get("min_look_floor_s", 10.0)),
        )
        if not wants_look or not paced_ok:
            return {
                "ok": True,
                "source": source,
                "changed": wants_look,
                "looked": False,
                "plan_action": plan["action"],
                "surprise": st.last_surprise,
                "z_score": st.last_zscore,
                "tile_delta": st.last_tile_delta,
            }

        if source == "camera":
            triage_prompt = (
                "A visual world model flagged a sudden change in this live webcam frame. "
                "Respond ONLY with JSON (no markdown): "
                '{"summary":"<=18 words describing the person, pose, hand gesture or finger count if raised, or object shown",'
                '"gesture_or_cue":"none|holding_up_fingers|waving|nodding|shaking_head|leaning_in|pointing|showing_object|new_person|other",'
                '"attention_worthy":true_or_false,'
                '"attention_reason":"short reason ONLY if the person is actively signaling/showing something/holding up fingers/waving to the assistant, else empty string"}'
            )
            max_side = 512
        else:
            triage_prompt = (
                f"A visual world model flagged a screen change (active app: {active_app or 'unknown'}, title: {active_title[:80]}). "
                "Respond ONLY with JSON (no markdown): "
                '{"summary":"<=18 words summarizing what changed or what key content/error is visible",'
                '"gesture_or_cue":"none|error_dialog|build_failed|alert_popup|incoming_call|terminal_traceback|other",'
                '"attention_worthy":true_or_false,'
                '"attention_reason":"short reason ONLY if a real error/crash/critical popup appeared, else empty string"}'
            )
            max_side = 640

        res = self._vlm_fn(
            raw_bytes,
            triage_prompt,
            max_tokens=150,
            max_side=max_side,
            timeout=12.0,
            endpoints=resolve_vision_endpoints(cfg),
        )
        if not res.get("ok"):
            return {
                "ok": False,
                "source": source,
                "looked": False,
                "error": str(res.get("error") or "vlm_error"),
                "surprise": st.last_surprise,
                "z_score": st.last_zscore,
            }

        parsed = _parse_triage_json(str(res.get("text") or ""))
        lat_ms = int(res.get("latency_ms") or 0)
        with self._lock:
            st.last_look_ts = ts
            st.last_latency_s = max(0.3, lat_ms / 1000.0)
            st.last_summary = parsed["summary"]
            st.last_gesture = parsed["gesture_or_cue"]
            st.attention_flagged = bool(parsed["attention_worthy"])
            st.attention_reason = parsed["attention_reason"]
            st.endpoint = str(res.get("endpoint") or "")
            st.model = str(res.get("model") or "")
            st.looks_count += 1

            ev_record = {
                "ts": ts,
                "source": source,
                "summary": parsed["summary"],
                "gesture_or_cue": parsed["gesture_or_cue"],
                "attention_worthy": bool(parsed["attention_worthy"]),
                "attention_reason": parsed["attention_reason"],
                "surprise": st.last_surprise,
                "z_score": st.last_zscore,
                "tile_delta": st.last_tile_delta,
                "frame_sha256": feat.sha256,
                "model": st.model,
                "latency_ms": lat_ms,
            }
            if parsed["attention_worthy"]:
                self._recent_flags.append(ev_record)

        if ts - self._last_save_ts > 300.0:
            self._last_save_ts = ts
            self.world_model.save(str(self.checkpoint_path))

        return {"ok": True, "changed": True, "looked": True, **ev_record}

    def look_now(
        self,
        source: str = "camera",
        prompt: str = "",
        *,
        active_app: str = "",
        active_title: str = "",
        voice_mode: bool = True,
        camera_capture_fn: Optional[Callable[[], Optional[bytes]]] = None,
        screen_capture_fn: Optional[Callable[[], Optional[bytes]]] = None,
    ) -> Dict[str, Any]:
        """On-demand instant grounded look at live camera and/or screen (zero disk writes)."""
        cfg = self.config()
        if not cfg.get("enabled", True):
            return {
                "ok": False,
                "error": "vision_disabled_by_config_or_kill_switch",
                "answer": "Vision is currently turned off. Open the Eye menu in the top bar to enable Screen or Camera vision.",
            }

        src = str(source or "camera").strip().lower()
        if src not in ("camera", "screen", "both"):
            src = "camera"

        if src == "camera" and not cfg.get("camera_on_demand_enabled", True):
            return {
                "ok": False,
                "error": "camera_on_demand_disabled",
                "answer": "Webcam vision is currently turned off. Open the Eye menu in the top bar to enable Camera vision.",
            }
        if src == "screen" and not cfg.get("screen_on_demand_enabled", True) and not cfg.get("screen_watch_enabled", True):
            return {
                "ok": False,
                "error": "screen_vision_disabled",
                "answer": "Screen vision is currently turned off. Open the Eye menu in the top bar to enable Screen vision.",
            }
        if src == "both":
            allow_cam = bool(cfg.get("camera_on_demand_enabled", True))
            allow_scr = bool(cfg.get("screen_on_demand_enabled", True) or cfg.get("screen_watch_enabled", True))
            if not allow_cam and not allow_scr:
                return {
                    "ok": False,
                    "error": "vision_sensors_disabled",
                    "answer": "Both webcam and screen vision are turned off. Open the Eye menu in the top bar to enable them.",
                }
            if allow_scr and not allow_cam:
                src = "screen"
            elif allow_cam and not allow_scr:
                src = "camera"

        if src == "screen" and is_sensitive_window(active_app, active_title):
            return {
                "ok": False,
                "redacted": True,
                "error": "sensitive_window_redacted",
                "answer": "I paused screen vision because a sensitive or password window is open.",
            }

        t0 = time.perf_counter()
        raw: Optional[bytes] = None
        used_source = src

        if src in ("camera", "both"):
            if camera_capture_fn is not None:
                raw = camera_capture_fn()
            else:
                # Prefer <2s RAM ring frame (<15ms!) when camera watcher is already warm
                if self._cam_stream is not None and self._cam_stream.is_running():
                    raw = self._cam_stream.latest(max_age_s=2.0)
                if raw is None:
                    raw = capture_camera_once_bytes(str(cfg.get("camera_device") or "/dev/video0"))
            used_source = "camera"

        if raw is None and src in ("screen", "both"):
            if is_sensitive_window(active_app, active_title):
                return {
                    "ok": False,
                    "redacted": True,
                    "error": "sensitive_window_redacted",
                    "answer": "I paused screen vision because a sensitive window is open.",
                }
            raw = screen_capture_fn() if screen_capture_fn is not None else capture_screen_bytes()
            used_source = "screen"

        if not raw:
            ext_busy, ext_app = is_external_camera_in_use()
            if used_source == "camera" and ext_busy:
                return {
                    "ok": False,
                    "error": f"camera_in_use_by_{ext_app}",
                    "answer": f"Your camera is currently being used by {ext_app}, so I didn't interrupt it.",
                }
            return {
                "ok": False,
                "error": f"capture_failed_{used_source}",
                "answer": f"I couldn't capture a live {used_source} frame right now.",
            }

        capture_ms = int((time.perf_counter() - t0) * 1000)

        # Feed the frame into awpredict world model so subsequent change detection knows this state
        feat = extract_frame_features(raw)
        st = self.sources.setdefault(used_source, SourceState())
        if feat is not None:
            if st.last_feat is not None:
                self.world_model.observe(st.last_feat, f"{used_source}:interactive", feat)
            st.last_feat = feat

        q = (prompt or "").strip()
        if voice_mode:
            sys_p = (
                "You are Aither, a sharp, direct desktop AI companion looking at a LIVE frame right now. "
                "Answer in 1-2 crisp spoken sentences with ZERO markdown and ZERO filler. "
                "Be strictly honest about what is actually visible in the pixels: if asked to count fingers, "
                "count carefully and state the exact number you see; if a hand or object isn't clearly visible, say so directly."
            )
        else:
            sys_p = (
                "Describe accurately and concisely what is visible in this live frame. "
                "Never guess details that are not clearly visible."
            )
        user_p = (
            f"Live {used_source} frame captured right now. User asks: {q}"
            if q
            else f"Describe briefly what you see in this live {used_source} frame."
        )

        res = self._vlm_fn(
            raw,
            user_p,
            system_prompt=sys_p,
            max_tokens=160,
            max_side=512 if used_source == "camera" else 640,
            timeout=14.0,
            endpoints=resolve_vision_endpoints(cfg),
        )
        if not res.get("ok"):
            return {
                "ok": False,
                "source": used_source,
                "capture_ms": capture_ms,
                "error": str(res.get("error") or "vlm_failed"),
            }

        ans = str(res.get("text") or "").strip()
        now_ts = time.time()
        with self._lock:
            st.last_look_ts = now_ts
            st.last_latency_s = max(0.3, int(res.get("latency_ms") or 0) / 1000.0)
            st.last_summary = ans[:220]
            st.endpoint = str(res.get("endpoint") or "")
            st.model = str(res.get("model") or "")
            st.looks_count += 1

        return {
            "ok": True,
            "source": used_source,
            "answer": ans,
            "model": str(res.get("model") or ""),
            "endpoint": str(res.get("endpoint") or ""),
            "capture_ms": capture_ms,
            "vlm_ms": int(res.get("latency_ms") or 0),
            "total_ms": int((time.perf_counter() - t0) * 1000),
            "frame_sha256": feat.sha256 if feat else "",
        }

    def snapshot(self, *, now: Optional[float] = None) -> Dict[str, Any]:
        ts = time.time() if now is None else float(now)
        cfg = self.config()
        dev = str(cfg.get("camera_device") or "/dev/video0")
        with self._lock:
            def _src(name: str) -> Dict[str, Any]:
                s = self.sources.get(name, SourceState())
                age = round(max(0.0, ts - s.last_look_ts), 1) if s.last_look_ts > 0 else None
                return {
                    "ts": s.last_look_ts or None,
                    "age_s": age,
                    "summary": s.last_summary,
                    "gesture_or_cue": s.last_gesture,
                    "surprise": s.last_surprise,
                    "z_score": s.last_zscore,
                    "tile_delta": s.last_tile_delta,
                    "attention_flagged": s.attention_flagged,
                    "attention_reason": s.attention_reason,
                    "redacted": s.redacted,
                    "looks": s.looks_count,
                    "ticks": s.ticks_count,
                    "model": s.model,
                }

            flags = [f for f in self._recent_flags if (ts - float(f.get("ts") or 0.0)) < 180.0][-5:]
            return {
                "enabled": bool(cfg.get("enabled", True)),
                "world_model": "awpredict.VisualSurpriseWorldModel",
                "world_model_ok": bool(self.world_model.ok),
                "camera_available": Path(dev).exists(),
                "camera_watch_enabled": bool(cfg.get("camera_watch_enabled", True)),
                "camera_stream_active": bool(self._cam_stream and self._cam_stream.is_running()),
                "screen_watch_enabled": bool(cfg.get("screen_watch_enabled", True)),
                "camera": _src("camera"),
                "screen": _src("screen"),
                "recent_flags": flags,
            }


def _self_test() -> int:
    wm = VisualSurpriseWorldModel()
    assert wm.ok is True
    # Check awpredict.contracts.WorldModel member parity
    required = ("ok", "observe", "encode", "predict", "surprise", "train_step", "plan", "save", "load")
    for member in required:
        assert hasattr(wm, member), f"missing WorldModel member: {member}"

    # Verify static frames -> low surprise; sudden spatial change -> high surprise
    if _PIL_OK:
        from PIL import ImageDraw

        def _mk_frame(rect: bool) -> bytes:
            im = Image.new("RGB", (160, 120), (30, 35, 45))
            if rect:
                d = ImageDraw.Draw(im)
                d.rectangle([50, 20, 110, 100], fill=(235, 200, 160))
            b = io.BytesIO()
            im.save(b, format="JPEG", quality=85)
            return b.getvalue()

        f_base = extract_frame_features(_mk_frame(False))
        f_same = extract_frame_features(_mk_frame(False))
        f_chg = extract_frame_features(_mk_frame(True))
        assert f_base and f_same and f_chg
        for _ in range(5):
            wm.observe(f_base, "camera:idle", f_same)
        wm.train_step()
        r_same, z_same = wm.surprise_zscore(f_base, "camera:idle", f_same)
        r_chg, z_chg = wm.surprise_zscore(f_base, "camera:idle", f_chg)
        assert r_chg > r_same and z_chg > z_same, f"expected change surprise > static: {z_chg} vs {z_same}"
    print("awnix_vision_predict --self-test: PASS")
    return 0


if __name__ == "__main__":
    import sys

    if "--self-test" in sys.argv:
        raise SystemExit(_self_test())
    print(json.dumps({"endpoints": resolve_vision_endpoints(), "config": load_vision_config()}, indent=2))
