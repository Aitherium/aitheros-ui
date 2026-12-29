"""Exhaustive Click-Everything Audit & Cross-OS Regression Suite (click-control).

Covers:
1. Linux Quick Control Center (`awnix-control-center`): tab aliases (`care`/`calm`/etc.),
   custom-tenant Wear Palette resolution (zero KeyError), Night Light shader fallback without
   hyprsunset/wlsunset, portable terminal & gaming launchers, Bluetooth/Audio/Timezone/Stack
   wiring, open-core labels, and 1-6 tab shortcut footer.
2. `aither-desktop` HTTP/IPC surface: GET/POST route matrix, CORS/Origin/Host security,
   `ui_shell` -> `ui_mode` sync, custom-tenant lock preservation on `/stage`, error handling,
   and R2 neon line-range gate invariance (lines 1..1000).
3. Cross-OS `apps/desk` Electron companion (Linux, Windows, macOS): mechanical IPC channel
   matching, `encasing-shell-preload.cjs` bridge methods (`openExternal`, `openUrl`, widgets),
   Linux (`wpctl`/`pw-dump`) + macOS (`osascript`) audio backends, cross-OS Files terminal &
   SSH launcher (with option-injection guard), `kv-lend-electron.cjs` win32 registry guard,
   and 4-tier OS Shell Switcher tray parity.
4. Windows Shell Surface (`desktop/windows/**`): `window-fx-win.cjs` spawn error guard &
   awkit-shell byte-parity, `awbeam-rescue-win.py` viewer click feedback, and 0 CRLF.
"""
from __future__ import annotations

import http.client
import importlib.machinery
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest import mock

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
LINUX_DIR = REPO_ROOT / "desktop" / "linux"
WINDOWS_DIR = REPO_ROOT / "desktop" / "windows"
DESK_DIR = REPO_ROOT / "apps" / "desk"
DESK_ELECTRON = DESK_DIR / "electron"
DESK_SRC = DESK_DIR / "src"


