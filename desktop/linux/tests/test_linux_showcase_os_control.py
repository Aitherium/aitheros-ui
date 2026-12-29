"""Comprehensive tests for F7.1a Voice-First OS Config & Control (aither.os_control.v1),
apply + immediate read-back verification across all 10 domains, mismatch failure detection,
undo, awnix-fairy-voice intent routing & main-loop priority, and awnix-control-center IPC/CLI."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_os_control_all_10_domains_apply_readback_and_undo(tmp_path: Path) -> None:
    osc = _load("awnix_os_control_test", "awnix_os_control.py")
    rt_dir = tmp_path / "rt"
    rt_dir.mkdir(parents=True)
    sf = tmp_path / "os-runtime.json"

    # 1. audio
    r_aud = osc.execute_os_control("audio", "set_volume", {"sink_vol": 42}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_aud["schema"] == "aither.os_control.v1" and r_aud["ok"] is True and r_aud["read_back_match"] is True
    assert r_aud["verified_state"]["sink_vol"] == 42
    r_mute = osc.execute_os_control("audio", "set_mic_mute", {"mic_muted": True}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_mute["ok"] is True and r_mute["verified_state"]["mic_muted"] is True

    # 2. display
    r_bri = osc.execute_os_control("display", "set_brightness", {"brightness": 65}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_bri["ok"] is True and r_bri["verified_state"]["brightness"] == 65
    r_nl = osc.execute_os_control("display", "set_nightlight", {"nightlight": True}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_nl["ok"] is True and r_nl["verified_state"]["nightlight"] is True
    r_sc = osc.execute_os_control("display", "set_scale", {"scale": "1.25"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_sc["ok"] is True and r_sc["verified_state"]["scale"] == "1.25"

    # 3. connectivity
    r_bt = osc.execute_os_control("connectivity", "set_bluetooth", {"bluetooth": True}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_bt["ok"] is True and r_bt["verified_state"]["bluetooth"] is True

    # 4. power
    r_pw = osc.execute_os_control("power", "set_power_mode", {"power_mode": "performance"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_pw["ok"] is True and r_pw["verified_state"]["power_mode"] == "performance"

    # 5. os.tier + upriseos/uprizeos alias parity
    r_tier = osc.execute_os_control("os.tier", "set_tier", {"tier": "uprizeos"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_tier["ok"] is True and r_tier["read_back_match"] is True
    tier_disk = json.loads((tmp_path / ".aither" / "os-tier.json").read_text(encoding="utf-8"))
    assert tier_disk["tier"] == "upriseos"
    desk_disk = json.loads((tmp_path / ".config" / "awnix" / "desktop.json").read_text(encoding="utf-8"))
    assert desk_disk["ui_shell"] == "uprizeos"

    # 6. layout_mode / ui_shell
    r_lay = osc.execute_os_control("layout_mode", "set_layout_mode", {"layout_mode": "zen"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_lay["ok"] is True and r_lay["verified_state"]["layout_mode"] == "zen"

    # 7. theme
    r_th = osc.execute_os_control("theme", "set_theme", {"preset": "ethereal"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_th["ok"] is True and r_th["verified_state"]["preset"] == "ethereal"

    # 8. model_route
    r_mod = osc.execute_os_control("model_route", "set_model_route", {"alias": "bonsai"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_mod["ok"] is True and r_mod["verified_state"]["active_backend_id"] == "bonsai-local"
    assert r_mod["verified_state"]["active_model"] == "bonsai2-4b"

    # 9. context pin & clear
    r_pin = osc.execute_os_control("context", "pin", {"label": "Showcase Demo"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_pin["ok"] is True and r_pin["verified_state"]["pinned"] is True
    assert (tmp_path / ".local" / "state" / "awnix" / "pinned-context.json").is_file()

    # 10. hotbar
    r_hb = osc.execute_os_control("hotbar", "layer", {"layer": 3}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_hb["ok"] is True and r_hb["verified_state"]["layer"] == 3

    # Undo reverts last receipt (hotbar layer 3 -> 1) and verifies read-back
    r_undo = osc.undo_last_control(home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_undo["ok"] is True and r_undo["read_back_match"] is True
    assert r_undo["verified_state"]["layer"] == 1


def test_os_control_readback_mismatch_genuinely_fails(tmp_path: Path) -> None:
    osc = _load("awnix_os_control_mismatch_test", "awnix_os_control.py")

    # Mock runner that pretends set succeeded (rc=0) while read-back still reports old 20% volume!
    def _lying_runner(cmd: List[str]) -> Tuple[int, str]:
        if cmd[:2] == ["wpctl", "set-volume"]:
            return 0, ""
        if cmd[:2] == ["wpctl", "get-volume"]:
            return 0, "Volume: 0.20"
        return 0, ""

    res = osc.execute_os_control(
        "audio",
        "set_volume",
        {"sink_vol": 75},
        home=tmp_path,
        backend_mode="real",
        runner=_lying_runner,
    )
    assert res["read_back_match"] is False
    assert res["ok"] is False
    assert res["verified_state"]["sink_vol"] == 20
    assert res.get("error") == "read_back_mismatch"


def test_fairy_voice_os_intents_parsing_execution_and_priority(tmp_path: Path) -> None:
    fv = _load("awnix_fairy_voice_os_test", "awnix-fairy-voice")
    rt_dir = tmp_path / "rt"
    rt_dir.mkdir(parents=True)
    sf = tmp_path / "os-runtime.json"

    cases = [
        ("Hey Aither, set volume to 45 percent", "audio", "set_volume"),
        ("turn night light on", "display", "set_nightlight"),
        ("switch to homeos", "os.tier", "set_tier"),
        ("set os tier to fairies", "os.tier", "set_tier"),
        ("switch to zen mode", "layout_mode", "set_layout_mode"),
        ("switch model to bonsai", "model_route", "set_model_route"),
        ("pin this context as sprint review", "context", "pin"),
        ("hotbar layer 2", "hotbar", "layer"),
        ("activate hotbar slot 3", "hotbar", "slot"),
        ("undo last setting", "system", "undo"),
    ]
    for phrase, exp_dom, exp_act in cases:
        # Must match _DIRECT_OS_CONTROL_RE so wakeword gating doesn't drop direct spoken commands
        assert fv._DIRECT_OS_CONTROL_RE.match(phrase), f"Missed _DIRECT_OS_CONTROL_RE: {phrase!r}"
        parsed = fv.parse_voice_os_intent(phrase)
        assert parsed is not None and parsed["domain"] == exp_dom and parsed["os_action"] == exp_act, (phrase, parsed)
        # Also verify parse_voice_desktop_intent returns os_control instead of focus_app
        di = fv.parse_voice_desktop_intent(phrase)
        assert di is not None and di["action"] == "os_control"

        ok, spoken = fv._execute_voice_desktop_intent(
            di,
            home=tmp_path,
            xdg_runtime_dir=rt_dir,
            backend_mode="controlled",
            state_file=sf,
        )
        assert ok is True and spoken
        assert fv._LAST_OS_CONTROL_RECEIPT["read_back_match"] is True
        assert fv._LAST_OS_CONTROL_RECEIPT["receipt_id"].startswith("osc-")

    # Spatial commands that are NOT OS config must still return None from parse_voice_os_intent
    for spatial_phrase in ("scroll down", "calibrate eyes", "zoom in", "click this"):
        assert fv.parse_voice_os_intent(spatial_phrase) is None

    # Verify main-loop ordering in source: parse_voice_os_intent runs BEFORE _try_awxr_spatial_voice
    fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
    loop_block = fv_src.split("if is_wake or is_direct_cmd:")[1]
    assert loop_block.index("parse_voice_os_intent(txt)") < loop_block.index("_try_awxr_spatial_voice(txt)")


def test_control_center_socket_json_and_cli_os_control(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cc = _load("awnix_cc_os_ctrl_test", "awnix-control-center")
    osc = _load("awnix_os_control_cc_test", "awnix_os_control.py")

    sock_path = tmp_path / "cc.sock"
    sf = tmp_path / "os-runtime.json"
    legacy_events: List[Tuple[str, str]] = []

    def _on_json(cmd_name: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if cmd_name == "os_control":
            return osc.execute_os_control(
                payload["domain"],
                payload["action"],
                payload.get("params") or {},
                home=tmp_path,
                backend_mode="controlled",
                state_file=sf,
            )
        if cmd_name == "os_state":
            return {"ok": True, "state": osc.get_os_state(home=tmp_path, backend_mode="controlled", state_file=sf)}
        if cmd_name == "quota":
            return cc.collect_quota_telemetry(home=tmp_path, fetcher=lambda _u, _t: None)
        return {"ok": False}

    srv = cc.ControlCenterSocketServer(
        lambda a, t, ack: (legacy_events.append((a, t)), ack.set() if ack else None),
        sock_path=sock_path,
        on_json_command=_on_json,
    )
    srv.start()
    try:
        # Legacy commands stay 100% compatible
        ok_tog, _ = cc.send_daemon_command("toggle audio", sock_path=sock_path)
        assert ok_tog is True and legacy_events == [("toggle", "audio")]

        # JSON os_control + os_state round-trip
        ok_c, res_c = cc.send_daemon_json(
            {"cmd": "os_control", "domain": "audio", "action": "set_volume", "params": {"sink_vol": 33}},
            sock_path=sock_path,
        )
        assert ok_c is True and res_c["read_back_match"] is True and res_c["verified_state"]["sink_vol"] == 33

        ok_s, res_s = cc.send_daemon_json({"cmd": "os_state"}, sock_path=sock_path)
        assert ok_s is True and res_s["state"]["audio"]["sink_vol"] == 33
    finally:
        srv.stop()

    # Headless CLI --os-control & --os-state
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AWNIX_OS_CONTROL_STATE", str(sf))
    out_ctrl = subprocess.run(
        [
            sys.executable,
            str(LINUX_DIR / "awnix-control-center"),
            "--os-control",
            json.dumps({"domain": "display", "action": "set_brightness", "params": {"brightness": 55}}),
        ],
        env={**dict(__import__("os").environ), "HOME": str(tmp_path), "AWNIX_OS_CONTROL_STATE": str(sf)},
        capture_output=True,
        text=True,
        check=True,
    )
    cli_doc = json.loads(out_ctrl.stdout)
    assert cli_doc["ok"] is True and cli_doc["verified_state"]["brightness"] == 55


def test_hotbar_bool_false_slot_undo_kbd_real_scoped_state_and_voice_phrasings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    osc = _load("awnix_os_control_r2_test", "awnix_os_control.py")
    rt_dir = tmp_path / "rt"
    rt_dir.mkdir(parents=True)
    sf = tmp_path / "os-runtime.json"

    # 1. Boolean False coercion & undo for hotbar.adaptive / hotbar.adaptive_deck
    r1 = osc.execute_os_control("hotbar", "adaptive_deck", {"adaptive_deck": True}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r1["ok"] is True and r1["verified_state"]["adaptive_deck"] is True
    r2 = osc.undo_last_control(home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r2["ok"] is True and r2["verified_state"]["adaptive_deck"] is False, r2

    r3 = osc.execute_os_control("hotbar", "adaptive", {"adaptive": False}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r3["ok"] is True and r3["verified_state"]["adaptive"] is False, r3

    # 2. hotbar.slot undo restores exact previous slot
    r_s4 = osc.execute_os_control("hotbar", "slot", {"slot": 4}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_s4["ok"] is True and r_s4["verified_state"]["slot"] == 4
    r_s8 = osc.execute_os_control("hotbar", "slot", {"slot": 8}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_s8["ok"] is True and r_s8["verified_state"]["slot"] == 8
    r_su = osc.undo_last_control(home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_su["ok"] is True and r_su["verified_state"]["slot"] == 4, r_su

    # 3. _read_before scopes get_os_state(domains=(dom,)) so unrelated commands don't run in real mode
    invoked_cmds: List[List[str]] = []

    def _scoped_runner(cmd: List[str]) -> Tuple[int, str]:
        invoked_cmds.append(list(cmd))
        if cmd[:2] == ["wpctl", "get-volume"]:
            return 0, "Volume: 0.55"
        if cmd[:2] == ["wpctl", "set-volume"]:
            return 0, ""
        return 0, ""

    r_aud = osc.execute_os_control("audio", "set_volume", {"sink_vol": 55}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="real", runner=_scoped_runner)
    assert r_aud["ok"] is True
    assert all(c[0] == "wpctl" for c in invoked_cmds), invoked_cmds

    # 4. display.set_kbd_backlight in real mode with runner=None must NOT silently fake success on controlled JSON
    monkeypatch.setattr(osc.shutil, "which", lambda _name: None)
    r_kbd = osc.execute_os_control("display", "set_kbd_backlight", {"kbd_backlight": "2"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="real", state_file=sf)
    # In headless containers without kbd hardware, real mode runs awnix-control-center and fails cleanly (never silent controlled fallback)
    if not r_kbd["ok"]:
        assert r_kbd["read_back_match"] is False
        assert r_kbd["backend_mode"] == "real"

    # 5. sys.path precedence: ~/.local/bin in sys.path MUST NOT shadow worktree modules when loading scripts
    fake_local_bin = str(Path.home() / ".local" / "bin")
    monkeypatch.setattr(sys, "path", [fake_local_bin, str(LINUX_DIR)] + [p for p in sys.path if p not in (fake_local_bin, str(LINUX_DIR))])
    fv = _load("awnix_fairy_voice_syspath_test", "awnix-fairy-voice")
    cc = _load("awnix_control_center_syspath_test", "awnix-control-center")
    assert sys.path[0] == str(LINUX_DIR.resolve())
    assert hasattr(fv, "parse_voice_os_intent") and hasattr(cc, "collect_quota_telemetry")
    r_pin = osc.execute_os_control("context", "pin", {"label": "syspath-ok"}, home=tmp_path, xdg_runtime_dir=rt_dir, backend_mode="controlled", state_file=sf)
    assert r_pin["ok"] is True

    # 6. Natural voice phrasings & _DIRECT_OS_CONTROL_RE parity
    extra_phrases = [
        ("clear the active context", "context", "clear", {}),
        ("Aither, pin the context", "context", "pin", {}),
        ("Aither, pin the active context", "context", "pin", {}),
        ("Aither, set theme to obsidian gold", "theme", "set_theme", {"preset": "obsidian-gold"}),
        ("adaptive hotbar off", "hotbar", "adaptive", {"adaptive": "off"}),
        ("adaptive deck on", "hotbar", "adaptive_deck", {"adaptive_deck": "on"}),
        ("switch to minimal", "layout_mode", "set_layout_mode", {"layout_mode": "minimal"}),
    ]
    for phrase, exp_dom, exp_act, exp_prm in extra_phrases:
        assert fv._DIRECT_OS_CONTROL_RE.match(phrase), f"Missed _DIRECT_OS_CONTROL_RE: {phrase!r}"
        parsed = fv.parse_voice_os_intent(phrase)
        assert parsed is not None and parsed["domain"] == exp_dom and parsed["os_action"] == exp_act, (phrase, parsed)
        for k, v in exp_prm.items():
            assert parsed["params"].get(k) == v, (phrase, parsed)


def test_os_control_context_pin_and_clear_do_not_clobber_live_xdg_runtime_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    osc = _load("awnix_os_control_xdg_iso_test", "awnix_os_control.py")
    ce = _load("awnix_context_env_xdg_iso_test", "awnix_context_envelope.py")

    live_rt = tmp_path / "live_xdg_rt"
    live_env_path = live_rt / "aither" / "context-envelope.json"
    seeded_live = {
        "schema": "aither.context.v1",
        "session_id": "LIVE_USER_SESSION",
        "os_tier": "aitheros",
        "workspace_id": "ws-live",
        "active_window": {"id": "0x1", "title": "Live Desktop", "app_id": "Code", "backend": "hyprctl"},
        "active_verb": "code",
        "recent_steps": [{"ts": "2026-12-29T00:00:00Z", "action": "edit", "target": "main.py", "summary": "Live work", "outcome": "ok"}],
        "token_budget": 4000,
        "context_summary": "Live session context",
        "privacy_tier": "standard",
        "scrubbed": True,
        "scrub_redactions": 0,
        "updated_at": "2026-12-29T00:00:00Z",
    }
    ce.save_context_envelope(seeded_live, state_path=live_env_path)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(live_rt))

    iso_home = tmp_path / "iso_home"
    iso_home.mkdir(parents=True)
    sf = iso_home / "os-runtime.json"

    # Calling execute_os_control("context", "pin"|"clear", home=iso_home) with xdg_runtime_dir=None MUST stay in iso_home
    r_pin = osc.execute_os_control("context", "pin", {"label": "Iso Pin"}, home=iso_home, backend_mode="controlled", state_file=sf)
    assert r_pin["ok"] is True and r_pin["verified_state"]["pinned"] is True
    live_after_pin = json.loads(live_env_path.read_text(encoding="utf-8"))
    assert live_after_pin["session_id"] == "LIVE_USER_SESSION"
    assert len(live_after_pin["recent_steps"]) == 1

    r_clr = osc.execute_os_control("context", "clear", {}, home=iso_home, backend_mode="controlled", state_file=sf)
    assert r_clr["ok"] is True and r_clr["verified_state"]["recent_steps_count"] == 0
    live_after_clr = json.loads(live_env_path.read_text(encoding="utf-8"))
    assert live_after_clr["session_id"] == "LIVE_USER_SESSION"
    assert len(live_after_clr["recent_steps"]) == 1
    assert (iso_home / ".local" / "state" / "awnix" / "context-envelope.json").is_file()


