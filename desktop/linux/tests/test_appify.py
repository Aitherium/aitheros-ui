"""Unit tests for awnix-appify (slug, metadata, monogram, rolodex, 10-slot hotbar invariant, voice hook)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock


LINUX_DIR = Path(__file__).resolve().parent.parent
APPIFY_BIN = LINUX_DIR / "awnix-appify"
VOICE_BIN = LINUX_DIR / "awnix-voice"


def _load_appify():
    loader = importlib.machinery.SourceFileLoader("awnix_appify_mod", str(APPIFY_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_slug_and_html_metadata_and_monogram(tmp_path: Path):
    ap = _load_appify()
    assert ap.compute_slug("https://app.aitherium.com/workspace/chats") == "app-aitherium-com-workspace-chats"
    assert ap.compute_slug("http://127.0.0.1:9446/chat") == "127-0-0-1-9446-chat"

    title, icons = ap.parse_html_metadata(
        """
        <html><head>
            <title>  Aither   Studio  </title>
            <link rel="icon" sizes="32x32" href="/favicon-32.png">
            <link rel="apple-touch-icon" sizes="180x180" href="/apple-icon.png">
        </head></html>
        """,
        "https://studio.aitherium.com/app",
    )
    assert title == "Aither Studio"
    assert icons[0] == "https://studio.aitherium.com/apple-icon.png"
    assert "https://studio.aitherium.com/favicon.ico" in icons

    png = ap.generate_obsidian_monogram_png("Linear App", tmp_path / "icon.png")
    raw = png.read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in raw and b"IDAT" in raw and b"IEND" in raw


def test_install_pin_hotbar_preserves_10_slots_and_uninstall_restores(tmp_path: Path):
    ap = _load_appify()
    cfg_dir = tmp_path / "cfg"
    data_dir = tmp_path / "data"
    cfg_dir.mkdir(parents=True)

    # Pre-seed a full 10-slot mmo-hotbar-v2.json (mimicking live host)
    orig_apps2 = [
        {"key": f"F{i + 1}", "id": f"orig-{i}", "icon": "\uf0ac", "color": "#00E5FF", "label": f"Orig{i+1}", "cmd": f"cmd-{i}", "match": ""}
        for i in range(10)
    ]
    (cfg_dir / "mmo-hotbar-v2.json").write_text(
        json.dumps({"apps1": orig_apps2, "apps2": orig_apps2}, indent=2),
        encoding="utf-8",
    )

    res = ap.install_webapp(
        "https://linear.app/aitherium/inbox",
        name="Linear",
        deck="Ops",
        pin_hotbar=True,
        launch=False,
        config_dir=cfg_dir,
        data_dir=data_dir,
        fetch_remote=False,
    )
    assert res["ok"] is True
    assert res["pinned_hotbar_slot"] == 9  # Replaced slot 9 in-place, never appended!

    desktop_txt = Path(res["desktop"]).read_text(encoding="utf-8")
    assert "Exec=awnix-open-app https://linear.app/aitherium/inbox linear-app-aitherium-inbox" in desktop_txt
    assert "StartupWMClass=awnix-app-linear-app-aitherium-inbox" in desktop_txt
    assert "Categories=Network;WebApp;" in desktop_txt

    rolodex = json.loads((cfg_dir / "rolodex.json").read_text(encoding="utf-8"))
    assert any(it["id"] == "webapp-linear-app-aitherium-inbox" and it["kind"] == "url" and it["deck"] == "Ops" for it in rolodex["items"])

    hb_after_pin = json.loads((cfg_dir / "mmo-hotbar-v2.json").read_text(encoding="utf-8"))
    assert len(hb_after_pin["apps1"]) == 10
    assert len(hb_after_pin["apps2"]) == 10
    assert hb_after_pin["apps2"][9]["id"] == "webapp-linear-app-aitherium-inbox"

    listed = ap.list_webapps(config_dir=cfg_dir, data_dir=data_dir)
    assert len(listed) == 1

    rem = ap.remove_webapp("linear-app-aitherium-inbox", config_dir=cfg_dir, data_dir=data_dir)
    assert rem["ok"] is True
    assert not Path(res["desktop"]).exists()
    assert not Path(res["icon"]).exists()

    rolodex_after = json.loads((cfg_dir / "rolodex.json").read_text(encoding="utf-8"))
    assert all(it["id"] != "webapp-linear-app-aitherium-inbox" for it in rolodex_after["items"])

    hb_after_rem = json.loads((cfg_dir / "mmo-hotbar-v2.json").read_text(encoding="utf-8"))
    assert len(hb_after_rem["apps2"]) == 10
    assert hb_after_rem["apps2"][9]["id"] == "orig-9"


def test_zero_arg_legacy_popout_behavior():
    ap = _load_appify()
    with mock.patch("subprocess.check_output") as co, mock.patch("subprocess.run") as run_m, mock.patch("subprocess.Popen") as popen_m, mock.patch("time.sleep"):
        co.side_effect = [
            json.dumps({"class": "chromium-browser"}),
            "prev-clip",
            "https://example.org/docs",
        ]
        rc = ap.pop_out_active_tab()
        assert rc == 0
        popen_m.assert_called_once()
        assert popen_m.call_args[0][0][1] == "https://example.org/docs"
        assert any("CTRL, W, activewindow" in str(c) for c in run_m.call_args_list)


def test_awnix_voice_portability_and_appify_hook():
    txt = VOICE_BIN.read_text(encoding="utf-8")
    assert ("/home/" + "wzns") not in txt
    assert ("Ae" + "ther") not in txt
    assert "install web app" in txt
    assert "appify" in txt
    assert "awnix-aitherone" in txt  # Preserves AitherOne triggers
    subprocess.run(["sh", "-n", str(VOICE_BIN)], check=True)
    res = subprocess.run([sys.executable, str(APPIFY_BIN), "--self-test"], capture_output=True, text=True, check=True)
    assert json.loads(res.stdout)["ok"] is True
