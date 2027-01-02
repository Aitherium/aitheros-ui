"""Tests for Linux native Rust awdesk-shell runtime selection, ldd probing & SHA256-verified sync."""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import urllib.error

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
AWDESK_BIN = LINUX_DIR / "awdesk"
AWDESK_SHELL_MOD = LINUX_DIR / "awnix_awdesk_shell.py"
FLEET_CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _make_fake_elf_x86_64(payload: bytes = b"awdesk-shell-v0.8.0-payload") -> bytes:
    """Build a minimal valid 64-bit little-endian x86_64 Linux ELF byte sequence."""
    e_ident = b"\x7fELF\x02\x01\x01" + (b"\x00" * 9)
    # e_type=ET_DYN(3), e_machine=EM_X86_64(62), e_version=1
    header_rest = struct.pack("<HHI", 3, 62, 1) + (b"\x00" * 40)
    hdr = e_ident + header_rest
    assert len(hdr) == 64
    return hdr + payload


def _make_fake_elf_aarch64(payload: bytes = b"arm64-payload") -> bytes:
    e_ident = b"\x7fELF\x02\x01\x01" + (b"\x00" * 9)
    header_rest = struct.pack("<HHI", 3, 183, 1) + (b"\x00" * 40)
    return e_ident + header_rest + payload


class _FakeResp(io.BytesIO):
    def __init__(self, data: bytes, status: int = 200):
        super().__init__(data)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def _make_opener(routes: dict[str, tuple[int, bytes]], calls: list[str] | None = None):
    def _open(req, timeout=10.0):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        if calls is not None:
            calls.append(url)
        if url not in routes:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        status, body = routes[url]
        if status >= 400:
            raise urllib.error.HTTPError(url, status, f"HTTP {status}", {}, io.BytesIO(body))
        return _FakeResp(body, status=status)

    return _open


