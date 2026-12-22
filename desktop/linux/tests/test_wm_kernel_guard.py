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


# Tightly documented low-level exceptions (currently ZERO — every window-action script uses `awnix_wm`).
DOCUMENTED_WM_GUARD_EXCEPTIONS: frozenset[str] = frozenset()

WM_WINDOW_ACTIONS = (
    "movetoworkspacesilent",
    "movetoworkspace",
    "settiled",
    "setfloating",
    "togglefloating",
    "closewindow",
    "focuswindow",
    "alterzorder",
    "movewindowpixel",
    "resizewindowpixel",
)
WM_ACTION_RE = re.compile(r"\b(" + "|".join(WM_WINDOW_ACTIONS) + r")\b")
RAW_HYPRCTL_ACTION_RE = re.compile(
    r'hyprctl["\']?\s*,\s*["\']dispatch["\']\s*,\s*["\']?(?:' + "|".join(WM_WINDOW_ACTIONS) + r")\b"
    r"|hyprctl\s+dispatch\s+(?:" + "|".join(WM_WINDOW_ACTIONS) + r")\b"
    r"|hyprctl\s+--batch[^\n]*\b(?:" + "|".join(WM_WINDOW_ACTIONS) + r")\b"
)

# All 16 Wave-3 migrated holdout scripts in desktop/linux/ that must delegate cleanly to `awnix_wm`
# with zero raw `hyprctl dispatch <window_action>` subprocess calls remaining.
WAVE3_MIGRATED_HOLDOUTS = (
    "awnix-browser-menu",
    "awnix-dictate",
    "awnix-fairy-voice",
    "awnix-fleet-checkin",
    "awnix-keyhud",
    "awnix-mission-control",
    "awnix-mission-control-server",
    "awnix-os-overlay",
    "awnix-strata-files",
    "awnix-strata-server",
    "awnix-terminal-tab",
    "awnix-uprize-desktop",
    "awnix-voice",
    "awnix-window-fx",
    "awnix_xr_gestures.py",
    "voice_room/cognitive_console.py",
)

# Require an actual Python import/loader of `awnix_wm` (never bare string literals like `"awnix_wm.py"` in manifests).
REAL_WM_IMPORT_RE = re.compile(
    r"(?:^|\n)\s*(?:import\s+awnix_wm\b|from\s+awnix_wm\s+import\b)"
    r"|(?:import_module|_try_import_sibling_module|spec_from_file_location|SourceFileLoader)\s*\([^)]*[\"']awnix_wm"
)


def _has_real_awnix_wm_import(src: str) -> bool:
    non_comment = "\n".join(
        ln.split("#", 1)[0]
        for ln in src.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    )
    return bool(REAL_WM_IMPORT_RE.search(non_comment))

# ── (a) Repo-Wide Static Guards: ALL `desktop/linux/**` Window-Action Scripts Use `awnix_wm` ─


