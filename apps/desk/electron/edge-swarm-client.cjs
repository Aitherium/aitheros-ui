"use strict";

/**
 * edge-swarm-client.cjs — Injectable Cloudflare Edge Worker & Microagent Swarm client.
 *
 * Zero Electron imports so it runs in Node unit tests and main.cjs cleanly.
 * Never returns fake "standby" stubs when offline or blocked by local_only routing.
 */

const DEFAULT_EDGE_WORKERS = Object.freeze([
  {
    id: "fairies.space",
    label: "FAIRIES Space",
    healthUrl: "https://fairies.space/api/health",
    triageUrl: "https://fairies.space/api/triage",
  },
  {
    id: "awzeal-swarm100k",
    label: "Swarm100K",
    healthUrl: "https://swarm100k.aitherium.com/health",
    triageUrl: "https://swarm100k.aitherium.com/api/triage",
  },
  {
    id: "awzeal-swarm10k",
    label: "Swarm10K",
    healthUrl: "https://swarm10k.aitherium.com/health",
    triageUrl: "https://swarm10k.aitherium.com/api/triage",
  },
  {
    id: "gateway",
    label: "AitherGateway",
    healthUrl: "https://gateway.aitherium.com/health",
    triageUrl: "https://gateway.aitherium.com/api/triage",
  },
]);

const DEFAULT_SWARM_ENDPOINTS = Object.freeze({
  awshBase: "http://127.0.0.1:8362",
  fusionBase: "http://127.0.0.1:8150",
  microsecBase: "http://127.0.0.1:8240",
  awdiveBase: "http://127.0.0.1:9452",
});

