"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const copilotHost = require("../electron/copilot-panel-host.cjs");
const { createBridgeServer } = require("../electron/bridge-server.cjs");

test("resolveAwcopilotUrl prefers :9446 when reachable, falls back to :47931 bundle, respects DESK_SIMPLE_PANEL=1", async () => {
  assert.equal(await copilotHost.resolveAwcopilotUrl({ env: { DESK_SIMPLE_PANEL: "1" }, probe: async () => true }), null);

  const u1 = await copilotHost.resolveAwcopilotUrl({
    env: {},
    probe: async (url) => url === copilotHost.MISSION_CONTROL_COPILOT_URL,
  });
  assert.equal(u1, copilotHost.MISSION_CONTROL_COPILOT_URL);

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aither-copilot-bundle-"));
  try {
    fs.writeFileSync(path.join(tmp, "sidepanel.html"), "<!doctype html><html><head></head><body><div id='root'></div></body></html>");
    const u2 = await copilotHost.resolveAwcopilotUrl({
      env: {},
      bridgePort: 47931,
      bundleDir: tmp,
      probe: async (url) => url === "http://127.0.0.1:47931/copilot/sidepanel.html",
    });
    assert.equal(u2, "http://127.0.0.1:47931/copilot/sidepanel.html");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("resolveCopilotAsset injects standalone chrome shim into sidepanel.html and blocks path traversal", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "aither-copilot-assets-"));
  try {
    fs.mkdirSync(path.join(tmp, "assets"), { recursive: true });
    fs.writeFileSync(path.join(tmp, "sidepanel.html"), "<!doctype html><html><head><title>awconnect</title></head><body></body></html>");
    fs.writeFileSync(path.join(tmp, "assets", "app.js"), "console.log('ok');");

    const html = copilotHost.resolveCopilotAsset("/copilot/sidepanel.html", { rootDir: tmp });
    assert.ok(html && html.ok);
    assert.match(html.contentType, /text\/html/);
    assert.match(html.body.toString("utf8"), /awdesk-copilot-chrome-shim/);

    const js = copilotHost.resolveCopilotAsset("/copilot/assets/app.js", { rootDir: tmp });
    assert.ok(js && js.ok);
    assert.match(js.contentType, /javascript/);

    assert.equal(copilotHost.resolveCopilotAsset("/copilot/../../etc/passwd", { rootDir: tmp }), null);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("formatChromeTabs maps AitherBrowser tabs cleanly and filters activeOnly", () => {
  const rows = copilotHost.formatChromeTabs([
    { id: 1, active: false, url: "https://aitherium.com/", title: "Aitherium" },
    { id: 2, active: true, url: "https://discord.com/channels/@me", title: "Discord", loading: false },
  ]);
  assert.equal(rows.length, 2);
  assert.equal(rows[1].active, true);
  assert.equal(rows[1].status, "complete");

  const active = copilotHost.formatChromeTabs(rows, { activeOnly: true });
  assert.equal(active.length, 1);
  assert.equal(active[0].id, 2);
});

test("bridge-server requires bearer auth on /api/copilot-session and blocks untrusted origins", async (t) => {
  const token = "test-copilot-bearer";
  const secretSession = {
    authenticated: true,
    token: "test-tok",
    adk_token: "test-adk-secret",
    harness_token: "test-harness-secret",
    user: { username: "david" },
  };
  let providerCalls = 0;
  const server = createBridgeServer({
    port: 0,
    wslHost: false,
    bridgeToken: token,
    copilotSessionProvider: async () => {
      providerCalls += 1;
      return secretSession;
    },
  });
  const addr = await server.listen();
  t.after(() => server.close());

  const get = (path, headers = {}) => new Promise((resolve, reject) => {
    http.get({ host: "127.0.0.1", port: addr.port, path, headers }, (r) => {
      let raw = "";
      r.on("data", (c) => { raw += c; });
      r.on("end", () => resolve({ status: r.statusCode, raw, json: raw ? JSON.parse(raw) : {} }));
    }).on("error", reject);
  });

  // Probe A: unauthenticated without Origin -> 401, zero secret leakage
  const unauth = await get("/api/copilot-session");
  assert.equal(unauth.status, 401);
  assert.equal(unauth.raw.includes("test-tok"), false);
  assert.equal(unauth.raw.includes("test-adk-secret"), false);

  // Probe B: wrong bearer & tab-separated bearer -> 401, provider never invoked
  const wrong = await get("/api/copilot-session", { authorization: "Bearer wrong-token" });
  assert.equal(wrong.status, 401);
  assert.equal(wrong.raw.includes("test-tok"), false);

  const tabBearer = await get("/api/copilot-session", { authorization: `Bearer\t${token}` });
  assert.equal(tabBearer.status, 401);
  assert.equal(tabBearer.raw.includes("test-tok"), false);
  assert.equal(providerCalls, 0);

  // Probe C: evil / empty / out-of-range / arbitrary loopback Origins even with valid bearer -> 403
  for (const badOrigin of [
    "https://evil.example",
    "http://127.0.0.1:94460",
    "http://localhost:94460",
    "http://127.0.0.1:0",
    "http://127.0.0.1:9999",
    "",
  ]) {
    const evil = await get("/api/copilot-session", {
      origin: badOrigin,
      authorization: `Bearer ${token}`,
    });
    assert.equal(evil.status, 403, `expected 403 for Origin=${JSON.stringify(badOrigin)}`);
    assert.equal(evil.raw.includes("test-tok"), false);
  }
  assert.equal(providerCalls, 0);

  // Probe D: valid bearer without Origin and with explicit allowed Origins -> 200
  const ok = await get("/api/copilot-session", { authorization: `Bearer ${token}` });
  assert.equal(ok.status, 200);
  assert.equal(ok.json.authenticated, true);
  assert.equal(ok.json.user.username, "david");

  for (const goodOrigin of [
    "http://127.0.0.1:47931",
    "http://127.0.0.1:9446",
    `http://127.0.0.1:${addr.port}`,
  ]) {
    const okOrigin = await get("/api/copilot-session", {
      origin: goodOrigin,
      authorization: `Bearer ${token}`,
    });
    assert.equal(okOrigin.status, 200, `expected 200 for Origin=${goodOrigin}`);
    assert.equal(okOrigin.json.authenticated, true);
  }
  assert.equal(providerCalls, 4);

  // Probes E & E2: bridgeToken=null fails closed with 503 (never leaks, even on Bearer null)
  const unconfigured = createBridgeServer({
    port: 0,
    wslHost: false,
    bridgeToken: null,
    copilotSessionProvider: async () => secretSession,
  });
  const addr2 = await unconfigured.listen();
  t.after(() => unconfigured.close());
  const get2 = (headers = {}) => new Promise((resolve, reject) => {
    http.get({ host: "127.0.0.1", port: addr2.port, path: "/api/copilot-session", headers }, (r) => {
      let raw = "";
      r.on("data", (c) => { raw += c; });
      r.on("end", () => resolve({ status: r.statusCode, raw }));
    }).on("error", reject);
  });
  const noTok = await get2();
  assert.equal(noTok.status, 503);
  assert.equal(noTok.raw.includes("test-tok"), false);
  const nullBearer = await get2({ authorization: "Bearer null" });
  assert.equal(nullBearer.status, 503);
  assert.equal(nullBearer.raw.includes("test-tok"), false);
});
