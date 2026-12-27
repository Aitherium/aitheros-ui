"""Comprehensive test suite for AitherAAC (offline-first AAC PWA + awnix-aac launcher)."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import re
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

LINUX_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = LINUX_DIR.parents[1]
APP_DIR = REPO_ROOT / "apps" / "aac-comms"
LAUNCHER_PATH = LINUX_DIR / "awnix-aac"
DESKTOP_PATH = LINUX_DIR / "aither-aac.desktop"
SERVICE_PATH = LINUX_DIR / "awnix-aac.service"
PALETTE_PATH = LINUX_DIR / "awnix-palette"
CHECKIN_PATH = LINUX_DIR / "awnix-fleet-checkin"
OPEN_APP_PATH = LINUX_DIR / "awnix-open-app"
MC_SERVER_PATH = LINUX_DIR / "awnix-mission-control-server"
AITHERONE_SERVER_PATH = LINUX_DIR / "awnix-aitherone-server"
ENCASING_SHELL_PATH = REPO_ROOT / "apps" / "desk" / "electron" / "encasing-shell.cjs"
LAUNCHER_HTML_PATHS = (
    REPO_ROOT / "apps" / "desk" / "electron" / "encasing-shell-launcher.html",
    REPO_ROOT / "desktop" / "windows" / "encasing-shell-launcher.html",
    REPO_ROOT / "packages" / "awkit-shell" / "surfaces" / "encasing-shell-launcher.html",
    REPO_ROOT / "apps" / "desk" / "vendor" / "awkit-shell" / "surfaces" / "encasing-shell-launcher.html",
)


def _load_mod(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    loader.exec_module(mod)
    return mod


def _load_awnix_aac():
    loader = importlib.machinery.SourceFileLoader("awnix_aac_mod", str(LAUNCHER_PATH))
    spec = importlib.util.spec_from_loader("awnix_aac_mod", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def test_required_assets_and_manifest_valid():
    required = [
        "aacCore.mjs",
        "aacApp.mjs",
        "index.html",
        "manifest.webmanifest",
        "sw.js",
        "icon.svg",
        "README.md",
    ]
    for name in required:
        p = APP_DIR / name
        assert p.is_file(), f"Missing AAC asset: {p}"
        assert p.stat().st_size > 100, f"AAC asset unexpectedly small: {p}"

    manifest = json.loads((APP_DIR / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"] == "standalone"
    assert manifest["start_url"] == "./index.html"
    assert any(ic.get("src") == "./icon.svg" for ic in manifest["icons"])

    svg = (APP_DIR / "icon.svg").read_text(encoding="utf-8")
    assert "<svg" in svg and "</svg>" in svg

    desktop = DESKTOP_PATH.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in desktop
    assert "Exec=awnix-aac" in desktop
    assert "Accessibility" in desktop


@pytest.mark.parametrize("filename", ["aacCore.mjs", "aacApp.mjs", "sw.js"])
def test_node_syntax_check(filename: str):
    target = APP_DIR / filename
    proc = subprocess.run(
        ["node", "--check", str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"node --check failed on {filename}: {proc.stderr}"


def test_aac_core_esm_unit_suite():
    """Executes deterministic Node ESM unit assertions against aacCore.mjs."""
    core_uri = (APP_DIR / "aacCore.mjs").as_uri()
    script = f"""
import assert from "node:assert/strict";
import {{
  FITZGERALD_ROLES,
  GRID_PRESETS,
  HOME_CATEGORY_ID,
  PAUSE_TARGET_ID,
  EyeAccessEngine,
  SentenceStrip,
  SwitchScanner,
  addCategory,
  buildBoardGrid,
  createDefaultBoard,
  deleteTile,
  exportBoardJson,
  importBoardJson,
  reorderTile,
  toggleHideTile,
  upsertTile,
}} from {json.dumps(core_uri)};

