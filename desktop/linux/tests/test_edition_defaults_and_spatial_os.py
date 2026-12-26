"""Tests for 3-edition defaults (HomeOS->GobboNet, AitherOS->awcopilot, UprizeOS->Spatial OS)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    sys.dont_write_bytecode = True
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_progression_stages_edition_defaults() -> None:
    ad = _load("aither_desktop_editions_test", "aither-desktop")
    stages = ad.PROGRESSION_STAGES

    # HomeOS (Hearth) -> GobboNet default
    assert stages["hearth"]["default_ai"] == "gobbonet"
    assert stages["hearth"]["default_ai_url"] == "http://127.0.0.1:4196"
    assert "awnix-gobbonet.service" in stages["hearth"]["default_services"]

    # AitherOS -> awcopilot default
    assert stages["aitheros"]["default_ai"] == "awcopilot"
    assert "awnix-right-handle.service" in stages["aitheros"]["default_services"]

    # UprizeOS -> Full Spatial OS (gesture + voice + agentic + A2UI + MCP-to-UI + awkit)
    up = stages["uprizeos"]
    assert up["default_ai"] == "spatial-agentic"
    assert {"spatial_3d", "gestures", "voice", "agentic", "a2ui", "mcp_to_ui", "awkit"} <= set(up["capabilities"])
    for svc in ("awnix-gestures.service", "awnix-a2ui-host.service", "awdive.service", "awnix-stt.service", "awnix-xr.service"):
        assert svc in up["default_services"]


def test_hearth_shell_profiles_and_uprize_spatial_api() -> None:
    hearth_src = (LINUX_DIR / "awnix-hearth-desktop").read_text(encoding="utf-8")
    assert '"default_ai": "gobbonet"' in hearth_src
    assert '"default_ai": "awcopilot"' in hearth_src
    assert '"gobbonet": [str(lbin / "awnix-gobbonet")]' in hearth_src
    assert '"awcopilot": [str(lbin / "awdesk")]' in hearth_src

    uprize_src = (LINUX_DIR / "awnix-uprize-desktop").read_text(encoding="utf-8")
    for route in ('"/api/spatial/"', '"/api/spatial/capabilities"', '"/api/spatial/gesture"', '"/api/spatial/voice-command"', '"/api/mcp-ui/project"'):
        assert route in uprize_src
