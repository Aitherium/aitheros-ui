"""Regression tests for cross-device Decision Card auto-dismiss, host-local pairing filter, and Left Rail expedition cleanup."""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import py_compile
import signal
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent
FAIRY_PATH = LINUX_DIR / "awnix-fairy-voice"
SHELL_MODE_PATH = LINUX_DIR / "awnix-shell-mode"


def _load_fairy_module():
    loader = importlib.machinery.SourceFileLoader("awnix_fairy_voice_testmod", str(FAIRY_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_scripts_compile_and_have_strict_lf_endings():
    for path in (FAIRY_PATH, SHELL_MODE_PATH):
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"{path.name} must stay LF-only"
        py_compile.compile(str(path), doraise=True)


def test_foreign_host_local_pairing_card_filtered_on_awnix0():
    mod = _load_fairy_module()
    foreign_pairing = {
        "id": "card_pair_1",
        "title": "Allow awconnect?",
        "source": {"service": "awconnect-pairing", "host": "DESKTOP-EG38V5F"},
    }
    local_pairing = {
        "id": "card_pair_2",
        "title": "Allow awconnect?",
        "source": {"service": "awconnect-pairing", "host": "rtx5070-awnix0"},
    }
    normal_card = {
        "id": "card_normal_3",
        "title": "Approve prod rollout?",
        "source": {"service": "aither-ops", "host": "DESKTOP-EG38V5F"},
    }

    assert mod._is_foreign_host_local_card(foreign_pairing, local_host="rtx5070-awnix0") is True
    assert mod._is_foreign_host_local_card(local_pairing, local_host="rtx5070-awnix0") is False
    assert mod._is_foreign_host_local_card(normal_card, local_host="rtx5070-awnix0") is False


def test_reconcile_live_bubble_auto_dismisses_remotely_answered_card(tmp_path):
    mod = _load_fairy_module()
    state_file = tmp_path / "bubble-state.json"
    state_file.write_text(json.dumps({"pid": 43210, "card_id": "card_xyz", "shown_at": 100.0}), encoding="utf-8")

    killed = []

    def fake_kill(pid, sig):
        killed.append((pid, sig))

    misses = {}
    # Network failure never dismisses
    assert mod._reconcile_live_bubble([], False, misses, now=120.0, state_file=state_file, kill_fn=fake_kill) is None
    assert killed == []

    # Grace period protects fresh card
    assert mod._reconcile_live_bubble([], True, misses, now=101.0, state_file=state_file, kill_fn=fake_kill) is None
    assert killed == []

    # Still pending resets misses
    assert mod._reconcile_live_bubble([{"id": "card_xyz"}], True, misses, now=120.0, state_file=state_file, kill_fn=fake_kill) is None
    assert misses.get("card_xyz") == 0

    # Misses 1..3 wait for confirmation (required_misses=4 prevents premature dismissal)
    for ts in (125.0, 128.0, 131.0):
        assert mod._reconcile_live_bubble([], True, misses, now=ts, state_file=state_file, kill_fn=fake_kill) is None
        assert killed == []

    # 4th consecutive clean miss signals SIGUSR1 (live bubble handles its own state_file cleanup)
    dismissed = mod._reconcile_live_bubble([], True, misses, now=134.0, state_file=state_file, kill_fn=fake_kill)
    assert dismissed == "card_xyz"
    assert killed == [(43210, getattr(signal, "SIGUSR1", signal.SIGTERM))]
    assert state_file.exists()


def test_awnix_shell_mode_cleans_atlas_task_expedition_titles():
    src = SHELL_MODE_PATH.read_text(encoding="utf-8")
    assert "task_[a-z0-9_-]+" in src
    assert "Investigate:" in src
    ast.parse(src)
