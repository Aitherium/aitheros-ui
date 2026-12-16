"""Tests for native input_audio capture/WAV wrapping and STT fallback in awnix-fairy-voice."""
from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import io
import json
import struct
import sys
import urllib.error
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_fairy(name: str):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(LINUX_DIR / "awnix-fairy-voice"))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_pcm16_to_wav_bytes_and_payload_encoding():
    fv = _load_fairy("awnix_fairy_audio_wav")
    pcm = b"\x01\x00\xff\x7f" * 80  # 160 samples = 320 bytes
    wav = fv.pcm16_to_wav_bytes(pcm, sample_rate=16000, channels=1)
    assert len(wav) == 44 + len(pcm)
    assert wav[:4] == b"RIFF"
    assert wav[8:12] == b"WAVE"
    fmt_tag, ch, sr, byte_rate, blk_align, bps = struct.unpack("<HHIIHH", wav[20:36])
    assert (fmt_tag, ch, sr, byte_rate, blk_align, bps) == (1, 1, 16000, 32000, 2, 16)
    assert wav[36:40] == b"data"
    assert struct.unpack("<I", wav[40:44])[0] == len(pcm)
    # Idempotent when given an existing WAV container
    assert fv.pcm16_to_wav_bytes(wav, sample_rate=16000, channels=1) == wav

    ia_wav = fv.build_input_audio_payload(pcm, audio_format="wav")
    assert ia_wav["format"] == "wav"
    assert ia_wav["sample_rate"] == 16000
    assert ia_wav["channels"] == 1
    assert base64.b64decode(ia_wav["data"]) == wav

    ia_pcm = fv.build_input_audio_payload(pcm, audio_format="pcm16")
    assert ia_pcm["format"] == "pcm16"
    assert base64.b64decode(ia_pcm["data"]) == pcm


def test_ask_aither_agent_sends_input_audio_when_ready(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    fv = _load_fairy("awnix_fairy_audio_native")
    monkeypatch.setenv("AWNIX_NATIVE_AUDIO", "1")
    monkeypatch.delenv("AWNIX_FAIRY_AUDIO_MODE", raising=False)
    monkeypatch.setattr(fv, "_read_daemon_token", lambda: "local-test-token")
    monkeypatch.setattr(fv, "_probe_local_audio_ready", lambda timeout=0.6, force=False: True)
    monkeypatch.setattr(fv, "_fetch_primary_thread_hydration", lambda **kw: "")
    monkeypatch.setattr(fv, "_fetch_active_session_context", lambda **kw: "")
    monkeypatch.setattr(fv, "_user_profile_context_line", lambda: "")
    monkeypatch.setattr(fv, "_mirror_fairy_turn_to_mesh_thread", lambda *a, **kw: None)
    monkeypatch.setattr(fv, "VOICE_SENSE_CFG_FILE", tmp_path / "missing-voice-sense.json")

    stt_calls: List[Any] = []
    monkeypatch.setattr(fv, "_transcribe_pcm", lambda *a, **kw: (stt_calls.append(a), "unused")[1])

    seen_requests: List[Dict[str, Any]] = []

    class _Resp:
        def __init__(self, body: Dict[str, Any]):
            self._raw = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=10.0):
        url = req.full_url
        if url.endswith("/chat"):
            hdrs = {k.lower(): v for k, v in req.header_items()}
            seen_requests.append({
                "url": url,
                "token": hdrs.get("x-aither-local-token"),
                "body": json.loads(req.data.decode("utf-8")),
            })
            return _Resp({"response": "Heard your tone clearly.", "tool_calls": [], "model": "aitherzeal-35b"})
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(fv.urllib.request, "urlopen", fake_urlopen)

    pcm = b"\x10\x00" * 320
    res = fv._ask_aither_agent("", raw_pcm=pcm, audio_format="wav", session_id="s-audio")
    assert res is not None
    assert res["reply"] == "Heard your tone clearly."
    assert len(stt_calls) == 0
    assert len(seen_requests) == 1
    assert seen_requests[0]["token"] == "local-test-token"
    body = seen_requests[0]["body"]
    assert body["message"] == ""
    assert body["input_audio"]["format"] == "wav"
    assert body["input_audio"]["sample_rate"] == 16000
    assert body["input_audio"]["channels"] == 1
    assert base64.b64decode(body["input_audio"]["data"]).startswith(b"RIFF")


