"use strict";

/**
 * assist-llm.cjs -- every model call the assist pop-up makes.
 *
 * ONE door: MicroScheduler (:8150, /v1/chat/completions) with priority "user" -- the same
 * door orb-vision uses. MicroScheduler is where the owner's own models and keys live:
 * a model named `byok:<provider>` is served by the caller's OWN key lane (lib/byok/lane.py)
 * and a recognised BYOK request NEVER falls back to a platform lane, so a missing key is a
 * loud error here, not a silent switch to someone else's GPU. This module adds no key
 * handling of its own and never sees a key.
 *
 * 🚩 No fallback answer. A scheduler that is down, busy or refusing returns {ok:false,
 * error}; the pop-up prints it. The pop-up never invents text.
 *
 * Agent routes ("Ask an agent", "Send to an agent / workflow", "Save to memory") go
 * through the desk's gateway MCP client (gateway-mcp.cjs) -- the user's own agents. They
 * are separate calls because they are separate, named user actions, each logged.
 *
 * Transports are injected so `node --test` runs with no network.
 */

const http = require("node:http");
const https = require("node:https");
const {
  MODEL_ROUTE_SCHEMA,
  classifyTaskClass,
  createModelRouter,
  isByokModel,
  readOsTier,
} = require("./model-router.cjs");

const DEFAULT_TIMEOUT_MS = 90000;
const MAX_TOKENS = 700;

const BLOCKED_PROVIDER_RE = /(?:^|[:/_.-])(?:anthropic|claude)(?:$|[:/_.-])|api\.anthropic\.com/i;

function isBlockedProvider(value) {
  return BLOCKED_PROVIDER_RE.test(String(value || ""));
}

function normalizeBaseUrl(raw) {
  return String(raw || "").trim().replace(/\/v1\/?$/i, "").replace(/\/+$/, "");
}

function schedulerUrl(env = process.env) {
  return normalizeBaseUrl(env.AITHER_MICROSCHEDULER_URL || "https://127.0.0.1:8150");
}

function fallbackUrls(env = process.env) {
  const primary = schedulerUrl(env);
  const raw = [
    env.AITHER_FAST_LLM_URL,
    env.AITHER_LOCAL_LLM_URL,
    env.AITHER_LLM_URL,
    env.AITHER_MESH_HEAVY_URL,
  ];
  if (env.AWDESK_ENABLE_LOCAL_FALLBACK !== "0" && /:8150$/i.test(primary)) {
    raw.push("http://127.0.0.1:10000");
  }
  const seen = new Set([primary]);
  const out = [];
  for (const cand of raw) {
    const clean = normalizeBaseUrl(cand);
    if (!clean || seen.has(clean) || isBlockedProvider(clean)) continue;
    seen.add(clean);
    out.push(clean);
  }
  return out;
}

function defaultPost(url, payload, timeoutMs) {
  const body = Buffer.from(JSON.stringify(payload));
  return new Promise((resolve, reject) => {
    const target = new URL(url);
    const secure = target.protocol === "https:";
    let ca = {};
    if (secure) {
      try { ca = require("./internal-ca.cjs").internalCaOptions(); } catch { ca = {}; }
    }
    const req = (secure ? https : http).request(target, {
      method: "POST", timeout: timeoutMs, ...ca,
      headers: { "Content-Type": "application/json", "Content-Length": body.length },
    }, (res) => {
      const chunks = [];
      res.on("data", (d) => chunks.push(d));
      res.on("end", () => resolve({ status: res.statusCode || 0, body: Buffer.concat(chunks).toString("utf8") }));
      res.on("error", (e) => reject(new Error(e.message || String(e))));
    });
    req.on("error", (e) => reject(new Error(e.message || String(e))));
    req.on("timeout", () => { req.destroy(); reject(new Error(`timed out after ${Math.round(timeoutMs / 1000)} s`)); });
    req.write(body);
    req.end();
  });
}

