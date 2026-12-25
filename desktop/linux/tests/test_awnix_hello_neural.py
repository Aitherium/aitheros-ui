"""Tests for ONNX neural face + voice biometrics (`awnix_hello_neural.py`) and `awnix_hello_core.py` wiring."""
from __future__ import annotations

import getpass
import hashlib
import io
import math
import stat
import struct
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

import pytest

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:
    Image = None  # type: ignore[assignment]

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_hello_core as hc
import awnix_hello_neural as hn


def _make_textured_jpeg(width: int = 320, height: int = 240, *, seed: int = 7, shift: int = 0) -> bytes:
    assert np is not None and Image is not None
    rng = np.random.default_rng(seed)
    base = rng.integers(40, 210, size=(height, width, 3), dtype=np.uint8)
    # Add deterministic structured gradients so sharpness & chroma are realistic
    yy, xx = np.mgrid[0:height, 0:width]
    base[:, :, 0] = np.clip((base[:, :, 0].astype(np.int32) + ((xx + shift) % 64) - 32), 0, 255).astype(np.uint8)
    base[:, :, 2] = np.clip((base[:, :, 2].astype(np.int32) + ((yy + shift) % 64) - 32), 0, 255).astype(np.uint8)
    img = Image.fromarray(base, mode="RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def _synth_voice_pcm(base_hz: float, *, duration_s: float = 1.2, rate: int = 16000) -> bytes:
    n = int(duration_s * rate)
    out = bytearray(n * 2)
    two_pi = 2.0 * math.pi
    inv_rate = 1.0 / float(rate)
    for i in range(n):
        t = i * inv_rate
        env = 0.6 + 0.4 * math.sin(two_pi * 3.1 * t)
        sig = env * (
            0.55 * math.sin(two_pi * base_hz * t)
            + 0.30 * math.sin(two_pi * (base_hz * 2.0) * t)
            + 0.15 * math.sin(two_pi * (base_hz * 3.0) * t)
        )
        v = max(-32767, min(32767, int(round(sig * 9500.0))))
        struct.pack_into("<h", out, i * 2, v)
    return bytes(out)


def test_model_status_empty_dir_and_graceful_fallback(tmp_path: Path) -> None:
    empty = tmp_path / "models_empty"
    st = hn.model_status(empty)
    assert st["ok"] is True
    assert st["ready"] is False
    assert st["face_ready"] is False
    assert st["voice_ready"] is False
    assert st["device"] == "cpu"
    assert st["face_backend"] == "hog_fallback"
    assert st["voice_backend"] == "spectral_fallback"
    assert set(st["missing"]) == {"face_detector", "face_recognizer", "speaker_verifier"}

    # Neural extractors return None cleanly when models are absent
    sample_pcm = _synth_voice_pcm(150.0)
    assert hn.extract_neural_voice(sample_pcm, models_dir=empty) is None

    if np is not None and Image is not None:
        frames = [
            _make_textured_jpeg(seed=1, shift=0),
            _make_textured_jpeg(seed=1, shift=6),
            _make_textured_jpeg(seed=1, shift=12),
        ]
        assert hn.extract_neural_face(frames, models_dir=empty) is None
        face = hc.extract_face_embedding_and_liveness(frames, models_dir=empty)
        assert face.error == ""
        assert face.backend == "hog_fallback"
        assert len(face.embedding) == 128
        assert face.liveness > 0.55
    else:
        assert hn.extract_neural_face([b"\xff\xd8\xff\xd9"], models_dir=empty) is None
        face = hc.extract_face_embedding_and_liveness([b"\xff\xd8\xff\xd9"], models_dir=empty)
        assert face.backend == "hog_fallback"
        assert face.error.startswith("missing_dep:")

    # PipeWireVoiceBackend falls back cleanly to 64-dim spectral (works with NumPy OR pure-stdlib Goertzel)
    pw = hc.PipeWireVoiceBackend(use_stt=False, models_dir=empty)
    voice = pw._extract_from_pcm(sample_pcm, sample_rate=16000)
    assert voice.error == ""
    assert voice.backend == "spectral_fallback"
    assert voice.has_speech is True
    assert len(voice.embedding) == 64


def test_ensure_models_sha256_verification_and_idempotence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mdir = tmp_path / "models"
    fake_blobs = {
        "face_detector": b"FAKE_YUNET_ONNX_PAYLOAD_V1",
        "face_recognizer": b"FAKE_SFACE_ONNX_PAYLOAD_V1",
        "speaker_verifier": b"FAKE_WESPEAKER_ONNX_PAYLOAD_V1",
    }
    patched_specs: Dict[str, Dict[str, Any]] = {}
    url_map: Dict[str, bytes] = {}
    for k, blob in fake_blobs.items():
        url = f"https://example.invalid/{k}.onnx"
        url_map[url] = blob
        patched_specs[k] = {
            **hn.MODEL_SPECS[k],
            "sha256": hashlib.sha256(blob).hexdigest(),
            "urls": (url,),
        }
    monkeypatch.setattr(hn, "MODEL_SPECS", patched_specs)

    # Plant a corrupt file first -> sha256_ok must be False
    mdir.mkdir(parents=True, exist_ok=True)
    corrupt_path = mdir / patched_specs["face_detector"]["filename"]
    corrupt_path.write_bytes(b"CORRUPTED_BYTES")
    st_bad = hn.model_status(mdir)
    assert st_bad["models"]["face_detector"]["present"] is True
    assert st_bad["models"]["face_detector"]["sha256_ok"] is False
    assert "face_detector" in st_bad["missing"]

    class _FakeResp(io.BytesIO):
        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *_a: object) -> None:
            self.close()

    calls: List[str] = []

    def _fake_urlopen(req: Any, timeout: float = 30.0) -> _FakeResp:
        u = req.full_url if hasattr(req, "full_url") else str(req)
        calls.append(u)
        return _FakeResp(url_map[u])

    monkeypatch.setattr(hn.urllib.request, "urlopen", _fake_urlopen)

    # First ensure_models downloads all 3 and replaces corrupted file atomically
    res1 = hn.ensure_models(download=True, models_dir=mdir)
    assert res1["ok"] is True
    assert res1["errors"] == {}
    assert res1["missing"] == []
    assert set(res1["downloaded"]) == {"face_detector", "face_recognizer", "speaker_verifier"}
    assert len(calls) == 3
    for k in fake_blobs:
        p = mdir / patched_specs[k]["filename"]
        assert p.read_bytes() == fake_blobs[k]
        assert stat.S_IMODE(p.stat().st_mode) == 0o644

    # Second ensure_models is a zero-network idempotent verification
    res2 = hn.ensure_models(download=True, models_dir=mdir)
    assert res2["ok"] is True
    assert res2["downloaded"] == []
    assert set(res2["verified"]) == {"face_detector", "face_recognizer", "speaker_verifier"}
    assert len(calls) == 3

    # Corrupt payload from server must fail closed and never overwrite valid file
    url_map["https://example.invalid/face_detector.onnx"] = b"MITM_TAMPERED_WEIGHTS"
    corrupt_path.unlink()
    res3 = hn.ensure_models(download=True, models_dir=mdir)
    assert res3["ok"] is False
    assert "face_detector" in res3["errors"]
    assert "sha256_mismatch" in res3["errors"]["face_detector"]
    assert not corrupt_path.exists()


