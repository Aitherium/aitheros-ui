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

const encasingShellMod = require(path.join(DESK_ELECTRON_DIR, "encasing-shell.cjs"));

function createMockElectron({ width = 1920, height = 1080, workArea = null } = {}) {
  const handles = new Map();
  const windows = [];
  let wa = workArea ? { ...workArea } : { x: 0, y: 0, width, height };
  const bounds = { x: 0, y: 0, width, height };
  let nextHwnd = 2000;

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

  return {
    electron,
    windows,
    setWorkArea(next) { wa = { ...next }; },
  };
}

function createAsyncMockWinAppBar(delayMs = 5) {
  const registered = new Map();
  const delay = () => (delayMs > 0 ? new Promise((r) => setTimeout(r, delayMs)) : Promise.resolve());
  return {
    ABE_LEFT: 0,
    ABE_TOP: 1,
    ABE_RIGHT: 2,
    ABE_BOTTOM: 3,
    isSupported: () => true,
    hwndFromBuffer: (b) => String(b.readBigUInt64LE(0)),
    registerWindow: async (win, rect) => {
      await delay();
      const hwnd = String(win.getNativeWindowHandle().readBigUInt64LE(0));
      registered.set(hwnd, { title: win.opts.title, edge: rect.edge });
      return { ok: true, hwnd };
    },
    unregisterWindow: async (win) => {
      await delay();
      const hwnd = String(win.getNativeWindowHandle().readBigUInt64LE(0));
      registered.delete(hwnd);
      return { ok: true };
    },
    unregisterAll: async () => { registered.clear(); },
    pinAll: async () => ({ ok: true }),
    refitWindows: async () => ({ ok: true }),
    setTaskbarAutoHide: async () => { await delay(); return { ok: true }; },
    listWindows: async () => [],
    get registeredTitles() {
      return Array.from(registered.values()).map((v) => v.title);
    },
  };
}

