"""Regression tests for Wave 3C native awnix-awcode smart launcher and :47940 awpack/awcode API."""
from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _make_awcode_tarball(root_name: str = "awcode-1.150.0.1-linux-x64", payload: bytes = b"#!/bin/sh\necho 'awcode 1.150.0.1'\n") -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(name=f"{root_name}/bin/awcode")
        info.size = len(payload)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(payload))
    return buf.getvalue()


def test_awcode_binary_discovery_and_self_recursion_guard(tmp_path: Path):
    awc = _load("awnix_awcode_test_1", "awnix-awcode")

    # Empty home + empty PATH -> None
    assert awc.find_awcode_binary(home=tmp_path, path_env="", env={}) is None

    # Symlink pointing back to awnix-awcode itself must be rejected
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    self_link = bin_dir / "awcode"
    self_link.symlink_to(LINUX_DIR / "awnix-awcode")
    assert awc.find_awcode_binary(home=tmp_path, path_env="", env={}) is None
    self_link.unlink()

    # ~/.local/opt/awcode/bin/awcode discovered cleanly
    opt_bin = tmp_path / ".local" / "opt" / "awcode" / "bin" / "awcode"
    opt_bin.parent.mkdir(parents=True)
    opt_bin.write_text("#!/bin/sh\necho '1.150.0.1'\n", encoding="utf-8")
    opt_bin.chmod(0o755)
    found = awc.find_awcode_binary(home=tmp_path, path_env="", env={})
    assert found == opt_bin
    assert awc.get_installed_version(found) == "1.150.0.1"

    # ~/.local/bin/awcode takes precedence over ~/.local/opt/awcode
    local_bin = bin_dir / "awcode"
    local_bin.write_text("#!/bin/sh\necho 'awcode 0.2.0'\n", encoding="utf-8")
    local_bin.chmod(0o755)
    assert awc.find_awcode_binary(home=tmp_path, path_env="", env={}) == local_bin


def test_awcode_fallback_to_awdesk_terminal_when_uninstalled(tmp_path: Path):
    awc = _load("awnix_awcode_test_2", "awnix-awcode")
    mode, cmd = awc.build_fallback_cmd(home=tmp_path, path_env="")
    assert mode == "fallback_awdesk"
    assert cmd == ["awdesk", "terminal", "--awsh", "--title", "AwCode"]

    # Local ~/.local/bin/awdesk preferred when present
    awdesk_p = tmp_path / ".local" / "bin" / "awdesk"
    awdesk_p.parent.mkdir(parents=True)
    awdesk_p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    awdesk_p.chmod(0o755)
    mode2, cmd2 = awc.build_fallback_cmd(workspace_dir="/tmp/proj", home=tmp_path, path_env="")
    assert mode2 == "fallback_awdesk"
    assert cmd2 == [str(awdesk_p), "terminal", "--awsh", "--title", "AwCode", "--cwd", "/tmp/proj"]