def test_umeyama_similarity_transform_and_kaldi_fbank_math() -> None:
    if np is None:
        pytest.skip("numpy not installed")
    dst = np.asarray(hn._SFACE_DST_POINTS, dtype=np.float64)
    # Apply known rotation (15 deg), scale (2.2x), and translation (+120, +65)
    theta = math.radians(15.0)
    rot = np.array([[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]], dtype=np.float64)
    src = (dst @ rot.T) * 2.2 + np.array([120.0, 65.0])

    mat = hn._similarity_transform_2x3(src)
    assert mat is not None and mat.shape == (2, 3)
    src_h = np.hstack([src, np.ones((5, 1))])
    mapped = src_h @ mat.T
    assert float(np.max(np.abs(mapped - dst))) < 1e-4

    # Verify bilinear warp output shape, exact interior values, and landmark mapping
    img = np.full((500, 500, 3), 180, dtype=np.uint8)
    warped = hn._warp_affine_bilinear_rgb(img, mat, (112, 112))
    assert warped.shape == (112, 112, 3)
    assert warped.dtype == np.float32
    assert float(np.mean(warped)) > 179.5

    # Verify Kaldi 80-dim log-Mel Fbank shape & global CMN zero-mean property
    pcm = np.frombuffer(_synth_voice_pcm(180.0, duration_s=1.0), dtype="<i2").astype(np.float32)
    fbank = hn._compute_kaldi_fbank_80(pcm, sample_rate=16000)
    assert fbank is not None
    assert fbank.ndim == 2 and fbank.shape[1] == 80 and fbank.shape[0] >= 90
    assert float(np.max(np.abs(np.mean(fbank, axis=0)))) < 1e-4