// 1. Default board, Fitzgerald roles & Urgent Safety Strip
const board = createDefaultBoard();
const urgentLabels = board.urgentStrip.map((t) => t.label);
for (const req of ["HELP", "STOP", "HURT", "BATHROOM", "BREAK"]) {{
  assert.ok(urgentLabels.includes(req), "Missing urgent safety word: " + req);
}}
assert.ok(FITZGERALD_ROLES.pronoun && FITZGERALD_ROLES.verb && FITZGERALD_ROLES.descriptor);
assert.ok(FITZGERALD_ROLES.noun && FITZGERALD_ROLES.social && FITZGERALD_ROLES.urgent);

// 2. Motor-Planning Stability (LAMP / Core-First) across ALL categories
const expectedCore = ["I", "want", "more", "help", "stop", "yes", "no", "go", "like", "all done"];
for (const gridSize of ["4x4", "6x4"]) {{
  const homeGrid = buildBoardGrid(board, {{ categoryId: HOME_CATEGORY_ID, gridSize }});
  for (const cat of board.categories) {{
    const catGrid = buildBoardGrid(board, {{ categoryId: cat.id, gridSize }});
    for (let slot = 0; slot < expectedCore.length; slot++) {{
      assert.equal(homeGrid.cells[slot].tile.label, expectedCore[slot]);
      assert.equal(catGrid.cells[slot].tile.label, expectedCore[slot]);
      assert.equal(catGrid.cells[slot].row, homeGrid.cells[slot].row);
      assert.equal(catGrid.cells[slot].col, homeGrid.cells[slot].col);
    }}
  }}
}}

// Masking invariant: hiding a core word preserves neighbor core coordinates
const maskedBoard = toggleHideTile(board, "core-want");
const maskedGrid = buildBoardGrid(maskedBoard, {{ categoryId: "food", gridSize: "6x4" }});
assert.equal(maskedGrid.cells[1].tile.masked, true);
assert.equal(maskedGrid.cells[2].tile.label, "more");

// Adaptive grid sizes
for (const size of ["2x2", "3x3", "4x4", "6x4"]) {{
  const g = buildBoardGrid(board, {{ categoryId: "food", gridSize: size }});
  assert.equal(g.cells.length, GRID_PRESETS[size].capacity);
}}

// 3. Sentence Strip builder + Quick-Speak + Tremor Debounce
const strip = new SentenceStrip({{ mode: "sentence", debounceMs: 250 }});
const tileI = board.coreTiles.find((t) => t.label === "I");
const tileWant = board.coreTiles.find((t) => t.label === "want");
const tileMore = board.coreTiles.find((t) => t.label === "more");
const tileWater = board.fringeTiles.find((t) => t.label === "water");

assert.equal(strip.activate(tileI, 1000).accepted, true);
// Bounce within 250ms rejected
assert.equal(strip.activate(tileI, 1100).debounced, true);
assert.equal(strip.activate(tileWant, 1300).accepted, true);
assert.equal(strip.activate(tileMore, 1600).accepted, true);
assert.equal(strip.activate(tileWater, 1900).accepted, true);
assert.equal(strip.getText(), "I want more water");
strip.undo();
assert.equal(strip.getText(), "I want more");
strip.clear();
assert.equal(strip.getText(), "");

// Urgent tile speaks immediately even in sentence mode
const urgentRes = strip.activate(board.urgentStrip[0], 2200);
assert.equal(urgentRes.speakNow, true);
assert.equal(urgentRes.urgent, true);

// Quick-Speak mode speaks immediately
strip.setMode("quick");
const quickRes = strip.activate(tileWater, 2600);
assert.equal(quickRes.speakNow, true);
assert.equal(quickRes.text, "water");

