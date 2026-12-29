"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const os = require("node:os");
const { createAssistLlm } = require("./assist-llm.cjs");
const { createModelRouter } = require("./model-router.cjs");

test("multi-endpoint fallback traverses :8150 -> :10000 -> :8090 -> deterministic", async () => {
  let clock = 50_000;
  const router = createModelRouter({ env: {}, homeDir: os.tmpdir(), now: () => clock });
  const visited = [];

  // Case 1: :8150 fails with 502 -> falls back to :10000 (awzeal)
  const llm1 = createAssistLlm({
    router,
    env: {},
    now: () => clock,
    get: async () => ({ status: 404, body: "" }),
    post: async (url, payload) => {
      visited.push({ url, model: payload.model });
      if (url.includes(":8150")) return { status: 502, body: "{}" };
      return { status: 200, body: JSON.stringify({ model: payload.model, choices: [{ message: { content: "awzeal ok" } }] }) };
    },
  });
  const r1 = await llm1.chat({
    messages: [{ role: "user", content: "build dashboard" }],
    taskClass: "ui_synthesis",
  });
  assert.equal(r1.ok, true);
  assert.equal(r1.via, "awzeal");
  assert.equal(r1.text, "awzeal ok");
  assert.equal(r1.route.schema, "aither.model_route.v1");
  assert.equal(r1.route.fallback_used, true);
  assert.equal(visited.length, 2);
  assert.equal(router.isInCooldown("microscheduler"), true);

  // Case 2: :8150 & :10000 down -> falls back to localChat (:8090 bonsai-local) with flattened system prompt
  let localSaw = null;
  const llm2 = createAssistLlm({
    router: createModelRouter({ env: {}, homeDir: os.tmpdir(), now: () => clock }),
    env: {},
    now: () => clock,
    get: async () => ({ status: 404, body: "" }),
    post: async () => { throw new Error("ECONNREFUSED"); },
    localChat: async (msgs) => {
      localSaw = msgs;
      return { ok: true, text: "local ok", model: "bonsai-local" };
    },
  });
  const r2 = await llm2.chat({
    messages: [
      { role: "system", content: "SYSTEM RULES" },
      { role: "user", content: "open notes" },
    ],
    taskClass: "ui_synthesis",
  });
  assert.equal(r2.ok, true);
  assert.equal(r2.via, "local-bonsai");
  assert.equal(localSaw.length, 1);
  assert.equal(localSaw[0].role, "user");
  assert.match(localSaw[0].content, /SYSTEM RULES/);

  // Case 3: All endpoints down + allowDeterministicFallback -> returns deterministic fallback
  const llm3 = createAssistLlm({
    router: createModelRouter({ env: {}, homeDir: os.tmpdir(), now: () => clock }),
    env: {},
    now: () => clock,
    get: async () => ({ status: 404, body: "" }),
    post: async () => { throw new Error("offline"); },
    localChat: async () => ({ ok: false, error: "local down" }),
  });
  const r3 = await llm3.chat({
    messages: [{ role: "user", content: "open notes" }],
    taskClass: "ui_synthesis",
    allowDeterministicFallback: true,
    promptText: "open notes",
    tools: [{ id: "note.new", label: "New note", effect: "ui", schema: { properties: {} }, keywords: ["notes"] }],
  });
  assert.equal(r3.ok, true);
  assert.equal(r3.via, "deterministic");
  assert.equal(r3.route.fallback_used, true);
  const parsed = JSON.parse(r3.text);
  assert.equal(parsed.steps[0].tool, "note.new");
});

test("zero-token 200 triggers cooldown demotion and BYOK refusal never falls back", async () => {
  const router = createModelRouter({ env: {}, homeDir: os.tmpdir() });
  const llm = createAssistLlm({
    router,
    env: {},
    get: async () => ({ status: 404, body: "" }),
    post: async (url) => {
      if (url.includes(":8150")) {
        return { status: 200, body: JSON.stringify({ choices: [{ message: { content: "   " } }] }) };
      }
      return { status: 200, body: JSON.stringify({ choices: [{ message: { content: "fallback text" } }] }) };
    },
  });

  const res = await llm.chat({ messages: [{ role: "user", content: "summarize" }], taskClass: "ui_synthesis" });
  assert.equal(res.ok, true);
  assert.equal(res.via, "awzeal");
  assert.equal(router.isInCooldown("microscheduler"), true);

  let byokCalls = 0;
  const byokLlm = createAssistLlm({
    router,
    env: {},
    post: async () => {
      byokCalls += 1;
      return { status: 402, body: JSON.stringify({ error: { message: "quota exceeded" } }) };
    },
  });
  const refused = await byokLlm.chat({
    messages: [{ role: "user", content: "hi" }],
    model: "byok:openai",
    fallback: true,
  });
  assert.equal(refused.ok, false);
  assert.equal(byokCalls, 1);
  assert.match(refused.error, /Nothing was sent to another provider/);
});

test("enableMultiEndpointFallback: false stays single-endpoint even with taskClass; desk:intent-bar 429/503 does not bypass; all-down sets platformDown", async () => {
  const calls = [];
  const singleLlm = createAssistLlm({
    enableMultiEndpointFallback: false,
    env: {},
    get: async () => ({ status: 404, body: "" }),
    post: async (url) => {
      calls.push(url);
      return { status: 503, body: "{}" };
    },
  });
  const rSingle = await singleLlm.chat({
    messages: [{ role: "user", content: "open settings" }],
    source: "desk:intent-bar",
    taskClass: "ui_synthesis",
  });
  assert.equal(rSingle.ok, false);
  assert.equal(rSingle.via, "microscheduler");
  assert.equal(rSingle.platformDown, false);
  assert.equal(calls.length, 1);
  assert.match(calls[0], /:8150/);

  // Routed mode with desk:intent-bar MUST NOT bypass 503/429 to awzeal/local-bonsai
  const routedCalls = [];
  const routedLlm = createAssistLlm({
    router: createModelRouter({ env: {}, homeDir: os.tmpdir() }),
    env: {},
    get: async () => ({ status: 404, body: "" }),
    post: async (url) => {
      routedCalls.push(url);
      return { status: 503, body: "{}" };
    },
    localChat: async () => {
      routedCalls.push("local-bonsai");
      return { ok: true, text: "should not run" };
    },
  });
  const rBusy = await routedLlm.chat({
    messages: [{ role: "user", content: "open settings" }],
    source: "desk:intent-bar",
    taskClass: "ui_synthesis",
  });
  assert.equal(rBusy.ok, false);
  assert.equal(rBusy.via, "microscheduler");
  assert.equal(rBusy.platformDown, false);
  assert.equal(routedCalls.length, 1);

  // When all endpoints fail due to network/502/504/zero-token, platformDown: true is set
  const downLlm = createAssistLlm({
    router: createModelRouter({ env: {}, homeDir: os.tmpdir() }),
    env: {},
    get: async () => ({ status: 404, body: "" }),
    post: async () => { throw new Error("ECONNREFUSED"); },
    localChat: async () => ({ ok: false, error: "local down" }),
  });
  const rDown = await downLlm.chat({
    messages: [{ role: "user", content: "open settings" }],
    source: "desk:intent-bar",
    taskClass: "ui_synthesis",
  });
  assert.equal(rDown.ok, false);
  assert.equal(rDown.platformDown, true);
});
