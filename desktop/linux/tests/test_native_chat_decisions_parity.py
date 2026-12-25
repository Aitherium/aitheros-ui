"""Tests for Track 2a native local-first AitherChat, Decisions Inbox, and Linux/Windows parity."""

from __future__ import annotations

import http.client
import http.server
import importlib.machinery
import importlib.util
import json
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent
CHAT_BIN = LINUX_DIR / "awnix-chat"
DECISIONS_BIN = LINUX_DIR / "awnix-decisions"
CHAT_DESKTOP = LINUX_DIR / "aither-chat.desktop"
DECISIONS_DESKTOP = LINUX_DIR / "aither-decisions.desktop"
CONSOLE_UI = LINUX_DIR / "awnix-console-ui"
FAIRY_VOICE = LINUX_DIR / "awnix-fairy-voice"
GESTURES = LINUX_DIR / "awnix-gestures"
MC_SERVER = LINUX_DIR / "awnix-mission-control-server"
ONE_HTML = LINUX_DIR / "aitherone-ui" / "one.html"
FLEET_CHECKIN = LINUX_DIR / "awnix-fleet-checkin"
PALETTE_BIN = LINUX_DIR / "awnix-palette"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_awnix_chat_and_decisions_self_tests_pass():
    for bin_path in (CHAT_BIN, DECISIONS_BIN):
        assert bin_path.is_file(), f"missing {bin_path}"
        raw = bin_path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {bin_path}"
        txt = raw.decode("utf-8")
        assert "aether" not in txt.lower(), f"forbidden 'Aether' spelling in {bin_path}"
        proc = subprocess.run([sys.executable, str(bin_path), "--self-test"], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "PASS" in proc.stdout


def test_desktop_entries_valid_lf_and_local_first():
    for desktop, expected_name, expected_exec in (
        (CHAT_DESKTOP, "Name=AitherChat", "Exec=awnix-chat"),
        (DECISIONS_DESKTOP, "Name=AitherOS Decisions", "Exec=awnix-decisions"),
    ):
        assert desktop.is_file(), f"missing {desktop}"
        raw = desktop.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {desktop}"
        txt = raw.decode("utf-8")
        assert "[Desktop Entry]" in txt
        assert expected_name in txt
        assert expected_exec in txt
        assert "app.aitherium.com" not in txt
        assert "/home/wzns" not in txt
        assert "aether" not in txt.lower()


def test_linux_callers_repointed_off_remote_veil_chat_and_decisions():
    console_txt = CONSOLE_UI.read_text(encoding="utf-8")
    assert "awnix-open-app https://app.aitherium.com/workspace/chats" not in console_txt
    assert "awnix-open-app https://app.aitherium.com/decide" not in console_txt
    assert "/awnix-chat" in console_txt
    assert "/awnix-decisions" in console_txt

    fairy_txt = FAIRY_VOICE.read_text(encoding="utf-8")
    assert "app.aitherium.com/workspace/chats" not in fairy_txt
    assert "awnix-chat" in fairy_txt

    gestures_txt = GESTURES.read_text(encoding="utf-8")
    assert "app.aitherium.com/workspace/chats" not in gestures_txt
    assert "awnix-chat" in gestures_txt

    mc_txt = MC_SERVER.read_text(encoding="utf-8")
    assert "app.aitherium.com/workspace/chats" not in mc_txt
    assert "awnix-chat" in mc_txt
    assert "awnix-decisions" in mc_txt

    one_txt = ONE_HTML.read_text(encoding="utf-8")
    assert "app.aitherium.com/workspace/one" not in one_txt
    assert "http://127.0.0.1:9446/" in one_txt
    assert "http://127.0.0.1:9445/" in one_txt


def test_fleet_checkin_and_rolodex_v23_include_native_chat_and_decisions(tmp_path: Path):
    fc = _load_mod("awnix_fleet_checkin_t2a", FLEET_CHECKIN)
    assert "awnix-chat" in fc.BIN_FILES
    assert "awnix-decisions" in fc.BIN_FILES
    plan = fc._collect_artifact_plan(LINUX_DIR, home=tmp_path)
    labels = {item[4] for item in plan}
    for req in (
        "bin/awnix-chat",
        "bin/awnix-decisions",
        "desktop/aither-chat.desktop",
        "desktop/aither-decisions.desktop",
    ):
        assert req in labels, f"missing {req} from fleet-checkin plan"

    pal = _load_mod("awnix_palette_t2a", PALETTE_BIN)
    assert pal.ROLODEX_SCHEMA_VERSION >= 23
    by_id = {it["id"]: it for it in pal.DEFAULT_AWNIX_ROLODEX}
    assert "aither-chat" in by_id
    assert "decisions" in by_id
    chat_cmd = pal.rolodex_cmd_for_item(by_id["aither-chat"])
    dec_cmd = pal.rolodex_cmd_for_item(by_id["decisions"])
    assert "app.aitherium.com" not in chat_cmd
    assert "app.aitherium.com" not in dec_cmd
    assert "awnix-chat" in chat_cmd or "127.0.0.1:9446/chat" in chat_cmd
    assert "awnix-decisions" in dec_cmd or "127.0.0.1:9446/decisions" in dec_cmd


def test_mission_control_serves_local_skills_and_settings_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mc = _load_mod("awnix_mc_t2a", MC_SERVER)
    fake_home = tmp_path / "home"
    (fake_home / ".aither" / "skills" / "demo-skill").mkdir(parents=True)
    (fake_home / ".aither" / "settings.json").write_text(json.dumps({"theme": "obsidian"}), encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), mc.MCHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        for route, hub in (("/skills", "skills"), ("/settings", "settings"), ("/fusion", "fusion"), ("/ops", "ops"), ("/swarm", "swarm")):
            conn.request("GET", route)
            r = conn.getresponse()
            body = r.read().decode("utf-8")
            assert r.status == 200, f"{route} returned {r.status}"
            assert f'data-awnix-native-hub="{hub}"' in body

        auth_hdrs = {"Authorization": f"Bearer {mc.SESSION_TOKEN}"}
        conn.request("GET", "/api/skills/state", headers=auth_hdrs)
        rs = conn.getresponse()
        sk = json.loads(rs.read().decode("utf-8"))
        assert rs.status == 200 and sk["ok"] is True and "demo-skill" in sk["skills"]

        conn.request("GET", "/api/settings/state", headers=auth_hdrs)
        rt = conn.getresponse()
        st = json.loads(rt.read().decode("utf-8"))
        assert rt.status == 200 and st["ok"] is True and st["settings"].get("theme") == "obsidian"
    finally:
        httpd.shutdown()
        httpd.server_close()
