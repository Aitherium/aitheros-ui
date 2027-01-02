"""Tests for AitherShell Stage/Gesture classification, AitherBrowser+Obscura+Chuzz defaults,
foot purge, awdesk-first dockable rails, and /api/stack chromeOwnership invariants."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))


def _load_script(name: str):
    path = LINUX_DIR / name
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_desk_window_classification_separates_aithershell_and_browser_from_avatar():
    import awnix_window_classify as wc

    avatar = {"class": "Desk", "title": "AitherOS", "size": [240, 360], "floating": True}
    shell = {"class": "Desk", "title": "AitherShell — Terminal", "size": [1884, 1086], "floating": True}
    browser = {"class": "Desk", "title": "Aither Browser — Aitherium", "size": [1400, 900], "floating": True}

    assert wc.is_desk_chrome_window(avatar) is True
    assert wc.is_desk_user_window(avatar) is False

    assert wc.is_desk_chrome_window(shell) is False
    assert wc.is_desk_user_window(shell) is True

    assert wc.is_desk_chrome_window(browser) is False
    assert wc.is_desk_user_window(browser) is True


def test_open_browser_defaults_to_aitherbrowser_and_supports_chuzz(tmp_path):
    ob = _load_script("awnix-open-browser")
    cfg = ob.read_browser_config(cfg_path=tmp_path / "missing.json")
    assert cfg["default"] == "openaw"
    assert cfg["home_url"] == "https://www.openaw.org/"
    assert cfg["agent_engine"] == "obscura"
    assert cfg["secondary"] == "chuzz"

    cmd = ob.build_browser_launch_cmd(["https://aitherium.com"], exe="openaw", home=tmp_path, env={})
    assert Path(cmd[0]).name in ob.NORMAL_BROWSER_CLASSES
    assert "https://aitherium.com" in cmd

    legacy_cmd = ob.build_browser_launch_cmd(["https://aitherium.com"], exe="legacy-aitherbrowser", home=tmp_path, env={})
    assert legacy_cmd[1:3] == ["browser", "https://aitherium.com"]

    chuzz_cmd = ob.build_browser_launch_cmd(["--new-window", "https://example.com"], exe="/opt/test-user/.local/bin/chuzz-gui")
    assert chuzz_cmd == ["/opt/test-user/.local/bin/chuzz-gui", "https://example.com"]


def test_open_browser_reentry_guard_and_opened_false_rejection(monkeypatch):
    ob = _load_script("awnix-open-browser")

    # Anti-recursion guard: never re-enter awdesk bridge if AWNIX_BROWSER_REENTRY >= 1
    monkeypatch.setenv("AWNIX_BROWSER_REENTRY", "1")
    called = []
    monkeypatch.setattr(ob, "_ensure_awdesk_bridge", lambda: called.append(True) or True)
    assert ob._open_in_aitherbrowser(["https://aitherium.com"]) is False
    assert called == []

    # _awdesk_post must reject {"ok": true, "opened": false} and {"verdict": {"opened": false}}
    class _FakeResp:
        def __init__(self, body: str):
            self.status = 200
            self._body = body.encode("utf-8")
        def read(self):
            return self._body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    monkeypatch.setattr(ob.urllib.request, "urlopen", lambda req, timeout=2.5: _FakeResp('{"ok": true, "opened": false}'))
    assert ob._awdesk_post("/browser/open", {"url": "https://aitherium.com"}) is False

    monkeypatch.setattr(ob.urllib.request, "urlopen", lambda req, timeout=2.5: _FakeResp('{"ok": true, "verdict": {"opened": false}}'))
    assert ob._awdesk_post("/commands/run", {"id": "browser.open"}) is False

    monkeypatch.setattr(ob.urllib.request, "urlopen", lambda req, timeout=2.5: _FakeResp('{"ok": true, "opened": true}'))
    assert ob._awdesk_post("/browser/open", {"url": "https://aitherium.com"}) is True


def test_palette_exposes_distinct_working_browser_entries():
    txt = (LINUX_DIR / "awnix-palette").read_text(encoding="utf-8")
    assert '"id": "ctrl-aitherbrowser"' in txt
    assert '"cmd": "~/.local/bin/awnix-open-browser"' in txt
    assert "Obscura stealth (:3000) & Chuzz" in txt
    assert txt.count('"id": "ctrl-aitherbrowser"') == 1
    # Deduplicated palette keeps a single crash-isolated Browser / openAW entry without redundant browser clones
    assert '"id": "ctrl-chuzz"' not in txt
    assert '"id": "ctrl-chromium"' not in txt
    assert '"id": "ctrl-aitherbrowser-pilot"' not in txt


def test_stack_api_rails_config_and_mode_cycle(tmp_path):
    import awnix_stack_api as sa

    p = tmp_path / "rails.json"
    assert sa.read_rails_config(p)["left_mode"] == "desk"
    assert sa.read_rails_config(p)["right_mode"] == "desk"

    code, res = sa.set_rails_mode({"side": "right", "mode": "toggle"}, path=p)
    assert code == 200 and res["right_mode"] == "edge"
    code, res = sa.set_rails_mode({"side": "right", "mode": "toggle"}, path=p)
    assert code == 200 and res["right_mode"] == "float"
    code, res = sa.set_rails_mode({"side": "left", "mode": "float"}, path=p)
    assert code == 200 and res["left_mode"] == "float"
    assert json.loads(p.read_text(encoding="utf-8"))["left_mode"] == "float"


def test_apply_right_rail_mode_live_dispatches_desk_edge_float():
    sa = _load_script("awnix_stack_api.py")

    clients = [
        {
            "address": "0xcop",
            "class": "chrome-127.0.0.1__copilot_sidepanel.html-Default",
            "title": "awconnect",
            "workspace": {"id": 2},
            "floating": True,
            "pinned": True,
        },
        {
            "address": "0xbrw",
            "class": "Desk",
            "title": "Tab — AitherBrowser",
            "initialTitle": "AitherBrowser",
            "workspace": {"id": 2},
            "floating": True,
            "pinned": False,
        },
    ]
    mons = [{"x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 1.333333, "reserved": [0, 32, 0, 0]}]

    def run_for(mode, live_clients):
        calls = []

        def fake_run(cmd, timeout=1.5):
            calls.append(cmd)
            if cmd == ["hyprctl", "clients", "-j"]:
                return 0, json.dumps(live_clients), ""
            if cmd == ["hyprctl", "monitors", "-j"]:
                return 0, json.dumps(mons), ""
            return 0, "ok", ""

        cmds = sa.apply_right_rail_mode_live(mode, run_cli=fake_run)
        return cmds, calls

    desk_cmds, _ = run_for("desk", clients)
    assert desk_cmds == ["pin address:0xcop", "settiled address:0xcop", "settiled address:0xbrw"]

    edge_cmds, _ = run_for("edge", [{**clients[0], "floating": False, "pinned": False}])
    assert edge_cmds[0] == "setfloating address:0xcop"
    assert any(c.startswith("resizewindowpixel exact 440 ") for c in edge_cmds)
    assert any(c.startswith("movewindowpixel exact 1480 32,address:0xcop") for c in edge_cmds)
    assert edge_cmds[-1] == "pin address:0xcop"

    float_cmds, _ = run_for("float", clients)
    assert float_cmds == ["pin address:0xcop"]


def test_apply_right_rail_mode_live_detaches_and_reattaches_embedded_aitherbrowser_panel():
    sa = _load_script("awnix_stack_api.py")
    browser = {
        "address": "0xbrw",
        "class": "Desk",
        "title": "openAW — AitherBrowser",
        "initialTitle": "Aither Browser",
        "workspace": {"id": 2},
        "floating": False,
        "pinned": False,
    }
    detached_tiny = {
        "address": "0xpan",
        "class": "Desk",
        "title": "Assistant panel — Aither",
        "initialTitle": "Assistant panel — Aither",
        "workspace": {"id": 2},
        "floating": True,
        "pinned": False,
        "at": [71, 103],
        "size": [179, 74],
    }
    mons = [{"x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 1.333333, "reserved": [0, 32, 0, 0], "focused": True}]

    # 1. Desk -> Edge: detaches panel via awdesk (`arg: "panel"`), waits for Assistant panel, resizes, snaps right, pins & focuses
    state = {"detached": False}
    http_calls = []

    def fake_http(method, url, body=None, timeout=2.0):
        http_calls.append((method, url, body))
        if body and body.get("id") == "layout.detach-pane" and body.get("arg") == "panel":
            state["detached"] = True
            return True, {"ok": True}
        if body and body.get("id") == "layout.attach-pane" and body.get("arg") == "panel":
            state["detached"] = False
            return True, {"ok": True}
        return False, {"ok": False}

    def fake_run(cmd, timeout=1.5):
        if cmd == ["hyprctl", "clients", "-j"]:
            return 0, json.dumps([browser, detached_tiny] if state["detached"] else [browser]), ""
        if cmd == ["hyprctl", "monitors", "-j"]:
            return 0, json.dumps(mons), ""
        return 0, "ok", ""

    edge_cmds = sa.apply_right_rail_mode_live("edge", run_cli=fake_run, http_json=fake_http, sleep_fn=lambda _: None)
    assert http_calls[-1][2] == {"id": "layout.detach-pane", "arg": "panel"}
    assert "awdesk:layout.detach-pane:panel" in edge_cmds
    assert any(c.startswith("resizewindowpixel exact 440 ") and c.endswith(",address:0xpan") for c in edge_cmds)
    assert any(c.startswith("movewindowpixel exact 1480 32,address:0xpan") for c in edge_cmds)
    assert "pin address:0xpan" in edge_cmds
    assert "focuswindow address:0xpan" in edge_cmds

    # 2. Edge -> Float: unpins Assistant panel and resizes/moves inset off edge so transition is visually clear
    detached_pinned = {**detached_tiny, "pinned": True, "size": [440, 1156], "at": [1480, 32]}

    def fake_run_pinned(cmd, timeout=1.5):
        if cmd == ["hyprctl", "clients", "-j"]:
            return 0, json.dumps([browser, detached_pinned]), ""
        if cmd == ["hyprctl", "monitors", "-j"]:
            return 0, json.dumps(mons), ""
        return 0, "ok", ""

    float_cmds = sa.apply_right_rail_mode_live("float", run_cli=fake_run_pinned, http_json=fake_http, sleep_fn=lambda _: None)
    assert "pin address:0xpan" in float_cmds
    assert any(c.startswith("resizewindowpixel exact 460 ") and c.endswith(",address:0xpan") for c in float_cmds)
    assert any(c.startswith("movewindowpixel exact ") and c.endswith(",address:0xpan") for c in float_cmds)
    assert "focuswindow address:0xpan" in float_cmds

    # 3. Float -> Desk: calls awdesk layout.attach-pane with arg="panel" to dock cleanly back inside AitherBrowser
    desk_cmds = sa.apply_right_rail_mode_live("desk", run_cli=fake_run_pinned, http_json=fake_http, sleep_fn=lambda _: None)
    assert http_calls[-1][2] == {"id": "layout.attach-pane", "arg": "panel"}
    assert desk_cmds == ["awdesk:layout.attach-pane:panel"]


def test_reconcile_right_mode_live_heals_stale_float_when_panel_was_closed():
    sa = _load_script("awnix_stack_api.py")
    browser_only = [{
        "address": "0xbrw",
        "class": "Desk",
        "title": "openAW — AitherBrowser",
        "initialTitle": "Aither Browser",
    }]

    def fake_run(cmd, timeout=1.5):
        if cmd == ["hyprctl", "clients", "-j"]:
            return 0, json.dumps(browser_only), ""
        return 0, "ok", ""

    # Past grace window (>2s) with no detached Assistant panel -> heals stale float back to desk
    healed = sa.reconcile_right_mode_live(
        {"left_mode": "edge", "right_mode": "float", "updated_at": 100.0},
        run_cli=fake_run,
        now_ts=110.0,
    )
    assert healed["right_mode"] == "desk"

    # Inside grace window (<2s) -> preserves in-flight mode while detach window spawns
    in_flight = sa.reconcile_right_mode_live(
        {"left_mode": "edge", "right_mode": "float", "updated_at": 109.5},
        run_cli=fake_run,
        now_ts=110.0,
    )
    assert in_flight["right_mode"] == "float"


def test_shell_mode_desk_attachment_geometry():
    sm = _load_script("awnix-shell-mode")
    desk = {"at": [300, 40], "size": [1000, 900]}
    rx, ry, rw, rh = sm.compute_attached_right_rect(desk, (0, 0, 1920, 1200), 416, 36, 56)
    assert rx == 1304
    assert ry == 40
    assert rw == 416
    assert rh == 900

    # Full-width Desk clamps cleanly inside monitor right edge
    wide = {"at": [18, 42], "size": [1884, 1086]}
    rx2, _, rw2, _ = sm.compute_attached_right_rect(wide, (0, 0, 1920, 1200), 416, 36, 56)
    assert rx2 + rw2 <= 1920

    # Left margin snaps cleanly beside Desk
    lm = sm.compute_attached_left_margin(desk, (0, 0, 1920, 1200), 248)
    assert lm == 48


def test_no_foot_execs_in_desktop_files_hypr_waybar_or_awdesk():
    for rel in (
        "awdesk",
        "awnix-settings",
        "awnix-awsh.desktop",
        "aither-tui.desktop",
        "awnix-awdk.desktop",
        "awnix-awnode.desktop",
        "awcode.desktop",
        "waybar.jsonc",
        "waybar-unified.jsonc",
        "hypr-conf.d/88-awnix-terminal-tabs.conf",
        "awnix-user.conf",
    ):
        txt = (LINUX_DIR / rel).read_text(encoding="utf-8")
        for line in txt.splitlines():
            s = line.strip()
            if s.startswith("#") or "window-rewrite" in s or "class<foot" in s or "foot fallback removed" in s:
                continue
            assert "exec foot" not in s and "Exec=foot" not in s and "dispatch exec -- foot" not in s, f"foot exec leaked in {rel}: {s}"


def test_awask_to_awdecide_sync_and_attention_lease(tmp_path):
    import sqlite3
    import awnix_stack_api as sa

    ddir = tmp_path / "decisions"
    ddir.mkdir()
    (ddir / "d-open1.json").write_text(json.dumps({
        "id": "d-open1", "status": "open", "kind": "credential",
        "title": "Store BMC token", "created_at": 1700000000,
    }), encoding="utf-8")
    (ddir / "d-ans1.json").write_text(json.dumps({
        "id": "d-ans1", "status": "answered", "kind": "decision",
        "title": "Deploy fix", "default_key": "yes", "answered_choice": "yes",
        "options": [{"key": "yes", "recommended": True}, {"key": "no"}],
        "created_at": 1700000001, "answered_at": 1700000100,
    }), encoding="utf-8")
    dbp = tmp_path / "awdecide.db"
    res = sa.sync_awask_to_awdecide(decisions_dir=ddir, db_path=dbp)
    assert res["ok"] is True
    assert res["synced_new"] == 2
    assert res["synced_resolved"] == 1
    # Second pass is strictly idempotent
    res2 = sa.sync_awask_to_awdecide(decisions_dir=ddir, db_path=dbp)
    assert res2["synced_new"] == 0 and res2["synced_resolved"] == 0

    con = sqlite3.connect(str(dbp))
    rows = {r[0]: r[1] for r in con.execute("SELECT id, outcome FROM decisions").fetchall()}
    con.close()
    assert rows == {"d-open1": None, "d-ans1": 1}

    lp = tmp_path / "lease.json"
    code, lres = sa.set_attention_lease({"surface": "awcopilot", "ttl_s": 120}, path=lp)
    assert code == 200 and lres["compact_left_rail"] is True
    assert sa.read_attention_lease(path=lp)["primary_surface"] == "awcopilot"

    ap = tmp_path / "acks.json"
    acode, ares = sa.ack_attention_item({"fingerprint": "fp1234", "ttl_s": 300}, path=ap)
    assert acode == 200 and ares["fingerprint"] == "fp1234"


def test_apply_right_rail_mode_live_uses_awnix_wm_and_guards_special_workspace(monkeypatch):
    import subprocess
    sa = _load_script("awnix_stack_api.py")
    assert sa._awnix_wm is not None

    special_copilot = {
        "address": "0xspec",
        "class": "chrome-127.0.0.1__copilot_sidepanel.html-Default",
        "title": "awconnect",
        "workspace": {"id": -98, "name": "special:hotbar"},
        "floating": True,
        "pinned": True,
    }
    normal_copilot = {
        "address": "0xnorm",
        "class": "chrome-127.0.0.1__copilot_sidepanel.html-Default",
        "title": "awconnect",
        "workspace": {"id": 2, "name": "2"},
        "floating": True,
        "pinned": False,
    }
    mons = [{"x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "reserved": [0, 32, 0, 0], "focused": True}]
    wm_calls = []

    def fail_subprocess(*args, **kwargs):
        raise AssertionError(f"subprocess.run must not be called when awnix_wm is present: {args}")

    monkeypatch.setattr(subprocess, "run", fail_subprocess)
    monkeypatch.setattr(sa._awnix_wm, "list_clients", lambda: (wm_calls.append("list_clients") or [special_copilot, normal_copilot]))
    monkeypatch.setattr(sa._awnix_wm, "hypr_json", lambda args: (wm_calls.append(("hypr_json", list(args))) or mons))
    monkeypatch.setattr(sa._awnix_wm, "hypr_batch", lambda batch: (wm_calls.append(("hypr_batch", list(batch))) or True))

    desk_cmds = sa.apply_right_rail_mode_live("desk")
    assert "list_clients" in wm_calls
    assert "pin address:0xspec" in desk_cmds
    assert "settiled address:0xspec" not in desk_cmds, "must never emit settiled on special:* workspace"
    assert "settiled address:0xnorm" in desk_cmds
    assert any(isinstance(c, tuple) and c[0] == "hypr_batch" for c in wm_calls)

    wm_calls.clear()
    edge_cmds = sa.apply_right_rail_mode_live("edge")
    assert ("hypr_json", ["monitors"]) in wm_calls
    assert any(c.startswith("resizewindowpixel exact ") and c.endswith(",address:0xnorm") for c in edge_cmds)
    assert any(isinstance(c, tuple) and c[0] == "hypr_batch" for c in wm_calls)

