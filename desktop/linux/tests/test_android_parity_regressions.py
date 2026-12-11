"""Regression tests for Gate 2 empirical probes (Android parity IPC & Child/Lite guard)."""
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
CC_BIN = LINUX_DIR / "awnix-control-center"
DESK_ELECTRON_DIR = Path("/var/mnt/d/desk/electron")


def _load_cc():
    loader = importlib.machinery.SourceFileLoader("awnix_cc_reg_mod", str(CC_BIN))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = mod
    loader.exec_module(mod)
    return mod


def test_invalid_mesh_target_does_not_overwrite_saved_target_to_auto():
    mod = _load_cc()
    with tempfile.TemporaryDirectory(prefix="awnix-mesh-reg-") as td:
        home = Path(td)
        ok_res = mod.write_mesh_target("dgx-spark", "heavy-moe", home=home)
        assert ok_res["ok"] is True
        assert ok_res["target"] == "dgx-spark"

        bad_res = mod.write_mesh_target("bogus-node", home=home)
        assert bad_res["ok"] is False
        assert "invalid mesh target" in str(bad_res.get("error") or "")
        persisted = mod.read_mesh_target(home=home)
        assert persisted["target"] == "dgx-spark"
        assert persisted["posture"] == "heavy-moe"


def test_child_device_guard_cannot_be_bypassed_via_write_hearth_consent():
    mod = _load_cc()
    with tempfile.TemporaryDirectory(prefix="awnix-child-bypass-") as td:
        # 1. Stored child_device=True in hearth-consent.json
        h1 = Path(td) / "stored"
        assert mod.write_hearth_consent({"child_device": True}, home=h1)["ok"] is True
        bypass1 = mod.write_hearth_consent(
            {"child_device": False, "profile_kind": "owner", "calendar_read_only": True},
            home=h1,
        )
        assert bypass1["ok"] is False
        assert bypass1.get("error") == "child_device_restricted"
        assert mod.read_device_policy(home=h1)["child_restricted"] is True
        assert mod.write_worker_lending({"worker_on": True}, home=h1)["ok"] is False

        # 2. Upstream auth.json child profile cannot be shadowed by hearth-consent.json
        h2 = Path(td) / "auth"
        (h2 / ".aither").mkdir(parents=True)
        (h2 / ".aither" / "auth.json").write_text(
            json.dumps({"active_profile": "kid", "profiles": {"kid": {"profile_kind": "child"}}}),
            encoding="utf-8",
        )
        bypass2 = mod.write_hearth_consent(
            {"child_device": False, "profile_kind": "owner", "calendar_read_only": True},
            home=h2,
        )
        assert bypass2["ok"] is False
        assert bypass2.get("error") == "child_device_restricted"
        assert mod.read_device_policy(home=h2)["child_restricted"] is True
        assert mod.write_worker_lending({"worker_on": True}, home=h2)["ok"] is False


def test_electron_mc_exec_mesh_target_validation_and_child_guard_bypass():
    encasing_cjs = DESK_ELECTRON_DIR / "encasing-shell.cjs"
    node_bin = shutil.which("node")
    if not (encasing_cjs.is_file() and node_bin):
        pytest.skip("Electron desk repo or node unavailable")

    with tempfile.TemporaryDirectory(prefix="awnix-mc-reg-") as td:
        js = f"""
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {{ createEncasingShell }} = require({json.dumps(str(encasing_cjs))});
(async () => {{
  const makeMockElectron = (handles) => ({{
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
  }});

  const home1 = path.join({json.dumps(td)}, "h1");
  const handles1 = new Map();
  const sh1 = createEncasingShell({{
    electron: makeMockElectron(handles1),
    platform: "win32",
    homeDir: home1,
    statePath: path.join(home1, "state.json"),
    themePath: path.join(home1, "theme.json"),
    liveThemePath: path.join(home1, "live.json"),
    getNeedsYou: () => [],
    readTelemetry: () => ({{}}),
  }});
  sh1.openGargbot();
  const mcExec1 = handles1.get("aither-shell:mc-exec");
  const mcSnap1 = handles1.get("aither-shell:mc-snapshot");

  // 1. Invalid mesh target must reject and preserve existing dgx-spark target
  assert.equal((await mcExec1(null, "mesh.target dgx-spark heavy-moe")).ok, true);
  const badMesh = await mcExec1(null, "mesh.target bogus-node");
  assert.equal(badMesh.ok, false);
  const snap1 = await mcSnap1();
  assert.equal(snap1.meshTarget.target, "dgx-spark");

  // 2. Stored child_device=true cannot be cleared by hearth.consent IPC
  assert.equal((await mcExec1(null, "hearth.consent child_device=true")).ok, true);
  const bypass1 = await mcExec1(null, "hearth.consent child_device=false profile_kind=owner calendar_read_only=true");
  assert.equal(bypass1.ok, false);
  assert.equal((await mcExec1(null, "worker.set worker_on=true")).ok, false);
  await sh1.shutdown();

  // 3. auth.json child profile cannot be shadowed by hearth.consent IPC
  const home2 = path.join({json.dumps(td)}, "h2");
  fs.mkdirSync(path.join(home2, ".aither"), {{ recursive: true }});
  fs.writeFileSync(
    path.join(home2, ".aither", "auth.json"),
    JSON.stringify({{ active_profile: "kid", profiles: {{ kid: {{ profile_kind: "child" }} }} }}),
  );
  const handles2 = new Map();
  const sh2 = createEncasingShell({{
    electron: makeMockElectron(handles2),
    platform: "win32",
    homeDir: home2,
    statePath: path.join(home2, "state.json"),
    themePath: path.join(home2, "theme.json"),
    liveThemePath: path.join(home2, "live.json"),
    getNeedsYou: () => [],
    readTelemetry: () => ({{}}),
  }});
  sh2.openGargbot();
  const mcExec2 = handles2.get("aither-shell:mc-exec");
  const bypass2 = await mcExec2(null, "hearth.consent child_device=false profile_kind=owner calendar_read_only=true");
  assert.equal(bypass2.ok, false);
  assert.equal((await mcExec2(null, "worker.set worker_on=true")).ok, false);
  await sh2.shutdown();
  process.stdout.write("REGRESSION_PROBE_OK\\n");
}})().catch((e) => {{ console.error(e); process.exit(1); }});
"""
        proc = subprocess.run([node_bin, "-e", js], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"Electron regression check failed:\n{proc.stdout}\n{proc.stderr}"
        assert "REGRESSION_PROBE_OK" in proc.stdout
