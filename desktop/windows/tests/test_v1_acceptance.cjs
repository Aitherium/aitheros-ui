"use strict";

/**
 * test_v1_acceptance.cjs — Black-box v1.0 acceptance tests covering R1–R4 for
 * desktop/windows/, packages/awkit-shell/, and /var/mnt/d/desk/electron/.
 */

const { EventEmitter } = require("node:events");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { execFileSync } = require("node:child_process");

const WIN_DIR = path.resolve(__dirname, "..");
const UI_ROOT = path.resolve(WIN_DIR, "..", "..");
const SURFACES_DIR = path.join(UI_ROOT, "packages", "awkit-shell", "surfaces");
const SYNC_SCRIPT = path.join(UI_ROOT, "packages", "awkit-shell", "sync-awkit-shell.cjs");
const IN_REPO_DESK = path.join(UI_ROOT, "apps", "desk");
const DESK_ROOT = fs.existsSync(path.join(IN_REPO_DESK, "electron", "encasing-shell.cjs"))
  ? IN_REPO_DESK
  : fs.existsSync("/var/mnt/d/desk/electron/encasing-shell.cjs")
    ? "/var/mnt/d/desk"
    : path.resolve(UI_ROOT, "..", "desk");
const ELECTRON_DIR = path.join(DESK_ROOT, "electron");

const FORBIDDEN_BRAND = "Ae" + "ther";

function hasDeskElectron() {
  return fs.existsSync(path.join(ELECTRON_DIR, "encasing-shell.cjs"));
}

function createMockElectron({ width = 1366, height = 768, workHeight = 728, scaleFactor = 1 } = {}) {
  const handlers = new Map();
  const listeners = new Map();
  const createdWindows = [];
  const registeredShortcuts = new Map();
  let nextHwnd = 2000;

  class MockBW extends EventEmitter {
    constructor(opts = {}) {
      super();
      this.opts = { ...opts };
      this.bounds = {
        x: Number(opts.x) || 0,
        y: Number(opts.y) || 0,
        width: Number(opts.width) || 400,
        height: Number(opts.height) || 300,
      };
      this._destroyed = false;
      this._visible = opts.show !== false;
      this._minimized = false;
      this._hwndNum = nextHwnd++;
      const buf = Buffer.alloc(8);
      buf.writeBigUInt64LE(BigInt(this._hwndNum), 0);
      this._hwndBuf = buf;
      this.sent = [];
      this.contentView = { addChildView() {}, removeChildView() {} };
      this.webContents = {
        send: (ch, payload) => { this.sent.push([ch, payload]); },
        once: (ev, fn) => { if (ev === "did-finish-load") fn(); },
        on: () => {},
        isLoading: () => false,
        isDestroyed: () => this._destroyed,
        setWindowOpenHandler: () => {},
        loadURL: () => Promise.resolve(),
        executeJavaScript: () => Promise.resolve(),
        insertCSS: () => Promise.resolve(),
      };
      createdWindows.push(this);
    }
    static getAllWindows() {
      return createdWindows.filter((w) => !w._destroyed);
    }
    isDestroyed() { return this._destroyed; }
    isVisible() { return !this._destroyed && this._visible; }
    isMinimized() { return this._minimized; }
    restore() { this._minimized = false; }
    getBounds() { return { ...this.bounds }; }
    getContentBounds() { return { x: 0, y: 0, width: this.bounds.width, height: this.bounds.height }; }
    setBounds(b) { this.bounds = { ...this.bounds, ...b }; }
    setPosition(x, y) { this.bounds.x = x; this.bounds.y = y; }
    setSize(w, h) { this.bounds.width = w; this.bounds.height = h; }
    setAlwaysOnTop() {}
    setVisibleOnAllWorkspaces() {}
    setSkipTaskbar() {}
    setMenuBarVisibility() {}
    setIgnoreMouseEvents() {}
    setTitle(t) { this.opts.title = t; }
    getNativeWindowHandle() { return this._hwndBuf; }
    loadFile(p) { this.loadedFile = p; return Promise.resolve(); }
    loadURL(u) { this.loadedUrl = u; return Promise.resolve(); }
    show() { this._visible = true; }
    showInactive() { this._visible = true; }
    hide() { this._visible = false; }
    focus() {}
    close() {
      if (this._destroyed) return;
      this._destroyed = true;
      this._visible = false;
      this.emit("closed");
    }
    destroy() { this.close(); }
  }

  class MockWebContentsView {
    constructor() {
      this.bounds = { x: 0, y: 0, width: 800, height: 600 };
      this.webContents = {
        isDestroyed: () => false,
        on: () => {},
        once: () => {},
        setWindowOpenHandler: () => {},
        loadURL: () => Promise.resolve(),
        executeJavaScript: () => Promise.resolve(),
        insertCSS: () => Promise.resolve(),
        getURL: () => "",
        close: () => {},
      };
    }
    setBounds(b) { this.bounds = { ...b }; }
  }

  const display = {
    id: 1,
    bounds: { x: 0, y: 0, width, height },
    workArea: { x: 0, y: 0, width, height: workHeight },
    scaleFactor,
  };

  return {
    handlers,
    listeners,
    createdWindows,
    registeredShortcuts,
    electron: {
      ipcMain: {
        handle: (ch, fn) => handlers.set(ch, fn),
        on: (ch, fn) => listeners.set(ch, fn),
      },
      BrowserWindow: MockBW,
      WebContentsView: MockWebContentsView,
      screen: {
        getPrimaryDisplay: () => display,
        getDisplayNearestPoint: () => display,
        getAllDisplays: () => [display],
        getCursorScreenPoint: () => ({ x: Math.floor(width / 2), y: Math.floor(height / 2) }),
        dipToScreenRect: (_w, r) => r,
      },
      globalShortcut: {
        register: (accel, fn) => { registeredShortcuts.set(accel, fn); return true; },
        unregister: (accel) => { registeredShortcuts.delete(accel); },
        isRegistered: (accel) => registeredShortcuts.has(accel),
      },
      Menu: {
        buildFromTemplate: () => ({ popup: () => {} }),
      },
      shell: { openExternal: async () => {} },
      clipboard: { writeText: () => {}, readText: () => "" },
    },
  };
}

