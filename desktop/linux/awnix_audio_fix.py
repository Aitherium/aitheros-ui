#!/usr/bin/env python3
"""awnix_audio_fix — Native PipeWire AMD Ryzen ACP DMIC doctor, repair, friendly names & live VU meter.

Built for AitherOS / awnix (PipeWire + WirePlumber, zero PulseAudio requirement):
  - Maps cryptic/truncated ALSA names (`Audio Coprocessor Stereo`, `Ryzen HD Audio Controller Analog Stere`)
    to clean user-facing labels + hardware hints without mid-word truncation.
  - Discovers BOTH hardware `Audio/Source`/`Audio/Sink` nodes and PipeWire filter-chain nodes
    (such as `aither_echo_cancel_source` / "Aither Clean Mic (WebRTC AEC+NS+AGC)") via `pw-dump`
    with a `wpctl status` fallback.
  - Detects default-source mute drift, zero/low gain, dead channels, L/R stereo phase inversion
    (`corr < -0.60`), and generates/reverts WirePlumber 0.5 rules at
    `~/.config/wireplumber/wireplumber.conf.d/51-amd-acp-mic-fix.conf`.
  - Streams live 16-bit PCM RMS/dBFS VU meter readings in memory (`pw-cat` / `pw-record`, zero disk files).
"""
from __future__ import annotations

import json
import math
import os
import re
import select
import shutil
import struct
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

WIREPLUMBER_CONF_DIR = Path.home() / ".config/wireplumber/wireplumber.conf.d"
WIREPLUMBER_ACP_RULE = WIREPLUMBER_CONF_DIR / "51-amd-acp-mic-fix.conf"
PIPEWIRE_CONF_DIR = Path.home() / ".config/pipewire/pipewire.conf.d"
PIPEWIRE_PHASE_FIX_RULE = PIPEWIRE_CONF_DIR / "61-amd-acp-phase-fix.conf"

PHASE_INVERSION_THRESHOLD = -0.60
MIN_ACTIVE_CHANNEL_RMS = 0.0008
MIN_HEALTHY_VOLUME_PCT = 45
DEFAULT_FIX_VOLUME_PCT = 90


def _run_cmd(
    argv: Sequence[str],
    *,
    timeout: float = 3.0,
) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"not found: {argv[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout:.1f}s"
    except OSError as exc:
        return 1, "", str(exc)


