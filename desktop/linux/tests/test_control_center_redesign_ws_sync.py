"""Tests for Mission Control flat dark-neutral redesign, window controls, and bidirectional workspace sync."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _source_without_workspace_preset_defaults(src: str) -> str:
    """Exclude _load_workspace_record/_save_workspace_record JSON defaults tested by test_tenant_branding.py."""
    lines = src.splitlines(True)
    out = []
    skip = False
    for ln in lines:
        if ln.startswith(("def _load_workspace_record(", "def _save_workspace_record(")):
            skip = True
        elif skip and ln and not ln[0].isspace() and not ln.startswith("\n"):
            skip = False
        if not skip:
            out.append(ln)
    return "".join(out)


def test_mission_control_zero_neon_zero_native_modals_zero_raw_hyprctl():
    src = (LINUX_DIR / "awnix-mission-control-server").read_text(encoding="utf-8")
    assert "hyprctl" not in src
    assert not re.search(r"\b(?:window\.)?(?:prompt|confirm)\s*\(", src)

    ui_src = _source_without_workspace_preset_defaults(src)
    assert "#00E5FF" not in ui_src and "#00e5ff" not in ui_src
    assert "#8B5CF6" not in ui_src and "#8b5cf6" not in ui_src
    assert "radial-gradient" not in ui_src
    assert "0,229,255" not in ui_src
    assert "139,92,246" not in ui_src


def test_mission_control_rendered_pages_have_controls_modal_and_workspace_pill():
    mc = _load("mc_redesign_test", "awnix-mission-control-server")
    home_html = mc._render_mc_html_page()
    for token in (
        'id="btn-win-min"',
        'id="btn-win-max"',
        'id="btn-win-close"',
        'id="awnix-modal"',
        'id="ws-pill"',
        'id="btn-ws-sync"',
        'id="btn-ws-open"',
        "/api/workspace/status",
        "/api/workspace/select",
        "/api/workspace/sync",
        "showConfirmModal",
        "showInputModal",
        "#111214",
        "#16181c",
    ):
        assert token in home_html, f"missing {token} in Mission Control HTML"
    assert "radial-gradient" not in home_html
    assert "#00E5FF" not in home_html and "#8B5CF6" not in home_html

    exp_html = mc._render_mc_modal_page(mc.EXPEDITIONS_HTML)
    assert 'id="awnix-modal"' in exp_html and "showConfirmModal" in exp_html and "confirm(" not in exp_html

    kd_html = mc._render_mc_modal_page(mc.KIDS_DRAW_HTML)
    assert 'id="awnix-modal"' in kd_html and "showInputModal" in kd_html and "window.prompt(" not in kd_html


def test_mission_control_win_controls_and_broken_pipe_guard():
    mc = _load("mc_winctl_test", "awnix-mission-control-server")
    calls = []

    class _FakeWM:
        @staticmethod
        def hypr_json(cmd):
            if cmd == ["activewindow"]:
                return {"address": "0xabc", "at": [100, 100], "floating": True, "class": "mission-control", "title": "Aither Command Center"}
            return [{"address": "0xabc", "at": [100, 100], "floating": True, "class": "mission-control", "title": "Aither Command Center"}]

        @staticmethod
        def hypr_socket(cmd, timeout=0.5):
            return "120, 140"

        @staticmethod
        def hypr_dispatch(action, arg):
            calls.append((action, arg))

        @staticmethod
        def is_special_workspace(_w):
            return False

        @staticmethod
        def classify_window(_w):
            return {"manageable": True}

    with mock.patch.object(mc, "_awnix_wm", _FakeWM), mock.patch.object(mc, "_win_ctl", None):
        for ep in ("/api/win/minimize", "/api/win/fullscreen", "/api/win/drag_start", "/api/win/drag_move", "/api/win/close"):
            code, res = mc._mc_handle_win_control(ep)
            assert code == 200 and res.get("ok") is True

    dispatched = [a for a, _ in calls]
    assert "movetoworkspacesilent" in dispatched
    assert "fullscreen" in dispatched
    assert "movewindowpixel" in dispatched
    assert "closewindow" in dispatched

    class _BrokenHandler:
        command = "GET"
        wfile = mock.Mock()
        wfile.write.side_effect = BrokenPipeError("client gone")
        send_response = mock.Mock()
        send_header = mock.Mock()
        end_headers = mock.Mock()

    with mock.patch.object(mc, "_win_ctl", None):
        mc._mc_send_bytes_safe(_BrokenHandler(), 200, b"{}", "application/json")


def test_mission_control_workspace_sync_honest_states(tmp_path: Path):
    mc = _load("mc_ws_test", "awnix-mission-control-server")
    st_unauth = mc._mc_workspace_state(home=tmp_path)
    assert st_unauth["status"] == "unauthenticated"
    assert st_unauth["active_workspace"]["slug"] == "local"
    assert st_unauth["authenticated"] is False

    code, res = mc._mc_workspace_select({"workspace_id": "tnt_acme", "slug": "acme", "label": "Acme"}, home=tmp_path)
    assert code == 200
    a = json.loads((tmp_path / ".aither" / "workspace.json").read_text(encoding="utf-8"))
    b = json.loads((tmp_path / ".config" / "awnix" / "workspace.json").read_text(encoding="utf-8"))
    assert a["slug"] == "acme" and b["slug"] == "acme"
    # Without auth token, state must honestly report unauthenticated (never fake online)
    assert res["status"] == "unauthenticated"

    sync_res = mc._mc_workspace_sync_now(home=tmp_path)
    assert sync_res["status"] == "unauthenticated"
    assert sync_res["authenticated"] is False
    assert sync_res["error"] is None

    # With auth token present and standalone local selected, state reports local-only
    auth_dir = tmp_path / ".aither"
    auth_dir.mkdir(parents=True, exist_ok=True)
    (auth_dir / "auth.json").write_text(json.dumps({"access_token": "tok_test", "email": "dev@example.com"}), encoding="utf-8")
    code_loc, res_loc = mc._mc_workspace_select({"workspace_id": "local"}, home=tmp_path)
    assert code_loc == 200
    assert res_loc["status"] == "local-only"
    assert res_loc["active_workspace"]["slug"] == "local"


def test_control_center_workspace_sync_bidirectional(tmp_path: Path):
    cc = _load("cc_ws_test", "awnix-control-center")
    st0 = cc.get_workspace_sync_state(home=tmp_path)
    assert st0["status"] == "unauthenticated"
    assert st0["authenticated"] is False

    st1 = cc.switch_workspace("tnt_acme", home=tmp_path, label="Acme", slug="acme")
    assert st1["status"] == "unauthenticated"
    assert json.loads((tmp_path / ".aither" / "workspace.json").read_text(encoding="utf-8"))["slug"] == "acme"
    assert json.loads((tmp_path / ".config" / "awnix" / "workspace.json").read_text(encoding="utf-8"))["slug"] == "acme"

    st2 = cc.sync_workspace_now(home=tmp_path)
    assert st2["status"] == "unauthenticated"
    assert st2["error"] is None

    (tmp_path / ".aither" / "auth.json").write_text(json.dumps({"access_token": "tok_test", "email": "dev@example.com"}), encoding="utf-8")
    st3 = cc.switch_workspace("local", home=tmp_path)
    assert st3["status"] == "local-only"
    assert json.loads((tmp_path / ".aither" / "workspace.json").read_text(encoding="utf-8"))["standalone"] is True


def test_console_ui_win_controls_and_zero_raw_hyprctl():
    src = (LINUX_DIR / "awnix-console-ui").read_text(encoding="utf-8")
    assert "hyprctl" not in src
    assert "BrokenPipeError" in src
    assert "ConnectionResetError" in src

    con = _load("console_ui_test", "awnix-console-ui")
    html = con._render_console_html()
    for token in ('id="btn-win-min"', 'id="btn-win-max"', 'id="btn-win-close"', 'id="awnix-modal"', "/api/win/close", "/api/win/minimize", "/api/win/fullscreen"):
        assert token in html


def test_mission_control_post_and_options_csrf_guard():
    import http.client
    import threading

    mc = _load("mc_csrf_test", "awnix-mission-control-server")
    srv = mc.ThreadingHTTPServer(("127.0.0.1", 0), mc.MCHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        with mock.patch.object(mc, "_mc_handle_win_control", return_value=(200, {"ok": True})) as win_mock:
            bad_headers_list = [
                {"Origin": "https://evil.example"},
                {"Origin": "http://127.0.0.1.evil.com"},
                {"Origin": "http://127.0.0.1:9446@evil.com"},
                {"Origin": "http://localhost.evil.com"},
                {"Origin": "null"},
                {"Sec-Fetch-Site": "cross-site"},
            ]
            for extra in bad_headers_list:
                for path in ("/api/win/close", "/api/action"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("POST", path, body=b"{}", headers={"Host": f"127.0.0.1:{port}", "Content-Type": "application/json", **extra})
                    resp = conn.getresponse()
                    resp.read()
                    assert resp.status == 403, f"Expected 403 for {extra} on POST {path}, got {resp.status}"
                    if "Origin" in extra:
                        assert resp.getheader("Access-Control-Allow-Origin") != extra["Origin"]
                    conn.close()

            assert win_mock.call_count == 0

            for extra in bad_headers_list:
                for path in ("/api/win/close", "/api/stack/work"):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("OPTIONS", path, headers={"Host": f"127.0.0.1:{port}", **extra})
                    resp = conn.getresponse()
                    resp.read()
                    assert resp.status == 403, f"Expected 403 for {extra} on OPTIONS {path}, got {resp.status}"
                    assert resp.getheader("Access-Control-Allow-Origin") is None
                    conn.close()

            # Same-origin loopback POST passes
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(
                "POST",
                "/api/win/close",
                body=b"{}",
                headers={
                    "Host": f"127.0.0.1:{port}",
                    "Origin": f"http://127.0.0.1:{port}",
                    "Sec-Fetch-Site": "same-origin",
                    "Authorization": f"Bearer {mc.SESSION_TOKEN}",
                    "Content-Type": "application/json",
                },
            )
            resp = conn.getresponse()
            resp.read()
            assert resp.status == 200
            conn.close()

            # Origin-less local POST passes
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(
                "POST",
                "/api/win/minimize",
                body=b"{}",
                headers={
                    "Host": f"127.0.0.1:{port}",
                    "Authorization": f"Bearer {mc.SESSION_TOKEN}",
                    "Content-Type": "application/json",
                },
            )
            resp = conn.getresponse()
            resp.read()
            assert resp.status == 200
            conn.close()
            assert win_mock.call_count == 2

            # Trusted OPTIONS /api/stack/work reflects trusted origin
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("OPTIONS", "/api/stack/work", headers={"Host": f"127.0.0.1:{port}", "Origin": f"http://127.0.0.1:{port}"})
            resp = conn.getresponse()
            resp.read()
            assert resp.status == 204
            assert resp.getheader("Access-Control-Allow-Origin") == f"http://127.0.0.1:{port}"
            conn.close()
    finally:
        srv.shutdown()
        srv.server_close()

