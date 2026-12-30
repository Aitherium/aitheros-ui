"use strict";

/**
 * Focused unit test for `AWDESK_DISABLE_ORB=1` headless bridge-only mode in
 * `electron/orb-window.cjs` (Gap G6: prevent duplicate golden-orb / amber whisper
 * windows on awnix Linux desktops where `awnix-fairy-voice.service` owns the fairy UI).
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { EventEmitter } = require("node:events");
const Module = require("node:module");

const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "awdesk-orb-disable-"));
const orbFile = path.join(tmpDir, "orb.json");
// Pre-seed orb.json with visible:true to prove AWDESK_DISABLE_ORB=1 overrides persisted visibility.
fs.writeFileSync(orbFile, JSON.stringify({ visible: true, companionsV: 1 }));
process.env.DESK_ORB_FILE = orbFile;
process.env.DESK_FAIRY_OWNER_FILE = path.join(tmpDir, "fairy-owner.json");

const primaryDisplay = {
  id: 1,
  bounds: { x: 0, y: 0, width: 1920, height: 1080 },
  workArea: { x: 0, y: 0, width: 1920, height: 1040 },
};

class FakeWindow extends EventEmitter {
  constructor(opts = {}) {
    super();
    this.opts = opts;
    this.id = FakeWindow.all.length + 1;
    this.bounds = {
      x: Number(opts.x) || 0,
      y: Number(opts.y) || 0,
      width: Number(opts.width) || 0,
      height: Number(opts.height) || 0,
    };
    this.visible = false;
    this.destroyed = false;
    this.webContents = {
      sent: [],
      send(ch, payload) { this.sent.push([ch, payload]); },
      on() {},
      once() {},
      setWindowOpenHandler() {},
      getURL() { return ""; },
    };
    FakeWindow.all.push(this);
  }
  loadFile() { return Promise.resolve(); }
  loadURL() { return Promise.resolve(); }
  setAlwaysOnTop() {}
  setVisibleOnAllWorkspaces() {}
  setIgnoreMouseEvents() {}
  getPosition() { return [this.bounds.x, this.bounds.y]; }
  getBounds() { return { ...this.bounds }; }
  setBounds(b) { this.bounds = { ...this.bounds, ...b }; }
  setMovable() {}
  showInactive() { this.visible = true; }
  show() { this.visible = true; }
  hide() { this.visible = false; }
  focus() {}
  moveTop() {}
  isVisible() { return this.visible; }
  isDestroyed() { return this.destroyed; }
  isMinimized() { return false; }
  destroy() { this.destroyed = true; this.visible = false; this.emit("closed"); }
}
FakeWindow.all = [];
FakeWindow.getAllWindows = () => FakeWindow.all.filter((w) => !w.destroyed);
FakeWindow.fromId = (id) => FakeWindow.all.find((w) => w.id === id) || null;

const fakeElectron = {
  app: {
    getPath: () => tmpDir,
    isPackaged: false,
  },
  BrowserWindow: FakeWindow,
  ipcMain: {
    handle() {},
    on() {},
    removeHandler() {},
  },
  screen: {
    getPrimaryDisplay: () => primaryDisplay,
    getAllDisplays: () => [primaryDisplay],
    getDisplayNearestPoint: () => primaryDisplay,
    getDisplayMatching: () => primaryDisplay,
    getCursorScreenPoint: () => ({ x: 400, y: 400 }),
    dipToScreenRect: (_win, rect) => rect,
  },
  clipboard: { readText: () => "", writeText() {} },
  shell: { openExternal: () => Promise.resolve(), showItemInFolder() {} },
};

const origLoad = Module._load;
Module._load = function (request) {
  if (request === "electron") return fakeElectron;
  return origLoad.apply(this, arguments);
};

const orb = require("./orb-window.cjs");

test.after(() => {
  orb.stopOrb();
  delete process.env.AWDESK_DISABLE_ORB;
  Module._load = origLoad;
  try { fs.rmSync(tmpDir, { recursive: true, force: true }); } catch { /* ignore */ }
});

test("isOrbDisabled parses truthy and falsy AWDESK_DISABLE_ORB values", () => {
  assert.equal(orb.isOrbDisabled({}), false);
  assert.equal(orb.isOrbDisabled({ AWDESK_DISABLE_ORB: "" }), false);
  assert.equal(orb.isOrbDisabled({ AWDESK_DISABLE_ORB: "0" }), false);
  assert.equal(orb.isOrbDisabled({ AWDESK_DISABLE_ORB: "false" }), false);
  assert.equal(orb.isOrbDisabled({ AWDESK_DISABLE_ORB: "1" }), true);
  assert.equal(orb.isOrbDisabled({ AWDESK_DISABLE_ORB: "true" }), true);
  assert.equal(orb.isOrbDisabled({ AWDESK_DISABLE_ORB: "YES" }), true);
  assert.equal(orb.isOrbDisabled({ AWDESK_DISABLE_ORB: " on " }), true);
});

