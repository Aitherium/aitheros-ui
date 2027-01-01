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
    # Isolate from host-installed `agy` binary so changed_files count matches CI runners regardless of host PATH.
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))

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
    assert len(rec1["changed_files"]) == 11
    assert "mimeapps.list" in rec1["changed_files"]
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
    # Isolate from host-installed `agy` binary so changed_files count matches CI runners regardless of host PATH.
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))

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
    ):
        txt = (LINUX_DIR / unit_name).read_text(encoding="utf-8")
        assert "KillMode=process" in txt, f"{unit_name} missing KillMode=process"
    # awnix-gestures intentionally uses KillMode=control-group to clean up its libinput child
    assert "KillMode=control-group" in (LINUX_DIR / "awnix-gestures.service").read_text(encoding="utf-8")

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
    assert tinfo["is_custom_tenant"] is True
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
    # Isolate from host-installed `agy` binary so changed_files count matches CI runners regardless of host PATH.
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))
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
    # Isolate from host-installed `agy` binary so changed_files count matches CI runners regardless of host PATH.
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None)

    rc, rec = mod.run_checkin(trigger="manual", home=fake_home, heartbeat_fn=lambda u, r, t: (True, "http_200"))
    assert rc == 0
    migrated = json.loads(live_cfg.read_text(encoding="utf-8"))
    assert migrated["custom_user_key"] == "keep_me"
    assert migrated["modules-right"] == ["custom/layout", "custom/trio", "custom/sysops", "custom/device", "custom/inbox", "tray"]
    assert "custom/trio" in migrated and "custom/sysops" in migrated and "custom/device" in migrated


