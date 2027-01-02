"""Tests for zero-Electron Rust awdesk-shell v0.8.2+ runtime env, bwrap shim, :47941 coexistence, and multi-tab openAW."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
AWDESK_BIN = LINUX_DIR / "awdesk"
AWDESK_SHELL_MOD = LINUX_DIR / "awnix_awdesk_shell.py"
OPEN_BROWSER_BIN = LINUX_DIR / "awnix-open-browser"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _write_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


LDD_OK = (
    "\tlinux-vdso.so.1 (0x00007fff)\n"
    "\tlibwebkit2gtk-4.1.so.0 => /tmp/user/libwebkit2gtk-4.1.so.0 (0x00007f01)\n"
    "\tlibxdo.so.3 => /tmp/user/libxdo.so.3 (0x00007f02)\n"
    "\tlibc.so.6 => /lib64/libc.so.6 (0x00007f03)\n"
)


def test_build_rust_awdesk_shell_env_prefers_system_post_bootc_and_bundles_userspace_pre_reboot(tmp_path: Path):
    aas = _load_mod("aas_env_test", AWDESK_SHELL_MOD)
    home = tmp_path / "home"
    xdo_lib = home / ".local/opt/awdesk-shell/lib"
    wk_lib = home / ".local/opt/awcode/lib"
    wk_exec = home / ".local/opt/awcode/libexec/webkit2gtk-4.1"
    xdo_lib.mkdir(parents=True)
    wk_lib.mkdir(parents=True)
    wk_exec.mkdir(parents=True)
    (wk_exec / "WebKitWebProcess").write_bytes(b"")

    sys_lib = tmp_path / "sys_lib64"
    sys_exec = tmp_path / "sys_libexec_wk"
    sys_lib.mkdir()
    sys_exec.mkdir()

    # Pre-reboot: /usr/lib64/libwebkit2gtk-4.1.so.0 and /usr/libexec/webkit2gtk-4.1/WebKitWebProcess absent
    env_pre = aas.build_rust_awdesk_shell_env(
        home=home,
        base_env={"LD_LIBRARY_PATH": "/opt/custom/lib"},
        system_lib_dir=sys_lib,
        system_webkit_exec_dir=sys_exec,
    )
    assert env_pre["LD_LIBRARY_PATH"].split(":") == [str(xdo_lib), str(wk_lib), "/opt/custom/lib"]
    assert env_pre["WEBKIT_EXEC_PATH"] == str(wk_exec)
    assert env_pre["WEBKIT_DISABLE_DMABUF_RENDERER"] == "1"

    # Explicit caller overrides for WEBKIT_EXEC_PATH and WEBKIT_DISABLE_DMABUF_RENDERER are preserved
    env_override = aas.build_rust_awdesk_shell_env(
        home=home,
        base_env={"WEBKIT_EXEC_PATH": "/custom/wk", "WEBKIT_DISABLE_DMABUF_RENDERER": "0"},
        system_lib_dir=sys_lib,
        system_webkit_exec_dir=sys_exec,
    )
    assert env_override["WEBKIT_EXEC_PATH"] == "/custom/wk"
    assert env_override["WEBKIT_DISABLE_DMABUF_RENDERER"] == "0"

    # Post-bootc upgrade: /usr/lib64/libwebkit2gtk-4.1.so.0 + /usr/libexec/webkit2gtk-4.1/WebKitWebProcess exist
    (sys_lib / "libwebkit2gtk-4.1.so.0").write_bytes(b"")
    (sys_exec / "WebKitWebProcess").write_bytes(b"")
    env_post = aas.build_rust_awdesk_shell_env(
        home=home,
        base_env={},
        system_lib_dir=sys_lib,
        system_webkit_exec_dir=sys_exec,
    )
    assert env_post["LD_LIBRARY_PATH"].split(":")[0] == str(sys_lib)
    assert str(xdo_lib) in env_post["LD_LIBRARY_PATH"].split(":")
    assert "WEBKIT_EXEC_PATH" not in env_post
    assert env_post["WEBKIT_DISABLE_DMABUF_RENDERER"] == "1"

    # Clean host with no user-space dirs leaves LD_LIBRARY_PATH untouched
    empty_home = tmp_path / "empty_home"
    empty_home.mkdir()
    env_clean = aas.build_rust_awdesk_shell_env(
        home=empty_home,
        base_env={},
        system_lib_dir=sys_lib,
        system_webkit_exec_dir=sys_exec,
    )
    assert "LD_LIBRARY_PATH" not in env_clean
    assert "WEBKIT_EXEC_PATH" not in env_clean
    assert env_clean["WEBKIT_DISABLE_DMABUF_RENDERER"] == "1"


def test_bwrap_pre_reboot_shim_wraps_and_auto_skips_when_system_webkit_present(tmp_path: Path):
    aas = _load_mod("aas_bwrap_test", AWDESK_SHELL_MOD)
    home = tmp_path / "home"
    wk_exec = home / ".local/opt/awcode/libexec/webkit2gtk-4.1"
    wk_exec.mkdir(parents=True)
    (wk_exec / "WebKitWebProcess").write_bytes(b"")

    host_libexec = tmp_path / "host_libexec"
    host_libexec.mkdir()
    (host_libexec / "openssh").mkdir()
    (host_libexec / "polkit-1").mkdir()

    sys_wk_missing = tmp_path / "no_sys_wk"
    rust_bin = home / ".local/bin/awdesk-shell"

    assert aas.needs_webkit_bwrap_shim(home=home, system_webkit_exec_dir=sys_wk_missing) is True
    wrapped = aas.build_rust_awdesk_shell_cmd(
        rust_bin,
        ["--port", "47941", "--browser-only", "--url", "https://www.openaw.org/"],
        home=home,
        system_webkit_exec_dir=sys_wk_missing,
        host_libexec_dir=host_libexec,
        bwrap_bin="/usr/bin/bwrap",
    )
    assert wrapped[0] == "/usr/bin/bwrap"
    assert "--dev-bind" in wrapped
    assert "--tmpfs" in wrapped
    assert "--symlink" in wrapped
    assert f"{host_libexec}/openssh" in wrapped
    assert f"{host_libexec}/polkit-1" in wrapped
    assert "--ro-bind" in wrapped
    assert str(wk_exec) in wrapped
    assert str(host_libexec / "webkit2gtk-4.1") in wrapped
    assert wrapped[-6:] == [
        "--",
        str(rust_bin),
        "--port",
        "47941",
        "--browser-only",
        "--url",
        "https://www.openaw.org/",
    ][-6:]
    assert wrapped[-7] == "--"

    # Post-bootc upgrade: /usr/libexec/webkit2gtk-4.1/WebKitWebProcess exists -> bwrap automatically skipped!
    sys_wk_present = tmp_path / "sys_wk_present"
    sys_wk_present.mkdir()
    (sys_wk_present / "WebKitWebProcess").write_bytes(b"")
    assert aas.needs_webkit_bwrap_shim(home=home, system_webkit_exec_dir=sys_wk_present) is False
    direct = aas.build_rust_awdesk_shell_cmd(
        rust_bin,
        ["--port", "47941", "--browser-only"],
        home=home,
        system_webkit_exec_dir=sys_wk_present,
        host_libexec_dir=host_libexec,
        bwrap_bin="/usr/bin/bwrap",
    )
    assert direct == [str(rust_bin), "--port", "47941", "--browser-only"]


def test_probe_and_runtime_resolve_pass_userspace_ldd_env_and_enforce_v082_gate(tmp_path: Path):
    aas = _load_mod("aas_probe_v082_test", AWDESK_SHELL_MOD)
    home = tmp_path / "home"
    xdo_lib = home / ".local/opt/awdesk-shell/lib"
    wk_lib = home / ".local/opt/awcode/lib"
    wk_exec = home / ".local/opt/awcode/libexec/webkit2gtk-4.1"
    xdo_lib.mkdir(parents=True)
    wk_lib.mkdir(parents=True)
    wk_exec.mkdir(parents=True)
    (wk_exec / "WebKitWebProcess").write_bytes(b"")

    rust_v081 = _write_exec(
        home / ".local/bin/awdesk-shell",
        '#!/bin/sh\necho "awdesk-shell 0.8.1"\n',
    )
    electron_bin = _write_exec(
        home / ".local/share/awdesk/current/aitheros",
        "#!/bin/sh\necho electron\n",
    )
    # Mock ldd that ONLY succeeds when BOTH user-space lib dirs are present in LD_LIBRARY_PATH!
    ldd_env_check = _write_exec(
        tmp_path / "ldd-check",
        "#!/bin/sh\n"
        f'case ":${{LD_LIBRARY_PATH:-}}:" in *":{xdo_lib}:"*) ;; *) echo "libxdo.so.3 => not found"; exit 0 ;; esac\n'
        f'case ":${{LD_LIBRARY_PATH:-}}:" in *":{wk_lib}:"*) ;; *) echo "libwebkit2gtk-4.1.so.0 => not found"; exit 0 ;; esac\n'
        f"cat <<'EOF'\n{LDD_OK}EOF\n",
    )

    sys_absent = tmp_path / "absent"
    # 1. Stale v0.8.1 passes ldd via user-space libs, but is BLOCKED by >= 0.8.2 gate!
    p_old = aas.probe_rust_awdesk_shell(
        home=home,
        rust_bin=rust_v081,
        ldd_bin=str(ldd_env_check),
        system_lib_dir=sys_absent,
        system_webkit_exec_dir=sys_absent,
        bwrap_bin="/usr/bin/bwrap",
    )
    assert p_old["deps_ok"] is True
    assert p_old["lib_dirs"] == [str(xdo_lib), str(wk_lib)]
    assert p_old["webkit_exec_path"] == str(wk_exec)
    assert p_old["needs_bwrap_shim"] is True
    assert p_old["bwrap_available"] is True
    assert p_old["version"] == "0.8.1"
    assert p_old["version_ok"] is False
    assert p_old["browser_only_ready"] is False

    rt_old = aas.resolve_awdesk_runtime(
        home=home,
        rust_bin=rust_v081,
        xdg_data_home=home / ".local/share",
        opt_dir=tmp_path / "no_opt",
        ldd_bin=str(ldd_env_check),
    )
    assert rt_old["selected"] == "electron"
    assert rt_old["runtime"] == "electron"
    assert rt_old["binary"] == str(electron_bin)
    assert rt_old["reason"] == "fallback_electron_rust_version_too_old"

    # 2. Upgraded v0.8.2 passes ldd + version >= 0.8.2 + bwrap -> selects Rust!
    rust_v082 = _write_exec(
        home / ".local/bin/awdesk-shell",
        '#!/bin/sh\necho "awdesk-shell 0.8.2"\n',
    )
    p_new = aas.probe_rust_awdesk_shell(
        home=home,
        rust_bin=rust_v082,
        ldd_bin=str(ldd_env_check),
        system_lib_dir=sys_absent,
        system_webkit_exec_dir=sys_absent,
        bwrap_bin="/usr/bin/bwrap",
    )
    assert p_new["deps_ok"] is True
    assert p_new["version"] == "0.8.2"
    assert p_new["version_ok"] is True
    assert p_new["browser_only_ready"] is True

    # 3. Missing bwrap when pre-reboot user-space WebKitWebProcess shim is needed fails closed
    p_nobwrap = aas.probe_rust_awdesk_shell(
        home=home,
        rust_bin=rust_v082,
        ldd_bin=str(ldd_env_check),
        system_lib_dir=sys_absent,
        system_webkit_exec_dir=sys_absent,
        bwrap_bin="",
    )
    assert p_nobwrap["needs_bwrap_shim"] is True
    assert p_nobwrap["bwrap_available"] is False
    assert p_nobwrap["browser_only_ready"] is False

    rt_new = aas.resolve_awdesk_runtime(
        home=home,
        rust_bin=rust_v082,
        xdg_data_home=home / ".local/share",
        opt_dir=tmp_path / "no_opt",
        ldd_bin=str(ldd_env_check),
        version_runner=lambda _p: "awdesk-shell 0.8.2",
    )
    assert rt_new["selected"] == "rust"
    assert rt_new["runtime"] == "rust"
    assert rt_new["reason"] == "rust_auto_ready"
    assert rt_new["binary"] == str(rust_v082)


def test_open_browser_47941_coexistence_browser_only_no_duplicate_and_env_sanitization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    ob = _load_mod("ob_coexist_47941_test", OPEN_BROWSER_BIN)
    rust_bin = "/home/user/.local/bin/awdesk-shell"
    ab_menu = {"address": "0xmenu", "class": "awdesk-shell", "title": "AitherBrowser Menu", "mapped": True, "focusHistoryID": 0}
    ab_main = {"address": "0xmain", "class": "awdesk-shell", "title": "AitherBrowser", "mapped": True, "focusHistoryID": 1}

    # Menu popup is never matched as the primary AitherBrowser window
    assert ob._find_rust_awdesk_shell_window([ab_menu, ab_main]) == ab_main

    # _build_rust_spawn_env strips Antigravity/Electron vars and injects user-space libs + DMABUF=1
    home = tmp_path / "home"
    (home / ".local/opt/awdesk-shell/lib").mkdir(parents=True)
    (home / ".local/opt/awcode/lib").mkdir(parents=True)
    rust_env = ob._build_rust_spawn_env(
        home=home,
        base_env={
            "CHROME_DESKTOP": "antigravity.desktop",
            "ELECTRON_RUN_AS_NODE": "1",
            "WAYLAND_DISPLAY": "wayland-1",
        },
    )
    assert "CHROME_DESKTOP" not in rust_env
    assert "ELECTRON_RUN_AS_NODE" not in rust_env
    assert rust_env["WAYLAND_DISPLAY"] == "wayland-1"
    assert str(home / ".local/opt/awdesk-shell/lib") in rust_env.get("LD_LIBRARY_PATH", "")
    assert rust_env["WEBKIT_DISABLE_DMABUF_RENDERER"] == "1"

    # Case 1: Electron owns :47931 -> cold start with EMPTY urls spawns --port 47941 --browser-only --url https://www.openaw.org/
    # When :47941/health reports browserOnly=True, ZERO duplicate /browser/open POST is sent, and window is focused!
    spawned: List[Tuple[List[str], Optional[Dict[str, str]]]] = []
    posted: List[Tuple[str, Dict[str, Any], Optional[str]]] = []
    focused: List[Dict[str, Any]] = []
    health_calls: List[str] = []
    poll_count = [0]

    def _fake_health(timeout: float = 0.6, *, bridge_url: Optional[str] = None) -> Optional[Dict[str, Any]]:
        b = (bridge_url or ob.AWDESK_BRIDGE_URL).rstrip("/")
        health_calls.append(b)
        if b.endswith(":47931"):
            return None  # Electron owns :47931, not awdesk-shell
        if b.endswith(":47941"):
            poll_count[0] += 1
            if poll_count[0] >= 2:
                return {"ok": True, "service": "awdesk-shell", "version": "0.8.2", "browserOnly": True}
        return None

    monkeypatch.setattr(ob, "_rust_awdesk_health", _fake_health)
    monkeypatch.setattr(ob, "_awdesk_alive", lambda: True)
    monkeypatch.setattr(ob, "_build_rust_spawn_cmd", lambda cmd, home=None: list(cmd))
    monkeypatch.setattr(ob, "_spawn", lambda cmd, env=None: spawned.append((list(cmd), env)))
    monkeypatch.setattr(ob, "_awdesk_post", lambda path, body, timeout=2.5, bridge_url=None: posted.append((path, body, bridge_url)) or True)
    monkeypatch.setattr(ob, "_hypr_json", lambda cmd: [ab_menu, ab_main] if cmd == ["clients"] else [])
    monkeypatch.setattr(ob, "_focus_window", lambda win: focused.append(win))
    monkeypatch.setattr(ob.time, "sleep", lambda _s: None)
    monkeypatch.setattr(ob.shutil, "which", lambda c: "/usr/bin/hyprctl" if c == "hyprctl" else None)

    assert ob._launch_rust_awdesk_shell_browser(rust_bin, [], want_new_tab=True, wait_timeout_s=2.0) is True
    assert len(spawned) == 1
    assert spawned[0][0] == [rust_bin, "--port", "47941", "--browser-only", "--url", "https://www.openaw.org/"]
    assert spawned[0][1] is not None and spawned[0][1].get("WEBKIT_DISABLE_DMABUF_RENDERER") == "1"
    assert posted == []  # browserOnly=True already opened Tab 1 to https://www.openaw.org/!
    assert focused == [ab_main]

    # Case 2: Cold start with TWO URLs in browserOnly=True mode -> first via --url, second via POST :47941/browser/open
    spawned.clear()
    posted.clear()
    focused.clear()
    poll_count[0] = 0
    assert (
        ob._launch_rust_awdesk_shell_browser(
            rust_bin,
            ["https://www.openaw.org/", "https://aitherium.com/"],
            wait_timeout_s=2.0,
        )
        is True
    )
    assert spawned[0][0] == [rust_bin, "--port", "47941", "--browser-only", "--url", "https://www.openaw.org/"]
    assert posted == [("/browser/open", {"url": "https://aitherium.com/"}, "http://127.0.0.1:47941")]

    # Case 3: Warm :47941 bridge -> resolves :47941 directly and posts URL without spawning a second process!
    spawned.clear()
    posted.clear()
    focused.clear()
    poll_count[0] = 10
    assert ob._resolve_rust_awdesk_bridge_url() == "http://127.0.0.1:47941"
    assert ob._launch_rust_awdesk_shell_browser(rust_bin, ["https://eusyra.com/"]) is True
    assert spawned == []
    assert posted == [("/browser/open", {"url": "https://eusyra.com/"}, "http://127.0.0.1:47941")]
    assert focused == [ab_main]

    # Case 4: Cold start against non-browserOnly daemon (browserOnly=False) with EMPTY urls ->
    # MUST still POST /browser/open {"url": "https://www.openaw.org/"} so daemon opens AitherBrowser!
    spawned.clear()
    posted.clear()
    focused.clear()
    daemon_polls = [0]

    def _daemon_health(timeout: float = 0.6, *, bridge_url: Optional[str] = None) -> Optional[Dict[str, Any]]:
        b = (bridge_url or ob.AWDESK_BRIDGE_URL).rstrip("/")
        if b.endswith(":47941"):
            daemon_polls[0] += 1
            if daemon_polls[0] >= 2:
                return {"ok": True, "service": "awdesk-shell", "version": "0.8.2", "browserOnly": False}
        return None

    monkeypatch.setattr(ob, "_rust_awdesk_health", _daemon_health)
    assert ob._launch_rust_awdesk_shell_browser(rust_bin, [], want_new_tab=True, wait_timeout_s=2.0) is True
    assert posted == [("/browser/open", {"url": "https://www.openaw.org/"}, "http://127.0.0.1:47941")]


def test_open_browser_escape_hatches_and_awdesk_cli_v082_vs_v081(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ob = _load_mod("ob_escape_test", OPEN_BROWSER_BIN)
    spawned: List[List[str]] = []
    monkeypatch.setattr(ob, "BROWSER_CFG_PATH", tmp_path / "fresh.json")
    monkeypatch.setattr(ob, "dismiss_active_special_workspace", lambda: None)
    monkeypatch.setattr(ob, "_hypr_json", lambda _c: [])
    monkeypatch.setattr(ob, "_probe_rust_awdesk_shell_ready", lambda home=None: "/fake/awdesk-shell")
    monkeypatch.setattr(ob, "_spawn", lambda cmd: spawned.append(list(cmd)))

    # --chuzz and --chromium escape hatches bypass Rust awdesk-shell cleanly
    assert ob.main(["awnix-open-browser", "--chromium", "https://www.openaw.org/"]) == 0
    assert len(spawned) == 1
    assert "--class=chromium-browser" in spawned[0]
    assert not any(a.startswith("--app=") for a in spawned[0])

    spawned.clear()
    monkeypatch.setattr(ob.shutil, "which", lambda c: "/usr/bin/chuzz-gui" if c == "chuzz-gui" else None)
    assert ob.main(["awnix-open-browser", "--chuzz", "https://aitherium.com/"]) == 0
    assert spawned == [["/usr/bin/chuzz-gui", "https://aitherium.com/"]]

    # awdesk CLI end-to-end with user-space lib dir + v0.8.1 vs v0.8.2 gate
    home = tmp_path / "cli_home"
    xdo_lib = home / ".local/opt/awdesk-shell/lib"
    wk_lib = home / ".local/opt/awcode/lib"
    xdo_lib.mkdir(parents=True)
    wk_lib.mkdir(parents=True)
    opt_empty = tmp_path / "opt_empty"
    opt_empty.mkdir()

    _write_exec(home / ".local/share/awdesk/current/aitheros", "#!/bin/sh\necho RUNTIME=electron\n")
    ldd_env_check = _write_exec(
        tmp_path / "ldd-cli-check",
        "#!/bin/sh\n"
        f'case ":${{LD_LIBRARY_PATH:-}}:" in *":{xdo_lib}:"*) ;; *) echo "libxdo.so.3 => not found"; exit 0 ;; esac\n'
        f'case ":${{LD_LIBRARY_PATH:-}}:" in *":{wk_lib}:"*) ;; *) echo "libwebkit2gtk-4.1.so.0 => not found"; exit 0 ;; esac\n'
        f"cat <<'EOF'\n{LDD_OK}EOF\n",
    )
    base_env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "AWDESK_OPT_DIR": str(opt_empty),
        "AWDESK_LDD_BIN": str(ldd_env_check),
        "AWDESK_NO_FOCUS": "1",
    }

    # Stale v0.8.1 -> awdesk runtime & awdesk start safely fall back to Electron
    _write_exec(
        home / ".local/bin/awdesk-shell",
        '#!/bin/sh\nif [ "${1:-}" = "--version" ]; then echo "awdesk-shell 0.8.1"; exit 0; fi\necho RUNTIME=rust\n',
    )
    r_old = subprocess.run(["sh", str(AWDESK_BIN), "runtime", "--json"], capture_output=True, text=True, env=base_env, check=False)
    assert r_old.returncode == 0, r_old.stderr
    j_old = json.loads(r_old.stdout)
    assert j_old["selected"] == "electron"
    assert j_old["reason"] == "fallback_electron_rust_version_too_old"

    r_start_old = subprocess.run(["sh", str(AWDESK_BIN), "start"], capture_output=True, text=True, env=base_env, check=False)
    assert r_start_old.returncode == 0, r_start_old.stderr
    assert "RUNTIME=electron" in r_start_old.stdout

    # Upgraded v0.8.2 -> awdesk runtime reports selected="rust" and awdesk start passes LD_LIBRARY_PATH + DMABUF=1!
    _write_exec(
        home / ".local/bin/awdesk-shell",
        "#!/bin/sh\n"
        'if [ "${1:-}" = "--version" ]; then echo "awdesk-shell 0.8.2"; exit 0; fi\n'
        'printf "RUNTIME=rust LD=%s DMABUF=%s\\n" "${LD_LIBRARY_PATH:-}" "${WEBKIT_DISABLE_DMABUF_RENDERER:-}"\n',
    )
    r_new = subprocess.run(["sh", str(AWDESK_BIN), "runtime", "--json"], capture_output=True, text=True, env=base_env, check=False)
    assert r_new.returncode == 0, r_new.stderr
    j_new = json.loads(r_new.stdout)
    assert j_new["selected"] == "rust"
    assert j_new["runtime"] == "rust"
    assert j_new["reason"] == "rust_auto_ready"
    assert j_new["rust_probe"]["version"] == "0.8.2"

    r_start_new = subprocess.run(["sh", str(AWDESK_BIN), "start"], capture_output=True, text=True, env=base_env, check=False)
    assert r_start_new.returncode == 0, r_start_new.stderr
    assert "RUNTIME=rust" in r_start_new.stdout
    assert str(xdo_lib) in r_start_new.stdout
    assert str(wk_lib) in r_start_new.stdout
    assert "DMABUF=1" in r_start_new.stdout
