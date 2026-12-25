"""Tests for Gap 6: fleet-checkin Hello/ACP auto-bootstrap, upgraded aither-hello CLI, and zero-CLI Hearth Hello UI."""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import json
import types
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. awnix-fleet-checkin artifact discovery & auto-bootstrap
# ---------------------------------------------------------------------------


def test_fleet_checkin_discovers_neural_sync_and_system_unit(tmp_path: Path) -> None:
    fc = _load_script("fc_hello_plan", LINUX_DIR / "awnix-fleet-checkin")
    src_linux = tmp_path / "desktop" / "linux"
    src_linux.mkdir(parents=True)
    (src_linux / "awnix_hello_neural.py").write_text("# neural\n", encoding="utf-8")
    (src_linux / "awnix_hello_sync.py").write_text("# sync\n", encoding="utf-8")
    (src_linux / "aither-hellod-system.service").write_text("[Unit]\nDescription=System Hello\n", encoding="utf-8")

    bins = fc._discover_managed_bins(src_linux)
    assert "awnix_hello_neural.py" in bins
    assert "awnix_hello_sync.py" in bins

    fake_home = tmp_path / "home"
    plan = fc._collect_artifact_plan(src_linux, fake_home, top_bar_mode="dual")
    labels = {rel: (dst, grp) for _src, dst, _mode, grp, rel in plan}
    assert "bin/awnix_hello_neural.py" in labels
    assert "bin/awnix_hello_sync.py" in labels
    assert "aither-hello-systemd/aither-hellod-system.service" in labels
    dst_unit, grp_unit = labels["aither-hello-systemd/aither-hellod-system.service"]
    assert dst_unit == fake_home / ".local/share/aither-hello/systemd/aither-hellod-system.service"
    assert grp_unit == "aither-hello-systemd"

    triggers = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert "awnix_hello_neural.py" in triggers["aither-hellod.service"]
    assert "awnix_hello_sync.py" in triggers["aither-hellod.service"]
    assert "awnix_hello_sync.py" in triggers["awnix-fairy-voice.service"]


