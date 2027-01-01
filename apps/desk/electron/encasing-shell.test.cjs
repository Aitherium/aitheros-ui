"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");
const prevUnifiedLinuxShell = process.env.AWDESK_UNIFIED_LINUX_SHELL;
process.env.AWDESK_UNIFIED_LINUX_SHELL = "1";
test.after(() => {
  if (prevUnifiedLinuxShell === undefined) delete process.env.AWDESK_UNIFIED_LINUX_SHELL;
  else process.env.AWDESK_UNIFIED_LINUX_SHELL = prevUnifiedLinuxShell;
});
const { createWinAppBar, hwndFromBuffer, ABE_LEFT, ABE_RIGHT, ABE_BOTTOM } = require("./win-appbar.cjs");
const {
  LEFT_WIDTH,
  RIGHT_WIDTH,
  HOSTED_APP_PARTITION,
  WEB_APP_PARTITION,
  SPIRIT_URLS,
  STRATAGEM_WIN_COMMANDS,
  isAitheriumHostedUrl,
  isAitheriumLoginUrl,
  isFirstVisitReturnBounce,
  SEED_DESK_CONSENT_JS,
  partitionForAppUrl,
  mintExternalHandoffUrl,
  loadStratagems,
  shapeGenesisExpeditions,
  createEncasingShell,
} = require("./encasing-shell.cjs");

test("hwndFromBuffer decodes 64-bit little-endian Windows HWND cleanly", () => {
  const buf = Buffer.alloc(8);
  buf.writeBigUInt64LE(0x0000000000120456n, 0);
  assert.equal(hwndFromBuffer(buf), String(0x120456));
  assert.equal(hwndFromBuffer(Buffer.alloc(2)), null);
});

test("createWinAppBar is a safe no-op on non-win32 and exposes edge constants", async () => {
  const bar = createWinAppBar({ platform: "linux" });
  assert.equal(bar.isSupported(), false);
  assert.equal(ABE_LEFT, 0);
  assert.equal(ABE_RIGHT, 2);
  assert.equal(ABE_BOTTOM, 3);
  const res = await bar.registerWindow({ getNativeWindowHandle: () => Buffer.alloc(8) }, {
    edge: ABE_LEFT, left: 0, top: 0, right: LEFT_WIDTH, bottom: 1080,
  });
  assert.equal(res.ok, false);
  assert.equal(res.reason, "unsupported");
  assert.equal(LEFT_WIDTH, 236);
  assert.equal(RIGHT_WIDTH, 416);
});

