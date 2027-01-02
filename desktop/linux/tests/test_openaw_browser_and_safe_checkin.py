"""Regression tests for crash-isolated openAW default browser, AGY roster fleet-checkin wiring,
and safe aither-desktop.service restart isolation."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
OPEN_BROWSER_BIN = LINUX_DIR / "awnix-open-browser"
CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"
INSTALL_BIN = LINUX_DIR / "awnix-install"
PALETTE_BIN = LINUX_DIR / "awnix-palette"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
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
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


def test_open_browser_defaults_to_crash_isolated_openaw_chromium_with_schema_v2_migration(tmp_path: Path, monkeypatch):
    ob = _load("awnix_open_browser_v2_mod", OPEN_BROWSER_BIN)

    # 1. Fresh host defaults to crash-isolated openAW Chromium (https://www.openaw.org/)
    cfg_path = tmp_path / ".config" / "awnix" / "browser.json"
    cfg0 = ob.read_browser_config(cfg_path=cfg_path)
    assert cfg0["schema"] == 2
    assert cfg0["default"] == "openaw"
    assert cfg0["home_url"] == "https://www.openaw.org/"

    # 2. Legacy v1 browser.json ("default": "aitherbrowser") auto-migrates once to "openaw"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(
        json.dumps({"default": "aitherbrowser", "agent_engine": "obscura", "secondary": "chuzz"}),
        encoding="utf-8",
    )
    cfg_mig = ob.read_browser_config(cfg_path=cfg_path)
    assert cfg_mig["schema"] == 2
    assert cfg_mig["default"] == "openaw"
    assert cfg_mig["home_url"] == "https://www.openaw.org/"
    persisted = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert persisted["schema"] == 2 and persisted["default"] == "openaw"

    # 3. Later explicit user opt-in (schema >= 2) is NEVER clobbered
    cfg_path.write_text(json.dumps({"schema": 2, "default": "legacy-aitherbrowser"}), encoding="utf-8")
    assert ob.read_browser_config(cfg_path=cfg_path)["default"] == "legacy-aitherbrowser"
    cfg_path.write_text(json.dumps({"schema": 2, "default": "chuzz"}), encoding="utf-8")
    assert ob.read_browser_config(cfg_path=cfg_path)["default"] == "chuzz"

    # 4. Pre-loads awcopilot extension, sets --class=aither-openaw, dedicated openaw-profile & multi-tab URL (NO chromeless --app=)
    ext_dir = tmp_path / ".local" / "share" / "awconnect-awnix"
    ext_dir.mkdir(parents=True)
    (ext_dir / "manifest.json").write_text('{"name":"awcopilot","manifest_version":3}', encoding="utf-8")

    cmd = ob.build_browser_launch_cmd(
        ["--new-window"],
        exe="openaw",
        home=tmp_path,
        env={},
        home_url="https://www.openaw.org/",
    )
    assert Path(cmd[0]).name in ob.NORMAL_BROWSER_CLASSES
    assert "--ozone-platform=wayland" in cmd
    assert "--class=aither-openaw" in cmd
    assert f"--user-data-dir={tmp_path / '.config' / 'awnix' / 'openaw-profile'}" in cmd
    assert "--profile-directory=Default" in cmd
    assert f"--load-extension={ext_dir}" in cmd
    assert "https://www.openaw.org/" in cmd
    assert not any(a.startswith("--app=") for a in cmd)

    # Standard --chromium / external URL uses --class=chromium-browser without --app=
    cmd_chr = ob.build_browser_launch_cmd(
        ["https://example.com"],
        exe="chromium-browser",
        home=tmp_path,
        env={},
    )
    assert "--class=chromium-browser" in cmd_chr
    assert "https://example.com" in cmd_chr
    assert not any(a.startswith("--app=") for a in cmd_chr)

    # Environment sanitizer strips inherited Antigravity/Electron vars
    san = ob._sanitized_spawn_env({
        "CHROME_DESKTOP": "antigravity.desktop",
        "CHROME_WRAPPER": "/opt/antigravity/antigravity",
        "ELECTRON_RUN_AS_NODE": "1",
        "DESKTOP_STARTUP_ID": "antigravity-123",
        "WAYLAND_DISPLAY": "wayland-1",
    })
    for forbidden in ("CHROME_DESKTOP", "CHROME_WRAPPER", "ELECTRON_RUN_AS_NODE", "DESKTOP_STARTUP_ID"):
        assert forbidden not in san
    assert san["WAYLAND_DISPLAY"] == "wayland-1"

    # 5. Cold main() falls back cleanly to multi-tab openAW Chromium when Rust awdesk-shell is not ready
    spawned: List[List[str]] = []
    legacy_calls: List[Any] = []
    monkeypatch.setattr(ob, "BROWSER_CFG_PATH", tmp_path / "fresh.json")
    monkeypatch.setattr(ob, "dismiss_active_special_workspace", lambda: None)
    monkeypatch.setattr(ob, "_hypr_json", lambda _c: [])
    monkeypatch.setattr(ob, "_probe_rust_awdesk_shell_ready", lambda home=None: None)
    monkeypatch.setattr(ob, "_open_in_aitherbrowser", lambda *a, **k: legacy_calls.append((a, k)) or True)
    monkeypatch.setattr(ob, "_spawn", lambda c: spawned.append(c))

    assert ob.main(["awnix-open-browser"]) == 0
    assert legacy_calls == []
    assert len(spawned) == 1
    assert Path(spawned[0][0]).name in ob.NORMAL_BROWSER_CLASSES
    assert "--class=aither-openaw" in spawned[0]
    assert "https://www.openaw.org/" in spawned[0]
    assert not any(a.startswith("--app=") for a in spawned[0])

    # 5b. Rust-first: when native awdesk-shell passes ldd probe, launches awdesk-shell directly (unless --chromium)
    rust_calls: List[Tuple[str, List[str]]] = []
    monkeypatch.setattr(ob, "_probe_rust_awdesk_shell_ready", lambda home=None: "/home/user/.local/bin/awdesk-shell")
    monkeypatch.setattr(ob, "_launch_rust_awdesk_shell_browser", lambda rb, us, **_kw: rust_calls.append((rb, list(us))) or True)
    assert ob.main(["awnix-open-browser"]) == 0
    assert rust_calls == [("/home/user/.local/bin/awdesk-shell", [])]

    # Explicit --chromium bypasses Rust awdesk-shell and spawns Chromium with --class=chromium-browser
    spawned.clear()
    assert ob.main(["awnix-open-browser", "--chromium", "https://example.com"]) == 0
    assert len(spawned) == 1 and "--class=chromium-browser" in spawned[0] and "https://example.com" in spawned[0]

    # find_normal_browser_window recalls live aither-openaw window in openaw mode
    found_ow = ob.find_normal_browser_window(
        [{"address": "0xow", "class": "aither-openaw", "title": "openAW", "mapped": True, "focusHistoryID": 0}],
        exe="openaw",
    )
    assert found_ow is not None and found_ow["address"] == "0xow"

    # 6. --legacy-aitherbrowser is strictly opt-in and reaches _open_in_aitherbrowser
    assert ob.main(["awnix-open-browser", "--legacy-aitherbrowser", "https://aitherium.com"]) == 0
    assert len(legacy_calls) == 1 and legacy_calls[0][0] == (["https://aitherium.com"],)


def test_rust_awdesk_shell_warm_focus_no_duplicate_and_cold_url_forwarding(tmp_path: Path, monkeypatch):
    ob = _load("awnix_open_browser_rust_edge_mod", OPEN_BROWSER_BIN)
    rust_bin = "/home/user/.local/bin/awdesk-shell"
    aw_client = {"address": "0xrust1", "class": "awdesk-shell", "title": "openAW — AitherDesk", "mapped": True, "focusHistoryID": 0}

    # (a) Warm awdesk-shell with no URL -> focuses mapped window directly, ZERO duplicate browser.open POST, ZERO spawn
    focused: List[Dict[str, Any]] = []
    posted: List[Tuple[str, Dict[str, Any]]] = []
    spawned: List[List[str]] = []
    monkeypatch.setattr(ob, "_hypr_json", lambda cmd: [aw_client] if cmd == ["clients"] else [])
    monkeypatch.setattr(ob, "_focus_window", lambda win: focused.append(win))
    monkeypatch.setattr(ob, "_awdesk_post", lambda path, body, timeout=2.5: posted.append((path, body)) or True)
    monkeypatch.setattr(ob, "_spawn", lambda cmd: spawned.append(cmd))
    monkeypatch.setattr(ob, "_rust_awdesk_bridge_alive", lambda timeout=0.6: True)

    assert ob._launch_rust_awdesk_shell_browser(rust_bin, [], want_new_tab=False, want_new_window=False) is True
    assert focused == [aw_client]
    assert posted == []
    assert spawned == []

    # (b) Warm awdesk-shell with clicked URL -> posts /browser/open AND focuses window
    focused.clear()
    assert ob._launch_rust_awdesk_shell_browser(rust_bin, ["https://example.com"]) is True
    assert posted == [("/browser/open", {"url": "https://example.com"})]
    assert focused == [aw_client]
    assert spawned == []

    # (c) Cold start with URL where awdesk-shell bridge becomes ready on poll #2 -> spawns --browser-only --url, forwards URL, focuses window
    focused.clear()
    posted.clear()
    spawned.clear()
    bridge_seq = iter([False, False, False, True])
    monkeypatch.setattr(ob, "_rust_awdesk_bridge_alive", lambda timeout=0.6, bridge_url=None: next(bridge_seq, True))
    monkeypatch.setattr(ob, "_awdesk_alive", lambda: False)
    monkeypatch.setattr(ob, "_build_rust_spawn_cmd", lambda cmd, home=None: list(cmd))
    monkeypatch.setattr(ob.time, "sleep", lambda _s: None)

    assert ob._launch_rust_awdesk_shell_browser(rust_bin, ["https://example.com/docs"], wait_timeout_s=2.0) is True
    assert spawned == [[rust_bin, "--browser-only", "--url", "https://example.com/docs"]]
    assert posted == [("/browser/open", {"url": "https://example.com/docs"})]
    assert focused == [aw_client]

    # (d) Cold start with URL when Electron already owns :47931 -> tries dedicated fallback port :47941
    # (`--port 47941 --browser-only --url ...`), and if :47941 never comes up, falls through cleanly to
    # multi-tab Chromium so the clicked URL is NEVER dropped!
    focused.clear()
    posted.clear()
    spawned.clear()
    t_now = [0.0]

    def _fast_monotonic() -> float:
        t_now[0] += 10.0
        return t_now[0]

    monkeypatch.setattr(ob.time, "monotonic", _fast_monotonic)
    monkeypatch.setattr(ob, "BROWSER_CFG_PATH", tmp_path / "fresh.json")
    monkeypatch.setattr(ob, "dismiss_active_special_workspace", lambda: None)
    monkeypatch.setattr(ob, "_probe_rust_awdesk_shell_ready", lambda home=None: rust_bin)
    monkeypatch.setattr(ob, "_rust_awdesk_bridge_alive", lambda timeout=0.6, bridge_url=None: False)
    monkeypatch.setattr(ob, "_awdesk_alive", lambda: True)
    monkeypatch.setattr(ob, "_hypr_json", lambda _c: [])

    assert ob.main(["awnix-open-browser", "https://example.com/clicked"]) == 0
    assert len(spawned) == 2
    assert spawned[0] == [rust_bin, "--port", "47941", "--browser-only", "--url", "https://example.com/clicked"]
    assert Path(spawned[1][0]).name in ob.NORMAL_BROWSER_CLASSES
    assert "--class=chromium-browser" in spawned[1]
    assert "https://example.com/clicked" in spawned[1]


def test_desktop_entries_and_palette_point_to_crash_isolated_openaw_browser():
    b_desk = (LINUX_DIR / "aither-browser.desktop").read_text(encoding="utf-8")
    assert "Exec=awnix-open-browser %U" in b_desk
    assert "StartupWMClass=chromium-browser" in b_desk
    assert "Icon=aither-browser" in b_desk
    assert "--aitherbrowser" not in b_desk

    ow_desk = (LINUX_DIR / "openaw-workspaces.desktop").read_text(encoding="utf-8")
    assert "Exec=awnix-open-browser https://www.openaw.org/" in ow_desk
    assert "Icon=aither-openaw" in ow_desk

    pal = _load("awnix_palette_openaw_br_mod", PALETTE_BIN)
    qmap = {q["id"]: q for q in pal.QUICK_CONTROLS}
    assert qmap["ctrl-aitherbrowser"]["cmd"] == "~/.local/bin/awnix-open-browser"
    assert qmap["ctrl-openaw"]["cmd"] == "~/.local/bin/awnix-open-browser https://www.openaw.org/"


def test_fleet_checkin_wires_agy_roster_and_never_restarts_aither_desktop_on_unrelated_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fc = _load("awnix_fleet_checkin_safe_mod", CHECKIN_BIN)

    # 1. BIN_FILES & ACTIVE_UNIT_RESTART_TRIGGERS invariants
    assert "awnix_agy_roster.py" in fc.BIN_FILES
    trig_map = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert "awnix_agy_roster.py" in trig_map["awnix-palette.service"]
    assert trig_map["aither-desktop.service"] == frozenset({"aither-desktop", "aither-desktop.service", "awdesk"})
    for unrelated in (
        "awnix-bars-sync",
        "awnix-layout-mode",
        "awnix-shell-mode",
        "awnix-mmo-hotbar",
        "awnix_app_icons.py",
        "awnix_agy_roster.py",
        "awnix_os_control.py",
        "awnix_sso.py",
        "themes_12.json",
    ):
        assert unrelated not in trig_map["aither-desktop.service"], f"{unrelated} must NOT restart aither-desktop.service"

    # 2. Full mock git repo checkin with awnix_agy_roster.py + iris-media-studio.desktop + unrelated scripts
    bare = tmp_path / "ui.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    author = tmp_path / "author"
    subprocess.run(["git", "clone", str(bare), str(author)], check=True, capture_output=True)
    _git(author, "checkout", "-B", "main")

    ld = author / "desktop" / "linux"
    ld.mkdir(parents=True)
    (ld / "awnix_agy_roster.py").write_text((LINUX_DIR / "awnix_agy_roster.py").read_text(encoding="utf-8"), encoding="utf-8")
    (ld / "iris-media-studio.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Iris Media Studio\nExec=awnix-iris\n",
        encoding="utf-8",
    )
    (ld / "awnix-bars-sync").write_text("#!/usr/bin/env python3\nprint('bars v1')\n", encoding="utf-8")
    (ld / "awnix-mmo-hotbar").write_text("#!/usr/bin/env python3\nprint('hotbar v1')\n", encoding="utf-8")
    (ld / "awnix-palette").write_text("#!/usr/bin/env python3\nprint('palette v1')\n", encoding="utf-8")
    (ld / "aither-desktop").write_text("#!/usr/bin/env python3\nprint('desktop v1')\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "v1")
    _git(author, "push", "origin", "main")

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    # Seed legacy v1 browser.json to prove one-time checkin migration
    (fake_home / ".config" / "awnix" / "browser.json").write_text(
        json.dumps({"default": "aitherbrowser", "secondary": "chuzz"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)
    _orig_which = fc.shutil.which
    monkeypatch.setattr(fc.shutil, "which", lambda cmd: None if cmd == "agy" else _orig_which(cmd))

    systemctl_calls: List[List[str]] = []

    active_units = {"aither-desktop.service", "awnix-palette.service"}

    def fake_run_cmd(argv: Sequence[str], timeout: int = 45, env: Any = None) -> Tuple[int, str, str]:
        if argv and argv[0] in ("systemctl", "pkill"):
            systemctl_calls.append(list(argv))
            if argv[0] == "systemctl" and "is-active" in argv:
                unit = argv[-1]
                return (0, "active", "") if unit in active_units else (3, "inactive", "")
            return (0, "", "")
        return fc._default_run_cmd(argv, timeout=timeout, env=env)

    # First checkin: deploys awnix_agy_roster.py, writes 14 AGY desktops, folds iris-media-studio.desktop, migrates browser.json
    rc1, rec1 = fc.run_checkin(trigger="manual", home=fake_home, run_cmd=fake_run_cmd, heartbeat_fn=lambda *a: (True, "ok"))
    assert rc1 == 0
    assert (fake_home / ".local" / "bin" / "awnix_agy_roster.py").is_file()
    apps_dir = fake_home / ".local" / "share" / "applications"
    assert len(list(apps_dir.glob("awnix-agy-*.desktop"))) == 14
    assert "NoDisplay=true" in (apps_dir / "iris-media-studio.desktop").read_text(encoding="utf-8")
    bcfg = json.loads((fake_home / ".config" / "awnix" / "browser.json").read_text(encoding="utf-8"))
    assert bcfg["schema"] == 2 and bcfg["default"] == "openaw"

    # Second checkin with NO upstream changes: strictly idempotent (ZERO writes, ZERO churn!)
    systemctl_calls.clear()
    rc2, rec2 = fc.run_checkin(trigger="timer", home=fake_home, run_cmd=fake_run_cmd, heartbeat_fn=lambda *a: (True, "ok"))
    assert rc2 == 0
    assert rec2["status"] == "up_to_date"
    assert rec2["changed_files"] == []
    assert rec2["reloaded_units"] == []

    # Third checkin updates ONLY awnix-bars-sync + awnix-mmo-hotbar + awnix_agy_roster.py:
    # MUST reload awnix-palette.service & pkill hotbar, and MUST NEVER restart aither-desktop.service!
    (ld / "awnix-bars-sync").write_text("#!/usr/bin/env python3\nprint('bars v2')\n", encoding="utf-8")
    (ld / "awnix-mmo-hotbar").write_text("#!/usr/bin/env python3\nprint('hotbar v2')\n", encoding="utf-8")
    (ld / "awnix_agy_roster.py").write_text(
        (LINUX_DIR / "awnix_agy_roster.py").read_text(encoding="utf-8") + "\n# v2\n",
        encoding="utf-8",
    )
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "v2 bar+hotbar+roster")
    _git(author, "push", "origin", "main")

    systemctl_calls.clear()
    rc3, rec3 = fc.run_checkin(trigger="timer", home=fake_home, run_cmd=fake_run_cmd, heartbeat_fn=lambda *a: (True, "ok"))
    assert rc3 == 0
    assert "awnix-palette.service" in rec3["reloaded_units"]
    assert "aither-desktop.service" not in rec3["reloaded_units"]
    assert not any("aither-desktop.service" in c and "restart" in c for c in systemctl_calls), (
        f"Unrelated bar/hotbar/roster checkin MUST NOT restart aither-desktop.service: {systemctl_calls}"
    )

    # Fourth checkin updates actual aither-desktop binary -> DOES restart aither-desktop.service cleanly
    (ld / "aither-desktop").write_text("#!/usr/bin/env python3\nprint('desktop v2')\n", encoding="utf-8")
    _git(author, "add", "-A")
    _git(author, "commit", "-m", "v3 actual aither-desktop change")
    _git(author, "push", "origin", "main")

    systemctl_calls.clear()
    rc4, rec4 = fc.run_checkin(trigger="timer", home=fake_home, run_cmd=fake_run_cmd, heartbeat_fn=lambda *a: (True, "ok"))
    assert rc4 == 0
    assert "aither-desktop.service" in rec4["reloaded_units"]
    assert any("aither-desktop.service" in c and "restart" in c for c in systemctl_calls)


def test_awnix_install_agy_agent_launchers(tmp_path: Path):
    inst = _load("awnix_install_agy_mod", INSTALL_BIN)
    res = inst.install_agy_agent_launchers(home=tmp_path, source_linux=LINUX_DIR)
    assert res["ok"] is True
    assert res["helper_installed"] is True
    assert (tmp_path / ".local" / "bin" / "awnix_agy_roster.py").is_file()
    apps_dir = tmp_path / ".local" / "share" / "applications"
    assert len(list(apps_dir.glob("awnix-agy-*.desktop"))) == 14
    assert "NoDisplay=true" in (apps_dir / "iris-media-studio.desktop").read_text(encoding="utf-8")
