"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");

const { resolveCopilotAsset, STANDALONE_SHIM_SCRIPT } = require("./copilot-panel-host.cjs");
const { createBridgeServer } = require("./bridge-server.cjs");

function httpGet(port, reqPath, headers = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port, path: reqPath, method: "GET", headers }, (res) => {
      const chunks = [];
      res.on("data", (c) => chunks.push(c));
      res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString("utf8") }));
    });
    req.on("error", reject);
    req.end();
  });
}

test("T5-C2-02(a): resolveCopilotAsset and /copilot/* block symlink escapes and null bytes while serving regular files", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "copilot-panel-symlink-"));
  const rootDir = path.join(tmpDir, "bundle");
  fs.mkdirSync(rootDir, { recursive: true });
  const outsideSecret = path.join(tmpDir, "outside-secret.txt");
  fs.writeFileSync(outsideSecret, "TOP_SECRET_OUTSIDE_BUNDLE=12345\n", "utf8");
  fs.writeFileSync(path.join(rootDir, "manifest.json"), '{"name":"awcopilot"}\n', "utf8");
  fs.writeFileSync(path.join(rootDir, "sidepanel.html"), "<!doctype html><html><head></head><body>ok</body></html>", "utf8");
  fs.symlinkSync(outsideSecret, path.join(rootDir, "leak.txt"));

  const prevDir = process.env.DESK_AWCONNECT_DIR;
  process.env.DESK_AWCONNECT_DIR = rootDir;

  let bridge;
  try {
    // Direct unit check on resolveCopilotAsset
    assert.equal(resolveCopilotAsset("/copilot/leak.txt", { rootDir }), null);
    assert.equal(resolveCopilotAsset("/copilot/sidepanel.html%00.js", { rootDir }), null);
    const okAsset = resolveCopilotAsset("/copilot/manifest.json", { rootDir });
    assert.ok(okAsset && okAsset.ok);
    assert.equal(okAsset.body.toString("utf8"), '{"name":"awcopilot"}\n');

    // Full HTTP integration check through bridge-server.cjs
    bridge = createBridgeServer({
      port: 0,
      wslHost: false,
      bridgeToken: "harness-secret-token-xyz",
      copilotSessionProvider: async () => ({ authenticated: true, token: "user-tok-1", adk_token: "adk-tok-1" }),
    });
    const addr = await bridge.listen();
    const port = addr.port;

    const symRes = await httpGet(port, "/copilot/leak.txt");
    assert.equal(symRes.status, 404);
    assert.equal(symRes.body.includes("TOP_SECRET_OUTSIDE_BUNDLE"), false);

    const okRes = await httpGet(port, "/copilot/manifest.json");
    assert.equal(okRes.status, 200);
    assert.equal(okRes.body, '{"name":"awcopilot"}\n');

    // /api/copilot-session MUST stay fail-closed (401 without bearer, 200 with bearer)
    const unauthSess = await httpGet(port, "/api/copilot-session");
    assert.equal(unauthSess.status, 401);

    const authSess = await httpGet(port, "/api/copilot-session", {
      Authorization: "Bearer harness-secret-token-xyz",
    });
    assert.equal(authSess.status, 200);
    assert.equal(JSON.parse(authSess.body).token, "user-tok-1");
  } finally {
    if (bridge) await bridge.close();
    if (prevDir === undefined) delete process.env.DESK_AWCONNECT_DIR;
    else process.env.DESK_AWCONNECT_DIR = prevDir;
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("T5-C2-02(b): STANDALONE_SHIM_SCRIPT hydrates via Electron IPC or authenticated bearer and never fires unauthenticated /api/copilot-session", async () => {
  const scriptMatch = STANDALONE_SHIM_SCRIPT.match(/<script[^>]*>([\s\S]*)<\/script>/);
  assert.ok(scriptMatch, "expected inline script body");
  const code = scriptMatch[1];

  function makeStorage() {
    const map = new Map();
    return {
      getItem: (k) => (map.has(k) ? map.get(k) : null),
      setItem: (k, v) => { map.set(k, String(v)); },
      removeItem: (k) => { map.delete(k); },
      clear: () => { map.clear(); },
      get length() { return map.size; },
      key: (i) => Array.from(map.keys())[i] || null,
    };
  }

  // Case 1: Electron preload IPC (chrome.identity.aitherDeskSession) -> zero fetch() calls
  const fetches1 = [];
  const win1 = {
    localStorage: makeStorage(),
    sessionStorage: makeStorage(),
    chrome: {
      identity: {
        aitherDeskSession: async () => ({ token: "ipc-user-tok", adk_token: "ipc-adk-tok", harness_token: "ipc-harness-tok" }),
      },
    },
    fetch: async (...args) => { fetches1.push(args); return { ok: true, json: async () => ({}) }; },
  };
  win1.window = win1;
  vm.runInNewContext(code, { window: win1, fetch: win1.fetch, Promise, Date, Object, Array, String, JSON, console });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(fetches1.length, 0, "must not call fetch('/api/copilot-session') when IPC session is available");
  const stored1 = JSON.parse(win1.localStorage.getItem("awdesk_copilot_local:awc_auth"));
  assert.equal(stored1.user_bearer, "ipc-user-tok");

  // Case 2: No IPC and no bearer token -> zero unauthenticated fetch() calls
  const fetches2 = [];
  const win2 = {
    localStorage: makeStorage(),
    sessionStorage: makeStorage(),
    fetch: async (...args) => { fetches2.push(args); return { ok: false, status: 401 }; },
  };
  win2.window = win2;
  vm.runInNewContext(code, { window: win2, fetch: win2.fetch, Promise, Date, Object, Array, String, JSON, console });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(fetches2.length, 0, "must not fire unauthenticated /api/copilot-session fetch");

  // Case 3: No IPC deskSession, but aitherShell.harnessToken() provides bearer -> authenticated Authorization header sent
  const fetches3 = [];
  const win3 = {
    localStorage: makeStorage(),
    sessionStorage: makeStorage(),
    aitherShell: { harnessToken: async () => "bearer-xyz-789" },
    fetch: async (url, opts) => {
      fetches3.push({ url, opts });
      return { ok: true, json: async () => ({ token: "fetched-user-tok", adk_token: "fetched-adk-tok" }) };
    },
  };
  win3.window = win3;
  vm.runInNewContext(code, { window: win3, fetch: win3.fetch, Promise, Date, Object, Array, String, JSON, console });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(fetches3.length, 1);
  assert.equal(fetches3[0].url, "/api/copilot-session");
  assert.equal(fetches3[0].opts.headers.Authorization, "Bearer bearer-xyz-789");
  const stored3 = JSON.parse(win3.localStorage.getItem("awdesk_copilot_local:awc_auth"));
  assert.equal(stored3.user_bearer, "fetched-user-tok");
});
