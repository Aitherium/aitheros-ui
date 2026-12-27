"""Unit tests for AitherOS Waybar Senses & Audio Trio XR / Hand-Cam integration."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parents[1]
SHELL_MODE_PATH = LINUX_DIR / "awnix-shell-mode"


def _load_shell_mode():
    loader = importlib.machinery.SourceFileLoader("awnix_shell_mode_mod", str(SHELL_MODE_PATH))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_trio_pill_shows_hand_cam_and_xr_glass_badges() -> None:
    mod = _load_shell_mode()
    with (
        mock.patch.object(mod, "_wpctl_vol", side_effect=[(80, False), (50, False)]),
        mock.patch.object(mod, "_read_fairy_alerts_enabled", return_value=True),
        mock.patch.object(mod, "_is_dictate_running", return_value=False),
        mock.patch.object(mod, "_read_vision_config", return_value={"enabled": True}),
        mock.patch.object(mod, "_vision_level_of", return_value="ondemand"),
        mock.patch.object(
            mod,
            "_xr_read_live_state",
            return_value={
                "online": True,
                "glasses_mode": True,
                "cam_running": True,
                "cam_device": "/dev/video0",
                "cam_pose": "point",
                "xreal_connected": True,
            },
        ),
    ):
        pill = mod.trio_pill_payload()
    assert "✋" in pill["text"]
    assert "🥽" in pill["text"]
    assert pill["class"] == "full"
    assert "Hand Cam: LIVE (/dev/video0 · point)" in pill["tooltip"]
    assert "XR: OLED Glass ON" in pill["tooltip"]
    assert "XR &amp; Hands" in pill["tooltip"]


def test_trio_pill_clean_when_xr_standby() -> None:
    mod = _load_shell_mode()
    with (
        mock.patch.object(mod, "_wpctl_vol", side_effect=[(70, False), (50, False)]),
        mock.patch.object(mod, "_read_fairy_alerts_enabled", return_value=True),
        mock.patch.object(mod, "_is_dictate_running", return_value=False),
        mock.patch.object(mod, "_read_vision_config", return_value={"enabled": True}),
        mock.patch.object(mod, "_vision_level_of", return_value="ondemand"),
        mock.patch.object(
            mod,
            "_xr_read_live_state",
            return_value={
                "online": True,
                "glasses_mode": False,
                "cam_running": False,
                "cam_device": "/dev/video0",
                "cam_pose": "idle",
                "xreal_connected": False,
            },
        ),
    ):
        pill = mod.trio_pill_payload()
    assert "✋" not in pill["text"]
    assert "🥽" not in pill["text"]
    assert pill["class"] == "quiet"
    assert "Hand Cam: Ready" in pill["tooltip"]


def test_awnix_xr_service_memory_ceiling_and_delegation() -> None:
    svc = (LINUX_DIR / "awnix-xr.service").read_text(encoding="utf-8")
    assert "MemoryHigh=1536M" in svc
    assert "MemoryMax=2G" in svc
    launcher = (LINUX_DIR / "awnix-xr").read_text(encoding="utf-8")
    assert "os.execv" in launcher and "AWNIX_XR_NO_DELEGATE" in launcher
