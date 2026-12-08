"""Parity tests for tokens/hotbar-manifest.json <-> awnix-mmo-hotbar (and D:\\desk if present)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
MANIFEST_PATH = REPO_ROOT / "tokens" / "hotbar-manifest.json"


def _load_hotbar_mod():
    p = Path(__file__).resolve().parent.parent / "awnix-mmo-hotbar"
    spec = importlib.util.spec_from_loader(
        "awnix_mmo_hotbar_manifest_mod", importlib.machinery.SourceFileLoader("awnix_mmo_hotbar_manifest_mod", str(p))
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hotbar_manifest_schema_valid():
    assert MANIFEST_PATH.is_file(), f"missing {MANIFEST_PATH}"
    data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    assert data["version"] == 1

    left = data["left_wing"]
    assert [it["label"] for it in left] == ["Dictate", "Read", "Magnify"]
    for it in left:
        for req in ("id", "label", "icon", "color", "tooltip", "linux_cmd", "win_cmd"):
            assert it.get(req), f"left_wing item missing {req}: {it}"

    apps1 = data["layers"]["apps_1"]
    assert [it["label"] for it in apps1] == [
        "AGY", "CmdCtr", "awsh", "Browser", "Strata", "Iris", "Draw", "Snip", "Radial", "Rolodex"
    ]
    apps2 = data["layers"]["apps_2"]
    assert [it["label"] for it in apps2] == [
        "AitherChat", "Eusyra", "MediaForge", "Pulse", "openAW", "Artcraft", "CtrlCtr", "Audio", "Notes", "Clip"
    ]
    for it in apps1 + apps2:
        for req in ("key", "id", "label", "icon", "color", "linux_cmd", "win_cmd"):
            assert it.get(req), f"layer item missing {req}: {it}"

    rw = data["right_wing"]
    for grp in ("CODE", "WEB", "MEDIA", "OPS"):
        assert grp in rw and len(rw[grp]) == 4
    assert [it["label"] for it in rw["CODE"]] == ["AgentDo", "CodeFix", "6-Pillars", "Copilot"]


def test_awnix_mmo_hotbar_matches_manifest():
    data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    m = _load_hotbar_mod()
    loaded = m._load_hotbar_manifest()
    assert loaded is not None and loaded.get("version") == 1

    assert [it["label"] for it in m.DEFAULT_PAGES["apps1"]] == [it["label"] for it in data["layers"]["apps_1"]]
    assert [it["label"] for it in m.DEFAULT_PAGES["apps2"]] == [it["label"] for it in data["layers"]["apps_2"]]
    assert m.DEFAULT_LEFT_WING_PAGES[0] == [it["id"] for it in data["left_wing"]]
    assert m.DOMAIN_WING_ORDER["code"][:4] == [it["id"] for it in data["right_wing"]["CODE"]]

    # If Windows D:\desk has a vendored copy, assert strict parity on shared fields/slots
    # while allowing Windows's intentional apps_2[3] (AitherOne) and apps_2[9] (Dreams).
    win_vendor = Path("/var/mnt/d/desk/vendor/hotbar-manifest.json")
    if win_vendor.is_file():
        win_data = json.loads(win_vendor.read_text(encoding="utf-8"))
        assert win_data["version"] == data["version"]
        assert win_data["left_wing"] == data["left_wing"]
        assert win_data["layers"]["apps_1"] == data["layers"]["apps_1"]
        assert win_data["right_wing"] == data["right_wing"]
        win_apps2 = win_data["layers"]["apps_2"]
        linux_apps2 = data["layers"]["apps_2"]
        assert len(win_apps2) == len(linux_apps2)
        for idx, (w_slot, l_slot) in enumerate(zip(win_apps2, linux_apps2)):
            if idx == 3:
                assert (w_slot.get("id"), w_slot.get("label")) == ("slot_aitherone", "AitherOne")
            elif idx == 9:
                assert (w_slot.get("id"), w_slot.get("label")) == ("slot_dreams", "Dreams")
            else:
                assert w_slot == l_slot, f"apps_2[{idx}] diverged: {w_slot} != {l_slot}"
