"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const { createEncasingShell } = require("./encasing-shell.cjs");

function makeFakeElectron() {
  const created = [];
  class FakeBrowserWindow extends EventEmitter {
    constructor(opts) {
      super();
      this.opts = opts;
      this.visible = opts.show !== false;
      this.destroyed = false;
      this.bounds = { x: opts.x, y: opts.y, width: opts.width, height: opts.height };
      this.sent = [];
      this.loadedFile = "";
      this.ignoreMouse = false;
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
    setIgnoreMouseEvents(v) { this.ignoreMouse = Boolean(v); }
    setBounds(b) { this.bounds = b; }
    getBounds() { return this.bounds; }
    loadFile(p) { this.loadedFile = p; this.webContents.emit("did-finish-load"); return Promise.resolve(); }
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
  return {
    created,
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
  };
}

test("input-gesture scroll/snap notices route to click-through Tier 0 OSD pill instead of full Action Card", () => {
  const { created, electron } = makeFakeElectron();
  const tmpState = path.join(os.tmpdir(), `encasing-osd-${process.pid}-${Date.now()}.json`);
  const sh = createEncasingShell({ platform: "linux", electron, statePath: tmpState });
  try {
    const res = sh.showBubble("↔ Horizontal Scroll ON", 1500, {
      source: "input-gesture",
      sub: "Middle-click to return ↕",
      persistent: false,
    });
    assert.equal(res.surface, "osd");
    assert.equal(created.length, 1);
    const w = created[0];
    assert.equal(w.opts.focusable, false, "OSD must never steal focus");
    assert.equal(w.ignoreMouse, true, "OSD must be click-through");
    assert.ok(w.opts.height <= 50, `OSD height should stay slim, got ${w.opts.height}`);
    assert.match(w.loadedFile, /encasing-shell-osd\.html$/);
    const osdMsg = w.sent.find(([ch]) => ch === "aither-shell:osd");
    assert.ok(osdMsg, "aither-shell:osd payload sent");
    assert.equal(osdMsg[1].text, "↔ Horizontal Scroll ON");
    assert.equal(w.sent.find(([ch]) => ch === "aither-shell:bubble"), undefined, "must not open full bubble card");
    sh.closeOsd();
    assert.equal(w.isDestroyed(), true);
  } finally {
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("single-floating-card mutual exclusion & cross-device resolved card auto-dismiss", () => {
  const { created, electron } = makeFakeElectron();
  const tmpState = path.join(os.tmpdir(), `encasing-sync-${process.pid}-${Date.now()}.json`);
  let beforeBubbleCalls = 0;
  const sh = createEncasingShell({
    platform: "linux",
    electron,
    statePath: tmpState,
    onBeforeShowBubble: () => { beforeBubbleCalls += 1; },
    shouldAutoSpeak: () => false,
  });
  try {
    sh.showBubble("Approve release?", 0, {
      cardId: "card_remote_42",
      title: "Release Gate",
      options: [{ key: "yes", label: "Approve" }],
    });
    assert.equal(beforeBubbleCalls, 1, "onBeforeShowBubble closes competing orb popover");
    const bw = created[0];
    assert.match(bw.loadedFile, /encasing-shell-bubble\.html$/);

    // Grace period protects newly shown card
    assert.equal(sh.reconcileBubbleWithInbox([], { now: Date.now(), graceMs: 3000 }), false);
    // Card still pending resets misses
    const later = Date.now() + 10_000;
    assert.equal(sh.reconcileBubbleWithInbox([{ id: "card_remote_42" }], { now: later }), false);
    // 1st miss does not immediately close (avoids flicker)
    assert.equal(sh.reconcileBubbleWithInbox([], { now: later + 1000 }), false);
    // 2nd consecutive clean miss auto-resolves & notifies bubble UI
    assert.equal(sh.reconcileBubbleWithInbox([], { now: later + 2000 }), true);
    const resolved = bw.sent.find(([ch]) => ch === "aither-shell:bubble-resolved");
    assert.ok(resolved, "aither-shell:bubble-resolved sent on remote answer");
    assert.equal(resolved[1].cardId, "card_remote_42");
    sh.closeBubble();
  } finally {
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("awcopilot-preload uses structured-clone-safe args:[] for synchronous executeInMainWorld", () => {
  const src = fs.readFileSync(path.join(__dirname, "awcopilot-preload.cjs"), "utf8");
  assert.match(src, /executeInMainWorld\(\{\s*func:\s*installAwcopilotShim,\s*args:\s*\[\]\s*\}\)/);
  assert.doesNotMatch(src, /args:\s*\[\s*fetchDeskSession/);
});

test("orb.html declutters [awrise:] session strip spam and adds Copilot handoff button", () => {
  const src = fs.readFileSync(path.join(__dirname, "orb.html"), "utf8");
  assert.match(src, /id="b-copilot"/);
  assert.match(src, /api\.openCopilot/);
  assert.match(src, /isBackgroundRunNoise/);
  assert.match(src, /\\\[awrise:/);
});

test("encasing-shell-left.html formats raw atlas:task_ expedition titles cleanly without clipping", () => {
  const src = fs.readFileSync(path.join(__dirname, "encasing-shell-left.html"), "utf8");
  assert.match(src, /function formatExpeditionTitle/);
  assert.match(src, /-webkit-line-clamp:\s*2/);
});