test("AWDESK_DISABLE_ORB=1 suppresses startOrb, showOrb, summonFairies, companions.show, and whisper cards", async () => {
  FakeWindow.all.length = 0;
  process.env.AWDESK_DISABLE_ORB = "1";

  const started = orb.startOrb({ hideByDefault: false });
  assert.equal(started.ok, true);
  assert.equal(started.visible, false);
  assert.equal(started.disabled, true);
  assert.equal(FakeWindow.all.length, 0, "startOrb must not create any BrowserWindow when disabled");

  const shown = orb.showOrb();
  assert.equal(shown.ok, false);
  assert.equal(shown.visible, false);
  assert.equal(shown.disabled, true);

  const summoned = orb.summonFairies({ at: { x: 500, y: 500 }, swarm: true });
  assert.equal(summoned.ok, false);
  assert.equal(summoned.visible, false);
  assert.equal(summoned.disabled, true);

  const toggled = orb.toggleOrb();
  assert.equal(toggled.visible, false);
  assert.equal(toggled.disabled, true);

  const bubble = orb.openBubble({ focus: true });
  assert.equal(bubble.ok, false);
  assert.equal(bubble.disabled, true);

  const showAll = orb.companionAction("show-all");
  assert.equal(showAll.fairy, false);
  assert.match(String(showAll.note || ""), /AWDESK_DISABLE_ORB/);

  const runShowAll = orb.run("show-all");
  assert.equal(runShowAll.fairy, false);

  const card = {
    id: "card-disable-test-1",
    agent: "aither",
    title: "Pending decision",
    why: "Should not spawn amber whisper when AWDESK_DISABLE_ORB=1",
    createdAt: Date.now() - 60_000,
    options: [{ key: "approve", label: "Approve" }],
  };
  const att = orb.setAttentionCards([card], [card]);
  assert.equal(att.ok, true);
  assert.equal(att.disabled, true);
  orb.surfaceForCards();
  const tick = await orb.attentionTick();
  assert.equal(tick.act, "none");
  assert.equal(tick.reason, "orb disabled");

  const openCard = orb.openFairyCard(card.id, "aither");
  assert.equal(openCard.ok, false);
  assert.equal(openCard.disabled, true);

  const ring = await orb.openRing({ at: { x: 300, y: 300 } });
  assert.equal(ring.ok, false);
  assert.equal(ring.disabled, true);

  assert.equal(orb.orbVisible(), false);
  assert.equal(orb.ownsAttention(), false);
  assert.equal(orb.carriesCards(), false);
  assert.equal(FakeWindow.all.length, 0, "no orb, bubble, swarm, veil, or nudge BrowserWindow may be created");
});

test("clearing AWDESK_DISABLE_ORB allows normal orb creation and show", () => {
  FakeWindow.all.length = 0;
  delete process.env.AWDESK_DISABLE_ORB;

  const started = orb.startOrb({ hideByDefault: false });
  assert.equal(started.ok, true);
  assert.equal(started.visible, true);
  assert.ok(FakeWindow.all.length >= 1, "startOrb creates orb BrowserWindow when AWDESK_DISABLE_ORB is unset");
  assert.equal(orb.orbVisible(), true);
  orb.stopOrb();
});


test("main.cjs showOverlay({ focus: true }) and showBodyDirect() abort before createWindow() when AWDESK_DISABLE_ORB=1 or AWDESK_DISABLE_AVATAR=1", () => {
  const vm = require("node:vm");
  const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const start = mainSrc.indexOf("function isAvatarDisabledByEnv(");
  const end = mainSrc.indexOf("/** Destroy a crashed/wedged transparent avatarWindow");
  assert.ok(start !== -1 && end > start, "expected showOverlay / showBodyDirect block in main.cjs");
  const slice = mainSrc.slice(start, end);

  for (const envPair of [
    { AWDESK_DISABLE_ORB: "1", AWDESK_DISABLE_AVATAR: "0" },
    { AWDESK_DISABLE_ORB: "0", AWDESK_DISABLE_AVATAR: "1" },
  ]) {
    let created = 0;
    const ctx = {
      process: { env: { ...envPair }, argv: [] },
      deskPostureState: { customer: false },
      createWindow: () => { created += 1; return FakeWindow.all[0]; },
      companionMode: () => "both",
      avatarHiddenByOwner: () => false,
      isAvatarDrawerDocked: () => false,
      getActiveCharacter: () => null,
      isHidden: () => false,
      setAvatarHiddenByOwner: () => {},
      writeAvatarDrawerState: () => {},
      avatarRendererReady: true,
      avatarPendingShow: false,
      avatarPendingFocus: false,
      ensureAvatarOnScreen: () => {},
      scheduleHyprlandWindowConfiguration: () => {},
      avatarGrowing: false,
      orbWindow: { standDownForAvatar: () => {} },
      tray: null,
      refreshTrayMenu: () => {},
    };
    vm.runInNewContext(`${slice}
globalThis.__exports = { isAvatarDisabledByEnv, showOverlay, showBodyDirect };`, ctx);
    assert.equal(ctx.__exports.isAvatarDisabledByEnv(), true);
    ctx.__exports.showOverlay({ focus: true });
    ctx.__exports.showBodyDirect();
    assert.equal(created, 0, `createWindow() must NOT run when ${JSON.stringify(envPair)}`);
  }
});
