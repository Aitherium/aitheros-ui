"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const {
  parseHyprClients,
  parseHyprWorkspaces,
  parseWpctlVolume,
  parsePrimaryMonitor,
  createLinuxHyprAdapter,
} = require("./platform/linux-hypr-adapter.cjs");
const {
  resolveAwkitSurface,
  isUnifiedLinuxShellEnabled,
  createEncasingShell,
} = require("./encasing-shell.cjs");

test("resolveAwkitSurface resolves canonical surfaces from vendor/awkit-shell with sibling classifier", () => {
  const hotbarPath = resolveAwkitSurface("encasing-shell-hotbar.html");
  assert.ok(fs.existsSync(hotbarPath), `hotbar surface missing at ${hotbarPath}`);
  assert.match(hotbarPath.replace(/\\/g, "/"), /awkit-shell\/surfaces\/encasing-shell-hotbar\.html$/);

  const classifierPath = path.resolve(path.dirname(hotbarPath), "..", "shared", "window-classifier.js");
  assert.ok(fs.existsSync(classifierPath), `../shared/window-classifier.js missing relative to ${hotbarPath}`);

  const winstripPath = resolveAwkitSurface("encasing-shell-winstrip.html");
  assert.match(winstripPath.replace(/\\/g, "/"), /awkit-shell\/surfaces\/encasing-shell-winstrip\.html$/);

  const leftPath = resolveAwkitSurface("encasing-shell-left.html");
  assert.match(leftPath.replace(/\\/g, "/"), /awkit-shell\/surfaces\/encasing-shell-left\.html$/);
});

test("linux-hypr-adapter parses Hyprland clients, filters sidepanels, and marks special:hotbar as minimized", () => {
  const clientsRaw = JSON.stringify([
    {
      address: "0x111",
      class: "google-chrome",
      title: "Antigravity — Google Chrome",
      workspace: { id: 1, name: "1" },
      mapped: true,
    },
    {
      address: "0x222",
      class: "antigravity",
      title: "Scenario — Antigravity",
      workspace: { id: -98, name: "special:hotbar" },
      mapped: false,
    },
    {
      address: "0x333",
      class: "chrome-hlmfknhcfhjjngckfpacgleffckpmphe__sidepanel.html-Default",
      title: "awcopilot",
      workspace: { id: -97, name: "special:awnix-right" },
      mapped: false,
    },
    {
      address: "0x444",
      class: "Desk",
      title: "AitherOS",
      workspace: { id: 1, name: "1" },
      mapped: true,
    },
  ]);
  const activeRaw = JSON.stringify({ address: "0x111" });

  const wins = parseHyprClients(clientsRaw, activeRaw);
  assert.equal(wins.length, 2);

  assert.equal(wins[0].hwnd, "0x111");
  assert.equal(wins[0].active, true);
  assert.equal(wins[0].minimized, false);
  assert.equal(wins[0].className, "google-chrome");

  assert.equal(wins[1].hwnd, "0x222");
  assert.equal(wins[1].active, false);
  assert.equal(wins[1].minimized, true);
  assert.equal(wins[1].docked, true);
  assert.equal(wins[1].workspace, -98);
});

test("linux-hypr-adapter parses Hyprland workspaces and wpctl volume accurately", () => {
  const ws = parseHyprWorkspaces(
    JSON.stringify([{ id: 1, name: "1" }, { id: 3, name: "3" }]),
    JSON.stringify({ id: 2, name: "2" }),
  );
  assert.equal(ws.ok, true);
  assert.equal(ws.count, 3);
  assert.equal(ws.activeIndex, 1);
  assert.equal(ws.current, "hypr-ws-2");

  const vol = parseWpctlVolume("Volume: 0.85");
  assert.deepEqual(vol, { ok: true, volume: 85, muted: false });

  const muted = parseWpctlVolume("Volume: 0.42 [MUTED]");
  assert.deepEqual(muted, { ok: true, volume: 42, muted: true });
});

