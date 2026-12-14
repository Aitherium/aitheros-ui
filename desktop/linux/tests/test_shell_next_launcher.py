"""Tests for opt-in AitherOS Shell Next (aitheros-shell) Linux launcher, .desktop, Rolodex v20, and fleet-checkin."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
LAUNCHER = LINUX_DIR / "awnix-shell-next"
DESKTOP_FILE = LINUX_DIR / "aitheros-shell.desktop"
PALETTE_FILE = LINUX_DIR / "awnix-palette"
CHECKIN_FILE = LINUX_DIR / "awnix-fleet-checkin"


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_desktop_entry_and_launcher_hygiene():
    assert LAUNCHER.is_file(), "desktop/linux/awnix-shell-next must exist"
    assert DESKTOP_FILE.is_file(), "desktop/linux/aitheros-shell.desktop must exist"

    for p in (LAUNCHER, DESKTOP_FILE):
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert ("/home/" + "wzns") not in txt, f"Hardcoded user path found in {p}"

    res = subprocess.run(["bash", "-n", str(LAUNCHER)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"bash -n failed: {res.stderr}"

    desktop_txt = DESKTOP_FILE.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in desktop_txt
    assert "Name=AitherOS Shell Next" in desktop_txt
    assert "Exec=awnix-shell-next %U" in desktop_txt
    assert "StartupWMClass=com.aitherium.aitheros-shell.blitz" in desktop_txt
    assert "[Desktop Action blitz]" in desktop_txt
    assert "[Desktop Action webview]" in desktop_txt
    assert "[Desktop Action blitz-control]" in desktop_txt


def test_launcher_resolves_portable_binaries_and_skips_gracefully(tmp_path: Path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    base_env = {
        "HOME": str(fake_home),
        "PATH": "/usr/bin:/bin",
        "XDG_DATA_HOME": str(fake_home / ".local" / "share"),
    }

    # Missing binary -> graceful exit without crashing
    missing = subprocess.run(
        ["bash", str(LAUNCHER), "--resolve-only"],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 1

    missing_run = subprocess.run(
        ["bash", str(LAUNCHER)],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing_run.returncode == 127
    assert "aitheros-shell" in missing_run.stderr

    # Install portable binaries in ~/.local/lib/aitheros-shell
    lib_dir = fake_home / ".local" / "lib" / "aitheros-shell"
    lib_dir.mkdir(parents=True)
    for bname in ("aitheros-shell", "aitheros-shell-blitz", "aitheros-shell-webview"):
        bp = lib_dir / bname
        bp.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        bp.chmod(bp.stat().st_mode | stat.S_IXUSR)

    res_auto = subprocess.run(
        ["bash", str(LAUNCHER), "--resolve-only"],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_auto.returncode == 0
    assert res_auto.stdout.strip() == str(lib_dir / "aitheros-shell")

    res_blitz = subprocess.run(
        ["bash", str(LAUNCHER), "--blitz", "--dry-run", "--blitz-control"],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_blitz.returncode == 0
    assert "AITHEROS_SHELL_RUNTIME=blitz" in res_blitz.stdout
    assert str(lib_dir / "aitheros-shell-blitz") in res_blitz.stdout
    assert "--blitz-control" in res_blitz.stdout

    res_webview = subprocess.run(
        ["bash", str(LAUNCHER), "--webview", "--resolve-only"],
        env=base_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_webview.returncode == 0
    assert res_webview.stdout.strip() == str(lib_dir / "aitheros-shell-webview")

    # Explicit AITHEROS_SHELL_BIN override takes precedence
    custom_bin = tmp_path / "custom-aitheros-shell"
    custom_bin.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
    custom_bin.chmod(custom_bin.stat().st_mode | stat.S_IXUSR)
    env_override = {**base_env, "AITHEROS_SHELL_BIN": str(custom_bin)}
    res_override = subprocess.run(
        ["bash", str(LAUNCHER), "--resolve-only"],
        env=env_override,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_override.returncode == 0
    assert res_override.stdout.strip() == str(custom_bin)


def test_rolodex_v20_registers_opt_in_aitheros_shell_next(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    palette_mod = _load_script("awnix_palette_shell_next", PALETTE_FILE)
    assert palette_mod.ROLODEX_SCHEMA_VERSION >= 20

    by_id = {it["id"]: it for it in palette_mod.DEFAULT_AWNIX_ROLODEX}
    assert "aitheros-shell-next" in by_id
    card = by_id["aitheros-shell-next"]
    assert card["title"] == "AitherOS Shell Next"
    assert card["target"] == "aitheros-shell"
    assert card["kind"] == "app"
    assert card["favorite"] is False

    # Migration from v19 -> v20 adds AitherOS Shell Next on both platform and customer tenants
    for is_cust in (False, True):
        migrated = palette_mod.migrate_rolodex_list([], version=19, customer_tenant=is_cust)
        mig_ids = {it["id"] for it in migrated}
        assert "aitheros-shell-next" in mig_ids

    fake_home = tmp_path / "home"
    local_bin = fake_home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    monkeypatch.setattr(palette_mod.Path, "home", classmethod(lambda cls: fake_home))

    cmd_missing = palette_mod.rolodex_cmd_for_item(card)
    assert "awnix-shell-next" in cmd_missing or "aitheros-shell" in cmd_missing
    assert ("/home/" + "wzns") not in cmd_missing

    (local_bin / "awnix-shell-next").write_text("#!/bin/sh\n", encoding="utf-8")
    cmd_present = palette_mod.rolodex_cmd_for_item(card)
    assert cmd_present == str(local_bin / "awnix-shell-next")


def test_fleet_checkin_registers_shell_next_launcher_desktop_and_optional_binary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    mod = _load_script("awnix_fc_shell_next", CHECKIN_FILE)
    assert "awnix-shell-next" in mod.BIN_FILES
    assert "aitheros-shell" in mod.OPTIONAL_BIN_FILES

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
    assert "bin/awnix-shell-next" in rec["changed_files"]
    assert "desktop/aitheros-shell.desktop" in rec["changed_files"]
    assert (fake_home / ".local" / "bin" / "awnix-shell-next").is_file()
    assert (fake_home / ".local" / "share" / "applications" / "aitheros-shell.desktop").is_file()
    assert rec["shell_next"]["launcher_installed"] is True
    assert rec["shell_next"]["desktop_entry_installed"] is True
    assert rec["shell_next"]["binary_installed"] is False
    assert rec["shell_next"]["status"] == "skipped_not_downloaded"

    # When optional binary is staged under ~/.local/share/aitheros-shell/downloads, checkin syncs it safely
    dl_dir = fake_home / ".local" / "share" / "aitheros-shell" / "downloads"
    dl_dir.mkdir(parents=True)
    staged_bin = dl_dir / "aitheros-shell"
    staged_bin.write_bytes(b"\x7fELF\x02\x01\x01\x00fake-aitheros-shell-binary")

    rc2, rec2 = mod.run_checkin(
        trigger="manual",
        source_dir=LINUX_DIR.parent.parent,
        home=fake_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "")
        if argv and argv[0] in ("systemctl", "hyprctl")
        else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc2 == 0
    assert "lib/aitheros-shell/aitheros-shell" in rec2["changed_files"]
    installed_bin = fake_home / ".local" / "lib" / "aitheros-shell" / "aitheros-shell"
    assert installed_bin.is_file()
    assert installed_bin.read_bytes() == staged_bin.read_bytes()
    assert rec2["shell_next"]["binary_installed"] is True
    assert rec2["shell_next"]["status"] == "ready"