function createMockAppBar() {
  const registered = new Map();
  const calls = [];
  return {
    registered,
    calls,
    appBar: {
      ABE_LEFT: 0,
      ABE_TOP: 1,
      ABE_RIGHT: 2,
      ABE_BOTTOM: 3,
      isSupported: () => true,
      hwndFromBuffer: (b) => String(b.readBigUInt64LE(0)),
      registerWindow: async (win, opts) => {
        const hwnd = String(win.getNativeWindowHandle().readBigUInt64LE(0));
        const title = win?.opts?.title || "win";
        registered.set(hwnd, { title, edge: opts?.edge });
        calls.push(["register", title, opts?.edge]);
        return { ok: true, hwnd };
      },
      unregisterWindow: async (win) => {
        const hwnd = String(win.getNativeWindowHandle().readBigUInt64LE(0));
        const title = win?.opts?.title || "win";
        registered.delete(hwnd);
        calls.push(["unregister", title]);
        return { ok: true };
      },
      unregisterAll: async () => {
        registered.clear();
        calls.push(["unregisterAll"]);
        return { ok: true };
      },
      pinAll: async () => { calls.push(["pinAll"]); return { ok: true }; },
      refitWindows: async () => { calls.push(["refitWindows"]); return { ok: true }; },
      setTaskbarAutoHide: async (v) => { calls.push(["setTaskbarAutoHide", v]); return { ok: true }; },
      listWindows: async () => [],
      focusWindow: async () => true,
      closeWindow: async () => true,
      minimizeWindow: async () => true,
      maximizeWindow: async () => true,
      controlActiveWindow: async () => true,
    },
  };
}