def _iter_linux_scripts() -> List[Path]:
    skip_suffixes = {
        ".json", ".jsonc", ".css", ".conf", ".desktop", ".service",
        ".timer", ".rules", ".link", ".md", ".txt", ".png", ".svg",
        ".html", ".toml", ".yml", ".yaml", ".js", ".ts", ".ico", ".pyc",
    }
    scripts: List[Path] = []
    for p in sorted(LINUX_DIR.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(LINUX_DIR).as_posix()
        if rel.startswith(("tests/", "extensions/", "hypr-conf.d/", "__pycache__/")):
            continue
        if "/__pycache__/" in rel:
            continue
        if p.suffix.lower() in skip_suffixes:
            continue
        scripts.append(p)
    return scripts


def test_all_core_wm_shell_scripts_reference_awnix_wm():
    checked = list(CORE_WM_SCRIPTS) + list(WAVE3_MIGRATED_HOLDOUTS)
    if (LINUX_DIR / "awnix-stage-cascade").is_file():
        checked.append("awnix-stage-cascade")

    assert len(checked) >= 28
    missing_files: List[str] = []
    missing_refs: List[str] = []
    for name in checked:
        p = LINUX_DIR / name
        if not p.is_file():
            missing_files.append(name)
            continue
        src = p.read_text(encoding="utf-8", errors="replace")
        if not _has_real_awnix_wm_import(src):
            missing_refs.append(name)
    assert not missing_files, f"Core/Wave-3 WM scripts missing from desktop/linux/: {missing_files}"
    assert not missing_refs, f"Core/Wave-3 WM scripts missing real `awnix_wm` import/loader: {missing_refs}"


def test_repo_wide_hyprctl_window_action_scripts_use_awnix_wm():
    """Repo-wide enforcement: EVERY script under desktop/linux/** referencing Hyprland window actions must import awnix_wm."""
    # Sanity check: bare string literals / manifest entries must NOT pass the real-import guard
    assert _has_real_awnix_wm_import('INSTALL_FILES = ("awnix_wm.py",)\n# import awnix_wm\n') is False
    assert _has_real_awnix_wm_import("import awnix_wm as _awnix_wm\n") is True
    assert _has_real_awnix_wm_import('wm = _try_import_sibling_module("awnix_wm")\n') is True

    enforced_count = 0
    violations: List[str] = []

    for path in _iter_linux_scripts():
        rel = path.relative_to(LINUX_DIR).as_posix()
        if rel == "awnix_wm.py" or rel in DOCUMENTED_WM_GUARD_EXCEPTIONS:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:512]:
            continue
        src = raw.decode("utf-8", errors="replace")
        non_comment = "\n".join(
            ln.split("#", 1)[0]
            for ln in src.splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        )
        if not WM_ACTION_RE.search(non_comment):
            continue
        enforced_count += 1
        if not _has_real_awnix_wm_import(src):
            actions = sorted({m.group(1) for m in WM_ACTION_RE.finditer(non_comment)})
            violations.append(f"{rel}: raw Hyprland window actions without real awnix_wm import ({', '.join(actions)})")

    assert enforced_count >= 20, f"Expected >=20 guarded WM scripts across desktop/linux/**, scanned only {enforced_count}"
    assert not violations, "Repo-wide awnix_wm guard failures:\n" + "\n".join(violations)


def test_wave3_migrated_holdouts_have_zero_raw_hyprctl_window_subprocesses():
    """Ensure all 15 Wave-3 migrated holdout scripts delegate window actions via awnix_wm, not raw hyprctl subprocesses."""
    violations: List[str] = []
    for rel in WAVE3_MIGRATED_HOLDOUTS:
        p = LINUX_DIR / rel
        assert p.is_file(), f"Missing migrated script: {rel}"
        src = p.read_text(encoding="utf-8", errors="replace")
        assert _has_real_awnix_wm_import(src), f"{rel} must import/load awnix_wm"
        for lineno, raw_line in enumerate(src.splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            code = raw_line.split("#", 1)[0]
            if RAW_HYPRCTL_ACTION_RE.search(code):
                violations.append(f"{rel}:{lineno}: {stripped[:120]}")
    assert not violations, "Raw hyprctl window-action subprocess calls found in migrated holdouts:\n" + "\n".join(violations)


def test_no_hardcoded_legacy_home_paths_in_desktop_linux():
    """Repo-wide hygiene guard: zero hardcoded legacy user home paths anywhere in desktop/linux/** (excluding tests/)."""
    legacy_re = re.compile(r"/(?:var/)?home/wzns/|/Users/wzns/")
    violations: List[str] = []
    for path in sorted(LINUX_DIR.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(LINUX_DIR).as_posix()
        if rel.startswith(("tests/", "__pycache__/")) or "/__pycache__/" in rel:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw[:512]:
            continue
        for lineno, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), start=1):
            if legacy_re.search(line):
                violations.append(f"{rel}:{lineno}: {line.strip()[:120]}")
    assert not violations, "Hardcoded legacy user home paths found in desktop/linux/:\n" + "\n".join(violations)


# ── (b) Static Guard: Zero `settiled` After `special:hotbar` / `special:minimized` Parking ─


