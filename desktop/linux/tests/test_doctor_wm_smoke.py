"""Unit tests for awnix-doctor Check #10 (wm_extension_contract) and --wm-smoke gate."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent
DOCTOR_BIN = LINUX_DIR / "awnix-doctor"


def _load_doctor(name: str = "awnix_doctor_wm_smoke_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(DOCTOR_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _write_extension(home: Path, ext_id: str, manifest: Dict[str, Any]) -> Path:
    ext_dir = home / ".local" / "share" / "awnix" / "extensions" / ext_id
    ext_dir.mkdir(parents=True, exist_ok=True)
    mf = ext_dir / "extension.json"
    mf.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return mf


def _write_clean_gestures(home: Path) -> Path:
    lb = home / ".local" / "bin"
    lb.mkdir(parents=True, exist_ok=True)
    gest = lb / "awnix-gestures"
    gest.write_text(
        "class SwipeDownMinimizer:\n"
        "    def _animate_glide_minimize(self, addr):\n"
        "        # NEVER dispatch settiled while parked in special:hotbar\n"
        "        cmd = f'dispatch movetoworkspacesilent special:hotbar,address:{addr}'\n"
        "        return cmd\n",
        encoding="utf-8",
    )
    return gest


class _FakeProcess:
    def __init__(self, *, pid: int = 9001, exit_code: Optional[int] = None) -> None:
        self.pid = pid
        self._rc = exit_code
        self.terminated = False
        self.killed = False

    def poll(self) -> Optional[int]:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True
        self._rc = 0

    def kill(self) -> None:
        self.killed = True
        self._rc = -9

    def wait(self, timeout: Optional[float] = None) -> int:
        if self._rc is None:
            self._rc = 0
        return self._rc


def test_wm_extension_contract_valid_manifest_passes(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_contract_pass")
    gest = _write_clean_gestures(tmp_path)
    _write_extension(
        tmp_path,
        "capture-studio",
        {
            "schema": 1,
            "id": "capture-studio",
            "name": "Aither Capture Studio",
            "role": "app",
            "runtime": "web-host",
            "entry": "awnix-media-viewer",
            "app_id": "chrome-127.0.0.1__capture-studio-Default",
            "alt_classes": ["com.aitherium.AwnixMediaViewer"],
            "window": {"floating": True, "width": 1320, "height": 840, "min_width": 860, "min_height": 560},
            "requires": [{"cmd": "chromium-browser"}, {"cmd": "ffmpeg"}, {"python_module": "json"}],
            "smoke_cmd": ["awnix-media-viewer", "--check-runtime"],
        },
    )

    res = doc.check_wm_extension_contract(
        home=tmp_path,
        run_fn=lambda argv, timeout=1.5: (0, ""),
        which_fn=lambda name: f"/usr/bin/{name}" if name in ("hyprctl", "chromium-browser", "ffmpeg") else None,
        gestures_path=gest,
    )
    assert res["id"] == "wm_extension_contract"
    assert res["status"] == "pass", res
    assert res["extensions_checked"] == 1
    assert res["gestures_checked"] is True


def test_wm_extension_contract_rejects_bare_localhost_collision(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_contract_collide")
    gest = _write_clean_gestures(tmp_path)
    _write_extension(
        tmp_path,
        "bad-app",
        {
            "schema": 1,
            "id": "bad-app",
            "name": "Bad App",
            "role": "app",
            "runtime": "web-host",
            "entry": "bad-app-bin",
            "app_id": "chrome-127.0.0.1__-Default",
            "requires": [],
        },
    )
    res = doc.check_wm_extension_contract(
        home=tmp_path,
        run_fn=lambda argv, timeout=1.5: (0, ""),
        which_fn=lambda name: "/usr/bin/hyprctl" if name == "hyprctl" else None,
        gestures_path=gest,
    )
    assert res["status"] == "fail"
    assert "chrome-127.0.0.1__-Default" in res["detail"]

    # Also catches colliding alt_classes
    _write_extension(
        tmp_path,
        "bad-app",
        {
            "schema": 1,
            "id": "bad-app",
            "name": "Bad App",
            "role": "app",
            "runtime": "web-host",
            "entry": "bad-app-bin",
            "app_id": "chrome-127.0.0.1__ext_bad-app-Default",
            "alt_classes": ["chrome-127.0.0.1__-Default"],
            "requires": [],
        },
    )
    res_alt = doc.check_wm_extension_contract(
        home=tmp_path,
        run_fn=lambda argv, timeout=1.5: (0, ""),
        which_fn=lambda name: "/usr/bin/hyprctl" if name == "hyprctl" else None,
        gestures_path=gest,
    )
    assert res_alt["status"] == "fail"
    assert "alt_class" in res_alt["detail"]


def test_wm_extension_contract_fails_missing_requires_binary(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_contract_req")
    gest = _write_clean_gestures(tmp_path)
    _write_extension(
        tmp_path,
        "needs-bin",
        {
            "schema": 1,
            "id": "needs-bin",
            "name": "Needs Missing Bin",
            "role": "utility",
            "runtime": "binary",
            "entry": "needs-bin-cli",
            "app_id": "com.aitherium.needsbin",
            "requires": [{"cmd": "nonexistent-tool-999"}, {"python_module": "nonexistent_pymod_999"}],
        },
    )
    res = doc.check_wm_extension_contract(
        home=tmp_path,
        run_fn=lambda argv, timeout=1.5: (0, ""),
        which_fn=lambda name: "/usr/bin/hyprctl" if name == "hyprctl" else None,
        gestures_path=gest,
    )
    assert res["status"] == "fail"
    assert "nonexistent-tool-999" in res["detail"]
    assert "nonexistent_pymod_999" in res["detail"]


def test_wm_extension_contract_catches_hyprland_conf_errors_and_settiled_regression(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_contract_reg")
    bad_gest = tmp_path / "awnix-gestures"
    bad_gest.write_text(
        "class SwipeDownMinimizer:\n"
        "    def _animate_glide_minimize(self, addr):\n"
        "        cmds = [f'dispatch settiled address:{addr}']\n"
        "        return cmds\n",
        encoding="utf-8",
    )
    res = doc.check_wm_extension_contract(
        home=tmp_path,
        run_fn=lambda argv, timeout=1.5: (0, "Config error in file ~/.config/hypr/conf.d/95-awnix-extensions.conf at line 4: invalid rule"),
        which_fn=lambda name: "/usr/bin/hyprctl" if name == "hyprctl" else None,
        gestures_path=bad_gest,
    )
    assert res["status"] == "fail"
    assert "95-awnix-extensions.conf" in res["detail"]
    assert "dispatch settiled" in res["detail"]

    # Also catches 89-awnix-core-apps.conf errors even when gestures is clean
    clean_gest = _write_clean_gestures(tmp_path)
    res_core = doc.check_wm_extension_contract(
        home=tmp_path,
        run_fn=lambda argv, timeout=1.5: (0, "Config error in ~/.config/hypr/conf.d/89-awnix-core-apps.conf at line 12"),
        which_fn=lambda name: "/usr/bin/hyprctl" if name == "hyprctl" else None,
        gestures_path=clean_gest,
    )
    assert res_core["status"] == "fail"
    assert "89-awnix-core-apps.conf" in res_core["detail"]


def test_wm_smoke_gate_happy_path(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_smoke_happy")
    proc = _FakeProcess(pid=7771)
    dispatched: List[List[str]] = []
    state = {"clients_calls": 0, "phase": "baseline"}

    baseline = [{"address": "0x1111", "class": "kitty", "workspace": {"id": 3, "name": "3"}, "size": [1000, 700], "at": [10, 40]}]

    def _fake_hypr(argv: Sequence[str], timeout: float = 2.0) -> Tuple[int, str]:
        dispatched.append(list(argv))
        if argv[:2] == ["hyprctl", "activeworkspace"]:
            return 0, json.dumps({"id": 3, "name": "3"})
        if argv[:2] == ["hyprctl", "--batch"]:
            batch_s = argv[2]
            if "special:hotbar" in batch_s:
                assert "settiled" not in batch_s, f"settiled forbidden during minimize: {batch_s}"
                state["phase"] = "minimized"
            elif "movetoworkspacesilent 3" in batch_s:
                state["phase"] = "restored"
            return 0, "ok"
        if argv[:3] == ["hyprctl", "dispatch", "closewindow"]:
            state["phase"] = "closed"
            proc._rc = 0
            return 0, "ok"
        if argv[:2] == ["hyprctl", "clients"]:
            state["clients_calls"] += 1
            if state["phase"] == "baseline":
                if state["clients_calls"] >= 2:
                    state["phase"] = "mapped"
                    return 0, json.dumps(baseline + [{
                        "address": "0x2222",
                        "class": "chrome-127.0.0.1__ext_demo-Default",
                        "pid": 7771,
                        "workspace": {"id": 3, "name": "3"},
                        "size": [1180, 760],
                        "at": [120, 80],
                    }])
                return 0, json.dumps(baseline)
            if state["phase"] == "minimized":
                return 0, json.dumps(baseline + [{
                    "address": "0x2222",
                    "class": "chrome-127.0.0.1__ext_demo-Default",
                    "pid": 7771,
                    "workspace": {"id": -66, "name": "special:hotbar"},
                    "size": [1180, 760],
                    "at": [120, 80],
                }])
            if state["phase"] == "restored":
                return 0, json.dumps(baseline + [{
                    "address": "0x2222",
                    "class": "chrome-127.0.0.1__ext_demo-Default",
                    "pid": 7771,
                    "workspace": {"id": 3, "name": "3"},
                    "size": [1180, 760],
                    "at": [120, 80],
                }])
            return 0, json.dumps(baseline)
        return 0, ""

    res = doc.run_wm_smoke_gate(
        cmd="demo-app --flag",
        home=tmp_path,
        timeout_s=2.0,
        settle_s=0.0,
        restore_settle_s=0.0,
        teardown_timeout_s=0.5,
        poll_interval_s=0.01,
        run_fn=_fake_hypr,
        popen_fn=lambda *_a, **_kw: proc,
        sleep_fn=lambda _s: None,
        which_fn=lambda name: f"/usr/bin/{name}",
    )
    assert res["ok"] is True, res
    step_map = {s["name"]: s for s in res["steps"]}
    for required_step in (
        "resolve_target",
        "preflight",
        "snapshot_hyprland",
        "window_mapped",
        "valid_bounds",
        "minimize_stays_parked",
        "restore_returns_to_workspace",
        "teardown_clean",
    ):
        assert required_step in step_map and step_map[required_step]["ok"] is True, res
    assert res["address"] == "0x2222"
    assert isinstance(res["elapsed_s"], float)


def test_wm_smoke_gate_bounce_failure(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_smoke_bounce")
    proc = _FakeProcess(pid=7772)
    closed_addrs: List[str] = []
    state = {"phase": "baseline", "calls": 0}

    def _fake_hypr(argv: Sequence[str], timeout: float = 2.0) -> Tuple[int, str]:
        if argv[:2] == ["hyprctl", "activeworkspace"]:
            return 0, json.dumps({"id": 3, "name": "3"})
        if argv[:2] == ["hyprctl", "--batch"]:
            # Simulate Hyprland 0.45+ minimize bounce back to workspace 3!
            if "special:hotbar" in argv[2]:
                state["phase"] = "bounced"
            return 0, "ok"
        if argv[:3] == ["hyprctl", "dispatch", "closewindow"]:
            closed_addrs.append(argv[3])
            state["phase"] = "closed"
            proc._rc = 0
            return 0, "ok"
        if argv[:2] == ["hyprctl", "clients"]:
            state["calls"] += 1
            if state["phase"] == "baseline":
                if state["calls"] >= 2:
                    state["phase"] = "mapped"
                    return 0, json.dumps([{
                        "address": "0x3333",
                        "class": "bouncer-app",
                        "pid": 7772,
                        "workspace": {"id": 3, "name": "3"},
                        "size": [1024, 680],
                        "at": [60, 60],
                    }])
                return 0, json.dumps([])
            if state["phase"] == "bounced":
                return 0, json.dumps([{
                    "address": "0x3333",
                    "class": "bouncer-app",
                    "pid": 7772,
                    "workspace": {"id": 3, "name": "3"},
                    "size": [1024, 680],
                    "at": [60, 60],
                }])
            return 0, json.dumps([])
        return 0, ""

    res = doc.run_wm_smoke_gate(
        cmd="bouncer-app",
        home=tmp_path,
        timeout_s=1.0,
        settle_s=0.0,
        restore_settle_s=0.0,
        teardown_timeout_s=0.5,
        poll_interval_s=0.01,
        run_fn=_fake_hypr,
        popen_fn=lambda *_a, **_kw: proc,
        sleep_fn=lambda _s: None,
        which_fn=lambda name: f"/usr/bin/{name}",
    )
    assert res["ok"] is False
    step_map = {s["name"]: s for s in res["steps"]}
    assert step_map["valid_bounds"]["ok"] is True
    assert step_map["minimize_stays_parked"]["ok"] is False
    assert "bounce" in step_map["minimize_stays_parked"]["detail"].lower()
    # Teardown still cleans up the window so zero orphans remain
    assert "address:0x3333" in closed_addrs
    assert step_map["teardown_clean"]["ok"] is True


def test_wm_smoke_gate_postage_stamp_failure(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_smoke_postage")
    proc = _FakeProcess(pid=7773)
    closed_addrs: List[str] = []
    state = {"phase": "baseline", "calls": 0}

    def _fake_hypr(argv: Sequence[str], timeout: float = 2.0) -> Tuple[int, str]:
        if argv[:2] == ["hyprctl", "activeworkspace"]:
            return 0, json.dumps({"id": 2, "name": "2"})
        if argv[:3] == ["hyprctl", "dispatch", "closewindow"]:
            closed_addrs.append(argv[3])
            state["phase"] = "closed"
            proc._rc = 0
            return 0, "ok"
        if argv[:2] == ["hyprctl", "clients"]:
            state["calls"] += 1
            if state["phase"] == "baseline" and state["calls"] >= 2:
                state["phase"] = "mapped"
                return 0, json.dumps([{
                    "address": "0x4444",
                    "class": "tiny-app",
                    "pid": 7773,
                    "workspace": {"id": 2, "name": "2"},
                    "size": [220, 150],
                    "at": [10, 10],
                }])
            if state["phase"] == "closed":
                return 0, json.dumps([])
            return 0, json.dumps([])
        return 0, ""

    res = doc.run_wm_smoke_gate(
        cmd="tiny-app",
        home=tmp_path,
        timeout_s=1.0,
        settle_s=0.0,
        teardown_timeout_s=0.5,
        poll_interval_s=0.01,
        run_fn=_fake_hypr,
        popen_fn=lambda *_a, **_kw: proc,
        sleep_fn=lambda _s: None,
        which_fn=lambda name: f"/usr/bin/{name}",
    )
    assert res["ok"] is False
    step_map = {s["name"]: s for s in res["steps"]}
    assert step_map["window_mapped"]["ok"] is True
    assert step_map["valid_bounds"]["ok"] is False
    assert "220x150" in step_map["valid_bounds"]["detail"]
    assert "address:0x4444" in closed_addrs


def test_wm_smoke_gate_crash_on_launch_failure(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_smoke_crash")
    proc = _FakeProcess(pid=7774, exit_code=2)

    def _fake_hypr(argv: Sequence[str], timeout: float = 2.0) -> Tuple[int, str]:
        if argv[:2] == ["hyprctl", "activeworkspace"]:
            return 0, json.dumps({"id": 1, "name": "1"})
        if argv[:2] == ["hyprctl", "clients"]:
            return 0, json.dumps([])
        return 0, ""

    res = doc.run_wm_smoke_gate(
        cmd="crash-app",
        home=tmp_path,
        timeout_s=1.0,
        settle_s=0.0,
        poll_interval_s=0.01,
        run_fn=_fake_hypr,
        popen_fn=lambda *_a, **_kw: proc,
        sleep_fn=lambda _s: None,
        which_fn=lambda name: f"/usr/bin/{name}",
    )
    assert res["ok"] is False
    step_map = {s["name"]: s for s in res["steps"]}
    assert step_map["window_mapped"]["ok"] is False
    assert "2" in step_map["window_mapped"]["detail"]


def test_wm_smoke_gate_extension_preflight_and_wm_mod_delegation(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_smoke_ext")
    _write_extension(
        tmp_path,
        "my-studio",
        {
            "schema": 1,
            "id": "my-studio",
            "name": "My Studio",
            "role": "app",
            "runtime": "web-host",
            "entry": "my-studio-bin",
            "app_id": "chrome-127.0.0.1__ext_my-studio-Default",
            "requires": [{"cmd": "my-studio-bin"}],
            "smoke_cmd": ["my-studio-bin", "--check-runtime"],
        },
    )

    # 1. Fail-fast preflight when smoke_cmd exits non-zero (never spawns app)
    spawned = []
    res_pre = doc.run_wm_smoke_gate(
        ext_id="my-studio",
        home=tmp_path,
        run_fn=lambda argv, timeout=2.0: (1, "missing webview runtime") if "--check-runtime" in argv else (0, "[]"),
        popen_fn=lambda *a, **kw: spawned.append(a) or _FakeProcess(),
        sleep_fn=lambda _s: None,
        which_fn=lambda name: f"/usr/bin/{name}",
    )
    assert res_pre["ok"] is False
    assert not spawned
    assert res_pre["steps"][-1]["name"] == "preflight"
    assert res_pre["steps"][-1]["ok"] is False

    # 2. Delegates to awnix_wm.minimize_window / restore_window / close_window when wm_mod provided
    proc = _FakeProcess(pid=8881)
    wm_calls: List[Tuple[str, Any]] = []
    state = {"phase": "baseline", "calls": 0}

    class _MockWm:
        def minimize_window(self, addr: str, *, orig_rect=None, home=None):
            wm_calls.append(("minimize", addr, orig_rect, home))
            state["phase"] = "minimized"
            return {"ok": True}

        def restore_window(self, addr: str, *, target_ws=None, home=None):
            wm_calls.append(("restore", addr, target_ws, home))
            state["phase"] = "restored"
            return {"ok": True}

        def close_window(self, addr: str, *, home=None):
            wm_calls.append(("close", addr, home))
            state["phase"] = "closed"
            proc._rc = 0
            return {"ok": True}

    def _fake_hypr(argv: Sequence[str], timeout: float = 2.0) -> Tuple[int, str]:
        if "--check-runtime" in argv:
            return 0, "runtime OK"
        if argv[:2] == ["hyprctl", "activeworkspace"]:
            return 0, json.dumps({"id": 4, "name": "4"})
        if argv[:2] == ["hyprctl", "clients"]:
            state["calls"] += 1
            if state["phase"] == "baseline":
                if state["calls"] >= 2:
                    state["phase"] = "mapped"
                    return 0, json.dumps([{
                        "address": "0x5555",
                        "class": "chrome-127.0.0.1__ext_my-studio-Default",
                        "pid": 8881,
                        "workspace": {"id": 4, "name": "4"},
                        "size": [1280, 800],
                        "at": [50, 60],
                    }])
                return 0, json.dumps([])
            if state["phase"] == "minimized":
                return 0, json.dumps([{
                    "address": "0x5555",
                    "class": "chrome-127.0.0.1__ext_my-studio-Default",
                    "pid": 8881,
                    "workspace": {"id": -66, "name": "special:hotbar"},
                    "size": [1280, 800],
                    "at": [50, 60],
                }])
            if state["phase"] == "restored":
                return 0, json.dumps([{
                    "address": "0x5555",
                    "class": "chrome-127.0.0.1__ext_my-studio-Default",
                    "pid": 8881,
                    "workspace": {"id": 4, "name": "4"},
                    "size": [1280, 800],
                    "at": [50, 60],
                }])
            return 0, json.dumps([])
        return 0, ""

    res_wm = doc.run_wm_smoke_gate(
        ext_id="my-studio",
        home=tmp_path,
        timeout_s=2.0,
        settle_s=0.0,
        restore_settle_s=0.0,
        teardown_timeout_s=0.5,
        poll_interval_s=0.01,
        run_fn=_fake_hypr,
        popen_fn=lambda *_a, **_kw: proc,
        sleep_fn=lambda _s: None,
        which_fn=lambda name: f"/usr/bin/{name}",
        wm_mod=_MockWm(),
    )
    assert res_wm["ok"] is True, res_wm
    assert wm_calls == [
        ("minimize", "0x5555", (50, 60, 1280, 800), tmp_path),
        ("restore", "0x5555", 4, tmp_path),
        ("close", "0x5555", tmp_path),
    ]


def test_cli_wm_smoke_flags_and_hygiene(capsys):
    doc = _load_doctor("awnix_doctor_smoke_cli")

    fake_pass = {
        "ok": True,
        "target": "cmd:demo",
        "ext_id": None,
        "address": "0x9999",
        "steps": [{"name": "window_mapped", "ok": True, "detail": "ok"}],
        "elapsed_s": 0.42,
    }
    with mock.patch.object(doc, "run_wm_smoke_gate", return_value=fake_pass) as m_gate:
        rc = doc.main(["--wm-smoke", "--cmd", "demo", "--timeout", "4.5", "--json"])
    assert rc == 0
    m_gate.assert_called_once_with(ext_id="", cmd="demo", timeout_s=4.5)
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["ok"] is True and parsed["target"] == "cmd:demo"

    fake_fail = dict(fake_pass, ok=False)
    with mock.patch.object(doc, "run_wm_smoke_gate", return_value=fake_fail):
        rc_fail = doc.main(["--wm-smoke", "--ext", "capture-studio", "--json"])
    assert rc_fail == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    # Hygiene invariants on both owned files
    legacy_home = "/" + "home/" + "wzns"
    legacy_rt = "/" + "run/user/" + "1000"
    forbidden_brand = "Ae" + "ther"
    for p in (DOCTOR_BIN, Path(__file__)):
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {p.name}"
        txt = raw.decode("utf-8")
        assert legacy_home not in txt, f"legacy home found in {p.name}"
        assert legacy_rt not in txt, f"hardcoded runtime dir found in {p.name}"
        assert forbidden_brand not in txt, f"forbidden spelling found in {p.name}"


def test_web_host_dir_resolution_builtin_probe_and_check10_wired(tmp_path: Path):
    doc = _load_doctor("awnix_doctor_smoke_extra")

    # 1. web-host extension with relative UI dir resolves to awnix-host --id <id> --dir <dir>
    ui_dir = tmp_path / ".local" / "share" / "awnix" / "extensions" / "notes-ui" / "ui"
    ui_dir.mkdir(parents=True)
    (ui_dir / "index.html").write_text("<h1>Notes</h1>\n", encoding="utf-8")
    _write_extension(
        tmp_path,
        "notes-ui",
        {
            "schema": 1,
            "id": "notes-ui",
            "name": "Notes UI",
            "role": "app",
            "runtime": "web-host",
            "entry": "ui",
            "app_id": "chrome-127.0.0.1__ext_notes-ui-Default",
            "requires": [],
        },
    )
    ok_res, info, _ = doc._resolve_wm_smoke_target(
        ext_id="notes-ui",
        home=tmp_path,
        which_fn=lambda n: f"/usr/bin/{n}" if n == "awnix-host" else None,
    )
    assert ok_res is True
    assert info["argv"] == ["/usr/bin/awnix-host", "--id", "notes-ui", "--dir", str(ui_dir)]

    # 2. Neither --ext nor --cmd resolves to built-in GTK4 probe
    ok_bi, info_bi, _ = doc._resolve_wm_smoke_target(home=tmp_path)
    assert ok_bi is True
    assert info_bi["target"] == "builtin:gtk4-smoke-probe"
    assert info_bi["argv"][0] == sys.executable

    # 3. Check #10 is wired into run_all_checks
    src = DOCTOR_BIN.read_text(encoding="utf-8")
    all_checks_block = doc._extract_method_body(src, "run_all_checks")
    assert all_checks_block is not None and "check_wm_extension_contract(home=home)" in all_checks_block