// ── R1: Zen Mode, Tray Entry, #layoutBtn, Clamping & "Aither" Click Targets ───

test("R1: Windows/Electron topbar consolidates Mode & Workspace pill, hotbar exposes Aither->app.cmdctr, and tenant-shell clamps compact height", () => {
  const topHtml = fs.readFileSync(path.join(WIN_DIR, "encasing-shell-topbar.html"), "utf8");
  const wsMenuHtml = fs.readFileSync(path.join(WIN_DIR, "encasing-shell-workspace-menu.html"), "utf8");
  const hotbarHtml = fs.readFileSync(path.join(WIN_DIR, "encasing-shell-hotbar.html"), "utf8");
  const tenantHtml = fs.readFileSync(path.join(WIN_DIR, "tenant-shell.html"), "utf8");

  assert.match(topHtml, /id="workspacePill"/, "topbar must expose consolidated #workspacePill at slot 0");
  assert.match(topHtml, /updateConsolidatedPill/, "topbar must update consolidated pill across Zen/HomeOS/AitherOS/UprizeOS modes");
  assert.match(topHtml, /launcher\.open/, "right-clicking consolidated #workspacePill must open launcher");
  assert.match(wsMenuHtml, /api\.setLayout\?\.\("zen"\)/, "workspace-menu popover must dispatch Zen layout action");
  assert.match(hotbarHtml, /lb:\s*"Aither",\s*cmd:\s*"app\.cmdctr"/, "hotbar SPIRITS F1 Aither slot must target app.cmdctr");
  assert.match(hotbarHtml, /shellApi\.run\(meta\.cmd\)|api\.run\?\.\(it\.cmd\)/, "hotbar slot click handler must dispatch cmd via shellApi.run or api.run");
  assert.match(tenantHtml, /overflow-y:\s*auto/i, "tenant-shell.html must remain scrollable on compact heights");
});