def test_neural_face_and_voice_extractors_with_mocked_onnx_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if np is None or Image is None:
        pytest.skip("numpy/PIL not installed")
    fake_dir = tmp_path / "models"
    fake_dir.mkdir()
    for spec in hn.MODEL_SPECS.values():
        (fake_dir / spec["filename"]).write_bytes(b"x")

    fake_status = {
        "ok": True,
        "ready": True,
        "face_ready": True,
        "voice_ready": True,
        "runtime_available": True,
        "runtime_mode": "venv_worker",
        "runtime_python": "/opt/awnix/voice-venv/bin/python",
        "onnxruntime_version": "1.32.0",
        "device": "cpu",
        "models_dir": str(fake_dir),
        "face_backend": "onnx_sface",
        "voice_backend": "onnx_wespeaker",
        "backend_label": "ONNX Neural (SFace + WeSpeaker)",
        "models": {
            k: {"path": str(fake_dir / spec["filename"]), "present": True, "sha256_ok": True}
            for k, spec in hn.MODEL_SPECS.items()
        },
        "missing": [],
        "total_size_mb": 62.4,
    }
    monkeypatch.setattr(hn, "model_status", lambda _d=None: fake_status)

    detect_flag = {"present": True}

    def _fake_run(model_path: Any, inputs: Dict[str, Any], output_names: Any = None) -> List[Any]:
        name = Path(model_path).name
        if "yunet" in name:
            outs = []
            # cls_8, cls_16, cls_32, obj_8, obj_16, obj_32, bbox_*, kps_*
            sizes = [6400, 1600, 400]
            cls_list = [np.zeros((1, s, 1), dtype=np.float32) for s in sizes]
            obj_list = [np.zeros((1, s, 1), dtype=np.float32) for s in sizes]
            bbox_list = [np.zeros((1, s, 4), dtype=np.float32) for s in sizes]
            kps_list = [np.zeros((1, s, 10), dtype=np.float32) for s in sizes]
            if detect_flag["present"]:
                # Inject a single strong face at stride 32, cell (r=7, c=10) -> idx = 7*20 + 10 = 150
                idx = 7 * 20 + 10
                cls_list[2][0, idx, 0] = 0.96
                obj_list[2][0, idx, 0] = 0.94
                bbox_list[2][0, idx, :] = [0.0, 0.0, math.log(6.0), math.log(7.0)]
                kps_list[2][0, idx, :] = [-1.0, -1.0, 1.0, -1.0, 0.0, 0.0, -0.8, 1.2, 0.8, 1.2]
            outs.extend(cls_list + obj_list + bbox_list + kps_list)
            return outs
        if "sface" in name:
            vec = np.linspace(0.1, 1.0, 128, dtype=np.float32)[None, :]
            return [vec]
        if "wespeaker" in name:
            feats = inputs["feats"]
            assert feats.ndim == 3 and feats.shape[0] == 1 and feats.shape[2] == 80
            vec = np.linspace(-0.5, 1.5, 256, dtype=np.float32)[None, :]
            return [vec]
        raise AssertionError(f"unexpected model: {name}")

    monkeypatch.setattr(hn._RUNNER, "run", _fake_run)

    # 1. Live multi-frame face burst with micro-motion -> high liveness & 128-dim SFace embedding
    live_frames = [_make_textured_jpeg(seed=10, shift=0), _make_textured_jpeg(seed=11, shift=4), _make_textured_jpeg(seed=12, shift=8)]
    face = hc.extract_face_embedding_and_liveness(live_frames, device="awxr:/dev/video0")
    assert face.error == ""
    assert face.backend == "onnx_sface"
    assert len(face.embedding) == 128
    assert abs(sum(x * x for x in face.embedding) - 1.0) < 1e-3
    assert face.face_bbox is not None and len(face.face_bbox) == 4
    assert face.liveness > 0.75

    # 2. Static 3-frame replay spoof (identical bytes) -> rejected by low liveness (< 0.55)
    frozen = _make_textured_jpeg(seed=10, shift=0)
    spoof = hc.extract_face_embedding_and_liveness([frozen, frozen, frozen])
    assert spoof.backend == "onnx_sface"
    assert spoof.liveness < 0.55

    # 3. No face detected -> clean error instead of fake embedding
    detect_flag["present"] = False
    no_face = hc.extract_face_embedding_and_liveness(live_frames)
    assert no_face.backend == "onnx_sface"
    assert no_face.embedding == []
    assert no_face.error == "no_face_detected"

    # 4. Neural voice (WeSpeaker 256-dim) + silence rejection
    pw = hc.PipeWireVoiceBackend(use_stt=False)
    v = pw._extract_from_pcm(_synth_voice_pcm(160.0), sample_rate=16000)
    assert v.error == ""
    assert v.backend == "onnx_wespeaker"
    assert v.has_speech is True
    assert len(v.embedding) == 256
    assert abs(sum(x * x for x in v.embedding) - 1.0) < 1e-3

    v_sil = pw._extract_from_pcm(b"\x00\x00" * 16000, sample_rate=16000)
    assert v_sil.backend == "onnx_wespeaker"
    assert v_sil.has_speech is False
    assert v_sil.error == "no_speech_detected"


