"""TDD regression tests ensuring docked/minimized apps NEVER vanish into an invisible special:hotbar ghost desktop."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
from pathlib import Path
from typing import Any, List
from unittest import mock

LINUX_DIR = Path(__file__).resolve().parents[1]


def _load(name: str, filename: str):
    path = LINUX_DIR / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def _load_jsonc(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    raw = re.sub(r"^\s*//.*$", "", raw, flags=re.M)
    raw = re.sub(r",(\s*[}\]])", r"\1", raw)
    return json.loads(raw)


def test_window_strip_docked_pill_counts_both_hotbar_and_minimized_and_restores_to_real_ws():
    ws = _load("awnix_window_strip_docked_test", "awnix-window-strip")
    assert hasattr(ws, "build_docked_pill_payload"), "awnix-window-strip must expose build_docked_pill_payload"
    assert hasattr(ws, "restore_docked_windows"), "awnix-window-strip must expose restore_docked_windows"

    fake_clients = [
        {"address": "0x1", "class": "foot", "title": "foot", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
        {"address": "0x2", "class": "antigravity", "title": "Antigravity", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
        {"address": "0x3", "class": "chromium-browser", "title": "Docs", "mapped": True, "workspace": {"id": -97, "name": "special:minimized"}},
        {"address": "0x4", "class": "Desk", "title": "Aither spirit", "mapped": True, "workspace": {"id": -96, "name": "special:hotbar"}},
        {"address": "0x5", "class": "foot", "title": "Active Term", "mapped": True, "workspace": {"id": 6, "name": "6"}},
    ]
    fake_mons = [{"name": "eDP-1", "focused": True, "specialWorkspace": {"id": 0, "name": ""}}]

    payload = ws.build_docked_pill_payload(fake_clients, fake_mons)
    assert "3" in payload["text"], f"Expected 3 real docked windows (hotbar+minimized, excluding Desk), got {payload}"
    assert "has-minimized" in (payload["class"] if isinstance(payload["class"], list) else [payload["class"]])
    assert "Antigravity" in payload["tooltip"]

    # If special:hotbar is currently toggled open on screen, flag it clearly so user knows!
    fake_mons_open = [{"name": "eDP-1", "focused": True, "specialWorkspace": {"id": -96, "name": "special:hotbar"}}]
    payload_open = ws.build_docked_pill_payload(fake_clients, fake_mons_open)
    assert "3" in payload_open["text"]
    assert "urgent" in (payload_open["class"] if isinstance(payload_open["class"], list) else [payload_open["class"]])

    # Restoring moves all 3 onto the active real workspace (6) and closes open special:hotbar — NEVER toggles it open!
    calls: List[List[str]] = []

    def fake_run(cmd: List[str], **_kw: Any) -> None:
        calls.append(list(cmd))

    def fake_hypr_json(cmd: str) -> Any:
        if cmd == "clients":
            return fake_clients
        if cmd == "monitors":
            return fake_mons_open
        if cmd == "activeworkspace":
            return {"id": 6, "name": "6"}
        return []

    with mock.patch.object(ws, "_hypr_json", side_effect=fake_hypr_json), \
         mock.patch.object(ws.subprocess, "run", side_effect=fake_run):
        restored = ws.restore_docked_windows(one=False)

    assert restored == 3, f"Expected 3 docked windows restored, got {restored}"
    joined = " ".join(" ".join(c) for c in calls)
    assert "movetoworkspacesilent 6,address:0x1" in joined
    assert "movetoworkspacesilent 6,address:0x2" in joined
    assert "movetoworkspacesilent 6,address:0x3" in joined
    assert "movetoworkspacesilent 6,address:0x4" not in joined, "Ignored Desk fairy must not be moved"
    assert "togglespecialworkspace hotbar" in joined, "Must close open special:hotbar overlay after restoring"


def test_waybar_minimized_uses_docked_pill_and_restore_not_special_toggle():
    for fname in ("waybar-unified.jsonc", "waybar-taskbar.jsonc"):
        cfg = _load_jsonc(LINUX_DIR / fname)
        mod = cfg["custom/minimized"]
        assert "awnix-window-strip docked-pill" in mod["exec"], (
            f"{fname} custom/minimized must use awnix-window-strip docked-pill (covers both special:hotbar & special:minimized)"
        )
        assert "awnix-window-strip restore-docked" in mod["on-click"], (
            f"{fname} custom/minimized click must restore docked apps to a real workspace, never open a ghost special workspace"
        )
        assert "togglespecialworkspace" not in mod["on-click"]


def test_desktop_scrubber_rescues_shelved_stage_cards_to_real_workspace_instead_of_opening_ghost_overlay():
    src = (LINUX_DIR / "awnix-desktop-scrubber").read_text(encoding="utf-8")
    jump_block = src.split("def _jump_to_card(")[1].split("def _close_window(")[0]
    assert 'hypr_dispatch("togglespecialworkspace"' not in jump_block, (
        "Clicking a Shelved/Docked card or window in Mission Overview must restore it onto a REAL numbered workspace, "
        "NEVER toggle special:hotbar open as a phantom ghost desktop!"
    )
    assert "movetoworkspacesilent" in jump_block, (
        "Mission Overview must move docked windows onto a real workspace via movetoworkspacesilent"
    )
