"""Regression tests for apps/desk/vendor/aither-setup/aither-setup.py (AUI-03 & AUI-06)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
SETUP_DIR = REPO_ROOT / "apps" / "desk" / "vendor" / "aither-setup"
SETUP_PY = SETUP_DIR / "aither-setup.py"
SETUP_JSON = SETUP_DIR / "aither-setup.json"


def _load_setup_mod():
    loader = importlib.machinery.SourceFileLoader("aither_setup_vendor_mod", str(SETUP_PY))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_aither_setup_shebang_and_cli_self_test():
    raw = SETUP_PY.read_bytes()
    assert b"\r\n" not in raw, "aither-setup.py must use LF line endings"
    first_line = raw.splitlines()[0].decode("utf-8")
    assert first_line == "#!/usr/bin/env python3", f"Expected portable python3 shebang, got {first_line!r}"

    help_res = subprocess.run([sys.executable, str(SETUP_PY), "--help"], capture_output=True, text=True, check=False)
    assert help_res.returncode == 0, help_res.stderr
    assert "--seed" in help_res.stdout

    st_res = subprocess.run([sys.executable, str(SETUP_PY), "--self-test"], capture_output=True, text=True, check=False)
    assert st_res.returncode == 0, st_res.stdout + st_res.stderr
    assert "SELF-TEST: PASS" in st_res.stdout


def test_aither_setup_pack_slugs_and_legacy_alias():
    mod = _load_setup_mod()
    cat = json.loads(SETUP_JSON.read_text(encoding="utf-8"))
    assert cat["default_capability_profiles"] == ["aither-core"]
    assert "aither-core" in cat["capability_profiles"]
    assert "customer-core" not in cat["capability_profiles"]

    seed_default = {
        "user": {"name": "alice", "sudo": "nopasswd", "login_password": "locked"},
        "login": {"mode": "skip"},
        "inference": {"backend": "local"},
    }
    plan = mod.plan_from_seed(seed_default, cat)
    assert plan.login == "skip"
    assert plan.capability_profiles == ["aither-core"]
    assert mod.resolve_packs(cat, plan.capability_profiles) == [
        "aither-core", "core-tools", "core-skills", "secrets-pack"
    ]

    # Legacy alias customer-core still resolves cleanly
    seed_legacy = {**seed_default, "capability_packs": ["customer-core"]}
    plan_legacy = mod.plan_from_seed(seed_legacy, cat)
    assert plan_legacy.capability_profiles == ["aither-core"]
    assert mod.resolve_packs(cat, ["customer-core"]) == [
        "aither-core", "core-tools", "core-skills", "secrets-pack"
    ]


def test_aither_setup_sandboxed_offline_skip_login_execute(tmp_path: Path):
    mod = _load_setup_mod()
    cat = json.loads(SETUP_JSON.read_text(encoding="utf-8"))
    root = tmp_path / "sysroot"
    (root / "etc").mkdir(parents=True)
    (root / "etc" / "passwd").write_text("root:x:0:0:root:/root:/bin/bash\n", encoding="utf-8")
    (root / "etc" / "group").write_text("root:x:0:\nwheel:x:10:\n", encoding="utf-8")
    (root / "etc" / "shadow").write_text("root:*:19000:0:99999:7:::\n", encoding="utf-8")
    (root / "etc" / "hostname").write_text("testbox\n", encoding="utf-8")
    (root / "usr" / "local" / "bin").mkdir(parents=True)
    adk_bin = root / "usr" / "local" / "bin" / "adk"
    adk_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    adk_bin.chmod(0o755)

    ran: list[list[str]] = []

    def fake_runner(argv, input_text=None):
        ran.append(list(argv))
        cmd = argv[0] if argv else ""
        if cmd == "useradd":
            name = argv[-1]
            p = root / "etc" / "passwd"
            p.write_text(p.read_text(encoding="utf-8") + f"{name}:x:1000:1000::/home/{name}:/bin/bash\n", encoding="utf-8")
            (root / "home" / name).mkdir(parents=True, exist_ok=True)
        return 0, ""

    host = mod.Host(root=root, runner=fake_runner, is_wsl=False)
    seed = {
        "user": {"name": "alice", "sudo": "nopasswd", "login_password": "locked"},
        "login": {"mode": "skip"},
        "restore": False,
        "daemon": {"enable": True, "identity": "aither"},
        "capability_packs": ["aither-core"],
        "inference": {"backend": "local"},
    }
    plan = mod.plan_from_seed(seed, cat)

    class _ForbiddenIdP:
        base = "https://idp.aitherium.com"

        def start(self, *a, **kw):
            raise AssertionError("IdP must NOT be contacted when login.mode == 'skip'")

    mod.execute(host, plan, cat, _ForbiddenIdP())

    home = root / "home" / "alice"
    assert (home / ".config" / "aither" / "agent.env").is_file()
    packs_doc = json.loads((home / ".aither" / "packs.json").read_text(encoding="utf-8"))
    assert packs_doc["capability_profiles"] == ["aither-core"]
    assert "aither-core" in packs_doc["packs"]
    marker = json.loads((root / "var" / "lib" / "aither" / "setup.done").read_text(encoding="utf-8"))
    assert marker["signed_in"] is False
    unit = (home / ".config" / "systemd" / "user" / "aither-agent.service").read_text(encoding="utf-8")
    assert "--offline" in unit
