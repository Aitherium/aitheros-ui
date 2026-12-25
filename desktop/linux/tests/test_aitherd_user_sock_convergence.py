"""Verify convergence to aitherd-user, user.sock, stt.sock, and awnix-shell-ui."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import socket
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
CONTRACT_JSON = REPO_ROOT / "packages" / "shell-contract" / "shell-contract.json"


def _load_script(path: Path, name: str) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_shell_contract_and_aither_desktop_service_prefer_aitherd_user() -> None:
    contract = json.loads(CONTRACT_JSON.read_text(encoding="utf-8"))
    rt = contract["layers"]["runtime"]
    sh = contract["layers"]["shell"]
    assert rt["user_daemon_unit"] == "aitherd-user.service"
    assert rt["user_sock"] == "$XDG_RUNTIME_DIR/aither/user.sock"
    assert rt["user_port_default"] == 10001
    assert rt["stt_unit"] == "awnix-stt.service"
    assert rt["stt_sock"] == "$XDG_RUNTIME_DIR/aither/stt.sock"
    assert rt["awsh_port"] == 8362
    assert sh["linux_overlay_unit"] == "awnix-shell-ui.service"

    unit_text = (LINUX_DIR / "aither-desktop.service").read_text(encoding="utf-8")
    assert "Wants=aitherd-user.service" in unit_text
    assert "Wants=awsh-agent.service" not in unit_text
    assert "After=graphical-session.target" in unit_text


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="AF_UNIX required")
def test_aither_desktop_prefers_user_sock_and_falls_back_to_legacy_8362() -> None:
    ad = _load_script(LINUX_DIR / "aither-desktop", "aither_desktop_p3_test")
    my_uid = os.getuid()
    exp_uport = 10000 + (my_uid - 1000) * 2 + 1 if 1000 <= my_uid < 6000 else 10001
    with tempfile.TemporaryDirectory(prefix="ad-uds-") as td:
        rt = Path(td)
        aither_dir = rt / "aither"
        aither_dir.mkdir(mode=0o700)
        os.chmod(aither_dir, 0o700)
        user_sock = aither_dir / "user.sock"
        stt_sock = aither_dir / "stt.sock"

        # Bind live 0600 user.sock and stt.sock
        u_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        tcp_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            u_srv.bind(str(user_sock))
            os.chmod(user_sock, 0o600)
            u_srv.listen(4)
            s_srv.bind(str(stt_sock))
            os.chmod(stt_sock, 0o600)
            s_srv.listen(4)
            tcp_srv.bind(("127.0.0.1", 0))
            tcp_srv.listen(4)
            legacy_port = int(tcp_srv.getsockname()[1])

            env: dict[str, str] = {"XDG_RUNTIME_DIR": str(rt)}
            mode = ad._resolve_aitherd_user_env(
                env, runtime_dir=rt, uid=my_uid, legacy_harness_port=legacy_port
            )
            assert mode == "uds"
            assert env["AITHERD_USER_SOCK"] == str(user_sock)
            assert env["AWNIX_STT_SOCK"] == str(stt_sock)
            assert env["AWNIX_USER_PORT"] == str(exp_uport)
            assert env["AITHER_HARNESS_URL"] == f"http://127.0.0.1:{exp_uport}/harness"
            assert env["AWNIX_HARNESS_PORT"] == str(exp_uport)

            # Unsafe 0666 user.sock MUST fail closed ("unsafe") — never downgrade
            os.chmod(user_sock, 0o666)
            env_bad_mode: dict[str, str] = {"XDG_RUNTIME_DIR": str(rt)}
            assert (
                ad._resolve_aitherd_user_env(
                    env_bad_mode,
                    runtime_dir=rt,
                    uid=my_uid,
                    legacy_harness_port=legacy_port,
                )
                == "unsafe"
            )
            assert "AITHER_HARNESS_URL" not in env_bad_mode
            assert "AWNIX_HARNESS_PORT" not in env_bad_mode
            os.chmod(user_sock, 0o600)

            # World-writable 0777 parent dir MUST fail closed ("unsafe")
            os.chmod(aither_dir, 0o777)
            assert not ad._validate_private_unix_sock(user_sock, expected_uid=my_uid)
            env_bad_dir: dict[str, str] = {"XDG_RUNTIME_DIR": str(rt)}
            assert (
                ad._resolve_aitherd_user_env(
                    env_bad_dir,
                    runtime_dir=rt,
                    uid=my_uid,
                    legacy_harness_port=legacy_port,
                )
                == "unsafe"
            )
            assert "AITHER_HARNESS_URL" not in env_bad_dir
            os.chmod(aither_dir, 0o700)

            # Symlinked parent dir MUST fail closed ("unsafe")
            sym_rt = rt / "sym_rt"
            sym_rt.mkdir(mode=0o700)
            (sym_rt / "aither").symlink_to(aither_dir)
            assert (
                ad._validate_private_unix_sock(
                    sym_rt / "aither" / "user.sock", expected_uid=my_uid
                )
                is False
            )
            env_sym: dict[str, str] = {"XDG_RUNTIME_DIR": str(sym_rt)}
            assert (
                ad._resolve_aitherd_user_env(
                    env_sym,
                    runtime_dir=sym_rt,
                    uid=my_uid,
                    legacy_harness_port=legacy_port,
                )
                == "unsafe"
            )
            assert "AITHER_HARNESS_URL" not in env_sym

            # Tampered 0666 stt.sock MUST fail closed ("unsafe") even if user.sock ok
            os.chmod(stt_sock, 0o666)
            env_bad_stt: dict[str, str] = {"XDG_RUNTIME_DIR": str(rt)}
            assert (
                ad._resolve_aitherd_user_env(
                    env_bad_stt,
                    runtime_dir=rt,
                    uid=my_uid,
                    legacy_harness_port=legacy_port,
                )
                == "unsafe"
            )
            assert "AITHER_HARNESS_URL" not in env_bad_stt
            os.chmod(stt_sock, 0o600)

            # Regular file at AITHERD_USER_SOCK MUST fail closed ("unsafe")
            reg_file = aither_dir / "fake-user.sock"
            reg_file.write_text("tampered", encoding="utf-8")
            os.chmod(reg_file, 0o666)
            env_reg: dict[str, str] = {
                "XDG_RUNTIME_DIR": str(rt),
                "AITHERD_USER_SOCK": str(reg_file),
            }
            assert (
                ad._resolve_aitherd_user_env(
                    env_reg,
                    runtime_dir=rt,
                    uid=my_uid,
                    legacy_harness_port=legacy_port,
                )
                == "unsafe"
            )
            assert "AITHER_HARNESS_URL" not in env_reg

            # Absent user.sock cleanly falls back to legacy TCP listener
            miss_rt = rt / "missing_rt"
            miss_rt.mkdir(mode=0o700)
            env2: dict[str, str] = {"XDG_RUNTIME_DIR": str(miss_rt)}
            mode2 = ad._resolve_aitherd_user_env(
                env2, runtime_dir=miss_rt, uid=my_uid, legacy_harness_port=legacy_port
            )
            assert mode2 == "legacy-8362"
            assert env2["AITHER_HARNESS_URL"] == f"http://127.0.0.1:{legacy_port}"
            assert env2["AWNIX_HARNESS_PORT"] == str(legacy_port)
        finally:
            os.chmod(aither_dir, 0o700)
            tcp_srv.close()
            u_srv.close()
            s_srv.close()


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="AF_UNIX required")
def test_fleet_checkin_detects_aitherd_user_shell_ui_and_stt_sock() -> None:
    fc = _load_script(LINUX_DIR / "awnix-fleet-checkin", "awnix_fleet_checkin_p3_test")
    trigger_units = {u for u, _ in fc.ACTIVE_UNIT_RESTART_TRIGGERS}
    assert "aitherd-user.service" in trigger_units
    assert "awnix-shell-ui.service" in trigger_units
    assert "awnix-stt.service" in trigger_units

    with tempfile.TemporaryDirectory(prefix="fc-uds-") as td:
        rt = Path(td)
        aither_dir = rt / "aither"
        aither_dir.mkdir(mode=0o700)
        os.chmod(aither_dir, 0o700)
        u_sock = aither_dir / "user.sock"
        s_sock = aither_dir / "stt.sock"
        su = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        ss = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            su.bind(str(u_sock))
            os.chmod(u_sock, 0o600)
            ss.bind(str(s_sock))
            os.chmod(s_sock, 0o600)

            calls: list[list[str]] = []

            def _fake_run(cmd: list[str], **_kw: Any) -> tuple[int, str, str]:
                calls.append(list(cmd))
                active_units = (
                    "aitherd-user.service",
                    "awnix-shell-ui.service",
                    "awnix-stt.service",
                )
                if cmd[-1] in active_units:
                    return 0, "active\n", ""
                return 3, "inactive\n", ""

            info = fc._detect_aitherd_user_runtime(
                runtime_dir=rt,
                env={"XDG_RUNTIME_DIR": str(rt)},
                run_cmd=_fake_run,
            )
            assert info["aitherd_user_active"] is True
            assert info["user_sock_present"] is True
            assert info["stt_sock_present"] is True
            assert info["shell_ui_active"] is True
            assert info["stt_unit_active"] is True
            assert stat.S_IMODE(os.lstat(u_sock).st_mode) == 0o600

            # World-writable 0777 parent dir MUST be rejected by fleet-checkin
            os.chmod(aither_dir, 0o777)
            info_bad = fc._detect_aitherd_user_runtime(
                runtime_dir=rt,
                env={"XDG_RUNTIME_DIR": str(rt)},
                run_cmd=_fake_run,
            )
            assert info_bad["user_sock_present"] is False
            assert info_bad["stt_sock_present"] is False
            os.chmod(aither_dir, 0o700)

            # Symlinked parent dir MUST be rejected by fleet-checkin
            sym_rt = rt / "sym_fc"
            sym_rt.mkdir(mode=0o700)
            (sym_rt / "aither").symlink_to(aither_dir)
            info_sym = fc._detect_aitherd_user_runtime(
                runtime_dir=sym_rt,
                env={"XDG_RUNTIME_DIR": str(sym_rt)},
                run_cmd=_fake_run,
            )
            assert info_sym["user_sock_present"] is False
            assert info_sym["stt_sock_present"] is False
        finally:
            os.chmod(aither_dir, 0o700)
            su.close()
            ss.close()
