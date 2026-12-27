"""Pytest suite for awpredict visual surprise sensor, awnix-contextd /vision/*, awnix-fairy-voice vision routing, and awsh_fast_runner KV-prefix stability."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_mod(name: str, path: Path):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _make_test_jpeg(bg=(25, 30, 40), rect=None) -> bytes:
    """Create a tiny valid JPEG or synthetic bytes even if Pillow isn't installed on test host."""
    try:
        from PIL import Image, ImageDraw

        im = Image.new("RGB", (160, 120), bg)
        if rect is not None:
            d = ImageDraw.Draw(im)
            d.rectangle(rect, fill=(240, 210, 140))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
        return buf.getvalue()
    except Exception:
        # Pure-stdlib deterministic byte pattern fallback when PIL isn't installed
        base = bytes([bg[0] % 256, bg[1] % 256, bg[2] % 256] * 512)
        if rect is not None:
            return base[:400] + bytes([240, 210, 140] * 250) + base[1150:]
        return base


def test_visual_world_model_conforms_and_detects_surprise(tmp_path: Path):
    vp = _load_mod("awnix_vision_predict_test", LINUX_DIR / "awnix_vision_predict.py")
    wm = vp.VisualSurpriseWorldModel()
    assert wm.ok is True

    # Must conform to awpredict.contracts.WorldModel member set
    for member in ("ok", "observe", "encode", "predict", "surprise", "train_step", "plan", "save", "load"):
        assert hasattr(wm, member), f"missing WorldModel contract member: {member}"

    f0 = vp.extract_frame_features(_make_test_jpeg((25, 30, 40), rect=None))
    f1 = vp.extract_frame_features(_make_test_jpeg((25, 30, 40), rect=None))
    f_hand = vp.extract_frame_features(_make_test_jpeg((25, 30, 40), rect=[50, 15, 115, 105]))
    assert f0 is not None and f1 is not None and f_hand is not None

    for _ in range(6):
        wm.observe(f0, "camera:idle", f1)
    tr = wm.train_step()
    assert tr is not None and tr["n"] >= 6

    raw_same, z_same = wm.surprise_zscore(f0, "camera:idle", f1)
    raw_chg, z_chg = wm.surprise_zscore(f0, "camera:idle", f_hand)
    assert raw_chg > raw_same
    assert z_chg > z_same
    assert wm.plan(raw_same, z_same, 0.0)["action"] == "observe_silent"
    assert wm.plan(raw_chg, z_chg, 0.45)["action"] in ("look_vlm", "flag_attention")

    # Checkpoint round-trip stores ONLY numeric dynamics, never pixels
    ckpt = tmp_path / "wm.json"
    assert wm.save(str(ckpt)) is True
    raw_txt = ckpt.read_text(encoding="utf-8")
    assert "image" not in raw_txt and "jpeg" not in raw_txt
    wm2 = vp.VisualSurpriseWorldModel()
    assert wm2.load(str(ckpt)) is True


def test_coordinator_escalates_only_on_change_and_redacts_sensitive_screen(tmp_path: Path):
    vp = _load_mod("awnix_vision_predict_coord", LINUX_DIR / "awnix_vision_predict.py")
    vlm_calls: List[str] = []

    def fake_vlm(frame_bytes, prompt, **kwargs):
        vlm_calls.append(prompt)
        return {
            "ok": True,
            "text": json.dumps(
                {
                    "summary": "David is holding up two fingers in front of the laptop.",
                    "gesture_or_cue": "holding_up_fingers",
                    "attention_worthy": True,
                    "attention_reason": "User holding up two fingers toward camera",
                }
            ),
            "model": "aitherzeal-35b-dgx",
            "endpoint": "http://100.64.0.1:8124/v1/chat/completions",
            "latency_ms": 920,
        }

    coord = vp.VisionPredictCoordinator(
        config_path=tmp_path / "vision.json",
        checkpoint_path=tmp_path / "wm.json",
        vlm_fn=fake_vlm,
    )
    t0 = 10_000.0
    static_frame = _make_test_jpeg((25, 30, 40), rect=None)
    changed_frame = _make_test_jpeg((25, 30, 40), rect=[45, 10, 120, 110])

    # Baseline + static repeats -> ZERO VLM calls
    r0 = coord.evaluate_frame("camera", static_frame, now=t0)
    assert r0["baseline"] is True and r0["looked"] is False
    for i in range(4):
        rs = coord.evaluate_frame("camera", static_frame, now=t0 + 2.0 * (i + 1))
        assert rs["looked"] is False
    assert len(vlm_calls) == 0

    # Sudden gesture change after pacing window -> VLM called once and flagged!
    rc = coord.evaluate_frame("camera", changed_frame, now=t0 + 20.0)
    assert rc["looked"] is True
    assert rc["attention_worthy"] is True
    assert rc["gesture_or_cue"] == "holding_up_fingers"
    assert len(vlm_calls) == 1

    # Sensitive window redacts screen before any VLM call
    r_sens = coord.evaluate_frame(
        "screen",
        changed_frame,
        active_app="Bitwarden",
        active_title="Bitwarden Vault",
        now=t0 + 30.0,
    )
    assert r_sens["redacted"] is True and r_sens["looked"] is False
    assert len(vlm_calls) == 1

    # On-demand look_now respects sensitive window redaction for screen
    r_look_red = coord.look_now(
        "screen",
        "what's on my screen?",
        active_app="1Password",
        active_title="1Password",
        screen_capture_fn=lambda: changed_frame,
    )
    assert r_look_red["ok"] is False and r_look_red["redacted"] is True

    # On-demand camera look_now returns live grounded answer
    def fake_direct_vlm(frame_bytes, prompt, **kwargs):
        return {
            "ok": True,
            "text": "You're holding up two fingers.",
            "model": "aitherzeal-35b-dgx",
            "endpoint": "http://100.64.0.1:8124/v1/chat/completions",
            "latency_ms": 840,
        }

    coord._vlm_fn = fake_direct_vlm
    r_cam = coord.look_now(
        "camera",
        "How many fingers am I holding up?",
        camera_capture_fn=lambda: changed_frame,
    )
    assert r_cam["ok"] is True
    assert "two fingers" in r_cam["answer"].lower()


