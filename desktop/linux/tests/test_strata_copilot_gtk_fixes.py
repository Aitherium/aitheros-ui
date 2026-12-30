from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_script(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def test_aither_desktop_uses_builtin_adwaita_dark_not_missing_adwaita_dark(tmp_path: Path):
    ad = _load_script("aither_desktop_gtk_fix_test", "aither-desktop")
    theme = ad.resolve_theme_dict({"preset": "uprizeos"})
    gtk4_css = ad.render_gtk_css(theme)
    gtk3_css = ad.render_gtk3_portal_css(theme)
    assert "window.background" not in gtk4_css
    assert "filechooser" in gtk3_css

    ad._sync_system_gtk_css(tmp_path, gtk4_css, gtk3_css_text=gtk3_css, is_light=False, live=False)
    for sub in ("gtk-3.0", "gtk-4.0"):
        ini = (tmp_path / ".config" / sub / "settings.ini").read_text(encoding="utf-8")
        assert "gtk-application-prefer-dark-theme=1" in ini
        assert "gtk-theme-name=Adwaita\n" in ini
        assert "Adwaita-dark" not in ini


def test_mission_control_copilot_chrome_shim_injected_before_module():
    mc = _load_script("mission_control_copilot_shim_test", "awnix-mission-control-server")
    sample_html = (
        b'<!doctype html><html><head><meta charset="utf-8">'
        b'<script type="module" src="./assets/sidepanel.js"></script></head><body><div id="root"></div></body></html>'
    )
    out = mc._inject_copilot_chrome_shim(sample_html).decode("utf-8")
    assert 'id="awnix-copilot-chrome-shim"' in out
    assert out.index('id="awnix-copilot-chrome-shim"') < out.index('./assets/sidepanel.js')
    for token in (
        "c.storage.local",
        "c.storage.session",
        "c.storage.onChanged",
        "c.runtime.sendMessage",
        "c.tabs",
        "c.scripting",
        "c.permissions",
    ):
        assert token in out
    # Idempotent
    assert mc._inject_copilot_chrome_shim(out.encode("utf-8")).decode("utf-8") == out


def test_strata_archive_extract_compress_preview_and_zipslip_guard(tmp_path: Path):
    strata = _load_script("awnix_strata_server_test", "awnix-strata-server")

    # 1. Build a multi-file zip (no single top folder) -> extracts to <stem>/
    z1 = tmp_path / "year-one-sovereign-bundle.zip"
    with zipfile.ZipFile(z1, "w") as zf:
        zf.writestr("README.md", "# Year One\n")
        zf.writestr("docs/spec.txt", "hello strata\n")

    assert strata._is_archive_path(z1)
    prev = strata._list_archive_preview(z1)
    assert "ZIP archive · 2 entries" in prev
    assert "README.md" in prev

    res = strata._extract_archive(z1, mode="folder")
    assert res["ok"] is True
    assert res["extracted_count"] == 2
    out_dir = Path(res["dest"])
    assert out_dir.name == "year-one-sovereign-bundle"
    assert (out_dir / "README.md").read_text(encoding="utf-8") == "# Year One\n"
    assert (out_dir / "docs" / "spec.txt").read_text(encoding="utf-8") == "hello strata\n"

    # 2. Compress folder back to .zip and verify round-trip
    comp = strata._compress_to_zip(out_dir)
    assert comp["ok"] is True
    assert Path(comp["path"]).is_file()
    assert Path(comp["path"]).suffix == ".zip"

    # 3. Tar.gz extraction works cleanly
    tgz = tmp_path / "pkg.tar.gz"
    with tarfile.open(tgz, "w:gz") as tf:
        data = b"tar payload"
        ti = tarfile.TarInfo("pkg/hello.txt")
        ti.size = len(data)
        tf.addfile(ti, io.BytesIO(data))
    res_tar = strata._extract_archive(tgz, mode="folder")
    assert res_tar["ok"] is True
    assert (Path(res_tar["dest"]) / "hello.txt").read_text(encoding="utf-8") == "tar payload"

    # 4. Zip-slip path traversal must be blocked
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("../../escaped.txt", "nope")
    with pytest.raises(ValueError):
        strata._extract_archive(evil, mode="folder")

    # 5. Native Obsidian context menu & 1-click Extract UI markers present
    assert 'id="ctx-menu"' in strata.HTML_PAGE
    assert 'document.addEventListener("contextmenu"' in strata.HTML_PAGE
    assert "Extract to Folder" in strata.HTML_PAGE
    assert "Extract Here" in strata.HTML_PAGE
    assert "Compress to .zip" in strata.HTML_PAGE
    assert 'id="act-extract"' in strata.HTML_PAGE
    assert 'id="btn-extract"' in strata.HTML_PAGE


def test_portal_dialog_geometry_keeps_confirm_modals_compact_and_above_hotbar():
    st = _load_script("awnix_stage_portal_geom_test", "awnix-stage")
    # 1920x1200 monitor with 32px Waybar top + 56px bottom hotbar -> work_area=(8, 40, 1904, 1092)
    area = (8, 40, 1904, 1092)
    wx, wy, ww, wh = area

    # Compact "Replace file?" modal (empty title or Question/Replace) MUST NOT stretch to 960x660
    for title in ("", "Question", "Replace file?"):
        x, y, w, h = st.plan_portal_dialog_geometry("xdg-desktop-portal-gtk", title, area)
        assert w <= 520 and h <= 220
        assert x >= wx and x + w <= wx + ww
        assert y >= wy and y + h <= wy + wh

    # File chooser stays bounded and strictly above bottom hotbar
    fx, fy, fw, fh = st.plan_portal_dialog_geometry("xdg-desktop-portal-gtk", "Save File", area)
    assert fw == 920 and fh == 600
    assert fx >= wx and fx + fw <= wx + ww
    assert fy >= wy and fy + fh <= wy + wh

    conf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "size 1020 680" in conf
    assert "minsize 720 480" in conf
    assert "maxsize 540 260" in conf


def test_fullscreen_exit_clears_client_fullscreen_and_binds_f11_super_f():
    lm = _load_script("awnix_layout_mode_fs_test", "awnix-layout-mode")
    gs = _load_script("awnix_gestures_fs_test", "awnix-gestures")
    st = _load_script("awnix_stage_fs_test", "awnix-stage")

    # Desynced Wayland client fullscreen (fullscreen=0, fullscreenClient=2) must still be detected & cleared
    desynced = {"address": "0xabc", "class": "chromium-browser", "fullscreen": 0, "fullscreenClient": 2, "workspace": {"id": 2}, "mapped": True}
    assert lm._is_fullscreen_win(desynced) is True
    assert gs._is_win_fullscreen(desynced) is True
    assert st._unfullscreen_cmds(desynced) == ["dispatch focuswindow address:0xabc", "dispatch fullscreenstate 0 0"]

    # Even if Desk overlay stole focus on ws=2, plan_exit_fullscreen finds and clears the fullscreen app on ws=2
    desk = {"address": "0xdesk", "class": "Desk", "fullscreen": 0, "fullscreenClient": 0, "workspace": {"id": 2}, "mapped": True}
    plan = lm.plan_exit_fullscreen(desk, [desk, desynced], active_ws_id=2)
    assert plan["action"] == "exit_fullscreen"
    assert plan["targets"] == ["0xabc"]
    assert plan["cmds"] == ["dispatch focuswindow address:0xabc", "dispatch fullscreenstate 0 0"]

    # plan_fullscreen_isolate must unfullscreen (never re-fullscreen) when fullscreenClient > 0
    iso = lm.plan_fullscreen_isolate(desynced, [desynced], [{"id": 2, "windows": 1}])
    assert iso["action"] == "unfullscreen"
    assert "dispatch fullscreenstate 0 0" in iso["cmds"]

    conf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    assert "unbind = SUPER, F" in conf
    assert "bind = SUPER, F, exec, $HOME/.local/bin/awnix-layout-mode toggle-fullscreen" in conf
    assert "bind = SUPER SHIFT, F, exec, $HOME/.local/bin/awnix-layout-mode exit-fullscreen" in conf
    assert "bind = , F11, exec, $HOME/.local/bin/awnix-layout-mode toggle-fullscreen" in conf


def test_topbar_window_strip_action_bar_labels_and_safe_super_3f():
    ws = _load_script("awnix_window_strip_test", "awnix-window-strip")
    assert ws._clean_title("chromium-browser", "AITHERIUM LIVE // 24/7 Autonomous - Chromium", 18) == "Aitherium Live"
    assert ws._clean_title("chrome-127.0.0.1__strata-Default", "AitherStrata — Mesh File Manager", 18) == "Strata Files"
    assert ws._clean_title("foot", "foot", 18) == "Terminal"
    assert ws._clean_title("chromium-browser", "Google Antigravity - Chromium", 18) == "Antigravity"

    wb = (LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8")
    # custom/win-0..3 intentionally omit Waybar `max-length` (Python bounds labels cleanly;
    # Waybar v0.13 max-length enables GTK3 ellipsize which crushes tabs to `[◧ …]`)
    assert '"max-length": 11' not in wb
    assert '"max-length": 22' not in wb

    rings = _load_script("awnix_activity_rings_polish_test", "awnix_activity_rings.py")
    nav = rings.ActivityRingNavigator()
    for verb in rings.DEFAULT_ACTIVITY_VERBS:
        vid = verb["id"]
        nav.focus_verb(vid)
        slots = nav.build_deck_slots("apps")
        for s in slots[:8]:
            if s["action"] != "noop":
                assert len(s["label"]) <= 9, f"{vid} slot label too long: {s['label']!r}"
        if vid == "locate":
            assert slots[0]["cmd"] == "~/.local/bin/awnix-strata-files"

    hotbar_src = (LINUX_DIR / "awnix-mmo-hotbar").read_text(encoding="utf-8")
    assert '"selected": -1' in hotbar_src
    assert 'f"✦ {v_lbl} · {d_mode}"' in hotbar_src

    checkin_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '("awnix_activity_rings.py", r"awnix-mmo-hotbar($| )")' in checkin_src

    gest_src = (LINUX_DIR / "awnix-gestures").read_text(encoding="utf-8")
    assert 'hypr_dispatch("killactive"' not in gest_src


def test_stage_strip_hides_over_maximized_fullscreen_and_full_width_windows():
    st = _load_script("awnix_stage_hide_fs_test", "awnix-stage")
    # Maximized (fullscreen=1), true fullscreen (fullscreen=2), and Wayland fullscreenClient=2 must ALL hide the strip
    assert st.should_hide_stage_strip([{"fullscreen": 1, "at": [8, 40], "size": [1904, 1092]}]) is True
    assert st.should_hide_stage_strip([{"fullscreen": 2, "at": [0, 0], "size": [1920, 1200]}]) is True
    assert st.should_hide_stage_strip([{"fullscreen": 0, "fullscreenClient": 2, "at": [0, 0], "size": [1920, 1200]}]) is True
    # Wide tiled/floating window covering the left edge hides the strip (unless explicitly peeking)
    assert st.should_hide_stage_strip([{"fullscreen": 0, "at": [8, 40], "size": [1888, 1088]}], peek_active=False) is True
    assert st.should_hide_stage_strip([{"fullscreen": 0, "at": [8, 40], "size": [1888, 1088]}], peek_active=True) is False
    # Properly staged window offset right of the strip (x=240) allows the strip to stay visible
    assert st.should_hide_stage_strip([{"fullscreen": 0, "at": [240, 42], "size": [1666, 1086]}]) is False


def test_copilot_cors_and_terminal_inputrc_paste_guard(tmp_path):
    env_conf = (LINUX_DIR / "environment.d" / "60-awnix.conf").read_text(encoding="utf-8")
    assert "http://127.0.0.1:9446" in env_conf
    assert "http://localhost:9446" in env_conf

    ad = _load_script("aither_desktop_inputrc_test", "aither-desktop")
    tdir = tmp_path / ".config" / "awnix" / "theme"
    ad.apply_theme(
        ad.PRESETS["uprizeos"],
        sync_live_file=True,
        reload_waybar=False,
        theme_dir=tdir,
        home=tmp_path,
        force_reload=False,
    )
    rc_txt = (tmp_path / ".inputrc").read_text(encoding="utf-8")
    assert "set enable-bracketed-paste on" in rc_txt
    assert '"\\C-v": ""' in rc_txt
    assert '"\\e[201~": ""' in rc_txt


def test_stage_retiles_all_workspaces_and_auto_raise_retiles_in_tile_mode(monkeypatch):
    st = _load_script("awnix_stage_all_ws_test", "awnix-stage")
    dispatched: list[str] = []

    def fake_hypr_json(cmd):
        if cmd == ["activeworkspace"]:
            return {"id": 3}
        if cmd == ["clients"]:
            return [
                {"address": "0xstrata", "class": "chrome-127.0.0.1__strata-Default", "mapped": True, "floating": True, "workspace": {"id": 1, "name": "1"}, "at": [240, 42], "size": [1666, 1086]},
                {"address": "0xchrome", "class": "chromium-browser", "mapped": True, "floating": True, "workspace": {"id": 2, "name": "2"}, "at": [300, 206], "size": [1328, 765]},
                {"address": "0xide", "class": "antigravity", "mapped": True, "floating": False, "workspace": {"id": -93, "name": "special:stage-3"}, "at": [12, 44], "size": [1896, 1144]},
            ]
        return []

    monkeypatch.setattr(st, "hypr_json", fake_hypr_json)
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: dispatched.extend(cmds))

    res = st.restore_all_staged_windows(retile=True)
    assert res["restored"] == 1
    assert "dispatch movetoworkspacesilent 3,address:0xide" in dispatched
    assert "dispatch settiled address:0xstrata" in dispatched
    assert "dispatch settiled address:0xchrome" in dispatched
    assert "dispatch settiled address:0xide" in dispatched

    # In tile mode, clicking a tiled window covered by floating Strata must retile Strata (NOT float IDE too)
    dispatched.clear()
    monkeypatch.setattr(st, "load_layout_mode", lambda: "tile")

    def fake_overlap_json(cmd):
        if cmd == ["activeworkspace"]:
            return {"id": 1}
        if cmd == ["clients"]:
            return [
                {"address": "0xstrata", "class": "chrome-127.0.0.1__strata-Default", "mapped": True, "floating": True, "workspace": {"id": 1, "name": "1"}, "at": [240, 42], "size": [1666, 1086]},
                {"address": "0xide", "class": "antigravity", "mapped": True, "floating": False, "workspace": {"id": 1, "name": "1"}, "at": [8, 40], "size": [1904, 1092]},
            ]
        return []

    monkeypatch.setattr(st, "hypr_json", fake_overlap_json)
    st.auto_raise_window("0xide")
    assert "dispatch settiled address:0xstrata" in dispatched
    assert not any("setfloating address:0xide" in c for c in dispatched)


def test_window_strip_filters_fairy_and_scopes_unified_to_active_desktop(monkeypatch):
    ws = _load_script("awnix_window_strip_scope_test", "awnix-window-strip")
    fake_clients = [
        {"address": "0xdesk", "class": "Desk", "title": "Aither", "pinned": True, "mapped": True, "workspace": {"id": 2, "name": "2"}, "at": [1582, 702], "size": [320, 480]},
        {"address": "0xstrata", "class": "chrome-127.0.0.1__strata-Default", "title": "AitherStrata", "pinned": False, "mapped": True, "floating": True, "workspace": {"id": 1, "name": "1"}, "at": [240, 42], "size": [1666, 1086]},
        {"address": "0xchrome", "class": "chromium-browser", "title": "Google Antigravity - Chromium", "pinned": False, "mapped": True, "floating": False, "workspace": {"id": 2, "name": "2"}, "at": [0, 32], "size": [1920, 1100]},
        {"address": "0xstage2", "class": "foot", "title": "foot", "pinned": False, "mapped": True, "floating": True, "workspace": {"id": -92, "name": "special:stage-2"}, "at": [240, 42], "size": [1666, 1086]},
    ]
    monkeypatch.setattr(ws, "_hypr_json", lambda cmd: fake_clients if cmd == "clients" else {"id": 2})

    # Unified mode on desktop 2 must show ONLY desktop 2 + special:stage-2 (zero Desk fairy, zero desktop 1 Strata bleed)
    wins = ws._sorted_windows(active_ws=2, scope_active_ws=True)
    addrs = [w["address"] for w in wins]
    assert addrs == ["0xchrome", "0xstage2"]


def test_uprizeos_native_stack_in_fleet_checkin_and_stage_off_on_zen():
    ad_src = (LINUX_DIR / "aither-desktop").read_text(encoding="utf-8")
    assert "launch_uprize_native_stack" in ad_src
    assert '"awnix-stage.service"' in ad_src
    assert "want_stage = zen or (not is_hearth_shell) or _stage_hearth_opt_in(" in ad_src
    fc_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix-a2ui-host"' in fc_src
    assert "AITHER_HARNESS_ALLOWED_ORIGINS=" in fc_src


def test_timezone_engine_manual_auto_sync_and_waybar_calendar_wiring(tmp_path):
    import json
    cc = _load_script("awnix_cc_tz_test", "awnix-control-center")
    assert cc.VALID_TABS == ("wifi", "bluetooth", "audio", "display", "gaming", "aither")
    assert cc.normalize_tab_or_domain("time") == "display"
    assert cc.normalize_tab_or_domain("timezone") == "display"
    assert cc.is_valid_iana_timezone("America/New_York") is True
    assert cc.is_valid_iana_timezone("America/Los_Angeles") is True
    assert cc.is_valid_iana_timezone("../../etc/passwd") is False
    assert cc.is_valid_iana_timezone("Mars/Olympus") is False

    # 1. GeoIP detection falls back cleanly across providers and validates IANA TZ
    def fake_opener(url, _timeout):
        if "ipapi.co" in url:
            return 429, "{}"
        if "ipwho.is" in url:
            return 200, json.dumps({"city": "Mansfield", "region": "Ohio", "timezone": {"id": "America/New_York"}})
        return 500, ""

    det = cc.detect_network_timezone(opener=fake_opener)
    assert det["ok"] is True
    assert det["timezone"] == "America/New_York"
    assert det["city"] == "Mansfield, Ohio"
    assert det["source"] == "ipwho.is"

    # 2. Auto-sync applies detected TZ when different from current and propagates TZ + Waybar restart
    cmds: list[list[str]] = []
    cur_tz = ["America/Los_Angeles"]

    def fake_runner(argv, _timeout=5.0):
        cmds.append(list(argv))
        if argv[:2] == ["timedatectl", "show"]:
            return 0, f"{cur_tz[0]}\nyes\nyes\n"
        if argv[:2] == ["timedatectl", "set-timezone"]:
            return 1, "Interactive authentication required."
        if argv[:4] == ["sudo", "-n", "timedatectl", "set-timezone"]:
            cur_tz[0] = argv[4]
            return 0, ""
        if argv[:3] == ["systemctl", "--user", "is-active"]:
            return 0, "active"
        return 0, ""

    res_sync = cc.sync_auto_timezone(force=False, home=tmp_path, runner=fake_runner, detector=lambda: det)
    assert res_sync["ok"] is True
    assert res_sync["timezone"] == "America/New_York"
    assert cur_tz[0] == "America/New_York"
    assert ["systemctl", "--user", "set-environment", "TZ=America/New_York"] in cmds
    assert ["systemctl", "--user", "restart", "awnix-waybar-top.service"] in cmds

    # 3. Manual TZ set disables auto-timezone so subsequent non-forced sync respects manual choice
    res_man = cc.set_system_timezone("Europe/London", disable_auto=True, home=tmp_path, runner=fake_runner)
    assert res_man["ok"] is True
    assert res_man["timezone"] == "Europe/London"
    assert res_man["auto_timezone"] is False
    res_skip = cc.sync_auto_timezone(force=False, home=tmp_path, runner=fake_runner, detector=lambda: det)
    assert res_skip.get("skipped") is True
    assert cur_tz[0] == "Europe/London"

    # 4. Re-enabling auto-timezone immediately syncs back to live network TZ
    res_on = cc.set_auto_timezone(True, sync_now=True, home=tmp_path, runner=fake_runner, detector=lambda: det)
    assert res_on["ok"] is True
    assert res_on["auto_timezone"] is True
    assert res_on["timezone"] == "America/New_York"

    # 5. Waybar, Mission Control Calendar, systemd units & fleet-checkin manifest all wired
    for wb_name in ("waybar.jsonc", "waybar-unified.jsonc"):
        wb = json.loads((LINUX_DIR / wb_name).read_text(encoding="utf-8"))
        assert "awnix-control-center --tab time" in wb["clock"]["on-click-right"]
        assert "&amp;" in wb["clock"]["tooltip-format"]
    mc_src = (LINUX_DIR / "awnix-mission-control-server").read_text(encoding="utf-8")
    assert 'if p == "/api/system/timezone":' in mc_src
    assert 'id="btnAutoTz"' in mc_src
    assert (LINUX_DIR / "awnix-timezone-sync.service").is_file()
    assert (LINUX_DIR / "awnix-timezone-sync.timer").is_file()
    fc_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix-timezone-sync.service"' in fc_src
    assert '"awnix-timezone-sync.timer"' in fc_src


def test_calendar_store_events_tasks_alarms_timers_chime_and_ics(tmp_path):
    from datetime import datetime, timezone as dt_tz
    cs = _load_script("awnix_cal_store_test", "awnix_calendar_store.py")
    store = cs.CalendarStore(db_path=tmp_path / "calendar.sqlite")

    # 1. Events + reminder fire + .ics export
    ev = store.create_event("Demo Dry Run", "2026-12-16", start_time="10:00", end_time="10:30", notes="Check HDMI", remind_min=10)
    assert ev["id"].startswith("ev_")
    assert len(store.list_events(date="2026-12-16")) == 1
    ics = store.export_ics()
    assert "BEGIN:VCALENDAR" in ics and "SUMMARY:Demo Dry Run" in ics and "DTSTART:20261216T100000" in ics

    fired_log: list[tuple[str, str]] = []
    dt_rem = datetime(2026, 12, 16, 9, 50, tzinfo=dt_tz.utc)
    fired = store.tick(now_dt=dt_rem, notify_fn=lambda t, b: fired_log.append((t, b)))
    assert any(a["kind"] == "event" and "Demo Dry Run" in a["title"] for a in fired)
    assert len(fired_log) == 1
    # Second tick does not double-fire
    assert store.tick(now_dt=dt_rem, notify_fn=lambda t, b: fired_log.append((t, b))) == []

    # 2. Tasks CRUD + toggle + clear completed
    t_low = store.create_task("Low task", priority="low")
    t_hi = store.create_task("Urgent fix", due_date="2026-12-16", priority="high")
    tasks = store.list_tasks()
    assert tasks[0]["id"] == t_hi["id"]
    toggled = store.toggle_task(t_low["id"])
    assert toggled and toggled["done"] is True
    assert store.clear_completed_tasks() == 1
    assert len(store.list_tasks()) == 1

    # 3. Alarms (one-shot fire + snooze + re-fire)
    alm = store.create_alarm("08:30", label="Wake up", days=[])
    assert alm["enabled"] is True
    dt_alm = datetime(2026, 12, 16, 8, 30, tzinfo=dt_tz.utc)
    f_alm = store.tick(now_dt=dt_alm, notify_fn=lambda t, b: fired_log.append((t, b)))
    assert any(a["kind"] == "alarm" and a["id"] == alm["id"] for a in f_alm)
    # One-shot auto-disabled after ringing
    assert store.list_alarms(dt_alm)[0]["enabled"] is False
    # Snooze re-enables and fires 5 min later
    snz = store.snooze_alarm(alm["id"], minutes=5, now_ts=dt_alm.timestamp())
    assert snz and snz["enabled"] is True and snz["snoozed"] is True
    f_snz = store.tick(now_ts=dt_alm.timestamp() + 305, notify_fn=lambda t, b: fired_log.append((t, b)))
    assert any(a["kind"] == "alarm" and a["id"] == alm["id"] for a in f_snz)

    # 4. Timers (create, pause, resume, +60s, expire & dismiss)
    t0 = 1797400000.0
    tmr = store.create_timer(120, label="Coffee", start=True, now_ts=t0)
    paused = store.control_timer(tmr["id"], "pause", now_ts=t0 + 30)
    assert paused and paused["state"] == "paused" and abs(paused["remaining_sec"] - 90.0) < 0.2
    added = store.control_timer(tmr["id"], "add", add_sec=60, now_ts=t0 + 40)
    assert added and added["state"] == "running" and abs(added["remaining_sec"] - 150.0) < 0.2
    f_tmr = store.tick(now_ts=t0 + 200, notify_fn=lambda t, b: fired_log.append((t, b)))
    assert any(a["kind"] == "timer" and a["id"] == tmr["id"] for a in f_tmr)
    assert store.dismiss_alert(tmr["id"]) == 1
    assert store.list_timers(now_ts=t0 + 201)[0]["state"] == "done"

    # 5. Synthesized chime WAV + UI & fleet manifest wiring
    wav_p = cs.ensure_chime_wav(tmp_path / "chime.wav")
    raw_wav = wav_p.read_bytes()
    assert raw_wav[:4] == b"RIFF" and raw_wav[8:12] == b"WAVE" and len(raw_wav) > 10000
    for tab_id in ("pane-cal", "pane-tasks", "pane-alarms", "pane-timers", "pane-tz"):
        assert tab_id in cs.CALENDAR_HTML
    assert (LINUX_DIR / "awnix-calendar.desktop").is_file()
    fc_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix_calendar_store.py"' in fc_src







