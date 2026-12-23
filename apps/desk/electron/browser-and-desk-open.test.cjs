"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");

const { createBridgeServer } = require("./bridge-server.cjs");

function requestJson(address, { path: reqPath, method = "GET", body = null } = {}) {
  return new Promise((resolve, reject) => {
    const payload = body == null ? null : JSON.stringify(body);
    const req = http.request(
      {
        hostname: address.host,
        port: address.port,
        path: reqPath,
        method,
        headers: payload ? { "content-type": "application/json", "content-length": Buffer.byteLength(payload) } : {},
      },
      (res) => {
        const chunks = [];
        res.on("data", (c) => chunks.push(c));
        res.on("end", () => {
          const text = Buffer.concat(chunks).toString("utf8");
          let json = null;
          try { json = JSON.parse(text); } catch { /* non-json */ }
          resolve({ status: res.statusCode, body: text, json });
        });
      },
    );
    req.on("error", reject);
    if (payload) req.write(payload);
    req.end();
  });
}

test("main.cjs desktopHandler(app) raises native AitherDesk/AitherBrowser workspace, never showDesktopApp or GobboNet", () => {
  const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const start = mainSrc.indexOf("desktopHandler: (mode) =>");
  assert.notEqual(start, -1, "desktopHandler missing in main.cjs");
  const block = mainSrc.slice(start, start + 1000);
  const code = block.split("\n").filter((l) => !l.trim().startsWith("//")).join("\n");
  assert.match(code, /else if \(mode === "app"\)/);
  assert.match(code, /browserWindow\.createBrowserWindow\(\{ askAgent: browserAskAgent \}\)/);
  assert.match(code, /surface:\s*"aitherdesk"/);
  assert.doesNotMatch(code, /showDesktopApp\(/, "POST /desktop/app must NOT launch showDesktopApp (aitherium.com/os / GobboNet)");
  assert.doesNotMatch(code, /gobbonet/i);
});

test("encasing-shell-launcher routes AitherBrowser to browser.open, never console.open", () => {
  const html = fs.readFileSync(path.join(__dirname, "encasing-shell-launcher.html"), "utf8");
  assert.match(html, /lb:\s*"AitherBrowser",\s*cmd:\s*"browser\.open"/);
  assert.match(html, /lb:\s*"Browser",\s*ic:\s*"globe",\s*cmd:\s*"browser\.open"/);
  assert.doesNotMatch(html, /Open AitherOS Living Desktop in Chromium/);
});

test("bridge-server GET /browser/tabs returns live AitherBrowser tabs & active URL", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "test-token",
    browserStack: {
      engines: () => ({ ok: true, aitherbrowser: { open: true } }),
      tabs: () => ({
        ok: true,
        open: true,
        activeUrl: "https://aitherium.com/",
        activeTitle: "AitherBrowser",
        panelMode: "awcopilot",
        tabs: [{ id: "t1", url: "https://aitherium.com/", title: "AitherBrowser", active: true }],
      }),
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const res = await requestJson(address, { path: "/browser/tabs" });
  assert.equal(res.status, 200);
  assert.equal(res.json.ok, true);
  assert.equal(res.json.open, true);
  assert.equal(res.json.panelMode, "awcopilot");
  assert.equal(res.json.tabs.length, 1);
  assert.equal(res.json.tabs[0].url, "https://aitherium.com/");

  const wrongMethod = await requestJson(address, { path: "/browser/tabs", method: "POST", body: {} });
  assert.equal(wrongMethod.status, 405);
});

test("Windows encasing-shell browser.open launches native AitherBrowser via openBrowser (never external Chrome/Edge)", async () => {
  const { EventEmitter } = require("node:events");
  const os = require("node:os");
  const { createEncasingShell } = require("./encasing-shell.cjs");

  const tmpState = path.join(os.tmpdir(), `aither-win-browser-open-${Date.now()}.json`);
  const nativeCalls = [];
  const externalCalls = [];

  class FakeWin extends EventEmitter {
    constructor() { super(); this.destroyed = false; }
    isDestroyed() { return this.destroyed; }
    destroy() { this.destroyed = true; }
    close() { this.destroyed = true; }
  }

  const sh = createEncasingShell({
    platform: "win32",
    electron: {
      BrowserWindow: FakeWin,
      WebContentsView: FakeWin,
      ipcMain: { on() {}, handle() {} },
      screen: { getPrimaryDisplay: () => ({ bounds: { x: 0, y: 0, width: 1920, height: 1080 }, workArea: { x: 0, y: 0, width: 1920, height: 1040 } }) },
      shell: { openExternal: (u) => externalCalls.push(u) },
    },
    openBrowser: (url) => { nativeCalls.push(url); return true; },
    openUrl: (u) => externalCalls.push(u),
    statePath: tmpState,
  });

  try {
    sh.dispatchAction("browser.open");
    sh.dispatchAction("browser.open", "https://aitherium.com/docs");
    await new Promise((r) => setTimeout(r, 20));
    assert.deepEqual(nativeCalls, [null, "https://aitherium.com/docs"]);
    assert.deepEqual(externalCalls, [], "browser.open must not fall back to external Chrome/Edge when native AitherBrowser succeeds");
  } finally {
    await sh.shutdown();
    try { fs.unlinkSync(tmpState); } catch { /* ignore */ }
  }
});

test("main.cjs wires openBrowser and http(s) openUrl into native AitherBrowser inside createEncasingShell", () => {
  const mainSrc = fs.readFileSync(path.join(__dirname, "main.cjs"), "utf8");
  const start = mainSrc.indexOf("createEncasingShell({");
  assert.notEqual(start, -1, "createEncasingShell call missing in main.cjs");
  const block = mainSrc.slice(start, start + 2600);
  assert.match(block, /openBrowser:\s*\(url\)\s*=>/);
  assert.match(block, /browserWindow\.createBrowserWindow\(\{\s*askAgent:\s*browserAskAgent/);
  assert.doesNotMatch(block, /retire Electron AitherBrowser/i);
});