function createEdgeSwarmClient({
  fetchImpl = null,
  getRoutingMode = () => "local_first",
  env = process.env,
  now = () => Date.now(),
  workers = DEFAULT_EDGE_WORKERS,
  swarmEndpoints = {},
} = {}) {
  const hasCustomFetch = typeof fetchImpl === "function";
  const fetcher = hasCustomFetch ? fetchImpl : globalThis.fetch;
  const isOfflineTest = String(env.AITHER_TEST_OFFLINE || "") === "1" && !hasCustomFetch;
  const endpoints = {
    awshBase: String(swarmEndpoints.awshBase || env.AITHER_AWSH_URL || DEFAULT_SWARM_ENDPOINTS.awshBase).replace(/\/+$/, ""),
    fusionBase: String(swarmEndpoints.fusionBase || env.AITHER_FUSION_URL || DEFAULT_SWARM_ENDPOINTS.fusionBase).replace(/\/+$/, ""),
    microsecBase: String(swarmEndpoints.microsecBase || env.AITHER_MICROSEC_URL || DEFAULT_SWARM_ENDPOINTS.microsecBase).replace(/\/+$/, ""),
    awdiveBase: String(swarmEndpoints.awdiveBase || env.AITHER_AWDIVE_URL || DEFAULT_SWARM_ENDPOINTS.awdiveBase).replace(/\/+$/, ""),
  };

  function currentRoutingMode() {
    try {
      return String((typeof getRoutingMode === "function" ? getRoutingMode() : getRoutingMode) || "local_first");
    } catch {
      return "local_first";
    }
  }

  async function requestJson(url, { method = "GET", body = undefined, timeoutMs = 1500 } = {}) {
    if (typeof fetcher !== "function") {
      return { ok: false, status: "unreachable", httpStatus: 0, error: "fetch unavailable" };
    }
    const t0 = now();
    const ctl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
    try {
      const res = await fetcher(url, {
        method,
        headers: {
          Accept: "application/json",
          ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        },
        ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
        ...(ctl ? { signal: ctl.signal } : {}),
      });
      const latencyMs = Math.max(0, now() - t0);
      let data = null;
      if (typeof res.json === "function") {
        data = await res.json().catch(() => null);
      } else if (typeof res.text === "function") {
        const txt = await res.text().catch(() => "");
        try { data = txt ? JSON.parse(txt) : null; } catch { data = { raw: txt }; }
      }
      if (!res || !res.ok) {
        return {
          ok: false,
          status: "degraded",
          httpStatus: Number(res?.status || 0),
          latency_ms: latencyMs,
          data,
          error: (data && data.error) || `HTTP ${res?.status || 0}`,
        };
      }
      const rawStatus = String(data?.status || "").toLowerCase();
      const status = rawStatus === "degraded" ? "degraded" : "live";
      return {
        ok: true,
        status,
        httpStatus: Number(res.status || 200),
        latency_ms: latencyMs,
        data: data || {},
      };
    } catch (err) {
      return {
        ok: false,
        status: "unreachable",
        httpStatus: 0,
        latency_ms: Math.max(0, now() - t0),
        error: String(err?.message || err || "unreachable"),
      };
    } finally {
      if (timer) clearTimeout(timer);
    }
  }

  async function getEdgeStatus() {
    const routingMode = currentRoutingMode();
    const checkedAt = new Date(now()).toISOString();
    if (routingMode === "local_only") {
      return {
        ok: false,
        routing_mode: routingMode,
        checked_at: checkedAt,
        workers: workers.map((w) => ({
          id: w.id,
          label: w.label,
          status: "blocked_local_only",
          ok: false,
          reason: "Cloudflare Edge probes blocked in local_only routing mode",
        })),
      };
    }
    if (isOfflineTest) {
      return {
        ok: false,
        routing_mode: routingMode,
        checked_at: checkedAt,
        workers: workers.map((w) => ({
          id: w.id,
          label: w.label,
          status: "offline_test",
          ok: false,
          reason: "Offline test mode (AITHER_TEST_OFFLINE=1)",
        })),
      };
    }
    const results = await Promise.all(
      workers.map(async (w) => {
        const res = await requestJson(w.healthUrl, { method: "GET", timeoutMs: 1500 });
        return {
          id: w.id,
          label: w.label,
          url: w.healthUrl,
          ok: res.ok,
          status: res.status,
          httpStatus: res.httpStatus,
          latency_ms: res.latency_ms,
          ...(res.error ? { reason: res.error } : {}),
        };
      }),
    );
    return {
      ok: results.some((r) => r.ok),
      routing_mode: routingMode,
      checked_at: checkedAt,
      workers: results,
    };
  }

  async function runEdgeTriage({ worker = "awzeal-swarm10k", target = "", payload = {} } = {}) {
    const routingMode = currentRoutingMode();
    const targetWorker = workers.find((w) => w.id === worker || w.label.toLowerCase() === String(worker || "").toLowerCase()) || workers[2] || workers[0];
    if (routingMode === "local_only") {
      return {
        ok: false,
        worker: targetWorker.id,
        status: "blocked_local_only",
        routing_mode: routingMode,
        reason: "Edge triage blocked in local_only routing mode",
      };
    }
    if (isOfflineTest) {
      return {
        ok: false,
        worker: targetWorker.id,
        status: "offline_test",
        routing_mode: routingMode,
        reason: "Offline test mode (AITHER_TEST_OFFLINE=1)",
      };
    }
    const body = {
      target: String(target || ""),
      ...(payload && typeof payload === "object" ? payload : {}),
    };
    const res = await requestJson(targetWorker.triageUrl, { method: "POST", body, timeoutMs: 3000 });
    return {
      ok: res.ok,
      worker: targetWorker.id,
      status: res.status,
      latency_ms: res.latency_ms,
      ...(res.ok ? { result: res.data } : { error: res.error }),
    };
  }

  async function getSwarmTelemetry() {
    const routingMode = currentRoutingMode();
    const checkedAt = new Date(now()).toISOString();
    if (isOfflineTest) {
      const lanes = {};
      for (const lane of ["awsh", "fusion", "microsec", "awdive", "swarm10k", "swarm100k"]) {
        lanes[lane] = {
          lane,
          ok: false,
          status: (lane === "swarm10k" || lane === "swarm100k") && routingMode === "local_only" ? "blocked_local_only" : "offline_test",
          reason: "Offline test mode (AITHER_TEST_OFFLINE=1)",
        };
      }
      return { ok: false, routing_mode: routingMode, checked_at: checkedAt, active_swarms: 0, swarms: [], lanes };
    }

    const [awshRes, fusionRes, microsecRes, awdiveRes, edgeRes] = await Promise.all([
      requestJson(`${endpoints.awshBase}/swarms`, { method: "GET", timeoutMs: 1200 }),
      requestJson(`${endpoints.fusionBase}/v1/fusion/usage`, { method: "GET", timeoutMs: 1200 }),
      requestJson(`${endpoints.microsecBase}/health`, { method: "GET", timeoutMs: 1200 }),
      requestJson(`${endpoints.awdiveBase}/health`, { method: "GET", timeoutMs: 1200 }),
      getEdgeStatus(),
    ]);

    const swarms = Array.isArray(awshRes.data?.swarms) ? awshRes.data.swarms : [];
    const w10k = edgeRes.workers.find((w) => w.id === "awzeal-swarm10k") || { ok: false, status: "unreachable" };
    const w100k = edgeRes.workers.find((w) => w.id === "awzeal-swarm100k") || { ok: false, status: "unreachable" };

    const lanes = {
      awsh: { lane: "awsh", ok: awshRes.ok, status: awshRes.status, count: swarms.length, latency_ms: awshRes.latency_ms, ...(awshRes.error ? { reason: awshRes.error } : {}) },
      fusion: { lane: "fusion", ok: fusionRes.ok, status: fusionRes.status, latency_ms: fusionRes.latency_ms, ...(fusionRes.error ? { reason: fusionRes.error } : {}) },
      microsec: { lane: "microsec", ok: microsecRes.ok, status: microsecRes.status, latency_ms: microsecRes.latency_ms, ...(microsecRes.error ? { reason: microsecRes.error } : {}) },
      awdive: { lane: "awdive", ok: awdiveRes.ok, status: awdiveRes.status, latency_ms: awdiveRes.latency_ms, ...(awdiveRes.error ? { reason: awdiveRes.error } : {}) },
      swarm10k: { lane: "swarm10k", ok: Boolean(w10k.ok), status: w10k.status, latency_ms: w10k.latency_ms, ...(w10k.reason ? { reason: w10k.reason } : {}) },
      swarm100k: { lane: "swarm100k", ok: Boolean(w100k.ok), status: w100k.status, latency_ms: w100k.latency_ms, ...(w100k.reason ? { reason: w100k.reason } : {}) },
    };

    return {
      ok: Object.values(lanes).some((l) => l.ok),
      routing_mode: routingMode,
      checked_at: checkedAt,
      active_swarms: swarms.length,
      swarms,
      lanes,
    };
  }

  async function dispatchSwarm({ lane = "awsh", goal = "", target = "" } = {}) {
    const cleanLane = String(lane || "awsh").trim().toLowerCase();
    const cleanGoal = String(goal || "").trim();
    const cleanTarget = String(target || "").trim();
    if (!cleanGoal) {
      return { ok: false, lane: cleanLane, status: "invalid_request", error: "goal is required" };
    }
    if (cleanLane === "swarm10k" || cleanLane === "swarm100k") {
      const workerId = cleanLane === "swarm100k" ? "awzeal-swarm100k" : "awzeal-swarm10k";
      const triage = await runEdgeTriage({
        worker: workerId,
        target: cleanTarget,
        payload: { goal: cleanGoal, prompt: cleanGoal },
      });
      return { ...triage, lane: cleanLane };
    }
    if (isOfflineTest) {
      return { ok: false, lane: cleanLane, status: "offline_test", error: "Offline test mode (AITHER_TEST_OFFLINE=1)" };
    }

    if (cleanLane === "awsh") {
      const res = await requestJson(`${endpoints.awshBase}/swarms`, {
        method: "POST",
        body: { goal: cleanGoal, ...(cleanTarget ? { target: cleanTarget } : {}) },
        timeoutMs: 4000,
      });
      return { ok: res.ok, lane: cleanLane, status: res.status, latency_ms: res.latency_ms, ...(res.ok ? { result: res.data } : { error: res.error }) };
    }
    if (cleanLane === "fusion") {
      const res = await requestJson(`${endpoints.fusionBase}/v1/fusion/run`, {
        method: "POST",
        body: { prompt: cleanGoal, ...(cleanTarget ? { target: cleanTarget } : {}) },
        timeoutMs: 4000,
      });
      return { ok: res.ok, lane: cleanLane, status: res.status, latency_ms: res.latency_ms, ...(res.ok ? { result: res.data } : { error: res.error }) };
    }
    if (cleanLane === "microsec") {
      let res = await requestJson(`${endpoints.fusionBase}/v1/fusion/microsec/triage`, {
        method: "POST",
        body: { goal: cleanGoal, ...(cleanTarget ? { target: cleanTarget } : {}) },
        timeoutMs: 3000,
      });
      if (!res.ok) {
        res = await requestJson(`${endpoints.microsecBase}/triage`, {
          method: "POST",
          body: { goal: cleanGoal, ...(cleanTarget ? { target: cleanTarget } : {}) },
          timeoutMs: 3000,
        });
      }
      return { ok: res.ok, lane: cleanLane, status: res.status, latency_ms: res.latency_ms, ...(res.ok ? { result: res.data } : { error: res.error }) };
    }
    if (cleanLane === "awdive") {
      const res = await requestJson(`${endpoints.awdiveBase}/swarm`, {
        method: "POST",
        body: { goal: cleanGoal, ...(cleanTarget ? { target: cleanTarget } : {}) },
        timeoutMs: 4000,
      });
      return { ok: res.ok, lane: cleanLane, status: res.status, latency_ms: res.latency_ms, ...(res.ok ? { result: res.data } : { error: res.error }) };
    }
    return { ok: false, lane: cleanLane, status: "unknown_lane", error: `Unknown swarm lane: ${cleanLane}` };
  }

  return {
    getEdgeStatus,
    runEdgeTriage,
    getSwarmTelemetry,
    dispatchSwarm,
  };
}

module.exports = {
  DEFAULT_EDGE_WORKERS,
  DEFAULT_SWARM_ENDPOINTS,
  createEdgeSwarmClient,
};