def test_bootstrap_hellod_acp_mic_and_neural_models_idempotent(tmp_path: Path) -> None:
    fc = _load_script("fc_hello_boot", LINUX_DIR / "awnix-fleet-checkin")
    af = _load_script("af_real", LINUX_DIR / "awnix_audio_fix.py")

    fake_home = tmp_path / "home"
    bin_dir = fake_home / ".local/bin"
    unit_dir = fake_home / ".config/systemd/user"
    bin_dir.mkdir(parents=True)
    unit_dir.mkdir(parents=True)
    (bin_dir / "aither-hellod").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (bin_dir / "awnix_audio_fix.py").write_text("# stub\n", encoding="utf-8")
    (unit_dir / "aither-hellod.service").write_text("[Unit]\nDescription=Hello\n", encoding="utf-8")

    fake_cards = tmp_path / "cards"
    fake_cards.write_text(
        " 3 [acppdmmach     ]: acp-pdm-mach - acp-pdm-mach\n"
        "                      Framework-Laptop16AMDRyzenAI300Series\n",
        encoding="utf-8",
    )

    state = {"hellod_active": False, "wp_restarts": 0, "downloads": 0, "models_ready": False}
    calls: List[List[str]] = []

    def fake_run_cmd(argv: Sequence[str], timeout: int = 15, env: Any = None) -> Tuple[int, str, str]:
        calls.append(list(argv))
        if argv[:3] == ["systemctl", "--user", "is-active"]:
            unit = argv[-1]
            if unit == "aither-hellod.service":
                return (0, "active\n", "") if state["hellod_active"] else (3, "inactive\n", "")
            if unit == "wireplumber.service":
                return (0, "active\n", "")
        if argv[:4] == ["systemctl", "--user", "enable", "--now"] and argv[-1] == "aither-hellod.service":
            state["hellod_active"] = True
            return (0, "", "")
        if argv[:3] == ["systemctl", "--user", "restart"] and argv[-1] == "wireplumber.service":
            state["wp_restarts"] += 1
            return (0, "", "")
        return (0, "", "")

    fake_neural = types.SimpleNamespace(
        model_status=lambda models_dir=None: {
            "ok": True,
            "ready": state["models_ready"],
            "face_ready": state["models_ready"],
            "voice_ready": state["models_ready"],
            "backend_label": "ONNX Neural (SFace + WeSpeaker)" if state["models_ready"] else "Fallback (HOG + Spectral)",
            "missing": [] if state["models_ready"] else ["face_recognizer", "speaker_verifier"],
        },
        ensure_models=lambda download=True, models_dir=None: (
            state.__setitem__("downloads", state["downloads"] + 1)
            or state.__setitem__("models_ready", True)
            or {
                "ok": True,
                "ready": True,
                "downloaded": ["face_recognizer", "speaker_verifier"],
                "backend_label": "ONNX Neural (SFace + WeSpeaker)",
            }
        ),
    )

    # First run: starts hellod, writes 51-amd-acp-mic-fix.conf + reloads wireplumber, downloads models
    rec1 = fc._bootstrap_aither_hello_and_audio(
        fake_home,
        bin_dir,
        unit_dir,
        dry_run=False,
        run_cmd=fake_run_cmd,
        asound_cards_path=fake_cards,
        allow_pw_dump=False,
        allow_model_download=True,
        network_check_fn=lambda: True,
        neural_module=fake_neural,
        audio_fix_module=af,
    )
    assert rec1["ok"] is True
    assert rec1["hellod"]["status"] == "started"
    assert rec1["hellod"]["active"] is True
    assert rec1["amd_acp_mic"]["status"] == "rule_installed"
    assert rec1["amd_acp_mic"]["written"] is True
    assert rec1["amd_acp_mic"]["reloaded"] is True
    assert state["wp_restarts"] == 1
    wp_rule = fake_home / ".config/wireplumber/wireplumber.conf.d/51-amd-acp-mic-fix.conf"
    assert wp_rule.is_file()
    assert "acp-pdm-mach" in wp_rule.read_text(encoding="utf-8")
    assert rec1["neural_models"]["status"] == "downloaded"
    assert rec1["neural_models"]["ready"] is True
    assert state["downloads"] == 1

    # Second run: 100% idempotent — zero restarts, zero rewrites, zero downloads
    calls.clear()
    rec2 = fc._bootstrap_aither_hello_and_audio(
        fake_home,
        bin_dir,
        unit_dir,
        dry_run=False,
        run_cmd=fake_run_cmd,
        asound_cards_path=fake_cards,
        allow_pw_dump=False,
        allow_model_download=True,
        network_check_fn=lambda: True,
        neural_module=fake_neural,
        audio_fix_module=af,
    )
    assert rec2["hellod"]["status"] == "active"
    assert rec2["hellod"]["started"] is False
    assert rec2["amd_acp_mic"]["status"] == "already_installed"
    assert rec2["amd_acp_mic"]["written"] is False
    assert rec2["amd_acp_mic"]["reloaded"] is False
    assert rec2["neural_models"]["status"] == "ready"
    assert state["wp_restarts"] == 1
    assert state["downloads"] == 1
    assert not any("restart" in c or "enable" in c for c in calls)


