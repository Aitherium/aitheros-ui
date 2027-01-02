"""Comprehensive headless test suite for Pure HomeOS & Seamless In-Place Upgrade Path.

Covers:
  1. Canonical /etc/awnix/edition.json schema detection (edition="homeos" / os_tier="homeos")
     across awnix_tier_profiles.py, aither-desktop, awnix-oobe, awnix-fleet-checkin, and
     awnix-hearth-desktop (:47942).
  2. Pure HomeOS First-Boot OOBE (awnix-oobe + oobe-web/oobe.js) warm family defaults,
     /api/bootstrap pure_homeos metadata, and subtle non-pushy upgrade note.
  3. Fleet-checkin & autostart isolation (awnix-fleet-checkin + aither-desktop) so Pure
     HomeOS machines never silently enable dev/enterprise/UprizeOS/FAIRIES services or
     sync heavy dev planes, while unlocking cleanly once the user upgrades.
  4. Full 4-tier in-place upgrade ladder (HomeOS -> AitherOS -> UprizeOS -> FAIRIES),
     awnix-edition-upgrade CLI integration, bootc switch fallback, graceful unprivileged
     fallback, 100% user data preservation, and reversible return to HomeOS.
  5. Live loopback :47942 API (/api/tier/capabilities, GET/POST /api/tier/upgrade,
     POST /api/tier/rollback) with strict Host/Origin/Sec-Fetch-Site 403, 415, 400, 405
     guards, plus Hearth Settings Upgrade Edition UI & JS/CSS hygiene checks.
"""
from __future__ import annotations

import base64
import http.client
import importlib.machinery
import importlib.util
import json
import os
import py_compile
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
TIER_PROFILES_PY = LINUX_DIR / "awnix_tier_profiles.py"
AITHER_DESKTOP_BIN = LINUX_DIR / "aither-desktop"
OOBE_BIN = LINUX_DIR / "awnix-oobe"
CHECKIN_BIN = LINUX_DIR / "awnix-fleet-checkin"
HEARTH_DESKTOP_BIN = LINUX_DIR / "awnix-hearth-desktop"
OOBE_WEB_DIR = LINUX_DIR / "oobe-web"
HEARTH_WEB_DIR = LINUX_DIR / "hearth-web"


