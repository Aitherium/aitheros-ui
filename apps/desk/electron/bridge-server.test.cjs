"use strict";

const assert = require("node:assert/strict");
const http = require("node:http");
const test = require("node:test");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {
  bearerOk,
  createBridgeServer,
  decisionsReadOriginAllowed,
  detectWslHostInterfaces,
  ipInSubnet,
  isPrivateIpv4,
  readBridgeToken,
  readDeskGatePolicy,
  resolveDeskGatePath,
  matchesAnyGlob,
  remoteAllowedForInterface,
  hostAllowed,
  normalizeEvent,
  originAllowed,
} = require("./bridge-server.cjs");

function requestServer(address, { path, method = "GET", headers = {}, body = "" }) {
  return new Promise((resolve, reject) => {
    const request = http.request(
      {
        hostname: (address && address.address) || "127.0.0.1",
        port: address.port,
        path,
        method,
        headers,
      },
      (response) => {
        const chunks = [];
        response.on("data", (chunk) => chunks.push(chunk));
        response.on("end", () =>
          resolve({
            body: Buffer.concat(chunks).toString("utf8"),
            headers: response.headers,
            status: response.statusCode,
          }),
        );
      },
    );
    request.on("error", reject);
    request.end(body);
  });
}

test("normalizes state and clamps audio level events", () => {
  const state = {
    activity: "speaking",
    microphoneMuted: false,
    outputMuted: false,
    phase: "active",
  };
  assert.deepEqual(normalizeEvent({ type: "state", state }), { type: "state", state });
  assert.deepEqual(normalizeEvent({ type: "audio-level", level: 4 }), {
    type: "audio-level",
    level: 1,
  });
  assert.deepEqual(normalizeEvent({ type: "animation", animation: "DANCE" }), {
    type: "animation",
    animation: "DANCE",
  });
  assert.deepEqual(normalizeEvent({ type: "animation", animation: "HAPPY" }), {
    type: "animation",
    animation: "HAPPY",
  });
  assert.deepEqual(normalizeEvent({ type: "animation", animation: "FINGER_GUN" }), {
    type: "animation",
    animation: "FINGER_GUN",
  });
  assert.deepEqual(normalizeEvent({ type: "animation", animation: "FILE:custom-anim.vrma" }), {
    type: "animation",
    animation: "FILE:custom-anim.vrma",
  });
  assert.deepEqual(normalizeEvent({ type: "animation", animation: "FILE:anim-name_01.vrma" }), {
    type: "animation",
    animation: "FILE:anim-name_01.vrma",
  });
  assert.equal(normalizeEvent({ type: "animation", animation: "FILE:../x.vrma" }), null);
  assert.equal(normalizeEvent({ type: "animation", animation: "FILE:/etc/passwd" }), null);
  assert.equal(normalizeEvent({ type: "animation", animation: "CELEBRATE" }), null);
  assert.equal(normalizeEvent({ type: "animation", animation: "UNKNOWN" }), null);
  assert.equal(normalizeEvent({ type: "state", state: { phase: "wat" } }), null);
});

test("only accepts supported app and local webview origins", () => {
  assert.equal(originAllowed("http://127.0.0.1:5175"), true);
  assert.equal(originAllowed("http://localhost:5175"), true);
  assert.equal(originAllowed("codex-app://codex"), true);
  assert.equal(originAllowed(""), false);
  assert.equal(originAllowed("null"), false);
  assert.equal(originAllowed("https://example.com"), false);
  assert.equal(originAllowed("codex://settings"), false);
  assert.equal(originAllowed("http://127.0.0.1:94460"), false);
  assert.equal(originAllowed("http://localhost:94460"), false);
  assert.equal(originAllowed("http://127.0.0.1:65536"), false);
  assert.equal(originAllowed("http://127.0.0.1:0"), false);
  assert.equal(originAllowed("http://127.0.0.1:080"), false);
  assert.equal(originAllowed(undefined), true);
});

test("only accepts loopback Host headers", () => {
  assert.equal(hostAllowed("127.0.0.1:47931"), true);
  assert.equal(hostAllowed("localhost:47931"), true);
  assert.equal(hostAllowed("[::1]:47931"), true);
  assert.equal(hostAllowed("desk.example"), false);
  assert.equal(hostAllowed("127.0.0.1.example"), false);
  assert.equal(hostAllowed(undefined), false);
});

test("bridge rejects a non-loopback Host header", async (context) => {
  const bridge = createBridgeServer({ port: 0, onEvent: () => {} });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const response = await requestServer(address, {
    path: "/health",
    headers: { host: "desk.example" },
  });

  assert.equal(response.status, 403);
});

test("bridge accepts a valid native adapter state event", async (context) => {
  const events = [];
  const bridge = createBridgeServer({ port: 0, onEvent: (event) => events.push(event) });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const body = JSON.stringify({
    type: "state",
    state: {
      activity: "listening",
      microphoneMuted: false,
      outputMuted: false,
      phase: "active",
    },
  });
  const response = await requestServer(address, {
    path: "/events",
    method: "POST",
    headers: {
      "content-type": "application/json",
      "content-length": Buffer.byteLength(body),
    },
    body,
  });

  assert.equal(response.status, 202);
  assert.equal(events.length, 1);
  assert.equal(events[0].state.phase, "active");
});

test("bridge routes only valid local JSON requests to MCP", async (context) => {
  const bodies = [];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    mcpHandler: (_request, response, body) => {
      bodies.push(body);
      response.writeHead(200, { "content-type": "application/json" });
      response.end('{"ok":true}');
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const accepted = await requestServer(address, {
    path: "/mcp",
    method: "POST",
    headers: { "content-type": "application/json" },
    body: '{"jsonrpc":"2.0"}',
  });
  const blockedOrigin = await requestServer(address, {
    path: "/mcp",
    method: "POST",
    headers: {
      "content-type": "application/json",
      origin: "https://example.com",
    },
    body: "{}",
  });
  const unsupportedMethod = await requestServer(address, {
    path: "/mcp",
  });
  const invalidJson = await requestServer(address, {
    path: "/mcp",
    method: "POST",
    headers: { "content-type": "application/json" },
    body: "{",
  });
  const oversized = await requestServer(address, {
    path: "/mcp",
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ value: "x".repeat(64 * 1024) }),
  });

  assert.equal(accepted.status, 200);
  assert.equal(blockedOrigin.status, 403);
  assert.equal(unsupportedMethod.status, 405);
  assert.equal(unsupportedMethod.headers.allow, "POST");
  assert.equal(invalidJson.status, 400);
  assert.equal(JSON.parse(invalidJson.body).error.code, -32700);
  assert.equal(oversized.status, 413);
  assert.deepEqual(bodies, [{ jsonrpc: "2.0" }]);
});

test("decision reads: hosted web surfaces may read, strangers may not", () => {
  assert.equal(decisionsReadOriginAllowed("https://aitherium.com"), true);
  assert.equal(decisionsReadOriginAllowed("https://www.aitherium.com"), true);
  assert.equal(decisionsReadOriginAllowed("http://127.0.0.1:5173"), true); // local dev keeps bridge trust
  assert.equal(decisionsReadOriginAllowed(undefined), true); // overlay's own null origin
  assert.equal(decisionsReadOriginAllowed("https://evil.example"), false);
  assert.equal(decisionsReadOriginAllowed("https://aitherium.com.evil.example"), false);
});

test("bridge serves the decision queue read-only to an allowed origin", async (context) => {
  const cards = [{ id: "d-1", title: "A real ask", urgency: "high", createdAt: 1 }];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    decisionsProvider: () => cards,
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const ok = await requestServer(address, {
    path: "/decisions",
    headers: { origin: "https://aitherium.com" },
  });
  assert.equal(ok.status, 200);
  assert.equal(ok.headers["access-control-allow-origin"], "https://aitherium.com");
  assert.deepEqual(JSON.parse(ok.body), { decisions: cards, count: 1 });

  const denied = await requestServer(address, {
    path: "/decisions",
    headers: { origin: "https://evil.example" },
  });
  assert.equal(denied.status, 403);

  const mutated = await requestServer(address, {
    path: "/decisions",
    method: "POST",
    headers: { origin: "https://aitherium.com" },
    body: "{}",
  });
  assert.equal(mutated.status, 405, "the bridge must never accept a decision WRITE");
});

