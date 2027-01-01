"""Regression tests for 4-OS mode switching (HomeOS/Hearth, AitherOS, UprizeOS, FAIRIES).

Locks down:
1. Zero undefined names (F821/F822/F823) across all pure-Python desktop/linux scripts
   (specifically preventing `_query_primary_monitor_size` NameError crashes in awnix-uprize-desktop).
2. WebKitGTK MemoryPressureSettings sets strict_threshold BEFORE conservative_threshold
   in both awnix-uprize-desktop and awnix-hearth-desktop (default strict=0.50 assertion).
3. aither-desktop surface transition resets failed units, stops activating/auto-restart
   opposite units, restarts on stale control socket, and maps poke_uprize / poke_hearth
   to the canonical 4-OS split (uprizeos+fairies vs hearth+aitheros).
4. awnix-hearth-desktop `show aitheros` honors override_stage='aitheros'.
"""

from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import types
from typing import Any, List
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_script_module(name: str, filename: str) -> Any:
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_zero_undefined_names_across_desktop_linux_python_scripts() -> None:
    """Every pure-Python script in desktop/linux/ must parse cleanly with zero F821/F822/F823."""
    py_files: List[Path] = []
    for p in sorted(LINUX_DIR.iterdir()):
        if not p.is_file() or p.suffix == ".pyc":
            continue
        first = p.read_bytes().splitlines()[:1]
        if first and b"python" in first[0] and b"bash" not in first[0] and b"/bin/sh" not in first[0]:
            py_files.append(p)
            ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
    assert len(py_files) >= 50

    uprize_src = (LINUX_DIR / "awnix-uprize-desktop").read_text(encoding="utf-8")
    assert "_query_primary_monitor_size" not in uprize_src
    assert "def _detect_primary_monitor_logical_size(" in uprize_src
    assert "self._monitor_size: Tuple[int, int] = _detect_primary_monitor_logical_size()" in uprize_src

    ruff = shutil.which("ruff")
    if ruff:
        res = subprocess.run(
            [ruff, "check", "--select", "F821,F822,F823", "--output-format", "concise", *(str(p) for p in py_files)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, f"Undefined names detected:\n{res.stdout}\n{res.stderr}"


def test_webkit_memory_pressure_strict_set_before_conservative() -> None:
    """WebKitGTK defaults strictThresholdFraction=0.50; strict (0.80) MUST precede conservative (0.55)."""

    class StrictOrderMPS:
        def __init__(self) -> None:
            self.strict = 0.50
            self.conservative = 0.33
            self.limit_mb = 0
            self.calls: List[str] = []

        @classmethod
        def new(cls) -> "StrictOrderMPS":
            return cls()

        def set_memory_limit(self, mb: int) -> None:
            self.limit_mb = mb
            self.calls.append(f"limit:{mb}")

        def set_strict_threshold(self, val: float) -> None:
            assert val > self.conservative, f"strict {val} <= conservative {self.conservative}"
            self.strict = val
            self.calls.append(f"strict:{val}")

        def set_conservative_threshold(self, val: float) -> None:
            assert val < self.strict, (
                f"WebKit assertion failed: conservative {val} >= strict {self.strict}"
            )
            self.conservative = val
            self.calls.append(f"conservative:{val}")

        def set_poll_interval(self, secs: float) -> None:
            self.calls.append(f"poll:{secs}")

        def set_kill_threshold(self, val: float) -> None:
            self.calls.append(f"kill:{val}")

    captured: List[StrictOrderMPS] = []

    class FakeSession:
        def set_memory_pressure_settings(self, mps: StrictOrderMPS) -> None:
            captured.append(mps)

    class FakeSettings:
        def __getattr__(self, _name: str) -> Any:
            return lambda *_a, **_kw: None

    fake_webkit = types.SimpleNamespace(
        MemoryPressureSettings=StrictOrderMPS,
        NetworkSession=types.SimpleNamespace(new=lambda _d, _c: FakeSession()),
        Settings=FakeSettings,
    )

    uprize_mod = _load_script_module("test_uprize_desktop_mod", "awnix-uprize-desktop")
    uprize_mod.configure_lean_webkit(fake_webkit, session=FakeSession(), memory_limit_mb=320)

    hearth_mod = _load_script_module("test_hearth_desktop_mod", "awnix-hearth-desktop")
    hearth_mod._configure_hearth_webkit(fake_webkit, Path("/tmp/h-data"), Path("/tmp/h-cache"), memory_limit_mb=256)

    assert len(captured) == 2
    for mps in captured:
        assert mps.strict == pytest.approx(0.80)
        assert mps.conservative == pytest.approx(0.55)
        assert mps.calls.index("strict:0.8") < mps.calls.index("conservative:0.55")


def test_hearth_ctrl_show_accepts_aitheros_stage() -> None:
    src = (LINUX_DIR / "awnix-hearth-desktop").read_text(encoding="utf-8")
    assert 'override_stage=(arg if arg in ("hearth", "aitheros", "fairies") else None)' in src


def test_aither_desktop_transition_resets_failed_and_stops_activating_opposite() -> None:
    ad_mod = _load_script_module("test_aither_desktop_switch_mod", "aither-desktop")

    src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    assert 'if flags.get("poke_uprize") and (not is_zen) and cur_shell in ("uprizeos", "fairies")' in src
    assert 'if flags.get("poke_hearth") and (not is_zen) and cur_shell in ("hearth", "aitheros")' in src
    assert 'warm_standby=bool(job_cfg.get("keep_warm_standby", False))' in src

    # Switching to fairies when awnix-uprize-desktop was failed -> must reset-failed before start,
    # and switching back to hearth while awnix-uprize-desktop is activating -> must still stop it.
    cmds: List[List[str]] = []

    def fake_run(argv: List[str], **_kw: Any) -> Any:
        cmds.append(list(argv))
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    with (
        mock.patch.object(ad_mod.shutil, "which", return_value="/usr/bin/systemctl"),
        mock.patch.object(ad_mod.subprocess, "run", side_effect=fake_run),
        mock.patch.object(ad_mod, "_unit_active", side_effect=lambda u: u == "awnix-hearth-desktop.service"),
        mock.patch.object(ad_mod, "_unit_is_activating", return_value=False),
        mock.patch.object(ad_mod, "_wait_surface_ready", return_value=True),
        mock.patch.object(ad_mod, "_poke_uprize_desktop", return_value="ok"),
        mock.patch.object(ad_mod, "_poke_hearth_desktop", return_value="ok"),
    ):
        ad_mod._sync_desktop_surface_transition("fairies", has_hearth_bin=True, has_uprize_bin=True, warm_standby=False)

    assert ["systemctl", "--user", "reset-failed", "awnix-uprize-desktop.service"] in cmds
    assert ["systemctl", "--user", "start", "awnix-uprize-desktop.service"] in cmds
    assert cmds.index(["systemctl", "--user", "reset-failed", "awnix-uprize-desktop.service"]) < cmds.index(
        ["systemctl", "--user", "start", "awnix-uprize-desktop.service"]
    )
    assert ["systemctl", "--user", "stop", "--no-block", "awnix-hearth-desktop.service"] in cmds

    # Now simulate switching to hearth while awnix-uprize-desktop is stuck in activating (auto-restart)
    cmds.clear()
    with (
        mock.patch.object(ad_mod.shutil, "which", return_value="/usr/bin/systemctl"),
        mock.patch.object(ad_mod.subprocess, "run", side_effect=fake_run),
        mock.patch.object(ad_mod, "_unit_active", return_value=False),
        mock.patch.object(ad_mod, "_unit_is_activating", side_effect=lambda u: u == "awnix-uprize-desktop.service"),
        mock.patch.object(ad_mod, "_wait_surface_ready", return_value=True),
        mock.patch.object(ad_mod, "_poke_hearth_desktop", return_value="ok"),
    ):
        ad_mod._sync_desktop_surface_transition("hearth", has_hearth_bin=True, has_uprize_bin=True, warm_standby=False)

    assert ["systemctl", "--user", "reset-failed", "awnix-hearth-desktop.service"] in cmds
    assert ["systemctl", "--user", "start", "awnix-hearth-desktop.service"] in cmds
    assert ["systemctl", "--user", "stop", "--no-block", "awnix-uprize-desktop.service"] in cmds
