"""Tests for native Aither Studio (Iris x Eusyra) desktop entry, launcher, Rolodex v27, tenant hygiene & fleet checkin."""

from __future__ import annotations

import configparser
import importlib.machinery
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = LINUX_DIR.parent.parent
STUDIO_BIN = LINUX_DIR / "awnix-studio"
STUDIO_DESKTOP = LINUX_DIR / "aither-studio.desktop"
PALETTE_BIN = LINUX_DIR / "awnix-palette"
DESKTOP_BIN = LINUX_DIR / "aither-desktop"
OPEN_APP_BIN = LINUX_DIR / "awnix-open-app"
CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"
ENCASING_SHELL = REPO_ROOT / "apps" / "desk" / "electron" / "encasing-shell.cjs"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_aither_studio_desktop_entry_parses_cleanly_and_is_portable():
    assert STUDIO_DESKTOP.is_file(), f"Missing {STUDIO_DESKTOP}"
    raw = STUDIO_DESKTOP.read_bytes()
    assert b"\r\n" not in raw, "CRLF detected in aither-studio.desktop"
    txt = raw.decode("utf-8")
    assert ("/home/" + "wzns") not in txt
    assert "127.0.0.1" not in txt
    assert ("ae" + "ther") not in txt.lower()
    assert "darkmatter" not in txt.lower()
    assert "saga" not in txt.lower()

    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str  # preserve case per freedesktop spec
    cp.read_string(txt)
    assert "Desktop Entry" in cp
    entry = cp["Desktop Entry"]
    assert entry["Type"] == "Application"
    assert entry["Name"] == "Aither Studio"
    assert "Iris" in entry["GenericName"] and "Eusyra" in entry["GenericName"]
    assert entry["Exec"] == "awnix-studio %U"
    assert entry["Icon"] == "applications-multimedia"
    assert entry["Terminal"] == "false"
    assert "AudioVideo" in entry["Categories"] and "Graphics" in entry["Categories"]
    assert entry["StartupWMClass"] == "awnix-app-aither-studio"