def _signal_waybar_audio() -> None:
    try:
        subprocess.Popen(
            ["pkill", "-RTMIN+10", "waybar"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def parse_wpctl_volume(raw: str) -> Tuple[int, bool]:
    """Parse `wpctl get-volume <target>` -> (percent 0..150, muted)."""
    m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)", raw or "")
    pct = int(round(float(m.group(1)) * 100.0)) if m else 50
    muted = "[MUTED]" in (raw or "").upper()
    return max(0, min(150, pct)), muted


def wpctl_get_volume(target: str = "@DEFAULT_AUDIO_SOURCE@") -> Tuple[int, bool]:
    rc, out, _ = _run_cmd(["wpctl", "get-volume", target], timeout=2.0)
    if rc != 0:
        return 50, False
    return parse_wpctl_volume(out)


def friendly_device_name(
    node_name: str,
    description: str,
    *,
    media_class: str = "",
    card_name: str = "",
    long_card_name: str = "",
) -> Tuple[str, str]:
    """Map raw PipeWire/ALSA node metadata to `(friendly_label, short_hint)` without mid-word clipping."""
    nn = (node_name or "").strip()
    desc = (description or "").strip()
    mc = (media_class or "").strip()
    cn = (card_name or "").strip()
    lcn = (long_card_name or "").strip()
    blob = f"{nn} {desc} {cn} {lcn}".lower()

    is_source = "source" in mc.lower() or "alsa_input" in nn.lower() or "bluez_input" in nn.lower()
    is_sink = "sink" in mc.lower() or "alsa_output" in nn.lower() or "bluez_output" in nn.lower()

    if "aither_echo_cancel_source" in blob or "aither clean mic" in blob:
        return ("Aither Clean Mic", "WebRTC AEC+NS")
    if "aither_echo_cancel_sink" in blob or "aither echo-canceled" in blob:
        return ("Aither Clean Speakers", "WebRTC AEC")

    if "acp-pdm-mach" in blob or "audio coprocessor" in blob or "acp_pdm" in blob or "amd-acp" in blob:
        return ("Built-in Array Mic", "AMD ACP DMIC")

    if "bluez_" in blob or "bluetooth" in blob:
        cleaned = re.sub(r"\s*\((?:handsfree|headset|a2dp)[^)]*\)", "", desc, flags=re.I).strip()
        cleaned = cleaned or ("Bluetooth Mic" if is_source else "Bluetooth Audio")
        return (cleaned[:34], "Bluetooth")

    if "usb" in nn.lower() or "usb audio" in blob:
        cleaned = re.sub(
            r"\b(?:Analog|Digital)\s+(?:Stereo|Mono|Surround\s+\d\.\d)\b",
            "",
            desc,
            flags=re.I,
        ).strip(" -")
        cleaned = cleaned or ("USB Microphone" if is_source else "USB Audio")
        return (cleaned[:34], "USB Audio")

    if any(k in blob for k in ("radeon high definition", "gb206", "nvidia", "hdmi", "displayport")):
        if "gb206" in blob or "nvidia" in blob:
            return ("HDMI / DisplayPort Audio", "NVIDIA GPU")
        if "radeon" in blob:
            return ("HDMI / DisplayPort Audio", "AMD GPU")
        return ("HDMI / DisplayPort Audio", "Display")

    if any(k in blob for k in ("ryzen hd audio", "family 17h", "family 19h", "family 1ah", "hd-audio generic", "alc285", "alc2", "alc8")):
        if is_source and not is_sink:
            return ("Headset / 3.5mm Mic", "Analog Jack")
        return ("Built-in Speakers / Jack", "AMD HD Audio")

    # Generic cleanup: remove verbose ALSA boilerplate instead of slicing mid-word.
    cleaned = desc or nn or "Audio Device"
    cleaned = re.sub(r"\bDigital Stereo \(IEC958\)\b", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\bAnalog Stereo\b", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\bController\b", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -")
    if not cleaned:
        cleaned = desc or nn or "Audio Device"
    if len(cleaned) > 34:
        cleaned = cleaned[:33].rstrip() + "…"
    hint = "Filter" if "echo_cancel" in blob else ("Input" if is_source else "Output")
    return (cleaned, hint)


def _linear_to_cubic_pct(linear_vol: float) -> int:
    if linear_vol <= 0.0:
        return 0
    return max(0, min(150, int(round((linear_vol ** (1.0 / 3.0)) * 100.0))))


def _extract_node_props_volume(info: Dict[str, Any]) -> Tuple[int, bool]:
    params = info.get("params") or {}
    props_list = params.get("Props") or []
    muted = False
    vol_pct = 100
    for item in props_list:
        if not isinstance(item, dict):
            continue
        if "mute" in item:
            muted = bool(item.get("mute"))
        ch_vols = item.get("channelVolumes")
        if isinstance(ch_vols, list) and ch_vols:
            try:
                avg_lin = sum(float(v) for v in ch_vols) / len(ch_vols)
                vol_pct = _linear_to_cubic_pct(avg_lin)
            except (TypeError, ValueError):
                pass
        elif "volume" in item and not isinstance(ch_vols, list):
            try:
                vol_pct = _linear_to_cubic_pct(float(item["volume"]))
            except (TypeError, ValueError):
                pass
    return vol_pct, muted


def parse_pw_dump_devices(
    dump_objects: Sequence[Dict[str, Any]],
    *,
    default_sink_vol: Optional[Tuple[int, bool]] = None,
    default_source_vol: Optional[Tuple[int, bool]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse `pw-dump` JSON objects into enriched `(sinks, sources)` lists."""
    default_sink_name = ""
    default_source_name = ""

    for obj in dump_objects:
        if obj.get("type") != "PipeWire:Interface:Metadata":
            continue
        props = obj.get("props") or {}
        if props.get("metadata.name") != "default":
            continue
        for entry in obj.get("metadata") or []:
            if not isinstance(entry, dict):
                continue
            key = entry.get("key")
            val = entry.get("value")
            name = ""
            if isinstance(val, dict):
                name = str(val.get("name") or "")
            elif isinstance(val, str):
                try:
                    parsed = json.loads(val)
                    if isinstance(parsed, dict):
                        name = str(parsed.get("name") or "")
                except Exception:
                    name = val.strip()
            if key == "default.audio.sink" and name:
                default_sink_name = name
            elif key == "default.audio.source" and name:
                default_source_name = name

    sinks: List[Dict[str, Any]] = []
    sources: List[Dict[str, Any]] = []

    for obj in dump_objects:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        mc = str(props.get("media.class") or "")
        if mc not in ("Audio/Sink", "Audio/Source"):
            continue
        node_id = str(obj.get("id") or "")
        if not node_id.isdigit():
            continue
        node_name = str(props.get("node.name") or "")
        raw_desc = str(props.get("node.description") or props.get("node.nick") or node_name)
        card_name = str(props.get("alsa.card_name") or props.get("api.alsa.card.name") or "")
        long_card_name = str(props.get("alsa.long_card_name") or props.get("api.alsa.card.longname") or "")
        friendly, hint = friendly_device_name(
            node_name,
            raw_desc,
            media_class=mc,
            card_name=card_name,
            long_card_name=long_card_name,
        )
        vol_pct, muted = _extract_node_props_volume(info)
        is_def = (node_name == default_sink_name) if mc == "Audio/Sink" else (node_name == default_source_name)
        if is_def and mc == "Audio/Sink" and default_sink_vol is not None:
            vol_pct, muted = default_sink_vol
        if is_def and mc == "Audio/Source" and default_source_vol is not None:
            vol_pct, muted = default_source_vol
        blob = f"{node_name} {raw_desc} {card_name}".lower()
        channels = 2
        try:
            channels = int(props.get("audio.channels") or 2)
        except (TypeError, ValueError):
            channels = 2
        entry = {
            "id": node_id,
            "node_name": node_name,
            "raw_name": raw_desc,
            "friendly_name": friendly,
            "hint": hint,
            "media_class": mc,
            "is_default": is_def,
            "volume_pct": vol_pct,
            "muted": muted,
            "state": str(info.get("state") or "unknown"),
            "channels": channels,
            "card_name": card_name,
            "long_card_name": long_card_name,
            "is_acp_dmic": ("acp-pdm-mach" in blob or "audio coprocessor" in blob or "acp_pdm" in blob),
            "is_aec_filter": ("aither_echo_cancel" in blob or "echo-cancel" in blob),
            "is_virtual": str(props.get("node.virtual") or "").lower() == "true",
        }
        if mc == "Audio/Sink":
            sinks.append(entry)
        else:
            sources.append(entry)

    # Sort: default first, then ACP DMIC / Clean Mic, then hardware, then alphabetical
    def _sort_key(d: Dict[str, Any]) -> Tuple[int, int, int, str]:
        return (
            0 if d["is_default"] else 1,
            0 if d["is_acp_dmic"] else (1 if d["is_aec_filter"] else 2),
            1 if d["is_virtual"] else 0,
            d["friendly_name"].lower(),
        )

    sinks.sort(key=_sort_key)
    sources.sort(key=_sort_key)
    return sinks, sources


def parse_wpctl_status_devices(raw_status: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Fallback parser for `wpctl status` that includes both Sources/Sinks and Filters Audio/Source nodes."""
    sinks: List[Dict[str, Any]] = []
    sources: List[Dict[str, Any]] = []
    in_audio = False
    section = ""
    for raw in (raw_status or "").splitlines():
        s = raw.strip()
        if s.startswith("Audio"):
            in_audio = True
            continue
        if s.startswith("Video") or s.startswith("Settings"):
            in_audio = False
            continue
        if not in_audio:
            continue
        if "Sinks:" in s:
            section = "sinks"
            continue
        if "Sources:" in s:
            section = "sources"
            continue
        if "Filters:" in s:
            section = "filters"
            continue
        if s.endswith(":") and any(k in s for k in ("Devices:", "Streams:", "Endpoints:")):
            section = ""
            continue
        if section not in ("sinks", "sources", "filters"):
            continue
        cleaned = s.lstrip("│├└─ ").strip()
        is_def = cleaned.startswith("*")
        cleaned = cleaned.lstrip("* ").strip()
        if "." not in cleaned:
            continue
        dev_id, rest = cleaned.split(".", 1)
        dev_id = dev_id.strip()
        if not dev_id.isdigit():
            continue
        if section == "filters":
            if "[Audio/Source]" in rest:
                mc = "Audio/Source"
                name = rest.split("[Audio/Source]", 1)[0].strip()
            elif "[Audio/Sink]" in rest:
                mc = "Audio/Sink"
                name = rest.split("[Audio/Sink]", 1)[0].strip()
            else:
                continue
            vol_pct, muted = 100, False
        else:
            mc = "Audio/Sink" if section == "sinks" else "Audio/Source"
            muted = "MUTED" in rest.upper()
            m_vol = re.search(r"\[vol:\s*([0-9]+(?:\.[0-9]+)?)", rest)
            vol_pct = int(round(float(m_vol.group(1)) * 100.0)) if m_vol else 100
            name = rest.split("[vol:", 1)[0].strip()
        friendly, hint = friendly_device_name(name, name, media_class=mc)
        blob = name.lower()
        entry = {
            "id": dev_id,
            "node_name": name,
            "raw_name": name,
            "friendly_name": friendly,
            "hint": hint,
            "media_class": mc,
            "is_default": is_def,
            "volume_pct": max(0, min(150, vol_pct)),
            "muted": muted,
            "state": "unknown",
            "channels": 2,
            "card_name": "",
            "long_card_name": "",
            "is_acp_dmic": ("acp-pdm-mach" in blob or "audio coprocessor" in blob),
            "is_aec_filter": ("aither_echo_cancel" in blob or "echo-cancel" in blob),
            "is_virtual": section == "filters",
        }
        if mc == "Audio/Sink":
            sinks.append(entry)
        else:
            sources.append(entry)
    return sinks, sources


def list_audio_devices() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """List PipeWire sinks & sources with friendly names, hints, volume %, and synced mute state."""
    def_sink_vol = wpctl_get_volume("@DEFAULT_AUDIO_SINK@")
    def_src_vol = wpctl_get_volume("@DEFAULT_AUDIO_SOURCE@")

    if shutil.which("pw-dump"):
        rc, out, _ = _run_cmd(["pw-dump"], timeout=2.5)
        if rc == 0 and out.strip():
            try:
                objs = json.loads(out)
                if isinstance(objs, list):
                    sinks, sources = parse_pw_dump_devices(
                        objs,
                        default_sink_vol=def_sink_vol,
                        default_source_vol=def_src_vol,
                    )
                    if sinks or sources:
                        # If PipeWire metadata didn't explicitly carry default.audio.*, fall back to wpctl '*' markers.
                        if not any(s["is_default"] for s in sinks) or not any(s["is_default"] for s in sources):
                            rc_w, out_w, _ = _run_cmd(["wpctl", "status"], timeout=2.0)
                            if rc_w == 0:
                                ws, wsrc = parse_wpctl_status_devices(out_w)
                                def_sink_ids = {x["id"] for x in ws if x["is_default"]}
                                def_src_ids = {x["id"] for x in wsrc if x["is_default"]}
                                for item in sinks:
                                    if item["id"] in def_sink_ids:
                                        item["is_default"] = True
                                        item["volume_pct"], item["muted"] = def_sink_vol
                                for item in sources:
                                    if item["id"] in def_src_ids:
                                        item["is_default"] = True
                                        item["volume_pct"], item["muted"] = def_src_vol
                        return sinks, sources
            except Exception:
                pass

    rc, out, _ = _run_cmd(["wpctl", "status"], timeout=2.0)
    if rc == 0 and out.strip():
        sinks, sources = parse_wpctl_status_devices(out)
        for item in sinks:
            if item["is_default"]:
                item["volume_pct"], item["muted"] = def_sink_vol
        for item in sources:
            if item["is_default"]:
                item["volume_pct"], item["muted"] = def_src_vol
        return sinks, sources
    return [], []


def analyze_stereo_pcm(raw_pcm: bytes) -> Dict[str, Any]:
    """Analyze signed 16-bit little-endian stereo PCM for RMS, dBFS, dead channels, and L/R phase inversion."""
    n_frames = len(raw_pcm) // 4
    if n_frames < 16:
        return {
            "frames": n_frames,
            "rms_l": 0.0,
            "rms_r": 0.0,
            "rms_mono": 0.0,
            "rms_diff": 0.0,
            "peak_l": 0,
            "peak_r": 0,
            "dbfs": -60.0,
            "corr": 0.0,
            "phase_inverted": False,
            "channel_imbalance_db": 0.0,
            "dead_channel": "both",
            "clipping": False,
        }
    samples = struct.unpack(f"<{n_frames * 2}h", raw_pcm[: n_frames * 4])
    left = samples[0::2]
    right = samples[1::2]

    sum_l = 0.0
    sum_r = 0.0
    sq_l = 0.0
    sq_r = 0.0
    sq_m = 0.0
    sq_d = 0.0
    peak_l = 0
    peak_r = 0

    for l_val, r_val in zip(left, right):
        al = abs(l_val)
        ar = abs(r_val)
        if al > peak_l:
            peak_l = al
        if ar > peak_r:
            peak_r = ar
        sum_l += l_val
        sum_r += r_val
        sq_l += l_val * l_val
        sq_r += r_val * r_val
        m = 0.5 * (l_val + r_val)
        d = 0.5 * (l_val - r_val)
        sq_m += m * m
        sq_d += d * d

    inv_n = 1.0 / n_frames
    mean_l = sum_l * inv_n
    mean_r = sum_r * inv_n
    rms_l = math.sqrt(sq_l * inv_n) / 32768.0
    rms_r = math.sqrt(sq_r * inv_n) / 32768.0
    rms_mono = math.sqrt(sq_m * inv_n) / 32768.0
    rms_diff = math.sqrt(sq_d * inv_n) / 32768.0

    cov = 0.0
    var_l = 0.0
    var_r = 0.0
    for l_val, r_val in zip(left, right):
        dl = l_val - mean_l
        dr = r_val - mean_r
        cov += dl * dr
        var_l += dl * dl
        var_r += dr * dr
    denom = math.sqrt(var_l * var_r)
    corr = (cov / denom) if denom > 1e-9 else 0.0

    max_rms = max(rms_l, rms_r, rms_mono)
    dbfs = round(max(-60.0, 20.0 * math.log10(max(max_rms, 1e-6))), 1)

    both_active = rms_l >= MIN_ACTIVE_CHANNEL_RMS and rms_r >= MIN_ACTIVE_CHANNEL_RMS
    phase_inverted = bool(both_active and corr < PHASE_INVERSION_THRESHOLD)

    if peak_l == 0 and peak_r == 0:
        dead_channel = "both"
    elif peak_l == 0:
        dead_channel = "left"
    elif peak_r == 0:
        dead_channel = "right"
    else:
        dead_channel = "none"

    if rms_l > 1e-6 and rms_r > 1e-6:
        imbalance_db = round(abs(20.0 * math.log10(rms_l / rms_r)), 1)
    else:
        imbalance_db = 0.0

    return {
        "frames": n_frames,
        "rms_l": round(rms_l, 6),
        "rms_r": round(rms_r, 6),
        "rms_mono": round(rms_mono, 6),
        "rms_diff": round(rms_diff, 6),
        "peak_l": int(peak_l),
        "peak_r": int(peak_r),
        "dbfs": dbfs,
        "corr": round(corr, 4),
        "phase_inverted": phase_inverted,
        "channel_imbalance_db": imbalance_db,
        "dead_channel": dead_channel,
        "clipping": bool(peak_l >= 32000 or peak_r >= 32000),
    }


def compute_vu_from_pcm(raw_pcm: bytes, *, muted: bool = False) -> Dict[str, Any]:
    """Compute live VU meter metrics from 16-bit mono/stereo PCM bytes."""
    if muted:
        return {
            "rms": 0.0,
            "peak": 0.0,
            "dbfs": -60.0,
            "level": 0.0,
            "clipping": False,
            "muted": True,
            "ts": round(time.time(), 3),
        }
    n_samples = len(raw_pcm) // 2
    if n_samples < 4:
        return {
            "rms": 0.0,
            "peak": 0.0,
            "dbfs": -60.0,
            "level": 0.0,
            "clipping": False,
            "muted": False,
            "ts": round(time.time(), 3),
        }
    samples = struct.unpack(f"<{n_samples}h", raw_pcm[: n_samples * 2])
    sq = 0.0
    peak_i = 0
    for s in samples:
        a = abs(s)
        if a > peak_i:
            peak_i = a
        sq += s * s
    rms = math.sqrt(sq / n_samples) / 32768.0
    peak = peak_i / 32768.0
    dbfs = max(-60.0, 20.0 * math.log10(max(rms, 1e-6)))
    # Normalize -55 dBFS .. -4 dBFS into [0.0, 1.0] for responsive UI bar
    level = max(0.0, min(1.0, (dbfs + 55.0) / 51.0))
    return {
        "rms": round(rms, 6),
        "peak": round(peak, 4),
        "dbfs": round(dbfs, 1),
        "level": round(level, 3),
        "clipping": bool(peak_i >= 32000),
        "muted": False,
        "ts": round(time.time(), 3),
    }


def _build_capture_cmd(
    target: str,
    *,
    rate: int = 48000,
    channels: int = 2,
) -> Optional[List[str]]:
    if shutil.which("pw-cat"):
        cmd = [
            "pw-cat",
            "--record",
            "--format",
            "s16",
            "--rate",
            str(rate),
            "--channels",
            str(channels),
            "--raw",
        ]
        if target and target != "@DEFAULT_AUDIO_SOURCE@":
            cmd.extend(["--target", target])
        cmd.append("-")
        return cmd
    if shutil.which("pw-record"):
        cmd = [
            "pw-record",
            "--format",
            "s16",
            "--rate",
            str(rate),
            "--channels",
            str(channels),
        ]
        if target and target != "@DEFAULT_AUDIO_SOURCE@":
            cmd.extend(["--target", target])
        cmd.append("-")
        return cmd
    return None


def capture_pcm_bytes(
    target: str = "@DEFAULT_AUDIO_SOURCE@",
    *,
    duration_s: float = 0.8,
    rate: int = 48000,
    channels: int = 2,
) -> Tuple[bytes, Optional[str]]:
    """Capture bounded raw s16le PCM directly in RAM (never writes files to disk)."""
    cmd = _build_capture_cmd(target, rate=rate, channels=channels)
    if not cmd:
        return b"", "no_pipewire_recorder"
    bytes_target = int(max(0.1, duration_s) * rate * channels * 2)
    proc: Optional[subprocess.Popen[bytes]] = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
        )
        assert proc.stdout is not None
        buf = bytearray()
        deadline = time.monotonic() + max(0.6, duration_s + 0.8)
        while time.monotonic() < deadline and len(buf) < bytes_target:
            rem = max(0.05, deadline - time.monotonic())
            r, _, _ = select.select([proc.stdout], [], [], min(0.15, rem))
            if r:
                chunk = os.read(proc.stdout.fileno(), min(8192, bytes_target - len(buf)))
                if not chunk:
                    break
                buf.extend(chunk)
        raw = bytes(buf)
        # Strip optional RIFF/WAVE header if pw-record emitted WAV wrapper
        if raw.startswith(b"RIFF") and len(raw) > 44:
            data_idx = raw.find(b"data")
            if 0 < data_idx < 128:
                raw = raw[data_idx + 8 :]
        return raw, None
    except Exception as exc:
        return b"", str(exc)
    finally:
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=0.8)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def probe_mic_signal(
    target: str = "@DEFAULT_AUDIO_SOURCE@",
    *,
    duration_s: float = 0.75,
    skip_warmup_s: float = 0.30,
) -> Dict[str, Any]:
    """Capture stereo PCM and discard the AMD ACP wake-from-suspend DC pop before phase analysis."""
    total_dur = max(0.4, duration_s + max(0.0, skip_warmup_s))
    raw, err = capture_pcm_bytes(target, duration_s=total_dur, rate=48000, channels=2)
    if err or len(raw) < 64:
        return {
            "ok": False,
            "error": err or "empty_capture",
            "frames": 0,
            "phase_inverted": False,
            "corr": 0.0,
            "dbfs": -60.0,
        }
    trim_bytes = int(max(0.0, skip_warmup_s) * 48000 * 4)
    steady = raw[trim_bytes:] if len(raw) > trim_bytes + 4096 else raw
    stats = analyze_stereo_pcm(steady)
    stats["ok"] = True
    return stats


def sample_vu_once(
    target: str = "@DEFAULT_AUDIO_SOURCE@",
    *,
    duration_s: float = 0.12,
) -> Dict[str, Any]:
    _, muted = wpctl_get_volume(target)
    if muted:
        return compute_vu_from_pcm(b"", muted=True)
    raw, err = capture_pcm_bytes(target, duration_s=duration_s, rate=16000, channels=1)
    if err or not raw:
        res = compute_vu_from_pcm(b"", muted=False)
        if err:
            res["error"] = err
        return res
    return compute_vu_from_pcm(raw, muted=False)


def stream_vu_samples(
    target: str = "@DEFAULT_AUDIO_SOURCE@",
    *,
    duration_s: Optional[float] = None,
    chunk_ms: int = 80,
    stop_check: Optional[Callable[[], bool]] = None,
) -> Iterator[Dict[str, Any]]:
    """Yield live VU readings continuously from PipeWire until duration expires or stop_check() is True."""
    cmd = _build_capture_cmd(target, rate=16000, channels=1)
    start = time.monotonic()
    chunk_bytes = max(640, int(16000 * 2 * (max(30, chunk_ms) / 1000.0)))
    last_mute_poll = 0.0
    cached_muted = False

    if not cmd:
        while True:
            if stop_check and stop_check():
                break
            if duration_s is not None and (time.monotonic() - start) >= duration_s:
                break
            _, muted = wpctl_get_volume(target)
            yield compute_vu_from_pcm(b"", muted=muted)
            time.sleep(max(0.05, chunk_ms / 1000.0))
        return

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    first_chunk = True
    buf = bytearray()
    try:
        while True:
            if stop_check and stop_check():
                break
            if duration_s is not None and (time.monotonic() - start) >= duration_s:
                break
            now = time.monotonic()
            if (now - last_mute_poll) >= 0.45:
                _, cached_muted = wpctl_get_volume(target)
                last_mute_poll = now
            r, _, _ = select.select([fd], [], [], 0.12)
            if not r:
                if cached_muted:
                    yield compute_vu_from_pcm(b"", muted=True)
                continue
            data = os.read(fd, chunk_bytes)
            if not data:
                break
            buf.extend(data)
            if first_chunk and buf.startswith(b"RIFF") and len(buf) > 44:
                idx = buf.find(b"data")
                if 0 < idx < 128:
                    del buf[: idx + 8]
                first_chunk = False
            while len(buf) >= chunk_bytes:
                frame = bytes(buf[:chunk_bytes])
                del buf[:chunk_bytes]
                yield compute_vu_from_pcm(frame, muted=cached_muted)
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=0.8)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def render_wireplumber_acp_rule() -> str:
    """Render WirePlumber 0.5 SPA-JSON rule prioritizing AMD Ryzen ACP DMIC with friendly names."""
    return (
        "# Managed by AitherOS awnix-mic-fix (AMD Ryzen ACP DMIC priority + friendly names)\n"
        "monitor.alsa.rules = [\n"
        "  {\n"
        "    matches = [\n"
        "      { node.name = \"~alsa_input\\\\..*acp-pdm-mach.*\" }\n"
        "      { node.name = \"~alsa_input\\\\..*acp.*\" }\n"
        "      { media.class = \"Audio/Source\", node.description = \"~.*Audio Coprocessor.*\" }\n"
        "    ]\n"
        "    actions = {\n"
        "      update-props = {\n"
        "        priority.session = 2600\n"
        "        priority.driver = 2600\n"
        "        node.description = \"Built-in Array Mic (AMD ACP)\"\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "  {\n"
        "    matches = [\n"
        "      { node.name = \"~alsa_input\\\\..*analog-stereo.*\", media.class = \"Audio/Source\" }\n"
        "    ]\n"
        "    actions = {\n"
        "      update-props = {\n"
        "        node.description = \"Headset / 3.5mm Mic\"\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "]\n"
    )


def render_pipewire_phase_fix_rule(target_node_name: str) -> str:
    """Render PipeWire mono-left capture loopback rule to eliminate stereo L/R phase cancellation."""
    safe_target = (target_node_name or "alsa_input.pci-0000_c3_00.5-platform-acp-pdm-mach.stereo-fallback").replace('"', "")
    return (
        "# Managed by AitherOS awnix-mic-fix (AMD ACP DMIC anti-phase mono-left remap)\n"
        "context.modules = [\n"
        "  {\n"
        "    name = libpipewire-module-loopback\n"
        "    args = {\n"
        "      node.description = \"Built-in Array Mic (Phase-Fixed Mono)\"\n"
        "      capture.props = {\n"
        f"        target.object = \"{safe_target}\"\n"
        "        audio.position = [ FL ]\n"
        "        stream.dont-remix = true\n"
        "        node.passive = true\n"
        "      }\n"
        "      playback.props = {\n"
        "        node.name = \"aither_acp_phase_fixed_mic\"\n"
        "        media.class = \"Audio/Source\"\n"
        "        audio.position = [ MONO ]\n"
        "        priority.session = 2700\n"
        "      }\n"
        "    }\n"
        "  }\n"
        "]\n"
    )


def write_wireplumber_rule(
    *,
    rule_path: Path = WIREPLUMBER_ACP_RULE,
) -> Path:
    rule_path.parent.mkdir(parents=True, exist_ok=True)
    content = render_wireplumber_acp_rule()
    tmp = rule_path.parent / f".{rule_path.name}.{os.getpid()}.tmp"
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, rule_path)
    return rule_path


