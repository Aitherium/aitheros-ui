"""Regression tests ensuring every Waybar custom pill tooltip emitted by awnix-shell-mode
is valid Pango XML (escaping raw &, <, > in static labels and dynamic fields like Wi-Fi SSIDs).
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load_shell_mode():
    path = LINUX_DIR / "awnix-shell-mode"
    loader = importlib.machinery.SourceFileLoader("awnix_shell_mode_tooltip_test", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _assert_valid_pango_tooltip(payload: dict, *, expect_amp: bool = True) -> None:
    tip = payload.get("tooltip") or ""
    assert tip, f"Empty tooltip in payload: {payload}"
    if expect_amp:
        assert "&amp;" in tip, f"Expected escaped &amp; in tooltip: {tip!r}"
    # Must parse cleanly as XML/Pango markup — raw '&', '<', '>' raise ParseError
    ET.fromstring(f"<markup>{tip}</markup>")


def test_trio_sysops_device_pills_escape_pango_markup():
    sm = _load_shell_mode()

    with mock.patch.object(sm, "_wpctl_vol", return_value=(85, False)), \
         mock.patch.object(sm, "_read_fairy_alerts_enabled", return_value=True), \
         mock.patch.object(sm, "_is_dictate_running", return_value=False), \
         mock.patch.object(sm, "_read_vision_config", return_value={"level": "ondemand"}):
        trio = sm.trio_pill_payload()
    _assert_valid_pango_tooltip(trio)
    assert "Senses &amp; Audio Trio" in trio["tooltip"]

    with mock.patch.object(sm, "_read_hw_telemetry", return_value=(14.7, 32.0, 46, 53)), \
         mock.patch.object(sm, "_read_active_posture", return_value="dual & <fast>"), \
         mock.patch.object(sm, "_probe_tcp_port", return_value=True), \
         mock.patch.object(sm, "_probe_local_harness", return_value=(True, 10002)), \
         mock.patch.object(sm, "_probe_pulse_health", return_value=(True, "Live")):
        sysops = sm.sysops_pill_payload()
    _assert_valid_pango_tooltip(sysops)
    assert "aw* Living OS Spine" in sysops["tooltip"]
    assert "Spine &amp; Mission Control" in sysops["tooltip"]
    assert "dual &amp; &lt;fast&gt;" in sysops["tooltip"]

    with mock.patch.object(sm, "_read_net_summary", return_value=("", "AT&T <5G>", True)), \
         mock.patch.object(sm, "_read_bt_summary", return_value=(True, 1)), \
         mock.patch.object(sm, "_read_battery_info", return_value=(14, "Charging")):
        device = sm.device_pill_payload()
    _assert_valid_pango_tooltip(device)
    assert "Device &amp; Power" in device["tooltip"]
    assert "AT&amp;T &lt;5G&gt;" in device["tooltip"]


def test_workspace_mic_vision_pills_escape_pango_markup():
    sm = _load_shell_mode()

    with tempfile.TemporaryDirectory(prefix="awnix-pango-ws-") as td:
        home = Path(td)
        cfg_dir = home / ".config" / "awnix"
        cfg_dir.mkdir(parents=True)
        (cfg_dir / "desktop.json").write_text(
            '{"brand": "R&D <Lab>", "slug": "rd", "tenant_id": "tnt_rd"}',
            encoding="utf-8",
        )
        ws = sm.workspace_pill_payload(cfg_path=cfg_dir / "desktop.json", home=home)
    _assert_valid_pango_tooltip(ws)
    assert "R&amp;D &lt;Lab&gt;" in ws["tooltip"]

    with mock.patch.object(sm, "_wpctl_vol", return_value=(50, False)), \
         mock.patch.object(sm, "_read_fairy_alerts_enabled", return_value=True), \
         mock.patch.object(sm, "_is_dictate_running", return_value=False):
        mic = sm.mic_pill_payload()
    _assert_valid_pango_tooltip(mic)

    for lvl in ("off", "ondemand", "screen", "camera", "full"):
        with mock.patch.object(sm, "_vision_level_of", return_value=lvl):
            vis = sm.vision_pill_payload()
        _assert_valid_pango_tooltip(vis, expect_amp=(lvl == "off"))