// 4. 1-Switch Auto-Scan & 2-Switch Step+Select
const scan1 = new SwitchScanner({{ mode: "1-switch", rows: 4, cols: 4, scanIntervalMs: 1000, maxColLoops: 1 }});
scan1.reset(1000);
assert.equal(scan1.tick(2000).action, "row-step");
assert.equal(scan1.getState().activeRow, 1);
assert.equal(scan1.pressSelect(2100).action, "lock-row");
assert.equal(scan1.getState().phase, "col");
assert.equal(scan1.tick(3100).action, "col-step");
assert.equal(scan1.getState().activeCol, 1);
const sel1 = scan1.pressSelect(3200);
assert.equal(sel1.action, "select");
assert.equal(sel1.row, 1);
assert.equal(sel1.col, 1);
assert.equal(sel1.index, 5);
assert.equal(scan1.getState().phase, "row");

// Column loop-out returns safely to row scanning
scan1.pressSelect(4000);
scan1.tick(5000);
scan1.tick(6000);
scan1.tick(7000);
const loopOut = scan1.tick(8000);
assert.equal(loopOut.action, "loop-out-to-row");
assert.equal(scan1.getState().phase, "row");

// 2-Switch manual step + select
const scan2 = new SwitchScanner({{ mode: "2-switch", rows: 3, cols: 3 }});
scan2.pressStep(100);
scan2.pressStep(200);
assert.equal(scan2.getState().activeRow, 2);
scan2.pressSelect(300);
scan2.pressStep(400);
const sel2 = scan2.pressSelect(500);
assert.equal(sel2.action, "select");
assert.equal(sel2.row, 2);
assert.equal(sel2.col, 1);

// 5. Eye / Head / Mouth Accessibility Engine
const eye = new EyeAccessEngine({{
  dwellMs: 600,
  pauseDwellMs: 500,
  winkSelectEnabled: true,
  winkHoldMs: 200,
  mouthSelectEnabled: true,
  mouthHoldMs: 200,
  nodSelectEnabled: true,
  retriggerCooldownMs: 400,
}});

// Dwell progress builds smoothly
let r = eye.step({{ x: 0.2, y: 0.4, earL: 0.30, earR: 0.30, targetId: "core-want" }}, 1000);
assert.equal(r.dwellTargetId, "core-want");
r = eye.step({{ x: 0.2, y: 0.4, earL: 0.30, earR: 0.30, targetId: "core-want" }}, 1200);
r = eye.step({{ x: 0.2, y: 0.4, earL: 0.30, earR: 0.30, targetId: "core-want" }}, 1400);
const progBeforeBlink = r.dwellProgress;
assert.ok(progBeforeBlink > 0.5 && progBeforeBlink < 0.9);

// Involuntary bilateral blink freezes gaze AND pauses dwell without false select!
r = eye.step({{ x: 0.9, y: 0.9, earL: 0.08, earR: 0.09, targetId: "other-tile" }}, 1520);
assert.equal(r.blinking, true);
assert.equal(r.events.length, 0);
assert.ok(Math.abs(r.x - 0.2) < 0.01, "Gaze must freeze during bilateral blink");
assert.equal(r.dwellProgress, progBeforeBlink, "Dwell progress must not reset during natural blink");

// Resume after blink and complete dwell select
r = eye.step({{ x: 0.2, y: 0.4, earL: 0.30, earR: 0.30, targetId: "core-want" }}, 1620);
r = eye.step({{ x: 0.2, y: 0.4, earL: 0.30, earR: 0.30, targetId: "core-want" }}, 1820);
assert.equal(r.events.length, 1);
assert.equal(r.events[0].type, "select");
assert.equal(r.events[0].via, "dwell");
assert.equal(r.events[0].targetId, "core-want");

// Deliberate asymmetric wink select
eye.step({{ x: 0.5, y: 0.5, earL: 0.09, earR: 0.32, targetId: "core-more" }}, 2500);
r = eye.step({{ x: 0.5, y: 0.5, earL: 0.09, earR: 0.32, targetId: "core-more" }}, 2750);
assert.equal(r.events.some((e) => e.type === "select" && e.via === "wink" && e.targetId === "core-more"), true);

