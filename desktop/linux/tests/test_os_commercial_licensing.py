"""Comprehensive headless test suite for Wave 7 Commercial OS Licensing & Fail-Closed Tier Gates.

Covers:
  1. HomeOS ($0 Free Forever) is ALWAYS unlocked with zero license files across
     awnix_tier_profiles.check_tier_entitlement(), execute_tier_upgrade(), rollback_to_homeos(),
     aither-desktop CLI, and :47942 Hearth API.
  2. Unentitled paid tiers (AitherOS / UprizeOS / FAIRIES) fail closed across:
     - check_tier_entitlement() & execute_tier_upgrade() (zero file mutation)
     - aither-desktop CLI (set-ui / toggle-ui / stage / upgrade-tier -> exit 2 + JSON)
     - :47942 POST /api/tier/upgrade -> HTTP 402 Payment Required with pricing, checkout_url, signin_cmd
  3. Cryptographic offline Ed25519 verification across BOTH envelope formats:
     - AITHER1.<b64url(payload)>.<b64url(sig)> (~/.aither/licenses/*.json, /etc/aither/appliance.lic)
     - adk {"payload": <b64>, "signature": <hex_or_b64>} (~/.aither/license.json)
     plus /var/lib/aither/license/status.json (state == "valid") and monotonic tier/pack grants.
  4. Graceful PermissionError / OSError handling when /var/lib/aither/license is 0750 root-only (#347),
     falling through cleanly to user Ed25519 licenses.
  5. Tamper / forgery / expiry / revocation / unsigned JSON / env-bypass rejection (zero backdoors!).
  6. OpenSSL CLI fallback Ed25519 verifier path when cryptography is absent.
  7. Hearth Settings Upgrade Edition & Pure HomeOS OOBE commercial pricing, Monthly/Outright toggle,
     lock state, HTTP 402 handler, zero-innerHTML, and canonical CSS radius/palette hygiene.
"""
from __future__ import annotations

import base64
import builtins
import http.client
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
TIER_PROFILES_PY = LINUX_DIR / "awnix_tier_profiles.py"
AITHER_DESKTOP_BIN = LINUX_DIR / "aither-desktop"
OOBE_BIN = LINUX_DIR / "awnix-oobe"
HEARTH_DESKTOP_BIN = LINUX_DIR / "awnix-hearth-desktop"
HEARTH_WEB_DIR = LINUX_DIR / "hearth-web"
OOBE_WEB_DIR = LINUX_DIR / "oobe-web"


