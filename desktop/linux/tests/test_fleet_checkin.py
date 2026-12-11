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
    aither_bin = fake_home / ".local" / "bin" / "aither"
    tui_bin = fake_home / ".local" / "bin" / "aither-tui"
    tui_desktop = fake_home / ".local" / "share" / "applications" / "aither-tui.desktop"
    wesyn_tools = fake_home / ".aither" / "packs" / "wesyn" / "tools.py"
    wesyn_manifest = fake_home / ".aither" / "packs" / "wesyn" / ".toolpack.yaml"
    assert aither_bin.is_file()
    assert (aither_bin.stat().st_mode & 0o111) != 0
    assert b"\r" not in aither_bin.read_bytes()
    assert tui_bin.is_file()
    assert (tui_bin.stat().st_mode & 0o111) != 0
    assert b"\r" not in tui_bin.read_bytes()
    assert "/home/wzns/" not in tui_bin.read_text(encoding="utf-8")
    assert tui_desktop.is_file()
    assert b"\r" not in tui_desktop.read_bytes()
    assert not (fake_home / ".local" / "share" / "applications" / "dark-matters.desktop").exists()
    assert wesyn_tools.is_file()
    assert wesyn_manifest.is_file()
    assert "bin/aither" in rec["changed_files"]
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

