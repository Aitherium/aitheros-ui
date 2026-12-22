"""Comprehensive tests for AitherOS Declarative OS Extension Registry, Hyprland Rule Compiler & Transactional Installer."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

import awnix_extensions as ext_reg  # noqa: E402


AWNIX_EXT_BIN = LINUX_DIR / "awnix-ext"
APPIFY_BIN = LINUX_DIR / "awnix-appify"
CAPTURE_STUDIO_MANIFEST = LINUX_DIR / "extensions" / "capture-studio.extension.json"


def _load_appify():
    loader = importlib.machinery.SourceFileLoader("awnix_appify_ext_test", str(APPIFY_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _base_manifest(**overrides: Any) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "schema": 1,
        "id": "signal-board",
        "name": "Signal Board",
        "role": "app",
        "runtime": "web-host",
        "entry": "awnix-media-viewer",
        "window": {
            "floating": True,
            "width": 1100,
            "height": 740,
            "min_width": 640,
            "min_height": 420,
            "center": True,
            "opacity": 1.0,
            "bordersize": 1,
        },
        "single_instance": True,
        "capabilities": ["theme", "clipboard"],
        "requires": [{"cmd": "python3"}, {"python_module": "json"}],
        "smoke_cmd": [sys.executable, "-c", "print('ok')"],
        "desktop_entry": {
            "categories": ["Utility"],
            "terminal": False,
            "icon": "applications-other",
            "mime_types": [],
        },
    }
    data.update(overrides)
    return data


def test_validate_manifest_auto_derives_unique_app_id_and_supports_all_runtimes():
    ok, errs, norm = ext_reg.validate_manifest(_base_manifest())
    assert ok and not errs and norm is not None
    assert norm["app_id"] == "chrome-127.0.0.1__ext_signal-board-Default"

    for runtime, entry, expected_app_id in (
        ("web-host", "/tmp/demo-www", "chrome-127.0.0.1__ext_my-ext-Default"),
        ("webapp", "https://linear.app/inbox", "awnix-app-my-ext"),
        ("gtk4", "my-gtk4-bin", "awnix-ext-my-ext"),
        ("electron-pane", "my-electron-bin", "awnix-ext-my-ext"),
        ("binary", "my-binary", "awnix-ext-my-ext"),
    ):
        m = _base_manifest(id="my-ext", runtime=runtime, entry=entry)
        ok_r, errs_r, norm_r = ext_reg.validate_manifest(m)
        assert ok_r, f"runtime={runtime} failed: {errs_r}"
        assert norm_r is not None and norm_r["app_id"] == expected_app_id


def test_validate_manifest_rejects_bare_localhost_collisions_and_generic_classes():
    colliding = [
        "chrome-127.0.0.1__-Default",
        "chrome-127.0.0.1__-default",
        "chrome-127.0.0.1__",
        "chrome-127.0.0.1_8080__-Default",
        "chrome-localhost__-Default",
        "chrome-0.0.0.0__-Default",
        "chromium",
        "chromium-browser",
        "Desk",
        ".*",
    ]
    for bad_cls in colliding:
        ok, errs, norm = ext_reg.validate_manifest(_base_manifest(app_id=bad_cls))
        assert not ok and norm is None, f"Should have rejected app_id={bad_cls}"
        assert errs

        ok_alt, errs_alt, _ = ext_reg.validate_manifest(_base_manifest(alt_classes=[bad_cls]))
        assert not ok_alt, f"Should have rejected alt_classes=[{bad_cls}]"
        assert errs_alt

    # Properly scoped localhost app_id is accepted
    ok_good, errs_good, norm_good = ext_reg.validate_manifest(
        _base_manifest(app_id="chrome-127.0.0.1__ext_signal-board-Default")
    )
    assert ok_good and not errs_good and norm_good is not None


def test_validate_manifest_strict_schema_and_unsafe_path_rejection():
    bad_cases = [
        _base_manifest(schema=2),
        _base_manifest(schema=True),
        _base_manifest(id="Bad_Upper"),
        _base_manifest(id="a"),
        _base_manifest(id="../escape"),
        _base_manifest(id="x" * 55),
        _base_manifest(name="   "),
        _base_manifest(role="rootkit"),
        _base_manifest(runtime="flash"),
        _base_manifest(entry="../../etc/passwd"),
        _base_manifest(entry="mybin; rm -rf /"),
        _base_manifest(entry="javascript:alert(1)", runtime="webapp"),
        _base_manifest(entry="file:///etc/passwd", runtime="webapp"),
        _base_manifest(window={"floating": True, "width": 200, "height": 150}),
        _base_manifest(window={"floating": True, "width": 600, "height": 500, "min_width": 800, "min_height": 400}),
        _base_manifest(window={"floating": True, "width": 600}),
        _base_manifest(window={"opacity": 1.5}),
        _base_manifest(requires=[{"cmd": "../evil"}]),
        _base_manifest(requires=[{"cmd": "a", "python_module": "b"}]),
        _base_manifest(smoke_cmd=["../bad", "--check"]),
        _base_manifest(desktop_entry={"icon": "../../../etc/shadow"}),
    ]
    for idx, case in enumerate(bad_cases):
        ok, errs, norm = ext_reg.validate_manifest(case)
        assert not ok and norm is None and errs, f"Case #{idx} unexpectedly passed: {case}"


def test_compile_hypr_rules_deterministic_pure_lf_and_role_scoping(tmp_path: Path):
    app_m = _base_manifest(
        id="alpha-app",
        name="Alpha App",
        role="app",
        alt_classes=["com.aitherium.AlphaApp"],
    )
    hud_m = _base_manifest(
        id="beta-hud",
        name="Beta HUD",
        role="hud",
        runtime="gtk4",
        entry="beta-hud-bin",
        window={"floating": True, "width": 420, "height": 90, "center": False, "opacity": 0.95, "bordersize": 0},
    )
    panel_m = _base_manifest(
        id="gamma-panel",
        name="Gamma Panel",
        role="panel",
        runtime="gtk4",
        entry="gamma-panel-bin",
        window={"floating": True, "width": 1920, "height": 44, "center": False, "opacity": 1.0, "bordersize": 0},
    )
    svc_m = _base_manifest(
        id="delta-svc",
        name="Delta Service",
        role="service",
        runtime="binary",
        entry="delta-svc-bin",
    )

    for m in (svc_m, panel_m, hud_m, app_m):
        res = ext_reg.register_extension(
            m,
            verify=False,
            home=tmp_path,
            reload_hypr=False,
            include_bundled=False,
        )
        assert res["ok"], res

    conf1 = ext_reg.compile_hypr_rules(home=tmp_path, reload=False, include_bundled=False)
    bytes1 = conf1.read_bytes()
    conf2 = ext_reg.compile_hypr_rules(home=tmp_path, reload=False, include_bundled=False)
    bytes2 = conf2.read_bytes()

    assert conf1 == tmp_path / ".config" / "hypr" / "conf.d" / "95-awnix-extensions.conf"
    assert bytes1 == bytes2
    assert b"\r\n" not in bytes1

    text = bytes1.decode("utf-8")
    # Deterministic alphabetical order: alpha-app < beta-hud < delta-svc < gamma-panel
    assert text.index("alpha-app") < text.index("beta-hud") < text.index("delta-svc") < text.index("gamma-panel")
    # Escaped regex & geometry rules
    assert "windowrulev2 = float, class:^(chrome-127\\.0\\.0\\.1__ext_alpha-app-Default|com\\.aitherium\\.AlphaApp)$" in text
    assert "windowrulev2 = size 1100 740, class:^(chrome-127\\.0\\.0\\.1__ext_alpha-app-Default|com\\.aitherium\\.AlphaApp)$" in text
    assert "windowrulev2 = minsize 640 420, class:^(chrome-127\\.0\\.0\\.1__ext_alpha-app-Default|com\\.aitherium\\.AlphaApp)$" in text
    assert "windowrulev2 = center, class:^(chrome-127\\.0\\.0\\.1__ext_alpha-app-Default|com\\.aitherium\\.AlphaApp)$" in text
    assert "windowrulev2 = bordersize 1, class:^(chrome-127\\.0\\.0\\.1__ext_alpha-app-Default|com\\.aitherium\\.AlphaApp)$" in text
    # HUD rules
    assert "windowrulev2 = pin, class:^(awnix-ext-beta-hud)$" in text
    assert "windowrulev2 = noanim, class:^(awnix-ext-beta-hud)$" in text
    assert "windowrulev2 = noborder, class:^(awnix-ext-beta-hud)$" in text
    # Panel rules
    assert "windowrulev2 = rounding 0, class:^(awnix-ext-gamma-panel)$" in text
    # Service emits no windowrulev2
    assert "awnix-ext-delta-svc" not in text

    # Verify reload=True calls reload_hyprland
    with mock.patch.object(ext_reg, "reload_hyprland", return_value=True) as mock_reload:
        ext_reg.compile_hypr_rules(home=tmp_path, reload=True, include_bundled=False)
        mock_reload.assert_called_once()


def test_generate_desktop_entry_formats_exec_and_metadata(tmp_path: Path):
    www_dir = tmp_path / "my-www"
    www_dir.mkdir()
    m = _base_manifest(
        id="studio-notes",
        name="Studio Notes",
        runtime="web-host",
        entry=str(www_dir),
        desktop_entry={
            "categories": ["Utility", "TextEditor"],
            "terminal": False,
            "icon": "accessories-text-editor",
            "mime_types": ["text/markdown", "text/plain"],
            "comment": "Fast Obsidian Notes",
        },
    )
    desk = ext_reg.generate_desktop_entry(m, home=tmp_path)
    assert desk == tmp_path / ".local" / "share" / "applications" / "awnix-ext-studio-notes.desktop"
    raw = desk.read_bytes()
    assert b"\r\n" not in raw
    txt = raw.decode("utf-8")
    assert "[Desktop Entry]" in txt
    assert "Name=Studio Notes" in txt
    assert f"Exec=awnix-host --id studio-notes --dir {www_dir} --title 'Studio Notes' --width 1100 --height 740 %U" in txt
    assert "StartupWMClass=chrome-127.0.0.1__ext_studio-notes-Default" in txt
    assert "Categories=Utility;TextEditor;" in txt
    assert "MimeType=text/markdown;text/plain;" in txt
    assert "X-Awnix-Extension-Id=studio-notes" in txt


def test_transactional_rollback_on_missing_requires_and_failing_smoke_cmd(tmp_path: Path):
    # Case 1: Fresh install fails due to missing requires command -> ZERO residual artifacts
    bad_req = _base_manifest(
        id="ghost-tool",
        requires=[{"cmd": "definitely-nonexistent-binary-awnix-9999"}],
        smoke_cmd=None,
    )
    res1 = ext_reg.register_extension(bad_req, verify=True, home=tmp_path, reload_hypr=False, include_bundled=False)
    assert res1["ok"] is False and res1["rolled_back"] is True
    assert not ext_reg.extension_manifest_path("ghost-tool", tmp_path).exists()
    assert not ext_reg.extension_manifest_path("ghost-tool", tmp_path).parent.exists()
    assert not ext_reg.hypr_rules_path(tmp_path).exists()
    assert not ext_reg.desktop_entry_path("ghost-tool", tmp_path).exists()

    # Case 2: Fresh install fails due to missing python_module
    bad_mod = _base_manifest(
        id="ghost-mod",
        requires=[{"python_module": "definitely_nonexistent_module_awnix_9999"}],
        smoke_cmd=None,
    )
    res_mod = ext_reg.register_extension(bad_mod, verify=True, home=tmp_path, reload_hypr=False, include_bundled=False)
    assert res_mod["ok"] is False and res_mod["rolled_back"] is True
    assert not ext_reg.extension_manifest_path("ghost-mod", tmp_path).exists()

    # Case 3: Upgrade over an existing valid extension with failing smoke_cmd restores ALL 3 files byte-for-byte!
    v1 = _base_manifest(
        id="stable-app",
        name="Stable App V1",
        requires=[{"cmd": "python3"}],
        smoke_cmd=[sys.executable, "-c", "print('v1 ok')"],
    )
    ok_v1 = ext_reg.register_extension(v1, verify=True, home=tmp_path, reload_hypr=False, include_bundled=False)
    assert ok_v1["ok"] is True

    mf_p = Path(ok_v1["manifest_path"])
    hypr_p = Path(ok_v1["hypr_conf_path"])
    desk_p = Path(ok_v1["desktop_path"])
    snap_mf = mf_p.read_bytes()
    snap_hypr = hypr_p.read_bytes()
    snap_desk = desk_p.read_bytes()

    v2_broken = _base_manifest(
        id="stable-app",
        name="Broken App V2",
        window={"floating": True, "width": 1440, "height": 900, "min_width": 640, "min_height": 420, "center": True},
        requires=[{"cmd": "python3"}],
        smoke_cmd=[sys.executable, "-c", "import sys; sys.stderr.write('boom'); sys.exit(2)"],
    )
    res_v2 = ext_reg.register_extension(v2_broken, verify=True, home=tmp_path, reload_hypr=False, include_bundled=False)
    assert res_v2["ok"] is False and res_v2["rolled_back"] is True
    assert mf_p.read_bytes() == snap_mf
    assert hypr_p.read_bytes() == snap_hypr
    assert desk_p.read_bytes() == snap_desk

    # Case 4: live_wm_smoke failure rolls back all 3 artifacts and reloads Hyprland back to prior state
    v2_live_fail = _base_manifest(
        id="stable-app",
        name="Bounce App V2",
        requires=[{"cmd": "python3"}],
        smoke_cmd=[sys.executable, "-c", "print('preflight ok')"],
    )
    with mock.patch.object(
        ext_reg,
        "_run_live_wm_smoke",
        return_value={"ok": False, "error": "minimize_stays_parked failed"},
    ), mock.patch.object(ext_reg, "reload_hyprland", return_value=True) as mock_reload:
        res_live = ext_reg.register_extension(
            v2_live_fail,
            verify=True,
            live_wm_smoke=True,
            home=tmp_path,
            reload_hypr=True,
            include_bundled=False,
        )
    assert res_live["ok"] is False and res_live["rolled_back"] is True
    assert mock_reload.call_count == 2  # reload before smoke + reload after rollback
    assert mf_p.read_bytes() == snap_mf
    assert hypr_p.read_bytes() == snap_hypr
    assert desk_p.read_bytes() == snap_desk

    # Case 5: Cross-extension app_id collision rejected before touching disk
    dup_cls = _base_manifest(
        id="second-app",
        app_id="chrome-127.0.0.1__ext_stable-app-Default",
        requires=[],
        smoke_cmd=None,
    )
    res_dup = ext_reg.register_extension(dup_cls, verify=True, home=tmp_path, reload_hypr=False, include_bundled=False)
    assert res_dup["ok"] is False and "collides" in res_dup["error"]
    assert not ext_reg.extension_manifest_path("second-app", tmp_path).exists()


def test_capture_studio_reference_manifest_is_valid_and_compiles_expected_rules():
    assert CAPTURE_STUDIO_MANIFEST.is_file()
    raw = json.loads(CAPTURE_STUDIO_MANIFEST.read_text(encoding="utf-8"))
    ok, errs, norm = ext_reg.validate_manifest(raw)
    assert ok, f"capture-studio.extension.json failed validation: {errs}"
    assert norm is not None
    assert norm["id"] == "capture-studio"
    assert norm["entry"] == "awnix-media-viewer"
    assert norm["app_id"] == "chrome-127.0.0.1__capture-studio-Default"
    assert norm["alt_classes"] == ["com.aitherium.AwnixMediaViewer", "awnix-media-viewer"]
    assert norm["window"]["floating"] is True
    assert norm["window"]["width"] == 1320
    assert norm["window"]["height"] == 840
    assert norm["window"]["min_width"] == 860
    assert norm["window"]["min_height"] == 560
    assert norm["window"]["center"] is True
    assert {"cmd": "chromium-browser"} in norm["requires"]
    assert {"cmd": "ffmpeg"} in norm["requires"]
    assert norm["smoke_cmd"] == ["awnix-media-viewer", "--check-runtime"]

    rules = "\n".join(ext_reg.render_extension_hypr_rules(norm))
    assert "chrome-127\\.0\\.0\\.1__capture-studio-Default" in rules
    assert "com\\.aitherium\\.AwnixMediaViewer" in rules
    assert "awnix-media-viewer" in rules
    assert "size 1320 840" in rules
    assert "minsize 860 560" in rules
    assert "center" in rules

    # Bundled lookup finds capture-studio even with empty user home
    found = ext_reg.get_extension("capture-studio", home=CAPTURE_STUDIO_MANIFEST.parent / "_nonexistent_home")
    assert found is not None and found["id"] == "capture-studio"


def test_awnix_ext_cli_self_test_and_end_to_end_verbs(tmp_path: Path):
    mode = AWNIX_EXT_BIN.stat().st_mode
    assert bool(mode & stat.S_IXUSR), "awnix-ext must be executable (0755)"

    st = subprocess.run([sys.executable, str(AWNIX_EXT_BIN), "--self-test"], capture_output=True, text=True, check=True)
    assert json.loads(st.stdout)["ok"] is True

    fake_home = tmp_path / "cli-home"
    fake_home.mkdir()
    env = dict(os.environ)
    env["HOME"] = str(fake_home)
    env.pop("HYPRLAND_INSTANCE_SIGNATURE", None)

    out_dir = tmp_path / "my-widget"
    r_init = subprocess.run(
        [sys.executable, str(AWNIX_EXT_BIN), "init", "my-widget", "--name", "My Widget", "--runtime", "binary", "--out-dir", str(out_dir), "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    init_data = json.loads(r_init.stdout)
    assert init_data["ok"] is True
    mf_path = Path(init_data["manifest_path"])
    assert mf_path.is_file()

    r_reg = subprocess.run(
        [sys.executable, str(AWNIX_EXT_BIN), "register", str(mf_path), "--no-reload", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    reg_data = json.loads(r_reg.stdout)
    assert reg_data["ok"] is True

    r_ver = subprocess.run(
        [sys.executable, str(AWNIX_EXT_BIN), "verify", "my-widget", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(r_ver.stdout)["ok"] is True

    r_list = subprocess.run(
        [sys.executable, str(AWNIX_EXT_BIN), "list", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    listed_ids = {item["id"] for item in json.loads(r_list.stdout)}
    assert "my-widget" in listed_ids
    assert "capture-studio" in listed_ids

    r_ins = subprocess.run(
        [sys.executable, str(AWNIX_EXT_BIN), "inspect", "my-widget", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    ins_data = json.loads(r_ins.stdout)
    assert ins_data["ok"] is True and ins_data["source"] == "user"

    r_cmp = subprocess.run(
        [sys.executable, str(AWNIX_EXT_BIN), "compile-rules", "--no-reload", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(r_cmp.stdout)["ok"] is True
    assert (fake_home / ".config" / "hypr" / "conf.d" / "95-awnix-extensions.conf").is_file()

    r_launch = subprocess.run(
        [sys.executable, str(AWNIX_EXT_BIN), "launch", "my-widget", "--dry-run", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(r_launch.stdout)["ok"] is True

    r_rem = subprocess.run(
        [sys.executable, str(AWNIX_EXT_BIN), "remove", "my-widget", "--no-reload", "--json"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(r_rem.stdout)["ok"] is True
    assert not (fake_home / ".local" / "share" / "awnix" / "extensions" / "my-widget" / "extension.json").exists()


def test_awnix_appify_install_and_remove_registers_and_unregisters_extension(tmp_path: Path):
    ap = _load_appify()
    cfg_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"

    res = ap.install_webapp(
        "https://linear.app/aitherium/inbox",
        name="Linear",
        deck="Ops",
        pin_hotbar=False,
        launch=False,
        config_dir=cfg_dir,
        data_dir=data_dir,
        fetch_remote=False,
    )
    assert res["ok"] is True
    assert res["extension_registered"] is True
    ext_id = res["extension_id"]
    assert ext_id == "webapp-linear-app-aitherium-inbox"

    mf_path = tmp_path / ".local" / "share" / "awnix" / "extensions" / ext_id / "extension.json"
    assert mf_path.is_file()
    mf = json.loads(mf_path.read_text(encoding="utf-8"))
    assert mf["schema"] == 1
    assert mf["runtime"] == "webapp"
    assert mf["app_id"] == "awnix-app-linear-app-aitherium-inbox"

    hypr_conf = tmp_path / ".config" / "hypr" / "conf.d" / "95-awnix-extensions.conf"
    assert hypr_conf.is_file()
    assert "awnix-app-linear-app-aitherium-inbox" in hypr_conf.read_text(encoding="utf-8")

    rem = ap.remove_webapp(res["slug"], config_dir=cfg_dir, data_dir=data_dir)
    assert rem["ok"] is True
    assert rem["removed_extension"] is True
    assert not mf_path.exists()
    assert "awnix-app-linear-app-aitherium-inbox" not in hypr_conf.read_text(encoding="utf-8")


def test_scaffold_gtk4_app_id_matches_application_id_and_compiled_rules(tmp_path: Path):
    out_dir = tmp_path / "pulse-meter"
    fake_home = tmp_path / "home"
    fake_home.mkdir()

    scaf = ext_reg.scaffold_extension("pulse-meter", name="Pulse Meter", runtime="gtk4", out_dir=out_dir)
    assert scaf["ok"] is True
    manifest = scaf["manifest"]
    expected_app_id = "com.aitherium.ext.pulse_meter"
    assert manifest["app_id"] == expected_app_id
    assert "awnix-ext-pulse-meter" in manifest["alt_classes"]

    script_src = (out_dir / "pulse-meter.py").read_text(encoding="utf-8")
    assert f"application_id={expected_app_id!r}" in script_src

    reg = ext_reg.register_extension(
        scaf["manifest_path"],
        verify=True,
        home=fake_home,
        reload_hypr=False,
        include_bundled=False,
    )
    assert reg["ok"] is True
    hypr_txt = Path(reg["hypr_conf_path"]).read_text(encoding="utf-8")
    assert "com\\.aitherium\\.ext\\.pulse_meter" in hypr_txt
    desk_txt = Path(reg["desktop_path"]).read_text(encoding="utf-8")
    assert f"StartupWMClass={expected_app_id}" in desk_txt

    # Digit-leading GTK4 extension id stays valid for GLib GApplication and matches manifest app_id
    scaf_num = ext_reg.scaffold_extension("3d-lab", name="3D Lab", runtime="gtk4", out_dir=tmp_path / "3d-lab")
    assert scaf_num["manifest"]["app_id"] == "com.aitherium.ext._3d_lab"
    assert "application_id='com.aitherium.ext._3d_lab'" in (tmp_path / "3d-lab" / "3d-lab.py").read_text(encoding="utf-8")


def test_hygiene_pure_lf_and_no_forbidden_literals():
    owned_files = [
        LINUX_DIR / "awnix_extensions.py",
        AWNIX_EXT_BIN,
        CAPTURE_STUDIO_MANIFEST,
        APPIFY_BIN,
        Path(__file__).resolve(),
    ]
    bad_home = "/" + "home" + "/" + "wzns"
    bad_rt = "/" + "run" + "/" + "user" + "/" + "1000"
    bad_brand = "Ae" + "ther"
    for p in owned_files:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {p}"
        txt = raw.decode("utf-8")
        assert bad_home not in txt, f"Forbidden hardcoded home path in {p}"
        assert bad_rt not in txt, f"Forbidden hardcoded runtime path in {p}"
        assert bad_brand not in txt, f"Forbidden brand spelling in {p}"
        assert bad_brand.lower() not in txt.lower(), f"Forbidden brand spelling (case-insensitive) in {p}"
