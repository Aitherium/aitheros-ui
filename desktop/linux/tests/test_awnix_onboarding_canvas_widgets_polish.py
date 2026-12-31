"""Headless verification suite for Wave 2C-2:
- Unified Cross-Tier Onboarding Sync (awnix-oobe + oobe-web/oobe.js)
- Obsidian DarkGlass polish & perf on awnix-desktop-canvas, awnix-widget-rail, awnix-mmo-hotbar
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import py_compile
import re
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

LINUX_DIR = Path(__file__).resolve().parent.parent
OOBE_SCRIPT = LINUX_DIR / "awnix-oobe"
OOBE_WEB_DIR = LINUX_DIR / "oobe-web"
CANVAS_SCRIPT = LINUX_DIR / "awnix-desktop-canvas"
WIDGET_RAIL_SCRIPT = LINUX_DIR / "awnix-widget-rail"
HOTBAR_SCRIPT = LINUX_DIR / "awnix-mmo-hotbar"
UPRIZE_DESKTOP_SCRIPT = LINUX_DIR / "awnix-uprize-desktop"

ALLOWED_RADII_PX = {0, 6, 8, 12, 16, 999}
BORDER_RADIUS_RE = re.compile(r"border-radius\s*:\s*([^;{}]+)")
PX_VALUE_RE = re.compile(r"(\d+(?:\.\d+)?)px")


def _load_script(name: str, path: Path) -> Any:
    os.environ["AWNIX_HEADLESS_TEST_GUARD"] = "1"
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _assert_strict_radii(css_text: str, label: str) -> None:
    found = 0
    for match in BORDER_RADIUS_RE.finditer(css_text):
        val = match.group(1).strip()
        for px_m in PX_VALUE_RE.finditer(val):
            found += 1
            num = float(px_m.group(1))
            assert int(num) == num and int(num) in ALLOWED_RADII_PX, (
                f"{label} uses non-canonical border-radius '{px_m.group(0)}' in '{val}'"
            )
    assert found > 0, f"{label} expected border-radius declarations"


def _assert_gtk4_css_parses(css_bytes: bytes, label: str) -> None:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk
    except Exception:
        pytest.skip("GTK4 introspection unavailable")

    provider = Gtk.CssProvider()
    errors: list[str] = []

    def _on_error(_prov: Any, section: Any, err: Any) -> None:
        errors.append(f"{section}: {err}")

    provider.connect("parsing-error", _on_error)
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(css_bytes.decode("utf-8"))
    else:
        provider.load_from_data(css_bytes)
    assert not errors, f"GTK4 CSS parse errors in {label}: {errors}"


# ---------------------------------------------------------------------------
# 1. Unified Cross-Tier Onboarding Sync (awnix-oobe + oobe-web)
# ---------------------------------------------------------------------------


def test_oobe_malloc_arena_and_lean_webkit() -> None:
    src = OOBE_SCRIPT.read_text(encoding="utf-8")
    assert 'os.environ.setdefault("MALLOC_ARENA_MAX", "2")' in src
    assert "MemoryPressureSettings" in src
    assert "DOCUMENT_VIEWER" in src
    assert "set_enable_page_cache(False)" in src
    assert "ONBOARDING_STATE_SCHEMA = 1" in src


def test_oobe_onboarding_tier_normalization() -> None:
    mod = _load_script("awnix_oobe_sync_test", OOBE_SCRIPT)
    assert mod.normalize_onboarding_tier("hearth") == "hearth"
    assert mod.normalize_onboarding_tier("HomeOS") == "hearth"
    assert mod.normalize_onboarding_tier("seed") == "hearth"
    assert mod.normalize_onboarding_tier("aitheros") == "aitheros"
    assert mod.normalize_onboarding_tier("pro") == "aitheros"
    assert mod.normalize_onboarding_tier("uprizeos") == "uprizeos"
    assert mod.normalize_onboarding_tier("upriseos") == "uprizeos"
    assert mod.normalize_onboarding_tier("business") == "uprizeos"
    assert mod.normalize_onboarding_tier("server") == "uprizeos"
    assert mod.normalize_onboarding_tier("fairies") == "fairies"
    assert mod.normalize_onboarding_tier("hpc") == "fairies"
    assert mod.normalize_onboarding_tier("unknown-tier") == "hearth"


def test_oobe_onboarding_state_migration_union_merge_and_should_run(tmp_path: Path) -> None:
    mod = _load_script("awnix_oobe_state_test", OOBE_SCRIPT)

    # Fresh directory: should run OOBE, empty schema v1 state
    assert mod.should_run_oobe(cfg_dir=tmp_path) is True
    fresh = mod.read_onboarding_state(tmp_path)
    assert fresh["schema"] == 1
    assert fresh["completed_steps"] == []
    assert fresh["completed_at"] is None
    assert fresh["skipped"] is False
    assert fresh["server_configured"] is False

    # Legacy oobe-state.json auto-migrates transparently
    (tmp_path / "oobe-state.json").write_text(
        json.dumps(
            {
                "completed": True,
                "version": 1,
                "starting_mode": "aitheros",
                "account_mode": "organization",
                "completed_at": "2026-10-01T12:00:00Z",
            }
        ),
        encoding="utf-8",
    )
    migrated = mod.read_onboarding_state(tmp_path)
    assert migrated["preferred_tier"] == "aitheros"
    assert migrated["completed_at"] == "2026-10-01T12:00:00Z"
    assert migrated["server_configured"] is True
    assert migrated["completed_steps"] == list(mod.OOBE_STAGE_IDS)
    assert mod.should_run_oobe(cfg_dir=tmp_path) is False

    # Union-merge writes atomic 0o600 onboarding-state.json and honors completed_at over skipped
    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    p1 = mod.write_onboarding_state(
        {
            "completed_steps": ["welcome", "os_tier", "welcome"],
            "preferred_tier": "business",
            "skipped": True,
            "source": "awnix-oobe",
        },
        cfg_dir=clean_dir,
    )
    assert p1["completed_steps"] == ["welcome", "os_tier"]
    assert p1["preferred_tier"] == "uprizeos"
    assert p1["skipped"] is True
    # Skipped unified state prevents re-prompting even without oobe-state.json
    assert mod.should_run_oobe(cfg_dir=clean_dir) is False

    state_file = clean_dir / "onboarding-state.json"
    assert state_file.is_file()
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600

    p2 = mod.write_onboarding_state(
        {
            "completed_steps": ["os_tier", "server_org_domain", "launch"],
            "completed_at": "2026-12-31T04:00:00Z",
            "server_configured": True,
            "server_domain": "acme.local",
            "source": "server-oobe",
        },
        cfg_dir=clean_dir,
    )
    assert p2["completed_steps"] == ["welcome", "os_tier", "server_org_domain", "launch"]
    assert p2["completed_at"] == "2026-12-31T04:00:00Z"
    assert p2["skipped"] is False
    assert p2["server_configured"] is True
    assert p2["server_domain"] == "acme.local"


def test_oobe_apply_adaptation_profile_persists_unified_state(tmp_path: Path) -> None:
    mod = _load_script("awnix_oobe_adapt_test", OOBE_SCRIPT)
    res = mod.apply_adaptation_profile(
        display_name="Taylor",
        role="general",
        agent_mode="ondemand",
        vision_level="ondemand",
        layout_mode="command",
        account_mode="local",
        inference_mode="auto",
        starting_mode="uprizeos",
        boot_profile="desktop",
        completed_steps=["welcome", "os_tier", "account", "launch"],
        server_configured=True,
        cfg_dir=tmp_path,
        os_tier_path=tmp_path / "os-tier.json",
        post_live=False,
        apply_layout=False,
        apply_mode=False,
    )
    assert (tmp_path / "oobe-state.json").is_file()
    assert (tmp_path / "onboarding-state.json").is_file()
    uni = json.loads((tmp_path / "onboarding-state.json").read_text(encoding="utf-8"))
    assert uni["schema"] == 1
    assert uni["preferred_tier"] == "uprizeos"
    assert uni["completed_steps"] == ["welcome", "os_tier", "account", "launch"]
    assert uni["server_configured"] is True
    assert uni["completed_at"]
    assert uni["skipped"] is False
    assert isinstance(res, dict)


def test_oobe_local_web_server_onboarding_state_endpoints(tmp_path: Path) -> None:
    mod = _load_script("awnix_oobe_srv_test", OOBE_SCRIPT)
    srv = mod.OobeLocalWebServer(
        web_dir=OOBE_WEB_DIR,
        cfg_dir=tmp_path,
        auth_path=tmp_path / "auth.json",
        start_step=0,
    )
    srv.start()
    try:
        base = f"http://127.0.0.1:{srv.port}"

        # Unauthenticated request must be rejected (403)
        req_unauth = urllib.request.Request(f"{base}/api/onboarding-state", method="GET")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req_unauth, timeout=3)
        assert exc.value.code == 403

        # Authenticated GET returns schema v1
        req_get = urllib.request.Request(
            f"{base}/api/onboarding-state",
            headers={"X-Oobe-Token": srv.token},
            method="GET",
        )
        with urllib.request.urlopen(req_get, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        assert data["ok"] is True
        assert data["state"]["schema"] == 1
        assert data["state"]["completed_steps"] == []

        # Authenticated POST merges and persists steps
        payload = json.dumps(
            {
                "completed_steps": ["welcome", "os_tier"],
                "preferred_tier": "uprizeos",
                "server_configured": True,
                "server_domain": "ops.local",
                "source": "awnix-oobe-web",
            }
        ).encode("utf-8")
        req_post = urllib.request.Request(
            f"{base}/api/onboarding-state",
            data=payload,
            headers={"X-Oobe-Token": srv.token, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_post, timeout=3) as resp:
            post_data = json.loads(resp.read().decode("utf-8"))
        assert post_data["ok"] is True
        assert post_data["state"]["completed_steps"] == ["welcome", "os_tier"]
        assert post_data["state"]["preferred_tier"] == "uprizeos"
        assert post_data["state"]["server_configured"] is True
        assert post_data["state"]["server_domain"] == "ops.local"

        # /api/bootstrap exposes synced onboarding_state
        req_boot = urllib.request.Request(
            f"{base}/api/bootstrap",
            headers={"X-Oobe-Token": srv.token},
            method="GET",
        )
        with urllib.request.urlopen(req_boot, timeout=3) as resp:
            boot_data = json.loads(resp.read().decode("utf-8"))
        assert boot_data["ok"] is True
        assert boot_data["onboarding_state"]["completed_steps"] == ["welcome", "os_tier"]
        assert boot_data["onboarding_state"]["preferred_tier"] == "uprizeos"
    finally:
        srv.stop()


def test_uprize_desktop_platform_route_onboarding_state_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    oobe_mod = _load_script("awnix_oobe_bridge_sync_test", OOBE_SCRIPT)
    desk_mod = _load_script("awnix_uprize_desktop_sync_test", UPRIZE_DESKTOP_SCRIPT)

    assert desk_mod.is_platform_api_path("/api/onboarding-state") is True
    assert desk_mod.is_platform_api_path("/api/onboarding/state") is True

    cfg_dir = tmp_path / ".config" / "awnix"
    oobe_mod.write_onboarding_state(
        {
            "completed_steps": ["welcome", "os_tier"],
            "preferred_tier": "uprizeos",
            "source": "awnix-oobe",
        },
        cfg_dir=cfg_dir,
    )

    code_get, res_get = desk_mod.platform_route("GET", "/api/onboarding-state", {}, {})
    assert code_get == 200
    assert res_get["ok"] is True
    assert res_get["state"]["schema"] == 1
    assert res_get["state"]["completed_steps"] == ["welcome", "os_tier"]
    assert res_get["state"]["preferred_tier"] == "uprizeos"

    code_post, res_post = desk_mod.platform_route(
        "POST",
        "/api/onboarding-state",
        {},
        {
            "completed_steps": ["os_tier", "server_org_domain", "server_uplink"],
            "server_configured": True,
            "server_domain": "acme.local",
            "completed_at": "2026-12-31T05:00:00Z",
            "source": "server-oobe",
        },
    )
    assert code_post == 200
    assert res_post["ok"] is True
    st = res_post["state"]
    assert st["completed_steps"] == ["welcome", "os_tier", "server_org_domain", "server_uplink"]
    assert st["server_configured"] is True
    assert st["server_domain"] == "acme.local"
    assert st["skipped"] is False

    # Alias route /api/onboarding/state + native awnix-oobe read exact same persisted 0o600 file
    code_alias, res_alias = desk_mod.platform_route("GET", "/api/onboarding/state", {}, {})
    assert code_alias == 200
    assert res_alias["state"]["completed_steps"] == st["completed_steps"]

    state_file = cfg_dir / "onboarding-state.json"
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
    oobe_readback = oobe_mod.read_onboarding_state(cfg_dir)
    assert oobe_readback["completed_steps"] == ["welcome", "os_tier", "server_org_domain", "server_uplink"]
    assert oobe_readback["server_configured"] is True
    assert oobe_readback["server_domain"] == "acme.local"


def test_oobe_web_js_sync_wiring_and_security() -> None:
    oobe_js = OOBE_WEB_DIR / "oobe.js"
    src = oobe_js.read_text(encoding="utf-8")
    assert "/api/onboarding-state" in src
    assert "completed_steps" in src
    assert "onboarding_state" in src

    # Security invariant: zero raw HTML injection / eval sinks
    for sink in ("inner" + "HTML", "outer" + "HTML", "insertAdjacent" + "HTML", "document." + "write", "ev" + "al("):
        assert sink not in src, f"Unsafe DOM sink '{sink}' found in oobe.js"

    res = subprocess.run(["node", "--check", str(oobe_js)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"node --check failed for oobe.js: {res.stderr}"


# ---------------------------------------------------------------------------
# 2. awnix-desktop-canvas Obsidian DarkGlass, Reduced Motion & Idle Perf
# ---------------------------------------------------------------------------


def test_canvas_css_obsidian_tokens_radii_and_reduced_motion() -> None:
    mod = _load_script("awnix_canvas_polish_test", CANVAS_SCRIPT)
    css_normal = mod.build_canvas_css(reduce_motion=False).decode("utf-8")
    css_reduced = mod.build_canvas_css(reduce_motion=True).decode("utf-8")

    _assert_strict_radii(css_normal, "awnix-desktop-canvas (normal)")
    _assert_strict_radii(css_reduced, "awnix-desktop-canvas (reduced)")

    assert "rgba(12, 14, 19" in css_normal
    assert "rgba(20, 24, 36" in css_normal
    assert "#38bdf8" in css_normal
    assert "#7b8ba1" in css_normal
    assert ":focus-visible" in css_normal
    assert "inset 0 1px 0 rgba(255, 255, 255, 0.08)" in css_normal
    assert "140ms" in css_normal
    assert "0ms" in css_reduced
    assert "140ms" not in css_reduced

    _assert_gtk4_css_parses(css_normal.encode("utf-8"), "awnix-desktop-canvas (normal)")
    _assert_gtk4_css_parses(css_reduced.encode("utf-8"), "awnix-desktop-canvas (reduced)")


def test_canvas_reduced_motion_and_idle_telemetry_gating(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_script("awnix_canvas_perf_test", CANVAS_SCRIPT)
    src = CANVAS_SCRIPT.read_text(encoding="utf-8")
    assert 'os.environ.setdefault("MALLOC_ARENA_MAX", "2")' in src
    assert "_has_active_motion" in src
    assert "_is_canvas_occluded" in src
    assert "standby" not in src.lower()
    assert "awaiting :8240" not in src
    assert "Live AitherNet :8240" not in src
    for marker in mod.FALLBACK_OSINT_MARKERS:
        assert ":8240" not in str(marker.get("summary") or "")

    monkeypatch.setenv("AITHER_REDUCE_MOTION", "1")
    assert mod._is_reduced_motion(home=tmp_path) is True
    monkeypatch.setenv("AITHER_REDUCE_MOTION", "0")
    assert mod._is_reduced_motion(home=tmp_path) is False
    monkeypatch.delenv("AITHER_REDUCE_MOTION", raising=False)
    cfg = tmp_path / ".config" / "awnix" / "desktop.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"reduce_motion": True}), encoding="utf-8")
    assert mod._is_reduced_motion(home=tmp_path) is True

    # Cached occlusion check works safely without spawning raw hyprctl
    assert isinstance(mod._is_canvas_occluded(), bool)


# ---------------------------------------------------------------------------
# 3. awnix-widget-rail Obsidian Tokens, TTL Cache & Headless Guard
# ---------------------------------------------------------------------------


def test_widget_rail_obsidian_tokens_cache_and_headless_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_script("awnix_widget_rail_polish_test", WIDGET_RAIL_SCRIPT)
    src = WIDGET_RAIL_SCRIPT.read_text(encoding="utf-8")
    assert 'os.environ.setdefault("MALLOC_ARENA_MAX", "2")' in src

    tokens = mod.OBSIDIAN_SURFACE_TOKENS
    assert tokens["bg"] == "#07080b"
    assert tokens["base"] == "#090b10"
    assert tokens["surface"] == "#0c0e13"
    assert tokens["elevated"] == "#141824"
    assert tokens["ink"] == "#f1f5f9"
    assert tokens["ink_dim"] == "#94a3b8"
    assert tokens["ink_muted"] == "#7b8ba1"
    for rk in ("radius_xs", "radius_sm", "radius_md", "radius_lg", "radius_pill"):
        assert tokens[rk] in ALLOWED_RADII_PX

    pal = mod.OBSIDIAN_TONE_PALETTE
    assert pal["cyan"] == "#38bdf8"
    assert pal["green"] == "#34d399"
    assert pal["gold"] == "#f5a642"
    assert pal["red"] == "#f87171"

    # Remote TTL cache: atomic 0o600, TTL hit, bypass via AITHER_WIDGETS_NO_CACHE=1
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("AITHER_WIDGETS_NO_CACHE", raising=False)
    mod._write_remote_cache("http:test", 42.5, "%")
    cache_file = tmp_path / "awnix-widget-rail-cache.json"
    assert cache_file.is_file()
    assert stat.S_IMODE(cache_file.stat().st_mode) == 0o600

    hit = mod._read_remote_cache("http:test", ttl_s=10.0)
    assert hit is not None and hit["value"] == 42.5 and hit["unit"] == "%"
    assert mod._read_remote_cache("http:test", ttl_s=-1.0) is None

    monkeypatch.setenv("AITHER_WIDGETS_NO_CACHE", "1")
    assert mod._read_remote_cache("http:test", ttl_s=10.0) is None

    # signal_waybar must be a no-op under AWNIX_HEADLESS_TEST_GUARD=1
    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    mod.signal_waybar()


# ---------------------------------------------------------------------------
# 4. awnix-mmo-hotbar Obsidian DarkGlass, Reduced Motion & Event-Driven Socket2
# ---------------------------------------------------------------------------


def test_hotbar_css_obsidian_tokens_radii_and_reduced_motion() -> None:
    mod = _load_script("awnix_hotbar_polish_test", HOTBAR_SCRIPT)
    css_normal = mod.build_hotbar_css(reduce_motion=False).decode("utf-8")
    css_reduced = mod.build_hotbar_css(reduce_motion=True).decode("utf-8")

    _assert_strict_radii(css_normal, "awnix-mmo-hotbar (normal)")
    _assert_strict_radii(css_reduced, "awnix-mmo-hotbar (reduced)")

    assert "rgba(12, 14, 19" in css_normal
    assert "#38bdf8" in css_normal
    assert "#f5a642" in css_normal
    assert "#7b8ba1" in css_normal
    assert ":focus-visible" in css_normal
    assert "inset 0 1px 0 rgba(255, 255, 255, 0.08)" in css_normal
    assert "140ms" in css_normal
    assert "0ms" in css_reduced
    assert "140ms" not in css_reduced

    _assert_gtk4_css_parses(css_normal.encode("utf-8"), "awnix-mmo-hotbar (normal)")
    _assert_gtk4_css_parses(css_reduced.encode("utf-8"), "awnix-mmo-hotbar (reduced)")


def test_hotbar_headless_guard_reduced_motion_and_socket2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _load_script("awnix_hotbar_perf_test", HOTBAR_SCRIPT)
    src = HOTBAR_SCRIPT.read_text(encoding="utf-8")
    assert 'os.environ.setdefault("MALLOC_ARENA_MAX", "2")' in src
    assert "_watch_hypr_socket2" in src
    assert "_last_render_sig" in src
    assert "hypr_socket" in src

    monkeypatch.setenv("AWNIX_HEADLESS_TEST_GUARD", "1")
    assert mod._hyprctl("clients", "-j") == ""

    monkeypatch.setenv("AITHER_REDUCE_MOTION", "1")
    assert mod._is_reduced_motion(home=tmp_path) is True
    monkeypatch.setenv("AITHER_REDUCE_MOTION", "0")
    assert mod._is_reduced_motion(home=tmp_path) is False


# ---------------------------------------------------------------------------
# 5. Cross-Surface Brand, Palette, LF & Syntax Hygiene
# ---------------------------------------------------------------------------


def test_owned_wave2c2_files_hygiene_and_syntax() -> None:
    owned_files = [
        OOBE_SCRIPT,
        OOBE_WEB_DIR / "index.html",
        OOBE_WEB_DIR / "oobe.css",
        OOBE_WEB_DIR / "oobe.js",
        CANVAS_SCRIPT,
        WIDGET_RAIL_SCRIPT,
        HOTBAR_SCRIPT,
    ]
    bad_brand = re.compile(r"\b" + "ae" + "ther" + r"\b", re.IGNORECASE)
    legacy_hexes = (
        "#" + "6ea8fe",
        "#" + "f472b6",
        "#" + "111214",
        "#" + "c94a53",
    )
    apple_cliches = ("SF " + "Pro", "\u2318", "-apple-" + "system", "BlinkMac" + "SystemFont")

    for path in owned_files:
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF line endings found in {path.name}"
        text = raw.decode("utf-8")
        assert not bad_brand.search(text), f"Forbidden brand typo found in {path.name}"
        low = text.lower()
        for hx in legacy_hexes:
            assert hx not in low, f"Legacy color {hx} found in {path.name}"
        for cliche in apple_cliches:
            assert cliche not in text, f"Apple cliché '{cliche}' found in {path.name}"

    for py_script in (OOBE_SCRIPT, CANVAS_SCRIPT, WIDGET_RAIL_SCRIPT, HOTBAR_SCRIPT):
        py_compile.compile(str(py_script), doraise=True)