def write_phase_fix_rule(
    target_node_name: str,
    *,
    rule_path: Path = PIPEWIRE_PHASE_FIX_RULE,
) -> Path:
    rule_path.parent.mkdir(parents=True, exist_ok=True)
    content = render_pipewire_phase_fix_rule(target_node_name)
    tmp = rule_path.parent / f".{rule_path.name}.{os.getpid()}.tmp"
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, rule_path)
    return rule_path


def revert_fix(
    *,
    wp_rule_path: Path = WIREPLUMBER_ACP_RULE,
    pw_rule_path: Path = PIPEWIRE_PHASE_FIX_RULE,
) -> Dict[str, Any]:
    removed: List[str] = []
    for p in (wp_rule_path, pw_rule_path):
        if p.is_file():
            p.unlink()
            removed.append(str(p))
    return {"ok": True, "removed": removed}


def set_mute(
    mode: str,
    *,
    target: str = "@DEFAULT_AUDIO_SOURCE@",
) -> Dict[str, Any]:
    arg_map = {"on": "1", "mute": "1", "1": "1", "off": "0", "unmute": "0", "0": "0", "toggle": "toggle"}
    wp_arg = arg_map.get(mode.strip().lower(), "toggle")
    rc, _, err = _run_cmd(["wpctl", "set-mute", target, wp_arg], timeout=2.0)
    _signal_waybar_audio()
    vol, muted = wpctl_get_volume(target)
    return {"ok": rc == 0, "target": target, "volume_pct": vol, "muted": muted, "error": err.strip() if rc != 0 else ""}


