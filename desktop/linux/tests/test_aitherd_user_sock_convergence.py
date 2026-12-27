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
def test_aither_desktop_prefers_live_pty_harness_over_aitherd_user_stub() -> None:
    import http.server
    import threading

    ad = _load_script(LINUX_DIR / "aither-desktop", "aither_desktop_p3_pty_test")
    my_uid = os.getuid()
    exp_uport = 10000 + (my_uid - 1000) * 2 + 1 if 1000 <= my_uid < 6000 else 10001

    class _HealthHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            payload = json.dumps(
                {
                    "ok": True,
                    "service": "aithershell-harness",
                    "harnesses_installed": ["awsh", "terminal"],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: Any) -> None:
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _HealthHandler)
    pty_port = int(httpd.server_address[1])
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        with tempfile.TemporaryDirectory(prefix="ad-uds-pty-") as td:
            rt = Path(td)
            aither_dir = rt / "aither"
            aither_dir.mkdir(mode=0o700)
            os.chmod(aither_dir, 0o700)
            user_sock = aither_dir / "user.sock"
            u_srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                u_srv.bind(str(user_sock))
                os.chmod(user_sock, 0o600)
                u_srv.listen(4)

                env: dict[str, str] = {"XDG_RUNTIME_DIR": str(rt)}
                mode = ad._resolve_aitherd_user_env(
                    env, runtime_dir=rt, uid=my_uid, legacy_harness_port=pty_port
                )
                assert mode == "uds"
                assert env["AITHERD_USER_SOCK"] == str(user_sock)
                assert env["AWNIX_USER_PORT"] == str(exp_uport)
                assert env["AITHER_HARNESS_URL"] == f"http://127.0.0.1:{pty_port}"
                assert env["AWDESK_HARNESS_URL"] == f"http://127.0.0.1:{pty_port}"
                assert env["AWNIX_HARNESS_PORT"] == str(pty_port)
            finally:
                u_srv.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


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


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="AF_UNIX required")
def test_fleet_checkin_retires_superseded_units_only_when_aitherd_live_and_rolls_back(
    tmp_path: Path,
) -> None:
    fc = _load_script(LINUX_DIR / "awnix-fleet-checkin", "awnix_fleet_checkin_retire_test")

    # Mission Control (:9446) and Strata (:9445) MUST NOT be in AITHERD_USER_ABSORBED_UNITS.
    assert "awnix-mission-control.service" not in fc.AITHERD_USER_ABSORBED_UNITS
    assert "awnix-strata-files.service" not in fc.AITHERD_USER_ABSORBED_UNITS
    assert {
        "awsh-agent.service",
        "awsh-harness.service",
        "awnix-contextd.service",
        "aither-execd.service",
        "awnix-rc.service",
        "awrise.timer",
        "awrise.service",
    }.issubset(fc.AITHERD_USER_ABSORBED_UNITS)

    home = tmp_path / "home"
    u_dir = home / ".config" / "systemd" / "user"
    wants = u_dir / "default.target.wants"
    wants.mkdir(parents=True)
    global_dir = tmp_path / "usr_user"
    etc_dir = tmp_path / "etc_user"
    (etc_dir / "default.target.wants").mkdir(parents=True)
    (etc_dir / "timers.target.wants").mkdir(parents=True)
    global_dir.mkdir(parents=True)
    (home / ".config" / "awnix").mkdir(parents=True)

    # Seed legacy units + awsh-agent-tailnet Requires=awsh-agent.service + desktop.json
    for u in (
        "awnix-contextd.service",
        "aither-execd.service",
        "awnix-console-ui.service",
        "awnix-agent-port9001.service",
        "awnix-mission-control.service",
        "aither-node-beat.service",
    ):
        (u_dir / u).write_text("[Unit]\nDescription=test\n", encoding="utf-8")
        (wants / u).symlink_to(u_dir / u)
    for gu in ("awsh-agent.service", "awsh-harness.service", "awnix-rc.service", "awrise.timer"):
        (global_dir / gu).write_text("[Unit]\nDescription=global\n", encoding="utf-8")
        sub = "timers.target.wants" if gu.endswith(".timer") else "default.target.wants"
        (etc_dir / sub / gu).symlink_to(global_dir / gu)

    tailnet_u = u_dir / "awsh-agent-tailnet.service"
    tailnet_u.write_text(
        "[Unit]\nAfter=awsh-agent.service\nRequires=awsh-agent.service\n[Service]\nExecStart=/bin/true\n",
        encoding="utf-8",
    )
    dcfg_p = home / ".config" / "awnix" / "desktop.json"
    dcfg_p.write_text(
        json.dumps({"schema": 2, "modules": {"port9001": True, "gestures": True}}),
        encoding="utf-8",
    )

    active_units: set[str] = {
        "awnix-contextd.service",
        "aither-execd.service",
        "awnix-rc.service",
        "awrise.timer",
        "awsh-agent.service",
        "awsh-harness.service",
        "awnix-console-ui.service",
        "awnix-agent-port9001.service",
        "awsh-agent-tailnet.service",
        "awnix-mission-control.service",
        "aither-node-beat.service",
    }
    enabled_units: set[str] = set(active_units)
    calls: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kw: Any) -> tuple[int, str, str]:
        calls.append(list(cmd))
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            u = cmd[-1]
            return (0, "active\n", "") if u in active_units else (3, "inactive\n", "")
        if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
            u = cmd[-1]
            return (0, "enabled\n", "") if u in enabled_units else (1, "disabled\n", "")
        if cmd[:4] == ["systemctl", "--user", "disable", "--now"]:
            u = cmd[-1]
            active_units.discard(u)
            enabled_units.discard(u)
            return 0, "", ""
        return 0, "", ""

    # 1) Pre-aitherd node (all boundaries inactive) -> ZERO units touched!
    rt_pre = {
        "aitherd_user_active": False,
        "user_sock_present": False,
        "user_sock_live": False,
        "aitherd_agent_active": False,
        "aitherd_host_active": False,
        "aitherd_fleet_endpoint_active": False,
        "shell_ui_active": False,
        "shell_ui_available": False,
    }
    res_pre = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_pre,
        env={},
        run_cmd=_fake_run,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert res_pre["retired"] == []
    assert res_pre["ondemand_disabled"] == []
    assert "awnix-contextd.service" in active_units
    assert "awsh-agent.service" in active_units
    assert json.loads(dcfg_p.read_text(encoding="utf-8"))["modules"]["port9001"] is True

    # 2) Post-reboot aitherd node -> retires exact superseded units, keeps mission-control & node-beat!
    rt_live = {
        "aitherd_user_active": True,
        "user_sock_present": True,
        "user_sock_live": True,
        "aitherd_agent_active": True,
        "aitherd_host_active": True,
        "aitherd_fleet_endpoint_active": False,
        "shell_ui_active": False,
        "shell_ui_available": False,
    }
    res_live = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_live,
        env={},
        run_cmd=_fake_run,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert set(res_live["retired"]) >= {
        "awsh-agent.service",
        "awsh-harness.service",
        "awnix-contextd.service",
        "aither-execd.service",
        "awnix-rc.service",
        "awrise.timer",
        "awnix-agent-port9001.service",
    }
    assert res_live["ondemand_disabled"] == ["awnix-console-ui.service"]
    assert "awsh-agent-tailnet.service" in res_live["rewritten_units"]
    assert "Wants=aitherd-user.service" in tailnet_u.read_text(encoding="utf-8")
    assert "Requires=awsh-agent.service" not in tailnet_u.read_text(encoding="utf-8")

    # Masked units point to /dev/null; on-demand console-ui is NOT masked; active non-superseded stay live!
    assert (u_dir / "awnix-rc.service").is_symlink() and os.readlink(u_dir / "awnix-rc.service") == "/dev/null"
    assert (u_dir / "awsh-agent.service").is_symlink() and os.readlink(u_dir / "awsh-agent.service") == "/dev/null"
    assert not ((u_dir / "awnix-console-ui.service").is_symlink() and os.readlink(u_dir / "awnix-console-ui.service") == "/dev/null")
    assert "awnix-mission-control.service" in active_units
    assert "aither-node-beat.service" in active_units

    dcfg_after = json.loads(dcfg_p.read_text(encoding="utf-8"))
    assert dcfg_after["modules"]["port9001"] is False
    assert dcfg_after["aitherd_port9001_migrated"] is True

    # 3) Second run is 100% idempotent (zero duplicate work)
    res_again = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_live,
        env={},
        run_cmd=_fake_run,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert res_again["retired"] == []
    assert res_again["ondemand_disabled"] == []

    # 4) Rollback to pre-aitherd deployment cleanly unmasks retired units!
    res_rb = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_pre,
        env={},
        run_cmd=_fake_run,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert "awnix-rc.service" in res_rb["unmasked"]
    assert "awsh-agent.service" in res_rb["unmasked"]
    assert not (u_dir / "awnix-rc.service").exists()


