from __future__ import annotations

import fcntl
import importlib.machinery
import importlib.util
import json
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load_script(name: str):
    path = LINUX_DIR / name
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_") + "_mod", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_awnix_stage_flock_never_falls_through_when_locked(tmp_path, monkeypatch):
    st = _load_script("awnix-stage")
    lock_file = tmp_path / "stage.lock"
    monkeypatch.setattr(st, "LOCK_PATH", lock_file)
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    # Simulate another live daemon holding LOCK_EX even while IPC ping returns False (busy daemon)
    monkeypatch.setattr(st, "daemon_alive", lambda: False)
    holder = open(lock_file, "a+", encoding="utf-8")
    fcntl.flock(holder.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        rc = st._run_daemon()
        assert rc == 0
    finally:
        fcntl.flock(holder.fileno(), fcntl.LOCK_UN)
        holder.close()


def test_shell_mode_focus_rescues_window_from_special_hotbar(monkeypatch):
    sm = _load_script("awnix-shell-mode")
    calls = []

    def fake_hyprctl(*args):
        calls.append(args)
        if args == ("clients", "-j"):
            return json.dumps([
                {
                    "address": "0x55e521c53e90",
                    "class": "antigravity",
                    "title": "Antigravity",
                    "workspace": {"id": -74, "name": "special:hotbar"},
                }
            ])
        if args == ("activeworkspace", "-j"):
            return json.dumps({"id": 2, "name": "2"})
        if args == ("monitors", "-j"):
            return json.dumps([{"name": "eDP-1", "specialWorkspace": {"id": -74, "name": "special:hotbar"}}])
        return ""

    monkeypatch.setattr(sm, "_hyprctl", fake_hyprctl)
    res = sm._focus_window_safely("0x55e521c53e90")
    assert res["ok"] is True
    assert res["rescued_from"] == "special:hotbar"
    assert res["workspace"] == 2
    assert ("dispatch", "movetoworkspacesilent", "2,address:0x55e521c53e90") in calls
    assert ("dispatch", "togglespecialworkspace", "hotbar") in calls
    assert ("dispatch", "focuswindow", "address:0x55e521c53e90") in calls


def test_shell_mode_left_rail_never_overlaps_desk_when_tight():
    sm = _load_script("awnix-shell-mode")
    # Plenty of room left of Desk -> snuggles beside Desk
    assert sm.compute_attached_left_margin({"at": [300, 40], "size": [1000, 900]}, (0, 0, 1920, 1200), 248) == 48
    # Tight (Desk at x=210, rail=280) -> docks flush at left screen edge (0), NEVER on top of Desk at 210!
    assert sm.compute_attached_left_margin({"at": [210, 40], "size": [1304, 1092]}, (0, 0, 1920, 1200), 280) == 0


def test_aither_desktop_syncs_browser_rails_on_zen_command_toggle(tmp_path, monkeypatch):
    ad = _load_script("aither-desktop")
    seen = []
    monkeypatch.setattr(ad, "_sync_awdesk_browser_rails", lambda mode, **kw: (seen.append(mode) or True))
    monkeypatch.setattr(ad, "_sync_waybar_config_with_change", lambda *a, **kw: (None, False))
    monkeypatch.setattr(ad, "_write_waybar_css_if_changed", lambda *a, **kw: False)
    monkeypatch.setattr(ad, "apply_monitor_reserved", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_close_web_overlay_windows", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_close_embed_taskbar_windows", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_ensure_spawn", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_api", lambda *a, **kw: {"ok": True})
    monkeypatch.setattr(ad.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "shutil", type("S", (), {"which": staticmethod(lambda _: None)})())
    cfg_path = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({"layout_mode": "zen", "ui_shell": "aitheros", "modules": {}}))
    ad.apply_layout_command("command", cfg_path=cfg_path, home=tmp_path, live=True, sync_daemon=True)
    ad.apply_layout_command("zen", cfg_path=cfg_path, home=tmp_path, live=True, sync_daemon=True)
    assert seen == ["command", "zen"]


def test_apply_layout_command_isolated_home_never_hits_live_daemon_api(tmp_path, monkeypatch):
    """Regression lock: isolated tmp_path tests must NEVER fire unmocked HTTP POST /config to live :47936."""
    ad = _load_script("aither-desktop")
    urlopen_calls = []
    monkeypatch.setattr(ad.urllib.request, "urlopen", lambda *a, **kw: (urlopen_calls.append(a) or None))
    monkeypatch.setattr(ad, "_sync_awdesk_browser_rails", lambda *a, **kw: False)
    monkeypatch.setattr(ad, "_sync_waybar_config_with_change", lambda *a, **kw: (None, False))
    monkeypatch.setattr(ad, "_write_waybar_css_if_changed", lambda *a, **kw: False)
    monkeypatch.setattr(ad, "apply_monitor_reserved", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_kill_matching_procs", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_close_web_overlay_windows", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_close_embed_taskbar_windows", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "_ensure_spawn", lambda *a, **kw: None)
    monkeypatch.setattr(ad, "shutil", type("S", (), {"which": staticmethod(lambda _: None)})())
    cfg_path = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({"layout_mode": "zen", "ui_shell": "aitheros", "modules": {}}))

    ad.apply_layout_command("command", cfg_path=cfg_path, home=tmp_path, live=True, sync_daemon=True)
    assert not urlopen_calls, f"Isolated tmp_path call leaked HTTP request to live aither-desktop daemon: {urlopen_calls}"