def test_no_script_dispatches_settiled_after_special_workspace_parking():
    """Hyprland 0.45+ immediately ejects a `special:*` window if `settiled` runs on it."""
    park_re = re.compile(
        r"movetoworkspacesilent\s+[\"']?special:(?:hotbar|minimized|stage-[^\s,\"']+)"
        r"|movetoworkspacesilent[\"']?\s*,\s*f?[\"']special:(?:hotbar|minimized|stage-[^\s,\"']+)"
    )
    settiled_re = re.compile(r"dispatch\s+settiled\b")
    violations: List[str] = []

    for path in _iter_linux_scripts():
        rel = path.relative_to(LINUX_DIR).as_posix()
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
                violations.append(f"{rel}:{lineno}: settiled on same line as special-workspace park")
                continue
            for nxt_lineno, nxt_line in code_lines[idx + 1 : idx + 19]:
                if re.match(r"^\s*def\s+", nxt_line):
                    break
                if settiled_re.search(nxt_line):
                    violations.append(
                        f"{rel}:{lineno}->{nxt_lineno}: dispatch settiled immediately follows special-workspace park"
                    )
                    break

    assert not violations, "Forbidden `dispatch settiled` after special:* parking:\n" + "\n".join(violations)


def test_layershell_preload_precedes_gi_in_gtk4_migrated_scripts():
    """Every migrated GTK4 LayerShell daemon must preload libgtk4-layer-shell.so.0 before its first `import gi`."""
    for name in (
        "awnix-desktop-scrubber",
        "awnix-shell-mode",
        "awnix-browser-menu",
        "awnix-dictate",
        "awnix-fairy-voice",
        "awnix-keyhud",
        "awnix-uprize-desktop",
        "awnix-window-fx",
    ):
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


# ── (d) Unit Guards for All 14 Wave-3 Migrated Holdouts ─────────────────────


def test_wave3_keyhud_delegates_wm_actions_safely_to_awnix_wm(monkeypatch):
    kh = _load_script("awnix_keyhud_w3_guard", "awnix-keyhud")
    assert kh._awnix_wm is not None

    panel_win = {
        "address": "0xpanel01",
        "class": "chrome-127.0.0.1__embed_taskbar-Default",
        "title": "Aither Taskbar",
        "workspace": {"id": 1, "name": "1"},
    }
    special_win = {
        "address": "0xsp01",
        "class": "chromium-browser",
        "title": "Docked App",
        "workspace": {"id": -66, "name": "special:hotbar"},
    }
    batches: List[List[str]] = []
    monkeypatch.setattr(kh._awnix_wm, "hypr_json", lambda args: [panel_win, special_win] if args == ["clients"] else panel_win)
    monkeypatch.setattr(kh._awnix_wm, "hypr_batch", lambda cmds: batches.append(list(cmds)) or True)

    # 1. closewindow / killactive refuses to close protected OS panel
    assert kh.execute_binding({"dispatcher": "closewindow", "arg": "address:0xpanel01"}) is False
    assert kh.execute_binding({"dispatcher": "killactive", "arg": ""}) is False
    assert not batches

    # 2. settiled refuses to eject a window parked in special:hotbar
    assert kh.execute_binding({"dispatcher": "settiled", "arg": "address:0xsp01"}) is False
    assert not batches

    # 3. focuswindow delegates to awnix_wm.focus_or_raise
    focused: List[str] = []
    monkeypatch.setattr(kh._awnix_wm, "focus_or_raise", lambda addr, **_kw: focused.append(addr) or {"ok": True})
    assert kh.execute_binding({"dispatcher": "focuswindow", "arg": "address:0xapp1"}) is True
    assert focused == ["0xapp1"]

    # 4. movetoworkspacesilent special:hotbar delegates to awnix_wm.minimize_window
    minimized: List[tuple[str, str]] = []
    monkeypatch.setattr(
        kh._awnix_wm,
        "minimize_window",
        lambda addr, **kw: minimized.append((addr, str(kw.get("target_special") or ""))) or {"ok": True},
    )
    assert kh.execute_binding({"dispatcher": "movetoworkspacesilent", "arg": "special:hotbar,address:0xapp1"}) is True
    assert minimized == [("0xapp1", "special:hotbar")]