test("an async provider's {source, stale} rides through, and /needs-you serves its own list", async (context) => {
  const cred = { id: "d-cred", kind: "credential", secretName: "X" };
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    decisionsProvider: async () => ({ decisions: [cred, { id: "d-2" }], source: "daemon", stale: false }),
    needsYouProvider: async () => ({ decisions: [cred], source: "local", stale: true, error: "daemon HTTP 0" }),
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const all = JSON.parse((await requestServer(address, { path: "/decisions" })).body);
  assert.equal(all.count, 2);
  assert.equal(all.source, "daemon");
  assert.equal(all.stale, false);
  const ny = await requestServer(address, { path: "/needs-you", headers: { origin: "https://aitherium.com" } });
  assert.equal(ny.status, 200);
  const body = JSON.parse(ny.body);
  assert.equal(body.needs_you[0].id, "d-cred");
  assert.equal(body.count, 1);
  assert.equal(body.stale, true, "a local fallback is LABELLED stale");
  const rejected = createBridgeServer({ port: 0, onEvent: () => {}, decisionsProvider: () => Promise.reject(new Error("x")) });
  const addr2 = await rejected.listen();
  context.after(() => rejected.close());
  const r = JSON.parse((await requestServer(addr2, { path: "/decisions" })).body);
  assert.deepEqual([r.count, r.stale], [0, true], "a rejected provider is an empty STALE queue, never a 500");
  assert.equal((await requestServer(addr2, { path: "/needs-you" })).status, 404, "no needs-you provider = no route");
});

test("a throwing decisions provider answers an empty queue, never a 500", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    decisionsProvider: () => {
      throw new Error("store unreadable");
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, {
    path: "/decisions",
    headers: { origin: "https://aitherium.com" },
  });
  assert.equal(res.status, 200);
  assert.deepEqual(JSON.parse(res.body), { decisions: [], count: 0 });
});

test("without a provider the route is absent (404), not an empty success", async (context) => {
  const bridge = createBridgeServer({ port: 0, onEvent: () => {} });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, {
    path: "/decisions",
    headers: { origin: "https://aitherium.com" },
  });
  assert.equal(res.status, 404);
});

function wakeSnapshot(overrides = {}) {
  return {
    source: "daemon",
    stale_since: null,
    installed: true,
    schema: 2,
    migration: null,
    failing: 1,
    disabled: 0,
    running: 1,
    last_tick_at: "2026-09-18T07:41:00+00:00",
    clock_stale: false,
    error: null,
    wakes: [
      { name: "nightly-sync", enabled: true, lastState: "failure", lastReason: "exit 1", consecutiveFailures: 3, running: false },
      { name: "hourly-probe", enabled: true, lastState: "running", lastReason: "", consecutiveFailures: 0, running: true },
    ],
    ...overrides,
  };
}

test("bridge serves the wake list read-only, clock liveness included", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    wakesProvider: () => wakeSnapshot(),
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const ok = await requestServer(address, {
    path: "/wakes",
    headers: { origin: "https://aitherium.com" },
  });
  assert.equal(ok.status, 200);
  assert.equal(ok.headers["access-control-allow-origin"], "https://aitherium.com");
  const body = JSON.parse(ok.body);
  assert.equal(body.count, 2);
  assert.equal(body.failing, 1);
  assert.equal(body.running, 1);
  assert.equal(body.source, "daemon");
  assert.equal(body.stale_since, null);
  // Without these a green job list reads as healthy while the scheduler is dead.
  assert.equal(body.clock_stale, false);
  assert.equal(body.last_tick_at, "2026-09-18T07:41:00+00:00");
  assert.equal(body.wakes[0].lastReason, "exit 1");

  const preflight = await requestServer(address, {
    path: "/wakes",
    method: "OPTIONS",
    headers: { origin: "https://aitherium.com" },
  });
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers["access-control-allow-methods"], "GET, OPTIONS");
});

test("a stale wake snapshot keeps its age and says it is not live", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    wakesProvider: () => wakeSnapshot({ source: "stale", stale_since: 1700000000000, error: "daemon unreachable" }),
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, { path: "/wakes" });
  assert.equal(res.status, 200);
  const body = JSON.parse(res.body);
  assert.equal(body.source, "stale");
  assert.equal(body.stale_since, 1700000000000);
  assert.equal(body.error, "daemon unreachable");
});

test("the wake route never accepts a WRITE and refuses a foreign origin", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    wakesProvider: () => wakeSnapshot(),
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  // Mutations belong to the harness daemon (bearer + entitlement + argv
  // control). A second mutating door here would be a rival window.
  const mutated = await requestServer(address, {
    path: "/wakes",
    method: "POST",
    headers: { origin: "https://aitherium.com" },
    body: "{}",
  });
  assert.equal(mutated.status, 405, "the bridge must never accept a wake WRITE");

  const denied = await requestServer(address, {
    path: "/wakes",
    headers: { origin: "https://evil.example" },
  });
  assert.equal(denied.status, 403);

  const offHost = await requestServer(address, {
    path: "/wakes",
    headers: { host: "example.com" },
  });
  assert.equal(offHost.status, 403, "loopback Host only");
});

test("a throwing wakes provider answers an empty list with a reason, never a 500", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    wakesProvider: () => {
      throw new Error("main is mid-restart");
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, { path: "/wakes" });
  assert.equal(res.status, 200);
  const body = JSON.parse(res.body);
  assert.deepEqual(body.wakes, []);
  assert.equal(body.count, 0);
  assert.equal(body.error, "unavailable");
  assert.equal(body.source, "none");
});

test("without a wakes provider the route is absent (404), not an empty success", async (context) => {
  const bridge = createBridgeServer({ port: 0, onEvent: () => {} });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, { path: "/wakes" });
  assert.equal(res.status, 404);
});

test("command route: GET /command/history returns history from handler", async (context) => {
  const mockHistory = [
    { id: "1", text: "test1", reply: "ok1" },
    { id: "2", text: "test2", reply: "ok2" },
  ];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    commandHandler: (req) => {
      if (req.action === "history") return mockHistory;
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, {
    path: "/command/history?limit=50",
    method: "GET",
  });
  assert.equal(res.status, 200);
  const body = JSON.parse(res.body);
  assert.deepEqual(body.history, mockHistory);
});

test("command route: POST /command sends text and returns result within 25s", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "test-token",
    commandHandler: async (req) => {
      if (req.action === "send") {
        return {
          ok: true,
          id: "test-id",
          reply: `Processed: ${req.text}`,
          kind: "agent",
        };
      }
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, {
    path: "/command",
    method: "POST",
    body: JSON.stringify({ text: "hello" }),
    headers: { "content-type": "application/json", authorization: "Bearer test-token" },
  });
  assert.equal(res.status, 200);
  const body = JSON.parse(res.body);
  assert.equal(body.ok, true);
  assert.match(body.reply, /Processed: hello/);
});

test("command route: rejects non-loopback origin", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    commandHandler: () => ({}),
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, {
    path: "/command/history",
    headers: { origin: "https://example.com" },
  });
  assert.equal(res.status, 403);
});

test("command route: 404 without handler", async (context) => {
  const bridge = createBridgeServer({ port: 0, onEvent: () => {} });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, { path: "/command/history" });
  assert.equal(res.status, 404);
});

// ---- bearer on mutators (2026-09-08) ------------------------------------------
// Host+Origin alone let any local process stop ~200 containers. The mutating
// routes now need the awdk daemon's bearer; reads and window-raises do not.

function fleetBridge(context, extra = {}) {
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "test-token",
    fleetHandler: (verb) => ({ ok: true, verb }),
    commandHandler: async (req) => (req.action === "send" ? { ok: true, id: "c1", reply: "PONG" } : null),
    ...extra,
  });
  context.after(() => bridge.close());
  return bridge.listen();
}

test("bearer: POST /fleet/down without a bearer is 401, never a stopped fleet", async (context) => {
  const address = await fleetBridge(context);
  const none = await requestServer(address, { path: "/fleet/down", method: "POST" });
  assert.equal(none.status, 401);
  assert.match(none.headers["www-authenticate"] || "", /Bearer/);
  assert.equal(JSON.parse(none.body).ok, false);
  const wrong = await requestServer(address, {
    path: "/fleet/down",
    method: "POST",
    headers: { authorization: "Bearer test-tokem" },
  });
  assert.equal(wrong.status, 401);
  const basic = await requestServer(address, {
    path: "/fleet/down",
    method: "POST",
    headers: { authorization: "Basic dGVzdC10b2tlbg==" },
  });
  assert.equal(basic.status, 401);
});

test("review of #96: POST /swarm needs the bearer (a null Origin is not a credential); GET /swarm stays a read", async (context) => {
  const seen = [];
  const address = await fleetBridge(context, { swarmHandler: async (req) => { seen.push(req.action); return { ok: true, action: req.action }; } });
  const body = JSON.stringify({ action: "view" });
  const none = await requestServer(address, { path: "/swarm", method: "POST", headers: { "content-type": "application/json" }, body });
  assert.equal(none.status, 401);
  const wrong = await requestServer(address, { path: "/swarm", method: "POST", headers: { "content-type": "application/json", authorization: "Bearer nope" }, body });
  assert.equal(wrong.status, 401);
  assert.deepEqual(seen, [], "nothing reached the swarm");
  const ok = await requestServer(address, { path: "/swarm", method: "POST", headers: { "content-type": "application/json", authorization: "Bearer test-token" }, body });
  assert.equal(ok.status, 200);
  assert.deepEqual(seen, ["view"]);
  const read = await requestServer(address, { path: "/swarm" });
  assert.equal(read.status, 200);
});

