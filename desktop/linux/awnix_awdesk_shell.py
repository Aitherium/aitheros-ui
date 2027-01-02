#!/usr/bin/env python3
"""Native Rust awdesk-shell Linux runtime sync, SHA256 verification & ldd probe.

Converges ``awdesk-shell-linux-x86_64-webview`` from ``Aitherium/aitheros-ui``
``awdesk-shell-v*`` GitHub releases into ``~/.local/bin/awdesk-shell`` with
fail-closed ``SHA256SUMS.txt`` and ELF64/x86_64 verification, and probes
``ldd`` dynamic library resolution (specifically ``libwebkit2gtk-4.1.so.0``
plus zero missing shared libraries) so ``desktop/linux/awdesk`` automatically
prefers native Rust ``awdesk-shell`` when ready and falls back cleanly to
Electron on older bootc images.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

DEFAULT_AWDESK_SHELL_REPO = "Aitherium/aitheros-ui"
DEFAULT_AWDESK_SHELL_TAG_PREFIX = "awdesk-shell-v"
DEFAULT_AWDESK_SHELL_ASSET = "awdesk-shell-linux-x86_64-webview"
DEFAULT_AWDESK_SHELL_SHA_ASSET = "SHA256SUMS.txt"
REQUIRED_WEBVIEW_SONAME = "libwebkit2gtk-4.1.so.0"
SYSTEM_LIB_DIR = Path("/usr/lib64")
SYSTEM_WEBKIT_EXEC_DIR = Path("/usr/libexec/webkit2gtk-4.1")
USER_RUNTIME_LIB_SUBDIRS: Tuple[str, ...] = (
    ".local/opt/awdesk-shell/lib",
    ".local/opt/awcode/lib",
)
USER_WEBKIT_EXEC_SUBDIR = ".local/opt/awcode/libexec/webkit2gtk-4.1"
HOST_LIBEXEC_DIR = Path("/usr/libexec")
MIN_LINUX_BROWSER_AWDESK_SHELL_VERSION: Tuple[int, int, int] = (0, 8, 2)
SUPPORTED_LINUX_ARCHES: Tuple[str, ...] = ("x86_64",)
VALID_RUNTIMES: Tuple[str, ...] = ("auto", "rust", "electron")

_SEMVER_TAG_RE = re.compile(
    r"^(?:refs/tags/)?awdesk-shell-v(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?P<pre>-[0-9A-Za-z.-]+)?$"
)
_SEMVER_ANY_RE = re.compile(r"(?<!\d)(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?!\d)")
_SHA256_LINE_RE = re.compile(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$")
_LDD_LINE_RE = re.compile(r"^\s*(\S+)\s*=>\s*(.+?)\s*$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _home(home: Optional[Path] = None) -> Path:
    return Path(home).expanduser() if home is not None else Path.home()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(262144)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(path: Path, payload: Dict[str, Any], mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.tmp.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _read_json_dict(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _is_wsl_kernel() -> bool:
    try:
        rel = Path("/proc/sys/kernel/osrelease").read_text(encoding="utf-8", errors="ignore").lower()
        return "microsoft" in rel or "wsl" in rel
    except OSError:
        return False


def _normalize_arch(arch: Optional[str] = None) -> str:
    raw = (arch or platform.machine() or "").strip().lower()
    if raw in ("amd64", "x64", "x86_64"):
        return "x86_64"
    if raw in ("arm64", "aarch64"):
        return "aarch64"
    return raw or "unknown"


def _github_headers() -> Dict[str, str]:
    headers = {
        "User-Agent": "awnix-fleet-checkin/1.0",
        "Accept": "application/vnd.github+json",
    }
    tok = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    return headers


def parse_semver_tag(tag_or_ref: str) -> Optional[Tuple[int, int, int, int, str]]:
    """Parse an ``awdesk-shell-vX.Y.Z[-pre]`` tag into a sortable semver tuple.

    Returns ``(major, minor, patch, is_stable, canonical_tag)`` where ``is_stable``
    is ``1`` for stable releases and ``0`` for prereleases so stable beats prerelease
    at the same numeric version.
    """
    raw = (tag_or_ref or "").strip()
    m = _SEMVER_TAG_RE.match(raw)
    if not m:
        return None
    canonical = raw[len("refs/tags/"):] if raw.startswith("refs/tags/") else raw
    is_stable = 0 if m.group("pre") else 1
    return (
        int(m.group("major")),
        int(m.group("minor")),
        int(m.group("patch")),
        is_stable,
        canonical,
    )


def select_latest_awdesk_shell_tag(tags: Sequence[str], *, allow_prerelease: bool = False) -> str:
    """Return the highest semver ``awdesk-shell-v*`` tag from *tags* (empty if none)."""
    parsed: List[Tuple[int, int, int, int, str]] = []
    for item in tags:
        info = parse_semver_tag(str(item or ""))
        if info is None:
            continue
        parsed.append(info)
    if not parsed:
        return ""
    if not allow_prerelease:
        stable = [p for p in parsed if p[3] == 1]
        if stable:
            parsed = stable
    parsed.sort()
    return parsed[-1][4]


def parse_git_ls_remote_tags(stdout: str) -> List[str]:
    """Extract ``refs/tags/...`` names from ``git ls-remote --tags --refs`` output."""
    refs: List[str] = []
    for line in (stdout or "").splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1].startswith("refs/tags/") and not parts[1].endswith("^{}"):
            refs.append(parts[1])
    return refs


def _default_git_ls_remote(repo_url: str, pattern: str, timeout_s: float = 15.0) -> Tuple[int, str, str]:
    git_bin = shutil.which("git")
    if not git_bin:
        return 127, "", "git_not_found"
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"
    try:
        proc = subprocess.run(
            [git_bin, "ls-remote", "--tags", "--refs", repo_url, pattern],
            capture_output=True,
            text=True,
            timeout=float(timeout_s),
            env=env,
            check=False,
        )
        return int(proc.returncode), proc.stdout or "", proc.stderr or ""
    except Exception as exc:
        return 1, "", f"{type(exc).__name__}: {exc}"


def discover_latest_awdesk_shell_tag(
    *,
    repo: str = DEFAULT_AWDESK_SHELL_REPO,
    timeout_s: float = 15.0,
    http_opener: Optional[Callable[[urllib.request.Request, float], Any]] = None,
    git_ls_remote_fn: Optional[Callable[[str, str, float], Tuple[int, str, str]]] = None,
    allow_prerelease: bool = False,
) -> Tuple[str, str]:
    """Discover the latest ``awdesk-shell-v*`` tag (rate-limit-free ``git ls-remote`` first, GitHub API fallback).

    When *http_opener* is explicitly injected (and *git_ls_remote_fn* is not), uses the HTTP API directly
    for deterministic unit testing, falling back to *git_ls_remote_fn* if provided.
    Returns ``(tag, error_detail)``. Empty *tag* indicates offline/error/not_found.
    """
    repo_clean = (repo or DEFAULT_AWDESK_SHELL_REPO).strip().strip("/")
    repo_url = f"https://github.com/{repo_clean}.git"
    tag_glob = f"refs/tags/{DEFAULT_AWDESK_SHELL_TAG_PREFIX}*"

    # 1. Prefer rate-limit-free `git ls-remote --tags --refs` on live hosts (or when explicitly injected)
    use_git_first = git_ls_remote_fn is not None or http_opener is None
    git_err = ""
    if use_git_first:
        ls_fn = git_ls_remote_fn or _default_git_ls_remote
        rc, out, err = ls_fn(repo_url, tag_glob, float(timeout_s))
        if rc == 0:
            latest = select_latest_awdesk_shell_tag(
                parse_git_ls_remote_tags(out),
                allow_prerelease=allow_prerelease,
            )
            if latest:
                return latest, ""
            git_err = "no_matching_release_tag"
        else:
            git_err = f"git_ls_remote_rc_{rc}:{(err or '').strip()[:120]}"
        if git_ls_remote_fn is not None and http_opener is None:
            return "", git_err

    # 2. GitHub matching-refs API (deterministic path when http_opener is injected, or fallback if git unavailable)
    api_url = f"https://api.github.com/repos/{repo_clean}/git/matching-refs/tags/{DEFAULT_AWDESK_SHELL_TAG_PREFIX}"
    opener = http_opener or (lambda req, timeout: urllib.request.urlopen(req, timeout=timeout))
    req = urllib.request.Request(api_url, headers=_github_headers())
    try:
        with opener(req, float(timeout_s)) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read()
        if not (200 <= status < 300):
            return "", f"tag_api_http_{status}"
        doc = json.loads(raw.decode("utf-8", errors="replace"))
        if isinstance(doc, dict):
            items = [doc]
        elif isinstance(doc, list):
            items = doc
        else:
            return "", "tag_api_invalid_json"
        refs = [str(it.get("ref") or "") for it in items if isinstance(it, dict)]
        latest = select_latest_awdesk_shell_tag(refs, allow_prerelease=allow_prerelease)
        if not latest:
            return "", "no_matching_release_tag"
        return latest, ""
    except urllib.error.HTTPError as exc:
        return "", f"tag_api_http_{exc.code}"
    except Exception as exc:
        return "", git_err or f"{type(exc).__name__}: {exc}"


def parse_sha256sums_for_asset(text: str, asset_name: str = DEFAULT_AWDESK_SHELL_ASSET) -> str:
    """Extract the lowercase 64-hex SHA-256 digest for *asset_name* from ``SHA256SUMS.txt``.

    Matches exact basename (supporting GNU ``sha256sum`` ``*file`` or ``./file`` prefixes).
    Returns ``""`` (fail closed) if *asset_name* is absent or malformed.
    """
    want_name = Path(asset_name).name
    if not want_name or not text:
        return ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        m = _SHA256_LINE_RE.match(stripped)
        if not m:
            continue
        digest = m.group(1).lower()
        fname = m.group(2).strip().lstrip("*").strip()
        if Path(fname).name == want_name:
            return digest
    return ""


def validate_linux_elf_binary(path_or_bytes: Path | bytes, *, expected_arch: str = "x86_64") -> Tuple[bool, str]:
    """Verify *path_or_bytes* is a valid 64-bit little-endian Linux ELF for *expected_arch*."""
    try:
        if isinstance(path_or_bytes, (bytes, bytearray)):
            hdr = bytes(path_or_bytes[:64])
            size = len(path_or_bytes)
        else:
            p = Path(path_or_bytes)
            if not p.is_file():
                return False, "missing_file"
            size = p.stat().st_size
            with p.open("rb") as fh:
                hdr = fh.read(64)
    except OSError as exc:
        return False, f"read_error:{exc}"

    if size < 64 or len(hdr) < 64:
        return False, f"truncated_binary:{size}"
    if hdr[:4] != b"\x7fELF":
        return False, "not_elf"
    ei_class = hdr[4]
    ei_data = hdr[5]
    if ei_class != 2:
        return False, f"unexpected_elf_class:{ei_class}"
    if ei_data != 1:
        return False, f"unexpected_elf_endian:{ei_data}"
    e_machine = struct.unpack("<H", hdr[18:20])[0]
    arch_map = {"x86_64": 62, "aarch64": 183}
    want_machine = arch_map.get(_normalize_arch(expected_arch), 62)
    if e_machine != want_machine:
        return False, f"unexpected_elf_machine:{e_machine}"
    return True, "ok"


def parse_ldd_output(
    stdout: str,
    *,
    required_soname: str = REQUIRED_WEBVIEW_SONAME,
) -> Dict[str, Any]:
    """Parse ``LC_ALL=C ldd <binary>`` output and verify required WebKitGTK + zero missing libs."""
    missing: List[str] = []
    required_path = ""
    has_required = False
    dynamic_ok = True

    text = stdout or ""
    low = text.lower()
    if "not a dynamic executable" in low or "not a valid dynamic program" in low:
        dynamic_ok = False

    for line in text.splitlines():
        m = _LDD_LINE_RE.match(line)
        if not m:
            continue
        soname = m.group(1).strip()
        rhs = m.group(2).strip()
        rhs_low = rhs.lower()
        if rhs_low == "not found" or rhs_low.startswith("not found"):
            if soname not in missing:
                missing.append(soname)
            continue
        if soname == required_soname and rhs.startswith("/"):
            has_required = True
            required_path = rhs.split()[0]

    ok = bool(dynamic_ok and has_required and not missing)
    return {
        "ok": ok,
        "dynamic": dynamic_ok,
        "has_required_webkit": has_required,
        "required_soname": required_soname,
        "webkit_path": required_path,
        "missing_libs": missing,
    }


def _resolve_rust_runtime_paths(
    home: Optional[Path] = None,
    *,
    system_lib_dir: Path = SYSTEM_LIB_DIR,
    system_webkit_exec_dir: Path = SYSTEM_WEBKIT_EXEC_DIR,
) -> Tuple[List[str], str, bool]:
    """Return ``(lib_dirs, webkit_exec_path, has_system_webkit)`` for Rust awdesk-shell."""
    h = _home(home)
    user_lib_dirs: List[str] = []
    for rel in USER_RUNTIME_LIB_SUBDIRS:
        cand = h / rel
        if cand.is_dir():
            user_lib_dirs.append(str(cand))

    has_sys_webkit = (Path(system_lib_dir) / REQUIRED_WEBVIEW_SONAME).is_file()
    lib_dirs: List[str] = []
    if user_lib_dirs:
        if has_sys_webkit:
            lib_dirs.append(str(system_lib_dir))
        lib_dirs.extend(user_lib_dirs)

    webkit_exec_path = ""
    sys_wp = Path(system_webkit_exec_dir) / "WebKitWebProcess"
    user_wp_dir = h / USER_WEBKIT_EXEC_SUBDIR
    if not sys_wp.is_file() and (user_wp_dir / "WebKitWebProcess").is_file():
        webkit_exec_path = str(user_wp_dir)

    return lib_dirs, webkit_exec_path, has_sys_webkit


def build_rust_awdesk_shell_env(
    home: Optional[Path] = None,
    base_env: Optional[Dict[str, str]] = None,
    *,
    system_lib_dir: Path = SYSTEM_LIB_DIR,
    system_webkit_exec_dir: Path = SYSTEM_WEBKIT_EXEC_DIR,
) -> Dict[str, str]:
    """Build Linux launch/probe environment for native Rust ``awdesk-shell``.

    - Prepends existing user-space shared library dirs (``~/.local/opt/awdesk-shell/lib``,
      ``~/.local/opt/awcode/lib``) to ``LD_LIBRARY_PATH`` ONLY when present, keeping
      system ``/usr/lib64`` ahead once ``bootc upgrade`` provides ``libwebkit2gtk-4.1.so.0``.
    - Sets ``WEBKIT_EXEC_PATH`` to ``~/.local/opt/awcode/libexec/webkit2gtk-4.1`` when
      ``/usr/libexec/webkit2gtk-4.1/WebKitWebProcess`` is not yet in ``/usr`` and the
      user-space WebKit helpers exist (without clobbering an explicit caller override).
    - Defaults ``WEBKIT_DISABLE_DMABUF_RENDERER=1`` on Linux Wayland/NVIDIA while
      preserving any explicit caller value.
    """
    env = dict(base_env if base_env is not None else os.environ)
    lib_dirs, webkit_exec_path, _has_sys_webkit = _resolve_rust_runtime_paths(
        home,
        system_lib_dir=system_lib_dir,
        system_webkit_exec_dir=system_webkit_exec_dir,
    )
    if lib_dirs:
        existing_raw = str(env.get("LD_LIBRARY_PATH") or "")
        existing_parts = [p for p in existing_raw.split(":") if p]
        merged: List[str] = []
        for entry in (*lib_dirs, *existing_parts):
            if entry and entry not in merged:
                merged.append(entry)
        env["LD_LIBRARY_PATH"] = ":".join(merged)

    if webkit_exec_path and not str(env.get("WEBKIT_EXEC_PATH") or "").strip():
        env["WEBKIT_EXEC_PATH"] = webkit_exec_path

    env.setdefault("WEBKIT_DISABLE_DMABUF_RENDERER", "1")
    return env


def parse_version_tuple(raw: str) -> Optional[Tuple[int, int, int]]:
    """Extract ``(major, minor, patch)`` from a version string, tag, or JSON line."""
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("{"):
        try:
            doc = json.loads(text)
            if isinstance(doc, dict) and doc.get("version"):
                text = str(doc["version"])
        except Exception:
            pass
    m = _SEMVER_ANY_RE.search(text)
    if not m:
        return None
    return (int(m.group("major")), int(m.group("minor")), int(m.group("patch")))


def is_version_at_least(
    raw: str,
    minimum: Tuple[int, int, int] = MIN_LINUX_BROWSER_AWDESK_SHELL_VERSION,
) -> bool:
    """Return True iff *raw* parses to a semver ``>= minimum``."""
    parsed = parse_version_tuple(raw)
    return bool(parsed is not None and parsed >= minimum)


def needs_webkit_bwrap_shim(
    home: Optional[Path] = None,
    *,
    system_webkit_exec_dir: Path = SYSTEM_WEBKIT_EXEC_DIR,
) -> bool:
    """Return True when ``/usr/libexec/webkit2gtk-4.1/WebKitWebProcess`` is absent but user-space helpers exist.

    Fedora release builds of ``libwebkit2gtk-4.1.so.0`` compile with ``ENABLE_DEVELOPER_MODE=OFF``
    and hardcode ``/usr/libexec/webkit2gtk-4.1`` (ignoring ``WEBKIT_EXEC_PATH``). Wrapping launch
    in rootless ``bwrap`` bind-mounting the user-space helper directory onto ``/usr/libexec/webkit2gtk-4.1``
    unlocks WebKitGTK cleanly before ``bootc upgrade`` and is skipped automatically once native
    ``/usr/libexec/webkit2gtk-4.1/WebKitWebProcess`` is present.
    """
    h = _home(home)
    sys_wp = Path(system_webkit_exec_dir) / "WebKitWebProcess"
    user_wp = h / USER_WEBKIT_EXEC_SUBDIR / "WebKitWebProcess"
    return (not sys_wp.is_file()) and user_wp.is_file()


def _resolve_bwrap_bin(bwrap_bin: Optional[str] = None) -> str:
    if bwrap_bin is not None:
        return str(bwrap_bin).strip()
    found = shutil.which("bwrap")
    if found:
        return found
    cand = Path("/usr/bin/bwrap")
    return str(cand) if cand.is_file() and os.access(cand, os.X_OK) else ""


def build_rust_awdesk_shell_cmd(
    rust_bin: Path | str,
    extra_args: Optional[Sequence[str]] = None,
    *,
    home: Optional[Path] = None,
    system_webkit_exec_dir: Path = SYSTEM_WEBKIT_EXEC_DIR,
    host_libexec_dir: Path = HOST_LIBEXEC_DIR,
    bwrap_bin: Optional[str] = None,
) -> List[str]:
    """Build argv for launching native Rust ``awdesk-shell`` (adding rootless ``bwrap`` shim only pre-reboot)."""
    base_cmd = [str(rust_bin), *[str(a) for a in (extra_args or ())]]
    if not needs_webkit_bwrap_shim(home=home, system_webkit_exec_dir=system_webkit_exec_dir):
        return base_cmd
    bwrap_exe = _resolve_bwrap_bin(bwrap_bin)
    if not bwrap_exe:
        return base_cmd
    h = _home(home)
    libexec = Path(host_libexec_dir)
    if not libexec.is_dir():
        return base_cmd
    user_webkit_dir = h / USER_WEBKIT_EXEC_SUBDIR
    cmd: List[str] = [
        bwrap_exe,
        "--dev-bind",
        "/",
        "/",
        "--ro-bind",
        str(libexec),
        "/tmp/.awnix-host-libexec",
        "--tmpfs",
        str(libexec),
    ]
    try:
        entries = sorted(os.listdir(libexec))
    except OSError:
        entries = []
    for entry in entries:
        if entry == "webkit2gtk-4.1":
            continue
        cmd.extend(["--symlink", f"/tmp/.awnix-host-libexec/{entry}", str(libexec / entry)])
    cmd.extend(
        [
            "--ro-bind",
            str(user_webkit_dir),
            str(libexec / "webkit2gtk-4.1"),
            "--",
            *base_cmd,
        ]
    )
    return cmd


def probe_rust_awdesk_shell_version(
    target: Path,
    *,
    home: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    version_runner: Optional[Callable[[Path], str]] = None,
    timeout_s: float = 1.5,
) -> str:
    """Detect installed ``awdesk-shell`` semver string (e.g. ``'0.8.2'``) without launching GUI."""
    if version_runner is not None:
        try:
            ver = parse_version_tuple(version_runner(target))
            return f"{ver[0]}.{ver[1]}.{ver[2]}" if ver else ""
        except Exception:
            return ""

    h = _home(home)
    run_env = dict(env if env is not None else build_rust_awdesk_shell_env(home=h))
    is_elf = validate_linux_elf_binary(target)[0]
    if is_elf:
        # v0.8.2+ prints "awdesk-shell 0.8.2" and exits 0 in ~3ms;
        # v0.8.1 ignores --version and runs --smoke-server printing {"version":"0.8.1",...} on line 1.
        proc: Optional[subprocess.Popen[str]] = None
        try:
            proc = subprocess.Popen(
                [str(target), "--version", "--smoke-server", "--port", "0"],
                env=run_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
            )
            line = ""
            if proc.stdout is not None:
                import select

                ready, _, _ = select.select([proc.stdout], [], [], max(0.2, float(timeout_s)))
                if ready:
                    line = proc.stdout.readline().strip()
            ver = parse_version_tuple(line)
            if ver is not None:
                return f"{ver[0]}.{ver[1]}.{ver[2]}"
        except Exception:
            pass
        finally:
            if proc is not None:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=0.5)
                    except Exception:
                        proc.kill()
                        try:
                            proc.wait(timeout=0.5)
                        except Exception:
                            pass
                if proc.stdout is not None:
                    try:
                        proc.stdout.close()
                    except Exception:
                        pass
    else:
        # Non-ELF executable (e.g. wrapper script or unit-test stub): probe fast --version only
        try:
            res = subprocess.run(
                [str(target), "--version"],
                env=run_env,
                capture_output=True,
                text=True,
                timeout=min(1.0, float(timeout_s)),
                check=False,
            )
            first_line = (res.stdout or "").splitlines()[0].strip() if res.stdout else ""
            if "awdesk-shell" in first_line.lower() or first_line.startswith("{"):
                ver = parse_version_tuple(first_line)
                if ver is not None:
                    return f"{ver[0]}.{ver[1]}.{ver[2]}"
        except Exception:
            pass

    state_meta = _read_json_dict(h / ".local" / "share" / "awdesk" / ".awdesk-shell-state.json")
    for key in ("version", "tag"):
        ver = parse_version_tuple(str(state_meta.get(key) or ""))
        if ver is not None:
            return f"{ver[0]}.{ver[1]}.{ver[2]}"
    return ""


def _default_ldd_runner(
    binary: Path,
    ldd_bin: str = "ldd",
    *,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[int, str, str]:
    run_env = dict(env if env is not None else os.environ)
    run_env["LC_ALL"] = "C"
    proc = subprocess.run(
        [ldd_bin, str(binary)],
        capture_output=True,
        text=True,
        timeout=8.0,
        env=run_env,
        check=False,
    )
    return int(proc.returncode), proc.stdout or "", proc.stderr or ""


def probe_rust_awdesk_shell(
    home: Optional[Path] = None,
    *,
    rust_bin: Optional[Path] = None,
    ldd_bin: Optional[str] = None,
    ldd_runner: Optional[Callable[[Path], Tuple[int, str, str]]] = None,
    version_runner: Optional[Callable[[Path], str]] = None,
    required_soname: str = REQUIRED_WEBVIEW_SONAME,
    base_env: Optional[Dict[str, str]] = None,
    system_lib_dir: Path = SYSTEM_LIB_DIR,
    system_webkit_exec_dir: Path = SYSTEM_WEBKIT_EXEC_DIR,
    bwrap_bin: Optional[str] = None,
) -> Dict[str, Any]:
    """Probe whether ``~/.local/bin/awdesk-shell`` exists, resolves ``ldd`` deps, and meets version >= 0.8.2."""
    h = _home(home)
    env_bin = (os.environ.get("AWDESK_SHELL_BIN") or "").strip()
    target = (
        Path(rust_bin).expanduser()
        if rust_bin is not None
        else (Path(env_bin).expanduser() if env_bin else (h / ".local" / "bin" / "awdesk-shell"))
    )
    lib_dirs, webkit_exec_path, _has_sys_webkit = _resolve_rust_runtime_paths(
        h,
        system_lib_dir=system_lib_dir,
        system_webkit_exec_dir=system_webkit_exec_dir,
    )
    probe_env = build_rust_awdesk_shell_env(
        h,
        base_env=base_env,
        system_lib_dir=system_lib_dir,
        system_webkit_exec_dir=system_webkit_exec_dir,
    )
    needs_bwrap = needs_webkit_bwrap_shim(home=h, system_webkit_exec_dir=system_webkit_exec_dir)
    bwrap_avail = bool(_resolve_bwrap_bin(bwrap_bin))
    min_ver_str = ".".join(str(x) for x in MIN_LINUX_BROWSER_AWDESK_SHELL_VERSION)
    present = target.is_file()
    executable = bool(present and os.access(target, os.X_OK))
    base: Dict[str, Any] = {
        "path": str(target),
        "present": present,
        "executable": executable,
        "deps_ok": False,
        "has_required_webkit": False,
        "required_soname": required_soname,
        "webkit_path": "",
        "missing_libs": [],
        "lib_dirs": lib_dirs,
        "webkit_exec_path": webkit_exec_path,
        "needs_bwrap_shim": needs_bwrap,
        "bwrap_available": bwrap_avail,
        "version": "",
        "min_version": min_ver_str,
        "version_ok": False,
        "browser_only_ready": False,
        "error": None,
    }
    if not present:
        base["error"] = "binary_missing"
        return base
    if not executable:
        base["error"] = "binary_not_executable"
        return base

    effective_ldd = (ldd_bin or os.environ.get("AWDESK_LDD_BIN") or "ldd").strip() or "ldd"
    if ldd_runner is None:
        if not (shutil.which(effective_ldd) or (Path(effective_ldd).is_file() and os.access(effective_ldd, os.X_OK))):
            base["error"] = f"ldd_unavailable:{effective_ldd}"
            return base
        try:
            rc, out, err = _default_ldd_runner(target, effective_ldd, env=probe_env)
        except Exception as exc:
            base["error"] = f"ldd_exec_error:{exc}"
            return base
    else:
        try:
            rc, out, err = ldd_runner(target)
        except Exception as exc:
            base["error"] = f"ldd_exec_error:{exc}"
            return base

    parsed = parse_ldd_output(out, required_soname=required_soname)
    deps_ok = bool(rc == 0 and parsed["ok"])
    version_str = (
        probe_rust_awdesk_shell_version(
            target,
            home=h,
            env=probe_env,
            version_runner=version_runner,
        )
        if deps_ok
        else ""
    )
    version_ok = is_version_at_least(version_str)
    bwrap_ok = (not needs_bwrap) or bwrap_avail
    browser_only_ready = bool(deps_ok and version_ok and bwrap_ok)
    base.update(
        {
            "deps_ok": deps_ok,
            "has_required_webkit": parsed["has_required_webkit"],
            "webkit_path": parsed["webkit_path"],
            "missing_libs": parsed["missing_libs"],
            "ldd_rc": rc,
            "version": version_str,
            "version_ok": version_ok,
            "browser_only_ready": browser_only_ready,
            "error": None
            if deps_ok
            else (
                "missing_shared_libs"
                if parsed["missing_libs"]
                else (
                    f"missing_{required_soname}"
                    if not parsed["has_required_webkit"]
                    else (f"ldd_rc_{rc}" if rc != 0 else (err.strip() or "deps_unresolved"))
                )
            ),
        }
    )
    return base


def _find_electron_candidates(
    home: Path,
    *,
    xdg_data_home: Optional[Path] = None,
    opt_dir: Optional[Path] = None,
) -> List[Path]:
    data_dir = (
        Path(xdg_data_home).expanduser()
        if xdg_data_home is not None
        else Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share")).expanduser()
    )
    opt_base = (
        Path(opt_dir).expanduser()
        if opt_dir is not None
        else Path(os.environ.get("AWDESK_OPT_DIR") or "/opt/awdesk").expanduser()
    )
    return [
        data_dir / "awdesk" / "current" / "aitheros",
        data_dir / "awdesk" / "current" / "desk",
        opt_base / "desk",
        opt_base / "AppRun",
    ]


def find_electron_awdesk_bin(
    home: Optional[Path] = None,
    *,
    xdg_data_home: Optional[Path] = None,
    opt_dir: Optional[Path] = None,
) -> Optional[Path]:
    h = _home(home)
    for cand in _find_electron_candidates(h, xdg_data_home=xdg_data_home, opt_dir=opt_dir):
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    return None


def resolve_awdesk_runtime(
    home: Optional[Path] = None,
    *,
    runtime_override: Optional[str] = None,
    rust_bin: Optional[Path] = None,
    xdg_data_home: Optional[Path] = None,
    opt_dir: Optional[Path] = None,
    ldd_bin: Optional[str] = None,
    ldd_runner: Optional[Callable[[Path], Tuple[int, str, str]]] = None,
    version_runner: Optional[Callable[[Path], str]] = None,
) -> Dict[str, Any]:
    """Select native Rust ``awdesk-shell`` or Electron ``awdesk`` runtime on Linux.

    Policy:
    - ``AWDESK_RUNTIME=electron``: force Electron binary (never selects Rust).
    - ``AWDESK_RUNTIME=rust``: force native Rust ``~/.local/bin/awdesk-shell`` (fails if absent).
    - ``AWDESK_RUNTIME=auto`` (default): automatically prefer native Rust ``awdesk-shell``
      whenever ``~/.local/bin/awdesk-shell`` exists, ``ldd`` resolves ``libwebkit2gtk-4.1.so.0``
      with zero missing shared libraries, ``bwrap`` is available when pre-reboot user-space
      WebKit helpers are required, and version is ``>= 0.8.2`` (avoiding v0.8.1 X11 XGrabKey
      crashes on Wayland/Hyprland); otherwise gracefully fall back to Electron.
    """
    h = _home(home)
    raw_override = (
        runtime_override
        if runtime_override is not None
        else os.environ.get("AWDESK_RUNTIME", "auto")
    )
    pref = (raw_override or "auto").strip().lower()
    if pref not in VALID_RUNTIMES:
        return {
            "ok": False,
            "runtime": None,
            "selected": None,
            "binary": None,
            "override": pref,
            "reason": "invalid_runtime_override",
            "error": f"invalid AWDESK_RUNTIME={pref!r} (expected auto|rust|electron)",
        }

    rust_probe = probe_rust_awdesk_shell(
        h,
        rust_bin=rust_bin,
        ldd_bin=ldd_bin,
        ldd_runner=ldd_runner,
        version_runner=version_runner,
    )
    electron_bin = find_electron_awdesk_bin(h, xdg_data_home=xdg_data_home, opt_dir=opt_dir)

    if pref == "electron":
        if electron_bin is not None:
            return {
                "ok": True,
                "runtime": "electron",
                "selected": "electron",
                "binary": str(electron_bin),
                "override": pref,
                "reason": "override_electron",
                "rust_probe": rust_probe,
                "electron_bin": str(electron_bin),
            }
        return {
            "ok": False,
            "runtime": "electron",
            "selected": "electron",
            "binary": None,
            "override": pref,
            "reason": "electron_binary_missing",
            "rust_probe": rust_probe,
            "electron_bin": None,
        }

    if pref == "rust":
        if rust_probe["executable"]:
            return {
                "ok": True,
                "runtime": "rust",
                "selected": "rust",
                "binary": rust_probe["path"],
                "override": pref,
                "reason": "override_rust",
                "rust_probe": rust_probe,
                "electron_bin": str(electron_bin) if electron_bin else None,
            }
        return {
            "ok": False,
            "runtime": "rust",
            "selected": "rust",
            "binary": None,
            "override": pref,
            "reason": "rust_binary_missing",
            "rust_probe": rust_probe,
            "electron_bin": str(electron_bin) if electron_bin else None,
        }

    # auto: prefer native Rust awdesk-shell when binary + ldd + bwrap (if needed) + version >= 0.8.2 pass
    if rust_probe["browser_only_ready"]:
        return {
            "ok": True,
            "runtime": "rust",
            "selected": "rust",
            "binary": rust_probe["path"],
            "override": "auto",
            "reason": "rust_auto_ready",
            "rust_probe": rust_probe,
            "electron_bin": str(electron_bin) if electron_bin else None,
        }

    if electron_bin is not None:
        if not rust_probe["present"]:
            reason = "fallback_electron_no_rust_bin"
        elif not rust_probe["deps_ok"]:
            reason = "fallback_electron_missing_deps"
        elif rust_probe["needs_bwrap_shim"] and not rust_probe["bwrap_available"]:
            reason = "fallback_electron_missing_bwrap"
        else:
            reason = "fallback_electron_rust_version_too_old"
        return {
            "ok": True,
            "runtime": "electron",
            "selected": "electron",
            "binary": str(electron_bin),
            "override": "auto",
            "reason": reason,
            "rust_probe": rust_probe,
            "electron_bin": str(electron_bin),
        }

    return {
        "ok": False,
        "runtime": None,
        "selected": None,
        "binary": None,
        "override": "auto",
        "reason": "no_runtime_available",
        "rust_probe": rust_probe,
        "electron_bin": None,
    }


def sync_awdesk_shell_linux(
    home: Path,
    *,
    enabled: bool = True,
    dry_run: bool = False,
    allow_remote: bool = True,
    repo: str = DEFAULT_AWDESK_SHELL_REPO,
    tag: str = "",
    release_base_url: str = "",
    asset_name: str = DEFAULT_AWDESK_SHELL_ASSET,
    sha_asset_name: str = DEFAULT_AWDESK_SHELL_SHA_ASSET,
    local_dir: Optional[Path] = None,
    timeout_s: int = 45,
    http_opener: Optional[Callable[[urllib.request.Request, float], Any]] = None,
    git_ls_remote_fn: Optional[Callable[[str, str, float], Tuple[int, str, str]]] = None,
    host_arch: Optional[str] = None,
    is_wsl: Optional[bool] = None,
    ldd_runner: Optional[Callable[[Path], Tuple[int, str, str]]] = None,
) -> Dict[str, Any]:
    """Pull ``awdesk-shell-linux-x86_64-webview`` verified against ``SHA256SUMS.txt`` into ``~/.local/bin/awdesk-shell``.

    Fail-closed invariants:
    - Refuses any install if ``SHA256SUMS.txt`` is missing, lacks *asset_name*,
      fails SHA-256 verification, or fails ELF64/x86_64 header validation.
    - Existing ``~/.local/bin/awdesk-shell`` is preserved untouched on every error/offline path.
    - Idempotent: checks ``SHA256SUMS.txt`` first and skips downloading the binary
      when the installed executable already matches the expected digest.
    """
    h = _home(home)
    dst_bin = h / ".local" / "bin" / "awdesk-shell"
    state_path = h / ".local" / "share" / "awdesk" / ".awdesk-shell-state.json"
    preserved_existing = dst_bin.is_file() and os.access(dst_bin, os.X_OK)
    arch = _normalize_arch(host_arch)
    wsl = _is_wsl_kernel() if is_wsl is None else bool(is_wsl)

    def _result(status: str, **extra: Any) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "status": status,
            "dest": str(dst_bin),
            "asset": asset_name,
            "arch": arch,
            "changed": False,
            "preserved_existing": dst_bin.is_file() and os.access(dst_bin, os.X_OK),
        }
        out.update(extra)
        if "runtime" not in out:
            out["runtime"] = probe_rust_awdesk_shell(h, rust_bin=dst_bin, ldd_runner=ldd_runner)
        return out

    if not enabled:
        return _result("disabled")
    if wsl:
        return _result("skipped_wsl")
    if arch not in SUPPORTED_LINUX_ARCHES:
        return _result("skipped_arch")

    # 1. Local directory sync (airgapped / local release artifacts)
    if local_dir is not None:
        ldir = Path(local_dir).expanduser()
        local_bin = ldir / asset_name
        local_sha = ldir / sha_asset_name
        if local_bin.is_file():
            if not local_sha.is_file():
                return _result("error", mode="local", source=str(local_bin), error="missing_sha256sums")
            expected_sha = parse_sha256sums_for_asset(
                local_sha.read_text(encoding="utf-8", errors="replace"),
                asset_name=asset_name,
            )
            if not expected_sha:
                return _result("error", mode="local", source=str(local_bin), error="missing_sha256_entry")
            got_sha = _sha256_file(local_bin)
            if got_sha != expected_sha:
                return _result(
                    "error",
                    mode="local",
                    source=str(local_bin),
                    error=f"sha256_mismatch expected={expected_sha[:12]} got={got_sha[:12]}",
                )
            elf_ok, elf_reason = validate_linux_elf_binary(local_bin, expected_arch=arch)
            if not elf_ok:
                return _result("error", mode="local", source=str(local_bin), error=f"invalid_elf_binary:{elf_reason}")
            if preserved_existing and _sha256_file(dst_bin) == expected_sha:
                return _result("up_to_date", mode="local", source=str(local_bin), sha256=expected_sha)
            if dry_run:
                return _result(
                    "would_converge",
                    mode="local",
                    source=str(local_bin),
                    sha256=expected_sha,
                    changed=True,
                )
            dst_bin.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".awdesk-shell.tmp.", dir=str(dst_bin.parent))
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as out_fh, local_bin.open("rb") as in_fh:
                    shutil.copyfileobj(in_fh, out_fh, length=262144)
                    out_fh.flush()
                    os.fsync(out_fh.fileno())
                os.chmod(tmp_path, 0o755)
                os.replace(tmp_path, dst_bin)
            finally:
                if tmp_path.exists():
                    tmp_path.unlink(missing_ok=True)
            _atomic_write_json(
                state_path,
                {
                    "mode": "local",
                    "source": str(local_bin),
                    "asset": asset_name,
                    "sha256": expected_sha,
                    "size_bytes": dst_bin.stat().st_size,
                    "updated_at": _now_iso(),
                },
            )
            return _result(
                "converged",
                mode="local",
                source=str(local_bin),
                sha256=expected_sha,
                changed=True,
            )

    # 2. Remote GitHub release convergence
    if not allow_remote:
        cur_sha = _sha256_file(dst_bin) if preserved_existing else ""
        return _result(
            "up_to_date" if preserved_existing else "skipped_local_only",
            mode="local_only",
            sha256=cur_sha or None,
        )

    if http_opener is None and os.environ.get("AITHER_TEST_OFFLINE") == "1":
        cur_sha = _sha256_file(dst_bin) if preserved_existing else ""
        return _result(
            "up_to_date" if preserved_existing else "offline",
            mode="remote",
            sha256=cur_sha or None,
            error=None if preserved_existing else "AITHER_TEST_OFFLINE=1",
        )

    opener = http_opener or (lambda req, timeout: urllib.request.urlopen(req, timeout=timeout))
    repo_clean = (repo or DEFAULT_AWDESK_SHELL_REPO).strip().strip("/")
    eff_base_url = (release_base_url or os.environ.get("AITHER_AWDESK_SHELL_BASE_URL") or "").strip().rstrip("/")
    eff_tag = (tag or os.environ.get("AITHER_AWDESK_SHELL_TAG") or "").strip()

    if not eff_base_url:
        if not eff_tag:
            eff_tag, tag_err = discover_latest_awdesk_shell_tag(
                repo=repo_clean,
                timeout_s=min(float(timeout_s), 15.0),
                http_opener=http_opener,
                git_ls_remote_fn=git_ls_remote_fn,
            )
            if not eff_tag:
                return _result(
                    "offline",
                    mode="remote",
                    repo=repo_clean,
                    error=tag_err or "tag_discovery_failed",
                )
        eff_base_url = f"https://github.com/{repo_clean}/releases/download/{eff_tag}"

    sha_url = f"{eff_base_url}/{sha_asset_name}"
    bin_url = f"{eff_base_url}/{asset_name}"

    # Step 2a: Fetch and validate SHA256SUMS.txt FIRST (fail closed)
    try:
        req_sha = urllib.request.Request(sha_url, headers={"User-Agent": "awnix-fleet-checkin/1.0"})
        with opener(req_sha, min(float(timeout_s), 15.0)) as resp_sha:
            sha_status = int(getattr(resp_sha, "status", 200))
            sha_raw = resp_sha.read()
        if not (200 <= sha_status < 300):
            return _result(
                "offline" if sha_status >= 500 or sha_status == 404 else "error",
                mode="remote",
                tag=eff_tag or None,
                sha_url=sha_url,
                error=f"sha256sums_http_{sha_status}",
            )
    except urllib.error.HTTPError as exc:
        return _result(
            "offline" if exc.code >= 500 or exc.code == 404 else "error",
            mode="remote",
            tag=eff_tag or None,
            sha_url=sha_url,
            error=f"sha256sums_http_{exc.code}",
        )
    except Exception as exc:
        return _result(
            "offline",
            mode="remote",
            tag=eff_tag or None,
            sha_url=sha_url,
            error=f"{type(exc).__name__}: {exc}",
        )

    expected_sha = parse_sha256sums_for_asset(
        sha_raw.decode("utf-8", errors="replace"),
        asset_name=asset_name,
    )
    if not expected_sha:
        return _result(
            "error",
            mode="remote",
            tag=eff_tag or None,
            sha_url=sha_url,
            error="missing_sha256_entry",
        )

    # Step 2b: Idempotency check before downloading multi-MB binary
    if preserved_existing:
        cur_sha = _sha256_file(dst_bin)
        if cur_sha == expected_sha:
            if not dry_run:
                meta = _read_json_dict(state_path)
                if meta.get("sha256") != expected_sha or (eff_tag and meta.get("tag") != eff_tag):
                    _atomic_write_json(
                        state_path,
                        {
                            "mode": "remote",
                            "repo": repo_clean,
                            "tag": eff_tag or meta.get("tag"),
                            "asset": asset_name,
                            "sha256": expected_sha,
                            "binary_url": bin_url,
                            "sha_url": sha_url,
                            "size_bytes": dst_bin.stat().st_size,
                            "updated_at": _now_iso(),
                        },
                    )
            return _result(
                "up_to_date",
                mode="remote",
                tag=eff_tag or None,
                sha256=expected_sha,
                binary_url=bin_url,
                sha_url=sha_url,
            )

    if dry_run:
        return _result(
            "would_converge",
            mode="remote",
            tag=eff_tag or None,
            sha256=expected_sha,
            binary_url=bin_url,
            sha_url=sha_url,
            changed=True,
        )

    # Step 2c: Stream binary into temp file, verify SHA-256 + ELF64/x86_64, atomic swap
    dst_bin.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".awdesk-shell.tmp.", dir=str(dst_bin.parent))
    tmp_path = Path(tmp_name)
    try:
        req_bin = urllib.request.Request(bin_url, headers={"User-Agent": "awnix-fleet-checkin/1.0"})
        hasher = hashlib.sha256()
        total_bytes = 0
        with os.fdopen(fd, "wb") as out_fh:
            with opener(req_bin, float(timeout_s)) as resp_bin:
                bin_status = int(getattr(resp_bin, "status", 200))
                if not (200 <= bin_status < 300):
                    return _result(
                        "offline" if bin_status >= 500 or bin_status == 404 else "error",
                        mode="remote",
                        tag=eff_tag or None,
                        binary_url=bin_url,
                        error=f"binary_http_{bin_status}",
                    )
                while True:
                    chunk = resp_bin.read(262144)
                    if not chunk:
                        break
                    hasher.update(chunk)
                    out_fh.write(chunk)
                    total_bytes += len(chunk)
            out_fh.flush()
            os.fsync(out_fh.fileno())

        got_sha = hasher.hexdigest()
        if got_sha != expected_sha:
            return _result(
                "error",
                mode="remote",
                tag=eff_tag or None,
                binary_url=bin_url,
                sha_url=sha_url,
                error=f"sha256_mismatch expected={expected_sha[:12]} got={got_sha[:12]}",
            )

        elf_ok, elf_reason = validate_linux_elf_binary(tmp_path, expected_arch=arch)
        if not elf_ok:
            return _result(
                "error",
                mode="remote",
                tag=eff_tag or None,
                binary_url=bin_url,
                sha_url=sha_url,
                error=f"invalid_elf_binary:{elf_reason}",
            )

        os.chmod(tmp_path, 0o755)
        os.replace(tmp_path, dst_bin)
        _atomic_write_json(
            state_path,
            {
                "mode": "remote",
                "repo": repo_clean,
                "tag": eff_tag or None,
                "asset": asset_name,
                "sha256": got_sha,
                "binary_url": bin_url,
                "sha_url": sha_url,
                "size_bytes": total_bytes,
                "updated_at": _now_iso(),
            },
        )
        return _result(
            "converged",
            mode="remote",
            tag=eff_tag or None,
            sha256=got_sha,
            binary_url=bin_url,
            sha_url=sha_url,
            size_bytes=total_bytes,
            changed=True,
        )
    except urllib.error.HTTPError as exc:
        return _result(
            "offline" if exc.code >= 500 or exc.code == 404 else "error",
            mode="remote",
            tag=eff_tag or None,
            binary_url=bin_url,
            error=f"binary_http_{exc.code}",
        )
    except Exception as exc:
        return _result(
            "offline",
            mode="remote",
            tag=eff_tag or None,
            binary_url=bin_url,
            error=f"{type(exc).__name__}: {exc}",
        )
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _self_test() -> int:
    # 1. Semver sorting
    assert select_latest_awdesk_shell_tag(
        [
            "refs/tags/awdesk-shell-v0.8.0",
            "refs/tags/awdesk-shell-v0.10.0-rc1",
            "refs/tags/awdesk-shell-v0.9.2",
            "refs/tags/desk-v0.9.9",
        ]
    ) == "awdesk-shell-v0.9.2"
    # 2. SHA256SUMS parsing
    sample = (
        "31db9897464e2142e3d0a5362d87aaed85dcee08d22890edc88f7e35ac1577fe  AitherOS.exe\n"
        "556e704a8bb78c49ec6fc303bd97093a5d7b0c701d580d0439e2f3c0e8f35d50  awdesk-shell-linux-x86_64-webview\n"
    )
    assert (
        parse_sha256sums_for_asset(sample)
        == "556e704a8bb78c49ec6fc303bd97093a5d7b0c701d580d0439e2f3c0e8f35d50"
    )
    assert parse_sha256sums_for_asset(sample, "missing-asset") == ""
    # 3. ELF header validator
    good_elf = b"\x7fELF\x02\x01\x01" + (b"\x00" * 11) + struct.pack("<H", 62) + (b"\x00" * 44)
    assert validate_linux_elf_binary(good_elf)[0] is True
    assert validate_linux_elf_binary(b"<html>404</html>" * 8)[0] is False
    # 4. ldd parser
    ok_ldd = (
        "\tlinux-vdso.so.1 (0x00007fff)\n"
        "\tlibwebkit2gtk-4.1.so.0 => /lib64/libwebkit2gtk-4.1.so.0 (0x00007f)\n"
        "\tlibgtk-3.so.0 => /lib64/libgtk-3.so.0 (0x00007f)\n"
    )
    bad_ldd = (
        "\tlibwebkit2gtk-4.1.so.0 => not found\n"
        "\tlibgtk-3.so.0 => /lib64/libgtk-3.so.0 (0x00007f)\n"
    )
    assert parse_ldd_output(ok_ldd)["ok"] is True
    assert parse_ldd_output(bad_ldd)["ok"] is False
    assert parse_ldd_output(bad_ldd)["missing_libs"] == ["libwebkit2gtk-4.1.so.0"]
    # 5. User-space runtime env helper
    with tempfile.TemporaryDirectory(prefix="awnix-awdesk-shell-st-") as td:
        h = Path(td)
        (h / ".local/opt/awdesk-shell/lib").mkdir(parents=True)
        (h / ".local/opt/awcode/lib").mkdir(parents=True)
        wp = h / ".local/opt/awcode/libexec/webkit2gtk-4.1/WebKitWebProcess"
        wp.parent.mkdir(parents=True)
        wp.write_bytes(b"")
        env_no_sys = build_rust_awdesk_shell_env(
            home=h,
            base_env={},
            system_lib_dir=h / "no-sys-lib",
            system_webkit_exec_dir=h / "no-sys-libexec",
        )
        assert env_no_sys["LD_LIBRARY_PATH"].startswith(str(h / ".local/opt/awdesk-shell/lib"))
        assert env_no_sys["WEBKIT_EXEC_PATH"] == str(wp.parent)
        assert env_no_sys["WEBKIT_DISABLE_DMABUF_RENDERER"] == "1"
        assert needs_webkit_bwrap_shim(home=h, system_webkit_exec_dir=h / "no-sys-libexec") is True
        fake_libexec = h / "host-libexec"
        fake_libexec.mkdir()
        (fake_libexec / "openssh").mkdir()
        bcmd = build_rust_awdesk_shell_cmd(
            h / ".local/bin/awdesk-shell",
            ["--port", "47941", "--browser-only"],
            home=h,
            system_webkit_exec_dir=h / "no-sys-libexec",
            host_libexec_dir=fake_libexec,
            bwrap_bin="/usr/bin/bwrap",
        )
        assert bcmd[0] == "/usr/bin/bwrap"
        assert "--ro-bind" in bcmd and str(wp.parent) in bcmd
        assert bcmd[-5:] == ["--", str(h / ".local/bin/awdesk-shell"), "--port", "47941", "--browser-only"]
        assert is_version_at_least("0.8.1") is False
        assert is_version_at_least("awdesk-shell 0.8.2") is True
        assert is_version_at_least('{"version":"0.8.2"}') is True
    print("awnix_awdesk_shell: PASS")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="awnix_awdesk_shell",
        description="AitherOS native Rust awdesk-shell Linux sync and runtime probe",
    )
    parser.add_argument("--self-test", action="store_true", help="Run built-in self-tests")
    sub = parser.add_subparsers(dest="cmd")

    p_rt = sub.add_parser("runtime", help="Inspect resolved awdesk Linux runtime (rust vs electron)")
    p_rt.add_argument("--json", action="store_true", help="Output JSON")
    p_rt.add_argument("--override", default=None, help="Explicit runtime override (auto|rust|electron)")

    p_sync = sub.add_parser("sync", help="Download and verify awdesk-shell-linux-x86_64-webview")
    p_sync.add_argument("--dry-run", action="store_true", help="Inspect without writing files")
    p_sync.add_argument("--tag", default="", help="Pin explicit release tag (e.g. awdesk-shell-v0.8.0)")
    p_sync.add_argument("--local-dir", default="", help="Install from local directory with SHA256SUMS.txt")
    p_sync.add_argument("--json", action="store_true", help="Output JSON")

    args = parser.parse_args(argv)
    if args.self_test:
        return _self_test()

    if args.cmd == "runtime":
        info = resolve_awdesk_runtime(Path.home(), runtime_override=args.override)
        if args.json:
            print(json.dumps(info, indent=2))
        else:
            if info.get("ok"):
                print(f"awdesk runtime: {info['runtime']} ({info['binary']}) [{info['reason']}]")
            else:
                print(f"awdesk runtime: unavailable [{info.get('reason')}]", file=sys.stderr)
        return 0 if info.get("ok") else 1

    if args.cmd == "sync":
        res = sync_awdesk_shell_linux(
            Path.home(),
            dry_run=bool(args.dry_run),
            tag=str(args.tag or ""),
            local_dir=Path(args.local_dir).expanduser() if args.local_dir else None,
        )
        if args.json:
            print(json.dumps(res, indent=2))
        else:
            print(f"awdesk-shell sync: status={res['status']} dest={res['dest']} tag={res.get('tag')}")
        return 0 if res["status"] in ("converged", "up_to_date", "would_converge", "disabled", "skipped_wsl", "skipped_arch") else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