def set_volume(
    pct: int,
    *,
    target: str = "@DEFAULT_AUDIO_SOURCE@",
    unmute_if_nonzero: bool = True,
) -> Dict[str, Any]:
    clamped = max(0, min(150, int(pct)))
    rc, _, err = _run_cmd(["wpctl", "set-volume", target, f"{clamped}%"], timeout=2.0)
    if rc == 0 and unmute_if_nonzero and clamped > 0:
        _run_cmd(["wpctl", "set-mute", target, "0"], timeout=2.0)
    _signal_waybar_audio()
    vol, muted = wpctl_get_volume(target)
    return {"ok": rc == 0, "target": target, "volume_pct": vol, "muted": muted, "error": err.strip() if rc != 0 else ""}


def set_default_device(
    id_or_name: str,
    *,
    unmute_source: bool = False,
) -> Dict[str, Any]:
    dev_id = str(id_or_name).strip()
    if not dev_id.isdigit():
        sinks, sources = list_audio_devices()
        needle = dev_id.lower()
        for dev in sources + sinks:
            if needle in (dev["node_name"].lower(), dev["friendly_name"].lower(), dev["raw_name"].lower()):
                dev_id = dev["id"]
                break
    rc, _, err = _run_cmd(["wpctl", "set-default", dev_id], timeout=2.0)
    if rc == 0 and unmute_source:
        _run_cmd(["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"], timeout=2.0)
    _signal_waybar_audio()
    return {"ok": rc == 0, "selected_id": dev_id, "error": err.strip() if rc != 0 else ""}