def test_contextd_vision_http_endpoints(tmp_path: Path):
    vp = _load_mod("awnix_vision_predict_http", LINUX_DIR / "awnix_vision_predict.py")
    cd = _load_mod("awnix_contextd_vis_http", LINUX_DIR / "awnix-contextd")
    changed_frame = _make_test_jpeg((20, 30, 50), rect=[40, 20, 120, 100])

    coord = vp.VisionPredictCoordinator(
        config_path=tmp_path / "vision.json",
        checkpoint_path=tmp_path / "wm.json",
        vlm_fn=lambda frame, prompt, **kw: {
            "ok": True,
            "text": "I see you holding up two fingers.",
            "model": "aitherzeal-35b-dgx",
            "endpoint": "http://100.64.0.1:8124/v1/chat/completions",
            "latency_ms": 750,
        },
    )
    # Monkeypatch capture helper on the coordinator's look_now for deterministic offline HTTP test
    orig_look_now = coord.look_now
    coord.look_now = lambda **kw: orig_look_now(camera_capture_fn=lambda: changed_frame, **kw)  # type: ignore[method-assign]

    bus = cd.ContextBus(vision_coord=coord)
    srv = cd.ReusableThreadingHTTPServer(("127.0.0.1", 0), cd._make_handler(bus))
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/context", timeout=2.0) as r:
            ctx = json.loads(r.read().decode())
            assert "vision" in ctx
            assert ctx["vision"]["world_model"] == "awpredict.VisualSurpriseWorldModel"

        req = urllib.request.Request(
            f"{base}/vision/look",
            data=json.dumps({"source": "camera", "prompt": "How many fingers am I holding up?"}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3.0) as r:
            res = json.loads(r.read().decode())
            assert res["ok"] is True
            assert "two fingers" in res["answer"].lower()

        req_cfg = urllib.request.Request(
            f"{base}/vision/config",
            data=json.dumps({"camera_watch_enabled": False}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_cfg, timeout=2.0) as r:
            cres = json.loads(r.read().decode())
            assert cres["ok"] is True and cres["config"]["camera_watch_enabled"] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_fairy_voice_visual_classification_and_context_formatting():
    fv = _load_mod("awnix_fairy_vis_test", LINUX_DIR / "awnix-fairy-voice")

    assert fv.classify_visual_query("Wait, can you see me?") == "camera"
    assert fv.classify_visual_query("How many fingers am I holding up?") == "camera"
    assert fv.classify_visual_query("Aither, how many fingers am I holding up?") == "camera"
    assert fv.classify_visual_query("What am I holding right now?") == "camera"
    assert fv.classify_visual_query("What's on my screen?") == "screen"
    assert fv.classify_visual_query("Fix this error on my screen") == "screen"
    assert fv.classify_visual_query("Check GPU temperature on Spark") is None

    assert fv.is_pure_visual_query("How many fingers am I holding up?") is True
    assert fv.is_pure_visual_query("Can you see me?") is True
    assert fv.is_pure_visual_query("Fix this error on my screen") is False

    lines = fv._format_vision_context_lines(
        {
            "enabled": True,
            "camera": {
                "age_s": 3.2,
                "summary": "David holding up two fingers",
                "gesture_or_cue": "holding_up_fingers",
                "z_score": 3.8,
            },
            "screen": {"age_s": 5.0, "summary": "Chromium showing Antigravity", "redacted": False, "z_score": 1.1},
            "recent_flags": [
                {"ts": time.time() - 2.0, "source": "camera", "attention_reason": "User holding up fingers"}
            ],
        }
    )
    joined = "\n".join(lines)
    assert "two fingers" in joined
    assert "holding_up_fingers" in joined
    assert "Visual attention flag" in joined


def test_awsh_fast_runner_prefix_stability_and_voice_utterance_extraction():
    fr = _load_mod("awsh_fast_runner_test", LINUX_DIR / "awsh_fast_runner.py")

    wrapped = (
        "[Voice mode on awnix0 — reply in 1-3 crisp spoken sentences, zero markdown.]\n"
        "Active card [d-123]: Kalshi Divergence — check and fix execution_mode\n"
        "Aither, how many fingers am I holding up?"
    )
    assert fr._extract_voice_utterance(wrapped) == "Aither, how many fingers am I holding up?"

    # System prompt (messages[0]) must stay 100% static across turns (no dynamic clock inside system!)
    msgs_a = [{"role": "system", "content": "You are Aither."}, {"role": "user", "content": wrapped}]
    out_a, _, mt_a = fr._fit_messages_and_tools(msgs_a, None, 4096, "http://100.64.0.2:8126/v1")
    assert "Current local time:" not in out_a[0]["content"]
    assert "Current local time:" in out_a[1]["content"]
    assert mt_a == 384  # voice-mode fast cap

    # Core tools remain in fixed canonical prefix order regardless of query wording
    fake_tools = [
        {"type": "function", "function": {"name": f"extra_tool_{i}", "description": "x" * 200}}
        for i in range(40)
    ] + [
        {"type": "function", "function": {"name": n, "description": f"core {n}"}}
        for n in ("decide", "shell_exec", "recall", "read_file", "aither_find_tools", "aither_call", "web_search")
    ]
    t1 = fr._filter_tools_for_budget(fake_tools, [{"role": "user", "content": "check disk space"}], char_budget=4000)
    t2 = fr._filter_tools_for_budget(fake_tools, [{"role": "user", "content": "how many fingers"}], char_budget=4000)
    assert t1 and t2
    names1 = [x["function"]["name"] for x in t1[:7]]
    names2 = [x["function"]["name"] for x in t2[:7]]
    assert names1 == names2 == [
        "shell_exec", "read_file", "aither_find_tools", "aither_call", "web_search", "recall", "decide"
    ]


def test_vision_endpoints_prefer_local_rtx5070_first(monkeypatch: pytest.MonkeyPatch):
    vp = _load_mod("awnix_vision_predict_localfirst", LINUX_DIR / "awnix_vision_predict.py")
    monkeypatch.delenv("AWVISION_URL", raising=False)
    monkeypatch.delenv("AWVISION_MODEL", raising=False)
    monkeypatch.setattr(vp, "_load_awvision_config", lambda: {})

    # When local :10000 reports vision=True, 127.0.0.1:10000 MUST be #1 ahead of any mesh peer
    monkeypatch.setattr(vp, "_probe_local_vision_health", lambda timeout=0.6: (True, "aitherzeal-35b-5070"))
    eps = vp.resolve_vision_endpoints(cfg={"endpoint": "", "model": ""})
    assert eps[0] == ("http://127.0.0.1:10000/v1/chat/completions", "aitherzeal-35b-5070")

    # When local :10000 has no vision and no mesh peers are configured, zero hardcoded 100.64.0.* probes exist
    monkeypatch.delenv("AWVISION_FALLBACK_URLS", raising=False)
    monkeypatch.delenv("AWNIX_SPARK_HOST", raising=False)
    monkeypatch.delenv("AWNIX_5090_HOST", raising=False)
    monkeypatch.setattr(vp, "_probe_local_vision_health", lambda timeout=0.6: (False, "bonsai-selfhost"))
    eps_unconf = vp.resolve_vision_endpoints(cfg={"endpoint": "", "model": ""})
    assert all("100.64.0." not in u for u, _ in eps_unconf)

    # When AWNIX_SPARK_HOST is configured and local :10000 has no vision, falls back cleanly to configured mesh peer
    monkeypatch.setenv("AWNIX_SPARK_HOST", "198.51.100.10")
    eps_fb = vp.resolve_vision_endpoints(cfg={"endpoint": "", "model": ""})
    assert all("127.0.0.1:10000" not in u for u, _ in eps_fb)
    assert eps_fb[0][0] == "http://198.51.100.10:8124/v1/chat/completions"