test("REGRESSION: concurrent rapid setLayout('zen')->setLayout('command') and toggleZen() must serialize without closing newly restored bars or leaking AppBars", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-zen-race-"));
  const { electron } = createMockElectron({ width: 1920, height: 1080 });
  const appBar = createAsyncMockWinAppBar(5);
  const sh = encasingShellMod.createEncasingShell({
    electron,
    platform: "win32",
    winAppBar: appBar,
    statePath: path.join(tmpDir, "state.json"),
    themePath: path.join(tmpDir, "theme.json"),
    liveThemePath: path.join(tmpDir, "live.json"),
  });

  try {
    await sh.openShell({ withRight: true, withHotbar: true, withWinStrip: true });

    // Rapid unawaited zen -> command transition
    await Promise.all([sh.setLayout("zen"), sh.setLayout("command")]);
    const stCmd = sh.getState();
    assert.equal(stCmd.layoutMode, "command");
    assert.equal(stCmd.leftOpen, true, "leftWin must remain open after serialized zen->command");
    assert.equal(stCmd.hotbarOpen, true, "hotbarWin must remain open after serialized zen->command");
    assert.equal(stCmd.winStripOpen, true, "winStripWin must remain open after serialized zen->command");
    assert.equal(stCmd.rightOpen, true, "rightWin must remain open after serialized zen->command");

    // Rapid unawaited command -> zen transition
    await sh.setLayout("zen");
    await Promise.all([sh.setLayout("command"), sh.setLayout("zen")]);
    const stZen = sh.getState();
    assert.equal(stZen.layoutMode, "zen");
    assert.equal(stZen.leftOpen, false, "leftWin must be closed in final Zen state");
    assert.equal(stZen.hotbarOpen, false, "hotbarWin must be closed in final Zen state");
    assert.equal(stZen.winStripOpen, false, "winStripWin must be closed in final Zen state");
    assert.deepEqual(appBar.registeredTitles, ["AitherOS Top Bar"]);
  } finally {
    await sh.shutdown();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("REGRESSION: toggleMissionControl ('Aither' click target) and re-opened GargBot must clamp within compact workArea (wa.height = 420..600)", async () => {
  for (const h of [420, 500, 540, 600]) {
    const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-mc-clamp-"));
    const mock = createMockElectron({ width: 960, height: h, workArea: { x: 0, y: 0, width: 960, height: h } });
    const sh = encasingShellMod.createEncasingShell({
      electron: mock.electron,
      platform: "win32",
      winAppBar: createAsyncMockWinAppBar(0),
      statePath: path.join(tmpDir, "state.json"),
      themePath: path.join(tmpDir, "theme.json"),
      liveThemePath: path.join(tmpDir, "live.json"),
    });
    try {
      await sh.setLayout("zen"); // topWin (30px) open
      sh.dispatchAction("app.cmdctr");
      const mcWin = mock.windows.find((w) => w.opts.title === "AitherOS Mission Control");
      assert.ok(mcWin, `Mission Control window created at wa.height=${h}`);
      const b = mcWin.getBounds();
      assert.ok(b.y >= 30, `Mission Control y=${b.y} overlaps topWin or clips off top at wa.height=${h}`);
      assert.ok(b.y + b.height <= h, `Mission Control bottom=${b.y + b.height} clips off bottom at wa.height=${h}`);
    } finally {
      await sh.shutdown();
      fs.rmSync(tmpDir, { recursive: true, force: true });
    }
  }

  // Re-opening existing GargBot after display/workArea shrinks must re-clamp bounds
  const tmpDir2 = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-gb-reclamp-"));
  const mock2 = createMockElectron({ width: 1920, height: 1080, workArea: { x: 0, y: 0, width: 1920, height: 1080 } });
  const sh2 = encasingShellMod.createEncasingShell({
    electron: mock2.electron,
    platform: "win32",
    winAppBar: createAsyncMockWinAppBar(0),
    statePath: path.join(tmpDir2, "state.json"),
    themePath: path.join(tmpDir2, "theme.json"),
    liveThemePath: path.join(tmpDir2, "live.json"),
  });
  try {
    await sh2.setLayout("zen");
    sh2.openTenantShell();
    mock2.setWorkArea({ x: 0, y: 0, width: 800, height: 480 });
    sh2.openTenantShell();
    const g = mock2.windows.find((w) => w.opts.title === "Aither Workspace");
    const gb = g.getBounds();
    assert.ok(gb.x + gb.width <= 800 && gb.y + gb.height <= 480, `Re-opened tenant shell ${JSON.stringify(gb)} exceeds shrunk 800x480 workArea`);
  } finally {
    await sh2.shutdown();
    fs.rmSync(tmpDir2, { recursive: true, force: true });
  }
});

test("REGRESSION: loadAitherWorkspaces normalizes legacy 'Aither' active-workspace.json to Aitherium and falls back for missing oidc_issuer", () => {
  // 1. Legacy active-workspace.json { name: "Aither" } must resolve to canonical Aitherium
  const homeA = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-ws-legacy-aither-"));
  try {
    fs.mkdirSync(path.join(homeA, ".aither"), { recursive: true });
    fs.writeFileSync(path.join(homeA, ".aither", "active-workspace.json"), JSON.stringify({ name: "Aither" }));
    const res = encasingShellMod.loadAitherWorkspaces({ homeDir: homeA });
    assert.equal(res.activeBrand, "Aitherium");
    assert.equal(res.workspace.tenant_id, "tnt_aitherium");
    assert.equal(res.workspace.portal_url, "https://app.aitherium.com");
  } finally {
    fs.rmSync(homeA, { recursive: true, force: true });
  }

  // 2. Missing oidc_issuer in workspace.json falls back to active-workspace.json oidc_issuer
  const homeB = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-ws-oidc-fallback-"));
  try {
    const ad = path.join(homeB, ".aither");
    fs.mkdirSync(ad, { recursive: true });
    fs.writeFileSync(path.join(ad, "workspace.json"), JSON.stringify({ name: "CustomOrg", slug: "customorg", portal_url: "https://custom.example" }));
    fs.writeFileSync(path.join(ad, "active-workspace.json"), JSON.stringify({ name: "CustomOrg", oidc_issuer: "https://idp.custom.example" }));
    const res = encasingShellMod.loadAitherWorkspaces({ homeDir: homeB });
    assert.equal(res.workspace.oidc_issuer, "https://idp.custom.example");
  } finally {
    fs.rmSync(homeB, { recursive: true, force: true });
  }
});