// Mouth-open select + close-before-retrigger refractory
eye.step({{ x: 0.5, y: 0.5, earL: 0.31, earR: 0.31, mar: 0.52, targetId: "core-yes" }}, 3400);
r = eye.step({{ x: 0.5, y: 0.5, earL: 0.31, earR: 0.31, mar: 0.52, targetId: "core-yes" }}, 3650);
assert.equal(r.events.some((e) => e.type === "select" && e.via === "mouth" && e.targetId === "core-yes"), true);
// Keeping mouth open must NOT re-trigger
r = eye.step({{ x: 0.5, y: 0.5, earL: 0.31, earR: 0.31, mar: 0.55, targetId: "core-yes" }}, 4200);
assert.equal(r.events.some((e) => e.via === "mouth"), false);
// Close mouth to re-arm
eye.step({{ x: 0.5, y: 0.5, earL: 0.31, earR: 0.31, mar: 0.05, targetId: "core-no" }}, 4300);

// Head-nod select
eye.step({{ x: 0.5, y: 0.5, headPitch: 0, targetId: "core-go" }}, 4900);
eye.step({{ x: 0.5, y: 0.5, headPitch: 16, targetId: "core-go" }}, 5050);
r = eye.step({{ x: 0.5, y: 0.5, headPitch: 1, targetId: "core-go" }}, 5220);
assert.equal(r.events.some((e) => e.type === "select" && e.via === "nod" && e.targetId === "core-go"), true);

// Hands-free Pause / Rest corner target blocks all tile selects until unpaused
eye.step({{ x: 0.95, y: 0.05, targetId: PAUSE_TARGET_ID }}, 6000);
eye.step({{ x: 0.95, y: 0.05, targetId: PAUSE_TARGET_ID }}, 6250);
eye.step({{ x: 0.95, y: 0.05, targetId: PAUSE_TARGET_ID }}, 6450);
r = eye.step({{ x: 0.95, y: 0.05, targetId: PAUSE_TARGET_ID }}, 6600);
assert.equal(r.paused, true);
assert.equal(r.events.some((e) => e.type === "pause-toggle" && e.paused === true), true);

// While paused: dwell, wink, and mouth MUST NOT trigger any tile!
for (let t = 7000; t <= 8200; t += 150) {{
  r = eye.step({{ x: 0.2, y: 0.4, earL: 0.08, earR: 0.32, mar: 0.6, targetId: "core-help" }}, t);
  assert.equal(r.events.length, 0, "Paused eye mode must block all tile activations");
}}

// Unpause by dwelling on __pause_rest__ again
eye.step({{ x: 0.95, y: 0.05, earL: 0.30, earR: 0.30, mar: 0.05, targetId: PAUSE_TARGET_ID }}, 9000);
eye.step({{ x: 0.95, y: 0.05, earL: 0.30, earR: 0.30, mar: 0.05, targetId: PAUSE_TARGET_ID }}, 9250);
eye.step({{ x: 0.95, y: 0.05, earL: 0.30, earR: 0.30, mar: 0.05, targetId: PAUSE_TARGET_ID }}, 9450);
r = eye.step({{ x: 0.95, y: 0.05, earL: 0.30, earR: 0.30, mar: 0.05, targetId: PAUSE_TARGET_ID }}, 9600);
assert.equal(r.paused, false);

// 6. Tile edits, JSON export/import round-trip & XSS/URL sanitization
let edited = addCategory(board, {{ id: "pets", label: "Pets", emoji: "🐶" }});
edited = upsertTile(edited, {{
  id: "pet-dog",
  categoryId: "pets",
  label: "puppy",
  speakText: "I want to pet the puppy",
  emoji: "🐶",
  role: "noun",
  photoUrl: "data:image/png;base64,iVBORw0KGgo=",
}});
edited = reorderTile(edited, "food-milk", -1);
assert.equal(edited.fringeTiles.find((t) => t.categoryId === "food").id, "food-milk");

const exported = exportBoardJson(edited);
const imported = importBoardJson(exported);
assert.equal(imported.ok, true);
assert.equal(imported.board.fringeTiles.some((t) => t.id === "pet-dog"), true);
assert.equal(imported.board.fringeTiles.find((t) => t.id === "pet-dog").photoUrl, "data:image/png;base64,iVBORw0KGgo=");

