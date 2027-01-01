"""Automated tests for awnix XREAL AR glasses stack (input, gestures, runes, stratagems, IMU, daemon)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import struct
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_xr_gestures as xrg
import awnix_xr_input as xri


def _load_awnix_xr():
    loader = importlib.machinery.SourceFileLoader("awnix_xr_under_test", str(LINUX_DIR / "awnix-xr"))
    spec = importlib.util.spec_from_loader("awnix_xr_under_test", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_wayland_wire_helpers_packing():
    assert xri.wl_fixed(1.0) == 256
    assert xri.wl_fixed(-2.5) == -640
    packed = xri.wl_pack_string("abc")
    # 4 bytes len (=4 including NUL) + b"abc\x00" = 8 bytes (already 4-byte aligned)
    assert len(packed) == 8
    assert struct.unpack("<I", packed[:4])[0] == 4
    assert packed[4:] == b"abc\x00"

    msg = xri.wl_pack_msg(1, 0, struct.pack("<I", 3))
    oid, sz_op, arg = struct.unpack("<III", msg)
    assert oid == 1
    assert (sz_op >> 16) == 12
    assert (sz_op & 0xFFFF) == 0
    assert arg == 3


def test_xreal_usb_and_edid_detection(tmp_path):
    xr = _load_awnix_xr()
    # Fake sysfs USB tree with XREAL Air (3318:0424) and XREAL Aura Compute Puck (3318:0501)
    d1 = tmp_path / "1-1"
    d1.mkdir()
    (d1 / "idVendor").write_text("3318\n")
    (d1 / "idProduct").write_text("0424\n")
    (d1 / "manufacturer").write_text("Nreal\n")
    (d1 / "product").write_text("Air\n")

    d2 = tmp_path / "1-2"
    d2.mkdir()
    (d2 / "idVendor").write_text("3318\n")
    (d2 / "idProduct").write_text("0501\n")
    (d2 / "manufacturer").write_text("XREAL\n")
    (d2 / "product").write_text("XREAL Aura Compute Puck\n")

    d_other = tmp_path / "1-3"
    d_other.mkdir()
    (d_other / "idVendor").write_text("046d\n")
    (d_other / "idProduct").write_text("c52b\n")

    found = xr.detect_xreal_usb(tmp_path)
    assert len(found) == 2
    assert found[0]["model"] == "XREAL Air"
    assert found[0]["is_aura_puck"] is False
    assert found[1]["is_aura_puck"] is True

    mons = xr.detect_xreal_monitors([
        {"name": "eDP-1", "make": "BOE", "model": "NE160", "description": "Laptop"},
        {"name": "DP-2", "make": "XREAL", "model": "Aura DP-in", "description": "XREAL Aura", "width": 1920, "height": 1200, "refreshRate": 120.0, "availableModes": ["1920x1200@120.00Hz"]},
        {"name": "XREAL-V1", "make": "", "model": "", "description": "Headless", "width": 1920, "height": 1200, "refreshRate": 60.0},
    ])
    assert [m["name"] for m in mons] == ["DP-2", "XREAL-V1"]
    assert mons[0]["virtual"] is False
    assert mons[1]["virtual"] is True


def test_air_rune_recognize_and_teach(tmp_path):
    runes_file = tmp_path / "glyph-runes.json"
    eng = xrg.AirRuneEngine(runes_file=runes_file)
    starters = eng.load_runes()
    assert len(starters) >= 8

    # Scaled + shifted circle must match starter circle
    c_pts = [(p[0] * 2.2 + 120.0, p[1] * 2.2 + 80.0) for p in starters[0]["templates"][0]]
    res = eng.recognize(c_pts)
    assert res["matched"] is True
    assert res["id"] == "circle"
    assert res["score"] >= 0.90

    # Teach a custom lightning-hook rune and verify persistence + recognition
    custom_pts = [[20, 20], [20, 180], [180, 180], [180, 90], [90, 90]]
    t_res = eng.teach("xr-code", "Code Space", "⌘", "awnix-open-app https://app.aitherium.com", custom_pts)
    assert t_res["ok"] is True
    assert runes_file.is_file()

    rec = eng.recognize([[p[0] * 1.5 + 10, p[1] * 1.5 + 10] for p in custom_pts])
    assert rec["matched"] is True
    assert rec["id"] == "xr-code"


def test_air_stratagem_progression_and_banks():
    strat = xrg.AirStratagemEngine()
    items = strat.manifest.get("stratagems") or []
    assert len(items) >= 2
    first = [s for s in items if s.get("bank") == "command"][0]
    seq = [str(x).upper() for x in first["seq"]]
    for d in seq[:-1]:
        r = strat.push(d, now=10.0)
        assert r["status"] == "progress"
    fin = strat.push(seq[-1], now=10.2)
    assert fin["status"] == "deploy"
    assert fin["deployed"]["id"] == first["id"]

    # Bank cycle
    st = strat.set_bank("spirits")
    assert st["bank"] == "spirits"
    st2 = strat.set_bank("next")
    assert st2["bank"] == "tactical"


def test_imu_tracker_gates_nod_shake_and_pan():
    tracker = xrg.ImuGestureTracker()
    # Disabled by default -> zero events emitted
    out_off = tracker.feed(yaw_deg=45.0, pitch_deg=30.0, roll_deg=0.0, now=1.0)
    assert out_off["events"] == []

    # Opt-in nod-to-approve
    cfg_nod = dict(xrg.DEFAULT_XR_CONFIG["imu"], enabled=True, nod_approve_enabled=True)
    tracker.recenter()
    events = []
    for idx, pitch in enumerate((0.0, 4.0, 12.0, 14.0, 7.0, 1.0)):
        res = tracker.feed(yaw_deg=0.0, pitch_deg=pitch, roll_deg=0.0, imu_cfg=cfg_nod, now=10.0 + idx * 0.08)
        events.extend(res["events"])
    assert any(e["kind"] == "decision.approve" for e in events)

    # Opt-in shake-to-dismiss
    cfg_shake = dict(xrg.DEFAULT_XR_CONFIG["imu"], enabled=True, shake_dismiss_enabled=True)
    tracker.recenter()
    s_events = []
    for idx, yaw in enumerate((0.0, -14.0, 14.0, -10.0, 1.0)):
        res = tracker.feed(yaw_deg=yaw, pitch_deg=0.0, roll_deg=0.0, imu_cfg=cfg_shake, now=20.0 + idx * 0.08)
        s_events.extend(res["events"])
    assert any(e["kind"] == "decision.dismiss" for e in s_events)

    # Opt-in workspace head-pan with hysteresis
    cfg_pan = dict(xrg.DEFAULT_XR_CONFIG["imu"], enabled=True, head_pan_workspace=True, head_pan_yaw_deg=25.0)
    tracker.recenter()
    p1 = tracker.feed(yaw_deg=30.0, pitch_deg=0.0, roll_deg=0.0, imu_cfg=cfg_pan, now=30.0)
    assert any(e["kind"] == "workspace.next" for e in p1["events"])
    # Staying turned right must NOT spam workspace switches
    p2 = tracker.feed(yaw_deg=31.0, pitch_deg=0.0, roll_deg=0.0, imu_cfg=cfg_pan, now=32.0)
    assert p2["events"] == []


def test_xr_http_server_auth_and_api(tmp_path):
    xr = _load_awnix_xr()
    cfg_file = tmp_path / "xr-glasses.json"
    snap_file = tmp_path / "snap.json"
    bus = xrg.SpatialGestureBus(config_path=cfg_file, dry_run=True)
    dm = xr.XrDisplayManager(bus.hypr, snapshot_file=snap_file, config_path=cfg_file)
    token = "test-xr-token-1234567890abcdef"
    handler = xr.create_xr_handler(bus, dm, token, 0)
    srv = xr.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        # Health
        with urllib.request.urlopen(f"{base}/health", timeout=2.0) as r:
            h = json.loads(r.read().decode())
            assert h["ok"] is True and h["service"] == "awnix-xr"

        # HUD HTML returns OLED-black true-transparent styling
        with urllib.request.urlopen(f"{base}/", timeout=2.0) as r:
            html = r.read().decode()
            assert "--bg:#000000" in html
            assert "AITHER XR" in html

        # Gesture dispatch
        req = urllib.request.Request(
            f"{base}/api/xr/gesture",
            data=json.dumps({"action": "workspace.next"}).encode(),
            headers={"Content-Type": "application/json", "X-Aither-XR-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as r:
            res = json.loads(r.read().decode())
            assert res["ok"] is True

        # Macro dispatch
        req_m = urllib.request.Request(
            f"{base}/api/xr/macro",
            data=json.dumps({"id": "glasses-focus-code"}).encode(),
            headers={"Content-Type": "application/json", "X-Aither-XR-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req_m, timeout=2.0) as r:
            mres = json.loads(r.read().decode())
            assert mres["ok"] is True and len(mres["steps"]) == 2

        # Display mode apply & restore
        req_d = urllib.request.Request(
            f"{base}/api/xr/display",
            data=json.dumps({"mode": "apply"}).encode(),
            headers={"Content-Type": "application/json", "X-Aither-XR-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req_d, timeout=2.0) as r:
            dres = json.loads(r.read().decode())
            assert dres["glasses_mode"] is True and dres["oled_transparent_black"] is True

        req_r = urllib.request.Request(
            f"{base}/api/xr/display",
            data=json.dumps({"mode": "restore"}).encode(),
            headers={"Content-Type": "application/json", "X-Aither-XR-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req_r, timeout=2.0) as r:
            rres = json.loads(r.read().decode())
            assert rres["glasses_mode"] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_udev_rules_and_hypr_conf_invariants():
    udev = (LINUX_DIR / "99-awnix-xreal-glasses.rules").read_text(encoding="utf-8")
    assert 'ATTR{idVendor}=="3318"' in udev
    assert 'KERNEL=="hidraw*"' in udev
    assert 'TAG+="uaccess"' in udev

    hypr = (LINUX_DIR / "hypr-conf.d" / "78-awnix-xr-glasses.conf").read_text(encoding="utf-8")
    assert "SUPER ALT, X" in hypr
    assert "SUPER SHIFT, X" in hypr
    assert "127.0.0.1:9455" in hypr


def test_awnix_xr_self_test_cli():
    proc = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix-xr"), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["self_test"] == "PASS"
    assert data["runes_loaded"] >= 8


def test_awxr_studio_native_app_launcher_and_rolodex():
    desktop_path = LINUX_DIR / "awxr-studio.desktop"
    raw = desktop_path.read_bytes()
    assert b"\r\n" not in raw
    txt = raw.decode("utf-8")
    assert "Name=AWXR 360° Studio" in txt
    assert "Exec=awnix-open-app awxr-studio" in txt
    assert "StartupWMClass=awnix-app-awxr-studio" in txt

    open_app = (LINUX_DIR / "awnix-open-app").read_text(encoding="utf-8")
    assert "awxr-studio|awxr|awxr-studio://*" in open_app

    pal = (LINUX_DIR / "awnix-palette").read_text(encoding="utf-8")
    assert "ctrl-awxr-studio" in pal
    assert '"id": "awxr-studio"' in pal

    shell_mode = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "AWXR 360° Studio" in shell_mode

    repo_root = LINUX_DIR.parent.parent
    for rel in (
        "apps/desk/electron/encasing-shell-launcher.html",
        "apps/desk/vendor/awkit-shell/surfaces/encasing-shell-launcher.html",
        "desktop/windows/encasing-shell-launcher.html",
        "packages/awkit-shell/surfaces/encasing-shell-launcher.html",
    ):
        assert 'cmd: "app.awxr-studio"' in (repo_root / rel).read_text(encoding="utf-8"), rel


def test_xr_gesture_guide_and_feedback_overlay_wiring(monkeypatch):
    open_app = (LINUX_DIR / "awnix-open-app").read_text(encoding="utf-8")
    assert "awxr-studio://guide)" in open_app
    assert "/?tab=guide" in open_app

    user_conf_raw = (LINUX_DIR / "awnix-user.conf").read_bytes()
    assert b"\r\n" not in user_conf_raw
    user_conf = user_conf_raw.decode("utf-8")
    assert "layerrule = ignorealpha 0.99, awnix-gesture-overlay" in user_conf
    assert "layerrule = noanim, awnix-gesture-overlay" in user_conf

    shell_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "Gesture Guide" in shell_src
    assert "awxr-studio://guide" in shell_src
    assert "Feedback Overlay" in shell_src
    assert "/api/xr/overlay/toggle" in shell_src
    assert "2-Hand Resize" in shell_src

    loader = importlib.machinery.SourceFileLoader(
        "awnix_shell_mode_xr_overlay_test", str(LINUX_DIR / "awnix-shell-mode")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    sm = importlib.util.module_from_spec(spec)
    loader.exec_module(sm)

    # 1. Live awxr daemon -> single call to /api/xr/overlay/toggle
    calls = []

    def _fake_hub_live(path, body=None, timeout=1.5):
        calls.append((path, body))
        return {"ok": True, "running": True}

    monkeypatch.setattr(sm, "_xr_hub_request", _fake_hub_live)
    res_live = sm._xr_overlay_toggle()
    assert res_live == {"ok": True, "running": True}
    assert calls == [("/api/xr/overlay/toggle", {})]

    # 2. Offline awxr daemon -> starts awnix-xr.service on demand and retries once healthy
    calls.clear()
    starts = []
    state = {"started": False}

    def _fake_run(argv, **kwargs):
        starts.append(list(argv))
        state["started"] = True
        return subprocess.CompletedProcess(argv, 0)

    def _fake_hub_retry(path, body=None, timeout=1.5):
        calls.append(path)
        if not state["started"]:
            return None
        if path == "/health":
            return {"ok": True}
        return {"ok": True, "running": False}

    monkeypatch.setattr(sm, "_xr_hub_request", _fake_hub_retry)
    monkeypatch.setattr(sm.subprocess, "run", _fake_run)
    monkeypatch.setattr(sm.time, "sleep", lambda _s: None)
    res_retry = sm._xr_overlay_toggle()
    assert res_retry == {"ok": True, "running": False}
    assert starts == [["systemctl", "--user", "start", "awnix-xr.service"]]
    assert calls == ["/api/xr/overlay/toggle", "/health", "/api/xr/overlay/toggle"]