def test_awcode_singleton_recall_debounce_and_new_window(tmp_path: Path):
    awc = _load("awnix_awcode_test_3", "awnix-awcode")
    opt_bin = tmp_path / ".local" / "bin" / "awcode"
    opt_bin.parent.mkdir(parents=True)
    opt_bin.write_text("#!/bin/sh\necho '0.1.0'\n", encoding="utf-8")
    opt_bin.chmod(0o755)

    focused: list[str] = []
    fake_wm = SimpleNamespace(
        hypr_json=lambda args: {"id": 2} if args == ["activeworkspace"] else [],
        is_special_workspace=lambda _c: False,
        focus_or_raise=lambda addr, **_kw: focused.append(addr),
    )
    live_clients = [
        {"address": "0xaa", "class": "firefox", "title": "Docs", "workspace": {"id": 1, "name": "1"}},
        {"address": "0xbb", "class": "awcode", "title": "AwCode — repo", "workspace": {"id": 3, "name": "3"}},
    ]
    spawned: list[list[str]] = []

    # 1. Existing window is recalled instead of spawning duplicate
    res_rec = awc.launch_awcode(
        home=tmp_path,
        path_env="",
        clients=live_clients,
        wm_mod=fake_wm,
        spawner=lambda argv, _e: (spawned.append(argv), True)[1],
        lock_dir=tmp_path / "locks",
        env={},
    )
    assert res_rec["ok"] is True and res_rec["action"] == "recalled" and res_rec["address"] == "0xbb"
    assert focused == ["0xbb"]
    assert spawned == []

    # 2. Without live window: first launch spawns, rapid 2nd launch within 1.5s is debounced
    res_1 = awc.launch_awcode(
        home=tmp_path,
        path_env="",
        clients=[],
        wm_mod=fake_wm,
        spawner=lambda argv, _e: (spawned.append(argv), True)[1],
        debounce_s=1.5,
        lock_dir=tmp_path / "locks",
        env={},
    )
    assert res_1["ok"] is True and res_1["action"] == "launched" and res_1["spawned"] is True
    assert len(spawned) == 1

    res_2 = awc.launch_awcode(
        home=tmp_path,
        path_env="",
        clients=[],
        wm_mod=fake_wm,
        spawner=lambda argv, _e: (spawned.append(argv), True)[1],
        debounce_s=1.5,
        lock_dir=tmp_path / "locks",
        env={},
    )
    assert res_2["ok"] is True and res_2["action"] == "debounced" and res_2["spawned"] is False
    assert len(spawned) == 1

    # 3. --new-window bypasses singleton recall AND debounce
    res_nw = awc.launch_awcode(
        new_window=True,
        home=tmp_path,
        path_env="",
        clients=live_clients,
        wm_mod=fake_wm,
        spawner=lambda argv, _e: (spawned.append(argv), True)[1],
        debounce_s=1.5,
        lock_dir=tmp_path / "locks",
        env={},
    )
    assert res_nw["ok"] is True and res_nw["action"] == "launched" and "--new-window" in res_nw["cmd"]
    assert len(spawned) == 2


