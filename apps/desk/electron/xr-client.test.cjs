"use strict";

const { test } = require("node:test");
const assert = require("node:assert/strict");
const {
  resolveXrBase,
  xrSnapshot,
  xrCamToggle,
  xrCamConfig,
  xrDisplayMode,
  xrWhisper,
  xrGlance,
} = require("./xr-client.cjs");

function mockFetch(routes) {
  const calls = [];
  const fn = async (url, init = {}) => {
    const pathname = new URL(url).pathname;
    calls.push({ url, pathname, method: init.method || "GET", body: init.body ? JSON.parse(init.body) : null });
    const handler = routes[pathname];
    if (!handler) {
      return { ok: false, status: 404, text: async () => JSON.stringify({ ok: false, error: "not found" }) };
    }
    const payload = typeof handler === "function" ? handler(init) : handler;
    return { ok: true, status: 200, text: async () => JSON.stringify(payload) };
  };
  fn.calls = calls;
  return fn;
}

test("resolveXrBase restricts to loopback/mesh and ignores external URLs", () => {
  assert.equal(resolveXrBase({ AWXR_URL: "http://127.0.0.1:9455/" }), "http://127.0.0.1:9455");
  assert.equal(resolveXrBase({ AWXR_URL: "http://100.64.0.3:9455" }), "http://100.64.0.3:9455");
  assert.equal(resolveXrBase({ AWXR_URL: "https://evil.example.com:9455" }), "http://127.0.0.1:9455");
});

test("xrSnapshot combines /health, /api/xr/status, /api/xr/cam, and /api/xr/hud", async () => {
  const fetchImpl = mockFetch({
    "/health": { ok: true, service: "awxr", port: 9455, glasses_mode: true },
    "/api/xr/status": { ok: true, hostname: "awnix0", virtual_pointer: { ok: true }, hardware: { connected: false } },
    "/api/xr/cam": { ok: true, running: true, device: "/dev/video0", fps: 29.4, pose: "point", cameras: [{ device: "/dev/video0", name: "Webcam" }] },
    "/api/xr/hud": { ok: true, spirit_state: "present", whispers: [], decisions: [] },
  });
  const snap = await xrSnapshot({ fetchImpl, token: "tok123" });
  assert.equal(snap.ok, true);
  assert.equal(snap.online, true);
  assert.equal(snap.glasses_mode, true);
  assert.equal(snap.cam.running, true);
  assert.equal(snap.cam.pose, "point");
  assert.equal(snap.status.hostname, "awnix0");
});

test("xrSnapshot fails soft when awxr daemon is unreachable", async () => {
  const fetchImpl = async () => {
    throw new Error("ECONNREFUSED");
  };
  const snap = await xrSnapshot({ fetchImpl, token: "" });
  assert.equal(snap.ok, false);
  assert.equal(snap.online, false);
  assert.match(snap.error, /ECONNREFUSED/);
});

test("xrCamToggle, xrCamConfig, xrDisplayMode, xrWhisper, xrGlance dispatch exact payloads", async () => {
  const fetchImpl = mockFetch({
    "/api/xr/cam/toggle": { ok: true, running: true, device: "/dev/video2" },
    "/api/xr/cam/config": { ok: true, mirror_x: false, device: "/dev/video2" },
    "/api/xr/display": { ok: true, glasses_mode: true },
    "/api/xr/hud/whisper": { ok: true, whisper: { id: "w1", text: "Hello XR" } },
    "/api/xr/glance": { ok: true, requires_user_shutter: true },
  });
  const t = await xrCamToggle({ device: "/dev/video2", mirror_x: true }, { fetchImpl, token: "" });
  assert.equal(t.running, true);
  const c = await xrCamConfig({ mirror_x: false }, { fetchImpl, token: "" });
  assert.equal(c.mirror_x, false);
  const d = await xrDisplayMode("apply", { fetchImpl, token: "" });
  assert.equal(d.glasses_mode, true);
  const w = await xrWhisper("Hello XR", { speak: true }, { fetchImpl, token: "" });
  assert.equal(w.ok, true);
  const g = await xrGlance("Check board", { fetchImpl, token: "" });
  assert.equal(g.requires_user_shutter, true);
  assert.deepEqual(
    fetchImpl.calls.map((x) => x.pathname),
    ["/api/xr/cam/toggle", "/api/xr/cam/config", "/api/xr/display", "/api/xr/hud/whisper", "/api/xr/glance"],
  );
});