test("bearer: the right bearer reaches the fleet handler", async (context) => {
  const address = await fleetBridge(context);
  const ok = await requestServer(address, {
    path: "/fleet/down",
    method: "POST",
    headers: { authorization: "bearer test-token" }, // scheme is case-insensitive
  });
  assert.equal(ok.status, 200);
  assert.deepEqual(JSON.parse(ok.body), { ok: true, verb: "down" });
});

test("GET /fleet/status?maxAgeMs=0 reaches the handler as fresh; a bare status does not", async (context) => {
  const seen = [];
  const address = await fleetBridge(context, {
    fleetHandler: (verb, opts) => { seen.push({ verb, fresh: !!opts?.fresh }); return { ok: true, verb }; },
  });
  assert.equal((await requestServer(address, { path: "/fleet/status" })).status, 200);
  assert.equal((await requestServer(address, { path: "/fleet/status?maxAgeMs=0" })).status, 200);
  assert.equal((await requestServer(address, { path: "/fleet/status?fresh=1" })).status, 200);
  assert.equal((await requestServer(address, { path: "/fleet/status?maxAgeMs=5000" })).status, 200);
  assert.deepEqual(seen, [
    { verb: "status", fresh: false },
    { verb: "status", fresh: true },
    { verb: "status", fresh: true },
    { verb: "status", fresh: false },
  ]);
});

test("bearer: GET /fleet/status and POST /fleet/open stay open on loopback", async (context) => {
  const address = await fleetBridge(context);
  const status = await requestServer(address, { path: "/fleet/status" });
  assert.equal(status.status, 200);
  const open = await requestServer(address, { path: "/fleet/open", method: "POST" });
  assert.equal(open.status, 200);
  assert.equal(JSON.parse(open.body).verb, "open");
});

test("bearer: POST /command needs it; history and open do not", async (context) => {
  const address = await fleetBridge(context);
  const denied = await requestServer(address, {
    path: "/command",
    method: "POST",
    body: JSON.stringify({ text: "fleet down" }),
    headers: { "content-type": "application/json" },
  });
  assert.equal(denied.status, 401);
  const allowed = await requestServer(address, {
    path: "/command",
    method: "POST",
    body: JSON.stringify({ text: "ping" }),
    headers: { "content-type": "application/json", authorization: "Bearer test-token" },
  });
  assert.equal(allowed.status, 200);
  assert.equal(JSON.parse(allowed.body).reply, "PONG");
  const history = await requestServer(address, { path: "/command/history" });
  assert.equal(history.status, 200);
});

test("bearer: no token configured fails CLOSED (503), not open", async (context) => {
  const address = await fleetBridge(context, { bridgeToken: null });
  const down = await requestServer(address, {
    path: "/fleet/down",
    method: "POST",
    headers: { authorization: "Bearer anything" },
  });
  assert.equal(down.status, 503);
  assert.match(JSON.parse(down.body).error, /no bridge token/);
  const status = await requestServer(address, { path: "/fleet/status" });
  assert.equal(status.status, 200);
});

test("bearer: token resolves env first, then ~/.aither/harness_token, else null", () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "desk-bridge-token-"));
  try {
    assert.equal(readBridgeToken({ env: {}, home }), null);
    fs.mkdirSync(path.join(home, ".aither"));
    fs.writeFileSync(path.join(home, ".aither", "harness_token"), "  from-file \n");
    assert.equal(readBridgeToken({ env: {}, home }), "from-file");
    assert.equal(readBridgeToken({ env: { AITHER_HARNESS_TOKEN: " from-env " }, home }), "from-env");
    fs.writeFileSync(path.join(home, ".aither", "harness_token"), "\n");
    assert.equal(readBridgeToken({ env: {}, home }), null); // blank file is no token
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test("bearer: bearerOk is exact and never matches an empty or whitespace token", () => {
  const req = (authorization) => ({ headers: authorization ? { authorization } : {} });
  assert.equal(bearerOk(req("Bearer abc"), "abc"), true);
  assert.equal(bearerOk(req("bearer abc"), "abc"), true);
  assert.equal(bearerOk(req("Bearer\tabc"), "abc"), false);
  assert.equal(bearerOk(req("Bearer  abc"), "abc"), false);
  assert.equal(bearerOk(req("Bearer abc "), "abc"), false);
  assert.equal(bearerOk(req("Bearer abc\t"), "abc"), false);
  assert.equal(bearerOk(req("Bearer abcd"), "abc"), false);
  assert.equal(bearerOk(req("Bearer ab"), "abc"), false);
  assert.equal(bearerOk(req("Bearer "), ""), false);
  assert.equal(bearerOk(req("Bearer   "), "   "), false);
  assert.equal(bearerOk(req(undefined), "abc"), false);
  assert.equal(bearerOk(req("Bearer abc"), null), false);
  assert.equal(bearerOk(req("Bearer null"), null), false);
  assert.equal(bearerOk(req("Bearer 123"), 123), false);
});

test("copilot-session: requires bearer auth, preserves Origin 403, normalizes query string, and fails closed", async (context) => {
  const secret = {
    authenticated: true,
    token: "secret-copilot-tok",
    adk_token: "secret-adk-tok",
    harness_token: "secret-harness-tok",
  };
  let providerCalls = 0;
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "bridge-secret-123",
    copilotSessionProvider: async () => {
      providerCalls += 1;
      return secret;
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const probeA = await requestServer(address, { path: "/api/copilot-session" });
  assert.equal(probeA.status, 401);
  assert.equal(probeA.body.includes("secret-"), false);

  const probeQuery = await requestServer(address, { path: "/api/copilot-session?bypass=1" });
  assert.equal(probeQuery.status, 401);
  assert.equal(probeQuery.body.includes("secret-"), false);

  const probeB = await requestServer(address, {
    path: "/api/copilot-session",
    headers: { authorization: "Bearer wrong-tok" },
  });
  assert.equal(probeB.status, 401);
  assert.equal(probeB.body.includes("secret-"), false);

  const probeTabBearer = await requestServer(address, {
    path: "/api/copilot-session",
    headers: { authorization: "Bearer\tbridge-secret-123" },
  });
  assert.equal(probeTabBearer.status, 401);
  assert.equal(probeTabBearer.body.includes("secret-"), false);
  assert.equal(providerCalls, 0);

  for (const badOrigin of [
    "https://evil.example",
    "http://127.0.0.1:47931.evil.com",
    "http://127.0.0.1:94460",
    "http://localhost:94460",
    "http://127.0.0.1:0",
    "http://127.0.0.1:9999",
    "null",
    "",
  ]) {
    const blocked = await requestServer(address, {
      path: "/api/copilot-session",
      headers: {
        origin: badOrigin,
        authorization: "Bearer bridge-secret-123",
      },
    });
    assert.equal(blocked.status, 403, `expected 403 for Origin=${JSON.stringify(badOrigin)}`);
    assert.equal(blocked.body.includes("secret-"), false);
  }
  assert.equal(providerCalls, 0);

  // /copilot/* non-session paths must also reject empty Origin and out-of-range TCP ports.
  for (const badAssetOrigin of ["", "http://127.0.0.1:94460", "http://localhost:94460"]) {
    const blockedAsset = await requestServer(address, {
      path: "/copilot/sidepanel.html",
      headers: { origin: badAssetOrigin },
    });
    assert.equal(blockedAsset.status, 403, `expected 403 on /copilot/* for Origin=${JSON.stringify(badAssetOrigin)}`);
  }

  const probeMethod = await requestServer(address, {
    path: "/api/copilot-session",
    method: "POST",
    headers: { authorization: "Bearer bridge-secret-123" },
  });
  assert.equal(probeMethod.status, 405);

  const probeD = await requestServer(address, {
    path: "/api/copilot-session",
    headers: { authorization: "Bearer bridge-secret-123" },
  });
  assert.equal(probeD.status, 200);
  assert.deepEqual(JSON.parse(probeD.body), secret);
  assert.equal(providerCalls, 1);

  for (const goodOrigin of [
    "http://127.0.0.1:47931",
    "http://127.0.0.1:9446",
    `http://127.0.0.1:${address.port}`,
  ]) {
    const allowed = await requestServer(address, {
      path: "/api/copilot-session",
      headers: {
        origin: goodOrigin,
        authorization: "Bearer bridge-secret-123",
      },
    });
    assert.equal(allowed.status, 200, `expected 200 for Origin=${goodOrigin}`);
    assert.deepEqual(JSON.parse(allowed.body), secret);
  }
  assert.equal(providerCalls, 4);

  const noTokenBridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: null,
    copilotSessionProvider: async () => secret,
  });
  const addr2 = await noTokenBridge.listen();
  context.after(() => noTokenBridge.close());

  const probeE = await requestServer(addr2, { path: "/api/copilot-session" });
  assert.equal(probeE.status, 503);
  assert.equal(probeE.body.includes("secret-"), false);

  const probeE2 = await requestServer(addr2, {
    path: "/api/copilot-session",
    headers: { authorization: "Bearer null" },
  });
  assert.equal(probeE2.status, 503);
  assert.equal(probeE2.body.includes("secret-"), false);

  const wsTokenBridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "   ",
    copilotSessionProvider: async () => secret,
  });
  const addr3 = await wsTokenBridge.listen();
  context.after(() => wsTokenBridge.close());

  const probeWs = await requestServer(addr3, {
    path: "/api/copilot-session",
    headers: { authorization: "Bearer    " },
  });
  assert.equal(probeWs.status, 503);
  assert.equal(probeWs.body.includes("secret-"), false);
});

