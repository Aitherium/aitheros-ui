"""Regression tests for awnix-gestures 3F Down minimize -> 3F Up restore & zero NameError."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from unittest import mock

GESTURES_PATH = Path(__file__).resolve().parent.parent / "awnix-gestures"


def _load_gestures():
    loader = importlib.machinery.SourceFileLoader("awnix_gestures_mod", str(GESTURES_PATH))
    spec = importlib.util.spec_from_loader("awnix_gestures_mod", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_3f_down_minimize_then_3f_up_restores_without_name_error():
    mod = _load_gestures()
    dispatches: list[tuple[str, str]] = []
    mod._LAST_MIN_TS = 0.0

    def fake_hypr_json(args):
        if args == ["activewindow"]:
            return {"address": "0xabc", "class": "firefox", "workspace": {"id": 1, "name": "1"}, "fullscreen": 0}
        if args == ["activeworkspace"]:
            return {"id": 1, "name": "1", "windows": 1}
        if args == ["clients"]:
            return [
                {"address": "0xabc", "class": "firefox", "workspace": {"id": -99, "name": "special:hotbar"}},
                {"address": "0xdef", "class": "kitty", "workspace": {"id": 1, "name": "1"}},
            ]
        return []

    with (
        mock.patch.object(mod, "_is_super_held", return_value=False),
        mock.patch.object(mod, "_is_mmo_hotbar_enabled", return_value=True),
        mock.patch.object(mod, "_cursor_pos", return_value=(800, 500)),
        mock.patch.object(mod, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(mod, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
        mock.patch.object(mod, "STAGE_PID", Path("/nonexistent/stage.pid")),
        mock.patch.object(mod, "STAGE_SOCK", Path("/nonexistent/stage.sock")),
    ):
        # 1. With mmo_hotbar enabled: 3F Swipe Down minimizes active window via hotbar and records _LAST_MIN_TS
        mod.trigger_swipe(3, 0.0, 140.0)
        assert mod._LAST_MIN_TS > 0.0
        assert any("awnix-mmo-hotbar" in arg and "send-active" in arg for _, arg in dispatches)

        # 2. Immediate 3F Swipe Up restores docked window even when another window is on workspace 1!
        dispatches.clear()
        mod.trigger_swipe(3, 0.0, -140.0)
        assert mod._LAST_MIN_TS == 0.0
        assert any("awnix-mmo-hotbar" in arg and "recall" in arg for _, arg in dispatches)

    # 3. With mmo_hotbar disabled (Zen/HomeOS default): 3F Down routes to special:minimized & 3F Up restores cleanly
    batches: list[list[str]] = []
    dispatches.clear()
    mod._LAST_MIN_TS = 0.0
    with (
        mock.patch.object(mod, "_is_super_held", return_value=False),
        mock.patch.object(mod, "_is_mmo_hotbar_enabled", return_value=False),
        mock.patch.object(mod, "_cursor_pos", return_value=(800, 500)),
        mock.patch.object(mod, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(mod, "_hypr_batch", side_effect=lambda cmds: batches.append(list(cmds))),
        mock.patch.object(mod, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
        mock.patch.object(mod, "STAGE_PID", Path("/nonexistent/stage.pid")),
        mock.patch.object(mod, "STAGE_SOCK", Path("/nonexistent/stage.sock")),
    ):
        mod.trigger_swipe(3, 0.0, 140.0)
        assert mod._LAST_MIN_TS > 0.0
        assert not any("send-active" in arg for _, arg in dispatches)
        batches.clear()
        mod.trigger_swipe(3, 0.0, -140.0)
        assert mod._LAST_MIN_TS == 0.0
        assert any("movetoworkspacesilent 1,address:0xabc" in c for b in batches for c in b)


def test_no_hardcoded_wzns_or_on_swipe_complete():
    src = GESTURES_PATH.read_text(encoding="utf-8")
    assert "on_swipe_complete" not in src
    assert "/home/wzns/" not in src


def test_3f_down_empty_or_ignored_focus_still_minimizes_real_window():
    mod = _load_gestures()
    dispatches: list[tuple[str, str]] = []
    mod._LAST_MIN_TS = 0.0

    def fake_hypr_json(args):
        if args == ["activewindow"]:
            return {}
        if args == ["activeworkspace"]:
            return {"id": 8, "name": "8", "windows": 2}
        if args == ["clients"]:
            return [
                {"address": "0x111", "class": "Desk", "workspace": {"id": 8, "name": "8"}, "pinned": True},
                {"address": "0x222", "class": "antigravity", "workspace": {"id": 8, "name": "8"}, "pinned": False, "fullscreen": 0},
            ]
        return []

    with (
        mock.patch.object(mod, "_is_super_held", return_value=False),
        mock.patch.object(mod, "_is_mmo_hotbar_enabled", return_value=True),
        mock.patch.object(mod, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(mod, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
        mock.patch.object(mod, "STAGE_PID", Path("/nonexistent/stage.pid")),
        mock.patch.object(mod, "STAGE_SOCK", Path("/nonexistent/stage.sock")),
    ):
        mod.trigger_swipe(3, 0.0, 160.0)
        assert ("focuswindow", "address:0x222") in dispatches
        assert any("awnix-mmo-hotbar" in arg and "send-active" in arg for _, arg in dispatches)

    # With mmo_hotbar disabled (default Zen/HomeOS): still focuses 0x222 and parks into special:minimized
    batches: list[list[str]] = []
    dispatches.clear()
    with (
        mock.patch.object(mod, "_is_super_held", return_value=False),
        mock.patch.object(mod, "_is_mmo_hotbar_enabled", return_value=False),
        mock.patch.object(mod, "_hypr_json", side_effect=fake_hypr_json),
        mock.patch.object(mod, "_hypr_batch", side_effect=lambda cmds: batches.append(list(cmds))),
        mock.patch.object(mod, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
        mock.patch.object(mod, "STAGE_PID", Path("/nonexistent/stage.pid")),
        mock.patch.object(mod, "STAGE_SOCK", Path("/nonexistent/stage.sock")),
    ):
        mod.trigger_swipe(3, 0.0, 160.0)
        assert ("focuswindow", "address:0x222") in dispatches
        assert any("movetoworkspacesilent special:minimized,address:0x222" in c for b in batches for c in b)
        assert not any("send-active" in arg for _, arg in dispatches)


def test_3f_horizontal_respects_native_swipe_without_double_jump():
    mod = _load_gestures()
    dispatches: list[tuple[str, str]] = []

    def fake_hypr_json_moved(args):
        if args == ["monitors"]:
            return [{"name": "eDP-1", "specialWorkspace": {"id": 0, "name": ""}}]
        if args == ["activeworkspace"]:
            return {"id": 9, "name": "9"}
        return []

    with (
        mock.patch.object(mod, "_is_super_held", return_value=False),
        mock.patch.object(mod, "SWIPE_NATIVE_SETTLE_S", 0.0),
        mock.patch.object(mod, "_hypr_json", side_effect=fake_hypr_json_moved),
        mock.patch.object(mod, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
    ):
        mod.trigger_swipe(3, 180.0, 0.0, ws_before=8)
        assert not any(cmd == "workspace" for cmd, _ in dispatches)

    # When Hyprland native swipe did NOT change workspace, fallback MUST dispatch workspace r+1
    def fake_hypr_json_stuck(args):
        if args == ["monitors"]:
            return [{"name": "eDP-1", "specialWorkspace": {"id": 0, "name": ""}}]
        if args == ["activeworkspace"]:
            return {"id": 8, "name": "8"}
        return []

    with (
        mock.patch.object(mod, "_is_super_held", return_value=False),
        mock.patch.object(mod, "SWIPE_NATIVE_SETTLE_S", 0.0),
        mock.patch.object(mod, "_hypr_json", side_effect=fake_hypr_json_stuck),
        mock.patch.object(mod, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))),
    ):
        mod.trigger_swipe(3, 180.0, 0.0, ws_before=8)
        assert ("workspace", "r+1") in dispatches


def test_gestures_prevents_orphan_libinput_children():
    src = GESTURES_PATH.read_text(encoding="utf-8")
    assert "preexec_fn=_set_pdeathsig_term" in src
    assert "signal.SIGTERM" in src
    assert "chrome-127.0.0.1__copilot_sidepanel.html-Default" in src


def test_hotbar_gtk_cairo_guard_and_direct_fallback_when_daemon_offline_or_hung():
    hotbar_path = GESTURES_PATH.parent / "awnix-mmo-hotbar"
    loader = importlib.machinery.SourceFileLoader("awnix_hotbar_fallback_mod", str(hotbar_path))
    spec = importlib.util.spec_from_loader("awnix_hotbar_fallback_mod", loader)
    assert spec is not None
    hb = importlib.util.module_from_spec(spec)
    loader.exec_module(hb)

    # 1. Renderer env guard pins Cairo + disables Vulkan (preserving explicit override)
    env: dict[str, str] = {}
    hb._configure_gtk_renderer_env(env)
    assert env["GDK_DISABLE"] == "vulkan"
    assert env["GSK_RENDERER"] == "cairo"
    custom = {"GSK_RENDERER": "gl"}
    hb._configure_gtk_renderer_env(custom)
    assert custom["GSK_RENDERER"] == "gl"

    # 2. Source never lies with {"ok": True} on IPC main-loop timeout
    src = hotbar_path.read_text(encoding="utf-8")
    assert 'res_box.get("res", {"ok": True})' not in src
    assert '"hung": True' in src

    # 3. Direct fallback works for send-active when daemon is offline (None) or hung
    hypr_calls: list[tuple[str, ...]] = []

    def fake_hyprctl(*args: str) -> str:
        hypr_calls.append(args)
        if args == ("activewindow", "-j"):
            return '{"address":"0xabc","class":"antigravity","title":"IDE","at":[10,40],"size":[1200,800],"workspace":{"id":8,"name":"8"}}'
        if args == ("monitors", "-j"):
            return '[{"name":"eDP-1","specialWorkspace":{"id":0,"name":""}}]'
        if args == ("activeworkspace", "-j"):
            return '{"id":8,"name":"8"}'
        if args == ("clients", "-j"):
            return '[{"address":"0xabc","class":"antigravity","title":"IDE","at":[10,40],"size":[1200,800],"workspace":{"id":-99,"name":"special:hotbar"},"floating":false,"mapped":true}]'
        return ""

    with (
        mock.patch.object(hb, "_send_ipc", return_value={"ok": False, "hung": True, "error": "hotbar main loop unresponsive"}),
        mock.patch.object(hb, "_recover_hung_hotbar") as rec_mock,
        mock.patch.object(hb, "_hyprctl", side_effect=fake_hyprctl),
        mock.patch.object(hb, "_fire_window_fx_direct"),
        mock.patch.object(hb, "_osd"),
    ):
        rc = hb.main(["awnix-mmo-hotbar", "send-active"])
        assert rc == 0
        rec_mock.assert_called_once()
        assert ("dispatch", "movetoworkspacesilent", "special:hotbar,address:0xabc") in hypr_calls

    hypr_calls.clear()
    with (
        mock.patch.object(hb, "_send_ipc", return_value=None),
        mock.patch.object(hb, "_hyprctl", side_effect=fake_hyprctl),
        mock.patch.object(hb, "_fire_window_fx_direct"),
        mock.patch.object(hb, "_osd"),
    ):
        rc = hb.main(["awnix-mmo-hotbar", "recall"])
        assert rc == 0
        assert any(c[0] == "--batch" and "movetoworkspacesilent 8,address:0xabc" in c[1] for c in hypr_calls)


def test_gtk4_overlay_daemons_disable_vulkan_syncobj_deadlock():
    linux_dir = GESTURES_PATH.parent
    env_conf = (linux_dir / "environment.d" / "60-awnix.conf").read_text(encoding="utf-8")
    assert "GDK_DISABLE=vulkan" in env_conf
    for name in ("awnix-mmo-hotbar", "awnix-shell-mode", "awnix-desktop-canvas", "awnix-palette", "awnix-radial", "awnix-desktop-scrubber"):
        txt = (linux_dir / name).read_text(encoding="utf-8")
        assert 'setdefault("GDK_DISABLE", "vulkan")' in txt, f"{name} missing GDK_DISABLE=vulkan guard"
        assert 'setdefault("GSK_RENDERER", "cairo")' in txt, f"{name} missing GSK_RENDERER=cairo guard"
    wfx = (linux_dir / "awnix-window-fx").read_text(encoding="utf-8")
    assert 'setdefault("GDK_DISABLE", "vulkan")' in wfx
    assert 'setdefault("GSK_RENDERER", "gl")' in wfx


def test_bare_3f_hold_does_not_accidentally_trigger_voice_dictate(monkeypatch):
    from unittest import mock

    g = _load_gestures()
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_is_mt_pinch_suppressed", lambda: False)
    with mock.patch.object(g, "hypr_dispatch") as m_disp, mock.patch.object(g, "_osd"):
        # Bare 3F touchpad rest must NOT trigger awnix-dictate toggle
        monkeypatch.setattr(g, "_is_super_held", lambda: False)
        g.trigger_hold(3, 1.19)
        assert not any("awnix-dictate" in str(c) for c in m_disp.call_args_list)

        # Explicit Super + 3F Hold still works intentionally
        monkeypatch.setattr(g, "_is_super_held", lambda: True)
        g.trigger_hold(3, 0.85)
        assert any("awnix-dictate" in str(c) for c in m_disp.call_args_list)


def test_super_3f_down_closes_targeted_user_window_and_respects_long_super_hold(tmp_path, monkeypatch):
    import os
    import time
    from unittest import mock

    g = _load_gestures()
    # 1. Super hold lasting 2.5s must NOT prematurely expire at 0.65s
    st = tmp_path / "awnix-super.state"
    st.write_text("1", encoding="utf-8")
    old_ts = time.time() - 2.5
    os.utime(st, (old_ts, old_ts))
    monkeypatch.setattr(g, "SUPER_STATE_FILE", st)
    monkeypatch.setattr(g, "_evdev_keys_held", lambda _codes: None)
    assert g._is_super_held() is True

    # Stale orphaned Super (>9s old) still self-clears to 0 safely
    stale_ts = time.time() - 9.5
    os.utime(st, (stale_ts, stale_ts))
    assert g._is_super_held() is False
    assert st.read_text(encoding="utf-8").strip() == "0"

    # 2. By default (super_3f_down_close=True, super_3f_down_double_swipe_close=True),
    #    1st Super + 3F Down ARMS the targeted user window; 2nd deliberate swipe within window CLOSES it.
    dispatches = []
    osd_msgs = []
    batches = []
    clock = [100.0]
    g._CLOSE_CONFIRM_GATE.reset()
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_osd", lambda msg, **_kw: osd_msgs.append(msg))
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_has_workspace_fullscreen", lambda: False)
    monkeypatch.setattr(g.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(
        g,
        "_resolve_active_user_window",
        lambda prefer_cursor=True: {"address": "0xfeedface", "class": "foot", "title": "Terminal"},
    )
    with mock.patch.object(g, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))):
        # 1st swipe arms only (no closewindow yet)
        g.trigger_swipe(3, 4.0, 120.0, super_held_override=True)
        assert not any(cmd in ("closewindow", "killactive") for cmd, _ in dispatches), dispatches
        assert g._CLOSE_CONFIRM_GATE.is_armed("0xfeedface", now=clock[0]) is True
        assert any("Swipe ↓ again to close" in m for m in osd_msgs), osd_msgs
        # Same-swipe bounce (< min_gap_s) is ignored
        clock[0] = 100.05
        g.trigger_swipe(3, 4.0, 120.0, super_held_override=True)
        assert not any(cmd in ("closewindow", "killactive") for cmd, _ in dispatches), dispatches
        # 2nd deliberate swipe within window confirms & closes
        clock[0] = 100.65
        g.trigger_swipe(3, 4.0, 120.0, super_held_override=True)
    assert ("closewindow", "address:0xfeedface") in dispatches, dispatches
    assert g._CLOSE_CONFIRM_GATE.is_armed() is False

    # 2a. Opt-out (super_3f_down_double_swipe_close=False) restores immediate single-swipe close
    dispatches.clear()
    g._CLOSE_CONFIRM_GATE.reset()
    monkeypatch.setattr(
        g,
        "load_config",
        lambda: {**g.DEFAULT_CONFIG, "super_3f_down_double_swipe_close": False},
    )
    with mock.patch.object(g, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))):
        g.trigger_swipe(3, 4.0, 120.0, super_held_override=True)
    assert ("closewindow", "address:0xfeedface") in dispatches, dispatches

    # 2b. Explicit opt-out (super_3f_down_close=False) disables closing on Super + 3F Down
    dispatches.clear()
    g._CLOSE_CONFIRM_GATE.reset()
    monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "super_3f_down_close": False})
    with mock.patch.object(g, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))):
        g.trigger_swipe(3, 4.0, 120.0, super_held_override=True)
    assert not any(cmd in ("closewindow", "killactive") for cmd, _ in dispatches), dispatches

    # 3. Bare 3F Down (without Super) must NEVER close windows
    dispatches.clear()
    monkeypatch.setattr(g, "_is_super_held", lambda: False)
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(g, "_hypr_json", lambda _args: [])
    with mock.patch.object(g, "hypr_dispatch", side_effect=lambda cmd, arg="": dispatches.append((cmd, arg))):
        g.trigger_swipe(3, 0.0, 120.0, super_held_override=False)
    assert not any(cmd in ("closewindow", "killactive") for cmd, _ in dispatches), dispatches


def test_swipe_down_closer_live_implode_cancel_handoff_and_zen_taskbar_protection(monkeypatch):
    g = _load_gestures()

    # 1. Zen taskbar (local-handoff / Aither taskbar) and Desk chrome are ALWAYS protected from close/gestures
    zen_taskbar = {
        "address": "0xbar",
        "class": "chrome-app.aitherium.com__api_auth_local-handoff-Default",
        "title": "Aither taskbar",
        "pinned": False,
        "workspace": {"id": 2, "name": "2"},
    }
    desk_shell = {
        "address": "0xshell",
        "class": "Desk",
        "title": "AitherOS — AI that runs on hardware you own",
        "initialTitle": "AitherOS — AI that runs on hardware you own",
        "pinned": False,
        "workspace": {"id": 2, "name": "2"},
    }
    aither_browser = {
        "address": "0xbrow",
        "class": "Desk",
        "title": "AgentVS SecBench — AitherBrowser",
        "initialTitle": "AitherBrowser",
        "floating": True,
        "at": [100, 80],
        "size": [1400, 900],
        "pinned": False,
        "workspace": {"id": 2, "name": "2"},
    }
    assert g._is_pinch_ignored_client(zen_taskbar) is True
    assert g._is_pinch_ignored_client(desk_shell) is True
    assert g._is_pinch_ignored_client(aither_browser) is False

    # SSO-launched web apps share the local-handoff Chrome app_id class but MUST remain
    # first-class manageable/stageable/minimizable apps (only Aither taskbar is protected).
    sso_fairies = {
        "address": "0xfair",
        "class": "chrome-app.aitherium.com__api_auth_local-handoff-Default",
        "title": "FAIRIES — Frontier Artificial Intelligence Research in Ethical Sciences",
        "pinned": False,
        "workspace": {"id": 2, "name": "2"},
    }
    assert g._is_pinch_ignored_client(sso_fairies) is False
    assert g._is_minimizable_client(sso_fairies) is True
    assert g._is_closable_client(sso_fairies) is True

    dispatches: list[tuple[str, str]] = []
    batches: list[list[str]] = []
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_osd", lambda _m: None)
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    monkeypatch.setattr(g, "_work_area", lambda: (8, 40, 1904, 1092))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(g.time, "sleep", lambda _s: None)
    monkeypatch.setattr(g, "_stage_ipc", lambda *_a, **_k: None)

    # Protected chrome is never closed even if passed directly
    assert g._close_target_user_window(target=zen_taskbar) is False
    assert g._close_target_user_window(target=desk_shell) is False
    assert not dispatches

    # 2. SwipeDownCloser: 1st deliberate pull ARMS (springs back at armed alpha, no close);
    #    2nd deliberate pull within window implodes & dispatches closewindow; pull-back cancels & restores.
    clock = [200.0]
    g._CLOSE_CONFIRM_GATE.reset()
    monkeypatch.setattr(g.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(g, "_resolve_active_user_window", lambda prefer_cursor=True: dict(aither_browser))
    monkeypatch.setattr(g, "_hypr_json", lambda args: [dict(aither_browser)] if args == ["clients"] else [])

    closer = g.SwipeDownCloser()
    closer.begin(ws_before=2)
    assert closer.update(4.0, 14.0, 14.0) is True
    assert closer.engaged is True
    # Pull back up before lifting -> cancels close and springs back cleanly!
    closer.update(4.0, 20.0, 6.0)
    closer.update(4.0, 8.0, -12.0)
    assert closer.end(cancelled=False) is True
    assert not dispatches
    assert any("alpha 1.00 lock" in c for c in batches[-1])

    # 1st deliberate downward pull -> ARMS 0xbrow (springs back at armed alpha, does NOT close yet!)
    batches.clear()
    dispatches.clear()
    monkeypatch.setattr(closer, "_schedule_still_open_recovery", lambda *_a, **_k: None)
    closer.begin(ws_before=2)
    assert closer.update(10.0, 16.0, 16.0) is True
    closer.last_apply = 0.0
    assert closer.update(14.0, 52.0, 18.0) is True
    assert closer.end(cancelled=False) is True
    assert not dispatches
    assert g._CLOSE_CONFIRM_GATE.is_armed("0xbrow", now=clock[0]) is True

    # 2nd deliberate downward pull within window -> implodes and dispatches closewindow address:0xbrow
    clock[0] = 200.80
    closer.begin(ws_before=2)
    assert closer.update(10.0, 16.0, 16.0) is True
    closer.last_apply = 0.0
    assert closer.update(14.0, 52.0, 18.0) is True
    assert closer.end(cancelled=False) is True
    assert ("closewindow", "address:0xbrow") in dispatches
    assert g._CLOSE_CONFIRM_GATE.is_armed() is False

    # 3. Seamless handoff when Super arrives 30ms late after SwipeDownMinimizer already engaged:
    #    1st drag arms 0xide; 2nd fast flick (even with slight diagonal wrist drift) confirms & closes 0xide!
    batches.clear()
    dispatches.clear()
    g._CLOSE_CONFIRM_GATE.reset()
    tiled_app = {
        "address": "0xide",
        "class": "antigravity",
        "title": "Antigravity",
        "floating": False,
        "at": [11, 40],
        "size": [1898, 1092],
        "pinned": False,
        "workspace": {"id": 2, "name": "2"},
    }
    monkeypatch.setattr(g, "_resolve_active_user_window", lambda prefer_cursor=True: dict(tiled_app))
    monkeypatch.setattr(g, "_hypr_json", lambda args: [dict(tiled_app)] if args == ["clients"] else [])
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(g, "_has_workspace_fullscreen", lambda: False)

    sm = g.SwipeDownMinimizer()
    sm.begin()
    assert sm.update(0.0, 18.0, 18.0) is True
    assert sm.engaged is True
    stolen = sm.steal_engaged_state()
    assert stolen is not None and stolen["addr"] == "0xide" and sm.engaged is False

    closer2 = g.SwipeDownCloser()
    monkeypatch.setattr(closer2, "_schedule_still_open_recovery", lambda *_a, **_k: None)
    assert closer2.adopt_from_minimizer(stolen, ws_before=2) is True
    closer2.last_apply = 0.0
    assert closer2.update(6.0, 48.0, 14.0) is True
    assert closer2.end(cancelled=False) is True
    assert not dispatches
    assert g._CLOSE_CONFIRM_GATE.is_armed("0xide", now=clock[0]) is True

    # 4. Forgiving Super+3F Down cone (slight diagonal wrist drift) confirms armed close instead of carrying/centering
    clock[0] = 201.40
    g.trigger_swipe(3, 24.0, 34.0, ws_before=2, super_held_override=True)
    assert ("closewindow", "address:0xide") in dispatches
    assert not any("snap center" in arg or cmd == "movetoworkspace" for cmd, arg in dispatches)

    # 5. Window switch + expiry + other-gesture disarm on CloseConfirmGate
    batches.clear()
    dispatches.clear()
    gate = g.CloseConfirmGate()
    a1, _ = gate.evaluate(tiled_app, now=300.0, schedule_timer=False)
    assert a1 == "arm" and gate.is_armed("0xide", now=300.1) is True
    # Switching target window disarms 0xide (restoring alpha 1.00) and arms 0xbrow instead of closing
    a2, _ = gate.evaluate(aither_browser, now=300.6, schedule_timer=False)
    assert a2 == "arm" and gate.is_armed("0xbrow", now=300.7) is True
    assert any("address:0xide alpha 1.00 lock" in cmd for b in batches for cmd in b)
    # Waiting past confirm window (2.5s) expires & re-arms instead of closing
    a3, _ = gate.evaluate(aither_browser, now=304.0, schedule_timer=False)
    assert a3 == "arm" and gate.is_armed("0xbrow", now=304.1) is True
    # 2nd swipe within window confirms close
    a4, _ = gate.evaluate(aither_browser, now=304.8, schedule_timer=False)
    assert a4 == "close" and gate.is_armed(now=304.9) is False

    # 5b. Non-close gestures (2F pinch zoom, 3F pinch resize) disarm _CLOSE_CONFIRM_GATE cleanly
    g._CLOSE_CONFIRM_GATE.reset()
    g._CLOSE_CONFIRM_GATE.evaluate(tiled_app, now=310.0, schedule_timer=False)
    assert g._CLOSE_CONFIRM_GATE.is_armed("0xide", now=310.1) is True
    g.PinchResizer().begin()
    assert g._CLOSE_CONFIRM_GATE.is_armed(now=310.2) is False
    g._CLOSE_CONFIRM_GATE.evaluate(tiled_app, now=311.0, schedule_timer=False)
    assert g._CLOSE_CONFIRM_GATE.is_armed("0xide", now=311.1) is True
    g.Pinch2FZoomer().begin(target=tiled_app)
    assert g._CLOSE_CONFIRM_GATE.is_armed(now=311.2) is False

    # 6. ws_before fallback recovers target when Hyprland native workspace_swipe drifted onto an empty workspace
    dispatches.clear()
    g._CLOSE_CONFIRM_GATE.reset()
    monkeypatch.setattr(g, "_resolve_active_user_window", lambda prefer_cursor=True: None)
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: [dict(tiled_app)] if args == ["clients"] else ({"id": 3, "name": "3"} if args == ["activeworkspace"] else []),
    )
    g.trigger_swipe(3, 120.0, 0.0, ws_before=2, super_held_override=True)
    assert ("movetoworkspace", "3,address:0xide") in dispatches


def test_3f_up_does_not_get_stolen_by_disabled_hotbar_or_other_ws_minimize(monkeypatch):
    g = _load_gestures()
    dispatches: list[tuple[str, str]] = []
    target_ws2 = {
        "address": "0xws2app",
        "class": "Tk",
        "title": "Utility",
        "workspace": {"id": 2, "name": "2"},
        "floating": True,
        "mapped": True,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
        "at": [18, 42],
        "size": [680, 740],
    }
    staged_ws2 = {
        "address": "0xstaged2",
        "class": "firefox",
        "title": "Docs",
        "workspace": {"id": -97, "name": "special:stage-2"},
        "floating": True,
        "mapped": True,
        "pinned": False,
    }
    monkeypatch.setattr(g, "load_config", lambda: dict(g.DEFAULT_CONFIG))
    monkeypatch.setattr(g, "_scrubber_is_visible", lambda: False)
    monkeypatch.setattr(g, "_is_mmo_hotbar_enabled", lambda: False)
    monkeypatch.setattr(g, "_cursor_pos", lambda: (900, 1185))  # bottom 64px while hotbar is OFF
    monkeypatch.setattr(g, "_resolve_active_user_window", lambda prefer_cursor=True: dict(target_ws2))
    monkeypatch.setattr(
        g,
        "_hypr_json",
        lambda args: (
            [{"focused": True, "width": 2560, "height": 1600, "scale": 1.33, "reserved": [0, 32, 0, 0]}]
            if args == ["monitors"]
            else (
                {"id": 2, "name": "2"}
                if args == ["activeworkspace"]
                else ([dict(target_ws2), dict(staged_ws2)] if args == ["clients"] else [])
            )
        ),
    )
    batches: list[list[str]] = []
    monkeypatch.setattr(g, "hypr_dispatch", lambda cmd, arg="": dispatches.append((cmd, arg)))
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(g, "_osd", lambda *_a, **_k: None)
    monkeypatch.setattr(g, "_touch_layout_self", lambda: None)
    # Simulate a recent minimize on Desktop 1 — must NOT hijack 3F Up on Desktop 2!
    g._LAST_MIN_TS = g.time.monotonic()
    g._LAST_MIN_WS = 1
    assert g._is_cursor_on_bottom_hotbar(1185) is False
    # Default 3F Up fullscreens the app under cursor (0xws2app) — never hijacked by disabled hotbar or WS1 minimize
    g.trigger_swipe(3, 5.0, -90.0, super_held_override=False)
    assert batches == [
        [
            "dispatch focuswindow address:0xws2app",
            "dispatch alterzorder top,address:0xws2app",
            "dispatch fullscreenstate 1 0",
        ]
    ], batches
    assert not any("awnix-mmo-hotbar" in arg for _, arg in dispatches), dispatches
    # Explicit opt-in swipe_3f_up='overview' opens Mission Overview cleanly (still never hijacked)
    dispatches.clear()
    monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "swipe_3f_up": "overview"})
    g.trigger_swipe(3, 5.0, -90.0, super_held_override=False)
    assert any(cmd == "exec" and "awnix-desktop-scrubber toggle" in arg for cmd, arg in dispatches), dispatches
    assert not any("awnix-mmo-hotbar" in arg for _, arg in dispatches), dispatches
    # Explicit opt-in swipe_3f_up='fullscreen-isolate' isolates 0xws2app cleanly (still never hijacked)
    dispatches.clear()
    monkeypatch.setattr(g, "load_config", lambda: {**g.DEFAULT_CONFIG, "swipe_3f_up": "fullscreen-isolate"})
    g.trigger_swipe(3, 5.0, -90.0, super_held_override=False)
    assert any(cmd == "exec" and "fullscreen-isolate 0xws2app" in arg for cmd, arg in dispatches), dispatches
    assert not any("awnix-mmo-hotbar" in arg for _, arg in dispatches), dispatches


def test_close_recovery_retries_focused_close_before_restoring_and_respects_modals(monkeypatch):
    g = _load_gestures()
    batches: list[list[str]] = []
    restored: list[str] = []
    monkeypatch.setattr(g.time, "sleep", lambda _s: None)
    monkeypatch.setattr(g, "_hypr_batch", lambda cmds: batches.append(list(cmds)))

    # Case 1: Stubborn XWayland window closes on focused closewindow retry (no geometry restore!)
    stubborn = {
        "address": "0xstubborn",
        "class": "com.aitherium.AwnixMediaViewer",
        "title": "Capture Studio",
        "workspace": {"id": 1, "name": "1"},
        "mapped": True,
    }
    calls = {"n": 0}

    def _clients_then_gone(args):
        if args != ["clients"]:
            return []
        calls["n"] += 1
        return [dict(stubborn)] if calls["n"] == 1 else []

    monkeypatch.setattr(g, "_hypr_json", _clients_then_gone)

    class _SyncThread:
        def __init__(self, target=None, daemon=True):
            self._target = target

        def start(self):
            if self._target:
                self._target()

    monkeypatch.setattr(g.threading, "Thread", _SyncThread)
    closer = g.SwipeDownCloser()
    monkeypatch.setattr(closer, "_restore_window", lambda addr, *_a, **_k: restored.append(addr))
    closer._schedule_still_open_recovery("0xstubborn", (240, 42, 1666, 1146), True, False)
    assert any("dispatch closewindow address:0xstubborn" in b for b in batches), batches
    assert not restored, f"Closed window should not restore geometry: {restored}"

    # Case 2: Open modal ("Save unsaved changes?") on same WS -> NO retry close, immediately restores geometry
    batches.clear()
    restored.clear()
    modal = {
        "address": "0xmodal",
        "class": "xdg-desktop-portal-gtk",
        "title": "Confirm",
        "workspace": {"id": 1, "name": "1"},
        "mapped": True,
    }
    monkeypatch.setattr(g, "_hypr_json", lambda args: [dict(stubborn), dict(modal)] if args == ["clients"] else [])
    closer._schedule_still_open_recovery("0xstubborn", (240, 42, 1666, 1146), True, False)
    assert not batches, f"Must not retry close while a modal is open: {batches}"
    assert restored == ["0xstubborn"]


def test_layout_mode_fullscreen_isolate_uses_two_phase_on_floating_and_verifies(monkeypatch):
    lm_path = GESTURES_PATH.parent / "awnix-layout-mode"
    loader = importlib.machinery.SourceFileLoader("awnix_layout_isolate_mod", str(lm_path))
    spec = importlib.util.spec_from_loader("awnix_layout_isolate_mod", loader)
    assert spec is not None and spec.loader is not None
    lm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lm)

    floating_win = {
        "address": "0xfloat1",
        "class": "antigravity",
        "title": "Antigravity",
        "workspace": {"id": 3, "name": "3"},
        "floating": True,
        "mapped": True,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
    }
    batches: list[list[str]] = []
    client_queries = {"n": 0}

    def _fake_json(cmd):
        if cmd == ["activewindow"]:
            return dict(floating_win)
        if cmd == ["activeworkspace"]:
            return {"id": 3, "name": "3"}
        if cmd == ["workspaces"]:
            return [{"id": 3, "windows": 1}]
        if cmd == ["clients"]:
            client_queries["n"] += 1
            # First read: initial floating state; post-check read: simulate dropped fullscreen so retry fires!
            return [dict(floating_win)]
        return []

    monkeypatch.setattr(lm, "hypr_json", _fake_json)
    monkeypatch.setattr(lm, "hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(lm, "_touch_self", lambda: None)
    monkeypatch.setattr(lm, "_osd", lambda *_a, **_k: None)
    monkeypatch.setattr(lm.time, "sleep", lambda _s: None)

    plan = lm.apply_fullscreen_isolate(target_addr="0xfloat1")
    assert plan["action"] == "fullscreen_isolate"
    assert len(batches) == 3, f"Expected Phase1 settiled + Phase2 fullscreenstate + verify retry, got {batches}"
    assert "dispatch settiled address:0xfloat1" in batches[0]
    assert not any("fullscreen" in c for c in batches[0]), f"settiled & fullscreen must be split: {batches[0]}"
    assert "dispatch fullscreenstate 1 0" in batches[1]
    assert "dispatch fullscreenstate 1 0" in batches[2]


def test_stage_park_explicit_addr_targets_own_ws_and_is_idempotent(monkeypatch):
    st_path = GESTURES_PATH.parent / "awnix-stage"
    loader = importlib.machinery.SourceFileLoader("awnix_stage_park_mod", str(st_path))
    spec = importlib.util.spec_from_loader("awnix_stage_park_mod", loader)
    assert spec is not None and spec.loader is not None
    st = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(st)

    tk_ws2 = {
        "address": "0xtk2",
        "class": "Tk",
        "title": "Secret",
        "workspace": {"id": 2, "name": "2"},
        "floating": True,
        "mapped": True,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
    }
    hud_ws1 = {
        "address": "0xhud1",
        "class": "chrome-127.0.0.1__-Default",
        "title": "HUD",
        "workspace": {"id": 1, "name": "1"},
        "floating": True,
        "mapped": True,
        "pinned": False,
        "fullscreen": 0,
        "fullscreenClient": 0,
    }
    batches: list[list[str]] = []
    thumbs: list[str] = []
    monkeypatch.setattr(st, "hypr_batch", lambda cmds: batches.append(list(cmds)))
    monkeypatch.setattr(st, "capture_window_thumbnail", lambda w: thumbs.append(str(w["address"])))
    monkeypatch.setattr(st, "_touch_self", lambda: None)
    monkeypatch.setattr(st, "_save_manifest", lambda _c: None)
    monkeypatch.setattr(st, "_notify_waybar_strip", lambda: None)
    monkeypatch.setattr(st, "_osd", lambda *_a, **_k: None)
    if st._awnix_wm is not None:
        monkeypatch.setattr(st._awnix_wm, "record_minimized_home", lambda *_a, **_k: None)

    # Active WS already shifted to 1 mid-animation, but explicit addr=0xtk2 lives on WS 2 -> park 0xtk2 into stage-2!
    monkeypatch.setattr(
        st,
        "hypr_json",
        lambda cmd: {"id": 1, "name": "1"} if cmd == ["activeworkspace"] else [dict(tk_ws2), dict(hud_ws1)],
    )
    res = st.park_active_window("0xtk2")
    assert res["ok"] is True and res["parked"] == "0xtk2" and res["workspace"] == 2
    assert any("movetoworkspacesilent special:stage-2,address:0xtk2" in c for b in batches for c in b), batches
    assert not any("0xhud1" in c for b in batches for c in b), "Must NEVER park unrelated WS 1 window"
    assert not thumbs, "Must NOT screenshot WS 1 when parking a WS 2 window"

    # Second call after 0xtk2 is already in special:stage-2 -> idempotent no-op (never falls back to 0xhud1!)
    batches.clear()
    tk_parked = dict(tk_ws2, workspace={"id": -97, "name": "special:stage-2"})
    monkeypatch.setattr(
        st,
        "hypr_json",
        lambda cmd: {"id": 1, "name": "1"} if cmd == ["activeworkspace"] else [tk_parked, dict(hud_ws1)],
    )
    res2 = st.park_active_window("0xtk2")
    assert res2["ok"] is True and res2.get("already_parked") is True and res2["workspace"] == 2
    assert not batches, f"Already-parked window must not dispatch or park another app: {batches}"