test("encasingShell exposes getState and persists state cleanly", () => {
  const tmpState = path.join(os.tmpdir(), `encasing-test-${process.pid}-${Date.now()}.json`);
  try {
    const shell = createEncasingShell({ statePath: tmpState });
    const st = shell.getState();
    assert.equal(st.active, false);
    assert.equal(st.leftOpen, false);
    assert.equal(st.hotbarOpen, false);
    assert.equal(typeof st.appBarSupported, "boolean");
    assert.equal(typeof shell.restoreSavedState, "function");
  } finally {
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("spirit.atlas routes directly to Atlas PM board (not generic chat)", () => {
  assert.equal(SPIRIT_URLS["spirit.atlas"], "https://app.aitherium.com/solo?app=atlas-pm");
});

test("shapeGenesisExpeditions prioritizes owner expeditions over discord alert captures and adds deep links", () => {
  const shaped = shapeGenesisExpeditions([
    {
      id: "183722aa-e283-41b2-bc10-83af0d5b1e4c",
      title: "atlas:task_938d Investigate alert",
      owner: "discord:capture",
      status: "active",
      pending_gates: 0,
      updated_at: "2026-12-05T00:20:00Z",
    },
    {
      id: "6c4f824d-38cd-43ef-b7f1-3712d828556f",
      title: "Codegeist 2026 — AitherContext",
      owner: "david",
      status: "active",
      pending_gates: 1,
      updated_at: "2026-12-05T00:15:00Z",
    },
  ]);
  assert.equal(shaped.length, 2);
  assert.equal(shaped[0].fullId, "6c4f824d-38cd-43ef-b7f1-3712d828556f");
  assert.equal(shaped[0].status, "active · 1 gate");
  assert.equal(shaped[0].url, "https://app.aitherium.com/expeditions/6c4f824d-38cd-43ef-b7f1-3712d828556f");
  assert.equal(shaped[1].owner, "discord:capture");
});

test("toggleRadial shows synchronously before slow telemetry resolves and handles rapid show->hide->show + blur guard", async () => {
  const { EventEmitter } = require("node:events");
  const created = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.bounds = { x: opts.x, y: opts.y, width: opts.width, height: opts.height };
      this.setBoundsCalls = 0;
      this.sent = [];
      this.webContents = {
        isLoading: () => false,
        once: () => {},
        send: (ch, payload) => this.sent.push([ch, payload]),
      };
      created.push(this);
    }
    setAlwaysOnTop() {}
    loadFile() {}
    setBounds(b) { this.bounds = b; this.setBoundsCalls += 1; }
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible; }
    show() { this.visible = true; }
    hide() { this.visible = false; }
    focus() {}
    close() { this.destroyed = true; }
  }
  const fakeElectron = {
    BrowserWindow: FakeBrowserWindow,
    ipcMain: { on() {}, handle() {} },
    screen: {
      getCursorScreenPoint: () => ({ x: 960, y: 540 }),
      getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
      getDisplayNearestPoint: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
    },
    shell: { openExternal() {} },
  };
  let resolveTelem;
  const slowTelem = new Promise((r) => { resolveTelem = r; });
  const tmpState = path.join(os.tmpdir(), `encasing-radial-test-${process.pid}-${Date.now()}.json`);
  const prevUnified = process.env.AWKIT_UNIFIED_SHELL;
  process.env.AWKIT_UNIFIED_SHELL = "1";
  try {
    const sh = createEncasingShell({
      electron: fakeElectron,
      readTelemetry: () => slowTelem,
      statePath: tmpState,
    });
    // 1. Show synchronously BEFORE slowTelem resolves
    sh.toggleRadial(-1);
    assert.equal(created.length, 1);
    const rw = created[0];
    assert.equal(rw.isVisible(), true, "radial window must show immediately without awaiting telemetry");
    // 2. Blur within 180ms guard must NOT eat the immediate summon
    rw.emit("blur");
    assert.equal(rw.isVisible(), true, "blur within 180ms grace period must not hide radial");
    // 3. Rapid hide -> show toggles cleanly without recreating window or redundant setBounds
    sh.toggleRadial(-1);
    assert.equal(rw.isVisible(), false, "second toggle hides instantly");
    sh.toggleRadial(-1);
    assert.equal(rw.isVisible(), true, "third toggle re-shows instantly");
    assert.equal(created.length, 1, "reuses single pre-created radial window");
    assert.equal(rw.setBoundsCalls, 0, "does not call setBounds when monitor bounds unchanged");
    // 4. Async telemetry resolution silently pushes telemetryOnly update while visible
    resolveTelem({ gpuName: "RTX 5090", vramUsed: 8000, vramTot: 32000, gpuUtil: 25 });
    await new Promise((r) => setTimeout(r, 20));
    const telemMsg = rw.sent.find(([ch, p]) => ch === "aither-radial:state" && p && p.telemetryOnly);
    assert.ok(telemMsg, "async telemetry update sent to visible radial");
    assert.match(telemMsg[1].gpuLabel, /RTX 5090/);
  } finally {
    if (prevUnified === undefined) delete process.env.AWKIT_UNIFIED_SHELL;
    else process.env.AWKIT_UNIFIED_SHELL = prevUnified;
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("vendor/stratagems.json has 32 prefix-free sequences across 4 banks, all mapped to Windows actions, and toggleStratagem is instant", () => {
  const { EventEmitter } = require("node:events");
  const m = loadStratagems(path.join(__dirname, ".."));
  assert.equal(m.banks.length, 4);
  assert.equal(m.stratagems.length, 32);

  // Prefix-free within each bank + every stratagem ID mapped in STRATAGEM_WIN_COMMANDS
  const byBank = new Map();
  for (const s of m.stratagems) {
    assert.ok(STRATAGEM_WIN_COMMANDS[s.id], `missing Windows mapping for stratagem ${s.id}`);
    const key = s.seq.join("");
    const arr = byBank.get(s.bank) || [];
    for (const prev of arr) {
      assert.equal(prev.startsWith(key) || key.startsWith(prev), false, `prefix collision in ${s.bank}: ${prev} vs ${key}`);
    }
    arr.push(key);
    byBank.set(s.bank, arr);
  }

  // Hotbar HTML carries [⚡↑↓] button + hotkey micro-badges
  const hb = fs.readFileSync(path.join(__dirname, "encasing-shell-hotbar.html"), "utf8");
  assert.match(hb, /id="stratagemBtn"/);
  assert.match(hb, /⚡↑↓/);
  assert.match(hb, /class="hk-badge"/);

  // toggleStratagem instant show/hide + deployStratagem dispatch
  const created = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.webContents = { isLoading: () => false, once: () => {}, send: () => {} };
      created.push(this);
    }
    setAlwaysOnTop() {}
    loadFile() {}
    setBounds() {}
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible; }
    show() { this.visible = true; }
    hide() { this.visible = false; }
    focus() {}
    close() { this.destroyed = true; }
  }
  const ran = [];
  const tmpState = path.join(os.tmpdir(), `encasing-strat-test-${process.pid}-${Date.now()}.json`);
  const prevUnified = process.env.AWKIT_UNIFIED_SHELL;
  process.env.AWKIT_UNIFIED_SHELL = "1";
  try {
    const sh = createEncasingShell({
      electron: {
        BrowserWindow: FakeBrowserWindow,
        ipcMain: { on() {}, handle() {} },
        screen: {
          getCursorScreenPoint: () => ({ x: 960, y: 540 }),
          getDisplayNearestPoint: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
        },
        shell: { openExternal() {} },
      },
      runCommand: (cmd) => ran.push(cmd),
      statePath: tmpState,
    });
    sh.toggleStratagem();
    assert.equal(created.length, 1);
    assert.equal(created[0].isVisible(), true);
    sh.toggleStratagem();
    assert.equal(created[0].isVisible(), false);
    const res = sh.deployStratagem("cap_snip");
    assert.equal(res.ok, true);
    assert.equal(res.cmd, "snip.region");
    assert.ok(ran.includes("snip.region"));
  } finally {
    if (prevUnified === undefined) delete process.env.AWKIT_UNIFIED_SHELL;
    else process.env.AWKIT_UNIFIED_SHELL = prevUnified;
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("leftOverlay defaults to false (Push) and persists toggleLeftOverlay / setLeftOverlay cleanly", async () => {
  const tmpState = path.join(os.tmpdir(), `encasing-overlay-test-${process.pid}-${Date.now()}.json`);
  try {
    const sh = createEncasingShell({ statePath: tmpState });
    assert.equal(sh.getState().leftOverlay, false);
    assert.equal(sh.getState().leftMode, "push");

    const st1 = await sh.toggleLeftOverlay();
    assert.equal(st1.leftOverlay, true);
    assert.equal(st1.leftMode, "overlay");
    const persisted1 = JSON.parse(fs.readFileSync(tmpState, "utf8"));
    assert.equal(persisted1.leftOverlay, true);

    const st2 = await sh.setLeftOverlay(false);
    assert.equal(st2.leftOverlay, false);
    assert.equal(st2.leftMode, "push");
    const persisted2 = JSON.parse(fs.readFileSync(tmpState, "utf8"));
    assert.equal(persisted2.leftOverlay, false);
    await sh.shutdown();
  } finally {
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("SPIRIT_URLS exposes Crew 2/2 spirits and eliminates stale /embed/chat popups", () => {
  assert.equal("spirit.aither" in SPIRIT_URLS, false);
  for (const [, url] of Object.entries(SPIRIT_URLS)) {
    assert.ok(!url.includes("/embed/chat"), `stale /embed/chat URL leaked: ${url}`);
  }
  for (const id of [
    "spirit.athena", "spirit.apollo", "spirit.chaos", "spirit.prometheus",
    "spirit.genesis", "spirit.scribe", "spirit.terra", "spirit.ignis",
    "spirit.hydra", "spirit.aeros",
  ]) {
    assert.match(SPIRIT_URLS[id], /^https:\/\/app\.aitherium\.com\/solo\?app=/);
  }
});

test("openRight switches cleanly from chrome-extension:// sidepanel back to encasing-shell-right.html", async () => {
  const { EventEmitter } = require("node:events");
  const tmpState = path.join(os.tmpdir(), `encasing-right-switch-${process.pid}-${Date.now()}.json`);
  const created = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.bounds = { x: opts.x, y: opts.y, width: opts.width, height: opts.height };
      this.currentUrl = "";
      this.sent = [];
      this.loadedFiles = [];
      const wc = new EventEmitter();
      wc.getURL = () => this.currentUrl;
      wc.send = (ch, payload) => this.sent.push([ch, payload]);
      wc.setWindowOpenHandler = () => {};
      wc.executeJavaScript = () => Promise.resolve();
      this.webContents = wc;
      created.push(this);
    }
    show() { this.visible = true; }
    focus() {}
    setAlwaysOnTop() {}
    setBounds(b) { this.bounds = b; }
    getBounds() { return this.bounds; }
    loadURL(url) { this.currentUrl = url; this.webContents.emit("did-finish-load"); return Promise.resolve(); }
    loadFile(filePath) {
      this.loadedFiles.push(filePath);
      this.currentUrl = `file:///${path.basename(filePath)}`;
      this.webContents.emit("did-finish-load");
      return Promise.resolve();
    }
    isDestroyed() { return this.destroyed; }
    getNativeWindowHandle() { return Buffer.alloc(8); }
    close() { this.destroyed = true; }
  }
  const disp = {
    bounds: { x: 0, y: 0, width: 3840, height: 2160 },
    workArea: { x: 0, y: 0, width: 3840, height: 2112 },
    scaleFactor: 1.75,
  };
  const prevUnified = process.env.AWKIT_UNIFIED_SHELL;
  process.env.AWKIT_UNIFIED_SHELL = "1";
  const sh = createEncasingShell({
    platform: "linux",
    electron: {
      BrowserWindow: FakeBrowserWindow,
      ipcMain: { on() {}, handle() {} },
      screen: {
        getPrimaryDisplay: () => disp,
        getCursorScreenPoint: () => ({ x: 960, y: 540 }),
        getDisplayNearestPoint: () => disp,
        getDisplayMatching: () => disp,
      },
      shell: { openExternal() {} },
    },
    statePath: tmpState,
  });
  try {
    await sh.openRight("system");
    assert.equal(created.length, 1);
    const rw = created[0];
    assert.equal(rw.sent.some(([ch, tab]) => ch === "aither-shell:tab" && tab === "system"), true);
    // Simulate awcopilot extension having taken over rightWin
    rw.currentUrl = "chrome-extension://abcdefghijklmnop/sidepanel.html";
    rw.sent.length = 0;
    await sh.openRight("spirits");
    assert.ok(rw.loadedFiles.some((f) => f.endsWith("encasing-shell-right.html")));
    assert.deepEqual(rw.sent[0], ["aither-shell:tab", "spirits"]);
  } finally {
    await sh.shutdown();
    if (prevUnified === undefined) delete process.env.AWKIT_UNIFIED_SHELL;
    else process.env.AWKIT_UNIFIED_SHELL = prevUnified;
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("toggleMinimizeLeft clamps height inside TopBar/WinStrip and Hotbar band at high DPI", async () => {
  const { EventEmitter } = require("node:events");
  const tmpState = path.join(os.tmpdir(), `encasing-left-dpi-${process.pid}-${Date.now()}.json`);
  const created = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.bounds = { x: opts.x, y: opts.y, width: opts.width, height: opts.height };
      const wc = new EventEmitter();
      wc.send = () => {};
      this.webContents = wc;
      created.push(this);
    }
    show() { this.visible = true; }
    hide() { this.visible = false; }
    setAlwaysOnTop() {}
    setBounds(b) { this.bounds = b; }
    getBounds() { return this.bounds; }
    loadFile() {}
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible; }
    getNativeWindowHandle() { return Buffer.alloc(8); }
    close() { this.destroyed = true; }
  }
  const disp = {
    bounds: { x: 0, y: 0, width: 3840, height: 2160 },
    workArea: { x: 0, y: 0, width: 3840, height: 2112 },
    scaleFactor: 1.75,
  };
  const prevUnified = process.env.AWKIT_UNIFIED_SHELL;
  process.env.AWKIT_UNIFIED_SHELL = "1";
  const sh = createEncasingShell({
    platform: "linux",
    electron: {
      BrowserWindow: FakeBrowserWindow,
      ipcMain: { on() {}, handle() {} },
      screen: {
        getPrimaryDisplay: () => disp,
        getDisplayNearestPoint: () => disp,
        getDisplayMatching: () => disp,
        getCursorScreenPoint: () => ({ x: 960, y: 540 }),
      },
      shell: { openExternal() {} },
    },
    statePath: tmpState,
  });
  try {
    await sh.setAutoHideLeft(false);
    await sh.openShell({ withHotbar: true });
    const leftWin = created.find((w) => w.opts && w.opts.title === "AitherOS Shell Rail");
    assert.ok(leftWin, "leftWin should be created");
    await sh.toggleMinimizeLeft();
    assert.ok(leftWin.bounds.y >= 30, `expected y >= TOPBAR_HEIGHT (30), got ${leftWin.bounds.y}`);
    assert.ok(leftWin.bounds.y + leftWin.bounds.height <= 2112 - 60, `leftWin overlapped taskbar/hotbar: bottom=${leftWin.bounds.y + leftWin.bounds.height}`);
  } finally {
    await sh.shutdown();
    if (prevUnified === undefined) delete process.env.AWKIT_UNIFIED_SHELL;
    else process.env.AWKIT_UNIFIED_SHELL = prevUnified;
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("showBubble attaches portraitDataUrl + metadata, narrates actionable cards, and dispatches bubble.snooze / voice.speak / Wave 1D preload IPCs", async () => {
  const { EventEmitter } = require("node:events");
  const tmpState = path.join(os.tmpdir(), `encasing-bubble-test-${process.pid}-${Date.now()}.json`);
  const created = [];
  const narrated = [];
  const ran = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.bounds = { x: opts.x, y: opts.y, width: opts.width, height: opts.height };
      this.sent = [];
      const wc = new EventEmitter();
      wc.send = (ch, payload) => this.sent.push([ch, payload]);
      wc.executeJavaScript = () => Promise.resolve();
      wc.setWindowOpenHandler = () => {};
      this.webContents = wc;
      created.push(this);
    }
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    setAlwaysOnTop() {}
    setBounds(b) { this.bounds = b; }
    getBounds() { return this.bounds; }
    loadFile() { this.webContents.emit("did-finish-load"); return Promise.resolve(); }
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible; }
    getNativeWindowHandle() { return Buffer.alloc(8); }
    close() { this.destroyed = true; this.emit("closed"); }
  }
  const disp = {
    bounds: { x: 0, y: 0, width: 1920, height: 1080 },
    workArea: { x: 0, y: 0, width: 1920, height: 1040 },
    scaleFactor: 1,
  };
  const sh = createEncasingShell({
    platform: "linux",
    electron: {
      BrowserWindow: FakeBrowserWindow,
      ipcMain: { on() {}, handle() {} },
      screen: {
        getPrimaryDisplay: () => disp,
        getDisplayNearestPoint: () => disp,
        getDisplayMatching: () => disp,
        getCursorScreenPoint: () => ({ x: 960, y: 540 }),
      },
      shell: { openExternal() {} },
    },
    runCommand: (cmd) => ran.push(cmd),
    narrate: (text, opts) => narrated.push({ text, opts }),
    shouldAutoSpeak: () => true,
    statePath: tmpState,
  });
  try {
    sh.showBubble("Approve deployment to production?", 0, {
      cardId: "card_abc123",
      title: "Production Gate",
      category: "decision",
      priority: "high",
      threadUrl: "https://app.aitherium.com/decisions/card_abc123",
      options: [{ key: "approve", label: "Approve" }],
    });
    const bw = created[0];
    assert.ok(bw, "bubble window created");
    const bubbleEvent = bw.sent.find(([ch]) => ch === "aither-shell:bubble");
    assert.ok(bubbleEvent, "bubble payload sent on did-finish-load");
    const payload = bubbleEvent[1];
    assert.equal(payload.cardId, "card_abc123");
    assert.equal(payload.priority, "high");
    assert.equal(payload.category, "decision");
    assert.equal(payload.threadUrl, "https://app.aitherium.com/decisions/card_abc123");
    assert.match(payload.portraitDataUrl, /^data:image\/(png|jpeg|webp);base64,/);
    assert.equal(narrated.length, 1);
    assert.equal(narrated[0].opts.voice, "chatterbox:aither");

    sh.dispatchAction("voice.speak", { text: "Hello Aither", voice: "chatterbox:aither" });
    assert.equal(narrated.length, 2);

    sh.dispatchAction("bubble.snooze", { cardId: "card_abc123", minutes: 15 });
    assert.equal(bw.isDestroyed(), true);

    sh.dispatchAction("talk.toggle");
    assert.ok(ran.includes("voice.talk"));

    const preloadSrc = fs.readFileSync(path.join(__dirname, "encasing-shell-preload.cjs"), "utf8");
    for (const api of [
      "getRecordingState", "stopRecording", "onRecordingState",
      "openUserHub", "toggleVisionWatch", "onTelemetry",
      "minimizeWindow", "maximizeWindow", "controlActiveWindow", "onWindowsChanged",
    ]) {
      assert.ok(preloadSrc.includes(`${api}:`), `encasing-shell-preload.cjs missing ${api}`);
    }
    const shellSrc = fs.readFileSync(path.join(__dirname, "encasing-shell.cjs"), "utf8");
    assert.match(shellSrc, /orbVision\.askViaLocalBonsai/);
    assert.match(shellSrc, /shellTelemetry\.invalidateVirtualDesktops/);
    assert.match(shellSrc, /\/api\/cognitive\/curate/);
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("detectAudioFormat sniffs RIFF WAV vs ID3/MPEG-sync MP3 and playSynthWav returns exit-code accuracy", async () => {
  const { EventEmitter } = require("node:events");
  const { detectAudioFormat } = require("./encasing-shell.cjs");
  assert.equal(detectAudioFormat(Buffer.from("RIFF\x00\x00\x00\x00WAVE"), "mp3"), "wav");
  assert.equal(detectAudioFormat(Buffer.from("ID3\x04\x00\x00"), "wav"), "mp3");
  assert.equal(detectAudioFormat(Buffer.from([0xff, 0xf3, 0x64, 0xc4]), ""), "mp3");
  assert.equal(detectAudioFormat(Buffer.from([0xff, 0xfb, 0x90, 0x00]), ""), "mp3");
  assert.equal(detectAudioFormat(Buffer.from([0xff, 0xf2, 0x00, 0x00]), ""), "mp3");
  assert.equal(detectAudioFormat(Buffer.from("0000"), "mp3"), "mp3");

  const spawned = [];
  let nextExitCode = 1;
  const fakeSpawn = (cmd, args, opts) => {
    const child = new EventEmitter();
    spawned.push({ cmd, args, env: opts?.env });
    setImmediate(() => child.emit("exit", nextExitCode));
    return child;
  };
  const tmpState = path.join(os.tmpdir(), `encasing-audio-test-${process.pid}-${Date.now()}.json`);
  const sh = createEncasingShell({
    platform: "win32",
    winAppBar: {
      isSupported: () => false,
      listWindows: () => Promise.resolve([]),
      unregisterAll: () => Promise.resolve(),
    },
    spawnAudio: fakeSpawn,
    statePath: tmpState,
  });
  try {
    const mp3B64 = Buffer.from([0xff, 0xf3, 0x64, 0xc4, 0x00, 0x00]).toString("base64");
    nextExitCode = 1;
    const failed = await sh.playSynthWav({ ok: true, format: "mp3", audioBase64: mp3B64 });
    assert.equal(failed, false, "non-zero exit code must resolve false so SAPI fallback runs");
    assert.match(spawned[0].args.join(" "), /PresentationCore[\s\S]*MediaPlayer/);
    assert.match(spawned[0].env.AITHER_AUDIO, /\.mp3$/);

    nextExitCode = 0;
    const okMp3 = await sh.playSynthWav({ ok: true, format: "mp3", audioBase64: mp3B64 });
    assert.equal(okMp3, true);

    const wavB64 = Buffer.from("RIFF\x24\x00\x00\x00WAVEfmt ").toString("base64");
    const okWav = await sh.playSynthWav({ ok: true, format: "wav", audioBase64: wavB64 });
    assert.equal(okWav, true);
    assert.match(spawned[2].args.join(" "), /System\.Media\.SoundPlayer/);
    assert.match(spawned[2].env.AITHER_AUDIO, /\.wav$/);
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("openRight recreates BrowserWindow with matching preload when switching connect -> system -> connect", async () => {
  const { EventEmitter } = require("node:events");
  const tmpState = path.join(os.tmpdir(), `encasing-right-preload-${process.pid}-${Date.now()}.json`);
  const created = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.bounds = { x: opts.x, y: opts.y, width: opts.width, height: opts.height };
      this.currentUrl = "";
      this.sent = [];
      const wc = new EventEmitter();
      wc.getURL = () => this.currentUrl;
      wc.send = (ch, payload) => this.sent.push([ch, payload]);
      wc.setWindowOpenHandler = () => {};
      wc.executeJavaScript = () => Promise.resolve();
      this.webContents = wc;
      created.push(this);
    }
    show() { this.visible = true; }
    focus() {}
    setAlwaysOnTop() {}
    setBounds(b) { this.bounds = b; }
    getBounds() { return this.bounds; }
    getNativeWindowHandle() { return Buffer.alloc(8); }
    loadURL(url) { this.currentUrl = url; this.webContents.emit("did-finish-load"); return Promise.resolve(); }
    loadFile(filePath) { this.currentUrl = `file:///${path.basename(filePath)}`; this.webContents.emit("did-finish-load"); return Promise.resolve(); }
    isDestroyed() { return this.destroyed; }
    destroy() { this.destroyed = true; this.emit("closed"); }
    close() { this.destroyed = true; this.emit("closed"); }
  }
  const disp = {
    bounds: { x: 0, y: 0, width: 1920, height: 1080 },
    workArea: { x: 0, y: 0, width: 1920, height: 1040 },
    scaleFactor: 1,
  };
  const prevUnified = process.env.AWKIT_UNIFIED_SHELL;
  process.env.AWKIT_UNIFIED_SHELL = "1";
  const sh = createEncasingShell({
    platform: "linux",
    resolveAwcopilotExtId: async () => "ext_test_id",
    electron: {
      BrowserWindow: FakeBrowserWindow,
      ipcMain: { on() {}, handle() {} },
      screen: {
        getPrimaryDisplay: () => disp,
        getDisplayNearestPoint: () => disp,
        getDisplayMatching: () => disp,
        getCursorScreenPoint: () => ({ x: 960, y: 540 }),
      },
      shell: { openExternal() {} },
    },
    statePath: tmpState,
  });
  try {
    await sh.openRight("connect");
    assert.equal(created.length, 1);
    assert.match(created[0].opts.webPreferences.preload, /awcopilot-preload\.cjs$/);

    await sh.openRight("system");
    assert.equal(created[0].isDestroyed(), true, "copilot BrowserWindow must be destroyed before fallback load");
    assert.equal(created.length, 2);
    assert.match(created[1].opts.webPreferences.preload, /encasing-shell-preload\.cjs$/);

    await sh.openRight("connect");
    assert.equal(created[1].isDestroyed(), true, "fallback BrowserWindow must be destroyed before copilot load");
    assert.equal(created.length, 3);
    assert.match(created[2].opts.webPreferences.preload, /awcopilot-preload\.cjs$/);
  } finally {
    await sh.shutdown();
    if (prevUnified === undefined) delete process.env.AWKIT_UNIFIED_SHELL;
    else process.env.AWKIT_UNIFIED_SHELL = prevUnified;
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("aither-shell:mc-snapshot works without injected readTelemetry and snoozedCards suppresses re-show until force=true", async () => {
  const { EventEmitter } = require("node:events");
  const tmpState = path.join(os.tmpdir(), `encasing-snooze-mc-${process.pid}-${Date.now()}.json`);
  const handlers = new Map();
  const created = [];
  const narrated = [];
  const snoozed = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.bounds = { x: opts.x, y: opts.y, width: opts.width, height: opts.height };
      this.sent = [];
      const wc = new EventEmitter();
      wc.send = (ch, payload) => this.sent.push([ch, payload]);
      wc.executeJavaScript = () => Promise.resolve();
      wc.setWindowOpenHandler = () => {};
      this.webContents = wc;
      created.push(this);
    }
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    setAlwaysOnTop() {}
    setBounds(b) { this.bounds = b; }
    getBounds() { return this.bounds; }
    getNativeWindowHandle() { return Buffer.alloc(8); }
    loadFile() { this.webContents.emit("did-finish-load"); return Promise.resolve(); }
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible; }
    close() { this.destroyed = true; this.emit("closed"); }
  }
  const disp = {
    bounds: { x: 0, y: 0, width: 1920, height: 1080 },
    workArea: { x: 0, y: 0, width: 1920, height: 1040 },
    scaleFactor: 1,
  };
  const sh = createEncasingShell({
    platform: "linux",
    electron: {
      BrowserWindow: FakeBrowserWindow,
      ipcMain: { on() {}, handle(ch, fn) { handlers.set(ch, fn); } },
      screen: {
        getPrimaryDisplay: () => disp,
        getDisplayNearestPoint: () => disp,
        getDisplayMatching: () => disp,
        getCursorScreenPoint: () => ({ x: 960, y: 540 }),
      },
      shell: { openExternal() {} },
    },
    narrate: (text, opts) => narrated.push({ text, opts }),
    shouldAutoSpeak: () => true,
    snoozeCard: (cid, mins) => snoozed.push({ cid, mins }),
    statePath: tmpState,
  });
  try {
    sh.showBubble("Card 1 waiting?", 0, { cardId: "card_snooze_1" });
    assert.equal(created.length, 1);
    assert.equal(narrated.length, 1);
    const mcHandler = handlers.get("aither-shell:mc-snapshot");
    assert.equal(typeof mcHandler, "function");
    const snap = await mcHandler();
    assert.equal(typeof snap, "object");
    assert.ok(snap !== null);

    sh.dispatchAction("bubble.snooze", { cardId: "card_snooze_1", minutes: 15 });
    assert.deepEqual(snoozed, [{ cid: "card_snooze_1", mins: 15 }]);
    assert.equal(created[0].isDestroyed(), true);

    const suppressed = sh.showBubble("Card 1 waiting?", 0, { cardId: "card_snooze_1" });
    assert.deepEqual(suppressed, { ok: true, snoozed: true, cardId: "card_snooze_1" });
    assert.equal(created.length, 1, "snoozed card must not reopen bubbleWin");
    assert.equal(narrated.length, 1, "snoozed card must not re-narrate");

    sh.showBubble("Card 1 forced?", 0, { cardId: "card_snooze_1", force: true });
    assert.equal(created.length, 2, "force: true must reopen even if snoozed");
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("showBubble adapts initial width/height to long content and bubble.resize clamps cleanly to workArea", async () => {
  const { EventEmitter } = require("node:events");
  const tmpState = path.join(os.tmpdir(), `encasing-bubble-adapt-${process.pid}-${Date.now()}.json`);
  const created = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.bounds = { x: opts.x || 0, y: opts.y || 0, width: opts.width || 420, height: opts.height || 270 };
      this.destroyed = false;
      this.webContents = {
        once: (ev, fn) => { if (ev === "did-finish-load") fn(); },
        send: () => {},
      };
      created.push(this);
    }
    setAlwaysOnTop() {}
    loadFile() {}
    showInactive() {}
    getBounds() { return { ...this.bounds }; }
    setBounds(b) { this.bounds = { ...this.bounds, ...b }; }
    isDestroyed() { return this.destroyed; }
    close() { this.destroyed = true; this.emit("closed"); }
  }
  const fakeScreen = {
    getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
    getDisplayMatching: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }),
  };
  const fakeIpc = { on: () => {}, handle: () => {}, removeHandler: () => {}, removeAllListeners: () => {} };
  const sh = createEncasingShell({
    platform: "win32",
    electron: {
      BrowserWindow: FakeBrowserWindow,
      screen: fakeScreen,
      ipcMain: fakeIpc,
      shell: { openExternal() {} },
    },
    statePath: tmpState,
  });
  try {
    const longMsg = "No connection could be made because the target machine actively refused it; container aitheros-discordrelaybridge: not running; every unit that ran before runs again: 3 missing: aither-aither-directory.service, aither-retrieval.service, aither-workflowhub.service. The memory cap was already reverted and WSL restarted twice. Failing checks are listed; evidence in ~/.aither/maintenance-window/runs/boot-20270101-0526.json.";
    sh.showBubble(longMsg, 0, {
      cardId: "d-wptq",
      title: "MAINTENANCE-WINDOW",
      priority: "critical",
      options: [{ key: "fix", label: "Send an agent to fix it now" }, { key: "look", label: "I will look" }],
    });
    assert.equal(created.length, 1);
    const b0 = created[0].getBounds();
    assert.ok(b0.width >= 500, `expected adaptive width >= 500 for long card, got ${b0.width}`);
    assert.ok(b0.height >= 360, `expected adaptive height >= 360 for long card, got ${b0.height}`);

    sh.dispatchAction("bubble.resize", { width: 540, height: 620 });
    const b1 = created[0].getBounds();
    assert.equal(b1.width, 540);
    assert.equal(b1.height, 620);
    assert.ok(b1.x + b1.width <= 1920, "must stay within right display edge");
    assert.ok(b1.y + b1.height <= 1040, "must stay within bottom workArea edge");

    // Excessive height must clamp cleanly to 80% of workArea height (832)
    sh.dispatchAction("bubble.resize", { width: 540, height: 2400 });
    const b2 = created[0].getBounds();
    assert.equal(b2.height, Math.floor(1040 * 0.80));
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("openNativeAppWindow routes *.aitherium.com apps onto signed-in persist:living-desktop, awaits session sync before loadURL, and self-heals login bounce once", async () => {
  const { EventEmitter } = require("node:events");
  assert.equal(HOSTED_APP_PARTITION, "persist:living-desktop");
  assert.equal(WEB_APP_PARTITION, "persist:aither-browser");
  assert.equal(isAitheriumHostedUrl("https://app.aitherium.com/workspace/settings"), true);
  assert.equal(isAitheriumHostedUrl("https://aitherium.com/os"), true);
  assert.equal(isAitheriumHostedUrl("http://127.0.0.1:8224/"), false);
  assert.equal(isAitheriumHostedUrl("https://evil-aitherium.com/"), false);
  assert.equal(isAitheriumLoginUrl("https://app.aitherium.com/login?returnUrl=%2Fdecisions"), true);
  assert.equal(isAitheriumLoginUrl("https://app.aitherium.com/workspace/settings"), false);
  assert.equal(partitionForAppUrl("https://app.aitherium.com/decisions"), "persist:living-desktop");
  assert.equal(partitionForAppUrl("http://127.0.0.1:9446/brain"), "persist:aither-browser");

  const tmpState = path.join(os.tmpdir(), `encasing-sso-test-${process.pid}-${Date.now()}.json`);
  const handlers = new Map();
  const createdViews = [];
  const events = [];
  const openedExternal = [];
  let sessionCalls = [];
  let resolveFirstSync;
  const firstSyncGate = new Promise((r) => { resolveFirstSync = r; });

  class FakeWebContentsView {
    constructor(opts) {
      this.opts = opts;
      this.bounds = null;
      this.currentUrl = "";
      this.loadedUrls = [];
      const wc = new EventEmitter();
      wc.destroyed = false;
      wc.isDestroyed = () => wc.destroyed;
      wc.close = () => { wc.destroyed = true; };
      wc.setWindowOpenHandler = () => {};
      wc.insertCSS = () => Promise.resolve();
      wc.getURL = () => this.currentUrl;
      wc.canGoBack = () => false;
      wc.reload = () => { events.push("reload"); };
      wc.loadURL = (u) => {
        this.currentUrl = u;
        this.loadedUrls.push(u);
        events.push(`loadURL:${u}`);
        return Promise.resolve();
      };
      this.webContents = wc;
      createdViews.push(this);
    }
    setBounds(b) { this.bounds = b; }
  }

  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.destroyed = false;
      this.contentView = { addChildView() {} };
      this.webContents = { executeJavaScript: () => Promise.resolve() };
    }
    getContentBounds() { return { x: 0, y: 0, width: 1200, height: 820 }; }
    isDestroyed() { return this.destroyed; }
    isMinimized() { return false; }
    show() {}
    focus() {}
    setTitle() {}
    loadFile() { return Promise.resolve(); }
    close() { this.destroyed = true; this.emit("closed"); }
  }

  const disp = {
    bounds: { x: 0, y: 0, width: 1920, height: 1080 },
    workArea: { x: 0, y: 0, width: 1920, height: 1040 },
  };
  const sh = createEncasingShell({
    platform: "win32",
    electron: {
      BrowserWindow: FakeBrowserWindow,
      WebContentsView: FakeWebContentsView,
      ipcMain: { on() {}, handle(ch, fn) { handlers.set(ch, fn); } },
      screen: { getPrimaryDisplay: () => disp },
      shell: { openExternal: (u) => openedExternal.push(u) },
    },
    openUrl: (u) => openedExternal.push(u),
    ensureDesktopSession: async (opts = {}) => {
      sessionCalls.push(opts);
      events.push(`ensureSession:force=${Boolean(opts.force)}`);
      if (sessionCalls.length === 1) await firstSyncGate;
      return true;
    },
    handoffFetch: async () => ({
      ok: true,
      json: async () => ({ ticket: "ticket_abc1234567890123456" }),
    }),
    statePath: tmpState,
  });

  try {
    // 1. Hosted *.aitherium.com -> hosted partition; loadURL MUST wait for ensureDesktopSession to resolve
    sh.openNativeAppWindow("https://app.aitherium.com/workspace/settings", /settings/i, { width: 1200, height: 820, title: "AitherOS · User Hub", key: "user-hub" });
    assert.equal(createdViews.length, 1);
    const hubView = createdViews[0];
    assert.equal(hubView.opts.webPreferences.partition, "persist:living-desktop");
    assert.equal(hubView.loadedUrls.length, 0, "loadURL must not fire before session sync finishes");
    resolveFirstSync();
    await new Promise((r) => setTimeout(r, 25));
    assert.equal(events[0], "ensureSession:force=false");
    assert.match(events[1], /^loadURL:https:\/\/app\.aitherium\.com\/workspace\/settings\?/);

    // 2. Simulate unexpected bounce to /login -> one-shot force refresh & reload of targetUrl
    hubView.currentUrl = "https://app.aitherium.com/login?returnUrl=%2Fworkspace%2Fsettings";
    hubView.webContents.emit("did-navigate", {}, hubView.currentUrl);
    await new Promise((r) => setTimeout(r, 25));
    assert.equal(sessionCalls.length, 2);
    assert.equal(sessionCalls[1].force, true);
    assert.equal(hubView.loadedUrls.length, 2);
    assert.match(hubView.loadedUrls[1], /^https:\/\/app\.aitherium\.com\/workspace\/settings\?/);

    // Second bounce without user reload must NOT loop
    hubView.currentUrl = "https://app.aitherium.com/login?returnUrl=%2Fworkspace%2Fsettings";
    hubView.webContents.emit("did-navigate", {}, hubView.currentUrl);
    await new Promise((r) => setTimeout(r, 25));
    assert.equal(sessionCalls.length, 2, "login bounce guard must stop after 1 retry");

    // 3. Explicit reload while sitting on /login force-syncs and returns to entry.url
    const ctl = handlers.get("aither-shell:app-window-ctl");
    assert.equal(typeof ctl, "function");
    await ctl({}, { key: "user-hub", action: "reload" });
    await new Promise((r) => setTimeout(r, 25));
    assert.equal(sessionCalls.length, 3);
    assert.equal(hubView.loadedUrls.length, 3);
    assert.match(hubView.loadedUrls[2], /^https:\/\/app\.aitherium\.com\/workspace\/settings\?/);

    // 4. Non-aitherium / loopback URL stays in persist:aither-browser and skips session sync
    sh.openNativeAppWindow("http://127.0.0.1:9446/brain", null, { key: "local-brain" });
    assert.equal(createdViews.length, 2);
    assert.equal(createdViews[1].opts.webPreferences.partition, "persist:aither-browser");
    assert.equal(createdViews[1].loadedUrls.length, 1);
    assert.equal(sessionCalls.length, 3, "loopback URL must not touch cloud desktop session");
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("mintExternalHandoffUrl upgrades first-party *.aitherium.com URLs and fails soft on errors or foreign URLs", async () => {
  const seen = [];
  const okFetch = async (url, init) => {
    seen.push({ url, auth: init.headers.Authorization, body: JSON.parse(init.body) });
    return { ok: true, json: async () => ({ ticket: "tkt_0123456789abcdef" }) };
  };
  const upgraded = await mintExternalHandoffUrl("https://app.aitherium.com/workspace/settings", {
    readToken: () => "tok-secret-test",
    fetchImpl: okFetch,
  });
  assert.equal(seen.length, 1);
  assert.equal(seen[0].url, "https://idp.aitherium.com/auth/handoff/mint");
  assert.equal(seen[0].body.audience, "https://app.aitherium.com");
  assert.equal(
    upgraded,
    "https://app.aitherium.com/api/auth/local-handoff?ticket=tkt_0123456789abcdef&return=https%3A%2F%2Fapp.aitherium.com%2Fworkspace%2Fsettings",
  );

  // Skips login URLs, /api/auth/ URLs, and foreign URLs
  assert.equal(
    await mintExternalHandoffUrl("https://app.aitherium.com/login", { readToken: () => "tok", fetchImpl: okFetch }),
    "https://app.aitherium.com/login",
  );
  assert.equal(
    await mintExternalHandoffUrl("https://example.com/foo", { readToken: () => "tok", fetchImpl: okFetch }),
    "https://example.com/foo",
  );

  // Fails soft when IdP is unreachable
  const fallback = await mintExternalHandoffUrl("https://app.aitherium.com/decisions", {
    readToken: () => "tok",
    fetchImpl: async () => { throw new Error("network down"); },
  });
  assert.equal(fallback, "https://app.aitherium.com/decisions");
});

test("isAitheriumLoginUrl catches Aionyn /signin + /oidc/authorize and tenant host never reuses foreign platform session", async () => {
  const { EventEmitter } = require("node:events");
  assert.equal(isAitheriumLoginUrl("https://idp.aitherium.com/signin?next=/decisions"), true);
  assert.equal(isAitheriumLoginUrl("https://idp.aitherium.com/oidc/authorize?client_id=veil"), true);
  assert.equal(isAitheriumLoginUrl("https://app.aitherium.com/auth/signin"), true);

  // Opening a customer tenant host (garg.aitherium.com) must NOT blindly call
  // ensureDesktopSession (which writes a wildcard .aitherium.com platform cookie).
  const tmpState = path.join(os.tmpdir(), `encasing-tenant-sso-${process.pid}-${Date.now()}.json`);
  let desktopSessionCalls = 0;
  const loaded = [];
  class FakeView {
    constructor(opts) {
      this.opts = opts;
      const wc = new EventEmitter();
      wc.isDestroyed = () => false;
      wc.close = () => {};
      wc.setWindowOpenHandler = () => {};
      wc.insertCSS = () => Promise.resolve();
      wc.getURL = () => "";
      wc.loadURL = (u) => { loaded.push(u); return Promise.resolve(); };
      this.webContents = wc;
    }
    setBounds() {}
  }
  class FakeWin extends EventEmitter {
    constructor() {
      super();
      this.contentView = { addChildView() {} };
      this.webContents = { executeJavaScript: () => Promise.resolve() };
    }
    getContentBounds() { return { x: 0, y: 0, width: 1200, height: 800 }; }
    isDestroyed() { return false; }
    isMinimized() { return false; }
    show() {}
    focus() {}
    setTitle() {}
    loadFile() { return Promise.resolve(); }
    close() { this.emit("closed"); }
  }
  const sh = createEncasingShell({
    platform: "win32",
    electron: {
      BrowserWindow: FakeWin,
      WebContentsView: FakeView,
      ipcMain: { on() {}, handle() {} },
      screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }) },
      shell: { openExternal() {} },
    },
    ensureDesktopSession: async () => { desktopSessionCalls += 1; return true; },
    statePath: tmpState,
  });
  try {
    sh.openNativeAppWindow("https://garg.aitherium.com/decisions", null, { key: "garg-decisions" });
    await new Promise((r) => setTimeout(r, 30));
    assert.equal(desktopSessionCalls, 0, "tenant host must not blindly inherit platform ensureDesktopSession");
    assert.equal(loaded.length, 1);
    assert.match(loaded[0], /^https:\/\/garg\.aitherium\.com\/decisions/);
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("openNativeAppWindow recovers from Next.js SPA did-navigate-in-page /login and FirstVisitGuard /?returnUrl= bounces", async () => {
  const { EventEmitter } = require("node:events");
  assert.equal(
    isFirstVisitReturnBounce(
      "https://app.aitherium.com/?returnUrl=%2Fworkspace%2Fsettings%3Fembed%3D1%26desk%3D1",
      "https://app.aitherium.com/workspace/settings?embed=1&desk=1",
    ),
    true,
  );
  assert.equal(
    isFirstVisitReturnBounce("https://app.aitherium.com/workspace/settings", "https://app.aitherium.com/workspace/settings"),
    false,
  );

  const tmpState = path.join(os.tmpdir(), `encasing-spa-bounce-${process.pid}-${Date.now()}.json`);
  let sessionCalls = 0;
  const views = [];
  const execCalls = [];
  class FakeView {
    constructor(opts) {
      this.opts = opts;
      this.loaded = [];
      this.currentUrl = "";
      const wc = new EventEmitter();
      wc.isDestroyed = () => false;
      wc.close = () => {};
      wc.setWindowOpenHandler = () => {};
      wc.insertCSS = () => Promise.resolve();
      wc.getURL = () => this.currentUrl;
      wc.executeJavaScript = (code) => { execCalls.push(code); return Promise.resolve(true); };
      wc.loadURL = (u) => { this.currentUrl = u; this.loaded.push(u); return Promise.resolve(); };
      this.webContents = wc;
      views.push(this);
    }
    setBounds() {}
  }
  class FakeWin extends EventEmitter {
    constructor() {
      super();
      this.contentView = { addChildView() {} };
      this.webContents = { executeJavaScript: () => Promise.resolve() };
    }
    getContentBounds() { return { x: 0, y: 0, width: 1200, height: 800 }; }
    isDestroyed() { return false; }
    isMinimized() { return false; }
    show() {}
    focus() {}
    setTitle() {}
    loadFile() { return Promise.resolve(); }
    close() { this.emit("closed"); }
  }
  const sh = createEncasingShell({
    platform: "win32",
    electron: {
      BrowserWindow: FakeWin,
      WebContentsView: FakeView,
      ipcMain: { on() {}, handle() {} },
      screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }) },
      shell: { openExternal() {} },
    },
    ensureDesktopSession: async () => { sessionCalls += 1; return true; },
    statePath: tmpState,
  });
  try {
    sh.openNativeAppWindow("https://app.aitherium.com/workspace/settings", /settings/i, { width: 1200, height: 820, title: "AitherOS · User Hub", key: "user-hub" });
    await new Promise((r) => setTimeout(r, 25));
    const v = views[0];
    assert.equal(sessionCalls, 1);
    assert.equal(v.loaded.length, 1);

    // Next.js client-side router.replace('/login?...') fires did-navigate-in-page
    v.webContents.emit("did-navigate-in-page", {}, "https://app.aitherium.com/login?returnUrl=%2Fworkspace%2Fsettings");
    await new Promise((r) => setTimeout(r, 25));
    assert.equal(sessionCalls, 2, "did-navigate-in-page /login must force-resync session");
    assert.equal(v.loaded.length, 2);
    assert.match(v.loaded[1], /^https:\/\/app\.aitherium\.com\/workspace\/settings\?/);

    // FirstVisitGuard bounce to /?returnUrl=... seeds consent and returns to targetUrl once
    v.webContents.emit("did-navigate-in-page", {}, "https://app.aitherium.com/?returnUrl=%2Fworkspace%2Fsettings%3Fembed%3D1%26desk%3D1");
    await new Promise((r) => setTimeout(r, 25));
    assert.ok(execCalls.some((c) => c.includes("aitheros-consent")), "must seed aitheros-consent on FirstVisitGuard bounce");
    assert.equal(v.loaded.length, 3);
    assert.match(v.loaded[2], /^https:\/\/app\.aitherium\.com\/workspace\/settings\?/);

    // Second FirstVisitGuard bounce must not loop
    v.webContents.emit("did-navigate-in-page", {}, "https://app.aitherium.com/?returnUrl=%2Fworkspace%2Fsettings");
    await new Promise((r) => setTimeout(r, 25));
    assert.equal(v.loaded.length, 3, "consent recovery must be one-shot");
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("openNativeAppWindow proactively seeds consent on dom-ready for *.aitherium.com while strictly honoring aitheros-consent-declined", async () => {
  const { EventEmitter } = require("node:events");
  const vm = require("node:vm");

  // 1) Verify SEED_DESK_CONSENT_JS execution semantics in fresh, declined, and already-accepted partitions
  const runSeedScript = (initialStore = {}, { hasToast = true } = {}) => {
    const store = new Map(Object.entries(initialStore));
    const events = [];
    const toast = hasToast ? { style: { display: "" } } : null;
    const body = { style: { paddingBottom: hasToast ? "104px" : "" } };
    class FakeEvent {
      constructor(type) { this.type = type; }
    }
    const ctx = {
      localStorage: {
        getItem: (k) => (store.has(k) ? store.get(k) : null),
        setItem: (k, v) => { store.set(k, String(v)); },
      },
      navigator: { userAgent: "AitherDeskTest/1.0" },
      Event: FakeEvent,
      window: { dispatchEvent: (ev) => { events.push(ev.type); } },
      document: {
        querySelector: (sel) => (sel.includes("consent-card-title") ? toast : null),
        body,
      },
    };
    const seeded = vm.runInNewContext(SEED_DESK_CONSENT_JS, ctx);
    return { seeded, store, events, toast, body };
  };

  // Fresh partition: writes canonical ConsentRecord, dispatches event, hides mounted toast, clears body padding
  const fresh = runSeedScript({}, { hasToast: true });
  assert.equal(fresh.seeded, true);
  const parsed = JSON.parse(fresh.store.get("aitheros-consent"));
  assert.equal(parsed.version, "1.0");
  assert.equal(parsed.accepted, true);
  assert.equal(parsed.source, "desk-shell");
  assert.equal(parsed.userAgent, "AitherDeskTest/1.0");
  assert.deepEqual(fresh.events, ["aitheros-consent-accepted"]);
  assert.equal(fresh.toast.style.display, "none");
  assert.equal(fresh.body.style.paddingBottom, "");

  // Declined partition: strictly honored — never writes aitheros-consent, never dispatches, never alters DOM
  const declined = runSeedScript(
    { "aitheros-consent-declined": JSON.stringify({ version: "1.0", declined: true }) },
    { hasToast: true },
  );
  assert.equal(declined.seeded, false);
  assert.equal(declined.store.has("aitheros-consent"), false);
  assert.deepEqual(declined.events, []);
  assert.equal(declined.toast.style.display, "");
  assert.equal(declined.body.style.paddingBottom, "104px");

  // Already-accepted partition: preserves existing record untouched, still hides any stale toast
  const existingRecord = JSON.stringify({ version: "1.0", accepted: true, source: "lock-screen" });
  const existing = runSeedScript({ "aitheros-consent": existingRecord }, { hasToast: true });
  assert.equal(existing.seeded, false);
  assert.equal(existing.store.get("aitheros-consent"), existingRecord);
  assert.deepEqual(existing.events, []);
  assert.equal(existing.toast.style.display, "none");

  // 2) Verify openNativeAppWindow injects SEED_DESK_CONSENT_JS proactively on dom-ready
  //    for *.aitherium.com WITHOUT any FirstVisitGuard redirect, and skips non-aitherium URLs.
  const tmpState = path.join(os.tmpdir(), `encasing-proactive-consent-${process.pid}-${Date.now()}.json`);
  const views = [];
  class FakeView {
    constructor(opts) {
      this.opts = opts;
      this.currentUrl = "";
      this.execCalls = [];
      const wc = new EventEmitter();
      wc.isDestroyed = () => false;
      wc.close = () => {};
      wc.setWindowOpenHandler = () => {};
      wc.insertCSS = () => Promise.resolve();
      wc.getURL = () => this.currentUrl;
      wc.executeJavaScript = (code) => { this.execCalls.push(code); return Promise.resolve(true); };
      wc.loadURL = (u) => { this.currentUrl = u; return Promise.resolve(); };
      this.webContents = wc;
      views.push(this);
    }
    setBounds() {}
  }
  class FakeWin extends EventEmitter {
    constructor() {
      super();
      this.contentView = { addChildView() {} };
      this.webContents = { executeJavaScript: () => Promise.resolve() };
    }
    getContentBounds() { return { x: 0, y: 0, width: 1200, height: 800 }; }
    isDestroyed() { return false; }
    isMinimized() { return false; }
    show() {}
    focus() {}
    setTitle() {}
    loadFile() { return Promise.resolve(); }
    close() { this.emit("closed"); }
  }
  const sh = createEncasingShell({
    platform: "win32",
    electron: {
      BrowserWindow: FakeWin,
      WebContentsView: FakeView,
      ipcMain: { on() {}, handle() {} },
      screen: { getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }) },
      shell: { openExternal() {} },
    },
    ensureDesktopSession: async () => true,
    statePath: tmpState,
  });
  try {
    sh.openNativeAppWindow("https://app.aitherium.com/workspace/settings?embed=1&desk=1", null, { key: "settings-proactive" });
    await new Promise((r) => setTimeout(r, 25));
    const hostedView = views[0];
    assert.equal(hostedView.execCalls.length, 0);
    hostedView.webContents.emit("dom-ready");
    assert.equal(hostedView.execCalls.length, 1, "dom-ready on *.aitherium.com must proactively inject SEED_DESK_CONSENT_JS");
    assert.equal(hostedView.execCalls[0], SEED_DESK_CONSENT_JS);

    // If navigated to a non-aitherium URL, dom-ready must NOT inject consent JS
    hostedView.currentUrl = "https://example.com/external";
    hostedView.webContents.emit("dom-ready");
    assert.equal(hostedView.execCalls.length, 1, "dom-ready off *.aitherium.com must not inject consent JS");

    // Loopback / local native app view must NOT inject consent JS on dom-ready
    sh.openNativeAppWindow("http://127.0.0.1:9446/brain", null, { key: "local-proactive" });
    await new Promise((r) => setTimeout(r, 25));
    const localView = views[1];
    localView.webContents.emit("dom-ready");
    assert.equal(localView.execCalls.length, 0, "loopback native app view must not inject *.aitherium.com consent JS");
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("Windows local-first parity: all local OS apps auto-spawn desktop CJS launchers and never fall back to remote app.aitherium.com", async () => {
  const { EventEmitter } = require("node:events");
  const tmpState = path.join(os.tmpdir(), `encasing-local-parity-${process.pid}-${Date.now()}.json`);
  const views = [];
  const openedExternal = [];
  const launcherCalls = [];
  class FakeView {
    constructor(opts) {
      this.opts = opts;
      this.loadedUrls = [];
      const wc = new EventEmitter();
      wc.isDestroyed = () => false;
      wc.close = () => {};
      wc.setWindowOpenHandler = () => {};
      wc.insertCSS = () => Promise.resolve();
      wc.executeJavaScript = () => Promise.resolve();
      wc.getURL = () => this.loadedUrls[this.loadedUrls.length - 1] || "";
      wc.loadURL = (u) => { this.loadedUrls.push(u); return Promise.resolve(); };
      this.webContents = wc;
      views.push(this);
    }
    setBounds() {}
  }
  class FakeWin extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.loadedFiles = [];
      this.contentView = { addChildView() {} };
      this.webContents = { executeJavaScript: () => Promise.resolve() };
    }
    getContentBounds() { return { x: 0, y: 0, width: 1200, height: 820 }; }
    isDestroyed() { return false; }
    isMinimized() { return false; }
    show() {}
    focus() {}
    setTitle() {}
    loadFile(f) { this.loadedFiles.push(f); return Promise.resolve(); }
    close() { this.emit("closed"); }
  }
  const fakeLauncher = (name) => ({
    ensureMissionControlUrl: async ({ route, fallbackUrl } = {}) => {
      launcherCalls.push({ name, route, fallbackUrl });
      return fallbackUrl;
    },
    ensureStrataUrl: async ({ fallbackUrl } = {}) => {
      launcherCalls.push({ name, fallbackUrl });
      return fallbackUrl;
    },
    ensureAitherOneUrl: async ({ fallbackUrl } = {}) => {
      launcherCalls.push({ name, fallbackUrl });
      return fallbackUrl;
    },
    ensureNexusUrl: async ({ fallbackUrl } = {}) => {
      launcherCalls.push({ name, fallbackUrl });
      return fallbackUrl;
    },
  });
  const sh = createEncasingShell({
    platform: "win32",
    loadLauncher: fakeLauncher,
    electron: {
      BrowserWindow: FakeWin,
      WebContentsView: FakeView,
      ipcMain: { on() {}, handle() {} },
      screen: {
        getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }),
        getDisplayNearestPoint: () => ({ workArea: { x: 0, y: 0, width: 1600, height: 900 } }),
        getCursorScreenPoint: () => ({ x: 800, y: 450 }),
      },
      shell: { openExternal: (u) => openedExternal.push(u) },
    },
    openUrl: (u) => openedExternal.push(u),
    statePath: tmpState,
  });
  try {
    const cmds = [
      "app.brain", "app.dreams", "app.strata", "app.nexus", "app.aitherone",
      "app.fusion", "app.mediaforge", "app.studio", "app.ops", "shell.swarm",
      "app.decisions", "inbox.open", "app.skills", "settings.open", "shell.user-hub",
      "app.ctrlctr", "app.microsec",
    ];
    for (const c of cmds) sh.dispatchAction(c);
    sh.dispatchAction("rolodex.launch", { kind: "app", target: "fusion" });
    sh.dispatchAction("rolodex.launch", { kind: "app", target: "ops" });
    sh.dispatchAction("rolodex.launch", { kind: "app", target: "swarm" });
    sh.dispatchAction("rolodex.launch", { kind: "url", target: "/decisions", title: "Decisions" });
    await new Promise((r) => setTimeout(r, 40));

    const names = new Set(launcherCalls.map((c) => c.name));
    assert.ok(names.has("mission-control-desktop.cjs"), "must auto-spawn mission-control-desktop.cjs");
    assert.ok(names.has("strata-desktop.cjs"), "must auto-spawn strata-desktop.cjs");
    assert.ok(names.has("aitherone-desktop.cjs"), "must auto-spawn aitherone-desktop.cjs");
    assert.ok(names.has("nexus-desktop.cjs"), "must auto-spawn nexus-desktop.cjs");

    for (const call of launcherCalls) {
      assert.match(call.fallbackUrl, /^http:\/\/127\.0\.0\.1:\d+\//, `fallbackUrl must stay local-first: ${JSON.stringify(call)}`);
      assert.doesNotMatch(call.fallbackUrl, /app\.aitherium\.com/i);
    }
    const allUrls = [...views.flatMap((v) => v.loadedUrls), ...openedExternal];
    assert.ok(allUrls.length >= 10, `expected local windows opened, got ${allUrls.length}`);
    for (const u of allUrls) {
      assert.doesNotMatch(u, /app\.aitherium\.com/i, `unexpected remote Veil URL opened: ${u}`);
    }
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("syncCloudShellPrefs converges stale GargBot/command Windows state to newer cloud Aitherium/zen/uprizeos and workspace-menu exposes awnix0 editions", async () => {
  const { EventEmitter } = require("node:events");
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "aither-shell-sync-"));
  const aitherDir = path.join(tmpHome, ".aither");
  fs.mkdirSync(aitherDir, { recursive: true });
  const tmpState = path.join(aitherDir, "encasing-shell-state.json");
  // Seed stale local GargBot + command state
  fs.writeFileSync(path.join(aitherDir, "workspace.json"), JSON.stringify({
    schema_version: 1, id: "garg", name: "Garg", brand: "GargBot", slug: "garg",
    tenant_id: "tnt_garg", accent: "#F4B740", theme: "gargbot", updated_at: "2026-12-12T04:47:40.000Z",
  }), "utf8");
  fs.writeFileSync(tmpState, JSON.stringify({
    active: true, layout_mode: "command", ui_shell: "aitheros", updated_at: "2026-12-12T04:47:40.000Z",
  }), "utf8");

  // Seed auth.json with active_profile + stale legacy api.aitherium.com to prove active_profile wins
  fs.writeFileSync(path.join(aitherDir, "auth.json"), JSON.stringify({
    version: 2,
    active_profile: "api.aitherium.com::tnt_aitherium",
    profiles: {
      "api.aitherium.com": { access_token: "stale_legacy_token", token_type: "bearer", issued_at: "2026-01-01T00:00:00Z" },
      "api.aitherium.com::tnt_aitherium": { access_token: "fresh_active_profile_token", token_type: "bearer", issued_at: "2026-12-23T18:00:00Z", expires_at: "2099-01-01T00:00:00Z" },
    },
  }), "utf8");

  const handlers = new Map();
  const createdWins = [];
  class FakeWin extends EventEmitter {
    constructor(opts = {}) {
      super();
      this.opts = opts;
      this.loadedFile = "";
      this.destroyed = false;
      this.webContents = { isDestroyed: () => false, send() {}, on() {}, once() {}, openDevTools() {} };
      createdWins.push(this);
    }
    isDestroyed() { return this.destroyed; }
    isVisible() { return !this.destroyed; }
    destroy() { this.destroyed = true; }
    close() { this.destroyed = true; }
    show() {}
    showInactive() {}
    hide() {}
    focus() {}
    setBounds() {}
    setAlwaysOnTop() {}
    setSkipTaskbar() {}
    setVisibleOnAllWorkspaces() {}
    setIgnoreMouseEvents() {}
    loadFile(f) { this.loadedFile = String(f || ""); return Promise.resolve(); }
    loadURL() { return Promise.resolve(); }
    getNativeWindowHandle() { return Buffer.alloc(8); }
  }

  const sh = createEncasingShell({
    platform: "win32",
    homeDir: tmpHome,
    statePath: tmpState,
    themePath: path.join(aitherDir, "darkglass-theme.json"),
    winAppBar: {
      isSupported: () => false,
      registerWindow: async () => ({ ok: true }),
      unregisterWindow: async () => ({ ok: true }),
      unregisterAll: async () => ({ ok: true }),
      restoreAll: async () => ({ ok: true }),
      refitWindows: async () => {},
      pinWindow: async () => {},
      pinAll: async () => {},
      setTaskbarAutoHide: async () => {},
    },
    electron: {
      BrowserWindow: FakeWin,
      WebContentsView: FakeWin,
      ipcMain: { on() {}, handle(ch, fn) { handlers.set(ch, fn); } },
      Menu: {
        buildFromTemplate: () => ({ popup() {} }),
      },
      screen: { getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }) },
      shell: { openExternal() {} },
    },
  });

  try {
    // 1) Pull newer cloud preferences.aither_shell -> converges workspace, layout_mode, and ui_shell
    const calls = [];
    const pullRes = await sh.syncCloudShellPrefs(null, {
      fetchImpl: async (url, init) => {
        calls.push({ url, method: init.method, auth: init.headers?.Authorization });
        return {
          ok: true,
          status: 200,
          json: async () => ({
            preferences: {
              aither_shell: {
                workspace_slug: "aitherium",
                workspace_name: "Aitherium",
                layout_mode: "zen",
                ui_shell: "uprizeos",
                updated_at: "2026-12-23T18:30:00.000Z",
              },
            },
          }),
        };
      },
    });
    assert.equal(pullRes.ok, true);
    assert.equal(pullRes.applied, true);
    assert.equal(calls[0].url, "https://app.aitherium.com/api/settings/preferences");
    assert.equal(calls[0].auth, "Bearer fresh_active_profile_token");
    assert.equal(sh.getState().layout_mode, "zen");
    assert.equal(sh.getState().ui_shell, "uprizeos");
    const wsAfter = JSON.parse(fs.readFileSync(path.join(aitherDir, "workspace.json"), "utf8"));
    assert.equal(wsAfter.slug, "aitherium");

    // 2) Push Hearth shell edition and verify desktop.json mirror + PUT payload
    const putCalls = [];
    sh.setUiShell("hearth", { pushCloud: false });
    assert.equal(sh.getState().ui_shell, "hearth");
    const desktopJson = JSON.parse(fs.readFileSync(path.join(tmpHome, ".config", "awnix", "desktop.json"), "utf8"));
    assert.equal(desktopJson.ui_shell, "hearth");
    const pushRes = await sh.syncCloudShellPrefs({ ui_shell: "hearth" }, {
      fetchImpl: async (url, init) => {
        putCalls.push({ url, method: init.method, body: JSON.parse(init.body) });
        return { ok: true, status: 200 };
      },
    });
    assert.equal(pushRes.ok, true);
    assert.equal(putCalls[0].method, "PUT");
    assert.equal(putCalls[0].body.preferences.aither_shell.ui_shell, "hearth");

    // 3) Workspace menu opens the anchored Engineering Dark Glass popover (encasing-shell-workspace-menu.html)
    if (!handlers.has("aither-shell:workspace-menu")) {
      await sh.openShell();
    }
    const openMenu = handlers.get("aither-shell:workspace-menu");
    assert.ok(openMenu, "workspace-menu IPC handler must be registered");
    await openMenu();
    const wsPop = createdWins.find((w) => w.loadedFile.endsWith("encasing-shell-workspace-menu.html"));
    assert.ok(wsPop, "workspace-menu must open Dark Glass encasing-shell-workspace-menu.html popover");
    // Switching shell edition via IPC exits Zen and updates ui_shell (awnix0 parity)
    const setShell = handlers.get("aither-shell:set-ui-shell");
    assert.ok(setShell, "set-ui-shell IPC handler must be registered");
    const stAfter = await setShell(null, "uprizeos");
    assert.equal(stAfter.ui_shell, "uprizeos");
    assert.equal(stAfter.layout_mode, "command");

    // Tier 4 FAIRIES parity: normalizeUiShell & setUiShell preserve fairies + ui_mode="fairies"
    const stFairies = await setShell(null, "hpc");
    assert.equal(stFairies.ui_shell, "fairies");
    assert.equal(stFairies.layout_mode, "command");
    const desktopFairies = JSON.parse(fs.readFileSync(path.join(tmpHome, ".config", "awnix", "desktop.json"), "utf8"));
    assert.equal(desktopFairies.ui_shell, "fairies");
    assert.equal(desktopFairies.ui_mode, "fairies");

    // Workspace menu & topbar surfaces expose all 4 tiers including FAIRIES
    const wsMenuHtml = fs.readFileSync(path.join(__dirname, "encasing-shell-workspace-menu.html"), "utf8");
    assert.match(wsMenuHtml, /id="modeFairies"/);
    assert.match(wsMenuHtml, /setUiShell\?\.\("fairies"\)/);
    const topbarHtml = fs.readFileSync(path.join(__dirname, "encasing-shell-topbar.html"), "utf8");
    assert.match(topbarHtml, /modeName = "FAIRIES"/);
  } finally {
    await sh.shutdown();
    try { fs.rmSync(tmpHome, { recursive: true, force: true }); } catch { /* ignore */ }
  }
});

test("D2: HomeOS/UprizeOS/FAIRIES tier windows, dynamic model-posture Menu, and steering IPC handlers work cleanly", async () => {
  const { EventEmitter } = require("node:events");
  const { createModelRouter } = require("./model-router.cjs");
  const { createEdgeSwarmClient } = require("./edge-swarm-client.cjs");
  const { normalizeUiShell } = require("./encasing-shell.cjs");

  assert.equal(normalizeUiShell("homeos"), "hearth");
  assert.equal(normalizeUiShell("fairies"), "fairies");
  assert.equal(normalizeUiShell("uprizeos"), "uprizeos");

  const createdWins = [];
  const menuTemplates = [];
  const ipcHandlers = new Map();
  class FakeWin extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.loadedFile = "";
      this.webContents = { isDestroyed: () => false, send: () => {}, once: () => {}, setWindowOpenHandler: () => {} };
      createdWins.push(this);
    }
    loadFile(p) { this.loadedFile = p; }
    setBounds() {}
    setAlwaysOnTop() {}
    show() { this.visible = true; }
    showInactive() { this.visible = true; }
    hide() { this.visible = false; }
    focus() {}
    isMinimized() { return false; }
    restore() {}
    getBounds() { return this.opts || { x: 0, y: 0, width: 400, height: 400 }; }
    close() { this.destroyed = true; this.emit("closed"); }
    isDestroyed() { return this.destroyed; }
    isVisible() { return this.visible; }
  }
  const fakeElectron = {
    BrowserWindow: FakeWin,
    screen: { getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }) },
    ipcMain: {
      handle: (ch, fn) => ipcHandlers.set(ch, fn),
      on: () => {},
    },
    Menu: {
      buildFromTemplate: (tpl) => {
        menuTemplates.push(tpl);
        return { popup: () => {} };
      },
    },
    shell: { openExternal: () => {} },
  };
  const router = createModelRouter({ routingMode: "local_first", fusionPreset: "balanced" });
  const edgeSwarm = createEdgeSwarmClient({
    getRoutingMode: () => router.getSnapshot().routing_mode,
    env: { AITHER_TEST_OFFLINE: "1" },
  });
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "d2-shell-"));
  const sh = createEncasingShell({
    electron: fakeElectron,
    platform: "win32",
    homeDir: tmpHome,
    statePath: path.join(tmpHome, "state.json"),
    themePath: path.join(tmpHome, "theme.json"),
    modelRouter: router,
    edgeSwarmClient: edgeSwarm,
    quotaClient: { getStatus: async () => ({ ok: true, local: { cost_usd: 0 }, cloud: { ok: false, reason: "offline" } }) },
  });
  try {
    sh.setUiShell("hearth", { pushCloud: false });
    const homeWin = createdWins.find((w) => w.loadedFile.endsWith("homeos-shell.html"));
    assert.ok(homeWin, "setUiShell('hearth') must open homeos-shell.html");
    assert.equal(homeWin.isVisible(), true);

    sh.dispatchAction("homeos.hide");
    assert.equal(homeWin.isVisible(), false);

    sh.setUiShell("fairies", { pushCloud: false });
    assert.equal(sh.getState().ui_shell, "fairies");

    sh.dispatchAction("shell.model-posture");
    assert.ok(menuTemplates.length >= 1);
    const flatLabels = menuTemplates[0].map((i) => i.label).filter(Boolean);
    assert.ok(flatLabels.some((l) => l.includes("Local Only")));
    const localOnlyItem = menuTemplates[0].find((i) => i.label && i.label.includes("Local Only"));
    localOnlyItem.click();
    assert.equal(router.getSnapshot().routing_mode, "local_only");

    const routeSet = ipcHandlers.get("aither-shell:model-route-set");
    const routeRes = await routeSet(null, { routingMode: "hybrid_fusion", fusionPreset: "max" });
    assert.equal(routeRes.ok, true);
    assert.equal(routeRes.routing_mode, "hybrid_fusion");
    assert.equal(routeRes.fusion_preset, "max");

    const edgeSt = await ipcHandlers.get("aither-shell:edge-status")();
    assert.equal(edgeSt.ok, false);
    const qSt = await ipcHandlers.get("aither-shell:quota-status")();
    assert.equal(qSt.local.cost_usd, 0);
  } finally {
    await sh.shutdown();
    try { fs.rmSync(tmpHome, { recursive: true, force: true }); } catch { /* ignore */ }
  }
});

test("wireIpc registers every handler once (no duplicate widgets-get crash) so aither-shell:ask and aither-shell:answer-card are always live", async () => {
  const { EventEmitter } = require("node:events");
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "encasing-strict-ipc-"));
  const ipcHandlers = new Map();
  class FakeWin extends EventEmitter {
    constructor() {
      super();
      this.webContents = new EventEmitter();
      this.webContents.isDestroyed = () => false;
      this.webContents.send = () => {};
    }
    setAlwaysOnTop() {}
    loadFile() { this.webContents.emit("did-finish-load"); return Promise.resolve(); }
    showInactive() {}
    isDestroyed() { return false; }
    isFocused() { return false; }
    close() { this.emit("closed"); }
  }
  const strictElectron = {
    BrowserWindow: FakeWin,
    ipcMain: {
      on() {},
      handle(ch, fn) {
        if (ipcHandlers.has(ch)) {
          throw new Error(`Attempted to register a second handler for '${ch}'`);
        }
        ipcHandlers.set(ch, fn);
      },
    },
    screen: { getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }) },
    shell: { openExternal() {} },
  };
  const answered = [];
  const sh = createEncasingShell({
    electron: strictElectron,
    platform: "win32",
    homeDir: tmpHome,
    statePath: path.join(tmpHome, "state.json"),
    themePath: path.join(tmpHome, "theme.json"),
    answerCard: (id, key) => { answered.push({ id, key }); return { ok: true }; },
  });
  try {
    sh.showBubble("Aither needs you now: test card", 0, { cardId: "d-test", persistent: true });
    for (const ch of [
      "aither-shell:widgets-get",
      "aither-shell:widgets-undo",
      "aither-shell:answer-card",
      "encasing:card-fix",
      "aither-shell:ask",
    ]) {
      assert.ok(ipcHandlers.has(ch), `strict wireIpc must register ${ch}`);
    }
    const ansRes = await ipcHandlers.get("aither-shell:answer-card")(null, { id: "d-test", key: "approve" });
    assert.equal(ansRes.ok, true);
    assert.deepEqual(answered, [{ id: "d-test", key: "approve" }]);
  } finally {
    await sh.shutdown();
    try { fs.rmSync(tmpHome, { recursive: true, force: true }); } catch { /* ignore */ }
  }
});

