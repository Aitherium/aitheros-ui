"""Unit tests for /api/copilot-session SameSite nonce gate and right-rail auto-minimize."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path
import sys

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


mc = _load("awnix_mc_server_test", LINUX_DIR / "awnix-mission-control-server")
sm = _load("awnix_shell_mode_test", LINUX_DIR / "awnix-shell-mode")


def _write_auth(tmp_path: Path) -> Path:
    p = tmp_path / "auth.json"
    p.write_text(
        json.dumps(
            {
                "version": 1,
                "active_profile": "api.aitherium.com",
                "profiles": {
                    "api.aitherium.com": {
                        "access_token": "tok_test_device_flow_123",
                        "expires_at": "2027-01-04T21:45:23+00:00",
                        "user": {"id": "david", "display_name": "David"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    return p


def test_copilot_session_blocks_unauthenticated_and_cross_site(tmp_path: Path):
    af = _write_auth(tmp_path)
    nonce = "secret-nonce-abc"

    # 1) Plain curl (no Sec-Fetch-Site, no cookie) -> token MUST be None
    res_curl = mc._copilot_session_response({"Host": "127.0.0.1:9446"}, expected_nonce=nonce, auth_path=af)
    assert res_curl == {"authenticated": True, "token": None}

    # 2) Cross-site fetch even with cookie -> token MUST be None
    res_cross = mc._copilot_session_response(
        {
            "Host": "127.0.0.1:9446",
            "Sec-Fetch-Site": "cross-site",
            "Cookie": f"awnix_copilot_nonce={nonce}",
        },
        expected_nonce=nonce,
        auth_path=af,
    )
    assert res_cross["token"] is None

    # 3) Wrong nonce -> token MUST be None
    res_bad = mc._copilot_session_response(
        {
            "Host": "127.0.0.1:9446",
            "Sec-Fetch-Site": "same-origin",
            "Cookie": "awnix_copilot_nonce=wrong",
        },
        expected_nonce=nonce,
        auth_path=af,
    )
    assert res_bad["token"] is None

    # 4) Wrong Host header -> token MUST be None
    res_host = mc._copilot_session_response(
        {
            "Host": "evil.example:9446",
            "Sec-Fetch-Site": "same-origin",
            "Cookie": f"awnix_copilot_nonce={nonce}",
        },
        expected_nonce=nonce,
        auth_path=af,
    )
    assert res_host["token"] is None


def test_copilot_session_allows_verified_same_origin_with_nonce(tmp_path: Path):
    af = _write_auth(tmp_path)
    nonce = "secret-nonce-abc"
    res = mc._copilot_session_response(
        {
            "Host": "127.0.0.1:9446",
            "Sec-Fetch-Site": "same-origin",
            "Cookie": f"other=1; awnix_copilot_nonce={nonce}",
        },
        expected_nonce=nonce,
        auth_path=af,
    )
    assert res["authenticated"] is True
    assert res["token"] == "tok_test_device_flow_123"
    assert res["user"]["display_name"] == "David"
    assert res["expires_at"] == "2027-01-04T21:45:23+00:00"


def test_right_rail_autohide_state_machine():
    # Grace period (< 1.5s): never hide
    hide, ticks, entered = sm._evaluate_right_rail_autohide(
        pinned=False,
        visible=True,
        cursor_x=400,
        mon_x=0,
        mon_w=1920,
        panel_w=416,
        active_cls="chromium-browser",
        elapsed_s=0.8,
        outside_ticks=0,
        entered_once=False,
    )
    assert hide is False and ticks == 0

    # Cursor inside right rail -> never hide, marks entered_once=True
    hide, ticks, entered = sm._evaluate_right_rail_autohide(
        pinned=False,
        visible=True,
        cursor_x=1700,
        mon_x=0,
        mon_w=1920,
        panel_w=416,
        active_cls="chromium-browser",
        elapsed_s=5.0,
        outside_ticks=1,
        entered_once=False,
    )
    assert hide is False and ticks == 0 and entered is True

    # Focus moved to non-copilot window after >= 1.5s -> hides immediately
    hide, ticks, _ = sm._evaluate_right_rail_autohide(
        pinned=False,
        visible=True,
        cursor_x=500,
        mon_x=0,
        mon_w=1920,
        panel_w=416,
        active_cls="chromium-browser",
        elapsed_s=2.0,
        outside_ticks=0,
        entered_once=False,
    )
    assert hide is True

    # Copilot still focused, cursor outside for 2 ticks (>= 360ms) after >= 1.5s -> hides
    hide1, ticks1, _ = sm._evaluate_right_rail_autohide(
        pinned=False,
        visible=True,
        cursor_x=500,
        mon_x=0,
        mon_w=1920,
        panel_w=416,
        active_cls="chrome-127.0.0.1__copilot_sidepanel.html-Default",
        elapsed_s=2.0,
        outside_ticks=0,
        entered_once=True,
    )
    assert hide1 is False and ticks1 == 1
    hide2, ticks2, _ = sm._evaluate_right_rail_autohide(
        pinned=False,
        visible=True,
        cursor_x=500,
        mon_x=0,
        mon_w=1920,
        panel_w=416,
        active_cls="chrome-127.0.0.1__copilot_sidepanel.html-Default",
        elapsed_s=2.2,
        outside_ticks=ticks1,
        entered_once=True,
    )
    assert hide2 is True

    # Pinned -> never hides
    hide_pin, _, _ = sm._evaluate_right_rail_autohide(
        pinned=True,
        visible=True,
        cursor_x=100,
        mon_x=0,
        mon_w=1920,
        panel_w=416,
        active_cls="chromium-browser",
        elapsed_s=10.0,
        outside_ticks=5,
        entered_once=True,
    )
    assert hide_pin is False


def test_awconnect_shares_primary_chromium_profile_for_http_sidepanel(monkeypatch):
    # Default local HTTP sidepanel MUST share ~/.config/chromium (never isolate cookies/logins)
    assert sm._needs_isolated_awconnect_profile("http://127.0.0.1:9446/copilot/sidepanel.html") is False
    cmd = sm._chromium_base_cmd(for_awconnect=True)
    assert not any(arg.startswith("--user-data-dir=") for arg in cmd)
    assert "--force-dark-mode" in cmd

    # Legacy chrome-extension:// URL still isolates only when main Chromium lacks --load-extension
    monkeypatch.setattr(sm, "_chromium_has_awconnect", lambda: False)
    assert sm._needs_isolated_awconnect_profile("chrome-extension://hlmfknhcfhjjngckfpacgleffckpmphe/sidepanel.html") is True
    monkeypatch.setattr(sm, "_chromium_has_awconnect", lambda: True)
    assert sm._needs_isolated_awconnect_profile("chrome-extension://hlmfknhcfhjjngckfpacgleffckpmphe/sidepanel.html") is False


def test_copilot_session_returns_local_tokens_only_on_same_origin_and_wires_desk_sso_shim(tmp_path: Path):
    af = _write_auth(tmp_path)
    (tmp_path / "daemon-token").write_text("dtok_local_123\n", encoding="utf-8")
    (tmp_path / "harness_token").write_text("htok_local_456\n", encoding="utf-8")
    nonce = "secret-nonce-xyz"

    # Unverified request MUST NOT leak local tokens
    unauth = mc._copilot_session_response({"Host": "127.0.0.1:9446"}, expected_nonce=nonce, auth_path=af)
    assert unauth == {"authenticated": True, "token": None}
    assert "adk_token" not in unauth
    assert "harness_token" not in unauth

    # Verified same-origin + nonce gets bearer + local adk/harness tokens
    ok = mc._copilot_session_response(
        {
            "Host": "127.0.0.1:9446",
            "Sec-Fetch-Site": "same-origin",
            "Cookie": f"awnix_copilot_nonce={nonce}",
        },
        expected_nonce=nonce,
        auth_path=af,
    )
    assert ok["token"] == "tok_test_device_flow_123"
    assert ok["adk_token"] == "dtok_local_123"
    assert ok["harness_token"] == "htok_local_456"

    # Injected HTML shim exposes chrome.identity.aitherDeskSession and hydrates awc_auth / awc_adk_token
    html_out = mc._inject_copilot_chrome_shim(b"<html><head><title>x</title></head><body></body></html>").decode("utf-8")
    assert "aitherDeskSession" in html_out
    assert "/api/copilot-session" in html_out
    assert "awc_adk_token" in html_out
    assert "awc_auth" in html_out
    assert 'launchWebAuthFlow: function(){ return Promise.reject(new Error("standalone-app")); }' not in html_out
