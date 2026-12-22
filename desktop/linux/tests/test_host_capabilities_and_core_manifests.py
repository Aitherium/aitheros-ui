"""Tests for G4 (awnix-host fail-closed capability enforcement, awseal Ed25519 provenance)
and G6 (bundled flagship OS extension manifests & deduplicated 89-awnix-core-apps.conf)."""
from __future__ import annotations

import hashlib
import http.client
import importlib.machinery
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_extensions as ext_reg  # noqa: E402


HOST_BIN = LINUX_DIR / "awnix-host"
EXT_BIN = LINUX_DIR / "awnix-ext"
EXTENSIONS_DIR = LINUX_DIR / "extensions"
CORE_APPS_CONF = LINUX_DIR / "hypr-conf.d" / "89-awnix-core-apps.conf"

EXPECTED_BUNDLED_IDS = (
    "aithernet",
    "atlas",
    "capture-bar",
    "capture-studio",
    "control-center",
    "dark-matters",
    "darkmatter-engine",
    "demi",
    "doctor",
    "eusyra-studio",
    "hera",
    "iris",
    "manual",
    "mission-control",
    "record-studio",
    "saga",
    "strata-files",
    "theme-studio",
    "vera",
)


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _raw_req(
    port: int,
    method: str,
    raw_path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=4.0)
    try:
        conn.request(method, raw_path, body=body, headers=headers or {})
        resp = conn.getresponse()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, resp.read()
    finally:
        conn.close()