// ---- the two desktop surfaces (2026-09-08) --------------------------------------

test("desktop routes: POST /desktop/overlay|app raise a window with no bearer, GET /desktop/status reads, unknown surface is 404", async (context) => {
  const opened = [];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "test-token",
    desktopHandler: (mode) => {
      opened.push(mode);
      return { ok: true, opened: mode === "status" ? null : mode, overlay: { open: mode === "overlay" }, app: { open: mode === "app" } };
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const app = await requestServer(address, { path: "/desktop/app", method: "POST" });
  assert.equal(app.status, 200);
  assert.equal(JSON.parse(app.body).opened, "app");
  const overlay = await requestServer(address, { path: "/desktop/overlay", method: "POST" });
  assert.equal(overlay.status, 200);
  const status = await requestServer(address, { path: "/desktop/status" });
  assert.equal(status.status, 200);
  assert.deepEqual(opened, ["app", "overlay", "status"]);
  const unknown = await requestServer(address, { path: "/desktop/taskbar", method: "POST" });
  assert.equal(unknown.status, 404);
  assert.match(JSON.parse(unknown.body).error, /overlay \| app/);
  const wrongMethod = await requestServer(address, { path: "/desktop/app" });
  assert.equal(wrongMethod.status, 405);
  const denied = await requestServer(address, { path: "/desktop/app", method: "POST", headers: { origin: "https://evil.example" } });
  assert.equal(denied.status, 403);
});

test("desktop routes: absent without a handler (404), never an empty success", async (context) => {
  const bridge = createBridgeServer({ port: 0, onEvent: () => {}, bridgeToken: "t" });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  assert.equal((await requestServer(address, { path: "/desktop/status" })).status, 404);
});

// ── awconnect: the pinned extension origin reaches the desk surfaces only ──
const PINNED_EXT = "chrome-extension://hlmfknhcfhjjngckfpacgleffckpmphe";
const STORE_EXT = "chrome-extension://peeojgjhjficedkncdejbfnacooodbak";
const OTHER_EXT = "chrome-extension://abcdefghijklmnopabcdefghijklmnop";

test("awconnect: the Web Store install is trusted too, an unknown extension is not", async (context) => {
  const events = [];
  const spoken = [];
  const address = await extBridge(context, events, spoken);
  assert.equal((await postJson(address, "/speak", STORE_EXT, { text: "from the store build" })).status, 200);
  assert.equal((await postJson(address, "/speak", OTHER_EXT, { text: "x" })).status, 403);
  assert.equal(spoken.length, 1);
});

async function extBridge(context, events, spoken) {
  const bridge = createBridgeServer({
    host: "127.0.0.1",
    port: 0,
    onEvent: (event) => events.push(event),
    bridgeToken: "test-token",
    fleetHandler: (verb) => ({ ok: true, verb }),
    commandHandler: async () => ({ ok: true, id: "c1", reply: "PONG" }),
    speakHandler: async (req) => { spoken.push(req); return { ok: true }; },
    desktopHandler: (mode) => ({ ok: true, mode }),
    decisionsProvider: () => [{ id: "d-2345" }],
  });
  context.after(() => bridge.close());
  return bridge.listen();
}

function postJson(address, path, origin, body) {
  return requestServer(address, {
    path,
    method: "POST",
    headers: { origin, "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

test("awconnect: the pinned extension origin may /speak and post /events", async (context) => {
  const events = [];
  const spoken = [];
  const address = await extBridge(context, events, spoken);
  const speak = await postJson(address, "/speak", PINNED_EXT, { text: "hello from the browser" });
  assert.equal(speak.status, 200);
  assert.equal(spoken[0].text, "hello from the browser");
  const page = await postJson(address, "/events", PINNED_EXT, {
    type: "page", url: "https://example.com/a", title: "A", selection: "x".repeat(5000),
  });
  assert.equal(page.status, 202);
  assert.equal(events[0].type, "awconnect.page");
  assert.equal(events[0].selection.length, 4000);
  const react = await postJson(address, "/events", PINNED_EXT, { type: "react", emotion: "happy" });
  assert.equal(react.status, 202);
  assert.deepEqual([events[1].type, events[1].animation], ["animation", "HAPPY"]);
  const decisions = await requestServer(address, { path: "/decisions", headers: { origin: PINNED_EXT } });
  assert.equal(decisions.status, 200);
  const desk = await requestServer(address, { path: "/desktop/status", headers: { origin: PINNED_EXT } });
  assert.equal(desk.status, 200);
});

test("awconnect: another extension id is refused on every desk surface", async (context) => {
  const events = [];
  const spoken = [];
  const address = await extBridge(context, events, spoken);
  assert.equal((await postJson(address, "/speak", OTHER_EXT, { text: "hi" })).status, 403);
  assert.equal((await postJson(address, "/events", OTHER_EXT, { type: "react", emotion: "happy" })).status, 404);
  assert.equal((await requestServer(address, { path: "/decisions", headers: { origin: OTHER_EXT } })).status, 403);
  assert.equal((await requestServer(address, { path: "/desktop/status", headers: { origin: OTHER_EXT } })).status, 403);
  assert.deepEqual([events.length, spoken.length], [0, 0]);
});

test("awconnect: fleet verbs and /command still refuse the extension without a bearer", async (context) => {
  const address = await extBridge(context, [], []);
  const down = await postJson(address, "/fleet/down", PINNED_EXT, {});
  assert.equal(down.status, 403);
  const cmd = await postJson(address, "/command", PINNED_EXT, { text: "stop everything" });
  assert.equal(cmd.status, 403);
  const status = await requestServer(address, { path: "/fleet/status", headers: { origin: PINNED_EXT } });
  assert.equal(status.status, 403);
});

// The context menu's Desk section: the extension lists the palette and runs one row.
// Pinned/Store extension origins yes; any other extension and any website no.
test("awconnect: the pinned extension may list and run the desk's palette commands", async (context) => {
  const runs = [];
  const bridge = createBridgeServer({
    host: "127.0.0.1",
    port: 0,
    onEvent: () => {},
    commandsHandler: {
      list: () => [{ id: "snip.region", label: "Snip a region", group: "capture" }],
      run: async (id, arg) => {
        runs.push([id, arg]);
        return { ok: true, id };
      },
    },
  });
  context.after(() => bridge.close());
  const address = await bridge.listen();

  const list = await requestServer(address, { path: "/commands", headers: { origin: PINNED_EXT } });
  assert.equal(list.status, 200);
  assert.deepEqual(JSON.parse(list.body).commands.map((command) => command.id), ["snip.region"]);
  assert.equal(
    (await requestServer(address, { path: "/commands", headers: { origin: STORE_EXT } })).status,
    200,
  );

  const run = await postJson(address, "/commands/run", PINNED_EXT, { id: "note.new", arg: "hello" });
  assert.equal(run.status, 200);
  assert.deepEqual(JSON.parse(run.body), { ok: true, id: "note.new" });
  assert.deepEqual(runs, [["note.new", "hello"]]);

  // A random extension is not "an extension": neither route opens for it.
  for (const origin of [OTHER_EXT, "https://evil.example"]) {
    assert.equal((await requestServer(address, { path: "/commands", headers: { origin } })).status, 403);
    assert.equal((await postJson(address, "/commands/run", origin, { id: "snip.region" })).status, 403);
  }
  // Loopback callers that send no Origin (awsh / `adk desk`) keep working, and a
  // refused origin never reaches the handler.
  assert.equal((await requestServer(address, { path: "/commands" })).status, 200);
  assert.deepEqual(runs, [["note.new", "hello"]]);
});

// Aither at the caret, from the browser: carries page text and spends the owner's model
// budget, so ONLY a pinned extension origin is accepted -- not loopback no-Origin callers.
function postBearer(address, route, origin, body) {
  return requestServer(address, { path: route, method: "POST", headers: { origin, "content-type": "application/json", authorization: `Bearer ${"A".repeat(43)}` }, body: JSON.stringify(body) });
}

test("assist: only a pinned AitherConnect origin reaches /assist/*; others and no-Origin are refused", async (context) => {
  const seen = [];
  const bridge = createBridgeServer({
    host: "127.0.0.1", port: 0, onEvent: () => {},
    assistHandler: async ({ route, body }) => { seen.push([route, body]); return { ok: true, route }; },
    assistAuth: (h) => h === `Bearer ${"A".repeat(43)}`,
  });
  context.after(() => bridge.close());
  const address = await bridge.listen();
  const ok = await postBearer(address, "/assist/run", PINNED_EXT, { verb: "rewrite" });
  assert.equal(ok.status, 200);
  assert.deepEqual(JSON.parse(ok.body), { ok: true, route: "run" });
  assert.equal((await postBearer(address, "/assist/suggest", STORE_EXT, { ctx: {} })).status, 200);
  for (const origin of [OTHER_EXT, "https://evil.example", "http://127.0.0.1:3000"]) {
    assert.equal((await postBearer(address, "/assist/run", origin, { verb: "write" })).status, 403, origin);
  }
  const noOrigin = await requestServer(address, { path: "/assist/run", method: "POST", headers: { "content-type": "application/json", authorization: `Bearer ${"A".repeat(43)}` }, body: "{}" });
  assert.equal(noOrigin.status, 403, "a no-Origin loopback caller is not trusted here, unlike /commands");
  assert.equal((await requestServer(address, { path: "/assist/run", headers: { origin: PINNED_EXT } })).status, 405);
  assert.equal((await postBearer(address, "/assist/bogus", PINNED_EXT, {})).status, 404);
  assert.deepEqual(seen.map((x) => x[0]), ["run", "suggest"], "a refused request never reaches the handler");
});

test("assist: a desk with no assist handler answers 404", async (context) => {
  const bridge = createBridgeServer({ host: "127.0.0.1", port: 0, onEvent: () => {} });
  context.after(() => bridge.close());
  const address = await bridge.listen();
  assert.equal((await postJson(address, "/assist/run", PINNED_EXT, {})).status, 404);
});

test("awconnect: a wildcard in AWDESK_TRUSTED_EXTENSION_IDS cannot widen the set", () => {
  const { extensionOriginAllowed, trustedExtensionOrigins } = require("./bridge-server.cjs");
  assert.equal(extensionOriginAllowed(PINNED_EXT, {}), true);
  assert.equal(extensionOriginAllowed(OTHER_EXT, {}), false);
  const env = { AWDESK_TRUSTED_EXTENSION_IDS: "*,chrome-extension://*" };
  assert.equal(trustedExtensionOrigins(env).size, 0);
  assert.equal(extensionOriginAllowed(PINNED_EXT, env), false);
});

test("awconnect: page events accept http(s) only and react refuses file clips", () => {
  assert.equal(normalizeEvent({ type: "page", url: "javascript:alert(1)" }), null);
  assert.equal(normalizeEvent({ type: "page", url: "file:///c:/x" }), null);
  assert.equal(normalizeEvent({ type: "react", animation: "FILE:evil.vrma" }), null);
  assert.equal(normalizeEvent({ type: "react", emotion: "__proto__" }), null);
});

test("/speak: a POLICY refusal (voice.muted) answers 409 with the reason; a dead voice service stays 502", async (context) => {
  // Measured 2026-10-14: the escalation ladder logged "desk did not speak (HTTP
  // 502)" for cards while the owner had muted the desk voice on purpose. A
  // muted desk is a decision, not an outage, and must not read as one.
  const verdicts = [
    { ok: false, refused: "policy", reason: "voice.muted (master mute)", captioned: true },
    { ok: false, reason: "voice service unavailable", captioned: true },
  ];
  const bridge = createBridgeServer({
    host: "127.0.0.1",
    port: 0,
    bridgeToken: "test-token",
    speakHandler: async () => verdicts.shift(),
  });
  context.after(() => bridge.close());
  const address = await bridge.listen();
  const muted = await postJson(address, "/speak", PINNED_EXT, { text: "a card is waiting" });
  assert.equal(muted.status, 409);
  assert.match(JSON.parse(muted.body).reason, /voice\.muted/);
  const down = await postJson(address, "/speak", PINNED_EXT, { text: "a card is waiting" });
  assert.equal(down.status, 502);
});

test("space verb route: bearer required, body reduced to node/verb/confirmed, answer verbatim", async (context) => {
  const seen = [];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "test-token",
    spaceVerbHandler: () => async (_event, payload) => {
      seen.push(payload);
      return { ok: true, result: { mode: "dgx", lanes: [] } };
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const body = JSON.stringify({ nodeId: "galaxy:dgx", verbId: "inference-status", confirmed: "true", argv: ["rm"] });
  const denied = await requestServer(address, { path: "/space/verb", method: "POST", body,
    headers: { "content-type": "application/json" } });
  assert.equal(denied.status, 401);
  assert.deepEqual(seen, []);
  const get = await requestServer(address, { path: "/space/verb", headers: { authorization: "Bearer test-token" } });
  assert.equal(get.status, 405);
  const ok = await requestServer(address, { path: "/space/verb", method: "POST", body,
    headers: { "content-type": "application/json", authorization: "Bearer test-token" } });
  assert.equal(ok.status, 200);
  assert.deepEqual(JSON.parse(ok.body), { ok: true, result: { mode: "dgx", lanes: [] } });
  // "true" is not true, and nothing beyond the three fields reaches the handler.
  assert.deepEqual(seen, [{ nodeId: "galaxy:dgx", verbId: "inference-status", confirmed: false }]);
});

test("space verb route: 404 until the console host wired the space handlers", async (context) => {
  const bridge = createBridgeServer({ port: 0, onEvent: () => {}, bridgeToken: "test-token",
    spaceVerbHandler: () => null });
  const address = await bridge.listen();
  context.after(() => bridge.close());
  const res = await requestServer(address, { path: "/space/verb", method: "POST", body: "{}",
    headers: { authorization: "Bearer test-token" } });
  assert.equal(res.status, 404);
});

test("detectWslHostInterfaces picks only Windows vEthernet (WSL) private IPv4 and never LAN/0.0.0.0", () => {
  const fakeIfaces = () => ({
    Ethernet: [{ address: "192.168.1.122", netmask: "255.255.255.0", family: "IPv4", internal: false }],
    "vEthernet (Default Switch)": [{ address: "172.24.80.1", netmask: "255.255.240.0", family: "IPv4", internal: false }],
    "vEthernet (WSL (Hyper-V firewall))": [
      { address: "fe80::1", netmask: "ffff:ffff:ffff:ffff::", family: "IPv6", internal: false },
      { address: "172.20.176.1", netmask: "255.255.240.0", family: "IPv4", internal: false },
    ],
    "Loopback Pseudo-Interface 1": [{ address: "127.0.0.1", netmask: "255.0.0.0", family: "IPv4", internal: true }],
  });

  // Auto-detects vEthernet (WSL ...) on win32 only
  const detected = detectWslHostInterfaces({ platform: "win32", networkInterfaces: fakeIfaces, env: {} });
  assert.deepEqual(detected, [{
    name: "vEthernet (WSL (Hyper-V firewall))",
    address: "172.20.176.1",
    netmask: "255.255.240.0",
  }]);
  assert.deepEqual(detectWslHostInterfaces({ platform: "linux", networkInterfaces: fakeIfaces, env: {} }), []);

  // Explicit opt-out and fail-closed non-private overrides
  assert.deepEqual(detectWslHostInterfaces({ platform: "win32", networkInterfaces: fakeIfaces, env: { DESK_BRIDGE_WSL_HOST: "off" } }), []);
  assert.deepEqual(detectWslHostInterfaces({ platform: "win32", networkInterfaces: fakeIfaces, env: { DESK_BRIDGE_WSL_HOST: "0.0.0.0" } }), []);
  assert.deepEqual(detectWslHostInterfaces({ platform: "win32", networkInterfaces: fakeIfaces, env: { DESK_BRIDGE_WSL_HOST: "8.8.8.8" } }), []);

  // Subnet + Host header enforcement
  assert.equal(isPrivateIpv4("172.20.176.1"), true);
  assert.equal(isPrivateIpv4("0.0.0.0"), false);
  assert.equal(ipInSubnet("172.20.176.68", "172.20.176.1", "255.255.240.0"), true);
  assert.equal(ipInSubnet("::ffff:172.20.176.68", "172.20.176.1", "255.255.240.0"), true);
  assert.equal(ipInSubnet("192.168.1.50", "172.20.176.1", "255.255.240.0"), false);
  assert.equal(remoteAllowedForInterface("172.20.176.68", detected[0]), true);
  assert.equal(remoteAllowedForInterface("192.168.1.50", detected[0]), false);
  assert.equal(hostAllowed("172.20.176.1:47931", new Set(["172.20.176.1"])), true);
  assert.equal(hostAllowed("172.20.176.1:47931"), false);
});

test(
  "WSL listener allows GET /health from WSL subnet and requires bearer on POST routes",
  { skip: process.platform === "darwin" ? "macOS lo0 only binds 127.0.0.1 without root ifconfig alias" : false },
  async (context) => {
  const ran = [];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    bridgeToken: "wsl-secret-token",
    wslHost: [{ name: "vEthernet (WSL)", address: "127.0.0.2", netmask: "255.0.0.0" }],
    commandsHandler: {
      list: () => [{ id: "desktop.overlay", label: "Overlay" }],
      run: async (id) => { ran.push(id); return { ok: true, id }; },
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const wslListeners = bridge.getWslListeners();
  assert.equal(wslListeners.length, 1);
  assert.equal(wslListeners[0].address, "127.0.0.2");
  assert.equal(wslListeners[0].port, address.port);

  const wslAddr = { address: "127.0.0.2", port: address.port };
  // GET /health works with bound WSL Host header
  const health = await requestServer(wslAddr, {
    path: "/health",
    headers: { host: `127.0.0.2:${address.port}` },
  });
  assert.equal(health.status, 200);
  const healthDoc = JSON.parse(health.body);
  assert.equal(healthDoc.ok, true);
  assert.deepEqual(healthDoc.wslHosts, ["127.0.0.2"]);

  // Foreign Host header on WSL listener is still rejected (403)
  const badHost = await requestServer(wslAddr, {
    path: "/health",
    headers: { host: "evil.example:47931" },
  });
  assert.equal(badHost.status, 403);

  // POST /commands/run over WSL listener WITHOUT bearer fails CLOSED (401)
  const body = JSON.stringify({ id: "desktop.overlay" });
  const unauthPost = await requestServer(wslAddr, {
    path: "/commands/run",
    method: "POST",
    headers: {
      host: `127.0.0.2:${address.port}`,
      "content-type": "application/json",
    },
    body,
  });
  assert.equal(unauthPost.status, 401);
  assert.deepEqual(ran, []);

  // POST /commands/run over WSL listener WITH bearer succeeds (200)
  const authPost = await requestServer(wslAddr, {
    path: "/commands/run",
    method: "POST",
    headers: {
      host: `127.0.0.2:${address.port}`,
      "content-type": "application/json",
      authorization: "Bearer wsl-secret-token",
    },
    body,
  });
  assert.equal(authPost.status, 200);
  assert.deepEqual(ran, ["desktop.overlay"]);
});

// ---- desk_gate.yaml + X-A2A-Peer / X-A2A-Grant enforcement (R3) ---------------

function writeTempGateFile(dir, name, content) {
  const filePath = path.join(dir, name);
  fs.writeFileSync(filePath, content, "utf8");
  return filePath;
}

test("readDeskGatePolicy: parses yaml.safe_dump subsets, comments, quotes, flow lists, empty block keys, and JSON", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-gate-parse-"));
  try {
    // Missing file -> fail-closed
    assert.deepEqual(readDeskGatePolicy(path.join(tmpDir, "missing.yaml")), {
      enabled: false,
      require_decision_card: true,
      allowed_peers: [],
      allowed_commands: [],
    });

    // Empty / comment-only -> fail-closed
    const emptyFile = writeTempGateFile(tmpDir, "empty.yaml", "   \n# just a comment\n");
    assert.deepEqual(readDeskGatePolicy(emptyFile), {
      enabled: false,
      require_decision_card: true,
      allowed_peers: [],
      allowed_commands: [],
    });

    // Malformed YAML / non-object JSON -> fail-closed
    for (const [idx, bad] of [
      "enabled: true\nallowed_commands: ['snip.*",
      "enabled: true\nallowed_peers: [dgx-spark",
      "- orphan-item",
      "not a mapping line",
      '["array", "not-object"]',
      "{broken json",
      "enabled: true\nallowed_peers: dgx-spark",
    ].entries()) {
      const badFile = writeTempGateFile(tmpDir, `bad-${idx}.yaml`, bad);
      assert.deepEqual(readDeskGatePolicy(badFile), {
        enabled: false,
        require_decision_card: true,
        allowed_peers: [],
        allowed_commands: [],
      }, `expected fail-closed for case ${idx}`);
    }

    // PyYAML yaml.safe_dump 0-indent block lists, quoted globs, inline comments, empty block keys
    const safeDumpYaml = writeTempGateFile(tmpDir, "safe_dump.yaml", [
      "# Generated by adk desk gate",
      "enabled: true # remote enabled",
      "require_decision_card: true",
      "allowed_peers:",
      "- dgx-spark # home spark",
      "- \"rtx5070-awnix0\"",
      "allowed_commands:",
      "- '*'",
      "- 'snip.*' # keep # inside quotes below:",
      "- \"note#1\"",
      "",
    ].join("\n"));
    assert.deepEqual(readDeskGatePolicy(safeDumpYaml), {
      enabled: true,
      require_decision_card: true,
      allowed_peers: ["dgx-spark", "rtx5070-awnix0"],
      allowed_commands: ["*", "snip.*", "note#1"],
    });

    // Empty block key immediately followed by next top-level key + flow lists
    const emptyBlockYaml = writeTempGateFile(tmpDir, "empty_block.yaml", [
      "enabled: true",
      "allowed_peers:",
      "allowed_commands: ['snip.*', \"desktop.overlay\"] # flow list",
      "require_decision_card: false",
    ].join("\n"));
    assert.deepEqual(readDeskGatePolicy(emptyBlockYaml), {
      enabled: true,
      require_decision_card: false,
      allowed_peers: [],
      allowed_commands: ["snip.*", "desktop.overlay"],
    });

    // Indented block lists + empty flow list []
    const indentedYaml = writeTempGateFile(tmpDir, "indented.yaml", [
      "enabled: true",
      "require_decision_card: false",
      "allowed_peers: []",
      "allowed_commands:",
      "  - 'snip.?'",
    ].join("\n"));
    assert.deepEqual(readDeskGatePolicy(indentedYaml), {
      enabled: true,
      require_decision_card: false,
      allowed_peers: [],
      allowed_commands: ["snip.?"],
    });

    // JSON object format
    const jsonGate = writeTempGateFile(tmpDir, "gate.json", JSON.stringify({
      enabled: true,
      require_decision_card: false,
      allowed_peers: ["dgx-spark"],
      allowed_commands: ["snip.*"],
    }));
    assert.deepEqual(readDeskGatePolicy(jsonGate), {
      enabled: true,
      require_decision_card: false,
      allowed_peers: ["dgx-spark"],
      allowed_commands: ["snip.*"],
    });

    // AWDESK_GATE_PATH env resolution
    assert.equal(
      resolveDeskGatePath({ env: { AWDESK_GATE_PATH: jsonGate }, home: tmpDir }),
      jsonGate,
    );
    assert.equal(
      readDeskGatePolicy(undefined, { env: { AWDESK_GATE_PATH: jsonGate }, home: tmpDir }).enabled,
      true,
    );

    // Glob matcher anchors ^...$ and escapes regex metacharacters like '.'
    assert.equal(matchesAnyGlob("snip.region", ["snip.*"]), true);
    assert.equal(matchesAnyGlob("snipXregion", ["snip.*"]), false);
    assert.equal(matchesAnyGlob("shell.exec", ["snip.*"]), false);
    assert.equal(matchesAnyGlob("a1", ["a?"]), true);
    assert.equal(matchesAnyGlob("a12", ["a?"]), false);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("desk gate: missing/empty/malformed desk_gate.yaml fails closed (403) without running command", async (context) => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-gate-missing-"));
  context.after(() => fs.rmSync(tmpDir, { recursive: true, force: true }));

  const ran = [];
  const missingPath = path.join(tmpDir, "missing.yaml");
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    deskGatePath: missingPath,
    commandsHandler: {
      list: () => [{ id: "snip.region", label: "Snip" }],
      run: async (id) => { ran.push(id); return { ok: true, id }; },
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  for (const [label, content] of [
    ["missing", null],
    ["empty", "\n"],
    ["malformed", "enabled: true\nallowed_commands: ['unclosed"],
  ]) {
    if (content !== null) fs.writeFileSync(missingPath, content, "utf8");
    const res = await requestServer(address, {
      path: "/commands/run",
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-a2a-peer": "dgx-spark",
        "x-a2a-grant": "grant-123",
      },
      body: JSON.stringify({ id: "snip.region" }),
    });
    assert.equal(res.status, 403, label);
    const doc = JSON.parse(res.body);
    assert.equal(doc.ok, false);
    assert.equal(doc.allowed, false);
    assert.equal(doc.requires_card, false);
    assert.equal(doc.peer_id, "dgx-spark");
    assert.equal(doc.command_id, "snip.region");
    assert.match(doc.error, /remote desktop gate is off/);
  }
  assert.deepEqual(ran, []);
});

test("desk gate: enabled:false denies even with X-A2A-Peer and X-A2A-Grant", async (context) => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-gate-off-"));
  context.after(() => fs.rmSync(tmpDir, { recursive: true, force: true }));
  const gatePath = writeTempGateFile(tmpDir, "desk_gate.yaml", [
    "enabled: false",
    "require_decision_card: false",
    "allowed_peers:",
    "- dgx-spark",
    "allowed_commands:",
    "- '*'",
  ].join("\n"));

  const ran = [];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    deskGatePath: gatePath,
    commandsHandler: {
      list: () => [],
      run: async (id) => { ran.push(id); return { ok: true, id }; },
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  const res = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-a2a-peer": "dgx-spark",
      "x-a2a-grant": "valid-grant",
    },
    body: JSON.stringify({ id: "snip.region" }),
  });
  assert.equal(res.status, 403);
  const doc = JSON.parse(res.body);
  assert.equal(doc.allowed, false);
  assert.equal(doc.requires_card, false);
  assert.equal(doc.peer_id, "dgx-spark");
  assert.equal(doc.command_id, "snip.region");
  assert.deepEqual(ran, []);
});

test("desk gate: enforces peer presence, allowed_peers, allowed_commands globs, and Decision Card grant", async (context) => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-gate-enforce-"));
  context.after(() => fs.rmSync(tmpDir, { recursive: true, force: true }));
  const gatePath = writeTempGateFile(tmpDir, "desk_gate.yaml", [
    "enabled: true",
    "require_decision_card: true",
    "allowed_peers:",
    "- dgx-spark",
    "allowed_commands:",
    "- 'snip.*'",
  ].join("\n"));

  const ran = [];
  const verifierCalls = [];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    deskGatePath: gatePath,
    grantVerifier: async (grant, meta) => {
      verifierCalls.push({ grant, peer: meta.peer, commandId: meta.commandId });
      if (grant === "throw-grant") throw new Error("boom");
      return grant === "good-grant";
    },
    commandsHandler: {
      list: () => [{ id: "snip.region", label: "Snip" }],
      run: async (id, arg) => { ran.push([id, arg]); return { ok: true, id }; },
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  // 1. X-A2A-Grant without X-A2A-Peer -> 403
  const noPeer = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: { "content-type": "application/json", "x-a2a-grant": "good-grant" },
    body: JSON.stringify({ id: "snip.region" }),
  });
  assert.equal(noPeer.status, 403);
  assert.deepEqual(JSON.parse(noPeer.body), {
    ok: false,
    allowed: false,
    requires_card: false,
    peer_id: "",
    command_id: "snip.region",
    error: "missing X-A2A-Peer on remote desktop request",
  });

  // 2. Blank X-A2A-Peer -> 403
  const blankPeer = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: { "content-type": "application/json", "x-a2a-peer": "   " },
    body: JSON.stringify({ id: "snip.region" }),
  });
  assert.equal(blankPeer.status, 403);
  assert.equal(JSON.parse(blankPeer.body).error, "missing X-A2A-Peer on remote desktop request");

  // 3. Unlisted peer -> 403
  const badPeer = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-a2a-peer": "rogue-node",
      "x-a2a-grant": "good-grant",
    },
    body: JSON.stringify({ id: "snip.region" }),
  });
  assert.equal(badPeer.status, 403);
  assert.equal(JSON.parse(badPeer.body).requires_card, false);
  assert.equal(JSON.parse(badPeer.body).error, "peer 'rogue-node' is not in allowed_peers");

  // 4. Unlisted command (glob 'snip.*' allows snip.region, denies shell.exec) -> 403
  const badCmd = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-a2a-peer": "dgx-spark",
      "x-a2a-grant": "good-grant",
    },
    body: JSON.stringify({ id: "shell.exec" }),
  });
  assert.equal(badCmd.status, 403);
  assert.equal(JSON.parse(badCmd.body).requires_card, false);
  assert.equal(JSON.parse(badCmd.body).command_id, "shell.exec");
  assert.equal(JSON.parse(badCmd.body).error, "command 'shell.exec' is not permitted by allowed_commands");

  // 5. require_decision_card: true without X-A2A-Grant -> 403 with requires_card: true
  const missingGrant = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-a2a-peer": "dgx-spark",
    },
    body: JSON.stringify({ id: "snip.region" }),
  });
  assert.equal(missingGrant.status, 403);
  assert.deepEqual(JSON.parse(missingGrant.body), {
    ok: false,
    allowed: false,
    requires_card: true,
    peer_id: "dgx-spark",
    command_id: "snip.region",
    error: "Decision Card approval required (missing X-A2A-Grant)",
  });

  // 6. grantVerifier reject and throw arms -> 403 with requires_card: true
  for (const badGrant of ["expired-grant", "throw-grant"]) {
    const rejected = await requestServer(address, {
      path: "/commands/run",
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-a2a-peer": "dgx-spark",
        "x-a2a-grant": badGrant,
      },
      body: JSON.stringify({ id: "snip.region" }),
    });
    assert.equal(rejected.status, 403);
    assert.equal(JSON.parse(rejected.body).requires_card, true);
    assert.match(JSON.parse(rejected.body).error, /Decision Card approval rejected/);
  }

  // 7. grantVerifier allow arm -> 200 and runs command
  const allowed = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-a2a-peer": "dgx-spark",
      "x-a2a-grant": "good-grant",
    },
    body: JSON.stringify({ id: "snip.region", arg: "primary" }),
  });
  assert.equal(allowed.status, 200);
  assert.deepEqual(JSON.parse(allowed.body), { ok: true, id: "snip.region" });
  assert.deepEqual(ran, [["snip.region", "primary"]]);
  assert.equal(verifierCalls.length, 3);
  assert.deepEqual(verifierCalls[2], { grant: "good-grant", peer: "dgx-spark", commandId: "snip.region" });

  // 8. Invalid / oversized JSON returns 400 / 413 uniformly
  const badJson = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: { "content-type": "application/json", "x-a2a-peer": "dgx-spark" },
    body: "{",
  });
  assert.equal(badJson.status, 400);
  const tooBig = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: { "content-type": "application/json", "x-a2a-peer": "dgx-spark" },
    body: JSON.stringify({ id: "snip.region", arg: "x".repeat(65 * 1024) }),
  });
  assert.equal(tooBig.status, 413);
});

