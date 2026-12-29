"use strict";

/**
 * model-router.cjs -- task-, latency-, capability-, and OS-tier-aware model
 * selection (`aither.model_route.v1`) with EMA latency tracking, 90s cooldown
 * demotion on 5xx/timeout/0-token, and deterministic fallback chains across
 * MicroScheduler (:8150), awzeal (:10000), bonsai-local (:8090), and cloud/BYOK.
 *
 * Pure Node (zero Electron dependencies).
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { normalizeOsTier } = require("./context-envelope.cjs");

const MODEL_ROUTE_SCHEMA = "aither.model_route.v1";
const TASK_CLASSES = Object.freeze([
  "quick_control",
  "ui_synthesis",
  "deep_reasoning",
  "vision_grounding",
  "voice_turn",
]);
const OS_TIERS = Object.freeze(["homeos", "aitheros", "uprizeos", "fairies"]);
const DEFAULT_LATENCY_BUDGETS_MS = Object.freeze({
  quick_control: 1200,
  voice_turn: 1500,
  ui_synthesis: 3500,
  vision_grounding: 4500,
  deep_reasoning: 15000,
});
const DEFAULT_EMA_ALPHA = 0.35;
const DEFAULT_COOLDOWN_MS = 90_000;

function isByokModel(model) {
  return /^byok[:/]/i.test(String(model || "").trim());
}

function extractTextFromMessages(messages) {
  if (!Array.isArray(messages)) return "";
  return messages
    .map((m) => (m && typeof m.content === "string" ? m.content : ""))
    .join(" ")
    .trim();
}

function classifyTaskClass({ taskClass, source = "", text = "", messages = null, hasImages = false } = {}) {
  const explicit = String(taskClass || "").trim().toLowerCase();
  if (TASK_CLASSES.includes(explicit)) return explicit;

  const src = String(source || "").toLowerCase();
  const body = String(text || extractTextFromMessages(messages) || "").trim();
  const lower = body.toLowerCase();

  if (
    hasImages === true
    || /\b(vision|orb|screen|ground|screenshot|ocr|image)\b/.test(src)
    || /\b(screenshot|on screen|what is on my screen|look at the screen|ocr)\b/.test(lower)
  ) {
    return "vision_grounding";
  }

  if (/\b(voice|wake|os-control|spoken)\b/.test(src)) {
    return "voice_turn";
  }

  if (
    /\b(quick|command|hotkey|os\.control)\b/.test(src)
    || (/^(?:mute|unmute|volume|brightness|wifi|bluetooth|tailscale|theme|layout|tier|switch|open|set)\b/.test(lower)
      && lower.split(/\s+/).length <= 7)
  ) {
    return "quick_control";
  }

  if (
    /\b(deep|research|reason|code|architect|swarm)\b/.test(src)
    || /\b(architect|analyze|deep dive|deep research|refactor|debug|root cause|compare tradeoffs|plan strategy)\b/.test(lower)
    || body.length > 420
  ) {
    return "deep_reasoning";
  }

  if (/\b(intent-bar|ui|a2ui|launcher|assist)\b/.test(src)) {
    return "ui_synthesis";
  }

  const words = body ? body.split(/\s+/).length : 0;
  if (words > 0 && words <= 5) return "quick_control";
  return "ui_synthesis";
}

function readJsonSafe(filePath, fsImpl = fs) {
  try {
    if (!filePath || !fsImpl.existsSync(filePath)) return null;
    const doc = JSON.parse(fsImpl.readFileSync(filePath, "utf8"));
    return doc && typeof doc === "object" ? doc : null;
  } catch {
    return null;
  }
}

function readOsTier({ env = process.env, homeDir = os.homedir(), fsImpl = fs } = {}) {
  const e = env && typeof env === "object" ? env : {};
  if (e.AITHER_OS_TIER && String(e.AITHER_OS_TIER).trim()) {
    return normalizeOsTier(e.AITHER_OS_TIER);
  }
  const tierDoc = readJsonSafe(path.join(homeDir, ".aither", "os-tier.json"), fsImpl);
  if (tierDoc && (tierDoc.os_tier || tierDoc.tier)) {
    return normalizeOsTier(tierDoc.os_tier || tierDoc.tier);
  }
  const desktopDoc = readJsonSafe(path.join(homeDir, ".config", "awnix", "desktop.json"), fsImpl);
  if (desktopDoc && (desktopDoc.ui_shell || desktopDoc.ui_mode || desktopDoc.os_tier)) {
    return normalizeOsTier(desktopDoc.os_tier || desktopDoc.ui_shell || desktopDoc.ui_mode);
  }
  return "aitheros";
}

function readBackendsConfig({ homeDir = os.homedir(), fsImpl = fs, env = process.env } = {}) {
  const e = env && typeof env === "object" ? env : {};
  const doc = readJsonSafe(path.join(homeDir, ".aither", "backends.json"), fsImpl) || {};
  const endpoints = {
    microscheduler: String(e.AITHER_MICROSCHEDULER_URL || "https://127.0.0.1:8150").replace(/\/+$/, ""),
    awzeal: String(e.AITHER_AWZEAL_URL || "http://127.0.0.1:10000").replace(/\/+$/, ""),
    bonsai_local: String(e.AITHER_BONSAI_LOCAL_URL || "http://127.0.0.1:8090").replace(/\/+$/, ""),
  };
  let cloudModel = "";
  const list = Array.isArray(doc.backends) ? doc.backends : [];
  for (const b of list) {
    if (!b || typeof b !== "object") continue;
    const id = String(b.id || "").toLowerCase();
    const url = typeof b.url === "string" ? b.url.replace(/\/+$/, "") : "";
    if (!e.AITHER_MICROSCHEDULER_URL && (id === "aither-router" || id === "microscheduler") && url) {
      endpoints.microscheduler = url;
    } else if (!e.AITHER_AWZEAL_URL && (id === "awzeal-local" || id === "awzeal") && url) {
      endpoints.awzeal = url;
    } else if (!e.AITHER_BONSAI_LOCAL_URL && id === "bonsai-local" && url) {
      endpoints.bonsai_local = url;
    }
    if (!cloudModel && (b.kind === "cloud" || b.kind === "byok" || /^byok[:/]/i.test(String(b.model || "")))) {
      cloudModel = String(b.model || b.id || "");
    }
  }
  return {
    routingMode: String(doc.routing_mode || "local_first"),
    fusionPreset: String(doc.fusion_preset || "sovereign"),
    activeBackendId: String(doc.active_backend_id || ""),
    cloudModel,
    endpoints,
  };
}

function createModelRouter({
  env = process.env,
  homeDir = os.homedir(),
  fsImpl = fs,
  now = Date.now,
  alpha = DEFAULT_EMA_ALPHA,
  cooldownMs = DEFAULT_COOLDOWN_MS,
  osTier: initialOsTier = null,
  routingMode: initialRoutingMode = null,
  fusionPreset: initialFusionPreset = null,
  preferredModel: initialPreferredModel = "",
  cloudModel: initialCloudModel = "",
} = {}) {
  const loadedBackends = readBackendsConfig({ homeDir, fsImpl, env });
  const prefs = {
    osTier: initialOsTier ? normalizeOsTier(initialOsTier) : readOsTier({ env, homeDir, fsImpl }),
    routingMode: String(initialRoutingMode || loadedBackends.routingMode || "local_first"),
    fusionPreset: String(initialFusionPreset || loadedBackends.fusionPreset || "sovereign"),
    preferredModel: String(initialPreferredModel || ""),
    cloudModel: String(initialCloudModel || loadedBackends.cloudModel || ""),
  };
  const endpoints = { ...loadedBackends.endpoints };
  const stats = new Map();

  function getStat(endpointKey) {
    if (!stats.has(endpointKey)) {
      stats.set(endpointKey, {
        emaMs: null,
        cooldownUntil: 0,
        lastError: "",
        successes: 0,
        failures: 0,
      });
    }
    return stats.get(endpointKey);
  }

  function isInCooldown(endpointKey, t = now()) {
    const st = stats.get(endpointKey);
    return Boolean(st && st.cooldownUntil > t);
  }

  function recordSuccess(endpointKey, latencyMs) {
    const st = getStat(endpointKey);
    const ms = Math.max(0, Number(latencyMs) || 0);
    st.emaMs = st.emaMs == null ? ms : alpha * ms + (1 - alpha) * st.emaMs;
    st.cooldownUntil = 0;
    st.lastError = "";
    st.successes += 1;
    return { ...st };
  }

  function recordFailure(endpointKey, { status = 0, zeroTokens = false, error = "" } = {}) {
    const st = getStat(endpointKey);
    st.failures += 1;
    st.lastError = String(error || (zeroTokens ? "zero-token response" : `HTTP ${status}`));
    const shouldCooldown = zeroTokens || status === 0 || status === 429 || status >= 500 || Boolean(error);
    if (shouldCooldown && status !== 401 && status !== 402 && status !== 403) {
      st.cooldownUntil = now() + cooldownMs;
    }
    return { ...st };
  }

  function baseCandidates(taskClass, osTier, availableModels) {
    const tier = normalizeOsTier(osTier);
    const avail = Array.isArray(availableModels) ? availableModels.filter(Boolean) : [];
    const pickAvail = (re, fallback) => avail.find((id) => re.test(id)) || fallback;

    const msFast = pickAvail(/^bonsai2|aither-fusion-fast/i, "bonsai2-4b");
    const msBalanced = pickAvail(/aitherzeal-35b|aither-fusion-balanced/i, "aitherzeal-35b-v2-128e");
    const msSovereign = pickAvail(/aither-fusion-sovereign|aithercore-14b/i, "aither-fusion-sovereign");
    const msMax = pickAvail(/aither-fusion-max|aitherzeal-35b/i, "aither-fusion-max");

    if (taskClass === "quick_control" || taskClass === "voice_turn") {
      if (tier === "homeos") {
        return [
          { endpointKey: "bonsai_local", endpoint: endpoints.bonsai_local, model: "bonsai-local", via: "local-bonsai", tierRank: 0 },
          { endpointKey: "awzeal", endpoint: endpoints.awzeal, model: "aitherbits-4b-v3-omni", via: "awzeal", tierRank: 1 },
          { endpointKey: "microscheduler", endpoint: endpoints.microscheduler, model: msFast, via: "microscheduler", tierRank: 2 },
        ];
      }
      return [
        { endpointKey: "awzeal", endpoint: endpoints.awzeal, model: "aithercore-14b-mixed", via: "awzeal", tierRank: 0 },
        { endpointKey: "microscheduler", endpoint: endpoints.microscheduler, model: msFast, via: "microscheduler", tierRank: 1 },
        { endpointKey: "bonsai_local", endpoint: endpoints.bonsai_local, model: "bonsai-local", via: "local-bonsai", tierRank: 2 },
      ];
    }

    if (taskClass === "vision_grounding") {
      return [
        { endpointKey: "awzeal", endpoint: endpoints.awzeal, model: "aitherbits-4b-v3-omni", via: "awzeal", tierRank: 0 },
        { endpointKey: "microscheduler", endpoint: endpoints.microscheduler, model: pickAvail(/vision|aitherzeal/i, "aitherzeal-35b-v2-128e"), via: "microscheduler", tierRank: 1 },
        { endpointKey: "bonsai_local", endpoint: endpoints.bonsai_local, model: "bonsai-local", via: "local-bonsai", tierRank: 2 },
      ];
    }

    if (taskClass === "deep_reasoning") {
      const msModel = tier === "homeos" ? msSovereign : tier === "fairies" ? msMax : "aither-fusion-balanced";
      return [
        { endpointKey: "microscheduler", endpoint: endpoints.microscheduler, model: msModel, via: "microscheduler", tierRank: 0 },
        { endpointKey: "awzeal", endpoint: endpoints.awzeal, model: tier === "homeos" ? "aithercore-14b-mixed" : "aitherzeal-35b-v2-128e", via: "awzeal", tierRank: 1 },
        { endpointKey: "bonsai_local", endpoint: endpoints.bonsai_local, model: "bonsai-local", via: "local-bonsai", tierRank: 2 },
      ];
    }

    // ui_synthesis
    const msUiModel = tier === "homeos" ? msSovereign : tier === "fairies" ? msMax : msBalanced;
    return [
      { endpointKey: "microscheduler", endpoint: endpoints.microscheduler, model: msUiModel, via: "microscheduler", tierRank: 0 },
      { endpointKey: "awzeal", endpoint: endpoints.awzeal, model: "aithercore-14b-mixed", via: "awzeal", tierRank: 1 },
      { endpointKey: "bonsai_local", endpoint: endpoints.bonsai_local, model: "bonsai-local", via: "local-bonsai", tierRank: 2 },
    ];
  }

  function planCandidates({
    taskClass,
    osTier,
    latencyBudgetMs,
    source = "",
    text = "",
    messages = null,
    hasImages = false,
    requestedModel = "",
    availableModels = null,
    cloudModel = prefs.cloudModel,
    routingMode = prefs.routingMode,
    allowDeterministicFallback = false,
  } = {}) {
    const resolvedTask = classifyTaskClass({ taskClass, source, text, messages, hasImages });
    const resolvedTier = normalizeOsTier(osTier || prefs.osTier);
    const budgetMs = Number(latencyBudgetMs) > 0
      ? Number(latencyBudgetMs)
      : DEFAULT_LATENCY_BUDGETS_MS[resolvedTask] || 3500;
    const named = String(requestedModel || prefs.preferredModel || "").trim();

    if (isByokModel(named)) {
      const only = {
        endpointKey: "microscheduler",
        endpoint: endpoints.microscheduler,
        model: named,
        via: "microscheduler",
        lane: "byok",
        tierRank: 0,
      };
      const route = {
        schema: MODEL_ROUTE_SCHEMA,
        task_class: resolvedTask,
        os_tier: resolvedTier,
        latency_budget_ms: budgetMs,
        selected_model: named,
        selected_endpoint: endpoints.microscheduler,
        fallback_chain: [],
        reason: `explicit BYOK lane (${named}) locked without fallback`,
        fallback_used: false,
      };
      return { route, candidates: [only] };
    }

    const raw = baseCandidates(resolvedTask, resolvedTier, availableModels);
    if (named) {
      // Honor explicit non-BYOK model preference on the primary MicroScheduler/awzeal lane.
      raw[0] = { ...raw[0], model: named };
    }

    if (routingMode !== "local_only" && cloudModel) {
      raw.push({
        endpointKey: "cloud",
        endpoint: endpoints.microscheduler,
        model: String(cloudModel),
        via: "cloud",
        tierRank: 3,
      });
    }

    const t = now();
    const sorted = raw.slice().sort((a, b) => {
      const aCool = isInCooldown(a.endpointKey, t) ? 1 : 0;
      const bCool = isInCooldown(b.endpointKey, t) ? 1 : 0;
      if (aCool !== bCool) return aCool - bCool;

      const aEma = stats.get(a.endpointKey)?.emaMs ?? null;
      const bEma = stats.get(b.endpointKey)?.emaMs ?? null;

      // Prefer healthy candidates whose EMA fits inside latencyBudgetMs over slow ones.
      const aOver = aEma != null && aEma > budgetMs ? 1 : 0;
      const bOver = bEma != null && bEma > budgetMs ? 1 : 0;
      if (aOver !== bOver) return aOver - bOver;

      // For latency-critical tasks, sort by observed EMA latency when both have measurements.
      if ((resolvedTask === "quick_control" || resolvedTask === "voice_turn") && aEma != null && bEma != null && aEma !== bEma) {
        return aEma - bEma;
      }

      return a.tierRank - b.tierRank;
    });

    if (allowDeterministicFallback) {
      sorted.push({
        endpointKey: "deterministic",
        endpoint: "deterministic://local",
        model: "deterministic-template",
        via: "deterministic",
        tierRank: 99,
      });
    }

    const primary = sorted[0];
    const demoted = raw.filter((c) => isInCooldown(c.endpointKey, t)).map((c) => c.endpointKey);
    const primaryWasDemoted = isInCooldown(raw[0].endpointKey, t) && primary.endpointKey !== raw[0].endpointKey;
    const reasonParts = [`task=${resolvedTask}`, `tier=${resolvedTier}`, `mode=${routingMode}`];
    if (primaryWasDemoted) reasonParts.push(`cooldown-bypass(${demoted.join(",")})`);
    const primaryEma = stats.get(primary.endpointKey)?.emaMs;
    if (primaryEma != null) reasonParts.push(`ema=${Math.round(primaryEma)}ms`);

    const route = {
      schema: MODEL_ROUTE_SCHEMA,
      task_class: resolvedTask,
      os_tier: resolvedTier,
      latency_budget_ms: budgetMs,
      selected_model: primary.model,
      selected_endpoint: primary.endpoint,
      fallback_chain: sorted.slice(1).map((c) => `${c.model}@${c.endpoint}`),
      reason: reasonParts.join("; "),
      fallback_used: primaryWasDemoted,
    };

    return { route, candidates: sorted };
  }

  function selectRoute(opts = {}) {
    return planCandidates(opts).route;
  }

  function setPreference(patch = {}) {
    if (!patch || typeof patch !== "object") return getSnapshot();
    if (patch.osTier != null) prefs.osTier = normalizeOsTier(patch.osTier);
    if (patch.routingMode != null && ["local_only", "local_first", "hybrid_fusion", "cloud_primary"].includes(String(patch.routingMode))) {
      prefs.routingMode = String(patch.routingMode);
    }
    if (patch.fusionPreset != null && ["sovereign", "balanced", "max"].includes(String(patch.fusionPreset))) {
      prefs.fusionPreset = String(patch.fusionPreset);
    }
    if (patch.preferredModel !== undefined) prefs.preferredModel = String(patch.preferredModel || "").trim();
    if (patch.cloudModel !== undefined) prefs.cloudModel = String(patch.cloudModel || "").trim();
    return getSnapshot();
  }

  function getSnapshot() {
    const t = now();
    const health = {};
    for (const [key, st] of stats.entries()) {
      health[key] = {
        emaMs: st.emaMs != null ? Math.round(st.emaMs * 10) / 10 : null,
        inCooldown: st.cooldownUntil > t,
        cooldownRemainingMs: st.cooldownUntil > t ? st.cooldownUntil - t : 0,
        lastError: st.lastError,
        successes: st.successes,
        failures: st.failures,
      };
    }
    return {
      schema: MODEL_ROUTE_SCHEMA,
      os_tier: prefs.osTier,
      routing_mode: prefs.routingMode,
      fusion_preset: prefs.fusionPreset,
      preferred_model: prefs.preferredModel,
      cloud_model: prefs.cloudModel,
      endpoints: { ...endpoints },
      health,
    };
  }

  function deterministicFallback({ taskClass = "ui_synthesis", osTier = prefs.osTier, text = "", tools = null } = {}) {
    const query = String(text || "").trim();
    if (Array.isArray(tools) && tools.length) {
      let ranked;
      try {
        const { rankTools } = require("./intent-bar.cjs");
        ranked = rankTools(query, tools, { limit: 1 });
        if (!ranked.length || ranked[0].score < 60) {
          const words = query.toLowerCase().split(/[^a-z0-9]+/).filter((w) => w.length > 2);
          let best = null;
          for (const w of words) {
            const hits = rankTools(w, tools, { limit: 1 });
            if (hits.length && (!best || hits[0].score > best.score)) best = hits[0];
          }
          if (best) ranked = [best];
        }
      } catch {
        ranked = [];
      }
      if (ranked.length && ranked[0].score >= 60) {
        const t = ranked[0].tool;
        const requiresText = Boolean(t.schema && Array.isArray(t.schema.required) && t.schema.required.includes("text"));
        if (!requiresText && (t.effect === "read" || t.effect === "ui")) {
          return JSON.stringify({
            say: `Matched local tool: ${t.label} (${osTier} offline fallback).`,
            steps: [{ tool: t.id, args: {} }],
          });
        }
      }
      return JSON.stringify({
        say: `Model endpoints unavailable (${osTier}); no safe automatic tool matched "${query.slice(0, 80)}".`,
        steps: [],
      });
    }
    return `Local deterministic fallback (${osTier}, ${taskClass}): model lanes are currently unreachable.`;
  }

  return {
    classifyTaskClass,
    planCandidates,
    selectRoute,
    recordSuccess,
    recordFailure,
    setPreference,
    getSnapshot,
    deterministicFallback,
    isInCooldown,
  };
}

module.exports = {
  MODEL_ROUTE_SCHEMA,
  TASK_CLASSES,
  OS_TIERS,
  DEFAULT_LATENCY_BUDGETS_MS,
  DEFAULT_EMA_ALPHA,
  DEFAULT_COOLDOWN_MS,
  isByokModel,
  classifyTaskClass,
  readOsTier,
  readBackendsConfig,
  createModelRouter,
};
