"""Verification suite for AitherOS flagship agent, studio, engine, game & AitherNet apps."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_agent_apps as apps_mod  # noqa: E402
import awnix_agent_apps_ui as ui_mod  # noqa: E402
import awnix_extensions as ext_reg  # noqa: E402

FLAGSHIP_IDS = (
    "atlas",
    "iris",
    "saga",
    "demi",
    "vera",
    "hera",
    "eusyra-studio",
    "darkmatter-engine",
    "dark-matters",
    "aithernet",
)

EXPECTED_LAUNCHERS = (
    "awnix-flagship-app",
    "awnix-atlas",
    "awnix-iris",
    "awnix-saga",
    "awnix-demi",
    "awnix-vera",
    "awnix-hera",
    "awnix-eusyra-studio",
    "awnix-darkmatter-engine",
    "awnix-darkmatters",
    "awnix-aithernet",
)

EXPECTED_DESKTOPS = (
    "atlas.desktop",
    "iris-media-studio.desktop",
    "saga-studio.desktop",
    "demi-forge.desktop",
    "vera-herald.desktop",
    "hera-wire.desktop",
    "eusyra-studio.desktop",
    "darkmatter-engine.desktop",
    "dark-matters.desktop",
    "aithernet.desktop",
)


def test_all_10_flagship_apps_registered_with_valid_manifests_launchers_and_desktops():
    for app_id in FLAGSHIP_IDS:
        assert app_id in apps_mod.FLAGSHIP_APPS
        mf_path = LINUX_DIR / "extensions" / f"{app_id}.extension.json"
        assert mf_path.is_file(), f"Missing manifest {mf_path}"
        doc = json.loads(mf_path.read_text(encoding="utf-8"))
        ok, errs, norm = ext_reg.validate_manifest(doc)
        assert ok and norm is not None, f"{app_id} manifest invalid: {errs}"
        assert norm["app_id"] == f"chrome-127.0.0.1__ext_{app_id}-Default"

    for exe in EXPECTED_LAUNCHERS:
        p = LINUX_DIR / exe
        assert p.is_file(), f"Missing launcher {p}"
        assert p.stat().st_mode & 0o111, f"Launcher not executable: {p}"

    for df in EXPECTED_DESKTOPS:
        p = LINUX_DIR / df
        assert p.is_file(), f"Missing desktop entry {p}"
        txt = p.read_text(encoding="utf-8")
        assert "saga.aitherium.com" not in txt, f"Dead saga.aitherium.com URL in {df}"
        assert ("Ae" + "ther").lower() not in txt.lower(), f"Forbidden spelling in {df}"


def test_all_10_flagship_html_pages_render_and_parse_valid_javascript(tmp_path: Path):
    node_bin = shutil.which("node")
    for app_id in FLAGSHIP_IDS:
        res = apps_mod.dispatch_http_get(f"/apps/{app_id}/", home=tmp_path)
        assert res is not None
        code, body, ctype = res
        assert code == 200
        assert "text/html" in ctype
        html = body.decode("utf-8")
        assert f'data-aither-app="{app_id}"' in html
        assert 'src="/api/aither/os-sdk.js"' in html
        assert ("Ae" + "ther").lower() not in html.lower()

        scripts = re.findall(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", html)
        inline = [s for s in scripts if s.strip()]
        assert inline, f"Expected inline <script> in {app_id}"
        if node_bin:
            js_file = tmp_path / f"{app_id}.js"
            js_file.write_text("\n".join(inline), encoding="utf-8")
            chk = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, text=True, check=False)
            assert chk.returncode == 0, f"JS syntax error in {app_id}: {chk.stderr}"


def test_flagship_catalog_and_state_and_local_persistence(tmp_path: Path):
    cat = apps_mod.dispatch_http_get("/api/apps/catalog", home=tmp_path)
    assert cat is not None and cat[0] == 200
    payload = json.loads(cat[1].decode("utf-8"))
    ids = {a["id"] for a in payload["apps"]}
    for app_id in FLAGSHIP_IDS:
        assert app_id in ids

    # Mock external HTTP / TCP probes so unit tests are fast and deterministic.
    with mock.patch.object(apps_mod, "_tcp_open", return_value=False), mock.patch.object(
        apps_mod, "_http_json", return_value={"ok": False, "status": 0, "error": "offline"}
    ), mock.patch.object(apps_mod, "_collect_mesh_peers", return_value=[]):
        for app_id in FLAGSHIP_IDS:
            code, st = apps_mod.get_app_state(app_id, home=tmp_path)
            assert code == 200 and st["ok"] is True

    # Saga project persistence
    code, s_res = apps_mod.dispatch_app_post(
        "saga",
        "api/projects",
        {"title": "Skyline Spire", "genre": "Sci-Fi", "premise": "A floating archive."},
        home=tmp_path,
    )
    assert code == 200 and s_res["ok"] is True
    assert (tmp_path / ".aither" / "saga" / "projects" / "skyline-spire.json").is_file()

    # Vera article persistence & Briefings export
    code, v_res = apps_mod.dispatch_app_post(
        "vera",
        "api/articles",
        {"title": "Spec Zero", "kind": "spec", "body": "# Spec Zero\n\nVerified."},
        home=tmp_path,
    )
    assert code == 200 and v_res["ok"] is True
    code, exp_res = apps_mod.dispatch_app_post(
        "vera",
        "api/export",
        {"id": "spec-zero", "title": "Spec Zero", "body": "# Spec Zero\n\nVerified."},
        home=tmp_path,
    )
    assert code == 200 and exp_res["ok"] is True
    assert (tmp_path / "Briefings" / "spec-zero.md").is_file()

    # Hera Decision Card gated broadcast
    code, h_res = apps_mod.dispatch_app_post(
        "hera",
        "api/broadcasts",
        {"title": "Launch Wire", "channels": ["discord", "wesyn"], "body": "All 10 apps live.", "gate_decision": True},
        home=tmp_path,
    )
    assert code == 200 and h_res["ok"] is True
    assert h_res["broadcast"]["status"] == "awaiting-decision"
    dec_id = h_res["broadcast"]["decision_id"]
    assert (tmp_path / ".aither" / "decisions" / f"{dec_id}.json").is_file()

    # Agentic chat reports honest error when both :10001 and Fusion :8150 are offline
    with mock.patch.object(apps_mod, "_http_json", return_value={"ok": False, "status": 0, "error": "connection refused"}):
        c_code, c_res = apps_mod.agent_chat_send("atlas", {"message": "status"}, home=tmp_path)
        assert c_code == 502 and c_res["ok"] is False

    # Agentic chat fails over to Fusion Router (:8150) when :10001 reports a wedged inflight turn
    def _fake_failover(url, **_kw):
        if url.endswith("/health"):
            return {"ok": True, "status": 200, "data": {"chat": {"inflight": 1, "oldest_age_s": 42.0}}}
        if url.endswith("/v1/chat/completions"):
            return {"ok": True, "status": 200, "data": {"model": "aitherzeal-35b-dgx", "choices": [{"message": {"content": "Fusion standby online."}}]}}
        return {"ok": False, "status": 503, "error": "should skip wedged primary"}

    with mock.patch.object(apps_mod, "_http_json", side_effect=_fake_failover):
        f_code, f_res = apps_mod.agent_chat_send("atlas", {"message": "status"}, home=tmp_path)
        assert f_code == 200 and f_res["ok"] is True
        assert f_res["reply"] == "Fusion standby online."
        assert "fusion-router" in f_res["model"]

    with mock.patch.object(apps_mod, "_http_json", return_value={"ok": True, "status": 200, "data": {"reply": "All nodes green.", "model": "local-test"}}):
        c_code, c_res = apps_mod.agent_chat_send("atlas", {"message": "status"}, home=tmp_path)
        assert c_code == 200 and c_res["ok"] is True and c_res["reply"] == "All nodes green."


def test_flagship_launcher_check_runtime_and_dry_run():
    for app_id in FLAGSHIP_IDS:
        r = subprocess.run(
            [sys.executable, str(LINUX_DIR / "awnix-flagship-app"), app_id, "--check-runtime"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert r.returncode == 0, f"--check-runtime failed for {app_id}: {r.stderr}"
        doc = json.loads(r.stdout)
        assert doc["ok"] is True and doc["app_id"] == app_id

        d = subprocess.run(
            [sys.executable, str(LINUX_DIR / "awnix-flagship-app"), app_id, "--dry-run"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert d.returncode == 0
        ddoc = json.loads(d.stdout)
        assert ddoc["url"] == f"http://127.0.0.1:9446/apps/{app_id}/"
        assert "--id" in ddoc["cmd"] and app_id in ddoc["cmd"]


def test_hygiene_flagship_files():
    bad_home = "/" + "home" + "/" + "wzns"
    bad_rt = "/" + "run" + "/" + "user" + "/" + "1000"
    bad_brand = "Ae" + "ther"
    files = [
        LINUX_DIR / "awnix_agent_apps.py",
        LINUX_DIR / "awnix_agent_apps_ui.py",
        LINUX_DIR / "awnix-flagship-app",
        Path(__file__).resolve(),
    ]
    for p in files:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {p}"
        txt = raw.decode("utf-8")
        assert bad_home not in txt, f"Hardcoded home in {p}"
        assert bad_rt not in txt, f"Hardcoded runtime dir in {p}"
        assert bad_brand.lower() not in txt.lower(), f"Forbidden spelling in {p}"
