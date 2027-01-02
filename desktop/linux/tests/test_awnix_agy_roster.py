"""Regression tests for awnix_agy_roster, awnix-palette AGY Agents group, and awnix-mmo-hotbar URLs."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path
from typing import Any, Dict

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
ROSTER_PATH = LINUX_DIR / "awnix_agy_roster.py"
PALETTE_PATH = LINUX_DIR / "awnix-palette"
HOTBAR_PATH = LINUX_DIR / "awnix-mmo-hotbar"


def _load_module(name: str, path: Path):
    if str(LINUX_DIR) not in sys.path:
        sys.path.insert(0, str(LINUX_DIR))
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


EXPECTED_CANONICAL_WORKBENCHES: Dict[str, Dict[str, str]] = {
    "aither": {"url": "https://aitherium.com/agy", "icon": "aither-agy", "dept": "executive", "desktop": "awnix-agy-aither.desktop"},
    "atlas": {"url": "https://aitherium.com/atlas", "icon": "aither-atlas", "dept": "executive", "desktop": "awnix-agy-atlas.desktop"},
    "themis": {"url": "https://aitherium.com/themis", "icon": "aither-themis", "dept": "executive", "desktop": "awnix-agy-themis.desktop"},
    "lyra": {"url": "https://aitherium.com/lyra", "icon": "aither-lyra", "dept": "research", "desktop": "awnix-agy-lyra.desktop"},
    "vera": {"url": "https://aitherium.com/vera", "icon": "aither-vera", "dept": "research", "desktop": "awnix-agy-vera.desktop"},
    "iris": {"url": "https://eusyra.com", "icon": "aither-eusyra", "dept": "growth", "desktop": "awnix-agy-eusyra.desktop"},
    "hera": {"url": "https://aitherium.com/hera", "icon": "aither-hera", "dept": "growth", "desktop": "awnix-agy-hera.desktop"},
    "saga": {"url": "https://aitherium.com/saga", "icon": "aither-saga", "dept": "growth", "desktop": "awnix-agy-saga.desktop"},
    "plutus": {"url": "https://aitherium.com/plutus", "icon": "aither-plutus", "dept": "revenue", "desktop": "awnix-agy-plutus.desktop"},
    "prospero": {"url": "https://aitherium.com/prospero", "icon": "aither-prospero", "dept": "revenue", "desktop": "awnix-agy-prospero.desktop"},
    "demiurge": {"url": "https://aitherium.com/demiurge", "icon": "aither-demiurge", "dept": "engineering", "desktop": "awnix-agy-demiurge.desktop"},
    "hydra": {"url": "https://aitherium.com/hydra", "icon": "aither-hydra", "dept": "engineering", "desktop": "awnix-agy-hydra.desktop"},
    "athena": {"url": "https://aitherium.com/microsec", "icon": "aither-athena", "dept": "security", "desktop": "awnix-agy-athena.desktop"},
    "prometheus": {"url": "https://aitherium.com/prometheus", "icon": "aither-prometheus", "dept": "security", "desktop": "awnix-agy-prometheus.desktop"},
}


def test_canonical_14_agy_workbenches_and_metadata():
    roster = _load_module("awnix_agy_roster_test_mod", ROSTER_PATH)

    assert len(roster.AGY_DEPARTMENTS) == 6
    assert len(roster.AGY_WORKBENCHES) == 14
    by_id = {entry["id"]: entry for entry in roster.AGY_WORKBENCHES}
    assert set(by_id) == set(EXPECTED_CANONICAL_WORKBENCHES)

    core_packs = [e for e in roster.AGY_WORKBENCHES if e["is_core_pack"]]
    assert len(core_packs) == 12
    assert by_id["aither"]["is_core_pack"] is False
    assert by_id["themis"]["is_core_pack"] is False
    assert by_id["plutus"]["auth_policy"] == "owner_gated"
    assert len(roster.list_agy_workbenches(include_owner_gated=False)) == 13

    for aid, exp in EXPECTED_CANONICAL_WORKBENCHES.items():
        entry = by_id[aid]
        assert entry["url"] == exp["url"], f"{aid}: wrong url {entry['url']}"
        assert entry["icon"] == exp["icon"], f"{aid}: wrong icon {entry['icon']}"
        assert entry["department"] == exp["dept"], f"{aid}: wrong department {entry['department']}"
        assert entry["desktop_filename"] == exp["desktop"], f"{aid}: wrong desktop filename"
        assert entry["pack_install_cmd"] == f"adk hire {aid}"
        assert entry["a2a_card_url"] == f"https://www.openaw.org/.well-known/a2a/aitherium/{aid}/agent.json"
        assert entry["openaw_workforce_url"] == f"https://www.openaw.org/workforce?agent={aid}"

    assert roster.AGY_WORKFORCE_HUB["url"] == "https://aitherium.com/agents"
    assert roster.AGY_WORKFORCE_HUB["icon"] == "aither-agy"


def test_sub_agent_aliases_and_iris_folded_into_eusyra():
    roster = _load_module("awnix_agy_roster_alias_mod", ROSTER_PATH)

    # Iris + Eusyra consolidation
    for alias in ("iris", "iris media studio", "iris-media-studio", "eusyra", "eusyra studio", "umbra"):
        hits = roster.resolve_agy_agent(alias)
        assert hits and hits[0]["id"] == "iris", f"alias {alias!r} failed -> {hits}"
        assert hits[0]["url"] == "https://eusyra.com"
        assert hits[0]["icon"] == "aither-eusyra"

    # Specialist sub-agent mappings
    assert [a["id"] for a in roster.resolve_agy_agent("chaos")] == ["athena"]
    assert roster.get_agy_agent("chaos")["url"] == "https://aitherium.com/microsec"
    assert roster.get_agy_agent("microsec")["id"] == "athena"

    for alias in ("apollo", "terra", "aeros"):
        assert [a["id"] for a in roster.resolve_agy_agent(alias)] == ["prometheus"]
        assert roster.get_agy_agent(alias)["url"] == "https://aitherium.com/prometheus"

    assert [a["id"] for a in roster.resolve_agy_agent("ignis")] == ["hydra", "demiurge"]
    assert [a["id"] for a in roster.resolve_agy_agent("civic")] == ["atlas", "themis"]
    assert [a["id"] for a in roster.resolve_agy_agent("code")] == ["demiurge"]
    assert [a["id"] for a in roster.resolve_agy_agent("homeos")] == ["aither"]
    assert [a["id"] for a in roster.resolve_agy_agent("agy")] == ["aither"]


def test_sync_agy_desktop_entries_idempotent_and_folds_iris_duplicate(tmp_path: Path):
    roster = _load_module("awnix_agy_roster_sync_mod", ROSTER_PATH)
    pal = _load_module("awnix_palette_sync_test_mod", PALETTE_PATH)

    # Pre-seed duplicate standalone iris launchers that must be folded/cleaned
    (tmp_path / "iris-media-studio.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Iris Media Studio\nExec=awnix-iris\nIcon=applications-graphics\n",
        encoding="utf-8",
    )
    (tmp_path / "awnix-ext-iris-media-studio.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Iris Media Studio\nExec=awnix-iris\n",
        encoding="utf-8",
    )
    (tmp_path / "awnix-agy-iris.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Old Iris\nExec=awnix-iris\n",
        encoding="utf-8",
    )

    res1 = roster.sync_agy_desktop_entries(tmp_path, refresh_db=False)
    assert res1["ok"] is True
    assert res1["count"] == 14
    assert len(res1["written"]) == 14
    assert res1["unchanged"] == []
    assert "iris-media-studio.desktop" in res1["folded"]
    assert "awnix-ext-iris-media-studio.desktop" in res1["folded"]
    assert "awnix-agy-iris.desktop" in res1["removed"]
    assert not (tmp_path / "awnix-agy-iris.desktop").exists()

    # Check every generated .desktop file is clean, portable, and launches via awnix-open-app <url> aither-*
    for aid, exp in EXPECTED_CANONICAL_WORKBENCHES.items():
        fp = tmp_path / exp["desktop"]
        assert fp.is_file(), f"missing {fp.name}"
        raw = fp.read_text(encoding="utf-8")
        assert "\r" not in raw
        assert "/home/wzns" not in raw
        assert "Aether" not in raw
        assert f"Exec=awnix-open-app {exp['url']} {exp['icon']}" in raw
        assert f"Icon={exp['icon']}" in raw
        assert f"X-Awnix-AGY-Id={aid}" in raw

    eusyra_raw = (tmp_path / "awnix-agy-eusyra.desktop").read_text(encoding="utf-8")
    assert "https://eusyra.com" in eusyra_raw
    kw_line = next(ln for ln in eusyra_raw.splitlines() if ln.startswith("Keywords="))
    kw_tokens = {tok.strip().lower() for tok in kw_line.split("=", 1)[1].split(";") if tok.strip()}
    assert {"eusyra", "iris", "iris media studio", "umbra"} <= kw_tokens

    # Duplicate standalone Iris launchers are hidden via NoDisplay=true
    for dup_name in ("iris-media-studio.desktop", "awnix-ext-iris-media-studio.desktop"):
        dup_txt = (tmp_path / dup_name).read_text(encoding="utf-8")
        assert "NoDisplay=true" in dup_txt

    # Second run is strictly idempotent (zero rewrites!)
    res2 = roster.sync_agy_desktop_entries(tmp_path, refresh_db=False)
    assert res2["ok"] is True
    assert res2["written"] == []
    assert len(res2["unchanged"]) == 14
    assert res2["folded"] == []
    assert res2["removed"] == []

    # XDG desktop loader sees all 14 AGY launchers and skips folded iris-media-studio.desktop
    parsed_apps = pal.load_desktop_apps(app_dirs=[tmp_path])
    parsed_ids = {a["id"] for a in parsed_apps}
    assert "app:iris-media-studio" not in parsed_ids
    assert "app:awnix-ext-iris-media-studio" not in parsed_ids
    assert "app:awnix-agy-eusyra" in parsed_ids
    assert len([a for a in parsed_apps if a["id"].startswith("app:awnix-agy-")]) == 14


def test_awnix_palette_exposes_first_class_agy_agents_group(tmp_path: Path):
    roster = _load_module("awnix_agy_roster_pal_mod", ROSTER_PATH)
    pal = _load_module("awnix_palette_agy_test_mod", PALETTE_PATH)

    roster.sync_agy_desktop_entries(tmp_path, refresh_db=False)
    cat = pal.build_catalog(
        app_dirs=[tmp_path],
        rolodex_cfg_dir=tmp_path / "rolodex",
        include_bundled_extensions=False,
    )

    agy_items = [it for it in cat if it.get("group") == "AGY Agents"]
    assert len(agy_items) == 15  # 14 canonical workbenches + AGY Workforce Hub
    by_agy_id = {it["agy_id"]: it for it in agy_items}
    assert set(EXPECTED_CANONICAL_WORKBENCHES).issubset(set(by_agy_id))
    assert "workforce-hub" in by_agy_id
    assert by_agy_id["workforce-hub"]["url"] == "https://aitherium.com/agents"

    # Managed awnix-agy-*.desktop files do NOT create duplicate rows in "Apps"
    dup_apps = [it for it in cat if it.get("group") == "Apps" and str(it.get("id") or "").startswith("app:awnix-agy-")]
    assert dup_apps == []

    # Every agent and sub-agent alias resolves to the right AGY Agents entry in Super+Space search
    alias_expectations = {
        "iris": ("iris", "https://eusyra.com"),
        "iris media studio": ("iris", "https://eusyra.com"),
        "umbra": ("iris", "https://eusyra.com"),
        "eusyra": ("iris", "https://eusyra.com"),
        "chaos": ("athena", "https://aitherium.com/microsec"),
        "microsec": ("athena", "https://aitherium.com/microsec"),
        "apollo": ("prometheus", "https://aitherium.com/prometheus"),
        "terra": ("prometheus", "https://aitherium.com/prometheus"),
        "aeros": ("prometheus", "https://aitherium.com/prometheus"),
        "ignis": ("hydra", "https://aitherium.com/hydra"),
        "civic": ("atlas", "https://aitherium.com/atlas"),
        "code": ("demiurge", "https://aitherium.com/demiurge"),
        "workforce": ("workforce-hub", "https://aitherium.com/agents"),
        "plutus": ("plutus", "https://aitherium.com/plutus"),
        "prospero": ("prospero", "https://aitherium.com/prospero"),
        "themis": ("themis", "https://aitherium.com/themis"),
        "lyra": ("lyra", "https://aitherium.com/lyra"),
    }
    for query, (exp_id, exp_url) in alias_expectations.items():
        _mode, _term, groups = pal.search_grouped(query, cat, recent_scores={})
        agy_group = next((g for g in groups if g["label"] == "AGY Agents"), None)
        assert agy_group is not None, f"query {query!r} missing 'AGY Agents' group"
        matched = [it for it in agy_group["items"] if it.get("agy_id") == exp_id]
        assert matched, f"query {query!r} did not find agy_id={exp_id!r} in {[i.get('agy_id') for i in agy_group['items']]}"
        assert matched[0]["url"] == exp_url
        assert exp_url in matched[0]["cmd"]

    # ignis matches BOTH hydra and demiurge; civic matches BOTH atlas and themis
    _, _, ignis_g = pal.search_grouped("ignis", cat, recent_scores={})
    ignis_ids = {it["agy_id"] for g in ignis_g if g["label"] == "AGY Agents" for it in g["items"]}
    assert {"hydra", "demiurge"} <= ignis_ids

    _, _, civic_g = pal.search_grouped("civic", cat, recent_scores={})
    civic_ids = {it["agy_id"] for g in civic_g if g["label"] == "AGY Agents" for it in g["items"]}
    assert {"atlas", "themis"} <= civic_ids

    # Typing 'iris', 'iris media studio', 'umbra', 'chaos', 'apollo' puts canonical AGY workbench #1!
    for q, exp_url in (
        ("iris", "https://eusyra.com"),
        ("iris media studio", "https://eusyra.com"),
        ("umbra", "https://eusyra.com"),
        ("chaos", "https://aitherium.com/microsec"),
        ("apollo", "https://aitherium.com/prometheus"),
        ("workforce", "https://aitherium.com/agents"),
    ):
        top = pal.headless_search(q, recent_scores={})
        assert top and top[0].get("group") == "AGY Agents", f"expected AGY Agents #1 for {q!r}, got {top[:2]}"
        assert top[0].get("url") == exp_url, f"expected {exp_url} #1 for {q!r}, got {top[0]}"


def test_awnix_mmo_hotbar_has_zero_legacy_agent_urls_and_migrates_saved_slots():
    raw_hotbar = HOTBAR_PATH.read_text(encoding="utf-8")
    assert "app.aitherium.com/workspace/agents" not in raw_hotbar
    assert "lyra.aitherium.com/lyra" not in raw_hotbar

    hb = _load_module("awnix_mmo_hotbar_agy_test_mod", HOTBAR_PATH)

    # All canonical AGY Workbench URLs are present across hotbar banks & adaptive pool
    all_cmds = [
        str(slot.get("cmd") or "")
        for slots in hb.DEFAULT_PAGES.values()
        for slot in slots
    ] + [str(sk.get("cmd") or "") for sk in hb.ADAPTIVE_SKILL_POOL]
    joined = "\n".join(all_cmds)
    assert "app.aitherium.com/workspace/agents" not in joined
    assert "lyra.aitherium.com/lyra" not in joined

    for expected_url in (
        "https://aitherium.com/demiurge",
        "https://aitherium.com/atlas",
        "https://aitherium.com/lyra",
        "https://aitherium.com/vera",
        "https://aitherium.com/hera",
        "https://aitherium.com/saga",
        "https://aitherium.com/themis",
        "https://aitherium.com/plutus",
        "https://aitherium.com/prospero",
        "https://aitherium.com/hydra",
        "https://aitherium.com/microsec",
        "https://aitherium.com/prometheus",
        "https://aitherium.com/agy",
        "https://aitherium.com/agents",
        "https://eusyra.com",
    ):
        assert expected_url in joined, f"missing canonical URL {expected_url} in awnix-mmo-hotbar"

    # Saved legacy slots auto-migrate cleanly on load via _normalize_slot_cmd
    legacy_cases = [
        (
            {"label": "Demiurge", "cmd": "~/.local/bin/awnix-open-app 'https://app.aitherium.com/workspace/agents/demiurge?embed=1&host=os'"},
            "https://aitherium.com/demiurge",
            "aither-demiurge",
        ),
        (
            {"label": "Atlas", "cmd": "~/.local/bin/awnix-open-app 'https://app.aitherium.com/workspace/agents/atlas?embed=1&host=os'"},
            "https://aitherium.com/atlas",
            "aither-atlas",
        ),
        (
            {"label": "Lyra", "cmd": "~/.local/bin/awnix-open-app 'https://lyra.aitherium.com/lyra?embed=1&host=os'"},
            "https://aitherium.com/lyra",
            "aither-lyra",
        ),
        (
            {"label": "Vera", "cmd": "~/.local/bin/awnix-open-app 'https://app.aitherium.com/workspace/agents/vera?embed=1&host=os'"},
            "https://aitherium.com/vera",
            "aither-vera",
        ),
        (
            {"label": "Hera", "cmd": "~/.local/bin/awnix-open-app 'https://app.aitherium.com/workspace/agents/hera?embed=1&host=os'"},
            "https://aitherium.com/hera",
            "aither-hera",
        ),
        (
            {"label": "Iris", "cmd": "~/.local/bin/awnix-open-app 'https://aitherium.com/iris'"},
            "https://eusyra.com",
            "aither-eusyra",
        ),
        (
            {"label": "Saga", "cmd": "chromium-browser --app=https://saga.aitherium.com/?view=creative&embed=1"},
            "https://aitherium.com/saga",
            "aither-saga",
        ),
    ]
    for slot_in, exp_url, exp_icon in legacy_cases:
        slot = dict(slot_in)
        changed = hb._normalize_slot_cmd(slot)
        assert changed is True, f"expected migration for {slot_in}"
        assert exp_url in slot["cmd"]
        assert exp_icon in slot["cmd"]

    # Customer tenant hygiene also sanitizes canonical https://aitherium.com/saga
    saga_slot = {"label": "Saga", "cmd": "~/.local/bin/awnix-open-app 'https://aitherium.com/saga' aither-saga", "match": ""}
    assert hb.sanitize_slot_for_tenant(saga_slot, customer_tenant=True, portal_url="") is True
    assert "aitherium.com/saga" not in saga_slot["cmd"]


def test_roster_module_hygiene():
    raw = ROSTER_PATH.read_text(encoding="utf-8")
    assert "\r" not in raw
    assert "Aether" not in raw
    assert "/home/wzns" not in raw
