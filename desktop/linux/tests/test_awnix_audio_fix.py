"""Tests for awnix_audio_fix & awnix-mic-fix (AMD Ryzen ACP DMIC repair, friendly names, VU meter)."""
from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_audio_fix as af


def _make_stereo_sine(freq: float = 440.0, frames: int = 4800, rate: int = 48000, invert_right: bool = False, amp_l: float = 0.25, amp_r: float = 0.25) -> bytes:
    out = bytearray()
    for i in range(frames):
        s = math.sin(2.0 * math.pi * freq * i / rate)
        lv = max(-32767, min(32767, int(round(s * amp_l * 32767))))
        rv = max(-32767, min(32767, int(round((-s if invert_right else s) * amp_r * 32767))))
        out.extend(struct.pack("<hh", lv, rv))
    return bytes(out)


def test_friendly_device_names_eliminate_cryptic_and_truncated_labels() -> None:
    name, hint = af.friendly_device_name(
        "alsa_input.pci-0000_c3_00.5-platform-acp-pdm-mach.stereo-fallback",
        "Audio Coprocessor Stereo",
        media_class="Audio/Source",
    )
    assert name == "Built-in Array Mic"
    assert "ACP" in hint

    name, hint = af.friendly_device_name(
        "alsa_input.pci-0000_c3_00.6.analog-stereo",
        "Ryzen HD Audio Controller Analog Stereo",
        media_class="Audio/Source",
    )
    assert name == "Headset / 3.5mm Mic"
    assert "Analog" in hint
    assert "Stere" not in name

    name, hint = af.friendly_device_name(
        "alsa_output.pci-0000_c3_00.6.analog-stereo",
        "Ryzen HD Audio Controller Analog Stereo",
        media_class="Audio/Sink",
    )
    assert name == "Built-in Speakers / Jack"

    name, hint = af.friendly_device_name(
        "aither_echo_cancel_source",
        "Aither Clean Mic (WebRTC AEC+NS+AGC)",
        media_class="Audio/Source",
    )
    assert name == "Aither Clean Mic"
    assert "AEC" in hint


def test_parse_pw_dump_includes_acp_dmic_and_aec_filter_source() -> None:
    dump = [
        {
            "id": 1,
            "type": "PipeWire:Interface:Metadata",
            "props": {"metadata.name": "default"},
            "metadata": [
                {"key": "default.audio.sink", "value": {"name": "alsa_output.pci-0000_c3_00.6.analog-stereo"}},
                {"key": "default.audio.source", "value": {"name": "alsa_input.pci-0000_c3_00.5-platform-acp-pdm-mach.stereo-fallback"}},
            ],
        },
        {
            "id": 68,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "suspended",
                "props": {
                    "media.class": "Audio/Sink",
                    "node.name": "alsa_output.pci-0000_c3_00.6.analog-stereo",
                    "node.description": "Ryzen HD Audio Controller Analog Stereo",
                },
                "params": {"Props": [{"mute": False, "channelVolumes": [0.125, 0.125]}]},
            },
        },
        {
            "id": 84,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "suspended",
                "props": {
                    "media.class": "Audio/Source",
                    "node.name": "alsa_input.pci-0000_c3_00.5-platform-acp-pdm-mach.stereo-fallback",
                    "node.description": "Audio Coprocessor Stereo",
                    "alsa.card_name": "acp-pdm-mach",
                },
                "params": {"Props": [{"mute": True, "channelVolumes": [0.9, 0.9]}]},
            },
        },
        {
            "id": 36,
            "type": "PipeWire:Interface:Node",
            "info": {
                "state": "suspended",
                "props": {
                    "media.class": "Audio/Source",
                    "node.name": "aither_echo_cancel_source",
                    "node.description": "Aither Clean Mic (WebRTC AEC+NS+AGC)",
                    "node.virtual": "true",
                },
                "params": {"Props": [{"mute": False, "channelVolumes": [1.0, 1.0]}]},
            },
        },
    ]
    sinks, sources = af.parse_pw_dump_devices(dump, default_sink_vol=(45, False), default_source_vol=(97, True))
    assert len(sinks) == 1
    assert sinks[0]["friendly_name"] == "Built-in Speakers / Jack"
    assert sinks[0]["is_default"] is True
    assert sinks[0]["volume_pct"] == 45

    assert len(sources) == 2
    assert sources[0]["id"] == "84"
    assert sources[0]["friendly_name"] == "Built-in Array Mic"
    assert sources[0]["is_acp_dmic"] is True
    assert sources[0]["muted"] is True
    assert sources[1]["id"] == "36"
    assert sources[1]["friendly_name"] == "Aither Clean Mic"
    assert sources[1]["is_aec_filter"] is True