def _seed_mock_monorepo(base: Path) -> Path:
    (base / "AitherOS" / "config").mkdir(parents=True, exist_ok=True)
    (base / "packs" / "garg.certtracker").mkdir(parents=True, exist_ok=True)
    (base / "packs" / "garg.certtracker" / ".toolpack.yaml").write_text("id: garg.certtracker\nversion: 0.1.0\n", encoding="utf-8")
    (base / "packs" / "garg.certtracker" / "tools.py").write_bytes(b"CERT = 1\r\n")
    (base / "packs" / "aitherium-workspace").mkdir(parents=True, exist_ok=True)
    (base / "packs" / "aitherium-workspace" / "pack.yaml").write_text("id: aitherium-workspace\nversion: 0.1.0\n", encoding="utf-8")
    (base / "packs" / "aitherium-workspace" / "__init__.py").write_text("WS = 1\n", encoding="utf-8")

    skills = base / "AitherOS" / "assets" / "skills"
    (skills / "codegraph").mkdir(parents=True, exist_ok=True)
    (skills / "codegraph" / "SKILL.md").write_bytes(b"# Codegraph\r\n")
    (skills / "context-engineering.skill.md").write_bytes(b"# Context\r\n")
    (skills / "content-pipeline.skill.md").write_bytes(b"# Pipeline\r\n")

    (base / "AitherOS" / "config" / "rings.yaml").write_text(
        "\n".join(
            [
                "schema_version: 3",
                "device_rings:",
                "  lanes:",
                "    dev:",
                '      ui_branch: "develop"',
                '      oci_lane: "ghcr.io/aitherium/awnix:dev"',
                '      bootc_image: "ghcr.io/aitherium/awnix:dev"',
                '      default_tenant: "aitherium"',
                "      auto_converge: true",
                "      approval_required: false",
                "      awzeal:",
                '        serve_script: "AitherOS/dev/benchmarks/awzeal_unified/engine/awzeal_qwen4_v2_serve.py"',
                '        model_file: "AitherZeal-35B-Engineer-v1-Mixed-body.gguf"',
                "    prod:",
                '      ui_branch: "release"',
                '      oci_lane: "ghcr.io/aitherium/awnix:prod"',
                '      bootc_image: "ghcr.io/aitherium/awnix:prod"',
                '      default_tenant: "garg"',
                "      auto_converge: false",
                "      approval_required: true",
                "  devices:",
                "    dgx-spark:",
                '      hostname: "dgx-spark"',
                '      ring: "dev"',
                '      tenant: "aitherium"',
                "      awzeal_enabled: true",
                "      awzeal_port: 8124",
                "      auto_converge: true",
                "      approval_required: false",
                "    laptop-dgg:",
                '      hostname: "laptop-dgg"',
                '      ring: "dev"',
                '      tenant: "dgg"',
                "      awzeal_enabled: false",
                "      auto_converge: true",
                "      approval_required: false",
                "    garg-jason:",
                '      hostname: "garg-jason"',
                '      ring: "prod"',
                '      tenant: "garg"',
                "      approval_required: true",
                "      awzeal_enabled: false",
                "",
            ]
        ),
        encoding="utf-8",
    )
    (base / "AitherOS" / "config" / "tenant_packs.yaml").write_text(
        "\n".join(
            [
                "version: 1",
                "defaults:",
                '  packs_source_subdir: "packs"',
                '  skills_source_subdir: "AitherOS/assets/skills"',
                "tenants:",
                "  aitherium:",
                '    tenant_id: "tnt_aitherium"',
                '    portal_host: "aitherium.com"',
                '    api_host: "api.aitherium.com"',
                '    default_ring: "dev"',
                "    packs:",
                "      - aitherium-workspace",
                "    skills:",
                "      - codegraph",
                "      - context-engineering.skill.md",
                "  garg:",
                '    tenant_id: "tnt_garg"',
                '    portal_host: "garg.aitherium.com"',
                '    api_host: "garg-api.aitherium.com"',
                '    default_ring: "prod"',
                "    packs:",
                "      - garg.certtracker",
                "    skills:",
                "      - context-engineering.skill.md",
                "  dgg:",
                '    tenant_id: "tnt_dgg"',
                '    portal_host: "dgg.aitherium.com"',
                '    api_host: "dgg-api.aitherium.com"',
                '    default_ring: "dev"',
                "    packs:",
                "      - aitherium-workspace",
                "    skills:",
                "      - content-pipeline.skill.md",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return base


def test_prod_approval_gate_and_monorepo_tenant_convergence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_r2_prod_mono")
    bare, author = _init_mock_ui_repo(tmp_path)
    _git(author, "checkout", "-b", "release")
    (author / "desktop" / "linux" / "awnix-aitherone").write_text("#!/usr/bin/env bash\necho prod-rel\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "release branch")
    _git(author, "push", "origin", "release")

    _git(author, "checkout", "-b", "develop")
    (author / "desktop" / "linux" / "awnix-aitherone").write_text("#!/usr/bin/env bash\necho dev-rel\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "develop branch")
    _git(author, "push", "origin", "develop")

    mono = _seed_mock_monorepo(tmp_path / "mono")
    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.delenv("AITHER_UI_BRANCH", raising=False)
    monkeypatch.delenv("AITHER_FLEET_RING", raising=False)
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.delenv("AITHER_FLEET_APPROVE", raising=False)

    # 1. garg-jason (prod / tnt_garg via desk-tenant.json) MUST refuse unapproved mutation
    monkeypatch.setattr(mod.socket, "gethostname", lambda: "garg-jason")
    garg_home = tmp_path / "garg_home"
    (garg_home / ".aither").mkdir(parents=True)
    (garg_home / ".aither" / "desk-tenant.json").write_text(
        json.dumps({"tenant_id": "tnt_garg", "host": "garg.aitherium.com", "ring": "prod"}),
        encoding="utf-8",
    )
    rc_gate, rec_gate = mod.run_checkin(
        trigger="timer",
        monorepo_dir=mono,
        home=garg_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "") if argv and argv[0] in ("systemctl", "hyprctl") else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_gate == 0
    assert rec_gate["status"] == "approval_required"
    assert rec_gate["approval_required"] is True
    assert rec_gate["tenant_id"] == "tnt_garg"
    assert rec_gate["ring"] == "prod"
    assert rec_gate["branch"] == "release"
    assert rec_gate["awzeal"]["status"] == "not_applicable"
    assert not (garg_home / ".local" / "bin" / "awnix-aitherone").exists()
    assert not (garg_home / ".aither" / "packs" / "garg.certtracker").exists()

    # 2. With approve=True, prod converges release UI + ONLY garg packs/skills
    rc_ok, rec_ok = mod.run_checkin(
        trigger="manual",
        approve=True,
        monorepo_dir=mono,
        home=garg_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "") if argv and argv[0] in ("systemctl", "hyprctl") else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_ok == 0
    assert rec_ok["status"] == "converged"
    assert "prod-rel" in (garg_home / ".local" / "bin" / "awnix-aitherone").read_text(encoding="utf-8")
    assert (garg_home / ".aither" / "packs" / "garg.certtracker" / "tools.py").is_file()
    assert b"\r" not in (garg_home / ".aither" / "packs" / "garg.certtracker" / "tools.py").read_bytes()
    assert not (garg_home / ".aither" / "packs" / "aitherium-workspace").exists()
    assert (garg_home / ".aither" / "skills" / "context-engineering.skill.md").is_file()
    assert not (garg_home / ".aither" / "skills" / "content-pipeline.skill.md").exists()
    assert (garg_home / ".config" / "awnix" / "rings.yaml").is_file()
    assert (garg_home / ".config" / "awnix" / "tenant_packs.yaml").is_file()

    # 3. dgg tenant on dev converges ONLY dgg packs/skills (and directory skill for aitherium)
    monkeypatch.setattr(mod.socket, "gethostname", lambda: "laptop-dgg")
    dgg_home = tmp_path / "dgg_home"
    (dgg_home / ".aither").mkdir(parents=True)
    (dgg_home / ".aither" / "desk-tenant.json").write_text(
        json.dumps({"tenant_id": "tnt_dgg", "host": "dgg.aitherium.com", "ring": "dev"}),
        encoding="utf-8",
    )
    rc_dgg, rec_dgg = mod.run_checkin(
        trigger="boot",
        monorepo_dir=mono,
        home=dgg_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "") if argv and argv[0] in ("systemctl", "hyprctl") else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_dgg == 0
    assert rec_dgg["packs"]["synced"] == ["aitherium-workspace"]
    assert not (dgg_home / ".aither" / "packs" / "garg.certtracker").exists()
    assert (dgg_home / ".aither" / "skills" / "content-pipeline.skill.md").is_file()
    assert rec_dgg["awzeal"]["status"] == "not_applicable"

    # 4. Absent desk-tenant.json defaults cleanly to aitherium & syncs directory skill codegraph/SKILL.md
    monkeypatch.setattr(mod.socket, "gethostname", lambda: "unknown-laptop")
    aith_home = tmp_path / "aith_home"
    monkeypatch.setenv("AITHER_FLEET_RING", "dev")
    rc_aith, rec_aith = mod.run_checkin(
        trigger="boot",
        monorepo_dir=mono,
        home=aith_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "") if argv and argv[0] in ("systemctl", "hyprctl") else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_aith == 0
    assert rec_aith["tenant_id"] == "tnt_aitherium"
    assert (aith_home / ".aither" / "skills" / "codegraph" / "SKILL.md").is_file()


def test_remote_https_pack_fetch_auth_degradation_and_tar_safety(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import hashlib
    import io
    import tarfile
    import urllib.error

    mod = _load_checkin_module("fc_r2_http")
    bare, _ = _init_mock_ui_repo(tmp_path)
    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    # Isolate from host-installed `agy` binary so changed_files count matches CI runners regardless of host PATH.
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))
    monkeypatch.delenv("AITHER_API_TOKEN", raising=False)

    # 1. Missing auth.json degrades packs cleanly to degraded_no_auth while UI still converges!
    remote_home = tmp_path / "remote_home"
    (remote_home / ".aither").mkdir(parents=True)
    (remote_home / ".aither" / "desk-tenant.json").write_text(
        json.dumps({"tenant_id": "tnt_dgg", "api_host": "dgg-api.aitherium.com"}),
        encoding="utf-8",
    )
    rc_noauth, rec_noauth = mod.run_checkin(
        trigger="timer",
        home=remote_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "") if argv and argv[0] in ("systemctl", "hyprctl") else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_noauth == 0
    assert rec_noauth["ok"] is True
    assert rec_noauth["packs"]["status"] == "degraded_no_auth"
    assert (remote_home / ".local" / "bin" / "awnix-aitherone").is_file()

    # 2. Authenticated HTTPS fetch downloads & extracts packs + dir skills with SHA-256 verification
    def _make_tar_gz(files: Dict[str, bytes]) -> bytes:
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for name, content in files.items():
                info = tarfile.TarInfo(name=name)
                info.size = len(content)
                tf.addfile(info, io.BytesIO(content))
        return buf.getvalue()

    pack_tar = _make_tar_gz({"aitherium-workspace-1.0.0/pack.yaml": b"id: aitherium-workspace\r\n"})
    skill_tar = _make_tar_gz({"skill-codegraph-1.0.0/codegraph/SKILL.md": b"# Codegraph\r\n"})

    class _FakeResp:
        def __init__(self, status: int, body: bytes, headers: Dict[str, str]):
            self.status = status
            self._body = body
            self.headers = headers

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    seen_auth: List[str] = []

    def fake_opener(req, timeout):
        seen_auth.append(req.headers.get("Authorization", ""))
        url = req.full_url
        if url.endswith("/v1/packs/tenant-entitlements"):
            body = json.dumps({"tenant": "dgg", "tenant_id": "tnt_dgg", "packs": ["aitherium-workspace"], "skills": ["codegraph"]}).encode()
            return _FakeResp(200, body, {})
        if url.endswith("/v1/packs/download/aitherium-workspace"):
            return _FakeResp(200, pack_tar, {"X-Pack-SHA256": hashlib.sha256(pack_tar).hexdigest()})
        if url.endswith("/v1/packs/skills/download/codegraph"):
            return _FakeResp(200, skill_tar, {"X-Pack-SHA256": hashlib.sha256(skill_tar).hexdigest()})
        raise AssertionError(f"unexpected url: {url}")

    (remote_home / ".aither" / "auth.json").write_text(json.dumps({"access_token": "jwt-secret-123"}), encoding="utf-8")
    rc_http, rec_http = mod.run_checkin(
        trigger="timer",
        home=remote_home,
        http_opener=fake_opener,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "") if argv and argv[0] in ("systemctl", "hyprctl") else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_http == 0
    assert all(h == "Bearer jwt-secret-123" for h in seen_auth)
    assert rec_http["packs"]["synced"] == ["aitherium-workspace"]
    assert rec_http["skills"]["synced"] == ["codegraph"]
    assert (remote_home / ".aither" / "packs" / "aitherium-workspace" / "pack.yaml").read_bytes() == b"id: aitherium-workspace\n"
    assert (remote_home / ".aither" / "skills" / "codegraph" / "SKILL.md").read_bytes() == b"# Codegraph\n"

    # 3. Offline API still succeeds UI sync with packs.status == "offline"
    def offline_opener(req, timeout):
        raise urllib.error.URLError("dns offline")

    rc_offapi, rec_offapi = mod.run_checkin(
        trigger="timer",
        home=remote_home,
        http_opener=offline_opener,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "") if argv and argv[0] in ("systemctl", "hyprctl") else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_offapi == 0
    assert rec_offapi["packs"]["status"] == "offline"

    # 4. Unsafe tarballs (path traversal & symlink) are strictly rejected
    evil_trav = _make_tar_gz({"pkg-1.0/../../escape.txt": b"pwn"})
    with pytest.raises(ValueError):
        mod._safe_extract_tar_gz_strip_top(evil_trav, tmp_path / "extract_dst")

    sym_buf = io.BytesIO()
    with tarfile.open(fileobj=sym_buf, mode="w:gz") as tf:
        sinfo = tarfile.TarInfo(name="pkg-1.0/evil_link")
        sinfo.type = tarfile.SYMTYPE
        sinfo.linkname = "/etc/passwd"
        tf.addfile(sinfo)
    with pytest.raises(ValueError):
        mod._safe_extract_tar_gz_strip_top(sym_buf.getvalue(), tmp_path / "extract_dst")


def test_bootc_lane_and_awzeal_posture_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_r2_bootc_awzeal")
    bare, author = _init_mock_ui_repo(tmp_path)
    _git(author, "checkout", "-b", "develop")
    (author / "desktop" / "linux" / "awnix-aitherone").write_text("#!/usr/bin/env bash\necho dev\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "develop branch")
    _git(author, "push", "origin", "develop")
    mono = _seed_mock_monorepo(tmp_path / "mono")
    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "awnix" / "fleet-checkin.json").write_text(
        json.dumps({"ring": "dev"}),
        encoding="utf-8",
    )

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_RINGS_CONFIG", str(mono / "AitherOS" / "config" / "rings.yaml"))
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: f"/usr/bin/{cmd}" if cmd == "bootc" else None)

    bootc_calls: List[List[str]] = []

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "bootc":
            bootc_calls.append(list(argv))
            if argv[1] == "status":
                return (
                    0,
                    json.dumps({"status": {"booted": {"image": {"image": {"image": "ghcr.io/aitherium/awnix:staging"}}}}}),
                    "",
                )
            if argv[1] == "switch":
                return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    # dgx-spark simulation: awzeal healthy + bootc switch staged with converge_os=True
    monkeypatch.setattr(mod.socket, "gethostname", lambda: "dgx-spark")
    rc, rec = mod.run_checkin(
        trigger="manual",
        monorepo_dir=mono,
        converge_os=True,
        home=fake_home,
        run_cmd=fake_run_cmd,
        awzeal_probe_fn=lambda port: (True, {"status": "ok", "port": port}),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert rec["awzeal"]["status"] == "in_sync"
    assert rec["awzeal"]["port"] == 8124
    assert rec["bootc"]["bootc_available"] is True
    assert rec["bootc"]["expected_lane"] == "ghcr.io/aitherium/awnix:dev"
    assert rec["bootc"]["switched"] is True
    assert ["bootc", "switch", "--quiet", "ghcr.io/aitherium/awnix:dev"] in bootc_calls


def test_desk_tenant_garg_without_local_yaml_preserves_tenant_and_prod_approval_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression test (R2): live garg-jason ~/.aither/desk-tenant.json has
    tenant_id='tnt_garg' and host='garg.aitherium.com' without a 'ring' key.
    When rings.yaml and tenant_packs.yaml are absent locally, load_config must
    not silently downgrade tenant_id to 'tnt_aitherium' or drop the prod
    approval_required gate."""
    mod = _load_checkin_module("fc_r2_garg_no_yaml")
    fake_home = tmp_path / "home"
    (fake_home / ".aither").mkdir(parents=True)
    (fake_home / ".aither" / "desk-tenant.json").write_text(
        json.dumps(
            {
                "host": "acme.aitherium.com",
                "name": "AcmeBot",
                "accent": "#f4b740",
                "tenant_id": "tnt_acme",
                "ring": "prod",
            }
        ),
        encoding="utf-8",
    )

    for var in (
        "AITHER_FLEET_RING",
        "AITHER_RINGS_CONFIG",
        "AITHER_TENANT_PACKS_CONFIG",
        "AITHER_MONOREPO_DIR",
        "AITHER_UI_BRANCH",
    ):
        monkeypatch.delenv(var, raising=False)

    orig_find = mod._find_first_file
    monkeypatch.setattr(
        mod,
        "_find_first_file",
        lambda paths: orig_find([p for p in paths if not str(p).startswith("/etc/aitheros/")]),
    )

    cfg = mod.load_config(home=fake_home, hostname="acme-node")
    assert cfg["tenant_id"] == "tnt_acme"
    assert cfg["ring"] == "prod"
    assert cfg["approval_required"] is True
    assert cfg["auto_converge"] is False


def test_checkin_converges_voice_remote_and_mesh_pill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_voice_remote_mesh_pill")
    assert "awnix-voice-remote" in mod.BIN_FILES
    assert "awnix-mesh-pill" in mod.BIN_FILES
    assert "awnix-stage" in mod.BIN_FILES
    assert "awnix-support" in mod.BIN_FILES
    assert "awnix-remote" in mod.BIN_FILES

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
    # Isolate from host-installed `agy` binary so changed_files count matches CI runners regardless of host PATH.
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))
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


def test_ensure_antigravity_remote_daemon_disables_crash_loop_when_binary_missing(tmp_path, monkeypatch):
    mod = _load_checkin_module()
    unit_dir = tmp_path / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "antigravity-cli-daemon.service").write_text("[Service]\nExecStart=/var/home/wzns/.local/bin/agy remote-control serve\n", encoding="utf-8")

    monkeypatch.setattr(mod.shutil, "which", lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None)
    calls: List[List[str]] = []

    def fake_run(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        calls.append(list(argv))
        if "is-active" in argv:
            return (3, "activating", "")
        if "is-enabled" in argv:
            return (0, "enabled", "")
        return (0, "", "")

    res = mod.ensure_antigravity_remote_daemon(tmp_path, run_cmd=fake_run)
    assert res["status"] == "disabled_missing_binary"
    assert res["changed"] is True
    assert ["systemctl", "--user", "disable", "--now", "antigravity-cli-daemon.service"] in calls


def test_ensure_antigravity_remote_daemon_restarts_failed_when_binary_present(tmp_path, monkeypatch):
    mod = _load_checkin_module()
    (tmp_path / ".local" / "bin").mkdir(parents=True)
    (tmp_path / ".local" / "bin" / "agy").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / ".gemini" / "antigravity").mkdir(parents=True)
    unit_dir = tmp_path / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "antigravity-cli-daemon.service").write_text("[Service]\nExecStart=agy remote-control serve\n", encoding="utf-8")

    monkeypatch.setattr(mod.shutil, "which", lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None)
    calls: List[List[str]] = []

    def fake_run(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        calls.append(list(argv))
        if "is-active" in argv:
            return (3, "failed", "")
        return (0, "", "")

    res = mod.ensure_antigravity_remote_daemon(tmp_path, run_cmd=fake_run)
    assert res["status"] == "restarted"
    assert res["changed"] is True
    assert ["systemctl", "--user", "restart", "antigravity-cli-daemon.service"] in calls


def test_ensure_antigravity_remote_daemon_noop_when_active_or_absent(tmp_path, monkeypatch):
    mod = _load_checkin_module()
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None)
    assert mod.ensure_antigravity_remote_daemon(tmp_path) == {"status": "not_installed", "changed": False}

    (tmp_path / ".local" / "bin").mkdir(parents=True)
    (tmp_path / ".local" / "bin" / "agy").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / ".gemini" / "antigravity").mkdir(parents=True)
    unit_dir = tmp_path / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "antigravity-cli-daemon.service").write_text("[Service]\n", encoding="utf-8")

    res = mod.ensure_antigravity_remote_daemon(
        tmp_path,
        run_cmd=lambda argv, timeout=45, env=None: (0, "active", ""),
    )
    assert res == {"status": "active", "changed": False}


def test_ensure_disk_headroom_prunes_above_warn_and_respects_dry_run(monkeypatch):
    mod = _load_checkin_module()

    class _Stat:
        def __init__(self, blocks: int, bavail: int) -> None:
            self.f_blocks = blocks
            self.f_bavail = bavail

    monkeypatch.setattr(mod.shutil, "which", lambda cmd: "/usr/bin/podman" if cmd == "podman" else None)

    # Under threshold -> no-op
    res_ok = mod.ensure_disk_headroom(
        mount_override="/var",
        statvfs_fn=lambda _p: _Stat(1000, 300),
    )
    assert res_ok == {"status": "ok", "mount": "/var", "used_pct": 70.0, "pruned": False}

    # Above threshold + dry_run -> does not invoke podman
    dry_calls: List[List[str]] = []
    res_dry = mod.ensure_disk_headroom(
        dry_run=True,
        mount_override="/var",
        statvfs_fn=lambda _p: _Stat(1000, 100),
        run_cmd=lambda argv, timeout=120: (dry_calls.append(list(argv)) or (0, "", "")),
    )
    assert res_dry["status"] == "would_prune"
    assert dry_calls == []

    # Above threshold -> invokes bounded podman prune and reports reclaimed status
    readings = [_Stat(1000, 80), _Stat(1000, 200)]
    calls: List[List[str]] = []

    def fake_run(argv: Sequence[str], timeout: int = 120) -> Tuple[int, str, str]:
        calls.append(list(argv))
        return (0, "pruned", "")

    res_pruned = mod.ensure_disk_headroom(
        mount_override="/",
        statvfs_fn=lambda _p: readings.pop(0),
        run_cmd=fake_run,
    )
    assert res_pruned["status"] == "pruned"
    assert res_pruned["before_pct"] == 92.0
    assert res_pruned["after_pct"] == 80.0
    assert res_pruned["pruned"] is True
    assert calls == [["podman", "image", "prune", "-af", "--filter", "until=24h"]]


def test_sync_moonlight_xwayland_override_idempotent_and_preserves_custom_keys(tmp_path):
    mod = _load_checkin_module()

    # Not installed -> skipped cleanly
    skip_res = mod.sync_moonlight_xwayland_override(tmp_path)
    assert skip_res["status"] == "skipped_not_installed"
    assert skip_res["changed"] is False

    # Simulate user Flatpak Moonlight installed
    (tmp_path / ".local" / "share" / "flatpak" / "app" / "com.moonlight_stream.Moonlight").mkdir(parents=True)
    ovr = tmp_path / ".local" / "share" / "flatpak" / "overrides" / "com.moonlight_stream.Moonlight"

    # Dry run does not write file
    dry_res = mod.sync_moonlight_xwayland_override(tmp_path, dry_run=True)
    assert dry_res["status"] == "would_update"
    assert dry_res["changed"] is True
    assert not ovr.exists()

    # Pre-seed an existing override with custom device/socket/env keys to verify preservation
    ovr.parent.mkdir(parents=True, exist_ok=True)
    ovr.write_text(
        "[Context]\n"
        "devices=all;\n"
        "sockets=wayland;pulseaudio;\n\n"
        "[Environment]\n"
        "CUSTOM_FLAG=1\n",
        encoding="utf-8",
    )

    upd_res = mod.sync_moonlight_xwayland_override(tmp_path)
    assert upd_res["status"] == "updated"
    assert upd_res["changed"] is True
    text = ovr.read_text(encoding="utf-8")
    assert "devices=all;" in text
    assert "sockets=pulseaudio;!wayland;x11;" in text
    assert "CUSTOM_FLAG=1" in text
    assert "SDL_VIDEODRIVER=x11" in text
    assert "QT_QPA_PLATFORM=xcb" in text

    # Second run is a clean idempotent no-op
    noop_res = mod.sync_moonlight_xwayland_override(tmp_path)
    assert noop_res["status"] == "up_to_date"
    assert noop_res["changed"] is False


def test_approval_required_timer_preserves_converged_git_rev(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_preserve_rev")
    bare, author = _init_mock_ui_repo(tmp_path)
    _git(author, "checkout", "-b", "develop")
    _git(author, "push", "origin", "develop")
    mono = _seed_mock_monorepo(tmp_path / "mono")
    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.delenv("AITHER_UI_BRANCH", raising=False)
    monkeypatch.delenv("AITHER_FLEET_RING", raising=False)
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.delenv("AITHER_FLEET_APPROVE", raising=False)
    monkeypatch.setattr(mod.socket, "gethostname", lambda: "awnix-garg")

    garg_home = tmp_path / "garg_home"
    (garg_home / ".aither").mkdir(parents=True)
    (garg_home / ".aither" / "desk-tenant.json").write_text(
        json.dumps({"tenant_id": "tnt_garg", "host": "garg.aitherium.com", "ring": "dev", "approval_required": True}),
        encoding="utf-8",
    )

    def _fake_cmd(argv, timeout=45, env=None):
        if argv and argv[0] in ("systemctl", "hyprctl"):
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    # 1. Converge with approve=True
    rc_ok, rec_ok = mod.run_checkin(
        trigger="manual",
        approve=True,
        monorepo_dir=mono,
        home=garg_home,
        run_cmd=_fake_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_ok == 0
    assert rec_ok["status"] == "converged"
    expected_rev = rec_ok["git_rev"]
    assert expected_rev and len(expected_rev) >= 7
    assert rec_ok["last_converged_git_rev"] == expected_rev

    # 2. Unapproved timer tick must preserve git_rev & last_converged_git_rev in return & on disk
    rc_timer, rec_timer = mod.run_checkin(
        trigger="timer",
        approve=False,
        monorepo_dir=mono,
        home=garg_home,
        run_cmd=_fake_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_timer == 0
    assert rec_timer["status"] == "approval_required"
    assert rec_timer["approved"] is False
    assert rec_timer["git_rev"] == expected_rev
    assert rec_timer["last_converged_git_rev"] == expected_rev
    disk_rec = json.loads((garg_home / ".aither" / "state" / "fleet-checkin.json").read_text(encoding="utf-8"))
    assert disk_rec["git_rev"] == expected_rev
    assert disk_rec["last_converged_git_rev"] == expected_rev

    # 3. Even if a prior legacy timer tick clobbered git_rev="", read-only repo_cache_dir fallback recovers it
    disk_rec["git_rev"] = ""
    disk_rec["last_converged_git_rev"] = ""
    (garg_home / ".aither" / "state" / "fleet-checkin.json").write_text(json.dumps(disk_rec), encoding="utf-8")
    rc_recov, rec_recov = mod.run_checkin(
        trigger="timer",
        approve=False,
        monorepo_dir=mono,
        home=garg_home,
        run_cmd=_fake_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_recov == 0
    assert rec_recov["git_rev"] == expected_rev
    assert rec_recov["last_converged_git_rev"] == expected_rev


def test_voice_remote_bootc_dropin_conditional_deploy_and_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_voice_remote_dropin")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: "/usr/bin/systemctl" if cmd == "systemctl" else None)

    src_dropin = LINUX_DIR / "systemd-dropins" / "awnix-voice-remote.service.d" / "05-local-bin.conf"
    assert src_dropin.is_file()
    raw = src_dropin.read_bytes()
    assert b"\r" not in raw
    txt = raw.decode("utf-8")
    assert "/home/wzns" not in txt
    assert "ExecStart=%h/.local/bin/awnix-voice-remote" in txt or "%h/.local/bin/awnix-voice-remote" in txt
    assert "05-local-bin.conf" in dict(mod.ACTIVE_UNIT_RESTART_TRIGGERS)["awnix-voice-remote.service"]

    # Case A: bootc /usr/lib/systemd/user/awnix-voice-remote.service absent -> 05-local-bin.conf NOT deployed
    empty_global = tmp_path / "empty_global"
    empty_global.mkdir()
    monkeypatch.setattr(mod, "GLOBAL_SYSTEMD_USER_DIR", empty_global)
    plan_no_global = mod._collect_artifact_plan(LINUX_DIR, tmp_path / "h_no_global")
    assert not any("05-local-bin.conf" in item[4] for item in plan_no_global)

    # Case B: bootc global unit exists AND custom ~/.config/systemd/user/awnix-voice-remote.service exists (dgx-spark) -> NOT deployed
    bootc_global = tmp_path / "bootc_global"
    bootc_global.mkdir()
    (bootc_global / "awnix-voice-remote.service").write_text("[Service]\nExecStart=/usr/bin/awnix-voice-remote\n", encoding="utf-8")
    monkeypatch.setattr(mod, "GLOBAL_SYSTEMD_USER_DIR", bootc_global)
    spark_home = tmp_path / "spark_home"
    (spark_home / ".config" / "systemd" / "user").mkdir(parents=True)
    (spark_home / ".config" / "systemd" / "user" / "awnix-voice-remote.service").write_text("[Service]\nExecStart=/custom/voice\n", encoding="utf-8")
    plan_spark = mod._collect_artifact_plan(LINUX_DIR, spark_home)
    assert not any("05-local-bin.conf" in item[4] for item in plan_spark)

    # Case C: bootc global unit exists AND no custom user unit exists (garg-jason) -> deployed + restarts active service
    jason_home = tmp_path / "jason_home"
    # Pre-seed identical awnix-voice-remote binary so ONLY 05-local-bin.conf triggers the restart
    bin_dst = jason_home / ".local" / "bin" / "awnix-voice-remote"
    bin_dst.parent.mkdir(parents=True)
    bin_dst.write_bytes((LINUX_DIR / "awnix-voice-remote").read_bytes())
    bin_dst.chmod(0o755)

    systemctl_calls = []

    def fake_run_cmd(argv, timeout=45, env=None):
        if argv and argv[0] == "systemctl":
            systemctl_calls.append(list(argv))
            if "is-active" in argv and argv[-1] == "awnix-voice-remote.service":
                return (0, "active", "")
            if "is-active" in argv:
                return (3, "inactive", "")
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    rc, rec = mod.run_checkin(
        trigger="manual",
        source_dir=LINUX_DIR.parent.parent,
        home=jason_home,
        run_cmd=fake_run_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    assert (jason_home / ".config" / "systemd" / "user" / "awnix-voice-remote.service.d" / "05-local-bin.conf").is_file()
    assert "daemon-reload" in rec["reloaded_units"]
    assert "awnix-voice-remote.service" in rec["reloaded_units"]
    assert ["systemctl", "--user", "restart", "awnix-voice-remote.service"] in systemctl_calls

    # Case D: uid == 0 restarts active system units when their binaries change
    monkeypatch.setattr(mod.os, "geteuid", lambda: 0)
    root_home = tmp_path / "root_home"
    sys_calls = []

    def fake_root_cmd(argv, timeout=45, env=None):
        if argv and argv[0] == "systemctl":
            sys_calls.append(list(argv))
            if "is-active" in argv and argv[-1] in ("awnix-mission-control.service", "awnix-voice-remote-pc.service") and "--user" not in argv:
                return (0, "active", "")
            if "is-active" in argv:
                return (3, "inactive", "")
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    rc_root, rec_root = mod.run_checkin(
        trigger="manual",
        source_dir=LINUX_DIR.parent.parent,
        home=root_home,
        run_cmd=fake_root_cmd,
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc_root == 0
    assert "system:awnix-mission-control.service" in rec_root["reloaded_units"]
    assert "system:awnix-voice-remote-pc.service" in rec_root["reloaded_units"]
    assert ["systemctl", "restart", "awnix-mission-control.service"] in sys_calls
    assert ["systemctl", "restart", "awnix-voice-remote-pc.service"] in sys_calls


def test_watch_wake_loop_offline_receipt_does_not_debounce_network_reconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Regression test: if wake_clock_jump ends offline/ok=False, network_reconnect <30s later must NOT be debounced."""
    import io
    import threading
    import time

    mod = _load_checkin_module("fc_watch_wake_debounce")

    fake_sock = tmp_path / "dbus_sys_sock"
    fake_sock.write_text("", encoding="utf-8")
    monkeypatch.setattr(mod, "DBUS_SYSTEM_BUS_SOCKET", fake_sock)
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: "/usr/bin/dbus-monitor" if cmd == "dbus-monitor" else _orig_which(cmd))

    # Jump wall clock +35s to trigger wake_clock_jump while real monotonic elapsed stays < 30s.
    orig_time = time.time
    wall_jumped = [False]
    monkeypatch.setattr(mod.time, "time", lambda: orig_time() + (35.0 if wall_jumped[0] else 0.0))

    class _FakeProc:
        def __init__(self, lines: List[str]) -> None:
            self.stdout = io.StringIO("".join(lines))

        def terminate(self) -> None:
            return None

    nm_ready = threading.Event()
    wake_done = threading.Event()
    reconnect_done = threading.Event()
    suppressed_probe_seen = threading.Event()

    class _BlockingDbusStream:
        def __init__(self) -> None:
            self._idx = 0

        def __iter__(self):
            return self

        def __next__(self) -> str:
            if self._idx == 0:
                if not nm_ready.wait(timeout=5.0):
                    raise StopIteration
                self._idx += 1
                return "signal sender=:1.9 -> dest=(null destination) interface=org.freedesktop.NetworkManager; member=StateChanged\n"
            if self._idx == 1:
                self._idx += 1
                return "   uint32 70\n"
            if self._idx == 2:
                # Wait until first network_reconnect succeeds (ok=True), then emit a second within <30s
                if not reconnect_done.wait(timeout=5.0):
                    raise StopIteration
                self._idx += 1
                return "signal sender=:1.9 -> dest=(null destination) interface=org.freedesktop.NetworkManager; member=StateChanged\n"
            if self._idx == 3:
                self._idx += 1
                suppressed_probe_seen.set()
                return "   uint32 70\n"
            raise StopIteration

    class _FakeNmProc:
        def __init__(self) -> None:
            self.stdout = _BlockingDbusStream()

        def terminate(self) -> None:
            nm_ready.set()
            reconnect_done.set()

    def fake_popen(argv, **_kwargs):
        rule = argv[2] if len(argv) > 2 else ""
        if "NetworkManager" in rule:
            return _FakeNmProc()
        return _FakeProc([])

    monkeypatch.setattr(mod.subprocess, "Popen", fake_popen)

    triggers: List[str] = []
    rc_path = mod.receipt_path(tmp_path)

    def fake_run_checkin(*, trigger: str = "timer", home: Path | None = None, **_kw):
        triggers.append(trigger)
        if trigger == "wake_clock_jump":
            rec = {"ok": False, "status": "offline", "trigger": trigger, "error": "Could not resolve host: github.com"}
            mod._atomic_write_json(rc_path, rec)
            wake_done.set()
            return mod.EXIT_OFFLINE, rec
        rec = {"ok": True, "status": "up_to_date", "trigger": trigger}
        mod._atomic_write_json(rc_path, rec)
        reconnect_done.set()
        return 0, rec

    monkeypatch.setattr(mod, "run_checkin", fake_run_checkin)

    stop = threading.Event()
    loop_err: List[BaseException] = []

    def _run_loop() -> None:
        try:
            mod.watch_wake_loop(
                min_debounce_s=30.0,
                settle_delay_s=0.0,
                poll_interval_s=0.02,
                sleep_jump_threshold_s=20.0,
                network_wait_timeout_s=0.0,
                home=tmp_path,
                stop_event=stop,
            )
        except BaseException as exc:
            loop_err.append(exc)

    th = threading.Thread(target=_run_loop, daemon=True)
    th.start()
    try:
        time.sleep(0.05)
        wall_jumped[0] = True
        assert wake_done.wait(timeout=5.0), "wake_clock_jump was not triggered"
        assert triggers == ["wake_clock_jump"]

        # Emit network_reconnect immediately (< 30s min_debounce_s!)
        nm_ready.set()
        assert reconnect_done.wait(timeout=5.0), "network_reconnect was wrongly suppressed by 30s debounce after offline receipt"
        assert triggers == ["wake_clock_jump", "network_reconnect"]

        # Second network_reconnect within <30s after an ok=True receipt MUST be debounced
        assert suppressed_probe_seen.wait(timeout=5.0)
        time.sleep(0.1)
        assert triggers == ["wake_clock_jump", "network_reconnect"]
    finally:
        stop.set()
        nm_ready.set()
        reconnect_done.set()
        th.join(timeout=3.0)
    assert not loop_err


def test_watch_wake_loop_waits_bounded_for_dns_before_checkin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """watch_wake_loop polls network reachability up to network_wait_timeout_s before calling run_checkin."""
    import threading
    import time

    mod = _load_checkin_module("fc_watch_wake_dns_poll")
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "dbus-monitor" else _orig_which(cmd))

    probe_calls = [0]
    done = threading.Event()
    triggers: List[Tuple[str, int]] = []

    def fake_probe() -> bool:
        probe_calls[0] += 1
        return probe_calls[0] >= 3

    def fake_on_trigger(reason: str):
        triggers.append((reason, probe_calls[0]))
        done.set()
        return {"ok": True, "status": "up_to_date"}

    orig_time = time.time
    jumped = [False]
    monkeypatch.setattr(mod.time, "time", lambda: orig_time() + (30.0 if jumped[0] else 0.0))

    stop = threading.Event()
    th = threading.Thread(
        target=mod.watch_wake_loop,
        kwargs={
            "min_debounce_s": 30.0,
            "settle_delay_s": 0.0,
            "poll_interval_s": 0.03,
            "sleep_jump_threshold_s": 20.0,
            "network_wait_timeout_s": 2.0,
            "network_poll_interval_s": 0.05,
            "home": tmp_path,
            "network_probe_fn": fake_probe,
            "on_trigger": fake_on_trigger,
            "stop_event": stop,
        },
        daemon=True,
    )
    th.start()
    try:
        time.sleep(0.06)
        jumped[0] = True
        assert done.wait(timeout=5.0), "wake_clock_jump did not fire after bounded DNS wait"
        assert triggers == [("wake_clock_jump", 3)]
    finally:
        stop.set()
        th.join(timeout=3.0)


def test_sync_awvision_config_replaces_retired_model_and_preserves_live_models(tmp_path: Path):
    mod = _load_checkin_module("fc_awvision_sync")
    home = tmp_path / "home"
    cfg_p = home / ".config" / "awvision" / "config.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(
        json.dumps(
            {
                "endpoint": "http://127.0.0.1:10000",
                "model": "aitherzeal-35b-5070",
                "ca_bundle": "/etc/aither/ca.pem",
            }
        ),
        encoding="utf-8",
    )

    # 1. Node upgraded to aithercore-14b-omni: retired aitherzeal-35b-5070 is replaced, extra keys preserved.
    def probe_omni(url: str):
        if url == "http://127.0.0.1:10000":
            return {
                "endpoint": url,
                "model": "aithercore-14b-omni",
                "models": ["aithercore-14b-omni", "aithercore-14b", "default"],
                "vision_ready": True,
            }
        return None

    res_dry = mod.sync_awvision_config(home, dry_run=True, probe_fn=probe_omni)
    assert res_dry["status"] == "updated"
    assert res_dry["changed"] is True
    assert res_dry["model"] == "aithercore-14b-omni"
    assert json.loads(cfg_p.read_text(encoding="utf-8"))["model"] == "aitherzeal-35b-5070"

    res_up = mod.sync_awvision_config(home, dry_run=False, probe_fn=probe_omni)
    assert res_up["status"] == "updated"
    assert res_up["changed"] is True
    assert res_up["prev_model"] == "aitherzeal-35b-5070"
    assert res_up["model"] == "aithercore-14b-omni"
    saved = json.loads(cfg_p.read_text(encoding="utf-8"))
    assert saved["endpoint"] == "http://127.0.0.1:10000"
    assert saved["model"] == "aithercore-14b-omni"
    assert saved["ca_bundle"] == "/etc/aither/ca.pem"

    # Re-running is idempotent (in_sync, changed=False).
    res_same = mod.sync_awvision_config(home, dry_run=False, probe_fn=probe_omni)
    assert res_same["status"] == "in_sync"
    assert res_same["changed"] is False

    # 2. Node genuinely still serving aitherzeal-35b-5070 (e.g. garg-jason) keeps it untouched!
    home2 = tmp_path / "home_jason"
    cfg_p2 = home2 / ".config" / "awvision" / "config.json"
    cfg_p2.parent.mkdir(parents=True)
    cfg_p2.write_text(
        json.dumps({"endpoint": "http://127.0.0.1:10000", "model": "aitherzeal-35b-5070"}),
        encoding="utf-8",
    )

    def probe_jason(url: str):
        if url == "http://127.0.0.1:10000":
            return {
                "endpoint": url,
                "model": "aitherzeal-35b-5070",
                "models": ["aitherzeal-35b-5070", "aitherzeal-35b", "default"],
                "vision_ready": True,
            }
        return None

    res_jason = mod.sync_awvision_config(home2, dry_run=False, probe_fn=probe_jason)
    assert res_jason["status"] == "in_sync"
    assert res_jason["changed"] is False
    assert res_jason["model"] == "aitherzeal-35b-5070"

    # 3. Node without local vision falls back to mesh Spark :8124 from mesh.env.
    home3 = tmp_path / "home_mesh"
    mesh_env = home3 / ".config" / "awnix" / "mesh.env"
    mesh_env.parent.mkdir(parents=True)
    mesh_env.write_text("AWNIX_SPARK_HOST=100.64.0.1\n", encoding="utf-8")

    def probe_mesh(url: str):
        if url == "http://127.0.0.1:10000":
            return {"endpoint": url, "model": "bonsai-selfhost", "models": ["bonsai-selfhost"], "vision_ready": False}
        if url == "http://100.64.0.1:8124":
            return {
                "endpoint": url,
                "model": "aitherzeal-35b-engineer-mixed",
                "models": ["aitherzeal-35b-engineer-mixed"],
                "vision_ready": True,
            }
        return None

    res_mesh = mod.sync_awvision_config(home3, dry_run=False, probe_fn=probe_mesh)
    assert res_mesh["status"] == "updated"
    assert res_mesh["endpoint"] == "http://100.64.0.1:8124"
    assert res_mesh["model"] == "aitherzeal-35b-engineer-mixed"
    assert res_mesh["source"] == "mesh_spark"

    # 4. Offline / no vision endpoint leaves config untouched.
    res_none = mod.sync_awvision_config(home3, dry_run=False, probe_fn=lambda _u: None)
    assert res_none["status"] == "no_live_vision_endpoint"
    assert res_none["changed"] is False


def test_check_vision_and_tinyasr_health_ensures_pack_and_checks_elf_arch(tmp_path: Path):
    import struct as _struct

    mod = _load_checkin_module("fc_vision_tinyasr_health")
    home = tmp_path / "home"
    mono = tmp_path / "AitherOS"
    src_pack = mono / "AitherOS" / "Library" / "packs" / "vision"
    src_pack.mkdir(parents=True)
    (src_pack / ".toolpack.yaml").write_text("id: vision\nversion: 0.2.0\n", encoding="utf-8")
    (src_pack / "tools.py").write_text(
        "def screen_state(image='screen'):\n    return {}\n\ndef screen_find_element(description):\n    return {}\n",
        encoding="utf-8",
    )

    # Seed valid x86_64 ELF header + vad + tzf model
    tdir = home / ".local" / "share" / "awnix" / "voice" / "tinyasr"
    tdir.mkdir(parents=True)
    elf_x86_64 = b"\x7fELF\x02\x01\x01" + (b"\x00" * 11) + _struct.pack("<H", 62) + b"\x00" * 4
    (tdir / "libtinyasr.so").write_bytes(elf_x86_64)
    (tdir / "silero_vad.onnx").write_bytes(b"vad")
    (tdir / "en-ru-uk.tzf").write_bytes(b"tzf")

    res = mod.check_vision_and_tinyasr_health(
        home,
        dry_run=False,
        allow_live_probe=False,
        monorepo_dir=mono,
        stt_probe_fn=lambda _u: {"ok": True, "tinyasr_available": True, "tinyasr_loaded": True, "tinyasr_model": "en-ru-uk.tzf"},
        host_arch="x86_64",
    )
    assert res["status"] == "ok"
    assert res["pack_vision"]["present"] is True
    assert res["pack_vision"]["ensured"] is True
    assert res["pack_vision"]["has_screen_state"] is True
    assert res["pack_vision"]["has_screen_find_element"] is True
    assert (home / ".aither" / "packs" / "vision" / "tools.py").is_file()
    assert res["tinyasr"]["lib_arch"] == "x86_64"
    assert res["tinyasr"]["lib_arch_match"] is True
    assert res["tinyasr"]["artifacts_ready"] is True
    assert res["tinyasr"]["tinyasr_available"] is True
    assert res["tinyasr"]["tinyasr_model"] == "en-ru-uk.tzf"

    # Arch mismatch (x86_64 .so on aarch64) MUST report degraded + lib_arch_match=False!
    res_arm = mod.check_vision_and_tinyasr_health(
        home,
        dry_run=False,
        allow_live_probe=False,
        monorepo_dir=mono,
        stt_probe_fn=lambda _u: None,
        host_arch="aarch64",
    )
    assert res_arm["status"] == "degraded"
    assert res_arm["tinyasr"]["lib_arch"] == "x86_64"
    assert res_arm["tinyasr"]["lib_arch_match"] is False
    assert res_arm["tinyasr"]["artifacts_ready"] is False


def test_run_checkin_receipt_includes_awvision_and_tinyasr_health(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_checkin_module("fc_receipt_vision_tinyasr")
    bare, _ = _init_mock_ui_repo(tmp_path)
    fake_home = tmp_path / "home"
    cfg_p = fake_home / ".config" / "awvision" / "config.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(
        json.dumps({"endpoint": "http://127.0.0.1:10000", "model": "aitherzeal-35b-5070"}),
        encoding="utf-8",
    )

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    _orig_which = mod.shutil.which
    monkeypatch.setattr(mod.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] == "systemctl":
            return (0, "", "")
        return mod._default_run_cmd(argv, timeout=timeout, env=env)

    rc, rec = mod.run_checkin(
        trigger="manual",
        home=fake_home,
        run_cmd=fake_run_cmd,
        vision_probe_fn=lambda u: {
            "endpoint": u,
            "model": "aithercore-14b-omni",
            "models": ["aithercore-14b-omni"],
            "vision_ready": True,
        }
        if u == "http://127.0.0.1:10000"
        else None,
        stt_probe_fn=lambda _u: {"ok": True, "tinyasr_available": True, "tinyasr_loaded": True, "tinyasr_model": "en-ru-uk.tzf"},
    )
    assert rc == 0
    assert rec["awvision"]["status"] == "updated"
    assert rec["awvision"]["model"] == "aithercore-14b-omni"
    assert "awvision/config.json" in rec["changed_files"]
    assert rec["vision_tinyasr"]["tinyasr"]["tinyasr_available"] is True
    assert rec["vision_tinyasr"]["tinyasr"]["tinyasr_model"] == "en-ru-uk.tzf"
    assert json.loads(cfg_p.read_text(encoding="utf-8"))["model"] == "aithercore-14b-omni"









