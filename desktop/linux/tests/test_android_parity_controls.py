"""Android Feature & UX Parity tests for awnix-control-center and cross-OS awkit-shell / Electron IPC."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


LINUX_DIR = Path(__file__).resolve().parent.parent
UI_ROOT = LINUX_DIR.parent.parent
CC_BIN = LINUX_DIR / "awnix-control-center"
MC_HTML = UI_ROOT / "packages" / "awkit-shell" / "surfaces" / "encasing-shell-mission-control.html"
RIGHT_HTML = UI_ROOT / "packages" / "awkit-shell" / "surfaces" / "encasing-shell-right.html"
DESK_ELECTRON_DIR = Path("/var/mnt/d/desk/electron")
ANDROID_ROOT = Path("/var/mnt/c/AitherOS-Fresh/awdk/android")


def _load_cc():
    loader = importlib.machinery.SourceFileLoader("awnix_cc_parity_mod", str(CC_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_preserves_valid_tabs_and_maps_four_android_mdm_domains():
    mod = _load_cc()
    assert mod.VALID_TABS == ("wifi", "bluetooth", "audio", "display", "gaming", "aither")
    assert mod.ANDROID_DOMAINS == ("fleet", "fairies", "local_ai", "system", "gaming", "aither")

    assert mod.parse_daemon_command("toggle wifi") == ("toggle", "wifi")
    assert mod.parse_daemon_command("show audio") == ("show", "audio")
    assert mod.parse_daemon_command("bench display") == ("bench", "display")
    assert mod.parse_daemon_command("show gaming") == ("show", "gaming")
    assert mod.parse_daemon_command("show aither") == ("show", "aither")
    assert mod.parse_daemon_command("hide") == ("hide", "wifi")

    assert mod.parse_daemon_command("show fleet") == ("show", "wifi")
    assert mod.parse_daemon_command("toggle fairies") == ("toggle", "bluetooth")
    assert mod.parse_daemon_command("show local_ai") == ("show", "audio")
    assert mod.parse_daemon_command("show local-ai") == ("show", "audio")
    assert mod.parse_daemon_command("show system") == ("show", "display")

    src = CC_BIN.read_text(encoding="utf-8")
    for label in ('"Fleet"', '"Fairies"', '"Local AI"', '"System"', '"Gaming"'):
        assert label in src


def test_mesh_target_worker_lending_and_hearth_consent_persistence():
    mod = _load_cc()
    with tempfile.TemporaryDirectory(prefix="awnix-mdm-persist-") as td:
        home = Path(td)

        # 1. All 6 Android mesh targets + 4 postures persist atomically
        for target in ("auto", "dgx-spark", "pc", "awnix0", "optiplex", "phone"):
            res = mod.write_mesh_target(target=target, posture="heavy-moe", home=home)
            assert res["ok"] is True
            assert res["target"] == target
            assert res["posture"] == "heavy-moe"
        disk_mesh = json.loads((home / ".aither" / "mesh-target.json").read_text(encoding="utf-8"))
        assert disk_mesh["target"] == "phone"
        assert disk_mesh["posture"] == "heavy-moe"
        assert mod.normalize_mesh_target("spark") == "dgx-spark"
        assert mod.normalize_mesh_target("5090") == "pc"
        assert mod.normalize_mesh_target("5070") == "awnix0"

        # 2. Worker & KVHolder lending clamps parallel 1..4
        wl = mod.write_worker_lending(
            {"worker_on": True, "kv_lending": True, "only_charging": False, "only_wifi": True, "parallel": 99},
            home=home,
        )
        assert wl["ok"] is True
        assert wl["worker_on"] is True
        assert wl["kv_lending"] is True
        assert wl["only_charging"] is False
        assert wl["only_wifi"] is True
        assert wl["parallel"] == 4
        wl_low = mod.write_worker_lending({"parallel": 0}, home=home)
        assert wl_low["parallel"] == 1

        # 3. Hearth read-only consent + Wear palette alignment
        hc = mod.write_hearth_consent(
            {"calendar_read_only": True, "mail_read_only": True, "continuous_voice": True},
            home=home,
        )
        assert hc["ok"] is True
        assert hc["calendar_read_only"] is True
        assert hc["mail_read_only"] is True
        assert hc["continuous_voice"] is True

        for pal_id, expected_accent in (
            ("aither", "#00E5FF"),
            ("hearth", "#FF8950"),
            ("violet", "#907AE9"),
            ("gargbot", "#F4B740"),
        ):
            pal_res = mod.apply_wear_palette(pal_id, home=home)
            assert pal_res["ok"] is True
            assert pal_res["wear_style"] == pal_id
            dg = json.loads((home / ".aither" / "darkglass-theme.json").read_text(encoding="utf-8"))
            assert dg["accent_primary"] == expected_accent
            live = json.loads((home / ".config" / "awnix" / "theme" / "darkglass-live.json").read_text(encoding="utf-8"))
            assert live["accent"] == expected_accent


def test_child_lite_guard_blocks_lending_mesh_pairing_and_hearth_switches():
    mod = _load_cc()
    with tempfile.TemporaryDirectory(prefix="awnix-child-guard-") as td:
        home = Path(td)
        res = mod.write_hearth_consent({"profile_kind": "child"}, home=home)
        assert res["ok"] is True
        assert res["child_restricted"] is True

        assert mod.write_mesh_target("dgx-spark", home=home)["ok"] is False
        assert mod.write_worker_lending({"worker_on": True}, home=home)["ok"] is False
        assert mod.write_hearth_consent({"calendar_read_only": True}, home=home)["ok"] is False
        assert mod.write_hearth_consent({"mail_read_only": True}, home=home)["ok"] is False
        assert mod.write_hearth_consent({"continuous_voice": True}, home=home)["ok"] is False
        assert mod.submit_pair_code("ABCD-2345", home=home)["ok"] is False

        snap = mod.read_worker_lending(home=home)
        assert snap["worker_on"] is False
        assert snap["kv_lending"] is False
        assert snap["child_restricted"] is True

        # Also detects child_device=true from auth.json profile
        home2 = Path(td) / "auth-child"
        (home2 / ".aither").mkdir(parents=True)
        (home2 / ".aither" / "auth.json").write_text(
            json.dumps({"active_profile": "kid", "profiles": {"kid": {"profile_kind": "child"}}}),
            encoding="utf-8",
        )
        assert mod.read_device_policy(home=home2)["child_restricted"] is True
        assert mod.write_worker_lending({"worker_on": True}, home=home2)["ok"] is False


def test_device_link_pair_code_normalization_and_authorize():
    mod = _load_cc()
    assert mod.normalize_pair_code("abcd2345") == "ABCD-2345"
    assert mod.normalize_pair_code("ab cd-2345") == "ABCD-2345"
    assert mod.normalize_pair_code("https://app.aitherium.com/auth/device?code=wxyz6789") == "WXYZ-6789"
    assert mod.normalize_pair_code("https://idp.aitherium.com/link?user_code=qwer1234") == "QWER-1234"
    assert mod.normalize_pair_code("aither://link?code=zxcv4321") == "ZXCV-4321"
    assert mod.normalize_pair_code("https://evil.example/auth/device?code=ABCD2345") is None
    assert mod.normalize_pair_code("bad") is None
    assert mod.build_device_link_url("abcd2345") == "https://app.aitherium.com/auth/device?code=ABCD-2345"

    with tempfile.TemporaryDirectory(prefix="awnix-pair-") as td:
        home = Path(td)
        opened = []
        res_off = mod.submit_pair_code("abcd2345", home=home, opener=opened.append)
        assert res_off["ok"] is True
        assert res_off["code"] == "ABCD-2345"
        assert opened == ["https://app.aitherium.com/auth/device?code=ABCD-2345"]

        def fake_post(url, body, headers):
            assert url == "https://app.aitherium.com/api/auth/device-authorize"
            assert body == {"user_code": "ABCD-2345"}
            return 200, {"status": "authorized", "client_name": "Pixel Watch"}

        res_on = mod.submit_pair_code("abcd-2345", home=home, post_fn=fake_post)
        assert res_on["ok"] is True
        assert res_on["client_name"] == "Pixel Watch"


def test_cross_os_surfaces_and_electron_mc_ipc_android_parity():
    mc_html = MC_HTML.read_text(encoding="utf-8")
    right_html = RIGHT_HTML.read_text(encoding="utf-8")

    # Mission Control: 8 Android clusters + 4 MDM domains + urgency/quorum + Wear palettes
    for cluster in ("Home", "Agents", "Make", "Community", "You", "Fleet", "Market", "More"):
        assert cluster in mc_html
    for marker in ("mesh.target", "worker.set", "pair.code", "hearth.consent", "badge-urg", "badge-quorum"):
        assert marker in mc_html

    # Right sidecar: Connect tab Pair Code + PC Link + Auto-relisten + System MDM + Inbox urgency/quorum
    for marker in ("pairCodeInput", "pairCodeBtn", "pcLinkBtn", "autoRelistenChk", "meshTargetCard", "workerCard", "hearthCard", "urg-tag", "quorum-tag"):
        assert marker in right_html

    encasing_cjs = DESK_ELECTRON_DIR / "encasing-shell.cjs"
    preload_cjs = DESK_ELECTRON_DIR / "encasing-shell-preload.cjs"
    node_bin = shutil.which("node")
    if not (encasing_cjs.is_file() and preload_cjs.is_file() and node_bin):
        pytest.skip("Electron desk repo or node unavailable")

    preload_src = preload_cjs.read_text(encoding="utf-8")
    for fn_name in ("mcSnapshot", "mcExec", "setMeshTarget", "setWorkerLending", "submitPairCode", "setHearthConsent"):
        assert fn_name in preload_src

    with tempfile.TemporaryDirectory(prefix="awnix-mc-ipc-") as td:
        js = f"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {{ createEncasingShell }} = require({json.dumps(str(encasing_cjs))});
(async () => {{
  const handles = new Map();
  const mockElectron = {{
    ipcMain: {{ handle: (ch, fn) => handles.set(ch, fn), on: () => {{}} }},
    BrowserWindow: class {{
      constructor() {{ this.webContents = {{ send: () => {{}}, once: () => {{}}, isLoading: () => false }}; }}
      isDestroyed() {{ return false; }}
      setAlwaysOnTop() {{}}
      loadFile() {{}}
      on() {{}}
      once() {{}}
      show() {{}}
      hide() {{}}
      focus() {{}}
      close() {{}}
    }},
    screen: {{
      getPrimaryDisplay: () => ({{ bounds: {{ x: 0, y: 0, width: 1920, height: 1080 }}, workArea: {{ x: 0, y: 0, width: 1920, height: 1040 }} }}),
      getDisplayNearestPoint: () => ({{ bounds: {{ x: 0, y: 0, width: 1920, height: 1080 }}, workArea: {{ x: 0, y: 0, width: 1920, height: 1040 }} }}),
      getCursorScreenPoint: () => ({{ x: 960, y: 540 }}),
    }},
    shell: {{ openExternal: () => {{}} }},
  }};
  const homeDir = {json.dumps(td)};
  const sh = createEncasingShell({{
    electron: mockElectron,
    platform: "win32",
    homeDir,
    statePath: path.join(homeDir, "state.json"),
    themePath: path.join(homeDir, "theme.json"),
    liveThemePath: path.join(homeDir, "live.json"),
    getNeedsYou: () => [{{
      id: "dec-1",
      title: "Approve deploy",
      summary: "Deploy v1.0",
      priority: "urgent",
      have: 1,
      need: 2,
      status: "pending",
      options: [{{ key: "approve", label: "Approve", recommended: true }}, {{ key: "deny", label: "Deny" }}],
    }}],
    readTelemetry: () => ({{ gpuName: "RTX 5090", vramUsed: 8192, vramTot: 32768 }}),
  }});
  sh.openGargbot();
  const mcExec = handles.get("aither-shell:mc-exec");
  const mcSnap = handles.get("aither-shell:mc-snapshot");
  const inbox = handles.get("aither-shell:inbox");

  const r1 = await mcExec(null, "mesh.target dgx-spark heavy-moe");
  assert.equal(r1.ok, true);
  assert.equal(r1.meshTarget.target, "dgx-spark");
  assert.equal(r1.meshTarget.posture, "heavy-moe");

  const r2 = await mcExec(null, "worker.set worker_on=true kv_lending=true parallel=3");
  assert.equal(r2.ok, true);
  assert.equal(r2.workerLending.worker_on, true);
  assert.equal(r2.workerLending.kv_lending, true);
  assert.equal(r2.workerLending.parallel, 3);

  const r3 = await mcExec(null, "pair.code abcd2345");
  assert.equal(r3.ok, true);
  assert.equal(r3.code, "ABCD-2345");
  assert.equal(r3.linkUrl, "https://app.aitherium.com/auth/device?code=ABCD-2345");

  const r4 = await mcExec(null, "hearth.consent calendar_read_only=true mail_read_only=true wear_style=hearth");
  assert.equal(r4.ok, true);
  assert.equal(r4.hearthConsent.calendar_read_only, true);
  assert.equal(r4.hearthConsent.mail_read_only, true);
  assert.equal(r4.hearthConsent.wear_style, "hearth");

  const snap = await mcSnap();
  assert.equal(snap.meshTarget.target, "dgx-spark");
  assert.equal(snap.workerLending.parallel, 3);
  assert.equal(snap.hearthConsent.wear_style, "hearth");
  assert.equal(snap.decisions[0].urgent, true);
  assert.equal(snap.decisions[0].have, 1);
  assert.equal(snap.decisions[0].need, 2);
  assert.equal(snap.clusters.length, 8);

  const inb = await inbox();
  assert.equal(inb[0].urgent, true);
  assert.equal(inb[0].have, 1);
  assert.equal(inb[0].need, 2);

  // Child guard rejects enabling worker/calendar/pair
  await mcExec(null, "hearth.consent child_device=true");
  const c1 = await mcExec(null, "worker.set worker_on=true");
  assert.equal(c1.ok, false);
  const c2 = await mcExec(null, "pair.code abcd2345");
  assert.equal(c2.ok, false);
  const c3 = await mcExec(null, "hearth.consent calendar_read_only=true");
  assert.equal(c3.ok, false);

  await sh.shutdown();
  process.stdout.write("NODE_PARITY_OK\\n");
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
        proc = subprocess.run([node_bin, "-e", js], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"Node parity failed:\n{proc.stdout}\n{proc.stderr}"
        assert "NODE_PARITY_OK" in proc.stdout


def test_android_reference_parity_and_file_hygiene():
    for p in (CC_BIN, Path(__file__)):
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {p}"
        txt = raw.decode("utf-8")
        assert "/home/" + "wzns" not in txt
        assert "/run/user/" + "1000" not in txt

    if not ANDROID_ROOT.is_dir():
        pytest.skip("Android source tree unavailable")

    settings_java = (ANDROID_ROOT / "aither/src/com/aitherium/aither/SettingsActivity.java").read_text(encoding="utf-8")
    assert '{"Fleet", "Fairies", "Local AI", "System"}' in settings_java
    app_tabs_java = (ANDROID_ROOT / "aither/src/com/aitherium/aither/AppTabs.java").read_text(encoding="utf-8")
    assert '{"Home", "Agents", "Make", "Community", "You", "Fleet", "Market", "More"}' in app_tabs_java
    device_link_java = (ANDROID_ROOT / "aither/src/com/aitherium/aither/DeviceLink.java").read_text(encoding="utf-8")
    assert "https://app.aitherium.com/auth/device?code=" in device_link_java
    wear_theme_java = (ANDROID_ROOT / "aither-wear/src/com/aitherium/aither/WearTheme.java").read_text(encoding="utf-8")
    assert "hearth" in wear_theme_java and "0xFFFF8950" in wear_theme_java and "0xFF907AE9" in wear_theme_java
