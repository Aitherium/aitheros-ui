"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const browserWindow = require("./browser-window.cjs");

const ELECTRON_DIR = __dirname;
const read = (name) => fs.readFileSync(path.join(ELECTRON_DIR, name), "utf8");

test("attachChildWindowResizer honors topInset for popped-out header bar", () => {
  const listeners = new Map();
  const applied = [];
  const fakeWin = {
    isDestroyed: () => false,
    getContentBounds: () => ({ x: 0, y: 0, width: 1200, height: 820 }),
    getContentSize: () => [1200, 820],
    on: (ev, fn) => {
      if (!listeners.has(ev)) listeners.set(ev, []);
      listeners.get(ev).push(fn);
    },
    webContents: {
      isDestroyed: () => false,
      on: () => {},
      executeJavaScript: async () => ({ width: 1200, height: 820 }),
    },
  };
  const fakeView = {
    webContents: { isDestroyed: () => false },
    setVisible: () => {},
    setBounds: (rect) => applied.push(rect),
  };

  const handle = browserWindow.attachChildWindowResizer(fakeWin, fakeView, {
    topInset: browserWindow.POPOUT_BAR_HEIGHT,
  });
  try {
    assert.ok(applied.length >= 1, "should apply initial bounds");
    const last = applied[applied.length - 1];
    assert.deepEqual(last, {
      x: 0,
      y: browserWindow.POPOUT_BAR_HEIGHT,
      width: 1200,
      height: 820 - browserWindow.POPOUT_BAR_HEIGHT,
    });
  } finally {
    handle.dispose();
  }
});

test("popped-out header bar and preload exist and wire dock/close/title IPC", () => {
  const bar = read("browser-popout-bar.html");
  const preload = read("browser-popout-preload.cjs");

  assert.match(preload, /contextBridge\.exposeInMainWorld\("aitherPopout"/);
  assert.match(preload, /ipcRenderer\.invoke\("desk:browser-popout-dock"\)/);
  assert.match(preload, /ipcRenderer\.invoke\("desk:browser-popout-close"\)/);
  assert.match(preload, /ipcRenderer\.on\("desk:browser-popout-title"/);

  assert.match(bar, /id="dock"/);
  assert.match(bar, /id="close"/);
  assert.match(bar, /id="title"/);
  assert.match(bar, /api\.dock\(\)/);
  assert.match(bar, /api\.close\(\)/);
  assert.match(bar, /api\.onTitle\(/);
});

test("browser-window routes Ctrl+W to popped tab, cleans up on close before destroy, and registers popout IPC", () => {
  const src = read("browser-window.cjs");

  // Ctrl+W closes the popped tab id when invoked from a popped window.
  assert.match(src, /case "close-tab": closeTab\(id != null && popped\.has\(id\) \? id : tabs\.active, "you"\); return true;/);

  // popOutTab loads the header bar + preload with topInset and listens on both close and closed.
  assert.match(src, /preload: path\.join\(__dirname, "browser-popout-preload\.cjs"\)/);
  assert.match(src, /pop\.loadFile\(path\.join\(__dirname, "browser-popout-bar\.html"\)\)/);
  assert.match(src, /attachChildWindowResizer\(pop, view, \{ topInset: POPOUT_BAR_HEIGHT \}\)/);
  assert.match(src, /pop\.on\("close", onClose\);/);
  assert.match(src, /pop\.on\("closed", onClosed\);/);

  // cleanupPopped disarms listeners and detaches view before destroying the window.
  const cleanupIdx = src.indexOf("function cleanupPopped(");
  assert.ok(cleanupIdx >= 0, "cleanupPopped helper exists");
  const cleanupBody = src.slice(cleanupIdx, src.indexOf("function popOutTab("));
  const removeCloseIdx = cleanupBody.indexOf('pop.removeListener("close", meta.onClose)');
  const detachIdx = cleanupBody.indexOf("pop.contentView.removeChildView(view)");
  const destroyIdx = cleanupBody.indexOf("pop.destroy()");
  assert.ok(removeCloseIdx > 0 && removeCloseIdx < destroyIdx, "remove close listener before destroy");
  assert.ok(detachIdx > 0 && detachIdx < destroyIdx, "detach view before destroy");

  // IPC handlers for popped-out header bar buttons.
  assert.match(src, /ipcMain\.handle\("desk:browser-popout-dock"/);
  assert.match(src, /ipcMain\.handle\("desk:browser-popout-close"/);
  assert.match(src, /poppedTabIdForSender\(event\.sender\)/);
});

test("browser-chrome removes hover pop-out button and guards tab buttons from dragstart", () => {
  const html = read("browser-chrome.html");

  assert.doesNotMatch(html, /Pop out into its own window/);
  assert.match(html, /pop\.draggable = false;/);
  assert.match(html, /share\.draggable = false;/);
  assert.match(html, /close\.draggable = false;/);
  assert.match(html, /ev\.target\.closest\("button\.x"\)/);
});
