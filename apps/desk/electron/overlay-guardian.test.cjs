"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");

const guardian = require("./overlay-guardian.cjs");

function makeWin({
  id = 1,
  title = "Desk",
  url = "file:///D:/desk/electron/encasing-shell-bubble.html",
  visible = true,
  alwaysOnTop = true,
  bounds = { x: 1950, y: 78, width: 430, height: 274 },
  backgroundColor = "#00000000",
  opacity = 1,
  ignoringMouse = false,
  domResult = { textLen: 0, visibleElements: 0, rootOpacity: 1, emptyOrFaded: true },
} = {}) {
  const win = {
    id,
    _aitherIgnoringMouse: ignoringMouse,
    hidden: false,
    isDestroyed: () => false,
    getTitle: () => title,
    isVisible: () => visible && !win.hidden,
    getBounds: () => bounds,
    isAlwaysOnTop: () => alwaysOnTop,
    isFocusable: () => true,
    getBackgroundColor: () => backgroundColor,
    getOpacity: () => opacity,
    setIgnoreMouseEvents(flag) { win._aitherIgnoringMouse = Boolean(flag); },
    hide() { win.hidden = true; },
    webContents: {
      isDestroyed: () => false,
      getURL: () => url,
      executeJavaScript: async () => domResult,
    },
  };
  return win;
}

test("inspectOverlays flags untitled Desk overlay and empty-DOM transparent overlay, ignores real chrome & click-through", async () => {
  const stuckDesk = makeWin({ id: 10, title: "Desk", domResult: { textLen: 12, visibleElements: 2, rootOpacity: 1, emptyOrFaded: false } });
  const stuckEmpty = makeWin({ id: 11, title: "Aither nudge", domResult: { textLen: 0, visibleElements: 0, rootOpacity: 0, emptyOrFaded: true } });
  const topBar = makeWin({ id: 12, title: "AitherOS Top Bar", backgroundColor: "#07080B", domResult: { textLen: 20, visibleElements: 4, rootOpacity: 1, emptyOrFaded: false } });
  const spiritClickThru = makeWin({ id: 13, title: "Aither spirit", ignoringMouse: true });

  const FakeBW = { getAllWindows: () => [stuckDesk, stuckEmpty, topBar, spiritClickThru] };
  const report = await guardian.inspectOverlays({ BrowserWindow: FakeBW, probeDom: true });

  assert.equal(report.ok, true);
  assert.equal(report.count, 4);
  assert.equal(report.stuckCount, 2);
  assert.equal(report.overlays.find((o) => o.id === 10).stuckClickBlocker, true);
  assert.equal(report.overlays.find((o) => o.id === 10).stuckReason, "untitled-desk-overlay");
  assert.equal(report.overlays.find((o) => o.id === 11).stuckClickBlocker, true);
  assert.equal(report.overlays.find((o) => o.id === 11).stuckReason, "empty-or-faded-dom");
  assert.equal(report.overlays.find((o) => o.id === 12).stuckClickBlocker, false);
  assert.equal(report.overlays.find((o) => o.id === 13).stuckClickBlocker, false);
});

test("clearStuckOverlays hides stuck overlays and leaves healthy windows untouched", async () => {
  const stuck = makeWin({ id: 20, title: "Desk" });
  const healthy = makeWin({
    id: 21,
    title: "Aither Fairy Action Card",
    domResult: { textLen: 48, visibleElements: 3, rootOpacity: 1, emptyOrFaded: false },
  });
  const FakeBW = { getAllWindows: () => [stuck, healthy] };

  const res = await guardian.clearStuckOverlays({ BrowserWindow: FakeBW, probeDom: true });
  assert.equal(res.ok, true);
  assert.equal(res.clearedCount, 1);
  assert.equal(res.cleared[0].id, 20);
  assert.equal(stuck.hidden, true);
  assert.equal(stuck._aitherIgnoringMouse, true);
  assert.equal(healthy.hidden, false);
});

test("bridge-server serves GET /shell/overlays and POST /shell/overlays/clear-stuck", async () => {
  const { createBridgeServer } = require("./bridge-server.cjs");
  const stuck = makeWin({ id: 30, title: "Desk" });
  const FakeBW = { getAllWindows: () => [stuck] };

  const bridge = createBridgeServer({
    port: 0,
    shellHandler: async (action) => {
      if (action === "overlays-list") return guardian.inspectOverlays({ BrowserWindow: FakeBW, probeDom: true });
      if (action === "overlays-clear-stuck") return guardian.clearStuckOverlays({ BrowserWindow: FakeBW, probeDom: true });
      return { ok: true, action };
    },
  });
  const address = await bridge.listen();
  try {
    const port = address.port;
    const listRes = await fetch(`http://127.0.0.1:${port}/shell/overlays`);
    assert.equal(listRes.status, 200);
    const listJson = await listRes.json();
    assert.equal(listJson.ok, true);
    assert.equal(listJson.stuckCount, 1);

    const clearRes = await fetch(`http://127.0.0.1:${port}/shell/overlays/clear-stuck`, { method: "POST" });
    assert.equal(clearRes.status, 200);
    const clearJson = await clearRes.json();
    assert.equal(clearJson.ok, true);
    assert.equal(clearJson.clearedCount, 1);
    assert.equal(stuck.hidden, true);
  } finally {
    await bridge.close();
  }
});

test("clearStuckOverlays detects and destroys empty about:blank Assistant panel zombie with 0 child views (#511)", async () => {
  let destroyed = false;
  let allWs = true;
  let aot = true;
  const zombie = {
    ...makeWin({
      id: 40,
      title: "Assistant panel — Aither",
      url: "about:blank",
      alwaysOnTop: true,
      backgroundColor: "#0f1218",
    }),
    contentView: { children: [] },
    setVisibleOnAllWorkspaces(v) { allWs = v; },
    setAlwaysOnTop(v) { aot = v; },
    destroy() { destroyed = true; },
  };
  const livePanel = {
    ...makeWin({
      id: 41,
      title: "Assistant panel — Aither",
      url: "file:///app/browser-popout-bar.html",
      alwaysOnTop: false,
      backgroundColor: "#0f1218",
    }),
    contentView: { children: [{}] },
    destroy() { throw new Error("live panel with child view must not be destroyed"); },
  };
  const FakeBW = { getAllWindows: () => [zombie, livePanel] };
  const res = await guardian.clearStuckOverlays({ BrowserWindow: FakeBW, probeDom: false });
  assert.equal(res.clearedCount, 1);
  assert.equal(res.cleared[0].id, 40);
  assert.equal(res.cleared[0].reason, "zombie-assistant-panel");
  assert.equal(destroyed, true);
  assert.equal(allWs, false);
  assert.equal(aot, false);
  assert.equal(livePanel.hidden, false);
});