def test_ask_aither_agent_falls_back_to_stt_on_audio_unavailable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    fv = _load_fairy("awnix_fairy_audio_fb")
    monkeypatch.setenv("AWNIX_NATIVE_AUDIO", "1")
    monkeypatch.delenv("AWNIX_FAIRY_AUDIO_MODE", raising=False)
    monkeypatch.setattr(fv, "_read_daemon_token", lambda: "local-test-token")
    monkeypatch.setattr(fv, "_probe_local_audio_ready", lambda timeout=0.6, force=False: None)
    monkeypatch.setattr(fv, "_fetch_primary_thread_hydration", lambda **kw: "")
    monkeypatch.setattr(fv, "_fetch_active_session_context", lambda **kw: "")
    monkeypatch.setattr(fv, "_user_profile_context_line", lambda: "")
    monkeypatch.setattr(fv, "_mirror_fairy_turn_to_mesh_thread", lambda *a, **kw: None)
    monkeypatch.setattr(fv, "VOICE_SENSE_CFG_FILE", tmp_path / "missing-voice-sense.json")
    monkeypatch.setattr(fv, "_transcribe_pcm", lambda frames, **kw: "check gpu temp")

    seen_bodies: List[Dict[str, Any]] = []

    class _Resp:
        def __init__(self, body: Dict[str, Any]):
            self._raw = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=10.0):
        url = req.full_url
        if url.endswith("/chat"):
            body = json.loads(req.data.decode("utf-8"))
            seen_bodies.append(body)
            if "input_audio" in body:
                raise urllib.error.HTTPError(
                    url,
                    400,
                    "Bad Request",
                    hdrs={},  # type: ignore[arg-type]
                    fp=io.BytesIO(json.dumps({"error": {"code": "audio_unavailable"}}).encode("utf-8")),
                )
            return _Resp({"response": "GPU is 54 C.", "tool_calls": [], "model": "aitherzeal-35b"})
        raise AssertionError(f"unexpected url {url}")

    monkeypatch.setattr(fv.urllib.request, "urlopen", fake_urlopen)

    res = fv._ask_aither_agent("", raw_pcm=b"\x05\x00" * 320, audio_format="wav", session_id="s-fb")
    assert res is not None
    assert res["reply"] == "GPU is 54 C."
    assert len(seen_bodies) == 2
    assert "input_audio" in seen_bodies[0]
    assert "input_audio" not in seen_bodies[1]
    assert "check gpu temp" in seen_bodies[1]["message"]


def test_record_and_ask_native_audio_respects_stt_only_mode(monkeypatch: pytest.MonkeyPatch):
    fv = _load_fairy("awnix_fairy_audio_sttonly")
    monkeypatch.setenv("AWNIX_FAIRY_AUDIO_MODE", "stt_only")
    monkeypatch.setattr(fv, "_is_default_mic_muted", lambda: False)
    monkeypatch.setattr(fv, "_record_raw_pcm", lambda dur: (b"\x03\x00" * 320, None))
    monkeypatch.setattr(fv, "_read_daemon_token", lambda: "local-test-token")
    monkeypatch.setattr(fv, "_fetch_primary_thread_hydration", lambda **kw: "")
    monkeypatch.setattr(fv, "_fetch_active_session_context", lambda **kw: "")
    monkeypatch.setattr(fv, "_user_profile_context_line", lambda: "")
    monkeypatch.setattr(fv, "_mirror_fairy_turn_to_mesh_thread", lambda *a, **kw: None)
    monkeypatch.setattr(fv, "_transcribe_pcm", lambda frames, **kw: "open mission control")

    seen_bodies: List[Dict[str, Any]] = []

    class _Resp:
        def __init__(self, body: Dict[str, Any]):
            self._raw = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=10.0):
        body = json.loads(req.data.decode("utf-8"))
        seen_bodies.append(body)
        return _Resp({"response": "Opening Mission Control.", "tool_calls": [], "model": "aitherzeal-35b"})

    monkeypatch.setattr(fv.urllib.request, "urlopen", fake_urlopen)

    out = fv._record_and_ask_native_audio(duration_s=2.0)
    assert out["ok"] is True
    assert out["reply"] == "Opening Mission Control."
    assert len(seen_bodies) == 1
    assert "input_audio" not in seen_bodies[0]
    assert "open mission control" in seen_bodies[0]["message"]


def test_probe_local_audio_ready_accepts_audio_key(monkeypatch: pytest.MonkeyPatch):
    fv = _load_fairy("awnix_fairy_audio_health_key")

    class _Resp:
        def __init__(self, body: Dict[str, Any]):
            self._raw = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        fv.urllib.request,
        "urlopen",
        lambda req, timeout=1.0: _Resp({"status": "ok", "runtime": "rust-awzeal-d", "audio": True}),
    )
    assert fv._probe_local_audio_ready(force=True) is True

    monkeypatch.setattr(
        fv.urllib.request,
        "urlopen",
        lambda req, timeout=1.0: _Resp({"status": "ok", "runtime": "rust-awzeal-d", "audio": False}),
    )
    assert fv._probe_local_audio_ready(force=True) is False


def test_fast_runner_is_voice_turn_handles_multimodal_list_content():
    loader = importlib.machinery.SourceFileLoader(
        "awsh_fast_runner_mm", str(LINUX_DIR / "awsh_fast_runner.py")
    )
    spec = importlib.util.spec_from_loader("awsh_fast_runner_mm", loader)
    assert spec is not None
    fr = importlib.util.module_from_spec(spec)
    sys.modules["awsh_fast_runner_mm"] = fr
    loader.exec_module(fr)

    is_v1, q1 = fr._is_voice_turn([
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "[Voice mode on awnix0 — reply concisely.]\nWhat is my status?"},
                {"type": "input_audio", "input_audio": {"data": "AAAA", "format": "wav"}},
            ],
        }
    ])
    assert is_v1 is True
    assert q1 == "What is my status?"

    is_v2, q2 = fr._is_voice_turn([
        {
            "role": "user",
            "content": [
                {"type": "input_audio", "input_audio": {"data": "AAAA", "format": "wav"}},
            ],
        }
    ])
    assert is_v2 is True
    assert q2 == ""

    is_v3, q3 = fr._is_voice_turn([
        {
            "role": "user",
            "content": [{"type": "text", "text": "regular text prompt"}],
        }
    ])
    assert is_v3 is False
    assert q3 == "regular text prompt"

    import ast
    tree = ast.parse((LINUX_DIR / "awsh_fast_runner.py").read_text(encoding="utf-8"))
    fast_fn = next(
        n for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "_fast_stream_react"
    )
    assert fast_fn.args.kwarg is not None, "_fast_stream_react must accept **kwargs for input_audio/multimodal_content"
