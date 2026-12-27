"use strict";

const { EventEmitter } = require("node:events");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const UI_ROOT = path.resolve(__dirname, "..", "..", "..");
const IN_REPO_ELECTRON = path.join(UI_ROOT, "apps", "desk", "electron");
const DESK_ELECTRON_DIR = fs.existsSync(path.join(IN_REPO_ELECTRON, "encasing-shell.cjs"))
  ? IN_REPO_ELECTRON
  : fs.existsSync("/var/mnt/d/desk/electron/encasing-shell.cjs")
    ? "/var/mnt/d/desk/electron"
    : path.resolve(UI_ROOT, "..", "desk", "electron");
const HAS_DESK = fs.existsSync(path.join(DESK_ELECTRON_DIR, "encasing-shell.cjs"));
const HAS_WORKBENCH_LAYOUT = fs.existsSync(path.join(DESK_ELECTRON_DIR, "unified", "workbench-layout.cjs"));

const encasingShellMod = HAS_DESK ? require(path.join(DESK_ELECTRON_DIR, "encasing-shell.cjs")) : null;
const workbenchLayout = HAS_WORKBENCH_LAYOUT ? require(path.join(DESK_ELECTRON_DIR, "unified", "workbench-layout.cjs")) : null;

function createMockElectron({ width = 1920, height = 1080, workArea = null } = {}) {
  const handles = new Map();
  const windows = [];
  const wa = workArea || { x: 0, y: 0, width, height };
  const bounds = { x: 0, y: 0, width, height };

  let nextHwnd = 1000;
  class MockBrowserWindow extends EventEmitter {
    constructor(opts = {}) {
      super();
      this.opts = { ...opts };
      this.bounds = {
        x: Number(opts.x) || 0,
        y: Number(opts.y) || 0,
        width: Number(opts.width) || 400,
        height: Number(opts.height) || 300,
      };
      this.destroyed = false;
      this.visible = opts.show !== false;
      this.minimized = false;
      this.sent = [];
      this._hwndNum = nextHwnd++;
      const buf = Buffer.alloc(8);
      buf.writeBigUInt64LE(BigInt(this._hwndNum), 0);
      this._hwndBuf = buf;
      this.contentView = { addChildView() {}, removeChildView() {} };
      this.webContents = {
        isLoading: () => false,
        isDestroyed: () => this.destroyed,
        once: (ev, cb) => { if (ev === "did-finish-load") cb(); },
        on: () => {},
        send: (ch, payload) => { this.sent.push([ch, payload]); },
        setWindowOpenHandler: () => {},
        loadURL: () => Promise.resolve(),
        executeJavaScript: () => Promise.resolve(),
        insertCSS: () => Promise.resolve(),
      };
      windows.push(this);
    }
    getNativeWindowHandle() { return this._hwndBuf; }
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible && !this.destroyed; }
    isMinimized() { return this.minimized; }
    restore() { this.minimized = false; }
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    focus() {}
    setAlwaysOnTop() {}
    setTitle() {}
    getBounds() { return { ...this.bounds }; }
    getContentBounds() { return { x: 0, y: 0, width: this.bounds.width, height: this.bounds.height }; }
    setBounds(b) { this.bounds = { ...this.bounds, ...b }; }
    loadFile() { return Promise.resolve(); }
    loadURL() { return Promise.resolve(); }
    close() {
      if (this.destroyed) return;
      this.destroyed = true;
      this.visible = false;
      this.emit("closed");
    }
    destroy() { this.close(); }
  }

  class MockWebContentsView {
    constructor() {
      this.webContents = {
        isDestroyed: () => false,
        on: () => {},
        once: () => {},
        setWindowOpenHandler: () => {},
        loadURL: () => Promise.resolve(),
        executeJavaScript: () => Promise.resolve(),
        insertCSS: () => Promise.resolve(),
        close: () => {},
      };
    }
    setBounds() {}
  }

  const electron = {
    BrowserWindow: MockBrowserWindow,
    WebContentsView: MockWebContentsView,
    ipcMain: {
      on() {},
      handle(ch, fn) { handles.set(ch, fn); },
    },
    screen: {
      getCursorScreenPoint: () => ({ x: Math.round(wa.x + wa.width / 2), y: Math.round(wa.y + wa.height / 2) }),
      getPrimaryDisplay: () => ({ bounds: { ...bounds }, workArea: { ...wa }, scaleFactor: 1 }),
      getDisplayNearestPoint: () => ({ bounds: { ...bounds }, workArea: { ...wa }, scaleFactor: 1 }),
    },
    shell: { openExternal() {} },
  };

  return { electron, handles, windows };
}