def _load_script_module(name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class _TestEd25519Signer:
    """In-test Ed25519 keygen/signer using cryptography when installed, or OpenSSL 3 CLI fallback."""

    def __init__(self, workdir: Path, stem: str = "ed25519") -> None:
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
        priv_p = workdir / f"{stem}-priv.pem"
        pub_p = workdir / f"{stem}-pub.pem"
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


def _make_keypair(tmp_path: Path, name: str = "license-pubkey.pem") -> Tuple[_TestEd25519Signer, Path, bytes]:
    stem = Path(name).stem
    priv = _TestEd25519Signer(tmp_path, stem=stem)
    pub_p = tmp_path / name
    pub_p.write_bytes(priv.pub_pem)
    return priv, pub_p, priv.pub_pem


def _sign_aither1(priv: _TestEd25519Signer, payload: Dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = priv.sign(raw)
    return f"AITHER1.{_b64url(raw)}.{_b64url(sig)}"


def _sign_adk_json(priv: _TestEd25519Signer, payload: Dict[str, Any], *, sig_fmt: str = "hex") -> Dict[str, str]:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = priv.sign(raw)
    if sig_fmt == "b64":
        sig_str = base64.b64encode(sig).decode("ascii")
    elif sig_fmt == "b64url":
        sig_str = _b64url(sig)
    else:
        sig_str = sig.hex()
    return {
        "payload": base64.b64encode(raw).decode("ascii"),
        "signature": sig_str,
    }


def _http_req(
    port: int,
    method: str,
    path: str,
    *,
    body: Optional[Any] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, Any]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    hdrs: Dict[str, str] = {"Host": f"127.0.0.1:{port}"}
    payload: Optional[bytes] = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    if headers:
        hdrs.update(headers)
    try:
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        parsed = json.loads(raw) if raw.strip() else {}
        return resp.status, (parsed if isinstance(parsed, dict) else {"data": parsed})
    finally:
        conn.close()


def _isolate_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    pub_p: Path,
    *,
    status_p: Optional[Path] = None,
    app_lic_p: Optional[Path] = None,
) -> None:
    monkeypatch.setenv("AITHER_LICENSE_PUBKEY_PATH", str(pub_p))
    monkeypatch.setenv("AITHER_LICENSE_STATUS_PATH", str(status_p or (tmp_path / "no-status.json")))
    monkeypatch.setenv("AITHER_APPLIANCE_LICENSE_PATH", str(app_lic_p or (tmp_path / "no-appliance.lic")))
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")


# ---------------------------------------------------------------------------
# 1. HomeOS Free Forever Floor & Unentitled Fail-Closed Enforcement
# ---------------------------------------------------------------------------


def test_homeos_free_forever_and_unentitled_paid_tiers_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    atp = _load_script_module("atp_lic_t1", TIER_PROFILES_PY)
    _, pub_p, _ = _make_keypair(tmp_path)
    _isolate_env(tmp_path, monkeypatch, pub_p)
    home = tmp_path / "home"
    home.mkdir()

    # HomeOS is ALWAYS unlocked with zero licenses
    for alias in ("homeos", "hearth"):
        ent_free = atp.check_tier_entitlement(alias, home=home)
        assert ent_free["ok"] is True
        assert ent_free["entitled"] is True
        assert ent_free["entitlement_required"] is False
        assert ent_free["required_tier"] == "free"
        assert ent_free["pricing"]["monthly_usd"] == 0
        assert ent_free["pricing"]["outright_usd"] == 0
        assert ent_free["pricing"]["free_forever"] is True
        assert ent_free["pricing"]["monthly_label"] == "$0 Free Forever"

    # Paid tiers fail closed with locked pricing, checkout_url, and signin_cmd
    expected = {
        "aitheros": ("standard", 29, 249, 79, "os_aitheros_monthly", "os_aitheros_outright"),
        "uprizeos": ("professional", 99, 999, 299, "os_uprizeos_monthly", "os_uprizeos_outright"),
        "fairies": ("sovereign", 499, 2999, 799, "os_fairies_monthly", "os_fairies_outright"),
    }
    for tid, (req_t, mo, out, ren, mo_sku, out_sku) in expected.items():
        res = atp.check_tier_entitlement(tid, home=home)
        assert res["ok"] is False
        assert res["entitled"] is False
        assert res["entitlement_required"] is True
        assert res["error"] == "entitlement_required"
        assert res["http_status"] == 402
        assert res["target_tier"] == tid
        assert res["required_tier"] == req_t
        assert res["license_state"] == "unlicensed"
        assert res["signin_cmd"] == "adk login"
        assert res["pricing"]["monthly_usd"] == mo
        assert res["pricing"]["outright_usd"] == out
        assert res["pricing"]["renewal_yr_usd"] == ren
        assert res["pricing"]["step_up_credit"] is True
        assert res["pricing"]["zero_bricking"] is True
        assert mo_sku in res["checkout_url"]
        assert out_sku in res["outright_checkout_url"]

        # execute_tier_upgrade must refuse WITHOUT mutating desktop.json or calling run_cmd
        called: List[str] = []
        up = atp.execute_tier_upgrade(
            tid,
            home=home,
            run_cmd=lambda argv, timeout=10: called.append("run") or (0, "", ""),
            apply_shell_fn=lambda sh: called.append(sh) or True,
        )
        assert up["ok"] is False
        assert up["entitlement_required"] is True
        assert up["applied"] is False
        assert called == []
        assert not (home / ".config" / "awnix" / "desktop.json").exists()

    # Rollback to HomeOS ALWAYS works without a license
    rb = atp.rollback_to_homeos(home=home, switch_shell=False)
    assert rb["ok"] is True
    assert rb["active_tier"] == "hearth"
    assert rb["os_tier"] == "homeos"


# ---------------------------------------------------------------------------
# 2. Monotonic Ed25519 Verification (AITHER1.* + adk JSON + status.json)
# ---------------------------------------------------------------------------


def test_ed25519_monotonic_tiers_both_envelope_formats_and_pack_grants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    atp = _load_script_module("atp_lic_t2", TIER_PROFILES_PY)
    priv, pub_p, _ = _make_keypair(tmp_path)
    _isolate_env(tmp_path, monkeypatch, pub_p)
    future_exp = int(time.time()) + 86400

    # A. Standard (AITHER1.* in ~/.aither/licenses/) -> unlocks AitherOS ONLY
    h_std = tmp_path / "home_std"
    (h_std / ".aither" / "licenses").mkdir(parents=True)
    (h_std / ".aither" / "licenses" / "aitheros.json").write_text(
        json.dumps({"envelope": _sign_aither1(priv, {"lic_id": "lic-std", "tier": "standard", "exp": future_exp})}),
        encoding="utf-8",
    )
    assert atp.check_tier_entitlement("hearth", home=h_std)["entitled"] is True
    assert atp.check_tier_entitlement("aitheros", home=h_std)["entitled"] is True
    u_den = atp.check_tier_entitlement("uprizeos", home=h_std)
    assert u_den["entitled"] is False and u_den["license_state"] == "insufficient_tier"
    f_den = atp.check_tier_entitlement("fairies", home=h_std)
    assert f_den["entitled"] is False and f_den["license_state"] == "insufficient_tier"

    # B. Professional (adk {"payload","signature"} hex in ~/.aither/license.json) -> unlocks AitherOS + UprizeOS
    h_pro = tmp_path / "home_pro"
    (h_pro / ".aither").mkdir(parents=True)
    (h_pro / ".aither" / "license.json").write_text(
        json.dumps(_sign_adk_json(priv, {"lic_id": "lic-pro", "tier": "professional", "exp": future_exp}, sig_fmt="hex")),
        encoding="utf-8",
    )
    assert atp.check_tier_entitlement("aitheros", home=h_pro)["entitled"] is True
    assert atp.check_tier_entitlement("uprizeos", home=h_pro)["entitled"] is True
    assert atp.check_tier_entitlement("fairies", home=h_pro)["entitled"] is False

    # C. Sovereign (raw AITHER1.* in /etc/aither/appliance.lic) -> unlocks ALL 4 tiers
    h_sov = tmp_path / "home_sov"
    h_sov.mkdir()
    app_lic = tmp_path / "appliance.lic"
    app_lic.write_text(
        _sign_aither1(priv, {"lic_id": "lic-sov", "entitlements": {"appliance_tier": "sovereign"}, "exp": future_exp}) + "\n",
        encoding="utf-8",
    )
    for tid in ("hearth", "aitheros", "uprizeos", "fairies"):
        r = atp.check_tier_entitlement(tid, home=h_sov, appliance_lic_path=app_lic)
        assert r["entitled"] is True, f"sovereign must unlock {tid}"

    # D. Explicit OS outright pack grant (perpetual, no exp, standard base64 signature) -> unlocks UprizeOS + AitherOS
    h_pack = tmp_path / "home_pack"
    (h_pack / ".aither").mkdir(parents=True)
    (h_pack / ".aither" / "license.json").write_text(
        json.dumps(
            _sign_adk_json(
                priv,
                {"lic_id": "lic-outright-uprize", "tier": "free", "packs": ["os_uprizeos_outright"]},
                sig_fmt="b64",
            )
        ),
        encoding="utf-8",
    )
    assert atp.check_tier_entitlement("aitheros", home=h_pack)["entitled"] is True
    assert atp.check_tier_entitlement("uprizeos", home=h_pack)["entitled"] is True
    assert atp.check_tier_entitlement("fairies", home=h_pack)["entitled"] is False


# ---------------------------------------------------------------------------
# 3. System status.json & 0750 PermissionError Fallthrough (#347)
# ---------------------------------------------------------------------------


def test_status_json_valid_and_permission_error_graceful_fallthrough(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    atp = _load_script_module("atp_lic_t3", TIER_PROFILES_PY)
    priv, pub_p, _ = _make_keypair(tmp_path)
    st_p = tmp_path / "status.json"
    st_p.write_text(
        json.dumps({"state": "valid", "entitlements": {"appliance_tier": "professional"}, "exp": int(time.time()) + 3600}),
        encoding="utf-8",
    )
    _isolate_env(tmp_path, monkeypatch, pub_p, status_p=st_p)
    home = tmp_path / "home_st"
    home.mkdir()

    assert atp.check_tier_entitlement("aitheros", home=home)["entitled"] is True
    assert atp.check_tier_entitlement("uprizeos", home=home)["entitled"] is True
    assert atp.check_tier_entitlement("fairies", home=home)["entitled"] is False

    # Simulate 0750 root:aitherd PermissionError on status.json (#347) -> falls through cleanly to ~/.aither/licenses/*.json
    (home / ".aither" / "licenses").mkdir(parents=True)
    (home / ".aither" / "licenses" / "sovereign.lic").write_text(
        _sign_aither1(priv, {"lic_id": "lic-fallback", "tier": "sovereign", "exp": int(time.time()) + 3600}),
        encoding="utf-8",
    )
    real_is_file = Path.is_file

    def _deny_status(self: Path) -> bool:
        if self == st_p:
            raise PermissionError(13, "Permission denied", str(self))
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", _deny_status)
    res_fall = atp.check_tier_entitlement("fairies", home=home)
    assert res_fall["ok"] is True
    assert res_fall["entitled"] is True
    assert "sovereign.lic" in res_fall["license_source"]


# ---------------------------------------------------------------------------
# 4. Security: Forged, Tampered, Expired, Revoked, Unsigned & Env-Bypass Fail Closed
# ---------------------------------------------------------------------------


def test_forged_tampered_expired_revoked_unsigned_and_no_backdoor_bypasses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    atp = _load_script_module("atp_lic_t4", TIER_PROFILES_PY)
    trusted_priv, trusted_pub_p, _ = _make_keypair(tmp_path, "trusted.pem")
    attacker_priv, _, _ = _make_keypair(tmp_path, "attacker.pem")
    _isolate_env(tmp_path, monkeypatch, trusted_pub_p)

    # Zero backdoor env vars (AITHER_LICENSE_ENFORCE=0, AITHER_TENANT_SLUG=aitherium MUST NEVER bypass!)
    monkeypatch.setenv("AITHER_LICENSE_ENFORCE", "0")
    monkeypatch.setenv("AITHER_TENANT_SLUG", "aitherium")

    now = time.time()

    # 1. Unsigned plain JSON -> rejected
    h_unsigned = tmp_path / "h_unsigned"
    (h_unsigned / ".aither").mkdir(parents=True)
    (h_unsigned / ".aither" / "license.json").write_text(
        json.dumps({"tier": "sovereign", "state": "valid", "entitlements": {"appliance_tier": "sovereign"}}),
        encoding="utf-8",
    )
    r_un = atp.check_tier_entitlement("aitheros", home=h_unsigned)
    assert r_un["entitled"] is False and r_un["license_state"] == "invalid"

    # 2. Wrong signing key (attacker key) -> rejected
    h_forged = tmp_path / "h_forged"
    (h_forged / ".aither").mkdir(parents=True)
    (h_forged / ".aither" / "license.json").write_text(
        json.dumps(_sign_adk_json(attacker_priv, {"lic_id": "forged", "tier": "sovereign", "exp": int(now) + 3600})),
        encoding="utf-8",
    )
    r_fg = atp.check_tier_entitlement("fairies", home=h_forged)
    assert r_fg["entitled"] is False and r_fg["license_state"] == "invalid"

    # 3. Tampered payload (modify tier from standard to sovereign after signing) -> rejected
    h_tamp = tmp_path / "h_tamp"
    (h_tamp / ".aither").mkdir(parents=True)
    valid_env = _sign_aither1(trusted_priv, {"lic_id": "tamp", "tier": "standard", "exp": int(now) + 3600})
    parts = valid_env.split(".")
    evil_payload = json.dumps({"lic_id": "tamp", "tier": "sovereign", "exp": int(now) + 3600}, separators=(",", ":")).encode("utf-8")
    (h_tamp / ".aither" / "license.json").write_text(f"AITHER1.{_b64url(evil_payload)}.{parts[2]}", encoding="utf-8")
    r_tp = atp.check_tier_entitlement("aitheros", home=h_tamp)
    assert r_tp["entitled"] is False and r_tp["license_state"] == "invalid"

    # 4. Calendar 30-day grace period vs lapsed (>30d past exp)
    # 4a. 1 minute past exp -> inside 30-day grace -> STILL entitled with grace_warning=True
    h_grace1 = tmp_path / "h_grace1"
    (h_grace1 / ".aither").mkdir(parents=True)
    exp_1m = int(now) - 60
    (h_grace1 / ".aither" / "license.json").write_text(
        json.dumps(_sign_adk_json(trusted_priv, {"lic_id": "grace-1m", "tier": "sovereign", "exp": exp_1m})),
        encoding="utf-8",
    )
    r_g1 = atp.check_tier_entitlement("aitheros", home=h_grace1, now=now)
    assert r_g1["ok"] is True
    assert r_g1["entitled"] is True
    assert r_g1["license_state"] == "grace"
    assert r_g1["grace_active"] is True
    assert r_g1["grace_warning"] is True
    assert r_g1["grace_days_remaining"] == 30
    assert r_g1["grace_until_ts"] == exp_1m + 30 * 86400
    assert isinstance(r_g1["grace_until"], str) and r_g1["grace_until"].endswith("Z")
    assert "grace period" in r_g1["grace_message"].lower()

    # 4b. 15 days past exp -> mid-grace -> STILL entitled with 15 days remaining
    exp_15d = int(now) - (15 * 86400)
    (h_grace1 / ".aither" / "license.json").write_text(
        json.dumps(_sign_adk_json(trusted_priv, {"lic_id": "grace-15d", "tier": "professional", "exp": exp_15d})),
        encoding="utf-8",
    )
    r_g15 = atp.check_tier_entitlement("uprizeos", home=h_grace1, now=now)
    assert r_g15["ok"] is True and r_g15["entitled"] is True
    assert r_g15["license_state"] == "grace"
    assert r_g15["grace_active"] is True
    assert r_g15["grace_days_remaining"] == 15
    assert r_g15["grace_warning"] is True
    # Still enforces monotonic tier ceiling even during grace!
    r_g15_f = atp.check_tier_entitlement("fairies", home=h_grace1, now=now)
    assert r_g15_f["entitled"] is False and r_g15_f["license_state"] == "insufficient_tier"

    # 4c. Past 30-day grace (30d + 60s past exp) -> LAPSED -> fail closed (HTTP 402 back to Free HomeOS)
    h_lapsed = tmp_path / "h_lapsed"
    (h_lapsed / ".aither").mkdir(parents=True)
    exp_lapsed = int(now) - (30 * 86400) - 60
    (h_lapsed / ".aither" / "license.json").write_text(
        json.dumps(_sign_adk_json(trusted_priv, {"lic_id": "lapsed-1", "tier": "sovereign", "exp": exp_lapsed})),
        encoding="utf-8",
    )
    r_lap = atp.check_tier_entitlement("aitheros", home=h_lapsed, now=now)
    assert r_lap["ok"] is False
    assert r_lap["entitled"] is False
    assert r_lap["entitlement_required"] is True
    assert r_lap["http_status"] == 402
    assert r_lap["license_state"] == "lapsed"
    assert r_lap["grace_active"] is False
    assert r_lap["grace_warning"] is False
    assert r_lap["grace_until"] is None
    assert r_lap["grace_until_ts"] is None
    assert r_lap["grace_days_remaining"] == 0
    assert r_lap["grace_message"] == ""
    # HomeOS remains ALWAYS unlocked after lapse!
    assert atp.check_tier_entitlement("homeos", home=h_lapsed, now=now)["entitled"] is True

    # Desktop lineage alignment (#372): all 4 graphical tiers stay on awnix-homeos:stable (never cross-rebase to headless EL9)
    for k in ("homeos", "hearth", "aitheros", "uprizeos", "fairies"):
        assert atp.DEFAULT_UPGRADE_IMAGES[k] == "ghcr.io/aitherium/awnix-homeos:stable"

    # 5. Revoked signed license (payload revoked=True) -> NEVER receives grace; rejected immediately with "revoked"
    h_rev = tmp_path / "h_rev"
    (h_rev / ".aither").mkdir(parents=True)
    (h_rev / ".aither" / "license.json").write_text(
        json.dumps(_sign_adk_json(trusted_priv, {"lic_id": "rev-1", "tier": "sovereign", "revoked": True, "exp": int(now) - 60})),
        encoding="utf-8",
    )
    r_rv = atp.check_tier_entitlement("aitheros", home=h_rev, now=now)
    assert r_rv["entitled"] is False and r_rv["license_state"] == "revoked"

    # 6. Revoked in status.json matching lic_id -> blocks otherwise-signed user license with same lic_id
    h_rev2 = tmp_path / "h_rev2"
    (h_rev2 / ".aither").mkdir(parents=True)
    (h_rev2 / ".aither" / "license.json").write_text(
        json.dumps(_sign_adk_json(trusted_priv, {"lic_id": "rev-match-99", "tier": "sovereign", "exp": int(now) + 3600})),
        encoding="utf-8",
    )
    rev_status = tmp_path / "rev-status.json"
    rev_status.write_text(json.dumps({"state": "revoked", "lic_id": "rev-match-99"}), encoding="utf-8")
    r_rv2 = atp.check_tier_entitlement("fairies", home=h_rev2, status_path=rev_status, now=now)
    assert r_rv2["entitled"] is False and r_rv2["license_state"] == "revoked"


# ---------------------------------------------------------------------------
# 5. OpenSSL Fallback Verifier Path
# ---------------------------------------------------------------------------


def test_openssl_fallback_ed25519_verification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if not shutil.which("openssl"):
        pytest.skip("openssl binary not installed")
    atp = _load_script_module("atp_lic_t5", TIER_PROFILES_PY)
    priv, _, pub_pem = _make_keypair(tmp_path, "ssl-pub.pem")
    msg = b'{"lic_id":"ssl-1","tier":"standard"}'
    good_sig = priv.sign(msg)
    bad_sig = bytes([good_sig[0] ^ 0xFF]) + good_sig[1:]

    real_import = builtins.__import__

    def _block_cryptography(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "cryptography" or name.startswith("cryptography."):
            raise ImportError("simulated stdlib-only host")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_cryptography)
    assert atp._verify_ed25519_bytes([pub_pem], msg, good_sig) is True
    assert atp._verify_ed25519_bytes([pub_pem], msg, bad_sig) is False


# ---------------------------------------------------------------------------
# 6. Live :47942 HTTP 402 + Live aither-desktop CLI Exit-2 Gate
# ---------------------------------------------------------------------------


def test_hearth_47942_402_and_aither_desktop_cli_exit_2_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hd = _load_script_module("hearth_desktop_lic_t6", HEARTH_DESKTOP_BIN)
    priv, pub_p, _ = _make_keypair(tmp_path, "srv-pub.pem")
    _isolate_env(tmp_path, monkeypatch, pub_p)
    ed_p = tmp_path / "edition.json"
    ed_p.write_text(json.dumps({"schema": 1, "edition": "homeos", "os_tier": "homeos", "ui_shell": "hearth"}), encoding="utf-8")
    monkeypatch.setenv("AWNIX_EDITION_JSON_PATH", str(ed_p))

    home = tmp_path / "home_api"
    home.mkdir()

    # A. aither-desktop CLI subprocess tests (headless, isolated HOME)
    cli_env = os.environ.copy()
    cli_env.pop("WAYLAND_DISPLAY", None)
    cli_env.pop("DISPLAY", None)
    cli_env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)
    cli_env["HOME"] = str(home)
    cli_env["AITHER_LICENSE_PUBKEY_PATH"] = str(pub_p)
    cli_env["AITHER_LICENSE_STATUS_PATH"] = str(tmp_path / "no-status.json")
    cli_env["AITHER_APPLIANCE_LICENSE_PATH"] = str(tmp_path / "no-appliance.lic")
    cli_env["AWNIX_EDITION_JSON_PATH"] = str(ed_p)
    cli_env["AWNIX_HEADLESS_TEST_GUARD"] = "1"
    cli_env["AITHER_TEST_OFFLINE"] = "1"

    for subcmd in (["set-ui", "aitheros"], ["stage", "fairies"], ["upgrade-tier", "uprizeos"], ["toggle-ui"]):
        p_deny = subprocess.run(
            [sys.executable, str(AITHER_DESKTOP_BIN), *subcmd],
            env=cli_env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert p_deny.returncode == 2, f"Expected exit 2 for {subcmd}, got {p_deny.returncode}: {p_deny.stdout} {p_deny.stderr}"
        out_doc = json.loads(p_deny.stdout)
        assert out_doc["ok"] is False
        assert out_doc["entitlement_required"] is True
        assert out_doc["signin_cmd"] == "adk login"

    # HomeOS CLI ALWAYS succeeds without license
    p_home = subprocess.run(
        [sys.executable, str(AITHER_DESKTOP_BIN), "upgrade-tier", "homeos", "--no-rebase", "--no-packs", "--no-open"],
        env=cli_env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert p_home.returncode == 0, f"HomeOS upgrade-tier must exit 0: {p_home.stdout} {p_home.stderr}"
    assert json.loads(p_home.stdout)["ok"] is True

    # B. Live :47942 server HTTP 402 -> valid license -> HTTP 200 -> higher tier still HTTP 402
    srv = hd.HearthLocalWebServer(
        HEARTH_WEB_DIR,
        port=0,
        state_path=tmp_path / "seed-state.json",
        spaces_dir=tmp_path / "spaces",
        home=home,
        on_action=lambda argv: True,
    )
    srv.start()
    try:
        # Cross-port loopback CORS from :47940 (awnix-uprize-desktop) -> :47942 /api/tier/upgrade
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5.0)
        try:
            conn.request(
                "OPTIONS",
                "/api/tier/upgrade",
                headers={
                    "Host": f"127.0.0.1:{srv.port}",
                    "Origin": "http://127.0.0.1:47940",
                    "Sec-Fetch-Site": "same-site",
                },
            )
            r_opt = conn.getresponse()
            r_opt.read()
            assert r_opt.status == 204
            assert r_opt.getheader("Access-Control-Allow-Origin") == "http://127.0.0.1:47940"
        finally:
            conn.close()

        # GET /api/tier/capabilities returns pricing & locked paid entitlements
        c_cap, d_cap = _http_req(srv.port, "GET", "/api/tier/capabilities")
        assert c_cap == 200 and d_cap["ok"] is True
        assert d_cap["entitlements"]["hearth"]["entitled"] is True
        assert d_cap["entitlements"]["aitheros"]["entitled"] is False
        assert d_cap["pricing"]["aitheros"]["monthly_usd"] == 29
        assert d_cap["pricing"]["uprizeos"]["outright_usd"] == 999
        assert d_cap["pricing"]["fairies"]["outright_usd"] == 2999

        # Unlicensed POST /api/tier/upgrade from :47940 origin -> 402 Payment Required
        c_402, d_402 = _http_req(
            srv.port,
            "POST",
            "/api/tier/upgrade",
            body={"target": "aitheros", "sync_packs": False, "rebase_os": False},
            headers={"Origin": "http://127.0.0.1:47940", "Sec-Fetch-Site": "same-site"},
        )
        assert c_402 == 402
        assert d_402["ok"] is False
        assert d_402["entitlement_required"] is True
        assert d_402["error"] == "entitlement_required"
        assert d_402["required_tier"] == "standard"
        assert d_402["pricing"]["monthly_usd"] == 29
        assert d_402["signin_cmd"] == "adk login"
        assert "os_aitheros_monthly" in d_402["checkout_url"]

        # Install valid standard Ed25519 license -> AitherOS unlocks (200), UprizeOS still 402!
        (home / ".aither").mkdir(parents=True, exist_ok=True)
        (home / ".aither" / "license.json").write_text(
            json.dumps(_sign_adk_json(priv, {"lic_id": "std-live", "tier": "standard", "exp": int(time.time()) + 3600})),
            encoding="utf-8",
        )
        c_200, d_200 = _http_req(srv.port, "POST", "/api/tier/upgrade", body={"target": "aitheros", "sync_packs": False, "rebase_os": False})
        assert c_200 == 200 and d_200["ok"] is True and d_200["active_tier"] == "aitheros"

        c_402_up, d_402_up = _http_req(srv.port, "POST", "/api/tier/upgrade", body={"target": "uprizeos", "sync_packs": False, "rebase_os": False})
        assert c_402_up == 402 and d_402_up["entitlement_required"] is True and d_402_up["license_state"] == "insufficient_tier"

        # Replace with a license 10 days past exp (inside 30-day calendar grace) -> HTTP 200 with grace_warning!
        (home / ".aither" / "license.json").write_text(
            json.dumps(_sign_adk_json(priv, {"lic_id": "pro-grace", "tier": "professional", "exp": int(time.time()) - (10 * 86400)})),
            encoding="utf-8",
        )
        c_gr_cap, d_gr_cap = _http_req(srv.port, "GET", "/api/tier/upgrade")
        assert c_gr_cap == 200 and d_gr_cap["license"]["license_state"] == "grace"
        assert d_gr_cap["license"]["grace_warning"] is True
        assert 19 <= int(d_gr_cap["license"]["grace_days_remaining"]) <= 21
        c_gr_up, d_gr_up = _http_req(srv.port, "POST", "/api/tier/upgrade", body={"target": "uprizeos", "sync_packs": False, "rebase_os": False})
        assert c_gr_up == 200 and d_gr_up["ok"] is True and d_gr_up["license_state"] == "grace" and d_gr_up["grace_warning"] is True

        # Replace with a license 31 days past exp (lapsed) -> HTTP 402 back to Free HomeOS, while rollback stays 200!
        (home / ".aither" / "license.json").write_text(
            json.dumps(_sign_adk_json(priv, {"lic_id": "pro-lapsed", "tier": "professional", "exp": int(time.time()) - (31 * 86400)})),
            encoding="utf-8",
        )
        c_lap_up, d_lap_up = _http_req(srv.port, "POST", "/api/tier/upgrade", body={"target": "aitheros", "sync_packs": False, "rebase_os": False})
        assert c_lap_up == 402 and d_lap_up["entitlement_required"] is True and d_lap_up["license_state"] == "lapsed"
        c_lap_home, d_lap_home = _http_req(srv.port, "POST", "/api/tier/rollback", body={"switch_shell": False})
        assert c_lap_home == 200 and d_lap_home["ok"] is True and d_lap_home["active_tier"] == "hearth"

        # Restore active standard license for CLI check
        (home / ".aither" / "license.json").write_text(
            json.dumps(_sign_adk_json(priv, {"lic_id": "std-live", "tier": "standard", "exp": int(time.time()) + 3600})),
            encoding="utf-8",
        )

        # CLI upgrade-tier aitheros also now succeeds with exit 0 while uprizeos still exits 2!
        p_ok = subprocess.run(
            [sys.executable, str(AITHER_DESKTOP_BIN), "upgrade-tier", "aitheros", "--no-rebase", "--no-packs", "--no-open"],
            env=cli_env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert p_ok.returncode == 0
        p_still_deny = subprocess.run(
            [sys.executable, str(AITHER_DESKTOP_BIN), "upgrade-tier", "uprizeos", "--no-rebase", "--no-packs", "--no-open"],
            env=cli_env,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert p_still_deny.returncode == 2
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# 7. Hearth Settings & Pure HomeOS OOBE Commercial Pricing UI Contract
# ---------------------------------------------------------------------------


def test_hearth_and_oobe_commercial_pricing_ui_and_hygiene(tmp_path: Path) -> None:
    oobe = _load_script_module("awnix_oobe_lic_t7", OOBE_BIN)
    ed_p = tmp_path / "edition.json"
    ed_p.write_text(json.dumps({"schema": 1, "edition": "homeos", "os_tier": "homeos", "ui_shell": "hearth"}), encoding="utf-8")
    cfg_dir = tmp_path / "oobe-cfg"
    cfg_dir.mkdir()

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
        assert boot["tier_pricing"]["step_up_credit"] is True
        assert boot["tier_pricing"]["zero_bricking"] is True
        assert boot["tier_pricing"]["tiers"]["hearth"]["free_forever"] is True
        assert boot["tier_pricing"]["tiers"]["aitheros"]["monthly_usd"] == 29
        assert boot["tier_pricing"]["tiers"]["aitheros"]["outright_usd"] == 249
        assert boot["tier_pricing"]["tiers"]["uprizeos"]["monthly_usd"] == 99
        assert boot["tier_pricing"]["tiers"]["uprizeos"]["outright_usd"] == 999
        assert boot["tier_pricing"]["tiers"]["fairies"]["monthly_usd"] == 499
        assert boot["tier_pricing"]["tiers"]["fairies"]["outright_usd"] == 2999
    finally:
        srv.stop()

    hearth_js = (HEARTH_WEB_DIR / "hearth.js").read_text(encoding="utf-8")
    hearth_css = (HEARTH_WEB_DIR / "hearth.css").read_text(encoding="utf-8")
    oobe_js = (OOBE_WEB_DIR / "oobe.js").read_text(encoding="utf-8")
    oobe_css = (OOBE_WEB_DIR / "oobe.css").read_text(encoding="utf-8")

    # Hearth Upgrade Edition commercial pricing & lock-state UX
    for needle in (
        "$0 Free Forever",
        "$29/mo",
        "$249 outright",
        "$99/mo",
        "$999 outright",
        "$499/mo",
        "$799/mo fleet",
        "$2,999 outright",
        "100% step-up credit",
        "Zero bricking",
        "Outright (Perpetual)",
        "Upgrade on AitherShop",
        "Already licensed? Sign in with Aitherium",
        "Unlock & Switch",
        "status === 402",
        "entitlement_required",
        "adk login",
        "30-Day Calendar Grace Period Active",
        "Renew on AitherShop",
        "source-available",
    ):
        assert needle in hearth_js, f"Missing expected licensing UI text in hearth.js: {needle}"
    assert "no login wall" not in hearth_js.lower()
    assert "no login wall" not in oobe_js.lower()
    assert "source-available" in oobe_js.lower()

    # Pure HomeOS OOBE commercial pricing + strict zero-innerHTML safety
    for needle in (
        "$0 Free Forever",
        "$29/mo",
        "$249 outright",
        "$99/mo",
        "$999 outright",
        "$499/mo",
        "$2,999 outright",
        "100% step-up credit",
        "Zero bricking",
    ):
        assert needle in oobe_js, f"Missing expected licensing UI text in oobe.js: {needle}"
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in oobe_js, f"Forbidden DOM sink {sink} in oobe.js"

    # CSS canonical radius {0, 6, 8, 12, 16, 999}px & zero #6ea8fe
    for css_name, css_txt in (("hearth.css", hearth_css), ("oobe.css", oobe_css)):
        assert "#6ea8fe" not in css_txt.lower(), f"Forbidden legacy #6ea8fe in {css_name}"
        for lineno, line in enumerate(css_txt.splitlines(), 1):
            if "border-radius:" not in line:
                continue
            vals = [float(x) for x in re.findall(r"\b(\d+(?:\.\d+)?)px\b", line)]
            bad = [v for v in vals if v not in (0.0, 6.0, 8.0, 12.0, 16.0, 999.0)]
            assert not bad, f"Non-canonical border-radius {bad} in {css_name}:{lineno}: {line.strip()}"