test("linux-hypr-adapter focusWindow recalls minimized window from special:hotbar and restores tile", async () => {
  const calls = [];
  const adapter = createLinuxHyprAdapter({
    execFn: async (cmd, args) => {
      calls.push([cmd, args]);
      if (args[0] === "clients") {
        return JSON.stringify([
          { address: "0x222", workspace: { id: -98, name: "special:hotbar" }, floating: true, size: [400, 300] },
        ]);
      }
      if (args[0] === "activeworkspace") return JSON.stringify({ id: 2 });
      return "ok";
    },
  });

  const ok = await adapter.focusWindow("0x222");
  assert.equal(ok, true);
  const batchCall = calls.find(([, a]) => a[0] === "--batch");
  assert.ok(batchCall, "expected hyprctl --batch call");
  assert.match(batchCall[1][1], /movetoworkspacesilent 2,address:0x222/);
  assert.match(batchCall[1][1], /settiled address:0x222/);
  assert.match(batchCall[1][1], /focuswindow address:0x222/);

  await adapter.minimizeWindow("0x111");
  assert.ok(calls.some(([, a]) => a.includes("special:hotbar,address:0x111")));
});

test("encasing-shell routes Linux IPC window, desktop, volume, and app.agy ops through linuxAdapter", async () => {
  const handlers = new Map();
  const mockElectron = {
    ipcMain: {
      handle: (ch, fn) => handlers.set(ch, fn),
      on: () => {},
    },
    BrowserWindow: class MockBW {
      constructor() { this.webContents = { send: () => {}, once: () => {}, isLoading: () => false }; }
      isDestroyed() { return false; }
      setAlwaysOnTop() {}
      loadFile() {}
      on() {}
      once() {}
      show() {}
      focus() {}
      close() {}
    },
    screen: {
      getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1080 }, scaleFactor: 1 }),
      getDisplayNearestPoint: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1080 }, scaleFactor: 1 }),
      getCursorScreenPoint: () => ({ x: 960, y: 540 }),
    },
  };

  const events = [];
  const mockLinuxAdapter = {
    listWindows: async () => [
      { hwnd: "0xweb", className: "google-chrome", title: "Antigravity — Google Chrome", active: false, minimized: false, workspace: 1 },
      { hwnd: "0xagy", className: "antigravity", title: "Scenario — Antigravity", active: false, minimized: true, workspace: -98 },
    ],
    focusWindow: async (h) => { events.push(["focus", h]); return true; },
    minimizeWindow: async (h) => { events.push(["min", h]); return true; },
    maximizeWindow: async (h) => { events.push(["max", h]); return true; },
    closeWindow: async (h) => { events.push(["close", h]); return true; },
    controlActiveWindow: async (a) => { events.push(["active", a]); return true; },
    readVirtualDesktops: async () => ({ ok: true, count: 3, activeIndex: 0, current: "hypr-ws-1", desktops: [] }),
    switchDesktop: async (i) => { events.push(["switch-ws", i]); return { ok: true, count: 3, activeIndex: i - 1 }; },
    newDesktop: async () => { events.push(["new-ws"]); return { ok: true, count: 4, activeIndex: 3 }; },
    readMasterVolume: async () => ({ ok: true, volume: 77, muted: false }),
    listInstalledApps: () => [{ name: "Foot", kind: "desktop", target: "foot", sub: "Linux App" }],
    playAudioBase64: async () => true,
  };

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awkit-shell-test-"));
  const dispatched = [];
  const shellInst = createEncasingShell({
    electron: mockElectron,
    platform: "linux",
    linuxAdapter: mockLinuxAdapter,
    runCommand: (cmd) => dispatched.push(cmd),
    statePath: path.join(tmpDir, "state.json"),
    themePath: path.join(tmpDir, "theme.json"),
    liveThemePath: path.join(tmpDir, "live.json"),
  });

  // Trigger IPC registration
  shellInst.toggleLauncher();
  await shellInst.shutdown();

  const wins = await handlers.get("aither-shell:list-windows")();
  assert.equal(wins.length, 2);
  assert.equal(wins[1].hwnd, "0xagy");

  await handlers.get("aither-shell:focus-window")(null, "0xagy");
  await handlers.get("aither-shell:minimize-window")(null, "0xweb");
  await handlers.get("aither-shell:switch-desktop")(null, 2);
  const vol = await handlers.get("aither-shell:volume")(null, true);
  assert.equal(vol.volume, 77);

  // app.agy must pick native Antigravity (0xagy), NOT Chrome Web·AGY tab (0xweb)
  shellInst.dispatchAction("app.agy");
  await new Promise((r) => setTimeout(r, 30));

  // display.mode.both (3D Avatar + Singular Fairy) must dispatch through runCommand
  shellInst.dispatchAction("display.mode.both");

  assert.deepEqual(events, [
    ["focus", "0xagy"],
    ["min", "0xweb"],
    ["switch-ws", 2],
    ["focus", "0xagy"],
  ]);
  assert.ok(dispatched.includes("display.mode.both"));
});

