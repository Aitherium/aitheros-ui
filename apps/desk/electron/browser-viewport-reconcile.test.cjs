"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

const browserWindow = require("./browser-window.cjs");
const secretPromptPath = require("./secret-prompt-path.cjs");
const strataSync = require("./strata-sync.cjs");

test("reconcileContentBounds expands stale XWayland minSize bounds to chrome viewport", () => {
  const out = browserWindow.reconcileContentBounds(
    { x: 503, y: 212, width: 720, height: 480 },
    { width: 1279, height: 819 },
  );
  assert.deepEqual(out, { x: 503, y: 212, width: 1279, height: 819 });
});

test("reconcileContentBounds preserves native bounds when viewport is smaller or absent", () => {
  assert.deepEqual(
    browserWindow.reconcileContentBounds({ x: 10, y: 20, width: 1320, height: 880 }, null),
    { x: 10, y: 20, width: 1320, height: 880 },
  );
  assert.deepEqual(
    browserWindow.reconcileContentBounds({ x: 10, y: 20, width: 1320, height: 880 }, { width: 900, height: 600 }),
    { x: 10, y: 20, width: 1320, height: 880 },
  );
});

test("resolveSecretPromptScript discovers Linux ~/dev/AitherOS secret_prompt.py", () => {
  const linuxHome = "/home/tester";
  const target = path.posix.join(linuxHome, "dev", "AitherOS", "AitherOS", "scripts", "secret_prompt.py");
  const fakeFs = {
    existsSync: (p) => p === target,
    readFileSync: () => "DESK_DOOR_PROTOCOL = 2\n",
  };
  const resolved = secretPromptPath.resolveSecretPromptScript({
    startDir: "/opt/awdesk/resources/app.asar/electron",
    env: { HOME: linuxHome },
    fs: fakeFs,
    path: path.posix,
    platform: "linux",
  });
  assert.deepEqual(resolved, { path: target, stale: false });
});

test("strata-sync treats HTTP 405 Method Not Allowed as permanent (no infinite retry)", async () => {
  const res = await strataSync.uploadOnce({
    origin: "https://app.aitherium.com",
    folder: "screenshots",
    name: "shot.png",
    bytes: Buffer.from("png"),
    token: "tok",
    fetchImpl: async () => ({
      ok: false,
      status: 405,
      async json() { throw new Error("not json"); },
    }),
  });
  assert.equal(res.ok, false);
  assert.equal(res.status, 405);
  assert.equal(res.permanent, true);
});
