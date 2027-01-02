"""Regression tests for live Fairies & Avatars Hyprland fixes and BeadSpace/Persona OS integration."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_card_format as cf  # noqa: E402
import awnix_extensions as ext_reg  # noqa: E402


def _load_script(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_beadspace_and_persona_extension_manifests_valid_and_compile(tmp_path: Path):
    doc_mod = _load_script("awnix_doctor_bp_ext_mod", "awnix-doctor")
    expectations = {
        "bead-space": {
            "pack": "bead-space",
            "cap": "pack:bead-space",
            "entry": "awdesk beadspace",
            "app_id": "com.aitherium.BeadSpace",
            "smoke_cmd": ["awdesk", "beadspace", "--check"],
        },
        "persona": {
            "pack": "persona",
            "cap": "pack:persona",
            "entry": "awdesk persona",
            "app_id": "com.aitherium.Persona",
            "smoke_cmd": ["awdesk", "avatar", "status"],
        },
    }
    for ext_id, exp in expectations.items():
        mf_path = LINUX_DIR / "extensions" / f"{ext_id}.extension.json"
        assert mf_path.is_file(), f"missing {mf_path}"
        raw = mf_path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {mf_path.name}"

        data = json.loads(raw.decode("utf-8"))
        ok, errs, norm = ext_reg.validate_manifest(data)
        assert ok and norm is not None, f"{mf_path.name} failed validation: {errs}"
        assert norm["id"] == ext_id
        assert norm["pack"] == exp["pack"]
        assert exp["cap"] in norm["capabilities"]
        assert norm["entry"] == exp["entry"]
        assert norm["app_id"] == exp["app_id"]
        assert norm["smoke_cmd"] == exp["smoke_cmd"]

        doc_errs = doc_mod._validate_extension_manifest_doc(data, dir_name=ext_id)
        assert doc_errs == [], f"awnix-doctor rejected {mf_path.name}: {doc_errs}"

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    conf = ext_reg.compile_hypr_rules(home=fake_home, reload=False, include_bundled=True)
    conf_text = conf.read_text(encoding="utf-8")
    assert "# Extension: bead-space (" in conf_text
    assert "# Extension: persona (" in conf_text
    assert r"com\.aitherium\.BeadSpace" in conf_text
    assert r"com\.aitherium\.Persona" in conf_text


def test_beadspace_and_persona_desktop_launchers():
    for fname, expected_exec, expected_mime in (
        ("bead-space.desktop", "Exec=awdesk beadspace", "x-scheme-handler/beadspace"),
        ("persona.desktop", "Exec=awdesk persona", "x-scheme-handler/persona"),
    ):
        p = LINUX_DIR / fname
        assert p.is_file(), f"missing {fname}"
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {fname}"
        txt = raw.decode("utf-8")
        assert "[Desktop Entry]" in txt
        assert expected_exec in txt
        assert expected_mime in txt


def test_hypr_72_desk_avatar_clickthrough_does_not_banish_avatar_or_fairies():
    conf_p = LINUX_DIR / "hypr-conf.d" / "72-desk-avatar-clickthrough.conf"
    assert conf_p.is_file()
    raw = conf_p.read_bytes()
    assert b"\r\n" not in raw
    txt = raw.decode("utf-8")
    assert "special:desk-nudge-muted" not in txt
    assert "no_warps" not in txt
    for rule in ("float", "pin", "noborder", "noshadow", "noblur", "nodim", "noanim", "noinitialfocus"):
        assert f"windowrulev2 = {rule}, class:^(desk|Desk|aitheros)$, title:^(Aither|AitherOS|Aither spirit|Aither spirit trail|Aither swarm|Aither pinned fairy)$" in txt
    assert "AitherOS × BeadSpace" in txt


def test_swarm_companion_mode_roundtrip_and_fairy_pin_unmute(tmp_path: Path):
    desk_dir = tmp_path / ".config" / "Desk"
    desk_dir.mkdir(parents=True)
    (desk_dir / "orb.json").write_text(
        json.dumps({"visible": False, "swarm": False, "cluster": False, "card": {"mode": "off"}}),
        encoding="utf-8",
    )
    aither_dir = tmp_path / ".aither"
    aither_dir.mkdir(parents=True)
    (aither_dir / "desk-companion.json").write_text(
        json.dumps({"avatarHidden": True, "companion": "fairy"}),
        encoding="utf-8",
    )

    st = cf.set_companion_mode("swarm", tmp_path, display_swarm=6)
    assert st["displayMode"] == "swarm"
    assert st["displaySwarm"] == 6
    assert st["avatar"] is True
    assert st["fairy"] is True
    assert st["swarm"] is True
    orb = json.loads((desk_dir / "orb.json").read_text(encoding="utf-8"))
    assert orb["visible"] is True
    assert orb["swarm"] is True
    assert orb["cluster"] is True

    ad = _load_script("aither_desktop_swarm_mod", "aither-desktop")
    assert ad._desk_display_mode_flags(tmp_path) == (True, True, False)
    # On native awnix Linux, converge_desk_headless_config keeps the singular floating spirit
    # orb visible while retiring the legacy multi-fairy cluster (swarm=False, cluster=False)
    # and silencing duplicate Desk cards (card.mode="off").
    ad.converge_desk_headless_config(home=tmp_path)
    orb2 = json.loads((desk_dir / "orb.json").read_text(encoding="utf-8"))
    assert orb2["visible"] is True
    assert orb2["swarm"] is False
    assert orb2["cluster"] is False
    assert orb2["card"]["mode"] == "off"

    # Electron-written avatar-dock.json (no `explicit` key) + desktop.json fairy_pin:true
    # MUST NOT be muted by a stale 72-desk-avatar-clickthrough.conf!
    home2 = tmp_path / "electron_saved"
    (home2 / ".config" / "Desk").mkdir(parents=True)
    (home2 / ".config" / "Desk" / "avatar-dock.json").write_text(
        json.dumps({"displayMode": "avatar", "displaySwarm": 6}),
        encoding="utf-8",
    )
    (home2 / ".config" / "awnix").mkdir(parents=True)
    (home2 / ".config" / "awnix" / "desktop.json").write_text(
        json.dumps({"modules": {"fairy_pin": True}}),
        encoding="utf-8",
    )
    (home2 / ".config" / "hypr" / "conf.d").mkdir(parents=True)
    (home2 / ".config" / "hypr" / "conf.d" / "72-desk-avatar-clickthrough.conf").write_text(
        "windowrulev2 = workspace special:desk-nudge-muted silent, class:^(desk|Desk)$, title:^(Aither|AitherOS)$\n",
        encoding="utf-8",
    )
    assert ad._desk_avatar_explicitly_enabled(home2) is True
    assert ad._hypr_mutes_desk_avatar(home2) is False


def test_enforce_fairy_pins_unmutes_pins_and_clamps_hidpi_logical_bounds(tmp_path: Path, monkeypatch):
    ad = _load_script("aither_desktop_clamp_mod", "aither-desktop")
    (tmp_path / ".config" / "Desk").mkdir(parents=True)
    (tmp_path / ".config" / "Desk" / "avatar-dock.json").write_text(
        json.dumps({"displayMode": "both", "displaySwarm": 6, "explicit": True, "singleFairyMigrated": True}),
        encoding="utf-8",
    )

    hidpi_monitor = {
        "id": 0,
        "name": "eDP-1",
        "x": 0,
        "y": 0,
        "width": 2560,
        "height": 1600,
        "scale": 1.33,
        "transform": 0,
        "reserved": [8, 32, 0, 56],
        "focused": True,
    }
    clients = [
        {
            "address": "0xavatar",
            "class": "Desk",
            "title": "AitherOS",
            "workspace": {"id": -98, "name": "special:desk-nudge-muted"},
            "floating": True,
            "pinned": False,
            "monitor": 0,
            "at": [2112, 904],
            "size": [320, 480],
        },
        {
            "address": "0xspirit",
            "class": "Desk",
            "title": "Aither spirit",
            "workspace": {"id": -98, "name": "special:desk-nudge-muted"},
            "floating": False,
            "pinned": False,
            "monitor": 0,
            "at": [1500, 700],
            "size": [54, 54],
        },
        {
            "address": "0xswarm",
            "class": "Desk",
            "title": "Aither swarm",
            "workspace": {"id": 4, "name": "4"},
            "floating": True,
            "pinned": True,
            "monitor": 0,
            "at": [1460, 660],
            "size": [143, 143],
        },
    ]

    recorded: List[List[str]] = []

    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    fake_wm = SimpleNamespace(
        hypr_signature=lambda: "test-sig",
        hypr_env=lambda: {},
        list_clients=lambda: clients,
        hypr_json=lambda args: {"id": 4} if args == ["activeworkspace"] else [hidpi_monitor],
        hypr_batch=lambda cmds: (recorded.append(list(cmds)), True)[1],
    )
    monkeypatch.setattr(ad, "_awnix_wm", fake_wm)

    pinned = ad._enforce_fairy_pins(home=tmp_path)
    assert pinned == 2
    assert len(recorded) == 1
    cmds = recorded[0]
    assert "dispatch movetoworkspacesilent 4,address:0xavatar" in cmds
    assert "dispatch pin address:0xavatar" in cmds
    assert "dispatch movetoworkspacesilent 4,address:0xspirit" in cmds
    assert "dispatch setfloating address:0xspirit" in cmds
    assert "dispatch pin address:0xspirit" in cmds
    # Legacy Aither swarm cluster is always unpinned & muted off-screen on native awnix
    assert "dispatch pin address:0xswarm" in cmds
    assert "dispatch movetoworkspacesilent special:desk-nudge-muted,address:0xswarm" in cmds
    move_cmds = [c for c in cmds if c.startswith("dispatch movewindowpixel exact ") and c.endswith(",address:0xavatar")]
    assert len(move_cmds) == 1
    parts = move_cmds[0].split()
    mx, my = int(parts[3]), int(parts[4].split(",")[0])
    assert 8 <= mx <= 1920 - 320
    assert 32 <= my <= 1200 - 56 - 480


def test_palette_and_control_center_wire_beadspace_and_persona():
    pal = _load_script("awnix_palette_bp_mod", "awnix-palette")
    q_ids = {q["id"]: q for q in pal.QUICK_CONTROLS}
    assert "ctrl-bead-space" in q_ids and "awdesk beadspace" in q_ids["ctrl-bead-space"]["cmd"]
    assert "ctrl-persona" in q_ids and "awdesk persona" in q_ids["ctrl-persona"]["cmd"]
    assert "ctrl-persona-swarm" in q_ids and "awdesk avatar mode swarm" in q_ids["ctrl-persona-swarm"]["cmd"]

    r_ids = {r["id"] for r in pal.DEFAULT_AWNIX_ROLODEX}
    assert "bead-space" in r_ids
    assert "persona" in r_ids
    assert "awdesk beadspace" in pal.rolodex_cmd_for_item({"kind": "app", "target": "bead-space"})
    assert "awdesk persona" in pal.rolodex_cmd_for_item({"kind": "app", "target": "persona"})

    cc_src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    assert '"BeadSpace (3D Field)"' in cc_src
    assert '"Persona & Avatars"' in cc_src
    assert '"Avatar + 6 Fairies"' in cc_src


def test_awdesk_beadspace_check_and_orb_env_respects_avatar_dock(tmp_path: Path):
    awdesk_bin = LINUX_DIR / "awdesk"
    assert awdesk_bin.is_file()
    raw = awdesk_bin.read_bytes()
    assert b"\r\n" not in raw

    res = subprocess.run(
        ["sh", str(awdesk_bin), "beadspace", "--check"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    payload = json.loads(res.stdout)
    assert payload["ok"] is True

    # Verify native awnix awdesk sets AWDESK_DISABLE_ORB=0 when avatar-dock.json has displayMode="swarm"
    # and AWDESK_DISABLE_ORB=1 when displayMode="off", while keeping AWDESK_DISABLE_AVATAR=1.
    fake_home = tmp_path / "home"
    (fake_home / ".config" / "Desk").mkdir(parents=True)
    (fake_home / ".config" / "Desk" / "avatar-dock.json").write_text(
        json.dumps({"displayMode": "swarm", "displaySwarm": 6, "explicit": True}),
        encoding="utf-8",
    )
    lines = awdesk_bin.read_text(encoding="utf-8").splitlines()
    stop_idx = next(i for i, ln in enumerate(lines) if ln.startswith("AWDESK_BRIDGE_URL="))
    awdesk_head = "\n".join(lines[:stop_idx])
    probe = subprocess.run(
        ["sh", "-c", f'HOME="$1" XDG_CONFIG_HOME="$1/.config"; unset AWDESK_DISABLE_ORB AWDESK_DISABLE_AVATAR; {awdesk_head}\nprintf "%s|%s\n" "$AWDESK_DISABLE_ORB" "$AWDESK_DISABLE_AVATAR"',
         "_", str(fake_home)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert probe.stdout.strip() == "0|1"
    (fake_home / ".config" / "Desk" / "avatar-dock.json").write_text(
        json.dumps({"displayMode": "off", "explicit": True}),
        encoding="utf-8",
    )
    probe_off = subprocess.run(
        ["sh", "-c", f'HOME="$1" XDG_CONFIG_HOME="$1/.config"; unset AWDESK_DISABLE_ORB AWDESK_DISABLE_AVATAR; {awdesk_head}\nprintf "%s|%s\n" "$AWDESK_DISABLE_ORB" "$AWDESK_DISABLE_AVATAR"',
         "_", str(fake_home)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert probe_off.stdout.strip() == "1|1"


def test_awdesk_avatar_animate_normalizes_clips_emotions_and_vrma():
    import http.server
    import os
    import threading

    awdesk_bin = LINUX_DIR / "awdesk"
    received: List[Dict[str, Any]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/health":
                body = json.dumps({"ok": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            received.append({"path": self.path, "body": data})
            body = json.dumps({"accepted": True}).encode("utf-8")
            self.send_response(202)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        env = dict(os.environ)
        env["AWDESK_BRIDGE_URL"] = f"http://127.0.0.1:{port}"
        cases = [
            ("DANCE", {"type": "react", "animation": "DANCE"}),
            ("dance", {"type": "react", "animation": "DANCE"}),
            ("GREETING", {"type": "react", "animation": "GREETING"}),
            ("happy", {"type": "react", "emotion": "happy"}),
            ("HAPPY", {"type": "react", "animation": "HAPPY"}),
            ("finger-gun", {"type": "react", "animation": "FINGER_GUN"}),
            ("wave", {"type": "react", "animation": "GREETING"}),
            ("curious", {"type": "react", "emotion": "playful"}),
            ("FILE:spin_01.vrma", {"type": "animation", "animation": "FILE:spin_01.vrma"}),
        ]
        for arg, expected in cases:
            received.clear()
            res = subprocess.run(
                ["sh", str(awdesk_bin), "avatar", "animate", arg],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            assert '"accepted": true' in res.stdout or '"accepted":true' in res.stdout
            assert received == [{"path": "/events", "body": expected}], f"{arg}: got {received}"

        bad = subprocess.run(
            ["sh", str(awdesk_bin), "avatar", "animate", "not-a-real-clip"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert bad.returncode == 2
        assert "unsupported reaction" in bad.stderr
    finally:
        server.shutdown()
        server.server_close()
