"""Tests for awnix-install user-space routing, GitHub release binary extraction, and Quadlets."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tarfile
import tempfile
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent
INSTALL_BIN = LINUX_DIR / "awnix-install"
INSTALL_DESKTOP = LINUX_DIR / "awnix-install.desktop"


def _load_install():
    loader = importlib.machinery.SourceFileLoader("awnix_install_mod", str(INSTALL_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_lane_routing_all_5_user_space_lanes():
    mod = _load_install()
    assert mod.resolve_install_plan("obsidian")["lane"] == "flatpak"
    assert mod.resolve_install_plan("org.kde.krita")["lane"] == "flatpak"
    assert mod.resolve_install_plan("btop")["lane"] == "ghbin"
    assert mod.resolve_install_plan("lazygit")["lane"] == "ghbin"
    assert mod.resolve_install_plan("lazydocker")["lane"] == "ghbin"
    assert mod.resolve_install_plan("fd")["lane"] == "ghbin"
    assert mod.resolve_install_plan("mise")["lane"] == "ghbin"
    assert mod.resolve_install_plan("node")["lane"] == "mise"
    assert mod.resolve_install_plan("python")["lane"] == "mise"
    assert mod.resolve_install_plan("rust")["lane"] == "mise"
    assert mod.resolve_install_plan("go")["lane"] == "mise"
    assert mod.resolve_install_plan("ruff")["lane"] == "uv"
    for slug in ("deep-research", "codegraph", "edge-voice", "aither-core", "opencopilot-dev"):
        plan = mod.resolve_install_plan(slug)
        assert plan["lane"] == "pack" and plan["target"] == slug
    assert mod.resolve_install_plan("aither/research")["lane"] == "pack"
    assert mod.resolve_install_plan("aither/research")["target"] == "deep-research"
    assert mod.resolve_install_plan("aither/codegraph")["target"] == "codegraph"
    assert mod.resolve_install_plan("aither/voice")["target"] == "edge-voice"
    assert mod.resolve_install_plan("https://example.org")["lane"] == "webapp"
    assert mod.resolve_install_plan("qdrant")["lane"] == "quadlet"
    assert mod.resolve_install_plan("redis")["lane"] == "quadlet"


def test_flatpak_mise_uv_pack_webapp_dry_run_commands():
    mod = _load_install()
    with tempfile.TemporaryDirectory(prefix="awnix-inst-") as td:
        home = Path(td)
        fp = mod.install_item("obsidian", home=home, dry_run=True)
        assert fp["ok"] is True
        assert ["flatpak", "remote-add", "--user", "--if-not-exists", "flathub", mod.FLATHUB_REPO_URL] in fp["commands"]
        assert ["flatpak", "install", "--user", "-y", "flathub", "md.obsidian.Obsidian"] in fp["commands"]

        uv_r = mod.install_item("ruff", home=home, dry_run=True)
        assert uv_r["commands"] == [["uv", "tool", "install", "ruff"]]

        pk_r = mod.install_item("codegraph", home=home, dry_run=True)
        assert pk_r["commands"][0][1:] == ["pack", "install", "codegraph"]

        pk_legacy = mod.install_item("aither/codegraph", home=home, dry_run=True)
        assert pk_legacy["commands"][0][1:] == ["pack", "install", "codegraph"]

        wa_r = mod.install_item("https://app.example.com", home=home, dry_run=True)
        assert wa_r["commands"][0][1:] == ["install", "https://app.example.com"]


def test_github_release_binary_install_and_remove():
    mod = _load_install()
    with tempfile.TemporaryDirectory(prefix="awnix-ghbin-") as td:
        home = Path(td)
        for tool in ("btop", "lazygit", "lazydocker", "fd", "mise"):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                payload = f"#!/bin/sh\necho {tool} 1.0.0\n".encode("utf-8")
                ti = tarfile.TarInfo(f"nested/{tool}")
                ti.size = len(payload)
                tf.addfile(ti, io.BytesIO(payload))
            spec = mod.GITHUB_RELEASE_SPECS[tool]
            pat_x64 = spec["patterns"]["x86_64"][0]
            pat_arm = spec["patterns"]["aarch64"][0]
            fake_rel = {
                "tag_name": "v1.0.0",
                "assets": [
                    {"name": f"{tool}_1.0.0_{pat_x64}", "browser_download_url": "https://example.invalid/x64.tar.gz"},
                    {"name": f"{tool}_1.0.0_{pat_arm}", "browser_download_url": "https://example.invalid/arm.tar.gz"},
                ],
            }
            with mock.patch.object(
                mod,
                "_extract_binary_from_archive",
                wraps=mod._extract_binary_from_archive,
            ):
                # Override archive name check if .tbz in mock by passing tar.gz asset matching suffix
                if pat_x64.endswith(".tbz"):
                    tbz_buf = io.BytesIO()
                    with tarfile.open(fileobj=tbz_buf, mode="w:bz2") as tf2:
                        payload = f"#!/bin/sh\necho {tool}\n".encode("utf-8")
                        ti2 = tarfile.TarInfo(f"bin/{tool}")
                        ti2.size = len(payload)
                        tf2.addfile(ti2, io.BytesIO(payload))
                    raw_bytes = tbz_buf.getvalue()
                else:
                    raw_bytes = buf.getvalue()
                res = mod.install_github_release_binary(
                    tool,
                    home=home,
                    fetch_json=lambda _u, rel=fake_rel: rel,
                    fetch_bytes=lambda _u, rb=raw_bytes: rb,
                )
            assert res["ok"] is True
            dest = home / ".local/bin" / tool
            assert dest.is_file() and os.access(dest, os.X_OK)

        rm = mod.remove_item("btop", home=home)
        assert rm["ok"] is True
        assert not (home / ".local/bin/btop").exists()


def test_quadlet_write_and_self_test_and_desktop():
    mod = _load_install()
    assert mod.self_test() == 0
    assert len(mod.search_catalog("btop")) >= 1

    with tempfile.TemporaryDirectory(prefix="awnix-quad-") as td:
        home = Path(td)
        with mock.patch.object(mod, "_run_cmd", return_value=(0, "ok")) as mrun:
            res = mod.install_item("redis", home=home, dry_run=False)
        assert res["ok"] is True
        cfile = home / ".config/containers/systemd/redis.container"
        assert cfile.is_file() and "redis:7-alpine" in cfile.read_text(encoding="utf-8")
        assert mrun.call_count == 2

    legacy_home = "/home/" + "wzns"
    dt = INSTALL_DESKTOP.read_text(encoding="utf-8")
    assert "Exec=awnix-install --gui" in dt
    assert legacy_home not in dt
    assert "Ae" + "ther" not in dt
    src = INSTALL_BIN.read_text(encoding="utf-8")
    assert legacy_home not in src
    assert "Ae" + "ther" not in src
    assert "\r\n" not in src


def test_multi_target_install_and_remove_cli(capsys):
    mod = _load_install()
    assert mod.main(["--dry-run", "--json", "btop", "lazygit", "lazydocker", "mise"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert [r["tool"] for r in payload["results"]] == ["btop", "lazygit", "lazydocker", "mise"]

    assert mod.main(["--dry-run", "--json", "remove", "btop", "lazygit"]) == 0
    rm_payload = json.loads(capsys.readouterr().out)
    assert rm_payload["ok"] is True
    assert [r["target"] for r in rm_payload["results"]] == ["btop", "lazygit"]


def test_webapp_slug_matching_for_presence_and_remove():
    mod = _load_install()
    assert mod._webapp_slug("https://www.openaw.org/") == "www-openaw-org"
    openaw_item = mod.CATALOG_BY_ID["openaw-web"]
    assert mod._is_item_present(openaw_item, {"www-openaw-org"}) is True
    assert mod._is_item_present(openaw_item, {"other-app"}) is False

    rm = mod.remove_item("openaw-web", dry_run=True)
    assert rm["ok"] is True
    assert rm["commands"][0][-2:] == ["remove", "www-openaw-org"]


def test_official_proton_mail_install_sha512_guard_and_rolodex():
    import hashlib
    import pytest

    mod = _load_install()
    assert mod.resolve_install_plan("proton-mail")["lane"] == "official"
    assert mod.resolve_install_plan("protonmail") == {
        "name": "proton-mail",
        "lane": "official",
        "target": "proton-mail",
        "title": "Proton Mail",
    }
    assert mod.CATALOG[0]["id"] == "proton-mail"
    assert mod.CATALOG[0]["lane"] == "official"

    fake_rpm = b"FAKE_PROTON_MAIL_RPM_PAYLOAD_1_16_1"
    good_sha512 = hashlib.sha512(fake_rpm).hexdigest()
    fake_manifest = {
        "Releases": [
            {
                "CategoryName": "Stable",
                "Version": "1.16.1",
                "ReleaseDate": "2026-11-02",
                "File": [
                    {
                        "Identifier": ".rpm (Fedora/RHEL)",
                        "Url": "https://proton.me/download/mail/linux/1.16.1/ProtonMail-desktop-beta.rpm",
                        "Sha512CheckSum": good_sha512,
                    }
                ],
            }
        ]
    }

    def fake_extract(_rpm: Path, out: Path) -> None:
        app_dir = out / "usr/lib/proton-mail"
        app_dir.mkdir(parents=True)
        (app_dir / "Proton Mail Beta").write_text("#!/bin/sh\necho proton-mail\n", encoding="utf-8")
        (app_dir / "chrome-sandbox").write_bytes(b"sandbox")
        pix = out / "usr/share/pixmaps"
        pix.mkdir(parents=True)
        (pix / "proton-mail.png").write_bytes(b"\x89PNG\r\n\x1a\nPROTON")

    with tempfile.TemporaryDirectory(prefix="awnix-proton-") as td:
        home = Path(td)
        # Dry-run succeeds without network
        dr = mod.install_item("proton-mail", home=home, dry_run=True)
        assert dr["ok"] is True and dr["lane"] == "official"

        # Bad SHA-512 must fail closed
        with pytest.raises(RuntimeError, match="SHA-512 verification failed"):
            mod.install_official_app(
                "proton-mail",
                home=home,
                fetch_json=lambda _u: fake_manifest,
                fetch_bytes=lambda _u: b"TAMPERED_BYTES",
                extract_fn=fake_extract,
            )

        # Valid SHA-512 installs user-space bundle + Wayland wrapper + desktop + icon
        res = mod.install_official_app(
            "proton-mail",
            home=home,
            fetch_json=lambda _u: fake_manifest,
            fetch_bytes=lambda _u: fake_rpm,
            extract_fn=fake_extract,
        )
        assert res["ok"] is True and res["version"] == "1.16.1"
        wrapper = home / ".local/bin/proton-mail"
        assert wrapper.is_file() and os.access(wrapper, os.X_OK)
        assert "--disable-features=WaylandLinuxDrmSyncobj" in wrapper.read_text(encoding="utf-8")
        assert (home / ".local/opt/proton-mail/.awnix-official.json").is_file()
        assert (home / ".local/share/applications/proton-mail.desktop").is_file()
        assert (home / ".local/share/icons/hicolor/256x256/apps/proton-mail.png").is_file()

        inst = mod.list_installed(home=home)
        assert any(it["id"] == "proton-mail" and it["lane"] == "official" for it in inst)
        assert mod._is_item_present(mod.CATALOG_BY_ID["proton-mail"], set(), home=home) is True

        rm = mod.remove_item("proton-mail", home=home)
        assert rm["ok"] is True
        assert not (home / ".local/opt/proton-mail").exists()
        assert not wrapper.exists()

    # Verify Rolodex schema migration + launcher + desktop file hygiene
    pal_loader = importlib.machinery.SourceFileLoader("awnix_palette_proton_test", str(LINUX_DIR / "awnix-palette"))
    pal_spec = importlib.util.spec_from_loader(pal_loader.name, pal_loader)
    assert pal_spec is not None
    pal_mod = importlib.util.module_from_spec(pal_spec)
    pal_loader.exec_module(pal_mod)
    assert pal_mod.ROLODEX_SCHEMA_VERSION >= 12
    migrated = pal_mod.migrate_rolodex_list([], version=11, customer_tenant=False)
    assert any(it["id"] == "proton-mail" for it in migrated)

    launcher_src = (LINUX_DIR / "awnix-proton-mail").read_text(encoding="utf-8")
    desktop_src = (LINUX_DIR / "proton-mail.desktop").read_text(encoding="utf-8")
    assert "\r\n" not in launcher_src and "\r\n" not in desktop_src
    assert "/home/wzns" not in launcher_src and "/home/wzns" not in desktop_src
    assert "Exec=awnix-proton-mail %U" in desktop_src


def test_postgres_quadlet_generates_random_0600_secret_env_file():
    import stat

    mod = _load_install()
    src = INSTALL_BIN.read_text(encoding="utf-8")
    assert "POSTGRES_PASSWORD=aither" not in src

    with tempfile.TemporaryDirectory(prefix="awnix-pg-1-") as td1, tempfile.TemporaryDirectory(prefix="awnix-pg-2-") as td2:
        home1 = Path(td1)
        home2 = Path(td2)

        # Dry run must not write postgres.env or postgres.container
        dr = mod.install_item("postgres", home=home1, dry_run=True)
        assert dr["ok"] is True and dr["lane"] == "quadlet"
        env1 = home1 / ".config/containers/systemd/postgres.env"
        unit1 = home1 / ".config/containers/systemd/postgres.container"
        assert not env1.exists()
        assert not unit1.exists()

        # Real install generates random 0600 env file + EnvironmentFile unit
        with mock.patch.object(mod, "_run_cmd", return_value=(0, "ok")):
            r1 = mod.install_item("postgres", home=home1, dry_run=False)
            assert r1["ok"] is True
            assert env1.is_file()
            assert unit1.is_file()
            unit_txt = unit1.read_text(encoding="utf-8")
            assert "EnvironmentFile=%h/.config/containers/systemd/postgres.env" in unit_txt
            assert "POSTGRES_PASSWORD=aither" not in unit_txt
            assert stat.S_IMODE(env1.stat().st_mode) == 0o600
            env_txt1 = env1.read_text(encoding="utf-8").strip()
            assert env_txt1.startswith("POSTGRES_PASSWORD=")
            pw1 = env_txt1.split("=", 1)[1]
            assert len(pw1) >= 32 and pw1 != "aither"

            # Re-install is idempotent (preserves existing password & 0600 perms)
            r1_again = mod.install_item("postgres", home=home1, dry_run=False)
            assert r1_again["ok"] is True
            assert env1.read_text(encoding="utf-8").strip() == env_txt1
            assert stat.S_IMODE(env1.stat().st_mode) == 0o600

            # Separate home gets a distinct random password
            r2 = mod.install_item("postgres", home=home2, dry_run=False)
            assert r2["ok"] is True
            env2 = home2 / ".config/containers/systemd/postgres.env"
            pw2 = env2.read_text(encoding="utf-8").strip().split("=", 1)[1]
            assert len(pw2) >= 32 and pw2 != pw1 and pw2 != "aither"


