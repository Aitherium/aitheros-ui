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

test("bridge-server serves /api/copilot-session for cross-platform awcopilot parity", async (t) => {
  const server = createBridgeServer({
    port: 0,
    wslHost: false,
    copilotSessionProvider: async () => ({ authenticated: true, token: "test-tok", user: { username: "david" } }),
  });
  const addr = await server.listen();
  t.after(() => server.close());

  const res = await new Promise((resolve, reject) => {
    http.get({ host: "127.0.0.1", port: addr.port, path: "/api/copilot-session" }, (r) => {
      let raw = "";
      r.on("data", (c) => { raw += c; });
      r.on("end", () => resolve({ status: r.statusCode, json: JSON.parse(raw || "{}") }));
    }).on("error", reject);
  });
  assert.equal(res.status, 200);
  assert.equal(res.json.authenticated, true);
  assert.equal(res.json.user.username, "david");
});