def get_audio_state(*, include_vu: bool = False) -> Dict[str, Any]:
    """Return unified Hearth audio state JSON (synced mute, volume, friendly devices, ACP flags)."""
    out_vol, out_muted = wpctl_get_volume("@DEFAULT_AUDIO_SINK@")
    mic_vol, mic_muted = wpctl_get_volume("@DEFAULT_AUDIO_SOURCE@")
    sinks, sources = list_audio_devices()
    acp_src = next((s for s in sources if s.get("is_acp_dmic")), None)
    def_src = next((s for s in sources if s.get("is_default")), sources[0] if sources else None)
    def_sink = next((s for s in sinks if s.get("is_default")), sinks[0] if sinks else None)
    state: Dict[str, Any] = {
        "schema": 1,
        "output": {
            "volume_pct": out_vol,
            "muted": out_muted,
            "default_id": def_sink["id"] if def_sink else None,
            "default_name": def_sink["friendly_name"] if def_sink else "Default Output",
        },
        "input": {
            "volume_pct": mic_vol,
            "muted": mic_muted,
            "default_id": def_src["id"] if def_src else None,
            "default_name": def_src["friendly_name"] if def_src else "Default Microphone",
            "default_node": def_src["node_name"] if def_src else "",
            "has_amd_acp": acp_src is not None,
            "acp_rule_installed": WIREPLUMBER_ACP_RULE.is_file(),
            "phase_rule_installed": PIPEWIRE_PHASE_FIX_RULE.is_file(),
        },
        "sinks": sinks,
        "sources": sources,
    }
    if include_vu:
        state["vu"] = sample_vu_once("@DEFAULT_AUDIO_SOURCE@")
    return state


