"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { createEdgeSwarmClient } = require("./edge-swarm-client.cjs");

test("edge-swarm-client blocks Cloudflare Worker calls in local_only mode and never returns fake standby", async () => {
  let called = 0;
  const client = createEdgeSwarmClient({
    getRoutingMode: () => "local_only",
    fetchImpl: async () => {
      called += 1;
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    },
  });
  const status = await client.getEdgeStatus();
  assert.equal(status.ok, false);
  assert.equal(status.routing_mode, "local_only");
  assert.equal(called, 0);
  assert.ok(status.workers.every((w) => w.status === "blocked_local_only"));

  const triage = await client.runEdgeTriage({ worker: "awzeal-swarm10k", target: "t1" });
  assert.equal(triage.ok, false);
  assert.equal(triage.status, "blocked_local_only");
  assert.equal(called, 0);
});

test("edge-swarm-client reports offline_test honestly when AITHER_TEST_OFFLINE=1 without custom fetch", async () => {
  const client = createEdgeSwarmClient({
    getRoutingMode: () => "hybrid_fusion",
    env: { AITHER_TEST_OFFLINE: "1" },
  });
  const status = await client.getEdgeStatus();
  assert.equal(status.ok, false);
  assert.ok(status.workers.every((w) => w.status === "offline_test"));
  assert.equal(JSON.stringify(status).includes("standby"), false);

  const tel = await client.getSwarmTelemetry();
  assert.equal(tel.ok, false);
  assert.equal(tel.lanes.awsh.status, "offline_test");
  assert.equal(JSON.stringify(tel).includes("standby"), false);
});

test("edge-swarm-client handles unreachable endpoints and live worker/swarm dispatch", async () => {
  const calls = [];
  const client = createEdgeSwarmClient({
    getRoutingMode: () => "hybrid_fusion",
    fetchImpl: async (url, init = {}) => {
      calls.push({ url, method: init.method || "GET", body: init.body ? JSON.parse(init.body) : null });
      if (url.includes("fairies.space/api/health")) {
        return { ok: true, status: 200, json: async () => ({ ok: true, status: "live" }) };
      }
      if (url.includes("swarm10k.aitherium.com/api/triage")) {
        return { ok: true, status: 200, json: async () => ({ ok: true, verdict: "pass", agents: 128 }) };
      }
      if (url.includes("127.0.0.1:8362/swarms")) {
        if (init.method === "POST") {
          return { ok: true, status: 200, json: async () => ({ ok: true, swarm_id: "sw_1" }) };
        }
        return { ok: true, status: 200, json: async () => ({ ok: true, swarms: [{ id: "sw_1", status: "active" }] }) };
      }
      if (url.includes("127.0.0.1:8150/v1/fusion/run")) {
        return { ok: true, status: 200, json: async () => ({ ok: true, run_id: "fus_1" }) };
      }
      if (url.includes("127.0.0.1:8150/v1/fusion/microsec/triage")) {
        return { ok: true, status: 200, json: async () => ({ ok: true, triage: "clean" }) };
      }
      if (url.includes("127.0.0.1:9452/swarm")) {
        return { ok: true, status: 200, json: async () => ({ ok: true, job_id: "dive_1" }) };
      }
      throw new Error("ECONNREFUSED");
    },
  });

  const edge = await client.getEdgeStatus();
  assert.equal(edge.ok, true);
  assert.equal(edge.workers.find((w) => w.id === "fairies.space").status, "live");
  assert.equal(edge.workers.find((w) => w.id === "gateway").status, "unreachable");

  const triage = await client.runEdgeTriage({ worker: "awzeal-swarm10k", target: "node-1" });
  assert.equal(triage.ok, true);
  assert.equal(triage.result.verdict, "pass");

  const badDispatch = await client.dispatchSwarm({ lane: "awsh", goal: "   " });
  assert.equal(badDispatch.ok, false);
  assert.equal(badDispatch.status, "invalid_request");

  for (const lane of ["awsh", "fusion", "microsec", "swarm10k", "awdive"]) {
    const res = await client.dispatchSwarm({ lane, goal: "verify fleet health", target: "desk" });
    assert.equal(res.ok, true, `dispatchSwarm(${lane}) must succeed`);
  }
});