test("desk gate: require_decision_card:false allows allowlisted peer+command without grant, and local callers without X-A2A-* remain unaffected", async (context) => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "desk-gate-nocard-"));
  context.after(() => fs.rmSync(tmpDir, { recursive: true, force: true }));
  const gatePath = writeTempGateFile(tmpDir, "desk_gate.yaml", [
    "enabled: true",
    "require_decision_card: false",
    "allowed_peers:",
    "- dgx-spark",
    "allowed_commands:",
    "- 'snip.*'",
  ].join("\n"));

  const ran = [];
  const bridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    env: { AWDESK_GATE_PATH: gatePath },
    commandsHandler: {
      list: () => [{ id: "snip.region", label: "Snip" }],
      run: async (id) => { ran.push(id); return { ok: true, id }; },
    },
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  // Remote peer + allowed command without X-A2A-Grant succeeds when require_decision_card: false
  const remoteNoCard = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-a2a-peer": "dgx-spark",
    },
    body: JSON.stringify({ id: "snip.region" }),
  });
  assert.equal(remoteNoCard.status, 200);

  // Flip gate off live on disk: local caller without X-A2A-* STILL succeeds (backward compatibility),
  // even for commands outside allowed_commands
  fs.writeFileSync(gatePath, "enabled: false\n", "utf8");
  const localRes = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ id: "shell.exec" }),
  });
  assert.equal(localRes.status, 200);
  assert.deepEqual(ran, ["snip.region", "shell.exec"]);

  // forceDeskGate: true enforces gate even without X-A2A-* headers
  const forcedBridge = createBridgeServer({
    port: 0,
    onEvent: () => {},
    deskGatePath: gatePath,
    forceDeskGate: true,
    commandsHandler: {
      list: () => [],
      run: async (id) => { ran.push(id); return { ok: true, id }; },
    },
  });
  const forcedAddr = await forcedBridge.listen();
  context.after(() => forcedBridge.close());
  const forcedRes = await requestServer(forcedAddr, {
    path: "/commands/run",
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ id: "shell.exec" }),
  });
  assert.equal(forcedRes.status, 403);
  assert.deepEqual(ran, ["snip.region", "shell.exec"]);
});

