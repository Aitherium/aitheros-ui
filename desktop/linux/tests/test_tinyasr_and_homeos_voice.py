"""Tests for TinyASR local CPU STT, TTS voice.json routing, fairy phantom-audio guard, and HomeOS/UprizeOS /api/voice/*."""
from __future__ import annotations

import ast
import base64
import importlib.machinery
import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_mod(name: str, filename: str):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(LINUX_DIR / filename))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _stt_serve_source() -> str:
    text = (LINUX_DIR / "awnix-voice").read_text(encoding="utf-8")
    start = text.index("cmd_stt_serve() {")
    body = text[start:]
    heredoc = body.index("<<'PY'\n") + len("<<'PY'\n")
    end = body.index("\nPY\n", heredoc)
    return body[heredoc:end]


def test_tinyasr_phonetic_normalization_and_multipart_audio_field():
    src = _stt_serve_source()
    tree = ast.parse(src)
    names = {
        "_AITHER_PHONETIC_RULES",
        "_normalize_aither_asr_text",
        "_extract_file_bytes",
    }
    keep = [
        node for node in tree.body
        if (isinstance(node, ast.FunctionDef) and node.name in names)
        or (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in node.targets))
    ]
    ns: Dict[str, Any] = {"re": re}
    exec(compile(ast.Module(body=keep, type_ignores=[]), "stt_tinyasr_helpers", "exec"), ns)

    norm = ns["_normalize_aither_asr_text"]
    assert norm("Hey either, open the terminal") == "Hey Aither, open the terminal"
    assert norm("Use Al Dive to click search") == "Use awdive to click search"
    assert norm("Use our dive to check Home OS") == "Use awdive to check HomeOS"
    assert norm("Ask Demirg to check Home Os") == "Ask Demiurge to check HomeOS"
    assert norm("Switch to Up Rise OS") == "Switch to UprizeOS"
    # General English "either" without greeting stays untouched
    assert norm("Pick either option one or two") == "Pick either option one or two"

    extract = ns["_extract_file_bytes"]
    body = (
        b"--bnd\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"u.webm\"\r\n"
        b"Content-Type: audio/webm\r\n\r\nWEBMBYTES\r\n--bnd--\r\n"
    )
    assert extract("multipart/form-data; boundary=bnd", body) == b"WEBMBYTES"


def test_uprize_desktop_voice_endpoints_and_awdive_dispatch(monkeypatch: pytest.MonkeyPatch):
    mod = _load_mod("awnix_uprize_voice_test", "awnix-uprize-desktop")

    # 1. Multipart audio extraction
    mp = (
        b"--TESTB\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"clip.webm\"\r\n"
        b"Content-Type: audio/webm\r\n\r\nAUDIODATA\r\n"
        b"--TESTB\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\nen\r\n--TESTB--\r\n"
    )
    raw, fname, lang = mod._voice_extract_audio_payload("multipart/form-data; boundary=TESTB", mp)
    assert raw == b"AUDIODATA"
    assert fname == "clip.webm"
    assert lang == "en"

    # 2. JSON audio_base64 extraction
    jraw = json.dumps({"audio_base64": base64.b64encode(b"RIFF1234").decode(), "format": "wav"}).encode()
    raw2, fname2, _ = mod._voice_extract_audio_payload("application/json", jraw)
    assert raw2 == b"RIFF1234"
    assert fname2 == "utterance.wav"

    # 3. handle_voice_hear proxies to :10004
    class _Resp:
        def __init__(self, payload: Dict[str, Any]):
            self._b = json.dumps(payload).encode()

        def read(self) -> bytes:
            return self._b

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        mod.urllib.request,
        "urlopen",
        lambda req, timeout=10.0: _Resp({"text": "Switch to HomeOS", "backend": "local_tinyasr_cpu", "model": "en-ru-uk.tzf", "elapsed_ms": 34}),
    )
    code, res = mod.handle_voice_hear("application/json", jraw)
    assert code == 200
    assert res["ok"] is True
    assert res["success"] is True
    assert res["text"] == "Switch to HomeOS"
    assert res["backend"] == "local_tinyasr_cpu"

    # 4. handle_voice_synthesize proxies to :10004/synthesize
    monkeypatch.setattr(
        mod.urllib.request,
        "urlopen",
        lambda req, timeout=10.0: _Resp({"audio_base64": base64.b64encode(b"RIFFWAV").decode(), "backend": "awzeal_chatterbox_trt", "voice": "chatterbox:hearth"}),
    )
    scode, sres = mod.handle_voice_synthesize({"text": "HomeOS ready.", "household": True})
    assert scode == 200
    assert sres["success"] is True
    assert sres["format"] == "wav"
    assert base64.b64decode(sres["audio_base64"]) == b"RIFFWAV"

    # 5. handle_voice_command_dispatch routes explicit awdive goals to dispatch_awdive_request
    seen = []
    monkeypatch.setattr(
        mod,
        "dispatch_awdive_request",
        lambda body, **kw: (seen.append(body), {"ok": True, "action": body["action"], "prompt": body.get("prompt", "")})[1],
    )
    ccode, cres = mod.handle_voice_command_dispatch({"text": "Hey Aither, use awdive to click the search bar"})
    assert ccode == 200
    assert cres["intent"] == "awdive_drive"
    assert seen and seen[0]["action"] == "drive" and "search bar" in seen[0]["prompt"]


