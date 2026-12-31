"""Session-wide headless test isolation and live-GUI spawn guard for desktop/linux/tests.

Prevents pytest runs from ever spawning real GUI windows (ArtCraft, ZeroAuthy,
SalesCompel, foot, Chromium, GTK4/WebKitGTK A2UI windows, etc.) on a developer's
live Wayland/Hyprland/X11 session while preserving:
  - GTK3 / GTK4 `Gtk.CssProvider` headless CSS parse checks
  - Tests that create fake binaries (`hyprctl`, `chromium-browser`, `artcraft`)
    under pytest's temp directory (`tmp_path` / `/tmp`)
  - Tests that monkeypatch or `mock.patch` `subprocess.Popen` / `subprocess.run`
  - Explicit opt-in live display testing via `AITHER_TEST_ALLOW_LIVE_DISPLAY=1`
"""
from __future__ import annotations

import os
import shlex
import shutil
_ORIG_SHUTIL_WHICH = shutil.which
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Tuple

import pytest

ALLOW_LIVE_DISPLAY_ENV = "AITHER_TEST_ALLOW_LIVE_DISPLAY"
HEADLESS_GUARD_ENV = "AWNIX_HEADLESS_TEST_GUARD"
LIVE_DISPLAY_ENV_VARS: Tuple[str, ...] = (
    "WAYLAND_DISPLAY",
    "DISPLAY",
    "HYPRLAND_INSTANCE_SIGNATURE",
)

# Real desktop/GUI executables that must never be launched live during headless pytest
# (unless the executable path lives inside a test temp dir such as pytest tmp_path).
BLOCKED_GUI_EXES = frozenset({
    "artcraft",
    "awnix-artcraft",
    "foot",
    "kitty",
    "alacritty",
    "ghostty",
    "wezterm",
    "xterm",
    "chromium-browser",
    "chromium",
    "google-chrome",
    "google-chrome-stable",
    "brave-browser",
    "firefox",
    "xdg-open",
    "zenity",
    "kdialog",
    "hyprlock",
    "swaylock",
    "waybar",
    "aitheros",
    "awnix-open-browser",
})

# Flags/subcommands that are pure inspection/self-test/dry-run and never open a GUI window.
SAFE_INSPECTION_TOKENS = frozenset({
    "--help",
    "-h",
    "--version",
    "-v",
    "--self-test",
    "--check-runtime",
    "--status",
    "--dry-run",
    "--calc-geometry",
    "--no-gui",
    "status",
    "list",
    "doctor",
})

_TEMP_ROOTS: Tuple[str, ...] = tuple(
    dict.fromkeys(
        str(Path(p).resolve())
        for p in (tempfile.gettempdir(), "/tmp")
        if p
    )
)


def _is_temp_path(candidate: str) -> bool:
    s = str(candidate or "").strip()
    if not s or "/" not in s:
        return False
    try:
        resolved = str(Path(s).resolve())
    except OSError:
        resolved = os.path.abspath(s)
    return any(resolved == root or resolved.startswith(root + os.sep) for root in _TEMP_ROOTS)


def _resolve_exe_path(exe: str, env: Optional[Mapping[str, str]] = None) -> str:
    s = str(exe or "").strip()
    if not s:
        return ""
    if "/" in s:
        return s
    path_val = (env.get("PATH") if env is not None else None) or os.environ.get("PATH", "")
    found = _ORIG_SHUTIL_WHICH(s, path=path_val)
    return found or s


def _normalize_argv(args: Any) -> list[str]:
    if isinstance(args, (str, bytes, os.PathLike)):
        text = os.fsdecode(args)
        try:
            return shlex.split(text)
        except ValueError:
            return text.split()
    if isinstance(args, Sequence):
        return [os.fsdecode(x) for x in args]
    return []


