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
    assert mod.resolve_install_plan("aither/research")["lane"] == "pack"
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

        pk_r = mod.install_item("aither/codegraph", home=home, dry_run=True)
        assert pk_r["commands"][0][1:] == ["pack", "install", "aither/codegraph"]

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
