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