test("R1: Electron main.cjs exposes Zen Mode tray entry on Windows and preload exposes layoutMode/zen", { skip: !hasDeskElectron() }, () => {
  const mainSrc = fs.readFileSync(path.join(ELECTRON_DIR, "main.cjs"), "utf8");
  const preloadSrc = fs.readFileSync(path.join(ELECTRON_DIR, "encasing-shell-preload.cjs"), "utf8");

  assert.match(mainSrc, /Zen Mode/i, "main.cjs must include Zen Mode tray entry");
  assert.match(mainSrc, /layoutModeRow/, "main.cjs must construct cross-platform layoutModeRow tray item");
  assert.doesNotMatch(
    mainSrc,
    /process\.platform\s*===\s*["']linux["'][\s\S]{0,120}Zen Mode/,
    "Zen Mode tray entry must be available on Windows too (not gated strictly to linux)",
  );

  assert.match(preloadSrc, /setLayout:\s*\(/, "encasing-shell-preload.cjs must expose setLayout");
  assert.match(preloadSrc, /toggleZen:\s*\(/, "encasing-shell-preload.cjs must expose toggleZen");
});

test("R1: createEncasingShell Zen Mode unregisters AppBars, clamps openGargbot/openNativeAppWindow, and restores Command Cockpit", { skip: !hasDeskElectron() }, async () => {
  const { createEncasingShell } = require(path.join(ELECTRON_DIR, "encasing-shell.cjs"));
  const { electron, handlers, createdWindows } = createMockElectron({
    width: 1280,
    height: 600,
    workHeight: 560,
  });
  const { appBar, registered, calls } = createMockAppBar();
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "aither-win-zen-"));

  try {
    const statePath = path.join(tmpDir, "encasing-shell-state.json");
    const shellInst = createEncasingShell({
      electron,
      platform: "win32",
      homeDir: tmpDir,
      winAppBar: appBar,
      statePath,
      themePath: path.join(tmpDir, "darkglass-theme.json"),
      liveThemePath: path.join(tmpDir, "darkglass-live.json"),
    });

    await shellInst.openShell({ withRight: true, withHotbar: true, withWinStrip: true });

    // Enter Zen Mode via dispatchAction("shell.zen")
    shellInst.dispatchAction("shell.zen");
    await new Promise((r) => setTimeout(r, 40));

    const getStateFn = handlers.get("aither-shell:get-state");
    assert.ok(getStateFn, "aither-shell:get-state handler must be registered");
    const zenState = await getStateFn();
    assert.equal(zenState.layoutMode, "zen");
    assert.equal(zenState.zen, true);
    assert.equal(zenState.topBarOpen, true);
    assert.equal(zenState.hotbarOpen, false);
    assert.equal(zenState.leftOpen, false);

    // Sidebars / hotbar / winstrip / right must be unregistered from Win32 AppBar
    assert.ok(
      calls.some(([op, title]) => op === "unregister" && /Hotbar|Window Strip|awcopilot/i.test(title)),
      "Entering Zen Mode must unregister docked side/bottom/winstrip AppBars",
    );
    const regTitles = Array.from(registered.values()).map((v) => v.title);
    assert.deepEqual(regTitles, ["AitherOS Top Bar"]);

    // Verify layout_mode persisted in encasing-shell-state.json
    const persisted = JSON.parse(fs.readFileSync(statePath, "utf8"));
    assert.equal(persisted.layout_mode, "zen");

    // Verify openTenantShell & openNativeAppWindow clamp inside compact 560px workArea (with 30px topbar reserved)
    shellInst.openTenantShell();
    const tenantWin = createdWindows.find((w) => w.opts.title === "Aither Workspace");
    assert.ok(tenantWin, "openTenantShell() must create Aither Workspace BrowserWindow");
    assert.ok(tenantWin.opts.y >= 30, `Tenant window y=${tenantWin.opts.y} overlapped slim topbar`);
    assert.ok(
      tenantWin.opts.y + tenantWin.opts.height <= 560 - 12,
      `Tenant window (${tenantWin.opts.y} + ${tenantWin.opts.height}) clipped off bottom of 560px workArea`,
    );

    const appWin = shellInst.openNativeAppWindow("https://acme.aitherium.com", null, {
      title: "CompactApp",
      key: "compact-app",
      height: 900,
    });
    assert.ok(appWin, "openNativeAppWindow() must create app window");
    assert.ok(
      appWin.opts.y >= 30 && appWin.opts.y + appWin.opts.height <= 560 - 12,
      `Native app window (${appWin.opts.y} + ${appWin.opts.height}) clipped off bottom of 560px workArea`,
    );

    // Toggle back to Command Cockpit
    shellInst.dispatchAction("shell.set-layout:command");
    await new Promise((r) => setTimeout(r, 40));
    const cmdState = await getStateFn();
    assert.equal(cmdState.layoutMode, "command");
    assert.equal(cmdState.zen, false);
    assert.equal(cmdState.hotbarOpen, true);
    assert.equal(cmdState.leftOpen, true);

    await shellInst.shutdown();
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

// ── R2: "Aitherium" Top-Bar Brand, Workspace Dropdown & Unified workspace.json ──

test("R2: Topbar displays consolidated Aitherium Mode & Workspace pill and Dark Glass openWorkspaceMenu popover", () => {
  const topHtml = fs.readFileSync(path.join(WIN_DIR, "encasing-shell-topbar.html"), "utf8");
  const wsMenuHtml = fs.readFileSync(path.join(WIN_DIR, "encasing-shell-workspace-menu.html"), "utf8");
  assert.match(topHtml, /id="workspacePill"/);
  assert.match(topHtml, /id="workspaceName"[^>]*>Aitherium</, "Unbranded workspace pill must default to Aitherium");
  assert.match(topHtml, /api\.openWorkspaceMenu\?\.\(/, "Clicking workspace pill must invoke api.openWorkspaceMenu");
  assert.match(topHtml, /contextmenu[\s\S]*launcher\.open/, "Right-clicking consolidated workspace pill must open Launcher (awnix0 parity)");
  assert.match(wsMenuHtml, /settings\.open/, "Workspace popover Quick Actions must expose Workspace Settings");
});

test("R2: Unified ~/.aither/workspace.json schema (with oidc_issuer), bidirectional mirroring, and no layout_mode pollution", { skip: !hasDeskElectron() }, () => {
  const { loadAitherWorkspaces, saveActiveWorkspace } = require(path.join(ELECTRON_DIR, "encasing-shell.cjs"));
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "aither-r2-ws-"));

  try {
    fs.mkdirSync(path.join(tmpHome, ".aither"), { recursive: true });
    fs.mkdirSync(path.join(tmpHome, ".config", "awnix"), { recursive: true });
    fs.writeFileSync(
      path.join(tmpHome, ".config", "awnix", "desktop.json"),
      JSON.stringify({ schema: 1, layout_mode: "zen", top_bar_mode: "single", brand: "Aitherium" }),
      "utf8",
    );

    const saved = saveActiveWorkspace("Acme", {
      homeDir: tmpHome,
      overrides: {
        brand: "AcmeBot",
        accent: "#F4B740",
        api_base_url: "https://acme-api.aitherium.com",
        oidc_issuer: "https://idp.acme.aitherium.com",
      },
    });
    assert.equal(saved.active, "Acme");
    assert.equal(saved.activeBrand, "AcmeBot");

    const wsPath = path.join(tmpHome, ".aither", "workspace.json");
    assert.ok(fs.existsSync(wsPath), "saveActiveWorkspace must write unified ~/.aither/workspace.json");
    const ws = JSON.parse(fs.readFileSync(wsPath, "utf8"));
    assert.equal(ws.portal_url, "https://acme.aitherium.com");
    assert.equal(ws.api_base_url, "https://acme-api.aitherium.com");
    assert.equal(ws.oidc_issuer, "https://idp.acme.aitherium.com");
    assert.equal(ws.brand, "AcmeBot");
    assert.equal(String(ws.accent).toUpperCase(), "#F4B740");
    assert.equal("layout_mode" in ws, false, "workspace.json must NOT contain layout_mode");

    // Bidirectional mirrors preserved
    const activeWs = JSON.parse(fs.readFileSync(path.join(tmpHome, ".aither", "active-workspace.json"), "utf8"));
    assert.equal(activeWs.name, "Acme");
    assert.equal(activeWs.brand, "AcmeBot");
    assert.equal(activeWs.oidc_issuer, "https://idp.acme.aitherium.com");
    const deskTenant = JSON.parse(fs.readFileSync(path.join(tmpHome, ".aither", "desk-tenant.json"), "utf8"));
    assert.equal(deskTenant.tenant_id, "tnt_acme");
    assert.equal(deskTenant.oidc_issuer, "https://idp.acme.aitherium.com");
    const linuxDesktop = JSON.parse(fs.readFileSync(path.join(tmpHome, ".config", "awnix", "desktop.json"), "utf8"));
    assert.equal(linuxDesktop.layout_mode, "zen", "Workspace switch must not clobber device-local layout_mode");
    assert.equal(linuxDesktop.top_bar_mode, "single");

    // Precedence: workspace.json wins over stale active-workspace.json on subsequent loadAitherWorkspaces
    fs.writeFileSync(path.join(tmpHome, ".aither", "active-workspace.json"), JSON.stringify({ name: "Eusyra" }), "utf8");
    const loaded = loadAitherWorkspaces({ homeDir: tmpHome });
    assert.equal(loaded.ok, true);
    assert.equal(loaded.active, "Acme");
    assert.equal(loaded.workspace.oidc_issuer, "https://idp.acme.aitherium.com");
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

// ── R3: Android Native Parity in Mission Control, Right Rail & Electron IPC ───

test("R3: Windows Mission Control and Right Rail surfaces expose 4-domain Android parity, Mesh targets, Pairing & Lending", () => {
  const mcHtml = fs.readFileSync(path.join(WIN_DIR, "encasing-shell-mission-control.html"), "utf8");
  const rightHtml = fs.readFileSync(path.join(WIN_DIR, "encasing-shell-right.html"), "utf8");

  for (const domain of ["Fleet", "Fairies", "Local AI", "System"]) {
    assert.ok(mcHtml.includes(domain), `encasing-shell-mission-control.html missing Android domain ${domain}`);
  }
  for (const node of ["auto", "server", "pc", "laptop", "workstation", "phone"]) {
    assert.ok(mcHtml.includes(node), `encasing-shell-mission-control.html missing Mesh target ${node}`);
  }
  assert.ok(mcHtml.includes("mesh.target"), "Mission Control must wire mesh.target action");
  assert.ok(mcHtml.includes("worker.set"), "Mission Control must wire worker.set KVHolder/lending action");
  assert.ok(mcHtml.includes("hearth.consent"), "Mission Control must wire hearth.consent toggle");
  assert.ok(rightHtml.includes("pair.code"), "encasing-shell-right.html must wire pair.code pairing action");
  assert.match(rightHtml, /link\s+device|pair\s+code/i, "Right rail must label Link Device / Pair Code");
  assert.ok(rightHtml.includes("pairCodeInput") && rightHtml.includes("pairCodeBtn"), "Right rail must render pair code input & button");
});

test("R3: Electron mcExec persists mesh.target, worker.set, pair.code, hearth.consent, reflects in mcSnapshot, and enforces Child guard", { skip: !hasDeskElectron() }, async () => {
  const { createEncasingShell } = require(path.join(ELECTRON_DIR, "encasing-shell.cjs"));
  const { electron, handlers } = createMockElectron();
  const { appBar } = createMockAppBar();
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "aither-r3-ipc-"));

  try {
    const shellInst = createEncasingShell({
      electron,
      platform: "win32",
      homeDir: tmpDir,
      winAppBar: appBar,
      statePath: path.join(tmpDir, "encasing-shell-state.json"),
      themePath: path.join(tmpDir, "darkglass-theme.json"),
      liveThemePath: path.join(tmpDir, "darkglass-live.json"),
    });
    shellInst.toggleLauncher();

    const mcExec = handlers.get("aither-shell:mc-exec");
    const mcSnapshot = handlers.get("aither-shell:mc-snapshot");
    assert.ok(mcExec, "aither-shell:mc-exec IPC handler must be registered");
    assert.ok(mcSnapshot, "aither-shell:mc-snapshot IPC handler must be registered");

    // 1. mesh.target persists to ~/.aither/mesh-target.json
    const meshRes = await mcExec(null, "mesh.target server");
    assert.equal(meshRes.ok, true);
    assert.equal(meshRes.meshTarget.target, "server");
    const meshOnDisk = JSON.parse(fs.readFileSync(path.join(tmpDir, ".aither", "mesh-target.json"), "utf8"));
    assert.equal(meshOnDisk.target, "server");

    // 2. worker.set persists to ~/.aither/worker-lending.json
    const workerRes = await mcExec(null, 'worker.set {"worker_on":true,"kv_lending":true,"parallel":3,"only_wifi":true}');
    assert.equal(workerRes.ok, true);
    assert.equal(workerRes.workerLending.worker_on, true);
    assert.equal(workerRes.workerLending.kv_lending, true);
    assert.equal(workerRes.workerLending.parallel, 3);
    const workerOnDisk = JSON.parse(fs.readFileSync(path.join(tmpDir, ".aither", "worker-lending.json"), "utf8"));
    assert.equal(workerOnDisk.worker_on, true);
    assert.equal(workerOnDisk.parallel, 3);

    // 3. hearth.consent persists to ~/.aither/hearth-consent.json
    const hearthRes = await mcExec(null, 'hearth.consent {"calendar_read_only":true,"mail_read_only":false,"continuous_voice":true}');
    assert.equal(hearthRes.ok, true);
    assert.equal(hearthRes.hearthConsent.calendar_read_only, true);
    assert.equal(hearthRes.hearthConsent.continuous_voice, true);
    const hearthOnDisk = JSON.parse(fs.readFileSync(path.join(tmpDir, ".aither", "hearth-consent.json"), "utf8"));
    assert.equal(hearthOnDisk.calendar_read_only, true);

    // 4. mcSnapshot reflects persisted Android MDM state
    const snap = await mcSnapshot();
    assert.equal(snap.meshTarget.target, "server");
    assert.equal(snap.workerLending.worker_on, true);
    assert.equal(snap.workerLending.parallel, 3);
    assert.equal(snap.hearthConsent.calendar_read_only, true);

    // 5. pair.code status returns structured linkUrl
    const pairStatus = await mcExec(null, "pair.code status");
    assert.equal(pairStatus.ok, true);
    assert.match(pairStatus.linkUrl, /auth\/device/);

    // 6. Child/Lite guard blocks mesh.target & worker.set mutations when child_device=true
    const childEnable = await mcExec(null, 'hearth.consent {"child_device":true}');
    assert.equal(childEnable.ok, true);
    const blockedMesh = await mcExec(null, "mesh.target pc");
    assert.equal(blockedMesh.ok, false);
    assert.equal(blockedMesh.error, "child_device_restricted");
    const blockedWorker = await mcExec(null, "worker.set worker_on=false");
    assert.equal(blockedWorker.ok, false);
    assert.equal(blockedWorker.error, "child_device_restricted");

    await shellInst.shutdown();
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

// ── R4: Release Artifacts, Zero-Drift Sync & Brand Hygiene ────────────────────

test("R4: VERSION=1.0.0, CHANGELOG.md, ci.yml, brand hygiene & sync-awkit-shell --check", () => {
  const versionPath = path.join(UI_ROOT, "VERSION");
  const changelogPath = path.join(UI_ROOT, "CHANGELOG.md");
  const ciPath = path.join(UI_ROOT, ".github", "workflows", "ci.yml");

  assert.equal(fs.readFileSync(versionPath, "utf8").trim(), "1.0.0");
  assert.ok(fs.readFileSync(changelogPath, "utf8").includes("1.0.0"));
  assert.ok(fs.existsSync(ciPath), ".github/workflows/ci.yml must exist");

  for (const dir of [WIN_DIR, SURFACES_DIR]) {
    for (const f of fs.readdirSync(dir)) {
      if (!/\.(html|css|cjs|js)$/i.test(f)) continue;
      const txt = fs.readFileSync(path.join(dir, f), "utf8");
      assert.equal(txt.includes(FORBIDDEN_BRAND), false, `Forbidden brand spelling found in ${path.join(dir, f)}`);
    }
  }

  const syncTool = require(SYNC_SCRIPT);
  for (const f of fs.readdirSync(SURFACES_DIR)) {
    if (!/\.(html|css)$/i.test(f)) continue;
    const src = syncTool.transformSurfaceForTarget(f, "ui-windows", fs.readFileSync(path.join(SURFACES_DIR, f)));
    const dst = fs.readFileSync(path.join(WIN_DIR, f));
    assert.equal(Buffer.compare(src, dst), 0, `desktop/windows/${f} drifted from packages/awkit-shell/surfaces/${f}`);
  }

  if (fs.existsSync(path.join(DESK_ROOT, "package.json"))) {
    execFileSync(process.execPath, [SYNC_SCRIPT, "--check"], { cwd: UI_ROOT, stdio: "pipe" });
  }
});