def _write_exec_script(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _make_mock_ldd(tmp_path: Path, name: str, stdout_text: str, rc: int = 0) -> Path:
    script = (
        "#!/bin/sh\n"
        f"cat <<'EOF'\n{stdout_text.rstrip()}\nEOF\n"
        f"exit {rc}\n"
    )
    return _write_exec_script(tmp_path / name, script)


LDD_WEBKIT_OK = """\
\tlinux-vdso.so.1 (0x00007ffe9c7f2000)
\tlibwebkit2gtk-4.1.so.0 => /lib64/libwebkit2gtk-4.1.so.0 (0x00007f3a12000000)
\tlibgtk-3.so.0 => /lib64/libgtk-3.so.0 (0x00007f3a11000000)
\tlibappindicator3.so.1 => /lib64/libappindicator3.so.1 (0x00007f3a10900000)
\tlibc.so.6 => /lib64/libc.so.6 (0x00007f3a10400000)
"""

LDD_WEBKIT_MISSING = """\
\tlinux-vdso.so.1 (0x00007ffe9c7f2000)
\tlibwebkit2gtk-4.1.so.0 => not found
\tlibgtk-3.so.0 => /lib64/libgtk-3.so.0 (0x00007f3a11000000)
\tlibc.so.6 => /lib64/libc.so.6 (0x00007f3a10400000)
"""

LDD_OTHER_LIB_MISSING = """\
\tlinux-vdso.so.1 (0x00007ffe9c7f2000)
\tlibwebkit2gtk-4.1.so.0 => /lib64/libwebkit2gtk-4.1.so.0 (0x00007f3a12000000)
\tlibayatana-appindicator3.so.1 => not found
\tlibc.so.6 => /lib64/libc.so.6 (0x00007f3a10400000)
"""


# ---------------------------------------------------------------------------
# 1. Static hygiene, POSIX syntax, and self-test
# ---------------------------------------------------------------------------


def test_hygiene_syntax_and_self_test():
    for path in (AWDESK_BIN, AWDESK_SHELL_MOD):
        assert path.is_file(), f"Missing {path}"
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {path.name}"
        txt = raw.decode("utf-8")
        assert ("/home/" + "wzns") not in txt
        assert ("ae" + "ther") not in txt.lower()
        assert os.access(path, os.X_OK), f"{path.name} must be executable (0755)"

    sh_chk = subprocess.run(["sh", "-n", str(AWDESK_BIN)], capture_output=True, text=True, check=False)
    assert sh_chk.returncode == 0, f"POSIX sh syntax error in awdesk: {sh_chk.stderr}"

    st = subprocess.run([sys.executable, str(AWDESK_SHELL_MOD), "--self-test"], capture_output=True, text=True, check=False)
    assert st.returncode == 0, st.stdout + st.stderr
    assert "PASS" in st.stdout


# ---------------------------------------------------------------------------
# 2. Tag discovery, SHA256SUMS.txt parsing & fail-closed sync
# ---------------------------------------------------------------------------


def test_sync_discovers_latest_tag_verifies_sha256_and_is_idempotent(tmp_path: Path):
    aas = _load_mod("awnix_awdesk_shell_sync_ok", AWDESK_SHELL_MOD)
    elf_bytes = _make_fake_elf_x86_64(b"awdesk-shell-v0.9.1-linux-webview")
    elf_sha = hashlib.sha256(elf_bytes).hexdigest()

    tags_url = "https://api.github.com/repos/Aitherium/aitheros-ui/git/matching-refs/tags/awdesk-shell-v"
    sha_url = "https://github.com/Aitherium/aitheros-ui/releases/download/awdesk-shell-v0.9.1/SHA256SUMS.txt"
    bin_url = "https://github.com/Aitherium/aitheros-ui/releases/download/awdesk-shell-v0.9.1/awdesk-shell-linux-x86_64-webview"

    tags_payload = json.dumps(
        [
            {"ref": "refs/tags/awdesk-shell-v0.8.0"},
            {"ref": "refs/tags/awdesk-shell-v0.9.1"},
            {"ref": "refs/tags/awdesk-shell-v0.10.0-rc1"},
            {"ref": "refs/tags/desk-v9.9.9"},
        ]
    ).encode("utf-8")
    sums_payload = (
        f"{'0' * 64}  AitherOS.exe\n"
        f"{'1' * 64}  awdesk-shell-linux-x86_64-headless\n"
        f"{elf_sha}  awdesk-shell-linux-x86_64-webview\n"
    ).encode("utf-8")

    routes = {
        tags_url: (200, tags_payload),
        sha_url: (200, sums_payload),
        bin_url: (200, elf_bytes),
    }
    calls: list[str] = []
    opener = _make_opener(routes, calls=calls)
    fake_ldd = lambda _p: (0, LDD_WEBKIT_OK, "")

    res1 = aas.sync_awdesk_shell_linux(
        tmp_path,
        http_opener=opener,
        host_arch="x86_64",
        is_wsl=False,
        ldd_runner=fake_ldd,
    )
    assert res1["status"] == "converged"
    assert res1["changed"] is True
    assert res1["tag"] == "awdesk-shell-v0.9.1"
    assert res1["sha256"] == elf_sha
    assert res1["runtime"]["deps_ok"] is True

    installed = tmp_path / ".local" / "bin" / "awdesk-shell"
    assert installed.is_file()
    assert installed.read_bytes() == elf_bytes
    assert stat.S_IMODE(installed.stat().st_mode) == 0o755
    state = json.loads((tmp_path / ".local" / "share" / "awdesk" / ".awdesk-shell-state.json").read_text(encoding="utf-8"))
    assert state["tag"] == "awdesk-shell-v0.9.1"
    assert state["sha256"] == elf_sha

    # Second run must be idempotent and MUST NOT re-download the binary asset
    calls.clear()
    res2 = aas.sync_awdesk_shell_linux(
        tmp_path,
        http_opener=opener,
        host_arch="x86_64",
        is_wsl=False,
        ldd_runner=fake_ldd,
    )
    assert res2["status"] == "up_to_date"
    assert res2["changed"] is False
    assert res2["sha256"] == elf_sha
    assert bin_url not in calls, f"Idempotent sync must skip binary download: {calls}"

    # Rate-limit-free `git ls-remote` discovery works even when GitHub REST API returns 403
    tag_git, err_git = aas.discover_latest_awdesk_shell_tag(
        http_opener=_make_opener({tags_url: (403, b"API rate limit exceeded")}),
        git_ls_remote_fn=lambda _url, _pat, _t: (
            0,
            "aaa111\trefs/tags/awdesk-shell-v0.8.0\nbbb222\trefs/tags/awdesk-shell-v0.9.5\n",
            "",
        ),
    )
    assert err_git == ""
    assert tag_git == "awdesk-shell-v0.9.5"


def test_sync_fails_closed_on_sha256_mismatch_missing_entry_and_bad_elf(tmp_path: Path):
    aas = _load_mod("awnix_awdesk_shell_sync_fail", AWDESK_SHELL_MOD)

    # Pre-seed an existing working binary to verify every failure preserves it untouched
    existing_bytes = _make_fake_elf_x86_64(b"known-good-previous")
    dst = tmp_path / ".local" / "bin" / "awdesk-shell"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(existing_bytes)
    dst.chmod(0o755)

    base = "https://example.invalid/releases/awdesk-shell-v0.8.0"
    sha_url = f"{base}/SHA256SUMS.txt"
    bin_url = f"{base}/awdesk-shell-linux-x86_64-webview"

    # Case A: SHA-256 mismatch
    tampered = _make_fake_elf_x86_64(b"tampered-bytes")
    good_sha = hashlib.sha256(_make_fake_elf_x86_64(b"expected-bytes")).hexdigest()
    res_mismatch = aas.sync_awdesk_shell_linux(
        tmp_path,
        release_base_url=base,
        tag="awdesk-shell-v0.8.0",
        http_opener=_make_opener(
            {
                sha_url: (200, f"{good_sha}  awdesk-shell-linux-x86_64-webview\n".encode("utf-8")),
                bin_url: (200, tampered),
            }
        ),
        host_arch="x86_64",
        is_wsl=False,
        ldd_runner=lambda _p: (0, LDD_WEBKIT_OK, ""),
    )
    assert res_mismatch["status"] == "error"
    assert res_mismatch["changed"] is False
    assert "sha256_mismatch" in str(res_mismatch.get("error"))
    assert dst.read_bytes() == existing_bytes
    assert not list(dst.parent.glob(".awdesk-shell.tmp.*"))

    # Case B: SHA256SUMS.txt missing the webview asset entry
    res_missing = aas.sync_awdesk_shell_linux(
        tmp_path,
        release_base_url=base,
        tag="awdesk-shell-v0.8.0",
        http_opener=_make_opener(
            {
                sha_url: (200, f"{good_sha}  AitherOS.exe\n".encode("utf-8")),
                bin_url: (200, tampered),
            }
        ),
        host_arch="x86_64",
        is_wsl=False,
        ldd_runner=lambda _p: (0, LDD_WEBKIT_OK, ""),
    )
    assert res_missing["status"] == "error"
    assert res_missing["error"] == "missing_sha256_entry"
    assert dst.read_bytes() == existing_bytes

    # Case C: Non-ELF HTML page whose hash matches SHA256SUMS.txt -> rejected by ELF validator
    html_bytes = b"<html><body>404 Not Found mirror error page" + (b"!" * 64) + b"</body></html>"
    html_sha = hashlib.sha256(html_bytes).hexdigest()
    res_html = aas.sync_awdesk_shell_linux(
        tmp_path,
        release_base_url=base,
        tag="awdesk-shell-v0.8.0",
        http_opener=_make_opener(
            {
                sha_url: (200, f"{html_sha}  awdesk-shell-linux-x86_64-webview\n".encode("utf-8")),
                bin_url: (200, html_bytes),
            }
        ),
        host_arch="x86_64",
        is_wsl=False,
        ldd_runner=lambda _p: (0, LDD_WEBKIT_OK, ""),
    )
    assert res_html["status"] == "error"
    assert "invalid_elf_binary:not_elf" in str(res_html.get("error"))
    assert dst.read_bytes() == existing_bytes

    # Case D: Wrong ELF architecture (aarch64 on x86_64 host) -> rejected
    arm_bytes = _make_fake_elf_aarch64()
    arm_sha = hashlib.sha256(arm_bytes).hexdigest()
    res_arm = aas.sync_awdesk_shell_linux(
        tmp_path,
        release_base_url=base,
        tag="awdesk-shell-v0.8.0",
        http_opener=_make_opener(
            {
                sha_url: (200, f"{arm_sha}  awdesk-shell-linux-x86_64-webview\n".encode("utf-8")),
                bin_url: (200, arm_bytes),
            }
        ),
        host_arch="x86_64",
        is_wsl=False,
        ldd_runner=lambda _p: (0, LDD_WEBKIT_OK, ""),
    )
    assert res_arm["status"] == "error"
    assert "invalid_elf_binary:unexpected_elf_machine:183" in str(res_arm.get("error"))
    assert dst.read_bytes() == existing_bytes


def test_sync_local_dir_and_platform_guards(tmp_path: Path):
    aas = _load_mod("awnix_awdesk_shell_sync_guards", AWDESK_SHELL_MOD)
    assert aas.sync_awdesk_shell_linux(tmp_path, enabled=False)["status"] == "disabled"
    assert aas.sync_awdesk_shell_linux(tmp_path, is_wsl=True, host_arch="x86_64")["status"] == "skipped_wsl"
    assert aas.sync_awdesk_shell_linux(tmp_path, is_wsl=False, host_arch="aarch64")["status"] == "skipped_arch"
    assert aas.sync_awdesk_shell_linux(tmp_path, allow_remote=False, is_wsl=False, host_arch="x86_64")["status"] == "skipped_local_only"

    # Local directory sync with verified SHA256SUMS.txt
    dist = tmp_path / "dist"
    dist.mkdir()
    elf_bytes = _make_fake_elf_x86_64(b"local-build")
    elf_sha = hashlib.sha256(elf_bytes).hexdigest()
    (dist / "awdesk-shell-linux-x86_64-webview").write_bytes(elf_bytes)
    (dist / "SHA256SUMS.txt").write_text(
        f"{elf_sha} *./awdesk-shell-linux-x86_64-webview\n",
        encoding="utf-8",
    )
    res_local = aas.sync_awdesk_shell_linux(
        tmp_path,
        local_dir=dist,
        allow_remote=False,
        host_arch="x86_64",
        is_wsl=False,
        ldd_runner=lambda _p: (0, LDD_WEBKIT_OK, ""),
    )
    assert res_local["status"] == "converged"
    assert res_local["mode"] == "local"
    assert res_local["changed"] is True
    assert (tmp_path / ".local" / "bin" / "awdesk-shell").read_bytes() == elf_bytes


# ---------------------------------------------------------------------------
# 3. Rust-first auto-selection, ldd gate & AWDESK_RUNTIME overrides in awdesk CLI
# ---------------------------------------------------------------------------


def test_awdesk_cli_prefers_rust_when_webkit2gtk_resolves_and_falls_back_cleanly(tmp_path: Path):
    home = tmp_path / "home"
    xdg_data = home / ".local" / "share"
    opt_empty = tmp_path / "empty_opt"
    opt_empty.mkdir()

    # Fake Rust awdesk-shell (v0.8.2+) & fake Electron aitheros that echo marker + env + argv
    rust_bin = _write_exec_script(
        home / ".local" / "bin" / "awdesk-shell",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "--version" ]; then echo "awdesk-shell 0.8.2"; exit 0; fi\n'
        "printf 'RUNTIME=rust WEBKIT_DMABUF=%s ARGS=%s\\n' \"${WEBKIT_DISABLE_DMABUF_RENDERER:-unset}\" \"$*\"\n",
    )
    electron_bin = _write_exec_script(
        xdg_data / "awdesk" / "current" / "aitheros",
        "#!/bin/sh\nprintf 'RUNTIME=electron ARGS=%s\\n' \"$*\"\n",
    )

    ldd_ok = _make_mock_ldd(tmp_path, "ldd-ok", LDD_WEBKIT_OK, rc=0)
    ldd_missing_wk = _make_mock_ldd(tmp_path, "ldd-missing-wk", LDD_WEBKIT_MISSING, rc=0)
    ldd_missing_other = _make_mock_ldd(tmp_path, "ldd-missing-other", LDD_OTHER_LIB_MISSING, rc=0)

    base_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "XDG_DATA_HOME": str(xdg_data),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "AWDESK_OPT_DIR": str(opt_empty),
        "AWDESK_NO_FOCUS": "1",
    }

    # Case 1: auto + libwebkit2gtk-4.1.so.0 resolves -> selects native Rust awdesk-shell (NO --ozone-platform!)
    env_ok = {**base_env, "AWDESK_LDD_BIN": str(ldd_ok)}
    r_rt_ok = subprocess.run(["sh", str(AWDESK_BIN), "runtime", "--json"], capture_output=True, text=True, env=env_ok, check=False)
    assert r_rt_ok.returncode == 0, r_rt_ok.stderr
    rt_ok = json.loads(r_rt_ok.stdout)
    assert rt_ok["ok"] is True
    assert rt_ok["runtime"] == "rust"
    assert rt_ok["binary"] == str(rust_bin)
    assert rt_ok["reason"] == "rust_auto_ready"
    assert rt_ok["rust_probe"]["deps_ok"] is True
    assert rt_ok["rust_probe"]["webkit_path"] == "/lib64/libwebkit2gtk-4.1.so.0"

    r_start_rust = subprocess.run(["sh", str(AWDESK_BIN), "start", "--zen"], capture_output=True, text=True, env=env_ok, check=False)
    assert r_start_rust.returncode == 0, r_start_rust.stderr
    assert "RUNTIME=rust" in r_start_rust.stdout
    assert "WEBKIT_DMABUF=1" in r_start_rust.stdout
    assert "--zen" in r_start_rust.stdout
    assert "--ozone-platform" not in r_start_rust.stdout

    # Case 2: auto + libwebkit2gtk-4.1.so.0 missing (pre-reboot bootc image) -> graceful fallback to Electron
    env_missing = {**base_env, "AWDESK_LDD_BIN": str(ldd_missing_wk)}
    r_rt_fb = subprocess.run(["sh", str(AWDESK_BIN), "runtime", "--json"], capture_output=True, text=True, env=env_missing, check=False)
    assert r_rt_fb.returncode == 0, r_rt_fb.stderr
    rt_fb = json.loads(r_rt_fb.stdout)
    assert rt_fb["ok"] is True
    assert rt_fb["runtime"] == "electron"
    assert rt_fb["binary"] == str(electron_bin)
    assert rt_fb["reason"] == "fallback_electron_missing_deps"
    assert rt_fb["rust_probe"]["deps_ok"] is False
    assert "libwebkit2gtk-4.1.so.0" in rt_fb["rust_probe"]["missing_libs"]

    r_start_fb = subprocess.run(["sh", str(AWDESK_BIN), "start", "--background"], capture_output=True, text=True, env=env_missing, check=False)
    assert r_start_fb.returncode == 0, r_start_fb.stderr
    assert "RUNTIME=electron" in r_start_fb.stdout
    assert "--ozone-platform=x11" in r_start_fb.stdout
    assert "--background" in r_start_fb.stdout

    # Case 3: auto + webkit present BUT another shared lib missing -> STILL safely falls back to Electron
    env_other = {**base_env, "AWDESK_LDD_BIN": str(ldd_missing_other)}
    r_rt_other = subprocess.run(["sh", str(AWDESK_BIN), "runtime", "--json"], capture_output=True, text=True, env=env_other, check=False)
    assert r_rt_other.returncode == 0
    rt_other = json.loads(r_rt_other.stdout)
    assert rt_other["runtime"] == "electron"
    assert rt_other["reason"] == "fallback_electron_missing_deps"
    assert "libayatana-appindicator3.so.1" in rt_other["rust_probe"]["missing_libs"]

    # Case 4: Explicit AWDESK_RUNTIME=electron overrides Rust even when Rust deps are ready
    env_force_elec = {**env_ok, "AWDESK_RUNTIME": "electron"}
    r_force_elec = subprocess.run(["sh", str(AWDESK_BIN), "start", "--background"], capture_output=True, text=True, env=env_force_elec, check=False)
    assert r_force_elec.returncode == 0, r_force_elec.stderr
    assert "RUNTIME=electron" in r_force_elec.stdout
    assert "--ozone-platform=x11" in r_force_elec.stdout

    # Case 5: Explicit AWDESK_RUNTIME=rust forces Rust binary even if ldd reports missing
    env_force_rust = {**env_missing, "AWDESK_RUNTIME": "rust"}
    r_force_rust = subprocess.run(["sh", str(AWDESK_BIN), "start", "--command"], capture_output=True, text=True, env=env_force_rust, check=False)
    assert r_force_rust.returncode == 0, r_force_rust.stderr
    assert "RUNTIME=rust" in r_force_rust.stdout
    assert "--command" in r_force_rust.stdout

    # Case 6: Explicit AWDESK_RUNTIME=rust fails closed (exit 1) when Rust binary is absent
    rust_bin.unlink()
    r_rust_absent = subprocess.run(["sh", str(AWDESK_BIN), "start"], capture_output=True, text=True, env=env_force_rust, check=False)
    assert r_rust_absent.returncode == 1
    assert "AWDESK_RUNTIME=rust" in r_rust_absent.stderr

    # Case 7: auto when Rust binary is absent -> falls back to Electron cleanly
    r_no_rust = subprocess.run(["sh", str(AWDESK_BIN), "runtime", "--json"], capture_output=True, text=True, env=env_ok, check=False)
    assert r_no_rust.returncode == 0
    rt_no_rust = json.loads(r_no_rust.stdout)
    assert rt_no_rust["runtime"] == "electron"
    assert rt_no_rust["reason"] == "fallback_electron_no_rust_bin"

    # Case 8: Invalid AWDESK_RUNTIME fails cleanly with exit code 2
    env_bad = {**env_ok, "AWDESK_RUNTIME": "bogus"}
    r_bad_rt = subprocess.run(["sh", str(AWDESK_BIN), "runtime", "--json"], capture_output=True, text=True, env=env_bad, check=False)
    assert r_bad_rt.returncode == 2
    r_bad_start = subprocess.run(["sh", str(AWDESK_BIN), "start"], capture_output=True, text=True, env=env_bad, check=False)
    assert r_bad_start.returncode == 2
    assert "invalid AWDESK_RUNTIME" in r_bad_start.stderr

    # Case 9: Neither Rust nor Electron present -> exits 1 cleanly
    electron_bin.unlink()
    r_none = subprocess.run(["sh", str(AWDESK_BIN), "start"], capture_output=True, text=True, env=env_ok, check=False)
    assert r_none.returncode == 1
    assert "no usable runtime found" in r_none.stderr