def test_bootstrap_headless_offline_and_dry_run_safe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fc = _load_script("fc_hello_headless", LINUX_DIR / "awnix-fleet-checkin")
    af = _load_script("af_real2", LINUX_DIR / "awnix_audio_fix.py")
    # Simulate minimal CI host lacking PipeWire / systemd binaries on PATH
    monkeypatch.setattr(fc.shutil, "which", lambda _cmd: None)

    fake_home = tmp_path / "home"
    bin_dir = fake_home / ".local/bin"
    unit_dir = fake_home / ".config/systemd/user"
    bin_dir.mkdir(parents=True)
    unit_dir.mkdir(parents=True)
    (bin_dir / "aither-hellod").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (bin_dir / "awnix_audio_fix.py").write_text("# stub\n", encoding="utf-8")
    (unit_dir / "aither-hellod.service").write_text("[Unit]\nDescription=Hello\n", encoding="utf-8")

    no_acp_cards = tmp_path / "cards_no_acp"
    no_acp_cards.write_text(" 0 [NVidia ]: HDA-Intel - HDA NVidia\n", encoding="utf-8")

    def bus_error_run_cmd(argv: Sequence[str], timeout: int = 15, env: Any = None) -> Tuple[int, str, str]:
        return (1, "", "Failed to connect to bus: No medium found")

    fake_neural_missing = types.SimpleNamespace(
        model_status=lambda models_dir=None: {"ok": True, "ready": False, "missing": ["face_recognizer"]},
        ensure_models=lambda download=True, models_dir=None: (_ for _ in ()).throw(AssertionError("should not download offline")),
    )

    rec = fc._bootstrap_aither_hello_and_audio(
        fake_home,
        bin_dir,
        unit_dir,
        dry_run=False,
        run_cmd=bus_error_run_cmd,
        asound_cards_path=no_acp_cards,
        allow_pw_dump=False,
        allow_model_download=True,
        network_check_fn=lambda: False,
        neural_module=fake_neural_missing,
        audio_fix_module=af,
    )
    assert rec["ok"] is True
    assert rec["hellod"]["status"] == "skipped_no_systemd_bus"
    assert rec["amd_acp_mic"]["status"] == "not_present"
    assert rec["neural_models"]["status"] == "skipped_offline"

    # Dry-run with ACP DMIC present via pw-dump fallback writes nothing
    rec_dry = fc._bootstrap_aither_hello_and_audio(
        fake_home,
        bin_dir,
        unit_dir,
        dry_run=True,
        run_cmd=lambda argv, timeout=15, env=None: (0, '[{"node.name":"alsa_input.acp-pdm-mach"}]', "")
        if argv == ["pw-dump"]
        else (3, "inactive", ""),
        asound_cards_path=no_acp_cards,
        allow_pw_dump=True,
        allow_model_download=True,
        neural_module=fake_neural_missing,
        audio_fix_module=af,
    )
    assert rec_dry["hellod"]["status"] == "would_start"
    assert rec_dry["amd_acp_mic"]["status"] == "would_write_rule"
    assert rec_dry["amd_acp_mic"]["source"] == "pw_dump"
    assert rec_dry["neural_models"]["status"] == "would_download"
    assert not (fake_home / ".config/wireplumber/wireplumber.conf.d/51-amd-acp-mic-fix.conf").exists()


