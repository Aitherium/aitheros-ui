"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const mr = require("./model-router.cjs");

test("classifyTaskClass covers all 5 task classes deterministically", () => {
  assert.equal(mr.classifyTaskClass({ source: "desk:quick", text: "mute volume" }), "quick_control");
  assert.equal(mr.classifyTaskClass({ source: "desk:voice", text: "switch to homeos" }), "voice_turn");
  assert.equal(mr.classifyTaskClass({ source: "desk:intent-bar", text: "make a whiteboard and start a tea timer" }), "ui_synthesis");
  assert.equal(mr.classifyTaskClass({ source: "assist:desk", text: "architect and debug the distributed failover queue" }), "deep_reasoning");
  assert.equal(mr.classifyTaskClass({ hasImages: true, text: "what is this?" }), "vision_grounding");
});

test("selectRoute emits aither.model_route.v1 with OS-tier bias and BYOK non-fallback lock", () => {
  const router = mr.createModelRouter({ env: {}, homeDir: os.tmpdir() });

  const homeQuick = router.selectRoute({ taskClass: "quick_control", osTier: "homeos" });
  assert.equal(homeQuick.schema, "aither.model_route.v1");
  assert.equal(homeQuick.task_class, "quick_control");
  assert.equal(homeQuick.os_tier, "homeos");
  assert.equal(homeQuick.selected_model, "bonsai-local");
  assert.match(homeQuick.selected_endpoint, /:8090$/);
  assert.ok(homeQuick.fallback_chain.length >= 2);
  assert.equal(homeQuick.fallback_used, false);

  const aitherQuick = router.selectRoute({ taskClass: "quick_control", osTier: "aitheros" });
  assert.match(aitherQuick.selected_endpoint, /:10000$/);

  const vision = router.selectRoute({ taskClass: "vision_grounding", osTier: "aitheros" });
  assert.equal(vision.selected_model, "aitherbits-4b-v3-omni");

  const deep = router.selectRoute({ taskClass: "deep_reasoning", osTier: "fairies" });
  assert.match(deep.selected_endpoint, /:8150$/);
  assert.equal(deep.selected_model, "aither-fusion-max");

  const byok = router.selectRoute({ taskClass: "ui_synthesis", requestedModel: "byok:openai" });
  assert.equal(byok.selected_model, "byok:openai");
  assert.deepEqual(byok.fallback_chain, []);
  assert.match(byok.reason, /BYOK/);
});

test("EMA latency (alpha=0.35) and 90s cooldown demotion + recovery", () => {
  let clock = 1_000_000;
  const router = mr.createModelRouter({ env: {}, homeDir: os.tmpdir(), now: () => clock });

  // EMA latency calculation: 100 -> 0.35*200 + 0.65*100 = 135
  const s1 = router.recordSuccess("awzeal", 100);
  assert.equal(s1.emaMs, 100);
  const s2 = router.recordSuccess("awzeal", 200);
  assert.equal(s2.emaMs, 135);

  // MicroScheduler faster EMA beats slower awzeal on quick_control
  router.recordSuccess("microscheduler", 40);
  const fastRoute = router.selectRoute({ taskClass: "quick_control", osTier: "aitheros" });
  assert.match(fastRoute.selected_endpoint, /:8150$/);

  // 402 BYOK policy refusal must NOT put endpoint in cooldown
  router.recordFailure("microscheduler", { status: 402 });
  assert.equal(router.isInCooldown("microscheduler"), false);

  // 503 failure puts endpoint in 90s cooldown and demotes it
  router.recordFailure("microscheduler", { status: 503 });
  assert.equal(router.isInCooldown("microscheduler"), true);

  const demotedRoute = router.selectRoute({ taskClass: "ui_synthesis", osTier: "aitheros" });
  assert.match(demotedRoute.selected_endpoint, /:10000$/);
  assert.equal(demotedRoute.fallback_used, true);
  assert.match(demotedRoute.reason, /cooldown-bypass/);

  // Advance past 90s cooldown -> MicroScheduler recovers primary position
  clock += 91_000;
  assert.equal(router.isInCooldown("microscheduler"), false);
  const recoveredRoute = router.selectRoute({ taskClass: "ui_synthesis", osTier: "aitheros" });
  assert.match(recoveredRoute.selected_endpoint, /:8150$/);
  assert.equal(recoveredRoute.fallback_used, false);
});

test("reads OS tier & backends config and supports setPreference / getSnapshot", () => {
  const tmpHome = fs.mkdtempSync(path.join(os.tmpdir(), "model-router-"));
  try {
    fs.mkdirSync(path.join(tmpHome, ".aither"), { recursive: true });
    fs.writeFileSync(path.join(tmpHome, ".aither", "os-tier.json"), JSON.stringify({ os_tier: "uprizeos" }));
    fs.writeFileSync(path.join(tmpHome, ".aither", "backends.json"), JSON.stringify({
      routing_mode: "hybrid_fusion",
      fusion_preset: "balanced",
      backends: [
        { id: "aither-router", url: "https://127.0.0.1:8150" },
        { id: "awzeal-local", url: "http://127.0.0.1:10000" },
        { id: "cloud-byok", kind: "cloud", model: "byok:anthropic" },
      ],
    }));

    assert.equal(mr.readOsTier({ env: {}, homeDir: tmpHome }), "uprizeos");
    const router = mr.createModelRouter({ env: {}, homeDir: tmpHome });
    const snap = router.getSnapshot();
    assert.equal(snap.os_tier, "uprizeos");
    assert.equal(snap.routing_mode, "hybrid_fusion");
    assert.equal(snap.cloud_model, "byok:anthropic");

    const uiRoute = router.selectRoute({ taskClass: "ui_synthesis" });
    assert.ok(uiRoute.fallback_chain.some((x) => x.startsWith("byok:anthropic@")));

    router.setPreference({ routingMode: "local_only", fusionPreset: "sovereign", osTier: "homeos" });
    const localOnlyRoute = router.selectRoute({ taskClass: "ui_synthesis" });
    assert.equal(localOnlyRoute.os_tier, "homeos");
    assert.ok(!localOnlyRoute.fallback_chain.some((x) => x.startsWith("byok:anthropic@")));
  } finally {
    fs.rmSync(tmpHome, { recursive: true, force: true });
  }
});
