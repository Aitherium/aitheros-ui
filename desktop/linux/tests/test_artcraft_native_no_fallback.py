"""Unit tests verifying native-only ArtCraft Studio (zero web fallback) & fleet convergence."""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tarfile
import urllib.error

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_script(mod_name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(mod_name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _make_mock_appdir_tar_gz(
    binary_bytes: bytes = b"#!/usr/bin/env bash\necho native-artcraft\n",
    icon_bytes: bytes = b"\x89PNG\r\n\x1a\nmock-icon",
    *,
    evil_symlink: bool = False,
) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        def _add_file(name: str, data: bytes, mode: int = 0o644) -> None:
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            ti.mode = mode
            tf.addfile(ti, io.BytesIO(data))

        _add_file("squashfs-root/AppRun", b"#!/usr/bin/env bash\nexec \"$(dirname \"$0\")/usr/bin/artcraft\" \"$@\"\n", 0o755)
        _add_file("squashfs-root/usr/bin/artcraft", binary_bytes, 0o755)
        _add_file("squashfs-root/usr/share/icons/hicolor/128x128/apps/artcraft.png", icon_bytes, 0o644)
        _add_file("squashfs-root/LICENSE-MIT", b"MIT License\n", 0o644)

        # Safe relative symlink inside AppDir (e.g. shared lib / icon symlink)
        sym = tarfile.TarInfo(name="squashfs-root/artcraft.png")
        sym.type = tarfile.SYMTYPE
        sym.linkname = "usr/share/icons/hicolor/128x128/apps/artcraft.png"
        tf.addfile(sym)

        if evil_symlink:
            bad = tarfile.TarInfo(name="squashfs-root/escape")
            bad.type = tarfile.SYMTYPE
            bad.linkname = "../../../etc/passwd"
            tf.addfile(bad)

    return buf.getvalue()


class _FakeResp:
    def __init__(self, data: bytes, status: int = 200):
        self._buf = io.BytesIO(data)
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_awnix_artcraft_has_zero_web_fallback_and_fails_closed(tmp_path: Path, monkeypatch, capsys):
    src = (LINUX_DIR / "awnix-artcraft").read_text(encoding="utf-8")
    for forbidden in ("--web", "awnix-open-app", "/studio", "chromium", "xdg-open"):
        assert forbidden not in src, f"awnix-artcraft must not contain web fallback token {forbidden!r}"

    ac = _load_script("awnix_artcraft_no_fallback_mod", "awnix-artcraft")
    monkeypatch.setattr(ac.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(ac, "find_native_artcraft_binary", lambda home=None: None)
    monkeypatch.setattr(ac, "_bridge_health", lambda timeout=1.5: {"ok": True, "version": "1.0"})

    exec_calls = []
    monkeypatch.setattr(ac.os, "execv", lambda path, argv: exec_calls.append((path, argv)))

    # --check-runtime MUST fail when native binary is absent, even if bridge is online
    rc_status = ac.main(["--check-runtime"])
    out_status = json.loads(capsys.readouterr().out)
    assert rc_status == 1
    assert out_status["ok"] is False
    assert out_status["native_binary"] is None
    assert out_status["bridge_online"] is True

    # Normal launch MUST fail closed cleanly without invoking browser/open-app
    rc_run = ac.main([])
    captured = capsys.readouterr()
    assert rc_run == 1
    assert "Native ArtCraft Studio binary not found" in captured.err
    assert exec_calls == []


def test_awnix_artcraft_prefers_apprun_and_execs_native_binary(tmp_path: Path, monkeypatch, capsys):
    ac = _load_script("awnix_artcraft_native_exec_mod", "awnix-artcraft")
    apprun = tmp_path / ".local" / "opt" / "artcraft-app" / "squashfs-root" / "AppRun"
    raw_elf = tmp_path / ".local" / "opt" / "artcraft-app" / "squashfs-root" / "usr" / "bin" / "artcraft"
    apprun.parent.mkdir(parents=True, exist_ok=True)
    raw_elf.parent.mkdir(parents=True, exist_ok=True)
    apprun.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    raw_elf.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    os.chmod(apprun, 0o755)
    os.chmod(raw_elf, 0o755)

    assert ac.find_native_artcraft_binary(home=tmp_path) == apprun

    monkeypatch.setattr(ac.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(ac, "_bridge_health", lambda timeout=1.5: None)
    monkeypatch.setattr(ac, "ensure_bridge_running", lambda: False)

    rc_status = ac.main(["--status"])
    out_status = json.loads(capsys.readouterr().out)
    assert rc_status == 0
    assert out_status["ok"] is True
    assert out_status["native_binary"] == str(apprun)

    exec_calls = []
    monkeypatch.setattr(ac.os, "execv", lambda path, argv: exec_calls.append((path, argv)))
    rc_run = ac.main(["--project", "demo"])
    assert rc_run == 0
    assert exec_calls == [(str(apprun), [str(apprun), "--project", "demo"])]


def test_awnix_palette_has_no_artcraft_web_fallback_or_duplicate_key():
    pal_src = (LINUX_DIR / "awnix-palette").read_text(encoding="utf-8")
    assert "http://127.0.0.1:12345/studio" not in pal_src
    assert "http://127.0.0.1:9446/studio?tab=craft" not in pal_src
    assert pal_src.count('"artcraft": str(_bin / "awnix-artcraft")') == 1


def test_fleet_checkin_sync_artcraft_native_remote_idempotent_and_safe(tmp_path: Path):
    fc = _load_script("awnix_fleet_checkin_artcraft_native_mod", "awnix-fleet-checkin")
    tar_bytes = _make_mock_appdir_tar_gz()
    tar_sha = hashlib.sha256(tar_bytes).hexdigest()
    tar_url = "https://example.invalid/artcraft-linux-x86_64.tar.gz"
    sha_url = f"{tar_url}.sha256"

    fetch_log = []

    def fake_opener(req, timeout):
        url = req.full_url
        fetch_log.append(url)
        if url == sha_url:
            return _FakeResp(f"{tar_sha}  artcraft-linux-x86_64.tar.gz\n".encode("utf-8"))
        if url == tar_url:
            return _FakeResp(tar_bytes)
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    # First convergence installs AppDir, portable $HOME wrapper, and icon
    res1 = fc.sync_artcraft_native(
        tmp_path,
        tar_url=tar_url,
        http_opener=fake_opener,
        arch="x86_64",
        is_root=False,
        is_wsl=False,
    )
    assert res1["status"] == "converged"
    assert res1["changed"] is True
    assert res1["sha256"] == tar_sha

    wrapper = tmp_path / ".local" / "bin" / "artcraft"
    assert wrapper.is_file()
    assert wrapper.read_text(encoding="utf-8") == fc.ARTCRAFT_WRAPPER_CONTENT
    assert stat.S_IMODE(wrapper.stat().st_mode) & 0o111
    assert (tmp_path / ".local" / "opt" / "artcraft-app" / "squashfs-root" / "artcraft.png").is_symlink()
    assert (tmp_path / ".local" / "share" / "icons" / "hicolor" / "128x128" / "apps" / "artcraft.png").is_file()

    # Second run checks only .sha256 and skips tarball download completely
    fetch_log.clear()
    res2 = fc.sync_artcraft_native(
        tmp_path,
        tar_url=tar_url,
        http_opener=fake_opener,
        arch="x86_64",
        is_root=False,
        is_wsl=False,
    )
    assert res2["status"] == "up_to_date"
    assert res2["changed"] is False
    assert fetch_log == [sha_url]

    # Corrupted/hardcoded wrapper is repaired even if remote returns 404
    wrapper.write_text("#!/usr/bin/env bash\nexec /home/olduser/.local/opt/artcraft-app/squashfs-root/AppRun \"$@\"\n", encoding="utf-8")

    def not_found_opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)

    res3 = fc.sync_artcraft_native(
        tmp_path,
        tar_url=tar_url,
        http_opener=not_found_opener,
        arch="x86_64",
        is_root=False,
        is_wsl=False,
    )
    assert res3["status"] == "converged"
    assert res3["remote_status"] == "release_not_published"
    assert "bin/artcraft" in res3["changed_files"]
    assert wrapper.read_text(encoding="utf-8") == fc.ARTCRAFT_WRAPPER_CONTENT

    # Checksum mismatch or symlink escape refuses swap and preserves existing AppDir
    bad_tar = _make_mock_appdir_tar_gz(binary_bytes=b"tampered", evil_symlink=True)
    bad_sha = hashlib.sha256(bad_tar).hexdigest()

    def bad_sha_opener(req, timeout):
        if req.full_url == sha_url:
            return _FakeResp(f"{'0' * 64}  artcraft-linux-x86_64.tar.gz\n".encode("utf-8"))
        return _FakeResp(bad_tar)

    res_bad_sha = fc.sync_artcraft_native(
        tmp_path,
        tar_url=tar_url,
        http_opener=bad_sha_opener,
        arch="x86_64",
        is_root=False,
        is_wsl=False,
    )
    assert res_bad_sha["status"] == "error"
    assert "sha256_mismatch" in res_bad_sha["error"]

    def evil_sym_opener(req, timeout):
        if req.full_url == sha_url:
            return _FakeResp(f"{bad_sha}  artcraft-linux-x86_64.tar.gz\n".encode("utf-8"))
        return _FakeResp(bad_tar)

    res_evil = fc.sync_artcraft_native(
        tmp_path,
        tar_url=tar_url,
        http_opener=evil_sym_opener,
        arch="x86_64",
        is_root=False,
        is_wsl=False,
    )
    assert res_evil["status"] == "error"
    assert "invalid_archive" in res_evil["error"]
    assert (tmp_path / ".local" / "opt" / "artcraft-app" / "squashfs-root" / "usr" / "bin" / "artcraft").read_bytes() == b"#!/usr/bin/env bash\necho native-artcraft\n"


def test_fleet_checkin_sync_artcraft_native_local_tar_and_host_guards(tmp_path: Path):
    fc = _load_script("awnix_fleet_checkin_artcraft_guards_mod", "awnix-fleet-checkin")
    assert fc.sync_artcraft_native(tmp_path, arch="aarch64", is_root=False, is_wsl=False)["status"] == "skipped_unsupported_arch"
    assert fc.sync_artcraft_native(tmp_path, arch="x86_64", is_root=True, is_wsl=False)["status"] == "skipped_root"
    assert fc.sync_artcraft_native(tmp_path, arch="x86_64", is_root=False, is_wsl=True)["status"] == "skipped_headless_wsl"

    tar_file = tmp_path / "artcraft-linux-x86_64.tar.gz"
    tar_bytes = _make_mock_appdir_tar_gz(binary_bytes=b"local-seed-binary")
    tar_file.write_bytes(tar_bytes)
    Path(f"{tar_file}.sha256").write_text(f"{hashlib.sha256(tar_bytes).hexdigest()}  artcraft-linux-x86_64.tar.gz\n", encoding="utf-8")

    res = fc.sync_artcraft_native(
        tmp_path / "home",
        local_tar_path=tar_file,
        allow_remote=False,
        arch="x86_64",
        is_root=False,
        is_wsl=False,
    )
    assert res["status"] == "converged"
    assert res["mode"] == "local"
    assert (tmp_path / "home" / ".local" / "bin" / "artcraft").is_file()
