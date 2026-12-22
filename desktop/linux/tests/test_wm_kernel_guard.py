"""Permanent CI static + unit guard for AitherOS `awnix_wm` kernel coverage and Hyprland 0.45+ safety invariants."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_wm as wm

# All 13 migrated core WM/shell scripts that must route through `awnix_wm`.
# (Stage/Cascade lives in `awnix-stage` + `awnix-layout-mode`; if a dedicated
# `awnix-stage-cascade` script is ever added, it is automatically guarded below too.)
CORE_WM_SCRIPTS = (
    "awnix-gestures",
    "awnix-mmo-hotbar",
    "awnix-stage",
    "awnix-window-strip",
    "awnix-layout-mode",
    "awnix-doctor",
    "awnix-desktop-scrubber",
    "awnix-shell-mode",
    "awnix-snapshot",
    "awnix-win-zorder",
    "aither-desktop",
    "awnix-open-browser",
    "awnix-open-app",
)

PYTHON_MIGRATED_SCRIPTS = (
    "awnix-desktop-scrubber",
    "awnix-shell-mode",
    "awnix-snapshot",
    "awnix-win-zorder",
    "aither-desktop",
    "awnix-open-browser",
)


def _load_script(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _write_ext_manifest(home: Path, ext_id: str, data: Dict[str, Any]) -> Path:
    d = home / ".local" / "share" / "awnix" / "extensions" / ext_id
    d.mkdir(parents=True, exist_ok=True)
    p = d / "extension.json"
    p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return p


# ── (a) Static Guard: All 13 Core WM/Shell Scripts Reference `awnix_wm` ─────


def test_all_core_wm_shell_scripts_reference_awnix_wm():
    checked = list(CORE_WM_SCRIPTS)
    if (LINUX_DIR / "awnix-stage-cascade").is_file():
        checked.append("awnix-stage-cascade")

    assert len(checked) >= 13
    missing_files: List[str] = []
    missing_refs: List[str] = []
    for name in checked:
        p = LINUX_DIR / name
        if not p.is_file():
            missing_files.append(name)
            continue
        src = p.read_text(encoding="utf-8", errors="replace")
        if "awnix_wm" not in src:
            missing_refs.append(name)
    assert not missing_files, f"Core WM/shell scripts missing from desktop/linux/: {missing_files}"
    assert not missing_refs, f"Core WM/shell scripts missing `awnix_wm` integration: {missing_refs}"


# ── (b) Static Guard: Zero `settiled` After `special:hotbar` / `special:minimized` Parking ─


def _iter_linux_scripts() -> List[Path]:
    skip_suffixes = {
        ".json", ".jsonc", ".css", ".conf", ".desktop", ".service",
        ".timer", ".rules", ".link", ".md", ".txt", ".png", ".svg", ".html",
    }
    scripts: List[Path] = []
    for p in sorted(LINUX_DIR.iterdir()):
        if not p.is_file():
            continue
        if p.suffix.lower() in skip_suffixes:
            continue
        scripts.append(p)
    return scripts


def test_no_script_dispatches_settiled_after_special_workspace_parking():
    """Hyprland 0.45+ immediately ejects a `special:hotbar`/`special:minimized` window if `settiled` runs on it."""
    park_re = re.compile(
        r"movetoworkspacesilent\s+[\"']?special:(?:hotbar|minimized)\b"
        r"|movetoworkspacesilent[\"']?\s*,\s*f?[\"']special:(?:hotbar|minimized)\b"
    )
    settiled_re = re.compile(r"dispatch\s+settiled\b")
    violations: List[str] = []

    for path in _iter_linux_scripts():
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        code_lines: List[tuple[int, str]] = []
        for lineno, raw in enumerate(lines, start=1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            code_part = raw.split("#", 1)[0]
            code_lines.append((lineno, code_part))

        for idx, (lineno, line) in enumerate(code_lines):
            if not park_re.search(line):
                continue
            # Check same line AND following 18 code lines (stops at next `def ` boundary)
            if settiled_re.search(line):
                violations.append(f"{path.name}:{lineno}: settiled on same line as special-workspace park")
                continue
            for nxt_lineno, nxt_line in code_lines[idx + 1 : idx + 19]:
                if re.match(r"^\s*def\s+", nxt_line):
                    break
                if settiled_re.search(nxt_line):
                    violations.append(
                        f"{path.name}:{lineno}->{nxt_lineno}: dispatch settiled immediately follows special-workspace park"
                    )
                    break

    assert not violations, "Forbidden `dispatch settiled` after special:hotbar/minimized parking:\n" + "\n".join(violations)


def test_layershell_preload_precedes_gi_in_gtk4_migrated_scripts():
    """Every migrated GTK4 LayerShell daemon must preload libgtk4-layer-shell.so.0 before its first `import gi`."""
    for name in ("awnix-desktop-scrubber", "awnix-shell-mode"):
        src = (LINUX_DIR / name).read_text(encoding="utf-8")
        preload_pos = src.find("libgtk4-layer-shell.so.0")
        gi_pos = src.find("import gi")
        assert preload_pos != -1 and gi_pos != -1, f"{name} missing LayerShell preload or gi import"
        assert preload_pos < gi_pos, f"{name}: libgtk4-layer-shell.so.0 preload must precede `import gi`"


# ── (c) Unit Guard: Migrated Helpers Delegate Cleanly to `awnix_wm` ─────────


def test_migrated_python_scripts_delegate_classification_and_special_restore_to_awnix_wm(
    tmp_path: Path, monkeypatch
):
    _write_ext_manifest(
        tmp_path,
        "guard-hud",
        {"schema": 1, "id": "guard-hud", "role": "hud", "app_id": "chrome-127.0.0.1__ext_guard-hud-Default"},
    )
    _write_ext_manifest(
        tmp_path,
        "guard-app",
        {"schema": 1, "id": "guard-app", "role": "app", "app_id": "chrome-127.0.0.1__ext_guard-app-Default"},
    )
    monkeypatch.setenv("HOME", str(tmp_path))

    hud_win = {
        "address": "0xhud1",
        "class": "chrome-127.0.0.1__ext_guard-hud-Default",
        "title": "Guard HUD",
        "mapped": True,
        "pinned": False,
        "workspace": {"id": 2, "name": "2"},
    }
    app_win = {
        "address": "0xapp1",
        "class": "chrome-127.0.0.1__ext_guard-app-Default",
        "title": "Guard App",
        "mapped": True,
        "pinned": False,
        "workspace": {"id": 2, "name": "2"},
    }
    unknown_win = {
        "address": "0xunk1",
        "class": "brand-new-2027-tool",
        "title": "Fresh Tool",
        "mapped": True,
        "pinned": False,
        "workspace": {"id": 2, "name": "2"},
    }
    desk_orb = {
        "address": "0xorb1",
        "class": "Desk",
        "title": "Aither spirit",
        "floating": True,
        "size": [220, 260],
        "mapped": True,
        "workspace": {"id": 2, "name": "2"},
    }
    desk_shell = {
        "address": "0xsh1",
        "class": "Desk",
        "title": "AitherShell — Terminal",
        "floating": False,
        "size": [1200, 800],
        "mapped": True,
        "workspace": {"id": 2, "name": "2"},
    }
    portal_win = {
        "address": "0xmod1",
        "class": "xdg-desktop-portal-gtk",
        "title": "Open File",
        "mapped": True,
        "workspace": {"id": 2, "name": "2"},
    }
    special_win = {
        "address": "0xsp1",
        "class": "chromium-browser",
        "title": "Docked Browser",
        "mapped": True,
        "floating": True,
        "workspace": {"id": -66, "name": "special:hotbar"},
    }

    # 1. awnix-desktop-scrubber
    sc = _load_script("awnix_scrubber_guard_mod", "awnix-desktop-scrubber")
    assert sc._awnix_wm is not None
    assert sc._is_ignored_client(hud_win) is True
    assert sc._is_ignored_client(desk_orb) is True
    assert sc._is_ignored_client(portal_win) is True
    assert sc._is_ignored_client(app_win) is False
    assert sc._is_ignored_client(unknown_win) is False
    assert sc._is_ignored_client(desk_shell) is False
    cards = sc.build_desktop_cards(
        [{"id": 2, "name": "2"}],
        [hud_win, app_win, unknown_win, desk_orb, desk_shell, portal_win],
        active_ws_id=2,
        minimized_homes={},
    )
    ws2 = next(c for c in cards if c["kind"] == "workspace" and c["id"] == 2)
    ws2_addrs = {w["address"] for w in ws2["windows"]}
    assert ws2_addrs == {"0xapp1", "0xunk1", "0xsh1"}

    # 2. awnix-win-zorder
    zo = _load_script("awnix_zorder_guard_mod", "awnix-win-zorder")
    assert zo._awnix_wm is not None
    assert zo._is_user_win(hud_win, 2) is False
    assert zo._is_user_win(desk_orb, 2) is False
    assert zo._is_user_win(portal_win, 2) is False
    assert zo._is_user_win(special_win, -66) is False
    assert zo._is_user_win(app_win, 2) is True
    assert zo._is_user_win(unknown_win, 2) is True
    assert zo._is_user_win(desk_shell, 2) is True
    assert zo._is_portal_win(portal_win) is True
    assert zo._is_portal_win(unknown_win) is False

    # 3. awnix-snapshot
    snap = _load_script("awnix_snapshot_guard_mod", "awnix-snapshot")
    assert snap._awnix_wm is not None
    assert snap.is_overlay_window(hud_win) is True
    assert snap.is_overlay_window(desk_orb) is True
    assert snap.is_overlay_window(app_win) is False
    assert snap.is_overlay_window(unknown_win) is False
    assert snap.is_overlay_window(desk_shell) is False

    # 4. awnix-open-browser: never emits settiled on special:* in single batch; delegates _focus_window to restore_window
    ob = _load_script("awnix_browser_guard_mod", "awnix-open-browser")
    assert ob._awnix_wm is not None
    sp_cmds = ob.build_focus_batch_cmds(special_win, active_ws=2, layout_mode="tile")
    assert not any("settiled" in c for c in sp_cmds), f"settiled leaked into single batch for special:*: {sp_cmds}"
    restored_calls: List[Dict[str, Any]] = []
    monkeypatch.setattr(ob, "_hypr_json", lambda args: {"id": 2} if args == ["activeworkspace"] else [])
    monkeypatch.setattr(
        ob._awnix_wm,
        "restore_window",
        lambda addr, **kw: restored_calls.append({"addr": addr, **kw}) or {"ok": True},
    )
    ob._focus_window(special_win)
    assert len(restored_calls) == 1 and restored_calls[0]["addr"] == "0xsp1" and restored_calls[0]["target_ws"] == 2

    # 5. awnix-shell-mode
    sm = _load_script("awnix_shell_guard_mod", "awnix-shell-mode")
    assert sm._awnix_wm is not None
    assert sm._is_desk_user_client(desk_shell) is True
    assert sm._is_desk_user_client(desk_orb) is False
    assert sm._is_desk_overlay("Desk", "Aither spirit") is True
    assert sm._is_desk_overlay("Desk", "AitherShell — Terminal") is False

    # 6. aither-desktop
    ad = _load_script("aither_desktop_guard_mod", "aither-desktop")
    assert ad._awnix_wm is not None
    assert ad._awnix_wm.classify_window(hud_win)["manageable"] is False
    assert ad._awnix_wm.classify_window(unknown_win)["manageable"] is True
    # Workspace containing only a protected HUD should count as empty in _raise_zen_outer_shell_if_empty
    opened_urls: List[str] = []

    class _FakeResp:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *_a): return False

    def _fake_subproc_run(cmd, **_kw):
        if cmd[:2] == ["hyprctl", "activeworkspace"]:
            return mock.Mock(stdout=json.dumps({"id": 2, "name": "2"}))
        if cmd[:2] == ["hyprctl", "clients"]:
            return mock.Mock(stdout=json.dumps([hud_win, desk_orb]))
        return mock.Mock(stdout="")

    monkeypatch.setattr(ad.shutil, "which", lambda c: "/usr/bin/hyprctl" if c == "hyprctl" else None)
    monkeypatch.setattr(ad.subprocess, "run", _fake_subproc_run)
    monkeypatch.setattr(ad.urllib.request, "urlopen", lambda req, timeout=0.6: (opened_urls.append(req.full_url) or _FakeResp()))
    assert ad._raise_zen_outer_shell_if_empty() is True
    assert opened_urls and opened_urls[0].endswith("/commands/run")


def test_open_app_ignores_protected_panel_and_recalls_special_hotbar_via_awnix_wm(tmp_path: Path):
    """awnix-open-app skips protected panels/chrome via awnix_wm.classify_window and restores special:hotbar apps safely."""
    clients = [
        {
            "address": "0xpanel99",
            "class": "chrome-127.0.0.1__embed_taskbar-Default",
            "title": "Aither Taskbar",
            "workspace": {"id": 1, "name": "1"},
        },
        {
            "address": "0xapp99",
            "class": "chrome-127.0.0.1__studio-Default",
            "title": "Studio",
            "floating": True,
            "workspace": {"id": -66, "name": "special:hotbar"},
        },
    ]
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True)
    log_file = tmp_path / "hyprctl.log"
    hypr = fake_bin / "hyprctl"
    hypr.write_text(
        f"""#!/usr/bin/env python3