test("GAP-9 / GAP-10-4: /speak, /chrome/result, /browser/open, /console/open, /roster/capture return 400 on invalid JSON and 413 on oversized body", async (context) => {
  const bridge = createBridgeServer({
    host: "127.0.0.1",
    port: 0,
    onEvent: () => {},
    bridgeToken: "test-token",
    chromeBridge: { next: async () => null, result: () => false },
    browserHandler: (url) => ({ ok: true, opened: url }),
    consoleHandler: (pane) => ({ ok: true, pane }),
    rosterCaptureHandler: () => ({ ok: true }),
    speakHandler: async () => ({ ok: true }),
  });
  context.after(() => bridge.close());
  const address = await bridge.listen();
  const oversized = JSON.stringify({ pad: "x".repeat(65 * 1024) });

  for (const [route, headers] of [
    ["/speak", { origin: PINNED_EXT, "content-type": "application/json" }],
    ["/chrome/result", { origin: PINNED_EXT, "content-type": "application/json" }],
    ["/browser/open", { origin: PINNED_EXT, "content-type": "application/json" }],
    ["/console/open", { origin: PINNED_EXT, "content-type": "application/json" }],
    ["/roster/capture", { authorization: "Bearer test-token", "content-type": "application/json" }],
  ]) {
    const bad = await requestServer(address, { path: route, method: "POST", headers, body: "{bad" });
    assert.equal(bad.status, 400, `${route} invalid JSON`);
    const big = await requestServer(address, { path: route, method: "POST", headers, body: oversized });
    assert.equal(big.status, 413, `${route} oversized`);
  }
});