def test_awcode_update_and_install_awpack_first_then_verified_github_release(tmp_path: Path):
    awc = _load("awnix_awcode_test_4", "awnix-awcode")

    # 1. awpack-first check & install when awcode is in signed repo-index.json
    fake_awpack = tmp_path / ".local" / "bin" / "awpack"
    fake_awpack.parent.mkdir(parents=True)
    fake_awpack.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_awpack.chmod(0o755)
    calls: list[list[str]] = []

    def fake_awpack_runner(cmd, _timeout):
        calls.append(list(cmd))
        if "list" in cmd:
            return 0, json.dumps([{"name": "awcode", "kind": "app", "version": "1.150.0.2"}]), ""
        if "upgrade" in cmd:
            return 0, json.dumps({"ok": True, "upgraded": ["awcode"]}), ""
        return 0, "[]", ""

    cu_ap = awc.check_update(home=tmp_path, awpack_runner=fake_awpack_runner)
    assert cu_ap["source"] == "awpack" and cu_ap["latest_version"] == "1.150.0.2" and cu_ap["update_available"] is True

    inst_ap = awc.install_or_upgrade(home=tmp_path, dry_run=True, awpack_runner=fake_awpack_runner)
    assert inst_ap["ok"] is True and inst_ap["source"] == "awpack" and inst_ap["dry_run"] is True
    assert any("--package" in c and "awcode" in c and "--dry-run" in c for c in calls)

    # 2. GitHub Aitherium/awcode fallback with linux-x64.json + mandatory SHA256SUMS.txt
    tar_bytes = _make_awcode_tarball()
    tar_sha = hashlib.sha256(tar_bytes).hexdigest()
    release_doc = {
        "tag_name": "v0.1.0",
        "html_url": "https://github.com/Aitherium/awcode/releases/tag/v0.1.0",
        "assets": [
            {"name": "linux-x64.json", "browser_download_url": "https://example.invalid/linux-x64.json"},
            {"name": "SHA256SUMS.txt", "browser_download_url": "https://example.invalid/SHA256SUMS.txt"},
            {"name": "awcode-1.150.0.1-linux-x64.AppImage", "browser_download_url": "https://example.invalid/awcode.AppImage"},
            {"name": "awcode-1.150.0.1-linux-x64.tar.gz", "browser_download_url": "https://example.invalid/awcode.tar.gz"},
        ],
    }

    def fake_fetch_json(url, _timeout):
        if url.endswith("linux-x64.json"):
            return {"productVersion": "1.150.0.1", "name": "1.150.0.1"}
        return release_doc

    def fake_fetch_bytes(url, _timeout):
        if url.endswith("SHA256SUMS.txt"):
            return f"{tar_sha}  awcode-1.150.0.1-linux-x64.tar.gz\n".encode("utf-8")
        return tar_bytes

    def empty_awpack(_cmd, _timeout):
        return 0, "[]", ""

    cu_gh = awc.check_update(home=tmp_path, awpack_runner=empty_awpack, fetch_json=fake_fetch_json)
    assert cu_gh["source"] == "github_release"
    assert cu_gh["latest_version"] == "1.150.0.1"
    assert cu_gh["asset_name"] == "awcode-1.150.0.1-linux-x64.tar.gz"
    assert cu_gh["checksum_asset"] == "SHA256SUMS.txt"
    assert cu_gh["sha256_available"] is True

    # Tampered SHA-256 must fail closed
    bad_inst = awc.install_or_upgrade(
        home=tmp_path,
        awpack_runner=empty_awpack,
        fetch_json=fake_fetch_json,
        fetch_bytes=lambda url, _t: b"0" * 64 + b"  awcode-1.150.0.1-linux-x64.tar.gz\n" if url.endswith("SHA256SUMS.txt") else tar_bytes,
    )
    assert bad_inst["ok"] is False and bad_inst["error"] == "sha256_mismatch"

    # Missing SHA256SUMS.txt must fail closed
    rel_no_csum = {
        "tag_name": "v0.1.0",
        "assets": [{"name": "awcode-1.150.0.1-linux-x64.tar.gz", "browser_download_url": "https://example.invalid/awcode.tar.gz"}],
    }
    no_csum_inst = awc.install_or_upgrade(
        home=tmp_path,
        awpack_runner=empty_awpack,
        fetch_json=lambda _u, _t: rel_no_csum,
        fetch_bytes=fake_fetch_bytes,
    )
    assert no_csum_inst["ok"] is False and no_csum_inst["error"] == "sha256_manifest_missing"

    # Valid SHA-256 installs full bundle under ~/.local/opt/awcode and symlinks ~/.local/bin/awcode
    ok_inst = awc.install_or_upgrade(
        home=tmp_path,
        awpack_runner=empty_awpack,
        fetch_json=fake_fetch_json,
        fetch_bytes=fake_fetch_bytes,
    )
    assert ok_inst["ok"] is True and ok_inst["sha256"] == tar_sha
    assert (tmp_path / ".local" / "bin" / "awcode").is_symlink()
    assert (tmp_path / ".local" / "opt" / "awcode" / "bin" / "awcode").is_file()
    assert awc.get_installed_version(tmp_path / ".local" / "bin" / "awcode") == "1.150.0.1"