def doctor(*, probe_signal: bool = True, duration_s: float = 0.7) -> Dict[str, Any]:
    """Run full AMD Ryzen ACP DMIC & PipeWire health check."""
    state = get_audio_state(include_vu=False)
    issues: List[Dict[str, Any]] = []
    sources = state["sources"]
    def_src = next((s for s in sources if s.get("is_default")), None)
    acp_src = next((s for s in sources if s.get("is_acp_dmic")), None)

    if state["input"]["muted"]:
        issues.append({
            "code": "mic_muted",
            "severity": "error",
            "message": "Default microphone is muted in PipeWire.",
            "fix": "wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 0",
        })
    if state["input"]["volume_pct"] < MIN_HEALTHY_VOLUME_PCT:
        issues.append({
            "code": "mic_volume_low",
            "severity": "warn",
            "message": f"Microphone gain is very low ({state['input']['volume_pct']}%).",
            "fix": f"wpctl set-volume @DEFAULT_AUDIO_SOURCE@ {DEFAULT_FIX_VOLUME_PCT}%",
        })
    if acp_src and def_src and not def_src.get("is_acp_dmic") and not def_src.get("is_aec_filter"):
        issues.append({
            "code": "acp_not_default",
            "severity": "warn",
            "message": f"Default mic is '{def_src['friendly_name']}' instead of AMD ACP DMIC ('{acp_src['friendly_name']}').",
            "fix": f"wpctl set-default {acp_src['id']}",
        })
    if acp_src and not WIREPLUMBER_ACP_RULE.is_file():
        issues.append({
            "code": "wireplumber_rule_missing",
            "severity": "info",
            "message": "User WirePlumber AMD ACP priority & friendly-name rule is not installed.",
            "fix": "awnix-mic-fix fix --apply",
        })

    signal: Dict[str, Any] = {}
    if probe_signal:
        probe_target = acp_src["node_name"] if acp_src else "@DEFAULT_AUDIO_SOURCE@"
        signal = probe_mic_signal(probe_target, duration_s=duration_s)
        if signal.get("ok"):
            if signal.get("phase_inverted"):
                issues.append({
                    "code": "phase_inverted",
                    "severity": "error",
                    "message": f"Stereo DMIC L/R phase inversion detected (corr={signal['corr']:.2f} < -0.60) — causes mono cancellation.",
                    "fix": "awnix-mic-fix fix --apply (generates mono-left PipeWire phase-fix rule)",
                })
            elif signal.get("dead_channel") == "both" and not state["input"]["muted"]:
                issues.append({
                    "code": "silent_capture",
                    "severity": "error",
                    "message": "Mic is unmuted but capturing digital silence (0 peak) — check laptop hardware mic privacy switch.",
                    "fix": "Check physical mic mute switch / F-key and re-run awnix-mic-fix doctor",
                })

    has_error = any(i["severity"] == "error" for i in issues)
    healthy = not has_error
    if healthy and not issues:
        summary = f"{state['input']['default_name']} active · {state['input']['volume_pct']}% · Unmuted"
    elif healthy:
        summary = f"{state['input']['default_name']} OK ({len(issues)} advisory)"
    else:
        summary = issues[0]["message"]
    if signal.get("ok"):
        summary += f" · L/R corr {signal['corr']:+.2f}"

    return {
        "ok": True,
        "healthy": healthy,
        "summary": summary,
        "issues": issues,
        "signal": signal,
        "state": state,
    }