def _unwrap_launcher_prefix(tokens: list[str]) -> list[str]:
    """Unwrap transparent prefixes like `env ...`, `systemd-run ... --`, `nohup`, `hyprctl dispatch exec --`."""
    cur = list(tokens)
    for _ in range(6):
        if not cur:
            break
        head = Path(cur[0]).name.lower()
        if head == "env":
            idx = 1
            while idx < len(cur) and (cur[idx].startswith("-") or "=" in cur[idx]):
                if cur[idx] in ("-u", "-C", "-S") and idx + 1 < len(cur):
                    idx += 2
                    continue
                idx += 1
            cur = cur[idx:]
            continue
        if head == "nohup":
            cur = cur[1:]
            continue
        if head == "systemd-run" and "--" in cur:
            cur = cur[cur.index("--") + 1 :]
            continue
        if head == "hyprctl" and len(cur) >= 3 and cur[1] == "dispatch" and cur[2] == "exec":
            rest = cur[3:]
            if rest and rest[0] == "--":
                rest = rest[1:]
            if len(rest) == 1 and " " in rest[0]:
                cur = _normalize_argv(rest[0])
            else:
                cur = rest
            continue
        break
    return cur


def is_blocked_gui_command(
    args: Any,
    *,
    env: Optional[Mapping[str, str]] = None,
    shell: bool = False,
) -> Tuple[bool, str]:
    """Return `(True, reason)` if `args` would spawn a real live GUI window during headless pytest."""
    eff_env = env if env is not None else os.environ
    if str(eff_env.get(ALLOW_LIVE_DISPLAY_ENV) or os.environ.get(ALLOW_LIVE_DISPLAY_ENV) or "") == "1":
        return False, ""

    tokens = _normalize_argv(args)
    if not tokens:
        return False, ""
    tokens = _unwrap_launcher_prefix(tokens)
    if not tokens:
        return False, ""

    exe_raw = tokens[0]
    exe_name = Path(exe_raw).name.lower()
    rest = tokens[1:]

    # Unwrap `sh -c <cmd>` / `bash -c <cmd>` / `bash -lc <cmd>` to inspect inner command.
    if exe_name in ("sh", "bash", "zsh", "dash") and rest:
        if rest[0] in ("-c", "-lc", "-cl") and len(rest) >= 2:
            return is_blocked_gui_command(rest[1], env=eff_env, shell=True)
        # `bash -n <script>` syntax check is always safe.
        if rest[0] == "-n":
            return False, ""
        # `bash /path/to/script ...` -> inspect the script being executed.
        if not rest[0].startswith("-"):
            tokens = rest
            exe_raw = tokens[0]
            exe_name = Path(exe_raw).name.lower()
            rest = tokens[1:]

    # Unwrap `python3 /path/to/script ...` (never blocks `python3 -c` CSS checks or `-m`).
    if exe_name == "python" or exe_name.startswith("python3"):
        idx = 0
        while idx < len(rest):
            tok = rest[idx]
            if tok in ("-c", "-m"):
                return False, ""
            if tok in ("-W", "-X"):
                idx += 2
                continue
            if tok.startswith("-"):
                idx += 1
                continue
            tokens = rest[idx:]
            exe_raw = tokens[0]
            exe_name = Path(exe_raw).name.lower()
            rest = tokens[1:]
            break
        else:
            return False, ""

    resolved = _resolve_exe_path(exe_raw, eff_env)
    if _is_temp_path(exe_raw) or _is_temp_path(resolved):
        return False, ""

    rest_low = {str(t).strip().lower() for t in rest}

    # Explicit inspection / dry-run / headless-safe invocations are allowed.
    if rest_low & {"--help", "-h", "--version", "--self-test", "--check-runtime", "--status", "--dry-run", "--calc-geometry"}:
        return False, ""

    # Native ArtCraft AppDir AppRun binary
    if exe_name == "apprun" and "artcraft" in resolved.lower():
        return True, f"native ArtCraft AppRun ({resolved})"

    # awnix-a2ui-host GUI rendering / window spawning
    if exe_name == "awnix-a2ui-host":
        if "--render-window" in rest_low:
            return True, "awnix-a2ui-host --render-window"
        if rest and rest[0].strip().lower() == "prompt":
            return True, "awnix-a2ui-host prompt"
        if rest and rest[0].strip().lower() in ("spawn", "launch") and "--no-gui" not in rest_low:
            return True, f"awnix-a2ui-host {rest[0]} without --no-gui"
        return False, ""

    # awnix-open-app: allow when a fake test `chromium-browser` or `hyprctl` is staged in a temp PATH dir
    # (used by test_app_launch_recall.py, test_window_clamping.py, test_v1_acceptance.py),
    # block only when it would invoke the real system browser.
    if exe_name == "awnix-open-app":
        chrome_resolved = _resolve_exe_path("chromium-browser", eff_env)
        hypr_resolved = _resolve_exe_path("hyprctl", eff_env)
        if _is_temp_path(chrome_resolved) or _is_temp_path(hypr_resolved):
            return False, ""
        return True, f"awnix-open-app with live browser ({chrome_resolved})"

    # Direct real GUI binaries
    if exe_name in BLOCKED_GUI_EXES:
        return True, f"live GUI binary {exe_name!r} ({resolved})"

    # Shell string containing a chained real GUI launch (e.g. `foo && artcraft`)
    if shell and len(tokens) > 1:
        for sep in ("&&", "||", ";"):
            if sep in tokens:
                idx = tokens.index(sep)
                blocked, reason = is_blocked_gui_command(tokens[idx + 1 :], env=eff_env, shell=True)
                if blocked:
                    return True, reason

    return False, ""