def _load_script_module(name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_pure_homeos_edition(path: Path, **overrides: Any) -> Path:
    doc: Dict[str, Any] = {
        "schema": 1,
        "edition": "homeos",
        "os_tier": "homeos",
        "ui_shell": "hearth",
        "label": "HomeOS",
        "variant": "awnix-homeos",
        "bootc_image": "ghcr.io/aitherium/awnix-homeos:stable",
        "upgradable": True,
        "upgrade_targets": ["aitheros", "uprizeos", "fairies"],
        "upgrade_images": {
            "homeos": "ghcr.io/aitherium/awnix-homeos:stable",
            "aitheros": "ghcr.io/aitherium/awnix:stable",
            "uprizeos": "ghcr.io/aitherium/awnix:stable",
            "fairies": "ghcr.io/aitherium/awnix-ai:stable",
        },
        "upgrade_helper": "awnix-edition-upgrade",
        "default_channel": "stable",
    }
    doc.update(overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    return path


class _TestEd25519Signer:
    """In-test Ed25519 signer supporting cryptography with stdlib + OpenSSL CLI fallback."""

    def __init__(self, workdir: Path, name: str = "test-ed25519") -> None:
        self._crypto_key: Any = None
        self._priv_pem_path: Optional[Path] = None
        self.pub_pem: bytes = b""
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

            key = Ed25519PrivateKey.generate()
            self._crypto_key = key
            self.pub_pem = key.public_key().public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            return
        except ImportError:
            pass

        openssl_bin = shutil.which("openssl")
        assert openssl_bin, "Neither cryptography nor openssl CLI is available for Ed25519 test keygen"
        priv_p = workdir / f"{name}-priv.pem"
        pub_p = workdir / f"{name}-pub.pem"
        subprocess.run([openssl_bin, "genpkey", "-algorithm", "ED25519", "-out", str(priv_p)], check=True, capture_output=True)
        subprocess.run([openssl_bin, "pkey", "-in", str(priv_p), "-pubout", "-out", str(pub_p)], check=True, capture_output=True)
        self._priv_pem_path = priv_p
        self.pub_pem = pub_p.read_bytes()

    def sign(self, data: bytes) -> bytes:
        if self._crypto_key is not None:
            return bytes(self._crypto_key.sign(data))
        openssl_bin = shutil.which("openssl")
        assert openssl_bin and self._priv_pem_path is not None
        with tempfile.TemporaryDirectory(prefix="test-ed25519-sign-") as td:
            td_p = Path(td)
            in_p = td_p / "in.bin"
            sig_p = td_p / "sig.bin"
            in_p.write_bytes(data)
            subprocess.run(
                [openssl_bin, "pkeyutl", "-sign", "-inkey", str(self._priv_pem_path), "-rawin", "-in", str(in_p), "-out", str(sig_p)],
                check=True,
                capture_output=True,
            )
            return sig_p.read_bytes()


def _isolate_and_optionally_sign_license(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    home: Optional[Path] = None,
    *,
    tier: Optional[str] = "sovereign",
) -> Tuple[Path, _TestEd25519Signer]:
    """Isolate license paths in tmp_path and optionally install a real test-signed Ed25519 license."""
    priv = _TestEd25519Signer(tmp_path, "test-license")
    pub_p = tmp_path / "test-license-pubkey.pem"
    pub_p.write_bytes(priv.pub_pem)
    monkeypatch.setenv("AITHER_LICENSE_PUBKEY_PATH", str(pub_p))
    monkeypatch.setenv("AITHER_LICENSE_STATUS_PATH", str(tmp_path / "missing-status.json"))
    monkeypatch.setenv("AITHER_APPLIANCE_LICENSE_PATH", str(tmp_path / "missing-appliance.lic"))

    if home is not None and tier:
        payload_bytes = json.dumps(
            {
                "lic_id": f"test-lic-{tier}",
                "tier": tier,
                "entitlements": {"appliance_tier": tier},
                "exp": int(time.time()) + 86400,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        sig = priv.sign(payload_bytes)
        env_doc = {
            "payload": base64.b64encode(payload_bytes).decode("ascii"),
            "signature": sig.hex(),
        }
        lic_p = home / ".aither" / "license.json"
        lic_p.parent.mkdir(parents=True, exist_ok=True)
        lic_p.write_text(json.dumps(env_doc, indent=2) + "\n", encoding="utf-8")
    return pub_p, priv


def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    body: Optional[Any] = None,
    headers: Optional[Dict[str, str]] = None,
    raw_body: Optional[bytes] = None,
) -> Tuple[int, Dict[str, Any], Dict[str, str]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    hdrs: Dict[str, str] = {"Host": f"127.0.0.1:{port}"}
    payload: Optional[bytes] = None
    if raw_body is not None:
        payload = raw_body
    elif body is not None:
        payload = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    try:
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except Exception:
            parsed = {"raw": raw}
        return resp.status, (parsed if isinstance(parsed, dict) else {"data": parsed}), dict(resp.getheaders())
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 1. Edition Detection & Tier Profiles Upgrade Engine
# ---------------------------------------------------------------------------


def test_pure_homeos_edition_detection_and_active_tier_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    atp = _load_script_module("atp_pure_homeos_t1", TIER_PROFILES_PY)
    ed_p = _write_pure_homeos_edition(tmp_path / "etc" / "awnix" / "edition.json")
    home = tmp_path / "home"
    home.mkdir()

    # Absent edition.json -> preserves legacy default ("aitheros")
    missing_ed = atp.read_system_edition(edition_path=tmp_path / "does-not-exist.json")
    assert missing_ed["present"] is False
    assert missing_ed["is_pure_homeos"] is False
    assert atp.read_active_tier(home=home, edition_path=tmp_path / "does-not-exist.json")["tier"] == "aitheros"

    # Present Pure HomeOS edition.json (edition == "homeos") -> resolves to hearth / homeos
    ed = atp.read_system_edition(edition_path=ed_p)
    assert ed["present"] is True
    assert ed["is_pure_homeos"] is True
    assert ed["edition"] == "homeos"
    assert ed["os_tier"] == "homeos"
    assert ed["ui_shell"] == "hearth"
    assert ed["variant"] == "awnix-homeos"
    assert ed["bootc_image"] == "ghcr.io/aitherium/awnix-homeos:stable"
    assert ed["upgrade_targets"] == ["aitheros", "uprizeos", "fairies"]
    assert ed["upgrade_images"]["aitheros"] == "ghcr.io/aitherium/awnix:stable"
    assert ed["upgrade_images"]["fairies"] == "ghcr.io/aitherium/awnix-ai:stable"
    assert ed["default_channel"] == "stable"

    act = atp.read_active_tier(home=home, edition_path=ed_p)
    assert act["tier"] == "hearth"
    assert act["os_tier"] == "homeos"
    assert act["is_pure_homeos"] is True
    assert atp.is_homeos_isolated(home=home, edition_path=ed_p) is True

    # Also detects os_tier == "homeos" even if edition key is omitted
    ed_p2 = tmp_path / "etc" / "awnix" / "edition_tier_only.json"
    ed_p2.write_text(json.dumps({"schema": 1, "os_tier": "homeos"}), encoding="utf-8")
    assert atp.is_pure_homeos_edition(edition_path=ed_p2) is True
    assert atp.read_active_tier(home=home, edition_path=ed_p2)["tier"] == "hearth"

    # Env override AWNIX_EDITION_JSON_PATH works transparently
    monkeypatch.setenv("AWNIX_EDITION_JSON_PATH", str(ed_p))
    assert atp.is_pure_homeos_edition() is True
    assert atp.read_active_tier(home=home)["tier"] == "hearth"


def test_full_four_tier_upgrade_ladder_data_preservation_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    atp = _load_script_module("atp_pure_homeos_t2", TIER_PROFILES_PY)
    ed_p = _write_pure_homeos_edition(tmp_path / "etc" / "awnix" / "edition.json")
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    _isolate_and_optionally_sign_license(tmp_path, monkeypatch, home, tier="sovereign")
    user_note = home / "Documents" / "family-recipes.md"
    user_note.write_text("# Grandma's Pasta\n", encoding="utf-8")

    # Seed custom user keys in desktop.json + completed onboarding-state.json
    desk_p = home / ".config" / "awnix" / "desktop.json"
    desk_p.parent.mkdir(parents=True, exist_ok=True)
    desk_p.write_text(
        json.dumps({"ui_shell": "hearth", "os_tier": "homeos", "custom_user_bookmark": "keep-me-safe"}) + "\n",
        encoding="utf-8",
    )
    ob_p = home / ".config" / "awnix" / "onboarding-state.json"
    ob_p.write_text(
        json.dumps({"schema": 1, "completed_at": "2027-01-01T00:00:00Z", "preferred_tier": "hearth"}) + "\n",
        encoding="utf-8",
    )

    # Reject invalid targets & invalid channels cleanly
    bad_plan = atp.build_upgrade_plan("not-a-real-tier", home=home, edition_path=ed_p)
    assert bad_plan["ok"] is False and bad_plan["error"] == "invalid_target_tier"
    bad_ch = atp.build_upgrade_plan("aitheros", home=home, edition_path=ed_p, channel="nightly")
    assert bad_ch["ok"] is False and bad_ch["error"] == "invalid_channel"

    # Dry-run plan HomeOS -> AitherOS on beta channel
    plan = atp.build_upgrade_plan("aitheros", home=home, edition_path=ed_p, channel="beta")
    assert plan["ok"] is True
    assert plan["from_tier"] == "hearth"
    assert plan["target_tier"] == "aitheros"
    assert plan["direction"] == "upgrade"
    assert plan["needs_bootc_rebase"] is True
    assert plan["target_image"] == "ghcr.io/aitherium/awnix:beta"
    assert "opencopilot" in plan["newly_unlocked_engines"]
    assert plan["preserves_user_data"] is True
    assert plan["reversible"] is True

    # Dry-run execute must not mutate desktop.json
    dry_res = atp.execute_tier_upgrade("aitheros", home=home, edition_path=ed_p, dry_run=True)
    assert dry_res["ok"] is True and dry_res["dry_run"] is True and dry_res["applied"] is False
    assert json.loads(desk_p.read_text(encoding="utf-8"))["ui_shell"] == "hearth"

    # Real upgrade via mock awnix-edition-upgrade CLI (matching #330 JSON response contract)
    fake_helper = tmp_path / "bin" / "awnix-edition-upgrade"
    fake_helper.parent.mkdir(parents=True, exist_ok=True)
    fake_helper.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_helper.chmod(fake_helper.stat().st_mode | stat.S_IXUSR)
    ed_with_helper = _write_pure_homeos_edition(
        tmp_path / "etc" / "awnix" / "edition_helper.json",
        upgrade_helper=str(fake_helper),
    )

    cmds_seen: List[List[str]] = []
    shells_applied: List[str] = []

    def _mock_run(argv: List[str], timeout: float = 30.0) -> Tuple[int, str, str]:
        cmds_seen.append(list(argv))
        if Path(argv[0]).name == "awnix-edition-upgrade":
            assert "--reboot" not in argv, "Upgrade must NEVER force an automatic reboot"
            tgt = argv[argv.index("--target") + 1] if "--target" in argv else "aitheros"
            img = "ghcr.io/aitherium/awnix-ai:stable" if tgt == "fairies" else "ghcr.io/aitherium/awnix:stable"
            return (
                0,
                json.dumps({
                    "ok": True,
                    "action": "upgrade",
                    "from_edition": "homeos",
                    "target_tier": tgt,
                    "target_shell": tgt,
                    "target_image": img,
                    "needs_bootc_rebase": True,
                    "bootc_staged": True,
                    "reboot_required": True,
                    "dry_run": False,
                    "reversible": True,
                    "rollback_target": "homeos",
                    "message": f"Staged {img} via bootc switch",
                    "error": "",
                }),
                "",
            )
        return (0, "ok", "")

    # Step 1: HomeOS -> AitherOS
    r1 = atp.execute_tier_upgrade(
        "aitheros",
        home=home,
        edition_path=ed_with_helper,
        run_cmd=_mock_run,
        apply_shell_fn=lambda sh: shells_applied.append(sh) or True,
    )
    assert r1["ok"] is True
    assert r1["previous_tier"] == "hearth"
    assert r1["active_tier"] == "aitheros"
    assert r1["os_tier"] == "aitheros"
    assert r1["shell_unlocked"] is True
    assert r1["bootc_staged"] is True
    assert r1["reboot_required"] is True
    assert r1["user_data_preserved"] is True
    assert r1["reversible"] is True
    assert r1["capabilities"]["opencopilot"] is True
    assert r1["capabilities"]["hydra_business"] is False
    assert shells_applied == ["aitheros"]
    assert any(Path(c[0]).name == "awnix-edition-upgrade" and "--target" in c and "aitheros" in c for c in cmds_seen)

    # Verify persisted files & preserved user data
    desk_after = json.loads(desk_p.read_text(encoding="utf-8"))
    assert desk_after["ui_shell"] == "aitheros"
    assert desk_after["os_tier"] == "aitheros"
    assert desk_after["custom_user_bookmark"] == "keep-me-safe"
    assert json.loads((home / ".aither" / "os-tier.json").read_text(encoding="utf-8"))["tier"] == "aitheros"
    ob_after = json.loads(ob_p.read_text(encoding="utf-8"))
    assert ob_after["completed_at"] == "2027-01-01T00:00:00Z"
    assert ob_after["preferred_tier"] == "aitheros"
    assert user_note.read_text(encoding="utf-8") == "# Grandma's Pasta\n"
    assert atp.is_homeos_isolated(home=home, edition_path=ed_with_helper) is False

    # Step 2: AitherOS -> UprizeOS
    r2 = atp.execute_tier_upgrade(
        "uprizeos",
        home=home,
        edition_path=ed_with_helper,
        run_cmd=_mock_run,
        apply_shell_fn=lambda sh: shells_applied.append(sh) or True,
    )
    assert r2["ok"] is True and r2["active_tier"] == "uprizeos"
    assert r2["capabilities"]["hydra_business"] is True
    assert r2["capabilities"]["a30_specialists"] is True
    assert r2["capabilities"]["fairies_cluster"] is False

    # Step 3: UprizeOS -> FAIRIES (stages awnix-ai image!)
    r3 = atp.execute_tier_upgrade(
        "fairies",
        home=home,
        edition_path=ed_with_helper,
        run_cmd=_mock_run,
        apply_shell_fn=lambda sh: shells_applied.append(sh) or True,
    )
    assert r3["ok"] is True and r3["active_tier"] == "fairies"
    assert r3["capabilities"]["fairies_cluster"] is True
    assert r3["capabilities"]["all_unlocked"] is True
    assert r3["bootc_staged_image"] == "ghcr.io/aitherium/awnix-ai:stable"

    # Step 4: Reversible lossless rollback back to HomeOS
    rb = atp.rollback_to_homeos(
        home=home,
        edition_path=ed_with_helper,
        run_cmd=_mock_run,
        apply_shell_fn=lambda sh: shells_applied.append(sh) or True,
    )
    assert rb["ok"] is True
    assert rb["active_tier"] == "hearth"
    assert rb["os_tier"] == "homeos"
    assert rb["direction"] == "rollback"
    assert rb["reboot_required"] is False
    assert rb["user_data_preserved"] is True
    assert json.loads(desk_p.read_text(encoding="utf-8"))["custom_user_bookmark"] == "keep-me-safe"
    assert user_note.read_text(encoding="utf-8") == "# Grandma's Pasta\n"
    assert atp.is_homeos_isolated(home=home, edition_path=ed_with_helper) is True
    assert shells_applied == ["aitheros", "uprizeos", "fairies", "hearth"]


def test_upgrade_falls_back_to_bootc_switch_and_graceful_unprivileged_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    atp = _load_script_module("atp_pure_homeos_t3", TIER_PROFILES_PY)
    ed_p = _write_pure_homeos_edition(
        tmp_path / "etc" / "awnix" / "edition.json",
        upgrade_helper="/nonexistent/missing-helper",
    )
    home = tmp_path / "home"
    home.mkdir()
    _, priv = _isolate_and_optionally_sign_license(tmp_path, monkeypatch, home, tier="sovereign")

    # Case A: direct bootc switch succeeds
    bootc_cmds: List[List[str]] = []

    def _run_bootc_ok(argv: List[str], timeout: float = 30.0) -> Tuple[int, str, str]:
        bootc_cmds.append(list(argv))
        return (0, "staged", "")

    res_ok = atp.execute_tier_upgrade(
        "aitheros",
        home=home,
        edition_path=ed_p,
        sync_packs=False,
        switch_shell=False,
        run_cmd=_run_bootc_ok,
    )
    assert res_ok["ok"] is True
    assert res_ok["bootc_staged"] is True
    assert res_ok["reboot_required"] is True
    assert any(Path(c[0]).name == "bootc" and "switch" in c and "ghcr.io/aitherium/awnix:stable" in c for c in bootc_cmds)

    # Case B: bootc fails (e.g. unprivileged) -> shell STILL unlocks immediately with manual_command
    home2 = tmp_path / "home2"
    home2.mkdir()
    payload_bytes = json.dumps(
        {"lic_id": "test-lic-home2", "tier": "sovereign", "exp": int(time.time()) + 86400},
        separators=(",", ":"),
    ).encode("utf-8")
    (home2 / ".aither").mkdir(parents=True, exist_ok=True)
    (home2 / ".aither" / "license.json").write_text(
        json.dumps({"payload": base64.b64encode(payload_bytes).decode("ascii"), "signature": priv.sign(payload_bytes).hex()}) + "\n",
        encoding="utf-8",
    )
    res_unpriv = atp.execute_tier_upgrade(
        "fairies",
        home=home2,
        edition_path=ed_p,
        sync_packs=False,
        switch_shell=False,
        run_cmd=lambda argv, timeout=30.0: (1, "", "permission denied"),
    )
    assert res_unpriv["ok"] is True
    assert res_unpriv["shell_unlocked"] is True
    assert res_unpriv["active_tier"] == "fairies"
    assert res_unpriv["bootc_staged"] is False
    assert res_unpriv["reboot_required"] is False
    assert "ghcr.io/aitherium/awnix-ai:stable" in res_unpriv["manual_command"]


# ---------------------------------------------------------------------------
# 2. Pure HomeOS First-Boot OOBE (awnix-oobe + oobe-web/oobe.js)
# ---------------------------------------------------------------------------


def test_oobe_pure_homeos_bootstrap_brand_and_web_surface(tmp_path: Path) -> None:
    oobe = _load_script_module("awnix_oobe_pure_homeos", OOBE_BIN)
    ed_p = _write_pure_homeos_edition(tmp_path / "etc" / "awnix" / "edition.json")
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()

    brand = oobe.detect_tenant_brand(cfg_dir / "desktop.json", edition_path=ed_p)
    assert brand["brand"] == "HomeOS"
    assert brand["is_pure_homeos"] is True
    assert brand["accent"] == "#F5A642"
    assert "AitherSearch" in brand["tagline"]
    assert oobe.detect_current_starting_mode(cfg_dir / "desktop.json", edition_path=ed_p) == "hearth"

    srv = oobe.OobeLocalWebServer(
        OOBE_WEB_DIR,
        cfg_dir=cfg_dir,
        auth_path=tmp_path / "auth.json",
        post_live=False,
        edition_path=ed_p,
    )
    url = srv.start()
    try:
        req = urllib.request.Request(f"{url}api/bootstrap", headers={"X-Oobe-Token": srv.token})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            boot = json.loads(resp.read().decode("utf-8"))
        assert boot["ok"] is True
        assert boot["pure_homeos"] is True
        assert boot["edition"]["is_pure_homeos"] is True
        assert boot["edition"]["edition"] == "homeos"
        assert boot["brand"]["brand"] == "HomeOS"
        assert boot["current_starting_mode"] == "hearth"
        assert len(boot["tiers"]) == 4
    finally:
        srv.stop()

    # Check oobe.js pure HomeOS UI copy & strict zero-innerHTML safety
    oobe_js = (OOBE_WEB_DIR / "oobe.js").read_text(encoding="utf-8")
    assert "Welcome to HomeOS" in oobe_js
    assert "homeos-pure-edition-card" in oobe_js
    assert "homeos-upgrade-note" in oobe_js
    assert "Local AitherSearch" in oobe_js
    assert "AitherOS, UprizeOS, or FAIRIES" in oobe_js
    for unsafe_sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert unsafe_sink not in oobe_js


# ---------------------------------------------------------------------------
# 3. aither-desktop & awnix-fleet-checkin Pure HomeOS Isolation
# ---------------------------------------------------------------------------


def test_aither_desktop_and_fleet_checkin_pure_homeos_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ad = _load_script_module("aither_desktop_pure_homeos", AITHER_DESKTOP_BIN)
    fc = _load_script_module("fleet_checkin_pure_homeos", CHECKIN_BIN)

    ed_p = _write_pure_homeos_edition(tmp_path / "etc" / "awnix" / "edition.json")
    home = tmp_path / "home"
    home.mkdir()

    # 1. aither-desktop fresh load_config on Pure HomeOS defaults cleanly to Hearth with dev chrome OFF
    desk_p = home / ".config" / "awnix" / "desktop.json"
    cfg_homeos = ad.load_config(desk_p, edition_path=ed_p)
    assert cfg_homeos["ui_shell"] == "hearth"
    assert cfg_homeos["ui_mode"] == "hearth"
    assert cfg_homeos["os_tier"] == "homeos"
    assert cfg_homeos["modules"]["left_rail"] is False
    assert cfg_homeos["modules"]["right_rail"] is False
    assert cfg_homeos["modules"]["mmo_hotbar"] is False
    assert cfg_homeos["modules"]["bottom_dock"] is False

    # 2. Fleet-checkin isolation on fresh Pure HomeOS
    monkeypatch.setenv("AWNIX_EDITION_JSON_PATH", str(ed_p))
    iso = fc.is_homeos_edition_isolated(home, edition_path=ed_p)
    assert iso["is_pure_homeos_image"] is True
    assert iso["active_tier"] == "homeos"
    assert iso["homeos_isolated"] is True

    inactive = fc._inactive_shell_units_for_desktop(home, edition_path=ed_p)
    for forbidden_unit in (
        "awnix-uprize-desktop.service",
        "awnix-a2ui-host.service",
        "awdive.service",
        "awnix-xr.service",
        "awnix-mmo-hotbar.service",
        "awnix-right-handle.service",
        "awnix-mission-control.service",
        "awsh-harness-tailnet.service",
        "awnix-decision-mesh-sync.timer",
        "awnix-strata-peer.service",
        "antigravity-cli-daemon.service",
    ):
        assert forbidden_unit in inactive, f"Pure HomeOS must isolate {forbidden_unit}"
    assert "awnix-stage.service" not in inactive, "HomeOS unified topbar requires awnix-stage.service alive (Stage tiling suspended)"
    assert "awnix-hearth-desktop.service" not in inactive
    assert "awnix-gobbonet.service" not in inactive

    # 3. check_os_tier_posture resolves to homeos via system_edition
    posture = fc.check_os_tier_posture(home, {}, edition_path=ed_p)
    assert posture["active_tier"] == "homeos"
    assert posture["source"] == "system_edition"
    assert posture["homeos_isolated"] is True

    # 4. check_bootc_lane respects Pure HomeOS bootc_image and never silently auto-switches to dev image
    monkeypatch.setattr(fc.shutil, "which", lambda name: "/usr/bin/bootc" if name == "bootc" else None)
    fake_bootc_status = json.dumps({
        "status": {
            "booted": {"image": {"image": {"image": "ghcr.io/aitherium/awnix-homeos:stable"}}},
            "staged": None,
        }
    })
    lane_in_sync = fc.check_bootc_lane(
        {"auto_converge": True, "bootc_auto_switch": True},
        run_cmd=lambda argv, timeout=10: (0, fake_bootc_status, ""),
        edition_path=ed_p,
    )
    assert lane_in_sync["expected_lane"] == "ghcr.io/aitherium/awnix-homeos:stable"
    assert lane_in_sync["drifted"] is False
    assert lane_in_sync["switched"] is False

    lane_pinned = fc.check_bootc_lane(
        {"auto_converge": True, "bootc_auto_switch": True, "bootc_image": "ghcr.io/aitherium/awnix:stable"},
        converge_os=False,
        run_cmd=lambda argv, timeout=10: (0, fake_bootc_status, ""),
        edition_path=ed_p,
    )
    assert lane_pinned["switched"] is False
    assert lane_pinned["switch_detail"] == "homeos_edition_pinned"

    # 5. Full dry-run run_checkin on Pure HomeOS skips UprizeOS/awdive/desk/antigravity planes
    src_repo = tmp_path / "src-repo"
    (src_repo / "desktop" / "linux").mkdir(parents=True)
    rc_fc, receipt = fc.run_checkin(
        home=home,
        source_dir=src_repo,
        dry_run=True,
        trigger="homeos-test",
    )
    assert rc_fc == 0
    assert receipt["ok"] is True
    assert receipt["homeos_isolated"] is True
    assert receipt["uprizeos_web"]["status"] == "skipped_homeos_isolation"
    assert receipt["awdive"]["status"] == "skipped_homeos_isolation"
    assert receipt["desk_asset"]["status"] == "skipped_homeos_isolation"
    assert receipt["antigravity_daemon"]["status"] == "skipped_homeos_isolation"

    # 6. Once user explicitly upgrades to AitherOS, isolation lifts cleanly!
    desk_p.parent.mkdir(parents=True, exist_ok=True)
    desk_p.write_text(json.dumps({"ui_shell": "aitheros", "os_tier": "aitheros"}) + "\n", encoding="utf-8")
    cfg_upgraded = ad.load_config(desk_p, edition_path=ed_p)
    assert cfg_upgraded["ui_shell"] == "aitheros"
    iso_after = fc.is_homeos_edition_isolated(home, edition_path=ed_p)
    assert iso_after["is_pure_homeos_image"] is True
    assert iso_after["explicit_upgrade"] is True
    assert iso_after["active_tier"] == "aitheros"
    assert iso_after["homeos_isolated"] is False


# ---------------------------------------------------------------------------
# 4. Live :47942 Hearth API (/api/tier/capabilities, /api/tier/upgrade, /api/tier/rollback)
# ---------------------------------------------------------------------------


def test_hearth_47942_tier_upgrade_and_rollback_api_with_security_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hd = _load_script_module("hearth_desktop_pure_homeos", HEARTH_DESKTOP_BIN)
    ed_p = _write_pure_homeos_edition(tmp_path / "etc" / "awnix" / "edition.json")
    monkeypatch.setenv("AWNIX_EDITION_JSON_PATH", str(ed_p))
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")

    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    (home / "Documents" / "budget.txt").write_text("groceries=120\n", encoding="utf-8")
    _, priv = _isolate_and_optionally_sign_license(tmp_path, monkeypatch, home=None, tier=None)

    spawned_cmds: List[List[str]] = []
    srv = hd.HearthLocalWebServer(
        HEARTH_WEB_DIR,
        port=0,
        state_path=tmp_path / "seed-state.json",
        spaces_dir=tmp_path / "spaces",
        home=home,
        on_action=lambda argv: spawned_cmds.append(list(argv)) or True,
    )
    srv.start()
    try:
        # 1. GET /api/tier/capabilities reflects Pure HomeOS edition + full upgrade ladder
        c_cap, d_cap, _ = _http_req(srv.port, "GET", "/api/tier/capabilities")
        assert c_cap == 200 and d_cap["ok"] is True
        assert d_cap["active_tier"] == "hearth"
        assert d_cap["os_tier"] == "homeos"
        assert d_cap["edition"]["is_pure_homeos"] is True
        assert [step["tier"] for step in d_cap["upgrade_ladder"]] == ["hearth", "aitheros", "uprizeos", "fairies"]

        # 2. GET /api/tier/upgrade?target=aitheros previews plan cleanly
        c_plan, d_plan, _ = _http_req(srv.port, "GET", "/api/tier/upgrade?target=aitheros")
        assert c_plan == 200 and d_plan["ok"] is True
        assert d_plan["plan"]["target_tier"] == "aitheros"
        assert d_plan["plan"]["needs_bootc_rebase"] is True
        assert d_plan["plan"]["target_image"] == "ghcr.io/aitherium/awnix:stable"

        # Invalid target -> 400
        c_bad, d_bad, _ = _http_req(srv.port, "GET", "/api/tier/upgrade?target=bogus")
        assert c_bad == 400 and d_bad["ok"] is False

        # 3. Security guards: bad Host, evil Origin, Sec-Fetch-Site cross-site -> 403; bad Content-Type -> 415; PUT -> 405
        c_host, _, _ = _http_req(srv.port, "GET", "/api/tier/upgrade", headers={"Host": "evil.example"})
        assert c_host == 403
        c_orig, _, _ = _http_req(
            srv.port, "POST", "/api/tier/upgrade", body={"target": "aitheros"}, headers={"Origin": "https://evil.example"}
        )
        assert c_orig == 403
        c_sfs, _, _ = _http_req(
            srv.port, "POST", "/api/tier/upgrade", body={"target": "aitheros"}, headers={"Sec-Fetch-Site": "cross-site"}
        )
        assert c_sfs == 403
        c_ct, _, _ = _http_req(
            srv.port,
            "POST",
            "/api/tier/upgrade",
            raw_body=b'{"target":"aitheros"}',
            headers={"Content-Type": "text/plain"},
        )
        assert c_ct == 415
        c_mna, _, _ = _http_req(srv.port, "GET", "/api/tier/rollback")
        assert c_mna == 405

        # 3b. Unlicensed paid upgrade fails closed with HTTP 402 Payment Required
        c_unlic, d_unlic, _ = _http_req(
            srv.port,
            "POST",
            "/api/tier/upgrade",
            body={"target": "aitheros", "sync_packs": False, "rebase_os": True, "switch_shell": True},
        )
        assert c_unlic == 402 and d_unlic["ok"] is False
        assert d_unlic["entitlement_required"] is True
        assert d_unlic["required_tier"] == "standard"
        assert d_unlic["pricing"]["monthly_usd"] == 29
        assert d_unlic["pricing"]["outright_usd"] == 249
        assert d_unlic["signin_cmd"] == "adk login"

        # Install verified Ed25519 sovereign license for the remaining upgrade ladder checks
        sov_payload = json.dumps(
            {"lic_id": "test-47942-sov", "tier": "sovereign", "exp": int(time.time()) + 86400},
            separators=(",", ":"),
        ).encode("utf-8")
        (home / ".aither").mkdir(parents=True, exist_ok=True)
        (home / ".aither" / "license.json").write_text(
            json.dumps({"payload": base64.b64encode(sov_payload).decode("ascii"), "signature": priv.sign(sov_payload).hex()}) + "\n",
            encoding="utf-8",
        )

        # 4. POST /api/tier/upgrade -> unlocks AitherOS immediately & invokes aither-desktop set-ui aitheros
        c_up, d_up, _ = _http_req(
            srv.port,
            "POST",
            "/api/tier/upgrade",
            body={"target": "aitheros", "sync_packs": False, "rebase_os": True, "switch_shell": True},
        )
        assert c_up == 200 and d_up["ok"] is True
        assert d_up["active_tier"] == "aitheros"
        assert d_up["os_tier"] == "aitheros"
        assert d_up["shell_unlocked"] is True
        assert d_up["user_data_preserved"] is True
        assert d_up["reversible"] is True
        assert any("set-ui" in cmd and "aitheros" in cmd for cmd in spawned_cmds)

        # 5. POST /api/tier/upgrade -> UprizeOS -> FAIRIES
        c_u2, d_u2, _ = _http_req(
            srv.port, "POST", "/api/tier/upgrade", body={"target": "uprizeos", "sync_packs": False, "rebase_os": False}
        )
        assert c_u2 == 200 and d_u2["active_tier"] == "uprizeos"
        assert d_u2["capabilities"]["hydra_business"] is True

        c_u3, d_u3, _ = _http_req(
            srv.port, "POST", "/api/tier/upgrade", body={"target": "fairies", "sync_packs": False, "rebase_os": False}
        )
        assert c_u3 == 200 and d_u3["active_tier"] == "fairies"
        assert d_u3["capabilities"]["all_unlocked"] is True

        # 6. POST /api/tier/rollback -> reversible return to HomeOS with zero data loss
        c_rb, d_rb, _ = _http_req(srv.port, "POST", "/api/tier/rollback", body={"switch_shell": True})
        assert c_rb == 200 and d_rb["ok"] is True
        assert d_rb["active_tier"] == "hearth"
        assert d_rb["os_tier"] == "homeos"
        assert d_rb["direction"] == "rollback"
        assert d_rb["reboot_required"] is False
        assert (home / "Documents" / "budget.txt").read_text(encoding="utf-8") == "groceries=120\n"
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# 5. Hearth Settings Upgrade UI, Syntax & Hygiene Audits
# ---------------------------------------------------------------------------


def test_hearth_settings_upgrade_ui_syntax_and_hygiene() -> None:
    # Python py_compile across all modified Python modules/scripts
    for py_path in (TIER_PROFILES_PY, AITHER_DESKTOP_BIN, OOBE_BIN, CHECKIN_BIN, HEARTH_DESKTOP_BIN):
        py_compile.compile(str(py_path), doraise=True)

    # Node.js syntax check on hearth.js and oobe.js
    node_bin = shutil.which("node")
    if node_bin:
        for js_path in (HEARTH_WEB_DIR / "hearth.js", OOBE_WEB_DIR / "oobe.js"):
            proc = subprocess.run([node_bin, "--check", str(js_path)], capture_output=True, text=True, timeout=15, check=False)
            assert proc.returncode == 0, f"node --check failed for {js_path.name}: {proc.stderr}"

    # Hearth Settings Upgrade Edition HTML/JS/CSS contracts
    idx_html = (HEARTH_WEB_DIR / "index.html").read_text(encoding="utf-8")
    hearth_js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")
    hearth_css = (HEARTH_WEB_DIR / "hearth.css").read_text(encoding="utf-8")
    oobe_css = (OOBE_WEB_DIR / "oobe.css").read_text(encoding="utf-8")

    assert 'id="cc-edition-pill"' in idx_html
    assert 'id="btn-cc-upgrade-edition"' in idx_html
    assert '"edition-upgrade"' in hearth_js
    assert '"/api/tier/upgrade"' in hearth_js
    assert '"/api/tier/rollback"' in hearth_js
    assert "Upgrade Edition &amp; Unlock OS" in hearth_js
    assert "Hearth, Family & Local AitherSearch" in hearth_js
    assert "Personal AI, OpenCopilot & awcode" in hearth_js
    assert "Hydra Business Suite & A2A Ops" in hearth_js
    assert "Full Unlocked Neural & Spatial Suite" in hearth_js
    assert "Return to HomeOS" in hearth_js

    # Canonical radius scale {0, 6, 8, 12, 16, 999}px & zero #6ea8fe / Aether typos
    for css_p, css_text in (("hearth.css", hearth_css), ("oobe.css", oobe_css)):
        assert "#6ea8fe" not in css_text.lower(), f"Legacy #6ea8fe found in {css_p}"
        for lineno, line in enumerate(css_text.splitlines(), 1):
            if "border-radius:" not in line:
                continue
            px_vals = [float(x) for x in re.findall(r"\b(\d+(?:\.\d+)?)px\b", line)]
            bad = [v for v in px_vals if v not in (0.0, 6.0, 8.0, 12.0, 16.0, 999.0)]
            assert not bad, f"Non-canonical border-radius {bad} in {css_p}:{lineno}: {line.strip()}"
