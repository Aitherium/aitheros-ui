"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { createVoiceSessionRouter } = require("./voice-session-router.cjs");

test("routes session steer directly through awdk /voice/route", async () => {
  let seen = null;
  const router = createVoiceSessionRouter({
    daemonUrl: "http://127.0.0.1:8362",
    getToken: () => "tok-123",
    fetchImpl: async (url, init) => {
      seen = { url, method: init.method, body: JSON.parse(init.body), auth: init.headers.Authorization };
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          kind: "steered",
          spoken_reply: "Queued for Antigravity Voice at its next turn.",
          display_reply: "Queued in steering mailbox.",
          target_session: { id: "ag-1", harness: "antigravity" },
          active_target: { session_id: "ag-1", title: "Antigravity Voice" },
          candidates: [],
        }),
      };
    },
  });

  const res = await router.routeUtterance("tell antigravity to run tests", {
    capture: "push-to-talk",
    context: { cwd: "C:\\AitherOS-Fresh" },
  });

  assert.equal(res.handled, true);
  assert.equal(res.fallback, false);
  assert.equal(res.kind, "steered");
  assert.equal(res.spokenReply, "Queued for Antigravity Voice at its next turn.");
  assert.equal(seen.url, "http://127.0.0.1:8362/voice/route");
  assert.equal(seen.auth, "Bearer tok-123");
  assert.equal(seen.body.capture, "push-to-talk");
  assert.equal(seen.body.surface, "awdesk");
});

test("falls back cleanly to CommandAgent when router returns delegate or daemon is offline", async () => {
  const delegateRouter = createVoiceSessionRouter({
    getToken: () => "tok-123",
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => ({ ok: true, kind: "delegate", reason: "explicit-delegate" }),
    }),
  });
  const d = await delegateRouter.routeUtterance("gpu sleep");
  assert.equal(d.handled, false);
  assert.equal(d.fallback, true);
  assert.equal(d.kind, "delegate");

  const offlineRouter = createVoiceSessionRouter({
    getToken: () => "tok-123",
    fetchImpl: async () => {
      throw new Error("ECONNREFUSED");
    },
  });
  const off = await offlineRouter.routeUtterance("what's running?");
  assert.equal(off.handled, false);
  assert.equal(off.fallback, true);
  assert.equal(off.reason, "daemon-unreachable");
});

test("passes open-mic capture flag so daemon enforces fail-closed safety gate", async () => {
  let captureSeen = null;
  const router = createVoiceSessionRouter({
    getToken: () => "tok-123",
    fetchImpl: async (_url, init) => {
      captureSeen = JSON.parse(init.body).capture;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: false,
          kind: "needs_confirmation",
          spoken_reply: "Use push-to-talk to confirm.",
        }),
      };
    },
  });
  const res = await router.routeUtterance("approve it", { capture: "open-mic" });
  assert.equal(captureSeen, "open-mic");
  assert.equal(res.handled, true);
  assert.equal(res.ok, false);
  assert.equal(res.kind, "needs_confirmation");
});