// Unsafe URLs must be stripped on import
const evilObj = JSON.parse(exported);
evilObj.fringeTiles[0].photoUrl = "javascript:alert(1)";
evilObj.settings.aitherVoiceUrl = "https://evil.example.com/steal";
const sanitized = importBoardJson(JSON.stringify(evilObj));
assert.equal(sanitized.ok, true);
assert.equal(sanitized.board.fringeTiles[0].photoUrl, "");
assert.equal(sanitized.board.settings.aitherVoiceUrl, "");

// Delete fringe tile works cleanly
const afterDel = deleteTile(imported.board, "pet-dog");
assert.equal(afterDel.fringeTiles.some((t) => t.id === "pet-dog"), false);

console.log("AAC_CORE_ESM_ALL_PASS");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node ESM test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "AAC_CORE_ESM_ALL_PASS" in proc.stdout


def test_qr_generator_and_http_server_routes(monkeypatch):
    monkeypatch.setenv("AWNIX_AAC_QUIET", "1")
    mod = _load_awnix_aac()

    # Pure-Python ISO QR matrix check
    svg = mod.render_qr_svg("http://192.168.1.42:8785/")
    assert svg.startswith("<svg ")
    assert svg.endswith("</svg>")
    assert svg.count("<rect ") > 80

    httpd, info, _ = mod.create_server(host="127.0.0.1", port=0, app_dir=APP_DIR)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = info["local_url"].rstrip("/")
    try:
        # Root HTML
        with urllib.request.urlopen(f"{base}/", timeout=5) as r:
            assert r.status == 200
            assert "text/html" in r.headers["Content-Type"]
            html = r.read().decode("utf-8")
            assert "AitherAAC" in html
            assert "manifest.webmanifest" in html

        # Service worker header & content
        with urllib.request.urlopen(f"{base}/sw.js", timeout=5) as r:
            assert r.status == 200
            assert r.headers.get("Service-Worker-Allowed") == "/"
            assert "aither-aac-v1" in r.read().decode("utf-8")

        # Health & Pairing API
        with urllib.request.urlopen(f"{base}/health", timeout=5) as r:
            health = json.loads(r.read().decode("utf-8"))
            assert health["ok"] is True
            assert health["offline_ready"] is True

        with urllib.request.urlopen(f"{base}/api/pairing", timeout=5) as r:
            pair_api = json.loads(r.read().decode("utf-8"))
            assert pair_api["ok"] is True
            assert pair_api["qr_svg_url"] == "/api/qr.svg"

        with urllib.request.urlopen(f"{base}/api/qr.svg", timeout=5) as r:
            assert "image/svg+xml" in r.headers["Content-Type"]
            qr_body = r.read().decode("utf-8")
            assert "<svg" in qr_body and "<rect" in qr_body

        with urllib.request.urlopen(f"{base}/pair", timeout=5) as r:
            pair_html = r.read().decode("utf-8")
            assert "/api/qr.svg" in pair_html

        # Path traversal guard
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"{base}/../../etc/passwd", timeout=5)
        assert exc_info.value.code in (403, 404)
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_awnix_aac_cli_self_test():
    proc = subprocess.run(
        [sys.executable, str(LAUNCHER_PATH), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"--self-test failed:\n{proc.stdout}\n{proc.stderr}"
    assert "PASS:" in proc.stdout


def test_awnix_aac_default_port_and_systemd_service_unit():
    mod = _load_awnix_aac()
    assert mod.DEFAULT_PORT == 9470

    assert SERVICE_PATH.is_file(), f"Missing {SERVICE_PATH}"
    raw = SERVICE_PATH.read_bytes()
    assert b"\r\n" not in raw, "CRLF detected in awnix-aac.service"
    txt = raw.decode("utf-8")
    assert "ConditionUser=!root" in txt
    assert "KillMode=process" in txt
    assert "%h/.local/bin/awnix-aac --serve --port 9470 --no-open" in txt
    assert ("/home/" + "wzns") not in txt

    desktop_raw = DESKTOP_PATH.read_bytes()
    assert b"\r\n" not in desktop_raw, "CRLF detected in aither-aac.desktop"
    desktop_txt = desktop_raw.decode("utf-8")
    assert "Exec=awnix-aac --launch" in desktop_txt
    assert "StartupWMClass=awnix-app-aither-aac" in desktop_txt


def test_rolodex_v28_aither_aac_card_migration_and_desk_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    pal = _load_mod("awnix_palette_aac_test", PALETTE_PATH)
    assert pal.ROLODEX_SCHEMA_VERSION >= 28

    by_id = {it["id"]: it for it in pal.DEFAULT_AWNIX_ROLODEX}
    assert "aither-aac" in by_id
    card = by_id["aither-aac"]
    assert card["title"] == "AitherAAC Voice Board"
    assert card["target"] == "aither-aac"
    assert card["deck"] == "Create"
    assert card["favorite"] is True
    assert not card.get("adminOnly", False)
    assert ":9470" in card["subtitle"]

    # Migration from v27 auto-merges aither-aac for both platform and customer tenants
    v27_items = [
        {"id": "custom-tool", "title": "My Custom Tool", "subtitle": "Pinned", "kind": "url", "target": "https://example.com", "deck": "Custom"},
        {"id": "darkmatters", "title": "Dark Matters", "subtitle": "RPG", "kind": "app", "target": "darkmatters", "deck": "Play"},
    ]
    plat = {it["id"]: it for it in pal.migrate_rolodex_list(v27_items, version=27, customer_tenant=False)}
    assert "aither-aac" in plat and "custom-tool" in plat

    cust = {it["id"]: it for it in pal.migrate_rolodex_list(v27_items, version=27, customer_tenant=True)}
    assert "aither-aac" in cust and "custom-tool" in cust
    assert "darkmatters" not in cust

    # Rolodex launch command prefers ~/.local/bin/awnix-aac --launch when installed, else :9470
    fake_home = tmp_path / "aac_home"
    (fake_home / ".local" / "bin").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setattr(pal.shutil, "which", lambda _name: None)
    cmd_fallback = pal.rolodex_cmd_for_item(card)
    assert "127.0.0.1:9470" in cmd_fallback

    (fake_home / ".local" / "bin" / "awnix-aac").write_text("#!/bin/sh\n", encoding="utf-8")
    cmd_native = pal.rolodex_cmd_for_item(card)
    assert "awnix-aac" in cmd_native and "--launch" in cmd_native

    # Quick Controls search discovery (both "aitheraac" and "aither aac" and "aac")
    for q in ("aitheraac", "aither aac", "aac"):
        hits = {r["id"]: r for r in pal.headless_search(q)}
        assert "ctrl-aither-aac" in hits, f"ctrl-aither-aac missing for query {q!r}: {list(hits)}"
        assert "awnix-aac --launch" in hits["ctrl-aither-aac"]["cmd"]

    # Electron Desk Rolodex & launcher parity
    desk_src = ENCASING_SHELL_PATH.read_text(encoding="utf-8")
    m_ver = re.search(r"const ROLODEX_SCHEMA_VERSION = (\d+);", desk_src)
    assert m_ver is not None and int(m_ver.group(1)) >= 12
    assert 'id: "aither-aac"' in desk_src
    assert 'cmd === "app.aither-aac"' in desk_src
    assert "openLocalAac" in desk_src
    assert "127.0.0.1:${port}" in desk_src and "9470" in desk_src

    chk = subprocess.run(["node", "--check", str(ENCASING_SHELL_PATH)], capture_output=True, text=True, check=False)
    assert chk.returncode == 0, chk.stderr

    ref_html = LAUNCHER_HTML_PATHS[0].read_text(encoding="utf-8")
    assert 'cmd: "app.aither-aac"' in ref_html
    for lp in LAUNCHER_HTML_PATHS[1:]:
        lp_html = lp.read_text(encoding="utf-8")
        if lp.parent.name == "surfaces":
            lp_html = re.sub(r'(["\'])\.\./shared/', r"\1./shared/", lp_html)
        assert lp_html == ref_html, f"Launcher HTML drift in {lp}"


def test_fleet_checkin_includes_aac_xr_and_syncs_aac_comms_assets(tmp_path: Path):
    fc = _load_mod("awnix_fleet_checkin_aac_test", CHECKIN_PATH)
    assert "awnix-aac" in fc.BIN_FILES
    assert "awnix_xr_accessibility.py" in fc.BIN_FILES
    assert "awnix-aac.service" in fc.SYSTEMD_USER_FILES
    assert ".mjs" in fc.TEXT_SUFFIXES
    assert ".webmanifest" in fc.TEXT_SUFFIXES

    fake_home = tmp_path / "fleet_home"
    plan = fc._collect_artifact_plan(LINUX_DIR, home=fake_home)
    by_label = {item[4]: item for item in plan}
    for req in (
        "bin/awnix-aac",
        "bin/awnix_xr_accessibility.py",
        "systemd/awnix-aac.service",
        "desktop/aither-aac.desktop",
        "aither-aac/index.html",
        "aither-aac/aacCore.mjs",
        "aither-aac/aacApp.mjs",
        "aither-aac/manifest.webmanifest",
        "aither-aac/sw.js",
        "aither-aac/icon.svg",
        "aither-aac/README.md",
    ):
        assert req in by_label, f"Missing planned fleet artifact: {req}"

    # Verify destination path maps apps/aac-comms -> ~/.local/share/aither-aac
    idx_dst = by_label["aither-aac/index.html"][1]
    assert idx_dst == fake_home / ".local" / "share" / "aither-aac" / "index.html"

    # Verify active restart triggers cover both awnix-aac.service and awnix_xr_accessibility.py
    trig_map = dict(fc.ACTIVE_UNIT_RESTART_TRIGGERS)
    assert "awnix-aac.service" in trig_map
    assert {"awnix-aac", "awnix-aac.service", "aither-aac"} <= set(trig_map["awnix-aac.service"])
    assert "awnix_xr_accessibility.py" in trig_map["awnix-xr.service"]


def test_native_launch_hooks_open_app_mission_control_and_aitherone():
    open_app_txt = OPEN_APP_PATH.read_text(encoding="utf-8")
    assert "aither-aac|aac|aither-aac://*" in open_app_txt
    assert "awnix-aac.service" in open_app_txt
    assert "AWNIX_AAC_PORT:-9470" in open_app_txt

    mc_txt = MC_SERVER_PATH.read_text(encoding="utf-8")
    assert 'if p == "/api/aac/status":' in mc_txt
    assert 'if p == "/api/aac/launch":' in mc_txt
    assert 'if act in ("aither-aac", "aac", "launch_aac"):' in mc_txt
    assert "awnix-aac --launch" in mc_txt

    a1_txt = AITHERONE_SERVER_PATH.read_text(encoding="utf-8")
    assert 'if p == "/api/apps/aac/status":' in a1_txt
    assert '"/api/apps/aac/launch"' in a1_txt
    assert "AWNIX_AAC_PORT" in a1_txt

    # Verify on-demand health check against a live ephemeral server
    mod = _load_awnix_aac()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    free_port = sock.getsockname()[1]
    sock.close()
    assert mod.is_server_healthy(port=free_port, timeout=0.2) is False

    httpd, info, _ = mod.create_server(host="127.0.0.1", port=0, app_dir=APP_DIR)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        live_port = int(info["port"])
        assert mod.is_server_healthy(port=live_port, timeout=1.0) is True
        ok, url = mod.ensure_server_running(port=live_port, app_dir=APP_DIR, timeout=1.0)
        assert ok is True
        assert url == f"http://127.0.0.1:{live_port}/"
    finally:
        httpd.shutdown()
        httpd.server_close()
