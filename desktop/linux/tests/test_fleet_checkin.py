"""Unit tests for pull-based self-checkin & auto-convergence (awnix-fleet-checkin)."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
from typing import Any, Dict, List, Sequence, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
CHECKIN_SCRIPT = LINUX_DIR / "awnix-fleet-checkin"
CHECKIN_SERVICE = LINUX_DIR / "awnix-fleet-checkin.service"
CHECKIN_TIMER = LINUX_DIR / "awnix-fleet-checkin.timer"
CHECKIN_WAKE = LINUX_DIR / "awnix-fleet-checkin-wake.service"


def _load_checkin_module(name: str = "awnix_fleet_checkin_mod"):
    loader = importlib.machinery.SourceFileLoader(name, str(CHECKIN_SCRIPT))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test Bot",
        "GIT_AUTHOR_EMAIL": "bot@aitherium.com",
        "GIT_COMMITTER_NAME": "Test Bot",
        "GIT_COMMITTER_EMAIL": "bot@aitherium.com",
    }
    proc = subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env)
    return proc.stdout.strip()


def _init_mock_ui_repo(tmp_path: Path) -> Tuple[Path, Path]:
    bare = tmp_path / "aitheros-ui.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")

    work = tmp_path / "author"
    subprocess.run(["git", "clone", str(bare), str(work)], check=True, capture_output=True)
    _git(work, "checkout", "-B", "main")

    ld = work / "desktop" / "linux"
    (ld / "aitherone-ui").mkdir(parents=True)
    (ld / "awnix-aitherone-server").write_text("#!/usr/bin/env python3\r\nprint('v1')\r\n", encoding="utf-8")
    (ld / "awnix-aitherone").write_text("#!/usr/bin/env bash\necho launch\n", encoding="utf-8")
    (ld / "awnix-fleet-checkin").write_text("#!/usr/bin/env python3\nprint('checkin v1')\n", encoding="utf-8")
    (ld / "aither-one.service").write_text("[Unit]\nDescription=AitherOne\n", encoding="utf-8")
    (ld / "awnix-fleet-checkin.service").write_text("[Unit]\nDescription=Checkin\n", encoding="utf-8")
    (ld / "awnix-fleet-checkin.timer").write_text("[Timer]\nOnBootSec=45s\n", encoding="utf-8")
    (ld / "awnix-fleet-checkin-wake.service").write_text("[Unit]\nDescription=Wake\n", encoding="utf-8")
    (ld / "aitherone.desktop").write_text("[Desktop Entry]\nName=AitherOne\n", encoding="utf-8")
    (ld / "aitherone-ui" / "one.html").write_text("<html>v1</html>\n", encoding="utf-8")
    (ld / "aitherone-ui" / "one.js").write_text("console.log('v1');\n", encoding="utf-8")

    _git(work, "add", "-A")
    _git(work, "commit", "-m", "initial v1")
    _git(work, "push", "origin", "main")
    return bare, work


def test_pull_converge_idempotent_and_selective_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_converge")
    bare, author = _init_mock_ui_repo(tmp_path)
    fake_home = tmp_path / "home"
    (fake_home / ".aither" / "packs" / "openaw").mkdir(parents=True)
    (fake_home / ".aither" / "packs" / "openaw" / "pack.yaml").write_text("id: openaw\nversion: 0.3.1\n", encoding="utf-8")

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)

    systemctl_calls: List[List[str]] = []
    service_active = {"aither-one.service": False}

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            systemctl_calls.append(list(argv))
            if "is-active" in argv:
                unit = argv[-1]
                return (0, "active", "") if service_active.get(unit) else (3, "inactive", "")
            if "restart" in argv or "enable" in argv:
                if "aither-one.service" in argv:
                    service_active["aither-one.service"] = True
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    heartbeats: List[Dict[str, Any]] = []
    monkeypatch.setenv("AITHER_FLEET_HEARTBEAT_URL", "http://127.0.0.1:9999/hb")

    # 1. First run: clones shallow repo, installs all artifacts LF-normalized, reloads daemon + restarts aither-one
    rc1, rec1 = mod.run_checkin(
        trigger="boot",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (heartbeats.append(r) or True, "http_200"),
    )
    assert rc1 == 0
    assert rec1["status"] == "converged"
    assert len(rec1["changed_files"]) == 10
    assert rec1["openaw_pack"]["version"] == "0.3.1"
    assert "daemon-reload" in rec1["reloaded_units"]
    assert "aither-one.service" in rec1["reloaded_units"]
    assert len(heartbeats) == 1

    # Verify LF normalization & executable bit on bin
    srv_bin = fake_home / ".local" / "bin" / "awnix-aitherone-server"
    assert srv_bin.is_file()
    assert b"\r" not in srv_bin.read_bytes()
    assert (srv_bin.stat().st_mode & 0o111) != 0
    # Verify local checkin receipt written at ~/.aither/state/fleet-checkin.json
    rc_file = fake_home / ".aither" / "state" / "fleet-checkin.json"
    assert rc_file.is_file()
    assert json.loads(rc_file.read_text(encoding="utf-8"))["git_rev"] == rec1["git_rev"]

    # 2. Second run with NO upstream changes: ZERO writes, ZERO restarts!
    systemctl_calls.clear()
    rc2, rec2 = mod.run_checkin(
        trigger="timer",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc2 == 0
    assert rec2["status"] == "up_to_date"
    assert rec2["changed_files"] == []
    assert rec2["unchanged_count"] == 10
    assert rec2["reloaded_units"] == []
    assert not any("restart" in c or "daemon-reload" in c for c in systemctl_calls)

    # 3. Upstream updates ONLY one.js -> ONLY ui/one.js updated & aither-one.service restarted (no daemon-reload!)
    (author / "desktop" / "linux" / "aitherone-ui" / "one.js").write_text("console.log('v2');\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "update one.js v2")
    _git(author, "push", "origin", "main")

    systemctl_calls.clear()
    rc3, rec3 = mod.run_checkin(
        trigger="wake",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc3 == 0
    assert rec3["status"] == "converged"
    assert rec3["changed_files"] == ["ui/one.js"]
    assert rec3["unchanged_count"] == 9
    assert rec3["reloaded_units"] == ["aither-one.service"]
    assert "v2" in (fake_home / ".local" / "share" / "aitherone" / "ui" / "one.js").read_text(encoding="utf-8")


def test_settings_toggle_and_offline_exit_2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_toggle")
    fake_home = tmp_path / "home"
    (fake_home / ".aither").mkdir(parents=True)
    # Disabled via awsettings ~/.aither/settings.json
    (fake_home / ".aither" / "settings.json").write_text(
        json.dumps({"fleet_checkin": {"enabled": False}}),
        encoding="utf-8",
    )
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    rc_dis, rec_dis = mod.run_checkin(trigger="timer", home=fake_home)
    assert rc_dis == 0
    assert rec_dis["status"] == "disabled"

    # Re-enable via local config toggle and test unreachable repo -> exit 2 (offline)
    mod.set_enabled(True, home=fake_home)
    monkeypatch.setenv("AITHER_UI_REPO", str(tmp_path / "does-not-exist.git"))
    rc_off, rec_off = mod.run_checkin(trigger="boot", home=fake_home)
    assert rc_off == mod.EXIT_OFFLINE == 2
    assert rec_off["status"] == "offline"
    assert rec_off["ok"] is False
    saved = json.loads((fake_home / ".aither" / "state" / "fleet-checkin.json").read_text(encoding="utf-8"))
    assert saved["status"] == "offline"


def test_systemd_units_and_portability():
    for f in (CHECKIN_SCRIPT, CHECKIN_SERVICE, CHECKIN_TIMER, CHECKIN_WAKE):
        text = f.read_text(encoding="utf-8")
        assert "/home/wzns/" not in text, f"Hardcoded /home/wzns/ found in {f.name}"
        assert "\r" not in text, f"CRLF found in {f.name}"

    svc = CHECKIN_SERVICE.read_text(encoding="utf-8")
    assert "%h/.local/bin/awnix-fleet-checkin run" in svc
    assert "SuccessExitStatus=2" in svc

    tmr = CHECKIN_TIMER.read_text(encoding="utf-8")
    assert "OnBootSec=45s" in tmr
    assert "OnUnitActiveSec=15min" in tmr
    assert "Persistent=true" in tmr

    wake = CHECKIN_WAKE.read_text(encoding="utf-8")
    assert "%h/.local/bin/awnix-fleet-checkin watch-wake" in wake
    assert "Restart=always" in wake


def test_checkin_converges_fairy_voice_and_hypr_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_fairy_hypr")
    bare, author = _init_mock_ui_repo(tmp_path)
    ld = author / "desktop" / "linux"
    (ld / "awnix-fairy-voice").write_text("#!/usr/bin/env python3\r\nprint('fairy v2')\r\n", encoding="utf-8")
    (ld / "aither-desktop").write_text("#!/usr/bin/env python3\nprint('desktop v2')\n", encoding="utf-8")
    (ld / "awnix-user.conf").write_text("windowrulev2 = workspace special:desk-nudge-muted silent, class:^(Desk)$, title:^(Aither nudge|Aither swarm)$\r\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "add fairy + hypr rules")
    _git(author, "push", "origin", "main")

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "hypr").mkdir(parents=True)
    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)

    restarted: List[str] = []

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            if "is-active" in argv:
                return (0, "active", "")
            if "restart" in argv:
                restarted.append(argv[-1])
            return (0, "", "")
        if argv and argv[0] == "hyprctl":
            restarted.append("hyprctl-reload")
            return (0, "ok", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    rc, rec = mod.run_checkin(
        trigger="manual",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert "bin/awnix-fairy-voice" in rec["changed_files"]
    assert "bin/aither-desktop" in rec["changed_files"]
    assert "hypr/awnix-user.conf" in rec["changed_files"]
    assert "awnix-fairy-voice.service" in rec["reloaded_units"]
    assert "aither-desktop.service" in rec["reloaded_units"]
    assert b"\r" not in (fake_home / ".local" / "bin" / "awnix-fairy-voice").read_bytes()
    assert b"\r" not in (fake_home / ".config" / "hypr" / "awnix-user.conf").read_bytes()


def test_expanded_manifest_covers_linux_scripts_configs_and_units(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_expanded")
    expected_bins = {
        "aither-desktop",
        "awnix-window-strip",
        "awnix-bars-sync",
        "awnix-theme-studio",
        "awnix-theme",
        "awnix-capture",
        "awnix-keyhud",
        "awnix-appify",
        "awnix-manual",
        "awnix-doctor",
        "awnix-install",
        "awnix-dictate",
        "awnix-snapshot",
        "awnix-window-fx",
        "awnix-magnify",
        "awnix-stratagem",
        "awnix-open-browser",
        "awnix-browser-menu",
        "awnix-layout-mode",
        "awnix-gobbonet",
        "awnix-control-center",
        "awnix-shell-mode",
        "awnix-open-app",
        "awnix-mmo-hotbar",
        "awnix-mission-control-server",
        "awnix_sso.py",
        "voice_room/a2a_mesh.py",
        "voice_room/cognitive_console.py",
    }
    assert expected_bins.issubset(set(mod.BIN_FILES))

    for name in mod.BIN_FILES:
        assert (LINUX_DIR / name).is_file(), f"BIN_FILES entry missing in desktop/linux: {name}"
    for name in mod.SYSTEMD_USER_FILES:
        assert (LINUX_DIR / name).is_file(), f"SYSTEMD_USER_FILES entry missing in desktop/linux: {name}"
    for name in mod.WAYBAR_FILES:
        assert (LINUX_DIR / name).is_file(), f"WAYBAR_FILES entry missing in desktop/linux: {name}"
    for name in mod.HYPR_USER_FILES:
        assert (LINUX_DIR / name).is_file(), f"HYPR_USER_FILES entry missing in desktop/linux: {name}"

    fake_home = tmp_path / "home"
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    rc, rec = mod.run_checkin(
        trigger="manual",
        source_dir=LINUX_DIR.parent.parent,
        home=fake_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "")
        if argv and argv[0] in ("systemctl", "hyprctl")
        else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert rec["status"] == "converged"
    assert "bin/awnix-window-strip" in rec["changed_files"]
    assert "bin/voice_room/a2a_mesh.py" in rec["changed_files"]
    assert "waybar/waybar-unified.jsonc" in rec["changed_files"]
    assert "waybar/waybar-unified.css" in rec["changed_files"]
    assert "waybar/waybar-taskbar.jsonc" in rec["changed_files"]
    assert "hypr-conf.d/60-awnix-wave12.conf" in rec["changed_files"]
    assert "environment.d/60-awnix.conf" in rec["changed_files"]
    assert "tokens/themes_12.json" in rec["changed_files"]
    assert (fake_home / ".local" / "bin" / "voice_room" / "a2a_mesh.py").is_file()
    assert (fake_home / ".config" / "waybar" / "waybar-unified.jsonc").is_file()
    assert (fake_home / ".config" / "hypr" / "conf.d" / "60-awnix-wave12.conf").is_file()
    assert (fake_home / ".config" / "environment.d" / "60-awnix.conf").is_file()
    assert (fake_home / ".config" / "awnix" / "tokens" / "themes_12.json").is_file()


def test_preserve_top_bar_single_zen_mode_and_lf_normalization(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_zen_preserve")
    bare, author = _init_mock_ui_repo(tmp_path)
    ld = author / "desktop" / "linux"
    (ld / "hypr-conf.d").mkdir()
    (ld / "environment.d").mkdir()
    (ld / "tokens").mkdir()

    (ld / "waybar.jsonc").write_bytes(b'{\r\n  "height": 30,\r\n  "modules-left": ["custom/menu"]\r\n}\r\n')
    (ld / "waybar-unified.jsonc").write_bytes(b'{\r\n  "height": 32,\r\n  "modules-left": ["custom/menu"]\r\n}\r\n')
    (ld / "waybar-unified.css").write_bytes(b"window#waybar {\r\n  min-height: 32px;\r\n}\r\n")
    (ld / "waybar-taskbar.jsonc").write_bytes(b'{\r\n  "height": 28\r\n}\r\n')
    (ld / "awnix-window-strip").write_bytes(b"#!/usr/bin/env python3\r\nprint('strip')\r\n")
    (ld / "hypr-conf.d" / "60-awnix-wave12.conf").write_bytes(b"bind = SUPER, K, exec, $HOME/.local/bin/awnix-keyhud\r\n")
    (ld / "environment.d" / "60-awnix.conf").write_bytes(b"PATH=$HOME/.local/bin:/usr/bin\r\n")
    (ld / "tokens" / "themes_12.json").write_bytes(b'{"themes": []}\r\n')
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "add waybar and crlf configs")
    _git(author, "push", "origin", "main")

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "waybar").mkdir(parents=True)
    desktop_cfg = fake_home / ".config" / "awnix" / "desktop.json"
    desktop_cfg.write_text(
        json.dumps({"top_bar_mode": "single", "layout_mode": "zen", "theme": "aitherium-obsidian"}),
        encoding="utf-8",
    )
    live_cfg = fake_home / ".config" / "waybar" / "config.jsonc"
    live_cfg.write_text(json.dumps({"height": 32, "unified": True}), encoding="utf-8")

    restarted: List[str] = []

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            if "is-active" in argv:
                return (0, "active", "")
            if "restart" in argv:
                restarted.append(argv[-1])
            return (0, "", "")
        if argv and argv[0] == "hyprctl":
            restarted.append("hyprctl-reload")
            return (0, "ok", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.setenv("HYPRLAND_INSTANCE_SIGNATURE", "test-sig")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd in ("systemctl", "hyprctl") else None)

    rc, rec = mod.run_checkin(
        trigger="manual",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert rec["preserve_top_bar_single"] is True
    assert rec["layout_mode"] == "zen"

    # Critical Invariant 1: config.jsonc & desktop.json layout_mode/top_bar_mode untouched
    assert json.loads(live_cfg.read_text(encoding="utf-8")) == {"height": 32, "unified": True}
    desk_after = json.loads(desktop_cfg.read_text(encoding="utf-8"))
    assert desk_after["top_bar_mode"] == "single"
    assert desk_after["layout_mode"] == "zen"

    # Taskbar Row 2 must NOT be restarted while top_bar_mode == "single" / Zen Mode
    assert "awnix-taskbar-top.service" not in restarted
    assert "awnix-waybar-top.service" in restarted
    assert "hyprctl-reload" in restarted

    # All CRLF payloads normalized to pure LF
    for rel_path in (
        Path(".config/waybar/waybar.jsonc"),
        Path(".config/waybar/waybar-unified.jsonc"),
        Path(".config/waybar/waybar-unified.css"),
        Path(".config/waybar/waybar-taskbar.jsonc"),
        Path(".local/bin/awnix-window-strip"),
        Path(".config/hypr/conf.d/60-awnix-wave12.conf"),
        Path(".config/environment.d/60-awnix.conf"),
        Path(".config/awnix/tokens/themes_12.json"),
    ):
        data = (fake_home / rel_path).read_bytes()
        assert b"\r" not in data, f"CR byte leaked into {rel_path}"

    # Dual + command mode DOES restart active awnix-taskbar-top.service when waybar-taskbar changes
    desktop_cfg.write_text(json.dumps({"top_bar_mode": "dual", "layout_mode": "command"}), encoding="utf-8")
    (ld / "waybar-taskbar.jsonc").write_bytes(b'{\r\n  "height": 29\r\n}\r\n')
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "update taskbar")
    _git(author, "push", "origin", "main")
    restarted.clear()
    rc2, rec2 = mod.run_checkin(
        trigger="manual",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc2 == 0
    assert rec2["preserve_top_bar_single"] is False
    assert "awnix-taskbar-top.service" in restarted


def test_ring_branch_alignment_and_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_ring_branch")
    fake_home = tmp_path / "home"
    rings_file = tmp_path / "rings.yaml"
    rings_file.write_text(
        "\n".join(
            [
                "schema_version: 3",
                "device_rings:",
                "  lanes:",
                "    dev:",
                '      ui_branch: "develop"',
                "    staging:",
                '      ui_branch: "main"',
                "    prod:",
                '      ui_branch: "release"',
                "  devices:",
                "    awnix0:",
                '      hostname: "awnix0"',
                '      ring: "staging"',
                '      ui_branch: "main"',
                "    awnix-garg:",
                '      hostname: "awnix-garg"',
                '      ring: "dev"',
                '      ui_branch: "develop"',
                "    garg-jason:",
                '      hostname: "garg-jason"',
                '      ring: "prod"',
                '      ui_branch: "release"',
                "",
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.delenv("AITHER_UI_BRANCH", raising=False)
    monkeypatch.delenv("AITHER_FLEET_RING", raising=False)
    monkeypatch.setenv("AITHER_RINGS_CONFIG", str(rings_file))

    cfg_dev = mod.load_config(home=fake_home, hostname="awnix-garg", rings_config=rings_file)
    assert cfg_dev["ring"] == "dev"
    assert cfg_dev["branch"] == "develop"

    cfg_stg = mod.load_config(home=fake_home, hostname="awnix0", rings_config=rings_file)
    assert cfg_stg["ring"] == "staging"
    assert cfg_stg["branch"] == "main"

    cfg_prod = mod.load_config(home=fake_home, hostname="garg-jason", rings_config=rings_file)
    assert cfg_prod["ring"] == "prod"
    assert cfg_prod["branch"] == "release"

    # Explicit ring in config resolves develop without requiring rings.yaml
    monkeypatch.delenv("AITHER_RINGS_CONFIG", raising=False)
    (fake_home / ".config" / "awnix").mkdir(parents=True, exist_ok=True)
    (fake_home / ".config" / "awnix" / "fleet-checkin.json").write_text(
        json.dumps({"ring": "dev"}),
        encoding="utf-8",
    )
    cfg_ring_only = mod.load_config(home=fake_home, hostname="unknown-laptop")
    assert cfg_ring_only["ring"] == "dev"
    assert cfg_ring_only["branch"] == "develop"

    # End-to-end checkin on ring=dev pulls from `develop` branch rather than `main`
    bare, author = _init_mock_ui_repo(tmp_path)
    _git(author, "checkout", "-b", "develop")
    (author / "desktop" / "linux" / "awnix-aitherone").write_text("#!/usr/bin/env bash\necho develop-branch\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "develop branch change")
    _git(author, "push", "origin", "develop")

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    rc, rec = mod.run_checkin(
        trigger="boot",
        home=fake_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "")
        if argv and argv[0] in ("systemctl", "hyprctl")
        else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert rec["ring"] == "dev"
    assert rec["branch"] == "develop"
    assert "develop-branch" in (fake_home / ".local" / "bin" / "awnix-aitherone").read_text(encoding="utf-8")


def test_desktop_units_use_killmode_process_and_detach_chromium():
    # Every desktop bar/launcher unit must use KillMode=process so restarts NEVER kill user apps
    for unit_name in (
        "aither-desktop.service",
        "awnix-right-handle.service",
        "awnix-palette.service",
        "awnix-radial.service",
        "awnix-control-center.service",
        "awnix-waybar-top.service",
        "awnix-taskbar-top.service",
        "awnix-gestures.service",
    ):
        txt = (LINUX_DIR / unit_name).read_text(encoding="utf-8")
        assert "KillMode=process" in txt, f"{unit_name} missing KillMode=process"

    assert "systemd-run" in (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert "systemd-run" in (LINUX_DIR / "awnix-open-browser").read_text(encoding="utf-8")
    assert "systemd-run" in (LINUX_DIR / "awnix-open-app").read_text(encoding="utf-8")


def test_fleet_checkin_removes_stale_awconnect_env_shadowing_60_awnix(tmp_path: Path):
    mod = _load_checkin_module("awnix_fleet_checkin_env_cleanup")
    fake_home = tmp_path / "home"
    env_dir = fake_home / ".config" / "environment.d"
    env_dir.mkdir(parents=True)
    stale = env_dir / "awconnect.conf"
    stale.write_text("CHROMIUM_USER_FLAGS=--enable-features=WaylandLinuxDrmSyncobj\n", encoding="utf-8")

    cmds: list[list[str]] = []
    rc, rec = mod.run_checkin(
        trigger="manual",
        source_dir=LINUX_DIR.parent.parent,
        home=fake_home,
        run_cmd=lambda argv, timeout=45, env=None: (cmds.append(list(argv)) or (0, "", "")),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert not stale.exists()
    assert (env_dir / "60-awnix.conf").is_file()
    assert "environment.d/awconnect.conf(removed)" in rec["changed_files"]
    assert any(c[:3] == ["systemctl", "--user", "set-environment"] and "WaylandLinuxDrmSyncobj" in c[3] for c in cmds)


def test_aither_tui_and_wesyn_pack_converge_and_garg_tenant_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("awnix_fleet_checkin_aither_tui")
    fake_home = tmp_path / "home"
    rc, rec = mod.run_checkin(
        trigger="manual",
        source_dir=LINUX_DIR.parent.parent,
        home=fake_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", ""),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    tui_bin = fake_home / ".local" / "bin" / "aither-tui"
    tui_desktop = fake_home / ".local" / "share" / "applications" / "aither-tui.desktop"
    wesyn_tools = fake_home / ".aither" / "packs" / "wesyn" / "tools.py"
    wesyn_manifest = fake_home / ".aither" / "packs" / "wesyn" / ".toolpack.yaml"
    assert tui_bin.is_file()
    assert (tui_bin.stat().st_mode & 0o111) != 0
    assert b"\r" not in tui_bin.read_bytes()
    assert "/home/wzns/" not in tui_bin.read_text(encoding="utf-8")
    assert tui_desktop.is_file()
    assert b"\r" not in tui_desktop.read_bytes()
    assert wesyn_tools.is_file()
    assert wesyn_manifest.is_file()
    assert "bin/aither-tui" in rec["changed_files"]
    assert "packs/wesyn/tools.py" in rec["changed_files"]

    # Verify GargBot (tnt_garg / garg-jason) tenant auto-detection & zero Dark Matters / zero leaked creds
    loader = importlib.machinery.SourceFileLoader("aither_tui_mod", str(tui_bin))
    spec = importlib.util.spec_from_loader("aither_tui_mod", loader)
    assert spec is not None
    tui_mod = importlib.util.module_from_spec(spec)
    loader.exec_module(tui_mod)

    garg_home = tmp_path / "garg_home"
    (garg_home / ".aither").mkdir(parents=True)
    (garg_home / ".aither" / "workspace.json").write_text(
        json.dumps({"tenant_id": "tnt_garg", "slug": "garg", "brand": "GargBot"}),
        encoding="utf-8",
    )
    monkeypatch.delenv("WESYN_TENANT", raising=False)
    tinfo = tui_mod.detect_tenant(garg_home)
    assert tinfo["tenant_id"] == "tnt_garg"
    assert tinfo["skin"] == "garg"
    assert tinfo["is_garg"] is True
    assert "wesyn" in tinfo["plugins"] and "aitheros" in tinfo["plugins"]

    cfg_path = tui_mod.ensure_config(
        home=garg_home,
        tenant=tinfo,
        endpoint={
            "label": "Local AitherZeal (Laptop)",
            "base_url": "http://127.0.0.1:10000/v1",
            "root_url": "http://127.0.0.1:10000",
            "model": "aitherzeal-35b-5070",
            "ssl_verify": True,
            "live": True,
        },
        reset=True,
    )
    cfg_text = cfg_path.read_text(encoding="utf-8")
    assert 'skin: "garg"' in cfg_text
    assert "- wesyn" in cfg_text
    assert "- aitheros" in cfg_text
    assert "dark matter" not in cfg_text.lower()
    assert "/home/wzns/" not in cfg_text


def test_waybar_jsonc_syncs_config_jsonc_in_dual_mode_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_waybar_config_sync")
    bare, author = _init_mock_ui_repo(tmp_path)
    ld = author / "desktop" / "linux"
    waybar_payload = b'{\r\n  "height": 30,\r\n  "modules-right": ["custom/vision", "custom/voice"]\r\n}\r\n'
    (ld / "waybar.jsonc").write_bytes(waybar_payload)
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "add unified mic and vision waybar.jsonc")
    _git(author, "push", "origin", "main")

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "waybar").mkdir(parents=True)
    desktop_cfg = fake_home / ".config" / "awnix" / "desktop.json"
    desktop_cfg.write_text(json.dumps({"top_bar_mode": "dual", "layout_mode": "command"}), encoding="utf-8")
    live_cfg = fake_home / ".config" / "waybar" / "config.jsonc"
    live_cfg.write_text('{"height": 30, "modules-right": ["custom/legacy"]}\n', encoding="utf-8")

    restarted: List[str] = []

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            if "is-active" in argv:
                return (0, "active", "")
            if "restart" in argv:
                restarted.append(argv[-1])
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd == "systemctl" else None)

    # 1. Dual-bar mode: syncs BOTH waybar.jsonc and config.jsonc (pure LF) and restarts awnix-waybar-top.service
    rc1, rec1 = mod.run_checkin(
        trigger="manual",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc1 == 0
    assert "waybar/waybar.jsonc" in rec1["changed_files"]
    assert "waybar/config.jsonc" in rec1["changed_files"]
    assert "awnix-waybar-top.service" in restarted
    expected_lf = waybar_payload.replace(b"\r\n", b"\n")
    assert (fake_home / ".config" / "waybar" / "waybar.jsonc").read_bytes() == expected_lf
    assert live_cfg.read_bytes() == expected_lf

    # 2. Idempotent when already converged
    restarted.clear()
    rc2, rec2 = mod.run_checkin(
        trigger="timer",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc2 == 0
    assert rec2["status"] == "up_to_date"
    assert restarted == []

    # 3. Stale config.jsonc alone still converges and restarts awnix-waybar-top.service
    live_cfg.write_text('{"height": 30, "modules-right": ["stale"]}\n', encoding="utf-8")
    restarted.clear()
    rc3, rec3 = mod.run_checkin(
        trigger="wake",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc3 == 0
    assert rec3["changed_files"] == ["waybar/config.jsonc"]
    assert "awnix-waybar-top.service" in restarted
    assert live_cfg.read_bytes() == expected_lf

    # 4. Single-bar mode must NOT overwrite config.jsonc
    desktop_cfg.write_text(json.dumps({"top_bar_mode": "single", "layout_mode": "zen"}), encoding="utf-8")
    single_cfg = '{"height": 32, "unified": true}\n'
    live_cfg.write_text(single_cfg, encoding="utf-8")
    restarted.clear()
    rc4, rec4 = mod.run_checkin(
        trigger="manual",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc4 == 0
    assert "waybar/config.jsonc" not in rec4["changed_files"]
    assert live_cfg.read_text(encoding="utf-8") == single_cfg







def test_single_bar_legacy_config_migrates_to_omni_pills(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_single_omni_migrate")
    bare, author = _init_mock_ui_repo(tmp_path)
    ld = author / "desktop" / "linux"
    unified_doc = {
        "height": 32,
        "modules-right": ["custom/layout", "custom/trio", "custom/sysops", "custom/device", "custom/inbox", "tray"],
        "custom/trio": {"exec": "$HOME/.local/bin/awnix-shell-mode trio-pill", "return-type": "json"},
        "custom/sysops": {"exec": "$HOME/.local/bin/awnix-shell-mode sysops-pill", "return-type": "json"},
        "custom/device": {"exec": "$HOME/.local/bin/awnix-shell-mode device-pill", "return-type": "json"},
    }
    (ld / "waybar-unified.jsonc").write_text(json.dumps(unified_doc, indent=2) + "\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "add omni pills to waybar-unified.jsonc")
    _git(author, "push", "origin", "main")

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "waybar").mkdir(parents=True)
    (fake_home / ".config" / "awnix" / "desktop.json").write_text(
        json.dumps({"top_bar_mode": "single", "layout_mode": "command"}), encoding="utf-8"
    )
    live_cfg = fake_home / ".config" / "waybar" / "config.jsonc"
    live_cfg.write_text(json.dumps({
        "height": 32,
        "custom_user_key": "keep_me",
        "modules-right": ["custom/layout", "custom/vision", "custom/voice", "pulseaudio", "custom/posture", "battery", "custom/inbox", "tray"],
    }), encoding="utf-8")

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None)

    rc, rec = mod.run_checkin(trigger="manual", home=fake_home, heartbeat_fn=lambda u, r, t: (True, "http_200"))
    assert rc == 0
    migrated = json.loads(live_cfg.read_text(encoding="utf-8"))
    assert migrated["custom_user_key"] == "keep_me"
    assert migrated["modules-right"] == ["custom/layout", "custom/trio", "custom/sysops", "custom/device", "custom/inbox", "tray"]
    assert "custom/trio" in migrated and "custom/sysops" in migrated and "custom/device" in migrated


def test_checkin_converges_voice_remote_and_mesh_pill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_voice_remote_mesh_pill")
    assert "awnix-voice-remote" in mod.BIN_FILES
    assert "awnix-mesh-pill" in mod.BIN_FILES

    bare, author = _init_mock_ui_repo(tmp_path)
    ld = author / "desktop" / "linux"
    (ld / "awnix-voice-remote").write_text("#!/usr/bin/env python3\nprint('vr')\n", encoding="utf-8")
    (ld / "awnix-mesh-pill").write_text("#!/usr/bin/env python3\nprint('{\"text\":\"\",\"class\":\"idle\"}')\n", encoding="utf-8")
    unified_doc = {
        "height": 32,
        "modules-right": ["custom/layout", "custom/recording", "custom/mesh-pill", "custom/trio", "custom/sysops", "custom/device", "custom/inbox", "tray"],
        "custom/mesh-pill": {
            "exec": "$HOME/.local/bin/awnix-mesh-pill",
            "return-type": "json",
            "interval": 3,
            "signal": 9,
            "on-click": "$HOME/.local/bin/awnix-mesh-pill --open",
        },
    }
    (ld / "waybar-unified.jsonc").write_text(json.dumps(unified_doc, indent=2) + "\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "add awnix-voice-remote and custom/mesh-pill")
    _git(author, "push", "origin", "main")

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "waybar").mkdir(parents=True)
    (fake_home / ".config" / "awnix" / "desktop.json").write_text(
        json.dumps({"top_bar_mode": "single", "layout_mode": "command"}), encoding="utf-8"
    )
    live_cfg = fake_home / ".config" / "waybar" / "config.jsonc"
    live_cfg.write_text(json.dumps({
        "height": 32,
        "modules-right": ["custom/layout", "custom/recording", "custom/trio", "custom/sysops", "custom/device", "custom/inbox", "tray"],
    }), encoding="utf-8")

    restarted: List[str] = []

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            if "is-active" in argv:
                return (0, "active", "")
            if "restart" in argv:
                restarted.append(argv[-1])
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd == "systemctl" else None)

    rc, rec = mod.run_checkin(
        trigger="manual",
        home=fake_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert "bin/awnix-voice-remote" in rec["changed_files"]
    assert "bin/awnix-mesh-pill" in rec["changed_files"]
    assert "awnix-voice-remote.service" in restarted
    assert "awnix-waybar-top.service" in restarted
    assert (fake_home / ".local" / "bin" / "awnix-voice-remote").is_file()
    assert (fake_home / ".local" / "bin" / "awnix-mesh-pill").is_file()
    migrated = json.loads(live_cfg.read_text(encoding="utf-8"))
    assert "custom/mesh-pill" in migrated["modules-right"]
    assert "custom/mesh-pill" in migrated