import json, sys
args = sys.argv[1:]
with open({str(log_file)!r}, "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
if args[:2] == ["clients", "-j"]:
    print(json.dumps({clients!r}))
elif args[:2] == ["activeworkspace", "-j"]:
    print(json.dumps({{"id": 3, "name": "3"}}))
elif args[:2] == ["monitors", "-j"]:
    print(json.dumps([{{"focused": True, "width": 1920, "height": 1080, "x": 0, "y": 0, "scale": 1.0, "reserved": [0, 32, 0, 56]}}]))
""",
        encoding="utf-8",
    )
    hypr.chmod(hypr.stat().st_mode | stat.S_IXUSR)
    home = tmp_path / "home"
    (home / ".config" / "awnix").mkdir(parents=True)
    (home / ".config" / "awnix" / "layout-mode.json").write_text('{"mode": "tile"}\n', encoding="utf-8")

    env = dict(os.environ)
    env["HOME"] = str(home)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    res = subprocess.run(
        ["bash", str(LINUX_DIR / "awnix-open-app"), "http://127.0.0.1:9446/studio"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res.returncode == 0
    batch_lines = [ln for ln in log_file.read_text(encoding="utf-8").splitlines() if "--batch" in ln]
    assert len(batch_lines) >= 2, f"Expected two-phase restore via awnix_wm, got: {batch_lines}"
    # Phase 1 moves out of special:hotbar WITHOUT settiled; Phase 2 retiles & focuses
    assert "movetoworkspacesilent 3,address:0xapp99" in batch_lines[0]
    assert "settiled" not in batch_lines[0], f"Phase 1 must NEVER include settiled: {batch_lines[0]}"
    assert "focuswindow address:0xapp99" in batch_lines[1]
    assert "0xpanel99" not in "\n".join(batch_lines)
