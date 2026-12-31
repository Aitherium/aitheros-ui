"""Wave 2C-2 regression tests for XR Obsidian DarkGlass polish, multi-monitor hotplug & fractional DPI, and vision endpoint discovery."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import math
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
if str(LINUX_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DIR))

CANONICAL_RADII = frozenset({0, 6, 8, 12, 16, 999})


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------------------
# 1. Vision Endpoint Discovery (awnix_vision_predict.py)
# ---------------------------------------------------------------------------


def test_vision_endpoints_offline_isolation_and_explicit_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vp = _load_mod("awnix_vision_predict_wave2c2", LINUX_DIR / "awnix_vision_predict.py")
    monkeypatch.setenv("AITHER_TEST_OFFLINE", "1")
    for key in ("AWVISION_URL", "AWVISION_MODEL", "AWVISION_FALLBACK_URLS", "AWNIX_SPARK_HOST", "AWNIX_5090_HOST"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(vp, "_load_awvision_config", lambda: {})
    monkeypatch.setattr(vp, "_probe_local_vision_health", lambda timeout=0.6: (False, "bonsai-selfhost"))

    # Without explicit env vars or redirected HOME, ambient host ~/.config/awnix/mesh.env never leaks 100.64.0.*
    eps_unconf = vp.resolve_vision_endpoints(cfg={"endpoint": "", "model": ""})
    assert all("100.64.0." not in u for u, _ in eps_unconf)

    # Explicit AWNIX_SPARK_HOST / AWNIX_5090_HOST still resolve deterministically in offline tests
    monkeypatch.setenv("AWNIX_SPARK_HOST", "198.51.100.20")
    monkeypatch.setenv("AWNIX_5090_HOST", "198.51.100.21")
    eps_env = vp.resolve_vision_endpoints(cfg={"endpoint": "", "model": ""})
    assert eps_env[0][0] == "http://198.51.100.20:8124/v1/chat/completions"
    assert eps_env[1][0] == "http://198.51.100.21:8126/v1/chat/completions"

    # Synthetic isolated HOME (or explicit home=tmp_path) reads mesh.json + mesh.env cleanly
    monkeypatch.delenv("AWNIX_SPARK_HOST", raising=False)
    monkeypatch.delenv("AWNIX_5090_HOST", raising=False)
    (tmp_path / ".aither").mkdir(parents=True)
    (tmp_path / ".aither" / "mesh.json").write_text(
        json.dumps({"vision_endpoints": ["http://203.0.113.5:8124"]}),
        encoding="utf-8",
    )
    (tmp_path / ".config" / "awnix").mkdir(parents=True)
    (tmp_path / ".config" / "awnix" / "mesh.env").write_text(
        "AWNIX_SPARK_HOST=203.0.113.6\n",
        encoding="utf-8",
    )
    eps_custom = vp.resolve_vision_endpoints(cfg={"endpoint": "", "model": ""}, home=tmp_path)
    urls = [u for u, _ in eps_custom]
    assert "http://203.0.113.5:8124/v1/chat/completions" in urls
    assert "http://203.0.113.6:8124/v1/chat/completions" in urls

    # Offline probe guard avoids live socket calls when AITHER_TEST_OFFLINE=1
    vp_fresh = _load_mod("awnix_vision_predict_probe_guard", LINUX_DIR / "awnix_vision_predict.py")
    assert vp_fresh._probe_local_vision_health(timeout=0.05) == (False, "")


# ---------------------------------------------------------------------------
# 2. XR Suite Obsidian DarkGlass Tokens, Visibility-Gated Polling & Hygiene
# ---------------------------------------------------------------------------


def test_xr_hud_obsidian_darkglass_tokens_and_visibility_polling(tmp_path: Path) -> None:
    xr = _load_mod("awnix_xr_wave2c2", LINUX_DIR / "awnix-xr")
    html = xr.XR_HUD_HTML

    # Optical-See-Through OLED prism black & brand preserved
    assert "--bg:#000000;" in html or "--bg:#000000" in html
    assert "◈ AITHER XR" in html

    # Canonical #23 Obsidian DarkGlass tokens
    for tok in (
        "#07080b",
        "#090b10",
        "#0c0e13",
        "#141824",
        "#38bdf8",
        "#34d399",
        "#f5a642",
        "#f87171",
        "#f1f5f9",
        "#94a3b8",
        "#7b8ba1",
        "inset 0 1px 0 rgba(255,255,255,0.08)",
        "cubic-bezier(0.22,1,0.36,1)",
        ":focus-visible",
        "@media (prefers-reduced-motion:reduce)",
        '[data-reduce-motion="true"]',
    ):
        assert tok in html, f"Missing canonical token {tok!r} in XR_HUD_HTML"

    # Zero legacy R2/low-contrast colors or Apple clichés inside rendered HUD or fallback CSS
    for forbidden in ("#111214", "#16181c", "#1f2228", "#6ea8fe", "#c94a53", "#656c78", "#64748b", "-apple-system", "SF Pro", "⌘", "120Hz Sunshine"):
        assert forbidden.lower() not in html.lower(), f"Forbidden token {forbidden!r} still in XR_HUD_HTML"
        assert forbidden.lower() not in xr._FALLBACK_WIN_CSS.lower(), f"Forbidden token {forbidden!r} in _FALLBACK_WIN_CSS"

    # Strict canonical border-radius scale {0, 6, 8, 12, 16, 999}px across HUD + fallback CSS
    for label, css_text in (("XR_HUD_HTML", html), ("_FALLBACK_WIN_CSS", xr._FALLBACK_WIN_CSS)):
        radii = [int(m) for m in re.findall(r"border-radius\s*:\s*(\d+)px", css_text)]
        odd = [r for r in radii if r not in CANONICAL_RADII]
        assert not odd, f"Non-canonical border-radius in {label}: {odd}"

    # Lean visibility-gated polling + MJPEG stream stop when hidden or switching tabs
    assert "document.hidden" in html
    assert "visibilitychange" in html
    assert "stopDeskStream()" in html
    assert "STATUS_POLL_MS = 15000" in html
    assert "setInterval(boot, 10000)" not in html
    assert "rCtx.strokeStyle = '#38bdf8'" in html

    # Calm offline/partial API degradation — never leak raw JS TypeError strings into #toast
    assert "Offline — waiting for Aither XR" in html
    assert "st?.hardware?.connected" in html
    assert "toast('offline: ' + e.message)" not in html

    # Embedded JS syntax must pass node --check
    scripts = re.findall(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", html, flags=re.IGNORECASE)
    assert scripts
    for idx, sc in enumerate(scripts):
        js_path = tmp_path / f"xr_hud_{idx}.js"
        js_path.write_text(sc, encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"node --check failed on XR_HUD_HTML script {idx}: {proc.stderr}"

    # Behavioral Node check: partial `{}` and network-failure `/api/xr/status` must show calm offline state
    harness = tmp_path / "xr_hud_offline_check.cjs"
    harness.write_text(
        "const vm = require('vm');\n"
        f"const src = {json.dumps(scripts[0])};\n"
        "function makeEl(id){\n"
        "  return {id, textContent:'', className:'', title:'', innerHTML:'', href:'', value:'', style:{}, dataset:{},\n"
        "    classList:{toggle(){}, add(){}, remove(){}}, addEventListener(){}, getAttribute(){return null;},\n"
        "    removeAttribute(){}, appendChild(){}, getContext(){return {setTransform(){}, clearRect(){}, beginPath(){}, moveTo(){}, lineTo(){}, stroke(){}};},\n"
        "    parentElement:{getBoundingClientRect(){return {width:400,height:300};}}, getBoundingClientRect(){return {left:0,top:0,width:400,height:300};}};\n"
        "}\n"
        "async function runCase(fetchImpl){\n"
        "  const els = {};\n"
        "  const getEl = (id) => (els[id] || (els[id] = makeEl(id)));\n"
        "  const ctx = {\n"
        "    location:{search:''}, sessionStorage:{getItem(){return '';}, setItem(){}}, window:{devicePixelRatio:1},\n"
        "    URLSearchParams, Map, Set, Date, Math, Object, Array, Boolean, Number, String, JSON, Error, Promise,\n"
        "    setInterval(){return 1;}, clearInterval(){}, setTimeout(){return 1;}, clearTimeout(){},\n"
        "    fetch: fetchImpl,\n"
        "    document:{\n"
        "      hidden:false, activeElement:null,\n"
        "      getElementById: getEl,\n"
        "      querySelectorAll(){return [];},\n"
        "      createElement(){return makeEl('dyn');},\n"
        "      addEventListener(){},\n"
        "    },\n"
        "  };\n"
        "  vm.runInNewContext(src, ctx);\n"
        "  await new Promise(r => setImmediate(r));\n"
        "  await new Promise(r => setImmediate(r));\n"
        "  return {toast: getEl('toast').textContent, host: getEl('host-pill').textContent, vp: getEl('vp-pill').textContent};\n"
        "}\n"
        "(async () => {\n"
        "  const rPartial = await runCase(async () => ({ok:true, status:200, json: async () => ({})}));\n"
        "  const r404 = await runCase(async () => ({ok:false, status:404, json: async () => ({error:'not found'})}));\n"
        "  const rErr = await runCase(async () => { throw new Error('ECONNREFUSED'); });\n"
        "  const rLive = await runCase(async () => ({ok:true, status:200, json: async () => ({\n"
        "    ok:true, hostname:'xr-host', hardware:{connected:false}, virtual_pointer:{ok:true}, glasses_mode:false, runes:[], config:{macros:{}}\n"
        "  })}));\n"
        "  console.log(JSON.stringify({rPartial, r404, rErr, rLive}));\n"
        "})().catch(e => { console.error(e); process.exit(1); });\n",
        encoding="utf-8",
    )
    run_node = subprocess.run(["node", str(harness)], capture_output=True, text=True, check=False)
    assert run_node.returncode == 0, f"XR HUD offline JS harness failed: {run_node.stderr}"
    res = json.loads(run_node.stdout.strip())
    for key in ("rPartial", "r404", "rErr"):
        assert res[key]["toast"] == "Offline — waiting for Aither XR", f"{key}: {res[key]}"
        assert "Cannot read" not in res[key]["toast"] and "TypeError" not in res[key]["toast"]
        assert res[key]["host"] == "XR Standby"
        assert res[key]["vp"] == "Pointer: standby"
    assert res["rLive"]["toast"] == "ready"
    assert res["rLive"]["host"] == "xr-host · XR Ready"
    assert res["rLive"]["vp"] == "Spatial Pointer: LIVE"


def test_xr_suite_malloc_arena_copy_hygiene_and_nan_safe_a11y() -> None:
    owned_py = (
        "awnix_vision_predict.py",
        "awnix-xr",
        "awnix_xr_accessibility.py",
        "awnix_xr_gestures.py",
        "awnix_xr_input.py",
    )
    for rel in owned_py:
        src = (LINUX_DIR / rel).read_text(encoding="utf-8")
        assert 'MALLOC_ARENA_MAX", "2"' in src, f"Missing MALLOC_ARENA_MAX=2 in {rel}"
        assert "aether" not in src.lower(), f"Found Aether typo in {rel}"
        assert "⌘" not in src, f"Found Apple command glyph in {rel}"
        assert "SF Pro" not in src, f"Found SF Pro reference in {rel}"

    # Accessibility engine must not poison cursor state when sensor frame contains NaN/inf
    a11y_mod = _load_mod("awnix_xr_a11y_wave2c2", LINUX_DIR / "awnix_xr_accessibility.py")
    eng = a11y_mod.AccessibilityEngine(config={"enabled": True, "preset": "eyes-only"})
    out = eng.process_frame({"gaze_nx": float("nan"), "gaze_ny": float("inf"), "blink_l": float("nan")}, now=10.0)
    assert out["ok"] is True
    assert math.isfinite(out["cursor"]["nx"]) and math.isfinite(out["cursor"]["ny"])
    assert 0.0 <= out["cursor"]["nx"] <= 1.0
    assert 0.0 <= out["cursor"]["ny"] <= 1.0


def test_xr_display_manager_oled_black_fractional_scale_and_cache_invalidation(tmp_path: Path) -> None:
    xr = _load_mod("awnix_xr_dm_wave2c2", LINUX_DIR / "awnix-xr")

    class _FakeHypr:
        def __init__(self) -> None:
            self.keywords: List[tuple[str, str]] = []
            self.batches: List[List[str]] = []
            self.invalidations = 0

        @staticmethod
        def snap_scale(sc: Any) -> float:
            return 4 / 3 if abs(float(sc) - 1.33) < 0.01 else float(sc)

        def invalidate_monitor_cache(self) -> None:
            self.invalidations += 1

        def monitors(self) -> List[Dict[str, Any]]:
            return [{
                "name": "DP-4",
                "description": "XREAL One Pro",
                "width": 1920,
                "height": 1200,
                "refreshRate": 120.0,
                "scale": 1.0,
                "availableModes": ["1920x1200@120.00Hz"],
            }]

        def keyword(self, option: str, value: str) -> bool:
            self.keywords.append((option, value))
            return True

        def batch(self, cmds: List[str]) -> bool:
            self.batches.append(list(cmds))
            return True

        def create_headless_output(self, _name: str) -> bool:
            return True

        def remove_output(self, _name: str) -> bool:
            return True

    cfg_path = tmp_path / "xr-glasses.json"
    cfg_path.write_text(json.dumps({"display": {"scale": 1.33, "oled_transparent_black": True}}), encoding="utf-8")
    hypr = _FakeHypr()
    dm = xr.XrDisplayManager(hypr, snapshot_file=tmp_path / "snap.json", config_path=cfg_path)

    res = dm.apply_glasses_mode(dry_run=False)
    assert res["ok"] is True
    assert hypr.invalidations == 1
    assert hypr.keywords == [("monitor", "DP-4,1920x1200@120,auto,1.3333")]
    assert any("keyword misc:background_color 0x000000" in b for b in hypr.batches)
    assert any("keyword general:col.active_border rgba(38bdf8ee)" in b for b in hypr.batches)

    dm.add_virtual_monitor("XREAL-V2")
    dm.remove_virtual_monitor("XREAL-V2")
    dm.restore_desktop_mode(dry_run=False)
    assert hypr.invalidations == 4
    assert any("keyword misc:background_color 0x07080b" in b for b in hypr.batches)


# ---------------------------------------------------------------------------
# 3. Multi-Monitor Hotplug Cache, Fractional DPI & XWayland Zero-Scaling
# ---------------------------------------------------------------------------


def test_awnix_wm_fractional_dpi_and_rotated_monitor_rect() -> None:
    wm = _load_mod("awnix_wm_wave2c2_dpi", LINUX_DIR / "awnix_wm.py")

    # Rational scale snapping for common Linux fractional DPI settings
    assert wm.normalize_monitor_scale(1.33) == pytest.approx(4 / 3, abs=1e-6)
    assert wm.normalize_monitor_scale(1.66) == pytest.approx(5 / 3, abs=1e-6)
    assert wm.normalize_monitor_scale(1.67) == pytest.approx(5 / 3, abs=1e-6)
    assert wm.normalize_monitor_scale(1.17) == pytest.approx(7 / 6, abs=1e-6)
    assert wm.normalize_monitor_scale(1.125) == pytest.approx(9 / 8, abs=1e-6)
    assert wm.normalize_monitor_scale(1.25) == pytest.approx(1.25, abs=1e-6)
    assert wm.normalize_monitor_scale(1.5) == pytest.approx(1.5, abs=1e-6)
    assert wm.normalize_monitor_scale(2.25) == pytest.approx(2.25, abs=1e-6)
    assert wm.normalize_monitor_scale(float("nan")) == 1.0
    assert wm.normalize_monitor_scale(-2.0) == 1.0
    assert wm.normalize_monitor_scale(9.0) == 4.0

    # 2560x1600 @ 1.33 -> exact 1920x1200; rotated transform=1 -> exact 1200x1920
    laptop = {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 1.33, "transform": 0, "reserved": [0, 32, 0, 0]}
    assert wm.monitor_logical_rect(laptop) == (0, 0, 1920, 1200, [0, 32, 0, 0])
    portrait = dict(laptop, transform=1)
    assert wm.monitor_logical_rect(portrait) == (0, 0, 1200, 1920, [0, 32, 0, 0])

    xreal = {"id": 1, "name": "DP-4", "x": 1920, "y": 0, "width": 1920, "height": 1200, "scale": 1.0, "reserved": [0, 0, 0, 0]}
    assert wm.is_mixed_dpi_layout([laptop, xreal]) is True
    assert wm.is_mixed_dpi_layout([xreal, dict(xreal, id=2, name="DP-5", x=3840)]) is False
    assert wm.effective_monitor_dpi(laptop) == pytest.approx(128.0, abs=0.05)


def test_awnix_wm_monitor_cache_hotplug_invalidation_and_reconcile() -> None:
    wm = _load_mod("awnix_wm_wave2c2_hotplug", LINUX_DIR / "awnix_wm.py")
    wm.invalidate_monitor_cache("test_init")

    mon_laptop = {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 2560, "height": 1600, "scale": 1.33, "focused": True, "reserved": [0, 32, 0, 48]}
    mon_4k = {"id": 1, "name": "DP-2", "x": 1920, "y": 0, "width": 3840, "height": 2160, "scale": 1.5, "focused": False, "reserved": [0, 32, 0, 0]}
    mon_disabled = {"id": 2, "name": "HDMI-A-1", "x": 4480, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "disabled": True, "reserved": [0, 0, 0, 0]}

    state = {"mons": [mon_laptop, mon_4k, mon_disabled], "calls": 0, "now": 100.0}

    def _fake_json(args: List[str]) -> Any:
        assert args == ["monitors"]
        state["calls"] += 1
        return list(state["mons"])

    m1 = wm.get_monitors_cached(max_age_s=2.0, _hypr_json_fn=_fake_json, _now_fn=lambda: state["now"])
    assert len(m1) == 2  # disabled monitor excluded
    assert state["calls"] == 1

    # Within TTL -> cache hit (no extra IPC round-trip)
    state["now"] = 100.5
    m2 = wm.get_monitors_cached(max_age_s=2.0, _hypr_json_fn=_fake_json, _now_fn=lambda: state["now"])
    assert len(m2) == 2
    assert state["calls"] == 1

    # Hyprland hotplug event immediately invalidates cache & bumps generation
    gen_before = wm.monitor_cache_generation()
    assert wm.handle_hypr_monitor_event("monitorremoved>>DP-2") is True
    assert wm.monitor_cache_generation() > gen_before
    assert wm.handle_hypr_monitor_event("activewindow>>foot,bash") is False

    state["mons"] = [mon_laptop]
    m3 = wm.get_monitors_cached(max_age_s=2.0, _hypr_json_fn=_fake_json, _now_fn=lambda: state["now"])
    assert len(m3) == 1
    assert state["calls"] == 2

    # Hotplug reconciliation rescues:
    # - 0xaaa: floating window stranded on unplugged DP-2 (x=2400, monitor=1)
    # - 0xbbb: oversized XWayland floating app (2200x1300) larger than laptop work area
    # - 0xccc: normal on-screen window (stays untouched)
    # - 0xddd: protected waybar panel (never moved)
    clients = [
        {"address": "0xaaa", "class": "foot", "title": "Shell", "floating": True, "mapped": True, "hidden": False, "monitor": 1, "at": [2400, 120], "size": [1000, 700], "workspace": {"id": 1, "name": "1"}},
        {"address": "0xbbb", "class": "Steam", "title": "Steam", "xwayland": True, "floating": True, "mapped": True, "hidden": False, "monitor": 0, "at": [40, 60], "size": [2200, 1300], "workspace": {"id": 1, "name": "1"}},
        {"address": "0xccc", "class": "foot", "title": "OK", "floating": True, "mapped": True, "hidden": False, "monitor": 0, "at": [120, 120], "size": [800, 500], "workspace": {"id": 1, "name": "1"}},
        {"address": "0xddd", "class": "waybar", "title": "waybar", "floating": True, "mapped": True, "hidden": False, "monitor": 1, "at": [2400, 0], "size": [1920, 32], "workspace": {"id": 1, "name": "1"}},
    ]
    batched: List[List[str]] = []
    rep = wm.reconcile_windows_after_hotplug(
        clients=clients,
        monitors=[mon_laptop],
        xwayland_zero_scaling=True,
        _hypr_batch_fn=lambda c: batched.append(list(c)) or True,
    )
    assert rep["ok"] is True
    rescued_addrs = {r["address"]: r for r in rep["rescued"]}
    assert set(rescued_addrs.keys()) == {"0xaaa", "0xbbb"}
    assert "0xccc" not in rescued_addrs
    assert "0xddd" not in rescued_addrs
    wa = wm.work_area(monitors=[mon_laptop])
    for r in rescued_addrs.values():
        nx, ny, nw, nh = r["to"]
        assert nx >= wa[0] and ny >= wa[1]
        assert nx + nw <= wa[0] + wa[2]
        assert ny + nh <= wa[1] + wa[3]
    assert len(batched) == 1 and len(batched[0]) == 4


def test_hypr_xr_conf_xwayland_zero_scaling_and_dpi_transfer(tmp_path: Path) -> None:
    wm = _load_mod("awnix_wm_wave2c2_xw", LINUX_DIR / "awnix_wm.py")
    conf = LINUX_DIR / "hypr-conf.d" / "78-awnix-xr-glasses.conf"
    text = conf.read_text(encoding="utf-8")
    assert "force_zero_scaling = true" in text
    assert "monitor = , preferred, auto, auto" in text
    assert "SUPER ALT, X" in text
    assert "SUPER SHIFT, X" in text
    assert "127.0.0.1:9455" in text

    assert wm.xwayland_zero_scaling_configured(conf_dirs=[conf]) is True
    no_xw = tmp_path / "empty.conf"
    no_xw.write_text("# force_zero_scaling = true (commented out)\n", encoding="utf-8")
    assert wm.xwayland_zero_scaling_configured(conf_dirs=[no_xw]) is False

    # XWayland transfer from 1.5x 4K monitor to 1.0x XREAL rescales cleanly into target work area
    src_4k = {"id": 1, "name": "DP-2", "x": 0, "y": 0, "width": 3840, "height": 2160, "scale": 1.5, "reserved": [0, 32, 0, 0]}
    dst_xr = {"id": 2, "name": "DP-4", "x": 2560, "y": 0, "width": 1920, "height": 1200, "scale": 1.0, "reserved": [0, 0, 0, 0]}
    wa_xr = wm.work_area(monitors=[dst_xr])
    nx, ny, nw, nh = wm.scale_rect_for_dpi_transfer(
        (200, 120, 1800, 1200),
        src_4k,
        dst_xr,
        wa_xr,
        xwayland_zero_scaling=True,
        is_xwayland=True,
    )
    assert nw == 1200 and nh == 800
    assert nx >= wa_xr[0] and ny >= wa_xr[1]
    assert nx + nw <= wa_xr[0] + wa_xr[2]
    assert ny + nh <= wa_xr[1] + wa_xr[3]


def test_xr_input_fractional_dpi_negative_origin_and_spatial_session_monitor() -> None:
    xi = _load_mod("awnix_xr_input_wave2c2", LINUX_DIR / "awnix_xr_input.py")
    xg = _load_mod("awnix_xr_gestures_wave2c2", LINUX_DIR / "awnix_xr_gestures.py")

    mon_left = {"id": 1, "name": "DP-LEFT", "x": -1920, "y": 0, "width": 2560, "height": 1600, "scale": 1.33, "transform": 0, "focused": False, "reserved": [0, 32, 0, 0]}
    mon_main = {"id": 0, "name": "eDP-1", "x": 0, "y": 0, "width": 1920, "height": 1080, "scale": 1.0, "transform": 1, "focused": True, "reserved": [0, 32, 0, 0]}

    class _MockBridge(xi.HyprBridge):
        def __init__(self) -> None:
            super().__init__()
            self.dispatches: List[tuple[str, ...]] = []
            self.batches: List[List[str]] = []
            self._mons = [mon_left, mon_main]
            self.query_count = 0

        def query_json(self, *cmd: str) -> Any:
            if cmd == ("monitors",):
                self.query_count += 1
                return list(self._mons)
            if cmd == ("activewindow",):
                return {"address": "0x55", "class": "foot", "title": "Term", "monitor": 1, "at": [-1800, 80], "size": [900, 600], "floating": True, "workspace": {"id": 2, "name": "2"}}
            return None

        def dispatch(self, *args: str) -> bool:
            self.dispatches.append(args)
            return False  # force fallback to WaylandVirtualPointer.move_abs

        def batch(self, cmds: List[str]) -> bool:
            self.batches.append(list(cmds))
            return True

    class _MockPtr:
        def __init__(self) -> None:
            self.abs_calls: List[tuple[int, int, int, int]] = []

        def move_abs(self, x: int, y: int, ex: int, ey: int) -> bool:
            self.abs_calls.append((x, y, ex, ey))
            return True

    hb = _MockBridge()
    assert hb.monitor_logical_rect(mon_left) == (-1920, 0, 1920, 1200, [0, 32, 0, 0])
    assert hb.monitor_logical_rect(mon_main) == (0, 0, 1080, 1920, [0, 32, 0, 0])

    # cached_monitors reuses cache until invalidate_monitor_cache is called
    _ = hb.cached_monitors(max_age_s=5.0)
    _ = hb.cached_monitors(max_age_s=5.0)
    assert hb.query_count == 1
    hb.invalidate_monitor_cache("test")
    _ = hb.cached_monitors(max_age_s=5.0)
    assert hb.query_count == 2

    # Negative-origin move_normalized maps cleanly into non-negative virtual pointer extents
    ptr = _MockPtr()
    inj = xi.InputInjector(pointer=ptr, hypr=hb)
    res = inj.move_normalized(0.5, 0.5, monitor_name="DP-LEFT")
    assert res["ok"] is True and res["backend"] == "zwlr_virtual_pointer_v1"
    assert -1920 <= res["x"] < 0
    assert ptr.abs_calls
    ax, ay, ex, ey = ptr.abs_calls[0]
    assert ax >= 0 and ay >= 0 and ex == 3000 and ey == 1920

    # SpatialWindowSession targets active window's actual monitor (DP-LEFT at x=-1920), not focused eDP-1!
    sess = xg.SpatialWindowSession(hb)
    beg = sess.grab_begin()
    assert beg["ok"] is True
    assert sess.work[0] == -1920 and sess.work[2] == 1920