def test_shell_ui_consolidation_switch_and_rollback(tmp_path: Path) -> None:
    fc = _load_script(LINUX_DIR / "awnix-fleet-checkin", "awnix_fleet_checkin_shellui_test")
    home = tmp_path / "home"
    u_dir = home / ".config" / "systemd" / "user"
    u_dir.mkdir(parents=True)
    (home / ".config" / "awnix").mkdir(parents=True)
    global_dir = tmp_path / "usr_user"
    global_dir.mkdir(parents=True)
    etc_dir = tmp_path / "etc_user"
    etc_dir.mkdir(parents=True)

    for u in ("awnix-radial.service", "awnix-right-handle.service", "awnix-window-fx.service"):
        (u_dir / u).write_text("[Unit]\nDescription=legacy overlay\n", encoding="utf-8")

    # Case A: awnix-shell-ui fails to stay active -> automatic rollback restores legacy overlays
    active_a = {"awnix-radial.service", "awnix-window-fx.service"}

    def _run_fail(cmd: list[str], **_kw: Any) -> tuple[int, str, str]:
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return (0, "active\n", "") if cmd[-1] in active_a else (3, "inactive\n", "")
        if cmd[:4] == ["systemctl", "--user", "disable", "--now"]:
            active_a.discard(cmd[-1])
            return 0, "", ""
        if cmd[:4] == ["systemctl", "--user", "enable", "--now"]:
            active_a.add(cmd[-1])
            return 0, "", ""
        return 0, "", ""

    rt_fail = {
        "aitherd_user_active": True,
        "user_sock_present": True,
        "user_sock_live": True,
        "aitherd_agent_active": False,
        "aitherd_host_active": False,
        "aitherd_fleet_endpoint_active": False,
        "shell_ui_active": False,
        "shell_ui_available": True,
    }
    res_fail = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_fail,
        env={},
        run_cmd=_run_fail,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert res_fail["shell_ui_rolled_back"] is True
    assert res_fail["shell_ui_switched"] is False
    assert {"awnix-radial.service", "awnix-window-fx.service"}.issubset(active_a)
    assert not (u_dir / "awnix-radial.service").is_symlink()

    # Case B: awnix-shell-ui starts cleanly -> legacy overlays retired & masked
    for u in ("awnix-radial.service", "awnix-right-handle.service", "awnix-window-fx.service"):
        (u_dir / u).write_text("[Unit]\nDescription=legacy overlay\n", encoding="utf-8")
    active_b = {"awnix-radial.service", "awnix-window-fx.service"}

    def _run_ok(cmd: list[str], **_kw: Any) -> tuple[int, str, str]:
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return (0, "active\n", "") if cmd[-1] in active_b else (3, "inactive\n", "")
        if cmd[:4] == ["systemctl", "--user", "disable", "--now"]:
            active_b.discard(cmd[-1])
            return 0, "", ""
        if cmd[:3] == ["systemctl", "--user", "start"] and cmd[-1] == "awnix-shell-ui.service":
            active_b.add("awnix-shell-ui.service")
            return 0, "", ""
        return 0, "", ""

    rt_ok = dict(rt_fail)
    res_ok = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_ok,
        env={},
        run_cmd=_run_ok,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert res_ok["shell_ui_switched"] is True
    assert res_ok["shell_ui_rolled_back"] is False
    assert "awnix-shell-ui.service" in active_b
    assert (u_dir / "awnix-window-fx.service").is_symlink()
    assert os.readlink(u_dir / "awnix-window-fx.service") == "/dev/null"


