"""Tests for Fairy Fly-Over Active-Context Reading (awnix-fairy-voice + awnix-read-aloud)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import socket
import stat
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
FAIRY_BIN = LINUX_DIR / "awnix-fairy-voice"
READ_ALOUD_BIN = LINUX_DIR / "awnix-read-aloud"


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_parse_cursorpos_and_unix_socket_query(tmp_path: Path):
    mod = _load_script("awnix_fairy_ctx_mod", FAIRY_BIN)
    assert mod.parse_cursorpos("1248, 612") == (1248, 612)
    assert mod.parse_cursorpos("  -10, 42\n") == (-10, 42)
    assert mod.parse_cursorpos("garbage") == (0, 0)

    # Spin up a real AF_UNIX mock Hyprland socket (zero hyprctl subprocesses)
    sig = "test_sig_123"
    hypr_dir = tmp_path / "hypr" / sig
    hypr_dir.mkdir(parents=True)
    sock_path = hypr_dir / ".socket.sock"

    responses = {
        "cursorpos": "840, 420",
        "j/activewindow": json.dumps({"class": "code", "title": "awnix-fairy-voice — AitherOS"}),
        "j/monitors": json.dumps([{"x": 0, "y": 0, "width": 2560, "height": 1440, "scale": 1.0, "focused": True}]),
    }

    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    srv.listen(8)
    srv.settimeout(2.0)

    def _serve():
        for _ in range(3):
            try:
                conn, _ = srv.accept()
            except Exception:
                break
            with conn:
                cmd = conn.recv(1024).decode("utf-8", errors="replace").strip()
                conn.sendall(responses.get(cmd, "").encode("utf-8"))

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    try:
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(tmp_path), "HYPRLAND_INSTANCE_SIGNATURE": sig}):
            ctx = mod.query_hypr_active_context()
    finally:
        t.join(timeout=2.0)
        srv.close()

    assert ctx["cursor"] == [840, 420]
    assert ctx["window_class"] == "code"
    assert ctx["window_title"] == "awnix-fairy-voice — AitherOS"
    assert ctx["monitor"]["width"] == 2560
    assert ctx["monitor"]["height"] == 1440


def test_compute_orb_perch_clamping_and_edge_flip():
    mod = _load_script("awnix_fairy_ctx_mod", FAIRY_BIN)
    # Center cursor -> perch to the right and slightly above
    px, py = mod.compute_orb_perch((500, 400), mon_x=0, mon_y=0, mon_w=1920, mon_h=1080, orb_w=136, orb_h=68)
    assert px == 528
    assert py == 378

    # Near right edge -> flips to the left of cursor without clipping offscreen
    px_r, py_r = mod.compute_orb_perch((1890, 500), mon_x=0, mon_y=0, mon_w=1920, mon_h=1080, orb_w=136, orb_h=68)
    assert px_r < 1890 - 136
    assert 12 <= px_r <= 1920 - 136 - 12

    # Near top-left corner -> clamps below Waybar top_pad (38) and edge_pad (12)
    px_tl, py_tl = mod.compute_orb_perch((5, 5), mon_x=0, mon_y=0, mon_w=1920, mon_h=1080, orb_w=136, orb_h=68)
    assert px_tl >= 12
    assert py_tl >= 38

    # Secondary monitor offset -> returns monitor-local coordinates
    px_m2, py_m2 = mod.compute_orb_perch((2320, 300), mon_x=1920, mon_y=0, mon_w=1920, mon_h=1080, orb_w=136, orb_h=68)
    assert px_m2 == 428
    assert py_m2 == 278


def test_atomic_0600_write_freshness_and_phonetic_free_storage(tmp_path: Path):
    mod = _load_script("awnix_fairy_ctx_mod", FAIRY_BIN)
    state_file = tmp_path / "fairy-active-context.json"

    sample_text = "Aitherium AitherOS awnix awdesk TypeError in handle_request()"
    hypr_ctx = {
        "cursor": [640, 360],
        "window_class": "kitty",
        "window_title": "AitherOS Terminal",
        "monitor": {"x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0},
    }
    written = mod.read_and_save_active_context(
        state_path=state_file,
        allow_ocr=False,
        hypr_ctx=hypr_ctx,
        selection_override=sample_text,
    )

    assert state_file.is_file()
    mode = stat.S_IMODE(state_file.stat().st_mode)
    assert mode == 0o600, f"expected 0600 permissions, got {oct(mode)}"

    disk = json.loads(state_file.read_text(encoding="utf-8"))
    assert disk["text"] == sample_text
    assert disk["selection"] == sample_text
    assert disk["window_class"] == "kitty"
    assert disk["window_title"] == "AitherOS Terminal"
    assert disk["cursor"] == [640, 360]
    assert isinstance(disk["ts"], float) and disk["ts"] > 0

    # Strictly phonetic-free: brand words must stay display text, never TTS phonetics
    assert "Aitherium" in disk["text"]
    assert "AitherOS" in disk["text"]
    assert "awnix" in disk["text"]
    assert "Eye-theer" not in disk["text"]
    assert "Awe-nix" not in disk["text"]

    # Fresh (< 90s) loads cleanly
    fresh = mod.load_fresh_active_context(max_age_s=90.0, state_path=state_file, now=written["ts"] + 45.0)
    assert fresh is not None
    assert fresh["selection"] == sample_text
    block = mod.format_active_context_block(fresh)
    assert "[FAIRY ACTIVE-CONTEXT PEEK]" in block
    assert "TypeError in handle_request()" in block

    # Stale (>= 90s) is rejected
    stale = mod.load_fresh_active_context(max_age_s=90.0, state_path=state_file, now=written["ts"] + 91.0)
    assert stale is None


def test_sensitive_window_privacy_guard(tmp_path: Path):
    mod = _load_script("awnix_fairy_ctx_mod", FAIRY_BIN)
    state_file = tmp_path / "fairy-active-context.json"

    rec = mod.read_and_save_active_context(
        state_path=state_file,
        allow_ocr=False,
        hypr_ctx={
            "cursor": [200, 200],
            "window_class": "Bitwarden",
            "window_title": "Bitwarden — Master Password",
        },
        selection_override="super-secret-password-123",
    )
    assert rec.get("redacted") is True
    assert rec["text"] == ""
    assert rec["selection"] == ""
    assert "super-secret" not in state_file.read_text(encoding="utf-8")
    assert mod.load_fresh_active_context(max_age_s=90.0, state_path=state_file) is None


def test_deictic_context_query_matching():
    mod = _load_script("awnix_fairy_ctx_mod", FAIRY_BIN)
    for q in [
        "what is this error?",
        "fix this for me",
        "can you explain what I'm reading?",
        "summarize what's here",
        "read this highlighted section",
    ]:
        assert mod.is_deictic_context_query(q) is True, f"expected deictic match for {q!r}"

    for q in [
        "what time is it in Tokyo?",
        "check GPU temperature on Spark",
        "list open decision cards",
    ]:
        assert mod.is_deictic_context_query(q) is False, f"unexpected deictic match for {q!r}"


def test_read_aloud_toggle_triggers_fairy_peek():
    mod = _load_script("awnix_read_aloud_mod", READ_ALOUD_BIN)
    with (
        mock.patch.object(mod, "_stop_speaking", return_value=False),
        mock.patch.object(mod, "_get_primary_selection", return_value="Hello Aitherium"),
        mock.patch.object(mod, "_osd"),
        mock.patch.object(mod, "_speak_async") as m_speak,
        mock.patch.object(mod, "_trigger_fairy_peek") as m_peek,
    ):
        rc = mod.cmd_toggle()
    assert rc == 0
    m_peek.assert_called_once()
    m_speak.assert_called_once_with("Hello Aitherium")
