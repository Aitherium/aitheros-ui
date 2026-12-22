"""Focused unit tests for awnix-mmo-hotbar adaptive ranking, heat tiers, and dynamic edge docking."""
from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path
from typing import Any, Dict

import pytest


def _load_hotbar_mod():
    p = Path(__file__).resolve().parent.parent / "awnix-mmo-hotbar"
    spec = importlib.util.spec_from_loader(
        "awnix_mmo_hotbar_mod", importlib.machinery.SourceFileLoader("awnix_mmo_hotbar_mod", str(p))
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _sample_cfg() -> Dict[str, Any]:
    return {
        "apps1": [
            {"key": f"F{i + 1}", "icon": "a", "label": f"App{i + 1}", "cmd": f"app{i + 1}", "match": f"app{i + 1}"}
            for i in range(10)
        ],
        "apps2": [
            {"key": "F1", "icon": "s", "label": "Studio", "cmd": "studio", "match": "studio"},
        ],
        "spirits": [
            {"key": "F1", "icon": "i", "label": "Iris", "cmd": "iris", "match": "iris"},
        ],
    }


def test_frequency_and_recency_decay(tmp_path: Path):
    m = _load_hotbar_mod()
    usage_file = tmp_path / "hotbar-usage.json"
    t0 = 1_700_000_000.0

    # Stale high count (14 days ago) vs recent moderate count (5 minutes ago)
    m._save_hotbar_usage(
        {
            "slot_stale": {"count": 20.0, "last_ts": t0 - 14 * 86400.0, "label": "Stale"},
            "slot_recent": {"count": 5.0, "last_ts": t0 - 300.0, "label": "Recent"},
        },
        path=usage_file,
    )
    u = m._load_hotbar_usage(usage_file)
    sc_stale = m._decayed_score(u["slot_stale"], now=t0)
    sc_recent = m._decayed_score(u["slot_recent"], now=t0)
    assert sc_recent > sc_stale, f"recent ({sc_recent}) should outrank 14d-stale ({sc_stale})"

    # Recording a fresh use persists atomically and increases score
    u2 = m._record_hotbar_use("slot_recent", "Recent", 1.0, now=t0, path=usage_file)
    assert m._decayed_score(u2["slot_recent"], now=t0) > sc_recent


def test_adaptive_ranking_and_pin_preservation():
    m = _load_hotbar_mod()
    cfg = _sample_cfg()
    # Pin App5 at index 4 (F5)
    cfg["apps1"][4]["pinned"] = True
    t0 = 1_700_000_000.0
    usage = {
        "slot_iris": {"count": 12.0, "last_ts": t0 - 60.0, "label": "Iris"},
        "slot_studio": {"count": 8.0, "last_ts": t0 - 120.0, "label": "Studio"},
        "slot_app9": {"count": 5.0, "last_ts": t0 - 180.0, "label": "App9"},
    }

    ranked = m._rank_adaptive_layer1(cfg, usage, adaptive_mode=True, now=t0)
    assert len(ranked) == 10
    # Top frequently used items from other layers (spirits/apps2) are pushed to the front
    assert ranked[0]["label"] == "Iris"
    assert ranked[1]["label"] == "Studio"
    assert ranked[2]["label"] == "App9"
    # Pinned slot stays locked at index 4 (F5)
    assert ranked[4]["label"] == "App5"
    assert ranked[4]["pinned"] is True
    assert ranked[4]["key"] == "F5"

    # Adaptive OFF preserves original manual apps1 order
    manual = m._rank_adaptive_layer1(cfg, usage, adaptive_mode=False, now=t0)
    assert [it["label"] for it in manual[:5]] == ["App1", "App2", "App3", "App4", "App5"]


def test_heat_tier_classification():
    m = _load_hotbar_mod()
    assert m._classify_heat_tier(10.0, 10.0) == "hot"
    assert m._classify_heat_tier(4.0, 10.0) == "warm"
    assert m._classify_heat_tier(1.0, 10.0) == "normal"
    assert m._classify_heat_tier(0.0, 10.0) == "cold"
    # When nobody has usage yet, don't dim everything to cold
    assert m._classify_heat_tier(0.0, 0.0) == "normal"


def test_dynamic_edge_selection_and_hysteresis():
    m = _load_hotbar_mod()
    t0 = 100.0

    # Default dock mode order starts at bottom (auto/top/left/right are opt-in)
    assert m.DOCK_MODES == ("bottom", "auto", "top", "left", "right")
    edge0, _, ch0 = m._choose_dynamic_edge("bottom", {"fullscreen": 1, "at": [0, 0], "size": [1920, 1080]}, (1920, 1080), "bottom", t0, t0 + 5.0, bottom_occluded=True)
    assert edge0 == "bottom" and ch0 is False

    # Manual dock mode overrides auto immediately
    edge, ts, ch = m._choose_dynamic_edge("left", {}, (1920, 1080), "bottom", t0, t0 + 0.1)
    assert edge == "left" and ch is True

    # Auto mode: fullscreen=1 covering bottom -> relocates to top
    fs1 = {"fullscreen": 1, "at": [0, 0], "size": [1920, 1080]}
    edge, ts, ch = m._choose_dynamic_edge("auto", fs1, (1920, 1080), "bottom", 0.0, t0)
    assert edge == "top" and ch is True and ts == t0

    # Hysteresis (< 2.0s): returning to normal window within 1.2s MUST NOT ping-pong back
    norm = {"fullscreen": 0, "at": [100, 100], "size": [900, 600]}
    edge2, ts2, ch2 = m._choose_dynamic_edge("auto", norm, (1920, 1080), edge, ts, t0 + 1.2)
    assert edge2 == "top" and ch2 is False and ts2 == t0

    # Once >= 2.0s elapses, smoothly returns to bottom
    edge3, ts3, ch3 = m._choose_dynamic_edge("auto", norm, (1920, 1080), edge2, ts2, t0 + 2.1)
    assert edge3 == "bottom" and ch3 is True and ts3 == pytest.approx(t0 + 2.1)

    # Bottom occlusion (e.g. dictation pill) relocates to top after cooldown
    edge4, ts4, ch4 = m._choose_dynamic_edge("auto", norm, (1920, 1080), edge3, ts3, t0 + 5.0, bottom_occluded=True)
    assert edge4 == "top" and ch4 is True

    # True fullscreen (fullscreen=2) relocates to right side rail after cooldown
    fs2 = {"fullscreen": 2, "at": [0, 0], "size": [1920, 1080]}
    edge5, _, ch5 = m._choose_dynamic_edge("auto", fs2, (1920, 1080), edge4, ts4, t0 + 8.0)
    assert edge5 == "right" and ch5 is True


def test_hotbar_reserves_exclusive_zone_never_negative():
    m = _load_hotbar_mod()
    assert m.exclusive_zone_for_edge("bottom") == m.BAR_H
    assert m.exclusive_zone_for_edge("top") == m.BAR_H
    assert m.exclusive_zone_for_edge("left") == m.SIDE_RAIL_W
    assert m.exclusive_zone_for_edge("right") == m.SIDE_RAIL_W
    assert m.exclusive_zone_for_edge("bottom") >= 56
    src = (Path(__file__).resolve().parent.parent / "awnix-mmo-hotbar").read_text(encoding="utf-8")
    assert "ls.set_exclusive_zone(win, -1)" not in src
    assert 'ls.set_exclusive_zone(win, exclusive_zone_for_edge("bottom"))' in src
    assert "ls.set_exclusive_zone(win, exclusive_zone_for_edge(e))" in src


def test_adaptive_apps_layer_excludes_keyboard_keys_and_migrates_legacy_slots():
    m = _load_hotbar_mod()
    cfg = _sample_cfg()
    cfg["input2"] = [
        {"key": "F2", "icon": "u", "label": "Up", "cmd": "~/.local/bin/awnix-touch-keys key Up", "match": ""},
        {"key": "F5", "icon": "s", "label": "Space", "cmd": "~/.local/bin/awnix-touch-keys key space", "match": ""},
    ]
    t0 = 1_700_000_000.0
    usage = {
        "slot_space": {"count": 500.0, "last_ts": t0 - 10.0, "label": "Space"},
        "slot_up": {"count": 400.0, "last_ts": t0 - 10.0, "label": "Up"},
    }
    ranked = m._rank_adaptive_layer1(cfg, usage, adaptive_mode=True, now=t0)
    labels = [it["label"] for it in ranked]
    assert "Space" not in labels and "Up" not in labels

    # Stale persisted Web·AGY, foot, and bare chromium-browser slots migrate cleanly
    s_web = {"key": "F2", "label": "Web·AGY", "cmd": "chromium-browser", "match": "chromium-browser", "pinned": True}
    assert m._normalize_slot_cmd(s_web) is True
    assert s_web["cmd"] == "~/.local/bin/awdesk terminal --awsh"
    assert s_web["match"] == "aithershell"
    assert "pinned" not in s_web

    s_term = {"key": "F1", "label": "Terminal", "cmd": "foot", "match": "foot"}
    assert m._normalize_slot_cmd(s_term) is True
    assert s_term["cmd"] == "~/.local/bin/awdesk terminal"
    assert s_term["match"] == "aithershell"

    s_br = {"key": "F4", "label": "Browser", "cmd": "chromium-browser", "match": "chromium-browser"}
    assert m._normalize_slot_cmd(s_br) is True
    assert s_br["cmd"] == "~/.local/bin/awnix-open-browser --aitherbrowser"


def test_hotbar_desk_overlay_filter_keeps_aithershell_and_hides_fairy():
    m = _load_hotbar_mod()
    assert m._is_desk_overlay_window({"class": "Desk", "title": "AitherOS", "workspace": {"name": "special:desk-nudge-muted"}}) is True
    assert m._is_desk_overlay_window({"class": "Desk", "title": "Aither", "workspace": {"name": "1"}}) is True
    assert m._is_desk_overlay_window({"class": "Desk", "title": "AitherShell — Terminal", "workspace": {"name": "1"}}) is False
    assert m._is_desk_overlay_window({"class": "Desk", "title": "Aither Virtual Phone", "workspace": {"name": "1"}}) is False
    assert m._short_label("Desk", "AitherShell — Terminal") == "AitherShell"


