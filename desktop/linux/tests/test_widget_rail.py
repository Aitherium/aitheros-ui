"""Unit tests for awnix-widget-rail live declarative taskbar widget rail."""

from __future__ import annotations

import datetime
import importlib.machinery
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAIL_SCRIPT = ROOT / "awnix-widget-rail"


def _load_rail():
    loader = importlib.machinery.SourceFileLoader("awnix_widget_rail", str(RAIL_SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_empty_config_returns_empty_class(tmp_path: Path) -> None:
    rail = _load_rail()
    out = rail.emit_waybar(tmp_path / "widgets.json")
    assert out["text"] == ""
    assert out["class"] == "empty"


def test_solar_vs_grid_threshold_rules_and_file_json(tmp_path: Path) -> None:
    rail = _load_rail()
    power_file = tmp_path / "power.json"
    power_file.write_text(json.dumps({"house": {"watts": -1420}}), encoding="utf-8")

    cfg = tmp_path / "widgets.json"
    rc = rail.main([
        "--config", str(cfg), "add",
        "--id", "solar-watts",
        "--label", "House Power",
        "--icon", "☀",
        "--kind", "file_json",
        "--path", str(power_file),
        "--json-path", "house.watts",
        "--unit", "W",
        "--rules-json", json.dumps([
            {"lt": 0, "tone": "green", "prefix": "Solar "},
            {"gte": 0, "tone": "red", "prefix": "Grid "},
        ]),
    ])
    assert rc == 0

    wb = rail.emit_waybar(cfg)
    assert wb["class"] == "green"
    assert "Solar -1420W" in wb["text"]

    # Switch to pulling from grid -> turns red immediately
    power_file.write_text(json.dumps({"house": {"watts": 850}}), encoding="utf-8")
    wb2 = rail.emit_waybar(cfg)
    assert wb2["class"] == "red"
    assert "Grid 850W" in wb2["text"]


def test_workday_progress_and_atomic_remove_undo(tmp_path: Path) -> None:
    rail = _load_rail()
    cfg = tmp_path / "widgets.json"
    assert rail.main(["--config", str(cfg), "add", "--id", "workday", "--icon", "◷", "--kind", "workday_progress"]) == 0
    wb = rail.emit_waybar(cfg, now=datetime.datetime(2026, 12, 25, 13, 0))
    assert "50%" in wb["text"]

    assert rail.main(["--config", str(cfg), "remove", "workday"]) == 0
    assert rail.emit_waybar(cfg)["class"] == "empty"

    assert rail.main(["--config", str(cfg), "undo"]) == 0
    assert "50%" in rail.emit_waybar(cfg, now=datetime.datetime(2026, 12, 25, 13, 0))["text"]
