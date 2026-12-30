"""Unit tests for awnix-control-center pre-warmed socket IPC, TelemetryCache, parsers, and portability."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
CC_BIN = LINUX_DIR / "awnix-control-center"
CC_SERVICE = LINUX_DIR / "awnix-control-center.service"


def _load_cc():
    loader = importlib.machinery.SourceFileLoader("awnix_control_center_mod", str(CC_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_socket_ipc_dispatch_permissions_and_latency():
    mod = _load_cc()
    events = []

    def on_cmd(action: str, tab: str, ack):
        events.append((action, tab))
        if ack is not None:
            ack.set()

    with tempfile.TemporaryDirectory(prefix="awnix-cc-") as td:
        sock_path = Path(td) / "awnix-control-center.sock"
        srv = mod.ControlCenterSocketServer(on_cmd, sock_path=sock_path)
        srv.start()
        try:
            mode = stat.S_IMODE(sock_path.stat().st_mode)
            assert mode == 0o600

            ok_ping, _ = mod.send_daemon_command("ping", sock_path=sock_path)
            assert ok_ping is True

            t0 = time.perf_counter()
            for cmd in ("toggle wifi", "show audio", "bench display", "hide"):
                ok, rtt = mod.send_daemon_command(cmd, sock_path=sock_path)
                assert ok is True
                assert rtt < 20.0
            total_ms = (time.perf_counter() - t0) * 1000.0
            assert total_ms < 100.0
            assert events == [
                ("toggle", "wifi"),
                ("show", "audio"),
                ("bench", "display"),
                ("hide", "wifi"),
            ]
        finally:
            srv.stop()

        assert not sock_path.exists()
        ok_after, _ = mod.send_daemon_command("toggle wifi", sock_path=sock_path)
        assert ok_after is False


def test_main_routes_to_socket_without_cold_starting_gtk(monkeypatch):
    mod = _load_cc()
    received = []

    with tempfile.TemporaryDirectory(prefix="awnix-cc-cli-") as td:
        monkeypatch.setenv("XDG_RUNTIME_DIR", td)
        sock_path = Path(td) / "awnix-control-center.sock"
        srv = mod.ControlCenterSocketServer(
            lambda a, t, ack: (received.append((a, t)), ack.set() if ack else None),
            sock_path=sock_path,
        )
        srv.start()
        try:
            with mock.patch.object(mod, "run_control_center", side_effect=AssertionError("must not cold-start GTK")):
                assert mod.main(["--tab", "audio"]) == 0
                assert mod.main(["--show", "--tab", "bluetooth"]) == 0
                assert mod.main(["--hide"]) == 0
            assert received == [
                ("toggle", "audio"),
                ("show", "bluetooth"),
                ("hide", "wifi"),
            ]
        finally:
            srv.stop()


def test_telemetry_cache_is_non_blocking():
    mod = _load_cc()
    started = threading.Event()
    release = threading.Event()

    def slow_probe():
        started.set()
        release.wait(timeout=1.5)
        snap = mod._default_telemetry()
        snap["display"]["brightness"] = 67
        return snap

    cache = mod.TelemetryCache(interval_s=5.0, probe=slow_probe)
    cache.start()
    try:
        assert started.wait(timeout=1.0)
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("sync subprocess forbidden on get()")):
            t0 = time.perf_counter()
            snap = cache.get()
            dt_ms = (time.perf_counter() - t0) * 1000.0
        assert dt_ms < 20.0
        assert "wifi" in snap and "audio" in snap and "display" in snap

        release.set()
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and cache.get()["display"]["brightness"] != 67:
            time.sleep(0.01)
        assert cache.get()["display"]["brightness"] == 67
    finally:
        release.set()
        cache.stop()


def test_wifi_tailscale_and_bluetooth_parsers():
    mod = _load_cc()
    nets = mod.parse_nmcli_wifi_list(
        " :Cafe:45:--\n"
        "*:AitherNet:88:WPA2\n"
        " :Lab\\:5G:74:WPA3\n"
        " :Cafe:60:--\n"
    )
    assert [n["ssid"] for n in nets] == ["AitherNet", "Lab:5G", "Cafe"]
    assert nets[0]["in_use"] is True
    assert nets[0]["secured"] is True
    assert nets[2]["signal"] == 60
    assert nets[2]["secured"] is False

    ts = mod.parse_tailscale_status(json.dumps({
        "BackendState": "Running",
        "Self": {"TailscaleIPs": ["100.64.0.3", "fd7a::3"]},
        "Peer": {"k1": {}, "k2": {}},
    }))
    assert ts["running"] is True
    assert ts["self_ip"] == "100.64.0.3"
    assert ts["peers"] == 2

    devs = mod.parse_bluetooth_devices(
        "Device AA:BB:CC:00:11:22 WH-1000XM5\n",
        "Device AA:BB:CC:00:11:22 WH-1000XM5\nDevice 11:22:33:44:55:66 MX Master 3S\n",
        "Device AA:BB:CC:00:11:22 WH-1000XM5\n",
        {"AA:BB:CC:00:11:22": "Name: WH-1000XM5\nBattery Percentage: 0x4b (75)\n"},
    )
    assert len(devs) == 2
    assert devs[0]["connected"] is True
    assert devs[0]["battery"] == 75
    assert devs[1]["paired"] is False


def test_pipewire_pw_dump_and_display_hardware_parsers():
    mod = _load_cc()
    dump = json.dumps([
        {
            "id": 44,
            "type": "PipeWire:Interface:Node",
            "info": {
                "props": {"media.class": "Audio/Sink", "node.name": "alsa_out", "node.description": "Laptop Speakers"},
                "params": {"Props": [{"channelVolumes": [0.343, 0.343], "mute": False}]},
            },
        },
        {
            "id": 45,
            "type": "PipeWire:Interface:Node",
            "info": {
                "props": {"media.class": "Audio/Source", "node.name": "alsa_in", "node.description": "Internal Mic"},
                "params": {"Props": [{"channelVolumes": [1.0], "mute": True}]},
            },
        },
        {
            "id": 88,
            "type": "PipeWire:Interface:Node",
            "info": {
                "props": {"media.class": "Stream/Output/Audio", "application.name": "Firefox", "media.name": "Playback"},
                "params": {"Props": [{"channelVolumes": [0.512, 0.512], "mute": False}]},
            },
        },
    ])
    parsed = mod.parse_pw_dump(dump, default_sink_name="alsa_out", default_source_name="alsa_in")
    assert len(parsed["sinks"]) == 1
    assert parsed["sinks"][0]["is_default"] is True
    assert parsed["sinks"][0]["volume"] == 70
    assert parsed["sources"][0]["muted"] is True
    assert parsed["streams"][0]["app"] == "Firefox"
    assert parsed["streams"][0]["volume"] == 80

    assert mod.parse_wpctl_volume("Volume: 0.65 [MUTED]") == (65, True)
    assert mod.parse_brightness("amdgpu_bl1,backlight,180,71%,255\n") == 71
    mons = mod.parse_hypr_monitors(json.dumps([
        {"name": "eDP-1", "width": 2560, "height": 1600, "refreshRate": 165.0, "scale": 1.33, "focused": True, "availableModes": ["2560x1600@165.00Hz"]}
    ]))
    assert mons[0]["name"] == "eDP-1"
    assert mons[0]["scale"] == 1.33
    assert "gl_FragColor" in mod.render_nightlight_shader()

    auth = mod.parse_fprintd_and_fido2(
        "Fingerprints for user:\n - right-index-finger\n",
        ["hidraw0", "hidraw1"],
        "Bus 001 Device 003: ID 1050:0407 Yubico.com Yubikey 4/5 OTP+U2F+CCID\n",
    )
    assert auth["fingerprint_available"] is True
    assert auth["enrolled_fingers"] == ["right-index-finger"]
    assert len(auth["fido2_tokens"]) == 1


def test_control_center_service_and_hygiene():
    svc = CC_SERVICE.read_text(encoding="utf-8")
    src = CC_BIN.read_text(encoding="utf-8")
    assert "%h/.local/bin/awnix-control-center --daemon" in svc
    assert "WantedBy=default.target" in svc
    for text in (svc, src):
        assert "/home/wzns" not in text
        assert "/run/user/1000" not in text
        assert "Aether" not in text
    assert mod_self_test_passes(CC_BIN)


def mod_self_test_passes(path: Path) -> bool:
    r = subprocess.run([sys.executable, str(path), "--self-test"], capture_output=True, text=True, check=False)
    return r.returncode == 0


def test_pw_dump_extracts_metadata_defaults_without_pactl():
    mod = _load_cc()
    dump = json.dumps([
        {
            "id": 0,
            "type": "PipeWire:Interface:Metadata",
            "props": {"metadata.name": "default"},
            "metadata": [
                {"subject": 0, "key": "default.audio.sink", "type": "Spa:String:JSON", "value": {"name": "alsa_out_2"}},
                {"subject": 0, "key": "default.audio.source", "type": "Spa:String:JSON", "value": "{\"name\": \"alsa_in_2\"}"},
            ],
        },
        {
            "id": 10,
            "type": "PipeWire:Interface:Node",
            "info": {"props": {"media.class": "Audio/Sink", "node.name": "alsa_out_1", "node.description": "HDMI"}, "params": {}},
        },
        {
            "id": 11,
            "type": "PipeWire:Interface:Node",
            "info": {"props": {"media.class": "Audio/Sink", "node.name": "alsa_out_2", "node.description": "Speakers"}, "params": {}},
        },
        {
            "id": 20,
            "type": "PipeWire:Interface:Node",
            "info": {"props": {"media.class": "Audio/Source", "node.name": "alsa_in_2", "node.description": "Mic"}, "params": {}},
        },
    ])
    parsed = mod.parse_pw_dump(dump, default_sink_name="", default_source_name="")
    assert [s["is_default"] for s in parsed["sinks"]] == [False, True]
    assert parsed["sources"][0]["is_default"] is True


def test_collect_live_telemetry_populates_hypr_env_before_hyprctl(monkeypatch):
    mod = _load_cc()
    with tempfile.TemporaryDirectory(prefix="awnix-cc-rt-") as td:
        rt = Path(td)
        hypr_inst = rt / "hypr" / "sig123"
        hypr_inst.mkdir(parents=True)
        (hypr_inst / ".socket.sock").write_text("", encoding="utf-8")
        monkeypatch.setenv("XDG_RUNTIME_DIR", td)
        monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

        seen_sig = []

        def fake_which(name: str):
            return f"/usr/bin/{name}" if name == "hyprctl" else None

        def fake_run_cmd(cmd, timeout=2.0):
            if cmd[:2] == ["hyprctl", "monitors"]:
                seen_sig.append(mod.os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", ""))
                return 0, json.dumps([{"name": "eDP-1", "width": 2560, "height": 1600, "refreshRate": 165.0, "scale": 1.33, "focused": True}])
            return 1, ""

        with mock.patch.object(mod.shutil, "which", side_effect=fake_which), mock.patch.object(mod, "_run_cmd", side_effect=fake_run_cmd):
            snap = mod.collect_live_telemetry()
        assert seen_sig == ["sig123"]
        assert len(snap["display"]["monitors"]) == 1
        assert snap["display"]["monitors"][0]["name"] == "eDP-1"


def test_kbd_backlight_detects_sysfs_and_asus_hid_0x5a():
    mod = _load_cc()
    with tempfile.TemporaryDirectory(prefix="awnix-kbd-test-") as td:
        root = Path(td)
        leds = root / "leds"
        hid = root / "hid"
        leds.mkdir()
        hid.mkdir()

        # 1. ASUS Zenbook Duo 0B05:1BF2 HID 0x5A detection when no sysfs kbd_backlight exists
        dev = hid / "0003:0B05:1BF2.0005"
        (dev / "hidraw" / "hidraw4").mkdir(parents=True)
        (dev / "report_descriptor").write_bytes(
            bytes.fromhex("0631ff0976a101855a0976150026ff00750895058102855a09767508950fb102c0")
        )
        be = mod.find_kbd_backlight_backend(leds_root=leds, hid_root=hid)
        assert be is not None
        assert be["kind"] == "asus_hid_0x5a"
        assert be["hidraw"] == "/dev/hidraw4"
        assert be["max"] == 3

        # 2. sysfs *kbd_backlight* takes priority when present + supports set/up/down/off/toggle
        kbd_led = leds / "asus::kbd_backlight"
        kbd_led.mkdir()
        (kbd_led / "brightness").write_text("2\n", encoding="utf-8")
        (kbd_led / "max_brightness").write_text("3\n", encoding="utf-8")
        be_sys = mod.find_kbd_backlight_backend(leds_root=leds, hid_root=hid)
        assert be_sys is not None and be_sys["kind"] == "sysfs"

        st_file = root / "kbd-state.json"
        r0 = mod.step_kbd_backlight("off", backend=be_sys, state_file=st_file)
        assert r0["ok"] is True and r0["level"] == 0
        assert (kbd_led / "brightness").read_text(encoding="utf-8").strip() == "0"
        r1 = mod.step_kbd_backlight("up", backend=be_sys, state_file=st_file)
        assert r1["ok"] is True and r1["level"] == 1
        r2 = mod.step_kbd_backlight("toggle", backend=be_sys, state_file=st_file)
        assert r2["ok"] is True and r2["level"] == 0
        r3 = mod.step_kbd_backlight("toggle", backend=be_sys, state_file=st_file)
        assert r3["ok"] is True and r3["level"] == 1


def test_close_button_escape_and_backdrop_dismiss_regression():
    mod = _load_cc()
    bounds = (1400.0, 6.0, 420.0, 560.0)
    # Click on top-right X button inside card must NOT trigger backdrop dismiss
    assert mod.should_backdrop_dismiss(1800.0, 24.0, bounds) is False
    # Click inside card body must NOT trigger backdrop dismiss
    assert mod.should_backdrop_dismiss(1500.0, 300.0, bounds) is False
    # Click outside card on transparent backdrop MUST dismiss
    assert mod.should_backdrop_dismiss(200.0, 300.0, bounds) is True
    assert mod.should_backdrop_dismiss(1500.0, 700.0, bounds) is True
    assert mod.should_backdrop_dismiss(10.0, 10.0, None) is True

    class FakeWin:
        def __init__(self):
            self.visible = True

        def set_visible(self, v: bool):
            self.visible = v

    class FakeApp:
        def __init__(self):
            self.quit_calls = 0

        def quit(self):
            self.quit_calls += 1

    class FakeLayerShell:
        class KeyboardMode:
            NONE = "NONE"

        def __init__(self):
            self.modes = []

        def is_supported(self):
            return True

        def set_keyboard_mode(self, _w, mode):
            self.modes.append(mode)

    # Daemon mode: hides window and releases LayerShell keyboard mode without quitting app
    w_d, a_d, ls_d = FakeWin(), FakeApp(), FakeLayerShell()
    assert mod.dismiss_control_center_window(w_d, a_d, daemon=True, layer_shell=ls_d) == "hidden"
    assert w_d.visible is False
    assert a_d.quit_calls == 0
    assert ls_d.modes == ["NONE"]

    # Standalone mode: hides window, releases keyboard mode, and quits app
    w_s, a_s, ls_s = FakeWin(), FakeApp(), FakeLayerShell()
    assert mod.dismiss_control_center_window(w_s, a_s, daemon=False, layer_shell=ls_s) == "quit"
    assert w_s.visible is False
    assert a_s.quit_calls == 1
    assert ls_s.modes == ["NONE"]

    # Source invariants: no card_click CLAIMED swallowing close_btn; compute_bounds + CAPTURE Escape present
    src = CC_BIN.read_text(encoding="utf-8")
    assert "EventSequenceState.CLAIMED" not in src
    assert "card.compute_bounds(backdrop)" in src
    assert 'close_btn.connect("clicked"' in src
    assert "keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)" in src


def test_aitherchat_dm_composer_layout_regression():
    mc_src = (LINUX_DIR / "awnix-mission-control-server").read_text(encoding="utf-8")
    dm_start = mc_src.index("AITHERCHAT_DM_HTML =")
    dm_end = mc_src.index("AEON_OPS_HTML =", dm_start)
    dm_html = mc_src[dm_start:dm_end]
    assert ".thread { display:flex; flex-direction:column; min-height:0; height:100%; overflow:hidden; }" in dm_html
    assert ".msgs { flex:1 1 0; min-height:0; overflow-y:auto;" in dm_html
    assert ".comp { flex-shrink:0; position:sticky; bottom:0;" in dm_html
    assert 'id="dm-input"' in dm_html


def test_fairy_alerts_dnd_toggle_roundtrip(tmp_path):
    cc = _load_cc()
    assert cc.read_fairy_alerts_cfg(home=tmp_path)["enabled"] is True

    res_off = cc.write_fairy_alerts_cfg(False, home=tmp_path, notify_daemon=False)
    assert res_off["ok"] is True and res_off["enabled"] is False and res_off["muted"] is True
    assert cc.read_fairy_alerts_cfg(home=tmp_path)["enabled"] is False

    # Expired timed mute auto-restores enabled=True
    p = tmp_path / ".config" / "awnix" / "fairy-alerts.json"
    p.write_text(json.dumps({"enabled": False, "until": 100.0}), encoding="utf-8")
    assert cc.read_fairy_alerts_cfg(home=tmp_path)["enabled"] is True

    res_on = cc.write_fairy_alerts_cfg(True, home=tmp_path, notify_daemon=False)
    assert res_on["ok"] is True and res_on["enabled"] is True and res_on["muted"] is False

    src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    assert "Aither Alerts & Cards:" in src
    assert "Aither Voice Alerts:" in src


def test_wifi_priority_order_defer_rerender_and_connect_helpers():
    cc = _load_cc()
    # Saved wireless profiles sorted above unsaved strong networks, active always first
    saved = cc.parse_nmcli_saved_wifi(
        "David's iPhone:802-11-wireless\n"
        "HomeEthernet:802-3-ethernet\n"
        "Office\\:5G:wifi\n"
    )
    assert saved == ["David's iPhone", "Office:5G"]

    nets = cc.parse_nmcli_wifi_list(
        " :AirportFree:95:--\n"
        " :David's iPhone:62:WPA2\n"
        " :Office\\:5G:50:WPA3\n"
        "*:ActiveNet:40:WPA2\n",
        saved_names=saved,
    )
    assert [n["ssid"] for n in nets] == ["ActiveNet", "David's iPhone", "Office:5G", "AirportFree"]
    assert nets[1]["saved"] is True and nets[3]["saved"] is False
    assert [n["ssid"] for n in cc.filter_wifi_networks(nets, "iphone")] == ["David's iPhone"]

    # Background TelemetryCache must never wipe password/search/hidden inputs
    assert cc.should_defer_telemetry_rerender() is False
    assert cc.should_defer_telemetry_rerender(pw_ssid="David's iPhone") is True
    assert cc.should_defer_telemetry_rerender(hidden_open=True) is True
    assert cc.should_defer_telemetry_rerender(wifi_filter="ord") is True
    assert cc.should_defer_telemetry_rerender(input_focused=True) is True

    # Connect uses safe list-args (handles apostrophes) and deletes stale saved profile when new password given
    calls = []

    def fake_runner(cmd, timeout=15.0):
        calls.append(list(cmd))
        return 0, "Device 'wlan0' successfully activated"

    res = cc.connect_wifi_network("David's iPhone", "pass'word!", saved=True, runner=fake_runner)
    assert res["ok"] is True
    assert calls[0] == ["nmcli", "con", "delete", "id", "David's iPhone"]
    assert calls[1] == ["nmcli", "dev", "wifi", "connect", "David's iPhone", "password", "pass'word!"]

    # Hidden SSID passes hidden yes
    calls.clear()
    res_h = cc.connect_wifi_network("HiddenCorp", "s3cr3t", hidden=True, runner=fake_runner)
    assert res_h["ok"] is True
    assert calls[0] == ["nmcli", "dev", "wifi", "connect", "HiddenCorp", "password", "s3cr3t", "hidden", "yes"]

    # Secrets failure signals needs_password=True
    res_fail = cc.connect_wifi_network(
        "CorpWiFi",
        saved=True,
        runner=lambda cmd, timeout=15.0: (4, "Error: Secrets were required, but not provided."),
    )
    assert res_fail["ok"] is False and res_fail["needs_password"] is True

    # WI-FI NETWORKS must appear BEFORE AITHERMESH / TAILSCALE in Control Center UI (never buried below fold)
    src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    assert src.index("WI-FI NETWORKS") < src.index("AITHERMESH / TAILSCALE")
    assert "input" in cc.DOMAIN_TAB_MAP


def test_dark_glass_theme_wifi_recovery_and_no_gtk4_password_entry_bug(tmp_path):
    cc = _load_cc()

    # 1. Aitherium Engineering Dark Glass defaults (#38BDF8 Electric Blue + 2px top engineering rule) & GargBot Gold (#F4B740)
    aith_theme = cc.resolve_theme_and_brand(home=tmp_path)
    assert aith_theme["accent"] == "#38BDF8"
    assert aith_theme["kicker"] == "AITHERIUM // CONTROL CENTER"
    css_aith = cc.build_css(aith_theme).decode("utf-8")
    assert "border-top: 2px solid rgba(56, 189, 248" in css_aith

    tenant_home = tmp_path / "acme"
    (tenant_home / ".aither").mkdir(parents=True)
    (tenant_home / ".aither" / "workspace.json").write_text(
        json.dumps({"slug": "acme", "tenant_id": "tnt_acme", "brand": "AcmeBot", "accent": "#F4B740"}),
        encoding="utf-8",
    )
    tenant_theme = cc.resolve_theme_and_brand(home=tenant_home)
    assert tenant_theme["accent"] == "#F4B740"
    assert tenant_theme["kicker"] == "ACMEBOT // CONTROL CENTER"
    css_tenant = cc.build_css(tenant_theme).decode("utf-8")
    assert "border-top: 2px solid rgba(244, 183, 64" in css_tenant

    # 2. Source regression guards: ZERO Gtk.PasswordEntry.set_placeholder_text (crashes GTK4!), ZERO nested net_scroll, ZERO lock emoji
    src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    assert ".set_placeholder_text(" in src  # Gtk.Entry uses it
    assert "pe.set_placeholder_text(" not in src
    assert "hp_e.set_placeholder_text(" not in src
    assert 'set_property("placeholder-text"' in src
    assert "net_scroll = Gtk.ScrolledWindow()" not in src
    assert "🔒" not in src

    # 3. Extended nmcli wifi parser extracts band, sec_badge, and geometric signal bars
    nets = cc.parse_nmcli_wifi_list(
        "*:Aither6E:92:WPA3:6135 MHz:37\n"
        " :Office5G:68:WPA2:5745 MHz:149\n"
        " :Cafe24:40:--:2437 MHz:6\n"
    )
    assert nets[0]["band"] == "6 GHz" and nets[0]["sec_badge"] == "WPA3" and nets[0]["bars"] == "▂▄▆█"
    assert nets[1]["band"] == "5 GHz" and nets[1]["sec_badge"] == "WPA2" and nets[1]["bars"] == "▂▄▆·"
    assert nets[2]["band"] == "2.4 GHz" and nets[2]["sec_badge"] == "OPEN" and nets[2]["bars"] == "▂▄··"

    # 4. Intelligent fallback: stale scan cache ('No network with SSID') -> purges stale UUIDs, rescans, creates psk-flags=0 profile & activates!
    seen_cmds = []

    def fallback_runner(cmd, timeout=15.0):
        seen_cmds.append(list(cmd))
        if cmd[:4] == ["nmcli", "dev", "wifi", "connect"]:
            return 10, "Error: No network with SSID 'NewHotel' found."
        if cmd[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE"]:
            return 0, "p2p-dev-wlp192s0:wifi-p2p:disconnected\nwlp192s0:wifi:disconnected\n"
        if cmd[:4] == ["nmcli", "-t", "-f", "UUID,NAME,TYPE"]:
            return 0, "u-old:NewHotel 1:802-11-wireless\n"
        if cmd[:3] == ["nmcli", "con", "add"]:
            return 0, "Connection 'NewHotel' successfully added."
        if cmd[:4] == ["nmcli", "--wait", "18", "con"]:
            return 0, "Connection successfully activated"
        return 0, ""

    rec = cc.connect_wifi_network("NewHotel", "hotelpass99", security="WPA2 WPA3", runner=fallback_runner)
    assert rec["ok"] is True
    assert ["nmcli", "con", "delete", "uuid", "u-old"] in seen_cmds
    assert any(c[:4] == ["nmcli", "dev", "wifi", "rescan"] and "wlp192s0" in c for c in seen_cmds)
    add_cmds = [c for c in seen_cmds if c[:3] == ["nmcli", "con", "add"]]
    assert add_cmds and "wifi-sec.psk-flags" in add_cmds[0] and "0" in add_cmds[0] and "wlp192s0" in add_cmds[0]

    # 5. WPA3-SAE fallback when wpa-psk activation fails on WPA3-only router
    sae_cmds = []

    def sae_runner(cmd, timeout=15.0):
        sae_cmds.append(list(cmd))
        if cmd[:4] == ["nmcli", "dev", "wifi", "connect"]:
            return 4, "Error: Connection activation failed: key-mgmt mismatch"
        if cmd[:4] == ["nmcli", "-t", "-f", "DEVICE,TYPE,STATE"]:
            return 0, "wlp192s0:wifi:disconnected\n"
        if cmd[:4] == ["nmcli", "-t", "-f", "UUID,NAME,TYPE"]:
            return 0, ""
        if cmd[:3] == ["nmcli", "con", "add"]:
            return 0, "added"
        if cmd[:4] == ["nmcli", "--wait", "18", "con"]:
            # Fail first attempt (wpa-psk), succeed second (sae)
            add_count = sum(1 for c in sae_cmds if c[:3] == ["nmcli", "con", "add"])
            return (0, "activated") if add_count >= 2 else (4, "Error: Secrets were required")
        return 0, ""

    rec_sae = cc.connect_wifi_network("ModernWPA3", "secretpass", security="WPA2 WPA3", runner=sae_runner)
    assert rec_sae["ok"] is True
    kms = [c[c.index("wifi-sec.key-mgmt") + 1] for c in sae_cmds if c[:3] == ["nmcli", "con", "add"]]
    assert kms == ["wpa-psk", "sae"]


def test_phone_link_telemetry_and_ui_sync():
    cc = _load_cc()
    assert cc.DOMAIN_TAB_MAP["phone"] == "wifi"
    assert cc.DOMAIN_TAB_MAP["phonelink"] == "wifi"

    default_snap = cc._default_telemetry()
    assert "phone_link" in default_snap
    assert default_snap["phone_link"]["status"] == "offline"
    assert default_snap["phone_link"]["port"] == 47938

    class FakePL:
        def get_status(self, timeout=1.5):
            return {
                "ok": True,
                "status": "connected",
                "headline": "Pixel 9 Pro",
                "model": "Pixel 9 Pro",
                "lanAddrs": ["192.168.1.44"],
                "meshAddr": "100.64.0.3",
                "port": 47938,
                "meshListening": True,
                "notificationsCount": 2,
                "appsCount": 2,
            }

        def get_apps(self, timeout=1.5):
            return {
                "ok": True,
                "apps": [
                    {"pkg": "com.whatsapp", "label": "WhatsApp", "category": "social"},
                    {"pkg": "com.spotify.music", "label": "Spotify", "category": "media"},
                ],
            }

    with mock.patch.object(cc, "_load_phonelink_client", return_value=FakePL()):
        pl = cc.probe_phone_link_status()
    assert pl["ok"] is True
    assert pl["model"] == "Pixel 9 Pro"
    assert pl["notificationsCount"] == 2
    assert len(pl["apps"]) == 2

    raw_svg = cc._decode_data_url_bytes("data:image/svg+xml;base64,PHN2Zy8+")
    assert raw_svg == b"<svg/>"

    src = CC_BIN.read_text(encoding="utf-8")
    assert "PHONE LINK · VIRTUAL PHONE TWIN" in src
    assert "Open Virtual Phone Twin" in src
    assert "Show Pair QR" in src