test("GAP-11-3: POST /chrome/next returns HTTP 500 JSON on rejection without unhandledRejection", async (context) => {
  let unhandled = 0;
  const onUnhandled = () => {
    unhandled += 1;
  };
  process.on("unhandledRejection", onUnhandled);
  context.after(() => process.off("unhandledRejection", onUnhandled));

  const bridge = createBridgeServer({
    host: "127.0.0.1",
    port: 0,
    onEvent: () => {},
    chromeBridge: {
      next: async () => {
        throw new Error("chrome poll boom");
      },
      result: () => true,
    },
  });
  context.after(() => bridge.close());
  const address = await bridge.listen();

  const res = await requestServer(address, {
    path: "/chrome/next",
    method: "POST",
    headers: { origin: PINNED_EXT },
  });
  assert.equal(res.status, 500);
  assert.deepEqual(JSON.parse(res.body), { ok: false, error: "chrome poll boom" });
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(unhandled, 0);
});

test("Windows/macOS awcopilot CORS preflight & panelMode on /health, /desktop/status, and /commands/run", async (context) => {
  let received = null;
  let mode = "desk";
  const bridge = createBridgeServer({
    host: "127.0.0.1",
    port: 0,
    onEvent: () => {},
    panelModeProvider: () => mode,
    desktopHandler: () => ({ ok: true, overlay: { open: false, visible: false } }),
    commandsHandler: {
      list: () => [{ id: "layout.detach-pane", label: "Detach" }],
      run: (id, arg) => {
        received = { id, arg };
        if (id === "layout.detach-pane") mode = arg === "panel:edge" ? "edge" : "float";
        if (id === "layout.attach-pane") mode = "desk";
        return { ok: true, mode };
      },
    },
  });
  context.after(() => bridge.close());
  const address = await bridge.listen();

  // Extension OPTIONS preflight + POST /commands/run passes CORS
  const preflight = await requestServer(address, {
    path: "/commands/run",
    method: "OPTIONS",
    headers: { origin: PINNED_EXT },
  });
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers["access-control-allow-origin"], PINNED_EXT);

  const edgeRun = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: { origin: PINNED_EXT, "content-type": "application/json" },
    body: JSON.stringify({ id: "layout.detach-pane", arg: "panel:edge" }),
  });
  assert.equal(edgeRun.status, 200);
  assert.equal(edgeRun.headers["access-control-allow-origin"], PINNED_EXT);
  assert.deepEqual(received, { id: "layout.detach-pane", arg: "panel:edge" });

  // /health reports live panelMode with CORS for trusted origin
  const health = await requestServer(address, {
    path: "/health",
    method: "GET",
    headers: { origin: PINNED_EXT },
  });
  assert.equal(health.status, 200);
  assert.equal(health.headers["access-control-allow-origin"], PINNED_EXT);
  assert.equal(JSON.parse(health.body).panelMode, "edge");

  // Untrusted foreign origin is rejected on /commands/run and gets no ACAO on /health
  const denied = await requestServer(address, {
    path: "/commands/run",
    method: "POST",
    headers: { origin: "https://evil.example", "content-type": "application/json" },
    body: JSON.stringify({ id: "layout.detach-pane", arg: "panel:edge" }),
  });
  assert.equal(denied.status, 403);

  const healthForeign = await requestServer(address, {
    path: "/health",
    method: "GET",
    headers: { origin: "https://evil.example" },
  });
  assert.equal(healthForeign.headers["access-control-allow-origin"], undefined);
});

