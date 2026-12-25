"""Regression tests for AitherMesh Remote Desktop & Screen Sharing discovery, Flatpak palette indexing, and working launchers."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_control_center_shows_all_online_mesh_machines_not_only_sunshine():
    cc = _load("awnix_cc_remote_mesh_mod", "awnix-control-center")
    ts_json = json.dumps(
        {
            "Self": {"HostName": "rtx5070-awnix0", "TailscaleIPs": ["100.64.0.3"]},
            "Peer": {
                "p1": {"HostName": "aither-mediaforge-host", "TailscaleIPs": ["100.64.0.8"], "OS": "windows", "Online": True},
                "p2": {"HostName": "garg-jason", "TailscaleIPs": ["100.64.0.6"], "OS": "linux", "Online": True},
                "p3": {"HostName": "dgx-spark", "TailscaleIPs": ["100.64.0.1"], "OS": "linux", "Online": True},
                "p4": {"HostName": "desktop-wsl", "TailscaleIPs": ["100.64.0.2"], "OS": "linux", "Online": True},
                "p5": {"HostName": "aitheros-fleet-subnet", "TailscaleIPs": ["100.64.0.4"], "OS": "linux", "Online": True},
                "p6": {"HostName": "offline-box", "TailscaleIPs": ["100.64.0.99"], "OS": "linux", "Online": False},
            },
        }
    )

    def fake_tcp(host: str, port: int, timeout: float = 0.8) -> bool:
        open_map = {
            ("100.64.0.8", 47989): True,
            ("100.64.0.8", 47990): True,
            ("100.64.0.8", 22): True,
            ("100.64.0.6", 9449): True,
            ("100.64.0.6", 22): True,
            ("100.64.0.1", 22): True,
            ("100.64.0.2", 22): True,
            ("100.64.0.2", 9449): True,  # voice-remote, NOT screen viewer
            ("127.0.0.1", 9449): True,
            ("100.64.0.3", 9449): True,
        }
        return open_map.get((host, port), False)

    def fake_remote_status(ip: str, port: int = 9449, timeout: float = 0.8):
        if ip == "100.64.0.6":
            return {"ok": True, "hostname": "garg-jason", "monitor": {"width": 2560, "height": 1600}}
        return None  # desktop-wsl :9449 resets / not screen server

    with (
        mock.patch.object(cc, "_probe_tcp_fast", side_effect=fake_tcp),
        mock.patch.object(cc, "_probe_awnix_remote_status", side_effect=fake_remote_status),
        mock.patch("urllib.request.urlopen", side_effect=OSError("offline")),
    ):
        data = cc.collect_remote_desktop_telemetry(ts_json, force=True)

    by_ip = {h["ip"]: h for h in data["hosts"]}
    # All 4 real online machines appear; silent infra router and offline peer do not
    assert set(by_ip.keys()) == {"100.64.0.8", "100.64.0.6", "100.64.0.1", "100.64.0.2"}
    assert by_ip["100.64.0.8"]["sunshine_open"] is True
    assert by_ip["100.64.0.6"]["remote_web_open"] is True
    assert by_ip["100.64.0.6"]["resolution"] == "2560×1600"
    assert by_ip["100.64.0.1"]["ssh_open"] is True
    assert by_ip["100.64.0.1"]["has_screen"] is False
    # desktop-wsl must NOT be misclassified as awnix_remote screen share
    assert by_ip["100.64.0.2"]["remote_web_open"] is False
    assert by_ip["100.64.0.2"]["ssh_open"] is True
    # Screen-ready peers sort ahead of SSH-only peers
    order = [h["ip"] for h in data["hosts"]]
    assert order.index("100.64.0.8") < order.index("100.64.0.1")
    assert order.index("100.64.0.6") < order.index("100.64.0.1")
    assert data["self_share"]["mesh_ip"] == "100.64.0.3"
    assert data["self_share"]["remote_running"] is True
    assert data["self_share"]["remote_mesh_bound"] is True


def test_control_center_remote_tab_aliases():
    cc = _load("awnix_cc_remote_alias_mod", "awnix-control-center")
    for alias in ("remote", "remote-desktop", "share", "screen", "screenshare"):
        assert cc.normalize_tab_or_domain(alias) == "wifi"


def test_palette_indexes_flatpak_apps_keywords_and_screen_share_queries(tmp_path: Path):
    pal = _load("awnix_palette_remote_mod", "awnix-palette")

    # Default app dir list includes both user and system Flatpak exports
    default_dirs = [str(p) for p in pal._default_desktop_app_dirs()]
    assert any("flatpak/exports/share/applications" in d for d in default_dirs)
    assert "/var/lib/flatpak/exports/share/applications" in default_dirs

    # Flatpak desktop entry with Keywords is discoverable via multi-word query
    fp_dir = tmp_path / "flatpak_apps"
    fp_dir.mkdir()
    (fp_dir / "org.remmina.Remmina.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Remmina\n"
        "GenericName=Remote Desktop Client\n"
        "Comment=Connect to remote desktops\n"
        "Exec=/usr/bin/flatpak run --command=remmina-file-wrapper --file-forwarding org.remmina.Remmina @@u @@\n"
        "Keywords=rdp;vnc;ssh;screen;share;\n"
        "Categories=Network;RemoteAccess;\n",
        encoding="utf-8",
    )
    (fp_dir / "com.moonlight_stream.Moonlight.desktop").write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Moonlight\n"
        "Comment=Stream desktop from Sunshine\n"
        "Exec=flatpak run com.moonlight_stream.Moonlight\n"
        "Keywords=sunshine;remote play;stream;\n"
        "Categories=Network;RemoteAccess;\n",
        encoding="utf-8",
    )
    apps = pal.load_desktop_apps([fp_dir])
    by_id = {a["id"]: a for a in apps}
    assert "app:org.remmina.Remmina" in by_id
    assert "@@u" not in by_id["app:org.remmina.Remmina"]["cmd"]
    assert "--file-forwarding" not in by_id["app:org.remmina.Remmina"]["cmd"]
    assert "app:com.moonlight_stream.Moonlight" in by_id
    assert "vnc" in by_id["app:org.remmina.Remmina"]["keywords"].lower()
    assert pal.fuzzy_score("rdp vnc", by_id["app:org.remmina.Remmina"]["title"], by_id["app:org.remmina.Remmina"]["subtitle"], by_id["app:org.remmina.Remmina"]["keywords"]) > 0

    # Headless palette search finds screen sharing, remote desktop, moonlight, remmina, sunshine
    for query, expected_id in (
        ("screen share", "ctrl-remote-fleet"),
        ("share screen", "ctrl-remote-share-view"),
        ("remote desktop", "ctrl-remote-fleet"),
        ("remmina", "ctrl-remote-remmina"),
        ("sunshine", "ctrl-remote-sunshine-toggle"),
        ("moonlight", "ctrl-remote-stream"),
    ):
        hits = {r["id"] for r in pal.headless_search(query)}
        assert expected_id in hits, f"query {query!r} missing {expected_id}; got {hits}"


def test_no_broken_adk_mesh_stream_in_desktop_launchers():
    for fname in (
        "awbeam.desktop",
        "awcast.desktop",
        "aither-remote-desktop.desktop",
        "awnix-remote-share.desktop",
        "awnix-control-center",
        "awnix-palette",
        "awnix-mmo-hotbar",
        "awnix-support-hud",
    ):
        text = (LINUX_DIR / fname).read_text(encoding="utf-8")
        assert "adk mesh stream" not in text, f"{fname} still references broken 'adk mesh stream'"
        assert "/home/wzns" not in text, f"{fname} contains non-portable home path"


def test_awnix_remote_assist_writes_and_clears_support_state_file(tmp_path: Path, monkeypatch):
    rem = _load("awnix_remote_assist_mod", "awnix-remote")
    sf = tmp_path / "support-assist-active.json"
    monkeypatch.setenv("AWNIX_SUPPORT_STATE_FILE", str(sf))
    monkeypatch.setattr(rem, "_notify", lambda *a, **kw: None)
    monkeypatch.setattr(rem, "_detect_mesh_ip", lambda: "100.64.0.3")

    granted = rem.grant_assist(mode="view_only", ttl_seconds=900, ticket_id="Screen help")
    assert granted["ok"] is True
    assert sf.is_file()
    raw = json.loads(sf.read_text(encoding="utf-8"))
    assert raw["active"] is True
    assert raw["role"] == "view"
    assert raw["input_allowed"] is False
    assert raw["host_ip"] == "100.64.0.3"
    assert "100.64.0.3:9449/?assist=" in raw["viewer_url"]

    rem.revoke_assist()
    raw_after = json.loads(sf.read_text(encoding="utf-8"))
    assert raw_after["active"] is False


def test_awnix_remote_forces_xwayland_and_absolute_mouse_before_stream(monkeypatch):
    rem = _load("awnix_remote_xwayland_mod", "awnix-remote")
    monkeypatch.setattr(rem.shutil, "which", lambda _name: None)
    monkeypatch.setattr(rem, "_flatpak_installed", lambda app_id: app_id == "com.moonlight_stream.Moonlight")
    monkeypatch.setattr(rem.Path, "is_file", lambda _self: False)

    cmd = rem.detect_moonlight_cmd()
    assert cmd == [
        "flatpak",
        "run",
        "--nosocket=wayland",
        "--socket=x11",
        "--env=SDL_VIDEODRIVER=x11",
        "--env=QT_QPA_PLATFORM=xcb",
        "com.moonlight_stream.Moonlight",
    ]

    launched: list[tuple[list[str], dict | None]] = []

    def fake_launch(argv, *, extra_env=None):
        launched.append((list(argv), dict(extra_env) if extra_env else None))
        return True

    class _FakeRun:
        returncode = 0
        stdout = "Desktop\nSteam Big Picture\n"

    monkeypatch.setattr(rem, "_resolve_sunshine_target", lambda host="": "100.64.0.8")
    monkeypatch.setattr(rem, "_launch_detached", fake_launch)
    monkeypatch.setattr(rem.subprocess, "run", lambda *a, **kw: _FakeRun())

    rc = rem.cli_connect("100.64.0.8")
    assert rc == 0
    assert len(launched) == 1
    argv, extra_env = launched[0]
    assert "--absolute-mouse" in argv
    assert argv.index("--absolute-mouse") < argv.index("stream")
    assert argv[-3:] == ["stream", "100.64.0.8", "Desktop"]
    assert extra_env == {"SDL_VIDEODRIVER": "x11", "QT_QPA_PLATFORM": "xcb"}


def test_awbeam_hypr_rule_and_stage_exempt_match_xwayland_moonlight_class():
    conf = (LINUX_DIR / "hypr-conf.d" / "85-awbeam.conf").read_text(encoding="utf-8")
    assert "[Mm]oonlight" in conf
    assert "windowrulev2 = tile," in conf
    assert "windowrulev2 = fullscreen," not in conf

    stage_text = (LINUX_DIR / "awnix-stage").read_text(encoding="utf-8")
    assert '"Moonlight"' in stage_text

    hb = _load("awnix_hotbar_migrate_mod", "awnix-mmo-hotbar")
    s1 = {"label": "awbeam", "cmd": "/usr/local/bin/legacy mesh stream connect", "match": "moonlight"}
    s2 = {"label": "awcast", "cmd": "/usr/local/bin/legacy mesh stream connect --webui", "match": "sunshine"}
    assert hb._normalize_slot_cmd(s1) is True
    assert s1["cmd"] == "~/.local/bin/awnix-remote connect"
    assert hb._normalize_slot_cmd(s2) is True
    assert s2["cmd"] == "~/.local/bin/awnix-remote connect --webui"

