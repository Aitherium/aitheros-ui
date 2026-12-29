"""Unit tests for awnix-oobe (tenant skinning, multi-profile SSO, voice ops, adaptation profile, LF/portability)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import struct
import wave
from pathlib import Path
from unittest import mock

OOBE_BIN = Path(__file__).resolve().parents[1] / "awnix-oobe"
FAIRY_BIN = Path(__file__).resolve().parents[1] / "awnix-fairy-voice"


def _load_mod(path: Path, name: str):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_tenant_branding_garg_vs_aitherium(tmp_path: Path):
    mod = _load_mod(OOBE_BIN, "oobe_brand")
    garg_cfg = tmp_path / "garg.json"
    garg_cfg.write_text(json.dumps({"tenant": "tnt_garg", "brand": "GargBot"}), encoding="utf-8")
    gb = mod.detect_tenant_brand(garg_cfg)
    assert gb["is_garg"] is True
    assert gb["accent"] == "#F4B740"
    assert "dark matter" not in json.dumps(gb).lower()

    aith_cfg = tmp_path / "aith.json"
    aith_cfg.write_text(json.dumps({"tenant": "tnt_aitherium", "brand": "AitherOS"}), encoding="utf-8")
    ab = mod.detect_tenant_brand(aith_cfg)
    assert ab["is_garg"] is False
    assert ab["brand"] == "AitherOS"
    assert ab["accent"] == "#00E5FF"


def test_read_sso_status_multi_profile_and_flat(tmp_path: Path):
    mod = _load_mod(OOBE_BIN, "oobe_sso")
    auth_p = tmp_path / "auth.json"
    # Multi-profile adk login schema (previously broken — returned signed_in=False!)
    auth_p.write_text(json.dumps({
        "active_profile": "portal",
        "profiles": {
            "local": {"access_token": "ignored-local"},
            "portal": {
                "access_token": "tok_abc123",
                "tenant_id": "tnt_aitherium",
                "user": {"email": "david@aitherium.com", "username": "david"},
            },
        },
    }), encoding="utf-8")
    st = mod.read_sso_status(auth_p)
    assert st["signed_in"] is True
    assert st["email"] == "david@aitherium.com"
    assert st["username"] == "david"

    # Legacy flat schema still works
    flat_p = tmp_path / "auth-flat.json"
    flat_p.write_text(json.dumps({"access_token": "tok_flat", "email": "ops@aitherium.com"}), encoding="utf-8")
    st2 = mod.read_sso_status(flat_p)
    assert st2["signed_in"] is True
    assert st2["email"] == "ops@aitherium.com"

    # Missing file -> signed_in=False
    assert mod.read_sso_status(tmp_path / "missing.json")["signed_in"] is False


def test_apply_adaptation_profile_and_if_needed_gating(tmp_path: Path):
    mod = _load_mod(OOBE_BIN, "oobe_apply")
    state_p = tmp_path / "oobe-state.json"
    assert mod.should_run_oobe(state_p) is True

    res = mod.apply_adaptation_profile(
        display_name="Jason Morse",
        role="operations",
        agent_mode="proactive",
        vision_level="screen",
        layout_mode="command",
        cfg_dir=tmp_path,
        post_live=False,
    )
    assert res["ok"] is True
    assert mod.should_run_oobe(state_p) is False

    prof = json.loads((tmp_path / "user-profile.json").read_text(encoding="utf-8"))
    assert prof["display_name"] == "Jason Morse"
    assert prof["role"] == "operations"
    assert prof["agent_mode"] == "proactive"

    vis = json.loads((tmp_path / "vision-sense.json").read_text(encoding="utf-8"))
    assert vis["enabled"] is True
    assert vis["screen_watch_enabled"] is True
    assert vis["camera_watch_enabled"] is False

    alerts = json.loads((tmp_path / "fairy-alerts.json").read_text(encoding="utf-8"))
    assert alerts["enabled"] is True


def test_run_voice_command_parses_json_and_errors():
    mod = _load_mod(OOBE_BIN, "oobe_voice")
    fake_ok = mock.Mock(returncode=0, stdout='noise line\n{"ok": true, "samples_count": 1, "message": "Voice sample #1 saved."}\n', stderr="")
    with mock.patch.object(mod, "_resolve_bin", return_value="/usr/local/bin/awnix-fairy-voice"), \
         mock.patch.object(mod.subprocess, "run", return_value=fake_ok):
        r = mod.run_voice_command("--enroll-voice", 6, unmute=True)
    assert r["ok"] is True
    assert r["samples_count"] == 1
    assert "saved" in r["message"]

    fake_err = mock.Mock(returncode=1, stdout="", stderr="PipeWire socket unavailable")
    with mock.patch.object(mod, "_resolve_bin", return_value="/usr/local/bin/awnix-fairy-voice"), \
         mock.patch.object(mod.subprocess, "run", return_value=fake_err):
        r2 = mod.run_voice_command("--test-voice", 3, unmute=True)
    assert r2["ok"] is False
    assert "PipeWire" in r2["message"]


def test_fairy_voice_strips_riff_header_and_extracts_voiceprint(tmp_path: Path):
    import math
    fv = _load_mod(FAIRY_BIN, "fairy_voice_oobe_test")
    # Build a synthetic 1-second 16kHz WAV (with RIFF header, matching pw-record stdout)
    sr = 16000
    samples = [int(6000 * math.sin(2 * math.pi * 220 * i / sr) + 3000 * math.sin(2 * math.pi * 660 * i / sr)) for i in range(sr)]
    pcm = struct.pack(f"<{len(samples)}h", *samples)
    wav_path = tmp_path / "sample.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    wav_bytes = wav_path.read_bytes()
    assert wav_bytes[:4] == b"RIFF"
    stripped = fv._strip_wav_header(wav_bytes)
    assert len(stripped) == len(pcm)
    vec = fv._extract_local_voiceprint(wav_bytes)
    assert vec is not None and len(vec) == 24
    peak, voiced = fv._pcm_stats(wav_bytes)
    assert peak > 0.05 and voiced >= 10


def test_oobe_portability_and_lf_endings():
    raw = OOBE_BIN.read_bytes()
    assert b"\r\n" not in raw
    txt = raw.decode("utf-8")
    assert "/home/wzns" not in txt
    assert "/run/user/1000" not in txt
    assert "Aether" not in txt


def test_four_canonical_os_tiers_and_adaptation_profile(tmp_path: Path):
    mod = _load_mod(OOBE_BIN, "oobe_four_tiers")
    assert mod.OOBE_VERSION == 1
    assert [m[0] for m in mod.STARTING_MODES] == ["hearth", "aitheros", "uprizeos", "fairies"]
    assert [t["id"] for t in mod.OS_TIER_CATALOG] == ["hearth", "aitheros", "uprizeos", "fairies"]

    expected = {
        "hearth": "homeos",
        "aitheros": "aitheros",
        "uprizeos": "upriseos",
        "fairies": "fairies",
    }
    for sm, tier_name in expected.items():
        d = tmp_path / f"t-{sm}"
        res = mod.apply_adaptation_profile(
            display_name="Taylor Jordan",
            role="personal",
            agent_mode="ondemand",
            vision_level="ondemand",
            layout_mode="zen",
            starting_mode=sm,
            boot_profile="desktop",
            avatar_accent="emerald",
            timezone_name="America/New_York",
            cfg_dir=d,
            post_live=False,
        )
        assert res["ok"] is True
        prof = json.loads((d / "user-profile.json").read_text(encoding="utf-8"))
        desk = json.loads((d / "desktop.json").read_text(encoding="utf-8"))
        tier = json.loads((d / "os-tier.json").read_text(encoding="utf-8"))
        state = json.loads((d / "oobe-state.json").read_text(encoding="utf-8"))
        assert prof["starting_mode"] == sm
        assert prof["os_tier"] == tier_name
        assert prof["avatar_accent"] == "emerald"
        assert prof["timezone"] == "America/New_York"
        assert desk["ui_shell"] == sm
        assert desk["os_tier"] == tier_name
        assert tier["tier"] == tier_name
        assert state["version"] == 1
        assert state["os_tier"] == tier_name
        assert mod.detect_current_starting_mode(d / "desktop.json") == sm


def test_native_rfc8628_device_flow_zero_secret_leak_and_auth_store_v1(tmp_path: Path):
    import io

    mod = _load_mod(OOBE_BIN, "oobe_rfc8628")
    auth_p = tmp_path / "auth.json"
    token_polls = [0]

    class _FakeResp:
        def __init__(self, status: int, payload: dict):
            self.status = status
            self._raw = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    def _fake_urlopen(req, timeout=10.0):
        url = req.full_url
        if url.endswith("/auth/device/code"):
            body = json.loads(req.data.decode("utf-8"))
            assert "AitherOS (" in body["client_name"]
            return _FakeResp(200, {
                "device_code": "secret_dev_code_do_not_leak",
                "user_code": "AITH-4299",
                "verification_uri": "https://app.aitherium.com/auth/device",
                "verification_uri_complete": "https://app.aitherium.com/auth/device?code=AITH-4299",
                "expires_in": 600,
                "interval": 5,
            })
        if url.endswith("/auth/device/token"):
            body = json.loads(req.data.decode("utf-8"))
            assert body["device_code"] == "secret_dev_code_do_not_leak"
            token_polls[0] += 1
            if token_polls[0] == 1:
                # AitherIdentity returns HTTP 200 with status=authorization_pending
                return _FakeResp(200, {"status": "authorization_pending", "interval": 5})
            return _FakeResp(200, {
                "access_token": "secret_access_tok_never_in_js",
                "token_type": "bearer",
                "expires_in": 3600,
                "user": {"email": "casey@aitherium.com", "username": "casey"},
            })
        if url.endswith("/auth/me"):
            assert req.headers.get("Authorization") == "Bearer secret_access_tok_never_in_js"
            return _FakeResp(200, {
                "id": "usr_42",
                "username": "casey",
                "display_name": "Casey Lane",
                "email": "casey@aitherium.com",
                "roles": ["member"],
                "tenant_id": "tnt_demo",
                "tenant_slug": "demo",
            })
        raise AssertionError(f"Unexpected URL: {url}")

    mgr = mod.DeviceAuthManager(auth_path=auth_p, urlopen_fn=_fake_urlopen)
    started = mgr.start_flow(auto_poll=False)
    assert started["ok"] is True
    assert started["user_code"] == "AITH-4299"
    assert started["verification_uri_complete"] == "https://app.aitherium.com/auth/device?code=AITH-4299"
    assert "device_code" not in started
    assert "secret_dev_code" not in json.dumps(started)

    # First poll: authorization_pending (HTTP 200 shape)
    st1 = mgr.poll_once(started["flow_id"])
    assert st1["ok"] is True
    assert st1["status"] == "pending"
    assert st1["signed_in"] is False
    assert "secret_dev_code" not in json.dumps(st1)

    # Second poll: approved -> writes ~/.aither/auth.json (0600) in adk AuthStore v1 format
    st2 = mgr.poll_once(started["flow_id"])
    assert st2["ok"] is True
    assert st2["status"] == "approved"
    assert st2["signed_in"] is True
    assert st2["email"] == "casey@aitherium.com"
    assert st2["username"] == "casey"
    assert "secret_access_tok" not in json.dumps(st2)
    assert "secret_dev_code" not in json.dumps(st2)

    assert auth_p.is_file()
    assert (auth_p.stat().st_mode & 0o777) == 0o600
    saved = json.loads(auth_p.read_text(encoding="utf-8"))
    assert saved["version"] == 1
    assert saved["active_profile"] == "portal"
    portal = saved["profiles"]["portal"]
    assert portal["endpoint"] == "https://idp.aitherium.com/identity"
    assert portal["token_type"] == "bearer"
    assert portal["access_token"] == "secret_access_tok_never_in_js"
    assert portal["expires_at"]
    assert portal["user"]["email"] == "casey@aitherium.com"
    assert mod.read_sso_status(auth_p)["signed_in"] is True

    # Sign out cleanly removes cloud profile
    ok_so, _ = mod.sign_out_aitherium_account(auth_p)
    assert ok_so is True
    assert mod.read_sso_status(auth_p)["signed_in"] is False


def test_oobe_http_server_security_csp_csrf_origin_and_endpoints(tmp_path: Path):
    import http.client
    import urllib.error
    import urllib.request

    mod = _load_mod(OOBE_BIN, "oobe_http_srv")
    web_dir = OOBE_BIN.parent / "oobe-web"
    assert (web_dir / "index.html").is_file()

    quit_called = []

    class _FakeResp:
        status = 200

        def __init__(self, payload: dict):
            self._raw = json.dumps(payload).encode("utf-8")

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    dev_mgr = mod.DeviceAuthManager(
        auth_path=tmp_path / "auth.json",
        urlopen_fn=lambda _req, timeout=10.0: _FakeResp({
            "device_code": "dc_private_999",
            "user_code": "PAIR-8811",
            "verification_uri": "https://app.aitherium.com/auth/device",
            "verification_uri_complete": "https://app.aitherium.com/auth/device?code=PAIR-8811",
            "expires_in": 600,
            "interval": 5,
        }),
    )

    srv = mod.OobeLocalWebServer(
        web_dir,
        start_step=2,
        cfg_dir=tmp_path / "cfg",
        auth_path=tmp_path / "auth.json",
        device_auth=dev_mgr,
        on_quit=lambda: quit_called.append(True),
        post_live=False,
    )
    base = srv.start()
    try:
        # 1. GET / serves HTML with exact CSP and meta token + start step
        with urllib.request.urlopen(base, timeout=3.0) as r:
            assert r.status == 200
            assert r.headers.get("Content-Security-Policy") == mod.OOBE_CSP
            assert r.headers.get("X-Content-Type-Options") == "nosniff"
            assert r.headers.get("X-Frame-Options") == "DENY"
            body = r.read().decode("utf-8")
            assert f'content="{srv.token}"' in body
            assert 'name="oobe-start-step" content="2"' in body

        # 2. HEAD /health -> 200 + empty body
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=3.0)
        conn.request("HEAD", "/health")
        hresp = conn.getresponse()
        assert hresp.status == 200
        assert hresp.read() == b""
        conn.close()

        # 3. Missing/wrong CSRF token, cross-origin, cross-site, and path traversal rejected with 403
        for req in (
            urllib.request.Request(f"{base}api/bootstrap"),
            urllib.request.Request(f"{base}api/bootstrap", headers={"X-Oobe-Token": "wrong-token"}),
            urllib.request.Request(f"{base}api/bootstrap", headers={"X-Oobe-Token": srv.token, "Origin": "https://evil.example"}),
            urllib.request.Request(f"{base}api/bootstrap", headers={"X-Oobe-Token": srv.token, "Sec-Fetch-Site": "cross-site"}),
            urllib.request.Request(f"{base}../awnix-oobe"),
        ):
            try:
                urllib.request.urlopen(req, timeout=3.0)
                raise AssertionError(f"Expected 403 for {req.full_url}")
            except urllib.error.HTTPError as exc:
                assert exc.code == 403

        hdrs = {"X-Oobe-Token": srv.token, "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{srv.port}"}

        # 4. Authorized bootstrap
        with urllib.request.urlopen(urllib.request.Request(f"{base}api/bootstrap", headers=hdrs), timeout=3.0) as r:
            boot = json.loads(r.read().decode("utf-8"))
            assert boot["ok"] is True
            assert boot["start_step"] == 2
            assert [t["id"] for t in boot["tiers"]] == ["hearth", "aitheros", "uprizeos", "fairies"]

        # 5. Native RFC 8628 device start returns user_code and ZERO device_code
        with urllib.request.urlopen(urllib.request.Request(f"{base}api/auth/device/start", data=b"{}", headers=hdrs, method="POST"), timeout=3.0) as r:
            ds = json.loads(r.read().decode("utf-8"))
            assert ds["ok"] is True
            assert ds["user_code"] == "PAIR-8811"
            assert "device_code" not in ds
            assert "dc_private_999" not in json.dumps(ds)
        dev_mgr.cancel_flow(ds["flow_id"])

        # 6. Unknown tour action rejected cleanly
        with urllib.request.urlopen(
            urllib.request.Request(f"{base}api/tour/launch", data=json.dumps({"id": "rm -rf /"}).encode(), headers=hdrs, method="POST"),
            timeout=3.0,
        ) as r:
            tr = json.loads(r.read().decode("utf-8"))
            assert tr["ok"] is False

        # 7. Finish endpoint persists 4-tier selection and triggers quit hook
        finish_payload = json.dumps({
            "display_name": "Morgan Quinn",
            "role": "engineering",
            "avatar_accent": "blue",
            "timezone": "UTC",
            "starting_mode": "fairies",
            "boot_profile": "desktop",
            "layout_mode": "command",
            "agent_mode": "ondemand",
            "vision_level": "screen",
            "account_mode": "local",
            "inference_mode": "local_cpu",
        }).encode("utf-8")
        with urllib.request.urlopen(urllib.request.Request(f"{base}api/finish", data=finish_payload, headers=hdrs, method="POST"), timeout=3.0) as r:
            fin = json.loads(r.read().decode("utf-8"))
            assert fin["ok"] is True
            assert fin["profile"]["os_tier"] == "fairies"
        assert (tmp_path / "cfg" / "oobe-state.json").is_file()
        assert json.loads((tmp_path / "cfg" / "os-tier.json").read_text(encoding="utf-8"))["tier"] == "fairies"
    finally:
        srv.stop()


def test_external_url_allowlist_and_cli_step_parsing():
    mod = _load_mod(OOBE_BIN, "oobe_urls_cli")
    assert mod.is_allowed_external_url("https://app.aitherium.com/login?mode=register") is True
    assert mod.is_allowed_external_url("https://idp.aitherium.com/auth/device") is True
    assert mod.is_allowed_external_url("http://app.aitherium.com/login") is False
    assert mod.is_allowed_external_url("javascript:alert(1)") is False
    assert mod.is_allowed_external_url("file:///etc/passwd") is False
    assert mod.is_allowed_external_url("https://evil.example/phish") is False

    assert mod._parse_step_arg(["awnix-oobe"]) == 0
    assert mod._parse_step_arg(["awnix-oobe", "--tour"]) == 5
    assert mod._parse_step_arg(["awnix-oobe", "--step", "3"]) == 3
    assert mod._parse_step_arg(["awnix-oobe", "--step=6"]) == 6
    assert mod._parse_step_arg(["awnix-oobe", "--step", "99"]) == 6
    assert mod._parse_step_arg(["awnix-oobe", "--step", "-5"]) == 0


def test_oobe_web_assets_zero_innerhtml_syntax_lf_and_spelling():
    import shutil
    import subprocess

    web_dir = OOBE_BIN.parent / "oobe-web"
    desktop_entry = OOBE_BIN.parent / "awnix-oobe.desktop"
    files = [web_dir / "index.html", web_dir / "oobe.css", web_dir / "oobe.js", desktop_entry]
    for p in files:
        assert p.is_file(), f"Missing {p}"
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {p}"
        txt = raw.decode("utf-8")
        assert "/home/wzns" not in txt
        assert "/run/user/1000" not in txt
        assert "Aether" not in txt

    js_txt = (web_dir / "oobe.js").read_text(encoding="utf-8")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in js_txt, f"Disallowed DOM sink {sink} in oobe.js"
    assert "Stay 100% Local" in js_txt
    assert "Create a Free Aitherium Account" in js_txt
    assert "Sign In & Link This Computer" in js_txt
    assert "Linux PAM" in js_txt
    assert "30-Second Interactive Tour" in js_txt

    if shutil.which("node"):
        chk = subprocess.run(["node", "--check", str(web_dir / "oobe.js")], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, chk.stderr


def test_fleet_checkin_registers_oobe_web_asset_sync(tmp_path: Path):
    fc = _load_mod(OOBE_BIN.parent / "awnix-fleet-checkin", "oobe_fleet_sync_test")
    assert fc.OOBE_WEB_SUBDIR == "oobe-web"
    plan = fc._collect_artifact_plan(OOBE_BIN.parent, tmp_path)
    oobe_items = {label: (dst, mode, grp) for _src, dst, mode, grp, label in plan if grp == "oobe-web"}
    for fname in ("index.html", "oobe.css", "oobe.js"):
        key = f"oobe-web/{fname}"
        assert key in oobe_items, f"Missing {key} in fleet-checkin artifact plan"
        dst, mode, grp = oobe_items[key]
        assert dst == tmp_path / ".local" / "share" / "awnix" / "oobe-web" / fname
        assert mode == 0o644
        assert grp == "oobe-web"
