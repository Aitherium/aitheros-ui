"""Unit tests for 120fps awnix-magnify Loupe & adaptive MMO Hotbar middle-deck integration."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import socket
import sys
import tempfile
import threading
from pathlib import Path


LINUX_DIR = Path(__file__).resolve().parent.parent
MAG_BIN = LINUX_DIR / "awnix-magnify"
HOTBAR_BIN = LINUX_DIR / "awnix-mmo-hotbar"
USER_CONF = LINUX_DIR / "awnix-user.conf"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_magnify_cursorpos_bgra_and_subrect_pan_math():
    mag = _load("awnix_magnify_test", MAG_BIN)

    assert mag.parse_cursorpos("1280, 720") == (1280, 720)
    assert mag.parse_cursorpos("bad") is None

    rgb = bytes([10, 20, 30, 200, 150, 100] * 2)
    bgra = mag.rgb24_to_bgra(rgb, 2, 2)
    raw = bgra.tobytes() if hasattr(bgra, "tobytes") else bytes(bgra)
    assert len(raw) == 16
    assert raw[0:4] == bytes([30, 20, 10, 255])
    assert raw[4:8] == bytes([100, 150, 200, 255])

    # Panning cursor right shifts src_px_x smoothly right inside padded capture
    sx1, sy1, x1, y1 = mag.compute_loupe_subrect(480, 400, 280, 2.0, 300, 220, 350, 350, 700, 700)
    sx2, sy2, x2, y2 = mag.compute_loupe_subrect(520, 400, 280, 2.0, 300, 220, 350, 350, 700, 700)
    assert sx1 == sx2 > 0 and sy1 == sy2 > 0
    assert x2 > x1 and y1 == y2


def test_magnify_hotbar_detection_and_floating_hud_suppression():
    mag = _load("awnix_magnify_hud_test", MAG_BIN)
    with tempfile.TemporaryDirectory(prefix="awnix-hb-") as td:
        sock_p = Path(td) / "awnix-mmo-hotbar.sock"
        assert mag._hotbar_is_running(sock_p) is False

        received = []
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_p))
        srv.listen(4)

        def _serve():
            for _ in range(2):
                c, _ = srv.accept()
                received.append(c.recv(1024).decode("utf-8"))
                c.sendall(b'{"ok":true}\n')
                c.close()
            srv.close()

        t = threading.Thread(target=_serve, daemon=True)
        t.start()

        assert mag._hotbar_is_running(sock_p) is True
        assert mag._notify_hotbar({"active": True, "zoom": 2.0, "mode": "loupe"}, sock_p) is True
        t.join(timeout=2.0)
        assert any("magnify_update" in m and '"loupe"' in m for m in received)


def test_mmo_hotbar_adaptive_magnify_deck_slots_and_noanim_rule():
    hb = _load("awnix_hotbar_mag_test", HOTBAR_BIN)
    slots = hb.build_magnify_deck_slots(
        {"active": True, "zoom": 3.0, "mode": "loupe", "frozen": True, "loupe_size": 360, "loupe_size_label": "L"}
    )
    assert len(slots) == 10
    assert [s["action"] for s in slots] == ["out", "cycle", "in", "loupe", "size", "freeze", "read", "copy", "ask_ai", "reset"]
    assert slots[1]["label"] == "3.0×" and slots[1]["active"] is True
    assert slots[3]["label"] == "Loupe" and slots[3]["active"] is True
    assert slots[4]["label"] == "Size L"
    assert slots[5]["label"] == "Frozen" and slots[5]["active"] is True
    assert slots[9]["label"] == "Exit"

    assert "layerrule = noanim, awnix-magnify-loupe" in USER_CONF.read_text(encoding="utf-8")