test("encasing-shell-bubble.html CSP allows loopback fetch, resolves 'approved'/'deny' directly against pending decision cards, and preserves offline footer status", async () => {
  const vm = require("node:vm");
  const bubblePath = path.join(__dirname, "encasing-shell-bubble.html");
  const html = fs.readFileSync(bubblePath, "utf8");
  assert.match(html, /connect-src[^;]*http:\/\/127\.0\.0\.1:\*/i, "bubble CSP must allow loopback connect-src for WebView2 bridge");

  const scriptMatch = html.match(/<script>\s*([\s\S]*?)\s*<\/script>\s*<\/body>/i);
  assert.ok(scriptMatch, "bubble inline script must exist");

  function makeEl(id = "") {
    const listeners = new Map();
    const classes = new Set();
    const children = [];
    const el = {
      id,
      value: "",
      textContent: "",
      title: "",
      disabled: false,
      scrollTop: 0,
      scrollHeight: 100,
      className: "",
      classList: {
        add: (...c) => c.forEach((x) => classes.add(x)),
        remove: (...c) => c.forEach((x) => classes.delete(x)),
        toggle: (x, force) => (force === undefined ? (classes.has(x) ? classes.delete(x) : classes.add(x)) : (force ? classes.add(x) : classes.delete(x))),
        contains: (x) => classes.has(x),
      },
      addEventListener: (ev, fn) => { (listeners.get(ev) || listeners.set(ev, []).get(ev)).push(fn); },
      dispatch: (ev, arg = {}) => { for (const fn of listeners.get(ev) || []) fn(arg); },
      focus: () => { el.dispatch("focus"); },
      appendChild: (c) => { children.push(c); return c; },
      removeAttribute: () => {},
      querySelectorAll: () => children,
      get innerHTML() { return ""; },
      set innerHTML(_v) { children.length = 0; },
      children,
    };
    return el;
  }

  const els = new Map();
  for (const id of [
    "spiritLbl", "portraitWrap", "portraitImg", "portraitMonogram", "originPill",
    "priorityBadge", "cardBody", "ctxBox", "ctxTitle", "ctxDetail", "thread",
    "optsRow", "sub", "bubble", "replyIn", "sendBtn", "pinBtn", "histBtn",
    "readBtn", "fixBtn", "chatBtn", "copyBtn", "threadBtn", "snoozeBtn", "closeBtn", "micBtn",
  ]) els.set(id, makeEl(id));

  const answerCalls = [];
  const askCalls = [];
  let bubbleCb = null;
  const mockApi = {
    onBubble: (cb) => { bubbleCb = cb; },
    onBubbleResolved: () => {},
    run: () => {},
    getInbox: async () => ([
      {
        id: "d-68wd",
        title: "Owner terminal wants to send outside the fleet to 127.0.0.1:47931/health (G5)",
        status: "open",
        options: [
          { key: "deny", label: "Deny" },
          { key: "approve", label: "Approve this one" },
        ],
      },
    ]),
    answerCard: async (id, key) => { answerCalls.push({ id, key }); return { ok: true }; },
    ask: async (prompt) => { askCalls.push(prompt); return { ok: false, reply: "No local Aither agent (:10001) or LLM (:8126 / :10000) responded." }; },
  };

  const ctx = {
    window: { aitherShell: mockApi },
    document: {
      getElementById: (id) => els.get(id) || makeEl(id),
      createElement: () => makeEl(),
    },
    navigator: { clipboard: { writeText: async () => {} } },
    setTimeout: (fn) => { return { fn }; },
    clearTimeout: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
    Promise,
    Array,
    String,
    Number,
    Boolean,
    RegExp,
    Object,
  };
  vm.runInNewContext(scriptMatch[1], ctx);
  assert.ok(bubbleCb, "bubble must subscribe to onBubble");

  // 1) Speech overlay WITHOUT cardId: typing 'approved' resolves matching open card via getInbox -> answerCard
  bubbleCb({
    category: "speech",
    host: "DESKTOP-EG38V5F",
    priority: "normal",
    text: "Aither needs you now: Owner terminal wants to send outside the fleet to 127.0.0.1:47931/health (G5)",
  });
  els.get("replyIn").value = "approved";
  els.get("sendBtn").dispatch("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(answerCalls, [{ id: "d-68wd", key: "approve" }]);
  assert.equal(askCalls.length, 0, "typing 'approved' on a pending decision must NOT fall through to LLM chat");
  assert.match(els.get("sub").textContent, /Answered: Approve this one/);

  // 2) Card WITH explicit cardId: typing 'deny' resolves directly
  bubbleCb({
    cardId: "d-9999",
    title: "Confirm deploy",
    text: "Proceed?",
    options: [{ key: "deny", label: "Deny" }, { key: "approve", label: "Approve" }],
  });
  els.get("replyIn").value = "deny";
  els.get("sendBtn").dispatch("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(answerCalls[1], { id: "d-9999", key: "deny" });
  assert.equal(askCalls.length, 0);

  // 3) Regular question with offline {ok:false} reply preserves 'offline · pinned' (focus does not clobber)
  els.get("replyIn").value = "why did this trigger?";
  els.get("sendBtn").dispatch("click");
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.equal(askCalls.length, 1);
  assert.equal(els.get("sub").textContent, "offline · pinned");
});