test("browser-window computePanelModeBounds places Edge on right workArea and Float inset", () => {
  const { computePanelModeBounds } = require("./browser-window.cjs");
  const wa = { x: 0, y: 0, width: 1920, height: 1040 };
  const edge = computePanelModeBounds("edge", wa, null, null);
  assert.equal(edge.width, 440);
  assert.equal(edge.height, 1040);
  assert.equal(edge.x, 1480);
  assert.equal(edge.y, 0);

  const flt = computePanelModeBounds("float", wa, null, null, { fromEdge: true });
  assert.equal(flt.width, 460);
  assert.ok(flt.height >= 560 && flt.height <= 860);
  assert.equal(flt.x, 1920 - 460 - 48);
  assert.ok(flt.y >= 24);
  assert.notEqual(flt.x, edge.x);
});

test("first-party *.aitherium.com and openaw.org get CORS + PNA on /health and /business/status but stay blocked on /api/copilot-session", async (context) => {
  const bridge = createBridgeServer({
    port: 0,
    token: "secret-bridge-token",
    copilotSessionProvider: () => ({ authenticated: true, token: "copilot-secret" }),
  });
  const address = await bridge.listen();
  context.after(() => bridge.close());

  for (const allowed of ["https://aitherium.com", "https://app.aitherium.com", "https://openaw.org", "https://www.openaw.org"]) {
    const pre = await requestServer(address, {
      path: "/health",
      method: "OPTIONS",
      headers: { origin: allowed },
    });
    assert.equal(pre.status, 204);
    assert.equal(pre.headers["access-control-allow-origin"], allowed);
    assert.equal(pre.headers["access-control-allow-private-network"], "true");

    const biz = await requestServer(address, {
      path: "/business/status",
      method: "GET",
      headers: { origin: allowed },
    });
    assert.equal(biz.status, 200);
    assert.equal(biz.headers["access-control-allow-origin"], allowed);
    assert.equal(biz.headers["access-control-allow-private-network"], "true");

    const sess = await requestServer(address, {
      path: "/api/copilot-session",
      method: "GET",
      headers: { origin: allowed, authorization: "Bearer secret-bridge-token" },
    });
    assert.equal(sess.status, 403, `${allowed} must NOT access /api/copilot-session`);
  }

  const foreignBiz = await requestServer(address, {
    path: "/business/status",
    method: "GET",
    headers: { origin: "https://evil.example" },
  });
  assert.equal(foreignBiz.status, 403);
});

test("D2: /models/route, /os/state, /os/control, /quota, /edge/*, /swarms/* enforce 404/405/bearer and preserve VRM /swarm", async (context) => {
  // 1. Unconfigured handlers return 404 cleanly (test isolation)
  const bare = createBridgeServer({ port: 0, bridgeToken: "tok" });
  const bareAddr = await bare.listen();
  context.after(() => bare.close());
  for (const p of ["/models/route", "/os/state", "/quota", "/edge/status", "/swarms/telemetry"]) {
    const r = await requestServer(bareAddr, { path: p, method: "GET" });
    assert.equal(r.status, 404, `${p} must return 404 when unconfigured`);
  }

  // 2. Configured handlers enforce bearer on POSTs and round-trip cleanly
  const seen = [];
  const full = createBridgeServer({
    port: 0,
    bridgeToken: "tok-d2",
    swarmHandler: (req) => ({ ok: true, kind: "vrm", action: req.action }),
    modelRouteHandler: (op, opts) => {
      seen.push(["model", op, opts]);
      return { ok: true, routing_mode: opts.routingMode || "local_first" };
    },
    osControlHandler: (op, opts) => {
      seen.push(["os", op, opts]);
      return { ok: true, op, os_tier: "homeos" };
    },
    quotaHandler: (opts) => ({ ok: true, local: { cost_usd: 0 }, hours: opts.hours }),
    edgeHandler: (op, opts) => ({ ok: true, op, worker: opts.worker || "awzeal-swarm10k" }),
    microSwarmHandler: (op, opts) => ({ ok: true, op, lane: opts.lane || "awsh" }),
  });
  const addr = await full.listen();
  context.after(() => full.close());

  // VRM /swarm untouched
  const vrm = await requestServer(addr, { path: "/swarm", method: "GET" });
  assert.equal(vrm.status, 200);
  assert.equal(JSON.parse(vrm.body).kind, "vrm");

  // GET routes succeed without bearer on loopback
  for (const p of ["/models/route", "/os/state", "/quota", "/edge/status", "/swarms/telemetry"]) {
    const r = await requestServer(addr, { path: p, method: "GET" });
    assert.equal(r.status, 200, `GET ${p} should succeed`);
  }

  // Wrong methods return 405
  assert.equal((await requestServer(addr, { path: "/quota", method: "POST" })).status, 405);
  assert.equal((await requestServer(addr, { path: "/os/control", method: "GET" })).status, 405);

  // POST mutators require bearer
  for (const p of ["/models/route", "/os/control", "/edge/triage", "/swarms/dispatch"]) {
    const unauth = await requestServer(addr, {
      path: p,
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ test: 1 }),
    });
    assert.equal(unauth.status, 401, `POST ${p} without bearer must be 401`);

    const auth = await requestServer(addr, {
      path: p,
      method: "POST",
      headers: { "content-type": "application/json", authorization: "Bearer tok-d2" },
      body: JSON.stringify({ routingMode: "local_only", worker: "fairies.space", lane: "fusion", goal: "check" }),
    });
    assert.equal(auth.status, 200, `POST ${p} with bearer must succeed`);
  }
});
