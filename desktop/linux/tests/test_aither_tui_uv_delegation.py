"""Regression tests for desktop/linux/aither-tui uv awsh-tui delegation (no stale clone / hermes_cli)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
import sys


LINUX_DIR = Path(__file__).resolve().parents[1]
TUI_PATH = LINUX_DIR / "aither-tui"


def _load_tui(name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(TUI_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_aither_tui_source_has_no_hermes_cli_or_stale_clone_trap() -> None:
    src = TUI_PATH.read_text(encoding="utf-8")
    assert "hermes_cli" not in src
    assert "HERMES_BUNDLED_PLUGINS" not in src
    assert 'home / ".local" / "share" / "awsh-tui"' not in src
    assert "git" not in src or "git clone" not in src


def test_aither_tui_delegates_to_uv_tool_without_cloning_local_share(tmp_path: Path, monkeypatch) -> None:
    tui = _load_tui("aither_tui_uv_delegation_test")
    home = tmp_path / "home"
    home.mkdir()

    # Plant a retired ~/.local/share/awsh-tui binary — must be ignored
    stale = home / ".local" / "share" / "awsh-tui" / ".venv" / "bin" / "awsh"
    stale.parent.mkdir(parents=True)
    stale.write_text("#!/bin/sh\necho STALE\n", encoding="utf-8")

    uv_awsh = home / ".local" / "share" / "uv" / "tools" / "awsh-tui" / "bin" / "awsh"
    uv_awsh.parent.mkdir(parents=True)
    uv_awsh.write_text("#!/bin/sh\necho UV_AWSH\n", encoding="utf-8")

    monkeypatch.setattr(tui, "_home", lambda override=None: home)
    monkeypatch.setattr(tui, "resolve_llm_endpoint", lambda: {
        "label": "Local awzeal-d (:10000)",
        "base_url": "http://127.0.0.1:10000/v1",
        "root_url": "http://127.0.0.1:10000",
        "model": "aitherzeal-35b-5070",
        "models": ["aitherzeal-35b-5070"],
        "ssl_verify": True,
        "live": True,
    })

    seen: list[tuple[str, list[str], dict[str, str]]] = []
    monkeypatch.setattr(tui.os, "execvpe", lambda exe, argv, env: seen.append((exe, argv, env)))

    rc = tui.main(["--version"])
    assert rc == 0
    assert len(seen) == 1
    exe, argv, env = seen[0]
    assert exe == str(uv_awsh)
    assert argv == [str(uv_awsh), "--version"]
    assert "HERMES_BUNDLED_PLUGINS" not in env
    assert not (home / ".local" / "share" / "awsh-tui" / ".git").exists()


def test_aither_tui_rejects_stale_awsh_bin_override(tmp_path: Path, monkeypatch) -> None:
    tui = _load_tui("aither_tui_reject_stale_test")
    home = tmp_path / "home"
    home.mkdir()
    stale = home / ".local" / "share" / "awsh-tui" / ".venv" / "bin" / "awsh"
    stale.parent.mkdir(parents=True)
    stale.write_text("#!/bin/sh\necho STALE\n", encoding="utf-8")

    monkeypatch.setenv("AWSH_BIN", str(stale))
    monkeypatch.setattr(tui.shutil, "which", lambda _name: None)
    assert tui.find_installed_awsh(home) is None
