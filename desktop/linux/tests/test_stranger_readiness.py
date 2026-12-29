"""Rung 2 Stranger-Readiness tests: zero-account standalone defaults, hardware-agnostic OOBE,
opt-in boot profiles, zero-404 fleet-checkin, clean telemetry, non-NVIDIA record codecs, and bootc baking."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

LINUX_DIR = Path(__file__).resolve().parent.parent

AITHER_DESKTOP = LINUX_DIR / "aither-desktop"
SHELL_MODE = LINUX_DIR / "awnix-shell-mode"
CONTROL_CENTER = LINUX_DIR / "awnix-control-center"
OOBE_BIN = LINUX_DIR / "awnix-oobe"
TELEMETRY_PY = LINUX_DIR / "awnix_hearth_telemetry.py"
FLEET_CHECKIN = LINUX_DIR / "awnix-fleet-checkin"
RECORD_BIN = LINUX_DIR / "awnix-record"
HEARTH_JS = LINUX_DIR / "hearth-web" / "hearth.js"


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_stranger_zero_account_standalone_defaults_and_signed_in_parity(tmp_path: Path):
    ad = _load_mod("aither_desktop_stranger_test", AITHER_DESKTOP)
    sm = _load_mod("awnix_shell_mode_stranger_test", SHELL_MODE)
    cc = _load_mod("awnix_control_center_stranger_test", CONTROL_CENTER)

    stranger_home = tmp_path / "stranger"
    stranger_home.mkdir()
    cfg_p = stranger_home / ".config" / "awnix" / "desktop.json"

    # 1. Clean stranger HOME: zero auth, zero workspace.json -> "On This PC" standalone
    assert ad.is_authenticated_user(home=stranger_home) is False
    assert sm.is_authenticated_user(home=stranger_home) is False
    assert cc.is_authenticated_user(home=stranger_home) is False

    ws_ad = ad.load_workspace_record(home=stranger_home, cfg_path=cfg_p)
    assert ws_ad["slug"] == "local"
    assert ws_ad["name"] == "On This PC"
    assert ws_ad["tenant_id"] == ""
    assert ws_ad["standalone"] is True
    assert ws_ad["portal_url"] == ""
    assert ws_ad["api_base_url"] == ""

    brand_ad = ad.resolve_brand_info({}, home=stranger_home)
    assert brand_ad["standalone"] is True
    assert brand_ad["tenant"] == ""
    assert brand_ad["portal_url"] == ""

    pill = sm.workspace_pill_payload(cfg_path=cfg_p, home=stranger_home)
    assert pill["text"] == "◈ AitherOS ▾"
    assert pill["workspace"] == "On This PC"
    assert "On This PC (Standalone)" in pill["tooltip"]
    assert pill["standalone"] is True
    assert pill["oidc_issuer"] == ""
    for leaked in ("tnt_aitherium", "Garg", "David", "idp.aitherium.com"):
        assert leaked not in json.dumps(pill)

    avail = sm.list_available_workspaces(home=stranger_home, cfg_path=cfg_p)
    assert len(avail) == 1 and avail[0]["slug"] == "local"

    cc_ws = cc.load_active_workspace_summary(home=stranger_home)
    assert cc_ws["name"] == "On This PC" and cc_ws["standalone"] is True
    assert "gargbot" not in cc.visible_wear_palette_ids(home=stranger_home)

    # 2. Signed-in user preserves existing Aitherium workspace cleanly
    signed_home = tmp_path / "signed_in"
    (signed_home / ".aither").mkdir(parents=True)
    (signed_home / ".aither" / "auth.json").write_text(
        json.dumps({
            "active_profile": "portal",
            "profiles": {
                "portal": {"token": "tok_demo_valid", "endpoint": "https://idp.aitherium.com", "tenant_id": "tnt_aitherium"},
            },
        }),
        encoding="utf-8",
    )
    assert ad.is_authenticated_user(home=signed_home) is True
    ws_signed = ad.load_workspace_record(home=signed_home)
    assert ws_signed["standalone"] is False
    assert ws_signed["tenant_id"] == "tnt_aitherium"
    assert ws_signed["name"] == "Aitherium"


def test_lean_and_opt_in_boot_profiles_cli_and_dry_run(tmp_path: Path):
    ad = _load_mod("aither_desktop_profiles_test", AITHER_DESKTOP)
    assert "desktop" in ad.BOOT_PROFILES
    assert "media-hub" in ad.BOOT_PROFILES
    assert "fleet-standby" in ad.BOOT_PROFILES
    assert ad.BOOT_PROFILES["desktop"]["opt_in"] is False
    assert ad.BOOT_PROFILES["media-hub"]["opt_in"] is True
    assert ad.BOOT_PROFILES["fleet-standby"]["opt_in"] is True

    st = ad.get_boot_profiles_status()
    assert st["ok"] is True and "profiles" in st

    en = ad.set_boot_profile("media-hub", enabled=True, dry_run=True)
    assert en["ok"] is True and en["dry_run"] is True and en["profile"] == "media-hub"
    dis = ad.set_boot_profile("fleet-standby", enabled=False, dry_run=True)
    assert dis["ok"] is True and dis["dry_run"] is True and dis["profile"] == "fleet-standby"

    # CLI checks (never mutate live services)
    r_st = subprocess.run([sys.executable, str(AITHER_DESKTOP), "profile", "status"], capture_output=True, text=True, check=False)
    assert r_st.returncode == 0, r_st.stderr
    assert json.loads(r_st.stdout)["ok"] is True

    r_en = subprocess.run([sys.executable, str(AITHER_DESKTOP), "profile", "enable", "media-hub", "--dry-run"], capture_output=True, text=True, check=False)
    assert r_en.returncode == 0, r_en.stderr
    assert json.loads(r_en.stdout)["dry_run"] is True

    r_dis = subprocess.run([sys.executable, str(AITHER_DESKTOP), "profile", "disable", "fleet-standby", "--dry-run"], capture_output=True, text=True, check=False)
    assert r_dis.returncode == 0, r_dis.stderr
    assert json.loads(r_dis.stdout)["dry_run"] is True


def test_oobe_stranger_ready_hardware_agnostic_and_byok(tmp_path: Path):
    oobe = _load_mod("awnix_oobe_stranger_test", OOBE_BIN)

    # Clean stranger HOME --status & --self-test
    env = dict(os.environ)
    env["HOME"] = str(tmp_path)
    r_st = subprocess.run([sys.executable, str(OOBE_BIN), "--status"], env=env, capture_output=True, text=True, check=False)
    assert r_st.returncode == 0, r_st.stderr
    st = json.loads(r_st.stdout)
    assert st["brand"]["standalone"] is True
    assert st["brand"]["tenant"] == ""
    assert st["sso"]["signed_in"] is False
    assert "hearth" in st.get("starting_modes", [])
    assert "aitheros" in st.get("starting_modes", [])
    assert "uprizeos" in st.get("starting_modes", [])
    assert "fairies" in st.get("starting_modes", [])
    assert "desktop" in st.get("boot_profiles", [])

    r_self = subprocess.run([sys.executable, str(OOBE_BIN), "--self-test"], env=env, capture_output=True, text=True, check=False)
    assert r_self.returncode == 0, r_self.stderr

    # Hardware-agnostic inference detection: local GPU vs CPU-only vs BYOK
    opt_gpu = oobe.detect_inference_options(
        env={},
        which_fn=lambda c: "/usr/bin/ollama" if c == "ollama" else None,
        probe_ports=False,
        gpu_info={"vendor": "amd", "name": "Radeon RX 7900", "vram_mb": 20480},
        ram_gb=32.0,
        byok_path=tmp_path / "byok.json",
    )
    assert opt_gpu["recommended"] == "local_gpu"

    opt_cpu = oobe.detect_inference_options(
        env={},
        which_fn=lambda _c: None,
        probe_ports=False,
        gpu_info={"vendor": "none", "name": "CPU Only", "vram_mb": 0},
        ram_gb=16.0,
        byok_path=tmp_path / "byok.json",
    )
    assert opt_cpu["recommended"] in ("local_cpu", "byok")

    cfg_dir = tmp_path / ".config" / "awnix"
    ok_byok, _msg = oobe.save_byok_config("openrouter", "sk-or-test-key", cfg_dir=cfg_dir)
    assert ok_byok is True
    byok_json_p = cfg_dir / "byok.json"
    byok_env_p = cfg_dir / "byok.env"
    assert byok_json_p.is_file() and byok_env_p.is_file()
    assert (byok_json_p.stat().st_mode & 0o777) == 0o600
    assert (byok_env_p.stat().st_mode & 0o777) == 0o600


def test_fleet_checkin_zero_404_stranger_standalone(tmp_path: Path, monkeypatch):
    fc = _load_mod("awnix_fleet_checkin_stranger_test", FLEET_CHECKIN)
    monkeypatch.delenv("AITHER_API_TOKEN", raising=False)
    monkeypatch.delenv("AITHER_PACK_API_BASE", raising=False)
    packs_res, skills_res = fc.sync_tenant_packs_and_skills(tmp_path, {}, dry_run=True)
    assert packs_res["status"] == "skipped_local_standalone"
    assert skills_res["status"] == "skipped_local_standalone"
    assert packs_res["mode"] == "standalone"
    assert packs_res["in_sync"] is True
    assert "http_404" not in json.dumps({"packs": packs_res, "skills": skills_res})


def test_hearth_telemetry_clean_stranger_only_this_pc(tmp_path: Path, monkeypatch):
    tel = _load_mod("awnix_hearth_telemetry_stranger_test", TELEMETRY_PY)
    tel.clear_telemetry_cache()
    monkeypatch.setattr(tel, "_read_tailscale_status", lambda: {"_available": False, "BackendState": "Unavailable"})

    snap = tel.collect_hearth_telemetry(models_dir=tmp_path / "empty-models", force=True, home=tmp_path)
    assert len(snap["devices"]) == 1
    assert snap["devices"][0]["name"] == "This PC"
    assert snap["devices"][0]["self"] is True
    assert snap["mesh"]["total_peers"] == 0
    dumped = json.dumps(snap)
    for personal in ("garg-jason", "DGX Spark", "5090 WSL", "PC 5090", "Garg Desktop", "OptiPlex"):
        assert personal not in dumped

    # Optional user-local ~/.config/awnix/fleet-peers.json is honored cleanly
    (tmp_path / ".config" / "awnix").mkdir(parents=True)
    (tmp_path / ".config" / "awnix" / "fleet-peers.json").write_text(
        json.dumps({"peers": [{"id": "studio-box", "name": "Studio Box", "ip": "100.64.0.9", "kind": "desktop"}]}),
        encoding="utf-8",
    )
    snap2 = tel.collect_hearth_telemetry(models_dir=tmp_path / "empty-models", force=True, home=tmp_path)
    assert any(d["name"] == "Studio Box" and d["online"] is False for d in snap2["devices"])

    assert "Connect another device via AitherMesh" in HEARTH_JS.read_text(encoding="utf-8")


def test_awnix_record_non_nvidia_vaapi_and_software_codec_portability():
    rec = _load_mod("awnix_record_stranger_test", RECORD_BIN)

    # 1. NVIDIA host -> NVENC first
    p_nv = rec.select_wf_codec_plan({"h264_nvenc", "libx264"}, has_nvidia=True, has_vaapi=False)
    assert p_nv[0]["video_codec"] == "h264_nvenc"

    # 2. Non-NVIDIA AMD/Intel host -> VA-API with /dev/dri/renderD128 first, then software
    p_va = rec.select_wf_codec_plan(
        {"h264_vaapi", "libx264", "libvpx"},
        has_nvidia=False,
        has_vaapi=True,
        vaapi_device="/dev/dri/renderD128",
    )
    assert p_va[0]["video_codec"] == "h264_vaapi"
    assert p_va[0].get("device") == "/dev/dri/renderD128"
    assert any(c["video_codec"] == "libx264" for c in p_va)

    # 3. Pure software host (no NVENC, no VA-API) -> libx264 / libopenh264 / libvpx cascade
    p_sw = rec.select_wf_codec_plan({"libopenh264", "libvpx"}, has_nvidia=False, has_vaapi=False)
    codecs = [c["video_codec"] for c in p_sw]
    assert "libopenh264" in codecs and "libvpx" in codecs


def test_bootc_containerfile_bakes_webkit_and_oomd_hardening_and_public_hygiene():
    # Public repo leakage & hygiene audit across all Rung 2 edited files
    banned = (
        "/home/wzns",
        "/run/user/1000",
        "Aether",
        "EventSequenceState.CLAIMED",
        "garg-jason",
        "DESKTOP-EG38V5F",
        "rtx5070-awnix0",
        "Aitherium/AitherOS.git",
    )
    oobe_web_files = (
        LINUX_DIR / "oobe-web" / "index.html",
        LINUX_DIR / "oobe-web" / "oobe.css",
        LINUX_DIR / "oobe-web" / "oobe.js",
        LINUX_DIR / "awnix-oobe.desktop",
    )
    for p in (AITHER_DESKTOP, SHELL_MODE, CONTROL_CENTER, OOBE_BIN, TELEMETRY_PY, FLEET_CHECKIN, RECORD_BIN, HEARTH_JS, *oobe_web_files):
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF in {p}"
        txt = raw.decode("utf-8")
        for pat in banned:
            assert pat not in txt, f"Disallowed token {pat!r} in {p}"

    # Verify bootc Containerfile.awnix-hypr when sibling AitherOS repo is present locally
    bootc_dir = Path.home() / "dev" / "AitherOS" / ".DEPLOYMENT" / "standalone" / "bootc"
    cf = bootc_dir / "Containerfile.awnix-hypr"
    if cf.is_file():
        cf_txt = cf.read_text(encoding="utf-8")
        assert "webkitgtk6.0" in cf_txt
        assert "systemd-oomd.service" in cf_txt
        for expected_dropin in (
            "10-awnix-responsive.conf",
            "10-awnix-oomd.conf",
            "10-awnix-memfloor.conf",
            "10-awnix-compositor-protect.conf",
            "10-awnix-oom-defaults.conf",
            "10-awnix-nocore-storm.conf",
            "99-awnix-mem-responsiveness.conf",
            "app.slice.d/10-awnix-oomd.conf",
            "background.slice.d/10-awnix-oomd.conf",
            "app-antigravity-.scope.d/10-awnix-protect.conf",
            "app-org.chromium.Chromium-.scope.d/10-awnix-protect.conf",
        ):
            assert expected_dropin in cf_txt, f"Missing {expected_dropin} in Containerfile.awnix-hypr"
        assert "zram-size = min(ram, 24576)" in cf_txt, "zram0 must scale up to 24G instead of 8G cap"
        oomd_resp = bootc_dir / "desktop-hypr" / "systemd" / "oomd.conf.d" / "10-awnix-responsive.conf"
        assert oomd_resp.is_file()
        oomd_txt = oomd_resp.read_text(encoding="utf-8")
        assert "SwapUsedLimit=95%" in oomd_txt
        assert "DefaultMemoryPressureLimit=75%" in oomd_txt
        sysctl_mem = bootc_dir / "desktop-hypr" / "sysctl" / "99-awnix-mem-responsiveness.conf"
        assert sysctl_mem.is_file()
        assert "vm.swappiness = 60" in sysctl_mem.read_text(encoding="utf-8")
