"""Tests for bespoke Aitherium Dark Glass SVG icon pack and canonical awnix_app_icons resolver."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
ICONS_DIR = LINUX_DIR / "icons"

REQUIRED_AITHER_SVGS = (
    # Core OS & Workspaces (25)
    "aither-openaw.svg",
    "aither-aeon.svg",
    "aither-hearth.svg",
    "aither-uprize.svg",
    "aither-fairies.svg",
    "aither-fleet.svg",
    "aither-strata.svg",
    "aither-one.svg",
    "aither-mail.svg",
    "aither-calendar.svg",
    "aither-shell.svg",
    "aither-browser.svg",
    "aither-search.svg",
    "aither-copilot.svg",
    "aither-code.svg",
    "aither-desk.svg",
    "aither-decisions.svg",
    "aither-nexus.svg",
    "aither-capture.svg",
    "aither-voice.svg",
    "aither-theme.svg",
    "aither-control.svg",
    "aither-doctor.svg",
    "aither-aac.svg",
    "aither-manual.svg",
    # Creative & Media Hub + All 14 Canonical AGY Workbenches (Iris folded into Eusyra)
    "aither-eusyra.svg",
    "aither-agy.svg",
    "aither-atlas.svg",
    "aither-themis.svg",
    "aither-lyra.svg",
    "aither-vera.svg",
    "aither-hera.svg",
    "aither-saga.svg",
    "aither-plutus.svg",
    "aither-prospero.svg",
    "aither-demiurge.svg",
    "aither-hydra.svg",
    "aither-athena.svg",
    "aither-prometheus.svg",
    "aither-darkmatter.svg",
    # 10-Headed Occupy Hydra Business Suite + Ecosystem (13)
    "aither-zeroauthy.svg",
    "aither-salescompel.svg",
    "aither-servidora.svg",
    "aither-sophidora.svg",
    "aither-serenehr.svg",
    "aither-whisperwell.svg",
    "aither-greetwell.svg",
    "aither-datawell.svg",
    "aither-gidora.svg",
    "aither-signxline.svg",
    "aither-grantdesk.svg",
    "aither-gargtracker.svg",
    "aither-gobbonet.svg",
)


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def _make_fake_asar(asar_path: Path, png_bytes: bytes) -> None:
    """Write a minimal valid Electron ASAR containing `icon.png`."""
    header = json.dumps({"files": {"icon.png": {"size": len(png_bytes), "offset": "0"}}}).encode("utf-8")
    pad = (4 - (len(header) % 4)) % 4
    header_padded = header + (b"\x00" * pad)
    header_obj = struct.pack("<II", len(header_padded) + 4, len(header)) + header_padded
    preamble = struct.pack("<II", 4, len(header_obj))
    asar_path.parent.mkdir(parents=True, exist_ok=True)
    asar_path.write_bytes(preamble + header_obj + png_bytes)


def test_all_bespoke_svgs_exist_valid_xml_viewbox_and_pixbuf_render():
    # Existing awbeam/awcast must remain intact alongside all 53 bespoke aither-*.svg icons
    assert (ICONS_DIR / "awbeam.svg").is_file()
    assert (ICONS_DIR / "awcast.svg").is_file()
    # Iris is folded cleanly into Eusyra (aither-eusyra.svg), never a separate unrelated SVG
    assert not (ICONS_DIR / "aither-iris.svg").exists()

    owner_home = "/" + "home" + "/" + "wz" + "ns"
    for svg_name in REQUIRED_AITHER_SVGS:
        p = ICONS_DIR / svg_name
        assert p.is_file(), f"missing bespoke icon {svg_name}"
        raw = p.read_bytes()
        assert b"\r" not in raw, f"CRLF in {svg_name}"
        text = raw.decode("utf-8")
        assert "Aether" not in text, f"Aether typo in {svg_name}"
        assert owner_home not in text, f"owner path leak in {svg_name}"
        root = ET.fromstring(text)
        assert root.tag.endswith("svg")
        assert root.attrib.get("viewBox") == "0 0 64 64", f"unexpected viewBox in {svg_name}"

    gi = pytest.importorskip("gi")
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    for svg_path in sorted(ICONS_DIR.glob("*.svg")):
        for sz in (16, 20, 64):
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(svg_path), sz, sz, True)
            assert pb is not None and pb.get_width() == sz and pb.get_height() == sz, f"pixbuf failed for {svg_path.name}@{sz}"


def test_resolve_all_41_custom_aither_apps_and_live_window_identities():
    ai = _load("awnix_app_icons_mod_1", "awnix_app_icons.py")
    ai.clear_caches()

    # Every one of the 41 bespoke Aitherium icons + awbeam/awcast must resolve to an existing file on disk
    all_bespoke = ai.list_all_bespoke_icons()
    icon_names = {entry["icon_name"] for entry in all_bespoke}
    for svg_name in REQUIRED_AITHER_SVGS:
        stem = svg_name[:-4]
        assert stem in icon_names, f"{stem} missing from _BESPOKE_RULES"
    for entry in all_bespoke:
        assert entry["icon_path"] and Path(entry["icon_path"]).is_file(), f"missing file for {entry}"

    # Verify ALL 41 custom apps resolve by class or title to their exact distinct bespoke icon
    custom_cases = [
        ("chrome-www.openaw.org__-Default", "openAW", "aither-openaw"),
        ("chrome-127.0.0.1__aeon-Default", "Aither Command Center · Aeon Ops", "aither-aeon"),
        ("awnix-hearth-desktop", "HomeOS", "aither-hearth"),
        ("awnix-uprize-desktop", "UprizeOS", "aither-uprize"),
        ("fairiesos", "FAIRIES", "aither-fairies"),
        ("chrome-127.0.0.1__-Default", "Fleet & Tenant Drift Matrix · AitherOS Native", "aither-fleet"),
        ("chrome-127.0.0.1__strata-Default", "AitherStrata — File Manager", "aither-strata"),
        ("aitherone", "AitherOne", "aither-one"),
        ("aither-mail", "AitherMail", "aither-mail"),
        ("awnix-calendar", "Aither Calendar", "aither-calendar"),
        ("aither-tui", "AitherShell", "aither-shell"),
        ("aither-browser", "AitherBrowser", "aither-browser"),
        ("aithersearch", "AitherSearch", "aither-search"),
        ("chrome-127.0.0.1__copilot_sidepanel.html-Default", "awconnect", "aither-copilot"),
        ("Desk", "AwCode", "aither-code"),
        ("Desk", "AitherDesk", "aither-desk"),
        ("awnix-app-decisions", "AitherOS Decisions", "aither-decisions"),
        ("aither-nexus", "AitherNexus", "aither-nexus"),
        ("awnix-capture", "Capture Studio", "aither-capture"),
        ("awnix-voice", "Voice Studio", "aither-voice"),
        ("awnix-theme-studio", "AitherOS Theme Studio", "aither-theme"),
        ("awnix-control-center", "Control Center", "aither-control"),
        ("awnix-doctor", "Fix with Aither / Doctor", "aither-doctor"),
        ("awnix-app-aither-aac", "AitherAAC Voice Board", "aither-aac"),
        ("awnix-manual", "Living Manual", "aither-manual"),
        ("eusyra-studio", "Eusyra Studio", "aither-eusyra"),
        ("aither-agy", "HomeOS AGY", "aither-agy"),
        ("atlas", "Atlas", "aither-atlas"),
        ("aither-themis", "Themis", "aither-themis"),
        ("aither-lyra", "Lyra", "aither-lyra"),
        ("vera-herald", "Vera Herald", "aither-vera"),
        ("hera-wire", "Hera Wire", "aither-hera"),
        ("saga-studio", "Saga Studio", "aither-saga"),
        ("aither-plutus", "Plutus", "aither-plutus"),
        ("aither-prospero", "Prospero", "aither-prospero"),
        ("demi-forge", "Demi Forge", "aither-demiurge"),
        ("aither-hydra", "Occupy Hydra", "aither-hydra"),
        ("aither-microsec", "Aither MicroSec", "aither-athena"),
        ("aither-prometheus", "Prometheus", "aither-prometheus"),
        ("darkmatter-engine", "DarkMatter Engine", "aither-darkmatter"),
        ("zeroauthy", "ZeroAuthy Identity", "aither-zeroauthy"),
        ("salescompel", "SalesCompel CRM", "aither-salescompel"),
        ("servidora", "Servidora", "aither-servidora"),
        ("sophidora", "Sophidora KB", "aither-sophidora"),
        ("serenehr", "SereneHR", "aither-serenehr"),
        ("whisperwell", "WhisperWell", "aither-whisperwell"),
        ("greetwell", "GreetWell", "aither-greetwell"),
        ("datawell", "DataWell", "aither-datawell"),
        ("gidora", "Gidora", "aither-gidora"),
        ("signxline", "SignXLine", "aither-signxline"),
        ("grantdesk", "GrantDesk", "aither-grantdesk"),
        ("gargtracker", "GargTracker & Resume Forge", "aither-gargtracker"),
        ("gobbonet", "GobboNet", "aither-gobbonet"),
    ]
    resolved_paths: set[str] = set()
    for cls, title, exp_icon in custom_cases:
        ident = ai.resolve_app_identity(cls, title=title)
        assert ident["icon_name"] == exp_icon, f"{cls}/{title} -> {ident}"
        assert ident["icon_path"] and Path(ident["icon_path"]).is_file(), f"no icon file for {cls}/{title}"
        assert ident["name"] and ident["accent"].startswith("#") and ident["glyph"]
        resolved_paths.add(ident["icon_path"])
    assert len(resolved_paths) == len(REQUIRED_AITHER_SVGS)

    # Iris Media Studio folds cleanly into unified Eusyra · Iris icon (`aither-eusyra.svg`)
    iris_ident = ai.resolve_app_identity("iris-media-studio", title="Iris Media Studio")
    assert iris_ident["app_id"] == "aither-eusyra"
    assert iris_ident["icon_name"] == "aither-eusyra"
    assert "Eusyra" in iris_ident["name"]
    assert Path(iris_ident["icon_path"]).is_file()

    # Unknown custom Aitherium web app on 127.0.0.1 must NEVER fall back to generic Chrome wheel
    mystery_web = ai.resolve_app_identity("chrome-127.0.0.1__custom_panel-Default", title="Custom Aither Panel")
    assert mystery_web["icon_name"] == "aither-openaw"
    assert Path(mystery_web["icon_path"]).is_file()


def test_third_party_desktop_theme_and_electron_asar_resolution(tmp_path: Path):
    ai = _load("awnix_app_icons_mod_2", "awnix_app_icons.py")
    ai.clear_caches()

    # 1. Synthetic installed 3rd-party app with .desktop + hicolor icon (e.g. ArtCraft)
    app_dir = tmp_path / ".local" / "share" / "applications"
    app_dir.mkdir(parents=True)
    icon_dir = tmp_path / ".local" / "share" / "icons" / "hicolor" / "128x128" / "apps"
    icon_dir.mkdir(parents=True)
    fake_png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc`\x00\x00"
        b"\x00\x02\x00\x01\xe5'\xde\xfc\x00\x00\x00\x00IEND\xaeB`\x82"
    ) + (b"\x00" * 300)
    art_png = icon_dir / "artcraft.png"
    art_png.write_bytes(fake_png)
    (app_dir / "artcraft.desktop").write_text(
        "[Desktop Entry]\nName=ArtCraft Studio\nExec=awnix-artcraft\nIcon=artcraft\nStartupWMClass=artcraft\n",
        encoding="utf-8",
    )

    art = ai.resolve_app_identity("artcraft", title="ArtCraft", home=tmp_path)
    assert art["app_id"] == "artcraft"
    assert art["icon_path"] == str(art_png)

    # 2. Synthetic Electron app (Antigravity) whose .desktop uses generic Icon=applications-development
    #    must dynamically extract real icon.png from ~/.local/opt/antigravity/resources/app.asar!
    (app_dir / "antigravity.desktop").write_text(
        f"[Desktop Entry]\nName=Antigravity\nExec={tmp_path}/.local/bin/antigravity %F\nIcon=applications-development\n",
        encoding="utf-8",
    )
    _make_fake_asar(tmp_path / ".local" / "opt" / "antigravity" / "resources" / "app.asar", fake_png)

    ag = ai.resolve_app_identity("antigravity", title="Massive Swarm OS Polish", home=tmp_path)
    assert ag["app_id"] == "antigravity"
    assert ag["name"] == "Antigravity"
    assert ag["icon_path"].endswith("antigravity.png")
    assert Path(ag["icon_path"]).is_file()
    assert Path(ag["icon_path"]).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # 3. Truly unknown binary returns clean fallback metadata (not Chrome wheel)
    unk = ai.resolve_app_identity("custom-unknown-tool", title="My Tool", home=tmp_path)
    assert unk["app_id"] == "custom-unknown-tool"
    assert unk["icon_path"] == ""
    assert unk["glyph"]


def test_native_third_party_apps_never_hijacked_by_title_keywords(tmp_path: Path):
    """Regression guard (#491): project/file/chat titles mentioning Fairies/Hearth/Atlas/etc.
    must NEVER hijack native 3rd-party app icons, and Desk '— AitherBrowser' keeps AitherBrowser."""
    ai = _load("awnix_app_icons_mod_hijack", "awnix_app_icons.py")
    ai.clear_caches()

    # Antigravity with "Fairies" in title stays Antigravity (not aither-fairies!)
    ag = ai.resolve_app_identity("antigravity", title="Fixing Broken UI Fairies ...", home=tmp_path)
    assert ag["app_id"] == "antigravity" and ag["name"] == "Antigravity"

    # VS Code editing hearth-web stays code (not aither-hearth!)
    vsc = ai.resolve_app_identity("code", title="hearth-web/index.html - Visual Studio Code", home=tmp_path)
    assert vsc["app_id"] == "code" and vsc["name"] == "VS Code"

    # Foot running atlas deploy stays foot (not aither-atlas!)
    ft = ai.resolve_app_identity("foot", title="atlas deploy", home=tmp_path)
    assert ft["app_id"] == "foot" and ft["name"] == "Foot"

    # Cursor / Kitty / Obsidian / Discord mentioning Lyra/Themis/Hera/Prometheus stay native
    assert ai.resolve_app_identity("cursor", title="themis-router.ts — Cursor", home=tmp_path)["app_id"] == "cursor"
    assert ai.resolve_app_identity("kitty", title="prometheus alerts", home=tmp_path)["app_id"] == "kitty"
    assert ai.resolve_app_identity("obsidian", title="Lyra Research Notes", home=tmp_path)["app_id"] == "obsidian"
    assert ai.resolve_app_identity("discord", title="#openaw-dev | Discord", home=tmp_path)["app_id"] == "discord"

    # Desk browsing a page mentioning "Fairies" inside AitherBrowser keeps aither-browser
    ab = ai.resolve_app_identity("Desk", title="Fixing Fairies — AitherBrowser", home=tmp_path)
    assert ab["app_id"] == "aither-browser" and ab["icon_name"] == "aither-browser"
    ab2 = ai.resolve_app_identity("Desk", title="Atlas Docs - AitherBrowser", home=tmp_path)
    assert ab2["app_id"] == "aither-browser" and ab2["icon_name"] == "aither-browser"

    # Desk running AwCode with "fairies" repo in title keeps aither-code
    awc = ai.resolve_app_identity("Desk", title="fairies-space — AwCode", home=tmp_path)
    assert awc["app_id"] == "aither-code" and awc["icon_name"] == "aither-code"

    # Web wrapper chrome-127.0.0.1__-Default with Fleet title STILL resolves cleanly to aither-fleet
    flt = ai.resolve_app_identity(
        "chrome-127.0.0.1__-Default",
        title="Fleet & Tenant Drift Matrix · AitherOS Native",
        home=tmp_path,
    )
    assert flt["app_id"] == "aither-fleet" and flt["icon_name"] == "aither-fleet"
    assert Path(flt["icon_path"]).is_file()


def test_gtk4_texture_and_monogram_caches_and_self_test():
    ai = _load("awnix_app_icons_mod_3", "awnix_app_icons.py")
    ai.clear_caches()

    # Built-in CLI --self-test passes headless
    res = subprocess.run(
        [sys.executable, str(LINUX_DIR / "awnix_app_icons.py"), "--self-test"],
        env={**os.environ, "AWNIX_HEADLESS_TEST_GUARD": "1"},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res.returncode == 0, f"--self-test failed: {res.stdout}\n{res.stderr}"

    gi = pytest.importorskip("gi")
    gi.require_version("Gdk", "4.0")
    gi.require_version("GdkPixbuf", "2.0")

    # Texture LRU cache hits on repeated calls for same icon/size
    openaw = ai.resolve_app_identity("chrome-www.openaw.org__-Default", title="openAW")
    t1 = ai._load_texture_cached(openaw["icon_path"], 16, 2)
    t2 = ai._load_texture_cached(openaw["icon_path"], 16, 2)
    assert t1 is not None and t1 is t2
    assert ai._load_texture_cached.cache_info().hits >= 1

    # Fallback monogram SVG texture renders cleanly
    m1 = ai._render_monogram_texture("M", "#38BDF8", 16, 2)
    assert m1 is not None


def test_fleet_checkin_install_and_desktop_files_wire_bespoke_icons(tmp_path: Path):
    fc = _load("awnix_fc_icons_mod", "awnix-fleet-checkin")
    inst = _load("awnix_inst_icons_mod", "awnix-install")

    # 1. awnix_app_icons.py is listed in BIN_FILES and restart triggers
    assert "awnix_app_icons.py" in fc.BIN_FILES
    trig_map = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    for unit in ("awnix-stage.service", "awnix-desktop-scrubber.service", "awnix-palette.service"):
        assert "awnix_app_icons.py" in trig_map[unit], f"awnix_app_icons.py missing from {unit} triggers"

    # 2. _collect_artifact_plan includes all 41+ SVGs -> ~/.local/share/icons/hicolor/scalable/apps/
    plan = fc._collect_artifact_plan(LINUX_DIR, tmp_path)
    icon_targets = {dst.name: dst for _src, dst, _m, grp, _lbl in plan if grp == "icons"}
    bin_targets = {dst.name for _src, dst, _m, grp, _lbl in plan if grp == "bin"}
    assert "awnix_app_icons.py" in bin_targets
    for svg_name in REQUIRED_AITHER_SVGS:
        assert svg_name in icon_targets, f"{svg_name} missing from fleet-checkin deploy plan"
        assert icon_targets[svg_name] == tmp_path / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / svg_name

    # 3. awnix-install.install_aither_app_icons deploys all SVGs + helper cleanly
    res = inst.install_aither_app_icons(home=tmp_path, source_linux=LINUX_DIR, dry_run=False)
    assert res["ok"] is True and res["helper_installed"] is True
    assert (tmp_path / ".local" / "bin" / "awnix_app_icons.py").is_file()
    for svg_name in REQUIRED_AITHER_SVGS:
        assert (tmp_path / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps" / svg_name).is_file()

    # 4. Every desktop/linux/*.desktop referencing Icon=aither-* points to an existing SVG
    aither_desktop_count = 0
    for df in sorted(LINUX_DIR.glob("*.desktop")):
        for ln in df.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.startswith("Icon="):
                iname = ln[5:].strip()
                if iname.startswith("aither-"):
                    aither_desktop_count += 1
                    assert (ICONS_DIR / f"{iname}.svg").is_file(), f"{df.name} references missing Icon={iname}"
    assert aither_desktop_count >= 55


def test_decisions_and_aither_openaw_icon_precedence():
    ai = _load("awnix_app_icons_prec_test", "awnix_app_icons.py")

    # Localhost Decision Center PWA must resolve to aither-decisions.svg (NEVER fallback aither-openaw.svg)
    dec1 = ai.resolve_app_identity("chrome-127.0.0.1__decisions-Default", "AitherOS — Decision Center")
    assert dec1["app_id"] == "aither-decisions"
    assert dec1["icon_name"] == "aither-decisions"
    assert dec1["icon_path"].endswith("aither-decisions.svg")

    dec2 = ai.resolve_app_identity("chrome-127.0.0.1__decisions-Default", "Decision Center")
    assert dec2["app_id"] == "aither-decisions"
    assert dec2["icon_name"] == "aither-decisions"

    # Dedicated --class=aither-openaw Chromium app resolves cleanly to aither-openaw.svg even during Google OAuth sign-in
    for title in ("openAW", "Sign in - Google Accounts - Chromium"):
        ow = ai.resolve_app_identity("aither-openaw", title)
        assert ow["app_id"] == "aither-openaw"
        assert ow["icon_name"] == "aither-openaw"
        assert ow["icon_path"].endswith("aither-openaw.svg")
