"""Unit tests for AitherOS 3rd UI Mode: 11-verb telescoping Activity Rings, radial IPC, hotbar deck, and layout mode."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import socket
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
RINGS_MOD = LINUX_DIR / "awnix_activity_rings.py"
RADIAL_BIN = LINUX_DIR / "awnix-radial"
HOTBAR_BIN = LINUX_DIR / "awnix-mmo-hotbar"
LAYOUT_BIN = LINUX_DIR / "awnix-layout-mode"


def _load(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_activity_rings_11_verbs_telescoping_depth_and_pop():
    arm = _load("awnix_activity_rings_test", RINGS_MOD)
    nav = arm.ActivityRingNavigator(verbs=arm.load_activity_tree(customer_tenant=False, include_tasks=False))

    verbs = nav.ring1_nodes()
    assert len(verbs) == 11
    assert [v["id"] for v in verbs] == [
        "shop", "create", "research", "news", "watch",
        "listen", "read", "fix", "locate", "social", "finance",
    ]
    assert nav.depth() == 0

    # Focus Watch -> Ring 2 blooms live suggestions + real Rolodex apps
    assert nav.focus_verb("watch") is True
    assert nav.breadcrumb_text() == "Watch"
    r2 = nav.ring2_nodes()
    assert len(r2) >= 4
    assert any(n.get("kind") == "app" for n in r2)

    # Telescope Dive Ring 1 -> Depth 1 (Watch slides into center orb!)
    outcome, node = nav.dive()
    assert outcome == "dived" and node is not None and node["id"] == "watch"
    assert nav.depth() == 1
    assert nav.breadcrumb_text() == "Watch"

    # Telescope Dive Ring 2 -> Depth 2 (Watch › Live Streams)
    outcome2, node2 = nav.dive("watch_live")
    assert outcome2 == "dived" and node2 is not None and node2["id"] == "watch_live"
    assert nav.depth() == 2
    assert nav.breadcrumb_text() == "Watch › Live Streams"
    assert any(n["id"] == "watch_nasa" for n in nav.ring1_nodes())

    # Leaf execution returns ('execute', leaf)
    outcome3, leaf = nav.dive("watch_nasa")
    assert outcome3 == "execute" and leaf is not None and leaf["id"] == "watch_nasa"
    cmd = arm.resolve_node_command(leaf, "watch")
    assert "awnix-palette --ask" in cmd and "WATCH" in cmd

    # Pop back cleanly through breadcrumb stack
    assert nav.pop() is True and nav.depth() == 1
    assert nav.pop() is True and nav.depth() == 0
    assert nav.pop() is False


def test_activity_tasks_and_habit_ranking_offline():
    arm = _load("awnix_activity_rings_tasks_test", RINGS_MOD)
    with tempfile.TemporaryDirectory(prefix="awnix-act-home-") as td:
        fake_home = Path(td)
        t = arm.add_activity_task("Fix ArtCraft crop preset", "fix", due="Today", home=fake_home)
        assert t["verb"] == "fix"

        tree = arm.load_activity_tree(home=fake_home, customer_tenant=False, include_tasks=True)
        fix_verb = next(v for v in tree if v["id"] == "fix")
        assert any(c.get("kind") == "task" and "ArtCraft" in c.get("label", "") for c in fix_verb["children"])

        # Habit scoring promotes repeatedly used item
        arm.record_activity_use("fix_picture", "Fix a Picture", "fix", home=fake_home)
        arm.record_activity_use("fix_picture", "Fix a Picture", "fix", home=fake_home)
        tree2 = arm.load_activity_tree(home=fake_home, customer_tenant=False, include_tasks=False)
        fix_verb2 = next(v for v in tree2 if v["id"] == "fix")
        assert fix_verb2["children"][0]["id"] == "fix_picture"

        # Task deck projection shows 10 F1-F10 slots including the captured task
        nav = arm.ActivityRingNavigator(verbs=tree, home=fake_home)
        nav.focus_verb("fix")
        task_slots = nav.build_deck_slots("tasks")
        assert len(task_slots) == 10
        assert any("ArtCraft" in s["desc"] and s["label"].startswith("Fix ArtCraf") for s in task_slots)
        assert task_slots[9]["action"] == "voice"

        # Completing task removes it from active list
        assert arm.complete_activity_task(t["id"], home=fake_home) is True
        assert arm.load_activity_tasks(home=fake_home) == []


def test_activity_customer_tenant_strips_game_entries():
    arm = _load("awnix_activity_rings_tenant_test", RINGS_MOD)
    with tempfile.TemporaryDirectory(prefix="awnix-act-garg-") as td:
        fake_home = Path(td)
        cfg = fake_home / ".config/awnix"
        cfg.mkdir(parents=True)
        (cfg / "desktop.json").write_text(json.dumps({"tenant": "tnt_garg", "theme": "gargbot"}), encoding="utf-8")
        (cfg / "activity-rings.json").write_text(
            json.dumps({
                "custom_children": {
                    "watch": [
                        {"id": "darkmatters", "label": "Dark Matters", "hint": "RPG", "icon": "⚔", "kind": "app", "cmd": "https://saga.aitherium.com"},
                        {"id": "ctdot_cam", "label": "CTDOT Traffic Cam", "hint": "Live DOT", "icon": "▶", "kind": "prompt", "prompt": "Check DOT cam"},
                    ]
                }
            }),
            encoding="utf-8",
        )
        assert arm.is_customer_tenant(fake_home) is True
        tree = arm.load_activity_tree(home=fake_home)
        watch = next(v for v in tree if v["id"] == "watch")
        ids = {c["id"] for c in watch["children"]}
        assert "darkmatters" not in ids
        assert "ctdot_cam" in ids


def test_radial_activity_ipc_and_hotbar_deck_slots(monkeypatch):
    rad = _load("awnix_radial_act_test", RADIAL_BIN)
    hb = _load("awnix_hotbar_act_test", HOTBAR_BIN)
    arm = _load("awnix_activity_rings_ipc_test", RINGS_MOD)

    assert rad.parse_daemon_command("activity watch") == ("activity", "watch")
    assert rad.parse_daemon_command("activity") == ("activity", None)

    received = []
    with tempfile.TemporaryDirectory(prefix="awnix-rad-act-") as td:
        monkeypatch.setenv("XDG_RUNTIME_DIR", td)
        sock_path = Path(td) / "awnix-radial.sock"
        srv = rad.RadialSocketServer(lambda a, arg: received.append((a, arg)), sock_path=sock_path)
        srv.start()
        try:
            with mock.patch.object(rad, "_run_radial", side_effect=AssertionError("must use daemon socket")):
                assert rad.main(["awnix-radial", "--mode", "activity", "--verb", "create"]) == 0
                assert rad.main(["awnix-radial", "--activity"]) == 0
            assert received == [("activity", "create"), ("activity", None)]
        finally:
            srv.stop()

    # Verify MMO hotbar builds 10 Activity deck slots & flips vertically across 3 sub-decks
    nav = arm.ActivityRingNavigator()
    nav.focus_verb("create")
    exported = nav.export_state(active=True)
    slots = hb.build_activity_deck_slots(exported)
    assert len(slots) == 10
    assert slots[8]["action"] == "flip_deck"
    assert slots[9]["action"] == "voice"

    # Real Apps deck (deck 3/3) surfaces ArtCraft / Iris / AitherOne / Code Forge
    nav.flip_deck(2)
    assert nav.deck_mode() == "apps"
    app_slots = hb.build_activity_deck_slots(nav.export_state(active=True))
    assert len(app_slots) == 10
    assert any("ArtCraft" in s["label"] for s in app_slots)

    # Notify hotbar over Unix socket succeeds cleanly
    with tempfile.TemporaryDirectory(prefix="awnix-hb-act-") as td:
        hb_sock = Path(td) / "awnix-mmo-hotbar.sock"
        got = []
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(hb_sock))
        s.listen(2)

        def _serve():
            c, _ = s.accept()
            got.append(c.recv(8192).decode("utf-8"))
            c.sendall(b'{"ok":true}\n')
            c.close()
            s.close()

        t = threading.Thread(target=_serve, daemon=True)
        t.start()
        assert arm.notify_hotbar_activity(exported, sock_path=hb_sock) is True
        t.join(timeout=2.0)
        assert any('"activity_update"' in m and '"create"' in m for m in got)


def test_layout_mode_supports_activity_tier(monkeypatch):
    lm = _load("awnix_layout_act_test", LAYOUT_BIN)
    assert "activity" in lm.VALID_MODES
    with tempfile.TemporaryDirectory(prefix="awnix-lm-") as td:
        monkeypatch.setattr(lm, "STATE_FILE", Path(td) / "layout-mode.json")
        with mock.patch.object(lm, "apply_cascade", return_value=2), \
             mock.patch.object(lm, "_osd"), \
             mock.patch.object(lm.subprocess, "Popen") as mock_popen:
            res = lm.set_mode("activity", announce=False)
            assert res["mode"] == "activity"
            assert res["ui_tier"] == "activity"
            assert lm._load_mode() == "activity"
            assert any("--mode" in call.args[0] and "activity" in call.args[0] for call in mock_popen.call_args_list)


def test_hotbar_activity_pip_moves_across_verbs_and_no_dead_task_app_slots():
    arm = _load("awnix_activity_rings_pip_test", RINGS_MOD)
    hb = _load("awnix_hotbar_pip_test", HOTBAR_BIN)

    pips = [
        hb._activity_verb_pip_index({"verb": v}, 10)
        for v in ("shop", "create", "research", "news", "watch", "social")
    ]
    assert pips == [1, 2, 3, 4, 5, 10], f"expected pip dot to track verb index, got {pips}"

    nav = arm.ActivityRingNavigator(verbs=arm.load_activity_tree(customer_tenant=False, include_tasks=False))
    for verb_id in ("create", "research", "shop"):
        nav.focus_verb(verb_id)
        for mode in ("tasks", "apps"):
            slots = nav.build_deck_slots(mode)
            assert len(slots) == 10
            live_content = [s for s in slots[:8] if s["action"] != "noop"]
            assert len(live_content) >= 5, f"{verb_id}/{mode} had too many empty slots: {slots[:8]}"