def test_awnix_studio_launcher_auth_awareness_and_self_test(tmp_path: Path):
    assert STUDIO_BIN.is_file(), f"Missing {STUDIO_BIN}"
    raw = STUDIO_BIN.read_bytes()
    assert b"\r\n" not in raw, "CRLF detected in awnix-studio"
    txt = raw.decode("utf-8")
    assert ("/home/" + "wzns") not in txt
    assert ("ae" + "ther") not in txt.lower()

    proc = subprocess.run(
        [sys.executable, str(STUDIO_BIN), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS" in proc.stdout

    mod = _load_mod("awnix_studio_test_mod", STUDIO_BIN)

    # Unauthenticated host -> public cross-device URL (iris.a30.run), never bare 127.0.0.1
    anon_home = tmp_path / "anon"
    anon_home.mkdir()
    assert mod.has_aitherium_auth(home=anon_home) is False
    url_anon = mod.resolve_studio_url(home=anon_home, env={})
    assert url_anon == "https://iris.a30.run"
    assert "127.0.0.1" not in url_anon

    # Signed-in Aitherium host (~/.aither/auth.json) -> iris.aitherium.com/studio?mode=media
    auth_home = tmp_path / "auth"
    (auth_home / ".aither").mkdir(parents=True)
    (auth_home / ".aither" / "auth.json").write_text(
        json.dumps({
            "active_profile": "portal",
            "profiles": {
                "portal": {
                    "token": "tok_aither_valid",
                    "endpoint": "https://idp.aitherium.com",
                    "tenant_id": "tnt_aitherium",
                }
            },
        }),
        encoding="utf-8",
    )
    assert mod.has_aitherium_auth(home=auth_home) is True
    url_auth = mod.resolve_studio_url(home=auth_home, env={})
    assert url_auth == "https://iris.aitherium.com/studio?mode=media"
    assert "127.0.0.1" not in url_auth

    # Explicit --public override and --aitherium override
    assert mod.resolve_studio_url(home=auth_home, force_public=True, env={}) == "https://iris.a30.run"
    assert mod.resolve_studio_url(home=anon_home, force_aitherium=True, env={}) == "https://iris.aitherium.com/studio?mode=media"

    # Loopback-only auth profile must not count as Aitherium SSO
    local_only_home = tmp_path / "local_only"
    (local_only_home / ".aither").mkdir(parents=True)
    (local_only_home / ".aither" / "auth.json").write_text(
        json.dumps({
            "active_profile": "local",
            "profiles": {
                "local": {"token": "tok_local", "endpoint": "http://127.0.0.1:8080"},
            },
        }),
        encoding="utf-8",
    )
    assert mod.has_aitherium_auth(home=local_only_home) is False
    assert mod.resolve_studio_url(home=local_only_home, env={}) == "https://iris.a30.run"


def test_rolodex_v27_aither_studio_card_and_tenant_hygiene(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pal = _load_mod("awnix_palette_studio_test", PALETTE_BIN)
    desk = _load_mod("aither_desktop_studio_test", DESKTOP_BIN)

    assert pal.ROLODEX_SCHEMA_VERSION >= 27
    by_id = {it["id"]: it for it in pal.DEFAULT_AWNIX_ROLODEX}
    assert "aither-studio" in by_id
    card = by_id["aither-studio"]
    assert card["title"] == "Aither Studio"
    assert card["target"] == "aither-studio"
    assert card["deck"] == "Create"
    assert card["favorite"] is True
    assert not card.get("adminOnly", False)
    assert "127.0.0.1" not in card["subtitle"]
    assert "iris.aitherium.com" in card["subtitle"] and "iris.a30.run" in card["subtitle"]

    # Migration from v26 auto-merges aither-studio without dropping custom cards
    v26_items = [
        {"id": "custom-bookmark", "title": "My Custom Tool", "subtitle": "Pinned", "kind": "url", "target": "https://example.com", "deck": "Custom"},
        {"id": "darkmatters", "title": "Dark Matters", "subtitle": "RPG", "kind": "app", "target": "darkmatters", "deck": "Play"},
    ]
    # Platform / awnix0 tenant keeps both aither-studio and darkmatters
    plat_migrated = {it["id"]: it for it in pal.migrate_rolodex_list(v26_items, version=26, customer_tenant=False)}
    assert "aither-studio" in plat_migrated
    assert "custom-bookmark" in plat_migrated
    assert "darkmatters" in plat_migrated

    # Customer tenant (e.g. tnt_garg) keeps Aither Studio (creative studio) while stripping internal Dark Matters / Saga
    cust_migrated = {it["id"]: it for it in pal.migrate_rolodex_list(v26_items, version=26, customer_tenant=True)}
    assert "aither-studio" in cust_migrated
    assert "custom-bookmark" in cust_migrated
    assert "darkmatters" not in cust_migrated
    assert "saga-studio" not in cust_migrated

    # aither-desktop customer tenant hygiene preserves aither-studio.desktop while removing dark-matters.desktop
    fake_garg_home = tmp_path / "garg_home"
    apps_dir = fake_garg_home / ".local" / "share" / "applications"
    apps_dir.mkdir(parents=True)
    (apps_dir / "aither-studio.desktop").write_text(STUDIO_DESKTOP.read_text(encoding="utf-8"), encoding="utf-8")
    (apps_dir / "dark-matters.desktop").write_text("[Desktop Entry]\nType=Application\nName=Dark Matters\nExec=awnix-darkmatters\n", encoding="utf-8")
    cfg_dir = fake_garg_home / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "rolodex.json").write_text(
        json.dumps({"version": pal.ROLODEX_SCHEMA_VERSION, "items": list(pal.DEFAULT_AWNIX_ROLODEX)}),
        encoding="utf-8",
    )
    hygiene = desk.apply_customer_tenant_hygiene(
        {"is_branded": True, "brand": "GargBot", "accent": "#F4B740", "portal_url": "https://garg.aitherium.com"},
        home=fake_garg_home,
    )
    assert (apps_dir / "aither-studio.desktop").is_file()
    assert not (apps_dir / "dark-matters.desktop").exists()
    assert "dark-matters.desktop" in hygiene["removed_desktops"]
    rol_after = json.loads((cfg_dir / "rolodex.json").read_text(encoding="utf-8"))
    ids_after = {it["id"] for it in rol_after["items"]}
    assert "aither-studio" in ids_after
    assert "darkmatters" not in ids_after

    # rolodex_cmd_for_item never returns bare 127.0.0.1 and honors ~/.aither/auth.json when awnix-studio is absent
    signed_home = tmp_path / "signed_home"
    (signed_home / ".aither").mkdir(parents=True)
    (signed_home / ".aither" / "auth.json").write_text(
        json.dumps({"profiles": {"portal": {"token": "tok_ok", "endpoint": "https://idp.aitherium.com"}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(signed_home))
    monkeypatch.setattr(pal.shutil, "which", lambda _name: None)
    cmd_signed = pal.rolodex_cmd_for_item(card)
    assert "https://iris.aitherium.com/studio?mode=media" in cmd_signed
    assert "127.0.0.1" not in cmd_signed

    anon_home = tmp_path / "anon_home"
    anon_home.mkdir()
    monkeypatch.setenv("HOME", str(anon_home))
    cmd_anon = pal.rolodex_cmd_for_item(card)
    assert "https://iris.a30.run" in cmd_anon
    assert "127.0.0.1" not in cmd_anon

    # When ~/.local/bin/awnix-studio is installed, Rolodex launches it directly
    (anon_home / ".local" / "bin").mkdir(parents=True)
    (anon_home / ".local" / "bin" / "awnix-studio").write_text("#!/bin/sh\n", encoding="utf-8")
    cmd_native = pal.rolodex_cmd_for_item(card)
    assert "awnix-studio" in cmd_native
    assert "127.0.0.1" not in cmd_native

    # Quick Control search hit
    hits = {r["id"]: r for r in pal.headless_search("aither studio")}
    assert "ctrl-aither-studio" in hits
    assert "awnix-studio" in hits["ctrl-aither-studio"]["cmd"]


def test_fleet_checkin_open_app_and_desk_parity(tmp_path: Path):
    fc = _load_mod("awnix_fleet_checkin_studio_test", CHECKIN_BIN)
    assert "awnix-studio" in fc.BIN_FILES
    plan = fc._collect_artifact_plan(LINUX_DIR, home=tmp_path)
    labels = {item[4] for item in plan}
    assert "bin/awnix-studio" in labels
    assert "desktop/aither-studio.desktop" in labels

    open_app_txt = OPEN_APP_BIN.read_text(encoding="utf-8")
    assert "https://iris.aitherium.com/*" in open_app_txt

    desk_src = ENCASING_SHELL.read_text(encoding="utf-8")
    m_ver = re.search(r"const ROLODEX_SCHEMA_VERSION = (\d+);", desk_src)
    assert m_ver is not None and int(m_ver.group(1)) >= 11
    assert 'id: "aither-studio"' in desk_src
    assert 'cmd === "app.aither-studio"' in desk_src
    assert "https://iris.aitherium.com/studio?mode=media" in desk_src

    chk = subprocess.run(["node", "--check", str(ENCASING_SHELL)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, chk.stderr