function createMockWinAppBar() {
  const registered = new Map();
  const unregLog = [];
  const regLog = [];
  let pinCalls = 0;
  let refitCalls = 0;
  let taskbarAutoHide = null;

  return {
    ABE_LEFT: 0,
    ABE_TOP: 1,
    ABE_RIGHT: 2,
    ABE_BOTTOM: 3,
    isSupported: () => true,
    hwndFromBuffer: (b) => String(b.readBigUInt64LE(0)),
    registerWindow: async (win, rect) => {
      const hwnd = String(win.getNativeWindowHandle().readBigUInt64LE(0));
      registered.set(hwnd, { title: win.opts.title, edge: rect.edge });
      regLog.push({ hwnd, title: win.opts.title, edge: rect.edge });
      return { ok: true, hwnd };
    },
    unregisterWindow: async (win) => {
      const hwnd = String(win.getNativeWindowHandle().readBigUInt64LE(0));
      registered.delete(hwnd);
      unregLog.push({ hwnd, title: win.opts.title });
      return { ok: true };
    },
    unregisterAll: async () => { registered.clear(); },
    pinAll: async () => { pinCalls += 1; return { ok: true }; },
    refitWindows: async () => { refitCalls += 1; return { ok: true }; },
    setTaskbarAutoHide: async (on) => { taskbarAutoHide = Boolean(on); return { ok: true }; },
    listWindows: async () => [],
    get stats() {
      return {
        registeredTitles: Array.from(registered.values()).map((v) => v.title),
        regLog,
        unregLog,
        pinCalls,
        refitCalls,
        taskbarAutoHide,
      };
    },
  };
}