def test_run_checkin_includes_hello_audio_bootstrap_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fc = _load_script("fc_hello_receipt", LINUX_DIR / "awnix-fleet-checkin")
    fake_home = tmp_path / "home"
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    rc, rec = fc.run_checkin(
        trigger="manual",
        source_dir=LINUX_DIR.parent.parent,
        home=fake_home,
        dry_run=True,
        run_cmd=lambda argv, timeout=45, env=None: (3, "inactive", "")
        if argv and argv[0] == "systemctl"
        else fc._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert "hello_audio_bootstrap" in rec
    assert rec["hello_audio_bootstrap"]["ok"] is True


# ---------------------------------------------------------------------------
# 2. Upgraded aither-hello CLI (models, system, option, unified voice, 4-service PAM)
# ---------------------------------------------------------------------------


def test_aither_hello_cli_models_and_system_subcommands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli_mod = _load_script("aither_hello_cli_g6", LINUX_DIR / "aither-hello")

    # 1. Models status & ensure with mocked awnix_hello_neural
    fake_neural = types.SimpleNamespace(
        model_status=lambda models_dir=None: {
            "ok": True,
            "ready": True,
            "face_ready": True,
            "voice_ready": True,
            "backend_label": "ONNX Neural (SFace + WeSpeaker)",
            "models_dir": str(models_dir or tmp_path / "models"),
        },
        ensure_models=lambda download=True, models_dir=None: {
            "ok": True,
            "ready": True,
            "downloaded": ["face_recognizer"] if download else [],
            "backend_label": "ONNX Neural (SFace + WeSpeaker)",
        },
    )
    monkeypatch.setattr(cli_mod, "_load_neural_module", lambda: fake_neural)

    assert cli_mod.main(["models", "status", "--json"]) == 0
    out_st = json.loads(capsys.readouterr().out)
    assert out_st["ready"] is True
    assert out_st["backend_label"] == "ONNX Neural (SFace + WeSpeaker)"

    assert cli_mod.main(["models", "ensure", "--json"]) == 0
    out_en = json.loads(capsys.readouterr().out)
    assert out_en["ok"] is True
    assert out_en["downloaded"] == ["face_recognizer"]

    # Graceful fallback when neural module is unavailable
    monkeypatch.setattr(cli_mod, "_load_neural_module", lambda: None)
    assert cli_mod.main(["--socket", str(tmp_path / "missing.sock"), "models", "status", "--json"]) == 1
    out_miss = json.loads(capsys.readouterr().out)
    assert out_miss["available"] is False
    assert out_miss["error"] == "awnix_hello_neural_not_installed"

    # 2. System install, sync, status + /etc/pam.d/greetd wiring
    pam_dir = tmp_path / "pam.d"
    pam_dir.mkdir()
    (pam_dir / "greetd").write_text("#%PAM-1.0\nauth       substack    system-auth\n", encoding="utf-8")
    fake_so = tmp_path / "pam_aither_hello.so"
    fake_so.write_bytes(b"\x7fELF")
    fake_unit = tmp_path / "aither-hellod-system.service"
    fake_unit.write_text("[Unit]\nDescription=System Hello\n", encoding="utf-8")

    sync_calls: List[Tuple[str, Any]] = []
    fake_sync = types.SimpleNamespace(
        install_system_daemon=lambda bdir, usrc: (
            sync_calls.append(("install", (str(bdir), str(usrc))))
            or {"ok": True, "unit": "/etc/systemd/system/aither-hellod-system.service", "active": True}
        ),
        sync_user_vault_to_system=lambda user, udir: (
            sync_calls.append(("sync", (user, str(udir))))
            or {"ok": True, "user": user, "synced_templates": 2}
        ),
        system_daemon_status=lambda user=None: {
            "ok": True,
            "installed": True,
            "active": True,
            "socket_ready": True,
            "user_synced": True,
        },
    )
    monkeypatch.setattr(cli_mod, "_load_sync_module", lambda: fake_sync)

    res_inst = cli_mod.system_install_action(
        "alice",
        bin_dir=tmp_path,
        unit_src=fake_unit,
        user_store_dir=tmp_path / "store",
        so_path=str(fake_so),
        pam_dir=pam_dir,
    )
    assert res_inst["ok"] is True
    assert res_inst["vault_sync"]["ok"] is True
    assert res_inst["pam_greetd"]["ok"] is True
    assert "greetd" in res_inst["pam_greetd"]["updated"]
    greetd_txt = (pam_dir / "greetd").read_text(encoding="utf-8")
    assert "pam_aither_hello.so service=greetd" in greetd_txt
    assert greetd_txt.index("pam_aither_hello.so") < greetd_txt.index("system-auth")

    res_sys_st = cli_mod.system_status_action("alice", pam_dir=pam_dir, so_path=str(fake_so))
    assert res_sys_st["ok"] is True
    assert res_sys_st["active"] is True
    assert res_sys_st["pam_greetd"]["services"]["greetd"]["enabled"] is True


def test_aither_hello_enroll_voice_unified_and_face_system_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli_mod = _load_script("aither_hello_cli_sync", LINUX_DIR / "aither-hello")

    events: List[str] = []
    fake_sync = types.SimpleNamespace(
        sync_voice_enrollment=lambda raw_pcm, user, phrase="aither unlock", label="voiceprint", hello_store_dir=None: (
            events.append(f"voice_unified:{user}:{phrase}:{len(raw_pcm)}")
            or {
                "ok": True,
                "unified": True,
                "hello_template": {"id": "voice_abc"},
                "rms": 0.14,
            }
        ),
        system_daemon_status=lambda user=None: {
            "ok": True,
            "unit_installed": True,
            "active": True,
            "ping_ok": True,
            "ready_for_greetd": True,
        },
        sync_user_vault_to_system=lambda user, udir: (
            events.append(f"sys_sync:{user}")
            or {"ok": True, "synced": True, "user": user}
        ),
    )
    fake_audio = types.SimpleNamespace(
        wpctl_get_volume=lambda target: (90, False),
        capture_pcm_bytes=lambda target, duration_s=3.0, rate=16000, channels=1: (b"\x10\x00" * 16000, None),
    )
    monkeypatch.setattr(cli_mod, "_load_sync_module", lambda: fake_sync)
    monkeypatch.setattr(cli_mod, "_load_audio_fix_module", lambda: fake_audio)

    class _FakeCli:
        def enroll(self, user: str, modality: str, **kwargs: Any) -> Dict[str, Any]:
            events.append(f"daemon_enroll:{modality}:{user}")
            return {"ok": True, "modality": modality, "template": {"id": f"{modality}_1"}, "liveness": 0.92}

    fake_cli = _FakeCli()
    v_res = cli_mod.enroll_action(fake_cli, "alice", "voice", phrase="open sesame", user_store_dir=tmp_path / "vault")
    assert v_res["ok"] is True
    assert v_res["unified_voice_sync"] is True
    assert v_res["template"]["id"] == "voice_abc"
    assert v_res["system_sync"]["ok"] is True
    assert any(e.startswith("voice_unified:alice:open sesame:") for e in events)
    assert "sys_sync:alice" in events

    events.clear()
    f_res = cli_mod.enroll_action(fake_cli, "alice", "face", user_store_dir=tmp_path / "vault")
    assert f_res["ok"] is True
    assert f_res["system_sync"]["ok"] is True
    assert events == ["daemon_enroll:face:alice", "sys_sync:alice"]


def test_aither_hello_option_require_phrase_and_four_service_pam(tmp_path: Path) -> None:
    cli_mod = _load_script("aither_hello_cli_opt", LINUX_DIR / "aither-hello")

    class _OfflineCli:
        def request(self, payload: Dict[str, Any], timeout_s: float = 2.0) -> Dict[str, Any]:
            return {"ok": False, "error": "daemon_offline"}

    store_dir = tmp_path / "vault"
    res_set = cli_mod.option_set_action(_OfflineCli(), "alice", "require_phrase", "true", store_dir=store_dir, explicit_socket=True)
    assert res_set["ok"] is True
    assert res_set["require_phrase"] is True

    res_get = cli_mod.option_get_action(_OfflineCli(), "alice", store_dir=store_dir)
    assert res_get["ok"] is True
    assert res_get["require_phrase"] is True

    # 4-service PAM enable / status / disable including greetd
    pam_dir = tmp_path / "pam.d"
    pam_dir.mkdir()
    for svc in ("swaylock", "sudo", "polkit-1", "greetd"):
        (pam_dir / svc).write_text("#%PAM-1.0\nauth        sufficient   pam_unix.so\nauth        include      system-auth\n", encoding="utf-8")
    fake_so = tmp_path / "pam_aither_hello.so"
    fake_so.write_bytes(b"\x7fELF")

    svcs = cli_mod._parse_pam_services("swaylock,sudo,polkit-1,greetd")
    assert svcs == ["swaylock", "sudo", "polkit-1", "greetd"]
    assert cli_mod._parse_pam_services("all") == ["swaylock", "sudo", "polkit-1", "greetd"]
    with pytest.raises(ValueError):
        cli_mod._parse_pam_services("../passwd")

    en = cli_mod.pam_enable(svcs, pam_dir=pam_dir, so_path=str(fake_so), auto_build=False)
    assert en["ok"] is True
    assert en["updated"] == ["swaylock", "sudo", "polkit-1", "greetd"]

    st = cli_mod.pam_status(svcs, pam_dir=pam_dir, so_path=str(fake_so))
    assert all(st["services"][s]["enabled"] for s in svcs)

    dis = cli_mod.pam_disable(svcs, pam_dir=pam_dir)
    assert dis["ok"] is True
    assert dis["disabled"] == ["swaylock", "sudo", "polkit-1", "greetd"]
    st2 = cli_mod.pam_status(svcs, pam_dir=pam_dir, so_path=str(fake_so))
    assert all(not st2["services"][s]["enabled"] for s in svcs)


# ---------------------------------------------------------------------------
# 3. Zero-CLI Hearth Hello UI (`awnix-shell-mode`)
# ---------------------------------------------------------------------------


def test_hearth_hello_ui_helpers_and_zero_cli_labels(tmp_path: Path) -> None:
    shell_path = LINUX_DIR / "awnix-shell-mode"
    sm = _load_script("awnix_shell_mode_hello_g6", shell_path)

    # Neural backend pill states
    lbl_ok, cls_ok, dl_ok = sm._hello_backend_badge(
        {"neural": {"ready": True, "face_ready": True, "voice_ready": True, "backend_label": "ONNX Neural (SFace + WeSpeaker)"}}
    )
    assert lbl_ok == "ONNX Neural (SFace + WeSpeaker)"
    assert cls_ok == ""
    assert dl_ok is False

    lbl_fb, cls_fb, dl_fb = sm._hello_backend_badge({"neural": {"ready": False, "face_ready": False, "voice_ready": False}})
    assert lbl_fb == "Fallback (Click Download Models)"
    assert cls_fb == "warn"
    assert dl_fb is True

    # require_phrase reader
    assert sm._hello_read_require_phrase({"require_phrase": True}) is True
    assert sm._hello_read_require_phrase({"options": {"require_phrase": True}}) is True
    opt_file = tmp_path / "options.json"
    opt_file.write_text(json.dumps({"alice": {"require_phrase": True}}), encoding="utf-8")
    assert sm._hello_read_require_phrase({"user": "alice"}, options_path=opt_file) is True
    assert sm._hello_read_require_phrase({"user": "bob"}, options_path=opt_file) is False

    # 4-service PAM button helper covering Lock · Sudo · Polkit · Cold-Boot Login
    on_off, lbl_off = sm._hello_pam_button_state(
        {"pam_services": {"swaylock": True, "sudo": True, "polkit-1": True, "greetd": False}},
        target_services=("swaylock", "sudo", "polkit-1", "greetd"),
    )
    assert on_off is False
    assert "Enable PAM Login (Lock" in lbl_off
    assert "Cold-Boot Login" in lbl_off

    on_all, lbl_all = sm._hello_pam_button_state(
        {"pam_services": {"swaylock": True, "sudo": True, "polkit-1": True, "greetd": True}},
        target_services=("swaylock", "sudo", "polkit-1", "greetd"),
    )
    assert on_all is True
    assert "Cold-Boot" in lbl_all and "Disable" in lbl_all

    # Audit Hello tab UI labels, headings, and tooltips: ZERO CLI commands allowed!
    src = shell_path.read_text(encoding="utf-8")
    assert "\r" not in src
    start = src.index("# --- TAB 3: AITHER HELLO")
    end = src.index('stack.add_named(p_hello, "hello")', start)
    hello_block = src[start:end]

    assert "Download Models" in hello_block
    assert "Spoken Passphrase:" in hello_block
    assert "Cold-Boot Login" in hello_block
    assert '"system", "install"' in hello_block
    assert '"swaylock,sudo,polkit-1,greetd"' in hello_block

    # Parse all UI text setter calls inside the Hello tab block (labels, tooltips, headings)
    tree = ast.parse("def _f():\n" + "\n".join("    " + ln for ln in hello_block.splitlines()))
    forbidden_cli_tokens = (
        "aither-hello ",
        "aither-hellod",
        "awnix-mic-fix",
        "systemctl ",
        "sudo ",
        "wpctl ",
        "pw-dump",
        "--services",
        "--json",
        ":10004",
        "greetd",
    )
    ui_strings: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn_name = ""
            if isinstance(node.func, ast.Attribute):
                fn_name = node.func.attr
            elif isinstance(node.func, ast.Name):
                fn_name = node.func.id
            if fn_name in ("Button", "Label", "set_label", "set_text", "set_tooltip_text", "set_tooltip_markup", "_tab_sub"):
                for arg in list(node.args) + [kw.value for kw in node.keywords]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        ui_strings.append(arg.value)
    assert ui_strings, "Expected UI strings in Hello tab"
    for text in ui_strings:
        for bad in forbidden_cli_tokens:
            assert bad not in text, f"CLI token {bad!r} leaked into Hello UI text: {text!r}"