def test_shell_ui_stub_is_masked_and_real_window_fx_restored(tmp_path: Path) -> None:
    fc = _load_script(LINUX_DIR / "awnix-fleet-checkin", "awnix_fleet_checkin_shellui_parity_test")

    # 1) Parity gate rejects the unstyled Phase-2 stub (opaque full-screen gray window + 2px rect)
    stub_bin = tmp_path / "awnix-shell-ui-stub"
    stub_bin.write_text(
        "#!/usr/bin/env python3\n"
        "class WindowFxOverlayController:\n"
        "    def attach_gtk(self, app, gtk, ls):\n"
        "        win = gtk.ApplicationWindow(application=app)\n"
        "        # cr.rectangle(...) only — no CssProvider, no transparent, no GLArea/particles\n",
        encoding="utf-8",
    )
    stub_bin.chmod(0o755)
    assert fc._shell_ui_has_visual_parity(stub_bin) is False

    css_only_bin = tmp_path / "awnix-shell-ui-css-only"
    css_only_bin.write_text(
        "#!/usr/bin/env python3\n# CssProvider transparent but still no particle/GLSL FX\n",
        encoding="utf-8",
    )
    css_only_bin.chmod(0o755)
    assert fc._shell_ui_has_visual_parity(css_only_bin) is False

    parity_bin = tmp_path / "awnix-shell-ui-parity"
    parity_bin.write_text(
        "#!/usr/bin/env python3\n"
        "# Gtk.CssProvider background: transparent; Gtk.GLArea GLSL Nightcrawler shader\n",
        encoding="utf-8",
    )
    parity_bin.chmod(0o755)
    assert fc._shell_ui_has_visual_parity(parity_bin) is True

    marker_bin = tmp_path / "awnix-shell-ui-marker"
    marker_bin.write_text("#!/usr/bin/env python3\nSHELL_UI_VISUAL_PARITY = True\n", encoding="utf-8")
    marker_bin.chmod(0o755)
    assert fc._shell_ui_has_visual_parity(marker_bin) is True

    # 2) Runtime detection marks stub as unavailable + stub_present, and never skips native overlays
    global_dir = tmp_path / "usr_user"
    global_dir.mkdir(parents=True)
    (global_dir / "awnix-shell-ui.service").write_text("[Unit]\nDescription=stub\n", encoding="utf-8")
    etc_dir = tmp_path / "etc_user"
    (etc_dir / "graphical-session.target.wants").mkdir(parents=True)
    (etc_dir / "graphical-session.target.wants" / "awnix-shell-ui.service").symlink_to(
        global_dir / "awnix-shell-ui.service"
    )

    rt_stub = fc._detect_aitherd_user_runtime(
        runtime_dir=tmp_path / "rt",
        env={"WAYLAND_DISPLAY": "wayland-1"},
        run_cmd=lambda cmd, **_kw: (0, "active\n", "") if cmd[-1] == "awnix-shell-ui.service" else (3, "inactive\n", ""),
        shell_ui_bin=stub_bin,
        global_user_units_dir=global_dir,
    )
    assert rt_stub["shell_ui_active"] is True
    assert rt_stub["shell_ui_visual_parity"] is False
    assert rt_stub["shell_ui_available"] is False
    assert rt_stub["shell_ui_stub_present"] is True
    assert not (fc._superseded_systemd_unit_names(rt_stub) & fc.SHELL_UI_ABSORBED_UNITS)

    rt_parity = fc._detect_aitherd_user_runtime(
        runtime_dir=tmp_path / "rt",
        env={"WAYLAND_DISPLAY": "wayland-1"},
        run_cmd=lambda cmd, **_kw: (3, "inactive\n", ""),
        shell_ui_bin=parity_bin,
        global_user_units_dir=global_dir,
    )
    assert rt_parity["shell_ui_visual_parity"] is True
    assert rt_parity["shell_ui_available"] is True
    assert rt_parity["shell_ui_stub_present"] is False

    # 3) Reconciliation stops & masks the stub awnix-shell-ui.service, unmasks native overlays,
    #    and re-enables awnix-window-fx + awnix-radial under Wayland
    home = tmp_path / "home"
    u_dir = home / ".config" / "systemd" / "user"
    u_dir.mkdir(parents=True)
    (home / ".config" / "awnix").mkdir(parents=True)
    # Simulate prior #112 retirement state: window-fx & radial units restored on disk, right-handle still masked
    (u_dir / "awnix-window-fx.service").write_text("[Unit]\nDescription=GPU FX\n", encoding="utf-8")
    (u_dir / "awnix-radial.service").write_text("[Unit]\nDescription=Radial\n", encoding="utf-8")
    os.symlink("/dev/null", u_dir / "awnix-right-handle.service")
    (home / ".config" / "awnix" / "aitherd-retired-units.json").write_text(
        json.dumps(
            {
                "version": 1,
                "masked_by_boundary": {
                    "shell_ui": [
                        "awnix-radial.service",
                        "awnix-right-handle.service",
                        "awnix-window-fx.service",
                    ]
                },
            }
        ),
        encoding="utf-8",
    )

    active: set[str] = {"awnix-shell-ui.service"}

    def _run_stub(cmd: list[str], **_kw: Any) -> tuple[int, str, str]:
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return (0, "active\n", "") if cmd[-1] in active else (3, "inactive\n", "")
        if cmd[:4] == ["systemctl", "--user", "disable", "--now"]:
            active.discard(cmd[-1])
            return 0, "", ""
        if cmd[:4] == ["systemctl", "--user", "enable", "--now"]:
            active.add(cmd[-1])
            return 0, "", ""
        if cmd[:3] == ["systemctl", "--user", "start"]:
            active.add(cmd[-1])
            return 0, "", ""
        return 0, "", ""

    rt_stub_reconcile = {
        "aitherd_user_active": True,
        "user_sock_present": True,
        "user_sock_live": True,
        "aitherd_agent_active": False,
        "aitherd_host_active": False,
        "aitherd_fleet_endpoint_active": False,
        "shell_ui_active": True,
        "shell_ui_available": False,
        "shell_ui_visual_parity": False,
        "shell_ui_stub_present": True,
        "wayland_display": "wayland-1",
    }
    res = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_stub_reconcile,
        env={"WAYLAND_DISPLAY": "wayland-1"},
        run_cmd=_run_stub,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert res["shell_ui_stub_masked"] is True
    assert res["shell_ui_active"] is False
    assert rt_stub_reconcile["shell_ui_active"] is False
    assert "awnix-shell-ui.service" in res["retired"]
    assert "awnix-shell-ui.service" not in active
    assert (u_dir / "awnix-shell-ui.service").is_symlink()
    assert os.readlink(u_dir / "awnix-shell-ui.service") == "/dev/null"
    assert not (u_dir / "awnix-right-handle.service").exists()
    assert "awnix-right-handle.service" in res["unmasked"]
    assert set(res["restored_overlays"]) == {"awnix-window-fx.service", "awnix-radial.service"}
    assert {"awnix-window-fx.service", "awnix-radial.service"}.issubset(active)

    # 4) Second run with stub masked is 100% idempotent
    res2 = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_stub_reconcile,
        env={"WAYLAND_DISPLAY": "wayland-1"},
        run_cmd=_run_stub,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert res2["retired"] == []
    assert res2["unmasked"] == []
    assert res2["restored_overlays"] == []
    assert res2["shell_ui_stub_masked"] is False

    # 5) Future full-parity awnix-shell-ui automatically lifts the stub mask and switches over
    rt_future_parity = {
        "aitherd_user_active": True,
        "user_sock_present": True,
        "user_sock_live": True,
        "aitherd_agent_active": False,
        "aitherd_host_active": False,
        "aitherd_fleet_endpoint_active": False,
        "shell_ui_active": False,
        "shell_ui_available": True,
        "shell_ui_visual_parity": True,
        "shell_ui_stub_present": False,
        "wayland_display": "wayland-1",
    }
    res3 = fc._reconcile_superseded_aitherd_units(
        home,
        aitherd_rt=rt_future_parity,
        env={"WAYLAND_DISPLAY": "wayland-1"},
        run_cmd=_run_stub,
        global_user_units_dir=global_dir,
        etc_user_units_dir=etc_dir,
    )
    assert res3["shell_ui_switched"] is True
    assert "awnix-shell-ui.service" in res3["unmasked"]
    assert not (u_dir / "awnix-shell-ui.service").is_symlink()
    assert "awnix-shell-ui.service" in active
    assert (u_dir / "awnix-window-fx.service").is_symlink()
    assert os.readlink(u_dir / "awnix-window-fx.service") == "/dev/null"