def _make_fake_bash_env(tmp_path: Path, clients: List[Dict[str, Any]], active_ws: int = 3) -> tuple[Dict[str, str], Path]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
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
    print(json.dumps({{"id": {active_ws}, "name": str({active_ws})}}))
""",
        encoding="utf-8",
    )
    hypr.chmod(hypr.stat().st_mode | stat.S_IXUSR)
    curl = fake_bin / "curl"
    curl.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    curl.chmod(curl.stat().st_mode | stat.S_IXUSR)

    home = tmp_path / "home"
    (home / ".config" / "awnix").mkdir(parents=True, exist_ok=True)
    (home / ".config" / "awnix" / "layout-mode.json").write_text('{"mode": "tile"}\n', encoding="utf-8")
    env = dict(os.environ)
    env["HOME"] = str(home)
    env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
    return env, log_file


def test_wave3_mission_control_and_strata_files_two_phase_restore_via_awnix_wm(tmp_path: Path):
    # 1. awnix-mission-control two-phase restore from special:hotbar
    mc_clients = [
        {
            "address": "0xpanelmc",
            "class": "chrome-127.0.0.1__embed_taskbar-Default",
            "title": "Aither Command Center",
            "workspace": {"id": 1, "name": "1"},
        },
        {
            "address": "0xmcroot",
            "class": "chrome-127.0.0.1__-Default",
            "title": "AitherOS — Command Center",
            "floating": True,
            "workspace": {"id": -66, "name": "special:hotbar"},
        },
    ]
    env_mc, log_mc = _make_fake_bash_env(tmp_path / "mc", mc_clients, active_ws=4)
    res_mc = subprocess.run(
        ["bash", str(LINUX_DIR / "awnix-mission-control")],
        env=env_mc,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res_mc.returncode == 0
    mc_batches = [ln for ln in log_mc.read_text(encoding="utf-8").splitlines() if "--batch" in ln]
    assert len(mc_batches) >= 2, f"Expected two-phase restore in awnix-mission-control, got {mc_batches}"
    assert "movetoworkspacesilent 4,address:0xmcroot" in mc_batches[0]
    assert "settiled" not in mc_batches[0]
    assert "focuswindow address:0xmcroot" in mc_batches[1]
    assert "0xpanelmc" not in "\n".join(mc_batches)

    # 2. awnix-strata-files two-phase restore from special:hotbar
    st_clients = [
        {
            "address": "0xstrata1",
            "class": "chrome-127.0.0.1__strata-Default",
            "title": "AitherStrata Mesh Files",
            "floating": True,
            "workspace": {"id": -66, "name": "special:hotbar"},
        },
    ]
    env_st, log_st = _make_fake_bash_env(tmp_path / "strata", st_clients, active_ws=5)
    res_st = subprocess.run(
        ["bash", str(LINUX_DIR / "awnix-strata-files")],
        env=env_st,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res_st.returncode == 0
    st_batches = [ln for ln in log_st.read_text(encoding="utf-8").splitlines() if "--batch" in ln]
    assert len(st_batches) >= 2, f"Expected two-phase restore in awnix-strata-files, got {st_batches}"
    assert "movetoworkspacesilent 5,address:0xstrata1" in st_batches[0]
    assert "settiled" not in st_batches[0]
    assert "focuswindow address:0xstrata1" in st_batches[1]


def test_wave3_python_holdouts_delegate_cleanly_to_awnix_wm(tmp_path: Path, monkeypatch):
    _write_ext_manifest(
        tmp_path,
        "w3-hud",
        {"schema": 1, "id": "w3-hud", "role": "hud", "app_id": "chrome-127.0.0.1__ext_w3-hud-Default"},
    )
    monkeypatch.setenv("HOME", str(tmp_path))

    # 1. awnix-browser-menu
    bm = _load_script("awnix_browser_menu_w3_guard", "awnix-browser-menu")
    assert bm._awnix_wm is not None
    bm_focus: List[str] = []
    bm_disp: List[tuple[str, str]] = []
    monkeypatch.setattr(bm._awnix_wm, "focus_or_raise", lambda addr, **_kw: bm_focus.append(addr) or {"ok": True})
    monkeypatch.setattr(bm._awnix_wm, "hypr_dispatch", lambda act, arg="": bm_disp.append((act, arg)) or True)
    bm.execute_menu_item({"kind": "shortcut", "arg": "CTRL, R"}, {"address": "0xbr1"})
    assert bm_focus == ["0xbr1"]
    assert ("sendshortcut", "CTRL, R, address:0xbr1") in bm_disp

    # 2. awnix-dictate
    dc = _load_script("awnix_dictate_w3_guard", "awnix-dictate")
    assert dc._awnix_wm is not None
    dc_focus: List[str] = []
    monkeypatch.setattr(dc._awnix_wm, "focus_or_raise", lambda addr, **_kw: dc_focus.append(addr) or {"ok": True})
    dc._focus_target_window("0xdict1")
    assert dc_focus == ["0xdict1"]

    # 3. awnix-fairy-voice
    fv = _load_script("awnix_fairy_voice_w3_guard", "awnix-fairy-voice")
    assert fv._awnix_wm is not None
    fv_focus: List[tuple[str, bool]] = []
    monkeypatch.setattr(
        fv._awnix_wm,
        "focus_or_raise",
        lambda addr, **kw: fv_focus.append((addr, bool(kw.get("switch_to_window_ws")))) or {"ok": True},
    )
    fv._focus_window_via_wm("0xfv1")
    assert fv_focus == [("0xfv1", True)]
    # _match_hypr_window skips protected panel/chrome via awnix_wm.classify_window
    matched = fv._match_hypr_window(
        "taskbar",
        clients=[
            {"address": "0xpan", "class": "chrome-127.0.0.1__embed_taskbar-Default", "title": "Aither Taskbar"},
            {"address": "0xapp", "class": "chromium-browser", "title": "Taskbar Docs"},
        ],
    )
    assert matched is not None and matched["address"] == "0xapp"

    # 4. awnix-terminal-tab
    tt = _load_script("awnix_terminal_tab_w3_guard", "awnix-terminal-tab")
    assert tt._awnix_wm is not None
    tt_focus: List[str] = []
    tt_batches: List[List[str]] = []
    monkeypatch.setattr(tt._awnix_wm, "hypr_json", lambda args: {"address": "0xorig", "id": 2} if args == ["activewindow"] else {"id": 2})
    monkeypatch.setattr(
        tt._awnix_wm,
        "list_clients",
        lambda: [
            {"address": "0xfoot1", "class": "foot", "title": "foot", "grouped": [], "workspace": {"id": 2, "name": "2"}},
            {"address": "0xfootsp", "class": "foot", "title": "foot", "grouped": [], "workspace": {"id": -66, "name": "special:hotbar"}},
        ],
    )
    monkeypatch.setattr(tt._awnix_wm, "focus_or_raise", lambda addr, **_kw: tt_focus.append(addr) or {"ok": True})
    monkeypatch.setattr(tt._awnix_wm, "hypr_batch", lambda cmds: tt_batches.append(list(cmds)) or True)
    assert tt.adopt_existing_terminals(dry_run=False) == 0
    assert tt_focus == ["0xfoot1", "0xorig"]
    assert any("dispatch togglegroup" in c for b in tt_batches for c in b)

    # 5. awnix-os-overlay
    ov = _load_script("awnix_os_overlay_w3_guard", "awnix-os-overlay")
    assert ov._awnix_wm is not None
    ov_closed: List[tuple[str, bool]] = []
    monkeypatch.setattr(
        ov._awnix_wm,
        "list_clients",
        lambda: [
            {
                "address": "0xov1",
                "mapped": True,
                "class": "Desk",
                "title": "AitherOS Online",
                "initialTitle": "AitherOS Online",
            },
        ],
    )
    monkeypatch.setattr(
        ov._awnix_wm,
        "close_window",
        lambda addr, **kw: ov_closed.append((addr, bool(kw.get("force_allow_chrome")))) or {"ok": True, "closed": True},
    )
    assert ov.hide_web_overlay_windows() == 1
    assert ov_closed == [("0xov1", True)]

    # 6. awnix-uprize-desktop
    up = _load_script("awnix_uprize_desktop_w3_guard", "awnix-uprize-desktop")
    assert up._awnix_wm is not None
    cmd = up.resolve_bridge_action("window.focus", {"address": "0xabc123"})
    assert cmd is not None and "--wm-focus" in cmd and "0xabc123" in cmd
    assert "hyprctl" not in " ".join(cmd)
    up_focus: List[str] = []
    monkeypatch.setattr(up._awnix_wm, "focus_or_raise", lambda addr, **_kw: up_focus.append(addr) or {"ok": True})
    assert up.focus_window_via_wm("0xabc123")["ok"] is True
    assert up_focus == ["0xabc123"]

    # 7. awnix-window-fx respects manifest HUD/chrome roles via awnix_wm
    wfx = _load_script("awnix_window_fx_w3_guard", "awnix-window-fx")
    assert wfx._awnix_wm is not None
    cache = wfx.WindowGeometryCache()
    kept = cache.sync_clients([
        {"address": "0xhud9", "class": "chrome-127.0.0.1__ext_w3-hud-Default", "title": "W3 HUD", "at": [10, 10], "size": [400, 300]},
        {"address": "0xapp9", "class": "brand-new-app", "title": "App", "at": [50, 50], "size": [800, 600]},
    ])
    assert kept == 1
    assert cache.get("0xapp9") is not None
    assert cache.get("0xhud9") is None

    # 8. voice_room/cognitive_console.py delegates focus & chrome-safe close to awnix_wm
    cc = _load_script("cognitive_console_w3_guard", "voice_room/cognitive_console.py")
    assert cc._awnix_wm is not None
    cc_focus: List[str] = []
    monkeypatch.setattr(cc._awnix_wm, "focus_or_raise", lambda addr, **_kw: cc_focus.append(addr) or {"ok": True})
    assert cc.run_task_action({"action": "focus", "address": "0xcc1"})["ok"] is True
    assert cc_focus == ["0xcc1"]
    monkeypatch.setattr(
        cc._awnix_wm,
        "close_window",
        lambda addr, **_kw: {"ok": False, "closed": False, "role": "panel", "reason": "protected_panel"},
    )
    res_close = cc.run_task_action({"action": "close", "address": "0xpan1"})
    assert res_close["ok"] is False and "panel" in res_close["error"]

    # 9. awnix-strata-server & awnix-mission-control-server load awnix_wm cleanly
    st_srv = _load_script("awnix_strata_server_w3_guard", "awnix-strata-server")
    assert st_srv._awnix_wm is not None
    mc_srv = _load_script("awnix_mc_server_w3_guard", "awnix-mission-control-server")
    assert mc_srv._awnix_wm is not None

    # 10. awnix-voice POSIX shell syntax & awnix_wm close/togglefloating wiring
    sh_chk = subprocess.run(["sh", "-n", str(LINUX_DIR / "awnix-voice")], capture_output=True, text=True)
    assert sh_chk.returncode == 0, sh_chk.stderr
    v_src = (LINUX_DIR / "awnix-voice").read_text(encoding="utf-8")
    assert "wm.close_window(" in v_src
    assert "_wm.minimize_window(" in v_src
    assert "wm.is_special_workspace(" in v_src


def test_wave3_fleet_checkin_closes_panels_via_awnix_wm(monkeypatch):
    fc = _load_script("awnix_fleet_checkin_w3_guard", "awnix-fleet-checkin")
    assert fc._awnix_wm is not None
    fc_calls: List[List[str]] = []

    def _fake_fc_run(argv, **_kw):
        fc_calls.append(list(argv))
        if list(argv)[:2] == ["hyprctl", "clients"]:
            return (
                0,
                json.dumps([
                    {
                        "address": "0xside1",
                        "class": "chrome-127.0.0.1__copilot_sidepanel.html-Default",
                        "title": "awcopilot",
                    },
                    {
                        "address": "0xuser1",
                        "class": "chromium-browser",
                        "title": "User Docs",
                    },
                ]),
                "",
            )
        return (0, "", "")

    closed_cnt = fc._close_windows_by_class_patterns(
        (r"^chrome-127\.0\.0\.1__copilot_sidepanel\.html-Default$",),
        env={},
        run_cmd=_fake_fc_run,
    )
    assert closed_cnt == 1
    assert ["hyprctl", "dispatch", "closewindow", "address:0xside1"] in fc_calls
    assert not any("0xuser1" in " ".join(c) for c in fc_calls)

    # Default runner mode delegates directly to awnix_wm.list_clients + awnix_wm.close_window
    closed_direct: List[tuple[str, bool]] = []
    monkeypatch.setattr(
        fc._awnix_wm,
        "list_clients",
        lambda: [
            {"address": "0xtb1", "class": "chrome-127.0.0.1__embed_taskbar-Default", "title": "Aither Taskbar"},
            {"address": "0xuser2", "class": "foot", "title": "foot"},
        ],
    )
    monkeypatch.setattr(
        fc._awnix_wm,
        "close_window",
        lambda addr, **kw: closed_direct.append((addr, bool(kw.get("force_allow_chrome")))) or {"ok": True, "closed": True},
    )
    assert fc._close_windows_by_class_patterns(
        (r"^(chrome-127\.0\.0\.1__embed_taskbar.*-Default)$",),
        env={},
    ) == 1
    assert closed_direct == [("0xtb1", True)]


def test_wave3_xr_gestures_guards_panels_and_special_workspaces_via_awnix_wm(tmp_path: Path):
    import awnix_xr_gestures as xrg

    assert xrg._awnix_wm is not None
    batches: List[List[str]] = []

    class _FakeHypr:
        def __init__(self, active: Dict[str, Any]):
            self._active = active

        def active_window(self) -> Dict[str, Any]:
            return dict(self._active)

        def work_area(self) -> tuple[int, int, int, int]:
            return (0, 32, 1920, 1048)

        def batch(self, cmds: List[str]) -> bool:
            batches.append(list(cmds))
            return True

        def dispatch(self, *_args: str) -> bool:
            return True

    # 1. AR air-pinch grab refuses protected OS panel
    panel_sess = xrg.SpatialWindowSession(
        _FakeHypr({
            "address": "0xpanelxr",
            "class": "chrome-127.0.0.1__embed_taskbar-Default",
            "title": "Aither Taskbar",
            "at": [0, 1020],
            "size": [1920, 56],
            "workspace": {"id": 1, "name": "1"},
        })
    )
    res_panel = panel_sess.grab_begin()
    assert res_panel["ok"] is False and "protected_panel" in res_panel["error"]
    assert not batches

    # 2. AR air-pinch grab refuses window parked in special:hotbar
    sp_sess = xrg.SpatialWindowSession(
        _FakeHypr({
            "address": "0xspxr",
            "class": "chromium-browser",
            "title": "Docked",
            "at": [100, 100],
            "size": [900, 600],
            "workspace": {"id": -66, "name": "special:hotbar"},
        })
    )
    res_sp = sp_sess.grab_begin()
    assert res_sp["ok"] is False and res_sp["error"] == "window_in_special_workspace"
    assert not batches

    # 3. AR air-pinch grab succeeds on manageable user app and end() focuses via awnix_wm
    app_sess = xrg.SpatialWindowSession(
        _FakeHypr({
            "address": "0xappxr",
            "class": "chromium-browser",
            "title": "Docs",
            "at": [100, 100],
            "size": [900, 600],
            "floating": False,
            "workspace": {"id": 1, "name": "1"},
        })
    )
    assert app_sess.grab_begin()["ok"] is True
    assert app_sess.end()["ok"] is True
    assert any("focuswindow address:0xappxr" in c for c in batches[-1])

    # 4. SpatialGestureBus window.close refuses protected OS panel via awnix_wm.close_window
    batches.clear()
    fake_inj = mock.Mock(hypr=_FakeHypr({
        "address": "0xpanelxr",
        "class": "chrome-127.0.0.1__embed_taskbar-Default",
        "title": "Aither Taskbar",
        "workspace": {"id": 1, "name": "1"},
    }))
    bus = xrg.SpatialGestureBus(injector=fake_inj, config_path=tmp_path / "xr.json", dry_run=False)
    res_close = bus.dispatch({"action": "window.close"})
    assert res_close["ok"] is False and res_close.get("closed") is False
    assert not batches

