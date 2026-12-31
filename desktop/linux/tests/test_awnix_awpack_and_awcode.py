"""Comprehensive headless tests for Wave 3C native `awpack` manager, systemd sync timer,
`/api/stack/awpack/*` & `awcode` stack API, `awnix-settings` Updates section,
`awnix-control-center` cached Updates pill, and `awnix-fleet-checkin` convergence."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))


def _load_script(mod_name: str, path: Path) -> Any:
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _make_fake_awpack_bin(home: Path) -> Path:
    b = home / ".local" / "bin" / "awpack"
    b.parent.mkdir(parents=True, exist_ok=True)
    b.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
    os.chmod(b, 0o755)
    return b


def _sample_runner(
    *,
    updates: List[Dict[str, Any]] | None = None,
    packages: List[Dict[str, Any]] | None = None,
    wrapped_json: bool = False,
    calls_out: List[List[str]] | None = None,
):
    default_pkgs = packages if packages is not None else [
        {
            "name": "aitheros-ui",
            "kind": "ui",
            "version": "1.2.0",
            "installed_version": "1.1.0",
            "channel": "stable",
            "repo_id": "aitherium-official",
            "held": False,
            "summary": "AitherOS desktop shell & GTK4 UI",
        },
        {
            "name": "awcode",
            "kind": "app",
            "version": "0.1.1",
            "installed_version": "0.1.0",
            "channel": "stable",
            "repo_id": "aitherium-official",
            "held": False,
            "summary": "Native AwCode sovereign IDE",
        },
        {
            "name": "awsh",
            "kind": "brick",
            "version": "2.4.0",
            "installed_version": "2.3.0",
            "channel": "stable",
            "repo_id": "aitherium-official",
            "held": False,
            "summary": "AitherOS shell & agent harness",
        },
        {
            "name": "aw-custom-driver",
            "kind": "driver",
            "version": "1.0.0",
            "installed_version": "1.0.0",
            "channel": "stable",
            "repo_id": "aitherium-official",
            "held": True,
            "summary": "Future custom package kind",
        },
    ]
    default_plan = updates if updates is not None else [
        {
            "name": "aitheros-ui",
            "kind": "ui",
            "repo_id": "aitherium-official",
            "channel": "stable",
            "installed_version": "1.1.0",
            "target_version": "1.2.0",
            "action": "upgrade",
            "auto_apply": "apply",
            "held": False,
            "hardware_compatible": True,
        },
        {
            "name": "awcode",
            "kind": "app",
            "repo_id": "aitherium-official",
            "channel": "stable",
            "installed_version": "0.1.0",
            "target_version": "0.1.1",
            "action": "stage",
            "auto_apply": "stage",
            "held": False,
            "hardware_compatible": True,
        },
        {
            "name": "awsh",
            "kind": "brick",
            "repo_id": "aitherium-official",
            "channel": "stable",
            "installed_version": "2.3.0",
            "target_version": "2.4.0",
            "action": "stage",
            "auto_apply": "stage",
            "held": False,
            "hardware_compatible": True,
        },
        {
            "name": "aw-custom-driver",
            "kind": "driver",
            "repo_id": "aitherium-official",
            "channel": "stable",
            "installed_version": "1.0.0",
            "target_version": "1.1.0",
            "action": "held",
            "auto_apply": "stage",
            "held": True,
            "hardware_compatible": True,
        },
    ]

    def _runner(cmd: List[str], timeout: float, env: Dict[str, str]) -> Tuple[int, str, str]:
        if calls_out is not None:
            calls_out.append(list(cmd))
        assert env.get("MALLOC_ARENA_MAX") == "2"
        if "repo" in cmd and "sync" in cmd:
            body: Any = [{"repo_id": "aitherium-official", "verified": True, "packages": len(default_pkgs)}]
            if wrapped_json:
                body = {"synced": body}
            return 0, json.dumps(body), ""
        if "repo" in cmd and "list" in cmd:
            body = [
                {
                    "id": "aitherium-official",
                    "enabled": True,
                    "synced": True,
                    "public_key": "d2649c65671a234c7c8b5d0cc043cfbfb9b3e01ad051b5eecd976e7fc6525c00",
                }
            ]
            if wrapped_json:
                body = {"repos": body}
            return 0, json.dumps(body), ""
        if "list" in cmd:
            body = {"packages": default_pkgs} if wrapped_json else default_pkgs
            return 0, json.dumps(body), ""
        if "check" in cmd:
            body = {"updates": default_plan} if wrapped_json else default_plan
            return 0, json.dumps(body), ""
        if "upgrade" in cmd:
            is_dry = "--dry-run" in cmd
            pkg_name = "aitheros-ui"
            if "--package" in cmd:
                pkg_name = cmd[cmd.index("--package") + 1]
            return 0, json.dumps({
                "results": [
                    {
                        "name": pkg_name,
                        "executed": not is_dry,
                        "outcome": "dry-run:apply" if is_dry else "applied",
                    }
                ]
            }), ""
        if "hold" in cmd:
            target = cmd[-1]
            return 0, json.dumps({target: "*"}), ""
        if "unhold" in cmd:
            return 0, json.dumps({}), ""
        if "rollback" in cmd:
            target = cmd[-1]
            return 0, json.dumps({
                "name": target,
                "from_version": "1.2.0",
                "to_version": "1.1.0",
                "dry_run": "--dry-run" in cmd,
            }), ""
        return 0, "{}", ""

    return _runner


# =============================================================================
# 1. awnix_awpack_manager.py Core Library
# =============================================================================


def test_awpack_manager_seeds_config_syncs_caches_0600_and_dedups_notifications(tmp_path: Path):
    import awnix_awpack_manager as awm

    _make_fake_awpack_bin(tmp_path)
    missing_sys_cfg = tmp_path / "etc" / "aither" / "awpack.yaml"
    calls: List[List[str]] = []
    runner = _sample_runner(calls_out=calls)

    # Pre-seed an existing notification + DND=True to verify preservation
    nc_path = awm.notification_center_path(tmp_path)
    nc_path.parent.mkdir(parents=True, exist_ok=True)
    nc_path.write_text(
        json.dumps(
            {
                "schema": 1,
                "dnd": True,
                "unread_count": 1,
                "total_count": 1,
                "items": [
                    {
                        "id": "existing-alert",
                        "app": "Calendar",
                        "category": "general",
                        "title": "Standup",
                        "body": "In 5 min",
                        "urgency": "normal",
                        "ts": 1700000000.0,
                        "read": False,
                        "queued_under_dnd": True,
                    }
                ],
                "updated_at": 1700000000.0,
            }
        ),
        encoding="utf-8",
    )

    res = awm.check_updates(
        sync=True,
        notify=True,
        save_cache=True,
        home=tmp_path,
        system_config=missing_sys_cfg,
        runner=runner,
    )
    assert res["ok"] is True
    assert res["repo_signed_verified"] is True
    assert res["updates_count"] == 3  # held driver excluded from actionable updates
    assert res["held_count"] == 1
    assert res["by_kind"]["app"] == 1
    assert res["by_kind"]["driver"] == 1
    assert res["awcode"]["update_available"] is True
    assert res["awcode"]["latest_version"] == "0.1.1"
    assert res["notification"]["pushed"] is True

    # Default config seeded cleanly
    user_cfg = awm.user_awpack_config_path(tmp_path)
    assert user_cfg.is_file()
    cfg_text = user_cfg.read_text(encoding="utf-8")
    assert awm.OFFICIAL_REPO_URL in cfg_text
    assert awm.OFFICIAL_REPO_PUBKEY in cfg_text
    assert "\r" not in cfg_text

    # Cached snapshot file is atomic 0o600
    snap_path = awm.awpack_state_path(tmp_path)
    assert snap_path.is_file()
    assert (snap_path.stat().st_mode & 0o777) == 0o600

    # Notification center alert pushed, preserves existing item & DND flag, mode 0o600
    assert (nc_path.stat().st_mode & 0o777) == 0o600
    nc_doc = json.loads(nc_path.read_text(encoding="utf-8"))
    assert nc_doc["dnd"] is True
    assert nc_doc["total_count"] == 2
    assert nc_doc["unread_count"] == 2
    aw_notif = next(it for it in nc_doc["items"] if it["id"] == awm.AWPACK_NOTIF_ID)
    assert aw_notif["app"] == awm.AWPACK_NOTIF_APP
    assert aw_notif["queued_under_dnd"] is True
    assert "3 signed Aither updates ready" in aw_notif["title"]

    # Repeat check with identical updates must deduplicate (no notification spam)
    res2 = awm.check_updates(
        sync=False,
        notify=True,
        save_cache=True,
        home=tmp_path,
        system_config=missing_sys_cfg,
        runner=runner,
    )
    assert res2["notification"].get("deduped") is True
    assert res2["notification"].get("pushed") is False

    # Zero-subprocess mtime-cached read
    calls_before = len(calls)
    cached = awm.get_awpack_status(home=tmp_path, live=False, system_config=missing_sys_cfg)
    assert len(calls) == calls_before
    assert cached["updates_count"] == 3
    assert cached["cached"] is True

    # When updates drop to 0, Notification Center clears stale awpack alert cleanly
    empty_runner = _sample_runner(updates=[], packages=[])
    res3 = awm.check_updates(
        sync=False,
        notify=True,
        save_cache=True,
        home=tmp_path,
        system_config=missing_sys_cfg,
        runner=empty_runner,
    )
    assert res3["updates_count"] == 0
    assert res3["notification"].get("cleared") is True
    nc_after = json.loads(nc_path.read_text(encoding="utf-8"))
    assert all(it["id"] != awm.AWPACK_NOTIF_ID for it in nc_after["items"])
    assert len(nc_after["items"]) == 1


def test_awpack_manager_wrapped_json_upgrade_hold_rollback_and_validation(tmp_path: Path):
    import awnix_awpack_manager as awm

    _make_fake_awpack_bin(tmp_path)
    missing_sys_cfg = tmp_path / "etc" / "awpack.yaml"
    calls: List[List[str]] = []
    runner = _sample_runner(wrapped_json=True, calls_out=calls)

    # Wrapped object JSON tolerated cleanly
    chk = awm.check_updates(sync=True, home=tmp_path, system_config=missing_sys_cfg, runner=runner)
    assert chk["ok"] is True
    assert chk["updates_count"] == 3

    # Plan mode passes --dry-run
    plan = awm.upgrade_packages(
        package="aitheros-ui",
        apply=False,
        home=tmp_path,
        system_config=missing_sys_cfg,
        runner=runner,
    )
    assert plan["ok"] is True
    assert plan["mode"] == "plan"
    assert plan["planned_count"] == 1
    assert any("--dry-run" in c for c in calls)

    # Apply mode passes --apply --execute --continue-on-error and refreshes cache
    applied = awm.upgrade_packages(
        packages=["aitheros-ui", "awcode"],
        apply=True,
        execute=True,
        home=tmp_path,
        system_config=missing_sys_cfg,
        runner=runner,
    )
    assert applied["ok"] is True
    assert applied["mode"] == "apply"
    assert applied["applied_count"] == 2
    assert any("--apply" in c and "--execute" in c for c in calls)

    # Hold & unhold mutate cached state immediately
    held = awm.hold_package("awsh", hold=True, home=tmp_path, system_config=missing_sys_cfg, runner=runner)
    assert held["ok"] is True and held["held"] is True
    cached_after_hold = awm.read_cached_updates(home=tmp_path, system_config=missing_sys_cfg)
    assert "awsh" in cached_after_hold["holds"]
    assert all(u["name"] != "awsh" for u in cached_after_hold["updates"])

    unheld = awm.unhold_package("awsh", home=tmp_path, system_config=missing_sys_cfg, runner=runner)
    assert unheld["ok"] is True and unheld["held"] is False

    # Rollback works cleanly
    rb = awm.rollback_package("aitheros-ui", dry_run=False, execute=True, home=tmp_path, system_config=missing_sys_cfg, runner=runner)
    assert rb["ok"] is True
    assert rb["from_version"] == "1.2.0"
    assert rb["to_version"] == "1.1.0"

    # Security validation rejects shell/flag injection
    bad_pkg = awm.hold_package("--evil-flag", home=tmp_path, system_config=missing_sys_cfg, runner=runner)
    assert bad_pkg["ok"] is False
    bad_pkg2 = awm.rollback_package("foo;rm -rf /", home=tmp_path, system_config=missing_sys_cfg, runner=runner)
    assert bad_pkg2["ok"] is False
    bad_kind = awm.list_packages(kind="--bad", home=tmp_path, system_config=missing_sys_cfg, runner=runner)
    assert bad_kind["ok"] is False


def test_awpack_manager_4tier_filtering_and_missing_bin_graceful_fallback(tmp_path: Path):
    import awnix_awpack_manager as awm

    # Missing awpack binary falls back gracefully
    res = awm.check_updates(
        sync=True,
        home=tmp_path,
        system_config=tmp_path / "etc" / "awpack.yaml",
        which_fn=lambda _name: None,
    )
    assert res["ok"] is False
    assert res["awpack_available"] is False
    badge = awm.format_updates_badge(res)
    assert badge["state"] == "unavailable"

    # Tier filtering: Tier 1 HomeOS hides dev bricks/apps (awcode/awsh) and keeps safe UI updates
    sample_status = {
        "awpack_available": True,
        "repo_signed_verified": True,
        "updates_count": 3,
        "total_packages": 3,
        "updates": [
            {"name": "aitheros-ui", "kind": "ui", "is_upgrade": True, "is_new_install": False},
            {"name": "awcode", "kind": "app", "is_upgrade": True, "is_new_install": False},
            {"name": "awsh", "kind": "brick", "is_upgrade": True, "is_new_install": False},
        ],
        "packages": [
            {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.1.0"},
            {"name": "awcode", "kind": "app", "installed_version": "0.1.0"},
            {"name": "awsh", "kind": "brick", "installed_version": "2.3.0"},
        ],
    }
    home_view = awm.filter_status_for_tier(sample_status, tier="hearth", home=tmp_path)
    assert home_view["tier"] == "hearth"
    assert home_view["updates_count"] == 1
    assert [u["name"] for u in home_view["updates"]] == ["aitheros-ui"]
    assert home_view["awcode_visible"] is False
    assert home_view["developer_stack_visible"] is False

    for full_tier in ("aitheros", "uprizeos", "fairies"):
        v = awm.filter_status_for_tier(sample_status, tier=full_tier, home=tmp_path)
        assert v["tier"] == full_tier
        assert v["updates_count"] == 3
        assert v["awcode_visible"] is True
        assert v["developer_stack_visible"] is True


# =============================================================================
# 2. awnix-awpack-sync CLI & User Systemd Service / Timer Units
# =============================================================================


def test_awpack_sync_cli_selftest_and_systemd_units():
    sync_bin = LINUX_DIR / "awnix-awpack-sync"
    svc_file = LINUX_DIR / "awnix-awpack-sync.service"
    tmr_file = LINUX_DIR / "awnix-awpack-sync.timer"

    assert sync_bin.is_file() and os.access(sync_bin, os.X_OK)
    assert svc_file.is_file()
    assert tmr_file.is_file()

    # --self-test runs cleanly offline
    res = subprocess.run(
        [sys.executable, str(sync_bin), "--self-test"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "PASS" in res.stdout

    # Service unit security, memory & timeout invariants
    svc_txt = svc_file.read_text(encoding="utf-8")
    assert "ConditionUser=!root" in svc_txt
    assert "Type=oneshot" in svc_txt
    assert "ExecStart=%h/.local/bin/awnix-awpack-sync sync --quiet" in svc_txt
    assert "SuccessExitStatus=2" in svc_txt
    assert "Environment=MALLOC_ARENA_MAX=2" in svc_txt
    assert "MemoryMax=180M" in svc_txt
    assert "TimeoutStartSec=90" in svc_txt
    assert "/home/" not in svc_txt

    # Timer unit 30m + 2m post-boot schedule
    tmr_txt = tmr_file.read_text(encoding="utf-8")
    assert "ConditionUser=!root" in tmr_txt
    assert "OnBootSec=2min" in tmr_txt
    assert "OnUnitActiveSec=30min" in tmr_txt
    assert "Persistent=true" in tmr_txt
    assert "Unit=awnix-awpack-sync.service" in tmr_txt
    assert "WantedBy=timers.target" in tmr_txt

    # CLI offline exit code 2 when awpack unavailable
    cli = _load_script("awnix_awpack_sync_cli_mod", sync_bin)
    with mock.patch.object(cli.awm, "check_updates", return_value={"ok": False, "awpack_available": False, "last_error": "awpack not installed"}):
        rc = cli.main(["--quiet", "sync"])
        assert rc == cli.EXIT_OFFLINE


# =============================================================================
# 3. awnix_stack_api.py (/api/stack/awpack/* & awcode inventory)
# =============================================================================


def test_stack_api_awpack_routes_and_awcode_presence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    sa = _load_script("awnix_stack_api_wave3c_test_mod", LINUX_DIR / "awnix_stack_api.py")
    awm = _load_script("awnix_awpack_mgr_stack_test_mod", LINUX_DIR / "awnix_awpack_manager.py")
    monkeypatch.setattr(sa, "_awpack_mgr", awm)

    _make_fake_awpack_bin(tmp_path)
    missing_sys_cfg = tmp_path / "etc" / "awpack.yaml"
    runner = _sample_runner()

    # Bind manager calls to tmp_path + mock runner
    monkeypatch.setattr(
        awm,
        "get_awpack_status",
        lambda live=False, sync=False, tier=None: awm.filter_status_for_tier(
            {
                "ok": True,
                "awpack_available": True,
                "repo_signed_verified": True,
                "total_packages": 3,
                "installed_count": 3,
                "updates_count": 2,
                "held_count": 0,
                "yanked_count": 0,
                "updates": [
                    {"name": "aitheros-ui", "kind": "ui", "version_delta": "1.1.0 -> 1.2.0", "is_upgrade": True, "is_new_install": False},
                    {"name": "awcode", "kind": "app", "version_delta": "0.1.0 -> 0.1.1", "is_upgrade": True, "is_new_install": False},
                ],
                "packages": [
                    {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.1.0"},
                    {"name": "awcode", "kind": "app", "installed_version": "0.1.0"},
                ],
                "by_kind": {"ui": 1, "app": 1},
                "awcode": {"name": "awcode", "installed": True, "installed_version": "0.1.0", "latest_version": "0.1.1", "update_available": True, "status": "update_available"},
            },
            tier=tier,
            home=tmp_path,
        ),
    )

    code, st = sa.dispatch_get("/api/stack/awpack/status", "tier=aitheros")
    assert code == 200 and st["ok"] is True
    assert st["updates_count"] == 2
    assert st["awcode"]["installed"] is True

    code_h, st_h = sa.dispatch_get("/api/stack/awpack/status", "tier=hearth")
    assert code_h == 200 and st_h["updates_count"] == 1
    assert st_h["awcode_visible"] is False

    code_c, awc = sa.dispatch_get("/api/stack/awcode", "")
    assert code_c == 200 and awc["name"] == "awcode" and awc["installed"] is True

    # POST /check, /upgrade, /hold, /rollback
    monkeypatch.setattr(awm, "check_updates", lambda **kw: awm.filter_status_for_tier({"ok": True, "awpack_available": True, "updates_count": 2, "updates": [], "packages": []}, tier=kw.get("tier"), home=tmp_path))
    c_chk, r_chk = sa.dispatch_post("/api/stack/awpack/check", {"sync": True})
    assert c_chk == 200 and r_chk["ok"] is True

    monkeypatch.setattr(awm, "upgrade_packages", lambda **kw: {"ok": True, "available": True, "mode": "apply" if kw.get("apply") else "plan", "applied_count": 1})
    c_up, r_up = sa.dispatch_post("/api/stack/awpack/upgrade", {"package": "awcode", "apply": True})
    assert c_up == 200 and r_up["mode"] == "apply"

    monkeypatch.setattr(awm, "hold_package", lambda pkg, **kw: {"ok": True, "available": True, "package": pkg, "held": kw.get("hold", True)})
    c_hd_bad, _ = sa.dispatch_post("/api/stack/awpack/hold", {})
    assert c_hd_bad == 400
    c_hd, r_hd = sa.dispatch_post("/api/stack/awpack/hold", {"package": "awcode", "hold": True})
    assert c_hd == 200 and r_hd["held"] is True
    c_uh, r_uh = sa.dispatch_post("/api/stack/awpack/hold", {"package": "awcode", "action": "unhold"})
    assert c_uh == 200 and r_uh["held"] is False

    monkeypatch.setattr(awm, "rollback_package", lambda pkg, **kw: {"ok": True, "available": True, "package": pkg, "from_version": "0.1.1", "to_version": "0.1.0"})
    c_rb_bad, _ = sa.dispatch_post("/api/stack/awpack/rollback", {})
    assert c_rb_bad == 400
    c_rb, r_rb = sa.dispatch_post("/api/stack/awpack/rollback", {"package": "awcode"})
    assert c_rb == 200 and r_rb["to_version"] == "0.1.0"

    # Verify get_stack_summary carries awcode + awpack cleanly offline
    monkeypatch.setattr(sa, "_http_json", lambda *a, **k: (False, {}))
    monkeypatch.setattr(sa, "_run_cli", lambda *a, **k: (1, "", ""))
    summary = sa.get_stack_summary()
    assert summary["ok"] is True
    assert "awcode" in summary and summary["awcode"]["installed"] is True
    assert "awpack" in summary and summary["awpack"]["updates_count"] == 2
    assert runner is not None and missing_sys_cfg is not None


# =============================================================================
# 4. awnix-settings Updates & aw* Stack Section
# =============================================================================


def test_settings_updates_section_tier_gating_and_gtk4_css(tmp_path: Path):
    st = _load_script("awnix_settings_awpack_test_mod", LINUX_DIR / "awnix-settings")

    assert len(st.SETTINGS_SECTIONS) == 8
    assert any(s["id"] == "updates" for s in st.SETTINGS_SECTIONS)
    for alias in ("updates", "update", "awpack", "packages", "awcode", "stack-updates"):
        assert st.normalize_settings_section(alias) == "updates"

    # Tier 1 HomeOS summary stays calm and hides AwCode / dev stack
    view_home = st.read_awpack_updates_view(home=tmp_path, tier="hearth", live=False)
    sum_home = st.build_updates_section_summary(view_home)
    assert sum_home["title"] == "System Updates"
    assert sum_home["show_awcode"] is False
    assert sum_home["show_stack_catalog"] is False

    # Tier 2 AitherOS unlocks Updates & aw* Stack + AwCode
    view_pro = st.read_awpack_updates_view(home=tmp_path, tier="aitheros", live=False)
    sum_pro = st.build_updates_section_summary(view_pro)
    assert "awpack" in sum_pro["title"].lower()
    assert sum_pro["show_awcode"] is True
    assert sum_pro["show_stack_catalog"] is True

    # Canonical CSS parses cleanly with GTK4 Gtk.CssProvider (0 errors)
    css_bytes = st.build_settings_css(st.resolve_settings_theme(home=tmp_path))
    css_txt = css_bytes.decode("utf-8")
    for cls in (".st-pkg-row", ".st-kind-tag", ".st-delta", ".st-pill.compact"):
        assert cls in css_txt
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        errors: List[str] = []
        prov = Gtk.CssProvider()
        prov.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
        prov.load_from_data(css_bytes)
        assert errors == [], f"GTK4 CSS parse errors in awnix-settings: {errors}"
    except ImportError:
        pass

    # --self-test passes
    r = subprocess.run([sys.executable, str(LINUX_DIR / "awnix-settings"), "--self-test"], capture_output=True, text=True, timeout=10)
    assert r.returncode == 0, r.stderr


# =============================================================================
# 5. awnix-control-center Zero-Hidden-CPU Updates Pill
# =============================================================================


def test_control_center_updates_pill_zero_subprocess_and_css_completeness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cc = _load_script("awnix_cc_awpack_test_mod", LINUX_DIR / "awnix-control-center")
    import awnix_awpack_manager as awm

    _make_fake_awpack_bin(tmp_path)
    awm.write_cached_updates(
        {
            "updated_at": 1735650000.0,
            "awpack_available": True,
            "repo_signed_verified": True,
            "total_packages": 2,
            "installed_count": 2,
            "updates_count": 2,
            "updates": [
                {"name": "aitheros-ui", "kind": "ui", "version_delta": "1.1.0 -> 1.2.0", "is_upgrade": True, "is_new_install": False},
                {"name": "awcode", "kind": "app", "version_delta": "0.1.0 -> 0.1.1", "is_upgrade": True, "is_new_install": False},
            ],
            "packages": [
                {"name": "aitheros-ui", "kind": "ui", "installed_version": "1.1.0"},
                {"name": "awcode", "kind": "app", "installed_version": "0.1.0"},
            ],
        },
        home=tmp_path,
    )

    # Reading cached updates MUST spawn zero subprocesses
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("subprocess.run must not be called")))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("subprocess.Popen must not be called")))

    pro_snap = cc.read_awpack_updates_fast(home=tmp_path, tier="aitheros")
    assert pro_snap["updates_count"] == 2
    assert pro_snap["badge"]["state"] == "updates"
    assert "2 Aither updates" in pro_snap["badge"]["label"]

    home_snap = cc.read_awpack_updates_fast(home=tmp_path, tier="hearth")
    assert home_snap["updates_count"] == 1
    assert "1 OS update" in home_snap["badge"]["label"]

    assert cc.resolve_awpack_updates_action_cmd("settings")[-2:] == ["--tab", "updates"]
    assert cc.resolve_awpack_updates_action_cmd("apply")[-1] == "apply"

    # Preserve canonical tabs & CSS class completeness
    assert cc.VALID_TABS == ("wifi", "bluetooth", "audio", "display", "gaming", "aither")
    cc_src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    css_bytes = cc.build_css(cc.resolve_theme_and_brand(home=tmp_path))
    css_txt = css_bytes.decode("utf-8")
    for cls in set(re.findall(r'add_css_class\("(cc-[a-z0-9-]+)"\)', cc_src)):
        assert f".{cls}" in css_txt, f"Missing CSS rule for .{cls} in Control Center build_css()"

    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        errors: List[str] = []
        prov = Gtk.CssProvider()
        prov.connect("parsing-error", lambda _p, _s, err: errors.append(str(err)))
        prov.load_from_data(css_bytes)
        assert errors == [], f"GTK4 CSS parse errors in awnix-control-center: {errors}"
    except ImportError:
        pass


# =============================================================================
# 6. awnix-fleet-checkin Timer Installation & Enablement
# =============================================================================


def test_fleet_checkin_installs_and_enables_awpack_sync_timer(tmp_path: Path):
    fc = _load_script("awnix_fc_awpack_test_mod", LINUX_DIR / "awnix-fleet-checkin")

    assert "awnix-awcode" in fc.BIN_FILES
    assert "awnix-awpack-sync" in fc.BIN_FILES
    assert "awnix_awpack_manager.py" in fc.BIN_FILES
    assert "awnix_a30_search_bridge.py" in fc.BIN_FILES
    assert "awnix_platform_bridge.py" in fc.BIN_FILES
    assert "awnix-awpack-sync.service" in fc.SYSTEMD_USER_FILES
    assert "awnix-awpack-sync.timer" in fc.SYSTEMD_USER_FILES

    # Wave 3 bridge modules wired into ACTIVE_UNIT_RESTART_TRIGGERS
    triggers = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert "awnix_a30_search_bridge.py" in triggers["awnix-uprize-desktop.service"]
    assert "awnix_platform_bridge.py" in triggers["awnix-uprize-desktop.service"]
    assert "awnix_awpack_manager.py" in triggers["awnix-uprize-desktop.service"]
    assert "awnix_a30_search_bridge.py" in triggers["aither-search.service"]
    assert "awnix_a30_search_bridge.py" in triggers["awnix-palette.service"]
    assert "awnix_platform_bridge.py" in triggers["awnix-control-center.service"]
    assert "awnix_awpack_manager.py" in triggers["awnix-control-center.service"]

    # Settings AwCode card only shows Update button when AwCode is installed
    settings_src = (LINUX_DIR / "awnix-settings").read_text(encoding="utf-8")
    assert "if awc_inst and awc_upd and avail and not child_res:" in settings_src

    # Create installed unit files in tmp home
    udir = tmp_path / ".config" / "systemd" / "user"
    udir.mkdir(parents=True, exist_ok=True)
    (udir / "awnix-awpack-sync.service").write_text("[Unit]\nDescription=test\n", encoding="utf-8")
    (udir / "awnix-awpack-sync.timer").write_text("[Timer]\nOnUnitActiveSec=30min\n", encoding="utf-8")

    # 1. Inactive timer gets enabled & started
    calls: List[List[str]] = []

    def fake_inactive(cmd, **_kw):
        calls.append(list(cmd))
        if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
            return 1, "disabled\n", ""
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return 3, "inactive\n", ""
        return 0, "", ""

    res = fc.ensure_awpack_sync_timer(tmp_path, dry_run=False, manage_services=True, run_cmd=fake_inactive)
    assert res["status"] == "started" and res["changed"] is True and res["active"] is True
    assert ["systemctl", "--user", "enable", "--now", "awnix-awpack-sync.timer"] in calls

    # 2. Already enabled+active is idempotent no-op
    def fake_active(cmd, **_kw):
        if cmd[:3] == ["systemctl", "--user", "is-enabled"]:
            return 0, "enabled\n", ""
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return 0, "active\n", ""
        raise AssertionError(f"unexpected cmd: {cmd}")

    res2 = fc.ensure_awpack_sync_timer(tmp_path, dry_run=False, manage_services=True, run_cmd=fake_active)
    assert res2["status"] == "active" and res2["changed"] is False

    # 3. Respects dry_run and disabled opt-out
    res_dry = fc.ensure_awpack_sync_timer(tmp_path, dry_run=True, manage_services=True, run_cmd=fake_inactive)
    assert res_dry["status"] == "would_enable" and res_dry["changed"] is True
    res_off = fc.ensure_awpack_sync_timer(tmp_path, enabled=False, run_cmd=fake_inactive)
    assert res_off["status"] == "disabled_by_config" and res_off["changed"] is False

    # 4. Offline / container without systemd bus never fails
    def fake_no_bus(_cmd, **_kw):
        return 1, "", "Failed to connect to bus: No medium found"

    res_nobus = fc.ensure_awpack_sync_timer(tmp_path, dry_run=False, manage_services=True, run_cmd=fake_no_bus)
    assert res_nobus["status"] == "skipped_no_systemd_bus" and res_nobus["changed"] is False


# =============================================================================
# 7. Wave 3C Hygiene Gate (Brand, LF-Only, Zero Owner Leaks, Canonical Radii)
# =============================================================================


def test_wave3c_owned_files_hygiene_and_branding():
    owned = [
        LINUX_DIR / "awnix_awpack_manager.py",
        LINUX_DIR / "awnix-awpack-sync",
        LINUX_DIR / "awnix-awpack-sync.service",
        LINUX_DIR / "awnix-awpack-sync.timer",
        LINUX_DIR / "awnix_stack_api.py",
        LINUX_DIR / "awnix-settings",
        LINUX_DIR / "awnix-control-center",
    ]
    banned_leaks = (
        "/home/" + "wz" + "ns",
        "/run/user/" + "1000",
        "100.64." + "0.",
        "dgx-" + "spark",
        "awnix" + "0",
    )
    banned_apple = ("SF Pro", "-apple-system", "BlinkMacSystemFont", "SFMono-Regular", "Spotlight")
    for fp in owned:
        raw = fp.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {fp.name}"
        txt = raw.decode("utf-8")
        assert ("Ae" + "ther") not in txt and ("ae" + "ther") not in txt.lower(), f"Brand spelling drift in {fp.name}"
        for tok in banned_leaks:
            assert tok not in txt, f"Owner/host path or tailnet literal detected in {fp.name}"
        for tok in banned_apple:
            assert tok not in txt, f"Non-Aither platform token detected in {fp.name}"