def apply_fix(
    *,
    write_rules: bool = True,
    prefer_aec: bool = False,
    min_volume_pct: int = DEFAULT_FIX_VOLUME_PCT,
    probe_signal: bool = True,
    wp_rule_path: Path = WIREPLUMBER_ACP_RULE,
    pw_rule_path: Path = PIPEWIRE_PHASE_FIX_RULE,
) -> Dict[str, Any]:
    """Repair common AMD Ryzen ACP DMIC & PipeWire input failures in one idempotent call."""
    actions: List[str] = []
    sinks, sources = list_audio_devices()
    del sinks
    acp_src = next((s for s in sources if s.get("is_acp_dmic")), None)
    aec_src = next((s for s in sources if s.get("is_aec_filter")), None)
    def_src = next((s for s in sources if s.get("is_default")), None)

    target_src = aec_src if (prefer_aec and aec_src) else acp_src
    if target_src and (def_src is None or def_src["id"] != target_src["id"]):
        if def_src is None or (not def_src.get("is_acp_dmic") and not def_src.get("is_aec_filter")):
            res = set_default_device(target_src["id"], unmute_source=True)
            if res["ok"]:
                actions.append(f"set_default:{target_src['friendly_name']}({target_src['id']})")

    mic_vol, mic_muted = wpctl_get_volume("@DEFAULT_AUDIO_SOURCE@")
    if mic_muted:
        set_mute("off", target="@DEFAULT_AUDIO_SOURCE@")
        actions.append("unmuted:@DEFAULT_AUDIO_SOURCE@")
    if acp_src:
        acp_vol, acp_muted = wpctl_get_volume(acp_src["id"])
        if acp_muted:
            set_mute("off", target=acp_src["id"])
            actions.append(f"unmuted:{acp_src['id']}")
        if acp_vol < MIN_HEALTHY_VOLUME_PCT:
            set_volume(min_volume_pct, target=acp_src["id"], unmute_if_nonzero=True)
            actions.append(f"boosted_gain:{acp_src['id']}->{min_volume_pct}%")

    if mic_vol < MIN_HEALTHY_VOLUME_PCT:
        set_volume(min_volume_pct, target="@DEFAULT_AUDIO_SOURCE@", unmute_if_nonzero=True)
        actions.append(f"boosted_gain:@DEFAULT_AUDIO_SOURCE@->{min_volume_pct}%")

    signal: Dict[str, Any] = {}
    if probe_signal:
        probe_target = acp_src["node_name"] if acp_src else "@DEFAULT_AUDIO_SOURCE@"
        signal = probe_mic_signal(probe_target, duration_s=0.65)

    if write_rules and acp_src:
        prev_wp = wp_rule_path.read_text(encoding="utf-8", errors="ignore") if wp_rule_path.is_file() else ""
        p = write_wireplumber_rule(rule_path=wp_rule_path)
        actions.append(f"wrote_wireplumber_rule:{p}")
        wp_changed = (p.read_text(encoding="utf-8", errors="ignore") != prev_wp)
        if signal.get("ok") and signal.get("phase_inverted"):
            pf = write_phase_fix_rule(acp_src["node_name"], rule_path=pw_rule_path)
            actions.append(f"wrote_phase_fix_rule:{pf}")
        if wp_changed and wp_rule_path == WIREPLUMBER_ACP_RULE and shutil.which("systemctl"):
            rc_wp, _, _ = _run_cmd(["systemctl", "--user", "restart", "wireplumber.service"], timeout=4.0)
            if rc_wp == 0:
                time.sleep(0.5)
                actions.append("restarted:wireplumber.service")

    _signal_waybar_audio()
    post_vol, post_muted = wpctl_get_volume("@DEFAULT_AUDIO_SOURCE@")
    post_state = get_audio_state(include_vu=False)
    phase_note = ""
    if signal.get("ok"):
        phase_note = (
            f" · Phase fix applied (corr={signal['corr']:+.2f})"
            if signal.get("phase_inverted")
            else f" · L/R phase OK ({signal['corr']:+.2f})"
        )
    summary = (
        f"✓ {post_state['input']['default_name']} · {post_vol}% · "
        f"{'MUTED' if post_muted else 'LIVE'}{phase_note}"
    )
    return {
        "ok": not post_muted,
        "actions": actions,
        "summary": summary,
        "signal": signal,
        "state": post_state,
    }
