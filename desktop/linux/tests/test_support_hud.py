"""Unit tests for awnix-support-hud, Control Center Live Support wiring, and Palette Quick Controls."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
HUD_BIN = LINUX_DIR / "awnix-support-hud"
HUD_SERVICE = LINUX_DIR / "awnix-support-hud.service"
CC_BIN = LINUX_DIR / "awnix-control-center"
PALETTE_BIN = LINUX_DIR / "awnix-palette"


def _load_module(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_countdown_formatting():
    mod = _load_module("awnix_support_hud_mod", HUD_BIN)
    assert mod.format_countdown(862) == "14:22"
    assert mod.format_countdown(862.9) == "14:22"
    assert mod.format_countdown(5) == "00:05"
    assert mod.format_countdown(0) == "00:00"
    assert mod.format_countdown(-42) == "00:00"
    assert mod.format_countdown(3665) == "1:01:05"
    assert mod.format_countdown(None) == "--:--"


def test_state_parsing_absent_inactive_view_control_and_expired(tmp_path: Path):
    mod = _load_module("awnix_support_hud_mod", HUD_BIN)

    missing = tmp_path / "support-assist-active.json"
    st_missing = mod.load_support_state(missing, now=1_700_000_000.0)
    assert st_missing["exists"] is False
    assert st_missing["active"] is False
    assert st_missing["visible"] is False

    # Malformed JSON fails closed
    missing.write_text("{broken json", encoding="utf-8")
    st_bad = mod.load_support_state(missing, now=1_700_000_000.0)
    assert st_bad["active"] is False
    assert st_bad["visible"] is False

    # active=False stays hidden
    missing.write_text(json.dumps({"active": False, "role": "view", "expires_at": 1_700_000_900}), encoding="utf-8")
    st_off = mod.load_support_state(missing, now=1_700_000_000.0)
    assert st_off["active"] is False
    assert st_off["visible"] is False

    # Active VIEW-ONLY session with Unix epoch expires_at
    missing.write_text(
        json.dumps(
            {
                "active": True,
                "grant_id": "grt_01",
                "tenant": "tnt_garg",
                "role": "view",
                "input_allowed": False,
                "recipient": "david@aitherium.com",
                "issue": "Check printer bridge",
                "expires_at": 1_700_000_862,
                "host_ip": "100.64.0.9",
            }
        ),
        encoding="utf-8",
    )
    st_view = mod.load_support_state(missing, now=1_700_000_000.0)
    assert st_view["active"] is True
    assert st_view["visible"] is True
    assert st_view["role"] == "view"
    assert st_view["input_allowed"] is False
    assert st_view["is_control"] is False
    assert st_view["mode_label"] == "VIEW-ONLY"
    assert st_view["countdown"] == "14:22"
    assert st_view["recipient"] == "david@aitherium.com"
    assert st_view["grant_id"] == "grt_01"
    assert st_view["host_ip"] == "100.64.0.9"

    # Active CONTROL session with ISO-8601 UTC expires_at
    missing.write_text(
        json.dumps(
            {
                "active": True,
                "grant_id": "grt_02",
                "tenant": "tnt_garg",
                "role": "control",
                "input_allowed": True,
                "recipient": "david@aitherium.com",
                "issue": "Install driver",
                "expires_at": "2026-12-16T09:15:00Z",
                "host_ip": "100.64.0.9",
            }
        ),
        encoding="utf-8",
    )
    now_iso = mod.parse_expires_at("2026-12-16T09:05:30Z")
    assert now_iso is not None
    st_ctrl = mod.load_support_state(missing, now=now_iso)
    assert st_ctrl["active"] is True
    assert st_ctrl["visible"] is True
    assert st_ctrl["role"] == "control"
    assert st_ctrl["input_allowed"] is True
    assert st_ctrl["is_control"] is True
    assert st_ctrl["mode_label"] == "CONTROL"
    assert st_ctrl["countdown"] == "09:30"

    # Expired session fails closed even if active=True
    after_exp = mod.parse_expires_at("2026-12-16T09:15:01Z")
    assert after_exp is not None
    st_exp = mod.load_support_state(missing, now=after_exp)
    assert st_exp["active"] is False
    assert st_exp["visible"] is False
    assert st_exp["expired"] is True
    assert st_exp["countdown"] == "00:00"


def test_gargbot_vs_darkglass_theme_tokens_and_css(tmp_path: Path):
    mod = _load_module("awnix_support_hud_mod", HUD_BIN)

    # 1. Default DarkGlass home
    dg_home = tmp_path / "darkglass-home"
    dg_home.mkdir()
    dg_theme = mod.resolve_theme_tokens(home=dg_home)
    assert dg_theme["theme_id"] == "darkglass"
    assert dg_theme["brand_name"] == "AitherOS"
    assert dg_theme["accent"] == "#00E5FF"
    assert dg_theme["glyph"] == "◈"
    assert dg_theme["is_custom_tenant"] is False

    # Custom DarkGlass live theme accent
    theme_dir = dg_home / ".config" / "awnix" / "theme"
    theme_dir.mkdir(parents=True)
    (theme_dir / "darkglass-live.json").write_text(json.dumps({"accent": "#38BDF8", "bg_deep": "#05070A"}), encoding="utf-8")
    dg_custom = mod.resolve_theme_tokens(home=dg_home)
    assert dg_custom["accent"] == "#38BDF8"
    assert dg_custom["bg_deep"] == "#05070A"

    # 2. Custom tenant via local desktop/workspace config
    tenant_home = tmp_path / "acme-home"
    (tenant_home / ".aither").mkdir(parents=True)
    (tenant_home / ".aither" / "workspace.json").write_text(
        json.dumps({"tenant_id": "tnt_acme", "slug": "acme", "brand": "AcmeBot", "accent": "#F4B740"}),
        encoding="utf-8",
    )
    tenant_theme = mod.resolve_theme_tokens(home=tenant_home)
    assert tenant_theme["theme_id"] == "acme"
    assert tenant_theme["tenant"] == "tnt_acme"
    assert tenant_theme["brand_name"] == "AcmeBot"
    assert tenant_theme["accent"] == "#F4B740"
    assert tenant_theme["glyph"] == "◈"
    assert tenant_theme["is_custom_tenant"] is True

    # 3. Custom session tenant overrides AitherOS host theme for the HUD pill
    sess_custom = mod.resolve_theme_tokens(home=dg_home, session_tenant="tnt_acme")
    assert sess_custom["accent"] == "#F4B740"
    assert sess_custom["brand_name"] == "Acme"
    assert sess_custom["is_custom_tenant"] is True

    # 4. Pill text & CSS border styling for VIEW-ONLY vs CONTROL
    view_state = mod.parse_support_state(
        {"active": True, "tenant": "tnt_acme", "role": "view", "input_allowed": False, "expires_at": 1_700_000_862},
        now=1_700_000_000.0,
    )
    assert mod.format_pill_text(view_state, sess_custom) == "◈ Acme Live Support · 14:22 left · VIEW-ONLY"

    css_text = mod.build_hud_css(sess_custom).decode("utf-8")
    assert "#F4B740" in css_text
    assert ".sh-pill.control-active" in css_text
    assert "#F97316" in css_text
    assert "#EF4444" in css_text


def test_headless_cli_flags_status_once_and_test_render(tmp_path: Path):
    state_file = tmp_path / "support-assist-active.json"
    state_file.write_text(
        json.dumps(
            {
                "active": True,
                "grant_id": "grt_cli_1",
                "tenant": "tnt_garg",
                "role": "control",
                "input_allowed": True,
                "recipient": "david@aitherium.com",
                "issue": "Verify HUD",
                "expires_at": 4_102_444_800,
                "host_ip": "100.64.0.10",
            }
        ),
        encoding="utf-8",
    )

    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    for flag, expected_mode in (("--status", "status"), ("--once", "once"), ("--test-render", "test-render")):
        proc = subprocess.run(
            [sys.executable, str(HUD_BIN), flag, "--state-file", str(state_file), "--home", str(tmp_path)],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr
        payload = json.loads(proc.stdout)
        assert payload["mode"] == expected_mode
        assert payload["visible"] is True
        assert payload["active"] is True
        assert payload["theme"]["accent"] == "#F4B740"
        assert payload["theme"]["brand_name"] == "Garg"
        assert "control-active" in payload["css_classes"]
        assert payload["border_color"] == "#F97316"
        assert payload["layer_shell"]["keyboard_mode"] == "NONE"
        assert payload["layer_shell"]["layer"] == "OVERLAY"
        assert payload["layer_shell"]["anchor"] == "TOP"
        assert payload["layer_shell"]["exclusive_zone"] == 0
        assert payload["end_command"][-1:] == ["assist-end"]
        assert "awnix-remote" in payload["end_command"][0]
        assert payload["full_pill_preview"].endswith("CONTROL [End]")


def test_end_support_session_invokes_adk_assist_end():
    mod = _load_module("awnix_support_hud_mod", HUD_BIN)
    fake_proc = subprocess.CompletedProcess(args=[], returncode=0, stdout="ended\n", stderr="")
    with mock.patch.object(subprocess, "run", return_value=fake_proc) as m_run:
        rc, out = mod.end_support_session(remote_bin="/usr/local/bin/awnix-remote")
    assert rc == 0
    assert out == "ended"
    m_run.assert_called_once()
    assert m_run.call_args[0][0] == ["/usr/local/bin/awnix-remote", "assist-end"]


def test_support_hud_systemd_unit_is_clean_and_portable():
    unit = HUD_SERVICE.read_text(encoding="utf-8")
    assert "ExecStart=%h/.local/bin/awnix-support-hud --daemon" in unit
    assert "KillMode=process" in unit
    assert "Restart=always" in unit
    assert "/home/wzns" not in unit

    hud_src = HUD_BIN.read_text(encoding="utf-8")
    assert 'app.connect("activate", _on_activate)' in hud_src
    assert "ls.KeyboardMode.NONE" in hud_src
    assert "ls.Layer.OVERLAY" in hud_src


def test_control_center_support_state_and_buttons_wired(tmp_path: Path):
    cc_mod = _load_module("awnix_control_center_support_mod", CC_BIN)
    sf = tmp_path / "support-assist-active.json"
    assert cc_mod.read_live_support_state(state_file=sf, now=1_700_000_000.0)["active"] is False

    sf.write_text(
        json.dumps(
            {
                "active": True,
                "grant_id": "grt_cc_1",
                "tenant": "tnt_garg",
                "role": "view",
                "input_allowed": False,
                "recipient": "david@aitherium.com",
                "issue": "Fleet assist",
                "expires_at": 1_700_000_900,
                "host_ip": "100.64.0.3",
            }
        ),
        encoding="utf-8",
    )
    st = cc_mod.read_live_support_state(state_file=sf, now=1_700_000_000.0)
    assert st["active"] is True
    assert st["countdown"] == "15:00"
    assert st["mode_label"] == "VIEW-ONLY"

    cc_src = CC_BIN.read_text(encoding="utf-8")
    assert 'Gtk.Button(label="Support")' in cc_src
    assert '"assist-request", "--ttl", "15m"' in cc_src
    assert 'Gtk.Button(label="End Support")' in cc_src
    assert '"assist-end"' in cc_src


def test_palette_quick_controls_wire_live_support_and_discoverability():
    pal_mod = _load_module("awnix_palette_support_mod", PALETTE_BIN)
    by_id = {item["id"]: item for item in pal_mod.QUICK_CONTROLS}

    assert "ctrl-live-support" in by_id
    assert by_id["ctrl-live-support"]["title"] == "AitherOS — Request 15-Min Live Support Assist"
    assert by_id["ctrl-live-support"]["cmd"] == "~/.local/bin/awnix-remote assist-request --ttl 15m"

    assert "ctrl-end-support" in by_id
    assert by_id["ctrl-end-support"]["title"] == "End Active Live Support Session"
    assert by_id["ctrl-end-support"]["cmd"] == "~/.local/bin/awnix-remote assist-end"

    results = pal_mod.headless_search("live support")
    found_ids = {r["id"] for r in results}
    assert {"ctrl-live-support", "ctrl-end-support"}.issubset(found_ids)