def test_fairy_voice_does_not_emit_phantom_native_audio_on_clean_empty_stt(monkeypatch: pytest.MonkeyPatch):
    fv = _load_mod("awnix_fairy_phantom_guard", "awnix-fairy-voice")
    monkeypatch.setattr(
        fv.subprocess,
        "check_output",
        lambda *a, **kw: json.dumps({"text": "", "backend": "local_tinyasr_cpu"}),
    )
    txt, stt_ok = fv._transcribe_pcm_with_status([b"\x00\x00" * 1600], snr_db=8.0, tier="full")
    assert txt == ""
    assert stt_ok is True


def test_hearth_desktop_parses_cleanly_with_voice_routes():
    src = (LINUX_DIR / "awnix-hearth-desktop").read_text(encoding="utf-8")
    ast.parse(src)
    assert '"/api/voice/status"' in src
    assert '"/api/voice/hear"' in src
    assert '"/api/voice/synthesize"' in src
    assert '"/api/voice/command"' in src
    assert '"set_enable_media_stream"' in src
    assert '"set_enable_webaudio"' in src
    assert "UserMediaPermissionRequest" in src


def test_fast_runner_keeps_search_tools_call_tool_and_awdive_eager_on_voice_turns():
    import sys

    sys.path.insert(0, str(LINUX_DIR))
    import awsh_fast_runner as fr

    # 1. _desktop_prioritise_mcp_specs pins awdive_* into top 16 right after delegation
    fake_specs = (
        [{"name": "relay_a2a_delegate", "description": "delegate"}]
        + [{"name": f"awm_tool_{i}", "description": "memory"} for i in range(25)]
        + [
            {"name": "awdive_observe", "description": "Observe desktop window and screen"},
            {"name": "awdive_instant", "description": "Instant OS voice control"},
            {"name": "awdive_run", "description": "Drive desktop GUI"},
            {"name": "awdive_guide", "description": "Guide user on desktop"},
        ]
    )
    ordered_names = [s["name"] for s in fr._desktop_prioritise_mcp_specs(fake_specs)[:16]]
    assert ordered_names[0] == "relay_a2a_delegate"
    for tool_name in ("awdive_observe", "awdive_instant", "awdive_run", "awdive_guide"):
        assert tool_name in ordered_names

    # 2. _filter_tools_for_budget keeps search_tools, call_tool, and awdive_observe on voice turns
    big_tools = [
        {"type": "function", "function": {"name": n, "description": f"Tool {n} " + ("x" * 120), "parameters": {"type": "object", "properties": {}}}}
        for n in (
            ["shell_exec", "search_tools", "call_tool", "awdive_observe", "awdive_instant", "awdive_run", "web_search", "recall"]
            + [f"noise_tool_{i}" for i in range(40)]
        )
    ]
    voice_msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "[Voice mode on awnix] What window is focused right now?"},
    ]
    kept = fr._filter_tools_for_budget(big_tools, voice_msgs, char_budget=7200)
    kept_names = [t["function"]["name"] for t in (kept or [])]
    for required in ("shell_exec", "search_tools", "call_tool", "awdive_observe"):
        assert required in kept_names

    # 3. _is_voice_turn and _extract_voice_utterance ignore leading clock + trailing [MEMORY GRAPH]
    wrapped = (
        "[Current local time: Friday, January 01, 2027 11:18 AM PST]\n"
        "[Voice mode on HomeOS — reply in 1-3 concise spoken sentences.]\n"
        "What window is open on my screen right now?\n\n"
        "[MEMORY GRAPH] Facts you already know: audit old window Setup DeepSeek"
    )
    is_v, utt = fr._is_voice_turn([{"role": "user", "content": wrapped}])
    assert is_v is True
    assert utt == "What window is open on my screen right now?"
    assert fr._LIVE_DESKTOP_QUERY_RE.search(utt) is not None