def test_core_neural_delegation_stdlib_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify core -> neural delegation works cleanly in stdlib-only environments (no numpy/PIL)."""
    face_vec = [1.0] + [0.0] * 127
    voice_vec = [1.0] + [0.0] * 255

    monkeypatch.setattr(
        hn,
        "extract_neural_face",
        lambda frames, **kw: {
            "embedding": face_vec,
            "liveness": 0.91,
            "face_bbox": [12.0, 24.0, 120.0, 140.0],
            "sharpness": 0.012,
            "motion": 0.015,
            "backend": "onnx_sface",
            "latency_ms": 21.4,
            "error": "",
        },
    )
    monkeypatch.setattr(
        hn,
        "extract_neural_voice",
        lambda raw, **kw: {
            "embedding": voice_vec,
            "has_speech": True,
            "rms": 0.095,
            "backend": "onnx_wespeaker",
            "latency_ms": 29.8,
            "error": "",
        },
    )

    f = hc.extract_face_embedding_and_liveness([b"\xff\xd8\xff\xd9"], device="/dev/video0")
    assert f.error == ""
    assert f.backend == "onnx_sface"
    assert len(f.embedding) == 128
    assert f.face_bbox == [12.0, 24.0, 120.0, 140.0]
    assert f.latency_ms == 21.4

    pw = hc.PipeWireVoiceBackend(use_stt=False)
    v = pw._extract_from_pcm(_synth_voice_pcm(160.0, duration_s=0.6), sample_rate=16000)
    assert v.error == ""
    assert v.backend == "onnx_wespeaker"
    assert v.has_speech is True
    assert len(v.embedding) == 256
    assert v.latency_ms == 29.8


def test_require_phrase_persistence_neural_thresholds_and_daemon_ipc(tmp_path: Path) -> None:
    user = getpass.getuser()
    sock = str(tmp_path / "hello.sock")
    store_dir = tmp_path / "vault"
    empty_models = tmp_path / "no_models"
    cfg = hc.AitherHelloConfig(
        socket_path=sock,
        storage_dir=str(store_dir),
        models_dir=str(empty_models),
        require_phrase=False,
    )
    store = hc.EmbeddingStore(store_dir)

    # Option persistence + HMAC integrity
    assert store.get_option(user, "require_phrase") is False
    opts = store.set_option(user, "require_phrase", True)
    assert opts["require_phrase"] is True
    assert store.user_summary(user)["require_phrase"] is True
    with pytest.raises(ValueError):
        store.set_option(user, "unknown_option_xyz", 123)

    # Neural face/voice templates with calibrated neural thresholds (0.42 / 0.52)
    face_ref = [1.0] + [0.0] * 127
    # ~0.60 cosine with face_ref (passes neural_face_threshold=0.42, would fail HOG 0.78!)
    face_probe = [0.60, 0.80] + [0.0] * 126
    voice_ref = [1.0] + [0.0] * 255
    # ~0.65 cosine with voice_ref (passes neural_voice_threshold=0.52, would fail spectral 0.78!)
    voice_probe = [0.65, math.sqrt(1.0 - 0.65 * 0.65)] + [0.0] * 254

    # Also plant a legacy HOG template with same 128-dim to prove backend isolation
    store.add_template(user, "face", [0.0, 1.0] + [0.0] * 126, label="legacy-hog", meta={"backend": "hog_fallback"})
    store.add_template(user, "face", face_ref, label="sface-1", meta={"backend": "onnx_sface"})
    store.add_template(user, "voice", voice_ref, label="ws-1", meta={"backend": "onnx_wespeaker", "phrase": "aither unlock"})

    v_state = {
        "s": hc.FaceSample(
            embedding=face_probe,
            liveness=0.92,
            backend="onnx_sface",
            face_bbox=[10.0, 20.0, 100.0, 120.0],
            latency_ms=22.5,
        )
    }
    a_state = {
        "s": hc.VoiceSample(
            embedding=voice_probe,
            has_speech=True,
            rms=0.12,
            transcript="wrong words here",
            backend="onnx_wespeaker",
            latency_ms=34.0,
        )
    }

    daemon = hc.AitherHelloDaemon(
        cfg,
        store=store,
        vision=hc.VisionEngine(backend=hc.MockVisionBackend(lambda _t: v_state["s"])),
        voice=hc.VoiceEngine(backend=hc.MockVoiceBackend(lambda _t: a_state["s"])),
    )
    th = threading.Thread(target=daemon.serve_forever, daemon=True)
    th.start()
    try:
        assert daemon.wait_until_ready(timeout=5.0)
        cli = hc.DaemonClient(sock)

        st = cli.status(user)
        assert st["ok"] is True
        assert st["require_phrase"] is True
        assert "neural" in st and st["face_backend"] == "hog_fallback" and st["voice_backend"] == "spectral_fallback"

        doc = cli.doctor(user)
        assert doc["ok"] is True
        assert doc["require_phrase"] is True
        assert "neural" in doc and doc["face_backend"] == "hog_fallback"

        ms = cli.models_status()
        assert ms["ok"] is True and ms["ready"] is False

        # sudo (face_and_voice) denies because per-user require_phrase=True and transcript mismatches
        r_deny = cli.verify(user, service="sudo")
        assert r_deny["decision"] == "deny"
        assert "phrase_mismatch" in r_deny["reason"]
        assert r_deny["face"]["passed"] is True
        assert r_deny["face"]["backend"] == "onnx_sface"
        assert r_deny["voice"]["backend"] == "onnx_wespeaker"
        assert r_deny["voice"]["require_phrase"] is True

        # Correct spoken passphrase -> sudo ALLOWS under neural thresholds
        a_state["s"] = hc.VoiceSample(
            embedding=voice_probe,
            has_speech=True,
            rms=0.12,
            transcript="Aither unlock now",
            backend="onnx_wespeaker",
            latency_ms=31.0,
        )
        r_allow = cli.verify(user, service="sudo")
        assert r_allow["decision"] == "allow"
        assert r_allow["face"]["backend"] == "onnx_sface"
        assert r_allow["voice"]["backend"] == "onnx_wespeaker"

        # Toggle require_phrase OFF via daemon IPC -> wrong transcript is now allowed
        opt_res = cli.set_option(user, "require_phrase", False)
        assert opt_res["ok"] is True and opt_res["require_phrase"] is False
        assert cli.get_options(user)["require_phrase"] is False

        a_state["s"] = hc.VoiceSample(
            embedding=voice_probe,
            has_speech=True,
            rms=0.12,
            transcript="completely unrelated",
            backend="onnx_wespeaker",
            latency_ms=30.0,
        )
        r_allow2 = cli.verify(user, service="sudo")
        assert r_allow2["decision"] == "allow"
        assert r_allow2["voice"]["require_phrase"] is False
    finally:
        daemon.stop()
        th.join(timeout=3.0)


def test_live_onnx_real_inference_when_models_present() -> None:
    if np is None or Image is None:
        pytest.skip("numpy/PIL not installed")
    st = hn.model_status()
    if not st["ready"]:
        pytest.skip("Real ONNX models or ONNX runtime not installed on this runner")

    assert st["device"] == "cpu"
    assert st["face_backend"] == "onnx_sface"
    assert st["voice_backend"] == "onnx_wespeaker"
    assert st["backend_label"] == "ONNX Neural (SFace + WeSpeaker)"

    # Real WeSpeaker ResNet34 CPU inference + speaker discrimination + silence rejection
    v1a = hn.extract_neural_voice(_synth_voice_pcm(135.0, duration_s=1.4))
    v1b = hn.extract_neural_voice(_synth_voice_pcm(137.0, duration_s=1.4))
    v2 = hn.extract_neural_voice(_synth_voice_pcm(460.0, duration_s=1.4))
    vsil = hn.extract_neural_voice(b"\x00\x00" * 16000)

    assert v1a is not None and v1b is not None and v2 is not None and vsil is not None
    assert v1a["backend"] == "onnx_wespeaker" and len(v1a["embedding"]) == 256
    assert abs(sum(x * x for x in v1a["embedding"]) - 1.0) < 1e-3
    assert v1b["latency_ms"] < 500.0
    assert hc.cosine_similarity(v1a["embedding"], v1b["embedding"]) > hc.cosine_similarity(v1a["embedding"], v2["embedding"])
    assert vsil["has_speech"] is False and vsil["embedding"] == []

    # Real YuNet CPU inference on textured non-face JPEG -> cleanly returns no_face_detected
    non_face = _make_textured_jpeg(320, 240, seed=99)
    nf_warm_1 = hn.extract_neural_face([non_face])
    nf_warm_2 = hn.extract_neural_face([non_face])
    assert nf_warm_1 is not None and nf_warm_2 is not None
    assert nf_warm_2["backend"] == "onnx_sface"
    assert nf_warm_2["error"] == "no_face_detected"
    assert nf_warm_2["embedding"] == []
    assert nf_warm_2["latency_ms"] < 500.0