def test_aither_desktop_does_not_respawn_port9001_or_overlays_when_aitherd_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ad = _load_script(LINUX_DIR / "aither-desktop", "aither_desktop_retire_guard_test")

    # 1) One-time desktop.json port9001 migration only fires when aitherd-agent is active
    cfg_p = tmp_path / "desktop.json"
    cfg_p.write_text(
        json.dumps({"schema": 2, "modules": {"port9001": True, "gestures": True}}),
        encoding="utf-8",
    )
    pre_cfg = ad.load_config(cfg_p, aitherd_agent_active=False)
    assert pre_cfg["modules"]["port9001"] is True
    assert not pre_cfg.get("aitherd_port9001_migrated")

    post_cfg = ad.load_config(cfg_p, aitherd_agent_active=True)
    assert post_cfg["modules"]["port9001"] is False
    assert post_cfg["aitherd_port9001_migrated"] is True

    # Explicit user opt-in after migration is respected by load_config
    opt_p = tmp_path / "desktop-optin.json"
    opt_p.write_text(
        json.dumps({"schema": 2, "port9001_user_enabled": True, "modules": {"port9001": True}}),
        encoding="utf-8",
    )
    opt_cfg = ad.load_config(opt_p, aitherd_agent_active=True)
    assert opt_cfg["modules"]["port9001"] is True
    assert opt_cfg["aitherd_port9001_migrated"] is True

    # 2) reconcile_modules never starts port9001 when aitherd-agent owns :9001, and never
    # starts awnix-right-handle when awnix-shell-ui.service is active!
    started: list[str] = []
    stopped: list[str] = []
    monkeypatch.setattr(
        ad,
        "_systemctl_batch",
        lambda action, units, **_kw: (started if action == "start" else stopped).extend(units),
    )
    monkeypatch.setattr(ad, "_ensure_spawn", lambda *_a, **_kw: None)
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda *_a, **_kw: None)
    monkeypatch.setattr(ad, "_proc_running", lambda *_a, **_kw: 0)
    monkeypatch.setattr(ad, "_enforce_fairy_pins", lambda *_a, **_kw: None)
    monkeypatch.setattr(ad, "_find_installed_user_units", lambda us: (list(us), []))

    st = ad.reconcile_modules(
        {
            "schema": 2,
            "ui_shell": "aitheros",
            "layout_mode": "command",
            "top_bar_mode": "single",
            "modules": {
                "canvas": False,
                "mmo_hotbar": False,
                "left_rail": False,
                "right_rail": True,
                "bottom_dock": False,
                "gestures": False,
                "port9001": True,
                "fairy_pin": False,
            },
        },
        cfg_dir=tmp_path,
        skip_waybar_sync=True,
        skip_monitor_reserved=True,
        unit_states={
            "awnix-agent-port9001.service": True,
            "awnix-shell-ui.service": True,
            "system:aitherd-agent.service": True,
        },
    )
    assert "awnix-agent-port9001.service" in stopped
    assert "awnix-agent-port9001.service" not in started
    assert "awnix-right-handle.service" not in started
    assert st["port9001"] is False
    assert st["port9001_owner"] == "aitherd-agent.service"
    assert st["shell_ui_consolidated"] is True
