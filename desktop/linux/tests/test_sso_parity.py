"""Cross-OS Aitherium SSO parity tests for Onyx Zero / Linux (D:\\aitheros-ui)."""
from __future__ import annotations

import http.server
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import threading

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_sso  # noqa: E402


def test_expected_tenant_and_fail_closed_multi_profile_selection():
    assert awnix_sso.expected_tenant_for_url("https://app.aitherium.com/workspace/settings") == ""
    assert awnix_sso.expected_tenant_for_url("https://aitherium.com/os") == ""
    assert awnix_sso.expected_tenant_for_url("https://garg.aitherium.com/decisions") == "garg"
    assert awnix_sso.is_aitherium_login_url("https://app.aitherium.com/login?returnUrl=%2Fdecisions") is True
    assert awnix_sso.is_aitherium_login_url("https://idp.aitherium.com/oidc/authorize?client_id=veil") is True
    assert awnix_sso.is_aitherium_login_url("https://app.aitherium.com/workspace/settings") is False

    now = 1_800_000_000.0
    auth_doc = {
        "active_profile": "stale-expired",
        "profiles": {
            "local": {
                "endpoint": "http://127.0.0.1:8362",
                "access_token": "local_loopback_key_must_skip",
                "user": {"username": "root", "display_name": "root"},
            },
            "stale-expired": {
                "endpoint": "https://api.aitherium.com",
                "access_token": "tok_expired",
                "expires_at": "2020-01-01T00:00:00Z",
            },
            "foreign": {
                "endpoint": "https://evil.example",
                "access_token": "tok_foreign",
                "expires_at": "2030-01-01T00:00:00Z",
            },
            "portal": {
                "endpoint": "https://idp.aitherium.com",
                "access_token": "tok_platform_good",
                "expires_at": "2030-01-01T00:00:00Z",
                "tenant_id": "tnt_aitherium",
                "user": {"username": "david", "display_name": "David"},
            },
            "api.aitherium.com::garg": {
                "endpoint": "https://api.aitherium.com",
                "access_token": "tok_garg_good",
                "expires_at": "2030-01-01T00:00:00Z",
                "tenant_slug": "garg",
                "user": {"username": "jason", "display_name": "Jason"},
            },
        },
    }
    raw = json.dumps(auth_doc)

    # Platform lookup skips local, expired, and foreign; returns platform token first
    plat = awnix_sso.pick_auth_store_tokens(raw, now_s=now)
    assert [p["token"] for p in plat] == ["tok_platform_good", "tok_garg_good"]

    # Tenant lookup for `garg` is fail-closed: ONLY returns garg's token, never platform
    garg = awnix_sso.pick_auth_store_tokens(raw, now_s=now, expected_tenant="garg")
    assert [p["token"] for p in garg] == ["tok_garg_good"]

    # Unknown tenant returns [] (fail closed — never cross-tenant!)
    acme = awnix_sso.pick_auth_store_tokens(raw, now_s=now, expected_tenant="acme")
    assert acme == []

    # userLabel resolution skips `local` and `root`
    assert awnix_sso.resolve_auth_user_label(auth_doc) == "David"