def test_uprize_desktop_awpack_and_awcode_4_tier_ladder_and_delegation(tmp_path: Path, monkeypatch):
    up = _load("awnix_uprize_awpack_mod", "awnix-uprize-desktop")
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")

    sample_snapshot = {
        "ok": True,
        "awpack_available": True,
        "repo_signed_verified": True,
        "repos": [{"id": "aitherium-official", "enabled": True, "synced": True}],
        "packages": [
            {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.0.0", "available_version": "1.1.0"},
            {"name": "awdk", "kind": "brick", "installed_version": "0.9.0", "available_version": "0.10.0"},
            {"name": "awcode", "kind": "app", "installed_version": "0.1.0", "available_version": "0.2.0"},
        ],
        "updates": [
            {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.0.0", "available_version": "1.1.0", "is_upgrade": True},
            {"name": "awdk", "kind": "brick", "installed_version": "0.9.0", "available_version": "0.10.0", "is_upgrade": True},
            {"name": "awcode", "kind": "app", "installed_version": "0.1.0", "available_version": "0.2.0", "is_upgrade": True},
        ],
        "updates_count": 3,
        "holds": {},
    }

    fake_calls: list[tuple[str, dict]] = []

    fake_mgr = SimpleNamespace(
        get_awpack_status=lambda **kw: (fake_calls.append(("status", kw)), dict(sample_snapshot))[1],
        check_updates=lambda **kw: (fake_calls.append(("check", kw)), dict(sample_snapshot))[1],
        upgrade_packages=lambda **kw: (fake_calls.append(("upgrade", kw)), {"ok": True, "applied_count": 1, "mode": "plan" if kw.get("dry_run") else "apply", "packages": kw.get("packages") or []})[1],
        hold_package=lambda pkg, **kw: (fake_calls.append(("hold", {"package": pkg, **kw})), {"ok": True, "package": pkg, "held": bool(kw.get("hold", True))})[1],
        rollback_package=lambda pkg, **kw: (fake_calls.append(("rollback", {"package": pkg, **kw})), {"ok": True, "package": pkg, "dry_run": bool(kw.get("dry_run", False))})[1],
    )
    monkeypatch.setattr(up, "load_platform_module", lambda stem, **_kw: fake_mgr if stem == up.AWPACK_MODULE else None)

    # ── Tier 1: HomeOS (hearth) — safe OS/UI update check ONLY, zero dev aw*/awcode clutter ──
    code_h_st, doc_h_st = up._platform_route_m4_m5("GET", "/api/awpack/status", {"tier": ["hearth"]}, {})
    assert code_h_st == 200 and doc_h_st["ok"] is True
    assert doc_h_st["tier"] == "hearth"
    assert doc_h_st["tier_scope"] == "os_ui_only"
    assert doc_h_st["full_stack_allowed"] is False and doc_h_st["awcode_allowed"] is False
    assert [p["name"] for p in doc_h_st["packages"]] == ["aitheros-ui"]
    assert [u["name"] for u in doc_h_st["updates"]] == ["aitheros-ui"]

    code_h_chk, doc_h_chk = up._platform_route_m4_m5("POST", "/api/awpack/check", {}, {"tier": "hearth", "sync": True})
    assert code_h_chk == 200 and doc_h_chk["tier_scope"] == "os_ui_only"
    assert [u["name"] for u in doc_h_chk["updates"]] == ["aitheros-ui"]

    for locked_path, payload in (
        ("/api/awpack/upgrade", {"tier": "hearth", "package": "awdk"}),
        ("/api/awpack/hold", {"tier": "hearth", "package": "awdk"}),
        ("/api/awpack/rollback", {"tier": "hearth", "package": "awdk"}),
        ("/api/awcode/launch", {"tier": "hearth", "action": "launch"}),
    ):
        code_l, doc_l = up._platform_route_m4_m5("POST", locked_path, {}, payload)
        assert code_l == 403 and doc_l["error"] == "tier_locked" and doc_l["required_tier"] == "aitheros"

    # ── Tiers 2, 3, 4: AitherOS, UprizeOS, Fairies — full aw* stack + awcode unlocked ──
    for tier in ("aitheros", "uprizeos", "fairies"):
        c_st, d_st = up._platform_route_m4_m5("GET", "/api/awpack/status", {"tier": [tier]}, {})
        assert c_st == 200 and d_st["tier"] == tier and d_st["tier_scope"] == "full_stack"
        assert d_st["full_stack_allowed"] is True and d_st["awcode_allowed"] is True
        assert len(d_st["packages"]) == 3
        assert isinstance(d_st["awcode"], dict)

        c_up, d_up = up._platform_route_m4_m5(
            "POST",
            "/api/awpack/upgrade",
            {},
            {"tier": tier, "package": "awcode", "packages": ["awcode"], "apply": True, "execute": True},
        )
        assert c_up == 200 and d_up["ok"] is True and d_up["mode"] == "apply"

        c_hd, d_hd = up._platform_route_m4_m5("POST", "/api/awpack/hold", {}, {"tier": tier, "package": "awdk", "hold": True})
        assert c_hd == 200 and d_hd["ok"] is True and d_hd["held"] is True

        c_uh, d_uh = up._platform_route_m4_m5("POST", "/api/awpack/hold", {}, {"tier": tier, "package": "awdk", "action": "unhold"})
        assert c_uh == 200 and d_uh["ok"] is True and d_uh["held"] is False

        c_rb, d_rb = up._platform_route_m4_m5("POST", "/api/awpack/rollback", {}, {"tier": tier, "package": "awdk", "dry_run": True})
        assert c_rb == 200 and d_rb["ok"] is True and d_rb["dry_run"] is True

        spawned_cmds: list[list[str]] = []
        c_lc, d_lc = up._platform_route_m4_m5(
            "POST",
            "/api/awcode/launch",
            {},
            {"tier": tier, "action": "launch", "workspace": "default", "new_window": True},
            spawner=lambda argv: (spawned_cmds.append(argv), True)[1],
        )
        assert c_lc == 200 and d_lc["ok"] is True and d_lc["tier"] == tier
        assert d_lc.get("detail")
        assert len(spawned_cmds) == 1
        # Workspace slug "default" must NOT be passed as a bogus --cwd filesystem path
        assert "--cwd" not in spawned_cmds[0]


def test_uprize_desktop_awpack_security_validation_and_loopback_guards():
    up = _load("awnix_uprize_awpack_sec", "awnix-uprize-desktop")

    for p in (
        "/api/awpack/status",
        "/api/awpack/check",
        "/api/awpack/upgrade",
        "/api/awpack/hold",
        "/api/awpack/rollback",
        "/api/awcode/launch",
        "/api/awcode/status",
    ):
        assert up.is_platform_api_path(p) is True

    # Loopback / origin security checks fail closed
    assert up.check_platform_request("/api/awpack/status", {"Host": "evil.example:47940"}.get) == (403, "Forbidden host")
    assert up.check_platform_request("/api/awpack/upgrade", {"Host": "127.0.0.1:47940", "Origin": "https://evil.example"}.get) == (403, "Forbidden origin")
    assert up.check_platform_request("/api/awcode/launch", {"Host": "127.0.0.1:47940", "Sec-Fetch-Site": "cross-site"}.get) == (403, "Forbidden origin")
    assert up.check_platform_request("/api/awpack/status", {"Host": "127.0.0.1:47940", "Origin": "http://127.0.0.1:47940"}.get) is None

    # CLI flag injection / bad package names rejected with 400
    for bad_pkg in ("--config=/tmp/evil", "-f", "awdk;rm -rf /", "../etc/passwd"):
        c1, d1 = up._platform_route_m4_m5("POST", "/api/awpack/upgrade", {}, {"tier": "aitheros", "package": bad_pkg})
        assert c1 == 400 and d1["error"] == "invalid_package"
        c2, d2 = up._platform_route_m4_m5("POST", "/api/awpack/hold", {}, {"tier": "aitheros", "package": bad_pkg})
        assert c2 == 400 and d2["error"] == "invalid_package"
        c3, d3 = up._platform_route_m4_m5("POST", "/api/awpack/rollback", {}, {"tier": "aitheros", "package": bad_pkg})
        assert c3 == 400 and d3["error"] == "invalid_package"

    # Method guards
    assert up._platform_route_m4_m5("POST", "/api/awpack/status", {}, {})[0] == 405
    assert up._platform_route_m4_m5("GET", "/api/awpack/check", {}, {})[0] == 405
    assert up._platform_route_m4_m5("GET", "/api/awcode/launch", {}, {})[0] == 405


def test_wave3c_awcode_desktop_and_owned_files_hygiene():
    awcode_bin = LINUX_DIR / "awnix-awcode"
    desktop_entry = LINUX_DIR / "awcode.desktop"
    uprize_bin = LINUX_DIR / "awnix-uprize-desktop"

    # awnix-awcode is executable and self-test passes headless
    assert bool(awcode_bin.stat().st_mode & stat.S_IXUSR)
    chk = subprocess.run(
        [sys.executable, str(awcode_bin), "--self-test"],
        env={**os.environ, "AWNIX_HEADLESS_TEST_GUARD": "1"},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert chk.returncode == 0, f"awnix-awcode --self-test failed: {chk.stdout}\n{chk.stderr}"

    # awcode.desktop uses Exec=awnix-awcode (zero foot fallback)
    desk_txt = desktop_entry.read_text(encoding="utf-8")
    assert "Exec=awnix-awcode\n" in desk_txt
    assert "Exec=foot" not in desk_txt

    owner_home = "/" + "home" + "/" + "wz" + "ns"
    for path in (awcode_bin, desktop_entry, uprize_bin):
        raw = path.read_bytes()
        assert b"\r" not in raw, f"CRLF detected in {path}"
        txt = raw.decode("utf-8")
        assert owner_home not in txt, f"hardcoded owner home path in {path}"
        assert "/run/user/1000" not in txt, f"hardcoded uid runtime path in {path}"

    assert "MALLOC_ARENA_MAX" in awcode_bin.read_text(encoding="utf-8")
    assert "Aether" not in awcode_bin.read_text(encoding="utf-8")
    assert "Aether" not in desktop_entry.read_text(encoding="utf-8")


def test_awcode_tarball_rejects_hardlinks_absolute_symlinks_and_symlink_chains(tmp_path: Path):
    awc = _load("awnix_awcode_tar_sec", "awnix-awcode")

    def _build_tar(entries):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for ti, data in entries:
                if data is not None:
                    tf.addfile(ti, io.BytesIO(data))
                else:
                    tf.addfile(ti)
        return buf.getvalue()

    # 1. Hardlink rejected
    ti_hl = tarfile.TarInfo(name="pkg/hl")
    ti_hl.type = tarfile.LNKTYPE
    ti_hl.linkname = "pkg/awcode"
    with pytest.raises(ValueError, match="hardlink"):
        awc._extract_binary_from_tarball(_build_tar([(ti_hl, None)]), tmp_path / "out1")

    # 2. Absolute symlink rejected
    ti_abs = tarfile.TarInfo(name="pkg/escape")
    ti_abs.type = tarfile.SYMTYPE
    ti_abs.linkname = "/tmp"
    with pytest.raises(ValueError, match="absolute"):
        awc._extract_binary_from_tarball(_build_tar([(ti_abs, None)]), tmp_path / "out2")

    # 3. Multi-hop relative symlink chain escaping stage_dir rejected
    ti_s1 = tarfile.TarInfo(name="a/hop")
    ti_s1.type = tarfile.SYMTYPE
    ti_s1.linkname = ".."
    ti_s2 = tarfile.TarInfo(name="a/hop/escape")
    ti_s2.type = tarfile.SYMTYPE
    ti_s2.linkname = "../.."
    ti_f = tarfile.TarInfo(name="a/hop/escape/pwned")
    ti_f.size = 4
    with pytest.raises(ValueError):
        awc._extract_binary_from_tarball(_build_tar([(ti_s1, None), (ti_s2, None), (ti_f, b"boom")]), tmp_path / "out3")


def test_uprize_desktop_live_delegation_to_real_awnix_awpack_manager(tmp_path: Path, monkeypatch):
    """End-to-end integration test with sibling awnix_awpack_manager.py (zero mock module)."""
    mgr_path = LINUX_DIR / "awnix_awpack_manager.py"
    if not mgr_path.is_file():
        pytest.skip("awnix_awpack_manager.py not present")

    up = _load("awnix_uprize_awpack_real_e2e", "awnix-uprize-desktop")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")

    # Seed an isolated ~/.aither/state/awpack-updates.json cache for real manager read
    state_p = tmp_path / ".aither" / "state" / "awpack-updates.json"
    state_p.parent.mkdir(parents=True)
    state_p.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "awpack_available": True,
                "repo_signed_verified": True,
                "repos": [{"id": "aitherium-official", "enabled": True, "synced": True}],
                "packages": [
                    {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.0.0", "available_version": "1.0.1"},
                    {"name": "awdk", "kind": "brick", "installed_version": "0.5.0", "available_version": "0.6.0"},
                ],
                "updates": [
                    {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.0.0", "available_version": "1.0.1", "is_upgrade": True},
                    {"name": "awdk", "kind": "brick", "installed_version": "0.5.0", "available_version": "0.6.0", "is_upgrade": True},
                ],
                "updates_count": 2,
                "holds": {},
            }
        ),
        encoding="utf-8",
    )

    code_h, doc_h = up._dispatch_awpack_and_awcode_routes("GET", "/api/awpack/status", {"tier": ["hearth"]}, {}, home=tmp_path)
    assert code_h == 200 and doc_h["ok"] is True
    assert doc_h["tier_scope"] == "os_ui_only"
    assert [p["name"] for p in doc_h["packages"]] == ["aitheros-ui"]

    code_a, doc_a = up._dispatch_awpack_and_awcode_routes("GET", "/api/awpack/status", {"tier": ["aitheros"]}, {}, home=tmp_path)
    assert code_a == 200 and doc_a["ok"] is True
    assert doc_a["tier_scope"] == "full_stack"
    assert {p["name"] for p in doc_a["packages"]} == {"aitheros-ui", "awdk"}
    assert doc_a["awcode_allowed"] is True