# ---------------------------------------------------------------------------
# 4. awnix-fleet-checkin integration (BIN_FILES, receipt, SHA256 fail-closed)
# ---------------------------------------------------------------------------


def test_fleet_checkin_wires_awdesk_shell_sync_and_preserves_safe_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    fc = _load_mod("awnix_fleet_checkin_awdesk_shell_test", FLEET_CHECKIN_BIN)
    assert "awnix_awdesk_shell.py" in fc.BIN_FILES
    plan = fc._collect_artifact_plan(LINUX_DIR, home=tmp_path)
    labels = {item[4] for item in plan}
    assert "bin/awnix_awdesk_shell.py" in labels
    assert "bin/awdesk" in labels

    # Preserve #248 safe aither-desktop.service restart contract
    trig_map = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert trig_map["aither-desktop.service"] == frozenset({"aither-desktop", "aither-desktop.service", "awdesk"})

    # Config defaults + env overrides
    monkeypatch.setenv("AITHER_AWDESK_SHELL_TAG", "awdesk-shell-v0.8.0")
    cfg = fc.load_config(tmp_path)
    assert cfg["awdesk_shell_enabled"] is True
    assert cfg["awdesk_shell_repo"] == "Aitherium/aitheros-ui"
    assert cfg["awdesk_shell_tag"] == "awdesk-shell-v0.8.0"
    monkeypatch.delenv("AITHER_AWDESK_SHELL_TAG", raising=False)

    # Full sync_awdesk_shell_linux via awnix-fleet-checkin with SHA256SUMS.txt verification
    elf_bytes = _make_fake_elf_x86_64(b"checkin-awdesk-shell-v0.8.0")
    elf_sha = hashlib.sha256(elf_bytes).hexdigest()
    sha_url = "https://github.com/Aitherium/aitheros-ui/releases/download/awdesk-shell-v0.8.0/SHA256SUMS.txt"
    bin_url = "https://github.com/Aitherium/aitheros-ui/releases/download/awdesk-shell-v0.8.0/awdesk-shell-linux-x86_64-webview"
    routes = {
        sha_url: (200, f"{elf_sha}  awdesk-shell-linux-x86_64-webview\n".encode("utf-8")),
        bin_url: (200, elf_bytes),
    }
    git_ls = lambda _url, _pat, _t: (0, "95eac715\trefs/tags/awdesk-shell-v0.8.0\n", "")
    fake_ldd = lambda _p: (0, LDD_WEBKIT_OK, "")

    res = fc.sync_awdesk_shell_linux(
        tmp_path,
        source_linux_dir=LINUX_DIR,
        allow_remote=True,
        http_opener=_make_opener(routes),
        git_ls_remote_fn=git_ls,
        host_arch="x86_64",
        is_wsl=False,
        ldd_runner=fake_ldd,
    )
    assert res["status"] == "converged"
    assert res["changed"] is True
    assert res["tag"] == "awdesk-shell-v0.8.0"
    assert res["sha256"] == elf_sha
    assert res["runtime"]["deps_ok"] is True
    dst_bin = tmp_path / ".local" / "bin" / "awdesk-shell"
    assert dst_bin.is_file() and os.access(dst_bin, os.X_OK)
    assert dst_bin.read_bytes() == elf_bytes

    # Minimal run_checkin end-to-end receipt verification (source_dir + mocked opener, zero real git/systemd)
    fake_home = tmp_path / "run_home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "awnix" / "fleet-checkin.json").write_text(
        json.dumps({"manage_services": False, "uprizeos_web_enabled": False, "artcraft_native_enabled": False, "desk_asset_enabled": False}),
        encoding="utf-8",
    )
    mini_src = tmp_path / "mini_repo" / "desktop" / "linux"
    mini_src.mkdir(parents=True)
    (mini_src / "awdesk").write_bytes(AWDESK_BIN.read_bytes())
    (mini_src / "awdesk").chmod(0o755)
    (mini_src / "awnix_awdesk_shell.py").write_bytes(AWDESK_SHELL_MOD.read_bytes())
    (mini_src / "awnix_awdesk_shell.py").chmod(0o755)

    rc, receipt = fc.run_checkin(
        source_dir=mini_src.parent.parent,
        home=fake_home,
        run_cmd=lambda argv, timeout=10, env=None: (0, "", ""),
        awdesk_shell_opener=_make_opener(routes),
        awdesk_shell_git_ls_remote_fn=git_ls,
        awdesk_shell_ldd_runner=fake_ldd,
    )
    assert rc == 0
    assert receipt["ok"] is True
    assert receipt["awdesk_shell"]["status"] == "converged"
    assert receipt["awdesk_shell"]["tag"] == "awdesk-shell-v0.8.0"
    assert receipt["awdesk_shell"]["sha256"] == elf_sha
    assert receipt["awdesk_shell"]["runtime"]["deps_ok"] is True
    assert (fake_home / ".local" / "bin" / "awdesk-shell").read_bytes() == elf_bytes

    # Second run_checkin is idempotent
    rc2, receipt2 = fc.run_checkin(
        source_dir=mini_src.parent.parent,
        home=fake_home,
        run_cmd=lambda argv, timeout=10, env=None: (0, "", ""),
        awdesk_shell_opener=_make_opener(routes),
        awdesk_shell_git_ls_remote_fn=git_ls,
        awdesk_shell_ldd_runner=fake_ldd,
    )
    assert rc2 == 0
    assert receipt2["awdesk_shell"]["status"] == "up_to_date"
    assert receipt2["awdesk_shell"]["changed"] is False