function defaultGet(url, timeoutMs) {
  return new Promise((resolve, reject) => {
    const target = new URL(url);
    const secure = target.protocol === "https:";
    let ca = {};
    if (secure) {
      try { ca = require("./internal-ca.cjs").internalCaOptions(); } catch { ca = {}; }
    }
    const req = (secure ? https : http).request(target, { method: "GET", timeout: timeoutMs, ...ca }, (res) => {
      const chunks = [];
      res.on("data", (d) => chunks.push(d));
      res.on("end", () => resolve({ status: res.statusCode || 0, body: Buffer.concat(chunks).toString("utf8") }));
      res.on("error", (e) => reject(new Error(e.message || String(e))));
    });
    req.on("error", (e) => reject(new Error(e.message || String(e))));
    req.on("timeout", () => { req.destroy(); reject(new Error("timed out")); });
    req.end();
  });
}

/**
 * Which model answers when the owner named none. MicroScheduler's own default can sit
 * behind a long queue (measured 2026-11-16: an unnamed model hung past 60 s while a
 * named Bonsai lane answered in 2 s), so with no model set we ask GET /v1/models which
 * lanes are AVAILABLE right now and take the best Bonsai (Bonsai 2 first), else any
 * available lane. A scheduler that cannot list models leaves the model unset -- its own
 * routing then applies; this never invents a model name.
 */
function pickModel(listBody) {
  let ids;
  try {
    const doc = JSON.parse(listBody || "{}");
    ids = (doc.data || []).filter((m) => m && m.id && !/^byok[:/]/i.test(String(m.id)) && !isBlockedProvider(m.id) && !(m.aither && m.aither.available === false)).map((m) => String(m.id));
  } catch { return ""; }
  const rank = (id) => (/^bonsai2/i.test(id) ? 0 : /bonsai/i.test(id) ? 1 : /embed|vision|image|whisper|tts/i.test(id) ? 9 : 2);
  const sorted = ids.slice().sort((a, b) => rank(a) - rank(b));
  return sorted.length && rank(sorted[0]) < 9 ? sorted[0] : "";
}

/** Turn a scheduler refusal into a sentence. A BYOK refusal keeps the scheduler's own words. */
function refusalText(status, bodyText, model) {
  let detail = "";
  try {
    const doc = JSON.parse(bodyText || "{}");
    const d = doc.detail ?? doc.error ?? doc;
    detail = typeof d === "string" ? d : (d && (d.message || d.error || d.reason)) || "";
  } catch { /* not JSON */ }
  if (/^byok[:/]/i.test(String(model || ""))) {
    return `Your own key lane refused (${status})${detail ? `: ${detail}` : ""}. Nothing was sent to another provider.`;
  }
  if (status === 429 || status === 503) return `MicroScheduler is busy or has no model ready (${status})${detail ? `: ${detail}` : ""}. Try again in a moment.`;
  return `MicroScheduler answered ${status}${detail ? `: ${detail}` : ""}`;
}

/**
 * @param {object} [opts]
 * @param {Function} [opts.post]     (url, payload, timeoutMs) => {status, body}
 * @param {Function} [opts.getSettings]  () => assist settings (model)
 * @param {{callTool: Function}} [opts.gateway]  gateway-mcp.cjs
 */