def _post_json(port: int, path: str, payload: Dict[str, Any]) -> tuple[int, Dict[str, Any]]:
    code, _, body = _raw_req(
        port,
        "POST",
        path,
        headers={"Content-Type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )
    return code, json.loads(body.decode("utf-8"))


def _sample_manifest(ext_id: str = "cap-demo", **overrides: Any) -> Dict[str, Any]:
    doc: Dict[str, Any] = {
        "schema": 1,
        "id": ext_id,
        "name": "Capability Demo",
        "role": "app",
        "runtime": "web-host",
        "entry": "awnix-media-viewer",
        "capabilities": ["theme", "clipboard"],
        "requires": [{"cmd": "python3"}],
        "smoke_cmd": [sys.executable, "-c", "print('ok')"],
    }
    doc.update(overrides)
    return doc


# ── G4: Fail-Closed Capability Enforcement in awnix-host ─────────────────────


def test_awnix_host_default_unregistered_denies_all_bridge_caps_fail_closed(tmp_path: Path):
    host = _load_mod("awnix_host_cap_default_test", HOST_BIN)
    app_dir = tmp_path / "web"
    app_dir.mkdir()
    (app_dir / "index.html").write_text("<h1>Minimal</h1>\n", encoding="utf-8")
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    sample_file = fake_home / "note.txt"
    sample_file.write_text("hello", encoding="utf-8")

    srv = host.AwnixHostServer(
        ext_id="unreg-minimal",
        static_dir=app_dir,
        title="Unreg Minimal",
        port=0,
        home=fake_home,
    )
    srv.start()
    try:
        port = srv.bound_port

        # Read-only OS endpoints always allowed; health reports minimal safe capabilities
        c, _, b = _raw_req(port, "GET", "/api/aither/health")
        health = json.loads(b.decode("utf-8"))
        assert c == 200 and health["ok"] is True
        assert health["capabilities"] == ["theme"]

        c, _, _ = _raw_req(port, "GET", "/api/aither/theme")
        assert c == 200
        c, _, _ = _raw_req(port, "GET", "/api/aither/os-sdk.js")
        assert c == 200

        # Every mutating bridge endpoint fails closed with HTTP 403 capability_denied
        for endpoint, expected_cap, payload in (
            ("/api/aither/copy", "clipboard", {"text": "secret"}),
            ("/api/aither/pick-folder", "pick-folder", {"initial_dir": str(fake_home)}),
            ("/api/aither/pin-canvas", "pin-canvas", {"path": str(sample_file)}),
            ("/api/aither/notify", "notify", {"title": "Hi", "body": "Blocked"}),
        ):
            code, doc = _post_json(port, endpoint, payload)
            assert code == 403, f"{endpoint} returned {code}: {doc}"
            assert doc == {
                "ok": False,
                "error": "capability_denied",
                "capability": expected_cap,
                "ext_id": "unreg-minimal",
            }
    finally:
        srv.stop()


def test_awnix_host_enforces_manifest_capabilities_and_aliases(tmp_path: Path):
    host = _load_mod("awnix_host_cap_manifest_test", HOST_BIN)
    app_dir = tmp_path / "web"
    app_dir.mkdir()
    (app_dir / "index.html").write_text("<h1>Manifest Caps</h1>\n", encoding="utf-8")
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    sample_file = fake_home / "pin.png"
    sample_file.write_bytes(b"\x89PNG\r\n\x1a\n")

    # Register extension declaring clipboard + alias caps ("files" and "canvas"), NOT "notify"
    reg = ext_reg.register_extension(
        _sample_manifest(
            ext_id="alias-cap-ext",
            capabilities=["theme", "clipboard", "files", "canvas"],
        ),
        verify=False,
        home=fake_home,
        reload_hypr=False,
        include_bundled=False,
    )
    assert reg["ok"] is True

    calls: list[str] = []
    srv = host.AwnixHostServer(
        ext_id="alias-cap-ext",
        static_dir=app_dir,
        title="Alias Cap Ext",
        port=0,
        home=fake_home,
        on_copy=lambda txt: (calls.append(f"copy:{txt}") or {"ok": True}),
        on_pick_folder=lambda d: (calls.append(f"pick:{d}") or {"ok": True, "path": str(fake_home)}),
        on_pin_canvas=lambda p, t, tgt: (calls.append(f"pin:{p.name}") or {"ok": True}),
        on_notify=lambda a, t, b, u: (calls.append(f"notify:{t}") or {"ok": True}),
    )
    srv.start()
    try:
        port = srv.bound_port
        c, _, b = _raw_req(port, "GET", "/api/aither/health")
        health = json.loads(b.decode("utf-8"))
        assert c == 200
        assert health["capabilities"] == ["theme", "clipboard", "files", "canvas"]

        # Allowed via exact capability ("clipboard")
        code, doc = _post_json(port, "/api/aither/copy", {"text": "ok"})
        assert code == 200 and doc["ok"] is True

        # Allowed via alias ("files" -> pick-folder, "canvas" -> pin-canvas)
        code, doc = _post_json(port, "/api/aither/pick-folder", {"initial_dir": str(fake_home)})
        assert code == 200 and doc["ok"] is True

        code, doc = _post_json(port, "/api/aither/pin-canvas", {"path": str(sample_file), "title": "Pin"})
        assert code == 200 and doc["ok"] is True

        # Denied because "notify" was NOT declared in the manifest (even though on_notify hook exists!)
        code, doc = _post_json(port, "/api/aither/notify", {"title": "Blocked"})
        assert code == 403
        assert doc == {
            "ok": False,
            "error": "capability_denied",
            "capability": "notify",
            "ext_id": "alias-cap-ext",
        }
        assert not any(c.startswith("notify:") for c in calls)
    finally:
        srv.stop()


def test_awnix_host_cli_capabilities_override_and_allow_all_caps(tmp_path: Path):
    app_dir = tmp_path / "web"
    app_dir.mkdir()
    (app_dir / "index.html").write_text("<h1>CLI Caps</h1>\n", encoding="utf-8")
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    env = dict(os.environ)
    env["HOME"] = str(fake_home)

    def _run_serve(extra_args: list[str]) -> tuple[subprocess.Popen[str], Dict[str, Any]]:
        proc = subprocess.Popen(
            [
                sys.executable,
                str(HOST_BIN),
                "--id",
                "cli-cap-probe",
                "--dir",
                str(app_dir),
                "--port",
                "0",
                "--serve-only",
                *extra_args,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        assert proc.stdout is not None
        line = ""
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline:
            line = proc.stdout.readline().strip()
            if line or proc.poll() is not None:
                break
            time.sleep(0.05)
        assert line, proc.stderr.read() if proc.stderr else "no startup line"
        return proc, json.loads(line)

    # 1. Explicit --capabilities theme,notify allows /notify (passes gate) and denies /copy
    proc1, boot1 = _run_serve(["--capabilities", "theme,notify"])
    try:
        port = int(boot1["port"])
        assert boot1["capabilities"] == ["theme", "notify"]
        c, _, b = _raw_req(port, "GET", "/api/aither/health")
        assert c == 200 and json.loads(b.decode("utf-8"))["capabilities"] == ["theme", "notify"]

        code, doc = _post_json(port, "/api/aither/copy", {"text": "blocked"})
        assert code == 403 and doc["error"] == "capability_denied" and doc["capability"] == "clipboard"

        code, doc = _post_json(port, "/api/aither/pin-canvas", {"path": "/etc/passwd"})
        assert code == 403 and doc["error"] == "capability_denied" and doc["capability"] == "pin-canvas"
    finally:
        proc1.terminate()
        proc1.wait(timeout=3.0)

    # 2. --allow-all-caps grants bridge capabilities on unregistered ad-hoc dev run
    proc2, boot2 = _run_serve(["--allow-all-caps"])
    try:
        port = int(boot2["port"])
        assert "clipboard" in boot2["capabilities"] and "notify" in boot2["capabilities"]
        # Passing invalid JSON body proves capability check succeeded and reached request validation (400, not 403)
        code, doc = _post_json(port, "/api/aither/copy", {})
        assert code == 400 and "Missing string 'text'" in doc["error"]
    finally:
        proc2.terminate()
        proc2.wait(timeout=3.0)


# ── G4: Optional awseal Ed25519 Provenance ───────────────────────────────────


def test_validate_manifest_provenance_validation():
    good = _sample_manifest(
        provenance={
            "signer": "aither-release-bot",
            "key_id": "a" * 64,
            "sha256": "b" * 64,
            "sig_file": "awseal.json",
        }
    )
    ok, errs, norm = ext_reg.validate_manifest(good)
    assert ok and not errs and norm is not None
    assert norm["provenance"]["sig_file"] == "awseal.json"
    assert norm["provenance"]["sha256"] == "b" * 64

    bad_provenances = [
        "not-an-object",
        {"signer": "   "},
        {"key_id": "bad key with spaces"},
        {"sha256": "not-a-sha256"},
        {"sig_file": "../escape.json"},
        {"sig_file": "/etc/passwd"},
        {"unknown_key": "nope"},
    ]
    for idx, bad_prov in enumerate(bad_provenances):
        ok_b, errs_b, norm_b = ext_reg.validate_manifest(_sample_manifest(provenance=bad_prov))
        assert not ok_b and norm_b is None and errs_b, f"Bad provenance #{idx} unexpectedly passed: {bad_prov}"


def test_verify_extension_signature_unsigned_and_mocked_awseal(tmp_path: Path):
    ext_dir = tmp_path / "demo-ext"
    ext_dir.mkdir()
    mf_path = ext_dir / "extension.json"
    manifest = _sample_manifest(ext_id="demo-ext")
    mf_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    # 1. Unsigned allowed when require_signed=False
    res_uns = ext_reg.verify_extension_signature(mf_path, require_signed=False)
    assert res_uns["ok"] is True
    assert res_uns["status"] == "unsigned"
    assert res_uns["signed"] is False

    # 2. Unsigned fails closed when require_signed=True
    res_req = ext_reg.verify_extension_signature(mf_path, require_signed=True)
    assert res_req["ok"] is False
    assert res_req["status"] == "unsigned"

    # 3. Declared provenance with missing sig_file fails closed even when require_signed=False
    canonical_sha = hashlib.sha256(
        json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    signed_manifest = dict(manifest)
    signed_manifest["provenance"] = {
        "signer": "test-signer",
        "key_id": "1" * 64,
        "sha256": canonical_sha,
        "sig_file": "awseal.json",
    }
    mf_path.write_text(json.dumps(signed_manifest, indent=2) + "\n", encoding="utf-8")
    res_missing_sig = ext_reg.verify_extension_signature(mf_path, require_signed=False)
    assert res_missing_sig["ok"] is False and res_missing_sig["status"] == "missing_signature"

    # 4. Write mock seal file and verify mocked awseal pass/fail/unavailable
    sig_path = ext_dir / "awseal.json"
    sig_path.write_text(json.dumps({"version": 1, "tree_digest": "c" * 64}) + "\n", encoding="utf-8")

    # 4a. awseal unavailable: graceful when require_signed=False, fail-closed when require_signed=True
    with mock.patch.object(ext_reg.shutil, "which", return_value=None):
        res_unavail_soft = ext_reg.verify_extension_signature(mf_path, require_signed=False)
        assert res_unavail_soft["ok"] is True and res_unavail_soft["status"] == "unverified"
        res_unavail_hard = ext_reg.verify_extension_signature(mf_path, require_signed=True)
        assert res_unavail_hard["ok"] is False and res_unavail_hard["status"] == "awseal_unavailable"

    # 4b. Mocked awseal verify PASS
    ok_proc = mock.Mock(
        returncode=0,
        stdout=json.dumps({"ok": True, "signature_ok": True, "content_ok": True, "key_trusted": True}),
        stderr="",
    )
    with mock.patch.object(ext_reg.shutil, "which", return_value="/usr/bin/awseal"), mock.patch.object(
        ext_reg.subprocess, "run", return_value=ok_proc
    ) as run_mock:
        res_pass = ext_reg.verify_extension_signature(mf_path, require_signed=True)
        assert res_pass["ok"] is True and res_pass["status"] == "verified"
        cmd_called = run_mock.call_args[0][0]
        assert cmd_called[:3] == ["/usr/bin/awseal", "verify", str(ext_dir.resolve())]
        assert "--key" in cmd_called and ("1" * 64) in cmd_called

    # 4c. Mocked awseal verify FAIL (tampered content / bad signature) fails closed even if require_signed=False
    bad_proc = mock.Mock(
        returncode=1,
        stdout=json.dumps({"ok": False, "signature_ok": True, "content_ok": False, "key_trusted": True}),
        stderr="",
    )
    with mock.patch.object(ext_reg.shutil, "which", return_value="/usr/bin/awseal"), mock.patch.object(
        ext_reg.subprocess, "run", return_value=bad_proc
    ):
        res_fail = ext_reg.verify_extension_signature(mf_path, require_signed=False)
        assert res_fail["ok"] is False and res_fail["status"] == "invalid"

    # 4d. Tampered provenance.sha256 rejected before invoking awseal
    tampered = dict(signed_manifest)
    tampered["name"] = "Tampered Name"
    mf_path.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")
    res_sha_fail = ext_reg.verify_extension_signature(mf_path, require_signed=False)
    assert res_sha_fail["ok"] is False and res_sha_fail["status"] == "invalid"


def test_sign_extension_and_cli_require_signed_roundtrip(tmp_path: Path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    src_dir = tmp_path / "pkg"
    src_dir.mkdir()
    src_mf = src_dir / "extension.json"
    src_mf.write_text(json.dumps(_sample_manifest(ext_id="signed-app"), indent=2) + "\n", encoding="utf-8")

    # register_extension with require_signed=True rejects unsigned manifest on disk
    rej = ext_reg.register_extension(
        src_mf,
        verify=False,
        require_signed=True,
        home=fake_home,
        reload_hypr=False,
        include_bundled=False,
    )
    assert rej["ok"] is False and rej["signature"]["status"] == "unsigned"
    assert not ext_reg.extension_manifest_path("signed-app", fake_home).exists()

    # Register unsigned normally (default require_signed=False)
    reg = ext_reg.register_extension(
        src_mf,
        verify=True,
        home=fake_home,
        reload_hypr=False,
        include_bundled=False,
    )
    assert reg["ok"] is True

    awseal_bin = shutil.which("awseal")
    if awseal_bin:
        # Real end-to-end Ed25519 sign -> verify --require-signed -> tamper -> fail-closed
        key_file = tmp_path / "test-signing.key"
        kg = subprocess.run([awseal_bin, "keygen", "--path", str(key_file)], capture_output=True, text=True, check=True)
        assert kg.returncode == 0

        env = dict(os.environ)
        env["HOME"] = str(fake_home)
        env["AWSEAL_KEY_PATH"] = str(key_file)
        env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)

        # CLI verify --require-signed fails before signing
        r_pre = subprocess.run(
            [sys.executable, str(EXT_BIN), "verify", "signed-app", "--require-signed", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_pre.returncode == 1
        assert json.loads(r_pre.stdout)["signature"]["status"] == "unsigned"

        # CLI sign <id>
        r_sign = subprocess.run(
            [sys.executable, str(EXT_BIN), "sign", "signed-app", "--key-path", str(key_file), "--signer", "ci-test", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        sign_doc = json.loads(r_sign.stdout)
        assert sign_doc["ok"] is True and sign_doc["status"] == "signed"
        assert Path(sign_doc["sig_path"]).is_file()
        assert sign_doc["provenance"]["signer"] == "ci-test"

        # CLI verify --require-signed passes after signing
        r_post = subprocess.run(
            [sys.executable, str(EXT_BIN), "verify", "signed-app", "--require-signed", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        post_doc = json.loads(r_post.stdout)
        assert post_doc["ok"] is True and post_doc["signature"]["status"] == "verified"

        # Re-registering the signed manifest with --require-signed into a fresh home succeeds
        fresh_home = tmp_path / "fresh-home"
        fresh_home.mkdir()
        env_fresh = dict(env)
        env_fresh["HOME"] = str(fresh_home)
        r_rereg = subprocess.run(
            [
                sys.executable,
                str(EXT_BIN),
                "register",
                sign_doc["manifest_path"],
                "--require-signed",
                "--no-reload",
                "--json",
            ],
            env=env_fresh,
            capture_output=True,
            text=True,
            check=True,
        )
        assert json.loads(r_rereg.stdout)["ok"] is True

        # Tampering with installed manifest breaks verification fail-closed
        installed_mf = Path(sign_doc["manifest_path"])
        doc_t = json.loads(installed_mf.read_text(encoding="utf-8"))
        doc_t["capabilities"].append("notify")
        installed_mf.write_text(json.dumps(doc_t, indent=2) + "\n", encoding="utf-8")

        r_tamper = subprocess.run(
            [sys.executable, str(EXT_BIN), "verify", "signed-app", "--require-signed", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_tamper.returncode == 1
        assert json.loads(r_tamper.stdout)["signature"]["ok"] is False
    else:
        # Mocked sign_extension fallback when awseal is not installed
        pub_hex = "a" * 64

        def _fake_run(cmd, **_kw):
            if cmd[1] == "pubkey":
                return mock.Mock(returncode=0, stdout=pub_hex + "\n", stderr="")
            if cmd[1] == "sign":
                (Path(cmd[2]) / "awseal.json").write_text(json.dumps({"version": 1}) + "\n", encoding="utf-8")
                return mock.Mock(returncode=0, stdout="sealed\n", stderr="")
            return mock.Mock(returncode=1, stdout="", stderr="unexpected")

        with mock.patch.object(ext_reg.shutil, "which", return_value="/usr/bin/awseal"), mock.patch.object(
            ext_reg.subprocess, "run", side_effect=_fake_run
        ):
            s_res = ext_reg.sign_extension("signed-app", home=fake_home, signer="mock-ci")
            assert s_res["ok"] is True and s_res["provenance"]["key_id"] == pub_hex


# ── G6: Bundled Flagship Core OS Manifests & Deduplicated 89-awnix-core-apps ─


def test_all_bundled_flagship_manifests_valid_unique_and_compile_cleanly(tmp_path: Path):
    manifest_files = sorted(EXTENSIONS_DIR.glob("*.extension.json"))
    found_ids = [p.name.removesuffix(".extension.json") for p in manifest_files]
    for expected_id in EXPECTED_BUNDLED_IDS:
        assert expected_id in found_ids, f"Missing bundled manifest: {expected_id}.extension.json"

    seen_ids: set[str] = set()
    seen_app_ids: set[str] = set()
    seen_all_classes: Dict[str, str] = {}
    validated: list[Dict[str, Any]] = []

    for mf in manifest_files:
        raw_bytes = mf.read_bytes()
        assert b"\r\n" not in raw_bytes, f"CRLF detected in {mf}"
        data = json.loads(raw_bytes.decode("utf-8"))
        ok, errs, norm = ext_reg.validate_manifest(data)
        assert ok and norm is not None, f"{mf.name} failed validate_manifest: {errs}"
        assert mf.name == f"{norm['id']}.extension.json", f"Filename mismatch for {mf.name} vs id={norm['id']}"

        ext_id = norm["id"]
        assert ext_id not in seen_ids, f"Duplicate extension id: {ext_id}"
        seen_ids.add(ext_id)

        app_id_low = norm["app_id"].lower()
        assert app_id_low not in seen_app_ids, f"Duplicate app_id: {norm['app_id']}"
        seen_app_ids.add(app_id_low)

        all_cls = [norm["app_id"]] + list(norm.get("alt_classes") or [])
        for cls in all_cls:
            assert cls.lower() != "chrome-127.0.0.1__-default", f"Bare localhost collision in {ext_id}: {cls}"
            low = cls.lower()
            assert low not in seen_all_classes, f"Class {cls} collides between {seen_all_classes[low]} and {ext_id}"
            seen_all_classes[low] = ext_id

        validated.append(norm)

    # Compile all bundled manifests into 95-awnix-extensions.conf in an isolated fake home
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    out_conf = ext_reg.compile_hypr_rules(home=fake_home, reload=False, include_bundled=True)
    conf_bytes = out_conf.read_bytes()
    assert b"\r\n" not in conf_bytes
    conf_txt = conf_bytes.decode("utf-8")

    assert "chrome-127\\.0\\.0\\.1__-Default" not in conf_txt
    for norm in validated:
        assert f"# Extension: {norm['id']} (" in conf_txt
        escaped_app_id = ext_reg._escape_hypr_regex(norm["app_id"])
        assert escaped_app_id in conf_txt, f"Compiled rules missing {norm['app_id']} for {norm['id']}"


def test_core_apps_conf_deduplicated_and_preserves_essential_rules():
    raw = CORE_APPS_CONF.read_bytes()
    assert b"\r\n" not in raw
    txt = raw.decode("utf-8")

    # Duplicate static capture-studio windowrulev2 rules were removed in favor of 95-awnix-extensions.conf
    assert "95-awnix-extensions.conf" in txt
    assert "chrome-127\\.0\\.0\\.1__capture-studio-Default" not in txt
    assert "com\\.aitherium\\.AwnixMediaViewer" not in txt

    # Essential non-extension rules remain intact
    for required_rule in (
        "bind = SUPER ALT, 4, exec, $HOME/.local/bin/awnix-open-app",
        "windowrulev2 = tile, class:^(desk|Desk)$, initialTitle:^(AitherShell.*",
        "windowrulev2 = float, class:^(desk|Desk)$, initialTitle:^(.* — popped out)$",
        "windowrulev2 = float, class:^(desk|Desk)$, initialTitle:^(.*Aitheros Online.*)$",
        "layerrule = noanim, ^awnix-os-overlay$",
        "windowrulev2 = float, class:^(xdg-desktop-portal-gtk",
        "windowrulev2 = float, class:^(Tk|tk)$, title:^(AitherOS · .*)$",
    ):
        assert required_rule in txt, f"Missing preserved rule in 89-awnix-core-apps.conf: {required_rule}"


def test_hygiene_owned_files_and_manifests():
    owned = [
        HOST_BIN,
        LINUX_DIR / "awnix_extensions.py",
        EXT_BIN,
        CORE_APPS_CONF,
        Path(__file__).resolve(),
        *sorted(EXTENSIONS_DIR.glob("*.extension.json")),
    ]
    bad_home = "/" + "home" + "/" + "wzns"
    bad_rt = "/" + "run" + "/" + "user" + "/" + "1000"
    bad_brand = "Ae" + "ther"

    for p in owned:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert bad_home not in txt, f"Hardcoded user home in {p}"
        assert bad_rt not in txt, f"Hardcoded runtime dir in {p}"
        assert bad_brand.lower() not in txt.lower(), f"Disallowed spelling in {p}"
