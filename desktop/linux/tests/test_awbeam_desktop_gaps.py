"""Regression tests for awbeam desktop extension, native XWayland wrapper, Moonlight INI seeder, and hotbar send-all guard."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_extensions as ext_reg  # noqa: E402
import awnix_wm  # noqa: E402


def _load_script(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_awbeam_extension_manifest_valid_and_preserves_stage_exemption(tmp_path: Path):
    mf_path = LINUX_DIR / "extensions" / "awbeam.extension.json"
    assert mf_path.is_file(), f"missing {mf_path}"
    raw = mf_path.read_bytes()
    assert b"\r\n" not in raw, "CRLF detected in awbeam.extension.json"

    data = json.loads(raw.decode("utf-8"))
    ok, errs, norm = ext_reg.validate_manifest(data)
    assert ok and norm is not None, f"awbeam.extension.json failed validation: {errs}"
    assert norm["id"] == "awbeam"
    assert norm["entry"] == "awnix-remote connect"
    assert norm["pack"] == "awbeam"
    assert "pack:awbeam" in norm["capabilities"]
    assert norm["app_id"] == "com.moonlight_stream.Moonlight"
    assert "Moonlight" in norm["alt_classes"]
    assert "awbeam" in norm["alt_classes"]
    assert norm["wm"] == {"stageable": False}
    assert norm["window"]["floating"] is False
    assert norm["smoke_cmd"] == ["awnix-remote", "--self-test"]

    # Also validates cleanly under awnix-doctor check #10 schema validator
    doc_mod = _load_script("awnix_doctor_awbeam_ext_mod", "awnix-doctor")
    doc_errs = doc_mod._validate_extension_manifest_doc(data, dir_name="awbeam")
    assert doc_errs == [], f"awnix-doctor rejected awbeam.extension.json: {doc_errs}"

    # Verify Hyprland rule compilation includes all awbeam classes cleanly
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    conf = ext_reg.compile_hypr_rules(home=fake_home, reload=False, include_bundled=True)
    conf_text = conf.read_text(encoding="utf-8")
    assert "# Extension: awbeam (" in conf_text
    assert r"com\.moonlight_stream\.Moonlight|Moonlight|awbeam" in conf_text

    # Verify awnix_wm still marks all Moonlight/awbeam classes stageable=False even with extension loaded
    for cls in ("com.moonlight_stream.Moonlight", "Moonlight", "awbeam"):
        info = awnix_wm.classify_window(
            {"class": cls, "title": "Desktop - Moonlight", "workspace": {"id": 1, "name": "1"}},
            home=fake_home,
        )
        assert info["role"] == "app"
        assert info["manageable"] is True
        assert info["stageable"] is False, f"{cls} must stay stage-exempt: {info}"
        assert info["extension_id"] == "awbeam"


def test_awbeam_desktop_launchers_force_xwayland_env():
    for fname in ("awbeam.desktop", "aither-remote-desktop.desktop"):
        p = LINUX_DIR / fname
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {fname}"
        text = raw.decode("utf-8")
        assert "Exec=env SDL_VIDEODRIVER=x11 QT_QPA_PLATFORM=xcb awnix-remote connect" in text


def test_sync_native_awbeam_xwayland_wrapper_relocates_elf_and_forces_env(tmp_path: Path):
    mod = _load_script("fc_native_awbeam_mod", "awnix-fleet-checkin")

    # 1. Not installed -> skipped cleanly
    res_skip = mod.sync_native_awbeam_xwayland_wrapper(tmp_path)
    assert res_skip["status"] == "skipped_not_installed"
    assert res_skip["changed"] is False

    # 2. Fake native ELF binary at ~/.local/bin/awbeam
    lbin = tmp_path / ".local" / "bin"
    lbin.mkdir(parents=True)
    awbeam_path = lbin / "awbeam"
    fake_elf = b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 32
    awbeam_path.write_bytes(fake_elf)
    os.chmod(awbeam_path, 0o755)

    # Dry-run does not relocate or overwrite
    res_dry = mod.sync_native_awbeam_xwayland_wrapper(tmp_path, dry_run=True)
    assert res_dry["status"] == "would_wrap"
    assert res_dry["changed"] is True
    assert awbeam_path.read_bytes() == fake_elf
    assert not (lbin / "awbeam.bin").exists()

    # Real run relocates ELF -> awbeam.bin and installs XWayland exec wrapper
    res_wrap = mod.sync_native_awbeam_xwayland_wrapper(tmp_path)
    assert res_wrap["status"] == "wrapped"
    assert res_wrap["changed"] is True
    assert (lbin / "awbeam.bin").read_bytes() == fake_elf
    assert bool(os.stat(lbin / "awbeam.bin").st_mode & stat.S_IXUSR)
    wrapper_text = awbeam_path.read_text(encoding="utf-8")
    assert "SDL_VIDEODRIVER=x11" in wrapper_text
    assert "QT_QPA_PLATFORM=xcb" in wrapper_text
    assert 'exec "$(dirname "$0")/awbeam.bin" "$@"' in wrapper_text
    assert bool(os.stat(awbeam_path).st_mode & stat.S_IXUSR)

    # Second run is a clean idempotent no-op
    res_noop = mod.sync_native_awbeam_xwayland_wrapper(tmp_path)
    assert res_noop["status"] == "up_to_date"
    assert res_noop["changed"] is False

    # Prove live shell execution overrides inherited Wayland session env vars
    (lbin / "awbeam.bin").write_text(
        "#!/usr/bin/env bash\n"
        "printf '%s|%s|%s\\n' \"$SDL_VIDEODRIVER\" \"$QT_QPA_PLATFORM\" \"$*\"\n",
        encoding="utf-8",
    )
    os.chmod(lbin / "awbeam.bin", 0o755)
    run_env = dict(os.environ)
    run_env["SDL_VIDEODRIVER"] = "wayland"
    run_env["QT_QPA_PLATFORM"] = "wayland"
    run_env.pop("AWBEAM_ALLOW_WAYLAND", None)
    proc = subprocess.run([str(awbeam_path), "--version"], env=run_env, capture_output=True, text=True, check=True)
    assert proc.stdout.strip() == "x11|xcb|--version"

    # Custom unmanaged user script is never clobbered
    custom_home = tmp_path / "custom"
    (custom_home / ".local" / "bin").mkdir(parents=True)
    custom_script = custom_home / ".local" / "bin" / "awbeam"
    custom_script.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
    res_custom = mod.sync_native_awbeam_xwayland_wrapper(custom_home)
    assert res_custom["status"] == "skipped_custom_script"
    assert res_custom["changed"] is False
    assert custom_script.read_text(encoding="utf-8") == "#!/bin/sh\necho custom\n"


def test_seed_moonlight_ini_defaults_one_time_migration_preserves_later_user_opt_ins(tmp_path: Path):
    mod = _load_script("fc_moonlight_ini_mod", "awnix-fleet-checkin")

    # 1. Nothing installed -> skipped without writing migration state
    skip = mod.seed_moonlight_ini_defaults(tmp_path)
    assert skip["status"] == "skipped_not_installed"
    assert skip["changed"] is False
    assert not Path(skip["state_path"]).exists()

    # 2. Seed existing native Moonlight.conf (with windowmode=0, missing absolutemouse, certs, and hosts)
    native_conf = tmp_path / ".config" / "Moonlight Game Streaming Project" / "Moonlight.conf"
    native_conf.parent.mkdir(parents=True)
    native_conf.write_text(
        "[General]\n"
        'certificate="@ByteArray(FAKE_CERT_LINE\\nEND)"\n'
        "fps=60\n"
        "uniqueid=db9932548f2da9b9\n"
        "windowmode=0\n\n"
        "[gcmapping]\n"
        "size=0\n\n"
        "[hosts]\n"
        "1\\hostname=DESKTOP-EG38V5F\n"
        "1\\localaddress=100.64.0.8\n"
        "size=1\n",
        encoding="utf-8",
    )

    # Dry-run reports would_migrate without writing conf or state
    dry = mod.seed_moonlight_ini_defaults(tmp_path, dry_run=True)
    assert dry["status"] == "would_migrate"
    assert dry["changed"] is True
    assert dry["changed_targets"] == ["native"]
    assert "windowmode=0" in native_conf.read_text(encoding="utf-8")
    assert not Path(dry["state_path"]).exists()

    # First real run migrates native once while preserving certs/hosts verbatim; flatpak remains unmigrated
    mig1 = mod.seed_moonlight_ini_defaults(tmp_path)
    assert mig1["status"] == "migrated"
    assert mig1["changed"] is True
    assert mig1["changed_targets"] == ["native"]
    assert mig1["targets"]["flatpak"]["status"] == "skipped_not_installed"

    native_after = native_conf.read_text(encoding="utf-8")
    assert "absolutemouse=true\n" in native_after
    assert "windowmode=1\n" in native_after
    assert "windowmode=0\n" not in native_after
    assert 'certificate="@ByteArray(FAKE_CERT_LINE\\nEND)"' in native_after
    assert "1\\hostname=DESKTOP-EG38V5F" in native_after
    assert "1\\localaddress=100.64.0.8" in native_after

    state_doc = json.loads(Path(mig1["state_path"]).read_text(encoding="utf-8"))
    assert state_doc["schema"] == mod.MOONLIGHT_DEFAULTS_SCHEMA
    assert "native" in state_doc["applied_targets"]
    assert "flatpak" not in state_doc["applied_targets"]

    # 3. User later explicitly opts back into windowmode=0 and absolutemouse=false
    user_choice = native_after.replace("windowmode=1\n", "windowmode=0\n").replace(
        "absolutemouse=true\n", "absolutemouse=false\n"
    )
    native_conf.write_text(user_choice, encoding="utf-8")

    # Subsequent checkin MUST NOT overwrite user's explicit opt-in
    mig2 = mod.seed_moonlight_ini_defaults(tmp_path)
    assert mig2["status"] == "already_migrated"
    assert mig2["changed"] is False
    assert mig2["targets"]["native"]["status"] == "already_migrated"
    assert native_conf.read_text(encoding="utf-8") == user_choice

    # 4. Later user installs Flatpak Moonlight -> Flatpak gets seeded once, native still untouched!
    (tmp_path / ".local" / "share" / "flatpak" / "app" / "com.moonlight_stream.Moonlight").mkdir(parents=True)
    mig3 = mod.seed_moonlight_ini_defaults(tmp_path)
    assert mig3["status"] == "migrated"
    assert mig3["changed"] is True
    assert mig3["changed_targets"] == ["flatpak"]
    assert mig3["targets"]["native"]["status"] == "already_migrated"
    assert native_conf.read_text(encoding="utf-8") == user_choice

    fp_conf = (
        tmp_path
        / ".var"
        / "app"
        / "com.moonlight_stream.Moonlight"
        / "config"
        / "Moonlight Game Streaming Project"
        / "Moonlight.conf"
    )
    assert fp_conf.is_file()
    fp_text = fp_conf.read_text(encoding="utf-8")
    assert "[General]\n" in fp_text
    assert "absolutemouse=true\n" in fp_text
    assert "windowmode=1\n" in fp_text


def test_hotbar_send_all_skips_active_moonlight_and_awbeam_streams(monkeypatch: pytest.MonkeyPatch):
    hb = _load_script("awnix_hotbar_send_all_mod", "awnix-mmo-hotbar")

    clients: List[Dict[str, Any]] = [
        {
            "address": "0x101",
            "class": "com.moonlight_stream.Moonlight",
            "title": "Desktop - Moonlight",
            "workspace": {"id": 1, "name": "1"},
            "pinned": False,
        },
        {
            "address": "0x102",
            "class": "Moonlight",
            "title": "Moonlight",
            "workspace": {"id": 1, "name": "1"},
            "pinned": False,
        },
        {
            "address": "0x103",
            "class": "awbeam",
            "title": "DESKTOP-EG38V5F - awbeam",
            "workspace": {"id": 1, "name": "1"},
            "pinned": False,
        },
        {
            "address": "0x201",
            "class": "chromium-browser",
            "title": "Docs",
            "workspace": {"id": 1, "name": "1"},
            "pinned": False,
        },
        {
            "address": "0x202",
            "class": "kitty",
            "title": "shell",
            "workspace": {"id": 1, "name": "1"},
            "pinned": False,
        },
        {
            "address": "0x301",
            "class": "kitty",
            "title": "other ws",
            "workspace": {"id": 2, "name": "2"},
            "pinned": False,
        },
    ]

    eligible = hb._filter_send_all_clients(clients, active_ws=1)
    assert [c["address"] for c in eligible] == ["0x201", "0x202"]

    # End-to-end verification via _direct_dock_action("send-all")
    dispatched: List[tuple] = []
    recorded: List[str] = []

    def fake_hyprctl(*args: str) -> str:
        if args == ("activeworkspace", "-j"):
            return json.dumps({"id": 1})
        dispatched.append(args)
        return "ok"

    monkeypatch.setattr(hb, "_list_hypr_clients", lambda: clients)
    monkeypatch.setattr(hb, "_hyprctl", fake_hyprctl)
    monkeypatch.setattr(hb, "_record_minimized_home", lambda addr, *_a: recorded.append(addr))
    monkeypatch.setattr(hb, "_osd", lambda *_a, **_kw: None)

    res = hb._direct_dock_action("send-all")
    assert res["ok"] is True
    assert res["shelved"] == 2
    assert recorded == ["0x201", "0x202"]
    assert len(dispatched) == 1
    assert dispatched[0][0] == "--batch"
    batch_str = dispatched[0][1]
    assert "0x201" in batch_str and "0x202" in batch_str
    for exempt_addr in ("0x101", "0x102", "0x103", "0x301"):
        assert exempt_addr not in batch_str