def test_mint_external_handoff_url_platform_and_tenant_scoping(tmp_path: Path):
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
            if self.headers.get("Authorization") == "Bearer tok_stale":
                self.send_response(401)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ticket": "tkt_awnix_987654"}).encode("utf-8"))

        def log_message(self, *_args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        auth_file = tmp_path / "auth.json"
        auth_file.write_text(
            json.dumps({
                "active_profile": "stale",
                "profiles": {
                    "stale": {
                        "endpoint": "https://api.aitherium.com",
                        "access_token": "tok_stale",
                        "expires_at": "2030-01-01T00:00:00Z",
                    },
                    "portal": {
                        "endpoint": "https://idp.aitherium.com",
                        "access_token": "tok_good",
                        "expires_at": "2030-01-01T00:00:00Z",
                    },
                    "api.aitherium.com::garg": {
                        "endpoint": "https://api.aitherium.com",
                        "access_token": "tok_garg",
                        "expires_at": "2030-01-01T00:00:00Z",
                        "tenant_slug": "garg",
                    },
                },
            }),
            encoding="utf-8",
        )

        # 1) Multi-profile fallback: stale 401 falls through to `portal`
        upgraded = awnix_sso.mint_external_handoff_url(
            "https://app.aitherium.com/workspace/settings",
            auth_path=auth_file,
            idp_base=f"http://127.0.0.1:{port}",
        )
        assert upgraded == (
            "https://app.aitherium.com/api/auth/local-handoff"
            "?ticket=tkt_awnix_987654"
            "&return=https%3A%2F%2Fapp.aitherium.com%2Fworkspace%2Fsettings"
        )
        assert len(seen) == 2
        assert seen[0]["auth"] == "Bearer tok_stale"
        assert seen[1]["auth"] == "Bearer tok_good"
        assert "expected_tenant" not in seen[1]["body"]

        # 2) Customer tenant URL scopes handoff host to tenant origin + sends expected_tenant
        seen.clear()
        garg_url = awnix_sso.mint_external_handoff_url(
            "https://garg.aitherium.com/decisions",
            auth_path=auth_file,
            idp_base=f"http://127.0.0.1:{port}",
        )
        assert garg_url == (
            "https://garg.aitherium.com/api/auth/local-handoff"
            "?ticket=tkt_awnix_987654"
            "&return=https%3A%2F%2Fgarg.aitherium.com%2Fdecisions"
        )
        assert len(seen) == 1
        assert seen[0]["auth"] == "Bearer tok_garg"
        assert seen[0]["body"]["expected_tenant"] == "garg"

        # 3) Foreign / login / /api/auth/ URLs are never rewritten
        assert awnix_sso.mint_external_handoff_url("https://app.aitherium.com/login", auth_path=auth_file, idp_base=f"http://127.0.0.1:{port}") == "https://app.aitherium.com/login"
        assert awnix_sso.mint_external_handoff_url("https://example.com/", auth_path=auth_file, idp_base=f"http://127.0.0.1:{port}") == "https://example.com/"
    finally:
        srv.shutdown()
        srv.server_close()


def test_awnix_open_app_uses_awnix_sso_handoff_even_without_adk(tmp_path: Path):
    """End-to-end: awnix-open-app upgrades https://app.aitherium.com/... via awnix_sso.py when adk lacks handoff-url."""
    launched = tmp_path / "chromium.args"
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()

    # Fake chromium-browser records its args synchronously
    chrome = fake_bin / "chromium-browser"
    chrome.write_text(
        f"#!/usr/bin/env bash\nprintf '%s\\n' \"$@\" > {str(launched)!r}\n",
        encoding="utf-8",
    )
    chrome.chmod(chrome.stat().st_mode | stat.S_IXUSR)

    # Fake adk that fails on `awconnect handoff-url` (reproduces live adk gap)
    fake_adk = fake_bin / "adk"
    fake_adk.write_text("#!/usr/bin/env bash\nexit 2\n", encoding="utf-8")
    fake_adk.chmod(fake_adk.stat().st_mode | stat.S_IXUSR)

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"ticket": "tkt_openapp_live"}).encode("utf-8"))

        def log_message(self, *_args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        fake_home = tmp_path / "home"
        (fake_home / ".aither").mkdir(parents=True)
        (fake_home / ".aither" / "auth.json").write_text(
            json.dumps({
                "active_profile": "portal",
                "profiles": {
                    "portal": {
                        "endpoint": "https://idp.aitherium.com",
                        "access_token": "tok_openapp_123",
                        "expires_at": "2030-01-01T00:00:00Z",
                    }
                },
            }),
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["HOME"] = str(fake_home)
        env["PATH"] = f"{fake_bin}:{env.get('PATH', '')}"
        env["AITHER_IDP_BASE"] = f"http://127.0.0.1:{port}"
        res = subprocess.run(
            ["bash", str(LINUX_DIR / "awnix-open-app"), "https://app.aitherium.com/workspace/settings"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert res.returncode == 0
        # Wait briefly for backgrounded fake chromium-browser to write its args
        import time
        for _ in range(20):
            if launched.is_file() and launched.read_text(encoding="utf-8").strip():
                break
            time.sleep(0.05)
        args_text = launched.read_text(encoding="utf-8")
        assert "--app=https://app.aitherium.com/api/auth/local-handoff?ticket=tkt_openapp_live&return=https%3A%2F%2Fapp.aitherium.com%2Fworkspace%2Fsettings" in args_text
    finally:
        srv.shutdown()
        srv.server_close()


def test_linux_surfaces_route_aitherium_apps_through_awnix_open_app_and_skip_local_key():
    for name in ("awnix-shell-mode", "awnix-console-ui", "awnix-fairy-voice", "awnix-open-app", "awnix_sso.py"):
        src = (LINUX_DIR / name).read_text(encoding="utf-8")
        assert "/home/wzns/" not in src, f"{name} must not hardcode /home/wzns/"
    sm_src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    assert 'chromium-browser --app=https://app.aitherium.com/' not in sm_src
    assert 'for pname in ("api.aitherium.com", str(ad.get("active_profile") or ""), "local")' not in sm_src

    cu_src = (LINUX_DIR / "awnix-console-ui").read_text(encoding="utf-8")
    assert 'chromium-browser --app=https://app.aitherium.com/' not in cu_src

    fv_src = (LINUX_DIR / "awnix-fairy-voice").read_text(encoding="utf-8")
    assert 'for pname in ("api.aitherium.com", str(d.get("active_profile") or ""), "local")' not in fv_src
    assert 'awnix-open-app' in fv_src

    fc_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    assert '"awnix-open-app"' in fc_src
    assert '"awnix_sso.py"' in fc_src


def test_resolve_auth_profile_and_user_label_priority_order():
    store = {
        "version": 1,
        "active_profile": "preferred",
        "profiles": {
            "api.aitherium.com": {"access_token": "tok_url", "user": {"display_name": "UrlUser"}},
            "local": {"access_token": "tok_local", "user": {"display_name": "LocalUser"}},
            "cloud": {"access_token": "tok_cloud", "user": {"display_name": "CloudUser"}},
            "portal": {"access_token": "tok_portal", "user": {"display_name": "PortalUser"}},
            "preferred": {"access_token": "tok_pref", "user": {"display_name": "PrefUser"}},
        },
    }
    assert awnix_sso.resolve_auth_profile(store)["name"] == "preferred"
    assert awnix_sso.resolve_auth_user_label(store) == "PrefUser"

    del store["profiles"]["preferred"]
    assert awnix_sso.resolve_auth_profile(store)["name"] == "portal"
    assert awnix_sso.resolve_auth_user_label(store) == "PortalUser"

    del store["profiles"]["portal"]
    assert awnix_sso.resolve_auth_profile(store)["name"] == "cloud"
    assert awnix_sso.resolve_auth_user_label(store) == "CloudUser"

    del store["profiles"]["cloud"]
    assert awnix_sso.resolve_auth_profile(store)["name"] == "local"
    assert awnix_sso.resolve_auth_profile(store, allow_local=False)["name"] == "api.aitherium.com"
    assert awnix_sso.resolve_auth_user_label(store) == "UrlUser"
