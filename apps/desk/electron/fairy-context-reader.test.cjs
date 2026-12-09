"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");

const reader = require("./fairy-context-reader.cjs");

test("STRICT privacy gate blocks password/sensitive snapshots and never caches them", async () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "fairy-ctx-priv-"));
  try {
    const fakeCaret = {
      snapshot: async () => ({
        ok: true,
        sensitive: true,
        selection: "super-secret-password",
        field: "super-secret-password",
        fieldLabel: "Password",
        app: "chrome",
        title: "Sign in",
        caret: { x: 500, y: 300, h: 20 },
      }),
    };
    const ctxReader = reader.createFairyContextReader({ caretClient: fakeCaret, homeDir: tmpHome });
    const res = await ctxReader.read({ workArea: { x: 0, y: 0, width: 1920, height: 1040 } });
    assert.equal(res.ok, false);
    assert.equal(res.sensitive, true);
    assert.equal(res.reason, "sensitive");
    assert.equal(res.text, undefined);
    assert.equal(res.perch, undefined);
    assert.equal(fs.existsSync(reader.contextCachePath(tmpHome)), false, "sensitive snapshot must never write cache file");

    // Defense in depth: password-like fieldLabel without sensitive flag is also blocked
    const labelBlock = reader.shapeActiveContext({
      ok: true,
      sensitive: false,
      fieldLabel: "Master Password",
      field: "hunter2",
    });
    assert.equal(labelBlock.ok, false);
    assert.equal(labelBlock.reason, "sensitive");
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test("computePerchPoint hovers beside caret, flips left near right edge, and clamps inside workArea", () => {
  const wa = { x: 0, y: 30, width: 1920, height: 1000 };
  const normal = reader.computePerchPoint({ caret: { x: 600, y: 400, h: 20 }, workArea: wa, orbSize: 73 });
  assert.ok(normal.x > 600, "should hover to the right of the caret");
  assert.ok(normal.x + 73 <= wa.x + wa.width - 16);
  assert.ok(normal.y >= wa.y + 16 && normal.y + 73 <= wa.y + wa.height - 16);

  const rightEdge = reader.computePerchPoint({ caret: { x: 1890, y: 400, h: 20 }, workArea: wa, orbSize: 73 });
  assert.ok(rightEdge.x < 1890, "should flip left when caret is near right edge");
  assert.ok(rightEdge.x >= wa.x + 16);
});

test("createFairyContextReader shapes UIA snapshot, writes 0600 cache, and serves getLast()", async () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "fairy-ctx-ok-"));
  try {
    const fakeCaret = {
      snapshot: async () => ({
        ok: true,
        sensitive: false,
        editable: true,
        selection: "fix the sidebar overlap",
        field: "Can you fix the sidebar overlap on Windows?",
        fieldLabel: "Message input",
        app: "Antigravity",
        title: "Antigravity — AitherOS",
        hwnd: 123456,
        pid: 9999,
        caret: { x: 820, y: 540, h: 18, via: "caret" },
      }),
    };
    const ctxReader = reader.createFairyContextReader({ caretClient: fakeCaret, homeDir: tmpHome, now: () => 1700000000000 });
    const res = await ctxReader.read({ workArea: { x: 0, y: 0, width: 1920, height: 1040 } });
    assert.equal(res.ok, true);
    assert.equal(res.selection, "fix the sidebar overlap");
    assert.equal(res.text, "fix the sidebar overlap");
    assert.equal(res.app, "Antigravity");
    assert.ok(res.perch && res.perch.centerX > 820);

    const cacheFile = reader.contextCachePath(tmpHome);
    assert.equal(fs.existsSync(cacheFile), true);
    const onDisk = JSON.parse(fs.readFileSync(cacheFile, "utf8"));
    assert.equal(onDisk.text, "fix the sidebar overlap");
    assert.equal(onDisk.app, "Antigravity");
    assert.equal(ctxReader.getLast().selection, "fix the sidebar overlap");
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});

test("shouldAutoReadContext enforces >= 8s throttle per window/field change", () => {
  assert.equal(reader.shouldAutoReadContext({ prevKey: "", nextKey: "100:Code", lastReadAt: 0, now: 10000 }), true);
  assert.equal(reader.shouldAutoReadContext({ prevKey: "100:Code", nextKey: "200:Edge", lastReadAt: 10000, now: 15000 }), false);
  assert.equal(reader.shouldAutoReadContext({ prevKey: "100:Code", nextKey: "200:Edge", lastReadAt: 10000, now: 18001 }), true);
});

test("bridge-server serves GET /orb/context and POST /orb/read-context", async () => {
  const { createBridgeServer } = require("./bridge-server.cjs");
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "fairy-ctx-http-"));
  const ctxReader = reader.createFairyContextReader({
    homeDir: tmpHome,
    caretClient: {
      snapshot: async () => ({
        ok: true,
        sensitive: false,
        editable: true,
        selection: "hello from UIA",
        field: "hello from UIA",
        app: "Code",
        title: "desk.js",
        caret: { x: 400, y: 200, h: 18 },
      }),
    },
  });
  const bridge = createBridgeServer({
    port: 0,
    orbContextHandler: async (action) => (action === "read" ? ctxReader.read() : ctxReader.getLast()),
  });
  const address = await bridge.listen();
  try {
    const port = address.port;
    const readRes = await fetch(`http://127.0.0.1:${port}/orb/read-context`, { method: "POST", body: "{}" });
    assert.equal(readRes.status, 200);
    const readJson = await readRes.json();
    assert.equal(readJson.ok, true);
    assert.equal(readJson.text, "hello from UIA");

    const getRes = await fetch(`http://127.0.0.1:${port}/orb/context`);
    assert.equal(getRes.status, 200);
    const getJson = await getRes.json();
    assert.equal(getJson.ok, true);
    assert.equal(getJson.selection, "hello from UIA");
  } finally {
    await bridge.close();
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});