test("apps/desk vendor/awkit-shell matches canonical packages/awkit-shell byte-for-byte", () => {
  const inRepoSyncPath = path.resolve(__dirname, "..", "..", "..", "packages", "awkit-shell", "sync-awkit-shell.cjs");
  const siblingSyncPath = path.resolve(__dirname, "..", "..", "aitheros-ui", "packages", "awkit-shell", "sync-awkit-shell.cjs");
  const syncPath = fs.existsSync(inRepoSyncPath) ? inRepoSyncPath : siblingSyncPath;
  if (!fs.existsSync(syncPath)) return;
  const syncTool = require(syncPath);
  const res = syncTool.runSync({ check: true, deskRoot: path.resolve(__dirname, "..") });
  assert.equal(res.ok, true, `Drift found: ${res.drifted.map((d) => d.dst).join(", ")}`);
});

test("linux-hypr-adapter computes scale-aware addreserved margins and syncs scoped Hyprland rules", async () => {
  const mon = parsePrimaryMonitor(JSON.stringify([
    { name: "eDP-1", width: 2560, height: 1600, scale: 1.333333, focused: true },
  ]));
  assert.equal(mon.name, "eDP-1");
  assert.ok(Math.abs(mon.scale - 1.333333) < 1e-4);

  const calls = [];
  const adapter = createLinuxHyprAdapter({
    execFn: async (cmd, args) => {
      calls.push([cmd, args]);
      if (args[0] === "monitors") {
        return JSON.stringify([{ name: "eDP-1", width: 2560, height: 1600, scale: 1.333333, focused: true }]);
      }
      return "ok";
    },
  });

  // Physical XWayland 60px top, 60px bottom, 236px left at 1.333333 scale -> logical 45, 45, 177, 0
  const res = await adapter.reserveShellMargins({ top: 60, bottom: 60, left: 236, right: 0, physical: true });
  assert.equal(res.spec, "eDP-1,addreserved,45,45,177,0");
  assert.ok(calls.some(([, a]) => a[0] === "keyword" && a[2] === "eDP-1,addreserved,45,45,177,0"));

  const cleared = await adapter.clearShellMargins();
  assert.equal(cleared.spec, "eDP-1,addreserved,0,0,0,0");

  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "awkit-hypr-rules-"));
  const syncRes = await adapter.syncHyprWindowRules(null, { homeDir: tmpHome });
  assert.equal(syncRes.ok, true);
  assert.equal(syncRes.changed, true);
  const rulesText = fs.readFileSync(syncRes.path, "utf8");
  assert.match(rulesText, /AitherOS 2D MMO Hotbar/);
  assert.match(rulesText, /AitherOS Top Bar/);
  // Second sync is idempotent (no redundant hyprctl reload)
  const syncRes2 = await adapter.syncHyprWindowRules(null, { homeDir: tmpHome });
  assert.equal(syncRes2.ok, true);
  assert.equal(syncRes2.changed, false);
});