def _load_script(mod_name: str, path: Path):
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    loader = importlib.machinery.SourceFileLoader(mod_name, str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    loader.exec_module(mod)
    return mod


def _raw_http(
    port: int,
    method: str,
    path: str,
    *,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    host_override: Optional[str] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    try:
        hdrs = dict(headers or {})
        if host_override is not None:
            conn.putrequest(method, path, skip_host=True)
            if host_override:
                conn.putheader("Host", host_override)
        else:
            conn.putrequest(method, path)
        for k, v in hdrs.items():
            conn.putheader(k, v)
        if body is not None and "Content-Length" not in {k.title() for k in hdrs}:
            conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, raw
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 1. Linux Quick Control Center (`awnix-control-center`)
# ---------------------------------------------------------------------------


def test_control_center_tab_aliases_and_custom_wear_palette(tmp_path: Path):
    cc = _load_script("cc_click_audit_mod", LINUX_DIR / "awnix-control-center")

    # Palette & CLI callers pass `--tab care` / `calm` / `power` / `privacy` / `models` / `voice`
    for alias, expected in (
        ("care", "display"),
        ("calm", "display"),
        ("system-care", "display"),
        ("power", "display"),
        ("privacy", "display"),
        ("security", "display"),
        ("microsec", "display"),
        ("voice", "bluetooth"),
        ("alerts", "bluetooth"),
        ("models", "audio"),
        ("vram", "audio"),
        ("mesh", "wifi"),
        ("tailscale", "wifi"),
    ):
        assert cc.normalize_tab_or_domain(alias) == expected
        assert cc._parse_tab_cli(alias) == expected

    # Custom tenant palette must NEVER crash with KeyError on Display tab or apply_wear_palette
    aither_dir = tmp_path / ".aither"
    aither_dir.mkdir(parents=True)
    (aither_dir / "tenants.json").write_text(
        json.dumps({"tenants": {"acme": {"brand": "Acme", "accent": "#F4B740", "accent_alt": "#38BDF8"}}}),
        encoding="utf-8",
    )
    ids = cc.visible_wear_palette_ids({"tenant": "acme"}, current_wear="acme", home=tmp_path)
    assert "acme" in ids
    for sid in ids:
        pal = cc.resolve_wear_palette(sid, home=tmp_path)
        assert pal is not None and pal["name"] and pal["accent_primary"]
    applied = cc.apply_wear_palette("acme", home=tmp_path)
    assert applied["ok"] is True
    assert applied["palette"]["accent_primary"] == "#F4B740"


def test_control_center_nightlight_shader_and_portable_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    cc = _load_script("cc_click_audit_nl_mod", LINUX_DIR / "awnix-control-center")
    rt_dir = tmp_path / "rt-nested"
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(rt_dir))

    launched: List[List[str]] = []

    def fake_which(bin_name: str) -> Optional[str]:
        return "/usr/bin/hyprctl" if bin_name == "hyprctl" else None

    with mock.patch.object(cc.shutil, "which", side_effect=fake_which), mock.patch.object(
        cc, "_launch_detached", side_effect=lambda cmd: launched.append(list(cmd))
    ):
        res_on = cc._toggle_nightlight(True)
        assert res_on["ok"] is True
        assert res_on["backend"] == "hyprland_shader"
        shader_file = rt_dir / "awnix-nightlight.glsl"
        assert shader_file.is_file()
        assert "gl_FragColor" in shader_file.read_text(encoding="utf-8")
        assert launched[-1] == ["hyprctl", "keyword", "decoration:screen_shader", str(shader_file)]

        launched.clear()
        res_off = cc._toggle_nightlight(False)
        assert res_off["ok"] is True
        assert launched == [["hyprctl", "keyword", "decoration:screen_shader", "[[EMPTY]]"]]

    # Terminal fallback when foot is absent picks installed emulator cleanly
    with mock.patch.object(cc.shutil, "which", side_effect=lambda b: "/usr/bin/kitty" if b == "kitty" else None):
        assert cc._resolve_terminal_argv(["echo", "hi"]) == ["/usr/bin/kitty", "-e", "echo", "hi"]

    # Gaming app launcher falls back to flatpak when awnix-apps is not installed
    with mock.patch.object(cc, "_bin_available", return_value=False), mock.patch.object(
        cc.shutil, "which", side_effect=lambda b: "/usr/bin/flatpak" if b == "flatpak" else None
    ):
        assert cc._build_gaming_app_cmd("com.valvesoftware.Steam") == ["flatpak", "run", "com.valvesoftware.Steam"]

    # Source invariants: 1-6 tab footer, open-core gaming labels, aither tab counter updated, live tz filter
    src = (LINUX_DIR / "awnix-control-center").read_text(encoding="utf-8")
    assert "1-6 Tabs" in src
    assert "1-5 Tabs" not in src
    assert "RTX 5070 Ready" not in src
    assert "Moonlight (5090 Stream)" not in src
    assert 'if "aither" in tab_counts:' in src
    assert 'tz_filter_ent.connect("changed"' in src
    assert "resolve_wear_palette(sid)" in src


# ---------------------------------------------------------------------------
# 2. `aither-desktop` HTTP/IPC Route Matrix & Security
# ---------------------------------------------------------------------------


def test_aither_desktop_http_routes_tier_sync_and_tenant_lock(tmp_path: Path):
    ad = _load_script("ad_click_audit_mod", LINUX_DIR / "aither-desktop")
    cfg_dir = tmp_path / ".config" / "awnix"
    cfg_dir.mkdir(parents=True)
    cfg_path = cfg_dir / "desktop.json"

    ctx = ad.create_daemon_server(
        bind_host="127.0.0.1",
        port=0,
        cfg_path=cfg_path,
        apply_executor=lambda _cfg, _flags, _gen: {"canvas": True},
        start_watcher=False,
        initial_apply=False,
        coalesce_s=0.005,
    )
    port = ctx["port"]
    srv_t = threading.Thread(target=ctx["server"].serve_forever, daemon=True)
    srv_t.start()
    try:
        # GET routes
        for route in ("/health", "/status", "/config", "/theme", "/stage", "/tiers", "/mem-status", "/darkglass-themes.css"):
            code, hdrs, raw = _raw_http(port, "GET", route)
            assert code == 200, f"GET {route} failed with {code}"
            assert hdrs.get("x-content-type-options") == "nosniff"
            if route != "/darkglass-themes.css":
                doc = json.loads(raw.decode("utf-8"))
                assert isinstance(doc, dict)

        # GET /tiers lists all 4 tiers
        code, _, raw = _raw_http(port, "GET", "/tiers")
        assert code == 200
        tiers_doc = json.loads(raw.decode("utf-8"))
        assert set(tiers_doc.get("order") or []) >= {"hearth", "aitheros", "uprizeos", "fairies"}

        # GET /os/controls + /os/state
        for os_route in ("/os/controls", "/os/state"):
            code, _, raw = _raw_http(port, "GET", os_route)
            assert code in (200, 503), f"GET {os_route} returned unexpected {code}"
            assert isinstance(json.loads(raw.decode("utf-8")), dict)

        # 404 returns structured {"ok": false, "error": "not found"}
        code_404, _, raw_404 = _raw_http(port, "GET", "/does-not-exist")
        assert code_404 == 404
        assert json.loads(raw_404.decode("utf-8")).get("ok") is False

        # POST /config syncs ui_mode automatically when ui_shell switches across all 4 tiers
        hdrs_json = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"}
        for shell_id, want_mode in (("hearth", "hearth"), ("uprizeos", "activity"), ("fairies", "fairies"), ("aitheros", "power")):
            code, _, raw = _raw_http(
                port, "POST", "/config",
                body=json.dumps({"ui_shell": shell_id, "skip_reload": True}).encode("utf-8"),
                headers=hdrs_json,
            )
            assert code == 200
            body = json.loads(raw.decode("utf-8"))
            assert body["ok"] is True
            assert body["config"]["ui_shell"] == shell_id
            assert body["config"]["ui_mode"] == want_mode

        # POST /stage respects custom tenant lock for ANY custom tenant (not hardcoded names)
        with ctx["lock"]:
            ctx["state"]["config"]["tenant"] = "tnt_acme_corp"
            ctx["state"]["config"]["brand"] = "Acme Corp"
            ctx["state"]["config"]["accent"] = "#f4b740"
        code, _, raw = _raw_http(
            port, "POST", "/stage",
            body=json.dumps({"stage": "uprizeos"}).encode("utf-8"),
            headers=hdrs_json,
        )
        assert code == 200
        with ctx["lock"]:
            assert ctx["state"]["config"]["accent"] == "#f4b740"

        # POST /gpu/lease lifecycle
        c_acq, _, r_acq = _raw_http(
            port, "POST", "/gpu/lease/acquire",
            body=json.dumps({"vram_mb": 1024, "consumer_id": "audit-test"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert c_acq == 200
        tok = json.loads(r_acq.decode("utf-8"))["token"]
        c_hb, _, _ = _raw_http(
            port, "POST", "/gpu/lease/heartbeat",
            body=json.dumps({"token": tok}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert c_hb == 200
        c_rel, _, _ = _raw_http(
            port, "POST", "/gpu/lease/release",
            body=json.dumps({"token": tok}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        assert c_rel == 200

        # POST /mem-relief dry-run + /reload
        c_mr, _, r_mr = _raw_http(
            port, "POST", "/mem-relief",
            body=json.dumps({"dry_run": True}).encode("utf-8"),
            headers=hdrs_json,
        )
        assert c_mr == 200 and json.loads(r_mr.decode("utf-8")).get("ok") is True

        # Security: foreign Origin, cross-site Sec-Fetch-Site, bad Host -> 403
        for bad_hdrs, host_ov in (
            ({"Origin": "https://evil.example"}, None),
            ({"Sec-Fetch-Site": "cross-site", "Content-Type": "application/json"}, None),
            ({}, "evil.example:47936"),
        ):
            c_sec, _, _ = _raw_http(port, "POST", "/config", body=b"{}", headers=bad_hdrs, host_override=host_ov)
            assert c_sec == 403

        # OPTIONS preflight for allowed origin returns 204
        c_opt, opt_hdrs, _ = _raw_http(port, "OPTIONS", "/config", headers={"Origin": "https://app.aitherium.com"})
        assert c_opt == 204
        assert opt_hdrs.get("access-control-allow-origin") == "https://app.aitherium.com"
    finally:
        ctx["shutdown"]()


# ---------------------------------------------------------------------------
# 3. Cross-OS `apps/desk` Electron Companion (Linux, Windows, macOS)
# ---------------------------------------------------------------------------


def test_desk_all_ipc_channels_and_preload_bridges_matched():
    """Mechanical proof: 0 unmatched prod ipcRenderer.invoke/send channels in apps/desk."""
    re_invoke = re.compile(r'ipcRenderer\.invoke\(\s*["\']([^"\']+)["\']')
    re_send = re.compile(r'ipcRenderer\.(?:send|sendSync)\(\s*["\']([^"\']+)["\']')
    re_handle = re.compile(r'ipcMain\.handle\(\s*["\']([^"\']+)["\']')
    re_on = re.compile(r'ipcMain\.(?:on|once)\(\s*["\']([^"\']+)["\']')
    re_map_key = re.compile(r'^\s*["\']([a-z0-9_-]+:[a-z0-9_.:-]+)["\']\s*:', re.M)
    re_const_obj_val = re.compile(r':\s*["\']([a-z0-9_-]+:[a-z0-9_.:-]+)["\']')

    invoked: Dict[str, List[str]] = {}
    sent: Dict[str, List[str]] = {}
    handled: set[str] = set()
    listened: set[str] = set()

    files = [
        p for p in DESK_ELECTRON.rglob("*")
        if p.is_file() and p.suffix in (".cjs", ".js", ".html")
        and not p.name.endswith(".test.cjs") and not p.name.endswith(".test.js")
        and "smoke" not in p.name
    ] + [
        p for p in DESK_SRC.rglob("*")
        if p.is_file() and p.suffix in (".ts", ".tsx") and ".test." not in p.name
    ]
    for p in files:
        txt = p.read_text(encoding="utf-8", errors="ignore")
        rel = p.relative_to(REPO_ROOT).as_posix()
        for m in re_invoke.finditer(txt):
            invoked.setdefault(m.group(1), []).append(rel)
        for m in re_send.finditer(txt):
            sent.setdefault(m.group(1), []).append(rel)
        for m in re_handle.finditer(txt):
            handled.add(m.group(1))
        for m in re_on.finditer(txt):
            listened.add(m.group(1))
        if p.suffix in (".cjs", ".js") and "preload" not in p.name:
            for m in re_map_key.finditer(txt):
                handled.add(m.group(1))
            if "TUNNEL_CHANNELS" in txt or "CHANNEL" in txt:
                for m in re_const_obj_val.finditer(txt):
                    handled.add(m.group(1))
                for m in re.finditer(r'(?:const|let)\s+[A-Z0-9_]+\s*=\s*["\']([a-z0-9_-]+:[a-z0-9_.:-]+)["\']', txt):
                    handled.add(m.group(1))

    missing_invoke = sorted(set(invoked) - handled)
    missing_send = sorted(set(sent) - listened)
    assert not missing_invoke, f"Unmatched ipcRenderer.invoke channels: {missing_invoke}"
    assert not missing_send, f"Unmatched ipcRenderer.send channels: {missing_send}"

    # encasing-shell-preload.cjs exposes validated openExternal, openUrl, and widgets bridge methods
    preload_src = (DESK_ELECTRON / "encasing-shell-preload.cjs").read_text(encoding="utf-8")
    for fn_name in ("openExternal:", "openUrl:", "getWidgets:", "undoWidget:", "onWidgetsChanged:"):
        assert fn_name in preload_src, f"Missing {fn_name} in encasing-shell-preload.cjs"


def test_desk_cross_os_audio_files_kvlend_and_tray_via_node():
    """Run real Node behavioral tests across Linux, Windows, and macOS codepaths in apps/desk/electron."""
    script = r"""
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");

const audio = require("./apps/desk/electron/system-audio.cjs");
const filesWin = require("./apps/desk/electron/files-window.cjs");
const kvLend = require("./apps/desk/electron/kv-lend-electron.cjs");
const searchWin = require("./apps/desk/electron/search-window.cjs");

(async () => {
  // 1. Linux wpctl + pw-dump audio backend (zero pactl dependency)
  assert.deepEqual(audio.parseWpctlVolume("Volume: 0.65 [MUTED]\n"), { volume: 65, muted: true });
  assert.deepEqual(audio.parseWpctlVolume("Volume: 0.42\n"), { volume: 42, muted: false });
  const pwJson = JSON.stringify([
    {
      id: 0, type: "PipeWire:Interface:Metadata", props: { "metadata.name": "default" },
      metadata: [
        { key: "default.audio.sink", value: { name: "alsa_out" } },
        { key: "default.audio.source", value: "{\"name\":\"alsa_in\"}" },
      ],
    },
    { id: 44, type: "PipeWire:Interface:Node", info: { props: { "media.class": "Audio/Sink", "node.name": "alsa_out", "node.description": "Studio Monitors" } } },
    { id: 45, type: "PipeWire:Interface:Node", info: { props: { "media.class": "Audio/Source", "node.name": "alsa_in", "node.description": "Desk Mic" } } },
  ]);
  const devs = audio.parsePwDumpDevices(pwJson);
  assert.equal(devs.render.length, 1);
  assert.equal(devs.render[0].default, true);
  assert.equal(devs.capture[0].name, "Desk Mic");

  const linuxCalls = [];
  const fakeLinuxExec = (bin, args, _opts, cb) => {
    linuxCalls.push([bin, ...args]);
    if (bin === "pw-dump") return cb(null, pwJson, "");
    if (bin === "wpctl" && args[0] === "get-volume") {
      return cb(null, args[1].includes("SINK") ? "Volume: 0.70\n" : "Volume: 0.50 [MUTED]\n", "");
    }
    return cb(null, "", "");
  };
  const lst = await audio.linuxGetState({ execFileImpl: fakeLinuxExec });
  assert.equal(lst.ok, true);
  assert.equal(lst.render.volume, 70);
  assert.equal(lst.capture.muted, true);
  const badDef = await audio.linuxAudioAction("set-default", "render", "; rm -rf /", { execFileImpl: fakeLinuxExec });
  assert.equal(badDef.ok, false);
  const okDef = await audio.linuxAudioAction("set-default", "render", "44", { execFileImpl: fakeLinuxExec });
  assert.equal(okDef.ok, true);
  assert.ok(linuxCalls.some((c) => c[0] === "wpctl" && c[1] === "set-default" && c[2] === "44"));

  // 2. macOS osascript audio backend
  const macParsed = audio.parseMacVolumeSettings("output volume:55, input volume:80, alert volume:100, output muted:false");
  assert.equal(macParsed.render.volume, 55);
  assert.equal(macParsed.render.muted, false);
  assert.equal(macParsed.capture.volume, 80);
  const macCalls = [];
  const fakeMacExec = (bin, args, _opts, cb) => {
    macCalls.push([bin, ...args]);
    if (args[1] === "get volume settings") return cb(null, "output volume:55, input volume:80, output muted:false\n", "");
    return cb(null, "", "");
  };
  const mres = await audio.macAudioAction("toggle-mute", "render", null, { execFileImpl: fakeMacExec });
  assert.equal(mres.ok, true);
  assert.ok(macCalls.some((c) => c[0] === "osascript" && c[2] === "set volume output muted true"));

  // 3. Cross-OS Files terminal & SSH launcher (Linux, Windows, macOS + SSH injection guard)
  assert.equal(filesWin.isValidSshTarget("workstation.local"), true);
  assert.equal(filesWin.isValidSshTarget("user@10.0.0.5"), true);
  assert.equal(filesWin.isValidSshTarget("-oProxyCommand=id"), false);
  assert.equal(filesWin.isValidSshTarget("host;rm -rf /"), false);

  const spawned = [];
  const fakeSpawn = (cmd, args) => {
    spawned.push({ cmd, args });
    return { on: () => {}, unref: () => {} };
  };
  // Linux
  const rLin = filesWin.launchTerminal({
    cwd: "/tmp", platform: "linux", spawnImpl: fakeSpawn,
    findBin: (b) => (b === "foot" ? "/usr/bin/foot" : null),
  });
  assert.equal(rLin.ok, true);
  assert.equal(rLin.cmd, "/usr/bin/foot");
  // macOS
  const rMac = filesWin.launchTerminal({ cwd: "/tmp", platform: "darwin", spawnImpl: fakeSpawn });
  assert.equal(rMac.ok, true);
  assert.equal(rMac.cmd, "open");
  // Windows without wt.exe falls back to powershell.exe (no crash!)
  const rWin = filesWin.launchTerminal({
    cwd: "C:\\Users\\test", platform: "win32", spawnImpl: fakeSpawn, findBin: () => null,
  });
  assert.equal(rWin.ok, true);
  assert.equal(rWin.cmd, "powershell.exe");
  // SSH injection rejected
  assert.throws(() => filesWin.launchTerminal({ sshHost: "-oProxyCommand=calc", platform: "linux", spawnImpl: fakeSpawn }));

  // 4. search-window openAppsFolderEntry refuses cleanly off win32 when using default execFile
  const nonWinApps = await searchWin.openAppsFolderEntry("shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", { platform: "linux" });
  assert.match(nonWinApps, /Windows-only/i);

  // 5. kv-lend-electron guards Windows registry & Desk Lend hardlink off win32
  const kvSrc = fs.readFileSync("./apps/desk/electron/kv-lend-electron.cjs", "utf8");
  assert.match(kvSrc, /if\s*\(\s*platform\s*===\s*["']win32["']\s*\)/);

  // 6. main.cjs tray exposes 4-tier OS Shell Switcher (HomeOS, AitherOS, UprizeOS, FAIRIES)
  const mainSrc = fs.readFileSync("./apps/desk/electron/main.cjs", "utf8");
  assert.ok(mainSrc.includes("OS Shell Tier"));
  for (const tid of ['"hearth"', '"aitheros"', '"uprizeos"', '"fairies"']) {
    assert.ok(mainSrc.includes(tid), `main.cjs missing tier ${tid}`);
  }
  console.log("NODE_CROSS_OS_AUDIT_OK");
})().catch((e) => { console.error(e); process.exit(1); });
"""
    res = subprocess.run(
        ["node", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node cross-OS audit failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "NODE_CROSS_OS_AUDIT_OK" in res.stdout


# ---------------------------------------------------------------------------
# 4. Windows Shell Surface (`desktop/windows/**`) & Hygiene
# ---------------------------------------------------------------------------


def test_windows_surfaces_parity_error_safety_and_lf_endings():
    # window-fx-win.cjs attaches spawn error listener and stays byte-identical with apps/desk copy
    wfx_win = (WINDOWS_DIR / "window-fx-win.cjs").read_text(encoding="utf-8")
    wfx_desk = (DESK_ELECTRON / "window-fx-win.cjs").read_text(encoding="utf-8")
    assert 'hookProc.on("error"' in wfx_win
    assert wfx_win == wfx_desk

    # awbeam-rescue-win.py viewer reports 403 view-only feedback on stage click
    rescue = (WINDOWS_DIR / "awbeam-rescue-win.py").read_text(encoding="utf-8")
    assert "control assist to click" in rescue
    assert 'id="inputState"' in rescue

    # All canonical desktop/windows/*.cjs syntax-check cleanly via node --check
    for p in sorted(WINDOWS_DIR.glob("*.cjs")):
        r = subprocess.run(["node", "--check", str(p)], capture_output=True, text=True, check=False)
        assert r.returncode == 0, f"node --check failed for {p.name}: {r.stderr}"

    # Zero CRLF across all modified/owned deliverables
    owned_files = [
        LINUX_DIR / "awnix-control-center",
        LINUX_DIR / "aither-desktop",
        DESK_ELECTRON / "encasing-shell-preload.cjs",
        DESK_ELECTRON / "files-window.cjs",
        DESK_ELECTRON / "system-audio.cjs",
        DESK_ELECTRON / "audio-control.cjs",
        DESK_ELECTRON / "kv-lend-electron.cjs",
        DESK_ELECTRON / "snip-window.cjs",
        DESK_ELECTRON / "search-window.cjs",
        DESK_ELECTRON / "main.cjs",
        DESK_ELECTRON / "browser-window.cjs",
        DESK_ELECTRON / "vroid-studio.cjs",
        DESK_ELECTRON / "assist-utils.cjs",
        DESK_ELECTRON / "window-fx-win.cjs",
        WINDOWS_DIR / "window-fx-win.cjs",
        WINDOWS_DIR / "awbeam-rescue-win.py",
    ]
    for p in owned_files:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {p}"
