"""Black-box v1.0 acceptance tests covering R1-R4 across aitheros-ui Linux & shared surfaces."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import List

import pytest
import yaml

LINUX_DIR = Path(__file__).resolve().parent.parent
UI_ROOT = LINUX_DIR.parent.parent
SURFACES_DIR = UI_ROOT / "packages" / "awkit-shell" / "surfaces"
WINDOWS_DIR = UI_ROOT / "desktop" / "windows"
DESK_ROOT = Path("/var/mnt/d/desk")
RINGS_YAML = Path("/var/mnt/c/AitherOS-Fresh/AitherOS/config/rings.yaml")

FORBIDDEN_BRAND = "Ae" + "ther"
FEDORA_GLYPH = "\uf30a"
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".ico", ".pyc", ".pyo", ".bin", ".gif"}


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _strip_jsonc_comments(text: str) -> str:
    out: List[str] = []
    i = 0
    n = len(text)
    in_str = False
    escape = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Acceptance Bot",
        "GIT_AUTHOR_EMAIL": "qa@aitherium.com",
        "GIT_COMMITTER_NAME": "Acceptance Bot",
        "GIT_COMMITTER_EMAIL": "qa@aitherium.com",
    }
    proc = subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env)
    return proc.stdout.strip()


# ── R1: Zen Mode, Screen-Bounds Clamping, Cursor No-Warp & "Aither" Click ──────


@pytest.mark.parametrize(
    "phys_w,phys_h,scale,reserved_top,max_logical_w,max_logical_h",
    [
        (1920, 1080, 1.25, 56, 1536, 864),
        (1366, 768, 1.0, 32, 1366, 768),
    ],
)
def test_r1_open_app_clamps_window_size_on_compact_and_scaled_displays(
    tmp_path: Path,
    phys_w: int,
    phys_h: int,
    scale: float,
    reserved_top: int,
    max_logical_w: int,
    max_logical_h: int,
):
    """awnix-open-app must never spawn Chromium with hardcoded 1320x860 overflowing compact/scaled displays."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    args_log = tmp_path / "chromium_args.txt"
    hypr_log = tmp_path / "hypr_calls.txt"

    monitors_json = json.dumps(
        [
            {
                "name": "eDP-1",
                "width": phys_w,
                "height": phys_h,
                "scale": scale,
                "x": 0,
                "y": 0,
                "reserved": [0, reserved_top, 0, 0],
                "focused": True,
            }
        ]
    )

    fake_hyprctl = fake_bin / "hyprctl"
    fake_hyprctl.write_text(
        f"""#!/usr/bin/env python3
import sys
from pathlib import Path
Path({str(hypr_log)!r}).open("a", encoding="utf-8").write(" ".join(sys.argv[1:]) + "\\n")
args = sys.argv[1:]
if args[:2] == ["monitors", "-j"]:
    print({monitors_json!r})
elif args[:2] == ["clients", "-j"]:
    print("[]")
elif args[:2] == ["activeworkspace", "-j"]:
    print('{{"id": 1, "name": "1"}}')
else:
    print("ok")
""",
        encoding="utf-8",
    )
    fake_hyprctl.chmod(0o755)

    fake_chromium = fake_bin / "chromium-browser"
    fake_chromium.write_text(
        f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path
Path({str(args_log)!r}).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")
""",
        encoding="utf-8",
    )
    fake_chromium.chmod(0o755)

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "awnix" / "desktop.json").write_text(
        json.dumps({"top_bar_mode": "single" if reserved_top <= 32 else "dual", "layout_mode": "command"}),
        encoding="utf-8",
    )

    env = {
        **os.environ,
        "HOME": str(fake_home),
        "PATH": f"{fake_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
    }
    proc = subprocess.run(
        ["bash", str(LINUX_DIR / "awnix-open-app"), "https://garg.aitherium.com/studio"],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"awnix-open-app failed: {proc.stderr}"

    # awnix-open-app spawns chromium-browser asynchronously in the background (&)
    for _ in range(30):
        if args_log.is_file() and args_log.stat().st_size > 0:
            break
        time.sleep(0.05)

    assert args_log.is_file(), "chromium-browser was not invoked"
    spawned_args = json.loads(args_log.read_text(encoding="utf-8"))
    ws_flags = [a for a in spawned_args if a.startswith("--window-size=")]
    assert ws_flags, f"Missing --window-size flag in {spawned_args}"
    w_str, h_str = ws_flags[0].split("=", 1)[1].split(",", 1)
    w, h = int(w_str), int(h_str)
    assert 300 <= w <= max_logical_w - 24, f"Width {w} exceeds logical work area {max_logical_w}"
    assert 240 <= h <= max_logical_h - reserved_top - 24, (
        f"Height {h} overflows bottom edge on {max_logical_w}x{max_logical_h} (reserved_top={reserved_top})"
    )


def test_r1_layout_mode_cascade_never_clips_off_bottom_on_compact_displays(monkeypatch: pytest.MonkeyPatch):
    """awnix-layout-mode window stacking/cascade clamps positions inside logical work area on compact screens."""
    mod = _load("awnix_layout_mode_acc", LINUX_DIR / "awnix-layout-mode")
    assert hasattr(mod, "_clamp_stacked_positions"), "awnix-layout-mode must expose _clamp_stacked_positions"

    for mon_w, mon_h, top_res in ((1366, 768, 32), (1536, 864, 56)):
        wx, wy, ww, wh = 0, top_res, mon_w, mon_h - top_res
        dispatched: List[List[str]] = []

        fake_clients = [
            {"address": "0xaa1", "at": [40, 400], "size": [720, 520]},
        ]
        monkeypatch.setattr(mod, "hypr_json", lambda args: fake_clients if args == ["clients"] else [])
        monkeypatch.setattr(mod, "hypr_batch", lambda cmds: dispatched.append(list(cmds)))
        monkeypatch.setattr(mod.time, "sleep", lambda _s: None)

        mod._clamp_stacked_positions({"0xaa1": (40, 400)}, wx, wy, ww, wh)
        assert dispatched, f"Expected hypr_batch clamp fixup for overflowing window on {mon_w}x{mon_h}"
        flat = " ".join(dispatched[0])
        m = re.search(r"movewindowpixel exact (-?\d+) (-?\d+),address:0xaa1", flat)
        assert m, f"Expected movewindowpixel exact fixup, got {flat}"
        cx, cy = int(m.group(1)), int(m.group(2))
        assert cx >= wx and cx + 720 <= wx + ww
        assert cy >= wy and cy + 520 <= wy + wh, (
            f"Clamped y={cy} with h=520 still clips off bottom of {wx, wy, ww, wh}"
        )


def test_r1_shell_mode_popouts_clamp_to_work_area_and_scroll():
    """awnix-shell-mode compute_popup_bounds() clamps HUD/user-hub/workspace popouts cleanly and uses ScrolledWindow."""
    shell_mod = _load("awnix_shell_bounds_acc", LINUX_DIR / "awnix-shell-mode")
    assert hasattr(shell_mod, "compute_popup_bounds"), "awnix-shell-mode must expose compute_popup_bounds"

    for mon_w, mon_h, top_res in ((1366, 768, 32), (1536, 864, 56), (800, 520, 32)):
        pw, ph = shell_mod.compute_popup_bounds(380, 900, mon_w=mon_w, mon_h=mon_h, top_reserved=top_res, margin=24)
        assert 240 <= pw <= mon_w - 24
        assert 200 <= ph <= mon_h - top_res - 24, (
            f"Popup height {ph} clips bottom on {mon_w}x{mon_h} (top_reserved={top_res})"
        )

    src = (LINUX_DIR / "awnix-shell-mode").read_text(encoding="utf-8")
    for fn_name in ("_run_hud_drawer", "_run_user_hub_popup", "_run_workspace_menu_popup"):
        fn_match = re.search(rf"def {fn_name}\b[\s\S]*?(?=\ndef )", src)
        assert fn_match, f"Missing {fn_name} in awnix-shell-mode"
        body = fn_match.group(0)
        assert "compute_popup_bounds" in body, f"{fn_name} must call compute_popup_bounds()"
        assert "ScrolledWindow" in body, f"{fn_name} must wrap content in Gtk.ScrolledWindow"


def test_r1_gargbot_shell_compact_viewport_scrollable():
    """gargbot-shell.html must support compact <=600px viewports without clipping bottom controls."""
    for p in (SURFACES_DIR / "gargbot-shell.html", WINDOWS_DIR / "gargbot-shell.html"):
        html = p.read_text(encoding="utf-8")
        assert "overflow-y: auto" in html or "overflow-y:auto" in html, (
            f"{p} must allow vertical scrolling on compact viewports"
        )
        assert "max-height" in html or "min-height: 0" in html or "600px" in html, (
            f"{p} must clamp/adapt layout for compact heights <= 600px"
        )


def test_r1_waybar_zen_layout_aither_click_and_hypr_no_warps():
    """Verify Waybar custom/layout, aither-desktop Zen Mode, cursor { no_warps = true }, and Aither click target."""
    dual = json.loads(_strip_jsonc_comments((LINUX_DIR / "waybar.jsonc").read_text(encoding="utf-8")))
    uni = json.loads(_strip_jsonc_comments((LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8")))

    for name, cfg in (("waybar.jsonc", dual), ("waybar-unified.jsonc", uni)):
        assert "custom/layout" in cfg, f"{name} missing custom/layout"
        assert "aither-desktop toggle-layout" in str(cfg["custom/layout"].get("on-click", "")), (
            f"{name} custom/layout on-click must toggle layout"
        )
        exec_cmd = str(cfg["custom/layout"].get("exec", ""))
        assert "'minimal'" in exec_cmd and "'zen'" in exec_cmd, (
            f"{name} custom/layout exec must handle 'minimal' and 'zen'"
        )
        ws_click = str(cfg["custom/workspace"].get("on-click", ""))
        assert "toggle-layout" not in ws_click, (
            f"{name} custom/workspace must open Workspace Switcher, not toggle-layout"
        )

    # Hyprland cursor { no_warps = true } unshadowed by hypr-conf.d/*.conf
    user_conf = (LINUX_DIR / "awnix-user.conf").read_text(encoding="utf-8")
    active_user_lines = [ln for ln in user_conf.splitlines() if not ln.lstrip().startswith("#")]
    active_user_txt = "\n".join(active_user_lines)
    assert re.search(r"cursor\s*\{[^}]*\bno_warps\s*=\s*(true|1)\b", active_user_txt, re.DOTALL), (
        "awnix-user.conf must enforce cursor { no_warps = true }"
    )
    conf_d = LINUX_DIR / "hypr-conf.d"
    if conf_d.is_dir():
        for cf in sorted(conf_d.glob("*.conf")):
            active_cf = "\n".join(ln for ln in cf.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
            assert not re.search(r"\bno_warps\s*=\s*(false|0)\b", active_cf), (
                f"{cf.name} must not override no_warps back to false"
            )
            assert not re.search(r"\bcursor\s*\{", active_cf), (
                f"{cf.name} must not shadow cursor {{ no_warps = true }} from awnix-user.conf"
            )

    # "Aither" click target in MMO hotbar opens Mission Control (never cursor-warp-only)
    hotbar_mod = _load("awnix_hotbar_acc", LINUX_DIR / "awnix-mmo-hotbar")
    spirits_bank = hotbar_mod.DEFAULT_PAGES["spirits"]
    f1_aither = next((s for s in spirits_bank if s.get("label") == "Aither"), None)
    assert f1_aither is not None, "DEFAULT_PAGES['spirits'] missing Aither F1 slot"
    assert "awnix-mission-control" in f1_aither["cmd"]
    left_bridge = hotbar_mod.TASKBAR_BRIDGES[0]
    assert "awnix-mission-control" in left_bridge[3]
    assert "awnix-radial" in left_bridge[4]


# ── R2: Unbranded "Aitherium" Top-Bar Pill, Workspace Dropdown & Unified workspace.json ──


def test_r2_unbranded_aitherium_pill_and_obsidian_mark_no_fedora_glyph():
    """waybar-unified.jsonc uses obsidian mark (never Fedora glyph) and unbranded top-bar pill defaults to Aitherium."""
    dual_raw = (LINUX_DIR / "waybar.jsonc").read_text(encoding="utf-8")
    uni_raw = (LINUX_DIR / "waybar-unified.jsonc").read_text(encoding="utf-8")
    assert FEDORA_GLYPH not in dual_raw and FEDORA_GLYPH not in uni_raw, "Fedora glyph must be removed from Waybar configs"

    dual = json.loads(_strip_jsonc_comments(dual_raw))
    uni = json.loads(_strip_jsonc_comments(uni_raw))
    assert "◈" in str(uni["custom/menu"].get("format", "")), "waybar-unified custom/menu must render ◈"
    assert "workspace-pill" in str(uni["custom/workspace"].get("exec", ""))
    assert "workspace-menu" in str(uni["custom/workspace"].get("on-click", ""))
    assert "workspace-menu" in str(dual["custom/workspace"].get("on-click", ""))

    shell_mod = _load("awnix_shell_mode_acc", LINUX_DIR / "awnix-shell-mode")

    # 1. Clean unbranded HOME: top-bar pill renders standalone "On This PC", left-rail companion stays "Aither"
    with tempfile.TemporaryDirectory(prefix="awnix-ws-unbranded-") as td:
        unbranded_home = Path(td)
        (unbranded_home / ".aither").mkdir(parents=True)
        (unbranded_home / ".config" / "awnix").mkdir(parents=True)
        env = {**os.environ, "HOME": str(unbranded_home)}
        p1 = subprocess.run(
            [sys.executable, str(LINUX_DIR / "awnix-shell-mode"), "workspace-pill"],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert p1.returncode == 0, f"workspace-pill failed: {p1.stderr}"
        out1 = json.loads(p1.stdout.strip())
        assert out1["text"] == "◈ AitherOS ▾", f"Expected unified standalone pill text, got {out1}"
        assert out1.get("workspace") == "On This PC" and "On This PC (Standalone)" in out1.get("tooltip", ""), f"Expected standalone workspace metadata On This PC, got {out1}"
        assert out1.get("standalone") is True

        prof_unbranded = shell_mod.load_brand_profile(
            cfg_path=unbranded_home / ".config" / "awnix" / "desktop.json",
            home=unbranded_home,
        )
        assert prof_unbranded["name"] == "Aither"
        assert prof_unbranded["is_branded"] is False

    # 2. Branded tenant HOME (GargBot): top-bar pill & brand profile render "GargBot"
    with tempfile.TemporaryDirectory(prefix="awnix-ws-branded-") as td:
        branded_home = Path(td)
        (branded_home / ".aither").mkdir(parents=True)
        (branded_home / ".config" / "awnix").mkdir(parents=True)
        (branded_home / ".aither" / "workspace.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": "garg",
                    "name": "GargBot",
                    "brand": "GargBot",
                    "slug": "garg",
                    "tenant_id": "tnt_garg",
                    "portal_url": "https://garg.aitherium.com",
                    "api_base_url": "https://garg-api.aitherium.com",
                    "oidc_issuer": "https://idp.aitherium.com",
                    "accent": "#F4B740",
                }
            ),
            encoding="utf-8",
        )
        env_b = {**os.environ, "HOME": str(branded_home)}
        p2 = subprocess.run(
            [sys.executable, str(LINUX_DIR / "awnix-shell-mode"), "workspace-pill"],
            env=env_b,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert p2.returncode == 0, f"workspace-pill branded failed: {p2.stderr}"
        out2 = json.loads(p2.stdout.strip())
        assert "GargBot" in out2["text"], f"Expected branded pill to display GargBot, got {out2}"

        prof_branded = shell_mod.load_brand_profile(
            cfg_path=branded_home / ".config" / "awnix" / "desktop.json",
            home=branded_home,
        )
        assert prof_branded["name"] == "GargBot"
        assert prof_branded["is_branded"] is True


def test_r2_unified_workspace_json_schema_mirroring_and_zen_preservation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Unified ~/.aither/workspace.json includes oidc_issuer, mirrors legacy files, and never pollutes layout_mode."""
    shell_mod = _load("awnix_shell_mode_ws_acc", LINUX_DIR / "awnix-shell-mode")
    mc_mod = _load("awnix_mc_ws_acc", LINUX_DIR / "awnix-mission-control-server")

    home = tmp_path
    monkeypatch.setenv("HOME", str(home))
    aither_dir = home / ".aither"
    cfg_dir = home / ".config" / "awnix"
    aither_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    desktop_cfg = cfg_dir / "desktop.json"
    desktop_cfg.write_text(
        json.dumps({"schema": 1, "layout_mode": "zen", "top_bar_mode": "single", "brand": "Aitherium"}),
        encoding="utf-8",
    )

    ws_payload = {
        "id": "garg",
        "name": "GargBot",
        "brand": "GargBot",
        "brand_subtitle": "Garg Consulting",
        "slug": "garg",
        "tenant_id": "tnt_garg",
        "portal_url": "https://garg.aitherium.com",
        "api_base_url": "https://garg-api.aitherium.com",
        "oidc_issuer": "https://idp.garg.aitherium.com",
        "accent": "#F4B740",
        "theme": "gargbot",
        "layout_mode": "command",  # Must be stripped / never persisted in workspace.json
    }
    shell_mod.save_workspace_record(ws_payload, cfg_path=desktop_cfg, home=home)

    ws_disk = json.loads((aither_dir / "workspace.json").read_text(encoding="utf-8"))
    for key in ("portal_url", "api_base_url", "oidc_issuer", "brand", "tenant_id", "slug"):
        assert ws_disk.get(key) == ws_payload[key], f"workspace.json mismatch for {key}: {ws_disk}"
    assert str(ws_disk.get("accent", "")).upper() == "#F4B740"
    assert "layout_mode" not in ws_disk, "workspace.json must NOT store device-local layout_mode"
    assert "top_bar_mode" not in ws_disk, "workspace.json must NOT store device-local top_bar_mode"

    # Bidirectional mirror to active-workspace.json & desk-tenant.json
    active_ws = json.loads((aither_dir / "active-workspace.json").read_text(encoding="utf-8"))
    assert active_ws["name"] == "GargBot"
    assert active_ws["oidc_issuer"] == "https://idp.garg.aitherium.com"
    desk_tenant = json.loads((aither_dir / "desk-tenant.json").read_text(encoding="utf-8"))
    assert desk_tenant["tenant_id"] == "tnt_garg"
    assert desk_tenant["oidc_issuer"] == "https://idp.garg.aitherium.com"

    # desktop.json synced brand/accent/theme WITHOUT clobbering Zen Mode or top_bar_mode
    saved_desk = json.loads(desktop_cfg.read_text(encoding="utf-8"))
    assert saved_desk["layout_mode"] == "zen"
    assert saved_desk["top_bar_mode"] == "single"
    assert saved_desk["brand"] == "GargBot"

    # Mission Control server reads authoritative workspace.json (overriding stale active-workspace.json)
    (aither_dir / "active-workspace.json").write_text(json.dumps({"name": "Eusyra"}), encoding="utf-8")
    loaded_mc = mc_mod._load_workspace_record(home=home, cfg_path=desktop_cfg)
    assert loaded_mc["brand"] == "GargBot"
    assert loaded_mc["oidc_issuer"] == "https://idp.garg.aitherium.com"
    assert loaded_mc["portal_url"] == "https://garg.aitherium.com"

    # Mission Control _save_workspace_record round-trip back to platform Aitherium clears desk-tenant.json & keeps zen
    plat = mc_mod._save_workspace_record("Aitherium", home=home, cfg_path=desktop_cfg)
    assert plat["brand"] == "Aitherium"
    assert plat["slug"] == "aitherium"
    assert not (aither_dir / "desk-tenant.json").exists()
    assert json.loads(desktop_cfg.read_text(encoding="utf-8"))["layout_mode"] == "zen"


# ── R3: Native Aither Android App Feature & UI Parity ─────────────────────────


def test_r3_control_center_android_4domain_mesh_pair_lending_child_hearth(tmp_path: Path):
    """awnix-control-center preserves VALID_TABS while implementing 4-domain Android parity, Mesh target, Pair, Lending & Child/Hearth."""
    cc_mod = _load("awnix_cc_acc", LINUX_DIR / "awnix-control-center")

    # Backward compatibility with Waybar/CLI tabs + 4-domain Android MDM normalization
    for legacy_tab in ("wifi", "bluetooth", "audio", "display"):
        assert legacy_tab in cc_mod.VALID_TABS
        assert cc_mod.normalize_tab_or_domain(legacy_tab) == legacy_tab
    assert cc_mod.normalize_tab_or_domain("fleet") == "wifi"
    assert cc_mod.normalize_tab_or_domain("fairies") == "bluetooth"
    assert cc_mod.normalize_tab_or_domain("local-ai") == "audio"
    assert cc_mod.normalize_tab_or_domain("system") == "display"

    owner_home = tmp_path / "owner"
    owner_home.mkdir()

    # Mesh target persistence (~/.aither/mesh-target.json)
    for tgt in ("auto", "dgx-spark", "pc", "awnix0", "optiplex", "phone"):
        w_res = cc_mod.write_mesh_target(target=tgt, home=owner_home)
        assert w_res["ok"] is True
        assert cc_mod.read_mesh_target(home=owner_home)["target"] == tgt

    # KVHolder / worker lending persistence (~/.aither/worker-lending.json)
    lend_res = cc_mod.write_worker_lending(
        {"worker_on": True, "kv_lending": True, "only_charging": False, "only_wifi": True, "parallel": 3},
        home=owner_home,
    )
    assert lend_res["ok"] is True
    lend_read = cc_mod.read_worker_lending(home=owner_home)
    assert lend_read["worker_on"] is True
    assert lend_read["kv_lending"] is True
    assert lend_read["only_charging"] is False
    assert lend_read["only_wifi"] is True
    assert lend_read["parallel"] == 3

    # Device/QR pair code normalization
    assert cc_mod.normalize_pair_code("abcd2345") == "ABCD-2345"
    assert cc_mod.normalize_pair_code("aither://link?code=wxyz9876") == "WXYZ-9876"

    # Owner Hearth consent & Wear palette
    hc_owner = cc_mod.write_hearth_consent({"calendar_read_only": True, "mail_read_only": False, "continuous_voice": True}, home=owner_home)
    assert hc_owner["ok"] is True and hc_owner["calendar_read_only"] is True and hc_owner["continuous_voice"] is True
    pal_res = cc_mod.apply_wear_palette("hearth", home=owner_home)
    assert pal_res["ok"] is True and pal_res["wear_style"] == "hearth"

    # Child / Lite device guard blocks mesh, worker lending, and Hearth consent changes
    child_home = tmp_path / "child"
    child_home.mkdir()
    c_set = cc_mod.write_hearth_consent({"child_device": True}, home=child_home)
    assert c_set["ok"] is True and c_set["child_restricted"] is True
    assert cc_mod.write_mesh_target(target="dgx-spark", home=child_home)["error"] == "child_device_restricted"
    assert cc_mod.write_worker_lending({"worker_on": True}, home=child_home)["error"] == "child_device_restricted"
    assert cc_mod.write_hearth_consent({"calendar_read_only": True}, home=child_home)["error"] == "child_device_restricted"


def test_r3_shared_awkit_surfaces_android_parity():
    """encasing-shell-mission-control.html and encasing-shell-right.html expose Android parity controls."""
    mc_html = (SURFACES_DIR / "encasing-shell-mission-control.html").read_text(encoding="utf-8")
    right_html = (SURFACES_DIR / "encasing-shell-right.html").read_text(encoding="utf-8")

    # 4-domain parity + mesh target + worker lending + child/hearth in Mission Control
    for domain in ("Fleet", "Fairies", "Local AI", "System"):
        assert domain in mc_html, f"Mission Control missing Android domain {domain!r}"
    assert "mesh.target" in mc_html
    for node in ("dgx-spark", "awnix0", "optiplex", "phone"):
        assert node in mc_html, f"Mission Control missing Mesh target {node!r}"
    assert "worker.set" in mc_html
    assert "hearth.consent" in mc_html

    # Device/QR pairing + Connect parity in right rail (case-insensitive heading check + concrete element IDs)
    assert "pair.code" in right_html
    assert "pairCodeInput" in right_html and "pairCodeBtn" in right_html and "pcLinkBtn" in right_html
    assert re.search(r"link\s+device|pair\s+code", right_html, re.IGNORECASE)
    assert "meshTargetCard" in right_html and "workerCard" in right_html and "hearthCard" in right_html


# ── R4: Release Readiness, Line Endings, Parity Sync & Fleet Convergence ──────


def test_r4_release_artifacts_and_ci_workflow():
    """VERSION=1.0.0, CHANGELOG.md, and .github/workflows/ci.yml exist with valid release/CI structure."""
    version_file = UI_ROOT / "VERSION"
    changelog_file = UI_ROOT / "CHANGELOG.md"
    ci_file = UI_ROOT / ".github" / "workflows" / "ci.yml"

    assert version_file.is_file(), "Missing /var/mnt/d/aitheros-ui/VERSION"
    assert version_file.read_text(encoding="utf-8").strip() == "1.0.0"

    assert changelog_file.is_file(), "Missing /var/mnt/d/aitheros-ui/CHANGELOG.md"
    cl_txt = changelog_file.read_text(encoding="utf-8")
    assert "1.0.0" in cl_txt
    assert FORBIDDEN_BRAND not in cl_txt

    assert ci_file.is_file(), "Missing /var/mnt/d/aitheros-ui/.github/workflows/ci.yml"
    ci_doc = yaml.safe_load(ci_file.read_text(encoding="utf-8"))
    assert isinstance(ci_doc, dict)
    assert ci_doc.get("on") or ci_doc.get(True), "ci.yml missing workflow triggers"
    jobs = ci_doc.get("jobs") or {}
    assert jobs, "ci.yml missing jobs"
    all_steps = [step for job in jobs.values() if isinstance(job, dict) for step in (job.get("steps") or []) if isinstance(step, dict)]
    runs_blob = "\n".join(str(s.get("run") or "") for s in all_steps)
    assert "pytest" in runs_blob
    assert "sync-awkit-shell.cjs --check" in runs_blob
    assert "parity-gate.test.cjs" in runs_blob
    win_step = next((s for s in all_steps if "test_windows_launchers.cjs" in str(s.get("run") or "")), None)
    assert win_step is not None, "ci.yml missing test_windows_launchers.cjs step"
    assert str((win_step.get("env") or {}).get("AITHER_TEST_OFFLINE", "")) == "1", (
        "ci.yml Windows test step must set env AITHER_TEST_OFFLINE: '1'"
    )


def test_r4_lf_endings_brand_hygiene_and_awkit_sync():
    """All desktop/linux text files use LF-only, zero forbidden brand spelling, and awkit-shell sync has zero drift."""
    text_exts = {"", ".py", ".sh", ".conf", ".jsonc", ".css", ".service", ".desktop", ".json", ".yaml", ".yml", ".js", ".html"}
    for p in LINUX_DIR.rglob("*"):
        if not p.is_file() or "__pycache__" in p.parts or ".pytest_cache" in p.parts:
            continue
        if p.suffix.lower() in BINARY_SUFFIXES or p.suffix.lower() not in text_exts:
            continue
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
        if "tests" not in p.parts:
            txt = raw.decode("utf-8", errors="replace")
            if p.name not in ("awnix-dictate", "awnix-fairy-voice"):
                assert FORBIDDEN_BRAND not in txt, f"Forbidden brand spelling in {p}"

    if (DESK_ROOT / "package.json").is_file():
        res = subprocess.run(
            ["node", str(UI_ROOT / "packages" / "awkit-shell" / "sync-awkit-shell.cjs"), "--check"],
            cwd=str(UI_ROOT),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert res.returncode == 0, f"sync-awkit-shell.cjs --check failed:\n{res.stdout}\n{res.stderr}"


def test_r4_fleet_checkin_expanded_manifest_preserves_single_topbar_and_zen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """awnix-fleet-checkin includes full desktop/linux manifest, preserves unified topbar/Zen mode, and aligns with rings.yaml."""
    mod = _load("awnix_fc_acc", LINUX_DIR / "awnix-fleet-checkin")
    expected_bins = (
        "awnix-window-strip",
        "awnix-bars-sync",
        "awnix-theme-studio",
        "awnix-theme",
        "awnix-capture",
        "awnix-keyhud",
        "awnix-appify",
        "awnix-manual",
        "awnix-doctor",
        "awnix-install",
        "awnix-dictate",
        "awnix-snapshot",
        "awnix-window-fx",
        "awnix-magnify",
        "awnix-stratagem",
        "awnix-open-browser",
        "awnix-browser-menu",
        "awnix-layout-mode",
        "awnix-gobbonet",
        "awnix-open-app",
        "awnix-shell-mode",
        "aither-desktop",
        "awnix-control-center",
        "awnix-mmo-hotbar",
        "awnix-mission-control-server",
    )
    bin_names = {Path(x).name if isinstance(x, str) else str(x) for x in mod.BIN_FILES}
    for name in expected_bins:
        assert name in bin_names, f"awnix-fleet-checkin BIN_FILES missing {name}"

    fc_src = (LINUX_DIR / "awnix-fleet-checkin").read_text(encoding="utf-8")
    for wb_cfg in ("waybar.jsonc", "waybar-unified.jsonc", "waybar-unified.css", "waybar-taskbar.jsonc"):
        assert wb_cfg in fc_src, f"awnix-fleet-checkin must manage {wb_cfg}"

    # Verify preserve_top_bar_single & Zen preservation in isolated mock repo
    bare = tmp_path / "repo.git"
    bare.mkdir()
    _git(bare, "init", "--bare", "-b", "main")
    work = tmp_path / "author"
    subprocess.run(["git", "clone", str(bare), str(work)], check=True, capture_output=True)
    _git(work, "checkout", "-B", "main")
    ld = work / "desktop" / "linux"
    ld.mkdir(parents=True)
    (ld / "waybar.jsonc").write_text(json.dumps({"height": 30, "modules-left": ["custom/menu"]}), encoding="utf-8")
    (ld / "waybar-unified.jsonc").write_text(json.dumps({"height": 32, "modules-left": ["custom/menu", "custom/win-0"]}), encoding="utf-8")
    (ld / "aither-desktop").write_text("#!/usr/bin/env python3\nprint('ok')\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-m", "v1")
    _git(work, "push", "origin", "main")

    fake_home = tmp_path / "home"
    (fake_home / ".config" / "awnix").mkdir(parents=True)
    (fake_home / ".config" / "waybar").mkdir(parents=True)
    (fake_home / ".config" / "awnix" / "desktop.json").write_text(
        json.dumps({"top_bar_mode": "single", "layout_mode": "zen"}),
        encoding="utf-8",
    )
    (fake_home / ".config" / "waybar" / "config.jsonc").write_text(
        json.dumps({"height": 32, "modules-left": ["custom/menu", "custom/win-0"]}),
        encoding="utf-8",
    )

    monkeypatch.setenv("AITHER_UI_REPO", str(bare))
    monkeypatch.setenv("AITHER_UI_BRANCH", "main")
    monkeypatch.delenv("AITHER_FLEET_CHECKIN_ENABLED", raising=False)

    rc, _rec = mod.run_checkin(
        trigger="manual",
        home=fake_home,
        run_cmd=lambda argv, timeout=45, env=None: (0, "", "") if argv and argv[0] in ("systemctl", "hyprctl") else mod._default_run_cmd(argv, timeout=timeout, env=env),
        heartbeat_fn=lambda u, r, t: (True, "http_200"),
    )
    assert rc == 0
    wb_after = json.loads((fake_home / ".config" / "waybar" / "config.jsonc").read_text(encoding="utf-8"))
    assert wb_after["height"] == 32, "fleet-checkin clobbered unified single topbar height 32 -> 30"
    desk_after = json.loads((fake_home / ".config" / "awnix" / "desktop.json").read_text(encoding="utf-8"))
    assert desk_after["layout_mode"] == "zen", "fleet-checkin clobbered active Zen Mode"

    # Ring alignment check against AitherOS/config/rings.yaml parsed as YAML
    if RINGS_YAML.is_file():
        rings_doc = yaml.safe_load(RINGS_YAML.read_text(encoding="utf-8"))
        dev_rings = rings_doc.get("device_rings") if isinstance(rings_doc, dict) else {}
        lanes = dev_rings.get("lanes") or {}
        devices = dev_rings.get("devices") or {}
        assert lanes["dev"]["ui_branch"] == "develop"
        assert lanes["staging"]["ui_branch"] == "main"
        assert lanes["prod"]["ui_branch"] == "release"
        assert lanes["prod"]["approval_required"] is True
        assert devices["garg-jason"]["approval_required"] is True