test("Linux unified shell auto-opens full-width docked shell via restoreSavedState and reserves Hyprland margins", async () => {
  const prevEnv = process.env.AWKIT_UNIFIED_SHELL;
  process.env.AWKIT_UNIFIED_SHELL = "1";
  try {
    assert.equal(isUnifiedLinuxShellEnabled(), true);
    const createdWindows = [];
    const mockElectron = {
      ipcMain: { handle: () => {}, on: () => {} },
      BrowserWindow: class MockBW {
        constructor(opts) {
          this.opts = opts;
          this.bounds = { x: opts.x, y: opts.y, width: opts.width, height: opts.height };
          this.webContents = { send: () => {}, once: () => {}, isLoading: () => false };
          createdWindows.push(this);
        }
        isDestroyed() { return false; }
        isVisible() { return true; }
        getBounds() { return this.bounds; }
        setBounds(b) { this.bounds = b; }
        setAlwaysOnTop() {}
        loadFile() {}
        on() {}
        once() {}
        show() {}
        hide() {}
        focus() {}
        close() {}
      },
      screen: {
        getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 2560, height: 1600 }, workArea: { x: 0, y: 0, width: 2560, height: 1600 }, scaleFactor: 1 }),
        getDisplayNearestPoint: () => ({ bounds: { x: 0, y: 0, width: 2560, height: 1600 }, workArea: { x: 0, y: 0, width: 2560, height: 1600 }, scaleFactor: 1 }),
        getCursorScreenPoint: () => ({ x: 1280, y: 800 }),
      },
    };
    const marginCalls = [];
    let rulesSynced = 0;
    const mockLinuxAdapter = {
      listWindows: async () => [],
      focusWindow: async () => true,
      minimizeWindow: async () => true,
      maximizeWindow: async () => true,
      closeWindow: async () => true,
      controlActiveWindow: async () => true,
      readVirtualDesktops: async () => ({ ok: true, count: 2, activeIndex: 0, current: "hypr-ws-1", desktops: [] }),
      switchDesktop: async () => ({ ok: true, count: 2, activeIndex: 0 }),
      newDesktop: async () => ({ ok: true, count: 3, activeIndex: 2 }),
      readMasterVolume: async () => ({ ok: true, volume: 80, muted: false }),
      reserveShellMargins: async (m) => { marginCalls.push(m); return { ok: true }; },
      clearShellMargins: async () => { marginCalls.push({ cleared: true }); return { ok: true }; },
      syncHyprWindowRules: async () => { rulesSynced += 1; return { ok: true, changed: false }; },
      listInstalledApps: () => [],
      playAudioBase64: async () => true,
    };

    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awkit-linux-restore-"));
    const shellInst = createEncasingShell({
      electron: mockElectron,
      platform: "linux",
      linuxAdapter: mockLinuxAdapter,
      statePath: path.join(tmpDir, "encasing-shell-state.json"),
      themePath: path.join(tmpDir, "theme.json"),
      liveThemePath: path.join(tmpDir, "live.json"),
    });

    const st = await shellInst.restoreSavedState();
    assert.equal(st.active, true);
    assert.equal(st.topBarOpen, true);
    assert.equal(st.leftOpen, true);
    // Optional taskbar / hotbar / winStrip stay OFF by default on fresh boot (Super+Space & Alt+Space drive nav).
    assert.equal(st.winStripOpen, false);
    assert.equal(st.hotbarOpen, false);
    assert.equal(rulesSynced, 1);
    assert.ok(marginCalls.some((m) => m.top === 30 && m.bottom === 0 && m.left === 236));

    // Explicit opt-in spawns the full-width docked hotbar & open-window strip and reserves 60px top/bottom margins.
    const stOpt = await shellInst.openShell({ withHotbar: true, withWinStrip: true });
    assert.equal(stOpt.winStripOpen, true);
    assert.equal(stOpt.hotbarOpen, true);

    const hotbar = createdWindows.find((w) => w.opts.title === "AitherOS 2D MMO Hotbar");
    assert.ok(hotbar, "expected full-width docked hotbar BrowserWindow on Linux when opted in");
    assert.equal(hotbar.opts.width, 2560, "Linux unified hotbar must span full display width");
    assert.equal(hotbar.opts.y, 1600 - 60, "Linux unified hotbar must dock flush to display bottom");
    assert.ok(marginCalls.some((m) => m.top === 60 && m.bottom === 60 && m.left === 236));

    await shellInst.shutdown();
    assert.ok(marginCalls.some((m) => m.cleared === true), "shutdown must clear Hyprland margins");
  } finally {
    if (prevEnv === undefined) delete process.env.AWKIT_UNIFIED_SHELL;
    else process.env.AWKIT_UNIFIED_SHELL = prevEnv;
  }
});

test("main.cjs restores encasingShell on Linux when isUnifiedLinuxShellEnabled() is true", () => {
  const mainSrc = fs.readFileSync(path.resolve(__dirname, "main.cjs"), "utf8");
  assert.match(mainSrc, /process\.platform === "linux" && encasingShell\.isUnifiedLinuxShellEnabled\(\)/);
});