function createAssistLlm({
  post = defaultPost,
  get = defaultGet,
  getSettings = () => ({}),
  gateway = null,
  env = process.env,
  now = Date.now,
  router = null,
  localChat = null,
  osTier = null,
  enableMultiEndpointFallback = undefined,
} = {}) {
  const modelRouter = router || createModelRouter({ env, now, osTier });
  const multiModeDefault = enableMultiEndpointFallback !== undefined
    ? Boolean(enableMultiEndpointFallback)
    : Boolean(router);
  let picked = { at: 0, id: "", ids: [] };

  async function resolveModels(baseUrl = schedulerUrl(env), { useCache = true } = {}) {
    if (env.AWDESK_ASSIST_MODEL && !isBlockedProvider(env.AWDESK_ASSIST_MODEL)) return { id: String(env.AWDESK_ASSIST_MODEL), ids: [String(env.AWDESK_ASSIST_MODEL)] };
    if (useCache && now() - picked.at < 60000) return { id: picked.id, ids: picked.ids };
    let id = "";
    let ids = [];
    try {
      const res = await get(`${baseUrl}/v1/models`, 6000);
      if (res.status === 200) {
        id = pickModel(res.body);
        try {
          const doc = JSON.parse(res.body || "{}");
          ids = (doc.data || [])
            .filter((m) => m && m.id && !/^byok[:/]/i.test(String(m.id)) && !isBlockedProvider(m.id) && !(m.aither && m.aither.available === false))
            .map((m) => String(m.id));
        } catch { ids = id ? [id] : []; }
      }
    } catch {
      id = "";
      ids = [];
    }
    if (useCache) picked = { at: now(), id, ids };
    return { id, ids };
  }

  function flattenForLocalChat(messages) {
    const clean = (Array.isArray(messages) ? messages : []).filter((m) => m && typeof m.content === "string");
    if (!clean.length) return [];
    const sys = clean.filter((m) => m.role === "system").map((m) => m.content).join("\n\n");
    const rest = clean.filter((m) => m.role !== "system");
    if (!rest.length) return [{ role: "user", content: sys }];
    if (!sys) return rest;
    const out = rest.map((m) => ({ ...m }));
    const firstUserIdx = out.findIndex((m) => m.role === "user");
    if (firstUserIdx >= 0) {
      out[firstUserIdx] = { role: "user", content: `${sys}\n\n${out[firstUserIdx].content}` };
    } else {
      out.unshift({ role: "user", content: sys });
    }
    return out;
  }

  async function chat({
    messages,
    maxTokens = MAX_TOKENS,
    source = "assist:desk",
    model,
    temperature,
    timeoutMs = DEFAULT_TIMEOUT_MS,
    taskClass,
    osTier: callOsTier,
    latencyBudgetMs,
    hasImages = false,
    fallback = undefined,
    allowDeterministicFallback = false,
    noFallbackOnStatuses = null,
    tools = null,
    promptText = "",
  } = {}) {
    if (!Array.isArray(messages) || !messages.length) return { ok: false, error: "nothing to send" };
    const settings = getSettings() || {};
    const named = typeof model === "string" ? model : String(settings.model || "");
    if (named && isBlockedProvider(named)) {
      return {
        ok: false,
        via: "policy",
        error: "Provider blocked by AitherMesh sovereignty policy: Anthropic/Claude is permanently prohibited.",
      };
    }
    const listed = named ? { id: named, ids: [] } : await resolveModels();
    const allowMulti = fallback !== undefined ? Boolean(fallback) : multiModeDefault;
    const isRouted = allowMulti;
    const noFallbackSet = new Set(
      Array.isArray(noFallbackOnStatuses)
        ? noFallbackOnStatuses
        : (source === "desk:intent-bar" ? [429, 503] : []),
    );
    const { route, candidates } = modelRouter.planCandidates({
      taskClass,
      osTier: callOsTier,
      latencyBudgetMs,
      source,
      text: promptText,
      messages,
      hasImages,
      requestedModel: named,
      availableModels: listed.ids,
      allowDeterministicFallback,
    });

    // Strict BYOK or single-endpoint MicroScheduler compatibility path (preserves assist-engine.test.cjs).
    if (!isRouted || isByokModel(named)) {
      const chosen = named || listed.id;
      if (chosen && isBlockedProvider(chosen)) {
        return {
          ok: false,
          via: "policy",
          error: "Provider blocked by AitherMesh sovereignty policy: Anthropic/Claude is permanently prohibited.",
        };
      }
      const payload = {
        messages, max_tokens: maxTokens, priority: "user", source,
        ...(chosen ? { model: chosen } : {}),
        ...(typeof temperature === "number" ? { temperature } : {}),
      };
      const t0 = now();
      try {
        const res = await post(`${schedulerUrl(env)}/v1/chat/completions`, payload, timeoutMs);
        const elapsed = Math.max(0, now() - t0);
        if (res.status !== 200) {
          if (!isByokModel(chosen)) modelRouter.recordFailure("microscheduler", { status: res.status });
          return {
            ok: false,
            via: "microscheduler",
            status: res.status,
            platformDown: res.status === 502 || res.status === 504,
            error: refusalText(res.status, res.body, chosen),
            route,
          };
        }
        const doc = JSON.parse(res.body || "{}");
        const text = String(((doc.choices || [])[0] || {}).message?.content || "").trim();
        if (!text) {
          modelRouter.recordFailure("microscheduler", { status: 200, zeroTokens: true });
          return { ok: false, via: "microscheduler", status: 200, platformDown: false, error: "The model answered with no text.", route };
        }
        modelRouter.recordSuccess("microscheduler", elapsed);
        return { ok: true, via: "microscheduler", text, model: doc.model || chosen || "default", usage: doc.usage || undefined, route };
      } catch (error) {
        modelRouter.recordFailure("microscheduler", { error: error?.message || String(error) });
        return {
          ok: false,
          via: "microscheduler",
          platformDown: true,
          error: `Could not reach MicroScheduler: ${String((error && error.message) || error)}`,
          route,
        };
      }
    }

    // Multi-endpoint task/latency/OS-tier routed execution with EMA + 90s cooldown demotion.
    const nonDownStatuses = new Set([401, 402, 403, 429, 503]);
    let lastError = "No model endpoint answered.";
    let lastVia = candidates[0]?.via || "microscheduler";
    let hadDownFailure = false;
    let hadNonDownFailure = false;
    for (let i = 0; i < candidates.length; i += 1) {
      const cand = candidates[i];
      if (cand.endpointKey === "deterministic") {
        const detText = modelRouter.deterministicFallback({
          taskClass: route.task_class,
          osTier: route.os_tier,
          text: promptText,
          tools,
        });
        return {
          ok: true,
          via: "deterministic",
          text: detText,
          model: "deterministic-template",
          route: {
            ...route,
            selected_model: "deterministic-template",
            selected_endpoint: "deterministic://local",
            fallback_used: true,
            reason: `${route.reason}; deterministic-fallback`,
          },
        };
      }

      const t0 = now();
      if (cand.endpointKey === "bonsai_local" && typeof localChat === "function") {
        try {
          const localRes = await localChat(flattenForLocalChat(messages));
          const elapsed = Math.max(0, now() - t0);
          if (localRes && localRes.ok && String(localRes.text || "").trim()) {
            modelRouter.recordSuccess("bonsai_local", elapsed);
            return {
              ok: true,
              via: "local-bonsai",
              text: String(localRes.text).trim(),
              model: localRes.model || cand.model,
              route: {
                ...route,
                selected_model: localRes.model || cand.model,
                selected_endpoint: cand.endpoint,
                fallback_used: route.fallback_used || i > 0,
              },
            };
          }
          lastError = (localRes && localRes.error) || "Local model gave no answer";
          lastVia = "local-bonsai";
          hadDownFailure = true;
          modelRouter.recordFailure("bonsai_local", { error: lastError });
        } catch (err) {
          lastError = String((err && err.message) || err);
          lastVia = "local-bonsai";
          hadDownFailure = true;
          modelRouter.recordFailure("bonsai_local", { error: lastError });
        }
        continue;
      }

      if (isBlockedProvider(cand.model) || isBlockedProvider(cand.endpoint)) {
        continue;
      }
      const payload = {
        messages,
        max_tokens: maxTokens,
        priority: "user",
        source,
        model: cand.model,
        ...(typeof temperature === "number" ? { temperature } : {}),
      };
      try {
        const res = await post(`${cand.endpoint}/v1/chat/completions`, payload, Math.min(timeoutMs, route.latency_budget_ms * 3 || timeoutMs));
        const elapsed = Math.max(0, now() - t0);
        if (res.status !== 200) {
          modelRouter.recordFailure(cand.endpointKey, { status: res.status });
          lastError = cand.endpointKey === "microscheduler"
            ? refusalText(res.status, res.body, cand.model)
            : `${cand.endpointKey} answered ${res.status}`;
          lastVia = cand.via;
          if (cand.endpointKey === "microscheduler" && noFallbackSet.has(res.status)) {
            return {
              ok: false,
              via: cand.via,
              status: res.status,
              platformDown: false,
              error: lastError,
              route,
            };
          }
          if (nonDownStatuses.has(res.status)) hadNonDownFailure = true;
          else hadDownFailure = true;
          continue;
        }
        const doc = JSON.parse(res.body || "{}");
        const text = String(((doc.choices || [])[0] || {}).message?.content || "").trim();
        if (!text) {
          modelRouter.recordFailure(cand.endpointKey, { status: 200, zeroTokens: true });
          lastError = "The model answered with no text.";
          lastVia = cand.via;
          hadDownFailure = true;
          continue;
        }
        modelRouter.recordSuccess(cand.endpointKey, elapsed);
        return {
          ok: true,
          via: cand.via,
          text,
          model: doc.model || cand.model,
          usage: doc.usage || undefined,
          route: {
            ...route,
            selected_model: doc.model || cand.model,
            selected_endpoint: cand.endpoint,
            fallback_used: route.fallback_used || i > 0,
          },
        };
      } catch (error) {
        modelRouter.recordFailure(cand.endpointKey, { error: error?.message || String(error) });
        lastError = cand.endpointKey === "microscheduler"
          ? `Could not reach MicroScheduler: ${String((error && error.message) || error)}`
          : `Could not reach ${cand.endpointKey}: ${String((error && error.message) || error)}`;
        lastVia = cand.via;
        hadDownFailure = true;
      }
    }

    return { ok: false, via: lastVia, error: lastError, platformDown: hadDownFailure && !hadNonDownFailure, route };
  }

  function toolText(result) {
    const parts = result && Array.isArray(result.content) ? result.content : [];
    return parts.map((p) => (p && typeof p.text === "string" ? p.text : "")).join("\n").trim();
  }

  async function viaGateway(tool, args) {
    if (!gateway || typeof gateway.callTool !== "function") return { ok: false, error: "The AitherOS gateway is not connected on this PC." };
    try {
      const result = await gateway.callTool(tool, args);
      const text = toolText(result);
      if (result && result.isError) return { ok: false, error: text || `${tool} failed` };
      return { ok: true, text };
    } catch (error) {
      return { ok: false, error: `The AitherOS gateway refused ${tool}: ${String((error && error.message) || error)}` };
    }
  }

  return {
    chat,
    planRoute: (opts) => modelRouter.selectRoute(opts),
    router: modelRouter,
    /** "Ask an agent": a named agent answers (its own tools, memory and models). */
    askAgent: ({ agent, question }) => viaGateway("ask_agent", { agent: String(agent || "aither"), question: String(question || "").slice(0, 16000) }),
    /** "Send to an agent": a task for an agent, not an answer now. */
    delegate: ({ agent, description }) => viaGateway("delegate_to_agent", { to_agent: String(agent || "aither"), task_type: "user-selection", description: String(description || "").slice(0, 16000) }),
    /** "Send to a workflow": a named swarm run. */
    workflow: ({ name, text }) => viaGateway("dispatch_swarm", { swarm: String(name || ""), task: String(text || "").slice(0, 16000) }),
    /** "Save to memory". */
    remember: ({ text, tags }) => viaGateway("remember", { content: String(text || "").slice(0, 16000), category: "assist-selection", tags: String(tags || "assist") }),
  };
}

module.exports = {
  createAssistLlm,
  pickModel,
  schedulerUrl,
  fallbackUrls,
  isBlockedProvider,
  refusalText,
  classifyTaskClass,
  readOsTier,
  MODEL_ROUTE_SCHEMA,
  DEFAULT_TIMEOUT_MS,
  MAX_TOKENS,
};
