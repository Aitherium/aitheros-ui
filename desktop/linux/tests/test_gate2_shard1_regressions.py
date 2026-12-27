"""Gate 2 Shard 1 regression tests for reproduced Linux Zen Mode, clamping, branding, and concurrency bugs."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent


def _load_script(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(
    ("label", "mon", "expected_logical_w"),
    [
        ("800x520", {"name": "eDP-1", "width": 800, "height": 520, "scale": 1.0, "transform": 0, "focused": True}, 800),
        ("rotated_1080p", {"name": "DP-1", "width": 1920, "height": 1080, "scale": 1.0, "transform": 1, "focused": True}, 1080),
        ("1366x768", {"name": "eDP-1", "width": 1366, "height": 768, "scale": 1.0, "transform": 0, "focused": True}, 1366),
        ("1920x1080@1.25", {"name": "eDP-1", "width": 1920, "height": 1080, "scale": 1.25, "transform": 0, "focused": True}, 1536),
    ],
)
def test_mmo_hotbar_bar_layout_never_overflows_display_width(
    label: str,
    mon: Dict[str, Any],
    expected_logical_w: int,
) -> None:
    hb = _load_script("awnix_mmo_hotbar_reg_layout", "awnix-mmo-hotbar")
    bw = hb._monitor_logical_width(mon)
    assert bw <= expected_logical_w, f"{label}: bar width {bw} exceeds logical display width {expected_logical_w}"
    lay = hb._compute_bar_layout(bw)
    right_end = lay["RIGHT_WING_X"] + lay["RIGHT_WING_W"]
    assert right_end <= expected_logical_w, (
        f"{label}: right wing end {right_end} overflows logical display width {expected_logical_w} ({lay})"
    )


def test_mmo_hotbar_focus_existing_window_respects_left_and_right_reserves(monkeypatch: pytest.MonkeyPatch) -> None:
    hb = _load_script("awnix_mmo_hotbar_reg_focus", "awnix-mmo-hotbar")
    mon = {
        "name": "eDP-1",
        "width": 800,
        "height": 520,
        "x": 0,
        "y": 0,
        "scale": 1.0,
        "transform": 0,
        "focused": True,
        "reserved": [248, 32, 0, 56],
    }
    clients = [
        {
            "address": "0xroot",
            "class": "chrome-127.0.0.1__-Default",
            "title": "AitherOS — Command Center",
            "workspace": {"id": 1, "name": "1"},
            "at": [10, 40],
            "size": [780, 450],
            "floating": True,
        }
    ]
    calls: List[tuple] = []

    def fake_hyprctl(*args: str) -> str:
        calls.append(args)
        if args == ("clients", "-j"):
            return json.dumps(clients)
        if args == ("activeworkspace", "-j"):
            return json.dumps({"id": 1, "name": "1"})
        if args == ("monitors", "-j"):
            return json.dumps([mon])
        return ""

    monkeypatch.setattr(hb, "_hyprctl", fake_hyprctl)
    monkeypatch.setattr(hb, "_is_tile_layout_mode", lambda: False)
    assert hb._focus_existing_window("command center") is True
    batch = [c[1] for c in calls if c[0] == "--batch"][0]
    assert "movewindowpixel exact 10 " not in batch, f"Window placed under 248px left rail: {batch}"


def test_layout_mode_work_area_never_exceeds_monitor_on_compact_with_left_rail(monkeypatch: pytest.MonkeyPatch) -> None:
    lm = _load_script("awnix_layout_mode_reg_wa", "awnix-layout-mode")
    mon = {
        "name": "eDP-1",
        "width": 800,
        "height": 520,
        "x": 0,
        "y": 0,
        "scale": 1.0,
        "transform": 0,
        "focused": True,
        "reserved": [248, 32, 0, 56],
    }
    monkeypatch.setattr(lm, "hypr_json", lambda args: [mon] if args == ["monitors"] else None)
    wx, wy, ww, wh = lm._work_area(zen=False)
    assert wx + ww <= 800, f"Work area right edge {wx + ww} overflows 800px monitor"
    assert wy + wh <= 520, f"Work area bottom edge {wy + wh} overflows 520px monitor"


def test_open_app_calc_geometry_handles_malformed_dict_monitors_and_tight_reserves(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True)
    home = tmp_path / "home"
    (home / ".config" / "awnix").mkdir(parents=True)
    (home / ".config" / "awnix" / "desktop.json").write_text(json.dumps({"top_bar_mode": "single"}), encoding="utf-8")

    hypr = fake_bin / "hyprctl"
    env = {**os.environ, "HOME": str(home), "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}"}

    # 1. Malformed non-list JSON from `hyprctl monitors -j` must not crash --calc-geometry
    hypr.write_text("#!/usr/bin/env python3\nprint('{\"error\": \"none\"}')\n", encoding="utf-8")
    hypr.chmod(0o755)
    r_bad = subprocess.run(["bash", str(LINUX_DIR / "awnix-open-app"), "--calc-geometry"], env=env, capture_output=True, text=True)
    assert r_bad.returncode == 0, f"--calc-geometry crashed on dict monitors output: {r_bad.stderr}"

    # 2. 800x520 with both rails reserved [248, 32, 416, 56] must not overflow mon_w - right_r (384)
    mon = [{"name": "eDP-1", "width": 800, "height": 520, "x": 0, "y": 0, "scale": 1.0, "transform": 0, "focused": True, "reserved": [248, 32, 416, 56]}]
    hypr.write_text(f"#!/usr/bin/env python3\nimport json\nprint({json.dumps(mon)!r})\n", encoding="utf-8")
    hypr.chmod(0o755)
    r_tight = subprocess.run(["bash", str(LINUX_DIR / "awnix-open-app"), "--calc-geometry"], env=env, capture_output=True, text=True, check=True)
    g = json.loads(r_tight.stdout)
    assert g["wx"] + g["ww"] <= 800 - 416, f"Work area overlaps right reserved rail: {g}"


def test_partial_garg_workspace_json_brand_and_mc_hex_validation(tmp_path: Path) -> None:
    ad = _load_script("aither_desktop_reg_ws", "aither-desktop")
    sm = _load_script("awnix_shell_mode_reg_ws", "awnix-shell-mode")
    mc = _load_script("awnix_mc_reg_ws", "awnix-mission-control-server")

    home = tmp_path / "home"
    (home / ".aither").mkdir(parents=True)
    (home / ".config" / "awnix").mkdir(parents=True)
    cfg_p = home / ".config" / "awnix" / "desktop.json"

    # Declarative tenant registry + partial workspace.json with invalid hex accent
    (home / ".aither" / "tenants.json").write_text(
        json.dumps({"tenants": {"acme": {"brand": "AcmeBot", "accent": "#f4b740", "tenant_id": "tnt_acme"}}}),
        encoding="utf-8",
    )
    (home / ".aither" / "workspace.json").write_text(
        json.dumps({"slug": "acme", "tenant_id": "tnt_acme", "accent": "not-hex"}),
        encoding="utf-8",
    )

    r_ad = ad.load_workspace_record(home=home, cfg_path=cfg_p)
    r_sm = sm.load_workspace_record(home=home, cfg_path=cfg_p)
    r_mc = mc._load_workspace_record(home=home, cfg_path=cfg_p)
    pill = sm.workspace_pill_payload(home=home, cfg_path=cfg_p)

    for label, rec in (("aither-desktop", r_ad), ("awnix-shell-mode", r_sm), ("mission-control", r_mc)):
        assert rec["brand"] in ("AcmeBot", "Acme"), f"{label} misbranded partial workspace as {rec['brand']!r}"
        assert rec["accent"].startswith("#") and len(rec["accent"]) == 7, (
            f"{label} accepted invalid hex accent {rec['accent']!r}"
        )
    assert "AcmeBot" in pill["text"], f"workspace-pill rendered {pill['text']!r} for tnt_acme"


def test_concurrent_workspace_switch_and_zen_layout_preserve_both(tmp_path: Path) -> None:
    ad = _load_script("aither_desktop_reg_conc", "aither-desktop")
    cfg_p = tmp_path / ".config" / "awnix" / "desktop.json"
    wb_dir = tmp_path / ".config" / "waybar"
    th_dir = tmp_path / ".config" / "awnix" / "theme"
    cfg_p.parent.mkdir(parents=True)

    for _ in range(35):
        cfg_p.write_text(
            json.dumps({"schema": 1, "layout_mode": "command", "top_bar_mode": "single", "brand": "Aitherium"}),
            encoding="utf-8",
        )
        barrier = threading.Barrier(2)

        def w_ws():
            barrier.wait()
            ad.save_workspace_record("GargBot", home=tmp_path, cfg_path=cfg_p)

        def w_zen():
            barrier.wait()
            ad.apply_layout_command("zen", cfg_path=cfg_p, waybar_dir=wb_dir, theme_dir=th_dir, src_dir=LINUX_DIR, live=False)

        t1 = threading.Thread(target=w_ws)
        t2 = threading.Thread(target=w_zen)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        final = json.loads(cfg_p.read_text(encoding="utf-8"))
        assert final.get("layout_mode") == "zen", f"Concurrent workspace switch clobbered layout_mode='zen': {final}"
        assert final.get("brand") == "GargBot", f"Concurrent layout switch clobbered brand='GargBot': {final}"
