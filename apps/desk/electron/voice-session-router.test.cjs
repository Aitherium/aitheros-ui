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

test("routes deterministic OS control via osControlBridge with read-back and safety gate", async () => {
  const ocb = require("./os-control-bridge.cjs");
  const store = ocb.createControlledOsStateStore();
  const osControlBridge = ocb.createOsControlBridge({ controlledState: store });
  let daemonCalled = 0;

  const router = createVoiceSessionRouter({
    getToken: () => "tok-123",
    osControlBridge,
    fetchImpl: async () => {
      daemonCalled += 1;
      return { ok: true, status: 200, json: async () => ({ ok: true, kind: "delegate" }) };
    },
  });

  const vol = await router.routeUtterance("set volume to 55%", { capture: "push-to-talk" });
  assert.equal(vol.handled, true);
  assert.equal(vol.ok, true);
  assert.equal(vol.kind, "os_control");
  assert.equal(vol.osControl.schema, "aither.os_control.v1");
  assert.equal(vol.osControl.read_back_match, true);
  assert.equal(store.read("audio").volume, 55);
  assert.equal(daemonCalled, 0);

  const gated = await router.routeUtterance("turn wifi off", { capture: "open-mic", speakerVerified: false });
  assert.equal(gated.handled, true);
  assert.equal(gated.ok, false);
  assert.equal(gated.kind, "needs_confirmation");
  assert.equal(store.read("connectivity").wifi, true);
});

test("falls back to intentBar.intentVoice when allowIntentFallback is enabled and daemon delegates", async () => {
  let seenSpeakerVerified = null;
  const router = createVoiceSessionRouter({
    getToken: () => "tok-123",
    allowIntentFallback: true,
    intentBar: {
      intentVoice: async (text, opts) => {
        seenSpeakerVerified = opts.speakerVerified;
        return {
          ok: true,
          steps: 1,
          ran: [{ tool: "board.new", ok: true }],
          spokenReply: `Opened ${text}`,
          displayReply: `intent:${text}`,
        };
      },
    },
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => ({ ok: true, kind: "delegate" }),
    }),
  });

  const res = await router.routeUtterance("open a new board", { speakerVerified: true });
  assert.equal(seenSpeakerVerified, true);
  assert.equal(res.handled, true);
  assert.equal(res.fallback, false);
  assert.equal(res.kind, "intent_bar");
  assert.equal(res.spokenReply, "Opened open a new board");
});

test("0-step deterministic fallback on open-ended questions passes through to CommandAgent", async () => {
  const { createIntentBar } = require("./intent-bar.cjs");
  const { createControlledOsStateStore, createOsControlBridge } = require("./os-control-bridge.cjs");
  const mem = {
    recent: () => [],
    pinned: () => [],
    touch: () => {},
    togglePin: () => false,
    copilotKey: () => true,
    setCopilotKey: () => true,
  };

  const bar = createIntentBar({
    memory: mem,
    osControlBridge: createOsControlBridge({ controlledState: createControlledOsStateStore() }),
    allowDeterministicFallback: true,
    runTool: async () => ({ ok: true }),
    chat: async () => ({ ok: false, error: "Could not reach MicroScheduler: ECONNREFUSED" }),
  });
  const router = createVoiceSessionRouter({
    getToken: () => "tok-123",
    allowIntentFallback: true,
    intentBar: bar,
    fetchImpl: async () => ({
      ok: true,
      status: 200,
      json: async () => ({ ok: true, kind: "delegate" }),
    }),
  });

  const q = await router.routeUtterance("explain quantum entanglement");
  assert.equal(q.handled, false);
  assert.equal(q.fallback, true);
  assert.equal(q.kind, "delegate");
});