@pytest.fixture(scope="session", autouse=True)
def _isolate_headless_display_and_guard_gui_spawns():
    """Strip live desktop display env vars and block accidental real GUI spawns for the whole test session."""
    if os.environ.get(ALLOW_LIVE_DISPLAY_ENV) == "1":
        yield
        return

    saved_env = {
        k: os.environ.get(k)
        for k in (*LIVE_DISPLAY_ENV_VARS, "XDG_RUNTIME_DIR", HEADLESS_GUARD_ENV, "AITHER_TEST_OFFLINE")
    }

    isolated_rt = tempfile.mkdtemp(prefix="awnix-pytest-rt-")
    try:
        os.chmod(isolated_rt, 0o700)
    except OSError:
        pass

    for var in LIVE_DISPLAY_ENV_VARS:
        os.environ.pop(var, None)
    os.environ["XDG_RUNTIME_DIR"] = isolated_rt
    os.environ[HEADLESS_GUARD_ENV] = "1"
    os.environ.setdefault("AITHER_TEST_OFFLINE", "1")

    orig_popen = subprocess.Popen
    orig_execv = os.execv
    orig_execvp = os.execvp
    orig_execve = os.execve
    orig_execvpe = os.execvpe

    class _GuardedPopen(orig_popen):  # type: ignore[misc, valid-type]
        def __init__(self, args: Any, *pargs: Any, **kwargs: Any) -> None:
            blocked, reason = is_blocked_gui_command(
                args,
                env=kwargs.get("env"),
                shell=bool(kwargs.get("shell", False)),
            )
            if blocked:
                raise RuntimeError(
                    f"[conftest GUI guard] Blocked live GUI spawn during headless pytest: {args!r} ({reason}). "
                    f"Set {ALLOW_LIVE_DISPLAY_ENV}=1 only for intentional interactive tests."
                )
            super().__init__(args, *pargs, **kwargs)

    def _guard_exec(orig_fn: Any, path_or_file: Any, argv: Any, *extra: Any) -> Any:
        env_arg = extra[0] if extra and isinstance(extra[0], Mapping) else None
        cmd = list(argv) if isinstance(argv, (list, tuple)) and argv else [path_or_file]
        blocked, reason = is_blocked_gui_command(cmd, env=env_arg)
        if not blocked:
            blocked, reason = is_blocked_gui_command([path_or_file, *cmd[1:]], env=env_arg)
        if blocked:
            raise RuntimeError(
                f"[conftest GUI guard] Blocked live GUI exec during headless pytest: {path_or_file!r} {argv!r} ({reason})."
            )
        return orig_fn(path_or_file, argv, *extra)

    subprocess.Popen = _GuardedPopen  # type: ignore[misc]
    os.execv = lambda p, a: _guard_exec(orig_execv, p, a)  # type: ignore[assignment]
    os.execvp = lambda f, a: _guard_exec(orig_execvp, f, a)  # type: ignore[assignment]
    os.execve = lambda p, a, e: _guard_exec(orig_execve, p, a, e)  # type: ignore[assignment]
    os.execvpe = lambda f, a, e: _guard_exec(orig_execvpe, f, a, e)  # type: ignore[assignment]

    try:
        yield {
            "runtime_dir": isolated_rt,
            "stripped_vars": LIVE_DISPLAY_ENV_VARS,
        }
    finally:
        subprocess.Popen = orig_popen  # type: ignore[misc]
        os.execv = orig_execv
        os.execvp = orig_execvp
        os.execve = orig_execve
        os.execvpe = orig_execvpe
        for k, prev in saved_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
        shutil.rmtree(isolated_rt, ignore_errors=True)
