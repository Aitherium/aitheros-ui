"""Comprehensive tests for Unified Voice-First OS Configuration & Control (aither.os_control.v1)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
CONTRACT_PATH = LINUX_DIR.parent.parent / "packages" / "shell-contract" / "os-control-contract.json"
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_os_control as aoc  # noqa: E402
import awnix_tier_profiles as atp  # noqa: E402


def _load_script_module(name: str, filename: str) -> Any:
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


class FakeActuators(aoc.SystemActuators):
    """Deterministic in-memory command/HTTP/spawn harness exercising real OSControlEngine logic."""

    def __init__(self, home: Path, rt_dir: Path) -> None:
        self.calls: List[Tuple[str, Any]] = []
        self.volume: int = 65
        self.muted: bool = False
        self.mic_vol: int = 80
        self.mic_muted: bool = False
        self.brightness: int = 80
        self.nightlight: bool = False
        self.wifi: bool = True
        self.bluetooth: bool = True
        self.mesh: bool = True
        self.calm: bool = False
        self.dnd: bool = False
        self.tier: str = "aitheros"
        self.layout: str = "command"
        self.theme: str = "aitherium-obsidian"
        self.posture: str = "fleet-multi"
        self.services: Dict[str, str] = {
            "awdive.service": "active",
            "awnix-fairy-voice.service": "active",
            "awnix-stt.service": "active",
        }
        self.sinks: List[Dict[str, Any]] = [
            {"id": 41, "name": "Built-in Speakers", "description": "Built-in Speakers", "default": True},
            {"id": 52, "name": "Sony Headphones", "description": "Sony Headphones", "default": False},
        ]
        self.mics: List[Dict[str, Any]] = [
            {"id": 61, "name": "Laptop Mic", "description": "Laptop Mic", "default": True},
            {"id": 62, "name": "USB Headset Mic", "description": "USB Headset Mic", "default": False},
        ]
        super().__init__(
            home=home,
            rt_dir=rt_dir,
            cmd_runner=self._fake_cmd,
            http_client=self._fake_http,
            spawn_fn=self._fake_spawn,
        )

    def _fake_cmd(self, argv: Sequence[str], timeout: float) -> Tuple[int, str, str]:
        args = [str(a) for a in argv]
        self.calls.append(("cmd", args))
        if not args:
            return 1, "", "empty"
        exe = os.path.basename(args[0])

        # PipeWire wpctl (supports optional `-l 1.5` limit flag on set-volume)
        if exe == "wpctl" and len(args) >= 3:
            sub = args[1]
            rest = list(args[2:])
            if sub == "set-volume" and len(rest) >= 4 and rest[0] == "-l":
                rest = rest[2:]
            target = rest[0] if rest else ""
            is_src = "SOURCE" in target
            if sub == "get-volume":
                v = self.mic_vol if is_src else self.volume
                m = self.mic_muted if is_src else self.muted
                return 0, f"Volume: {v / 100.0:.2f}" + (" [MUTED]" if m else ""), ""
            if sub == "set-volume" and len(rest) >= 2:
                val = rest[1]
                if val.endswith("%+"):
                    delta = int(val[:-2])
                    if is_src:
                        self.mic_vol = min(150, self.mic_vol + delta)
                    else:
                        self.volume = min(150, self.volume + delta)
                elif val.endswith("%-"):
                    delta = int(val[:-2])
                    if is_src:
                        self.mic_vol = max(0, self.mic_vol - delta)
                    else:
                        self.volume = max(0, self.volume - delta)
                elif val.endswith("%"):
                    pct = int(val[:-1])
                    if is_src:
                        self.mic_vol = pct
                    else:
                        self.volume = pct
                else:
                    pct = int(round(float(val) * 100.0))
                    if is_src:
                        self.mic_vol = pct
                    else:
                        self.volume = pct
                return 0, "", ""
            if sub == "set-mute" and len(rest) >= 2:
                tok = rest[1].lower()
                if is_src:
                    self.mic_muted = (not self.mic_muted) if tok == "toggle" else (tok in ("1", "true"))
                else:
                    self.muted = (not self.muted) if tok == "toggle" else (tok in ("1", "true"))
                return 0, "", ""
            if sub == "set-default":
                return 0, "", ""

        # brightnessctl
        if exe == "brightnessctl":
            if "-m" in args:
                return 0, f"intel_backlight,backlight,{self.brightness},{self.brightness}%,100", ""
            if "set" in args:
                idx = args.index("set")
                val = args[idx + 1]
                if val.endswith("%+"):
                    self.brightness = min(100, self.brightness + int(val[:-2]))
                elif val.endswith("%-"):
                    self.brightness = max(5, self.brightness - int(val[:-2]))
                elif val.endswith("%"):
                    self.brightness = max(5, min(100, int(val[:-1])))
                return 0, "", ""

        # Hyprland hyprctl (nightlight shader, windows, workspaces, monitors)
        if exe == "hyprctl":
            joined = " ".join(args)
            if "getoption" in args and "decoration:screen_shader" in args:
                val = str(self.home / ".config/awnix/awnix-nightlight.glsl") if self.nightlight else ""
                return 0, json.dumps({"str": val}), ""
            if "keyword" in args and "decoration:screen_shader" in args:
                shader = args[-1]
                self.nightlight = bool(shader and shader != "[[EMPTY]]")
                return 0, "ok", ""
            if "dispatch" in args:
                return 0, "ok", ""
            return 0, "ok", ""

        # NetworkManager nmcli
        if exe == "nmcli":
            if args[1:3] == ["radio", "wifi"]:
                if len(args) == 3:
                    return 0, "enabled" if self.wifi else "disabled", ""
                self.wifi = args[3].lower() == "on"
                return 0, "", ""
            return 0, "", ""

        # Bluetooth bluetoothctl
        if exe == "bluetoothctl":
            if args[1:2] == ["show"]:
                return 0, f"\tPowered: {'yes' if self.bluetooth else 'no'}\n", ""
            if args[1:2] == ["power"] and len(args) >= 3:
                self.bluetooth = args[2].lower() == "on"
                return 0, "", ""
            return 0, "", ""

        # Tailscale / AitherMesh
        if exe == "tailscale":
            if "up" in args:
                self.mesh = True
            elif "down" in args:
                self.mesh = False
            return 0, json.dumps({"BackendState": "Running" if self.mesh else "Stopped"}), ""

        # Calm / DND / Posture / Theme / Services / Power
        if exe == "awnix-calm":
            if len(args) >= 2 and args[1] in ("on", "enable"):
                self.calm = True
            elif len(args) >= 2 and args[1] in ("off", "disable"):
                self.calm = False
            elif len(args) >= 2 and args[1] == "toggle":
                self.calm = not self.calm
            return 0, ("on" if self.calm else "off"), ""

        if exe == "makoctl":
            if "mode" in args:
                if "-a" in args and "do-not-disturb" in args:
                    self.dnd = True
                elif "-r" in args and "do-not-disturb" in args:
                    self.dnd = False
                elif len(args) == 2:
                    return 0, ("do-not-disturb\n" if self.dnd else "default\n"), ""
            return 0, "", ""

        if exe == "awnix-posture":
            if len(args) >= 3 and args[1] == "apply":
                self.posture = args[2]
            return 0, self.posture, ""

        if exe == "awnix-theme":
            if len(args) >= 2:
                self.theme = args[-1]
            return 0, self.theme, ""

        if exe == "systemctl":
            if "is-active" in args:
                unit = args[-1]
                st = self.services.get(unit, "inactive")
                return (0 if st == "active" else 3), st, ""
            for op in ("restart", "start", "stop"):
                if op in args:
                    unit = args[-1]
                    self.services[unit] = "inactive" if op == "stop" else "active"
                    return 0, "", ""
            return 0, "", ""

        if exe == "pgrep":
            return 1, "", ""

        return 0, "ok", ""

    def _fake_spawn(self, argv: Sequence[str]) -> bool:
        self.calls.append(("spawn", [str(a) for a in argv]))
        return True

    def _fake_http(
        self,
        method: str,
        url: str,
        payload: Optional[Dict[str, Any]],
        timeout: float,
    ) -> Tuple[int, Dict[str, Any]]:
        self.calls.append(("http", (method, url, payload)))
        if url.endswith("/stage") and isinstance(payload, dict):
            tgt = str(payload.get("stage") or payload.get("target") or "")
            if tgt == "zen":
                self.layout = "zen"
            elif tgt:
                self.tier = aoc.normalize_tier(tgt)
            return 200, {"ok": True, "stage": self.tier, "layout_mode": self.layout}
        if url.endswith("/theme") and isinstance(payload, dict):
            if payload.get("preset"):
                self.theme = str(payload["preset"])
            return 200, {"ok": True}
        return 200, {"ok": True}

    def list_pw_nodes(self, media_class: str = "Audio/Sink") -> List[Dict[str, Any]]:
        return list(self.sinks if "Sink" in media_class else self.mics)

    def get_calm_enabled(self) -> bool:
        return self.calm

    def get_dnd_enabled(self) -> bool:
        return self.dnd


def _make_engine(tmp_path: Path, tier: str = "aitheros") -> Tuple[aoc.OSControlEngine, FakeActuators, Path, Path]:
    home = tmp_path / "home"
    rt = tmp_path / "rt"
    home.mkdir(parents=True, exist_ok=True)
    rt.mkdir(parents=True, exist_ok=True)
    cfg_p = home / ".config" / "awnix" / "desktop.json"
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    cfg_p.write_text(json.dumps({"ui_shell": tier, "layout_mode": "command"}), encoding="utf-8")
    act = FakeActuators(home, rt)
    act.tier = tier
    eng = aoc.OSControlEngine(actuators=act, home=home, rt_dir=rt)
    return eng, act, home, rt


def test_contract_schema_and_tier_profile_alignment() -> None:
    doc = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    assert doc["schema"] == "aither.os_control.v1"
    assert set(doc["domains"]) == {
        "shell", "audio", "display", "connectivity", "power", "windows", "apps", "services", "privacy"
    }
    assert len(doc["controls"]) >= 55
    for tid in ("hearth", "aitheros", "uprizeos", "fairies"):
        assert tid in doc["tier_voice_profiles"]
        tp_merged = aoc.get_tier_voice_profile(tid)
        tp_canon = atp.get_voice_ctrl_profile(tid)
        assert tp_merged["voice_id"] == tp_canon["voice_id"]
        assert tp_merged["persona"] == tp_canon["persona"]
        assert tp_merged["confirm_risk_min"] == tp_canon["confirm_risk_min"]
        assert tp_merged["audit_log"] == tp_canon["audit_log"]


def test_tier0_9_domain_dispatch_and_sub_50ms_latency(tmp_path: Path) -> None:
    eng, act, _, _ = _make_engine(tmp_path, tier="aitheros")
    cases = [
        ("Hey Aither, set volume to 42%", "audio.volume.set", lambda: act.volume == 42),
        ("turn volume up by 8", "audio.volume.step", lambda: act.volume == 50),
        ("mute audio", "audio.volume.mute", lambda: act.muted is True),
        ("unmute audio", "audio.volume.mute", lambda: act.muted is False),
        ("mute my mic", "audio.mic.mute", lambda: act.mic_muted is True),
        ("switch audio to Sony Headphones", "audio.sink.switch", lambda: any(c[0] == "cmd" and c[1][:2] == ["wpctl", "set-default"] for c in act.calls)),
        ("set brightness to 55%", "display.brightness.set", lambda: act.brightness == 55),
        ("dim screen", "display.brightness.step", lambda: act.brightness == 40),
        ("enable night light", "display.nightlight.set", lambda: act.nightlight is True),
        ("turn on bluetooth", "net.bluetooth.set", lambda: act.bluetooth is True),
        ("turn on calm mode", "power.calm.set", lambda: act.calm is True),
        ("enable do not disturb", "power.dnd.set", lambda: act.dnd is True),
        ("snap window left", "window.snap", lambda: any(c[0] == "cmd" and c[1][0] == "hyprctl" for c in act.calls)),
        ("switch to workspace 3", "workspace.switch", lambda: any(c[0] == "cmd" and c[1][:3] == ["hyprctl", "dispatch", "workspace"] for c in act.calls)),
        ("open control center", "app.launch", lambda: any(c[0] == "spawn" for c in act.calls)),
        ("check status of awdive service", "service.status", lambda: True),
        ("turn on local only mode", "privacy.local_only.set", lambda: True),
        ("switch to HomeOS", "shell.switch", lambda: act.tier == "hearth"),
    ]
    latencies: List[float] = []
    for utt, exp_cid, check in cases:
        t0 = time.perf_counter()
        res = eng.dispatch_utterance(utt, tier="aitheros", source="test", capture="wake", speaker_verified=True)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        latencies.append(dt_ms)
        assert res["matched"] is True, f"Failed to match: {utt!r}"
        assert res["control_id"] == exp_cid, f"{utt!r} -> got {res['control_id']}"
        assert res["status"] == "executed", f"{utt!r} -> {res}"
        assert res["spoken_reply"], f"Empty spoken reply for {utt!r}"
        assert check(), f"Actuator check failed for {utt!r}"

    latencies.sort()
    p95 = latencies[int(0.95 * (len(latencies) - 1))]
    assert p95 < 50.0, f"Tier-0 p95 latency exceeded 50ms: {p95:.2f}ms"

    # Multi-clause conversational prompt must NOT falsely match OS control
    miss = eng.dispatch_utterance("Hey Aither, explain why the volume changes because of PipeWire", tier="aitheros")
    assert miss["matched"] is False


def test_four_tier_personas_scopes_and_audit_logging(tmp_path: Path) -> None:
    # 1. HomeOS (hearth): low-risk does not write enterprise audit log; blocks dangerous scopes; confirms medium+
    eng_h, _, home_h, _ = _make_engine(tmp_path / "hearth", tier="hearth")
    r_low_h = eng_h.dispatch_utterance("set volume to 40%", tier="hearth", speaker_verified=True)
    assert r_low_h["status"] == "executed"
    assert r_low_h["voice_id"] == "chatterbox:hearth"
    assert not aoc.audit_log_path(home_h).exists()

    for blocked_utt in (
        "stop awdive service",
        "disable firewall",
        "switch tenant to acme",
        "switch to heavy moe posture",
    ):
        r = eng_h.dispatch_utterance(blocked_utt, tier="hearth", speaker_verified=True)
        assert r["status"] == "denied", f"Expected HomeOS deny for {blocked_utt!r}, got {r}"

    # Medium-risk (e.g. closing active window) confirms in HomeOS
    r_med = eng_h.dispatch_control("window.close", {}, tier="hearth", speaker_verified=True)
    assert r_med["status"] == "confirm_required"
    assert r_med["voice_id"] == "chatterbox:hearth"

    # 2. AitherOS: allows medium directly, confirms high
    eng_a, _, _, _ = _make_engine(tmp_path / "aitheros", tier="aitheros")
    r_med_a = eng_a.dispatch_control("service.restart", {"service": "awdive.service", "name": "awdive"}, tier="aitheros", speaker_verified=True)
    assert r_med_a["status"] == "executed"
    assert r_med_a["voice_id"] == "chatterbox:aither"
    r_reb = eng_a.dispatch_utterance("reboot system", tier="aitheros", speaker_verified=True)
    assert r_reb["status"] == "confirm_required"

    # 3. UprizeOS: blocks firewall disable, confirms medium+, writes 0600 audit log
    eng_u, _, home_u, _ = _make_engine(tmp_path / "uprizeos", tier="uprizeos")
    r_fw = eng_u.dispatch_utterance("disable firewall", tier="uprizeos", speaker_verified=True)
    assert r_fw["status"] == "denied"
    r_vol = eng_u.dispatch_utterance("set volume to 35%", tier="uprizeos", speaker_verified=True)
    assert r_vol["status"] == "executed"
    assert r_vol["voice_id"] == "chatterbox:vera"
    audit_u = aoc.audit_log_path(home_u)
    assert audit_u.is_file()
    assert (audit_u.stat().st_mode & 0o777) == 0o600
    lines = [json.loads(ln) for ln in audit_u.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(e["control_id"] == "audio.volume.set" and e["tier"] == "uprizeos" for e in lines)

    # 4. FAIRIES: cluster commander persona + audit log
    eng_f, _, home_f, _ = _make_engine(tmp_path / "fairies", tier="fairies")
    r_f = eng_f.dispatch_utterance("set brightness to 70%", tier="fairies", speaker_verified=True)
    assert r_f["status"] == "executed"
    assert r_f["voice_id"] == "chatterbox:lyra"
    assert aoc.audit_log_path(home_f).is_file()


def test_confirmation_ttl_ambient_fail_closed_and_voice_confirm(tmp_path: Path) -> None:
    eng, act, home, _ = _make_engine(tmp_path, tier="aitheros")

    # High-risk emits Decision Card & waits for confirm
    r1 = eng.dispatch_utterance("turn off wifi", tier="aitheros", source="fairy_voice", capture="wake", speaker_verified=True)
    assert r1["status"] == "confirm_required"
    cid = r1["confirm_id"]
    assert cid.startswith("osconf-")
    assert act.wifi is True

    # Decision Card persisted in ~/.aither/state/decisions.json
    dfile = home / ".aither" / "state" / "decisions.json"
    assert dfile.is_file()
    cards = json.loads(dfile.read_text(encoding="utf-8")).get("decisions") or []
    assert any(c.get("id") == cid and c.get("source") == "os-control" for c in cards)

    # Voice "confirm" executes it
    r2 = eng.dispatch_utterance("confirm", tier="aitheros", source="fairy_voice", capture="wake", speaker_verified=True)
    assert r2["status"] == "executed"
    assert act.wifi is False

    # Cancel flow does not execute
    r3 = eng.dispatch_utterance("reboot system", tier="aitheros", speaker_verified=True)
    assert r3["status"] == "confirm_required"
    r4 = eng.dispatch_utterance("cancel", tier="aitheros", speaker_verified=True)
    assert r4["status"] == "cancelled"
    assert not any(c[0] == "cmd" and "reboot" in c[1] for c in act.calls)

    # Ambient unverified speaker forces confirmation on medium-risk even on AitherOS
    r5 = eng.dispatch_utterance("restart awdive service", tier="aitheros", capture="ambient", speaker_verified=False)
    assert r5["status"] == "confirm_required"

    # Expired TTL fails closed
    r6 = eng.dispatch_utterance("reboot system", tier="aitheros", speaker_verified=True)
    cid6 = r6["confirm_id"]
    p_conf = aoc.confirmations_path(eng.rt_dir)
    doc = json.loads(p_conf.read_text(encoding="utf-8"))
    doc[cid6]["expires_at"] = time.time() - 5.0
    p_conf.write_text(json.dumps(doc), encoding="utf-8")
    r_exp = eng.confirm(cid6, approved=True, tier="aitheros")
    assert r_exp["ok"] is False
    assert "expired" in str(r_exp.get("summary") or "").lower()


def test_undo_ring_lifo_and_10_step_cap(tmp_path: Path) -> None:
    eng, act, _, _ = _make_engine(tmp_path, tier="aitheros")
    assert act.volume == 65 and act.brightness == 80 and act.nightlight is False

    eng.dispatch_utterance("set volume to 30%", tier="aitheros")
    eng.dispatch_utterance("set brightness to 40%", tier="aitheros")
    eng.dispatch_utterance("enable night light", tier="aitheros")
    assert (act.volume, act.brightness, act.nightlight) == (30, 40, True)

    u1 = eng.dispatch_utterance("undo that", tier="aitheros")
    assert u1["ok"] is True and act.nightlight is False
    u2 = eng.undo_last(tier="aitheros")
    assert u2["ok"] is True and act.brightness == 80
    u3 = eng.undo_last(tier="aitheros")
    assert u3["ok"] is True and act.volume == 65

    # Verify 10-step ring cap
    for v in range(10, 130, 10):
        eng.dispatch_control("audio.volume.set", {"percent": v}, tier="aitheros")
    ring = json.loads(aoc.undo_ring_path(eng.rt_dir).read_text(encoding="utf-8"))
    assert len(ring) == aoc.UNDO_RING_MAX


def test_structured_llm_fallback_validation(tmp_path: Path) -> None:
    eng, act, _, _ = _make_engine(tmp_path, tier="aitheros")
    low_conf = eng.execute_structured_llm_intent({"control_id": "audio.volume.set", "params": {"percent": 20}, "confidence": 0.4})
    assert low_conf["status"] == "low_confidence"
    assert act.volume == 65

    unknown = eng.execute_structured_llm_intent({"control_id": "os.format_disk", "params": {}, "confidence": 0.99})
    assert unknown["status"] == "denied"

    batch = eng.execute_structured_llm_intent({
        "controls": [
            {"control_id": "audio.volume.set", "params": {"percent": 25}, "confidence": 0.92},
            {"control_id": "display.nightlight.set", "params": {"enabled": True}, "confidence": 0.95},
        ]
    }, tier="aitheros")
    assert batch["ok"] is True
    assert act.volume == 25 and act.nightlight is True


def test_shared_mic_floor_lock_and_stale_pid_reap(tmp_path: Path) -> None:
    rt = tmp_path / "rt"
    rt.mkdir()
    aoc.acquire_mic_lock("awdive", ttl_s=20.0, pid=os.getpid(), rt_dir=rt)
    assert (aoc.mic_owner_path(rt).stat().st_mode & 0o777) == 0o600
    assert aoc.voice_room_lock_path(rt).is_file()
    owned, holder = aoc.is_mic_owned_by_other("fairy-voice", rt_dir=rt)
    assert owned is True and holder == "awdive"
    owned_self, _ = aoc.is_mic_owned_by_other("awdive", rt_dir=rt)
    assert owned_self is False

    assert aoc.release_mic_lock("awdive", rt_dir=rt) is True
    assert not aoc.mic_owner_path(rt).exists()

    # Dead PID is treated as unowned
    aoc.acquire_mic_lock("ghost", ttl_s=20.0, pid=99999999, rt_dir=rt)
    owned_dead, _ = aoc.is_mic_owned_by_other("fairy-voice", rt_dir=rt, check_pid=True)
    assert owned_dead is False


def test_control_center_unix_socket_state_and_exec(tmp_path: Path) -> None:
    cc = _load_script_module("awnix_control_center_os_test", "awnix-control-center")
    eng, act, _, rt = _make_engine(tmp_path, tier="aitheros")
    sock_p = rt / "awnix-control-center.sock"
    srv = cc.ControlCenterSocketServer(lambda a, t, ack: ack.set() if ack else None, sock_path=sock_p, os_engine=eng)
    srv.start()
    try:
        ok_ping, _ = cc.send_daemon_command("ping", sock_path=sock_p)
        assert ok_ping is True

        st_doc, _ = cc.send_daemon_json("state aitheros", sock_path=sock_p)
        assert isinstance(st_doc, dict) and st_doc.get("ok") is True and st_doc.get("tier") == "aitheros"

        exec_doc, _ = cc.send_daemon_json(
            'exec {"control_id":"audio.volume.set","params":{"percent":48},"tier":"aitheros"}',
            sock_path=sock_p,
        )
        assert isinstance(exec_doc, dict) and exec_doc.get("status") == "executed"
        assert act.volume == 48
    finally:
        srv.stop()


def test_aither_desktop_os_http_routes_and_decisions_confirm_bridge(tmp_path: Path) -> None:
    ad = _load_script_module("aither_desktop_os_test", "aither-desktop")
    dec = _load_script_module("awnix_decisions_os_test", "awnix-decisions")
    home = tmp_path / "home"
    cfg_p = home / ".config" / "awnix" / "desktop.json"
    cfg_p.parent.mkdir(parents=True, exist_ok=True)
    cfg_p.write_text(json.dumps({"ui_shell": "aitheros", "layout_mode": "command"}), encoding="utf-8")

    handle = ad.create_daemon_server(
        bind_host="127.0.0.1",
        port=0,
        cfg_path=cfg_p,
        start_watcher=False,
        initial_apply=False,
    )
    srv = handle["server"]
    port = handle["port"]
    srv_t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    srv_t.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # GET /os/controls & /os/state
        with urllib.request.urlopen(f"{base}/os/controls", timeout=2.0) as r:
            ctrls = json.loads(r.read().decode("utf-8"))
        assert ctrls["ok"] is True and len(ctrls["controls"]) >= 55

        with urllib.request.urlopen(f"{base}/os/state", timeout=2.0) as r:
            st = json.loads(r.read().decode("utf-8"))
        assert st["ok"] is True and st["tier"] == "aitheros"

        # Security: cross-site POST to /os/control must be rejected 403
        req_csrf = urllib.request.Request(
            f"{base}/os/control",
            data=json.dumps({"utterance": "set volume to 50%", "dry_run": True}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(req_csrf, timeout=2.0)
        assert exc_info.value.code == 403

        # POST /os/control (dry_run) succeeds without touching host hardware
        req_ok = urllib.request.Request(
            f"{base}/os/control",
            data=json.dumps({"utterance": "set volume to 50%", "dry_run": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_ok, timeout=2.0) as r:
            res_ok = json.loads(r.read().decode("utf-8"))
        assert res_ok["ok"] is True and res_ok["control_id"] == "audio.volume.set"

        # High-risk POST /os/control -> writes receipt + Decision Card (never executes reboot without confirm!)
        req_hi = urllib.request.Request(
            f"{base}/os/control",
            data=json.dumps({"utterance": "reboot system"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_hi, timeout=2.0) as r:
            res_hi = json.loads(r.read().decode("utf-8"))
        assert res_hi["status"] == "confirm_required"
        cid = res_hi["confirm_id"]
        assert cid.startswith("osconf-")

        with urllib.request.urlopen(f"{base}/os/receipts/latest", timeout=2.0) as r:
            rcpt = json.loads(r.read().decode("utf-8"))
        assert rcpt["ok"] is True and (rcpt.get("receipt") or {}).get("control_id") == "power.reboot"

        ans = dec.answer_local_decision(cid, "cancel", awdesk_base="http://127.0.0.1:1", desktop_base=base, home=home)
        assert ans["ok"] is True
        assert ans["os_control_synced"] is True
        assert ans["os_control"].get("status") == "cancelled"
    finally:
        handle["shutdown"]()
        srv_t.join(timeout=1.5)


def test_fairy_voice_and_voice_remote_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fv = _load_script_module("awnix_fairy_voice_os_test", "awnix-fairy-voice")
    vr = _load_script_module("awnix_voice_remote_os_test", "awnix-voice-remote")

    # Negative cache prevents repeated stalls on dead :9447
    fv._CONTEXTD_DOWN_UNTIL = 0.0
    assert fv._contextd_get_json("http://127.0.0.1:1/context", timeout=0.05) is None
    assert fv._CONTEXTD_DOWN_UNTIL > time.monotonic()

    # Temp file reaper removes stale owned fairy files while keeping fresh ones
    old_wav = tmp_path / "awnix-fairy-old.wav"
    new_wav = tmp_path / "awnix-fairy-new.wav"
    old_wav.write_bytes(b"RIFF")
    new_wav.write_bytes(b"RIFF")
    old_ts = time.time() - 7200.0
    os.utime(old_wav, (old_ts, old_ts))
    removed = fv._reap_stale_fairy_temp_files(max_age_s=3600.0, tmp_root=tmp_path)
    assert removed == 1 and not old_wav.exists() and new_wav.exists()

    # Mic-floor yield via shared lock
    rt = tmp_path / "rt_fv"
    rt.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt))
    aoc.acquire_mic_lock("awdive", ttl_s=20.0, pid=os.getpid(), rt_dir=rt)
    assert fv._voice_room_active() is True
    aoc.release_mic_lock("awdive", rt_dir=rt)

    # Voice-remote _default_ask uses Tier-0 OS control fast-path without spawning LLM
    eng, act, _, _ = _make_engine(tmp_path / "vr_eng", tier="aitheros")
    monkeypatch.setattr(aoc, "_DEFAULT_ENGINE", eng)
    reply = vr._default_ask("set volume to 33%")
    assert "33" in reply and act.volume == 33


def test_usage_workers_and_microagent_swarm_voice_controls(tmp_path: Path) -> None:
    # Seed rolling usage telemetry file in isolated home using canonical awnix_model_router schema
    import awnix_model_router as amr

    eng_a, act_a, home_a, _ = _make_engine(tmp_path / "aitheros", tier="aitheros")
    usage_p = home_a / ".local" / "state" / "awnix" / "model-usage.json"
    usage_p.parent.mkdir(parents=True, exist_ok=True)
    usage_p.write_text(
        json.dumps({
            "schema": getattr(amr, "USAGE_SCHEMA_ID", "aither.model_usage.v1"),
            "totals": {
                "requests": 24,
                "tokens_est": 12500,
                "cost_usd": 0.0,
                "avg_ms": 140.0,
                "microswarm_runs": 5,
                "worker_offloads": 3,
            },
            "by_tier": {},
            "by_lane": {},
        }),
        encoding="utf-8",
    )

    # All natural voice variants dispatch deterministically <50ms on AitherOS
    for phrase, exp_cid in (
        ("check model usage", "usage.summary"),
        ("show token usage", "usage.summary"),
        ("how much have I spent", "usage.summary"),
        ("check microagent swarm", "swarm.status"),
        ("swarm status", "swarm.status"),
        ("check microsec swarm", "swarm.status"),
        ("check workers", "workers.status"),
        ("worker status", "workers.status"),
        ("edge workers status", "workers.status"),
    ):
        t0 = time.perf_counter()
        res = eng_a.dispatch_utterance(phrase, tier="aitheros", speaker_verified=True)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        assert res["matched"] is True and res["control_id"] == exp_cid, f"{phrase!r} -> {res}"
        assert res["status"] == "executed", res
        assert dt_ms < 50.0, f"{phrase!r} took {dt_ms:.2f}ms"
        assert res["spoken_reply"]

    r_use = eng_a.dispatch_utterance("check model usage", tier="aitheros")
    assert "$0.00" in r_use["spoken_reply"] and r_use["result"]["requests"] == 24
    assert r_use["result"]["microswarm_runs"] == 5 and r_use["result"]["worker_offloads"] == 3

    # HomeOS (hearth) blocks all three to remain strictly zero-jargon family-safe
    eng_h, _, _, _ = _make_engine(tmp_path / "hearth", tier="hearth")
    for phrase in ("check model usage", "check microagent swarm", "check workers"):
        r_h = eng_h.dispatch_utterance(phrase, tier="hearth", speaker_verified=True)
        assert r_h["status"] == "denied", f"Expected HomeOS deny for {phrase!r}, got {r_h}"

    # UprizeOS & FAIRIES allow all three AND write 0600 audit log entries
    for tier_id in ("uprizeos", "fairies"):
        eng_t, _, home_t, _ = _make_engine(tmp_path / tier_id, tier=tier_id)
        for phrase, exp_cid in (
            ("check model usage", "usage.summary"),
            ("swarm status", "swarm.status"),
            ("edge workers status", "workers.status"),
        ):
            r_t = eng_t.dispatch_utterance(phrase, tier=tier_id, speaker_verified=True)
            assert r_t["status"] == "executed" and r_t["control_id"] == exp_cid, r_t
        audit_f = aoc.audit_log_path(home_t)
        assert audit_f.is_file()
        entries = [json.loads(ln) for ln in audit_f.read_text(encoding="utf-8").splitlines() if ln.strip()]
        logged_cids = {e["control_id"] for e in entries}
        assert {"usage.summary", "swarm.status", "workers.status"} <= logged_cids

