"""Tests for awnix-palette pre-warmed daemon, 4 new features, awnix-clipboard parity & portable .desktops."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
PALETTE_BIN = LINUX_DIR / "awnix-palette"
PALETTE_SVC = LINUX_DIR / "awnix-palette.service"
CLIPBOARD_BIN = LINUX_DIR / "awnix-clipboard"
CLIPBOARD_SVC = LINUX_DIR / "awnix-clipboard-images.service"

CLEANED_DESKTOPS = (
    "dark-matters.desktop",
    "fusion-center.desktop",
    "gobbonet.desktop",
    "iris-media-studio.desktop",
    "rolodex.desktop",
    "saga-studio.desktop",
)


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_palette_socket_server_permissions_dispatch_and_bench(monkeypatch, capsys):
    mod = _load_mod("awnix_palette_daemon_mod", PALETTE_BIN)
    received = []

    def on_cmd(action: str, arg):
        received.append((action, arg))
        ev = threading.Event()
        ev.set()
        return ev

    with tempfile.TemporaryDirectory(prefix="awnix-pal-sock-") as td:
        monkeypatch.setenv("XDG_RUNTIME_DIR", td)
        sock_path = Path(td) / "awnix-palette.sock"
        srv = mod.PaletteSocketServer(on_cmd, sock_path=sock_path)
        srv.start()
        try:
            mode = stat.S_IMODE(sock_path.stat().st_mode)
            assert mode == 0o600
            assert mod._send_daemon_command("ping", sock_path=sock_path) is True

            with mock.patch.object(mod, "_run_gtk", side_effect=AssertionError("must not cold-start GTK")):
                t0 = time.perf_counter()
                assert mod.main(["--bench"]) == 0
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                assert elapsed_ms < 25.0, f"--bench took {elapsed_ms:.2f}ms"
                out = capsys.readouterr().out
                assert "awnix-palette --bench:" in out

                assert mod.main(["--toggle"]) == 0
                assert mod.main(["--clipboard"]) == 0
                assert mod.main(["--rolodex"]) == 0
                assert mod.main(["--hide"]) == 0

            assert received == [
                ("bench", "search"),
                ("hide", None),
                ("toggle", "search"),
                ("show", "clipboard"),
                ("show", "rolodex"),
                ("hide", None),
            ]
        finally:
            srv.stop()
        assert not sock_path.exists()


def test_palette_daemon_lifecycle_and_services_portable():
    text = PALETTE_BIN.read_text(encoding="utf-8")
    assert "gtk_app.hold()" in text
    assert "close-request" in text
    assert "set_monitor(win, mon)" in text
    assert "entry.set_text(\"\")" in text

    legacy_home = "/home/" + "wzns"
    for svc in (PALETTE_SVC, CLIPBOARD_SVC):
        st = svc.read_text(encoding="utf-8")
        assert legacy_home not in st
        assert "Ae" + "ther" not in st
        assert "%h/.local/bin/" in st
        assert "WantedBy=default.target" in st


def test_inline_calc_ast_and_unit_conversions():
    mod = _load_mod("awnix_palette_calc_mod", PALETTE_BIN)
    assert mod.parse_query("= sqrt(144) + 8") == ("calc", "sqrt(144) + 8")

    r1 = mod.eval_calc_query("= (2 + 3) * 4")
    assert r1["ok"] is True and r1["formatted"] == "20"

    r2 = mod.eval_calc_query("round(sin(pi / 2) + e, 4)")
    assert r2["ok"] is True and abs(float(r2["value"]) - 3.7183) < 1e-4

    assert mod.eval_calc_query("hex(255)")["formatted"] == "0xff"
    assert mod.eval_calc_query("bin(10)")["formatted"] == "0b1010"

    assert abs(float(mod.eval_calc_query("100 km to mi")["value"]) - 62.137119) < 0.01
    assert abs(float(mod.eval_calc_query("10 kg to lb")["value"]) - 22.046226) < 0.01
    assert abs(float(mod.eval_calc_query("212 f to c")["value"]) - 100.0) < 1e-4
    assert abs(float(mod.eval_calc_query("2 gb to mb")["value"]) - 2048.0) < 1e-4
    assert abs(float(mod.eval_calc_query("1 tb to gb")["value"]) - 1024.0) < 1e-4
    assert abs(float(mod.eval_calc_query("32 px to rem")["value"]) - 2.0) < 1e-6
    assert abs(float(mod.eval_calc_query("180 deg to rad")["value"]) - 3.14159265) < 1e-5

    # Unsafe AST / injection attempts rejected
    assert mod.eval_calc_query("__import__('os').system('id')")["ok"] is False
    assert mod.eval_calc_query("(1).__class__.__bases__")["ok"] is False
    assert mod.eval_calc_query("2 ** 100000")["ok"] is False


def test_emoji_and_nerd_icon_picker():
    mod = _load_mod("awnix_palette_emoji_mod", PALETTE_BIN)
    assert len(mod.EMOJI_NERD_TABLE) >= 300
    assert mod.parse_query(": rocket") == ("emoji", "rocket")
    hits = mod.search_emoji_picker("rocket")
    assert any(h["glyph"] == "🚀" for h in hits)
    nf_hits = mod.search_emoji_picker("nf-dev-python")
    assert any(h["badge"] == "NERD" and "python" in h["title"].lower() for h in nf_hits)


def test_fast_file_search_and_ranking():
    mod = _load_mod("awnix_palette_files_mod", PALETTE_BIN)
    assert mod.parse_query("/ config") == ("files", "config")
    assert mod.parse_query("~/Downloads") == ("files", "Downloads")
    assert mod.parse_query("file:notes") == ("files", "notes")

    with tempfile.TemporaryDirectory(prefix="awnix-files-") as td:
        root = Path(td)
        (root / "notes_alpha.md").write_text("x", encoding="utf-8")
        (root / ".git").mkdir()
        (root / ".git" / "notes_hidden.md").write_text("y", encoding="utf-8")
        (root / "node_modules").mkdir()
        (root / "node_modules" / "notes_pkg.js").write_text("z", encoding="utf-8")

        with mock.patch("shutil.which", return_value=None):
            hits = mod.search_files("notes", root=root)
        names = {h["title"] for h in hits}
        assert "notes_alpha.md" in names
        assert "notes_hidden.md" not in names
        assert "notes_pkg.js" not in names

        # Files group must rank strictly below Quick Controls / Rolodex / Apps
        cat = [
            {"id": "ctrl-notes", "title": "Notes Control", "subtitle": "notes", "group": "Quick Controls", "kind": "action", "cmd": "true"},
        ]
        _m, _t, groups = mod.search_grouped("notes", cat, file_items=hits)
        labels = [g["label"] for g in groups]
        assert labels.index("Quick Controls") < labels.index("Files")


def test_clipboard_api_parity_and_image_dimensions():
    cmod = _load_mod("awnix_clipboard_test_mod", CLIPBOARD_BIN)
    required = (
        "store_text",
        "copy_text",
        "copy_entry",
        "toggle_pin",
        "delete_entry",
        "clear_history",
        "load_scratchpad",
        "save_scratchpad",
        "list_history",
        "list_notes",
        "sync_screenshots",
        "db_path",
    )
    for fn in required:
        assert hasattr(cmod, fn), f"missing {fn} in awnix-clipboard"

    assert cmod.self_test() == 0

    with tempfile.TemporaryDirectory(prefix="awnix-clip-dim-") as td:
        dd = Path(td)
        fake_png = (
            b"\x89PNG\r\n\x1a\n"
            + struct.pack(">I", 13)
            + b"IHDR"
            + struct.pack(">IIBBBBB", 1280, 720, 8, 2, 0, 0, 0)
            + b"\x00" * 32
        )
        eid = cmod.store_image_bytes(fake_png, label="clip.png", data_dir=dd)
        assert eid is not None
        rows = cmod.list_history(data_dir=dd)
        assert len(rows) == 1
        assert rows[0]["kind"] == "image"
        assert rows[0]["width"] == 1280 and rows[0]["height"] == 720


def test_palette_wave12_catalog_aitherone_and_desktops_clean():
    mod = _load_mod("awnix_palette_cat_mod", PALETTE_BIN)
    for qid in (
        "ctrl-aitherone",
        "ctrl-aitherone-sheets",
        "ctrl-aitherone-slides",
        "ctrl-control-center",
        "ctrl-theme-studio",
        "ctrl-keyhud",
        "ctrl-appify-gui",
        "ctrl-capture",
        "ctrl-install",
        "ctrl-manual",
        "ctrl-doctor",
    ):
        assert any(q["id"] == qid for q in mod.QUICK_CONTROLS), f"missing {qid}"

    legacy_home = "/home/" + "wzns"
    for fname in CLEANED_DESKTOPS:
        p = LINUX_DIR / fname
        txt = p.read_text(encoding="utf-8")
        assert legacy_home not in txt, f"hardcoded legacy home in {fname}"
        assert "Ae" + "ther" not in txt, f"misspelled brand in {fname}"
        assert "\r\n" not in txt, f"CRLF in {fname}"

    assert "\r\n" not in PALETTE_BIN.read_text(encoding="utf-8")
    assert "Ae" + "ther" not in PALETTE_BIN.read_text(encoding="utf-8")
    assert legacy_home not in PALETTE_BIN.read_text(encoding="utf-8")
    assert legacy_home not in CLIPBOARD_BIN.read_text(encoding="utf-8")
