"""Unit tests for Tracked Decision Work Threads (/api/threads, /interact, /escalate) & sidebar text sanitization."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import tempfile
from pathlib import Path


LINUX_DIR = Path(__file__).resolve().parent.parent
MC_BIN = LINUX_DIR / "awnix-mission-control-server"
SHELL_BIN = LINUX_DIR / "awnix-shell-mode"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_work_threads_interact_list_get_and_escalate():
    mc = _load("awnix_mc_threads_test", MC_BIN)
    with tempfile.TemporaryDirectory(prefix="awnix-threads-") as td:
        tdir = Path(td)
        res = mc._threads_interact(
            "d-test-1",
            {
                "title": "Ship Eigh-therium Release",
                "summary": "Review Aither OS build artifacts",
                "choice": "ship",
                "reply_text": "Ship it and verify",
                "actor": "david",
            },
            threads_dir=tdir,
            dispatch_async=False,
        )
        assert res["ok"] is True
        assert res["thread_id"] == "d-test-1"
        assert "/threads?id=d-test-1" in res["thread_url"]

        rows = mc._threads_list(threads_dir=tdir, include_remote=False)
        assert len(rows) == 1
        assert rows[0]["card_id"] == "d-test-1"
        assert rows[0]["title"] == "Ship Aitherium Release"
        assert rows[0]["status"] == "running"
        assert rows[0]["owner_choice"] == "ship"

        detail = mc._threads_get("d-test-1", threads_dir=tdir)
        assert detail is not None
        assert detail["summary"] == "Review AitherOS build artifacts"
        assert len(detail["messages"]) == 1

        esc = mc._threads_escalate("d-test-1", "antigravity", "needs deep refactor", threads_dir=tdir)
        assert esc["ok"] is True
        detail2 = mc._threads_get("d-test-1", threads_dir=tdir)
        assert detail2["status"] == "escalated"
        assert detail2["escalated_to"] == "antigravity"
        assert len(detail2["messages"]) == 2

        bad = mc._threads_escalate("d-test-1", "invalid-target", "", threads_dir=tdir)
        assert bad["ok"] is False


def test_sidebar_phonetic_sanitization_and_word_boundary_wrap():
    sm = _load("awnix_shell_sanitize_test", SHELL_BIN)
    assert sm.sanitize_sidebar_text("Eigh-therium Aither OS ready") == "Aitherium AitherOS ready"
    assert sm.sanitize_sidebar_text("eigh therium cloud") == "Aitherium cloud"

    # Never chop mid-word like 'Auto T' or 'TOKEN Us'
    short = sm.truncate_word_boundary("DISCORD BOT TOKEN Usage Auto Toggle", 22)
    assert short.endswith("…")
    assert not short.endswith("T…")
    assert not short.endswith("Us…")
    assert short == "DISCORD BOT TOKEN…"