def test_parse_wpctl_status_fallback_includes_filters_source() -> None:
    sample = """
Audio
 ├─ Sinks:
 │  *   68. Ryzen HD Audio Controller Analog Stereo [vol: 0.45]
 ├─ Sources:
 │      71. Ryzen HD Audio Controller Analog Stereo [vol: 1.00]
 │  *   84. Audio Coprocessor Stereo [vol: 0.97 MUTED]
 ├─ Filters:
 │      36. aither_echo_cancel_source [Audio/Source]
Video
"""
    sinks, sources = af.parse_wpctl_status_devices(sample)
    assert len(sinks) == 1 and sinks[0]["friendly_name"] == "Built-in Speakers / Jack"
    assert len(sources) == 3
    names = {s["friendly_name"] for s in sources}
    assert {"Built-in Array Mic", "Aither Clean Mic", "Headset / 3.5mm Mic"} == names
    acp = next(s for s in sources if s["id"] == "84")
    assert acp["muted"] is True and acp["is_default"] is True


def test_stereo_phase_inversion_and_healthy_detection() -> None:
    healthy = af.analyze_stereo_pcm(_make_stereo_sine(invert_right=False))
    assert healthy["corr"] > 0.95
    assert healthy["phase_inverted"] is False
    assert healthy["dead_channel"] == "none"

    inverted = af.analyze_stereo_pcm(_make_stereo_sine(invert_right=True))
    assert inverted["corr"] < -0.95
    assert inverted["phase_inverted"] is True
    assert inverted["rms_mono"] < 1e-4

    silent = af.analyze_stereo_pcm(b"\x00\x00\x00\x00" * 512)
    assert silent["dead_channel"] == "both"
    assert silent["phase_inverted"] is False


def test_vu_meter_muted_vs_live() -> None:
    pcm = _make_stereo_sine(amp_l=0.3, amp_r=0.3)
    live = af.compute_vu_from_pcm(pcm, muted=False)
    assert live["muted"] is False
    assert live["level"] > 0.5
    assert live["dbfs"] > -25.0

    muted = af.compute_vu_from_pcm(pcm, muted=True)
    assert muted["muted"] is True
    assert muted["level"] == 0.0
    assert muted["dbfs"] == -60.0


def test_wireplumber_and_phase_rule_generation_and_revert(tmp_path: Path) -> None:
    wp_rule = tmp_path / "wp" / "51-amd-acp-mic-fix.conf"
    pw_rule = tmp_path / "pw" / "61-amd-acp-phase-fix.conf"

    af.write_wireplumber_rule(rule_path=wp_rule)
    af.write_phase_fix_rule("alsa_input.pci-0000_c3_00.5-platform-acp-pdm-mach.stereo-fallback", rule_path=pw_rule)

    assert wp_rule.is_file()
    wp_txt = wp_rule.read_text(encoding="utf-8")
    assert "acp-pdm-mach" in wp_txt and "priority.session = 2600" in wp_txt

    assert pw_rule.is_file()
    pw_txt = pw_rule.read_text(encoding="utf-8")
    assert "aither_acp_phase_fixed_mic" in pw_txt and "audio.position = [ FL ]" in pw_txt

    rev = af.revert_fix(wp_rule_path=wp_rule, pw_rule_path=pw_rule)
    assert rev["ok"] is True
    assert not wp_rule.exists() and not pw_rule.exists()


def test_probe_mic_signal_discards_acp_startup_pop(monkeypatch) -> None:
    # First 300ms = identical loud L+R wake pop (+29000); steady-state after 300ms = inverted stereo!
    pop_bytes = _make_stereo_sine(freq=100.0, frames=14400, rate=48000, invert_right=False, amp_l=0.9, amp_r=0.9)
    steady_inv = _make_stereo_sine(freq=440.0, frames=24000, rate=48000, invert_right=True, amp_l=0.1, amp_r=0.1)
    monkeypatch.setattr(af, "capture_pcm_bytes", lambda *a, **kw: (pop_bytes + steady_inv, None))
    res = af.probe_mic_signal("acp-test", duration_s=0.5, skip_warmup_s=0.30)
    assert res["ok"] is True
    assert res["phase_inverted"] is True
    assert res["corr"] < -0.90
