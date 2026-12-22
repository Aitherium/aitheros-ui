"""awnix-stt CPU budget (awnix0 2026-12-22 perf incident).

The warm Whisper daemon (`awnix-voice stt-serve`, :10004) averaged ~49 % CPU all day:
awnix-fairy-voice sends EVERY room utterance for wake-word gating, the awzeal-d posture
answered 404 for /v1/audio/transcriptions, and each clip then ran small.en on CPU with
8 CTranslate2 threads + 24 busy-waiting OpenBLAS threads and temperature-fallback
re-decodes (measured 14.1 CPU-seconds per 4 s clip, ~800 % peak).

These tests pin the fix: capped threads, OpenBLAS pinned to one thread, a cheap
ambient tier (base.en, <=2 threads, temperature 0, energy gate), a long cooldown when
awzeal has no STT route, verbose_json segments, and fairy-voice using the ambient tier
only outside conversations (re-asking the full tier once a wake word is heard).
"""

from __future__ import annotations

import ast
import io
import math
import re
import struct
import wave
from pathlib import Path

LINUX = Path(__file__).resolve().parents[1]
VOICE = LINUX / "awnix-voice"
FAIRY = LINUX / "awnix-fairy-voice"


def _stt_serve_source() -> str:
    text = VOICE.read_text(encoding="utf-8")
    start = text.index("cmd_stt_serve() {")
    body = text[start:]
    heredoc = body.index("<<'PY'\n") + len("<<'PY'\n")
    end = body.index("\nPY\n", heredoc)
    return body[heredoc:end]


def _load_helpers(names: list[str]) -> dict:
    """Exec only the named top-level defs/assignments of the stt-serve program (no faster_whisper)."""
    src = _stt_serve_source()
    tree = ast.parse(src)
    keep = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            keep.append(node)
        elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in node.targets):
            keep.append(node)
    mod = ast.Module(body=keep, type_ignores=[])
    ns: dict = {"os": __import__("os"), "re": re, "sys": __import__("sys")}
    exec(compile(mod, "stt_serve_helpers", "exec"), ns)  # noqa: S102 - test-only, repo source
    return ns


def _wav(samples: list[int], rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def test_stt_serve_program_parses():
    ast.parse(_stt_serve_source())


def test_thread_budget_is_capped_and_openblas_pinned_before_numpy():
    src = _stt_serve_source()
    assert "threads = min(8, os.cpu_count() or 4)" not in src
    assert re.search(r'threads = _env_int\("AWNIX_STT_THREADS", max\(1, min\(4,', src)
    assert re.search(r'AMBIENT_THREADS = _env_int\("AWNIX_STT_AMBIENT_THREADS", max\(1, min\(2,', src)
    blas = src.index('os.environ.setdefault(_blas_var, "1")')
    assert blas < src.index("from faster_whisper import WhisperModel"), "OpenBLAS must be pinned before numpy loads"
    assert '"OPENBLAS_NUM_THREADS"' in src


def test_ambient_tier_resolution_and_decode_options():
    ns = _load_helpers(["AMBIENT_TIER_NAMES", "_resolve_tier", "_transcribe_kwargs"])
    resolve = ns["_resolve_tier"]
    assert resolve({}, "", "ambient") == "ambient"
    assert resolve({}, "", "wake") == "ambient"
    assert resolve({"X-Awnix-Stt-Tier": "ambient"}, "", "") == "ambient"
    assert resolve({}, "tier=ambient&x=1", "") == "ambient"
    assert resolve({}, "", "") == "full"
    assert resolve({}, "", "full") == "full"
    amb = ns["_transcribe_kwargs"]("ambient", "")
    assert amb["temperature"] == 0.0, "no temperature-fallback re-decodes on room noise"
    assert amb["without_timestamps"] is True
    assert amb["condition_on_previous_text"] is False
    assert amb["vad_filter"] is True and amb["beam_size"] == 1
    full = ns["_transcribe_kwargs"]("full", "AitherOS")
    assert full["initial_prompt"] == "AitherOS"
    assert len(full["temperature"]) <= 3 and full["condition_on_previous_text"] is False


def test_energy_gate_rms():
    ns = _load_helpers(["_pcm_rms"])
    rms = ns["_pcm_rms"]
    assert rms(_wav([8] * 16000)) < 60.0
    tone = [int(3000 * math.sin(2 * math.pi * 300 * i / 16000)) for i in range(16000)]
    assert rms(_wav(tone)) > 1000.0
    assert rms(b"") == 0.0


def test_ambient_model_defaults_and_unsupported_awzeal_cooldown():
    src = _stt_serve_source()
    assert 'AMBIENT_MODEL = (os.environ.get("AWNIX_STT_AMBIENT_MODEL", "base.en")' in src
    assert 'AMBIENT_MIN_RMS = float(os.environ.get("AWNIX_STT_AMBIENT_MIN_RMS", "60"))' in src
    assert 'AWNIX_AWZEAL_STT_UNSUPPORTED_COOLDOWN_S", "600.0"' in src
    assert "exc.code in (404, 405, 501)" in src
    # the ambient model is evicted when idle just like the full one
    assert "evicted idle ambient WhisperModel" in src
    # verbose_json carries the confidence fields awnix-fairy-voice gates on
    assert '"no_speech_prob": float(getattr(s, "no_speech_prob"' in src
    assert '"avg_logprob": float(getattr(s, "avg_logprob"' in src


def test_fairy_voice_uses_ambient_tier_outside_conversations():
    src = FAIRY.read_text(encoding="utf-8")
    ast.parse(src)
    assert '"-F", f"tier={\'ambient\' if tier == \'ambient\' else \'full\'}",' in src
    assert 'tier="full" if (active_convo or not REQUIRE_WAKEWORD) else "ambient"' in src
    # a wake word heard on the cheap tier is re-transcribed at full accuracy
    assert 'if tier == "ambient" and txt and _WAKE_RE.search(txt):' in src
