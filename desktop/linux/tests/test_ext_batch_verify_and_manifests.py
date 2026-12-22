"""Tests for Track C2: batch `--all` verify/sign CLI & API, release CI awseal Ed25519
manifest signing, expanded core bundled manifests, and deduplicated 89-awnix-core-apps.conf."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest import mock

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_extensions as ext_reg  # noqa: E402


EXT_BIN = LINUX_DIR / "awnix-ext"
EXTENSIONS_DIR = LINUX_DIR / "extensions"
CORE_APPS_CONF = LINUX_DIR / "hypr-conf.d" / "89-awnix-core-apps.conf"
PUBLISH_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "publish-awpack.yml"
CHECK_WORKFLOWS_JS = REPO_ROOT / "apps" / "desk" / "scripts" / "check-workflows.cjs"

ORIGINAL_CORE_IDS = (
    "capture-bar",
    "capture-studio",
    "control-center",
    "doctor",
    "manual",
    "mission-control",
    "record-studio",
    "strata-files",
    "theme-studio",
)

NEW_WAVE_CORE_IDS = (
    "aither-boards",
    "aither-browser",
    "aither-chat",
    "aither-console",
    "aither-desktop",
    "aither-keyhud",
    "aither-palette",
    "aither-search",
    "aither-shell",
    "aither-support",
    "aither-voice",
)

FLAGSHIP_AGENT_STUDIO_IDS = (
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


def _sample_manifest(ext_id: str, **overrides: Any) -> Dict[str, Any]:
    doc: Dict[str, Any] = {
        "schema": 1,
        "id": ext_id,
        "name": f"Test {ext_id}",
        "role": "app",
        "runtime": "web-host",
        "entry": "awnix-media-viewer",
        "capabilities": ["theme", "clipboard"],
        "requires": [{"cmd": "python3"}],
        "smoke_cmd": [sys.executable, "-c", "print('ok')"],
    }
    doc.update(overrides)
    return doc


def _cli_env(home: Path, **extra: str) -> Dict[str, str]:
    env = dict(os.environ)
    env["HOME"] = str(home)
    env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
    env.update(extra)
    return env


# ── 1. Batch `--all` Verify & Sign CLI + Library API ─────────────────────────


def test_verify_all_cli_and_api_pass_fail_and_arg_validation(tmp_path: Path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    env = _cli_env(fake_home)

    # Register two healthy user extensions
    for eid in ("alpha-ext", "beta-ext"):
        reg = ext_reg.register_extension(
            _sample_manifest(eid),
            verify=True,
            home=fake_home,
            reload_hypr=False,
            include_bundled=False,
        )
        assert reg["ok"] is True, reg

    # Argument validation: neither <id> nor --all fails with exit 2 and valid JSON
    r_none = subprocess.run(
        [sys.executable, str(EXT_BIN), "verify", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_none.returncode == 2
    assert json.loads(r_none.stdout)["ok"] is False

    # Argument validation: both <id> and --all fails with exit 2 and valid JSON
    r_both = subprocess.run(
        [sys.executable, str(EXT_BIN), "verify", "alpha-ext", "--all", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_both.returncode == 2
    assert json.loads(r_both.stdout)["ok"] is False

    # Batch verify --all --user-only --json passes deterministically
    r_ok = subprocess.run(
        [sys.executable, str(EXT_BIN), "verify", "--all", "--user-only", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    doc = json.loads(r_ok.stdout)
    assert doc["ok"] is True
    assert doc["all"] is True
    assert doc["total"] == 2
    assert doc["passed"] == 2
    assert doc["failed"] == 0
    assert [r["id"] for r in doc["results"]] == ["alpha-ext", "beta-ext"]

    # Human output also prints summary cleanly
    r_txt = subprocess.run(
        [sys.executable, str(EXT_BIN), "verify", "--all", "--user-only"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[PASS] alpha-ext" in r_txt.stdout
    assert "[PASS] beta-ext" in r_txt.stdout
    assert "Summary: 2/2 passed (0 failed)" in r_txt.stdout

    # Break beta-ext smoke_cmd on disk and add a corrupt manifest -> verify --all fails closed while still reporting all
    beta_mf = ext_reg.extension_manifest_path("beta-ext", fake_home)
    beta_data = json.loads(beta_mf.read_text(encoding="utf-8"))
    beta_data["smoke_cmd"] = [sys.executable, "-c", "import sys; sys.exit(4)"]
    beta_mf.write_text(json.dumps(beta_data, indent=2) + "\n", encoding="utf-8")

    corrupt_dir = ext_reg.extensions_dir(fake_home) / "corrupt-ext"
    corrupt_dir.mkdir(parents=True, exist_ok=True)
    (corrupt_dir / "extension.json").write_text("{not valid json\n", encoding="utf-8")

    r_fail = subprocess.run(
        [sys.executable, str(EXT_BIN), "verify", "--all", "--user-only", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_fail.returncode == 1
    fail_doc = json.loads(r_fail.stdout)
    assert fail_doc["ok"] is False
    assert fail_doc["total"] == 3
    assert fail_doc["passed"] == 1
    assert fail_doc["failed"] == 2
    by_id = {r["id"]: r for r in fail_doc["results"]}
    assert by_id["alpha-ext"]["ok"] is True
    assert by_id["beta-ext"]["ok"] is False
    assert by_id["corrupt-ext"]["ok"] is False


def test_sign_all_cli_and_verify_all_require_signed_roundtrip(tmp_path: Path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    env = _cli_env(fake_home)

    for eid in ("gamma-ext", "delta-ext"):
        reg = ext_reg.register_extension(
            _sample_manifest(eid),
            verify=True,
            home=fake_home,
            reload_hypr=False,
            include_bundled=False,
        )
        assert reg["ok"] is True

    # Argument validation for sign
    r_none = subprocess.run(
        [sys.executable, str(EXT_BIN), "sign", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_none.returncode == 2
    assert json.loads(r_none.stdout)["ok"] is False

    r_both = subprocess.run(
        [sys.executable, str(EXT_BIN), "sign", "gamma-ext", "--all", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r_both.returncode == 2
    assert json.loads(r_both.stdout)["ok"] is False

    awseal_bin = shutil.which("awseal")
    if awseal_bin:
        key_file = tmp_path / "batch-signing.key"
        subprocess.run([awseal_bin, "keygen", "--path", str(key_file)], check=True, capture_output=True, text=True)

        # Before signing: verify --all --user-only --require-signed fails closed on both
        r_pre = subprocess.run(
            [sys.executable, str(EXT_BIN), "verify", "--all", "--user-only", "--require-signed", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_pre.returncode == 1
        pre_doc = json.loads(r_pre.stdout)
        assert pre_doc["ok"] is False and pre_doc["failed"] == 2

        # Batch sign --all
        r_sign = subprocess.run(
            [
                sys.executable,
                str(EXT_BIN),
                "sign",
                "--all",
                "--key-path",
                str(key_file),
                "--signer",
                "ci-batch",
                "--json",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        sign_doc = json.loads(r_sign.stdout)
        assert sign_doc["ok"] is True
        assert sign_doc["all"] is True
        assert sign_doc["total"] == 2
        assert sign_doc["signed"] == 2
        assert sign_doc["failed"] == 0
        assert [r["id"] for r in sign_doc["results"]] == ["delta-ext", "gamma-ext"]
        for item in sign_doc["results"]:
            assert Path(item["sig_path"]).is_file()
            assert item["provenance"]["signer"] == "ci-batch"

        # After batch sign: verify --all --user-only --require-signed passes!
        r_post = subprocess.run(
            [sys.executable, str(EXT_BIN), "verify", "--all", "--user-only", "--require-signed", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        post_doc = json.loads(r_post.stdout)
        assert post_doc["ok"] is True and post_doc["passed"] == 2 and post_doc["failed"] == 0
        for item in post_doc["results"]:
            assert item["signature"]["status"] == "verified"

        # Tamper with delta-ext -> verify --all catches only delta-ext fail-closed
        delta_mf = ext_reg.extension_manifest_path("delta-ext", fake_home)
        tampered = json.loads(delta_mf.read_text(encoding="utf-8"))
        tampered["capabilities"].append("notify")
        delta_mf.write_text(json.dumps(tampered, indent=2) + "\n", encoding="utf-8")

        r_tamp = subprocess.run(
            [sys.executable, str(EXT_BIN), "verify", "--all", "--user-only", "--require-signed", "--json"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert r_tamp.returncode == 1
        tamp_doc = json.loads(r_tamp.stdout)
        by_id = {r["id"]: r for r in tamp_doc["results"]}
        assert by_id["delta-ext"]["ok"] is False
        assert by_id["delta-ext"]["signature"]["ok"] is False
        assert by_id["gamma-ext"]["ok"] is True
    else:
        # Mocked fallback when awseal binary is absent on CI runners
        pub_hex = "b" * 64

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
            res = ext_reg.sign_all_extensions(home=fake_home, signer="mock-batch")
            assert res["ok"] is True and res["total"] == 2 and res["signed"] == 2 and res["failed"] == 0


def test_sign_bundled_manifests_ed25519_and_fork_pr_unsigned_fallback(tmp_path: Path):
    pytest.importorskip("cryptography")
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    # 1. Fail-closed when no key and allow_unsigned_fallback=False
    out_fail = tmp_path / "fail-out"
    res_fail = ext_reg.sign_bundled_manifests(EXTENSIONS_DIR, out_fail, key_hex=None, allow_unsigned_fallback=False)
    assert res_fail["ok"] is False

    # 2. Graceful unsigned fallback on fork PRs without secrets
    out_fork = tmp_path / "fork-out"
    res_fork = ext_reg.sign_bundled_manifests(EXTENSIONS_DIR, out_fork, key_hex=None, allow_unsigned_fallback=True)
    assert res_fork["ok"] is True
    assert res_fork["signed"] is False
    assert res_fork["fallback"] == "unsigned_no_secret"
    assert res_fork["count"] == len(list(EXTENSIONS_DIR.glob("*.extension.json")))
    for item in res_fork["results"]:
        mf_p = Path(item["manifest_path"])
        assert mf_p.is_file()
        assert not (mf_p.parent / "awseal.json").exists()

    # 3. Real Ed25519 signing from 32-byte raw hex seed (same format as AITHER_PACK_SIGNING_KEY)
    priv = Ed25519PrivateKey.generate()
    seed_hex = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    ).hex()
    expected_pub = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    ).hex()

    out_signed = tmp_path / "signed-out"
    res_signed = ext_reg.sign_bundled_manifests(
        EXTENSIONS_DIR,
        out_signed,
        key_hex=seed_hex,
        signer="aitheros-ui-release",
        created="2026-12-22T00:00:00+00:00",
        meta={"channel": "beta"},
        allow_unsigned_fallback=True,
    )
    assert res_signed["ok"] is True
    assert res_signed["signed"] is True
    assert res_signed["public_key"] == expected_pub
    assert res_signed["count"] >= 18

    awseal_bin = shutil.which("awseal")
    for item in res_signed["results"]:
        mf_p = Path(item["manifest_path"])
        sig_p = Path(item["sig_path"])
        assert mf_p.is_file() and sig_p.is_file()
        assert b"\r\n" not in mf_p.read_bytes()
        assert b"\r\n" not in sig_p.read_bytes()
        seal_doc = json.loads(sig_p.read_text(encoding="utf-8"))
        assert seal_doc["version"] == 1
        assert seal_doc["public_key"] == expected_pub
        assert seal_doc["subject"] == item["id"]
        assert list(seal_doc["files"].keys()) == ["extension.json"]

        # When awseal CLI is available on the host, prove full cryptographic interoperability!
        if awseal_bin:
            ver = ext_reg.verify_extension_signature(mf_p, require_signed=True, expect_key=expected_pub)
            assert ver["ok"] is True and ver["status"] == "verified", f"{item['id']} failed awseal verify: {ver}"


# ── 2. Expanded Core Bundled Manifests & Deduplication vs 89-awnix-core-apps ─


def test_expanded_bundled_manifests_count_validity_uniqueness_and_hypr_compilation(tmp_path: Path):
    manifest_files = sorted(EXTENSIONS_DIR.glob("*.extension.json"))
    found_ids = [p.name.removesuffix(".extension.json") for p in manifest_files]

    assert len(manifest_files) >= 30, f"Expected >= 30 bundled core + flagship manifests, found {len(manifest_files)}: {found_ids}"
    for req_id in (*ORIGINAL_CORE_IDS, *NEW_WAVE_CORE_IDS, *FLAGSHIP_AGENT_STUDIO_IDS):
        assert req_id in found_ids, f"Missing expected core/flagship manifest: {req_id}.extension.json"

    seen_ids: set[str] = set()
    seen_classes: Dict[str, str] = {}
    validated: List[Dict[str, Any]] = []

    for mf in manifest_files:
        raw = mf.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {mf}"
        data = json.loads(raw.decode("utf-8"))
        ok, errs, norm = ext_reg.validate_manifest(data)
        assert ok and norm is not None, f"{mf.name} failed validation: {errs}"
        assert mf.name == f"{norm['id']}.extension.json"

        eid = norm["id"]
        assert eid not in seen_ids, f"Duplicate id: {eid}"
        seen_ids.add(eid)

        for cls in [norm["app_id"]] + list(norm.get("alt_classes") or []):
            low = cls.lower()
            assert low not in seen_classes, f"Class '{cls}' collides between {seen_classes[low]} and {eid}"
            seen_classes[low] = eid
        validated.append(norm)

    # Compile all bundled manifests into 95-awnix-extensions.conf and inspect rule syntax
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    conf_path = ext_reg.compile_hypr_rules(home=fake_home, reload=False, include_bundled=True)
    conf_bytes = conf_path.read_bytes()
    assert b"\r\n" not in conf_bytes
    conf_text = conf_bytes.decode("utf-8")

    # Every compiled windowrulev2 line must be well-formed with valid class regex and no stray \- escapes
    compiled_rules = [ln.strip() for ln in conf_text.splitlines() if ln.strip().startswith("windowrulev2")]
    assert len(compiled_rules) >= len(validated) * 2
    assert len(compiled_rules) == len(set(compiled_rules)), "Duplicate windowrulev2 lines inside 95-awnix-extensions.conf"
    for rule in compiled_rules:
        assert r"\-" not in rule, f"Invalid RE2 escape in compiled rule: {rule}"
        assert ", class:^(" in rule and rule.endswith(")$"), f"Malformed windowrulev2 matcher: {rule}"
        m = re.search(r"class:\^\((.+)\)\$$", rule)
        assert m is not None
        re.compile(f"^({m.group(1)})$")

    # Every non-service manifest compiles rules matching its app_id and all alt_classes
    for norm in validated:
        if norm["role"] == "service":
            continue
        assert f"# Extension: {norm['id']} (" in conf_text
        for cls in [norm["app_id"]] + list(norm.get("alt_classes") or []):
            assert ext_reg._escape_hypr_regex(cls) in conf_text, f"Missing class {cls} in compiled rules"

    # Zero duplicate rules or overlapping class matchers against 89-awnix-core-apps.conf
    core_bytes = CORE_APPS_CONF.read_bytes()
    assert b"\r\n" not in core_bytes
    core_text = core_bytes.decode("utf-8")
    core_rules = [ln.strip() for ln in core_text.splitlines() if ln.strip().startswith("windowrulev2")]
    assert len(core_rules) == len(set(core_rules)), "Internal duplicate windowrulev2 lines in 89-awnix-core-apps.conf"

    overlap_lines = set(compiled_rules) & set(core_rules)
    assert not overlap_lines, f"Duplicate windowrulev2 rules shared between 89-awnix-core-apps.conf and 95-awnix-extensions.conf: {overlap_lines}"

    # Verify none of the literal extension app_id/alt_classes appear as a class matcher in 89-awnix-core-apps.conf
    core_class_matchers = re.findall(r"class:\^\(([^)]+)\)\$", core_text)
    core_class_regexes = [re.compile(f"^({pat})$") for pat in core_class_matchers]
    for cls, owner in seen_classes.items():
        for idx, cre in enumerate(core_class_regexes):
            assert not cre.match(cls), (
                f"Extension '{owner}' class '{cls}' overlaps static rule class:^({core_class_matchers[idx]})$ "
                f"in 89-awnix-core-apps.conf"
            )


# ── 3. Workflow YAML Validity & Release Signing Integration ──────────────────


def test_publish_awpack_workflow_yaml_validity_and_extension_signing():
    assert PUBLISH_WORKFLOW.is_file()
    raw = PUBLISH_WORKFLOW.read_bytes()
    assert b"\r\n" not in raw, "CRLF detected in publish-awpack.yml"
    text = raw.decode("utf-8")

    doc = yaml.safe_load(text)
    assert isinstance(doc, dict)
    assert doc.get("name") == "Publish awpack UI Bundle"
    jobs = doc.get("jobs") or {}
    assert "build-sign-publish" in jobs

    steps = jobs["build-sign-publish"]["steps"]
    sign_step = next((s for s in steps if s.get("id") == "sign_extensions"), None)
    assert sign_step is not None, "Missing sign_extensions step in publish-awpack.yml"
    assert sign_step["env"]["AITHER_PACK_SIGNING_KEY"] == "${{ secrets.AITHER_PACK_SIGNING_KEY }}"
    assert "sign_bundled_manifests" in sign_step["run"]
    assert "allow_unsigned_fallback=True" in sign_step["run"]

    build_step = next((s for s in steps if s.get("id") == "build"), None)
    assert build_step is not None
    assert "signed-extensions" in build_step["run"]
    assert '"extensions"' in build_step["run"]

    # Run repo's static W001/W002 workflow gate when Node.js is available
    node_bin = shutil.which("node")
    if node_bin and CHECK_WORKFLOWS_JS.is_file():
        res = subprocess.run([node_bin, str(CHECK_WORKFLOWS_JS)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"check-workflows.cjs failed: {res.stdout}\n{res.stderr}"


def test_hygiene_no_forbidden_literals_in_new_manifests_and_test():
    bad_home = "/" + "home" + "/" + "wzns"
    bad_rt = "/" + "run" + "/" + "user" + "/" + "1000"
    bad_brand = "Ae" + "ther"
    files = [
        Path(__file__).resolve(),
        PUBLISH_WORKFLOW,
        CORE_APPS_CONF,
        *sorted(EXTENSIONS_DIR.glob("*.extension.json")),
    ]
    for p in files:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        txt = raw.decode("utf-8")
        assert bad_home not in txt, f"Hardcoded home path in {p}"
        assert bad_rt not in txt, f"Hardcoded runtime dir in {p}"
        assert bad_brand.lower() not in txt.lower(), f"Disallowed spelling in {p}"