test("Zen mode state transitions, Win32 AppBar unregister/re-register lifecycle, and pinAll guard", async (t) => {
  if (!HAS_DESK) { t.skip("Desk repo unavailable in standalone CI"); return; }
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-zen-test-"));
  const statePath = path.join(tmpDir, "encasing-shell-state.json");
  const themePath = path.join(tmpDir, "darkglass-theme.json");
  const liveThemePath = path.join(tmpDir, "darkglass-live.json");

  const { electron, handles, windows } = createMockElectron({ width: 1920, height: 1080 });
  const mockAppBar = createMockWinAppBar();
  const stateChanges = [];

  const sh = encasingShellMod.createEncasingShell({
    electron,
    platform: "win32",
    winAppBar: mockAppBar,
    statePath,
    themePath,
    liveThemePath,
    onStateChange: (st) => stateChanges.push(st),
  });

  try {
    // 1. Default openShell opens AitherOS Action Bar / hotbar ON by default (winStrip stays optional/OFF)
    await sh.openShell();
    assert.equal(sh.getState().hotbarOpen, true, "actionbar/hotbar is ON by default in AitherOS Command");
    assert.equal(sh.getState().winStripOpen, false, "winStrip is optional and OFF by default");
    await sh.openShell({ withRight: true, withHotbar: true, withWinStrip: true });
    await sh.setLeftOverlay(true);
    const cmdSt = sh.getState();
    assert.equal(cmdSt.layoutMode, "command");
    assert.equal(cmdSt.zen, false);
    assert.equal(cmdSt.topBarOpen, true);
    assert.equal(cmdSt.leftOpen, true);
    assert.equal(cmdSt.hotbarOpen, true);
    assert.equal(cmdSt.winStripOpen, true);
    assert.equal(cmdSt.rightOpen, true);
    assert.equal(cmdSt.leftOverlay, true);

    // 2. Enter Zen Mode via dispatchAction("shell.zen")
    sh.dispatchAction("shell.zen");
    await new Promise((r) => setTimeout(r, 40));

    const zenSt = sh.getState();
    assert.equal(zenSt.layoutMode, "zen");
    assert.equal(zenSt.layout_mode, "zen");
    assert.equal(zenSt.zen, true);
    assert.equal(zenSt.topBarOpen, true, "slim 30px topWin stays open in Zen Mode");
    assert.equal(zenSt.leftOpen, false, "leftWin must be closed in Zen Mode");
    assert.equal(zenSt.hotbarOpen, false, "hotbarWin must be closed in Zen Mode");
    assert.equal(zenSt.winStripOpen, false, "winStripWin must be closed in Zen Mode");
    assert.equal(zenSt.rightOpen, false, "rightWin must be closed in Zen Mode");

    // Verify AppBar unregistered leftWin, hotbarWin, winStripWin, rightWin (and only topWin remains)
    const unregTitles = mockAppBar.stats.unregLog.map((x) => x.title);
    assert.ok(unregTitles.includes("AitherOS 2D MMO Hotbar"), "hotbarWin must unregister AppBar in Zen");
    assert.ok(unregTitles.includes("AitherOS Window Strip"), "winStripWin must unregister AppBar in Zen");
    assert.ok(unregTitles.includes("AitherOS awcopilot"), "rightWin must unregister AppBar in Zen");
    assert.deepEqual(mockAppBar.stats.registeredTitles, ["AitherOS Top Bar"]);

    // Verify persisted state has layout_mode: "zen"
    const persisted = JSON.parse(fs.readFileSync(statePath, "utf8"));
    assert.equal(persisted.layout_mode, "zen");

    // Verify pinAll is paused/guarded while in Zen Mode (even if topWin fires moved)
    const pinsAtZenEnter = mockAppBar.stats.pinCalls;
    const topWindow = windows.find((w) => w.opts.title === "AitherOS Top Bar" && !w.isDestroyed());
    assert.ok(topWindow);
    assert.equal(topWindow.opts.height, 30);
    assert.ok(topWindow.sent.some(([ch, st]) => ch === "aither-shell:shell-state" && st.zen === true && st.layoutMode === "zen"));
    topWindow.emit("moved");
    await new Promise((r) => setTimeout(r, 120));
    assert.equal(mockAppBar.stats.pinCalls, pinsAtZenEnter, "pinAll must skip while in Zen Mode");

    // 3. Exit Zen Mode back to Command via IPC aither-shell:set-layout / shell.set-layout:command
    const setLayoutHandler = handles.get("aither-shell:set-layout");
    assert.equal(typeof setLayoutHandler, "function");
    const restoredSt = await setLayoutHandler(null, "command");
    assert.equal(restoredSt.layoutMode, "command");
    assert.equal(restoredSt.zen, false);
    assert.equal(restoredSt.topBarOpen, true);
    assert.equal(restoredSt.leftOpen, true);
    assert.equal(restoredSt.hotbarOpen, true);
    assert.equal(restoredSt.winStripOpen, true);
    assert.equal(restoredSt.rightOpen, true);
    assert.equal(restoredSt.leftOverlay, true, "saved leftOverlay must be restored on Zen exit");
    // Left rail had leftOverlay=true, so it should NOT be registered as ABE_LEFT
    assert.ok(!mockAppBar.stats.registeredTitles.includes("AitherOS Shell Rail"));
    assert.ok(mockAppBar.stats.registeredTitles.includes("AitherOS 2D MMO Hotbar"));
    assert.ok(mockAppBar.stats.registeredTitles.includes("AitherOS Window Strip"));
    assert.ok(mockAppBar.stats.registeredTitles.includes("AitherOS awcopilot"));

    // 4. Toggle via shell.layout-toggle & aither-shell:toggle-zen
    const toggleZenHandler = handles.get("aither-shell:toggle-zen");
    assert.equal(typeof toggleZenHandler, "function");
    const toggledToZen = await toggleZenHandler();
    assert.equal(toggledToZen.zen, true);
    sh.dispatchAction("shell.layout-toggle");
    await new Promise((r) => setTimeout(r, 50));
    assert.equal(sh.getState().layoutMode, "command");

    // 5. Verify restoreSavedState() honors persisted layout_mode: "zen"
    await sh.setLayout("zen");
    await sh.shutdown();
    // Rewrite statePath as saved before quit with active=true & layout_mode="zen"
    fs.writeFileSync(statePath, JSON.stringify({ active: true, layout_mode: "zen", autoHideLeft: true, leftOverlay: false }, null, 2));
    const { electron: e2 } = createMockElectron({ width: 1920, height: 1080 });
    const appBar2 = createMockWinAppBar();
    const sh2 = encasingShellMod.createEncasingShell({
      electron: e2,
      platform: "win32",
      winAppBar: appBar2,
      statePath,
      themePath,
      liveThemePath,
    });
    const rSt = await sh2.restoreSavedState();
    assert.equal(rSt.layoutMode, "zen");
    assert.equal(rSt.zen, true);
    assert.equal(rSt.topBarOpen, true);
    assert.equal(rSt.leftOpen, false);
    assert.equal(rSt.hotbarOpen, false);

    // 6. Explicit closeShell() clears Zen auto-reopen so restoreSavedState() does not resurrect topWin
    await sh2.closeShell();
    const afterClose = JSON.parse(fs.readFileSync(statePath, "utf8"));
    assert.equal(afterClose.active, false);
    assert.equal(afterClose.layout_mode, "command");
    const { electron: e3 } = createMockElectron({ width: 1920, height: 1080 });
    const sh3 = encasingShellMod.createEncasingShell({
      electron: e3,
      platform: "win32",
      winAppBar: createMockWinAppBar(),
      statePath,
      themePath,
      liveThemePath,
    });
    const rSt3 = await sh3.restoreSavedState();
    assert.equal(rSt3.topBarOpen, false, "explicit closeShell must prevent Zen topbar resurrection");
    assert.equal(rSt3.active, false);
    await sh3.shutdown();
    await sh2.shutdown();
  } finally {
    await sh.shutdown();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("unified ~/.aither/workspace.json includes oidc_issuer, omits layout_mode, and mirrors active-workspace.json & desk-tenant.json", (t) => {
  if (!HAS_DESK) { t.skip("Desk repo unavailable in standalone CI"); return; }
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-unified-ws-"));
  try {
    const aitherDir = path.join(tmpHome, ".aither");
    const awnixDir = path.join(tmpHome, ".config", "awnix");
    fs.mkdirSync(aitherDir, { recursive: true });
    fs.mkdirSync(awnixDir, { recursive: true });
    const desktopCfgPath = path.join(awnixDir, "desktop.json");
    fs.writeFileSync(desktopCfgPath, JSON.stringify({
      layout_mode: "zen",
      top_bar_mode: "single",
      brand: "Aitherium",
    }, null, 2));

    // Switch to custom tenant workspace
    const tenantState = encasingShellMod.saveActiveWorkspace("Acme", {
      homeDir: tmpHome,
      overrides: { brand: "AcmeBot", accent: "#F4B740" },
    });
    assert.equal(tenantState.active, "Acme");
    assert.equal(tenantState.activeBrand, "AcmeBot");
    assert.equal(tenantState.workspace.oidc_issuer, "https://idp.aitherium.com");
    assert.equal(tenantState.workspace.tenant_id, "tnt_acme");
    assert.equal(tenantState.workspace.portal_url, "https://acme.aitherium.com");

    const wsJson = JSON.parse(fs.readFileSync(path.join(aitherDir, "workspace.json"), "utf8"));
    assert.equal(wsJson.schema_version, 1);
    assert.equal(wsJson.slug, "acme");
    assert.equal(wsJson.brand, "AcmeBot");
    assert.equal(wsJson.tenant_id, "tnt_acme");
    assert.equal(wsJson.portal_url, "https://acme.aitherium.com");
    assert.equal(wsJson.api_base_url, "https://api.aitherium.com");
    assert.equal(wsJson.oidc_issuer, "https://idp.aitherium.com");
    assert.equal(wsJson.accent, "#F4B740");
    assert.equal("layout_mode" in wsJson, false, "workspace.json MUST NOT contain layout_mode");

    const activeJson = JSON.parse(fs.readFileSync(path.join(aitherDir, "active-workspace.json"), "utf8"));
    assert.equal(activeJson.name, "Acme");
    assert.equal(activeJson.oidc_issuer, "https://idp.aitherium.com");

    const tenantJson = JSON.parse(fs.readFileSync(path.join(aitherDir, "desk-tenant.json"), "utf8"));
    assert.equal(tenantJson.host, "acme.aitherium.com");
    assert.equal(tenantJson.tenant_id, "tnt_acme");
    assert.equal(tenantJson.oidc_issuer, "https://idp.aitherium.com");

    const desktopAfter = JSON.parse(fs.readFileSync(desktopCfgPath, "utf8"));
    assert.equal(desktopAfter.layout_mode, "zen", "workspace switch must NOT clobber device-local layout_mode");
    assert.equal(desktopAfter.top_bar_mode, "single", "workspace switch must NOT clobber top_bar_mode");
    assert.equal(desktopAfter.brand, "AcmeBot");
    assert.equal(desktopAfter.tenant, "tnt_acme");

    // Authoritative read: custom oidc_issuer in workspace.json overrides legacy active-workspace.json
    fs.writeFileSync(path.join(aitherDir, "active-workspace.json"), JSON.stringify({ name: "Eusyra" }));
    fs.writeFileSync(path.join(aitherDir, "workspace.json"), JSON.stringify({
      ...wsJson,
      name: "Acme",
      oidc_issuer: "https://sso.acme.example",
    }));
    const loaded = encasingShellMod.loadAitherWorkspaces({ homeDir: tmpHome });
    assert.equal(loaded.active, "Acme");
    assert.equal(loaded.workspace.oidc_issuer, "https://sso.acme.example");

    // Switch back to platform Aitherium cleans up switcher desk-tenant.json
    const plat = encasingShellMod.saveActiveWorkspace("Aitherium", { homeDir: tmpHome });
    assert.equal(plat.active, "Aitherium");
    assert.equal(plat.activeBrand, "Aitherium");
    assert.equal(fs.existsSync(path.join(aitherDir, "desk-tenant.json")), false);

    // Object form saveActiveWorkspace({ name: "Acme" }) works cleanly (never "[object Object]")
    const objSaved = encasingShellMod.saveActiveWorkspace({ name: "Acme", oidc_issuer: "https://idp.obj.example" }, { homeDir: tmpHome });
    assert.equal(objSaved.active, "Acme");
    assert.equal(objSaved.workspace.oidc_issuer, "https://idp.obj.example");
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test("openTenantShell and openNativeAppWindow clamp height and y cleanly on compact display (wa.height = 540)", async (t) => {
  if (!HAS_DESK) { t.skip("Desk repo unavailable in standalone CI"); return; }
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-clamp-test-"));
  const { electron, windows } = createMockElectron({
    width: 960,
    height: 540,
    workArea: { x: 0, y: 0, width: 960, height: 540 },
  });
  const sh = encasingShellMod.createEncasingShell({
    electron,
    platform: "win32",
    winAppBar: createMockWinAppBar(),
    statePath: path.join(tmpDir, "state.json"),
    themePath: path.join(tmpDir, "theme.json"),
    liveThemePath: path.join(tmpDir, "live.json"),
  });

  try {
    // Enter Zen so slim 30px topWin is open (topReserved = 30)
    await sh.setLayout("zen");

    sh.openTenantShell();
    const tenantWin = windows.find((w) => w.opts.title === "Aither Workspace");
    assert.ok(tenantWin, "Tenant workspace window must be created");
    assert.ok(tenantWin.opts.height <= 540 - 30 - 24, `Tenant window height ${tenantWin.opts.height} exceeded clamped max`);
    assert.ok(tenantWin.opts.y >= 30, `Tenant window y=${tenantWin.opts.y} overlapped top bar`);
    assert.ok(tenantWin.opts.y + tenantWin.opts.height <= 540 - 12, `Tenant window bottom ${tenantWin.opts.y + tenantWin.opts.height} clipped off-screen`);

    const appWin = sh.openNativeAppWindow("https://example.local/app", null, { width: 1280, height: 840, title: "Compact Test", key: "compact-test" });
    assert.ok(appWin, "native app window must be created");
    assert.ok(appWin.opts.width <= 960 - 24, `App width ${appWin.opts.width} exceeded work area`);
    assert.ok(appWin.opts.height <= 540 - 30 - 24, `App height ${appWin.opts.height} exceeded clamped max`);
    assert.ok(appWin.opts.y >= 30, `App y=${appWin.opts.y} overlapped top bar`);
    assert.ok(appWin.opts.y + appWin.opts.height <= 540 - 12, `App bottom ${appWin.opts.y + appWin.opts.height} clipped off-screen`);

    // Expedition inspector also clamps within 540p workArea
    sh.dispatchAction("app.expeditions");
    const expWin = windows.find((w) => w.opts.title === "AitherOS Expeditions");
    assert.ok(expWin, "Expeditions window must be created");
    assert.ok(expWin.opts.y >= 30 && expWin.opts.y + expWin.opts.height <= 540 - 12);
  } finally {
    await sh.shutdown();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("broadcastTheme updates missionCtrlWin and openDictate honors continuous_voice consent", async (t) => {
  if (!HAS_DESK) { t.skip("Desk repo unavailable in standalone CI"); return; }
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-theme-voice-"));
  const { electron, windows } = createMockElectron({ width: 1920, height: 1080 });
  const loadedFiles = [];
  const OrigBW = electron.BrowserWindow;
  electron.BrowserWindow = class extends OrigBW {
    loadFile(file, opts) {
      loadedFiles.push({ title: this.opts.title, file, opts });
      return super.loadFile(file, opts);
    }
  };
  const sh = encasingShellMod.createEncasingShell({
    electron,
    platform: "win32",
    homeDir: tmpDir,
    winAppBar: createMockWinAppBar(),
    statePath: path.join(tmpDir, "state.json"),
    themePath: path.join(tmpDir, "theme.json"),
    liveThemePath: path.join(tmpDir, "live.json"),
  });
  try {
    sh.toggleMissionControl();
    sh.setTheme({ accent_primary: "#FF8950", name: "Hearth" });
    const mcWin = windows.find((w) => w.opts.title === "AitherOS Mission Control");
    assert.ok(mcWin);
    assert.ok(mcWin.sent.some(([ch, p]) => ch === "aither-shell:theme" && p.accent_primary === "#FF8950"));

    encasingShellMod.writeHearthConsentState({ continuous_voice: true }, { homeDir: tmpDir });
    await sh.openDictate("once");
    const dictLoad = loadedFiles.find((x) => x.title === "AitherOS Voice Dictation");
    assert.ok(dictLoad && dictLoad.opts?.query?.mode === "continuous");
  } finally {
    await sh.shutdown();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("workbench-layout, preload, main.cjs tray/shortcuts, and awkit-shell surfaces expose Zen & Aitherium parity", () => {
  if (HAS_DESK) {
    // 1. Legacy workbench-layout (retired in Phase 1 shell reconciliation) checked only if present
    if (workbenchLayout) {
      const wbZen = workbenchLayout.computeLayout({ mode: "workbench", width: 1440, height: 900, layout: { layoutMode: "zen" } });
      assert.equal(wbZen.zen, true);
      assert.equal(wbZen.rail, null);
      assert.equal(wbZen.chat, null);
      assert.equal(wbZen.browserChrome, null);
      assert.deepEqual(wbZen.browserViews, [{ x: 0, y: 0, width: 1440, height: 900 }]);

      const gargZen = workbenchLayout.computeLayout({ mode: "desktop", width: 1280, height: 720, customerSingleApp: true, layout: { zen: true } });
      assert.equal(gargZen.zen, true);
      assert.deepEqual(gargZen.browserViews, [{ x: 0, y: 0, width: 1280, height: 720 }]);
    }

    // 2. encasing-shell-preload.cjs exposes setLayout & toggleZen
    const preloadSrc = fs.readFileSync(path.join(DESK_ELECTRON_DIR, "encasing-shell-preload.cjs"), "utf8");
    assert.match(preloadSrc, /setLayout:\s*\(/);
    assert.match(preloadSrc, /toggleZen:\s*\(/);

    // 3. main.cjs wires tray Zen toggle across platforms & Super+Shift+A
    const mainSrc = fs.readFileSync(path.join(DESK_ELECTRON_DIR, "main.cjs"), "utf8");
    assert.match(mainSrc, /layoutModeRow/);
    assert.match(mainSrc, /encasingShell\.toggleZen\(\)/);
    assert.match(mainSrc, /Super\+Shift\+A/);
  }

  // 4. Surfaces expose consolidated Mode+Workspace pill, Dark Glass popover, Wear palettes, .tile.active, and Aither click targets
  const topHtml = fs.readFileSync(path.join(UI_ROOT, "packages", "awkit-shell", "surfaces", "encasing-shell-topbar.html"), "utf8");
  const wsMenuHtml = fs.readFileSync(path.join(UI_ROOT, "packages", "awkit-shell", "surfaces", "encasing-shell-workspace-menu.html"), "utf8");
  assert.match(topHtml, /id="workspaceName">Aitherium<\/span>/);
  assert.match(topHtml, /id="workspacePill"/);
  assert.match(topHtml, /updateConsolidatedPill/);
  assert.match(wsMenuHtml, /modeZen/);
  assert.match(wsMenuHtml, /modeUprizeos/);
  assert.match(wsMenuHtml, /id="toggleHotbarBtn"/, "Windows workspace menu must expose 1-click Action Bar / Hotbar toggle (awnix0 #62 parity)");
  assert.match(wsMenuHtml, /id="toggleRightBtn"/, "Windows workspace menu must expose 1-click Right Rail toggle");
  const checkinPs1 = fs.readFileSync(path.join(UI_ROOT, "desktop", "windows", "aither-windows-fleet-checkin.ps1"), "utf8");
  assert.match(checkinPs1, /Test-DeskProcessStale/, "Windows fleet-checkin must detect and restart stale Electron processes behind HEAD");
  assert.match(checkinPs1, /running_desk_commit/, "Windows fleet-checkin receipt must track running_desk_commit");
  assert.match(topHtml, /id:\s*"hearth"/);
  assert.match(topHtml, /id:\s*"gold"/);

  const leftHtml = fs.readFileSync(path.join(UI_ROOT, "packages", "awkit-shell", "surfaces", "encasing-shell-left.html"), "utf8");
  assert.match(leftHtml, /id="aitherTitleBtn"[^>]*data-cmd="app\.cmdctr"/);
  assert.match(leftHtml, /id="zenTileBtn"[^>]*data-cmd="shell\.layout-toggle"/);
  assert.match(leftHtml, /\.tile\.active/);

  const rightHtml = fs.readFileSync(path.join(UI_ROOT, "packages", "awkit-shell", "surfaces", "encasing-shell-right.html"), "utf8");
  assert.match(rightHtml, /input\.dictate-loop/);

  const hotbarHtml = fs.readFileSync(path.join(UI_ROOT, "packages", "awkit-shell", "surfaces", "encasing-shell-hotbar.html"), "utf8");
  assert.match(hotbarHtml, /lb:\s*"Aither",\s*cmd:\s*"app\.cmdctr"/);
  assert.match(hotbarHtml, /radial\.open/);
});

test("win-appbar pins shell chrome across all virtual desktops and skips all DWM-cloaked windows", () => {
  if (!HAS_DESK) return;
  const appBarSrc = fs.readFileSync(path.join(DESK_ELECTRON_DIR, "win-appbar.cjs"), "utf8");
  assert.match(appBarSrc, /EnsureShellChromeStyle\s*\(/, "win-appbar must set WS_EX_TOOLWINDOW so shell chrome appears on all Virtual Desktops");
  assert.match(appBarSrc, /WS_EX_APPWINDOW\s*=\s*0x00040000/);
  assert.match(appBarSrc, /DWMWA_CLOAKED[\s\S]{0,120}cloaked\s*!=\s*0/, "ListWindows & RefitWindows must skip all cloaked windows (including DWM_CLOAKED_SHELL=2 from other virtual desktops)");
  assert.doesNotMatch(appBarSrc, /cloaked\s*==\s*1\s*\|\|\s*cloaked\s*==\s*4/, "Must not leave DWM_CLOAKED_SHELL=2 windows unskipped");

  const topHtml = fs.readFileSync(path.join(UI_ROOT, "packages", "awkit-shell", "surfaces", "encasing-shell-topbar.html"), "utf8");
  assert.match(topHtml, /AITHERIUM_OBSIDIAN/, "Topbar must restore Aitherium Obsidian palette when leaving custom tenant workspace");
  assert.match(topHtml, /tenant\.hide/, "Topbar must hide tenant shell when switching away from custom tenant workspace");
  assert.match(topHtml, /openWorkspaceMenu\?\.\(\)[\s\S]{0,80}userSwitched:\s*false/, "Opening workspace menu must not trigger userSwitched side-effects before selection");

  const mainSrc = fs.readFileSync(path.join(DESK_ELECTRON_DIR, "main.cjs"), "utf8");
  assert.match(mainSrc, /function sendBubble[\s\S]{0,900}encasingShell\.showBubble\(/, "sendBubble must route spoken lines to unified Fairy Card (encasingShell.showBubble)");
  assert.doesNotMatch(mainSrc, /function sendBubble[\s\S]{0,900}type:\s*"bubble"/, "sendBubble must not emit disembodied floating SpeechBubbleView boxes");
});

test("switching custom tenant workspace -> Aitherium restores Aitherium theme and hides tenant shell", async (t) => {
  if (!HAS_DESK) { t.skip("Desk repo unavailable"); return; }
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-ws-switch-"));
  const statePath = path.join(tmpDir, "encasing-shell-state.json");
  const themePath = path.join(tmpDir, "darkglass-theme.json");
  const liveThemePath = path.join(tmpDir, "darkglass-live.json");
  const { electron, handles, windows } = createMockElectron({ width: 1920, height: 1080 });
  const mockAppBar = createMockWinAppBar();

  const sh = encasingShellMod.createEncasingShell({
    electron,
    platform: "win32",
    winAppBar: mockAppBar,
    homeDir: tmpDir,
    statePath,
    themePath,
    liveThemePath,
  });

  try {
    await sh.openShell();
    const setWs = handles.get("aither-shell:set-workspace");
    assert.equal(typeof setWs, "function");

    await setWs(null, "Acme");
    const customTheme = sh.getTheme();
    assert.equal(customTheme.preset, "gold");
    const tenantWin = windows.find((w) => w.opts.title === "Aither Workspace" && !w.isDestroyed());
    assert.ok(tenantWin && tenantWin.isVisible(), "Switching to custom tenant should show Aither Workspace window");

    await setWs(null, "Aitherium");
    const aitherTheme = sh.getTheme();
    assert.equal(aitherTheme.preset, "aither", "Switching back to Aitherium must restore Aitherium theme");
    assert.equal(tenantWin.isVisible(), false, "Switching back to Aitherium must hide Aither Workspace window");
  } finally {
    await sh.shutdown();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
