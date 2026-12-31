"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const ELECTRON_DIR = __dirname;
const DESK_DIR = path.resolve(ELECTRON_DIR, "..");
const REPO_ROOT = path.resolve(DESK_DIR, "..", "..");
const SURFACES_DIR = path.join(REPO_ROOT, "packages", "awkit-shell", "surfaces");

function readFile(p) {
  return fs.readFileSync(p, "utf8");
}

function extractExposedMethods(preloadSrc) {
  const keys = new Set();
  for (const m of preloadSrc.matchAll(/^\s{2}([a-zA-Z0-9_$]+)\s*:/gm)) {
    keys.add(m[1]);
  }
  return keys;
}

function extractBridgeCalls(src, globalName) {
  const calls = new Set();
  for (const m of src.matchAll(new RegExp(`window\\.${globalName}\\??\\.([a-zA-Z0-9_$]+)\\s*(?:\\?\\.\\s*)?\\(`, "g"))) {
    calls.add(m[1]);
  }
  if (new RegExp(`(?:const|let|var)\\s+api\\s*=\\s*window\\.${globalName}\\b`).test(src)) {
    for (const m of src.matchAll(/\bapi\??\.([a-zA-Z0-9_$]+)\s*(?:\?\.\s*)?\(/g)) {
      calls.add(m[1]);
    }
  }
  return calls;
}

test("F10.1 Assertion 1: Renderer <-> Preload method parity across aitherShell, aitherSearch, and aitherTerminal", () => {
  const shellMethods = extractExposedMethods(readFile(path.join(ELECTRON_DIR, "encasing-shell-preload.cjs")));
  for (const file of fs.readdirSync(SURFACES_DIR)) {
    if (!file.endsWith(".html")) continue;
    const html = readFile(path.join(SURFACES_DIR, file));
    const called = extractBridgeCalls(html, "aitherShell");
    for (const m of called) {
      assert.ok(shellMethods.has(m), `${file} calls aitherShell.${m}() which is missing from encasing-shell-preload.cjs`);
    }
  }

  const searchMethods = extractExposedMethods(readFile(path.join(ELECTRON_DIR, "search-preload.cjs")));
  const searchPageSrc = readFile(path.join(ELECTRON_DIR, "search-page.js"));
  for (const m of extractBridgeCalls(searchPageSrc, "aitherSearch")) {
    assert.ok(searchMethods.has(m), `search-page.js calls aitherSearch.${m}() missing from search-preload.cjs`);
  }

  const termMethods = extractExposedMethods(readFile(path.join(ELECTRON_DIR, "terminal-preload.cjs")));
  const termPageSrc = readFile(path.join(ELECTRON_DIR, "terminal-page.js"));
  for (const m of extractBridgeCalls(termPageSrc, "aitherTerminal")) {
    assert.ok(termMethods.has(m), `terminal-page.js calls aitherTerminal.${m}() missing from terminal-preload.cjs`);
  }
});

test("F10.1 Assertion 2: Preload <-> Main IPC direction & producer parity", () => {
  const electronJsFiles = fs.readdirSync(ELECTRON_DIR)
    .filter((f) => f.endsWith(".cjs") && !f.endsWith(".test.cjs") && !f.includes("-preload"))
    .map((f) => readFile(path.join(ELECTRON_DIR, f)))
    .join("\n");

  const mainHandles = new Set();
  for (const m of electronJsFiles.matchAll(/ipcMain\.handle\(\s*["']([^"']+)["']/g)) mainHandles.add(m[1]);
  // Also match handler-map dictionaries passed to ipcMain.handle(channel, handler) or CHANNELS maps
  for (const m of electronJsFiles.matchAll(/["']([a-z][a-z0-9-]+:(?!\/\/)[^"']+)["']\s*:/g)) {
    mainHandles.add(m[1]);
  }
  for (const m of electronJsFiles.matchAll(/:\s*["']([a-z][a-z0-9-]+:(?!\/\/)[^"']+)["']/g)) {
    mainHandles.add(m[1]);
  }
  const mainOns = new Set();
  for (const m of electronJsFiles.matchAll(/ipcMain\.on\(\s*["']([^"']+)["']/g)) mainOns.add(m[1]);

  const webSends = new Set();
  for (const m of electronJsFiles.matchAll(/(?:\.send|sendToChrome|sendToView|sendEvent|emitTo)\(\s*["']([^"']+)["']/g)) webSends.add(m[1]);
  for (const m of electronJsFiles.matchAll(/\bsend\(\s*[^,]+,\s*["']([^"']+)["']/g)) webSends.add(m[1]);
  for (const m of electronJsFiles.matchAll(/\bsend\(\s*["']([^"']+)["']/g)) webSends.add(m[1]);

  const allowlistUnusedOn = new Set(["toolkit:event"]);
  for (const f of fs.readdirSync(ELECTRON_DIR)) {
    if (!f.endsWith("-preload.cjs") && f !== "preload.cjs") continue;
    const src = readFile(path.join(ELECTRON_DIR, f));
    for (const m of src.matchAll(/ipcRenderer\.invoke\(\s*["']([^"']+)["']/g)) {
      assert.ok(mainHandles.has(m[1]), `${f} invokes "${m[1]}" with no ipcMain.handle`);
    }
    for (const m of src.matchAll(/ipcRenderer\.send\(\s*["']([^"']+)["']/g)) {
      assert.ok(mainOns.has(m[1]), `${f} sends "${m[1]}" with no ipcMain.on`);
    }
    for (const m of src.matchAll(/ipcRenderer\.on\(\s*["']([^"']+)["']/g)) {
      if (allowlistUnusedOn.has(m[1])) continue;
      assert.ok(webSends.has(m[1]), `${f} listens on "${m[1]}" with no webContents.send producer`);
    }
  }
});

test("F10.1 Assertion 3: Zero silent command drops & cross-OS input/audio parity across linux/win32/darwin", async () => {
  const { EventEmitter } = require("node:events");
  const childProcess = require("node:child_process");

  // Mock node:child_process BEFORE loading encasing-shell.cjs (which destructures
  // { execFile, spawn } at module load) so looping all UI commands across linux/win32/darwin
  // never spawns live desktop apps (ArtCraft, ZeroAuthy, SalesCompel, foot, browsers) on the host.
  const origSpawn = childProcess.spawn;
  const origExecFile = childProcess.execFile;
  const origExec = childProcess.exec;
  const origSpawnSync = childProcess.spawnSync;
  const origExecSync = childProcess.execSync;
  const origEnv = {
    WAYLAND_DISPLAY: process.env.WAYLAND_DISPLAY,
    DISPLAY: process.env.DISPLAY,
    HYPRLAND_INSTANCE_SIGNATURE: process.env.HYPRLAND_INSTANCE_SIGNATURE,
    AWNIX_HEADLESS_TEST_GUARD: process.env.AWNIX_HEADLESS_TEST_GUARD,
  };
  const spawnedCalls = [];
  const makeFakeChild = () => {
    const child = new EventEmitter();
    child.pid = 99999;
    child.stdout = new EventEmitter();
    child.stderr = new EventEmitter();
    child.stdin = { write() {}, end() {} };
    child.kill = () => true;
    child.unref = () => {};
    queueMicrotask(() => child.emit("exit", 0, null));
    return child;
  };
  childProcess.spawn = (bin, args = []) => {
    spawnedCalls.push([String(bin), Array.isArray(args) ? args.map(String) : []]);
    return makeFakeChild();
  };
  childProcess.execFile = (bin, args, opts, cb) => {
    const callback = typeof args === "function" ? args : (typeof opts === "function" ? opts : cb);
    spawnedCalls.push([String(bin), Array.isArray(args) ? args.map(String) : []]);
    if (typeof callback === "function") queueMicrotask(() => callback(null, "", ""));
    return makeFakeChild();
  };
  childProcess.exec = (cmd, opts, cb) => {
    const callback = typeof opts === "function" ? opts : cb;
    spawnedCalls.push([String(cmd), []]);
    if (typeof callback === "function") queueMicrotask(() => callback(null, "", ""));
    return makeFakeChild();
  };
  childProcess.spawnSync = (bin, args = []) => {
    spawnedCalls.push([String(bin), Array.isArray(args) ? args.map(String) : []]);
    return { status: 0, stdout: "", stderr: "", pid: 99999, output: [null, "", ""] };
  };
  childProcess.execSync = (cmd) => {
    spawnedCalls.push([String(cmd), []]);
    return Buffer.from("");
  };
  delete process.env.WAYLAND_DISPLAY;
  delete process.env.DISPLAY;
  delete process.env.HYPRLAND_INSTANCE_SIGNATURE;
  process.env.AWNIX_HEADLESS_TEST_GUARD = "1";

  // Clear cached encasing-shell + helpers so they bind to the stubbed child_process
  const clearedModules = [];
  for (const key of Object.keys(require.cache)) {
    if (key.startsWith(ELECTRON_DIR) && !key.endsWith(".test.cjs")) {
      clearedModules.push(key);
      delete require.cache[key];
    }
  }

  try {
    const { createEncasingShell } = require("./encasing-shell.cjs");
    const { sendKeyOs } = require("./win-input-bridge.cjs");
    const { createCrossOsAudioAdapter } = require("./system-audio.cjs");

    // Extract commands from all awkit-shell surfaces
    const cmds = new Set();
    for (const file of fs.readdirSync(SURFACES_DIR)) {
      if (!file.endsWith(".html")) continue;
      const html = readFile(path.join(SURFACES_DIR, file));
      for (const m of html.matchAll(/data-cmd=["']([^"']+)["']/g)) cmds.add(m[1]);
      for (const m of html.matchAll(/\bcmd:\s*["']([^"']+)["']/g)) cmds.add(m[1]);
      for (const m of html.matchAll(/\bapi\.run\??\(["']([^"']+)["']/g)) cmds.add(m[1]);
    }
    assert.ok(cmds.size >= 50, `Expected >=50 UI commands across surfaces, got ${cmds.size}`);

    const mainSrc = readFile(path.join(ELECTRON_DIR, "main.cjs"));
    const registry = require("./command-registry.cjs");
    const mainCases = new Set([...mainSrc.matchAll(/case\s+["']([^"']+)["']\s*:/g)].map((m) => m[1]));

    for (const platform of ["linux", "win32", "darwin"]) {
      const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), `f10-${platform}-`));
      const openedUrls = [];
      const unhandled = [];
      let shellRef = null;
      class FakeWin extends EventEmitter {
        constructor() { super(); this.destroyed = false; this.webContents = { isDestroyed: () => false, send: () => {}, once: () => {}, setWindowOpenHandler: () => {} }; }
        loadFile() {}
        loadURL() {}
        show() {}
        showInactive() {}
        hide() {}
        focus() {}
        isMinimized() { return false; }
        restore() {}
        getBounds() { return { x: 0, y: 0, width: 800, height: 600 }; }
        isFocused() { return false; }
        setBounds() {}
        setAlwaysOnTop() {}
        setIgnoreMouseEvents() {}
        setSkipTaskbar() {}
        setVisibleOnAllWorkspaces() {}
        getNativeWindowHandle() { return Buffer.alloc(8); }
        close() { this.destroyed = true; this.emit("closed"); }
        isDestroyed() { return this.destroyed; }
        isVisible() { return false; }
      }
      const fakeElectron = {
        BrowserWindow: FakeWin,
        screen: {
          getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
          getCursorScreenPoint: () => ({ x: 100, y: 100 }),
          getDisplayNearestPoint: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
          getAllDisplays: () => [{ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }],
        },
        ipcMain: { handle: () => {}, on: () => {} },
        Menu: { buildFromTemplate: () => ({ popup: () => {} }) },
        shell: { openExternal: (u) => openedUrls.push(u), openPath: async () => "" },
      };
      shellRef = createEncasingShell({
        electron: fakeElectron,
        platform,
        homeDir: tmpHome,
        statePath: path.join(tmpHome, "state.json"),
        themePath: path.join(tmpHome, "theme.json"),
        openBrowser: () => true,
        openUrl: (u) => openedUrls.push(u),
        runCommand: (id, arg) => {
          if (mainCases.has(id)) return { ok: true, id };
          const rec = registry.byId(id);
          if (rec && (rec.orb || rec.osApp || rec.layout || rec.browser || rec.assist || rec.size || rec.arrangement)) return { ok: true, id };
          const re = shellRef.dispatchAction(id, arg);
          if (re && re.unhandled) unhandled.push(id);
          return re;
        },
      });
      try {
        const localTermChips = new Set(["awsh status", "gpu", "adk doctor", "fleet", "clear"]);
        for (const cmd of cmds) {
          // "__rolodex" (launcher mode), "blade:*" (mission-control blade view), and .t-chip (attached awsh terminal presets) are handled locally inside their surfaces
          if (cmd === "__rolodex" || cmd.startsWith("blade:") || localTermChips.has(cmd)) continue;
          const res = shellRef.dispatchAction(cmd);
          assert.equal(Boolean(res && res.unhandled), false, `Command "${cmd}" dropped on ${platform}`);
        }
        assert.deepEqual(unhandled, [], `Unhandled re-entries on ${platform}: ${unhandled.join(", ")}`);
        // Unknown command must explicitly report unhandled instead of silently returning undefined
        const unk = shellRef.dispatchAction("app.nonexistent_test_verb");
        assert.equal(unk && unk.unhandled, true);
      } finally {
        await shellRef.shutdown();
        try { fs.rmSync(tmpHome, { recursive: true, force: true }); } catch { /* ignore */ }
      }
    }

    // Cross-OS volume/media keys & Linux/macOS audio adapters work
    for (const plat of ["linux", "win32", "darwin"]) {
      const calls = [];
      const fakeExec = (bin, args, _opts, cb) => {
        calls.push([bin, args]);
        cb(null, "Volume: 0.50");
      };
      for (const k of ["volume_mute", "volume_up", "volume_down", "media_play_pause", "enter"]) {
        const ok = await sendKeyOs(k, { platform: plat, execFn: fakeExec });
        assert.equal(ok, true, `sendKeyOs(${k}) must succeed on ${plat}`);
      }
      assert.ok(calls.length >= 5);
    }
    const linuxAudio = createCrossOsAudioAdapter({
      platform: "linux",
      execFn: (_b, _a, _o, cb) => cb(null, "Volume: 0.42"),
    });
    const lState = await linuxAudio.handle("state");
    assert.equal(lState.ok, true);
    assert.equal(lState.render.volume, 42);

    const macAudio = createCrossOsAudioAdapter({
      platform: "darwin",
      execFn: (_b, _a, _o, cb) => cb(null, "output volume:65, input volume:50, alert volume:100, output muted:false"),
    });
    const mState = await macAudio.handle("state");
    assert.equal(mState.ok, true);
    assert.equal(mState.render.volume, 65);
  } finally {
    childProcess.spawn = origSpawn;
    childProcess.execFile = origExecFile;
    childProcess.exec = origExec;
    childProcess.spawnSync = origSpawnSync;
    childProcess.execSync = origExecSync;
    for (const [k, v] of Object.entries(origEnv)) {
      if (v === undefined) delete process.env[k];
      else process.env[k] = v;
    }
    for (const key of Object.keys(require.cache)) {
      if (key.startsWith(ELECTRON_DIR) && !key.endsWith(".test.cjs")) delete require.cache[key];
    }
    void clearedModules;
  }
});

test("F10.1 Assertion 4: No fake UI echoes, no dead :9452/spawn, and no hardcoded tunnel IDs", () => {
  const uprizeHtml = readFile(path.join(SURFACES_DIR, "uprizeos-shell.html"));
  assert.equal(uprizeHtml.includes(":9452/spawn"), false, "uprizeos-shell.html must not call dead :9452/spawn");
  assert.match(uprizeHtml, /CONTEXT_COMMANDS/, "uprizeos-shell.html F1-F10 must map to CONTEXT_COMMANDS");
  assert.match(uprizeHtml, /api\.run\(cmd\)/, "uprizeos-shell.html F1-F10 must dispatch api.run(cmd)");
  assert.equal(uprizeHtml.includes("shell.copilot"), false);
  assert.equal(uprizeHtml.includes("app.beadspace"), false);

  const beadHtml = readFile(path.join(SURFACES_DIR, "aither-beadspace.html"));
  assert.equal(beadHtml.includes("bold-ridge-b150"), false, "aither-beadspace.html must not hardcode bold-ridge-b150");
});

test("F10.1 Assertion 5: 4-tier (HomeOS/AitherOS/UprizeOS/FAIRIES) x 4-OS labels & zero forbidden spelling", () => {
  const tierProfiles = JSON.parse(readFile(path.join(REPO_ROOT, "packages", "shell-contract", "tier-profiles.json")));
  assert.deepEqual(Object.keys(tierProfiles.tiers).sort(), ["aitheros", "fairies", "hearth", "uprizeos"]);
  assert.ok(tierProfiles.tiers.hearth.aliases.includes("homeos"));

  const topbar = readFile(path.join(SURFACES_DIR, "encasing-shell-topbar.html"));
  const wsMenu = readFile(path.join(SURFACES_DIR, "encasing-shell-workspace-menu.html"));
  for (const lbl of ["HomeOS", "AitherOS", "UprizeOS", "FAIRIES"]) {
    assert.ok(topbar.includes(lbl), `topbar missing tier ${lbl}`);
    assert.ok(wsMenu.includes(lbl), `workspace-menu missing tier ${lbl}`);
  }

  const meshHtml = readFile(path.join(SURFACES_DIR, "encasing-shell-mesh.html"));
  const mcHtml = readFile(path.join(SURFACES_DIR, "encasing-shell-mission-control.html"));
  const rightHtml = readFile(path.join(SURFACES_DIR, "encasing-shell-right.html"));
  const audioHtml = readFile(path.join(ELECTRON_DIR, "audio.html"));
  const sysMonHtml = readFile(path.join(ELECTRON_DIR, "system-monitor.html"));
  assert.equal(meshHtml.includes("Windows Network"), false);
  assert.equal(mcHtml.includes("Android OS Clusters"), false);
  assert.equal(mcHtml.includes("RTX 5090"), false);
  assert.equal(rightHtml.includes("any Windows app"), false);
  assert.equal(audioHtml.includes("Windows audio"), false);
  assert.equal(sysMonHtml.includes("what Windows starts"), false);

  const forbiddenBrand = "ae" + "ther";
  for (const dir of [SURFACES_DIR, ELECTRON_DIR]) {
    for (const file of fs.readdirSync(dir)) {
      if (!/\.(html|css|js|cjs)$/i.test(file)) continue;
      if (file.endsWith(".test.cjs") || file === "win-input-bridge.cjs") continue;
      const content = readFile(path.join(dir, file)).toLowerCase();
      assert.equal(content.includes(forbiddenBrand), false, `${file} contains forbidden brand spelling`);
    }
  }
});

test("F10.1 Assertion 6: HTTP Bridge Auth & Route Contract for /business/relay/*", () => {
  const rightHtml = readFile(path.join(SURFACES_DIR, "encasing-shell-right.html"));
  assert.match(rightHtml, /api\.relayRequest/, "encasing-shell-right.html must prefer authenticated api.relayRequest IPC");
  assert.match(rightHtml, /webRelayHeaders/, "encasing-shell-right.html web fallback must attach Authorization bearer headers");
});
